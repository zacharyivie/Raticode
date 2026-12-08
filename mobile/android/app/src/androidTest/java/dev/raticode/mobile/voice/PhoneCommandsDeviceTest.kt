package dev.raticode.mobile.voice

import android.Manifest
import android.app.Application
import android.content.Context
import androidx.test.platform.app.InstrumentationRegistry
import dev.raticode.mobile.live.PeopleStore
import dev.raticode.mobile.live.PhonePeople
import dev.raticode.mobile.live.PickedContact
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import java.util.Collections

/**
 * Voice mode's phone commands against Android itself, on an emulator only: its modem simulates calls and texts, so
 * nothing reaches a real phone. Saved people are synthetic (555-010-xxxx). The words go straight to the controller, as
 * Send does after speech; no desktop is paired, so anything that wrongly went to Rem would show as a send to it.
 */
class PhoneCommandsDeviceTest {
    private val instrumentation = InstrumentationRegistry.getInstrumentation()
    private val app get() = instrumentation.targetContext.applicationContext as Application
    private lateinit var controller: VoiceController
    private lateinit var realLock: () -> Boolean

    /**
     * Stands in for Telecom and SMS where a test must prove nothing went out: it records every call and text it was
     * asked to place, and places none. Emergency numbers are still Android's own answer.
     */
    private class RecordingEffects(context: Context) : PhoneEffects(context, { true }) {
        var telephony = true
        var callAllowed = true
        var textAllowed = true
        var callProblem: String? = null
        val calls: MutableList<String> = Collections.synchronizedList(mutableListOf())
        val texts: MutableList<String> = Collections.synchronizedList(mutableListOf())
        override fun hasTelephony() = telephony
        override fun canCall() = callAllowed
        override fun canText() = textAllowed
        override fun placeCall(number: String): String? { calls += number; return callProblem }
        override fun sendText(number: String, body: String, done: (String?) -> Unit) { texts += number; done(null) }
    }

    private fun recording(): RecordingEffects {
        val fake = RecordingEffects(app)
        instrumentation.runOnMainSync { controller.effects = fake }
        return fake
    }

    @Before fun setUp() {
        instrumentation.uiAutomation.grantRuntimePermission(app.packageName, Manifest.permission.CALL_PHONE)
        instrumentation.uiAutomation.grantRuntimePermission(app.packageName, Manifest.permission.SEND_SMS)
        instrumentation.runOnMainSync {
            controller = VoiceRuntime.controller(app)
            realLock = controller.locked
            // Direct texts need the assistant role. Swapping the real role from inside the test process can end it,
            // so the role check is stood in for here.
            controller.effects = PhoneEffects(app) { true }
            controller.attach()
            PeopleStore.load(app)
            PeopleStore.update(app) { emptyList() }
            PeopleStore.update(app) {
                var people = PhonePeople.remember(it, PickedContact("Test Emily", "555-010-0001", "Mobile", ""), "emily", 1)
                people = PhonePeople.remember(people, PickedContact("Test Baby Bro", "555-010-0002", "Mobile", ""), "brother", 2)
                PhonePeople.remember(people, PickedContact("Test Big Bro", "555-010-0003", "Work", ""), "brother", 3)
            }
        }
    }

    @After fun tearDown() {
        // Hangs up a call a test placed. With no call, End call puts the phone to sleep instead, which would leave every
        // later test in the run without a screen, so wake it again.
        shell("input keyevent KEYCODE_ENDCALL")
        shell("input keyevent KEYCODE_WAKEUP"); shell("wm dismiss-keyguard")
        instrumentation.runOnMainSync {
            controller.cancel(); controller.locked = realLock; PeopleStore.update(app) { emptyList() }; controller.detach()
        }
    }

    private fun shell(command: String): String = instrumentation.uiAutomation.executeShellCommand(command).use {
        android.os.ParcelFileDescriptor.AutoCloseInputStream(it).readBytes().toString(Charsets.UTF_8)
    }

    private fun outgoing(): Int = Regex("\\(MO - outgoing\\)").findAll(shell("dumpsys telecom")).count()

    private fun state(): VoiceState { var s: VoiceState = VoiceState.Idle; instrumentation.runOnMainSync { s = controller.state }; return s }
    private fun step(): CommandStep? = (state() as? VoiceState.Command)?.step

