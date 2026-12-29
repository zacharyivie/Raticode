package dev.raticode.mobile.ui

import android.content.Context
import android.content.SharedPreferences
import androidx.annotation.RequiresApi
import androidx.compose.foundation.background
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.LazyListState
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.SaveableStateHolder
import androidx.compose.runtime.saveable.Saver
import androidx.compose.runtime.saveable.listSaver
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.saveable.rememberSaveableStateHolder
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.core.content.edit
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LocalLifecycleOwner
import dev.raticode.mobile.live.LinkSource
import dev.raticode.mobile.live.LiveClient
import dev.raticode.mobile.live.RemConversationThread
import dev.raticode.mobile.live.RemConversations
import dev.raticode.mobile.live.RemHome
import dev.raticode.mobile.live.RemMessage
import dev.raticode.mobile.live.RemPerson
import dev.raticode.mobile.live.RemReference
import dev.raticode.mobile.live.RemRich
import dev.raticode.mobile.live.RemSearch
import dev.raticode.mobile.live.RemSend
import dev.raticode.mobile.live.RemTask
import dev.raticode.mobile.live.RemWork
import dev.raticode.mobile.live.Rems
import kotlinx.coroutines.launch
import org.json.JSONObject

/** Whether Mine is on, kept on this phone so the Conversations screen comes back the way it was left, as on the desktop. */
internal object ConversationPrefs {
    private const val MINE = "mine"
    private fun prefs(context: Context) = context.getSharedPreferences("rem_conversations", Context.MODE_PRIVATE)
    fun mine(context: Context) = mine(prefs(context))
    fun mine(prefs: SharedPreferences) = prefs.getBoolean(MINE, false)
    fun saveMine(context: Context, on: Boolean) = saveMine(prefs(context), on)
    fun saveMine(prefs: SharedPreferences, on: Boolean) = prefs.edit { putBoolean(MINE, on) }
}

/**
 * The Conversations screen, opened from Rem's chat as the desktop's Conversations pane is beside it: each conversation
 * thread in Pinned, For you, Unread and Read, newest activity first, with a spinner while its tasks run. For you holds the
 * unread threads you started or replied in, as the desktop decides; tapping a section's header closes or opens it. Mine in the
 * header lists only the threads you started or replied in, read or not, and [remFilter] (the Rem picked at the top of the chat)
 * only the threads that Rem wrote in, with Show everyone ([onRemFilter]). An opened thread starts at its newest message,
 * with Rem's message box under it that writes in the thread ([ConversationThreadView]); each thread's draft, quote and
 * place stay in [saved] while others open and while a task covers it. A task line opens its task ([onTask]). Pinning,
 * renaming and marking read change a thread here too.
 */
