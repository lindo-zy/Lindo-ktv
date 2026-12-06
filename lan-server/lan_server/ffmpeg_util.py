"""ffmpeg 探测与 TS → MP4 封装（下载后自动转码用）。

设计原则：
- 零硬依赖：找不到 ffmpeg 时返回 None，调用方据此跳过转码、保留原 .ts 行为。
- 优先流拷贝（-c copy，秒级、无损）；容器不兼容时回退到 H.264/AAC 重编码。
- 只用标准库 subprocess，不引入第三方包。
"""
from __future__ import annotations

import glob
import logging
import os
import shutil
import subprocess
from typing import Optional

LOG = logging.getLogger("lan_server.ffmpeg")

_RECODE_FALLBACK = False  # 流拷贝失败时是否重编码（默认关，避免慢且吃 CPU）


def find_ffmpeg(explicit: Optional[str] = None) -> Optional[str]:
    """定位 ffmpeg.exe：显式配置 > PATH > Windows winget/常见安装目录。"""
    candidates = []
    if explicit:
        candidates.append(explicit)
    found = shutil.which("ffmpeg")
    if found:
        candidates.append(found)
    # winget 安装的 Gyan.FFmpeg，路径带版本目录，用 glob 兜底
    patterns = [
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "WinGet", "Packages",
                     "Gyan.FFmpeg*", "*", "bin", "ffmpeg.exe"),
        r"C:\Program Files\Gyan\FFmpeg\bin\ffmpeg.exe",
        "/usr/bin/ffmpeg", "/usr/local/bin/ffmpeg",
    ]
    for pattern in patterns:
        if pattern:
            candidates.extend(glob.glob(pattern))
    for candidate in candidates:
        if candidate and os.path.isfile(candidate):
            return candidate
    return None


def _run(args: list[str], timeout: int) -> tuple[int, str]:
    try:
        proc = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              timeout=timeout)
    except (OSError, subprocess.SubprocessError) as error:
        return -1, str(error)
    return proc.returncode, proc.stderr.decode("utf-8", "replace")[-800:]


def probe_duration_ms(ffmpeg: str, path: str, timeout: int = 30) -> Optional[int]:
    """用 ffprobe 同目录的 ffmpeg -i 读时长（毫秒）；失败返回 None。"""
    code, err = _run([ffmpeg, "-hide_banner", "-i", path], timeout)
    # ffmpeg -i 无输出文件时会在 stderr 打印 Duration: HH:MM:SS.xx，退出码非 0 属正常
    import re
    match = re.search(r"Duration:\s*(\d+):(\d+):(\d+\.\d+)", err)
    if not match:
        return None
    hours, minutes, seconds = match.groups()
    return int((int(hours) * 3600 + int(minutes) * 60 + float(seconds)) * 1000)


def ts_to_mp4(ffmpeg: str, src: str, dst: str, timeout: int = 300) -> tuple[bool, str]:
    """把 TS 封装成 MP4。先试流拷贝；必要时回退重编码。返回 (成功, 说明)。"""
    base = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", src]
    # 显式指定输出格式：临时文件名是 .mp4tmp，ffmpeg 无法靠扩展名推断封装格式。
    mux = ["-f", "mp4"]
    # 第一步：流拷贝（保留原音轨，含双声道/双音轨），最快无损
    code, err = _run(base + ["-c", "copy"] + mux + ["-movflags", "+faststart", dst], timeout)
    if code == 0 and os.path.isfile(dst) and os.path.getsize(dst) > 0:
        return True, "copy"
    if os.path.exists(dst):
        try:
            os.remove(dst)
        except OSError:
            pass
    if not _RECODE_FALLBACK:
        return False, err or "流拷贝失败"
    # 回退：H.264 视频 + AAC 音频重编码
    code, err = _run(base + ["-c:v", "libx264", "-preset", "veryfast", "-c:a", "aac"]
                     + mux + ["-movflags", "+faststart", dst], timeout)
    if code == 0 and os.path.isfile(dst) and os.path.getsize(dst) > 0:
        return True, "reencode"
    if os.path.exists(dst):
        try:
            os.remove(dst)
        except OSError:
            pass
    return False, err or "转码失败"
