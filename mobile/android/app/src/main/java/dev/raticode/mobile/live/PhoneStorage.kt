package dev.raticode.mobile.live

import android.content.Context
import android.os.Process
import android.os.storage.StorageManager
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.setValue
import androidx.core.content.edit
import dev.raticode.mobile.data.OpenedFiles
import java.io.File

/**
 * How much of this phone Raticode's files may fill, chosen by the user in More › Storage, and what fills it now: parts
 * of desktop files read over file streams ([StreamCache]), files sent or received whole ([stored] bytes), and copies
 * handed to other apps. At the limit the files used longest ago make way by themselves; they stay on the computer and
 * open from there again. Without a limit Raticode fills whatever is free, less [StreamCache.KEEP_FREE] for the phone.
 */
class PhoneStorage(private val context: Context, private val cache: StreamCache, private val stored: () -> Long) {
    /** What fills the phone. [rest] is everything else of Raticode's: the app, its browser and voice models. */
    data class Use(val files: List<StreamCache.Kept>, val previews: Long, val stored: Long, val opened: Long, val free: Long, val rest: Long?) {
        val total get() = files.sumOf { it.bytes } + previews + stored
    }

    private val prefs = context.getSharedPreferences("phone_storage", Context.MODE_PRIVATE)
    /** Bytes Raticode's files may fill, or [NO_LIMIT]. */
    var limit by mutableLongStateOf(prefs.getLong(LIMIT, NO_LIMIT)); private set

    init { cache.limit = { if (limit == NO_LIMIT) NO_LIMIT else limit - stored() } }

    /** Sets the limit and removes what no longer fits. Blocks. */
    fun limit(bytes: Long) {
        limit = bytes
        prefs.edit { if (bytes == NO_LIMIT) remove(LIMIT) else putLong(LIMIT, bytes) }
        cache.trim()
    }

    /** Reads what is stored. Blocks. */
    fun use(): Use {
        val files = cache.kept()
        val opened = OpenedFiles.directory(context.cacheDir).walkBottomUp().filter(File::isFile).sumOf(File::length)
        val whole = stored()
        val mine = cache.total()
        return Use(files, (mine - files.sumOf { it.bytes }).coerceAtLeast(0), whole, opened, context.cacheDir.usableSpace,
            everything()?.let { (it - mine - whole - opened).coerceAtLeast(0) })
    }

    fun remove(keys: Collection<String>) = cache.remove(keys)
    fun removePreviews() = cache.removePreviews()
    fun removeOpened() = OpenedFiles.cleanup(context.cacheDir, keepMillis = 0)

    /** The app and all its data, as Android counts them; an app may always ask about itself. */
    private fun everything(): Long? = runCatching {
        val stats = context.getSystemService(android.app.usage.StorageStatsManager::class.java)
            .queryStatsForPackage(StorageManager.UUID_DEFAULT, context.packageName, Process.myUserHandle())
        stats.appBytes + stats.dataBytes
    }.getOrNull()

    companion object {
        const val NO_LIMIT = Long.MAX_VALUE
        private const val LIMIT = "limit"
        private const val GB = 1L shl 30
        private val SIZES = listOf(1L, 2, 3, 5, 8, 10, 15, 20, 30, 50, 75, 100, 150, 200, 300, 500, 750, 1000).map { it * GB }

        /** The limits to choose from on a phone where Raticode could fill [most] bytes, with [current] and no limit last. */
        fun choices(most: Long, current: Long): List<Long> =
            (listOf(GB / 2) + SIZES.filter { it < most } + current + NO_LIMIT).distinct().sorted()

        /** A file's real size on disk: a video read in the middle leaves holes that fill nothing. */
        fun occupied(file: File): Long = runCatching { android.system.Os.stat(file.path).st_blocks * 512 }.getOrDefault(0)
    }
}
