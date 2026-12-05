package dev.raticode.mobile.live

import org.json.JSONObject

/** The global board's filters on this phone. The column on screen is kept too, so the board opens where you left it. */
data class GlobalBoardFilters(val assignee: String = Kanban.ANY, val project: String = Kanban.ALL, val column: String = "todo") {
    /** How many filters narrow the tickets shown. */
    val active get() = listOf(assignee != Kanban.ANY, project != Kanban.ALL).count { it }
    /** Every filter off; the column stays. */
    fun cleared() = copy(assignee = Kanban.ANY, project = Kanban.ALL)
}

/**
 * Board filters kept on this phone for the global board. They come back after leaving the board and after the app closes.
 * They stay on the phone; the desktop keeps its own. A saved person or project that is no longer there falls back to
 * showing everything for that filter alone.
 */
object BoardFilters {
    const val GLOBAL = "global"
    const val GLOBAL_TAB = "global.tab"
    /** The global board's sections, as in KanbanTabs. */
    val TABS = setOf("board", "proposed", "people", "self")
    private const val MAX_TEXT = 500

    private fun read(text: String?): JSONObject? = text?.let { runCatching { JSONObject(it) }.getOrNull() }
    private fun JSONObject.text(name: String, fallback: String): String =
        (opt(name) as? String)?.takeIf { it.length <= MAX_TEXT } ?: fallback

    fun parseGlobal(text: String?): GlobalBoardFilters {
        val json = read(text) ?: return GlobalBoardFilters()
        val default = GlobalBoardFilters()
        return GlobalBoardFilters(json.text("assignee", default.assignee), json.text("project", default.project),
            json.text("column", default.column).takeIf { it in Kanban.COLUMNS } ?: default.column)
    }

    fun parseTab(text: String?): String = text?.takeIf { it in TABS } ?: "board"

    fun encode(filters: GlobalBoardFilters, at: Long): String = JSONObject().put("assignee", filters.assignee)
        .put("project", filters.project).put("column", filters.column).put("at", at).toString()

    /** Saved filters of the removed Organizations' boards, to forget. */
    fun removed(keys: Set<String>): List<String> = keys.filter { it.startsWith("organization:") }

    /** The filters as the board can show them: a person or project no longer on it shows everything again. */
    fun live(filters: GlobalBoardFilters, board: KanbanBoard): GlobalBoardFilters {
        val assignee = filters.assignee.takeIf { a -> Kanban.assigneeFilters(board).any { it.first == a } } ?: Kanban.ANY
        val project = filters.project.takeIf { p -> p == Kanban.ALL || Kanban.projectFilters(board).any { it.first == p } } ?: Kanban.ALL
        return filters.copy(assignee = assignee, project = project)
    }
}
