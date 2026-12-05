package dev.raticode.mobile.ui

import androidx.annotation.RequiresApi
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import dev.raticode.mobile.live.LiveClient
import dev.raticode.mobile.live.RemConversationThread
import dev.raticode.mobile.live.RemConversations
import dev.raticode.mobile.live.RemHome
import dev.raticode.mobile.live.RemMessage
import dev.raticode.mobile.live.RemPerson
import dev.raticode.mobile.live.RemTask
import dev.raticode.mobile.live.RemWork
import dev.raticode.mobile.live.Rems

/**
 * The Conversations screen, opened from Rem's chat as the desktop's Conversations pane is beside it: each conversation
 * thread in Pinned, Unread and Read, newest activity first, with a spinner while its tasks run. A thread opens read only;
 * Reply under a message, or at the end for its first message, goes back to the chat with that message quoted in the
 * message box ([onReply]). Nothing else here writes but pinning, renaming and marking read.
 */
@RequiresApi(29)
@Composable
internal fun ColumnScope.RemConversationsScreen(client: LiveClient, home: RemHome?, openId: String?, onOpen: (String?) -> Unit,
                                    onReply: (RemMessage) -> Unit, onBack: () -> Unit) {
    val threads = home?.conversationThreads.orEmpty()
    val open = openId?.let { id -> threads.firstOrNull { it.id == id } ?: RemConversationThread(id, "Conversation") }
    val canChange = client.connected && client.desktopControl
    fun change(id: String, pinned: Boolean? = null, title: String? = null, read: Boolean? = null) {
        if (canChange) client.desktopAction(RemConversations.CHANGE, RemConversations.change(id, pinned, title, read))
    }
    Header(open?.title ?: "Conversations", if (open == null) "" else "${open.replies} ${if (open.replies == 1) "reply" else "replies"}",
        onBack = onBack, backLabel = if (open == null) "Back to chat" else "Back to conversations")
    Box(Modifier.weight(1f)) {
        DesktopGate(client, "rem.home", "Loading Rem's conversations from your desktop…") {
            if (home == null) return@DesktopGate
            if (open != null) ConversationThreadView(client, home, open, onReply)
            else ConversationList(threads, home.rems, home.remsFormer, canChange, onOpen = { thread ->
                onOpen(thread.id)
                if (thread.unread) change(thread.id, read = true)
            }, onChange = ::change)
        }
    }
}

@Composable
private fun ConversationList(threads: List<RemConversationThread>, rems: List<RemPerson>, former: Map<String, RemPerson>, canChange: Boolean,
                             onOpen: (RemConversationThread) -> Unit, onChange: (String, Boolean?, String?, Boolean?) -> Unit) {
    if (threads.isEmpty()) {
        Text("No conversation threads yet. Reply to a message in Rem's chat and it starts one here.",
            Modifier.padding(20.dp), style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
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
        if (groups.pinned.isNotEmpty()) {
            item(key = "pinned") { ThreadGroupHeader("Pinned", groups.pinned.size, { Icon(ThreadIcons.Pin, null, Modifier.size(12.dp)) }) }
            items(groups.pinned, key = { "p-${it.id}" }) { row(it) }
        }
        if (groups.unread.isNotEmpty()) {
            item(key = "unread") {
                ThreadGroupHeader("Unread", groups.unread.size, { UnreadDot() }, action = {
                    if (canChange) TextButton(onClick = { groups.unread.forEach { onChange(it.id, null, null, true) } }) { Text("Mark all read") }
                })
            }
            items(groups.unread, key = { "u-${it.id}" }) { row(it) }
        }
        item(key = "read") { ThreadGroupHeader("Read", groups.read.size, { Icon(ThreadIcons.Check, null, Modifier.size(12.dp)) }) }
        items(groups.read, key = { "r-${it.id}" }) { row(it) }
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
                Text(threadDate(thread.updatedAt), style = MaterialTheme.typography.labelSmall, color = LocalRemColors.current.muted, maxLines = 1)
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
                RemPicture(person, size - 4.dp, 14.dp)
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

@RequiresApi(29)
@Composable
private fun ConversationThreadView(client: LiveClient, home: RemHome, thread: RemConversationThread, onReply: (RemMessage) -> Unit) {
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
                        person?.let { RemPicture(it, 20.dp, 13.dp) }
                        Text(author, style = MaterialTheme.typography.labelLarge)
                        Text(threadDate(message.createdAt), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    }
                    if (message.body.isNotBlank()) Text(message.body.trim(), style = MaterialTheme.typography.bodyMedium, maxLines = 12, overflow = TextOverflow.Ellipsis)
                    message.work?.let { work ->
                        Text(threadWorkLine(work, home.tasks.firstOrNull { it.id == work.taskId }), style = MaterialTheme.typography.labelSmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant)
                    }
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

/**
 * A task message's line in a conversation thread: its title and where it stands now in words, such as "Fix it · Working",
 * as the desktop's thread shows it. A task the phone doesn't list falls back to the run state the message was written with.
 */
internal fun threadWorkLine(work: RemWork, task: RemTask?): String {
    val status = workStatus(work, task) ?: work.state.takeIf { it.isNotBlank() }?.let { RemTaskStatus.run(it).label }
    return listOf(task?.title ?: work.title, status.orEmpty()).filter { it.isNotBlank() }.joinToString(" · ")
}
