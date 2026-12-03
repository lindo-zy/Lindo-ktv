#!/usr/bin/env python3
"""下载麦动 KTV 的歌曲源文件，或提取其中一条音轨。运行 --help 查看用法。"""

import argparse
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.parse import unquote, urlencode, urlsplit
from urllib.request import urlopen


SOURCE_VARIABLES = (
    "KTV_SOURCE", "KTV_APP_ID", "KTV_APP_KEY", "KTV_SDK_KEY", "KTV_MAC", "KTV_SN",
)
TS_SIGNATURES = (b"THUNDERCRYP3", b"HHCMUSECRYP1", b"HHCMUSECRYP2")
RESPONSE_LIMIT = 64 * 1024
BLOCK_SIZE = 256 * 1024


def http_url(url):
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username is not None:
        raise ValueError("地址须为 HTTP(S) URL，且 URL 中不得嵌入账号")
    return parts


def request_json(source, path, fields, key, timeout):
    query = urlencode(fields, safe="=")
    signature = hashlib.md5((query + key).encode("utf-8")).hexdigest()
    try:
        with urlopen(f"{source}{path}?{query}&sign={signature}", timeout=timeout) as response:
            body = response.read(RESPONSE_LIMIT + 1)
    except HTTPError as error:
        error.close()
        raise ValueError(f"音源接口 {path} 返回 HTTP {error.code}") from None
    if len(body) > RESPONSE_LIMIT:
        raise ValueError(f"音源接口 {path} 的响应超过大小限制")
    try:
        payload = json.loads(body)
    except (ValueError, UnicodeError):
        raise ValueError(f"音源接口 {path} 的响应不是有效 JSON") from None
    if not isinstance(payload, dict) or str(payload.get("code")) != "200":
        raise ValueError(f"音源接口 {path} 拒绝了请求，请核对授权配置")
    return payload


def resolve_song(music_no, resolution, timeout):
    values = [os.environ.get(name, "").strip() for name in SOURCE_VARIABLES]
    missing = [name for name, value in zip(SOURCE_VARIABLES, values) if not value]
    if missing:
        raise ValueError("按歌曲编号下载需要设置 " + "、".join(missing))

    source, app_id, app_key, sdk_key, mac, sn = values
    parts = http_url(source)
    if parts.path not in ("", "/") or parts.query or parts.fragment:
        raise ValueError("KTV_SOURCE 只需填写协议、主机名和端口")
    source = source.rstrip("/")
    device = f"{mac}_{sn}"

    token_payload = request_json(
        source, "/i.php",
        [("appid", app_id), ("mac", device), ("sn", sn), ("time", int(time.time())),
         ("ver", "2.0"), ("vn", "4.1.3.03281430")],
        app_key, timeout,
    )
    token = token_payload.get("token")
    if not isinstance(token, str) or not token:
        raise ValueError("音源接口未返回会话令牌")

    song_payload = request_json(
        source, "/music/do.php",
        [("appid", app_id), ("device", device), ("ish265", "0"), ("ls", "1"),
         ("musicno", music_no), ("resolution", resolution), ("sn", sn),
         ("time", int(time.time())), ("token", token)],
        sdk_key, timeout,
    )
    url = song_payload.get("data")
    if not isinstance(url, str) or not url:
        raise ValueError("音源接口未返回歌曲下载地址")
    return url


def check_media_url(url, music_no):
    parts = http_url(url)
    host = parts.hostname.lower().rstrip(".")
    path = unquote(parts.path).lower()
    if (host == "ac16.vip" or host.endswith(".ac16.vip")
            or "/ad_files/" in path or "my_ad_video" in path):
        raise ValueError("音源返回了广告地址")
    if music_no and path.endswith(".ts") and path.rsplit("/", 1)[-1] != f"{music_no}.ts":
        raise ValueError("音源地址的文件名与歌曲编号不符")


def download_media(url, target, music_no, timeout):
    check_media_url(url, music_no)
    try:
        with urlopen(url, timeout=timeout) as response, target.open("wb") as output:
            check_media_url(response.geturl(), music_no)
            if response.status != 200:
                raise ValueError(f"下载需要完整文件，服务器返回 HTTP {response.status}")
            expected_size = response.headers.get("Content-Length")
            size = 0
            block = response.read(BLOCK_SIZE)
            encrypted = len(block) > 512 and block[500:512] in TS_SIGNATURES
            if not encrypted and (
                len(block) < 188 * 3 or any(block[offset] != 0x47 for offset in (0, 188, 376))
            ):
                raise ValueError("下载响应不是可识别的 KTV TS 文件")
            while block:
                output.write(block)
                size += len(block)
                block = response.read(BLOCK_SIZE)
            if expected_size is not None and size != int(expected_size):
                raise ValueError(f"下载不完整，收到 {size} 字节，应为 {expected_size} 字节")
            if not encrypted and size % 188:
                raise ValueError("TS 文件的最后一个数据包不完整")
    except HTTPError as error:
        error.close()
        raise ValueError(f"下载地址返回 HTTP {error.code}") from None
    return encrypted


