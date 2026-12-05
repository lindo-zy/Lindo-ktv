package com.local.ktv

import java.io.BufferedInputStream
import java.io.BufferedOutputStream
import java.io.IOException
import java.io.InputStream
import java.net.InetSocketAddress
import java.net.ServerSocket
import java.net.Socket
import java.net.SocketException
import java.util.Locale
import java.util.concurrent.ExecutorService
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicInteger

/**
 * 极简 HTTP/1.1 服务，只用 `java.net`，不依赖任何库（Android 上没有 `com.sun.net.httpserver`）。
 *
 * 用途：
 *  - 局域网点歌的 **SMB 流媒体代理**：把 SMB 共享里的歌曲以支持 Range 的 HTTP 流提供给播放器；
 *  - JVM 单元测试里的假电脑端服务。
 *
 * 支持：keep-alive、按 `Content-Length` 读取请求体、HEAD、流式应答（边读边发，对端断开即停止）。
 * 不支持：分块传输编码、多段 Range、TLS —— 都是用不到的东西。
 */
class TinyHttpServer(
    private val handler: (Request) -> Response,
    private val name: String = "ktv-http",
    /** 单个请求体的上限，超过即断开。 */
    private val maxBodyBytes: Int = 4 * 1024 * 1024,
) {
    class Request(
        @JvmField val method: String,
        /** 路径（不含查询串），已做 URL 解码。 */
        @JvmField val path: String,
        /** 请求头，名字已转小写。 */
        @JvmField val headers: Map<String, String>,
        @JvmField val body: ByteArray,
    ) {
        fun header(name: String): String? = headers[name.lowercase(Locale.ROOT)]

        /**
         * 把 `Range` 头解析成文件里的绝对偏移（含两端）。
         * 返回 [WHOLE_FILE] 表示没有 Range 或看不懂（按整文件处理）；返回 [UNSATISFIABLE] 表示应回 416。
         * 语义与电脑端 `httpd.parse_range` 一致。
         */
        fun resolveRange(fileSize: Long): LongRange {
            val value = header("Range")?.trim().orEmpty()
            if (!value.startsWith("bytes=", ignoreCase = true)) return WHOLE_FILE
            val spec = value.substring("bytes=".length).trim()
            if (spec.isEmpty() || ',' in spec) return WHOLE_FILE
            val dash = spec.indexOf('-')
            if (dash < 0) return WHOLE_FILE
            val startText = spec.substring(0, dash).trim()
            val endText = spec.substring(dash + 1).trim()
            val start: Long
            val end: Long
            try {
                if (startText.isEmpty()) {
                    // 后缀范围：最后 n 个字节。
                    val suffix = java.lang.Long.parseLong(endText)
                    if (suffix <= 0) return UNSATISFIABLE
                    start = (fileSize - suffix).coerceAtLeast(0)
                    end = fileSize - 1
                } else {
                    start = java.lang.Long.parseLong(startText)
                    end = if (endText.isEmpty()) fileSize - 1 else minOf(java.lang.Long.parseLong(endText), fileSize - 1)
                }
            } catch (_: NumberFormatException) {
                return WHOLE_FILE
            }
            if (start < 0 || start > end || start >= fileSize) return UNSATISFIABLE
            return start..end
        }

        companion object {
            /** 没有 Range：整文件。 */
            val WHOLE_FILE: LongRange = 0..Long.MAX_VALUE
            /** 空区间：Range 无法满足，应回 416。 */
            val UNSATISFIABLE: LongRange = LongRange.EMPTY
        }
    }

    class Response(
        @JvmField val status: Int,
        @JvmField val headers: Map<String, String> = emptyMap(),
        @JvmField val body: ByteArray = ByteArray(0),
        /** 流式应答：总共 [streamLength] 字节，边读边发；有它时忽略 [body]。 */
        @JvmField val stream: InputStream? = null,
        @JvmField val streamLength: Long = 0,
    ) {
        companion object {
            fun json(status: Int, text: String): Response = Response(
                status,
                mapOf("Content-Type" to "application/json; charset=utf-8"),
                text.toByteArray(Charsets.UTF_8),
            )
        }
    }

    private val counter = AtomicInteger()
    private val pool: ExecutorService = Executors.newCachedThreadPool { task ->
        Thread(task, "$name-${counter.incrementAndGet()}").apply { isDaemon = true }
    }
    private var server: ServerSocket? = null
    /** 正在服务的连接：stop() 时逐个关掉，否则 keep-alive 的长连接会继续应答。 */
    private val clients = java.util.concurrent.CopyOnWriteArraySet<Socket>()

    /** 实际监听的端口（[start] 传 0 时由系统分配）。 */
    val port: Int get() = server?.localPort ?: 0

    /** 绑定并开始服务；[bind] 为 null 时监听所有网卡。返回实际端口。 */
    @Throws(IOException::class)
    fun start(port: Int = 0, bind: String? = null): Int {
        val socket = ServerSocket()
        // Windows 上 SO_REUSEADDR 会让两个进程绑到同一端口而不报错，统一不用它。
        socket.bind(InetSocketAddress(bind, port), 16)
        server = socket
        pool.execute { acceptLoop(socket) }
        return socket.localPort
    }

    fun isRunning(): Boolean = server?.isClosed == false

    fun stop() {
        runCatching { server?.close() }
        server = null
        clients.forEach { runCatching { it.close() } }
        clients.clear()
        pool.shutdownNow()
    }

    private fun acceptLoop(socket: ServerSocket) {
        while (!socket.isClosed) {
            val client = try {
                socket.accept()
            } catch (_: SocketException) {
                break
            } catch (_: IOException) {
                continue
            }
            pool.execute {
                runCatching { serve(client) }.onFailure { if (it !is IOException) it.printStackTrace() }
            }
        }
    }

    private fun serve(client: Socket) {
        clients.add(client)
        try {
            client.use { connection ->
                connection.soTimeout = IDLE_TIMEOUT_MS
                connection.tcpNoDelay = true
                val input = BufferedInputStream(connection.getInputStream(), 16 * 1024)
                val output = BufferedOutputStream(connection.getOutputStream(), 64 * 1024)
                while (true) {
                    val request = readRequest(input) ?: return
                    val keepAlive = !"close".equals(request.header("Connection"), ignoreCase = true)
                    val response = try {
                        handler(request)
                    } catch (error: IOException) {
                        throw error
                    } catch (error: Exception) {
                        Response.json(500, "{\"ok\":false,\"code\":\"INTERNAL\",\"error\":\"${escape(error.message.orEmpty())}\"}")
                    }
                    try {
                        writeResponse(output, request, response, keepAlive)
                    } finally {
                        runCatching { response.stream?.close() }
                    }
                    if (!keepAlive) return
                }
            }
        } finally {
            clients.remove(client)
        }
    }

    /** 读一个完整请求；对端已关闭或请求行不合法时返回 null。 */
    private fun readRequest(input: InputStream): Request? {
        val requestLine = readLine(input) ?: return null
        if (requestLine.isEmpty()) return null
        val parts = requestLine.split(' ')
        if (parts.size < 2) return null
        val headers = HashMap<String, String>()
        while (true) {
            val line = readLine(input) ?: return null
            if (line.isEmpty()) break
            val colon = line.indexOf(':')
            if (colon <= 0) continue
            val name = line.substring(0, colon).trim().lowercase(Locale.ROOT)
            val value = line.substring(colon + 1).trim()
            headers[name] = if (headers.containsKey(name)) "${headers[name]}, $value" else value
        }
        val length = headers["content-length"]?.trim()?.toLongOrNull() ?: 0L
        if (length < 0 || length > maxBodyBytes) throw IOException("request body too large: $length")
        val body = ByteArray(length.toInt())
        var read = 0
        while (read < body.size) {
            val count = input.read(body, read, body.size - read)
            if (count < 0) throw IOException("unexpected end of request body")
            read += count
        }
        return Request(parts[0].uppercase(Locale.ROOT), decodePath(parts[1]), headers, body)
    }

    /** 读一行（以 CRLF 或 LF 结尾）；对端关闭返回 null。 */
    private fun readLine(input: InputStream): String? {
        val buffer = java.io.ByteArrayOutputStream(128)
        while (true) {
            val byte = input.read()
            if (byte < 0) return if (buffer.size() == 0) null else buffer.toString("ISO-8859-1")
            if (byte == '\n'.code) break
            if (byte == '\r'.code) continue
            buffer.write(byte)
            if (buffer.size() > 16 * 1024) throw IOException("header line too long")
        }
        return buffer.toString("ISO-8859-1")
    }

    private fun writeResponse(output: BufferedOutputStream, request: Request, response: Response, keepAlive: Boolean) {
        val stream = response.stream
        val length = if (stream != null) response.streamLength else response.body.size.toLong()
        val head = StringBuilder(320)
        head.append("HTTP/1.1 ").append(response.status).append(' ').append(reason(response.status)).append("\r\n")
        for ((name, value) in response.headers) head.append(name).append(": ").append(value).append("\r\n")
        if (!response.headers.keys.any { it.equals("Content-Length", ignoreCase = true) }) {
            head.append("Content-Length: ").append(length).append("\r\n")
        }
        head.append("Connection: ").append(if (keepAlive) "keep-alive" else "close").append("\r\n")
        head.append("\r\n")
        output.write(head.toString().toByteArray(Charsets.ISO_8859_1))
        if (request.method != "HEAD" && length > 0L) {
            if (stream == null) {
                output.write(response.body)
            } else {
                val buffer = ByteArray(STREAM_CHUNK)
                var remaining = length
                while (remaining > 0) {
                    val count = stream.read(buffer, 0, minOf(buffer.size.toLong(), remaining).toInt())
                    // 流比声明的短：只能断开连接，让播放器知道这份响应不完整。
                    if (count < 0) throw IOException("stream ended early: $remaining bytes missing")
                    output.write(buffer, 0, count)
                    remaining -= count
                    // 边读边发：播放器边下边看，不必等整个文件进内存。
                    output.flush()
                }
            }
        }
        output.flush()
    }

    private fun decodePath(raw: String): String {
        val query = raw.indexOf('?')
        val path = if (query >= 0) raw.substring(0, query) else raw
        return java.net.URLDecoder.decode(path, "UTF-8")
    }

    private fun escape(text: String): String =
        text.replace("\\", "\\\\").replace("\"", "\\\"").replace("\n", " ")

    companion object {
        private const val IDLE_TIMEOUT_MS = 60_000
        private const val STREAM_CHUNK = 256 * 1024

        fun reason(status: Int): String = when (status) {
            200 -> "OK"
            206 -> "Partial Content"
            204 -> "No Content"
            302 -> "Found"
            400 -> "Bad Request"
            403 -> "Forbidden"
            404 -> "Not Found"
            405 -> "Method Not Allowed"
            413 -> "Payload Too Large"
            416 -> "Range Not Satisfiable"
            500 -> "Internal Server Error"
            503 -> "Service Unavailable"
            else -> "Status"
        }
    }
}
