package dev.raticode.mobile

import android.graphics.Bitmap
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.size
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.asAndroidBitmap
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

    /** Saves the list as evidence where `adb pull` reaches it. */
    private fun shot(name: String) {
        compose.waitForIdle()
        val bitmap = compose.onNodeWithTag("remConversations").captureToImage().asAndroidBitmap()
        val file = File(app.getExternalFilesDir(null), "rem-conversations-$name.png")
        file.outputStream().use { bitmap.compress(Bitmap.CompressFormat.PNG, 100, it) }
        InstrumentationRegistry.getInstrumentation().uiAutomation
            .executeShellCommand("cp ${file.absolutePath} /data/local/tmp/raticode-rem-conversations-$name.png").close()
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
                        onChange = { id, _, _, markRead -> if (markRead == true) read.add(id) })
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

    private fun hasTestTagStartingWith(prefix: String) = SemanticsMatcher("test tag starts with $prefix") { node ->
        SemanticsProperties.TestTag in node.config && node.config[SemanticsProperties.TestTag].startsWith(prefix)
    }
}
