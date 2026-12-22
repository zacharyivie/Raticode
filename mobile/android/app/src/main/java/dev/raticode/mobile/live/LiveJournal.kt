package dev.raticode.mobile.live

import dev.raticode.mobile.protocol.integer
import dev.raticode.mobile.protocol.string
import dev.raticode.mobile.protocol.uuid
import org.json.JSONArray
import org.json.JSONObject
import java.util.UUID

/** Local quota failures are recoverable without dropping the authenticated connection. */
class LiveStorageLimit(message: String) : IllegalStateException(message)

/** Journal-only operations. Callers commit the returned copy before publishing or sending it. */
object LiveJournal {
    const val MAX_MESSAGES = 2000
    const val MAX_OUTBOX = 128
    const val MAX_OUTBOX_BYTES = 8 * 1024 * 1024
    const val MAX_TOMBSTONES = 100000
    const val MAX_JOURNAL_BYTES = 32 * 1024 * 1024
    private val terminal = setOf("Rem", "Completed", "Desktop rejected request", "completed", "failed", "cancelled", "rejected")

    fun prepare(state: JSONObject, type: String, thread: String?, payload: JSONObject, requestId: String? = null): Pair<JSONObject, JSONObject> {
        val next = JSONObject(state.toString())
        val outbox = next.optJSONArray("outbox") ?: JSONArray()
        if (outbox.length() >= MAX_OUTBOX) throw LiveStorageLimit("The offline queue is full. Reconnect to deliver queued requests, then send again. Your draft is kept.")
        val sequence = next.optLong("sequence", 0)
        check(sequence < Long.MAX_VALUE)
        val event = JSONObject().put("version", 2).put("id", UUID.randomUUID().toString()).put("request_id", requestId ?: UUID.randomUUID().toString())
            .put("sequence", sequence).put("thread_id", thread ?: JSONObject.NULL).put("type", type).put("payload", payload)
        val encoded = event.toString()
        val pendingBytes = (0 until outbox.length()).sumOf { outbox.getString(it).toByteArray(Charsets.UTF_8).size.toLong() }
        if (pendingBytes + encoded.toByteArray(Charsets.UTF_8).size > MAX_OUTBOX_BYTES)
            throw LiveStorageLimit("The offline queue byte limit is reached. Reconnect to deliver queued requests. Your draft is kept.")
        outbox.put(encoded); next.put("outbox", outbox).put("sequence", sequence + 1)
        if (type == "thread.edit") {
            // The edited text shows at once, with the files it keeps, as a sent message does.
            LiveHistory.makeRoom(next, thread, 1)
            val messages = next.optJSONArray("messages") ?: JSONArray()
            val kept = (0 until payload.getJSONArray("attachment_ids").length()).map { payload.getJSONArray("attachment_ids").getString(it) }.toSet()
            val original = (0 until messages.length()).map { messages.getJSONObject(it) }
                .firstOrNull { it.optString("thread") == thread && it.optString("source_id", it.optString("id")) == payload.getString("message_id") }
            val files = original?.optJSONArray("attachments") ?: JSONArray()
            messages.put(JSONObject().put("id", event.getString("request_id")).put("thread", thread)
                .put("text", payload.getString("text")).put("state", "Queued on phone")
                .put("attachments", JSONArray((0 until files.length()).map { files.getJSONObject(it) }.filter { it.optString("id") in kept })))
            next.put("messages", messages)
        }
        if (type == "chat.submit") {
            LiveHistory.makeRoom(next, thread, 1)
            val messages = next.optJSONArray("messages") ?: JSONArray()
            messages.put(JSONObject().put("id", event.getString("request_id")).put("thread", thread)
                .put("text", payload.getString("text")).put("state", "Queued on phone")
                .put("attachments", LiveHistory.attachmentSnapshot(next, payload.optJSONArray("attachment_ids") ?: JSONArray())))
            next.put("messages", messages)
            // A newer draft may have arrived while this send waited in the command queue.
            val drafts = next.optJSONObject("drafts")
            if (drafts?.optString(thread!!) == payload.getString("text")) drafts.put(thread, "")
        }
        return next to event
    }

    /** Resolve only an authenticated creation receipt, in the same transaction as its outbox removal. */
    fun resolveCreation(state: JSONObject, request: String, thread: String?): Pair<JSONObject, JSONObject?> {
        val creation = state.optJSONObject("creations")?.optJSONObject(request) ?: return state to null
        var next = JSONObject(state.toString())
        next.getJSONObject("creations").remove(request)
        val text = creation.optString("text")
        var outgoing: JSONObject? = null
        if (text.isNotBlank() && thread != null) {
            val prepared = prepare(next, "chat.submit", thread, JSONObject().put("text", text).put("attachment_ids", JSONArray()))
            next = prepared.first; outgoing = prepared.second
        }
        val draft = creation.optString("draft").ifBlank { if (thread == null) text else "" }
        if (draft.isNotBlank()) {
            val drafts = next.optJSONObject("drafts") ?: JSONObject().also { next.put("drafts", it) }
            // The home composer is disabled until this receipt resolves its pending creation.
            drafts.put(thread ?: "new-thread", draft)
        }
        return next to outgoing
    }

    /** Snapshots replace state and recur every few seconds, so their duplicate check is a recent window. */
    val SNAPSHOT_TYPES = setOf("sync.snapshot", "thread.history.snapshot", "catalog.snapshot", "thread.search.snapshot",
        "fleet.snapshot", "approval.snapshot", "desktop.result")
    const val RECENT_SNAPSHOTS = 512

    /** What [receive] decided for one incoming event. */
    enum class Receipt { APPLY, SKIPPED, DUPLICATE }