@RequiresApi(29)
@Composable
internal fun ColumnScope.RemConversationsScreen(client: LiveClient, home: RemHome?, openId: String?, onOpen: (String?) -> Unit,
                                    onTask: (String) -> Unit, remFilter: String? = null,
                                    onRemFilter: (String?) -> Unit = {}, saved: SaveableStateHolder = rememberSaveableStateHolder(),
                                    onChange: (JSONObject) -> Unit = { client.desktopAction(RemConversations.CHANGE, it) },
                                    onBack: () -> Unit) = saved.SaveableStateProvider("conversations") {
    val threads = home?.conversationThreads.orEmpty()
    var query by rememberSaveable { mutableStateOf("") }
    var selected by rememberSaveable(stateSaver = SelectedConversationSaver) { mutableStateOf<RemConversationThread?>(null) }
    val openedHistory = if (openId != null && home != null) rememberSaveable(openId) { home.historyId } else null
    val cleared = openedHistory != null && openedHistory != home?.historyId
    LaunchedEffect(cleared) { if (cleared) { selected = null; onOpen(null) } }
    val open = openId?.takeUnless { cleared }?.let { id -> selected?.takeIf { it.id == id } ?: threads.firstOrNull { it.id == id } ?: RemConversationThread(id, "Conversation") }
    fun canChange() = client.connected && client.desktopControl
    // Closed sections, by name, kept while threads open and close and across a rotation.
    var closed by rememberSaveable { mutableStateOf("") }
    val collapsed = closed.split(',').filter { it.isNotBlank() }.toSet()
    val context = LocalContext.current
    var mine by remember { mutableStateOf(ConversationPrefs.mine(context)) }
    val setMine: (Boolean) -> Unit = { mine = it; ConversationPrefs.saveMine(context, it) }
    // A Rem the desktop no longer lists shows everyone, as in the chat.
    val remId = remFilter?.takeIf { id -> home == null || (home.severalRems && home.rems.any { it.id == id }) }
    val words = if (home?.conversationSearch != false) query.trim() else ""
    val results = remember(home?.historyId, words, mine, remId) { ConversationResults() }
    // Re-read the same number of pages after recreation. Never put a growing result list in the saved state.
    var pages by rememberSaveable(words, mine, remId) { mutableIntStateOf(1) }
    val position = key(words, mine, remId) { rememberLazyListState() }
    LaunchedEffect(results, pages, results.retry, openId, client.connected, client.desktopControl, home?.conversationSearch) {
        if (openId != null || words.isEmpty() || !canChange() || home?.conversationSearch != true) return@LaunchedEffect
        if (results.loaded == 0) kotlinx.coroutines.delay(RemSearch.DELAY_MS)
        while (results.loaded < pages && (results.loaded == 0 || results.next != null)) {
            results.loading = true
            val page = client.searchConversations(words, mine, remId, results.next)
            results.loading = false
            results.failed = page == null
            if (page == null) break
            results.threads = (results.threads + page.threads).distinctBy { it.id }
            results.next = page.next
            results.loaded++
        }
    }
    Header(open?.title ?: "Conversations", if (open == null) "" else "${open.replies} ${if (open.replies == 1) "reply" else "replies"}",
        onBack = onBack, backLabel = if (open == null) "Back to chat" else "Back to conversations") {
        if (open == null && threads.isNotEmpty()) MineChip(mine, setMine)
    }
    if (open == null && home != null) {
        if (home.conversationSearch) {
            OutlinedTextField(query, { query = it.take(RemSearch.MAX_QUERY) },
                Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 6.dp).testTag("conversationSearch"),
                singleLine = true, label = { Text("Search conversation names") }, shape = MaterialTheme.shapes.large,
                leadingIcon = { Icon(ThreadIcons.Search, null) },
                trailingIcon = { if (query.isNotEmpty()) IconButton(onClick = { query = "" }) { Icon(ThreadIcons.Close, "Clear search") } })
        }
        RemShowing(home, remId, onRemFilter)
    }
    Box(Modifier.weight(1f)) {
        DesktopGate(client, "rem.home", "Loading Rem's conversations from your desktop…") {
            if (home == null) return@DesktopGate
            if (open != null) saved.SaveableStateProvider("conversation-${home.historyId}-${open.id}") {
                ConversationThreadView(client, home, open, onTask, onRead = { read ->
                    onChange(RemConversations.change(read, read = true))
                    if (selected?.id == read.id) selected = read.copy(unread = false, forYou = false)
                    results.threads = results.threads.map {
                        if (it.id == read.id && it.seq == read.seq) it.copy(unread = false, forYou = false) else it
                    }
                })
            } else if (words.isNotEmpty()) {
                LazyColumn(Modifier.fillMaxSize(), state = position, contentPadding = PaddingValues(horizontal = 10.dp, vertical = 6.dp)) {
                    items(results.threads, key = { it.id }) { thread ->
                        ConversationRow(thread, RemConversations.people(thread, home.rems, home.remsFormer), false,
                            onOpen = { selected = it; onOpen(it.id) }, onChange = {}, onRename = {})
                    }
                    item {
                        Column(Modifier.fillMaxWidth().padding(12.dp), horizontalAlignment = Alignment.CenterHorizontally) {
                            when {
                                !canChange() -> Text("Connect to your computer to search conversation names.")
                                results.loading -> LinearProgressIndicator(Modifier.fillMaxWidth())
                                results.failed -> {
                                    Text("Couldn't search conversation names.")
                                    TextButton(onClick = { results.retry++ }) { Text("Retry") }
                                }
                                results.threads.isEmpty() -> Text("No matching conversation names.", style = MaterialTheme.typography.bodyMedium)
                                results.next != null -> TextButton(onClick = { pages++ }) { Text("Show more matches") }
                            }
                        }
                    }
                }
            } else ConversationList(threads, home.rems, home.remsFormer, canChange(), collapsed,
                onToggle = { closed = RemConversations.toggle(collapsed, it).joinToString(",") }, onOpen = { selected = null; onOpen(it.id) },
                onChange = { if (canChange()) onChange(it) }, onRename = client::renameConversation,
                onMarkAllRead = { if (canChange()) client.markConversationThreadsRead(it) },
                mine = mine, remId = remId, onShowAll = { setMine(false) })
        }
    }
}

// Save only what the opened thread needs. An older match may never appear in rem.home.
private val SelectedConversationSaver = Saver<RemConversationThread?, List<Any?>>(
    save = { it?.let { t -> listOf(t.id, t.title, t.replies, t.unread, t.seq, t.latestId) }.orEmpty() },
    restore = { if (it.isEmpty()) null else RemConversationThread(it[0] as String, it[1] as String, replies = it[2] as Int,
        unread = it[3] as Boolean, seq = it[4] as Long?, latestId = it[5] as String) }
)

private class ConversationResults {
    var threads by mutableStateOf(emptyList<RemConversationThread>())
    var loaded = 0
    var next by mutableStateOf<Long?>(null)
    var loading by mutableStateOf(true)
    var failed by mutableStateOf(false)
    var retry by mutableIntStateOf(0)
}

