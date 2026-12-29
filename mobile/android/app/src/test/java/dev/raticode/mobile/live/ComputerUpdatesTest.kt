package dev.raticode.mobile.live

import dev.raticode.mobile.live.UpdateReader.Update
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.math.abs

class ComputerUpdatesTest {
    private fun live(status: String = "Rem is looking at your screen.", fields: JSONObject.() -> Unit = {}) = ComputerRemote.parse(
        JSONObject().put("supported", true).put("active", true).put("label", "Rem").put("status", status).put("session", "one")
            .put("voice", "listening").put("voice_source", "phone").apply(fields))
    private val idle = ComputerRemote.parse(JSONObject().put("supported", true).put("active", false).put("can_start", true))
    private fun approval(id: String, kind: String, text: String, vararg choices: String) =
        JSONObject().put("id", id).put("kind", kind).put("app", "").put("text", text).put("choices", JSONArray(choices.toList()))

    @Test fun onlyTheShortMessagesAreReadNotEveryStep() {
        val reader = UpdateReader()
        assertNull(reader.next(idle))
        assertNull(reader.next(live()))
        assertNull(reader.next(live("Rem is clicking.")))
        assertEquals(Update("On it."), reader.next(live { put("reply", "On it.") }))
        // The same message stays on the bar while Rem works: it's said once.
        assertNull(reader.next(live("Rem is typing.") { put("reply", "On it.") }))
        assertEquals(Update("Your email is sent."), reader.next(live { put("reply", "**Your email is sent.**") }))
        assertEquals(Update("Live voice ended."), reader.next(idle))
        assertNull(reader.next(idle))
    }

    @Test fun liveVoiceThatEndedWithWordsRemDidntGetSaysSo() {
        fun ended(fields: JSONObject.() -> Unit) = ComputerRemote.parse(JSONObject().put("supported", true).put("active", false).put("can_start", true).apply(fields))
        fun said(end: ComputerRemote.View) = UpdateReader().run { next(live { put("reply", "Done."); put("reply_number", 4) }); listOf(next(end), next(end)) }
        val words = "Stopped. Rem didn't get “Open my email”."
        assertEquals(listOf(Update(words, failed = true), null), said(ended { put("reply", words); put("failed", true); put("reply_number", 5) }))
        // A reason from an earlier session isn't this one's.
        assertEquals(listOf(Update("Live voice ended."), null), said(ended { put("reply", words); put("failed", true); put("reply_number", 4) }))
        assertEquals(listOf(Update("Live voice ended."), null), said(idle))
    }

    @Test fun aMessageFromBeforeListeningStartedIsntReadButTheNextSessionsIs() {
        val reader = UpdateReader()
        assertNull(reader.next(live { put("reply", "Done.") }))
        assertEquals(Update("Done."), reader.next(live { put("reply", "Done."); put("session", "two") }))
        reader.clear()
        assertNull(reader.next(live { put("reply", "Something else.") }))
    }

    @Test fun questionsAndOksSayWhatToAnswerOnce() {
        val reader = UpdateReader()
        reader.next(live())
        val asking = live { put("approvals", JSONArray().put(approval("a1", "action", "Rem wants to: send the email to Sam"))) }
        assertEquals("Rem needs your OK: Rem wants to: send the email to Sam. Say yes or no.", reader.next(asking)!!.words)
        assertNull(reader.next(asking))
        val question = live { put("approvals", JSONArray().put(approval("a2", "question", "Which account?", "Work", "Home"))) }
        assertEquals("Rem asks: Which account? Say Work or Home.", reader.next(question)!!.words)
        assertEquals("You have control. Say continue when Rem can go on.", reader.next(live { put("paused", true) })!!.words)
    }

    private fun waiting(item: JSONObject, fields: JSONObject.() -> Unit = {}) = live { put("wake_word", "computer"); put("approvals", JSONArray().put(item)); fields() }
    private fun said(view: ComputerRemote.View) = UpdateReader().run { next(live()); next(view)!!.words }

