"""歌曲文件校验，移植自 App 的 SongFileValidator.kt。

用来拒绝"大小看着完整、其实只是试听片段"的 CDN 响应：读文件首尾各最多 24000 个 TS 包，
取 PTS 算出时长，不足 60 秒判为无效。
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import List, Optional

MIN_VALID_FILE_SIZE = 6 * 1024 * 1024
MIN_SONG_DURATION_MS = 60_000
TS_PACKET_SIZE = 188
PROBE_PACKET_COUNT = 24_000  # 首尾各约 4.3MiB
PTS_WRAP = 1 << 33


@dataclass(frozen=True)
class Inspection:
    valid: bool
    duration_ms: Optional[int] = None
    reason: str = ""


def requires_transport_stream(name: str) -> bool:
    return name.lower().endswith(".ts") or name.lower().endswith(".ls")


def _find_sync_offset(head: bytes) -> int:
    probe_size = min(len(head), TS_PACKET_SIZE * 8)
    if probe_size < TS_PACKET_SIZE * 3:
        return -1
    for offset in range(min(TS_PACKET_SIZE, probe_size)):
        matches = 0
        index = offset
        while index < probe_size and matches < 5:
            if head[index] != 0x47:
                break
            matches += 1
            index += TS_PACKET_SIZE
        if matches >= 3:
            return offset
    return -1


def _read_pts(handle, offset: int, count: int) -> List[int]:
    values: List[int] = []
    handle.seek(offset)
    for _ in range(count):
        packet = handle.read(TS_PACKET_SIZE)
        if len(packet) != TS_PACKET_SIZE:
            continue
        if packet[0] != 0x47 or (packet[1] & 0x40) == 0:
            continue
        adaptation_control = (packet[3] >> 4) & 0x03
        if adaptation_control not in (1, 3):
            continue
        payload = 4
        if adaptation_control == 3:
            payload += 1 + packet[4]
        if payload + 14 > TS_PACKET_SIZE:
            continue
        if packet[payload] != 0 or packet[payload + 1] != 0 or packet[payload + 2] != 1:
            continue
        if (packet[payload + 7] & 0x80) == 0:
            continue
        p = payload + 9
        pts = (
            (((packet[p] >> 1) & 0x07) << 30)
            | (packet[p + 1] << 22)
            | (((packet[p + 2] >> 1) & 0x7F) << 15)
            | (packet[p + 3] << 7)
            | ((packet[p + 4] >> 1) & 0x7F)
        )
        values.append(pts)
    return values


def inspect(path: str, require_transport_stream: Optional[bool] = None) -> Inspection:
    """与 SongFileValidator.inspectUncached 同一套规则。"""
    if require_transport_stream is None:
        require_transport_stream = requires_transport_stream(os.path.basename(path))
    size = os.path.getsize(path)
    if size < MIN_VALID_FILE_SIZE:
        return Inspection(False, reason="file too small: %d" % size)
    with open(path, "rb") as handle:
        sync_offset = _find_sync_offset(handle.read(TS_PACKET_SIZE * 8))
        if sync_offset < 0:
            return Inspection(False, reason="not an MPEG-TS file") if require_transport_stream else Inspection(True)
        packet_count = max(0, (size - sync_offset) // TS_PACKET_SIZE)
        if packet_count < 10:
            return Inspection(False, reason="incomplete MPEG-TS file")
        probe = min(packet_count, PROBE_PACKET_COUNT)
        first = _read_pts(handle, sync_offset, probe)
        last = _read_pts(handle, sync_offset + (packet_count - probe) * TS_PACKET_SIZE, probe)
    # 部分有效 TS 在采样范围内没有 PTS：这种情况沿用"只看大小"的旧规则。
    if not first or not last:
        return Inspection(True, reason="duration unavailable")
    start_pts, end_pts = min(first), max(last)
    ticks = end_pts - start_pts if end_pts >= start_pts else end_pts + PTS_WRAP - start_pts
    duration_ms = ticks * 1000 // 90_000
    if duration_ms < MIN_SONG_DURATION_MS:
        return Inspection(False, duration_ms, "preview too short: %sms" % duration_ms)
    return Inspection(True, duration_ms)
