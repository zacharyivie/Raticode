package dev.raticode.mobile.live

import org.json.JSONArray
import org.json.JSONObject

/**
 * A previous desktop may have accepted picture_parts while this one silently saves only the fur.
 * Keep the original actions in the journal until acknowledged. Only a read sent on this connection
 * can let them through, never a replayed answer to an earlier read or action.
 */
internal class RemPictureReplay {
    private val held = mutableMapOf<String, Boolean>() // request id to whether the picture is colour-only
    private var read: String? = null
    private var supported = false
    private var colourSupported = false
    val waiting get() = held.isNotEmpty()
    val ready get() = held.values.any(::canSend)
    private fun canSend(colourOnly: Boolean) = supported && (!colourOnly || colourSupported)

    fun reconnect(outbox: JSONArray, send: (JSONObject) -> Unit) {
        held.clear()
        read = null
        supported = false
        colourSupported = false
        for (i in 0 until outbox.length()) {
            val event = JSONObject(outbox.getString(i))
            if (!hold(event)) send(event)
        }
    }

    /** Also check new actions on the sync thread, in case the connection changed after the tap. */
    fun hold(event: JSONObject): Boolean {
        if (event.optString("type") != "desktop.action") return false
        val payload = event.getJSONObject("payload")
        if (payload.optString("op") != Rems.CHANGE) return false
        val params = payload.optJSONObject("params") ?: return false
        val colourOnly = params.has("colour_only_picture")
        if ((!colourOnly && !params.has("picture_parts")) || canSend(colourOnly)) return false
        held[event.getString("request_id")] = colourOnly
        return true
    }

    fun reading(request: String) { read = request }
    fun answered(request: String) { held.remove(request) }

    fun listing(request: String, view: RemsSettings): RemsSettings {
        if (request == read) {
            read = null
            supported = view.supportsPictureParts
            colourSupported = view.supportsColourOnlyPicture
        } else {
            if (!view.supportsPictureParts) supported = false
            if (!view.supportsColourOnlyPicture) colourSupported = false
        }
        return view.copy(supportsPictureParts = supported, supportsColourOnlyPicture = colourSupported,
            pictureQueued = held.values.any { !canSend(it) })
    }

    /** A receipt may have arrived during sync. Resend only actions still in the committed outbox. */
    fun release(outbox: JSONArray, send: (JSONObject) -> Unit) {
        if (!supported || !waiting) return
        for (i in 0 until outbox.length()) {
            val event = JSONObject(outbox.getString(i))
            if (held[event.optString("request_id")]?.let(::canSend) == true) send(event)
        }
        held.entries.removeAll { canSend(it.value) }
    }
}

/** A refused action is no longer queued. Keep its choices in the encrypted journal until
 * the user discards them or queues a new request after reviewing the current Rem. */
internal data class RemPictureDraft(val request: String, val picture: RemPictureChoice, val remId: String,
                                    val name: String, private val params: String) {
    val adding get() = remId.isEmpty()

    fun retry(view: RemsSettings, choices: RemPictureChoice): JSONObject? {
        // Never carry other settings from an old edit over a newer one.
        val change = if (adding) JSONObject(params) else {
            if (view.rems.none { it.person.id == remId }) return null
            JSONObject().put("action", "edit").put("rem_id", remId)
        }
        return view.pictureChange(choices, change)?.put("revision", view.revision)
    }

    companion object {
        private const val KEY = "rem_picture_drafts"

        private fun picture(params: JSONObject): RemPictureChoice? {
            RemPictureParts.parse(params)?.let { return RemPictureChoice(it) }
            val colour = params.optString("colour_only_picture")
            return if (colour in Rems.pictureColours) RemPictureChoice(colour) else null
        }

        fun keep(state: JSONObject, event: JSONObject) {
            if (event.optString("type") != "desktop.action") return
            val payload = event.getJSONObject("payload")
            if (payload.optString("op") != Rems.CHANGE) return
            val params = payload.optJSONObject("params") ?: return
            if (picture(params) == null) return
            val drafts = state.optJSONObject(KEY) ?: JSONObject().also { state.put(KEY, it) }
            drafts.put(event.getString("request_id"), params)
        }

        fun read(state: JSONObject): List<RemPictureDraft> {
            val drafts = state.optJSONObject(KEY) ?: return emptyList()
            return drafts.keys().asSequence().mapNotNull { request ->
                val params = drafts.getJSONObject(request)
                val choice = picture(params) ?: return@mapNotNull null
                val id = when (params.optString("action")) {
                    "add" -> ""
                    "edit" -> params.optString("rem_id").ifBlank { return@mapNotNull null }
                    else -> return@mapNotNull null
                }
                RemPictureDraft(request, choice, id, params.optString("name").ifBlank { params.optString("suggested_name") }, params.toString())
            }.toList()
        }

        fun remove(state: JSONObject, request: String): Boolean =
            state.optJSONObject(KEY)?.remove(request) != null
    }
}

/** The journal's queue of unsent events in `state["outbox"]`: each entry is one event's JSON text, resent in order on reconnect. */
internal object Outbox {
    /** Retire a request and keep any rejected custom picture in the same journal write. */
    fun acknowledge(state: JSONObject, request: String, type: String, payload: JSONObject) {
        drop(state) { queued ->
            val cancellationWaiting = queued.optString("type") == "request.cancel" &&
                (type == "chat.accepted" || (type == "request.status" && payload.optString("status") in setOf("accepted", "running", "awaiting_approval")))
            if (queued.optString("request_id") != request || cancellationWaiting) return@drop false
            if (type == "error" || (type == "desktop.result" && !payload.getBoolean("ok"))) RemPictureDraft.keep(state, queued)
            true
        }
    }

    /**
     * Removes the queued events [drop] matches, so a reconnect doesn't resend ones an older desktop would refuse. The
     * rest keep their order and original text. Returns true when anything was removed; otherwise [state] is untouched.
     */
    fun drop(state: JSONObject, drop: (event: JSONObject) -> Boolean): Boolean {
        val outbox = state.optJSONArray("outbox") ?: return false
        val kept = JSONArray()
        for (i in 0 until outbox.length()) {
            val text = outbox.getString(i)
            if (!drop(JSONObject(text))) kept.put(text)
        }
        if (kept.length() == outbox.length()) return false
        state.put("outbox", kept)
        return true
    }

    /**
     * Drops a queued sync request before a reconnect, so the one sent next carries the cursor as it is now. A queued
     * one still names the cursor from when it was queued, and the desktop resends everything after that cursor,
     * including read answers this phone applied long ago. Dropping it loses nothing: a sync request is a read, and
     * connecting queues a fresh one.
     */
    fun dropSyncRequests(state: JSONObject): Boolean = drop(state) { it.optString("type") == "sync.request" }

    /**
     * Drops swarm and Organizations requests an earlier version of this phone left queued. An older desktop would answer
     * one with an event this phone no longer takes, which ends the session, and the reconnect would send the request again.
     */
    fun dropRemoved(state: JSONObject): Boolean = drop(state) {
        val op = it.optJSONObject("payload")?.optString("op").orEmpty()
        it.optString("type") in setOf("swarm.request", "swarm.control", "swarm.message")
            || (it.optString("type") == "desktop.action" && op == "swarms.start")
            || (it.optString("type") in setOf("desktop.read", "desktop.action") && op.startsWith("organizations."))
    }
}
