package dev.raticode.mobile.live

import org.json.JSONArray

/**
 * One conversation thread: a message in Rem's chat with the replies under it, as the desktop lists it
 * (rem_chat_replies.conversation_threads). [id] is its first message. [startedBy] is "user" or the ID of the Rem that wrote
 * it, and [rems] every Rem that wrote in it, in the order each first did; an older desktop sends neither.
 */
data class RemConversationThread(val id: String, val title: String, val renamed: Boolean = false, val pinned: Boolean = false,
                                 val unread: Boolean = false, val running: Boolean = false, val replies: Int = 0,
                                 val updatedAt: String = "", val startedBy: String = "", val rems: List<String> = emptyList())

/**
 * The Conversations screen, as the desktop's Conversations pane: conversation threads in Pinned, Unread and Read, newest
 * activity first, each opening read only with Reply under every message. Pinning, renaming and marking read go to the
 * desktop with [CHANGE].
 */
object RemConversations {
    const val CHANGE = "rem.conversation_thread"
    const val MAX = 80

    /** How many Rems' pictures a listed thread stacks before "+N" stands for the rest, as on the desktop. */
    const val PICTURES = 3

    /**
     * Who a listed thread shows, as the desktop's threadPeople: [starter] wrote its first message ("You" with no Rem, or that
     * Rem's name with the Rem), [pictures] the first Rems that wrote in it, [more] how many more and [names] all of them.
     */
    data class People(val starter: Pair<String, RemPerson?>?, val pictures: List<RemPerson>, val more: Int, val names: List<String>)

    fun people(thread: RemConversationThread, rems: List<RemPerson>, former: Map<String, RemPerson> = emptyMap()): People {
        val starter = when (thread.startedBy) {
            "" -> null
            "user" -> "You" to null
            else -> Rems.byId(rems, thread.startedBy, former).let { it.name to it }
        }
        // An unknown ID falls back to the default Rem; it shows once.
        val everyone = thread.rems.filter { it.isNotBlank() }.map { Rems.byId(rems, it, former) }.distinctBy { it.id }
        val shown = if (everyone.size > PICTURES) PICTURES - 1 else everyone.size
        return People(starter, everyone.take(shown), everyone.size - shown, everyone.map { it.name })
    }

    data class Groups(val pinned: List<RemConversationThread>, val unread: List<RemConversationThread>, val read: List<RemConversationThread>)

    /** Null when the desktop sent no list (an older desktop), so the phone offers no Conversations screen. */
    fun parse(array: JSONArray?): List<RemConversationThread>? {
        array ?: return null
        return (0 until array.length()).mapNotNull { index ->
            val t = array.optJSONObject(index) ?: return@mapNotNull null
            val id = t.optString("id").take(128).takeIf { it.isNotBlank() } ?: return@mapNotNull null
            RemConversationThread(id, t.optString("title").take(200).ifBlank { "Conversation" }, t.optBoolean("renamed"),
                t.optBoolean("pinned"), t.optBoolean("unread"), t.optBoolean("running"), t.optInt("replies").coerceAtLeast(0),
                t.optString("updated_at").take(64), t.optString("started_by").take(64),
                t.optJSONArray("rems")?.let { ids -> (0 until ids.length()).mapNotNull { ids.optString(it).take(64).takeIf(String::isNotBlank) } }
                    .orEmpty().take(20))
        }.distinctBy { it.id }.take(MAX)
    }

    /** Pinned first whatever its read state, then unread, then read; each keeps the desktop's newest-first order. */
    fun groups(threads: List<RemConversationThread>) = Groups(threads.filter { it.pinned },
        threads.filter { !it.pinned && it.unread }, threads.filter { !it.pinned && !it.unread })

    /**
     * A thread's messages: its first message, then its replies in the order the desktop lists them on it, then any it
     * doesn't list yet. Empty while the first message isn't among [messages] (the chat, its loaded earlier pages and the
     * groups' messages from outside them).
     */
    fun messages(id: String, messages: List<RemMessage>): List<RemMessage> {
        val byId = LinkedHashMap<String, RemMessage>()
        messages.forEach { byId[it.id] = it }
        val root = byId[id] ?: return emptyList()
        val order = root.replies?.ids.orEmpty().withIndex().associate { it.value to it.index }
        val replies = byId.values.filter { it.replyRoot == id && it.id != id }
            .withIndex().sortedWith(compareBy({ order[it.value.id] ?: order.size }, { it.index })).map { it.value }
        return listOf(root) + replies
    }

    /** The change to send: [pinned], a new [title] (empty goes back to the first message's words) or [read]. */
    fun change(id: String, pinned: Boolean? = null, title: String? = null, read: Boolean? = null) =
        org.json.JSONObject().put("root_id", id).apply {
            pinned?.let { put("pinned", it) }
            title?.let { put("title", it.trim().take(200)) }
            read?.let { put("read", it) }
        }
}
