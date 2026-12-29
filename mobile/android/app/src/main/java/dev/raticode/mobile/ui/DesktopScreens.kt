package dev.raticode.mobile.ui

import dev.raticode.mobile.voice.VoiceSetup
import dev.raticode.mobile.voice.AssistantSupport
import androidx.activity.compose.BackHandler
import androidx.annotation.RequiresApi
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.saveable.rememberSaveableStateHolder
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.layout.layout
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import dev.raticode.mobile.live.*
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.withTimeoutOrNull
import org.json.JSONArray
import org.json.JSONObject
import java.time.OffsetDateTime
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.time.format.FormatStyle

/** Top-level pages for desktop features. The desktop carries out every action shown here. */

@Composable
internal fun Header(title: String, subtitle: String = "", onBack: (() -> Unit)? = null, backLabel: String = "Back",
                    actions: @Composable RowScope.() -> Unit = {}) {
    Row(Modifier.fillMaxWidth().padding(start = if (onBack == null) 20.dp else 8.dp, end = 8.dp, top = 8.dp, bottom = 4.dp),
        verticalAlignment = Alignment.CenterVertically) {
        if (onBack != null) IconButton(onClick = onBack) { Icon(Icons.AutoMirrored.Filled.ArrowBack, backLabel) }
        Column(Modifier.weight(1f)) {
            Text(title, style = MaterialTheme.typography.titleLarge, maxLines = 1, overflow = TextOverflow.Ellipsis,
                modifier = Modifier.semantics { heading() })
            if (subtitle.isNotBlank()) Text(subtitle, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
        actions()
    }
}

@Composable
internal fun Note(text: String, modifier: Modifier = Modifier) =
    Text(text, modifier, style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)

/**
 * Shows why a desktop screen is empty: offline, not allowed, failed or loading. A screen kept from an earlier session
 * ([SavedViews]) shows at once with a line saying when it came, until this session's answer replaces it; [savedNote]
 * false leaves that line to the screen.
 */
@RequiresApi(29)
@Composable
internal fun DesktopGate(client: LiveClient, key: String, loading: String, savedNote: Boolean = true, content: @Composable () -> Unit) {
    val error = client.desktopErrors[key]
    val loaded = client.desktopViews.containsKey(key)
    when {
        !client.connected && !loaded -> EmptyState("Not connected", "Connect to your desktop to continue.")
        !client.desktopControl -> EmptyState("Desktop control is off", DESKTOP_OFF)
        !loaded && error != null -> Column(Modifier.fillMaxWidth(), horizontalAlignment = Alignment.CenterHorizontally) {
            EmptyState("Couldn't load this", error); OutlinedButton(onClick = client::refreshDesktop) { Text("Try again") }
        }
        !loaded -> Column(Modifier.padding(20.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            LinearProgressIndicator(Modifier.fillMaxWidth()); Note(loading)
        }
        !savedNote || key !in SavedViews.KEYS -> content()
        else -> Column {
            client.savedViewAt[key]?.let { at ->
                SavedViewNote(SavedViews.note(at, System.currentTimeMillis(), client.connected, error, use24Hour = use24HourClock()))
            }
            // Keep the form at one call site when the first live reply removes the saved copy's note.
            Box { content() }
        }
    }
}

/** The line over a screen showing the copy kept from an earlier session, or the last it saw offline. */
@Composable
internal fun SavedViewNote(text: String, tag: String = "savedViewNote") {
    Surface(color = MaterialTheme.colorScheme.surfaceVariant, modifier = Modifier.fillMaxWidth().testTag(tag)) {
        Text(text, Modifier.padding(horizontal = 16.dp, vertical = 8.dp).semantics { liveRegion = LiveRegionMode.Polite },
            style = MaterialTheme.typography.bodySmall)
    }
}

internal fun whenText(value: String, past: Boolean = false): String {
    val time = runCatching { OffsetDateTime.parse(value) }.getOrNull() ?: return value
    val minutes = java.time.Duration.between(java.time.Instant.now(), time.toInstant()).toMinutes()
    return when {
        past && minutes > -1 -> "just now"
        past && minutes > -60 -> "${-minutes} min ago"
        !past && minutes in 0..59 -> "in $minutes min"
        else -> time.atZoneSameInstant(ZoneId.systemDefault()).format(DateTimeFormatter.ofLocalizedDateTime(FormatStyle.MEDIUM, FormatStyle.SHORT))
    }
}

/** Matches the desktop's task status line. */
internal fun remActivity(task: RemTask, use24Hour: Boolean = false): String = RemTaskStatus.activity(task, RemTaskStatus.formatter(use24Hour)).label

/** Why a finished one-time task is missing from the task list, and when the desktop removes it if it says. */
internal fun cleanupText(cleanupAt: String): String {
    val base = "This one-time task finished, so it's no longer in the task list. The chat keeps its link."
    if (cleanupAt.isBlank()) return base
    val time = whenText(cleanupAt)
    return "$base Your desktop removes it ${if (time.startsWith("in ")) time else "on $time"}."
}

internal fun scheduleText(schedule: RemSchedule): String {
    val at = if (schedule.localTime.isNotBlank()) " at ${schedule.localTime}" else ""
    return when (schedule.kind) {
        "daily" -> "Every day$at"
        "weekly" -> {
            val days = RemTaskForm.WEEKDAYS.filter { it in schedule.weekdays }
            when {
                days.size == 7 -> "Every day$at"
                days == RemTaskForm.WEEKDAYS.take(5) -> "Weekdays$at"
                days.isEmpty() -> "Weekly$at"
                else -> days.joinToString(", ") { it.take(3).replaceFirstChar { c -> c.uppercase() } } + at
            }
        }
        "interval" -> if (schedule.everyMinutes % 60 == 0) "Every ${schedule.everyMinutes / 60} h" else "Every ${schedule.everyMinutes} min"
        // The desktop's words for the expression, else the expression itself; an older desktop sends neither.
        "cron" -> schedule.summary.trim().ifBlank { schedule.cron.trim().takeIf { it.isNotBlank() }?.let { "Custom ($it)" } ?: "Custom schedule" }
        else -> if (schedule.at.isNotBlank()) "Once, ${whenText(schedule.at)}" else "Once, right away"
    }
}

/** [scheduleText] with the time zone a repeating schedule runs in, as the desktop's task sheet shows it. */
internal fun scheduleWithZone(schedule: RemSchedule): String {
    val text = scheduleText(schedule)
    val zone = schedule.timezone.trim().replace('_', ' ')
    return if (schedule.kind == "once" || zone.isBlank()) text else "$text · $zone"
}

@Composable
internal fun ThreadComposer(value: String, onValue: (String) -> Unit, placeholder: String, enabled: Boolean, tag: String, onSend: () -> Unit) {
    Surface(color = MaterialTheme.colorScheme.surface, shadowElevation = 2.dp) {
        Row(Modifier.fillMaxWidth().padding(8.dp), verticalAlignment = Alignment.Bottom, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            OutlinedTextField(value, { onValue(it.take(4000)) }, Modifier.weight(1f).testTag(tag).semantics { contentDescription = placeholder },
                placeholder = { Text(placeholder) }, shape = MaterialTheme.shapes.large, maxLines = 4)
            FilledIconButton(onClick = onSend, enabled = enabled && value.isNotBlank(), shape = MaterialTheme.shapes.medium,
                modifier = Modifier.size(48.dp).semantics { contentDescription = "Send" }) { Icon(ThreadIcons.Send, null, Modifier.size(20.dp)) }
        }
    }
}

// Rem -----------------------------------------------------------------------

// The chat polls again on entry. Its saved copy may predate the period, or the user may have cleared it.
@RequiresApi(29)
private suspend fun loadReportMessage(client: LiveClient, id: String): Boolean {
    fun loaded() = (client.desktopViews["rem.home"] as? RemHome)?.messages.orEmpty().any { it.id == id } ||
        client.remEarlier.any { it.id == id }
    withTimeoutOrNull(30_000) {
        snapshotFlow { !client.remHomeRefreshing || !client.connected }.first { it }
    }
    if (loaded()) return true
    val home = client.desktopViews["rem.home"] as? RemHome ?: return false
    if (!client.connected || !client.desktopControl || !home.search || (client.remEarlierCount ?: home.earlier) <= 0) return false
    client.loadEarlierRem(through = id)
    withTimeoutOrNull(60_000) {
        snapshotFlow { !client.remHistoryBusy || !client.connected }.first { it }
    }
    // The notice above the chat explains a missing report, even when the earlier row is offscreen.
    client.clearRemHistoryError()
    return loaded()
}

@RequiresApi(29)
@OptIn(ExperimentalLayoutApi::class)
@Composable
internal fun RemPage(client: LiveClient, handoff: RemHandoff? = null, onHandoffTaken: () -> Unit = {}, onSelfWork: () -> Unit = {},
                     onTicket: ((RemTicket) -> Unit)? = null, openDecision: String? = null, onDecisionOpened: () -> Unit = {},
                     openReport: String? = null, onReportOpened: () -> Unit = {}) {
    // The Rem tab opens to the chat. Tapping Rem's status opens the task list as its own screen, with a back arrow.
    var nav by rememberSaveable(stateSaver = RemNav.Saver) { mutableStateOf(RemNav()) }
    var creating by rememberSaveable { mutableStateOf(false) }
    // Every Rem's picture at the top of the chat; tapping one filters the chat to it, as on the desktop, and the
    // Conversations screen to the threads it wrote in.
    var remFilter by rememberSaveable { mutableStateOf<String?>(null) }
    var previousFilter by rememberSaveable { mutableStateOf<String?>(null) }
    val selectRem: (String?) -> Unit = { remFilter = it; previousFilter = null }
    // The chat keeps its draft, reply, scroll position and attached files while tasks, a task, a thread, memories or decisions
    // are open, and so does each opened conversation thread.
    val saved = rememberSaveableStateHolder()
    // A task temporarily covers Conversations. Only leaving Conversations ends its search.
    LaunchedEffect(nav.conversations) { if (!nav.conversations) saved.removeState("conversations") }
    // Files handed over for the message box open the chat, where the message box is.
    LaunchedEffect(handoff?.id) { if (handoff != null) nav = RemNav() }
    // The Rem tab might have been left on a task, a conversation thread or a search.
    var pendingReport by rememberSaveable { mutableStateOf<String?>(null) }
    LaunchedEffect(openReport) {
        if (openReport != null) {
            creating = false
            nav = RemNav()
            pendingReport = openReport
            onReportOpened()
        }
    }
    // A tapped question opens the Decisions screen on it.
    var focusDecision by rememberSaveable { mutableStateOf<String?>(null) }
    LaunchedEffect(openDecision) { if (openDecision != null) { focusDecision = openDecision; nav = RemNav(decisions = true); onDecisionOpened() } }
    val (op, params) = when {
        nav.decisions -> RemDecisions.READ to JSONObject()
        nav.memories -> "rem.memories" to JSONObject()
        nav.threadId != null -> "rem.thread" to JSONObject().put("thread_id", nav.threadId)
        nav.taskId != null -> "rem.task" to JSONObject().put("task_id", nav.taskId)
        else -> "rem.home" to JSONObject()
    }
    val key = DesktopViews.key(op, params)
    DisposableEffect(key) { client.openDesktop(op, params); onDispose { client.openDesktop(null) } }
    val chatShown = nav.chatShown
    DisposableEffect(chatShown) { client.showingRemChat(chatShown); onDispose { client.showingRemChat(false) } }
    BackHandler(enabled = !chatShown) { nav = nav.back() }
    val home = client.desktopViews["rem.home"] as? RemHome
    val listed = home?.let { RemTaskList.shown(it.tasks).size }
    // Ticket keys in the chat, on task cards and in a task's details show as pills that open the global board.
    val taskTickets = nav.taskId?.let { (client.desktopViews["rem.task:${it}"] as? RemTask)?.ticketIndex }.orEmpty()
    CompositionLocalProvider(LocalRemTickets provides (client.remEarlierTickets + home?.tickets.orEmpty() + taskTickets), LocalTicketOpener provides onTicket) {
    Column(Modifier.fillMaxSize()) {
        when {
            // A task opened from a conversation thread covers it until Back.
            nav.conversations && nav.taskId == null && nav.threadId == null ->
                RemConversationsScreen(client, home, nav.conversationId, onOpen = { nav = nav.copy(conversationId = it) },
                    onTask = { nav = nav.copy(taskId = it) },
                    remFilter = remFilter, onRemFilter = selectRem, saved = saved) { nav = nav.back() }
            // A task opened from a question's asked line covers the decisions until Back.
            nav.decisions && nav.taskId == null && nav.threadId == null ->
                RemDecisionScreen(client, focusDecision, onFocused = { focusDecision = null }, onTask = { nav = nav.copy(taskId = it) }) { nav = nav.back() }
            nav.memories -> RemMemoryScreen(client) { nav = nav.back() }
            nav.threadId != null -> RemThreadView(client, nav.threadId!!) { nav = nav.back() }
            nav.taskId != null -> RemTaskView(client, nav.taskId!!, onBack = { nav = nav.back() }, onThread = { nav = nav.copy(threadId = it) })
            nav.tasks -> {
                // The groups below carry their own counts, so the subtitle only says how many tasks there are.
                Header("Tasks", RemNav.tasksCount(listed), onBack = { nav = nav.back() }, backLabel = "Back to chat") {
                    TextButton(onClick = { creating = true }, enabled = client.desktopControl && client.connected) { Text("New task") }
                }
                if (client.kanban == true) SelfWorkBanner(client, onSelfWork)
                Box(Modifier.weight(1f)) {
                    DesktopGate(client, "rem.home", "Loading Rem's tasks from your desktop…") {
                        if (home != null) RemTasks(home, busy = "rem.home" in client.desktopBusy || !client.connected || !client.desktopControl,
                            onDismissAll = if (home.dismissAll) { runs: List<String> -> client.desktopAction(RemHome.DISMISS_ALL, JSONObject().put("run_ids", JSONArray(runs))) } else null) {
                            nav = nav.copy(taskId = it)
                        }
                    }
                }
            }
            else -> saved.SaveableStateProvider("chat") {
                var draft by rememberSaveable { mutableStateOf("") }
                // The message the next one replies to, kept with the draft.
                var replyTo by rememberSaveable(stateSaver = ReplyTargetSaver) { mutableStateOf<RemReference?>(null) }
                // Only the message box knows whether there are files, including ones still being read.
                var recover by remember { mutableStateOf<LiveClient.RemUnsent?>(null) }
                // Files of a waiting message taken back with Edit, on their way to the message box.
                var restored by remember { mutableStateOf(emptyList<String>()) }
                // Your message taken back with Edit after Cancel or before Rem read it: the one sending replaces, and the files it keeps.
                var edit by rememberSaveable(stateSaver = RemEditSaver) { mutableStateOf<RemRich.Edit?>(null) }
                // Your unread message back in the box, with Edit or once the desktop took it back; words typed meanwhile stay after it.
                val putBack: (RemMessage, RemRich.Edit?) -> Unit = { message, taken ->
                    draft = listOf(message.body, draft).filter { it.isNotBlank() }.joinToString("\n").take(4000)
                    message.referenced?.let { replyTo = it }
                    edit = taken
                }
                LaunchedEffect(client.remTakenBack) { client.remTakenBack?.let { putBack(it, RemRich.takenBackFiles(it)); client.restoredTakenBack() } }
                // Tapping the message box's reply bar scrolls the chat to that message; the count makes a repeat tap count.
                var showMessage by remember { mutableStateOf<Pair<String, Int>?>(null) }
                // Search covers the chat without replacing it, so closing it finds the chat, draft and files as they were.
                var searching by rememberSaveable { mutableStateOf(false) }
                var query by rememberSaveable { mutableStateOf("") }
                var foundMessage by remember { mutableStateOf<Pair<String, Int>?>(null) }
                var foundWords by remember { mutableStateOf(emptyList<String>()) }
                // A result whose earlier messages are still loading; search stays open until they arrive.
                var opening by remember { mutableStateOf<String?>(null) }
                val closeSearch = { searching = false; opening = null; client.clearRemHistoryError() }
                BackHandler(enabled = searching) { closeSearch() }
                // Typing searches after a pause; going offline or reconnecting searches the same words again.
                LaunchedEffect(searching, query, client.connected, home?.search) {
                    if (!searching) return@LaunchedEffect
                    if (query.isNotBlank()) kotlinx.coroutines.delay(RemSearch.DELAY_MS)
                    client.searchRem(query)
                }
                fun jump(id: String, words: List<String> = RemSearch.terms(query)) {
                    foundWords = words
                    foundMessage = id to (foundMessage?.second ?: 0) + 1
                    searching = false; opening = null
                }
                var reportNotice by remember { mutableStateOf("") }
                LaunchedEffect(pendingReport) {
                    val id = pendingReport ?: return@LaunchedEffect
                    closeSearch()
                    reportNotice = "Opening report…"
                    if (loadReportMessage(client, id)) {
                        reportNotice = ""
                        jump(id, emptyList())
                    } else {
                        reportNotice = if (client.connected) "This report is unavailable in Rem’s chat."
                            else "Connect to your desktop to load this report."
                    }
                    pendingReport = null
                }
                LaunchedEffect(client.remJump) { client.remJump?.let { (id, _) -> if (id == opening) jump(id) } }
                LaunchedEffect(client.remHistoryBusy) { if (!client.remHistoryBusy && client.remHistoryError.isNotBlank()) opening = null }
                if (searching) RemSearchBar(query, { query = it }, onSearch = { client.searchRem(query) }, onClose = closeSearch)
                else RemHeader(home, remFilter.takeIf { home?.severalRems == true }, selectRem, buildList {
                    add(RemHeaderItem("Tasks", ThreadIcons.Log, "remTasks", detail = RemNav.tasksCount(listed)) { nav = nav.copy(tasks = true) })
                    if (home != null) add(RemHeaderItem("Search chat", ThreadIcons.Search, "remSearch") { searching = true })
                    // The conversation threads, as the desktop's Conversations pane; an older desktop sends no list.
                    conversationsMenuItem(home?.conversationThreads) { nav = nav.copy(conversations = true) }?.let(::add)
                    // An older desktop doesn't know the memory requests, so the entry waits for its flag.
                    if (home?.memories == true && client.desktopControl) add(RemHeaderItem("Memory", ThreadIcons.Memory, "remMemory") { nav = nav.copy(memories = true) })
                    // Rem's decisions, beside its memory, with how many wait for you; an older desktop doesn't know the requests.
                    if (home?.decisions == true && client.desktopControl) add(RemHeaderItem("Decisions", ThreadIcons.Scale, "remDecisions",
                        waiting = home.decisionsWaiting) { nav = nav.copy(decisions = true) })
                })
                if (reportNotice.isNotBlank()) Row(Modifier.fillMaxWidth().padding(horizontal = 16.dp), verticalAlignment = Alignment.CenterVertically) {
                    Note(reportNotice, Modifier.weight(1f).padding(vertical = 8.dp).semantics { liveRegion = LiveRegionMode.Polite })
                    if (pendingReport == null) TextButton(onClick = { reportNotice = "" }) { Text("Dismiss") }
                }
                if (client.kanban == true && !searching) SelfWorkBanner(client, onSelfWork)
                // A Rem on a fallback provider, or whose self-work stopped because its provider broke.
                if (home != null && !searching) ProviderFallbackBanners(client, home, remFilter.takeIf { home.severalRems })
                if (home != null && !searching && home.severalRems) RemShowing(home, remFilter, selectRem, previousFilter)
                Box(Modifier.weight(1f)) {
                    DesktopGate(client, "rem.home", "Loading Rem from your desktop…") {
                        if (home != null) {
                            // A suggested reply sends at once, under the same rules as the Send button, and leaves the draft alone.
                            // Rem replying doesn't stop it. Each one sends once for the reply it sits under, so a second tap
                            // before the chips redraw doesn't send it twice.
                            val canSend = RemSend.canFollowUp(client.desktopControl, client.remHeld != null)
                            val followedUp = remember(home.messages.lastOrNull()?.id) { mutableSetOf<String>() }
                            val sendFollowUp: (String) -> Unit = { text -> if (followedUp.add(text)) client.sendRemMessage(text, emptyList(), onFailed = { followedUp.remove(text) }) }
                            RemConversation(client, home, onTask = { nav = nav.copy(taskId = it) }, onThread = { nav = nav.copy(threadId = it) }, onSuggest = { draft = it },
                                onFollowUp = sendFollowUp.takeIf { canSend }, onReply = { target: RemReference -> replyTo = target }.takeIf { client.desktopControl && home.replies }, showRequest = showMessage,
                                foundRequest = foundMessage, foundWords = foundWords,
                                onHiddenResult = { id ->
                                    previousFilter = remFilter
                                    remFilter = null
                                    jump(id, foundWords)
                                },
                                onEditUnsent = { recover = it },
                                onEditHeld = { held ->
                                    // Words typed meanwhile stay, after the returned message.
                                    draft = listOf(held.text, draft).filter { it.isNotBlank() }.joinToString("\n").take(4000)
                                    held.replyTo?.let { replyTo = it }
                                    held.edit?.let { edit = it }
                                    restored = held.fileIds
                                },
                                onEdit = { taken: RemRich.Edit -> edit = taken }.takeIf { client.desktopControl && home.editCancelled },
                                onEditUnread = { message: RemMessage -> putBack(message, RemRich.editUnread(message)) }.takeIf { client.desktopControl && home.editUnread },
                                filter = remFilter.takeIf { home.severalRems },
                                onThreadRead = { thread: RemConversationThread -> client.desktopAction(RemConversations.CHANGE, RemConversations.change(thread, read = true)) }
                                    .takeIf { client.connected && client.desktopControl && home.conversationThreads != null },
                                // "7 more tasks" under a conversation's first message opens it, as tapping it in Conversations does.
                                onOpenConversation = { id: String ->
                                    nav = nav.copy(conversations = true, conversationId = id)
                                }.takeIf { home.conversationThreads != null })
                        }
                    }
                    if (searching && home != null) RemSearchResults(client.remSearch, opening, if (opening != null || client.remHistoryBusy) "" else client.remHistoryError,
                        onPick = { result ->
                            val loaded = result.id in client.remEarlier.map { it.id } || home.messages.any { it.id == result.id }
                            if (loaded) jump(result.id) else { opening = result.id; client.loadEarlierRem(through = result.id) }
                        },
                        onMore = { client.searchRem(query, more = true) }, onRetry = { client.searchRem(query) })
                }
                // Hidden but kept while searching, so its draft, reply and attached files stay as they were.
                if (client.desktopControl) Box(if (searching) Modifier.hiddenKeepingState() else Modifier) { RemComposer(client, home, draft, replyTo.takeIf { home?.replies == true },
                    onReplyTo = { replyTo = it }, onShowReply = { id -> showMessage = id to (showMessage?.second ?: 0) + 1 },
                    recover = recover, onRecoveryHandled = { recover = null },
                    restored = restored, onRestored = { restored = emptyList() }, handoff = handoff, onHandoffTaken = onHandoffTaken,
                    edit = edit, onEdit = { edit = it }) { draft = it } }
            }
        }
    }
    }
    if (creating) NewRemTask(client) { creating = false }
}

/**
 * Rem's tasks grouped as the desktop's sidebar groups them: Working on, Needs you, Coming up, Paused and Done,
 * each task with a glyph that turns while it works and its status in the desktop's colors and words.
 */
@Composable
private fun RemTasks(home: RemHome, busy: Boolean = false, onDismissAll: ((List<String>) -> Unit)? = null, onTask: (String) -> Unit) {
    val shown = RemTaskList.shown(home.tasks)
    val groups = RemTaskStatus.groups(shown, RemTaskStatus.formatter(use24HourClock()))
    // Dismiss all, beside the Needs you / Updates heading: only from a desktop that takes it.
    val updates = RemTaskStatus.dismissible(shown)
    // Done starts folded, as on the desktop.
    var closed by rememberSaveable { mutableStateOf(listOf("done")) }
    LazyColumn(Modifier.fillMaxSize().testTag("remTasks"), contentPadding = PaddingValues(horizontal = 12.dp, vertical = 8.dp),
        verticalArrangement = Arrangement.spacedBy(6.dp)) {
        if (home.tasks.isEmpty()) item { EmptyState("Nothing on Rem's plate yet.", "Ask in the chat, or add a task that runs on a schedule.") }
        else if (shown.isEmpty()) item { EmptyState("Nothing to show.", "Finished one-time tasks stay linked in the chat.") }
        groups.forEach { group ->
            val open = group.id !in closed
            item(key = "group-${group.id}") {
                Row(Modifier.padding(top = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                    StatusSectionHeader(group.label, group.tasks.size, open, { closed = if (open) closed + group.id else closed - group.id },
                        Modifier.weight(1f).testTag("remTaskGroup-${group.id}"))
                    if (group.id == "attention" && onDismissAll != null && updates.isNotEmpty())
                        DismissAllButton(updates.size, group.tasks.size - updates.size, busy) { onDismissAll(updates.mapNotNull { it.lastRun?.id }) }
                }
            }
            if (open) items(group.tasks, key = { it.first.id }) { (task, activity) -> RemTaskRow(task, activity) { onTask(task.id) } }
        }
    }
}

/** "Dismiss all 3": every task update at once. Tasks that need an answer or are on hold stay, and its label says so. */
@Composable
private fun DismissAllButton(count: Int, staying: Int, busy: Boolean, onClick: () -> Unit) {
    val what = "$count task ${if (count == 1) "update" else "updates"}"
    val stays = if (staying > 0) ". $staying that ${if (staying == 1) "needs" else "need"} your answer or ${if (staying == 1) "is" else "are"} on hold ${if (staying == 1) "stays" else "stay"}" else ""
    TextButton(onClick = onClick, enabled = !busy, modifier = Modifier.heightIn(min = 48.dp).testTag("remDismissAll")
        .semantics { contentDescription = "Dismiss all: $what$stays" }) {
        Text("Dismiss all $count", style = MaterialTheme.typography.labelLarge)
    }
}

@Composable
private fun RemTaskRow(task: RemTask, activity: RemTaskStatus.Activity, onClick: () -> Unit) {
    val tone = toneColor(activity.tone)
    val running = activity.kind == RemTaskStatus.Kind.RUNNING || activity.kind == RemTaskStatus.Kind.QUEUED
    Surface(onClick = onClick, shape = MaterialTheme.shapes.medium, color = MaterialTheme.colorScheme.surface,
        border = if (running || activity.kind == RemTaskStatus.Kind.ATTENTION) androidx.compose.foundation.BorderStroke(1.dp, tone.copy(alpha = .35f)) else null,
        modifier = Modifier.fillMaxWidth().testTag("remTaskRow").semantics(mergeDescendants = true) {}) {
        Row(Modifier.padding(start = 12.dp, end = 8.dp, top = 10.dp, bottom = 10.dp), verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            Box(Modifier.size(34.dp).background(tone.copy(alpha = .12f), androidx.compose.foundation.shape.CircleShape), contentAlignment = Alignment.Center) {
                StatusIcon(taskGlyph(activity, task.type), tone, spinning = activity.spinning, size = 18.dp)
            }
            Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                Text(task.title, style = MaterialTheme.typography.titleSmall, maxLines = 2, overflow = TextOverflow.Ellipsis)
                Text(activity.label, style = MaterialTheme.typography.bodySmall, maxLines = 2, overflow = TextOverflow.Ellipsis,
                    color = if (activity.tone == RemTaskStatus.Tone.NEUTRAL) MaterialTheme.colorScheme.onSurfaceVariant else tone,
                    fontWeight = if (running) androidx.compose.ui.text.font.FontWeight.Medium else null)
                Text(listOf(task.type.replaceFirstChar { it.uppercase() }, scheduleText(task.schedule), task.project).filter { it.isNotBlank() }.joinToString(" · "),
                    style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1, overflow = TextOverflow.Ellipsis)
            }
            Icon(ThreadIcons.ChevronRight, null, Modifier.size(16.dp), tint = MaterialTheme.colorScheme.onSurfaceVariant)
        }
    }
}

/** A quiet, centered empty state: what is missing and what to do about it. */
@Composable
internal fun EmptyState(title: String, hint: String, modifier: Modifier = Modifier) {
    Column(modifier.fillMaxWidth().padding(horizontal = 24.dp, vertical = 32.dp).testTag("emptyState"), horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Text(title, style = MaterialTheme.typography.titleSmall, textAlign = androidx.compose.ui.text.style.TextAlign.Center)
        if (hint.isNotBlank()) Text(hint, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
            textAlign = androidx.compose.ui.text.style.TextAlign.Center)
    }
}

@RequiresApi(29)
@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun RemTaskView(client: LiveClient, id: String, onBack: () -> Unit, onThread: (String) -> Unit) {
    val key = "rem.task:$id"
    val home = client.desktopViews["rem.home"] as? RemHome
    val task = client.desktopViews[key] as? RemTask ?: home?.tasks?.firstOrNull { it.id == id }
    var confirmDelete by remember { mutableStateOf(false) }
    Header(task?.title ?: "Task", task?.let { listOf(it.type.replaceFirstChar { c -> c.uppercase() }, scheduleText(it.schedule)).joinToString(" · ") }.orEmpty(), onBack)
    Box(Modifier.fillMaxSize()) {
        DesktopGate(client, key, "Loading this task…") {
            if (task == null) EmptyState("This task no longer exists.", "Your desktop removed it.")
            else Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(16.dp), verticalArrangement = Arrangement.spacedBy(16.dp)) {
                val busy = "rem.home" in client.desktopBusy || !client.connected
                RemTaskStatusCard(task)
                // What, where and how, as tiles instead of lines of text.
                FactGrid(buildList {
                    add(Fact(ThreadIcons.Tag, "Kind", task.type.replaceFirstChar { it.uppercase() }, tag = "remFactKind"))
                    add(Fact(ThreadIcons.Recent, "Schedule", scheduleWithZone(task.schedule), tag = "remFactSchedule"))
                    if (task.project.isNotBlank()) add(Fact(ThreadIcons.Folder, "Project", task.project, tag = "remFactProject"))
                    if (task.model.isNotBlank()) add(Fact(ThreadIcons.Computer, "Model", listOf(task.provider, task.model).filter { it.isNotBlank() }.joinToString(" · "), tag = "remFactModel"))
                })
                val refs = TicketMentions.taskTickets(task)
                if (refs.isNotEmpty()) SettingsGroup("Tickets") {
                    TicketPillRow(refs, LocalRemTickets.current, "Tickets for this task", limit = 12)
                }
                FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    val p = JSONObject().put("task_id", task.id)
                    val active = task.activeRun?.takeIf { it.active }
                    // A held task offers to run each prerequisite that didn't succeed again; Start now drops what it waits for.
                    if (active == null) task.dependency?.prerequisites?.filter { it.canRetry }?.forEach { item ->
                        OutlinedButton(onClick = { client.desktopAction("rem.task.run", JSONObject().put("task_id", item.taskId)) }, enabled = !busy) { Text("Retry “${item.title}”") }
                    }
                    // A paired desktop with room while this task waits; nothing goes there until the user taps Run there.
                    active?.takeIf { it.state == "queued" }?.let { run -> RunThere.forRun(run.id, run.suggestion, client.desktopRunThere)?.let { pick ->
                        Text(run.suggestion!!.lead, Modifier.align(Alignment.CenterVertically), style = MaterialTheme.typography.bodyMedium)
                        Button(onClick = { client.desktopAction(RunThere.OP, pick) }, enabled = !busy, modifier = Modifier.testTag("remRunThere")) { Text(RunThere.LABEL) }
                    } }
                    // Only a desktop that reports the sleep takes Wake now.
                    active?.sleep?.takeIf { active.state == "queued" }?.let {
                        Button(onClick = { client.desktopAction(RemSleep.WAKE, JSONObject().put("run_id", active.id)) }, enabled = !busy,
                            modifier = Modifier.testTag("remWakeNow")) { Text("Wake now") }
                    }
                    // Pausing a run keeps its thread and worktree; pausing a schedule only skips future runs.
                    when (val control = RunPause.control(task, client.runPause)) {
                        is RunPause.Control.Pause -> OutlinedButton(onClick = { client.desktopAction(RunPause.PAUSE, JSONObject().put("run_id", control.runId)) },
                            enabled = !busy, modifier = Modifier.testTag("remRunPause")) { Text("Pause") }
                        is RunPause.Control.Resume -> Button(onClick = { client.desktopAction(RunPause.RESUME, JSONObject().put("run_id", control.runId)) },
                            enabled = !busy, modifier = Modifier.testTag("remRunResume")) { Text("Resume") }
                        RunPause.Control.None -> Unit
                    }
                    val paused = task.lastRun?.takeIf { active == null && it.paused }
                    if (paused != null) OutlinedButton(onClick = { client.desktopAction("rem.run.cancel", JSONObject().put("run_id", paused.id)) }, enabled = !busy) { Text("Stop") }
                    else if (active == null) Button(onClick = { client.desktopAction("rem.task.run", p) }, enabled = !busy) { Text(if (task.dependency != null) "Start now" else "Run now") }
                    else OutlinedButton(onClick = { client.desktopAction("rem.run.cancel", JSONObject().put("run_id", active.id)) }, enabled = !busy) { Text("Stop run") }
                    if (task.state == "paused") OutlinedButton(onClick = { client.desktopAction("rem.task.resume", p.put("expected_revision", task.revision)) }, enabled = !busy) { Text("Resume schedule") }
                    else if (task.schedule.kind != "once") OutlinedButton(onClick = { client.desktopAction("rem.task.pause", p) }, enabled = !busy) { Text("Pause schedule") }
                    task.lastRun?.takeIf { it.attention && task.activeRun == null }?.let { run ->
                        TextButton(onClick = { client.desktopAction("rem.run.acknowledge", JSONObject().put("run_id", run.id)) }, enabled = !busy) { Text("Dismiss") }
                    }
                    // Only a desktop that takes rem.task.edit offers Edit, once this task's own read (with its prompt) is in.
                    if (client.desktopRemTaskEdit && client.desktopViews[key] is RemTask) RemTaskEdit(task, client.projects, Rems.taskChoices(home?.rems.orEmpty(), home?.remsFormer.orEmpty(), task.remId, client.desktopRems), busy || "rem.task:${task.id}" in client.desktopBusy,
                        client.connected, client::desktopAction)
                    TextButton(onClick = { confirmDelete = true }, enabled = !busy, colors = ButtonDefaults.textButtonColors(contentColor = MaterialTheme.colorScheme.error)) { Text("Delete") }
                }
                task.dependency?.takeIf { it.prerequisites.isNotEmpty() }?.let { dependency ->
                    SettingsGroup("Starts after") {
                        dependency.prerequisites.forEach { item ->
                            val (label, tone) = RemTaskStatus.prerequisite(item)
                            Row(Modifier.fillMaxWidth().testTag("remPrerequisite"), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                Text(item.title, Modifier.weight(1f), style = MaterialTheme.typography.bodyMedium, maxLines = 2, overflow = TextOverflow.Ellipsis)
                                Text(label, style = MaterialTheme.typography.labelMedium,
                                    color = if (tone == RemTaskStatus.Tone.NEUTRAL) MaterialTheme.colorScheme.onSurfaceVariant else toneColor(tone))
                            }
                        }
                        InfoChip("How this waits", RemTaskStatus.startsAfterNote(dependency.prerequisites), tag = "remStartsAfterInfo")
                    }
                }
                // Which checks failed or stayed unresolved, right under the controls, as on the desktop.
                RemTaskChecks.runToShow(task)?.let { RemTaskChecksGroup(it) }
                SettingsGroup("Runs") {
                    val runs = task.runs.ifEmpty { listOfNotNull(task.activeRun, task.lastRun).distinctBy { it.id } }
                    if (runs.isEmpty()) Note("No runs yet.")
                    runs.forEachIndexed { index, run ->
                        if (index > 0) HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
                        RemRunRow(run, onThread)
                    }
                }
                if (task.criteria.isNotEmpty()) DetailCard("Done when", Modifier.testTag("remDoneWhen"), icon = ThreadIcons.Succeeded, tone = PillTone.DONE) {
                    task.criteria.forEach { c ->
                        Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.Top) {
                            Icon(ThreadIcons.Check, null, Modifier.padding(top = 2.dp).size(14.dp), tint = toneColors(PillTone.DONE).first)
                            Text(c, Modifier.weight(1f), style = MaterialTheme.typography.bodySmall)
                        }
                    }
                }
                if (task.prompt.isNotBlank() || RemTaskList.finishedOnce(task)) DetailCard("Prompt", Modifier.testTag("remTaskPrompt"), icon = ThreadIcons.FileText) {
                    // A task's prompt can run to pages; it folds like a long message.
                    if (task.prompt.isNotBlank()) FoldableText(toggleColor = MaterialTheme.colorScheme.primary) { ChatMarkdown(task.prompt, compact = true) }
                    if (RemTaskList.finishedOnce(task)) InfoChip("Clean-up", cleanupText(task.cleanupAt), icon = ThreadIcons.Trash, tag = "remCleanup")
                }
            }
        }
    }
    if (confirmDelete && task != null) AlertDialog(onDismissRequest = { confirmDelete = false }, title = { Text("Delete ${task.title}?") },
        text = { Text("The desktop stops this task's running work and removes its schedule. Project files and saved reports stay.") },
        confirmButton = { TextButton(onClick = { client.desktopAction("rem.task.delete", JSONObject().put("task_id", task.id)); confirmDelete = false; onBack() }) { Text("Delete task") } },
        dismissButton = { TextButton(onClick = { confirmDelete = false }) { Text("Keep") } })
}

