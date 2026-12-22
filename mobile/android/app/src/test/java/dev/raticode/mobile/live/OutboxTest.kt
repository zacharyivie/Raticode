package dev.raticode.mobile.live

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class OutboxTest {
    private fun event(seq: Int, type: String, op: String) =
        JSONObject().put("seq", seq).put("type", type).put("payload", JSONObject().put("op", op)).toString()
    private fun seqs(state: JSONObject): List<Int> {
        val outbox = state.getJSONArray("outbox")
        return (0 until outbox.length()).map { JSONObject(outbox.getString(it)).getInt("seq") }
    }

    @Test fun nothingMatchedReturnsFalseAndLeavesTheStateUntouched() {
        val outbox = JSONArray().put(event(1, "desktop.read", "a")).put(event(2, "rem.message", "b"))
        val state = JSONObject().put("outbox", outbox).put("next_seq", 3)
        val before = state.toString()
        assertFalse(Outbox.drop(state) { it.optString("type") == "sync.request" })
        assertEquals(before, state.toString())
        assertSame(outbox, state.getJSONArray("outbox"))
    }

    @Test fun aMissingOutboxReturnsFalse() {
        val state = JSONObject().put("next_seq", 1)
        assertFalse(Outbox.drop(state) { true })
        assertFalse(state.has("outbox"))
    }

    @Test fun theKeptEventsStayInOrderAsTheirOriginalText() {
        // Spacing that JSONObject would not write back shows the kept entries are the queued text itself.
        val spaced = """{ "seq": 4, "type": "rem.message", "payload": { "op": "x" } }"""
        val outbox = JSONArray().put(event(1, "desktop.read", "a")).put(event(2, "desktop.read", "drop"))
            .put(event(3, "desktop.action", "drop")).put(spaced).put(event(5, "desktop.read", "drop"))
        val state = JSONObject().put("outbox", outbox)
        // The filter sees the whole event: its type and a payload field.
        assertTrue(Outbox.drop(state) { it.optString("type") == "desktop.read" && it.getJSONObject("payload").optString("op") == "drop" })
        assertEquals(listOf(1, 3, 4), seqs(state))
        assertEquals(spaced, state.getJSONArray("outbox").getString(2))
    }

    @Test fun swarmAndOrganizationsRequestsAnEarlierVersionQueuedAreDropped() {
        val outbox = JSONArray().put(event(1, "swarm.request", "")).put(event(2, "desktop.action", "swarms.start"))
            .put(event(3, "swarm.control", "")).put(event(4, "desktop.action", "organizations.control")).put(event(5, "swarm.message", ""))
            .put(event(6, "approval.request", ""))
        val state = JSONObject().put("outbox", outbox)
        assertTrue(Outbox.dropRemoved(state))
        assertEquals(listOf(6), seqs(state))
        assertFalse(Outbox.dropRemoved(state))
    }

    @Test fun interveningRemEditLeavesRejectedPictureAsADraftForExplicitRetry() {
        val parts = RemPictureParts("curious", "folded", "amber", "sky")
        val listing = JSONObject().put("revision", 6).put("rems", JSONArray()
            .put(JSONObject().put("id", "pax").put("name", "Pax").put("picture", "teal")))
        val params = JSONObject().put("action", "edit").put("rem_id", "pax").put("revision", 6)
        fun action(change: JSONObject) = JSONObject().put("op", Rems.CHANGE).put("params", change)
        val picture = JSONObject(params.toString()).put("picture", parts.fur).put("picture_parts", parts.toJson())
        val (offline, original) = LiveJournal.prepare(JSONObject(), "desktop.action", null, action(picture))
        val replay = RemPictureReplay()
        replay.reconnect(offline.getJSONArray("outbox")) { fail("Support still unknown") }
        replay.reading("old-desktop")
        assertTrue(replay.listing("old-desktop", Rems.parseSettings(listing)).pictureQueued)

        val (state, rename) = LiveJournal.prepare(offline, "desktop.action", null, action(params.put("name", "Kit")))
        assertFalse(replay.hold(rename))
        Outbox.acknowledge(state, rename.getString("request_id"), "desktop.result", JSONObject().put("ok", true))
        listing.getJSONArray("rems").getJSONObject(0).put("name", "Kit")
        listing.put("revision", 7).put("picture_parts_version", 1)
        replay.reading("updated")
        val latest = replay.listing("updated", Rems.parseSettings(listing))
        val sent = mutableListOf<JSONObject>()
        replay.release(state.getJSONArray("outbox")) { sent.add(it) }
        assertEquals(original.toString(), sent.single().toString())
        val id = original.getString("request_id")
        val refusal = JSONObject().put("ok", false).put("detail", "Rem settings changed")
        Outbox.acknowledge(state, id, "desktop.result", refusal)
        Outbox.acknowledge(state, id, "desktop.result", refusal)

        // The encrypted journal reloads with the draft and without a stale request to resend.
        val restored = JSONObject(state.toString())
        assertEquals(0, restored.getJSONArray("outbox").length())
        val draft = RemPictureDraft.read(restored).single()
        assertEquals(parts, draft.picture.parts)
        assertNull(draft.retry(latest.copy(supportsPictureParts = false), draft.picture))
        assertNull(draft.retry(latest.copy(rems = emptyList()), draft.picture))
        val retry = draft.retry(latest, draft.picture)!!
        assertEquals(7, retry.getInt("revision"))
        assertEquals("pax", retry.getString("rem_id"))
        assertEquals(parts, RemPictureParts.parse(retry))
        assertEquals(parts.fur, retry.getString("picture"))
        assertFalse(retry.has("name"))
        val (queued, replacement) = LiveJournal.prepare(restored, "desktop.action", null, action(retry))
        assertTrue(RemPictureDraft.remove(queued, id))
        assertNotEquals(id, replacement.getString("request_id"))
        Outbox.acknowledge(queued, replacement.getString("request_id"), "desktop.result", JSONObject().put("ok", true))
        assertTrue(RemPictureDraft.read(queued).isEmpty())
        assertEquals(1, sent.size)
    }

    @Test fun colourOnlyRestoreWaitsForSupportAndSurvivesARevisionConflict() {
        val params = JSONObject().put("action", "edit").put("rem_id", "pax").put("revision", 4).put("colour_only_picture", "rose")
        val (state, event) = LiveJournal.prepare(JSONObject(), "desktop.action", null,
            JSONObject().put("op", Rems.CHANGE).put("params", params))
        val outbox = state.getJSONArray("outbox")
        val replay = RemPictureReplay()
        replay.reconnect(outbox) { fail("Wait for support") }
        val listing = JSONObject().put("revision", 5).put("picture_parts_version", 1)
            .put("rems", JSONArray().put(JSONObject().put("id", "pax")))
        replay.reading("old")
        val old = replay.listing("old", Rems.parseSettings(listing))
        assertTrue(old.pictureQueued)
        replay.release(outbox) { fail("Custom pictures alone aren't enough") }
        replay.reading("new")
        val latest = replay.listing("new", Rems.parseSettings(listing.put("supports_colour_only_picture", true)))
        val sent = mutableListOf<JSONObject>()
        replay.release(outbox) { sent.add(it) }
        assertEquals(event.toString(), sent.single().toString())
        Outbox.acknowledge(state, event.getString("request_id"), "desktop.result", JSONObject().put("ok", false))
        val draft = RemPictureDraft.read(JSONObject(state.toString())).single()
        assertEquals(RemPictureChoice("rose"), draft.picture)
        assertNull(draft.retry(old, draft.picture))
        val retry = draft.retry(latest, draft.picture)!!
        assertEquals("rose", retry.getString("colour_only_picture"))
        assertEquals(5, retry.getInt("revision"))
        assertFalse(retry.has("picture_parts"))
    }

    @Test fun refusedAddKeepsTheWholeFormAndCanBeDiscarded() {
        val parts = RemPictureParts("sleepy", "pointed", "rose", "lime")
        val add = JSONObject().put("action", "add").put("suggested_name", "Pax").put("revision", 8)
            .put("instructions", "Help write").put("projects", JSONArray().put("books")).put("max_threads", 3)
            .put("picture", parts.fur).put("picture_parts", parts.toJson())
        val (state, original) = LiveJournal.prepare(JSONObject(), "desktop.action", null,
            JSONObject().put("op", Rems.CHANGE).put("params", add))
        val id = original.getString("request_id")
        Outbox.acknowledge(state, id, "error", JSONObject().put("code", "conflict"))
        val draft = RemPictureDraft.read(state).single()
        assertEquals("Pax", draft.name)
        val latest = Rems.parseSettings(JSONObject().put("picture_parts_version", 1).put("revision", 9))
        assertEquals(JSONObject(add.toString()).put("revision", 9).toString(), draft.retry(latest, draft.picture).toString())
        assertTrue(RemPictureDraft.remove(state, id))
        assertFalse(RemPictureDraft.remove(state, id))
        assertTrue(RemPictureDraft.read(state).isEmpty())
    }

    @Test fun reconnectHoldsCompletePictureActionsUntilANewReadConfirmsVersionOne() {
        var state = JSONObject()
        fun queue(op: String, params: JSONObject): JSONObject {
            val (next, event) = LiveJournal.prepare(state, "desktop.action", null, JSONObject().put("op", op).put("params", params))
            state = next
            return event
        }
        val parts = RemPictureParts("curious", "folded", "amber", "sky")
        val add = queue(Rems.CHANGE, JSONObject().put("action", "add").put("name", "Pax").put("picture", parts.fur)
            .put("picture_parts", parts.toJson()).put("revision", 6))
        val colour = queue(Rems.CHANGE, JSONObject().put("action", "edit").put("rem_id", "kit").put("picture", "rose"))
        val edit = queue(Rems.CHANGE, JSONObject().put("action", "edit").put("rem_id", "pip")
            .put("picture_parts", parts.copy(ears = "pointed").toJson()).put("revision", 7))
        val other = queue("rem.message", JSONObject().put("body", "Hello"))
        val before = state.toString()
        val replay = RemPictureReplay()
        val sent = mutableListOf<String>()
        fun send(event: JSONObject) { sent.add(event.toString()) }
        fun reply(request: String, version: Int?) {
            replay.listing(request, Rems.parseSettings(JSONObject().put("picture_parts_version", version)))
            replay.release(state.getJSONArray("outbox"), ::send)
        }

        replay.reading("previous")
        replay.reconnect(state.getJSONArray("outbox"), ::send)
        replay.reading("fresh")
        reply("previous", 1)
        reply("action", 1)
        reply("fresh", null)
        replay.reading("unsupported")
        reply("unsupported", 2)
        assertEquals(listOf(colour.toString(), other.toString()), sent)
        assertEquals(before, state.toString())
        assertTrue(replay.waiting)

        replay.reading("restored")
        reply("restored", 1)
        replay.reading("again")
        reply("again", 1)
        assertEquals(listOf(colour.toString(), other.toString(), add.toString(), edit.toString()), sent)
        assertFalse(replay.waiting)
        assertEquals(before, state.toString())

        // After a second disconnect, an acknowledgement during sync removes one request before the read returns.
        sent.clear()
        replay.reconnect(state.getJSONArray("outbox"), ::send)
        assertTrue(replay.waiting)
        Outbox.drop(state) { it.getString("request_id") == add.getString("request_id") }
        replay.reading("new")
        reply("new", 1)
        assertEquals(listOf(colour.toString(), other.toString(), edit.toString()), sent)

        // A tap already on the command queue must also wait if support changed before it ran.
        replay.reading("downgrade")
        reply("downgrade", 2)
        assertTrue(replay.hold(edit))
        assertFalse(replay.hold(colour))
        replay.answered(edit.getString("request_id"))
        assertFalse(replay.waiting)
    }

    @Test fun droppingEverythingLeavesAnEmptyOutbox() {
        val state = JSONObject().put("outbox", JSONArray().put(event(1, "desktop.read", "a")))
        assertTrue(Outbox.drop(state) { true })
        assertEquals(0, state.getJSONArray("outbox").length())
    }
}
