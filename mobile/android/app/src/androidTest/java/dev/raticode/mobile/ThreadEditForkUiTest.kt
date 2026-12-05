package dev.raticode.mobile

import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createComposeRule
import dev.raticode.mobile.live.LiveClient.LiveMessage
import dev.raticode.mobile.ui.ChatHistoryItem
import dev.raticode.mobile.ui.EDIT_NOTE
import dev.raticode.mobile.ui.MessageEditSheet
import dev.raticode.mobile.ui.RaticodeTheme
import dev.raticode.mobile.ui.RowActions
import dev.raticode.mobile.ui.buildChatItems
import dev.raticode.mobile.ui.rowActions
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test

/**
 * A thread shows Edit on your latest message and Fork thread from here under your messages and Rem's final
 * replies only while the desktop's overview reports thread_edit_fork; an older desktop gets neither.
 */
class ThreadEditForkUiTest {
    @get:Rule val compose = createComposeRule()

    private val items = buildChatItems(listOf(
        LiveMessage("ask-1", "thread", "List the open tickets", "Completed", shared = true),
        LiveMessage("r1", "thread", "There are three.", "Rem", sourceId = "reply-1", kind = "final", shared = true),
        LiveMessage("ask-2", "thread", "Close the oldest one", "Completed", shared = true),
        LiveMessage("r2", "thread", "Closed REM-1.", "Rem", sourceId = "reply-2", kind = "final", shared = true),
    ))

    private fun show(editFork: Boolean, edits: MutableList<String> = mutableListOf(), forks: MutableList<String> = mutableListOf()) {
        val actions = rowActions(items, enabled = editFork, running = false)
        compose.setContent {
            RaticodeTheme {
                Surface(color = MaterialTheme.colorScheme.background) {
                    LazyColumn(Modifier.fillMaxSize().testTag("list")) {
                        items(items, key = { it.id }) { item ->
                            ChatHistoryItem(item, null, actions = actions[item.id] ?: RowActions(),
                                onEdit = { edits += it.sourceId }, onFork = { forks += it.sourceId })
                        }
                    }
                }
            }
        }
    }

    @Test fun editAndForkShowWhenTheDesktopTakesThem() {
        val edits = mutableListOf<String>(); val forks = mutableListOf<String>()
        show(editFork = true, edits, forks)
        compose.onAllNodesWithContentDescription("Edit message").assertCountEquals(1)
        compose.onAllNodesWithContentDescription("Fork thread from here").assertCountEquals(4)
        compose.onNodeWithContentDescription("Edit message").performClick()
        assertEquals(listOf("ask-2"), edits)
        compose.onAllNodesWithContentDescription("Fork thread from here")[1].performClick()
        assertEquals(listOf("reply-1"), forks)
    }

    @Test fun anOlderDesktopShowsNeither() {
        show(editFork = false)
        compose.onAllNodesWithContentDescription("Edit message").assertCountEquals(0)
        compose.onAllNodesWithContentDescription("Fork thread from here").assertCountEquals(0)
        compose.onAllNodesWithContentDescription("Copy message").assertCountEquals(2)
    }

    @Test fun theEditSheetSaysWhatStaysAndSendsTheNewText() {
        val message = LiveMessage("ask-2", "thread", "Close the oldest one", "Completed", shared = true)
        var sent: Pair<String, List<String>>? = null
        compose.setContent {
            var open by androidx.compose.runtime.remember { mutableStateOf(true) }
            RaticodeTheme { if (open) MessageEditSheet(message, onDismiss = { open = false }) { text, kept -> sent = text to kept; open = false } }
        }
        compose.onNodeWithText(EDIT_NOTE).assertIsDisplayed()
        compose.onNodeWithTag("messageEditText").performTextReplacement("Close the newest one")
        compose.onNodeWithText("Send").performClick()
        assertEquals("Close the newest one" to emptyList<String>(), sent)
    }
}
