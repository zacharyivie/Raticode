package dev.raticode.mobile

import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Surface
import androidx.compose.runtime.mutableStateOf
import androidx.compose.ui.Modifier
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.unit.dp
import dev.raticode.mobile.live.RemMemories
import dev.raticode.mobile.live.RemMemory
import dev.raticode.mobile.live.RemMemoryEntry
import dev.raticode.mobile.live.RemMemoryNote
import dev.raticode.mobile.live.RemMessage
import dev.raticode.mobile.ui.RaticodeTheme
import dev.raticode.mobile.ui.RemMemoryContent
import dev.raticode.mobile.ui.RemMemoryNoteContent
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test

/**
 * The phone's What Rem remembers screen and the memory note under a reply: Forget, Edit, Keep, Add, the mode chips and
 * Undo each hand send exactly the desktop action and params the desktop's rem.memory.* handlers take, Cancel and the
 * selected chip send nothing, and nothing can be sent while the screen is busy.
 */
class RemMemoryUiTest {
    @get:Rule val compose = createComposeRule()

    /** What the screen handed to send. */
    private data class Sent(val op: String, val params: JSONObject)

    private val dark = RemMemory(id = "mem-dark", text = "Prefers dark mode", createdAt = "2026-11-20T10:00:00+00:00",
        editedAt = "", addedByUser = true)
    private val trip = RemMemory(id = "mem-trip", text = "Is in Lisbon this week", createdAt = "2026-11-01T10:00:00+00:00",
        editedAt = "", addedByUser = false, until = "2026-11-08T23:59:59+00:00", ended = true)
    private val view = RemMemories(mode = "on", memories = listOf(dark, trip))

    private val busy = mutableStateOf(false)

    private fun show(sent: MutableList<Sent>, shown: RemMemories = view) = compose.setContent {
        RaticodeTheme(darkTheme = true) {
            Surface { RemMemoryContent(shown, busy.value, error = null) { op, params -> sent += Sent(op, params) } }
        }
    }

    private fun node(tag: String): SemanticsNodeInteraction {
        compose.onNodeWithTag("remMemories").performScrollToNode(hasTestTag(tag))
        return compose.onNodeWithTag(tag)
    }

    // Forget ------------------------------------------------------------------------------------------------------------

    @Test fun forgetSendsOneForgetWithTheMemoryId() {
        val sent = mutableListOf<Sent>()
        show(sent)
        node("remMemoryForget-${dark.id}").assertTextContains("Forget").performClick()
        compose.waitForIdle()
        val (op, params) = sent.single()
        assertEquals("rem.memory.forget", op)
        assertEquals(dark.id, params.getString("memory_id"))
        assertEquals(1, params.length())
    }

    // Edit --------------------------------------------------------------------------------------------------------------

    @Test fun editThenSaveSendsTheTrimmedText() {
        val sent = mutableListOf<Sent>()
        show(sent)
        node("remMemoryEdit-${dark.id}").performClick()
        compose.onNodeWithTag("remMemoryEditText").assertTextContains(dark.text).performTextClearance()
        compose.onNodeWithTag("remMemoryEditText").performTextInput("  Prefers a dark theme everywhere  ")
        compose.waitForIdle()
        assertTrue(sent.isEmpty())
        compose.onNodeWithTag("remMemorySave").performClick()
        compose.waitForIdle()
        val (op, params) = sent.single()
        assertEquals("rem.memory.edit", op)
        assertEquals(dark.id, params.getString("memory_id"))
        assertEquals("Prefers a dark theme everywhere", params.getString("text"))
        assertFalse(params.has("until"))
        // Saving closes the edit row.
        compose.onNodeWithTag("remMemoryEditText").assertDoesNotExist()
    }

    @Test fun saveIsDisabledForBlankEditText() {
        val sent = mutableListOf<Sent>()
        show(sent)
        node("remMemoryEdit-${dark.id}").performClick()
        compose.onNodeWithTag("remMemoryEditText").performTextClearance()
        compose.onNodeWithTag("remMemoryEditText").performTextInput("   ")
        compose.onNodeWithTag("remMemorySave").assertIsNotEnabled()
        assertTrue(sent.isEmpty())
    }

    @Test fun cancelSendsNothingAndClosesTheEditRow() {
        val sent = mutableListOf<Sent>()
        show(sent)
        node("remMemoryEdit-${dark.id}").performClick()
        compose.onNodeWithTag("remMemoryEditText").performTextInput(" more")
        compose.onNodeWithTag("remMemoryCancel").performClick()
        compose.waitForIdle()
        compose.onNodeWithTag("remMemoryEditText").assertDoesNotExist()
        compose.onNodeWithText(dark.text).assertIsDisplayed()
        assertTrue(sent.isEmpty())
    }

    // Keep --------------------------------------------------------------------------------------------------------------

    @Test fun keepOnAnEndedMemorySendsAnEditThatClearsItsEndDate() {
        val sent = mutableListOf<Sent>()
        show(sent)
        // An ended memory offers Keep instead of Edit and Set an end date.
        compose.onNodeWithTag("remMemoryEdit-${trip.id}").assertDoesNotExist()
        compose.onNodeWithTag("remMemoryEndDate-${trip.id}").assertDoesNotExist()
        compose.onNodeWithTag("remMemoryKeep-${dark.id}").assertDoesNotExist()
        node("remMemoryKeep-${trip.id}").performClick()
        compose.waitForIdle()
        val (op, params) = sent.single()
        assertEquals("rem.memory.edit", op)
        assertEquals(trip.id, params.getString("memory_id"))
        assertTrue(params.has("until"))
        assertTrue(params.isNull("until"))
        assertFalse(params.has("text"))
    }

