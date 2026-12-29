package dev.raticode.mobile.live

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import kotlin.random.Random

class WakeWordTest {
    private val pieces = File("src/main/assets/wake/pieces.txt").useLines { WakePieces.read(it) }

    /** The spellings the model's authors publish with it (keywords_raw.txt and keywords.txt). */
    @Test fun wordsAreSpelledAsTheModelWasTrained() {
        fun spelled(word: String) = pieces.spell(word)?.joinToString(" ")
        assertEquals("▁HE LL O ▁WORLD", spelled("Hello world"))
        assertEquals("▁HI ▁GO O G LE", spelled("hi google"))
        assertEquals("▁HE Y ▁S I RI", spelled("Hey, Siri!"))
        assertEquals("▁A LE X A", spelled("Alexa"))
        assertEquals("▁ME R RY ▁ CH R IST MA S", spelled("Merry Christmas"))
        assertEquals("▁COMP U TER", spelled("computer"))
        assertEquals(spelled("jose"), spelled("José"))
        // Every piece is one the model knows.
        val tokens = File("src/main/assets/wake/tokens.txt").readLines().map { it.substringBeforeLast(' ') }.toSet()
        for (word in listOf("computer", "unmute", "Raticode", "Hey Rem")) assertTrue(word, tokens.containsAll(pieces.spell(word)!!))
    }

    @Test fun aWordTheModelCantListenForIsRefusedRatherThanGuessed() {
        for (word in listOf("", "  ", "Hi", "компьютер", "コンピューター", "R2D2")) assertNull(word, pieces.spell(word))
    }

    /** Hears [word] once [after] pieces of loud sound came in a row. */
    private class FakeSpotter(private val after: Int, var word: String = WakeSpotter.WAKE) : WakeSpotter {
        var loud = 0; var heard = 0; var resets = 0; var closed = false
        override fun hears(pcm: ByteArray): String? {
            heard++
            if (ComputerLive.SoundGate.level(pcm) > 0.05) loud++
            return if (loud == after) word.also { loud++ } else null
        }
        override fun reset() { loud = 0; resets++ }
        override fun close() { closed = true }
    }
    private val random = Random(7)
    private fun sound(level: Double) = ByteArray(ComputerLive.CHUNK_BYTES).also { pcm ->
        for (i in 0 until pcm.size / 2) {
            val value = (random.nextDouble(-level, level) * 32767).toInt()
            pcm[i * 2] = value.toByte(); pcm[i * 2 + 1] = (value shr 8).toByte()
        }
    }

    @Test fun nothingIsCheckedInAQuietRoomAndThePhraseStartsJustBeforeTheWord() {
        val spotter = FakeSpotter(after = 6)
        val listener = WakeListener(spotter)
        repeat(100) { assertNull(listener.feed(sound(0.002))) }
        assertEquals("the model rests while nobody speaks", 0, spotter.heard)
        val word = List(6) { sound(0.4) }
        val phrase = word.map { listener.feed(it) }.last()
        assertNotNull(phrase)
        // 300 ms from before the word, then the word itself, untouched.
        assertEquals(9, phrase!!.size)
        word.forEachIndexed { index, chunk -> assertSame(chunk, phrase[index + 3]) }
        // What was handed over isn't heard again.
        assertNull(listener.feed(sound(0.002)))
    }

    @Test fun aWordInTheMiddleOfRunningSpeechDoesntWake() {
        val listener = WakeListener(FakeSpotter(after = 25))
        repeat(20) { listener.feed(sound(0.002)) }
        repeat(30) { assertNull(listener.feed(sound(0.4))) }
    }

    @Test fun theWordStillCountsInANoisyPlace() {
        val listener = WakeListener(FakeSpotter(after = 6))
        repeat(60) { listener.feed(sound(0.04)) }
        assertNotNull(List(6) { listener.feed(sound(0.6)) }.last())
    }

    @Test fun unmuteCountsOnlyWhileLiveVoiceIsMuted() {
        fun hears(muted: Boolean): List<ByteArray>? {
            val listener = WakeListener(FakeSpotter(after = 6, word = WakeSpotter.UNMUTE))
            repeat(10) { listener.feed(sound(0.002), muted) }
            return List(6) { listener.feed(sound(0.4), muted) }.last()
        }
        assertNull(hears(muted = false))
        assertNotNull(hears(muted = true))
    }

    @Test fun stopCountsOnlyWhenItEndsThePhrase() {
        // The model says "stop" six loud pieces in; [then] is what follows.
        fun check(then: List<Double>): Boolean? {
            val check = StopCheck(FakeSpotter(after = 6, word = WakeSpotter.STOP))
            val sound = List(3) { 0.002 } + List(6) { 0.4 } + then
            return sound.firstNotNullOfOrNull { check.feed(sound(it)) }
        }
        assertEquals(true, check(List(6) { 0.002 }))
        assertEquals("one more piece is the end of the word", true, check(listOf(0.4) + List(6) { 0.002 }))
        assertEquals("stop the music", false, check(List(6) { 0.4 }))
        assertNull("more may follow", check(List(2) { 0.002 }))
        val other = StopCheck(FakeSpotter(after = 99))
        assertEquals(false, List(40) { sound(0.3) }.firstNotNullOfOrNull { other.feed(it) })
    }

    @Test fun theModelLoadsWithTheFirstSoundReloadsForANewWordAndClosesOnce() {
        val made = mutableListOf<Pair<String, FakeSpotter>>()
        val ear = WakeEar { word -> FakeSpotter(after = 2).also { made += word to it } }
        assertNull(ear.feed(sound(0.4), false))
        assertTrue("no word yet, no model", made.isEmpty())
        ear.want("computer")
        repeat(10) { ear.feed(sound(0.002), false) }
        ear.want("computer"); ear.feed(sound(0.002), false)
        assertEquals(listOf("computer"), made.map { it.first })
        ear.want("Jarvis"); ear.feed(sound(0.002), false)
        assertEquals(listOf("computer", "Jarvis"), made.map { it.first })
        assertTrue(made[0].second.closed)
        // Half the word before live voice took the microphone, half after: not a wake.
        ear.feed(sound(0.4), false); ear.forget()
        assertNull(ear.feed(sound(0.4), false))
        ear.close()
        assertTrue(made[1].second.closed)
        assertNull(ear.feed(sound(0.4), false))
        assertEquals(2, made.size)
    }
}
