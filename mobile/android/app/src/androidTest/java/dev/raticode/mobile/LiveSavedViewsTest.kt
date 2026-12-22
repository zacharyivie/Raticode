package dev.raticode.mobile

import android.app.Application
import androidx.activity.compose.setContent
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.lifecycle.ViewModelStore
import androidx.test.platform.app.InstrumentationRegistry
import dev.raticode.mobile.live.*
import dev.raticode.mobile.ui.LiveScreen
import dev.raticode.mobile.ui.RaticodeTheme
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Rule
import org.junit.Test
import java.io.File

/**
 * Against `live-device-fixture.py --workspace --remote --desktop --tickets`, passed as `savedViewsInvitationFile`: the
 * phone sees Rem's chat and the board, the app "restarts" (a new [LiveClient] over the same journal) with no network,
 * and both screens show at once under the line saying when the computer sent them. Rem's Send still works: the message
 * waits as "Queued on phone" and goes once the network is back, when the line goes too.
 */
class LiveSavedViewsTest {
    @get:Rule val compose = createAndroidComposeRule<MainActivity>()
    private val instrumentation = InstrumentationRegistry.getInstrumentation()

    private fun waitFor(what: String, client: LiveClient, timeout: Long = 30000, condition: () -> Boolean) {
        try { compose.waitUntil(timeout, condition) }
        catch (failure: ComposeTimeoutException) {
            throw AssertionError("$what: connected=${client.connected}; saved=${client.savedViewAt.keys}; views=${client.desktopViews.keys}; " +
                "queued=${client.remQueued}; errors=${client.desktopErrors}; status=${client.status}", failure)
        }
    }

    private fun shell(command: String) = instrumentation.uiAutomation.executeShellCommand(command).use {
        android.os.ParcelFileDescriptor.AutoCloseInputStream(it).readBytes()
    }

    private fun screenshot(name: String) { compose.waitForIdle(); shell("screencap -p /data/local/tmp/raticode-$name") }

    private fun shows(text: String, substring: Boolean = true) =
        compose.onAllNodesWithText(text, substring = substring, useUnmergedTree = true).fetchSemanticsNodes().isNotEmpty()

    @Test fun screensShowTheirKeptCopyAfterARestartAndRemsChatQueuesOffline() {
        val path = InstrumentationRegistry.getArguments().getString("savedViewsInvitationFile")
        assumeTrue("Requires a disposable fixture with --workspace --remote --desktop --tickets", path != null)
        compose.runOnUiThread { compose.activity.requestedOrientation = android.content.pm.ActivityInfo.SCREEN_ORIENTATION_PORTRAIT }
        val app = instrumentation.targetContext.applicationContext as Application
        DeviceStore(app).reset()
        val owners = ViewModelStore()
        lateinit var client: LiveClient
        val viewsFile = File(app.noBackupFilesDir, "device-views-v2.bin")
        compose.runOnUiThread {
            client = LiveClient(app)
            owners.put("saved", client)
            compose.activity.setContent { RaticodeTheme { LiveScreen(liveClient = client, startPage = "Threads") } }
            client.preview(File(path!!).readText()); client.pair()
        }
        try {
            // 1. A first session sees Rem's chat; the board is read once after connecting without being opened.
            waitFor("desktop control", client) { client.connected && client.desktopControl }
            compose.waitUntil(5000) { compose.onAllNodesWithContentDescription("Rem").fetchSemanticsNodes().isNotEmpty() }
            compose.onNodeWithContentDescription("Rem").performClick()
            waitFor("Rem's chat and the board", client) { client.desktopViews["rem.home"] is RemHome && client.desktopViews[Kanban.BOARD] != null }
            val firstChat = (client.desktopViews["rem.home"] as RemHome).messages.map { it.id }
            // Written a few seconds after the last change.
            waitFor("kept screens written", client, 20000) { viewsFile.exists() && viewsFile.length() > 0 }

            // 2. The app closes, and starts again with no network.
            shell("cmd connectivity airplane-mode enable")
            compose.runOnUiThread {
                owners.clear()
                client = LiveClient(app)
                owners.put("saved", client)
                compose.activity.setContent { RaticodeTheme { LiveScreen(liveClient = client, startPage = "Kanban") } }
            }
            // The board shows at once from the kept copy, under its line.
            waitFor("kept board", client) { client.desktopViews[Kanban.BOARD] != null && Kanban.BOARD in client.savedViewAt }
            assertTrue("offline", !client.connected)
            waitFor("board line", client) { shows("Offline. Showing what your computer sent") }
            waitFor("board ticket", client) { shows("Fix the sync conflict on reconnect") }
            screenshot("saved-views-board-offline.png")

            // 3. Rem's chat shows its kept copy too, and Send works offline: the message waits on this phone. The board
            // is a full page without the bottom bar, so the app opens again where it starts.
            compose.runOnUiThread { compose.activity.setContent { RaticodeTheme { LiveScreen(liveClient = client, startPage = "Threads") } } }
            compose.waitUntil(5000) { compose.onAllNodesWithContentDescription("Rem").fetchSemanticsNodes().isNotEmpty() }
            compose.onNodeWithContentDescription("Rem").performClick()
            waitFor("kept chat", client) { shows("Offline. Showing what your computer sent") && compose.onAllNodesWithTag("remComposer").fetchSemanticsNodes().isNotEmpty() }
            assertEquals(firstChat, (client.desktopViews["rem.home"] as RemHome).messages.map { it.id })
            compose.onNodeWithTag("remComposer").performTextInput("Sent while the phone was offline")
            compose.onNodeWithContentDescription("Send").assertIsEnabled().performClick()
            waitFor("queued row", client) { client.remQueued.isNotEmpty() && shows(RemSend.QUEUED, substring = false) }
            compose.onNodeWithTag("remQueued").assertExists()
            screenshot("saved-views-rem-chat-offline-queued.png")
            // The next one can go too, still offline.
            compose.onNodeWithTag("remComposer").performTextInput("And one more")
            compose.onNodeWithContentDescription("Send").assertIsEnabled()
            screenshot("saved-views-rem-chat-offline-send-enabled.png")
            compose.onNodeWithTag("remComposer").performTextClearance()

            // 4. The network comes back: the queued message goes, the chat has it, and the kept-copy line goes away.
            shell("cmd connectivity airplane-mode disable")
            waitFor("delivered", client, 90000) {
                client.connected && client.remQueued.isEmpty() &&
                    (client.desktopViews["rem.home"] as? RemHome)?.messages?.any { it.body == "Sent while the phone was offline" } == true
            }
            waitFor("line gone", client) { "rem.home" !in client.savedViewAt && !shows("Showing what your computer sent") }
            compose.onAllNodesWithTag("remQueued").assertCountEquals(0)
            screenshot("saved-views-rem-chat-reconnected.png")
        } finally {
            shell("cmd connectivity airplane-mode disable")
            compose.runOnUiThread { runCatching { client.reset() }; owners.clear() }
        }
    }
}
