package dev.raticode.mobile.ui

import androidx.compose.ui.graphics.asImageBitmap
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.annotation.RequiresApi
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.MoreVert
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.draw.drawWithContent
import androidx.compose.ui.graphics.BlendMode
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.CompositingStrategy
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.graphics.takeOrElse
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.layout.layout
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalWindowInfo
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.isTraversalGroup
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.semantics.testTag
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Constraints
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.text.TextRange
import androidx.compose.ui.text.input.TextFieldValue
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LocalLifecycleOwner
import dev.raticode.mobile.data.AttachPlan
import dev.raticode.mobile.data.LongText
import dev.raticode.mobile.live.*
import kotlinx.coroutines.launch
import java.time.LocalDate
import java.time.LocalDateTime
import java.time.OffsetDateTime
import java.time.ZoneId
import java.time.ZonedDateTime
import java.time.format.DateTimeFormatter
import java.util.Locale

/** Rem's chat laid out like desktop RemHomeWorkspace: rat face replies, lavender user bubbles, day labels. */

private val SUGGESTIONS = listOf(
    "What's running right now?",
    "Research a topic and save a report",
    "Every Monday, check for failed workflow runs",
    "Remind me Friday to send the release notes",
)

@Composable
internal fun RemFace(size: Dp = 28.dp, icon: Dp = 18.dp) {
    val colors = LocalRemColors.current
    Box(Modifier.size(size).background(colors.sage, CircleShape), contentAlignment = Alignment.Center) {
        Icon(ThreadIcons.Rem, null, Modifier.size(icon), tint = colors.sageInk)
    }
}

/**
 * One entry in the Rem header's More options menu. [waiting] is how many things wait for you there (a badge, also on the
 * menu button); [detail] is a count shown beside the entry, such as "6 tasks".
 */
internal data class RemHeaderItem(val label: String, val icon: ImageVector, val tag: String, val waiting: Int = 0, val detail: String = "",
                                  val onClick: () -> Unit)

/**
 * The menu's Conversations entry, opening the Conversations screen, with how many [threads] are unread beside it
 * ("2 unread") as a count rather than a waiting badge: an unread thread has news, not something that needs you. Null
 * when the desktop sent no list (an older desktop).
 */
internal fun conversationsMenuItem(threads: List<RemConversationThread>?, onClick: () -> Unit): RemHeaderItem? =
    threads?.let { RemHeaderItem("Conversations", ThreadIcons.Threads, "remConversationsButton", detail = RemConversations.unreadDetail(it), onClick = onClick) }

/**
 * The top of the Rem tab: every Rem's picture ([RemPictures]: each pulses in its own skin colour while it works, with how
 * many things it is working on over it), swiping sideways when they don't fit, and one More options button whose menu
 * holds [items] (Tasks, Search chat, Conversations, Memory, Decisions). Nothing else shares the row, so the pictures never
 * sit under buttons at any width or font size. No status words: the pictures say who is busy.
 */
@Composable
internal fun RemHeader(home: RemHome?, selected: String?, onSelect: (String?) -> Unit, items: List<RemHeaderItem> = emptyList()) {
    Row(Modifier.fillMaxWidth().heightIn(min = 56.dp).padding(start = 8.dp, end = 4.dp, top = 6.dp, bottom = 4.dp).testTag("remHeader"),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(4.dp)) {
        if (home != null) RemPictures(home, selected, onSelect, Modifier.weight(1f)) else Spacer(Modifier.weight(1f))
        if (items.isNotEmpty()) RemHeaderMenu(items)
    }
}

/** The header's More options button and its menu; a badge on the button counts what waits for you inside. */
@Composable
private fun RemHeaderMenu(items: List<RemHeaderItem>) {
    var open by remember { mutableStateOf(false) }
    val waiting = items.sumOf { it.waiting }
    val badge: (Int) -> String = { if (it > 9) "9+" else "$it" }
    Box {
        IconButton(onClick = { open = true }, modifier = Modifier.testTag("remMenu").semantics {
            contentDescription = if (waiting > 0) "More options, $waiting waiting for you" else "More options"
        }) {
            BadgedBox(badge = { if (waiting > 0) Badge { Text(badge(waiting)) } }) { Icon(Icons.Filled.MoreVert, null) }
        }
        DropdownMenu(open, { open = false }) {
            items.forEach { item ->
                val words = if (item.waiting > 0) "${item.waiting} waiting for you" else item.detail
                DropdownMenuItem(text = { Text(item.label) }, onClick = { open = false; item.onClick() },
                    leadingIcon = { Icon(item.icon, null) },
                    trailingIcon = when {
                        item.waiting > 0 -> { { Badge(Modifier.clearAndSetSemantics { }) { Text(badge(item.waiting)) } } }
                        item.detail.isNotEmpty() -> { { Text(item.detail, Modifier.clearAndSetSemantics { }, style = MaterialTheme.typography.labelMedium,
                            color = LocalRemColors.current.muted) } }
                        else -> null
                    },
                    modifier = Modifier.testTag(item.tag).semantics { if (words.isNotEmpty()) stateDescription = words })
            }
        }
    }
}

/** When a message was sent, in the phone's time zone, or null when the desktop sent no usable date. */
internal fun messageDate(value: String, zone: ZoneId = ZoneId.systemDefault()): ZonedDateTime? {
    if (value.isBlank()) return null
    return runCatching { OffsetDateTime.parse(value).atZoneSameInstant(zone) }.getOrNull()
        ?: runCatching { LocalDateTime.parse(value).atZone(zone) }.getOrNull()
}

private fun yearSuffix(day: LocalDate, today: LocalDate) = if (day.year != today.year) ", yyyy" else ""

internal fun dayLabel(day: LocalDate, today: LocalDate = LocalDate.now(), locale: Locale = Locale.getDefault()): String = when (day) {
    today -> "Today"
    today.minusDays(1) -> "Yesterday"
    else -> day.format(DateTimeFormatter.ofPattern("EEEE, MMM d${yearSuffix(day, today)}", locale))
}

/** The stamp under a message, worded like the desktop's; [full] is what TalkBack reads. */
internal data class MessageStamp(val label: String, val full: String)

/** The time of day as Rem's chat writes it: "16:30" on a phone set to 24-hour time, otherwise "4:30 PM". */
internal fun clockText(at: ZonedDateTime, use24Hour: Boolean): String =
    if (use24Hour) at.format(DateTimeFormatter.ofPattern("HH:mm"))
    else "${(at.hour % 12).let { if (it == 0) 12 else it }}:${at.minute.toString().padStart(2, '0')} ${if (at.hour < 12) "AM" else "PM"}"

/** Whether the phone is set to 24-hour time, for [clockText]. */
@Composable
internal fun use24HourClock(): Boolean = android.text.format.DateFormat.is24HourFormat(LocalContext.current)

internal fun messageStamp(at: ZonedDateTime, today: LocalDate = LocalDate.now(at.zone), use24Hour: Boolean = false,
                          locale: Locale = Locale.getDefault()): MessageStamp {
    val time = clockText(at, use24Hour)
    val day = at.toLocalDate()
    val date = when (day) {
        today -> ""
        today.minusDays(1) -> "Yesterday"
        else -> day.format(DateTimeFormatter.ofPattern("MMM d${yearSuffix(day, today)}", locale))
    }
    return MessageStamp(if (date.isEmpty()) time else "$date, $time",
        "${day.format(DateTimeFormatter.ofPattern("EEEE, MMMM d, yyyy", locale))}, $time")
}

internal sealed interface RemRow { val key: String }
internal data class DayRow(val label: String, override val key: String) : RemRow
/**
 * [follows]: a Rem message right after another Rem message, drawn with a faint rule above it. [quote]: its reply quote
 * shows, which it does only inside a group of replies, or everywhere from a desktop that doesn't group them. [group] is
 * the root's ID for a reply shown inside its open group.
 */
internal data class MessageRow(val message: RemMessage, val first: Boolean, val stamp: MessageStamp?, val follows: Boolean = false,
                               val quote: Boolean = true, val group: String = "", override val key: String = message.id) : RemRow
/**
 * A message with replies, as in a Teams channel: the root, what its group holds ([tasks], [files]) and how many replies
 * there are ([count]). [open] says whether its replies show, each as a [MessageRow] right after it.
 */
internal data class GroupRow(val root: RemMessage, val count: Int, val tasks: List<RemGroupTask>, val files: List<RemLinkedFile>,
                             val open: Boolean, val first: Boolean, val stamp: MessageStamp?, val follows: Boolean = false,
                             override val key: String = root.id) : RemRow

/** After the last reply of the open group led by [root]: Hide replies again, so a long thread closes without scrolling up. */
internal data class GroupEndRow(val root: String, override val key: String = "end-$root") : RemRow

/**
 * Which group of replies each message is in, from the desktop's [RemMessage.replyRoot] over [messages] and [extras]
 * (the groups' messages from outside them). A reply of yours with no root yet, such as one still sending, joins the
 * group of the message it replies to.
 */
internal class ReplyGroups(messages: List<RemMessage>, extras: List<RemMessage>) {
    val known: Map<String, RemMessage> = (extras + messages).associateBy { it.id }
    private val ordered = RemSearch.joined(extras, messages)

    fun groupOf(message: RemMessage): String? = groupOf(message, 0)

    private fun groupOf(message: RemMessage, depth: Int): String? = when {
        message.replyRoot.isNotBlank() -> message.replyRoot.takeIf { it in known }
        message.role == "user" && message.refersTo.isNotBlank() && depth < MAX_DEPTH ->
            known[message.refersTo]?.let { target -> groupOf(target, depth + 1) ?: target.id }
        else -> null
    }?.takeIf { it != message.id }

    /** Every root: a message some message names as its group, or one the desktop says has replies. */
    val roots: Set<String> = ordered.mapNotNullTo(HashSet()) { groupOf(it) } + ordered.filter { (it.replies?.count ?: 0) > 0 }.map { it.id }

    /** The group a message is in or leads, or null for a message on its own. */
    fun keyOf(message: RemMessage): String? = groupOf(message) ?: message.id.takeIf { it in roots }

    /** The group the message with [id] is in or leads. */
    fun keyOf(id: String): String? = known[id]?.let(::keyOf)

    private companion object {
        /** How many replies to replies with no root yet are followed back to find their group. */
        const val MAX_DEPTH = 8
    }

    /** A root's replies in order: those its summary names, then any others known, such as one still unread. */
    fun replies(root: String): List<RemMessage> {
        val named = known[root]?.replies?.ids.orEmpty().mapNotNull { known[it] }
        val ids = named.mapTo(HashSet()) { it.id }
        return named + ordered.filter { it.id !in ids && it.id != root && groupOf(it) == root }
    }
}

/**
 * The messages reply groups may find outside the chat's own: [extras], and with the chat filtered to one Rem every loaded
 * message too, so a group keeps its root and every Rem's replies, as on the desktop.
 */
internal fun groupExtras(extras: List<RemMessage>, loaded: List<RemMessage>, filter: String?): List<RemMessage> =
    if (filter == null) extras else RemSearch.joined(extras, loaded)

/**
 * Day labels and stamps as on the desktop. A message without a usable date stays with its neighbors.
 * With [grouped], replies gather under their root message as one [GroupRow], placed where the group's newest message
 * is, so a group with a new reply moves to the end like a Teams channel; the replies of a group in [open] follow it, and
 * under a closed group only what still waits on the user ([RemMessage.openQuestion]).
 * [extras] are the groups' messages from outside [messages].
 */
internal fun remRows(messages: List<RemMessage>, today: LocalDate = LocalDate.now(), use24Hour: Boolean = false,
                     extras: List<RemMessage> = emptyList(), grouped: Boolean = false, open: Set<String> = emptySet()): List<RemRow> {
    val groups = if (grouped) ReplyGroups(messages, extras) else null
    val lastOf = HashMap<String, Int>()
    messages.forEachIndexed { index, message -> groups?.keyOf(message)?.let { lastOf[it] = index } }
    fun stamp(message: RemMessage) = messageDate(message.createdAt)?.let { messageStamp(it, today, use24Hour) }
    val rows = mutableListOf<RemRow>()
    var day: LocalDate? = null
    var previous: RemMessage? = null
    messages.forEachIndexed { index, message ->
        val key = groups?.keyOf(message)
        // A group shows once, where its newest message is.
        if (key != null && lastOf[key] != index) return@forEachIndexed
        val at = messageDate(message.createdAt)
        val current = at?.toLocalDate()
        val newDay = previous == null || (current != null && current != day)
        if (newDay) rows.add(DayRow(current?.let { dayLabel(it, today) } ?: "Earlier", "day-${message.id}"))
        if (current != null) day = current
        val lead = if (key != null) groups!!.known[key] ?: message else message
        // Another Rem's message starts a new run, with its own picture and name.
        // A self-work thread's first message starts a run too, with its picture and no rule, so the line naming its thread
        // ([RemConversations.selfWorkLine]) stays with it rather than with the message before.
        val first = newDay || Rems.startsRun(previous?.role, previous?.remId.orEmpty(), lead.role, lead.remId) ||
            RemConversations.selfWorkLine(lead, null) != null
        if (key == null) {
            rows.add(MessageRow(message, first, at?.let { messageStamp(it, today, use24Hour) }, follows = !first && message.role != "user", quote = groups == null))
            previous = message
            return@forEachIndexed
        }
        val replies = groups!!.replies(key)
        val summary = lead.replies
        val isOpen = key in open
        rows.add(GroupRow(lead, maxOf(summary?.count ?: 0, replies.size), summary?.tasks.orEmpty(), summary?.files.orEmpty(), isOpen,
            first, stamp(lead), follows = !first && lead.role != "user"))
        val shown = if (isOpen) replies else replies.filter { it.openQuestion }
        if (shown.isNotEmpty()) {
            var before: RemMessage? = null
            for (reply in shown) {
                val starts = before == null || Rems.startsRun(before.role, before.remId, reply.role, reply.remId)
                rows.add(MessageRow(reply, starts, stamp(reply), follows = !starts && reply.role != "user", quote = true, group = key))
                before = reply
            }
            if (isOpen) rows.add(GroupEndRow(key))
        }
        previous = replies.lastOrNull() ?: lead
    }
    return rows
}

