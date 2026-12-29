package dev.raticode.mobile.live

import org.json.JSONObject
import java.util.Base64
import java.util.UUID
import kotlin.math.sqrt

/**
 * RT Computer Use's live channel (protocol v2 `live.*` records, overview `computer_live`). These records travel inside the
 * paired TLS session beside the event stream but are never journaled, acknowledged or replayed: the phone sends
 * `live.watch` (push me the card's state, and the screen preview while it shows), `live.control` (taps) and `live.audio`
 * (16 kHz mono PCM from this phone's microphone), and the desktop pushes `live.computer` (the card's state),
 * `live.result` (a tap's answer) and `live.preview` (a masked still of its screen). A Stop sent while disconnected is
 * simply lost instead of ending a newer session after a reconnect.
 */
object ComputerLive {
    const val WATCH = "live.watch"
    const val CONTROL = "live.control"
    const val AUDIO = "live.audio"
    const val COMPUTER = "live.computer"
    const val RESULT = "live.result"
    const val PREVIEW = "live.preview"
    val CONTROLS = setOf("answer", "resume", "stop", "voice_start", "voice_stop", "clear_queue")
    private val CODES = setOf("invalid", "unavailable", "conflict", "unauthorized", "ended")
    const val SAMPLE_RATE = 16_000
    /** 100 ms of 16-bit mono sound at [SAMPLE_RATE]. */
    const val CHUNK_BYTES = 3200
    const val MAX_AUDIO_BYTES = 6400
    const val MAX_JPEG_CHARS = 60_000
    /** How long a tap waits for its `live.result` before the card takes taps again. */
    const val RESULT_WAIT_MS = 5000L
    /** How long after voice_start the computer has to say this phone is its microphone. */
    const val SOURCE_WAIT_MS = 5000L
    /** The most sound (2 s) kept from the tap until the computer took this phone as its microphone. */
    const val EARLY_CHUNKS = 20
    /** The most sound (10 s) kept after the wake word while the phone reaches the computer. */
    const val WAKE_CHUNKS = 100
    /** Kept sound past [EARLY_CHUNKS] goes out this many pieces at a time, within the computer's limit of 4 s of sound a second. */
    private const val CATCH_UP_CHUNKS = 2
    private val APPROVAL_ID = Regex("a\\d{1,9}")
    private val UUID_FORM = Regex("[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
    private val BASE64URL = Regex("[A-Za-z0-9_-]*")

    fun isLive(record: JSONObject) = record.optString("type").startsWith("live.")

    fun watch(computer: Boolean, preview: Boolean): JSONObject =
        JSONObject().put("version", 2).put("type", WATCH).put("computer", computer).put("preview", computer && preview)

    /** [params] is a ComputerRemote control; [session] the newest state's, so the desktop ignores a tap meant for an ended one. */
    fun control(id: String, params: JSONObject, session: String): JSONObject {
        val control = params.getString("control")
        require(control in CONTROLS)
        val record = JSONObject().put("version", 2).put("type", CONTROL).put("id", id).put("control", control)
        params.optString("approval_id").takeIf { it.isNotEmpty() }?.let { require(APPROVAL_ID.matches(it)); record.put("approval_id", it) }
        params.optString("value").takeIf { it.isNotEmpty() }?.let { record.put("value", it.take(40)) }
        if (params.optBoolean("wake")) { require(control == "voice_start"); record.put("wake", true) }
        session.take(128).takeIf { it.isNotEmpty() }?.let { record.put("session", it) }
        return record
    }

    fun audio(stream: String, seq: Long, purpose: String, pcm: ByteArray, end: Boolean = false): JSONObject {
        require(purpose == "voice" || purpose == "wake")
        require(pcm.size <= MAX_AUDIO_BYTES)
        return JSONObject().put("version", 2).put("type", AUDIO).put("stream", stream).put("seq", seq).put("purpose", purpose)
            .put("data", Base64.getUrlEncoder().withoutPadding().encodeToString(pcm)).apply { if (end) put("end", true) }
    }

    sealed class Incoming {
        data class State(val view: ComputerRemote.View) : Incoming()
        data class Result(val id: String, val ok: Boolean, val code: String, val detail: String) : Incoming()
        class Preview(val frame: Long, val width: Int, val height: Int, val jpeg: ByteArray) : Incoming()
    }

    /** A pushed record, checked against the contract; null for a `live.*` type this phone doesn't know. Throws on a bad one. */
    fun parse(record: JSONObject): Incoming? {
        require(record.optInt("version") == 2 && record.opt("version") !is Boolean)
        return when (record.optString("type")) {
            COMPUTER -> {
                only(record, "version", "type", "state")
                val state = record.getJSONObject("state")
                checkState(state)
                Incoming.State(ComputerRemote.parse(state))
            }
            RESULT -> {
                only(record, "version", "type", "id", "ok", "code", "detail")
                val id = record.getString("id").also { require(UUID_FORM.matches(it)) }
                val ok = record.get("ok") as? Boolean ?: throw IllegalArgumentException("ok")
                val code = record.optString("code").also { require(it.isEmpty() || it in CODES) }
                val detail = record.optString("detail").also { require(it.length <= 300) }
                Incoming.Result(id, ok, code, detail)
            }
            PREVIEW -> {
                only(record, "version", "type", "frame", "width", "height", "jpeg")
                val frame = record.getLong("frame").also { require(it >= 0) }
                val width = record.getInt("width").also { require(it in 1..1280) }
                val height = record.getInt("height").also { require(it in 1..1280) }
                val jpeg = record.getString("jpeg").also { require(it.length <= MAX_JPEG_CHARS && BASE64URL.matches(it)) }
                Incoming.Preview(frame, width, height, Base64.getUrlDecoder().decode(jpeg))
            }
            else -> null
        }
    }

    private fun only(record: JSONObject, vararg allowed: String) {
        for (key in record.keys()) require(key in allowed) { "Unexpected field" }
    }

    private fun checkState(state: JSONObject) {
        fun text(key: String, limit: Int) { if (state.has(key)) require(state.get(key) is String && state.getString(key).length <= limit) }
        text("reason", 300); text("label", 60); text("status", 200); text("thread_id", 128); text("session", 128)
        text("voice_status", 60); text("reply", 2000); text("wake_word", 40)
        if (state.has("voice")) require(state.optString("voice") in ComputerRemote.VOICES)
        if (state.has("voice_source")) require(state.optString("voice_source") in ComputerRemote.SOURCES)
        state.optJSONArray("queue")?.let { queue ->
            require(queue.length() <= 32)
            for (index in 0 until queue.length()) require(queue.getJSONObject(index).optString("text").length <= 300)
        }
        state.optJSONArray("approvals")?.let { require(it.length() <= 8) }
        if (state.has("steps")) require(state.getInt("steps") >= 0)
    }

    /**
     * Lets the wake word's model rest while nobody speaks: chunks pass only while there is sound louder than [ratio] times
     * the room's noise and than [floor], with [leadChunks] from just before it, so a word's first sound isn't cut, and
     * [tailChunks] after it ends, so the model can finish the word.
     */
    internal class SoundGate(private val leadChunks: Int, private val tailChunks: Int, private val floor: Double, private val ratio: Double) {
        private val lead = ArrayDeque<ByteArray>()
        private var noise = 0.0
        private var quiet = Int.MAX_VALUE
        val open get() = quiet < tailChunks

        fun feed(chunk: ByteArray): List<ByteArray> {
            val level = level(chunk)
            if (noise == 0.0) noise = level
            val speech = level > maxOf(floor, noise * ratio)
            // The room's noise: follows quieter sound quickly and louder sound slowly, so speech doesn't become "noise".
            noise = if (level < noise) noise * 0.7 + level * 0.3 else noise * 0.98 + level * 0.02
            if (speech) {
                val wasOpen = open
                quiet = 0
                if (!wasOpen) { val out = lead.toList() + listOf(chunk); lead.clear(); return out }
                return listOf(chunk)
            }
            if (open) { quiet++; return listOf(chunk) }
            lead.addLast(chunk)
            while (lead.size > leadChunks) lead.removeFirst()
            return emptyList()
        }

        companion object {
            /** RMS level of 16-bit little-endian samples, 0 to 1, for [bytes] of [pcm] from [from]. */
            fun level(pcm: ByteArray, from: Int = 0, bytes: Int = pcm.size - from): Double {
                val samples = bytes / 2
                if (samples == 0) return 0.0
                var sum = 0.0
                for (index in 0 until samples) {
                    val value = ((pcm[from + index * 2 + 1].toInt() shl 8) or (pcm[from + index * 2].toInt() and 0xff)).toShort() / 32768.0
                    sum += value * value
                }
                return sqrt(sum / samples)
            }
        }
    }

    /**
     * The live voice this phone's microphone sends: its ID and the next chunk number. Thread-safe.
     *
     * [held]: the microphone records from the tap or the wake word, but nothing leaves the phone until the computer took it
     * as its microphone ([release]). What was said meanwhile waits in memory, at most [keep] chunks starting with [said],
     * and goes out first, so words said right after the tap or the wake word aren't lost. Records come only from [chunk], on
     * the recorder's thread, so the held sound can't overtake or follow newer sound.
     */
    internal class MicStream(held: Boolean = false, said: List<ByteArray> = emptyList(), private val keep: Int = EARLY_CHUNKS) {
        val stream = UUID.randomUUID().toString()
        private var seq = 0L
        private var holding = held
        private val waiting = ArrayDeque(said)

        /** Whether [record] is the first sound of this live voice. The phone tools are offered just ahead of it. */
        fun startsVoice(record: JSONObject) = record.optString("type") == AUDIO && record.optLong("seq", -1) == 0L &&
            !record.optBoolean("end") && record.optString("stream") == stream

        /** The records [pcm] makes now, none while held. */
        @Synchronized fun chunk(pcm: ByteArray): List<JSONObject> {
            waiting.addLast(pcm)
            if (holding) {
                while (waiting.size > keep) waiting.removeFirst()
                return emptyList()
            }
            val count = minOf(waiting.size, if (seq == 0L) EARLY_CHUNKS + 1 else CATCH_UP_CHUNKS)
            return List(count) { audio(stream, seq++, "voice", waiting.removeFirst()) }
        }

        /** The computer took this phone's sound: the next [chunk] sends what was held, then itself. */
        @Synchronized fun release() { holding = false }

        /** What waits on this phone now, from the first word. */
        @Synchronized fun held(): List<ByteArray> = waiting.toList()

        @Synchronized fun end(): JSONObject? {
            waiting.clear()
            return if (seq == 0L) null else audio(stream, seq++, "voice", ByteArray(0), end = true)
        }
    }

    /**
     * When this phone's microphone should stop by itself during live voice: once the computer said this phone is its
     * microphone and no longer does (live voice ended there), or when it never said so within [SOURCE_WAIT_MS].
     */
    internal class VoiceSourceWatch(private val startedAt: Long) {
        var seenPhone = false; private set
        fun ended(view: ComputerRemote.View?, now: Long): Boolean {
            if (view?.phoneListening == true) { seenPhone = true; return false }
            return seenPhone || now - startedAt >= SOURCE_WAIT_MS
        }
    }
}