    @Test fun aWarningIsntOfferedASpokenYes() {
        val warning = approval("a1", "action", "Warning: This may send your data away.").put("click", "allow")
        assertEquals("Rem needs your OK: Warning: This may send your data away. Say no to refuse, or allow it on the phone's card or the computer.", said(waiting(warning)))
    }

    @Test fun theFirstPermissionChoiceSaysItNeedsATapOrClick() {
        val choice = approval("a1", "question", "Auto mode lets Rem open apps. Manual mode asks first.", "Use Auto mode", "Use Manual mode").put("click", "any")
        val words = said(waiting(choice))
        assertTrue(words, words.endsWith("This choice can't be made by voice. It needs a tap on the phone's card or a click on the computer."))
        assertFalse(words, words.contains("Say "))
    }

    @Test fun nobodyIsToldToAnswerAloudWhileLiveVoiceDoesntHearThem() {
        val ok = approval("a1", "action", "Send the email?")
        assertEquals("Rem needs your OK: Send the email? Say computer, then yes or no.", said(waiting(ok) { put("voice_status", "Muted") }))
        assertEquals("Rem needs your OK: Send the email? Answer on the phone's card or the computer.", said(waiting(ok) { put("voice", ""); put("voice_source", "") }))
        assertEquals("You have control. Tap Resume on the phone's card or the computer when Rem can go on.",
            said(live { put("paused", true); put("voice_source", "desktop") }))
    }

    @Test fun theSameWordsSaidAgainAreReadAgain() {
        val reader = UpdateReader()
        reader.next(live())
        val once = live { put("reply", "Rem is waiting for your answer."); put("failed", true); put("reply_number", 3) }
        assertTrue(reader.next(once)!!.failed)
        assertNull(reader.next(once))
        assertEquals("Rem is waiting for your answer.", reader.next(live { put("reply", "Rem is waiting for your answer."); put("failed", true); put("reply_number", 4) })!!.words)
    }

    @Test fun stoppingFromThePhoneIsSaidAsThat() {
        val reader = UpdateReader()
        reader.next(live())
        reader.stopping(true)
        assertEquals("Rem stopped.", reader.next(idle)!!.words)
        reader.next(live()); reader.stopping(true); reader.stopping(false)
        assertEquals("Live voice ended.", reader.next(idle)!!.words)
    }

    @Test fun aFailureIsMarkedSoItsToneIsHeardEvenWithReadingOff() {
        val reader = UpdateReader()
        reader.next(idle)
        val locked = reader.next(live { put("reply", "Your computer is locked."); put("failed", true) })
        assertEquals(Update("Your computer is locked.", failed = true), locked)
        assertFalse(reader.next(live { put("reply", "Build passed.") })!!.failed)
    }

    @Test fun remFinishingWithoutLiveVoiceIsSaidToo() {
        val reader = UpdateReader()
        reader.next(live { put("voice", ""); put("voice_source", "") })
        assertEquals("Rem is done with your computer.", reader.next(idle)!!.words)
    }

    @Test fun aLongMessageStopsAtASentence() {
        val reader = UpdateReader()
        reader.next(live())
        val said = reader.next(live { put("reply", "This is one finding out of many. ".repeat(40)) })!!.words
        assertTrue(said, said.length < 340 && said.endsWith("The rest is on screen."))
    }

    @Test fun theTonesAreShortDifferentAndEndSoftly() {
        val all = ComputerTone.entries.map { it.samples() }
        assertEquals(3, all.map { it.toList() }.toSet().size)
        for (samples in all) {
            assertTrue(samples.size <= ComputerTone.RATE * 4 / 10)
            assertTrue(samples.maxOf { abs(it.toInt()) } > 8000)
            assertTrue(abs(samples.first().toInt()) < 200 && abs(samples.last().toInt()) < 1200)
        }
    }
}
