package dev.raticode.mobile.live

import org.json.JSONObject

/**
 * When the phone tells the desktop that you are typing or dictating a message for Rem. Rem leaves new messages unread
 * until 10 s have passed since the newest one and since you last typed or dictated, then reads them together; this is
 * what keeps it from answering half a thought.
 *
 * Only your own work in the box counts: a change to its text from the keyboard (keys, a paste, the keyboard's own
 * dictation) or live dictation in voice mode. Focus and cursor moves leave the text as it was and send nothing; words the
 * app puts in the box itself (a restored draft, a suggestion, clearing after Send) never come here. The first signal goes
 * at once and then at most one every [INTERVAL_MS], whatever its source. The signal is fire-and-forget.
 */
class RemTyping(private val clock: () -> Long) {
    private var sentAt: Long? = null

    /** The box's text went from [before] to [after] because you typed. True when the phone should send [OP] now. */
    fun edited(before: String, after: String): Boolean = before != after && due()

    /**
     * One look at voice mode's microphone, made a few times every [INTERVAL_MS]. True when the phone should send [OP] with
     * `dictating`: about every [INTERVAL_MS] while [listening], never while it is paused or stopped.
     */
    fun heard(listening: Boolean): Boolean = listening && due()

    private fun due(): Boolean {
        val now = clock()
        val last = sentAt
        // A clock that went back counts as due, so the signal can't stop for good.
        if (last != null && now - last in 0 until INTERVAL_MS) return false
        sentAt = now
        return true
    }

    companion object {
        const val OP = "rem.typing"
        const val INTERVAL_MS = 2_000L
        /** How often voice mode looks at its microphone for [heard]. */
        const val LOOK_MS = 500L

        fun params(dictating: Boolean): JSONObject = JSONObject().apply { if (dictating) put("dictating", true) }
    }
}
