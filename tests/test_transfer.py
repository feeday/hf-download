import csv
import hashlib
import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from hub import Hub, RequestLimits, RemoteFile, Retryable, Stopped, Target
from transfer import download, export_files, load_queue, locations, output_root, run_batch, save_queue

DATA = b"0123456789abcdefgh" * 16000
SHA = hashlib.sha256(DATA).hexdigest()


def file(name="data/a.bin", data=DATA):
    return RemoteFile("dataset", "org/demo", "main", name, len(data), hashlib.sha256(data).hexdigest())


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        s = self.server
        offset = int(self.headers.get("Range", "bytes=0-")[6:-1])
        s.requests.append((self.path, offset))
        mode = s.mode
        first = len(s.requests) == 1
        if "/api/" in self.path:
            body = json.dumps([dict(type="file", path="data/a.bin", size=len(DATA), lfs={"oid": SHA})]).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if mode == "rate" and first:
            self.send_error(429)
            return
        if mode == "deny":
            self.send_error(403)
            return
        if mode == "reject" and offset:
            self.send_error(416)
            return
        if mode == "ignore":
            offset = 0
        data = b"" if self.path.endswith("/empty") else DATA
        body = data[offset:]
        if mode == "wrong" and first:
            body = b"x" * len(body)
        self.send_response(206 if offset else 200)
        self.send_header("Content-Length", str(len(body)))
        if offset:
            start = 0 if mode == "bad-range" else offset
            self.send_header("Content-Range", f"bytes {start}-{len(data)-1}/{len(data)}")
        self.end_headers()
        if mode == "disconnect" and first:
            body = body[:12345]
        try:
            self.wfile.write(body)
        except OSError:
            pass


class TransferTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        proxy = patch.dict(os.environ, {"no_proxy": "127.0.0.1,localhost", "NO_PROXY": "127.0.0.1,localhost"})
        proxy.start()
        cls.addClassCleanup(proxy.stop)
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.url = "http://127.0.0.1:%d/prefix" % cls.server.server_port
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = output_root(temp.name)
        self.server.mode, self.server.requests = "normal", []
        self.hub = Hub(self.url, retries=1, timeout=5)
        self.now = 0
        def advance(seconds):
            self.now += seconds
            return False
        self.hub.limits = RequestLimits(clock=lambda: self.now)
        self.hub.stop.wait = advance
        self.item = file()
        self.dest, self.part = locations(self.root, self.item, self.url)

    def partial(self):
        self.part.parent.mkdir(parents=True, exist_ok=True)
        self.part.write_bytes(DATA[:301])

    def test_scan_custom_mirror(self):
        item, = self.hub.files(Target("dataset", "org/demo"))
        self.assertEqual(item, self.item)
        self.assertTrue(self.server.requests[0][0].startswith("/prefix/api/datasets/org/demo/tree/main?"))

    def test_resume_and_skip(self):
        self.partial()
        self.assertEqual(download(self.hub, self.root, self.item), "完成")
        self.assertEqual(self.dest.read_bytes(), DATA)
        self.assertFalse(self.part.exists())
        self.assertEqual(download(self.hub, self.root, self.item), "已跳过")
        self.assertEqual(self.server.requests, [("/prefix/datasets/org/demo/resolve/main/data/a.bin", 301)])

    def test_ignored_range(self):
        self.partial()
        self.server.mode = "ignore"
        download(self.hub, self.root, self.item)
        self.assertEqual(self.dest.read_bytes(), DATA)

    def test_range_refused(self):
        self.partial()
        self.server.mode = "reject"
        download(self.hub, self.root, self.item)
        self.assertEqual(self.dest.read_bytes(), DATA)
        self.assertEqual([r[1] for r in self.server.requests], [301, 0])

    def test_bad_range(self):
        self.partial()
        self.server.mode = "bad-range"
        with self.assertRaises(Retryable):
            download(self.hub, self.root, self.item)
        self.assertEqual(self.part.read_bytes(), DATA[:301])
        self.assertFalse(self.dest.exists())

    def test_network_drop(self):
        self.server.mode = "disconnect"
        download(self.hub, self.root, self.item)
        self.assertEqual(self.dest.read_bytes(), DATA)
        self.assertEqual([r[1] for r in self.server.requests], [0, 12345])

    def test_bad_hash_retry(self):
        self.server.mode = "wrong"
        download(self.hub, self.root, self.item)
        self.assertEqual(self.dest.read_bytes(), DATA)
        self.assertEqual([r[1] for r in self.server.requests], [0, 0])

    def test_rate_limit(self):
        self.server.mode = "rate"
        download(self.hub, self.root, self.item)
        self.assertEqual(len(self.server.requests), 2)
        self.assertGreaterEqual(self.now, 10)

    def test_pause_restart(self):
        def pause(n, state):
            if n:
                self.hub.stop.set()
        with self.assertRaises(Stopped):
            download(self.hub, self.root, self.item, pause)
        self.assertFalse(self.dest.exists())
        self.assertGreater(self.part.stat().st_size, 0)
        download(Hub(self.url), self.root, self.item)
        self.assertEqual(self.dest.read_bytes(), DATA)

    def test_keep_existing(self):
        self.dest.parent.mkdir(parents=True)
        self.dest.write_bytes(b"X" * len(DATA))
        with self.assertRaises(FileExistsError):
            download(self.hub, self.root, self.item)
        self.assertEqual(self.dest.read_bytes(), b"X" * len(DATA))
        self.assertFalse(self.server.requests)

    def test_mixed_parallel_batch(self):
        blob = hashlib.sha1(f"blob {len(DATA)}\0".encode() + DATA, usedforsecurity=False).hexdigest()
        files = [file(), file("empty", b""), RemoteFile("model", "org/demo", "main", "m.pt", len(DATA), oid=blob)]
        reports = {}
        run_batch(self.hub, self.root, enumerate(files), 3, lambda i, n, state, reason: reports.update({i: state}))
        self.assertEqual(reports, {0: "完成", 1: "完成", 2: "完成"})
        self.assertEqual((self.root / files[2].relative).read_bytes(), DATA)
        self.assertTrue((self.root / files[1].relative).exists())

    def test_forbidden_is_reported(self):
        self.server.mode = "deny"
        reports = []
        run_batch(self.hub, self.root, enumerate([self.item]), 2, lambda *a: reports.append(a))
        self.assertEqual(reports[-1][2], "失败")
        self.assertIn("403", reports[-1][3])
        self.assertEqual(len(self.server.requests), 1)

    def test_saved_queue_and_csv(self):
        task = self.root / "queue.json"
        save_queue(task, self.url, self.root, [self.item])
        self.assertEqual(load_queue(task), (self.url, str(self.root), [self.item], True))
        self.assertNotIn("token", task.read_text(encoding="utf-8").lower())
        dest = self.root / "test.csv"
        export_files(dest, [(file("=demo.txt"), True, "vi", "完成", "")])
        with dest.open(encoding="utf-8-sig", newline="") as stream:
            rows = list(csv.reader(stream))
        self.assertEqual(rows[1][4], "'=demo.txt")
