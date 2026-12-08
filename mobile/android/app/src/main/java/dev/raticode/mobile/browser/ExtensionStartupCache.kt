package dev.raticode.mobile.browser

import java.io.File

/**
 * GeckoView keeps each extension's manifest, locales and permissions in `startupCache/webext.sc.lz4` in its profile
 * (`files/mozilla/<profile>`). An extension removed in one app session and added again in a later one read its old
 * entry, and its toolbar popup then opened as a blank page that never loaded. Removing an extension marks the cache
 * stale; the next start deletes it before Gecko reads it, and Gecko builds it again. The first start with this check
 * also deletes it once, for removals made before it existed.
 */
internal object ExtensionStartupCache {
    const val MARK = "gecko-extension-removed"
    const val CHECKED = "gecko-extension-cache-checked"
    const val CACHE = "startupCache/webext.sc.lz4"

    /** Called once Gecko has removed an extension. The running Gecko still holds the cache, so it is left alone now. */
    fun markStale(filesDir: File) {
        File(filesDir, MARK).createNewFile()
    }

    /** Before Gecko starts: deletes every profile's extension startup cache if it may be stale. True if it did. */
    fun clearIfStale(filesDir: File): Boolean {
        val mark = File(filesDir, MARK)
        val checked = File(filesDir, CHECKED)
        if (!mark.exists() && checked.exists()) return false
        File(filesDir, "mozilla").listFiles()?.forEach { profile -> File(profile, CACHE).delete() }
        mark.delete()
        checked.createNewFile()
        return true
    }
}
