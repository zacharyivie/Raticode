package dev.raticode.mobile

import android.content.ClipboardManager
import android.content.Context
import androidx.activity.ComponentActivity
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import dev.raticode.mobile.live.ThreadAccounts
import dev.raticode.mobile.ui.AccountSignInPanel
import dev.raticode.mobile.ui.PhoneSignIn
import dev.raticode.mobile.ui.RaticodeTheme
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test

/** An account's sign-in panel in each of its four states, and what each button asks the desktop for. */
class AccountSignInUiTest {
    @get:Rule val compose = createAndroidComposeRule<ComponentActivity>()

    private val starts = mutableListOf<Pair<String, String>>()
    private val cancels = mutableListOf<Pair<String, String>>()
    private val dismisses = mutableListOf<Pair<String, String>>()
    private val actions = PhoneSignIn(true, emptyMap(), { p, n -> starts += p to n }, { p, n -> cancels += p to n }, { p, n -> dismisses += p to n })
    private val account = "codex" to "work"

    private fun show(signIn: ThreadAccounts.SignIn): (ThreadAccounts.SignIn) -> Unit {
        var shown by mutableStateOf(signIn)
        compose.setContent {
            RaticodeTheme {
                Surface(color = MaterialTheme.colorScheme.background) { AccountSignInPanel("codex", "work", shown, actions) }
            }
        }
        return { shown = it; compose.waitForIdle() }
    }

    private fun assertSent(start: Int = 0, cancel: Int = 0, dismiss: Int = 0) {
        assertEquals(List(start) { account }, starts)
        assertEquals(List(cancel) { account }, cancels)
        assertEquals(List(dismiss) { account }, dismisses)
    }

    @Test fun startingSignInShowsProgressAndCancels() {
        show(ThreadAccounts.SignIn("waiting"))
        compose.onNodeWithText("Starting the sign-in for work on your computer…").assertIsDisplayed()
        compose.onAllNodesWithTag("accountSignInCode").assertCountEquals(0)
        compose.onAllNodesWithTag("accountSignInOpen").assertCountEquals(0)
        compose.onNodeWithTag("accountSignInCancel").performClick()
        compose.waitForIdle()
        assertSent(cancel = 1)
    }

    @Test fun waitingCodeOpensOnlyWithLinkAndCopiesAsSensitive() {
        val code = "WXYZ-1234"
        val withLink = ThreadAccounts.SignIn("waiting", url = "https://auth.openai.com/codex/device", code = code, secondsLeft = 840)
        val update = show(withLink)
        compose.onAllNodesWithText("Starting the sign-in", substring = true).assertCountEquals(0)
        compose.onNodeWithTag("accountSignInCode").assertTextEquals(code)
        compose.onNodeWithTag("accountSignInOpen").assertIsEnabled()
        compose.onNodeWithText(ThreadAccounts.codeStep(withLink)).assertIsDisplayed()
        compose.onNodeWithText("2. Enter this one-time code there:").assertIsDisplayed()
        compose.onNodeWithText("Expires in 14 min. Only enter it on the page you opened from here.").assertExists()

        // Copy puts the code on the clipboard, kept out of previews and suggestions, and says so on the button for
        // two seconds. The clock is paused so the label can't turn back before it is read.
        compose.onNodeWithTag("accountSignInCopy").assertTextEquals("Copy")
        compose.mainClock.autoAdvance = false
        compose.onNodeWithTag("accountSignInCopy").performClick()
        compose.mainClock.advanceTimeByFrame()
        compose.onNodeWithTag("accountSignInCopy").assertTextEquals("Copied")
        compose.mainClock.advanceTimeBy(2_100)
        compose.onNodeWithTag("accountSignInCopy").assertTextEquals("Copy")
        compose.mainClock.autoAdvance = true
        val clip = compose.runOnUiThread<android.content.ClipData?> {
            (compose.activity.getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager).primaryClip
        }
        assertEquals(code, clip?.getItemAt(0)?.text?.toString())
        assertTrue(clip!!.description.extras?.getBoolean("android.content.extra.IS_SENSITIVE") == true)
        assertSent()

        // A Grok link that already holds the code asks to check it instead, and with no link there's nothing to open.
        val linkHoldsCode = withLink.copy(url = "https://accounts.x.ai/device?user_code=$code")
        update(linkHoldsCode)
        compose.onNodeWithText(ThreadAccounts.codeStep(linkHoldsCode)).assertIsDisplayed()
        compose.onNodeWithText("2. Check that the page shows this code, then confirm:").assertIsDisplayed()
        update(withLink.copy(url = ""))
        compose.onNodeWithTag("accountSignInOpen").assertIsNotEnabled()
        compose.onNodeWithTag("accountSignInCancel").performClick()
        compose.waitForIdle()
        assertSent(cancel = 1)
    }

    @Test fun signedInSaysSoAndDoneDismisses() {
        show(ThreadAccounts.SignIn("signed_in"))
        compose.onNodeWithTag("accountSignInDone").assertTextEquals("work is signed in.")
        compose.onAllNodesWithTag("accountSignInCancel").assertCountEquals(0)
        compose.onNodeWithText("Done").performClick()
        compose.waitForIdle()
        assertSent(dismiss = 1)
    }

    @Test fun failedShowsReasonHelpOnlyWhenRefusedAndRetryStarts() {
        val update = show(ThreadAccounts.SignIn("failed"))
        compose.onNodeWithTag("accountSignInFailed").assertTextEquals("The sign-in didn't finish.")
        compose.onAllNodesWithTag("accountSignInRefusedHelp").assertCountEquals(0)

        val help = "Turn on device code sign-in in ChatGPT's security settings."
        update(ThreadAccounts.SignIn("failed", reason = "Device code sign-in is off.", help = help))
        compose.onNodeWithTag("accountSignInFailed").assertTextEquals("Device code sign-in is off.")
        compose.onAllNodesWithTag("accountSignInRefusedHelp").assertCountEquals(0)

        update(ThreadAccounts.SignIn("failed", reason = "Device code sign-in is off.", help = help, refused = true))
        compose.onNodeWithTag("accountSignInRefusedHelp").assertTextEquals(help)
        update(ThreadAccounts.SignIn("failed", reason = "Device code sign-in is off.", refused = true))
        compose.onAllNodesWithTag("accountSignInRefusedHelp").assertCountEquals(0)

        compose.onNodeWithTag("accountSignInRetry").performClick()
        compose.waitForIdle()
        assertSent(start = 1)
        compose.onNodeWithText("Close").performClick()
        compose.waitForIdle()
        assertSent(start = 1, dismiss = 1)
    }
}
