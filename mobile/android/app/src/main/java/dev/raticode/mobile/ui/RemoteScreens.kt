package dev.raticode.mobile.ui

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import dev.raticode.mobile.live.ApprovalNext
import dev.raticode.mobile.live.LiveClient
import dev.raticode.mobile.live.forAnswer

private const val OPT_IN = "To answer approvals from this phone, open Paired devices on your computer and turn on Allow workflow approvals."

@Composable
private fun PageHeader(title: String, onBack: (() -> Unit)?, action: @Composable RowScope.() -> Unit = {}) {
    Row(Modifier.fillMaxWidth().padding(start = if (onBack == null) 20.dp else 12.dp, end = 12.dp), verticalAlignment = Alignment.CenterVertically) {
        if (onBack != null) IconButton(onClick = onBack) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "Back") }
        Text(title, style = MaterialTheme.typography.titleLarge, modifier = Modifier.weight(1f).heightIn(min = 48.dp).wrapContentHeight(Alignment.CenterVertically))
        action()
    }
}

/** One answer being confirmed: Approve or Reject, or one of a workflow gate's options. */
private data class ApprovalAnswer(val approval: LiveClient.Approval, val approve: Boolean, val choice: String? = null)

/** One waiting workflow approval: its answers, each with what it runs next when the desktop says. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
internal fun ApprovalCard(approval: LiveClient.Approval, enabled: Boolean, onAnswer: (approve: Boolean, choice: String?) -> Unit) {
    SettingsGroup(approval.title) {
        // Waiting on you, in the desktop's attention color, with the kind of request in words.
        StatusPill("Workflow approval", RemTaskStatus.Tone.ATTENTION, icon = ThreadIcons.Waiting)
        ClampedText(approval.summary, 6, style = MaterialTheme.typography.bodyMedium)
        if (approval.options.isNotEmpty()) {
            // The workflow named its answers: one button each, instead of Approve and Reject.
            FlowRow(Modifier.testTag("approvalOptions"), horizontalArrangement = Arrangement.spacedBy(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                approval.options.forEach { option ->
                    AnswerWithNext(approval.next.forAnswer("option", option)) {
                        OutlinedButton(onClick = { onAnswer(true, option) }, enabled = enabled) { Text(option) }
                    }
                }
            }
        } else Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            AnswerWithNext(approval.next.forAnswer("approve"), Modifier.weight(1f, fill = false)) {
                Button(onClick = { onAnswer(true, null) }, enabled = enabled) { Text("Approve") }
            }
            AnswerWithNext(approval.next.forAnswer("reject"), Modifier.weight(1f, fill = false)) {
                OutlinedButton(onClick = { onAnswer(false, null) }, enabled = enabled) { Text("Reject") }
            }
        }
        approval.next.forAnswer("timeout")?.let { NextLine(it) }
    }
}

/** An answer's button with the line saying what it runs next under it. */
@Composable
private fun AnswerWithNext(next: ApprovalNext?, modifier: Modifier = Modifier, button: @Composable () -> Unit) {
    Column(modifier, verticalArrangement = Arrangement.spacedBy(2.dp)) {
        button()
        next?.let { NextLine(it) }
    }
}

@Composable
private fun NextLine(next: ApprovalNext) {
    Text(next.line, Modifier.testTag("approvalNext"), style = MaterialTheme.typography.bodySmall,
        color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 3, overflow = TextOverflow.Ellipsis)
}

@androidx.annotation.RequiresApi(29)
@Composable
internal fun ApprovalsPage(client: LiveClient, onBack: (() -> Unit)?) {
    LaunchedEffect(client.connected) { if (client.connected) client.refreshApprovals() }
    var answering by remember { mutableStateOf<ApprovalAnswer?>(null) }
    var instruction by rememberSaveable { mutableStateOf("") }
    Column(Modifier.fillMaxSize()) {
        PageHeader("Approvals", onBack) {
            TextButton(onClick = client::refreshApprovals, enabled = client.connected) { Text("Refresh") }
        }
        LazyColumn(Modifier.weight(1f).fillMaxWidth().testTag("approvalList"), contentPadding = PaddingValues(16.dp), verticalArrangement = Arrangement.spacedBy(16.dp)) {
            item {
                Text(when {
                    !client.connected -> "Connect to your desktop to see approvals."
                    !client.remoteControl -> OPT_IN
                    !client.approvalsLoaded -> "Checking desktop approvals…"
                    client.approvals.isEmpty() -> "Nothing is waiting for your approval."
                    else -> "${client.approvals.size} waiting. Your answer goes to the desktop, which carries it out."
                }, style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            items(client.approvals, key = { it.id }) { approval ->
                ApprovalCard(approval, client.connected) { approve, choice -> instruction = ""; answering = ApprovalAnswer(approval, approve, choice) }
            }
        }
    }
    answering?.let { (approval, approve, choice) ->
        val replyWanted = approval.reply != "none"
        val needsText = (!approve && approval.instructionRequired) || approval.reply == "required"
        val label = when {
            !approve && approval.instructionRequired -> "What should it do instead?"
            approval.reply == "required" -> "Reply"
            replyWanted -> "Reply (optional)"
            else -> "Note (optional)"
        }
        AlertDialog(onDismissRequest = { answering = null },
            title = { Text(when {
                choice != null -> "Answer “$choice” on desktop?"
                approve -> "Approve on desktop?"
                else -> "Reject on desktop?"
            }) },
            text = { Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
                Text(approval.summary, style = MaterialTheme.typography.bodySmall)
                OutlinedTextField(instruction, { instruction = it.take(2000) }, modifier = Modifier.fillMaxWidth().testTag("approvalReply"),
                    label = { Text(label) }, maxLines = 4)
            } },
            confirmButton = { TextButton(enabled = !needsText || instruction.isNotBlank(), onClick = {
                client.resolveApproval(approval, approve, instruction, choice); answering = null
            }) { Text(when { choice != null -> "Send"; approve -> "Approve"; else -> "Send" }) } },
            dismissButton = { TextButton(onClick = { answering = null }) { Text("Cancel") } })
    }
}
