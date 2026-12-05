package com.local.ktv

import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

/** 曲库查询只走电脑端服务：SQL 原样发出、结果映射成 Song、缓存与熔断。 */
class SongCatalogTest {
    private lateinit var server: FakeLanServer
    private lateinit var catalog: SongCatalog

    /** 与电脑端一样的 17 列（SONG_SELECT）。 */
    private fun songRow(id: String, name: String, filename: String, singer: String, hot: Int = 50): Array<Any?> =
        arrayOf(id, name, "QT", "QINGTIAN", "国语", filename, null, "1", hot, 0, "lyrics/1.lrc",
            "original/1.mp3", "1", "", "", singer, null)

    @Before
    fun setUp() {
        server = FakeLanServer()
        server.answer("FROM song_langs", arrayOf("name"), arrayOf("国语"), arrayOf("粤语"), arrayOf(""), arrayOf("英语"))
        server.answer("COUNT(*) FROM songs WHERE deleted_at IS NULL", arrayOf("COUNT(*)"), arrayOf(710978))
        server.answer(
            // SONG_SELECT 以 "FROM songs s " 结尾，再接 " WHERE …"，所以这里是两个空格；单表查询都带这一段。
            "s.o_mode_channels_str FROM songs s  WHERE",
            arrayOf("id", "name", "name_cap", "name_full", "lang", "filename", "path", "accomp", "hot_score",
                "local_hot_score", "lyrics", "original", "accomp_path", "p_origin", "p_accomp", "singer_names",
                "o_mode_channels_str"),
            songRow("id-1", "晴天", "1001.ts", "周杰伦", 100),
            songRow("id-2", "七里香", "1002.ts", "周杰伦", 90),
        )
        server.answer(
            "FROM singers",
            arrayOf("id", "name", "type", "area", "hot_score", "image"),
            arrayOf("s1", "周杰伦", "男", "港台", 999, "singers/zjl.jpg"),
        )
        server.answer(
            "FROM playlists WHERE deleted_at IS NULL",
            arrayOf("id", "name", "song_count", "hot_score"),
            arrayOf("p1", "热歌榜", 99, 5_000_000_000L),
        )
        server.start()
        catalog = SongCatalog(isMainThread = { false })
    }

    @After
    fun tearDown() {
        server.stop()
    }

    // ── 连接 ──────────────────────────────────────────────────────────────

    @Test
    fun connect_handshakesAndExposesServerInfo() {
        catalog.configure(server.baseUrl)
        assertFalse(catalog.isAvailable())
        assertTrue(catalog.connect())
        assertTrue(catalog.isAvailable())
        val info = catalog.serverInfo()
        assertNotNull(info)
        assertEquals("TESTPC", info!!.name)
        assertEquals(710978, info.songs)
        assertEquals("曲库 710978 首", info.summary())
        assertEquals("", catalog.lastError)
        assertEquals(server.baseUrl + "/files/1001.ts", catalog.fileUrl("1001.ts"))
        assertNull(catalog.fileUrl("../etc/passwd"))
        assertEquals("127.0.0.1:${server.port}", catalog.serverDisplayHost())
    }

    @Test
    fun connect_failsCleanlyWhenNothingIsListening() {
        val port = java.net.ServerSocket(0).use { it.localPort }
        catalog.configure("http://127.0.0.1:$port")
        assertFalse(catalog.connect())
        assertFalse(catalog.isAvailable())
        assertNull(catalog.serverInfo())
        assertEquals("连接不到电脑端的点歌服务", catalog.lastError)
    }

    @Test
    fun connect_failsWhenTheComputerHasNoCatalogFile() {
        server.catalogAvailable = false
        server.catalogError = "no such table: songs"
        catalog.configure(server.baseUrl)
        assertFalse(catalog.connect())
        assertEquals("no such table: songs", catalog.lastError)
    }

    @Test
    fun configure_rejectsGarbageAndOnlyReconnectsWhenTheAddressChanges() {
        catalog.configure("nas.local")
        assertEquals("", catalog.serverUrl())
        assertNull(catalog.httpClient())
        catalog.configure(server.baseUrl)
        assertEquals(server.baseUrl, catalog.serverUrl())
        assertTrue(catalog.connect())
        // 同一个地址重复配置不会断开已有连接。
        catalog.configure("127.0.0.1:${server.port}")
        assertTrue(catalog.isAvailable())
        // 换地址才会断开并清缓存。
        catalog.configure("http://127.0.0.1:1")
        assertFalse(catalog.isAvailable())
    }