/**
 * Mine: on, the list holds only the conversation threads you started or replied in, read or not. A chip that fills and shows a
 * check while on;
 * TalkBack reads it as a toggle named for what it lists.
 */
@Composable
internal fun MineChip(mine: Boolean, onChange: (Boolean) -> Unit) {
    FilterChip(mine, { onChange(!mine) }, label = { Text("Mine") },
        leadingIcon = { Icon(if (mine) ThreadIcons.Check else ThreadIcons.User, null, Modifier.size(16.dp)) },
        modifier = Modifier.padding(end = 4.dp).testTag("conversationsMine")
            .semantics { contentDescription = "Mine: only conversation threads you started or replied in" })
}

/**
 * The sections of conversation threads. [all] is every thread the desktop listed; with [mine] only yours show and with [remId]
 * only that Rem's, and when that leaves none it says so, with Show every conversation thread ([onShowAll]) while Mine is on.
 */
@Composable
internal fun ConversationList(all: List<RemConversationThread>, rems: List<RemPerson>, former: Map<String, RemPerson>, canChange: Boolean,
                             collapsed: Set<String>, onToggle: (String) -> Unit, onOpen: (RemConversationThread) -> Unit, onChange: (JSONObject) -> Unit,
                             onRename: suspend (RemConversationThread, String) -> String?,
                             onMarkAllRead: (List<RemConversationThread>) -> Unit,
                             mine: Boolean = false, remId: String? = null, onShowAll: () -> Unit = {}) {
    var renaming by rememberSaveable(stateSaver = SelectedConversationSaver) { mutableStateOf<RemConversationThread?>(null) }
    renaming?.let { original ->
        RenameConversation(original, all.firstOrNull { it.id == original.id } ?: original, canChange, onRename) { renaming = null }
    }
    if (all.isEmpty()) {
        Text("No conversation threads yet. Reply to a message in Rem's chat and it starts one here.",
            Modifier.padding(20.dp), style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
        return
    }
    val threads = remember(all, mine, remId) { RemConversations.filter(all, mine, remId) }
    if (threads.isEmpty()) {
        val name = remId?.let { Rems.byId(rems, it, former).name }
        val words = if (mine) name?.let { "You haven't started or replied in a conversation thread with $it yet." }
            ?: "You haven't started or replied in a conversation thread yet."
        else "${name ?: "Rem"} hasn't written in a conversation thread yet."
        Column(Modifier.fillMaxWidth().padding(20.dp).testTag("remConversationsNone"), horizontalAlignment = Alignment.CenterHorizontally,
            verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(words, style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant, textAlign = TextAlign.Center)
            if (mine) TextButton(onClick = onShowAll) { Text("Show every conversation thread") }
        }
        return
    }
    val groups = remember(threads) { RemConversations.groups(threads) }
    val people = remember(threads, rems, former) { threads.associate { it.id to RemConversations.people(it, rems, former) } }
    val row: @Composable (RemConversationThread) -> Unit = { thread ->
        ConversationRow(thread, people.getValue(thread.id), canChange, onOpen, onChange) { renaming = thread }
    }
    LazyColumn(Modifier.fillMaxSize().testTag("remConversations"), contentPadding = PaddingValues(horizontal = 10.dp, vertical = 6.dp),
        verticalArrangement = Arrangement.spacedBy(4.dp)) {
        // Mark all read clears For you and Unread together; it sits on the first of the two shown.
        val unread = groups.forYou + groups.unread
        val markAll: @Composable () -> Unit = {
            if (canChange) TextButton(onClick = { onMarkAllRead(unread) },
                modifier = Modifier.semantics { contentDescription = "Mark all ${unread.size} unread conversation ${if (unread.size == 1) "thread" else "threads"} as read" }) {
                Text("Mark all read")
            }
        }
        fun section(name: String, label: String, list: List<RemConversationThread>, icon: @Composable () -> Unit, action: (@Composable () -> Unit)? = null) {
            val open = name !in collapsed
            item(key = name) {
                ThreadGroupHeader(label, list.size, icon, open = open, onToggle = { onToggle(name) }, headerToggles = true, action = action)
            }
            if (open) items(list, key = { "$name-${it.id}" }) { row(it) }
        }
        if (groups.pinned.isNotEmpty()) section("pinned", "Pinned", groups.pinned, { Icon(ThreadIcons.Pin, null, Modifier.size(12.dp)) })
        if (groups.forYou.isNotEmpty()) section("for-you", "For you", groups.forYou,
            { Icon(ThreadIcons.User, null, Modifier.size(13.dp), tint = MaterialTheme.colorScheme.primary) }, markAll)
        if (groups.unread.isNotEmpty()) section("unread", "Unread", groups.unread, { UnreadDot() }, markAll.takeIf { groups.forYou.isEmpty() })
        section("read", "Read", groups.read, { Icon(ThreadIcons.Check, null, Modifier.size(12.dp)) })
    }
}

@Composable
private fun RenameConversation(original: RemConversationThread, current: RemConversationThread, canChange: Boolean,
                               save: suspend (RemConversationThread, String) -> String?, close: () -> Unit) {
    val scope = rememberCoroutineScope()
    var name by rememberSaveable(original.id) { mutableStateOf(original.title) }
    var attempted by rememberSaveable(original.id) { mutableStateOf(original.title) }
    var failure by rememberSaveable(original.id) { mutableStateOf<String?>(null) }
    var saving by remember { mutableStateOf(false) }
    val changed = current.title != original.title
    val replace = changed && failure != null
    AlertDialog(onDismissRequest = { if (!saving) close() }, title = { Text("Rename conversation thread") },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedTextField(name, { name = it.take(160) }, Modifier.fillMaxWidth().testTag("remConversationName"),
                    readOnly = saving, singleLine = true, label = { Text("Name") })
                if (replace && current.title != attempted) {
                    Text("The name changed to “${current.title}”.", style = MaterialTheme.typography.bodyMedium)
                } else if (failure != null) {
                    Text(failure.orEmpty(), color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodyMedium)
                    Text("Last seen on this phone: ${current.title}", style = MaterialTheme.typography.bodySmall)
                } else {
                    Text("Clear the name to use the first message or the objective name.", style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
            }
        },
        confirmButton = {
            val focus = LocalFocusManager.current
            TextButton(enabled = canChange && !saving, onClick = {
                // Leave room for both names if the save fails with the keyboard open.
                focus.clearFocus()
                val title = name.trim().replace(Regex("""\s+"""), " ")
                when {
                    saving -> return@TextButton
                    title == original.title || title == current.title -> close()
                    changed && !replace -> failure = "The name changed."
                    else -> {
                        val expected = if (replace) current else original
                        saving = true
                        scope.launch {
                            failure = save(expected, title)
                            attempted = expected.title
                            saving = false
                            if (failure == null) close()
                        }
                    }
                }
            }) { Text(if (saving) "Saving…" else if (replace) "Replace" else "Save") }
        },
        dismissButton = { TextButton(enabled = !saving, onClick = close) { Text("Cancel") } })
}

@Composable
private fun ConversationRow(thread: RemConversationThread, people: RemConversations.People, canChange: Boolean,
                            onOpen: (RemConversationThread) -> Unit, onChange: (JSONObject) -> Unit,
                            onRename: () -> Unit) {
    var menu by remember { mutableStateOf(false) }
    Row(Modifier.fillMaxWidth().clip(RoundedCornerShape(12.dp)).testTag("conversation-${thread.id}"), verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f).clickable(onClickLabel = "Open conversation thread") {
            onOpen(thread)
        }.padding(start = 10.dp, end = 4.dp, top = 12.dp, bottom = 12.dp),
            verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(thread.title, Modifier.weight(1f), style = MaterialTheme.typography.bodyMedium,
                    fontWeight = if (thread.unread) FontWeight.SemiBold else FontWeight.Medium, maxLines = 1, overflow = TextOverflow.Ellipsis)
                ConversationStamp(thread.updatedAt, LocalRemColors.current.muted)
            }
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                if (!canChange && thread.pinned) Icon(ThreadIcons.Pin, "Pinned", Modifier.size(14.dp))
                ThreadPictures(people)
                people.starter?.let { (label, rem) -> StarterPill(label, rem == null) }
                Text("${thread.replies} ${if (thread.replies == 1) "reply" else "replies"}", style = MaterialTheme.typography.labelSmall,
                    color = LocalRemColors.current.muted, maxLines = 1)
                Spacer(Modifier.weight(1f))
                // As on the desktop: running wins over unread.
                if (thread.running) CircularProgressIndicator(Modifier.size(14.dp).semantics { contentDescription = "Tasks running" }, strokeWidth = 1.5.dp)
                else if (thread.unread) Box(Modifier.semantics { contentDescription = "New activity" }) { UnreadDot() }
            }
        }
        if (canChange) Box {
            IconButton(onClick = { menu = true }) { Icon(ThreadIcons.More, "Options for ${thread.title}") }
            DropdownMenu(menu, onDismissRequest = { menu = false }) {
                DropdownMenuItem(text = { Text("Rename") }, onClick = { menu = false; onRename() })
                DropdownMenuItem(text = { Text(if (thread.unread) "Mark as read" else "Mark as unread") },
                    onClick = { menu = false; onChange(RemConversations.change(thread, read = thread.unread)) })
                DropdownMenuItem(text = { Text(if (thread.pinned) "Unpin" else "Pin") },
                    onClick = { menu = false; onChange(RemConversations.change(thread, pinned = !thread.pinned)) })
            }
        }
    }
}

