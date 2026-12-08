package dev.raticode.mobile

import android.app.Application
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.ui.Modifier
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.test.platform.app.InstrumentationRegistry
import dev.raticode.mobile.live.*
import dev.raticode.mobile.ui.ConversationThreadView
import dev.raticode.mobile.ui.RaticodeTheme
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import java.time.LocalDate
import java.time.LocalTime
import java.time.OffsetDateTime
import java.time.ZoneId

/**
 * An opened conversation thread shows each message as Rem's chat does: Rem's words as Markdown, the files it links as
 * tiles, a task line that opens the task, and Show more on a long message.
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
                    ConversationThreadView(client, home, RemConversationThread("u-plan", "Write the plan"), onReply = {}, onTask = { opened += it })
                }
            }
        }
        // Markdown, not its marks: bold and the link read as words.
        compose.onNodeWithText("Bold findings are in the report.", substring = true).assertExists()
        assertEquals(0, compose.onAllNodes(hasText("**", substring = true)).fetchSemanticsNodes().size)
        assertEquals(0, compose.onAllNodes(hasText("](<", substring = true)).fetchSemanticsNodes().size)
        // The file it links is a tile under it.
        compose.onNode(hasTestTag("remLinkedFiles") and hasAnyAncestor(hasTestTag("conversationMessage-plan-1"))).assertExists()
        compose.onNodeWithContentDescription("plan.html", substring = true).assertExists()
        // A long message folds with Show more, which opens it to its last line.
        val toggle = compose.onNode(hasTestTag("remFoldToggle") and hasAnyAncestor(hasTestTag("conversationMessage-plan-2")))
        toggle.performScrollTo().assert(hasText("Show more"))
        toggle.performClick()
        toggle.assert(hasText("Show less"))
        compose.onNodeWithText("Line 40 of the long answer.").performScrollTo().assertIsDisplayed()
        // The task line opens its task.
        compose.onNodeWithTag("conversationTask-plan-2").performScrollTo().performClick()
        assertEquals(listOf("t-fix"), opened)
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
                    ConversationThreadView(client, home, RemConversationThread("u-old", "Where did we leave the export?"), onReply = {}, onTask = {})
                }
            }
        }
        val twentyFour = android.text.format.DateFormat.is24HourFormat(app)
        compose.onNodeWithText("Mar 4, ${today.year - 1}, ${if (twentyFour) "09:05" else "9:05 AM"}").assertExists()
        compose.onNodeWithText("Yesterday, ${if (twentyFour) "16:30" else "4:30 PM"}").assertExists()
        compose.onNodeWithText(if (twentyFour) "13:51" else "1:51 PM").assertExists()
        // This year's number shows nowhere: not on today's message, and not on yesterday's.
        assertEquals(0, compose.onAllNodes(hasText(", ${today.year}", substring = true)).fetchSemanticsNodes().size)
    }
}
