package dev.raticode.mobile

import android.app.Application
import android.net.Uri
import androidx.activity.compose.setContent
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.test.platform.app.InstrumentationRegistry
import dev.raticode.mobile.live.DeviceStore
import dev.raticode.mobile.live.LiveClient
import dev.raticode.mobile.live.PhoneBoardStore
import dev.raticode.mobile.live.PhoneEntry
import dev.raticode.mobile.live.PhoneFileSource
import dev.raticode.mobile.live.PhoneFolder
import dev.raticode.mobile.live.FileViewer
import dev.raticode.mobile.open.OpenedFile
import dev.raticode.mobile.ui.FileExplorerPage
import dev.raticode.mobile.ui.PhoneBoardContent
import dev.raticode.mobile.ui.PhoneTicketPage
import androidx.compose.runtime.getValue
import androidx.compose.runtime.setValue
import dev.raticode.mobile.ui.LiveScreen
import dev.raticode.mobile.ui.RaticodeTheme
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.safeDrawingPadding
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Before
import org.junit.Rule
import org.junit.Test

/**
 * A phone that was never paired: the bar and More stay, the browser, the board on this phone, folders on this phone and
 * the voice page open and work, and every page that needs the computer says why, with the pairing controls under it.
 */
class UnpairedPhoneTest {
    @get:Rule val compose = createAndroidComposeRule<MainActivity>()
    private val app = InstrumentationRegistry.getInstrumentation().targetContext.applicationContext as Application
    private lateinit var client: LiveClient
    private val bar = hasAnyAncestor(hasTestTag("desktopNavigation"))

    @Before fun freshPhone() {
        DeviceStore(app).reset()
        PhoneBoardStore.update(app) { emptyList() }
    }

    @After fun clearBoard() { PhoneBoardStore.update(app) { emptyList() } }

    private fun openApp() {
        compose.runOnUiThread {
            client = TestClients.make(app)
            compose.activity.setContent { RaticodeTheme { LiveScreen(liveClient = client) } }
        }
        compose.waitUntil(10000) { client.loaded }
        assertFalse(client.paired)
    }

    private fun more(page: String) {
        compose.onNode(hasContentDescription("More") and bar).performClick()
        compose.onNodeWithTag("moreList").performScrollToNode(hasText(page))
        compose.onNodeWithText(page).performClick()
    }

    @Test fun aNewPhoneKeepsItsBarAndExplainsWhatNeedsTheComputer() {
        openApp()
        compose.onNode(hasContentDescription("Rem") and bar).assertIsSelected()
        compose.onNodeWithTag("pairingReason").assertTextContains("Rem runs on your computer", substring = true)
        compose.onNodeWithText("Scan desktop QR").performScrollTo().assertIsDisplayed()
        compose.onNodeWithTag("onPhone-Kanban").performScrollTo().assertIsDisplayed()
        // Never paired, so it says so rather than "Disconnected".
        compose.onNodeWithText("Not paired").assertIsDisplayed()
        compose.onNodeWithText("Disconnected").assertDoesNotExist()
        Screenshots.take("unpaired-rem.png")
        compose.onNode(hasContentDescription("Threads") and bar).performClick()
        compose.onNodeWithTag("pairingReason").assertTextContains("Threads are conversations on your computer", substring = true)
        Screenshots.take("unpaired-threads.png")

        // A desktop page reached from More says why it needs the computer, and offers pairing right there.
        compose.onNode(hasContentDescription("More") and bar).performClick()
        compose.onNodeWithText("Not paired").assertIsDisplayed()
        Screenshots.take("unpaired-more-top.png")
        more("Workflows")
        compose.onNodeWithTag("pairingReason").assertTextContains("Workflows run on your computer", substring = true)
        Screenshots.take("unpaired-workflows.png")
        compose.onNodeWithText("Scan desktop QR").performScrollTo().assertIsDisplayed()
        compose.onNodeWithTag("moreBack").performClick()
        compose.onNodeWithText("Not paired").assertIsDisplayed()
        compose.onNodeWithTag("moreList").performScrollToNode(hasText("Pair with your computer"))
        Screenshots.take("unpaired-more.png")
        compose.onNodeWithText("Pair with your computer").performClick()
        compose.onNodeWithText("Scan desktop QR").performScrollTo().assertIsDisplayed()
        compose.onNodeWithText("Paste invitation").performScrollTo().assertIsDisplayed()
        compose.onNodeWithTag("pairingReason").assertDoesNotExist()
        Screenshots.take("unpaired-pair.png")
    }

