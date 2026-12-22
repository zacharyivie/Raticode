package dev.raticode.mobile.ui

import androidx.activity.compose.BackHandler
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
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.Add
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.*
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import dev.raticode.mobile.live.Kanban
import dev.raticode.mobile.live.PhoneBoard
import dev.raticode.mobile.live.PhoneBoardStore
import dev.raticode.mobile.live.PhoneTicket
import kotlinx.coroutines.launch

private const val PHONE_NEW = "new"

/** The board's header line for [count] tickets on this phone. */
internal fun phoneBoardCount(count: Int) = if (count == 1) "On this phone · 1 ticket" else "On this phone · $count tickets"

private fun phoneTone(column: String) = when (column) { "running" -> PillTone.RUN; "done" -> PillTone.DONE; else -> PillTone.IDLE }

/**
 * The board before the phone is paired: the user's own tickets, kept on this phone, and a line saying the global board is
 * on the computer, with the way to pair. A ticket's page and the new-ticket form take the whole page.
 */
@Composable
internal fun PhoneBoardPage(onBack: (() -> Unit)?, onPair: () -> Unit) {
    val context = LocalContext.current
    LaunchedEffect(Unit) { PhoneBoardStore.load(context) }
    var open by rememberSaveable { mutableStateOf<String?>(null) }
    // The column on screen, kept while a ticket's page is open so closing it comes back to the same column.
    var column by rememberSaveable { mutableIntStateOf(0) }
    BackHandler(enabled = open != null) { open = null }
    Column(Modifier.fillMaxSize().testTag("phoneBoardPage")) {
        val shown = open
        if (shown != null) { PhoneTicketPage(shown, onCopy = null) { open = null }; return@Column }
        Header("Board", phoneBoardCount(PhoneBoardStore.tickets.size), onBack)
        Row(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 4.dp).testTag("phoneBoardPair"), verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Text("Rem's global board is on your computer. Pair this phone to see it here too.", Modifier.weight(1f),
                style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            TextButton(onClick = onPair) { Text("Pair") }
        }
        PhoneBoardContent(column, { column = it }, onOpen = { open = it })
    }
}

/** What [PhoneBoardContent]'s New ticket asks [PhoneTicketPage] to open. */
internal const val PHONE_NEW_TICKET = PHONE_NEW

/**
 * The new-ticket form for [PHONE_NEW_TICKET], else the page of the phone ticket [id]. [onCopy] is offered on a ticket's
 * page when the phone can add it to the computer's board and that ticket isn't [copying] already; null hides it. A ticket
 * deleted meanwhile closes the page.
 */
@Composable
internal fun ColumnScope.PhoneTicketPage(id: String, onCopy: ((PhoneTicket) -> Unit)?, copying: Set<String> = emptySet(), onDone: () -> Unit) {
    val context = LocalContext.current
    LaunchedEffect(Unit) { PhoneBoardStore.load(context) }
    if (id == PHONE_NEW) { PhoneTicketForm(null, onCopy = null, onDone); return }
    val ticket = PhoneBoardStore.tickets.firstOrNull { it.id == id }
    if (ticket == null) { LaunchedEffect(id) { onDone() }; return }
    PhoneTicketForm(ticket, onCopy.takeIf { ticket.id !in copying }, onDone)
}

/**
 * The tickets on this phone, one column at a time: [column] is the one on screen. [onOpen] opens a ticket's page by its
 * ID, or the new-ticket form with [PHONE_NEW_TICKET], through [PhoneTicketPage].
 */
