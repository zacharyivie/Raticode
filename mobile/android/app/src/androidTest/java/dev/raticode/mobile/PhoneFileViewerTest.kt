package dev.raticode.mobile

import android.graphics.Bitmap
import android.net.Uri
import androidx.activity.compose.setContent
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.ui.Modifier
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.core.graphics.drawable.toBitmap
import dev.raticode.mobile.live.*
import dev.raticode.mobile.open.OpenedFile
import dev.raticode.mobile.ui.FilesPlace
import dev.raticode.mobile.ui.PhoneFilesPage
import dev.raticode.mobile.ui.RaticodeTheme
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import java.io.ByteArrayOutputStream

class PhoneFileViewerTest {
    @get:Rule val compose = createAndroidComposeRule<MainActivity>()

    @Test fun aPictureInAPhoneFolderShowsAndItsFileIsLetGo() {
        val logo = requireNotNull(compose.activity.getDrawable(R.drawable.ic_launcher)).toBitmap(600, 600)
        val bytes = ByteArrayOutputStream().apply { logo.compress(Bitmap.CompressFormat.PNG, 100, this) }.toByteArray()
        val file = java.io.File(compose.activity.cacheDir, "phone-picture.png").apply { writeBytes(bytes) }
        var opened: android.os.ParcelFileDescriptor? = null
        val source = object : PhoneFileSource {
            override fun folders() = listOf(PhoneFolder("content://test/tree/art", "Art"))
            override fun add(tree: Uri) = null
            override fun remove(folder: PhoneFolder) = Unit
            override fun list(folder: PhoneFolder, document: String?) =
                listOf(PhoneEntry("logo", "logo.png", "image/png", bytes.size.toLong(), 0L))
            override fun uri(folder: PhoneFolder, entry: PhoneEntry) = Uri.parse("content://test/document/logo")
            override suspend fun open(folder: PhoneFolder, entry: PhoneEntry) = OpenedFile.Ready(entry.name, FileViewer.IMAGE, file = android.os.ParcelFileDescriptor.open(file, android.os.ParcelFileDescriptor.MODE_READ_ONLY).also { opened = it })
        }
        compose.runOnUiThread {
            compose.activity.setContent { RaticodeTheme {
                Box(Modifier.safeDrawingPadding()) { PhoneFilesPage(source, null, FilesPlace.PHONE, {}) }
            } }
        }
        fun click(tag: String) {
            compose.waitUntil(5000) { compose.onAllNodesWithTag(tag).fetchSemanticsNodes().isNotEmpty() }
            compose.onNodeWithTag(tag).performClick()
        }
        click("phoneFolder:Art")
        click("phoneEntry:logo.png")
        compose.waitUntil(5000) {
            compose.onAllNodesWithContentDescription("logo.png").fetchSemanticsNodes().isNotEmpty() ||
                compose.onAllNodesWithText("This phone can't show this picture.").fetchSemanticsNodes().isNotEmpty()
        }
        compose.onNodeWithContentDescription("logo.png").assertIsDisplayed()
        Screenshots.take("phone-folder-picture.png")
        compose.runOnUiThread { compose.activity.onBackPressedDispatcher.onBackPressed() }
        compose.waitUntil(5000) { compose.onAllNodesWithTag("phoneEntries").fetchSemanticsNodes().isNotEmpty() }
        // Nothing holds the file open once it is off the screen.
        assertFalse(opened!!.fileDescriptor.valid())
        file.delete()
    }

    /** A 2 GB file, far over the 50 MB this viewer once stopped at. */
    @Test fun aVideoOfAnySizeOpensWithoutBeingHeldInMemory() {
        val context = compose.activity
        val sample = androidx.test.platform.app.InstrumentationRegistry.getInstrumentation().context.assets.open("rem-sample.mp4").use { it.readBytes() }
        val huge = java.io.File(context.cacheDir, "opened/size-test/huge.mp4").apply { parentFile!!.mkdirs(); writeBytes(sample) }
        try {
            // A box players skip, then a hole: 2 GB that take no room.
            java.io.RandomAccessFile(huge, "rw").use { out ->
                out.seek(sample.size.toLong()); out.writeInt(1); out.write("free".toByteArray()); out.writeLong(PADDING); out.setLength(sample.size + PADDING)
            }
            val uri = androidx.core.content.FileProvider.getUriForFile(context, context.packageName + dev.raticode.mobile.data.OpenedFiles.AUTHORITY_SUFFIX, huge)
            val before = Runtime.getRuntime().let { it.totalMemory() - it.freeMemory() }
            val ready = kotlinx.coroutines.runBlocking { dev.raticode.mobile.open.readOpened(context, uri, "video/mp4", ownFile = true, locked = false) } as OpenedFile.Ready
            assertEquals(sample.size + PADDING, ready.file!!.statSize)
            assertTrue(Runtime.getRuntime().let { it.totalMemory() - it.freeMemory() } - before < 32L * 1024 * 1024)
            compose.runOnUiThread { compose.activity.setContent { RaticodeTheme {
                dev.raticode.mobile.open.OpenedFileView(ready, "On this phone", onClose = {}, edgeToEdge = false)
            } } }
            compose.waitUntil(20_000) { listOf("0:01 / 0:03", "0:02 / 0:03", "0:03 / 0:03").any { compose.onAllNodesWithText(it).fetchSemanticsNodes().isNotEmpty() } }
            Screenshots.take("phone-folder-huge-video.png")
            ready.drop()
        } finally { huge.parentFile!!.deleteRecursively() }
    }

    private companion object { const val PADDING = 2L * 1024 * 1024 * 1024 }
}
