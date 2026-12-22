package dev.raticode.mobile

import android.graphics.Bitmap
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.layout.size
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.asAndroidBitmap
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.unit.dp
import androidx.test.platform.app.InstrumentationRegistry
import dev.raticode.mobile.live.RemConversationThread
import dev.raticode.mobile.live.RemConversations
import dev.raticode.mobile.live.RemPerson
import dev.raticode.mobile.live.Rems
import dev.raticode.mobile.ui.ConversationList
import dev.raticode.mobile.ui.Header
import dev.raticode.mobile.ui.MineChip
import dev.raticode.mobile.ui.RaticodeTheme
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import java.io.File
import java.time.OffsetDateTime

/**
 * The Conversations screen lists your unread threads in For you, above Unread, and each section's header closes and opens
 * it, as the desktop's Conversations pane does.
 */
class RemConversationsUiTest {
    @get:Rule val compose = createComposeRule()

    private val app get() = InstrumentationRegistry.getInstrumentation().targetContext

    /** Saves the list (or the node tagged [tag]) as evidence where `adb pull` reaches it. */
    private fun shot(name: String, tag: String = "remConversations") {
        compose.waitForIdle()
        val bitmap = compose.onNodeWithTag(tag).captureToImage().asAndroidBitmap()
        val file = File(app.getExternalFilesDir(null), "rem-conversations-$name.png")
        file.outputStream().use { bitmap.compress(Bitmap.CompressFormat.PNG, 100, it) }
        InstrumentationRegistry.getInstrumentation().uiAutomation
            .executeShellCommand("cp ${file.absolutePath} /data/local/tmp/raticode-rem-conversations-$name.png").close()
    }

    @Test fun disconnectingDuringRenameKeepsTheDraftWithoutSendingIt() {
        val thread = RemConversationThread("login", "Fix the login", startedBy = "user", rems = listOf("rem"))
        var connected by mutableStateOf(true)
        val changes = mutableListOf<org.json.JSONObject>()
        compose.setContent {
            RaticodeTheme {
                Surface(Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.background) {
                    Column(Modifier.safeDrawingPadding()) {
                        Header("Conversations", onBack = {}, backLabel = "Back to chat")
                        ConversationList(listOf(thread), listOf(Rems.DEFAULT), emptyMap(), connected, emptySet(),
                            onToggle = {}, onOpen = {}, onChange = {}, onMarkAllRead = {},
                            onRename = { original, title -> changes.add(RemConversations.change(original, title = title)); null })
                    }
                }
            }
        }
        compose.onNodeWithContentDescription("Options for ${thread.title}").performClick()
        compose.onNodeWithText("Rename").performClick()
        val name = compose.onNodeWithTag("remConversationName")
        val save = compose.onNodeWithText("Save")
        name.performTextReplacement("Safari login")
        save.assertIsEnabled()
        compose.runOnIdle { connected = false }
        save.assertIsNotEnabled().performTouchInput { click() }
        name.assertTextContains("Safari login")
        compose.onNodeWithText("Cancel").assertIsEnabled()
        Screenshots.take("rem-rename-disconnected.png")
        compose.runOnIdle { connected = true }
        save.assertIsEnabled()
        assertEquals(0, changes.size)
        save.performClick()
        assertEquals(thread.id, changes.single().getString("root_id"))
        assertEquals("Safari login", changes.single().getString("title"))
    }

