import gzip
import hashlib
import http.client
import io
import json
import os
from pathlib import Path
import re
import shutil
import socket
import struct
import subprocess
import tempfile
import threading
import time
import unittest
import unittest.mock
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from email.utils import formatdate
from unittest.mock import patch

import served_html_server as app
import served_html_store


class QuietHandler(app.Handler):
    def log_message(self, fmt, *args):
        pass


class TrackedFile:
    def __init__(self, file):
        self.file = file
        self.reads = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return self.file.__exit__(*args)

    def __getattr__(self, name):
        return getattr(self.file, name)

    def read(self, size=-1):
        self.reads.append((self.file.tell(), size))
        return self.file.read(size)


class RoutesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.previous_root = app.ROOT
        app.ROOT = cls.temp.name
        root = Path(app.ROOT)
        (root / "demo").mkdir()
        (root / "demo/index.html").write_text("<title>Demo</title><body>Hello</body>")
        (root / "demo/download.zip").write_bytes(b"PK\x03\x04\x00\xff")
        cls.media = bytes(range(256)) * 1024 + b"last bytes"
        (root / "demo/video.mp4").write_bytes(cls.media)
        updated = time.time() - 120
        os.utime(root / "demo/video.mp4", (updated, updated))
        (root / "demo/empty.bin").touch()
        (root / "demo/style.css").write_text("body{color:red}")
        (root / "demo/image.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg"/>')
        (root / "listing").mkdir()
        (root / "listing/child.html").write_text("<title>Child</title>")
        (root / "private").mkdir()
        (root / "private/.htmlserve-ignore").touch()
        (root / "private/index.html").write_text("private")
        cls.previous_store = app.STORE
        app.STORE = served_html_store.Store(os.path.join(cls.temp.name + "-state", "state.db"))
        cls.server = app.Server(("127.0.0.1", 0), QuietHandler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()
        app.ROOT, app.STORE = cls.previous_root, cls.previous_store
        shutil.rmtree(cls.temp.name + "-state", ignore_errors=True)
        cls.temp.cleanup()

    def get(self, path, method="GET", headers=None):
        conn = http.client.HTTPConnection(*self.server.server_address, timeout=2)
        try:
            conn.request(method, path, headers=headers or {})
            response = conn.getresponse()
            return response.status, dict(response.getheaders()), response.read()
        finally:
            conn.close()

    def test_both_mounts_keep_navigation_on_their_mount(self):
        for base in ("", "/html"):
            with self.subTest(base=base):
                status, _, body = self.get(base + "/")
                self.assertEqual(status, 200)
                self.assertIn(f'href="{base}/files/demo/"'.encode(), body)
                status, _, body = self.get(base + "/api/pages")
                self.assertEqual(status, 200)
                pages = json.loads(body)
                self.assertEqual(next(p["url"] for p in pages if p["slug"] == "demo"), base + "/files/demo/")
                self.assertNotIn("private", [p["slug"] for p in pages])
                status, _, body = self.get(base + "/files/demo/")
                self.assertEqual(status, 200)
                self.assertIn(f'src="{base}/_shell.js"'.encode(), body)
                status, _, body = self.get(base + "/files/listing/")
                self.assertEqual(status, 200)
                self.assertIn(f'href="{base}/"'.encode(), body)
                self.assertIn(b'href="child.html"', body)

    def test_redirects_preserve_https_mount(self):
        for path, target in (("/html", "/html/"), ("/html/files", "/html/"),
                             ("/html/files/demo", "/html/files/demo/")):
            with self.subTest(path=path):
                status, headers, _ = self.get(path)
                self.assertIn(status, (301, 302))
                self.assertEqual(headers["Location"], target)

    def test_download_bytes_and_head(self):
        for base in ("", "/html"):
            with self.subTest(base=base):
                path = base + "/files/demo/download.zip"
                status, headers, body = self.get(path)
                self.assertEqual(status, 200)
                self.assertEqual(body, b"PK\x03\x04\x00\xff")
                self.assertEqual(headers["Content-Type"], "application/zip")
                status, head_headers, body = self.get(path, "HEAD")
                self.assertEqual(status, 200)
                self.assertEqual(body, b"")
                self.assertEqual(head_headers["Content-Length"], headers["Content-Length"])

    def test_file_metadata_and_mime_types(self):
        for name, ctype in (("video.mp4", "video/mp4"), ("empty.bin", "application/octet-stream"),
                            ("style.css", "text/css; charset=utf-8"),
                            ("image.svg", "image/svg+xml; charset=utf-8")):
            with self.subTest(name=name):
                status, headers, body = self.get("/html/files/demo/" + name)
                self.assertEqual(status, 200)
                self.assertEqual(headers["Content-Type"], ctype)
                self.assertEqual(headers["Content-Length"], str(len(body)))
                self.assertEqual(headers["Accept-Ranges"], "bytes")
                self.assertEqual(headers["Cache-Control"], "no-cache")
                self.assertRegex(headers["ETag"], r'^"[^\"]+"$')
                modified = (Path(app.ROOT) / "demo" / name).stat().st_mtime
                self.assertEqual(headers["Last-Modified"], formatdate(modified, usegmt=True))

    def test_single_ranges_on_both_mounts_and_head(self):
        size = len(self.media)
        cases = (("bytes=0-1", 0, 1), ("bytes=128-1023", 128, 1023),
                 ("bytes=256-", 256, size - 1), ("bytes=-17", size - 17, size - 1),
                 ("bytes=0-9999999", 0, size - 1), ("bytes=-9999999", 0, size - 1),
                 ("Bytes=00001-00002", 1, 2), (f"bytes={size - 1}-", size - 1, size - 1))
        for base in ("", "/html"):
            for value, start, end in cases:
                for method in ("GET", "HEAD"):
                    with self.subTest(base=base, value=value, method=method):
                        status, headers, body = self.get(base + "/files/demo/video.mp4", method,
                                                         {"Range": value})
                        self.assertEqual(status, 206)
                        self.assertEqual(headers["Content-Range"], f"bytes {start}-{end}/{size}")
                        self.assertEqual(headers["Content-Length"], str(end - start + 1))
                        self.assertEqual(headers["Accept-Ranges"], "bytes")
                        self.assertEqual(headers["Content-Type"], "video/mp4")
                        self.assertEqual(body, self.media[start:end + 1] if method == "GET" else b"")

    def test_unsatisfiable_ranges(self):
        for name, size in (("video.mp4", len(self.media)), ("empty.bin", 0)):
            for value in (f"bytes={size}-", f"bytes={size + 1}-{size + 9}", "bytes=-0", "bytes=-000"):
                for method in ("GET", "HEAD"):
                    with self.subTest(name=name, value=value, method=method):
                        status, headers, body = self.get("/html/files/demo/" + name, method,
                                                         {"Range": value})
                        self.assertEqual(status, 416)
                        self.assertEqual(headers["Content-Range"], f"bytes */{size}")
                        self.assertEqual(headers["Content-Length"], "0")
                        self.assertEqual(body, b"")

    def test_positive_suffix_ranges_on_empty_files_return_full_empty_response(self):
        for base in ("", "/html"):
            for value in ("bytes=-1", "bytes=-999", "bytes=-0001", "bytes=-" + "9" * 5000):
                for method in ("GET", "HEAD"):
                    with self.subTest(base=base, value=value[:40], method=method):
                        status, headers, body = self.get(base + "/files/demo/empty.bin", method,
                                                         {"Range": value})
                        self.assertEqual(status, 200)
                        self.assertEqual(headers["Content-Length"], "0")
                        self.assertEqual(headers["Accept-Ranges"], "bytes")
                        self.assertNotIn("Content-Range", headers)
                        self.assertEqual(body, b"")

    def test_malformed_and_multiple_ranges_fall_back_to_full_response(self):
        values = ("bytes=", "bytes=-", "bytes=2-1", "bytes=one-two", "bytes=+1-2",
                  "bytes=1--2", "bytes= 0-1", "items=0-1", "bytes=0-1,3-4",
                  "bytes=999999-,0-1")
        for value in values:
            for method in ("GET", "HEAD"):
                with self.subTest(value=value, method=method):
                    status, headers, body = self.get("/files/demo/video.mp4", method, {"Range": value})
                    self.assertEqual(status, 200)
                    self.assertNotIn("Content-Range", headers)
                    self.assertEqual(headers["Content-Length"], str(len(self.media)))
                    self.assertEqual(body, self.media if method == "GET" else b"")

    def test_huge_range_numbers_do_not_overflow(self):
        huge = "9" * 5000
        for value, expected in ((f"bytes={huge}-", 416), (f"bytes=0-{huge}", 206),
                                (f"bytes=-{huge}", 206), (f"bytes={huge}-1", 200),
                                ("bytes=" + "0" * 5000 + "1-2", 206)):
            with self.subTest(value=value[:40]):
                status, _, _ = self.get("/files/demo/video.mp4", headers={"Range": value})
                self.assertEqual(status, expected)

    def test_repeated_range_fields_fall_back_to_full_response(self):
        conn = http.client.HTTPConnection(*self.server.server_address, timeout=2)
        try:
            conn.putrequest("GET", "/files/demo/video.mp4")
            conn.putheader("Range", "bytes=0-1")
            conn.putheader("Range", "bytes=3-4")
            conn.endheaders()
            response = conn.getresponse()
            self.assertEqual(response.status, 200)
            self.assertIsNone(response.getheader("Content-Range"))
            self.assertEqual(response.read(), self.media)
        finally:
            conn.close()

    def test_etag_revalidation_including_weak_list_and_wildcard(self):
        path = "/html/files/demo/video.mp4"
        _, original, _ = self.get(path)
        etag = original["ETag"]
        for value in (etag, "W/" + etag, '"unrelated", W/' + etag, "*"):
            for method in ("GET", "HEAD"):
                with self.subTest(value=value, method=method):
                    status, headers, body = self.get(path, method, {"If-None-Match": value})
                    self.assertEqual(status, 304)
                    self.assertEqual(body, b"")
                    self.assertNotIn("Content-Length", headers)
                    for name in ("ETag", "Last-Modified", "Cache-Control"):
                        self.assertEqual(headers[name], original[name])

    def test_if_modified_since_and_etag_precedence(self):
        path = "/files/demo/video.mp4"
        _, original, _ = self.get(path)
        cases = (({"If-Modified-Since": original["Last-Modified"]}, 304),
                 ({"If-Modified-Since": formatdate(time.time() + 3600, usegmt=True)}, 304),
                 ({"If-Modified-Since": "Thu, 01 Jan 1970 00:00:00 GMT"}, 200),
                 ({"If-Modified-Since": "invalid date"}, 200),
                 ({"If-None-Match": '"stale"', "If-Modified-Since": original["Last-Modified"]}, 200),
                 ({"If-None-Match": original["ETag"], "If-Modified-Since": "invalid"}, 304),
                 ({"If-None-Match": original["ETag"], "Range": "bytes=9999999-"}, 304),
                 ({"If-Modified-Since": original["Last-Modified"], "Range": "bytes=0-1"}, 304))
        for request_headers, expected in cases:
            for method in ("GET", "HEAD"):
                with self.subTest(headers=request_headers, method=method):
                    status, headers, body = self.get(path, method, request_headers)
                    self.assertEqual(status, expected)
                    self.assertNotIn("Content-Range", headers)
                    self.assertEqual(body, self.media if expected == 200 and method == "GET" else b"")

    def test_future_mtime_is_clamped_and_does_not_hide_a_later_rewrite(self):
        path = Path(app.ROOT) / "demo/future.bin"
        initial_time = int(time.time())
        path.write_bytes(b"before")
        os.utime(path, (initial_time + 3600, initial_time + 3600))
        try:
            for base in ("", "/html"):
                for method in ("GET", "HEAD"):
                    with self.subTest(base=base, method=method):
                        with patch.object(app.time, "time", return_value=initial_time):
                            status, headers, body = self.get(base + "/files/demo/future.bin", method)
                        self.assertEqual(status, 200)
                        self.assertEqual(headers["Date"], formatdate(initial_time, usegmt=True))
                        self.assertEqual(headers["Last-Modified"], headers["Date"])
                        self.assertEqual(body, b"before" if method == "GET" else b"")

            previous_modified = headers["Last-Modified"]
            previous_etag = headers["ETag"]
            path.write_bytes(b"after!")
            updated = initial_time + 2
            os.utime(path, (updated, updated))
            for method in ("GET", "HEAD"):
                with self.subTest(method=method, rewritten=True):
                    with patch.object(app.time, "time", return_value=updated):
                        status, headers, body = self.get("/files/demo/future.bin", method,
                                                         {"If-Modified-Since": previous_modified})
                    self.assertEqual(status, 200)
                    self.assertEqual(headers["Last-Modified"], formatdate(updated, usegmt=True))
                    self.assertNotEqual(headers["ETag"], previous_etag)
                    self.assertEqual(body, b"after!" if method == "GET" else b"")
        finally:
            path.unlink()

    def test_if_range_requires_matching_strong_validator(self):
        path = "/files/demo/video.mp4"
        _, original, _ = self.get(path)
        cases = ((original["ETag"], 206), (original["Last-Modified"], 200),
                 ("W/" + original["ETag"], 200), ('"stale"', 200), ("invalid", 200),
                 ("Thu, 01 Jan 1970 00:00:00 GMT", 200),
                 (formatdate(time.time() + 3600, usegmt=True), 200))
        for validator, expected in cases:
            for method in ("GET", "HEAD"):
                with self.subTest(validator=validator, method=method):
                    status, headers, body = self.get(path, method, {"Range": "bytes=0-1", "If-Range": validator})
                    self.assertEqual(status, expected)
                    self.assertEqual(headers["Content-Length"], "2" if expected == 206 else str(len(self.media)))
                    self.assertEqual(body, (self.media[:2] if expected == 206 else self.media) if method == "GET" else b"")
        status, _, body = self.get(path, headers={"Range": "bytes=9999999-", "If-Range": '"stale"'})
        self.assertEqual((status, body), (200, self.media))
        status, _, body = self.get(path, headers={"If-Range": original["ETag"]})
        self.assertEqual((status, body), (200, self.media))

    def test_date_if_range_cannot_splice_a_replacement_with_preserved_mtime(self):
        path = Path(app.ROOT) / "demo/resume.bin"
        replacement = path.with_suffix(".tmp")
        path.write_bytes(b"ABCDEF")
        modified = time.time() - 120
        os.utime(path, (modified, modified))
        original_stat = path.stat()
        try:
            status, original, body = self.get("/files/demo/resume.bin", headers={"Range": "bytes=0-2"})
            self.assertEqual((status, body), (206, b"ABC"))
            replacement.write_bytes(b"uvwxyz")
            os.utime(replacement, ns=(original_stat.st_atime_ns, original_stat.st_mtime_ns))
            replacement.replace(path)

            for base in ("", "/html"):
                for method in ("GET", "HEAD"):
                    for validator in (original["Last-Modified"], original["ETag"]):
                        with self.subTest(base=base, method=method, validator=validator):
                            status, headers, body = self.get(base + "/files/demo/resume.bin", method,
                                                             {"Range": "bytes=3-", "If-Range": validator})
                            self.assertEqual(status, 200)
                            self.assertEqual(headers["Content-Length"], "6")
                            self.assertNotIn("Content-Range", headers)
                            self.assertNotEqual(headers["ETag"], original["ETag"])
                            self.assertEqual(headers["Last-Modified"], original["Last-Modified"])
                            self.assertEqual(body, b"uvwxyz" if method == "GET" else b"")

            status, _, body = self.get("/files/demo/resume.bin", headers={
                "Range": "bytes=3-", "If-Range": headers["ETag"]})
            self.assertEqual((status, body), (206, b"xyz"))
        finally:
            path.unlink()
            replacement.unlink(missing_ok=True)

    def test_invalid_conditional_dates_do_not_revalidate_or_enable_ranges(self):
        path = "/files/demo/video.mp4"
        _, original, _ = self.get(path)
        for value in (original["Last-Modified"] + ", " + original["Last-Modified"],
                      original["Last-Modified"] + " trailing text", "invalid date"):
            with self.subTest(value=value):
                status, _, body = self.get(path, headers={"If-Modified-Since": value})
                self.assertEqual((status, body), (200, self.media))
                status, _, body = self.get(path, headers={"Range": "bytes=0-1", "If-Range": value})
                self.assertEqual((status, body), (200, self.media))

    def test_obsolete_http_date_formats_are_understood(self):
        for value in ("Sunday, 06-Nov-94 08:49:37 GMT", "Sun Nov  6 08:49:37 1994"):
            with self.subTest(value=value):
                self.assertEqual(app.parse_http_date(value), datetime(1994, 11, 6, 8, 49, 37, tzinfo=timezone.utc).timestamp())

    def test_recent_last_modified_is_not_strong_enough_for_if_range(self):
        path = Path(app.ROOT) / "demo/recent.bin"
        path.write_bytes(b"recent")
        try:
            _, original, _ = self.get("/files/demo/recent.bin")
            status, _, body = self.get("/files/demo/recent.bin", headers={
                "Range": "bytes=0-1", "If-Range": original["Last-Modified"]})
            self.assertEqual((status, body), (200, b"recent"))
        finally:
            path.unlink()

    def test_rewritten_file_invalidates_etag_even_with_preserved_size_and_mtime(self):
        path = Path(app.ROOT) / "demo/changing.bin"
        path.write_bytes(b"before")
        original_stat = path.stat()
        try:
            _, original, _ = self.get("/files/demo/changing.bin")
            replacement = path.with_suffix(".tmp")
            replacement.write_bytes(b"after!")
            os.utime(replacement, ns=(original_stat.st_atime_ns, original_stat.st_mtime_ns))
            replacement.replace(path)
            status, headers, body = self.get("/files/demo/changing.bin", headers={"If-None-Match": original["ETag"]})
            self.assertEqual((status, body), (200, b"after!"))
            self.assertNotEqual(headers["ETag"], original["ETag"])
        finally:
            path.unlink()

    def test_html_and_generated_routes_ignore_ranges_and_validators(self):
        for base in ("", "/html"):
            for route in ("/files/demo/", "/files/listing/", "/", "/api/pages"):
                for method in ("GET", "HEAD"):
                    with self.subTest(base=base, route=route, method=method):
                        _, original, full_body = self.get(base + route)
                        status, headers, body = self.get(base + route, method, {
                            "Range": "bytes=0-1", "If-None-Match": "*",
                            "If-Modified-Since": formatdate(time.time() + 3600, usegmt=True)})
                        self.assertEqual(status, 200)
                        for name in ("Accept-Ranges", "Content-Range", "ETag", "Last-Modified"):
                            self.assertNotIn(name, headers)
                        self.assertEqual(headers["Content-Length"], original["Content-Length"])
                        self.assertEqual(body, full_body if method == "GET" else b"")
                        if method == "GET" and route.startswith("/files/"):
                            self.assertEqual(body.count(f'src="{base}/_shell.js"'.encode()), 1)

    def test_files_stream_in_bounded_chunks_and_head_does_not_read(self):
        full = str(Path(app.ROOT) / "demo/video.mp4")
        for request_headers, method, expected in (({}, "GET", self.media),
                                                  ({"Range": "bytes=123-70000"}, "GET", self.media[123:70001]),
                                                  ({}, "HEAD", b"")):
            with self.subTest(headers=request_headers, method=method):
                tracked = TrackedFile(open(full, "rb"))
                with tracked, patch.object(app, "open", return_value=tracked, create=True):
                    status, _, body = self.get("/files/demo/video.mp4", method, request_headers)
                self.assertEqual(status, 206 if request_headers else 200)
                self.assertEqual(body, expected)
                self.assertTrue(tracked.file.closed)
                if method == "HEAD":
                    self.assertEqual(tracked.reads, [])
                else:
                    self.assertGreater(len(tracked.reads), 1)
                    self.assertTrue(all(0 < size <= 64 * 1024 for _, size in tracked.reads))
                    self.assertEqual(sum(size for _, size in tracked.reads), len(expected))
                    self.assertEqual(tracked.reads[0][0], 123 if request_headers else 0)

    def test_not_modified_does_not_read_file_content(self):
        full = str(Path(app.ROOT) / "demo/video.mp4")
        for method in ("GET", "HEAD"):
            with self.subTest(method=method):
                tracked = TrackedFile(open(full, "rb"))
                with tracked, patch.object(app, "open", return_value=tracked, create=True):
                    status, _, body = self.get("/files/demo/video.mp4", method, {"If-None-Match": "*"})
                self.assertEqual((status, body), (304, b""))
                self.assertEqual(tracked.reads, [])

    def test_burst_of_64_parallel_connections(self):
        self.assertGreaterEqual(self.server.request_queue_size, 128)
        self.assertTrue(self.server.daemon_threads)
        barrier = threading.Barrier(64)

        def fetch(index):
            barrier.wait(timeout=5)
            return self.get(f"/html/files/demo/video.mp4?burst={index}")

        with ThreadPoolExecutor(max_workers=64) as pool:
            results = list(pool.map(fetch, range(64)))
        for status, headers, body in results:
            self.assertEqual(status, 200)
            self.assertEqual(body, self.media)
            self.assertEqual(headers["Content-Length"], str(len(self.media)))

    def test_disconnect_mid_stream_closes_file_and_worker_without_error(self):
        finished = threading.Event()
        errors = []
        workers = []

        class DisconnectServer(app.Server):
            def process_request_thread(self, *args):
                workers.append(threading.current_thread())
                try:
                    super().process_request_thread(*args)
                finally:
                    finished.set()

            def handle_error(self, *args):
                errors.append("unhandled request error")

        full = Path(app.ROOT) / "demo/disconnect.bin"
        with full.open("wb") as file:
            file.truncate(64 * 1024 * 1024)
        server = DisconnectServer(("127.0.0.1", 0), QuietHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        tracked = TrackedFile(full.open("rb"))
        try:
            with tracked, patch.object(app, "open", return_value=tracked, create=True):
                with socket.create_connection(server.server_address, timeout=2) as conn:
                    conn.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1024)
                    conn.sendall(b"GET /files/demo/disconnect.bin HTTP/1.0\r\nHost: 127.0.0.1:%d\r\n\r\n" % server.server_address[1])
                    received = b""
                    while b"\r\n\r\n" not in received or not received.split(b"\r\n\r\n", 1)[1]:
                        chunk = conn.recv(4096)
                        self.assertTrue(chunk)
                        received += chunk
                    self.assertTrue(received.startswith(b"HTTP/1.0 200"))
                    conn.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
                self.assertTrue(finished.wait(3), "download worker did not exit after reset")
                self.assertTrue(tracked.file.closed)
            workers[0].join(timeout=1)
            self.assertFalse(workers[0].is_alive())
            self.assertTrue(workers[0].daemon)
            self.assertFalse(errors)
            self.assertTrue(tracked.reads)
            self.assertLess(sum(size for _, size in tracked.reads), full.stat().st_size)
            conn = http.client.HTTPConnection(*server.server_address, timeout=2)
            try:
                conn.request("GET", "/files/demo/download.zip")
                response = conn.getresponse()
                self.assertEqual(response.status, 200)
                self.assertEqual(response.read(), b"PK\x03\x04\x00\xff")
            finally:
                conn.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join()
            full.unlink()

    def test_broken_pipe_and_connection_reset_are_quiet(self):
        handler = object.__new__(app.Handler)
        for error in (BrokenPipeError, ConnectionResetError):
            with self.subTest(error=error):
                with patch.object(app.BaseHTTPRequestHandler, "handle", side_effect=error):
                    handler.handle()

    def test_listing_puts_folders_first_and_links_breadcrumbs_on_its_mount(self):
        nested = Path(app.ROOT) / "listing/nested"
        nested.mkdir(exist_ok=True)
        try:
            for base in ("", "/html"):
                with self.subTest(base=base):
                    status, _, body = self.get(base + "/files/listing/nested/")
                    self.assertEqual(status, 200)
                    self.assertIn(f'<a href="{base}/">Home</a><a href="{base}/files/listing/">listing</a>'.encode(), body)
                    self.assertIn(b"This folder is empty.", body)
                    body = self.get(base + "/files/listing/")[2].decode()
                    self.assertLess(body.index('href="nested/"'), body.index('href="child.html"'))
                    self.assertIn('<span class="t">Child</span>', body)
        finally:
            nested.rmdir()

    def test_dangling_symlink_is_skipped_by_index_and_api(self):
        link = Path(app.ROOT) / "dangling"
        link.symlink_to(Path(app.ROOT) / "missing-target")
        try:
            for route in ("/", "/api/pages"):
                with self.subTest(route=route):
                    status, _, body = self.get(route)
                    self.assertEqual(status, 200)
                    self.assertIn(b"Demo", body)
                    self.assertNotIn(b"dangling", body)
        finally:
            link.unlink()

    def test_empty_index_explains_where_pages_come_from(self):
        page = app.render_index([])
        self.assertIn("No pages yet", page)
        self.assertNotIn('id="q"', page)

    def test_hidden_and_outside_files_stay_unavailable(self):
        for base in ("", "/html"):
            with self.subTest(base=base):
                self.assertEqual(self.get(base + "/files/private/")[0], 404)
                self.assertEqual(self.get(base + "/files/private/index.html", headers={"Range": "bytes=0-1"})[0], 404)
                self.assertEqual(self.get(base + "/files/%2e%2e/outside.html")[0], 403)
                self.assertEqual(self.get(base + "/missing")[0], 404)

    def midnight_page(self):
        page_path = Path(app.ROOT) / "demo/index.html"
        original = page_path.stat()
        updated = datetime(2026, 10, 2, 23, 16, tzinfo=timezone.utc).timestamp()
        try:
            os.utime(page_path, (updated, updated))
            with patch.dict(os.environ, {"TZ": "Europe/Paris"}):
                time.tzset()
                pages = app.list_pages("/html")
                homepage = app.render_index(pages)
        finally:
            time.tzset()
            os.utime(page_path, ns=(original.st_atime_ns, original.st_mtime_ns))
        page = next(p for p in pages if p["slug"] == "demo")
        return page, homepage

    def test_server_local_dates_match_homepage(self):
        page, homepage = self.midnight_page()
        self.assertEqual(page["updated_date"], "2026-10-03")
        self.assertEqual(page["updated_time"], "01:16")
        self.assertRegex(homepage, r'class="day">\w+ <span>2026-10-03</span>')
        self.assertIn('<time datetime="2026-10-03T01:16" title="2026-10-03 01:16">01:16</time>', homepage)


    def test_vendored_mermaid_is_the_checked_copy_on_both_mounts(self):
        on_disk = (Path(app.ASSETS) / "vendor" / app.MERMAID).read_bytes()
        self.assertEqual(hashlib.sha256(on_disk).hexdigest(), app.VENDOR_FILES[app.MERMAID])
        for base in ("", "/html"):
            with self.subTest(base=base):
                status, headers, body = self.get(f"{base}/_vendor/{app.MERMAID}")
                self.assertEqual(status, 200)
                self.assertEqual(body, on_disk)
                self.assertEqual(headers["Content-Type"], "application/javascript; charset=utf-8")
                self.assertEqual(headers["Cache-Control"], "public, max-age=31536000, immutable")
                self.assertEqual(headers["Vary"], "Accept-Encoding")
                self.assertNotIn("Content-Encoding", headers)
                status, head, body = self.get(f"{base}/_vendor/{app.MERMAID}", "HEAD")
                self.assertEqual((status, body, head["Content-Length"]), (200, b"", str(len(on_disk))))

    def test_vendored_file_is_gzipped_only_when_the_browser_accepts_it(self):
        path = f"/html/_vendor/{app.MERMAID}"
        _, _, plain = self.get(path)
        for value, zipped in (("gzip, deflate, br", True), ("br;q=1.0, gzip;q=0.8", True), ("*", True),
                              ("gzip;q=0", False), ("*, gzip;q=0", False), ("br", False), ("identity", False)):
            with self.subTest(accept=value):
                status, headers, body = self.get(path, headers={"Accept-Encoding": value})
                self.assertEqual(status, 200)
                self.assertEqual(headers.get("Content-Encoding"), "gzip" if zipped else None)
                self.assertEqual(gzip.decompress(body) if zipped else body, plain)
                if zipped:
                    self.assertLess(len(body), len(plain) // 2)

    def test_vendored_file_revalidates_per_encoding(self):
        path = f"/html/_vendor/{app.MERMAID}"
        _, plain, _ = self.get(path)
        _, zipped, _ = self.get(path, headers={"Accept-Encoding": "gzip"})
        self.assertNotEqual(plain["ETag"], zipped["ETag"])
        for etag, accept in ((plain["ETag"], ""), (zipped["ETag"], "gzip"), ("W/" + zipped["ETag"], "gzip")):
            with self.subTest(etag=etag):
                status, headers, body = self.get(path, headers={"If-None-Match": etag, "Accept-Encoding": accept})
                self.assertEqual((status, body), (304, b""))
                self.assertEqual(headers["Cache-Control"], "public, max-age=31536000, immutable")
        status, _, _ = self.get(path, headers={"If-None-Match": plain["ETag"], "Accept-Encoding": "gzip"})
        self.assertEqual(status, 200)

    def test_only_listed_vendor_files_are_served(self):
        for name in ("", "README.md", "mermaid-LICENSE", "mermaid.min.js", "../served_html_server.py",
                     "..%2fserved_html_server.py", "vendor/" + app.MERMAID):
            with self.subTest(name=name):
                status, _, _ = self.get("/html/_vendor/" + name)
                self.assertEqual(status, 404)

    def test_a_vendored_file_that_fails_its_hash_is_not_served(self):
        with tempfile.TemporaryDirectory() as assets:
            (Path(assets) / "vendor").mkdir()
            (Path(assets) / "vendor" / app.MERMAID).write_bytes(b"alert('not mermaid')")
            good = (Path(app.ASSETS) / "vendor" / app.MERMAID).read_bytes()
            with patch.dict(app.VENDOR_LOADED, clear=True), patch.object(app, "ASSETS", assets), \
                    patch.object(app.sys, "stderr", io.StringIO()) as err:
                status, _, body = self.get(f"/html/_vendor/{app.MERMAID}")
                self.assertEqual(status, 404)
                self.assertNotIn(b"alert", body)
                self.assertIn("expected", err.getvalue())
                # Putting the right file back is enough; the bad load was not remembered.
                (Path(assets) / "vendor" / app.MERMAID).write_bytes(good)
                status, _, body = self.get(f"/html/_vendor/{app.MERMAID}")
                self.assertEqual((status, body), (200, good))

    def test_unknown_vendor_names_are_not_remembered(self):
        with patch.dict(app.VENDOR_LOADED, clear=True):
            for n in range(20):
                self.assertEqual(self.get(f"/html/_vendor/x{n}.js")[0], 404)
            self.get(f"/html/_vendor/{app.MERMAID}")
            self.assertEqual(set(app.VENDOR_LOADED), {app.MERMAID})

    def test_skills_point_new_pages_at_the_served_mermaid(self):
        skills = Path(app.__file__).resolve().parents[2]
        texts = {p: p.read_text() for p in skills.rglob("*") if p.suffix in (".md", ".html", ".mjs")}
        named = {m for t in texts.values() for m in re.findall(r"/_vendor/([\w.-]+\.js)\b", t)}
        self.assertEqual(named, {app.MERMAID})
        self.assertIn(app.MERMAID, texts[skills / "show-me" / "SKILL.md"])
        self.assertIn(app.MERMAID, texts[skills / "serve-html-tailnet" / "SKILL.md"])
        remote = [str(p) for p, t in texts.items() if re.search(r"https?://[^\s\"'<>]*mermaid", t)]
        self.assertEqual(remote, [])

    def test_injected_scripts_revalidate_and_gzip(self):
        with open(os.path.join(app.ASSETS, "comments.js"), "rb") as f:
            comments = f.read()
        for base in ("", "/html"):
            for path, source in ((base + "/_comments.js", comments), (base + "/_shell.js", app.SHELL_JS.encode())):
                with self.subTest(path=path):
                    status, plain, body = self.get(path)
                    self.assertEqual((status, body), (200, source))
                    self.assertEqual((plain["Cache-Control"], plain["Vary"]), ("no-cache", "Accept-Encoding"))
                    status, head, body = self.get(path, "HEAD")
                    self.assertEqual((status, body, head["ETag"]), (200, b"", plain["ETag"]))
                    status, zipped, packed = self.get(path, headers={"Accept-Encoding": "gzip"})
                    self.assertEqual((status, zipped["Content-Encoding"]), (200, "gzip"))
                    self.assertEqual(gzip.decompress(packed), source)
                    self.assertNotEqual(zipped["ETag"], plain["ETag"])
                    for headers in (plain, zipped):
                        status, again, body = self.get(path, headers={"If-None-Match": headers["ETag"],
                                                                      "Accept-Encoding": headers.get("Content-Encoding", "identity")})
                        self.assertEqual((status, body, again["ETag"]), (304, b"", headers["ETag"]))
                    status, _, body = self.get(path, headers={"If-None-Match": '"stale"'})
                    self.assertEqual((status, body), (200, source))
                    status, ranged, body = self.get(path, headers={"Range": "bytes=0-9"})
                    self.assertEqual((status, body), (200, source))
                    self.assertNotIn("Content-Range", ranged)
                    self.assertNotIn("Accept-Ranges", ranged)

class ServerStartupTest(unittest.TestCase):
    def main(self, *args, origin=None, ip=None):
        """Runs main() with every listener and thread recorded instead of started. Returns both."""
        listeners, threads = [], []
        state = tempfile.TemporaryDirectory()
        self.addCleanup(state.cleanup)
        with patch.multiple(app, ROOT=state.name, STORE=None, SEARCH=None, PUBLIC_ORIGIN=None, ORIGIN_GIVEN=None), \
                patch.object(app.sys, "argv", ["x", "--port", "0", "--root", state.name + "/pages",
                                               "--state", state.name + "/state.db", *args]), \
                patch.object(app.sys, "stderr", io.StringIO()), \
                patch.object(app, "_names_checked", float("-inf")), \
                patch.object(app, "detect_public_origin", return_value=origin) as look, \
                patch.object(app, "tailnet_ip", return_value=ip) as tailnet, \
                patch.object(app.ThreadingHTTPServer, "server_bind"), \
                patch.object(app.ThreadingHTTPServer, "server_activate", lambda server: listeners.append(server)), \
                patch.object(app.ThreadingHTTPServer, "serve_forever", autospec=True) as serve, \
                patch.object(app.served_html_search.Index, "start") as indexer, \
                patch.object(app.threading, "Thread", side_effect=lambda **k: threads.append(k) or unittest.mock.Mock()):
            app.main()
            serve.assert_called_once_with(listeners[0])
            indexer.assert_called_once_with()
            # Nothing before the first listener asks Tailscale: it may be missing, or hang.
            look.assert_not_called()
            tailnet.assert_not_called()
            for thread in threads:
                self.assertTrue(thread["daemon"])
                thread["target"](*thread["args"])
            result = (app.ORIGIN_GIVEN, app.PUBLIC_ORIGIN)
        for server in listeners:
            server.server_close()
            self.assertIsInstance(server, app.Server)
            self.assertGreaterEqual(server.request_queue_size, 128)
            self.assertTrue(server.daemon_threads)
            self.assertIs(server.RequestHandlerClass, app.Handler)
        return [server.server_address[0] for server in listeners], result

    def test_main_keeps_the_origin_it_was_given(self):
        found = "https://box.example.ts.net"
        self.assertEqual(self.main("--bind", "127.0.0.1", "--origin", "https://pages.example/", origin=found)[1],
                         (True, "https://pages.example"))
        self.assertEqual(self.main("--bind", "127.0.0.1", origin=found)[1], (False, found))

    def test_main_listens_where_it_was_told(self):
        for args, hosts in ((["--bind", "127.0.0.1", "--loopback"], ["127.0.0.1"]),
                            (["--bind", "100.64.0.1"], ["100.64.0.1"]),
                            (["--bind", "100.64.0.1", "--loopback"], ["100.64.0.1", "127.0.0.1"]),
                            (["--bind", "auto", "--loopback"], ["127.0.0.1", "100.64.0.1"]),
                            ([], ["127.0.0.1", "100.64.0.1"])):
            with self.subTest(args=args):
                self.assertEqual(self.main(*args, ip="100.64.0.1")[0], hosts)

    def test_the_tailnet_is_waited_for_and_a_failed_listener_tried_again(self):
        opened, pauses = [], []

        class FakeServer:
            def __init__(self, address, handler):
                opened.append(address)
                if len(opened) == 1:
                    raise OSError("Can't assign requested address")

            def serve_forever(self):
                opened.append("serving")

        with patch.object(app, "tailnet_ip", side_effect=[None] * 6 + ["100.64.0.1", "100.64.0.2"]), \
                patch.object(app, "Server", FakeServer), patch.object(app.time, "sleep", pauses.append), \
                patch.object(app.sys, "stderr", io.StringIO()) as log:
            app.serve_tailnet(8799)
        self.assertEqual(opened, [("100.64.0.1", 8799), ("100.64.0.2", 8799), "serving"])
        self.assertEqual(pauses, [5, 10, 20, 40, 60, 60, 60])
        self.assertEqual(log.getvalue().count("no tailnet address yet"), 1, "said once, not at every try")

    def test_tailscale_is_asked_wherever_it_is_and_never_when_switched_off(self):
        for broken in (FileNotFoundError(), subprocess.TimeoutExpired("tailscale", 10)):
            with self.subTest(broken=broken), patch.object(app.subprocess, "run", side_effect=broken):
                self.assertIsNone(app.tailnet_ip())
                self.assertIsNone(app.detect_public_origin())

        def run(argv, **_):
            # The plain command looks in the wrong place; only the one shown the socket answers.
            ok = argv[1:3] == ["--socket", app.TAILSCALE_SOCKET]
            answer = "100.64.0.1\n" if argv[-1] == "-4" else '{"Self":{"DNSName":"box.example.ts.net."}}'
            return unittest.mock.Mock(stdout=answer if ok else "")

        with patch.object(app.subprocess, "run", side_effect=run) as ran, patch.object(app.os.path, "exists", return_value=True):
            self.assertEqual(app.tailnet_ip(), "100.64.0.1")
            self.assertEqual(app.detect_public_origin(), "https://box.example.ts.net")
            ran.reset_mock()
            with patch.dict(app.os.environ, {"SERVED_HTML_TAILSCALE": "off"}):
                self.assertIsNone(app.tailnet_ip())
                self.assertIsNone(app.detect_public_origin())
            ran.assert_not_called()


if __name__ == "__main__":
    unittest.main()
