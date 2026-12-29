package dev.raticode.mobile.live

import android.content.Context
import android.media.AudioAttributes
import android.media.AudioDeviceCallback
import android.media.AudioDeviceInfo
import android.media.AudioFormat
import android.media.AudioManager
import android.media.AudioTrack
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import dev.raticode.mobile.voice.RemSpeaker
import dev.raticode.mobile.voice.SpeechText
import kotlin.math.PI
import kotlin.math.min
import kotlin.math.sin

/**
 * Picks what to read aloud from RT Computer Use's states: its short message (the bar's reply), an OK or question it waits
 * for, that the user took control, and that it ended. Not the status line, which changes with every click, and nothing else
 * from Rem's chat. Pure, so it is unit tested.
 */
internal class UpdateReader {
    /** [failed]: Rem didn't get the words, or couldn't do what was asked. */
    data class Update(val words: String, val failed: Boolean = false)

    private var last: ComputerRemote.View? = null
    private val asked = HashSet<String>()
    private var stopped = false

    /** What [view] adds to what was already said, or null. The first state only sets where to start from. */
    fun next(view: ComputerRemote.View): Update? {
        val before = last
        last = view
        if (!view.active) asked.clear()
        if (before == null) { asked += view.approvals.map { it.id }; return null }
        if (!view.active) {
            val said = when { !before.active -> null; stopped -> "Rem stopped."; before.voice.isNotEmpty() -> "Live voice ended."; else -> "Rem is done with your computer." }
            stopped = false
            // Live voice ended with something the user should know, such as a request said right before "stop".
            if (said != null && view.reply.isNotBlank() && view.replyNumber != before.replyNumber)
                return Update(SpeechText.forSpeech(view.reply, LIMIT), view.failed)
            return said?.let { Update(it) }
        }
        val parts = mutableListOf<String>()
        val newReply = view.reply.isNotBlank() && (view.reply != before.reply || view.replyNumber != before.replyNumber || view.session != before.session)
        if (newReply) parts += SpeechText.forSpeech(view.reply, LIMIT)
        if (view.paused && !before.paused) parts += "You have control. " + spoken(view, "continue when Rem can go on", "Tap Resume on the phone's card or the computer when Rem can go on.")
        view.approvals.filter { asked.add(it.id) }.forEach { parts += question(view, it) }
        val words = parts.filter { it.isNotBlank() }.joinToString(" ")
        return if (words.isEmpty()) null else Update(words, failed = newReply && view.failed)
    }

    /** Starts over: the next state is where to start from. */
    fun clear() { last = null; asked.clear(); stopped = false }

    /** The user is stopping Rem from this phone ([on]), so its end is said as that; off again when that failed. */
    fun stopping(on: Boolean) { stopped = on }

    /** How to answer: aloud while live voice hears this phone, after the wake word while it's muted, else [byHand]. */
    private fun spoken(view: ComputerRemote.View, answer: String, byHand: String) = when {
        !view.phoneListening -> byHand
        view.muted && view.wakeWord.isNotEmpty() -> "Say ${view.wakeWord}, then $answer."
        else -> "Say $answer."
    }

    private fun question(view: ComputerRemote.View, approval: ComputerRemote.Approval): String {
        val text = SpeechText.forSpeech(approval.text, LIMIT).trimEnd('.', '…')
        val end = if (text.lastOrNull() in setOf('?', '!')) "" else "."
        val how = when (approval.click) {
            ComputerRemote.ANY -> "This choice can't be made by voice. It needs a tap on the phone's card or a click on the computer."
            ComputerRemote.ALLOW -> spoken(view, "no to refuse, or allow it on the phone's card or the computer", BY_HAND)
            else -> spoken(view, if (approval.question) approval.choices.joinToString(" or ") else "yes or no", BY_HAND)
        }
        return (if (approval.question) "Rem asks: " else "Rem needs your OK: ") + "$text$end $how"
    }

    companion object {
        /** About 20 seconds of speech: an update, not an article. */
        const val LIMIT = 300
        private const val BY_HAND = "Answer on the phone's card or the computer."
    }
}

/** Short sounds for someone who isn't looking at the phone. */
internal enum class ComputerTone(private vararg val notes: Int) {
    /** The wake word was heard: keep talking. */
    HEARD(880),
    /** Live voice ended; the phone listens for the wake word again. */
    ENDED(660, 440),
    /** The words didn't get through. */
    FAILED(300, 0, 300);

    /** 16-bit mono samples at [RATE], each note faded in and out so it doesn't click. */
    fun samples(): ShortArray {
        val length = RATE * NOTE_MS / 1000
        val fade = length / 6
        return ShortArray(length * notes.size) { index ->
            val at = index % length
            val volume = min(1.0, min(at, length - 1 - at) / fade.toDouble())
            (sin(2 * PI * notes[index / length] * at / RATE) * volume * 0.35 * Short.MAX_VALUE).toInt().toShort()
        }
    }

    companion object { const val RATE = 22_050; const val NOTE_MS = 110 }
}

/**
 * What this phone plays while it listens for RT Computer Use: the tones, and the updates with an offline voice when the user
 * turned them on. Through a headset when one is connected, else the phone's speaker. Main thread, except [echoes].
 */
internal class ComputerAudio(private val context: Context) {
    private val audio = context.getSystemService(AudioManager::class.java)
    @Volatile private var speaker: RemSpeaker? = null
    /** The headset's call channel carries the microphone, so what is played has to go there too. */
    private var call = false
    @Volatile private var playingUntil = 0L
    private var closing = false
    /** Updates about to be said, behind the failure tone. */
    private var waiting = 0
    private val main = Handler(Looper.getMainLooper())

