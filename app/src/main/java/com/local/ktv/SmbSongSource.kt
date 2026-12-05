package com.local.ktv

import java.io.Closeable
import java.io.File
import java.io.IOException
import java.io.InputStream
import java.net.URLEncoder
import java.security.SecureRandom
import java.util.ArrayDeque
import java.util.Locale
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.ExecutorService
import java.util.concurrent.Executors

/**
 * 回环流媒体代理：把 SMB 共享里的文件变成本机 `http://127.0.0.1:<端口>/smb/<口令>/<路径>` 的 HTTP 流。
 *
 * 只监听回环地址；路径里带每次启动随机生成的口令，本机别的程序猜不到，也就读不到共享。
 * 支持 `Range`（断点续传、拖动进度条都靠它），边读边发，对端断开即停止读共享。
 */
class SmbStreamProxy(
    /** 口令的来源：按需取值，这样 App 一启动（设置还没读进来时）就能创建代理对象。 */
    private val tokenProvider: () -> String,
    /** 打开共享上的文件（失败抛 [IOException]）；返回的流定位在文件开头。 */
    private val open: (String) -> SmbClient.RemoteFile,
) {
    private var server: TinyHttpServer? = null

    val token: String get() = tokenProvider()

    /** 实际监听的端口；没启动为 0。 */
    @Volatile
    var port: Int = 0
        private set

    val isRunning: Boolean get() = server?.isRunning() == true

    /** 从 [preferredPort] 开始依次试几个端口（被占用就换下一个）。返回实际端口。 */
    @Throws(IOException::class)
    fun start(preferredPort: Int): Int {
        server?.takeIf { it.isRunning() }?.let { return port }
        var failure: IOException? = null
        for (candidate in preferredPort until preferredPort + PORT_ATTEMPTS) {
            try {
                val created = TinyHttpServer(::handle, "ktv-smb-proxy")
                port = created.start(candidate, LOOPBACK)
                server = created
                return port
            } catch (error: IOException) {
                failure = error
            }
        }
        throw failure ?: IOException("本机代理端口被占用")
    }

    fun stop() {
        server?.stop()
        server = null
        port = 0
    }

    /** 共享上的文件对应的本机地址；[path] 是共享内的路径（`目录/文件名`）。 */
    fun url(path: String): String =
        "http://$LOOPBACK:$port/smb/$token/" + URLEncoder.encode(path.trim('/'), "UTF-8")

    /** 把 [url] 还原成共享内的路径（校验口令）；不是这个代理的地址返回 null。 */
    fun pathOf(url: String): String? {
        val marker = "/smb/$token/"
        val at = url.indexOf(marker)
        if (at < 0) return null
        return java.net.URLDecoder.decode(url.substring(at + marker.length), "UTF-8")
    }

    private fun handle(request: TinyHttpServer.Request): TinyHttpServer.Response {
        val marker = "/smb/$token/"
        val path = request.path
        if (!path.startsWith(marker)) {
            return TinyHttpServer.Response.json(404, "{\"ok\":false,\"code\":\"NOT_FOUND\"}")
        }
        if (request.method != "GET" && request.method != "HEAD") {
            return TinyHttpServer.Response(405, mapOf("Allow" to "GET, HEAD"))
        }
        val file = try {
            open(path.substring(marker.length))
        } catch (error: IOException) {
            return TinyHttpServer.Response.json(
                503,
                "{\"ok\":false,\"code\":\"SMB_UNAVAILABLE\",\"error\":\"${jsonString(error.message.orEmpty())}\"}",
            )
        }
        val size = file.size
        val range = request.resolveRange(size)
        if (range == TinyHttpServer.Request.UNSATISFIABLE) {
            file.close()
            return TinyHttpServer.Response(416, mapOf("Content-Range" to "bytes */$size"))
        }
        val partial = range != TinyHttpServer.Request.WHOLE_FILE
        val start = if (partial) range.first else 0L
        val length = if (partial) range.last - start + 1 else size
        file.seek(start)
        val headers = LinkedHashMap<String, String>()
        headers["Accept-Ranges"] = "bytes"
        headers["Content-Type"] = "application/octet-stream"
        if (partial) headers["Content-Range"] = "bytes $start-${start + length - 1}/$size"
        return TinyHttpServer.Response(
            if (partial) 206 else 200,
            headers,
            stream = LimitedInputStream(file, length),
            streamLength = length,
        )
    }

    /** 只放行 [remaining] 字节：声明了多长就发多长。 */
    private class LimitedInputStream(private val inner: InputStream, private var remaining: Long) : InputStream() {
        override fun read(): Int {
            if (remaining <= 0) return -1
            val value = inner.read()
            if (value >= 0) remaining--
            return value
        }

        override fun read(buffer: ByteArray, offset: Int, length: Int): Int {
            if (remaining <= 0) return -1
            val count = inner.read(buffer, offset, minOf(length.toLong(), remaining).toInt())
            if (count > 0) remaining -= count
            return count
        }

        override fun available(): Int =
            minOf(inner.available().toLong(), remaining).coerceAtMost(Int.MAX_VALUE.toLong()).toInt()

        override fun close() = inner.close()
    }

    companion object {
        const val LOOPBACK = "127.0.0.1"
        const val DEFAULT_PORT = 18790
        private const val PORT_ATTEMPTS = 10

        fun newToken(): String {
            val bytes = ByteArray(16)
            SecureRandom().nextBytes(bytes)
            return bytes.joinToString("") { "%02x".format(it.toInt() and 0xFF) }
        }

        private fun jsonString(text: String): String =
            text.replace("\\", "\\\\").replace("\"", "\\\"").replace("\n", " ").replace("\r", "")
    }
}

