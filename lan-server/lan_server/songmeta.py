"""缓存歌曲的本地元数据：改名后的「当前文件名 → 原始曲库文件名」映射。

曲库 muse.db 以只读方式打开，改名不能写回 songs 表。改名时我们直接把磁盘上的
缓存文件重命名，并把「新文件名 → 原文件名」记在这里；后台拉卡片列表时，用
原始文件名去曲库查歌名/歌手/声道，再套上新的显示文件名。这样电视端点歌按新
文件名走、文件真实存在，曲库元数据也不会丢。持久化到 data/song_meta.json，
与 PlayQueue / Playlists 风格一致：加锁 + 写 .tmp 再 os.replace 原子落盘。
"""
from __future__ import annotations

import json
import os
import threading

MAX_NAME_CHARS = 200


class SongMeta:
    def __init__(self, path: str) -> None:
        self._path = path
        self._lock = threading.Lock()
        # renamed: 新文件名 -> 原文件名（曲库里的 filename）
        self._renamed: dict[str, str] = {}
        # channels: 文件名(当前) -> 声道模式（自动/左伴右原/右伴左原/全声道）
        self._channels: dict[str, str] = {}
        # converted: 已由 TS 转成 MP4 容器、但仍沿用 .ts 文件名的文件集合
        self._converted: set[str] = set()
        self._load()

    # ── 持久化 ────────────────────────────────────────────────────────────

    def _load(self) -> None:
        try:
            with open(self._path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError):
            return
        if not isinstance(data, dict):
            return
        renamed = data.get("renamed")
        channels = data.get("channels")
        converted = data.get("converted")
        if isinstance(renamed, dict):
            self._renamed = {str(k): str(v) for k, v in renamed.items()
                             if k and v and len(str(k)) <= MAX_NAME_CHARS}
        if isinstance(channels, dict):
            self._channels = {str(k): str(v) for k, v in channels.items()
                              if k and len(str(k)) <= MAX_NAME_CHARS}
        if isinstance(converted, list):
            self._converted = {str(x) for x in converted if x and len(str(x)) <= MAX_NAME_CHARS}

    def _save(self) -> None:
        try:
            directory = os.path.dirname(self._path)
            if directory:
                os.makedirs(directory, exist_ok=True)
            tmp = self._path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as handle:
                json.dump({"renamed": self._renamed, "channels": self._channels,
                           "converted": sorted(self._converted)},
                          handle, ensure_ascii=False, indent=1)
            os.replace(tmp, self._path)
        except OSError:
            pass

    # ── 改名映射 ──────────────────────────────────────────────────────────

    def origin_of(self, name: str) -> str:
        """给定当前文件名，返回曲库里的原始文件名；没改过就返回自己。"""
        with self._lock:
            return self._renamed.get(name, name)

    def origins(self, names: list[str]) -> dict[str, str]:
        """批量：当前文件名 -> 原始文件名。"""
        with self._lock:
            return {name: self._renamed.get(name, name) for name in names}

    def record_rename(self, new_name: str, origin_name: str) -> None:
        """记录一次改名：new_name 是磁盘上的新文件名，origin_name 是改名前的磁盘名。

        若 origin_name 本身也是改过名的显示名（链式改名），沿链回溯到最初的曲库原名，
        让新名始终指向曲库里的 filename，元数据查询才不会断链。
        """
        with self._lock:
            base = self._renamed.get(origin_name, origin_name)
            # 清理中间的旧显示名映射（origin_name 之后不再存在于磁盘上）
            for key in list(self._renamed):
                if self._renamed[key] == base or key == origin_name:
                    del self._renamed[key]
            self._renamed[new_name] = base
            self._save()

    def remove(self, name: str) -> None:
        """删除缓存文件时清理对应映射。"""
        with self._lock:
            changed = False
            if name in self._renamed:
                self._renamed.pop(name, None)
                changed = True
            if name in self._channels:
                self._channels.pop(name, None)
                changed = True
            if name in self._converted:
                self._converted.discard(name)
                changed = True
            if changed:
                self._save()

    # ── 转码标记 ──────────────────────────────────────────────────────────

    def mark_converted(self, name: str) -> None:
        with self._lock:
            self._converted.add(name)
            self._save()

    def is_converted(self, name: str) -> bool:
        with self._lock:
            return name in self._converted

    def converted_set(self) -> set[str]:
        with self._lock:
            return set(self._converted)

    # ── 声道模式 ──────────────────────────────────────────────────────────

    def set_channel(self, name: str, mode: str) -> None:
        with self._lock:
            self._channels[name] = mode
            self._save()

    def channels(self) -> dict[str, str]:
        with self._lock:
            return dict(self._channels)
