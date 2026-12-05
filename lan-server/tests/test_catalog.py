import os
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path

from lan_server.catalog import MAX_ARGS, Catalog, QueryError

# 与 App 的 MuseDatabase.kt 保持一致的 SQL 片段：真实数据库测试要跑的就是电视端实际发出的语句。
SONG_SELECT = (
    "SELECT s.id, s.name, s.name_cap, s.name_full, s.lang, s.filename, "
    "s.path, s.accomp, s.hot_score, s.local_hot_score, s.lyrics, "
    "s.original, s.accomp as accomp_path, '' as p_origin, '' as p_accomp, "
    "(SELECT group_concat(sg.name,'、') FROM song_singer_relations ssr "
    "INNER JOIN singers sg ON sg.id=ssr.singer_id WHERE ssr.song_id=s.id) AS singer_names, "
    "s.o_mode_channels_str FROM songs s "
)
RECOMMEND_ORDER = "ORDER BY s.rec_score DESC, s.local_hot_score DESC, s.hot_score DESC"
REAL_DB = Path(__file__).resolve().parents[2] / "muse.db"


def make_db(path: str) -> None:
    connection = sqlite3.connect(path)
    connection.executescript(
        """
        CREATE TABLE songs (id TEXT PRIMARY KEY, name TEXT, deleted_at TEXT, hot_score INTEGER, rec_score REAL);
        CREATE TABLE singers (id TEXT PRIMARY KEY, name TEXT, deleted_at TEXT);
        INSERT INTO singers VALUES ('s1', '周杰伦', NULL), ('s2', '已删除歌手', '2020-01-01');
        INSERT INTO songs VALUES
            ('a', '晴天', NULL, 100, 1.5),
            ('b', '七里香', NULL, 90, 2.25),
            ('c', '删除的歌', '2020-01-01', 999, 9.0);
        """
    )
    connection.commit()
    connection.close()


