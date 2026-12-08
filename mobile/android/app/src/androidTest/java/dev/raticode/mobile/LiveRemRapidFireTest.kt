package dev.raticode.mobile

import android.app.Application
import androidx.activity.compose.setContent
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.text.AnnotatedString
import androidx.lifecycle.ViewModelStore
import androidx.test.platform.app.InstrumentationRegistry
import dev.raticode.mobile.live.*
import dev.raticode.mobile.ui.LiveScreen
import dev.raticode.mobile.ui.RaticodeTheme
import org.junit.Assert.assertEquals
import org.junit.Assume.assumeTrue
import org.junit.Rule
import org.junit.Test
import java.io.File

/**
 * Rapid-fire messages in Rem's chat, as on the desktop, against `live-device-fixture.py --workspace --remote --desktop
 * --rapid-fire`, whose Rem takes 20 seconds over its reply. While Rem replies the message box stays free: two more
 * messages go one after the other and wait unread in the order sent; then, as on the desktop, Rem reads them together
 * and answers them in a reply of its own beside the one it's still writing.
 */
class LiveRemRapidFireTest {
    @get:Rule val compose = createAndroidComposeRule<MainActivity>()
    private val instrumentation = InstrumentationRegistry.getInstrumentation()

    private fun waitFor(what: String, client: LiveClient, timeout: Long = 30000, condition: () -> Boolean) {
        try { compose.waitUntil(timeout, condition) }
        catch (failure: ComposeTimeoutException) {
            val home = client.desktopViews["rem.home"] as? RemHome
            throw AssertionError("$what: turn=${home?.turnState}; messages=${home?.messages?.map { it.role to it.body }}; status=${client.status}", failure)
        }
    }

    private fun screenshot(name: String) {
        compose.waitForIdle()
        instrumentation.uiAutomation.executeShellCommand("screencap -p /data/local/tmp/raticode-$name").use {
            android.os.ParcelFileDescriptor.AutoCloseInputStream(it).readBytes()
        }
    }

    private val emptyBox = SemanticsMatcher.expectValue(SemanticsProperties.EditableText, AnnotatedString(""))

    /** Pairs with the fixture desktop, opens Rem's chat and runs [steps] with the client; each test needs a fresh fixture. */
    private fun inRemChat(steps: (LiveClient) -> Unit) {
        val path = InstrumentationRegistry.getArguments().getString("rapidFireInvitationFile")
        assumeTrue("Requires a disposable fixture with --workspace --remote --desktop --rapid-fire", path != null)
        compose.runOnUiThread { compose.activity.requestedOrientation = android.content.pm.ActivityInfo.SCREEN_ORIENTATION_PORTRAIT }
        val app = instrumentation.targetContext.applicationContext as Application
        DeviceStore(app).reset()
        val owners = ViewModelStore()
        lateinit var client: LiveClient
        compose.runOnUiThread {
            client = LiveClient(app)
            owners.put("rapid", client)
            compose.activity.setContent { RaticodeTheme { LiveScreen(liveClient = client, startPage = "Threads") } }
            client.preview(File(path!!).readText()); client.pair()
        }
        try {
            waitFor("desktop control", client) { client.connected && client.desktopControl }
            compose.waitUntil(5000) { compose.onAllNodesWithContentDescription("Rem").fetchSemanticsNodes().isNotEmpty() }
            compose.onNodeWithContentDescription("Rem").performClick()
            waitFor("Rem's chat", client) { client.desktopViews["rem.home"] is RemHome }
            steps(client)
        } finally {
            compose.runOnUiThread { client.reset(); owners.clear() }
        }
    }

    private fun box() = compose.onNodeWithTag("remComposer")
    private fun send() = compose.onNodeWithContentDescription("Send")

