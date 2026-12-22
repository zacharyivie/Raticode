package dev.raticode.mobile

import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.systemBarsPadding
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.ui.Modifier
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createComposeRule
import dev.raticode.mobile.live.DesktopViews
import dev.raticode.mobile.live.Kanban
import dev.raticode.mobile.live.SelfWorkView
import dev.raticode.mobile.ui.RaticodeTheme
import dev.raticode.mobile.ui.SelfWorkBody
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Rule
import org.junit.Test

/**
 * Self-work settings on the phone: End now on the window running now and Cancel on one coming up send `selfwork.window`,
 * and the Limits group's − and + send `selfwork.settings`, from a desktop answer shaped as the desktop sends it.
 */
class SelfWorkWindowsUiTest {
    @get:Rule val compose = createComposeRule()

    private fun answer(cancellable: Boolean = true) = JSONObject("""{
        "settings":{"enabled":true,"saved_enabled":false,"max_threads":2,"auto_pull_backlog":false,"idle_minutes":15,"revision":4,
          "session_token_limit":0,"daily_token_limit":2000000,"rate_limit_percent":80},
        "limits":{"max_threads_min":1,"max_threads_max":16,"token_limit_max":1000000000000,"rate_limit_percent_max":100},
        "state":{"mode":"working","active_threads":1,"thread_limit":2,"board_enabled":true,"detail":""},
        "schedule":{"timezone":"America/New_York",
          "active":{"id":"w-now","start_at":"2026-12-10T21:00:00+00:00","end_at":"2026-12-11T00:00:00+00:00","until":"","timezone":"America/New_York",
            "after_end":"restore","wait_for_idle":false,"label":"Until 7 PM","end_label":"7 PM","after_label":"then back to off"},
          "upcoming":[{"id":"w-next","start_at":"2026-12-11T14:00:00+00:00","end_at":"2026-12-11T17:00:00+00:00","until":"","timezone":"America/New_York",
            "after_end":"restore","wait_for_idle":true,"label":"From tomorrow 9 AM until tomorrow 12 PM","end_label":"tomorrow 12 PM","after_label":"then back to off"}],
          "last_period":null,"cancellable":$cancellable}}""")

    private fun show(json: JSONObject, windows: MutableList<JSONObject>, settings: MutableList<JSONObject>) {
        val view = DesktopViews.parse(Kanban.SELF_WORK, json) as SelfWorkView
        compose.setContent {
            RaticodeTheme(darkTheme = true) {
                Surface(color = MaterialTheme.colorScheme.background) {
                    Box(Modifier.systemBarsPadding()) {
                        SelfWorkBody(view, null, busy = false, connected = true, error = null, showSettings = true, onSettings = {},
                            projectsEnabled = true, onProjects = {}, onTicket = {}, onWindow = { windows += it }, onSeen = {}) { settings += it }
                    }
                }
            }
        }
    }

    @Test fun endNowAndCancelSendTheirWindowAndLimitsStep() {
        val windows = mutableListOf<JSONObject>()
        val settings = mutableListOf<JSONObject>()
        show(answer(), windows, settings)
        compose.onNodeWithTag("selfWork").performScrollToNode(hasTestTag("selfWorkActiveWindow"))
        compose.onNodeWithTag("selfWorkActiveWindowCancel").assertTextEquals("End now").assertIsEnabled()
        compose.onNodeWithTag("selfWorkUpcomingWindowCancel").assertTextEquals("Cancel").assertIsEnabled()
        Screenshots.take("self-work-windows.png")

        // End now cancels the window running now; Cancel drops the one coming up.
        compose.onNodeWithTag("selfWorkActiveWindowCancel").performClick()
        compose.onNodeWithTag("selfWorkUpcomingWindowCancel").performClick()
        compose.waitForIdle()
        assertEquals(2, windows.size)
        assertEquals("cancel", windows[0].getString("action"))
        assertEquals("w-now", windows[0].getString("window_id"))
        assertEquals("w-next", windows[1].getString("window_id"))
        assertFalse(windows[0].has("rem_id"))

        // Limits: each row shows the saved value, with the desktop's hint under its title.
        compose.onNodeWithTag("selfWork").performScrollToNode(hasTestTag("selfWorkRateLimit"))
        compose.onNodeWithText("Tokens per session").assertIsDisplayed()
        compose.onNodeWithText("From when self-work starts until you’re back. 0 means no limit.").assertIsDisplayed()
        compose.onNodeWithTag("selfWorkSessionTokensValue").assertTextEquals("0")
        compose.onNodeWithTag("selfWorkSessionTokensLess").assertIsNotEnabled()
        compose.onNodeWithTag("selfWorkDailyTokensValue").assertTextEquals("2M")
        compose.onNodeWithTag("selfWorkRateLimitValue").assertTextEquals("80%")
        Screenshots.take("self-work-limits.png")

        // Two quick taps on + become one change, sent with the revision the page showed.
        compose.onNodeWithTag("selfWorkSessionTokensMore").performClick()
        compose.onNodeWithTag("selfWorkSessionTokensMore").performClick()
        compose.onNodeWithTag("selfWorkSessionTokensValue").assertTextEquals("250k")
        compose.mainClock.advanceTimeBy(1000)
        compose.waitForIdle()
        assertEquals(1, settings.size)
        assertEquals(250_000L, settings[0].getLong("session_token_limit"))
        assertEquals(4L, settings[0].getLong("expected_revision"))
        compose.onNodeWithTag("selfWorkRateLimitMore").performClick()
        compose.mainClock.advanceTimeBy(1000)
        compose.waitForIdle()
        assertEquals(85, settings.last().getInt("rate_limit_percent"))
    }

    @Test fun anOlderDesktopShowsItsWindowsWithoutButtonsAndNoLimits() {
        val json = answer(cancellable = false)
        listOf("session_token_limit", "daily_token_limit").forEach { json.getJSONObject("settings").remove(it) }
        show(json, mutableListOf(), mutableListOf())
        compose.onNodeWithTag("selfWork").performScrollToNode(hasTestTag("selfWorkActiveWindow"))
        compose.onNodeWithText("Until 7 PM").assertIsDisplayed()
        compose.onAllNodesWithText("End now").assertCountEquals(0)
        compose.onAllNodesWithText("Cancel").assertCountEquals(0)
        compose.onAllNodesWithText("Tokens per session").assertCountEquals(0)
    }
}
