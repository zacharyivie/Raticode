package dev.raticode.mobile.ui

import android.content.ActivityNotFoundException
import android.content.Intent
import androidx.activity.compose.BackHandler
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.annotation.RequiresApi
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import dev.raticode.mobile.live.PhoneEntry
import dev.raticode.mobile.live.PhoneFileSource
import dev.raticode.mobile.live.PhoneFolder
import dev.raticode.mobile.live.PhoneFolders
import dev.raticode.mobile.open.OpenedFile
import dev.raticode.mobile.open.OpenedFileView
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/** Where Files looks: folders on this phone, or the projects open on the paired computer. */
internal object FilesPlace {
    const val PHONE = "phone"
    const val COMPUTER = "computer"
}

/** Chooses between this phone's folders and the computer's projects, at the top of Files. */
@Composable
internal fun FilesPlaceSwitch(place: String, onPlace: (String) -> Unit) {
    Row(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 4.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        FilterChip(place == FilesPlace.PHONE, { onPlace(FilesPlace.PHONE) }, label = { Text("This phone") }, modifier = Modifier.testTag("filesPlace-phone"))
        FilterChip(place == FilesPlace.COMPUTER, { onPlace(FilesPlace.COMPUTER) }, label = { Text("Your computer") }, modifier = Modifier.testTag("filesPlace-computer"))
    }
}

/** One step into a phone folder: the document's ID and its name, for the trail. Kept as two strings so the place survives. */
private fun crumb(id: String, name: String) = "$id\u0000$name"
private fun crumbId(crumb: String) = crumb.substringBefore('\u0000')
private fun crumbName(crumb: String) = crumb.substringAfter('\u0000')

/**
 * Files on this phone: the folders the user added through Android's folder picker, browsed one level at a time, and each
 * file in the same viewer that opens files from other apps. Read-only, and nothing here reaches the computer or Rem.
 */
