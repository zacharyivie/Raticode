package dev.raticode.mobile.live

import org.json.JSONArray
import org.json.JSONObject

/**
 * The phone's model of the desktop's global board and Rem's self-work.
 * The desktop owns the tickets, self-work's schedule and its limits and checks every action again; these rules only decide
 * what the phone offers. Nothing here is saved on the phone.
 */
object Kanban {
    const val BOARD = "kanban.board"
    const val TICKET = "kanban.ticket"
    const val SELF_WORK = "selfwork.read"
    const val SETTINGS = "selfwork.settings"
    const val SEEN = "selfwork.report.seen"
    /** When the self-work running now stops: the user's condition and latest time; desktops whose view has `stop` take it. */
    const val STOP = "selfwork.stop"
    /** The user's change to the self-work objectives, global or one project's own; desktops whose view has `projects` take it. */
    const val OBJECTIVES = "selfwork.objectives"
    /** End now on the timed self-work window running now, Cancel on one coming up; desktops whose schedule has `cancellable` take it. */
    const val WINDOW = "selfwork.window"
    const val PARTICIPANT = "kanban.participant"
    /** One ticket and its history: status changes with their reasons, and comments. */
    const val TIMELINE = "kanban.timeline"
    /** The most Evidence tiles a ticket shows, as many as the desktop sends. */
    const val MAX_EVIDENCE = 60
    val READS = setOf(BOARD, SELF_WORK, TIMELINE)
    val ACTIONS = setOf(TICKET, SETTINGS, SEEN, PARTICIPANT, STOP, OBJECTIVES, WINDOW)
    const val UPDATE_DESKTOP = "Update Raticode on your computer to use the global board and Rem's self-work here."
    const val UPDATE_PARTICIPANTS = "Update Raticode on your computer to see the board's people and their projects here."
    const val UPDATE_COMMENTS = "Update Raticode on your computer to see each ticket's history and comments here."

    /** The tag a guardrail retro puts on the tickets it proposes. */
    const val GUARDRAIL = "Guardrail"
    /** The assignee ID that means Rem itself. */
    const val REM = "rem"
    /** The project filter that shows every ticket. */
    const val ALL = ""
    /** The assignee value for tickets with no one assigned. */
    const val UNASSIGNED = ""
    /** The assignee filter that shows every ticket. */
    const val ANY = "*"

    /** The global board has its own Blocked column, as on the desktop: work that is waiting, stopped or failed. */
    val COLUMNS = listOf("backlog", "todo", "running", "review", "blocked", "done")
    val COLUMN_LABELS = mapOf("backlog" to "Backlog", "todo" to "To do", "running" to "In progress", "review" to "In review", "blocked" to "Blocked", "done" to "Done")
    val STATUS_LABELS = mapOf("backlog" to "Backlog", "todo" to "To do", "in_progress" to "In progress", "in_review" to "In review",
        "blocked" to "Blocked", "done" to "Done", "cancelled" to "Cancelled")
    val PRIORITIES = listOf("low" to "Low", "medium" to "Medium", "high" to "High", "critical" to "Critical")
    private val OPEN = setOf("backlog", "todo", "in_progress", "in_review", "blocked")
    /** The most tickets one ticket may wait for, as on the desktop. */
    const val MAX_WAITS = 20

    fun isOp(op: String) = op in READS || op in ACTIONS
    fun isComment(op: String, params: JSONObject) = op == TICKET && params.optString("action") == "comment"

    /** True for an action's short status line, which isn't a whole board or self-work view. */
    fun isShortAnswer(key: String, body: JSONObject) = when (key) {
        BOARD -> !body.has("tickets")
        SELF_WORK -> !body.has("settings")
        else -> false
    }

    // Board ---------------------------------------------------------------------------------------------------------

    /** Proposed tickets wait for the user's answer in their own list. Cancelled tickets leave the board. */
    fun onBoard(ticket: KanbanTicket) = !ticket.proposed && column(ticket) != null
    fun column(ticket: KanbanTicket) = when (ticket.status) {
        "backlog" -> "backlog"; "todo" -> "todo"; "in_progress" -> "running"; "in_review" -> "review"; "blocked" -> "blocked"; "done" -> "done"; else -> null
    }

    /** Where a ticket may move, as [move] decides. */
    sealed interface Move {
        data class Allowed(val column: String, val pull: Boolean = false, val reopen: Boolean = false) : Move
        data class Refused(val reason: String) : Move
    }

    fun proposed(board: KanbanBoard) = board.tickets.filter { it.proposed && it.status != "cancelled" }
        .sortedWith(compareByDescending<KanbanTicket> { it.createdAt }.thenBy { it.id })

    /** [assignee] is [ANY], [UNASSIGNED] or an assignee's ID. */
    fun matches(ticket: KanbanTicket, assignee: String) = assignee == ANY || ticket.assigneeId == assignee

    /** [project] is a project's name, or [ALL] for every project. */
    fun shown(board: KanbanBoard, assignee: String, project: String = ALL): List<KanbanTicket> =
        board.tickets.filter { onBoard(it) && matches(it, assignee) && (project == ALL || it.project == project) }

    /** The project filter's choices; empty when no ticket on the board names a project. */
    fun projectFilters(board: KanbanBoard): List<Pair<String, String>> {
        val names = board.tickets.filter(::onBoard).map { it.project }.filter { it.isNotBlank() }.distinct().sortedBy { it.lowercase() }
        return if (names.isEmpty()) emptyList() else listOf(ALL to "Any project") + names.map { it to it }
    }

    /** Running first, then flagged, then the highest priority, then the newest. */
    fun ordered(tickets: List<KanbanTicket>): List<KanbanTicket> = tickets.sortedWith(
        compareByDescending<KanbanTicket> { it.running }.thenBy { it.blockReason.isBlank() && it.status != "blocked" }
            .thenBy { rank(it.priority) }.thenByDescending { it.createdAt }.thenBy { it.id })

    private fun rank(priority: String) = when (priority) { "critical" -> 0; "high" -> 1; "medium" -> 2; "low" -> 3; else -> 2 }

    /**
     * The assignee filter's choices. [ANY] shows every ticket. Every ticket has a Rem, so [UNASSIGNED] shows only when a
     * ticket on the board came without one; offered always, it would always show an empty board.
     */
    fun assigneeFilters(board: KanbanBoard): List<Pair<String, String>> =
        listOf(ANY to "Anyone") + (if (board.tickets.any { onBoard(it) && it.assigneeId == UNASSIGNED }) listOf(UNASSIGNED to "Unassigned") else emptyList()) +
            people(board).map { it.id to it.name.ifBlank { it.id } }.ifEmpty { listOf(REM to "Rem") }

    /** A ticket can go to someone else only while it isn't running and hasn't finished. */
    fun canReassign(ticket: KanbanTicket) = !ticket.proposed && !ticket.running && ticket.status in setOf("backlog", "todo", "blocked")

    /** Who a ticket can be given to: the board's participants, Rem when the desktop doesn't list them. */
    fun assignChoices(board: KanbanBoard): List<Pair<String, String>> =
        people(board).map { it.id to it.name.ifBlank { it.id } }.ifEmpty { listOf(REM to "Rem") }

    /** Where a ticket may move. A proposal has to be answered first. */
    fun move(ticket: KanbanTicket, column: String): Move? = when {
        column == "blocked" && ticket.status == "blocked" -> null
        column == "blocked" -> Move.Refused("Tickets move to Blocked on their own when their work is waiting, stopped or failed.")
        ticket.proposed -> Move.Refused("Approve or decline this proposal first.")
        else -> remMove(ticket, column)
    }

    /** Rem's tickets reach Review on their own while their run's review checks the work, and only you mark one done by hand. */
    private fun remMove(ticket: KanbanTicket, column: String): Move? {
        // A paused ticket keeps its run: moving it to In progress resumes that run, nothing else.
        if (ticket.paused.isNotBlank()) return if (column == "running") Move.Allowed(column, pull = true)
            else Move.Refused("This ticket's task is paused. Move it to In progress to resume it, or stop its run first.")
        if (column(ticket) == column) return null
        if (ticket.running) return Move.Refused("This ticket is running. Stop its run or wait for it to finish.")
        return when (column) {
            "running" -> if (ticket.status in setOf("backlog", "todo")) Move.Allowed(column, pull = true)
                else Move.Refused("Move it back to To do before starting it.")
            "review" -> Move.Refused("Rem's tickets move to Review on their own while their run's review checks the work.")
            else -> Move.Allowed(column, reopen = ticket.status in setOf("done", "blocked", "cancelled"))
        }
    }

    /** A column or status in the board's words: "running" and "in_progress" are both In progress. */
    private fun label(column: String) = COLUMN_LABELS[column] ?: STATUS_LABELS[column] ?: column

    /** What a move did, in the desktop's words: "REM-12 cancelled.", "REM-12 started." or "REM-12 moved to Backlog." */
    fun moveNotice(ticket: KanbanTicket, column: String): String {
        val key = ticket.key.ifBlank { "The ticket" }
        val starting = column == "running" || column == "in_progress"
        return when {
            column == "cancelled" -> "$key cancelled."
            starting -> "$key ${if (ticket.paused.isNotBlank()) "resumed" else "started"}."
            else -> "$key moved to ${label(column)}."
        }
    }

    /**
     * Undo sends a ticket back with another move, so it's offered only where that move exists, as the desktop's
     * canUndoMove does: never after starting work, never for a paused ticket, and not back into In review or Blocked,
     * which goes through a review. [ticket] is the ticket as it was before the move. Both apps are tested against
     * protocol/probes/kanban-cases/undo-move.json.
     */
    fun canUndoMove(ticket: KanbanTicket, column: String): Boolean =
        column != "running" && column != "in_progress" && ticket.paused.isBlank() && ticket.status in setOf("backlog", "todo", "done", "cancelled")

    /** A ticket can be cancelled from its page while it isn't proposed, running, paused, done or cancelled already. */
    fun canCancel(ticket: KanbanTicket) = !ticket.proposed && !ticket.running && ticket.paused.isBlank() &&
        ticket.status !in setOf("done", "cancelled")

    /** The move sent back to where [move] began, for Undo, at the revision the board showed after it. */
    fun undo(move: KanbanMove, moved: KanbanTicket): KanbanMove? =
        if (move.back || !canUndoMove(move.before, move.column)) null else KanbanMove(moved, move.before.status, back = true)

    /** The ticket as the board shows it once [move] went through: the same ticket at a newer revision. */
    fun landed(move: KanbanMove, tickets: List<KanbanTicket>): KanbanTicket? =
        tickets.firstOrNull { it.uid == move.before.uid && it.revision > move.before.revision }

    /** The notice once [move] went through. */
    fun notice(move: KanbanMove) =
        if (move.back) "${move.before.key.ifBlank { "The ticket" }} moved back to ${label(move.column)}." else moveNotice(move.before, move.column)

    // Waiting for other tickets ---------------------------------------------------------------------------------------

    /** The card's line: what the ticket still waits for, or empty once every one of them is Done. */
    fun waitsLine(ticket: KanbanTicket): String {
        val left = ticket.waitsFor.filter { it.status != "done" }
        if (left.isEmpty()) return ""
        return "Waits for: " + left.first().title.ifBlank { left.first().key } + if (left.size > 1) " and ${left.size - 1} more" else ""
    }

