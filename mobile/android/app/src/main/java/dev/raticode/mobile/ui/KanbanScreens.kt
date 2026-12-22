package dev.raticode.mobile.ui

import androidx.activity.compose.BackHandler
import androidx.annotation.RequiresApi
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.pager.HorizontalPager
import androidx.compose.foundation.pager.rememberPagerState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.ArrowDropDown
import androidx.compose.material.icons.filled.Check
import androidx.compose.material.icons.filled.Close
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.listSaver
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.*
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import dev.raticode.mobile.live.*
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

internal object KanbanTabs {
    const val BOARD = "board"
    const val PROPOSED = "proposed"
    const val PEOPLE = "people"
    const val SELF = "self"
    /** The board kept on this phone, which works without the computer too. */
    const val PHONE = "phone"
}

private val SECTIONS = listOf(KanbanTabs.BOARD to "Board", KanbanTabs.PROPOSED to "Proposed", KanbanTabs.PEOPLE to "People", KanbanTabs.SELF to "Self-work",
    KanbanTabs.PHONE to "On this phone")
private const val NEW = "new"
/** The new-ticket form filled in from a ticket on this phone. */
private const val COPY = "copy:"
private const val TICKET = "ticket:"
/** A ticket on this phone, or [PHONE_NEW_TICKET] for the new-ticket form of the board on this phone. */
private const val PHONE_TICKET = "phone:"
private const val PERSON = "person:"

private fun columnTone(column: String?) = when (column) {
    "running" -> PillTone.RUN; "review" -> PillTone.WAIT; "blocked" -> PillTone.BAD; "done" -> PillTone.DONE; else -> PillTone.IDLE
}

private fun entryTone(tone: String) = when (tone) {
    "bad" -> PillTone.BAD; "done" -> PillTone.DONE; "review" -> PillTone.WAIT; "run" -> PillTone.RUN; else -> PillTone.IDLE
}

/**
 * Rem's tickets in one place, what Rem proposes, and Rem's self-work. Each section shows what the desktop last said, and
 * the desktop decides every change.
 */
@RequiresApi(29)
@Composable
internal fun KanbanPage(client: LiveClient, tab: String, onTab: (String) -> Unit, onBack: (() -> Unit)? = null,
                        openTicket: String? = null, onTicketOpened: () -> Unit = {}, onSelfWorkSettings: () -> Unit = {}) {
    // An open ticket or the new-ticket form, kept while the user switches apps.
    var top by rememberSaveable { mutableStateOf<String?>(null) }
    // The column on screen in the board on this phone, kept while one of its tickets is open.
    var phoneColumn by rememberSaveable { mutableIntStateOf(0) }
    // A ticket pill in Rem's chat opens its ticket here; one no longer on the board says so on its page.
    LaunchedEffect(openTicket) { if (openTicket != null) { top = TICKET + openTicket; onTicketOpened() } }
    // The board's filters and column, saved on this phone so they come back after leaving the board or closing the app.
    val context = LocalContext.current
    var saved by remember { mutableStateOf(BoardFilterPrefs.global(context)) }
    fun setFilters(next: GlobalBoardFilters) { if (next != saved) { saved = next; BoardFilterPrefs.save(context, next) } }
    // An open ticket reads its history, which carries the ticket too; older desktops keep reading the board.
    val history = top?.takeIf { it.startsWith(TICKET) && client.kanbanComments == true }?.removePrefix(TICKET)?.let(Kanban::timelineParams)
    val op = if (history != null) Kanban.TIMELINE else if (top != null || tab != KanbanTabs.SELF) Kanban.BOARD else Kanban.SELF_WORK
    val screenKey = history?.let(Kanban::timelineKey) ?: op
    DisposableEffect(screenKey) { client.openDesktop(op, history ?: org.json.JSONObject()); onDispose { client.openDesktop(null) } }
    BackHandler(enabled = top != null) { top = null }
    val busy = op in client.desktopBusy || Kanban.BOARD in client.desktopBusy || !client.connected
    // The desktop's last board, and the board as shown: with each change still saving already on its ticket.
    val answered = client.desktopViews[Kanban.BOARD] as? KanbanBoard
    val board = remember(answered, client.kanbanChanges) { Kanban.shownBoard(answered, client.kanbanChanges) }
    // A saved person or project that is gone shows everything for that filter; the others stay.
    val filters = board?.let { BoardFilters.live(saved, it) } ?: saved
    val open = top
    // Moves from the board and a ticket's page say what they did once the board shows them, with Undo where it applies.
    val moves = remember(client) { KanbanMoves { client.kanbanChange(it) } }
    val opened = history?.let { (client.desktopViews[Kanban.timelineKey(it)] as? TicketTimeline)?.ticket }
    Box(Modifier.fillMaxSize()) {
        Column(Modifier.fillMaxSize().testTag("kanbanPage")) {
            // A refused change went back; this says what and why until it's dismissed.
            client.kanbanRefused?.let { KanbanRefusal(it, client::dismissKanbanRefusal) }
            when {
                open == NEW -> KanbanNewTicket(client, board, busy) { top = null }
                // A phone ticket's page and its new-ticket form take the whole page, like the computer's.
                open.orEmpty().startsWith(PHONE_TICKET) -> PhoneTicketPage(open!!.removePrefix(PHONE_TICKET), copying = client.phoneCopies,
                    onCopy = { t: PhoneTicket -> top = COPY + t.id }.takeIf { client.connected && client.desktopControl && client.kanban == true && board != null }) { top = null }
                open.orEmpty().startsWith(COPY) -> {
                    val from = PhoneBoardStore.tickets.firstOrNull { it.id == open!!.removePrefix(COPY) }
                    if (from == null) LaunchedEffect(open) { top = null }
                    else KanbanNewTicket(client, board, busy, from) { top = null }
                }
                open.orEmpty().startsWith(PERSON) -> KanbanPersonPage(client, board, open!!.removePrefix(PERSON), busy, onTicket = { top = TICKET + it },
                    onBoard = { p -> setFilters(filters.copy(assignee = Kanban.boardFilterFor(p), project = Kanban.ALL, column = "todo")); onTab(KanbanTabs.BOARD); top = null }) { top = null }
                open != null -> KanbanTicketPage(client, board, open.removePrefix(TICKET), busy, moves, onPerson = { top = PERSON + it }, onOpenTicket = { top = TICKET + it }) { top = null }
                else -> {
                    // The phone's own tab counts the tickets it shows, which need no computer.
                    val status = when { tab == KanbanTabs.PHONE -> phoneBoardCount(PhoneBoardStore.tickets.size)
                        !client.connected -> "Offline"; board == null -> "On your computer"
                        else -> board.tickets.count(Kanban::onBoard).let { if (it == 1) "1 ticket" else "$it tickets" } }
                    Header("Global board", status, onBack) {
                        if (tab != KanbanTabs.PHONE) TextButton(onClick = { top = NEW }, enabled = board != null && !busy && client.kanban == true, modifier = Modifier.testTag("kanbanNew")) { Text("New") }
                    }
                    val proposed = board?.let { Kanban.proposed(it).size } ?: 0
                    PrimaryScrollableTabRow(SECTIONS.indexOfFirst { it.first == tab }.coerceAtLeast(0), edgePadding = 8.dp, containerColor = MaterialTheme.colorScheme.background, modifier = Modifier.testTag("kanbanTabs")) {
                        SECTIONS.forEach { (value, label) ->
                            Tab(tab == value, { onTab(value) }, modifier = Modifier.testTag("kanbanTab-$value"), text = {
                                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                                    Text(label, maxLines = 1)
                                    if (value == KanbanTabs.PROPOSED && proposed > 0) Badge { Text("$proposed", Modifier.semantics { contentDescription = "$proposed waiting" }) }
                                }
                            })
                        }
                    }
                    if (tab != KanbanTabs.PHONE) KanbanStateStrip(client, op, client.desktopViews.containsKey(op))
                    Box(Modifier.weight(1f)) {
                        // Tickets on this phone need nothing from the computer; copying one there does.
                        if (tab == KanbanTabs.PHONE) Column(Modifier.fillMaxSize()) {
                            PhoneBoardContent(phoneColumn, { phoneColumn = it }, onOpen = { top = PHONE_TICKET + it }, copying = client.phoneCopies)
                        }
                        else if (client.desktopControl && client.kanban == false) KanbanUnsupported(client)
                        else DesktopGate(client, op, if (tab == KanbanTabs.SELF) "Loading Rem's self-work…" else "Loading every ticket…", savedNote = false) {
                            when (tab) {
                                KanbanTabs.PROPOSED -> if (board != null) ProposedTab(client, board, busy) { top = TICKET + it }
                                KanbanTabs.PEOPLE -> if (board != null) PeopleTab(client, board) { top = PERSON + it }
                                KanbanTabs.SELF -> SelfWorkContent(client, busy, showSettings = false, onSettings = onSelfWorkSettings,
                                    projectsEnabled = board?.let { Kanban.person(it, Kanban.REM) } != null, onProjects = { top = PERSON + Kanban.REM }) { top = TICKET + it }
                                else -> if (board != null) BoardTab(board, busy, filters, moves, onFilters = ::setFilters, onOpen = { top = TICKET + it }) { top = NEW }
                            }
                        }
                    }
                }
            }
        }
        // One notice for the board and a ticket's page, kept above the page's pinned actions.
        // A move's notice waits for the desktop's answer, not for the change shown on the tap.
        KanbanMoveNotice(moves, listOfNotNull(opened) + answered?.tickets.orEmpty(), client.requestError != null || client.kanbanRefused != null,
            Modifier.align(Alignment.BottomCenter).padding(bottom = if (open.orEmpty().startsWith(TICKET)) 72.dp else 8.dp))
    }
}

/** Moves sent from the board or a ticket's page, each kept until the desktop's board shows it went through. */
@Stable
internal class KanbanMoves(private val action: (org.json.JSONObject) -> Unit) {
    var pending by mutableStateOf<KanbanMove?>(null); private set
    fun send(move: KanbanMove) { action(move.params()); pending = move }
    fun move(ticket: KanbanTicket, column: String) = send(KanbanMove(ticket, column))
    fun done(move: KanbanMove) { if (pending == move) pending = null }
    fun clear() { pending = null }
}

/** How long a move may take to show on the board before the phone stops waiting to say what it did. */
private const val MOVE_WAIT_MS = 30_000L

/**
 * Says what a move did once [tickets] show it went through, in the desktop's words, with Undo where the desktop offers it.
 * As on the desktop, a notice with Undo stays about 10 seconds and one without about 4; Android keeps either longer when
 * accessibility settings ask for it. A refused move ([failed]) shows the desktop's reason in its own dialog instead.
 */
@Composable
internal fun KanbanMoveNotice(moves: KanbanMoves, tickets: List<KanbanTicket>, failed: Boolean, modifier: Modifier = Modifier) {
    val host = remember { SnackbarHostState() }
    val scope = rememberCoroutineScope()
    val pending = moves.pending
    LaunchedEffect(failed) { if (failed) moves.clear() }
    // A move the board never shows, such as one made while the phone went offline, is let go quietly.
    LaunchedEffect(pending) { if (pending != null) { delay(MOVE_WAIT_MS); moves.done(pending) } }
    LaunchedEffect(pending, tickets) {
        val move = pending ?: return@LaunchedEffect
        val moved = Kanban.landed(move, tickets) ?: return@LaunchedEffect
        val undo = Kanban.undo(move, moved)
        val text = Kanban.notice(move)
        host.currentSnackbarData?.dismiss()
        scope.launch {
            val result = host.showSnackbar(text, actionLabel = undo?.let { "Undo" }, withDismissAction = true,
                duration = if (undo != null) SnackbarDuration.Long else SnackbarDuration.Short)
            if (result == SnackbarResult.ActionPerformed && undo != null) moves.send(undo)
        }
        moves.done(move)
    }
    SnackbarHost(host, modifier.testTag("kanbanNotice"))
}

/** Says when the page shows older information, because the phone is offline or the last read failed. */
@RequiresApi(29)
@Composable
private fun KanbanStateStrip(client: LiveClient, key: String, loaded: Boolean) {
    val error = client.desktopErrors[key]
    val saved = client.savedViewAt[key]
    val text = when {
        // The board kept from an earlier session, until this session's read replaces it.
        loaded && saved != null -> SavedViews.note(saved, System.currentTimeMillis(), client.connected, error, use24Hour = use24HourClock()) +
            if (client.connected) "" else " Reconnect to make changes."
        !client.connected && loaded -> "Offline. This is the last you saw from your computer. Reconnect to make changes."
        client.connected && loaded && error != null -> "Couldn't refresh: $error"
        else -> return
    }
    SavedViewNote(text, "kanbanStale")
}

@RequiresApi(29)
@Composable
private fun KanbanUnsupported(client: LiveClient) {
    Column(Modifier.padding(20.dp).testTag("kanbanUnsupported"), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Note(Kanban.UPDATE_DESKTOP)
        TextButton(onClick = client::checkDesktopFeatures) { Text("Check again") }
    }
}

// Board --------------------------------------------------------------------------------------------------------------

@OptIn(ExperimentalFoundationApi::class)
@RequiresApi(29)
@Composable
private fun BoardTab(board: KanbanBoard, busy: Boolean, filters: GlobalBoardFilters, moves: KanbanMoves,
                     onFilters: (GlobalBoardFilters) -> Unit, onOpen: (String) -> Unit, onNew: () -> Unit) {
    val (assignee, project) = filters
    val pager = rememberPagerState(initialPage = Kanban.COLUMNS.indexOf(filters.column).coerceAtLeast(0)) { Kanban.COLUMNS.size }
    val current by rememberUpdatedState(filters)
    LaunchedEffect(pager.currentPage) { Kanban.COLUMNS[pager.currentPage].let { if (it != current.column) onFilters(current.copy(column = it)) } }
    val tasks = rememberCoroutineScope()
    var moving by remember { mutableStateOf<KanbanTicket?>(null) }
    val shown = remember(board, assignee, project) { Kanban.shown(board, assignee, project) }
    val projects = Kanban.projectFilters(board)
    val people = Kanban.assigneeFilters(board)
    Column(Modifier.fillMaxSize()) {
        Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = 12.dp, vertical = 4.dp),
            horizontalArrangement = Arrangement.spacedBy(6.dp), verticalAlignment = Alignment.CenterVertically) {
            ChoiceMenu(people.firstOrNull { it.first == assignee }?.second ?: "Anyone", "Assigned to", people, assignee, MENU.testTag("kanbanAssigneeFilter"), active = assignee != Kanban.ANY) {
                onFilters(filters.copy(assignee = it)) }
            if (projects.isNotEmpty()) ChoiceMenu(projects.firstOrNull { it.first == project }?.second ?: "Any project", "Project", projects, project, MENU.testTag("kanbanProjectFilter"),
                active = project != Kanban.ALL) { onFilters(filters.copy(project = it)) }
            if (filters.active > 0) TextButton(onClick = { onFilters(filters.cleared()) }, modifier = Modifier.testTag("kanbanClearFilters")
                .semantics { contentDescription = "Clear filters, ${filters.active} on" }) { Text("Clear filters") }
        }
        // One column at a time; swipe or tap a column's name to move between them.
        Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = 12.dp), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            Kanban.COLUMNS.forEachIndexed { index, name ->
                val n = shown.count { Kanban.column(it) == name }
                FilterChip(pager.currentPage == index, { tasks.launch { pager.animateScrollToPage(index) } },
                    label = { Text("${Kanban.COLUMN_LABELS[name]} $n") }, modifier = Modifier.testTag("kanbanColumn-$name"),
                    leadingIcon = { Box(Modifier.size(8.dp).clip(CircleShape).background(toneColors(columnTone(name)).first)) })
            }
        }
        HorizontalPager(pager, Modifier.weight(1f).testTag("kanbanBoard"), beyondViewportPageCount = 1) { page ->
            val name = Kanban.COLUMNS[page]
            val cards = remember(shown, name) { Kanban.ordered(shown.filter { Kanban.column(it) == name }) }
            LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(start = 12.dp, end = 12.dp, top = 8.dp, bottom = 24.dp),
                verticalArrangement = Arrangement.spacedBy(8.dp)) {
                if (cards.isEmpty()) item { Note(when (name) {
                    "running" -> "Nothing is running."
                    "review" -> "Nothing to review."
                    "todo" -> "Nothing to do. Add a ticket or ask Rem to."
                    "backlog" -> "Backlog is empty."
                    else -> "No tickets here."
                }, Modifier.padding(8.dp)) }
                items(cards, key = { it.uid }) { t -> KanbanCard(t, onOpen = { onOpen(t.uid) }, onMove = { moving = t }, people = board.participants) }
                if (board.earlier > 0) item { Note("${board.earlier} older tickets are on your computer.", Modifier.padding(8.dp)) }
            }
        }
        Text("Long-press a ticket to move it.", Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 4.dp), style = MaterialTheme.typography.labelSmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant)
    }
    moving?.let { t -> KanbanMoveSheet(t, busy, { moves.move(t, it) }) { moving = null } }
}

