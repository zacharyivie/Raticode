package dev.raticode.mobile

import android.app.Application
import androidx.activity.compose.setContent
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.lifecycle.ViewModelStore
import androidx.test.platform.app.InstrumentationRegistry
import dev.raticode.mobile.live.ComputerMicMode
import dev.raticode.mobile.live.ComputerRemote
import dev.raticode.mobile.live.DeviceStore
import dev.raticode.mobile.live.LiveClient
import dev.raticode.mobile.live.WakePrefs
import dev.raticode.mobile.ui.LiveScreen
import dev.raticode.mobile.ui.RaticodeTheme
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Rule
import org.junit.Test
import java.io.File

/**
 * The wake word from a phone with its screen off to the desktop, over the real paired connection, against
 * `live-device-fixture.py --workspace --remote --desktop --computer`. The desktop's device code is real; its window is a
 * stand-in that writes down what the phone sent.
 */
class LiveWakeWordTest {
    @get:Rule val compose = createAndroidComposeRule<MainActivity>()
    private val instrumentation = InstrumentationRegistry.getInstrumentation()

    private fun shell(command: String) = instrumentation.uiAutomation.executeShellCommand(command)
        .use { android.os.ParcelFileDescriptor.AutoCloseInputStream(it).readBytes() }
    private fun eventually(what: String, client: LiveClient, seconds: Int = 20, check: () -> Boolean) {
        repeat(seconds * 20) { if (check()) return; Thread.sleep(50) }
        throw AssertionError("Not in time: $what. mic=${client.computerMic} connected=${client.connected} errors=${client.desktopErrors} status=${client.status}")
    }

