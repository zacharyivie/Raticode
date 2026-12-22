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
import dev.raticode.mobile.live.ComputerRemote
import dev.raticode.mobile.live.DesktopViews
import dev.raticode.mobile.live.ComputerMicMode
import dev.raticode.mobile.ui.ComputerLiveActions
import dev.raticode.mobile.ui.ComputerRemoteContent
import androidx.compose.ui.graphics.asImageBitmap
import dev.raticode.mobile.ui.RaticodeTheme
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import kotlin.concurrent.thread

/**
 * The phone as RT Computer Use's remote. A stand-in desktop holds one of Rem's actions on its gate, as computer-control.cjs
 * does, until an answer arrives; it answers computer.status and computer.control exactly as the desktop does
 * (tests/unit/test_computer_remote.py checks the desktop side against the same shape). Allow on the phone lets the held
 * action go on; Deny keeps it from running; Stop ends Rem's access; Resume follows a takeover.
 * Screenshots go to /data/local/tmp/raticode-computer-remote-*.png.
 */
class ComputerRemoteUiTest {
    @get:Rule val compose = createComposeRule()

    private fun screenshot(name: String) {
        compose.waitForIdle()
        Screenshots.take("raticode-computer-remote-$name.png")
    }

    /** The desktop's RT Computer Use service, reduced to its gate's held approvals and its admin answers. */
    private class StandInDesktop {
        var connected by mutableStateOf(true)
        var desktopControl by mutableStateOf(true)
        val approvals = linkedMapOf<String, JSONObject>()
        val answers = mutableMapOf<String, String>()
        var active = true
        var paused = false
        var status = "Rem is using your computer."
        private val waits = mutableMapOf<String, CountDownLatch>()

        /** Rem's action waits on the gate for [text]; the returned latch opens when the user answers. */
        fun hold(id: String, kind: String, app: String, text: String, choices: List<String> = emptyList()): CountDownLatch {
            approvals[id] = JSONObject().put("id", id).put("kind", kind).put("app", app).put("text", text).put("choices", JSONArray(choices))
            status = if (kind == "question") "Rem has a question." else "Rem is waiting for your OK."
            return CountDownLatch(1).also { waits[id] = it }
        }

        fun status(): JSONObject = if (!active) JSONObject().put("supported", true).put("reason", "").put("active", false)
        else JSONObject().put("supported", true).put("reason", "").put("active", true).put("label", "Rem").put("status", status)
            .put("paused", paused).put("steps", 3).put("thread_id", "thread-computer-1").put("approvals", JSONArray(approvals.values.toList()))

        /** computer.control, as the desktop's backend relays it to the window. */
        fun control(params: JSONObject): JSONObject {
            when (params.getString("control")) {
                "answer" -> {
                    val id = params.getString("approval_id")
                    approvals.remove(id) ?: error("already answered")
                    answers[id] = params.getString("value")
                    status = "Rem is using your computer."
                    waits.remove(id)?.countDown()
                }
                "resume" -> paused = false
                "stop" -> { active = false; approvals.clear(); waits.values.forEach { it.countDown() }; waits.clear() }
            }
            return status()
        }
    }

    private fun view(json: JSONObject) = DesktopViews.parse(ComputerRemote.STATUS, json) as ComputerRemote.View

    /** The card wired to [desktop]: each tap goes to it and its answer redraws the card, as LiveClient's result does. */
    private fun show(desktop: StandInDesktop, sent: MutableList<JSONObject>, opened: MutableList<String> = mutableListOf(),
                     delayed: MutableList<() -> Unit>? = null) {
        var shown by mutableStateOf(view(desktop.status()))
        val requests = ComputerRemote.Requests()
        compose.setContent {
            RaticodeTheme(darkTheme = true) {
                // Below the status bar, as LiveScreen's page column places it.
                Surface(Modifier.fillMaxSize()) {
                    Column(Modifier.safeDrawingPadding()) {
                        ComputerRemoteContent(shown, desktop.connected, desktop.desktopControl, requests, onOpenThread = { opened += it }) { op, params ->
                            assertEquals(ComputerRemote.CONTROL, op)
                            val request = "request-${sent.size}"
                            if (requests.start(request, params)) {
                                sent += params
                                val reply = view(desktop.control(params))
                                val deliver = { if (requests.finish(request, true)) shown = reply }
                                if (delayed == null) deliver() else delayed.add(deliver)
                            }
                        }
                    }
                }
            }
        }
    }

