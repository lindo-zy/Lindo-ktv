"""后台下载管理改造的专项测试：卡片元数据 / 改名 / 声道 / 转码后 MIME / 自动转 MP4。"""
import http.client
import json
import os
import shutil
import sqlite3
import tempfile
import threading
import types
import unittest

from lan_server.catalog import Catalog
from lan_server.httpd import LanApp, LanHttpServer
from lan_server.playlists import Playlists
from lan_server.queue import PlayQueue
from lan_server.songmeta import SongMeta
from lan_server.songstore import SongStore


def make_full_db(path: str) -> None:
    connection = sqlite3.connect(path)
    connection.executescript(
        """
        CREATE TABLE songs (id TEXT PRIMARY KEY, filename TEXT, name TEXT, deleted_at TEXT,
                            available INTEGER DEFAULT 1);
        CREATE TABLE singers (id TEXT PRIMARY KEY, name TEXT, deleted_at TEXT);
        CREATE TABLE song_singer_relations (song_id TEXT, singer_id TEXT, deleted_at TEXT);
        INSERT INTO singers VALUES ('s1', '周杰伦', NULL);
        INSERT INTO songs VALUES ('a', '7001.ts', '晴天', NULL, 1),
                                ('b', '7002.ts', '七里香', NULL, 1);
        INSERT INTO song_singer_relations VALUES ('a', 's1', NULL), ('b', 's1', NULL);
        """
    )
    connection.commit()
    connection.close()


class SongMetaTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="ktv-meta-")
        self.path = os.path.join(self.dir, "song_meta.json")

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_rename_mapping_and_chain(self):
        m = SongMeta(self.path)
        m.record_rename("改名.ts", "7001.ts")
        self.assertEqual(m.origin_of("改名.ts"), "7001.ts")
        self.assertEqual(m.origin_of("7001.ts"), "7001.ts")
        # 链式改名：再改一次仍回溯到曲库原名
        m.record_rename("再改.ts", "改名.ts")
        self.assertEqual(m.origin_of("再改.ts"), "7001.ts")
        # 重新加载后映射仍在
        m2 = SongMeta(self.path)
        self.assertEqual(m2.origin_of("再改.ts"), "7001.ts")

    def test_converted_and_channel(self):
        m = SongMeta(self.path)
        m.mark_converted("7001.ts")
        m.set_channel("7001.ts", "左伴右原")
        self.assertTrue(m.is_converted("7001.ts"))
        m2 = SongMeta(self.path)
        self.assertTrue(m2.is_converted("7001.ts"))
        self.assertEqual(m2.channels().get("7001.ts"), "左伴右原")
        m2.remove("7001.ts")
        self.assertFalse(m2.is_converted("7001.ts"))


class AdminApiTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="ktv-admin-")
        self.db = os.path.join(self.dir, "muse.db")
        make_full_db(self.db)
        self.songs_dir = os.path.join(self.dir, "songs")
        os.makedirs(self.songs_dir)
        # 两首已缓存歌曲（内容是假数据，不影响接口测试）
        with open(os.path.join(self.songs_dir, "7001.ts"), "wb") as f:
            f.write(b"\x47" * 4096)
        with open(os.path.join(self.songs_dir, "7002.ts"), "wb") as f:
            f.write(b"\x47" * 2048)
        self.meta = SongMeta(os.path.join(self.dir, "song_meta.json"))
        self.app = LanApp(
            types.SimpleNamespace(port=0), Catalog(self.db),
            SongStore(self.songs_dir, None, ffmpeg=None),
            PlayQueue(os.path.join(self.dir, "queue.json")),
            Playlists(os.path.join(self.dir, "playlists.json")),
            "TESTPC", "1.0.0", songmeta=self.meta, ffmpeg=None,
        )
        self.server = LanHttpServer(("127.0.0.1", 0), self.app)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever,
                                       kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.app.catalog.close()
        shutil.rmtree(self.dir, ignore_errors=True)

    def request(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.putrequest(method, path, skip_accept_encoding=True)
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            conn.putheader("Content-Type", "application/json")
            conn.putheader("Content-Length", str(len(data)))
        else:
            conn.putheader("Content-Length", "0")
        for k, v in (headers or {}).items():
            conn.putheader(k, v)
        conn.endheaders(data)
        resp = conn.getresponse()
        content = resp.read()
        result = (resp.status, {k.lower(): v for k, v in resp.getheaders()}, content)
        conn.close()
        return result

    def test_cached_cards_have_metadata(self):
        status, _, body = self.request("GET", "/api/admin/cached")
        self.assertEqual(status, 200)
        rows = {r["file"]: r for r in json.loads(body)["files"]}
        self.assertEqual(rows["7001.ts"]["name"], "晴天")
        self.assertEqual(rows["7001.ts"]["singer"], "周杰伦")
        self.assertEqual(rows["7002.ts"]["name"], "七里香")

    def test_rename_changes_disk_file_and_mapping(self):
        status, _, body = self.request("POST", "/api/admin/song/rename",
                                       {"file": "7001.ts", "name": "晴天-改名.ts"})
        self.assertEqual(status, 200)
        self.assertFalse(os.path.exists(os.path.join(self.songs_dir, "7001.ts")))
        self.assertTrue(os.path.exists(os.path.join(self.songs_dir, "晴天-改名.ts")))
        self.assertEqual(self.meta.origin_of("晴天-改名.ts"), "7001.ts")
        # 改名后卡片仍能查到曲库元数据（通过映射回溯原名）
        rows = {r["file"]: r for r in json.loads(self.request("GET", "/api/admin/cached")[2])["files"]}
        self.assertEqual(rows["晴天-改名.ts"]["name"], "晴天")
        self.assertTrue(rows["晴天-改名.ts"]["renamed"])

    def test_rename_conflict_and_invalid(self):
        self.assertEqual(self.request("POST", "/api/admin/song/rename",
                                      {"file": "7001.ts", "name": "7002.ts"})[0], 409)
        self.assertEqual(self.request("POST", "/api/admin/song/rename",
                                      {"file": "bad/name.ts", "name": "x.ts"})[0], 400)

    def test_set_channel(self):
        status, _, body = self.request("POST", "/api/admin/song/channel",
                                       {"file": "7001.ts", "channel": "左伴右原"})
        self.assertEqual(status, 200)
        self.assertEqual(self.meta.channels().get("7001.ts"), "左伴右原")
        self.assertEqual(self.request("POST", "/api/admin/song/channel",
                                      {"file": "7001.ts", "channel": "乱写"})[0], 400)

    def test_converted_file_served_as_mp4(self):
        self.meta.mark_converted("7001.ts")
        status, headers, _ = self.request("GET", "/files/7001.ts")
        self.assertEqual(status, 200)
        self.assertEqual(headers["content-type"], "video/mp4")
        # 未标记的文件仍按 ts 的 MIME
        self.assertEqual(self.request("GET", "/files/7002.ts")[1]["content-type"], "video/mp2t")

    def test_admin_page_allows_media_src(self):
        status, headers, body = self.request("GET", "/admin")
        self.assertEqual(status, 200)
        self.assertIn("media-src 'self'", headers["content-security-policy"])


if __name__ == "__main__":
    unittest.main()
