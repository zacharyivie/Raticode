package dev.raticode.mobile.live

import android.content.Context
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import org.json.JSONArray
import org.json.JSONObject
import java.io.File

/**
 * A ticket on the board kept on this phone. [column] is one of [PhoneBoard.COLUMNS]; [copiedAt] is when the user copied it
 * to the computer's board (0 when never), so its card can say so.
 */
data class PhoneTicket(val id: String, val title: String, val description: String, val priority: String, val column: String,
                       val created: Long, val updated: Long, val copiedAt: Long = 0)

/**
 * The board on this phone: the user's own tickets, which work with no computer paired. Nothing here runs work or reaches
 * the computer by itself; a paired phone can copy a ticket to the computer's global board, where the computer decides
 * about it like any ticket made from the phone. Pure, so it is unit tested; [PhoneBoardStore] keeps it.
 */
object PhoneBoard {
    /** The columns, named as the global board names them. In progress is the user's own work here, not a worker's. */
    val COLUMNS = listOf("backlog", "todo", "running", "done")
    /** The most tickets the phone keeps, so the sealed file stays small. */
    const val MAX_TICKETS = 500
    const val DESCRIPTION_MAX = 4000

    fun label(column: String) = Kanban.COLUMN_LABELS[column] ?: column

    /** The tickets in [column], highest priority first, then the most recently changed. */
    fun inColumn(tickets: List<PhoneTicket>, column: String): List<PhoneTicket> = tickets.filter { it.column == column }
        .sortedWith(compareBy<PhoneTicket> { rank(it.priority) }.thenByDescending { it.updated })

    private fun rank(priority: String) = when (priority) { "critical" -> 0; "high" -> 1; "medium" -> 2; else -> 3 }

    /** A new ticket on top of [tickets], or null when the title is blank or the board is full. */
    fun add(tickets: List<PhoneTicket>, id: String, title: String, description: String, priority: String, column: String, now: Long): List<PhoneTicket>? {
        val name = title.trim().take(Kanban.TITLE_MAX)
        if (name.isBlank() || tickets.size >= MAX_TICKETS) return null
        return listOf(PhoneTicket(id, name, description.trim().take(DESCRIPTION_MAX), priority(priority), column(column), now, now)) + tickets
    }

    /** [id] with a new title, description and priority; a blank title keeps the old one. */
    fun edit(tickets: List<PhoneTicket>, id: String, title: String, description: String, priority: String, now: Long) = tickets.map {
        if (it.id != id) it else it.copy(title = title.trim().take(Kanban.TITLE_MAX).ifBlank { it.title },
            description = description.trim().take(DESCRIPTION_MAX), priority = priority(priority), updated = now)
    }

    fun move(tickets: List<PhoneTicket>, id: String, column: String, now: Long) = tickets.map {
        if (it.id != id || it.column == column || column !in COLUMNS) it else it.copy(column = column, updated = now)
    }

    fun remove(tickets: List<PhoneTicket>, id: String) = tickets.filterNot { it.id == id }

    fun copied(tickets: List<PhoneTicket>, id: String, now: Long) = tickets.map { if (it.id == id) it.copy(copiedAt = now) else it }

    /**
     * Where a copy of [ticket] starts on the computer's board. A ticket in To do lands in To do, where a worker may pick
     * it up; every other column lands in Backlog, where nothing starts by itself.
     */
    fun copyColumn(ticket: PhoneTicket) = if (ticket.column == "todo") "todo" else "backlog"

    private fun priority(value: String) = value.takeIf { v -> Kanban.PRIORITIES.any { it.first == v } } ?: "medium"
    private fun column(value: String) = value.takeIf { it in COLUMNS } ?: "backlog"

    fun encode(tickets: List<PhoneTicket>): String = JSONObject().put("tickets", JSONArray().apply {
        tickets.forEach { t ->
            put(JSONObject().put("id", t.id).put("title", t.title).put("description", t.description).put("priority", t.priority)
                .put("column", t.column).put("created", t.created).put("updated", t.updated).put("copied_at", t.copiedAt))
        }
    }).toString()

    /** Tickets read back from [text]; anything unreadable or out of range is left out. */
    fun decode(text: String): List<PhoneTicket> {
        val array = JSONObject(text).optJSONArray("tickets") ?: return emptyList()
        return (0 until array.length()).mapNotNull { array.optJSONObject(it) }.mapNotNull { o ->
            val id = o.optString("id").take(64)
            val title = o.optString("title").trim().take(Kanban.TITLE_MAX)
            if (id.isBlank() || title.isBlank()) null
            else PhoneTicket(id, title, o.optString("description").take(DESCRIPTION_MAX), priority(o.optString("priority")),
                column(o.optString("column")), o.optLong("created"), o.optLong("updated"), o.optLong("copied_at"))
        }.distinctBy { it.id }.take(MAX_TICKETS)
    }
}

/**
 * Keeps [PhoneBoard]'s tickets on this phone only: sealed with a key Android Keystore holds, in no-backup storage, never
 * sent anywhere or logged. Forgetting the pairing leaves it; clearing the app's data removes it.
 */
object PhoneBoardStore {
    private var file: SealedFile? = null

    /** The tickets, newest first. Compose screens redraw when it changes. */
    var tickets by mutableStateOf<List<PhoneTicket>>(emptyList()); private set
    /** Set when the saved board couldn't be opened and the phone started a new one. */
    var lost by mutableStateOf(false); private set

    @Synchronized fun load(context: Context) {
        if (file != null) return
        val sealed = SealedFile(File(context.applicationContext.noBackupFilesDir, "phone-board-v1.bin"), "raticode.phone-board.v1", "phone-board-v1", 4 * 1024 * 1024)
        file = sealed
        tickets = runCatching {
            val plain = sealed.read() ?: return@runCatching emptyList()
            try { PhoneBoard.decode(String(plain, Charsets.UTF_8)) } finally { plain.fill(0) }
        }.getOrElse {
            // The key is gone (a restored or reset phone) or the file is damaged: start again rather than guess.
            sealed.delete(); lost = true; emptyList()
        }
    }

    /** Applies [change] and saves the result; a change that returns null leaves the board as it was. Main thread. */
    @Synchronized fun update(context: Context, change: (List<PhoneTicket>) -> List<PhoneTicket>?): Boolean {
        load(context)
        val next = change(tickets) ?: return false
        val plain = if (next.isEmpty()) null else PhoneBoard.encode(next).toByteArray()
        try { requireNotNull(file).write(plain) } finally { plain?.fill(0) }
        tickets = next
        return true
    }

    fun dismissLost() { lost = false }

    /** Forgets what [load] read, so a test can load the saved file again. */
    @androidx.annotation.VisibleForTesting @Synchronized internal fun reset() { file = null; tickets = emptyList(); lost = false }
}
