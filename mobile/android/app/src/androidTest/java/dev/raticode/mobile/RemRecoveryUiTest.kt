package dev.raticode.mobile

import android.app.Application
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.material3.Surface
import androidx.compose.runtime.mutableStateOf
import androidx.compose.ui.Modifier
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.test.platform.app.InstrumentationRegistry
import dev.raticode.mobile.live.*
import dev.raticode.mobile.ui.RaticodeTheme
import dev.raticode.mobile.ui.RemComposer
import dev.raticode.mobile.ui.RemPage
import dev.raticode.mobile.ui.RemSender
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Assert.assertSame
import org.junit.Rule
import org.junit.Test
import java.time.OffsetDateTime

class RemRecoveryUiTest {
    @get:Rule val compose = createComposeRule()

    @Test fun editLeavesTheNextDraftAloneThenRecoversOnlyTheFailedMessage() {
        val app = InstrumentationRegistry.getInstrumentation().targetContext.applicationContext as Application
        val client = compose.runOnUiThread { TestClients.make(app) }
        compose.waitUntil(10000) { client.loaded }
        val now = OffsetDateTime.now().toString()
        val budget = RemMessage("costs", "rem", "The budget is ready.", now, null, "")
        val notes = RemMessage("meeting", "rem", "I found the meeting notes.", now, null, "")
        val home = RemHome("idle", "", "", 0, listOf(budget, notes), emptyList(), filesThread = "files", replies = true)
        fun file(name: String, state: String = "available") = LiveClient.LiveFile(name, "files", name, state, "upload", 100, 100)
        fun unsent(text: String, fileIds: List<String>, replyTo: RemReference? = null) =
            LiveClient.RemUnsent(RemSend.Queued("id-$text", text, fileIds, replyTo?.id), "Connection lost.", replyTo, null)
        val next = unsent("Review the meeting notes", listOf("notes.txt"), RemRich.replyTarget(notes))
        val failed = unsent("Check the totals", listOf("budget.csv", "missing.txt"), RemRich.replyTarget(budget))
        fun refused(vararg messages: LiveClient.RemUnsent) = messages.associateBy { it.message.id }
        compose.runOnIdle {
            client.publish("connected", true)
            client.publish("desktopControl", true)
            client.publish("desktopViews", mapOf("rem.home" to home))
            client.publish("storedFiles", listOf(file("notes.txt"), file("budget.csv"), file("missing.txt", "failed")))
            client.publish("remUnsent", refused(next))
        }
        compose.setContent { RaticodeTheme(darkTheme = false) { Surface(Modifier.safeDrawingPadding()) { RemPage(client) } } }
        fun edit() {
            compose.onNodeWithText("Edit").performScrollTo().performClick()
            compose.waitForIdle()
        }
        val box = compose.onNodeWithTag("remComposer")
        // Start with a draft that has its own upload and quote, then the earlier refusal arrives.
        edit()
        box.assertTextContains(next.message.text)
        val removeNotes = compose.onNodeWithContentDescription("Remove notes.txt")
        removeNotes.assertExists()
        compose.runOnIdle { client.publish("remUnsent", refused(failed)) }
        edit()
        compose.onNodeWithText("Send or clear your draft", substring = true).assertIsDisplayed()
        box.assertTextContains(next.message.text)
        removeNotes.assertExists()
        compose.onNodeWithContentDescription("Replying to Rem: ${notes.body}").assertExists()
        compose.onNodeWithText(failed.message.text).assertIsDisplayed()
        compose.onNodeWithText("budget.csv").assertExists()
        compose.runOnIdle { assertSame(failed, client.remUnsent[failed.message.id]) }
        Screenshots.take("rem-draft-protected.png")

        // The upload alone still owns the box.
        box.performTextClearance()
        compose.onNodeWithContentDescription("Don't reply to this message").performClick()
        edit()
        removeNotes.assertExists()
        compose.runOnIdle { assertSame(failed, client.remUnsent[failed.message.id]) }
        removeNotes.performClick()
        edit()
        compose.runOnIdle { assertTrue(client.remUnsent.isEmpty()) }
        box.assertTextContains(failed.message.text)
        compose.onNodeWithContentDescription("Replying to Rem: ${budget.body}").assertExists()
        compose.onNodeWithContentDescription("Remove budget.csv").assertExists()
        compose.onNodeWithContentDescription("Remove missing.txt").assertDoesNotExist()
        removeNotes.assertDoesNotExist()
        compose.onNodeWithText("Some files are unavailable", substring = true).assertExists()
        Screenshots.take("rem-message-recovered.png")

        // A failed text cannot pick up the draft's file or its quote, even with the words gone.
        val plain = unsent("Just the words", emptyList())
        compose.runOnIdle { client.publish("remUnsent", refused(plain)) }
        edit()
        box.assertTextContains(failed.message.text)
        compose.onNodeWithContentDescription("Remove budget.csv").performClick()
        box.performTextClearance()
        edit()
        compose.runOnIdle { assertSame(plain, client.remUnsent[plain.message.id]) }
        compose.onNodeWithContentDescription("Don't reply to this message").performClick()
        edit()
        box.assertTextContains(plain.message.text)
        compose.onNodeWithTag("remReplyBar").assertDoesNotExist()
        compose.onNodeWithTag("attachmentTile").assertDoesNotExist()
        compose.runOnIdle { assertTrue(client.remUnsent.isEmpty()) }
    }

    @Test fun aLateQueueFailureLeavesTheNextDraftInTheBox() {
        val app = InstrumentationRegistry.getInstrumentation().targetContext.applicationContext as Application
        val client = compose.runOnUiThread { TestClients.make(app) }
        val draft = mutableStateOf("Check the totals")
        val quote = mutableStateOf<RemReference?>(RemReference("budget", "rem", "The budget is ready."))
        lateinit var fail: () -> Unit
        val sender = RemSender { _, _, _, _, _, onFailed -> fail = onFailed }
        compose.setContent {
            RaticodeTheme {
                RemComposer(client, null, draft.value, quote.value, onReplyTo = { quote.value = it }, sender = sender) { draft.value = it }
            }
        }
        compose.onNodeWithContentDescription("Send").performClick()
        compose.onNodeWithTag("remComposer").performTextInput("Review the notes")
        compose.runOnIdle { fail() }
        compose.onNodeWithTag("remComposer").assertTextContains("Review the notes")
        compose.onNodeWithTag("remReplyBar").assertDoesNotExist()
        compose.runOnIdle {
            val kept = client.remUnsent.values.single()
            assertEquals("Check the totals", kept.message.text)
            assertEquals("budget", kept.replyTo?.id)
        }
    }
}
