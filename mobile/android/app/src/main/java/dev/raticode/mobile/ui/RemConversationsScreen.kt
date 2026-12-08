package dev.raticode.mobile.ui

import android.content.Context
import android.content.SharedPreferences
import androidx.annotation.RequiresApi
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.core.content.edit
import dev.raticode.mobile.live.LinkSource
import dev.raticode.mobile.live.LiveClient
import dev.raticode.mobile.live.RemConversationThread
import dev.raticode.mobile.live.RemConversations
import dev.raticode.mobile.live.RemHome
import dev.raticode.mobile.live.RemMessage
import dev.raticode.mobile.live.RemPerson
import dev.raticode.mobile.live.RemTask
import dev.raticode.mobile.live.RemWork
import dev.raticode.mobile.live.Rems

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
 * only the threads that Rem wrote in, with Show everyone ([onRemFilter]). A thread opens read only;
 * Reply under a message, or at the end for its first message, goes back to the chat with that message quoted in the
 * message box ([onReply]). A task line opens its task ([onTask]). Nothing else here writes but pinning, renaming and
 * marking read.
 */
@RequiresApi(29)
@Composable
internal fun ColumnScope.RemConversationsScreen(client: LiveClient, home: RemHome?, openId: String?, onOpen: (String?) -> Unit,
                                    onReply: (RemMessage) -> Unit, onTask: (String) -> Unit, remFilter: String? = null,
                                    onRemFilter: (String?) -> Unit = {}, onBack: () -> Unit) {
    val threads = home?.conversationThreads.orEmpty()
    val open = openId?.let { id -> threads.firstOrNull { it.id == id } ?: RemConversationThread(id, "Conversation") }
    val canChange = client.connected && client.desktopControl
    // Closed sections, by name, kept while threads open and close and across a rotation.
    var closed by rememberSaveable { mutableStateOf("") }
    val collapsed = closed.split(',').filter { it.isNotBlank() }.toSet()
    val context = LocalContext.current
    var mine by remember { mutableStateOf(ConversationPrefs.mine(context)) }
    val setMine: (Boolean) -> Unit = { mine = it; ConversationPrefs.saveMine(context, it) }
    // A Rem the desktop no longer lists shows everyone, as in the chat.
    val remId = remFilter?.takeIf { id -> home?.severalRems == true && home.rems.any { it.id == id } }
    fun change(id: String, pinned: Boolean? = null, title: String? = null, read: Boolean? = null) {
        if (canChange) client.desktopAction(RemConversations.CHANGE, RemConversations.change(id, pinned, title, read))
    }
    Header(open?.title ?: "Conversations", if (open == null) "" else "${open.replies} ${if (open.replies == 1) "reply" else "replies"}",
        onBack = onBack, backLabel = if (open == null) "Back to chat" else "Back to conversations") {
        if (open == null && threads.isNotEmpty()) MineChip(mine, setMine)
    }
    if (open == null && home != null) RemShowing(home, remId, onRemFilter)
    Box(Modifier.weight(1f)) {
        DesktopGate(client, "rem.home", "Loading Rem's conversations from your desktop…") {
            if (home == null) return@DesktopGate
            if (open != null) ConversationThreadView(client, home, open, onReply, onTask)
            else ConversationList(threads, home.rems, home.remsFormer, canChange, collapsed,
                onToggle = { closed = RemConversations.toggle(collapsed, it).joinToString(",") }, onOpen = { thread ->
                onOpen(thread.id)
                if (thread.unread) change(thread.id, read = true)
            }, onChange = ::change, mine = mine, remId = remId, onShowAll = { setMine(false) })
        }
    }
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
                             collapsed: Set<String>, onToggle: (String) -> Unit, onOpen: (RemConversationThread) -> Unit, onChange: (String, Boolean?, String?, Boolean?) -> Unit,
                             mine: Boolean = false, remId: String? = null, onShowAll: () -> Unit = {}) {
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
    var renaming by remember { mutableStateOf<RemConversationThread?>(null) }
    val row: @Composable (RemConversationThread) -> Unit = { thread ->
        ConversationRow(thread, people.getValue(thread.id), canChange, onOpen, onChange) { renaming = thread }
    }
    LazyColumn(Modifier.fillMaxSize().testTag("remConversations"), contentPadding = PaddingValues(horizontal = 10.dp, vertical = 6.dp),
        verticalArrangement = Arrangement.spacedBy(4.dp)) {
        // Mark all read clears For you and Unread together; it sits on the first of the two shown.
        val unread = groups.forYou + groups.unread
        val markAll: @Composable () -> Unit = {
            if (canChange) TextButton(onClick = { unread.forEach { onChange(it.id, null, null, true) } },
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
    renaming?.let { thread ->
        var name by remember(thread.id) { mutableStateOf(thread.title) }
        AlertDialog(onDismissRequest = { renaming = null }, title = { Text("Rename conversation thread") },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    OutlinedTextField(name, { name = it.take(160) }, Modifier.fillMaxWidth().testTag("remConversationName"), singleLine = true,
                        label = { Text("Name") })
                    Text("An empty name goes back to the first message's words.", style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
            },
            confirmButton = { TextButton(onClick = { onChange(thread.id, null, name.trim(), null); renaming = null }) { Text("Save") } },
            dismissButton = { TextButton(onClick = { renaming = null }) { Text("Cancel") } })
    }
}

@Composable
private fun ConversationRow(thread: RemConversationThread, people: RemConversations.People, canChange: Boolean,
                            onOpen: (RemConversationThread) -> Unit, onChange: (String, Boolean?, String?, Boolean?) -> Unit,
                            onRename: () -> Unit) {
    var menu by remember { mutableStateOf(false) }
    Row(Modifier.fillMaxWidth().clip(RoundedCornerShape(12.dp)).testTag("conversation-${thread.id}"), verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f).clickable(onClickLabel = "Open conversation thread") { onOpen(thread) }.padding(start = 10.dp, end = 4.dp, top = 12.dp, bottom = 12.dp),
            verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(thread.title, Modifier.weight(1f), style = MaterialTheme.typography.bodyMedium,
                    fontWeight = if (thread.unread) FontWeight.SemiBold else FontWeight.Medium, maxLines = 1, overflow = TextOverflow.Ellipsis)
                ConversationStamp(thread.updatedAt, LocalRemColors.current.muted)
            }
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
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
                    onClick = { menu = false; onChange(thread.id, null, null, thread.unread) })
                DropdownMenuItem(text = { Text(if (thread.pinned) "Unpin" else "Pin") },
                    onClick = { menu = false; onChange(thread.id, !thread.pinned, null, null) })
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
 * One conversation thread, read only. Each message shows as Rem's chat shows it: Rem's words as Markdown with its file
 * mentions and links, yours as you wrote them, folded with Show more when long; the files it links as tiles; and its
 * task line, which opens the task.
 */
@RequiresApi(29)
@Composable
internal fun ConversationThreadView(client: LiveClient, home: RemHome, thread: RemConversationThread, onReply: (RemMessage) -> Unit,
                                    onTask: (String) -> Unit) {
    val loaded = client.remEarlierExtras + client.remEarlier + home.replyExtras + home.messages
    val messages = remember(thread.id, loaded) { RemConversations.messages(thread.id, loaded) }
    // An older thread: the chat reads back to its first message, which brings every reply with it.
    LaunchedEffect(thread.id, messages.isEmpty()) { if (messages.isEmpty() && client.connected) client.loadEarlierRem(through = thread.id) }
    if (messages.isEmpty()) {
        Text(client.remHistoryError.ifBlank { "Loading the conversation thread…" }, Modifier.padding(20.dp),
            style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
        return
    }
    val canReply = client.desktopControl && home.replies
    LazyColumn(Modifier.fillMaxSize().testTag("remConversationThread"), contentPadding = PaddingValues(12.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
        items(messages, key = { it.id }) { message ->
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
                            else CompositionLocalProvider(LocalMarkdownStyle provides threadMarkdownStyle()) {
                                ChatMarkdown(body, source = source, mentions = message.fileMentions)
                            }
                        }
                    }
                    if (message.linkedFiles.isNotEmpty()) LinkedFileTiles(message.linkedFiles, source)
                    message.work?.let { work -> ThreadTaskLine(work, home.tasks.firstOrNull { it.id == work.taskId }, message.id, onTask) }
                    if (canReply && message.state != "failed") TextButton(onClick = { onReply(message) }, contentPadding = PaddingValues(horizontal = 6.dp),
                        modifier = Modifier.heightIn(min = 32.dp).testTag("conversationReply-${message.id}")) { Text("Reply") }
                }
            }
        }
        if (canReply) item(key = "reply-end") {
            OutlinedButton(onClick = { onReply(messages.first()) }, Modifier.fillMaxWidth().padding(top = 6.dp).testTag("conversationReplyEnd")) { Text("Reply") }
        }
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
