package dev.raticode.mobile

import android.app.Application
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.test.assertCountEquals
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.assertIsEnabled
import androidx.compose.ui.test.assertIsNotEnabled
import androidx.compose.ui.test.hasTestTag
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onAllNodesWithTag
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollToNode
import androidx.compose.ui.unit.dp
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import dev.raticode.mobile.live.LiveClient
import dev.raticode.mobile.live.RemComputerStep
import dev.raticode.mobile.live.RemHome
import dev.raticode.mobile.live.RemMessage
import dev.raticode.mobile.live.RemReplies
import dev.raticode.mobile.ui.RaticodeTheme
import dev.raticode.mobile.ui.RemComputerStepContent
import dev.raticode.mobile.ui.RemConversation
import java.time.OffsetDateTime
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith

/** RT Computer Use stopped at a step only the user can take: Rem's chat names it and offers Continue, without opening the replies. */
@RunWith(AndroidJUnit4::class)
class ComputerStepUiTest {
    @get:Rule val compose = createComposeRule()

    @Test fun whatRtComputerUseNeedsShowsWithContinueUntilItGoesOn() {
        val app = InstrumentationRegistry.getInstrumentation().targetContext.applicationContext as Application
        lateinit var client: LiveClient
        InstrumentationRegistry.getInstrumentation().runOnMainSync { client = TestClients.make(app) }
        val now = OffsetDateTime.now().toString()
        var step by mutableStateOf(RemComputerStep("What you need to do", "Sign in to Steam in its open sign-in window.", true, ""))
        val ask = RemMessage("ask", "user", "Update Pixel Quest in my Steam to the newest version", now, null, "",
            replies = RemReplies(2, listOf("handed", "computer-check-1")))
        val handed = RemMessage("handed", "rem", "I've handed RT Computer Use the request to update your Steam shortcut.", now, null, "", replyRoot = "ask")
        compose.setContent {
            RaticodeTheme {
                Surface(color = MaterialTheme.colorScheme.background) {
                    Box(Modifier.safeDrawingPadding()) {
                        val line = RemMessage("computer-check-1", "rem", "RT Computer Use needs you to take a step before it can go on with “Update Pixel Quest in my Steam to the " +
                            "newest version”. Press Continue when you've done it, and it picks up where it stopped.", now, null, "", replyRoot = "ask",
                            openQuestion = step.open, computerStep = step)
                        RemConversation(client, RemHome("idle", "", "", 0, listOf(ask, handed, line), emptyList(), replies = true, replyGroups = true),
                            onTask = {}, onThread = {}, onSuggest = {}, onReply = {})
                    }
                }
            }
        }
        // The replies are closed; what waits on the user shows anyway.
        compose.onNodeWithTag("remMessages").performScrollToNode(hasTestTag("remComputerStep"))
        compose.onNodeWithText("Sign in to Steam in its open sign-in window.").assertIsDisplayed()
        // This client isn't paired, so Continue can't be tapped; it still shows where it is.
        compose.onNodeWithTag("remComputerContinue").assertIsDisplayed().assertIsNotEnabled()
        Screenshots.take("raticode-computer-step-waiting.png")
        // Once it went on, the closed replies hold the line again; opened, the card says what happened.
        compose.runOnIdle { step = step.copy(open = false, note = "RT Computer Use went on.") }
        compose.onAllNodesWithTag("remComputerStep").assertCountEquals(0)
        compose.onNodeWithTag("remRepliesToggle").performClick()
        compose.waitForIdle()
        compose.onNodeWithTag("remMessages").performScrollToNode(hasTestTag("remComputerStep"))
        compose.onNodeWithText("RT Computer Use went on.").assertIsDisplayed()
        compose.onAllNodesWithTag("remComputerContinue").assertCountEquals(0)
        Screenshots.take("raticode-computer-step-continued.png")
    }

    @Test fun continueIsPressedOnceAndARefusalSaysWhyAndLeavesItThere() {
        val step = RemComputerStep("What you need to do", "Sign in to Steam in its open sign-in window.", true, "")
        var presses = 0
        var error by mutableStateOf<String?>(null)
        compose.setContent {
            RaticodeTheme {
                Surface(color = MaterialTheme.colorScheme.background) {
                    Box(Modifier.safeDrawingPadding().padding(16.dp)) {
                        RemComputerStepContent(step, enabled = true, error = error) { presses += 1; error = "RT Computer Use is off in Settings." }
                    }
                }
            }
        }
        Screenshots.take("raticode-computer-step-ready.png")
        compose.onNodeWithTag("remComputerContinue").assertIsEnabled().performClick()
        compose.onNodeWithText("RT Computer Use is off in Settings.").assertIsDisplayed()
        compose.onNodeWithTag("remComputerContinue").assertIsEnabled()
        compose.runOnIdle { assertEquals(1, presses) }
        Screenshots.take("raticode-computer-step-refused.png")
    }
}
