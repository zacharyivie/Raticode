package dev.raticode.mobile

import android.app.Application
import android.content.Context
import android.os.Bundle
import android.speech.tts.TextToSpeech
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Surface
import androidx.compose.ui.Modifier
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.unit.dp
import androidx.test.platform.app.InstrumentationRegistry
import dev.raticode.mobile.live.ComputerLive
import dev.raticode.mobile.live.ComputerMicMode
import dev.raticode.mobile.live.ComputerRemote
import dev.raticode.mobile.live.LiveClient
import dev.raticode.mobile.live.SherpaWakeSpotter
import dev.raticode.mobile.live.StopCheck
import dev.raticode.mobile.live.WakeListener
import dev.raticode.mobile.live.WakePrefs
import dev.raticode.mobile.live.WakeSpotter
import dev.raticode.mobile.ui.ComputerRemoteBanner
import dev.raticode.mobile.ui.RaticodeTheme
import dev.raticode.mobile.ui.VoiceAssistantSettings
import dev.raticode.mobile.voice.RemSpeaker
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import java.io.File

/**
 * The wake word on the phone, with the real model and real recordings (androidTest/assets/wake): hearing it, what it does
 * in the client, listening with the screen off, and its settings. Screenshots: /data/local/tmp/raticode-wake-*.png.
 */
class WakeWordDeviceTest {
    @get:Rule val compose = createComposeRule()
    private val instrumentation = InstrumentationRegistry.getInstrumentation()
    private val app = instrumentation.targetContext.applicationContext as Application
    private var client: LiveClient? = null

    @Before fun clean() {
        WakePrefs.clear(app)
        instrumentation.uiAutomation.grantRuntimePermission(app.packageName, android.Manifest.permission.RECORD_AUDIO)
        if (android.os.Build.VERSION.SDK_INT >= 33) instrumentation.uiAutomation.grantRuntimePermission(app.packageName, android.Manifest.permission.POST_NOTIFICATIONS)
    }
    @After fun stop() {
        client?.let { made ->
            compose.runOnUiThread { made.stopComputerListening() }
            // It lets its last sentence finish, which a phone that just started may still be making.
            val audio = LiveClient::class.java.getDeclaredMethod("getComputerAudio").apply { isAccessible = true }.invoke(made)!!
            val speaker = audio.javaClass.getDeclaredField("speaker").apply { isAccessible = true }
            // A sentence behind the failure tone has no speaker yet.
            val waiting = audio.javaClass.getDeclaredField("waiting").apply { isAccessible = true }
            eventually("the client's voice is done", 70) { waiting.getInt(audio) == 0 && speaker.get(audio) == null }
        }
        RemSpeaker.engineFor = ::TextToSpeech; RemSpeaker.queueCheckMs = queueCheck; RemSpeaker.startLimitMs = startLimit; RemSpeaker.queueLimitMs = queueLimit
        WakePrefs.clear(app)
        shell("input keyevent KEYCODE_WAKEUP")
    }

    private fun shell(command: String) = instrumentation.uiAutomation.executeShellCommand(command)
        .let { android.os.ParcelFileDescriptor.AutoCloseInputStream(it).bufferedReader().use { reader -> reader.readText() } }
    @Test fun aPersonSayingComputerWakesItAndOrdinarySpeechDoesnt() {
        val spotter = SherpaWakeSpotter(app, "computer")
        val listener = WakeListener(spotter)
        try {
            for (piece in WakeSounds.clip("speech") + WakeSounds.quiet(15)) assertNull(listener.feed(piece))
            val started = System.nanoTime()
            val said = WakeSounds.quiet(10) + WakeSounds.clip("computer") + WakeSounds.quiet(10)
            val phrase = said.firstNotNullOfOrNull { listener.feed(it) }
            assertNotNull("the wake word was heard", phrase)
            assertTrue("the phrase is about a second: ${phrase!!.size}", phrase.size in 5..22)
            // Faster than real time, or it would fall behind the microphone.
            assertTrue((System.nanoTime() - started) / 1_000_000 < said.size * 100)
            for (piece in WakeSounds.quiet(20)) assertNull(listener.feed(piece))
        } finally { listener.close() }
    }

    @Test fun computerStopIsHeardOnThePhoneAndAnotherRequestIsnt() {
        fun stops(vararg clips: String): Boolean {
            val spotter = SherpaWakeSpotter(app, mapOf(WakeSpotter.STOP to "stop"))
            try {
                val check = StopCheck(spotter)
                val sound = WakeSounds.quiet(3) + clips.flatMap { WakeSounds.clip(it) } + WakeSounds.quiet(40)
                return sound.firstNotNullOf { check.feed(it) }
            } finally { spotter.close() }
        }
        assertTrue(stops("computer", "stop"))
        assertFalse(stops("computer", "speech"))
        assertFalse(stops("computer"))
    }