    /** Tickets on the same board that wait for [ticket], open ones first, by number. Cancelled tickets are left out. */
    fun waitedOnBy(board: KanbanBoard, ticket: KanbanTicket): List<KanbanTicket> = board.tickets.filter { t ->
        t.id != ticket.id && t.status != "cancelled" &&
            t.waitsFor.any { it.id == ticket.id }
    }.sortedWith(compareBy<KanbanTicket> { it.status == "done" }.thenBy { it.key.substringAfterLast('-').toIntOrNull() ?: Int.MAX_VALUE }.thenBy { it.id })

    /** The waits a card or fact can sum up: how many are done of how many. */
    fun waitsDone(ticket: KanbanTicket) = ticket.waitsFor.count { it.status == "done" } to ticket.waitsFor.size

    /** A Rem ticket's kind of work in the new-ticket form's words. */
    val KINDS = listOf("develop" to "Build", "research" to "Research", "maintain" to "Maintain", "errand" to "Errand")
    fun kindLabel(kind: String) = KINDS.firstOrNull { it.first == kind }?.second ?: kind.replaceFirstChar { it.uppercase() }

    fun priorityLabel(priority: String) = PRIORITIES.firstOrNull { it.first == priority }?.second ?: priority.replaceFirstChar { it.uppercase() }

    /** Whether the user can change what a ticket waits for. */
    fun canEditWaits(ticket: KanbanTicket) = !ticket.proposed && ticket.status in OPEN

    /** Tickets this one could also wait for: not itself, not listed already and not cancelled, by number. */
    fun waitChoices(board: KanbanBoard, ticket: KanbanTicket): List<KanbanTicket> {
        val listed = ticket.waitsFor.map { it.id }.toSet()
        return board.tickets.filter { it.id != ticket.id && it.id !in listed && it.status != "cancelled" && it.key.isNotBlank() }.sortedBy { it.key.substringAfterLast('-').toIntOrNull() ?: Int.MAX_VALUE }
    }

    /** The edit that replaces the whole list; the desktop refuses loops and tickets from another board. */
    fun waitsParams(ticket: KanbanTicket, ids: List<String>) = address(ticket, "edit").put("waits_for", JSONArray(ids.distinct().take(MAX_WAITS)))

    /** The card's pill for a ticket that contradicts decisions, e.g. "Violates D-4, D-7"; "" for any other. */
    fun violatesLine(ticket: KanbanTicket) =
        if (ticket.violatesDecisions.isEmpty()) "" else "Violates ${ticket.violatesDecisions.take(3).joinToString(", ")}" +
            (if (ticket.violatesDecisions.size > 3) " +${ticket.violatesDecisions.size - 3}" else "")

    /** Why a ticket names the paired desktop whose self-work pass proposed it. */
    fun proposedOnNote(ticket: KanbanTicket) = "Proposed by a self-work pass that ran on ${ticket.proposedOn}." +
        (if (ticket.proposed) " What another computer proposes always waits for your approval, even with auto-approval on." else "")

    fun blockText(ticket: KanbanTicket) = when {
        ticket.status != "blocked" -> ""
        ticket.blockReason.isNotBlank() -> ticket.blockReason
        else -> "Blocked, with no reason recorded."
    }

    // People --------------------------------------------------------------------------------------------------------

    /** Rem first, then the others by name, as a ticket tool lists its members. */
    fun people(board: KanbanBoard): List<KanbanParticipant> = board.participants.sortedWith(
        compareBy<KanbanParticipant> { !it.isRem }.thenBy { it.name.lowercase() }.thenBy { it.id })

    fun matchesPerson(person: KanbanParticipant, query: String): Boolean {
        val words = query.trim().lowercase().split(Regex("\\s+")).filter { it.isNotEmpty() }
        val text = listOf(person.name, person.title).joinToString(" ").lowercase()
        return words.all { it in text }
    }

    fun person(board: KanbanBoard, id: String) = board.participants.firstOrNull { it.id == id }

    fun projectName(board: KanbanBoard, id: String) = board.projects.firstOrNull { it.id == id }?.name?.ifBlank { null } ?: "A project that isn't open"

    /** Names of the projects [person] can work in, in the desktop's catalog order. */
    fun projectNames(board: KanbanBoard, person: KanbanParticipant): List<String> {
        val order = board.projects.map { it.id }
        return person.projects.sortedBy { id -> order.indexOf(id).let { if (it < 0) Int.MAX_VALUE else it } }.map { projectName(board, it) }
    }

    /** What the list and the person's page say about where this participant can work. */
    fun boundaryText(person: KanbanParticipant): String = when {
        person.projects.isEmpty() && person.hiddenProjects == 0 -> "No projects, so no self-work."
        person.projects.isEmpty() -> "${person.hiddenProjects} ${if (person.hiddenProjects == 1) "project" else "projects"} this phone can't see."
        person.hiddenProjects > 0 -> "Plus ${person.hiddenProjects} this phone can't see."
        person.unavailable.isNotEmpty() -> "${person.unavailable.size} not open on your computer, so unused for now."
        else -> ""
    }

    /** Every project the person can be given, and any they hold that can't be given again, so nothing silently drops. */
    fun projectChoices(board: KanbanBoard, person: KanbanParticipant): List<KanbanProject> {
        val ids = (person.assignable + person.projects).distinct()
        val order = board.projects.map { it.id }
        return ids.map { id -> board.projects.firstOrNull { it.id == id } ?: KanbanProject(id, projectName(board, id), available = false) }.sortedBy { p -> order.indexOf(p.id).let { if (it < 0) Int.MAX_VALUE else it } }
    }

    fun toggled(selected: List<String>, project: String) = if (project in selected) selected - project else selected + project

    fun sameProjects(left: List<String>, right: List<String>) = left.toSet() == right.toSet()

    /** Whether this project can be ticked: it's offered to this person and is open now. Otherwise it can only be unticked. */
    fun canAdd(person: KanbanParticipant, project: KanbanProject) = project.available && project.id in person.assignable && project.id !in person.unavailable

    /** The person a ticket is with: its assignee, or Rem when it has none the board lists. */
    fun assignedPerson(board: KanbanBoard, ticket: KanbanTicket) = person(board, ticket.assigneeId) ?: person(board, REM)

    /** A person's open tickets, running first. Rem has every ticket no one else on the board holds. */
    fun openTicketsOf(board: KanbanBoard, person: KanbanParticipant): List<KanbanTicket> = ordered(board.tickets.filter { t ->
        onBoard(t) && column(t) != "done" && assignedPerson(board, t)?.id == person.id
    })

    /** Why self-work won't take one of Rem's tickets, in the desktop's terms. Empty when it can, or for tickets self-work doesn't choose. */
    fun outsideProject(ticket: KanbanTicket): String {
        if (ticket.status in setOf("done", "cancelled")) return ""
        return when (ticket.selfWorkScope) {
            "no_project" -> "This ticket has no project, so Rem won't pick it up during self-work. Starting it yourself still works."
            "unassigned" -> "Rem isn't assigned to ${ticket.project.ifBlank { "this project" }}, so it won't pick this up during self-work. Starting it yourself still works."
            "unavailable" -> "${ticket.project.ifBlank { "This project" }} isn't open on your computer, so Rem won't pick this up during self-work."
            else -> ""
        }
    }

    /** The same warning for a new Rem ticket being written. */
    fun outsideProject(board: KanbanBoard, projectId: String): String {
        val rem = person(board, REM) ?: return ""
        if (projectId.isBlank()) return "With no project, Rem won't pick this up during self-work."
        if (projectId in rem.projects && projectId !in rem.unavailable) return ""
        return "Rem isn't assigned to ${projectName(board, projectId)}, so it won't pick this up during self-work."
    }

    /** Where to look on the board for one person's tickets: the assignee filter. */
    fun boardFilterFor(person: KanbanParticipant): String = person.id

    // Requests ------------------------------------------------------------------------------------------------------

    /** A ticket's own address on the desktop, repeated on every action. */
    // A desktop from before Organizations was removed also needs scope rem on every ticket action.
    private fun address(ticket: KanbanTicket, action: String) = JSONObject().put("action", action).put("ticket_id", ticket.id).put("scope", "rem")
        .put("expected_revision", ticket.revision)

    fun createParams(title: String, description: String, priority: String, column: String, assignee: String, kind: String = "develop", project: String = "") = JSONObject()
        .put("action", "create").put("scope", "rem").put("title", title.trim().take(TITLE_MAX))
        .put("description", description.trim().take(4000)).put("priority", priority).put("status", if (column == "todo") "todo" else "backlog")
        .put("type", kind)
        .apply {
            if (project.isNotBlank()) put("project_id", project)
            if (assignee != UNASSIGNED) put("assignee_id", assignee)
        }

    /** [choice] is an assignee's ID from [assignChoices]. */
    fun assignParams(ticket: KanbanTicket, choice: String): JSONObject = address(ticket, "assign").put("assignee_id", choice)
    /** A ticket changes its plan (title, details, priority, kind and Done when) while nothing runs on it, proposals included, as on the desktop. */
    fun canEdit(ticket: KanbanTicket) = !ticket.running && ticket.paused.isBlank() && ticket.status in setOf("backlog", "todo", "blocked")

    /** The kinds the edit sheet offers: build, research and maintain, and an errand's own kind so it isn't lost. */
    fun editKinds(ticket: KanbanTicket) = KINDS.filter { it.first != "errand" || ticket.kind == "errand" }

    /** The board sends a description's first [DESCRIPTION_SHOWN] characters; one that long may be cut, so the edit leaves it as it is. */
    const val DESCRIPTION_SHOWN = 4000
    fun descriptionCut(draft: TicketDraft) = draft.description.length >= DESCRIPTION_SHOWN
    const val TITLE_MAX = 500
    const val DONE_WHEN_MAX = 1000

    /** Done when as the desktop keeps it: one check per line, blank lines dropped. */
    private fun doneWhenText(text: String) = text.lines().map { it.trim() }.filter { it.isNotEmpty() }.joinToString("\n")

    /** The fields the edit sheet starts from: [ticket] as it is now. */
    fun draftOf(ticket: KanbanTicket) = TicketDraft(ticket.title, ticket.description, ticket.priority.ifBlank { "medium" },
        ticket.kind.ifBlank { "develop" }, ticket.doneWhen, ticket.revision)

    /**
     * A draft moved onto [newer], a later copy of the ticket it started from ([start]): fields the user hasn't touched follow
     * [newer], what they typed stays, and the result starts from [newer]'s revision. Saving it then leaves the other change alone.
     * Only for a draft without [draftConflicts]: a field both sides changed would otherwise keep what was typed over the other change.
     */
    fun rebaseDraft(start: TicketDraft, draft: TicketDraft, newer: TicketDraft) = TicketDraft(
        if (draft.title == start.title) newer.title else draft.title,
        if (draft.description == start.description) newer.description else draft.description,
        if (draft.priority == start.priority) newer.priority else draft.priority,
        if (draft.kind == start.kind) newer.kind else draft.kind,
        if (draft.doneWhen == start.doneWhen) newer.doneWhen else draft.doneWhen,
        newer.revision)

    /** The fields the edit sheet compares, by the desktop's names, each with its value as Save would send it. */
    private val EDIT_FIELDS: List<Pair<String, (TicketDraft) -> String>> = listOf(
        "title" to { it.title.trim() }, "description" to { it.description.trim() }, "priority" to { it.priority },
        "type" to { it.kind }, "done_when" to { doneWhenText(it.doneWhen) })
    private val EDIT_LABELS = mapOf("title" to "title", "description" to "description", "priority" to "priority", "type" to "kind", "done_when" to "Done when")

