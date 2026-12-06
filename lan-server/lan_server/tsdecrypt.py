"""加密 TS 解密，移植自 App 的 TsDecryptor.kt。

文件头 512 字节；偏移 500 处是 12 字节签名（THUNDERCRYP3 / HHCMUSECRYP1 / HHCMUSECRYP2）；
密钥按 ``header[53] & 0x0f`` 从对应密钥表选取；文件按固定大小的分段逐段处理，
只有部分分段需要解密（AES-128-ECB、无填充），其余分段原样拷贝。
"""
from __future__ import annotations

import ctypes
import logging
import os
import sys
from typing import Callable, Optional

from . import tsdecrypt_keys
from .tsdecrypt_keys import HHC1_KEYS, HHC2_KEYS, THUNDER_KEYS

LOG = logging.getLogger("lan_server.tsdecrypt")

HEADER_SIZE = 512
TS_PACKET_SIZE = 188
MAX_VALIDATION_PACKETS = 32 * 1024

SIGNATURES = (b"THUNDERCRYP3", b"HHCMUSECRYP1", b"HHCMUSECRYP2")
_KEY_TABLES = {
    b"THUNDERCRYP3": THUNDER_KEYS,
    b"HHCMUSECRYP1": HHC1_KEYS,
    b"HHCMUSECRYP2": HHC2_KEYS,
}


class _CryptographyAes:
    """cryptography 包的 ECB 解密器；同一个实例可以连续解密多段数据。"""

    def __init__(self, key: bytes) -> None:
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

        self._context = Cipher(algorithms.AES(key), modes.ECB()).decryptor()

    def decrypt(self, data: bytes) -> bytes:
        return self._context.update(data)


class _PyCryptodomeAes:
    def __init__(self, key: bytes) -> None:
        from Crypto.Cipher import AES

        self._aes = AES.new(key, AES.MODE_ECB)

    def decrypt(self, data: bytes) -> bytes:
        return self._aes.decrypt(data)


class _WindowsCngAes:
    """Windows 自带的 CNG（bcrypt.dll），无需安装任何第三方包。"""

    _BCRYPT_CHAIN_MODE_ECB = "ChainingModeECB"

    def __init__(self, key: bytes) -> None:
        if sys.platform != "win32":
            raise RuntimeError("CNG backend is Windows only")
        bcrypt = ctypes.WinDLL("bcrypt")
        self._lib = bcrypt
        self._handle = ctypes.c_void_p()
        self._key_handle = ctypes.c_void_p()
        algorithm = ctypes.c_wchar_p("AES")
        status = bcrypt.BCryptOpenAlgorithmProvider(ctypes.byref(self._handle), algorithm, None, 0) & 0xFFFFFFFF
        if status != 0:
            raise RuntimeError("BCryptOpenAlgorithmProvider failed, status=0x%08x" % status)
        # 属性值必须是「UTF-16LE + 结尾 NUL」且长度把 NUL 算进去。不能用 create_unicode_buffer：
        # 它给的缓冲区不带 NUL（Python 3.14 实测为 c_wchar_Array_16），传给 CNG 会得到
        # STATUS_INVALID_PARAMETER(0xc000000d)。
        mode = self._BCRYPT_CHAIN_MODE_ECB.encode("utf-16-le") + b"\x00\x00"
        status = bcrypt.BCryptSetProperty(self._handle, ctypes.c_wchar_p("ChainingMode"),
                                          ctypes.create_string_buffer(mode, len(mode)),
                                          ctypes.c_ulong(len(mode)), 0) & 0xFFFFFFFF
        if status != 0:
            self.close()
            raise RuntimeError("BCryptSetProperty failed, status=0x%08x" % status)
        key_buffer = (ctypes.c_ubyte * len(key)).from_buffer_copy(key)
        status = bcrypt.BCryptGenerateSymmetricKey(self._handle, ctypes.byref(self._key_handle), None, 0,
                                                   key_buffer, ctypes.c_ulong(len(key)), 0) & 0xFFFFFFFF
        if status != 0:
            self.close()
            raise RuntimeError("BCryptGenerateSymmetricKey failed, status=0x%08x" % status)

    def decrypt(self, data: bytes) -> bytes:
        if len(data) % 16 != 0:
            raise ValueError("AES-ECB data length must be a multiple of 16")
        buffer = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
        result = ctypes.c_ulong(0)
        status = self._lib.BCryptDecrypt(
            self._key_handle, buffer, ctypes.c_ulong(len(buffer)), None, None, 0,
            buffer, ctypes.c_ulong(len(buffer)), ctypes.byref(result), 0,
        )
        if status != 0 or result.value != len(data):
            raise RuntimeError("BCryptDecrypt failed, status=%s" % status)
        return bytes(buffer)

    def close(self) -> None:
        if self._key_handle:
            self._lib.BCryptDestroyKey(self._key_handle)
            self._key_handle = ctypes.c_void_p()
        if self._handle:
            self._lib.BCryptCloseAlgorithmProvider(self._handle, 0)
            self._handle = ctypes.c_void_p()