    @Test fun yourUnreadThreadsListInForYouAndEachHeaderClosesAndOpensItsSection() {
        val now = OffsetDateTime.now().toString()
        val rems = listOf(Rems.DEFAULT, RemPerson("cody", "Cody", "teal"))
        val threads = listOf(
            RemConversationThread("mine", "Fix the login on Safari", unread = true, forYou = true, running = true, replies = 3, updatedAt = now,
                startedBy = "user", rems = listOf("rem", "cody")),
            RemConversationThread("replied", "Release plan for Friday", unread = true, forYou = true, replies = 2, updatedAt = now,
                startedBy = "cody", rems = listOf("cody")),
            RemConversationThread("rems", "Self-work audit of the sync engine", unread = true, replies = 0, updatedAt = now, startedBy = "rem",
                rems = listOf("rem")),
            RemConversationThread("pin", "Flaky test in CI", pinned = true, replies = 4, updatedAt = now, startedBy = "cody", rems = listOf("cody")),
            RemConversationThread("old", "Old question about pace limits", replies = 1, updatedAt = now, startedBy = "user", rems = listOf("rem")),
        )
        var collapsed by mutableStateOf(emptySet<String>())
        var dark by mutableStateOf(false)
        val read = mutableListOf<String>()
        compose.setContent {
            RaticodeTheme(darkTheme = dark) {
                Surface(Modifier.size(400.dp, 720.dp), color = MaterialTheme.colorScheme.background) {
                    ConversationList(threads, rems, emptyMap(), canChange = true, collapsed = collapsed,
                        onToggle = { collapsed = RemConversations.toggle(collapsed, it) }, onOpen = {},
                        onChange = {}, onRename = { _, _ -> null }, onMarkAllRead = { threads -> read.addAll(threads.map { it.id }) })
                }
            }
        }
        fun rows() = compose.onAllNodes(hasTestTagStartingWith("conversation-")).fetchSemanticsNodes()
            .map { it.config[SemanticsProperties.TestTag].removePrefix("conversation-") }
        // For you sits between Pinned and Unread with your two unread threads; the one you never wrote in stays in Unread.
        assertEquals(listOf("pin", "mine", "replied", "rems", "old"), rows())
        compose.onNodeWithTag("group-for you").assertContentDescriptionEquals("For you, 2 threads")
        compose.onNodeWithTag("group-for you").assert(SemanticsMatcher.expectValue(SemanticsProperties.StateDescription, "Expanded"))
        shot("expanded-light")
        // Tapping each header closes its section; the headers, counts and Mark all read stay.
        for (name in listOf("pinned", "for you", "unread", "read")) compose.onNodeWithTag("group-$name").performClick()
        compose.waitForIdle()
        assertEquals(setOf("pinned", "for-you", "unread", "read"), collapsed)
        assertEquals(emptyList<String>(), rows())
        compose.onNodeWithTag("group-for you").assert(SemanticsMatcher.expectValue(SemanticsProperties.StateDescription, "Collapsed"))
        compose.onNodeWithText("Mark all read").assertIsDisplayed()
        shot("collapsed-light")
        dark = true
        shot("collapsed-dark")
        // Tapping again opens it.
        compose.onNodeWithTag("group-for you").performClick()
        compose.onNodeWithTag("group-read").performClick()
        compose.waitForIdle()
        assertEquals(listOf("mine", "replied", "old"), rows())
        shot("partly-collapsed-dark")
        compose.onNodeWithTag("group-pinned").performClick()
        compose.onNodeWithTag("group-unread").performClick()
        compose.waitForIdle()
        assertEquals(listOf("pin", "mine", "replied", "rems", "old"), rows())
        shot("expanded-dark")
        // Mark all read, on For you's header, clears For you and Unread together.
        compose.onNodeWithContentDescription("Mark all 3 unread conversation threads as read").performClick()
        assertEquals(listOf("mine", "replied", "rems"), read)
    }

