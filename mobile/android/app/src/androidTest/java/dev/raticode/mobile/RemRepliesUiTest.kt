package dev.raticode.mobile

import android.app.Application
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createComposeRule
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
 * Replying to a message on the phone: the message box says which one, and the sent reply shows and finds it.
 */
class RemRepliesUiTest {
    @get:Rule val compose = createComposeRule()

    @Test fun anEditOnAnotherDeviceLeavesTheDraftInTheBox() {
        val app = InstrumentationRegistry.getInstrumentation().targetContext.applicationContext as Application
        lateinit var client: LiveClient
        InstrumentationRegistry.getInstrumentation().runOnMainSync { client = TestClients.make(app) }
        val now = OffsetDateTime.now().toString()
        val ask = RemMessage("ask", "user", "Check the build", now, null, RemRich.WAITING, canEdit = true)
        val reply = RemMessage("reply", "rem", "Which build should I check?", now, null, "")
        var home by mutableStateOf(RemHome(RemHome.WAITING, "", "", 0, listOf(reply, ask), emptyList(), editUnread = true))
        var edit by mutableStateOf<RemRich.Edit?>(RemRich.editUnread(ask))
        var draft by mutableStateOf("Check the Android build")
        compose.setContent {
            RaticodeTheme {
                Surface(color = MaterialTheme.colorScheme.background) {
                    Column(Modifier.fillMaxSize()) {
                        Box(Modifier.weight(1f)) { RemConversation(client, home, onTask = {}, onThread = {}, onSuggest = {}) }
                        RemComposer(client, home, draft, edit = edit, onEdit = { edit = it }) { draft = it }
                    }
                }
            }
        }
        compose.onNodeWithText(RemRich.EDITING_UNREAD).assertIsDisplayed()
        compose.runOnIdle { home = home.copy(messages = listOf(reply, ask.copy(id = "desktop", body = "Check the Linux build"))) }
        compose.onNodeWithText("This message was already edited or taken back. Stop editing to send a new message.").assertIsDisplayed()
        compose.onNodeWithContentDescription("Send").assertIsNotEnabled()
        compose.onNodeWithTag("remComposer").assertTextContains("Check the Android build")
        Screenshots.take("raticode-rem-late-edit.png")
        compose.onNodeWithTag("remStopEditing").performClick()
        compose.onNodeWithTag("remEditing").assertDoesNotExist()
        compose.onNodeWithTag("remComposer").assertTextContains("Check the Android build")
        compose.onNodeWithContentDescription("Send").assertIsEnabled()
    }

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