/** The task's state at the top of its page: the same glyph, words and colors as its row, and its run's progress. */
@Composable
private fun RemTaskStatusCard(task: RemTask) {
    val activity = RemTaskStatus.activity(task, RemTaskStatus.formatter(use24HourClock()))
    val tone = toneColor(activity.tone)
    Surface(shape = MaterialTheme.shapes.medium, color = tone.copy(alpha = .08f), border = androidx.compose.foundation.BorderStroke(1.dp, tone.copy(alpha = .3f)),
        modifier = Modifier.fillMaxWidth().testTag("remTaskStatus")) {
        Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                StatusIcon(taskGlyph(activity, task.type), tone, spinning = activity.spinning, size = 22.dp)
                Text(activity.label, Modifier.weight(1f), style = MaterialTheme.typography.titleSmall, maxLines = 3, overflow = TextOverflow.Ellipsis,
                    color = if (activity.tone == RemTaskStatus.Tone.NEUTRAL) MaterialTheme.colorScheme.onSurface else tone)
            }
            task.activeRun?.takeIf { it.active }?.let { RemProgress(it) }
            task.activeRun?.sleep?.takeIf { task.activeRun.state == "queued" }?.let { sleep ->
                Text(RemTaskStatus.sleepBudget(sleep) + ". It holds no worker while it sleeps.", style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.testTag("remSleepBudget"))
            }
            task.lastRun?.takeIf { task.activeRun?.active != true && it.paused }?.let { run ->
                Text(RunPause.note(run.pausedBy), Modifier.testTag("remPausedNote"), style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
        }
    }
}