    @Test
    fun availabilityCallback_firesOnConnectAndClose() {
        catalog.configure(server.baseUrl)
        val states = ArrayList<Boolean>()
        catalog.onAvailabilityChanged = { states.add(it) }
        assertTrue(catalog.connect())
        catalog.close()
        // 只有 connect 回调；close（换地址 / 退出）不打扰界面，下一次 connect 自然会更新。
        assertEquals(listOf(true), states)
    }

    // ── 查询映射 ──────────────────────────────────────────────────────────

    @Test
    fun queries_mapRowsToSongsStringsAndNumbers() {
        catalog.configure(server.baseUrl)
        assertTrue(catalog.connect())

        assertEquals(listOf("国语", "粤语", "英语"), catalog.languages())

        val songs = catalog.hotSongs(0, 10)
        assertEquals(2, songs.size)
        val first = songs[0]
        assertEquals("晴天", first.title)
        assertEquals("周杰伦", first.singer)
        assertEquals("1001.ts", first.filename)
        assertEquals("id-1", first.id)
        assertEquals("id-1", first.dbId)
        assertEquals("国语", first.language)
        assertEquals("QT", first.pinyin)
        assertEquals(1, first.accomp)
        assertEquals(100, first.playCount)
        assertFalse(first.remote)
        // path 指向电视本机的统一缓存目录（文件此刻还不存在，点歌后再从电脑拉过来）。
        assertEquals(java.io.File("${SongCatalog.VIDEO_ROOT}/${SongCatalog.CLOUD_SONG_DIR}", "1001.ts").absolutePath, first.path)
        assertEquals("lyrics/1.lrc", first.lyricPath)

        assertEquals(710978, catalog.songCount())
        // 歌手列表把整数列转成了字符串，头像拼上了 CDN 前缀。
        val singers = catalog.singers(null, null, 0, 10)
        assertEquals(listOf("s1", "周杰伦", "男", "港台", "999"), singers[0].take(5))
        assertTrue(singers[0][5]!!.startsWith("https://pub.mcdn.cherryonline.cn/"))
        // 歌单：超过 Int 的 hot_score 也能原样读出来。
        val playlists = catalog.playlists(0, 10)
        assertEquals("5000000000", playlists[0][3])
        assertEquals(99, playlists[0][2]?.toInt())
    }

    @Test
    fun search_sendsTheBoundArgumentsVerbatim() {
        catalog.configure(server.baseUrl)
        assertTrue(catalog.connect())
        assertEquals(2, catalog.songsBySingerName("周杰伦", 0, 10).size)
        val body = server.requestsTo("/api/catalog/query").single().body!!
        assertTrue(body.getString("sql"), body.getString("sql").startsWith("SELECT s.id, s.name, s.name_cap"))
        assertTrue(body.getString("sql"), body.getString("sql").endsWith("LIMIT ? OFFSET ?"))
        val args = body.getJSONArray("args")
        assertEquals("%周杰伦%", args.getString(0))
        assertEquals("10", args.getString(1))
        assertEquals("0", args.getString(2))
    }

    @Test
    fun badSql_yieldsAnEmptyResultWithoutRetryStorm() {
        catalog.configure(server.baseUrl)
        assertTrue(catalog.connect())
        val failures = ArrayList<String>()
        catalog.onQueryFailed = { failures.add(it) }
        // songsBySinger 是 INNER JOIN 的语句，假服务端故意不认识。
        assertTrue(catalog.songsBySinger("nobody", 0, 10).isEmpty())
        assertEquals(1, failures.size)
        // 语句本身有错：结果被缓存，重复调用不再打网络。
        val before = server.requestsTo("/api/catalog/query").size
        assertTrue(catalog.songsBySinger("nobody", 0, 10).isEmpty())
        assertEquals(before, server.requestsTo("/api/catalog/query").size)
    }

    // ── 缓存与熔断 ────────────────────────────────────────────────────────

