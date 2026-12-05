"""歌曲源取址协议，与 App 内 ktv_api.js 的实现保持一致。

两个请求：
  1. ``/i.php``      取 token：appid, mac, sn, time, ver, vn       sign = md5(参数串 + APP_KEY)
  2. ``/music/do.php`` 取地址：appid, device, ish265, ls, musicno,
                       resolution, sn, time, token                  sign = md5(参数串 + SDK_KEY)

参数顺序、token 原样拼接、签名算法都不能改。歌曲源的风控只放行"干净"的请求：
只带 Host 与 Accept，不带 User-Agent / Accept-Encoding（见 KtvJsBridge.rawRequest）。
"""
from __future__ import annotations

import hashlib
import http.client
import json
import logging
import re
import time
import urllib.parse
from typing import Callable, Optional

LOG = logging.getLogger("lan_server.songsource")

_GETTER = Callable[[str, float], "tuple[int, str]"]


class SongSourceError(Exception):
    """取址失败，可以换一次 token 重试。"""


class UrlRejectedError(SongSourceError):
    """歌曲源返回的地址不可信（广告或编号不符），重试没有意义。"""


def clean_get(url: str, timeout: float) -> "tuple[int, str]":
    """只发送 Host 与 Accept 的 GET 请求，返回 (状态码, 响应正文)。"""
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https"):
        raise SongSourceError("歌曲源地址协议不支持: %s" % parts.scheme)
    connection_type = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
    connection = connection_type(parts.hostname, parts.port, timeout=timeout)
    try:
        path = parts.path or "/"
        if parts.query:
            path += "?" + parts.query
        connection.putrequest("GET", path, skip_accept_encoding=True)
        connection.putheader("Accept", "*/*")
        connection.endheaders()
        response = connection.getresponse()
        body = response.read()
        status = response.status
    finally:
        connection.close()
    return status, body.decode("utf-8", "replace")


def parse_json_body(body: str) -> dict:
    """部分节点会在 JSON 前输出 PHP Deprecated 提示，从第一个 "{" 开始解析。"""
    start = body.find("{")
    if start < 0:
        raise SongSourceError("歌曲源返回的内容不是 JSON")
    try:
        data = json.loads(body[start:])
    except ValueError as error:
        raise SongSourceError("歌曲源返回的内容不是 JSON: %s" % error) from error
    if not isinstance(data, dict):
        raise SongSourceError("歌曲源返回的内容不是 JSON 对象")
    return data


def check_media_url(url: str, music_no: str) -> None:
    """与 tools/download_song.py 的 check_media_url 一致。"""
    parts = urllib.parse.urlsplit(url)
    host = (parts.hostname or "").lower().rstrip(".")
    path = urllib.parse.unquote(parts.path).lower()
    if host == "ac16.vip" or host.endswith(".ac16.vip") or "/ad_files/" in path or "my_ad_video" in path:
        raise UrlRejectedError("歌曲源返回了广告地址")
    if music_no and path.endswith(".ts") and path.rsplit("/", 1)[-1] != "%s.ts" % music_no:
        raise UrlRejectedError("歌曲源地址的文件名与歌曲编号不符")


class SongSource:
    def __init__(
        self,
        app_id: str,
        app_key: str,
        sdk_key: str,
        ver: str,
        vn: str,
        mac: str,
        sn: str,
        host: str,
        resolution: str = "720",
        timeout: float = 8.0,
        getter: Optional[_GETTER] = None,
        sleep: Callable[[float], None] = time.sleep,
        now: Callable[[], int] = lambda: int(time.time()),
    ) -> None:
        self.app_id = app_id
        self.app_key = app_key
        self.sdk_key = sdk_key
        self.ver = ver
        self.vn = vn
        self.mac = mac
        self.sn = sn
        self.host = host.rstrip("/")
        self.resolution = resolution
        self.timeout = timeout
        self._get = getter or clean_get
        self._sleep = sleep
        self._now = now

    @property
    def device(self) -> str:
        return "%s_%s" % (self.mac, self.sn)

    @staticmethod
    def _md5(text: str) -> str:
        return hashlib.md5(text.encode("utf-8")).hexdigest()

    def fetch_token(self) -> str:
        # 参数顺序与签名拼接必须与 ktv_api.js 的 getToken 一致。
        params = "appid=%s&mac=%s&sn=%s&time=%d&ver=%s&vn=%s" % (
            self.app_id, self.device, self.sn, self._now(), self.ver, self.vn,
        )
        status, body = self._get(self.host + "/i.php?" + params + "&sign=" + self._md5(params + self.app_key), self.timeout)
        if status != 200:
            raise SongSourceError("取 token 失败：HTTP %d" % status)
        data = parse_json_body(body)
        token = data.get("token")
        if str(data.get("code")) != "200" or not isinstance(token, str) or not token:
            raise SongSourceError("取 token 失败：code=%s" % data.get("code"))
        return token

    def _request_song_url(self, music_no: str, token: str) -> "tuple[Optional[str], object]":
        """返回 (下载地址, do.php 的 code)；拿不到地址时地址为 None。"""
        # token 里的 "=" 原样拼接，不做 URL 编码。
        params = "appid=%s&device=%s&ish265=0&ls=1&musicno=%s&resolution=%s&sn=%s&time=%d&token=%s" % (
            self.app_id, self.device, music_no, self.resolution, self.sn, self._now(), token,
        )
        status, body = self._get(
            self.host + "/music/do.php?" + params + "&sign=" + self._md5(params + self.sdk_key), self.timeout,
        )
        if status != 200:
            raise SongSourceError("取地址失败：HTTP %d（多为歌曲源对当前出口 IP 的试用窗口到期）" % status)
        data = parse_json_body(body)
        code = data.get("code")
        if str(code) != "200":
            return None, code
        url = data.get("data")
        if isinstance(url, str) and re.match(r"^https?://", url, re.IGNORECASE):
            return url, code
        return None, code

    def resolve(self, music_no: str) -> str:
        """返回下载地址；全部失败抛 SongSourceError。"""
        token = self.fetch_token()
        url, code = self._request_song_url(music_no, token)
        if url is None:
            # do.php 返回非 200 多为风控限流：同一 token 等 3 秒重试一次。
            self._sleep(3)
            url, code = self._request_song_url(music_no, token)
        if url is None:
            raise SongSourceError("歌曲源没有返回下载地址（do.php code=%s）" % code)
        return url
