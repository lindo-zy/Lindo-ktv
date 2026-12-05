package com.local.ktv

import org.junit.After
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Assume.assumeTrue
import org.junit.Before
import org.junit.Test
import java.io.ByteArrayOutputStream
import java.io.File
import java.net.HttpURLConnection
import java.net.URL
import java.nio.charset.StandardCharsets
import java.nio.file.Files

/**
 * SMB 歌曲来源（扫描索引 + 回环代理）对着测试服务器（`app/src/test/smb/smb_test_server.py`）跑。
 *
 * 默认跳过，用法同 [SmbClientTest]：
 * ```
 * ./gradlew :app:testDebugUnitTest -Dktv.smb.test=127.0.0.1 --tests "com.local.ktv.SmbSongSourceTest"
 * ```
 * 共享内容见 `smb_fixture.py`：根目录与子目录里散着几首「曲库命名」（编号.ts / 编号.mp3）的歌，
 * 另有 700 个非曲库命名的文件（不应进索引）。
 */
class SmbSongSourceTest {
    private val sources = ArrayList<SmbSongSource>()
    private val servers = ArrayList<TinyHttpServer>()
    private var tempDir: File? = null

    @Before
    fun setUp() {
        tempDir = Files.createTempDirectory("ktv-smb-source").toFile()
    }

    @After
    fun tearDown() {
        sources.forEach { runCatching { it.close() } }
        servers.forEach { runCatching { it.stop() } }
        tempDir?.deleteRecursively()
    }

    private fun assumeHost(): String {
        val host = System.getProperty("ktv.smb.test")?.takeIf(String::isNotBlank)
        assumeTrue("set -Dktv.smb.test=<host> to run against app/src/test/smb/smb_test_server.py", host != null)
        return host!!
    }

    private fun source(): SmbSongSource = SmbSongSource().also { sources.add(it) }

    private fun await(timeoutMs: Long = 20_000, condition: () -> Boolean) {
        val deadline = System.currentTimeMillis() + timeoutMs
        while (System.currentTimeMillis() < deadline) {
            if (condition()) return
            Thread.sleep(10)
        }
        fail("condition not met within ${timeoutMs}ms")
    }

    private data class Reply(val status: Int, val headers: HttpURLConnection, val body: ByteArray) {
        fun header(name: String): String? = headers.getHeaderField(name)
    }

    private fun http(method: String, url: String, range: String? = null): Reply {
        val connection = URL(url).openConnection() as HttpURLConnection
        connection.connectTimeout = 5_000
        connection.readTimeout = 20_000
        connection.requestMethod = method
        range?.let { connection.setRequestProperty("Range", it) }
        val status = connection.responseCode
        val stream = if (status >= 400) connection.errorStream else connection.inputStream
        val body = stream?.use { input -> ByteArrayOutputStream().also { input.copyTo(it) }.toByteArray() } ?: ByteArray(0)
        return Reply(status, connection, body)
    }

    /** 配置 → 起代理 → 扫描，直到就绪。 */
    private fun readySource(host: String, port: Int, path: String = ""): SmbSongSource {
        val source = source()
        source.configure(SmbSongSource.Config(host, port, "SONGS", "ktv", "secret123", path = path))
        assertTrue(source.startProxy(0) > 0)
        assertTrue(source.connectAndScan())
        await { source.state != SmbSongSource.State.CONNECTING && source.state != SmbSongSource.State.SCANNING }
        assertEquals("summary=${source.summary()}", SmbSongSource.State.READY, source.state)
        return source
    }

    @Test
    fun scansCatalogNamedFilesAndServesThemOverHttp() = withShare(port = 14453)

    @Test
    fun sameThroughSmb3SigningServer() = withShare(port = 14450)

