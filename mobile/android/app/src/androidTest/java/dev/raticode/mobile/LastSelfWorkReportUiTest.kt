package dev.raticode.mobile

import android.app.Application
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.test.platform.app.InstrumentationRegistry
import dev.raticode.mobile.live.*
import dev.raticode.mobile.ui.LiveNavigation
import dev.raticode.mobile.ui.LiveScreen
import dev.raticode.mobile.ui.RaticodeTheme
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import java.time.OffsetDateTime
import java.util.concurrent.ConcurrentLinkedQueue

class LastSelfWorkReportUiTest {
    @get:Rule val compose = createComposeRule()
    private val id = "original-report"
    private val at = OffsetDateTime.now().minusHours(1)
    private val report = JSONObject("""{"id":"$id","role":"rem","created_at":"$at","body":"Finished 2 tasks.",
        "self_work_report":{"headline":"Self-work report: 1 hour","rows":[
        {"label":"Tasks completed","value":"2"},{"label":"Tickets completed","value":"1"},
        {"label":"Commits landed","value":"3"}]}}""")
    private val recent = RemMessage("recent", "rem", "I updated the project notes.", at.plusMinutes(15).toString(), null, "")
    private data class Read(val op: String, val params: JSONObject, val request: String)
    private val reads = ConcurrentLinkedQueue<Read>()

    private fun settings(quiet: Boolean = false): LiveClient {
        val app = InstrumentationRegistry.getInstrumentation().targetContext.applicationContext as Application
        val client = compose.runOnUiThread { TestClients.make(app) }
        compose.waitUntil(10000) { client.loaded }
        val summary = if (quiet) "No tasks started." else "Started 2 tasks, finished 2."
        val view = DesktopViews.parse(Kanban.SELF_WORK, JSONObject("""{
            "settings":{"enabled":false,"max_threads":2,"idle_minutes":15},
            "limits":{"max_threads_min":1,"max_threads_max":16},
            "state":{"mode":"off","board_enabled":true},
            "schedule":{"last_period":{"id":"period","ended_by":"window","ended_at":"$at",
                "summary":"$summary","message_id":"${if (quiet) "" else id}"}}}"""))
        val home = RemHome("idle", "codex", "", 2, listOf(recent), emptyList(), filesThread = java.util.UUID.randomUUID().toString(), search = true)
        client.readRemPage = { op, params ->
            val request = java.util.UUID.randomUUID().toString()
            reads.add(Read(op, params, request))
            request
        }
        compose.runOnIdle {
            client.publish("paired", true)
            client.publish("connected", true)
            client.publish("desktopControl", true)
            client.publish("kanban", true)
            client.publish("desktopViews", mapOf("rem.home" to home, Kanban.SELF_WORK to view))
        }
        compose.setContent { RaticodeTheme(darkTheme = false) { LiveScreen(liveClient = client, startPage = LiveNavigation.SELF_WORK) } }
        compose.onNodeWithText("Last time").assertIsDisplayed()
        compose.onNodeWithText(summary).assertIsDisplayed()
        return client
    }

    private fun open(client: LiveClient, refreshed: RemHome? = null) {
        compose.onNodeWithText("Open report").performClick()
        compose.onNodeWithText("Opening report…").assertIsDisplayed()
        compose.runOnIdle {
            assertTrue(reads.isEmpty())
            if (refreshed != null) client.publish("desktopViews", client.desktopViews + ("rem.home" to refreshed))
            // The same state as a fresh rem.home answer, including an unchanged answer.
            client.publish("remHomeRefreshing", false)
        }
    }

    private fun history(client: LiveClient, before: String, page: JSONObject?) {
        compose.waitUntil(10000) { reads.isNotEmpty() }
        val read = reads.remove()
        assertEquals(RemSearch.HISTORY, read.op)
        assertEquals(before, read.params.getString("before"))
        assertEquals(id, read.params.getString("through"))
        val active = LiveClient::class.java.getDeclaredField("historyRequest").apply { isAccessible = true }
        compose.waitUntil(5000) { active.get(client) == read.request }
        client.receiveRemSearch(read.op, read.request, page, if (page == null) "not_found" else "", "")
    }

    private fun assertOpened(client: LiveClient) {
        val marked = hasTestTag("remSelfWorkStats") and hasAnyAncestor(hasTestTag("remFound"))
        compose.waitUntil(5000) { compose.onAllNodes(marked).fetchSemanticsNodes().isNotEmpty() }
        compose.onNode(marked).assertIsDisplayed()
        assertTrue(reads.isEmpty())
        assertTrue(client.remQueued.isEmpty())
        assertTrue(client.desktopBusy.isEmpty())
    }

    @Test fun opensTheOriginalReportBeyondTheFirstHistoryPage() {
        val client = settings()
        Screenshots.take("last-period-settings.png")
        open(client)
        history(client, recent.id, JSONObject("""{"messages":[{"id":"middle","role":"user","body":"Update the project notes.",
            "created_at":"${at.plusMinutes(10)}"}],"earlier":1}"""))
        history(client, "middle", JSONObject().put("messages", JSONArray().put(report)).put("earlier", 0))
        assertOpened(client)
        assertEquals(id, client.remJump?.first)
        Screenshots.take("last-period-report.png")
    }

    @Test fun reportInRefreshedChatNeedsNoHistoryRead() {
        val client = settings()
        val home = DesktopViews.parse("rem.home", JSONObject().put("messages", JSONArray().put(report))) as RemHome
        open(client, home)
        assertOpened(client)
    }

    @Test fun missingReportExplainsWhyItDidNotOpen() {
        val client = settings()
        open(client)
        history(client, recent.id, null)
        compose.waitUntil(5000) { !client.remHistoryBusy }
        compose.onNodeWithText("This report is unavailable in Rem’s chat.").assertIsDisplayed()
        compose.onNodeWithTag("remFound").assertDoesNotExist()
        assertEquals("", client.remHistoryError)
        Screenshots.take("last-period-unavailable.png")
    }

    @Test fun quietPeriodShowsOnlyTheSummary() {
        settings(quiet = true)
        compose.onNodeWithText("Open report").assertDoesNotExist()
        Screenshots.take("last-period-quiet.png")
    }
}