    /**
     * Records an incoming event whose envelope already passed its checks as received in [next]: the recent window for
     * snapshot types, the received map otherwise. APPLY: the caller applies the payload and commits [next]. SKIPPED:
     * the payload failed IncomingValidation, so [next] holds the receipt and a cursor moved past it like a handled
     * event's and nothing from the payload; the caller commits [next] and keeps the connection. DUPLICATE: an event
     * already recorded, or one at or below the cursor, so already passed; nothing changed. Conflicting identities
     * still throw.
     *
     * An event at or below the cursor comes back when the desktop replays from an older cursor, such as the one in a
     * sync request this phone queued before its connection dropped. A read answer that old has left the recent
     * window, so it can't be told from a new one by its ID. Throwing there ended the connection, the phone resent the
     * same old request, the desktop replayed the same answer, and the phone reconnected every few seconds for good.
     */
    fun receive(next: JSONObject, event: JSONObject, id: String, sequence: Long, type: String): Receipt {
        if (type != "sync.snapshot" && sequence <= next.optLong("cursor", -1)) return Receipt.DUPLICATE
        val readable = try { IncomingValidation.validate(event); true } catch (_: Exception) { false }
        val received = next.optJSONObject("received") ?: JSONObject().also { next.put("received", it) }
        val hash = dev.raticode.mobile.data.FileMetadata.digest(event.toString().toByteArray())
        if (type in SNAPSHOT_TYPES) { if (!recordRecent(next, id, hash)) return Receipt.DUPLICATE }
        else if (!recordReceived(received, id, hash)) return Receipt.DUPLICATE
        if (readable) return Receipt.APPLY
        // A handled sync.snapshot moves the cursor to its payload's through_sequence, which an unreadable one can't
        // be trusted for; the events it covers arrived before it and moved the cursor themselves.
        if (type != "sync.snapshot") next.put("cursor", sequence)
        return Receipt.SKIPPED
    }

    /**
     * Records in [next] an event that passed [receive] but failed while it was applied, with the same receipt and cursor
     * move as a SKIPPED one, so its resend is a duplicate. Returns false, changing nothing, when the envelope itself
     * can't be read or the event is already recorded; the caller then ends the connection as before.
     *
     * Applying runs on a copy, so a failure part-way leaves nothing of the payload behind. Without this, the failed
     * event never counted as received, the desktop sent it again after every reconnect, and it failed again.
     */
    fun skipUnapplied(next: JSONObject, event: JSONObject): Boolean {
        val (id, sequence, type) = try {
            Triple(event.uuid("id"), event.integer("sequence"), event.string("type", 40))
        } catch (_: Exception) { return false }
        val hash = dev.raticode.mobile.data.FileMetadata.digest(event.toString().toByteArray())
        val recorded = try {
            if (type in SNAPSHOT_TYPES) recordRecent(next, id, hash)
            else recordReceived(next.optJSONObject("received") ?: JSONObject().also { next.put("received", it) }, id, hash)
        } catch (failure: LiveStorageLimit) { throw failure }
        catch (_: IllegalArgumentException) { false }
        if (!recorded) return false
        if (type != "sync.snapshot" && sequence > next.optLong("cursor", -1)) next.put("cursor", sequence)
        return true
    }

    fun recordRecent(state: JSONObject, id: String, hash: String): Boolean {
        val recent = state.optJSONArray("received_recent") ?: JSONArray()
        for (i in 0 until recent.length()) {
            val entry = recent.getJSONArray(i)
            if (entry.getString(0) == id) { require(entry.getString(1) == hash) { "Conflicting event identity" }; return false }
        }
        val kept = JSONArray()
        for (i in maxOf(0, recent.length() - RECENT_SNAPSHOTS + 1) until recent.length()) kept.put(recent.get(i))
        state.put("received_recent", kept.put(JSONArray().put(id).put(hash)))
        return true
    }

    fun recordReceived(received: JSONObject, id: String, hash: String): Boolean {
        if (received.has(id)) { require(received.getString(id) == hash) { "Conflicting event identity" }; return false }
        if (received.length() >= MAX_TOMBSTONES)
            throw LiveStorageLimit("This pairing has reached its event safety limit. Keep pending work, recover its outcome on desktop, then revoke and pair again. Clearing history cannot remove replay protection.")
        received.put(id, hash)
        return true
    }

    fun clearHistory(state: JSONObject, thread: String): JSONObject {
        val next = JSONObject(state.toString())
        val pending = next.optJSONArray("outbox") ?: JSONArray()
        val requests = (0 until pending.length()).map { JSONObject(pending.getString(it)).optString("request_id") }.toSet()
        val messages = next.optJSONArray("messages") ?: JSONArray()
        val retained = JSONArray()
        for (i in 0 until messages.length()) {
            val message = messages.getJSONObject(i)
            if (message.optString("thread") != thread || message.optString("state") !in terminal || message.optString("id") in requests)
                retained.put(message)
        }
        next.put("messages", retained)
        // Do not reset cursors, request IDs, drafts, outbox bytes or received hashes.
        return next
    }

    fun referencesFile(state: JSONObject, id: String): Boolean {
        if (HeldSends.references(state, id)) return true
        val pending = state.optJSONArray("outbox") ?: return false
        return (0 until pending.length()).any {
            val payload = JSONObject(pending.getString(it)).getJSONObject("payload")
            // Rem chat messages carry their files inside the desktop action's params.
            val attachments = payload.optJSONArray("attachment_ids") ?: payload.optJSONObject("params")?.optJSONArray("attachment_ids") ?: JSONArray()
            payload.optString("file_id") == id || (0 until attachments.length()).any { index -> attachments.optString(index) == id }
        }
    }
}
