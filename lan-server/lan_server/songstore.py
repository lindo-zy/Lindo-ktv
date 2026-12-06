"""歌曲仓库：按需从歌曲源下载、解密、校验，并跟踪每首歌的状态。

只有一个下载线程，按先来后到处理：歌曲源对并发和陌生设备敏感，排队比并发稳。
状态在内存里；"已就绪"以歌曲目录里的正式文件为准，服务重启后自然恢复。
"""
from __future__ import annotations

import collections
import logging
import os
import re
import threading
import time
import urllib.error
import urllib.request
from typing import Callable, Optional

from . import songvalidate, tsdecrypt
from .ffmpeg_util import find_ffmpeg, ts_to_mp4
from .songsource import SongSource, SongSourceError, UrlRejectedError, check_media_url

LOG = logging.getLogger("lan_server.songstore")

STATUS_MISSING = "missing"
STATUS_DOWNLOADING = "downloading"
STATUS_READY = "ready"
STATUS_FAILED = "failed"

MAX_ATTEMPTS = 3
FAILED_MEMORY_S = 600.0
DOWNLOAD_CHUNK = 256 * 1024
DOWNLOAD_TIMEOUT_S = 30.0
DOWNLOAD_USER_AGENT = "okhttp/3.12.13"

_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,119}$")
# 共享目录里的歌是「歌手+歌名.mp4」这类中文名，不能再用纯 ASCII 白名单；
# 改成黑名单：只拦路径分隔符、Windows 非法字符、控制字符与路径穿越。
_INVALID_NAME_CHARS = set('/\\:*?"<>|')
_TEMP_SUFFIXES = (".download", ".decrypted", ".mp4tmp")


def valid_name(name: str) -> bool:
    """文件名是曲库 ``songs.filename`` 或共享里的「歌手+歌名.mp4」。

    只接受单段名字：不含路径分隔符、不以点开头、不含 ``..``，杜绝路径穿越；
    其余字符（中文、``+``、空格等）放行，否则 SMB 歌曲既点不了歌也进不了歌单。
    """
    if not name or len(name) > 200 or ".." in name or name.startswith("."):
        return False
    if any(ch in _INVALID_NAME_CHARS or ord(ch) < 0x20 for ch in name):
        return False
    return 1 <= len(os.path.splitext(name)[1]) <= 8


class _Cancelled(Exception):
    pass


class _SongFailed(Exception):
    """下载到了内容但不可用（过小、解密失败、校验不通过）。"""


class _Downloader:
    """下载函数，单独成类便于测试替换。"""

    def __call__(
        self,
        url: str,
        dest: str,
        progress: Callable[[int, int], None],
        cancelled: Callable[[], bool],
        check_url: Optional[Callable[[str], None]] = None,
    ) -> None:
        request = urllib.request.Request(url, headers={"User-Agent": DOWNLOAD_USER_AGENT, "Accept": "*/*"})
        received = 0
        try:
            response = urllib.request.urlopen(request, timeout=DOWNLOAD_TIMEOUT_S)
        except urllib.error.HTTPError as error:
            # HTTPError 对象里挂着一个没读完的响应连接，必须显式关闭。
            error.close()
            raise SongSourceError("下载失败：HTTP %d %s" % (error.code, error.reason)) from None
        with response:
            # 跟随跳转之后的最终地址也要过一遍可信校验。
            if check_url is not None:
                check_url(response.geturl())
            if getattr(response, "status", 200) != 200:
                raise SongSourceError("下载失败：HTTP %s" % response.status)
            total = int(response.headers.get("Content-Length") or 0)
            with open(dest, "wb") as output:
                while True:
                    if cancelled():
                        raise _Cancelled()
                    block = response.read(DOWNLOAD_CHUNK)
                    if not block:
                        break
                    output.write(block)
                    received += len(block)
                    progress(received, total)
        if total > 0 and received != total:
            raise SongSourceError("下载不完整：收到 %d 字节，应为 %d 字节" % (received, total))