    /**
     * The fields the user changed that [newer] changed too, to something else, as on the desktop. Moving the draft onto [newer]
     * would save over that change without a word, so the sheet stays on [start]'s revision and the desktop refuses Save.
     */
    fun draftConflicts(start: TicketDraft, draft: TicketDraft, newer: TicketDraft): List<String> = EDIT_FIELDS
        .filter { (_, value) -> val before = value(start); val mine = value(draft); val theirs = value(newer)
            mine != before && theirs != before && mine != theirs }
        .map { it.first }

    /** The desktop's sentence for [fields] that changed somewhere else while the sheet was open. */
    fun draftConflictNotice(fields: List<String>) = "The ${fields.joinToString(" and ") { EDIT_LABELS[it] ?: it }} changed somewhere else " +
        "while you were editing, so Save would undo that. Copy what you typed, then Cancel to see the new version."

    /** The line under a field that changed somewhere else: what [field] is now in [newer], in the sheet's words. */
    fun conflictLine(field: String, newer: TicketDraft): String {
        val value = when (field) {
            "priority" -> priorityLabel(newer.priority)
            "type" -> kindLabel(newer.kind)
            else -> EDIT_FIELDS.firstOrNull { it.first == field }?.second?.invoke(newer).orEmpty()
        }
        return if (value.isBlank()) "Now empty" else "Now: $value"
    }

    /**
     * The edit for what changed between [start] (the ticket's fields when the sheet opened, or last rebased) and [draft], sent at
     * [start]'s revision, so the desktop refuses it if the ticket changed since; null when nothing changed or the title is empty.
     * A description the board may have cut, and Done when on a desktop that doesn't send it, are left as they are.
     */
    fun editParams(ticket: KanbanTicket, start: TicketDraft, draft: TicketDraft): JSONObject? {
        val name = draft.title.trim().take(TITLE_MAX).takeIf { it.isNotBlank() } ?: return null
        val params = address(ticket, "edit").put("expected_revision", start.revision)
        val addressOnly = params.length()
        if (name != start.title.trim()) params.put("title", name)
        if (!descriptionCut(start) && draft.description.trim() != start.description.trim()) params.put("description", draft.description.trim())
        if (draft.priority != start.priority && PRIORITIES.any { it.first == draft.priority }) params.put("priority", draft.priority)
        if (draft.kind != start.kind && KINDS.any { it.first == draft.kind }) params.put("type", draft.kind)
        val checks = doneWhenText(draft.doneWhen).take(DONE_WHEN_MAX)
        if (ticket.doneWhenKnown && checks != doneWhenText(start.doneWhen)) params.put("done_when", checks)
        return if (params.length() > addressOnly) params else null
    }

    fun moveParams(ticket: KanbanTicket, column: String) = address(ticket, "move").put("column", column)
    /** A priority from [PRIORITIES], set from the ticket's page without opening Edit. */
    fun priorityParams(ticket: KanbanTicket, priority: String) = address(ticket, "edit").put("priority", priority)

    // Changes shown on the tap ------------------------------------------------------------------------------------------

    /** The key a change shown on the tap waits under, apart from the board's, so the board stays usable while it saves. */
    const val CHANGE = "kanban.change"
    /** Asks the desktop for the changed ticket alone. An older desktop ignores it and answers with the whole board. */
    const val ONLY_TICKET = "ticket"
    private val PLAN_FIELDS = setOf("title", "description", "type", "done_when", "project_id")

    /**
     * Whether [params] shows on the tap and saves in the background, one change at a time: a new assignee, a move, approve,
     * decline, a priority or what the ticket waits for. Creating a ticket, a comment and the Edit sheet's save go as before.
     */
    fun showsAtOnce(params: JSONObject): Boolean = when (params.optString("action")) {
        "assign", "move", "approve", "decline" -> true
        "edit" -> (params.has("priority") || params.has("waits_for")) && PLAN_FIELDS.none(params::has)
        else -> false
    }

    /** [ticket] as it shows while [params] saves. What it waits for shows with the desktop's answer, which has the titles. */
    fun preview(ticket: KanbanTicket, params: JSONObject, board: KanbanBoard?): KanbanTicket = when (params.optString("action")) {
        "assign" -> params.optString("assignee_id").let { id -> ticket.copy(assigneeId = id, assignee = board?.let { person(it, id) }?.name ?: ticket.assignee) }
        "move" -> ticket.copy(status = params.optString("column").let { if (it == "running") "in_progress" else it })
        "approve" -> ticket.copy(proposed = false, status = "todo")
        "decline" -> ticket.copy(proposed = false, status = "cancelled")
        "edit" -> if (params.has("priority")) ticket.copy(priority = params.optString("priority").let { if (it == "urgent") "critical" else it }) else ticket
        else -> ticket
    }

    /** [ticket] with every change to it still saving laid over it, oldest first. */
    fun shown(ticket: KanbanTicket, pending: List<KanbanChange>, board: KanbanBoard?): KanbanTicket =
        pending.filter { it.ticketId == ticket.id }.fold(ticket) { shownSoFar, change -> preview(shownSoFar, change.params, board) }

    /** [board] as the phone shows it: the desktop's last answer with each change still saving laid over its ticket. */
    fun shownBoard(board: KanbanBoard?, pending: List<KanbanChange>): KanbanBoard? =
        if (board == null || pending.isEmpty()) board else board.copy(tickets = board.tickets.map { shown(it, pending, board) })

    /**
     * What goes to the desktop when [change]'s turn comes: built then, not on the tap, with the ticket's newest revision on
     * [board], so the second of two quick changes carries the revision the first left. It asks for that ticket alone.
     */
    fun changeRequest(change: KanbanChange, board: KanbanBoard?): JSONObject = JSONObject(change.params.toString()).apply {
        board?.tickets?.firstOrNull { it.id == change.ticketId }?.let { put("expected_revision", it.revision) }
        put("only", ONLY_TICKET)
    }

    /** What a change does, for the message when it can't be saved: "give REM-12 to Cody". */
    fun changeLabel(ticket: KanbanTicket?, params: JSONObject, board: KanbanBoard?): String {
        val key = ticket?.key?.ifBlank { null } ?: "this ticket"
        return when (params.optString("action")) {
            "assign" -> params.optString("assignee_id").let { id -> "give $key to ${board?.let { person(it, id) }?.name?.ifBlank { null } ?: id}" }
            "move" -> when (val column = params.optString("column")) {
                "cancelled" -> "cancel $key"
                "in_progress", "running" -> "start $key"
                else -> "move $key to ${label(column)}"
            }
            "approve" -> "approve $key"
            "decline" -> "decline $key"
            "edit" -> when {
                params.has("priority") -> "set $key's priority to ${priorityLabel(params.optString("priority").let { if (it == "urgent") "critical" else it })}"
                params.has("waits_for") -> "change what $key waits for"
                else -> "change $key"
            }
            else -> "change $key"
        }
    }

    /** The message a refused change leaves until it's dismissed, with the desktop's reason. */
    fun refusedNotice(change: KanbanChange, detail: String) =
        "Couldn't ${change.label}, so it's back as it was. ${detail.trim().ifBlank { "Your computer didn't save it." }}"

    /** The changes left once [refused] was refused: it and every later change to the same ticket go back with it. */
    fun afterRefusal(pending: List<KanbanChange>, refused: KanbanChange) = pending.filterNot { it.ticketId == refused.ticketId && it.seq >= refused.seq }

    /** True for the desktop's one-ticket answer; an older desktop answers with the whole board instead. */
    fun isTicketAnswer(body: JSONObject) = body.has("ticket") && !body.has("tickets")

    /** [board] with a one-ticket answer laid in: the ticket replaces its old copy, or leaves the board when the answer is null. */
    fun withAnswer(board: KanbanBoard, ticketId: String, body: JSONObject): KanbanBoard {
        val fresh = body.optJSONObject("ticket")?.takeIf { it.optString("scope", "rem") == "rem" }?.let(::ticket)?.takeIf { it.id == ticketId }
        return board.copy(tickets = if (fresh == null) board.tickets.filterNot { it.id == ticketId } else board.tickets.map { if (it.id == ticketId) fresh else it })
    }
    fun commentParams(ticket: KanbanTicket, body: String) = address(ticket, "comment").put("body", body.trim())
    /** The read for a ticket's history, by its ID. */
    fun timelineParams(id: String): JSONObject = JSONObject().put("ticket_id", id).put("scope", "rem")
    fun timelineKey(params: JSONObject) = TIMELINE + ":" + params.optString("ticket_id")

    // Timeline ------------------------------------------------------------------------------------------------------

    /** How an entry is colored: by the column it moved to. Comments have no column. */
    fun tone(comment: TicketComment) = when {
        comment.kind != "status" -> "note"
        comment.to == "blocked" -> "bad"
        comment.to == "done" -> "done"
        comment.to == "in_review" -> "review"
        comment.to == "in_progress" -> "run"
        else -> "idle"
    }

    fun headline(comment: TicketComment) = comment.title.ifBlank {
        if (comment.kind == "status" && comment.to.isNotBlank()) "Moved to ${STATUS_LABELS[comment.to] ?: comment.to}" else ""
    }

    fun move(comment: TicketComment) = if (comment.kind == "status" && comment.from.isNotBlank() && comment.to.isNotBlank())
        "${STATUS_LABELS[comment.from] ?: comment.from} → ${STATUS_LABELS[comment.to] ?: comment.to}" else ""

    fun checksLine(checks: List<TicketCheck>): String {
        if (checks.isEmpty()) return ""
        val passed = checks.count { it.result == "pass" }
        return if (passed == checks.size) (if (passed == 1) "The check passed" else "All $passed checks passed") else "$passed of ${checks.size} checks passed"
    }

    fun parseTimeline(json: JSONObject) = TicketTimeline(json.optJSONObject("ticket")?.let(::ticket)?.takeIf { it.id.isNotBlank() },
        json.objects("comments").map { c -> TicketComment(c.optString("id"), c.optString("at"), c.optString("author", "system"), c.optString("author_name"),
            c.optString("kind", "comment"), c.optString("title"), c.optString("body"), c.optString("details"), c.optString("from"), c.optString("to"),
            c.objects("checks").map { TicketCheck(it.optString("name"), it.optString("result")) }.filter { it.name.isNotBlank() }, c.optString("thread_id")) },
        json.optInt("earlier"), json.optBoolean("can_comment", true),
        if (json.has("evidence_files")) evidence(json) else null)

    /** A ticket's Evidence, newest first: file links only, each with the ID that opens it. */
    private fun evidence(json: JSONObject) = json.objects("evidence_files").mapNotNull { f ->
        val id = f.optString("id").take(40).takeIf { it.isNotBlank() } ?: return@mapNotNull null
        (ChatLinks.classify(f.optString("href")) as? ChatLink.File)?.let { link ->
            TicketEvidence(id, f.optString("name").take(160).ifBlank { link.name }, f.optLong("size").coerceAtLeast(0), link,
                f.optString("at").take(40), f.optString("author").take(120).ifBlank { "Worker" }, f.optBoolean("missing"))
        }
    }.take(MAX_EVIDENCE)

    /** Who linked an evidence file and when, such as "Worker · 5 min ago". */
    fun evidenceLine(file: TicketEvidence, whenText: String) = listOf(file.author, whenText).filter { it.isNotBlank() }.joinToString(" · ")

