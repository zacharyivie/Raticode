package dev.raticode.mobile

import android.app.Application
import android.view.inputmethod.InputMethodManager
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.material3.Surface
import androidx.compose.runtime.mutableStateOf
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.ViewRootForTest
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.unit.dp
import androidx.test.platform.app.InstrumentationRegistry
import dev.raticode.mobile.live.DesktopViews
import dev.raticode.mobile.live.RemHome
import dev.raticode.mobile.live.RemMemories
import dev.raticode.mobile.live.RemMemory
import dev.raticode.mobile.live.RemMemoryEntry
import dev.raticode.mobile.live.RemMemoryNote
import dev.raticode.mobile.live.RemMessage
import dev.raticode.mobile.ui.Header
import dev.raticode.mobile.ui.RaticodeTheme
import dev.raticode.mobile.ui.RemConversation
import dev.raticode.mobile.ui.RemHeader
import dev.raticode.mobile.ui.RemMemoryContent
import dev.raticode.mobile.ui.RemMemoryNoteContent
import dev.raticode.mobile.ui.endDay
import dev.raticode.mobile.ui.endLocalDay
import dev.raticode.mobile.ui.forgetMemoryText
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import java.time.LocalDate
import java.time.OffsetDateTime
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.time.format.FormatStyle
import java.util.TimeZone
import java.util.UUID

/**
 * The phone's What Rem remembers screen and the memory note under a reply: Forget (once its dialog confirms), Edit, Keep,
 * Add, the mode chips and Undo each hand send exactly the desktop action and params the desktop's rem.memory.* handlers
 * take, Cancel, Keep as is and the selected chip send nothing, and nothing can be sent while the screen is busy.
 */
class RemMemoryUiTest {
    @get:Rule val compose = createComposeRule()

    /** What the screen handed to send. */
    private data class Sent(val op: String, val params: JSONObject, val request: String = UUID.randomUUID().toString())

    private val dark = RemMemory(id = "mem-dark", text = "Prefers dark mode", createdAt = "2026-11-20T10:00:00+00:00",
        editedAt = "", addedByUser = true, revision = 4)
    private val trip = RemMemory(id = "mem-trip", text = "Is in Lisbon this week", createdAt = "2026-11-01T10:00:00+00:00",
        editedAt = "", addedByUser = false, until = "2026-11-08T23:59:59+00:00", ended = true, revision = 2)
    private val view = RemMemories(mode = "on", memories = listOf(dark, trip))

    private val busy = mutableStateOf(false)

    private val shown = mutableStateOf(view)
    private val error = mutableStateOf<String?>(null)
    private val lastMemoryEdit = mutableStateOf("")

