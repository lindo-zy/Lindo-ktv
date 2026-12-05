"""只读曲库查询：电视端 App 的所有曲库 SQL 都经 /api/catalog/query 走到这里。

安全边界：以只读方式打开 + PRAGMA query_only + 只放行 SELECT/WITH 开头的单条语句
+ 参数个数、返回行数、执行时长三重限制。电视端因此可以原样复用自己的 SQL。
"""
from __future__ import annotations

import logging
import math
import os
import re
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, List, Optional, Sequence, Tuple

LOG = logging.getLogger("lan_server.catalog")

MAX_ROWS = 5000
# 电视端 songsByFilenames 按每批 400 个文件名查一次（把 U 盘 / SMB 上的文件对回曲库条目）。
MAX_ARGS = 1000
MAX_SQL_LENGTH = 20000
QUERY_TIMEOUT_S = 30.0
INFO_TTL_S = 60.0

_FIRST_WORD = re.compile(r"^[A-Za-z]+")


class QueryError(ValueError):
    """请求本身不合法（SQL 不是查询、参数类型不对等），返回 400。"""


class Catalog:
    def __init__(self, db_path: str) -> None:
        self._db_path = os.path.abspath(str(db_path))
        self._local = threading.local()
        self._info_lock = threading.Lock()
        self._info: Optional[Tuple[float, dict]] = None

    @property
    def db_path(self) -> str:
        return self._db_path

    def available(self) -> bool:
        return os.path.isfile(self._db_path) and os.access(self._db_path, os.R_OK)

    # ── 连接 ──────────────────────────────────────────────────────────────

    def _stamp(self) -> Optional[tuple]:
        try:
            stat = os.stat(self._db_path)
        except OSError:
            return None
        return (stat.st_mtime_ns, stat.st_size)

    def _connect(self) -> sqlite3.Connection:
        if not os.path.isfile(self._db_path):
            raise QueryError("曲库数据库不存在：%s" % self._db_path)
        connection = sqlite3.connect(
            Path(self._db_path).as_uri() + "?mode=ro",
            uri=True,
            timeout=5.0,
            check_same_thread=False,
            isolation_level=None,
        )
        connection.execute("PRAGMA query_only = ON")
        # 1GB 的库、随机访问多：加大页缓存并允许 mmap，冷查询快很多。
        connection.execute("PRAGMA cache_size = -65536")
        connection.execute("PRAGMA mmap_size = %d" % (256 * 1024 * 1024))
        connection.text_factory = lambda raw: raw.decode("utf-8", "replace")
        return connection

    def _connection(self) -> sqlite3.Connection:
        """每个线程一个连接；数据库文件被替换（换了新曲库）后自动重连。"""
        stamp = self._stamp()
        connection = getattr(self._local, "connection", None)
        if connection is not None and stamp is not None and getattr(self._local, "stamp", None) == stamp:
            return connection
        if connection is not None:
            try:
                connection.close()
            except sqlite3.Error:
                pass
        connection = self._connect()
        self._local.connection = connection
        self._local.stamp = stamp
        return connection

    def close(self) -> None:
        """关闭当前线程缓存的连接。其它线程的连接随线程结束自动关闭；
        Windows 上要替换曲库文件，请先停止服务。"""
        connection = getattr(self._local, "connection", None)
        self._local.connection = None
        self._local.stamp = None
        if connection is not None:
            try:
                connection.close()
            except sqlite3.Error:
                pass

    # ── 校验 ──────────────────────────────────────────────────────────────

    @staticmethod
    def _validate(sql: Any, args: Any) -> Tuple[str, list]:
        if not isinstance(sql, str):
            raise QueryError("sql 必须是字符串")
        text = sql.strip()
        # 去掉开头的注释，再判断第一条语句的类型。
        while True:
            if text.startswith("--"):
                text = text.split("\n", 1)[1] if "\n" in text else ""
            elif text.startswith("/*"):
                end = text.find("*/")
                text = text[end + 2:] if end >= 0 else ""
            else:
                break
            text = text.strip()
        if text.endswith(";"):
            text = text[:-1].rstrip()
        match = _FIRST_WORD.match(text)
        if not match or match.group(0).upper() not in ("SELECT", "WITH"):
            raise QueryError("only SELECT is allowed")
        if ";" in text:
            raise QueryError("one statement per request")
        if len(text) > MAX_SQL_LENGTH:
            raise QueryError("sql is too long")
        if args is None:
            args = []
        if not isinstance(args, (list, tuple)):
            raise QueryError("args must be an array")
        if len(args) > MAX_ARGS:
            raise QueryError("too many args (max %d)" % MAX_ARGS)
        values: list = []
        for arg in args:
            if arg is None or isinstance(arg, str):
                if isinstance(arg, str) and len(arg) > 4096:
                    raise QueryError("arg is too long")
                values.append(arg)
            elif isinstance(arg, bool):
                values.append(int(arg))
            elif isinstance(arg, int):
                if not -(1 << 63) <= arg < (1 << 63):
                    raise QueryError("integer arg out of range")
                values.append(arg)
            elif isinstance(arg, float):
                if not math.isfinite(arg):
                    raise QueryError("float arg must be finite")
                values.append(arg)
            else:
                raise QueryError("unsupported arg type: %s" % type(arg).__name__)
        return text, values

    @staticmethod
    def _jsonable(cell: Any) -> Any:
        if cell is None or isinstance(cell, (str, int)):
            return cell
        if isinstance(cell, float):
            return cell if math.isfinite(cell) else None
        if isinstance(cell, bytes):
            return cell.decode("utf-8", "replace")
        return str(cell)

    # ── 查询 ──────────────────────────────────────────────────────────────

    def query(self, sql: Any, args: Any = None) -> Tuple[List[str], list]:
        text, values = self._validate(sql, args)
        connection = self._connection()
        timer = threading.Timer(QUERY_TIMEOUT_S, connection.interrupt)
        timer.daemon = True
        timer.start()
        try:
            cursor = connection.execute(text, values)
            columns = [item[0] for item in cursor.description] if cursor.description else []
            rows = cursor.fetchmany(MAX_ROWS)
        except sqlite3.OperationalError as error:
            raise QueryError(str(error)) from error
        except sqlite3.Error as error:
            raise QueryError("查询失败：%s" % error) from error
        finally:
            timer.cancel()
        return columns, [[self._jsonable(cell) for cell in row] for row in rows]

    def info(self) -> dict:
        """曲库概况（握手、状态页、发现应答共用），缓存 60 秒。"""
        now = time.monotonic()
        with self._info_lock:
            if self._info is not None and now - self._info[0] < INFO_TTL_S:
                return dict(self._info[1])
        result = {"available": self.available(), "path": self._db_path, "songs": None, "singers": None, "error": ""}
        if result["available"]:
            try:
                _, songs = self.query("SELECT COUNT(*) FROM songs WHERE deleted_at IS NULL")
                _, singers = self.query("SELECT COUNT(*) FROM singers WHERE deleted_at IS NULL AND name != ''")
                result["songs"] = songs[0][0] if songs else None
                result["singers"] = singers[0][0] if singers else None
            except QueryError as error:
                result["error"] = str(error)
        with self._info_lock:
            self._info = (now, dict(result))
        return result
