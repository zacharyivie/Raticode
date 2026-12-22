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
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import java.io.ByteArrayOutputStream

class PhoneFileViewerTest {
    @get:Rule val compose = createAndroidComposeRule<MainActivity>()

    @Test fun aPictureInAPhoneFolderDecodesBeforeItsBytesAreCleared() {
        val logo = requireNotNull(compose.activity.getDrawable(R.drawable.ic_launcher)).toBitmap(600, 600)
        val bytes = ByteArrayOutputStream().apply { logo.compress(Bitmap.CompressFormat.PNG, 100, this) }.toByteArray()
        val source = object : PhoneFileSource {
            override fun folders() = listOf(PhoneFolder("content://test/tree/art", "Art"))
            override fun add(tree: Uri) = null
            override fun remove(folder: PhoneFolder) = Unit
            override fun list(folder: PhoneFolder, document: String?) =
                listOf(PhoneEntry("logo", "logo.png", "image/png", bytes.size.toLong(), 0L))
            override fun uri(folder: PhoneFolder, entry: PhoneEntry) = Uri.parse("content://test/document/logo")
            override suspend fun open(folder: PhoneFolder, entry: PhoneEntry) = OpenedFile.Ready(entry.name, FileViewer.IMAGE, bytes)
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
        assertTrue(bytes.all { it == 0.toByte() })
    }
}
