package dev.raticode.mobile

import android.app.Application
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleOwner
import androidx.lifecycle.LifecycleRegistry
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.test.platform.app.InstrumentationRegistry
import dev.raticode.mobile.live.*
import dev.raticode.mobile.ui.RaticodeTheme
import dev.raticode.mobile.ui.RemComposer
import dev.raticode.mobile.ui.RemConversation
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import java.time.OffsetDateTime

/**
 * Replying to a message on the phone: the message box says which one, and the sent reply shows and finds it. Reading a
 * group's replies in the foreground marks its conversation thread read.
 */
class RemRepliesUiTest {
    @get:Rule val compose = createComposeRule()

    @Test fun repliesShowTheirMessageAndTheBoxSaysWhichOne() {
        val app = InstrumentationRegistry.getInstrumentation().targetContext.applicationContext as Application
        lateinit var client: LiveClient
        InstrumentationRegistry.getInstrumentation().runOnMainSync { client = TestClients.make(app) }
        val now = OffsetDateTime.now().toString()
        val original = RemMessage("rem-1", "rem", "The deploy failed on step three.", now, null, "")
        val filler = (0 until 30).map { RemMessage("f$it", if (it % 2 == 0) "user" else "rem", "Filler $it", now, null, "") }
        val reply = RemMessage("u-1", "user", "Why?", now, null, "", refersTo = "rem-1", referenced = RemRich.replyTarget(original))
        val lost = RemMessage("u-2", "user", "And that one?", now, null, "", refersTo = "gone", referenced = RemReference("gone", unavailable = true))
        val home = RemHome("idle", "", "", 0, listOf(original) + filler + listOf(reply, lost), emptyList(), replies = true)
        var replyTo by mutableStateOf<RemReference?>(null)
        compose.setContent {
            RaticodeTheme {
                Surface(color = MaterialTheme.colorScheme.background) {
                    Column(Modifier.fillMaxSize()) {
                        Box(Modifier.weight(1f)) { RemConversation(client, home, onTask = {}, onThread = {}, onSuggest = {}, onReply = { replyTo = it }) }
                        RemComposer(client, home, "", replyTo, onReplyTo = { replyTo = it }) {}
                    }
                }
            }
        }
        // A message that has left the chat says so; the reply stays.
        compose.onNodeWithContentDescription("In reply to an earlier message: No longer in this chat").assertExists()
        // Reply on your own message: the box says who wrote it, and the link can be dropped.
        compose.onAllNodesWithContentDescription("Message actions").onLast().performScrollTo().performClick()
        compose.onNodeWithText("Reply").performClick()
        assertEquals("u-2", replyTo?.id)
        compose.onNodeWithContentDescription("Replying to You: And that one?").assertExists()
        compose.onNodeWithContentDescription("Don't reply to this message").performClick()
        compose.onNodeWithTag("remReplyBar").assertDoesNotExist()
        // The sent reply's quote scrolls up to the original, far above.
        compose.onNodeWithContentDescription("In reply to Rem: The deploy failed on step three.").performScrollTo().performClick()
        compose.waitForIdle()
        compose.onNodeWithText("Filler 0").assertIsDisplayed()
    }

    /** The app's foreground and background, as the activity's lifecycle says. */
    private class TestOwner : LifecycleOwner {
        val registry = LifecycleRegistry.createUnsafe(this)
        override val lifecycle: Lifecycle get() = registry
    }

    @Test fun readingAGroupsRepliesInTheForegroundMarksItsThreadRead() {
        val app = InstrumentationRegistry.getInstrumentation().targetContext.applicationContext as Application
        lateinit var client: LiveClient
        InstrumentationRegistry.getInstrumentation().runOnMainSync { client = TestClients.make(app) }
        val now = OffsetDateTime.now().toString()
        val root = RemMessage("u-login", "user", "Fix the login", now, null, "", replies = RemReplies(2, listOf("login-1", "login-2")))
        val replies = listOf(RemMessage("login-1", "rem", "Looking at it.", now, null, "", replyRoot = "u-login"),
            RemMessage("login-2", "rem", "Fixed the login.", now, null, "", replyRoot = "u-login"))
        val docs = RemMessage("u-docs", "user", "Update the docs", now, null, "", replies = RemReplies(1, listOf("docs-1")))
        val docsReply = RemMessage("docs-1", "rem", "Updated them.", now, null, "", replyRoot = "u-docs")
        val threads = listOf(RemConversationThread("u-login", "Fix the login", unread = true, replies = 2, updatedAt = now),
            RemConversationThread("u-docs", "Update the docs", unread = true, replies = 1, updatedAt = now))
        val home = RemHome("idle", "", "", 0, listOf(docs, docsReply, root) + replies, emptyList(), replies = true, replyGroups = true,
            conversationThreads = threads)
        val owner = TestOwner().apply { registry.currentState = Lifecycle.State.RESUMED }
        val read = mutableListOf<String>()
        compose.setContent {
            CompositionLocalProvider(LocalLifecycleOwner provides owner) {
                RaticodeTheme {
                    Surface(color = MaterialTheme.colorScheme.background) {
                        RemConversation(client, home, onTask = {}, onThread = {}, onSuggest = {}, onThreadRead = { read.add(it) })
                    }
                }
            }
        }
        compose.waitForIdle()
        assertEquals(emptyList<String>(), read)
        // With the app in the foreground, opening the replies marks that thread read, once.
        compose.onNodeWithText("2 replies").performScrollTo().performClick()
        compose.waitForIdle()
        assertEquals(listOf("u-login"), read)
        // In the background, opening another group's replies sends nothing until the app comes back.
        compose.runOnIdle { owner.registry.currentState = Lifecycle.State.CREATED }
        compose.onNodeWithText("1 reply").performScrollTo().performClick()
        compose.waitForIdle()
        assertEquals(listOf("u-login"), read)
        compose.runOnIdle { owner.registry.currentState = Lifecycle.State.RESUMED }
        compose.waitForIdle()
        assertEquals(listOf("u-login", "u-docs"), read)
    }

