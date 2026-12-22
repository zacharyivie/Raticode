package dev.raticode.mobile

import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.systemBarsPadding
import androidx.compose.material3.Surface
import android.view.inputmethod.InputMethodManager
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.ViewRootForTest
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.unit.dp
import dev.raticode.mobile.live.RemPerson
import dev.raticode.mobile.live.RemRun
import dev.raticode.mobile.live.RemSchedule
import dev.raticode.mobile.live.RemTask
import dev.raticode.mobile.live.RemTaskForm
import dev.raticode.mobile.live.Rems
import dev.raticode.mobile.ui.RaticodeTheme
import dev.raticode.mobile.ui.RemTaskDialog
import dev.raticode.mobile.ui.RemTaskEdit
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test

/**
 * Edit on a Rem task's page: the New task form opens filled in from the task, and Save sends rem.task.edit with only
 * what changed and the revision the page showed. A Custom schedule shows as text, and the Rem menu needs two Rems.
 * The New task form sends its Done when lines as criteria.
 */
class RemTaskEditUiTest {
    @get:Rule val compose = createComposeRule()

    private data class Sent(val op: String, val params: JSONObject)

    private val weekly = RemSchedule("weekly", "", "09:00", listOf("monday"), 0, timezone = "UTC")
    private val task = RemTask("t1", "Weekly check", "research", "enabled", 3, weekly, "", "", null, null,
        prompt = "Look for failed builds", criteria = listOf("Failures listed"))
    private val cody = RemPerson("cody-f70f", "Cody", "brown")

    private fun show(sent: MutableList<Sent>, shown: RemTask = task, rems: List<RemPerson> = emptyList()) = compose.setContent {
        RaticodeTheme(darkTheme = true) {
            Surface(Modifier.fillMaxSize()) { Column(Modifier.systemBarsPadding().padding(16.dp)) { RemTaskEdit(shown, mapOf("p-code" to "Code"), rems, busy = false, connected = true) { op, params -> sent += Sent(op, params) } } }
        }
    }

    private fun scrollTo(tag: String): SemanticsNodeInteraction {
        compose.onNodeWithTag("remTaskForm").performScrollToNode(hasTestTag(tag))
        return compose.onNodeWithTag(tag)
    }

    /** Closes the keyboard over the form, so a screenshot shows the whole dialog with its buttons. */
    private fun shoot(file: String) {
        val view = (compose.onNodeWithTag("remTaskForm").fetchSemanticsNode().root as ViewRootForTest).view
        compose.runOnUiThread { view.context.getSystemService(InputMethodManager::class.java).hideSoftInputFromWindow(view.windowToken, 0) }
        compose.waitForIdle()
        Screenshots.take(file)
    }

    @Test fun newTaskSendsItsDoneWhenLinesAsCriteria() {
        val sent = mutableListOf<Sent>()
        compose.setContent {
            RaticodeTheme(darkTheme = true) {
                RemTaskDialog(null, mapOf("p-code" to "Code"), emptyList(), doneWhen = true, connected = true, send = { op, params -> sent += Sent(op, params) }) {}
            }
        }
        compose.onNodeWithText("New Rem task").assertIsDisplayed()
        compose.onNodeWithTag("remTaskTitle").performTextInput("Release notes")
        compose.onNodeWithTag("remTaskPromptField").performTextInput("Draft the release notes")
        scrollTo("remTaskAddCriterion").performClick()
        compose.onAllNodesWithTag("remTaskCriterion").assertCountEquals(1)[0].performTextInput("Every change listed")
        scrollTo("remTaskAddCriterion").performClick()
        compose.onAllNodesWithTag("remTaskCriterion").assertCountEquals(2)[1].performTextInput("Draft")
        compose.onAllNodesWithTag("remTaskCriterion")[1].performTextReplacement("Links to each ticket")
        compose.waitForIdle()
        shoot("raticode-task-new-done-when.png")
        compose.onNodeWithTag("remTaskSave").assertTextEquals("Add task").performClick()
        compose.waitForIdle()

        val (op, params) = sent.single()
        assertEquals(RemTaskForm.CREATE, op)
        assertEquals("Release notes", params.getString("title"))
        val criteria = params.getJSONArray("criteria")
        assertEquals(listOf("Every change listed", "Links to each ticket"), (0 until criteria.length()).map(criteria::getString))
    }

    @Test fun editChangesThePromptAndAddsADoneWhenLine() {
        val sent = mutableListOf<Sent>()
        show(sent)
        compose.onNodeWithTag("remTaskEdit").assertTextEquals("Edit").performClick()
        compose.onNodeWithText("Edit task").assertIsDisplayed()
        // Filled in from the task.
        compose.onNodeWithTag("remTaskTitle").assertTextContains("Weekly check")
        compose.onNodeWithTag("remTaskPromptField").assertTextContains("Look for failed builds")
        compose.onNodeWithTag("remTaskTime").assertTextContains("09:00")
        compose.onAllNodesWithTag("remTaskCriterion").assertCountEquals(1)[0].assertTextContains("Failures listed")
        // Only one Rem: no Rem menu.
        compose.onAllNodesWithTag("remTaskRem").assertCountEquals(0)
        compose.onNodeWithTag("remTaskSave").assertTextEquals("Save changes").assertIsNotEnabled()
        shoot("raticode-task-edit.png")

        compose.onNodeWithTag("remTaskPromptField").performTextReplacement("Look for failed builds and flaky tests")
        scrollTo("remTaskAddCriterion").performClick()
        compose.onAllNodesWithTag("remTaskCriterion").assertCountEquals(2)[1].performTextInput("Flaky tests named")
        compose.waitForIdle()
        assertTrue(sent.isEmpty())
        shoot("raticode-task-edit-done-when.png")
        compose.onNodeWithTag("remTaskSave").assertIsEnabled().performClick()
        compose.waitForIdle()

        val (op, params) = sent.single()
        assertEquals(RemTaskForm.EDIT, op)
        assertEquals(setOf("task_id", "expected_revision", "prompt", "criteria"), params.keys().asSequence().toSet())
        assertEquals("t1", params.getString("task_id"))
        assertEquals(3L, params.getLong("expected_revision"))
        assertEquals("Look for failed builds and flaky tests", params.getString("prompt"))
        val criteria = params.getJSONArray("criteria")
        assertEquals(listOf("Failures listed", "Flaky tests named"), (0 until criteria.length()).map(criteria::getString))
        // Saving closes the form.
        compose.onAllNodesWithText("Edit task").assertCountEquals(0)
    }

