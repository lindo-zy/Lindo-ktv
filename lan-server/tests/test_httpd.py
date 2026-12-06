import http.client
import json
import os
import shutil
import socket
import tempfile
import threading
import time
import types
import unittest

from lan_server.catalog import Catalog
from lan_server.discovery import PROBE, DiscoveryResponder
from lan_server.httpd import LanApp, LanHttpServer, RangeNotSatisfiable, parse_range
from lan_server.playlists import Playlists
from lan_server.queue import PlayQueue
from lan_server.songsource import SongSource
from lan_server.songstore import STATUS_DOWNLOADING, STATUS_MISSING, STATUS_READY, SongStore
from helpers import FakeCdn, FakeSource, serve, stop, synthetic_ts
from test_catalog import make_db


class ParseRangeTest(unittest.TestCase):
    def test_range_semantics(self):
        self.assertIsNone(parse_range(None, 100))
        self.assertIsNone(parse_range("bytes=abc", 100))
        self.assertIsNone(parse_range("items=0-1", 100))
        self.assertIsNone(parse_range("bytes=0-1,5-9", 100), "多段 Range 不支持，按整文件处理")
        self.assertEqual(parse_range("bytes=0-4", 100), (0, 4))
        self.assertEqual(parse_range("bytes=95-", 100), (95, 99))
        self.assertEqual(parse_range("bytes=-10", 100), (90, 99))
        self.assertEqual(parse_range("bytes=0-1000", 100), (0, 99))
        self.assertEqual(parse_range("bytes=0-0", 100), (0, 0))
        for header in ("bytes=200-", "bytes=-0", "bytes=5-2", "bytes=100-"):
            with self.assertRaises(RangeNotSatisfiable, msg=header):
                parse_range(header, 100)