    private val queueCheck = RemSpeaker.queueCheckMs
    private val startLimit = RemSpeaker.startLimitMs
    private val queueLimit = RemSpeaker.queueLimitMs
    /**
     * Longer than words wait for another app's: just after a phone without a network started, Android's captions can hold the
     * one speech engine for a minute, waiting for an online voice.
     */
    private val queueSeconds = 150
    private fun speechFiles() = app.cacheDir.listFiles { _, name -> name.startsWith("speech-") }.orEmpty()
    private fun files() = speechFiles().size
    private fun playing() = app.getSystemService(android.media.AudioManager::class.java).activePlaybackConfigurations
        .any { it.audioAttributes.contentType == android.media.AudioAttributes.CONTENT_TYPE_SPEECH }
    /** Waits with what the speaker, its files and Android's players say if it doesn't happen. */
    private fun RemSpeaker.eventually(what: String, seconds: Int, check: () -> Boolean) =
        eventually({ "$what (ready=$ready speaking=$speaking sounding=$sounding files=${files()} playing=${playing()})" }, seconds, check)
    private fun quiet() = eventually({ "quiet to start from (files=${files()} playing=${playing()})" }, 60) { !playing() && files() == 0 }

    @Test fun speechIsPlayedByRaticodeItselfToTheEndAndLeavesNoFile() {
        quiet()
        var lost = 0
        val speaker = compose.runOnUiThread { RemSpeaker(app, ownSound = true) { lost++ } }
        try {
            speaker.eventually("the engine is ready", 60) { speaker.ready == true }
            compose.runOnUiThread { speaker.speak("This one is replaced."); speaker.speak("Your calendar is open.") }
            speaker.eventually("Raticode plays the speech", queueSeconds) { speaker.sounding && playing() && files() == 1 }
            assertTrue(speaker.speaking)
            speaker.eventually("it ends", 30) { !speaker.speaking }
            assertEquals(0, files())
            compose.runOnUiThread { speaker.speak("Stopped before it ends, whatever it says.") }
            speaker.eventually("Raticode speaks again", queueSeconds) { speaker.sounding && playing() }
            // Another speaker starting leaves this one's speech alone.
            val other = compose.runOnUiThread { RemSpeaker(app, ownSound = true) }
            assertEquals(1, files())
            compose.runOnUiThread { other.shutdown(); speaker.stop() }
            assertFalse(speaker.speaking || speaker.sounding)
            assertEquals(0, files())
            assertEquals(0, lost)
        } finally { compose.runOnUiThread { speaker.shutdown() } }
    }

    /** The phone's engine, except that it [answer]s a request for speech without making any. */
    private class BrokenEngine(context: Context, ready: OnInitListener, private val answer: Int) : TextToSpeech(context, ready) {
        override fun synthesizeToFile(text: CharSequence, params: Bundle?, file: File, utteranceId: String?) = answer
    }

    @Test fun wordsAnEngineFailsToSpeakAreTriedOnceMoreAndNeverLostInSilence() {
        quiet()
        // Refuses at once, or takes the words and never finishes.
        for (answer in listOf(TextToSpeech.ERROR, TextToSpeech.SUCCESS)) {
            var made = 0; var lost = 0; var broken = 1
            RemSpeaker.engineFor = { context, ready -> if (made++ < broken) BrokenEngine(context, ready, answer) else TextToSpeech(context, ready) }
            RemSpeaker.queueCheckMs = 500
            val speaker = compose.runOnUiThread { RemSpeaker(app, ownSound = true) { lost++ } }
            try {
                speaker.eventually("the engine is ready", 60) { speaker.ready == true }
                // The second engine is the real one, which gets its usual time.
                compose.runOnUiThread { speaker.speak("Your calendar is open."); RemSpeaker.queueCheckMs = queueCheck }
                speaker.eventually("a new engine speaks the same words", 2 * queueSeconds) { speaker.sounding }
                speaker.eventually("they end", 30) { !speaker.speaking }
                assertEquals(listOf(2, 0), listOf(made, lost))

                // Every engine fails: said once, and the microphone isn't held back for speech that never comes.
                broken = 99
                RemSpeaker.queueCheckMs = 500
                compose.runOnUiThread { speaker.shutdown() }
                val hopeless = compose.runOnUiThread { RemSpeaker(app, ownSound = true) { lost++ } }
                compose.runOnUiThread { hopeless.speak("Nobody hears this.") }
                hopeless.eventually("the loss is told", 2 * queueSeconds) { lost == 1 }
                Thread.sleep(3000)
                assertEquals(1, lost)
                assertFalse(hopeless.speaking || hopeless.sounding)
                assertEquals(0, files())
                compose.runOnUiThread { hopeless.shutdown() }
            } finally { compose.runOnUiThread { speaker.shutdown() }; RemSpeaker.queueCheckMs = queueCheck }
        }
    }

