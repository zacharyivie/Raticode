package dev.raticode.mobile

import android.app.Application
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.test.platform.app.InstrumentationRegistry
import dev.raticode.mobile.live.*
import dev.raticode.mobile.ui.ConversationThreadView
import dev.raticode.mobile.ui.RaticodeTheme
import dev.raticode.mobile.ui.RemSender
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import java.time.LocalDate
import java.time.LocalTime
import java.time.OffsetDateTime
import java.time.ZoneId

/**
 * An opened conversation thread shows each message as Rem's chat does: Rem's words as Markdown, the files it links as
 * chips, a task line that opens the task, and Show more on a long message. It opens at its newest message, and its
 * message box writes in it.
 */
class RemConversationThreadUiTest {
    @get:Rule val compose = createComposeRule()

    @Test fun messagesShowAsInRemsChat() {
        val app = InstrumentationRegistry.getInstrumentation().targetContext.applicationContext as Application
        lateinit var client: LiveClient
        InstrumentationRegistry.getInstrumentation().runOnMainSync { client = TestClients.make(app) }
        val now = OffsetDateTime.now().toString()
        val report = RemLinkedFile("plan.html", 900, ChatLink.File("/home/me/reports/plan.html", "plan.html"))
        val long = (1..40).joinToString("\n\n") { "Line $it of the long answer." }
        val messages = listOf(
            RemMessage("u-plan", "user", "Write the plan", now, null, ""),
            RemMessage("plan-1", "rem", "**Bold** findings are in [the report](</home/me/reports/plan.html>).", now, null, "",
                replyRoot = "u-plan", linkedFiles = listOf(report)),
            RemMessage("plan-2", "rem", long, now, RemWork("t-fix", "run-fix", "w-fix", "Fix the login", state = "succeeded"), "",
                replyRoot = "u-plan"),
        )
        val home = RemHome("idle", "", "", 0, messages, emptyList(), replies = true)
        val opened = mutableListOf<String>()
        compose.setContent {
            RaticodeTheme {
                Surface(Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.background) {
                    ConversationThreadView(client, home, RemConversationThread("u-plan", "Write the plan"), onTask = { opened += it })
                }
            }
        }
        // Markdown, not its marks: bold and the link read as words.
        compose.onNodeWithText("Bold findings are in the report.", substring = true).assertExists()
        assertEquals(0, compose.onAllNodes(hasText("**", substring = true)).fetchSemanticsNodes().size)
        assertEquals(0, compose.onAllNodes(hasText("](<", substring = true)).fetchSemanticsNodes().size)
        // The file it links is a chip under it.
        compose.onNode(hasTestTag("remLinkedFiles") and hasAnyAncestor(hasTestTag("conversationMessage-plan-1"))).assertExists()
        compose.onNodeWithContentDescription("plan.html", substring = true).assertExists()
        // A long message folds with Show more, which opens it to its last line.
        val toggle = compose.onNode(hasTestTag("remFoldToggle") and hasAnyAncestor(hasTestTag("conversationMessage-plan-2")))
        toggle.performScrollTo().assert(hasText("Show more"))
        toggle.performClick()
        toggle.assert(hasText("Show less"))
        compose.onNodeWithText("Line 40 of the long answer.").performScrollTo().assertIsDisplayed()
        // The task line opens its task.
        Screenshots.take("raticode-thread-long-message-open.png")
        compose.onNodeWithTag("conversationTask-plan-2").performScrollTo().performClick()
        assertEquals(listOf("t-fix"), opened)
    }