    /** How a tile names its ticket and file to the desktop; null when the ticket can't be named. */
    fun evidenceSource(ticket: KanbanTicket, file: TicketEvidence): LinkSource? =
        LinkSource.evidence(ticket.id, file.id)
    fun decideParams(ticket: KanbanTicket, approve: Boolean, reason: String = "") = address(ticket, if (approve) "approve" else "decline")
        .apply { if (!approve && reason.isNotBlank()) put("reason", reason.trim().take(1000)) }

    /** [autoApprove] true is sent only after the user confirmed what it allows, so it carries that confirmation. */
    fun settingsParams(settings: SelfWorkSettings, enabled: Boolean? = null, maxThreads: Int? = null, autoPull: Boolean? = null, autoApprove: Boolean? = null,
                       retryBlocked: Boolean? = null, dailyCap: Int? = null, allowanceMode: String? = null, paceAim: Int? = null, paceLead: Int? = null,
                       sessionTokens: Long? = null, dailyTokens: Long? = null, rateLimit: Int? = null) =
        JSONObject().put("expected_revision", settings.revision).apply {
            enabled?.let { put("enabled", it) }
            sessionTokens?.let { put("session_token_limit", it.coerceIn(0, TOKEN_LIMIT_MAX)) }
            dailyTokens?.let { put("daily_token_limit", it.coerceIn(0, TOKEN_LIMIT_MAX)) }
            rateLimit?.let { put("rate_limit_percent", it.coerceIn(0, 100)) }
            dailyCap?.let { put("daily_allowance_percent", it.coerceIn(0, 100)) }
            allowanceMode?.takeIf { it in ALLOWANCE_MODES.map { (value, _) -> value } }?.let { put("allowance_mode", it) }
            paceAim?.let { put("pace_aim_percent", it.coerceIn(1, 100)) }
            paceLead?.let { put("pace_lead_hours", it.coerceIn(0, 24)) }
            maxThreads?.let { put("max_threads", it) }
            autoPull?.let { put("auto_pull_backlog", it) }
            retryBlocked?.let { put("retry_blocked", it) }
            autoApprove?.let { put("auto_approve_proposals", it); if (it) put("confirm_auto_approve", true) }
        }

    /** What the daily cap row says under its title. */
    fun dailyCapDetail(view: SelfWorkView): String = if ((view.settings.dailyCap ?: 0) > 0)
        "Self-work starts nothing new once it used this much of a weekly allowance today, counted for each account it runs on. Your own use of that account while it runs counts too. Resets at midnight."
    else "Off. Set how much of a weekly allowance self-work may use each day."

    fun dailyCapLabel(cap: Int) = if (cap <= 0) "Off" else "$cap%"

    // Limits --------------------------------------------------------------------------------------------------------------

    /** The most tokens a token limit takes, as on the desktop. */
    const val TOKEN_LIMIT_MAX = 1_000_000_000_000L

    /** The token limits − and + step through, 0 for no limit; a number set on the computer steps to its neighbours here. */
    val TOKEN_STEPS = listOf(0L, 100_000L, 250_000L, 500_000L, 1_000_000L, 2_000_000L, 5_000_000L, 10_000_000L, 20_000_000L, 50_000_000L,
        100_000_000L, 200_000_000L, 500_000_000L, 1_000_000_000L)

    /** The token limit one − ([up] false) or + ([up] true) from [value] within 0 and [max]; [value] itself when there is no step that way. */
    fun tokenStep(value: Long, up: Boolean, max: Long = TOKEN_LIMIT_MAX): Long {
        val steps = TOKEN_STEPS.filter { it <= max }
        return if (up) steps.firstOrNull { it > value } ?: value else steps.lastOrNull { it < value } ?: value
    }

    /** The rate-limit stop one − or + from [value], in steps of 5 percent within 0 and [max]. */
    fun rateStep(value: Int, up: Boolean, max: Int = 100): Int =
        (if (up) (value / 5 + 1) * 5 else (value - 1).coerceAtLeast(0) / 5 * 5).coerceIn(0, max)

    /** A token count as the desktop writes it: 500k, 2M, 1.5M. */
    fun tokenLabel(count: Long): String = when {
        count >= 1_000_000 -> "${trimmed(count / 1_000_000.0)}M"
        count >= 1_000 -> "${trimmed(count / 1_000.0)}k"
        else -> "$count"
    }

    private fun trimmed(value: Double): String = String.format(java.util.Locale.ROOT, "%.1f", value).removeSuffix(".0")

    /** `selfwork.window` params: End now on the window running now, or Cancel on one coming up. */
    fun cancelWindowParams(window: SelfWorkWindow) = JSONObject().put("action", "cancel").put("window_id", window.id)

    /**
     * The lowest daily cap the row steps to. With Daily cap chosen it is 1%, as on the desktop: Off is a choice of
     * Allowance use, and a cap of 0 would quietly turn it off. A desktop without that choice turns the cap off at 0.
     */
    fun dailyCapMin(settings: SelfWorkSettings): Int = if (settings.allowanceMode == "daily") 1 else 0

    /** How self-work uses a weekly allowance: one choice of three, in the desktop's order. */
    val ALLOWANCE_MODES = listOf("off" to "Off", "daily" to "Daily cap", "pace" to "Pace to reset")

    /** What the Allowance use row says under its title for the choice in effect. */
    fun allowanceDetail(mode: String): String = when (mode) {
        "pace" -> "Starts new work only while the account is under a line that reaches the aim shortly before its weekly reset, and under its 5-hour window's own line when it has one. Running work and your own work are never held."
        "daily" -> "Caps how much of a weekly allowance self-work may use each day."
        else -> "Self-work uses the allowance whenever threads are free."
    }

    /** A note when the rate-limit stop would halt self-work before Pace to reset reaches its aim; null when it wouldn't. */
    fun paceRateWarning(settings: SelfWorkSettings, rateLimitPercent: Int): String? =
        if (settings.allowanceMode == "pace" && rateLimitPercent in 1 until settings.paceAim)
            "Rate limit use stops self-work at $rateLimitPercent%, before the pace aim of ${settings.paceAim}%." else null

    /** One provider's self-work account change; "" goes back to Rem's setting. */
    fun accountParams(settings: SelfWorkSettings, provider: String, choice: String) = JSONObject().put("expected_revision", settings.revision)
        .put("provider_accounts", JSONObject().put(provider, choice))

    /** The choices for [row], value to label, with a removed account kept so the row still shows it. */
    fun accountChoices(row: SelfWorkAccount): List<Pair<String, String>> {
        val choices = listOf("" to "Rem’s setting (${row.remSettingLabel})", "@default" to "Default sign-in", "auto" to "Choose by usage") +
            row.accounts.map { it to it }
        return if (choices.any { it.first == row.choice }) choices else choices + (row.choice to "${row.choice} (removed)")
    }

    fun accountLabel(row: SelfWorkAccount) = accountChoices(row).firstOrNull { it.first == row.choice }?.second ?: row.choice

    fun seenParams(report: SelfWorkReport) = JSONObject().put("updated_at", report.updatedAt)

    /** [projects] replaces what this phone can see; [revision] is the one the edit began from, so a change made elsewhere isn't overwritten. */
    fun participantParams(person: KanbanParticipant, projects: List<String>, revision: Long = person.revision) = JSONObject()
        .put("participant_id", person.id).put("projects", JSONArray(projects.distinct().sorted())).put("expected_revision", revision)

    // Self-work ---------------------------------------------------------------------------------------------------------

    /** One line for what self-work is doing now. */
    fun status(view: SelfWorkView): String {
        val s = view.settings; val state = view.state
        return when {
            !s.enabled || state.mode == "off" -> "Self-work is off"
            state.detail.isNotBlank() -> state.detail
            state.mode == "paused" -> "Self-work is paused"
            state.mode == "working" -> state.threadLimit.let { limit -> "Working in ${state.activeThreads} of $limit ${if (limit == 1) "thread" else "threads"}" }
            else -> "Starts after ${s.idleMinutes} minutes without a message from you"
        }
    }

    /** What the backlog setting does now: with the board off on the computer, it has nothing to pull. */
    fun autoPullDetail(view: SelfWorkView) =
        if (!view.state.boardEnabled) "Needs the Kanban board. It's off on your computer, so Rem doesn't take tickets."
        else afterTodos(view.settings.autoPull)

    /** What "Retry blocked tasks" does now, under its switch, as on the desktop. */
    fun retryBlockedDetail(on: Boolean, name: String = "Rem") =
        if (on) "$name picks its own tasks back up when they were blocked in the last 24 hours, at most twice each. Older ones stay blocked."
        else "Off: $name leaves its blocked tasks as they are until you move them or reply in their thread."

    /** What auto-approval does now, under its switch. */
    fun autoApproveDetail(view: SelfWorkView): String {
        if (!view.state.boardEnabled) return "Needs the Kanban board. It's off on your computer, so Rem makes no tickets."
        if (view.settings.autoApprove != true) return "Off: ideas from Rem's research wait in Backlog for your approval."
        val then = if (view.settings.autoPull) "Rem ranks them and works on the best ones." else "They wait in Backlog until you move them, or turn on backlog pulling."
        return "On: new ideas go to Backlog approved, marked Auto-approved, until self-work ends (${view.state.autoApprovedSession} this session). $then"
    }

    /** What turning auto-approval on allows, shown before the user confirms it. */
    fun autoApproveWarning(view: SelfWorkView) = listOf(
        "While you're away, tickets Rem's research proposes go to Backlog already approved, for as long as self-work runs, without you reading them first.",
        if (view.settings.autoPull) "Backlog pulling is on, so Rem will also work on them, inside its projects and limits."
        else "Backlog pulling is off, so they wait in Backlog until you move them or turn pulling on.",
        "Ideas already waiting for you stay yours to decide. Rem still can't mark its own tickets Done, and you can edit or cancel any ticket it approved.")

    /** What self-work does without the board, or null while the board is on. */
    fun boardOffNote(view: SelfWorkView) = if (view.state.boardEnabled) null
        else "The Kanban board is off on your computer, so Rem leaves tickets alone. It researches its projects and lists the ideas in the report."

    /** What self-work does once its To do list is empty, in the words the setting explains. */
    fun afterTodos(autoPull: Boolean) =
        if (autoPull) "When To do is empty, Rem pulls work from Backlog and does it."
        else "When To do is empty, Rem reviews and deduplicates Backlog and proposes new tickets for you."

    /** The short line on Rem's home page, or empty while the report has nothing new to say. */
    fun reportHeadline(report: SelfWorkReport?): String {
        if (report == null || !report.unseen || report.isEmpty) return ""
        val toApprove = report.ticketsAdded.count { it.proposed }
        val autoApproved = report.ticketsAdded.count { it.autoApproved }
        val finished = report.workDone.count { it.state == "done" }
        // The desktop sends oldest first. A retry may have a different thread for the same ticket.
        val blocked = report.workDone.filter { it.ticketId.isNotEmpty() || it.threadId.isNotEmpty() }
            .associateBy { if (it.ticketId.isNotEmpty()) "ticket:${it.ticketId}" else "thread:${it.threadId}" }
            .values.count { it.state == "blocked" || it.state == "still_blocked" }
        val researched = report.workDone.count { it.state == "researched" }
        val parts = listOfNotNull(
            report.ticketsAdded.size.takeIf { it > 0 }?.let { "$it ${if (it == 1) "ticket" else "tickets"} added" },
            toApprove.takeIf { it > 0 }?.let { "$it to approve" },
            autoApproved.takeIf { it > 0 }?.let { "$it auto-approved" },
            finished.takeIf { it > 0 }?.let { "$it done" },
            researched.takeIf { it > 0 }?.let { "$it researched" },
            blocked.takeIf { it > 0 }?.let { "$it ${if (it == 1) "needs" else "need"} you" },
            report.duplicatesMerged.size.takeIf { it > 0 }?.let { "$it merged" })
        return parts.joinToString(" · ").ifBlank { report.notes.lastOrNull()?.text.orEmpty().lineSequence().first().take(120) }
    }

