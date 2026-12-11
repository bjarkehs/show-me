"""Durable state for served-html: paired browsers, artifact-style comments and page handling.

Lives in SQLite outside the served root, so nothing here is ever reachable as a page.
"""
import contextlib
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import threading
import time
import uuid

import served_html_skills

DEFAULT_PATH = os.path.expanduser(
    os.environ.get("SERVED_HTML_STATE", "~/.local/share/served-html/state.db"))
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
CODE_TTL = 600
CODE_GUESSES = 5
PAIR_ATTEMPTS_PER_MINUTE = 20
MAX_TEXT = 10_000
MAX_QUOTE = 1_000
MAX_LABEL = 80
MAX_BRIEF = 20_000
MAX_REASON = 1_000
# Answers from a DECIDE page: the Markdown the reader saw, plus each question's answer as data.
MAX_ASKS = 50
MAX_ASK_ID = 64
MAX_VALUE = 200
MAX_NOTE = 2_000
MAX_SHOWN = 500  # a question or option label, kept for display only
STALE_PAGE = "This page changed since you opened it. Reload to answer the new version."
MAX_ANSWERS_TEXT = 150_000  # the Markdown repeats every note, so it outgrows a comment
HOWS = ("changed", "confirmed", "defaulted", "none")
# A wait checks in this often, and counts as gone once it has missed a few.
LISTEN_BEAT = 10
LISTEN_GONE = 30
# Input still waiting for an agent: not handled, and not replaced by newer answers.
OPEN = "handled_at IS NULL AND superseded_by IS NULL"
# Archived holds only while nothing new has happened since: a comment, a reply or a saved version brings
# the page back, so the mark never has to be cleared by whoever wrote the new thing. "Since" is the newest
# comment id and version number when the archive was written, not a time: those follow write order, while a
# writer's clock reading can be older than an archive that committed first. Needs pages AS p.
ARCHIVED = ("p.archived_at IS NOT NULL"
            " AND NOT EXISTS (SELECT 1 FROM comments c WHERE c.slug = p.slug AND c.id > p.archived_comment)"
            " AND NOT EXISTS (SELECT 1 FROM versions v WHERE v.slug = p.slug AND v.n > p.archived_version)")
PAGE_COLUMNS = ("slug", "created_at", "creator", "claimed_by", "claimed_at", "claim_reason",
                "done_at", "done_by", "done_reason", "brief", "brief_at", "brief_by", "read_upto",
                "archived_at", "archived_by", "archived_comment", "archived_version")

SCHEMA = """
CREATE TABLE IF NOT EXISTS devices(
  id TEXT PRIMARY KEY, label TEXT NOT NULL, credential_hash TEXT NOT NULL UNIQUE,
  created_at REAL NOT NULL, last_seen_at REAL, revoked_at REAL);
CREATE TABLE IF NOT EXISTS pair_codes(
  code_hash TEXT PRIMARY KEY, expires_at REAL NOT NULL, guesses INTEGER NOT NULL DEFAULT 0, used_at REAL);
CREATE TABLE IF NOT EXISTS pair_attempts(at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS comments(
  id INTEGER PRIMARY KEY AUTOINCREMENT, slug TEXT NOT NULL, path TEXT,
  author TEXT NOT NULL CHECK (author IN ('you', 'agent')), device_id TEXT,
  text TEXT NOT NULL, quote TEXT, reply_to INTEGER REFERENCES comments(id),
  client_id TEXT UNIQUE, created_at REAL NOT NULL, handled_at REAL, outcome TEXT);
CREATE INDEX IF NOT EXISTS comments_by_slug ON comments(slug, id);
CREATE TABLE IF NOT EXISTS pages(
  slug TEXT PRIMARY KEY, created_at REAL NOT NULL, creator TEXT,
  claimed_by TEXT, claimed_at REAL, claim_reason TEXT,
  done_at REAL, done_by TEXT, done_reason TEXT,
  brief TEXT, brief_at REAL, brief_by TEXT);
CREATE TABLE IF NOT EXISTS versions(
  slug TEXT NOT NULL, n INTEGER NOT NULL, created_at REAL NOT NULL, label TEXT, fingerprint TEXT NOT NULL,
  revision TEXT, files INTEGER NOT NULL, bytes INTEGER NOT NULL, PRIMARY KEY(slug, n));
CREATE TABLE IF NOT EXISTS seen(
  slug TEXT PRIMARY KEY, n INTEGER NOT NULL, seen_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS receipts(
  comment_id INTEGER NOT NULL REFERENCES comments(id), agent TEXT NOT NULL, delivered_at REAL, read_at REAL,
  PRIMARY KEY(comment_id, agent));
CREATE TABLE IF NOT EXISTS listeners(
  slug TEXT NOT NULL, agent TEXT NOT NULL, pid INTEGER NOT NULL, beat_at REAL NOT NULL, PRIMARY KEY(slug, agent, pid));
CREATE TABLE IF NOT EXISTS page_repos(
  slug TEXT NOT NULL, repo TEXT NOT NULL, branch TEXT, commit_sha TEXT, recorded_at REAL NOT NULL,
  PRIMARY KEY(slug, repo));
"""


