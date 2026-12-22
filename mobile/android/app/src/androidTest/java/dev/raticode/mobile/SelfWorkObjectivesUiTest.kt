package dev.raticode.mobile

import androidx.compose.foundation.layout.systemBarsPadding
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.runtime.mutableStateOf
import androidx.compose.ui.Modifier
import androidx.compose.ui.test.*
import androidx.compose.ui.platform.ViewRootForTest
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.test.platform.app.InstrumentationRegistry
import dev.raticode.mobile.live.DesktopViews
import dev.raticode.mobile.live.Kanban
import dev.raticode.mobile.live.SelfWorkView
import dev.raticode.mobile.ui.RaticodeTheme
import dev.raticode.mobile.ui.SelfWorkBody
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test

/**
 * What the phone's Self-work page sends when the user adds, edits and removes an objective, sets or clears when self-work
 * stops, and turns on Approve its own backlog tickets: each control hands exactly the params the desktop's
 * `selfwork.objectives`, `selfwork.stop` and `selfwork.settings` handlers take, and Cancel, Keep and the dismissed confirms
 * send nothing.
 */
class SelfWorkObjectivesUiTest {
    @get:Rule val compose = createComposeRule()

    /** Everything the page handed to send, by the action it goes to. */
    private val objectivesSent = mutableListOf<JSONObject>()
    private val stopSent = mutableListOf<JSONObject>()
    private val settingsSent = mutableListOf<JSONObject>()

    /** A real desktop answer with two projects and movable objectives, plus a stop condition and the auto-approve switch off. */
    private val view: SelfWorkView = run {
        val json = JSONObject(javaClass.getResource("/selfwork-read-projects.json")!!.readText())
        json.getJSONObject("settings").put("auto_approve_proposals", false)
        json.put("stop", JSONObject("""{"revision":4,"active":true,"condition":"REM-205 to REM-212 are done",
            "no_later_than":"2026-11-21T05:00:00+00:00","no_later_than_label":"12:00 AM tomorrow (America/New_York)",
            "label":"Stops when “REM-205 to REM-212 are done”, or at 12:00 AM tomorrow (America/New_York) at the latest",
            "judging":false,"judge_failed":false}"""))
        DesktopViews.parse(Kanban.SELF_WORK, json) as SelfWorkView
    }
    private val objectives get() = view.objectives!!
    private val global get() = objectives.items.single { it.id == "g1" }
    private val trading = "22222222-2222-5222-8222-222222222222"

    private val shown = mutableStateOf(view)
    private var saveStop: suspend (JSONObject) -> String? = { null }

    private fun show() = compose.setContent {
        RaticodeTheme {
            Surface(modifier = Modifier.systemBarsPadding(), color = MaterialTheme.colorScheme.background) {
                SelfWorkBody(shown.value, null, busy = false, connected = true, error = null, showSettings = true, onSettings = {},
                    projectsEnabled = true, onProjects = {}, onTicket = {}, onStop = { stopSent += it; saveStop(it) }, onObjectives = { objectivesSent += it },
                    onSeen = {}) { settingsSent += it }
            }
        }
    }

    /** A node on the page, scrolled into view. */
    private fun node(tag: String): SemanticsNodeInteraction {
        compose.onNodeWithTag("selfWork").performScrollToNode(hasTestTag(tag))
        return compose.onNodeWithTag(tag)
    }

    /** Opens an objective's row so its Check off, Edit and Remove show. */
    private fun open(text: String) {
        compose.onNodeWithTag("selfWork").performScrollToNode(hasText(text))
        compose.onNodeWithText(text).performClick()
        compose.waitForIdle()
    }

    private fun assertNothingSent() {
        compose.waitForIdle()
        assertTrue("objectives: $objectivesSent", objectivesSent.isEmpty())
        assertTrue("stop: $stopSent", stopSent.isEmpty())
        assertTrue("settings: $settingsSent", settingsSent.isEmpty())
    }

    private fun assertSame(expected: JSONObject?, actual: JSONObject) = assertEquals(expected.toString(), actual.toString())

