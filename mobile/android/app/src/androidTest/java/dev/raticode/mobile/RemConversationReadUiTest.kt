package dev.raticode.mobile

import android.app.Application
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleOwner
import androidx.lifecycle.LifecycleRegistry
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.test.platform.app.InstrumentationRegistry
import dev.raticode.mobile.live.*
import dev.raticode.mobile.ui.ConversationList
import dev.raticode.mobile.ui.Header
import dev.raticode.mobile.ui.RaticodeTheme
import dev.raticode.mobile.ui.RemConversation
import dev.raticode.mobile.ui.RemConversationsScreen
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import java.time.OffsetDateTime

/** Reading replies in chat and Conversations acknowledges only the sequence each screen displayed. */
class RemConversationReadUiTest {
    @get:Rule val compose = createComposeRule()

    /** The app's foreground and background, as the activity's lifecycle says. */
    private class TestOwner : LifecycleOwner {
        val registry = LifecycleRegistry.createUnsafe(this)
        override val lifecycle: Lifecycle get() = registry
    }

    @Test fun readingAGroupsRepliesInTheForegroundMarksItsThreadRead() {
        val app = InstrumentationRegistry.getInstrumentation().targetContext.applicationContext as Application
        lateinit var client: LiveClient
        InstrumentationRegistry.getInstrumentation().runOnMainSync { client = TestClients.make(app) }
        val now = OffsetDateTime.now().toString()
        val root = RemMessage("u-login", "user", "Fix the login", now, null, "", replies = RemReplies(2, listOf("login-1", "login-2")))
        val replies = listOf(RemMessage("login-1", "rem", "Looking at it.", now, null, "", replyRoot = "u-login"),
            RemMessage("login-2", "rem", "Fixed the login.", now, null, "", replyRoot = "u-login"))
        val docs = RemMessage("u-docs", "user", "Update the docs", now, null, "", replies = RemReplies(1, listOf("docs-1")))
        val docsReply = RemMessage("docs-1", "rem", "Updated them.", now, null, "", replyRoot = "u-docs")
        val threads = listOf(RemConversationThread("u-login", "Fix the login", unread = true, replies = 2, updatedAt = now, seq = 9),
            RemConversationThread("u-docs", "Update the docs", unread = true, replies = 1, updatedAt = now, seq = 6))
        var home by mutableStateOf(RemHome("idle", "", "", 0, listOf(docs, docsReply, root, replies.first()), emptyList(),
            replies = true, replyGroups = true, conversationThreads = threads))
        val owner = TestOwner().apply { registry.currentState = Lifecycle.State.RESUMED }
        val read = mutableListOf<RemConversationThread>()
        compose.setContent {
            CompositionLocalProvider(LocalLifecycleOwner provides owner) {
                RaticodeTheme {
                    Surface(Modifier.fillMaxSize().safeDrawingPadding(), color = MaterialTheme.colorScheme.background) {
                        RemConversation(client, home, onTask = {}, onThread = {}, onSuggest = {}, onThreadRead = { read.add(it) })
                    }
                }
            }
        }
        compose.waitForIdle()
        assertEquals(emptyList<RemConversationThread>(), read)
        // An older desktop lists two replies without latest_id. Only the first has arrived.
        compose.onNodeWithText("2 replies").performScrollTo().performClick()
        compose.onNodeWithText("Looking at it.").assertIsDisplayed()
        compose.runOnIdle { assertEquals(emptyList<RemConversationThread>(), read) }
        Screenshots.take("rem-chat-first-reply.png")
        compose.runOnIdle { home = home.copy(messages = home.messages + replies.last()) }
        compose.onNodeWithText("Fixed the login.").assertIsDisplayed()
        compose.waitForIdle()
        assertEquals(threads.take(1), read)
        // In the background, opening another group's replies sends nothing until the app comes back.
        compose.runOnIdle { owner.registry.currentState = Lifecycle.State.CREATED }
        compose.onNodeWithText("1 reply").performScrollTo().performClick()
        compose.waitForIdle()
        assertEquals(threads.take(1), read)
        compose.runOnIdle { owner.registry.currentState = Lifecycle.State.RESUMED }
        compose.waitForIdle()
        assertEquals(threads, read)
        Screenshots.take("rem-chat-read.png")
    }

