package dev.raticode.mobile

import android.app.Application
import android.content.ClipboardManager
import androidx.activity.compose.setContent
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.lifecycle.ViewModelStore
import androidx.test.platform.app.InstrumentationRegistry
import dev.raticode.mobile.live.*
import dev.raticode.mobile.ui.LiveScreen
import dev.raticode.mobile.ui.RaticodeTheme
import org.junit.Assert.*
import org.junit.Assume.assumeTrue
import org.junit.Rule
import org.junit.Test
import java.io.File

/**
 * The Developer log against `live-device-fixture.py --workspace --remote --desktop`. The fixture's desktop writes an app
 * log with an entry each second. Nothing runs. Pass `devlogInvitationFile`. Afterwards `raticode-test-desktop.json` shows
 * what reached Rem (never the draft).
 */
class LiveDeveloperLogTest {
    @get:Rule val compose = createAndroidComposeRule<MainActivity>()

    private fun screenshot(name: String) {
        compose.waitForIdle()
        InstrumentationRegistry.getInstrumentation().uiAutomation.executeShellCommand("screencap -p /data/local/tmp/raticode-$name").use {
            android.os.ParcelFileDescriptor.AutoCloseInputStream(it).readBytes()
        }
    }

    private fun waitFor(what: String, client: LiveClient, timeout: Long = 20000, condition: () -> Boolean) {
        try { compose.waitUntil(timeout, condition) }
        catch (failure: ComposeTimeoutException) {
            throw AssertionError("$what: errors=${client.desktopErrors}; busy=${client.desktopBusy}; request=${client.requestError}; status=${client.status}", failure)
        }
    }

    private fun navigate(target: String) {
        compose.runOnUiThread {
            (compose.activity.getSystemService(android.content.Context.INPUT_METHOD_SERVICE) as android.view.inputmethod.InputMethodManager)
                .hideSoftInputFromWindow(compose.activity.window.decorView.windowToken, 0)
        }
        compose.waitUntil(5000) { compose.onAllNodesWithContentDescription(target).fetchSemanticsNodes().isNotEmpty() }
        compose.onNodeWithContentDescription(target).performClick()
    }

    @Test fun developerLog() {
        val path = InstrumentationRegistry.getArguments().getString("devlogInvitationFile")
        assumeTrue("Requires disposable fixture with --workspace --remote --desktop", path != null)
        compose.runOnUiThread { compose.activity.requestedOrientation = android.content.pm.ActivityInfo.SCREEN_ORIENTATION_PORTRAIT }
        val app = InstrumentationRegistry.getInstrumentation().targetContext.applicationContext as Application
        DeviceStore(app).reset()
        val owners = ViewModelStore()
        lateinit var client: LiveClient
        compose.runOnUiThread {
            client = LiveClient(app)
            owners.put("devlog", client)
            compose.activity.setContent { RaticodeTheme { LiveScreen(liveClient = client, startPage = "Rem") } }
            client.preview(File(path!!).readText()); client.pair()
        }
        try {
            waitFor("desktop control", client, 30000) { client.connected && client.desktopControl }

            // A draft in Rem's message box stays through a trip to another page.
            navigate("Rem")
            waitFor("Rem home", client) { client.desktopViews["rem.home"] is RemHome }
            val before = (client.desktopViews["rem.home"] as RemHome).messages.size
            compose.onNodeWithTag("remComposer").performTextInput("Keep this draft")

            // The Developer log: the desktop's entries, live, with Debug off until chosen.
            navigate("More")
            compose.onNodeWithText("Developer log").performScrollTo().performClick()
            waitFor("log entries", client) { client.developerLog.any { it.message == "Fixture phone request was slow" } }
            assertEquals(true, client.developerLogSupported)
            // Newest first: on a small screen the older entry is further down.
            compose.onNodeWithTag("logList").performScrollToNode(hasText("Fixture phone request was slow"))
            compose.onNodeWithText("Fixture phone request was slow").assertIsDisplayed()
            assertTrue(client.developerLog.none { it.level == "debug" })
            assertTrue(client.developerLog.first { it.message.startsWith("Fixture failure") }.message.contains("token=[redacted]"))
            val beats = client.developerLog.count { it.message.startsWith("Fixture heartbeat") }
            waitFor("a live entry", client) { client.developerLog.count { it.message.startsWith("Fixture heartbeat") } > beats }
            compose.onNodeWithTag("logLevel-debug").performClick()
            waitFor("debug entries", client) { client.developerLog.any { it.message == "Fixture debug detail" } }
            // This phone's own connection events share the list.
            assertTrue(client.phoneLogEntries.any { it.message.startsWith("Connected to desktop") })
            screenshot("devlog.png")

            // Long-press selects; Copy puts the entry on the clipboard, oldest first. Selecting holds the list still.
            compose.onNodeWithTag("logList").performScrollToNode(hasText("Fixture phone request was slow"))
            compose.onNodeWithText("Fixture phone request was slow").performTouchInput { longClick() }
            screenshot("devlog-longpress.png")
            compose.onNodeWithTag("logSelectionBar").assertIsDisplayed()
            compose.onNodeWithText("1 entry selected").assertIsDisplayed()
            compose.onNodeWithTag("logCopy").performClick()
            var copied = ""
            compose.runOnUiThread { copied = compose.activity.getSystemService(ClipboardManager::class.java).primaryClip?.getItemAt(0)?.text?.toString().orEmpty() }
            assertTrue(copied, copied.contains("WARN devices: Fixture phone request was slow"))
            // Hold and drag takes in the rows between.
            compose.onNodeWithTag("logList").performTouchInput {
                down(center.copy(y = top + 120f)); advanceEventTime(viewConfiguration.longPressTimeoutMillis + 200)
                moveTo(center.copy(y = top + 420f)); up()
            }
            compose.waitForIdle()
            assertTrue(compose.onAllNodesWithText("selected", substring = true).fetchSemanticsNodes().isNotEmpty())
            screenshot("devlog-selected.png")

            // Ask Rem: the entries go to Rem's message box next to the draft, and nothing is sent.
            compose.onNodeWithTag("logAskRem").performClick()
            waitFor("log attachment", client) { client.files.any { it.name.startsWith("raticode-log-") && it.name.endsWith(".txt") } }
            compose.onNodeWithTag("remComposer").assertTextContains("Keep this draft")
            compose.onNodeWithTag("remComposer").assertIsFocused()
            compose.waitForIdle()
            assertEquals(before, (client.desktopViews["rem.home"] as RemHome).messages.size)
            // The fixture's raticode-test-desktop.json lists what reached Rem; the host checks it holds no draft.
            screenshot("devlog-ask-rem.png")

        } finally {
            compose.runOnUiThread { owners.clear() }
        }
    }
}
