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
import dev.raticode.mobile.live.RemReference
import dev.raticode.mobile.live.Rems
import dev.raticode.mobile.ui.RaticodeTheme
import dev.raticode.mobile.ui.RemConversation
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import java.io.File
import java.time.ZonedDateTime

/**
 * Rem's messages show Rem's own picture beside them, as an added Rem's show its picture (the desktop chat's Face):
 * never the generic face mark. The replying line shows Rem's picture too.
 */
class RemMessageFacesUiTest {
    @get:Rule val compose = createComposeRule()

    /** Saves the chat as evidence where `adb pull` reaches it: /data/local/tmp/raticode-[name]. */
    private fun screenshot(name: String) {
        compose.waitForIdle()
        val app = InstrumentationRegistry.getInstrumentation().targetContext
        val file = File(app.getExternalFilesDir(null), name)
        file.outputStream().use { compose.onRoot().captureToImage().asAndroidBitmap().compress(Bitmap.CompressFormat.PNG, 100, it) }
        InstrumentationRegistry.getInstrumentation().uiAutomation.executeShellCommand("cp ${file.absolutePath} /data/local/tmp/raticode-$name").close()
    }

    private fun show(home: RemHome) {
        val app = InstrumentationRegistry.getInstrumentation().targetContext.applicationContext as Application
        lateinit var client: LiveClient
        InstrumentationRegistry.getInstrumentation().runOnMainSync { client = TestClients.make(app) }
        compose.setContent {
            RaticodeTheme(darkTheme = true) {
                Surface(color = MaterialTheme.colorScheme.background) { RemConversation(client, home, onTask = {}, onThread = {}, onSuggest = {}) }
            }
        }
    }

    /** How many of Rem [id]'s faces show the picture [picture]. */
    private fun faces(id: String, picture: String) =
        compose.onAllNodes(hasTestTag("remPicture-$picture") and hasAnyAncestor(hasTestTag("remFace-$id"))).fetchSemanticsNodes().size

    private val at = ZonedDateTime.now().withHour(9).withMinute(5).toOffsetDateTime().toString()
    private val ask = RemMessage("ask", "user", "Retry this after the overhaul task", at, null, "")
    private val answer = RemMessage("answer", "rem", "Done on both.", at, null, "", refersTo = "ask",
        referenced = RemReference("ask", "user", "Retry this after the overhaul task"))

    @Test fun remsMessagesShowItsPictureBesideAnAddedRemsPicture() {
        val cody = RemPerson("cody-f70f", "Cody", "teal")
        show(RemHome("replying", "codex", "", 0, listOf(ask, answer,
            RemMessage("cody-answer", "rem", "Cody's take.", at, null, "", remId = cody.id)), emptyList(),
            rems = listOf(Rems.DEFAULT, cody)))
        compose.onNodeWithText("Cody's take.").assertIsDisplayed()
        // Rem's message and the replying line carry Rem's picture, Cody's message Cody's.
        assertEquals(2, faces(Rems.DEFAULT_ID, "rem"))
        assertEquals(1, faces(cody.id, "teal"))
        screenshot("rem-message-faces.png")
    }

    @Test fun remAloneKeepsThePictureItWasGiven() {
        show(RemHome("idle", "codex", "", 0, listOf(ask, answer), emptyList(),
            rems = listOf(RemPerson(Rems.DEFAULT_ID, "Rem", "violet", isDefault = true))))
        compose.onNodeWithText("Done on both.").assertIsDisplayed()
        assertEquals(1, faces(Rems.DEFAULT_ID, "violet"))
    }
}
