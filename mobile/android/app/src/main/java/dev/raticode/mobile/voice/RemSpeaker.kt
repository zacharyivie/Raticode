package dev.raticode.mobile.voice

import android.content.Context
import android.media.AudioAttributes
import android.media.AudioFocusRequest
import android.media.AudioManager
import android.media.MediaPlayer
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.speech.tts.TextToSpeech
import android.speech.tts.UtteranceProgressListener
import android.speech.tts.Voice
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import java.io.File
import java.util.Locale

/**
 * Reads Rem's replies with an offline voice of the phone's text-to-speech engine. A voice that needs the internet is
 * never used, so reply text stays on the phone. Main-thread object.
 *
 * [ownSound]: the engine only makes the speech and Raticode plays it. Android 17 mutes sound from an app with neither a
 * screen nor a foreground service, and the engine has neither while the phone is in a pocket; Raticode's microphone service
 * counts. The speech waits in a private file that is deleted once it was played. Nobody may be looking then, so words that
 * can't be spoken aren't dropped in silence: an engine that doesn't start, fails or stalls is started again once, and
 * [onLost] is called when that didn't help either. The phone has one engine for all its apps, so these words may first have
 * to wait for another app's, for a long time when those need an online voice and there is no network: they keep their place.
 */
class RemSpeaker(private val context: Context, private val ownSound: Boolean = false, private val onLost: () -> Unit = {}) {
    /** Null while the engine starts, false when no offline voice for the phone's language is installed. */
    var ready by mutableStateOf<Boolean?>(null); private set
    /** From the request to the end of the sound, making the speech included. */
    var speaking by mutableStateOf(false); private set
    /** Raticode itself is playing the speech now ([ownSound]). */
    @Volatile var sounding = false; private set
    private val main = Handler(Looper.getMainLooper())
    private val audio = context.getSystemService(AudioManager::class.java)
    private var attributes = AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_ASSISTANT)
        .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build()
    private var focus = focusFor(attributes)
    private var pending: String? = null
    /** What is being spoken, to try once more. */
    private var words: String? = null
    private var retried = false
    /** Counts what is spoken, so an answer about an older text changes nothing. */
    private var spoken = 0
    private var player: MediaPlayer? = null
    private var file: File? = null
    private var closed = false
    private val late = Runnable { failed() }
    /** How long these words waited behind others for the engine to begin. */
    private var waited = 0L
    private var idle = 0
    private val waiting = object : Runnable {
        override fun run() {
            // Busy with another app's words is fine; idle twice in a row without taking these means it lost them.
            idle = if (engine.isSpeaking) 0 else idle + 1
            waited += queueCheckMs
            if (idle >= 2) return failed()
            // Another start would only put them at the end of the same queue.
            if (waited >= queueLimitMs) { retried = true; return failed() }
            main.postDelayed(this, queueCheckMs)
        }
    }
    /** Counts the engines started, so one given up on changes nothing. */
    private var engines = 0
    private var engine: TextToSpeech

    init {
        if (ownSound) clearLeftovers(context)
        engine = start()
    }

    private fun start(): TextToSpeech {
        val number = ++engines
        return engineFor(context.applicationContext) { status -> main.post { if (number == engines) started(status) } }
    }

    private fun started(status: Int) {
        if (closed) return
        if (ownSound && status != TextToSpeech.SUCCESS) { ready = false; return failed() }
        val voice = if (status == TextToSpeech.SUCCESS) voiceLookup(engine) else null
        if (voice == null || engine.setVoice(voice) != TextToSpeech.SUCCESS) {
            ready = false
            // Another start wouldn't install a voice.
            retried = true
            return failed()
        }
        engine.setAudioAttributes(attributes)
        engine.setOnUtteranceProgressListener(object : UtteranceProgressListener() {
            override fun onStart(utteranceId: String?) { main.post { if (ownSound && utteranceId == id() && speaking && player == null) begin() } }
            // Speech is on its way: a long text or a slow phone may take its time, silence may not.
            override fun onAudioAvailable(utteranceId: String?, audio: ByteArray?) { main.post { if (ownSound && utteranceId == id() && player == null && speaking) begin() } }
            override fun onDone(utteranceId: String?) { main.post { if (utteranceId == id() && speaking) { if (ownSound) play() else finished() } } }
            @Deprecated("Deprecated in Java") override fun onError(utteranceId: String?) { ended(utteranceId) }
            override fun onError(utteranceId: String?, errorCode: Int) { ended(utteranceId) }
            override fun onStop(utteranceId: String?, interrupted: Boolean) { ended(utteranceId) }
            private fun ended(utteranceId: String?) { main.post { if (utteranceId == id()) failed() } }
        })
        ready = true
        pending?.let { pending = null; say(it) }
    }

    private fun focusFor(attributes: AudioAttributes) =
        AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT_MAY_DUCK).setAudioAttributes(attributes).build()

    /** Plays what is spoken next as [next], such as on a Bluetooth headset's call channel while its microphone is open. */
    fun use(next: AudioAttributes) {
        if (next == attributes) return
        if (speaking) stop()
        attributes = next; focus = focusFor(next)
        if (ready == true) engine.setAudioAttributes(next)
    }

    /** Speaks [text] now, or once the engine is ready. Replaces anything still being read. */
    fun speak(text: String) {
        if (closed || text.isBlank()) return
        retried = false
        when (ready) {
            null -> { pending = text; if (ownSound) limit(startLimitMs) }
            // A voice may have been installed since, or the engine was only slow to start after the phone did.
            false -> if (ownSound) { retried = true; restart(text) }
            true -> say(text)
        }
    }

    private fun say(text: String) {
        // The engine's start is over, and so is the wait of words these replace.
        calm()
        release()
        spoken++
        words = text
        // With [ownSound], music is turned down only once there is something to hear: these words may wait for minutes.
        if (!ownSound) audio.requestAudioFocus(focus)
        // Ask the engine not to use network synthesis, on top of the offline voice.
        val params = Bundle().apply { putString(TextToSpeech.Engine.KEY_FEATURE_NETWORK_SYNTHESIS, "false") }
        speaking = true
        val taken = if (!ownSound) engine.speak(text, TextToSpeech.QUEUE_FLUSH, params, id()) else try {
            engine.stop()
            waited = 0; idle = 0
            main.postDelayed(waiting, queueCheckMs)
            engine.synthesizeToFile(text, params, File.createTempFile(FILE, ".wav", context.cacheDir).also { file = it }, id())
        } catch (_: java.io.IOException) { TextToSpeech.ERROR } // No room for the file.
        if (taken != TextToSpeech.SUCCESS) failed()
    }

    fun stop() {
        pending = null
        finished()
        if (ready == true) engine.stop()
    }

    fun shutdown() {
        stop(); closed = true
        engine.shutdown()
    }

    /** The words were spoken, or aren't wanted any more. */
    private fun finished() {
        calm()
        words = null
        release()
        if (speaking) audio.abandonAudioFocusRequest(focus)
        speaking = false
    }

    /** The words weren't spoken: once more with a new engine, then [onLost]. */
    private fun failed() {
        val lost = words ?: pending
        pending = null
        finished()
        if (closed || !ownSound || lost == null) return
        if (retried) onLost() else { retried = true; restart(lost) }
    }

    private fun restart(text: String) {
        runCatching { engine.shutdown() }
        ready = null
        pending = text
        limit(startLimitMs)
        engine = start()
    }

    /** The engine makes these words now: it gets [MAKE_LIMIT_MS] from each piece of speech to the next. */
    private fun begin() {
        calm()
        limit(MAKE_LIMIT_MS)
    }

    /** Stops every timer: each step starts its own. */
    private fun calm() { main.removeCallbacks(late); main.removeCallbacks(waiting) }

    private fun limit(millis: Long) { main.removeCallbacks(late); main.postDelayed(late, millis) }

    private fun id() = "rem-reply-$spoken"

    /** Plays the speech the engine just finished making. */
    private fun play() {
        val speech = file ?: return failed()
        calm()
        val next = MediaPlayer()
        player = next
        try {
            next.setAudioAttributes(attributes)
            next.setDataSource(speech.path)
            next.setOnCompletionListener { if (player === it) finished() }
            next.setOnErrorListener { broken, _, _ -> if (player === broken) failed(); true }
            next.prepare()
            limit(next.duration.coerceAtLeast(0) + PLAY_SLACK_MS)
            audio.requestAudioFocus(focus)
            sounding = true
            next.start()
        } catch (_: Exception) { failed() }
    }

    private fun release() {
        sounding = false
        player?.release(); player = null
        file?.delete(); file = null
    }

    companion object {
        private const val FILE = "speech-"
        /** An engine that isn't running yet takes seconds, longer just after the phone started. */
        internal var startLimitMs = 20_000L
        /** How long the engine may take without making any sound once it began. */
        private const val MAKE_LIMIT_MS = 20_000L
        /** How long words wait for another app's. An update that comes late still says that something is done. */
        internal var queueLimitMs = 120_000L
        /** How often to look whether the engine is still busy; tests shorten it. */
        internal var queueCheckMs = 5_000L
        private const val PLAY_SLACK_MS = 5_000L
        /** Starts the phone's engine; tests replace it to stand in for one that fails. */
        internal var engineFor: (Context, TextToSpeech.OnInitListener) -> TextToSpeech = ::TextToSpeech
        private var cleared = false
        /** Speech left by a process that died. Once, before this process makes any: another speaker may be using its own. */
        @Synchronized private fun clearLeftovers(context: Context) {
            if (cleared) return
            cleared = true
            context.cacheDir.listFiles { _, name -> name.startsWith(FILE) }?.forEach { it.delete() }
        }
        /** How a voice is chosen; tests replace it to stand in for a phone with no voice installed. */
        internal var voiceLookup: (TextToSpeech) -> Voice? = ::offlineVoice

        /** The engine's default voice if it works offline, else an offline voice in the phone's language. */
        internal fun offlineVoice(engine: TextToSpeech): Voice? {
            val offline = runCatching { engine.voices }.getOrNull().orEmpty()
                .filter { !it.isNetworkConnectionRequired && TextToSpeech.Engine.KEY_FEATURE_NOT_INSTALLED !in it.features }
            val language = Locale.getDefault()
            val default = runCatching { engine.defaultVoice }.getOrNull()
            return offline.firstOrNull { it == default && it.locale.language == language.language }
                ?: offline.firstOrNull { it.locale == language }
                ?: offline.firstOrNull { it.locale.language == language.language }
        }
    }
}