    /** Sound the phone's own speaker makes now would come back through the microphone. A headset's doesn't. */
    fun echoes(): Boolean {
        if (speaker?.sounding == true) playingUntil = SystemClock.elapsedRealtime() + ECHO_TAIL_MS
        return SystemClock.elapsedRealtime() < playingUntil && !headset()
    }

    fun play(tone: ComputerTone) {
        val samples = tone.samples()
        val millis = samples.size * 1000L / ComputerTone.RATE
        runCatching {
            val track = AudioTrack.Builder().setAudioAttributes(attributes(AudioAttributes.CONTENT_TYPE_SONIFICATION))
                .setAudioFormat(AudioFormat.Builder().setSampleRate(ComputerTone.RATE).setEncoding(AudioFormat.ENCODING_PCM_16BIT)
                    .setChannelMask(AudioFormat.CHANNEL_OUT_MONO).build())
                .setTransferMode(AudioTrack.MODE_STATIC).setBufferSizeInBytes(samples.size * 2).build()
            track.write(samples, 0, samples.size)
            track.play()
            // The wake word's tone is short and quiet, and the user is talking over it: it doesn't hold the microphone back.
            if (tone != ComputerTone.HEARD) playingUntil = SystemClock.elapsedRealtime() + millis + ECHO_TAIL_MS
            main.postDelayed({ track.release() }, millis + 500)
        }
    }

    /** [failed] plays the failure tone first, so it's heard even without an offline voice. */
    fun tell(update: UpdateReader.Update, aloud: Boolean) {
        if (update.failed) play(ComputerTone.FAILED)
        if (!aloud) return
        waiting++
        main.postDelayed({ waiting--; say(update.words) }, if (update.failed) 450 else 0)
    }

    private fun say(text: String) {
        // Words that couldn't be spoken are on the phone's card; the tone says there is something to look at.
        val voice = speaker ?: RemSpeaker(context, ownSound = true, onLost = { play(ComputerTone.FAILED) }).also { speaker = it }
        voice.use(attributes(AudioAttributes.CONTENT_TYPE_SPEECH))
        voice.speak(text)
    }

    fun quiet() { speaker?.stop() }

    /** Lets what is being said finish, then lets the voice and the headset go. */
    fun close() {
        closing = true
        fun check(left: Int) {
            if (!closing) return
            val voice = speaker
            if (left > 0 && (waiting > 0 || voice != null && (voice.ready == null || voice.speaking))) { main.postDelayed({ check(left - 1) }, 500); return }
            voice?.shutdown(); speaker = null; useHeadsetMic(false)
        }
        check(CLOSE_CHECKS)
    }

    /**
     * Opens ([on]) or closes a Bluetooth headset's microphone. Bluetooth carries a headset's microphone only on its call
     * channel, so music sounds like a phone call meanwhile. Returns whether the headset's microphone is in use. A wired
     * or USB headset's microphone needs nothing: Android records from it by itself.
     */
    fun useHeadsetMic(on: Boolean): Boolean {
        if (on) closing = false
        if (Build.VERSION.SDK_INT < 31) return false
        val headset = if (on) runCatching { audio.availableCommunicationDevices.firstOrNull { it.type in CALL_HEADSETS } }.getOrNull() else null
        if (headset != null) {
            audio.mode = AudioManager.MODE_IN_COMMUNICATION
            if (runCatching { audio.setCommunicationDevice(headset) }.getOrDefault(false)) { call = true; return true }
        }
        if (call || headset != null) { audio.clearCommunicationDevice(); audio.mode = AudioManager.MODE_NORMAL }
        call = false
        return false
    }

    /** Calls [changed] on the main thread when a headset connects or leaves. Returns what stops it. */
    fun watchHeadsets(changed: () -> Unit): () -> Unit {
        val callback = object : AudioDeviceCallback() {
            // Android reports the devices already there first.
            private var known = false
            override fun onAudioDevicesAdded(added: Array<out AudioDeviceInfo>) { if (known && added.any { it.type in CALL_HEADSETS }) changed(); known = true }
            override fun onAudioDevicesRemoved(removed: Array<out AudioDeviceInfo>) { if (removed.any { it.type in CALL_HEADSETS }) changed() }
        }
        audio.registerAudioDeviceCallback(callback, main)
        return { audio.unregisterAudioDeviceCallback(callback) }
    }

    private fun headset() = audio.getDevices(AudioManager.GET_DEVICES_OUTPUTS).any { it.type in HEADSETS }

    /** Not the ring or notification volume, so a silenced phone in a pocket still answers. */
    private fun attributes(content: Int) = AudioAttributes.Builder().setContentType(content)
        .setUsage(if (call) AudioAttributes.USAGE_VOICE_COMMUNICATION else AudioAttributes.USAGE_ASSISTANT).build()

    private companion object {
        const val ECHO_TAIL_MS = 400L
        /** A minute of half seconds. */
        const val CLOSE_CHECKS = 120
        val CALL_HEADSETS = setOf(AudioDeviceInfo.TYPE_BLUETOOTH_SCO, AudioDeviceInfo.TYPE_BLE_HEADSET)
        val HEADSETS = CALL_HEADSETS + setOf(AudioDeviceInfo.TYPE_BLUETOOTH_A2DP, AudioDeviceInfo.TYPE_WIRED_HEADSET,
            AudioDeviceInfo.TYPE_WIRED_HEADPHONES, AudioDeviceInfo.TYPE_USB_HEADSET, AudioDeviceInfo.TYPE_HEARING_AID)
    }
}