@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun KanbanCard(ticket: KanbanTicket, onOpen: () -> Unit, onMove: (() -> Unit)? = null, people: List<KanbanParticipant> = emptyList()) {
    val block = Kanban.blockText(ticket)
    val paused = ticket.paused.isNotBlank()
    val stripe = when { paused -> toneColors(PillTone.WAIT).first; block.isNotBlank() -> toneColors(PillTone.BAD).first; ticket.running -> toneColors(PillTone.RUN).first; Kanban.column(ticket) == "review" -> toneColors(PillTone.WAIT).first; else -> null }
    val shape = RoundedCornerShape(10.dp)
    Surface(shape = shape, color = MaterialTheme.colorScheme.surface, modifier = Modifier.fillMaxWidth().heightIn(min = 72.dp)
        .border(1.dp, MaterialTheme.colorScheme.outlineVariant, shape).clip(shape)
        .combinedClickable(onClickLabel = "Open", onLongClickLabel = onMove?.let { "Move" }, onLongClick = onMove, onClick = onOpen)
        .semantics { onMove?.let { customActions = listOf(CustomAccessibilityAction("Move to another column") { it(); true }) } }.testTag("kanbanTicket")) {
        Row(Modifier.height(IntrinsicSize.Min)) {
            if (stripe != null) Box(Modifier.width(3.dp).fillMaxHeight().background(stripe))
            Column(Modifier.weight(1f).padding(12.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    if (ticket.key.isNotBlank()) Text(ticket.key, style = MaterialTheme.typography.labelSmall.copy(fontFamily = FontFamily.Monospace), color = MaterialTheme.colorScheme.onSurfaceVariant)
                    Spacer(Modifier.weight(1f))
                    if (ticket.priority in setOf("critical", "high")) Pill(ticket.priority.replaceFirstChar { it.uppercase() }, if (ticket.priority == "critical") PillTone.BAD else PillTone.WAIT)
                }
                Text(ticket.title, style = MaterialTheme.typography.bodyMedium.copy(fontWeight = FontWeight.Medium), maxLines = 3, overflow = TextOverflow.Ellipsis)
                // Paused isn't stuck: a calm pill in words, and its reason without the red.
                if (paused) Pill(RunPause.label(ticket.paused), PillTone.WAIT, Modifier.testTag("kanbanPaused"))
                if (ticket.autoApproved) Pill("Auto-approved", PillTone.IDLE, Modifier.testTag("kanbanCardAutoApproved"))
                if (ticket.proposedOn.isNotBlank()) Pill("From ${ticket.proposedOn}", PillTone.IDLE, Modifier.testTag("kanbanCardProposedOn"))
                if (ticket.guardrail) Pill(Kanban.GUARDRAIL, PillTone.IDLE, Modifier.testTag("kanbanCardGuardrail"))
                Kanban.violatesLine(ticket).takeIf { it.isNotBlank() }?.let { Pill(it, PillTone.BAD, Modifier.testTag("kanbanCardViolates")) }
                if (block.isNotBlank()) Text(block, style = MaterialTheme.typography.bodySmall, color = if (paused) MaterialTheme.colorScheme.onSurfaceVariant else toneColors(PillTone.BAD).first, maxLines = 2, overflow = TextOverflow.Ellipsis)
                // A cancelled ticket it waits for needs the user; otherwise a quiet line says what comes first.
                if (ticket.waitNotice.isNotBlank()) Text(ticket.waitNotice, Modifier.testTag("kanbanCardWaitNotice"), style = MaterialTheme.typography.bodySmall, color = toneColors(PillTone.WAIT).first, maxLines = 3, overflow = TextOverflow.Ellipsis)
                else Kanban.waitsLine(ticket).takeIf { it.isNotBlank() }?.let { Text(it, Modifier.testTag("kanbanCardWaits"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 2, overflow = TextOverflow.Ellipsis) }
                // The self-work objective it advances, or that self-work leaves it; the page says more.
                Kanban.objectiveLine(ticket)?.let { line ->
                    Row(Modifier.testTag("kanbanCardObjective"), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                        Icon(ThreadIcons.Target, null, Modifier.size(12.dp), tint = if (line.off) MaterialTheme.colorScheme.onSurfaceVariant else toneColors(PillTone.ACCENT).first)
                        Text(line.short, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    }
                }
                if (ticket.running) LinearProgressIndicator(Modifier.fillMaxWidth().height(2.dp).semantics { contentDescription = "Running" }, color = toneColors(PillTone.RUN).first)
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Box(Modifier.weight(1f)) { AssigneeLine(ticket, people) }
                    if (ticket.project.isNotBlank()) Text(ticket.project, Modifier.widthIn(max = 140.dp), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1, overflow = TextOverflow.Ellipsis)
                }
            }
        }
    }
}

@Composable
private fun AssigneeLine(ticket: KanbanTicket, people: List<KanbanParticipant> = emptyList()) {
    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        if (ticket.assigneeId.isBlank()) Text("Unassigned", style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        else {
            val name = ticket.assignee.ifBlank { ticket.assigneeId }
            PersonAvatar(people, name, ticket.assigneeId, 22.dp)
            Text(name, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@RequiresApi(29)
@Composable
private fun KanbanMoveSheet(ticket: KanbanTicket, busy: Boolean, onMove: (String) -> Unit, onDone: () -> Unit) {
    ModalBottomSheet(onDismissRequest = onDone) {
        Column(Modifier.fillMaxWidth().padding(horizontal = 20.dp).padding(bottom = 24.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
            Text("Move ${ticket.key.ifBlank { "ticket" }}", style = MaterialTheme.typography.titleMedium, modifier = Modifier.semantics { heading() })
            Text(ticket.title, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 2, overflow = TextOverflow.Ellipsis)
            Spacer(Modifier.height(8.dp))
            Kanban.COLUMNS.forEach { column ->
                val rule = Kanban.move(ticket, column)
                val label = Kanban.COLUMN_LABELS[column].orEmpty()
                val enabled = !busy && rule is Kanban.Move.Allowed
                Surface(onClick = { onMove(column); onDone() }, enabled = enabled,
                    color = Color.Transparent, modifier = Modifier.fillMaxWidth().heightIn(min = 52.dp).testTag("kanbanMove-$column")) {
                    Row(Modifier.padding(vertical = 8.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                        Box(Modifier.size(10.dp).clip(CircleShape).background(toneColors(columnTone(column)).first))
                        Column(Modifier.weight(1f)) {
                            Text(label + if (rule == null) " (here now)" else "", style = MaterialTheme.typography.bodyLarge,
                                color = if (enabled || rule == null) MaterialTheme.colorScheme.onSurface else MaterialTheme.colorScheme.onSurfaceVariant)
                            val detail = when (rule) {
                                is Kanban.Move.Refused -> rule.reason
                                is Kanban.Move.Allowed -> when {
                                    rule.reopen -> "Reopens it straight into $label."
                                    column == "backlog" -> "It won't run from Backlog."
                                    column == "running" -> "${ticket.assignee.ifBlank { "Rem" }} starts it now, within its thread limit."
                                    column == "done" -> "Marks it done without a run."
                                    else -> "Ready for ${ticket.assignee.ifBlank { "Rem" }}."
                                }
                                null -> ""
                            }
                            if (detail.isNotBlank()) Text(detail, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                        }
                    }
                }
            }
        }
    }
}

/** The ticket's priority, chosen from its page; it shows on the tap and saves in the background, like the desktop's menu. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun KanbanPrioritySheet(ticket: KanbanTicket, onChoose: (String) -> Unit, onDone: () -> Unit) {
    ModalBottomSheet(onDismissRequest = onDone) {
        Column(Modifier.fillMaxWidth().padding(horizontal = 20.dp).padding(bottom = 24.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
            Text("Priority of ${ticket.key.ifBlank { "this ticket" }}", style = MaterialTheme.typography.titleMedium, modifier = Modifier.semantics { heading() })
            Spacer(Modifier.height(8.dp))
            Kanban.PRIORITIES.forEach { (value, label) ->
                val current = value == ticket.priority.ifBlank { "medium" }
                Surface(onClick = { if (!current) onChoose(value); onDone() }, color = Color.Transparent,
                    modifier = Modifier.fillMaxWidth().heightIn(min = 52.dp).testTag("kanbanPriority-$value").semantics { selected = current }) {
                    Row(Modifier.padding(vertical = 8.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                        Icon(ThreadIcons.Flag, null, Modifier.size(18.dp), tint = when (value) { "critical" -> toneColors(PillTone.BAD).first; "high" -> toneColors(PillTone.WAIT).first
                            else -> MaterialTheme.colorScheme.onSurfaceVariant })
                        Text(label + if (current) " (now)" else "", style = MaterialTheme.typography.bodyLarge, modifier = Modifier.weight(1f))
                        if (current) Icon(ThreadIcons.Check, null, Modifier.size(18.dp))
                    }
                }
            }
        }
    }
}

/** A refused board change: what didn't save and why, kept until dismissed. */
@Composable
private fun KanbanRefusal(text: String, onDismiss: () -> Unit, tag: String = "kanbanRefused") {
    Surface(color = MaterialTheme.colorScheme.errorContainer, modifier = Modifier.fillMaxWidth().testTag(tag).semantics { liveRegion = LiveRegionMode.Polite }) {
        Row(Modifier.padding(start = 16.dp, end = 4.dp, top = 4.dp, bottom = 4.dp), verticalAlignment = Alignment.CenterVertically) {
            Text(text, Modifier.weight(1f), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onErrorContainer)
            TextButton(onClick = onDismiss, modifier = Modifier.heightIn(min = 48.dp).testTag("${tag}Dismiss")) { Text("Dismiss") }
        }
    }
}

// Proposed -----------------------------------------------------------------------------------------------------------

@RequiresApi(29)
@Composable
private fun ProposedTab(client: LiveClient, board: KanbanBoard, busy: Boolean, onOpen: (String) -> Unit) {
    val proposals = remember(board) { Kanban.proposed(board) }
    var declining by remember { mutableStateOf<KanbanTicket?>(null) }
    LazyColumn(Modifier.fillMaxSize().testTag("kanbanProposed"), contentPadding = PaddingValues(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        item { Note("Rem writes these while it works on its own. Nothing here runs until you approve it.") }
        if (proposals.isEmpty()) item { Note("Nothing to review right now.") }
        items(proposals, key = { it.uid }) { t -> ProposalCard(t, busy, onOpen = { onOpen(t.uid) }, onApprove = { client.kanbanChange(Kanban.decideParams(t, true)) }) { declining = t } }
    }
    declining?.let { t -> DeclineDialog(client.connected, t, { p -> client.kanbanChange(p) }) { declining = null } }
}

@Composable
private fun ProposalCard(ticket: KanbanTicket, busy: Boolean, onOpen: (() -> Unit)?, onApprove: () -> Unit, onDecline: () -> Unit) {
    val shape = RoundedCornerShape(10.dp)
    Surface(shape = shape, color = MaterialTheme.colorScheme.surface, modifier = Modifier.fillMaxWidth().border(1.dp, MaterialTheme.colorScheme.outlineVariant, shape).testTag("kanbanProposal")) {
        Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                if (ticket.createdAt.isNotBlank()) Text(whenText(ticket.createdAt, past = true), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            val title: @Composable () -> Unit = { Text(ticket.title, style = MaterialTheme.typography.titleSmall) }
            if (onOpen != null) Surface(onClick = onOpen, color = Color.Transparent, modifier = Modifier.fillMaxWidth().heightIn(min = 32.dp)) { title() } else title()
            if (ticket.proposalReason.isNotBlank()) Text(ticket.proposalReason, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 4, overflow = TextOverflow.Ellipsis)
            if (ticket.duplicateOf.isNotBlank()) Pill("Might duplicate ${ticket.duplicateOf}", PillTone.WAIT)
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedButton(onClick = onDecline, enabled = !busy, modifier = Modifier.weight(1f).heightIn(min = 48.dp).testTag("kanbanDecline")) { Text("Decline") }
                Button(onClick = onApprove, enabled = !busy, modifier = Modifier.weight(1f).heightIn(min = 48.dp).testTag("kanbanApprove")) { Text("Approve") }
            }
        }
    }
}

@RequiresApi(29)
@Composable
private fun DeclineDialog(connected: Boolean, ticket: KanbanTicket, onAction: (org.json.JSONObject) -> Unit, onDone: () -> Unit) {
    var reason by rememberSaveable { mutableStateOf("") }
    AlertDialog(onDismissRequest = onDone, title = { Text("Decline this proposal?") },
        text = { OutlinedTextField(reason, { reason = it.take(1000) }, Modifier.fillMaxWidth().testTag("kanbanDeclineReason"), label = { Text("Why, for Rem (optional)") }, minLines = 2, maxLines = 4) },
        confirmButton = { TextButton(modifier = Modifier.testTag("kanbanDeclineConfirm"), enabled = connected, onClick = { onAction(Kanban.decideParams(ticket, false, reason)); onDone() }) { Text("Decline") } },
        dismissButton = { TextButton(onClick = onDone) { Text("Cancel") } })
}

// One ticket ---------------------------------------------------------------------------------------------------------

@RequiresApi(29)
@Composable
private fun ColumnScope.KanbanTicketPage(client: LiveClient, board: KanbanBoard?, uid: String, busy: Boolean, moves: KanbanMoves,
                                         onPerson: (String) -> Unit, onOpenTicket: (String) -> Unit, onBack: () -> Unit) {
    val timelineKey = Kanban.timelineKey(Kanban.timelineParams(uid))
    val timeline = client.desktopViews[timelineKey] as? TicketTimeline
    // The newer of the history read's copy and the board's (a change's answer updates the board first), with any change
    // still saving shown on it.
    val ticket = listOfNotNull(timeline?.ticket?.takeIf { it.uid == uid }, board?.tickets?.firstOrNull { it.uid == uid })
        .maxByOrNull { it.revision }?.let { Kanban.shown(it, client.kanbanChanges, board) }
    // A change made here answers with the board; read the history again so it shows at once.
    LaunchedEffect(board) { if (client.kanbanComments == true) client.refreshDesktop() }
    Row(Modifier.fillMaxWidth().padding(start = 4.dp, end = 12.dp, top = 4.dp), verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        IconButton(onClick = onBack) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "Back") }
        Text(ticket?.key?.ifBlank { null } ?: "Ticket", Modifier.weight(1f), style = MaterialTheme.typography.labelLarge.copy(fontFamily = FontFamily.Monospace),
            color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1)
    }
    val gate = if (client.kanbanComments == true) timelineKey else Kanban.BOARD
    KanbanStateStrip(client, gate, client.desktopViews.containsKey(gate))
    Box(Modifier.weight(1f)) {
        DesktopGate(client, if (board != null) Kanban.BOARD else gate, "Loading this ticket…") {
            if (ticket == null) Note("This ticket is no longer on the board.", Modifier.padding(20.dp))
            else TicketDetailView(ticket, board, timeline, client.kanbanComments, client.connected, busy,
                onAction = { client.kanbanChange(it) }, onMove = { moves.move(ticket, it) }, onPerson = onPerson,
                onOpenTicket = onOpenTicket, onEdit = { client.desktopAction(Kanban.TICKET, it) })
        }
    }
}

/**
 * One ticket, laid out to be read in seconds: its title and status chips, where it is on the board, what needs attention,
 * who has it, its facts as tiles, the long texts folded to a first line, what it waits for and what waits for it, and its
 * history. The main actions stay pinned at the bottom. [onAction] sends a ticket action's params to the desktop.
 */
@RequiresApi(29)
@OptIn(ExperimentalLayoutApi::class)
@Composable
internal fun TicketDetailView(ticket: KanbanTicket, board: KanbanBoard?, timeline: TicketTimeline?, historySupported: Boolean?, connected: Boolean, busy: Boolean,
                              onAction: (org.json.JSONObject) -> Unit, onMove: (String) -> Unit = { onAction(Kanban.moveParams(ticket, it)) },
                              onPerson: (String) -> Unit = {}, onOpenTicket: (String) -> Unit = {}, onEdit: (org.json.JSONObject) -> Unit = onAction) {
    var moving by remember { mutableStateOf(false) }
    var prioritizing by remember { mutableStateOf(false) }
    var declining by remember { mutableStateOf(false) }
    var editing by rememberSaveable(ticket.uid) { mutableStateOf(false) }
    val column = Kanban.column(ticket)
    Column(Modifier.fillMaxSize()) {
        Column(Modifier.weight(1f).verticalScroll(rememberScrollState()).padding(horizontal = 16.dp, vertical = 8.dp).testTag("kanbanTicketPage"),
            verticalArrangement = Arrangement.spacedBy(12.dp)) {
            // Title and the states that matter most, in color.
            Row(verticalAlignment = Alignment.Top, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(ticket.title, style = MaterialTheme.typography.headlineSmall, modifier = Modifier.weight(1f).semantics { heading() }.testTag("kanbanTicketTitle"))
                // Rem's ticket changes its plan here while nothing runs on it, as on the desktop.
                if (Kanban.canEdit(ticket)) TextButton(onClick = { editing = true }, enabled = !busy && connected,
                    modifier = Modifier.heightIn(min = 48.dp).testTag("kanbanEdit").semantics { contentDescription = "Edit this ticket" }) { Text("Edit") }
            }
            FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                when {
                    ticket.proposed -> StatusChip("Proposed", PillTone.WAIT, Modifier.testTag("kanbanStatusChip"), icon = ThreadIcons.Lightbulb)
                    column != null -> StatusChip(Kanban.COLUMN_LABELS[column].orEmpty(), columnTone(column), Modifier.testTag("kanbanStatusChip"))
                    else -> StatusChip(Kanban.STATUS_LABELS[ticket.status] ?: ticket.status, PillTone.IDLE, Modifier.testTag("kanbanStatusChip"))
                }
                if (ticket.running) StatusChip("Running", PillTone.RUN, icon = ThreadIcons.Running)
                if (ticket.paused.isNotBlank()) StatusChip(RunPause.label(ticket.paused), PillTone.WAIT, icon = ThreadIcons.Stopped)
                if (ticket.priority in setOf("critical", "high")) StatusChip(Kanban.priorityLabel(ticket.priority),
                    if (ticket.priority == "critical") PillTone.BAD else PillTone.WAIT, icon = ThreadIcons.Flag)
                if (ticket.autoApproved) InfoChip("Auto-approved", AUTO_APPROVED_NOTE, icon = ThreadIcons.Sparkles, tag = "kanbanAutoApproved")
                if (ticket.proposedOn.isNotBlank()) InfoChip("From ${ticket.proposedOn}", Kanban.proposedOnNote(ticket), icon = ThreadIcons.Computer, tag = "kanbanProposedOn")
                if (ticket.violatesDecisions.isNotEmpty()) StatusChip("Violates decisions", PillTone.BAD, Modifier.testTag("kanbanViolatesChip"), icon = ThreadIcons.Failed)
            }
            if (!ticket.proposed && column != null) StageStrip(column, Kanban.COLUMN_LABELS)
            if (ticket.running) LinearProgressIndicator(Modifier.fillMaxWidth().height(3.dp).clip(RoundedCornerShape(2.dp)).semantics { contentDescription = "Running" },
                color = toneColors(PillTone.RUN).first)
            // What needs attention, short and tinted.
            Kanban.blockText(ticket).takeIf { it.isNotBlank() }?.let {
                val paused = ticket.paused.isNotBlank()
                Callout(it, if (paused) PillTone.WAIT else PillTone.BAD, Modifier.testTag("kanbanBlock"), icon = if (paused) ThreadIcons.Stopped else ThreadIcons.Failed,
                    title = if (paused) "Paused" else if (ticket.violatesDecisions.isNotEmpty()) "Violates decisions" else "Blocked")
            }
            Kanban.outsideProject(ticket).takeIf { it.isNotBlank() }?.let {
                Callout(it, PillTone.WAIT, Modifier.testTag("kanbanOutsideProject"), icon = ThreadIcons.Folder, title = "Self-work won't pick this up")
            }
            // Who has it.
            AssigneeCard(ticket, board, busy, onPerson) { choice -> onAction(Kanban.assignParams(ticket, choice)) }
            // The facts, as tiles.
            FactGrid(ticketFacts(ticket, column, onColumn = if (ticket.proposed) null else ({ moving = true }),
                onPriority = if (Kanban.canEdit(ticket) && !busy) ({ prioritizing = true }) else null))
            // Its finish line, one review check per line; shown on proposals too, to judge them before approving.
            ticket.doneWhenLines.takeIf { it.isNotEmpty() }?.let { lines ->
                DetailCard("Done when", Modifier.testTag("kanbanDoneWhen"), icon = ThreadIcons.Succeeded, tone = PillTone.DONE) {
                    lines.forEach { line ->
                        Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.Top) {
                            Icon(ThreadIcons.Check, null, Modifier.padding(top = 2.dp).size(14.dp), tint = toneColors(PillTone.DONE).first)
                            Text(line, Modifier.weight(1f), style = MaterialTheme.typography.bodySmall)
                        }
                    }
                }
            }
            // The self-work objective it advances, or why self-work leaves it and how to start it anyway.
            Kanban.objectiveLine(ticket)?.let { line ->
                DetailCard("Objective", Modifier.testTag("kanbanObjective"), icon = ThreadIcons.Target, tone = if (line.off) PillTone.WAIT else PillTone.ACCENT) {
                    Text(Kanban.objectivePageText(line), Modifier.testTag("kanbanObjectiveText"), style = MaterialTheme.typography.bodySmall)
                }
            }
            // Why Rem wrote it, folded to its first sentence.
            if ((ticket.autoApproved || ticket.proposed) && ticket.proposalReason.isNotBlank()) {
                DetailCard(if (ticket.proposed) "Why Rem proposes it" else "Why Rem suggests it", Modifier.testTag("kanbanWhy"), icon = ThreadIcons.Lightbulb, tone = PillTone.ACCENT) {
                    SummaryText(ticket.proposalReason, tag = "kanbanWhyText") { ChatMarkdown(ticket.proposalReason, compact = true, images = ChatImageMode.NONE) }
                }
            }
            if (ticket.proposed && ticket.duplicateOf.isNotBlank()) Callout("Might duplicate ${ticket.duplicateOf}", PillTone.WAIT, icon = ThreadIcons.Copy)
            // Both can run long; they fold so everything below stays close.
            if (ticket.summary.isNotBlank()) DetailCard("Last result", Modifier.testTag("kanbanResult"), icon = ThreadIcons.Succeeded, tone = PillTone.DONE) {
                SummaryText(ticket.summary, tag = "kanbanResultText") { ChatMarkdown(ticket.summary, compact = true, images = ChatImageMode.NONE) }
            }
            if (ticket.description.isNotBlank()) DetailCard("Details", Modifier.testTag("kanbanDetails"), icon = ThreadIcons.FileText) {
                FoldableText(toggleColor = MaterialTheme.colorScheme.primary) { ChatMarkdown(ticket.description, compact = true, images = ChatImageMode.NONE) }
            }
            WaitsSection(board, ticket, busy, onAction, onOpenTicket)
            WaitedOnBySection(board, ticket, onOpenTicket)
            // The files its workers linked in their replies; an older desktop sends none, so there is no card.
            timeline?.evidence?.let { files -> TicketEvidenceCard(ticket, files) }
            DetailCard("History and comments", icon = ThreadIcons.History) {
                TicketHistoryView(ticket.uid, timeline, historySupported, connected, busy, title = false) { onAction(Kanban.commentParams(ticket, it)) }
            }
        }
        // The main actions, always in reach.
        ActionBar {
            if (ticket.proposed) {
                OutlinedButton(onClick = { declining = true }, enabled = !busy, modifier = Modifier.weight(1f).heightIn(min = 48.dp).testTag("kanbanTicketDecline")) { Text("Decline") }
                Button(onClick = { onAction(Kanban.decideParams(ticket, true)) }, enabled = !busy, modifier = Modifier.weight(1f).heightIn(min = 48.dp).testTag("kanbanTicketApprove")) { Text("Approve") }
            } else if (ticket.status == "cancelled") {
                // A cancelled ticket has one way back, as on the desktop.
                Button(onClick = { onMove("backlog") }, enabled = !busy, modifier = Modifier.weight(1f).heightIn(min = 48.dp).testTag("kanbanRestore")) {
                    Text("Restore to Backlog", maxLines = 1)
                }
            } else {
                Button(onClick = { moving = true }, enabled = !busy, modifier = Modifier.weight(1f).heightIn(min = 48.dp).testTag("kanbanMoveOpen")
                    .semantics { contentDescription = "Move to another column" }) {
                    Icon(ThreadIcons.Columns, null, Modifier.size(18.dp)); Spacer(Modifier.width(8.dp)); Text("Move", maxLines = 1)
                }
                // Undo on the notice brings it back, so it doesn't ask first.
                if (Kanban.canCancel(ticket)) OutlinedButton(onClick = { onMove("cancelled") }, enabled = !busy,
                    modifier = Modifier.weight(1f).heightIn(min = 48.dp).testTag("kanbanCancelTicket")) {
                    Text("Cancel ticket", maxLines = 1, color = MaterialTheme.colorScheme.error)
                }
            }
        }
    }
    if (moving) KanbanMoveSheet(ticket, busy, onMove) { moving = false }
    if (prioritizing) KanbanPrioritySheet(ticket, { onAction(Kanban.priorityParams(ticket, it)) }) { prioritizing = false }
    // The Edit sheet saves at the revision it opened on, as before.
    if (editing) EditTicketSheet(ticket, enabled = !busy && connected, onDismiss = { editing = false }) { params -> onEdit(params); editing = false }
    if (declining) DeclineDialog(connected, ticket, onAction) { declining = false }
}

/**
 * Changes a Rem ticket's title, details, priority, kind and Done when. Save sends only what changed, at the ticket's revision;
 * the desktop refuses it if the ticket changed meanwhile or a run started, and says why.
 */
@OptIn(ExperimentalMaterial3Api::class, ExperimentalLayoutApi::class)
@Composable
private fun EditTicketSheet(ticket: KanbanTicket, enabled: Boolean, onDismiss: () -> Unit, onSave: (org.json.JSONObject) -> Unit) {
    // What the sheet started from and what's typed now. The page's ticket follows every poll; a newer copy carries the fields
    // the user hasn't touched along, so Save never undoes a change made elsewhere meanwhile. When it changed a field the user
    // changed too, the sheet stays on its start, so the desktop refuses Save as stale, and says which field and what it is now.
    var start by rememberSaveable(ticket.uid, stateSaver = DRAFT_SAVER) { mutableStateOf(Kanban.draftOf(ticket)) }
    var draft by rememberSaveable(ticket.uid, stateSaver = DRAFT_SAVER) { mutableStateOf(start) }
    val newer = Kanban.draftOf(ticket)
    val conflicts = if (ticket.revision != start.revision) Kanban.draftConflicts(start, draft, newer) else emptyList()
    // Typing a conflicting field back to either value clears the conflict, and the draft then follows the newer copy.
    LaunchedEffect(ticket, conflicts.isEmpty()) {
        if (ticket.revision != start.revision && conflicts.isEmpty()) {
            draft = Kanban.rebaseDraft(start, draft, newer); start = newer
        }
    }
    val title = draft.title; val description = draft.description; val priority = draft.priority; val kind = draft.kind; val doneWhen = draft.doneWhen
    val cut = Kanban.descriptionCut(start)
    val params = Kanban.editParams(ticket, start, draft)
    @Composable fun Changed(field: String) {
        if (field in conflicts) Text(Kanban.conflictLine(field, newer), color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall,
            maxLines = 4, overflow = TextOverflow.Ellipsis, modifier = Modifier.testTag("kanbanEditChanged-$field"))
    }
    ModalBottomSheet(onDismissRequest = onDismiss, modifier = Modifier.testTag("kanbanEditSheet")) {
        Column(Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(horizontal = 20.dp).padding(bottom = 24.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text("Edit ${ticket.key.ifBlank { "ticket" }}", style = MaterialTheme.typography.titleMedium, modifier = Modifier.semantics { heading() })
            if (conflicts.isNotEmpty()) Text(Kanban.draftConflictNotice(conflicts), color = MaterialTheme.colorScheme.error,
                modifier = Modifier.testTag("kanbanEditConflict").semantics { liveRegion = LiveRegionMode.Polite })
            OutlinedTextField(title, { draft = draft.copy(title = it.take(Kanban.TITLE_MAX)) }, Modifier.fillMaxWidth().testTag("kanbanEditTitle"), label = { Text("Title") },
                isError = "title" in conflicts, supportingText = if ("title" in conflicts) ({ Changed("title") }) else null)
            OutlinedTextField(description, { draft = draft.copy(description = it) }, Modifier.fillMaxWidth().testTag("kanbanEditDescription"), label = { Text("Description") },
                readOnly = cut, minLines = 3, maxLines = 8, isError = "description" in conflicts,
                supportingText = when {
                    "description" in conflicts -> ({ Changed("description") })
                    cut -> ({ Text("Too long to edit here, so Save leaves it as it is.") })
                    else -> null
                })
            Text("Priority", style = MaterialTheme.typography.titleSmall)
            FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                Kanban.PRIORITIES.forEach { (value, label) -> FilterChip(priority == value, { draft = draft.copy(priority = value) }, label = { Text(label) }, modifier = Modifier.testTag("kanbanEditPriority-$value")) }
            }
            Changed("priority")
            Text("Kind of work", style = MaterialTheme.typography.titleSmall)
            FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                Kanban.editKinds(ticket).forEach { (value, label) -> FilterChip(kind == value, { draft = draft.copy(kind = value) }, label = { Text(label) }, modifier = Modifier.testTag("kanbanEditKind-$value")) }
            }
            Changed("type")
            if (ticket.doneWhenKnown) OutlinedTextField(doneWhen, { draft = draft.copy(doneWhen = it.take(Kanban.DONE_WHEN_MAX)) }, Modifier.fillMaxWidth().testTag("kanbanEditDoneWhen"),
                label = { Text("Done when") }, placeholder = { Text("One check per line") }, minLines = 2, maxLines = 6, isError = "done_when" in conflicts,
                supportingText = { if ("done_when" in conflicts) Changed("done_when") else Text("One check per line. Its review checks each one.") })
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp, Alignment.End)) {
                TextButton(onClick = onDismiss, modifier = Modifier.heightIn(min = 48.dp)) { Text("Cancel") }
                Button(onClick = { params?.let(onSave) }, enabled = enabled && params != null,
                    modifier = Modifier.heightIn(min = 48.dp).testTag("kanbanEditSave")) { Text("Save") }
            }
        }
    }
}

/** Keeps an edit sheet's start and draft across a rotation or the app going to the background. */
private val DRAFT_SAVER = listSaver<TicketDraft, String>(
    save = { listOf(it.title, it.description, it.priority, it.kind, it.doneWhen, it.revision.toString()) },
    restore = { TicketDraft(it[0], it[1], it[2], it[3], it[4], it[5].toLong()) })

internal const val AUTO_APPROVED_NOTE = "Approved by self-work, not by you, because auto-approval is on in Settings › Rem self-work. Edit, move or cancel it like any ticket."
internal const val ASSIGN_LATER = "A ticket can go to someone else while it isn't running or finished."

/** The ticket's facts for [FactGrid]. Tapping the column opens the move sheet through [onColumn]. */
private fun ticketFacts(ticket: KanbanTicket, column: String?, onColumn: (() -> Unit)?, onPriority: (() -> Unit)? = null): List<Fact> = buildList {
    val label = if (ticket.proposed) "Proposed" else column?.let { Kanban.COLUMN_LABELS[it] } ?: (Kanban.STATUS_LABELS[ticket.status] ?: ticket.status)
    add(Fact(ThreadIcons.Columns, "Column", label, if (ticket.proposed) PillTone.WAIT else column?.let(::columnTone), "kanbanFactColumn", "Move to another column", onColumn))
    add(Fact(ThreadIcons.Flag, "Priority", Kanban.priorityLabel(ticket.priority.ifBlank { "medium" }),
        when (ticket.priority) { "critical" -> PillTone.BAD; "high" -> PillTone.WAIT; else -> null }, "kanbanFactPriority", "Change the priority", onPriority))
    if (ticket.project.isNotBlank()) add(Fact(ThreadIcons.Folder, "Project", ticket.project, tag = "kanbanFactProject"))
    if (ticket.kind.isNotBlank()) add(Fact(ThreadIcons.Tag, "Kind", Kanban.kindLabel(ticket.kind), tag = "kanbanFactKind"))
    if (ticket.waitsFor.isNotEmpty()) {
        val (done, all) = Kanban.waitsDone(ticket)
        add(Fact(ThreadIcons.Hourglass, "Waits for", if (done == all) "All $all done" else "$done of $all done", if (done == all) PillTone.DONE else PillTone.WAIT, "kanbanFactWaits"))
    }
    val added = listOfNotNull(ticket.createdBy.takeIf { it.isNotBlank() }, ticket.createdAt.takeIf { it.isNotBlank() }?.let { whenText(it, past = true) }).joinToString(" · ")
    if (added.isNotBlank()) add(Fact(ThreadIcons.Recent, "Added", added, tag = "kanbanFactAdded"))
}

/** Who has the ticket, with a way to their projects and, unless it's a proposal, a menu to give it to someone else. */
@Composable
private fun AssigneeCard(ticket: KanbanTicket, board: KanbanBoard?, busy: Boolean, onPerson: (String) -> Unit, onChoose: (String) -> Unit) {
    val person = board?.let { Kanban.assignedPerson(it, ticket) }
    DetailCard("Assigned to", Modifier.testTag("kanbanAssignee"), icon = ThreadIcons.User, trailing = {
        if (person != null) TextButton(onClick = { onPerson(person.id) }, modifier = Modifier.heightIn(min = 48.dp).testTag("kanbanOpenPerson")) { Text("Their projects") }
    }) {
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            val name = ticket.assignee.ifBlank { ticket.assigneeId }
            if (ticket.assigneeId.isBlank()) IconBadge(ThreadIcons.User, PillTone.IDLE, 36.dp) else PersonAvatar(board?.participants.orEmpty(), name, ticket.assigneeId, 36.dp)
            Column(Modifier.weight(1f)) {
                Text(if (ticket.assigneeId.isBlank()) "Unassigned" else name, style = MaterialTheme.typography.bodyLarge.copy(fontWeight = FontWeight.SemiBold), maxLines = 1, overflow = TextOverflow.Ellipsis)
                person?.title?.takeIf { it.isNotBlank() }?.let { Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1, overflow = TextOverflow.Ellipsis) }
            }
            if (!ticket.proposed) {
                val choices = board?.let { Kanban.assignChoices(it) }.orEmpty()
                ChoiceMenu("Change", "Assigned to: ${choices.firstOrNull { it.first == ticket.assigneeId }?.second ?: ticket.assignee.ifBlank { "Unassigned" }}", choices, ticket.assigneeId,
                    MENU.heightIn(min = 48.dp).testTag("kanbanAssign"), enabled = !busy && Kanban.canReassign(ticket)) { choice ->
                    if (choice != ticket.assigneeId) onChoose(choice)
                }
            }
        }
        if (!ticket.proposed && !Kanban.canReassign(ticket)) InfoChip("Why can't I change this?", ASSIGN_LATER, tag = "kanbanAssignLater")
    }
}

