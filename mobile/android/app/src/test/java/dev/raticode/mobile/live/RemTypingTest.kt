package dev.raticode.mobile.live

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** Rem waits while you type or dictate; the phone says so at most once every 2 s, and only for your own work in the box. */
class RemTypingTest {
    private var now = 0L
    private val typing = RemTyping { now }

    /** Sends at each of [times] (ms) the box changed, as the phone would. */
    private fun keys(vararg times: Long): List<Long> = times.filter { at -> now = at; typing.edited("Hel", "Hell") }

    @Test fun keystrokesSendAtOnceThenAtMostOnceEveryTwoSeconds() {
        assertEquals(listOf(0L, 2_000L, 4_100L), keys(0, 300, 900, 1_999, 2_000, 2_500, 3_900, 4_100))
        // A pause longer than that sends at once again.
        assertEquals(listOf(10_000L), keys(10_000, 10_400))
    }

    @Test fun focusAndCursorMovesAreNotTyping() {
        // Focus, a cursor move or a selection hand the box back its own text.
        assertFalse(typing.edited("A half-typed draft", "A half-typed draft"))
        assertFalse(typing.edited("", ""))
        // So they don't use up the next send either.
        assertTrue(typing.edited("A half-typed draft", "A half-typed draft."))
    }

    @Test fun dictationSendsAboutEveryTwoSecondsOnlyWhileListening() {
        // Voice mode looks every LOOK_MS; the signal goes at the first look and then every INTERVAL_MS.
        val sent = (0L..6_000L step RemTyping.LOOK_MS).filter { at -> now = at; typing.heard(listening = at < 4_500) }
        assertEquals(listOf(0L, 2_000L, 4_000L), sent)
        // Paused or stopped: nothing, however long.
        assertTrue((7_000L..20_000L step RemTyping.LOOK_MS).none { at -> now = at; typing.heard(listening = false) })
    }

    @Test fun typingAndDictationShareOneLimit() {
        now = 0
        assertTrue(typing.edited("", "H"))
        now = 1_000
        assertFalse(typing.heard(listening = true))
        now = 2_000
        assertTrue(typing.heard(listening = true))
    }

    @Test fun aClockThatWentBackStillSends() {
        now = 50_000
        assertTrue(typing.edited("", "a"))
        now = 10
        assertTrue(typing.edited("a", "ab"))
    }

    @Test fun theSignalIsADesktopActionWithItsOwnAnswer() {
        assertTrue(RemTyping.OP in DesktopViews.ACTIONS && RemTyping.OP !in DesktopViews.READS)
        // Its answer never replaces Rem's chat.
        assertEquals(RemTyping.OP, DesktopViews.key(RemTyping.OP, RemTyping.params(true)))
        // src/gofer/devices/protocol/v2/fixtures/desktop.action.rem-typing.json
        assertEquals(JSONObject("""{"dictating":true}""").toString(), RemTyping.params(true).toString())
        assertEquals("{}", RemTyping.params(false).toString())
    }

    @Test fun onlyADesktopThatSaysSoTakesTheSignal() {
        assertFalse((DesktopViews.parse("rem.home", JSONObject()) as RemHome).typing)
        assertTrue((DesktopViews.parse("rem.home", JSONObject().put("typing", true)) as RemHome).typing)
    }
}