    /** The phone's own pages in More open before pairing, as they did once paired. */
    @Test fun thePhonesOwnPagesInMoreOpenWithoutAComputer() {
        openApp()
        compose.onNode(hasContentDescription("More") and bar).performClick()
        compose.onNodeWithTag("moreList").performScrollToNode(hasText("Privacy policy"))
        compose.onNodeWithText("Pair this phone to use Rem and the rest", substring = true).performScrollTo().assertIsDisplayed()
        Screenshots.take("unpaired-more-bottom.png")
        for ((row, shot) in listOf("People Rem can reach" to "unpaired-people.png", "Bottom bar" to "unpaired-navbar.png",
            "Open with Raticode" to "unpaired-open-with.png", "App lock" to "unpaired-app-lock.png")) {
            more(row)
            compose.onNodeWithTag("pairingPage").assertDoesNotExist()
            Screenshots.take(shot)
            compose.activity.runOnUiThread { compose.activity.onBackPressedDispatcher.onBackPressed() }
            compose.waitUntil(5000) { compose.onAllNodesWithTag("moreList").fetchSemanticsNodes().isNotEmpty() }
        }
    }

    @Test fun theBoardOnThisPhoneWorksWithoutAComputer() {
        openApp()
        compose.onNodeWithTag("onPhone-Kanban").performScrollTo().performClick()
        compose.onNodeWithTag("phoneBoardPage").assertIsDisplayed()
        compose.onAllNodesWithTag("phoneBoardEmpty").onFirst().assertIsDisplayed()
        compose.onNodeWithText("On this phone · 0 tickets").assertIsDisplayed()
        // The new-ticket chip lines up with the column chips beside it.
        val chip = compose.onNodeWithTag("phoneBoardNew").fetchSemanticsNode().boundsInRoot
        val column = compose.onNodeWithTag("phoneColumn-backlog").fetchSemanticsNode().boundsInRoot
        assertEquals(column.height, chip.height, 1f)
        assertEquals(column.center.y, chip.center.y, 1f)
        Screenshots.take("unpaired-board-empty.png")
        compose.onNodeWithTag("phoneBoardNew").performClick()
        compose.onNodeWithTag("phoneTicketTitle").performTextInput("Plan the garden")
        compose.onNodeWithTag("phoneTicketBody").performTextInput("Tomatoes by the fence")
        compose.onNodeWithText("High").performClick()
        hideKeyboard()
        Screenshots.take("unpaired-board-new.png")
        compose.onNodeWithTag("phoneTicketSave").performClick()
        compose.onNodeWithText("Plan the garden").assertIsDisplayed()
        compose.onNodeWithTag("phoneColumn-backlog").assertTextContains("Backlog 1")
        assertEquals("high", PhoneBoardStore.tickets.single().priority)

        compose.onNodeWithTag("phoneTicket").performTouchInput { longClick() }
        compose.waitUntil(5000) { compose.onAllNodesWithTag("phoneMove-running").fetchSemanticsNodes().isNotEmpty() }
        Screenshots.take("unpaired-board-move.png")
        compose.onNodeWithTag("phoneMove-running").performClick()
        compose.waitUntil(5000) { PhoneBoardStore.tickets.single().column == "running" }
        compose.onNodeWithTag("phoneColumn-running").performClick()
        compose.onNodeWithText("Plan the garden").assertIsDisplayed()
        Screenshots.take("unpaired-board.png")

        // A ticket's page edits it; the copy to the computer isn't offered before pairing.
        compose.onNodeWithText("Plan the garden").performClick()
        compose.onNodeWithTag("phoneTicketCopy").assertDoesNotExist()
        Screenshots.take("unpaired-board-ticket.png")
        compose.onNodeWithTag("phoneTicketTitle").performTextClearance()
        compose.onNodeWithTag("phoneTicketTitle").performTextInput("Plant the garden")
        compose.onNodeWithTag("phoneTicketSave").performClick()
        compose.onNodeWithText("Plant the garden").assertIsDisplayed()

        // Saved on the phone: a new screen over the same store still has it.
        compose.runOnUiThread { compose.activity.setContent { RaticodeTheme { LiveScreen(liveClient = client) } } }
        compose.onNodeWithTag("onPhone-Kanban").performScrollTo().performClick()
        compose.onNodeWithTag("phoneColumn-running").performClick()
        compose.onNodeWithText("Plant the garden").assertIsDisplayed()
        compose.onNodeWithText("Plant the garden").performClick()
        compose.onNodeWithTag("phoneTicketDelete").performScrollTo().performClick()
        compose.waitUntil(5000) { compose.onAllNodesWithText("Delete this ticket?").fetchSemanticsNodes().isNotEmpty() }
        Screenshots.take("unpaired-board-delete.png")
        compose.onNodeWithText("Delete", substring = false).performClick()
        compose.waitUntil(5000) { PhoneBoardStore.tickets.isEmpty() }
    }