/** What a ticket waits for as tappable rows with status dots, its notice when one of them was cancelled, and the controls to change the list. */
@RequiresApi(29)
@Composable
private fun WaitsSection(board: KanbanBoard?, ticket: KanbanTicket, busy: Boolean, onAction: (org.json.JSONObject) -> Unit, onOpenTicket: (String) -> Unit) {
    val editable = Kanban.canEditWaits(ticket)
    val choices = if (editable && board != null) Kanban.waitChoices(board, ticket) else emptyList()
    if (ticket.waitsFor.isEmpty() && choices.isEmpty()) return
    val ids = ticket.waitsFor.map { it.id }
    val (done, all) = Kanban.waitsDone(ticket)
    DetailCard("Waits for", Modifier.testTag("kanbanWaits"), icon = ThreadIcons.Hourglass, tone = if (all > 0 && done < all) PillTone.WAIT else null, trailing = {
        if (all > 0) Pill("$done/$all done", if (done == all) PillTone.DONE else PillTone.WAIT)
    }) {
        if (ticket.waitNotice.isNotBlank()) Callout(ticket.waitNotice, PillTone.WAIT, Modifier.testTag("kanbanWaitNotice"))
        if (ticket.waitsFor.isEmpty()) Note("Nothing yet. Choose a ticket that has to be Done first.")
        ticket.waitsFor.forEach { wait ->
            val open = board?.tickets?.any { it.id == wait.id } == true
            LinkRow(wait.title, Kanban.STATUS_LABELS[wait.status] ?: if (wait.status == "removed") "Removed" else wait.status, waitTone(wait.status),
                Modifier.testTag("kanbanWait"), key = wait.key, muted = wait.status == "done",
                onClick = if (open) ({ onOpenTicket(wait.id) }) else null) {
                if (editable) IconButton(onClick = { onAction(Kanban.waitsParams(ticket, ids - wait.id)) }, enabled = !busy,
                    modifier = Modifier.testTag("kanbanWaitRemove")) { Icon(Icons.Filled.Close, "Stop waiting for ${wait.key.ifBlank { wait.title }}", Modifier.size(18.dp)) }
            }
        }
        if (choices.isNotEmpty()) ChoiceMenu(if (ticket.waitsFor.isEmpty()) "Wait for a ticket…" else "Also wait for…", "Wait for another ticket",
            choices.map { it.id to "${it.key} ${it.title}" }, "", Modifier.heightIn(min = 48.dp).testTag("kanbanWaitAdd"), enabled = !busy) { id ->
            onAction(Kanban.waitsParams(ticket, ids + id))
        }
        if (ticket.waitsFor.isNotEmpty()) InfoChip("How waiting works", "Self-work starts this only after every ticket here is Done. You can still start it yourself.",
            tag = "kanbanWaitsInfo")
    }
}

