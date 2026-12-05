package dev.raticode.mobile

import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Surface
import androidx.compose.ui.Modifier
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.unit.dp
import dev.raticode.mobile.live.RemDecision
import dev.raticode.mobile.live.RemDecisions
import dev.raticode.mobile.ui.ClosedDecision
import dev.raticode.mobile.ui.DecidedDecision
import dev.raticode.mobile.ui.RaticodeTheme
import dev.raticode.mobile.ui.WaitingDecision
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test

/**
 * The cards on the phone's Decisions screen: a waiting question shows Rem's recommendation with Use this, Change and Turn
 * down; a decided answer's Forget asks first and says what happens; a provisional one says auto mode applied it. Each tap
 * reaches the screen's send with the action and the decision's ID the desktop's rem.decision.change takes.
 */
class RemDecisionsUiTest {
    @get:Rule val compose = createComposeRule()

    /** What a card handed to send: the action, the decision's ID and any typed text. */
    private data class Sent(val action: String, val id: String, val text: String?)

    private val list = RemDecisions.parse(JSONObject("""{"revision":7,"decisions":[
        {"id":"D-4","topic":"branch.integration","question":"Which branch does finished work land on?","recommended":"dev",
         "why":"Every merged worktree in the last month went to dev.","status":"pending","project":"Raticode",
         "evidence":[{"kind":"file","ref":"AGENTS.md"}]},
        {"id":"D-5","topic":"checks.fast","question":"Which command shows work is sound?","recommended":"python3 scripts/check-dev.py",
         "why":"AGENTS.md names it as the fast check.","status":"provisional","project":"Raticode"},
        {"id":"D-6","topic":"style.writing","question":"How should Rem write?","answer":"Plainly, in short sentences.","status":"confirmed",
         "decided_by":"user","decided_at":"2026-11-20T10:00:00+00:00"},
        {"id":"D-7","topic":"checks.full","question":"Which command runs every test?","answer":"make test","status":"rejected","project":"Raticode",
         "history":[{"at":"2026-11-21T09:00:00+00:00","actor":"user","action":"rejected","note":"Too slow for every change"}]},
        {"id":"D-8","topic":"branch.integration","question":"Which branch does finished work land on now?","recommended":"dev","status":"pending",
         "project":"Raticode","asked_again":true,"current_answer":"main"}]}"""))

    private fun decision(id: String) = list.decisions.single { it.id == id }

    private fun show(sent: MutableList<Sent>, busy: Boolean = false, card: @androidx.compose.runtime.Composable ((String, RemDecision, String?) -> Unit) -> Unit) =
        compose.setContent {
            RaticodeTheme(darkTheme = true) {
                Surface { Column(Modifier.padding(16.dp)) { card { action, d, text -> sent += Sent(action, d.id, text) } } }
            }
        }

    /** The params the screen builds from what a card sent, as the desktop receives them. */
    private fun params(s: Sent) = RemDecisions.changeParams(s.action, s.id, list.revision, answer = s.text, reason = s.text)

    @Test fun aWaitingQuestionShowsRemsRecommendationAndUseThisSendsUse() {
        val sent = mutableListOf<Sent>()
        show(sent) { send -> WaitingDecision(decision("D-4"), busy = false, send = send, onOpen = {}) }
        compose.onNodeWithTag("remDecisionWaiting").assertIsDisplayed()
        compose.onNodeWithText("Which branch does finished work land on?").assertIsDisplayed()
        compose.onNodeWithText("Rem recommends").assertIsDisplayed()
        compose.onNodeWithText("dev").assertIsDisplayed()
        compose.onNodeWithText("Every merged worktree in the last month went to dev.").assertIsDisplayed()
        compose.onNodeWithText("Raticode · D-4").assertIsDisplayed()
        compose.onNodeWithTag("remDecisionEvidence", useUnmergedTree = true).assertExists()
        compose.onNodeWithTag("remDecisionUse").assertTextContains("Use this").performClick()
        compose.waitForIdle()
        assertEquals(listOf(Sent("use", "D-4", null)), sent)
        val change = params(sent.single())!!
        assertEquals("use", change.getString("action"))
        assertEquals("D-4", change.getString("id"))
        assertEquals(7L, change.getLong("expected_revision"))
    }

