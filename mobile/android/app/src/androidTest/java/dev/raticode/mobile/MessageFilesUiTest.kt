package dev.raticode.mobile

import android.graphics.Bitmap
import android.graphics.Canvas
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.material3.Surface
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createComposeRule
import dev.raticode.mobile.live.*
import dev.raticode.mobile.ui.*
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test

/**
 * A message's own files and the files it links, grouped as on the desktop: equal picture tiles, then rows, then the
 * files that are gone, with the pictures opening as one set to step through. Stand-in hosts play the phone's files.
 */
class MessageFilesUiTest {
    @get:Rule val compose = createComposeRule()

    private val picture = Bitmap.createBitmap(64, 48, Bitmap.Config.ARGB_8888).also { Canvas(it).drawColor(android.graphics.Color.MAGENTA) }
    private fun tilesInGrid() = compose.onAllNodes(hasTestTag("attachmentTile") and hasAnyAncestor(hasTestTag("attachmentGrid"))).fetchSemanticsNodes().size

    @Test fun attachedFilesGroupAndTheirPicturesOpenAsOneSet() {
        val held = listOf(LiveClient.LiveFile("f0", "rem", "first.png", "available", "upload", 2048, 2048),
            LiveClient.LiveFile("f1", "rem", "notes.md", "available", "upload", 900, 900),
            LiveClient.LiveFile("f2", "rem", "second.png", "available", "upload", 2048, 2048))
        val opened = mutableListOf<String>()
        val host = AttachmentHost(files = { held }, previews = { mapOf("f0" to MediaPreview.Ready(picture), "f2" to MediaPreview.Ready(picture)) },
            requestPreview = {}, openImage = { _, done -> done(picture) }, readMedia = { _, done -> done(null) }, readText = { _, done -> done(null) },
            open = { _, name -> opened += name }, fetches = { mapOf("g" to RemAttachments.Fetch.Gone) })
        compose.setContent {
            RaticodeTheme {
                CompositionLocalProvider(LocalAttachments provides host) {
                    Surface(Modifier.fillMaxSize()) {
                        MessageAttachments(listOf(RemFile("f0", "first.png", 2048), RemFile("g", "proving.png", 10), RemFile("f1", "notes.md", 900),
                            RemFile("f2", "second.png", 2048)), messageId = "m1")
                    }
                }
            }
        }
        // The two pictures share the grid; the notes are a row; the file gone from the computer is one quiet line.
        assertEquals(2, tilesInGrid())
        compose.onNodeWithContentDescription("notes.md, MD · 900 B").assertIsDisplayed()
        compose.onNodeWithTag("remGoneFiles").assertTextEquals("No longer available: proving.png")
        // It gets no tile of its own: a tile reads "name, size".
        assertEquals(0, compose.onAllNodesWithContentDescription("proving.png, ", substring = true).fetchSemanticsNodes().size)

        compose.onNodeWithContentDescription("second.png, PNG · 2 KB").performClick()
        compose.onNodeWithTag("galleryPosition", useUnmergedTree = true).assertTextEquals("2 of 2")
        compose.onNodeWithContentDescription("Next picture").performClick()
        compose.waitForIdle()
        compose.onNodeWithTag("galleryPosition", useUnmergedTree = true).assertTextEquals("1 of 2")
        compose.onNodeWithText("Open in another app").performClick()
        compose.waitForIdle()
        assertEquals(listOf("first.png"), opened)
        assertEquals(0, compose.onAllNodesWithTag("mediaViewer").fetchSemanticsNodes().size)
    }

    @Test fun linkedPicturesDownloadByThemselvesAndOpenAsOneSet() {
        val shots = listOf("shot-1.png", "shot-2.png").map { RemLinkedFile(it, 2048, ChatLink.File("/home/me/shots/$it", it)) }
        val log = RemLinkedFile("check.log", 895, ChatLink.File("/home/me/check.log", "check.log"))
        var copies by mutableStateOf(mapOf<String, String>())
        val asked = mutableListOf<String>()
        val tapped = mutableListOf<String>()
        val downloads = listOf(LiveClient.LiveFile("d0", "rem", "shot-1.png", "available", "download", 2048, 2048),
            LiveClient.LiveFile("d1", "rem", "shot-2.png", "available", "download", 2048, 2048))
        val host = AttachmentHost(files = { downloads }, previews = { mapOf("d0" to MediaPreview.Ready(picture), "d1" to MediaPreview.Ready(picture)) },
            requestPreview = {}, openImage = { _, done -> done(picture) }, readMedia = { _, done -> done(null) }, readText = { _, done -> done(null) },
            open = { _, _ -> }, linkCopies = { copies }, canFetchLinks = { true },
            fetchLink = { link, _, _ -> asked += link.name; copies = copies + (ChatLinks.KEY + link.destination to "d${asked.size - 1}") })
        compose.setContent {
            RaticodeTheme {
                CompositionLocalProvider(LocalAttachments provides host, LocalChatLinks provides ChatLinkHandler { link, _ -> tapped += (link as ChatLink.File).name }) {
                    Surface(Modifier.fillMaxSize()) { LinkedFileTiles(listOf(shots[0], log, shots[1]), LinkSource.of("rem", null, "m1")) }
                }
            }
        }
        compose.waitForIdle()
        // Only the pictures are fetched without a tap; the log waits for one.
        assertEquals(listOf("shot-1.png", "shot-2.png"), asked)
        assertEquals(2, tilesInGrid())
        compose.onNodeWithContentDescription("shot-2.png, PNG · 2 KB").performClick()
        compose.onNodeWithTag("galleryPosition", useUnmergedTree = true).assertTextEquals("2 of 2")
        // A swipe goes back a picture; only the arrows wrap past the ends.
        compose.onNodeWithTag("pictureGallery").performTouchInput { swipeRight() }
        compose.waitForIdle()
        compose.onNodeWithTag("galleryPosition", useUnmergedTree = true).assertTextEquals("1 of 2")
        compose.onNodeWithContentDescription("Close").performClick()
        compose.waitForIdle()
        // Other files still open the usual sheet through their link.
        compose.onNodeWithContentDescription("check.log, LOG · 895 B").performClick()
        assertEquals(listOf("check.log"), tapped)
    }
}
