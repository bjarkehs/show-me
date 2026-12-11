import contextlib
import http.client
import json
import os
import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path

import served_html_diff as diff
import served_html_server as app
import served_html_versions
from served_html_store import Store

ORIGIN = "https://box.tail0.ts.net"
WRITE = {"Origin": ORIGIN, "Sec-Fetch-Site": "same-origin", "X-Served-Html": "1", "Content-Type": "application/json"}


class QuietHandler(app.Handler):
    def log_message(self, fmt, *args):
        pass


class DiffTest(unittest.TestCase):
    def test_blocks_leave_out_button_words_and_keep_words_apart(self):
        blocks, _ = diff.blocks("<p><b>7/7</b>local <button>Copy</button></p><li>a<br>b</li>")
        self.assertEqual([b["text"] for b in blocks], ["7/7 local", "a b"])

    def test_reworded_block_pairs_word_by_word(self):
        d = diff.diff("<h2>Plan</h2><p>The build is green on main.</p>", "<h2>Plan</h2><p>The build is green on main and dev.</p>")
        (hunk,) = d["hunks"]
        self.assertEqual((hunk["kind"], hunk["heading"]), ("changed", "Plan"))
        (pair,) = hunk["pairs"]
        self.assertIn(["ins", "main and dev."], pair["words"])

    def test_added_and_removed_blocks(self):
        d = diff.diff("<ul><li>Keep</li><li>Gone for good</li></ul>", "<ul><li>Keep</li></ul><p>Brand new paragraph</p>")
        pairs = [p for h in d["hunks"] for p in h["pairs"]]
        self.assertEqual({(p["old"] and p["old"]["text"], p["new"] and p["new"]["text"]) for p in pairs},
                         {("Gone for good", None), (None, "Brand new paragraph")})

    def test_inline_picture_data_is_known_by_its_content(self):
        a, b = "A" * 300, "B" * 300
        same = diff.diff(f'<img src="data:image/png;base64,{a}">', f'<img src="data:image/png;base64,{a}">')
        changed = diff.diff(f'<img src="data:image/png;base64,{a}">', f'<img src="data:image/png;base64,{b}">')
        self.assertEqual((same["hunks"], changed["images"]["changed"]), ([], 1))

    def test_picture_files_are_known_by_their_bytes(self):
        with tempfile.TemporaryDirectory() as old, tempfile.TemporaryDirectory() as new:
            Path(old, "pic.png").write_bytes(b"before")
            Path(new, "pic.png").write_bytes(b"after")
            page = '<img src="pic.png" alt="Board">'
            d = diff.diff(page, page, diff.file_pictures(old), diff.file_pictures(new))
            (hunk,) = d["hunks"]
            self.assertTrue(hunk["pairs"][0]["image"])
            # Outside the version, or not a file there: the address stands in.
            outside = diff.file_pictures(new)
            self.assertEqual(outside("../pic.png"), diff.src_key("../pic.png"))
            self.assertEqual(outside("/abs.png"), diff.src_key("/abs.png"))

    def test_cache_makes_each_comparison_once(self):
        cache, calls = diff.Cache(size=2), []
        make = lambda k: lambda: calls.append(k) or k
        for k in ("a", "a", "b", "c", "a"):
            cache.get(k, make(k))
        self.assertEqual(calls, ["a", "b", "c", "a"])


class SeenStoreTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = os.path.join(self.dir.name, "state.db")

    def test_pages_saved_before_seen_was_kept_count_as_seen_at_their_newest(self):
        Store(self.path)
        with contextlib.closing(sqlite3.connect(self.path)) as db, db:  # a state file from before the seen table
            db.execute("DROP TABLE seen")
            db.executemany("INSERT INTO versions(slug, n, created_at, fingerprint, files, bytes) VALUES(?, ?, 0, 'f', 1, 1)",
                           [("old", 1), ("old", 3)])
        store = Store(self.path, clock=lambda: 500.0)
        self.assertEqual(store.seen_version("old"), 3)
        self.assertEqual(store.seen_since(), 500.0)
        self.assertIsNone(store.seen_version("other"))
        Store(self.path, clock=lambda: 900.0)  # opening it again changes nothing
        self.assertEqual(Store(self.path).seen_since(), 500.0)

    def test_seen_only_moves_forward_and_freshness_compares_with_the_newest(self):
        store = Store(self.path)
        with contextlib.closing(sqlite3.connect(self.path)) as db, db:
            db.executemany("INSERT INTO versions(slug, n, created_at, fingerprint, files, bytes) VALUES(?, ?, 0, 'f', 1, 1)",
                           [("a", 1), ("a", 2), ("b", 1)])
        self.assertEqual(store.mark_seen("a", 2), 2)
        self.assertEqual(store.mark_seen("a", 1), 2)
        self.assertEqual(store.freshness(), {"a": (2, 2), "b": (1, None)})
        self.assertEqual(app.seen_state((2, 1), 0, 0), "updated")
        self.assertEqual(app.seen_state((2, 2), 0, 0), None)
        self.assertEqual(app.seen_state((1, None), created=10, since=5), "new")
        self.assertEqual(app.seen_state((1, None), created=1, since=5), None)  # may have been read before


class ChangesRoutesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        root = Path(cls.temp.name, "pages")
        root.mkdir()
        cls.saved = (app.ROOT, app.STORE, app.PUBLIC_ORIGIN)
        app.ROOT, app.PUBLIC_ORIGIN = str(root), ORIGIN
        cls.server = app.Server(("127.0.0.1", 0), QuietHandler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        app.ROOT, app.STORE, app.PUBLIC_ORIGIN = cls.saved
        cls.temp.cleanup()

    def setUp(self):
        home = Path(self.temp.name, "state-" + self.id().rsplit(".", 1)[-1])
        home.mkdir()
        app.STORE = self.store = Store(str(home / "state.db"))
        self.page = Path(app.ROOT, "notes-" + self.id().rsplit(".", 1)[-1])
        self.slug = self.page.name

    def publish(self, body):
        self.page.mkdir(exist_ok=True)
        (self.page / "index.html").write_text(f"<title>Notes</title><body>{body}</body>")
        return served_html_versions.Versions(self.store, app.ROOT).publish(self.slug)[0]["n"]

    def request(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection(*self.server.server_address, timeout=5)
        try:
            conn.request(method, path, body=json.dumps(body).encode() if body is not None else None, headers=headers or {})
            response = conn.getresponse()
            raw = response.read()
            try:
                return response.status, json.loads(raw)
            except ValueError:
                return response.status, raw
        finally:
            conn.close()

    def pair(self):
        conn = http.client.HTTPConnection(*self.server.server_address, timeout=5)
        conn.request("POST", "/html/api/pair", json.dumps({"code": self.store.mint_code(), "label": "Phone"}), WRITE)
        cookie = conn.getresponse().getheader("Set-Cookie").split(";")[0]
        conn.close()
        return cookie

    def test_changes_default_to_the_newest_against_the_one_before(self):
        self.publish("<p>One</p>")
        self.publish("<p>One</p><p>Two</p>")
        self.publish("<p>One, edited</p><p>Two</p>")
        status, body = self.request("GET", f"/html/api/changes?page={self.slug}")
        self.assertEqual((status, body["from"], body["to"], body["title"]), (200, 2, 3, "Notes"))
        self.assertEqual(body["live"], f"/html/files/{self.slug}/")
        self.assertEqual([v["n"] for v in body["versions"]], [3, 2, 1])
        status, body = self.request("GET", f"/html/api/changes?page={self.slug}&from=1&to=3")
        self.assertEqual(len(body["hunks"]), 1)
        for query in ("from=3&to=1", "from=0&to=2", "from=1&to=9"):
            status, body = self.request("GET", f"/html/api/changes?page={self.slug}&{query}")
            self.assertEqual((status, body["error"], len(body["versions"])), (404, "no_pair", 3), query)
        status, _ = self.request("GET", "/html/api/changes?page=missing")
        self.assertEqual(status, 404)

    def test_changes_page_is_served_on_its_mount(self):
        self.publish("<p>One</p>")
        status, page = self.request("GET", f"/html/changes/{self.slug}/?from=1&to=2")
        self.assertEqual(status, 200)
        self.assertIn(b"const base='/html'", page)
        self.assertIn(b'src="/html/_shell.js"', page)
        self.assertNotIn(b"__BASE__", page)
        status, _ = self.request("GET", "/html/changes/missing/")
        self.assertEqual(status, 404)

    def test_seen_needs_a_paired_browser_and_a_saved_version(self):
        self.publish("<p>One</p>")
        status, body = self.request("POST", "/html/api/seen", {"page": self.slug, "version": 1}, WRITE)
        self.assertEqual((status, body["error"]), (401, "pairing_required"))
        cookie = self.pair()
        status, body = self.request("POST", "/html/api/seen", {"page": self.slug, "version": 7}, {**WRITE, "Cookie": cookie})
        self.assertEqual(status, 400)
        status, body = self.request("POST", "/html/api/seen", {"page": self.slug, "version": 1}, {**WRITE, "Cookie": cookie})
        self.assertEqual((status, body), (200, {"seen": 1}))

    def test_comments_say_what_to_compare_with_only_to_a_paired_browser(self):
        self.publish("<p>One</p>")
        self.publish("<p>Two</p>")
        cookie = self.pair()
        self.store.mark_seen(self.slug, 1)
        _, body = self.request("GET", f"/html/api/comments?page={self.slug}")
        self.assertIsNone(body["seen"])
        _, body = self.request("GET", f"/html/api/comments?page={self.slug}", headers={"Cookie": cookie})
        self.assertEqual(body["seen"], {"n": 1, "since": 1})

    def test_home_says_new_and_updated_to_a_paired_browser(self):
        self.store.write(lambda db: db.execute("UPDATE seen SET seen_at = ? WHERE slug = ''", (time.time() - 60,)))
        self.publish("<p>One</p>")
        cookie = self.pair()
        status, html = self.request("GET", "/html/", headers={"Cookie": cookie})
        self.assertIn(b'<span class="vs new">New</span>', html)
        self.store.mark_seen(self.slug, 1)
        self.publish("<p>Two</p>")
        _, html = self.request("GET", "/html/", headers={"Cookie": cookie})
        self.assertIn(b'<span class="vs updated">Updated</span>', html)
        _, pages = self.request("GET", "/html/api/pages", headers={"Cookie": cookie})
        self.assertEqual({p["slug"]: p["seen"] for p in pages}[self.slug], "updated")
        _, html = self.request("GET", "/html/")
        self.assertNotIn(b'class="vs', html)


if __name__ == "__main__":
    unittest.main()
