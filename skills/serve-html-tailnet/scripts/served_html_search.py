"""Search inside the served pages and their comments: a derived SQLite FTS5 index in search.db.

search.db sits beside state.db, never in the served folder, and holds nothing that isn't rebuilt from
the pages and state.db, so deleting it is always safe. One background thread writes it and searches
only read, so a search never waits on indexing and indexing never holds up a comment. The thread works
only when something happens (the server starting, a comment, a search) and sleeps in between.
"""
import codecs
import contextlib
import html
import html.parser
import json
import os
import re
import sqlite3
import sys
import threading
import time

import served_html_versions

FORMAT = "2"  # bump when extraction, tokenizing or the schema change; the index then rebuilds
STALE_AFTER = 3  # a search that finds the last pass older than this asks for a new one
MAX_FILE = 128 << 20
MAX_TEXT = 1 << 20  # characters of text kept per file
PAGE_LIMIT, COMMENT_LIMIT = 50, 30
MARK, END = "", ""  # snippet markers: private-use characters, stripped from page text
HTML_SUFFIXES = (".html", ".htm")
NOISE_SUFFIXES = (".tgz", ".tar.gz", ".zip", ".log", ".lock", ".pid")
TOKENIZE = "unicode61 remove_diacritics 2"
# Inlined images and fonts are long runs of base64. Dropping them before parsing keeps a 60 MB page at a
# few MB of memory instead of hundreds; no tag boundary or quote is ever inside such a run.
BLOB = re.compile(rb"[A-Za-z0-9+/=]{256,}")

SCHEMA = f"""
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS pages(slug TEXT PRIMARY KEY, revision TEXT NOT NULL, title TEXT, main TEXT);
CREATE VIRTUAL TABLE IF NOT EXISTS page_text USING fts5(
  slug UNINDEXED, path UNINDEXED, updated UNINDEXED, title, body, tokenize='{TOKENIZE}');
CREATE VIRTUAL TABLE IF NOT EXISTS comment_text USING fts5(
  id UNINDEXED, slug UNINDEXED, at UNINDEXED, text, quote, tokenize='{TOKENIZE}');
"""
# Tags whose text is not reading text, and tags that don't break a word when they open or close.
SKIP = frozenset("script style noscript template svg math iframe object canvas title".split())
INLINE = frozenset("a abbr b bdi bdo cite code data del dfn em font i ins kbd mark q s samp small span strong"
                   " sub sup time u var wbr".split())