    /**
     * A thread opens at its newest reply with that reply's files as chips, and follows a new reply while you're at the
     * end. With the `threadEndShotDir` argument, the screen is saved there for review; with `screenshots=true`, in
     * /data/local/tmp.
     */
    @Test fun aThreadOpensAtItsNewestReplyWithItsFilesAsChips() {
        val app = InstrumentationRegistry.getInstrumentation().targetContext.applicationContext as Application
        lateinit var client: LiveClient
        InstrumentationRegistry.getInstrumentation().runOnMainSync { client = TestClients.make(app) }
        val now = OffsetDateTime.now().toString()
        val shot = RemLinkedFile("login-after.png", 48000, ChatLink.File("/work/login-after.png", "login-after.png"))
        val report = RemLinkedFile("login-report.html", 9000, ChatLink.File("/work/login-report.html", "login-report.html"))
        val replies = (1..30).map { index ->
            RemMessage("long-$index", "rem", "Reply $index about the login.", now,
                if (index % 10 == 0) RemWork("t-$index", "run-$index", "w-$index", "Fix the login, part ${index / 10}", state = "succeeded") else null, "",
                replyRoot = "u-long", linkedFiles = if (index == 30) listOf(shot, report) else emptyList())
        }
        val first = RemMessage("u-long", "user", "Fix the login and tell me how it went", now, null, "")
        var home by mutableStateOf(RemHome("idle", "", "", 0, listOf(first) + replies, emptyList(), replies = true))
        compose.setContent {
            RaticodeTheme {
                Surface(Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.background) {
                    ConversationThreadView(client, home, RemConversationThread("u-long", "Fix the login"), onTask = {})
                }
            }
        }
        compose.waitForIdle()
        // The newest reply is in view, with its files as chips; the first message is far above.
        compose.onNodeWithText("Reply 30 about the login.").assertIsDisplayed()
        compose.onAllNodes(hasTestTag("remFileChip") and hasAnyAncestor(hasTestTag("conversationMessage-long-30"))).assertCountEquals(2)
        compose.onNodeWithText("Fix the login and tell me how it went").assertIsNotDisplayed()
        Screenshots.take("raticode-thread-opens-at-end.png")
        InstrumentationRegistry.getArguments().getString("threadEndShotDir")?.let { dir ->
            val bitmap = InstrumentationRegistry.getInstrumentation().uiAutomation.takeScreenshot()
            java.io.File(dir, "phone-thread-opens-at-end.png").outputStream().use { bitmap.compress(android.graphics.Bitmap.CompressFormat.PNG, 100, it) }
        }
        // A new reply arrives while you're at the end: it scrolls into view.
        home = home.copy(messages = home.messages + RemMessage("long-31", "rem", "Reply 31: it's on dev.", now, null, "", replyRoot = "u-long"))
        compose.waitForIdle()
        compose.onNodeWithText("Reply 31: it's on dev.").assertIsDisplayed()
    }

    /**
     * Each message's time reads as Rem's chat and the desktop's Conversations pane read it: the time alone today,
     * "Yesterday" before the time, and the year only for another year. A full date with this year's number squeezed the
     * thread titles on a phone.
     */
    @Test fun timesReadAsInRemsChat() {
        val app = InstrumentationRegistry.getInstrumentation().targetContext.applicationContext as Application
        lateinit var client: LiveClient
        InstrumentationRegistry.getInstrumentation().runOnMainSync { client = TestClients.make(app) }
        val zone = ZoneId.systemDefault()
        val today = LocalDate.now(zone)
        fun at(day: LocalDate, hour: Int, minute: Int) = day.atTime(LocalTime.of(hour, minute)).atZone(zone).toOffsetDateTime().toString()
        val messages = listOf(
            RemMessage("u-old", "user", "Where did we leave the export?", at(LocalDate.of(today.year - 1, 3, 4), 9, 5), null, ""),
            RemMessage("old-1", "rem", "It's on dev.", at(today.minusDays(1), 16, 30), null, "", replyRoot = "u-old"),
            RemMessage("old-2", "rem", "And now in the release.", at(today, 13, 51), null, "", replyRoot = "u-old"),
        )
        val home = RemHome("idle", "", "", 0, messages, emptyList(), replies = true)
        compose.setContent {
            RaticodeTheme {
                Surface(Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.background) {
                    ConversationThreadView(client, home, RemConversationThread("u-old", "Where did we leave the export?"), onTask = {})
                }
            }
        }
        val twentyFour = android.text.format.DateFormat.is24HourFormat(app)
        compose.onNodeWithText("Mar 4, ${today.year - 1}, ${if (twentyFour) "09:05" else "9:05 AM"}").assertExists()
        compose.onNodeWithText("Yesterday, ${if (twentyFour) "16:30" else "4:30 PM"}").assertExists()
        compose.onNodeWithText(if (twentyFour) "13:51" else "1:51 PM").assertExists()
        // This year's number shows nowhere: not on today's message, and not on yesterday's.
        assertEquals(0, compose.onAllNodes(hasText(", ${today.year}", substring = true)).fetchSemanticsNodes().size)
        Screenshots.take("raticode-thread-times.png")
    }

    private fun client(): LiveClient {
        val app = InstrumentationRegistry.getInstrumentation().targetContext.applicationContext as Application
        lateinit var client: LiveClient
        InstrumentationRegistry.getInstrumentation().runOnMainSync { client = TestClients.make(app) }
        return client
    }

    /** A thread of [count] messages: yours first, then Rem's replies to it. */
    private fun longThread(count: Int, now: String = OffsetDateTime.now().toString()) =
        listOf(RemMessage("u-long", "user", "Go through the backlog", now, null, "")) +
            (1 until count).map { RemMessage("long-$it", "rem", "Step $it of the backlog.", now, null, "", replyRoot = "u-long") }

    /** Absent from the list's composition, or composed off screen: either way you can't see it. */
    private fun assertNotShown(tag: String) {
        if (compose.onAllNodesWithTag(tag).fetchSemanticsNodes().isNotEmpty()) compose.onNodeWithTag(tag).assertIsNotDisplayed()
    }