    /**
     * A self-work thread's first message has "Self-work · <objective>" above it, named as Conversations lists the thread, and
     * tapping the line opens the conversation; a conversation self-work didn't start has none. With the `selfWorkLineShotDir`
     * argument, the screen is saved there for review.
     */
    @Test fun aSelfWorkThreadsFirstMessageShowsTheObjectiveItServes() {
        val app = InstrumentationRegistry.getInstrumentation().targetContext.applicationContext as Application
        lateinit var client: LiveClient
        InstrumentationRegistry.getInstrumentation().runOnMainSync { client = TestClients.make(app) }
        val now = OffsetDateTime.now().toString()
        val root = RemMessage("sw-ux", "rem", "Started Tidy the empty chat.", now, RemWork("ux", "run-ux", "", "Tidy the empty chat", state = "succeeded"), "",
            replies = RemReplies(1, listOf("sw-ux-2")), selfWorkThread = "objective:abc", threadTitle = "Improve UX quality across Raticode")
        val reply = RemMessage("sw-ux-2", "rem", "Started Label the search box.", now, RemWork("label", "run-label", "", "Label the search box", state = "executing"), "",
            replyRoot = "sw-ux")
        val other = RemMessage("sw-other", "rem", "Started Rank the backlog.", now, RemWork("rank", "run-rank", "", "Rank the backlog", state = "succeeded"), "",
            selfWorkThread = "other:rem", threadTitle = "Other self-work")
        val plain = RemMessage("u-plain", "user", "Plan the release", now, null, "", replies = RemReplies(1, listOf("r-plain")))
        val plainReply = RemMessage("r-plain", "rem", "Here's the plan.", now, null, "", replyRoot = "u-plain")
        fun home(title: String) = RemHome("idle", "", "", 0, listOf(root, reply, other, plain, plainReply), emptyList(), replies = true, replyGroups = true,
            conversationThreads = listOf(RemConversationThread("sw-ux", title, renamed = true, replies = 1, updatedAt = now),
                RemConversationThread("u-plain", "Plan the release", replies = 1, updatedAt = now)))
        var shown by mutableStateOf(home("Improve UX quality"))
        val opened = mutableListOf<String>()
        compose.setContent {
            RaticodeTheme {
                Surface(color = MaterialTheme.colorScheme.background) {
                    RemConversation(client, shown, onTask = {}, onThread = {}, onSuggest = {}, onOpenConversation = { opened.add(it) })
                }
            }
        }
        compose.waitForIdle()
        // The user's name for the thread in Conversations, else the one self-work gave it; the user's conversation has none.
        val lines = compose.onAllNodesWithTag("remSelfWorkLine")
        lines.assertCountEquals(2)
        lines[0].assertTextEquals("Self-work · Improve UX quality")
        lines[1].assertTextEquals("Self-work · Other self-work")
        // It sits right above its message.
        val line = compose.onAllNodesWithTag("remSelfWorkLine")[0].fetchSemanticsNode().positionInRoot.y
        val message = compose.onNodeWithText("Started Tidy the empty chat.").fetchSemanticsNode().positionInRoot.y
        assert(line < message) { "the line is above its message ($line < $message)" }
        InstrumentationRegistry.getArguments().getString("selfWorkLineShotDir")?.let { dir ->
            val bitmap = InstrumentationRegistry.getInstrumentation().uiAutomation.takeScreenshot()
            java.io.File(dir, "phone-self-work-line.png").outputStream().use { bitmap.compress(android.graphics.Bitmap.CompressFormat.PNG, 100, it) }
        }
        // Renamed in Conversations, the line follows.
        compose.runOnIdle { shown = home("Polish Raticode") }
        compose.onAllNodesWithTag("remSelfWorkLine")[0].assertTextEquals("Self-work · Polish Raticode")
        // Tapping it opens the conversation.
        compose.onAllNodesWithTag("remSelfWorkLine")[0].performClick()
        compose.waitForIdle()
        assertEquals(listOf("sw-ux"), opened)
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

    /** A running task's @You messages sit in the replies of the message that started it; a question it waits on shows meanwhile. */
    @Test fun aRunningTasksQuestionShowsUnderTheMessageThatStartedIt() {
        val app = InstrumentationRegistry.getInstrumentation().targetContext.applicationContext as Application
        lateinit var client: LiveClient
        InstrumentationRegistry.getInstrumentation().runOnMainSync { client = TestClients.make(app) }
        val now = OffsetDateTime.now().toString()
        val work = RemWork("t1", "run-1", "", "Fix the login", state = "executing")
        val ask = RemMessage("ask", "user", "Fix the login page", now, null, "",
            replies = RemReplies(3, listOf("card", "update", "question"), listOf(RemGroupTask(work, "card"))))
        val messages = listOf(ask, RemMessage("card", "rem", "Started Fix the login.", now, work, "", replyRoot = "ask"),
            RemMessage("update", "rem", "@You · Fix the login\nThe login page builds again.", now, null, "", replyRoot = "ask"),
            RemMessage("question", "rem", "@You · Fix the login\nWhich branch should this land on? I recommend dev.", now, null, "", replyRoot = "ask", openQuestion = true))
        compose.setContent {
            RaticodeTheme {
                Surface(color = MaterialTheme.colorScheme.background) {
                    RemConversation(client, RemHome("idle", "", "", 0, messages, emptyList(), replies = true, replyGroups = true),
                        onTask = {}, onThread = {}, onSuggest = {}, onReply = {})
                }
            }
        }
        compose.onNodeWithText("Which branch should this land on?", substring = true).assertIsDisplayed()
        compose.onAllNodesWithTag("remGroupReply").assertCountEquals(1)
        compose.onAllNodesWithText("The login page builds again.", substring = true).assertCountEquals(0)
        Screenshots.take("raticode-you-question-closed.png")
        compose.onNodeWithTag("remRepliesToggle").performClick()
        compose.onAllNodesWithText("Which branch should this land on?", substring = true).assertCountEquals(1)
        compose.onNodeWithTag("remMessages").performScrollToNode(hasText("The login page builds again.", substring = true))
        Screenshots.take("raticode-you-question-open.png")
    }

    /**
     * A conversation whose replies carry 12 tasks lists the 3 heard from most recently under its first message, as short
     * rows, and "9 more tasks", which opens the conversation; of its 12 files only those 3 tasks' show, as chips, then
     * "9 more files". The oldest task, still working, waits in the conversation. With the `groupMoreShotDir` argument, the
     * screen is saved there for review.
     */
    @Test fun aBigConversationListsItsThreeNewestTasksAndTheirFilesThenSaysHowManyMore() {
        val app = InstrumentationRegistry.getInstrumentation().targetContext.applicationContext as Application
        lateinit var client: LiveClient
        InstrumentationRegistry.getInstrumentation().runOnMainSync { client = TestClients.make(app) }
        val now = OffsetDateTime.now().toString()
        val tasks = (1..12).map { RemGroupTask(RemWork("t$it", "run-$it", "", "Task $it", state = if (it == 1) "executing" else "succeeded"), "card-$it") }
        val files = (1..12).map { RemLinkedFile("file-$it.png", 48000, ChatLink.File("/work/file-$it.png", "file-$it.png"), listOf("t$it")) }
        val ids = (1..12).map { "card-$it" }
        val root = RemMessage("u-big", "user", "Do the big job", now, null, "", replies = RemReplies(12, ids, tasks, files))
        val replies = tasks.map { RemMessage(it.messageId, "rem", "Started ${it.work.title}.", now, it.work, "", replyRoot = "u-big") }
        val opened = mutableListOf<String>()
        compose.setContent {
            RaticodeTheme {
                Surface(color = MaterialTheme.colorScheme.background) {
                    RemConversation(client, RemHome("idle", "", "", 0, listOf(root) + replies, emptyList(), replies = true, replyGroups = true),
                        onTask = {}, onThread = {}, onSuggest = {}, onOpenConversation = { opened.add(it) })
                }
            }
        }
        compose.onNodeWithTag("remMessages").performScrollToNode(hasTestTag("remGroupMoreTasks"))
        compose.onAllNodesWithTag("remGroupTask").assertCountEquals(3)
        listOf("Task 12", "Task 11", "Task 10").forEach { compose.onNodeWithText(it).assertExists() }
        compose.onAllNodesWithText("Task 1").assertCountEquals(0)
        compose.onNodeWithTag("remGroupMoreTasks").assertTextEquals("9 more tasks")
        compose.onNodeWithTag("remMessages").performScrollToNode(hasTestTag("remGroupMoreFiles"))
        compose.onNodeWithTag("remGroupMoreFiles").assertTextEquals("9 more files")
        compose.onAllNodes(hasTestTag("remFileChip") and hasAnyAncestor(hasTestTag("remGroupSummary"))).assertCountEquals(3)
        compose.onNodeWithContentDescription("file-12.png", substring = true).assertExists()
        compose.onAllNodesWithContentDescription("file-9.png", substring = true).assertCountEquals(0)
        val shots = InstrumentationRegistry.getArguments().getString("groupMoreShotDir")
        if (shots != null) {
            compose.onNodeWithTag("remMessages").performScrollToNode(hasTestTag("remGroupMoreFiles"))
            // The first frames after a scroll can come back blank; let the screen settle.
            compose.waitForIdle()
            android.os.SystemClock.sleep(1000)
            compose.waitForIdle()
            val bitmap = InstrumentationRegistry.getInstrumentation().uiAutomation.takeScreenshot()
            java.io.File(shots, "phone-group-more.png").outputStream().use { bitmap.compress(android.graphics.Bitmap.CompressFormat.PNG, 100, it) }
            // The replies open with each task's card kept short.
            compose.onNodeWithTag("remRepliesToggle").performClick()
            compose.onNodeWithTag("remMessages").performScrollToNode(hasText("Started Task 12."))
            compose.waitForIdle()
            android.os.SystemClock.sleep(1000)
            compose.waitForIdle()
            val cards = InstrumentationRegistry.getInstrumentation().uiAutomation.takeScreenshot()
            java.io.File(shots, "phone-task-cards.png").outputStream().use { cards.compress(android.graphics.Bitmap.CompressFormat.PNG, 100, it) }
        }
        compose.onNodeWithTag("remMessages").performScrollToNode(hasTestTag("remGroupMoreTasks"))
        compose.onNodeWithTag("remGroupMoreTasks").performClick()
        assertEquals(listOf("u-big"), opened)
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
