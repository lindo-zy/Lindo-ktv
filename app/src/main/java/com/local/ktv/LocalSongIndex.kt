package com.local.ktv

import android.content.ContentValues
import android.content.Context
import android.database.Cursor
import android.database.sqlite.SQLiteDatabase
import android.database.sqlite.SQLiteOpenHelper
import net.sourceforge.pinyin4j.PinyinHelper
import net.sourceforge.pinyin4j.format.HanyuPinyinCaseType
import net.sourceforge.pinyin4j.format.HanyuPinyinOutputFormat
import net.sourceforge.pinyin4j.format.HanyuPinyinToneType
import net.sourceforge.pinyin4j.format.HanyuPinyinVCharType
import java.util.Locale

/**
 * 本地歌曲索引：U 盘 + SMB 扫描结果写进一张 SQLite 表，按「歌名 / 歌手 / 全拼 / 首字母」查询。
 *
 * - 不依赖 muse.db：歌名、歌手来自文件名解析（`Song.local` / `Song.smb`）。
 * - App 每次启动清空重建：由 [rebuild] 的调用方在启动时 [clear]，再随扫描写入。
 * - 一个词同时匹配中文与拼音：搜「暗号」或「anhao」或「ah」都能命中。
 *
 * 表 `local_songs` 的 `source` 区分来源（`usb` / `smb`），点歌时按来源取文件。
 */
class LocalSongIndex private constructor(context: Context) :
    SQLiteOpenHelper(context.applicationContext, DB_NAME, null, DB_VERSION) {

    private val pinyinFormat = HanyuPinyinOutputFormat().apply {
        caseType = HanyuPinyinCaseType.LOWERCASE
        toneType = HanyuPinyinToneType.WITHOUT_TONE
        vCharType = HanyuPinyinVCharType.WITH_V
    }

    override fun onCreate(db: SQLiteDatabase) {
        db.execSQL(
            "CREATE TABLE $TABLE (" +
                "id INTEGER PRIMARY KEY AUTOINCREMENT," +
                "source TEXT NOT NULL," +
                "filename TEXT NOT NULL," +
                "path TEXT NOT NULL," +
                "title TEXT," +
                "singer TEXT," +
                "pinyin_full TEXT," +
                "pinyin_initials TEXT)" ,
        )
        db.execSQL("CREATE INDEX idx_local_py ON $TABLE (pinyin_full)")
        db.execSQL("CREATE INDEX idx_local_initials ON $TABLE (pinyin_initials)")
    }

    override fun onUpgrade(db: SQLiteDatabase, oldVersion: Int, newVersion: Int) {
        db.execSQL("DROP TABLE IF EXISTS $TABLE")
        onCreate(db)
    }

    /** 清空（每次 App 启动重建索引前调用）。 */
    fun clear() {
        runCatching { writableDatabase.delete(TABLE, null, null) }
    }

    /**
     * 把一批扫描到的歌曲写入索引。[source] 为 `usb` 或 `smb`。
     * 同一来源重复扫描时先清掉该来源的旧数据，避免重扫后出现重复行。
     */
    fun replaceSource(source: String, songs: Collection<Song>) {
        if (songs.isEmpty()) return
        val db = writableDatabase
        db.beginTransaction()
        try {
            db.delete(TABLE, "source=?", arrayOf(source))
            songs.forEach { song ->
                val filename = song.filename ?: return@forEach
                val path = when (source) {
                    SOURCE_SMB -> song.smbPath ?: return@forEach
                    else -> song.path ?: return@forEach
                }
                val title = song.title.orEmpty()
                val singer = song.singer.orEmpty()
                val (full, initials) = pinyinOf("$title $singer")
                val values = ContentValues().apply {
                    put("source", source)
                    put("filename", filename)
                    put("path", path)
                    put("title", title)
                    put("singer", singer)
                    put("pinyin_full", full)
                    put("pinyin_initials", initials)
                }
                db.insertWithOnConflict(TABLE, null, values, SQLiteDatabase.CONFLICT_REPLACE)
            }
            db.setTransactionSuccessful()
        } finally {
            db.endTransaction()
        }
    }

    /** 索引里是否有数据（判断本地是否已扫到歌）。 */
    fun count(): Int = runCatching {
        readableDatabase.rawQuery("SELECT COUNT(*) FROM $TABLE", null).use { c ->
            if (c.moveToFirst()) c.getInt(0) else 0
        }
    }.getOrDefault(0)

    /**
     * 按关键字查询：中文匹配歌名/歌手，拼音/首字母匹配拼音列。
     * [limit] 限制条数（默认 500），结果按歌名排序。
     */
    fun search(keyword: String?, limit: Int = 500): List<Song> {
        // 关键词归一化：去掉 '-'、'+'、空格等符号，只按字母/数字/中文匹配（A-Lin → alin）。
        val key = keyword?.trim()?.lowercase(Locale.ROOT)?.filter { it.isLetterOrDigit() }.orEmpty()
        if (key.isEmpty()) return emptyList()
        val like = "%$key%"
        val songs = ArrayList<Song>()
        runCatching {
            readableDatabase.rawQuery(
                "SELECT source, filename, path, title, singer FROM $TABLE " +
                    "WHERE title LIKE ? OR singer LIKE ? OR pinyin_full LIKE ? OR pinyin_initials LIKE ? " +
                    "ORDER BY title LIMIT ?",
                arrayOf(like, like, like, like, limit.toString()),
            ).use { c -> while (c.moveToNext()) songFrom(c)?.let(songs::add) }
        }
        return songs
    }

    private fun songFrom(cursor: Cursor): Song? {
        val source = cursor.getString(0) ?: return null
        val filename = cursor.getString(1) ?: return null
        val path = cursor.getString(2) ?: return null
        return if (source == SOURCE_SMB) Song.smb(path, filename) else Song.local(path, filename)
    }

    /** 中文 → （全拼, 首字母）。非中文按原字符保留。 */
    private fun pinyinOf(text: String): Pair<String, String> {
        val full = StringBuilder()
        val initials = StringBuilder()
        for (ch in text) {
            if (ch.isWhitespace()) {
                full.append(' ')
                initials.append(' ')
                continue
            }
            val arr = runCatching { PinyinHelper.toHanyuPinyinStringArray(ch, pinyinFormat) }.getOrNull()
            if (arr != null && arr.isNotEmpty()) {
                val py = arr[0]
                full.append(py)
                initials.append(py[0])
            } else if (ch.isLetterOrDigit()) {
                val lower = ch.lowercaseChar()
                full.append(lower)
                initials.append(lower)
            }
        }
        return full.toString().trim() to initials.toString().trim()
    }

    companion object {
        const val SOURCE_USB = "usb"
        const val SOURCE_SMB = "smb"
        private const val DB_NAME = "local_song_index.db"
        private const val DB_VERSION = 1
        private const val TABLE = "local_songs"

        @Volatile
        private var instance: LocalSongIndex? = null

        fun get(context: Context): LocalSongIndex =
            instance ?: synchronized(this) {
                instance ?: LocalSongIndex(context).also { instance = it }
            }
    }
}