class Text(html.parser.HTMLParser):
    """The words a reader sees, and the page's first <title> (not one inside an SVG)."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts, self.size, self.skip = [], 0, []
        self.title, self.in_title, self.titled = [], False, False

    def handle_starttag(self, tag, attrs):
        if tag in SKIP:
            if tag == "title" and not self.titled and not self.skip:
                self.in_title = True
            self.skip.append(tag)
        elif tag not in INLINE:
            self.parts.append("\n")

    def handle_startendtag(self, tag, attrs):
        if tag not in INLINE and tag not in SKIP:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in SKIP:
            if tag in self.skip:
                del self.skip[len(self.skip) - 1 - self.skip[::-1].index(tag):]
            if tag == "title" and self.in_title:
                self.in_title, self.titled = False, True
        elif tag not in INLINE:
            self.parts.append("\n")

    def handle_data(self, data):
        if self.in_title:
            self.title.append(data)
        elif not self.skip and self.size < MAX_TEXT:
            self.parts.append(data)
            self.size += len(data)


def extract(path):
    """(title, text) of an HTML file, read in chunks."""
    parser = Text()
    decoder = codecs.getincrementaldecoder("utf-8")("replace")
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            parser.feed(decoder.decode(BLOB.sub(b"", chunk)))
            if parser.size >= MAX_TEXT and parser.titled:
                break
        parser.feed(decoder.decode(b"", final=True))
    with contextlib.suppress(Exception):  # a malformed tail keeps what came before it
        parser.close()
    title = " ".join("".join(parser.title).split())[:300] or None
    text = "".join(parser.parts)[:MAX_TEXT].replace(MARK, "").replace(END, "")
    text = re.sub(r"[^\S\n]+", " ", text)
    return title, re.sub(r" ?\n\s*", "\n", text).strip()


def match_query(q):
    """FTS5 query: every word must match, each as the start of a word. None when nothing is searchable."""
    words = [w for w in str(q or "").split() if re.search(r"\w", w)][:8]
    return " ".join('"' + w[:64].replace('"', '""') + '"*' for w in words) or None


SPAN_WORDS = 10


def snippet_html(snippet):
    """A snippet as safe HTML with <mark> around the matched words, and where to land: the run of matched
    words (up to SPAN_WORDS words, on one line) and the word before it, so a several-word search lands on
    the place that has them all."""
    raw = snippet or ""
    out = html.escape(" ".join(raw.split())).replace(MARK, "<mark>").replace(END, "</mark>")
    first = raw.find(MARK)
    if first < 0:
        return out, None
    # Only within one line: across a block boundary the words would not match on the page.
    line = raw[first:].split("\n", 1)[0]
    plain = lambda t: " ".join(t.replace(MARK, "").replace(END, "").split())
    span, seen = "", set()
    for m in re.finditer(f"{MARK}([^{END}]*){END}", line):
        word = m.group(1).casefold()
        # A repeat of a word already in the run starts another place, not more of this one.
        if span and (word in seen or len(plain(line[:m.end()]).split()) > SPAN_WORDS):
            break
        seen.add(word)
        span = plain(line[:m.end()])
    before = re.search(r"(\S+)\s*$", raw[:first].rsplit("\n", 1)[-1])
    return out, {"text": span, "before": before and before.group(1).lstrip("…") or None}


def answers_text(data):
    # What Comments shows of each answer: question, pick and note. The Markdown copy only repeats them.
    rows = []
    for a in ((data or {}).get("answers") or {}).values():
        if isinstance(a, dict):
            rows.append("\n".join(str(v) for v in (a.get("q"), a.get("label") or a.get("value"), a.get("note")) if v))
    return "\n".join(rows)


class Index:
    def __init__(self, path, root, store, log=None):
        self.path, self.root, self.store = path, root, store
        self.versions = served_html_versions.Versions(store, root)
        self.log = log or (lambda message: print(message, file=sys.stderr, flush=True))
        self.available = True
        self.last_pass = None
        self.marks = None  # the state file's change marks when the last pass began
        self.passes = 0  # finished passes, so a search can tell that one ended while it read
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._busy = False
        self._thread = None
        try:
            self._prepare()
        except sqlite3.DatabaseError as error:
            if "fts5" in str(error):
                self.available = False  # this SQLite has no full-text search; titles still filter
                self.log(f"search unavailable: {error}")
                return
            self.log(f"search index unreadable, rebuilding: {error}")
            for suffix in ("", "-wal", "-shm"):
                with contextlib.suppress(FileNotFoundError):
                    os.unlink(self.path + suffix)
            self._prepare()

    @contextlib.contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        try:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA busy_timeout=10000")
            yield db
        finally:
            db.close()

    def _prepare(self):
        os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
        with self.connect() as db:
            db.execute("CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT)")
            row = db.execute("SELECT value FROM meta WHERE key = 'format'").fetchone()
            if row is None or row[0] != FORMAT:
                for table in ("pages", "page_text", "comment_text"):
                    db.execute(f"DROP TABLE IF EXISTS {table}")
                db.execute("DELETE FROM meta")
            db.executescript(SCHEMA)
            db.execute("INSERT OR REPLACE INTO meta VALUES('format', ?)", (FORMAT,))
        with contextlib.suppress(OSError):
            os.chmod(self.path, 0o600)

    # Background indexing

    def start(self):
        if not self.available or self._thread:
            return

        def run():
            while True:
                self._wake.wait()
                self._busy = True
                self._wake.clear()
                try:
                    self.sync()
                except Exception as error:
                    self.log(f"search index pass failed: {error!r}")
                finally:
                    self._busy = False
        self._wake.set()
        self._thread = threading.Thread(target=run, name="search-index", daemon=True)
        self._thread.start()

    def kick(self):
        """Look again soon (a new comment, or a search after a quiet spell), without waiting for it."""
        self._wake.set()

    def kick_if_stale(self):
        """A search is what asks for a pass, as nothing scans on a timer: after a quiet spell, since pages may
        have been written by hand, or when `ensure` saved a version or a comment came in since the last one."""
        if self.last_pass is None or time.monotonic() - self.last_pass > STALE_AFTER:
            return self.kick()
        try:
            if self.store.change_marks() != self.marks:
                self.kick()
        except Exception:
            pass  # a busy state file must not fail the search

    @property
    def updating(self):
        return bool(self._thread) and (self._busy or self._wake.is_set() or self.last_pass is None)

    def sync(self):
        """One pass: re-read pages whose HTML changed, drop pages that went, and add new comments."""
        with self._lock:
            self.marks = self.store.change_marks()
            self._sync_pages()
            self._sync_comments()
            self.last_pass = time.monotonic()
            self.passes += 1

    def _pages(self):
        """(slug, main file, [(path, real path)]) for every page the server would serve, by its own rules."""
        try:
            names = sorted(os.listdir(self.root))
        except OSError:
            return
        for name in names:
            if name.startswith(".") or name.endswith(NOISE_SUFFIXES):
                continue
            source = self.versions.source(name)
            if source is None:
                continue
            if os.path.isdir(source):
                files = [(rel, real) for rel, real in served_html_versions.page_files(source, name)
                         if rel.lower().endswith(HTML_SUFFIXES)]
                main = "index.html" if any(rel == "index.html" for rel, _ in files) else None
            elif name.lower().endswith(HTML_SUFFIXES):
                files, main = [(name, source)], name
            else:
                continue
            # A folder without HTML is still a page: its listing has Comments.
            yield name, main, files

    def _sync_pages(self):
        with self.connect() as db:
            known = dict(db.execute("SELECT slug, revision FROM pages").fetchall())
        seen = set()
        for slug, main, files in self._pages():
            seen.add(slug)
            revision = served_html_versions.revision(files)
            if known.get(slug) == revision:
                continue
            rows, title = [], None
            for rel, real in files:
                try:
                    st = os.stat(real)
                    file_title, text = extract(real) if st.st_size <= MAX_FILE else (None, "")
                except OSError:
                    continue  # gone since the walk; the next pass sees a new revision
                if rel == main:
                    title = file_title
                rows.append((slug, rel, st.st_mtime, file_title or (slug if rel == main else rel), text))
            with self.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                db.execute("DELETE FROM page_text WHERE slug = ?", (slug,))
                db.executemany("INSERT INTO page_text(slug, path, updated, title, body) VALUES(?,?,?,?,?)", rows)
                db.execute("INSERT OR REPLACE INTO pages(slug, revision, title, main) VALUES(?,?,?,?)",
                           (slug, revision, title or slug, main))
                db.execute("COMMIT")
        gone = set(known) - seen
        if gone:
            with self.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                for slug in gone:
                    db.execute("DELETE FROM page_text WHERE slug = ?", (slug,))
                    db.execute("DELETE FROM pages WHERE slug = ?", (slug,))
                db.execute("COMMIT")

    def _sync_comments(self):
        """Comments are never edited, so new ids are all there is to add, as long as the state file is the one
        indexed: the last comment indexed must still be there, written at the same moment."""
        with self.connect() as db:
            row = db.execute("SELECT value FROM meta WHERE key = 'comments'").fetchone()
        last, at = (json.loads(row[0]) if row else [0, None])
        if last:
            c = self.store.comments_by_id([last]).get(last)
            if c is None or c["created_at"] != at:
                last = None  # a different, replaced or reset state file: start over
        while True:
            rows = self.store.comments_since(last or 0, 500)
            if not rows and last is not None:
                return
            with self.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                if last is None:
                    db.execute("DELETE FROM comment_text")
                db.executemany("INSERT INTO comment_text(id, slug, at, text, quote) VALUES(?,?,?,?,?)",
                               [(r["id"], r["slug"], r["created_at"], answers_text(r["data"]) if r["data"] else r["text"],
                                 r["quote"] or "") for r in rows])
                last = rows[-1]["id"] if rows else 0
                db.execute("INSERT OR REPLACE INTO meta VALUES('comments', ?)",
                           (json.dumps([last, rows[-1]["created_at"] if rows else None]),))
                db.execute("COMMIT")
            if not rows:
                return

    # Searching

    def search(self, q, page_limit=PAGE_LIMIT, comment_limit=COMMENT_LIMIT, served=None):
        """The best page files and comments for q. Files and pages that `served(slug, path)` turns down
        (path None for a whole page) are left out before anything is counted or limited; "hidden" says whether
        any were. Comment rows carry only what the index knows; the caller adds who wrote them and whether
        they still stand."""
        empty = {"pages": [], "pages_total": 0, "comments": [], "comments_total": 0, "hidden": False}
        match = match_query(q)
        if not match or not self.available:
            return empty
        try:
            with self.connect() as db:
                db.execute("BEGIN")  # one snapshot, so hits and totals agree while a pass writes
                # Only what matched is asked about, so a narrow search stays cheap.
                files = db.execute("SELECT rowid, slug, path FROM page_text WHERE page_text MATCH ?", (match,)).fetchall()
                slugs = {r[0] for r in db.execute("SELECT DISTINCT slug FROM comment_text WHERE comment_text MATCH ?", (match,))}
                rows = [r[0] for r in files if served and not served(r[1], r[2])]
                gone = [slug for slug in sorted(slugs) if served and not served(slug, None)]
                rows_out, gone_out = json.dumps(rows), json.dumps(gone)
                pages = [dict(r) for r in db.execute(
                    "SELECT t.slug, t.path, t.updated, t.title, p.main, p.title AS page_title,"
                    " snippet(page_text, 4, ?, ?, '…', 14) AS snippet, bm25(page_text, 0, 0, 0, 10, 1) AS rank"
                    " FROM page_text t JOIN pages p ON p.slug = t.slug"
                    " WHERE page_text MATCH ? AND t.rowid NOT IN (SELECT value FROM json_each(?))"
                    " ORDER BY rank, t.slug, t.path LIMIT ?",
                    (MARK, END, match, rows_out, page_limit))]
                # A comment on a page that has gone (or was never served) has nowhere to land.
                comments = [dict(r) for r in db.execute(
                    "SELECT c.id, c.slug, c.at, p.title AS page_title, p.main, snippet(comment_text, -1, ?, ?, '…', 14) AS snippet,"
                    " bm25(comment_text, 0, 0, 0, 1, 0.5) AS rank FROM comment_text c JOIN pages p ON p.slug = c.slug"
                    " WHERE comment_text MATCH ? AND c.slug NOT IN (SELECT value FROM json_each(?))"
                    " ORDER BY rank, c.id DESC LIMIT ?", (MARK, END, match, gone_out, comment_limit))]
                comments_total = db.execute(
                    "SELECT count(*) FROM comment_text c JOIN pages p ON p.slug = c.slug"
                    " WHERE comment_text MATCH ? AND c.slug NOT IN (SELECT value FROM json_each(?))",
                    (match, gone_out)).fetchone()[0]
                db.execute("COMMIT")
        except sqlite3.OperationalError as error:
            self.log(f"search failed for {q!r}: {error}")
            return empty
        return {"pages": pages, "pages_total": len(files) - len(rows), "comments": comments,
                "comments_total": comments_total, "hidden": bool(rows or gone)}