@RequiresApi(29)
@Composable
internal fun PhoneFilesPage(source: PhoneFileSource, onBack: (() -> Unit)?, place: String, onPlace: (String) -> Unit) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    var tree by rememberSaveable { mutableStateOf<String?>(null) }
    var treeName by rememberSaveable { mutableStateOf("") }
    var trail by rememberSaveable { mutableStateOf(arrayListOf<String>()) }
    var openId by rememberSaveable { mutableStateOf<String?>(null) }
    var openName by rememberSaveable { mutableStateOf("") }
    var openMime by rememberSaveable { mutableStateOf("") }
    var refresh by remember { mutableIntStateOf(0) }
    var notice by remember { mutableStateOf<String?>(null) }
    var removing by remember { mutableStateOf<PhoneFolder?>(null) }
    val folder = tree?.let { PhoneFolder(it, treeName) }

    fun up() {
        when {
            openId != null -> openId = null
            trail.isNotEmpty() -> trail = ArrayList(trail.dropLast(1))
            tree != null -> tree = null
        }
    }
    BackHandler(enabled = openId != null || tree != null) { up() }

    val picker = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocumentTree()) { uri ->
        if (uri != null) scope.launch {
            val added = withContext(Dispatchers.IO) { source.add(uri) }
            notice = if (added == null) PhoneFolders.NOT_ALLOWED else null
            refresh++
        }
    }

    val shownFile = openId
    if (folder != null && shownFile != null) {
        val entry = PhoneEntry(shownFile, openName, openMime, null, 0)
        // Capture this value so disposing Loading can't clear the file that just arrived.
        val opened = produceState<OpenedFile>(OpenedFile.Loading, folder, shownFile) {
            value = runCatching { source.open(folder, entry) }.getOrElse { OpenedFile.Problem(openName, "This file couldn't be read.") }
        }.value
        DisposableEffect(opened) { onDispose { (opened as? OpenedFile.Ready)?.bytes?.fill(0) } }
        OpenedFileView(opened, listOf(treeName, *trail.map(::crumbName).toTypedArray()).joinToString(" › ") + " · On this phone",
            onClose = { openId = null }, edgeToEdge = false, backLabel = "Back", onOpenElsewhere = {
                val intent = Intent(Intent.ACTION_VIEW).setDataAndType(source.uri(folder, entry), openMime.ifBlank { "*/*" })
                    .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK)
                try { context.startActivity(intent) } catch (_: ActivityNotFoundException) { notice = "No other app on this phone opens this kind of file." }
            })
        return
    }

    Column(Modifier.fillMaxSize().testTag("phoneFiles")) {
        if (folder == null) {
            Header("Files", "Folders on this phone", onBack)
            FilesPlaceSwitch(place, onPlace)
        } else {
            Header(trail.lastOrNull()?.let(::crumbName) ?: folder.name, "On this phone", { up() })
            PhoneCrumbs(folder.name, trail) { depth -> trail = ArrayList(trail.take(depth)) }
        }
        notice?.let { text ->
            Surface(color = MaterialTheme.colorScheme.surfaceVariant, modifier = Modifier.fillMaxWidth().testTag("phoneFilesNotice")) {
                Row(Modifier.padding(start = 16.dp, end = 4.dp), verticalAlignment = Alignment.CenterVertically) {
                    Text(text, Modifier.weight(1f), style = MaterialTheme.typography.bodySmall)
                    TextButton(onClick = { notice = null }) { Text("Dismiss") }
                }
            }
        }
        Box(Modifier.weight(1f)) {
            if (folder == null) {
                val folders by produceState<List<PhoneFolder>?>(null, refresh) { value = withContext(Dispatchers.IO) { runCatching { source.folders() }.getOrDefault(emptyList()) } }
                PhoneFolderRows(folders, onOpen = { tree = it.tree; treeName = it.name; trail = arrayListOf() }, onRemove = { removing = it },
                    onAdd = { runCatching { picker.launch(null) }.onFailure { notice = "This phone has no folder picker." } })
            } else {
                val document = trail.lastOrNull()?.let(::crumbId)
                val listing by produceState<Result<List<PhoneEntry>>?>(null, folder.tree, document, refresh) {
                    value = null
                    value = withContext(Dispatchers.IO) { runCatching { PhoneFolders.sorted(PhoneFolders.shown(source.list(folder, document))) } }
                }
                val result = listing
                when {
                    result == null -> Column(Modifier.padding(20.dp)) { LinearProgressIndicator(Modifier.fillMaxWidth()) }
                    result.isFailure -> Column(Modifier.padding(20.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                        Note(PhoneFolders.READ_FAILED); OutlinedButton(onClick = { refresh++ }) { Text("Try again") }
                    }
                    else -> PhoneEntryRows(result.getOrThrow()) { entry ->
                        if (entry.folder) trail = ArrayList(trail + crumb(entry.id, entry.name))
                        else { openId = entry.id; openName = entry.name; openMime = entry.mime }
                    }
                }
            }
        }
    }
    removing?.let { gone ->
        AlertDialog(onDismissRequest = { removing = null }, title = { Text("Remove ${gone.name} from Files?") },
            text = { Text("Raticode stops being able to open it. The folder and its files stay on this phone.") },
            confirmButton = { TextButton(onClick = { removing = null; scope.launch { withContext(Dispatchers.IO) { source.remove(gone) }; refresh++ } }) { Text("Remove") } },
            dismissButton = { TextButton(onClick = { removing = null }) { Text("Keep") } })
    }
}

@Composable
private fun PhoneCrumbs(root: String, trail: List<String>, onGo: (Int) -> Unit) {
    val scroll = rememberScrollState()
    LaunchedEffect(trail.size) { scroll.animateScrollTo(scroll.maxValue) }
    Row(Modifier.fillMaxWidth().horizontalScroll(scroll).padding(horizontal = 12.dp).testTag("phoneCrumbs"), verticalAlignment = Alignment.CenterVertically) {
        val names = listOf(root) + trail.map(::crumbName)
        names.forEachIndexed { depth, label ->
            if (depth > 0) Icon(ThreadIcons.ChevronRight, null, Modifier.size(16.dp), tint = MaterialTheme.colorScheme.onSurfaceVariant)
            if (depth == names.lastIndex) Text(label, Modifier.padding(horizontal = 8.dp, vertical = 12.dp), style = MaterialTheme.typography.labelLarge,
                fontWeight = FontWeight.SemiBold, maxLines = 1)
            else TextButton(onClick = { onGo(depth) }, contentPadding = PaddingValues(horizontal = 8.dp)) {
                Text(label, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.widthIn(max = 180.dp))
            }
        }
    }
}