    // Add ---------------------------------------------------------------------------------------------------------------

    @Test fun addObjectivesSaveWaitsForTextAndSendsItTrimmedWithItsFinishLine() {
        show()
        node("selfWorkObjectiveAdd").performClick()
        compose.onNodeWithTag("selfWorkObjectiveForm").assertIsDisplayed()
        compose.onNodeWithTag("selfWorkObjectiveSave").assertIsNotEnabled()
        compose.onNodeWithTag("selfWorkObjectiveText").performTextInput("    ")
        compose.onNodeWithTag("selfWorkObjectiveSave").assertIsNotEnabled()
        compose.onNodeWithTag("selfWorkObjectiveText").performTextClearance()
        compose.onNodeWithTag("selfWorkObjectiveText").performTextInput("  Cut the app's cold start time  ")
        compose.onNodeWithTag("selfWorkObjectiveDoneWhen").performTextInput("  It opens in under two seconds  ")
        assertNothingSent()
        compose.onNodeWithTag("selfWorkObjectiveSave").assertIsEnabled().performClick()
        compose.waitForIdle()
        val sent = objectivesSent.single()
        assertSame(Kanban.addObjectiveParams(objectives, "Cut the app's cold start time", "It opens in under two seconds"), sent)
        assertEquals("add", sent.getString("action"))
        assertEquals("Cut the app's cold start time", sent.getString("text"))
        assertEquals("It opens in under two seconds", sent.getString("done_when"))
        assertEquals(12L, sent.getLong("expected_revision"))
        // The page's own Add is for every project, so it names none.
        assertFalse(sent.has("project_id"))
        compose.onNodeWithTag("selfWorkObjectiveForm").assertDoesNotExist()
        assertTrue(stopSent.isEmpty() && settingsSent.isEmpty())
    }

    @Test fun aProjectsAddSendsItsProjectAndCancelSendsNothing() {
        show()
        node("selfWorkProject:$trading").performClick()
        node("selfWorkObjectiveAdd:$trading").performClick()
        compose.onNodeWithText("Objective for agent-trading").assertIsDisplayed()
        compose.onNodeWithTag("selfWorkObjectiveText").performTextInput("Halve the backtest run time")
        compose.onNodeWithText("Cancel").performClick()
        compose.onNodeWithTag("selfWorkObjectiveForm").assertDoesNotExist()
        assertNothingSent()

        node("selfWorkObjectiveAdd:$trading").performClick()
        compose.onNodeWithTag("selfWorkObjectiveText").performTextInput(" Halve the backtest run time ")
        compose.onNodeWithTag("selfWorkObjectiveSave").performClick()
        compose.waitForIdle()
        val sent = objectivesSent.single()
        assertSame(Kanban.addObjectiveParams(objectives, "Halve the backtest run time", "", trading), sent)
        assertEquals(trading, sent.getString("project_id"))
        assertEquals("", sent.getString("done_when"))
    }

    // Edit --------------------------------------------------------------------------------------------------------------

