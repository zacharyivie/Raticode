package dev.raticode.mobile

import android.graphics.Bitmap
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.asAndroidBitmap
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.unit.dp
import androidx.test.platform.app.InstrumentationRegistry
import dev.raticode.mobile.live.RemConversationThread
import dev.raticode.mobile.live.RemReference
import dev.raticode.mobile.live.RemSend
import dev.raticode.mobile.live.SavedViews
import dev.raticode.mobile.ui.ConversationThreadWaiting
import dev.raticode.mobile.ui.RaticodeTheme
import dev.raticode.mobile.ui.RemQueuedRow
import dev.raticode.mobile.ui.SavedViewNote
import org.junit.Rule
import org.junit.Test
import java.io.File

/**
 * After the app starts, desktop screens show the copy kept from last time under a line saying when it came; Rem's chat
 * keeps messages sent offline as "Queued on phone"; an older conversation thread shows its title while it loads.
 */
class SavedViewsUiTest {
    @get:Rule val compose = createComposeRule()

    /** Saves the screen as evidence where `adb pull` reaches it: /data/local/tmp/raticode-[name]. */
    private fun screenshot(name: String) {
        compose.waitForIdle()
        val app = InstrumentationRegistry.getInstrumentation().targetContext
        val file = File(app.getExternalFilesDir(null), name)
        file.outputStream().use { compose.onRoot().captureToImage().asAndroidBitmap().compress(Bitmap.CompressFormat.PNG, 100, it) }
        InstrumentationRegistry.getInstrumentation().uiAutomation.executeShellCommand("cp ${file.absolutePath} /data/local/tmp/raticode-$name").close()
    }

    private fun show(dark: Boolean, content: @androidx.compose.runtime.Composable () -> Unit) = compose.setContent {
        RaticodeTheme(darkTheme = dark) { Surface(color = MaterialTheme.colorScheme.background, modifier = Modifier.fillMaxSize()) { content() } }
    }

    private val at = System.currentTimeMillis() - 20 * 60_000

    @Test fun remsChatKeepsOfflineMessagesOnThePhoneUnderTheSavedCopyLine() {
        val quote = RemReference("m0", "rem", "The board has 12 tickets in To do.")
        show(dark = true) {
            Column {
                SavedViewNote(SavedViews.note(at, System.currentTimeMillis(), connected = false, error = null))
                Column(Modifier.padding(horizontal = 16.dp)) {
                    Text("Rem's chat as your computer last sent it", Modifier.padding(vertical = 24.dp), color = MaterialTheme.colorScheme.onSurfaceVariant)
                    RemQueuedRow("Start the oldest one when you can", emptyList(), quote, RemSend.queuedNote(connected = false))
                    RemQueuedRow("And here's the log from last night", listOf("build-log.txt"), null, RemSend.queuedNote(connected = false))
                }
            }
        }
        compose.onNodeWithText("Offline. Showing what your computer sent", substring = true).assertIsDisplayed()
        compose.onAllNodesWithText(RemSend.QUEUED).assertCountEquals(2)
        screenshot("phone-rem-chat-offline-queued.png")
    }

    @Test fun aSavedCopyUpdatingSaysWhenItCame() {
        show(dark = false) {
            Column {
                SavedViewNote(SavedViews.note(at, System.currentTimeMillis(), connected = true, error = null))
                Column(Modifier.padding(horizontal = 16.dp)) {
                    Text("Global board as your computer last sent it", Modifier.padding(vertical = 24.dp), color = MaterialTheme.colorScheme.onSurfaceVariant)
                    RemQueuedRow("Start the oldest one when you can", emptyList(), null, RemSend.queuedNote(connected = true))
                }
            }
        }
        compose.onNodeWithText("Updating…", substring = true).assertIsDisplayed()
        compose.onNodeWithText("Sending…").assertIsDisplayed()
        screenshot("phone-saved-copy-updating.png")
    }

    private val thread = RemConversationThread("t1", "Why did the nightly build fail on the Windows runner?", replies = 6)

    @Test fun anOlderConversationThreadShowsItsTitleOffline() {
        show(dark = true) { Column { ConversationThreadWaiting(thread, connected = false, error = "") } }
        compose.onNodeWithText(thread.title).assertIsDisplayed()
        compose.onNodeWithText("6 replies").assertIsDisplayed()
        compose.onNodeWithText("once this phone reconnects", substring = true).assertIsDisplayed()
        screenshot("phone-conversation-thread-offline.png")
    }

    @Test fun anOlderConversationThreadShowsItsTitleWhileItLoads() {
        show(dark = true) { Column { ConversationThreadWaiting(thread, connected = true, error = "") } }
        compose.onNodeWithText(thread.title).assertIsDisplayed()
        compose.onNodeWithText("Loading its messages from your computer…").assertIsDisplayed()
        screenshot("phone-conversation-thread-loading.png")
    }
}
