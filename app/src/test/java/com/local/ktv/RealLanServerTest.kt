package com.local.ktv

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Test

/**
 * 对着**真实的**电脑端服务（`lan-server`，带真实 muse.db）跑电视端客户端。
 *
 * 默认跳过。本地联调时先启动服务，再把地址传进来：
 * ```
 * lan-server $ python lan_server.py --port 18787 --songs <临时目录>
 * repo       $ ./gradlew :app:testDebugUnitTest -Dktv.lan.server=http://127.0.0.1:18787 \
 *                --tests "com.local.ktv.RealLanServerTest"
 * ```
 */
class RealLanServerTest {
    private fun realServer(): String? = System.getProperty("ktv.lan.server")?.takeIf(String::isNotBlank)

    @Test
    fun televisionClientTalksToTheRealPythonServer() {
        val url = realServer()
        assumeTrue("set -Dktv.lan.server=http://ip:port to run against lan-server", url != null)
        val client = LanServerClient(url!!)
        val catalog = SongCatalog(isMainThread = { false })
        catalog.configure(url)

        // 握手：真实曲库的规模。
        val info = client.ping()
        assertTrue(info.catalogAvailable)
        println("server=${info.name} version=${info.version} songs=${info.songs} singers=${info.singers}")
        assertTrue("songs=${info.songs}", info.songs > 700_000)
        assertTrue(info.singers > 100_000)
        assertTrue(catalog.connect())

        // 语种 / 热门 / 拼音 / 中文 / 歌手 / 排行：都是电视端实际会发的语句。
        val languages = catalog.languages()
        println("languages=$languages")
        assertTrue(languages.contains("国语"))
        val hot = catalog.hotSongs(0, 10)
        println("hot[0]=${hot[0].title} - ${hot[0].singer} (${hot[0].filename})")
        assertEquals(10, hot.size)
        assertTrue(hot.all { it.title!!.isNotEmpty() && it.filename!!.endsWith(".ts") })
        assertTrue(hot.all { it.singer != "未知歌手" })
        assertEquals(info.songs, catalog.songCount())

        val pinyin = catalog.searchSongs("QLX", 0, 10)
        println("pinyin QLX → ${pinyin.map { it.title }}")
        assertTrue(pinyin.isNotEmpty())
        assertTrue(pinyin[0].pinyin!!.uppercase().startsWith("QLX"))

        val chinese = catalog.searchSongs("朋友", 0, 10)
        println("朋友 → ${chinese.take(3).map { it.title }} count=${catalog.searchSongCount("朋友")}")
        assertEquals(10, chinese.size)
        assertTrue(catalog.searchSongCount("朋友") > 10)

        val bySinger = catalog.searchSongsBySingerKeyword("周杰伦", 0, 10)
        println("周杰伦 → ${bySinger.take(3).map { it.title }}")
        assertTrue(bySinger.isNotEmpty())
        assertTrue(bySinger[0].singer!!.contains("周杰伦"))

        val ranks = catalog.rankPlaylists()
        println("rank playlists=${ranks.map { it[1] }}")
        assertTrue(ranks.isNotEmpty())
        val rankSongs = catalog.rankSongs(ranks[0][0]!!, 0, 10)
        assertEquals(10, rankSongs.size)

        val singers = catalog.singers(null, null, 0, 20)
        println("singers=${singers.take(5).map { it[1] }}")
        assertEquals(20, singers.size)

        // U 盘 / SMB 上的文件对回曲库条目：一批 400 个文件名。
        val names = catalog.hotSongs(0, 400).map { it.filename!! }
        val matched = catalog.songsByFilenames(names)
        assertEquals(400, matched.size)

        // 歌曲：曲库里有、电脑上还没有。
        val status = client.songStatus(names[0])
        println("status of ${names[0]} on the computer: ${status.status}")
        assertTrue(listOf("missing", "ready", "failed").contains(status.status))
        if (status.isReady) assertEquals(client.fileUrl(names[0]), client.baseUrl + status.url)
    }
}