    @Test fun theBrowserFilesAndVoiceOpenWithoutAComputer() {
        openApp()
        compose.onNodeWithTag("onPhone-Browser").performScrollTo().performClick()
        compose.waitUntil(10000) { compose.onAllNodesWithTag("browserContent").fetchSemanticsNodes().isNotEmpty() }
        compose.onNodeWithTag("pairingPage").assertDoesNotExist()
        Screenshots.take("unpaired-browser.png")
        compose.onNodeWithContentDescription("Back to More").performClick()
        // The address field's keyboard can outlast the page; the bar shows once it's down.
        compose.runOnUiThread {
            val window = compose.activity.window
            (compose.activity.getSystemService(android.content.Context.INPUT_METHOD_SERVICE) as android.view.inputmethod.InputMethodManager)
                .hideSoftInputFromWindow(window.decorView.windowToken, 0)
        }
        compose.waitUntil(5000) { compose.onAllNodes(hasContentDescription("More") and bar).fetchSemanticsNodes().isNotEmpty() }

        more("Files")
        compose.onNodeWithTag("phoneFiles").assertIsDisplayed()
        compose.onNodeWithTag("filesPlace-phone").assertIsSelected()
        compose.onNodeWithTag("phoneFolderAdd").assertIsDisplayed()
        Screenshots.take("unpaired-files-root.png")
        compose.onNodeWithTag("filesPlace-computer").performClick()
        compose.onNodeWithTag("explorerPair").assertIsDisplayed()
        compose.onNodeWithContentDescription("Refresh").assertDoesNotExist()
        Screenshots.take("unpaired-files-computer.png")
        compose.onNodeWithText("Pair with your computer").performClick()
        compose.onNodeWithText("Scan desktop QR").performScrollTo().assertIsDisplayed()
        // The pairing page has a back arrow to where the user came from.
        compose.onNodeWithTag("moreBack").performClick()

        more("Voice assistant")
        compose.onNodeWithTag("voiceUnpaired").assertIsDisplayed()
        Screenshots.take("unpaired-voice.png")
        compose.onNodeWithTag("pairingPage").assertDoesNotExist()
    }

    @Test fun aFolderOnThisPhoneOpensItsFiles() {
        val source = FakeFolders()
        compose.runOnUiThread {
            client = TestClients.make(app)
            // Hosted as the app hosts it: on the app's background, clear of the system bars.
            compose.activity.setContent { RaticodeTheme {
                androidx.compose.material3.Surface(androidx.compose.ui.Modifier.fillMaxSize()) {
                    androidx.compose.foundation.layout.Box(androidx.compose.ui.Modifier.safeDrawingPadding()) { FileExplorerPage(client, onBack = null, phoneFiles = source) }
                }
            } }
        }
        compose.waitUntil(10000) { client.loaded }
        compose.waitUntil(5000) { compose.onAllNodesWithTag("phoneFolder:Notes").fetchSemanticsNodes().isNotEmpty() }
        Screenshots.take("unpaired-files-folders.png")
        compose.onNodeWithTag("phoneFolder:Notes").performClick()
        compose.waitUntil(5000) { compose.onAllNodesWithTag("phoneEntries").fetchSemanticsNodes().isNotEmpty() }
        // Folders first, then files.
        val rows = compose.onAllNodes(hasTestTagStartingWith("phoneEntry:")).fetchSemanticsNodes()
            .map { it.config[androidx.compose.ui.semantics.SemanticsProperties.TestTag] }
        assertEquals(listOf("phoneEntry:Recipes", "phoneEntry:garden.md", "phoneEntry:list.txt"), rows)
        compose.onNodeWithTag("phoneEntry:Recipes").performClick()
        compose.waitUntil(5000) { compose.onAllNodesWithTag("phoneEntry:soup.txt").fetchSemanticsNodes().isNotEmpty() }
        compose.onNodeWithTag("phoneCrumbs").assertIsDisplayed()
        Screenshots.take("unpaired-files-subfolder.png")
        compose.activity.runOnUiThread { compose.activity.onBackPressedDispatcher.onBackPressed() }
        compose.waitUntil(5000) { compose.onAllNodesWithTag("phoneEntry:garden.md").fetchSemanticsNodes().isNotEmpty() }
        Screenshots.take("unpaired-files.png")
        compose.onNodeWithTag("phoneEntry:garden.md").performClick()
        compose.waitUntil(5000) { compose.onAllNodesWithText("Raised beds", substring = true).fetchSemanticsNodes().isNotEmpty() }
        compose.onNodeWithText("Notes · On this phone", substring = true).assertExists()
        Screenshots.take("unpaired-file-view.png")
        compose.activity.runOnUiThread { compose.activity.onBackPressedDispatcher.onBackPressed() }
        compose.waitUntil(5000) { compose.onAllNodesWithTag("phoneEntries").fetchSemanticsNodes().isNotEmpty() }
        // Removing a folder gives it up; the list says so.
        compose.activity.runOnUiThread { compose.activity.onBackPressedDispatcher.onBackPressed() }
        compose.onNodeWithContentDescription("Remove Notes from Files").performClick()
        compose.onNodeWithText("Remove", substring = false).performClick()
        compose.waitUntil(5000) { compose.onAllNodesWithTag("phoneFoldersEmpty").fetchSemanticsNodes().isNotEmpty() }
        Screenshots.take("unpaired-files-removed.png")
        assertEquals(listOf("Notes"), source.removed)
    }