    @Test fun stopGoesThroughOnceBeforeTheAnswerComesBack() {
        val desktop = StandInDesktop()
        desktop.hold("a1", "app", "Firefox", "Let Rem use Firefox?")
        val sent = mutableListOf<JSONObject>()
        val replies = mutableListOf<() -> Unit>()
        show(desktop, sent, delayed = replies)

        compose.onNodeWithTag("computerAnswer-a1-allow").performClick()
        compose.onNodeWithTag("computerAnswer-a1-allow").assertIsNotEnabled()
        compose.onNodeWithTag("computerAnswer-a1-deny").assertIsNotEnabled()
        val stop = compose.onNodeWithTag("computerRemoteStop")
        stop.assertIsEnabled()
        screenshot("answer-pending")
        stop.performClick()
        stop.assertIsNotEnabled().performTouchInput { click() }
        compose.waitForIdle()
        assertEquals(listOf("answer", "stop"), sent.map { it.getString("control") })
        assertFalse(desktop.active)
        screenshot("stop-pending")

        compose.runOnIdle { replies[1]() }
        compose.onNodeWithTag("computerRemote").assertDoesNotExist()
        compose.runOnIdle { replies[0]() }
        compose.onNodeWithTag("computerRemote").assertDoesNotExist()
    }

    @Test fun stopRequiresConnectionAndPermissionEvenDuringResume() {
        val desktop = StandInDesktop().apply { paused = true }
        val sent = mutableListOf<JSONObject>()
        val replies = mutableListOf<() -> Unit>()
        show(desktop, sent, delayed = replies)
        val resume = compose.onNodeWithTag("computerRemoteResume")
        val stop = compose.onNodeWithTag("computerRemoteStop")
        resume.performClick()
        resume.assertIsNotEnabled()
        stop.assertIsEnabled()
        compose.runOnIdle { desktop.connected = false }
        stop.assertIsNotEnabled().performTouchInput { click() }
        compose.runOnIdle { desktop.connected = true; desktop.desktopControl = false }
        stop.assertIsNotEnabled().performTouchInput { click() }
        compose.runOnIdle { desktop.desktopControl = true }
        stop.assertIsEnabled().performClick()
        compose.runOnIdle { replies[0]() }
        stop.assertIsNotEnabled()
        resume.assertIsNotEnabled()
        assertEquals(listOf("resume", "stop"), sent.map { it.getString("control") })
        compose.runOnIdle { replies[1]() }
        compose.onNodeWithTag("computerRemote").assertDoesNotExist()
    }

    @Test fun allowOnThePhoneLetsRemsHeldActionGoOn() {
        val desktop = StandInDesktop()
        val gate = desktop.hold("a1", "app", "Firefox", "Let Rem use Firefox?")
        var clicked = false
        val rem = thread { if (gate.await(10, TimeUnit.SECONDS) && desktop.answers["a1"] == "allow") clicked = true }
        val sent = mutableListOf<JSONObject>()
        show(desktop, sent)
        compose.onNodeWithText("Rem is using your computer").assertIsDisplayed()
        compose.onNodeWithText("Let Rem use Firefox?").assertIsDisplayed()
        compose.onNodeWithText("In Firefox").assertIsDisplayed()
        screenshot("waiting")
        assertFalse(clicked)

        compose.onNodeWithTag("computerAnswer-a1-allow").assertTextEquals("Allow").performClick()
        compose.waitForIdle()
        rem.join(10_000)
        assertTrue("Rem's held action went on after Allow on the phone", clicked)
        assertEquals("allow", sent.single().getString("value"))
        assertEquals("a1", sent.single().getString("approval_id"))
        compose.onNodeWithTag("computerApproval-a1").assertDoesNotExist()
        compose.onNodeWithTag("computerRemoteStatus").assertTextEquals("Rem is using your computer.")
        screenshot("allowed")
    }

