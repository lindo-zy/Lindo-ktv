package com.local.ktv

import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Before
import org.junit.Test
import java.net.ServerSocket

/** 电视端客户端 ↔ 电脑端服务的契约测试（假服务端按 lan-server 的接口应答）。 */
class LanServerClientTest {
    private lateinit var server: FakeLanServer
    private lateinit var client: LanServerClient

    @Before
    fun setUp() {
        server = FakeLanServer()
        server.start()
        client = LanServerClient(server.baseUrl, 2_000, 5_000)
    }

    @After
    fun tearDown() {
        server.stop()
    }

    // ── 地址 ──────────────────────────────────────────────────────────────

    @Test
    fun normalizeBaseUrl_acceptsIpv4WithOptionalPort() {
        assertEquals("http://192.168.31.105:8787", LanServerClient.normalizeBaseUrl("192.168.31.105"))
        assertEquals("http://192.168.1.5:9000", LanServerClient.normalizeBaseUrl("http://192.168.1.5:9000"))
        assertEquals("http://192.168.1.5:9000", LanServerClient.normalizeBaseUrl("  HTTP://192.168.1.5:9000/  "))
        assertEquals("http://localhost:8787", LanServerClient.normalizeBaseUrl("localhost"))
        assertEquals("192.168.1.5:9000", LanServerClient.displayHost("http://192.168.1.5:9000"))
    }

    @Test
    fun normalizeBaseUrl_rejectsAnythingElse() {
        // 服务端只接受 IP / localhost 的 Host；https、域名、路径、账号都不该被接受。
        for (bad in arrayOf("", "   ", "https://192.168.1.5", "nas.local", "192.168.1.5/songs", "192.168.1.5:0",
                "192.168.1.5:70000", "192.168.1.5:abc", "256.1.1.1", "192.168.1", "user@192.168.1.5", "192.168 .1.5")) {
            assertNull(bad, LanServerClient.normalizeBaseUrl(bad))
        }
    }

    @Test
    fun validFileName_matchesTheBackendRule() {
        assertTrue(LanServerClient.validFileName("4100007.ts"))
        assertTrue(LanServerClient.validFileName("a_b-1.mp3"))
        assertTrue(LanServerClient.validFileName("4110418_n336.ts"))
        for (bad in arrayOf(null, "", "../x.ts", "a/b.ts", ".hidden", "dir", "bad name.ts", "x".repeat(200), "x.toolongext")) {
            assertFalse(bad, LanServerClient.validFileName(bad))
        }
    }

    // ── 握手与曲库 ────────────────────────────────────────────────────────

    @Test
    fun ping_parsesCatalogSummary() {
        val info = client.ping()
        assertEquals("TESTPC", info.name)
        assertEquals(server.port, info.port)
        assertEquals(listOf("192.0.2.10"), info.addresses)
        assertTrue(info.catalogAvailable)
        assertEquals(710978, info.songs)
        assertEquals(138616, info.singers)
        assertEquals("曲库 710978 首", info.summary())
        assertEquals("GET", server.requests[0].method)
        assertEquals("/api/ping", server.requests[0].path)
        assertEquals("application/json", server.requests[0].header("Accept"))
    }

    @Test
    fun ping_reportsMissingCatalogOnTheComputer() {
        server.catalogAvailable = false
        server.catalogError = "no such table: songs"
        val info = client.ping()
        assertFalse(info.catalogAvailable)
        assertEquals(-1, info.songs)
        assertEquals("no such table: songs", info.catalogError)
        assertEquals("曲库不可用", info.summary())
    }

    @Test
    fun query_sendsSqlAndArgsAndParsesTypedCells() {
        server.answer("FROM songs", arrayOf("id", "name", "hot_score", "rec_score", "lyrics"),
            arrayOf("a", "晴天", 100, 1.5, null))
        val result = client.query("SELECT id, name FROM songs WHERE name LIKE ? LIMIT ?", arrayOf("%天%", "10"))
        assertEquals(listOf("id", "name", "hot_score", "rec_score", "lyrics"), result.columns.toList())
        assertEquals(1, result.rows.size)
        // 数字按 JSON 里的类型还原（Android 上是小数 Double，桌面 org.json 是 BigDecimal），文本一致即可。
        assertEquals(listOf("a", "晴天", "100", "1.5", null), result.rows[0].map { it?.toString() })
        assertTrue(result.rows[0][2] is Number)
        assertTrue(result.rows[0][3] is Number)
        val request = server.requestsTo("/api/catalog/query").single()
        assertEquals("POST", request.method)
        assertEquals("SELECT id, name FROM songs WHERE name LIKE ? LIMIT ?", request.body!!.getString("sql"))
        assertEquals("%天%", request.body!!.getJSONArray("args").getString(0))
        assertEquals("10", request.body!!.getJSONArray("args").getString(1))
        assertEquals("application/json; charset=utf-8", request.header("Content-Type"))
        assertEquals("application/json", request.header("Accept"))
    }