    // Parsing -------------------------------------------------------------------------------------------------------

    // A desktop from before Organizations was removed may still send organization tickets and their workers: they are left out.
    fun parseBoard(json: JSONObject) = KanbanBoard(json.objects("tickets").filter { it.optString("scope", "rem") == "rem" }.map(::ticket).filter { it.id.isNotBlank() },
        json.optInt("earlier"), participants(json), json.objects("projects").map { KanbanProject(it.optString("project_id"), it.optString("name"), it.optBoolean("available", true)) }.filter { it.id.isNotBlank() },
        json.has("participants"))

    private fun participants(json: JSONObject) = json.objects("participants").filter { it.optString("kind", "rem") == "rem" }.map { p -> KanbanParticipant(p.optString("participant_id"), p.optString("kind", "rem"),
        p.optString("name"), p.optString("title"), p.optBoolean("paused"),
        p.strings("projects"), p.strings("assignable"), p.optInt("hidden_projects"), p.optLong("revision"), p.strings("unavailable"),
        p.optString("picture").ifBlank { "rem" }.take(20), RemPictureParts.parse(p)) }.filter { it.id.isNotBlank() }.distinctBy { it.id }

    private fun ticket(t: JSONObject) = KanbanTicket(t.optString("ticket_id"), t.optString("key"), t.optString("title"), t.optString("description"), t.optString("status"),
        t.optString("priority", "medium").let { if (it == "urgent") "critical" else it }, t.optString("assignee_id"), t.optString("assignee"), t.optBoolean("proposed"), t.optString("proposal_reason"),
        t.optString("duplicate_of"), t.optString("created_by"), t.optString("created_at"), t.optString("updated_at"), t.optLong("revision", 1),
        t.optBoolean("running"), t.optString("block_reason"), t.optString("summary"), t.optString("type"), t.optString("project"), t.optString("project_id"), t.optString("self_work_scope"),
        RunPause.by(t.optString("paused")), t.optBoolean("auto_approved"),
        // An older desktop sends none of these, and the ticket waits for nothing.
        t.objects("waits_for").take(MAX_WAITS).map { w -> TicketWait(w.optString("ticket_id").take(128), w.optString("key").takeIf { TicketMentions.KEY.matches(it) }.orEmpty(),
            w.optString("title").take(200), w.optString("status").take(20)) }.filter { it.id.isNotBlank() },
        t.optBoolean("waiting"), t.optString("wait_notice").take(1200),
        // An older desktop sends neither; the ticket then breaks no decision as far as the phone knows.
        t.strings("violates_decisions").take(MAX_WAITS), t.optString("violation_reason").take(1200),
        // An older desktop sends no tags.
        t.strings("tags").take(5).map { it.take(40) },
        // An older desktop never names one: its proposals all came from itself.
        proposedOn = t.optString("proposed_on").take(100),
        // An older desktop doesn't send it, and the ticket shows no finish line.
        doneWhen = t.optString("done_when").take(1000), doneWhenKnown = t.has("done_when"),
        // An older desktop sends neither, and the ticket says nothing about objectives.
        objective = t.optJSONObject("objective")?.optString("text").orEmpty().take(OBJECTIVE_TEXT_MAX),
        objectiveLeft = t.optString("objective_left").take(500))

    fun parseSelfWork(json: JSONObject): SelfWorkView {
        val s = json.optJSONObject("settings"); val l = json.optJSONObject("limits"); val st = json.optJSONObject("state"); val r = json.optJSONObject("report")
        val low = l?.optInt("max_threads_min", 1) ?: 1
        val high = (l?.optInt("max_threads_max", 8) ?: 8).coerceAtLeast(low)
        return SelfWorkView(
            SelfWorkSettings(s?.optBoolean("enabled") == true, (s?.optInt("max_threads", low) ?: low), s?.optBoolean("auto_pull_backlog") == true,
                s?.optInt("idle_minutes", 15) ?: 15, s?.optLong("revision", 0) ?: 0,
                // An older desktop has no windows, so the saved switch is the one in effect.
                (s?.opt("saved_enabled") as? Boolean) ?: (s?.optBoolean("enabled") == true),
                // An older desktop can't approve self-work's tickets, so the phone shows no switch.
                s?.opt("auto_approve_proposals") as? Boolean,
                // An older desktop has no daily cap, so the phone shows no row for it.
                s?.takeIf { it.has("daily_allowance_percent") }?.optInt("daily_allowance_percent")?.coerceIn(0, 100),
                // An older desktop has only the daily cap, so the phone shows no Allowance use choice.
                s?.optString("allowance_mode")?.takeIf { mode -> ALLOWANCE_MODES.any { it.first == mode } },
                (s?.optInt("pace_aim_percent", 97) ?: 97).coerceIn(1, 100), (s?.optInt("pace_lead_hours", 3) ?: 3).coerceIn(0, 24),
                s?.optInt("rate_limit_percent", 0)?.coerceIn(0, 100) ?: 0,
                // An older desktop has no token limits, so the phone shows no Limits group.
                s?.takeIf { it.has("session_token_limit") }?.optLong("session_token_limit")?.coerceIn(0, TOKEN_LIMIT_MAX),
                (s?.optLong("daily_token_limit", 0) ?: 0).coerceIn(0, TOKEN_LIMIT_MAX),
                // An older desktop has no "Retry blocked tasks" switch, so the phone shows none.
                s?.opt("retry_blocked") as? Boolean),
            SelfWorkLimits(low, high, (l?.optInt("daily_allowance_percent_max", 100) ?: 100).coerceIn(1, 100),
                (l?.optInt("pace_aim_percent_min", 1) ?: 1).coerceIn(1, 100), (l?.optInt("pace_aim_percent_max", 100) ?: 100).coerceIn(1, 100),
                (l?.optInt("pace_lead_hours_max", 24) ?: 24).coerceIn(0, 168),
                (l?.optLong("token_limit_max", TOKEN_LIMIT_MAX) ?: TOKEN_LIMIT_MAX).coerceIn(0, TOKEN_LIMIT_MAX),
                (l?.optInt("rate_limit_percent_max", 100) ?: 100).coerceIn(1, 100)),
            SelfWorkState(st?.optString("mode", "off") ?: "off", st?.optInt("active_threads") ?: 0, st?.optInt("todo_remaining") ?: 0,
                st?.optString("last_prompt_at").orEmpty(), st?.optString("starts_at").orEmpty(), st?.optString("detail").orEmpty(),
                st?.optInt("thread_limit", 0)?.takeIf { it > 0 } ?: (s?.optInt("max_threads", low) ?: low), st?.optInt("proposals_waiting") ?: 0,
                st?.takeIf { it.has("assigned_projects") }?.optInt("assigned_projects"), st?.optInt("outside_projects") ?: 0,
                // An older desktop doesn't say, and always worked with the board.
                st?.optBoolean("board_enabled", true) ?: true,
                st?.optInt("paused_threads") ?: 0, st?.optInt("paused_for_you") ?: 0, st?.optInt("auto_approved_session") ?: 0,
                st?.optJSONObject("daily_allowance")?.optString("message").orEmpty().take(400),
                st?.optJSONObject("daily_allowance")?.let { it.optInt("cap_percent") > 0 && !it.optBoolean("available", true) } ?: false,
                st?.optJSONObject("allowance_pace")?.optString("message").orEmpty().take(400),
                st?.optJSONObject("allowance_pace")?.let { it.optString("mode") == "pace" && !it.isNull("starts") && it.optInt("starts", 1) == 0 } ?: false,
                st?.optString("limit_reason").orEmpty().take(400)),
            r?.let { report -> SelfWorkReport(report.optString("since"), report.optString("updated_at"), report.optBoolean("unseen"), report.optString("summary"),
                report.objects("tickets_added").map { ReportTicket(it.optString("ticket_id"), it.optString("title"),
                    it.optBoolean("proposed"), it.optString("at"), it.optBoolean("auto_approved"),
                    it.optString("computer_name").take(100)) },
                report.objects("work_done").map { ReportWork(it.optString("ticket_id"), it.optString("title"), it.optString("state"), it.optString("summary"),
                    it.optString("thread_id"), it.optString("at")) },
                report.objects("duplicates_merged").map { ReportMerged(it.optString("ticket_id"), it.optString("title"), it.optString("kept_title"), it.optString("reason"), it.optString("at")) },
                report.objects("notes").map { ReportNote(it.optString("text"), it.optString("at")) }) },
            json.optJSONObject("schedule")?.let(::schedule),
            json.objects("accounts").take(40).map { a -> SelfWorkAccount(a.optString("provider").take(40), a.optString("label").take(80).ifBlank { a.optString("provider").take(40) },
                a.optString("choice").take(128), a.optString("rem_setting_label").take(140).ifBlank { "Default sign-in" }, a.strings("accounts").take(100).map { it.take(128) }) }
                .filter { it.provider.isNotBlank() },
            json.optJSONObject("stop")?.let(::stop),
            json.optJSONObject("objectives")?.let(::objectives),
            // An older desktop has no levels of effort, and the phone keeps the objectives read-only.
            json.optJSONArray("projects")?.let { json.objects("projects").take(PROJECTS_MAX).map(::project).filter { it.projectId.isNotBlank() } })
    }

    private fun project(p: JSONObject) = SelfWorkProject(p.optString("project_id").take(36), p.optString("name").take(160).ifBlank { "Project" },
        p.optInt("effort_percent").coerceIn(0, EFFORT_MAX), p.optInt("target_threads").coerceIn(0, 64), p.optInt("running_threads").coerceIn(0, 64))

    /** The self-work objectives the desktop lists, open ones first and newest first. An older desktop sends none, and the page shows no card. */
    private fun objectives(o: JSONObject): SelfWorkObjectives = objectivesIn(o).copy(
        // Each of Rem's projects' own objectives, by project ID; none from an older desktop.
        projects = o.optJSONObject("projects")?.let { all ->
            all.keys().asSequence().take(PROJECTS_MAX).mapNotNull { key -> all.optJSONObject(key)?.let { key.take(36) to objectivesIn(it) } }.toMap()
        }.orEmpty(),
        // An older desktop leaves it out: its edits keep each objective where it is.
        movable = o.optBoolean("movable"),
        // Each project's latest Ask Rem by project ID, and whether this desktop takes the ask; neither from an older one.
        asking = o.optJSONObject("asking")?.let { all ->
            all.keys().asSequence().take(PROJECTS_MAX).mapNotNull { key -> all.optJSONObject(key)?.let(::objectiveAsk)?.let { key.take(36) to it } }.toMap()
        }.orEmpty(),
        askable = o.optBoolean("askable"))

    private fun objectiveAsk(a: JSONObject): ObjectiveAsk? = a.optString("state").takeIf { it in ASK_STATES }
        ?.let { ObjectiveAsk(it, a.optString("message").take(400), a.optInt("added").coerceIn(0, 5)) }

    private val ASK_STATES = setOf("asking", "added", "failed")

