package dev.raticode.mobile.browser

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.File

/**
 * An extension removed in one session and added again in the next opened a blank popup until Gecko's extension startup
 * cache was deleted (reproduced on an Android 16 emulator with uBlock Origin). Only that cache goes, and only after a removal.
 */
class ExtensionStartupCacheTest {
    @get:Rule val folder = TemporaryFolder()

    private fun profile(files: File, name: String): File = File(files, "mozilla/$name/startupCache").apply { mkdirs() }.let { cache ->
        File(cache, "webext.sc.lz4").writeText("old entries")
        File(cache, "scriptCache-current.bin").writeText("scripts")
        cache.parentFile!!
    }

    /** A phone that has started Gecko since this check came in, so only a removal counts. */
    private fun checkedBefore(files: File) = File(files, ExtensionStartupCache.CHECKED).createNewFile()

    @Test fun aRemovalDeletesEveryProfilesExtensionCacheAtTheNextStartOnly() {
        val files = folder.root
        val one = profile(files, "a.default")
        val two = profile(files, "b.default")
        checkedBefore(files)
        ExtensionStartupCache.markStale(files)
        assertTrue("the running Gecko keeps its cache", File(one, ExtensionStartupCache.CACHE).exists())

        assertTrue(ExtensionStartupCache.clearIfStale(files))
        assertFalse(File(one, ExtensionStartupCache.CACHE).exists())
        assertFalse(File(two, ExtensionStartupCache.CACHE).exists())
        assertEquals("other caches stay", "scripts", File(one, "startupCache/scriptCache-current.bin").readText())
        assertFalse("the mark is used once", File(files, ExtensionStartupCache.MARK).exists())

        // Gecko writes a fresh cache; later starts keep it.
        File(one, ExtensionStartupCache.CACHE).writeText("new entries")
        assertFalse(ExtensionStartupCache.clearIfStale(files))
        assertEquals("new entries", File(one, ExtensionStartupCache.CACHE).readText())
    }

    @Test fun withoutARemovalTheCacheIsKept() {
        val files = folder.root
        val one = profile(files, "a.default")
        checkedBefore(files)
        assertFalse(ExtensionStartupCache.clearIfStale(files))
        assertEquals("old entries", File(one, ExtensionStartupCache.CACHE).readText())
    }

    @Test fun theFirstStartWithTheCheckClearsOnceForEarlierRemovals() {
        val files = folder.root
        val one = profile(files, "a.default")
        assertTrue(ExtensionStartupCache.clearIfStale(files))
        assertFalse(File(one, ExtensionStartupCache.CACHE).exists())
        File(one, ExtensionStartupCache.CACHE).writeText("new entries")
        assertFalse(ExtensionStartupCache.clearIfStale(files))
        assertEquals("new entries", File(one, ExtensionStartupCache.CACHE).readText())
    }

    @Test fun aMarkBeforeGeckoMadeAProfileIsHarmless() {
        val files = folder.root
        ExtensionStartupCache.markStale(files)
        assertTrue(ExtensionStartupCache.clearIfStale(files))
        assertFalse(File(files, ExtensionStartupCache.MARK).exists())
    }
}