    @Test fun mineListsEveryThreadYouStartedOrRepliedInReadOrNotAndWorksWithThePickedRemAndClosedSections() {
        val now = OffsetDateTime.now().toString()
        val rems = listOf(Rems.DEFAULT, RemPerson("cody", "Cody", "teal"))
        val threads = listOf(
            RemConversationThread("asked", "Fix the login on Safari", unread = true, forYou = true, involved = true, replies = 3, updatedAt = now,
                startedBy = "user", rems = listOf("rem")),
            RemConversationThread("rems", "Self-work audit of the sync engine", unread = true, involved = false, replies = 0, updatedAt = now,
                startedBy = "rem", rems = listOf("rem")),
            RemConversationThread("read-mine", "Release plan for Friday", involved = true, replies = 2, updatedAt = now, startedBy = "cody",
                rems = listOf("cody", "rem")),
            RemConversationThread("read-rems", "Nightly report", involved = false, replies = 1, updatedAt = now, startedBy = "cody", rems = listOf("cody")),
            RemConversationThread("pin", "Flaky test in CI", pinned = true, involved = true, replies = 4, updatedAt = now, startedBy = "user", rems = listOf("rem")),
        )
        var shown by mutableStateOf(threads)
        var mine by mutableStateOf(false)
        var remId by mutableStateOf<String?>(null)
        var collapsed by mutableStateOf(emptySet<String>())
        var dark by mutableStateOf(false)
        compose.setContent {
            RaticodeTheme(darkTheme = dark) {
                Surface(Modifier.size(400.dp, 720.dp).testTag("conversationsScreen"), color = MaterialTheme.colorScheme.background) {
                    Column {
                        Header("Conversations", onBack = {}, backLabel = "Back to chat") { MineChip(mine) { mine = it } }
                        ConversationList(shown, rems, emptyMap(), canChange = true, collapsed = collapsed,
                            onToggle = { collapsed = RemConversations.toggle(collapsed, it) }, onOpen = {}, onChange = {}, onRename = { _, _ -> null }, onMarkAllRead = {},
                            mine = mine, remId = remId, onShowAll = { mine = false })
                    }
                }
            }
        }
        fun rows() = compose.onAllNodes(hasTestTagStartingWith("conversation-")).fetchSemanticsNodes()
            .map { it.config[SemanticsProperties.TestTag].removePrefix("conversation-") }
        val chip = compose.onNodeWithTag("conversationsMine")
        // A toggle named for what it lists, off to begin with.
        chip.assertContentDescriptionEquals("Mine: only conversation threads you started or replied in").assertIsNotSelected().assertHasClickAction()
        assertEquals(listOf("pin", "asked", "rems", "read-mine", "read-rems"), rows())
        shot("mine-off-light", "conversationsScreen")
        // On: only yours, read ones still in Read, and the sections keep their order.
        chip.performClick()
        compose.waitForIdle()
        chip.assertIsSelected()
        assertEquals(listOf("pin", "asked", "read-mine"), rows())
        compose.onNodeWithTag("group-read").assertContentDescriptionEquals("Read, 1 thread")
        compose.onNodeWithContentDescription("Mark all 1 unread conversation thread as read").assertIsDisplayed()
        shot("mine-on-light", "conversationsScreen")
        dark = true
        shot("mine-on-dark", "conversationsScreen")
        // A closed section stays closed with Mine on and off.
        compose.onNodeWithTag("group-read").performClick()
        compose.waitForIdle()
        assertEquals(listOf("pin", "asked"), rows())
        chip.performClick()
        compose.waitForIdle()
        assertEquals(setOf("read"), collapsed)
        assertEquals(listOf("pin", "asked", "rems"), rows())
        compose.onNodeWithTag("group-read").performClick()
        // The Rem picked in the chat narrows the list to its threads; Mine narrows them further.
        remId = "cody"
        compose.waitForIdle()
        assertEquals(listOf("read-mine", "read-rems"), rows())
        chip.performClick()
        compose.waitForIdle()
        assertEquals(listOf("read-mine"), rows())
        // None of yours: it says so and offers every thread, which turns Mine off.
        remId = null
        shown = threads.map { it.copy(involved = false, forYou = false) }
        dark = false
        compose.waitForIdle()
        compose.onNodeWithText("You haven't started or replied in a conversation thread yet.").assertIsDisplayed()
        shot("mine-none-light", "conversationsScreen")
        compose.onNodeWithText("Show every conversation thread").performClick()
        compose.waitForIdle()
        chip.assertIsNotSelected()
        assertEquals(listOf("pin", "asked", "rems", "read-mine", "read-rems"), rows())
    }

    private fun hasTestTagStartingWith(prefix: String) = SemanticsMatcher("test tag starts with $prefix") { node ->
        SemanticsProperties.TestTag in node.config && node.config[SemanticsProperties.TestTag].startsWith(prefix)
    }
}