    private fun objectivesIn(o: JSONObject): SelfWorkObjectives {
        val items = o.objects("items").take(OBJECTIVES_MAX).map { i ->
            SelfWorkObjective(i.optString("id").take(64), i.optString("text").take(OBJECTIVE_TEXT_MAX), i.optString("done_when").take(500),
                i.optBoolean("done"), i.optString("done_by").take(20), i.optString("done_evidence").take(700), i.optString("created_by").take(20),
                i.optBoolean("done") && i.optBoolean("stale"))
        }.filter { it.id.isNotBlank() && it.text.isNotBlank() }
        // The desktop sends them in this order; the stable sort only keeps a group from mixing into another.
        val ordered = items.sortedBy { if (it.stale) 2 else if (it.done) 1 else 0 }
        val stale = items.count { it.stale }
        val done = items.count { it.done } - stale
        // The counts cover the whole list, beyond what one answer holds; worked out from the items when missing.
        return SelfWorkObjectives(ordered, o.optInt("open", items.size - done - stale).coerceAtLeast(0), o.optInt("done", done).coerceAtLeast(0),
            o.optInt("stale", stale).coerceAtLeast(0), o.optInt("total", items.size).coerceAtLeast(items.size), o.optLong("revision", 0))
    }

    // Rem's projects: level of effort and their own objectives ------------------------------------------------------------

    private const val PROJECTS_MAX = 40
    const val EFFORT_MAX = 100
    /** How far one tap moves a project's level of effort. */
    const val EFFORT_STEP = 5
    const val OBJECTIVE_DONE_WHEN_MAX = 500

    /** Whether the desktop takes objective changes and levels of effort from the phone: it sends `projects`. */
    fun canChangeObjectives(view: SelfWorkView) = view.projects != null

    /**
     * Whether each project's level of effort has − and +. The levels total 100%, so Rem's only project holds 100% and
     * the desktop refuses any other number for it: then the project's line shows its level of effort without buttons.
     */
    fun canChangeEffort(view: SelfWorkView) = canChangeObjectives(view) && view.projects.orEmpty().size > 1

    /** A project's threads now against its share, as the desktop words it: "2 of 7 threads". */
    fun projectThreads(project: SelfWorkProject) = "${project.runningThreads} of ${project.targetThreads} ${if (project.targetThreads == 1) "thread" else "threads"}"

    /** A project section's second line: its level of effort and threads. */
    fun projectLine(project: SelfWorkProject) = "Level of effort ${project.effortPercent}% · ${projectThreads(project)}"

    /** `selfwork.settings` params that set one project's level of effort; the desktop rescales the others to total 100. */
    fun effortParams(settings: SelfWorkSettings, projectId: String, percent: Int) = JSONObject().put("expected_revision", settings.revision)
        .put("project_effort", JSONObject().put(projectId, percent.coerceIn(0, EFFORT_MAX)))

    /** Where a self-work view is kept: [SELF_WORK] for Rem's, `selfwork.read:<id>` for an added Rem's own. */
    fun selfWorkKey(remId: String?) = if (remId.isNullOrBlank() || remId == Rems.DEFAULT_ID) SELF_WORK else "$SELF_WORK:$remId"

    /** `selfwork.objectives` params that add an objective: a global one, or [projectId]'s own. Null with no text. */
    fun addObjectiveParams(objectives: SelfWorkObjectives, text: String, doneWhen: String, projectId: String? = null): JSONObject? {
        val goal = text.trim().take(OBJECTIVE_TEXT_MAX).takeIf { it.isNotBlank() } ?: return null
        return JSONObject().put("action", "add").put("text", goal).put("done_when", doneWhen.trim().take(OBJECTIVE_DONE_WHEN_MAX))
            .put("expected_revision", objectives.revision).apply { projectId?.takeIf { it.isNotBlank() }?.let { put("project_id", it) } }
    }

    /**
     * `selfwork.objectives` params that edit an objective's text and finish line. [scope] is where it applies: a project ID,
     * [EVERY_PROJECT] for the global ones, or null to leave it where it is, as an older desktop (not [SelfWorkObjectives.movable])
     * needs. Null with no text.
     */
    fun editObjectiveParams(objectives: SelfWorkObjectives, item: SelfWorkObjective, text: String, doneWhen: String, scope: String? = null): JSONObject? {
        val goal = text.trim().take(OBJECTIVE_TEXT_MAX).takeIf { it.isNotBlank() } ?: return null
        return JSONObject().put("action", "edit").put("id", item.id).put("text", goal).put("done_when", doneWhen.trim().take(OBJECTIVE_DONE_WHEN_MAX))
            .put("expected_revision", objectives.revision).apply {
                when {
                    scope == null || !objectives.movable -> Unit
                    scope == EVERY_PROJECT -> put("global", true)
                    else -> put("project_id", scope)
                }
            }
    }

    /** An edit's Applies to for the global objectives, which steer every project. */
    const val EVERY_PROJECT = ""

    /** The list [item] is in: [EVERY_PROJECT] for the global ones, else its project's ID. */
    fun objectiveScope(objectives: SelfWorkObjectives, item: SelfWorkObjective) =
        objectives.projects.entries.firstOrNull { (_, own) -> own.items.any { it.id == item.id } }?.key ?: EVERY_PROJECT

    /** `selfwork.objectives` params that check an objective off, or reopen a done one. */
    fun toggleObjectiveParams(objectives: SelfWorkObjectives, item: SelfWorkObjective) = JSONObject()
        .put("action", if (item.done) "uncheck" else "check").put("id", item.id).put("expected_revision", objectives.revision)

    /**
     * `selfwork.objectives` params for Ask Rem: the desktop has Rem read [projectId]'s project and add three to five broad,
     * open-ended objectives self-work can follow for a whole session. Desktops whose objectives view has `askable` take it.
     */
    fun askObjectivesParams(projectId: String) = JSONObject().put("action", "ask").put("project_id", projectId)

    /** What Ask Rem's button says when held down or read aloud. */
    const val ASK_REM_HINT = "Rem reads this project's docs, code, recent commits, board and objectives, then adds 3 to 5 broad, " +
        "open-ended objectives self-work can follow for a whole session."

    /**
     * What a project's Ask Rem row shows, as the desktop's askLine: whether the button waits, whether the line is an error, and
     * the line. [sending] is this phone's own press until the desktop answers.
     */
    fun askLine(ask: ObjectiveAsk?, sending: Boolean = false): AskLine = when {
        ask?.state == "asking" -> AskLine(true, false, ask.message)
        sending -> AskLine(true, false, "Asking Rem…")
        ask?.state == "failed" -> AskLine(false, true, ask.message)
        ask?.state == "added" -> AskLine(false, false, ask.message)
        else -> AskLine(false, false, "")
    }

    /** `selfwork.objectives` params that remove an objective. */
    fun removeObjectiveParams(objectives: SelfWorkObjectives, item: SelfWorkObjective) = JSONObject()
        .put("action", "remove").put("id", item.id).put("expected_revision", objectives.revision)

    /** A project's own objectives, or an empty list when it has none yet. */
    fun projectObjectives(objectives: SelfWorkObjectives, projectId: String) =
        objectives.projects[projectId] ?: SelfWorkObjectives(emptyList(), 0, 0, 0, 0, objectives.revision)

    // Self-work objectives ------------------------------------------------------------------------------------------------

    const val OBJECTIVE_TEXT_MAX = 200
    private const val OBJECTIVES_MAX = 500

    /** The card's count for this session, as the desktop shows it: "5", "2/5" once some are done, or "" when none is current. */
    fun objectivesCount(objectives: SelfWorkObjectives): String {
        val total = objectives.open + objectives.done
        return if (total == 0) "" else if (objectives.done > 0) "${objectives.done}/$total" else "$total"
    }

    /** What the card says with no current objective, as the desktop words it. */
    fun objectivesEmpty(objectives: SelfWorkObjectives) =
        if (objectives.stale > 0) "None for this session yet." else "None yet. When self-work starts with none, Rem writes its own, each with a finish line."

    /** An objective's details, one per line, as the desktop shows them: its finish line, who checked it off and why, and who wrote it. */
    fun objectiveDetails(item: SelfWorkObjective): String = buildList {
        add(if (item.doneWhen.isNotBlank()) "Done when: ${item.doneWhen}" else "Open-ended: no finish line, so Rem never checks it off.")
        if (item.done) {
            val who = if (item.doneBy == "rem") "Rem" else "You"
            add("$who checked it off${item.doneEvidence.takeIf { it.isNotBlank() }?.let { ": $it" } ?: "."}")
            if (item.stale) add("Stale: done in an earlier self-work session, so it doesn't count toward this one.")
        }
        if (item.createdBy == "rem") add("Written by Rem.")
    }.joinToString("\n")

    /**
     * A Rem ticket's line about the self-work objectives, as the desktop's objectiveLine: the one it advances, or, while
     * objectives are open, that self-work leaves it. Null when there is nothing to say, such as on a done ticket.
     */
    fun objectiveLine(ticket: KanbanTicket): TicketObjective? {
        if (ticket.status in setOf("done", "cancelled")) return null
        if (ticket.objective.isNotBlank()) return TicketObjective(false, ticket.objective, "Advances the self-work objective “${ticket.objective}”.")
        if (ticket.objectiveLeft.isNotBlank()) return TicketObjective(true, "Not on an objective: self-work leaves it", ticket.objectiveLeft)
        return null
    }

    /** The ticket page's Objective text: the detail, and for a ticket self-work leaves, how to start it anyway. */
    fun objectivePageText(line: TicketObjective) = if (line.off) "${line.detail} Move it to In progress to start it anyway." else line.detail

    /** When self-work stops. An older desktop sends none, and the page offers no stop condition. */
    private fun stop(s: JSONObject) = SelfWorkStop(s.optBoolean("active"), s.optLong("revision"), s.optString("condition").take(MAX_STOP_CONDITION),
        s.optString("no_later_than").takeUnless { s.isNull("no_later_than") }.orEmpty().take(80), s.optString("no_later_than_label").take(160),
        s.optString("label").take(700), s.optJSONObject("judgment")?.let(::judgment), s.optBoolean("judging"), s.optBoolean("judge_failed"),
        s.optJSONObject("last")?.let { l -> SelfWorkLastStop(l.optString("condition").take(MAX_STOP_CONDITION), l.optString("no_later_than_label").take(160),
            l.optJSONObject("judgment")?.let(::judgment), l.optString("stopped_by").take(20), l.optString("ended_at").takeUnless { l.isNull("ended_at") }.orEmpty().take(80)) }
            ?.takeIf { it.condition.isNotBlank() || it.noLaterThanLabel.isNotBlank() })

    private fun judgment(j: JSONObject) = StopJudgment(j.optBoolean("met"), j.optString("evidence").take(400), j.optString("at_label").take(160))

    // When self-work stops ----------------------------------------------------------------------------------------------

    const val MAX_STOP_CONDITION = 500
    private val CLOCK = Regex("^([01]?\\d|2[0-3]):[0-5]\\d$")

    /** Whether [text] is a 24-hour HH:MM time the desktop takes. */
    fun validClock(text: String) = CLOCK.matches(text.trim())

    /**
     * `selfwork.stop` params from the editor: [condition] (blank clears it) and [time] HH:MM with [day] today, tonight,
     * tomorrow or "" for the next time it comes round. A blank time keeps the latest time from [stop] if it has one.
     */
    fun stopParams(stop: SelfWorkStop, condition: String, time: String, day: String) = JSONObject().apply {
        put("expected_revision", stop.revision)
        put("condition", condition.trim().take(MAX_STOP_CONDITION))
        val clock = time.trim()
        if (clock.isBlank()) {
            if (!stop.active || stop.noLaterThan.isBlank()) put("no_later_than", JSONObject.NULL)
        } else put("no_later_than", JSONObject().put("time", clock).apply { if (day in setOf("today", "tonight", "tomorrow")) put("day", day) })
    }

