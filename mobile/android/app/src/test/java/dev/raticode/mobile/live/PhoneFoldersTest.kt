package dev.raticode.mobile.live

import org.junit.Assert.assertEquals
import org.junit.Test

class PhoneFoldersTest {
    private val dir = "vnd.android.document/directory"
    private fun file(name: String, size: Long? = 10, modified: Long = 0) = PhoneEntry("id-$name", name, "text/plain", size, modified)
    private fun folder(name: String) = PhoneEntry("id-$name", name, dir, null, 0)

    @Test fun foldersComeFirstThenNamesInReadingOrder() {
        val sorted = PhoneFolders.sorted(listOf(file("b.txt"), folder("Zed"), file("A.txt"), folder("alpha"), file("a.txt")))
        assertEquals(listOf("alpha", "Zed", "A.txt", "a.txt", "b.txt"), sorted.map { it.name })
    }

    @Test fun namesThatCantBeShownAreLeftOut() {
        val shown = PhoneFolders.shown(listOf(file(""), file("a/b"), file("."), file(".."), file("notes.md")))
        assertEquals(listOf("notes.md"), shown.map { it.name })
    }

    @Test fun rowsSayWhatEachEntryIs() {
        val now = java.time.Instant.parse("2026-12-09T12:00:00Z").toEpochMilli()
        assertEquals("Folder", PhoneFolders.detail(folder("Docs"), now))
        assertEquals("2 KB", PhoneFolders.detail(file("a.txt", size = 2048), now))
        assertEquals("", PhoneFolders.detail(file("a.txt", size = null), now))
        val earlier = java.time.Instant.parse("2025-03-01T12:00:00Z").toEpochMilli()
        assertEquals("2 KB · Mar 1, 2025", PhoneFolders.detail(file("a.txt", size = 2048, modified = earlier), now))
    }
}
