package dev.raticode.mobile.live

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test
import java.util.Base64

class ComputerLiveTest {
    private val id = "0b0e4a5c-1d2e-4f30-8a9b-0c1d2e3f4a5b"

    private fun state() = JSONObject().put("supported", true).put("active", true).put("label", "Rem").put("status", "Rem is looking at your screen.")
        .put("session", "voice-7").put("voice", "listening").put("voice_status", "Listening").put("voice_source", "phone")
        .put("queue", JSONArray().put(JSONObject().put("text", "Open Firefox").put("running", true)).put(JSONObject().put("text", "Play deadmau5").put("running", false)))
        .put("reply", "Firefox is open.").put("failed", false).put("can_start", false).put("wake_word", "computer").put("preview", true)

    @Test fun watchAskForThePreviewOnlyWhileTheCardShows() {
        assertEquals(JSONObject().put("version", 2).put("type", "live.watch").put("computer", true).put("preview", true).toString(),
            ComputerLive.watch(computer = true, preview = true).toString())
        // Off screen, nothing is pushed, preview included.
        assertFalse(ComputerLive.watch(computer = false, preview = true).getBoolean("preview"))
    }

    @Test fun aControlNamesItsSessionSoALateStopCantEndANewerOne() {
        val stop = ComputerLive.control(id, ComputerRemote.stop(), "voice-7")
        assertEquals(setOf("version", "type", "id", "control", "session"), stop.keys().asSequence().toSet())
        assertEquals("voice-7", stop.getString("session"))
        val answer = ComputerLive.control(id, ComputerRemote.answer(ComputerRemote.Approval("a12", "question", "", "Which?", listOf("Yes")), "Yes"), "")
        assertEquals("a12", answer.getString("approval_id"))
        assertFalse(answer.has("session"))
        for (control in listOf(ComputerRemote.voiceStart(), ComputerRemote.voiceStop(), ComputerRemote.clearQueue()))
            assertTrue(ComputerLive.control(id, control, "s").getString("control") in ComputerLive.CONTROLS)
        assertThrows(IllegalArgumentException::class.java) { ComputerLive.control(id, JSONObject().put("control", "click"), "") }
        // Only answer, resume and stop exist for a desktop without the live channel.
        assertEquals(setOf("answer", "resume", "stop"), ComputerRemote.REMOTE_CONTROLS)
    }

    @Test fun audioIsBase64UrlPcmWithinTheContractsSize() {
        val pcm = ByteArray(ComputerLive.CHUNK_BYTES) { it.toByte() }
        val record = ComputerLive.audio(id, 3, "voice", pcm)
        assertArrayEquals(pcm, Base64.getUrlDecoder().decode(record.getString("data")))
        assertFalse(record.getString("data").contains('='))
        assertEquals(3L, record.getLong("seq"))
        assertTrue(ComputerLive.audio(id, 4, "wake", ByteArray(0), end = true).getBoolean("end"))
        assertThrows(IllegalArgumentException::class.java) { ComputerLive.audio(id, 0, "voice", ByteArray(ComputerLive.MAX_AUDIO_BYTES + 1)) }
        assertThrows(IllegalArgumentException::class.java) { ComputerLive.audio(id, 0, "music", pcm) }
    }

    @Test fun pushedStateFillsTheCardsLiveFields() {
        val parsed = ComputerLive.parse(JSONObject().put("version", 2).put("type", "live.computer").put("state", state()))
        val view = (parsed as ComputerLive.Incoming.State).view
        assertTrue(view.phoneListening)
        assertEquals("voice-7", view.session)
        assertEquals(listOf(ComputerRemote.Instruction("Open Firefox", true), ComputerRemote.Instruction("Play deadmau5", false)), view.queue)
        assertEquals("Firefox is open.", view.reply)
        assertEquals("computer", view.wakeWord)
        assertTrue(view.preview)
    }

    @Test fun anOlderStatusBodyStillParsesWithTheNewFieldsOff() {
        val view = ComputerRemote.parse(JSONObject().put("active", true).put("label", "Rem").put("status", "Working"))
        assertEquals("", view.session)
        assertEquals(emptyList<ComputerRemote.Instruction>(), view.queue)
        assertFalse(view.canStart)
        assertFalse(view.phoneListening)
        // Unknown values the phone can't show are dropped, not trusted.
        assertEquals("", ComputerRemote.parse(JSONObject().put("voice", "shouting").put("voice_source", "radio")).voice)
    }