def extract_audio(ffmpeg, source, target, track):
    command = [
        ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error",
        "-protocol_whitelist", "file", "-f", "mpegts", "-i", str(source),
        "-map", f"0:a:{track}", "-c:a", "libmp3lame", "-q:a", "2", str(target),
    ]
    result = subprocess.run(command, capture_output=True, text=True, errors="replace")
    if result.returncode:
        detail = result.stderr.strip().splitlines()
        raise ValueError("FFmpeg 提取音轨失败" + (f"（{detail[-1]}）" if detail else ""))


def main():
    parser = argparse.ArgumentParser(
        description="按歌曲编号或 TS 直链下载麦动 KTV 音源。",
        epilog="按编号取址所需的环境变量为 " + "、".join(SOURCE_VARIABLES) + "。",
    )
    parser.add_argument("song", help="数字歌曲编号或 HTTP(S) TS 直链")
    parser.add_argument("-o", "--output", type=Path, help="输出文件路径")
    parser.add_argument("--mp3", action="store_true", help="用系统 FFmpeg 提取 MP3")
    parser.add_argument("--audio-track", type=int, default=0, help="MP3 音轨序号，从 0 开始")
    parser.add_argument("--resolution", default="720", help="按编号取址的分辨率，默认 720")
    parser.add_argument("--timeout", type=int, default=30, help="网络操作超时秒数，默认 30")
    parser.add_argument("--force", action="store_true", help="覆盖同名输出文件")
    args = parser.parse_args()
    if args.audio_track < 0 or args.timeout <= 0 or not re.fullmatch(r"[0-9]+", args.resolution):
        parser.error("音轨序号须非负，超时须为正整数，分辨率须为数字")
    if args.audio_track and not args.mp3:
        parser.error("--audio-track 需与 --mp3 一起使用")
    ffmpeg = shutil.which("ffmpeg") if args.mp3 else None
    if args.mp3 and not ffmpeg:
        parser.error("--mp3 需要 PATH 中的 FFmpeg")

    music_no = args.song if re.fullmatch(r"[0-9]+", args.song) else None
    suffix = ".mp3" if args.mp3 else ".ts"
    try:
        name = music_no
        if name is None:
            filename = unquote(http_url(args.song).path.rsplit("/", 1)[-1])
            name = filename[:-3] if re.fullmatch(r"[0-9]+\.ts", filename) else "song"
        output = args.output or Path(name + suffix)
        if output.suffix.lower() != suffix:
            raise ValueError(f"输出文件扩展名须为 {suffix}")
        if not args.force and output.exists():
            raise FileExistsError(f"{output} 已存在，覆盖请加 --force")
        url = resolve_song(music_no, args.resolution, args.timeout) if music_no else args.song
        output.parent.mkdir(parents=True, exist_ok=True)

        with tempfile.TemporaryDirectory(prefix=".ktv-", dir=output.parent) as directory:
            media = Path(directory) / "download.ts"
            encrypted = download_media(url, media, music_no, args.timeout)
            if args.mp3:
                if encrypted:
                    raise ValueError("该音源返回加密 TS，请先取得可播放的 TS 直链再提取音轨")
                audio = Path(directory) / "audio.mp3"
                extract_audio(ffmpeg, media, audio, args.audio_track)
                media = audio
            if args.force:
                os.replace(media, output)
            else:
                os.link(media, output)

        print(output.absolute())
        return 0
    except URLError as error:
        reason = error.reason
        print(f"下载失败，网络连接异常（{type(reason).__name__}）", file=sys.stderr)
    except http.client.HTTPException:
        print("下载失败，HTTP 响应中断或格式异常", file=sys.stderr)
    except (OSError, ValueError) as error:
        print(f"下载失败，{error}", file=sys.stderr)
    except KeyboardInterrupt:
        print("已取消下载", file=sys.stderr)
        return 130
    return 1


if __name__ == "__main__":
    sys.exit(main())