@OptIn(ExperimentalFoundationApi::class)
@Composable
internal fun ColumnScope.PhoneBoardContent(column: Int, onColumn: (Int) -> Unit, onOpen: (String) -> Unit, copying: Set<String> = emptySet()) {
    val context = LocalContext.current
    LaunchedEffect(Unit) { PhoneBoardStore.load(context) }
    val tickets = PhoneBoardStore.tickets
    if (PhoneBoardStore.lost) Surface(color = MaterialTheme.colorScheme.errorContainer, modifier = Modifier.fillMaxWidth()) {
        Row(Modifier.padding(start = 16.dp, end = 4.dp), verticalAlignment = Alignment.CenterVertically) {
            Text("The board saved on this phone couldn't be opened, so a new one started.", Modifier.weight(1f),
                style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onErrorContainer)
            TextButton(onClick = PhoneBoardStore::dismissLost) { Text("Dismiss") }
        }
    }
    val pager = rememberPagerState(initialPage = column) { PhoneBoard.COLUMNS.size }
    LaunchedEffect(pager.currentPage) { onColumn(pager.currentPage) }
    val scope = rememberCoroutineScope()
    var moving by remember { mutableStateOf<PhoneTicket?>(null) }
    Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = 12.dp, vertical = 4.dp),
        horizontalArrangement = Arrangement.spacedBy(6.dp), verticalAlignment = Alignment.CenterVertically) {
        // A chip the height of the columns beside it, so the row lines up; in the accent colour with a plus, so it reads as
        // the page's action rather than another column.
        AssistChip(onClick = { onOpen(PHONE_NEW) }, label = { Text("New ticket") }, modifier = Modifier.testTag("phoneBoardNew"),
            leadingIcon = { Icon(Icons.Filled.Add, null, Modifier.size(AssistChipDefaults.IconSize)) },
            colors = AssistChipDefaults.assistChipColors(labelColor = MaterialTheme.colorScheme.primary, leadingIconContentColor = MaterialTheme.colorScheme.primary),
            border = AssistChipDefaults.assistChipBorder(true, borderColor = MaterialTheme.colorScheme.primary))
        PhoneBoard.COLUMNS.forEachIndexed { index, name ->
            FilterChip(pager.currentPage == index, { scope.launch { pager.animateScrollToPage(index) } },
                label = { Text("${PhoneBoard.label(name)} ${tickets.count { it.column == name }}") }, modifier = Modifier.testTag("phoneColumn-$name"),
                leadingIcon = { Box(Modifier.size(8.dp).clip(CircleShape).background(toneColors(phoneTone(name)).first)) })
        }
    }
    HorizontalPager(pager, Modifier.weight(1f).testTag("phoneBoard"), beyondViewportPageCount = 1) { page ->
        val name = PhoneBoard.COLUMNS[page]
        val cards = remember(tickets, name) { PhoneBoard.inColumn(tickets, name) }
        LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(start = 12.dp, end = 12.dp, top = 8.dp, bottom = 24.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp)) {
            if (cards.isEmpty()) item {
                Note(if (tickets.isEmpty()) "No tickets yet. Tap New ticket to plan something. Tickets here stay on this phone."
                    else "Nothing in ${PhoneBoard.label(name)}.", Modifier.padding(8.dp).testTag("phoneBoardEmpty"))
            }
            items(cards, key = { it.id }) { t -> PhoneTicketCard(t, t.id in copying, onOpen = { onOpen(t.id) }, onMove = { moving = t }) }
        }
    }
    Text("Long-press a ticket to move it.", Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 4.dp), style = MaterialTheme.typography.labelSmall,
        color = MaterialTheme.colorScheme.onSurfaceVariant)
    moving?.let { t -> PhoneMoveSheet(t, onMove = { to -> PhoneBoardStore.update(context) { PhoneBoard.move(it, t.id, to, System.currentTimeMillis()) } }) { moving = null } }
}