class HttpApiTest(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = tempfile.mkdtemp(prefix="ktv-http-")
        self.db = os.path.join(self.dir, "muse.db")
        make_db(self.db)
        self.cdn, cdn_port = serve(FakeCdn, files={"/songs/7001.ts": synthetic_ts(180_000)})

        def source_script(path, params, valid):
            if not valid:
                return '{"code":401}', 401
            if path == "/i.php":
                return '{"code":200,"token":"t"}', 200
            return '{"code":200,"data":"http://127.0.0.1:%d/songs/7001.ts"}' % cdn_port, 200

        self.source, source_port = serve(FakeSource, requests=[], script=source_script)
        source = SongSource(FakeSource.APP_ID, FakeSource.APP_KEY, FakeSource.SDK_KEY, "2.0", "vn",
                            FakeSource.MAC, FakeSource.SN, "http://127.0.0.1:%d" % source_port,
                            sleep=lambda seconds: None)
        self.store = SongStore(os.path.join(self.dir, "songs"), source, sleep=lambda seconds: None)
        self.store.start()
        self.cached = bytes(range(256)) * 5  # 1280 字节，专门用于 Range 测试
        with open(self.store.path_for("8001.ts"), "wb") as handle:
            handle.write(self.cached)
        self.server = LanHttpServer(("127.0.0.1", 0), None)
        self.port = self.server.server_address[1]
        self.server.app = LanApp(types.SimpleNamespace(port=self.port), Catalog(self.db), self.store,
                                 PlayQueue(os.path.join(self.dir, "queue.json")),
                                 Playlists(os.path.join(self.dir, "playlists.json")),
                                 "TESTPC", "1.0.0")
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.server.app.catalog.close()  # Windows 上连接不关掉，临时目录删不干净
        self.store.stop()
        stop(self.cdn)
        stop(self.source)
        shutil.rmtree(self.dir, ignore_errors=True)

    def request(self, method, path, body=None, headers=None, host=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        connection.putrequest(method, path, skip_host=host is not None, skip_accept_encoding=True)
        if host is not None:
            connection.putheader("Host", host)
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            connection.putheader("Content-Type", "application/json")
            connection.putheader("Content-Length", str(len(data)))
        for name, value in (headers or {}).items():
            connection.putheader(name, value)
        if data is None:
            connection.putheader("Content-Length", "0")
        connection.endheaders(data)
        response = connection.getresponse()
        content = response.read()
        result = (response.status, {name.lower(): value for name, value in response.getheaders()}, content)
        connection.close()
        return result

    # ── 接口 ──────────────────────────────────────────────────────────────

    def test_ping_reports_catalog_and_cache(self) -> None:
        status, _, body = self.request("GET", "/api/ping")
        self.assertEqual(status, 200)
        payload = json.loads(body)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["name"], "TESTPC")
        self.assertEqual(payload["port"], self.port)
        self.assertTrue(payload["catalog"]["available"])
        self.assertEqual(payload["catalog"]["songs"], 2)
        self.assertEqual(payload["songs_cached"], 1)

    def test_status_page(self) -> None:
        status, headers, body = self.request("GET", "/status")
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers["content-type"])
        self.assertIn("局域网点歌服务".encode("utf-8"), body)
        self.assertIn("default-src 'none'", headers["content-security-policy"])

    def test_root_serves_admin_page(self) -> None:
        status, headers, body = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers["content-type"])
        self.assertIn("麦动 KTV 后台".encode("utf-8"), body)
        self.assertIn("media-src 'self'", headers["content-security-policy"])

    def test_catalog_query(self) -> None:
        status, _, body = self.request("POST", "/api/catalog/query",
                                       {"sql": "SELECT id, name FROM songs WHERE deleted_at IS NULL ORDER BY id", "args": []})
        self.assertEqual(status, 200)
        payload = json.loads(body)
        self.assertEqual(payload["columns"], ["id", "name"])
        self.assertEqual(payload["rows"], [["a", "晴天"], ["b", "七里香"]])

    def test_catalog_query_rejects_writes_and_bad_json(self) -> None:
        status, _, body = self.request("POST", "/api/catalog/query", {"sql": "DELETE FROM songs", "args": []})
        self.assertEqual(status, 400)
        self.assertEqual(json.loads(body)["code"], "BAD_SQL")
        status, _, _ = self.request("POST", "/api/catalog/query", None, headers={"Content-Type": "application/json"})
        self.assertEqual(status, 400)
        self.assertEqual(self.request("GET", "/api/catalog/query")[0], 404)

    def test_song_status_and_prepare_flow(self) -> None:
        status, _, body = self.request("GET", "/api/songs/7001.ts")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["status"], STATUS_MISSING)
        status, _, body = self.request("POST", "/api/songs/7001.ts/prepare")
        self.assertIn(status, (200, 202))
        self.assertIn(json.loads(body)["status"], (STATUS_DOWNLOADING, STATUS_READY))
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            payload = json.loads(self.request("GET", "/api/songs/7001.ts")[2])
            if payload["status"] == STATUS_READY:
                break
            time.sleep(0.05)
        self.assertEqual(payload["status"], STATUS_READY, payload)
        self.assertEqual(payload["url"], "/files/7001.ts")
        self.assertEqual(payload["size"], os.path.getsize(self.store.path_for("7001.ts")))
        self.assertEqual(self.request("GET", "/api/songs/7001.ts/prepare")[0], 405)
        self.assertEqual(self.request("GET", "/api/songs/no-such-file.ts")[0], 200)
        self.assertEqual(self.request("POST", "/api/songs/bad%2Fname.ts/prepare")[0], 400)

    def test_cancel_stops_a_running_download(self) -> None:
        import threading
        gate = threading.Event()
        self.cdn.gate = gate
        status, _, body = self.request("POST", "/api/songs/7001.ts/prepare")
        self.assertIn(status, (200, 202))
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline and not self.store.active():
            time.sleep(0.02)
        self.assertTrue(self.store.active(), "下载应已被工作线程接手")
        self.assertEqual(self.request("GET", "/api/songs/7001.ts/cancel")[0], 405)
        status, _, body = self.request("POST", "/api/songs/7001.ts/cancel")
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body)["cancelled"])
        gate.set()  # 放行被卡住的传输，让工作线程处理取消
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline and self.store.status("7001.ts")["status"] != STATUS_MISSING:
            time.sleep(0.05)
        self.assertEqual(self.store.status("7001.ts")["status"], STATUS_MISSING)
        self.assertFalse(os.path.exists(self.store.path_for("7001.ts")))
        status, _, body = self.request("POST", "/api/songs/7001.ts/cancel")
        self.assertFalse(json.loads(body)["cancelled"], "没有在下载的任务无需取消")
        self.assertEqual(self.request("POST", "/api/songs/bad%2Fname.ts/cancel")[0], 400)

    # ── 文件服务 ──────────────────────────────────────────────────────────

    def test_full_file_and_head(self) -> None:
        status, headers, body = self.request("GET", "/files/8001.ts")
        self.assertEqual(status, 200)
        self.assertEqual(body, self.cached)
        self.assertEqual(headers["content-length"], str(len(self.cached)))
        self.assertEqual(headers["accept-ranges"], "bytes")
        self.assertEqual(headers["content-type"], "video/mp2t")
        status, headers, body = self.request("HEAD", "/files/8001.ts")
        self.assertEqual(status, 200)
        self.assertEqual(body, b"")
        self.assertEqual(headers["content-length"], str(len(self.cached)))

    def test_range_requests(self) -> None:
        status, headers, body = self.request("GET", "/files/8001.ts", headers={"Range": "bytes=100-199"})
        self.assertEqual(status, 206)
        self.assertEqual(body, self.cached[100:200])
        self.assertEqual(headers["content-range"], "bytes 100-199/%d" % len(self.cached))
        status, headers, body = self.request("GET", "/files/8001.ts", headers={"Range": "bytes=1000-"})
        self.assertEqual((status, body), (206, self.cached[1000:]))
        status, headers, body = self.request("GET", "/files/8001.ts", headers={"Range": "bytes=-50"})
        self.assertEqual((status, body), (206, self.cached[-50:]))
        status, headers, body = self.request("HEAD", "/files/8001.ts", headers={"Range": "bytes=0-9"})
        self.assertEqual((status, body, headers["content-length"]), (206, b"", "10"))

    def test_unsatisfiable_and_missing(self) -> None:
        status, headers, _ = self.request("GET", "/files/8001.ts", headers={"Range": "bytes=999999-"})
        self.assertEqual(status, 416)
        self.assertEqual(headers["content-range"], "bytes */%d" % len(self.cached))
        self.assertEqual(self.request("GET", "/files/9999.ts")[0], 404)
        self.assertEqual(self.request("GET", "/files/..%2Fmuse.db")[0], 404)
        self.assertEqual(self.request("GET", "/files/")[0], 404)
        self.assertEqual(self.request("GET", "/api/nothing")[0], 404)

    def test_parallel_range_downloads(self) -> None:
        results = {}

        def fetch(index, start):
            results[index] = self.request("GET", "/files/8001.ts", headers={"Range": "bytes=%d-%d" % (start, start + 99)})[2]

        threads = [threading.Thread(target=fetch, args=(index, start)) for index, start in enumerate(range(0, 1000, 100))]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(15)
        self.assertEqual(b"".join(results[index] for index in sorted(results)), self.cached[:1000])

    # ── 访问限制 ──────────────────────────────────────────────────────────

    def test_host_and_origin_checks(self) -> None:
        self.assertEqual(self.request("GET", "/api/ping", host="evil.example")[0], 403)
        self.assertEqual(self.request("GET", "/api/ping", host="127.0.0.1:%d" % self.port)[0], 200)
        self.assertEqual(self.request("GET", "/api/ping", headers={"Origin": "http://evil.example"})[0], 403)
        self.assertEqual(self.request("GET", "/api/ping", headers={"Origin": "null"})[0], 200)
        self.assertEqual(self.request("GET", "/api/ping", headers={"Origin": "http://127.0.0.1:%d" % self.port})[0], 200)


class DiscoveryTest(unittest.TestCase):
    def test_reply_to_probe_with_server_info(self):
        responder = DiscoveryResponder(0, lambda: {"ok": True, "name": "TESTPC", "port": 8787})
        responder.bind()
        responder.start()
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
                probe.settimeout(5)
                probe.sendto(PROBE, ("127.0.0.1", responder.port))
                data, _ = probe.recvfrom(4096)
            reply = json.loads(data.decode("utf-8"))
            self.assertEqual(reply["type"], "ktv-lan-server")
            self.assertEqual(reply["name"], "TESTPC")
        finally:
            responder.stop()


if __name__ == "__main__":
    unittest.main()
