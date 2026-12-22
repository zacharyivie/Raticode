package dev.raticode.mobile.ui

import android.content.ClipData
import android.content.ClipboardManager
import androidx.annotation.RequiresApi
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import dev.raticode.mobile.live.*
import kotlinx.coroutines.launch
import org.json.JSONObject
import java.time.Instant
import java.time.LocalDate
import java.time.OffsetDateTime
import java.time.ZoneId
import java.time.ZoneOffset
import java.time.format.DateTimeFormatter
import java.time.format.FormatStyle
import java.util.Locale

/*
 * What Rem remembers, on the phone: the same list, modes and changes as the desktop's
 * memory panel (RemMemoryPanel.jsx). The desktop stores the memories and applies every change.
 */

private val MODES = listOf(
    Triple("on", "On", "Rem uses what it remembers and saves new facts and preferences you state."),
    Triple("paused", "Paused", "Rem uses what it remembers but saves nothing new. Asking it to correct or forget something still works."),
    Triple("off", "Off", "Rem neither uses nor saves memories. Nothing here is deleted."),
)

/** Older computers omit their zone. Keep showing phone time for those lists and notes. */
internal fun endDay(until: String, zone: ZoneId? = null, today: LocalDate = LocalDate.now(zone ?: ZoneId.systemDefault())): String {
    val day = endLocalDay(until, zone ?: ZoneId.systemDefault()) ?: return until.take(10)
    val format = DateTimeFormatter.ofPattern(if (day.year == today.year) "MMM d" else "MMM d, yyyy", Locale.getDefault())
    return day.format(format) + if (zone == null) "" else " (${zone.id})"
}

/** The local day a memory ends, or null. Years past 9999 are refused: the date picker's milliseconds would overflow. */
internal fun endLocalDay(until: String, zone: ZoneId = ZoneId.systemDefault()): LocalDate? =
    runCatching { OffsetDateTime.parse(until).atZoneSameInstant(zone).toLocalDate().takeIf { it.year in 1970..9999 } }.getOrNull()

/** What Forget asks, as on the desktop: the memory quoted up to 200 characters, and what forgetting it erases. */
internal fun forgetMemoryText(text: String): String =
    "“${if (text.length > 200) text.take(200) + "…" else text}”\n\nRem stops using this and it is erased, including from the notes " +
        "under the replies that saved it. The conversations it came from stay. This can't be undone."

/** The lines a reply's memory note shows, as on the desktop. */
internal fun memoryNoteLines(note: RemMemoryNote): List<String> {
    fun quoted(entry: RemMemoryEntry) = if (entry.removed) "a memory you later forgot" else "“${entry.text}”"
    fun outcome(entry: RemMemoryEntry, action: String) = when {
        note.undoResult == null -> quoted(entry)
        entry.skipped == "forgotten" || entry.removed -> "Already forgotten"
        entry.skipped == "edited" -> "Kept later edit to ${quoted(entry)}"
        entry.skipped == "unverified" -> "Kept ${quoted(entry)} because Rem can’t verify later edits."
        else -> "$action ${quoted(entry)}"
    }
    return note.saved.map {
        when {
            note.undone -> outcome(it, "Removed")
            it.until.isNotBlank() && !it.removed -> "Saved to memory until ${endDay(it.until, note.timezone)}: ${quoted(it)}"
            else -> "Saved to memory: ${quoted(it)}"
        }
    } +
        note.updated.map { if (note.undone) outcome(it, "Undid update to") else "Updated memory: ${quoted(it)}" } +
        note.forgotten.map { if (note.undone) outcome(it, "Restored") else "Forgot: ${quoted(it)}" } +
        listOfNotNull(when {
            note.refused == 1 -> "Didn’t save 1 item that looked like a password, key or token."
            note.refused > 1 -> "Didn’t save ${note.refused} items that looked like passwords, keys or tokens."
            else -> null
        })
}

/** Under a reply: what it saved, changed or forgot, with Undo. */
@RequiresApi(29)
@Composable
internal fun RemMemoryNoteView(client: LiveClient, message: RemMessage) {
    val busy = "rem.memories" in client.desktopBusy || !client.connected || !client.desktopControl
    RemMemoryNoteContent(message, busy, client::desktopAction)
}

