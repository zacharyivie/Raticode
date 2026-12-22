package dev.raticode.mobile

import android.graphics.Bitmap
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.asAndroidBitmap
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.test.platform.app.InstrumentationRegistry
import dev.raticode.mobile.live.PHONE_FAILURE_GUIDANCE
import dev.raticode.mobile.ui.ConnectionStatus
import dev.raticode.mobile.ui.RaticodeTheme
import org.junit.Rule
import org.junit.Test
import java.io.File

/**
 * A failure after the desktop let the phone in says so, instead of "Can't reach your desktop. It may be asleep."
 * The status line keeps to one line; tapping it opens Connection status with the whole message.
 */
class ConnectionStatusUiTest {
    @get:Rule val compose = createComposeRule()

    /** Saves the screen as evidence where `adb pull` reaches it: /data/local/tmp/raticode-[name]. */
    private fun screenshot(name: String) {
        compose.waitForIdle()
        val app = InstrumentationRegistry.getInstrumentation().targetContext
        val file = File(app.getExternalFilesDir(null), name)
        file.outputStream().use { compose.onRoot().captureToImage().asAndroidBitmap().compress(Bitmap.CompressFormat.PNG, 100, it) }
        InstrumentationRegistry.getInstrumentation().uiAutomation.executeShellCommand("cp ${file.absolutePath} /data/local/tmp/raticode-$name").close()
    }

    @Test
    fun aFailureAfterSignInShowsWhatHappenedAndTheDialogShowsAllOfIt() {
        compose.setContent {
            RaticodeTheme(darkTheme = true) {
                Surface(color = MaterialTheme.colorScheme.background, modifier = Modifier.fillMaxSize()) {
                    Column { ConnectionStatus(connected = false, status = PHONE_FAILURE_GUIDANCE, modifier = Modifier.fillMaxWidth()) }
                }
            }
        }
        compose.onNodeWithText("Can't reach your desktop", substring = true).assertDoesNotExist()
        compose.onNodeWithText(PHONE_FAILURE_GUIDANCE).assertIsDisplayed()
        screenshot("phone-status-line-after-sign-in-failure.png")

        compose.onNodeWithText(PHONE_FAILURE_GUIDANCE).performClick()
        compose.onNodeWithText("Connection status").assertIsDisplayed()
        compose.onAllNodesWithText(PHONE_FAILURE_GUIDANCE).assertCountEquals(2)
        screenshot("phone-connection-status-dialog.png")
    }
}
