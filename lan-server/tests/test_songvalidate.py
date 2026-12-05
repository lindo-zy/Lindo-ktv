import os
import shutil
import tempfile
import unittest

from lan_server import songvalidate
from helpers import packet_with_pts, synthetic_ts


class SongValidateTest(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = tempfile.mkdtemp(prefix="ktv-val-")

    def tearDown(self) -> None:
        shutil.rmtree(self.dir, ignore_errors=True)

    def _write(self, name: str, content: bytes) -> str:
        path = os.path.join(self.dir, name)
        with open(path, "wb") as handle:
            handle.write(content)
        return path

    def test_rejects_large_but_short_preview(self) -> None:
        result = songvalidate.inspect(self._write("preview.ts", synthetic_ts(25_000)), True)
        self.assertFalse(result.valid)
        self.assertEqual(result.duration_ms, 25_000)
        self.assertIn("preview too short", result.reason)

    def test_accepts_full_length_stream(self) -> None:
        result = songvalidate.inspect(self._write("full.ts", synthetic_ts(180_000)), True)
        self.assertTrue(result.valid, result.reason)
        self.assertEqual(result.duration_ms, 180_000)

    def test_duration_boundary_is_sixty_seconds(self) -> None:
        self.assertFalse(songvalidate.inspect(self._write("a.ts", synthetic_ts(59_999)), True).valid)
        self.assertTrue(songvalidate.inspect(self._write("b.ts", synthetic_ts(60_000)), True).valid)

    def test_too_small_file(self) -> None:
        result = songvalidate.inspect(self._write("small.ts", synthetic_ts(180_000, packets=100)), True)
        self.assertFalse(result.valid)
        self.assertIn("file too small", result.reason)

    def test_non_ts_content(self) -> None:
        path = self._write("junk.ts", b"\x00" * (6 * 1024 * 1024 + 188))
        result = songvalidate.inspect(path, True)
        self.assertFalse(result.valid)
        self.assertEqual(result.reason, "not an MPEG-TS file")
        # 非 TS 扩展名（mp4/mp3）不要求 TS 同步字节。
        self.assertTrue(songvalidate.inspect(path, False).valid)

    def test_stream_without_pts_falls_back_to_size_check(self) -> None:
        packet = bytearray(packet_with_pts(0))
        packet[11] = 0x00  # PES 头里的 PTS_DTS 标志位（包内第 12 个字节）
        result = songvalidate.inspect(self._write("nopts.ts", bytes(packet) * 34_000), True)
        self.assertTrue(result.valid)
        self.assertEqual(result.reason, "duration unavailable")

    def test_requires_transport_stream_by_extension(self) -> None:
        self.assertTrue(songvalidate.requires_transport_stream("4100007.ts"))
        self.assertTrue(songvalidate.requires_transport_stream("4100007.LS"))
        self.assertFalse(songvalidate.requires_transport_stream("song.mp3"))


if __name__ == "__main__":
    unittest.main()