    private fun withShare(port: Int) {
        val host = assumeHost()
        val source = source()
        val states = java.util.Collections.synchronizedList(ArrayList<String>())
        source.onStateChanged = { states.add(source.state.name) }
        assertTrue(source.configure(SmbSongSource.Config(host, port, "SONGS", "ktv", "secret123")))
        assertNull("没扫描前不该给地址", source.urlFor("1000001.ts"))
        assertTrue(source.startProxy(0) > 0)

        assertTrue(source.connectAndScan())
        await { source.state == SmbSongSource.State.READY || source.state == SmbSongSource.State.FAILED }
        assertEquals(source.summary(), SmbSongSource.State.READY, source.state)
        assertTrue("callbacks: $states", states.containsAll(listOf("CONNECTING", "SCANNING", "READY")))
        assertTrue(source.summary(), source.summary().contains("4 首歌曲"))

        // 只认曲库命名（编号.ts / 编号.mp3），大小写不敏感，子目录里也算；重名只留最先扫到的那份
        assertEquals("1000001.ts", source.pathFor("1000001.ts"))
        assertEquals("1000001.ts", source.pathFor("1000001.TS"))
        assertEquals("2000002.mp3", source.pathFor("2000002.mp3"))
        assertEquals("ktv/1000003.ts", source.pathFor("1000003.ts"))
        assertEquals("ktv/2000004.MP3", source.pathFor("2000004.mp3"))
        assertNull("非曲库命名的文件不进索引", source.pathFor("hello.ts"))
        assertNull("many/ 里的文件名不是纯编号", source.pathFor("f000001.ts"))
        assertEquals(4, source.songCount)
        assertNull(source.urlFor(null))
        assertNull(source.urlFor(""))

        // 整文件
        val whole = http("GET", source.urlFor("1000001.ts")!!)
        assertEquals(200, whole.status)
        assertEquals("bytes", whole.header("Accept-Ranges"))
        assertEquals(30_000L, whole.headers.contentLengthLong)
        assertArrayEquals(pattern(30_000, 101), whole.body)

        // 区间、后缀区间、开口区间、越界区间
        val partial = http("GET", source.urlFor("1000001.ts")!!, "bytes=1000-1999")
        assertEquals(206, partial.status)
        assertEquals("bytes 1000-1999/30000", partial.header("Content-Range"))
        assertEquals(1000L, partial.headers.contentLengthLong)
        assertArrayEquals(pattern(30_000, 101).copyOfRange(1000, 2000), partial.body)
        val suffix = http("GET", source.urlFor("1000001.ts")!!, "bytes=-10")
        assertEquals(206, suffix.status)
        assertEquals("bytes 29990-29999/30000", suffix.header("Content-Range"))
        assertArrayEquals(pattern(30_000, 101).copyOfRange(29_990, 30_000), suffix.body)
        val openEnded = http("GET", source.urlFor("1000001.ts")!!, "bytes=29995-")
        assertEquals(206, openEnded.status)
        assertArrayEquals(pattern(30_000, 101).copyOfRange(29_995, 30_000), openEnded.body)
        val beyondEnd = http("GET", source.urlFor("1000001.ts")!!, "bytes=10-99999999")
        assertEquals("end 会被截到文件末尾", 29_990L, beyondEnd.headers.contentLengthLong)
        val unsatisfiable = http("GET", source.urlFor("1000001.ts")!!, "bytes=99999999-")
        assertEquals(416, unsatisfiable.status)
        assertEquals("bytes */30000", unsatisfiable.header("Content-Range"))
        val head = http("HEAD", source.urlFor("1000001.ts")!!)
        assertEquals(200, head.status)
        assertEquals(0, head.body.size)

        // 断点续传：先拿前一段，再从断点取剩下的，拼起来就是整个文件
        val song = pattern(12_000, 103)
        val url = source.urlFor("1000003.ts")!!
        assertArrayEquals(song.copyOfRange(0, 10_000), http("GET", url, "bytes=0-9999").body)
        assertArrayEquals(song.copyOfRange(10_000, 12_000), http("GET", url, "bytes=10000-").body)

        // 口令不对 / 方法不对 / 文件不存在
        assertEquals(404, http("GET", url.replace("/smb/", "/smb/x")).status)
        assertEquals(405, http("POST", url).status)
        val missing = http("GET", source.proxy.url("nope/9.ts"))
        assertEquals(503, missing.status)
        assertTrue(String(missing.body, StandardCharsets.UTF_8).contains("SMB_UNAVAILABLE"))

        // 路径里有空格、加号、百分号、中文也能原样往返
        for (path in listOf("a b/100.ts", "A+B/100.ts", "周杰伦/稻香.ts", "50%/100.ts")) {
            assertEquals(path, source.proxy.pathOf(source.proxy.url(path)))
        }
        assertNull(source.proxy.pathOf("http://127.0.0.1:1/smb/other/100.ts"))

        source.close()
        assertFalse(source.proxy.isRunning)
    }