/** The memory note itself; Undo reaches [send] as the desktop action and the params the desktop receives. */
@Composable
internal fun RemMemoryNoteContent(message: RemMessage, busy: Boolean, send: (op: String, params: JSONObject) -> Unit) {
    val note = message.memory ?: return
    Row(Modifier.fillMaxWidth().testTag("remMemoryNote")
        .border(1.dp, MaterialTheme.colorScheme.outlineVariant, RoundedCornerShape(8.dp))
        .padding(horizontal = 10.dp, vertical = 6.dp), verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        Column(Modifier.weight(1f)) {
            if (note.undone) {
                val status = when (note.undoResult) {
                    "complete" -> "Undone"
                    "none" -> "Nothing undone"
                    "partial" -> "Partly undone"
                    else -> "Undo result unavailable"
                }
                Text(status, style = MaterialTheme.typography.labelMedium)
            }
            memoryNoteLines(note).forEach {
                Text(it, style = MaterialTheme.typography.bodySmall, color = LocalRemColors.current.muted)
            }
        }
        if (note.undoable) TextButton(onClick = { send("rem.memory.undo", JSONObject().put("message_id", message.id)) },
            enabled = !busy, modifier = Modifier.testTag("remMemoryUndo").semantics { contentDescription = "Undo this memory change" }) { Text("Undo") }
    }
}

@RequiresApi(29)
@Composable
internal fun RemMemoryScreen(client: LiveClient, onBack: () -> Unit) {
    val view = client.desktopViews["rem.memories"] as? RemMemories
    // A cached list from before the upgrade has no revisions. Wait for a live list in that case.
    val legacyCopy = "rem.memories" in client.savedViewAt && view?.memories?.any { it.revision == 0L } == true
    val busy = legacyCopy || "rem.memories" in client.desktopBusy || !client.connected || !client.desktopControl
    RemMemoryPages(view, busy, onBack, client::memoryPage) { loaded, loading ->
        DesktopGate(client, "rem.memories", "Loading what Rem remembers…") {
            if (loaded != null) RemMemoryContent(loaded, busy || loading, client.desktopErrors["rem.memories"],
                client.lastMemoryEdit, client::memoryAction)
        }
    }
}

/** A new first page invalidates the old cursor and all the rows fetched through it. */
@Composable
internal fun RemMemoryPages(first: RemMemories?, busy: Boolean, onBack: () -> Unit,
                            page: suspend (String) -> RemMemories?,
                            content: @Composable (RemMemories?, Boolean) -> Unit) {
    val clipboard = LocalContext.current.getSystemService(ClipboardManager::class.java)
    val scope = rememberCoroutineScope()
    val latest by rememberUpdatedState(first)
    var loaded by remember(first) { mutableStateOf(first) }
    var loading by remember { mutableStateOf(false) }
    var problem by remember { mutableStateOf<String?>(null) }
    val view = loaded
    val more = view?.nextCursor != null && view.total != null

    fun load(copyAll: Boolean) {
        var rows = view ?: return
        if (loading) return
        loading = true
        problem = null
        scope.launch {
            try {
                while (!rows.complete) {
                    val next = rows.nextCursor?.let { page(it) }?.let { rows.append(it) }
                    if (next == null || latest != first) {
                        problem = if (copyAll) "Couldn't load all memories. Nothing was copied. Try again."
                            else "Couldn't load more memories. Try again."
                        return@launch
                    }
                    rows = next
                    loaded = rows
                    if (!copyAll) return@launch
                }
                if (copyAll) {
                    val text = rows.memories.joinToString("\n") { "- ${it.text}" }
                    try {
                        checkNotNull(clipboard).setPrimaryClip(ClipData.newPlainText("What Rem remembers", text))
                    } catch (_: Exception) {
                        problem = "Android couldn't copy the full list."
                    }
                }
            } finally {
                loading = false
            }
        }
    }

    val subtitle = when {
        view == null || more -> ""
        view.complete -> "${view.memories.size} saved"
        else -> "${view.memories.size} loaded"
    }
    Header("What Rem remembers", subtitle, onBack) {
        TextButton(onClick = { load(true) }, enabled = !loading && view != null && view.memories.isNotEmpty() &&
            (view.complete || more && !busy)) { Text("Copy all") }
    }
    if (more && view != null) {
        Row(Modifier.fillMaxWidth().padding(start = 16.dp, end = 8.dp), verticalAlignment = Alignment.CenterVertically) {
            Text("${view.memories.size} of ${view.total} loaded",
                Modifier.weight(1f).semantics { liveRegion = LiveRegionMode.Polite },
                style = MaterialTheme.typography.bodyMedium)
            TextButton(onClick = { load(false) }, enabled = !busy && !loading) {
                Text(if (loading) "Loading…" else "Load more")
            }
        }
    } else if (view != null && !view.complete) {
        Note("There may be more memories. Update Raticode on your computer to see and copy them all.",
            Modifier.padding(horizontal = 16.dp, vertical = 8.dp))
    }
    problem?.let {
        Text(it, Modifier.padding(horizontal = 16.dp, vertical = 8.dp).semantics { liveRegion = LiveRegionMode.Polite },
            style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.error)
    }
    content(view, loading)
}

