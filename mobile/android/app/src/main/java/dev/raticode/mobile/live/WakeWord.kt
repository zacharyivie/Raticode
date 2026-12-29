package dev.raticode.mobile.live

import android.content.Context
import com.k2fsa.sherpa.onnx.FeatureConfig
import com.k2fsa.sherpa.onnx.KeywordSpotter
import com.k2fsa.sherpa.onnx.KeywordSpotterConfig
import com.k2fsa.sherpa.onnx.OnlineModelConfig
import com.k2fsa.sherpa.onnx.OnlineStream
import com.k2fsa.sherpa.onnx.OnlineTransducerModelConfig
import java.io.File
import java.text.Normalizer
import java.util.Locale
import kotlin.math.sqrt

/**
 * RT Computer Use's wake word, heard on this phone. A small keyword model (sherpa-onnx, assets/wake) listens to the
 * microphone here, so no sound leaves the phone until the word was said; then the phrase that starts with it goes to the
 * computer as live voice ([LiveClient.startComputerWake]), which checks once more that the phrase starts with the word. The
 * word is the computer's own, from its RT Computer Use settings.
 */
internal interface WakeSpotter {
    /** The word heard in the sound since [reset], [WAKE] or [UNMUTE], or null. [pcm] is 16 kHz 16-bit mono. */
    fun hears(pcm: ByteArray): String?
    /** Forgets the sound so far. */
    fun reset()
    fun close()

    companion object {
        const val WAKE = "WAKE"
        /** Said while live voice is muted. */
        const val UNMUTE = "UNMUTE"
        /** Said after the wake word while Rem already uses the computer ([StopCheck]). */
        const val STOP = "STOP"
    }
}

/** Spells a word in the keyword model's word pieces, [scores] being its piece list: the likeliest split, as the model was trained on. */
internal class WakePieces(private val scores: Map<String, Float>) {
    /** Null when the model can't listen for [word]: other alphabets, digits, or fewer than [MIN_LETTERS] letters. */
    fun spell(word: String): List<String>? {
        val plain = Normalizer.normalize(word, Normalizer.Form.NFKD).replace(Regex("\\p{M}+"), "").replace('’', '\'').uppercase(Locale.ROOT)
        val words = Regex("[\\p{L}\\p{N}]+(?:'[\\p{L}\\p{N}]+)*").findAll(plain).map { it.value }.toList()
        if (words.sumOf { part -> part.count(Char::isLetter) } < MIN_LETTERS) return null
        return words.flatMap { split("$START$it") ?: return null }
    }

    private fun split(text: String): List<String>? {
        val best = FloatArray(text.length + 1) { Float.NEGATIVE_INFINITY }
        val from = IntArray(text.length + 1)
        best[0] = 0f
        for (end in 1..text.length) for (start in 0 until end) {
            val score = best[start] + (scores[text.substring(start, end)] ?: continue)
            if (score > best[end]) { best[end] = score; from[end] = start }
        }
        if (best[text.length] == Float.NEGATIVE_INFINITY) return null
        val pieces = ArrayDeque<String>()
        var end = text.length
        while (end > 0) { pieces.addFirst(text.substring(from[end], end)); end = from[end] }
        return pieces
    }

    companion object {
        const val MIN_LETTERS = 3
        private const val START = "▁"

        /** The piece list as assets/wake/pieces.txt holds it: a piece, a tab and its score on each line. */
        fun read(lines: Sequence<String>) = WakePieces(lines.filter { '\t' in it }.associate { it.substringBefore('\t') to it.substringAfter('\t').toFloat() })

        private var loaded: WakePieces? = null
        @Synchronized fun of(context: Context): WakePieces = loaded
            ?: context.assets.open("wake/pieces.txt").bufferedReader().useLines(::read).also { loaded = it }
    }
}

/**
 * Listens for the wake word in 100 ms pieces of sound. The model runs only while there is sound above the room's noise.
 * Sound waits in memory only, at most [KEPT_CHUNKS]. The word doesn't count when speech ran on for a while right before it:
 * then it was the middle of a sentence.
 */
internal class WakeListener(private val spotter: WakeSpotter) {
    private val gate = ComputerLive.SoundGate(leadChunks = 5, tailChunks = 12, floor = 0.006, ratio = 2.0)
    private val recent = ArrayDeque<ByteArray>()
    private var hearing = false

    /** The phrase so far, from just before the wake word, once [chunk] completes it; else null. [muted]: "unmute" counts too. */
    fun feed(chunk: ByteArray, muted: Boolean = false): List<ByteArray>? {
        recent.addLast(chunk)
        while (recent.size > KEPT_CHUNKS) recent.removeFirst()
        val pieces = gate.feed(chunk)
        if (pieces.isEmpty()) {
            if (hearing) { hearing = false; spotter.reset() }
            return null
        }
        hearing = true
        for (piece in pieces) {
            val word = spotter.hears(piece) ?: continue
            spotter.reset()
            if (word == WakeSpotter.UNMUTE && !muted) continue
            val start = phraseStart(recent) ?: continue
            return recent.drop(start).also { clear() }
        }
        return null
    }

