package dev.raticode.mobile.ui

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import dev.raticode.mobile.live.LiveClient.LiveMessage

/** What the edit sheet says above Send: what an edit replaces, and what it can't undo. */
internal const val EDIT_NOTE = "Rem answers again from here. Its replies below are replaced. Changes Rem made to project files stay."

/**
 * Edit your latest message: its text, which you can change, and its files, each of which you can drop. Nothing goes
 * until you tap Send, which gives [onSend] the text and the files kept.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun MessageEditSheet(message: LiveMessage, onDismiss: () -> Unit, onSend: (String, List<String>) -> Unit) {
    var text by rememberSaveable(message.id) { mutableStateOf(message.text) }
    var kept by rememberSaveable(message.id) { mutableStateOf(message.attachments.map { it.id }) }
    val ready = text.length <= 4000 && (text.isNotBlank() || kept.isNotEmpty())
    ModalBottomSheet(onDismissRequest = onDismiss, modifier = Modifier.testTag("messageEditSheet")) {
        Column(Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(horizontal = 16.dp).padding(bottom = 24.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp)) {
            Text("Edit message", Modifier.semantics { heading() }, style = MaterialTheme.typography.titleMedium)
            OutlinedTextField(text, { text = it.take(4000) }, Modifier.fillMaxWidth().heightIn(min = 120.dp).testTag("messageEditText"),
                label = { Text("Message") })
            val files = message.attachments.filter { it.id in kept }
            if (files.isNotEmpty()) FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                files.forEach { file -> AttachmentTile(file.id, file.name, file.size, onRemove = { kept = kept - file.id }) }
            }
            Text(EDIT_NOTE, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp, androidx.compose.ui.Alignment.End)) {
                TextButton(onClick = onDismiss) { Text("Cancel") }
                Button(onClick = { onSend(text, kept) }, enabled = ready) { Text("Send") }
            }
        }
    }
}