    /** A copy the computer hasn't answered yet says so on its card, and the ticket's page holds back a second copy. */
    @Test fun aCopyOnItsWayShowsOnItsCard() {
        PhoneBoardStore.update(app) { dev.raticode.mobile.live.PhoneBoard.add(emptyList(), "phone-3", "Water the plants", "Every morning", "high", "backlog", 1) }
        var opened by androidx.compose.runtime.mutableStateOf<String?>(null)
        compose.runOnUiThread {
            compose.activity.setContent { RaticodeTheme {
                androidx.compose.material3.Surface(androidx.compose.ui.Modifier.fillMaxSize()) {
                    androidx.compose.foundation.layout.Column(androidx.compose.ui.Modifier.safeDrawingPadding()) {
                        val shown = opened
                        if (shown != null) PhoneTicketPage(shown, onCopy = {}, copying = setOf("phone-3")) { opened = null }
                        else PhoneBoardContent(0, {}, onOpen = { opened = it }, copying = setOf("phone-3"))
                    }
                }
            } }
        }
        compose.waitUntil(5000) { compose.onAllNodesWithTag("phoneTicketCopying", useUnmergedTree = true).fetchSemanticsNodes().isNotEmpty() }
        compose.onNodeWithTag("phoneTicketCopying", useUnmergedTree = true).assertIsDisplayed()
        Screenshots.take("paired-board-copying.png")
        compose.onNodeWithText("Water the plants").performClick()
        compose.onNodeWithTag("phoneTicketCopy").assertDoesNotExist()
    }

    private fun hideKeyboard() {
        compose.runOnUiThread {
            (compose.activity.getSystemService(android.content.Context.INPUT_METHOD_SERVICE) as android.view.inputmethod.InputMethodManager)
                .hideSoftInputFromWindow(compose.activity.window.decorView.windowToken, 0)
        }
        compose.waitForIdle()
    }

    private fun hasTestTagStartingWith(prefix: String) = SemanticsMatcher("test tag starts with $prefix") {
        androidx.compose.ui.semantics.SemanticsProperties.TestTag in it.config &&
            it.config[androidx.compose.ui.semantics.SemanticsProperties.TestTag].startsWith(prefix)
    }

    /** One folder the user "added", with a sub folder and two files, read from memory instead of Android's picker. */
    private class FakeFolders : PhoneFileSource {
        val removed = mutableListOf<String>()
        private var folders = listOf(PhoneFolder("content://test/tree/notes", "Notes"))
        private val dir = "vnd.android.document/directory"
        private val texts = mapOf("garden.md" to "# Garden\n\nRaised beds by the fence.", "list.txt" to "milk", "soup.txt" to "leeks")
        override fun folders() = folders
        override fun add(tree: Uri): PhoneFolder? = null
        override fun remove(folder: PhoneFolder) { removed += folder.name; folders = folders - folder }
        override fun list(folder: PhoneFolder, document: String?) = when (document) {
            null -> listOf(PhoneEntry("list.txt", "list.txt", "text/plain", 4, 0), PhoneEntry("garden.md", "garden.md", "text/markdown", 30, 0),
                PhoneEntry("recipes", "Recipes", dir, null, 0))
            "recipes" -> listOf(PhoneEntry("soup.txt", "soup.txt", "text/plain", 5, 0))
            else -> emptyList()
        }
        override fun uri(folder: PhoneFolder, entry: PhoneEntry): Uri = Uri.parse("content://test/document/${entry.id}")
        override suspend fun open(folder: PhoneFolder, entry: PhoneEntry): OpenedFile =
            OpenedFile.Ready(entry.name, if (entry.name.endsWith(".md")) FileViewer.MARKDOWN else FileViewer.TEXT, texts.getValue(entry.name).toByteArray())
    }
}
