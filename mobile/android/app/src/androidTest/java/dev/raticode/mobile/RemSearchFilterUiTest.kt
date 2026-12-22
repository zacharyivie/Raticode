package dev.raticode.mobile

import android.app.Application
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.material3.Surface
import androidx.compose.runtime.MutableState
import androidx.compose.ui.Modifier
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.test.platform.app.InstrumentationRegistry
import dev.raticode.mobile.live.*
import dev.raticode.mobile.ui.RaticodeTheme
import dev.raticode.mobile.ui.RemPage
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import java.time.OffsetDateTime
import java.util.concurrent.ConcurrentLinkedQueue

class RemSearchFilterUiTest {
    @get:Rule val compose = createComposeRule()

    // Supply the state LiveClient posts when the desktop answers, without pairing with a computer.
    @Suppress("UNCHECKED_CAST")
    private fun LiveClient.publish(field: String, value: Any) {
        val state = LiveClient::class.java.getDeclaredField("${field}\$delegate").apply { isAccessible = true }
        (state.get(this) as MutableState<Any>).value = value
    }

    private data class Read(val op: String, val params: JSONObject, val id: String)

    @Test fun hiddenOlderMatchShowsEveryoneAndBackRestoresAstraWhileVisibleMatchesKeepAstra() =
        checkSearch(overlap = false)

    @Test fun aResultOnThePageAlreadyLoadingNeedsNoSecondRead() =
        checkSearch(overlap = true)

    @Test fun aResultBeforeThePageAlreadyLoadingRequestsTheRemainingHistory() =
        checkSearch(overlap = true, needsMore = true)