    private fun waitFor(what: String, timeout: Long = 15_000, condition: () -> Boolean) {
        val end = System.currentTimeMillis() + timeout
        while (System.currentTimeMillis() < end) { if (condition()) return; Thread.sleep(100) }
        throw AssertionError("$what; state=${state()}")
    }

    @Test fun textsGoStraightThroughTidiedAfterTheCountdown() {
        instrumentation.runOnMainSync { controller.send("Text Emily um i'm running late what the f***") }
        val countdown = step() as CommandStep.Countdown
        assertFalse(countdown.call)
        assertEquals("Test Emily · Mobile", countdown.who)
        assertEquals("I'm running late what the fuck.", countdown.body)
        waitFor("text sent") { (step() as? CommandStep.Done)?.text == "Sent to Test Emily · Mobile." }
        // The system recorded it as a sent text, as it does for any app's text.
        val sent = shell("content query --uri content://sms/sent --projection address:body")
        assertTrue(sent, sent.contains("5550100001") || sent.contains("555-010-0001") || sent.contains("running late"))
    }

    @Test fun withoutTheAssistantRoleATextOpensAsADraft() {
        instrumentation.runOnMainSync {
            controller.effects = PhoneEffects(app) { false }
            controller.send("Text Emily I'm running late")
        }
        val launch = step() as CommandStep.Launch
        assertEquals(VoiceController.NOT_ASSISTANT_DRAFT, launch.doing)
        instrumentation.runOnMainSync { controller.cancel() }
    }

    @Test fun callsArePlacedAfterTheCountdown() {
        val before = outgoing()
        instrumentation.runOnMainSync { controller.send("A call Emily.") }
        assertTrue(step() is CommandStep.Countdown)
        waitFor("call placed") { (step() as? CommandStep.Done)?.text == "Calling Test Emily · Mobile." }
        // Telecom records a new outgoing call through the phone's own service; it redacts the number in its log.
        waitFor("telecom has the call") { outgoing() > before }
    }

    @Test fun cancellingStopsTheText() {
        instrumentation.runOnMainSync { controller.send("text emily cancel me") }
        assertTrue(step() is CommandStep.Countdown)
        instrumentation.runOnMainSync { controller.cancel() }
        Thread.sleep(CommandPlan.TEXT_MS + 500)
        assertEquals(VoiceState.Idle, state())
        assertFalse(shell("content query --uri content://sms/sent --projection body").contains("Cancel me"))
    }

    @Test fun twoBrothersAskWhichAndUnknownNamesAskForAContact() {
        instrumentation.runOnMainSync { controller.send("call my brother") }
        val choose = step() as CommandStep.Choose
        assertEquals(listOf("Test Big Bro", "Test Baby Bro"), choose.people.map { it.contactName })
        instrumentation.runOnMainSync { controller.cancel(); controller.send("text jordan hello") }
        assertTrue(step() is CommandStep.Pick)
    }

    @Test fun deviceCommandsAndQuestionsWorkWithoutTheDesktop() {
        instrumentation.runOnMainSync { controller.send("what time is it") }
        assertTrue((step() as CommandStep.Done).text.startsWith("It's "))
        instrumentation.runOnMainSync { controller.send("turn the volume up") }
        assertTrue((step() as? CommandStep.Done)?.text?.startsWith("Volume at") == true)
        instrumentation.runOnMainSync { controller.send("how much battery do I have") }
        assertTrue((step() as CommandStep.Done).text.startsWith("Your battery is at"))
    }

    @Test fun remsSuggestionsNeverCallOrText() {
        val before = outgoing()
        // A suggestion chip Rem wrote, tapped under its reply: it goes to Rem as a message (unpaired here), not a call.
        instrumentation.runOnMainSync { controller.sendSuggestion("Call Emily") }
        assertFalse(state().toString(), state() is VoiceState.Command)
        instrumentation.runOnMainSync { controller.sendSuggestion("Text Emily I'm here") }
        assertFalse(state().toString(), state() is VoiceState.Command)
        // Neither became a command, so no countdown is waiting to place anything.
        assertEquals(before, outgoing())
        assertFalse(shell("content query --uri content://sms/sent --projection body").contains("I'm here"))
    }

    @Test fun bareWordsStillGoToRem() {
        for (said in listOf("Okay, continue", "stop", "next", "mute")) {
            instrumentation.runOnMainSync { controller.cancel(); controller.send(said) }
            assertFalse(said + " " + state(), state() is VoiceState.Command)
        }
    }