// Revision zero means the listing came from a desktop that predates revisions.
private fun memoryParams(id: String, revision: Long) = JSONObject().put("memory_id", id).apply {
    if (revision > 0) put("expected_revision", revision)
}

private fun RemMemory.endLabel(zone: ZoneId?): String =
    if (until.isBlank()) "No end date" else (if (ended) "Ended " else "Until ") + endDay(until, zone)

@Composable
private fun LatestMemory(memory: RemMemory, zone: ZoneId?) {
    Column(Modifier.semantics { liveRegion = LiveRegionMode.Polite }, verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Text("This memory changed elsewhere.", style = MaterialTheme.typography.titleSmall, color = MaterialTheme.colorScheme.primary)
        Text("Latest saved memory", style = MaterialTheme.typography.labelMedium)
        Text(memory.text, style = MaterialTheme.typography.bodyMedium)
        Text("${memory.project.ifBlank { "Every project" }} · ${memory.endLabel(zone)}", style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant)
    }
}

/**
 * The loaded memories: the modes, the list with its edit row, the end-date dialog and the add field. Every change
 * reaches [send] as the desktop action and the params the desktop receives. It returns the request ID.
 */
@Composable
internal fun RemMemoryContent(view: RemMemories, busy: Boolean, error: String?, lastMemoryEdit: String,
                              send: (op: String, params: JSONObject) -> String) {
    var editing by rememberSaveable { mutableStateOf<String?>(null) }
    // The memory whose end date is being picked.
    var ending by rememberSaveable { mutableStateOf<String?>(null) }
    // The memory whose Forget is waiting for the dialog's answer.
    var forgetting by rememberSaveable { mutableStateOf<String?>(null) }
    // A refresh can replace a row while its editor or a dialog is open.
    var dialogRevision by rememberSaveable { mutableLongStateOf(0L) }
    var dialogText by rememberSaveable { mutableStateOf("") }
    var dialogUntil by rememberSaveable { mutableStateOf("") }
    var editRevision by rememberSaveable { mutableLongStateOf(0L) }
    var editRequest by rememberSaveable { mutableStateOf<String?>(null) }
    var endRequest by rememberSaveable { mutableStateOf<String?>(null) }
    var checkedId by rememberSaveable { mutableStateOf<String?>(null) }
    var checkedRevision by rememberSaveable { mutableLongStateOf(0L) }
    // null for Forget, empty for Keep, otherwise the picked day.
    var pickedDay by rememberSaveable { mutableStateOf<String?>(null) }
    var editText by rememberSaveable { mutableStateOf("") }
    var draft by rememberSaveable { mutableStateOf("") }
    fun changeEnd(id: String, revision: Long, day: String?) {
        checkedId = id
        checkedRevision = revision
        pickedDay = day.orEmpty()
        endRequest = send("rem.memory.edit", memoryParams(id, revision).put("until", day ?: JSONObject.NULL))
    }
    val current = view.memories.firstOrNull { it.id == editing }
    // A tap alone doesn't mean the computer saved the draft. Keep it through errors and refreshes.
    val editSaved = editRequest == lastMemoryEdit && (current?.text == editText.trim() || current == null && !view.complete)
    LaunchedEffect(editSaved, busy) {
        if (!busy && editSaved) {
            editing = null
            editRequest = null
        }
    }
    val checked = view.memories.firstOrNull { it.id == checkedId }
    // Only the reply to this request can confirm a save.
    val endSaved = endRequest == lastMemoryEdit
    LaunchedEffect(endSaved, checked, busy, error) {
        if (endSaved || (!busy && error == null && checked == null && view.complete)) {
            checkedId = null
            endRequest = null
            pickedDay = null
        }
    }
    LazyColumn(Modifier.fillMaxSize().testTag("remMemories"), contentPadding = PaddingValues(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        item {
            Note("Rem saves facts and preferences you state so it doesn’t have to ask again, and you can ask it in chat to change or forget one. " +
                "A memory with an end date stops going to Rem after that day and stays here, dimmed, until you keep or forget it. " +
                "Each message sends these to the chat model’s provider, so Rem never keeps passwords, keys or tokens.")
        }
        item {
            Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                Row(Modifier.semantics { contentDescription = "Memory" }, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    MODES.forEach { (value, label, _) ->
                        FilterChip(view.mode == value, onClick = { if (view.mode != value) send("rem.memory.mode", JSONObject().put("mode", value)) },
                            label = { Text(label) }, enabled = !busy, modifier = Modifier.testTag("remMemoryMode-$value"))
                    }
                }
                MODES.firstOrNull { it.first == view.mode }?.let {
                    Text(it.third, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
            }
        }
        if (error != null) item {
            Text(error, Modifier.semantics { liveRegion = LiveRegionMode.Polite }, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error)
        }
        if (editing != null && current == null) item {
            Text(if (view.complete) "This memory is no longer saved. You can copy your draft."
                else "This memory isn't loaded. Load more to find it or copy your draft.")
            OutlinedTextField(editText, {}, Modifier.fillMaxWidth().testTag("remMemoryEditText"), readOnly = true, label = { Text("Your draft") })
            TextButton(onClick = { editing = null }) { Text("Cancel") }
        }
        if (view.memories.isEmpty()) item { Note("Rem hasn’t saved anything yet.") }
        items(view.memories, key = { it.id }) { memory ->
            Surface(shape = MaterialTheme.shapes.medium, color = MaterialTheme.colorScheme.surface, modifier = Modifier.fillMaxWidth()) {
                Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    if (editing == memory.id) {
                        val conflict = editRequest != null && !editSaved && memory.revision != editRevision
                        if (conflict) LatestMemory(memory, view.timezone)
                        OutlinedTextField(editText, { if (it.length <= 2000) editText = it }, Modifier.fillMaxWidth().testTag("remMemoryEditText"),
                            readOnly = busy, label = { Text(if (conflict) "Your draft" else "Memory text") })
                        Row {
                            TextButton(onClick = {
                                val expected = if (conflict) memory.revision else editRevision
                                editRequest = send("rem.memory.edit", memoryParams(memory.id, expected).put("text", editText.trim()))
                            }, enabled = !busy && editText.isNotBlank(), modifier = Modifier.testTag("remMemorySave")) {
                                Text(if (conflict) "Save draft" else "Save")
                            }
                            TextButton(onClick = { editing = null }, Modifier.testTag("remMemoryCancel")) { Text("Cancel") }
                        }
                    } else {
                        val changed = !endSaved && memory.id == checkedId && memory.revision != checkedRevision
                        if (changed) {
                            Text("This memory changed elsewhere. Review it before trying again.",
                                Modifier.semantics { liveRegion = LiveRegionMode.Polite },
                                style = MaterialTheme.typography.titleSmall, color = MaterialTheme.colorScheme.primary)
                        }
                        val dim = Modifier.alpha(if (memory.ended) 0.55f else 1f)
                        if (memory.until.isNotBlank()) {
                            // When Rem stops using this memory; an ended one is kept but no longer sent.
                            val label = memory.endLabel(view.timezone)
                            Text(label, Modifier
                                .border(1.dp, MaterialTheme.colorScheme.outlineVariant, RoundedCornerShape(50))
                                .padding(horizontal = 8.dp, vertical = 1.dp)
                                .semantics { contentDescription = if (memory.ended) "$label, Rem no longer uses this" else "Rem uses this ${label.replaceFirstChar { it.lowercase() }}" }
                                .testTag("remMemoryEnd"),
                                style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                        }
                        if (memory.project.isNotBlank()) {
                            // The project this memory belongs to; Rem uses it only for work there.
                            Text(memory.project, Modifier
                                .border(1.dp, MaterialTheme.colorScheme.outlineVariant, RoundedCornerShape(50))
                                .padding(horizontal = 8.dp, vertical = 1.dp)
                                .semantics { contentDescription = "Project: ${memory.project}" }
                                .testTag("remMemoryProject"),
                                style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1,
                                overflow = TextOverflow.Ellipsis)
                        }
                        Text(memory.text, dim, style = MaterialTheme.typography.bodyMedium)
                        Text(modifier = dim, text = listOf(whenText(memory.createdAt, past = true), if (memory.addedByUser) "added by you" else "",
                            if (memory.editedAt.isNotBlank()) "edited" else "").filter { it.isNotBlank() }.joinToString(" · "),
                            style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                        if (changed && pickedDay != null) {
                            Row {
                                TextButton(onClick = { changeEnd(memory.id, memory.revision, pickedDay?.ifEmpty { null }) }, enabled = !busy) {
                                    Text(if (pickedDay.isNullOrEmpty()) "Remove end date" else "Use $pickedDay")
                                }
                                TextButton(onClick = { checkedId = null }) { Text("Cancel") }
                            }
                        }
                        Row {
                            if (memory.ended) {
                                TextButton(onClick = { changeEnd(memory.id, memory.revision, null) },
                                    enabled = !busy, modifier = Modifier.testTag("remMemoryKeep-${memory.id}").semantics { contentDescription = "Keep: remove the end date so Rem uses this again" }) { Text("Keep") }
                            } else {
                                TextButton(onClick = { editing = memory.id; editText = memory.text; editRevision = memory.revision; editRequest = null }, enabled = !busy,
                                    modifier = Modifier.testTag("remMemoryEdit-${memory.id}")) { Text("Edit") }
                                TextButton(onClick = { ending = memory.id; dialogRevision = memory.revision; dialogUntil = memory.until }, enabled = !busy,
                                    modifier = Modifier.testTag("remMemoryEndDate-${memory.id}")) { Text("Set an end date") }
                            }
                            TextButton(onClick = { forgetting = memory.id; dialogRevision = memory.revision; dialogText = memory.text }, enabled = !busy,
                                modifier = Modifier.testTag("remMemoryForget-${memory.id}"),
                                colors = ButtonDefaults.textButtonColors(contentColor = MaterialTheme.colorScheme.error)) { Text("Forget") }
                        }
                    }
                }
            }
        }
        item {
            Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                OutlinedTextField(draft, { if (it.length <= 2000) draft = it }, Modifier.fillMaxWidth().testTag("remMemoryDraft"),
                    label = { Text("Add something for Rem to remember") })
                Button(onClick = { send("rem.memory.add", JSONObject().put("text", draft.trim())); draft = "" },
                    enabled = !busy && draft.isNotBlank(), modifier = Modifier.testTag("remMemoryAdd")) { Text("Add") }
            }
        }
    }
    // Outside the list, so the dialog stays open while the list scrolls under it.
    view.memories.firstOrNull { it.id == ending }?.let { memory ->
        // A live refresh can supply the zone missing from a cached list. Reset Material's
        // remembered selection and displayed month together with the original day.
        key(dialogUntil, view.timezone) {
            MemoryEndPicker(dialogUntil, view.timezone, onDismiss = { ending = null }) { day ->
                changeEnd(memory.id, dialogRevision, day)
                ending = null
            }
        }
    }
    view.memories.firstOrNull { it.id == forgetting }?.let { memory ->
        ForgetMemoryDialog(dialogText, onDismiss = { forgetting = null; dialogText = "" }) {
            checkedId = memory.id
            checkedRevision = dialogRevision
            endRequest = null
            pickedDay = null
            send("rem.memory.forget", memoryParams(memory.id, dialogRevision))
            forgetting = null
            dialogText = ""
        }
    }
}

/** Asks before the quoted memory is erased; only the red Forget calls [onForget]. Keep as is leaves it. */
@Composable
private fun ForgetMemoryDialog(text: String, onDismiss: () -> Unit, onForget: () -> Unit) {
    AlertDialog(onDismissRequest = onDismiss, title = { Text("Forget this memory?") },
        text = { Text(forgetMemoryText(text), Modifier.testTag("remMemoryForgetText")) },
        confirmButton = {
            TextButton(onClick = onForget, colors = ButtonDefaults.textButtonColors(contentColor = MaterialTheme.colorScheme.error),
                modifier = Modifier.testTag("remMemoryForgetConfirm")) { Text("Forget") }
        },
        dismissButton = { TextButton(onClick = onDismiss, Modifier.testTag("remMemoryForgetKeep")) { Text("Keep as is") } })
}

// Material represents calendar days as UTC midnights, regardless of the zone the day belongs to.
private fun LocalDate.pickerMillis() = atStartOfDay(ZoneOffset.UTC).toInstant().toEpochMilli()

@OptIn(ExperimentalMaterial3Api::class)
internal class MemoryEndDates(until: String, zone: ZoneId, now: Instant = Instant.now()) : SelectableDates {
    val today = now.atZone(zone).toLocalDate()
    val todayMillis = today.pickerMillis()
    val phoneTodayMillis = now.atZone(ZoneId.systemDefault()).toLocalDate().pickerMillis()
    val initialMillis = endLocalDay(until, zone)?.pickerMillis()

    override fun isSelectableDate(utcTimeMillis: Long) = utcTimeMillis >= todayMillis
}

// Material prefixes the phone's date with "Today" in the spoken label, even without the ring.
@OptIn(ExperimentalMaterial3Api::class)
private fun MemoryEndDates.formatter(): DatePickerFormatter {
    val standard = DatePickerDefaults.dateFormatter()
    if (phoneTodayMillis == todayMillis) return standard
    return object : DatePickerFormatter by standard {
        override fun formatDate(dateMillis: Long?, locale: Locale, forContentDescription: Boolean): String? {
            val date = standard.formatDate(dateMillis, locale, forContentDescription) ?: return null
            if (!forContentDescription) return date
            return when (dateMillis) {
                todayMillis -> "Today on the computer, $date"
                phoneTodayMillis -> "on the phone only, $date"
                else -> date
            }
        }
    }
}

/** Picks the last day Rem uses the memory. A new day travels as YYYY-MM-DD, null removes the end. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun MemoryEndPicker(until: String, zone: ZoneId?, onDismiss: () -> Unit, onPick: (String?) -> Unit) {
    val dates = remember { MemoryEndDates(until, zone ?: ZoneId.systemDefault()) }
    val state = rememberDatePickerState(
        initialSelectedDateMillis = dates.initialMillis,
        initialDisplayedMonthMillis = dates.initialMillis ?: dates.todayMillis,
        yearRange = dates.today.year..dates.today.year + 10,
        selectableDates = dates)
    DatePickerDialog(onDismissRequest = onDismiss,
        confirmButton = {
            val selected = state.selectedDateMillis
            TextButton(enabled = selected != null && dates.isSelectableDate(selected), onClick = {
                // A saved instant can be partway through the day. Resending its date would move it to 23:59:59.
                if (selected == dates.initialMillis) onDismiss()
                else if (selected != null) onPick(Instant.ofEpochMilli(selected).atZone(ZoneOffset.UTC).toLocalDate().toString())
            }) { Text("Save") }
        },
        dismissButton = {
            Row {
                if (until.isNotBlank()) TextButton(onClick = { onPick(null) }) { Text("No end date") }
                TextButton(onClick = onDismiss) { Text("Cancel") }
            }
        }) {
        val colors = DatePickerDefaults.colors()
        val calendarColors = if (dates.todayMillis == dates.phoneTodayMillis) colors else colors.copy(
            todayDateBorderColor = Color.Transparent, todayContentColor = colors.dayContentColor,
            currentYearContentColor = colors.yearContentColor)
        DatePicker(state, Modifier.testTag("remMemoryEndPicker"), colors = calendarColors,
            dateFormatter = remember(dates) { dates.formatter() }, title = {
            Column(Modifier.padding(start = 24.dp, end = 16.dp, top = 12.dp)) {
                Text("Rem uses this through")
                Text(if (zone == null) "Phone time" else "Computer time · ${zone.id}",
                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                Text("Today is ${dates.today.format(DateTimeFormatter.ofLocalizedDate(FormatStyle.MEDIUM))}",
                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
        })
    }
}
