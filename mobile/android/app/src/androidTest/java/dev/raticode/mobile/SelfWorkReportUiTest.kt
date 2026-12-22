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
import dev.raticode.mobile.live.*
import dev.raticode.mobile.ui.RaticodeTheme
import dev.raticode.mobile.ui.RemPage
import dev.raticode.mobile.ui.SelfWorkPage
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import java.time.OffsetDateTime

class SelfWorkReportUiTest {
    @get:Rule val compose = createComposeRule()

    @Test fun headlineCountsCurrentBlocksAndOpensTheFullHistory() {
        val app = InstrumentationRegistry.getInstrumentation().targetContext.applicationContext as Application
        val client = compose.runOnUiThread { TestClients.make(app) }
        compose.waitUntil(10000) { client.loaded }
        val view = DesktopViews.parse(Kanban.SELF_WORK, JSONObject("""{
            "settings":{"enabled":true,"idle_minutes":15},"state":{"mode":"waiting"},
            "report":{"unseen":true,"summary":"Finished 1 ticket, 2 need you.","work_done":[
              {"ticket_id":"a","thread_id":"first","title":"Connect the store","state":"blocked"},
              {"ticket_id":"a","thread_id":"retry","title":"Connect the store","state":"still_blocked"},
              {"ticket_id":"b","thread_id":"second","title":"Update the help page","state":"blocked"},
              {"ticket_id":"b","thread_id":"second","title":"Update the help page","state":"done"},
              {"thread_id":"a","title":"Read customer feedback","state":"blocked","at":"2026-12-10T10:00:00Z"},
              {"thread_id":"a","title":"Read customer feedback","state":"blocked","at":"2026-12-10T10:30:00Z"}
            ]}}""")) as SelfWorkView
        val board = Kanban.parseBoard(JSONObject("""{"tickets":[{"ticket_id":"a","title":"Connect the store","status":"blocked"}]}"""))
        val home = RemHome("idle", "codex", "", 0, listOf(
            RemMessage("ask", "user", "Check the store and update the help page.", OffsetDateTime.now().minusHours(1).toString(), null, ""),
            RemMessage("reply", "rem", "I updated the help page. I still need access to the store and customer feedback.",
                OffsetDateTime.now().minusMinutes(5).toString(), null, "")
        ), emptyList())
        compose.runOnIdle {
            client.publish("connected", true)
            client.publish("desktopControl", true)
            client.publish("kanban", true)
            client.publish("desktopViews", mapOf("rem.home" to home, Kanban.SELF_WORK to view, Kanban.BOARD to board))
        }
        var opened by mutableStateOf(false)
        var ticket = ""
        compose.setContent {
            RaticodeTheme(darkTheme = false) {
                Surface(Modifier.safeDrawingPadding()) {
                    if (opened) SelfWorkPage(client, onBack = { opened = false }, onProjects = {}, onTicket = { ticket = it })
                    else RemPage(client, onSelfWork = { opened = true })
                }
            }
        }
        compose.onNodeWithText("1 done · 2 need you").assertIsDisplayed()
        // Let the emulator finish bringing the activity onscreen before capturing its first frame.
        compose.onNodeWithTag("remComposer").assertIsDisplayed()
        compose.waitForIdle()
        InstrumentationRegistry.getInstrumentation().uiAutomation.waitForIdle(1000, 10000)
        Screenshots.take("raticode-away-headline.png")
        compose.onNodeWithTag("selfWorkBanner").performClick()
        compose.onNodeWithTag("selfWork").performScrollToNode(hasText("Still needs you"))
        compose.onNodeWithText("Finished 1 ticket, 2 need you.", substring = true).assertIsDisplayed()
        compose.onNodeWithText("WORK DONE · 6").assertIsDisplayed()
        compose.onNodeWithTag("selfWork").performScrollToNode(hasText("Read customer feedback"))
        compose.onNodeWithText("Done").assertIsDisplayed()
        Screenshots.take("raticode-running-report.png")
        compose.onNodeWithTag("selfWork").performScrollToNode(hasText("Still needs you"))
        compose.onNodeWithText("Still needs you").performClick()
        compose.runOnIdle { assertEquals("a", ticket) }
    }
}