/** One run: its outcome as a glyph and words, when, a short summary that opens on tap, and its threads. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun RemRunRow(run: RemRun, onThread: (String) -> Unit) {
    val info = RemTaskStatus.run(run)
    val tone = toneColor(info.tone)
    Column(Modifier.testTag("remRunRow"), verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            StatusIcon(runGlyph(run.state), tone, spinning = info.spinning, size = 16.dp)
            Text(info.label, style = MaterialTheme.typography.labelLarge, color = if (info.tone == RemTaskStatus.Tone.NEUTRAL) MaterialTheme.colorScheme.onSurface else tone)
            Text(whenText(run.finishedAt.ifBlank { run.createdAt }, past = true), Modifier.weight(1f), style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
        if (run.summary.isNotBlank()) ClampedText(run.summary, 3, Modifier.padding(start = 24.dp))
        FlowRow(Modifier.padding(start = 12.dp), horizontalArrangement = Arrangement.spacedBy(4.dp)) {
            if (run.threadId.isNotBlank()) TextButton(onClick = { onThread(run.threadId) }) { Text("Open work thread") }
            if (run.verificationThreadId.isNotBlank() && run.verificationThreadId != run.threadId)
                TextButton(onClick = { onThread(run.verificationThreadId) }) { Text("Open review") }
        }
    }
}

/** Plain text kept to [lines] lines, with Show more when it is longer. TalkBack reads all of it either way. */
@Composable
internal fun ClampedText(text: String, lines: Int, modifier: Modifier = Modifier, style: androidx.compose.ui.text.TextStyle = MaterialTheme.typography.bodySmall,
                         color: androidx.compose.ui.graphics.Color = androidx.compose.ui.graphics.Color.Unspecified) {
    var open by rememberSaveable(text) { mutableStateOf(false) }
    var clipped by remember(text) { mutableStateOf(false) }
    Column(modifier) {
        Text(text, Modifier.semantics { contentDescription = text }, style = style, color = color, maxLines = if (open) Int.MAX_VALUE else lines,
            overflow = TextOverflow.Ellipsis, onTextLayout = { if (!open) clipped = it.hasVisualOverflow })
        if (clipped || open) TextButton(onClick = { open = !open }, contentPadding = PaddingValues(horizontal = 0.dp), modifier = Modifier.testTag("clampToggle")) {
            Text(if (open) "Show less" else "Show more", style = MaterialTheme.typography.labelMedium)
        }
    }
}

