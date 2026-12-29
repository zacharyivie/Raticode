package dev.raticode.mobile.ui

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.provider.Settings
import androidx.annotation.RequiresApi
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import dev.raticode.mobile.live.FileExplorer
import dev.raticode.mobile.live.LiveClient
import dev.raticode.mobile.live.PhoneStorage
import kotlin.math.roundToInt

/** A file on this phone that can be removed: parts of a desktop file ([streamed]), or one sent or received whole. */
internal data class StoredFile(val id: String, val name: String, val bytes: Long, val detail: String, val usedAt: Long, val streamed: Boolean)

/** More › Storage: how much of this phone Raticode's files may fill, what fills it, and a way to remove any of it. */
@RequiresApi(29)
@Composable
internal fun StoragePage(client: LiveClient, onBack: () -> Unit) {
    val context = LocalContext.current
    var use by remember { mutableStateOf<PhoneStorage.Use?>(null) }
    // Files sent or received whole are listed from the phone's own list, which changes as they are removed.
    val whole = client.files.filter { !it.streamed && it.state == "available" }
    LaunchedEffect(whole.size) { client.readStorage { use = it } }
    val shown = use
    if (shown == null) {
        Column(Modifier.fillMaxSize()) {
            Header("Storage", "Files on this phone", onBack)
            Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) { CircularProgressIndicator(Modifier.size(28.dp), strokeWidth = 2.dp) }
        }
        return
    }
    val files = storedFiles(shown, whole)
    StorageContent(shown, files, client.storage.limit, onBack,
        onLimit = { client.limitStorage(it) { next -> use = next } },
        onRemove = { gone -> client.removeStored(gone.filter { it.streamed }.map { it.id }, gone.filter { !it.streamed }.map { it.id }) { use = it } },
        onRemovePreviews = { client.removePreviews { use = it } }, onRemoveOpened = { client.removeOpened { use = it } },
        onAppSettings = { openAppStorage(context) })
}

/** "No limit", "10 GB" or "512 MB". */
internal fun limitWords(limit: Long) = if (limit == PhoneStorage.NO_LIMIT) "No limit" else FileExplorer.size(limit).replace(".0 ", " ")

/** Everything that can be removed by itself, largest first. */
internal fun storedFiles(use: PhoneStorage.Use, whole: List<LiveClient.LiveFile>, now: Long = System.currentTimeMillis()): List<StoredFile> =
    (use.files.map { file ->
        val part = if (file.bytes < file.size * 9 / 10) "${FileExplorer.size(file.bytes)} of ${FileExplorer.size(file.size)}" else FileExplorer.size(file.bytes)
        val used = FileExplorer.modified(java.time.Instant.ofEpochMilli(file.usedAt).toString(), now)
        StoredFile(file.key, file.name, file.bytes, "$part · opened ${used.replace("Today", "today").replace("Yesterday", "yesterday")}", file.usedAt, true)
    } + whole.map { StoredFile(it.id, it.name, it.size, "${FileExplorer.size(it.size)} · ${if (it.direction == "upload") "sent from this phone" else "downloaded"}", 0, false) })
        .sortedByDescending { it.bytes }

private fun openAppStorage(context: Context) {
    runCatching { context.startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.fromParts("package", context.packageName, null))) }
}

/** The page itself, from plain values so it can be tested alone. */
@Composable
internal fun StorageContent(use: PhoneStorage.Use, files: List<StoredFile>, limit: Long, onBack: () -> Unit, onLimit: (Long) -> Unit,
                            onRemove: (List<StoredFile>) -> Unit, onRemovePreviews: () -> Unit, onRemoveOpened: () -> Unit, onAppSettings: () -> Unit) {
    var removing by remember { mutableStateOf<List<StoredFile>?>(null) }
    var lowering by remember { mutableStateOf<Long?>(null) }
    removing?.let { gone ->
        AlertDialog(onDismissRequest = { removing = null }, title = { Text(if (gone.size == 1) "Remove ${gone[0].name}?" else "Remove all ${gone.size} files?") },
            text = { Text("Frees ${FileExplorer.size(gone.sumOf { it.bytes })} on this phone. Nothing on your computer changes, and " +
                (if (gone.size == 1) "it opens" else "they open") + " from there again.") },
            confirmButton = { TextButton(onClick = { removing = null; onRemove(gone) }, modifier = Modifier.testTag("confirmRemove")) { Text("Remove") } },
            dismissButton = { TextButton(onClick = { removing = null }) { Text("Keep") } })
    }
    lowering?.let { chosen ->
        AlertDialog(onDismissRequest = { lowering = null }, title = { Text("Lower the limit to ${limitWords(chosen)}?") },
            text = { Text("Raticode uses ${FileExplorer.size(use.total)} now, so the files you opened longest ago are removed from this phone until it fits. Nothing on your computer changes.") },
            confirmButton = { TextButton(onClick = { lowering = null; onLimit(chosen) }, modifier = Modifier.testTag("confirmLimit")) { Text("Lower limit") } },
            dismissButton = { TextButton(onClick = { lowering = null }) { Text("Cancel") } })
    }
    Column(Modifier.fillMaxSize()) {
        Header("Storage", "Files on this phone", onBack)
        LazyColumn(Modifier.weight(1f).testTag("storagePage"), contentPadding = PaddingValues(start = 16.dp, end = 16.dp, top = 8.dp, bottom = 24.dp),
            verticalArrangement = Arrangement.spacedBy(4.dp)) {
            item { UseCard(use, limit) }
            item { LimitCard(use, limit) { if (it < use.total) lowering = it else onLimit(it) } }
            item {
                Row(Modifier.fillMaxWidth().padding(top = 16.dp), verticalAlignment = Alignment.CenterVertically) {
                    Text(if (files.isEmpty()) "Files" else "Files (${files.size})", Modifier.weight(1f).semantics { heading() }, style = MaterialTheme.typography.titleMedium)
                    if (files.isNotEmpty()) TextButton(onClick = { removing = files }, modifier = Modifier.testTag("removeAllFiles")) { Text("Remove all") }
                }
                if (files.isEmpty()) Note("No files are kept here. Files you open from your computer are kept so they open faster next time, and without a connection.", Modifier.padding(top = 4.dp))
            }
            items(files, key = { it.id }) { file ->
                StoredRow(file.name, file.detail, "Remove ${file.name}", { KindBadge(file.name, Modifier.size(40.dp).clip(RoundedCornerShape(10.dp))) }) { removing = listOf(file) }
            }
            item {
                Text("Everything else", Modifier.padding(top = 16.dp, bottom = 4.dp).semantics { heading() }, style = MaterialTheme.typography.titleMedium)
                SizeRow("Thumbnails and previews", use.previews, "Small pictures of files. They load again as you scroll to them.", "Clear", onRemovePreviews.takeIf { use.previews > 0 })
                SizeRow("Copies for other apps", use.opened, "Made when you open a file in another app. Removed by themselves after half an hour.", "Clear", onRemoveOpened.takeIf { use.opened > 0 })
                use.rest?.let { SizeRow("The rest of Raticode", it, "The app, its browser and voice models. The limit doesn't count these.", "Settings", onAppSettings) }
            }
        }
    }
}