/**
 * When a thread last changed or a message was sent, worded as Rem's chat words its stamps and as the desktop's
 * Conversations pane does: "1:51 PM" today, "Yesterday, 4:30 PM", "Dec 1, 11:08 AM", with the year only for another
 * year. TalkBack reads the full date. Nothing shows when the desktop sent no usable date.
 */
@Composable
private fun ConversationStamp(value: String, color: androidx.compose.ui.graphics.Color) {
    val use24Hour = use24HourClock()
    val stamp = messageDate(value)?.let { messageStamp(it, use24Hour = use24Hour) } ?: return
    Text(stamp.label, Modifier.semantics { contentDescription = stamp.full }.testTag("conversationStamp"),
        style = MaterialTheme.typography.labelSmall, color = color, maxLines = 1)
}

/** The pictures of the Rems that wrote in a thread, left to right, each overlapping the one before a little, then "+N". */
@Composable
private fun ThreadPictures(people: RemConversations.People) {
    if (people.pictures.isEmpty()) return
    val size = 24.dp
    val step = size - 6.dp
    val ring = MaterialTheme.colorScheme.background
    val count = people.pictures.size + if (people.more > 0) 1 else 0
    Box(Modifier.width(size + step * (count - 1)).height(size).testTag("conversationPictures")
        .semantics(mergeDescendants = true) { contentDescription = "Rems in it: ${people.names.joinToString(", ")}" }) {
        people.pictures.forEachIndexed { index, person ->
            Box(Modifier.offset(x = step * index).size(size).background(ring, CircleShape), contentAlignment = Alignment.Center) {
                RemPicture(person, size - 4.dp)
            }
        }
        if (people.more > 0) Box(Modifier.offset(x = step * people.pictures.size).size(size).background(ring, CircleShape).padding(2.dp)
            .background(MaterialTheme.colorScheme.surfaceVariant, CircleShape), contentAlignment = Alignment.Center) {
            Text("+${people.more}", style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1)
        }
    }
}

