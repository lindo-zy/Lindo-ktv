package com.local.ktv

import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.util.LinkedHashMap
import java.util.LinkedHashSet

class KtvStore {
    private val file = AppPaths.stateFile

    fun stateFile(): File = file

    @JvmField var loopOne = false
    @JvmField var autoNext = true
    @JvmField var originalVocal = true
    @JvmField var vocalChannelMode = "自动"
    @JvmField var musicVolume = DEFAULT_MUSIC_VOLUME
    @JvmField var micVolume = 70
    @JvmField var tone = 0
    @JvmField var atmosphere = "标准"
    @JvmField var singMode = "普通演唱"
    @JvmField var recordEnabled = true
    @JvmField var scoreEnabled = true
    @JvmField var lastScore = 0
    @JvmField var lastScoreSong = ""
    @JvmField var marqueeEnabled = true
    @JvmField var marqueeText = "欢迎使用灵动"
    @JvmField var playWhileDownloading = false
    @JvmField var clearDownloadsOnBoot = false
    @JvmField var autoFullscreenSeconds = 30
    @JvmField var showUsbSongs = true
    @JvmField var autoDeleteSongs = true
    @JvmField var reserveStorageGb = 1.0
    @JvmField var floatingButtonEnabled = true
    @JvmField var songTitleSubtitleEnabled = true
    @JvmField var orderedSongOriginal = true
    @JvmField var orderedVolumeMode = 0
    @JvmField var orderedVocalMode = 0
    @JvmField var voiceEngineEnabled = true
    @JvmField var voiceEngineVolume = 70
    @JvmField var lightMode = "自动"
    @JvmField var audioDelayMs = 0
    @JvmField var screenBrightness = 80
    @JvmField var screenMode = "适应屏幕"
    @JvmField var doubleScreenEnabled = false
    @JvmField var tableBroadcastEnabled = true
    @JvmField var tableBroadcastSeconds = 8
    @JvmField var tableBroadcastText = "欢迎光临"
    // ===== 均衡器（KtvEqualizer）=====
    @JvmField var eqEnabled = false
    @JvmField var eqPreset = "自定义"
    /** 各频段增益(dB)，逗号分隔；不同设备频段数可能不同，加载后会按实际频段数对齐。 */
    @JvmField var eqLevels = ""
    @JvmField var eqGlobalMix = false
    // ===== 局域网点歌：曲库与歌曲文件由电脑端服务提供 =====
    /** 电脑端点歌服务地址（`http://ip:port`）；为空时启动后自动在局域网里搜索。 */
    @JvmField var lanServerUrl = ""
    @JvmField var lanServerName = ""
    // ===== 局域网共享（SMB）：电视直连 NAS / 电脑共享取歌曲文件 =====
    /** 共享服务器（IP 或主机名）、端口、共享名、共享里放歌曲的目录（空 = 整个共享）。 */
    @JvmField var smbHost = ""
    @JvmField var smbPort = 445
    @JvmField var smbShare = ""
    @JvmField var smbPath = ""
    @JvmField var smbUser = ""
    @JvmField var smbPassword = ""
    @JvmField var smbDomain = ""
    /** 本机 SMB 代理的口令（首次启动随机生成后固定）：共享歌曲的下载地址靠它跨重启保持不变。 */
    @JvmField var smbProxyToken = ""
    @JvmField val orderQueue = mutableListOf<Song>()
    @JvmField val sangHistory = mutableListOf<Song>()
    @JvmField val scoreHistory = mutableListOf<String>()
    @JvmField val broadcastHistory = mutableListOf<String>()
    @JvmField val favoriteIds = LinkedHashSet<String>()
    /**
     * 收藏的歌曲快照：只存在于本机 state.json，**不依赖后端、不依赖扫描**。
     * App 重启后直接用这份快照就能列出来并点歌（有缓存播本地，没有就走共享/下载）。
     */
    @JvmField val favoriteSongs = mutableListOf<Song>()
    @JvmField val hiddenSongIds = LinkedHashSet<String>()
    @JvmField val playlists = mutableListOf<String>()
    @JvmField val playlistSongs = LinkedHashMap<String, MutableSet<String>>()

