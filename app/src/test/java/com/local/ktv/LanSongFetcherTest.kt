package com.local.ktv

import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit

/** 让电脑端准备歌曲的流程：准备 → 轮询 → 就绪 / 失败 / 取消。 */
class LanSongFetcherTest {
    private class Event(@JvmField val kind: String, @JvmField val name: String?, @JvmField val detail: String = "")

    /** 把所有回调记下来，并按类型提供 latch。 */
    private class Recorder : LanSongFetcher.Listener {
        val events = CopyOnWriteArrayList<Event>()
        val ready = CountDownLatch(1)
        val failed = CountDownLatch(1)
        val progressed = CountDownLatch(1)

        override fun onLanPrepareStarted(song: Song, status: LanServerClient.SongStatus) {
            events.add(Event("started", song.filename, status.status))
        }

        override fun onLanPrepareProgress(song: Song, status: LanServerClient.SongStatus) {
            events.add(Event("progress", song.filename, status.progressPercent().toString()))
            progressed.countDown()
        }

        override fun onLanReady(song: Song) {
            events.add(Event("ready", song.filename))
            ready.countDown()
        }

        override fun onLanFailed(song: Song, error: String) {
            events.add(Event("failed", song.filename, error))
            failed.countDown()
        }
    }

    private lateinit var server: FakeLanServer
    private val fetchers = ArrayList<LanSongFetcher>()

    @Before
    fun setUp() {
        server = FakeLanServer()
        server.start()
    }

    @After
    fun tearDown() {
        fetchers.forEach { it.shutdown() }
        server.stop()
    }

    private fun fetcher(recorder: Recorder, provider: () -> LanServerClient? = { LanServerClient(server.baseUrl) }): LanSongFetcher =
        LanSongFetcher(
            clientProvider = provider,
            listener = recorder,
            dispatcher = Executors.newSingleThreadExecutor(),
            scheduler = Executors.newSingleThreadScheduledExecutor(),
            pollIntervalMs = 40,
        ).also { fetchers.add(it) }

    private fun song(filename: String?): Song = Song().apply {
        id = filename?.substringBefore('.') ?: "local-1"
        this.filename = filename
        title = "歌"
        singer = "歌手"
    }

    // ── 归谁管 ────────────────────────────────────────────────────────────

    @Test
    fun onlySongsWithACatalogFilenameAreHandled() {
        val fetcher = fetcher(Recorder())
        assertTrue(fetcher.handles(song("4100007.ts")))
        assertTrue(fetcher.handles(song("7403328.ls")))
        assertFalse(fetcher.handles(song(null)))
        assertFalse(fetcher.handles(song("../x.ts")))
        assertFalse(fetcher.handles(song("no-extension")))
        assertEquals(0, server.requests.size)
    }

    // ── 正常流程 ──────────────────────────────────────────────────────────

    @Test
    fun aSongAlreadyOnTheComputerIsHandedOverWithoutPolling() {
        server.setStatus("1001.ts", LanServerClient.STATUS_READY, 100, size = 50_000_000)
        val recorder = Recorder()
        val fetcher = fetcher(recorder)
        assertTrue(fetcher.fetch(song("1001.ts")))
        assertTrue("timed out; events=${recorder.events}", recorder.ready.await(5, TimeUnit.SECONDS))
        assertEquals(listOf("1001.ts"), server.prepared)
        assertEquals(listOf("started", "ready"), recorder.events.map { it.kind })
        assertFalse(fetcher.isFetching(song("1001.ts")))
    }

    @Test
    fun aMissingSongIsPreparedThenPolledUntilReady() {
        server.setStatus("1002.ts", LanServerClient.STATUS_MISSING)
        val recorder = Recorder()
        val fetcher = fetcher(recorder)
        assertTrue(fetcher.fetch(song("1002.ts")))
        assertTrue(recorder.progressed.await(5, TimeUnit.SECONDS))
        assertTrue(fetcher.isFetching(song("1002.ts")))
        // 第二次点同一首：不会重复通知电脑。
        assertFalse(fetcher.fetch(song("1002.ts")))
        assertEquals(listOf("1002.ts"), server.prepared)
        // 电脑下载到一半。
        server.setStatus("1002.ts", LanServerClient.STATUS_DOWNLOADING, 60)
        assertTrue(waitUntil { recorder.events.any { it.kind == "progress" && it.detail == "60" } })
        // 电脑下载完成。
        server.setStatus("1002.ts", LanServerClient.STATUS_READY, 100, size = 70_000_000)
        assertTrue("timed out; events=${recorder.events}", recorder.ready.await(5, TimeUnit.SECONDS))
        assertFalse(fetcher.isFetching(song("1002.ts")))
        assertEquals(1, recorder.events.count { it.kind == "ready" })
        assertTrue(server.requestsTo("/api/songs/1002.ts").size >= 2)
        assertEquals(1, server.requestsTo("/api/songs/1002.ts/prepare").size)
    }