    @Test fun editsSaveSendsTheEditedTextAndTheChosenAppliesTo() {
        show()
        open(global.text)
        compose.onNodeWithTag("selfWorkObjectiveEditOpen").performClick()
        compose.onNodeWithTag("selfWorkObjectiveEdit").assertExists()
        compose.onNodeWithTag("selfWorkObjectiveEditText").assertTextContains(global.text)
        // Applies to starts where the objective is now.
        compose.onNodeWithTag("selfWorkObjectiveAppliesTo:${Kanban.EVERY_PROJECT}").assertIsSelected()
        compose.onNodeWithTag("selfWorkObjectiveEditText").performTextClearance()
        compose.onNodeWithTag("selfWorkObjectiveEditText").performTextInput("  ")
        compose.onNodeWithTag("selfWorkObjectiveEditSave").performScrollTo().assertIsNotEnabled()
        compose.onNodeWithTag("selfWorkObjectiveEditText").performScrollTo().performTextClearance()
        compose.onNodeWithTag("selfWorkObjectiveEditText").performTextInput("  Make the Second Brain tools reliable  ")
        compose.onNodeWithTag("selfWorkObjectiveEditDoneWhen").performScrollTo().performTextInput("No tool error in a week ")
        compose.onNodeWithTag("selfWorkObjectiveAppliesTo:$trading").performScrollTo().performClick()
        compose.onNodeWithTag("selfWorkObjectiveAppliesTo:$trading").assertIsSelected()
        compose.onNodeWithTag("selfWorkObjectiveAppliesTo:${Kanban.EVERY_PROJECT}").assertIsNotSelected()
        assertNothingSent()
        compose.onNodeWithTag("selfWorkObjectiveEditSave").performScrollTo().assertIsEnabled().performClick()
        compose.waitForIdle()
        val sent = objectivesSent.single()
        assertSame(Kanban.editObjectiveParams(objectives, global, "Make the Second Brain tools reliable", "No tool error in a week", trading), sent)
        assertEquals("edit", sent.getString("action"))
        assertEquals("g1", sent.getString("id"))
        assertEquals("Make the Second Brain tools reliable", sent.getString("text"))
        assertEquals("No tool error in a week", sent.getString("done_when"))
        assertEquals(trading, sent.getString("project_id"))
        assertFalse(sent.has("global"))
        compose.onNodeWithTag("selfWorkObjectiveEdit").assertDoesNotExist()
    }

    @Test fun movingAProjectsObjectiveToEveryProjectSendsGlobal() {
        show()
        val own = objectives.projects.getValue(trading).items.single { it.id == "t1" }
        node("selfWorkProject:$trading").performClick()
        open(own.text)
        // The project's row sits below the first screen, so bring its Edit into view before tapping it.
        node("selfWorkObjectiveEditOpen").performClick()
        compose.onNodeWithTag("selfWorkObjectiveAppliesTo:$trading").performScrollTo().assertIsSelected()
        compose.onNodeWithTag("selfWorkObjectiveAppliesTo:${Kanban.EVERY_PROJECT}").performScrollTo().performClick()
        compose.onNodeWithTag("selfWorkObjectiveEditSave").performScrollTo().performClick()
        compose.waitForIdle()
        val sent = objectivesSent.single()
        assertSame(Kanban.editObjectiveParams(objectives, own, own.text, own.doneWhen, Kanban.EVERY_PROJECT), sent)
        assertTrue(sent.getBoolean("global"))
        assertFalse(sent.has("project_id"))
    }

    // Remove ------------------------------------------------------------------------------------------------------------

    @Test fun removeSendsNothingUntilItsConfirmAndKeepSendsNothing() {
        show()
        open(global.text)
        compose.onNodeWithTag("selfWorkObjectiveRemove").performClick()
        compose.onNodeWithText("Remove this objective?").assertIsDisplayed()
        assertNothingSent()
        // Keep dismisses the confirm and sends nothing.
        compose.onNodeWithText("Keep").performClick()
        compose.onNodeWithText("Remove this objective?").assertDoesNotExist()
        assertNothingSent()
        // Back dismisses it too.
        compose.onNodeWithTag("selfWorkObjectiveRemove").performClick()
        pressBackIn(compose.onNodeWithText("Remove this objective?").assertIsDisplayed())
        compose.onNodeWithText("Remove this objective?").assertDoesNotExist()
        assertNothingSent()

        compose.onNodeWithTag("selfWorkObjectiveRemove").performClick()
        compose.onNodeWithTag("selfWorkObjectiveRemoveConfirm").assertTextEquals("Remove").performClick()
        compose.waitForIdle()
        val sent = objectivesSent.single()
        assertSame(Kanban.removeObjectiveParams(objectives, global), sent)
        assertEquals("remove", sent.getString("action"))
        assertEquals("g1", sent.getString("id"))
        assertEquals(12L, sent.getLong("expected_revision"))
        assertTrue(stopSent.isEmpty() && settingsSent.isEmpty())
    }

