package dev.raticode.mobile.live

import org.json.JSONObject
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter

/**
 * The desktop's last answer for the screens the phone opens most, kept on this phone so they show at once after the app
 * starts, marked with when they came, until this session's first read replaces them. They live in their own encrypted
 * file ([DeviceStore.writeViews]), apart from the journal, so the journal's frequent saves don't grow with them, and
 * are written on their own thread a few seconds after they change. Without desktop control the phone keeps none.
 */
object SavedViews {
    /** Rem's chat and tasks, the board, self-work, usage, desktop settings, decisions, Rems, computers, workflows and memory. */
    val KEYS = setOf("rem.home", Kanban.BOARD, Kanban.SELF_WORK, "usage.overview", "settings.get", RemDecisions.READ, Rems.READ,
        Computers.READ, Workflows.LIST, "rem.memories")
    /** A bigger answer isn't kept: it would slow every write for one screen. */
    const val MAX_VIEW_CHARS = 4 * 1024 * 1024
    /** The most all kept answers take together; the oldest go first. Below [DeviceStore.MAX_VIEWS_BYTES]. */
    const val MAX_TOTAL_CHARS = 8 * 1024 * 1024
    /** How long after a change the file is written, so a chat that changes every second writes about once in this time. */
    const val SAVE_DELAY_MS = 5_000L

    /** One kept answer: when it came ([at], epoch milliseconds) and its JSON text. */
    data class Entry(val at: Long, val body: String)

    fun keeps(key: String, body: String): Boolean = key in KEYS && body.length <= MAX_VIEW_CHARS

    /** The file's text: newest answers first, as many as fit in [MAX_TOTAL_CHARS]. */
    fun encode(entries: Map<String, Entry>): String {
        val out = JSONObject()
        var total = 0L
        entries.entries.sortedByDescending { it.value.at }.forEach { (key, entry) ->
            if (!keeps(key, entry.body) || total + entry.body.length > MAX_TOTAL_CHARS) return@forEach
            total += entry.body.length
            out.put(key, JSONObject().put("at", entry.at).put("body", entry.body))
        }
        return JSONObject().put("version", 1).put("views", out).toString()
    }

    /** Reads [encode]'s text back. Keys this version doesn't keep and malformed entries are left out. */
    fun decode(text: String): Map<String, Entry> {
        val root = runCatching { JSONObject(text) }.getOrNull() ?: return emptyMap()
        if (root.optInt("version") != 1) return emptyMap()
        val views = root.optJSONObject("views") ?: return emptyMap()
        return views.keys().asSequence().mapNotNull { key ->
            val item = views.optJSONObject(key) ?: return@mapNotNull null
            val body = item.optString("body")
            if (!keeps(key, body) || item.optLong("at") <= 0) null else key to Entry(item.getLong("at"), body)
        }.toMap()
    }

    /** Each entry as the screen shows it ([DesktopViews.parse]); one this version can't read is left out. */
    fun parse(entries: Map<String, Entry>): Map<String, Any> = entries.mapNotNull { (key, entry) ->
        runCatching { DesktopViews.parse(key, JSONObject(entry.body)) }.getOrNull()?.let { view ->
            // A saved picture can still be shown, but only a live reply tells us what we can save now.
            key to if (view is RemsSettings) view.copy(supportsPictureParts = false) else view
        }
    }.toMap()

    /**
     * What to read once after connecting, besides the [open] screen: Rem's chat and, from a desktop with the board, the
     * board, so the first tap on either shows them current.
     */
    fun prefetch(kanban: Boolean, open: String?): List<String> = listOfNotNull("rem.home", Kanban.BOARD.takeIf { kanban }).filter { it != open }

    /**
     * The line over a screen showing its kept copy: when it came, and whether it is updating, offline or failed to
     * refresh. [at] and [now] are epoch milliseconds; a copy from another day names the day too.
     */
    fun note(at: Long, now: Long, connected: Boolean, error: String?, zone: ZoneId = ZoneId.systemDefault(), use24Hour: Boolean = false): String {
        val time = Instant.ofEpochMilli(at).atZone(zone)
        val clock = DateTimeFormatter.ofPattern(if (use24Hour) "H:mm" else "h:mm a", java.util.Locale.US).format(time)
        val sameDay = time.toLocalDate() == Instant.ofEpochMilli(now).atZone(zone).toLocalDate()
        val sent = if (sameDay) "at $clock" else "on ${DateTimeFormatter.ofPattern("MMM d", java.util.Locale.US).format(time)}, $clock"
        return when {
            !connected -> "Offline. Showing what your computer sent $sent."
            error != null -> "Couldn't refresh: ${error.trim().trimEnd('.')}. Showing what your computer sent $sent."
            else -> "Showing what your computer sent $sent. Updating…"
        }
    }
}
