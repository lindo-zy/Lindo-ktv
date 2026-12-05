package com.local.ktv

import java.util.concurrent.ExecutorService
import java.util.concurrent.Executors
import java.util.concurrent.ScheduledExecutorService
import java.util.concurrent.ThreadFactory
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger

/**
 * 让电脑端先把歌准备好，再交给 [SongOkDownloadManager] 从电脑拉到本地。
 *
 * 流程：`prepare`（电脑没有就排队下载，已有则直接返回就绪）→ 每秒查一次状态 →
 * 就绪时回调 [Listener.onLanReady]（由调用方发起真正的下载），失败时回调 [Listener.onLanFailed]。
 *
 * 线程模型：
 *  - [fetch] 本身不做网络 I/O，可以直接在主线程调用；
 *  - 每首歌的 `prepare` 交给 [dispatcher]，所以一次点十首歌时十个请求会立刻发出去，
 *    电脑端同时知道全部需求（它自己按先来后到排队下载）；
 *  - 所有在途歌曲由一个 [scheduler] 线程每 [pollIntervalMs] 轮询一次；
 *  - 所有回调都在后台线程，界面更新需要调用方自己 post 到主线程。
 */
class LanSongFetcher(
    /** 当前要用的服务客户端；按需获取是因为地址可能在运行中变化（搜索到新电脑、手动改地址）。 */
    private val clientProvider: () -> LanServerClient?,
    private val listener: Listener,
    private val dispatcher: ExecutorService = Executors.newCachedThreadPool(daemonThreads("ktv-lan-dispatch")),
    private val scheduler: ScheduledExecutorService =
        Executors.newSingleThreadScheduledExecutor(daemonThreads("ktv-lan-poll")),
    private val pollIntervalMs: Long = POLL_INTERVAL_MS,
) {
    interface Listener {
        fun onLanPrepareStarted(song: Song, status: LanServerClient.SongStatus)

        fun onLanPrepareProgress(song: Song, status: LanServerClient.SongStatus)

        /** 电脑上已经有这首歌了；调用方在这里发起从电脑到电视的下载。 */
        fun onLanReady(song: Song)

        fun onLanFailed(song: Song, error: String)
    }

    private class Job(@JvmField val song: Song, @JvmField val name: String) {
        /** 已结束（就绪 / 失败 / 取消）：迟到的回调一律丢弃。 */
        @Volatile var done = false
        /** `prepare` 请求还没返回：此时轮询没有意义。 */
        @Volatile var preparing = true
        var errors = 0
        var lastProgress = -1
    }

    private val lock = Any()
    private val active = HashMap<String, Job>()

    private val client: LanServerClient
        get() = clientProvider() ?: throw LanServerClient.LanServerException(
            LanServerClient.CODE_NOT_CONFIGURED, "尚未连接电脑端的点歌服务", 0,
        )

    init {
        scheduler.scheduleWithFixedDelay({ runCatching { tick() } }, pollIntervalMs, pollIntervalMs, TimeUnit.MILLISECONDS)
    }

    /** 这首歌是否正由电脑端准备（界面据此显示「电脑下载中」，也避免重复发起）。 */
    fun isFetching(song: Song): Boolean = synchronized(lock) { active.containsKey(keyOf(song)) }

    /** 曲库里带文件名的歌才能交给电脑端准备。 */
    fun handles(song: Song): Boolean = LanServerClient.validFileName(song.filename)

    /** 登记一首歌并立刻通知电脑端准备；已在处理中返回 false。 */
    fun fetch(song: Song): Boolean {
        val name = song.filename?.takeIf(LanServerClient::validFileName) ?: return false
        val job: Job
        synchronized(lock) {
            if (active.containsKey(name)) return false
            job = Job(song, name)
            active[name] = job
        }
        dispatcher.execute { prepare(job) }
        return true
    }

    fun cancel(song: Song) {
        val name = song.filename?.takeIf(LanServerClient::validFileName) ?: return
        synchronized(lock) { active.remove(name)?.done = true }
        // 顺手告诉电脑端不用再下了（它只是排队中的一首时能省下带宽）。
        dispatcher.execute { runCatching { client.cancel(name) } }
    }

    fun shutdown() {
        synchronized(lock) {
            active.values.forEach { it.done = true }
            active.clear()
        }
        dispatcher.shutdownNow()
        scheduler.shutdownNow()
    }

    // ── 内部 ──────────────────────────────────────────────────────────────

    private fun prepare(job: Job) {
        try {
            val status = client.prepare(job.name)
            if (job.done) return
            listener.onLanPrepareStarted(job.song, status)
            applyStatus(job, status)
        } catch (error: LanServerClient.LanServerException) {
            fail(job, describe(error))
        } catch (error: Exception) {
            fail(job, error.message ?: "未知错误")
        }
    }

    private fun tick() {
        val jobs: List<Job>
        synchronized(lock) { jobs = active.values.filter { !it.preparing } }
        jobs.forEach(::poll)
    }

    private fun poll(job: Job) {
        if (job.done) return
        val status = try {
            client.songStatus(job.name)
        } catch (error: LanServerClient.LanServerException) {
            // 单次轮询失败不算数（Wi-Fi 抖动、电脑瞬间忙），连续几次都失败才判死。
            job.errors++
            if (job.errors >= MAX_POLL_ERRORS) fail(job, describe(error))
            return
        }
        job.errors = 0
        applyStatus(job, status)
    }

    private fun applyStatus(job: Job, status: LanServerClient.SongStatus) {
        job.preparing = false
        if (job.done) return
        when {
            status.isReady -> {
                finish(job)
                listener.onLanReady(job.song)
            }
            status.isFailed -> fail(job, status.error.ifBlank { "电脑端下载失败" })
            status.progress != job.lastProgress -> {
                job.lastProgress = status.progress
                listener.onLanPrepareProgress(job.song, status)
            }
        }
    }

    private fun finish(job: Job) {
        job.done = true
        synchronized(lock) { if (active[job.name] === job) active.remove(job.name) }
    }

    private fun fail(job: Job, error: String) {
        finish(job)
        listener.onLanFailed(job.song, error)
    }

    private fun keyOf(song: Song): String = song.filename?.takeIf(LanServerClient::validFileName).orEmpty()

    companion object {
        private const val POLL_INTERVAL_MS = 1_000L
        private const val MAX_POLL_ERRORS = 5

        /** 把异常翻译成给用户看的一句话。 */
        @JvmStatic
        fun describe(error: LanServerClient.LanServerException): String = when (error.code) {
            LanServerClient.CODE_NETWORK -> "连接不到电脑端的点歌服务"
            LanServerClient.CODE_NOT_CONFIGURED -> "尚未连接电脑端的点歌服务"
            LanServerClient.CODE_BAD_FILE_NAME -> "歌曲文件名不合法"
            else -> error.message.orEmpty().ifBlank { "电脑端返回错误（${error.code}）" }
        }

        private fun daemonThreads(name: String): ThreadFactory {
            val counter = AtomicInteger()
            return ThreadFactory { task ->
                Thread(task, "$name-${counter.incrementAndGet()}").apply { isDaemon = true }
            }
        }
    }
}
