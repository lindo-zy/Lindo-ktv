package com.local.ktv

import android.util.Log
import org.json.JSONArray
import java.io.File
import java.util.Locale

class SongLibrary {
    @JvmField val rootDir = AppPaths.songsDir
    @JvmField val importDir = AppPaths.importDir
    private val indexFile = AppPaths.catalogFile
    private data class LocalScan(val songs: List<Song>, val volumeReport: List<String>)

    @Volatile private var localScan = LocalScan(emptyList(), emptyList())
    private val remoteSongs = mutableListOf<Song>()

    /** 共享（SMB）加歌的来源：扫描完成后提供按「歌手+歌名」命名的歌曲。 */
    @Volatile var smbSongsProvider: (() -> List<Song>)? = null

    /** 上次扫描时各外置卷的识别结果（诊断用，展示在「存储信息」里）。 */
    val volumeReport: List<String> get() = localScan.volumeReport

    /** 曲库查询：只走局域网里电脑端的点歌服务（见 [SongCatalog]）。 */
    @JvmField val catalog = SongCatalog()

    fun ensureDirs() {
        rootDir.mkdirs()
        importDir.mkdirs()
        indexFile.parentFile?.mkdirs()
    }

    fun catalogFile(): File = indexFile

    fun scanLocal(): List<Song> {
        ensureDirs()
        val songs = mutableListOf<Song>()
        val visited = HashSet<String>()
        val report = mutableListOf<String>()
        scanDir(rootDir, songs, visited)
        scanDir(importDir, songs, visited)
        // U 盘挂载点因 ROM 而异（/storage、/mnt/usb、/mnt/media_rw…），统一交给 StorageVolumes 发现
        for (root in StorageVolumes.roots(AppPaths.appContext)) {
            val counts = LinkedHashMap<String, Int>()
            for (name in listOf("KTV", "songs", "maidongktv/video/cloud-song")) {
                val dir = File(root, name)
                if (!dir.isDirectory) continue
                val before = songs.size
                scanDir(dir, songs, visited)
                counts[name] = songs.size - before
            }
            report += if (counts.isEmpty()) {
                "${root.name}（${root.absolutePath}）：未找到歌曲目录"
            } else {
                "${root.name}（${root.absolutePath}）：" +
                    counts.entries.joinToString("、") { "${it.key} ${it.value} 首" }
            }
        }
        songs.sortBy { it.title.orEmpty().lowercase(Locale.ROOT) }
        localScan = LocalScan(songs, report)
        Log.i(
            "SongLibrary",
            "scanLocal local=${songs.size} volumes=" + report.joinToString(" | ").ifEmpty { "(none)" },
        )
        return songs
    }

    fun loadCachedRemote(): List<Song> {
        remoteSongs.clear()
        runCatching {
            if (indexFile.exists()) {
                val array = JSONArray(indexFile.readText())
                repeat(array.length()) { remoteSongs += Song.remote(array.getJSONObject(it)) }
            }
        }
        return remoteSongs.toList()
    }

    fun saveRemote(array: JSONArray) {
        ensureDirs()
        indexFile.writeText(array.toString(2))
        loadCachedRemote()
    }

    fun clearRemoteCache(): Boolean {
        remoteSongs.clear()
        return indexFile.exists() && indexFile.delete()
    }

    fun allSongs(): List<Song> = localScan.songs + (smbSongsProvider?.invoke() ?: emptyList()) + remoteSongs

    fun categories(): List<String> = linkedSetOf("全部").apply {
        allSongs().forEach { add(it.category?.takeIf(String::isNotEmpty) ?: "其他") }
    }.toList()

    fun languages(): List<String> = linkedSetOf("全部").apply {
        allSongs().forEach { add(it.language?.takeIf(String::isNotEmpty) ?: "其他") }
    }.toList()

    fun singers(): List<String> = linkedSetOf<String>().apply {
        allSongs().forEach { add(it.singer?.takeIf(String::isNotEmpty) ?: "未知歌手") }
    }.toList()

    fun targetFor(song: Song): File {
        val clean = "${song.singer}-${song.title}".replace(Regex("[\\\\/:*?\"<>|]"), "_")
        val raw = song.downloadUrl?.takeIf { it.isNotEmpty() } ?: song.smbPath.orEmpty()
        val dot = raw.lastIndexOf('.')
        val query = raw.indexOf('?', dot.coerceAtLeast(0))
        val candidate = if (dot >= 0) raw.substring(dot, if (query > dot) query else raw.length) else ".mp4"
        val extension = candidate.takeIf { it.length <= 8 && '/' !in it } ?: ".mp4"
        return File(rootDir, clean + extension)
    }

    private fun scanDir(dir: File, songs: MutableList<Song>, visited: MutableSet<String>) {
        val path = runCatching { dir.canonicalPath }.getOrElse { dir.absolutePath }
        if (!visited.add(path)) return
        dir.listFiles().orEmpty().forEach { file ->
            // 跳过隐藏项：含 macOS 在 FAT32 上生成的 ._xxx.mp4（AppleDouble，4KB 假文件）
            if (file.name.startsWith(".")) return@forEach
            when {
                file.isDirectory -> scanDir(file, songs, visited)
                file.isFile && isMedia(file.name) -> songs += Song.local(file.absolutePath, file.name)
            }
        }
    }

    private fun isMedia(name: String): Boolean {
        val lower = name.lowercase(Locale.ROOT)
        return listOf(".mp4", ".mkv", ".avi", ".mp3", ".flac", ".wav", ".ts").any(lower::endsWith)
    }
}
