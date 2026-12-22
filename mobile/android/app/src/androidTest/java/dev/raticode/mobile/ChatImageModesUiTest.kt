package dev.raticode.mobile

import android.app.Application
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.Composable
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.ui.Modifier
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.unit.dp
import androidx.test.platform.app.InstrumentationRegistry
import dev.raticode.mobile.live.*
import dev.raticode.mobile.ui.ChatImageSource
import dev.raticode.mobile.ui.ConversationThreadView
import dev.raticode.mobile.ui.MarkdownFileView
import dev.raticode.mobile.ui.LocalChatImages
import dev.raticode.mobile.ui.RaticodeTheme
import dev.raticode.mobile.ui.RemConversation
import dev.raticode.mobile.ui.SelfWorkBody
import dev.raticode.mobile.ui.TicketDetailView
import dev.raticode.mobile.ui.TicketHistoryView
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import java.time.OffsetDateTime

/**
 * The phone asks the desktop for a web image (the `media.image` read) only where the desktop would load it: on sight in a
 * reply that used web tools and in an opened Markdown file, after a tap in any other reply or conversation thread, and never in
 * ticket text or the self-work summary.
 */
class ChatImageModesUiTest {
    @get:Rule val compose = createComposeRule()

    private val chart = "https://example.com/trend.png"
    private val now = OffsetDateTime.now()

    /** Every media.image read the screen asked for, in order. The desktop answers each with a small bar chart. */
    private val requested = mutableListOf<String>()
    private val images = mutableStateMapOf<String, ChatImage>()
    private val source = ChatImageSource(true, { images[it] }, { url -> requested += url; images[url] = ChatImage.Ready(picture()) })

    private fun picture(): Bitmap = Bitmap.createBitmap(640, 360, Bitmap.Config.ARGB_8888).also { bitmap ->
        Canvas(bitmap).apply {
            drawColor(Color.rgb(241, 245, 249))
            val bar = Paint().apply { color = Color.rgb(79, 70, 229) }
            listOf(120, 190, 150, 260, 220, 300).forEachIndexed { i, h -> drawRect(60f + i * 90f, 330f - h, 120f + i * 90f, 330f, bar) }
        }
    }

    private fun show(content: @Composable () -> Unit) = compose.setContent {
        RaticodeTheme {
            Surface(color = MaterialTheme.colorScheme.background) {
                CompositionLocalProvider(LocalChatImages provides source) { content() }
            }
        }
    }

    private fun reads(): List<String> { compose.waitForIdle(); return requested.toList() }

    private fun screenshot(name: String) {
        compose.waitForIdle()
        Screenshots.take("raticode-$name.png")
    }

    private fun reply(loadOnSight: Boolean, result: RemResult? = null) = RemHome("idle", "claude_code", "claude-opus-5-5", 0, listOf(
        RemMessage("ask", "user", "How did the week go?", now.minusMinutes(2).toString(), null, ""),
        RemMessage("answer", "rem", "Here is the week.\n\n![trend chart]($chart)", now.minusMinutes(1).toString(), null, "",
            result = result, loadWebImages = loadOnSight),
    ), emptyList())

    private fun showReply(home: RemHome) {
        val app = InstrumentationRegistry.getInstrumentation().targetContext.applicationContext as Application
        lateinit var client: LiveClient
        InstrumentationRegistry.getInstrumentation().runOnMainSync { client = TestClients.make(app) }
        show { RemConversation(client, home, onTask = {}, onThread = {}, onSuggest = {}) }
    }

    @Test fun aReplyWithoutSourcesAsksTheDesktopOnlyAfterATap() {
        showReply(reply(loadOnSight = false))
        val tile = compose.onNodeWithText("Show image · loads from example.com", useUnmergedTree = true)
        tile.assertExists()
        compose.onNodeWithText("trend chart", useUnmergedTree = true).assertExists()
        assertEquals(emptyList<String>(), reads())
        screenshot("chat-image-tap")
        compose.onNodeWithText("Show image · loads from example.com", useUnmergedTree = true).performClick()
        assertEquals(listOf(chart), reads())
        compose.onNodeWithContentDescription("trend chart").assertExists()
        screenshot("chat-image-tapped")
        compose.onAllNodesWithText("Show image", substring = true, useUnmergedTree = true).assertCountEquals(0)
        assertEquals(listOf(chart), reads())
    }

    @Test fun aReplyWhoseResultHasSourcesLoadsItsImageWithNoTap() {
        val sources = listOf(RemSource("https://example.com/a", "Weekly numbers", "cited"))
        showReply(reply(loadOnSight = true, RemResult("Weekly report", "research", "succeeded", RemChecks(0, 0, 0), emptyList(), sources, "")))
        assertEquals(listOf(chart), reads())
        compose.onAllNodesWithText("Show image", substring = true, useUnmergedTree = true).assertCountEquals(0)
        compose.onNodeWithContentDescription("trend chart").assertExists()
        screenshot("chat-image-on-sight")
    }

    @Test fun aTicketCommentShowsOnlyTheImagesAltText() {
        val entry = TicketComment("1", now.toString(), "rem", "Rem", "comment", "", "See ![the failing graph](https://example.com/graph.png) here.",
            "", "", "", emptyList())
        show {
            Column(Modifier.verticalScroll(rememberScrollState()).padding(16.dp)) {
                TicketHistoryView("/t1", TicketTimeline(null, listOf(entry), 0, true), supported = true, connected = true, busy = false) {}
            }
        }
        compose.onNodeWithText("See the failing graph here.", substring = true).assertExists()
        compose.onAllNodesWithText("Show image", substring = true, useUnmergedTree = true).assertCountEquals(0)
        assertEquals(emptyList<String>(), reads())
        screenshot("ticket-image-alt")
    }