/** Who started a thread: "You" on your bubble colour, or the Rem's name on Rem's sage. */
@Composable
private fun StarterPill(label: String, yours: Boolean) {
    val colors = LocalRemColors.current
    Text(label, Modifier.widthIn(max = 120.dp).background(if (yours) colors.bubble else colors.sage, RoundedCornerShape(50))
        .padding(horizontal = 8.dp, vertical = 2.dp).semantics { contentDescription = "Started by $label" }.testTag("conversationStarter"),
        style = MaterialTheme.typography.labelSmall, fontWeight = FontWeight.SemiBold, color = if (yours) colors.bubbleInk else colors.sageInk,
        maxLines = 1, overflow = TextOverflow.Ellipsis)
}

/**
 * One conversation thread. Each message shows as Rem's chat shows it: Rem's words as Markdown with its file mentions and
 * links, yours as you wrote them, folded with Show more when long; attachments and files Rem sent, linked files as chips and a task line,
 * which opens the task. It opens at its newest message and follows new ones while you are at the end, as the desktop's open
 * conversation does; scrolling up stops that until you come back down.
 *
 * While Use Raticode from this phone is on ([writable]) and the computer takes replies, Rem's message box sits under it,
 * saying "Message this conversation": what you send replies to the thread's first message, so it joins the thread, and
 * goes the way the chat's messages go, queued on this phone while offline. Reply under a message quotes that one in the
 * box instead. Your messages still on this phone show at the end until the computer has them. [sender] stands in for
 * the phone's own sending in tests.
 */
@RequiresApi(29)
@Composable
internal fun ConversationThreadView(client: LiveClient, home: RemHome, thread: RemConversationThread, onTask: (String) -> Unit,
                                    writable: Boolean = client.desktopControl, sender: RemSender? = null,
                                    onRead: (RemConversationThread) -> Unit = {}) {
    // Each thread keeps its own draft, quote, files and place.
    key(home.historyId, thread.id) { ConversationThreadBody(client, home, thread, onTask, writable && home.replies, sender, onRead) }
}

private class ConversationPosition(val list: LazyListState, val followEnd: Boolean)