class SongStore:
    def __init__(
        self,
        songs_dir: str,
        source: SongSource,
        strict_url_check: bool = True,
        downloader: Optional[_Downloader] = None,
        sleep: Callable[[float], None] = time.sleep,
        decryptor: Callable[[str, str], bool] = tsdecrypt.decrypt_file,
        inspector: Callable[[str, bool], songvalidate.Inspection] = songvalidate.inspect,
        ffmpeg: Optional[str] = None,
        converter: Callable[[str, str, str], "tuple[bool, str]"] = ts_to_mp4,
        songmeta=None,
    ) -> None:
        self.songs_dir = os.path.abspath(songs_dir)
        self.source = source
        self.strict_url_check = strict_url_check
        self._downloader = downloader or _Downloader()
        self._sleep = sleep
        self._decrypt = decryptor
        self._inspect = inspector
        # 下载后自动把 TS 转成 MP4 容器（可选依赖：没装 ffmpeg 时保持原 TS 落盘）
        self.ffmpeg = ffmpeg if ffmpeg is not None else find_ffmpeg()
        self._converter = converter
        self.songmeta = songmeta
        self._lock = threading.RLock()
        self._wakeup = threading.Condition(self._lock)
        self._queue: collections.deque = collections.deque()
        self._queued: set = set()
        self._states: dict = {}
        self._cancel: set = set()
        self._current: Optional[str] = None
        self._stopped = False
        self._thread: Optional[threading.Thread] = None

    # ── 生命周期 ──────────────────────────────────────────────────────────

    def start(self) -> None:
        os.makedirs(self.songs_dir, exist_ok=True)
        self._cleanup_temp_files()
        self._thread = threading.Thread(target=self._worker, name="lan-song-worker", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        with self._lock:
            self._stopped = True
            self._cancel.update(self._queued)
            if self._current:
                self._cancel.add(self._current)
            self._wakeup.notify_all()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout)

    def _cleanup_temp_files(self) -> None:
        try:
            entries = os.listdir(self.songs_dir)
        except OSError:
            return
        for entry in entries:
            if entry.endswith(_TEMP_SUFFIXES):
                try:
                    os.remove(os.path.join(self.songs_dir, entry))
                except OSError:
                    pass

    # ── 路径与状态 ────────────────────────────────────────────────────────

    def path_for(self, name: str) -> str:
        return os.path.join(self.songs_dir, name)

    def _ready_entry(self, name: str) -> Optional[dict]:
        path = self.path_for(name)
        try:
            size = os.path.getsize(path)
        except OSError:
            return None
        return self._entry(name, STATUS_READY, size=size, progress=100)

    @staticmethod
    def _entry(name: str, status: str, progress: int = 0, received: int = 0, total: int = 0,
               size: int = 0, error: str = "") -> dict:
        return {
            "ok": True,
            "file": name,
            "status": status,
            "progress": progress,
            "received": received,
            "total": total,
            "size": size,
            "url": "/files/" + name,
            "error": error,
        }

    def _state_entry(self, name: str) -> dict:
        state = self._states.get(name) or {}
        status = state.get("status", STATUS_MISSING)
        if status == STATUS_MISSING:
            return self._entry(name, STATUS_MISSING)
        return self._entry(
            name,
            status,
            progress=int(state.get("progress", 0)),
            received=int(state.get("received", 0)),
            total=int(state.get("total", 0)),
            error=str(state.get("error", "")),
        )

    def status(self, name: str) -> dict:
        if not valid_name(name):
            raise ValueError("invalid file name")
        with self._lock:
            self._prune(name)
            ready = self._ready_entry(name)
            return ready or self._state_entry(name)

    def _prune(self, name: str) -> None:
        """失败记录只保留一段时间，避免同一首歌被反复触发；过期后回到 missing。"""
        state = self._states.get(name)
        if state and state.get("status") == STATUS_FAILED:
            if time.monotonic() - state.get("updated", 0.0) > FAILED_MEMORY_S:
                del self._states[name]

    # ── 对外动作 ──────────────────────────────────────────────────────────

    def prepare(self, name: str) -> dict:
        """缺失则排队下载；立即返回当前状态。"""
        if not valid_name(name):
            raise ValueError("invalid file name")
        with self._lock:
            ready = self._ready_entry(name)
            if ready:
                self._states.pop(name, None)
                return ready
            state = self._states.get(name)
            if state and state.get("status") == STATUS_DOWNLOADING:
                return self._state_entry(name)
            self._states[name] = {
                "status": STATUS_DOWNLOADING,
                "progress": 0,
                "received": 0,
                "total": 0,
                "error": "",
                "updated": time.monotonic(),
            }
            self._cancel.discard(name)
            if name not in self._queued:
                self._queued.add(name)
                self._queue.append(name)
                self._wakeup.notify_all()
            LOG.info("queued %s (pending=%d)", name, len(self._queue))
            return self._state_entry(name)

    def cancel(self, name: str) -> bool:
        with self._lock:
            if name in self._queued:
                self._queued.discard(name)
                try:
                    self._queue.remove(name)
                except ValueError:
                    pass
                self._states.pop(name, None)
                return True
            if self._current == name:
                self._cancel.add(name)
                return True
            return False

    def active(self) -> list:
        with self._lock:
            return [self._state_entry(name) for name in list(self._queued) + ([self._current] if self._current else [])
                    if (self._states.get(name) or {}).get("status") == STATUS_DOWNLOADING]

    def cached_names(self) -> list:
        try:
            return sorted(entry for entry in os.listdir(self.songs_dir) if valid_name(entry))
        except OSError:
            return []

    # ── 下载线程 ──────────────────────────────────────────────────────────

    def _worker(self) -> None:
        while True:
            with self._lock:
                while not self._queue and not self._stopped:
                    self._wakeup.wait(timeout=1.0)
                if self._stopped:
                    return
                name = self._queue.popleft()
                self._queued.discard(name)
                self._current = name
            try:
                self._process(name)
            finally:
                with self._lock:
                    self._current = None
                    self._cancel.discard(name)

    def _update(self, name: str, **fields) -> None:
        with self._lock:
            state = self._states.setdefault(name, {"status": STATUS_DOWNLOADING})
            state.update(fields)
            state["updated"] = time.monotonic()

    def _is_cancelled(self, name: str) -> bool:
        with self._lock:
            return name in self._cancel or self._stopped

    def _remove(self, *paths: str) -> None:
        for path in paths:
            try:
                os.remove(path)
            except OSError:
                pass

    def _process(self, name: str) -> None:
        music_no = os.path.splitext(name)[0]
        final = self.path_for(name)
        part = final + ".download"
        decrypted = final + ".decrypted"
        last_error = "未知错误"
        for attempt in range(1, MAX_ATTEMPTS + 1):
            if self._is_cancelled(name):
                LOG.info("download cancelled: %s", name)
                return
            try:
                url = self.source.resolve(music_no)
                if self.strict_url_check:
                    check_media_url(url, music_no)
                self._remove(part, decrypted)
                self._downloader(
                    url, part, self._progress_sink(name), lambda: self._is_cancelled(name),
                    self._url_check(music_no),
                )
                if os.path.getsize(part) < songvalidate.MIN_VALID_FILE_SIZE:
                    raise _SongFailed("文件过小（%d 字节）" % os.path.getsize(part))
                if tsdecrypt.is_encrypted(part):
                    if not self._decrypt(part, decrypted):
                        raise _SongFailed("歌曲解密失败")
                    os.replace(decrypted, part)
                inspection = self._inspect(part, songvalidate.requires_transport_stream(name))
                if not inspection.valid:
                    if inspection.duration_ms is not None:
                        raise _SongFailed("服务器只返回了试听片段（%d 秒）" % (inspection.duration_ms // 1000))
                    raise _SongFailed("不是有效的歌曲视频（%s）" % inspection.reason)
                # 下载后自动转 MP4：TS → MP4 容器（保留 .ts 文件名，电视端按原名点歌不受影响）。
                # 转码失败不丢歌：清掉半成品，保留原始 TS 内容照常落盘。
                if self.ffmpeg and songvalidate.requires_transport_stream(name):
                    mp4_tmp = final + ".mp4tmp"
                    ok, how = self._converter(part, mp4_tmp, self.ffmpeg)
                    if ok and os.path.isfile(mp4_tmp) and os.path.getsize(mp4_tmp) > 0:
                        os.replace(mp4_tmp, final)
                        if self.songmeta is not None:
                            self.songmeta.mark_converted(name)
                        LOG.info("converted %s to mp4 via %s", name, how)
                    else:
                        self._remove(mp4_tmp)
                        LOG.warning("convert failed for %s (%s); keeping original TS", name, how)
                os.replace(part, final)
                size = os.path.getsize(final)
                with self._lock:
                    self._states.pop(name, None)
                LOG.info("ready %s size=%d attempt=%d", name, size, attempt)
                return
            except _Cancelled:
                self._remove(part, decrypted)
                with self._lock:
                    self._states.pop(name, None)
                return
            except UrlRejectedError as error:
                last_error = str(error)
                self._remove(part, decrypted)
                LOG.warning("url rejected for %s: %s", name, last_error)
                break
            except (SongSourceError, _SongFailed) as error:
                last_error = str(error)
            except Exception as error:  # 网络、磁盘等
                last_error = "%s: %s" % (type(error).__name__, error)
            self._remove(part, decrypted)
            LOG.warning("attempt %d/%d failed for %s: %s", attempt, MAX_ATTEMPTS, name, last_error)
            if attempt < MAX_ATTEMPTS:
                self._update(name, status=STATUS_DOWNLOADING, progress=0, received=0, total=0, error=last_error)
                self._sleep(1.5 * attempt)
        self._update(name, status=STATUS_FAILED, progress=0, received=0, total=0, error=last_error)
        LOG.error("failed %s: %s", name, last_error)

    def _url_check(self, music_no: str) -> Optional[Callable[[str], None]]:
        if not self.strict_url_check:
            return None
        return lambda final_url: check_media_url(final_url, music_no)

    def _progress_sink(self, name: str) -> Callable[[int, int], None]:
        last_percent = [-1]

        def report(received: int, total: int) -> None:
            percent = min(100, received * 100 // total) if total > 0 else 0
            if percent != last_percent[0]:
                last_percent[0] = percent
                self._update(name, status=STATUS_DOWNLOADING, progress=percent, received=received, total=total)

        return report
