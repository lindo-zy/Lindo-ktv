package com.local.ktv

import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.io.IOException
import java.io.InputStream
import java.net.HttpURLConnection
import java.net.URL

/**
 * 局域网点歌服务（电脑端 `lan-server`）的 HTTP 客户端。
 *
 * 只用 `HttpURLConnection` + `org.json`，不碰任何 Android UI，所以可以直接在 JVM 单元测试里
 * 对着假服务端跑（`LanServerClientTest`）。协议与电脑端 `lan_server/httpd.py` 一一对应：
 *
 * | 方法 | 路径 | 用途 |
 * |---|---|---|
 * | GET | `/api/ping` | 握手 + 曲库概况 |
 * | POST | `/api/catalog/query` | 只读 SQL（电视端原样复用自己的曲库语句） |
 * | GET | `/api/songs/{文件名}` | 歌曲在电脑上的状态 |
 * | POST | `/api/songs/{文件名}/prepare` | 没有就排队下载 |
 * | POST | `/api/songs/{文件名}/cancel` | 不再需要时取消 |
 * | GET | `/files/{文件名}` | 歌曲文件本体（支持 Range） |
 */
class LanServerClient @JvmOverloads constructor(
    @JvmField val baseUrl: String,
    @JvmField val connectTimeoutMs: Int = CONNECT_TIMEOUT_MS,
    @JvmField val readTimeoutMs: Int = READ_TIMEOUT_MS,
) {
    /** 服务不可用 / 返回错误。[code] 是 `NETWORK`、`BAD_SQL`、`BAD_FILE_NAME` 等稳定标识。 */
    class LanServerException(@JvmField val code: String, message: String, @JvmField val httpStatus: Int) :
        IOException(message) {
        val isNetwork: Boolean get() = code == CODE_NETWORK
    }

    class ServerInfo(json: JSONObject) {
        @JvmField val name: String = json.optString("name")
        @JvmField val version: String = json.optString("version")
        @JvmField val port: Int = json.optInt("port", DEFAULT_PORT)
        /** 电脑自己各网卡的地址（越像真实局域网的越靠前）。 */
        @JvmField val addresses: List<String> = strings(json.optJSONArray("addresses"))
        @JvmField val catalogAvailable: Boolean = json.optJSONObject("catalog")?.optBoolean("available", false) == true
        /** 曲库歌曲数；曲库不可用时为 -1。 */
        @JvmField val songs: Int = json.optJSONObject("catalog")?.let { if (it.has("songs") && !it.isNull("songs")) it.optInt("songs") else -1 } ?: -1
        @JvmField val singers: Int = json.optJSONObject("catalog")?.let { if (it.has("singers") && !it.isNull("singers")) it.optInt("singers") else -1 } ?: -1
        @JvmField val catalogPath: String = json.optJSONObject("catalog")?.optString("path") ?: ""
        @JvmField val catalogError: String = json.optJSONObject("catalog")?.optString("error") ?: ""
        @JvmField val songsCached: Int = json.optInt("songs_cached")
        /** 正在下载的歌曲文件名。 */
        @JvmField val downloading: List<String> = strings(json.optJSONArray("downloading"))

        /** 给人看的一句话，例如「曲库 710978 首」。 */
        fun summary(): String = if (catalogAvailable && songs >= 0) "曲库 $songs 首" else "曲库不可用"
    }

    class QueryResult(@JvmField val columns: Array<String>, @JvmField val rows: List<Array<Any?>>)

    class SongStatus(json: JSONObject) {
        @JvmField val file: String = json.optString("file")
        /** `missing` / `downloading` / `ready` / `failed`。 */
        @JvmField val status: String = json.optString("status", STATUS_MISSING)
        @JvmField val progress: Int = json.optInt("progress")
        @JvmField val received: Long = json.optLong("received")
        @JvmField val total: Long = json.optLong("total")
        @JvmField val size: Long = json.optLong("size")
        @JvmField val url: String = json.optString("url")
        @JvmField val error: String = json.optString("error")
        /** 取消接口专用：这次调用是否真的取消了一个排队 / 进行中的下载。 */
        @JvmField val cancelled: Boolean = json.optBoolean("cancelled")

        val isReady: Boolean get() = status == STATUS_READY
        val isFailed: Boolean get() = status == STATUS_FAILED
        val isDownloading: Boolean get() = status == STATUS_DOWNLOADING

        fun progressPercent(): Int = if (isReady) 100 else progress
    }

    // ── 曲库 ──────────────────────────────────────────────────────────────

    fun ping(): ServerInfo = ServerInfo(call("GET", "/api/ping", null))

    fun query(sql: String, args: Array<out String?>?): QueryResult {
        val payload = JSONObject().put("sql", sql)
        val array = JSONArray()
        args?.forEach { array.put(it ?: JSONObject.NULL) }
        payload.put("args", array)
        val json = call("POST", "/api/catalog/query", payload)
        val columnsJson = json.optJSONArray("columns") ?: JSONArray()
        val rowsJson = json.optJSONArray("rows") ?: JSONArray()
        val columns = Array(columnsJson.length()) { columnsJson.optString(it) }
        val rows = ArrayList<Array<Any?>>(rowsJson.length())
        for (index in 0 until rowsJson.length()) {
            val row = rowsJson.getJSONArray(index)
            val cells = arrayOfNulls<Any>(row.length())
            for (column in 0 until row.length()) cells[column] = if (row.isNull(column)) null else row.get(column)
            rows.add(cells)
        }
        return QueryResult(columns, rows)
    }

    // ── 歌曲 ──────────────────────────────────────────────────────────────

    fun songStatus(name: String): SongStatus = SongStatus(call("GET", songPath(name), null))

    /** 让电脑端准备这首歌：已有则直接返回就绪，否则排队下载并立即返回当前状态。 */
    fun prepare(name: String): SongStatus = SongStatus(call("POST", songPath(name) + "/prepare", JSONObject()))

    /** 电视端不再需要（用户删掉了待下载项）；返回取消后的状态。 */
    fun cancel(name: String): SongStatus = SongStatus(call("POST", songPath(name) + "/cancel", JSONObject()))

    fun fileUrl(name: String): String = baseUrl + "/files/" + encodeSegment(name)

    /** 电脑端点歌队列：手机 / 电脑打开 `/pick` 点进来的歌都在这份队列里。 */
    fun queueItems(): List<JSONObject> {
        val json = call("GET", "/api/queue", null)
        val array = json.optJSONArray("items") ?: return emptyList()
        return (0 until array.length()).mapNotNull { index -> array.optJSONObject(index) }
    }

    /** 播完出队；幂等，重复调用只会返回 removed=false。 */
    fun queueDone(itemId: String) {
        if (itemId.isEmpty()) return
        call("POST", "/api/queue/$itemId/done", JSONObject())
    }

    /** 任意 GET 接口（测试用：验证错误码的传递）。 */
    internal fun getJson(path: String): JSONObject = call("GET", path, null)

    /** 文件名里会有中文和 `+`，拼进 URL 前必须编码，否则播放器/下载器打不开。 */
    private fun encodeSegment(value: String): String =
        java.net.URLEncoder.encode(value, "UTF-8").replace("+", "%20")

    private fun songPath(name: String): String {
        require(validFileName(name)) { "歌曲文件名不合法：$name" }
        return "/api/songs/" + encodeSegment(name)
    }

    // ── HTTP ──────────────────────────────────────────────────────────────

    private fun call(method: String, path: String, body: JSONObject?): JSONObject {
        var connection: HttpURLConnection? = null
        var failed = true
        try {
            connection = (URL(baseUrl + path).openConnection() as HttpURLConnection).apply {
                requestMethod = method
                connectTimeout = connectTimeoutMs
                readTimeout = readTimeoutMs
                // 局域网服务不该跳转；关掉跳转，避免被带到别的主机。
                instanceFollowRedirects = false
                useCaches = false
                setRequestProperty("Accept", "application/json")
            }
            if (body != null) {
                val payload = body.toString().toByteArray(Charsets.UTF_8)
                connection.doOutput = true
                connection.setFixedLengthStreamingMode(payload.size)
                connection.setRequestProperty("Content-Type", "application/json; charset=utf-8")
                connection.outputStream.use { it.write(payload) }
            }
            val status = connection.responseCode
            val stream = if (status in 200..299) {
                connection.inputStream
            } else {
                // 出错时读 errorStream；服务端正常都会带一段 JSON 说明原因。
                connection.errorStream ?: throw LanServerException("HTTP_$status", "HTTP $status", status)
            }
            val text = readBody(stream)
            val json = runCatching { JSONObject(text) }.getOrNull()
            if (status !in 200..299) {
                throw LanServerException(
                    json?.optString("code")?.takeIf(String::isNotEmpty) ?: "HTTP_$status",
                    json?.optString("error")?.takeIf(String::isNotEmpty) ?: "HTTP $status",
                    status,
                )
            }
            if (json == null) {
                throw LanServerException(CODE_BAD_RESPONSE, "服务返回的内容不是 JSON（HTTP $status）", status)
            }
            if (json.has("ok") && !json.isNull("ok") && !json.optBoolean("ok", true)) {
                throw LanServerException(
                    json.optString("code").takeIf(String::isNotEmpty) ?: CODE_BAD_RESPONSE,
                    json.optString("error").takeIf(String::isNotEmpty) ?: "服务返回了错误",
                    status,
                )
            }
            failed = false
            return json
        } catch (error: LanServerException) {
            throw error
        } catch (error: IOException) {
            throw LanServerException(CODE_NETWORK, error.message ?: error.javaClass.simpleName, 0)
        } finally {
            // 读完整响应后不调用 disconnect()，底层连接才能被 keep-alive 复用；只有出错才断开。
            if (failed) connection?.disconnect()
        }
    }

    private fun readBody(stream: InputStream): String {
        stream.use { input ->
            val buffer = ByteArray(16 * 1024)
            val out = ByteArrayOutputStream()
            while (true) {
                val read = input.read(buffer)
                if (read < 0) break
                if (out.size() + read > MAX_BODY_BYTES) {
                    throw LanServerException(CODE_BAD_RESPONSE, "服务返回的内容过大", 0)
                }
                out.write(buffer, 0, read)
            }
            val bytes = out.toByteArray()
            return String(bytes, 0, bytes.size, Charsets.UTF_8)
        }
    }

    companion object {
        const val DEFAULT_PORT = 8787
        /** 发现探测包：UDP 广播这段字节，服务端会单播应答。 */
        const val PROBE = "ktv-lan-discover"
        const val REPLY_TYPE = "ktv-lan-server"

        const val STATUS_MISSING = "missing"
        const val STATUS_DOWNLOADING = "downloading"
        const val STATUS_READY = "ready"
        const val STATUS_FAILED = "failed"

        const val CODE_NETWORK = "NETWORK"
        /** 还没配置 / 还没连上电脑端服务的地址。 */
        const val CODE_NOT_CONFIGURED = "NOT_CONFIGURED"
        const val CODE_BAD_RESPONSE = "BAD_RESPONSE"
        const val CODE_BAD_SQL = "BAD_SQL"
        const val CODE_BAD_FILE_NAME = "BAD_FILE_NAME"

        private const val CONNECT_TIMEOUT_MS = 3_000
        private const val READ_TIMEOUT_MS = 30_000
        private const val MAX_BODY_BYTES = 24 * 1024 * 1024
        // 共享里有「歌手+歌名.mp4」这类中文名，不能用 ASCII 白名单；
        // 与电脑端 songstore.valid_name 保持一致：拦路径分隔符、非法字符与路径穿越。
        private val INVALID_NAME_CHARS = charArrayOf('/', '\\', ':', '*', '?', '"', '<', '>', '|')

        /** 把用户输入整理成 `http://ip:port`；不是「IPv4 或 localhost + 可选端口」时返回 null。 */
        @JvmStatic
        fun normalizeBaseUrl(raw: String?): String? {
            val text = raw?.trim().orEmpty()
            if (text.isEmpty()) return null
            var value = text.lowercase()
            if (value.contains("://")) {
                // 局域网服务只提供明文 HTTP。
                if (!value.startsWith("http://")) return null
            } else {
                value = "http://$value"
            }
            val rest = value.substring("http://".length).trimEnd('/')
            if (rest.isEmpty() || rest.contains('/') || rest.contains('?') || rest.contains('@') || rest.contains(' ')) return null
            val host: String
            val portText: String?
            val colon = rest.lastIndexOf(':')
            if (colon >= 0) {
                host = rest.substring(0, colon)
                portText = rest.substring(colon + 1)
            } else {
                host = rest
                portText = null
            }
            if (!isIPv4(host) && host != "localhost") return null
            val port = if (portText == null) DEFAULT_PORT else portText.toIntOrNull() ?: return null
            if (port !in 1..65535) return null
            return "http://$host:$port"
        }

        /** 从地址里取出用于显示的主机部分（`http://192.168.1.5:8787` → `192.168.1.5:8787`）。 */
        @JvmStatic
        fun displayHost(baseUrl: String): String = baseUrl.removePrefix("http://")

        @JvmStatic
        fun isIPv4(text: String): Boolean {
            val parts = text.split('.')
            if (parts.size != 4) return false
            return parts.all { part ->
                part.isNotEmpty() && part.length <= 3 && part.all(Char::isDigit) && (part.toIntOrNull() ?: 999) <= 255
            }
        }

        /** 与电脑端 `songstore.valid_name` 保持一致：单段名字、允许中文，拦路径穿越。 */
        @JvmStatic
        fun validFileName(name: String?): Boolean {
            val value = name ?: return false
            if (value.isEmpty() || value.length > 200) return false
            if (".." in value || value.startsWith(".")) return false
            if (value.any { it in INVALID_NAME_CHARS || it.code < 0x20 }) return false
            val dot = value.lastIndexOf('.')
            if (dot <= 0 || dot == value.length - 1) return false
            val extension = value.length - dot - 1
            return extension in 1..8
        }

        private fun strings(array: JSONArray?): List<String> {
            if (array == null) return emptyList()
            return List(array.length()) { array.optString(it) }
        }
    }
}