@RequiresApi(29)
@Composable
private fun ConversationThreadBody(client: LiveClient, home: RemHome, thread: RemConversationThread, onTask: (String) -> Unit,
                                   canReply: Boolean, sender: RemSender?,
                                   onRead: (RemConversationThread) -> Unit) {
    val pages = client.loadedConversation(home.historyId, thread.id)
    var loading by remember { mutableStateOf(false) }
    var failed by remember { mutableStateOf(false) }
    var direct by remember { mutableStateOf(emptyList<RemMessage>()) }
    var earlier by remember { mutableIntStateOf(0) }
    var loadingEarlier by remember { mutableStateOf(false) }
    var earlierFailed by remember { mutableStateOf(false) }
    val cached = pages.messages + client.remEarlierExtras + client.remEarlier + home.replyExtras + home.messages
    val messages = remember(thread.id, cached, direct) { RemConversations.messages(thread.id, cached, direct) }
    // Some replies before the direct page may already be on the phone. Keep the desktop's
    // cursor for the next request, but offer only the number of replies still missing.
    val missingEarlier = remember(messages, direct, earlier) {
        if (earlier == 0) 0 else {
            val cachedBefore = messages.indexOfFirst { it.id == direct[1].id } - 1 // Exclude the root.
            (earlier - cachedBefore).coerceAtLeast(0)
        }
    }
    // Keep the sequence paired with the message selected at open, even across a refresh during Retry.
    val selected = remember { thread }
    val target = remember(messages) { RemConversations.readTarget(selected, messages) }
    val incomplete = !home.conversationPages && home.conversationSearch && direct.isEmpty() && messages.size <= selected.replies
    val missing = messages.isEmpty() || incomplete ||
        (selected.unread && target == null && earlier == 0 && pages.messages.isEmpty())
    var requested by remember(client.connected, missing) { mutableStateOf(false) }
    var attempt by remember { mutableIntStateOf(0) }
    val load = { requested = false; attempt += 1 }
    LaunchedEffect(missing, client.connected, attempt) {
        if (missing && client.connected) {
            if (home.conversationPages) client.loadConversationPage(home.historyId, thread.id, "")
            else if (home.conversationSearch) {
                client.conversationMessages(selected.id)?.let { page ->
                    earlier = page.earlier
                    direct = page.messages
                }
            } else {
                val through = selected.latestId.takeIf { messages.isNotEmpty() && it.isNotBlank() } ?: selected.id
                client.loadEarlierRem(through = through)
            }
            requested = true
        }
    }
    val error = when {
        !requested -> ""
        home.conversationSearch -> "Couldn't load this conversation."
        client.remHistoryBusy -> ""
        else -> client.remHistoryError.ifBlank { "Couldn't load this conversation." }
    }
    if (messages.isEmpty()) {
        ConversationThreadWaiting(thread, client.connected, error, load)
        return
    }
    // Page-only tickets live as long as these replies. Prefer fresh titles from the chat.
    val currentTickets = LocalRemTickets.current
    val tickets = remember(pages.tickets, currentTickets) { pages.tickets + currentTickets }
    val first = messages.first()
    val inThread = remember(messages) { messages.mapTo(HashSet()) { it.id } }
    // Your messages to this thread still in this phone's outbox, until the computer's chat has them.
    val queued = remember(client.remQueued, cached, inThread) {
        val known = cached.mapTo(HashSet()) { it.id } + inThread
        client.remQueued.filter { it.refersTo in inThread && it.id !in known }
    }
    val before = remember(thread, messages, home.conversationPages) {
        if (home.conversationPages) RemConversations.before(thread, messages) else null
    }
    val rows = remember(messages, before) { if (before == null) messages else listOf(first, null) + messages.drop(1) }
    val last = rows.size + queued.size - 1
    // The earlier replies button or a page above the reader can change while a task is open.
    // Save the actual message and its pixel offset, resolving its new row only on return.
    val position = rememberSaveable(saver = listSaver<ConversationPosition, Any>(
        save = { position ->
            val state = position.list
            val item = state.layoutInfo.visibleItemsInfo.firstOrNull {
                it.index >= state.firstVisibleItemIndex && it.key != "earlier-replies"
            }
            if (item == null || !state.canScrollForward) emptyList() else listOf(item.key, item.offset)
        },
        restore = { (id, offset) ->
            val index = rows.indexOfFirst { it?.id == id }
            // A saved anchor means there was more to read, even within the final row.
            if (index < 0) null else ConversationPosition(LazyListState(index, -(offset as Int)), followEnd = false)
        }
    )) { ConversationPosition(LazyListState(last), followEnd = true) }
    val list = position.list
    val lifecycle by LocalLifecycleOwner.current.lifecycle.currentStateFlow.collectAsState()
    val foreground = lifecycle.isAtLeast(Lifecycle.State.RESUMED)
    val visible by remember(list, target) { derivedStateOf { list.layoutInfo.visibleItemsInfo.any { it.key == target } } }
    var marked by remember { mutableStateOf(false) }
    if (selected.unread && thread.unread && !marked && visible && foreground && client.connected && client.desktopControl) {
        LaunchedEffect(target) {
            marked = true
            onRead(selected)
        }
    }
    // Follow new messages only while you're at the end; reading further up is never interrupted.
    var pinned by remember(list) { mutableStateOf(position.followEnd) }
    LaunchedEffect(list) {
        snapshotFlow { list.isScrollInProgress to !list.canScrollForward }.collect { (scrolling, atEnd) -> if (scrolling || atEnd) pinned = atEnd }
    }
    val newest = queued.lastOrNull()?.id ?: messages.last().id
    LaunchedEffect(newest) { if (pinned) scrollToEnd(list, last) }
    KeepEndOnShrink(list, pinned, last)
    NearbyThumbnails(client, list) { rows.getOrNull(it) }
    var draft by rememberSaveable { mutableStateOf("") }
    // The message the next one quotes; none replies to the thread's first message.
    var replyTo by rememberSaveable(stateSaver = ReplyTargetSaver) { mutableStateOf<RemReference?>(null) }
    var focusRequest by remember { mutableIntStateOf(0) }
    val reply: (RemMessage) -> Unit = { message -> replyTo = RemRich.replyTarget(message).takeIf { message.id != first.id }; focusRequest += 1 }
    val scope = rememberCoroutineScope()
    var place by remember { mutableStateOf<Pair<Any, Int>?>(null) }
    // Resolve the key after Compose has installed the new list, so a refresh
    // during the request can't leave an index pointing at the wrong reply.
    LaunchedEffect(pages) {
        val (id, offset) = place ?: return@LaunchedEffect
        place = null
        val index = rows.indexOfFirst { it?.id == id }
        if (index > 0) list.scrollToItem(index, -offset)
    }
    fun earlier() {
        if (before == null || loading) return
        pinned = false
        loading = true
        failed = false
        scope.launch {
            failed = !client.loadConversationPage(home.historyId, thread.id, before)
            loading = false
            if (failed) return@launch
            // Keep the first visible reply at its pixel offset, even with the root
            // and the button above it. The user may have scrolled while we loaded.
            place = list.layoutInfo.visibleItemsInfo.firstOrNull { it.index >= 2 }?.let { it.key to it.offset }
        }
    }
    // The box's quote scrolls up to the message it quotes.
    val show: (String) -> Unit = { id ->
        rows.indexOfFirst { it?.id == id }.takeIf { it >= 0 }?.let { index ->
            pinned = false
            scope.launch { list.animateScrollToItem(index) }
        }
    }
    val save = rememberRemFileSaver(client)
    val open = rememberFileOpener(client, onSave = save)
    val appSender = remember(client) { client.remSender() }
    Column(Modifier.fillMaxSize()) {
        LazyColumn(Modifier.weight(1f).fillMaxWidth().testTag("remConversationThread"), state = list, contentPadding = PaddingValues(12.dp),
            verticalArrangement = Arrangement.spacedBy(6.dp)) {
            items(rows, key = { it?.id ?: "earlier-replies" }) { message ->
                if (message == null) {
                    Box(Modifier.fillMaxWidth(), contentAlignment = Alignment.Center) {
                        TextButton(onClick = ::earlier, enabled = !loading, modifier = Modifier.testTag("conversationEarlier")) {
                            Text(if (loading) "Loading earlier replies…" else if (failed) "Retry loading earlier replies" else "Load earlier replies")
                        }
                    }
                    return@items
                }
                val person = if (message.role == "user") null else Rems.byId(home.rems, Rems.authorOf(message.remId), home.remsFormer)
                val author = person?.name ?: "You"
                // Yours on a soft tint of your bubble colour, as on the desktop.
                Surface(shape = MaterialTheme.shapes.medium, color = if (person == null) LocalRemColors.current.bubble.copy(alpha = .55f) else MaterialTheme.colorScheme.background,
                    modifier = Modifier.fillMaxWidth().testTag("conversationMessage-${message.id}")) {
                    Column(Modifier.padding(horizontal = 10.dp, vertical = 8.dp), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                        Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                            person?.let { RemPicture(it, 20.dp) }
                            Text(author, style = MaterialTheme.typography.labelLarge)
                            ConversationStamp(message.createdAt, MaterialTheme.colorScheme.onSurfaceVariant)
                        }
                        val source = LinkSource.of("rem", null, message.id)
                        val body = message.body.trim()
                        if (body.isNotBlank()) FoldableText(toggleColor = MaterialTheme.colorScheme.primary) {
                            SelectionContainer {
                                if (person == null) Text(body, style = MaterialTheme.typography.bodyMedium)
                                // The size of the text before, as shared threads draw Markdown.
                                else CompositionLocalProvider(LocalMarkdownStyle provides threadMarkdownStyle(), LocalRemTickets provides tickets) {
                                    ChatMarkdown(body, source = source, mentions = message.fileMentions, images = message.imageMode)
                                }
                            }
                        }
                        if (message.attachments.isNotEmpty()) MessageAttachments(message.attachments, messageId = message.id)
                        if (message.files.isNotEmpty()) RemReplyFiles(client, message.files, save, open)
                        if (message.linkedFiles.isNotEmpty()) LinkedFileTiles(message.linkedFiles, source, compact = true)
                        message.work?.let { work -> ThreadTaskLine(work, home.tasks.firstOrNull { it.id == work.taskId }, message.id, onTask) }
                        if (canReply && message.state != "failed") TextButton(onClick = { reply(message) }, contentPadding = PaddingValues(horizontal = 6.dp),
                            modifier = Modifier.heightIn(min = 32.dp).testTag("conversationReply-${message.id}")) { Text("Reply") }
                    }
                }
                if (message.id == first.id && missingEarlier > 0) {
                    Column(Modifier.fillMaxWidth(), horizontalAlignment = Alignment.CenterHorizontally) {
                        if (earlierFailed) Text("Couldn't load earlier replies.", color = MaterialTheme.colorScheme.error)
                        TextButton(enabled = client.connected && !loadingEarlier, onClick = {
                            loadingEarlier = true
                            earlierFailed = false
                            scope.launch {
                                val page = client.conversationMessages(first.id, before = direct[1].id)
                                if (page == null) earlierFailed = true
                                else {
                                    earlier = page.earlier
                                    direct = direct.take(1) + page.messages.drop(1) + direct.drop(1)
                                }
                                loadingEarlier = false
                            }
                        }) {
                            Text(when {
                                loadingEarlier -> "Loading earlier replies…"
                                earlierFailed -> "Retry"
                                missingEarlier == 1 -> "Show 1 earlier reply"
                                else -> "Show earlier replies (%,d)".format(missingEarlier)
                            })
                        }
                    }
                }
            }
            items(queued, key = { "queued-" + it.id }) { message ->
                RemQueuedRow(message.text, message.fileIds.map { id -> client.files.firstOrNull { it.id == id }?.name ?: "Attachment" },
                    message.refersTo?.takeIf { it != first.id }?.let { id -> messages.firstOrNull { it.id == id } }?.let(RemRich::replyTarget),
                    RemSend.queuedNote(client.connected))
            }
        }
        if (missing) Column(Modifier.padding(horizontal = 12.dp)) { ConversationLoadStatus(client.connected, error, load) }
        if (canReply) RemComposer(client, home, draft, replyTo, onReplyTo = { replyTo = it }, onShowReply = show, focusRequest = focusRequest,
            threadReply = remember(first) { RemRich.replyTarget(first) }, sender = sender ?: appSender) { draft = it }
    }
}