    fun load() {
        runCatching {
            if (!file.exists()) return@runCatching
            val root = JSONObject(file.readText())
            loopOne = root.optBoolean("loopOne", false)
            autoNext = root.optBoolean("autoNext", true)
            originalVocal = root.optBoolean("originalVocal", true)
            vocalChannelMode = root.optString("vocalChannelMode", "自动")
            musicVolume = root.optInt("musicVolume", DEFAULT_MUSIC_VOLUME)
            micVolume = root.optInt("micVolume", 70)
            tone = root.optInt("tone", 0)
            atmosphere = root.optString("atmosphere", "标准")
            singMode = root.optString("singMode", "普通演唱")
            recordEnabled = root.optBoolean("recordEnabled", true)
            scoreEnabled = root.optBoolean("scoreEnabled", true)
            lastScore = root.optInt("lastScore", 0)
            lastScoreSong = root.optString("lastScoreSong", "")
            marqueeEnabled = root.optBoolean("marqueeEnabled", true)
            marqueeText = root.optString("marqueeText", "欢迎使用灵动")
            playWhileDownloading = root.optBoolean("playWhileDownloading", false)
            clearDownloadsOnBoot = root.optBoolean("clearDownloadsOnBoot", false)
            autoFullscreenSeconds = root.optInt("autoFullscreenSeconds", 30)
            showUsbSongs = root.optBoolean("showUsbSongs", true)
            autoDeleteSongs = root.optBoolean("autoDeleteSongs", true)
            reserveStorageGb = root.optDouble("reserveStorageGb", 1.0).coerceIn(0.5, 64.0)
            floatingButtonEnabled = root.optBoolean("floatingButtonEnabled", true)
            songTitleSubtitleEnabled = root.optBoolean("songTitleSubtitleEnabled", true)
            orderedSongOriginal = root.optBoolean("orderedSongOriginal", true)
            orderedVolumeMode = root.optInt("orderedVolumeMode", 0)
            orderedVocalMode = root.optInt("orderedVocalMode", 0)
            voiceEngineEnabled = root.optBoolean("voiceEngineEnabled", true)
            voiceEngineVolume = root.optInt("voiceEngineVolume", 70)
            lightMode = root.optString("lightMode", "自动")
            audioDelayMs = root.optInt("audioDelayMs", 0)
            screenBrightness = root.optInt("screenBrightness", 80)
            screenMode = root.optString("screenMode", "适应屏幕")
            doubleScreenEnabled = root.optBoolean("doubleScreenEnabled", false)
            tableBroadcastEnabled = root.optBoolean("tableBroadcastEnabled", true)
            tableBroadcastSeconds = root.optInt("tableBroadcastSeconds", 8)
            tableBroadcastText = root.optString("tableBroadcastText", "欢迎光临")
            eqEnabled = root.optBoolean("eqEnabled", false)
            eqPreset = root.optString("eqPreset", "自定义")
            eqLevels = root.optString("eqLevels", "")
            eqGlobalMix = root.optBoolean("eqGlobalMix", false)
            lanServerUrl = root.optString("lanServerUrl", "")
            lanServerName = root.optString("lanServerName", "")
            smbHost = root.optString("smbHost", "")
            smbPort = root.optInt("smbPort", 445)
            smbShare = root.optString("smbShare", "")
            smbPath = root.optString("smbPath", "")
            smbUser = root.optString("smbUser", "")
            smbPassword = root.optString("smbPassword", "")
            smbDomain = root.optString("smbDomain", "")
            smbProxyToken = root.optString("smbProxyToken", "")
            readSongs(root.optJSONArray("orderQueue"), orderQueue)
            readSongs(root.optJSONArray("sangHistory"), sangHistory)
            root.optJSONArray("scoreHistory").copyStringsTo(scoreHistory)
            root.optJSONArray("broadcastHistory").copyStringsTo(broadcastHistory)
            root.optJSONArray("favoriteIds").copyStringsTo(favoriteIds)
            readSongs(root.optJSONArray("favorites"), favoriteSongs)
            root.optJSONArray("hiddenSongIds").copyStringsTo(hiddenSongIds)
            root.optJSONArray("playlists").copyStringsTo(playlists)
            root.optJSONObject("playlistSongs")?.let { map ->
                map.names()?.let { names ->
                    repeat(names.length()) {
                        val name = names.optString(it)
                        val values = LinkedHashSet<String>()
                        map.optJSONArray(name).copyStringsTo(values)
                        playlistSongs[name] = values
                    }
                }
            }
        }
        // 默认值迁移(v1.2.5+):原唱默认 伴唱→原唱、自动全屏 0→30 秒、点播歌曲原伴唱 伴唱→原唱。
        // 仅当旧数据仍是旧默认值时升级为新默认;已在设置里手动改过的值不受影响。
        if (!originalVocal) originalVocal = true
        if (autoFullscreenSeconds == 0) autoFullscreenSeconds = 30
        if (!orderedSongOriginal) orderedSongOriginal = true
        ensureDefaultPlaylists()
    }