/** Keeps the message being replied to across rotation and process death, like the draft. */
internal val ReplyTargetSaver = androidx.compose.runtime.saveable.Saver<RemReference?, List<Any>>(
    save = { it?.let { r -> listOf(r.id, r.role, r.body, r.createdAt, r.kind, r.title, r.files, r.unavailable) } ?: emptyList() },
    restore = { v -> if (v.size == 8) RemReference(v[0] as String, v[1] as String, v[2] as String, v[3] as String, v[4] as String,
        v[5] as String, v[6] as Int, v[7] as Boolean) else null },
)

/** Keeps an Edit after Cancel across rotation and process death, like the draft and its reply. */
internal val RemEditSaver = androidx.compose.runtime.saveable.Saver<RemRich.Edit?, String>(
    save = { it?.json()?.toString().orEmpty() },
    restore = { v -> runCatching { RemRich.Edit.of(org.json.JSONObject(v)) }.getOrNull() },
)

/** The list position of a message's row, counting the item before the rows; -1 when it isn't in the phone's part of the chat. */
internal fun rowIndex(rows: List<RemRow>, id: String): Int =
    rows.indexOfFirst { (it is MessageRow && it.message.id == id) || (it is GroupRow && it.root.id == id) }.let { if (it < 0) -1 else it + 1 }

/** How many messages came after the one with [seenId], or 0 when it isn't in [messages]. */
internal fun messagesAfter(messages: List<RemMessage>, seenId: String): Int =
    messages.indexOfLast { it.id == seenId }.let { if (it < 0) 0 else messages.size - 1 - it }

/**
 * [onReply] starts a reply to a message; it is null when the desktop can't take replies. [showRequest] asks to scroll to
 * a message, such as the one the message box is replying to. [foundRequest] does the same for a search result, opens
 * the message if it is folded and marks it for a moment. [onEdit] takes your message back to the message box after you
 * cancelled Rem's reply to it, with [onSuggest] for its words and [onReply] for its quote; null when the desktop can't.
 * [onEditUnread] puts your message Rem hasn't read back in the message box to change it, and Take back beside it asks
 * the desktop to drop it; both show only under such a message ([RemRich.unreadActions]) and with this set.
 * [onThreadRead] marks a conversation thread read when its replies are open and on screen with the app in the foreground
 * ([RemConversations.readInChat]); null when the desktop can't take the change. [onOpenConversation] opens a conversation
 * thread by its first message's ID, for "7 more tasks" under it; without it, that line opens the replies in the chat.
 */