/** A task message's line, which opens the task as the chat's task card does while the desktop still has it. */
@Composable
private fun ThreadTaskLine(work: RemWork, task: RemTask?, messageId: String, onTask: (String) -> Unit) {
    val opens = work.taskId.isNotBlank() && work.taskAvailable
    Row(Modifier.heightIn(min = 40.dp).clip(RoundedCornerShape(8.dp))
        .clickable(enabled = opens, role = Role.Button, onClickLabel = "Open task") { onTask(work.taskId) }
        .padding(end = 6.dp).testTag("conversationTask-$messageId"),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(4.dp)) {
        Text(threadWorkLine(work, task, use24HourClock()), Modifier.weight(1f, fill = false), style = MaterialTheme.typography.labelMedium,
            color = if (opens) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurfaceVariant)
        if (opens) Icon(ThreadIcons.ChevronRight, null, Modifier.size(14.dp), tint = MaterialTheme.colorScheme.primary)
    }
}

/**
 * A task message's line in a conversation thread: its title and where it stands now in words, such as "Fix it · Working",
 * as the desktop's thread shows it. A task the phone doesn't list falls back to the run state the message was written with.
 */
internal fun threadWorkLine(work: RemWork, task: RemTask?, use24Hour: Boolean = false): String {
    val status = workStatus(work, task, use24Hour) ?: work.state.takeIf { it.isNotBlank() }?.let { RemTaskStatus.run(it).label }
    return listOf(task?.title ?: work.title, status.orEmpty()).filter { it.isNotBlank() }.joinToString(" · ")
}