class CatalogTest(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = tempfile.mkdtemp(prefix="ktv-cat-")
        self.path = os.path.join(self.dir, "muse.db")
        make_db(self.path)
        self.catalog = Catalog(self.path)

    def tearDown(self) -> None:
        self.catalog.close()
        try:
            os.remove(self.path)
        except OSError:
            pass

    def test_query_returns_columns_and_typed_cells(self) -> None:
        columns, rows = self.catalog.query(
            "SELECT id, name, hot_score, rec_score FROM songs WHERE deleted_at IS NULL ORDER BY id", [])
        self.assertEqual(columns, ["id", "name", "hot_score", "rec_score"])
        self.assertEqual(rows, [["a", "晴天", 100, 1.5], ["b", "七里香", 90, 2.25]])
        self.assertIsInstance(rows[0][2], int)
        self.assertIsInstance(rows[0][3], float)

    def test_bound_parameters(self) -> None:
        _, rows = self.catalog.query("SELECT name FROM songs WHERE name LIKE ? AND hot_score >= ?", ["%天%", 10])
        self.assertEqual(rows, [["晴天"]])
        _, rows = self.catalog.query("SELECT COUNT(*) FROM songs WHERE id = ?", [None])
        self.assertEqual(rows, [[0]])

    def test_write_statements_are_rejected(self) -> None:
        for sql in (
            "UPDATE songs SET name = 'x'",
            "DELETE FROM songs",
            "INSERT INTO songs VALUES ('z', 'z', NULL, 1, 1)",
            "DROP TABLE songs",
            "PRAGMA table_info(songs)",
            "ATTACH DATABASE 'x' AS y",
            "VACUUM",
            "SELECT 1; DROP TABLE songs",
            "-- 注释\nUPDATE songs SET name = 'x'",
            "/* 注释 */ DELETE FROM songs",
            "EXPLAIN UPDATE songs SET name = 'x'",
            "",
            "   ",
        ):
            with self.assertRaises(QueryError, msg=sql):
                self.catalog.query(sql)

    def test_leading_comments_and_with_are_allowed(self) -> None:
        columns, rows = self.catalog.query("-- 热歌\n/* 多行\n注释 */ SELECT COUNT(*) FROM songs WHERE deleted_at IS NULL")
        self.assertEqual(rows, [[2]])
        columns, rows = self.catalog.query("WITH hot AS (SELECT id FROM songs WHERE hot_score > 95 AND deleted_at IS NULL) SELECT id FROM hot")
        self.assertEqual(rows, [["a"]])

    def test_readonly_connection_blocks_writes_even_if_validation_is_bypassed(self) -> None:
        connection = self.catalog._connect()
        with self.assertRaises(sqlite3.OperationalError):
            connection.execute("UPDATE songs SET name = 'x'")
        connection.close()

    def test_bad_arguments_are_rejected(self) -> None:
        for args in ({"a": 1}, "abc", [object()], [b"bytes"], [10 ** 30], [float("nan")], ["x" * 5000], [None] * (MAX_ARGS + 1)):
            with self.assertRaises(QueryError, msg=repr(args)[:40]):
                self.catalog.query("SELECT ?", args)
        with self.assertRaises(QueryError):
            self.catalog.query(123)

    def test_sql_errors_are_reported_as_query_error(self) -> None:
        with self.assertRaises(QueryError) as caught:
            self.catalog.query("SELECT nope FROM missing_table")
        self.assertIn("missing_table", str(caught.exception))

    def test_info_counts_active_rows(self) -> None:
        info = self.catalog.info()
        self.assertTrue(info["available"])
        self.assertEqual(info["songs"], 2)
        self.assertEqual(info["singers"], 1)
        self.assertEqual(info["error"], "")

    def test_info_reports_wrong_database(self) -> None:
        other = os.path.join(self.dir, "other.db")
        sqlite3.connect(other).close()
        catalog = Catalog(other)
        info = catalog.info()
        catalog.close()  # Windows 上连接不关掉，文件删不了
        self.assertTrue(info["available"])
        self.assertEqual(info["songs"], None)
        self.assertIn("songs", info["error"])
        os.remove(other)

    def test_missing_database(self) -> None:
        info = Catalog(os.path.join(self.dir, "nope.db")).info()
        self.assertFalse(info["available"])

    def test_reconnects_after_database_file_is_replaced(self) -> None:
        self.assertEqual(self.catalog.query("SELECT COUNT(*) FROM songs")[1], [[3]])
        replacement = os.path.join(self.dir, "new.db")
        make_db(replacement)
        connection = sqlite3.connect(replacement)
        connection.execute("INSERT INTO songs VALUES ('d', '新歌', NULL, 1, 1)")
        connection.commit()
        connection.close()
        # 换文件时保留旧 inode 的读权限：就地把旧文件内容覆盖成新曲库（不用 rename），
        # 模拟曲库被覆盖。Windows 上必须用 r+b —— SQLite 正开着这个文件，"wb" 的截断会失败。
        self.catalog.close()
        with open(replacement, "rb") as source, open(self.path, "r+b") as target:
            target.write(source.read())
            target.truncate()
        self.assertEqual(self.catalog.query("SELECT COUNT(*) FROM songs")[1], [[4]])


@unittest.skipUnless(REAL_DB.is_file(), "real muse.db not available")
class RealCatalogTest(unittest.TestCase):
    """用真实的 muse.db 跑电视端实际会发送的语句。"""

    @classmethod
    def setUpClass(cls) -> None:
        cls.catalog = Catalog(str(REAL_DB))

    @classmethod
    def tearDownClass(cls) -> None:
        cls.catalog.close()

    def _timed(self, sql, args):
        started = time.monotonic()
        result = self.catalog.query(sql, args)
        return result, (time.monotonic() - started) * 1000

    def test_hot_songs(self) -> None:
        (columns, rows), ms = self._timed(SONG_SELECT + "WHERE s.deleted_at IS NULL " + RECOMMEND_ORDER + " LIMIT ? OFFSET ?", ["10", "0"])
        self.assertEqual(len(columns), 17)
        self.assertEqual(len(rows), 10)
        self.assertRegex(rows[0][5], r"\.(ts|ls|mp3|mp4)$")
        self.assertTrue(rows[0][15], "歌手名应通过关联查询带出")
        print("\nhot songs: %d rows in %.0f ms, first = %s - %s" % (len(rows), ms, rows[0][1], rows[0][15]))

    def test_hot_count(self) -> None:
        (columns, rows), ms = self._timed("SELECT COUNT(*) FROM songs WHERE deleted_at IS NULL", [])
        self.assertGreater(rows[0][0], 700_000)
        print("count: %s in %.0f ms" % (rows[0][0], ms))

    def test_chinese_keyword_search_and_count(self) -> None:
        pattern = "%朋友%"
        condition = "(s.name_trim LIKE ? OR s.name LIKE ?)"
        (columns, rows), ms = self._timed(
            SONG_SELECT + "WHERE s.deleted_at IS NULL AND " + condition + " " + RECOMMEND_ORDER + ", s.name ASC LIMIT ? OFFSET ?",
            [pattern, pattern, "10", "0"],
        )
        self.assertTrue(rows)
        self.assertTrue(all("朋友" in row[1] or "朋友" in (row[3] or "") for row in rows))
        (_, count), count_ms = self._timed(
            "SELECT COUNT(*) FROM (SELECT 1 FROM songs WHERE deleted_at IS NULL AND (name_trim LIKE ? OR name LIKE ?) LIMIT ?)",
            [pattern, pattern, "2000"],
        )
        self.assertGreater(count[0][0], 0)
        print("chinese search: %d rows in %.0f ms, count=%s in %.0f ms" % (len(rows), ms, count[0][0], count_ms))

    def test_pinyin_prefix_search(self) -> None:
        pattern = "QLX*"
        condition = "(s.name_cap GLOB ? OR s.name_full GLOB ?)"
        (columns, rows), ms = self._timed(
            SONG_SELECT + "WHERE s.deleted_at IS NULL AND " + condition + " " + RECOMMEND_ORDER + ", s.name ASC LIMIT ? OFFSET ?",
            [pattern, pattern, "10", "0"],
        )
        self.assertTrue(rows, "拼音前缀 QLX* 应能搜到七里香")
        self.assertTrue(rows[0][2].upper().startswith("QLX"), rows[0][2])
        print("pinyin search: %d rows in %.0f ms" % (len(rows), ms))

    def test_singer_keyword_search(self) -> None:
        (columns, rows), ms = self._timed(
            SONG_SELECT + "WHERE s.deleted_at IS NULL AND EXISTS (SELECT 1 FROM song_singer_relations ssr "
            "INNER JOIN singers sg ON sg.id=ssr.singer_id WHERE ssr.song_id=s.id AND sg.deleted_at IS NULL "
            "AND (sg.name_trim LIKE ? OR sg.name LIKE ?)) " + RECOMMEND_ORDER + " LIMIT ? OFFSET ?",
            ["%周杰伦%", "%周杰伦%", "10", "0"],
        )
        self.assertTrue(rows)
        self.assertIn("周杰伦", rows[0][15])
        print("singer search: %d rows in %.0f ms" % (len(rows), ms))

    def test_languages_and_rank_playlists(self) -> None:
        _, languages = self.catalog.query("SELECT name FROM song_langs WHERE deleted_at IS NULL ORDER BY sort_no ASC")
        self.assertIn("国语", [row[0] for row in languages])
        columns, rows = self.catalog.query(
            "SELECT id, name, rank_type, song_count FROM playlists WHERE deleted_at IS NULL AND type=2 "
            "ORDER BY CASE WHEN rank_type IS NULL THEN 1 ELSE 0 END, rank_type ASC, rec_score DESC"
        )
        self.assertTrue(rows)
        playlist_id = rows[0][0]
        _, songs = self.catalog.query(
            SONG_SELECT + "INNER JOIN playlist_songs ps ON s.id=ps.song_id WHERE ps.playlist_id=? AND s.deleted_at IS NULL "
            "ORDER BY ps.sort_no ASC LIMIT ? OFFSET ?",
            [playlist_id, "10", "0"],
        )
        self.assertTrue(songs)
        print("languages=%d, rank playlists=%d, first playlist has %s songs" % (len(languages), len(rows), rows[0][3]))

    def test_song_by_filename(self) -> None:
        _, rows = self.catalog.query(SONG_SELECT + "WHERE s.deleted_at IS NULL AND s.filename IN (?,?) LIMIT 5", ["4100007.ts", "4100026.ts"])
        self.assertEqual(sorted(row[5] for row in rows), ["4100007.ts", "4100026.ts"])

    def test_filename_lookup_in_batches_of_400(self) -> None:
        """电视端 songsByFilenames 每批带 400 个文件名（U 盘 / SMB 上的文件对回曲库条目）。"""
        _, sample = self.catalog.query("SELECT filename FROM songs WHERE deleted_at IS NULL LIMIT 400", [])
        names = [row[0] for row in sample]
        self.assertEqual(len(names), 400)
        started = time.monotonic()
        _, rows = self.catalog.query(
            SONG_SELECT + "WHERE s.deleted_at IS NULL AND s.filename IN (%s)" % ",".join("?" * len(names)), names)
        self.assertEqual(len(rows), 400, "400 个文件名应全部对上")
        self.assertTrue(all(row[1] for row in rows))
        print("400-filename lookup: %d rows in %.0f ms" % (len(rows), (time.monotonic() - started) * 1000))


if __name__ == "__main__":
    unittest.main()
