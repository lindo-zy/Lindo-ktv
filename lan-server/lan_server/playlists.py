"""自定义歌单：后台维护的固定歌单，持久化到 ``data/playlists.json``。

只存文件名与展示用的标题/歌手，与 ``PlayQueue`` 完全解耦——「整单推入点歌队列」
由调用方遍历 items 逐条 add，两个存储互不持有对方引用。
所有写操作加锁并原子落盘（写 ``.tmp`` 再 ``os.replace``）。
"""
from __future__ import annotations

import json
import os
import threading
import time
import uuid

MAX_LISTS = 100
MAX_ITEMS = 500
MAX_NAME_CHARS = 40


class Playlists:
    def __init__(self, path: str) -> None:
        self._path = path
        self._lock = threading.Lock()
        self._lists: list[dict] = []
        self._load()

    # ── 持久化 ────────────────────────────────────────────────────────────

    def _load(self) -> None:
        try:
            with open(self._path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError):
            self._lists = []
            return
        if not isinstance(data, list):
            self._lists = []
            return
        cleaned: list[dict] = []
        for entry in data:
            if not isinstance(entry, dict) or not entry.get("id"):
                continue
            items = entry.get("items")
            cleaned.append({
                "id": str(entry["id"]),
                "name": str(entry.get("name") or "未命名歌单")[:MAX_NAME_CHARS],
                "created_at": int(entry.get("created_at") or 0),
                "items": [item for item in items if isinstance(item, dict) and item.get("file")]
                if isinstance(items, list) else [],
            })
        self._lists = cleaned

    def _save(self) -> None:
        try:
            directory = os.path.dirname(self._path)
            if directory:
                os.makedirs(directory, exist_ok=True)
            tmp = self._path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as handle:
                json.dump(self._lists, handle, ensure_ascii=False, indent=1)
            os.replace(tmp, self._path)
        except OSError:
            pass

    # ── 查询 ──────────────────────────────────────────────────────────────

    def summary(self) -> list[dict]:
        """歌单概要（不含歌曲明细），供后台列表使用。"""
        with self._lock:
            return [
                {"id": item["id"], "name": item["name"], "count": len(item["items"]),
                 "created_at": item["created_at"]}
                for item in self._lists
            ]

    def get(self, list_id: str) -> dict | None:
        with self._lock:
            for item in self._lists:
                if item["id"] == list_id:
                    return {
                        "id": item["id"],
                        "name": item["name"],
                        "created_at": item["created_at"],
                        "items": [dict(entry) for entry in item["items"]],
                    }
            return None

    def items(self, list_id: str) -> list[dict]:
        detail = self.get(list_id)
        return detail["items"] if detail else []

    # ── 歌单操作 ──────────────────────────────────────────────────────────

    def create(self, name: str) -> dict | None:
        title = (name or "").strip()[:MAX_NAME_CHARS]
        if not title:
            return None
        with self._lock:
            if len(self._lists) >= MAX_LISTS:
                return None
            entry = {
                "id": uuid.uuid4().hex[:10],
                "name": title,
                "created_at": int(time.time()),
                "items": [],
            }
            self._lists.append(entry)
            self._save()
            return {"id": entry["id"], "name": entry["name"], "count": 0,
                    "created_at": entry["created_at"]}

    def rename(self, list_id: str, name: str) -> dict | None:
        title = (name or "").strip()[:MAX_NAME_CHARS]
        if not title:
            return None
        with self._lock:
            for item in self._lists:
                if item["id"] == list_id:
                    item["name"] = title
                    self._save()
                    return {"id": item["id"], "name": item["name"],
                            "count": len(item["items"]), "created_at": item["created_at"]}
            return None

    def delete(self, list_id: str) -> bool:
        with self._lock:
            before = len(self._lists)
            self._lists = [item for item in self._lists if item["id"] != list_id]
            changed = len(self._lists) != before
            if changed:
                self._save()
            return changed

    # ── 歌单内歌曲 ────────────────────────────────────────────────────────

    def add_item(self, list_id: str, file: str, title: str = "", singer: str = "") -> dict | None:
        """加入一首歌；同文件名已在歌单里则不重复加入（返回 None）。"""
        with self._lock:
            for item in self._lists:
                if item["id"] != list_id:
                    continue
                if any(entry.get("file") == file for entry in item["items"]):
                    return None
                if len(item["items"]) >= MAX_ITEMS:
                    return None
                entry = {
                    "file": file,
                    "title": (title or "").strip(),
                    "singer": (singer or "").strip(),
                    "added_at": int(time.time()),
                }
                item["items"].append(entry)
                self._save()
                return dict(entry)
            return None

    def remove_item(self, list_id: str, file: str) -> bool:
        with self._lock:
            for item in self._lists:
                if item["id"] != list_id:
                    continue
                before = len(item["items"])
                item["items"] = [entry for entry in item["items"] if entry.get("file") != file]
                changed = len(item["items"]) != before
                if changed:
                    self._save()
                return changed
            return False