    @Test fun changeOpensTheAnswerFieldAndSaveSendsTheTypedAnswer() {
        val sent = mutableListOf<Sent>()
        show(sent) { send -> WaitingDecision(decision("D-4"), busy = false, send = send, onOpen = {}) }
        compose.onNodeWithTag("remDecisionAnswer").assertDoesNotExist()
        compose.onNodeWithTag("remDecisionChange").performClick()
        compose.onNodeWithTag("remDecisionAnswer").assertIsDisplayed()
        // The buttons give way to Save and Cancel while the answer is typed; Save waits for some text.
        compose.onNodeWithTag("remDecisionUse").assertDoesNotExist()
        compose.onNodeWithText("Save").assertIsNotEnabled()
        compose.onNodeWithTag("remDecisionAnswer").performTextInput("  release/next  ")
        compose.onNodeWithText("Save").assertIsEnabled().performClick()
        compose.waitForIdle()
        assertEquals(listOf(Sent("change", "D-4", "release/next")), sent)
        assertEquals("release/next", params(sent.single())!!.getString("answer"))
        compose.onNodeWithTag("remDecisionAnswer").assertDoesNotExist()
        compose.onNodeWithTag("remDecisionUse").assertIsDisplayed()
    }

    @Test fun cancellingAChangeSendsNothing() {
        val sent = mutableListOf<Sent>()
        show(sent) { send -> WaitingDecision(decision("D-4"), busy = false, send = send, onOpen = {}) }
        compose.onNodeWithTag("remDecisionChange").performClick()
        compose.onNodeWithTag("remDecisionAnswer").performTextInput("main")
        compose.onNodeWithText("Cancel").performClick()
        compose.waitForIdle()
        assertTrue(sent.isEmpty())
        compose.onNodeWithTag("remDecisionAnswer").assertDoesNotExist()
    }

    @Test fun turnDownAsksWhyAndSendsRejectWithTheReason() {
        val sent = mutableListOf<Sent>()
        show(sent) { send -> WaitingDecision(decision("D-4"), busy = false, send = send, onOpen = {}) }
        compose.onNodeWithTag("remDecisionDecline").assertTextContains("Turn down").performClick()
        compose.onNode(hasText("Why not? (optional)"), useUnmergedTree = true).assertExists()
        compose.onNodeWithTag("remDecisionAnswer").performTextInput("We land on main here")
        // The reason is optional, so the Turn down button is on before and after typing; it is the form's Save.
        compose.onNode(hasText("Turn down") and hasClickAction()).assertIsEnabled().performClick()
        compose.waitForIdle()
        assertEquals(listOf(Sent("reject", "D-4", "We land on main here")), sent)
        val change = params(sent.single())!!
        assertEquals("reject", change.getString("action"))
        assertEquals("We land on main here", change.getString("reason"))
    }

    @Test fun turningDownAnAskAgainQuestionKeepsTheCurrentAnswerWithoutAReason() {
        val sent = mutableListOf<Sent>()
        show(sent) { send -> WaitingDecision(decision("D-8"), busy = false, send = send, onOpen = {}) }
        compose.onNodeWithTag("remDecisionCurrent").assertTextEquals("Current answer: main")
        compose.onNodeWithTag("remDecisionDecline").assertTextContains("Keep current answer").performClick()
        compose.waitForIdle()
        assertEquals(listOf(Sent("reject", "D-8", null)), sent)
        compose.onNodeWithTag("remDecisionAnswer").assertDoesNotExist()
    }