/**
 * SMB 歌曲来源：一个共享的连接、「曲库文件名 → 共享路径」索引，以及给下载器用的回环代理。
 *
 * 用法：[configure] 填连接参数 → [startProxy] 起本机代理 → [connectAndScan] 在后台登录并扫描共享。
 * 之后 [urlFor] 能把曲库里的歌换成 `http://127.0.0.1:…` 的地址，交给现成的下载流程拉到本机播放。
 *
 * 扫描只认**曲库命名**的文件（`编号.ts` / `编号.mp3`，与 muse.db 的 `filename` 一致），放在共享的任意子目录都行。
 * 所有网络 I/O 都在内部的单线程执行器里做；[configure] / [urlFor] 等对外方法可以在主线程调用。
 */
class SmbSongSource(
    tokenProvider: () -> String = { SmbStreamProxy.newToken() },
    private val executor: ExecutorService = Executors.newSingleThreadExecutor { task ->
        Thread(task, "ktv-smb-source").apply { isDaemon = true }
    },
    private val now: () -> Long = { System.currentTimeMillis() },
) : Closeable {
    /** 连接参数。[path] 是共享里开始扫描的目录（空 = 共享根目录）。 */
    data class Config(
        val host: String,
        val port: Int = SmbClient.DEFAULT_PORT,
        val share: String,
        val user: String = "",
        val password: String = "",
        val domain: String = "",
        val path: String = "",
    ) {
        val isEnabled: Boolean get() = host.isNotBlank() && share.isNotBlank()

        /** 给人看的连接目标（**不含密码**）。 */
        fun display(): String = buildString {
            append(host.trim())
            if (port != SmbClient.DEFAULT_PORT) append(":").append(port)
            append('/').append(share.trim().trim('/'))
            if (path.isNotBlank()) append('/').append(path.trim('/'))
        }

        override fun toString(): String = display()
    }

    enum class State { IDLE, CONNECTING, SCANNING, READY, FAILED }

    @Volatile
    var state: State = State.IDLE
        private set

    /** 最近一次失败的原因（给用户看的一句话）；没有失败为空。 */
    @Volatile
    var lastError: String = ""
        private set

    /** 索引里的歌曲数（上次扫描完成后才有值）。 */
    @Volatile
    var songCount: Int = 0
        private set

    /** 扫描到的「按歌手+歌名命名」的可播放文件（非编号），供本地加歌列表展示。 */
    @Volatile
    private var smbSongs: List<Song> = emptyList()

    /** 扫描进度：已找到的歌曲数 / 已扫过的目录数。 */
    @Volatile
    var scannedFiles: Int = 0
        private set

    @Volatile
    var folderCount: Int = 0
        private set

    @Volatile
    var lastScanMillis: Long = 0
        private set

    /** 最近一次失败的时刻（毫秒）；自动重试按它退避。 */
    @Volatile
    var lastFailureMillis: Long = 0
        private set

    /** 状态变化时的通知（**后台线程**），界面需要自己切回主线程。 */
    @Volatile
    var onStateChanged: (() -> Unit)? = null

    /** 远程日志的落点（`level`, `message`）；由 Activity 注入，JVM 单测里不设。 */
    @Volatile
    var logSink: ((level: String, message: String) -> Unit)? = null

    @Volatile
    var client: SmbClient? = null
        private set

    @Volatile
    private var config: Config? = null

    private val index = ConcurrentHashMap<String, String>()
    private val lock = Any()
    private var generation = 0
    private var busy = false
    private var rescanRequested = false
    private var lastNotifyAt = 0L
    private var loggedFailure: String? = null

    val configuration: Config? get() = config
    val isConfigured: Boolean get() = config != null

    /** 正在连接或扫描。 */
    val isBusy: Boolean get() = synchronized(lock) { busy }

    /** 口令只在第一次用到时生成一次（默认参数每次调用都会生成新值，所以这里要缓存）。 */
    private val token: String by lazy { tokenProvider() }

    val proxy = SmbStreamProxy({ token }) { path ->
        client?.open(path) ?: throw IOException("共享未连接")
    }

    /** 填写 / 更新连接参数。传 null 或没填主机、共享名即停用。返回 true 表示参数变了（需要重新扫描）。 */
    fun configure(value: Config?): Boolean {
        synchronized(lock) {
            val previous = config
            config = value?.takeIf { it.isEnabled }
            if (previous == config) return false
            generation++
            index.clear()
            songCount = 0
            smbSongs = emptyList()
            folderCount = 0
            scannedFiles = 0
            lastScanMillis = 0
            lastFailureMillis = 0
            lastError = ""
            loggedFailure = null
            state = State.IDLE
            // 旧连接的断开要做网络 I/O，放到后台去
            val stale = client
            client = null
            if (stale != null) runCatching { executor.execute { runCatching { stale.close() } } }
            return true
        }
    }

    /** 启动本机代理（App 启动时调一次即可；没配置共享也能起，端口固定更好排查）。返回实际端口。 */
    @Throws(IOException::class)
    fun startProxy(preferredPort: Int = SmbStreamProxy.DEFAULT_PORT): Int = proxy.start(preferredPort)

    /**
     * 后台登录并扫描共享。已经在连接 / 扫描时登记一次重扫（当前这轮结束后自动开始），返回 false。
     * 没配置共享返回 false。
     */
    fun connectAndScan(): Boolean {
        val job = synchronized(lock) {
            val value = config ?: return false
            if (busy) {
                rescanRequested = true
                return false
            }
            busy = true
            state = State.CONNECTING
            ++generation to value
        }
        notifyChanged()
        executor.execute { connect(job.second, job.first) }
        return true
    }

    private fun connect(value: Config, myGeneration: Int) {
        try {
            val fresh = SmbClient(
                value.host.trim(),
                value.share.trim().trim('/'),
                value.user,
                value.password,
                value.domain,
                value.port,
            )
            fresh.connect()
            if (myGeneration != generation) {
                runCatching { fresh.close() }
                return
            }
            client = fresh
            state = State.SCANNING
            scannedFiles = 0
            folderCount = 0
            notifyChanged()
            val startedAt = now()
            val extras = ArrayList<Pair<String, String>>()
            val found = scanShare(fresh, value.path, myGeneration, extras) ?: return // 被更新的请求取代，结果不要了
            index.clear()
            index.putAll(found)
            songCount = index.size
            smbSongs = extras.map { Song.smb(it.first, it.second) }
            lastScanMillis = now()
            state = State.READY
            lastError = ""
            loggedFailure = null
            log("notice", "SMB-SCAN 共享=${value.display()} 编号=$songCount 媒体=${smbSongs.size} 目录=$folderCount 用时=${now() - startedAt}ms")
        } catch (error: Exception) {
            // 口令错、共享不存在、连不上：记成一句话，状态置失败，界面照常可用
            if (myGeneration == generation) {
                client = null
                state = State.FAILED
                lastError = describe(error)
                lastFailureMillis = now()
                // 自动重试会隔一阵敲一次：原因没变就不重复记日志
                if (loggedFailure != lastError) {
                    loggedFailure = lastError
                    log("warn", "SMB-SCAN 失败 共享=${value.display()} 详情=$lastError")
                }
            }
        } finally {
            val rerun = synchronized(lock) {
                busy = false
                rescanRequested.also { rescanRequested = false }
            }
            notifyChanged()
            if (rerun) connectAndScan()
        }
    }

    /**
     * 从 [root] 开始逐层枚举。返回 null 表示被更新的请求取代（结果不要了）。
     * 配置的根目录打不开直接报错（填错了就该让用户看到）；下面的某个子目录读不了
     * （没权限、刚被删）只跳过那一个，不影响其它目录。
     */
    private fun scanShare(
        smb: SmbClient,
        root: String,
        myGeneration: Int,
        extras: MutableList<Pair<String, String>>,
    ): Map<String, String>? {
        val found = HashMap<String, String>()
        val mediaSeen = HashSet<String>()
        val pending = ArrayDeque<String>()
        pending.add(root.trim('/'))
        var folders = 0
        var files = 0
        while (pending.isNotEmpty()) {
            if (myGeneration != generation || Thread.currentThread().isInterrupted) return null
            val directory = pending.removeLast()
            folders++
            folderCount = folders
            val children = ArrayList<String>()
            try {
                smb.scan(directory) { entry ->
                    when {
                        entry.isDirectory ->
                            if (depth(directory) < MAX_DEPTH) children.add(join(directory, entry.name))
                        SongSources.isCatalogFileName(entry.name) -> {
                            val lower = entry.name.lowercase(Locale.ROOT)
                            if (!found.containsKey(lower)) {
                                found[lower] = join(directory, entry.name)
                                files++
                                scannedFiles = files
                            }
                        }
                        // 非编号、但按「歌手+歌名」命名的媒体文件：收进加歌列表，点歌时经代理拉取。
                        extras.size < MAX_MEDIA_SONGS && isMediaFile(entry.name) -> {
                            val lower = entry.name.lowercase(Locale.ROOT)
                            if (mediaSeen.add(lower)) {
                                extras.add(join(directory, entry.name) to entry.name)
                                files++
                                scannedFiles = files
                            }
                        }
                    }
                    files < MAX_FILES
                }
            } catch (error: IOException) {
                if (folders == 1) throw error
                // 子目录读不了就跳过
            }
            pending.addAll(children)
            val time = now()
            if (time - lastNotifyAt >= PROGRESS_INTERVAL_MS) {
                lastNotifyAt = time
                notifyChanged()
            }
        }
        return found
    }

    /** 共享上按「歌手+歌名」命名的歌曲（供本地加歌列表）；扫描完成前为空。 */
    fun songs(): List<Song> = smbSongs

    /** 共享内 [path] 对应的本机回环地址；代理没起或路径为空返回 null。 */
    fun proxyUrl(path: String?): String? {
        val value = path?.takeIf { it.isNotEmpty() } ?: return null
        return if (proxy.isRunning) proxy.url(value) else null
    }

    /** 曲库里的一首歌在共享上的本机下载地址；共享上没有（或没扫描过）返回 null。 */
    fun urlFor(filename: String?): String? {
        val name = filename?.takeIf(String::isNotEmpty)?.lowercase(Locale.ROOT) ?: return null
        val path = index[name] ?: return null
        if (!proxy.isRunning) return null
        return proxy.url(path)
    }

    /** 曲库里的一首歌在共享上的路径（`目录/文件名`）；没有返回 null。 */
    fun pathFor(filename: String?): String? =
        filename?.takeIf(String::isNotEmpty)?.lowercase(Locale.ROOT)?.let { index[it] }

    /** 给设置页看的副标题。 */
    fun summary(): String = when (state) {
        State.IDLE -> "未配置"
        State.CONNECTING -> "正在连接 ${config?.display().orEmpty()}"
        State.SCANNING -> "正在扫描 ${config?.display().orEmpty()}：已找到 $scannedFiles 首"
        State.READY -> "已连接 ${config?.display().orEmpty()} · $songCount 首歌曲"
        State.FAILED -> "连接失败：$lastError"
    }

    override fun close() {
        synchronized(lock) {
            generation++
            config = null
        }
        executor.shutdownNow()
        runCatching { client?.close() }
        client = null
        proxy.stop()
    }

    private fun notifyChanged() {
        onStateChanged?.let { runCatching(it) }
    }

    private fun log(level: String, message: String) {
        logSink?.let { runCatching { it(level, message) } }
    }

    private fun describe(error: Throwable): String = when (error) {
        is SmbClient.SmbException -> error.message ?: "连接共享失败"
        is IOException -> "连接共享失败：${error.message ?: "连接中断"}"
        else -> "连接共享失败：${error.message ?: error.javaClass.simpleName}"
    }

    private fun depth(directory: String): Int = if (directory.isEmpty()) 0 else directory.count { it == '/' } + 1

    private fun join(directory: String, name: String): String =
        if (directory.isEmpty()) name else "$directory/$name"

    /** 上次失败后隔够 [RETRY_INTERVAL_MS] 才值得再试（配置了共享、且现在不在连接 / 扫描中）。 */
    fun shouldRetry(nowMillis: Long = now()): Boolean =
        config != null && !busy && state != State.READY && nowMillis - lastFailureMillis >= RETRY_INTERVAL_MS

    /** 用户填的服务器地址拆出来的连接目标。 */
    class Address(@JvmField val host: String, @JvmField val port: Int, @JvmField val share: String, @JvmField val path: String)

    companion object {
        /** 自动重试的间隔：共享（NAS）可能比电视晚开机，隔一会儿再试，不要一直敲。 */
        const val RETRY_INTERVAL_MS = 120_000L
        private const val MAX_DEPTH = 12
        private const val MAX_FILES = 400_000
        private const val PROGRESS_INTERVAL_MS = 1000L
        /** 「歌手+歌名」媒体文件最多收这么多首，避免把超大共享全量建成 Song 对象。 */
        private const val MAX_MEDIA_SONGS = 20_000
        private val MEDIA_EXTS = listOf(".mp4", ".mkv", ".avi", ".mp3", ".flac", ".wav", ".ts", ".m4a", ".aac")

        private fun isMediaFile(name: String): Boolean {
            val lower = name.lowercase(Locale.ROOT)
            return MEDIA_EXTS.any(lower::endsWith)
        }
        private val HOST_NAME = Regex("[^\\s:/\\\\]+")

        /**
         * 解析用户填的服务器地址：`主机`、`主机:端口`、`smb://主机[:端口]/共享[/目录]`、`\\主机\共享\目录` 都认。
         * 看不懂返回 null。地址里没带共享名 / 目录时，对应字段为空（由表单的其它栏补上）。
         */
        fun parseAddress(text: String): Address? {
            var value = text.trim()
            if (value.isEmpty()) return null
            if (value.startsWith("smb://", ignoreCase = true)) value = value.substring("smb://".length)
            if (value.startsWith("\\\\")) value = value.substring(2)
            val parts = value.trimEnd('/').replace('\\', '/').split('/').map(String::trim)
            val authority = parts[0]
            var host = authority
            var port = SmbClient.DEFAULT_PORT
            val colon = authority.lastIndexOf(':')
            if (colon >= 0) {
                host = authority.substring(0, colon)
                port = authority.substring(colon + 1).toIntOrNull() ?: return null
                if (port !in 1..65535) return null
            }
            if (!HOST_NAME.matches(host)) return null
            return Address(host, port, parts.getOrNull(1).orEmpty(), parts.drop(2).filter(String::isNotEmpty).joinToString("/"))
        }
    }
}