    /**
     * A long thread opens at its newest message, as the desktop's open conversation does, not at its first. A new message
     * keeps it at the end; scrolled up to read, a new one doesn't pull you down.
     */
    @Test fun aLongThreadOpensAtItsNewestMessageAndFollowsNewOnes() {
        val client = client()
        val now = OffsetDateTime.now().toString()
        var messages by mutableStateOf(longThread(40, now))
        compose.setContent {
            RaticodeTheme {
                Surface(Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.background) {
                    ConversationThreadView(client, RemHome("idle", "", "", 0, messages, emptyList(), replies = true),
                        RemConversationThread("u-long", "Go through the backlog"), onTask = {})
                }
            }
        }
        compose.waitForIdle()
        compose.onNodeWithTag("conversationMessage-long-39").assertIsDisplayed()
        assertNotShown("conversationMessage-u-long")
        // At the end, a new message comes into view.
        messages = messages + RemMessage("long-40", "rem", "Done with the backlog.", now, null, "", replyRoot = "u-long")
        compose.waitForIdle()
        compose.onNodeWithTag("conversationMessage-long-40").assertIsDisplayed()
        // Scrolled up by hand to the first message, the next one waits below.
        repeat(12) { compose.onNodeWithTag("remConversationThread").performTouchInput { swipeDown() } }
        compose.waitForIdle()
        compose.onNodeWithTag("conversationMessage-u-long").assertIsDisplayed()
        messages = messages + RemMessage("long-41", "rem", "One more thing.", now, null, "", replyRoot = "u-long")
        compose.waitForIdle()
        compose.onNodeWithTag("conversationMessage-u-long").assertIsDisplayed()
        assertNotShown("conversationMessage-long-41")
    }

    /**
     * The opened thread's message box writes in the thread: a message replies to its first message, through the same send
     * as the chat's box, and the thread stays open. Reply under a message quotes it in this box instead. With
     * `-e screenshots true` the thread is saved with its empty box and with a quote, in /data/local/tmp.
     */
    @Test fun theThreadsMessageBoxRepliesToItsFirstMessage() {
        val client = client()
        val now = OffsetDateTime.now().toString()
        val messages = listOf(RemMessage("u-plan", "user", "Write the plan", now, null, ""),
            RemMessage("plan-1", "rem", "The plan is in the report.", now, null, "", replyRoot = "u-plan"))
        val sent = mutableListOf<Pair<String, String?>>()
        val sender = RemSender { text, _, replyTo, _, onCommitted, _ -> sent += text to replyTo?.id; onCommitted() }
        compose.setContent {
            RaticodeTheme {
                Surface(Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.background) {
                    ConversationThreadView(client, RemHome("idle", "", "", 0, messages, emptyList(), replies = true),
                        RemConversationThread("u-plan", "Write the plan"), onTask = {}, writable = true, sender = sender)
                }
            }
        }
        // No quote: it replies to the thread itself.
        compose.onNodeWithTag("remReplyBar").assertDoesNotExist()
        compose.waitForIdle()
        Screenshots.take("rem-thread-box-empty.png")
        compose.onNodeWithTag("remComposer").assert(hasContentDescription("Message this conversation")).performTextInput("skip phone work")
        compose.onNodeWithContentDescription("Send").performClick()
        compose.waitForIdle()
        assertEquals(listOf("skip phone work" to "u-plan"), sent)
        compose.onNodeWithTag("remConversationThread").assertIsDisplayed()
        compose.onNodeWithTag("remComposer").assert(hasText("skip phone work").not())
        // Reply under Rem's message quotes it in this box, and the next message replies to it.
        compose.onNodeWithTag("conversationReply-plan-1").performClick()
        compose.onNodeWithContentDescription("Replying to Rem: The plan is in the report.", substring = true).assertExists()
        compose.waitForIdle()
        Screenshots.take("rem-thread-box-quote.png")
        compose.onNodeWithTag("remComposer").performTextInput("Add the phone")
        compose.onNodeWithContentDescription("Send").performClick()
        compose.waitForIdle()
        assertEquals(listOf("skip phone work" to "u-plan", "Add the phone" to "plan-1"), sent)
        compose.onNodeWithTag("remReplyBar").assertDoesNotExist()
    }

    /** Without Use Raticode from this phone the thread reads only: no message box, and no Reply. Saved with `-e screenshots true`. */
    @Test fun withoutDesktopControlTheThreadHasNoMessageBox() {
        val client = client()
        val messages = longThread(3)
        compose.setContent {
            RaticodeTheme {
                Surface(Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.background) {
                    ConversationThreadView(client, RemHome("idle", "", "", 0, messages, emptyList(), replies = true),
                        RemConversationThread("u-long", "Go through the backlog"), onTask = {})
                }
            }
        }
        compose.onNodeWithTag("conversationMessage-long-2").assertIsDisplayed()
        compose.onNodeWithTag("remComposer").assertDoesNotExist()
        compose.onNodeWithTag("conversationReply-long-2").assertDoesNotExist()
        Screenshots.take("rem-thread-read-only.png")
    }
}