    @Test fun severalMessagesGoOneAfterAnotherWhileRemReplies() = inRemChat { client ->
        val home = { client.desktopViews["rem.home"] as? RemHome }
        val mine = { home()?.messages.orEmpty().filter { it.role == "user" }.map { it.body } }

        // 1. The first message starts Rem's reply.
        box().performTextInput("First message")
        send().performClick()
        waitFor("box empty", client) { runCatching { box().assert(emptyBox) }.isSuccess }
        waitFor("Rem replying", client) { home()?.turnState == "replying" && "First message" in mine() }

        // 2. While Rem replies, Send works for each message in a row, and the empty box says you can keep typing.
        box().performTextInput("Second message")
        send().assertIsEnabled().performClick()
        box().assert(emptyBox)
        waitFor("keep typing hint", client) {
            compose.onAllNodesWithText(RemSend.REPLYING, useUnmergedTree = true).fetchSemanticsNodes().isNotEmpty()
        }
        screenshot("rapid-fire-replying.png")
        box().performTextInput("Third message")
        send().assertIsEnabled().performClick()
        box().assert(emptyBox)
        // Both show once the desktop has them, and the box is still free for the next one.
        waitFor("second and third shown", client) { mine() == listOf("First message", "Second message", "Third message") }
        box().performTextInput("A fourth on its way")
        send().assertIsEnabled()
        screenshot("rapid-fire-typing.png")
        box().performTextClearance()

        // 3. They wait unread, in the order sent, while Rem is still on the first.
        waitFor("both waiting", client) {
            home()?.turnState == "replying" &&
                home()?.messages.orEmpty().filter { RemRich.waiting(it) }.map { it.body } == listOf("Second message", "Third message")
        }
        assertEquals(listOf("First message", "Second message", "Third message"), mine())
        screenshot("rapid-fire-waiting.png")

        // 4. After the quiet wait Rem reads both together and answers them beside the reply it's still writing.
        waitFor("reply beside the first", client) {
            home()?.turnState == "replying" && home()?.otherReplies?.size == 1 && home()?.messages.orEmpty().none { RemRich.waiting(it) }
        }
        assertEquals(home()!!.messages.single { it.body == "Third message" }.id, home()!!.otherReplies.single().answering)
        waitFor("both replies shown", client) {
            compose.onAllNodesWithTag("remOtherReply-${home()?.otherReplies?.firstOrNull()?.id}").fetchSemanticsNodes().isNotEmpty()
        }
        screenshot("rapid-fire-beside.png")

        // 5. The answer to both lands first, then the first reply; nothing is left unread.
        waitFor("both answered", client, 60_000) {
            home()?.turnState == "idle" && home()?.messages?.count { it.role == "rem" && it.body.startsWith("Read your") } == 2
        }
        assertEquals(listOf("First message", "Second message", "Third message", "Read your 2 messages together.", "Read your message."),
            home()!!.messages.filter { it.id != "hello" }.map { it.body })
        assertEquals(0, home()!!.messages.count { RemRich.waiting(it) })
        screenshot("rapid-fire-answered.png")
    }

    /**
     * A task finishes while Rem replies, so its result, with suggested replies, is Rem's newest message. The
     * suggestions work during the reply: a tap sends one at once, once, and it waits unread for Rem like a typed one.
     */
    @Test fun aSuggestedReplySendsWhileRemReplies() = inRemChat { client ->
        val home = { client.desktopViews["rem.home"] as? RemHome }
        box().performTextInput("Check on the sync research")
        send().performClick()
        waitFor("task result during the reply", client) {
            home()?.turnState == "replying" && home()?.messages?.lastOrNull()?.suggestions?.isNotEmpty() == true
        }
        val chip = { compose.onNodeWithText("What did it find?") }
        waitFor("suggested replies shown", client) { compose.onAllNodesWithTag("remFollowUps").fetchSemanticsNodes().isNotEmpty() }
        compose.onNodeWithTag("remFollowUps").performScrollTo()
        chip().assertIsEnabled()
        compose.onNodeWithText("Start the next step").assertIsEnabled()
        screenshot("rapid-fire-suggestions.png")

        // The chip row also scrolls sideways, so use the chip's click action directly, as RemRichUiTest does.
        chip().performSemanticsAction(androidx.compose.ui.semantics.SemanticsActions.OnClick)
        waitFor("suggestion waiting", client) {
            home()?.turnState == "replying" && home()?.messages.orEmpty().filter { RemRich.waiting(it) }.map { it.body } == listOf("What did it find?")
        }
        // Your message is now the newest, so the suggestions go, and the tap sent it once.
        compose.onAllNodesWithTag("remFollowUps").assertCountEquals(0)
        assertEquals(1, home()!!.messages.count { it.body == "What did it find?" })
        screenshot("rapid-fire-suggestion-sent.png")

        waitFor("read after the reply", client, 60_000) {
            home()?.turnState == "idle" && home()?.messages?.lastOrNull()?.body == "Read your message." &&
                home()!!.messages.count { it.body == "Read your message." } == 2
        }
        // It was answered beside the first reply, which finished after it.
        assertEquals(listOf("Check on the sync research", "The sync research finished: Automerge fits best.", "What did it find?",
            "Read your message.", "Read your message."), home()!!.messages.filter { it.id != "hello" }.map { it.body })
    }
}