    /** Forgets everything heard, as when live voice had the microphone meanwhile. */
    fun clear() { recent.clear(); hearing = false; spotter.reset() }
    fun close() = spotter.close()

    companion object {
        const val KEPT_CHUNKS = 40
        private const val FRAME_BYTES = 640
        /** This much quiet (10 frames, 200 ms) before the phrase; the gaps inside a word are shorter. */
        private const val QUIET_FRAMES = 10
        /** Quiet is this much below the word's own loudness, so it also works in a noisy place. */
        private const val QUIET_RATIO = 0.35
        /** The word, a "hey" before it and the model's delay fit in this many frames (1.6 s; "computer" alone took at most 1.3 s). */
        private const val MAX_PHRASE_FRAMES = 80
        private const val LEAD_CHUNKS = 3

        /** Which of [chunks] the phrase that just ended in the wake word starts in, or null when speech ran on before it. */
        fun phraseStart(chunks: List<ByteArray>): Int? {
            val perChunk = ComputerLive.CHUNK_BYTES / FRAME_BYTES
            val levels = chunks.flatMap { chunk -> (0 until perChunk).map { level(chunk, it * FRAME_BYTES) } }
            val word = levels.takeLast(60).windowed(5) { frames -> sqrt(frames.sumOf { it * it } / frames.size) }.maxOrNull() ?: return null
            val limit = word * QUIET_RATIO
            var at = levels.lastIndex
            while (at >= 0 && levels[at] < limit) at--
            var quiet = 0
            while (at >= 0) {
                quiet = if (levels[at] < limit) quiet + 1 else 0
                if (quiet == QUIET_FRAMES) {
                    val start = at + QUIET_FRAMES
                    return if (levels.size - start > MAX_PHRASE_FRAMES) null else (start / perChunk - LEAD_CHUNKS).coerceAtLeast(0)
                }
                at--
            }
            // Nothing quiet in what is kept: a phrase that began right as listening did.
            return if (levels.size > MAX_PHRASE_FRAMES) null else 0
        }

        private fun level(pcm: ByteArray, from: Int) = ComputerLive.SoundGate.level(pcm, from, FRAME_BYTES)
    }
}

/**
 * Whether a phrase that woke the phone is just the word and "stop". Live voice can't start while Rem already uses the
 * computer, so the phone checks for this itself and the phrase never leaves it. "Stop the music" isn't it: the word has to end
 * the phrase.
 */
internal class StopCheck(private val spotter: WakeSpotter) {
    private var loudest = 0.0
    private var heard = false
    private var after = 0
    private var loudAfter = 0
    private var fed = 0

    /** True for "stop", false once it's something else, null while it can still be either. */
    fun feed(chunk: ByteArray): Boolean? {
        val level = ComputerLive.SoundGate.level(chunk)
        if (heard) {
            if (level > loudest * LOUD_RATIO) loudAfter++
            return if (++after < AFTER_CHUNKS) null else loudAfter < 2
        }
        loudest = maxOf(loudest, level)
        if (spotter.hears(chunk) == WakeSpotter.STOP) heard = true
        return if (++fed >= MAX_CHUNKS && !heard) false else null
    }

    private companion object {
        const val LOUD_RATIO = 0.35
        /** Half a second after "stop" says whether more words follow. */
        const val AFTER_CHUNKS = 5
        /** From just before the wake word: the word, a breath and "stop" fit in 3.5 s. */
        const val MAX_CHUNKS = 35
    }
}

/**
 * The wake word's model on the microphone's thread, loaded when first needed and reloaded when the word changes. [want] and
 * [forget] only leave a note for the next piece of sound, so the main thread never waits for the model; [close] does.
 */
internal class WakeEar(private val spotterFor: (String) -> WakeSpotter) {
    @Volatile private var wanted = ""
    @Volatile private var stale = false
    private var word = ""
    private var loaded: WakeListener? = null
    private var closed = false

    fun want(next: String) { wanted = next }
    /** Live voice has the microphone or gave it back: what was heard before doesn't count. */
    fun forget() { stale = true }
    @Synchronized fun feed(chunk: ByteArray, muted: Boolean): List<ByteArray>? {
        if (closed) return null
        if (wanted != word) { loaded?.close(); loaded = null; word = wanted }
        if (word.isEmpty()) return null
        val listener = loaded ?: WakeListener(spotterFor(word)).also { loaded = it }
        if (stale) { stale = false; listener.clear() }
        return listener.feed(chunk, muted)
    }
    @Synchronized fun close() { closed = true; loaded?.close(); loaded = null }
}