/**
 * 三种外部来源的查找表。
 *
 * - **U 盘**：本机扫描（`SongLibrary.scanLocal`）找到的、按曲库命名（`编号.ts` / `编号.mp3`）的文件 → 原地播放，不复制；
 * - **局域网共享（SMB）**：[smb] 扫描出来的索引 → 经回环代理拉到本机再播放；
 * - **电脑端服务（HTTP）**：不在上面两处时由 [downloadUrl] 的调用方兜底。
 *
 * 本机已下载的缓存不在这里管（`SongOkDownloadManager` 本来就先查它）。
 */
class SongSources(proxyToken: () -> String = { SmbStreamProxy.newToken() }) {
    private val usb = ConcurrentHashMap<String, String>()

    /** [proxyToken] 传固定的值（保存在设置里）：共享歌曲的下载地址跨重启不变，下到一半的能接着下。 */
    val smb = SmbSongSource(proxyToken)

    val usbCount: Int get() = usb.size

    /** 把本地扫描（含 U 盘各挂载点）找到的文件里「曲库命名」的那些记下来。 */
    fun indexUsb(songs: List<Song>) {
        songs.forEach { indexUsbFile(it.path) }
    }

    fun indexUsbFile(path: String?) {
        val file = path?.let(::File) ?: return
        if (!isCatalogFileName(file.name)) return
        usb.putIfAbsent(file.name.lowercase(Locale.ROOT), file.absolutePath)
    }

    fun clearUsb() = usb.clear()

    /** U 盘上的同名歌曲文件；没有、或者拔掉了（文件不存在 / 太小）返回 null。 */
    fun usbFile(filename: String?, minSizeBytes: Long = 0): File? {
        val name = filename?.takeIf(String::isNotEmpty)?.lowercase(Locale.ROOT) ?: return null
        val file = usb[name]?.let(::File) ?: return null
        return if (file.isFile && file.length() >= minSizeBytes) file else null
    }

    /** 下载地址：共享上有就用共享的，其次电脑端的。 */
    fun downloadUrl(filename: String?, pcUrl: (String?) -> String?): String? =
        smb.urlFor(filename) ?: pcUrl(filename)

    companion object {
        private val CATALOG_FILE_NAME = Regex("[0-9]+\\.(ts|mp3)", RegexOption.IGNORE_CASE)

        /** 曲库里的文件名形态：`编号.ts` / `编号.mp3`（muse.db 的 `filename` 列）。 */
        fun isCatalogFileName(name: String): Boolean = CATALOG_FILE_NAME.matches(name)
    }
}
