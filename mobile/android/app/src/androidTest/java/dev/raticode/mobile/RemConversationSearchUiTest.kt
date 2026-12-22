package dev.raticode.mobile

import android.app.Application
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.saveable.rememberSaveableStateHolder
import androidx.compose.ui.test.junit4.StateRestorationTester
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.test.platform.app.InstrumentationRegistry
import dev.raticode.mobile.live.*
import dev.raticode.mobile.ui.ConversationPrefs
import dev.raticode.mobile.ui.ConversationThreadView
import dev.raticode.mobile.ui.RaticodeTheme
import dev.raticode.mobile.ui.RemConversationsScreen
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import java.time.OffsetDateTime
import java.util.concurrent.ConcurrentLinkedQueue

class RemConversationSearchUiTest {
    @get:Rule val compose = createComposeRule()

    private data class Read(val op: String, val params: JSONObject, val id: String)

    private val app get() = InstrumentationRegistry.getInstrumentation().targetContext.applicationContext as Application
    private lateinit var client: LiveClient
    private val reads = ConcurrentLinkedQueue<Read>()

    @org.junit.Before fun connect() {
        client = compose.runOnUiThread { TestClients.make(app) }
        compose.waitUntil(10000) { client.loaded }
        client.readRemPage = { op, params ->
            java.util.UUID.randomUUID().toString().also { reads.add(Read(op, params, it)) }
        }
    }

    private fun nextRead(op: String): Read {
        compose.waitUntil(10000) { reads.isNotEmpty() }
        return reads.remove().also { assertEquals(op, it.op) }
    }
    private val pending = LiveClient::class.java.getDeclaredField("conversationReads").apply { isAccessible = true }
    private fun Read.answer(body: JSONObject, stale: Boolean = false) {
        // The sync thread registers the request after readRemPage returns.
        if (!stale) compose.waitUntil(10000) { (pending.get(client) as Map<*, *>).containsKey(id) }
        client.receiveRemSearch(op, id, body, "", "")
        compose.waitForIdle()
    }

    @Test fun overlappingHistoryOpensAtTheNewestReplyAndKeepsItLastAfterPaging() {
        val now = OffsetDateTime.now().minusDays(12)
        fun note(i: Int) = RemMessage("note-$i", "rem", "Survey update $i", now.plusMinutes(i.toLong()).toString(),
            null, "", replyRoot = "root")
        val home = RemHome("idle", "", "", 200, emptyList(), emptyList(), conversationSearch = true)
        val thread = RemConversationThread("root", "North Lighthouse", replies = 120, unread = true, seq = 121, latestId = "note-119")
        val seen = mutableListOf<String>()
        compose.runOnIdle {
            client.publish("connected", true)
            client.publish("desktopControl", true)
            client.publish("remEarlier", (5..119).map(::note))
        }
        compose.setContent {
            RaticodeTheme(darkTheme = false) {
                Surface(Modifier.fillMaxSize()) {
                    Column(Modifier.safeDrawingPadding()) {
                        ConversationThreadView(client, home, thread, onTask = {}, onRead = { seen.add(it.latestId) })
                    }
                }
            }
        }
        fun history(start: Int, end: Int): JSONObject {
            val root = JSONObject().put("id", "root").put("role", "user").put("body", "How is the survey going?")
                .put("created_at", now.toString()).put("replies", JSONObject().put("count", end)
                    .put("ids", JSONArray((0 until end).map { "note-$it" })))
            val messages = JSONArray().put(root)
            for (i in start until end) {
                val m = note(i)
                messages.put(JSONObject().put("id", m.id).put("role", m.role).put("body", m.body)
                    .put("created_at", m.createdAt).put("reply_root", m.replyRoot))
            }
            return JSONObject().put("messages", messages).put("earlier", start)
        }
        nextRead(RemSearch.HISTORY).answer(history(23, 120))
        compose.waitUntil(10000) { compose.onAllNodesWithTag("remConversationThread").fetchSemanticsNodes().isNotEmpty() }
        compose.onNodeWithTag("conversationMessage-note-119").assertIsDisplayed()
        assertEquals(listOf("note-119"), seen)
        Screenshots.take("conversation-newest.png")
        val list = compose.onNodeWithTag("remConversationThread")
        list.performScrollToIndex(0)
        compose.onNodeWithTag("conversationMessage-note-5").assertIsDisplayed()
        compose.onNodeWithText("Show earlier replies (5)").performClick()
        val previous = nextRead(RemSearch.HISTORY)
        assertEquals("note-23", previous.params.getString("before"))
        previous.answer(history(0, 23))
        compose.waitUntil(10000) { compose.onAllNodesWithTag("conversationMessage-note-0").fetchSemanticsNodes().isNotEmpty() }
        compose.onNodeWithTag("conversationMessage-note-0").assertIsDisplayed()
        compose.onNodeWithText("Show earlier replies (5)").assertDoesNotExist()
        Screenshots.take("conversation-first.png")
        list.performScrollToIndex(120)
        compose.onNodeWithTag("conversationMessage-note-119").assertIsDisplayed()
        assertEquals(listOf("note-119"), seen)
    }

