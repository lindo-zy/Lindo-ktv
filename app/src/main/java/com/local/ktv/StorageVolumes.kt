package com.local.ktv

import android.content.Context
import android.os.Build
import android.os.storage.StorageManager
import android.os.storage.StorageVolume
import android.util.Log
import androidx.annotation.RequiresApi
import java.io.File

/**
 * 外置存储卷（U 盘 / SD 卡）挂载点发现。
 *
 * 背景：不同 ROM 的 U 盘挂载位置并不统一。实测的 MSD6886（Android 8.0）电视盒子把 U 盘
 * 挂在 `/mnt/usb/<UUID>`，`/storage` 下只有 `emulated` 与 `self`；而早期实现只枚举
 * `/storage`，导致 U 盘明明挂载成功、App 里却一首歌都扫不到。
 *
 * 这里按「多来源合并 + canonicalPath 去重」收集卷根：
 * 1. `/storage`、`/mnt/usb`、`/mnt/media_rw` 下的子目录（覆盖 AOSP 与常见方案商）；
 * 2. 老 ROM 的固定路径（`/mnt/udisk`、`/mnt/usbhost1`、`/mnt/sda1` 等）；
 * 3. `StorageManager.getStorageVolumes()`（API 24+），部分 ROM 不把 U 盘暴露到 /storage；
 * 4. `getExternalFilesDirs()` 反推卷根（API 19+，兜底）。
 *
 * 只做路径探测，不申请权限；调用方需已获得 READ_EXTERNAL_STORAGE。
 */
object StorageVolumes {
    private const val TAG = "StorageVolumes"

    /** 卷容器目录：其子目录才是各卷根。 */
    private val CONTAINER_PATHS = arrayOf("/storage", "/mnt/usb", "/mnt/media_rw")

    /** 方案商/老 ROM 的固定挂载点（存在即收）。 */
    private val FIXED_PATHS = arrayOf(
        "/mnt/udisk", "/mnt/udisk1", "/mnt/udisk2",
        "/mnt/usbhost1", "/mnt/usbhost2", "/mnt/usbhost3", "/mnt/usbhost4",
        "/mnt/sda", "/mnt/sda1", "/mnt/sdb", "/mnt/sdb1",
        "/mnt/external_sd", "/mnt/extsd", "/mnt/ext_sd",
        "/mnt/usb_storage", "/mnt/usbstorage", "/mnt/USB",
        "/mnt/usb0", "/mnt/usb1",
    )

    /** 所有可读的卷根目录（去重、已排除内置存储）。 */
    fun roots(context: Context?): List<File> {
        val found = LinkedHashMap<String, File>()

        fun add(dir: File?) {
            if (dir == null) return
            val name = dir.name
            if (name.isEmpty() || name == "emulated" || name == "self" || name == "sdcard0") return
            val readable = runCatching {
                dir.isDirectory && dir.canRead()
            }.getOrDefault(false)
            if (!readable) return
            val path = runCatching { dir.canonicalPath }.getOrElse { dir.absolutePath }
            // 内置存储及其别名不属于外置卷
            if (path.contains("/emulated/") || path.endsWith("/emulated")) return
            if (!found.containsKey(path)) found[path] = dir
        }

        CONTAINER_PATHS.forEach { path ->
            runCatching { File(path).listFiles() }.getOrNull()?.forEach { add(it) }
        }
        FIXED_PATHS.forEach { add(File(it)) }

        runCatching {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.N) {
                val manager = context?.getSystemService(Context.STORAGE_SERVICE) as? StorageManager
                manager?.storageVolumes.orEmpty().forEach { volume ->
                    if (!volume.isPrimary) add(volumeDirectory(volume))
                }
            }
        }.onFailure { Log.w(TAG, "enumerate StorageManager volumes failed", it) }

        // 兜底：App 能拿到外部 files 目录的卷，其卷根一定可访问
        runCatching {
            context?.getExternalFilesDirs(null).orEmpty().forEach { add(volumeRootOf(it)) }
        }

        return found.values.toList()
    }

    /** `/storage/UUID/Android/data/<pkg>/files` → `/storage/UUID`。 */
    private fun volumeRootOf(dir: File?): File? {
        if (dir == null) return null
        val path = dir.absolutePath
        val marker = path.indexOf("/Android/")
        return if (marker > 0) File(path.substring(0, marker)) else null
    }

    /** StorageVolume → 卷根目录。API 30 起有公开 API，之前只能反射隐藏方法。 */
    @RequiresApi(Build.VERSION_CODES.N)
    private fun volumeDirectory(volume: StorageVolume): File? {
        if (Build.VERSION.SDK_INT >= 30) {
            return runCatching { volume.directory }.getOrNull()
        }
        return runCatching {
            StorageVolume::class.java.getMethod("getPathFile").invoke(volume) as? File
        }.getOrElse {
            runCatching {
                val path = StorageVolume::class.java.getMethod("getPath").invoke(volume) as? String
                path?.takeIf(String::isNotEmpty)?.let(::File)
            }.getOrNull()
        }
    }
}
