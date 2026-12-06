import os
import shutil
import tempfile
import time
import unittest

from lan_server.songsource import SongSource
from lan_server.songstore import (
    STATUS_DOWNLOADING, STATUS_FAILED, STATUS_MISSING, STATUS_READY, SongStore, valid_name,
)
from lan_server.tsdecrypt_keys import THUNDER_KEYS
from helpers import FakeCdn, FakeSource, SIGNATURES, encrypt_ts, serve, stop, synthetic_ts

# 密钥表来自本地文件（不入库）；新克隆环境缺 local_keys.json 时跳过依赖密钥的用例。
KEYS_READY = len(THUNDER_KEYS) == 16
REQUIRES_KEYS = unittest.skipUnless(KEYS_READY, "解密密钥表不可用（缺 lan-server/local_keys.json）")

FULL_SONG = synthetic_ts(180_000)


@REQUIRES_KEYS
class SongStoreTest(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = tempfile.mkdtemp(prefix="ktv-store-")
        self.files = {}
        self.source_calls = []
        self.cdn, self.cdn_port = serve(FakeCdn, files=self.files)
        self.source_server, self.source_port = serve(FakeSource, requests=[], script=self._source_script)
        self.stores = []
        self.sleeps = []

    def tearDown(self) -> None:
        for store in self.stores:
            store.stop()
        stop(self.cdn)
        stop(self.source_server)
        shutil.rmtree(self.dir, ignore_errors=True)

    # ── 工具 ──────────────────────────────────────────────────────────────

    def _source_script(self, path, params, valid):
        if not valid:
            return '{"code":401}', 401
        if path == "/i.php":
            return '{"code":200,"token":"t=1"}', 200
        music_no = dict(params)["musicno"]
        self.source_calls.append(music_no)
        url = "http://127.0.0.1:%d/songs/%s.ts" % (self.cdn_port, music_no)
        return '{"code":200,"data":"%s"}' % url, 200

    def _store(self, subdir="songs", strict=True, downloader=None) -> SongStore:
        source = SongSource(FakeSource.APP_ID, FakeSource.APP_KEY, FakeSource.SDK_KEY, "2.0", "vn",
                            FakeSource.MAC, FakeSource.SN, "http://127.0.0.1:%d" % self.source_port,
                            sleep=self.sleeps.append)
        store = SongStore(os.path.join(self.dir, subdir), source, strict_url_check=strict,
                          downloader=downloader, sleep=self.sleeps.append)
        self.stores.append(store)
        return store

    def _wait_until(self, store: SongStore, name: str, *statuses: str, timeout: float = 15.0) -> dict:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            status = store.status(name)
            if status["status"] in statuses:
                return status
            time.sleep(0.02)
        self.fail("status of %s did not reach %s: %s" % (name, statuses, store.status(name)))

    # ── 用例 ──────────────────────────────────────────────────────────────

    def test_prepare_downloads_decrypts_and_becomes_ready(self) -> None:
        plain = FULL_SONG + b"\x00" * 7  # 末尾 7 字节不足一个 AES 块，验证原样保留
        self.files["/songs/1001.ts"] = encrypt_ts(plain, THUNDER_KEYS[4], SIGNATURES["THUNDERCRYP3"], 16, 3, 1, 4)
        store = self._store()
        store.start()
        first = store.prepare("1001.ts")
        self.assertEqual(first["status"], STATUS_DOWNLOADING)
        self.assertEqual(first["url"], "/files/1001.ts")
        ready = self._wait_until(store, "1001.ts", STATUS_READY)
        self.assertEqual(ready["progress"], 100)
        self.assertEqual(ready["size"], len(plain))
        with open(store.path_for("1001.ts"), "rb") as handle:
            self.assertEqual(handle.read(), plain, "下载 + 解密后的文件应与原始 TS 完全一致")
        self.assertEqual(store.cached_names(), ["1001.ts"])
        self.assertEqual(sorted(os.listdir(store.songs_dir)), ["1001.ts"], "临时文件必须清理")
        # 已就绪时再 prepare 不会再访问歌曲源。
        calls = len(self.source_calls)
        self.assertEqual(store.prepare("1001.ts")["status"], STATUS_READY)
        self.assertEqual(len(self.source_calls), calls)

    def test_plain_song_is_kept_untouched(self) -> None:
        self.files["/songs/1002.ts"] = FULL_SONG
        store = self._store()
        store.start()
        store.prepare("1002.ts")
        self._wait_until(store, "1002.ts", STATUS_READY)
        with open(store.path_for("1002.ts"), "rb") as handle:
            self.assertEqual(handle.read(), FULL_SONG)

    def test_preview_clip_is_rejected_and_cleaned(self) -> None:
        self.files["/songs/1003.ts"] = synthetic_ts(25_000)
        store = self._store()
        store.start()
        store.prepare("1003.ts")
        failed = self._wait_until(store, "1003.ts", STATUS_FAILED)
        self.assertIn("试听片段", failed["error"])
        self.assertFalse(os.path.exists(store.path_for("1003.ts")))
        self.assertFalse(os.path.exists(store.path_for("1003.ts") + ".download"))

    def test_source_failure_retries_then_fails(self) -> None:
        store = self._store()
        store.start()
        store.prepare("2001.ts")  # CDN 上没有这个文件 → 404
        failed = self._wait_until(store, "2001.ts", STATUS_FAILED, timeout=30)
        self.assertIn("HTTP 404", failed["error"])
        self.assertEqual(len(self.source_calls), 3, "失败后应重新取址并重试，共 3 次")
        self.assertEqual(self.sleeps.count(1.5), 1)
        self.assertEqual(self.sleeps.count(3.0), 1)

    def test_ad_url_is_rejected_without_retry(self) -> None:
        self.source_server.script = lambda path, params, valid: (
            ('{"code":200,"token":"t"}', 200) if path == "/i.php"
            else ('{"code":200,"data":"http://gz.ac16.vip/ad_files/my_ad_video.ts"}', 200))
        store = self._store()
        store.start()
        store.prepare("3001.ts")
        failed = self._wait_until(store, "3001.ts", STATUS_FAILED)
        self.assertIn("广告", failed["error"])
        self.assertEqual(len(self.source_server.requests), 2, "只在取址阶段失败一次，不重试")

    def test_strict_check_can_be_disabled(self) -> None:
        """文件名与编号不符的地址：严格模式拒绝，关闭严格校验后接受。"""
        self.source_server.script = lambda path, params, valid: (
            ('{"code":200,"token":"t"}', 200) if path == "/i.php"
            else ('{"code":200,"data":"http://127.0.0.1:%d/other-name.ts"}' % self.cdn_port, 200))
        self.files["/other-name.ts"] = FULL_SONG
        strict = self._store(subdir="songs-strict")
        strict.start()
        strict.prepare("4001.ts")
        failed = self._wait_until(strict, "4001.ts", STATUS_FAILED)
        self.assertIn("不符", failed["error"])
        lenient = self._store(subdir="songs-lenient", strict=False)
        lenient.start()
        lenient.prepare("4001.ts")
        self._wait_until(lenient, "4001.ts", STATUS_READY)

    def test_status_of_unknown_song_is_missing(self) -> None:
        store = self._store()
        self.assertEqual(store.status("9999.ts")["status"], STATUS_MISSING)
        self.assertEqual(store.active(), [])

    def test_cancel_queued_download(self) -> None:
        store = self._store()
        self.files["/songs/5001.ts"] = FULL_SONG
        self.assertEqual(store.prepare("5001.ts")["status"], STATUS_DOWNLOADING)
        self.assertTrue(store.cancel("5001.ts"))
        self.assertEqual(store.status("5001.ts")["status"], STATUS_MISSING)
        store.start()
        time.sleep(0.2)
        self.assertFalse(os.path.exists(store.path_for("5001.ts")))
        self.assertFalse(store.cancel("5001.ts"))

    def test_invalid_names_are_rejected(self) -> None:
        store = self._store()
        for name in ("../x.ts", "a/b.ts", "", ".hidden", "x".ljust(200, "x"), "dir", "a|b.ts"):
            with self.assertRaises(ValueError, msg=name):
                store.prepare(name)
        self.assertTrue(valid_name("4100007.ts"))
        self.assertTrue(valid_name("a_b-1.mp3"))
        # 共享目录里的中文名与空格要能点歌（伍佰 & China Blue+泪桥.mp4 这类真实文件）
        self.assertTrue(valid_name("伍佰 & China Blue+泪桥.mp4"))
        self.assertTrue(valid_name("bad name.ts"))

    def test_prepare_reports_progress_then_ready(self) -> None:
        self.files["/songs/6001.ts"] = FULL_SONG
        seen = []
        store = self._store()
        store.start()
        store.prepare("6001.ts")
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            status = store.status("6001.ts")
            if status["status"] == STATUS_READY:
                break
            seen.append(status["progress"])
            time.sleep(0.005)
        self.assertEqual(store.status("6001.ts")["status"], STATUS_READY)
        self.assertEqual(seen, sorted(seen), "进度应单调不减")

    def test_temp_files_from_previous_run_are_removed_on_start(self) -> None:
        songs = os.path.join(self.dir, "songs")
        os.makedirs(songs)
        with open(os.path.join(songs, "1.ts.download"), "wb") as handle:
            handle.write(b"x")
        with open(os.path.join(songs, "1.ts.decrypted"), "wb") as handle:
            handle.write(b"x")
        with open(os.path.join(songs, "2.ts"), "wb") as handle:
            handle.write(b"y")
        store = self._store()
        store.start()
        self.assertEqual(os.listdir(songs), ["2.ts"])


if __name__ == "__main__":
    unittest.main()