/**
 * The keyword model itself, listening for [words]: what [hears] answers, by the word that is said for it. Its files are
 * unpacked once from the app, since the library reads the keywords from a file beside them.
 */
internal class SherpaWakeSpotter(context: Context, words: Map<String, String>) : WakeSpotter {
    /** The wake [word], and "unmute" for live voice that is muted. */
    constructor(context: Context, word: String) : this(context, mapOf(WakeSpotter.WAKE to word, WakeSpotter.UNMUTE to "unmute"))

    private val model: KeywordSpotter
    private var stream: OnlineStream

    init {
        val pieces = WakePieces.of(context)
        val folder = unpack(context)
        // One file for each set of words: two models may be loading at once.
        val keywords = File(folder, "keywords-${words.keys.joinToString("-")}.txt")
        keywords.writeText(words.entries.joinToString("") { (name, word) ->
            requireNotNull(pieces.spell(word)) { "This phone can't listen for that word." }.joinToString(" ", postfix = " @$name\n")
        })
        fun path(name: String) = File(folder, name).path
        model = KeywordSpotter(null, KeywordSpotterConfig(
            featConfig = FeatureConfig(sampleRate = ComputerLive.SAMPLE_RATE, featureDim = 80),
            modelConfig = OnlineModelConfig(transducer = OnlineTransducerModelConfig(path("encoder.onnx"), path("decoder.onnx"), path("joiner.onnx")),
                tokens = path("tokens.txt"), numThreads = 1),
            maxActivePaths = 4, keywordsFile = keywords.path,
            // Measured on 143 recordings of people saying "computer" and 31 minutes of read speech: 128 heard, no false wake.
            keywordsScore = 1f, keywordsThreshold = 0.25f, numTrailingBlanks = 1))
        stream = model.createStream()
    }

    override fun hears(pcm: ByteArray): String? {
        stream.acceptWaveform(FloatArray(pcm.size / 2) { ((pcm[it * 2 + 1].toInt() shl 8) or (pcm[it * 2].toInt() and 0xff)).toShort() / 32768f }, ComputerLive.SAMPLE_RATE)
        var heard: String? = null
        while (model.isReady(stream)) {
            model.decode(stream)
            val word = model.getResult(stream).keyword
            if (word.isNotEmpty()) { heard = heard ?: word; model.reset(stream) }
        }
        return heard
    }

    override fun reset() { stream.release(); stream = model.createStream() }
    override fun close() { stream.release(); model.release() }

    private companion object {
        val FILES = listOf("encoder.onnx", "decoder.onnx", "joiner.onnx", "tokens.txt")
        /** The model's version: change it with the files, so an update unpacks the new ones. */
        const val FOLDER = "wake-gigaspeech-2024-01-01"

        fun unpack(context: Context): File {
            val folder = File(context.noBackupFilesDir, FOLDER).apply { mkdirs() }
            for (name in FILES) {
                val target = File(folder, name)
                if (target.exists()) continue
                // Renamed into place once whole, so a phone that ran out of space half way tries again.
                val part = File(folder, "$name.part")
                context.assets.open("wake/$name").use { from -> part.outputStream().use(from::copyTo) }
                check(part.renameTo(target)) { "Couldn't unpack the wake word's model." }
            }
            return folder
        }
    }
}

/** The wake word's choices on this phone. Only switches and the computer's own word are kept; nothing anyone said. */
internal object WakePrefs {
    private fun prefs(context: Context) = context.getSharedPreferences("wake_word", Context.MODE_PRIVATE)
    /** Listen for the wake word on this phone. Off by default. */
    fun on(context: Context) = prefs(context).getBoolean("on", false)
    /** The computer's wake word as it last said it, so the phone listens while the computer is away. */
    fun word(context: Context) = prefs(context).getString("word", "").orEmpty()
    /** Read RT Computer Use's updates aloud. Off by default. */
    fun readUpdates(context: Context) = prefs(context).getBoolean("read_updates", false)
    /** Use a Bluetooth headset's microphone while listening. On by default. */
    fun headsetMic(context: Context) = prefs(context).getBoolean("headset_mic", true)
    fun setOn(context: Context, on: Boolean) = prefs(context).edit().putBoolean("on", on).apply()
    fun setWord(context: Context, word: String) = prefs(context).edit().putString("word", word).apply()
    fun setReadUpdates(context: Context, on: Boolean) = prefs(context).edit().putBoolean("read_updates", on).apply()
    fun setHeadsetMic(context: Context, on: Boolean) = prefs(context).edit().putBoolean("headset_mic", on).apply()
    fun clear(context: Context) = prefs(context).edit().clear().apply()
}