    private fun checkSearch(overlap: Boolean, needsMore: Boolean = false) {
        val app = InstrumentationRegistry.getInstrumentation().targetContext.applicationContext as Application
        val client = compose.runOnUiThread { TestClients.make(app) }
        compose.waitUntil(10000) { client.loaded }
        // Replace only the desktop connection. LiveClient builds every request, matches
        // each response by ID, merges history and tells the chat when it can jump.
        val reads = ConcurrentLinkedQueue<Read>()
        client.readRemPage = { op, params ->
            val id = java.util.UUID.randomUUID().toString()
            reads.add(Read(op, params, id))
            id
        }
        fun nextRead(op: String): Read {
            compose.waitUntil(10000) { reads.isNotEmpty() }
            return reads.remove().also { assertEquals(op, it.op) }
        }
        fun history(before: String, through: String? = null): Read = nextRead(RemSearch.HISTORY).also {
            assertEquals(before, it.params.getString("before"))
            assertEquals(through, it.params.opt("through"))
        }
        fun Read.answer(body: JSONObject) {
            // The sync thread records the ID after readRemPage returns.
            val field = if (op == RemSearch.SEARCH) "searchRequest" else "historyRequest"
            val active = LiveClient::class.java.getDeclaredField(field).apply { isAccessible = true }
            compose.waitUntil(10000) { active.get(client) == id }
            client.receiveRemSearch(op, id, body, "", "")
        }
        fun Read.page(message: RemMessage, earlier: Int) {
            val row = JSONObject().put("id", message.id).put("role", message.role).put("body", message.body).put("created_at", message.createdAt)
            answer(JSONObject().put("messages", JSONArray().put(row)).put("earlier", earlier))
        }
        val at = OffsetDateTime.now().minusMinutes(20)
        val older = RemMessage("old", "rem", "The orchid budget was approved on Friday.", at.toString(), null, "")
        val middle = RemMessage("middle", "rem", "I sent the plan.", at.plusMinutes(2).toString(), null, "")
        val ask = RemMessage("ask", "user", "Check the launch notes.", at.plusMinutes(5).toString(), null, "", routedTo = listOf("astra"))
        val reply = RemMessage("reply", "rem", "I found the schedule.", at.plusMinutes(6).toString(), null, "", replyRoot = ask.id)
        val recent = RemMessage("recent", "rem", "The notes are ready.", at.plusMinutes(8).toString(), null, "", remId = "astra")
        val home = RemHome("idle", "codex", "", if (needsMore) 2 else 1, listOf(ask, reply, recent), emptyList(), search = true, replyGroups = true,
            rems = listOf(Rems.DEFAULT, RemPerson("astra", "Astra", "teal")))
        compose.runOnIdle {
            client.publish("connected", true)
            client.publish("desktopControl", true)
            client.publish("desktopViews", mapOf("rem.home" to home))
        }
        compose.setContent {
            RaticodeTheme(darkTheme = false) { Surface(Modifier.safeDrawingPadding()) { RemPage(client) } }
        }
        val draft = "Can we move the meeting?"
        val astra = compose.onNodeWithTag("remStrip-astra")
        val composer = compose.onNodeWithTag("remComposer")
        astra.performClick()
        composer.performTextInput(draft)
        fun search(word: String, message: RemMessage) {
            val savedQuery = client.remSearch.query
            compose.onNodeWithTag("remMenu").performClick()
            compose.onNodeWithTag("remSearch").performClick()
            // Exercise a slow edit on reopening. The saved query can be sent before
            // the new words are entered, but only the new request gets this response.
            if (savedQuery.isNotBlank()) {
                compose.mainClock.advanceTimeByFrame()
                compose.mainClock.advanceTimeBy(RemSearch.DELAY_MS)
            }
            compose.onNodeWithTag("remSearchField").performTextReplacement(word)
            var read = nextRead(RemSearch.SEARCH)
            while (read.params.getString("query") != word) {
                assertEquals(savedQuery, read.params.getString("query"))
                read = nextRead(RemSearch.SEARCH)
            }
            val snippet = JSONObject().put("text", word).put("match", true)
            val result = JSONObject().put("id", message.id).put("role", message.role).put("where", "message").put("snippet", JSONArray().put(snippet))
            read.answer(JSONObject().put("query", word).put("total", 1).put("results", JSONArray().put(result)))
            compose.waitUntil(5000) { client.remSearch.page?.query == word }
            compose.onNodeWithTag("remSearchResult").performClick()
        }
        fun marked(message: RemMessage) {
            compose.onNodeWithTag("remFound").assertIsDisplayed()
            compose.onNodeWithText(message.body).assertIsDisplayed().assert(hasAnyAncestor(hasTestTag("remFound")))
            composer.assertTextContains(draft)
        }
        if (!overlap) {
            // A different Rem's reply can be reached under a request routed to Astra.
            for ((word, message) in listOf("ready" to recent, "schedule" to reply)) {
                search(word, message)
                marked(message)
                astra.assertIsSelected()
            }
            Screenshots.take("raticode-rem-search-visible.png")
        }
        val pending = if (overlap) {
            compose.onNodeWithTag("remEarlier").performClick()
            history(ask.id)
        } else null
        search("orchid", older)
        compose.onNode(hasText("Loading earlier messages…") and hasAnyAncestor(hasTestTag("remSearchResults"))).assertIsDisplayed()
        if (pending != null) {
            assertTrue("Wait for the existing page", reads.isEmpty())
            if (needsMore) pending.page(middle, 1) else pending.page(older, 0)
        }
        if (pending == null || needsMore) {
            history(if (needsMore) middle.id else ask.id, through = older.id).page(older, 0)
        }
        compose.waitUntil(5000) {
            compose.onAllNodes(hasText(older.body) and hasAnyAncestor(hasTestTag("remFound"))).fetchSemanticsNodes().isNotEmpty()
        }
        marked(older)
        astra.assertIsNotSelected()
        assertTrue("No redundant history reads", reads.isEmpty())
        if (needsMore) Screenshots.take("raticode-rem-search-revealed.png")
        compose.onNodeWithText("Back to Astra").performClick()
        astra.assertIsSelected()
        compose.onNodeWithText(older.body).assertDoesNotExist()
        composer.assertTextContains(draft)
        if (needsMore) Screenshots.take("raticode-rem-search-restored.png")
    }
}