@Composable
private fun UseCard(use: PhoneStorage.Use, limit: Long) {
    val most = if (limit == PhoneStorage.NO_LIMIT) use.total + use.free else limit
    val part = (use.total.toFloat() / most.coerceAtLeast(1)).coerceIn(0f, 1f)
    Surface(shape = MaterialTheme.shapes.large, color = MaterialTheme.colorScheme.surface) {
        Column(Modifier.fillMaxWidth().padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            Row(verticalAlignment = Alignment.Bottom) {
                Text(FileExplorer.size(use.total), Modifier.testTag("storageUsed"), style = MaterialTheme.typography.headlineMedium)
                Text(if (limit == PhoneStorage.NO_LIMIT) "used, no limit" else "used of ${limitWords(limit)}", Modifier.padding(start = 8.dp, bottom = 4.dp),
                    style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            LinearProgressIndicator({ part }, Modifier.fillMaxWidth().semantics { contentDescription = "${(part * 100).roundToInt()} percent used" })
            Text("${FileExplorer.size(use.free)} free on this phone", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun LimitCard(use: PhoneStorage.Use, limit: Long, onChoose: (Long) -> Unit) {
    val choices = remember(use.total + use.free, limit) { PhoneStorage.choices(use.total + use.free, limit) }
    var at by remember(choices, limit) { mutableFloatStateOf(choices.indexOf(limit).toFloat()) }
    val chosen = choices[at.roundToInt().coerceIn(choices.indices)]
    val words = limitWords(chosen)
    Surface(Modifier.padding(top = 8.dp), shape = MaterialTheme.shapes.large, color = MaterialTheme.colorScheme.surface) {
        Column(Modifier.fillMaxWidth().padding(16.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text("Storage limit", Modifier.weight(1f), style = MaterialTheme.typography.titleMedium)
                Text(words, Modifier.testTag("storageLimit"), style = MaterialTheme.typography.titleMedium, color = MaterialTheme.colorScheme.primary)
            }
            Slider(at, { at = it }, Modifier.fillMaxWidth().testTag("storageSlider").semantics { contentDescription = "Storage limit"; stateDescription = words },
                valueRange = 0f..(choices.size - 1).toFloat(), steps = (choices.size - 2).coerceAtLeast(0),
                onValueChangeFinished = {
                    // Read from the slider now: the words above may still be a frame behind it.
                    val picked = choices[at.roundToInt().coerceIn(choices.indices)]
                    if (picked < use.total) at = choices.indexOf(limit).toFloat()
                    if (picked != limit) onChoose(picked)
                })
            Text(if (chosen == PhoneStorage.NO_LIMIT) "Raticode can use all the free space, and leaves 512 MB for your phone."
                else "At the limit, files you opened longest ago make way for new ones. They stay on your computer.",
                style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
    }
}

@Composable
private fun StoredRow(name: String, detail: String, removeLabel: String, badge: @Composable () -> Unit, onRemove: () -> Unit) {
    Row(Modifier.fillMaxWidth().heightIn(min = 60.dp).testTag("stored:$name"), verticalAlignment = Alignment.CenterVertically) {
        badge()
        Column(Modifier.weight(1f).padding(horizontal = 12.dp)) {
            Text(name, style = MaterialTheme.typography.bodyLarge, maxLines = 1, overflow = TextOverflow.MiddleEllipsis)
            Text(detail, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
        IconButton(onClick = onRemove) { Icon(ThreadIcons.Trash, removeLabel, Modifier.size(20.dp)) }
    }
}

@Composable
private fun SizeRow(title: String, bytes: Long, detail: String, action: String, onAction: (() -> Unit)?) {
    Row(Modifier.fillMaxWidth().padding(vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f).padding(end = 8.dp)) {
            Text("$title · ${FileExplorer.size(bytes)}", style = MaterialTheme.typography.bodyLarge)
            Text(detail, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        if (onAction != null) TextButton(onClick = onAction, modifier = Modifier.semantics { contentDescription = "$action $title" }) { Text(action) }
    }
}