    /** The phone's engine while another app's words hold it: it takes these and is busy, without beginning them. */
    private class BusyEngine(context: Context, ready: OnInitListener) : TextToSpeech(context, ready) {
        override fun synthesizeToFile(text: CharSequence, params: Bundle?, file: File, utteranceId: String?) = SUCCESS
        override fun isSpeaking() = true
    }

    @Test fun wordsKeepTheirPlaceBehindAnotherAppsForTheWholeWait() {
        quiet()
        var made = 0; var lost = 0
        RemSpeaker.engineFor = { context, ready -> made++; BusyEngine(context, ready) }
        RemSpeaker.queueCheckMs = 250; RemSpeaker.queueLimitMs = 6000
        // The engine starts well within its limit, which must not count against the wait that follows.
        val speaker = compose.runOnUiThread { RemSpeaker(app, ownSound = true) { lost++ } }
        try {
            speaker.eventually("the engine is ready", 60) { speaker.ready == true }
            compose.runOnUiThread { speaker.shutdown() }
            RemSpeaker.startLimitMs = 3000
            val early = compose.runOnUiThread { RemSpeaker(app, ownSound = true) { lost++ } }
            compose.runOnUiThread { early.speak("Said while the engine starts.") }
            early.eventually("the engine is ready", 20) { early.ready == true }
            made = 0
            // Newer words replace those that wait, and wait their own full time.
            compose.runOnUiThread { early.speak("Newer words."); early.speak("The newest words.") }
            Thread.sleep(4500)
            assertEquals("still waiting, in the same place", listOf(0, 0, true), listOf(made, lost, early.speaking))
            assertFalse("nothing holds the microphone or the music back meanwhile", early.sounding)
            early.eventually("the loss is told after the whole wait", 10) { lost == 1 }
            assertEquals("another start would only lose the place", 0, made)
            assertEquals(speechFiles().joinToString { "${it.name} ${it.length()} bytes ${System.currentTimeMillis() - it.lastModified()} ms old" }, 0, files())
            compose.runOnUiThread { early.shutdown() }
        } finally { compose.runOnUiThread { speaker.shutdown() } }
    }

    @Test fun aPhoneWithoutAnOfflineVoiceSaysSoInsteadOfNothing() {
        val lookup = RemSpeaker.voiceLookup
        var lost = 0
        RemSpeaker.voiceLookup = { null }
        val speaker = compose.runOnUiThread { RemSpeaker(app, ownSound = true) { lost++ } }
        try {
            compose.runOnUiThread { speaker.speak("Your calendar is open.") }
            speaker.eventually("the loss is told", 60) { lost == 1 && speaker.ready == false }
            compose.runOnUiThread { speaker.speak("And this.") }
            speaker.eventually("the next loss is told too", 60) { lost == 2 }
            // A voice installed since is found.
            RemSpeaker.voiceLookup = lookup
            compose.runOnUiThread { speaker.speak("Now it works.") }
            speaker.eventually("the new voice speaks", queueSeconds) { speaker.sounding }
            assertEquals(2, lost)
        } finally { RemSpeaker.voiceLookup = lookup; compose.runOnUiThread { speaker.shutdown() } }
    }