    @Test
    fun severalSongsAreAllAnnouncedRightAway() {
        listOf("2001", "2002", "2003", "2004").forEach { server.setStatus("$it.ts", LanServerClient.STATUS_MISSING) }
        val recorder = Recorder()
        val fetcher = fetcher(recorder)
        listOf("2001", "2002", "2003", "2004").forEach { assertTrue(fetcher.fetch(song("$it.ts"))) }
        assertTrue(waitUntil { server.prepared.size == 4 })
        assertEquals(4, server.prepared.toSet().size)
        assertEquals(4, recorder.events.count { it.kind == "started" })
    }

    // ── 失败与取消 ────────────────────────────────────────────────────────

    @Test
    fun aFailureOnTheComputerIsReportedWithItsReason() {
        server.setStatus("3001.ts", LanServerClient.STATUS_FAILED, 0, error = "服务器只返回了试听片段（25 秒）")
        val recorder = Recorder()
        fetcher(recorder).fetch(song("3001.ts"))
        assertTrue(recorder.failed.await(5, TimeUnit.SECONDS))
        assertEquals("服务器只返回了试听片段（25 秒）", recorder.events.last { it.kind == "failed" }.detail)
    }

    @Test
    fun cancellingStopsTheFollowUpAndTellsTheComputer() {
        server.setStatus("4001.ts", LanServerClient.STATUS_DOWNLOADING, 10)
        val recorder = Recorder()
        val fetcher = fetcher(recorder)
        fetcher.fetch(song("4001.ts"))
        assertTrue(waitUntil { recorder.events.isNotEmpty() })
        fetcher.cancel(song("4001.ts"))
        assertFalse(fetcher.isFetching(song("4001.ts")))
        server.setStatus("4001.ts", LanServerClient.STATUS_READY, 100)
        Thread.sleep(400)
        assertEquals(0, recorder.events.count { it.kind == "ready" })
        assertEquals(0, recorder.events.count { it.kind == "failed" })
        assertEquals(listOf("4001.ts"), server.cancelled)
    }

    @Test
    fun withoutAServerTheSongFailsImmediatelyWithAClearMessage() {
        val recorder = Recorder()
        fetcher(recorder, provider = { null }).fetch(song("5001.ts"))
        assertTrue(recorder.failed.await(5, TimeUnit.SECONDS))
        assertEquals("尚未连接电脑端的点歌服务", recorder.events.single().detail)
    }

    @Test
    fun whenTheComputerDisappearsMidwayTheSongFailsAfterAFewMissedPolls() {
        server.setStatus("6001.ts", LanServerClient.STATUS_DOWNLOADING, 10)
        val recorder = Recorder()
        fetcher(recorder).fetch(song("6001.ts"))
        assertTrue(waitUntil { recorder.events.isNotEmpty() })
        server.stop()
        assertTrue("timed out; events=${recorder.events}", recorder.failed.await(15, TimeUnit.SECONDS))
        assertEquals("连接不到电脑端的点歌服务", recorder.events.last { it.kind == "failed" }.detail)
    }

    @Test
    fun describe_translatesErrorCodesForTheUser() {
        assertEquals("连接不到电脑端的点歌服务", LanSongFetcher.describe(LanServerClient.LanServerException("NETWORK", "x", 0)))
        assertEquals("歌曲文件名不合法", LanSongFetcher.describe(LanServerClient.LanServerException("BAD_FILE_NAME", "x", 400)))
        assertEquals("原因", LanSongFetcher.describe(LanServerClient.LanServerException("OTHER", "原因", 500)))
        assertEquals("电脑端返回错误（OTHER）", LanSongFetcher.describe(LanServerClient.LanServerException("OTHER", "", 500)))
    }

    /** 轮询等待条件成立（最多 [timeoutMs]）。 */
    private fun waitUntil(timeoutMs: Long = 5_000, condition: () -> Boolean): Boolean {
        val deadline = System.currentTimeMillis() + timeoutMs
        while (System.currentTimeMillis() < deadline) {
            if (condition()) return true
            Thread.sleep(20)
        }
        return condition()
    }
}
