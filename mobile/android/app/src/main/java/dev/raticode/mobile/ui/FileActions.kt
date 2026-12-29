package dev.raticode.mobile.ui

import androidx.compose.ui.platform.testTag
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import dev.raticode.mobile.data.OpenedFiles
import dev.raticode.mobile.live.FileExplorer
import dev.raticode.mobile.live.FileViewer
import dev.raticode.mobile.live.LiveClient

/** Download, then Save or Open, for one file the desktop sent. Stateless so it can be tested alone. */
@Composable
internal fun ReceivedFileActions(name: String, state: String?, percent: Int, connected: Boolean,
                                 onDownload: () -> Unit, onSave: () -> Unit, onOpen: () -> Unit) {
    val padding = PaddingValues(horizontal = 8.dp)
    when (state) {
        "offered" -> TextButton(onClick = onDownload, enabled = connected, contentPadding = padding,
            modifier = Modifier.semantics { contentDescription = "Download $name" }) {
            Icon(ThreadIcons.Download, null, Modifier.size(14.dp)); Spacer(Modifier.width(4.dp)); Text("Download")
        }
        "receiving" -> Text("$percent%", Modifier.padding(horizontal = 8.dp), style = MaterialTheme.typography.labelSmall)
        "available" -> Row {
            TextButton(onClick = onSave, contentPadding = padding, modifier = Modifier.semantics { contentDescription = "Save $name" }) { Text("Save") }
            TextButton(onClick = onOpen, contentPadding = padding, modifier = Modifier.semantics { contentDescription = "Open $name" }) { Text("Open") }
        }
        else -> Text("Ask Rem to send it again", Modifier.padding(horizontal = 8.dp), style = MaterialTheme.typography.labelSmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant)
    }
}

private data class OpenProblem(val id: String, val name: String, val message: String)

/**
 * Opens a downloaded file in another app. When that isn't possible it says why and offers
 * Save instead. Opening only ever follows a tap; nothing opens on its own.
 */
@androidx.annotation.RequiresApi(29)
@Composable
internal fun rememberFileOpener(client: LiveClient, showMedia: Boolean = false, onSave: (String, String) -> Unit): (String, String) -> Unit {
    val context = LocalContext.current
    var problem by remember { mutableStateOf<OpenProblem?>(null) }
    var inApp by remember { mutableStateOf<Pair<String, String>?>(null) }
    // A file shown here that the user wants in another app instead.
    var elsewhere by remember { mutableStateOf<Pair<String, String>?>(null) }
    inApp?.let { (id, name) -> InAppFileDialog(client, id, name, onClose = { inApp = null }, onSave = { inApp = null; onSave(id, name) },
        onElsewhere = if (client.streams(id)) ({ inApp = null; elsewhere = id to name }) else null) }
    var getting by remember { mutableStateOf<Pair<String, String>?>(null) }
    getting?.let { (id, name) -> client.copying[id]?.let { GettingFile(name, it) { client.stopCopy(id); getting = null } } }
    problem?.let { current ->
        AlertDialog(onDismissRequest = { problem = null }, title = { Text("Can't open ${current.name}") }, text = { Text(current.message) },
            confirmButton = { TextButton(onClick = { problem = null; onSave(current.id, current.name) }) { Text("Save instead") } },
            dismissButton = { TextButton(onClick = { problem = null }) { Text("Close") } })
    }
    val open = remember(client, context) {
        { id: String, name: String, here: Boolean ->
            if (OpenedFiles.isInstaller(name))
                problem = OpenProblem(id, name, "Raticode can't install apps. Save the file, then open it from your Files app to install it.")
            else if (FileExplorer.inAppFirst(name, OpenedFiles.mimeType(name))) inApp = id to name
            // A streamed file shows its first part at once here; another app needs the whole file first.
            else if (here && client.streams(id) && FileExplorer.viewer(name).let { it == FileViewer.PDF || it == FileViewer.AUDIO ||
                    showMedia && (it == FileViewer.IMAGE || it == FileViewer.VIDEO) }) inApp = id to name
            else { getting = id to name; client.openFile(id) { result ->
                getting = null
                val file = result.getOrNull()
                problem = when {
                    // The download finished after a lock came on: nothing opens over the lock.
                    dev.raticode.mobile.applock.AppLockRuntime.locked(context) || dev.raticode.mobile.childlock.ChildLockRuntime.locked(context) -> { file?.parentFile?.deleteRecursively(); null }
                    file == null -> OpenProblem(id, name, "This file couldn't be prepared. Download it again, or save it.")
                    OpenedFiles.view(context, file, name) -> null
                    else -> {
                        file.parentFile?.deleteRecursively()
                        // Code, Markdown and other files the app can show itself open here instead.
                        if (FileExplorer.viewer(name) != FileViewer.OTHER) { inApp = id to name; return@openFile }
                        val kind = OpenedFiles.extension(name)?.let { ".$it files" } ?: "this kind of file"
                        OpenProblem(id, name, "No app on this phone can open $kind. Save it instead, or install an app that opens it.")
                    }
                }
            } }
        }
    }
    LaunchedEffect(elsewhere) { elsewhere?.let { (id, name) -> elsewhere = null; open(id, name, false) } }
    return remember(open) { { id, name -> open(id, name, true) } }
}

/** A large file on its way to another app, which can only open it once it is whole. */
@Composable
private fun GettingFile(name: String, progress: Float, onStop: () -> Unit) {
    AlertDialog(onDismissRequest = onStop, modifier = Modifier.testTag("gettingFile"), title = { Text(name) }, text = {
        Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
            Text("Getting the whole file for another app, ${percent(progress)}")
            LinearProgressIndicator({ progress }, Modifier.fillMaxWidth())
        }
    }, confirmButton = { TextButton(onClick = onStop) { Text("Stop") } })
}