    @Test fun theSelfWorkSummaryShowsOnlyTheImagesAltText() {
        val json = JSONObject("""{"settings":{"enabled":true,"max_threads":1,"auto_pull_backlog":false,"idle_minutes":15,"revision":1},
            "limits":{"max_threads_min":1,"max_threads_max":16},
            "state":{"mode":"waiting","active_threads":0,"thread_limit":1,"todo_remaining":0,"proposals_waiting":0,"assigned_projects":1,
              "outside_projects":0,"board_enabled":true,"activity":[],"last_prompt_at":"","starts_at":"","detail":"Out of work."},
            "report":{"since":"2026-11-10T13:59:12+00:00","updated_at":"2026-11-10T13:59:13+00:00","unseen":false,
              "summary":"Researched 1 project, see ![the trend](https://example.com/trend.png)",
              "tickets_added":[],"duplicates_merged":[],"work_done":[],
              "notes":[{"text":"Read the login page's error logs.","at":"2026-11-10T13:59:12+00:00"}]}}""")
        val view = DesktopViews.parse(Kanban.SELF_WORK, json) as SelfWorkView
        show {
            SelfWorkBody(view, null, busy = false, connected = true, error = null, showSettings = false, onSettings = {},
                projectsEnabled = true, onProjects = {}, onTicket = {}, onSeen = {}) {}
        }
        compose.onNodeWithTag("selfWork").performScrollToNode(hasTestTag("selfWorkSummary"))
        // A long summary shows its first sentence until opened; the whole text is what renders the Markdown.
        compose.onAllNodesWithTag("selfWorkSummary-toggle").fetchSemanticsNodes().firstOrNull()?.let {
            compose.onNodeWithTag("selfWorkSummary-toggle").performClick()
        }
        compose.onNodeWithText("Researched 1 project, see the trend", substring = true).assertExists()
        compose.onAllNodesWithText("Show image", substring = true, useUnmergedTree = true).assertCountEquals(0)
        assertEquals(emptyList<String>(), reads())
        screenshot("selfwork-summary-image-alt")
    }

    @Test fun aTicketsWhyResultAndDetailsShowOnlyTheImagesAltText() {
        val ticket = KanbanTicket("t7", "REM-7", "Fix the login page", "The page breaks on small screens, see ![the broken login](https://example.com/login.png).",
            "todo", "high", Kanban.REM, "Rem", false, "Users can't sign in on phones, see ![the error chart](https://example.com/errors.png).", "", "Rem", "", "",
            3, false, "", summary = "Moved the form, see ![the fixed login](https://example.com/fixed.png).", kind = "develop", project = "Raticode",
            autoApproved = true)
        show { TicketDetailView(ticket, null, null, historySupported = true, connected = true, busy = false, onAction = {}) }
        compose.onAllNodesWithTag("kanbanWhyText-toggle").fetchSemanticsNodes().firstOrNull()?.let { compose.onNodeWithTag("kanbanWhyText-toggle").performClick() }
        compose.onAllNodesWithTag("kanbanResultText-toggle").fetchSemanticsNodes().firstOrNull()?.let { compose.onNodeWithTag("kanbanResultText-toggle").performClick() }
        compose.onNodeWithText("see the error chart.", substring = true).assertExists()
        compose.onNodeWithText("see the fixed login.", substring = true).assertExists()
        compose.onNodeWithText("see the broken login.", substring = true).assertExists()
        compose.onAllNodesWithText("Show image", substring = true, useUnmergedTree = true).assertCountEquals(0)
        assertEquals(emptyList<String>(), reads())
        screenshot("ticket-page-image-alt")
    }

    @Test fun aConversationThreadsReplyWithoutSourcesWaitsForATap() {
        val app = InstrumentationRegistry.getInstrumentation().targetContext.applicationContext as Application
        lateinit var client: LiveClient
        InstrumentationRegistry.getInstrumentation().runOnMainSync { client = TestClients.make(app) }
        val messages = listOf(
            RemMessage("u-week", "user", "How did the week go?", now.minusMinutes(2).toString(), null, ""),
            RemMessage("week-1", "rem", "Here is the week.\n\n![trend chart]($chart)", now.minusMinutes(1).toString(), null, "", replyRoot = "u-week"),
        )
        val home = RemHome("idle", "", "", 0, messages, emptyList(), replies = true)
        show { ConversationThreadView(client, home, RemConversationThread("u-week", "How did the week go?"), onTask = {}) }
        compose.onNodeWithText("Show image · loads from example.com", useUnmergedTree = true).assertExists()
        assertEquals(emptyList<String>(), reads())
        screenshot("conversation-image-tap")
    }

    @Test fun aMarkdownFileLoadsItsImageOnSight() {
        show { MarkdownFileView("# Weekly notes\n\nThe numbers went up.\n\n![trend chart]($chart)") }
        assertEquals(listOf(chart), reads())
        compose.onNodeWithContentDescription("trend chart").assertExists()
        compose.onAllNodesWithText("Show image", substring = true, useUnmergedTree = true).assertCountEquals(0)
        screenshot("file-image-on-sight")
    }
}