def _select_backend() -> Callable[[bytes], object]:
    for factory in (_CryptographyAes, _PyCryptodomeAes, _WindowsCngAes):
        try:
            probe = factory(bytes(16))
        except (ImportError, RuntimeError, OSError):
            continue
        if hasattr(probe, "close"):
            probe.close()
        return factory
    raise RuntimeError(
        "没有可用的 AES 实现：请安装 cryptography 或 pycryptodome（pip install cryptography）"
    )


_AES_FACTORY: Optional[Callable[[bytes], object]] = None


def _aes(key: bytes):
    global _AES_FACTORY
    if _AES_FACTORY is None:
        _AES_FACTORY = _select_backend()
    return _AES_FACTORY(key)


def is_encrypted(path: str) -> bool:
    """与 TsDecryptor.isEncrypted 一致：首字节不是 0x47，或偏移 500 处是已知签名。"""
    try:
        size = os.path.getsize(path)
        if size < HEADER_SIZE:
            return False
        with open(path, "rb") as handle:
            head = handle.read(HEADER_SIZE)
        return head[0] != 0x47 or head[500:512] in SIGNATURES
    except OSError:
        return False


def _should_decrypt(segment_index: int, first_encrypted: int, interval: int) -> bool:
    if interval == 0:
        return True
    return segment_index == first_encrypted or (
        segment_index > first_encrypted and segment_index % interval == 1
    )


def _resolve_key(header: bytes) -> bytes:
    table = _KEY_TABLES.get(bytes(header[500:512]))
    if table is None:
        raise ValueError("Unknown Thunder encryption signature")
    if not table or len(table) <= (header[53] & 0x0F):
        # 密钥表来自本地文件（不入库）；缺失时明确报错并指引，而不是 KeyError。
        raise RuntimeError(tsdecrypt_keys.keys_hint())
    return bytes.fromhex(table[header[53] & 0x0F])


def _is_valid_transport_stream(path: str) -> bool:
    """只检查前 MAX_VALIDATION_PACKETS 个完整包的同步字节，文件尾部不足一个包的残留不计入。"""
    size = os.path.getsize(path)
    packet_count = min(size // TS_PACKET_SIZE, MAX_VALIDATION_PACKETS)
    if packet_count == 0:
        return False
    with open(path, "rb") as handle:
        for _ in range(packet_count):
            packet = handle.read(TS_PACKET_SIZE)
            if len(packet) != TS_PACKET_SIZE or packet[0] != 0x47:
                return False
    return True


def decrypt_file(source: str, target: str) -> bool:
    """整文件解密；失败时返回 False 并删除输出文件。"""
    try:
        _decrypt_file_inner(source, target)
        return True
    except Exception as error:  # 与 Kotlin 版一致：任何失败都只是"解密失败"
        LOG.warning("TS decrypt failed %s: %s", source, error)
        try:
            os.remove(target)
        except OSError:
            pass
        return False


def _decrypt_file_inner(source: str, target: str) -> None:
    if not os.path.exists(source) or os.path.getsize(source) <= HEADER_SIZE:
        raise ValueError("encrypted file is missing or too small")
    os.makedirs(os.path.dirname(os.path.abspath(target)), exist_ok=True)
    with open(source, "rb") as src, open(target, "wb") as dst:
        header = src.read(HEADER_SIZE)
        decryptor = _aes(_resolve_key(header))
        try:
            segment_size = header[452] * 1024
            mode = header[453]
            interval = header[454]
            first_encrypted = header[457]
            if segment_size <= 0:
                raise ValueError("Invalid encrypted segment size")
            if mode != 0:
                raise ValueError("Unsupported Thunder encryption mode: %d" % mode)
            segment_index = 0
            while True:
                segment = src.read(segment_size)
                if not segment:
                    break
                if _should_decrypt(segment_index, first_encrypted, interval):
                    encrypted_length = len(segment) - len(segment) % 16
                    if encrypted_length > 0:
                        dst.write(decryptor.decrypt(segment[:encrypted_length]))
                        if encrypted_length < len(segment):
                            dst.write(segment[encrypted_length:])
                    else:
                        dst.write(segment)
                else:
                    dst.write(segment)
                segment_index += 1
        finally:
            if hasattr(decryptor, "close"):
                decryptor.close()
    if os.path.getsize(target) != os.path.getsize(source) - HEADER_SIZE:
        raise ValueError("Decrypted file length mismatch")
    if not _is_valid_transport_stream(target):
        raise ValueError("Decrypted TS validation failed")