    fun save() {
        writeSnapshot(snapshotJson())
    }

    fun snapshotJson(): String = runCatching {
            val root = JSONObject().apply {
                put("loopOne", loopOne)
                put("autoNext", autoNext)
                put("originalVocal", originalVocal)
                put("vocalChannelMode", vocalChannelMode)
                put("musicVolume", musicVolume)
                put("micVolume", micVolume)
                put("tone", tone)
                put("atmosphere", atmosphere)
                put("singMode", singMode)
                put("recordEnabled", recordEnabled)
                put("scoreEnabled", scoreEnabled)
                put("lastScore", lastScore)
                put("lastScoreSong", lastScoreSong)
                put("marqueeEnabled", marqueeEnabled)
                put("marqueeText", marqueeText)
                put("playWhileDownloading", playWhileDownloading)
                put("clearDownloadsOnBoot", clearDownloadsOnBoot)
                put("autoFullscreenSeconds", autoFullscreenSeconds)
                put("showUsbSongs", showUsbSongs)
                put("autoDeleteSongs", autoDeleteSongs)
                put("reserveStorageGb", reserveStorageGb)
                put("floatingButtonEnabled", floatingButtonEnabled)
                put("songTitleSubtitleEnabled", songTitleSubtitleEnabled)
                put("orderedSongOriginal", orderedSongOriginal)
                put("orderedVolumeMode", orderedVolumeMode)
                put("orderedVocalMode", orderedVocalMode)
                put("voiceEngineEnabled", voiceEngineEnabled)
                put("voiceEngineVolume", voiceEngineVolume)
                put("lightMode", lightMode)
                put("audioDelayMs", audioDelayMs)
                put("screenBrightness", screenBrightness)
                put("screenMode", screenMode)
                put("doubleScreenEnabled", doubleScreenEnabled)
                put("tableBroadcastEnabled", tableBroadcastEnabled)
                put("tableBroadcastSeconds", tableBroadcastSeconds)
                put("tableBroadcastText", tableBroadcastText)
                put("eqEnabled", eqEnabled)
                put("eqPreset", eqPreset)
                put("eqLevels", eqLevels)
                put("eqGlobalMix", eqGlobalMix)
                put("lanServerUrl", lanServerUrl)
                put("lanServerName", lanServerName)
                put("smbHost", smbHost)
                put("smbPort", smbPort)
                put("smbShare", smbShare)
                put("smbPath", smbPath)
                put("smbUser", smbUser)
                put("smbPassword", smbPassword)
                put("smbDomain", smbDomain)
                put("smbProxyToken", smbProxyToken)
                put("orderQueue", writeSongs(orderQueue))
                put("sangHistory", writeSongs(sangHistory))
                put("scoreHistory", JSONArray(scoreHistory.take(100)))
                put("broadcastHistory", JSONArray(broadcastHistory.take(100)))
                put("favoriteIds", JSONArray(favoriteIds.toList()))
                put("favorites", writeSongs(favoriteSongs))
                put("hiddenSongIds", JSONArray(hiddenSongIds.toList()))
                put("playlists", JSONArray(playlists))
                put("playlistSongs", JSONObject().apply {
                    playlistSongs.forEach { (name, ids) -> put(name, JSONArray(ids.toList())) }
                })
            }
            root.toString(2)
        }.getOrDefault("{}")

