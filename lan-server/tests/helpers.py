"""测试辅助：合成 TS、加密 TS、模拟歌曲源与模拟 CDN。

合成 TS 的构造与 App 的 SongFileValidatorTest.java 一致：除最后一个包带目标时长的 PTS 外，
其余包 PTS 都是 0。
"""
from __future__ import annotations

import hashlib
import http.server
import json
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable, Dict, List, Optional, Tuple

TS_PACKET = 188


def packet_with_pts(pts: int) -> bytes:
    packet = bytearray([0xFF] * TS_PACKET)
    packet[0] = 0x47
    packet[1] = 0x40
    packet[2] = 0x00
    packet[3] = 0x10
    packet[4] = 0x00
    packet[5] = 0x00
    packet[6] = 0x01
    packet[7] = 0xE0
    packet[8] = 0x00
    packet[9] = 0x00
    packet[10] = 0x80
    packet[11] = 0x80
    packet[12] = 0x05
    packet[13] = 0x21 | (((pts >> 30) & 0x07) << 1)
    packet[14] = (pts >> 22) & 0xFF
    packet[15] = (((pts >> 15) & 0x7F) << 1) | 1
    packet[16] = (pts >> 7) & 0xFF
    packet[17] = ((pts & 0x7F) << 1) | 1
    return bytes(packet)


def synthetic_ts(duration_ms: int, packets: Optional[int] = None) -> bytes:
    """默认略大于 6MB，满足最小文件大小限制。"""
    if packets is None:
        packets = 6 * 1024 * 1024 // TS_PACKET + 100
    last = packet_with_pts(duration_ms * 90)
    first = packet_with_pts(0)
    return first * (packets - 1) + last


# ── 加密 TS ──────────────────────────────────────────────────────────────

SIGNATURES = {
    "THUNDERCRYP3": b"THUNDERCRYP3",
    "HHCMUSECRYP1": b"HHCMUSECRYP1",
    "HHCMUSECRYP2": b"HHCMUSECRYP2",
}


def should_decrypt(segment_index: int, first_encrypted: int, interval: int) -> bool:
    if interval == 0:
        return True
    return segment_index == first_encrypted or (
        segment_index > first_encrypted and segment_index % interval == 1
    )


def encrypt_ts(plain: bytes, key_hex: str, signature: bytes, segment_kb: int, interval: int, first_encrypted: int,
               key_index: int) -> bytes:
    """按 TsDecryptor 的格式加密：512 字节头 + 分段，仅部分分段的 16 字节整块被 AES-ECB 加密。"""
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    encryptor = Cipher(algorithms.AES(bytes.fromhex(key_hex)), modes.ECB()).encryptor()
    header = bytearray(512)
    header[53] = 0xB0 | key_index  # 解密端只取低 4 位
    header[452] = segment_kb
    header[453] = 0
    header[454] = interval
    header[457] = first_encrypted
    header[500:512] = signature
    out = bytearray(header)
    segment_size = segment_kb * 1024
    for index, start in enumerate(range(0, len(plain), segment_size)):
        segment = plain[start:start + segment_size]
        if should_decrypt(index, first_encrypted, interval):
            aligned = len(segment) - len(segment) % 16
            out += encryptor.update(segment[:aligned]) + segment[aligned:]
        else:
            out += segment
    return bytes(out)


# ── HTTP 测试桩 ──────────────────────────────────────────────────────────

class _SilentHandler(BaseHTTPRequestHandler):
    def log_message(self, *args) -> None:
        pass


class _SilentServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def serve(handler, **attrs) -> Tuple[_SilentServer, int]:
    server = _SilentServer(("127.0.0.1", 0), handler)
    for name, value in attrs.items():
        setattr(server, name, value)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    return server, server.server_address[1]


def stop(server: ThreadingHTTPServer) -> None:
    server.shutdown()
    server.server_close()


Script = Callable[[str, List[Tuple[str, str]], bool], Tuple[str, int]]


class FakeSource(_SilentHandler):
    """模拟歌曲源：记录请求、校验签名；行为由 server.script 决定。"""

    APP_ID = "appid-test"
    APP_KEY = "app-key-test"
    SDK_KEY = "sdk-key-test"
    MAC = "aabbccddeeff"
    SN = "sn000001"
    VER = "2.0"
    VN = "4.1.3.test"

    def do_GET(self) -> None:
        parts = urllib.parse.urlsplit(self.path)
        pairs = [item.split("=", 1) for item in parts.query.split("&") if item]
        sign = next((value for key, value in pairs if key == "sign"), "")
        params = [(key, value) for key, value in pairs if key != "sign"]
        raw = "&".join("%s=%s" % (key, value) for key, value in params)
        key = self.APP_KEY if parts.path == "/i.php" else self.SDK_KEY
        valid = sign == hashlib.md5((raw + key).encode("utf-8")).hexdigest()
        self.server.requests.append({  # type: ignore[attr-defined]
            "path": parts.path,
            "params": params,
            "sign_valid": valid,
            "headers": {name.lower(): value for name, value in self.headers.items()},
        })
        reply, status = self.server.script(parts.path, params, valid)  # type: ignore[attr-defined]
        body = reply.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def default_source_script(path: str, params: List[Tuple[str, str]], valid: bool) -> Tuple[str, int]:
    if not valid:
        return '{"code":401,"msg":"bad sign"}', 401
    if path == "/i.php":
        return '{"code":200,"token":"tok=en=abc"}', 200
    if path == "/music/do.php":
        values = dict(params)
        return json.dumps({"code": 200, "data": "http://cdn.test/songs/%s.ts" % values["musicno"]}), 200
    return "{}", 404


class FakeCdn(_SilentHandler):
    """模拟 CDN：server.files 是 {路径: bytes}。"""

    def do_GET(self) -> None:
        # server.gate（可选）：设置后所有响应都等它放行，用来制造「正在下载」的状态。
        gate = getattr(self.server, "gate", None)
        if gate is not None:
            gate.wait(10)
        path = urllib.parse.urlsplit(self.path).path
        content = self.server.files.get(path)  # type: ignore[attr-defined]
        if content is None:
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", "video/mp2t")
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)