/** Tickets on the board that wait for this one, so the user sees what finishing it unblocks. */
@Composable
private fun WaitedOnBySection(board: KanbanBoard?, ticket: KanbanTicket, onOpenTicket: (String) -> Unit) {
    val waiting = board?.let { Kanban.waitedOnBy(it, ticket) }.orEmpty()
    if (waiting.isEmpty()) return
    DetailCard("Waited on by", Modifier.testTag("kanbanWaitedOnBy"), icon = ThreadIcons.Link, trailing = { Pill("${waiting.size}", PillTone.IDLE) }) {
        waiting.forEach { t ->
            val col = Kanban.column(t)
            LinkRow(t.title, col?.let { Kanban.COLUMN_LABELS[it] } ?: (Kanban.STATUS_LABELS[t.status] ?: t.status), columnTone(col), Modifier.testTag("kanbanWaitedOn"),
                key = t.key, muted = t.status == "done", onClick = { onOpenTicket(t.uid) })
        }
    }
}

private fun waitTone(status: String) = when (status) { "done" -> PillTone.DONE; "cancelled", "removed" -> PillTone.WAIT; "blocked" -> PillTone.BAD
    "in_progress" -> PillTone.RUN; "in_review" -> PillTone.WAIT; else -> PillTone.ACCENT }

/**
 * A ticket's Evidence: the files its workers linked in their replies, newest first, as the tiles those replies show, each
 * with who linked it and when. A tap asks the desktop for the file, which opens only a file this ticket names; a file
 * deleted on the desktop since stays listed, marked, and doesn't open.
 */
@OptIn(ExperimentalLayoutApi::class)
@Composable
internal fun TicketEvidenceCard(ticket: KanbanTicket, files: List<TicketEvidence>) {
    val links = LocalChatLinks.current
    DetailCard("Evidence", Modifier.testTag("kanbanEvidence"), icon = ThreadIcons.AttachFile, tone = PillTone.ACCENT) {
        if (files.isEmpty()) {
            Text("Files its workers link in their replies show up here.", Modifier.testTag("kanbanEvidenceEmpty"),
                style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        } else FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            files.forEach { file ->
                val source = Kanban.evidenceSource(ticket, file)
                val at = file.at.takeIf { it.isNotBlank() }?.let { whenText(it, past = true) }.orEmpty()
                Column(Modifier.testTag("kanbanEvidenceFile"), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                    AttachmentTileView(file.name, file.size, null, FileKinds.previewMode(file.name), sending = false, missing = file.missing,
                        onOpen = { if (!file.missing && source != null) links?.open(file.link, source) })
                    Text(Kanban.evidenceLine(file, at), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
            }
        }
    }
}

/**
 * The ticket's history under its details: status changes with their reasons, then comments, oldest first, and a box to add one.
 * [supported] is null until the desktop says whether it keeps ticket history, and false on an older desktop. */
@RequiresApi(29)
@Composable
internal fun TicketHistoryView(uid: String, timeline: TicketTimeline?, supported: Boolean?, connected: Boolean, busy: Boolean, title: Boolean = true, onComment: (String) -> Unit) {
    var draft by rememberSaveable(uid) { mutableStateOf("") }
    var showAll by rememberSaveable(uid) { mutableStateOf(false) }
    Column(Modifier.fillMaxWidth().testTag("kanbanHistory"), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        if (title) SectionTitle("History and comments")
        when {
            supported == false -> Note(Kanban.UPDATE_COMMENTS, Modifier.testTag("kanbanHistoryUnsupported"))
            timeline == null -> Text(if (connected) "Loading its history…" else "Connect to your computer to see its history.",
                style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            timeline.comments.isEmpty() -> Text("Nothing yet. Status changes and comments appear here.", style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant)
            else -> {
                // The newest entries matter most; earlier ones fold away until asked for.
                val hidden = if (showAll) 0 else (timeline.comments.size - 8).coerceAtLeast(0)
                val older = timeline.earlier + hidden
                if (older > 0) TextButton(onClick = { showAll = true }, enabled = hidden > 0, modifier = Modifier.heightIn(min = 48.dp).testTag("kanbanHistoryEarlier")) {
                    Text(if (hidden > 0) "Show $hidden earlier" else "$older older not shown")
                }
                timeline.comments.drop(hidden).forEach { TicketEntry(it) }
            }
        }
        if (supported == true && timeline?.canComment != false) {
            OutlinedTextField(draft, { draft = it }, Modifier.fillMaxWidth().testTag("kanbanCommentField"), label = { Text("Add a comment") }, minLines = 2, maxLines = 6)
            Button(onClick = { onComment(draft.trim()); draft = "" },
                enabled = !busy && draft.isNotBlank() && connected, modifier = Modifier.heightIn(min = 48.dp).testTag("kanbanCommentSend")) { Text("Comment") }
        }
    }
}

@RequiresApi(29)
@Composable
private fun TicketEntry(entry: TicketComment) {
    val tone = entryTone(Kanban.tone(entry))
    val headline = Kanban.headline(entry)
    val move = Kanban.move(entry)
    val who = entry.authorName.ifBlank { "Raticode" }
    val at = entry.at.takeIf { it.isNotBlank() }?.let { whenText(it, past = true) }.orEmpty()
    Row(Modifier.fillMaxWidth().testTag("kanbanEntry"), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
        Box(Modifier.padding(top = 6.dp).size(10.dp).clip(CircleShape).background(if (entry.kind == "status") toneColors(tone).first else MaterialTheme.colorScheme.outlineVariant))
        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
            Text(listOf(who, at).filter { it.isNotBlank() }.joinToString(" · "), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            if (headline.isNotBlank()) Text(headline, style = MaterialTheme.typography.bodyMedium, fontWeight = FontWeight.SemiBold,
                color = if (tone == PillTone.BAD) toneColors(PillTone.BAD).first else MaterialTheme.colorScheme.onSurface)
            if (move.isNotBlank()) Text(move, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            // Comments and status notes are Markdown, shown as the description and result are.
            if (entry.body.isNotBlank()) ChatMarkdown(entry.body, compact = true, images = ChatImageMode.NONE)
            if (entry.checks.isNotEmpty()) {
                Text(Kanban.checksLine(entry.checks), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                entry.checks.forEach { check ->
                    val mark = when (check.result) { "pass" -> "✓"; "fail" -> "✗"; else -> "·" }
                    val word = when (check.result) { "pass" -> "Passed"; "fail" -> "Failed"; else -> "Not checked" }
                    Text("$mark ${check.name}", Modifier.semantics { contentDescription = "$word: ${check.name}" }, style = MaterialTheme.typography.bodySmall,
                        color = when (check.result) { "pass" -> toneColors(PillTone.DONE).first; "fail" -> toneColors(PillTone.BAD).first; else -> MaterialTheme.colorScheme.onSurfaceVariant })
                }
            }
            if (entry.details.isNotBlank()) {
                // The whole result stays folded away under its summary until asked for.
                var open by rememberSaveable(entry.id) { mutableStateOf(false) }
                TextButton(onClick = { open = !open }, contentPadding = PaddingValues(horizontal = 0.dp), modifier = Modifier.heightIn(min = 48.dp).testTag("kanbanEntryDetails")) {
                    Text(if (open) "Hide the full text" else "Show the full text")
                }
                if (open) ChatMarkdown(entry.details, compact = true, images = ChatImageMode.NONE)
            }
        }
    }
}

@RequiresApi(29)
@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun ColumnScope.KanbanNewTicket(client: LiveClient, board: KanbanBoard?, busy: Boolean, from: PhoneTicket? = null, onDone: () -> Unit) {
    var title by rememberSaveable { mutableStateOf(from?.title.orEmpty()) }
    var body by rememberSaveable { mutableStateOf(from?.description.orEmpty()) }
    var priority by rememberSaveable { mutableStateOf(from?.priority ?: "medium") }
    var column by rememberSaveable { mutableStateOf(from?.let(PhoneBoard::copyColumn) ?: "backlog") }
    var assignee by rememberSaveable { mutableStateOf(Kanban.REM) }
    var kind by rememberSaveable { mutableStateOf("develop") }
    var project by rememberSaveable { mutableStateOf("") }
    Row(Modifier.fillMaxWidth().padding(start = 4.dp, end = 8.dp, top = 4.dp), verticalAlignment = Alignment.CenterVertically) {
        IconButton(onClick = onDone) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "Back") }
        Text(if (from == null) "New ticket" else "Copy to your computer", Modifier.weight(1f).semantics { heading() }, style = MaterialTheme.typography.titleMedium)
        Button(enabled = title.isNotBlank() && !busy && board != null, modifier = Modifier.testTag("kanbanCreate"), onClick = {
            val params = Kanban.createParams(title, body, priority, column, assignee, kind, project)
            // A copy of a phone ticket marks it copied only once the computer says it made the ticket.
            if (from != null) client.copyPhoneTicket(from.id, params) else client.desktopAction(Kanban.TICKET, params)
            onDone()
        }) { Text("Add") }
    }
    Column(Modifier.weight(1f).verticalScroll(rememberScrollState()).padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        if (!client.connected) Note("Offline. Connect to your desktop to add this ticket.")
        OutlinedTextField(title, { title = it.take(Kanban.TITLE_MAX) }, Modifier.fillMaxWidth().testTag("kanbanTitle"), label = { Text("Title") }, singleLine = true)
        OutlinedTextField(body, { body = it.take(4000) }, Modifier.fillMaxWidth().testTag("kanbanBody"), label = { Text("Description (optional)") }, minLines = 3, maxLines = 8)
        val assignees = board?.let { Kanban.assignChoices(it) }.orEmpty()
        if (assignees.size > 1) {
            Text("Assign to", style = MaterialTheme.typography.titleSmall)
            ChoiceMenu(assignees.firstOrNull { it.first == assignee }?.second ?: "Rem", "Assign to", assignees, assignee, Modifier.heightIn(min = 48.dp).testTag("kanbanAssignee")) { assignee = it }
        }
        run {
            Text("Kind of work", style = MaterialTheme.typography.titleSmall)
            FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                Kanban.KINDS.forEach { (value, label) ->
                    FilterChip(kind == value, { kind = value }, label = { Text(label) }, modifier = Modifier.testTag("kanbanKind-$value"))
                }
            }
            if (client.projects.isNotEmpty()) {
                Text("Project", style = MaterialTheme.typography.titleSmall)
                val projects = listOf("" to "No project") + client.projects.map { it.key to it.value }.sortedBy { it.second.lowercase() }
                ChoiceMenu(projects.firstOrNull { it.first == project }?.second ?: "No project", "Project", projects, project, Modifier.heightIn(min = 48.dp).testTag("kanbanProject")) { project = it }
                board?.takeIf { it.participantsKnown }?.let { Kanban.outsideProject(it, project) }?.takeIf { it.isNotBlank() }?.let { Text(it, style = MaterialTheme.typography.bodySmall, color = toneColors(PillTone.WAIT).first) }
            }
        }
        Text("Starts in", style = MaterialTheme.typography.titleSmall)
        FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            FilterChip(column == "backlog", { column = "backlog" }, label = { Text("Backlog") }, modifier = Modifier.testTag("kanbanStartBacklog"))
            FilterChip(column == "todo", { column = "todo" }, label = { Text("To do") }, modifier = Modifier.testTag("kanbanStartTodo"))
        }
        Note(if (column == "todo") "To do tickets are picked up by whoever they are assigned to." else "Backlog tickets wait until they are moved to To do or pulled in.")
        Text("Priority", style = MaterialTheme.typography.titleSmall)
        FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            Kanban.PRIORITIES.forEach { (value, label) -> FilterChip(priority == value, { priority = value }, label = { Text(label) }) }
        }
    }
}

// Self-work ----------------------------------------------------------------------------------------------------------

/**
 * Rem's self-work settings, in Desktop settings › Rem self-work. They live on the computer, so they work whether or not the board
 * is on there; [onProjects] opens the board's People to choose Rem's projects.
 */
@RequiresApi(29)
@Composable
internal fun SelfWorkPage(client: LiveClient, onBack: (() -> Unit)?, onProjects: () -> Unit, onOpenReport: ((String) -> Unit)? = null,
                          onTicket: (String) -> Unit) {
    // With added Rems, a picker at the top shows one Rem's own objectives; Rem's own page is the rest of this screen.
    val home = client.desktopViews["rem.home"] as? RemHome
    val settingsRems = (client.desktopViews[Rems.READ] as? RemsSettings)?.rems?.map { it.person }
    val choices = Rems.choices(home?.rems?.takeIf { it.size > 1 } ?: settingsRems.orEmpty(), client.desktopRems)
    var remId by rememberSaveable { mutableStateOf(Rems.DEFAULT_ID) }
    if (choices.none { it.id == remId }) remId = Rems.DEFAULT_ID
    val key = Kanban.selfWorkKey(remId)
    DisposableEffect(remId) { client.openDesktop(Kanban.SELF_WORK, Rems.forRem(org.json.JSONObject(), remId)); onDispose { client.openDesktop(null) } }
    // Rem's chat lists the Rems; read them once when this page opens without it.
    LaunchedEffect(client.desktopRems) { if (client.desktopRems && home == null && settingsRems == null) client.readRems() }
    val busy = key in client.desktopBusy || !client.connected
    val view = client.desktopViews[key] as? SelfWorkView
    Column(Modifier.fillMaxSize().testTag("selfWorkPage")) {
        Header("Rem self-work", when { !client.connected -> "Offline"; view == null -> "On your computer"; else -> Kanban.status(view) }, onBack)
        if (choices.isNotEmpty()) ObjectivesRemPicker(choices, remId) { remId = it }
        KanbanStateStrip(client, key, view != null)
        Box(Modifier.weight(1f)) {
            if (client.desktopControl && client.kanban == false) KanbanUnsupported(client)
            else if (remId != Rems.DEFAULT_ID) {
                val person = choices.first { it.id == remId }
                DesktopGate(client, key, "Loading ${person.name}'s objectives…") {
                    RemObjectivesContent(client, key, person, busy)
                }
            } else DesktopGate(client, Kanban.SELF_WORK, "Loading Rem's self-work…") {
                SelfWorkContent(client, busy, showSettings = true, onSettings = {}, projectsEnabled = client.kanbanParticipants != false,
                    onProjects = onProjects, onOpenReport = onOpenReport, onTicket = onTicket)
            }
        }
    }
}

/** Whose self-work the page shows: Rem's, or one added Rem's own objectives. */
@Composable
private fun ObjectivesRemPicker(choices: List<RemPerson>, selected: String, onSelect: (String) -> Unit) {
    Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = 12.dp, vertical = 4.dp).testTag("selfWorkRems"),
        horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        choices.forEach { person ->
            FilterChip(selected = person.id == selected, onClick = { onSelect(person.id) }, label = { Text(person.name) },
                leadingIcon = { RemPicture(person, 20.dp) }, modifier = Modifier.testTag("selfWorkRem-${person.id}")
                    .semantics { contentDescription = if (person.isDefault) "Rem's self-work" else "${person.name}'s objectives" })
        }
    }
}

/** An added Rem's own objectives, read and changed with its `rem_id`; its other settings are in Desktop settings › Rems. */
@RequiresApi(29)
@Composable
private fun RemObjectivesContent(client: LiveClient, key: String, person: RemPerson, busy: Boolean) {
    val view = client.desktopViews[key] as? SelfWorkView ?: return
    val objectives = view.objectives
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(16.dp).testTag("selfWorkRemObjectives"),
        verticalArrangement = Arrangement.spacedBy(12.dp)) {
        if (objectives == null) Note("Update Raticode on your computer to see ${person.name}'s objectives here.")
        // Its projects' levels of effort are its own too: the change carries its rem_id. A desktop from before this
        // refuses rem_id on selfwork.settings, so the change fails there with its reason and nothing else changes.
        else ObjectivesCard(objectives, view.projects.orEmpty(), Kanban.canChangeObjectives(view), Kanban.canChangeEffort(view), client.connected && !busy,
            view.settings.revision, client.desktopErrors[key], onObjectives = { client.desktopAction(Kanban.OBJECTIVES, Rems.forRem(it, person.id)) },
            onEffort = { id, percent -> client.desktopAction(Kanban.SETTINGS, Rems.forRem(Kanban.effortParams(view.settings, id, percent), person.id)) }, owner = person)
        Note("${person.name}'s projects, max threads and self-work switches are in Desktop settings › Rems.")
    }
}

