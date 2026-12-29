package dev.raticode.mobile.live

import org.json.JSONArray
import org.json.JSONObject

/**
 * When Rem's message box on the phone can send, as on the desktop: Rem replying, or an earlier message still on its
 * way to the desktop, never stops the next one. The desktop keeps each message unread and Rem reads them together
 * after its quiet wait ([RemHome.WAITING]), so you can send several in a row. The box empties the moment you tap Send,
 * ready for the next message; one the phone couldn't queue comes back only if the box is still free. Like a thread's
 * chat, Rem's chat sends while the phone reconnects too: the message waits in the encrypted outbox as [Queued] and goes
 * once the desktop answers again.
 */
object RemSend {
    /** The longest message the phone sends ([LiveClient.sendRemMessage]). */
    const val MAX_CHARS = 4000
    /** The most files one message carries, its own and those an edit keeps. */
    const val MAX_FILES = 8

    /**
     * Whether Send works. Being offline doesn't stop it: the message waits on this phone until it reconnects. Only a
     * message waiting on this phone for its files ([held]) holds the next one back, so it can't overtake it.
     * [filesReady]: none of this message's files stopped uploading. [reading]: files still being read into the message.
     * [editCanSend]: false while an edit waits on a message Rem has read meanwhile.
     */
    fun canSend(held: Boolean, filesReady: Boolean, reading: Boolean, editCanSend: Boolean, hasContent: Boolean): Boolean =
        !held && filesReady && !reading && editCanSend && hasContent

    /** Whether a suggested reply under Rem's newest message sends on a tap; Rem replying or a reconnect doesn't stop it either. */
    fun canFollowUp(desktopControl: Boolean, held: Boolean): Boolean = desktopControl && !held

    /** A quote or an edit still owns the message box even after the user clears its words. */
    fun hasDraft(text: String, files: List<String>, reading: Boolean, replyTo: RemReference?, edit: RemRich.Edit?): Boolean =
        text.isNotEmpty() || files.isNotEmpty() || reading || replyTo != null || edit != null

    /** Only uploads the desktop still has on Rem's file channel can go with a retry or edit. */
    fun availableFiles(fileIds: List<String>, files: List<LiveClient.LiveFile>, thread: String?): List<String> =
        fileIds.filter { id ->
            files.any { it.id == id && it.thread == thread && it.direction == "upload" && it.state == "available" }
        }

    /** What Edit on a message that didn't send puts in the message box: nothing while the box holds a draft ([occupied]). */
    @androidx.annotation.RequiresApi(29)
    fun forEdit(unsent: LiveClient.RemUnsent, occupied: Boolean, files: List<LiveClient.LiveFile>, thread: String?): LiveClient.RemHeld? =
        if (occupied) null
        else LiveClient.RemHeld(unsent.message.text, availableFiles(unsent.message.fileIds, files, thread), unsent.replyTo, unsent.edit)

    /** What the empty message box says; [idle] when nothing else applies, such as an opened conversation thread's [Rems.threadHint]. */
    fun placeholder(connected: Boolean, held: Boolean, replying: Boolean, hasFiles: Boolean, severalRems: Boolean,
                    idle: String = Rems.hint(severalRems)): String = when {
        !connected -> OFFLINE
        held -> "Your message sends once its files upload"
        replying -> REPLYING
        hasFiles -> "Add a note about the attached file"
        else -> idle
    }

    /** Why a message sent while another waits on this phone for its files ([LiveClient.remHeld]) didn't go. */
    const val BEHIND_HELD = "Your last message is still waiting for its files to upload, so this one wasn't sent. Send it again once that one has gone."

    /** The box while the phone is offline: a message sent now waits on this phone and goes once it reconnects. */
    const val OFFLINE = "Offline. Sends on reconnect"

    /** Under a message still in this phone's outbox: on its way while connected, else waiting for the connection. */
    fun queuedNote(connected: Boolean): String = if (connected) "Sending…" else QUEUED

    /** The thread chat's words for a message waiting on this phone ([LiveJournal]). */
    const val QUEUED = "Queued on phone"

    /** A Rem chat message in this phone's encrypted outbox: sent, and not yet answered by the desktop. [id] becomes its ID in Rem's chat. */
    data class Queued(val id: String, val text: String, val fileIds: List<String>, val refersTo: String?, val sequence: Long = 0)

    /** Responses can arrive out of order. Keep the original send position as a message goes from queued to refused. */
    fun pending(queued: List<Queued>, refused: Collection<Queued>, shown: Set<String>): List<Queued> =
        (refused + queued.filter { it.id !in shown }).distinctBy { it.id }.sortedBy { it.sequence }

    /** The Rem chat messages in [outbox], oldest first, leaving out any the chat [shown] already has. */
    fun queued(outbox: JSONArray?, shown: Set<String> = emptySet()): List<Queued> {
        if (outbox == null) return emptyList()
        return (0 until outbox.length()).mapNotNull { i -> message(JSONObject(outbox.getString(i))) }.filter { it.id !in shown }
    }

    /** The queued Rem chat message [request] in [outbox], for when the desktop refuses it after the app restarted. */
    fun queuedMessage(outbox: JSONArray?, request: String): Queued? =
        if (outbox == null) null else (0 until outbox.length()).firstNotNullOfOrNull { i -> message(JSONObject(outbox.getString(i)))?.takeIf { it.id == request } }

    private fun message(event: JSONObject): Queued? {
        val payload = event.optJSONObject("payload") ?: return null
        if (event.optString("type") != "desktop.action" || payload.optString("op") != "rem.message") return null
        val id = event.optString("request_id").takeIf { it.isNotBlank() } ?: return null
        val params = payload.optJSONObject("params") ?: JSONObject()
        val files = params.optJSONArray("attachment_ids")?.let { a -> (0 until a.length()).map(a::getString) }.orEmpty()
        return Queued(id, params.optString("body"), files, params.optString("refers_to").takeIf { it.isNotBlank() }, event.optLong("sequence"))
    }

    /** The box while Rem replies, as on the desktop: what you type now joins the messages Rem reads next. */
    const val REPLYING = "Rem is replying… keep typing"
}

/**
 * One message's place in the send queue, held by whoever waits for it to be queued. The queue shares a thread with
 * connecting to the desktop, which can take longer than a sender waits. The sender then said "couldn't queue this
 * message, try again", but the message still went once the thread was free, and so did the second try. Now exactly one
 * side wins: the queue takes the message, or the sender gives it up and it never goes.
 */
class SendClaim {
    private val settled = java.util.concurrent.atomic.AtomicInteger()
    /** The queue's side: true when the message may go. */
    fun take(): Boolean = settled.compareAndSet(0, 1)
    /** The sender's side: true when the message will never go; false when the queue already has it. */
    fun giveUp(): Boolean = settled.compareAndSet(0, 2)

    /**
     * Waits up to [millis] for [queued], the request's ID or "" when it failed. Null when it wasn't queued and won't
     * be. Once the queue has taken the message, its answer is awaited however long it takes.
     */
    suspend fun queuedWithin(millis: Long, queued: kotlinx.coroutines.CompletableDeferred<String>): String? =
        (kotlinx.coroutines.withTimeoutOrNull(millis) { queued.await() } ?: if (giveUp()) null else queued.await())
            ?.takeIf { it.isNotEmpty() }
}
