package dev.raticode.mobile

import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.material3.Surface
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createComposeRule
import dev.raticode.mobile.live.RemConversationThread
import dev.raticode.mobile.live.Rems
import dev.raticode.mobile.ui.ConversationList
import dev.raticode.mobile.ui.Header
import dev.raticode.mobile.ui.RaticodeTheme
import kotlinx.coroutines.CompletableDeferred
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test

class RemConversationRenameUiTest {
    @get:Rule val compose = createComposeRule()

    @Test fun aRenameWaitsForItsOwnAnswerAndKeepsTheDraftOnFailure() {
        var thread by mutableStateOf(RemConversationThread("plan", "Travel plans", startedBy = "user", rems = listOf("rem")))
        val changes = mutableListOf<Pair<String, String>>()
        val answer = CompletableDeferred<String?>()
        compose.setContent {
            RaticodeTheme {
                Surface(Modifier.fillMaxSize()) {
                    Column(Modifier.safeDrawingPadding()) {
                        Header("Conversations", onBack = {}, backLabel = "Back to chat")
                        ConversationList(listOf(thread), listOf(Rems.DEFAULT), emptyMap(), true, emptySet(),
                            onToggle = {}, onOpen = {}, onChange = {}, onMarkAllRead = {},
                            onRename = { original, name ->
                                changes.add(original.title to name)
                                when (changes.size) {
                                    1 -> answer.await()
                                    2 -> "The phone is busy. Try again."
                                    else -> null
                                }
                            })
                    }
                }
            }
        }
        fun edit() {
            compose.onNodeWithContentDescription("Options for ${thread.title}").performClick()
            compose.onNodeWithText("Rename").performClick()
        }
        val field = compose.onNodeWithTag("remConversationName")
        edit()
        compose.runOnIdle { thread = thread.copy(title = "Train times", renamed = true) }
        compose.onNodeWithText("Save").performClick()
        field.assertDoesNotExist()
        assertEquals(0, changes.size)

        edit()
        field.performTextClearance()
        field.performTextInput("Hotel bookings")
        compose.onNodeWithText("Save").performClick()
        compose.onNodeWithText("Saving…").assertIsNotEnabled()
        compose.runOnIdle { thread = thread.copy(title = "Friday departures", pinned = true) }
        field.assertTextContains("Hotel bookings")
        compose.runOnIdle { answer.complete("The name changed to “Friday departures”.") }
        compose.onNodeWithText("The name changed to “Friday departures”.").assertIsDisplayed()
        field.assertTextContains("Hotel bookings")
        assertEquals(listOf("Train times" to "Hotel bookings"), changes)
        Screenshots.take("conversation-rename-conflict.png")
        compose.onNodeWithText("Replace").performClick()
        compose.waitForIdle()
        assertEquals("Friday departures" to "Hotel bookings", changes.last())
        compose.onNodeWithText("The phone is busy. Try again.").assertIsDisplayed()
        compose.onNodeWithText("Last seen on this phone: Friday departures").assertIsDisplayed()
        field.assertTextContains("Hotel bookings")
        Screenshots.take("conversation-rename-failure.png")
        field.performTextClearance()
        compose.onNodeWithText("Replace").performClick()
        field.assertDoesNotExist()
        assertEquals("Friday departures" to "", changes.last())
    }
}
