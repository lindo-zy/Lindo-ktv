package com.local.ktv

import android.net.Uri
import android.os.Looper
import android.util.Log
import org.json.JSONArray
import java.io.File
import java.util.Locale

/**
 * 曲库查询 —— 只走局域网里电脑端的点歌服务（`lan-server`）。
 *
 * 71 万首的曲库（muse.db）约 1GB，电视端不再保存它：下面的每个方法只是拼好 SQL，
 * 交给电脑端的 `/api/catalog/query` 执行。方法名与 SQL 同以前的本地数据库版本完全一致，
 * 所以界面各处的调用不用改。
 *
 * 线程与缓存约定（见 [fetch]）：
 *  - 结果按「SQL + 参数」缓存 60 秒，翻页与重复搜索不再发请求；
 *  - 主线程上的调用（个别页面打开时取语种列表等）只允许一次短超时的请求，
 *    失败后 4 秒内直接返回上一次的结果，不会把界面卡住。
 */
class SongCatalog(
    private val isMainThread: () -> Boolean = { Looper.myLooper() == Looper.getMainLooper() },
    /** 时钟（测试里可以拨快，验证缓存过期与熔断）。 */
    private val clock: () -> Long = { System.currentTimeMillis() },
) {
    /** 一行查询结果。语义与 `Cursor` 相同：取不到时返回 null / 0。 */
    interface Row {
        fun getString(index: Int): String?
        fun getInt(index: Int): Int
        fun getLong(index: Int): Long
    }

    private class CacheEntry(@JvmField val result: LanServerClient.QueryResult, @JvmField val at: Long)

    @Volatile private var client: LanServerClient? = null
    @Volatile private var available = false
    @Volatile private var info: LanServerClient.ServerInfo? = null
    /** 最近一次请求失败的时刻；之后 [BREAKER_MS] 内不再发请求。 */
    @Volatile private var failureAt = 0L
    @Volatile private var reportedAt = 0L
    private val cacheLock = Any()
    private val cache = object : LinkedHashMap<String, CacheEntry>(64, 0.75f, true) {
        override fun removeEldestEntry(eldest: MutableMap.MutableEntry<String, CacheEntry>?): Boolean =
            size > MAX_CACHE_ENTRIES
    }

    /** 服务连上 / 断开时回调（在调用 [connect] 的线程上）。 */
    @Volatile var onAvailabilityChanged: ((Boolean) -> Unit)? = null
    /** 查询失败时回调（同一段熔断窗口内只回调一次），用于给用户提示。 */
    @Volatile var onQueryFailed: ((String) -> Unit)? = null
    /** 最近一次连接失败的原因；连上后为空串。 */
    @Volatile var lastError: String = ""

    // ── 连接 ──────────────────────────────────────────────────────────────

    /** 设置电脑端服务地址（`http://ip:port`，null 表示未配置）。地址变了会断开并清空缓存。 */
    fun configure(baseUrl: String?) {
        val normalized = LanServerClient.normalizeBaseUrl(baseUrl)
        if (normalized == client?.baseUrl) return
        close()
        client = normalized?.let { LanServerClient(it) }
    }

    fun serverUrl(): String = client?.baseUrl.orEmpty()

    /** 当前配置的服务客户端（未配置为 null），供歌曲准备 / 下载取址复用同一个地址。 */
    fun httpClient(): LanServerClient? = client

    /** 电脑端服务的地址（界面显示用），未配置时为空串。 */
    fun serverDisplayHost(): String = client?.let { LanServerClient.displayHost(it.baseUrl) }.orEmpty()

    /**
     * 连接电脑端服务并握手。阻塞，必须在后台线程调用；成功后 [isAvailable] 为 true。
     * 电脑连得上但曲库文件不可用时同样返回 false，原因见 [lastError]。
     */
    fun connect(): Boolean {
        val target = client
        var error = ""
        val ok = target != null && runCatching {
            val result = target.ping()
            if (result.catalogAvailable) {
                info = result
                synchronized(cacheLock) { cache.clear() }
                failureAt = 0L
                true
            } else {
                error = result.catalogError.ifBlank { "电脑上找不到曲库文件" }
                Log.w(TAG, "局域网点歌服务已连接，但曲库不可用：$error")
                false
            }
        }.onFailure {
            error = LanSongFetcher.describe(
                it as? LanServerClient.LanServerException
                    ?: LanServerClient.LanServerException("ERROR", it.message.orEmpty(), 0),
            )
            Log.w(TAG, "连接局域网点歌服务失败：${it.message}")
        }.getOrDefault(false)
        if (!ok) info = null
        lastError = error
        available = ok
        onAvailabilityChanged?.invoke(ok)
        return ok
    }

    /** 断开：之后所有查询直接返回缓存里的旧结果或空结果。 */
    fun close() {
        available = false
        info = null
        synchronized(cacheLock) { cache.clear() }
    }

    fun isAvailable(): Boolean = available

    /** 最近一次握手拿到的信息（曲库歌曲数、电脑名等）；未连上为 null。 */
    fun serverInfo(): LanServerClient.ServerInfo? = info

    /** 电脑端上这首歌文件的下载地址；文件名不合法或未配置服务时为 null。 */
    fun fileUrl(name: String?): String? =
        client?.takeIf { LanServerClient.validFileName(name) }?.fileUrl(name.orEmpty())

    fun songCount(): Int = count("SELECT COUNT(*) FROM songs WHERE deleted_at IS NULL")

    fun singerCount(): Int = count("SELECT COUNT(*) FROM singers WHERE deleted_at IS NULL AND name != ''")

    fun searchSongs(keyword: String?, offset: Int, limit: Int, language: String? = null): MutableList<Song> {
        val query = keyword?.trim().orEmpty()
        if (query.isEmpty()) return mutableListOf()
        val args = mutableListOf<String>()
        val condition = songKeywordCondition(query, args)
        val languageCondition = if (!language.isNullOrEmpty() && language != "全部") {
            args += language
            " AND s.lang=?"
        } else {
            ""
        }
        args += limit.toString()
        args += offset.toString()
        return songs(
            "$SONG_SELECT WHERE s.deleted_at IS NULL " +
                "AND $condition$languageCondition " +
                "$RECOMMEND_ORDER, s.name ASC LIMIT ? OFFSET ?",
            args.toTypedArray(),
        )
    }

    fun searchSongCount(keyword: String?, language: String? = null): Int {
        val query = keyword?.trim().orEmpty()
        if (query.isEmpty()) return 0
        val args = mutableListOf<String>()
        val condition = songKeywordCondition(query, args, tableAlias = "")
        val languageCondition = if (!language.isNullOrEmpty() && language != "全部") {
            args += language
            " AND lang=?"
        } else {
            ""
        }
        // 命中数达上限即提前终止扫描,避免为分页显示对整个歌曲表做完整 COUNT。
        args += SEARCH_COUNT_CAP.toString()
        return count(
            "SELECT COUNT(*) FROM (SELECT 1 FROM songs WHERE deleted_at IS NULL " +
                "AND $condition$languageCondition LIMIT ?)",
            args.toTypedArray(),
        )
    }

    fun searchSongsBySingerKeyword(keyword: String?, offset: Int, limit: Int): MutableList<Song> {
        val query = keyword?.trim().orEmpty()
        if (query.isEmpty()) return mutableListOf()
        val singerArgs = mutableListOf<String>()
        val singerCondition = textKeywordCondition(
            query,
            "sg.",
            listOf("name", "name_cap", "name_full", "name_trim"),
            singerArgs,
        )
        return songs(
            "$SONG_SELECT WHERE s.deleted_at IS NULL AND EXISTS (" +
                "SELECT 1 FROM song_singer_relations ssr " +
                "INNER JOIN singers sg ON sg.id=ssr.singer_id " +
                "WHERE ssr.song_id=s.id AND sg.deleted_at IS NULL AND $singerCondition) " +
                "$RECOMMEND_ORDER LIMIT ? OFFSET ?",
            (singerArgs + limit.toString() + offset.toString()).toTypedArray(),
        )
    }

    fun searchSongsBySingerKeywordCount(keyword: String?): Int {
        val query = keyword?.trim().orEmpty()
        if (query.isEmpty()) return 0
        val singerArgs = mutableListOf<String>()
        val singerCondition = textKeywordCondition(
            query,
            "sg.",
            listOf("name", "name_cap", "name_full", "name_trim"),
            singerArgs,
        )
        return count(
            "SELECT COUNT(*) FROM songs s WHERE s.deleted_at IS NULL AND EXISTS (" +
                "SELECT 1 FROM song_singer_relations ssr " +
                "INNER JOIN singers sg ON sg.id=ssr.singer_id " +
                "WHERE ssr.song_id=s.id AND sg.deleted_at IS NULL AND $singerCondition)",
            singerArgs.toTypedArray(),
        )
    }

    fun searchSingers(
        keyword: String?,
        area: String?,
        type: String?,
        offset: Int,
        limit: Int,
    ): MutableList<Array<String?>> {
        val query = keyword?.trim().orEmpty()
        if (query.isEmpty()) return singers(area, type, offset, limit)
        val args = mutableListOf<String>()
        val condition = textKeywordCondition(query, "", listOf("name", "name_cap", "name_full", "name_trim"), args)
        val filters = StringBuilder()
        if (!area.isNullOrEmpty()) {
            filters.append(" AND area=?")
            args += area
        }
        if (!type.isNullOrEmpty()) {
            filters.append(" AND type=?")
            args += type
        }
        args += limit.toString()
        args += offset.toString()
        return rows(
            "SELECT id, name, type, area, hot_score, image FROM singers " +
                "WHERE deleted_at IS NULL AND name != '' AND name != '#0000FF' AND $condition$filters " +
                "ORDER BY local_hot_score DESC, hot_score DESC, name ASC LIMIT ? OFFSET ?",
            args.toTypedArray(),
        ) { row ->
            arrayOf(
                row.getString(0), row.getString(1), row.getString(2), row.getString(3),
                row.getInt(4).toString(), resolveSingerImageUrl(row.getString(5)),
            )
        }
    }

    fun searchSingerCount(keyword: String?, area: String?, type: String?): Int {
        val query = keyword?.trim().orEmpty()
        if (query.isEmpty()) return singerCount(area, type)
        val args = mutableListOf<String>()
        val condition = textKeywordCondition(query, "", listOf("name", "name_cap", "name_full", "name_trim"), args)
        val filters = StringBuilder()
        if (!area.isNullOrEmpty()) {
            filters.append(" AND area=?")
            args += area
        }
        if (!type.isNullOrEmpty()) {
            filters.append(" AND type=?")
            args += type
        }
        return count(
            "SELECT COUNT(*) FROM singers WHERE deleted_at IS NULL AND name != '' AND name != '#0000FF' " +
                "AND $condition$filters",
            args.toTypedArray(),
        )
    }

    fun hotSongs(offset: Int, limit: Int): MutableList<Song> = songs(
        "$SONG_SELECT WHERE s.deleted_at IS NULL $RECOMMEND_ORDER LIMIT ? OFFSET ?",
        pageArgs(limit, offset),
    )

    fun hdSongs(offset: Int, limit: Int): MutableList<Song> = songs(
        "$SONG_SELECT WHERE s.deleted_at IS NULL AND s.name LIKE '%(HD)%' " +
            "$RECOMMEND_ORDER LIMIT ? OFFSET ?",
        pageArgs(limit, offset),
    )

    fun quickSongs(limit: Int): MutableList<Song> = songs(
        "$SONG_SELECT WHERE s.deleted_at IS NULL LIMIT ?",
        arrayOf(limit.toString()),
    )

    fun songsByLanguage(language: String?, offset: Int, limit: Int): MutableList<Song> {
        if (language.isNullOrEmpty() || language == "全部") return hotSongs(offset, limit)
        return songs(
            "$SONG_SELECT WHERE s.deleted_at IS NULL AND s.lang=? $RECOMMEND_ORDER LIMIT ? OFFSET ?",
            arrayOf(language, limit.toString(), offset.toString()),
        )
    }

    fun countByLanguage(language: String?): Int = if (language.isNullOrEmpty() || language == "全部") {
        songCount()
    } else {
        count(
            "SELECT COUNT(*) FROM songs WHERE deleted_at IS NULL AND lang=?",
            arrayOf(language),
        )
    }

    fun songsByWordCount(wordCount: Int, offset: Int, limit: Int): MutableList<Song> {
        if (wordCount <= 0) return hotSongs(offset, limit)
        val condition = if (wordCount >= 6) "s.name_len >= 6" else "s.name_len = $wordCount"
        return songs(
            "$SONG_SELECT WHERE s.deleted_at IS NULL AND $condition $RECOMMEND_ORDER LIMIT ? OFFSET ?",
            pageArgs(limit, offset),
        )
    }

    fun countByWordCount(wordCount: Int): Int {
        if (wordCount <= 0) return songCount()
        val condition = if (wordCount >= 6) "name_len >= 6" else "name_len = $wordCount"
        return count("SELECT COUNT(*) FROM songs WHERE deleted_at IS NULL AND $condition")
    }

    fun languages(): MutableList<String> = stringRows(
        "SELECT name FROM song_langs WHERE deleted_at IS NULL ORDER BY sort_no ASC",
    )

    fun singers(area: String?, type: String?, offset: Int, limit: Int): MutableList<Array<String?>> {
        val args = mutableListOf<String>()
        val sql = StringBuilder(
            "SELECT id, name, type, area, hot_score, image FROM singers " +
                "WHERE deleted_at IS NULL AND name != '' AND name != '#0000FF' ",
        )
        appendSingerFilters(sql, args, area, type)
        sql.append("ORDER BY local_hot_score DESC, hot_score DESC, name ASC LIMIT ? OFFSET ?")
        args += limit.toString()
        args += offset.toString()
        return rows(sql.toString(), args.toTypedArray()) { row ->
            arrayOf(
                row.getString(0), row.getString(1), row.getString(2), row.getString(3),
                row.getInt(4).toString(), resolveSingerImageUrl(row.getString(5)),
            )
        }
    }

    fun singerCount(area: String?, type: String?): Int {
        val args = mutableListOf<String>()
        val sql = StringBuilder(
            "SELECT COUNT(*) FROM singers WHERE deleted_at IS NULL AND name != '' AND name != '#0000FF' ",
        )
        appendSingerFilters(sql, args, area, type)
        return count(sql.toString(), args.toTypedArray())
    }

    fun songsBySinger(singerId: String, offset: Int, limit: Int): MutableList<Song> = songs(
        "$SONG_SELECT INNER JOIN song_singer_relations ssr ON s.id=ssr.song_id " +
            "WHERE ssr.singer_id=? AND s.deleted_at IS NULL " +
            "$RECOMMEND_ORDER LIMIT ? OFFSET ?",
        arrayOf(singerId, limit.toString(), offset.toString()),
    )

    fun countSongsBySinger(singerId: String): Int = count(
        "SELECT COUNT(*) FROM song_singer_relations ssr INNER JOIN songs s ON s.id=ssr.song_id " +
            "WHERE ssr.singer_id=? AND s.deleted_at IS NULL",
        arrayOf(singerId),
    )

    fun searchSongsBySinger(
        singerId: String,
        keyword: String?,
        offset: Int,
        limit: Int,
    ): MutableList<Song> {
        val query = keyword?.trim().orEmpty()
        if (query.isEmpty()) return songsBySinger(singerId, offset, limit)
        val args = mutableListOf(singerId)
        val condition = songKeywordCondition(query, args)
        args += limit.toString()
        args += offset.toString()
        return songs(
            "$SONG_SELECT INNER JOIN song_singer_relations ssr ON s.id=ssr.song_id " +
                "WHERE ssr.singer_id=? AND s.deleted_at IS NULL AND $condition " +
                "$RECOMMEND_ORDER LIMIT ? OFFSET ?",
            args.toTypedArray(),
        )
    }

    fun countSearchSongsBySinger(singerId: String, keyword: String?): Int {
        val query = keyword?.trim().orEmpty()
        if (query.isEmpty()) return countSongsBySinger(singerId)
        val args = mutableListOf(singerId)
        val condition = songKeywordCondition(query, args)
        return count(
            "SELECT COUNT(*) FROM songs s INNER JOIN song_singer_relations ssr ON s.id=ssr.song_id " +
                "WHERE ssr.singer_id=? AND s.deleted_at IS NULL AND $condition",
            args.toTypedArray(),
        )
    }

    fun songsBySingerName(singerName: String, offset: Int, limit: Int): MutableList<Song> {
        val pattern = "%$singerName%"
        return songs(
            "$SONG_SELECT WHERE s.deleted_at IS NULL " +
                "AND s.id IN (SELECT ssr.song_id FROM song_singer_relations ssr " +
                "INNER JOIN singers sg ON ssr.singer_id=sg.id WHERE sg.name LIKE ?) " +
                "$RECOMMEND_ORDER LIMIT ? OFFSET ?",
            arrayOf(pattern, limit.toString(), offset.toString()),
        )
    }

    fun countSongsBySingerName(singerName: String): Int {
        val pattern = "%$singerName%"
        return count(
            "SELECT COUNT(*) FROM songs s WHERE s.deleted_at IS NULL " +
                "AND s.id IN (SELECT ssr.song_id FROM song_singer_relations ssr " +
                "INNER JOIN singers sg ON ssr.singer_id=sg.id WHERE sg.name LIKE ?)",
            arrayOf(pattern),
        )
    }

    fun playlists(offset: Int, limit: Int): MutableList<Array<String?>> = rows(
        "SELECT id, name, song_count, hot_score FROM playlists WHERE deleted_at IS NULL " +
            "ORDER BY hot_score DESC LIMIT ? OFFSET ?",
        pageArgs(limit, offset),
    ) { row ->
        arrayOf(row.getString(0), row.getString(1), row.getInt(2).toString(), row.getLong(3).toString())
    }

    fun rankPlaylists(): MutableList<Array<String?>> = rows(
        "SELECT id, name, rank_type, song_count FROM playlists " +
            "WHERE deleted_at IS NULL AND type=2 " +
            "ORDER BY CASE WHEN rank_type IS NULL THEN 1 ELSE 0 END, rank_type ASC, rec_score DESC",
    ) { row ->
        arrayOf(row.getString(0), row.getString(1), row.getInt(2).toString(), row.getInt(3).toString())
    }

    fun rankSongs(playlistId: String, offset: Int, limit: Int): MutableList<Song> =
        songsInPlaylist(playlistId, offset, limit)

    fun rankSongCount(playlistId: String): Int = count(
        "SELECT COUNT(*) FROM playlist_songs ps INNER JOIN songs s ON s.id=ps.song_id " +
            "WHERE ps.playlist_id=? AND s.deleted_at IS NULL",
        arrayOf(playlistId),
    )

    fun playlistSongCount(playlistId: String): Int = rankSongCount(playlistId)

    fun categoryPlaylists(keyword: String?, offset: Int, limit: Int): MutableList<Array<String?>> {
        val query = keyword?.trim().orEmpty()
        val args = mutableListOf<String>()
        val searchCondition = if (query.isEmpty()) {
            ""
        } else {
            " AND " + textKeywordCondition(query, "", listOf("name", "name_cap", "name_full"), args)
        }
        args += limit.toString()
        args += offset.toString()
        return rows(
            "SELECT id, name, song_count, image FROM playlists " +
                "WHERE deleted_at IS NULL AND type=1$searchCondition " +
                "ORDER BY CASE WHEN rec_score IS NULL THEN 1 ELSE 0 END, rec_score DESC, hot_score DESC " +
                "LIMIT ? OFFSET ?",
            args.toTypedArray(),
        ) { row ->
            arrayOf(row.getString(0), row.getString(1), row.getInt(2).toString(), row.getString(3))
        }
    }

    fun categoryPlaylistCount(keyword: String?): Int {
        val query = keyword?.trim().orEmpty()
        val args = mutableListOf<String>()
        val searchCondition = if (query.isEmpty()) {
            ""
        } else {
            " AND " + textKeywordCondition(query, "", listOf("name", "name_cap", "name_full"), args)
        }
        return count(
            "SELECT COUNT(*) FROM playlists WHERE deleted_at IS NULL AND type=1$searchCondition",
            args.toTypedArray(),
        )
    }

    /** 读取 tag_groups 标签组(如"戏曲")的 tags 名称列表, 保持组内配置顺序。 */
    private fun tagGroupPlaylistNames(groupName: String?): List<String> {
        if (groupName.isNullOrBlank()) return emptyList()
        val tagsJson = rows(
            "SELECT tags FROM tag_groups WHERE deleted_at IS NULL AND name=? AND type=1 " +
                "ORDER BY sort_no LIMIT 1",
            arrayOf(groupName),
        ) { it.getString(0) }.firstOrNull() ?: return emptyList()
        return runCatching {
            val arr = org.json.JSONArray(tagsJson)
            (0 until arr.length()).mapNotNull { index ->
                arr.optString(index).takeIf { it.isNotEmpty() }
            }
        }.getOrDefault(emptyList())
    }

    /**
     * 标签组内歌单(如"戏曲"→黄梅戏/京剧/粤剧…type=3 剧种歌单), 按组内 tags 顺序返回分页。
     * 用于幻灯片分类入口: 金调同款"组名→子歌单网格"行为。
     */
    fun tagGroupPlaylists(groupName: String?, offset: Int, limit: Int): MutableList<Array<String?>> {
        val names = tagGroupPlaylistNames(groupName)
        if (names.isEmpty()) return mutableListOf()
        val placeholders = names.joinToString(",") { "?" }
        val all = rows(
            "SELECT id, name, song_count, image FROM playlists " +
                "WHERE deleted_at IS NULL AND type=3 AND name IN ($placeholders)",
            names.toTypedArray(),
        ) { row ->
            arrayOf(row.getString(0), row.getString(1), row.getInt(2).toString(), row.getString(3))
        }.sortedBy { playlist -> names.indexOfFirst { it == playlist[1] } }
        return all.drop(offset).take(limit).toMutableList()
    }

    fun tagGroupPlaylistCount(groupName: String?): Int = tagGroupPlaylistNames(groupName).size

    fun songsInPlaylist(playlistId: String, offset: Int, limit: Int): MutableList<Song> = songs(
        "$SONG_SELECT INNER JOIN playlist_songs ps ON s.id=ps.song_id " +
            "WHERE ps.playlist_id=? AND s.deleted_at IS NULL " +
            "ORDER BY ps.sort_no ASC LIMIT ? OFFSET ?",
        arrayOf(playlistId, limit.toString(), offset.toString()),
    )

    fun searchSongsInPlaylist(
        playlistId: String,
        keyword: String?,
        offset: Int,
        limit: Int,
    ): MutableList<Song> {
        val query = keyword?.trim().orEmpty()
        if (query.isEmpty()) return songsInPlaylist(playlistId, offset, limit)
        val args = mutableListOf(playlistId)
        val condition = songKeywordCondition(query, args)
        args += limit.toString()
        args += offset.toString()
        return songs(
            "$SONG_SELECT INNER JOIN playlist_songs ps ON s.id=ps.song_id " +
                "WHERE ps.playlist_id=? AND s.deleted_at IS NULL AND $condition " +
                "ORDER BY ps.sort_no ASC LIMIT ? OFFSET ?",
            args.toTypedArray(),
        )
    }

    fun countSearchSongsInPlaylist(playlistId: String, keyword: String?): Int {
        val query = keyword?.trim().orEmpty()
        if (query.isEmpty()) return playlistSongCount(playlistId)
        val args = mutableListOf(playlistId)
        val condition = songKeywordCondition(query, args)
        return count(
            "SELECT COUNT(*) FROM songs s INNER JOIN playlist_songs ps ON s.id=ps.song_id " +
                "WHERE ps.playlist_id=? AND s.deleted_at IS NULL AND $condition",
            args.toTypedArray(),
        )
    }

    fun songById(songId: String?): Song? {
        if (songId == null) return null
        return songs(
            "$SONG_SELECT WHERE s.id=? AND s.deleted_at IS NULL LIMIT 1",
            arrayOf(songId),
        ).firstOrNull()
    }

    fun songsByFilenames(filenames: Collection<String>): MutableList<Song> {
        if (filenames.isEmpty()) return mutableListOf()
        val result = mutableListOf<Song>()
        filenames.distinct().chunked(400).forEach { chunk ->
            val placeholders = List(chunk.size) { "?" }.joinToString(",")
            result += songs(
                "$SONG_SELECT WHERE s.deleted_at IS NULL AND s.filename IN ($placeholders)",
                chunk.toTypedArray(),
            )
        }
        return result
    }

    /** 曲库里 path 列不为空的歌曲（早期版本导入 / 下载时保留了所在目录）。 */
    fun localPathSongs(): MutableList<Song> = songs(
        "$SONG_SELECT WHERE s.deleted_at IS NULL " +
            "AND s.path IS NOT NULL AND TRIM(s.path) != ''",
    )

    private fun songs(sql: String, args: Array<String>? = null): MutableList<Song> = rows(sql, args, ::songFromRow)

    private fun songFromRow(row: Row): Song = Song().apply {
        dbId = row.getString(0)
        title = row.getString(1)
        pinyin = row.getString(2)
        pinyinFull = row.getString(3)
        language = row.getString(4)
        filename = row.getString(5)
        dbPath = row.getString(6)
        accomp = row.getString(7)?.trim()?.toIntOrNull() ?: 0
        hotScore = row.getInt(8)
        localHotScore = row.getInt(9)
        lyricPath = row.getString(10)
        originalPath = row.getString(11)
        // Column 12 mirrors the numeric accomp mode in this schema, not a file path.
        accompanyPath = ""
        pOrigin = row.getString(13)
        pAccomp = row.getString(14)
        singerNames = row.getString(15)
        oModeChannels = row.getString(16)
        remote = false
        id = dbId
        singer = singerNames ?: "未知歌手"
        category = language ?: "国语"
        playCount = if (localHotScore > 0) localHotScore else hotScore
        path = resolveSongFilePath(this)
    }

    private fun count(sql: String, args: Array<String>? = null): Int {
        val result = fetch(sql, args) ?: return 0
        val cell = result.rows.firstOrNull()?.firstOrNull() ?: return 0
        return when (cell) {
            is Number -> cell.toInt()
            is String -> cell.toDoubleOrNull()?.toInt() ?: 0
            else -> 0
        }
    }

    private fun stringRows(sql: String): MutableList<String> =
        rows(sql) { it.getString(0) }.filterNotNull().filter(String::isNotEmpty).toMutableList()

    private fun <T> rows(sql: String, args: Array<String>? = null, mapper: (Row) -> T): MutableList<T> {
        val result = fetch(sql, args) ?: return mutableListOf()
        return runCatching {
            val out = ArrayList<T>(result.rows.size)
            for (cells in result.rows) out.add(mapper(LanRow(cells)))
            out
        }.onFailure { Log.e(TAG, "曲库查询失败: $sql", it) }.getOrDefault(mutableListOf())
    }

    /**
     * 取一条语句的原始结果：新鲜缓存 → 网络；失败时回退到过期缓存。
     *
     * 主线程上只允许一次**短超时**的请求（局域网内通常几毫秒），且服务没连上时根本不尝试；
     * 任何一次失败都会打开 [BREAKER_MS] 的熔断，期间所有线程都不再发请求。这样即使电脑关机、
     * 地址填错，界面最多卡一次一秒多，之后立刻拿到空结果。
     */
    private fun fetch(sql: String, args: Array<String>?): LanServerClient.QueryResult? {
        val key = cacheKey(sql, args)
        val now = clock()
        synchronized(cacheLock) {
            val entry = cache[key]
            if (entry != null && now - entry.at < FRESH_MS) return entry.result
        }
        val stale = synchronized(cacheLock) { cache[key]?.result }
        val target = client ?: return stale
        if (now - failureAt < BREAKER_MS) return stale
        val mainThread = isMainThread()
        if (mainThread && !available) return stale
        val working = if (mainThread) {
            LanServerClient(target.baseUrl, MAIN_CONNECT_TIMEOUT_MS, MAIN_READ_TIMEOUT_MS)
        } else {
            target
        }
        val result = try {
            working.query(sql, args)
        } catch (error: LanServerClient.LanServerException) {
            report(error)
            if (error.code == LanServerClient.CODE_BAD_SQL) {
                // 语句本身有错，再试也是一样：缓存一个空结果，不要每次都打一趟网络。
                val empty = LanServerClient.QueryResult(arrayOf<String>(), emptyList())
                synchronized(cacheLock) { cache[key] = CacheEntry(empty, now) }
                return empty
            }
            null
        }
        if (result != null) synchronized(cacheLock) { cache[key] = CacheEntry(result, now) }
        return result ?: stale
    }

    private fun report(error: LanServerClient.LanServerException) {
        val now = clock()
        failureAt = now
        if (now - reportedAt < BREAKER_MS) return
        reportedAt = now
        Log.w(TAG, "曲库查询失败（${error.code}）：${error.message}")
        onQueryFailed?.invoke(LanSongFetcher.describe(error))
    }

    private fun cacheKey(sql: String, args: Array<String>?): String =
        if (args == null || args.isEmpty()) sql else sql + "\u0000" + args.joinToString("\u0001")

    private fun appendSingerFilters(sql: StringBuilder, args: MutableList<String>, area: String?, type: String?) {
        if (!area.isNullOrEmpty() && area != "全部") {
            sql.append("AND area=? ")
            args += area
        }
        if (!type.isNullOrEmpty() && type != "全部") {
            sql.append("AND type=? ")
            args += type
        }
    }

    private fun songKeywordCondition(
        query: String,
        args: MutableList<String>,
        tableAlias: String = "s.",
    ): String = textKeywordCondition(
        query,
        tableAlias,
        listOf("name", "name_cap", "name_full", "name_trim"),
        args,
    )

    private fun textKeywordCondition(
        query: String,
        tableAlias: String,
        columns: List<String>,
        args: MutableList<String>,
    ): String {
        val latinQuery = query.all { it.code < 128 }
        return if (latinQuery) {
            // 拼音/英文:仅用前缀 GLOB 命中索引列(name_cap 首字母 / name_full 全拼)。
            // 之前对 name/name_trim 也做 GLOB 会退化成 67 万行全表扫描,导致检索极慢。
            val pattern = query.uppercase(Locale.ROOT).replace("[", "[[]") + "*"
            val indexed = columns.filter { it == "name_cap" || it == "name_full" }.ifEmpty { columns }
            repeat(indexed.size) { args += pattern }
            indexed.joinToString(prefix = "(", postfix = ")", separator = " OR ") {
                "$tableAlias$it GLOB ?"
            }
        } else {
            // 中文:LIKE '%..%' 本就走全表扫描,这里只在中文列(name_trim / name)上匹配,
            // 去掉拼音列可显著减少每行的比较次数。
            val pattern = "%$query%"
            val textColumns = columns.filter { it == "name_trim" || it == "name" }.ifEmpty { columns }
            repeat(textColumns.size) { args += pattern }
            textColumns.joinToString(prefix = "(", postfix = ")", separator = " OR ") {
                "$tableAlias$it LIKE ?"
            }
        }
    }

    /** 歌手头像地址：曲库里存的是相对路径，拼上 CDN 前缀。 */
    private fun resolveSingerImageUrl(image: String?): String? {
        val value = image?.trim()?.takeIf { it.isNotEmpty() } ?: return null
        if (value.startsWith("/")) return value
        val url = if (value.startsWith("http://") || value.startsWith("https://")) {
            value
        } else {
            CDN_PATH + Uri.encode(value, "/")
        }
        return if ('?' in url) url else "$url?imageView2/1/w/100/h/100/q/95!/format/webp"
    }

    /** 局域网返回的一行：单元格是 JSON 里的 null / 数字 / 字符串。 */
    private class LanRow(private val cells: Array<Any?>) : Row {
        override fun getString(index: Int): String? {
            val value = cells.getOrNull(index) ?: return null
            return value.toString()
        }

        override fun getInt(index: Int): Int = when (val value = cells.getOrNull(index)) {
            is Number -> value.toInt()
            is String -> value.toDoubleOrNull()?.toInt() ?: 0
            else -> 0
        }

        override fun getLong(index: Int): Long = when (val value = cells.getOrNull(index)) {
            is Number -> value.toLong()
            is String -> value.toDoubleOrNull()?.toLong() ?: 0L
            else -> 0L
        }
    }

    companion object {
        private const val TAG = "SongCatalog"
        private const val FRESH_MS = 60_000L
        private const val BREAKER_MS = 4_000L
        private const val MAX_CACHE_ENTRIES = 96
        private const val MAIN_CONNECT_TIMEOUT_MS = 1_000
        private const val MAIN_READ_TIMEOUT_MS = 2_500
        private const val CDN_PATH = "https://pub.mcdn.cherryonline.cn/"
        const val PAGE_SIZE = 10
        /** 搜索结果条数统计上限:达到该值即视为“足够多”,终止 COUNT 扫描以加速检索。 */
        const val SEARCH_COUNT_CAP = 2000
        /**
         * 视频根目录。**必须是运行时取值**：存储根由 [AppPaths.init] 在启动时解析，
         * 不能再像以前那样用 `const val` 把 `/storage/emulated/0/...` 编译期内联进去。
         */
        val VIDEO_ROOT: String get() = AppPaths.videoDir.absolutePath
        const val CLOUD_SONG_DIR = "cloud-song"
        const val LOCAL_SONG_DIR = "local"

        private const val SONG_SELECT =
            "SELECT s.id, s.name, s.name_cap, s.name_full, s.lang, s.filename, " +
                "s.path, s.accomp, s.hot_score, s.local_hot_score, s.lyrics, " +
                "s.original, s.accomp as accomp_path, '' as p_origin, '' as p_accomp, " +
                "(SELECT group_concat(sg.name,'、') FROM song_singer_relations ssr " +
                "INNER JOIN singers sg ON sg.id=ssr.singer_id WHERE ssr.song_id=s.id) AS singer_names, " +
                "s.o_mode_channels_str FROM songs s "
        // Matches the source database's rec/local-hot/hot composite indexes. DESC already puts NULL last.
        private const val RECOMMEND_ORDER =
            "ORDER BY s.rec_score DESC, s.local_hot_score DESC, s.hot_score DESC"

        @JvmStatic
        fun resolveSongFilePath(song: Song?): String {
            if (song == null) return ""
            song.dbPath?.takeIf(String::isNotEmpty)?.let { path ->
                val relative = path.trimStart('/')
                return File(File(AppPaths.root, relative), song.filename.orEmpty()).absolutePath
            }
            return song.filename?.takeIf(String::isNotEmpty)?.let { filename ->
                File(AppPaths.cloudSongsDir, filename).absolutePath
            }.orEmpty()
        }

        @JvmStatic
        fun getStandardLocalPath(filename: String?): String =
            filename?.takeIf(String::isNotEmpty)?.let { "$VIDEO_ROOT/$CLOUD_SONG_DIR/$it" }.orEmpty()

        @JvmStatic
        fun songDirectories(): List<File> = listOf(AppPaths.cloudSongsDir)

        private fun pageArgs(limit: Int, offset: Int) = arrayOf(limit.toString(), offset.toString())
    }
}