    /** A client that listens, whose microphone the test speaks into. */
    private fun listening(word: String = "computer", connected: Boolean = true): LiveClient {
        val made = compose.runOnUiThread { TestClients.make(app) }
        client = made
        compose.waitUntil(10_000) { made.loaded }
        compose.runOnIdle {
            made.publish("paired", true); made.publish("connected", connected); made.publish("desktopControl", true)
            made.publish("desktopComputerUse", true); made.publish("desktopComputerLive", true)
        }
        made.state { put("active", false); put("can_start", true); put("wake_word", word) }
        compose.waitUntil(5000) { made.computerWakeWord == word }
        return made
    }
    private fun LiveClient.state(fields: JSONObject.() -> Unit) {
        LiveClient::class.java.getDeclaredMethod("receiveLive", JSONObject::class.java).apply { isAccessible = true }
            .invoke(this, JSONObject().put("version", 2).put("type", "live.computer").put("state", JSONObject().put("supported", true).put("reason", "").apply(fields)))
    }
    private fun show(client: LiveClient) = compose.setContent {
        RaticodeTheme(darkTheme = true) { Surface(Modifier.fillMaxSize()) { Column(Modifier.safeDrawingPadding()) {
            ComputerRemoteBanner(client) {}
            // As the Voice assistant page lays them out.
            Column(Modifier.verticalScroll(rememberScrollState()).padding(horizontal = 20.dp, vertical = 8.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) { VoiceAssistantSettings(client) }
        } } }
    }

    @Test fun settingsStartOffAndTheWakeWordListensWithTheScreenOffAndSaysWhenTheComputerIsAway() {
        val client = listening()
        show(client)
        compose.onNodeWithTag("wakeListen").assertIsOff()
        compose.onNodeWithTag("wakeReadUpdates").assertIsOff()
        Screenshots.take("raticode-wake-settings-off.png")
        compose.onNodeWithTag("wakeListen").performClick()
        compose.waitUntil(5000) { client.computerMic == ComputerMicMode.WAKE }
        compose.onNodeWithTag("wakeReadUpdates").performClick()
        compose.waitForIdle()
        compose.onNodeWithTag("wakeListen").assertIsOn()
        compose.onNodeWithTag("computerReadyStatus").assertTextEquals("Listening for “computer”")
        assertTrue(WakePrefs.on(app) && WakePrefs.readUpdates(app))
        Screenshots.take("raticode-wake-settings-on.png")
        instrumentation.uiAutomation.performGlobalAction(android.accessibilityservice.AccessibilityService.GLOBAL_ACTION_NOTIFICATIONS); Thread.sleep(2000)
        Screenshots.take("raticode-wake-notification.png")
        shell("cmd statusbar collapse")

        // Screen off: the service, its microphone and its wake lock stay.
        shell("input keyevent KEYCODE_SLEEP"); Thread.sleep(3000)
        val services = shell("dumpsys activity services ${app.packageName}")
        assertTrue(services, services.contains("ComputerMicService") && services.contains("isForeground=true"))
        assertTrue(shell("dumpsys power").contains("raticode:computer-mic"))
        assertEquals(ComputerMicMode.WAKE, client.computerMic)

        // The real word while no computer is connected: it's heard, waited for, and the user is told.
        WakeSounds.speak(client, WakeSounds.quiet(10) + WakeSounds.clip("computer") + WakeSounds.quiet(10))
        eventually("the wake word was heard") { client.computerMic == ComputerMicMode.STARTING }
        eventually("listening goes on") { client.computerMic == ComputerMicMode.WAKE }
        assertTrue(client.desktopErrors[ComputerRemote.STATUS].orEmpty().contains("can't reach your computer"))
        shell("input keyevent KEYCODE_WAKEUP")

        compose.runOnUiThread { client.stopComputerListening() }
        assertEquals(ComputerMicMode.OFF, client.computerMic)
        assertFalse(WakePrefs.on(app))
        eventually("the microphone's service ended") { !shell("dumpsys activity services ${app.packageName}").contains("ComputerMicService") }
    }

    @Test fun aNewWordFromTheComputerIsUsedAndTurningItOffThereStopsThisPhone() {
        val client = listening()
        compose.runOnUiThread { client.startComputerWake() }
        assertTrue(client.computerWakeOn)
        // With the screen off Android wouldn't start the microphone's service again: it has to keep running.
        shell("input keyevent KEYCODE_SLEEP"); Thread.sleep(2000)
        client.state { put("active", false); put("can_start", true); put("wake_word", "Jarvis") }
        eventually("the new word") { client.computerWakeWord == "Jarvis" }
        assertEquals(ComputerMicMode.WAKE, client.computerMic)
        eventually("the notification names the new word") {
            app.getSystemService(android.app.NotificationManager::class.java).activeNotifications
                .any { it.notification.extras.getString(android.app.Notification.EXTRA_TITLE) == "Listening for “Jarvis”" }
        }
        shell("input keyevent KEYCODE_WAKEUP")
        // The computer's window closing isn't the user turning the word off.
        client.state { put("active", false); put("reason", "Raticode's window on your computer didn't answer.") }
        instrumentation.waitForIdleSync()
        assertTrue(client.computerWakeOn)
        client.state { put("active", false); put("can_start", true); put("wake_word", "") }
        compose.waitUntil(5000) { !client.computerWakeOn }
        assertEquals(ComputerMicMode.OFF, client.computerMic)
        assertTrue(client.desktopErrors[ComputerRemote.STATUS].orEmpty().contains("turned off on your computer"))
        // Another alphabet: said plainly instead of listening for something else.
        client.state { put("active", false); put("can_start", true); put("wake_word", "компьютер") }
        compose.waitUntil(5000) { client.computerWakeWord == "компьютер" }
        compose.runOnUiThread { client.startComputerWake() }
        assertFalse(client.computerWakeOn)
        assertTrue(client.desktopErrors[ComputerRemote.STATUS].orEmpty().contains("letters from A to Z"))
    }

    private fun eventually(what: String, seconds: Int = 15, check: () -> Boolean) = eventually({ what }, seconds, check)
    private fun eventually(what: () -> String, seconds: Int, check: () -> Boolean) {
        repeat(seconds * 10) { if (check()) return; Thread.sleep(100) }
        throw AssertionError("Not in time: ${what()}")
    }
}