    fun writeSnapshot(snapshot: String) {
        runCatching {
            file.parentFile?.mkdirs()
            file.writeText(snapshot)
        }
    }

    /**
     * 收藏 / 取消收藏。纯本地操作：不查后端、不触发下载，只改本机状态。
     * 收藏时把整首歌快照存进 [favoriteSongs]，重启后不依赖任何扫描也能列出来。
     * 判定同一首优先用文件名（快照里可能没有 path / id）。
     */
    fun toggleFavorite(song: Song): Boolean {
        val key = stableId(song)
        val name = song.filename
        val index = favoriteSongs.indexOfFirst {
            stableId(it) == key || (name != null && it.filename == name)
        }
        if (index >= 0) {
            favoriteSongs.removeAt(index)
            favoriteIds.remove(key)
            return false
        }
        favoriteSongs.add(0, song)
        favoriteIds.add(key)
        return true
    }

    fun isFavorite(song: Song): Boolean {
        if (stableId(song) in favoriteIds) return true
        val name = song.filename ?: return false
        return favoriteSongs.any { it.filename == name }
    }

    fun togglePlaylistSong(playlist: String, song: Song): Boolean = toggleId(songsInPlaylist(playlist), stableId(song))

    fun isInPlaylist(playlist: String, song: Song): Boolean = stableId(song) in songsInPlaylist(playlist)

    fun songsInPlaylist(playlist: String): MutableSet<String> = playlistSongs.getOrPut(playlist) { LinkedHashSet() }

    private fun ensureDefaultPlaylists() {
        listOf("我的收藏", "常唱歌曲").forEach { if (it !in playlists) playlists += it }
        playlists.forEach(::songsInPlaylist)
    }

    private fun toggleId(ids: MutableSet<String>, id: String): Boolean = if (ids.remove(id)) false else ids.add(id)

    companion object {
        /**
         * App 内部输出音量默认值(%)。
         *
         * 三处音量入口（播放界面-调音、声音设置-歌曲最大音量、远程控制-音乐音量）共用它；
         * 远程页面 `assets/mobile/{index.html,app.js}` 里的默认值需与之保持一致。
         */
        const val DEFAULT_MUSIC_VOLUME = 85

        @JvmStatic
        fun stableId(song: Song): String = song.id?.takeIf(String::isNotEmpty)
            ?: song.path?.takeIf(String::isNotEmpty)
            ?: "${song.title}|${song.singer}"

        private fun readSongs(array: JSONArray?, out: MutableList<Song>) {
            out.clear()
            if (array == null) return
            repeat(array.length()) { out += Song.fromJson(array.getJSONObject(it)) }
        }

        private fun writeSongs(songs: List<Song>): JSONArray = JSONArray().apply {
            songs.take(200).forEach { put(it.toJson()) }
        }

        private fun JSONArray?.copyStringsTo(out: MutableCollection<String>) {
            if (this == null) return
            repeat(length()) { out += optString(it) }
        }
    }
}
