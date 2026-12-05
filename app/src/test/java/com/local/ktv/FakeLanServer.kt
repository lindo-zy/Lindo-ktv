package com.local.ktv

import org.json.JSONArray
import org.json.JSONObject

/**
 * 假的电脑端点歌服务：按 `lan-server` 的接口应答，行为由测试脚本控制。
 * 协议以 `lan-server/lan_server/httpd.py` 为准 —— 改协议时两边要一起改。
 */
class FakeLanServer {
    class Recorded(
        @JvmField val method: String,
        @JvmField val path: String,
        @JvmField val body: JSONObject?,
        /** 请求头（名字已转小写）。 */
        @JvmField val headers: Map<String, String>,
    ) {
        fun header(name: String): String? = headers[name.lowercase()]
    }

    private val server = TinyHttpServer({ exchange -> handle(exchange) }, name = "fake-lan")
    val port: Int get() = server.port
    val baseUrl: String get() = "http://127.0.0.1:$port"
    val requests = java.util.concurrent.CopyOnWriteArrayList<Recorded>()

    @Volatile var songs = 710978
    @Volatile var catalogAvailable = true
    @Volatile var catalogError = ""
    /** 应答前先睡这么久（模拟电脑卡死）。 */
    @Volatile var hangMillis: Long = 0
    /** 打印每个请求（排查用）。 */
    @Volatile var debug: Boolean = false

    /** SQL 关键字 → (列名, 行)。请求的 SQL 包含该关键字就用它应答，否则回 400 BAD_SQL。 */
    val answers = java.util.concurrent.ConcurrentHashMap<String, Pair<Array<String>, List<Array<Any?>>>>()

    /** 文件名 → 歌曲状态；没登记的一律按 missing 应答。 */
    val songStatus = java.util.concurrent.ConcurrentHashMap<String, JSONObject>()
    val prepared = java.util.concurrent.CopyOnWriteArrayList<String>()
    val cancelled = java.util.concurrent.CopyOnWriteArrayList<String>()

    fun start() {
        server.start(0, "127.0.0.1")
    }

    fun stop() {
        server.stop()
    }

    fun setStatus(name: String, status: String, progress: Int = 0, error: String = "", size: Long = 0) {
        songStatus[name] = JSONObject().put("file", name).put("status", status).put("progress", progress)
            .put("received", 0).put("total", 0).put("size", size).put("url", "/files/$name").put("error", error)
    }

    fun answer(keyword: String, columns: Array<String>, vararg rows: Array<Any?>) {
        answers[keyword] = columns to rows.toList()
    }

    fun requestsTo(path: String): List<Recorded> = requests.filter { it.path == path }

    private fun statusOf(name: String): String =
        songStatus[name]?.optString("status") ?: LanServerClient.STATUS_MISSING

    private fun songJson(name: String): JSONObject =
        JSONObject(songStatus[name]?.toString() ?: "{}").put("ok", true).put("file", name).put("status", statusOf(name))

    private fun info(): JSONObject = JSONObject().put("ok", true).put("name", "TESTPC").put("version", "1.0.0")
        .put("port", port).put("addresses", JSONArray(listOf("192.0.2.10")))
        .put(
            "catalog",
            JSONObject().put("available", catalogAvailable).put("path", "C:\\muse.db")
                .put("songs", if (catalogAvailable) songs else JSONObject.NULL)
                .put("singers", if (catalogAvailable) 138616 else JSONObject.NULL)
                .put("error", catalogError),
        )
        .put("songs_cached", songStatus.count { it.value.optString("status") == LanServerClient.STATUS_READY })
        .put("downloading", JSONArray())

    private fun handle(exchange: TinyHttpServer.Request): TinyHttpServer.Response {
        val bodyText = String(exchange.body, Charsets.UTF_8)
        val body = bodyText.takeIf(String::isNotEmpty)?.let { runCatching { JSONObject(it) }.getOrNull() }
        val path = exchange.path
        requests.add(Recorded(exchange.method, path, body, exchange.headers))
        var status = 200
        val reply: JSONObject = when {
            path == "/api/ping" -> info()

            path == "/api/catalog/query" -> {
                val sql = body?.optString("sql").orEmpty()
                val hit = answers.entries.firstOrNull { sql.contains(it.key) }
                if (hit == null) {
                    status = 400
                    JSONObject().put("ok", false).put("code", "BAD_SQL").put("error", "no such table in: $sql")
                } else {
                    val rows = JSONArray()
                    hit.value.second.forEach { row -> rows.put(JSONArray(row.toList())) }
                    JSONObject().put("ok", true).put("columns", JSONArray(hit.value.first.toList())).put("rows", rows)
                }
            }

            path.startsWith("/api/songs/") -> {
                val rest = path.removePrefix("/api/songs/")
                val name = rest.substringBefore('/')
                when {
                    rest.endsWith("/prepare") -> {
                        prepared.add(name)
                        status = if (statusOf(name) == LanServerClient.STATUS_READY) 200 else 202
                        songJson(name)
                    }
                    rest.endsWith("/cancel") -> {
                        cancelled.add(name)
                        songJson(name).put("cancelled", true)
                    }
                    else -> songJson(name)
                }
            }

            else -> {
                status = 404
                JSONObject().put("ok", false).put("code", "NOT_FOUND").put("error", "接口不存在")
            }
        }
        if (hangMillis > 0) Thread.sleep(hangMillis)
        if (debug) println("FAKE ${exchange.method} $path body=$bodyText -> $status ${reply.toString().take(160)}")
        return TinyHttpServer.Response.json(status, reply.toString())
    }
}
