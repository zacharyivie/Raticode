package dev.raticode.mobile

import android.app.Application
import android.graphics.Bitmap
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.ui.graphics.asAndroidBitmap
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.test.platform.app.InstrumentationRegistry
import dev.raticode.mobile.live.LiveClient
import dev.raticode.mobile.live.RemHome
import dev.raticode.mobile.live.RemMessage
import dev.raticode.mobile.live.RemPerson
import dev.raticode.mobile.live.Rems
import dev.raticode.mobile.ui.RaticodeTheme
import dev.raticode.mobile.ui.RemConversation
import org.junit.Rule
import org.junit.Test
import java.io.File
import java.time.ZonedDateTime

/** The note under a message Rem routed on its own says when Rem couldn't decide, with Send to… beside it. */
class RemSendToUiTest {
    @get:Rule val compose = createComposeRule()

    /** Saves the chat as evidence where `adb pull` reaches it: /data/local/tmp/raticode-[name]. */
    private fun screenshot(name: String) {
        compose.waitForIdle()
        val app = InstrumentationRegistry.getInstrumentation().targetContext
        val file = File(app.getExternalFilesDir(null), name)
        file.outputStream().use { compose.onRoot().captureToImage().asAndroidBitmap().compress(Bitmap.CompressFormat.PNG, 100, it) }
        InstrumentationRegistry.getInstrumentation().uiAutomation.executeShellCommand("cp ${file.absolutePath} /data/local/tmp/raticode-$name").close()
    }

    private val at = ZonedDateTime.now().withHour(9).withMinute(5).toOffsetDateTime().toString()
    private val hamtaro = RemPerson("hamtaro-1a2b", "Hamtaro", "amber")
    private val pax = RemPerson("pax-9f00", "Pax", "teal")

    private fun show(message: RemMessage, sendTo: Boolean = true) {
        val app = InstrumentationRegistry.getInstrumentation().targetContext.applicationContext as Application
        lateinit var client: LiveClient
        InstrumentationRegistry.getInstrumentation().runOnMainSync { client = TestClients.make(app) }
        val home = RemHome("idle", "codex", "", 0, listOf(message), emptyList(), rems = listOf(Rems.DEFAULT, hamtaro, pax), sendTo = sendTo)
        compose.setContent {
            RaticodeTheme(darkTheme = true) {
                Surface(color = MaterialTheme.colorScheme.background) { RemConversation(client, home, onTask = {}, onThread = {}, onSuggest = {}) }
            }
        }
    }

    @Test fun aGuessedRouteSaysRemCouldntDecideAndOffersSendTo() {
        show(RemMessage("ask", "user", "Fix the login in auto-day-trading", at, null, "", read = true,
            routedTo = listOf(hamtaro.id), autoRouted = true, routeGuess = true))
        compose.onNodeWithText("Auto-routed to Hamtaro, the first Rem with this project; Rem couldn't decide").assertIsDisplayed()
        // Offline here, so it shows but waits for the computer before it can send.
        compose.onNodeWithTag("remSendTo").assertIsDisplayed().assertIsNotEnabled()
        screenshot("rem-send-to.png")
    }

    @Test fun aMessageYouSentOnSaysSoAndAnOlderComputerOffersNoSendTo() {
        show(RemMessage("ask", "user", "Check the login page", at, null, "", read = true, routedTo = listOf(pax.id), sentByYou = true), sendTo = false)
        compose.onNodeWithText("Sent to Pax by you").assertIsDisplayed()
        compose.onAllNodesWithTag("remSendTo").assertCountEquals(0)
    }
}