    // When to stop ------------------------------------------------------------------------------------------------------

    @Test fun theStopEditorRefusesABadTimeAndSaveSendsStopParams() {
        show()
        node("selfWorkStop")
        compose.onNodeWithText(view.stop!!.label).assertIsDisplayed()
        node("selfWorkStopEdit").performClick()
        compose.onNodeWithTag("selfWorkStopEditor").assertIsDisplayed()
        compose.onNodeWithTag("selfWorkStopCondition").assertTextContains("REM-205 to REM-212 are done")
        compose.onNodeWithTag("selfWorkStopTime").performTextInput("25:00")
        compose.onNodeWithText("Use a 24-hour time such as 23:30.").assertIsDisplayed()
        compose.onNodeWithTag("selfWorkStopSave").assertIsNotEnabled()
        compose.onNodeWithTag("selfWorkStopTime").performTextClearance()
        compose.onNodeWithTag("selfWorkStopTime").performTextInput("7pm")
        compose.onNodeWithTag("selfWorkStopSave").assertIsNotEnabled()
        compose.onNodeWithTag("selfWorkStopTime").performTextClearance()
        compose.onNodeWithTag("selfWorkStopTime").performTextInput("23:30")
        compose.onNodeWithTag("selfWorkStopCondition").performTextClearance()
        compose.onNodeWithTag("selfWorkStopCondition").performTextInput("  REM-1 is done ")
        compose.onNodeWithTag("selfWorkStopDay:tomorrow").performClick()
        assertNothingSent()
        compose.onNodeWithTag("selfWorkStopSave").assertIsEnabled().performClick()
        compose.waitForIdle()
        val sent = stopSent.single()
        assertSame(Kanban.stopParams(view.stop!!, "  REM-1 is done ", "23:30", "tomorrow"), sent)
        assertEquals(4L, sent.getLong("expected_revision"))
        assertEquals("REM-1 is done", sent.getString("condition"))
        assertEquals("""{"time":"23:30","day":"tomorrow"}""", sent.getJSONObject("no_later_than").toString())
        compose.onNodeWithTag("selfWorkStopEditor").assertDoesNotExist()
        assertTrue(objectivesSent.isEmpty() && settingsSent.isEmpty())
    }

    @Test fun aNewConditionDuringATimeEditMustBeReviewedBeforeSaving() {
        show()
        node("selfWorkStopEdit").performClick()
        val condition = compose.onNodeWithTag("selfWorkStopCondition")
        val time = compose.onNodeWithTag("selfWorkStopTime")
        val save = compose.onNodeWithTag("selfWorkStopSave")
        time.performTextReplacement("17:00")
        compose.onNodeWithTag("selfWorkStopDay:today").performClick()
        val newer = view.stop!!.copy(revision = 5, condition = "REM-220 is done", noLaterThanLabel = "6 PM today",
            noLaterThan = "2026-12-14T23:00:00Z", label = "Stops when “REM-220 is done”, or at 6 PM today at the latest")
        compose.runOnIdle { shown.value = view.copy(stop = newer) }
        save.assertIsNotEnabled().assertIsDisplayed()
        compose.onNode(hasText(newer.label) and hasAnyAncestor(isDialog())).assertIsDisplayed()
        condition.assertTextContains("REM-205 to REM-212 are done")
        time.assertTextContains("17:00")
        Screenshots.take("stop-newer-condition.png")
        compose.onNodeWithTag("selfWorkStopUpdate").performClick()
        condition.assertTextContains(newer.condition)
        assertNothingSent()
        val answer = kotlinx.coroutines.CompletableDeferred<String?>()
        saveStop = { answer.await() }
        save.assertIsEnabled().performClick()
        save.assertIsNotEnabled()
        assertSame(Kanban.stopParams(newer, newer.condition, "17:00", "today"), stopSent.single())
        answer.complete("That time has already passed.")
        compose.onNodeWithText("That time has already passed.").assertIsDisplayed()
        time.assertTextContains("17:00")
        compose.onNodeWithTag("selfWorkStopDay:today").assertIsSelected()
        Screenshots.take("stop-refused-time.png")
        time.performTextClearance()
        time.performTextInput("20:00")
        saveStop = { null }
        save.performClick()
        compose.onNodeWithTag("selfWorkStopEditor").assertDoesNotExist()
        assertSame(Kanban.stopParams(newer, newer.condition, "20:00", "today"), stopSent.last())
    }