    // Add ---------------------------------------------------------------------------------------------------------------

    @Test fun addSendsTheTrimmedTextAndClearsTheDraft() {
        val sent = mutableListOf<Sent>()
        show(sent)
        node("remMemoryDraft").performTextInput("  Uses fish as the login shell  ")
        node("remMemoryAdd").assertIsEnabled().performClick()
        compose.waitForIdle()
        val (op, params) = sent.single()
        assertEquals("rem.memory.add", op)
        assertEquals("Uses fish as the login shell", params.getString("text"))
        assertEquals(1, params.length())
        node("remMemoryDraft").assert(hasText("Uses fish", substring = true).not())
        node("remMemoryAdd").assertIsNotEnabled()
    }

    @Test fun addStaysDisabledForBlankText() {
        val sent = mutableListOf<Sent>()
        show(sent)
        node("remMemoryAdd").assertIsNotEnabled()
        node("remMemoryDraft").performTextInput("    ")
        node("remMemoryAdd").assertIsNotEnabled()
        assertTrue(sent.isEmpty())
    }

    // Mode --------------------------------------------------------------------------------------------------------------

    @Test fun theSelectedModeChipSendsNothingAndAnotherSendsMode() {
        val sent = mutableListOf<Sent>()
        show(sent)
        node("remMemoryMode-on").assertIsSelected().performClick()
        compose.waitForIdle()
        assertTrue(sent.isEmpty())
        node("remMemoryMode-paused").assertIsNotSelected().performClick()
        compose.waitForIdle()
        val (op, params) = sent.single()
        assertEquals("rem.memory.mode", op)
        assertEquals("paused", params.getString("mode"))
        assertEquals(1, params.length())
    }

    // Busy --------------------------------------------------------------------------------------------------------------

    @Test fun whileBusyEveryActionIsDisabled() {
        val sent = mutableListOf<Sent>()
        show(sent)
        // Open the edit row and type a draft first, so Save and Add would be enabled if not busy.
        node("remMemoryEdit-${dark.id}").performClick()
        compose.onNodeWithTag("remMemorySave").assertIsEnabled()
        node("remMemoryDraft").performTextInput("Something new")
        node("remMemoryAdd").assertIsEnabled()

        busy.value = true
        compose.waitForIdle()
        for (tag in listOf("remMemoryMode-on", "remMemoryMode-paused", "remMemoryMode-off", "remMemorySave",
            "remMemoryKeep-${trip.id}", "remMemoryForget-${trip.id}", "remMemoryAdd")) {
            node(tag).assertIsNotEnabled()
        }
        // The memory being edited shows only Save and Cancel; its own buttons come back, still disabled, after Cancel.
        compose.onNodeWithTag("remMemoryCancel").performClick()
        node("remMemoryEdit-${dark.id}").assertIsNotEnabled()
        node("remMemoryEndDate-${dark.id}").assertIsNotEnabled()
        node("remMemoryForget-${dark.id}").assertIsNotEnabled()
        compose.waitForIdle()
        assertTrue(sent.isEmpty())
    }

    // Undo under a reply ------------------------------------------------------------------------------------------------

    private fun reply(note: RemMemoryNote) = RemMessage(id = "msg-42", role = "assistant", body = "Noted.",
        createdAt = "2026-11-30T09:00:00+00:00", work = null, state = "done", memory = note)

    private val saved = RemMemoryNote(saved = listOf(RemMemoryEntry("mem-dark", "Prefers dark mode", removed = false)),
        updated = emptyList(), forgotten = emptyList(), refused = 0, undone = false)

    private fun showNote(message: RemMessage, sent: MutableList<Sent>) = compose.setContent {
        RaticodeTheme(darkTheme = true) {
            Surface { Column(Modifier.padding(16.dp)) { RemMemoryNoteContent(message, busy.value) { op, params -> sent += Sent(op, params) } } }
        }
    }

    @Test fun undoOnAnUndoableNoteSendsUndoWithTheMessageId() {
        val sent = mutableListOf<Sent>()
        showNote(reply(saved), sent)
        compose.onNodeWithText("Saved to memory: “Prefers dark mode”").assertIsDisplayed()
        compose.onNodeWithTag("remMemoryUndo").assertIsEnabled().performClick()
        compose.waitForIdle()
        val (op, params) = sent.single()
        assertEquals("rem.memory.undo", op)
        assertEquals("msg-42", params.getString("message_id"))
        assertEquals(1, params.length())
    }

    @Test fun undoIsDisabledWhileBusy() {
        val sent = mutableListOf<Sent>()
        busy.value = true
        showNote(reply(saved), sent)
        compose.onNodeWithTag("remMemoryUndo").assertIsNotEnabled()
        compose.waitForIdle()
        assertTrue(sent.isEmpty())
    }

    @Test fun anUndoneNoteShowsUndoneAndNoButton() {
        val sent = mutableListOf<Sent>()
        showNote(reply(saved.copy(undone = true)), sent)
        compose.onNodeWithText("Undone").assertIsDisplayed()
        compose.onNodeWithTag("remMemoryUndo").assertDoesNotExist()
        assertTrue(sent.isEmpty())
    }
}