    /** `selfwork.stop` params that clear the condition and the latest time. */
    fun clearStopParams(stop: SelfWorkStop) = JSONObject().put("clear", "both").put("expected_revision", stop.revision)

    /** The last judgment as one line: "Last check 8:15 PM today: not met. REM-206 is still in review." */
    fun stopJudgmentLine(stop: SelfWorkStop): String? = when {
        stop.judging -> "Checking the condition now…"
        stop.judgment != null -> "Last check ${stop.judgment.atLabel}: ${if (stop.judgment.met) "met" else "not met"}." +
            stop.judgment.evidence.takeIf { it.isNotBlank() }?.let { " $it" }.orEmpty()
        stop.condition.isNotBlank() -> "Not checked yet: Rem checks it after each self-work task finishes."
        else -> null
    }?.let { if (stop.judgeFailed) "$it The last check failed; Rem tries again in 10 minutes." else it }

    /** How the last stop went, after its self-work ended. */
    fun lastStopLine(last: SelfWorkLastStop): String = when {
        last.stoppedBy == "done_when" -> "Stopped: “${last.condition}” was met." + last.judgment?.evidence?.takeIf { it.isNotBlank() }?.let { " $it" }.orEmpty()
        last.stoppedBy == "no_later_than" -> "Stopped at its latest time${last.noLaterThanLabel.takeIf { it.isNotBlank() }?.let { ", $it" }.orEmpty()}."
        last.condition.isNotBlank() -> "Self-work ended before “${last.condition}” was met."
        else -> "Self-work ended before its latest time."
    }

    /** Timed self-work windows. An older desktop sends none, and the page shows nothing new. */
    private fun schedule(s: JSONObject) = SelfWorkSchedule(s.optString("timezone").take(64), s.optJSONObject("active")?.let(::window)?.takeIf { it.id.isNotBlank() },
        s.objects("upcoming").take(5).map(::window).filter { it.id.isNotBlank() },
        s.optJSONObject("last_period")?.let { p -> SelfWorkPeriod(p.optString("id").take(128), p.optString("started_at").take(80), p.optString("ended_at").take(80),
            p.optString("ended_by").take(20), p.optString("summary").take(600), (p.opt("message_id") as? String).orEmpty().trim().take(160)) }?.takeIf { it.id.isNotBlank() },
        // An older desktop doesn't take selfwork.window, so its windows show without End now and Cancel.
        s.optBoolean("cancellable"))

    private fun window(w: JSONObject) = SelfWorkWindow(w.optString("id").take(128), w.optString("start_at").take(80),
        w.optString("end_at").takeUnless { w.isNull("end_at") }.orEmpty().take(80), w.optString("until").take(40), w.optString("timezone").take(64),
        w.optString("after_end", "restore").take(20), w.optBoolean("wait_for_idle"), w.optString("label").take(160), w.optString("end_label").take(160),
        w.optString("after_label").take(80))

    // Self-work windows -------------------------------------------------------------------------------------------------

    /** Said while a timed window keeps self-work on although its switch is saved off; null otherwise or from an older desktop. */
    fun windowNote(view: SelfWorkView): String? {
        val s = view.settings
        if (s.savedEnabled == s.enabled || !s.enabled) return null
        return if (view.schedule?.active?.afterEnd == "on") "On for this window; stays on after it." else "On for this window; goes back to off after it."
    }

    /** A window's second line: when it ends and what the switch does then, as the desktop words them. */
    fun windowDetail(window: SelfWorkWindow, idleMinutes: Int): String = listOfNotNull(
        listOfNotNull(window.endLabel.takeIf { it.isNotBlank() }?.let { "Ends $it" }, window.afterLabel.takeIf { it.isNotBlank() })
            .joinToString(", ").takeIf { it.isNotBlank() },
        if (window.waitForIdle) "Waits for $idleMinutes quiet minutes first" else null).joinToString(" · ")

    /** How a period of self-work ended, in words. */
    fun periodEnd(period: SelfWorkPeriod): String = when (period.endedBy) {
        "window" -> "Its window ended"
        "user" -> "Turned off"
        "condition" -> "Its running tasks finished"
        "done_when" -> "Its stop condition was met"
        "no_later_than" -> "Reached its latest stop time"
        else -> "Ended"
    }

    private fun JSONObject.objects(key: String): List<JSONObject> = optJSONArray(key)?.let { a -> (0 until a.length()).mapNotNull { a.optJSONObject(it) } }.orEmpty()
    private fun JSONObject.strings(key: String): List<String> = optJSONArray(key)?.let { a -> (0 until a.length()).map { a.optString(it) }.filter { it.isNotBlank() } }.orEmpty()
}

/** A ticket another one waits for. [status] is a board status, or `removed` when it no longer exists. */
data class TicketWait(val id: String, val key: String, val title: String, val status: String)
/**
 * One ticket's history from the desktop, oldest first. [earlier] counts older entries left out. [ticket] is the ticket as the desktop has it now.
 * [evidence] is null from a desktop that doesn't gather the files its workers link.
 */
data class TicketTimeline(val ticket: KanbanTicket?, val comments: List<TicketComment>, val earlier: Int, val canComment: Boolean,
                          val evidence: List<TicketEvidence>? = null)
/** A file a ticket's worker linked in a reply. [missing] means it is gone from the desktop since. */
data class TicketEvidence(val id: String, val name: String, val size: Long, val link: ChatLink.File, val at: String, val author: String, val missing: Boolean)
/** A status change, with its reason from the run or review, or a comment. [author] is `system`, `rem`, `user` or `worker`. */
data class TicketComment(val id: String, val at: String, val author: String, val authorName: String, val kind: String, val title: String,
                         val body: String, val details: String, val from: String, val to: String, val checks: List<TicketCheck>, val threadId: String = "")
/** An acceptance check as the review judged it: `pass`, `fail` or not yet known. */
data class TicketCheck(val name: String, val result: String)
data class KanbanTicket(val id: String, val key: String, val title: String,
                        val description: String, val status: String, val priority: String, val assigneeId: String, val assignee: String, val proposed: Boolean,
                        val proposalReason: String, val duplicateOf: String, val createdBy: String, val createdAt: String, val updatedAt: String,
                        val revision: Long, val running: Boolean, val blockReason: String,
                        /** What Rem's last run on it said. */
                        val summary: String = "",
                        /** `develop`, `research`, `maintain` or `errand` on Rem's tickets. */
                        val kind: String = "",
                        /** The project's name, never its folder. */
                        val project: String = "",
                        /** The project's ID in this phone's catalog, when it has one. */
                        val projectId: String = "",
                        /** Whether self-work can take it: `assigned`, `unassigned`, `unavailable` or `no_project`. */
                        val selfWorkScope: String = "",
                        /** Its task is paused: "user", or "priority" when self-work made way for the user's own work. */
                        val paused: String = "",
                        /** Self-work approved it on its own, with auto-approval on; the user hasn't reviewed it. */
                        val autoApproved: Boolean = false,
                        /** Tickets on the same board that must be Done before self-work starts this one. */
                        val waitsFor: List<TicketWait> = emptyList(),
                        /** True while any of [waitsFor] isn't Done. */
                        val waiting: Boolean = false,
                        /** Set when one of [waitsFor] was cancelled or removed; the ticket stays put until the user decides. */
                        val waitNotice: String = "",
                        /** IDs of decisions in force it contradicts; self-work won't start it until the ticket or a decision changes. */
                        val violatesDecisions: List<String> = emptyList(),
                        /** Why it contradicts them, as the desktop recorded it. */
                        val violationReason: String = "",
                        /** Labels such as `Guardrail`, for a ticket a guardrail retro proposed. */
                        val tags: List<String> = emptyList(),
                        /** The paired desktop a self-work pass ran on (Run there) when it proposed this; such a proposal always waits for the user. */
                        val proposedOn: String = "",
                        /** Its finish line as stored: each non-empty line is one check its review makes. */
                        val doneWhen: String = "",
                        /** False from an older desktop that doesn't send Done when, which then can't change it either. */
                        val doneWhenKnown: Boolean = true,
                        /** The text of the open self-work objective it advances, or empty. */
                        val objective: String = "",
                        /** Why self-work leaves it while objectives are open, or empty. */
                        val objectiveLeft: String = "") {
    val guardrail get() = Kanban.GUARDRAIL in tags
    /** [doneWhen]'s checks, one per non-empty line. */
    val doneWhenLines get() = doneWhen.lines().map { it.trim() }.filter { it.isNotEmpty() }
    /** The ticket's ID, unique on the board. */
    val uid get() = id
}
/** What the edit sheet holds for a Rem ticket: its five editable fields, and the ticket's revision they were read at. */
data class TicketDraft(val title: String, val description: String, val priority: String, val kind: String, val doneWhen: String, val revision: Long)
/** A move sent from this phone: [before] is the ticket as it was, [column] where it went. [back] marks an Undo. */
/** A board change shown on the tap and saved in its turn: [seq] orders them, [label] names it if it's refused. */
data class KanbanChange(val seq: Long, val ticketId: String, val params: JSONObject, val label: String)

/**
 * Board changes shown on the tap and saved one at a time, oldest first, as the desktop's board does. Each request is built
 * when its turn comes, from the board as the desktop last answered, so it carries the ticket's newest revision. A refused
 * change goes back with every later change to the same ticket. The client sends what [next] returns and reports each answer.
 */
class KanbanChangeQueue {
    /** Every change not yet answered, the one on its way first. */
    var pending: List<KanbanChange> = emptyList(); private set
    /** The change on its way, if any. */
    var sending: KanbanChange? = null; private set
    private var seq = 0L

    /** Adds a change to [ticket] (as shown, for its label) and says whether it can go now: nothing else is on its way. */
    fun add(params: JSONObject, ticket: KanbanTicket?, board: KanbanBoard?): Boolean {
        pending = pending + KanbanChange(++seq, params.optString("ticket_id"), JSONObject(params.toString()), Kanban.changeLabel(ticket, params, board))
        return sending == null
    }

    /** The next change and its request, now on its way, or null when nothing is left. [board] is the desktop's last answer. */
    fun next(board: KanbanBoard?): Pair<KanbanChange, JSONObject>? {
        if (sending != null) return null
        val head = pending.firstOrNull() ?: return null
        sending = head
        return head to Kanban.changeRequest(head, board)
    }

    /** The change on its way was saved; returns [board] with the desktop's answer in it, or null when it carried none. */
    fun saved(board: KanbanBoard?, body: JSONObject): KanbanBoard? {
        val head = sending ?: return null
        sending = null
        pending = pending.filterNot { it.seq == head.seq }
        return when {
            Kanban.isTicketAnswer(body) -> board?.let { Kanban.withAnswer(it, head.ticketId, body) }
            // An older desktop ignores the one-ticket request and answers with the whole board.
            body.has("tickets") -> Kanban.parseBoard(body)
            else -> null
        }
    }

    /** The change on its way was refused for [detail]: it and the later changes to its ticket go back. Returns the message. */
    fun refused(detail: String): String? {
        val head = sending ?: return null
        sending = null
        pending = Kanban.afterRefusal(pending, head)
        return Kanban.refusedNotice(head, detail)
    }