    @Test fun firstSaveSendsZeroAndKeepsTheDraftAfterAConcurrentCreationAndTimeChange() {
        val initial = view.stop!!.copy(revision = 0, active = false, condition = "", label = "", noLaterThan = "", noLaterThanLabel = "")
        val newer = initial.copy(active = true, revision = 1, condition = "Finish the release", label = "Stops when “Finish the release”")
        shown.value = view.copy(stop = initial, settings = view.settings.copy(enabled = true))
        show()
        node("selfWorkStopAdd").performClick()
        val condition = compose.onNodeWithTag("selfWorkStopCondition")
        val save = compose.onNodeWithTag("selfWorkStopSave")
        condition.performTextReplacement("Finish the review")
        saveStop = {
            shown.value = shown.value.copy(stop = newer)
            "The stop condition changed."
        }
        save.performClick()
        save.assertIsNotEnabled()
        assertEquals(0L, stopSent.single().getLong("expected_revision"))
        compose.onNodeWithText("The stop condition changed.").assertIsDisplayed()
        compose.onNode(hasText(newer.label) and hasAnyAncestor(isDialog())).assertIsDisplayed()
        condition.assertTextContains("Finish the review")
        compose.onNodeWithTag("selfWorkStopUpdate").performClick()
        val timed = newer.copy(revision = 2, noLaterThan = "2026-12-14T23:00:00Z", noLaterThanLabel = "6 PM today",
            label = "Stops when “Finish the release”, or at 6 PM today at the latest")
        compose.runOnIdle { shown.value = shown.value.copy(stop = timed) }
        save.assertIsNotEnabled()
        compose.onNode(hasText(timed.label) and hasAnyAncestor(isDialog())).assertIsDisplayed()
        compose.onNodeWithTag("selfWorkStopUpdate").performClick()
        condition.assertTextContains("Finish the review")
        saveStop = { null }
        save.performClick()
        compose.onNodeWithTag("selfWorkStopEditor").assertDoesNotExist()
        assertEquals(2, stopSent.size)
        assertEquals(2L, stopSent.last().getLong("expected_revision"))
        assertFalse(stopSent.last().has("no_later_than"))
    }

    @Test fun clearSendsClearStopParams() {
        show()
        node("selfWorkStopClear").performClick()
        compose.waitForIdle()
        val sent = stopSent.single()
        assertSame(Kanban.clearStopParams(view.stop!!), sent)
        assertEquals("both", sent.getString("clear"))
        assertEquals(4L, sent.getLong("expected_revision"))
        assertTrue(objectivesSent.isEmpty() && settingsSent.isEmpty())
    }

