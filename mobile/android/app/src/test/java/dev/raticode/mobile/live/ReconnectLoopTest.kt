package dev.raticode.mobile.live

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.IOException
import java.net.ConnectException
import java.net.NoRouteToHostException
import java.net.SocketTimeoutException
import java.util.UUID

/**
 * The phone reconnected every few seconds, forever, while the desktop was awake: it resent a sync request queued
 * before its connection dropped, the desktop replayed from that request's old cursor, and the phone ended the
 * connection on the first replayed read answer old enough to have left its recent window.
 */
class ReconnectLoopTest {
    private val threadId = UUID.randomUUID().toString()

    private fun event(type: String, sequence: Long, thread: String?, payload: JSONObject) =
        JSONObject().put("version", 2).put("id", UUID.randomUUID().toString()).put("thread_id", thread ?: JSONObject.NULL)
            .put("request_id", UUID.randomUUID().toString()).put("sequence", sequence).put("type", type).put("payload", payload)

    private fun answer(sequence: Long) = event("desktop.result", sequence, null,
        JSONObject().put("ok", true).put("op", "rem.home").put("part", 0).put("parts", 1).put("body", "{}"))

    private fun status(sequence: Long) =
        event("request.status", sequence, threadId, JSONObject().put("status", "running").put("detail", ""))

    private fun receive(state: JSONObject, event: JSONObject) =
        LiveJournal.receive(state, event, event.getString("id"), event.getLong("sequence"), event.getString("type"))

    /** A phone that has applied [cursor] events, the last [LiveJournal.RECENT_SNAPSHOTS] read answers among them. */
    private fun busyPhone(cursor: Long): JSONObject {
        val recent = JSONArray()
        repeat(LiveJournal.RECENT_SNAPSHOTS) { recent.put(JSONArray().put(UUID.randomUUID().toString()).put("hash")) }
        return JSONObject().put("cursor", cursor).put("received", JSONObject()).put("received_recent", recent)
    }

    @Test fun aReadAnswerReplayedFromAnOlderCursorIsPassedOverInsteadOfEndingTheConnection() {
        val state = busyPhone(cursor = 900)
        val before = state.toString()
        // Applied long ago: its ID has left the recent window, so only its sequence shows it is old.
        assertEquals(LiveJournal.Receipt.DUPLICATE, receive(state, answer(40)))
        assertEquals(before, state.toString())
        // The stream goes on past the cursor as usual.
        assertEquals(LiveJournal.Receipt.APPLY, receive(state, answer(901)))
        assertEquals(LiveJournal.Receipt.APPLY, receive(state, status(902)))
    }

    @Test fun anyReplayedEventAtOrBelowTheCursorChangesNothing() {
        val state = busyPhone(cursor = 900)
        val before = state.toString()
        assertEquals(LiveJournal.Receipt.DUPLICATE, receive(state, status(900)))
        assertEquals(LiveJournal.Receipt.DUPLICATE, receive(state, status(12)))
        assertEquals(before, state.toString())
    }

    @Test fun anEventThisPhoneFailsToApplyIsRecordedSoItsResendIsADuplicate() {
        val state = JSONObject().put("cursor", 4)
        val failed = status(7)
        assertTrue(LiveJournal.skipUnapplied(state, failed))
        assertTrue(state.getJSONObject("received").has(failed.getString("id")))
        assertEquals(7L, state.getLong("cursor"))
        // After the reconnect the desktop sends it again; this time nothing is applied and nothing ends.
        assertEquals(LiveJournal.Receipt.DUPLICATE, receive(state, failed))
        assertFalse(LiveJournal.skipUnapplied(state, failed))

        val failedAnswer = answer(8)
        assertTrue(LiveJournal.skipUnapplied(state, failedAnswer))
        assertEquals(failedAnswer.getString("id"), state.getJSONArray("received_recent").getJSONArray(0).getString(0))
        assertEquals(8L, state.getLong("cursor"))
    }

    @Test fun anEventWithoutAReadableEnvelopeIsNotRecorded() {
        val state = JSONObject().put("cursor", 4)
        val before = state.toString()
        assertFalse(LiveJournal.skipUnapplied(state, status(9).put("id", "not an id")))
        assertFalse(LiveJournal.skipUnapplied(state, status(9).put("sequence", "nine")))
        assertEquals(before, state.toString())
    }

    @Test fun connectingDropsOnlyAQueuedSyncRequest() {
        fun queued(type: String) = JSONObject().put("type", type).put("request_id", UUID.randomUUID().toString()).toString()
        val state = JSONObject().put("outbox", JSONArray().put(queued("desktop.read")).put(queued("sync.request")).put(queued("chat.submit")))
        assertTrue(Outbox.dropSyncRequests(state))
        val left = state.getJSONArray("outbox")
        assertEquals(listOf("desktop.read", "chat.submit"), (0 until left.length()).map { JSONObject(left.getString(it)).getString("type") })
        assertFalse(Outbox.dropSyncRequests(state))
    }

    @Test fun onlyAnAddressWhereNothingAnsweredCanBeAnAsleepDesktop() {
        assertTrue(silent(SocketTimeoutException()))
        assertTrue(silent(NoRouteToHostException()))
        // Refused: the computer is awake and nothing listens there, so waking it can't help.
        assertFalse(silent(ConnectException()))
        assertFalse(silent(IOException()))
        assertTrue(ConnectionFailure("stalled", unreached = true).unreached)
        assertFalse(ConnectionFailure(PHONE_FAILURE_GUIDANCE).unreached)
    }
}