    @Test fun aRequestSpokenToAPhoneWithItsScreenOffReachesTheComputerAndItsAnswerIsReadAloud() {
        val path = InstrumentationRegistry.getArguments().getString("wakeInvitationFile")
        assumeTrue("Requires disposable fixture with --workspace --remote --desktop --computer", path != null)
        val app = instrumentation.targetContext.applicationContext as Application
        instrumentation.uiAutomation.grantRuntimePermission(app.packageName, android.Manifest.permission.RECORD_AUDIO)
        DeviceStore(app).reset(); WakePrefs.clear(app)
        // The maps app itself stays closed: what would have opened is written down instead.
        val opened = java.util.concurrent.atomic.AtomicReference<String>()
        val maps = object : android.app.Instrumentation.ActivityMonitor() {
            override fun onStartActivity(intent: android.content.Intent) = if (intent.action != android.content.Intent.ACTION_VIEW) null
                else android.app.Instrumentation.ActivityResult(0, null).also { opened.set(intent.dataString) }
        }
        instrumentation.addMonitor(maps)
        val owners = ViewModelStore()
        lateinit var client: LiveClient
        compose.runOnUiThread {
            client = LiveClient(app)
            owners.put("wake", client)
            compose.activity.setContent { RaticodeTheme { LiveScreen(liveClient = client, startPage = "Threads") } }
            client.preview(File(path!!).readText()); client.pair()
        }
        try {
            compose.waitUntil(40_000) { client.connected && client.desktopComputerLive && client.computerWakeWord == "computer" }
            compose.runOnUiThread { client.chooseReadUpdates(true); client.startComputerWake() }
            assertEquals(ComputerMicMode.WAKE, client.computerMic)

            shell("input keyevent KEYCODE_SLEEP"); Thread.sleep(3000)
            assertTrue("the connection stays with the screen off, without background sync", client.connected && !client.backgroundEnabled)

            // Talk nearby without the word stays on the phone.
            WakeSounds.speak(client, WakeSounds.quiet(10) + WakeSounds.clip("speech") + WakeSounds.quiet(20), pace = 40)
            assertEquals(ComputerMicMode.WAKE, client.computerMic)

            // The answer can come, and be read, while this is still speaking.
            val audio = LiveClient::class.java.getDeclaredMethod("getComputerAudio").apply { isAccessible = true }.invoke(client)!!
            val speaker = audio.javaClass.getDeclaredField("speaker").apply { isAccessible = true }
            val read = java.util.concurrent.atomic.AtomicBoolean()
            val watching = java.util.concurrent.atomic.AtomicBoolean(true)
            kotlin.concurrent.thread(isDaemon = true) {
                while (watching.get() && !read.get()) { if ((speaker.get(audio) as? dev.raticode.mobile.voice.RemSpeaker)?.speaking == true) read.set(true); Thread.sleep(20) }
            }
            WakeSounds.speak(client, WakeSounds.clip("computer") + WakeSounds.clip("speech") + WakeSounds.quiet(5), pace = 100)
            eventually("live voice from this phone", client) { client.computerMic == ComputerMicMode.VOICE }
            fun view() = client.desktopViews[ComputerRemote.STATUS] as? ComputerRemote.View
            eventually("the computer's answer", client) { view()?.reply == "Your calendar is open." }
            eventually("the answer is read aloud", client) { read.get() }
            watching.set(false)
            // Rem asks this phone for directions. Locked in a pocket it can't show them, and says so instead of waiting for a tap.
            eventually("why the phone can't show directions", client) { view()?.reply.orEmpty().startsWith("I couldn't reach the unlocked phone.") }
            assertEquals(null, client.phoneTools.review)
            eventually("the wake word again once live voice ended", client) { view()?.voice?.isEmpty() == true && client.computerMic == ComputerMicMode.WAKE }

            // Rem works on without live voice, which can't start again meanwhile. Anything but "stop" is refused aloud...
            assertTrue(view()?.active == true)
            WakeSounds.speak(client, WakeSounds.quiet(10) + WakeSounds.clip("computer") + WakeSounds.clip("speech") + WakeSounds.quiet(5), pace = 100)
            eventually("why the request can't go", client) { client.desktopErrors[ComputerRemote.STATUS].orEmpty().contains("Say “computer, stop”") }
            eventually("the wake word again after a refusal", client) { client.computerMic == ComputerMicMode.WAKE }
            assertTrue(view()?.active == true)
            // ...and "computer, stop" stops Rem, once the phone's own speaker is done: it doesn't listen to itself.
            Thread.sleep(1000)
            eventually("the refusal is read to its end", client) { (speaker.get(audio) as? dev.raticode.mobile.voice.RemSpeaker)?.speaking == false }
            WakeSounds.speak(client, WakeSounds.quiet(20) + WakeSounds.clip("computer") + WakeSounds.clip("stop") + WakeSounds.quiet(15), pace = 100)
            eventually("Rem stopped", client) { view()?.active == false && client.computerMic == ComputerMicMode.WAKE }

            // In the hand, the same request shows the directions to check. Nothing opens without the tap.
            shell("input keyevent KEYCODE_WAKEUP"); shell("wm dismiss-keyguard")
            eventually("the computer is free again", client) { view()?.canStart == true }
            Thread.sleep(1000)
            eventually("the ending is read to its end", client) { (speaker.get(audio) as? dev.raticode.mobile.voice.RemSpeaker)?.speaking == false }
            WakeSounds.speak(client, WakeSounds.quiet(20) + WakeSounds.clip("computer") + WakeSounds.clip("speech") + WakeSounds.quiet(5), pace = 100)
            compose.waitUntil(20_000) { client.phoneTools.review != null }
            compose.onNodeWithText("10 Main Street, Portland").assertIsDisplayed()
            compose.onNodeWithText("Start navigation").assertIsDisplayed()
            Screenshots.take("raticode-wake-directions.png")
            assertEquals(null, opened.get())
            compose.onNodeWithText("Start navigation").performClick()
            eventually("Rem knows the directions opened", client) { view()?.reply == "I opened directions on your phone." }
            assertTrue(opened.get().orEmpty().contains("10%20Main%20Street"))
        } finally {
            instrumentation.removeMonitor(maps)
            shell("input keyevent KEYCODE_WAKEUP")
            compose.runOnUiThread { client.stopComputerListening(); client.disconnect(); owners.clear() }
            WakePrefs.clear(app)
        }
    }
}