    @Test fun denyOnThePhoneKeepsTheActionFromRunning() {
        val desktop = StandInDesktop()
        val gate = desktop.hold("a2", "action", "Thunderbird", "Rem wants to: send the email to Sam")
        var sentEmail = false
        val rem = thread { if (gate.await(10, TimeUnit.SECONDS) && desktop.answers["a2"] == "allow") sentEmail = true }
        val sent = mutableListOf<JSONObject>()
        show(desktop, sent)
        compose.onNodeWithTag("computerAnswer-a2-deny").assertTextEquals("Deny").performClick()
        compose.waitForIdle()
        rem.join(10_000)
        assertFalse(sentEmail)
        assertEquals("deny", desktop.answers["a2"])
    }

    @Test fun aQuestionShowsItsChoicesAndSendsTheOneTapped() {
        val desktop = StandInDesktop()
        desktop.paused = true
        desktop.hold("a3", "question", "", "You moved the mouse. Should I keep going?", listOf("Continue", "Stop"))
        val sent = mutableListOf<JSONObject>()
        show(desktop, sent)
        compose.onNodeWithText("You moved the mouse. Should I keep going?").assertIsDisplayed()
        screenshot("question")
        compose.onNodeWithTag("computerAnswer-a3-Continue").performClick()
        compose.waitForIdle()
        assertEquals("Continue", desktop.answers["a3"])
    }

    @Test fun resumeAfterATakeoverAndStopEndRemsTurn() {
        val desktop = StandInDesktop()
        desktop.paused = true
        val sent = mutableListOf<JSONObject>()
        val opened = mutableListOf<String>()
        show(desktop, sent, opened)
        compose.onNodeWithTag("computerRemoteStatus").assertTextEquals("You paused Rem. Tap Resume to give control back.")
        screenshot("paused")
        compose.onNodeWithTag("computerRemoteResume").performClick()
        compose.waitForIdle()
        assertFalse(desktop.paused)
        compose.onNodeWithTag("computerRemoteResume").assertDoesNotExist()

        compose.onNodeWithTag("computerRemoteOpen").performClick()
        assertEquals(listOf("thread-computer-1"), opened)

        compose.onNodeWithTag("computerRemoteStop").performClick()
        compose.waitForIdle()
        assertEquals(listOf("resume", "stop"), sent.map { it.getString("control") })
        assertFalse(desktop.active)
        compose.onNodeWithTag("computerRemote").assertDoesNotExist()
    }

    /** A stand-in for the masked still the computer sends: a dark desktop with a browser window and a blacked-out app. */
    private fun screen() = android.graphics.Bitmap.createBitmap(640, 400, android.graphics.Bitmap.Config.ARGB_8888).also { bitmap ->
        val canvas = android.graphics.Canvas(bitmap)
        val paint = android.graphics.Paint()
        canvas.drawColor(0xFF1F2A3A.toInt())
        paint.color = 0xFFF2F2F2.toInt(); canvas.drawRect(40f, 40f, 420f, 340f, paint)
        paint.color = 0xFFE5492D.toInt(); canvas.drawRect(40f, 40f, 420f, 70f, paint)
        paint.color = 0xFF2A2A2A.toInt(); canvas.drawRect(450f, 80f, 610f, 300f, paint)
        paint.color = 0xFF3B82F6.toInt(); canvas.drawRect(70f, 110f, 390f, 260f, paint)
    }.asImageBitmap()

    private fun liveView(extra: JSONObject.() -> Unit = {}) = view(JSONObject().put("supported", true).put("active", true).put("label", "Rem")
        .put("status", "Rem is looking at your screen.").put("steps", 2).put("thread_id", "thread-computer-1").put("session", "voice-1")
        .put("voice", "listening").put("voice_status", "Listening").put("voice_source", "phone").put("can_start", false).put("preview", true)
        .put("wake_word", "computer")
        .put("queue", JSONArray().put(JSONObject().put("text", "Go to YouTube Music in Firefox and play deadmau5").put("running", true))
            .put(JSONObject().put("text", "Turn the volume down").put("running", false)))
        .put("reply", "Firefox is open on YouTube Music.").apply(extra))