    fun clear() { pending = emptyList(); sending = null }
}
data class KanbanMove(val before: KanbanTicket, val column: String, val back: Boolean = false) {
    fun params() = Kanban.moveParams(before, column)
}
/** [earlier] counts tickets the desktop left out to keep the answer small. */
data class KanbanBoard(val tickets: List<KanbanTicket>, val earlier: Int,
                       val participants: List<KanbanParticipant> = emptyList(), val projects: List<KanbanProject> = emptyList(),
                       /** False from a desktop that doesn't send participants yet. */
                       val participantsKnown: Boolean = false)
/** [available] is false once the project is closed or gone on the computer. */
data class KanbanProject(val id: String, val name: String, val available: Boolean = true)
/**
 * Someone on the board. [projects] and [assignable] are catalog IDs; [hiddenProjects] counts assigned projects this phone
 * has no ID for. The desktop enforces these during self-work.
 */
data class KanbanParticipant(val id: String, val kind: String, val name: String, val title: String, val paused: Boolean, val projects: List<String>, val assignable: List<String>, val hiddenProjects: Int, val revision: Long,
                             /** Assigned projects that can't be used now, such as one closed on the computer. */
                             val unavailable: List<String> = emptyList(),
                             /** Its picture's colour; each of the user's Rems is its own participant ([Rems]). */
                             val picture: String = "rem", val pictureParts: RemPictureParts? = null) {
    val isRem get() = id == Kanban.REM
    /** As a Rem for its picture and name. */
    val person get() = RemPerson(id, name, picture, isDefault = isRem, pictureParts = pictureParts)
}
/**
 * [enabled] is the state in effect, on while a timed window runs; [savedEnabled] is the switch as saved, what self-work
 * returns to after the window.
 */
data class SelfWorkSettings(val enabled: Boolean, val maxThreads: Int, val autoPull: Boolean, val idleMinutes: Int, val revision: Long,
                            val savedEnabled: Boolean = enabled,
                            /** Whether self-work approves its own backlog tickets; null from a desktop that can't. Only the user turns it on. */
                            val autoApprove: Boolean? = null,
                            /** Percent of a weekly allowance (of each account self-work runs on) self-work may use a day, 0 for no cap; null from a desktop without it. */
                            val dailyCap: Int? = null,
                            /** `off`, `daily` (Daily cap) or `pace` (Pace to reset); null from a desktop that has only the daily cap. */
                            val allowanceMode: String? = null,
                            /** Pace to reset: the percent to have used by the reset, and how many hours before it to get there. */
                            val paceAim: Int = 97, val paceLead: Int = 3,
                            /** The rate-limit stop's percent, 0 for none. */
                            val rateLimitPercent: Int = 0,
                            /** Tokens self-work may use in one session, 0 for no limit; null from a desktop without token limits. */
                            val sessionTokenLimit: Long? = null,
                            /** Tokens self-work may use since midnight on the computer, 0 for no limit. */
                            val dailyTokenLimit: Long = 0,
                            /** Whether self-work picks the Rem's own blocked tasks back up (blocks from the last 24 hours); null from a desktop without the switch. */
                            val retryBlocked: Boolean? = null)
/**
 * A timed self-work window. [endAt] is empty when it ends on a condition: [until] `running_done` waits for the tasks that ran
 * when it was set. [afterEnd] is `restore`, `on` or `off`. The labels come formatted from the desktop and show as they are.
 */
data class SelfWorkWindow(val id: String, val startAt: String, val endAt: String, val until: String, val timezone: String, val afterEnd: String,
                          val waitForIdle: Boolean, val label: String, val endLabel: String, val afterLabel: String)
/** The last period of self-work: [endedBy] is `window`, `user` or `condition`; [messageId] is the Rem chat message with the full report. */
data class SelfWorkPeriod(val id: String, val startedAt: String, val endedAt: String, val endedBy: String, val summary: String, val messageId: String)
/** [active] runs now; [upcoming] haven't started, soonest first. [cancellable] says the desktop takes End now and Cancel from here. */
data class SelfWorkSchedule(val timezone: String, val active: SelfWorkWindow?, val upcoming: List<SelfWorkWindow>, val lastPeriod: SelfWorkPeriod?,
                            val cancellable: Boolean = false) {
    val isEmpty get() = active == null && upcoming.isEmpty() && lastPeriod == null
}
data class SelfWorkLimits(val min: Int, val max: Int, val dailyCapMax: Int = 100, val paceAimMin: Int = 1, val paceAimMax: Int = 100, val paceLeadMax: Int = 24,
                          val tokenLimitMax: Long = Kanban.TOKEN_LIMIT_MAX, val rateLimitMax: Int = 100)
/** [mode] is `off`, `waiting`, `working` or `paused`. */
data class SelfWorkState(val mode: String, val activeThreads: Int, val todoRemaining: Int, val lastPromptAt: String, val startsAt: String, val detail: String,
                         /** How many threads Rem may use now, which available slots can hold below the maximum. */
                         val threadLimit: Int = 1, val proposalsWaiting: Int = 0,
                         /** How many projects Rem can use for self-work now; null from a desktop without assignments. */
                         val assignedProjects: Int? = null,
                         /** To-dos and backlog tickets waiting outside Rem's projects. */
                         val outsideProjects: Int = 0,
                         /** Whether the desktop shows the Kanban board. Off, self-work runs research tasks and leaves tickets alone. */
                         val boardEnabled: Boolean = true,
                         /** Self-work tasks paused now; they hold no thread. */
                         val pausedThreads: Int = 0,
                         /** Of those, the ones that made way for the user's own work and resume on their own. */
                         val pausedForYou: Int = 0,
                         /** Tickets self-work approved on its own this session. */
                         val autoApprovedSession: Int = 0,
                         /** Today's use of the weekly allowance of the account self-work runs on, in the desktop's words; empty when there's nothing to say. */
                         val dailyAllowance: String = "",
                         /** The daily cap is on but the desktop has no current usage reading, so self-work starts nothing new. */
                         val dailyAllowanceUnknown: Boolean = false,
                         /** Pace to reset's line in the desktop's words: the percent used against the pace line and how many tasks may start. */
                         val allowancePace: String = "",
                         /** Pace to reset is holding new starts now. */
                         val paceHolding: Boolean = false,
                         /** Why a limit stops self-work starting new work now, in the desktop's words; empty when none does. */
                         val limitReason: String = "")
data class ReportTicket(val id: String, val title: String, val proposed: Boolean, val at: String,
                        val autoApproved: Boolean = false,
                        /** The paired desktop whose self-work pass proposed it, or empty. */
                        val computerName: String = "")
data class ReportWork(val ticketId: String, val title: String, val state: String, val summary: String, val threadId: String, val at: String)
data class ReportMerged(val ticketId: String, val title: String, val keptTitle: String, val reason: String, val at: String)
data class ReportNote(val text: String, val at: String)
data class SelfWorkReport(val since: String, val updatedAt: String, val unseen: Boolean, val summary: String, val ticketsAdded: List<ReportTicket>, val workDone: List<ReportWork>,
                          val duplicatesMerged: List<ReportMerged> = emptyList(), val notes: List<ReportNote> = emptyList()) {
    /** The desktop always writes a summary, even with nothing to report. */
    val isEmpty get() = ticketsAdded.isEmpty() && workDone.isEmpty() && duplicatesMerged.isEmpty() && notes.isEmpty()
}
/** [schedule] is null from a desktop without timed windows. */
data class SelfWorkView(val settings: SelfWorkSettings, val limits: SelfWorkLimits, val state: SelfWorkState, val report: SelfWorkReport?,
                        val schedule: SelfWorkSchedule? = null,
                        /** One row per provider with accounts; empty from a desktop without self-work accounts. */
                        val accounts: List<SelfWorkAccount> = emptyList(),
                        /** When self-work stops; null from a desktop without stop conditions. */
                        val stop: SelfWorkStop? = null,
                        /** Self-work's objectives; null from a desktop that doesn't send them. Changed here when [projects] is set, else read-only. */
                        val objectives: SelfWorkObjectives? = null,
                        /** Rem's projects with their level of effort and threads; null from a desktop without them, which takes no objective changes. */
                        val projects: List<SelfWorkProject>? = null)
/** One of Rem's projects in self-work: its share of the threads in percent, and the threads it holds now against its target. */
data class SelfWorkProject(val projectId: String, val name: String, val effortPercent: Int, val targetThreads: Int, val runningThreads: Int)
/**
 * One self-work objective. [doneWhen] is its finish line, empty for an open-ended one; [doneBy] is `rem` or `user`;
 * [stale] marks one done in a self-work session that has ended.
 */
data class SelfWorkObjective(val id: String, val text: String, val doneWhen: String, val done: Boolean, val doneBy: String, val doneEvidence: String,
                             val createdBy: String, val stale: Boolean)
/** [items] are open first, then done, then stale, newest first in each; [open] and [done] count this session's, [stale] earlier ones, [total] all. */
data class SelfWorkObjectives(val items: List<SelfWorkObjective>, val open: Int, val done: Int, val stale: Int, val total: Int,
                              /** The list's revision, which a change names so two devices can't overwrite each other. */
                              val revision: Long = 0,
                              /** Each of Rem's projects' own objectives, by project ID. */
                              val projects: Map<String, SelfWorkObjectives> = emptyMap(),
                              /** Whether an edit may move an objective to another project or the global ones; false from an older desktop. */
                              val movable: Boolean = false,
                              /** Each project's latest Ask Rem, by project ID. */
                              val asking: Map<String, ObjectiveAsk> = emptyMap(),
                              /** Whether the desktop takes Ask Rem from the phone; false from an older desktop. */
                              val askable: Boolean = false) {
    val current get() = items.filterNot { it.stale }
    val staleItems get() = items.filter { it.stale }
}
/** One project's latest Ask Rem on the desktop: [state] is asking, added or failed; [message] is the line for the user. */
data class ObjectiveAsk(val state: String, val message: String, val added: Int)
/** An Ask Rem row: [busy] while Rem is writing (the button waits), [error] when [text] says why it failed. */
data class AskLine(val busy: Boolean, val error: Boolean, val text: String)
/** A ticket's objective line: [short] for its card, [detail] for its page; [off] when self-work leaves it. */
data class TicketObjective(val off: Boolean, val short: String, val detail: String)
/**
 * When the self-work running now stops: at [condition] (the user's words, judged by Rem on the desktop) or [noLaterThan]
 * at the latest, whichever comes first. [active] is false when neither is set; [last] is the stop of the last session.
 */
data class SelfWorkStop(val active: Boolean, val revision: Long, val condition: String, val noLaterThan: String, val noLaterThanLabel: String,
                        val label: String, val judgment: StopJudgment?, val judging: Boolean, val judgeFailed: Boolean, val last: SelfWorkLastStop?)
/** Rem's last answer about the condition, with its evidence from the records. */
data class StopJudgment(val met: Boolean, val evidence: String, val atLabel: String)
/** [stoppedBy] is `done_when`, `no_later_than`, or "" when self-work ended some other way first. */
data class SelfWorkLastStop(val condition: String, val noLaterThanLabel: String, val judgment: StopJudgment?, val stoppedBy: String, val endedAt: String)
/**
 * Which account self-work's runs use with [provider]. [choice] is "" for Rem's setting, "@default" for the default
 * sign-in, "auto" to choose by usage, or an account name. [remSettingLabel] says what Rem's setting is.
 */
data class SelfWorkAccount(val provider: String, val label: String, val choice: String, val remSettingLabel: String, val accounts: List<String>)
