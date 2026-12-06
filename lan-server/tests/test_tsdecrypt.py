import os
import shutil
import sys
import tempfile
import unittest

from lan_server import tsdecrypt
from lan_server import tsdecrypt_keys
from helpers import SIGNATURES, encrypt_ts, synthetic_ts

# 密钥表来自本地文件（不入库）；新克隆环境缺 lan-server/local_keys.json 时，
# 依赖真实密钥的用例跳过（encrypt/decrypt roundtrip 用同一把密钥，需表非空）。
REQUIRES_KEYS = unittest.skipUnless(tsdecrypt_keys.keys_available(),
                                    "解密密钥表不可用（缺 lan-server/local_keys.json）")


def small_ts(packets: int = 2000, trailing: int = 0) -> bytes:
    return synthetic_ts(180_000, packets=packets) + b"\x00" * trailing


@REQUIRES_KEYS
class TsDecryptTest(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = tempfile.mkdtemp(prefix="ktv-dec-")

    def tearDown(self) -> None:
        shutil.rmtree(self.dir, ignore_errors=True)

    def _roundtrip(self, plain: bytes, key_hex: str, signature_name: str, segment_kb: int, interval: int,
                   first_encrypted: int, key_index: int) -> None:
        encrypted = os.path.join(self.dir, "encrypted.ts")
        output = os.path.join(self.dir, "decrypted.ts")
        with open(encrypted, "wb") as handle:
            handle.write(encrypt_ts(plain, key_hex, SIGNATURES[signature_name], segment_kb, interval,
                                    first_encrypted, key_index))
        self.assertTrue(tsdecrypt.is_encrypted(encrypted))
        self.assertTrue(tsdecrypt.decrypt_file(encrypted, output), "decrypt_file should succeed")
        with open(output, "rb") as handle:
            self.assertEqual(handle.read(), plain)
        self.assertFalse(tsdecrypt.is_encrypted(output), "decrypted output is a plain TS")

    def test_all_three_tables_and_key_slot_selection(self) -> None:
        from lan_server import tsdecrypt_keys

        for table, name in ((tsdecrypt_keys.THUNDER_KEYS, "THUNDERCRYP3"),
                            (tsdecrypt_keys.HHC1_KEYS, "HHCMUSECRYP1"),
                            (tsdecrypt_keys.HHC2_KEYS, "HHCMUSECRYP2")):
            self.assertEqual(len(table), 16)
            for index in (0, 7, 15):
                self._roundtrip(small_ts(), table[index], name, 16, 0, 0, index)

    def test_only_marked_segments_are_encrypted(self) -> None:
        from lan_server.tsdecrypt_keys import HHC1_KEYS, HHC2_KEYS

        # 间隔解密：首段之后每隔 N 段解密一段，其余分段必须是明文原样。
        self._roundtrip(small_ts(3000, trailing=7), HHC1_KEYS[3], "HHCMUSECRYP1", 4, 3, 1, 3)
        self._roundtrip(small_ts(3000, trailing=7), HHC2_KEYS[9], "HHCMUSECRYP2", 8, 5, 2, 9)

    def test_last_partial_segment_tail_is_copied_plain(self) -> None:
        from lan_server.tsdecrypt_keys import THUNDER_KEYS

        # 末尾 7 个字节不足一个 AES 块，必须原样拷贝而不是丢弃。
        self._roundtrip(small_ts(1000, trailing=7), THUNDER_KEYS[1], "THUNDERCRYP3", 16, 0, 0, 1)

    def test_unknown_signature_fails_and_removes_output(self) -> None:
        from lan_server.tsdecrypt_keys import THUNDER_KEYS

        data = bytearray(encrypt_ts(small_ts(500), THUNDER_KEYS[0], b"THUNDERCRYP3", 4, 0, 0, 0))
        data[500:512] = b"UNKNOWNCRYP01"
        encrypted = os.path.join(self.dir, "bad-sig.ts")
        output = os.path.join(self.dir, "out.ts")
        with open(encrypted, "wb") as handle:
            handle.write(data)
        self.assertFalse(tsdecrypt.decrypt_file(encrypted, output))
        self.assertFalse(os.path.exists(output))

    def test_unsupported_mode_fails(self) -> None:
        from lan_server.tsdecrypt_keys import THUNDER_KEYS

        data = bytearray(encrypt_ts(small_ts(500), THUNDER_KEYS[0], b"THUNDERCRYP3", 4, 0, 0, 0))
        data[453] = 1
        encrypted = os.path.join(self.dir, "mode.ts")
        output = os.path.join(self.dir, "out.ts")
        with open(encrypted, "wb") as handle:
            handle.write(data)
        self.assertFalse(tsdecrypt.decrypt_file(encrypted, output))

    def test_plain_ts_is_not_treated_as_encrypted(self) -> None:
        plain = os.path.join(self.dir, "plain.ts")
        with open(plain, "wb") as handle:
            handle.write(small_ts())
        self.assertFalse(tsdecrypt.is_encrypted(plain))

    def test_too_small_file(self) -> None:
        # 不足 512 字节：不算加密。恰好 512 字节且首字节不是 0x47 时，Kotlin 版判为"加密"，
        # 随后解密因没有有效签名而失败——这里与它保持一致。
        tiny = os.path.join(self.dir, "tiny.ts")
        output = os.path.join(self.dir, "out.ts")
        with open(tiny, "wb") as handle:
            handle.write(b"\x00" * 511)
        self.assertFalse(tsdecrypt.is_encrypted(tiny))
        self.assertFalse(tsdecrypt.decrypt_file(tiny, output))
        with open(tiny, "wb") as handle:
            handle.write(b"\x00" * 512)
        self.assertTrue(tsdecrypt.is_encrypted(tiny))
        self.assertFalse(tsdecrypt.decrypt_file(tiny, output))
        self.assertFalse(os.path.exists(output))

    def test_key_tables_match_kotlin_source(self) -> None:
        """密钥表由 TsDecryptor.kt 生成；源文件存在时逐个比对，防止两端不同步。"""
        import re
        from pathlib import Path

        from lan_server import tsdecrypt_keys

        source = Path(__file__).resolve().parents[2] / "app/src/main/java/com/local/ktv/TsDecryptor.kt"
        if not source.is_file():
            self.skipTest("TsDecryptor.kt not available")
        kotlin = re.findall(r'"([0-9a-f]{64})"', source.read_text(encoding="utf-8"))
        python = list(tsdecrypt_keys.THUNDER_KEYS) + list(tsdecrypt_keys.HHC1_KEYS) + list(tsdecrypt_keys.HHC2_KEYS)
        self.assertEqual(kotlin, python)

    @unittest.skipUnless(sys.platform == "win32", "CNG backend is Windows only")
    def test_windows_cng_backend_matches_cryptography(self) -> None:
        try:
            from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
        except ImportError:
            self.skipTest("cryptography not installed")
        key = bytes(range(16))
        data = bytes((index * 7 + 3) & 0xFF for index in range(16 * 5000))
        reference = Cipher(algorithms.AES(key), modes.ECB()).decryptor().update(data)
        cng = tsdecrypt._WindowsCngAes(key)
        try:
            # 分两次喂入，验证同一个实例可以连续解密多段。
            first = cng.decrypt(data[:16 * 1000])
            second = cng.decrypt(data[16 * 1000:])
        finally:
            cng.close()
        self.assertEqual(first + second, reference)

    @unittest.skipUnless(sys.platform == "win32", "CNG backend is Windows only")
    def test_decrypt_file_works_with_the_cng_backend(self) -> None:
        """没装 cryptography 的 Windows 机器走 CNG：整条 decrypt_file 也必须能跑通。"""
        from lan_server.tsdecrypt_keys import HHC2_KEYS

        original = tsdecrypt._AES_FACTORY
        tsdecrypt._AES_FACTORY = tsdecrypt._WindowsCngAes
        try:
            self._roundtrip(small_ts(3000), HHC2_KEYS[5], "HHCMUSECRYP2", 16, 2, 1, 5)
        finally:
            tsdecrypt._AES_FACTORY = original

    def test_a_backend_is_available(self) -> None:
        self.assertIsNotNone(tsdecrypt._select_backend())


if __name__ == "__main__":
    unittest.main()