    private fun refusedClear(refreshFirst: Boolean) {
        val reply = kotlinx.coroutines.CompletableDeferred<String?>()
        saveStop = { reply.await() }
        show()
        val clear = node("selfWorkStopClear")
        clear.performClick()
        clear.assertIsNotEnabled()
        assertSame(Kanban.clearStopParams(view.stop!!), stopSent.single())

        val newer = view.stop!!.copy(revision = 5, condition = "REM-220 is done", noLaterThanLabel = "6 PM today",
            noLaterThan = "2026-12-14T23:00:00Z", label = "Stops when “REM-220 is done”, or at 6 PM today at the latest")
        val reason = "The stop condition changed. Check it and try again."
        val refusal = compose.onNodeWithText(reason, substring = true)
        fun refresh() {
            compose.runOnIdle { shown.value = view.copy(stop = newer) }
            compose.onNodeWithText(newer.label).assertIsDisplayed()
        }
        if (refreshFirst) {
            refresh()
            clear.assertIsNotEnabled()
            reply.complete(reason)
        } else {
            reply.complete(reason)
            refusal.assertIsDisplayed()
            refresh()
        }
        refusal.assertIsDisplayed()
        clear.assertIsEnabled()
        assertEquals(1, stopSent.size)
        if (refreshFirst) {
            Screenshots.take("stop-refused-clear.png")
            val retry = kotlinx.coroutines.CompletableDeferred<String?>()
            saveStop = { retry.await() }
            clear.performClick()
            clear.assertIsNotEnabled()
            refusal.assertDoesNotExist()
            assertSame(Kanban.clearStopParams(newer), stopSent.last())
            retry.complete(null)
            clear.assertIsEnabled()
            refusal.assertDoesNotExist()
        } else {
            compose.runOnIdle { shown.value = view.copy(stop = newer.copy(active = false, revision = 6, condition = "",
                noLaterThan = "", noLaterThanLabel = "", label = "")) }
            clear.assertDoesNotExist()
            refusal.assertIsDisplayed()
            compose.onNodeWithText("Dismiss").performClick()
            refusal.assertDoesNotExist()
            assertEquals(1, stopSent.size)
        }
    }

    @Test fun clearRefusalSurvivesAnEarlierRefreshUntilRetry() = refusedClear(refreshFirst = true)

    @Test fun clearRefusalSurvivesALaterRefreshUntilDismissed() = refusedClear(refreshFirst = false)

    // Approve its own backlog tickets ---------------------------------------------------------------------------------

    @Test fun turningOnAutoApproveAsksFirstAndOnlyTurnOnSends() {
        show()
        node("selfWorkAutoApprove").assertIsOff().performClick()
        compose.onNodeWithTag("selfWorkAutoApproveConfirm").assertIsDisplayed()
        assertNothingSent()
        // Keep asking me dismisses the confirm and sends nothing.
        compose.onNodeWithText("Keep asking me").performClick()
        compose.onNodeWithTag("selfWorkAutoApproveConfirm").assertDoesNotExist()
        assertNothingSent()
        // Back dismisses it too.
        node("selfWorkAutoApprove").performClick()
        pressBackIn(compose.onNodeWithTag("selfWorkAutoApproveConfirm").assertIsDisplayed())
        compose.onNodeWithTag("selfWorkAutoApproveConfirm").assertDoesNotExist()
        assertNothingSent()

        node("selfWorkAutoApprove").performClick()
        compose.onNodeWithTag("selfWorkAutoApproveTurnOn").assertTextEquals("Turn on").performClick()
        compose.waitForIdle()
        compose.onNodeWithTag("selfWorkAutoApproveConfirm").assertDoesNotExist()
        val sent = settingsSent.single()
        assertSame(Kanban.settingsParams(view.settings, autoApprove = true), sent)
        assertTrue(sent.getBoolean("auto_approve_proposals"))
        assertTrue(sent.getBoolean("confirm_auto_approve"))
        assertEquals(7L, sent.getLong("expected_revision"))
        assertTrue(objectivesSent.isEmpty() && stopSent.isEmpty())
    }

    /**
     * Back is a key, and a key goes to whichever window has the focus: the lock screen or another app's window takes it,
     * while this class's taps reach its own views directly. The screen is woken and unlocked for each test, and Back is
     * pressed only once the dialog holding [node] has the focus.
     */
    @Before fun screenOnAndUnlocked() {
        val automation = InstrumentationRegistry.getInstrumentation().uiAutomation
        listOf("input keyevent KEYCODE_WAKEUP", "wm dismiss-keyguard").forEach { automation.executeShellCommand(it).close() }
    }

    private fun pressBackIn(node: SemanticsNodeInteraction) {
        val window = (node.fetchSemanticsNode().root as ViewRootForTest).view
        compose.waitUntil(10_000) { window.hasWindowFocus() }
        InstrumentationRegistry.getInstrumentation().sendKeyDownUpSync(android.view.KeyEvent.KEYCODE_BACK)
        compose.waitForIdle()
    }
}