    @Test
    fun wrongPasswordFailsWithPlainMessage() {
        val host = assumeHost()
        val source = source()
        source.configure(SmbSongSource.Config(host, 14453, "SONGS", "ktv", "wrong"))
        source.startProxy(0)
        assertTrue(source.connectAndScan())
        await { source.state == SmbSongSource.State.FAILED }
        assertTrue(source.lastError, source.lastError.contains("用户名或密码不对"))
        assertTrue(source.summary(), source.summary().startsWith("连接失败"))
        assertNull(source.urlFor("1000001.ts"))
    }

    @Test
    fun nothingListeningFails() {
        val source = source()
        source.configure(SmbSongSource.Config("127.0.0.1", 14499, "SONGS"))
        assertTrue(source.connectAndScan())
        await { source.state == SmbSongSource.State.FAILED }
        assertTrue(source.lastError, source.lastError.contains("连不上"))
    }

    @Test
    fun missingFolderAndMissingShareFail() {
        val host = assumeHost()
        val missingFolder = source()
        missingFolder.configure(SmbSongSource.Config(host, 14453, "SONGS", "ktv", "secret123", path = "no-such-dir"))
        assertTrue(missingFolder.connectAndScan())
        await { missingFolder.state == SmbSongSource.State.FAILED }
        assertTrue(missingFolder.lastError, missingFolder.lastError.contains("不存在"))

        val missingShare = source()
        missingShare.configure(SmbSongSource.Config(host, 14453, "NOPE", "ktv", "secret123"))
        assertTrue(missingShare.connectAndScan())
        await { missingShare.state == SmbSongSource.State.FAILED }
        assertTrue(missingShare.lastError, missingShare.lastError.contains("共享"))
    }

    @Test
    fun scansOnlyTheConfiguredFolder() {
        val host = assumeHost()
        val source = readySource(host, 14453, path = "ktv")
        // ktv/ 下：1000003.ts、2000004.MP3、sub/1000001.ts；根目录的不算
        assertEquals(3, source.songCount)
        assertEquals("ktv/sub/1000001.ts", source.pathFor("1000001.ts"))
        assertEquals("ktv/2000004.MP3", source.pathFor("2000004.mp3"))
        assertNull(source.pathFor("2000002.mp3"))
        assertArrayEquals(pattern(7_000, 105), http("GET", source.urlFor("1000001.ts")!!).body)
    }

    @Test
    fun rescanWhileBusyIsQueuedNotDropped() {
        val host = assumeHost()
        val source = source()
        val states = java.util.Collections.synchronizedList(ArrayList<String>())
        source.onStateChanged = { states.add(source.state.name) }
        source.configure(SmbSongSource.Config(host, 14453, "SONGS", "ktv", "secret123"))
        source.startProxy(0)
        assertTrue(source.connectAndScan())
        // 紧接着再点一次：不并发，等当前这轮结束后自动再扫一遍
        source.connectAndScan()
        await(30_000) { synchronized(states) { states.count { it == "READY" } >= 2 } }
        assertEquals(SmbSongSource.State.READY, source.state)
        assertEquals(4, source.songCount)
    }