    @Test fun ordinaryRequestsStillGoToRem() {
        instrumentation.runOnMainSync { controller.send("Call Emily and tell her the build is done") }
        // Not a phone command: it heads for the desktop (unpaired here), never a call.
        assertFalse(state() is VoiceState.Command)
    }

    @Test fun emergencyNumbersOpenTheDialerAndAreNeverCalled() {
        val fake = recording()
        instrumentation.runOnMainSync { controller.send("Call 911") }
        val launch = step() as CommandStep.Launch
        assertEquals(CommandPlan.EMERGENCY, launch.doing)
        assertEquals(CommandPlan.fallback(true, "911", ""), launch.spec)
        Thread.sleep(CommandPlan.CALL_MS + 500)
        assertEquals(launch, step())
        assertEquals(emptyList<String>(), fake.calls.toList())
        assertEquals(emptyList<String>(), fake.texts.toList())
    }

    @Test fun aCountdownThatEndsOnALockedPhoneWaitsForTheUnlock() {
        val fake = recording()
        for (said in listOf("Call Emily", "Text Emily I'm running late")) {
            instrumentation.runOnMainSync { controller.locked = realLock; controller.cancel(); controller.send(said) }
            assertTrue(said + " " + state(), step() is CommandStep.Countdown)
            // The phone locks while the countdown runs.
            instrumentation.runOnMainSync { controller.locked = { true } }
            waitFor("$said waits for the unlock") { state() is VoiceState.NeedsUnlock }
        }
        Thread.sleep(500)
        assertTrue(state().toString(), state() is VoiceState.NeedsUnlock)
        assertEquals(emptyList<String>(), fake.calls.toList())
        assertEquals(emptyList<String>(), fake.texts.toList())
    }

    @Test fun aMissingPermissionAsksAndARefusalOpensTheDialerOrADraft() {
        val fake = recording()
        fake.callAllowed = false
        fake.textAllowed = false
        instrumentation.runOnMainSync { controller.send("Call Emily") }
        val callAsk = step() as CommandStep.NeedsPermission
        assertTrue(callAsk.call)
        assertEquals("Test Emily · Mobile", callAsk.who)
        instrumentation.runOnMainSync { controller.permissionAnswered(false) }
        val dialer = step() as CommandStep.Launch
        assertTrue(dialer.doing, dialer.doing.startsWith("Calling isn't allowed"))
        assertEquals(CommandPlan.fallback(true, callAsk.number, ""), dialer.spec)

        instrumentation.runOnMainSync { controller.cancel(); controller.send("Text Emily I'm running late") }
        val textAsk = step() as CommandStep.NeedsPermission
        assertFalse(textAsk.call)
        assertEquals("Test Emily · Mobile", textAsk.who)
        assertTrue(textAsk.body, textAsk.body.startsWith("I'm running late"))
        instrumentation.runOnMainSync { controller.permissionAnswered(false) }
        val draft = step() as CommandStep.Launch
        assertTrue(draft.doing, draft.doing.startsWith("Texting isn't allowed"))
        assertEquals(CommandPlan.fallback(false, textAsk.number, textAsk.body), draft.spec)
        assertEquals(emptyList<String>(), fake.calls.toList())
        assertEquals(emptyList<String>(), fake.texts.toList())
    }

    @Test fun aPhoneWithoutTelephonySaysSo() {
        val fake = recording()
        fake.telephony = false
        instrumentation.runOnMainSync { controller.send("Call Emily") }
        assertEquals(CommandStep.Problem(PhoneEffects.NO_PHONE), step())
        instrumentation.runOnMainSync { controller.cancel(); controller.send("Text Emily I'm running late") }
        assertEquals(CommandStep.Problem(PhoneEffects.NO_SMS), step())
        assertEquals(emptyList<String>(), fake.calls.toList())
        assertEquals(emptyList<String>(), fake.texts.toList())
    }

    @Test fun aCallAndroidRefusesOffersTheDialer() {
        val fake = recording()
        fake.callProblem = PhoneEffects.CALL_OFF
        instrumentation.runOnMainSync { controller.send("Call Emily") }
        val countdown = step() as CommandStep.Countdown
        waitFor("the call is refused") { step() is CommandStep.Problem }
        val problem = step() as CommandStep.Problem
        assertEquals(PhoneEffects.CALL_OFF, problem.text)
        assertEquals(CommandPlan.fallback(true, countdown.number, ""), problem.fallback)
        assertEquals(listOf(countdown.number), fake.calls.toList())
    }
}