    @Test
    fun query_passesNullArgumentsAsJsonNull() {
        server.answer("SELECT ?", arrayOf("c"), arrayOf(1))
        client.query("SELECT ?", arrayOf<String?>(null))
        val args = server.requestsTo("/api/catalog/query").single().body!!.getJSONArray("args")
        assertEquals(1, args.length())
        assertTrue(args.isNull(0))
    }

    @Test
    fun badSql_isReportedWithTheServerMessage() {
        try {
            client.query("SELECT nope FROM missing_table", null)
            fail("expected LanServerException")
        } catch (error: LanServerClient.LanServerException) {
            assertEquals(LanServerClient.CODE_BAD_SQL, error.code)
            assertEquals(400, error.httpStatus)
            assertTrue(error.message!!.contains("missing_table"))
            assertFalse(error.isNetwork)
        }
    }

    // ── 歌曲 ──────────────────────────────────────────────────────────────

    @Test
    fun songStatus_reflectsTheComputer() {
        assertEquals(LanServerClient.STATUS_MISSING, client.songStatus("7001.ts").status)
        server.setStatus("7002.ts", LanServerClient.STATUS_DOWNLOADING, 35)
        server.setStatus("7003.ts", LanServerClient.STATUS_READY, 100, size = 50_000_000)
        server.setStatus("7004.ts", LanServerClient.STATUS_FAILED, 0, error = "HTTP 404")
        assertTrue(client.songStatus("7002.ts").isDownloading)
        assertEquals(35, client.songStatus("7002.ts").progressPercent())
        assertTrue(client.songStatus("7003.ts").isReady)
        assertEquals(100, client.songStatus("7003.ts").progressPercent())
        assertEquals(50_000_000L, client.songStatus("7003.ts").size)
        assertEquals("/files/7003.ts", client.songStatus("7003.ts").url)
        assertTrue(client.songStatus("7004.ts").isFailed)
        assertEquals("HTTP 404", client.songStatus("7004.ts").error)
    }

    @Test
    fun prepare_isAPostAndCancelIsRemembered() {
        assertEquals(LanServerClient.STATUS_MISSING, client.prepare("8001.ts").status)
        assertEquals(listOf("8001.ts"), server.prepared)
        val request = server.requestsTo("/api/songs/8001.ts/prepare").single()
        assertEquals("POST", request.method)
        assertEquals(JSONObject().toString(), request.body!!.toString())
        assertTrue(client.cancel("8001.ts").cancelled)
        assertEquals(listOf("8001.ts"), server.cancelled)
    }

    @Test
    fun invalidFileName_isRefusedBeforeAnyRequest() {
        try {
            client.prepare("../secret.ts")
            fail("expected IllegalArgumentException")
        } catch (_: IllegalArgumentException) {
            assertEquals(0, server.requests.size)
        }
    }

    @Test
    fun fileUrl_pointsAtTheFilesRoute() {
        assertEquals(server.baseUrl + "/files/4100007.ts", client.fileUrl("4100007.ts"))
    }

    // ── 故障 ──────────────────────────────────────────────────────────────

    @Test
    fun unknownRouteCarriesTheErrorCode() {
        try {
            client.getJson("/api/nothing")
            fail("expected LanServerException")
        } catch (error: LanServerClient.LanServerException) {
            assertEquals("NOT_FOUND", error.code)
            assertEquals("接口不存在", error.message)
            assertEquals(404, error.httpStatus)
            assertFalse(error.isNetwork)
        }
    }

    @Test
    fun nonJsonBodyIsReportedAsBadResponse() {
        // 一个只会说纯文本的「服务」：握手信息没法解析，应得到 BAD_RESPONSE 而不是崩溃。
        val odd = TinyHttpServer({
            TinyHttpServer.Response(200, mapOf("Content-Type" to "text/plain"), "hello".toByteArray())
        }, name = "odd")
        val port = odd.start(0, "127.0.0.1")
        try {
            LanServerClient("http://127.0.0.1:$port", 2_000, 2_000).ping()
            fail("expected LanServerException")
        } catch (error: LanServerClient.LanServerException) {
            assertEquals(LanServerClient.CODE_BAD_RESPONSE, error.code)
        } finally {
            odd.stop()
        }
    }

    @Test
    fun unreachableServer_isANetworkError() {
        // 先占用再释放一个端口，拿到一个确定没人监听的地址。
        val port = ServerSocket(0).use { it.localPort }
        val dead = LanServerClient("http://127.0.0.1:$port", 500, 500)
        try {
            dead.ping()
            fail("expected LanServerException")
        } catch (error: LanServerClient.LanServerException) {
            assertEquals(LanServerClient.CODE_NETWORK, error.code)
            assertTrue(error.isNetwork)
            assertEquals("连接不到电脑端的点歌服务", LanSongFetcher.describe(error))
            assertEquals(0, error.httpStatus)
        }
    }

    private fun assertNull(message: String?, value: Any?) = org.junit.Assert.assertNull(message, value)
}