    @Test fun aBadPushedRecordIsRefusedAndAnUnknownOneIgnored() {
        fun record(state: JSONObject) = JSONObject().put("version", 2).put("type", "live.computer").put("state", state)
        assertThrows(IllegalArgumentException::class.java) { ComputerLive.parse(record(state().put("voice", "shouting"))) }
        assertThrows(IllegalArgumentException::class.java) { ComputerLive.parse(record(state().put("reply", "x".repeat(2001)))) }
        assertThrows(IllegalArgumentException::class.java) { ComputerLive.parse(record(state()).put("extra", 1)) }
        assertThrows(Exception::class.java) { ComputerLive.parse(record(state()).put("version", 3)) }
        assertNull(ComputerLive.parse(JSONObject().put("version", 2).put("type", "live.future")))
        assertTrue(ComputerLive.isLive(record(state())))
        assertFalse(ComputerLive.isLive(JSONObject().put("type", "desktop.result")))
    }

    @Test fun resultsAndPreviewsAreChecked() {
        val result = ComputerLive.parse(JSONObject().put("version", 2).put("type", "live.result").put("id", id).put("ok", false)
            .put("code", "ended").put("detail", "That session ended.")) as ComputerLive.Incoming.Result
        assertEquals("ended", result.code)
        assertThrows(IllegalArgumentException::class.java) {
            ComputerLive.parse(JSONObject().put("version", 2).put("type", "live.result").put("id", id).put("ok", true).put("code", "crash"))
        }
        val jpeg = byteArrayOf(-1, -40, -1, -39)
        val preview = ComputerLive.parse(JSONObject().put("version", 2).put("type", "live.preview").put("frame", 4).put("width", 640).put("height", 400)
            .put("jpeg", Base64.getUrlEncoder().withoutPadding().encodeToString(jpeg))) as ComputerLive.Incoming.Preview
        assertArrayEquals(jpeg, preview.jpeg)
        assertThrows(IllegalArgumentException::class.java) {
            ComputerLive.parse(JSONObject().put("version", 2).put("type", "live.preview").put("frame", 4).put("width", 4000).put("height", 400).put("jpeg", ""))
        }
        assertThrows(IllegalArgumentException::class.java) {
            ComputerLive.parse(JSONObject().put("version", 2).put("type", "live.preview").put("frame", 4).put("width", 40).put("height", 40).put("jpeg", "a".repeat(60_001)))
        }
    }

    private fun tone(level: Double) = ByteArray(ComputerLive.CHUNK_BYTES).also { pcm ->
        for (i in 0 until pcm.size / 2) {
            val value = ((if (i % 2 == 0) level else -level) * 32767).toInt()
            pcm[i * 2] = value.toByte(); pcm[i * 2 + 1] = (value shr 8).toByte()
        }
    }

    @Test fun theWakeGatePassesSpeechWithItsLeadAndTailButNotTheQuietRoom() {
        val gate = ComputerLive.SoundGate(leadChunks = 5, tailChunks = 12, floor = 0.006, ratio = 2.0)
        val quiet = tone(0.001)
        repeat(20) { assertTrue(gate.feed(quiet).isEmpty()) }
        val speech = tone(0.2)
        // Sound starts: the last 500 ms of the room come first, so the wake word's first sound isn't cut.
        val first = gate.feed(speech)
        assertEquals(6, first.size)
        assertSame(speech, first.last())
        assertEquals(1, gate.feed(speech).size)
        repeat(12) { assertEquals(1, gate.feed(quiet).size) }
        assertTrue(gate.feed(quiet).isEmpty())
        assertFalse(gate.open)
    }

    @Test fun aNoisyRoomRaisesTheBarForSpeech() {
        val gate = ComputerLive.SoundGate(leadChunks = 5, tailChunks = 12, floor = 0.006, ratio = 2.0)
        repeat(40) { gate.feed(tone(0.05)) }
        // Not twice as loud as the room's noise: still nothing.
        assertTrue(gate.feed(tone(0.08)).isEmpty())
        assertFalse(gate.feed(tone(0.3)).isEmpty())
    }

