package dev.raticode.mobile

import android.graphics.Bitmap
import android.graphics.Canvas
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createComposeRule
import dev.raticode.mobile.ui.*
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test

/** The full-screen pictures of one message: arrows and swipes step through them, wrapping, with "n of m" in the bar. */
class PictureGalleryUiTest {
    @get:Rule val compose = createComposeRule()

    private fun picture(color: Int) = Bitmap.createBitmap(64, 48, Bitmap.Config.ARGB_8888).also { Canvas(it).drawColor(color) }

    @Test fun arrowsAndSwipesStepThroughEveryPictureAndWrap() {
        val names = listOf("first.png", "second.png", "third.png")
        val pictures = listOf(android.graphics.Color.RED, android.graphics.Color.GREEN, android.graphics.Color.BLUE).map(::picture)
        val opened = mutableListOf<String>()
        var open by mutableStateOf(true)
        compose.setContent {
            MaterialTheme {
                if (open) PictureGalleryViewer(names, start = 1, onClose = { open = false }, ready = { true }, poster = { null },
                    load = { index, done -> done(pictures[index]) }) { index ->
                    TextButton(onClick = { opened += names[index] }) { Text("Open") }
                }
            }
        }
        fun position() = compose.onNodeWithTag("galleryPosition", useUnmergedTree = true)
        position().assertTextEquals("2 of 3")
        compose.onNodeWithContentDescription("Next picture").performClick()
        compose.waitForIdle()
        position().assertTextEquals("3 of 3")
        // Next on the last picture goes back to the first.
        compose.onNodeWithContentDescription("Next picture").performClick()
        compose.waitForIdle()
        position().assertTextEquals("1 of 3")
        compose.onNodeWithContentDescription("Previous picture").performClick()
        compose.waitForIdle()
        position().assertTextEquals("3 of 3")
        // A swipe turns the page too.
        compose.onNodeWithTag("pictureGallery").performTouchInput { swipeRight() }
        compose.waitForIdle()
        position().assertTextEquals("2 of 3")
        compose.onNodeWithContentDescription("second.png").assertExists()
        // The bar's buttons act on the picture shown.
        compose.onNodeWithText("Open").performClick()
        assertEquals(listOf("second.png"), opened)
        compose.onNodeWithContentDescription("Close").performClick()
        compose.waitForIdle()
        assertFalse(open)
    }

    @Test fun aSinglePictureShowsNoArrowsOrCount() {
        compose.setContent {
            MaterialTheme {
                PictureGalleryViewer(listOf("only.png"), start = 0, onClose = {}, ready = { true }, poster = { null },
                    load = { _, done -> done(picture(android.graphics.Color.GRAY)) })
            }
        }
        compose.onNodeWithContentDescription("only.png").assertExists()
        compose.onAllNodesWithContentDescription("Next picture").assertCountEquals(0)
        compose.onAllNodesWithContentDescription("Previous picture").assertCountEquals(0)
        compose.onAllNodesWithTag("galleryPosition", useUnmergedTree = true).assertCountEquals(0)
    }
}