@Composable
private fun FolderTile() {
    Box(Modifier.size(44.dp).clip(RoundedCornerShape(10.dp)).background(MaterialTheme.colorScheme.primary.copy(alpha = .14f)), contentAlignment = Alignment.Center) {
        Icon(ThreadIcons.Folder, null, Modifier.size(24.dp), tint = MaterialTheme.colorScheme.primary)
    }
}

@Composable
private fun PhoneFolderRows(folders: List<PhoneFolder>?, onOpen: (PhoneFolder) -> Unit, onRemove: (PhoneFolder) -> Unit, onAdd: () -> Unit) {
    LazyColumn(Modifier.fillMaxSize().testTag("phoneFolders"), contentPadding = PaddingValues(bottom = 16.dp)) {
        item {
            Column(Modifier.padding(horizontal = 20.dp, vertical = 8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Button(onClick = onAdd, modifier = Modifier.fillMaxWidth().testTag("phoneFolderAdd")) { Text("Add a folder") }
                Note(PhoneFolders.ADD_NOTE)
            }
        }
        if (folders == null) item { LinearProgressIndicator(Modifier.fillMaxWidth().padding(20.dp)) }
        else if (folders.isEmpty()) item { Note("No folders yet. Add one, such as Documents or a folder inside Download, to open its files here.", Modifier.padding(20.dp).testTag("phoneFoldersEmpty")) }
        else items(folders, key = { it.tree }) { folder ->
            Row(Modifier.fillMaxWidth().clickable(role = Role.Button, onClickLabel = "Open folder") { onOpen(folder) }
                .heightIn(min = 64.dp).padding(start = 16.dp, end = 4.dp, top = 8.dp, bottom = 8.dp).testTag("phoneFolder:${folder.name}"),
                verticalAlignment = Alignment.CenterVertically) {
                FolderTile()
                Text(folder.name, Modifier.weight(1f).padding(horizontal = 14.dp), style = MaterialTheme.typography.titleMedium, maxLines = 2, overflow = TextOverflow.Ellipsis)
                IconButton(onClick = { onRemove(folder) }) { Icon(ThreadIcons.Close, "Remove ${folder.name} from Files") }
            }
        }
    }
}

@Composable
private fun PhoneEntryRows(entries: List<PhoneEntry>, onOpen: (PhoneEntry) -> Unit) {
    if (entries.isEmpty()) { Note("This folder is empty.", Modifier.padding(20.dp)); return }
    val shown = entries.take(PhoneFolders.MAX_ENTRIES)
    LazyColumn(Modifier.fillMaxSize().testTag("phoneEntries"), contentPadding = PaddingValues(bottom = 16.dp)) {
        items(shown, key = { it.id }) { entry ->
            Row(Modifier.fillMaxWidth().clickable(role = Role.Button, onClickLabel = if (entry.folder) "Open folder" else "Open file") { onOpen(entry) }
                .heightIn(min = 64.dp).padding(horizontal = 16.dp, vertical = 8.dp).semantics(mergeDescendants = true) {}.testTag("phoneEntry:${entry.name}"),
                verticalAlignment = Alignment.CenterVertically) {
                if (entry.folder) FolderTile() else KindBadge(entry.name, Modifier.size(44.dp).clip(RoundedCornerShape(10.dp)))
                Column(Modifier.weight(1f).padding(horizontal = 14.dp)) {
                    Text(entry.name, style = MaterialTheme.typography.bodyLarge, maxLines = 2, overflow = TextOverflow.Ellipsis)
                    Text(PhoneFolders.detail(entry), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1)
                }
                if (entry.folder) Icon(ThreadIcons.ChevronRight, null, tint = MaterialTheme.colorScheme.onSurfaceVariant)
            }
        }
        if (entries.size > shown.size) item { Note("${entries.size - shown.size} more items in this folder aren't listed.", Modifier.padding(20.dp)) }
    }
}