    @Test fun liveVoiceFromThePhoneShowsTheQueueRemsReplyAndTheScreen() {
        val sent = mutableListOf<JSONObject>()
        var stopped = 0
        var previewShown by mutableStateOf(true)
        val picture = screen()
        compose.setContent {
            RaticodeTheme(darkTheme = true) {
                Surface(Modifier.fillMaxSize()) {
                    Column(Modifier.safeDrawingPadding()) {
                        ComputerRemoteContent(liveView(), connected = true, desktopControl = true, requests = ComputerRemote.Requests(),
                            live = ComputerLiveActions(ComputerMicMode.VOICE, picture, previewShown, onTalk = {}, onStopTalking = { stopped++ },
                                onWake = {}, onPreview = { previewShown = it })) { _, params -> sent += params }
                    }
                }
            }
        }
        compose.onNodeWithTag("computerRemoteVoice").assertTextEquals("Phone mic on · Listening")
        compose.onNodeWithText("Now").assertIsDisplayed()
        compose.onNodeWithText("Turn the volume down").assertIsDisplayed()
        compose.onNodeWithTag("computerReply").assertTextEquals("Firefox is open on YouTube Music.")
        compose.onNodeWithContentDescription("Your computer's screen").assertIsDisplayed()
        screenshot("live-listening")

        compose.onNodeWithTag("computerQueueClear").performClick()
        compose.onNodeWithTag("computerTalkStop").performClick()
        compose.waitForIdle()
        assertEquals(listOf("clear_queue"), sent.map { it.getString("control") })
        assertEquals(1, stopped)
        compose.onNodeWithTag("computerPreviewToggle").performClick()
        compose.waitForIdle()
        compose.onNodeWithContentDescription("Your computer's screen").assertDoesNotExist()
        compose.onNodeWithText("Show screen").assertIsDisplayed()
    }

    @Test fun whileIdleThePhoneCanStartLiveVoiceOrListenForTheWakeWord() {
        var talked = 0
        val wake = mutableListOf<Boolean>()
        var mic by mutableStateOf(ComputerMicMode.OFF)
        val idle = view(JSONObject().put("supported", true).put("active", false).put("can_start", true).put("wake_word", "computer"))
        compose.setContent {
            RaticodeTheme(darkTheme = true) {
                Surface(Modifier.fillMaxSize()) {
                    Column(Modifier.safeDrawingPadding()) {
                        ComputerRemoteContent(idle, connected = true, desktopControl = true, requests = ComputerRemote.Requests(),
                            live = ComputerLiveActions(mic, null, false, onTalk = { talked++ }, onStopTalking = {},
                                onWake = { wake += it; mic = if (it) ComputerMicMode.WAKE else ComputerMicMode.OFF }, onPreview = {})) { _, _ -> }
                        // Without the live channel (an older desktop) an idle computer shows nothing, as before.
                        ComputerRemoteContent(idle, connected = true, desktopControl = true, requests = ComputerRemote.Requests()) { _, _ -> }
                    }
                }
            }
        }
        compose.onNodeWithText("RT Computer Use is ready").assertIsDisplayed()
        compose.onAllNodesWithTag("computerReady").assertCountEquals(1)
        screenshot("live-ready")
        compose.onNodeWithTag("computerTalk").performClick()
        assertEquals(1, talked)
        compose.onNodeWithText("Listen for “computer”").performClick()
        compose.waitForIdle()
        compose.onNodeWithTag("computerReadyStatus").assertTextEquals("Say “computer” and your request.")
        compose.onNodeWithTag("computerTalk").assertDoesNotExist()
        screenshot("live-wake")
        compose.onNodeWithText("Stop listening for “computer”").performClick()
        compose.waitForIdle()
        assertEquals(listOf(true, false), wake)
    }

    @Test fun anOlderDesktopsCardHasNoLiveControls() {
        compose.setContent {
            RaticodeTheme(darkTheme = true) {
                ComputerRemoteContent(liveView(), connected = true, desktopControl = true, requests = ComputerRemote.Requests()) { _, _ -> }
            }
        }
        compose.onNodeWithTag("computerRemote").assertIsDisplayed()
        compose.onNodeWithTag("computerQueue").assertDoesNotExist()
        compose.onNodeWithTag("computerTalk").assertDoesNotExist()
        compose.onNodeWithTag("computerPreviewToggle").assertDoesNotExist()
    }
}