/** Self-work's state, Rem's projects and the running report; its settings on the settings page, or a link to them on the board. */
@RequiresApi(29)
@Composable
private fun SelfWorkContent(client: LiveClient, busy: Boolean, showSettings: Boolean, onSettings: () -> Unit, projectsEnabled: Boolean,
                            onProjects: () -> Unit, onOpenReport: ((String) -> Unit)? = null, onTicket: (String) -> Unit) {
    val view = client.desktopViews[Kanban.SELF_WORK] as? SelfWorkView ?: return
    SelfWorkBody(view, client.desktopViews[Kanban.BOARD] as? KanbanBoard, busy, client.connected, client.desktopErrors[Kanban.SELF_WORK],
        showSettings, onSettings, projectsEnabled, onProjects, onTicket, onOpenReport = onOpenReport,
        onStop = client::saveSelfWorkStop,
        onObjectives = { client.desktopAction(Kanban.OBJECTIVES, it) },
        onWindow = { client.desktopAction(Kanban.WINDOW, it) },
        onSeen = { client.desktopAction(Kanban.SEEN, Kanban.seenParams(it)) }) { client.desktopAction(Kanban.SETTINGS, it) }
}

/** One provider's self-work account: its name and the chosen account, which opens the list of choices. */
@Composable
private fun SelfWorkAccountRow(row: SelfWorkAccount, enabled: Boolean, onChoose: (String) -> Unit) {
    var expanded by remember { mutableStateOf(false) }
    val shown = Kanban.accountLabel(row)
    Box(Modifier.fillMaxWidth()) {
        Surface(onClick = { expanded = true }, enabled = enabled, color = MaterialTheme.colorScheme.surface,
            modifier = Modifier.fillMaxWidth().heightIn(min = 56.dp).testTag("selfWorkAccount:${row.provider}")
                .semantics { contentDescription = "${row.label} account for self-work: $shown" }) {
            Row(Modifier.padding(vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text(row.label, style = MaterialTheme.typography.bodyLarge)
                    Text(shown, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
                Icon(Icons.Default.ArrowDropDown, null)
            }
        }
        DropdownMenu(expanded, { expanded = false }) {
            Kanban.accountChoices(row).forEach { (value, text) ->
                DropdownMenuItem(text = { Text(text) }, modifier = Modifier.testTag("selfWorkAccountChoice:${row.provider}:$value"),
                    onClick = { expanded = false; if (value != row.choice) onChoose(value) },
                    trailingIcon = { if (value == row.choice) Icon(Icons.Default.Check, "Selected") })
            }
        }
    }
}

/** What [SelfWorkContent] shows, from the desktop's answer alone; [onChange] sends `selfwork.settings` params, [onWindow] `selfwork.window` params. */
@RequiresApi(29)
@OptIn(ExperimentalLayoutApi::class)
@Composable
internal fun SelfWorkBody(view: SelfWorkView, board: KanbanBoard?, busy: Boolean, connected: Boolean, error: String?, showSettings: Boolean,
                          onSettings: () -> Unit, projectsEnabled: Boolean, onProjects: () -> Unit, onTicket: (String) -> Unit,
                          onOpenReport: ((String) -> Unit)? = null,
                          onStop: suspend (org.json.JSONObject) -> String? = { null },
                          onObjectives: (org.json.JSONObject) -> Unit = {},
                          onWindow: (org.json.JSONObject) -> Unit = {},
                          onSeen: (SelfWorkReport) -> Unit, onChange: (org.json.JSONObject) -> Unit) {
    val settings = view.settings
    // Opening this page reads the report, on every device.
    val report = view.report
    LaunchedEffect(report?.updatedAt, report?.unseen, connected) {
        if (report != null && report.unseen && connected) onSeen(report)
    }
    // Several quick taps become one change: the number on screen moves at once and goes to the desktop when the taps stop.
    var pendingMax by remember { mutableStateOf<Int?>(null) }
    LaunchedEffect(settings.revision, error) { pendingMax = null }
    LaunchedEffect(pendingMax) {
        val chosen = pendingMax ?: return@LaunchedEffect
        delay(600)
        if (chosen != settings.maxThreads) onChange(Kanban.settingsParams(settings, maxThreads = chosen))
    }
    val shownMax = pendingMax ?: settings.maxThreads
    // The daily cap steps the same way: taps move the number, and it saves when they stop.
    var pendingCap by remember { mutableStateOf<Int?>(null) }
    LaunchedEffect(settings.revision, error) { pendingCap = null }
    LaunchedEffect(pendingCap) {
        val chosen = pendingCap ?: return@LaunchedEffect
        delay(600)
        if (chosen != settings.dailyCap) onChange(Kanban.settingsParams(settings, dailyCap = chosen))
    }
    // Pace to reset's aim and finish step the same way.
    var pendingAim by remember { mutableStateOf<Int?>(null) }
    var pendingLead by remember { mutableStateOf<Int?>(null) }
    LaunchedEffect(settings.revision, error) { pendingAim = null; pendingLead = null }
    LaunchedEffect(pendingAim) {
        val chosen = pendingAim ?: return@LaunchedEffect
        delay(600)
        if (chosen != settings.paceAim) onChange(Kanban.settingsParams(settings, paceAim = chosen))
    }
    LaunchedEffect(pendingLead) {
        val chosen = pendingLead ?: return@LaunchedEffect
        delay(600)
        if (chosen != settings.paceLead) onChange(Kanban.settingsParams(settings, paceLead = chosen))
    }
    // The Limits rows step the same way.
    var pendingSession by remember { mutableStateOf<Long?>(null) }
    var pendingDaily by remember { mutableStateOf<Long?>(null) }
    var pendingRate by remember { mutableStateOf<Int?>(null) }
    LaunchedEffect(settings.revision, error) { pendingSession = null; pendingDaily = null; pendingRate = null }
    LaunchedEffect(pendingSession) {
        val chosen = pendingSession ?: return@LaunchedEffect
        delay(600)
        if (chosen != settings.sessionTokenLimit) onChange(Kanban.settingsParams(settings, sessionTokens = chosen))
    }
    LaunchedEffect(pendingDaily) {
        val chosen = pendingDaily ?: return@LaunchedEffect
        delay(600)
        if (chosen != settings.dailyTokenLimit) onChange(Kanban.settingsParams(settings, dailyTokens = chosen))
    }
    LaunchedEffect(pendingRate) {
        val chosen = pendingRate ?: return@LaunchedEffect
        delay(600)
        if (chosen != settings.rateLimitPercent) onChange(Kanban.settingsParams(settings, rateLimit = chosen))
    }
    // Keep the dialog outside the lazy list. A new window can move the stop row off screen during an edit.
    var editingStop by remember { mutableStateOf<SelfWorkStop?>(null) }
    editingStop?.let { initial ->
        StopEditor(initial, view.stop, connected && !busy, onDismiss = { editingStop = null }, onSave = onStop)
    }
    // A refresh can replace the stop or move its row off screen before or after the Clear reply.
    val scope = rememberCoroutineScope()
    var clearingStop by remember { mutableStateOf(false) }
    var clearFailure by remember { mutableStateOf<String?>(null) }
    fun clearStop(stop: SelfWorkStop) {
        clearFailure = null
        clearingStop = true
        scope.launch {
            clearFailure = onStop(Kanban.clearStopParams(stop))
            clearingStop = false
        }
    }
    var confirmingAutoApprove by remember { mutableStateOf(false) }
    if (confirmingAutoApprove) AlertDialog(onDismissRequest = { confirmingAutoApprove = false }, modifier = Modifier.testTag("selfWorkAutoApproveConfirm"),
        title = { Text("Let Rem approve tickets it proposes?") },
        text = { Column(verticalArrangement = Arrangement.spacedBy(8.dp)) { Kanban.autoApproveWarning(view).forEach { Text(it) } } },
        confirmButton = { TextButton(onClick = { confirmingAutoApprove = false; onChange(Kanban.settingsParams(settings, autoApprove = true)) },
            modifier = Modifier.testTag("selfWorkAutoApproveTurnOn")) { Text("Turn on") } },
        dismissButton = { TextButton(onClick = { confirmingAutoApprove = false }) { Text("Keep asking me") } })
    LazyColumn(Modifier.fillMaxSize().testTag("selfWork"), contentPadding = PaddingValues(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        item {
            val state = view.state
            val working = state.mode == "working"
            val (ink, fill) = toneColors(if (working) PillTone.RUN else if (state.mode == "paused") PillTone.WAIT else PillTone.ACCENT)
            Surface(color = fill, shape = RoundedCornerShape(12.dp), modifier = Modifier.fillMaxWidth().testTag("selfWorkState")) {
                Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                        Icon(if (working) ThreadIcons.Running else if (state.mode == "paused") ThreadIcons.Stopped else ThreadIcons.Rem, null, Modifier.size(22.dp), tint = ink)
                        Text(Kanban.status(view), Modifier.weight(1f).semantics { liveRegion = LiveRegionMode.Polite }, style = MaterialTheme.typography.titleMedium, color = ink)
                    }
                    // Each fact a small chip of its own, rather than one line joined with dots.
                    val facts = listOfNotNull(state.proposalsWaiting.takeIf { it > 0 }?.let { ThreadIcons.Approvals to "$it to approve" },
                        state.startsAt.takeIf { it.isNotBlank() && state.mode == "waiting" }?.let { ThreadIcons.Recent to "Starts ${whenText(it)}" },
                        state.lastPromptAt.takeIf { it.isNotBlank() }?.let { ThreadIcons.Threads to "Last message ${whenText(it, past = true)}" })
                    if (facts.isNotEmpty()) FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                        facts.forEach { (icon, text) ->
                            Row(Modifier.clip(RoundedCornerShape(50)).background(MaterialTheme.colorScheme.surface.copy(alpha = 0.55f)).padding(horizontal = 10.dp, vertical = 4.dp)
                                .testTag("selfWorkFact"), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                                Icon(icon, null, Modifier.size(14.dp), tint = ink)
                                Text(text, style = MaterialTheme.typography.labelMedium, color = ink, maxLines = 1)
                            }
                        }
                    }
                    Kanban.windowNote(view)?.let { Text(it, Modifier.testTag("selfWorkWindowNote"), style = MaterialTheme.typography.bodySmall, color = ink) }
                }
            }
        }
        // Timed windows from a desktop that has them; set them in Rem's chat or on the computer. End now and Cancel come from
        // a desktop that takes them; one that already ended is refused with the desktop's reason.
        view.schedule?.takeIf { !it.isEmpty }?.let { schedule ->
            val canCancel = schedule.cancellable && connected && !busy
            item {
                SettingsGroup("Self-work windows") {
                    schedule.active?.let { window ->
                        WindowRow("Now", window, settings.idleMinutes, "selfWorkActiveWindow",
                            WindowAction("End now", "Self-work stops now and Rem posts what it did").takeIf { schedule.cancellable }, canCancel) {
                            onWindow(Kanban.cancelWindowParams(window))
                        }
                    }
                    schedule.upcoming.forEachIndexed { index, window ->
                        if (index > 0 || schedule.active != null) HorizontalDivider()
                        WindowRow(if (index == 0) "Next" else "Later", window, settings.idleMinutes, "selfWorkUpcomingWindow",
                            WindowAction("Cancel", "Drop this window").takeIf { schedule.cancellable }, canCancel) {
                            onWindow(Kanban.cancelWindowParams(window))
                        }
                    }
                    schedule.lastPeriod?.let { period ->
                        if (schedule.active != null || schedule.upcoming.isNotEmpty()) HorizontalDivider()
                        Column(Modifier.fillMaxWidth().heightIn(min = 48.dp).padding(vertical = 6.dp).testTag("selfWorkLastPeriod"), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                                Text("Last time", Modifier.weight(1f), style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                if (period.messageId.isNotBlank() && onOpenReport != null) {
                                    TextButton(onClick = { onOpenReport(period.messageId) }) { Text("Open report") }
                                }
                            }
                            if (period.summary.isNotBlank()) Text(period.summary, style = MaterialTheme.typography.bodyMedium)
                            Text(listOfNotNull(Kanban.periodEnd(period), period.endedAt.takeIf { it.isNotBlank() }?.let { whenText(it, past = true) }).joinToString(" · "),
                                style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                        }
                    }
                }
            }
        }
        // When self-work stops, from a desktop that has stop conditions; set or change it here, in chat or on the computer.
        view.stop?.let { stop ->
            item(key = "stop") { StopGroup(stop, selfWorkOn = settings.enabled, enabled = connected && !busy && !clearingStop,
                onEdit = { editingStop = stop }, onClear = { clearStop(stop) }) }
        }
        clearFailure?.let { reason ->
            item(key = "stopClearFailure") {
                KanbanRefusal("Couldn't clear the stop. $reason", onDismiss = { clearFailure = null }, tag = "selfWorkStopClearRefused")
            }
        }
        Kanban.boardOffNote(view)?.let { note ->
            item {
                Surface(color = MaterialTheme.colorScheme.surfaceVariant, shape = RoundedCornerShape(10.dp), modifier = Modifier.fillMaxWidth().testTag("selfWorkBoardOff")) {
                    Text(note, Modifier.padding(12.dp), style = MaterialTheme.typography.bodyMedium)
                }
            }
        }
        selfWorkBoundary(view, board)?.let { (line, warn) ->
            item {
                Surface(onClick = onProjects, enabled = projectsEnabled, color = MaterialTheme.colorScheme.surface, shape = RoundedCornerShape(10.dp),
                    modifier = Modifier.fillMaxWidth().heightIn(min = 56.dp).testTag("selfWorkBoundary")) {
                    Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                        Text("Where Rem can work", style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
                        Text(line, style = MaterialTheme.typography.bodyMedium, color = if (warn) toneColors(PillTone.WAIT).first else MaterialTheme.colorScheme.onSurface)
                    }
                }
            }
        }
        if (!showSettings) item {
            Surface(onClick = onSettings, color = MaterialTheme.colorScheme.surface, shape = RoundedCornerShape(10.dp),
                modifier = Modifier.fillMaxWidth().heightIn(min = 56.dp).testTag("selfWorkSettingsLink")) {
                Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                    Text("Self-work settings", style = MaterialTheme.typography.bodyLarge)
                    Text("On or off, threads, backlog pulling, limits, allowance use and accounts are in Settings › Rem self-work.", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
            }
        }
        if (showSettings) item {
            SettingsGroup("Settings") {
                SwitchRow("Self-work", "After ${settings.idleMinutes} minutes without a message from you, Rem works by itself. Work you ask for goes first: self-work pauses to make room. You can also tell Rem \"turn on self-work\", \"self-work until 7 PM\" or \"stop self-work\".", settings.enabled, !busy, "selfWorkEnabled") {
                    onChange(Kanban.settingsParams(settings, enabled = it))
                }
                HorizontalDivider()
                Row(Modifier.fillMaxWidth().heightIn(min = 56.dp), verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        Text("Maximum threads", style = MaterialTheme.typography.bodyLarge)
                        Text("How many Rem keeps going at once while there's work.", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    }
                    FilledTonalIconButton(onClick = { pendingMax = (shownMax - 1).coerceAtLeast(view.limits.min) }, enabled = !busy && shownMax > view.limits.min,
                        modifier = Modifier.size(48.dp).testTag("selfWorkFewer").semantics { contentDescription = "Fewer threads" }) { Text("−", style = MaterialTheme.typography.titleLarge) }
                    Text("$shownMax", Modifier.widthIn(min = 40.dp).testTag("selfWorkMax").semantics { contentDescription = "$shownMax maximum threads" },
                        style = MaterialTheme.typography.titleLarge.copy(fontFamily = FontFamily.Monospace), textAlign = TextAlign.Center)
                    FilledTonalIconButton(onClick = { pendingMax = (shownMax + 1).coerceAtMost(view.limits.max) }, enabled = !busy && shownMax < view.limits.max,
                        modifier = Modifier.size(48.dp).testTag("selfWorkMore").semantics { contentDescription = "More threads" }) { Text("+", style = MaterialTheme.typography.titleLarge) }
                }
                HorizontalDivider()
                SwitchRow("Pull work from Backlog", Kanban.autoPullDetail(view), settings.autoPull, !busy && view.state.boardEnabled, "selfWorkAutoPull") {
                    onChange(Kanban.settingsParams(settings, autoPull = it))
                }
                // Only from a desktop that has it; on by default there.
                settings.retryBlocked?.let { on ->
                    HorizontalDivider()
                    SwitchRow("Retry blocked tasks", Kanban.retryBlockedDetail(on), on, !busy, "selfWorkRetryBlocked") {
                        onChange(Kanban.settingsParams(settings, retryBlocked = it))
                    }
                }
                // Only from a desktop that has it; turning it on asks first, turning it off doesn't.
                settings.autoApprove?.let { on ->
                    HorizontalDivider()
                    SwitchRow("Approve its own backlog tickets", Kanban.autoApproveDetail(view), on, !busy && view.state.boardEnabled, "selfWorkAutoApprove") {
                        if (it) confirmingAutoApprove = true else onChange(Kanban.settingsParams(settings, autoApprove = false))
                    }
                }
                // Off, Daily cap or Pace to reset, from a desktop that has the choice.
                settings.allowanceMode?.let { mode ->
                    HorizontalDivider()
                    Column(Modifier.fillMaxWidth().padding(vertical = 8.dp).testTag("selfWorkAllowanceUse"), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                        Text("Allowance use", style = MaterialTheme.typography.bodyLarge)
                        SingleChoiceSegmentedButtonRow(Modifier.fillMaxWidth()) {
                            Kanban.ALLOWANCE_MODES.forEachIndexed { index, (choice, label) ->
                                SegmentedButton(mode == choice, { if (choice != mode) onChange(Kanban.settingsParams(settings, allowanceMode = choice)) },
                                    SegmentedButtonDefaults.itemShape(index, Kanban.ALLOWANCE_MODES.size), Modifier.testTag("selfWorkAllowance-$choice"),
                                    enabled = !busy) { Text(label, maxLines = 1) }
                            }
                        }
                        Text(Kanban.allowanceDetail(mode), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    }
                    if (mode == "pace") {
                        val aim = pendingAim ?: settings.paceAim
                        val lead = pendingLead ?: settings.paceLead
                        HorizontalDivider()
                        StepRow("Aim by reset", "How much of the allowance to have used when it resets. The rest is left for you.", "$aim%", "selfWorkPaceAim",
                            "Lower the aim", "Raise the aim", !busy && aim > view.limits.paceAimMin, !busy && aim < view.limits.paceAimMax,
                            { pendingAim = (aim - 1).coerceAtLeast(view.limits.paceAimMin) }, { pendingAim = (aim + 1).coerceAtMost(view.limits.paceAimMax) })
                        HorizontalDivider()
                        StepRow("Finish before reset", "Reach the aim this many hours before the reset, so work started late spends the new week.", "$lead h", "selfWorkPaceLead",
                            "Finish closer to the reset", "Finish earlier", !busy && lead > 0, !busy && lead < view.limits.paceLeadMax,
                            { pendingLead = (lead - 1).coerceAtLeast(0) }, { pendingLead = (lead + 1).coerceAtMost(view.limits.paceLeadMax) })
                        view.state.allowancePace.takeIf { it.isNotBlank() }?.let { line ->
                            Text(line, Modifier.padding(bottom = 4.dp).testTag("selfWorkAllowancePace").semantics { liveRegion = LiveRegionMode.Polite },
                                style = MaterialTheme.typography.bodySmall,
                                color = if (view.state.paceHolding) toneColors(PillTone.WAIT).first else MaterialTheme.colorScheme.onSurfaceVariant)
                        }
                        Kanban.paceRateWarning(settings, settings.rateLimitPercent)?.let {
                            Text(it, Modifier.padding(bottom = 8.dp).testTag("selfWorkPaceRateWarning"), style = MaterialTheme.typography.bodySmall,
                                color = toneColors(PillTone.WAIT).first)
                        }
                    }
                }
                // Only from a desktop that has it, and with Daily cap chosen where there is a choice.
                settings.dailyCap?.takeIf { settings.allowanceMode == null || settings.allowanceMode == "daily" }?.let { saved ->
                    val shownCap = pendingCap ?: saved
                    HorizontalDivider()
                    Row(Modifier.fillMaxWidth().heightIn(min = 56.dp).testTag("selfWorkDailyCap"), verticalAlignment = Alignment.CenterVertically) {
                        Column(Modifier.weight(1f)) {
                            Text("Weekly allowance per day", style = MaterialTheme.typography.bodyLarge)
                            Text(Kanban.dailyCapDetail(view), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                        }
                        FilledTonalIconButton(onClick = { pendingCap = (shownCap - 1).coerceAtLeast(Kanban.dailyCapMin(settings)) }, enabled = !busy && shownCap > Kanban.dailyCapMin(settings),
                            modifier = Modifier.size(48.dp).testTag("selfWorkDailyCapLess").semantics { contentDescription = "Lower the daily cap" }) { Text("−", style = MaterialTheme.typography.titleLarge) }
                        Text(Kanban.dailyCapLabel(shownCap), Modifier.widthIn(min = 48.dp).testTag("selfWorkDailyCapValue").semantics { contentDescription = "Daily cap ${Kanban.dailyCapLabel(shownCap)}" },
                            style = MaterialTheme.typography.titleLarge.copy(fontFamily = FontFamily.Monospace), textAlign = TextAlign.Center)
                        FilledTonalIconButton(onClick = { pendingCap = (shownCap + 1).coerceAtMost(view.limits.dailyCapMax) }, enabled = !busy && shownCap < view.limits.dailyCapMax,
                            modifier = Modifier.size(48.dp).testTag("selfWorkDailyCapMore").semantics { contentDescription = "Raise the daily cap" }) { Text("+", style = MaterialTheme.typography.titleLarge) }
                    }
                    view.state.dailyAllowance.takeIf { it.isNotBlank() }?.let { line ->
                        Text(line, Modifier.padding(bottom = 8.dp).testTag("selfWorkDailyAllowance").semantics { liveRegion = LiveRegionMode.Polite },
                            style = MaterialTheme.typography.bodySmall,
                            color = if (view.state.dailyAllowanceUnknown) toneColors(PillTone.WAIT).first else MaterialTheme.colorScheme.onSurfaceVariant)
                    }
                }
            }
        }
        // Limits on what self-work spends, from a desktop that has them. Past one, Rem starts nothing new; running work finishes.
        if (showSettings) settings.sessionTokenLimit?.let { savedSession ->
            item {
                val session = pendingSession ?: savedSession
                val daily = pendingDaily ?: settings.dailyTokenLimit
                val rate = pendingRate ?: settings.rateLimitPercent
                val tokenMax = view.limits.tokenLimitMax
                SettingsGroup("Limits") {
                    view.state.limitReason.takeIf { it.isNotBlank() }?.let { reason ->
                        Text(reason, Modifier.testTag("selfWorkLimitReason").semantics { liveRegion = LiveRegionMode.Polite },
                            style = MaterialTheme.typography.bodySmall, color = toneColors(PillTone.WAIT).first)
                    }
                    StepRow("Tokens per session", "From when self-work starts until you’re back. 0 means no limit.", Kanban.tokenLabel(session),
                        "selfWorkSessionTokens", "Lower tokens per session", "Raise tokens per session",
                        !busy && Kanban.tokenStep(session, false, tokenMax) != session, !busy && Kanban.tokenStep(session, true, tokenMax) != session,
                        { pendingSession = Kanban.tokenStep(session, false, tokenMax) }, { pendingSession = Kanban.tokenStep(session, true, tokenMax) })
                    HorizontalDivider()
                    StepRow("Tokens per day", "Self-work's tokens since midnight on this computer. 0 means no limit.", Kanban.tokenLabel(daily),
                        "selfWorkDailyTokens", "Lower tokens per day", "Raise tokens per day",
                        !busy && Kanban.tokenStep(daily, false, tokenMax) != daily, !busy && Kanban.tokenStep(daily, true, tokenMax) != daily,
                        { pendingDaily = Kanban.tokenStep(daily, false, tokenMax) }, { pendingDaily = Kanban.tokenStep(daily, true, tokenMax) })
                    HorizontalDivider()
                    StepRow("Rate limit use", "Stops when a stored rate-limit window of the account self-work would run on is this full. 0 means no limit.", "$rate%",
                        "selfWorkRateLimit", "Lower rate limit use", "Raise rate limit use",
                        !busy && rate > 0, !busy && rate < view.limits.rateLimitMax,
                        { pendingRate = Kanban.rateStep(rate, false, view.limits.rateLimitMax) }, { pendingRate = Kanban.rateStep(rate, true, view.limits.rateLimitMax) })
                    Text("Token limits count what providers report. Calls a provider doesn’t report don’t count toward them.",
                        Modifier.padding(top = 4.dp), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
            }
        }
        // Only from a desktop that has it, and only for providers with accounts.
        if (showSettings && view.accounts.isNotEmpty()) item {
            SettingsGroup("Accounts") {
                Text("The account self-work runs on. A task with its own account keeps it. Chat, threads and tasks you create use Rem’s setting.",
                    Modifier.padding(vertical = 6.dp), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                view.accounts.forEach { row ->
                    HorizontalDivider()
                    SelfWorkAccountRow(row, !busy) { onChange(Kanban.accountParams(settings, row.provider, it)) }
                }
            }
        }
        // Only from a desktop that sends them. A desktop with levels of effort also takes changes from here, and each of
        // Rem's projects gets its own section with its share of the threads and its own objectives.
        view.objectives?.let { objectives ->
            item {
                ObjectivesCard(objectives, view.projects.orEmpty(), Kanban.canChangeObjectives(view), Kanban.canChangeEffort(view), connected && !busy, settings.revision, error,
                    onObjectives = onObjectives, onEffort = { id, percent -> onChange(Kanban.effortParams(settings, id, percent)) })
            }
        }
        item { SectionTitle("Running report") }
        if (report == null || report.isEmpty) item { Note("Nothing yet. When Rem works on its own, what it did shows here, on your computer and on this phone.") }
        else {
            report.updatedAt.takeIf { it.isNotBlank() }?.let { at -> item { Text("Updated ${whenText(at, past = true)}", style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant) } }
            // The counts first, as tiles, then the summary folded to its first sentence.
            val counts = listOfNotNull(
                report.ticketsAdded.size.takeIf { it > 0 }?.let { Fact(ThreadIcons.Plus, "Tickets added", "$it", PillTone.ACCENT) },
                report.workDone.size.takeIf { it > 0 }?.let { Fact(ThreadIcons.Succeeded, "Work done", "$it", PillTone.DONE) },
                report.duplicatesMerged.size.takeIf { it > 0 }?.let { Fact(ThreadIcons.Copy, "Merged", "$it", PillTone.IDLE) },
                report.notes.size.takeIf { it > 0 }?.let { Fact(ThreadIcons.FileText, "Notes", "$it", PillTone.IDLE) })
            if (counts.isNotEmpty()) item { FactGrid(counts, Modifier.testTag("selfWorkReportCounts")) }
            if (report.summary.isNotBlank()) item {
                DetailCard("Summary", icon = ThreadIcons.Log) { SummaryText(report.summary, tag = "selfWorkSummary") { ChatMarkdown(report.summary, compact = true, images = ChatImageMode.NONE) } }
            }
            if (report.ticketsAdded.isNotEmpty()) {
                item { SectionTitle("Tickets added · ${report.ticketsAdded.size}") }
                items(report.ticketsAdded, key = { "added:${it.id}" }) { t ->
                    val found = board?.tickets?.firstOrNull { it.id == t.id }
                    ReportRow(t.title, listOfNotNull(if (t.proposed) (if (t.computerName.isNotBlank()) "To approve, from ${t.computerName}" else "To approve") else if (t.autoApproved) "Approved by self-work" else null, t.at.takeIf { it.isNotBlank() }?.let { whenText(it, past = true) }).joinToString(" · "),
                        found?.let { { onTicket(it.uid) } })
                }
            }
            if (report.duplicatesMerged.isNotEmpty()) {
                item { SectionTitle("Duplicates merged · ${report.duplicatesMerged.size}") }
                items(report.duplicatesMerged, key = { "merged:${it.ticketId}/${it.at}" }) { m ->
                    ReportRow(m.title, listOfNotNull(m.keptTitle.takeIf { it.isNotBlank() }?.let { "Kept $it" }, m.reason.takeIf { it.isNotBlank() }).joinToString(" · "), null)
                }
            }
            if (report.notes.isNotEmpty()) {
                item { SectionTitle("Notes") }
                items(report.notes, key = { "note:${it.at}/${it.text.hashCode()}" }) { n ->
                    ReportRow(n.text, n.at.takeIf { it.isNotBlank() }?.let { whenText(it, past = true) }.orEmpty(), null)
                }
            }
            if (report.workDone.isNotEmpty()) {
                item { SectionTitle("Work done · ${report.workDone.size}") }
                items(report.workDone, key = { "work:${it.ticketId}/${it.at}/${it.state}" }) { w ->
                    // The run's outcome as a glyph and colored words, its summary on its own lines.
                    ReportRow(w.title, w.at.takeIf { it.isNotBlank() }?.let { whenText(it, past = true) }.orEmpty(),
                        board?.tickets?.firstOrNull { it.id == w.ticketId }?.let { { onTicket(it.uid) } }, state = w.state, summary = w.summary)
                }
            }
        }
    }
}

/**
 * Self-work's objectives, as Rem's side pane on the computer lists them: the global ones, then one folding section per
 * project Rem works in, with its level of effort, its threads now against its share, and its own objectives. Open ones
 * come first, newest first, each opening to its finish line; what earlier sessions finished folds away. With [canChange]
 * (a desktop that sends levels of effort) the user adds, edits, checks off and removes objectives and sets each project's
 * level of effort here; otherwise the card is read-only and Rem's chat changes them.
 */
@Composable
private fun ObjectivesCard(objectives: SelfWorkObjectives, projects: List<SelfWorkProject>, canChange: Boolean, canChangeEffort: Boolean, enabled: Boolean,
                           settingsRevision: Long, error: String?, onObjectives: (org.json.JSONObject) -> Unit, onEffort: (String, Int) -> Unit,
                           owner: RemPerson? = null) {
    val who = owner?.takeUnless { it.isDefault }?.name ?: "Rem"
    // One row opens at a time, as in the side pane on the computer.
    var openId by rememberSaveable { mutableStateOf("") }
    // The list an Add form writes to: "" for the global ones, else a project ID; null while no form is open.
    var adding by rememberSaveable { mutableStateOf<String?>(null) }
    // The objective the Edit sheet changes; "" while none is open.
    var editingId by rememberSaveable { mutableStateOf("") }
    val toggle: (SelfWorkObjective) -> Unit = { item -> openId = if (openId == item.id) "" else item.id }
    val edit: (SelfWorkObjective) -> Unit = { item -> editingId = item.id }
    DetailCard(Rems.objectivesTitle(owner), Modifier.testTag("selfWorkObjectives"), icon = ThreadIcons.Target, tone = PillTone.ACCENT, trailing = {
        Kanban.objectivesCount(objectives).takeIf { it.isNotBlank() }?.let {
            Text(it, Modifier.testTag("selfWorkObjectivesCount"), style = MaterialTheme.typography.labelLarge.copy(fontFamily = FontFamily.Monospace),
                color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
    }) {
        Text(if (canChange) "Goals that guide $who's self-work for the whole session. The ones here apply to every project; each project's own apply only to it."
            else "Goals that guide $who's self-work for the whole session. To change them, tell $who in chat.",
            style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        ObjectiveList(objectives, objectives, openId, canChange, enabled, "", toggle, onObjectives, edit)
        if (canChange) AddObjectiveButton("Add objective", "selfWorkObjectiveAdd", enabled) { adding = "" }
        projects.forEach { project ->
            HorizontalDivider()
            ProjectObjectives(project, objectives, openId, canChange, canChangeEffort, enabled, settingsRevision, error, toggle, onObjectives, onEffort, edit, who) { adding = project.projectId }
        }
    }
    // The objective may have gone meanwhile (removed on the computer); then the sheet closes.
    (objectives.items + objectives.projects.values.flatMap { it.items }).firstOrNull { it.id == editingId }?.let { item ->
        EditObjectiveSheet(item, Kanban.objectiveScope(objectives, item), projects.takeIf { objectives.movable }.orEmpty(), enabled,
            onDismiss = { editingId = "" }) { text, doneWhen, scope ->
            editingId = ""
            Kanban.editObjectiveParams(objectives, item, text, doneWhen, scope)?.let(onObjectives)
        }
    }
    adding?.let { target ->
        AddObjectiveDialog(projects.firstOrNull { it.projectId == target }?.name, onDismiss = { adding = null }) { text, doneWhen ->
            adding = null
            Kanban.addObjectiveParams(objectives, text, doneWhen, target.ifBlank { null })?.let(onObjectives)
        }
    }
}

/** One list of objectives (global, or one project's), with its stale ones folded away. [all] carries the revision a change names. */
@Composable
private fun ObjectiveList(list: SelfWorkObjectives, all: SelfWorkObjectives, openId: String, canChange: Boolean, enabled: Boolean, tag: String,
                          onToggle: (SelfWorkObjective) -> Unit, onObjectives: (org.json.JSONObject) -> Unit, onEdit: (SelfWorkObjective) -> Unit) {
    var staleOpen by rememberSaveable(tag) { mutableStateOf(false) }
    val row: @Composable (SelfWorkObjective) -> Unit = { item ->
        ObjectiveRow(item, item.id == openId, { onToggle(item) },
            actions = if (canChange) ({ ObjectiveActions(item, enabled, onCheck = { onObjectives(Kanban.toggleObjectiveParams(all, item)) },
                onEdit = { onEdit(item) }, onRemove = { onObjectives(Kanban.removeObjectiveParams(all, item)) }) }) else null)
    }
    val current = list.current
    if (current.isEmpty()) Text(if (tag.isBlank()) Kanban.objectivesEmpty(list) else "None of its own yet. The objectives above still apply.",
        Modifier.testTag("selfWorkObjectivesEmpty$tag"), style = MaterialTheme.typography.bodyMedium)
    current.forEach { row(it) }
    if (list.stale > 0) {
        Surface(onClick = { staleOpen = !staleOpen }, color = Color.Transparent, modifier = Modifier.fillMaxWidth().heightIn(min = 48.dp).testTag("selfWorkObjectivesStale$tag")
            .semantics { stateDescription = if (staleOpen) "Shown" else "Folded" }) {
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                Icon(if (staleOpen) ThreadIcons.ChevronDown else ThreadIcons.ChevronRight, null, Modifier.size(14.dp), tint = MaterialTheme.colorScheme.onSurfaceVariant)
                Text("Stale · ${list.stale}", style = MaterialTheme.typography.labelLarge, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
        }
        if (staleOpen) {
            Text("Done in earlier self-work sessions. They don't count toward this session's objectives.", style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant)
            list.staleItems.forEach { row(it) }
        }
    }
    (list.total - list.items.size).takeIf { it > 0 }?.let {
        Text("$it more on your computer.", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
    }
}

/**
 * One of Rem's projects inside Objectives: a folding section with its name, level of effort and threads now against its
 * share, and, open, a stepper for the level of effort and its own objectives. Taps on the stepper move the number at once
 * and go to the desktop when they stop.
 */
@Composable
private fun ProjectObjectives(project: SelfWorkProject, objectives: SelfWorkObjectives, openId: String, canChange: Boolean, canChangeEffort: Boolean, enabled: Boolean,
                              settingsRevision: Long, error: String?, onToggle: (SelfWorkObjective) -> Unit, onObjectives: (org.json.JSONObject) -> Unit,
                              onEffort: (String, Int) -> Unit, onEdit: (SelfWorkObjective) -> Unit, who: String = "Rem", onAdd: () -> Unit) {
    var open by rememberSaveable(project.projectId) { mutableStateOf(false) }
    var pending by remember(project.projectId) { mutableStateOf<Int?>(null) }
    LaunchedEffect(settingsRevision, error) { pending = null }
    LaunchedEffect(pending) {
        val chosen = pending ?: return@LaunchedEffect
        delay(600)
        if (chosen != project.effortPercent) onEffort(project.projectId, chosen)
    }
    val own = Kanban.projectObjectives(objectives, project.projectId)
    val shown = project.copy(effortPercent = pending ?: project.effortPercent)
    Surface(onClick = { open = !open }, color = Color.Transparent, modifier = Modifier.fillMaxWidth().heightIn(min = 56.dp).testTag("selfWorkProject:${project.projectId}")
        .semantics { stateDescription = if (open) "Shown" else "Folded" }) {
        Row(Modifier.padding(vertical = 6.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Icon(if (open) ThreadIcons.ChevronDown else ThreadIcons.ChevronRight, null, Modifier.size(14.dp), tint = MaterialTheme.colorScheme.onSurfaceVariant)
            Column(Modifier.weight(1f)) {
                Text(project.name, style = MaterialTheme.typography.bodyLarge, maxLines = 1, overflow = TextOverflow.Ellipsis)
                Text(Kanban.projectLine(shown), Modifier.testTag("selfWorkProjectLine"), style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            Kanban.objectivesCount(own).takeIf { it.isNotBlank() }?.let {
                Text(it, style = MaterialTheme.typography.labelLarge.copy(fontFamily = FontFamily.Monospace), color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
        }
    }
    if (!open) return
    Column(Modifier.padding(start = 20.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
        // Rem's only project holds 100%, the one level of effort the desktop takes for it, so it gets no − and +.
        if (canChangeEffort) StepRow("Level of effort", "Its share of self-work's threads. The other projects share the rest.", "${shown.effortPercent}%",
            "selfWorkEffort", "Lower ${project.name}'s level of effort", "Raise ${project.name}'s level of effort",
            enabled && shown.effortPercent > 0, enabled && shown.effortPercent < Kanban.EFFORT_MAX,
            { pending = (shown.effortPercent - Kanban.EFFORT_STEP).coerceAtLeast(0) },
            { pending = (shown.effortPercent + Kanban.EFFORT_STEP).coerceAtMost(Kanban.EFFORT_MAX) })
        ObjectiveList(own, objectives, openId, canChange, enabled, project.projectId, onToggle, onObjectives, onEdit)
        if (canChange) AddObjectiveButton("Add objective for ${project.name}", "selfWorkObjectiveAdd:${project.projectId}", enabled, onAdd)
        if (canChange && objectives.askable) AskRemRow(project, objectives.asking[project.projectId], enabled, error, onObjectives, who)
    }
}

/**
 * Ask Rem for one project: the desktop has Rem read it and add three to five broad, open-ended objectives. How it goes comes
 * back in the objectives view, so an ask started on the computer or the CLI shows here too. [who] names an added Rem whose
 * own objectives these are, such as "Ask Hamtaro".
 */
@Composable
private fun AskRemRow(project: SelfWorkProject, ask: ObjectiveAsk?, enabled: Boolean, error: String?, onObjectives: (org.json.JSONObject) -> Unit,
                      who: String = "Rem") {
    var sending by remember(project.projectId) { mutableStateOf(false) }
    // The desktop answered: its view (or the error under the card) now says how it stands.
    LaunchedEffect(ask, error) { sending = false }
    val line = Kanban.askLine(ask, sending)
    TextButton(onClick = { sending = true; onObjectives(Kanban.askObjectivesParams(project.projectId)) }, enabled = enabled && !line.busy,
        modifier = Modifier.heightIn(min = 48.dp).testTag("selfWorkObjectiveAsk:${project.projectId}")
            .semantics { contentDescription = "Ask $who for ${project.name} objectives. ${Kanban.ASK_REM_HINT}" }) {
        if (line.busy) CircularProgressIndicator(Modifier.size(16.dp), strokeWidth = 2.dp) else Icon(ThreadIcons.Sparkles, null, Modifier.size(16.dp))
        Spacer(Modifier.width(6.dp))
        Text(if (line.busy) "Asking $who…" else "Ask $who")
    }
    if (line.text.isNotBlank()) {
        Text(line.text, Modifier.testTag("selfWorkObjectiveAskLine:${project.projectId}").semantics { liveRegion = LiveRegionMode.Polite },
            style = MaterialTheme.typography.bodySmall,
            color = if (line.error) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurfaceVariant)
    }
}

@Composable
private fun AddObjectiveButton(label: String, tag: String, enabled: Boolean, onClick: () -> Unit) {
    TextButton(onClick = onClick, enabled = enabled, modifier = Modifier.heightIn(min = 48.dp).testTag(tag)) {
        Icon(ThreadIcons.Plus, null, Modifier.size(16.dp))
        Spacer(Modifier.width(6.dp))
        Text(label)
    }
}

/** Writes a new objective: the goal and an optional finish line. [project] names the project it is for, or null for a global one. */
@Composable
private fun AddObjectiveDialog(project: String?, onDismiss: () -> Unit, onAdd: (String, String) -> Unit) {
    var text by rememberSaveable { mutableStateOf("") }
    var doneWhen by rememberSaveable { mutableStateOf("") }
    AlertDialog(onDismissRequest = onDismiss, modifier = Modifier.testTag("selfWorkObjectiveForm"),
        title = { Text(project?.let { "Objective for $it" } ?: "Objective for every project") },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedTextField(text, { text = it.take(Kanban.OBJECTIVE_TEXT_MAX) }, Modifier.fillMaxWidth().testTag("selfWorkObjectiveText"),
                    label = { Text("Objective") }, placeholder = { Text("A goal for the whole session") })
                OutlinedTextField(doneWhen, { doneWhen = it.take(Kanban.OBJECTIVE_DONE_WHEN_MAX) }, Modifier.fillMaxWidth().testTag("selfWorkObjectiveDoneWhen"),
                    label = { Text("Done when (optional)") }, placeholder = { Text("Leave empty for open-ended") })
            }
        },
        confirmButton = { TextButton(onClick = { onAdd(text, doneWhen) }, enabled = text.isNotBlank(), modifier = Modifier.testTag("selfWorkObjectiveSave")) { Text("Add") } },
        dismissButton = { TextButton(onClick = onDismiss) { Text("Cancel") } })
}

/**
 * Changes an objective: its text, its finish line and, with [projects] (a desktop that can move objectives), where it applies:
 * every project or one of Rem's projects. [scope] is where it is now; [onSave] gets the scope chosen, or null without [projects].
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun EditObjectiveSheet(item: SelfWorkObjective, scope: String, projects: List<SelfWorkProject>, enabled: Boolean, onDismiss: () -> Unit,
                               onSave: (String, String, String?) -> Unit) {
    var text by rememberSaveable(item.id) { mutableStateOf(item.text) }
    var doneWhen by rememberSaveable(item.id) { mutableStateOf(item.doneWhen) }
    var appliesTo by rememberSaveable(item.id) { mutableStateOf(scope) }
    ModalBottomSheet(onDismissRequest = onDismiss, modifier = Modifier.testTag("selfWorkObjectiveEdit")) {
        Column(Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(horizontal = 20.dp).padding(bottom = 24.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text("Edit objective", style = MaterialTheme.typography.titleMedium, modifier = Modifier.semantics { heading() })
            OutlinedTextField(text, { text = it.take(Kanban.OBJECTIVE_TEXT_MAX) }, Modifier.fillMaxWidth().testTag("selfWorkObjectiveEditText"),
                label = { Text("Objective") })
            OutlinedTextField(doneWhen, { doneWhen = it.take(Kanban.OBJECTIVE_DONE_WHEN_MAX) }, Modifier.fillMaxWidth().testTag("selfWorkObjectiveEditDoneWhen"),
                label = { Text("Done when (optional)") }, placeholder = { Text("Leave empty for open-ended") })
            if (projects.isNotEmpty()) {
                Text("Applies to", style = MaterialTheme.typography.labelLarge, modifier = Modifier.padding(top = 4.dp).semantics { heading() })
                (listOf(Kanban.EVERY_PROJECT to "Every project") + projects.map { it.projectId to it.name }).forEach { (value, name) ->
                    val chosen = value == appliesTo
                    Surface(onClick = { appliesTo = value }, color = Color.Transparent,
                        modifier = Modifier.fillMaxWidth().heightIn(min = 48.dp).testTag("selfWorkObjectiveAppliesTo:$value")
                            .semantics { selected = chosen }) {
                        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                            Text(name, Modifier.weight(1f), style = MaterialTheme.typography.bodyLarge, maxLines = 1, overflow = TextOverflow.Ellipsis)
                            if (chosen) Icon(Icons.Default.Check, "Selected", tint = MaterialTheme.colorScheme.primary)
                        }
                    }
                }
            }
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp, Alignment.End)) {
                TextButton(onClick = onDismiss, modifier = Modifier.heightIn(min = 48.dp)) { Text("Cancel") }
                Button(onClick = { onSave(text, doneWhen, appliesTo.takeIf { projects.isNotEmpty() }) }, enabled = enabled && text.isNotBlank(),
                    modifier = Modifier.heightIn(min = 48.dp).testTag("selfWorkObjectiveEditSave")) { Text("Save") }
            }
        }
    }
}

/** Check off or reopen, edit, and remove, under an open objective's details. Removing asks first. */
@Composable
private fun ObjectiveActions(item: SelfWorkObjective, enabled: Boolean, onCheck: () -> Unit, onEdit: () -> Unit, onRemove: () -> Unit) {
    var confirming by remember(item.id) { mutableStateOf(false) }
    Row(Modifier.padding(start = 20.dp), horizontalArrangement = Arrangement.spacedBy(4.dp)) {
        TextButton(onClick = onCheck, enabled = enabled, modifier = Modifier.heightIn(min = 48.dp).testTag("selfWorkObjectiveCheck")) {
            Text(if (item.done) "Reopen" else "Check off")
        }
        TextButton(onClick = onEdit, enabled = enabled, modifier = Modifier.heightIn(min = 48.dp).testTag("selfWorkObjectiveEditOpen")) { Text("Edit") }
        TextButton(onClick = { confirming = true }, enabled = enabled, modifier = Modifier.heightIn(min = 48.dp).testTag("selfWorkObjectiveRemove")) { Text("Remove") }
    }
    if (confirming) AlertDialog(onDismissRequest = { confirming = false }, title = { Text("Remove this objective?") }, text = { Text(item.text) },
        confirmButton = { TextButton(onClick = { confirming = false; onRemove() }, modifier = Modifier.testTag("selfWorkObjectiveRemoveConfirm")) { Text("Remove") } },
        dismissButton = { TextButton(onClick = { confirming = false }) { Text("Keep") } })
}

/** One objective: its text and whether it's done; while [open], its finish line, who checked it off and the evidence, then [actions]. Tapping calls [onToggle]. */
@Composable
private fun ObjectiveRow(item: SelfWorkObjective, open: Boolean, onToggle: () -> Unit, actions: (@Composable () -> Unit)? = null) {
    val state = if (item.done) "Done" else "Open"
    val done = toneColors(PillTone.DONE).first
    Surface(onClick = onToggle, color = Color.Transparent, modifier = Modifier.fillMaxWidth().heightIn(min = 48.dp).testTag("selfWorkObjective")
        .semantics { stateDescription = state }) {
        Column(Modifier.padding(vertical = 6.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
            Row(verticalAlignment = Alignment.Top, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                Icon(if (item.done) ThreadIcons.Succeeded else ThreadIcons.CircleDashed, null, Modifier.padding(top = 1.dp).size(18.dp),
                    tint = if (item.done && !item.stale) done else MaterialTheme.colorScheme.onSurfaceVariant)
                Text(item.text, Modifier.weight(1f), style = MaterialTheme.typography.bodyMedium,
                    color = if (item.done) MaterialTheme.colorScheme.onSurfaceVariant else MaterialTheme.colorScheme.onSurface)
                Text(state, Modifier.padding(top = 2.dp), style = MaterialTheme.typography.labelSmall,
                    color = if (item.done && !item.stale) done else MaterialTheme.colorScheme.onSurfaceVariant)
                Icon(if (open) ThreadIcons.ChevronUp else ThreadIcons.ChevronDown, null, Modifier.padding(top = 3.dp).size(14.dp), tint = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            if (open) Text(Kanban.objectiveDetails(item), Modifier.padding(start = 28.dp).testTag("selfWorkObjectiveDetails"), style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
    }
    if (open) actions?.invoke()
}

/** The line about Rem's projects and whether it needs attention. The count is the desktop's; names come from the board if it's loaded. Null on an older desktop. */
private fun selfWorkBoundary(view: SelfWorkView, board: KanbanBoard?): Pair<String, Boolean>? {
    val count = view.state.assignedProjects ?: return null
    if (count == 0) return "No projects yet, so Rem won't work by itself. Tap to choose some." to true
    val rem = board?.let { Kanban.person(it, Kanban.REM) }
    val names = rem?.let { Kanban.projectNames(board, it.copy(projects = it.projects - it.unavailable.toSet())) }.orEmpty()
    val where = if (names.size == count) names.joinToString(", ") else "$count ${if (count == 1) "project" else "projects"}"
    val outside = view.state.outsideProjects.takeIf { it > 0 }?.let { " $it ${if (it == 1) "ticket waits" else "tickets wait"} outside them." }.orEmpty()
    return where + outside to false
}

/** When self-work stops: the condition and latest time, Rem's last check, and Edit or Clear; or how the last stop went. */
@Composable
private fun StopGroup(stop: SelfWorkStop, selfWorkOn: Boolean, enabled: Boolean, onEdit: () -> Unit, onClear: () -> Unit) {
    if (!stop.active && !selfWorkOn && stop.last == null) return
    SettingsGroup("When to stop") {
        if (stop.active) {
            Column(Modifier.fillMaxWidth().testTag("selfWorkStop"), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                Text(stop.label, style = MaterialTheme.typography.bodyMedium)
                Kanban.stopJudgmentLine(stop)?.let {
                    Text(it, Modifier.testTag("selfWorkStopJudgment").semantics { liveRegion = LiveRegionMode.Polite },
                        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
            }
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedButton(onClick = onEdit, enabled = enabled, modifier = Modifier.testTag("selfWorkStopEdit")) { Text("Edit") }
                TextButton(onClick = onClear, enabled = enabled, modifier = Modifier.testTag("selfWorkStopClear")) { Text("Clear") }
            }
        } else {
            stop.last?.let {
                Text(Kanban.lastStopLine(it), Modifier.testTag("selfWorkLastStop"), style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            if (selfWorkOn) {
                Text("Stop self-work when something is done, or by a time at the latest.", style = MaterialTheme.typography.bodySmall)
                OutlinedButton(onClick = onEdit, enabled = enabled, modifier = Modifier.testTag("selfWorkStopAdd")) { Text("Set when to stop") }
            }
        }
    }
}

/** Edits the stop condition and the latest time; Save sends `selfwork.stop` params. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun StopEditor(initial: SelfWorkStop, stop: SelfWorkStop?, enabled: Boolean, onDismiss: () -> Unit,
                       onSave: suspend (org.json.JSONObject) -> String?) {
    val scope = rememberCoroutineScope()
    var base by remember { mutableStateOf(initial) }
    var condition by remember { mutableStateOf(if (initial.active) initial.condition else "") }
    var time by remember { mutableStateOf("") }
    var day by remember { mutableStateOf("") }
    var saving by remember { mutableStateOf(false) }
    var failure by remember { mutableStateOf<String?>(null) }
    val changed = stop != null && stop.revision != base.revision
    val badTime = time.isNotBlank() && !Kanban.validClock(time)
    val keepsTime = base.active && base.noLaterThan.isNotBlank() && time.isBlank()
    AlertDialog(onDismissRequest = { if (!saving) onDismiss() }, modifier = Modifier.testTag("selfWorkStopEditor"),
        title = { Text("When to stop self-work") },
        text = {
            val scroll = rememberScrollState()
            val focus = LocalFocusManager.current
            LaunchedEffect(changed, failure) {
                if (changed || failure != null) {
                    focus.clearFocus()
                    scroll.scrollTo(0)
                }
            }
            Column(Modifier.verticalScroll(scroll), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                failure?.let { Text(it, Modifier.semantics { liveRegion = LiveRegionMode.Polite },
                    color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodyMedium) }
                if (changed && stop != null) {
                    Surface(color = MaterialTheme.colorScheme.surfaceVariant, shape = MaterialTheme.shapes.medium) {
                        Column(Modifier.padding(12.dp).semantics { liveRegion = LiveRegionMode.Polite },
                            verticalArrangement = Arrangement.spacedBy(4.dp)) {
                            Text("The saved stop changed", style = MaterialTheme.typography.titleSmall)
                            Text(if (stop.active) stop.label else "No stop is set.", style = MaterialTheme.typography.bodyMedium)
                            Text("Update your draft to keep your edits and use the new values for untouched fields.", style = MaterialTheme.typography.bodySmall)
                            OutlinedButton(onClick = {
                                if (condition.trim() == (if (base.active) base.condition else "")) condition = if (stop.active) stop.condition else ""
                                base = stop
                                failure = null
                            }, enabled = !saving, modifier = Modifier.testTag("selfWorkStopUpdate")) { Text("Update draft") }
                        }
                    }
                }
                OutlinedTextField(condition, { condition = it.take(Kanban.MAX_STOP_CONDITION) }, Modifier.fillMaxWidth().testTag("selfWorkStopCondition"),
                    enabled = !saving, label = { Text("Stop when") }, placeholder = { Text("REM-205 to REM-212 are done") }, minLines = 2, maxLines = 5,
                    supportingText = { Text("In your words. Rem checks it after each self-work task finishes.") })
                OutlinedTextField(time, { time = it.take(5) }, Modifier.fillMaxWidth().testTag("selfWorkStopTime"),
                    enabled = !saving, label = { Text("No later than (24-hour HH:MM)") }, singleLine = true, isError = badTime,
                    placeholder = { Text("00:00") },
                    supportingText = { Text(when {
                        badTime -> "Use a 24-hour time such as 23:30."
                        keepsTime -> "This draft keeps ${base.noLaterThanLabel}."
                        else -> "Optional. In your computer's time zone."
                    }) })
                FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    listOf("" to "Next", "today" to "Today", "tomorrow" to "Tomorrow").forEach { (value, text) ->
                        FilterChip(selected = day == value, onClick = { day = value }, enabled = !saving, label = { Text(text) },
                            modifier = Modifier.testTag("selfWorkStopDay:${value.ifBlank { "next" }}"))
                    }
                }
            }
        },
        confirmButton = {
            TextButton(onClick = {
                val params = Kanban.stopParams(base, condition, time, day)
                saving = true
                failure = null
                scope.launch {
                    failure = onSave(params)
                    saving = false
                    if (failure == null) onDismiss()
                }
            }, enabled = enabled && !saving && stop != null && !changed && !badTime && (condition.isNotBlank() || time.isNotBlank() || keepsTime),
                modifier = Modifier.testTag("selfWorkStopSave")) { Text(if (saving) "Saving…" else "Save") }
        },
        dismissButton = { TextButton(onClick = onDismiss, enabled = !saving) { Text("Cancel") } })
}

/** A window's button, End now or Cancel, and what it does in the desktop's words. */
private data class WindowAction(val label: String, val hint: String)

/** One timed window: its label as the desktop formats it, then when it ends and what the switch does after, and [action] beside them. */
@Composable
private fun WindowRow(heading: String, window: SelfWorkWindow, idleMinutes: Int, tag: String, action: WindowAction? = null, enabled: Boolean = false,
                      onAction: () -> Unit = {}) {
    Row(Modifier.fillMaxWidth().heightIn(min = 48.dp).padding(vertical = 6.dp).testTag(tag), verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
            Text(heading, style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
            Text(window.label.ifBlank { "Self-work window" }, style = MaterialTheme.typography.bodyMedium)
            Kanban.windowDetail(window, idleMinutes).takeIf { it.isNotBlank() }?.let {
                Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
        }
        action?.let {
            // Screen readers hear what it does, as the desktop shows it on hover.
            OutlinedButton(onClick = onAction, enabled = enabled, modifier = Modifier.heightIn(min = 48.dp).testTag("${tag}Cancel")
                .semantics { contentDescription = "${it.label}. ${it.hint}" }) { Text(it.label, maxLines = 1) }
        }
    }
}

@Composable
private fun SwitchRow(title: String, detail: String, checked: Boolean, enabled: Boolean, tag: String, onChange: (Boolean) -> Unit) {
    Row(Modifier.fillMaxWidth().heightIn(min = 56.dp).toggleable(value = checked, enabled = enabled, role = Role.Switch, onValueChange = onChange).testTag(tag), verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(12.dp)) {
        Column(Modifier.weight(1f)) {
            Text(title, style = MaterialTheme.typography.bodyLarge)
            Text(detail, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        Switch(checked, null, enabled = enabled)
    }
}

/** A report entry's state as a run glyph and words: what happened to the ticket, not a run that is still going. */
internal fun reportStatus(state: String): Pair<String, RemTaskStatus.RunInfo> = when (state) {
    "done" -> "succeeded" to RemTaskStatus.RunInfo("Done", RemTaskStatus.Tone.SUCCESS, active = false, spinning = false)
    "researched" -> "succeeded" to RemTaskStatus.RunInfo("Researched", RemTaskStatus.Tone.SUCCESS, active = false, spinning = false)
    "ranked" -> "succeeded" to RemTaskStatus.RunInfo("Ranked", RemTaskStatus.Tone.SUCCESS, active = false, spinning = false)
    "unblocked" -> "queued" to RemTaskStatus.RunInfo("Picked back up", RemTaskStatus.Tone.ACTIVE, active = false, spinning = false)
    "still_blocked" -> "blocked" to RemTaskStatus.RunInfo("Still needs you", RemTaskStatus.Tone.ATTENTION, active = false, spinning = false)
    else -> state to RemTaskStatus.run(state)
}

@Composable
private fun ReportRow(title: String, detail: String, onClick: (() -> Unit)?, state: String = "", summary: String = "") {
    val content: @Composable () -> Unit = {
        Column(Modifier.fillMaxWidth().heightIn(min = 48.dp).padding(vertical = 6.dp), verticalArrangement = Arrangement.spacedBy(2.dp)) {
            Text(title, style = MaterialTheme.typography.bodyMedium, maxLines = 2, overflow = TextOverflow.Ellipsis)
            if (state.isNotBlank() || detail.isNotBlank()) Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                if (state.isNotBlank()) {
                    val (glyph, info) = reportStatus(state)
                    val color = toneColor(info.tone)
                    StatusIcon(runGlyph(glyph), color, spinning = info.spinning, size = 14.dp)
                    Text(info.label, style = MaterialTheme.typography.labelMedium, color = if (info.tone == RemTaskStatus.Tone.NEUTRAL) MaterialTheme.colorScheme.onSurface else color)
                }
                if (detail.isNotBlank()) Text(detail, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 4, overflow = TextOverflow.Ellipsis)
            }
            if (summary.isNotBlank()) Text(summary, style = MaterialTheme.typography.bodySmall, maxLines = 3, overflow = TextOverflow.Ellipsis)
        }
    }
    if (onClick != null) Surface(onClick = onClick, color = Color.Transparent, modifier = Modifier.fillMaxWidth().testTag("selfWorkReportRow")) { content() } else content()
}

/** On Rem's chat: what self-work did while you were away, until you open it or dismiss it. */
@RequiresApi(29)
@Composable
internal fun SelfWorkBanner(client: LiveClient, onOpen: () -> Unit) {
    val view = client.desktopViews[Kanban.SELF_WORK] as? SelfWorkView ?: return
    val headline = Kanban.reportHeadline(view.report)
    val working = view.state.mode == "working"
    if (headline.isBlank() && !working) return
    val (ink, fill) = toneColors(if (headline.isNotBlank()) PillTone.ACCENT else PillTone.RUN)
    Surface(onClick = onOpen, color = fill, modifier = Modifier.fillMaxWidth().testTag("selfWorkBanner")) {
        Row(Modifier.padding(start = 16.dp, end = 8.dp, top = 6.dp, bottom = 6.dp).heightIn(min = 40.dp), verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f)) {
                Text(if (headline.isNotBlank()) "While you were away" else "Rem's self-work", style = MaterialTheme.typography.labelMedium, color = ink)
                Text(headline.ifBlank { Kanban.status(view) }, style = MaterialTheme.typography.bodySmall, color = ink, maxLines = 2, overflow = TextOverflow.Ellipsis)
            }
            view.report?.takeIf { headline.isNotBlank() }?.let { report ->
                TextButton(onClick = { client.desktopAction(Kanban.SEEN, Kanban.seenParams(report)) }, enabled = client.connected,
                    colors = ButtonDefaults.textButtonColors(contentColor = ink), modifier = Modifier.testTag("selfWorkDismiss")) { Text("Dismiss") }
            }
        }
    }
}

// People -------------------------------------------------------------------------------------------------------------

/** Who's on the board, like the members list of a ticket tool: a picture, a name, what they do and the projects they're on. */
@RequiresApi(29)
@Composable
private fun PeopleTab(client: LiveClient, board: KanbanBoard, onPerson: (String) -> Unit) {
    if (client.kanbanParticipants == false || !board.participantsKnown) {
        Column(Modifier.padding(20.dp).testTag("kanbanPeopleUnsupported"), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Note(Kanban.UPDATE_PARTICIPANTS)
            TextButton(onClick = client::checkDesktopFeatures, modifier = Modifier.heightIn(min = 48.dp)) { Text("Check again") }
        }
        return
    }
    var query by rememberSaveable { mutableStateOf("") }
    val people = remember(board) { Kanban.people(board) }
    val shown = remember(people, query) { people.filter { Kanban.matchesPerson(it, query) } }
    LazyColumn(Modifier.fillMaxSize().testTag("kanbanPeople"), contentPadding = PaddingValues(16.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
        item { Note("Everyone works only in their own projects when they work by themselves. Tap someone to change theirs.") }
        if (people.size > 8) item {
            OutlinedTextField(query, { query = it.take(80) }, Modifier.fillMaxWidth().testTag("kanbanPeopleSearch"), label = { Text("Find someone") }, singleLine = true)
        }
        if (people.isEmpty()) item { Note("Nobody's on the board yet.") }
        else if (shown.isEmpty()) item { Note("Nobody matches that.") }
        items(shown, key = { "person:" + it.id }) { p -> PersonRow(board, p) { onPerson(p.id) } }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun PersonRow(board: KanbanBoard, person: KanbanParticipant, onOpen: () -> Unit) {
    val projects = remember(board, person) { Kanban.projectNames(board, person) }
    val open = remember(board, person) { Kanban.openTicketsOf(board, person).size }
    val shape = RoundedCornerShape(10.dp)
    Surface(onClick = onOpen, shape = shape, color = MaterialTheme.colorScheme.surface, modifier = Modifier.fillMaxWidth().heightIn(min = 72.dp)
        .border(1.dp, MaterialTheme.colorScheme.outlineVariant, shape).testTag("kanbanPerson")) {
        Row(Modifier.padding(12.dp), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            PersonAvatar(listOf(person), person.name, person.id, 40.dp)
            Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    Text(person.name.ifBlank { "Unnamed" }, Modifier.weight(1f, fill = false), style = MaterialTheme.typography.titleSmall, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    if (person.paused) Pill("Held", PillTone.WAIT)
                }
                if (person.title.isNotBlank()) Text(person.title, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1, overflow = TextOverflow.Ellipsis)
                if (projects.isNotEmpty()) FlowRow(horizontalArrangement = Arrangement.spacedBy(4.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    projects.take(3).forEach { Pill(it, PillTone.ACCENT, Modifier.widthIn(max = 140.dp)) }
                    if (projects.size > 3) Pill("+${projects.size - 3}", PillTone.IDLE)
                }
                Kanban.boundaryText(person).takeIf { it.isNotBlank() }?.let {
                    Text(it, style = MaterialTheme.typography.bodySmall, color = if (projects.isEmpty() && person.hiddenProjects == 0) toneColors(PillTone.WAIT).first else MaterialTheme.colorScheme.onSurfaceVariant)
                }
            }
            if (open > 0) Text("$open", Modifier.semantics { contentDescription = "$open open tickets" }, style = MaterialTheme.typography.labelLarge.copy(fontFamily = FontFamily.Monospace), color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
    }
}

/** One person: who they are, the projects they can work in, and the tickets they hold. Changes go when Save is tapped. */
@RequiresApi(29)
@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun ColumnScope.KanbanPersonPage(client: LiveClient, board: KanbanBoard?, id: String, busy: Boolean, onTicket: (String) -> Unit, onBoard: (KanbanParticipant) -> Unit, onBack: () -> Unit) {
    val person = board?.let { Kanban.person(it, id) }
    // What the user has ticked, and the revision that editing began from. Nothing is kept while they match the desktop.
    var edit by rememberSaveable(id) { mutableStateOf<List<String>?>(null) }
    var base by rememberSaveable(id) { mutableStateOf<Long?>(null) }
    LaunchedEffect(person?.revision, person?.projects) { if (person != null && edit != null && Kanban.sameProjects(edit!!, person.projects)) { edit = null; base = null } }
    val selected = edit ?: person?.projects.orEmpty()
    val canSave = person != null && edit != null && !busy && client.kanbanParticipants == true
    Row(Modifier.fillMaxWidth().padding(start = 4.dp, end = 8.dp, top = 4.dp), verticalAlignment = Alignment.CenterVertically) {
        IconButton(onClick = onBack) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "Back") }
        Text(person?.name ?: "Person", Modifier.weight(1f).semantics { heading() }, style = MaterialTheme.typography.titleMedium, maxLines = 1, overflow = TextOverflow.Ellipsis)
        Button(onClick = { if (person != null) client.desktopAction(Kanban.PARTICIPANT, Kanban.participantParams(person, selected, base ?: person.revision)) }, enabled = canSave,
            modifier = Modifier.testTag("kanbanPersonSave")) { Text("Save") }
    }
    KanbanStateStrip(client, Kanban.BOARD, board != null)
    Box(Modifier.weight(1f)) {
        DesktopGate(client, Kanban.BOARD, "Loading this person…") {
            if (board == null || person == null) Note("This person is no longer on the board.", Modifier.padding(20.dp))
            else Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(16.dp).testTag("kanbanPersonPage"), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                    PersonAvatar(listOf(person), person.name, person.id, 56.dp)
                    Column(Modifier.weight(1f)) {
                        Text(person.title.ifBlank { "Coordinator" }, style = MaterialTheme.typography.bodyMedium)
                    }
                    if (person.paused) Pill("Held", PillTone.WAIT)
                }
                val openCount = Kanban.openTicketsOf(board, person).size
                FactGrid(listOf(
                    Fact(ThreadIcons.Folder, "Projects", "${person.projects.size + person.hiddenProjects}", if (person.projects.isEmpty() && person.hiddenProjects == 0) PillTone.WAIT else PillTone.ACCENT),
                    Fact(ThreadIcons.Kanban, "Open tickets", "$openCount", if (openCount > 0) PillTone.RUN else null),
                ), Modifier.testTag("kanbanPersonFacts"))
                SectionTitle("Projects")
                InfoChip("How projects limit work", "During self-work, ${person.name.ifBlank { "Rem" }} takes tickets and researches only in these projects. Tickets you start yourself still run.",
                    tag = "kanbanPersonProjectsInfo")
                if (base != null && base != person.revision) Surface(color = MaterialTheme.colorScheme.surfaceVariant, shape = RoundedCornerShape(10.dp), modifier = Modifier.fillMaxWidth().testTag("kanbanPersonStale")) {
                    Column(Modifier.padding(12.dp)) {
                        Text("These projects changed on your computer while you were editing.", style = MaterialTheme.typography.bodySmall)
                        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            TextButton(onClick = { edit = null; base = null }, modifier = Modifier.heightIn(min = 48.dp).testTag("kanbanPersonReload")) { Text("Use theirs") }
                            TextButton(onClick = { base = person.revision }, modifier = Modifier.heightIn(min = 48.dp).testTag("kanbanPersonKeep")) { Text("Keep mine") }
                        }
                    }
                }
                val choices = Kanban.projectChoices(board, person)
                if (choices.isEmpty()) Note("No projects are open in Raticode on your computer.")
                choices.forEach { project ->
                    val checked = project.id in selected
                    val available = Kanban.canAdd(person, project)
                    Row(Modifier.fillMaxWidth().heightIn(min = 56.dp).toggleable(value = checked, enabled = !busy && (available || checked), role = Role.Checkbox, onValueChange = {
                        val next = Kanban.toggled(selected, project.id)
                        if (Kanban.sameProjects(next, person.projects)) { edit = null; base = null }
                        else { if (edit == null) base = person.revision; edit = next }
                    }).testTag("kanbanPersonProject-${project.id}"), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                        Checkbox(checked, null, enabled = !busy && (available || checked))
                        Column(Modifier.weight(1f)) {
                            Text(project.name, style = MaterialTheme.typography.bodyLarge, maxLines = 2, overflow = TextOverflow.Ellipsis)
                            val detail = when { !available -> if (project.available) "Can only be removed" else "Not open on your computer"; else -> "" }
                            if (detail.isNotBlank()) Text(detail, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        }
                    }
                }
                if (person.hiddenProjects > 0) Callout("Also assigned to ${person.hiddenProjects} ${if (person.hiddenProjects == 1) "project" else "projects"} this phone can't see. Saving here leaves ${if (person.hiddenProjects == 1) "it" else "them"} as they are.", PillTone.IDLE, icon = ThreadIcons.Eye)
                if (edit != null) Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    TextButton(onClick = { edit = null; base = null }, modifier = Modifier.heightIn(min = 48.dp).testTag("kanbanPersonDiscard")) { Text("Discard changes") }
                    if (selected.isEmpty() && person.hiddenProjects == 0) Text("With no projects, this person does no self-work.", Modifier.weight(1f).align(Alignment.CenterVertically), style = MaterialTheme.typography.bodySmall, color = toneColors(PillTone.WAIT).first)
                }
                val tickets = Kanban.openTicketsOf(board, person)
                SectionTitle("Open tickets · ${tickets.size}") {
                    if (tickets.isNotEmpty()) TextButton(onClick = { onBoard(person) }, modifier = Modifier.heightIn(min = 48.dp).testTag("kanbanPersonBoard")) { Text("On the board") }
                }
                if (tickets.isEmpty()) Note("Nothing open right now.")
                tickets.take(20).forEach { t -> KanbanCard(t, onOpen = { onTicket(t.uid) }, people = board.participants) }
                if (tickets.size > 20) Note("And ${tickets.size - 20} more on the board.")
            }
        }
    }
}

/** A setting stepped with − and + buttons, its value between them, as the thread limit and daily cap rows are. */
@Composable
private fun StepRow(title: String, detail: String, value: String, tag: String, lessLabel: String, moreLabel: String,
                    canLess: Boolean, canMore: Boolean, onLess: () -> Unit, onMore: () -> Unit) {
    Row(Modifier.fillMaxWidth().heightIn(min = 56.dp).testTag(tag), verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) {
            Text(title, style = MaterialTheme.typography.bodyLarge)
            Text(detail, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        FilledTonalIconButton(onClick = onLess, enabled = canLess,
            modifier = Modifier.size(48.dp).testTag("${tag}Less").semantics { contentDescription = lessLabel }) { Text("−", style = MaterialTheme.typography.titleLarge) }
        Text(value, Modifier.widthIn(min = 56.dp).testTag("${tag}Value").semantics { contentDescription = "$title $value" },
            style = MaterialTheme.typography.titleLarge.copy(fontFamily = FontFamily.Monospace), textAlign = TextAlign.Center)
        FilledTonalIconButton(onClick = onMore, enabled = canMore,
            modifier = Modifier.size(48.dp).testTag("${tag}More").semantics { contentDescription = moreLabel }) { Text("+", style = MaterialTheme.typography.titleLarge) }
    }
}

/** A participant's face: each of the user's Rems shows its own picture, as on the desktop; anyone else their initials. */
@Composable
private fun PersonAvatar(people: List<KanbanParticipant>, name: String, id: String, size: Dp) {
    val person = people.firstOrNull { it.id == id && it.kind == "rem" }
    if (person != null) RemPicture(person.person, size) else Avatar(name, id, size)
}