    @Test fun leavingOrFailingDoesNotReadAndRetryOnlyReadsTheDisplayedMessage() {
        val app = InstrumentationRegistry.getInstrumentation().targetContext.applicationContext as Application
        val client = compose.runOnUiThread { TestClients.make(app) }
        compose.waitUntil(10000) { client.loaded }
        val now = OffsetDateTime.now().toString()
        val thread = RemConversationThread("plan", "Release date", unread = true, replies = 1, startedBy = "user",
            rems = listOf("rem"), seq = 9, latestId = "date")
        val other = thread.copy(id = "other", title = "Team meeting", seq = 7, latestId = "time")
        val home = RemHome("idle", "", "", 4, listOf(RemMessage("today", "rem", "Good morning", now, null, "")),
            emptyList(), search = true, replies = true, conversationThreads = listOf(thread, other))
        val changes = mutableListOf<JSONObject>()
        val active = LiveClient::class.java.getDeclaredField("historyRequest").apply { isAccessible = true }
        var request = 0
        client.readRemPage = { _, params -> "${params.getString("through")}-${++request}" }
        fun answer(id: String, body: JSONObject?) {
            compose.waitUntil(10000) { active.get(client) == id }
            client.receiveRemSearch(RemSearch.HISTORY, id, body, "", "Your computer couldn't send the messages.")
            compose.waitForIdle()
        }
        fun page(root: String, reply: String) = JSONObject().put("earlier", 2).put("messages", JSONArray()
            .put(JSONObject().put("id", root).put("role", "user").put("body", "When is the release?").put("created_at", now))
            .put(JSONObject().put("id", reply).put("role", "rem").put("body", "On Friday.").put("reply_root", root).put("created_at", now)))
        compose.runOnIdle {
            client.publish("connected", true)
            client.publish("desktopControl", true)
            client.publish("desktopViews", mapOf("rem.home" to home))
        }
        var open by mutableStateOf<String?>(null)
        compose.setContent {
            RaticodeTheme {
                Surface(Modifier.fillMaxSize()) {
                    Column(Modifier.safeDrawingPadding()) {
                        RemConversationsScreen(client, client.desktopViews["rem.home"] as RemHome, open, onOpen = { open = it },
                            onTask = {}, onChange = { changes.add(it) }) { open = null }
                    }
                }
            }
        }
        compose.onNodeWithText(other.title).performClick()
        compose.onNodeWithContentDescription("Back to conversations").performClick()
        answer("other-1", page("other", "time"))
        assertEquals(0, changes.size)
        compose.onNodeWithText(thread.title).performClick()
        answer("plan-2", null)
        compose.onNodeWithText("Retry").assertIsDisplayed()
        assertEquals(0, changes.size)
        Screenshots.take("rem-conversation-retry.png")
        compose.onNodeWithText("Retry").performClick()
        compose.runOnIdle {
            client.publish("desktopViews", mapOf("rem.home" to home.copy(conversationThreads =
                listOf(thread.copy(seq = 10, latestId = "later", replies = 2), other))))
        }
        answer("plan-3", page("plan", "date"))
        compose.onNodeWithTag("conversationMessage-date").assertIsDisplayed()
        assertEquals("plan", changes.single().getString("root_id"))
        assertEquals(9L, changes.single().getLong("read_seq"))
        Screenshots.take("rem-conversation-loaded.png")
    }

    @Test fun openingAndMarkAllReadUseEachDisplayedSequence() {
        val now = OffsetDateTime.now().toString()
        val login = RemConversationThread("login", "Fix the login on Safari", unread = true, forYou = true, replies = 2,
            updatedAt = now, startedBy = "user", rems = listOf("rem"), seq = 9)
        val audit = RemConversationThread("audit", "Review the sync changes", unread = true, replies = 1,
            updatedAt = now, startedBy = "rem", rems = listOf("rem"), seq = 7)
        var threads by mutableStateOf(listOf(login, audit))
        val changes = mutableListOf<org.json.JSONObject>()
        val batches = mutableListOf<org.json.JSONArray>()
        var opened = ""
        compose.setContent {
            RaticodeTheme {
                Surface(Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.background) {
                    Column(Modifier.safeDrawingPadding()) {
                        Header("Conversations", onBack = {}, backLabel = "Back to chat")
                        ConversationList(threads, listOf(Rems.DEFAULT), emptyMap(), true, emptySet(), onToggle = {},
                            onOpen = { opened = it.id }, onChange = { changes.add(it) }, onRename = { _, _ -> null },
                            onMarkAllRead = { unread ->
                                RemConversations.markAllRead(unread, DesktopFeatures(remConversationReads = true)) { op, params ->
                                    assertEquals(RemConversations.READ_ALL, op)
                                    batches.add(params.getJSONArray("reads"))
                                }
                            })
                    }
                }
            }
        }
        compose.onNodeWithText(login.title).performClick()
        assertEquals(login.id, opened)
        assertEquals(0, changes.size)
        compose.onNodeWithText("Mark all read").performClick()
        // The desktop replies after another message arrived in the first thread.
        compose.runOnIdle { threads = listOf(login.copy(seq = 10, replies = 3), audit.copy(unread = false)) }
        compose.onNodeWithContentDescription("Mark all 1 unread conversation thread as read").assertIsDisplayed()
        val batch = batches.single()
        assertEquals(listOf("login" to 9L, "audit" to 7L), (0 until batch.length()).map { index ->
            val item = batch.getJSONObject(index)
            item.getString("root_id") to item.getLong("read_seq")
        })
        Screenshots.take("rem-conversations-late-reply.png")
        compose.onNodeWithContentDescription("Options for ${login.title}").performClick()
        compose.onNodeWithText("Mark as read").performClick()
        assertEquals(10L, changes.last().getLong("read_seq"))
        compose.onNodeWithContentDescription("Options for ${audit.title}").performClick()
        compose.onNodeWithText("Mark as unread").performClick()
        assertEquals(false, changes.last().getBoolean("read"))
        assertEquals(false, changes.last().has("read_seq"))
    }
}
