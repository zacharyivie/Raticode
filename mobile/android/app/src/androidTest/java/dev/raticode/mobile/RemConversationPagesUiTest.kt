package dev.raticode.mobile

import android.app.Application
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.systemBarsPadding
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.StateRestorationTester
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.test.platform.app.InstrumentationRegistry
import dev.raticode.mobile.live.*
import dev.raticode.mobile.ui.ConversationThreadView
import dev.raticode.mobile.ui.Header
import dev.raticode.mobile.ui.LocalTicketOpener
import dev.raticode.mobile.ui.RemConversationsScreen
import dev.raticode.mobile.ui.RemPage
import kotlinx.coroutines.CompletableDeferred
import dev.raticode.mobile.ui.RaticodeTheme
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import java.time.OffsetDateTime

class RemConversationPagesUiTest {
    @get:Rule val compose = createComposeRule()

    @Test fun recreationKeepsTheOffsetInsideAnExpandedFinalReply() {
        val app = InstrumentationRegistry.getInstrumentation().targetContext.applicationContext as Application
        val client = compose.runOnUiThread { TestClients.make(app) }
        compose.waitUntil(10000) { client.loaded }
        val now = OffsetDateTime.now()
        val root = RemMessage("plan", "user", "How did the phone tests go?", now.minusMinutes(1).toString(), null, "")
        val body = (1..45).joinToString("\n\n") { n ->
            "Check $n passed. The phone reconnected and displayed the last reply without duplicating it."
        }
        val reply = RemMessage("final", "rem", body, now.toString(), null, "", replyRoot = root.id, replySeq = 2)
        val thread = RemConversationThread(root.id, "Phone test results", replies = 1)
        val home = RemHome("idle", "", "", 0, listOf(root, reply), emptyList(), conversationPages = true)
        val restore = StateRestorationTester(compose)
        restore.setContent {
            RaticodeTheme {
                Surface(Modifier.fillMaxSize()) {
                    Column(Modifier.systemBarsPadding()) {
                        Header(thread.title, "1 reply", onBack = {})
                        ConversationThreadView(client, home, thread, onTask = {})
                    }
                }
            }
        }
        val list = compose.onNodeWithTag("remConversationThread")
        val last = compose.onNodeWithTag("conversationMessage-final")
        compose.onNodeWithText("Show more").performClick()
        list.performScrollToIndex(1)
        val height = last.fetchSemanticsNode().size.height
        val viewport = list.fetchSemanticsNode().size.height
        check(height > 3 * viewport)
        list.performSemanticsAction(SemanticsActions.ScrollBy) { it(0f, (height - viewport) / 2f) }
        val top = last.fetchSemanticsNode().positionInRoot.y
        check(top < 0 && top + height > viewport)
        Screenshots.take("rem-expanded.png")
        restore.emulateSavedInstanceStateRestore()
        assertEquals(height, last.fetchSemanticsNode().size.height)
        assertEquals(top, last.fetchSemanticsNode().positionInRoot.y, 1f)
        Screenshots.take("rem-expanded-restored.png")
    }