    @Test fun aCheckAtTheDisplayLimitMakesDoneWhenReadOnlyButTheTitleStillSaves() {
        val sent = mutableListOf<Sent>()
        val prefix = "List each failed build with a link to its log, the first failing test and the commit that introduced the failure. ".repeat(6).take(600)
        val short = "Save the report in the project folder with today's date."
        show(sent, task.copy(criteria = listOf(short, prefix, prefix)))
        compose.onNodeWithTag("remTaskEdit").performClick()
        compose.onNodeWithTag("remTaskTitle").performTextReplacement("Daily report")
        val lines = compose.onAllNodesWithTag("remTaskCriterion").assertCountEquals(3)
        lines.assertAll(!hasSetTextAction())
        lines[0].assertTextContains(short)
        lines[1].assertTextContains(prefix)
        lines[2].assertTextContains(prefix).performScrollTo()
        compose.onNodeWithText("A check may be cut short on this phone. Edit these checks on your computer.").assertIsDisplayed()
        compose.onAllNodesWithTag("remTaskRemoveCriterion").assertCountEquals(0)
        compose.onAllNodesWithTag("remTaskAddCriterion").assertCountEquals(0)
        shoot("raticode-task-edit-long-checks.png")
        compose.onNodeWithTag("remTaskSave").assertIsEnabled().performClick()
        compose.waitForIdle()
        val (op, params) = sent.single()
        assertEquals(RemTaskForm.EDIT, op)
        assertEquals(setOf("task_id", "expected_revision", "title"), params.keys().asSequence().toSet())
        assertEquals("Daily report", params.getString("title"))
    }

    @Test fun removingADoneWhenLineSendsTheListWithoutIt() {
        val sent = mutableListOf<Sent>()
        show(sent)
        compose.onNodeWithTag("remTaskEdit").performClick()
        scrollTo("remTaskRemoveCriterion").performClick()
        compose.onAllNodesWithTag("remTaskCriterion").assertCountEquals(0)
        compose.onNodeWithTag("remTaskSave").performClick()
        compose.waitForIdle()
        assertEquals(0, sent.single().params.getJSONArray("criteria").length())
    }

    @Test fun aCustomScheduleShowsAsTextWithNoTimeField() {
        val sent = mutableListOf<Sent>()
        val cron = task.copy(schedule = RemSchedule("cron", "", "", emptyList(), 0, cron = "0 9 * * 1-5", summary = "Weekdays at 9:00", timezone = "UTC"))
        show(sent, cron)
        compose.onNodeWithTag("remTaskEdit").performClick()
        scrollTo("remTaskScheduleText").assertTextContains("Weekdays at 9:00", substring = true)
        compose.onAllNodesWithTag("remTaskTime").assertCountEquals(0)
        compose.onAllNodesWithText("Daily").assertCountEquals(0)
        shoot("raticode-task-edit-custom-schedule.png")
        compose.onNodeWithTag("remTaskTitle").performTextReplacement("Weekday check")
        compose.onNodeWithTag("remTaskSave").performClick()
        compose.waitForIdle()
        val params = sent.single().params
        assertEquals("Weekday check", params.getString("title"))
        assertFalse(params.has("schedule"))
    }

    @Test fun aRunningTasksSaveUpdatesItAndTheRemMenuNeedsTwoRems() {
        val sent = mutableListOf<Sent>()
        val running = task.copy(activeRun = RemRun("r", "executing", "", "", "", false, false, "thread", ""))
        show(sent, running, Rems.choices(listOf(Rems.DEFAULT, cody), desktopRems = true))
        compose.onNodeWithTag("remTaskEdit").performClick()
        scrollTo("remTaskRem")
        compose.onNodeWithText("Cody").performClick()
        // A new owner doesn't change the work under way.
        compose.onNodeWithTag("remTaskSave").assertTextEquals("Save changes")
        // A new project changes the work. A chip, unlike a text field, leaves the keyboard down for the screenshot.
        compose.onNodeWithText("Code").performClick()
        compose.onNodeWithTag("remTaskSave").assertTextEquals("Save and update")
        compose.onNodeWithText("Rem will update the running thread with these changes.").assertExists()
        shoot("raticode-task-edit-running.png")
        compose.onNodeWithTag("remTaskPromptField").performTextReplacement("Look for failed builds today")
        compose.onNodeWithTag("remTaskSave").assertTextEquals("Save and update").performClick()
        compose.waitForIdle()
        val params = sent.single().params
        assertEquals("cody-f70f", params.getString("rem_id"))
        assertEquals("p-code", params.getString("project_id"))
        assertEquals("Look for failed builds today", params.getString("prompt"))
    }
}