    @Test fun aWakePhraseWaitsForTheComputerAndThenCatchesUpWithinItsSoundLimit() {
        val said = (1..12).map { tone(0.02 * it) }
        val stream = ComputerLive.MicStream(held = true, said = said, keep = ComputerLive.WAKE_CHUNKS)
        // Eight seconds to reach the computer: everything waits on the phone.
        val meanwhile = (1..80).map { tone(0.001 * it) }
        meanwhile.forEach { assertTrue(stream.chunk(it).isEmpty()) }
        stream.release()
        val now = tone(0.5)
        val sent = mutableListOf<List<JSONObject>>()
        while (sent.isEmpty() || sent.last().size > 1) sent += stream.chunk(now)
        val all = sent.flatten()
        assertEquals((said + meanwhile).map(::encoded), all.take(92).map { it.getString("data") })
        assertEquals(all.indices.map(Int::toLong), all.map { it.getLong("seq") })
        assertTrue(all.all { it.getString("purpose") == "voice" && it.getString("stream") == all.first().getString("stream") })
        // phone_live.AUDIO_BYTES_PER_SECOND: ten calls are a second.
        for (from in sent.indices) assertTrue(sent.drop(from).take(10).sumOf { it.size } * ComputerLive.CHUNK_BYTES <= 128 * 1024)
        assertTrue(stream.end()!!.getBoolean("end"))
    }

    @Test fun aWakeIsNamedOnlyForLiveVoice() {
        val id = java.util.UUID.randomUUID().toString()
        assertTrue(ComputerLive.control(id, ComputerRemote.voiceWake(), "").getBoolean("wake"))
        assertFalse(ComputerLive.control(id, ComputerRemote.voiceStart(), "").has("wake"))
        assertThrows(IllegalArgumentException::class.java) { ComputerLive.control(id, ComputerRemote.stop().put("wake", true), "") }
    }

    @Test fun mutedLiveVoiceIsKnownByTheComputersOwnWord() {
        assertFalse(ComputerRemote.parse(state()).muted)
        assertTrue(ComputerRemote.parse(state().put("voice_status", "Muted")).muted)
    }

    @Test fun wordsSaidBeforeTheComputerAnsweredTheTapAreSentFirstOnceItDid() {
        val stream = ComputerLive.MicStream(held = true)
        val said = (1..3).map { tone(0.1 * it) }
        // Recording from the tap, but nothing leaves the phone before the computer took it as its microphone.
        said.forEach { assertTrue(stream.chunk(it).isEmpty()) }
        stream.release()
        val now = tone(0.4)
        val sent = stream.chunk(now)
        assertEquals(listOf(0L, 1L, 2L, 3L), sent.map { it.getLong("seq") })
        assertEquals((said + now).map(::encoded), sent.map { it.getString("data") })
        assertEquals(1, stream.chunk(now).size)
    }

    @Test fun heldSoundKeepsOnlyTheNewestTwoSecondsAndIsDroppedWhenTheTapFails() {
        val stream = ComputerLive.MicStream(held = true)
        val said = (1..ComputerLive.EARLY_CHUNKS + 5).map { tone(0.001 * it) }
        said.forEach { stream.chunk(it) }
        stream.release()
        val sent = stream.chunk(tone(0.5))
        assertEquals(ComputerLive.EARLY_CHUNKS + 1, sent.size)
        assertEquals(encoded(said[5]), sent.first().getString("data"))
        // A tap the computer refused: what was held never goes anywhere.
        val refused = ComputerLive.MicStream(held = true)
        refused.chunk(tone(0.3))
        assertNull(refused.end())
        assertTrue(refused.chunk(tone(0.3)).isEmpty())
    }

    private fun encoded(pcm: ByteArray) = java.util.Base64.getUrlEncoder().withoutPadding().encodeToString(pcm)

    @Test fun thePhonesMicrophoneStopsWhenTheComputerNoLongerUsesIt() {
        val listening = ComputerRemote.parse(state())
        val ended = ComputerRemote.parse(state().put("voice_source", "").put("voice", ""))
        val watch = ComputerLive.VoiceSourceWatch(startedAt = 1000)
        assertFalse(watch.ended(ended, now = 2000))
        assertFalse(watch.ended(listening, now = 3000))
        assertTrue(watch.ended(ended, now = 3100))
        // The computer never took this phone's sound: stop after five seconds.
        assertTrue(ComputerLive.VoiceSourceWatch(startedAt = 1000).ended(null, now = 1000 + ComputerLive.SOURCE_WAIT_MS))
    }
}