    @Test
    fun freshResultsAreCachedPerSqlAndArgs() {
        catalog.configure(server.baseUrl)
        assertTrue(catalog.connect())
        fun pageRequests() = server.requestsTo("/api/catalog/query").count { it.body!!.getString("sql").contains("OFFSET") }
        assertEquals(2, catalog.hotSongs(0, 10).size)
        assertEquals(2, catalog.hotSongs(0, 10).size)
        assertEquals(1, pageRequests())
        // 不同参数是另一条缓存。
        assertEquals(2, catalog.hotSongs(0, 20).size)
        assertEquals(2, pageRequests())
    }

    @Test
    fun whenTheComputerDisappears_staleResultsAreServedAndTheBreakerTrips() {
        var now = 1_000_000L
        catalog = SongCatalog(isMainThread = { false }, clock = { now })
        catalog.configure(server.baseUrl)
        assertTrue(catalog.connect())
        assertEquals(2, catalog.hotSongs(0, 10).size)
        // 缓存过期（60 秒）之后电脑关机。
        now += 61_000L
        server.stop()
        val failures = ArrayList<String>()
        catalog.onQueryFailed = { failures.add(it) }
        // 过期缓存顶上，界面上仍是原来的列表；失败只通知一次。
        assertEquals(listOf("晴天", "七里香"), catalog.hotSongs(0, 10).map { it.title })
        assertEquals("连接不到电脑端的点歌服务", failures.single())
        // 熔断窗口内：没缓存过的语句立刻返回空，不再等待网络。
        val started = System.nanoTime()
        assertEquals(0, catalog.singerCount())
        assertTrue((System.nanoTime() - started) / 1_000_000 < 500)
        assertEquals(1, failures.size)
        // 服务不可达不影响「曲库已连接过」的判断；界面仍按曲库模式工作。
        assertTrue(catalog.isAvailable())
        // 熔断窗口（4 秒）过去后会再试一次，并且再次通知界面。
        now += 5_000L
        assertEquals(0, catalog.singerCount())
        assertEquals(2, failures.size)
    }

    @Test
    fun mainThreadNeverWaitsForAnUnconnectedServer() {
        val mainOnly = SongCatalog(isMainThread = { true })
        mainOnly.configure("10.255.255.1") // 不可路由地址：真去连会等到超时
        val started = System.nanoTime()
        assertEquals(0, mainOnly.songCount())
        assertTrue((System.nanoTime() - started) / 1_000_000 < 500)
    }

    @Test
    fun mainThreadIsCappedAtAShortWaitAndThenTheBreakerOpens() {
        val mainOnly = SongCatalog(isMainThread = { true })
        mainOnly.configure(server.baseUrl)
        assertTrue(mainOnly.connect())
        assertEquals(2, mainOnly.hotSongs(0, 10).size)
        // 电脑卡死：连得上但不应答。
        server.hangMillis = 60_000
        val started = System.nanoTime()
        fun elapsed() = (System.nanoTime() - started) / 1_000_000
        // 已缓存的语句根本不碰网络。
        assertEquals(2, mainOnly.hotSongs(0, 10).size)
        assertTrue("cached call took ${elapsed()} ms", elapsed() < 1_000)
        // 没缓存的语句：等满主线程专用的短超时（2.5 秒）后放弃。
        assertTrue(mainOnly.hotSongs(0, 20).isEmpty())
        val firstWait = elapsed()
        assertTrue("first wait was $firstWait ms", firstWait in 2_000..6_000)
        // 熔断打开：之后没缓存的语句立刻返回，不再等。
        assertEquals(0, mainOnly.singerCount())
        assertTrue("breaker call took ${elapsed() - firstWait} ms", elapsed() - firstWait < 500)
        assertTrue(mainOnly.isAvailable())
    }

    @Test
    fun withoutAServerEverythingIsEmpty() {
        assertTrue(catalog.languages().isEmpty())
        assertEquals(0, catalog.songCount())
        assertTrue(catalog.hotSongs(0, 10).isEmpty())
        assertEquals("", catalog.serverUrl())
        assertNull(catalog.serverInfo())
        assertNull(catalog.fileUrl("1001.ts"))
    }
}