    @Test fun earlierRepliesKeepTheFirstVisibleReplyInPlace() {
        val app = InstrumentationRegistry.getInstrumentation().targetContext.applicationContext as Application
        lateinit var client: LiveClient
        InstrumentationRegistry.getInstrumentation().runOnMainSync { client = TestClients.make(app) }
        val now = OffsetDateTime.now()
        val root = RemMessage("plan", "user", "Walk me through the release checklist.", now.minusMinutes(206).toString(), null, "")
        val replies = (1..205).map { n ->
            val body = when (n) {
                1 -> "I started with the desktop build."
                2 -> "The installer opened on a clean machine."
                3 -> "I checked REM-12."
                4 -> "The phone connected over Wi-Fi."
                5 -> "I sent the first message from the phone."
                6 -> "The reply appeared on both devices."
                7 -> "I checked the timestamps on the phone."
                8 -> "The phone kept its place after reconnecting."
                else -> "Release check $n passed."
            }
            RemMessage("r$n", "rem", "$n. $body", now.minusMinutes(205L - n).toString(), null, "",
                replyRoot = root.id, replySeq = n.toLong(), previousReplySeq = n - 1L)
        }
        var home by mutableStateOf(RemHome("idle", "", "", 125, replies.takeLast(80), emptyList(),
            replyExtras = listOf(root) + replies.subList(5, 125), conversationPages = true, historyId = "first"))
        val ticket = RemTicket("t12", "REM-12", "Pairing guide", "done")
        val opened = mutableListOf<String>()
        val late = CompletableDeferred<RemHistoryPage>()
        var cancelled = false
        val thread = RemConversationThread(root.id, "Release checklist", replies = 205)
        val requests = mutableListOf<Pair<String, String>>()
        compose.runOnUiThread { client.publish("desktopViews", mapOf("rem.home" to home)) }
        client.readConversationPage = { id, before ->
            requests.add(id to before)
            if (requests.size == 1) RemHistoryPage(listOf(root) + replies.take(5), 0, mapOf(ticket.key to ticket))
            else try { late.await() } finally { cancelled = late.isActive }
        }
        compose.setContent {
            RaticodeTheme {
                Surface(Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.background) {
                    Column(Modifier.systemBarsPadding()) {
                        Header(thread.title, "205 replies", onBack = {})
                        CompositionLocalProvider(LocalTicketOpener provides { t: RemTicket -> opened += t.uid }) {
                            ConversationThreadView(client, home, thread, onTask = {})
                        }
                    }
                }
            }
        }
        val list = compose.onNodeWithTag("remConversationThread")
        compose.onNodeWithTag("conversationMessage-r205").assertIsDisplayed()
        list.performScrollToIndex(0)
        fun replyTop() = compose.onNodeWithTag("conversationMessage-r6").assertIsDisplayed().fetchSemanticsNode().boundsInRoot.top
        val top = replyTop()
        Screenshots.take("rem-earlier-replies.png")
        compose.onNodeWithText("Load earlier replies").performClick()
        compose.waitForIdle()
        assertEquals(listOf("plan" to "r6"), requests)
        Screenshots.take("rem-reading-position.png")
        assertEquals(top, replyTop(), 1f)
        list.performScrollToIndex(0)
        compose.onNodeWithText("Load earlier replies").assertDoesNotExist()
        compose.onNodeWithTag("conversationMessage-r1").assertIsDisplayed()
        Screenshots.take("rem-first-reply.png")
        val pill = compose.onNodeWithContentDescription(TicketMentions.label(ticket), useUnmergedTree = true)
        pill.assertIsDisplayed().performSemanticsAction(SemanticsActions.OnClick)
        assertEquals(listOf("t12"), opened)
        // A normal refresh keeps the page and its ticket metadata.
        compose.runOnIdle { home = home.copy(earlier = 126) }
        pill.assertExists()
        list.performScrollToIndex(205)
        compose.onNodeWithTag("conversationMessage-r205").assertIsDisplayed()
        // A clear can be followed by new messages before the next poll, including reused IDs.
        compose.runOnIdle { home = home.copy(historyId = "second") }
        list.performScrollToIndex(0)
        compose.onNodeWithTag("conversationMessage-r1").assertDoesNotExist()
        pill.assertDoesNotExist()
        compose.onNodeWithText("Load earlier replies").performClick()
        compose.runOnIdle {
            assertEquals(2, requests.size)
            home = home.copy(historyId = "third", messages = emptyList(), replyExtras = emptyList(), earlier = 0)
        }
        compose.runOnIdle {
            assertEquals(true, cancelled)
            late.complete(RemHistoryPage(listOf(root) + replies.take(5), 0, mapOf(ticket.key to ticket)))
        }
        list.assertDoesNotExist()
        pill.assertDoesNotExist()
    }

