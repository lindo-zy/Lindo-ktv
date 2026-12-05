"""点歌队列：手机 / 电脑 / 电视共享同一份队列，持久化到 queue.json。

只存文件名（曲库命名 `编号.ts` 或 `歌手+歌名.mp4`），标题/歌手仅作展示冗余；
点歌取文件仍由 `SongStore` / `/files` 负责。所有写操作加锁并原子落盘。
"""
from __future__ import annotations

import json
import os
import threading
import time
import uuid

MAX_ITEMS = 500


class PlayQueue:
    def __init__(self, path: str) -> None:
        self._path = path
        self._lock = threading.Lock()
        self._items: list[dict] = []
        self._load()

    # ── 持久化 ────────────────────────────────────────────────────────────

    def _load(self) -> None:
        try:
            with open(self._path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
            if isinstance(data, list):
                self._items = [item for item in data if isinstance(item, dict) and item.get("file")]
        except (OSError, ValueError):
            self._items = []

    def _save(self) -> None:
        try:
            directory = os.path.dirname(self._path)
            if directory:
                os.makedirs(directory, exist_ok=True)
            tmp = self._path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as handle:
                json.dump(self._items, handle, ensure_ascii=False, indent=1)
            os.replace(tmp, self._path)
        except OSError:
            pass

    # ── 操作 ──────────────────────────────────────────────────────────────

    def add(self, file: str, by: str = "", title: str = "", singer: str = "") -> dict:
        with self._lock:
            item = {
                "id": uuid.uuid4().hex[:12],
                "file": file,
                "title": title,
                "singer": singer,
                "by": by,
                "added_at": int(time.time()),
            }
            self._items.append(item)
            if len(self._items) > MAX_ITEMS:
                self._items = self._items[-MAX_ITEMS:]
            self._save()
            return dict(item)

    def list(self) -> list:
        with self._lock:
            return [dict(item) for item in self._items]

    def next(self) -> dict | None:
        """队列头（下一条待播）。没有返回 None。"""
        with self._lock:
            return dict(self._items[0]) if self._items else None

    def done(self, item_id: str) -> bool:
        """播完出队；返回是否真的移除了一条。"""
        with self._lock:
            before = len(self._items)
            self._items = [item for item in self._items if item.get("id") != item_id]
            changed = len(self._items) != before
            if changed:
                self._save()
            return changed

    def remove(self, item_id: str) -> bool:
        return self.done(item_id)

    def top(self, item_id: str) -> bool:
        """置顶：挪到队头。返回是否真的移动了（已在队头或不存在时为 False）。"""
        with self._lock:
            index = next(
                (i for i, item in enumerate(self._items) if item.get("id") == item_id), -1
            )
            if index <= 0:
                return False
            self._items.insert(0, self._items.pop(index))
            self._save()
            return True

    def clear(self) -> None:
        with self._lock:
            self._items = []
            self._save()

    def count(self) -> int:
        with self._lock:
            return len(self._items)