def comment_text(text, limit=MAX_TEXT, raw=False):
    """The comment as saved; raw keeps it exactly as typed, since skill mentions are read from it."""
    clean = clean_text(text, None, "comment")
    if not clean:
        raise StoreError("empty", "Write something first.")
    text = str(text) if raw else clean
    if len(text) > limit:
        raise StoreError("too_long", f"Keep it under {limit} characters.")
    return text


def answers_data(value):
    """A DECIDE page's answers as stored: {response, answers: {ask: {value, how, note?, q?, label?}}}."""
    def bad(message):
        return StoreError("invalid_answers", message)
    if not isinstance(value, dict):
        raise bad("Answers must be an object.")
    response = value.get("response")
    if not isinstance(response, str) or not re.fullmatch(r"[0-9a-f]{6}", response):
        raise bad("The response id must be 6 hex characters.")
    answers = value.get("answers")
    if not isinstance(answers, dict) or not answers:
        raise bad("Send at least one answer.")
    if len(answers) > MAX_ASKS:
        raise bad(f"A page can send at most {MAX_ASKS} answers.")
    clean = {}
    for ask, a in answers.items():
        ask = clean_text(ask, None, "question id")
        if not ask or len(ask) > MAX_ASK_ID or not isinstance(a, dict):
            raise bad(f"Each answer needs a question id under {MAX_ASK_ID} characters, and an object.")
        if not isinstance(a.get("value"), str) or len(a["value"]) > MAX_VALUE:
            raise bad(f"Answer {ask!r} needs a value under {MAX_VALUE} characters.")
        if a.get("how") not in HOWS:
            raise bad(f"Answer {ask!r} has an unknown how; use one of {', '.join(HOWS)}.")
        entry = {"value": clean_text(a["value"], None, "answer"), "how": a["how"]}
        note = a.get("note")
        if note is not None:
            if not isinstance(note, str) or len(note) > MAX_NOTE:
                raise bad(f"Keep the extra info under {MAX_NOTE} characters.")
            note = clean_text(note, None, "extra info")
            if note:
                entry["note"] = note
        # Shown back in the Comments sheet; clipped rather than refused, since nothing acts on them.
        for key in ("q", "label"):
            if isinstance(a.get(key), str) and a[key].strip():
                entry[key] = clean_text(a[key], MAX_SHOWN, key)
        clean[ask] = entry
    return {"response": response, "answers": clean}


def comment_row(row):
    c = dict(row)
    if "data" in c:
        c["data"] = json.loads(c["data"]) if c["data"] else None
    if c.get("skills"):
        try:
            c["skills"] = json.loads(c["skills"])
        except ValueError:
            pass  # left as text, which no reader accepts as a request
    return c


class StoreError(Exception):
    def __init__(self, code, message, status=400):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def clean_text(value, limit, field):
    text = str(value or "").strip()
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        raise StoreError("invalid_text", f"The {field} contains broken characters.")
    return text[:limit] if limit else text


def held_message(slug, row):
    # The age matters: a claim is a fact about the past, not proof that its agent is alive.
    since = time.strftime("%Y-%m-%d %H:%M", time.localtime(row["claimed_at"])) if row["claimed_at"] else "?"
    return f"{slug} is claimed by {row['claimed_by']} since {since}."


def normalize_code(value):
    return "".join(ch for ch in str(value).upper() if ch not in " -")