/** New task on Rem's task list; Done when goes only to a desktop that takes it. */
@RequiresApi(29)
@Composable
private fun NewRemTask(client: LiveClient, onDone: () -> Unit) =
    RemTaskDialog(null, client.projects, emptyList(), client.desktopRemTaskEdit, client.connected, client::desktopAction, onDone)

/**
 * Edit on a task's page: the New task form filled in from [task]. Saving sends only what changed, with the revision the page
 * shows. [rems] is the Rem menu's choices, empty unless the user has two or more Rems.
 */
@Composable
internal fun RemTaskEdit(task: RemTask, projects: Map<String, String>, rems: List<RemPerson>, busy: Boolean, connected: Boolean,
                         send: (String, JSONObject) -> Unit) {
    var editing by rememberSaveable(task.id) { mutableStateOf(false) }
    OutlinedButton(onClick = { editing = true }, enabled = !busy, modifier = Modifier.testTag("remTaskEdit")) { Text("Edit") }
    // Opened again after a save, it starts from the task's newest version.
    if (editing) key(task.revision) { RemTaskDialog(task, projects, rems, true, connected, send) { editing = false } }
}

/** The New task form, or Edit's copy of [task]. [doneWhen] shows the Done when list, which only a desktop that takes it gets. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
internal fun RemTaskDialog(task: RemTask?, projects: Map<String, String>, rems: List<RemPerson>, doneWhen: Boolean, connected: Boolean,
                          send: (String, JSONObject) -> Unit, onDone: () -> Unit) {
    val start = remember(task?.id) { RemTaskForm.draft(task) }
    var title by rememberSaveable { mutableStateOf(start.title) }
    var prompt by rememberSaveable { mutableStateOf(start.prompt) }
    var type by rememberSaveable { mutableStateOf(start.type) }
    var project by rememberSaveable { mutableStateOf(start.projectId) }
    var kind by rememberSaveable { mutableStateOf(start.kind) }
    var time by rememberSaveable { mutableStateOf(start.time) }
    var days by rememberSaveable { mutableStateOf(start.days) }
    var repeatEvery by rememberSaveable { mutableStateOf(start.repeatEvery) }
    var repeatUnit by rememberSaveable { mutableStateOf(start.repeatUnit) }
    var criteria by rememberSaveable { mutableStateOf(start.criteria) }
    var remId by rememberSaveable { mutableStateOf(start.remId) }
    val draft = RemTaskDraft(title, prompt, type, project, kind, time, days, repeatEvery, criteria, remId, repeatUnit)
    val phoneZone = ZoneId.systemDefault().id
    val zone = RemTaskForm.scheduleZone(task, phoneZone)
    val changes = task?.let { RemTaskForm.edit(it, draft, phoneZone) }
    val valid = RemTaskForm.valid(draft) && (task == null || changes != null)
    val label = RemTaskForm.saveLabel(task, changes)
    AlertDialog(onDismissRequest = onDone, title = { Text(if (task == null) "New Rem task" else "Edit task") }, text = {
        Column(Modifier.verticalScroll(rememberScrollState()).testTag("remTaskForm"), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            OutlinedTextField(title, { title = it.take(160) }, Modifier.fillMaxWidth().testTag("remTaskTitle"), label = { Text("Title") }, singleLine = true)
            // A prompt the page shows cut short stays as it is; changing it here would drop its end.
            val locked = RemTaskForm.promptLocked(task)
            OutlinedTextField(prompt, { prompt = it.take(RemTaskForm.PROMPT_LIMIT) }, Modifier.fillMaxWidth().testTag("remTaskPromptField"),
                label = { Text("What should Rem do?") }, minLines = 3, maxLines = 6, readOnly = locked,
                supportingText = if (locked) { { Text("This prompt is too long to change on the phone. Change it on your computer.") } } else null)
            Text("Type", style = MaterialTheme.typography.titleSmall)
            FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                listOf("errand" to "Errand", "research" to "Research", "develop" to "Develop", "maintain" to "Maintain", "reminder" to "Reminder").forEach { (value, label) ->
                    FilterChip(type == value, { type = value }, label = { Text(label) })
                }
            }
            Text("Project", style = MaterialTheme.typography.titleSmall)
            FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                FilterChip(project == null, { project = null }, label = { Text(if (task == null) "Rem chooses" else "No project") })
                if (start.projectId == RemTaskForm.KEPT_PROJECT) FilterChip(project == RemTaskForm.KEPT_PROJECT, { project = RemTaskForm.KEPT_PROJECT }, label = { Text(task!!.project) })
                projects.forEach { (id, name) -> FilterChip(project == id, { project = id }, label = { Text(name) }) }
            }
            // Who runs it from its next run, as the desktop's Rem menu; only with two or more Rems.
            if (task != null && rems.isNotEmpty()) {
                Text("Rem", style = MaterialTheme.typography.titleSmall)
                FlowRow(Modifier.testTag("remTaskRem"), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    rems.forEach { rem -> FilterChip(remId == rem.id, { remId = rem.id }, label = { Text(rem.name) }) }
                }
                Note("Its next runs use this Rem's models and accounts.")
            }
            Text("When", style = MaterialTheme.typography.titleSmall)
            if (task != null && !RemTaskForm.scheduleEditable(task.schedule)) {
                // A Custom schedule, as the desktop shows a schedule its form can't hold: words only, no time to change.
                Text(scheduleWithZone(task.schedule), Modifier.testTag("remTaskScheduleText"), style = MaterialTheme.typography.bodyMedium)
                Note("Change this schedule on your computer, or ask Rem.")
            } else {
                FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    listOf("once" to if (task == null) "Now" else "Once", "daily" to "Daily", "weekly" to "Weekly", "interval" to "Repeat").forEach { (value, label) ->
                        FilterChip(kind == value, { kind = value }, label = { Text(label) })
                    }
                }
                if (kind in setOf("daily", "weekly")) FlowRow(horizontalArrangement = Arrangement.spacedBy(12.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    OutlinedTextField(time, { time = it.take(5) }, Modifier.width(132.dp).testTag("remTaskTime"), singleLine = true,
                        label = { Text("Time (HH:MM)") }, isError = !RemTaskForm.timeOk(time))
                    Note(zone, Modifier.align(Alignment.CenterVertically))
                }
                if (kind == "weekly") FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    RemTaskForm.WEEKDAYS.forEach { day -> FilterChip(day in days, { days = if (day in days) days - day else days + day },
                        label = { Text(day.take(3).replaceFirstChar { it.uppercase() }) }) }
                }
                if (kind == "interval") {
                    val invalid = draft.repeatMinutes() == null
                    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), itemVerticalAlignment = Alignment.CenterVertically) {
                        OutlinedTextField(repeatEvery, { repeatEvery = it }, Modifier.width(100.dp).testTag("remTaskRepeat"),
                            label = { Text("Every") }, singleLine = true, isError = invalid,
                            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number))
                        Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            RepeatUnit.entries.forEach { unit ->
                                FilterChip(repeatUnit == unit, { repeatUnit = unit }, label = { Text(unit.label) })
                            }
                        }
                    }
                    if (invalid) Text("Enter a whole number from 1 to %,d %s.".format(repeatUnit.maximum, repeatUnit.label.lowercase()),
                        color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall)
                }
            }
            if (doneWhen) {
                val checksLocked = RemTaskForm.criteriaLocked(task)
                Text("Done when", style = MaterialTheme.typography.titleSmall)
                if (checksLocked) Note("A check may be cut short on this phone. Edit these checks on your computer.")
                if (criteria.isEmpty()) Note("Rem checks the work against each line before it calls the task done.")
                criteria.forEachIndexed { index, line ->
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        OutlinedTextField(line, { value -> criteria = criteria.mapIndexed { i, old -> if (i == index) RemTaskForm.limitCriterion(value) else old } },
                            Modifier.weight(1f).testTag("remTaskCriterion"), placeholder = { Text("Something you can check") }, maxLines = 3, readOnly = checksLocked)
                        if (!checksLocked) IconButton(onClick = { criteria = criteria.filterIndexed { i, _ -> i != index } }, modifier = Modifier.testTag("remTaskRemoveCriterion")) {
                            Icon(ThreadIcons.Close, "Remove “${line.trim().ifBlank { "empty line" }}”", Modifier.size(18.dp))
                        }
                    }
                }
                if (!checksLocked && criteria.size < RemTaskForm.CRITERIA_LIMIT) TextButton(onClick = { criteria = criteria + "" }, modifier = Modifier.testTag("remTaskAddCriterion")) {
                    Icon(ThreadIcons.Plus, null, Modifier.size(16.dp)); Spacer(Modifier.width(6.dp)); Text("Add a line")
                }
            }
            if (label == "Save and update") Note("Rem will update the running thread with these changes.")
            else if (task == null) Note("Rem runs this on your desktop with its normal approvals.")
        }
    }, confirmButton = { TextButton(enabled = valid && connected, modifier = Modifier.testTag("remTaskSave"), onClick = {
        if (task == null) send(RemTaskForm.CREATE, RemTaskForm.create(draft, zone, doneWhen)) else changes?.let { send(RemTaskForm.EDIT, it) }
        onDone()
    }) { Text(label) } }, dismissButton = { TextButton(onClick = onDone) { Text("Cancel") } })
}


private fun numberText(value: Any?): String = (value as? Number)?.toDouble()?.let { if (it % 1.0 == 0.0) it.toLong().toString() else it.toString() } ?: "—"

@RequiresApi(29)
@Composable
internal fun DesktopSettingsPage(client: LiveClient, onBack: (() -> Unit)?, onSelfWork: () -> Unit = {}) {
    // Desktop settings › Rems opens in place, and Back returns here.
    var showRems by rememberSaveable { mutableStateOf(false) }
    if (showRems) return RemsSettingsPage(client) { showRems = false }
    DisposableEffect(Unit) { client.openDesktop("settings.get"); onDispose { client.openDesktop(null) } }
    val view = client.desktopViews["settings.get"] as? DesktopSettings
    val busy = "settings.get" in client.desktopBusy || !client.connected
    fun update(changes: JSONObject) = client.desktopAction("settings.update", JSONObject().put("changes", changes))
    Column(Modifier.fillMaxSize()) {
        Header("Desktop settings", if (busy && client.connected) "Saving…" else "Raticode on your computer", onBack)
        Box(Modifier.weight(1f)) {
            DesktopGate(client, "settings.get", "Loading desktop settings…") {
                if (view != null) Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(16.dp), verticalArrangement = Arrangement.spacedBy(20.dp)) {
                    if (!view.available) Note("Open Raticode on your computer once to load its settings.")
                    if (view.pending > 0) Note("${view.pending} ${if (view.pending == 1) "change is" else "changes are"} waiting for the Raticode window on your computer.")
                    val groups = view.items.groupBy { it.group }
                    // Self-work's settings live in Rem's backend on the computer; they sit with Rem's other settings.
                    if ("Rem" !in groups) SelfWorkEntry(client, onSelfWork)
                    if (client.desktopRems) RemsEntry { showRems = true }
                    groups.forEach { (group, items) ->
                        SettingsGroup(group) {
                            items.forEach { item ->
                                val value = view.values[item.key]
                                when (item.kind) {
                                    "bool" -> Row(Modifier.fillMaxWidth().heightIn(min = 48.dp), verticalAlignment = Alignment.CenterVertically) {
                                        Text(item.label, Modifier.weight(1f))
                                        Switch(value == true, { update(JSONObject().put(item.key, it)) }, enabled = view.available && !busy,
                                            modifier = Modifier.semantics { contentDescription = item.label })
                                    }
                                    "number" -> Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                                        Text(item.label, Modifier.weight(1f))
                                        val current = (value as? Number)?.toDouble() ?: item.min
                                        fun step(delta: Double) {
                                            val next = (current + delta).coerceIn(item.min, item.max)
                                            update(JSONObject().put(item.key, if (item.step % 1.0 == 0.0) next.toLong() else next))
                                        }
                                        TextButton(onClick = { step(-item.step) }, enabled = view.available && !busy && current > item.min,
                                            modifier = Modifier.semantics { contentDescription = "Decrease ${item.label}" }) { Text("−") }
                                        Text(numberText(value), style = MaterialTheme.typography.bodyMedium)
                                        TextButton(onClick = { step(item.step) }, enabled = view.available && !busy && current < item.max,
                                            modifier = Modifier.semantics { contentDescription = "Increase ${item.label}" }) { Text("+") }
                                    }
                                    else -> Row(Modifier.fillMaxWidth().heightIn(min = 48.dp), verticalAlignment = Alignment.CenterVertically) {
                                        Text(item.label, Modifier.weight(1f))
                                        ChoiceMenu(item.options.firstOrNull { it.first == value }?.second ?: value?.toString().orEmpty().ifBlank { "Default" }, item.label,
                                            item.options, value?.toString().orEmpty(), Modifier.widthIn(max = 200.dp).width(IntrinsicSize.Max), view.available && !busy) { choice ->
                                            // A new provider starts from its own default model and effort.
                                            update(JSONObject().put(item.key, choice).apply {
                                                if (item.key == "assistant.provider") put("assistant.model", "").put("assistant.effort", "")
                                                if (item.key == "assistant.model") put("assistant.effort", "")
                                            })
                                        }
                                    }
                                }
                            }
                        }
                        if (group == "Rem") SelfWorkEntry(client, onSelfWork)
                    }
                    Note("Agent tools and permissions, browser access, folders and keybindings stay in Settings on your computer.")
                }
            }
        }
    }
}

/** Desktop settings › Rems: the row that opens the page to add, change and remove Rems. */
@Composable
private fun RemsEntry(onOpen: () -> Unit) {
    SettingsGroup("Rems") {
        Surface(onClick = onOpen, color = androidx.compose.ui.graphics.Color.Transparent, modifier = Modifier.fillMaxWidth().heightIn(min = 56.dp).testTag("remsEntry")) {
            Column(Modifier.padding(vertical = 8.dp), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                Text("Rems", style = MaterialTheme.typography.bodyLarge)
                Text("Add Rems with their own name, picture, projects, models and self-work",
                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
        }
    }
}

/** Desktop settings › Rem self-work: the row that opens self-work's own page. */
@RequiresApi(29)
@Composable
private fun SelfWorkEntry(client: LiveClient, onOpen: () -> Unit) {
    val unsupported = client.desktopControl && client.kanban == false
    SettingsGroup("Rem self-work") {
        Surface(onClick = onOpen, enabled = !unsupported, color = androidx.compose.ui.graphics.Color.Transparent, modifier = Modifier.fillMaxWidth().heightIn(min = 56.dp).testTag("selfWorkEntry")) {
            Column(Modifier.padding(vertical = 8.dp), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                Text("Self-work", style = MaterialTheme.typography.bodyLarge)
                Text(if (unsupported) Kanban.UPDATE_DESKTOP else "What Rem does after 15 quiet minutes: on or off, threads, backlog pulling and its projects",
                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
        }
    }
}

@RequiresApi(29)
@Composable
internal fun UsagePage(client: LiveClient, onBack: (() -> Unit)?, onComputers: () -> Unit = {}) {
    val context = LocalContext.current
    var range by remember { mutableStateOf(UsageRangePrefs.load(context)) }
    DisposableEffect(range) { client.openDesktop("usage.overview", UsageHistory.params(range)); onDispose { client.openDesktop(null) } }
    val usage = client.desktopViews["usage.overview"] as? DesktopUsage
    Column(Modifier.fillMaxSize()) {
        Header("Usage", usage?.let { it.range?.label ?: "Last ${it.days} days" }.orEmpty(), onBack)
        Box(Modifier.weight(1f)) {
            DesktopGate(client, "usage.overview", "Loading provider usage…") {
                if (usage != null) LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(16.dp), verticalArrangement = Arrangement.spacedBy(16.dp)) {
                    // The same cards as the top of the desktop's Settings › Usage.
                    item { UsageAccountCards(usage.accounts, phoneSignIn(client)) }
                    item {
                        SettingsGroup("Tokens in Raticode") {
                            UsageRangeRow(range) { next -> UsageRangePrefs.save(context, next); range = next }
                            // An older desktop answers every request with its last 30 days.
                            if (usage.range == null && range.key != "30d") Note("Update Raticode on your computer to choose other periods. Showing the last ${usage.days} days.")
                            else if (usage.range != null && usage.range.key != range.key) Note("Loading ${UsageHistory.label(range)}…")
                            Text(usage.totalTokens?.let { "%,d tokens".format(it) } ?: "Tokens not reported", style = MaterialTheme.typography.titleMedium)
                            Note("${usage.calls} calls" + (usage.range?.label?.let { " · $it" } ?: ""))
                            usage.series?.let { TokenChart(it) }
                            if (usage.series == null) usage.providers.forEach { Text("${UsageHistory.providerName(it.provider)}: ${it.calls} calls", style = MaterialTheme.typography.bodySmall) }
                        }
                    }
                    usage.apiCost?.takeIf { it.calls > 0 }?.let { cost -> item { UsageCostGroup(cost) } }
                    usage.verifiedWork?.let { work -> item { UsageVerifiedGroup(work) } }
                    // Each computer's worker limit and load; an older desktop says to update instead.
                    item {
                        SettingsGroup("Computers") {
                            Note(if (client.desktopComputers == false) Computers.UPDATE_DESKTOP
                                else "Workers running on each computer, its worker limit and how much room it has.")
                            if (client.desktopComputers != false) OutlinedButton(onClick = onComputers, modifier = Modifier.testTag("usageComputers")) { Text("See computers") }
                        }
                    }
                }
            }
        }
    }
}

/** Usage › Cost at API prices: the desktop's estimate of what the period's tokens would cost at list prices. */
@RequiresApi(29)
@Composable
private fun UsageCostGroup(cost: UsageCost) {
    SettingsGroup("Cost at API prices") {
        Text(UsageCosts.label(cost.costUsd, cost.lowerBound), style = MaterialTheme.typography.titleMedium,
            modifier = Modifier.semantics { contentDescription = "Estimated API cost ${UsageCosts.label(cost.costUsd, cost.lowerBound)}" })
        Note("Estimate at public API list prices for this period. Not a bill.")
        cost.providers.forEach { p ->
            val name = UsageHistory.providerName(p.provider) + (p.profile?.let { " · $it" } ?: "")
            Text("$name: ${UsageCosts.label(p.costUsd, p.lowerBound)}", style = MaterialTheme.typography.bodySmall)
            if (p.unpricedModels.isNotEmpty()) Note("No list price: ${p.unpricedModels.joinToString(", ")}")
        }
        if (cost.unsplitCalls > 0) Note("${cost.unsplitCalls} ${if (cost.unsplitCalls == 1) "call has" else "calls have"} no cache breakdown, so all their input is priced as uncached. That overstates a call that used the cache; Claude Code turns stopped before this update saved only part of their input, so for those it understates.")
        if (cost.unpricedCalls > 0) Note("${cost.unpricedCalls} ${if (cost.unpricedCalls == 1) "call used a model" else "calls used models"} with no list price. Their cost is unknown, not $0.")
        Note("Cache reads, cache writes and uncached input are priced separately when the provider reported them. Prices checked ${cost.pricesChecked}.")
    }
}

/** Usage › Verified work: how often Rem's tickets passed review on their own in the period, as on the desktop. */
@RequiresApi(29)
@Composable
private fun UsageVerifiedGroup(work: VerifiedWork) {
    SettingsGroup("Verified work") {
        val headline = UsageVerified.headline(work)
        if (headline == null) Note("No Rem ticket was accepted or blocked in this period. Choose a longer period to see earlier work.")
        else {
            Text(headline + (work.firstPassPercent?.let { " · $it%" } ?: ""), style = MaterialTheme.typography.titleMedium,
                modifier = Modifier.testTag("usageVerifiedHeadline").semantics { contentDescription = work.line })
            Note(if (work.accepted > 0) "Tickets that passed review first time, with no repair and without you stepping in" else work.line)
            UsageVerified.facts(work).forEach { (label, value) -> VerifiedRow(label, value) }
            val causes = UsageVerified.causeRows(work)
            if (causes.isNotEmpty()) {
                Text("Why tickets were blocked", style = MaterialTheme.typography.labelLarge, modifier = Modifier.padding(top = 8.dp))
                causes.forEach { (label, value) -> VerifiedRow(label, value) }
            }
        }
        Note("Rem's own Kanban tickets that reached Done or Blocked in this period. Only you see these numbers; Rem and its workers never do." +
            (work.historySince.takeIf { it.isNotBlank() }?.let { " History starts ${it.take(10)}." } ?: ""))
    }
}

@Composable
private fun VerifiedRow(label: String, value: String) {
    Row(Modifier.fillMaxWidth().padding(vertical = 2.dp), horizontalArrangement = Arrangement.SpaceBetween) {
        Text(label, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.weight(1f))
        Text(value, style = MaterialTheme.typography.bodySmall)
    }
}

/** The website's privacy page, which is also the policy linked from the Google Play listing. */
internal const val PRIVACY_POLICY_URL = "https://raticode.dev/docs/privacy"

@RequiresApi(29)
@Composable
internal fun MorePage(client: LiveClient, bar: List<String> = LiveNavigation.DEFAULT, onOpen: (String) -> Unit) {
    val context = LocalContext.current
    Column(Modifier.fillMaxSize()) {
        Header("More", if (!client.paired) "Not paired" else if (client.connected) "Encrypted ${client.route}" else "Offline")
        Column(Modifier.weight(1f).verticalScroll(rememberScrollState()).padding(horizontal = 20.dp).testTag("moreList")) {
            ConversationRow("Child lock", "", "Stops every touch in Raticode until your phone's screen lock is entered") { dev.raticode.mobile.childlock.ChildLockRuntime.engage(context) }
            val appLock = remember { dev.raticode.mobile.applock.AppLockRuntime.get(context) }
            ConversationRow("App lock", "", if (appLock.enabled) "On. Asks ${appLock.delay.label.replaceFirstChar { it.lowercase() }}" else "Off. Ask for your fingerprint, face or screen lock when Raticode opens") { onOpen(LiveNavigation.APP_LOCK) }
            // Every destination left off the bottom bar stays one tap away here.
            LiveNavigation.omitted(bar).forEach { destination ->
                when (destination.page) {
                    "Workflows" -> if (client.paired) WorkflowsRow(client) { onOpen("Workflows") }
                        else ConversationRow(destination.title, "", PhoneFeatures.MORE_LINE) { onOpen("Workflows") }
                    // Before pairing the board holds only this phone's tickets, so its row is named like the page it opens.
                    "Kanban" -> ConversationRow(if (client.paired) destination.title else "Board", "", moreRowText(client, destination.page, context)) { onOpen("Kanban") }
                    else -> ConversationRow(destination.title, "", moreRowText(client, destination.page, context)) { onOpen(destination.page) }
                }
            }
            if (!client.paired) ConversationRow("Pair with your computer", "", "Scan the QR code from Raticode on your computer, or paste an invitation") { onOpen("Desktop") }
            else ConversationRow("Connection", "", if (client.connected) "Connected over ${client.route}" else "Reconnect or change the desktop address") { onOpen("Desktop") }
            ConversationRow("Bottom bar", "", "Choose which destinations the bar shows") { onOpen(LiveNavigation.NAV_BAR) }
            ConversationRow("Open with Raticode", "", "Make Raticode the default browser, or open web pages, PDFs and other files from other apps") { onOpen(LiveNavigation.OPEN_WITH) }
            ConversationRow("Storage", "", if (client.storage.limit == dev.raticode.mobile.live.PhoneStorage.NO_LIMIT) "See and remove files on this phone, or limit how much they take"
                else "Up to ${limitWords(client.storage.limit)} of files on this phone. See and remove them") { onOpen(LiveNavigation.STORAGE) }
            ConversationRow("People Rem can reach", "", "Who “brother” or “Mom” means on call and text cards. Kept on this phone") { onOpen(LiveNavigation.PEOPLE) }
            HelpRow()
            // Google Play requires the privacy policy to be reachable from inside the app as well as from its listing.
            ConversationRow("Privacy policy", "", "What Raticode keeps on this phone and what it sends. Opens in your browser") {
                openInBrowser(context, PRIVACY_POLICY_URL)
            }
            Spacer(Modifier.height(16.dp))
            Note(when {
                !client.paired -> PAIR_LATER
                client.desktopControl -> "This phone can use Raticode on your computer. Work runs there under its approval policies."
                else -> DESKTOP_OFF
            })
        }
    }
}

/** This app's version for a problem report. AppUpdates needs Android 10; Help shows on every version the app runs on. */
private fun installedVersionName(context: android.content.Context): String {
    val name = runCatching {
        val manager = context.packageManager
        if (android.os.Build.VERSION.SDK_INT >= 33) manager.getPackageInfo(context.packageName, android.content.pm.PackageManager.PackageInfoFlags.of(0))
        else @Suppress("DEPRECATION") manager.getPackageInfo(context.packageName, 0)
    }.getOrNull()?.versionName
    return dev.raticode.mobile.update.AppUpdateRules.Version.installed(name)?.toString() ?: "unknown"
}

/** The phone's guides on the website, and a GitHub issue that says which app and Android version it came from. */
@Composable
private fun HelpRow() {
    val context = LocalContext.current
    val links = remember {
        PhoneHelp.links(installedVersionName(context), android.os.Build.VERSION.RELEASE.orEmpty(), android.os.Build.VERSION.SDK_INT)
    }
    Column(Modifier.fillMaxWidth().padding(vertical = 18.dp).testTag("moreHelp"), verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Text("Help", style = MaterialTheme.typography.titleMedium)
        Text("Guides for Raticode Mobile, or report a problem on GitHub. Opens in your browser",
            style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
        Row(Modifier.padding(top = 4.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            links.forEach { link -> OutlinedButton(onClick = { openInBrowser(context, link.url) }) { Text(link.label) } }
        }
    }
    HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
}

/** The Voice assistant page's first line before pairing. */
internal const val VOICE_UNPAIRED = "Phone commands such as calls, texts, timers, alarms and the flashlight work now. Anything else you say goes to Rem once this phone is paired."

/** More's last line before pairing. */
internal const val PAIR_LATER = "The browser, the board on this phone, folders on this phone and voice commands for the phone work without a computer. Pair this phone to use Rem and the rest."

@RequiresApi(29)
private fun moreRowText(client: LiveClient, page: String, context: android.content.Context) = when {
    !client.paired && PhoneFeatures.needsComputer(page) -> PhoneFeatures.MORE_LINE
    !client.paired && page == "Kanban" -> "Tickets kept on this phone. Rem's global board shows once paired"
    !client.paired && page == "Explorer" -> "Open files from folders on this phone"
    !client.paired && page == "Browser" -> "Browse the web on this phone"
    else -> moreRowTextPaired(client, page, context)
}

@RequiresApi(29)
private fun moreRowTextPaired(client: LiveClient, page: String, context: android.content.Context) = when (page) {
    "Rem" -> "Chat with Rem and follow its tasks"
    "Threads" -> "Your desktop conversations"
    "Kanban" -> if (client.desktopControl && client.kanban == false) Kanban.UPDATE_DESKTOP else "Every ticket, Rem's proposals, its self-work and tickets on this phone"
    "SourceControl" -> if (client.desktopControl && client.sourceControl == false) "Update Raticode on your computer to use source control here"
        else "Branches, changes and recent commits"
    "Explorer" -> if (client.desktopControl && client.fileExplorer == false) "Update Raticode on your computer to browse its files here"
        else "Browse your open projects and folders on this phone"
    "Approvals" -> if (client.approvals.isEmpty()) "Workflow decisions" else "${client.approvals.size} waiting for you"
    "Settings" -> "Appearance, Rem defaults and self-work, editor and terminal"
    "Usage" -> "Provider limits and activity"
    "Developer" -> if (client.desktopControl && client.developerLogSupported == false) DeveloperLog.UPDATE_DESKTOP
        else "Live application log from your computer, with this phone's connection events"
    "Voice" -> voiceRowText(context)
    "Browser" -> "Browse the web on this phone and open your computer's tabs"
    "Posts" -> if (client.desktopControl && client.desktopPosts == false) Posts.UPDATE_DESKTOP
        else "${Posts.EXPERIMENTAL}. Review and approve social posts Rem and your workflows propose"
    else -> ""
}

private fun voiceRowText(context: android.content.Context) = when (VoiceSetup.support(context)) {
    AssistantSupport.SELECTED -> "Rem is your assistant. Hold power or use the assist gesture"
    AssistantSupport.UNSUPPORTED -> "Needs Android 12 or newer"
    else -> "Talk to Rem with the power button. Set up"
}

/** Voice mode setup on its own page, reached from More and from the launch offer. */
@RequiresApi(29)
@Composable
internal fun VoicePage(client: LiveClient, onBack: (() -> Unit)?) {
    Column(Modifier.fillMaxSize()) {
        Header("Voice assistant", "Talk to Rem from anywhere on this phone", onBack)
        Column(Modifier.weight(1f).verticalScroll(rememberScrollState()).padding(horizontal = 20.dp, vertical = 8.dp).testTag("voicePage"),
            verticalArrangement = Arrangement.spacedBy(12.dp)) {
            if (!client.paired) Callout(VOICE_UNPAIRED, PillTone.ACCENT, Modifier.testTag("voiceUnpaired"), icon = ThreadIcons.Info, title = "Not paired yet")
            VoiceAssistantSettings(client)
        }
    }
}

/** Takes no space and draws nothing, while its content keeps its state. */
private fun Modifier.hiddenKeepingState(): Modifier = clearAndSetSemantics {}.layout { measurable, constraints ->
    measurable.measure(constraints)
    layout(0, 0) {}
}