    @Test
    fun reconfiguringResetsTheIndex() {
        val host = assumeHost()
        val source = readySource(host, 14453)
        assertEquals(4, source.songCount)
        assertTrue(source.configure(SmbSongSource.Config(host, 14453, "SONGS", "ktv", "secret123", path = "ktv")))
        assertEquals(0, source.songCount)
        assertNull(source.urlFor("2000002.mp3"))
        assertEquals(SmbSongSource.State.IDLE, source.state)
        // 一样的参数再保存一次：不算变化，索引不动
        assertFalse(source.configure(SmbSongSource.Config(host, 14453, "SONGS", "ktv", "secret123", path = "ktv")))
        // 传 null = 停用
        assertTrue(source.configure(null))
        assertFalse(source.isConfigured)
        assertFalse(source.connectAndScan())
        assertEquals("未配置", source.summary())
    }

    @Test
    fun blankConfigIsDisabled() {
        val source = source()
        assertFalse(source.configure(SmbSongSource.Config("", share = "SONGS")))
        assertFalse(source.configure(SmbSongSource.Config("nas", share = "  ")))
        assertFalse(source.isConfigured)
        assertNull(source.urlFor("1000001.ts"))
    }

    @Test
    fun proxyPortMovesForwardWhenTaken() {
        val blocker = TinyHttpServer({ TinyHttpServer.Response.json(200, "{}") }, "ktv-port-probe").also { servers.add(it) }
        val base = SmbStreamProxy.DEFAULT_PORT + 100
        val taken = blocker.start(base, "127.0.0.1")
        val source = source()
        val moved = source.startProxy(base)
        assertTrue("$moved should follow $taken", moved in (taken + 1)..(taken + 9))
        // 已经起了再起一次：还是同一个端口
        assertEquals(moved, source.startProxy(base))
    }

    @Test
    fun usbIndexKeepsOnlyCatalogNamedFiles() {
        val dir = tempDir!!
        val names = listOf("1234567.ts", "7654321.MP3", "周杰伦+稻香.ts", "abcdef.ts", "123.ts.bak", "1234567 .ts", "100.mp3")
        val paths = names.mapIndexed { index, name -> File(dir, name).also { it.writeBytes(ByteArray(100 + index)) }.absolutePath }
        val sources = SongSources()
        sources.indexUsb(paths.map { Song.local(it, File(it).name) })
        assertEquals(3, sources.usbCount)
        assertEquals(File(dir, "1234567.ts").absolutePath, sources.usbFile("1234567.ts")!!.absolutePath)
        assertEquals(File(dir, "1234567.ts").absolutePath, sources.usbFile("1234567.TS", minSizeBytes = 50)!!.absolutePath)
        // 查找时大小写不敏感，返回的是磁盘上原样的大小写
        assertEquals(File(dir, "7654321.MP3").absolutePath, sources.usbFile("7654321.mp3")!!.absolutePath)
        assertEquals(File(dir, "100.mp3").absolutePath, sources.usbFile("100.MP3")!!.absolutePath)
        assertNull("太小的不算", sources.usbFile("1234567.ts", minSizeBytes = 6L * 1024 * 1024))
        File(dir, "7654321.MP3").delete()
        assertNull("拔掉 U 盘后文件不在了", sources.usbFile("7654321.mp3"))
        assertNull(sources.usbFile("周杰伦+稻香.ts"))
        assertNull(sources.usbFile(null))
        sources.clearUsb()
        assertEquals(0, sources.usbCount)
        assertTrue(SongSources.isCatalogFileName("1.ts"))
        assertTrue(SongSources.isCatalogFileName("00123456.mp3"))
        assertFalse(SongSources.isCatalogFileName("1234567.tsx"))
        assertFalse(SongSources.isCatalogFileName("歌手+歌名.ts"))
        assertFalse(SongSources.isCatalogFileName("f000001.ts"))
    }