    /**
     * A long thread ends with Hide replies too, so it closes without scrolling back up, and "8 replies" is in view after.
     * With the `hideRepliesShotDir` argument, the screen is saved there before and after, for review.
     */
    @Test fun aLongThreadClosesFromHideRepliesUnderItsLastReply() {
        val app = InstrumentationRegistry.getInstrumentation().targetContext.applicationContext as Application
        lateinit var client: LiveClient
        InstrumentationRegistry.getInstrumentation().runOnMainSync { client = TestClients.make(app) }
        val now = OffsetDateTime.now().toString()
        val ids = (1..8).map { "audit-$it" }
        val root = RemMessage("u-audit", "user", "Audit the CLI and fix what you find", now, null, "", replies = RemReplies(8, ids))
        val replies = ids.mapIndexed { index, id ->
            RemMessage(id, "rem", "Finding ${index + 1}: " + "The command printed the wrong exit code and its help named a removed flag. ".repeat(2), now, null, "",
                replyRoot = "u-audit")
        }
        val after = RemMessage("u-next", "user", "Thanks", now, null, "")
        compose.setContent {
            RaticodeTheme {
                Surface(color = MaterialTheme.colorScheme.background) {
                    RemConversation(client, RemHome("idle", "", "", 0, listOf(root) + replies + after, emptyList(), replies = true, replyGroups = true),
                        onTask = {}, onThread = {}, onSuggest = {})
                }
            }
        }
        val shots = InstrumentationRegistry.getArguments().getString("hideRepliesShotDir")
        fun shot(name: String) {
            if (shots == null) return
            compose.waitForIdle()
            val bitmap = InstrumentationRegistry.getInstrumentation().uiAutomation.takeScreenshot()
            java.io.File(shots, "$name.png").outputStream().use { bitmap.compress(android.graphics.Bitmap.CompressFormat.PNG, 100, it) }
        }
        // Folded, only "8 replies" shows.
        compose.onNodeWithTag("remRepliesHideEnd").assertDoesNotExist()
        compose.onNodeWithTag("remMessages").performScrollToNode(hasText("8 replies"))
        compose.onNodeWithText("8 replies").performClick()
        // Open, Hide replies sits under the last reply, far below the one at the top.
        compose.onNodeWithTag("remMessages").performScrollToNode(hasTestTag("remRepliesHideEnd"))
        compose.onNodeWithTag("remRepliesHideEnd").assertIsDisplayed().assertTextEquals("Hide replies")
        val end = compose.onNodeWithTag("remRepliesHideEnd").fetchSemanticsNode().positionInRoot.y
        val last = compose.onNodeWithText("Finding 8", substring = true).fetchSemanticsNode().positionInRoot.y
        assert(end > last) { "Hide replies is under the last reply ($end > $last)" }
        shot("phone-hide-replies-end")
        // It closes the thread and brings "8 replies" back into view.
        compose.onNodeWithTag("remRepliesHideEnd").performClick()
        compose.waitForIdle()
        compose.onNodeWithTag("remRepliesHideEnd").assertDoesNotExist()
        compose.onAllNodesWithText("Finding", substring = true).assertCountEquals(0)
        compose.onNodeWithText("8 replies").assertIsDisplayed()
        shot("phone-hide-replies-closed")
    }

    @Test fun anUnreadThreadsRepliesButtonHasADotAndSaysNew() {
        val app = InstrumentationRegistry.getInstrumentation().targetContext.applicationContext as Application
        lateinit var client: LiveClient
        InstrumentationRegistry.getInstrumentation().runOnMainSync { client = TestClients.make(app) }
        val now = OffsetDateTime.now().toString()
        val root = RemMessage("u-login", "user", "Fix the login", now, null, "", replies = RemReplies(3, listOf("login-1", "login-2", "login-3")))
        val replies = (1..3).map { RemMessage("login-$it", "rem", "Reply $it", now, null, "", replyRoot = "u-login") }
        var unread by mutableStateOf(true)
        compose.setContent {
            RaticodeTheme {
                Surface(color = MaterialTheme.colorScheme.background) {
                    val threads = listOf(RemConversationThread("u-login", "Fix the login", unread = unread, replies = 3, updatedAt = now))
                    RemConversation(client, RemHome("idle", "", "", 0, listOf(root) + replies, emptyList(), replies = true, replyGroups = true,
                        conversationThreads = threads), onTask = {}, onThread = {}, onSuggest = {})
                }
            }
        }
        // Unread: "3 replies" with a dot, which TalkBack reads as "3 replies, new".
        compose.onNodeWithText("3 replies").performScrollTo().assertContentDescriptionEquals("3 replies, new")
        compose.onNodeWithTag("remRepliesNew", useUnmergedTree = true).assertIsDisplayed()
        // Read: plain "3 replies", no dot.
        unread = false
        compose.waitForIdle()
        assertEquals(emptyList<String>(), compose.onNodeWithText("3 replies").fetchSemanticsNode().config
            .getOrElse(androidx.compose.ui.semantics.SemanticsProperties.ContentDescription) { emptyList() })
        compose.onNodeWithTag("remRepliesNew", useUnmergedTree = true).assertDoesNotExist()
    }
}