    @Test fun findOlderNameWithMineAndAstraThenOpenAndClear() {
        val now = OffsetDateTime.now()
        val pin = RemConversationThread("pin", "Harbor map", involved = true, unread = true, pinned = true, replies = 2,
            updatedAt = now.toString(), startedBy = "user", rems = listOf("astra"))
        val home = RemHome("idle", "", "", 200, emptyList(), emptyList(), conversationSearch = true, replies = true,
            rems = listOf(Rems.DEFAULT, RemPerson("astra", "Astra", "teal")), conversationThreads = listOf(pin,
                pin.copy(id = "other", title = "Check the tides", involved = false, startedBy = "astra", pinned = false),
                pin.copy(id = "default", title = "Meeting notes", rems = listOf("rem"), pinned = false)))
        val changes = mutableListOf<JSONObject>()
        val previous = ConversationPrefs.mine(app)
        ConversationPrefs.saveMine(app, false)
        try {
            compose.runOnIdle {
                client.publish("connected", true)
                client.publish("desktopControl", true)
                client.publish("desktopViews", mapOf("rem.home" to home))
            }
            val restoration = StateRestorationTester(compose)
            restoration.setContent {
                val saved = rememberSaveableStateHolder()
                var open by rememberSaveable { mutableStateOf<String?>(null) }
                var task by rememberSaveable { mutableStateOf<String?>(null) }
                RaticodeTheme(darkTheme = false) {
                    Surface(Modifier.fillMaxSize()) {
                        Column(Modifier.safeDrawingPadding()) {
                            if (task != null) TextButton(onClick = { task = null }) { Text("Return from task") }
                            else RemConversationsScreen(client, home, open, { open = it }, { task = it }, remFilter = "astra",
                                saved = saved, onChange = { changes.add(it) }) { open = null }
                        }
                    }
                }
            }
            val input = compose.onNodeWithTag("conversationSearch")
            input.performTextInput("lighthouse")
            val stale = nextRead(RemSearch.SEARCH)
            assertFalse(stale.params.getBoolean("mine"))
            compose.onNodeWithTag("conversationsMine").performClick()
            val first = nextRead(RemSearch.SEARCH)
            assertEquals("conversations", first.params.getString("scope"))
            assertEquals("lighthouse", first.params.getString("query"))
            assertEquals("astra", first.params.getString("rem_id"))
            assertTrue(first.params.getBoolean("mine"))
            fun page(id: String, name: String, seq: Int) = JSONObject().put("conversation_threads", JSONArray().put(
                JSONObject().put("id", id).put("title", name).put("renamed", true).put("involved", true)
                    .put("rems", JSONArray().put("astra")).put("started_by", "user").put("updated_at", now.minusDays(12).toString())
                    .put("unread", true).put("latest_id", "answer").put("seq", seq).put("replies", if (id == "old") 2 else 1)))
            first.answer(page("plan", "Lighthouse restoration plan", 45).put("next", 45))
            stale.answer(page("stale", "Wrong match", 48), stale = true)
            compose.onNodeWithText("Wrong match").assertDoesNotExist()
            compose.onNodeWithText("Show more matches").performClick()
            val more = nextRead(RemSearch.SEARCH)
            assertEquals(45, more.params.getInt("before"))
            assertTrue(more.params.getBoolean("mine"))
            assertEquals("astra", more.params.getString("rem_id"))
            more.answer(page("old", "North Lighthouse", 9))
            compose.onNodeWithText("Lighthouse restoration plan").assertIsDisplayed()
            compose.onNodeWithText("North Lighthouse").assertIsDisplayed()
            assertTrue(changes.isEmpty())
            Screenshots.take("conversation-names.png")
            compose.onNodeWithText("North Lighthouse").performClick()
            val read = nextRead(RemSearch.HISTORY)
            assertEquals("old", read.params.getString("root_id"))
            assertFalse(read.params.has("before"))
            val at = now.minusDays(12).toString()
            fun history(earlier: Int, reply: JSONObject) = JSONObject().put("earlier", earlier).put("messages", JSONArray()
                .put(JSONObject().put("id", "old").put("role", "user").put("body", "When is the tour?").put("created_at", at))
                .put(reply.put("role", "rem").put("rem_id", "astra").put("reply_root", "old").put("created_at", at)))
            val latest = history(1, JSONObject().put("id", "answer").put("body", "On Friday.")
                .put("work", JSONObject().put("task_id", "tour").put("title", "Confirm the tour")))
            read.answer(latest)
            // The client decodes the history page off the UI thread.
            compose.waitUntil(10000) { compose.onAllNodesWithTag("conversationMessage-answer").fetchSemanticsNodes().isNotEmpty() }
            compose.onNodeWithTag("conversationMessage-answer").assertIsDisplayed()
            compose.onNodeWithText("North Lighthouse").assertIsDisplayed()
            assertEquals(9, changes.single().getInt("read_seq"))
            assertEquals("old", changes.single().getString("root_id"))
            compose.onNodeWithText("Show 1 earlier reply").assertIsDisplayed()
            Screenshots.take("conversation-open.png")
            compose.onNodeWithTag("conversationTask-answer").performClick()
            compose.onNodeWithText("Return from task").assertIsDisplayed()
            restoration.emulateSavedInstanceStateRestore()
            compose.onNodeWithText("Return from task").performClick()
            val restored = nextRead(RemSearch.HISTORY)
            assertEquals("old", restored.params.getString("root_id"))
            restored.answer(latest)
            compose.waitUntil(10000) { compose.onAllNodesWithTag("conversationMessage-answer").fetchSemanticsNodes().isNotEmpty() }
            compose.onNodeWithText("North Lighthouse").assertIsDisplayed()
            compose.onNodeWithText("2 replies").assertIsDisplayed()
            compose.onNodeWithText("Show 1 earlier reply").performClick()
            val previousPage = nextRead(RemSearch.HISTORY)
            assertEquals("old", previousPage.params.getString("root_id"))
            assertEquals("answer", previousPage.params.getString("before"))
            previousPage.answer(history(0, JSONObject().put("id", "first").put("body", "I'll check the schedule.")))
            compose.waitUntil(10000) { compose.onAllNodesWithTag("conversationMessage-first").fetchSemanticsNodes().isNotEmpty() }
            compose.onNodeWithText("Show 1 earlier reply").assertDoesNotExist()
            compose.onNodeWithTag("conversationMessage-answer").assertIsDisplayed()
            Screenshots.take("conversation-earlier.png")
            compose.onNodeWithContentDescription("Back to conversations").performClick()
            val again = nextRead(RemSearch.SEARCH)
            assertEquals("lighthouse", again.params.getString("query"))
            assertEquals("astra", again.params.getString("rem_id"))
            assertTrue(again.params.getBoolean("mine"))
            again.answer(page("plan", "Lighthouse restoration plan", 45).put("next", 45))
            val againMore = nextRead(RemSearch.SEARCH)
            assertEquals(45, againMore.params.getInt("before"))
            againMore.answer(page("old", "North Lighthouse", 9))
            compose.onNodeWithText("North Lighthouse").assertIsDisplayed()
            compose.onNodeWithContentDescription("Clear search").performClick()
            compose.onNodeWithText(pin.title).assertIsDisplayed()
            compose.onNodeWithText("North Lighthouse").assertDoesNotExist()
            compose.onNodeWithText("Meeting notes").assertDoesNotExist()
            compose.onNodeWithText("Check the tides").assertDoesNotExist()
            assertEquals(1, changes.size)
            assertTrue(client.remEarlier.isEmpty())
            Screenshots.take("conversation-cleared.png")
        } finally {
            ConversationPrefs.saveMine(app, previous)
        }
    }
}