    @Test fun whileTheDesktopIsBusyTheButtonsAreOff() {
        val sent = mutableListOf<Sent>()
        show(sent) { send -> WaitingDecision(decision("D-4"), busy = true, send = send, onOpen = {}) }
        compose.onNodeWithTag("remDecisionUse").assertIsNotEnabled().performClick()
        compose.onNodeWithTag("remDecisionChange").assertIsNotEnabled()
        compose.onNodeWithTag("remDecisionDecline").assertIsNotEnabled()
        compose.waitForIdle()
        assertTrue(sent.isEmpty())
    }

    @Test fun aProvisionalDecisionSaysAutoModeAppliedItAndOffersKeep() {
        val sent = mutableListOf<Sent>()
        show(sent) { send -> WaitingDecision(decision("D-5"), busy = false, send = send, onOpen = {}) }
        compose.onNodeWithText("Self-work's auto mode is on, so Rem applied its own recommendation. It stays in force until you keep or change it.")
            .assertIsDisplayed()
        compose.onNodeWithText("Rem chose").assertIsDisplayed()
        compose.onNodeWithText("Rem recommends").assertDoesNotExist()
        compose.onNodeWithTag("remDecisionUse").assertTextContains("Keep").assertContentDescriptionEquals("Keep Rem's answer as your decision")
            .performClick()
        compose.waitForIdle()
        assertEquals(listOf(Sent("use", "D-5", null)), sent)
    }

    @Test fun aPendingDecisionHasNoAutoModeLine() {
        show(mutableListOf()) { send -> WaitingDecision(decision("D-4"), busy = false, send = send, onOpen = {}) }
        compose.onNodeWithText("Self-work's auto mode is on", substring = true).assertDoesNotExist()
    }

    @Test fun forgetOnADecidedAnswerNamesWhatHappensAndCancelSendsNothing() {
        val sent = mutableListOf<Sent>()
        show(sent) { send -> DecidedDecision(decision("D-6"), busy = false, send = send) }
        compose.onNodeWithTag("remDecisionDecided").assertIsDisplayed()
        compose.onNodeWithText("Plainly, in short sentences.").assertIsDisplayed()
        compose.onNode(hasText("Forget") and hasClickAction()).performClick()
        compose.onNodeWithText("Forget this decision?").assertIsDisplayed()
        compose.onNodeWithText("Rem stops using “Plainly, in short sentences.” and may ask “How should Rem write?” again. This can't be undone.")
            .assertIsDisplayed()
        compose.onNodeWithText("Cancel").performClick()
        compose.waitForIdle()
        compose.onNodeWithText("Forget this decision?").assertDoesNotExist()
        assertTrue("Cancel must send nothing", sent.isEmpty())
        // Forget in the dialog sends it.
        compose.onNode(hasText("Forget") and hasClickAction()).performClick()
        compose.onNode(hasText("Forget") and hasAnyAncestor(isDialog())).performClick()
        compose.waitForIdle()
        assertEquals(listOf(Sent("forget", "D-6", null)), sent)
        compose.onNodeWithText("Forget this decision?").assertDoesNotExist()
    }

    @Test fun aTurnedDownDecisionInHistoryShowsWhyAndForgetAsksFirst() {
        val sent = mutableListOf<Sent>()
        show(sent) { send -> ClosedDecision(decision("D-7"), busy = false, send = send, onOpen = {}) }
        compose.onNodeWithTag("remDecisionClosed").assertIsDisplayed()
        compose.onNodeWithText("You said: Too slow for every change").assertIsDisplayed()
        compose.onNode(hasText("Forget") and hasClickAction()).performClick()
        compose.onNodeWithText("Rem stops using “make test” and may ask “Which command runs every test?” again. This can't be undone.")
            .assertIsDisplayed()
        compose.onNodeWithText("Cancel").performClick()
        compose.waitForIdle()
        assertTrue(sent.isEmpty())
    }
}