@RequiresApi(29)
@Composable
internal fun RemConversation(client: LiveClient, home: RemHome, onTask: (String) -> Unit, onThread: (String) -> Unit, onSuggest: (String) -> Unit,
                             onFollowUp: ((String) -> Unit)? = null, onReply: ((RemReference) -> Unit)? = null,
                             showRequest: Pair<String, Int>? = null, onEditHeld: ((LiveClient.RemHeld) -> Unit)? = null,
                             onEditUnsent: ((LiveClient.RemUnsent) -> Unit)? = null,
                             foundRequest: Pair<String, Int>? = null, foundWords: List<String> = emptyList(),
                             onHiddenResult: (String) -> Unit = {},
                             onEdit: ((RemRich.Edit) -> Unit)? = null, onEditUnread: ((RemMessage) -> Unit)? = null,
                             filter: String? = null, onThreadRead: ((RemConversationThread) -> Unit)? = null,
                             onOpenConversation: ((String) -> Unit)? = null) {
    val list = rememberLazyListState()
    val today = LocalDate.now()
    val use24Hour = use24HourClock()
    // Earlier pages loaded from the desktop come first, then the newest messages rem.home sends.
    // Filtered to one Rem from the row of pictures: its own messages and the ones it was given.
    val loaded = remember(client.remEarlier, home.messages) { RemSearch.joined(client.remEarlier, home.messages) }
    val messages = remember(loaded, filter) { loaded.filter { Rems.belongsTo(it.role, it.remId, it.routedTo, filter) } }
    // Each reply group's messages from outside these: those rem.home sent, then those earlier pages brought.
    val extras = remember(client.remEarlierExtras, home.replyExtras, loaded, filter) {
        groupExtras(RemSearch.joined(client.remEarlierExtras, home.replyExtras), loaded, filter)
    }
    val grouped = home.replyGroups
    // The groups whose replies show. Kept with the scroll position, like the rest of where you were.
    var opened by rememberSaveable(stateSaver = OpenGroupsSaver) { mutableStateOf(emptySet<String>()) }
    val groups = remember(messages, extras) { ReplyGroups(messages, extras) }
    val rows = remember(messages, extras, today, use24Hour, grouped, opened) { remRows(messages, today, use24Hour, extras, grouped, opened) }
    // Everything a card or a quote can lead to: the messages and their groups' messages from outside them.
    val everything = remember(messages, extras) { RemSearch.joined(extras, messages) }
    // Names show with added Rems, and for a removed Rem's messages still in the chat.
    val named = remember(messages, home.severalRems) { Rems.showsNames(home.severalRems, messages.map { it.role to it.remId }) }
    // Waiting for "@Cody …": the waiting line shows Cody's picture, and its label names Cody.
    val waitingFor = Rems.waitingRems(home)
    val replying = home.turnState == "replying"
    // Rem's progress line shows while it replies and while it holds unread messages for you to finish.
    val progress = home.busy && (filter == null || filter == Rems.DEFAULT_ID || waitingFor.any { it.id == filter })
    // Each Rem's replies beside its first, each to messages it read while that one ran; the default Rem's show under its
    // progress line, an added Rem's under its lane.
    val others = home.otherReplies.filter { filter == null || filter == it.remId }
    val remOthers = others.filter { it.remId == Rems.DEFAULT_ID }
    val laneOthers = others.any { it.remId != Rems.DEFAULT_ID }
    // Added Rems replying at the same time, each in its own lane.
    val lanes = home.lanes.any { (id, lane) -> lane.replying && (filter == null || filter == id) } || laneOthers
    val followUpsFor = RemRich.followUpsFor(messages)
    val newestRem = RemRich.latestRemMessageId(messages)
    // Only the newest message about a run shows its live progress, as on the desktop.
    val liveWork = remember(everything) { RemRich.liveWork(everything) }
    // Each task start card's result: the update its run finished with, for Go to result.
    val results = remember(everything) { RemRich.taskResults(everything) }
    // Edit under your last message whose reply you cancelled, while nothing of yours waits on this phone.
    val editable = if (onEdit != null && client.remUnsent.isEmpty() && client.remHeld == null) RemRich.editableCancelledRequest(messages, home) else ""
    val save = rememberRemFileSaver(client)
    val open = rememberFileOpener(client, onSave = save)
    // Follow new messages only while you're at the end; reading further up is never interrupted.
    // Saved with the scroll position, so coming back from Tasks or a task finds the chat where you left it.
    var pinned by rememberSaveable { mutableStateOf(true) }
    // New messages are counted from the last one seen, so loading earlier ones never counts as new.
    var seenId by rememberSaveable { mutableStateOf(messages.lastOrNull()?.id.orEmpty()) }
    var unseen by rememberSaveable { mutableIntStateOf(0) }
    val scope = rememberCoroutineScope()
    val newestId by rememberUpdatedState(messages.lastOrNull()?.id.orEmpty())
    LaunchedEffect(list) {
        snapshotFlow { list.isScrollInProgress to (!list.canScrollForward) }.collect { (scrolling, atEnd) ->
            if (scrolling || atEnd) pinned = atEnd
            if (atEnd) { unseen = 0; seenId = newestId }
        }
    }
    val refused = client.remUnsent
    val pending = remember(client.remQueued, refused, home.messages) {
        RemSend.pending(client.remQueued, refused.values.map { it.message }, home.messages.mapTo(HashSet()) { it.id })
    }
    val last = rows.size + (if (progress) 1 else 0) + (if (remOthers.isNotEmpty()) 1 else 0) + (if (lanes) 1 else 0) +
        pending.size + (if (client.remHeld != null) 1 else 0)
    // The reply as it is written: small deltas from a desktop that sends them, else the whole draft in rem.home.
    val draft = client.remDraft.ifBlank { home.draftReply }
    LaunchedEffect(newestId, progress, others.size, draft.length / 200, refused, client.remHeld, pending.size) {
        if (last == 0) return@LaunchedEffect
        if (pinned) { scrollToEnd(list, last); seenId = newestId } else unseen = messagesAfter(messages, seenId)
    }
    // A reply of yours opens its group, so what you sent and the answers to it show where you are reading. A new
    // message of yours becomes a conversation thread once a Rem answers it, and opens then, so the answer is in view.
    var awaitingAnswer by remember { mutableStateOf<String?>(null) }
    LaunchedEffect(newestId) {
        val newest = messages.lastOrNull()?.takeIf { grouped } ?: return@LaunchedEffect
        val key = groups.keyOf(newest)
        if (newest.role == "user") {
            awaitingAnswer = newest.id.takeIf { key == null }
            key?.let { if (it !in opened) opened = opened + it }
        } else if (key != null && key == awaitingAnswer) {
            awaitingAnswer = null
            if (key !in opened) opened = opened + key
        }
    }
    // Reading a group's replies, open and on screen with the app in the foreground, marks its conversation thread read,
    // as opening it from Conversations does: once per new message, so Mark as unread sticks until the next one.
    val lifecycleState by LocalLifecycleOwner.current.lifecycle.currentStateFlow.collectAsState()
    val foreground = lifecycleState.isAtLeast(Lifecycle.State.RESUMED)
    val groupOfRow = remember(rows, groups, opened, home.conversationThreads) {
        val threads = home.conversationThreads.orEmpty().associateBy { it.id }
        // A closed group's open question is on screen without the replies before it, so it marks nothing read.
        val openedReplies = rows.filterIsInstance<MessageRow>().filter { it.group in opened }
            .groupBy({ it.group }, { it.message })
        buildMap {
            for ((id, replies) in openedReplies) {
                val thread = threads[id] ?: continue
                val root = groups.known[id] ?: continue
                val target = RemConversations.readTarget(thread, listOf(root) + replies) ?: continue
                if (target != id) put(target, id)
            }
        }
    }
    val shownGroups by remember(groupOfRow) { derivedStateOf { list.layoutInfo.visibleItemsInfo.mapNotNullTo(HashSet()) { groupOfRow[it.key] } } }
    val seenThreads = remember { HashMap<String, String>() }
    val markRead by rememberUpdatedState(onThreadRead)
    LaunchedEffect(home.conversationThreads, shownGroups, foreground, onThreadRead != null) {
        val mark = markRead ?: return@LaunchedEffect
        RemConversations.readInChat(home.conversationThreads.orEmpty(), shownGroups, seenThreads, foreground).forEach(mark)
    }
    KeepEndOnShrink(list, pinned, last)
    // The list's first item is the row above the messages.
    NearbyThumbnails(client, list) { index -> when (val row = rows.getOrNull(index - 1)) { is MessageRow -> row.message; is GroupRow -> row.root; else -> null } }
    // Where the message with [id] is, opening the group of replies it is in first; -1 when it isn't in the phone's part.
    val reveal: suspend (String) -> Int = { id ->
        val key = if (grouped) groups.keyOf(id)?.takeIf { it != id } else null
        if (key != null && key !in opened) {
            opened = opened + key
            // Its replies are rows once the list has composed again.
            withFrameNanos { }
        }
        rowIndex(if (key != null) remRows(messages, today, use24Hour, extras, grouped, opened) else rows, id)
    }
    // A reply's quote scrolls up to the message it refers to, when that message is in the phone's part of the chat.
    val show: (String) -> Unit = { id -> scope.launch { reveal(id).takeIf { it >= 0 }?.let { index -> pinned = false; list.animateScrollToItem(index) } } }
    LaunchedEffect(showRequest) { showRequest?.let { show(it.first) } }
    // A search result: jump straight to it, however far back, open it if folded and mark it for a moment.
    var marked by remember { mutableStateOf<String?>(null) }
    LaunchedEffect(foundRequest) {
        val id = foundRequest?.first ?: return@LaunchedEffect
        // A different Rem's reply can still be in a visible group. Only widen the filter
        // when the loaded message has no row even after opening its replies.
        val index = reveal(id)
        if (index < 0) {
            if (filter != null && loaded.any { it.id == id }) onHiddenResult(id)
            return@LaunchedEffect
        }
        pinned = false
        marked = id
        list.scrollToItem(index)
        // In a message taller than the chat, scroll on to about where the words are, once it has opened and laid out.
        val body = groups.known[id]?.body.orEmpty()
        val at = foundWords.mapNotNull { word -> body.indexOf(word, ignoreCase = true).takeIf { it >= 0 } }.minOrNull()
        if (at != null && body.isNotEmpty()) {
            repeat(3) { withFrameNanos { } }
            val info = list.layoutInfo
            val viewport = info.viewportEndOffset - info.viewportStartOffset
            info.visibleItemsInfo.firstOrNull { it.index == index }?.takeIf { it.size > viewport }?.let { item ->
                list.scrollToItem(index, (item.size * at.toFloat() / body.length - viewport / 3f).toInt().coerceIn(0, item.size - viewport / 2))
            }
        }
        kotlinx.coroutines.delay(2400)
        marked = null
    }
    val shown = remember(everything) { everything.map { it.id }.toSet() }
    // Folding a message whose top you scrolled past brings its preview and Show more back into view.
    val folded: (String) -> Unit = { key ->
        val above = list.layoutInfo.visibleItemsInfo.firstOrNull { it.key == key }?.let { it.offset < 0 } ?: true
        val index = rows.indexOfFirst { it.key == key } + 1
        if (above && index > 0) scope.launch { list.scrollToItem(index) }
    }
    Box(Modifier.fillMaxSize()) {
    LazyColumn(Modifier.fillMaxSize().testTag("remMessages"), state = list,
        contentPadding = PaddingValues(start = 16.dp, end = 16.dp, top = 8.dp, bottom = 20.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
        item {
            RemEarlierRow(client, home)
            if (messages.isEmpty()) RemWelcome(client.desktopControl, onSuggest)
        }
        items(rows, key = { it.key }) { row ->
            when (row) {
                is DayRow -> Text(row.label, Modifier.fillMaxWidth().padding(top = 18.dp, bottom = 8.dp), textAlign = TextAlign.Center,
                    style = MaterialTheme.typography.labelSmall, color = LocalRemColors.current.muted)
                is GroupRow -> FoundMark(row.root.id == marked) {
                    Column {
                        RemConversations.selfWorkLine(row.root, home.conversationThreads)?.let { line ->
                            SelfWorkThreadLine(line, onOpenConversation?.let { open -> { open(row.root.id) } })
                        }
                        RemMessageRow(client, home, MessageRow(row.root, row.first, row.stamp, row.follows, quote = false), onTask, onThread, open, named = named,
                            live = row.root.id in liveWork, followUps = row.root.id == followUpsFor, newest = row.root.id == newestRem,
                            onFolded = { folded(row.key) }, onFollowUp = onFollowUp,
                            onReply = onReply?.let { reply -> { reply(RemRich.replyTarget(row.root)) } },
                            onShowResult = results[row.root.id]?.let { { show(it) } },
                            reveal = foundRequest?.first == row.root.id, onSave = save)
                        RemGroupSummary(home, row, onTask, onThread, onShow = { id -> show(id) },
                            onMore = { if (onOpenConversation != null) onOpenConversation(row.root.id) else { opened = opened + row.root.id } }) {
                            opened = if (row.open) opened - row.root.id else opened + row.root.id
                        }
                    }
                }
                // A reply in an open group sits in from the left, under its root's summary.
                is MessageRow -> FoundMark(row.message.id == marked) { Column {
                    // A self-work thread's first message on its own, before any reply, has its line too.
                    if (row.group.isBlank()) RemConversations.selfWorkLine(row.message, home.conversationThreads)?.let { line ->
                        SelfWorkThreadLine(line, onOpenConversation?.let { open -> { open(row.message.id) } })
                    }
                    Box(Modifier.padding(start = if (row.group.isNotBlank()) GROUP_INDENT else 0.dp)
                    .then(if (row.group.isNotBlank()) Modifier.testTag("remGroupReply") else Modifier)) { RemMessageRow(client, home, row, onTask, onThread, open, named = named,
                    live = row.message.id in liveWork, followUps = row.message.id == followUpsFor, newest = row.message.id == newestRem,
                    onFolded = { folded(row.key) }, onFollowUp = onFollowUp,
                    onReply = onReply?.let { reply -> { reply(RemRich.replyTarget(row.message)) } },
                    onShow = { id -> id.takeIf { it in shown }?.let { { show(it) } } },
                    onShowResult = results[row.message.id]?.let { { show(it) } },
                    onEdit = onEdit?.takeIf { row.message.id == editable }?.let { edit -> {
                        // As on the desktop: its words, files and quote go back in the box, and the box says it is editing.
                        onSuggest(row.message.body.take(4000))
                        row.message.referenced?.let { onReply?.invoke(it) }
                        edit(RemRich.Edit(row.message.id, row.message.attachments))
                    } },
                    onEditUnread = onEditUnread?.takeIf { RemRich.unreadActions(row.message, home) }?.let { edit -> { edit(row.message) } },
                    onTakeBack = { client.takeBackRemMessage(row.message) }.takeIf { onEditUnread != null && RemRich.unreadActions(row.message, home) },
                    reveal = foundRequest?.first == row.message.id, onSave = save) } } }
                // Closing from here brings the group's message back into view when it is above the chat.
                is GroupEndRow -> RepliesHideEnd {
                    folded(row.root)
                    opened = opened - row.root
                }
            }
        }
        if (progress) item {
            Row(Modifier.padding(top = 10.dp), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                RemMessageFace(waitingFor.firstOrNull() ?: Rems.byId(home.rems, Rems.DEFAULT_ID, home.remsFormer))
                Column(Modifier.weight(1f).padding(top = 3.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    // While several replies run, each names the message it answers so they can be told apart.
                    if (replying && remOthers.isNotEmpty()) AnsweringQuote(everything, home.answering, shown) { show(it) }
                    // The reply as it is written. TalkBack reads the finished message instead of every fragment.
                    if (replying && draft.isNotBlank()) Box(Modifier.clearAndSetSemantics { testTag = "remDraft" }) { ChatMarkdown(draft) }
                    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                        // The seconds left sit in their own text, outside the announced line, so TalkBack doesn't read every tick.
                        val countdown = RemRich.readCountdownText(rememberReadSecondsLeft(home))
                        Text(if (countdown.isEmpty()) RemRich.progressLine(home) else RemRich.progressLine(home).removeSuffix("…"),
                            Modifier.weight(1f, fill = false).testTag("remProgressLine").semantics { liveRegion = LiveRegionMode.Polite }, style = MaterialTheme.typography.bodyMedium, color = LocalRemColors.current.muted)
                        if (countdown.isNotEmpty()) Text("· $countdown", Modifier.testTag("remReadCountdown"),
                            style = MaterialTheme.typography.bodyMedium, color = LocalRemColors.current.muted)
                        // Nothing to cancel while Rem only waits; the desktop names no reply then either.
                        if (replying) RemCancelReply(client, home)
                        else RemReadNow(client, home)
                    }
                }
            }
        }
        if (remOthers.isNotEmpty()) item(key = "otherReplies") {
            Column {
                remOthers.forEach { reply ->
                    RemOtherReplyRow(client, home, reply) { AnsweringQuote(everything, reply.answering, shown) { show(it) } }
                }
            }
        }
        if (lanes) item(key = "lanes") {
            RemLaneRows(client, home, filter, quote = { id -> AnsweringQuote(everything, id, shown) { show(it) } }) { remId ->
                others.filter { it.remId == remId }.forEach { reply ->
                    RemOtherReplyRow(client, home, reply) { AnsweringQuote(everything, reply.answering, shown) { show(it) } }
                }
            }
        }
        items(pending, key = { "queued-" + it.id }) { message ->
            val unsent = refused[message.id]
            if (unsent != null) RemUnsentRow(client, unsent, home.filesThread, onEditUnsent)
            else RemQueuedRow(message.text, message.fileIds.map { id -> client.files.firstOrNull { it.id == id }?.name ?: "Attachment" },
                message.refersTo?.let { id -> home.messages.firstOrNull { it.id == id } }?.let(RemRich::replyTarget), RemSend.queuedNote(client.connected))
        }
        client.remHeld?.let { held -> item(key = "held") { RemHeldRow(client, held, onEditHeld) } }
    }
    // Straight to the very end, however far up: an animated scroll stopped short while the rows it passed measured.
    NewMessagesPill(unseen, onClick = { pinned = true; unseen = 0; seenId = newestId; scope.launch { scrollToEnd(list, last) } },
        Modifier.align(Alignment.BottomCenter).padding(bottom = 12.dp))
    }
}

/** The message one of several replies Rem writes at once answers, as a quote that shows it when tapped. */
@Composable
private fun AnsweringQuote(messages: List<RemMessage>, id: String, shown: Set<String>, onShow: (String) -> Unit) {
    val message = messages.firstOrNull { it.id == id && id.isNotBlank() } ?: return
    ReplyQuote(RemReference(message.id, message.role, message.body, message.createdAt), onShow = if (id in shown) ({ onShow(id) }) else null)
}

/**
 * One of a Rem's replies beside its first, to messages it read while that one ran: the Rem's picture, the message it
 * answers, the reply as it is written, its progress and its own Cancel, which stops this reply alone. As on the desktop.
 */
@RequiresApi(29)
@Composable
private fun RemOtherReplyRow(client: LiveClient, home: RemHome, reply: RemOtherReply, quote: @Composable () -> Unit) {
    val person = Rems.byId(home.rems, reply.remId, home.remsFormer)
    Row(Modifier.padding(top = 10.dp).testTag("remOtherReply-${reply.id}"), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
        RemMessageFace(person)
        Column(Modifier.weight(1f).padding(top = 3.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            quote()
            if (reply.draftReply.isNotBlank()) Box(Modifier.clearAndSetSemantics { }) { ChatMarkdown(reply.draftReply) }
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                Text(RemRich.otherReplyLine(reply, person), Modifier.weight(1f, fill = false).semantics { liveRegion = LiveRegionMode.Polite },
                    style = MaterialTheme.typography.bodyMedium, color = LocalRemColors.current.muted)
                if (reply.cancelReply.isNotBlank()) {
                    var tapped by remember(reply.cancelReply) { mutableStateOf(false) }
                    TextButton(onClick = {
                        tapped = true
                        val params = org.json.JSONObject().put("message_id", reply.cancelReply)
                        if (reply.remId != Rems.DEFAULT_ID) params.put("rem_id", reply.remId)
                        client.desktopAction(RemHome.CANCEL_REPLY, params)
                    },
                        enabled = client.connected && !tapped, contentPadding = PaddingValues(horizontal = 8.dp, vertical = 0.dp),
                        colors = ButtonDefaults.textButtonColors(contentColor = LocalRemColors.current.muted),
                        modifier = Modifier.heightIn(min = 32.dp).testTag("remOtherReplyCancel-${reply.id}").semantics { contentDescription = "Cancel this reply" }) {
                        Text(if (tapped) "Cancelling…" else "Cancel", style = MaterialTheme.typography.labelMedium)
                    }
                }
            }
        }
    }
}

/**
 * Cancel beside Rem's progress line, as on the desktop: quiet text while Rem reads, thinks or retries. The desktop names
 * the message it stops in [RemHome.cancelReply] and sends none once Rem acts on its reply, so a task Rem starts is never
 * undone. It answers with the chat, free again, with a short note and the message to send again.
 */
@RequiresApi(29)
@Composable
private fun RemCancelReply(client: LiveClient, home: RemHome) {
    val message = home.cancelReply.takeIf { it.isNotBlank() } ?: return
    // Tapped for this message, and the desktop hasn't answered yet.
    var tapped by remember(message) { mutableStateOf(false) }
    val sending = tapped && "rem.home" in client.desktopBusy
    TextButton(onClick = { tapped = true; client.desktopAction(RemHome.CANCEL_REPLY, org.json.JSONObject().put("message_id", message)) },
        enabled = client.connected && !sending, contentPadding = PaddingValues(horizontal = 8.dp, vertical = 0.dp),
        colors = ButtonDefaults.textButtonColors(contentColor = LocalRemColors.current.muted),
        modifier = Modifier.heightIn(min = 32.dp).testTag("remCancelReply").semantics { contentDescription = "Cancel Rem's reply" }) {
        Text(if (sending) "Cancelling…" else "Cancel", style = MaterialTheme.typography.labelMedium)
    }
}

/**
 * The whole seconds left before Rem reads the messages it waits on, ticking each second, or null with no countdown
 * ([RemRich.readSecondsLeft]). It counts from when this phone got the wait's [RemHome.readDueAt], from the seconds the
 * desktop said were left, so the phone's own clock doesn't matter.
 */
@Composable
internal fun rememberReadSecondsLeft(home: RemHome?): Int? {
    val due = home?.takeIf { it.turnState == RemHome.WAITING }?.readDueAt.orEmpty()
    // The same wait keeps its first count however often the chat refreshes; a new message or keystroke starts a new one.
    val start = remember(due) { android.os.SystemClock.elapsedRealtime() }
    val readIn = remember(due) { home?.readIn ?: 0 }
    var left by remember(due) { mutableIntStateOf(readIn) }
    LaunchedEffect(due) {
        if (due.isBlank()) return@LaunchedEffect
        while (left > 0) {
            val elapsed = android.os.SystemClock.elapsedRealtime() - start
            left = RemRich.secondsLeft(readIn, elapsed)
            kotlinx.coroutines.delay(1000L - elapsed % 1000L)
        }
    }
    return if (due.isBlank()) null else left
}

/**
 * Read now beside "Waiting for more messages", as on the desktop: Rem reads every unread message at once, still together.
 * Shown only while Rem waits and the desktop takes [RemHome.READ_NOW] ([RemRich.readNowRequest]); an older desktop
 * keeps the wait as it was. A tap shows Rem reading at once ([LiveClient.readRemNow]), so the button goes with the wait.
 */
@RequiresApi(29)
@Composable
private fun RemReadNow(client: LiveClient, home: RemHome) {
    RemRich.readNowRequest(home) ?: return
    TextButton(onClick = { client.readRemNow() },
        enabled = client.connected, contentPadding = PaddingValues(horizontal = 8.dp, vertical = 0.dp),
        colors = ButtonDefaults.textButtonColors(contentColor = LocalRemColors.current.muted),
        modifier = Modifier.heightIn(min = 32.dp).testTag("remReadNow").semantics { contentDescription = "Have Rem read your messages now" }) {
        Text("Read now", style = MaterialTheme.typography.labelMedium)
    }
}

/** A message the desktop refused stays here with the reason, Try again and Edit, instead of disappearing. */
@RequiresApi(29)
@Composable
private fun RemUnsentRow(client: LiveClient, unsent: LiveClient.RemUnsent, thread: String?, onEdit: ((LiveClient.RemUnsent) -> Unit)?) {
    val message = unsent.message
    var retrying by remember { mutableStateOf(false) }
    Column(Modifier.fillMaxWidth().padding(top = 10.dp).semantics { isTraversalGroup = true }, horizontalAlignment = Alignment.End) {
        Surface(color = LocalRemColors.current.bubble.copy(alpha = .6f), contentColor = LocalRemColors.current.bubbleInk,
            shape = RoundedCornerShape(18.dp, 18.dp, 6.dp, 18.dp), modifier = Modifier.fillMaxWidth(.82f).wrapContentWidth(Alignment.End)) {
            Column(Modifier.padding(horizontal = 14.dp, vertical = 9.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                unsent.replyTo?.let { ReplyQuote(it) }
                if (message.text.isNotBlank()) Text(message.text, style = MaterialTheme.typography.bodyLarge)
                message.fileIds.forEach { id ->
                    Text(client.files.firstOrNull { it.id == id }?.name ?: "Attachment", style = MaterialTheme.typography.labelMedium)
                }
            }
        }
        Text("Didn't send: ${unsent.detail}", Modifier.padding(top = 4.dp).semantics { liveRegion = LiveRegionMode.Polite },
            style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.error)
        Row {
            // Files that didn't finish uploading are gone from this phone, so only Edit can send it again.
            val retry = RemSend.availableFiles(message.fileIds, client.files, thread) == message.fileIds
            // Offline it waits on this phone, like any message sent from the box.
            if (retry) TextButton(enabled = !retrying, onClick = {
                retrying = true
                client.sendRemMessage(message.text, message.fileIds, replyTo = unsent.replyTo, edit = unsent.edit,
                    onCommitted = { client.dismissRemUnsent(message.id) }, onFailed = { retrying = false })
            }) { Text("Try again") }
            // Edit waits for an empty message box, so the next draft is never mixed into this message.
            if (onEdit != null) TextButton(enabled = !retrying, onClick = { onEdit(unsent) }) { Text("Edit") }
        }
    }
}

/**
 * Your message in this phone's outbox: sent from the box, not yet in the desktop's chat. Offline it waits here as
 * "Queued on phone", like a thread's message, and goes once the phone reconnects.
 */
@OptIn(ExperimentalLayoutApi::class)
@Composable
internal fun RemQueuedRow(text: String, files: List<String>, replyTo: RemReference?, note: String) {
    Column(Modifier.fillMaxWidth().padding(top = 10.dp).testTag("remQueued"), horizontalAlignment = Alignment.End) {
        Surface(color = LocalRemColors.current.bubble.copy(alpha = .6f), contentColor = LocalRemColors.current.bubbleInk,
            shape = RoundedCornerShape(18.dp, 18.dp, 6.dp, 18.dp), modifier = Modifier.fillMaxWidth(.82f).wrapContentWidth(Alignment.End)) {
            Column(Modifier.padding(horizontal = 14.dp, vertical = 9.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                replyTo?.let { ReplyQuote(it) }
                if (text.isNotBlank()) Text(text, style = MaterialTheme.typography.bodyLarge)
                if (files.isNotEmpty()) FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    files.forEach { name -> Text(name, Modifier.background(LocalRemColors.current.bubble, RoundedCornerShape(8.dp)).padding(horizontal = 8.dp, vertical = 4.dp),
                        style = MaterialTheme.typography.labelMedium, maxLines = 1, overflow = TextOverflow.Ellipsis) }
                }
            }
        }
        Text(note, Modifier.padding(top = 4.dp).semantics { liveRegion = LiveRegionMode.Polite }, style = MaterialTheme.typography.labelSmall,
            color = LocalRemColors.current.muted)
    }
}

/**
 * A message sent while its files upload. It shows each file's ring filling and goes to Rem once they have arrived;
 * Edit takes it back to the message box with its files.
 */
@RequiresApi(29)
@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun RemHeldRow(client: LiveClient, held: LiveClient.RemHeld, onEdit: ((LiveClient.RemHeld) -> Unit)?) {
    val files = held.fileIds.mapNotNull { id -> client.files.firstOrNull { it.id == id } }
    val left = files.count { it.state != "available" }
    val size = files.sumOf { it.size }
    val confirmed = files.sumOf { if (it.state == "available") it.size else it.bytes }
    Column(Modifier.fillMaxWidth().padding(top = 10.dp).testTag("remHeld"), horizontalAlignment = Alignment.End) {
        Surface(color = LocalRemColors.current.bubble.copy(alpha = .6f), contentColor = LocalRemColors.current.bubbleInk,
            shape = RoundedCornerShape(18.dp, 18.dp, 6.dp, 18.dp), modifier = Modifier.fillMaxWidth(.82f).wrapContentWidth(Alignment.End)) {
            Column(Modifier.padding(horizontal = 14.dp, vertical = 9.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                held.replyTo?.let { ReplyQuote(it) }
                if (held.text.isNotBlank()) Text(held.text, style = MaterialTheme.typography.bodyLarge)
                FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    held.fileIds.forEach { id -> client.files.firstOrNull { it.id == id }.let { AttachmentTile(id, it?.name ?: "Attachment", it?.size ?: 0) } }
                }
            }
        }
        // Spoken once per change of what it waits for, not at every percent.
        val waiting = when {
            !client.connected -> "Not connected. Sends to Rem once its files upload."
            left == 1 -> "Sends to Rem once 1 file uploads"
            else -> "Sends to Rem once $left files upload"
        }
        Row(Modifier.padding(top = 4.dp), verticalAlignment = Alignment.CenterVertically) {
            Text(waiting, Modifier.semantics { liveRegion = LiveRegionMode.Polite }, style = MaterialTheme.typography.labelSmall,
                color = LocalRemColors.current.muted)
            if (size > 0 && client.connected) Text(" · " + percent(UploadQueue.progress("receiving", confirmed, size)), style = MaterialTheme.typography.labelSmall,
                color = LocalRemColors.current.muted)
        }
        if (onEdit != null) TextButton(onClick = { client.editRemHeld(onEdit) }) { Text("Edit") }
    }
}

@Composable
private fun RemWelcome(enabled: Boolean, onSuggest: (String) -> Unit) {
    Column(Modifier.fillMaxWidth().padding(top = 40.dp, bottom = 16.dp), horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.spacedBy(10.dp)) {
        RemFace(84.dp, 44.dp)
        Text("Hi, I’m Rem.", style = MaterialTheme.typography.headlineSmall)
        Text("Tell me what you need. I’ll start the work on your desktop, check it, and let you know when it’s done.",
            style = MaterialTheme.typography.bodyMedium, color = LocalRemColors.current.muted, textAlign = TextAlign.Center)
        SUGGESTIONS.forEach { text ->
            OutlinedButton(onClick = { onSuggest(text) }, enabled = enabled, shape = RoundedCornerShape(999.dp)) { Text(text, style = MaterialTheme.typography.bodyMedium) }
        }
    }
}

@RequiresApi(29)
@Composable
private fun RemMessageRow(client: LiveClient, home: RemHome, row: MessageRow, onTask: (String) -> Unit, onThread: (String) -> Unit,
                          onOpen: (String, String) -> Unit, named: Boolean = false, live: Boolean = true, followUps: Boolean = false, newest: Boolean = false,
                          onFolded: () -> Unit = {}, onFollowUp: ((String) -> Unit)? = null, onReply: (() -> Unit)? = null,
                          onShow: (String) -> (() -> Unit)? = { null }, onShowResult: (() -> Unit)? = null, onEdit: (() -> Unit)? = null,
                          onEditUnread: (() -> Unit)? = null, onTakeBack: (() -> Unit)? = null,
                          reveal: Boolean = false, onSave: (String, String) -> Unit) {
    val colors = LocalRemColors.current
    val message = row.message
    val first = row.first
    if (message.role == "user") {
        Column(Modifier.fillMaxWidth().padding(top = if (first) 10.dp else 0.dp), horizontalAlignment = Alignment.End) {
            Surface(color = colors.bubble, contentColor = colors.bubbleInk, shape = RoundedCornerShape(18.dp, 18.dp, 6.dp, 18.dp),
                modifier = Modifier.fillMaxWidth(.82f).wrapContentWidth(Alignment.End)) {
                Column(Modifier.padding(horizontal = 14.dp, vertical = 9.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    if (row.quote) ReplyQuotes(message, onShow)
                    if (message.attachments.isNotEmpty()) MessageAttachments(message.attachments, messageId = message.id)
                    if (message.body.isNotBlank()) FoldableText(onFolded = onFolded, reveal = reveal) {
                        SelectionContainer { Text(message.body, style = MaterialTheme.typography.bodyLarge) }
                    }
                }
            }
            // Rem handed it to another Rem on its own, or you sent it on: one small line, no message from Rem, with Send to… beside it.
            Rems.routedNote(message.routedTo, message.autoRouted, home.rems, home.remsFormer, message.routeGuess, message.sentByYou).takeIf { it.isNotEmpty() }?.let { note ->
                val choices = Rems.sendToChoices(message, home)
                Row(Modifier.fillMaxWidth(.82f).padding(top = 3.dp, end = 4.dp), horizontalArrangement = Arrangement.End, verticalAlignment = Alignment.CenterVertically) {
                    Text(note, Modifier.weight(1f, fill = false).testTag("remAutoRouted"), style = MaterialTheme.typography.labelSmall, color = colors.muted,
                        textAlign = TextAlign.End)
                    if (choices.isNotEmpty()) RemSendTo(choices, enabled = client.connected && "rem.home" !in client.desktopBusy) { remId ->
                        client.desktopAction(RemHome.SEND_TO, Rems.sendToParams(message, remId))
                    }
                }
            }
            if (message.state == "failed") Text("Not delivered", Modifier.padding(top = 4.dp), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.error)
            // Sent and held by the desktop until Rem reads it with any others; it has no place to reply to yet.
            else if (RemRich.waiting(message)) Row(verticalAlignment = Alignment.CenterVertically) {
                // Not read yet: change it or take it back before Rem reads it, as on the desktop.
                if (onEditUnread != null) MessageFootButton("Edit", ThreadIcons.Edit, "remEditUnread", "Edit your message before Rem reads it", onEditUnread)
                if (onTakeBack != null) MessageFootButton("Take back", ThreadIcons.Undo, "remTakeBack", "Take back your message before Rem reads it", onTakeBack,
                    enabled = client.connected && "rem.home" !in client.desktopBusy)
                row.stamp?.let { MessageStampText(it, Modifier.padding(top = 3.dp, end = 4.dp)) }
                ReadMark(read = false)
            }
            else Row(verticalAlignment = Alignment.CenterVertically) {
                // After you cancelled Rem's reply: change the message and send it again in its place.
                if (onEdit != null) TextButton(onClick = onEdit, contentPadding = PaddingValues(horizontal = 8.dp, vertical = 0.dp),
                    colors = ButtonDefaults.textButtonColors(contentColor = colors.muted),
                    modifier = Modifier.heightIn(min = 32.dp).testTag("remEditCancelled").semantics { contentDescription = "Edit your message and send it again" }) {
                    Icon(ThreadIcons.Edit, null, Modifier.size(14.dp))
                    Spacer(Modifier.width(4.dp))
                    Text("Edit", style = MaterialTheme.typography.labelMedium)
                }
                // Your own messages can be copied and replied to as well.
                if (onReply != null || message.body.isNotBlank()) RemMessageMenu(message, onReply)
                if (message.queuedAfter.isNotEmpty()) Text(RemRich.queuedNote(message.queuedAfter), Modifier.padding(top = 3.dp, end = 8.dp),
                    style = MaterialTheme.typography.labelSmall, color = colors.muted)
                row.stamp?.let { MessageStampText(it, Modifier.padding(top = 3.dp, end = 4.dp)) }
                if (message.read) ReadMark(read = true)
            }
        }
        return
    }
    val author = Rems.byId(home.rems, Rems.authorOf(message.remId), home.remsFormer)
    Row(Modifier.fillMaxWidth().padding(top = if (first) 10.dp else 0.dp), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
        if (first) RemMessageFace(author) else Spacer(Modifier.width(28.dp))
        Column(Modifier.weight(1f).padding(top = 3.dp)) {
            // With several Rems, a run of one Rem's messages starts with its name.
            if (first && named) RemByline(author)
            if (row.follows) HorizontalDivider(Modifier.padding(top = 6.dp, bottom = 10.dp).testTag("remFollows"), color = MaterialTheme.colorScheme.outlineVariant)
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                if (row.quote) ReplyQuotes(message, onShow)
                val source = LinkSource.of("rem", null, message.id)
                val body = remember(message.body, message.result) { RemRich.bodyWithoutCardLinks(message.body, message.result) }
                // A self-work report shows its numbers as a table in place of its text.
                val reportStats = message.selfWorkReport?.takeIf { it.stats.isNotEmpty() }
                if (reportStats != null) SelfWorkReportStats(reportStats)
                else if (body.isNotBlank()) FoldableText(startOpen = newest, toggleColor = MaterialTheme.colorScheme.primary, onFolded = onFolded, reveal = reveal) { SelectionContainer { ChatMarkdown(body, source = source, mentions = message.fileMentions, images = message.imageMode) } }
                message.computerStep?.let { RemComputerStepCard(client, message.id, it) }
                RemDetails(message.details, source, message.fileMentions)
                // From Usage › Verified work, on the card only: the report's text, which Rem reads back, leaves it out.
                message.selfWorkReport?.takeIf { it.stats.isEmpty() }?.verifiedLine?.takeIf { it.isNotBlank() }?.let {
                    Text(it, style = MaterialTheme.typography.titleSmall, modifier = Modifier.testTag("remSelfWorkVerified"))
                }
                message.selfWorkReport?.takeIf { it.items.isNotEmpty() }?.let { SelfWorkReportList(it, onTask, onThread) }
                message.result?.let { RemResultCard(client, it, message.id, onThread) }
                if (message.files.isNotEmpty()) RemReplyFiles(client, message.files, save = onSave, open = onOpen)
                message.work?.let { work -> WorkCard(home, work, onTask, onThread, live, onShowResult) }
                // The question this update brings, with Rem's recommendation and Use this while it waits.
                message.work?.decision?.let { RemDecisionChatCard(client, home, it) }
                // A change to a decision the user asked for, with its before and after; only OK applies it.
                message.decisionEdits.forEach { RemDecisionEditCard(client, home, it) }
                PhoneActionCards(message.phoneActions, colors.muted, rememberPhoneActionOpener(), rememberContactPicker())
                RemMemoryNoteView(client, message)
                RemResultActions(client, home, message, live)
                if (message.linkedFiles.isNotEmpty()) LinkedFileTiles(message.linkedFiles, source, compact = true)
                if (followUps) RemFollowUps(message.suggestions, onFollowUp)
            }
            // The stamp and the message's ⋯ menu (Reply, Copy, model and time) share one line.
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                row.stamp?.let { MessageStampText(it, Modifier.padding(top = 2.dp)) }
                Spacer(Modifier.weight(1f))
                if (onReply != null || message.body.isNotBlank()) RemMessageMenu(message, onReply)
            }
        }
    }
}

/**
 * The messages a message replies to, one quote each, stacked: the first it names, then any others one Rem reply answers
 * together. Tapping a quote shows its message when it is in the phone's part of the chat.
 */
@Composable
private fun ReplyQuotes(message: RemMessage, onShow: (String) -> (() -> Unit)?) {
    message.referenced?.let { ReplyQuote(it, onShow = onShow(it.id)) }
    message.alsoReferenced.forEach { ReplyQuote(it, onShow = onShow(it.id)) }
}

/** A single check while your message waits unread, two once Rem has read it, as on the desktop. */
@Composable
private fun ReadMark(read: Boolean) {
    val label = if (read) RemRich.READ_NOTE else RemRich.WAITING_NOTE
    Icon(if (read) ThreadIcons.CheckCheck else ThreadIcons.Check, null, Modifier.padding(top = 3.dp, end = 4.dp).size(14.dp)
        .testTag(if (read) "remRead" else "remUnread").semantics { contentDescription = label }, tint = LocalRemColors.current.muted)
}

/** A quiet text button under your message, such as Edit and Take back while Rem hasn't read it. */
@Composable
private fun MessageFootButton(label: String, icon: androidx.compose.ui.graphics.vector.ImageVector, tag: String, description: String,
                              onClick: () -> Unit, enabled: Boolean = true) {
    TextButton(onClick = onClick, enabled = enabled, contentPadding = PaddingValues(horizontal = 8.dp, vertical = 0.dp),
        colors = ButtonDefaults.textButtonColors(contentColor = LocalRemColors.current.muted),
        modifier = Modifier.heightIn(min = 32.dp).testTag(tag).semantics { contentDescription = description }) {
        Icon(icon, null, Modifier.size(14.dp))
        Spacer(Modifier.width(4.dp))
        Text(label, style = MaterialTheme.typography.labelMedium)
    }
}

/** How far a reply in an open group sits in from the left. */
private val GROUP_INDENT = 38.dp

/** Keeps which groups of replies are open across rotation and process death. */
private val OpenGroupsSaver = androidx.compose.runtime.saveable.Saver<Set<String>, ArrayList<String>>(
    save = { ArrayList(it) }, restore = { it.toSet() })

/** An offset past any message's height: [scrollToEnd] asks for it and the list stops at its end. */
private const val PAST_THE_END = 1_000_000

/**
 * The keyboard opening, or the message box growing, shortens [list] from below; while [pinned] at its end, it stays at
 * the end, the bottom of its last row [last].
 */
@Composable
internal fun KeepEndOnShrink(list: androidx.compose.foundation.lazy.LazyListState, pinned: Boolean, last: Int) {
    val atEnd by rememberUpdatedState(pinned)
    val latestLast by rememberUpdatedState(last)
    LaunchedEffect(list) {
        var height = 0
        snapshotFlow { list.layoutInfo.viewportSize.height }.collect { now ->
            if (now in 1 until height && atEnd && !list.isScrollInProgress) scrollToEnd(list, latestLast)
            height = now
        }
    }
}

/**
 * Shows the very end of the chat, the bottom of its last row [last], however tall that row is and however far up the
 * chat was. Rows measure as they come into view, so the end is checked again for a few frames.
 */
internal suspend fun scrollToEnd(list: androidx.compose.foundation.lazy.LazyListState, last: Int) {
    list.scrollToItem(last, PAST_THE_END)
    repeat(3) {
        withFrameNanos { }
        if (!list.canScrollForward) return
        list.scrollToItem(last, PAST_THE_END)
    }
}

/**
 * What a conversation's first message lists of its replies, as on the desktop: the [TASKS] other tasks heard from most
 * recently, newest first, and the files their messages show, with those Rem's own answers show, at most the newest
 * [FILES]. The root's own task counts as shown, since its card is the root. [moreTasks] and [moreFiles] count the rest,
 * which the conversation thread shows. [tasks] come with the one heard from last at the end, [files] oldest first.
 */
internal data class GroupPreview(val tasks: List<RemGroupTask>, val moreTasks: Int, val files: List<RemLinkedFile>, val moreFiles: Int) {
    companion object {
        const val TASKS = 3
        const val FILES = 6

        fun of(root: RemMessage, tasks: List<RemGroupTask>, files: List<RemLinkedFile>): GroupPreview {
            val own = root.work?.taskId.orEmpty()
            val others = tasks.filter { it.work.taskId != own }
            val shown = others.takeLast(TASKS).reversed()
            val ids = shown.mapTo(HashSet()) { it.work.taskId }.apply { if (own.isNotBlank()) add(own) }
            // A file no task's message shows, or one from a computer that doesn't say, stays listed.
            val newest = files.filter { file -> file.taskIds.isEmpty() || file.taskIds.any { it in ids } }.takeLast(FILES)
            return GroupPreview(shown, others.size - shown.size, newest, files.size - newest.size)
        }

        fun moreTasks(count: Int) = if (count == 1) "1 more task" else "$count more tasks"
        fun moreFiles(count: Int) = if (count == 1) "1 more file" else "$count more files"
    }
}

/**
 * Under a message with replies: the 3 other tasks its group heard from most recently, as they stand now, one short row
 * each, and their messages' files as small chips ([GroupPreview]), each followed by "7 more tasks" or "4 more files" when
 * there are more, which opens the conversation ([onMore]); then "N replies", which shows or hides them. A task row opens
 * its task; [onShow] scrolls to a message.
 */
@Composable
private fun RemGroupSummary(home: RemHome, row: GroupRow, onTask: (String) -> Unit, onThread: (String) -> Unit, onShow: (String) -> Unit,
                            onMore: () -> Unit, onToggle: () -> Unit) {
    val muted = LocalRemColors.current.muted
    val preview = remember(row.root, row.tasks, row.files) { GroupPreview.of(row.root, row.tasks, row.files) }
    Column(Modifier.fillMaxWidth().padding(start = GROUP_INDENT, top = 4.dp).testTag("remGroupSummary"), verticalArrangement = Arrangement.spacedBy(6.dp)) {
        if (preview.tasks.isNotEmpty()) {
            Text("Tasks", style = MaterialTheme.typography.labelMedium, color = muted, modifier = Modifier.semantics { heading() })
            Surface(shape = RoundedCornerShape(10.dp), color = MaterialTheme.colorScheme.surface, modifier = Modifier.widthIn(max = 520.dp),
                border = androidx.compose.foundation.BorderStroke(1.dp, MaterialTheme.colorScheme.outlineVariant)) {
                Column {
                    preview.tasks.forEachIndexed { index, task ->
                        if (index > 0) HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
                        Box(Modifier.testTag("remGroupTask")) { GroupTaskRow(home, task.work, onTask) }
                    }
                }
            }
            if (preview.moreTasks > 0) GroupMore(GroupPreview.moreTasks(preview.moreTasks), "remGroupMoreTasks", onMore)
        }
        if (preview.files.isNotEmpty()) {
            Text("Files", style = MaterialTheme.typography.labelMedium, color = muted, modifier = Modifier.semantics { heading() })
            LinkedFileTiles(preview.files, LinkSource.of("rem", null, row.root.id), compact = true)
            if (preview.moreFiles > 0) GroupMore(GroupPreview.moreFiles(preview.moreFiles), "remGroupMoreFiles", onMore)
        }
        // While its conversation thread is unread, "3 replies" has a dot and TalkBack hears "3 replies, new".
        val new = !row.open && RemConversations.unread(home.conversationThreads, row.root.id)
        if (row.count > 0) TextButton(onClick = onToggle, contentPadding = PaddingValues(horizontal = 4.dp, vertical = 0.dp),
            modifier = Modifier.heightIn(min = 40.dp).testTag("remRepliesToggle").semantics { stateDescription = if (row.open) "Expanded" else "Collapsed" }) {
            Icon(if (row.open) ThreadIcons.ChevronUp else ThreadIcons.ChevronDown, null, Modifier.size(16.dp))
            Spacer(Modifier.width(4.dp))
            val label = repliesLabel(row.count, row.open)
            Text(label, style = MaterialTheme.typography.labelLarge, modifier = Modifier.semantics { if (new) contentDescription = "$label, new" })
            if (new) {
                Spacer(Modifier.width(6.dp))
                Box(Modifier.testTag("remRepliesNew")) { UnreadDot() }
            }
        }
    }
}

/** One of the newest tasks under a conversation's first message: its glyph, title and where it stands, in one row. */
@Composable
private fun GroupTaskRow(home: RemHome, work: RemWork, onTask: (String) -> Unit) {
    val task = home.tasks.firstOrNull { it.id == work.taskId }
    val use24Hour = use24HourClock()
    val activity = task?.takeIf { work.taskAvailable }?.let { RemTaskStatus.activity(it, RemTaskStatus.formatter(use24Hour)) }
    val opens = work.taskId.isNotBlank() && work.taskAvailable
    Row(Modifier.fillMaxWidth().heightIn(min = 44.dp).clickable(enabled = opens, onClickLabel = "Open task") { onTask(work.taskId) }
        .padding(horizontal = 10.dp, vertical = 4.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        if (task != null && activity != null) StatusIcon(taskGlyph(activity, task.type), toneColor(activity.tone), spinning = activity.spinning, size = 16.dp)
        Text(task?.title ?: work.title.ifBlank { "Task" }, Modifier.weight(1f), style = MaterialTheme.typography.labelLarge, maxLines = 1, overflow = TextOverflow.Ellipsis)
        (workStatus(work, task, use24Hour) ?: work.state.takeIf { it.isNotBlank() }?.let { RemTaskStatus.run(it).label })?.let {
            Text(it, style = MaterialTheme.typography.labelSmall, maxLines = 1,
                color = activity?.tone?.takeIf { tone -> tone != RemTaskStatus.Tone.NEUTRAL }?.let { tone -> toneColor(tone) } ?: MaterialTheme.colorScheme.onSurfaceVariant)
        }
    }
}

/**
 * "Self-work · Improve UX quality" above the first message of the thread self-work keeps for one objective
 * ([RemConversations.selfWorkLine]), lined up with the message's text. Tapping it opens the conversation ([onOpen]); with no
 * Conversations screen (an older desktop) it is only a label.
 */
@Composable
private fun SelfWorkThreadLine(line: String, onOpen: (() -> Unit)?) {
    val muted = LocalRemColors.current.muted
    Row(Modifier.padding(start = GROUP_INDENT - 6.dp, top = 6.dp).heightIn(min = if (onOpen != null) 40.dp else 0.dp)
        .then(if (onOpen != null) Modifier.clip(RoundedCornerShape(8.dp)).clickable(onClickLabel = "Open conversation", role = Role.Button, onClick = onOpen) else Modifier)
        .padding(horizontal = 6.dp, vertical = 2.dp).testTag("remSelfWorkLine").semantics(mergeDescendants = true) {},
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(5.dp)) {
        Icon(ThreadIcons.Target, null, Modifier.size(13.dp), tint = MaterialTheme.colorScheme.primary)
        Text(line, style = MaterialTheme.typography.labelMedium, color = muted, maxLines = 1, overflow = TextOverflow.Ellipsis)
    }
}

/** "7 more tasks" or "4 more files" under the first few: opens the conversation, which shows them all. */
@Composable
private fun GroupMore(label: String, tag: String, onOpen: () -> Unit) {
    TextButton(onClick = onOpen, contentPadding = PaddingValues(horizontal = 4.dp, vertical = 0.dp),
        modifier = Modifier.heightIn(min = 40.dp).testTag(tag)) {
        Text(label, style = MaterialTheme.typography.labelLarge, color = LocalRemColors.current.muted)
    }
}

/** Hide replies under an open group's last reply, lined up with the replies, as on the desktop. */
@Composable
private fun RepliesHideEnd(onHide: () -> Unit) {
    TextButton(onClick = onHide, contentPadding = PaddingValues(horizontal = 4.dp, vertical = 0.dp),
        modifier = Modifier.padding(start = GROUP_INDENT).heightIn(min = 40.dp).testTag("remRepliesHideEnd").semantics { stateDescription = "Expanded" }) {
        Icon(ThreadIcons.ChevronUp, null, Modifier.size(16.dp))
        Spacer(Modifier.width(4.dp))
        Text(repliesLabel(0, open = true), style = MaterialTheme.typography.labelLarge)
    }
}

/** "1 reply", "3 replies", or "Hide replies" while they show. */
internal fun repliesLabel(count: Int, open: Boolean): String = when {
    open -> "Hide replies"
    count == 1 -> "1 reply"
    else -> "$count replies"
}

/**
 * A long message's text folds to a preview with Show more under it, using the desktop's limits for this screen's height.
 * Only the text folds; quotes, files, cards and actions stay visible, and TalkBack and Copy still get all of the text.
 * The choice is kept per message while the chat is open, including when the row scrolls away.
 */
@Composable
internal fun FoldableText(startOpen: Boolean = false, toggleColor: Color = Color.Unspecified, onFolded: () -> Unit = {}, reveal: Boolean = false,
                          content: @Composable () -> Unit) {
    val density = LocalDensity.current
    val limits = RemRich.collapseLimits(windowHeightDp())
    val preview = with(density) { limits.preview.dp.roundToPx() }
    val threshold = with(density) { limits.threshold.dp.roundToPx() }
    val fade = with(density) { 48.dp.toPx() }
    var open by rememberSaveable { mutableStateOf(startOpen) }
    var long by remember { mutableStateOf(false) }
    // A search result in a folded message opens it.
    LaunchedEffect(reveal) { if (reveal) open = true }
    Column {
        // Measured at full height and clipped in the same pass, so a long message never shows unfolded first.
        Box(Modifier.testTag("remFold").clipToBounds().layout { measurable, constraints ->
            val placeable = measurable.measure(constraints.copy(maxHeight = Constraints.Infinity))
            val isLong = placeable.height > threshold
            if (isLong != long) long = isLong
            layout(placeable.width, if (isLong && !open) preview else placeable.height) { placeable.place(0, 0) }
        }.then(if (long && !open) Modifier.graphicsLayer { compositingStrategy = CompositingStrategy.Offscreen }.drawWithContent {
            drawContent()
            val start = ((size.height - fade) / size.height).coerceIn(0f, 1f)
            drawRect(Brush.verticalGradient(0f to Color.Black, start to Color.Black, 1f to Color.Transparent), blendMode = BlendMode.DstIn)
        } else Modifier)) { content() }
        if (long) FoldToggle(open, toggleColor.takeOrElse { LocalContentColor.current }) { open = !open; if (!open) onFolded() }
    }
}

/** The app window's height in dp. The keyboard doesn't change it, so messages don't refold while you type. */
@Composable
internal fun windowHeightDp(): Int = with(LocalDensity.current) { LocalWindowInfo.current.containerSize.height.toDp().value.toInt() }

@Composable
private fun FoldToggle(open: Boolean, color: Color, onToggle: () -> Unit) {
    val label = if (open) "Show less" else "Show more"
    Row(Modifier.heightIn(min = 48.dp).clickable(role = Role.Button, onClick = onToggle)
        .semantics { stateDescription = if (open) "Expanded" else "Collapsed" }.testTag("remFoldToggle").padding(end = 8.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(4.dp)) {
        Icon(if (open) ThreadIcons.ChevronUp else ThreadIcons.ChevronDown, null, Modifier.size(18.dp), tint = color)
        Text(label, style = MaterialTheme.typography.labelLarge, color = color)
    }
}

/** Shows the short stamp; TalkBack reads the full date and time. */
@Composable
private fun MessageStampText(stamp: MessageStamp, modifier: Modifier = Modifier) {
    Text(stamp.label, modifier.testTag("remStamp").semantics { contentDescription = stamp.full },
        style = MaterialTheme.typography.labelSmall, color = LocalRemColors.current.muted)
}

/** [onOpen], when set, makes the name and size a button that opens the file. */
@Composable
internal fun FileChip(name: String, size: Long, onOpen: (() -> Unit)? = null, thumbnail: androidx.compose.ui.graphics.ImageBitmap? = null, trailing: @Composable RowScope.() -> Unit = {}) {
    Surface(shape = RoundedCornerShape(6.dp), color = LocalContentColor.current.copy(alpha = .07f),
        border = androidx.compose.foundation.BorderStroke(1.dp, LocalContentColor.current.copy(alpha = .22f))) {
        Row(Modifier.padding(end = 4.dp), verticalAlignment = Alignment.CenterVertically) {
            Row(Modifier.weight(1f, fill = false)
                .then(if (onOpen != null) Modifier.heightIn(min = 40.dp).clickable(onClickLabel = "Open $name", role = Role.Button, onClick = onOpen)
                    .testTag("remFileName") else Modifier)
                .padding(start = 8.dp, end = 2.dp, top = 4.dp, bottom = 4.dp),
                verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                if (thumbnail != null) androidx.compose.foundation.Image(thumbnail, null, Modifier.size(56.dp).clip(RoundedCornerShape(5.dp)).testTag("remFileThumbnail"),
                    contentScale = androidx.compose.ui.layout.ContentScale.Crop, alignment = Alignment.TopCenter)
                else Icon(ThreadIcons.FileText, null, Modifier.size(14.dp))
                Text(name, Modifier.weight(1f, fill = false), style = MaterialTheme.typography.labelMedium, maxLines = 1, overflow = TextOverflow.Ellipsis,
                    textDecoration = if (onOpen != null) TextDecoration.Underline else null)
                Text(fileBytes(size), style = MaterialTheme.typography.labelSmall, color = LocalContentColor.current.copy(alpha = .7f))
            }
            Row(Modifier.padding(start = 4.dp), verticalAlignment = Alignment.CenterVertically) { trailing() }
        }
    }
}

/** The chat and each open conversation keep one Save destination across all their message rows. */
@RequiresApi(29)
@Composable
internal fun rememberRemFileSaver(client: LiveClient): (String, String) -> Unit {
    var exportId by rememberSaveable { mutableStateOf<String?>(null) }
    val exporter = rememberLauncherForActivityResult(ActivityResultContracts.CreateDocument("application/octet-stream")) { uri ->
        exportId?.let { id -> if (uri != null) client.exportFile(id, uri) }
        exportId = null
    }
    return { id, name -> exportId = id; exporter.launch(name) }
}

/** Files Rem sent in one message, with a shared picture viewer and a line for unavailable media. */
@RequiresApi(29)
@Composable
internal fun RemReplyFiles(client: LiveClient, sent: List<RemFile>, save: (String, String) -> Unit, open: (String, String) -> Unit) {
    LaunchedEffect(sent, client.fileStreams) { client.showReplies(sent) }
    // A tapped name plays or shows the file here while it loads; another app is one more tap away.
    val view = rememberFileOpener(client, showMedia = true, onSave = save)
    val files = ChatMedia.group(sent, { it.name }) { file -> client.files.firstOrNull { it.id == file.id }?.state ?: file.reply?.let { "available" } }
    if (files.pictures.size > 1) RemPictureGrid(client, files.pictures, save, open)
    else files.pictures.forEach { file -> RemMediaFile(client, file, MediaKind.IMAGE, open) { OfferedFile(client, file, save, view, thumbnail = false) } }
    files.rows.forEach { file ->
        val kind = ChatMedia.kind(file.name)
        if (kind != null) RemMediaFile(client, file, kind, open) { OfferedFile(client, file, save, view, thumbnail = false) }
        else OfferedFile(client, file, save, view)
    }
    if (files.gone.isNotEmpty()) GoneFilesLine(files.gone.map { it.name })
}

/**
 * A file Rem sent to this phone. Tapping its name downloads it when needed and then opens it; Download,
 * Save and Open stay beside it. A file that has expired or failed can't be opened and says so. [thumbnail] is off under
 * a picture or video, which already shows it.
 */
@RequiresApi(29)
@Composable
private fun OfferedFile(client: LiveClient, file: RemFile, onSave: (String, String) -> Unit, onOpen: (String, String) -> Unit, thumbnail: Boolean = true) {
    val local = client.files.firstOrNull { it.id == file.id }
    val state = local?.state
    // Held only while the row is on screen, so a file never opens later out of the blue.
    var openWhenReady by remember(file.id) { mutableStateOf(false) }
    LaunchedEffect(file.id, state, openWhenReady) {
        when {
            !openWhenReady -> {}
            state == "available" -> { openWhenReady = false; onOpen(file.id, file.name) }
            state !in setOf("offered", "receiving") -> openWhenReady = false
        }
    }
    val tap = SentFileTap.of(state)
    val drawn = thumbnail && local?.streamed == true
    val preview = if (drawn) client.mediaPreviews[file.id] else null
    LaunchedEffect(file.id, drawn, preview == null) { if (drawn && preview == null) client.requestMediaPreview(file.id) }
    val poster = (preview as? MediaPreview.Ready)?.poster
    FileChip(file.name, file.size, thumbnail = remember(poster) { poster?.asImageBitmap() }, onOpen = tap?.let { action -> {
        if (action == SentFileTap.DOWNLOAD) client.requestFile(file.id)
        if (action == SentFileTap.OPEN) onOpen(file.id, file.name) else openWhenReady = true
    } }) {
        ReceivedFileActions(file.name, state, if (local != null && local.size > 0) (local.bytes * 100 / local.size).toInt() else 0,
            client.connected, onDownload = { client.requestFile(file.id) }, onSave = { onSave(file.id, file.name) }, onOpen = { onOpen(file.id, file.name) })
    }
}

/**
 * What tapping a sent file's name does in each download state; null for a file that expired, failed or was
 * cancelled. Offline, the request waits in the phone's outbox and goes out when the desktop reconnects, as
 * happens for a moment after coming back from a viewer.
 */
internal enum class SentFileTap {
    OPEN, DOWNLOAD, WAIT;
    companion object {
        fun of(state: String?): SentFileTap? = when (state) {
            "available" -> OPEN
            "offered" -> DOWNLOAD
            "receiving" -> WAIT
            else -> null
        }
    }
}

/**
 * Links a Rem message to its task and work thread, kept short as a conversation grows: the task's glyph, title and where
 * it stands, then one line with Open work thread and Go to result. The arrow beside the title shows the run's steps. The
 * links stay after a finished one-time task leaves the task list; once the desktop has removed the task or thread,
 * opening it says so. A start card whose run has finished offers Go to result ([onResult]), which scrolls to the update
 * the run finished with, as a reply's quote does. It isn't there while the run works again, such as fixing what its
 * review found.
 */
@Composable
private fun WorkCard(home: RemHome, work: RemWork, onTask: (String) -> Unit, onThread: (String) -> Unit, live: Boolean = true,
                     onResult: (() -> Unit)? = null) {
    val task = home.tasks.firstOrNull { it.id == work.taskId }
    val run = listOfNotNull(task?.activeRun, task?.lastRun).plus(task?.runs.orEmpty()).firstOrNull { it.id == work.runId }
    val use24Hour = use24HourClock()
    var steps by rememberSaveable(work.runId) { mutableStateOf(false) }
    val hasSteps = live && run != null && RemRich.steps(run.state, reachedCheck = run.verificationThreadId.isNotBlank(), step = run.step).isNotEmpty()
    Surface(shape = RoundedCornerShape(10.dp), color = MaterialTheme.colorScheme.surface,
        border = androidx.compose.foundation.BorderStroke(1.dp, MaterialTheme.colorScheme.outlineVariant), modifier = Modifier.widthIn(max = 520.dp)) {
        Column {
            val opens = work.taskId.isNotBlank() && work.taskAvailable
            Row(Modifier.fillMaxWidth().clickable(enabled = opens, onClickLabel = "Open task") { onTask(work.taskId) }
                .padding(start = 10.dp, end = 4.dp, top = 4.dp, bottom = 2.dp), verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                // The task's glyph and colored status, as in the task list, while the card is the live one.
                val current = task?.takeIf { live && work.taskAvailable }
                val activity = current?.let { RemTaskStatus.activity(it, RemTaskStatus.formatter(use24Hour)) }
                if (current != null && activity != null) StatusIcon(taskGlyph(activity, current.type), toneColor(activity.tone), spinning = activity.spinning, size = 16.dp)
                Column(Modifier.weight(1f)) {
                    Text(task?.title ?: work.title.ifBlank { "Task" }, style = MaterialTheme.typography.labelLarge, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    (if (live) workStatus(work, task, use24Hour) else "Latest update below")?.let {
                        Text(it, style = MaterialTheme.typography.labelSmall, maxLines = 1, overflow = TextOverflow.Ellipsis,
                            color = activity?.tone?.takeIf { tone -> tone != RemTaskStatus.Tone.NEUTRAL }?.let { tone -> toneColor(tone) }
                                ?: MaterialTheme.colorScheme.onSurfaceVariant)
                    }
                }
                if (hasSteps) IconButton(onClick = { steps = !steps }, Modifier.size(40.dp).testTag("remWorkSteps")
                    .semantics { stateDescription = if (steps) "Expanded" else "Collapsed" }) {
                    Icon(if (steps) ThreadIcons.ChevronUp else ThreadIcons.ChevronDown, if (steps) "Hide progress" else "Show progress", Modifier.size(16.dp))
                }
                else if (opens) Icon(ThreadIcons.ChevronRight, null, Modifier.padding(end = 6.dp).size(16.dp))
            }
            if (hasSteps && steps && run != null) Box(Modifier.padding(start = 10.dp, end = 10.dp, bottom = 6.dp)) { RemProgress(run) }
            // The board tickets this task created, worked on or changed.
            val refs = TicketMentions.cardTickets(work, run)
            if (refs.isNotEmpty()) TicketPillRow(refs, LocalRemTickets.current, "Tickets for ${task?.title ?: work.title}", modifier = Modifier.padding(horizontal = 6.dp))
            val thread = work.threadId.isNotBlank() && work.threadAvailable
            val result = onResult != null && run?.active != true
            if (thread || result) Row(Modifier.padding(start = 2.dp, bottom = 2.dp), verticalAlignment = Alignment.CenterVertically) {
                val small = PaddingValues(horizontal = 8.dp, vertical = 0.dp)
                if (thread) TextButton(onClick = { onThread(work.threadId) }, contentPadding = small, modifier = Modifier.heightIn(min = 40.dp)) {
                    Icon(ThreadIcons.Threads, null, Modifier.size(14.dp))
                    Spacer(Modifier.width(4.dp))
                    Text("Open work thread", style = MaterialTheme.typography.labelMedium)
                }
                if (result) {
                    val title = task?.title ?: work.title.ifBlank { "this task" }
                    TextButton(onClick = onResult, contentPadding = small, modifier = Modifier.heightIn(min = 40.dp).testTag("remGoToResult")
                        .semantics { contentDescription = "Go to result for $title" }) {
                        Icon(ThreadIcons.ArrowDown, null, Modifier.size(14.dp))
                        Spacer(Modifier.width(4.dp))
                        Text("Go to result", style = MaterialTheme.typography.labelMedium)
                    }
                }
            }
        }
    }
}

/**
 * A self-work report's numbers, as the desktop laid them out: the period, then one label and value per row in a fixed
 * order, and each project's share under By project. No task's story; the task titles fold below it.
 */
@Composable
private fun SelfWorkReportStats(report: RemSelfWorkReport) {
    val colors = LocalRemColors.current
    Column(Modifier.widthIn(max = 520.dp).testTag("remSelfWorkStats"), verticalArrangement = Arrangement.spacedBy(6.dp)) {
        val title = report.headline.substringBefore(": ").ifBlank { "Self-work report" }
        val span = report.headline.substringAfter(": ", "")
        Text(buildAnnotatedString {
            withStyle(SpanStyle(fontWeight = FontWeight.SemiBold)) { append(title) }
            if (span.isNotBlank()) withStyle(SpanStyle(color = colors.muted)) { append(" · $span") }
        }, style = MaterialTheme.typography.bodyMedium)
        SelfWorkStatTable(report.stats.filter { !it.project }, "remSelfWorkStatRow")
        val projects = report.stats.filter { it.project }
        if (projects.isNotEmpty()) {
            Text("By project", style = MaterialTheme.typography.labelMedium, color = colors.muted, modifier = Modifier.padding(top = 2.dp))
            SelfWorkStatTable(projects, "remSelfWorkProjectRow")
        }
    }
}

@Composable
private fun SelfWorkStatTable(rows: List<RemSelfWorkStat>, tag: String) {
    val colors = LocalRemColors.current
    Surface(shape = RoundedCornerShape(10.dp), color = MaterialTheme.colorScheme.surface,
        border = androidx.compose.foundation.BorderStroke(1.dp, MaterialTheme.colorScheme.outlineVariant)) {
        Column {
            rows.forEachIndexed { index, row ->
                Row(Modifier.fillMaxWidth()
                    .background(if (index % 2 == 1) MaterialTheme.colorScheme.onSurface.copy(alpha = 0.04f) else Color.Transparent)
                    .padding(horizontal = 10.dp, vertical = 5.dp).testTag(tag)
                    .semantics(mergeDescendants = true) {}, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                    Text(row.label, Modifier.weight(0.42f), style = MaterialTheme.typography.bodySmall, color = colors.muted)
                    Text(row.value, Modifier.weight(0.58f), style = MaterialTheme.typography.bodySmall.copy(fontFeatureSettings = "tnum"))
                }
            }
        }
    }
}

/**
 * The tasks a period of self-work started, under its report message: each title with its outcome. A report with numbers
 * starts with them folded under Tasks (n). Tapping one opens its task as a task card does, or its work thread when the
 * desktop named no task. Long lists fold after [SELF_WORK_REPORT_SHOWN].
 */
@Composable
private fun SelfWorkReportList(report: RemSelfWorkReport, onTask: (String) -> Unit, onThread: (String) -> Unit) {
    var all by rememberSaveable(report.periodId) { mutableStateOf(false) }
    var open by rememberSaveable(report.periodId + ":tasks") { mutableStateOf(report.stats.isEmpty()) }
    val size = report.items.size
    val total = report.counts["tasks_total"]?.takeIf { it >= size }
    val omitted = report.counts["attention_omitted"] ?: 0
    TextButton(onClick = { open = !open }, Modifier.testTag("remSelfWorkTasks")
        .semantics { stateDescription = if (open) "Expanded" else "Collapsed" }) {
        Text(if (total != null) "Tasks ($size of $total listed)" else "Tasks ($size)")
        Spacer(Modifier.width(4.dp))
        Icon(if (open) ThreadIcons.ChevronUp else ThreadIcons.ChevronDown, null, Modifier.size(16.dp))
    }
    if (omitted > 0) Text("$omitted failed or blocked ${if (omitted == 1) "task" else "tasks"} omitted",
        style = MaterialTheme.typography.bodySmall, color = toneColor(RemTaskStatus.Tone.ATTENTION))
    if (!open) return
    val shown = if (all) report.items else report.items.take(SELF_WORK_REPORT_SHOWN)
    Surface(shape = RoundedCornerShape(12.dp), color = MaterialTheme.colorScheme.surface,
        border = androidx.compose.foundation.BorderStroke(1.dp, MaterialTheme.colorScheme.outlineVariant),
        modifier = Modifier.widthIn(max = 520.dp).testTag("remSelfWorkReport")) {
        Column {
            shown.forEachIndexed { index, item ->
                if (index > 0) HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
                val open: (() -> Unit)? = when {
                    item.taskId.isNotBlank() -> { { onTask(item.taskId) } }
                    item.threadId.isNotBlank() -> { { onThread(item.threadId) } }
                    else -> null
                }
                val (glyph, info) = RemTaskStatus.selfWorkOutcome(item.outcome)
                val color = toneColor(info.tone)
                Row(Modifier.fillMaxWidth().heightIn(min = 44.dp)
                    .then(if (open != null) Modifier.clickable(onClickLabel = if (item.taskId.isNotBlank()) "Open task" else "Open work thread", onClick = open) else Modifier)
                    .padding(horizontal = 12.dp, vertical = 6.dp).testTag("remSelfWorkReportItem"),
                    verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    StatusIcon(runGlyph(glyph), color, size = 16.dp)
                    Text(item.title.ifBlank { "Task" }, Modifier.weight(1f), style = MaterialTheme.typography.bodyMedium, maxLines = 2, overflow = TextOverflow.Ellipsis)
                    if (info.label.isNotBlank()) Text(info.label, style = MaterialTheme.typography.labelMedium,
                        color = if (info.tone == RemTaskStatus.Tone.NEUTRAL) MaterialTheme.colorScheme.onSurfaceVariant else color)
                    if (open != null) Icon(ThreadIcons.ChevronRight, null, Modifier.size(16.dp))
                }
            }
            if (report.items.size > SELF_WORK_REPORT_SHOWN) {
                HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
                TextButton(onClick = { all = !all }, Modifier.padding(horizontal = 4.dp).testTag("remSelfWorkReportMore")) {
                    Text(if (all) "Show fewer" else "Show ${size - SELF_WORK_REPORT_SHOWN} more")
                }
            }
        }
    }
}

private const val SELF_WORK_REPORT_SHOWN = 8

/** A work card's status: the task's live state, a note once the desktop removed it, or none for a task that left the list. */
internal fun workStatus(work: RemWork, task: RemTask?, use24Hour: Boolean = false): String? = when {
    !work.taskAvailable -> "Removed from your desktop"
    task == null -> work.pausedBy.takeIf { it.isNotBlank() }?.let(RunPause::label)
    else -> remActivity(task, use24Hour)
}

internal fun fileBytes(size: Long): String = when {
    size < 1024 -> "$size B"
    size < 1024 * 1024 -> "${size / 1024} KB"
    else -> FileExplorer.size(size)
}

/**
 * How Rem's message box sends a message: [LiveClient.sendRemMessage] in the app, holding it on this phone while its files
 * upload and queueing it in the encrypted outbox while offline. A test gives its own to see what was sent.
 */
internal fun interface RemSender {
    fun send(text: String, fileIds: List<String>, replyTo: RemReference?, edit: RemRich.Edit?, onCommitted: () -> Unit, onFailed: () -> Unit)
}

/** The app's [RemSender]. */
@RequiresApi(29)
internal fun LiveClient.remSender() = RemSender { text, files, replyTo, edit, onCommitted, onFailed ->
    sendRemMessage(text, files, toolSource = "chat", replyTo = replyTo, hold = true, edit = edit, onCommitted = onCommitted, onFailed = onFailed)
}

/**
 * The same message bar as threads: attach files, type, send. Files upload over the encrypted Wi-Fi link; Send doesn't
 * wait for them, and the message goes once they have arrived. [restored] are files of a waiting message taken back
 * with Edit; they return as chips, then [onRestored] runs. [edit] is your message taken back with Edit after Cancel:
 * its files show as chips, and while it is still the one to edit the box says so, with × to send a new message instead.
 * In an opened conversation thread [threadReply] is its first message: a message with no other [replyTo] replies to it,
 * so it joins the thread, and the box says [Rems.threadHint] meanwhile.
 */
@RequiresApi(29)
@OptIn(ExperimentalLayoutApi::class)
@Composable
internal fun RemComposer(client: LiveClient, home: RemHome?, draft: String, replyTo: RemReference? = null, onReplyTo: (RemReference?) -> Unit = {},
                         onShowReply: (String) -> Unit = {}, restored: List<String> = emptyList(), onRestored: () -> Unit = {},
                         recover: LiveClient.RemUnsent? = null, onRecoveryHandled: () -> Unit = {},
                         handoff: RemHandoff? = null, onHandoffTaken: () -> Unit = {}, edit: RemRich.Edit? = null,
                         onEdit: (RemRich.Edit?) -> Unit = {}, focusRequest: Int = 0, threadReply: RemReference? = null,
                         sender: RemSender = remember(client) { client.remSender() }, onDraft: (String) -> Unit) {
    // Kept files go only to a desktop that takes them; the notice shows only while sending would replace the message.
    val kept = edit?.files.orEmpty().takeIf { RemRich.editTaken(edit, home) }.orEmpty()
    // What the box says while sending would replace a message; once Rem has read an unread one meanwhile, Send waits.
    val editNotice = RemRich.editNotice(edit, home)
    val editing = edit?.takeIf { editNotice != null }
    var attachments by rememberSaveable { mutableStateOf(listOf<String>()) }
    LaunchedEffect(restored) {
        if (restored.isNotEmpty()) { attachments = (restored + attachments).distinct().take(AttachPlan.MAX_FILES); onRestored() }
    }
    var notice by remember { mutableStateOf<AttachNotice?>(null) }
    val context = LocalContext.current
    // Long text sent as a file, by attachment ID, so its chip previews it and can put it back in the message.
    // In memory only: it can be large, and the file itself is the copy that matters.
    val texts = remember { mutableStateMapOf<String, String>() }
    val latestDraft by rememberUpdatedState(draft)
    val setDraft by rememberUpdatedState(onDraft)
    val reader = remember(client) { ImportQueue<Picked> { picked, done ->
        val main = android.os.Handler(android.os.Looper.getMainLooper())
        // Done once the file is attached or refused; a camera photo or text file is deleted either way.
        val finish = { picked.photo?.delete(); done() }
        // Text that couldn't become a file goes back in the message, as much as fits, so it isn't lost.
        var gaveUp = false
        val keepText = { reason: String ->
            val text = picked.text
            if (text == null) notice = AttachNotice(reason)
            else {
                val joined = listOf(latestDraft.trimEnd(), text).filter { it.isNotEmpty() }.joinToString("\n\n")
                val back = LongText.edit(latestDraft, joined, canFile = false) as LongText.Edit.Keep
                setDraft(back.text)
                notice = AttachNotice("Couldn't send the text as a file. $reason" + if (back.cut > 0) " ${LongText.cutNote(back.cut, null)}" else "")
            }
        }
        // A safety net: the import itself gives up after 30 seconds, but a stopped connection answers neither way.
        val late = Runnable { gaveUp = true; keepText(AttachPlan.TOO_SLOW); finish() }
        main.postDelayed(late, 45_000)
        client.importRemFile(picked.uri, picked.name, onFailed = { reason -> main.removeCallbacks(late); if (!gaveUp || picked.text == null) { keepText(reason); finish() } }) { id ->
            main.removeCallbacks(late)
            // Text already put back in the message mustn't go a second time as a file.
            if (gaveUp && picked.text != null) { client.cancelFile(id); return@importRemFile }
            if (notice?.text == AttachPlan.TOO_SLOW) notice = null
            picked.text?.let { texts[id] = it }
            attachments = (attachments + id).distinct().take(AttachPlan.MAX_FILES); finish()
        }
    } }
    val room = AttachPlan.room(attachments.size + kept.size, reader.waiting.size)
    val focus = remember { FocusRequester() }
    // Each new [focusRequest] (Reply in an opened conversation thread) puts the cursor here.
    LaunchedEffect(focusRequest) { if (focusRequest > 0) runCatching { focus.requestFocus() } }
    // Words put here from elsewhere leave the cursor after them, ready for the question; typing keeps the cursor where it is.
    var field by remember { mutableStateOf(TextFieldValue(draft, TextRange(draft.length))) }
    if (field.text != draft) field = TextFieldValue(draft, TextRange(draft.length))
    // Files and words handed over by another screen join what is there; the text typed so far stays, and nothing is sent.
    val fileBlocked = LongText.blocked(client.connected, home?.filesThread != null, room)
    /** Sends [text] as a file with this message. False when the phone couldn't write it, so the words stay where they are. */
    fun attachText(text: String, kind: LongText.Kind): Boolean {
        val picked = pickedText(context, text, kind) ?: run { notice = AttachNotice(LongText.FILE_FAILED); return false }
        notice = null
        reader.add(listOf(picked))
        return true
    }
    // "@" in the box suggests Rems by name; a tap, or Enter on the keyboard, completes the first.
    val mention = home?.takeIf { it.severalRems }?.let { Rems.mentionAt(field.text, field.selection.start) }
    val mentionMatches = mention?.let { Rems.matches(home?.rems.orEmpty(), it.query) }.orEmpty()
    fun complete(person: RemPerson) {
        val at = mention ?: return
        val (text, caret) = Rems.complete(field.text, at, person.name)
        field = TextFieldValue(text, TextRange(caret)); onDraft(text)
    }
    /** A paste, a keyboard's dictation or typing. A long addition goes as a file; otherwise the box stops at Rem's limit and says so. */
    fun typed(value: TextFieldValue) {
        val caret = field.selection.start
        if (mentionMatches.isNotEmpty() && value.text == field.text.substring(0, caret) + "\n" + field.text.substring(caret)) {
            complete(mentionMatches.first()); return
        }
        // Only text you change counts as typing; focus and cursor moves leave it as it was.
        client.remTyped(field.text, value.text)
        val edit = LongText.edit(field.text, value.text, canFile = fileBlocked == null)
        if (edit is LongText.Edit.ToFile && attachText(edit.file, LongText.Kind.PASTED)) {
            field = TextFieldValue(edit.text, TextRange(edit.cursor)); onDraft(edit.text); return
        }
        val keep = edit as? LongText.Edit.Keep ?: LongText.edit(field.text, value.text, canFile = false) as LongText.Edit.Keep
        field = if (keep.cursor == null) value else TextFieldValue(keep.text, TextRange(keep.cursor))
        onDraft(keep.text)
        if (keep.cut > 0) notice = AttachNotice(LongText.cutNote(keep.cut, fileBlocked))
    }
    LaunchedEffect(handoff?.id) {
        val incoming = handoff ?: return@LaunchedEffect
        val words = incoming.text.trim()
        // Long words from another screen go as a file, as a paste does.
        if (words.isNotEmpty() && !(LongText.asFile(words) && fileBlocked == null && attachText(words.take(LongText.MAX_CHARS), LongText.Kind.PASTED))) {
            val joined = listOf(latestDraft.trimEnd(), words).filter { it.isNotEmpty() }.joinToString("\n\n").plus("\n\n")
            val keep = LongText.edit(latestDraft, joined, canFile = false) as LongText.Edit.Keep
            onDraft(keep.text)
            if (keep.cut > 0) notice = AttachNotice(LongText.cutNote(keep.cut, fileBlocked))
        }
        val (fitted, note) = AttachPlan.fit(incoming.files, AttachPlan.room(attachments.size + kept.size, reader.waiting.size))
        (incoming.files - fitted.toSet()).forEach { it.photo?.delete() }
        if (note != null) notice = AttachNotice(note)
        reader.add(fitted)
        onHandoffTaken()
        runCatching { focus.requestFocus() }
    }
    val replying = home?.turnState == "replying" || "rem.home" in client.desktopBusy
    // Check the entire box when Edit arrives, including files on their way from another screen.
    val occupied = RemSend.hasDraft(draft, attachments,
        reader.waiting.isNotEmpty() || restored.isNotEmpty() || handoff != null, replyTo, edit)
    fun restore(message: LiveClient.RemHeld) {
        onDraft(message.text)
        attachments = message.fileIds
        onReplyTo(message.replyTo?.takeUnless { it == threadReply })
        onEdit(message.edit)
    }
    LaunchedEffect(recover) {
        val unsent = recover ?: return@LaunchedEffect
        onRecoveryHandled()
        val id = unsent.message.id
        if (client.remUnsent[id] !== unsent) return@LaunchedEffect
        val recovered = RemSend.forEdit(unsent, occupied, client.files, home?.filesThread)
        if (recovered == null) {
            notice = AttachNotice("Send or clear your draft, then tap Edit again on the message that didn't send.")
            return@LaunchedEffect
        }
        notice = if (recovered.fileIds == unsent.message.fileIds) null else AttachNotice("Some files are unavailable. Attach them again before sending.")
        restore(recovered)
        client.dismissRemUnsent(id)
    }
    // A queue failure can arrive before the box has redrawn after Send. Check the new draft after that redraw.
    var notQueued by remember { mutableStateOf<LiveClient.RemHeld?>(null) }
    LaunchedEffect(notQueued) {
        val message = notQueued ?: return@LaunchedEffect
        notQueued = null
        if (occupied || recover != null) {
            client.keepRemUnsent(message, "Couldn't queue this message.")
            notice = AttachNotice("Send or clear your draft, then tap Edit in Rem's chat to recover the other message.")
        } else {
            restore(message)
        }
    }
    val canAttach = home?.filesThread != null && client.connected && room > 0
    // Files still uploading don't hold up Send; one that stopped has to be removed or attached again first.
    val ready = attachments.all { id -> client.files.any { it.id == id && it.state in setOf("offered", "receiving", "available") } }
    val held = client.remHeld != null
    // Files of messages sent but not yet queued on this phone: they left the box, and may come back if it fails.
    var sending by remember { mutableStateOf(listOf<String>()) }
    // Forget text whose file left the message, except a waiting or sending message's, which can come back.
    LaunchedEffect(attachments, client.remHeld, sending) { texts.keys.retainAll((attachments + sending + client.remHeld?.fileIds.orEmpty()).toSet()) }
    Surface(color = MaterialTheme.colorScheme.surface, shadowElevation = 2.dp) {
        Column(Modifier.fillMaxWidth().padding(horizontal = 8.dp, vertical = 8.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            if (editing != null) Row(Modifier.fillMaxWidth().padding(start = 8.dp).testTag("remEditing").semantics { liveRegion = LiveRegionMode.Polite },
                verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                Icon(ThreadIcons.Edit, null, Modifier.size(14.dp), tint = MaterialTheme.colorScheme.onSurfaceVariant)
                Text(editNotice?.text.orEmpty(), Modifier.weight(1f),
                    style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                // Keeps the words, files and quote, and sends them as a new message.
                IconButton(onClick = { onEdit(editing.without(stopEditing = true)) }, Modifier.size(48.dp).testTag("remStopEditing")) {
                    Icon(ThreadIcons.Close, "Stop editing: send this as a new message instead", Modifier.size(16.dp))
                }
            }
            replyTo?.let { target -> Box(Modifier.padding(start = 8.dp)) {
                ReplyQuote(target, composing = true, onShow = { onShowReply(target.id) }, onCancel = { onReplyTo(null) })
            } }
            if (attachments.isNotEmpty() || kept.isNotEmpty()) FlowRow(Modifier.padding(start = 8.dp), horizontalArrangement = Arrangement.spacedBy(6.dp),
                verticalArrangement = Arrangement.spacedBy(6.dp)) {
                // The edited message's own files, as the desktop keeps them.
                kept.forEach { file -> AttachmentTile(file.id, file.name, file.size, onRemove = { onEdit(edit?.without(file)) }, messageId = edit?.id) }
                attachments.forEach { id ->
                    val file = client.files.firstOrNull { it.id == id }
                    // Removing an unfinished file stops its upload, so it doesn't hold up the next one.
                    AttachmentTile(id, file?.name ?: "Attachment", file?.size ?: 0, onRemove = {
                        attachments = attachments - id
                        if (file?.direction == "upload" && file.state in setOf("offered", "receiving")) client.cancelFile(id)
                    })
                }
            }
            LongTextFiles(attachments.mapNotNull { id -> texts[id]?.let { id to it } }, draft, onPutBack = { id, text ->
                LongText.putBack(draft, text)?.let { joined ->
                    attachments = attachments - id; texts.remove(id)
                    client.files.firstOrNull { it.id == id }?.let { file -> if (file.direction == "upload" && file.state in setOf("offered", "receiving")) client.cancelFile(id) }
                    onDraft(joined); runCatching { focus.requestFocus() }
                }
            })
            if (reader.waiting.isNotEmpty()) Row(Modifier.padding(start = 8.dp), verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                CircularProgressIndicator(Modifier.size(14.dp), strokeWidth = 2.dp)
                Text(reader.waiting.size.let { if (it == 1) (if (reader.waiting[0].text != null) "Attaching the text as a file…" else "Reading 1 file…") else "Reading $it files…" }, style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            RemMentionList(mentionMatches, ::complete)
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.Bottom, horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                AttachButton(canAttach, room, onPicked = { reader.add(it) }, onNotice = { notice = it })
                // Replying to the thread itself, not one of its messages, the box says so, as on the desktop.
                val inThread = threadReply != null && replyTo == null
                val several = home?.severalRems == true
                OutlinedTextField(field, ::typed, Modifier.weight(1f).focusRequester(focus).testTag("remComposer")
                    .semantics { contentDescription = if (inThread) Rems.THREAD_HINT else "Message Rem" },
                    placeholder = { Text(RemSend.placeholder(client.connected, held, replying, attachments.isNotEmpty() || kept.isNotEmpty(),
                        several, idle = if (inThread) Rems.threadHint(several) else Rems.hint(several)), maxLines = 1, overflow = TextOverflow.Ellipsis) },
                    shape = MaterialTheme.shapes.large, maxLines = 4, textStyle = MaterialTheme.typography.bodyLarge)
                FilledIconButton(onClick = {
                    val words = draft
                    val sent = attachments
                    val linked = replyTo
                    val target = linked ?: threadReply
                    val edited = edit
                    // An edit replaces the message only while it is still the one to edit; otherwise it goes as a new message.
                    val outgoing = if (edited != null && edited != editing) edited.without(stopEditing = true) else edited
                    // The box empties at once, as on the desktop, so the next message can be typed and sent while Rem
                    // replies or this one is still on its way; the messages go in the order sent.
                    onDraft(""); attachments = emptyList(); if (linked != null) onReplyTo(null); if (edited != null) onEdit(null); notice = null
                    sending = sending + sent
                    sender.send(words, sent, target, outgoing,
                        onCommitted = { sending = sending - sent.toSet() },
                        onFailed = {
                            sending = sending - sent.toSet()
                            notQueued = LiveClient.RemHeld(words, sent, target, edited)
                        })
                }, enabled = RemSend.canSend(held, ready, reader.waiting.isNotEmpty(), editNotice?.canSend != false,
                    draft.isNotBlank() || attachments.isNotEmpty() || kept.isNotEmpty()),
                    shape = MaterialTheme.shapes.medium, modifier = Modifier.size(48.dp).semantics { contentDescription = "Send" }) {
                    Icon(ThreadIcons.Send, null, Modifier.size(20.dp))
                }
            }
            LongTextCounter(draft.length, fileBlocked, onToFile = { if (draft.isNotBlank() && attachText(draft.trim(), LongText.Kind.MESSAGE)) onDraft("") })
            notice?.let { shown -> Row(Modifier.fillMaxWidth().padding(start = 8.dp).semantics { liveRegion = LiveRegionMode.Polite },
                verticalAlignment = Alignment.CenterVertically) {
                Text(shown.text, Modifier.weight(1f).testTag("remAttachNotice"), style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant)
                if (shown.settings) TextButton(onClick = { openAppSettings(context) }) { Text("Settings") }
                IconButton(onClick = { notice = null }, Modifier.size(48.dp)) { Icon(ThreadIcons.Close, "Dismiss", Modifier.size(16.dp)) }
            } }
            if (home != null && home.filesThread == null) Text("Update Raticode on your computer to attach files here.",
                Modifier.padding(start = 8.dp), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant, fontSize = 11.sp)
        }
    }
}

/** Marks a search result's message for a moment, so the eye finds it after the jump. */
@Composable
private fun FoundMark(marked: Boolean, content: @Composable () -> Unit) {
    val tint by androidx.compose.animation.animateColorAsState(
        if (marked) MaterialTheme.colorScheme.primary.copy(alpha = .14f) else Color.Transparent,
        androidx.compose.animation.core.tween(if (marked) 150 else 900), label = "found")
    Box(Modifier.fillMaxWidth().background(tint, RoundedCornerShape(12.dp)).then(if (marked) Modifier.testTag("remFound") else Modifier)) { content() }
}

/**
 * Above the oldest message: how many earlier ones the desktop has. A desktop that pages back offers them a page at a
 * time; an older one, or no connection, just says they are on the desktop.
 */
@RequiresApi(29)
@Composable
private fun RemEarlierRow(client: LiveClient, home: RemHome) {
    val earlier = client.remEarlierCount ?: home.earlier
    val muted = LocalRemColors.current.muted
    Column(Modifier.fillMaxWidth().padding(vertical = 4.dp), horizontalAlignment = Alignment.CenterHorizontally) {
        if (earlier > 0) {
            if (home.search && client.connected && client.desktopControl) TextButton(onClick = { client.loadEarlierRem() }, enabled = !client.remHistoryBusy,
                modifier = Modifier.testTag("remEarlier")) {
                Text(if (client.remHistoryBusy) "Loading earlier messages…" else if (earlier == 1) "Show 1 earlier message" else "Show earlier messages (%,d)".format(earlier))
            }
            else Text(if (earlier == 1) "1 earlier message is on your desktop." else "%,d earlier messages are on your desktop.".format(earlier),
                Modifier.padding(vertical = 8.dp), style = MaterialTheme.typography.labelSmall, color = muted, textAlign = TextAlign.Center)
        }
        if (client.remHistoryError.isNotBlank()) Text(client.remHistoryError, Modifier.padding(bottom = 4.dp).semantics { liveRegion = LiveRegionMode.Polite },
            style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.error, textAlign = TextAlign.Center)
    }
}
