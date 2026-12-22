package dev.raticode.mobile

import android.view.inputmethod.InputMethodManager
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.material3.Surface
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.ViewRootForTest
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createComposeRule
import dev.raticode.mobile.live.RemSchedule
import dev.raticode.mobile.live.RemTask
import dev.raticode.mobile.live.RemTaskForm
import dev.raticode.mobile.ui.RaticodeTheme
import dev.raticode.mobile.ui.RemTaskDialog
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import java.util.TimeZone

class RemTaskTimeZoneUiTest {
    @get:Rule val compose = createComposeRule()

    private val originalZone = TimeZone.getDefault()
    private val phoneZone = "America/Denver"
    private val sent = mutableListOf<Pair<String, JSONObject>>()

    @Before fun useDenver() = TimeZone.setDefault(TimeZone.getTimeZone(phoneZone))
    @After fun restoreZone() = TimeZone.setDefault(originalZone)

    private fun show(task: RemTask? = null) {
        compose.setContent {
            RaticodeTheme(darkTheme = true) {
                Surface(Modifier.fillMaxSize()) {
                    RemTaskDialog(task, emptyMap(), emptyList(), doneWhen = true, connected = true,
                        send = { op, params -> sent += op to params }) {}
                }
            }
        }
    }

    private fun checkSchedule(op: String, kind: String, time: String, zone: String, screenshot: String) {
        compose.onNodeWithTag("remTaskAddCriterion").performScrollTo()
        // The keyboard can cover the schedule even when Compose has scrolled it into view.
        val view = (compose.onNodeWithTag("remTaskForm").fetchSemanticsNode().root as ViewRootForTest).view
        compose.runOnUiThread { view.context.getSystemService(InputMethodManager::class.java).hideSoftInputFromWindow(view.windowToken, 0) }
        compose.waitForIdle()
        compose.onNodeWithTag("remTaskTime").performScrollTo().assertIsDisplayed().assertTextContains(time)
        compose.onNodeWithText(zone, useUnmergedTree = true).assertIsDisplayed()
        Screenshots.take(screenshot)
        compose.onNodeWithTag("remTaskSave").assertIsEnabled().performClick()
        compose.waitForIdle()
        val (action, params) = sent.single()
        assertEquals(op, action)
        val schedule = params.getJSONObject("schedule")
        assertEquals(kind, schedule.getString("kind"))
        assertEquals(time, schedule.getString("local_time"))
        assertEquals(zone, schedule.getString("timezone"))
    }

    private fun newTask(kind: String) {
        show()
        compose.onNodeWithTag("remTaskTitle").performTextReplacement("Build report")
        compose.onNodeWithTag("remTaskPromptField").performTextReplacement("List failed builds")
        compose.onNodeWithText(kind).performScrollTo().performClick()
        checkSchedule(RemTaskForm.CREATE, kind.lowercase(), "09:00", phoneZone, "rem-task-new-${kind.lowercase()}.png")
    }

    @Test fun newDailyTaskShowsAndSendsThePhoneZone() = newTask("Daily")

    @Test fun newWeeklyTaskShowsAndSendsThePhoneZone() = newTask("Weekly")

    @Test fun changingTheTimeInDenverShowsAndKeepsLisbon() {
        val schedule = RemSchedule("weekly", "", "09:00", listOf("monday"), 0, timezone = "Europe/Lisbon")
        show(RemTask("t1", "Weekly check", "research", "enabled", 3, schedule, "", "", null, null,
            prompt = "List failed builds"))
        compose.onNodeWithTag("remTaskTime").performScrollTo().assertTextContains("09:00")
        compose.onNodeWithText("Europe/Lisbon", useUnmergedTree = true).assertIsDisplayed()
        compose.onNodeWithTag("remTaskTime").performTextReplacement("10:30")
        checkSchedule(RemTaskForm.EDIT, "weekly", "10:30", "Europe/Lisbon", "rem-task-edit-lisbon.png")
    }
}