    @Test fun returningFromAnEarlierTaskRestoresTheReplyAndItsTicket() {
        val app = InstrumentationRegistry.getInstrumentation().targetContext.applicationContext as Application
        val client = compose.runOnUiThread { TestClients.make(app) }
        compose.waitUntil(10000) { client.loaded }
        val now = OffsetDateTime.now()
        val task = RemTask("task", "Check phone pairing", "develop", "enabled", 1,
            RemSchedule("once", "", "", emptyList(), 0), "", "", null, null,
            prompt = "Pair a phone and check that replies appear on both devices.")
        val work = RemWork(task.id, "run", "thread", task.title, state = "succeeded")
        val ticket = RemTicket("t12", "REM-12", "Pairing guide", "done")
        val root = RemMessage("plan", "user", "Walk me through the release checklist.", now.minusMinutes(286).toString(), null, "")
        val thread = RemConversationThread(root.id, "Release checklist", replies = 205)
        val replies = (1..205).map { n ->
            val body = when (n) {
                10 -> "I opened the pairing guide."
                11 -> "I checked REM-12."
                12 -> "The phone connected over Wi-Fi."
                13 -> "I sent a message from the phone."
                14 -> "The reply appeared on both devices."
                15 -> "The phone reconnected after a restart."
                16 -> "The conversation kept its place."
                else -> "Release check $n passed."
            }
            RemMessage("r$n", "rem", "$n. $body", now.minusMinutes(285L - n).toString(), work.takeIf { n == 12 }, "",
                replyRoot = root.id, replySeq = n.toLong(), previousReplySeq = n - 1L)
        }
        val chat = (1..80).map { RemMessage("other$it", "rem", "Other chat $it", now.minusMinutes(80L - it).toString(), null, "") }
        val home = RemHome("idle", "", "", 206, chat, listOf(task), conversationThreads = listOf(thread),
            conversationPages = true, historyId = "first")
        val reads = mutableListOf<String>()
        val opened = mutableListOf<String>()
        compose.runOnUiThread {
            client.publish("desktopControl", true)
            client.publish("connected", true)
            client.publish("desktopViews", mapOf("rem.home" to home, "rem.task:task" to task))
            client.readConversationPage = { id, before ->
                assertEquals(root.id, id)
                reads += before
                val end = if (before.isEmpty()) replies.size else before.drop(1).toInt() - 1
                val page = replies.take(end).takeLast(50)
                RemHistoryPage(listOf(root) + page, 0, if (page.any { it.id == "r11" }) mapOf(ticket.key to ticket) else emptyMap())
            }
        }
        val restore = StateRestorationTester(compose)
        restore.setContent {
            RaticodeTheme {
                Surface(Modifier.fillMaxSize().systemBarsPadding(), color = MaterialTheme.colorScheme.background) {
                    RemPage(client, onTicket = { opened += it.uid })
                }
            }
        }
        compose.onNodeWithTag("remMenu").performClick()
        compose.onNodeWithTag("remConversationsButton").performClick()
        compose.onNodeWithText(thread.title).performClick()
        val list = compose.onNodeWithTag("remConversationThread")
        compose.onNodeWithTag("conversationMessage-r205").assertIsDisplayed()
        repeat(3) {
            list.performScrollToIndex(0)
            compose.onNodeWithTag("conversationEarlier").performClick()
            compose.waitForIdle()
        }
        assertEquals(listOf("", "r156", "r106", "r56"), reads)
        list.performScrollToIndex(6) // Root, button, then replies 6 through 205.
        list.performSemanticsAction(SemanticsActions.ScrollBy) { it(0f, 35f) }
        fun replyTop() = compose.onNodeWithTag("conversationMessage-r11").assertIsDisplayed().fetchSemanticsNode().boundsInRoot.top
        val top = replyTop()
        Screenshots.take("rem-before-task.png")
        compose.onNodeWithTag("conversationTask-r12").performClick()
        compose.onNodeWithTag("remFactKind").assertIsDisplayed()
        // Chat history fills the last gap while the task covers the conversation.
        // Reply 10 now occupies row 10, so restoring row 6 would be wrong.
        compose.runOnIdle { client.publish("remEarlierExtras", listOf(root) + replies.take(5)) }
        compose.onNodeWithContentDescription("Back").performClick()
        assertEquals(top, replyTop(), 1f)
        Screenshots.take("rem-after-task.png")
        restore.emulateSavedInstanceStateRestore()
        assertEquals(top, replyTop(), 1f)
        Screenshots.take("rem-recreated.png")
        compose.onNodeWithContentDescription(TicketMentions.label(ticket), useUnmergedTree = true)
            .assertIsDisplayed().performSemanticsAction(SemanticsActions.OnClick)
        assertEquals(listOf(ticket.uid), opened)
        list.performScrollToIndex(0)
        compose.onNodeWithTag("conversationMessage-r1").assertIsDisplayed()
        compose.onNodeWithTag("conversationEarlier").assertDoesNotExist()
        list.performScrollToIndex(205)
        compose.onNodeWithTag("conversationMessage-r205").assertIsDisplayed()
        assertEquals(4, reads.size)
    }

    @Test fun clearingHistoryClosesTheOpenConversation() {
        val app = InstrumentationRegistry.getInstrumentation().targetContext.applicationContext as Application
        lateinit var client: LiveClient
        val root = RemMessage("plan", "user", "Review the release", "", null, "")
        val thread = RemConversationThread(root.id, "Release checklist")
        var home by mutableStateOf(RemHome("idle", "", "", 0, listOf(root), emptyList(),
            conversationThreads = listOf(thread), conversationPages = true, historyId = "first"))
        var open by mutableStateOf<String?>(root.id)
        InstrumentationRegistry.getInstrumentation().runOnMainSync {
            client = TestClients.make(app)
            client.publish("desktopControl", true)
            client.publish("desktopViews", mapOf("rem.home" to home))
        }
        compose.setContent {
            RaticodeTheme {
                Surface(Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.background) {
                    Column(Modifier.systemBarsPadding()) {
                        RemConversationsScreen(client, home, open, onOpen = { open = it }, onTask = {}, onBack = {})
                    }
                }
            }
        }
        compose.onNodeWithTag("conversationMessage-plan").assertIsDisplayed()
        compose.runOnIdle { home = home.copy(historyId = "next", messages = emptyList(), conversationThreads = emptyList()) }
        compose.onNodeWithTag("conversationMessage-plan").assertDoesNotExist()
        compose.onNodeWithText("Conversations").assertIsDisplayed()
        compose.runOnIdle { assertEquals(null, open) }
        Screenshots.take("rem-cleared-conversation.png")
    }
}