    @Test
    fun downloadUrlPrefersTheShareAndConfigNeverShowsThePassword() {
        val sources = SongSources()
        assertEquals("http://pc/1.ts", sources.downloadUrl("1.ts") { "http://pc/1.ts" })
        assertNull(sources.downloadUrl("1.ts") { null })
        val config = SmbSongSource.Config("nas", share = "music", user = "ktv", password = "secret123", domain = "HOME")
        assertEquals("nas/music", config.display())
        assertEquals("nas/music", config.toString())
        assertEquals("nas:4450/music/ktv", SmbSongSource.Config("nas", 4450, "music/", path = "/ktv/").display())
        assertFalse(config.display().contains("secret123"))
        assertFalse(config.toString().contains("secret123"))
    }

    @Test
    fun parseAddressAcceptsTheUsualForms() {
        fun parse(text: String) = SmbSongSource.parseAddress(text)?.let { "${it.host}|${it.port}|${it.share}|${it.path}" }
        assertEquals("192.168.31.20|445||", parse("192.168.31.20"))
        assertEquals("192.168.31.20|4450||", parse(" 192.168.31.20:4450 "))
        assertEquals("nas|445|music|ktv/2024", parse("smb://nas/music/ktv/2024/"))
        assertEquals("nas|4455|music|", parse("smb://nas:4455/music"))
        assertEquals("NAS.local|445|music|", parse("smb://NAS.local/music"))
        assertEquals("nas|445|music|a/b", parse("\\\\nas\\music\\a\\b"))
        assertNull(parse(""))
        assertNull(parse("smb://"))
        assertNull(parse("nas:0"))
        assertNull(parse("nas:70000"))
        assertNull(parse("nas:abc"))
        assertNull(parse("a b"))
        assertNull(parse(":445"))
    }

    @Test
    fun retryBacksOffAfterAFailure() {
        val source = source()
        source.configure(SmbSongSource.Config("127.0.0.1", 14499, "SONGS"))
        assertTrue("从没试过：可以试", source.shouldRetry(1_000_000))
        source.connectAndScan()
        await { source.state == SmbSongSource.State.FAILED }
        assertTrue("刚失败：先不重试", source.lastFailureMillis > 0)
        assertFalse(source.shouldRetry(source.lastFailureMillis + 1_000))
        assertTrue(source.shouldRetry(source.lastFailureMillis + SmbSongSource.RETRY_INTERVAL_MS))
        // 同一个原因再失败一次：日志不重复记
        val logs = ArrayList<String>()
        source.logSink = { _, message -> logs.add(message) }
        source.connectAndScan()
        await { source.state == SmbSongSource.State.FAILED && !source.isBusy }
        assertTrue("logs=$logs", logs.isEmpty())
    }

    @Test
    fun proxyTokenComesFromTheCallerSoUrlsStayStable() {
        val first = SongSources { "feedface" }
        val second = SongSources { "feedface" }
        val url = first.smb.startProxy(0).let { first.smb.proxy.url("ktv/1000001.ts") }
        assertTrue(url, url.startsWith("http://127.0.0.1:${first.smb.proxy.port}/smb/feedface/"))
        assertEquals("ktv/1000001.ts", second.smb.proxy.pathOf(url))
        // 口令只认自己的
        assertNull(SongSources { "other" }.smb.proxy.pathOf(url))
        first.smb.close()
        second.smb.close()
    }

    /** 与 `smb_fixture.py` 相同的确定性内容。 */
    private fun pattern(size: Int, seed: Int): ByteArray {
        val out = ByteArray((size + 3) / 4 * 4)
        var state = seed
        for (offset in out.indices step 4) {
            state = state * 1103515245 + 12345
            Le.p32(out, offset, state.toLong())
        }
        return out.copyOf(size)
    }
}
