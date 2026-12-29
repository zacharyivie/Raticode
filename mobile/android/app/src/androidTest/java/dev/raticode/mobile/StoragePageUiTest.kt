package dev.raticode.mobile

import androidx.compose.foundation.layout.*
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createComposeRule
import dev.raticode.mobile.live.PhoneStorage
import dev.raticode.mobile.live.StreamCache
import dev.raticode.mobile.ui.*
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test

/** More › Storage: what fills the phone, removing any of it, and the limit the user sets. */
class StoragePageUiTest {
    @get:Rule val compose = createComposeRule()
    private val gb = 1L shl 30
    private val now = System.currentTimeMillis()

    @Test fun filesAreSeenRemovedAndLimited() {
        var use by mutableStateOf(PhoneStorage.Use(listOf(
            StreamCache.Kept("a", "Caretaker boss fight, full run.mp4", 3 * gb + gb / 5, 3 * gb + gb / 5, now - 3_600_000),
            StreamCache.Kept("b", "podcast-episode-42.mp3", 80L shl 20, 96L shl 20, now - 86_400_000),
            StreamCache.Kept("c", "Quarterly report.pdf", 12L shl 20, 340L shl 20, now - 5 * 86_400_000L)), 21L shl 20, 4L shl 20, 9L shl 20, 84 * gb, 2 * gb))
        val sent = listOf(dev.raticode.mobile.live.LiveClient.LiveFile("s", "", "IMG_2041.jpg", "available", "upload", 4L shl 20, 4L shl 20))
        var limit by mutableLongStateOf(PhoneStorage.NO_LIMIT)
        val removed = mutableListOf<String>()
        compose.setContent { RaticodeTheme { Surface(Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.background) {
            Box(Modifier.safeDrawingPadding()) { StorageContent(use, storedFiles(use, sent, now), limit, {}, { limit = it },
                { gone -> removed += gone.map { it.id }; use = use.copy(files = use.files.filter { it.key !in removed }) }, { use = use.copy(previews = 0) }, { use = use.copy(opened = 0) }, {}) }
        } } }
        compose.onNodeWithTag("storageLimit").assertTextEquals("No limit")
        compose.onNodeWithText("12.0 MB of 340.0 MB", substring = true).assertExists()
        compose.waitForIdle(); Thread.sleep(2000)
        Screenshots.take("storage-no-limit.png")
        // A limit above what is used is set at once; a lower one says what it removes first.
        val choices = PhoneStorage.choices(use.total + use.free, limit)
        fun slide(bytes: Long) = compose.onNodeWithTag("storageSlider").performSemanticsAction(SemanticsActions.SetProgress) { it(choices.indexOf(bytes).toFloat()) }
        slide(10 * gb); compose.waitForIdle()
        assertEquals(10 * gb, limit)
        compose.onNodeWithTag("storageLimit").assertTextEquals("10 GB")
        Screenshots.take("storage-limit.png")
        slide(gb); compose.waitForIdle()
        assertEquals(10 * gb, limit)
        compose.onNodeWithText("Lower the limit to 1 GB?").assertExists()
        Screenshots.take("storage-lower.png")
        compose.onNodeWithTag("confirmLimit").performClick()
        assertEquals(gb, limit)
        compose.onNodeWithContentDescription("Remove podcast-episode-42.mp3").performClick()
        compose.onNodeWithTag("confirmRemove").performClick(); compose.waitForIdle()
        assertEquals(listOf("b"), removed)
        compose.onNodeWithTag("stored:podcast-episode-42.mp3").assertDoesNotExist()
        compose.onNodeWithTag("removeAllFiles").performClick()
        compose.onNodeWithText("Remove all 3 files?").assertExists()
        compose.onNodeWithTag("confirmRemove").performClick(); compose.waitForIdle()
        assertEquals(setOf("a", "b", "c", "s"), removed.toSet())
        compose.onNodeWithTag("storagePage").performScrollToNode(hasContentDescription("Clear Thumbnails and previews"))
        compose.onNodeWithContentDescription("Clear Thumbnails and previews").performClick(); compose.waitForIdle()
        assertEquals(0L, use.previews)
    }
}
