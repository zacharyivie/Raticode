package dev.raticode.mobile

import android.app.Application
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.material3.Surface
import androidx.compose.ui.Modifier
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.test.platform.app.InstrumentationRegistry
import dev.raticode.mobile.live.Rems
import dev.raticode.mobile.ui.RaticodeTheme
import dev.raticode.mobile.ui.RemsSettingsPage
import org.json.JSONObject
import org.junit.Rule
import org.junit.Test

/** An added Rem's "Retry blocked tasks" switch on the phone's Rems page, as each Rem's settings pane has it on the desktop. */
class RemsRetryBlockedUiTest {
    @get:Rule val compose = createComposeRule()

    @Test fun eachAddedRemShowsItsOwnRetryBlockedTasksSwitch() {
        val app = InstrumentationRegistry.getInstrumentation().targetContext.applicationContext as Application
        val client = compose.runOnUiThread { TestClients.make(app) }
        compose.waitUntil(10000) { client.loaded }
        val listing = Rems.parseSettings(JSONObject("""
            {"rems":[
              {"id":"rem","name":"Rem","picture":"rem","self_work":{"enabled":true,"retry_blocked":true}},
              {"id":"pax","name":"Pax","picture":"amber","instructions":"Review changes to the phone app.",
               "self_work":{"enabled":true,"auto_pull_backlog":true,"auto_approve_proposals":false,"retry_blocked":true}},
              {"id":"kit","name":"Kit","picture":"teal","instructions":"Keep the website up to date.",
               "self_work":{"enabled":false,"retry_blocked":false}},
              {"id":"juno","name":"Juno","picture":"rose","instructions":"An older computer's Rem.","self_work":{"enabled":false}}
            ]}
        """))
        compose.runOnIdle {
            client.publish("connected", true)
            client.publish("desktopControl", true)
            client.publish("desktopViews", mapOf(Rems.READ to listing))
        }
        compose.setContent {
            RaticodeTheme(darkTheme = false) {
                Surface(Modifier.safeDrawingPadding()) { RemsSettingsPage(client) {} }
            }
        }
        for ((id, on) in listOf("pax" to true, "kit" to false)) {
            compose.onNodeWithTag("remsTab-$id").performClick()
            compose.onNodeWithTag("remsForm-$id").assertIsDisplayed()
            compose.onNodeWithTag("remsRetryBlocked").performScrollTo()
            compose.onNodeWithTag("remsRetryBlocked").assertIsDisplayed().apply { if (on) assertIsOn() else assertIsOff() }
            compose.onNodeWithContentDescription("Retry blocked tasks").assertExists()
            compose.waitForIdle()
            Screenshots.take("raticode-rems-retry-blocked-$id.png")
        }
        // A computer without the setting sends none, and the phone shows no switch for it.
        compose.onNodeWithTag("remsTab-juno").performClick()
        compose.onNodeWithTag("remsForm-juno").assertIsDisplayed()
        compose.onAllNodesWithTag("remsRetryBlocked").assertCountEquals(0)
    }
}
