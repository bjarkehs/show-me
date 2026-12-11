import contextlib
import http.client
import json
import os
import shutil
import sqlite3
import tempfile
import threading
import time
import unittest
import urllib.parse
from pathlib import Path
from unittest.mock import patch

import served_html_search as search
import served_html_versions
import served_html_server as app
from served_html_store import Store

ORIGIN = "https://my-mac.example.ts.net"
WRITE = {"Origin": ORIGIN, "X-Served-Html": "1", "Content-Type": "application/json"}


class QuietHandler(app.Handler):
    def log_message(self, fmt, *args):
        pass


class ExtractTest(unittest.TestCase):
    def text(self, markup):
        with tempfile.NamedTemporaryFile("w", suffix=".html", delete=False) as f:
            f.write(markup)
        self.addCleanup(os.unlink, f.name)
        return search.extract(f.name)

    def test_reading_text_only_and_the_first_real_title(self):
        title, text = self.text(
            "<!doctype html><svg><title>Icon</title></svg><title>Real  title</title><title>Second</title>"
            "<style>.x{color:red}</style><script>var hidden = 'script words';</script><noscript>noscript words</noscript>"
            "<body><h1>Heading</h1><p>One <b>bold</b>word, <code>inline</code>.</p><td>cell</td><td>next</td>"
            "<svg><text>chart label</text></svg><template><p>inert</p></template><p>After all</p></body>")
        self.assertEqual(title, "Real title")
        self.assertIn("One boldword, inline.", text)  # inline tags don't split words
        self.assertIn("cell\nnext", text)  # blocks do
        for absent in ("Icon", "Second", "color:red", "script words", "noscript words", "chart label", "inert"):
            self.assertNotIn(absent, text)
        self.assertTrue(text.endswith("After all"))

    def test_inlined_images_and_snippet_markers_never_reach_the_index(self):
        blob = "QUJD" * 5000
        _, text = self.text(f'<p>Before<img src="data:image/png;base64,{blob}">after {blob} end'
                            f"{search.MARK}x{search.END}</p>")
        self.assertEqual(text, "Before\nafter endx")

    def test_a_page_without_a_title_or_body_still_extracts(self):
        self.assertEqual(self.text("plain words"), (None, "plain words"))
        self.assertEqual(self.text("<p>unclosed <div>tags"), (None, "unclosed\ntags"))


class QueryTest(unittest.TestCase):
    def test_every_word_must_match_as_a_word_start(self):
        self.assertEqual(search.match_query('  iPhone key  '), '"iPhone"* "key"*')
        self.assertEqual(search.match_query('say "hi"'), '"say"* """hi"""*')
        self.assertIsNone(search.match_query(" - ** ' "))
        self.assertIsNone(search.match_query(None))
        self.assertEqual(search.match_query(" ".join(f"w{i}" for i in range(20))).count("*"), 8)

    def test_snippets_are_escaped_and_find_the_word_before_on_the_same_line(self):
        m, e = search.MARK, search.END
        out, find = search.snippet_html(f"…a <b> real {m}iPhone{e}. Not {m}iphone{e}")
        self.assertEqual(out, "…a &lt;b&gt; real <mark>iPhone</mark>. Not <mark>iphone</mark>")
        self.assertEqual(find, {"text": "iPhone", "before": "real"})
        self.assertEqual(search.snippet_html(f"…heading\n{m}iPhone{e} text")[1], {"text": "iPhone", "before": None})
        self.assertEqual(search.snippet_html(f"…{m}iPhone{e} text")[1], {"text": "iPhone", "before": None})
        self.assertEqual(search.snippet_html("no match here"), ("no match here", None))

    def test_a_several_word_search_lands_where_the_words_are_together(self):
        m, e = search.MARK, search.END
        self.assertEqual(search.snippet_html(f"…It {m}would{e} {m}break{e} on {m}iPhone{e} today")[1],
                         {"text": "would break on iPhone", "before": "It"})
        self.assertEqual(search.snippet_html(f"{m}a{e} " + "w " * 12 + f"{m}b{e}")[1], {"text": "a", "before": None})
        self.assertEqual(search.snippet_html(f"{m}a{e} b\n{m}c{e}")[1], {"text": "a", "before": None})

    def test_text_fragments_escape_their_separators(self):
        self.assertEqual(app.text_fragment({"text": "iPhone", "before": "real"}), "#:~:text=real-,iPhone&text=iPhone")
        self.assertEqual(app.text_fragment({"text": "a-b, c&d", "before": None}), "#:~:text=a%2Db%2C%20c%26d")

    def test_file_urls_name_the_page_itself_for_its_main_file(self):
        self.assertEqual(app.file_url("demo", "index.html", "index.html", "/html"), "/html/files/demo/")
        self.assertEqual(app.file_url("demo", "index.html", "notes/a b.html", ""), "/files/demo/notes/a%20b.html")
        self.assertEqual(app.file_url("loose.html", "loose.html", "loose.html", "/html"), "/html/files/loose.html")
        self.assertEqual(app.file_url("folder", None, "", "/html"), "/html/files/folder/")


class IndexTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name, "pages")
        self.root.mkdir()
        (self.root / "demo").mkdir()
        (self.root / "demo/index.html").write_text("<title>Demo page</title><p>The keyboard covers the composer.</p>")
        (self.root / "demo/notes.html").write_text("<title>Notes</title><p>A keyboard shortcut list.</p>")
        (self.root / "demo/.served").mkdir()
        (self.root / "demo/.served/secret.html").write_text("<p>keyboard secret</p>")
        (self.root / "keyboard-titled").mkdir()
        (self.root / "keyboard-titled/index.html").write_text("<title>Keyboard guide</title><p>Nothing else.</p>")
        (self.root / "loose.html").write_text("<title>Loose</title><p>Loose keyboard words</p>")
        (self.root / "private").mkdir()
        (self.root / "private/.htmlserve-ignore").touch()
        (self.root / "private/index.html").write_text("<p>private keyboard</p>")
        (self.root / ".hidden").mkdir()
        (self.root / ".hidden/index.html").write_text("<p>hidden keyboard</p>")
        outside = Path(temp.name, "outside")
        outside.mkdir()
        (outside / "index.html").write_text("<p>outside keyboard</p>")
        (self.root / "linked").symlink_to(outside)
        (self.root / "archive.zip").write_text("keyboard")
        state = Path(temp.name, "state")
        self.store = Store(str(state / "state.db"))
        self.index = search.Index(str(state / "search.db"), str(self.root), self.store, log=lambda m: None)

    def found(self, q):
        result = self.index.search(q)
        return ([(r["slug"], r["path"]) for r in result["pages"]], [r["id"] for r in result["comments"]], result)

    def test_indexes_what_the_server_serves_and_nothing_else(self):
        self.index.sync()
        pages, _, result = self.found("keyboard")
        self.assertEqual(set(pages), {("demo", "index.html"), ("demo", "notes.html"),
                                      ("keyboard-titled", "index.html"), ("loose.html", "loose.html")})
        self.assertEqual(pages[0], ("keyboard-titled", "index.html"), "a title match outranks words in the text")
        self.assertEqual(result["pages_total"], 4)
        demo = next(r for r in result["pages"] if r["path"] == "index.html" and r["slug"] == "demo")
        self.assertEqual((demo["main"], demo["title"], demo["page_title"]), ("index.html", "Demo page", "Demo page"))
        self.assertIn(f"{search.MARK}keyboard{search.END}", demo["snippet"])

    def test_a_rewrite_reindexes_and_a_deleted_page_takes_its_comments_with_it(self):
        self.index.sync()
        page = self.root / "demo/index.html"
        before = page.stat()
        page.write_text("<title>Demo page</title><p>The trackpad covers the composer.</p>")
        os.utime(page, ns=(before.st_atime_ns, before.st_mtime_ns))  # same size, same mtime
        self.index.sync()
        self.assertIn(("demo", "index.html"), self.found("trackpad")[0])
        self.assertNotIn(("demo", "index.html"), self.found("keyboard")[0])

        self.store.add_comment("loose.html", "Keyboard comment on the loose page")
        self.index.sync()
        self.assertEqual(len(self.found("keyboard comment")[1]), 1)
        (self.root / "loose.html").unlink()
        self.index.sync()
        pages, comments, _ = self.found("keyboard")
        self.assertNotIn(("loose.html", "loose.html"), pages)
        self.assertEqual(comments, [], "a comment on a page that has gone has nowhere to land")

    def test_comments_replies_and_answers_are_indexed_by_their_words(self):
        first = self.store.add_comment("demo", "Make the composer taller", quote="The keyboard covers")
        reply = self.store.add_comment("demo", "Done, it fits now", author="agent", reply_to=first["id"],
                                       holder="claude:abc")
        answers = self.store.add_comment(
            "demo", "# Re: plan\n_Picked options answer this plan._", client_id="a1",
            data={"response": "abc123", "answers": {"reach": {"value": "drawer", "how": "confirmed",
                  "q": "Where does the Home link live?", "label": "In the drawer", "note": "Trackpad first"}}})
        self.index.sync()
        self.assertEqual(self.found("composer taller")[1], [first["id"]])
        self.assertEqual(self.found("keyboard covers")[1], [first["id"]], "the quoted words count too")
        self.assertEqual(self.found("fits")[1], [reply["id"]])
        self.assertEqual(self.found("home link drawer trackpad")[1], [answers["id"]])
        self.assertEqual(self.found("picked options")[1], [], "answers are indexed from their data, not the boilerplate")
        bare = self.store.add_comment("demo", "x", client_id="a2", data={"response": "abc124", "answers": {
            "city": {"value": "Berlin", "how": "changed", "q": "Where should it happen?", "note": "Near trains"}}})
        self.index.sync()
        self.assertEqual(self.found("berlin trains")[1], [bare["id"]], "an answer without a label shows its value")
        later = self.store.add_comment("demo", "Another composer note")
        self.index.sync()
        self.assertEqual(sorted(self.found("composer")[1]), [first["id"], later["id"]])

    def test_a_different_state_file_starts_the_comments_over(self):
        self.store.add_comment("demo", "first words")
        self.store.add_comment("demo", "second words")
        self.index.sync()
        self.index.store = Store(str(Path(self.index.path).with_name("other.db")))
        self.index.store.add_comment("demo", "fresh words")
        self.index.sync()
        self.assertEqual(self.found("words")[1], [1])
        self.assertEqual(self.index.search("fresh")["comments_total"], 1)

    def test_a_replaced_state_file_with_the_same_ids_starts_over(self):
        self.store.add_comment("demo", "oldsecretterm")
        self.index.sync()
        self.index.store = Store(str(Path(self.index.path).with_name("other.db")))
        self.index.store.add_comment("demo", "newanswerterm")
        self.index.sync()
        self.assertEqual(self.found("oldsecretterm")[1], [])
        self.assertEqual(self.found("newanswerterm")[1], [1])

    def test_a_folder_without_html_keeps_its_comments(self):
        (self.root / "images").mkdir()
        (self.root / "images/photo.png").write_bytes(b"png")
        mine = self.store.add_comment("images", "folderquokka")
        self.index.sync()
        self.assertEqual(self.found("folderquokka")[1], [mine["id"]])
        self.assertEqual(self.index.search("folderquokka")["comments"][0]["main"], None, "it lands on the listing")

    def test_a_new_format_or_a_broken_file_rebuilds_the_index(self):
        self.index.sync()
        with contextlib.closing(sqlite3.connect(self.index.path)) as db, db:
            db.execute("UPDATE meta SET value = 'old' WHERE key = 'format'")
        index = search.Index(self.index.path, str(self.root), self.store, log=lambda m: None)
        self.assertEqual(index.search("keyboard")["pages"], [], "rebuilt empty, to be filled by the next pass")
        index.sync()
        self.assertEqual(index.search("keyboard")["pages_total"], 4)
        for suffix in ("-wal", "-shm"):
            Path(index.path + suffix).unlink(missing_ok=True)
        Path(index.path).write_bytes(b"not a database" * 100)
        index = search.Index(self.index.path, str(self.root), self.store, log=lambda m: None)
        index.sync()
        self.assertEqual(index.search("keyboard")["pages_total"], 4)

    def test_queries_without_words_find_nothing(self):
        self.index.sync()
        for q in ("", "   ", "-", '"', "*"):
            self.assertEqual(self.index.search(q)["pages"], [], q)

    def test_the_indexer_sleeps_until_something_happens(self):
        passes = []
        waits = []
        idle = threading.Event()
        real_wait = self.index._wake.wait
        def wait(*args):
            waits.append(args)
            if len(waits) > 1:
                idle.set()
            return real_wait(*args)
        with patch.object(self.index, "sync", lambda: passes.append(1)), patch.object(self.index._wake, "wait", wait):
            self.index.start()
            self.assertTrue(idle.wait(5))
            self.assertEqual((len(passes), waits[0]), (1, ()), "one pass at start, then a wait with no timer")
            idle.clear()
            self.index.kick()
            self.assertTrue(idle.wait(5))
            self.assertEqual(len(passes), 2, "a kick is what wakes it")

    def test_updating_only_while_the_background_pass_has_work(self):
        self.assertFalse(self.index.updating, "without the thread, searches never wait for one")
        with patch.object(search.threading, "Thread"):
            self.index.start()
        self.assertTrue(self.index.updating)
        self.index._wake.clear()
        self.index.sync()
        self.assertFalse(self.index.updating)
        self.index.kick_if_stale()
        self.assertFalse(self.index.updating, "a fresh pass is recent enough")
        self.index.last_pass -= search.STALE_AFTER + 1
        self.index.kick_if_stale()
        self.assertTrue(self.index.updating)
        self.index._wake.clear()
        self.index.sync()
        self.store.add_comment("demo", "a reply from the terminal")
        self.index.kick_if_stale()
        self.assertTrue(self.index.updating, "a comment since the last pass asks for another")
        self.index._wake.clear()
        self.index.sync()
        served_html_versions.Versions(self.store, str(self.root)).publish("demo")
        self.index.kick_if_stale()
        self.assertTrue(self.index.updating, "so does a version saved by ensure")


class SearchRouteTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        root = Path(cls.temp.name, "pages")
        root.mkdir()
        (root / "demo").mkdir()
        (root / "demo/index.html").write_text("<title>Demo page</title><p>It would break on a real iPhone today.</p>")
        (root / "demo/notes.html").write_text("<p>notes about the iPhone keyboard</p>")
        (root / "iphone-titled").mkdir()
        (root / "iphone-titled/index.html").write_text("<title>iPhone layout</title><p>Nothing else.</p>")
        cls.saved = (app.ROOT, app.STORE, app.PUBLIC_ORIGIN)
        app.ROOT, app.PUBLIC_ORIGIN = str(root), ORIGIN
        app.STORE = Store(str(Path(cls.temp.name, "state/state.db")))
        cls.server = app.Server(("127.0.0.1", 0), QuietHandler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        app.ROOT, app.STORE, app.PUBLIC_ORIGIN = cls.saved
        app.SEARCH = None
        cls.temp.cleanup()

    def request(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection(*self.server.server_address, timeout=5)
        try:
            conn.request(method, path, body=json.dumps(body).encode() if body else None, headers=headers or {})
            response = conn.getresponse()
            return response.status, json.loads(response.read() or b"null")
        finally:
            conn.close()

    def get(self, q, base="/html"):
        status, body = self.request("GET", f"{base}/api/search?q={urllib.parse.quote(q)}")
        self.assertEqual(status, 200, body)
        return body

    def test_hits_link_to_the_words_on_both_mounts(self):
        app.search_index().sync()
        for base in ("", "/html"):
            with self.subTest(base=base):
                found = self.get("iphone", base)
                self.assertFalse(found["updating"])
                hits = {(h["slug"], h["path"]): h for h in found["pages"]["hits"]}
                demo = hits[("demo", "index.html")]
                self.assertEqual(demo["url"], f"{base}/files/demo/")
                self.assertEqual(demo["href"], f"{base}/files/demo/#:~:text=real-,iPhone&text=iPhone")
                self.assertEqual(demo["find"], {"text": "iPhone", "before": "real"})
                self.assertIn("<mark>iPhone</mark>", demo["snippet"])
                self.assertTrue(demo["main"])
                notes = hits[("demo", "notes.html")]
                self.assertEqual((notes["main"], notes["url"]), (False, f"{base}/files/demo/notes.html"))
                titled = hits[("iphone-titled", "index.html")]
                self.assertEqual((titled["snippet"], titled["href"]), ("", f"{base}/files/iphone-titled/"),
                                 "a match only in the title has no words to land on")

    def test_archived_pages_are_still_found_and_say_so(self):
        store = app.store()
        # A word no other test searches for: this class shares one store.
        note = store.add_comment("iphone-titled", "Walrus notes")
        store.archive("iphone-titled", "you")
        self.addCleanup(store.unarchive, "iphone-titled")
        app.search_index().sync()
        found = self.get("iphone")
        pages = {h["slug"]: h["archived"] for h in found["pages"]["hits"]}
        self.assertEqual(pages, {"demo": False, "iphone-titled": True})
        comments = {h["id"]: h["archived"] for h in self.get("walrus")["comments"]["hits"]}
        self.assertEqual(comments[note["id"]], True)

    def test_comment_hits_say_who_wrote_them_and_open_comments_at_them(self):
        store = app.store()
        mine = store.add_comment("demo", "Check the iPhone keyboard")
        reply = store.add_comment("demo", "Checked on iPhone", author="agent", reply_to=mine["id"], holder="claude:abc")
        old = store.add_comment("demo", "x", client_id="a1", data={"response": "abc123", "answers": {
            "device": {"value": "iphone", "how": "changed", "q": "Which device?", "label": "iPhone"}}})
        store.add_comment("demo", "x", client_id="a2", data={"response": "abc124", "answers": {
            "device": {"value": "ipad", "how": "changed", "q": "Which device?", "label": "iPad"}}})
        app.search_index().sync()
        hits = {h["id"]: h for h in self.get("iphone")["comments"]["hits"]}
        self.assertEqual(set(hits), {mine["id"], reply["id"], old["id"]})
        self.assertEqual((hits[mine["id"]]["kind"], hits[reply["id"]]["kind"], hits[old["id"]]["kind"]),
                         ("comment", "reply", "answers"))
        self.assertEqual(hits[reply["id"]]["agent"], "claude")
        self.assertTrue(hits[old["id"]]["replaced"])
        self.assertFalse(hits[mine["id"]]["replaced"])
        self.assertEqual(hits[reply["id"]]["href"],
                         f"/html/files/demo/?served-html-comment={reply['id']}&served-html-find=iPhone")
        self.assertEqual(hits[reply["id"]]["title"], "Demo page")

    def test_a_page_deleted_since_the_last_pass_is_left_out(self):
        page = Path(app.ROOT, "gone")
        page.mkdir()
        (page / "index.html").write_text("<p>vanishing iPhone words</p>")
        app.store().add_comment("gone", "a vanishing comment")
        app.search_index().sync()
        self.assertEqual(self.get("vanishing")["pages"]["total"], 1)
        (page / "index.html").unlink()
        page.rmdir()
        found = self.get("vanishing")
        self.assertEqual((found["pages"]["hits"], found["comments"]["hits"]), ([], []))

    def test_a_page_opted_out_since_the_last_pass_is_hidden_at_once(self):
        nested = Path(app.ROOT, "parent/nested")
        nested.mkdir(parents=True)
        (nested / "index.html").write_text("<p>aliasonly words</p>")
        Path(app.ROOT, "alias").symlink_to(nested)
        self.addCleanup(lambda: (Path(app.ROOT, "alias").unlink(), shutil.rmtree(Path(app.ROOT, "parent"))))
        app.store().add_comment("alias", "aliasonly comment")
        app.search_index().sync()
        found = self.get("aliasonly")
        self.assertEqual({h["slug"] for h in found["pages"]["hits"]}, {"parent", "alias"})
        self.assertEqual(len(found["comments"]["hits"]), 1)
        Path(app.ROOT, "parent/.htmlserve-ignore").touch()
        found = self.get("aliasonly")
        self.assertEqual((found["pages"], found["comments"]), ({"total": 0, "hits": []}, {"total": 0, "hits": []}),
                         "not even a count says the words are there")

    def test_hidden_pages_do_not_use_up_the_results(self):
        for name in ("quota-a", "quota-b", "quota-public"):
            Path(app.ROOT, name).mkdir()
            self.addCleanup(shutil.rmtree, Path(app.ROOT, name))
        for name in ("quota-a", "quota-b"):
            Path(app.ROOT, name, "index.html").write_text("<title>quotaword</title><p>quotaword quotaword</p>")
        Path(app.ROOT, "quota-public/index.html").write_text("<p>a lone quotaword</p>")
        app.search_index().sync()
        for name in ("quota-a", "quota-b"):
            Path(app.ROOT, name, ".htmlserve-ignore").touch()
        with patch.object(search.Index.search, "__defaults__", (1, 30, None)):
            found = self.get("quotaword")
        self.assertEqual([h["slug"] for h in found["pages"]["hits"]], ["quota-public"])
        self.assertEqual(found["pages"]["total"], 1)

    def test_a_file_that_now_leaves_its_page_is_left_out(self):
        page = Path(app.ROOT, "leaving")
        page.mkdir()
        self.addCleanup(shutil.rmtree, page)
        (page / "index.html").write_text("<p>main</p>")
        (page / "extra.html").write_text("<p>leavingword</p>")
        app.search_index().sync()
        self.assertEqual(self.get("leavingword")["pages"]["total"], 1)
        outside = Path(self.temp.name, "outside.html")
        outside.write_text("<p>leavingword outside</p>")
        (page / "extra.html").unlink()
        (page / "extra.html").symlink_to(outside)
        with patch.object(search.Index, "kick") as kick:
            found = self.get("leavingword")
        self.assertEqual(found["pages"], {"total": 0, "hits": []})
        kick.assert_called_with()  # the next pass drops it for good

    def test_hidden_files_in_a_served_page_are_neither_counted_nor_use_up_the_results(self):
        bundle = Path(app.ROOT, "bundle")
        (bundle / ".hidden").mkdir(parents=True)
        self.addCleanup(shutil.rmtree, bundle)
        (bundle / "index.html").write_text("<p>a lone bundleword</p>")
        for i in range(3):
            (bundle / f"part{i}.html").write_text("<title>bundleword</title><p>bundleword bundleword secretbundle</p>")
        app.search_index().sync()
        for i in range(3):
            (bundle / f"part{i}.html").rename(bundle / ".hidden" / f"part{i}.html")
            (bundle / f"part{i}.html").symlink_to(bundle / ".hidden" / f"part{i}.html")
        with patch.object(search.Index.search, "__defaults__", (1, 30, None)):
            found = self.get("bundleword")
        self.assertEqual([(h["slug"], h["path"]) for h in found["pages"]["hits"]], [("bundle", "index.html")])
        self.assertEqual(found["pages"]["total"], 1)
        self.assertEqual(self.get("secretbundle")["pages"], {"total": 0, "hits": []})

    def test_results_read_while_a_pass_ends_say_updating(self):
        index = app.search_index()
        index.sync()
        real = index.search
        def search_during_a_pass(q, **options):
            found = real(q, **options)
            index.passes += 1  # the pass that would have found it ended while this read
            return found
        with patch.object(index, "search", search_during_a_pass):
            self.assertTrue(self.get("iphone")["updating"])
        self.assertFalse(self.get("iphone")["updating"])

    def test_a_hit_whose_comment_changed_under_it_is_dropped_and_rebuilt(self):
        store = app.store()
        c = store.add_comment("demo", "swappedterm here")
        index = app.search_index()
        index.sync()
        with contextlib.closing(sqlite3.connect(store.path)) as db, db:
            db.execute("UPDATE comments SET created_at = created_at + 1, text = 'other' WHERE id = ?", (c["id"],))
        with patch.object(search.Index, "kick") as kick:
            found = self.get("swappedterm")
        self.assertEqual(found["comments"], {"total": 0, "hits": []})
        self.assertTrue(found["updating"])
        kick.assert_called_with()
        index.sync()
        self.assertEqual(self.get("swappedterm")["comments"]["total"], 0)

    def test_a_new_comment_asks_the_index_to_look_again(self):
        code = app.store().mint_code()
        conn = http.client.HTTPConnection(*self.server.server_address, timeout=5)
        conn.request("POST", "/html/api/pair", json.dumps({"code": code, "label": "Phone"}), WRITE)
        cookie = conn.getresponse().getheader("Set-Cookie").split(";")[0]
        conn.close()
        with patch.object(search.Index, "kick") as kick:
            status, _ = self.request("POST", "/html/api/comments", {"page": "demo", "text": "hello"},
                                     {**WRITE, "Cookie": cookie})
        self.assertEqual(status, 201)
        kick.assert_called_once_with()

    def test_a_search_after_a_quiet_spell_wakes_the_indexer_without_waiting(self):
        index = app.search_index()
        index.sync()
        index.last_pass = time.monotonic() - search.STALE_AFTER - 1
        with patch.object(search.Index, "kick") as kick:
            self.get("iphone")
        kick.assert_called_once_with()

    def test_the_gallery_is_home_and_searches(self):
        conn = http.client.HTTPConnection(*self.server.server_address, timeout=5)
        conn.request("GET", "/html/")
        body = conn.getresponse().read().decode()
        conn.close()
        self.assertIn("<title>Home</title>", body)
        self.assertIn("<h1>Home</h1>", body)
        self.assertIn('placeholder="Search pages and comments"', body)
        self.assertIn('data-base="/html"', body)
        self.assertIn('<section id="gMent" hidden><h2 class="day">Mentions', body)


if __name__ == "__main__":
    unittest.main()
