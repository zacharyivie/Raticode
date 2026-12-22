package dev.raticode.mobile

import android.app.Application
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.material3.Surface
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.test.platform.app.InstrumentationRegistry
import dev.raticode.mobile.live.DesktopViews
import dev.raticode.mobile.live.RemHome
import dev.raticode.mobile.ui.RaticodeTheme
import dev.raticode.mobile.ui.RemConversation
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import java.time.OffsetDateTime

class SelfWorkReportTasksUiTest {
    @get:Rule val compose = createComposeRule()

    @Test fun eachRemShowsItsOwnFirstReviewRow() {
        val app = InstrumentationRegistry.getInstrumentation().targetContext.applicationContext as Application
        val client = compose.runOnUiThread { TestClients.make(app) }
        fun message(owner: String, value: String): JSONObject {
            val report = JSONObject().put("period_id", "period-$owner")
                .put("headline", "Self-work report: 9:00 AM to 1:00 PM")
                .put("rows", JSONArray("""[{"label":"Ran for","value":"4 hours"},{"label":"Tasks completed","value":"1"},
                    {"key":"verified","label":"Passed review first time","value":"$value","card":true}]"""))
            return JSONObject().put("id", "report-$owner").put("role", "rem").put("rem_id", owner)
                .put("created_at", OffsetDateTime.now().toString()).put("kind", "self_work_report")
                .put("body", "Self-work report").put("self_work_report", report)
        }
        val messages = JSONArray().put(message("rem", "1 of 1 ticket (100%)")).put(message("astra", "0 of 1 ticket (0%)"))
        val home = DesktopViews.parse("rem.home", JSONObject().put("messages", messages)
            .put("rems", JSONArray("""[{"id":"astra","name":"Astra","picture":"teal"}]"""))) as RemHome
        compose.setContent {
            RaticodeTheme(darkTheme = false) {
                Surface(Modifier.safeDrawingPadding()) {
                    RemConversation(client, home, onTask = {}, onThread = {}, onSuggest = {})
                }
            }
        }
        compose.onAllNodesWithText("Passed review first time").assertCountEquals(2)
        compose.onNodeWithText("1 of 1 ticket (100%)").assertIsDisplayed()
        compose.onNodeWithText("0 of 1 ticket (0%)").assertIsDisplayed()
        // The Compose tree can be ready before the emulator displays the activity.
        compose.waitForIdle()
        InstrumentationRegistry.getInstrumentation().uiAutomation.waitForIdle(2000, 15000)
        Screenshots.take("self-work-review-by-rem.png")
    }

    private fun report(overflow: Boolean): RemHome {
        val total = if (overflow) 33 else 31
        val titles = listOf("Fix the CSV export", "Update the help page", "Check saved filters", "Restore pinned threads",
            "Test offline search", "Refresh the project list", "Save draft replies", "Review keyboard shortcuts")
        val items = JSONArray()
        repeat(30) { i ->
            val outcome = if (i == 0) "failed" else if (overflow) "blocked" else "finished"
            items.put(JSONObject().put("title", titles.getOrElse(i) { "Task ${i + 1}" }).put("outcome", outcome)
                .put("task_id", if (i == 1) "" else "task-$i").put("thread_id", "thread-$i"))
        }
        val report = JSONObject().put("period_id", "period-$total").put("items", items)
            .put("headline", "Self-work report: 9:00 AM to 1:00 PM")
            .put("counts", JSONObject().put("tasks_total", total).put("attention_omitted", if (overflow) 3 else 0))
            .put("rows", JSONArray("""[{"label":"Ran for","value":"4 hours"},{"label":"Tasks started","value":"$total"},
                {"label":"Tasks completed","value":"${if (overflow) 0 else 30}"},{"label":"Tasks failed","value":"1"},
                {"label":"Tasks blocked","value":"${if (overflow) 32 else 0}"}]"""))
        val message = JSONObject().put("id", "report-$total").put("role", "rem").put("kind", "self_work_report")
            .put("created_at", OffsetDateTime.now().toString()).put("body", "Report").put("self_work_report", report)
        return DesktopViews.parse("rem.home", JSONObject().put("messages", JSONArray().put(message))) as RemHome
    }

    @Test fun longReportsShowTheLimitAndOpenTasksAndSurvivingThreads() {
        val app = InstrumentationRegistry.getInstrumentation().targetContext.applicationContext as Application
        val client = compose.runOnUiThread { TestClients.make(app) }
        var home by mutableStateOf(report(false))
        var task = ""
        var thread = ""
        compose.setContent {
            RaticodeTheme(darkTheme = false) {
                Surface(Modifier.safeDrawingPadding()) {
                    RemConversation(client, home, onTask = { task = it }, onThread = { thread = it }, onSuggest = {})
                }
            }
        }
        compose.onNodeWithText("Tasks (30 of 31 listed)").assertIsDisplayed().performClick()
        compose.onNodeWithText("omitted", substring = true).assertDoesNotExist()
        compose.onNodeWithText("Fix the CSV export").assertIsDisplayed().performClick()
        compose.onNodeWithText("Update the help page").performClick()
        compose.runOnIdle {
            assertEquals("task-0", task)
            assertEquals("thread-1", thread)
        }
        InstrumentationRegistry.getInstrumentation().uiAutomation.waitForIdle(1000, 10000)
        Screenshots.take("self-work-tasks.png")
        compose.onNodeWithText("Show 22 more").performScrollTo().performClick()
        compose.onAllNodesWithTag("remSelfWorkReportItem").assertCountEquals(30)
        compose.runOnIdle { home = report(true) }
        compose.onNodeWithText("3 failed or blocked tasks omitted").assertIsDisplayed()
        compose.onNodeWithText("Tasks (30 of 33 listed)").performClick()
        compose.onNodeWithText("3 failed or blocked tasks omitted").performScrollTo().assertIsDisplayed()
        compose.waitForIdle()
        Screenshots.take("self-work-omitted.png")
    }
}