class Store:
    def __init__(self, path=DEFAULT_PATH, clock=time.time):
        self.path = path
        self.clock = clock
        self.lock = threading.Lock()
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with self.connect() as db:
            fresh = not db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'seen'").fetchone()
            # Check-ins are seconds old at most, so an early shape of the table is dropped, not migrated.
            listener_columns = {r["name"] for r in db.execute("PRAGMA table_info(listeners)")}
            if listener_columns and "pid" not in listener_columns:
                db.execute("DROP TABLE IF EXISTS listeners")
            db.executescript(SCHEMA)
            if fresh:
                # Pages from before "last seen" was kept count as seen at their newest version, or every
                # page would say New. The empty slug, never a page, records when keeping started.
                db.execute("INSERT OR IGNORE INTO seen(slug, n, seen_at) SELECT slug, MAX(n), ? FROM versions"
                           " GROUP BY slug", (self.clock(),))
                db.execute("INSERT OR IGNORE INTO seen(slug, n, seen_at) VALUES('', 0, ?)", (self.clock(),))
            # Columns added after the first release.
            for table, column, kind in (("comments", "version", "INTEGER"), ("comments", "agent", "TEXT"),
                                        ("versions", "revision", "TEXT"), ("comments", "data", "TEXT"),
                                        ("comments", "superseded_by", "INTEGER"), ("comments", "read_at", "REAL"),
                                        ("pages", "read_upto", "INTEGER"), ("comments", "skills", "TEXT"),
                                        ("pages", "archived_at", "REAL"), ("pages", "archived_by", "TEXT"),
                                        ("pages", "archived_comment", "INTEGER"), ("pages", "archived_version", "INTEGER")):
                if column not in {r["name"] for r in db.execute(f"PRAGMA table_info({table})")}:
                    try:
                        db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")
                    except sqlite3.OperationalError:
                        pass  # another process added it first
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass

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

    def write(self, fn):
        # One writer at a time inside this process; SQLite serialises across processes.
        with self.lock, self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                result = fn(db)
            except BaseException:
                db.execute("ROLLBACK")
                raise
            db.execute("COMMIT")
            return result

    # Pairing

    def mint_code(self):
        code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(8))

        def run(db):
            db.execute("DELETE FROM pair_codes")
            db.execute("INSERT INTO pair_codes(code_hash, expires_at) VALUES(?, ?)",
                       (digest(code), self.clock() + CODE_TTL))
        self.write(run)
        return code[:4] + "-" + code[4:]

    def redeem(self, code, label):
        label = " ".join(clean_text(label, None, "name").split())[:MAX_LABEL]
        if not label:
            raise StoreError("invalid_label", "Give this browser a name.")
        code = normalize_code(code)
        now = self.clock()

        def run(db):
            db.execute("DELETE FROM pair_attempts WHERE at < ?", (now - 60,))
            db.execute("INSERT INTO pair_attempts(at) VALUES(?)", (now,))
            if db.execute("SELECT COUNT(*) FROM pair_attempts").fetchone()[0] > PAIR_ATTEMPTS_PER_MINUTE:
                return StoreError("rate_limited", "Too many attempts. Wait a minute and try again.", 429)
            row = db.execute("SELECT code_hash, expires_at, guesses FROM pair_codes WHERE used_at IS NULL "
                             "ORDER BY expires_at DESC LIMIT 1").fetchone()
            if (row is None or row["expires_at"] <= now or row["guesses"] >= CODE_GUESSES
                    or not hmac.compare_digest(row["code_hash"], digest(code))):
                if row is not None:
                    db.execute("UPDATE pair_codes SET guesses = guesses + 1 WHERE code_hash = ?", (row["code_hash"],))
                return StoreError("invalid_code", "That code is wrong, used or expired. Run htmlserve.sh pair for a new one.", 403)
            credential = secrets.token_urlsafe(32)
            device_id = uuid.uuid4().hex[:12]
            db.execute("UPDATE pair_codes SET used_at = ? WHERE code_hash = ?", (now, row["code_hash"]))
            db.execute("INSERT INTO devices(id, label, credential_hash, created_at, last_seen_at) VALUES(?,?,?,?,?)",
                       (device_id, label, digest(credential), now, now))
            return {"id": device_id, "label": label, "credential": credential}
        result = self.write(run)
        # Failed guesses must still be counted, so the error is raised after the commit.
        if isinstance(result, StoreError):
            raise result
        return result

    def device(self, credential, hashed=False):
        if not credential or len(credential) > 100:
            return None
        with self.connect() as db:
            row = db.execute("SELECT id, label, last_seen_at FROM devices WHERE credential_hash = ? AND revoked_at IS NULL",
                             (credential if hashed else digest(credential),)).fetchone()
        if row is None:
            return None
        now = self.clock()
        if (row["last_seen_at"] or 0) < now - 60:
            try:
                self.write(lambda db: db.execute("UPDATE devices SET last_seen_at = ? WHERE id = ?", (now, row["id"])))
            except sqlite3.Error:
                pass  # Activity tracking must never block a request.
        return {"id": row["id"], "label": row["label"]}

    def devices(self):
        with self.connect() as db:
            return [dict(r) for r in db.execute(
                "SELECT id, label, created_at, last_seen_at, revoked_at FROM devices ORDER BY created_at")]

    def revoke(self, device_id):
        now = self.clock()
        changed = self.write(lambda db: db.execute(
            "UPDATE devices SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL", (now, device_id)).rowcount)
        if not changed:
            raise StoreError("not_found", f"No active device {device_id}.", 404)

    # Comments

    def add_comment(self, slug, text, *, author="you", device_id=None, quote=None, path=None,
                    reply_to=None, client_id=None, holder=None, version=None, data=None, still_current=None,
                    skills=None):
        """skills: the composer's mark, {v: 2, tokens} for the skills picked in it (or {v: 1, not} from the
        composer before it); None leaves the comment unmarked, so nothing in it is ever read as a skill."""
        if skills is not None and (author != "you" or data is not None):
            raise StoreError("invalid_skills", "Only the user's own comments can ask for skills.")
        if data is not None:
            if author != "you" or reply_to is not None:
                raise StoreError("invalid_answers", "Only the reader sends answers, and never as a reply.")
            data = json.dumps(answers_data(data), ensure_ascii=False, separators=(",", ":"))
        text = comment_text(text, MAX_ANSWERS_TEXT if data else MAX_TEXT, raw=skills is not None)
        quote = clean_text(quote, MAX_QUOTE, "quote") or None
        if skills is not None:
            try:
                skills = json.dumps(served_html_skills.saved(text, skills), separators=(",", ":"))
            except ValueError:
                raise StoreError("invalid_skills", "Reload the page to send this comment.")
        client_id = str(client_id)[:64] if client_id else None
        now = self.clock()

        def run(db):
            if client_id:
                existing = db.execute("SELECT * FROM comments WHERE client_id = ?", (client_id,)).fetchone()
                if existing is not None:
                    # A retried send must not post twice, but a different payload is a different comment.
                    if (existing["slug"], existing["path"], existing["text"], existing["quote"], existing["data"],
                            existing["skills"]) != (slug, path, text, quote, data, skills):
                        raise StoreError("conflict", "That draft was already sent with different text.", 409)
                    return comment_row(existing)
            # Checked again inside the write: a request that passed the server's check can still lose
            # a race with a rewrite, and must not replace answers to the newer page.
            if still_current is not None and not still_current():
                raise StoreError("stale_page", STALE_PAGE, 409)
            if data and version is not None:
                newest = db.execute("SELECT MAX(n) FROM versions WHERE slug = ?", (slug,)).fetchone()[0]
                if newest is not None and newest > version:
                    raise StoreError("stale_page", STALE_PAGE, 409)
            if author == "agent":
                self._hold(db, slug, holder, now)
            else:
                # New input reopens a page an agent had closed.
                db.execute("UPDATE pages SET done_at = NULL WHERE slug = ? AND done_at IS NOT NULL", (slug,))
            parent_id = reply_to
            if reply_to is not None:
                parent = db.execute("SELECT slug, reply_to FROM comments WHERE id = ?", (reply_to,)).fetchone()
                if parent is None or parent["slug"] != slug:
                    raise StoreError("not_found", f"No comment #{reply_to} on {slug}.", 404)
                # Threads are one level deep, so a reply to a reply joins the root's thread.
                seen = {reply_to}
                while parent["reply_to"] is not None and parent["reply_to"] not in seen:
                    parent_id = parent["reply_to"]
                    seen.add(parent_id)
                    parent = db.execute("SELECT slug, reply_to FROM comments WHERE id = ?", (parent_id,)).fetchone()
                    if parent is None:
                        break
            pinned = version
            if version is not None and db.execute(
                    "SELECT 1 FROM versions WHERE slug = ? AND n = ?", (slug, version)).fetchone() is None:
                pinned = None  # pruned since the page showed it: keep the comment, not a wrong version
            # Only the agent's kind, so a reply can be signed without exposing its session.
            agent = (holder.partition(":")[0] or None) if author == "agent" and holder else None
            if author == "agent" and parent_id is not None:
                self._receipt(db, [parent_id], holder, "read_at", now)
            cur = db.execute(
                "INSERT INTO comments(slug, path, author, device_id, text, quote, reply_to, client_id, created_at, version,"
                " agent, data, skills) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (slug, path, author, device_id, text, quote, parent_id, client_id, now, pinned, agent, data, skills))
            if data:
                # Newer answers replace older ones the agent has not handled, so it builds on one set.
                # Handled answers are history and stay as they were.
                db.execute(f"UPDATE comments SET superseded_by = ? WHERE slug = ? AND path IS ? AND author = 'you'"
                           f" AND data IS NOT NULL AND {OPEN} AND id < ?", (cur.lastrowid, slug, path, cur.lastrowid))
            return comment_row(db.execute("SELECT * FROM comments WHERE id = ?", (cur.lastrowid,)).fetchone())
        return self.write(run)

    def sent(self, client_id):
        """Whether a submission with this id was saved, so its retry can be answered with it."""
        if not client_id:
            return False
        with self.connect() as db:
            return db.execute("SELECT 1 FROM comments WHERE client_id = ?", (str(client_id)[:64],)).fetchone() is not None

    def thread(self, slug):
        with self.connect() as db:
            return [comment_row(r) for r in db.execute("SELECT * FROM comments WHERE slug = ? ORDER BY id", (slug,))]

    def change_marks(self):
        """The newest comment and the newest saved version: what `ensure` and a reply leave behind for search to notice."""
        with self.connect() as db:
            return tuple(db.execute("SELECT (SELECT COALESCE(MAX(id), 0) FROM comments),"
                                    " (SELECT COALESCE(MAX(created_at), 0) FROM versions)").fetchone())

    def max_comment_id(self):
        with self.connect() as db:
            return db.execute("SELECT COALESCE(MAX(id), 0) FROM comments").fetchone()[0]

    def comments_since(self, after, limit):
        """What search indexes: the words of every comment after id `after`, oldest first."""
        with self.connect() as db:
            return [comment_row(r) for r in db.execute(
                "SELECT id, slug, text, quote, data, created_at FROM comments WHERE id > ? ORDER BY id LIMIT ?", (after, limit))]

    def comments_by_id(self, ids):
        """Who wrote these comments and whether they still stand, for search results."""
        ids = list(ids)[:500]
        if not ids:
            return {}
        with self.connect() as db:
            return {r["id"]: dict(r) for r in db.execute(
                "SELECT id, slug, path, author, agent, reply_to, version, created_at, handled_at, superseded_by,"
                f" data IS NOT NULL AS answers FROM comments WHERE id IN ({','.join('?' * len(ids))})", ids)}

    def open_comments(self, slug=None, after=0):
        sql = f"SELECT * FROM comments WHERE author = 'you' AND {OPEN} AND id > ?"
        args = [after]
        if slug is not None:
            sql += " AND slug = ?"
            args.append(slug)
        with self.connect() as db:
            return [comment_row(r) for r in db.execute(sql + " ORDER BY id", args)]

    def page_states(self):
        """Per page: unanswered, unhandled and total comments, newest agent reply, latest activity, claim and done.

        Open means what the page's own sheet calls Open: no reply yet. A reply the agent has not acked is
        still unhandled, which keeps naming the holder.
        """
        with self.connect() as db:
            states = {r["slug"]: dict(r) for r in db.execute(
                f"SELECT slug, SUM(author = 'you' AND {OPEN}) AS unhandled,"
                f" SUM(author = 'you' AND {OPEN} AND NOT EXISTS (SELECT 1 FROM comments r"
                "  WHERE r.reply_to = c.id AND r.author = 'agent')) AS open,"
                " SUM(author = 'you') AS asked,"
                " MAX(CASE WHEN author = 'agent' THEN id END) AS last_agent, MAX(created_at) AS active"
                " FROM comments c GROUP BY slug")}
            for r in db.execute("SELECT slug, claimed_by, claimed_at, done_at, done_reason, read_upto, archived_by,"
                                f" CASE WHEN {ARCHIVED} THEN p.archived_at END AS archived_at FROM pages p"
                                " WHERE claimed_by IS NOT NULL OR done_at IS NOT NULL OR read_upto IS NOT NULL"
                                " OR archived_at IS NOT NULL"):
                states.setdefault(r["slug"], {"slug": r["slug"], "open": 0, "unhandled": 0, "asked": 0,
                                               "last_agent": None, "active": None}).update(dict(r))
        return states

    def pending(self):
        with self.connect() as db:
            rows = [dict(r) for r in db.execute(
                "SELECT c.slug, COUNT(*) AS open, MAX(c.created_at) AS newest, MAX(c.id) AS last_id,"
                " p.claimed_by, p.claimed_at FROM comments c LEFT JOIN pages p ON p.slug = c.slug"
                " WHERE c.author = 'you' AND c.handled_at IS NULL AND c.superseded_by IS NULL"
                " GROUP BY c.slug ORDER BY newest DESC")]
            repos = {}
            for r in db.execute("SELECT slug, repo FROM page_repos"):
                repos.setdefault(r["slug"], []).append(r["repo"])
        for row in rows:
            row["repos"] = repos.get(row["slug"], [])
        return rows

    def ack(self, slug, ids, outcome=None, holder=None):
        now = self.clock()

        def run(db):
            self._hold(db, slug, holder, now)
            done = []
            for comment_id in ids:
                row = db.execute("SELECT slug, author, superseded_by FROM comments WHERE id = ?", (comment_id,)).fetchone()
                if row is None or row["slug"] != slug or row["author"] != "you":
                    raise StoreError("not_found", f"No comment #{comment_id} from you on {slug}.", 404)
                if row["superseded_by"] is not None:
                    newest, seen = row["superseded_by"], {comment_id}
                    while newest not in seen:
                        seen.add(newest)
                        after = db.execute("SELECT superseded_by FROM comments WHERE id = ?", (newest,)).fetchone()
                        if after is None or after["superseded_by"] is None:
                            break
                        newest = after["superseded_by"]
                    raise StoreError("superseded", f"#{comment_id} was replaced by newer answers #{newest}."
                                     f" Read #{newest} and ack that instead.", 409)
                db.execute("UPDATE comments SET handled_at = COALESCE(handled_at, ?), outcome = COALESCE(?, outcome)"
                           " WHERE id = ?", (now, outcome, comment_id))
                done.append(comment_id)
            self._receipt(db, done, holder, "read_at", now)
            return done
        return self.write(run)

    def mark_read(self, slug, upto):
        """You read the agent's replies up to `upto`, so each comment they answer is complete.

        It counts as handled, for the page and for `pending`, and the page remembers the newest reply
        read, so another device does not call it new. Only replies the page had shown count.
        """
        now = self.clock()

        def run(db):
            newest = db.execute("SELECT MAX(id) FROM comments WHERE slug = ? AND author = 'agent'", (slug,)).fetchone()[0]
            seen = min(upto, newest or 0)
            if not seen:
                return []
            ids = [r["id"] for r in db.execute(
                f"SELECT id FROM comments c WHERE slug = ? AND author = 'you' AND {OPEN} AND EXISTS("
                " SELECT 1 FROM comments r WHERE r.reply_to = c.id AND r.author = 'agent' AND r.id <= ?)", (slug, seen))]
            db.executemany("UPDATE comments SET handled_at = ?, read_at = ? WHERE id = ?", [(now, now, i) for i in ids])
            db.execute("INSERT OR IGNORE INTO pages(slug, created_at) VALUES(?, ?)", (slug, now))
            db.execute("UPDATE pages SET read_upto = ? WHERE slug = ? AND (read_upto IS NULL OR read_upto < ?)",
                       (seen, slug, seen))
            return ids
        return self.write(run)

    # Receipts: which agent got each of your comments (delivered) and looked at it (read).
    # They are facts about the past, like a claim: never proof that the agent is still at it.

    @staticmethod
    def _receipt(db, ids, agent, column, now):
        """Each agent's first time at a stage stays. Reading implies delivery. Only your comments get receipts."""
        stamps = "delivered_at = COALESCE(delivered_at, ?)" + (", read_at = COALESCE(read_at, ?)" if column == "read_at" else "")
        for comment_id in ids:
            db.execute("INSERT OR IGNORE INTO receipts(comment_id, agent) SELECT id, ? FROM comments"
                       " WHERE id = ? AND author = 'you'", (agent or "", comment_id))
            db.execute(f"UPDATE receipts SET {stamps} WHERE comment_id = ? AND agent = ?",
                       (*([now] * stamps.count("?")), comment_id, agent or ""))

    def _yours(self, db, slug, ids):
        if not ids:
            return []
        return [r[0] for r in db.execute(
            f"SELECT id FROM comments WHERE slug = ? AND author = 'you' AND id IN ({','.join('?' * len(ids))})",
            (slug, *ids))]

    def mark_delivered(self, slug, ids, agent):
        """A wait handed these comments to an agent."""
        now = self.clock()
        return self.write(lambda db: self._receipt(db, self._yours(db, slug, list(ids)), agent, "delivered_at", now))

    def mark_agent_read(self, slug, ids, agent, strict=False):
        """An agent looked at these comments itself: they were in front of it, not only in a background task.

        Only your comments on this page count. Strict refuses the lot if any id is not one of them,
        so a typo never leaves half the marks behind. Returns the ids marked.
        """
        now = self.clock()

        def run(db):
            mine = self._yours(db, slug, list(ids))
            missing = sorted(set(ids) - set(mine))
            if strict and missing:
                listed = ", ".join(f"#{i}" for i in missing)
                raise StoreError("not_found", f"No comment {listed} from the user on {slug}. Nothing was marked.", 404)
            self._receipt(db, mine, agent, "read_at", now)
            return mine
        return self.write(run)

    def receipts(self, slug):
        """Per comment: the first agent to get it and the first to read it, with when."""
        out = {}
        with self.connect() as db:
            for r in db.execute(
                    "SELECT r.comment_id, r.agent, r.delivered_at, r.read_at FROM receipts r"
                    " JOIN comments c ON c.id = r.comment_id WHERE c.slug = ? ORDER BY r.comment_id", (slug,)):
                got = out.setdefault(r["comment_id"], {"delivered_at": None, "delivered_by": None,
                                                       "read_at": None, "read_by": None})
                for stage in ("delivered", "read"):
                    at = r[f"{stage}_at"]
                    if at is not None and (got[f"{stage}_at"] is None or at < got[f"{stage}_at"]):
                        got[f"{stage}_at"], got[f"{stage}_by"] = at, r["agent"]
        return out

    def listen(self, slug, agent, pid):
        """A wait on this page is running; it calls this every LISTEN_BEAT seconds.

        One row per process, so one of two waits ending never hides the other. A wait killed outright
        leaves its row behind; any later check-in clears such rows once they are long stale.
        """
        now = self.clock()

        def run(db):
            db.execute("INSERT INTO listeners(slug, agent, pid, beat_at) VALUES(?, ?, ?, ?) ON CONFLICT(slug, agent, pid)"
                       " DO UPDATE SET beat_at = excluded.beat_at", (slug, agent or "", pid, now))
            db.execute("DELETE FROM listeners WHERE beat_at < ?", (now - 10 * LISTEN_GONE,))
        self.write(run)

    def unlisten(self, slug, agent, pid):
        self.write(lambda db: db.execute("DELETE FROM listeners WHERE slug = ? AND agent = ? AND pid = ?",
                                         (slug, agent or "", pid)))

    def listening(self, slug):
        """Whether some wait on this page checked in recently."""
        with self.connect() as db:
            return db.execute("SELECT 1 FROM listeners WHERE slug = ? AND beat_at > ?",
                              (slug, self.clock() - LISTEN_GONE)).fetchone() is not None

    # Last seen: the newest version of each page you have opened, on any paired browser

    def mark_seen(self, slug, n):
        now = self.clock()

        def run(db):
            db.execute("INSERT INTO seen(slug, n, seen_at) VALUES(?, ?, ?) ON CONFLICT(slug) DO UPDATE"
                       " SET n = MAX(n, excluded.n), seen_at = excluded.seen_at", (slug, n, now))
            return db.execute("SELECT n FROM seen WHERE slug = ?", (slug,)).fetchone()[0]
        return self.write(run)

    def seen_since(self):
        """When last seen started to be kept: a page made before then and never opened since is not New."""
        with self.connect() as db:
            row = db.execute("SELECT seen_at FROM seen WHERE slug = ''").fetchone()
        return row["seen_at"] if row else 0

    def seen_version(self, slug):
        with self.connect() as db:
            row = db.execute("SELECT n FROM seen WHERE slug = ?", (slug,)).fetchone()
        return row["n"] if row else None

    def freshness(self):
        """Per page with saved versions: (latest version, last seen version or None)."""
        with self.connect() as db:
            return {r["slug"]: (r["latest"], r["seen"]) for r in db.execute(
                "SELECT v.slug, MAX(v.n) AS latest, s.n AS seen FROM versions v LEFT JOIN seen s ON s.slug = v.slug"
                " GROUP BY v.slug")}

    # Pages: where a page came from, which agent holds it, and the brief a later agent resumes from

    def record_page(self, slug, *, creator=None, repo=None, branch=None, commit=None):
        now = self.clock()

        def run(db):
            db.execute("INSERT OR IGNORE INTO pages(slug, created_at) VALUES(?, ?)", (slug, now))
            # The first publisher stays the creator: a resume hint, never ownership.
            db.execute("UPDATE pages SET creator = ? WHERE slug = ? AND creator IS NULL", (creator, slug))
            if repo:
                db.execute("INSERT OR IGNORE INTO page_repos(slug, repo, branch, commit_sha, recorded_at)"
                           " VALUES(?,?,?,?,?)", (slug, repo, branch, commit, now))
        self.write(run)
        return self.page(slug)

    def known(self, slug):
        with self.connect() as db:
            return db.execute("SELECT 1 FROM pages WHERE slug = ? UNION ALL SELECT 1 FROM comments WHERE slug = ?"
                              " LIMIT 1", (slug, slug)).fetchone() is not None

    def page(self, slug):
        with self.connect() as db:
            row = db.execute("SELECT * FROM pages WHERE slug = ?", (slug,)).fetchone()
            repos = [dict(r) for r in db.execute(
                "SELECT repo, branch, commit_sha, recorded_at FROM page_repos WHERE slug = ? ORDER BY recorded_at", (slug,))]
        page = dict(row) if row else dict(dict.fromkeys(PAGE_COLUMNS), slug=slug)
        page["repos"] = repos
        return page

    def _hold(self, db, slug, holder, now):
        """The claim is the only lock: an unclaimed page is claimed on first use, anyone else's is refused."""
        if not holder:
            raise StoreError("no_identity", "Can't tell which agent this is. Pass --as NAME or set SERVED_HTML_AGENT.")
        db.execute("INSERT OR IGNORE INTO pages(slug, created_at) VALUES(?, ?)", (slug, now))
        row = db.execute("SELECT claimed_by, claimed_at FROM pages WHERE slug = ?", (slug,)).fetchone()
        if row["claimed_by"] is None:
            db.execute("UPDATE pages SET claimed_by = ?, claimed_at = ?, claim_reason = NULL WHERE slug = ?",
                       (holder, now, slug))
        elif row["claimed_by"] != holder:
            raise StoreError("claimed", held_message(slug, row) + " Take it over only when the user asks:"
                             f" claim {slug} --takeover --because \"…\"", 409)

    def claim(self, slugs, holder, *, takeover=False, reason=None):
        reason = clean_text(reason, MAX_REASON, "reason") or None
        if takeover and not reason:
            raise StoreError("reason_required", "Say why you take over: --because \"…\"")
        if not holder:
            raise StoreError("no_identity", "Can't tell which agent this is. Pass --as NAME or set SERVED_HTML_AGENT.")
        now = self.clock()

        def run(db):
            # All or nothing, so an agent never holds locks it doesn't know about.
            for slug in slugs:
                db.execute("INSERT OR IGNORE INTO pages(slug, created_at) VALUES(?, ?)", (slug, now))
                row = db.execute("SELECT claimed_by, claimed_at FROM pages WHERE slug = ?", (slug,)).fetchone()
                if row["claimed_by"] not in (None, holder) and not takeover:
                    raise StoreError("claimed", held_message(slug, row) + " Nothing was claimed. Read it with brief"
                                     f" {slug} and comments {slug}; take it over only when the user asks:"
                                     f" claim {slug} --takeover --because \"…\"", 409)
            for slug in slugs:
                db.execute("UPDATE pages SET claimed_by = ?, claimed_at = ?, claim_reason = ?"
                           " WHERE slug = ? AND claimed_by IS NOT ?", (holder, now, reason, slug, holder))
        self.write(run)
        return [self.page(slug) for slug in slugs]

    def release(self, slug, holder):
        def run(db):
            self._hold(db, slug, holder, self.clock())
            db.execute("UPDATE pages SET claimed_by = NULL, claimed_at = NULL, claim_reason = NULL WHERE slug = ?", (slug,))
        self.write(run)

    def done(self, slug, holder, reason):
        reason = clean_text(reason, MAX_REASON, "reason")
        if not reason:
            raise StoreError("reason_required", "Say why the page is done.")
        now = self.clock()

        def run(db):
            self._hold(db, slug, holder, now)
            open_ids = [r[0] for r in db.execute(
                f"SELECT id FROM comments WHERE slug = ? AND author = 'you' AND {OPEN} ORDER BY id", (slug,))]
            if open_ids:
                listed = ", ".join(f"#{i}" for i in open_ids)
                raise StoreError("open_input", f"{slug} still has open comments ({listed}). Ack them first,"
                                 " with a reply if there is something to say.", 409)
            db.execute("UPDATE pages SET done_at = ?, done_by = ?, done_reason = ?, claimed_by = NULL, claimed_at = NULL,"
                       " claim_reason = NULL WHERE slug = ?", (now, holder, reason, slug))
        self.write(run)

    def archive(self, slug, by, *, agent=False):
        """Lists the page under Archived until something new happens on it. An agent archives only a page
        it holds or nobody holds, and only when no comment of the user's is still open."""
        if not by:
            raise StoreError("no_identity", "Can't tell which agent this is. Pass --as NAME or set SERVED_HTML_AGENT.")
        now = self.clock()

        def run(db):
            db.execute("INSERT OR IGNORE INTO pages(slug, created_at) VALUES(?, ?)", (slug, now))
            if agent:
                row = db.execute("SELECT claimed_by, claimed_at FROM pages WHERE slug = ?", (slug,)).fetchone()
                if row["claimed_by"] not in (None, by):
                    raise StoreError("claimed", held_message(slug, row) + " Only the agent holding it archives it.", 409)
                open_ids = [r[0] for r in db.execute(
                    f"SELECT id FROM comments WHERE slug = ? AND author = 'you' AND {OPEN} ORDER BY id", (slug,))]
                if open_ids:
                    listed = ", ".join(f"#{i}" for i in open_ids)
                    raise StoreError("open_input", f"{slug} still has open comments ({listed}). Answer and ack"
                                     " them first; archive a page only when the work on it is finished.", 409)
            # Comment ids count across all pages (they are never reused); version numbers per page.
            db.execute("UPDATE pages SET archived_at = ?, archived_by = ?,"
                       " archived_comment = (SELECT COALESCE(MAX(id), 0) FROM comments),"
                       " archived_version = (SELECT COALESCE(MAX(n), 0) FROM versions WHERE slug = ?)"
                       " WHERE slug = ?", (now, by, slug, slug))
        self.write(run)
        return self.archived(slug)

    def archived_slugs(self):
        with self.connect() as db:
            return {r[0] for r in db.execute(f"SELECT p.slug FROM pages p WHERE {ARCHIVED}")}

    def unarchive(self, slug):
        self.write(lambda db: db.execute(
            "UPDATE pages SET archived_at = NULL, archived_by = NULL, archived_comment = NULL, archived_version = NULL"
            " WHERE slug = ?", (slug,)))
        return self.archived(slug)

    def archived(self, slug):
        """{archived, at, by}: at and by only while the page is still archived."""
        with self.connect() as db:
            row = db.execute(f"SELECT p.archived_at, p.archived_by FROM pages p WHERE p.slug = ? AND {ARCHIVED}",
                             (slug,)).fetchone()
        return {"archived": row is not None, "at": row and row["archived_at"], "by": row and row["archived_by"]}

    def set_brief(self, slug, holder, text):
        text = clean_text(text, None, "brief")
        if len(text) > MAX_BRIEF:
            raise StoreError("too_long", f"Keep the brief under {MAX_BRIEF} characters.")
        now = self.clock()

        def run(db):
            self._hold(db, slug, holder, now)
            db.execute("UPDATE pages SET brief = ?, brief_at = ?, brief_by = ? WHERE slug = ?",
                       (text or None, now, holder, slug))
        self.write(run)

    # Versions: rows here, snapshot folders managed by served_html_versions

    def latest_version(self, slug):
        with self.connect() as db:
            row = db.execute("SELECT * FROM versions WHERE slug = ? ORDER BY n DESC LIMIT 1", (slug,)).fetchone()
        return dict(row) if row else None

    def version(self, slug, n):
        with self.connect() as db:
            row = db.execute("SELECT * FROM versions WHERE slug = ? AND n = ?", (slug, n)).fetchone()
        return dict(row) if row else None

    def versions(self, slug):
        with self.connect() as db:
            return [dict(r) for r in db.execute(
                "SELECT v.*, (SELECT COUNT(*) FROM comments c WHERE c.slug = v.slug AND c.version = v.n"
                " AND c.author = 'you') AS comments FROM versions v WHERE v.slug = ? ORDER BY v.n DESC", (slug,))]

    def add_version(self, slug, fingerprint, revision, files, size, label, place):
        """Number and record a new version; place(n) moves its folder into position inside the transaction."""
        label = clean_text(label, MAX_LABEL, "label") or None
        now = self.clock()

        def run(db):
            latest = db.execute("SELECT * FROM versions WHERE slug = ? ORDER BY n DESC LIMIT 1", (slug,)).fetchone()
            if latest is not None and latest["fingerprint"] == fingerprint:
                return dict(latest), False  # another process saved the same content first
            n = (latest["n"] if latest else 0) + 1
            place(n)
            db.execute("INSERT INTO versions(slug, n, created_at, label, fingerprint, revision, files, bytes)"
                       " VALUES(?,?,?,?,?,?,?,?)", (slug, n, now, label, fingerprint, revision, files, size))
            return dict(db.execute("SELECT * FROM versions WHERE slug = ? AND n = ?", (slug, n)).fetchone()), True
        return self.write(run)

    def set_revision(self, slug, n, revision):
        self.write(lambda db: db.execute("UPDATE versions SET revision = ? WHERE slug = ? AND n = ?", (revision, slug, n)))

    def label_version(self, slug, n, label):
        label = clean_text(label, MAX_LABEL, "label") or None
        changed = self.write(lambda db: db.execute(
            "UPDATE versions SET label = ? WHERE slug = ? AND n = ?", (label, slug, n)).rowcount)
        if not changed:
            raise StoreError("not_found", f"No version {n} of {slug}.", 404)

    def prune_versions(self, slug, keep, remove):
        """Forget versions beyond the newest `keep`, except labelled ones and ones a comment points to.

        remove(kept) then deletes every other folder. It runs only once the rows are committed gone, so a
        rollback can never bring back a row without its folder, and inside a second write transaction,
        so no publisher is between placing a folder and committing its row while it looks.
        """
        def run(db):
            doomed = [r["n"] for r in db.execute(
                "SELECT n FROM versions v WHERE slug = ? AND label IS NULL"
                " AND n NOT IN (SELECT n FROM versions WHERE slug = ? ORDER BY n DESC LIMIT ?)"
                " AND NOT EXISTS (SELECT 1 FROM comments c WHERE c.slug = v.slug AND c.version = v.n)",
                (slug, slug, keep))]
            db.executemany("DELETE FROM versions WHERE slug = ? AND n = ?", [(slug, n) for n in doomed])
            return doomed
        doomed = self.write(run)
        self.write(lambda db: remove({r["n"] for r in db.execute("SELECT n FROM versions WHERE slug = ?", (slug,))}))
        return doomed
