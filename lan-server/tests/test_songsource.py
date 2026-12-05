import json
import unittest

from lan_server import songsource
from lan_server.songsource import (
    SongSource, SongSourceError, UrlRejectedError, check_media_url, clean_get, parse_json_body,
)
from helpers import FakeSource, default_source_script, serve, stop


class SongSourceTest(unittest.TestCase):
    def setUp(self) -> None:
        self.server, self.port = serve(FakeSource, requests=[], script=default_source_script)
        self.sleeps = []
        self.source = SongSource(
            app_id=FakeSource.APP_ID, app_key=FakeSource.APP_KEY, sdk_key=FakeSource.SDK_KEY,
            ver=FakeSource.VER, vn=FakeSource.VN, mac=FakeSource.MAC, sn=FakeSource.SN,
            host="http://127.0.0.1:%d" % self.port, resolution="720", timeout=5,
            sleep=self.sleeps.append, now=lambda: 1_700_000_000,
        )

    def tearDown(self) -> None:
        stop(self.server)

    def _requests(self):
        return self.server.requests

    def test_resolve_builds_both_signed_requests_in_protocol_order(self) -> None:
        url = self.source.resolve("4100007")
        self.assertEqual(url, "http://cdn.test/songs/4100007.ts")
        token_request, song_request = self._requests()
        self.assertEqual(token_request["path"], "/i.php")
        self.assertEqual(song_request["path"], "/music/do.php")
        self.assertTrue(token_request["sign_valid"], "i.php 签名应为 md5(参数串 + APP_KEY)")
        self.assertTrue(song_request["sign_valid"], "do.php 签名应为 md5(参数串 + SDK_KEY)")
        self.assertEqual([key for key, _ in token_request["params"]],
                         ["appid", "mac", "sn", "time", "ver", "vn"])
        self.assertEqual([key for key, _ in song_request["params"]],
                         ["appid", "device", "ish265", "ls", "musicno", "resolution", "sn", "time", "token"])
        self.assertEqual(dict(token_request["params"])["mac"], "%s_%s" % (FakeSource.MAC, FakeSource.SN))
        self.assertEqual(dict(token_request["params"])["time"], "1700000000")
        self.assertEqual(dict(song_request["params"])["ls"], "1")
        self.assertEqual(dict(song_request["params"])["ish265"], "0")
        # token 里的 "=" 必须原样拼接，不能被编码。
        self.assertEqual(dict(song_request["params"])["token"], "tok=en=abc")

    def test_requests_carry_only_host_and_accept_headers(self) -> None:
        self.source.resolve("1")
        headers = self._requests()[0]["headers"]
        self.assertEqual(headers.get("accept"), "*/*")
        self.assertNotIn("user-agent", headers, "歌曲源风控会拒绝带 UA 的请求")
        self.assertNotIn("accept-encoding", headers)

    def test_retries_once_after_three_seconds_when_do_php_is_not_200(self) -> None:
        calls = []

        def script(path, params, valid):
            if path == "/i.php":
                return '{"code":200,"token":"t1"}', 200
            calls.append(dict(params)["musicno"])
            if len(calls) == 1:
                return '{"code":403,"msg":"检测到异常行为"}', 200
            return '{"code":200,"data":"http://cdn.test/2.ts"}', 200

        self.server.script = script
        self.assertEqual(self.source.resolve("2"), "http://cdn.test/2.ts")
        self.assertEqual(self.sleeps, [3])
        self.assertEqual(calls, ["2", "2"])

    def test_all_failures_raise_after_retry(self) -> None:
        def script(path, params, valid):
            if path == "/i.php":
                return '{"code":200,"token":"t1"}', 200
            return '{"code":403}', 200

        self.server.script = script
        with self.assertRaises(SongSourceError) as caught:
            self.source.resolve("3")
        self.assertIn("403", str(caught.exception))

    def test_http_error_on_do_php_is_reported(self) -> None:
        def script(path, params, valid):
            if path == "/i.php":
                return '{"code":200,"token":"t1"}', 200
            return "Forbidden", 403

        self.server.script = script
        with self.assertRaises(SongSourceError) as caught:
            self.source.resolve("4")
        self.assertIn("HTTP 403", str(caught.exception))

    def test_token_failure_raises(self) -> None:
        self.server.script = lambda path, params, valid: ('{"code":500}', 200)
        with self.assertRaises(SongSourceError):
            self.source.resolve("5")

    def test_bad_signature_from_server_point_of_view_is_rejected(self) -> None:
        wrong = SongSource(FakeSource.APP_ID, "wrong-key", FakeSource.SDK_KEY, "2.0", "vn", "m", "s",
                           "http://127.0.0.1:%d" % self.port, sleep=self.sleeps.append)
        with self.assertRaises(SongSourceError):
            wrong.resolve("6")

    def test_php_deprecated_prefix_is_tolerated(self) -> None:
        data = parse_json_body('<br /><b>Deprecated</b>:  Something in /i.php on line 3\n{"code":200,"token":"abc"}')
        self.assertEqual(data["token"], "abc")
        with self.assertRaises(SongSourceError):
            parse_json_body("<html>nothing</html>")


class CleanGetTest(unittest.TestCase):
    def test_clean_get_sends_minimal_headers_and_skips_encoding(self) -> None:
        import hashlib

        server, port = serve(FakeSource, requests=[], script=default_source_script)
        try:
            params = "appid=x"
            # 签名正确，模拟源才会回 200；这里重点看实际发出的请求头。
            url = "http://127.0.0.1:%d/i.php?%s&sign=%s" % (
                port, params, hashlib.md5((params + FakeSource.APP_KEY).encode()).hexdigest())
            status, body = clean_get(url, 5)
            seen = server.requests[0]
        finally:
            stop(server)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["code"], 200)
        self.assertEqual(sorted(seen["headers"]), ["accept", "host"])
        self.assertEqual(seen["headers"]["accept"], "*/*")


class CheckMediaUrlTest(unittest.TestCase):
    def test_rejects_ad_hosts_and_paths(self) -> None:
        for url in ("http://gz.ac16.vip/ad/7303235.ts", "http://cdn.ac16.vip/x/7303235.ts",
                    "http://example.com/ad_files/my_ad_video.ts", "http://example.com/x/my_ad_video.ts"):
            with self.assertRaises(UrlRejectedError, msg=url):
                check_media_url(url, "7303235")

    def test_rejects_ts_name_that_does_not_match_song_number(self) -> None:
        with self.assertRaises(UrlRejectedError):
            check_media_url("http://example.com/x/9999999.ts", "7303235")

    def test_accepts_real_source_shapes(self) -> None:
        check_media_url("http://txog.ktvsky.com/E/ts/abc/7303235.ts?sign=1", "7303235")
        check_media_url("http://download.origjoy.com/7303235.ts", "7303235")
        check_media_url("http://cdn.example.com/path/stream?token=abc", "7303235")


if __name__ == "__main__":
    unittest.main()
