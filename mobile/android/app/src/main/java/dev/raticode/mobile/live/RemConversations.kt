package dev.raticode.mobile.live

import org.json.JSONArray

/**
 * One conversation thread: a message in Rem's chat with the replies under it, as the desktop lists it
 * (rem_chat_replies.conversation_threads). [id] is its first message. [startedBy] is "user" or the ID of the Rem that wrote
 * it, and [rems] every Rem that wrote in it, in the order each first did; an older desktop sends neither. [forYou] is the
 * desktop's word that it is unread and you started it or replied in it, so it lists in For you; an older desktop never says so.
 * [involved] is the desktop's word that you started it or replied in it, read or not; null from an older desktop that sends none.
 */
data class RemConversationThread(val id: String, val title: String, val renamed: Boolean = false, val pinned: Boolean = false,
                                 val unread: Boolean = false, val running: Boolean = false, val replies: Int = 0,
                                 val updatedAt: String = "", val startedBy: String = "", val rems: List<String> = emptyList(),
                                 val forYou: Boolean = false, val involved: Boolean? = null)

/**
 * The Conversations screen, as the desktop's Conversations pane: conversation threads in Pinned, For you, Unread and Read,
 * newest activity first, each opening read only with Reply under every message. Mine lists only the threads you started or
 * replied in, and the Rem picked at the top of the chat only the threads it wrote in, as on the desktop. Pinning, renaming
 * and marking read go to the desktop with [CHANGE].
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

    data class Groups(val pinned: List<RemConversationThread>, val forYou: List<RemConversationThread>, val unread: List<RemConversationThread>,
                      val read: List<RemConversationThread>)

    /** The sections, by the names the desktop keeps them under, in the order they show. */
    val SECTIONS = listOf("pinned", "for-you", "unread", "read")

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
                    .orEmpty().take(20), forYou = t.optBoolean("for_you"),
                involved = if (t.opt("involved") is Boolean) t.getBoolean("involved") else null)
        }.distinctBy { it.id }.take(MAX)
    }

    /**
     * Pinned first whatever its read state, then For you (unread and yours, as the desktop decides), then the other unread
     * ones, then read; each keeps the desktop's newest-first order. Read, a thread of yours goes to Read like any other.
     */
    fun groups(threads: List<RemConversationThread>) = Groups(threads.filter { it.pinned },
        threads.filter { !it.pinned && it.unread && it.forYou }, threads.filter { !it.pinned && it.unread && !it.forYou },
        threads.filter { !it.pinned && !it.unread })

    /**
     * Whether you are in [thread]: you started it or replied in it, read or not, as the desktop's threadIsMine. An older
     * desktop sends no involved, so a thread it lists in For you or one you started counts.
     */
    fun mine(thread: RemConversationThread): Boolean = thread.involved ?: (thread.forYou || thread.startedBy == "user")

    /** Whether the Rem [remId] started [thread] or wrote in it. */
    fun hasRem(thread: RemConversationThread, remId: String): Boolean = thread.startedBy == remId || remId in thread.rems

    /**
     * The threads the screen lists, as the desktop's filterConversationThreads: with [mine], only those you are in; with
     * [remId] (the Rem picked at the top of the chat), only those it started or wrote in. Both together narrow to both;
     * [groups] then sorts what is left into the sections.
     */
    fun filter(threads: List<RemConversationThread>, mine: Boolean = false, remId: String? = null): List<RemConversationThread> =
        threads.filter { (!mine || mine(it)) && (remId == null || hasRem(it, remId)) }

    /** [collapsed] with the section [name] opened if closed or closed if open; an unknown name changes nothing. */
    fun toggle(collapsed: Set<String>, name: String): Set<String> =
        if (name in collapsed) collapsed - name else if (name in SECTIONS) collapsed + name else collapsed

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

    /**
     * The count beside Conversations in the Rem menu: "2 unread", or empty with none. Not a waiting badge: an unread
     * thread has news, not something that needs you.
     */
    fun unreadDetail(threads: List<RemConversationThread>?): String =
        threads.orEmpty().count { it.unread }.let { if (it > 0) "$it unread" else "" }

    /** Whether the thread starting at the message [id] is unread, so its "N replies" in the chat gets a dot. */
    fun unread(threads: List<RemConversationThread>?, id: String): Boolean = threads.orEmpty().any { it.id == id && it.unread }

    /**
     * The unread threads that reading their replies in Rem's chat marks read, as on the desktop (threadsReadInChat): those
     * in [shown] (replies open and on screen) while [looking] (the app in the foreground). [seen] holds the newest message
     * this chat already counted for each thread (its reply count and newest message's time) and is updated here: a thread
     * seen read counts as seen, so one change goes per new message and Mark as unread sticks until the next one.
     */
    fun readInChat(threads: List<RemConversationThread>, shown: Set<String>, seen: MutableMap<String, String>, looking: Boolean): List<String> {
        val marks = mutableListOf<String>()
        for (thread in threads) {
            val newest = "${thread.replies}/${thread.updatedAt}"
            if (!thread.unread) { seen[thread.id] = newest; continue }
            if (!looking || thread.id !in shown || seen[thread.id] == newest) continue
            seen[thread.id] = newest
            marks.add(thread.id)
        }
        return marks
    }

    /** The change to send: [pinned], a new [title] (empty goes back to the first message's words) or [read]. */
    fun change(id: String, pinned: Boolean? = null, title: String? = null, read: Boolean? = null) =
        org.json.JSONObject().put("root_id", id).apply {
            pinned?.let { put("pinned", it) }
            title?.let { put("title", it.trim().take(200)) }
            read?.let { put("read", it) }
        }
}