/**
 * An older conversation thread while its messages load: what its row already says, its title and how many replies it
 * has, rather than a bare loading line; offline, that it loads once the phone reconnects.
 */
@Composable
internal fun ConversationThreadWaiting(thread: RemConversationThread, connected: Boolean, error: String, retry: () -> Unit = {}) {
    Column(Modifier.fillMaxWidth().padding(12.dp).testTag("conversationWaiting"), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Surface(shape = MaterialTheme.shapes.medium, color = MaterialTheme.colorScheme.surfaceVariant, modifier = Modifier.fillMaxWidth()) {
            Column(Modifier.padding(horizontal = 10.dp, vertical = 8.dp), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                Text(thread.title, style = MaterialTheme.typography.titleSmall, maxLines = 3, overflow = TextOverflow.Ellipsis)
                if (thread.replies > 0) Text(if (thread.replies == 1) "1 reply" else "${thread.replies} replies",
                    style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
        }
        ConversationLoadStatus(connected, error, retry)
    }
}

@Composable
private fun ConversationLoadStatus(connected: Boolean, error: String, retry: () -> Unit) {
    if (connected && error.isBlank()) LinearProgressIndicator(Modifier.fillMaxWidth())
    Text(error.ifBlank { if (connected) "Loading its messages from your computer…" else "Not connected. Its messages load from your computer once this phone reconnects." },
        style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
    if (connected && error.isNotBlank()) OutlinedButton(onClick = retry) { Text("Retry") }
}