    private fun show(sent: MutableList<Sent>) = compose.setContent {
        RaticodeTheme(darkTheme = true) {
            Surface {
                Column(Modifier.safeDrawingPadding()) {
                    Header("What Rem remembers", "${shown.value.memories.size} saved", onBack = {})
                    RemMemoryContent(shown.value, busy.value, error.value, lastMemoryEdit.value) { op, params ->
                        Sent(op, params).also { sent += it }.request
                    }
                }
            }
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
        // Tapping Forget only asks: the dialog quotes the memory and says what forgetting it erases.
        assertTrue(sent.isEmpty())
        compose.onNodeWithTag("remMemoryForgetText").assertTextEquals(forgetMemoryText(dark.text))
        compose.onNodeWithTag("remMemoryForgetText").assertTextContains("“Prefers dark mode”", substring = true)
        compose.onNodeWithTag("remMemoryForgetText").assertTextContains("This can't be undone.", substring = true)
        Screenshots.take("rem-memory-forget-dialog.png")
        compose.onNodeWithTag("remMemoryForgetConfirm").assertTextContains("Forget").performClick()
        compose.waitForIdle()
        val (op, params) = sent.single()
        assertEquals("rem.memory.forget", op)
        assertEquals(dark.id, params.getString("memory_id"))
        assertEquals(dark.revision, params.getLong("expected_revision"))
        assertEquals(2, params.length())
        compose.onNodeWithTag("remMemoryForgetText").assertDoesNotExist()
    }

    @Test fun refreshWhileConfirmingForgetKeepsTheQuotedRevision() {
        val sent = mutableListOf<Sent>()
        show(sent)
        node("remMemoryForget-${dark.id}").performClick()
        val newer = dark.copy(text = "Use the system theme", revision = 5)
        shown.value = view.copy(memories = listOf(newer))
        compose.onNodeWithTag("remMemoryForgetText").assertTextEquals(forgetMemoryText(dark.text))
        compose.onNodeWithTag("remMemoryForgetConfirm").performClick()
        compose.waitForIdle()
        assertEquals(dark.revision, sent.single().params.getLong("expected_revision"))
        compose.onNodeWithText(newer.text).assertIsDisplayed()
        compose.onNodeWithText("This memory changed elsewhere.", substring = true).assertIsDisplayed()
        Screenshots.take("rem-memory-forget-conflict.png")
        node("remMemoryForget-${dark.id}").performClick()
        compose.onNodeWithTag("remMemoryForgetText").assertTextEquals(forgetMemoryText(newer.text))
        compose.onNodeWithTag("remMemoryForgetConfirm").performClick()
        compose.waitForIdle()
        assertEquals(newer.revision, sent.last().params.getLong("expected_revision"))
    }

    @Test fun keepAsIsInTheForgetDialogSendsNothing() {
        val sent = mutableListOf<Sent>()
        show(sent)
        node("remMemoryForget-${trip.id}").performClick()
        compose.waitForIdle()
        compose.onNodeWithTag("remMemoryForgetKeep").assertTextContains("Keep as is").performClick()
        compose.waitForIdle()
        compose.onNodeWithTag("remMemoryForgetText").assertDoesNotExist()
        compose.onNodeWithText(trip.text).assertIsDisplayed()
        assertTrue(sent.isEmpty())
    }

    @Test fun aLongMemoryIsQuotedUpTo200Characters() {
        val long = "x".repeat(250)
        assertEquals("“${"x".repeat(200)}…”", forgetMemoryText(long).substringBefore("\n"))
        assertEquals("“Short”", forgetMemoryText("Short").substringBefore("\n"))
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
        assertEquals(dark.revision, params.getLong("expected_revision"))
        // Even a refresh with matching words isn't the save answer.
        shown.value = view.copy(memories = listOf(dark.copy(text = params.getString("text"), revision = 5)))
        compose.onNodeWithTag("remMemoryEditText").assertIsDisplayed()
        lastMemoryEdit.value = sent.single().request
        compose.waitForIdle()
        compose.onNodeWithTag("remMemoryEditText").assertDoesNotExist()
    }

    @Test fun conflictingSaveKeepsDraftBesideLatestMemoryUntilReviewed() {
        val sent = mutableListOf<Sent>()
        show(sent)
        node("remMemoryEdit-${dark.id}").performClick()
        val draft = "Use dark mode after sunset"
        compose.onNodeWithTag("remMemoryEditText").performTextReplacement(draft)
        node("remMemorySave").performClick()
        compose.runOnIdle { error.value = "This memory changed elsewhere. Review the latest version." }
        compose.onNodeWithTag("remMemoryEditText").assertTextContains(draft)
        val newer = dark.copy(text = "Use the system theme", project = "Site", revision = 5, until = "${july4}T02:00:00Z")
        val zone = ZoneId.of("America/Los_Angeles")
        compose.runOnIdle { shown.value = view.copy(memories = listOf(newer), timezone = zone); error.value = null }
        node("remMemorySave").assertTextContains("Save draft")
        compose.onNodeWithTag("remMemoryEditText").assertTextContains(draft)
        compose.onNodeWithText(newer.text).assertIsDisplayed()
        compose.onNodeWithText("Site · Until Jul 3, ${july4.year} ($zone)").assertIsDisplayed()
        assertEquals(dark.revision, sent.single().params.getLong("expected_revision"))
        val root = (compose.onNodeWithTag("remMemories").fetchSemanticsNode().root as ViewRootForTest).view
        compose.runOnUiThread { root.context.getSystemService(InputMethodManager::class.java).hideSoftInputFromWindow(root.windowToken, 0) }
        compose.waitForIdle()
        Screenshots.take("rem-memory-save-conflict.png")
        node("remMemorySave").performClick()
        compose.waitForIdle()
        assertEquals(2, sent.size)
        assertEquals(newer.revision, sent.last().params.getLong("expected_revision"))
        assertEquals(draft, sent.last().params.getString("text"))
        compose.runOnIdle {
            shown.value = view.copy(memories = listOf(newer.copy(text = draft, revision = 6)))
            lastMemoryEdit.value = sent.last().request
        }
        compose.waitForIdle()
        compose.onNodeWithTag("remMemoryEditText").assertDoesNotExist()
        compose.onNodeWithText(draft).assertIsDisplayed()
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

    // End dates ---------------------------------------------------------------------------------------------------------

    private val july4 = LocalDate.of(LocalDate.now().year + 2, 7, 4)

    private fun withPhoneZone(zone: String, test: () -> Unit) {
        val original = TimeZone.getDefault()
        try {
            TimeZone.setDefault(TimeZone.getTimeZone(zone))
            test()
        } finally { TimeZone.setDefault(original) }
    }

    private fun saveJuly4(sent: MutableList<Sent>, memory: RemMemory) {
        shown.value = view.copy(memories = listOf(memory))
        show(sent)
        node("remMemoryEndDate-${memory.id}").performClick()
        compose.onNodeWithText("July 4,", substring = true).performClick()
        compose.onNodeWithText("Save").performClick()
        compose.waitForIdle()
        assertEquals("rem.memory.edit", sent.single().op)
        assertEquals(july4.toString(), sent.single().params.getString("until"))
        assertEquals(memory.revision, sent.single().params.getLong("expected_revision"))
    }

    private fun assertNoEndDateConflict() {
        compose.onNodeWithText("This memory changed elsewhere.", substring = true).assertDoesNotExist()
        compose.onNodeWithText("Use $july4").assertDoesNotExist()
    }

    @Test fun openPickerFollowsComputerZoneWhenCachedMemoryRefreshes() = withPhoneZone("America/New_York") {
        val sent = mutableListOf<Sent>()
        val memory = dark.copy(until = "${LocalDate.now().year + 1}-12-16T06:30:00Z")
        val cached = view.copy(memories = listOf(memory))
        shown.value = cached
        show(sent)
        node("remMemoryEndDate-${memory.id}").performClick()
        compose.onNodeWithText("December 16,", substring = true).assertIsSelected()
        val zone = ZoneId.of("America/Los_Angeles")
        compose.runOnIdle { shown.value = cached.copy(timezone = zone) }
        compose.onNodeWithText("Computer time · $zone").assertIsDisplayed()
        compose.onNodeWithText("December 15,", substring = true).assertIsSelected()
        Screenshots.take("rem-memory-refreshed-picker.png")
        compose.onNodeWithText("Save").performClick()
        compose.onNodeWithTag("remMemoryEndPicker").assertDoesNotExist()
        assertTrue(sent.isEmpty())
    }

    @Test fun todayInThePickerIsTheComputersDay() = withPhoneZone("Pacific/Kiritimati") {
        // The phone is always one calendar day ahead of Honolulu.
        val zone = ZoneId.of("Pacific/Honolulu")
        val today = LocalDate.now(zone)
        val sent = mutableListOf<Sent>()
        shown.value = view.copy(memories = listOf(dark), timezone = zone)
        show(sent)
        node("remMemoryEndDate-${dark.id}").performClick()
        val date = today.format(DateTimeFormatter.ofLocalizedDate(FormatStyle.MEDIUM))
        compose.onNodeWithText("Today is $date").assertIsDisplayed()
        compose.onNodeWithText("Today on the computer,", substring = true).assertIsEnabled()
        if (today.month == today.plusDays(1).month) {
            compose.onNodeWithText("on the phone only,", substring = true).assertIsEnabled()
        }
        Screenshots.take("rem-memory-today.png")
        compose.onNodeWithText("Today on the computer,", substring = true).performClick()
        compose.onNodeWithText("Save").performClick()
        compose.waitForIdle()
        assertEquals(today.toString(), sent.single().params.getString("until"))
    }

    @Test fun newYorkPhoneKeepsLosAngelesEndDateAndOriginalTime() = withPhoneZone("America/New_York") {
        val year = LocalDate.now().year + 1
        val until = "$year-12-16T06:30:00Z" // Dec 15 at 10:30 PM in Los Angeles.
        val item = """{"id":"trip","text":"In New York for work","until":"$until","revision":4}"""
        val zone = "America/Los_Angeles"
        shown.value = DesktopViews.parse("rem.memories", JSONObject("""{"timezone":"$zone","memories":[$item]}""")) as RemMemories
        val now = OffsetDateTime.now()
        val home = DesktopViews.parse("rem.home", JSONObject("""{"memories":true,"turn_state":"idle","messages":[
            {"id":"u","role":"user","created_at":"${now.minusMinutes(1)}","body":"I'm in New York for work through December 15."},
            {"id":"r","role":"rem","created_at":"$now","body":"I'll remember that for your trip.",
             "memory":{"timezone":"$zone","saved":[$item]}}]}""")) as RemHome
        val app = InstrumentationRegistry.getInstrumentation().targetContext.applicationContext as Application
        val client = compose.runOnUiThread { TestClients.make(app) }
        val chat = mutableStateOf(false)
        val sent = mutableListOf<Sent>()
        compose.setContent {
            RaticodeTheme(darkTheme = true) {
                Surface(Modifier.fillMaxSize()) {
                    Column(Modifier.safeDrawingPadding()) {
                        if (chat.value) {
                            RemHeader(home, null, {})
                            RemConversation(client, home, onTask = {}, onThread = {}, onSuggest = {})
                        } else {
                            Header("What Rem remembers", "1 saved", onBack = { chat.value = true })
                            RemMemoryContent(shown.value, false, null, "") { op, params ->
                                Sent(op, params).also { sent += it }.request
                            }
                        }
                    }
                }
            }
        }
        val label = "Dec 15, $year ($zone)"
        compose.onNodeWithTag("remMemoryEnd").assertTextEquals("Until $label")
        Screenshots.take("rem-memory-computer-day.png")
        node("remMemoryEndDate-trip").performClick()
        compose.onNodeWithText("Computer time · $zone").assertIsDisplayed()
        compose.onNodeWithText("December 15,", substring = true).assertIsSelected()
        Screenshots.take("rem-memory-computer-picker.png")
        compose.onNodeWithText("Save").performClick()
        compose.onNodeWithTag("remMemoryEndPicker").assertDoesNotExist()
        assertTrue(sent.isEmpty())
        compose.runOnIdle { chat.value = true }
        compose.onNodeWithText("Saved to memory until $label: “In New York for work”").assertIsDisplayed()
        Screenshots.take("rem-memory-computer-note.png")
    }

    @Test fun losAngelesPhonePicksANewDayInNewYork() = withPhoneZone("America/Los_Angeles") {
        val sent = mutableListOf<Sent>()
        val zone = ZoneId.of("America/New_York")
        val memory = dark.copy(until = "${july4}T00:30:00-04:00")
        shown.value = view.copy(memories = listOf(memory), timezone = zone)
        show(sent)
        compose.onNodeWithTag("remMemoryEnd").assertTextEquals("Until Jul 4, ${july4.year} ($zone)")
        node("remMemoryEndDate-${memory.id}").performClick()
        compose.onNodeWithText("July 4,", substring = true).assertIsSelected()
        compose.onNodeWithText("Save").performClick()
        compose.onNodeWithTag("remMemoryEndPicker").assertDoesNotExist()
        assertTrue(sent.isEmpty())
        node("remMemoryEndDate-${memory.id}").performClick()
        compose.onNodeWithText("July 5,", substring = true).performClick()
        compose.onNodeWithText("Save").performClick()
        compose.waitForIdle()
        assertEquals(july4.plusDays(1).toString(), sent.single().params.getString("until"))
        assertEquals(memory.revision, sent.single().params.getLong("expected_revision"))
    }

    @Test fun savedEndDateCanFallOnTheNextDayOnThePhone() = withPhoneZone("Europe/London") {
        val sent = mutableListOf<Sent>()
        saveJuly4(sent, dark.copy(until = "${july4.minusDays(1)}T12:00:00Z"))
        val saved = dark.copy(until = "${july4}T23:59:59-04:00", revision = 5)
        assertEquals(july4.plusDays(1), endLocalDay(saved.until))
        compose.runOnIdle {
            shown.value = view.copy(memories = listOf(saved))
            lastMemoryEdit.value = sent.single().request
        }
        compose.onNodeWithTag("remMemoryEnd").assertTextEquals("Until ${endDay(saved.until)}")
        assertNoEndDateConflict()
        Screenshots.take("rem-memory-end-next-day.png")
    }

    @Test fun unchangedEndDateSaveClearsBeforeALaterRefresh() = withPhoneZone("Europe/London") {
        val sent = mutableListOf<Sent>()
        val original = dark.copy(until = "${july4}T23:59:59-04:00")
        shown.value = view.copy(memories = listOf(original))
        show(sent)
        node("remMemoryEndDate-${original.id}").performClick()
        compose.onNodeWithText("Phone time").assertIsDisplayed()
        compose.onNodeWithText("Save").performClick()
        compose.onNodeWithTag("remMemoryEndPicker").assertDoesNotExist()
        assertTrue(sent.isEmpty())
        compose.waitForIdle()
        val newer = original.copy(text = "Use the system theme", until = "", revision = 5)
        compose.runOnIdle { shown.value = view.copy(memories = listOf(newer)) }
        compose.onNodeWithText(newer.text).assertIsDisplayed()
        assertNoEndDateConflict()
        Screenshots.take("rem-memory-end-refreshed.png")
    }

    @Test fun conflictingEndDateKeepsThePickedDayUntilItsOwnRetrySucceeds() = withPhoneZone("Europe/London") {
        val sent = mutableListOf<Sent>()
        saveJuly4(sent, dark.copy(until = "${july4.minusDays(1)}T12:00:00Z"))
        compose.runOnIdle { error.value = "This memory changed elsewhere. Review the latest version." }
        // A refresh with the same local day and an unrelated successful edit can't confirm our save.
        val sameDay = dark.copy(text = "Use the system theme", until = "${july4}T12:00:00Z", revision = 5)
        compose.runOnIdle {
            shown.value = view.copy(memories = listOf(sameDay))
            error.value = null
            lastMemoryEdit.value = "another-request"
        }
        compose.onNodeWithText("Use $july4").assertIsDisplayed()
        val newer = sameDay.copy(until = "${july4.plusDays(3)}T12:00:00Z", revision = 6)
        compose.runOnIdle { shown.value = view.copy(memories = listOf(newer)) }
        compose.onNodeWithText(newer.text).assertIsDisplayed()
        compose.onNodeWithText("Use $july4").assertIsDisplayed()
        Screenshots.take("rem-memory-end-conflict.png")
        compose.onNodeWithText("Use $july4").performClick()
        compose.waitForIdle()
        assertEquals(2, sent.size)
        assertEquals(july4.toString(), sent.last().params.getString("until"))
        assertEquals(newer.revision, sent.last().params.getLong("expected_revision"))
        compose.runOnIdle {
            shown.value = view.copy(memories = listOf(newer.copy(until = "${july4}T23:59:59-04:00", revision = 7)))
            lastMemoryEdit.value = sent.last().request
        }
        assertNoEndDateConflict()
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
        assertEquals(trip.revision, params.getLong("expected_revision"))
        assertTrue(params.has("until"))
        assertTrue(params.isNull("until"))
        assertFalse(params.has("text"))
    }

    // Add ---------------------------------------------------------------------------------------------------------------

    @Test fun addSendsTheTrimmedTextAndClearsTheDraft() {
        val sent = mutableListOf<Sent>()
        show(sent)
        node("remMemoryDraft").performTextInput("  Uses fish as the login shell  ")
        // The keyboard can move Add between locating the button and tapping its coordinates.
        node("remMemoryAdd").assertIsEnabled().performSemanticsAction(SemanticsActions.OnClick)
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
        showNote(reply(saved.copy(undone = true, undoResult = "complete")), sent)
        compose.onNodeWithText("Undone").assertIsDisplayed()
        compose.onNodeWithTag("remMemoryUndo").assertDoesNotExist()
        assertTrue(sent.isEmpty())
    }

    @Test fun undoShowsWhichMemoriesChangedLater() {
        val app = InstrumentationRegistry.getInstrumentation().targetContext.applicationContext as Application
        val client = compose.runOnUiThread { TestClients.make(app) }
        val now = OffsetDateTime.now()
        val home = DesktopViews.parse("rem.home", JSONObject("""{"memories":true,"turn_state":"idle","messages":[
            {"id":"u1","role":"user","created_at":"${now.minusMinutes(6)}","body":"Remember my favorite drinks."},
            {"id":"r1","role":"rem","created_at":"${now.minusMinutes(5)}","body":"I saved both drinks.",
             "memory":{"undone":true,"saved":[{"id":"a","text":"Coffee"},{"id":"e","text":"Tea"}]}},
            {"id":"u2","role":"user","created_at":"${now.minusMinutes(4)}","body":"I work in Oslo now."},
            {"id":"r2","role":"rem","created_at":"${now.minusMinutes(3)}","body":"I updated your work location.",
             "memory":{"undone":true,"undo_result":"none","updated":[{"id":"b","text":"Works in Oslo","skipped":"unverified"}]}},
            {"id":"u3","role":"user","created_at":"${now.minusMinutes(2)}","body":"Remember that the site builds on Fridays and I prefer short replies."},
            {"id":"r3","role":"rem","created_at":"$now","body":"I saved both.",
             "memory":{"undone":true,"undo_result":"partial","saved":[{"id":"c","text":"Site builds on Fridays","skipped":"edited"},{"id":"d","text":"Prefers short replies"}]}}
        ]}""")) as RemHome
        compose.setContent {
            RaticodeTheme(darkTheme = true) {
                Surface(Modifier.fillMaxSize()) {
                    Column(Modifier.safeDrawingPadding()) {
                        RemHeader(home, null, {})
                        RemConversation(client, home, onTask = {}, onThread = {}, onSuggest = {})
                    }
                }
            }
        }
        compose.onNodeWithText("Partly undone").assertIsDisplayed()
        compose.onNodeWithText("Kept later edit to “Site builds on Fridays”").assertIsDisplayed()
        compose.onNodeWithText("Removed “Prefers short replies”").assertIsDisplayed()
        compose.onNodeWithText("Nothing undone").assertIsDisplayed()
        compose.onNodeWithText("Kept “Works in Oslo” because Rem can’t verify later edits.").assertIsDisplayed()
        compose.onNodeWithText("Undo result unavailable").assertIsDisplayed()
        compose.onNodeWithText("“Coffee”").assertIsDisplayed()
        compose.onNodeWithText("Removed “Coffee”").assertDoesNotExist()
        compose.onNodeWithText("Undone").assertDoesNotExist()
        compose.onNodeWithTag("remMemoryUndo").assertDoesNotExist()
        Screenshots.take("rem-memory-undo-history.png")
    }
}