@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun PhoneTicketCard(ticket: PhoneTicket, copying: Boolean, onOpen: () -> Unit, onMove: () -> Unit) {
    val shape = RoundedCornerShape(10.dp)
    Surface(shape = shape, color = MaterialTheme.colorScheme.surface, modifier = Modifier.fillMaxWidth().heightIn(min = 64.dp)
        .border(1.dp, MaterialTheme.colorScheme.outlineVariant, shape).clip(shape)
        .combinedClickable(onClickLabel = "Open", onLongClickLabel = "Move", onLongClick = onMove, onClick = onOpen)
        .semantics { customActions = listOf(CustomAccessibilityAction("Move to another column") { onMove(); true }) }.testTag("phoneTicket")) {
        Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                Text(ticket.title, Modifier.weight(1f), style = MaterialTheme.typography.bodyMedium.copy(fontWeight = FontWeight.Medium),
                    maxLines = 3, overflow = TextOverflow.Ellipsis)
                if (ticket.priority in setOf("critical", "high")) Pill(Kanban.priorityLabel(ticket.priority), if (ticket.priority == "critical") PillTone.BAD else PillTone.WAIT)
            }
            if (ticket.description.isNotBlank()) Text(ticket.description, style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 2, overflow = TextOverflow.Ellipsis)
            // Copied only once the computer said it made the ticket; until it answers, the card says it's on its way.
            if (copying) Pill("Copying to your computer…", PillTone.WAIT, Modifier.testTag("phoneTicketCopying"))
            else if (ticket.copiedAt > 0) Pill("Copied to your computer", PillTone.IDLE, Modifier.testTag("phoneTicketCopied"))
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun PhoneMoveSheet(ticket: PhoneTicket, onMove: (String) -> Unit, onDone: () -> Unit) {
    ModalBottomSheet(onDismissRequest = onDone) {
        Column(Modifier.fillMaxWidth().padding(horizontal = 20.dp).padding(bottom = 24.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
            Text("Move ticket", style = MaterialTheme.typography.titleMedium, modifier = Modifier.semantics { heading() })
            Text(ticket.title, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 2, overflow = TextOverflow.Ellipsis)
            Spacer(Modifier.height(8.dp))
            PhoneBoard.COLUMNS.forEach { column ->
                val here = column == ticket.column
                Surface(onClick = { onMove(column); onDone() }, enabled = !here, color = Color.Transparent,
                    modifier = Modifier.fillMaxWidth().heightIn(min = 52.dp).testTag("phoneMove-$column")) {
                    Row(Modifier.padding(vertical = 8.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                        Box(Modifier.size(10.dp).clip(CircleShape).background(toneColors(phoneTone(column)).first))
                        Text(PhoneBoard.label(column) + if (here) " (here now)" else "", style = MaterialTheme.typography.bodyLarge)
                    }
                }
            }
        }
    }
}

/** The new-ticket form for [ticket] null, else the ticket's own page: edit, move, delete and, when offered, copy it to the computer. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun ColumnScope.PhoneTicketForm(ticket: PhoneTicket?, onCopy: ((PhoneTicket) -> Unit)?, onDone: () -> Unit) {
    val context = LocalContext.current
    var title by rememberSaveable(ticket?.id) { mutableStateOf(ticket?.title.orEmpty()) }
    var body by rememberSaveable(ticket?.id) { mutableStateOf(ticket?.description.orEmpty()) }
    var priority by rememberSaveable(ticket?.id) { mutableStateOf(ticket?.priority ?: "medium") }
    var column by rememberSaveable(ticket?.id) { mutableStateOf(ticket?.column ?: "backlog") }
    var deleting by remember { mutableStateOf(false) }
    val changed = ticket == null || title.trim() != ticket.title || body.trim() != ticket.description || priority != ticket.priority
    fun save() {
        val now = System.currentTimeMillis()
        if (ticket == null) PhoneBoardStore.update(context) { PhoneBoard.add(it, java.util.UUID.randomUUID().toString(), title, body, priority, column, now) }
        else PhoneBoardStore.update(context) { PhoneBoard.edit(it, ticket.id, title, body, priority, now) }
        onDone()
    }
    Row(Modifier.fillMaxWidth().padding(start = 4.dp, end = 8.dp, top = 4.dp), verticalAlignment = Alignment.CenterVertically) {
        IconButton(onClick = onDone) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "Back") }
        Text(if (ticket == null) "New ticket" else "Ticket on this phone", Modifier.weight(1f).semantics { heading() }, style = MaterialTheme.typography.titleMedium)
        Button(enabled = title.isNotBlank() && changed, modifier = Modifier.testTag("phoneTicketSave"), onClick = ::save) { Text(if (ticket == null) "Add" else "Save") }
    }
    Column(Modifier.weight(1f).verticalScroll(rememberScrollState()).padding(16.dp).testTag("phoneTicketForm"), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        OutlinedTextField(title, { title = it.take(Kanban.TITLE_MAX) }, Modifier.fillMaxWidth().testTag("phoneTicketTitle"), label = { Text("Title") }, singleLine = true)
        OutlinedTextField(body, { body = it.take(PhoneBoard.DESCRIPTION_MAX) }, Modifier.fillMaxWidth().testTag("phoneTicketBody"),
            label = { Text("Description (optional)") }, minLines = 3, maxLines = 8)
        Text("Priority", style = MaterialTheme.typography.titleSmall)
        FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            Kanban.PRIORITIES.forEach { (value, label) -> FilterChip(priority == value, { priority = value }, label = { Text(label) }) }
        }
        Text(if (ticket == null) "Starts in" else "Column", style = MaterialTheme.typography.titleSmall)
        FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            PhoneBoard.COLUMNS.forEach { value ->
                FilterChip(column == value, {
                    column = value
                    // A ticket's column changes at once, like a move from the board; a new one takes it when added.
                    if (ticket != null) PhoneBoardStore.update(context) { PhoneBoard.move(it, ticket.id, value, System.currentTimeMillis()) }
                }, label = { Text(PhoneBoard.label(value)) }, modifier = Modifier.testTag("phoneTicketColumn-$value"))
            }
        }
        Note("Kept on this phone only. Nothing here runs work or reaches your computer by itself.")
        if (ticket != null) {
            HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
            if (onCopy != null) {
                OutlinedButton(onClick = { onCopy(ticket) }, modifier = Modifier.fillMaxWidth().testTag("phoneTicketCopy")) { Text("Copy to your computer's board") }
                Text("You choose who it's for and its project first. It goes to ${PhoneBoard.label(PhoneBoard.copyColumn(ticket))} there, and this ticket stays here.",
                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            TextButton(onClick = { deleting = true }, colors = ButtonDefaults.textButtonColors(contentColor = MaterialTheme.colorScheme.error),
                modifier = Modifier.testTag("phoneTicketDelete")) { Text("Delete ticket") }
        }
    }
    if (deleting && ticket != null) AlertDialog(onDismissRequest = { deleting = false }, title = { Text("Delete this ticket?") },
        // Only a ticket that was copied has a copy on the computer to mention.
        text = { Text(if (ticket.copiedAt > 0) "It's removed from this phone. The copy on your computer's board stays." else "It's removed from this phone.") },
        confirmButton = { TextButton(onClick = { deleting = false; PhoneBoardStore.update(context) { PhoneBoard.remove(it, ticket.id) }; onDone() }) { Text("Delete") } },
        dismissButton = { TextButton(onClick = { deleting = false }) { Text("Keep") } })
}
