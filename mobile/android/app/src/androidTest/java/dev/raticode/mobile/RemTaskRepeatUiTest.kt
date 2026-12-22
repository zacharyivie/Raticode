package dev.raticode.mobile

import android.view.inputmethod.InputMethodManager
import androidx.compose.ui.platform.ViewRootForTest
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createComposeRule
import dev.raticode.mobile.live.RemSchedule
import dev.raticode.mobile.live.RemTask
import dev.raticode.mobile.live.RemTaskForm
import dev.raticode.mobile.ui.RaticodeTheme
import dev.raticode.mobile.ui.RemTaskDialog
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test

class RemTaskRepeatUiTest {
    @get:Rule val compose = createComposeRule()
    private val sent = mutableListOf<Pair<String, JSONObject>>()
    private val every get() = compose.onNodeWithTag("remTaskRepeat")
    private val save get() = compose.onNodeWithTag("remTaskSave")

    private fun show(task: RemTask? = null) {
        compose.setContent {
            RaticodeTheme(darkTheme = true) {
                RemTaskDialog(task, emptyMap(), emptyList(), doneWhen = true, connected = true,
                    send = { op, params -> sent += op to params }) {}
            }
        }
    }

    private fun capture(file: String) {
        val view = (compose.onNodeWithTag("remTaskForm").fetchSemanticsNode().root as ViewRootForTest).view
        compose.runOnUiThread { view.context.getSystemService(InputMethodManager::class.java).hideSoftInputFromWindow(view.windowToken, 0) }
        compose.waitForIdle()
        compose.onNodeWithTag("remTaskAddCriterion").performScrollTo()
        every.performScrollTo().assertIsDisplayed()
        Screenshots.take(file)
    }

    private fun saveRepeat(action: String, minutes: Int) {
        save.assertIsEnabled().performClick()
        compose.waitForIdle()
        val (op, params) = sent.single()
        assertEquals(action, op)
        val schedule = params.getJSONObject("schedule")
        assertEquals("interval", schedule.getString("kind"))
        assertEquals(minutes, schedule.getInt("every_minutes"))
    }

    @Test fun createNinetyMinuteRepeatAfterClearingTheField() {
        show()
        compose.onNodeWithTag("remTaskTitle").performTextReplacement("Build report")
        compose.onNodeWithTag("remTaskPromptField").performTextReplacement("List failed builds")
        compose.onNodeWithText("Repeat").performScrollTo().performClick()
        compose.onNodeWithText("Minutes").performScrollTo().performClick()
        every.performScrollTo().performClick().performTextClearance()
        save.assertIsNotEnabled()
        for (text in listOf("0", "1.5", "525601")) {
            every.performTextReplacement(text)
            every.assertTextContains(text)
            save.assertIsNotEnabled()
        }
        every.performTextClearance()
        every.performTextInput("90")
        every.assertTextContains("90")
        capture("rem-task-new-minutes.png")
        saveRepeat(RemTaskForm.CREATE, 90)
    }

    @Test fun editNinetyMinutesToTwoHours() {
        val schedule = RemSchedule("interval", "", "", emptyList(), 90)
        show(RemTask("t1", "Build report", "research", "enabled", 3, schedule, "", "", null, null,
            prompt = "List failed builds"))
        every.performScrollTo().assertTextContains("90")
        compose.onNodeWithText("Minutes").assertIsSelected()
        save.assertIsNotEnabled()
        compose.onNodeWithText("Hours").performScrollTo().performClick()
        every.performClick().performTextClearance()
        save.assertIsNotEnabled()
        every.performTextInput("2")
        capture("rem-task-edit-hours.png")
        saveRepeat(RemTaskForm.EDIT, 120)
    }
}
