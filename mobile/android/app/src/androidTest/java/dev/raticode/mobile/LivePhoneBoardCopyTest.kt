package dev.raticode.mobile

import android.app.Application
import androidx.activity.compose.setContent
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.test.platform.app.InstrumentationRegistry
import dev.raticode.mobile.live.*
import dev.raticode.mobile.ui.LiveScreen
import dev.raticode.mobile.ui.RaticodeTheme
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Rule
import org.junit.Test
import java.io.File

/**
 * The board on this phone once paired, against `live-device-fixture.py --workspace --remote --desktop --tickets`: its
 * tickets show beside the computer's on the board's "On this phone" tab, and one copies to the computer's real board
 * through the usual new-ticket form, keeping the phone's ticket. Pass the invitation as `ticketsInvitationFile`.
 */
class LivePhoneBoardCopyTest {
    @get:Rule val compose = createAndroidComposeRule<MainActivity>()

    @Test fun aTicketOnThisPhoneCopiesToTheComputersBoard() {
        val path = InstrumentationRegistry.getArguments().getString("ticketsInvitationFile")
        assumeTrue("Requires disposable fixture with --workspace --remote --desktop --tickets", path != null)
        val app = InstrumentationRegistry.getInstrumentation().targetContext.applicationContext as Application
        DeviceStore(app).reset()
        PhoneBoardStore.update(app) { PhoneBoard.add(emptyList(), "phone-1", "Water the plants", "Every morning", "high", "todo", 1) }
        lateinit var client: LiveClient
        compose.runOnUiThread {
            client = TestClients.make(app)
            compose.activity.setContent { RaticodeTheme { LiveScreen(liveClient = client, startPage = "Kanban") } }
            client.preview(File(path!!).readText()); client.pair()
        }
        try {
            compose.waitUntil(30000) { client.connected && client.desktopControl && client.kanban == true }
            compose.waitUntil(20000) { client.desktopViews[Kanban.BOARD] is KanbanBoard }
            compose.onNodeWithTag("kanbanTab-phone").performClick()
            compose.onNodeWithTag("phoneColumn-todo").performClick()
            compose.onNodeWithText("Water the plants").assertIsDisplayed()
            compose.onNodeWithTag("kanbanNew").assertDoesNotExist()
            // The phone's tab counts its own tickets, not the computer's.
            compose.onNodeWithText("On this phone · 1 ticket").assertIsDisplayed()
            Screenshots.take("paired-board-phone-before.png")
            compose.onNodeWithText("Water the plants").performClick()
            compose.onNodeWithTag("phoneTicketCopy").performScrollTo()
            Screenshots.take("paired-phone-ticket.png")
            compose.onNodeWithTag("phoneTicketCopy").performClick()

            // The usual new-ticket form, filled in from the phone's ticket; a To do ticket starts in To do there too.
            compose.onNodeWithText("Copy to your computer").assertIsDisplayed()
            compose.onNodeWithTag("kanbanTitle").assertTextContains("Water the plants")
            compose.onNodeWithTag("kanbanStartTodo").assertIsSelected()
            Screenshots.take("paired-board-copy.png")
            compose.onNodeWithTag("kanbanCreate").performClick()

            compose.waitUntil(20000) {
                (client.desktopViews[Kanban.BOARD] as? KanbanBoard)?.tickets?.any { it.title == "Water the plants" } == true
            }
            val copy = (client.desktopViews[Kanban.BOARD] as KanbanBoard).tickets.single { it.title == "Water the plants" }
            assertEquals("todo", copy.status)
            assertEquals("high", copy.priority)
            assertEquals("Every morning", copy.description)
            // The phone keeps its own ticket and marks it copied once the computer's answer says it made the ticket.
            compose.waitUntil(10000) { PhoneBoardStore.tickets.single().copiedAt > 0 && client.phoneCopies.isEmpty() }
            compose.onNodeWithTag("kanbanTab-phone").performClick()
            compose.onNodeWithTag("phoneColumn-todo").performClick()
            compose.waitUntil(5000) { runCatching { compose.onNodeWithText("Water the plants").assertIsDisplayed() }.isSuccess }
            Screenshots.take("paired-board-phone-tab.png")
            compose.onNodeWithTag("phoneTicketCopied", useUnmergedTree = true).assertIsDisplayed()
        } finally {
            PhoneBoardStore.update(app) { emptyList() }
            DeviceStore(app).reset()
        }
    }

    /** A copy the computer refuses leaves the phone's ticket unmarked and says why, like any refused board action. */
    @Test fun aRefusedCopyLeavesThePhoneTicketUnmarked() {
        val path = InstrumentationRegistry.getArguments().getString("ticketsInvitationFile")
        assumeTrue("Requires disposable fixture with --workspace --remote --desktop --tickets", path != null)
        val app = InstrumentationRegistry.getInstrumentation().targetContext.applicationContext as Application
        DeviceStore(app).reset()
        PhoneBoardStore.update(app) { PhoneBoard.add(emptyList(), "phone-2", "Sweep the porch", "", "medium", "backlog", 1) }
        lateinit var client: LiveClient
        compose.runOnUiThread {
            client = TestClients.make(app)
            compose.activity.setContent { RaticodeTheme { LiveScreen(liveClient = client, startPage = "Kanban") } }
            client.preview(File(path!!).readText()); client.pair()
        }
        try {
            compose.waitUntil(30000) { client.connected && client.desktopControl && client.kanban == true }
            compose.waitUntil(20000) { client.desktopViews[Kanban.BOARD] is KanbanBoard }
            compose.onNodeWithTag("kanbanTab-phone").performClick()
            compose.onNodeWithText("Sweep the porch").assertIsDisplayed()
            // A kind of work the computer doesn't know: its board refuses to make the ticket.
            compose.runOnUiThread { client.copyPhoneTicket("phone-2", Kanban.createParams("Sweep the porch", "", "medium", "backlog", Kanban.UNASSIGNED, "no-such-kind")) }
            compose.waitUntil(20000) { client.requestError != null && client.phoneCopies.isEmpty() }
            assertEquals(0L, PhoneBoardStore.tickets.single().copiedAt)
            assertTrue((client.desktopViews[Kanban.BOARD] as KanbanBoard).tickets.none { it.title == "Sweep the porch" })
            compose.onNodeWithText("Desktop request").assertIsDisplayed()
            Screenshots.take("paired-board-copy-refused.png")
            // The refusal is the dialog's to tell; the computer's board wasn't refreshed badly, so it doesn't say it was.
            assertEquals(null, client.desktopErrors[Kanban.BOARD])
            compose.onNodeWithText("OK").performClick()
            compose.onNodeWithTag("phoneTicketCopied", useUnmergedTree = true).assertDoesNotExist()
            compose.onNodeWithTag("kanbanTab-board").performClick()
            compose.onNodeWithTag("kanbanStale").assertDoesNotExist()
            Screenshots.take("paired-board-after-refusal.png")
        } finally {
            PhoneBoardStore.update(app) { emptyList() }
            DeviceStore(app).reset()
        }
    }
}
