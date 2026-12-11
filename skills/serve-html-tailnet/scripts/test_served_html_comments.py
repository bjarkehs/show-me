import contextlib
import fcntl
import http.client
import io
import json
import sqlite3
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock
from datetime import datetime
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import served_html_cli as cli
import served_html_server as app
import served_html_skills
from test_served_html_skills import pick
import served_html_store
import served_html_versions
from served_html_store import Store, StoreError

ORIGIN = "https://my-mac.example.ts.net"
uid = lambda: uuid4().hex[:8]
WRITE = {"Origin": ORIGIN, "X-Served-Html": "1", "Content-Type": "application/json"}


def wait_for(check, seconds=5):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.1)
    return False


class QuietHandler(app.Handler):
    def log_message(self, fmt, *args):
        pass


class PlainHttpServer(app.Server):
    https_backend = False


class CommentsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        root = Path(cls.temp.name, "pages")
        root.mkdir()
        (root / "demo").mkdir()
        (root / "demo/index.html").write_text("<title>Demo page</title><body>Hello</body>")
        (root / "demo/.served").mkdir()
        (root / "demo/.served/secret.html").write_text("<p>state</p>")
        (root / ".hidden").mkdir()
        (root / ".hidden/index.html").write_text("hidden")
        (root / "private").mkdir()
        (root / "private/.htmlserve-ignore").touch()
        (root / "private/index.html").write_text("private")
        (root / "loose.html").write_text("<title>Loose</title>")
        cls.saved = (app.ROOT, app.STORE, app.PUBLIC_ORIGIN, cli.ROOT)
        app.ROOT = cli.ROOT = str(root)
        app.PUBLIC_ORIGIN = ORIGIN
        cls.servers = []
        for server_class in (app.Server, PlainHttpServer):
            server = server_class(("127.0.0.1", 0), QuietHandler)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            cls.servers.append(server)
        cls.server, cls.plain = cls.servers

    @classmethod
    def tearDownClass(cls):
        for server in cls.servers:
            server.shutdown()
            server.server_close()
        app.ROOT, app.STORE, app.PUBLIC_ORIGIN, cli.ROOT = cls.saved
        cls.temp.cleanup()

    def setUp(self):
        # Versions live next to the state file, so each test gets its own directory.
        home = Path(self.temp.name, "state-" + self.id().rsplit(".", 1)[-1])
        home.mkdir()
        self.state = home / "state.db"
        app.STORE = self.store = Store(str(self.state))
        # Agent identity and the current repo both come from the environment, so pin them.
        env = patch.dict(os.environ, {"SERVED_HTML_AGENT": "claude:session-a"})
        env.start()
        self.addCleanup(env.stop)
        cwd = os.getcwd()
        os.chdir(self.temp.name)
        self.addCleanup(os.chdir, cwd)

    def request(self, method, path, body=None, headers=None, server=None):
        conn = http.client.HTTPConnection(*(server or self.server).server_address, timeout=5)
        try:
            data = json.dumps(body).encode() if isinstance(body, dict) else body
            conn.request(method, path, body=data, headers=headers or {})
            response = conn.getresponse()
            raw = response.read()
            try:
                payload = json.loads(raw)
            except ValueError:
                payload = raw
            return response.status, dict(response.getheaders()), payload
        finally:
            conn.close()

    def pair(self, label="Phone"):
        code = self.store.mint_code()
        status, headers, body = self.request("POST", "/html/api/pair", {"code": code, "label": label}, WRITE)
        self.assertEqual(status, 200, body)
        return headers["Set-Cookie"].split(";")[0]

    def comment(self, cookie, **fields):
        body = {"page": "demo", "text": "Please shorten the intro", **fields}
        return self.request("POST", "/html/api/comments", body, {**WRITE, "Cookie": cookie})

    def raw(self, head):
        with socket.create_connection(self.server.server_address, timeout=5) as conn:
            conn.sendall(head.encode())
            return b"".join(iter(lambda: conn.recv(65536), b""))

    def test_answers_only_under_its_own_names(self):
        port = self.server.server_address[1]
        name = ORIGIN.removeprefix("https://")
        own = [f"127.0.0.1:{port}", f"localhost:{port}", f"LocalHost:{port}", f"[::1]:{port}",
               name, name.upper(), name + ".", f"{name}:443", f"{name}:{port}", f"my-mac:{port}"]
        foreign = ["evil.example", f"evil.example:{port}", f"127.0.0.1.evil.example:{port}", f"localhost.evil.example:{port}",
                   f"{name}.evil.example", f"evil.{name}", f"evil{name}", "example.ts.net", "my-mac", "", "127.0.0.1", "localhost",
                   f"127.0.0.1:{port + 1}", f"{name}:444", f"127.0.0.2:{port}", f"0.0.0.0:{port}", f"100.64.0.9:{port}",
                   f"evil@127.0.0.1:{port}", f"127.0.0.1:{port}@evil.example", f"127.0.0.1:{port}, evil.example",
                   f"127.0.0.1:{port}/", f"127.0.0.1:{port}x", "[", f"[::2]:{port}", "caf\u00e9.example".encode("latin-1")]
        paths = ["/", "/html/", "/files/demo/", "/html/files/demo/", "/html/files/loose.html", "/html/_shell.js", "/html/api/me",
                 "/html/api/pages", "/html/api/comments?page=demo", "/html/api/search?q=demo", "/html/changes/demo/"]
        with patch.object(app, "detect_public_origin", return_value=ORIGIN):
            for host in own:
                for path in paths:
                    with self.subTest(host=host, path=path):
                        self.assertEqual(self.request("GET", path, headers={"Host": host})[0], 200)
            for host in foreign:
                for method, path in [("GET", p) for p in paths] + [("HEAD", "/html/"), ("PUT", "/"), ("OPTIONS", "/")]:
                    with self.subTest(host=host, method=method, path=path):
                        status, headers, body = self.request(method, path, headers={"Host": host})
                        self.assertEqual((status, headers["Content-Type"]), (403, "text/plain; charset=utf-8"))
                        # The answer goes to whoever asked, so it names neither the machine nor its pages.
                        self.assertNotIn(name.encode(), body)
                        self.assertNotIn(b"Demo", body)

    def test_nothing_is_answered_to_the_open_internet(self):
        name = ORIGIN.removeprefix("https://")
        with patch.object(app, "detect_public_origin", return_value=ORIGIN):
            for method, path in (("GET", "/html/"), ("GET", "/html/files/demo/"), ("GET", "/html/_shell.js"), ("POST", "/html/api/pair")):
                with self.subTest(path=path):
                    status, _, body = self.request(method, path, headers={"Host": name, "Tailscale-Funnel-Request": "?1"})
                    self.assertEqual(status, 403)
                    self.assertNotIn(b"Demo", body)

    def test_a_request_names_exactly_one_host(self):
        host = f"Host: 127.0.0.1:{self.server.server_address[1]}\r\n"
        with patch.object(app, "detect_public_origin", return_value=ORIGIN):
            self.assertIn(b" 200 ", self.raw(f"GET /html/api/me HTTP/1.1\r\n{host}\r\n").split(b"\r\n")[0])
            for headers in ("", host + "Host: evil.example\r\n", "Host: evil.example\r\n" + host):
                with self.subTest(headers=headers):
                    self.assertIn(b" 403 ", self.raw(f"GET /html/api/me HTTP/1.1\r\n{headers}\r\n").split(b"\r\n")[0])

    def test_writes_are_refused_under_a_foreign_name(self):
        cookie = self.pair()
        body = {"page": "demo", "text": "From another site"}
        with patch.object(app, "detect_public_origin", return_value=ORIGIN):
            for path in ("pair", "comments", "read", "seen", "archive"):
                with self.subTest(path=path):
                    status, headers, _ = self.request("POST", "/html/api/" + path, body,
                                                      {**WRITE, "Cookie": cookie, "Host": "evil.example"})
                    self.assertEqual((status, headers["Content-Type"]), (403, "text/plain; charset=utf-8"))
            self.assertEqual(self.store.thread("demo"), [])
            # What Tailscale Serve passes on: the phone's own Host, no port.
            own = {**WRITE, "Cookie": cookie, "Host": ORIGIN.removeprefix("https://")}
            self.assertEqual(self.request("POST", "/html/api/comments", body, own)[0], 201)

    def test_the_tailnet_address_is_its_own_name_where_the_request_arrived(self):
        with patch.object(app, "detect_public_origin", return_value=ORIGIN):
            self.assertTrue(app.own_host(["100.64.0.1:8799"], 8799, "100.64.0.1"))
            self.assertFalse(app.own_host(["100.64.0.2:8799"], 8799, "100.64.0.1"))
            self.assertFalse(app.own_host(["100.64.0.1:8800"], 8799, "100.64.0.1"))

    def test_a_renamed_machine_is_let_in_under_its_new_name(self):
        renamed = "https://renamed.example.ts.net"
        host = {"Host": "renamed.example.ts.net"}
        self.addCleanup(setattr, app, "PUBLIC_ORIGIN", ORIGIN)
        with patch.object(app, "_names_checked", float("-inf")), \
                patch.object(app, "detect_public_origin", return_value=renamed) as look:
            self.assertEqual(self.request("GET", "/html/", headers=host)[0], 200)
            look.assert_called_once_with()
            code = self.store.mint_code()
            status, _, body = self.request("POST", "/html/api/pair", {"code": code, "label": "Phone"},
                                           {**WRITE, **host, "Origin": renamed})
            self.assertEqual(status, 200, body)

    def test_a_server_that_started_before_tailscale_learns_its_name(self):
        self.addCleanup(setattr, app, "PUBLIC_ORIGIN", ORIGIN)
        app.PUBLIC_ORIGIN = None
        host = {"Host": ORIGIN.removeprefix("https://")}
        with patch.object(app, "detect_public_origin", side_effect=[None, ORIGIN]):
            with patch.object(app, "_names_checked", float("-inf")):
                self.assertEqual(self.request("GET", "/html/", headers=host)[0], 403)
            self.assertEqual(self.request("GET", "/html/api/me", headers={"Host": f"127.0.0.1:{self.server.server_address[1]}"})[0], 200)
            with patch.object(app, "_names_checked", float("-inf")):
                self.assertEqual(self.request("GET", "/html/", headers=host)[0], 200)

    def test_an_odd_answer_from_tailscale_is_no_name(self):
        foreign = {"Host": "evil.example"}
        for out in ('{"Self":null}', '{"Self":{"DNSName":null}}', '{"Self":[]}', "[]", "null", "", "{"):
            with self.subTest(out=out), patch.object(app, "_names_checked", float("-inf")), \
                    patch.object(app.subprocess, "run", return_value=unittest.mock.Mock(stdout=out)) as run:
                self.assertEqual(self.request("GET", "/html/", headers=foreign)[0], 403)
                asked = run.call_count
                self.assertEqual(self.request("GET", "/html/", headers=foreign)[0], 403)
                self.assertEqual(run.call_count, asked, "a failed lookup counts as one too")
                self.assertEqual(app.PUBLIC_ORIGIN, ORIGIN)

    def test_a_slow_lookup_neither_forgets_a_name_nor_holds_up_readers(self):
        self.addCleanup(setattr, app, "PUBLIC_ORIGIN", ORIGIN)
        app.PUBLIC_ORIGIN = None
        looking, go = threading.Event(), threading.Event()
        local = f"127.0.0.1:{self.server.server_address[1]}"

        def slow():
            looking.set()
            go.wait(5)

        with patch.object(app, "_names_checked", float("-inf")), patch.object(app, "detect_public_origin", side_effect=slow):
            reader = threading.Thread(target=app.recheck_public_origin, args=(0, 0))
            reader.start()
            self.assertTrue(looking.wait(5))
            began = time.monotonic()
            code = self.store.mint_code()
            status, _, body = self.request("POST", "/html/api/pair", {"code": code, "label": "Mac"},
                                           {**WRITE, "Origin": "http://" + local})
            self.assertEqual(status, 200, body)
            self.assertLess(time.monotonic() - began, 1)
            app.PUBLIC_ORIGIN = ORIGIN
            go.set()
            reader.join(5)
            self.assertEqual(app.PUBLIC_ORIGIN, ORIGIN)

    def test_an_origin_the_owner_gave_may_be_a_local_name(self):
        with patch.object(app, "PUBLIC_ORIGIN", "https://localhost"), patch.object(app, "ORIGIN_GIVEN", True):
            self.assertTrue(app.own_host(["localhost"], 8799, "127.0.0.1"))
            self.assertTrue(app.own_host(["localhost:8799"], 8799, "127.0.0.1"))
            self.assertFalse(app.own_host(["127.0.0.1"], 8799, "127.0.0.1"))

    def test_looking_up_its_own_name_is_rare_and_never_forgets(self):
        own, foreign = {"Host": ORIGIN.removeprefix("https://")}, {"Host": "evil.example"}
        with patch.object(app, "_names_checked", float("-inf")), \
                patch.object(app, "detect_public_origin", return_value=None) as look:
            for _ in range(5):
                self.assertEqual(self.request("GET", "/html/", headers=foreign)[0], 403)
                self.assertEqual(self.request("GET", "/html/", headers=own)[0], 200)
            look.assert_called_once_with()
        # An address the owner gave is never replaced by a looked-up one.
        with patch.object(app, "_names_checked", float("-inf")), patch.object(app, "ORIGIN_GIVEN", True), \
                patch.object(app, "detect_public_origin", return_value="https://evil.example") as look:
            self.assertEqual(self.request("GET", "/html/", headers=foreign)[0], 403)
            look.assert_not_called()

    def test_pairing_sets_a_strict_http_only_cookie(self):
        code = self.store.mint_code()
        self.assertRegex(code, r"^[A-Z2-9]{4}-[A-Z2-9]{4}$")
        status, headers, body = self.request("POST", "/html/api/pair", {"code": code.lower(), "label": " My  phone "}, WRITE)
        self.assertEqual((status, body["label"]), (200, "My phone"))
        cookie = headers["Set-Cookie"]
        for part in ("__Host-served_html_device=", "Path=/", "HttpOnly", "SameSite=Strict", "Secure"):
            self.assertIn(part, cookie)
        _, _, me = self.request("GET", "/html/api/me", headers={"Cookie": cookie.split(";")[0]})
        self.assertEqual(me, {"paired": True, "label": "My phone", "writable": True})
        status, _, body = self.request("POST", "/html/api/pair", {"code": code, "label": "Again"}, WRITE)
        self.assertEqual((status, body["error"]), (403, "invalid_code"))

    def test_comments_work_on_this_computer_without_tailscale(self):
        port = self.server.server_address[1]
        body = {"page": "demo", "text": "From the computer itself"}
        self.addCleanup(setattr, app, "PUBLIC_ORIGIN", ORIGIN)
        for known in (None, ORIGIN):
            app.PUBLIC_ORIGIN = known
            for host in (f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}"):
                with self.subTest(host=host, known=known), patch.object(app, "detect_public_origin") as look:
                    own = {**WRITE, "Host": host, "Origin": "http://" + host}
                    code = self.store.mint_code()
                    status, headers, paired = self.request("POST", "/html/api/pair", {"code": code, "label": "Mac"}, own)
                    self.assertEqual(status, 200)
                    own["X-Served-Html-Key"] = paired["key"]
                    # Browsers keep a Secure cookie only where the address is HTTPS.
                    self.assertTrue(headers["Set-Cookie"].startswith("served_html_device="))
                    self.assertNotIn("Secure", headers["Set-Cookie"])
                    cookie = headers["Set-Cookie"].split(";")[0]
                    _, _, me = self.request("GET", "/html/api/me", headers={"Host": host, "Cookie": cookie})
                    self.assertEqual(me, {"paired": True, "label": "Mac", "writable": True})
                    self.assertEqual(self.request("POST", "/html/api/comments", body, {**own, "Cookie": cookie})[0], 201)
                    look.assert_not_called()
                    for wrong in ("http://evil.example", f"http://127.0.0.1:{port + 1}", f"https://{host}", "http://127.0.0.1",
                                  f"http://127.0.0.2:{port}", "null", ""):
                        with self.subTest(origin=wrong):
                            refused = self.request("POST", "/html/api/comments", body, {**own, "Cookie": cookie, "Origin": wrong})
                            self.assertEqual(refused[0], 403)
                    # A dev server on another port of this computer is the same site, not the same origin.
                    self.assertEqual(self.request("POST", "/html/api/comments", body,
                                                  {**own, "Cookie": cookie, "Sec-Fetch-Site": "same-site"})[0], 403)

    def test_a_cookie_another_local_port_saw_cannot_write(self):
        # A browser sends a cookie to every port of 127.0.0.1, so any server there the user visits gets it.
        local = f"127.0.0.1:{self.server.server_address[1]}"
        own = {**WRITE, "Host": local, "Origin": "http://" + local}
        _, headers, paired = self.request("POST", "/html/api/pair", {"code": self.store.mint_code(), "label": "Mac"}, own)
        stolen = headers["Set-Cookie"].split(";")[0]
        self.assertNotIn(paired["key"], headers["Set-Cookie"])
        own["Cookie"] = stolen
        for path, body in (("comments", {"page": "demo", "text": "x"}), ("archive", {"page": "demo", "archived": True}),
                           ("read", {"page": "demo"}), ("seen", {"page": "demo", "version": 1})):
            for key in (None, "", "1", stolen.split("=")[1], "caf\u00e9"):
                with self.subTest(path=path, key=key):
                    extra = {} if key is None else {"X-Served-Html-Key": key}
                    status, _, body_ = self.request("POST", "/html/api/" + path, body, {**own, **extra})
                    self.assertEqual((status, body_["error"]), (401, "pairing_required"))
        # Nor when it is sent the way a browser paired over HTTPS would: whoever has it need not use a browser.
        value = stolen.split("=")[1]
        for cookie in (f"__Host-served_html_device={value}", f"{stolen}; __Host-served_html_device={value}"):
            for to in ({"Host": local}, {"Host": ORIGIN.removeprefix("https://")}):
                for origin in (ORIGIN, "http://" + local):
                    with self.subTest(cookie=cookie, to=to, origin=origin):
                        status, _, _ = self.request("POST", "/html/api/comments", {"page": "demo", "text": "x"},
                                                    {**WRITE, **to, "Origin": origin, "Cookie": cookie})
                        self.assertIn(status, (401, 403))
        self.assertEqual(self.store.thread("demo"), [])
        own["X-Served-Html-Key"] = paired["key"]
        self.assertEqual(self.request("POST", "/html/api/comments", {"page": "demo", "text": "x"}, own)[0], 201)

    def test_a_page_that_lost_its_key_is_told_it_is_not_paired(self):
        local = f"127.0.0.1:{self.server.server_address[1]}"
        own = {**WRITE, "Host": local, "Origin": "http://" + local}
        _, headers, paired = self.request("POST", "/html/api/pair", {"code": self.store.mint_code(), "label": "Mac"}, own)
        read = {"Host": local, "Cookie": headers["Set-Cookie"].split(";")[0]}
        for key, expected in ((paired["key"], True), ("", False), ("wrong", False)):
            _, _, me = self.request("GET", "/html/api/me", headers={**read, "X-Served-Html-Key": key})
            self.assertEqual(me["paired"], expected)
        # Home is rendered without it: its New and Updated chips need only know the browser.
        self.assertTrue(self.request("GET", "/html/api/me", headers=read)[2]["paired"])
        self.store.revoke(self.store.devices()[0]["id"])
        for extra in ({}, {"X-Served-Html-Key": paired["key"]}):
            self.assertFalse(self.request("GET", "/html/api/me", headers={**read, **extra})[2]["paired"])

    def test_pairing_over_https_needs_no_key(self):
        _, _, paired = self.request("POST", "/html/api/pair", {"code": self.store.mint_code(), "label": "Phone"}, WRITE)
        self.assertEqual(paired, {"paired": True, "label": "Phone"})

    def test_the_local_address_opens_nothing_under_the_public_name(self):
        port = self.server.server_address[1]
        code, local = self.store.mint_code(), f"127.0.0.1:{port}"
        _, headers, paired = self.request("POST", "/html/api/pair", {"code": code, "label": "Mac"},
                                          {**WRITE, "Host": local, "Origin": "http://" + local})
        cookie = headers["Set-Cookie"].split(";")[0]
        public = {**WRITE, "Host": ORIGIN.removeprefix("https://"), "Cookie": cookie, "X-Served-Html-Key": paired["key"]}
        body = {"page": "demo", "text": "x"}
        self.assertEqual(self.request("POST", "/html/api/comments", body, {**public, "Origin": "http://" + local})[0], 403)
        # The plain cookie counts only where it was set: under the public name anyone's http:// page could plant one.
        self.assertEqual(self.request("POST", "/html/api/comments", body, public)[0], 401)
        self.assertEqual(self.store.thread("demo"), [])

    def test_code_dies_after_five_wrong_guesses(self):
        code = self.store.mint_code()
        for _ in range(5):
            status, _, _ = self.request("POST", "/html/api/pair", {"code": "AAAA-AAAA", "label": "x"}, WRITE)
            self.assertEqual(status, 403)
        status, _, _ = self.request("POST", "/html/api/pair", {"code": code, "label": "x"}, WRITE)
        self.assertEqual(status, 403)

    def test_expired_code_and_rate_limit(self):
        now = [1000.0]
        store = Store(str(self.state), clock=lambda: now[0])
        code = store.mint_code()
        now[0] += served_html_store.CODE_TTL + 1
        with self.assertRaises(StoreError):
            store.redeem(code, "late")
        code = store.mint_code()
        for _ in range(served_html_store.PAIR_ATTEMPTS_PER_MINUTE):
            with contextlib.suppress(StoreError):
                store.redeem("WRONG", "x")
        with self.assertRaises(StoreError) as caught:
            store.redeem(code, "x")
        self.assertEqual(caught.exception.code, "rate_limited")

    def test_writes_are_refused_off_the_https_mount_and_from_other_origins(self):
        code = self.store.mint_code()
        cases = [
            ("/api/pair", WRITE, None),
            ("/html/api/pair", WRITE, self.plain),
            ("/html/api/pair", {**WRITE, "Origin": "https://evil.example"}, None),
            ("/html/api/pair", {**WRITE, "Sec-Fetch-Site": "cross-site"}, None),
            ("/html/api/pair", {"Origin": ORIGIN, "Content-Type": "application/json"}, None),
        ]
        for path, headers, server in cases:
            with self.subTest(path=path, headers=headers, plain=server is not None):
                status, _, body = self.request("POST", path, {"code": code, "label": "x"}, headers, server)
                self.assertEqual(status, 403, body)
        _, _, me = self.request("GET", "/html/api/me", server=self.plain)
        self.assertFalse(me["writable"])
        # The code is still valid: refused requests never reach the store.
        self.assertEqual(self.request("POST", "/html/api/pair", {"code": code, "label": "x"}, WRITE)[0], 200)

    def test_bad_bodies(self):
        cookie = self.pair()
        for body, headers in ((b"not json", {**WRITE, "Cookie": cookie}),
                              (b"[1]", {**WRITE, "Cookie": cookie}),
                              (b"x" * (app.MAX_BODY + 1), {**WRITE, "Cookie": cookie}),
                              (b'{"page":"demo","text":"x"}', {**WRITE, "Content-Type": "text/plain", "Cookie": cookie})):
            with self.subTest(body=body[:20]):
                self.assertEqual(self.request("POST", "/html/api/comments", body, headers)[0], 400)

    def test_comment_needs_a_paired_browser(self):
        status, _, body = self.comment("__Host-served_html_device=nope")
        self.assertEqual((status, body["error"]), (401, "pairing_required"))
        cookie = self.pair()
        device = next(d for d in self.store.devices())
        self.store.revoke(device["id"])
        self.assertEqual(self.comment(cookie)[0], 401)

    def test_comment_round_trip_and_idempotent_retry(self):
        cookie = self.pair()
        status, _, body = self.comment(cookie, quote="the intro", path="index.html", client_id="draft-1")
        self.assertEqual(status, 201, body)
        first = body["comment"]
        self.assertEqual((first["author"], first["quote"], first["handled"]), ("you", "the intro", False))
        status, _, again = self.comment(cookie, quote="the intro", path="index.html", client_id="draft-1")
        self.assertEqual(again["comment"]["id"], first["id"])
        self.store.add_comment("demo", "Done, see v2", author="agent", reply_to=first["id"], holder="claude:a")
        status, _, thread = self.request("GET", "/html/api/comments?page=demo")
        self.assertEqual(status, 200)
        self.assertEqual([c["author"] for c in thread["comments"]], ["you", "agent"])
        self.assertEqual(thread["comments"][1]["reply_to"], first["id"])
        self.assertNotIn("device_id", thread["comments"][0])
        self.assertEqual(self.comment(cookie, page="loose.html")[0], 201)

    def test_comments_only_target_real_visible_pages(self):
        cookie = self.pair()
        for page in ("missing", ".hidden", "private", "demo/.served", "../etc", "", None, 7):
            with self.subTest(page=page):
                self.assertEqual(self.comment(cookie, page=page)[0], 404)
                if isinstance(page, str):
                    self.assertEqual(self.request("GET", "/html/api/comments?page=" + page)[0], 404)
        self.assertEqual(self.comment(cookie, text=" ")[0], 400)
        self.assertEqual(self.comment(cookie, text="x" * (served_html_store.MAX_TEXT + 1))[0], 400)

    def test_dot_paths_are_never_served(self):
        for path in ("/html/files/demo/.served/secret.html", "/html/files/.hidden/", "/html/files/.hidden/index.html",
                     "/files/demo/%2Eserved/secret.html"):
            with self.subTest(path=path):
                self.assertEqual(self.request("GET", path)[0], 404)
        self.assertEqual(self.request("GET", "/html/files/demo/")[0], 200)

    def stamp(self, slug, path=""):
        """The data-* attributes the live page was served with; both injected scripts must agree."""
        body = self.request("GET", f"/html/files/{slug}/{path}")[2].decode()
        tags = [dict(re.findall(r'data-(\w+)="([^"]*)"', t)) for t in re.findall(r'<script src="/html/_\w+\.js"[^>]*>', body)]
        self.assertEqual(len(tags), 2)
        self.assertEqual(tags[0], tags[1])
        return tags[0]

    def test_pages_load_the_comments_script(self):
        status, _, body = self.request("GET", "/html/files/demo/")
        self.assertRegex(body.decode(), r'<script src="/html/_comments.js" data-revision="\w+" defer></script>')
        served_html_versions.Versions(self.store, app.ROOT).publish("demo")
        self.assertEqual(self.stamp("demo")["version"], "1", "the live page says which version it is")
        _, _, body = self.request("GET", "/html/v/demo/1/")
        self.assertIn(b'<script src="/html/_comments.js" defer></script>', body, "a saved version never changes")
        status, headers, body = self.request("GET", "/html/_comments.js")
        self.assertEqual((status, headers["Content-Type"]), (200, "application/javascript; charset=utf-8"))
        self.assertIn(b"X-Served-Html", body)

    def test_only_html_pays_for_the_page_stamp(self):
        self.page("styled", {"index.html": "<title>S</title>", "app.css": "p{}"})
        with patch.object(app, "live_stamp", wraps=app.live_stamp) as stamp:
            self.assertEqual(self.request("GET", "/html/files/styled/app.css")[0], 200)
            self.assertEqual(self.request("HEAD", "/html/files/styled/app.css")[0], 200)
            self.assertEqual(stamp.call_count, 0)
            self.request("GET", "/html/files/styled/")
            self.assertEqual(stamp.call_count, 2, "once before the read and once after")

    def test_a_rewrite_during_the_read_claims_no_version(self):
        stamps = iter([{"revision": "a", "version": 1}, {"revision": "b", "version": 2}])
        body, served = app.read_stamped(lambda: b"old bytes", lambda: next(stamps))
        self.assertEqual((body, served), (b"old bytes", {"revision": "a", "version": None}))
        steady = lambda: {"revision": "a", "version": 1}
        self.assertEqual(app.read_stamped(lambda: b"x", steady)[1], {"revision": "a", "version": 1})

    def test_a_live_folder_listing_is_stamped_like_a_page(self):
        self.page("folder", {"child.html": "<title>Child</title>"})
        self.assertNotIn("version", self.stamp("folder"))
        served_html_versions.Versions(self.store, app.ROOT).publish("folder")
        self.assertEqual(self.stamp("folder")["version"], "1")

    def run_cli(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = cli.main(["--state", str(self.state), *args])
        return code, out.getvalue()

    def test_agent_cli_pending_reply_and_ack(self):
        code, out = self.run_cli("pending")
        self.assertEqual((code, out.strip()), (0, "Nothing pending."))
        mine = self.store.add_comment("demo", "Make the table sortable", quote="Results")
        code, out = self.run_cli("pending")
        self.assertIn("demo  1 open", out)
        self.assertIn("Demo page", out)
        code, out = self.run_cli("comments", "demo")
        self.assertIn(f"#{mine['id']}", out)
        self.assertIn("> Results", out)
        self.assertIn("[open]", out)
        code, out = self.run_cli("reply", "demo", str(mine["id"]), "Done in v2")
        self.assertEqual(code, 0, out)
        code, out = self.run_cli("ack", "demo", str(mine["id"]), "--note", "Sortable since v2")
        self.assertIn(f"HANDLED=#{mine['id']}", out)
        self.assertEqual(self.run_cli("pending")[1].strip(), "Nothing pending.")
        thread = self.store.thread("demo")
        self.assertEqual(thread[0]["outcome"], "Sortable since v2")
        self.assertEqual(thread[1]["author"], "agent")
        code, out = self.run_cli("ack", "loose.html", str(mine["id"]))
        self.assertEqual(code, 1)
        code, out = self.run_cli("reply", "demo", "999", "nope")
        self.assertEqual(code, 1)

    def test_wait_returns_open_comments_or_times_out(self):
        code, out = self.run_cli("wait", "demo", "--timeout", "1s")
        self.assertEqual((code, out.strip()), (3, "NOTHING_NEW"))
        first = self.store.add_comment("demo", "first")
        code, out = self.run_cli("wait", "demo", "--timeout", "1s")
        self.assertEqual(code, 0)
        self.assertIn("first", out)
        code, out = self.run_cli("wait", "demo", "--after", str(first["id"]), "--timeout", "1s")
        self.assertEqual(code, 3)
        later = threading.Timer(0.5, lambda: self.store.add_comment("demo", "arrived while waiting"))
        later.start()
        started = time.monotonic()
        code, out = self.run_cli("wait", "demo", "--after", str(first["id"]), "--timeout", "10s")
        later.join()
        self.assertEqual(code, 0)
        self.assertIn("arrived while waiting", out)
        self.assertLess(time.monotonic() - started, 5)

    def test_state_must_live_outside_the_served_root(self):
        argv = ["served_html_server.py", "--root", app.ROOT, "--state", app.ROOT + "/state.db", "--bind", "127.0.0.1"]
        with patch("sys.argv", argv), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            app.main()

    def test_retry_with_edited_text_is_a_conflict_not_a_silent_success(self):
        cookie = self.pair()
        self.assertEqual(self.comment(cookie, text="A", client_id="d1")[0], 201)
        status, _, body = self.comment(cookie, text="B", client_id="d1")
        self.assertEqual((status, body["error"]), (409, "conflict"))
        self.assertEqual([c["text"] for c in self.store.thread("demo")], ["A"])

    def test_skills_are_asked_for_only_where_the_user_picked_them(self):
        cookie = self.pair()
        raw = "  🚀 $show-me, $gh-stack, $a-b, $show-me and $send-file;\n$path was pasted\n```\n$fenced\n```\n"
        mark = {"v": 2, "tokens": pick(raw, "show-me", "gh-stack", "a-b", "show-me", "send-file")}
        status, _, body = self.comment(cookie, text=raw, client_id="s1", skills=mark)
        self.assertEqual((status, body["comment"]["skills"]), (201, ["show-me", "gh-stack", "a-b", "send-file"]), body)
        self.assertEqual(body["comment"]["tokens"], mark["tokens"])
        saved = self.store.thread("demo")[0]
        self.assertEqual((saved["text"], saved["skills"]), (raw, mark), "kept as written")
        self.assertEqual(self.comment(cookie, text=raw, client_id="s1", skills=mark)[2]["comment"]["id"], saved["id"])
        status, _, body = self.comment(cookie, text=raw, client_id="s1", skills={"v": 2, "tokens": mark["tokens"][:2]})
        self.assertEqual((status, body["error"]), (409, "conflict"), "a retry must ask for the same skills")
        # Unmarked text (an old tab, a script) is plain and trimmed as before.
        status, _, body = self.comment(cookie, text="  old tab says $show-me  ")
        self.assertEqual((body["comment"]["skills"], body["comment"]["text"]), (None, "old tab says $show-me"))
        # A send the earlier composer began still lands with what it asked for then.
        status, _, body = self.comment(cookie, text="$path then $show-me", client_id="s2", skills={"v": 1, "not": ["path"]})
        self.assertEqual((status, body["comment"]["skills"], body["comment"]["tokens"]), (201, ["show-me"], []))
        for bad in ({"v": 2}, {"v": 2, "tokens": [{"at": 0, "name": "show-me"}]}, {"v": 3}, {"v": 1, "not": "path"}, "v2", []):
            with self.subTest(bad=bad):
                self.assertEqual(self.comment(cookie, text="Use $show-me", skills=bad)[0], 400)
        self.assertEqual(self.comment(cookie, text="   ", skills={"v": 2, "tokens": []})[2]["error"], "empty")
        # The agent's words and a DECIDE page's option labels never ask for anything.
        with self.assertRaises(StoreError):
            self.store.add_comment("demo", "try $show-me", author="agent", reply_to=saved["id"], holder="claude:session-a",
                                   skills={"v": 2, "tokens": [{"at": 4, "name": "show-me"}]})
        self.page("plan", {"index.html": "<title>Plan</title>v1"})
        status, _, body = self.comment(cookie, page="plan", text="# Re: Plan\n- Deploy: $deploy now", response="a1b2c3",
                                       answers={"go": {"value": "deploy", "how": "changed", "label": "$deploy now"}},
                                       seen=self.stamp("plan")["revision"], skills={"v": 2, "tokens": []})
        self.assertEqual((status, body["comment"]["skills"]), (201, None), body)

    def test_the_skill_list_is_for_paired_browsers(self):
        home = Path(self.temp.name, "home-" + uid(), ".claude/skills/show-me")
        home.mkdir(parents=True)
        (home / "SKILL.md").write_text("---\nname: show-me\ndescription: Renders pages.\n---\n")
        with patch.object(app, "SKILLS", served_html_skills.Catalogue(str(home.parents[2]))):
            self.assertEqual(self.request("GET", "/html/api/skills")[0], 401)
            _, _, body = self.request("GET", "/html/api/skills", headers={"Cookie": self.pair()})
        self.assertEqual(body, {"skills": [{"name": "show-me", "providers": ["claude"], "about": "Renders pages."}]})

    def test_the_reader_names_verified_skills_in_the_agents_spelling(self):
        home = Path(self.temp.name, "home-" + uid())
        (home / ".claude/skills/show-me").mkdir(parents=True)
        (home / ".claude/skills/show-me/SKILL.md").write_text("---\nname: show-me\n---\n")
        expand = os.path.expanduser
        resolver = patch.object(cli.os.path, "expanduser", lambda p: str(home) if p == "~" else expand(p))
        resolver.start()
        self.addCleanup(resolver.stop)
        cli.installed.cache_clear()
        self.addCleanup(cli.installed.cache_clear)
        text = "Can you $show-me this, then $gh-stak? $path is pasted"
        asked = self.store.add_comment("demo", text, skills={"v": 2, "tokens": pick(text, "show-me", "gh-stak")})
        self.store.add_comment("demo", "old $show-me")
        self.store.add_comment("demo", "earlier $show-me", skills={"v": 1, "not": []})
        _, out = self.run_cli("comments", "demo")
        self.assertIn("  skills: The user asks you to use /show-me and /gh-stak for this comment. Load each one and"
                      " take its input from the user's message above; any other $word in it is plain text", out)
        self.assertIn("  skills: not found on this machine for Claude: gh-stak.", out)
        self.assertEqual(out.count("skills:"), 3, "an unmarked comment asks for nothing")
        rows = json.loads(self.run_cli("--as", "codex:t", "--json", "comments", "demo")[1])
        self.assertEqual([r["skill_request"] for r in rows], [
            {"verified": True, "names": ["show-me", "gh-stak"], "missing": ["show-me", "gh-stak"],
             "spelled": ["$show-me", "$gh-stak"]}, None,
            {"verified": True, "names": ["show-me"], "missing": ["show-me"], "spelled": ["$show-me"]}])
        # Saved names that do not match the message, or cannot be read, are never acted on.
        for broken in ('{"v":2,"tokens":[{"at":9,"name":"show-me"}]}', '{"v":2,"tokens":[{"at":39,"name":"path"}]}',
                       '{"v":2,"tokens":"show-me"}', '{"v":1,"names":["deploy"]}', '{"v":1,"names":"show-me"}',
                       '{"v":1,"names":["show-me"],"not":[{}]}', "not json"):
            with self.subTest(broken=broken):
                with contextlib.closing(sqlite3.connect(self.state)) as db, db:
                    db.execute("UPDATE comments SET skills = ? WHERE id = ?", (broken, asked["id"]))
                code, out = self.run_cli("comments", "demo")
                self.assertEqual(code, 0, out)
                self.assertIn("skills: not verified.", out)
                self.assertNotIn("/show-me", out.split("#2")[0])
                request = json.loads(self.run_cli("--json", "comments", "demo")[1])[0]["skill_request"]
                self.assertEqual((request["verified"], request["names"], request["spelled"]), (False, [], []))
                self.assertTrue(request["error"])
                _, _, thread = self.request("GET", "/html/api/comments?page=demo")
                self.assertEqual((thread["comments"][0]["skills"], thread["comments"][0]["tokens"]), ([], []))
        # A Codex skill is Codex's alone, spelled as each agent would.
        (home / ".codex/skills/sites").mkdir(parents=True)
        (home / ".codex/skills/sites/SKILL.md").write_text("---\nname: sites\n---\n")
        cli.installed.cache_clear()
        text = "Build it with $sites"
        self.store.add_comment("demo", text, skills={"v": 2, "tokens": pick(text, "sites")})
        rows = json.loads(self.run_cli("--as", "codex:t", "--json", "comments", "demo")[1])
        self.assertEqual(rows[-1]["skill_request"],
                         {"verified": True, "names": ["sites"], "missing": [], "spelled": ["$sites"]})
        _, out = self.run_cli("comments", "demo")
        self.assertIn("  skills: The user asks you to use /sites for this comment.", out)
        self.assertIn("  skills: not found on this machine for Claude: sites.", out)

    def test_broken_unicode_is_rejected_cleanly(self):
        cookie = self.pair()
        raw = b'{"page":"demo","text":"ok","quote":"x\\ud83d"}'
        status, _, body = self.request("POST", "/html/api/comments", raw, {**WRITE, "Cookie": cookie})
        self.assertEqual((status, body["error"]), (400, "invalid_text"))
        raw = b'{"page":"demo","text":"ok","path":"\\ud83d"}'
        self.assertEqual(self.request("POST", "/html/api/comments", raw, {**WRITE, "Cookie": cookie})[0], 400)

    def test_reply_to_a_reply_joins_the_root_thread(self):
        root = self.store.add_comment("demo", "root")
        first = self.store.add_comment("demo", "first", author="agent", reply_to=root["id"], holder="claude:a")
        second = self.store.add_comment("demo", "correction", author="agent", reply_to=first["id"], holder="claude:a")
        self.assertEqual(second["reply_to"], root["id"])
        # Rows nested deeper by older versions still resolve to their root.
        with contextlib.closing(sqlite3.connect(self.state)) as db, db:
            db.execute("UPDATE comments SET reply_to = ? WHERE id = ?", (first["id"], second["id"]))
        third = self.store.add_comment("demo", "third", author="agent", reply_to=second["id"], holder="claude:a")
        self.assertEqual(third["reply_to"], root["id"])
        code, out = self.run_cli("comments", "demo")
        self.assertIn("correction", out)
        self.assertIn("third", out)
        code, out = self.run_cli("comments", "demo")
        self.assertIn("correction", out)

    def test_symlinks_cannot_expose_hidden_paths(self):
        root = Path(app.ROOT)
        (root / "demo/assets").symlink_to(root / "demo/.served")
        (root / "aliased").symlink_to(root / ".hidden")
        try:
            for path in ("/html/files/demo/assets/secret.html", "/html/files/aliased/", "/html/files/aliased/index.html"):
                with self.subTest(path=path):
                    self.assertEqual(self.request("GET", path)[0], 404)
        finally:
            (root / "demo/assets").unlink()
            (root / "aliased").unlink()

    def test_wait_after_prints_only_newer_comments(self):
        old = self.store.add_comment("demo", "older and deferred")
        self.store.add_comment("demo", "newer one")
        code, out = self.run_cli("wait", "demo", "--after", str(old["id"]), "--timeout", "1s")
        self.assertEqual(code, 0)
        self.assertIn("newer one", out)
        self.assertNotIn("older and deferred", out)

    def test_global_options_work_after_the_subcommand_and_through_htmlserve(self):
        root = self.store.add_comment("demo", "via wrapper")
        code, out = self.run_cli("reply", "demo", str(root["id"]), "--", "--json")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.store.thread("demo")[-1]["text"], "--json")
        code, out = self.run_cli("comments", "demo", "--json")
        self.assertEqual(json.loads(out)[0]["text"], "via wrapper")
        env = {**os.environ, "SERVED_HTML_STATE": str(self.state), "SERVED_HTML_ROOT": app.ROOT}
        done = subprocess.run(["bash", str(Path(__file__).with_name("htmlserve.sh")), "pending", "--json"],
                              capture_output=True, text=True, env=env, timeout=30, cwd=self.temp.name)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout)[0]["slug"], "demo")

    def as_agent(self, agent, *args):
        return self.run_cli("--as", agent, *args)

    def test_the_claim_is_the_only_lock(self):
        mine = self.store.add_comment("demo", "Rename the section")
        code, out = self.run_cli("reply", "demo", str(mine["id"]), "On it")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.store.page("demo")["claimed_by"], "claude:session-a")
        code, out = self.as_agent("codex:other", "reply", "demo", str(mine["id"]), "Me too")
        self.assertEqual(code, 1)
        self.assertIn("claimed by claude:session-a", out)
        self.assertEqual(self.as_agent("codex:other", "ack", "demo", str(mine["id"]))[0], 1)
        self.assertEqual(self.as_agent("codex:other", "claim", "demo")[0], 1)
        code, out = self.as_agent("codex:other", "claim", "demo", "--takeover")
        self.assertEqual(code, 1)
        self.assertIn("--because", out)
        code, out = self.as_agent("codex:other", "claim", "demo", "--takeover", "--because", "the user asked me to pick it up")
        self.assertEqual(code, 0, out)
        self.assertIn("CLAIMED=demo", out)
        self.assertIn("Rename the section", out)
        page = self.store.page("demo")
        self.assertEqual((page["claimed_by"], page["claim_reason"]), ("codex:other", "the user asked me to pick it up"))
        # The old holder's claim stops working.
        code, out = self.run_cli("ack", "demo", str(mine["id"]))
        self.assertEqual(code, 1)
        self.assertIsNone(self.store.thread("demo")[0]["handled_at"])
        self.assertEqual(self.as_agent("codex:other", "release", "demo")[0], 0)
        self.assertEqual(self.run_cli("ack", "demo", str(mine["id"]))[0], 0)

    def test_claiming_several_pages_is_all_or_nothing(self):
        self.assertEqual(self.as_agent("codex:other", "claim", "loose.html")[0], 0)
        code, out = self.run_cli("claim", "demo", "loose.html")
        self.assertEqual(code, 1)
        self.assertIn("Nothing was claimed", out)
        self.assertIsNone(self.store.page("demo")["claimed_by"])
        code, out = self.run_cli("claim", "no-such-page")
        self.assertEqual(code, 1)
        self.assertIsNone(self.store.page("no-such-page")["created_at"])

    def test_done_waits_for_open_input_and_new_input_reopens(self):
        first = self.store.add_comment("demo", "Is the table final?")
        code, out = self.run_cli("done", "demo", "Shipped")
        self.assertEqual(code, 1)
        self.assertIn(f"#{first['id']}", out)
        self.assertIsNone(self.store.page("demo")["done_at"])
        self.assertEqual(self.run_cli("ack", "demo", str(first["id"]), "--note", "Yes")[0], 0)
        code, out = self.run_cli("done", "demo", "Table shipped in v3")
        self.assertEqual((code, out.strip()), (0, "DONE=demo"))
        page = self.store.page("demo")
        self.assertEqual(page["done_reason"], "Table shipped in v3")
        self.assertIsNone(page["claimed_by"], "done gives the page back")
        status, _, body = self.request("GET", "/html/api/comments?page=demo")
        self.assertEqual(body["state"]["done_reason"], "Table shipped in v3")
        self.store.add_comment("demo", "One more thing")
        self.assertIsNone(self.store.page("demo")["done_at"])
        self.assertIsNone(self.request("GET", "/html/api/comments?page=demo")[2]["state"]["done_at"])

    def test_archive_holds_until_something_new_happens_on_the_page(self):
        now = [1000.0]
        app.STORE = self.store = Store(str(self.state), clock=lambda: now[0])
        state = lambda: self.request("GET", "/html/api/archive?page=demo")[2]
        self.assertEqual(self.request("POST", "/html/api/archive", {"page": "demo", "archived": True}, WRITE)[0], 401)
        cookie = self.pair()
        headers = {**WRITE, "Cookie": cookie}
        self.assertEqual(self.request("POST", "/html/api/archive", {"page": "demo", "archived": "yes"}, headers)[0], 400)
        status, _, body = self.request("POST", "/html/api/archive", {"page": "demo", "archived": True}, headers)
        self.assertEqual((status, body["archived"], body["by"]), (200, True, "you"))
        self.assertEqual((state()["archived"], state()["paired"]), (True, False))
        pages = {p["slug"]: p for p in self.request("GET", "/html/api/pages")[2]}
        self.assertTrue(pages["demo"]["state"]["archived"])
        home = self.request("GET", "/html/")[2].decode()
        self.assertRegex(home, r'<section data-view="archived" hidden>.*data-slug="demo"')
        self.assertIn('<a href="?archived" data-v="archived">Archived <span>1</span></a>', home)
        shelf = self.request("GET", "/html/?archived")[2].decode()
        self.assertIn('data-view="archived"><h1>', shelf)
        self.assertRegex(shelf, r'<section data-view="archived"><h2.*data-slug="demo"')
        # Anything new brings it back: a comment, and a saved version.
        now[0] += 1
        self.store.add_comment("demo", "One more thing")
        self.assertFalse(state()["archived"])
        self.assertNotIn('<section data-view="archived"', self.request("GET", "/html/")[2].decode())
        now[0] += 1
        self.request("POST", "/html/api/archive", {"page": "demo", "archived": True}, headers)
        self.assertTrue(state()["archived"])
        self.assertEqual(self.run_cli("record", "demo")[0], 0)  # the CLI's clock is the real one, far later
        self.assertFalse(state()["archived"])
        # Write order decides, not clocks: a comment whose writer read the time before the archive committed
        # still brings the page back.
        now[0] = 10 ** 12
        self.request("POST", "/html/api/archive", {"page": "demo", "archived": True}, headers)
        now[0] = 1500.0
        self.store.add_comment("demo", "Written before the archive, saved after it")
        self.assertFalse(state()["archived"])
        self.request("POST", "/html/api/archive", {"page": "demo", "archived": True}, headers)
        status, _, body = self.request("POST", "/html/api/archive", {"page": "demo", "archived": False}, headers)
        self.assertEqual((status, body), (200, {"archived": False, "at": None, "by": None}))

    def test_an_agent_archives_only_a_finished_page_it_may_hold(self):
        mine = self.store.add_comment("demo", "Is the table final?")
        code, out = self.run_cli("archive", "demo")
        self.assertEqual(code, 1)
        self.assertIn(f"#{mine['id']}", out)
        self.assertFalse(self.store.archived("demo")["archived"])
        self.assertEqual(self.run_cli("ack", "demo", str(mine["id"]), "--note", "Yes")[0], 0)
        code, out = self.as_agent("codex:other", "archive", "demo")
        self.assertEqual(code, 1)
        self.assertIn("claimed by claude:session-a", out)
        code, out = self.run_cli("archive", "demo")
        self.assertEqual((code, out.strip()), (0, "ARCHIVED=demo"))
        self.assertEqual(self.store.archived("demo")["by"], "claude:session-a")
        code, out = self.run_cli("unarchive", "demo")
        self.assertEqual((code, out.strip()), (0, "UNARCHIVED=demo"))
        self.assertFalse(self.store.archived("demo")["archived"])
        self.assertEqual(self.run_cli("archive", "nope")[0], 1)

    def test_claim_prints_the_brief_and_the_page_shows_only_the_agent_kind(self):
        code, out = self.run_cli("claim", "demo")
        self.assertIn("No brief yet", out)
        code, out = self.run_cli("brief", "demo", "Asks: keep or drop the table.\nNext: wait for the answer.")
        self.assertEqual((code, out.strip()), (0, "BRIEF=demo"))
        code, out = self.as_agent("codex:other", "brief", "demo", "hijack")
        self.assertEqual(code, 1)
        code, out = self.as_agent("codex:other", "brief", "demo")
        self.assertIn("Next: wait for the answer.", out)
        self.assertIn("claimed by claude:session-", out)
        code, out = self.run_cli("claim", "demo")
        self.assertIn("Brief (updated", out)
        status, _, body = self.request("GET", "/html/api/comments?page=demo")
        self.assertEqual(body["state"]["claimed_by"], "claude")
        self.assertNotIn("session-a", json.dumps(body))

    def test_record_and_pending_follow_the_repo_across_worktrees(self):
        git = lambda *a, cwd: subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True)
        repo, other = Path(self.temp.name, "repo-a"), Path(self.temp.name, "repo-b")
        for path in (repo, other):
            path.mkdir()
            git("init", "-q", "-b", "main", cwd=path)
            git("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "init", cwd=path)
        self.addCleanup(lambda: [subprocess.run(["rm", "-rf", str(p)]) for p in (repo, other, Path(self.temp.name, "wt"))])
        os.chdir(repo)
        with patch.dict(os.environ, {"SERVED_HTML_AGENT": "", "CLAUDE_CODE_SESSION_ID": "abc-123"}):
            code, out = self.run_cli("record", "files/demo/index.html")
        self.assertEqual((code, out.split()[0]), (0, "RECORDED=demo"))
        self.assertIn("VERSION=1", out)
        page = self.store.page("demo")
        self.assertEqual(page["creator"], "claude:abc-123")
        self.assertEqual(page["repos"][0]["branch"], "main")
        self.store.add_comment("demo", "Looks right")
        self.store.add_comment("loose.html", "No repo here")
        out = self.run_cli("pending")[1]
        self.assertIn("demo  1 open", out)
        self.assertNotIn("loose.html", out)
        self.assertIn("+1 more", out)
        git("worktree", "add", "-q", str(Path(self.temp.name, "wt")), cwd=repo)
        os.chdir(Path(self.temp.name, "wt"))
        self.assertIn("demo  1 open", self.run_cli("pending")[1])
        os.chdir(other)
        out = self.run_cli("pending")[1]
        self.assertIn("Nothing pending for repo-b.", out)
        self.assertIn("+2 more", out)
        self.assertIn("loose.html", self.run_cli("pending", "--all")[1])
        out = self.run_cli("comments", "demo")[1]
        self.assertIn("its context: claude --resume abc-123", out)
        self.assertIn("repo repo-a (main @", out)
        # A second publish never replaces the creator.
        with patch.dict(os.environ, {"SERVED_HTML_AGENT": "codex:later"}):
            self.run_cli("record", "demo")
        self.assertEqual(self.store.page("demo")["creator"], "claude:abc-123")

    def test_a_woken_waiter_is_told_when_another_agent_holds_the_page(self):
        self.store.add_comment("demo", "Ship it?")
        out = self.run_cli("wait", "demo", "--timeout", "1s")[1]
        self.assertIn("Claim it before you act: htmlserve.sh claim demo", out)
        self.as_agent("codex:other", "claim", "demo")
        code, out = self.run_cli("wait", "demo", "--timeout", "1s")
        self.assertEqual(code, 0)
        self.assertIn("CLAIMED_BY=codex:other since", out)
        code, out = self.run_cli("claim", "demo")
        self.assertEqual(code, 1)
        self.assertIn("is claimed by codex:other since 20", out)

    def test_typo_slugs_fail_without_leaving_rows(self):
        self.run_cli("claim", "demo")
        for args in (("done", "dmeo", "Finished"), ("release", "dmeo"), ("brief", "dmeo", "x"), ("claim", "dmeo")):
            with self.subTest(args=args):
                code, out = self.run_cli(*args)
                self.assertEqual(code, 1, out)
                self.assertIn("No page dmeo", out)
        self.assertFalse(self.store.known("dmeo"))
        self.assertEqual(self.store.page("demo")["claimed_by"], "claude:session-a")
        # A page deleted from disk can still be closed while it has saved state.
        self.store.add_comment("gone-page", "old")
        self.assertEqual(self.run_cli("claim", "gone-page")[0], 0)

    def test_a_claim_after_done_is_what_the_page_reports(self):
        self.run_cli("done", "demo", "Resolved")
        self.as_agent("codex:other", "claim", "demo")
        state = self.request("GET", "/html/api/comments?page=demo")[2]["state"]
        self.assertEqual((state["claimed_by"], state["done_reason"]), ("codex", "Resolved"))

    def test_identity_options_work_in_every_position_and_through_htmlserve(self):
        self.assertEqual(self.run_cli("claim", "demo", "--as=codex:eq")[0], 0)
        self.assertEqual(self.store.page("demo")["claimed_by"], "codex:eq")
        env = {**os.environ, "SERVED_HTML_STATE": str(self.state), "SERVED_HTML_ROOT": app.ROOT}
        script = str(Path(__file__).with_name("htmlserve.sh"))
        for args in (["--as", "codex:eq", "release", "demo"], ["--json", "--as=codex:w", "claim", "demo"]):
            done = subprocess.run(["bash", script, *args], capture_output=True, text=True, env=env, timeout=30,
                                  cwd=self.temp.name)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(self.store.page("demo")["claimed_by"], "codex:w")
        served_html_versions.Versions(self.store, app.ROOT).publish("demo")
        for args, expect in ((["label", "demo", "Checked"], "LABELLED=v1"), (["versions", "demo"], "“Checked”")):
            done = subprocess.run(["bash", script, *args], capture_output=True, text=True, env=env, timeout=30,
                                  cwd=self.temp.name)
            self.assertIn(expect, done.stdout, done.stderr)

    def test_repeated_global_options_keep_last_one_wins(self):
        other = Path(self.temp.name, "other-state.db")
        code, out = self.run_cli("--as=codex:first", "claim", "demo", "--as", "codex:second", "--state", str(other))
        self.assertEqual(code, 0, out)
        self.assertEqual(Store(str(other)).page("demo")["claimed_by"], "codex:second")
        self.assertIsNone(self.store.page("demo")["claimed_by"])

    def test_wrapper_options_never_reuse_the_service_label(self):
        # --label once overwrote the launchd job name; nothing may assign it after the default.
        script = Path(__file__).with_name("htmlserve.sh").read_text()
        self.assertEqual(len(re.findall(r"(?<![\w$])SERVICE_LABEL=", script)), 1)
        self.assertNotRegex(script, r"\$\{?LABEL\b")

    def test_bad_wrapper_options_stop_before_any_service_work(self):
        env = {**os.environ, "SERVED_HTML_STATE": str(self.state), "SERVED_HTML_ROOT": app.ROOT}
        script = str(Path(__file__).with_name("htmlserve.sh"))
        for args, expect in ((["--as"], "ERROR=--as needs a value"), (["--json"], "Usage:"),
                             # url is read-only, so even a broken guard cannot touch the live server.
                             (["url", "demo", "--state", "x.db"], "ERROR=--state only applies")):
            with self.subTest(args=args):
                done = subprocess.run(["bash", script, *args], capture_output=True, text=True, env=env, timeout=30,
                                      cwd=self.temp.name)
                self.assertEqual(done.returncode, 2)
                self.assertIn(expect, done.stdout)

    def test_waiter_warning_and_hints_use_one_snapshot_of_the_holder(self):
        self.store.record_page("demo", creator="claude:creator-111")
        self.store.add_comment("demo", "Ship it?")
        self.as_agent("codex:holder-222", "claim", "demo")
        released = []
        real_page = self.store.page

        def page_then_release(slug):
            page = real_page(slug)
            if not released:
                released.append(True)
                self.store.release(slug, "codex:holder-222")
            return page
        with patch.object(Store, "page", side_effect=page_then_release):
            code, out = self.run_cli("wait", "demo", "--timeout", "1s")
        self.assertEqual(code, 0, out)
        self.assertIn("CLAIMED_BY=codex:holder-222 since", out)
        self.as_agent("codex:holder-222", "claim", "demo")
        out = self.run_cli("brief", "demo")[1]
        self.assertIn("resume the holder: codex resume holder-222", out)
        self.assertIn("its context: claude --resume creator-111", out)

    def test_gallery_lifts_active_pages_and_labels_each_state(self):
        (Path(app.ROOT) / "quiet").mkdir(exist_ok=True)
        (Path(app.ROOT) / "quiet/index.html").write_text("<title>Quiet page</title>")
        self.addCleanup(lambda: __import__("shutil").rmtree(Path(app.ROOT) / "quiet"))
        mine = self.store.add_comment("demo", "Shorter please")
        self.store.add_comment("demo", "On it", author="agent", reply_to=mine["id"], holder="claude:session-a")
        later = self.store.add_comment("demo", "And a new title")
        self.store.add_comment("loose.html", "Typo in the title")
        status, _, body = self.request("GET", "/html/")
        page = body.decode()
        active, rest = page.split('id="active"', 1)[1].split("</section>", 1)
        # One chip per row, counting what the page's sheet calls Open: a replied comment is not.
        # Who holds the page is a quiet line under the title.
        self.assertIn('<span class="st wait">1 open</span></span>', active)
        self.assertIn('<span class="s"><span>Picked up by Claude</span></span>', active)
        self.assertNotIn("Claimed", page)
        self.assertIn('data-slug="loose.html"', active)
        self.assertIn('data-agent="2"', active)
        self.assertIn('<span class="st new" hidden>New reply</span>', active)
        self.assertNotIn("Quiet page", active)
        self.as_agent("codex:x", "claim", "quiet")
        self.assertIn("Picked up by Codex", self.request("GET", "/html/")[2].decode().split('id="active"', 1)[1].split("</section>", 1)[1],
                      "a claim with nothing open stays in its day")
        self.assertIn("Quiet page", rest)
        self.assertNotIn('data-slug="demo"', rest, "an active page is not listed twice")
        # Once every comment has a reply the page leaves Active, even before the agent acks them;
        # the holder is still named, since nothing is handled yet.
        self.store.add_comment("demo", "Renamed", author="agent", reply_to=later["id"], holder="claude:session-a")
        page = self.request("GET", "/html/")[2].decode()
        active, rest = page.split('id="active"', 1)[1].split("</section>", 1)
        self.assertNotIn('data-slug="demo"', active)
        demo = rest.split('data-slug="demo"', 1)[1].split("</li>", 1)[0]
        self.assertNotIn("open", demo)
        self.assertIn("Picked up by Claude", demo)
        state = {p["slug"]: p for p in self.request("GET", "/html/api/pages")[2]}["demo"]["state"]
        self.assertEqual((state["open"], state["holder"], state["done"]), (0, "claude", False))
        # Done pages leave Active and keep a quiet chip in their day.
        self.run_cli("ack", "demo", str(mine["id"]), str(later["id"]))
        self.run_cli("done", "demo", "Shortened")
        page = self.request("GET", "/html/")[2].decode()
        active, rest = page.split('id="active"', 1)[1].split("</section>", 1)
        self.assertNotIn('data-slug="demo"', active)
        self.assertIn('<span class="st done">Done</span>', rest)
        self.assertNotIn("Picked up by Claude", page, "a finished page no longer names its holder")
        pages = {p["slug"]: p for p in self.request("GET", "/html/api/pages")[2]}
        self.assertEqual(pages["loose.html"]["state"]["open"], 1)
        self.assertEqual(pages["quiet"]["state"]["claimed_by"], "codex")
        self.assertIsNone(pages["demo"]["state"]["claimed_by"])

    def test_reading_a_reply_completes_the_comment_it_answers(self):
        cookie = self.pair()
        read = lambda upto, **kw: self.request("POST", "/html/api/read", {"page": "demo", "upto": upto, **kw},
                                               {**WRITE, "Cookie": cookie})
        asked = self.store.add_comment("demo", "Shorter please")
        waiting = self.store.add_comment("demo", "And the title?")
        reply = self.store.add_comment("demo", "Shortened", author="agent", reply_to=asked["id"], holder="claude:session-a")
        self.assertEqual(self.request("POST", "/html/api/read", {"page": "demo", "upto": reply["id"]}, WRITE)[0], 401,
                         "only a paired browser can say it read a reply")
        self.assertEqual(read("x")[0], 400)
        # A reply the page had not shown yet completes nothing.
        self.assertEqual(read(reply["id"] - 1), (200, unittest.mock.ANY, {"completed": []}))
        later = self.store.add_comment("demo", "And this", author="agent", reply_to=waiting["id"], holder="claude:session-a")
        self.assertEqual(read(reply["id"])[2], {"completed": [asked["id"]]})
        self.assertEqual([c["id"] for c in self.store.open_comments("demo")], [waiting["id"]])
        thread = {c["id"]: c for c in self.request("GET", "/html/api/comments?page=demo")[2]["comments"]}
        self.assertTrue(thread[asked["id"]]["handled"])
        self.assertEqual(self.request("GET", "/html/api/comments?page=demo")[2]["state"]["read_upto"], reply["id"])
        # The newer reply is still new on every device until it is read too; then the page goes quiet.
        demo = lambda: {p["slug"]: p for p in self.request("GET", "/html/api/pages")[2]}["demo"]["state"]
        self.assertEqual(demo()["last_agent"], later["id"])
        self.assertEqual(read(10 ** 6)[2], {"completed": [waiting["id"]]}, "a mark past the newest reply is clamped")
        self.assertEqual(self.request("GET", "/html/api/comments?page=demo")[2]["state"]["read_upto"], later["id"])
        state = demo()
        self.assertEqual((state["open"], state["last_agent"], state["holder"]), (0, None, None))
        page = self.request("GET", "/html/")[2].decode()
        self.assertNotIn('data-slug="demo"', page.split('id="active"', 1)[1].split("</section>", 1)[0])
        self.assertNotIn("Picked up by", page)
        self.assertIn("Nothing pending", self.run_cli("pending", "--all")[1])
        self.assertIn("complete: the user read the reply", self.run_cli("comments", "demo", "--all")[1])
        # The agent can still add a note, and a new comment opens the page again.
        self.run_cli("ack", "demo", str(asked["id"]), "--note", "Cut to two lines")
        self.assertEqual({c["id"]: c for c in self.store.thread("demo")}[asked["id"]]["outcome"], "Cut to two lines")
        self.assertEqual(self.comment(cookie)[0], 201)
        self.assertEqual(demo()["open"], 1)

    def test_reading_never_completes_replaced_answers(self):
        cookie = self.pair()
        old = self.store.add_comment("demo", "# Re", data={"response": "aaaaaa", "answers": {"x": {"value": "1", "how": "changed"}}})
        reply = self.store.add_comment("demo", "Building", author="agent", reply_to=old["id"], holder="claude:session-a")
        new = self.store.add_comment("demo", "# Re", data={"response": "bbbbbb", "answers": {"x": {"value": "2", "how": "changed"}}})
        status, _, body = self.request("POST", "/html/api/read", {"page": "demo", "upto": reply["id"]}, {**WRITE, "Cookie": cookie})
        self.assertEqual((status, body), (200, {"completed": []}))
        rows = {c["id"]: c for c in self.store.thread("demo")}
        self.assertIsNone(rows[old["id"]]["handled_at"])
        self.assertEqual([c["id"] for c in self.store.open_comments("demo")], [new["id"]])

    def test_replies_are_signed_with_the_agent_kind_only(self):
        mine = self.store.add_comment("demo", "Shorter please")
        self.as_agent("codex:session-secret", "reply", "demo", str(mine["id"]), "Done")
        thread = self.request("GET", "/html/api/comments?page=demo")[2]["comments"]
        self.assertEqual([(c["author"], c["agent"]) for c in thread], [("you", None), ("agent", "codex")])
        self.assertNotIn("session-secret", json.dumps(thread))

    def test_a_finished_thread_stops_naming_the_holder(self):
        mine = self.store.add_comment("demo", "Shorter please")
        self.store.add_comment("demo", "On it", author="agent", reply_to=mine["id"], holder="claude:session-a")
        self.assertIn("Picked up by Claude", self.request("GET", "/html/")[2].decode())
        self.assertEqual(self.request("GET", "/html/api/comments?page=demo")[2]["state"]["holder"], "claude")
        # The claim never expires, but with every comment handled there is nothing left to wait for,
        # and the page's own sheet follows the same rule.
        self.run_cli("ack", "demo", str(mine["id"]))
        page = self.request("GET", "/html/")[2].decode()
        self.assertNotIn("Picked up by", page)
        state = self.request("GET", "/html/api/comments?page=demo")[2]["state"]
        self.assertEqual((state["claimed_by"], state["holder"]), ("claude", None))
        self.assertEqual({p["slug"]: p for p in self.request("GET", "/html/api/pages")[2]}["demo"]["state"]["claimed_by"], "claude")

    def test_the_slug_shows_only_when_titles_collide(self):
        self.assertNotIn('<span class="s"><span>demo</span>', self.request("GET", "/html/")[2].decode())
        self.page("twin", {"index.html": "<title>Demo page</title>"})
        page = self.request("GET", "/html/")[2].decode()
        self.assertIn('<span class="s"><span>demo</span></span>', page)
        self.assertIn('<span class="s"><span>twin</span></span>', page)

    def test_active_rows_name_the_day_and_others_keep_the_time(self):
        today = datetime(2026, 10, 13).date()
        at = lambda *args: datetime(*args).timestamp()
        self.assertEqual(app.relative_day(at(2026, 10, 13, 9, 5), today), "09:05")
        self.assertEqual(app.relative_day(at(2026, 10, 12, 23, 59), today), "Yesterday")
        self.assertEqual(app.relative_day(at(2026, 10, 9, 12, 0), today), "Fri")
        self.assertEqual(app.relative_day(at(2026, 9, 30, 12, 0), today), "30 Sep")
        old = at(2026, 1, 2, 3, 4)
        os.utime(Path(app.ROOT, "loose.html"), (old, old))
        self.store.add_comment("loose.html", "Typo")
        active = self.request("GET", "/html/")[2].decode().split('id="active"', 1)[1].split("</section>", 1)[0]
        self.assertIn('title="2026-01-02 03:04">2 Jan</time>', active)

    def test_gallery_survives_an_unreadable_state_file(self):
        with patch.object(Store, "page_states", side_effect=sqlite3.DatabaseError("file is not a database")):
            status, _, body = self.request("GET", "/html/")
        self.assertEqual(status, 200)
        self.assertIn("Demo page", body.decode())

    def page(self, slug, files):
        """A page of its own, so tests that rewrite it never disturb the shared demo page."""
        base = Path(app.ROOT, slug)
        self.addCleanup(shutil.rmtree, base, True)
        for rel, text in files.items():
            (base / rel).parent.mkdir(parents=True, exist_ok=True)
            (base / rel).write_text(text)
        return base

    def test_publishing_saves_a_version_only_when_the_page_changes(self):
        base = self.page("draft", {"index.html": "<title>Draft</title>one", "app.css": "p{}", "img/a.svg": "<svg/>",
                                   ".served/state.json": "{}", "build.log": "x", "bundle.zip": "x", "edit.tmp": "x"})
        outside = Path(self.temp.name, "outside.txt")
        outside.write_text("not part of the page")
        (base / "leak.txt").symlink_to(outside)
        (base / "linked").symlink_to(Path(app.ROOT, "demo"))
        self.assertEqual(self.run_cli("record", "draft")[1].splitlines()[1], "VERSION=1")
        self.assertEqual(self.run_cli("record", "draft", "--label", "First draft")[1].splitlines()[1], "VERSION=1 (unchanged)")
        saved = Path(self.state.parent, "versions/draft/1")
        self.assertEqual(sorted(str(p.relative_to(saved)) for p in saved.rglob("*") if p.is_file()),
                         ["app.css", "img/a.svg", "index.html"])
        (base / "index.html").write_text("<title>Draft</title>two")
        self.assertEqual(self.run_cli("record", "draft")[1].splitlines()[1], "VERSION=2")
        self.assertEqual((saved / "index.html").read_text(), "<title>Draft</title>one", "a version is a copy, not a link")
        code, out = self.run_cli("label", "draft", "Approved by PO")
        self.assertEqual((code, out.strip()), (0, "LABELLED=v2"))
        lines = self.run_cli("versions", "draft")[1].splitlines()
        self.assertRegex(lines[0], r"^v2  .*“Approved by PO”  3 files, .* B  \(latest\)$")
        self.assertIn("“First draft”", lines[1])
        self.assertEqual(self.run_cli("label", "draft", "7", "x")[0], 1)

    def test_old_versions_are_served_from_their_snapshot(self):
        base = self.page("plan", {"index.html": "<title>Plan</title>first", "notes/index.html": "old notes"})
        versions = served_html_versions.Versions(self.store, app.ROOT)
        versions.publish("plan")
        (base / "index.html").write_text("<title>Plan</title>second")
        (base / "notes/index.html").write_text("new notes")
        versions.publish("plan")
        status, _, body = self.request("GET", "/html/v/plan/1/")
        self.assertEqual(status, 200)
        self.assertIn(b"first", body)
        self.assertIn(b"_comments.js", body, "an old version keeps the comment shell")
        self.assertTrue(self.request("GET", "/html/v/plan/1/notes/")[2].startswith(b"old notes"))
        self.assertEqual(self.request("GET", "/html/v/plan/1/notes")[1]["Location"], "/html/v/plan/1/notes/")
        self.assertIn(b"second", self.request("GET", "/html/files/plan/")[2])
        self.assertEqual(self.request("GET", "/html/v/plan/1")[1]["Location"], "/html/v/plan/1/")
        for path in ("/html/v/plan/3/", "/html/v/plan/x/", "/html/v/.hidden/1/", "/html/v/plan/1/.staging/",
                     "/html/v/plan/1/%2e%2e/2/index.html", "/html/v/private/1/"):
            self.assertIn(self.request("GET", path)[0], (403, 404), path)
        _, _, listing = self.request("GET", "/html/api/versions?page=plan")
        self.assertEqual([(v["n"], v["url"]) for v in listing["versions"]], [(2, "/html/v/plan/2/"), (1, "/html/v/plan/1/")])
        self.assertEqual(self.request("GET", "/html/api/versions?page=private")[0], 404)
        versions.publish("loose.html")
        status, _, body = self.request("GET", "/html/v/loose.html/1/")
        self.assertEqual(status, 200)
        self.assertIn(b"<title>Loose</title>", body)

    def test_hidden_pages_have_no_versions(self):
        versions = served_html_versions.Versions(self.store, app.ROOT)
        away = Path(self.temp.name, "elsewhere")
        away.mkdir()
        (away / "index.html").write_text("outside the root")
        Path(app.ROOT, "portal").symlink_to(away)
        self.addCleanup(Path(app.ROOT, "portal").unlink)
        for slug in ("private", ".hidden", "portal", "gone", "demo/../private"):
            with self.assertRaises(StoreError, msg=slug):
                versions.publish(slug)
        # A page that opts out later takes its history with it.
        base = self.page("later", {"index.html": "v1"})
        versions.publish("later")
        self.assertEqual(self.request("GET", "/html/v/later/1/")[0], 200)
        (base / ".htmlserve-ignore").touch()
        self.assertEqual(self.request("GET", "/html/v/later/1/")[0], 404)

    def test_a_symlink_into_a_dot_folder_is_never_saved(self):
        base = self.page("leaky", {"index.html": "page", ".private/secret.txt": "secret"})
        (base / "public.txt").symlink_to(base / ".private/secret.txt")
        self.assertEqual(self.request("GET", "/html/files/leaky/public.txt")[0], 404)
        served_html_versions.Versions(self.store, app.ROOT).publish("leaky")
        self.assertEqual(self.request("GET", "/html/v/leaky/1/public.txt")[0], 404)
        self.assertFalse(Path(self.state.parent, "versions/leaky/1/public.txt").exists())

    def test_an_alias_into_a_folder_that_opts_out_loses_its_history(self):
        owner = self.page("owner", {"sub/index.html": "inner page", "page.html": "<title>Loose alias</title>"})
        for alias, target in (("alias", owner / "sub"), ("alias.html", owner / "page.html")):
            Path(app.ROOT, alias).symlink_to(target)
            self.addCleanup(Path(app.ROOT, alias).unlink)
        versions = served_html_versions.Versions(self.store, app.ROOT)
        versions.publish("alias")
        versions.publish("alias.html")
        self.assertIn(b"inner page", self.request("GET", "/html/v/alias/1/")[2])
        self.assertIn(b"Loose alias", self.request("GET", "/html/v/alias.html/1/")[2], "saved under the slug's own name")
        (owner / ".htmlserve-ignore").touch()
        for slug in ("alias", "alias.html"):
            self.assertEqual(self.request("GET", f"/html/v/{slug}/1/")[0], 404, slug)
            with self.assertRaises(StoreError, msg=slug):
                versions.publish(slug)

    def test_a_version_is_one_state_of_the_page_even_mid_edit(self):
        base = self.page("torn", {"index.html": "A"})
        real_clone, calls = served_html_versions.clone, []

        def clone_then_edit(src, dst):
            real_clone(src, dst)
            if not calls:
                calls.append(1)
                (base / "index.html").write_text("B")  # the agent saves while the copy is taken
        versions = served_html_versions.Versions(self.store, app.ROOT)
        with patch.object(served_html_versions, "clone", clone_then_edit):
            version, created = versions.publish("torn")
        self.assertEqual(Path(versions.path("torn", version["n"]), "index.html").read_text(), "B")
        (base / "index.html").write_text("A")
        self.assertTrue(versions.publish("torn")[1], "A was never saved, so it is new")

    def test_a_page_that_never_holds_still_is_not_saved(self):
        base = self.page("restless", {"a.txt": "1", "b.txt": "1", "index.html": "x"})
        real_clone, count = served_html_versions.clone, [1]

        def clone_while_editing(src, dst):
            real_clone(src, dst)
            if src.endswith("a.txt"):
                count[0] += 1
                for name in ("a.txt", "b.txt"):
                    (base / name).write_text(str(count[0]))
        versions = served_html_versions.Versions(self.store, app.ROOT)
        with patch.object(served_html_versions, "clone", clone_while_editing):
            with self.assertRaises(StoreError) as caught:
                versions.publish("restless")
            self.assertEqual(caught.exception.code, "busy")
            cookie = self.pair()
            seen = versions.revision("restless")
            status, _, body = self.comment(cookie, page="restless", text="Mid-edit", seen=seen)
        self.assertEqual((status, body["comment"]["version"]), (201, None))
        self.assertEqual(self.store.versions("restless"), [])
        self.assertEqual([p for p in Path(versions.dir, "restless").iterdir() if not p.name.startswith(".")], [])
        with self.assertRaises(StoreError):
            versions.publish("restless", expect="not-this-revision")

    def test_the_revision_notices_any_change_and_survives_vanishing_files(self):
        base = self.page("rev", {"index.html": "x", "a.css": "a", "b.css": "b"})
        versions = served_html_versions.Versions(self.store, app.ROOT)
        before = versions.revision("rev")
        newest = max(os.stat(base / n).st_mtime_ns for n in ("index.html", "a.css", "b.css"))
        (base / "a.css").unlink()
        after_delete = versions.revision("rev")
        self.assertNotEqual(after_delete, before, "a deletion that lowers no mtime still counts")
        (base / "c.css").write_text("c")
        os.utime(base / "c.css", ns=(newest - 10**9, newest - 10**9))
        self.assertNotEqual(versions.revision("rev"), after_delete, "an addition with an old mtime still counts")
        self.assertTrue(served_html_versions.revision([("gone.css", str(base / "gone.css"))]))

    def test_an_edit_that_restores_the_old_mtime_is_still_a_new_version(self):
        base = self.page("sneaky", {"index.html": "<p>AAAA</p>"})
        versions = served_html_versions.Versions(self.store, app.ROOT)
        versions.publish("sneaky")
        st = os.stat(base / "index.html")
        time.sleep(0.01)
        with open(base / "index.html", "r+") as f:  # same size, same inode
            f.write("<p>BBBB</p>")
        os.utime(base / "index.html", ns=(st.st_atime_ns, st.st_mtime_ns))
        version, created = versions.publish("sneaky")
        self.assertTrue(created)
        self.assertEqual(Path(versions.path("sneaky", version["n"]), "index.html").read_text(), "<p>BBBB</p>")

    def rewrite(self, path, data):
        """What a page builder does: the file is written anew, whether or not its bytes changed."""
        path.unlink()
        path.write_bytes(data)
        os.utime(path, ns=(0, time.time_ns() + 10**9))

    def test_a_file_rewritten_with_the_same_bytes_is_stored_once(self):
        # Clones share their blocks with what they were cloned from, so a clone of the rewritten file would store
        # it again. The last version's copy has the same bytes and is stored already.
        base = self.page("clips", {"index.html": "one", "media/a.mp4": "video A", "media/b.mp4": "video B"})
        versions = served_html_versions.Versions(self.store, app.ROOT)
        versions.publish("clips")
        (base / "index.html").write_text("two")
        self.rewrite(base / "media/a.mp4", b"video A")
        self.rewrite(base / "media/b.mp4", b"video C")  # same size, other bytes
        real_clone, sources = served_html_versions.clone, {}

        def recording(src, dst):
            sources[os.path.basename(dst)] = os.path.realpath(src)
            real_clone(src, dst)
        with patch.object(served_html_versions, "clone", recording):
            self.assertTrue(versions.publish("clips")[1])
        first, second = Path(versions.path("clips", 1)), Path(versions.path("clips", 2))
        self.assertEqual(sources, {"index.html": os.path.realpath(base / "index.html"),
                                   "a.mp4": os.path.realpath(first / "media/a.mp4"),
                                   "b.mp4": os.path.realpath(base / "media/b.mp4")})
        # Edited in place, in the live page and in a version: no other version changes with it.
        for path in (base / "media/a.mp4", second / "media/a.mp4"):
            with open(path, "r+b") as f:
                f.write(b"VIDEO")
        self.assertEqual([(v / "media/a.mp4").read_bytes() for v in (first, second)], [b"video A", b"VIDEO A"])
        # Each version is whole.
        for n, files in ((1, ("one", "video A", "video B")), (2, ("two", "VIDEO A", "video C"))):
            for rel, text in zip(("", "media/a.mp4", "media/b.mp4"), files):
                self.assertIn(text.encode(), self.request("GET", f"/html/v/clips/{n}/{rel}")[2], (n, rel))

    def test_a_large_file_rewritten_with_the_same_bytes_is_not_a_new_version(self):
        base = self.page("big", {"clip.mp4": "video"})
        versions = served_html_versions.Versions(self.store, app.ROOT)
        with patch.object(served_html_versions, "HASH_LIMIT", 1):
            versions.publish("big")
            self.rewrite(base / "clip.mp4", b"video")
            self.assertFalse(versions.publish("big")[1])
            self.rewrite(base / "clip.mp4", b"VIDEO")
            self.assertTrue(versions.publish("big")[1])
        self.assertEqual(Path(versions.path("big", 2), "clip.mp4").read_bytes(), b"VIDEO")

    def test_a_version_is_whole_when_the_last_one_has_lost_files(self):
        base = self.page("holes", {"index.html": "one", "a.css": "a", "b.css": "b"})
        versions = served_html_versions.Versions(self.store, app.ROOT)
        versions.publish("holes")
        first = Path(versions.path("holes", 1))
        (first / "a.css").unlink()
        (base / "index.html").write_text("two")
        real_clone = served_html_versions.clone

        def vanishing(src, dst):
            if os.path.realpath(src) == os.path.realpath(first / "b.css"):
                os.unlink(src)  # gone after it was compared
            real_clone(src, dst)
        with patch.object(served_html_versions, "clone", vanishing):
            versions.publish("holes")
        second = Path(versions.path("holes", 2))
        self.assertEqual({f.name: f.read_text() for f in second.iterdir()}, {"index.html": "two", "a.css": "a", "b.css": "b"})
        self.assertFalse((first / "b.css").exists(), "the last version's copy was tried")

    def test_old_versions_of_a_folder_without_an_index_list_their_files(self):
        self.page("listing", {"a.html": "<title>First</title>", "notes/b.txt": "b"})
        served_html_versions.Versions(self.store, app.ROOT).publish("listing")
        status, _, body = self.request("GET", "/html/v/listing/1/")
        self.assertEqual(status, 200)
        self.assertIn(b'href="a.html"', body)
        status, _, body = self.request("GET", "/html/v/listing/1/notes/")
        self.assertIn(b'href="/html/v/listing/1/"', body, "breadcrumbs stay inside the version")

    def test_comments_pin_the_version_they_were_written_on(self):
        base = self.page("review", {"index.html": "<title>Review</title>draft"})
        cookie = self.pair()
        first = self.stamp("review")
        self.assertNotIn("version", first)
        pin = lambda **body: self.comment(cookie, page="review", text=f"Note {uid()}", **body)[2]["comment"]["version"]
        self.assertEqual(pin(seen=first["revision"]), 1, "the live page is saved first")
        self.assertEqual(self.stamp("review")["version"], "1")
        self.assertEqual(pin(version=1), 1)
        (base / "index.html").write_text("<title>Review</title>rewritten")
        self.assertEqual(pin(version=1), 1, "a tab opened on v1 still means v1 after a rewrite")
        self.assertIsNone(pin(seen=first["revision"]), "unsaved bytes the reader saw are gone: no guess")
        self.assertEqual(pin(seen=self.stamp("review")["revision"]), 2)
        for asked in (9, True, 0, 2 ** 63, "1"):
            self.assertIsNone(pin(version=asked), asked)
        self.assertIsNone(pin(), "no stamp, no claim")
        self.assertIsNone(self.store.add_comment("review", "Raced a prune", version=7)["version"])
        _, _, thread = self.request("GET", "/html/api/comments?page=review")
        self.assertEqual(thread["version"], {"latest": 2, "revision": self.stamp("review")["revision"]})
        self.assertEqual([v["comments"] for v in self.request("GET", "/html/api/versions?page=review")[2]["versions"]], [1, 3])
        out = self.run_cli("comments", "review")[1]
        self.assertEqual(out.count("(on v1; latest is v2)"), 3)

    def test_a_failed_snapshot_still_saves_the_comment(self):
        cookie = self.pair()
        seen = self.stamp("demo")["revision"]
        with patch.object(served_html_versions.Versions, "publish", side_effect=OSError("disk full")) as publish:
            status, _, body = self.comment(cookie, text="Keep me", seen=seen)
            self.assertEqual((status, body["comment"]["version"]), (201, None))
            self.assertEqual(self.comment(cookie, text="  ", seen=seen)[0], 400)
            self.assertEqual(publish.call_count, 1, "bad input is refused before any snapshot work")

    def test_pruning_keeps_labelled_and_commented_versions(self):
        base = self.page("busy", {"index.html": "0"})
        versions = served_html_versions.Versions(self.store, app.ROOT)
        folder = Path(self.state.parent, "versions/busy")
        with patch.object(served_html_versions, "KEEP_RECENT", 2):
            for i in range(1, 7):
                (base / "index.html").write_text(str(i))
                version, _ = versions.publish("busy", label="Kept" if i == 1 else None)
                if i == 2:
                    self.store.add_comment("busy", "About this one", version=version["n"])
                    # Leftovers from killed publishers and a prune that died before deleting, plus one
                    # publisher still copying, however long it takes.
                    (folder / "99").mkdir()
                    (folder / ".staging-nolock").mkdir()
                    (folder / ".staging-dead").mkdir()
                    (folder / ".staging-dead.lock").touch()
                    (folder / ".staging-live").mkdir()
                    live = open(folder / ".staging-live.lock", "w")
                    self.addCleanup(live.close)
                    fcntl.flock(live, fcntl.LOCK_EX)
        self.assertEqual([v["n"] for v in self.store.versions("busy")], [6, 5, 2, 1])
        self.assertEqual(sorted(p.name for p in folder.iterdir()),
                         [".staging-live", ".staging-live.lock", "1", "2", "5", "6"])

    def test_an_older_state_file_gains_the_new_columns(self):
        old = Path(self.state.parent, "old.db")
        # The connection's own context manager only commits; closing it is separate.
        with contextlib.closing(sqlite3.connect(old)) as db:
            db.executescript("""
                CREATE TABLE comments(id INTEGER PRIMARY KEY, slug TEXT NOT NULL, author TEXT NOT NULL, text TEXT NOT NULL,
                  created_at REAL NOT NULL);
                CREATE TABLE versions(slug TEXT NOT NULL, n INTEGER NOT NULL, created_at REAL NOT NULL, label TEXT,
                  fingerprint TEXT NOT NULL, files INTEGER NOT NULL, bytes INTEGER NOT NULL, PRIMARY KEY(slug, n));
                INSERT INTO versions VALUES('demo', 1, 0, NULL, 'x', 1, 1);""")
        store = Store(str(old))
        with store.connect() as db:
            self.assertIn("revision", {r["name"] for r in db.execute("PRAGMA table_info(versions)")})
            self.assertTrue({"version", "agent", "data", "superseded_by"}
                            <= {r["name"] for r in db.execute("PRAGMA table_info(comments)")})
        version, created = served_html_versions.Versions(store, app.ROOT).publish("demo")
        self.assertEqual((version["n"], created), (2, True))

    def test_an_unchanged_publish_still_clears_leftovers(self):
        self.page("idle", {"index.html": "same"})
        versions = served_html_versions.Versions(self.store, app.ROOT)
        versions.publish("idle")
        folder = Path(versions.dir, "idle")
        (folder / "7").mkdir()
        (folder / ".staging-dead").mkdir()
        self.assertFalse(versions.publish("idle")[1])
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ["1"])

    def test_a_failed_folder_sweep_never_brings_rows_back(self):
        self.page("flaky", {"index.html": "0"})
        versions = served_html_versions.Versions(self.store, app.ROOT)
        versions.publish("flaky")
        self.assertEqual(self.store.prune_versions("flaky", 0, lambda kept: None), [1])

        def crash(kept):
            raise OSError("disk went away")
        (Path(app.ROOT, "flaky/index.html")).write_text("1")
        versions.publish("flaky")
        with self.assertRaises(OSError):
            self.store.prune_versions("flaky", 0, crash)
        self.assertEqual(self.store.versions("flaky"), [], "the rows were committed gone before any folder went")

    # Answers from a DECIDE page

    def answers(self, **picks):
        return {"response": "a1b2c3", "answers": {ask: {"value": v, "how": "changed"} for ask, v in picks.items()}}

    def test_newer_answers_replace_open_ones_and_never_handled_ones(self):
        add = lambda text, path="index.html", **picks: self.store.add_comment(
            "demo", text, path=path, data=self.answers(**picks))
        first = add("limit 50", limit="50")
        self.run_cli("ack", "demo", str(first["id"]), "--note", "Built 50")
        second = add("limit 500", limit="500")
        elsewhere = add("other file", path="notes.html", limit="1")
        feedback = self.store.add_comment("demo", "Plain feedback", path="index.html")
        third = add("no limit", limit="none")
        thread = {c["id"]: c for c in self.store.thread("demo")}
        self.assertIsNone(thread[first["id"]]["superseded_by"], "handled answers are history")
        self.assertEqual(thread[second["id"]]["superseded_by"], third["id"])
        self.assertIsNone(thread[elsewhere["id"]]["superseded_by"], "another file asks other questions")
        self.assertIsNone(thread[feedback["id"]]["superseded_by"], "a comment is never replaced by answers")
        self.assertEqual(thread[third["id"]]["data"]["answers"], {"limit": {"value": "none", "how": "changed"}})
        open_ids = [elsewhere["id"], feedback["id"], third["id"]]
        self.assertEqual([c["id"] for c in self.store.open_comments("demo")], open_ids)
        self.assertEqual(self.store.page_states()["demo"]["open"], 3)
        self.assertEqual(self.store.pending()[0]["open"], 3)
        code, out = self.run_cli("done", "demo", "Shipped")
        self.assertEqual(code, 1)
        self.assertIn(", ".join(f"#{i}" for i in open_ids), out)
        self.run_cli("ack", "demo", *map(str, open_ids), "--note", "Built")
        self.assertEqual(self.run_cli("done", "demo", "Shipped")[0], 0, "replaced answers never block done")

    def test_a_retried_send_matches_on_the_answers_too(self):
        once = self.store.add_comment("demo", "Same words", client_id="send-1", data=self.answers(limit="50"))
        again = self.store.add_comment("demo", "Same words", client_id="send-1", data=self.answers(limit="50"))
        self.assertEqual(again["id"], once["id"])
        self.assertIsNone(again["superseded_by"], "a retry never replaces itself")
        with self.assertRaises(StoreError) as error:
            self.store.add_comment("demo", "Same words", client_id="send-1", data=self.answers(limit="500"))
        self.assertEqual((error.exception.code, error.exception.status), ("conflict", 409))
        with self.assertRaises(StoreError):
            self.store.add_comment("demo", "Same words", client_id="send-1")

    def test_ack_refuses_replaced_answers_and_names_the_newest(self):
        ids = [self.store.add_comment("demo", f"set {n}", data=self.answers(limit=str(n)))["id"] for n in range(3)]
        code, out = self.run_cli("ack", "demo", str(ids[0]), str(ids[2]), "--note", "Built")
        self.assertEqual(code, 1)
        self.assertIn(f"#{ids[0]} was replaced by newer answers #{ids[2]}", out)
        self.assertEqual([c["id"] for c in self.store.open_comments("demo")], [ids[2]], "nothing was acked")
        self.assertEqual(self.run_cli("ack", "demo", str(ids[2]), "--note", "Built")[0], 0)

    def test_answers_are_checked_before_they_are_kept(self):
        good = {"value": "50", "how": "confirmed"}
        for data in (None, [], {"response": "XYZ123", "answers": {"a": good}}, {"response": "a1b2c3", "answers": {}},
                     {"response": "a1b2c3", "answers": {f"q{i}": good for i in range(51)}},
                     {"response": "a1b2c3", "answers": {"a": {"value": "x" * 201, "how": "changed"}}},
                     {"response": "a1b2c3", "answers": {"a": {"value": "x", "how": "guessed"}}},
                     {"response": "a1b2c3", "answers": {"a": {"value": "x", "how": "changed", "note": "n" * 2001}}},
                     {"response": "a1b2c3", "answers": {"a": "50"}}, {"response": "a1b2c3", "answers": {" ": good}},
                     {"response": "a1b2c3", "answers": {"a" * 65: good}}):
            with self.assertRaises(StoreError, msg=data) as error:
                served_html_store.answers_data(data)
            self.assertEqual(error.exception.code, "invalid_answers")
        clean = served_html_store.answers_data({"response": "a1b2c3", "answers": {"a": {
            "value": "none", "how": "none", "note": "  ", "q": "Q" * 900, "label": "L", "extra": "dropped"}}})
        self.assertEqual(clean["answers"]["a"], {"value": "none", "how": "none", "q": "Q" * 500, "label": "L"})
        with self.assertRaises(StoreError):
            self.store.add_comment("demo", "Reply", author="agent", holder="claude:a", data=self.answers(a="1"))

    def test_the_server_takes_answers_only_from_the_page_as_it_is_now(self):
        base = self.page("plan", {"index.html": "<title>Plan</title>v1"})
        cookie = self.pair()
        send = lambda **body: self.comment(cookie, page="plan", text="# Re: Plan", response="a1b2c3", **body)
        picks = {"limit": {"value": "500", "how": "changed", "note": "Index first", "q": "How many?", "label": "500"}}
        status, _, body = send(answers={"limit": {"value": "500", "how": "maybe"}}, seen=self.stamp("plan")["revision"])
        self.assertEqual((status, body["error"]), (400, "invalid_answers"))
        status, _, body = send(answers=picks)
        self.assertEqual((status, body["error"]), (409, "not_live"), "a saved version or a page without a stamp")
        first = self.stamp("plan")["revision"]
        status, _, body = send(answers=picks, seen=first, client_id="c1")
        self.assertEqual(status, 201, body)
        sent = body["comment"]
        self.assertEqual((sent["answers"], sent["response"], sent["superseded_by"], sent["version"]),
                         (picks, "a1b2c3", None, 1))
        (base / "index.html").write_text("<title>Plan</title>v2 asks other questions")
        status, _, body = send(answers=picks, seen=first, client_id="c1")
        self.assertEqual((status, body["comment"]["id"]), (201, sent["id"]), "a lost receipt is found after a rewrite")
        status, _, body = send(answers={"limit": {"value": "50", "how": "confirmed"}}, seen=first, client_id="c1")
        self.assertEqual((status, body["error"]), (409, "conflict"))
        (base / "other.html").write_text("<title>Other</title>")
        status, _, body = send(answers=picks, seen=first, client_id="c1", path="other.html")
        self.assertEqual((status, body["error"]), (409, "conflict"), "the same answers to another file are another send")
        status, _, body = send(answers=picks, seen=first, client_id="c2")
        self.assertEqual((status, body["error"]), (409, "stale_page"))
        self.assertIn("Reload to answer the new version", body["message"])
        with patch.object(served_html_versions.Versions, "publish",
                          side_effect=served_html_store.StoreError("changed", "moved", 409)):
            status, _, body = send(answers=picks, seen=self.stamp("plan")["revision"], client_id="c3")
            self.assertEqual((status, body["error"]), (409, "stale_page"), "a rewrite between the check and the save")
        status, _, body = send(answers={"limit": {"value": "50", "how": "confirmed"}}, seen=self.stamp("plan")["revision"],
                               client_id="c4")
        self.assertEqual((status, body["comment"]["version"]), (201, 2))
        _, _, thread = self.request("GET", "/html/api/comments?page=plan")
        self.assertEqual([c["superseded_by"] for c in thread["comments"]], [body["comment"]["id"], None])
        self.assertEqual(thread["comments"][1]["answers"]["limit"]["how"], "confirmed")
        self.assertEqual(self.comment(cookie, page="plan", text="Plain feedback")[2]["comment"]["answers"], None)

    def test_answers_held_up_past_a_rewrite_never_replace_the_newer_ones(self):
        base = self.page("plan", {"index.html": "<title>Plan</title>v1"})
        cookie = self.pair()
        send = lambda picks, **body: self.comment(cookie, page="plan", text="# Re: Plan", response="a1b2c3",
                                                  answers={"limit": {"value": picks, "how": "changed"}}, **body)
        self.assertEqual(send("500", seen=self.stamp("plan")["revision"])[2]["comment"]["version"], 1)
        (base / "index.html").write_text("<title>Plan</title>v2")
        newer = send("50", seen=self.stamp("plan")["revision"])[2]["comment"]
        self.assertEqual(newer["version"], 2)
        # A v1 request that passed the server's check before the rewrite reaches the store last.
        with self.assertRaises(StoreError) as error:
            self.store.add_comment("plan", "late", path="index.html", version=1, data=self.answers(limit="none"))
        self.assertEqual((error.exception.code, error.exception.status), ("stale_page", 409))
        self.assertEqual([c["id"] for c in self.store.open_comments("plan")], [newer["id"]])

    def test_answers_without_a_snapshot_still_lose_a_race_with_a_rewrite(self):
        base = self.page("plan", {"index.html": "<title>Plan</title>v1"})
        cookie = self.pair()
        seen = self.stamp("plan")["revision"]

        def rewrite_then_fail(*args, **kwargs):
            (base / "index.html").write_text("<title>Plan</title>v2 asks other questions")
            raise OSError("disk full")
        with patch.object(served_html_versions.Versions, "publish", side_effect=rewrite_then_fail):
            status, _, body = self.comment(cookie, page="plan", text="# Re: Plan", response="a1b2c3", seen=seen,
                                           answers={"limit": {"value": "500", "how": "changed"}})
        self.assertEqual((status, body["error"]), (409, "stale_page"))
        self.assertEqual(self.store.open_comments("plan"), [])
        with patch.object(served_html_versions.Versions, "publish", side_effect=OSError("disk full")):
            status, _, body = self.comment(cookie, page="plan", text="# Re: Plan", response="a1b2c3",
                                           seen=self.stamp("plan")["revision"],
                                           answers={"limit": {"value": "50", "how": "confirmed"}})
        self.assertEqual((status, body["comment"]["version"]), (201, None), "a failed snapshot alone loses nothing")

    def test_the_page_names_its_holder_only_while_answers_are_open(self):
        older = self.store.add_comment("demo", "set 1", data=self.answers(limit="50"))
        self.store.add_comment("demo", "Looking", author="agent", reply_to=older["id"], holder="claude:a")
        newer = self.store.add_comment("demo", "set 2", data=self.answers(limit="500"))
        state = lambda: self.request("GET", "/html/api/comments?page=demo")[2]["state"]["holder"]
        self.assertEqual(state(), "claude")
        self.store.ack("demo", [newer["id"]], "Built 500", holder="claude:a")
        self.assertIsNone(state(), "a replaced set is not left to do")

    def test_the_agent_sees_answers_tagged_and_only_the_newest_set_open(self):
        older = self.store.add_comment("demo", "## Decisions\n1. limit → 50", data=self.answers(limit="50"))
        newer = self.store.add_comment("demo", "## Decisions\n1. limit → 500", data=self.answers(limit="500"))
        out = self.run_cli("comments", "demo")[1]
        self.assertIn(f"#{newer['id']}", out)
        self.assertRegex(out, rf"#{newer['id']} .* you  \[answers\] \[open\]\n  ## Decisions\n  1. limit → 500")
        self.assertNotIn(f"#{older['id']} ", out)
        out = self.run_cli("comments", "demo", "--all")[1]
        self.assertRegex(out, rf"#{older['id']} .* you  \[answers, replaced by #{newer['id']}\]\n")
        rows = json.loads(self.run_cli("comments", "demo", "--json")[1])
        self.assertEqual([(r["id"], r["data"]["answers"]["limit"]["value"]) for r in rows], [(newer["id"], "500")])
        rows = json.loads(self.run_cli("wait", "demo", "--timeout", "1s", "--json")[1])
        self.assertEqual([r["id"] for r in rows], [newer["id"]])
        out = self.run_cli("wait", "demo", "--timeout", "1s")[1]
        self.assertIn("[answers] [open]", out)
        self.assertNotIn(f"#{older['id']} ", out)

    # Receipts: how far each of your comments got, like a messenger's marks.

    def receipts(self):
        body = self.request("GET", "/html/api/comments?page=demo")[2]
        return {c["id"]: c["receipt"] for c in body["comments"]}, body

    def test_a_comment_is_delivered_by_wait_and_read_when_the_agent_looks(self):
        mine = self.store.add_comment("demo", "Shorter please")
        self.assertIsNone(self.receipts()[0][mine["id"]], "only sent: nothing has reached an agent")
        self.assertEqual(self.run_cli("wait", "demo", "--timeout", "1s")[0], 0)
        got = self.receipts()[0][mine["id"]]
        self.assertEqual((got["delivered_by"], got["read"]), ("claude", None), "a background wait only delivers")
        self.assertIsNotNone(got["delivered"])
        self.assertIn("claim", self.run_cli("wait", "demo", "--timeout", "1s")[1])
        self.run_cli("comments", "demo")
        got, body = self.receipts()
        self.assertEqual(got[mine["id"]]["read_by"], "claude")
        self.assertNotIn("session-a", json.dumps(body), "only the agent's kind reaches the page")
        # Later stages never move an earlier time.
        before = dict(got[mine["id"]])
        self.run_cli("reply", "demo", str(mine["id"]), "Done")
        self.run_cli("ack", "demo", str(mine["id"]), "--note", "Cut")
        got, body = self.receipts()
        self.assertEqual(got[mine["id"]], before)
        row = next(c for c in body["comments"] if c["id"] == mine["id"])
        self.assertTrue(row["handled"])
        self.assertIsNotNone(row["handled_at"])

    def test_claim_reply_and_ack_count_as_read(self):
        claimed, replied, acked, other = (self.store.add_comment("demo", t) for t in ("a", "b", "c", "d"))
        self.run_cli("claim", "demo")
        got = self.receipts()[0]
        self.assertTrue(all(got[c["id"]]["read_by"] == "claude" for c in (claimed, replied, acked, other)))
        fresh = self.store.add_comment("demo", "e")
        self.run_cli("reply", "demo", str(fresh["id"]), "ok")
        late = self.store.add_comment("demo", "f")
        self.run_cli("ack", "demo", str(late["id"]))
        got = self.receipts()[0]
        self.assertEqual((got[fresh["id"]]["read_by"], got[late["id"]]["read_by"]), ("claude", "claude"))
        # A delivery without a wait: reading implies it.
        self.assertEqual(got[late["id"]]["delivered"], got[late["id"]]["read"])

    def test_read_marks_given_or_all_open_comments_and_needs_no_claim(self):
        one, two = self.store.add_comment("demo", "one"), self.store.add_comment("demo", "two")
        self.run_cli("claim", "demo")
        three = self.store.add_comment("demo", "three")
        code, out = self.as_agent("codex:other", "read", "demo", str(three["id"]))
        self.assertEqual((code, out.strip()), (0, f"READ=#{three['id']}"), "reading is not a write to the page")
        self.assertEqual(self.receipts()[0][three["id"]]["read_by"], "codex")
        self.assertEqual(self.store.page("demo")["claimed_by"], "claude:session-a")
        four = self.store.add_comment("demo", "four")
        code, out = self.run_cli("read", "demo")
        self.assertEqual(out.strip(), "READ=" + ",".join(f"#{c['id']}" for c in (one, two, three, four)))
        got = self.receipts()[0]
        self.assertEqual(got[three["id"]]["read_by"], "codex", "the first reader stays named")
        self.assertEqual(got[one["id"]]["read_by"], "claude")
        reply = self.store.add_comment("demo", "hi", author="agent", reply_to=one["id"], holder="claude:session-a")
        code, out = self.run_cli("read", "demo", str(reply["id"]))
        self.assertEqual(code, 1, "an agent's own message gets no receipt")
        self.assertIn(f"#{reply['id']}", out)
        self.assertEqual(self.run_cli("read", "demo", "999")[0], 1)
        self.assertEqual(self.run_cli("read", "nope")[0], 1)

    def test_comments_marks_only_open_comments_read(self):
        done = self.store.add_comment("demo", "old")
        self.run_cli("ack", "demo", str(done["id"]))
        self.store.write(lambda db: db.execute("DELETE FROM receipts"))
        self.run_cli("comments", "demo", "--all")
        self.assertIsNone(self.receipts()[0][done["id"]], "a handled comment is history, not something read now")

    def test_the_page_knows_whether_an_agent_is_waiting(self):
        self.assertFalse(self.receipts()[1]["state"]["listening"])
        mine = self.store.add_comment("demo", "x")
        self.run_cli("ack", "demo", str(mine["id"]))
        waiter = threading.Thread(target=self.run_cli, args=("wait", "demo", "--after", str(mine["id"]), "--timeout", "3s"))
        waiter.start()
        try:
            self.assertTrue(wait_for(lambda: self.receipts()[1]["state"]["listening"]), "a running wait checks in")
        finally:
            waiter.join()
        self.assertFalse(self.receipts()[1]["state"]["listening"], "a wait that ended is gone at once")
        # A wait killed without cleaning up stops counting after a while.
        now = [1000.0]
        clocked = Store(str(self.state), clock=lambda: now[0])
        clocked.listen("demo", "claude:x", 1)
        self.assertTrue(clocked.listening("demo"))
        now[0] += served_html_store.LISTEN_GONE + 1
        self.assertFalse(clocked.listening("demo"))
        # Two waits with one identity: one ending leaves the other's check-in.
        clocked.listen("demo", "claude:x", 1)
        clocked.listen("demo", "claude:x", 2)
        clocked.unlisten("demo", "claude:x", 1)
        self.assertTrue(clocked.listening("demo"))
        # Rows of waits killed outright are cleared by a later check-in once long stale.
        now[0] += 10 * served_html_store.LISTEN_GONE + 1
        clocked.listen("other", "claude:y", 3)
        with clocked.connect() as db:
            self.assertEqual([tuple(r) for r in db.execute("SELECT slug, pid FROM listeners")], [("other", 3)])

    def test_a_wait_ended_by_a_signal_removes_its_check_in(self):
        env = {**os.environ, "SERVED_HTML_STATE": str(self.state), "SERVED_HTML_ROOT": app.ROOT,
               "SERVED_HTML_AGENT": "claude:session-a"}
        waiter = subprocess.Popen([sys.executable, str(Path(cli.__file__)), "--state", str(self.state), "wait", "demo",
                                   "--timeout", "60s"], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            self.assertTrue(wait_for(lambda: self.store.listening("demo"), 10), "the wait checks in")
            waiter.terminate()
            waiter.wait(5)
            self.assertFalse(self.store.listening("demo"), "gone at once, not after it goes stale")
        finally:
            if waiter.poll() is None:
                waiter.kill()

    def test_an_early_listeners_table_is_replaced(self):
        with self.store.connect() as db:
            db.execute("DROP TABLE listeners")
            db.execute("CREATE TABLE listeners(slug TEXT NOT NULL, agent TEXT NOT NULL, beat_at REAL NOT NULL,"
                       " PRIMARY KEY(slug, agent))")
            db.execute("INSERT INTO listeners VALUES('demo', 'claude:x', 1)")
        store = Store(str(self.state))
        store.listen("demo", "claude:x", 7)
        self.assertTrue(store.listening("demo"))
        mine = store.add_comment("demo", "x")
        self.assertEqual(self.run_cli("wait", "demo", "--after", str(mine["id"]), "--timeout", "2s")[0], 3)

    def test_read_with_an_unknown_id_marks_nothing(self):
        mine = self.store.add_comment("demo", "x")
        code, out = self.run_cli("read", "demo", str(mine["id"]), "999")
        self.assertEqual(code, 1)
        self.assertIn("#999", out)
        self.assertIsNone(self.receipts()[0][mine["id"]], "all or nothing, like ack")
        self.run_cli("ack", "demo", str(mine["id"]))
        self.assertEqual(self.run_cli("read", "demo")[1].strip(), "No open comments.")

    def test_without_an_identity_nothing_is_marked_or_named(self):
        mine = self.store.add_comment("demo", "x")
        clean = {k: "" for k in ("SERVED_HTML_AGENT", "CLAUDE_CODE_SESSION_ID", "CODEX_THREAD_ID", "CODEX_SESSION_ID")}
        with patch.dict(os.environ, clean):
            code, out = self.run_cli("read", "demo")
            self.assertEqual(code, 1)
            self.assertIn("--as", out)
            self.assertEqual(self.run_cli("wait", "demo", "--timeout", "1s")[0], 0)
            # One that has to wait, so it would check in if it could name itself.
            self.assertEqual(self.run_cli("wait", "demo", "--after", str(mine["id"]), "--timeout", "2s")[0], 3)
            self.run_cli("comments", "demo")
        self.assertIsNone(self.receipts()[0][mine["id"]], "a mark always names who")
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM listeners").fetchone()[0], 0)

    def test_another_agents_wait_on_a_claimed_page_still_delivers(self):
        mine = self.store.add_comment("demo", "x")
        self.run_cli("claim", "demo")
        self.store.write(lambda db: db.execute("DELETE FROM receipts"))
        code, out = self.as_agent("codex:other", "wait", "demo", "--timeout", "1s")
        self.assertIn("CLAIMED_BY=claude:session-a", out)
        got = self.receipts()[0][mine["id"]]
        self.assertEqual((got["delivered_by"], got["read"]), ("codex", None), "a true fact: it reached codex")

    def test_agent_identity_comes_from_the_session(self):
        clean = {k: "" for k in ("SERVED_HTML_AGENT", "CLAUDE_CODE_SESSION_ID", "CODEX_THREAD_ID", "CODEX_SESSION_ID")}
        with patch.dict(os.environ, {**clean, "CODEX_THREAD_ID": "t-9"}):
            self.assertEqual(cli.agent_id(), "codex:t-9")
            self.assertEqual(cli.agent_id("me:1"), "me:1")
        with patch.dict(os.environ, clean):
            self.assertIsNone(cli.agent_id())
            mine = self.store.add_comment("demo", "hello")
            code, out = self.run_cli("reply", "demo", str(mine["id"]), "hi")
        self.assertEqual(code, 1)
        self.assertIn("--as", out)


if __name__ == "__main__":
    unittest.main()
