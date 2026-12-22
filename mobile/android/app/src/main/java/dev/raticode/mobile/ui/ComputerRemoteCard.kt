package dev.raticode.mobile.ui

import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.Image
import androidx.compose.foundation.layout.*
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import dev.raticode.mobile.live.ComputerMicMode
import dev.raticode.mobile.live.ComputerMicService
import androidx.compose.material3.*
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import dev.raticode.mobile.live.ComputerRemote
import dev.raticode.mobile.live.LiveClient
import org.json.JSONObject

/**
 * Above every page while Rem uses the computer with RT Computer Use: what the computer's on-screen bar says, the OKs it
 * waits for with Allow and Deny (or a question's answers), Resume after the user paused Rem, Stop, and Open
 * thread to steer Rem there. With a desktop that has the live channel (overview `computer_live`) it also shows live
 * voice: talking to Rem through this phone's microphone, the instruction queue, Rem's latest reply, the screen preview
 * and the wake word. Nothing shows while Rem isn't using the computer or the preview is off, except a short row that
 * lets the user start live voice from here when the computer can.
 */
@androidx.annotation.RequiresApi(29)
@Composable
internal fun ComputerRemoteBanner(client: LiveClient, onOpenThread: (String) -> Unit) {
    if (client.desktopComputerUse != true) return
    val view = client.desktopViews[ComputerRemote.STATUS] as? ComputerRemote.View ?: return
    val context = LocalContext.current
    var showScreen by remember { mutableStateOf(false) }
    var afterPermission by remember { mutableStateOf<(() -> Unit)?>(null) }
    val microphone = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        if (granted) afterPermission?.invoke()
        afterPermission = null
    }
    fun withMicrophone(start: () -> Unit) {
        if (ComputerMicService.permitted(context)) start()
        else { afterPermission = start; microphone.launch(android.Manifest.permission.RECORD_AUDIO) }
    }
    // The computer sends stills only while the card shows them.
    DisposableEffect(Unit) { onDispose { client.showComputerPreview(false) } }
    val preview = client.computerPreview
    val live = if (!client.desktopComputerLive) null else ComputerLiveActions(
        mic = client.computerMic, preview = remember(preview) { preview?.asImageBitmap() }, previewShown = showScreen,
        onTalk = { withMicrophone { client.startComputerVoice() } },
        onStopTalking = { client.stopComputerMic(tellComputer = true) },
        onWake = { on -> if (on) withMicrophone { client.startComputerWake() } else client.stopComputerMic(tellComputer = true) },
        onPreview = { shown -> showScreen = shown; client.showComputerPreview(shown) },
    )
    ComputerRemoteContent(view, client.connected, client.desktopControl, client.computerRequests,
        error = client.desktopErrors[ComputerRemote.STATUS], onOpenThread = onOpenThread, live = live) { op, params -> client.desktopAction(op, params) }
}

/** What the card needs for live voice from this phone, when the desktop has the live channel. */
internal class ComputerLiveActions(val mic: ComputerMicMode, val preview: ImageBitmap?, val previewShown: Boolean,
                                   val onTalk: () -> Unit, val onStopTalking: () -> Unit, val onWake: (Boolean) -> Unit,
                                   val onPreview: (Boolean) -> Unit)

/** The card for [view], drawn from it alone; [send] gets each tap's desktop action. */
@Composable
internal fun ComputerRemoteContent(view: ComputerRemote.View, connected: Boolean, desktopControl: Boolean,
                                   requests: ComputerRemote.Requests, error: String? = null,
                                   onOpenThread: (String) -> Unit = {}, live: ComputerLiveActions? = null,
                                   send: (String, JSONObject) -> Unit) {
    val enabled = connected && desktopControl
    if (!view.active) {
        if (live != null && (view.canStart || live.mic != ComputerMicMode.OFF)) ComputerReadyRow(view, enabled && !requests.busy, live, error)
        return
    }
    val waiting = view.approvals.isNotEmpty()
    val (ink, fill) = toneColors(if (waiting || view.paused) PillTone.WAIT else PillTone.RUN)
    val canTap = enabled && !requests.busy
    Surface(color = fill, modifier = Modifier.fillMaxWidth().testTag("computerRemote")) {
        Column(Modifier.padding(start = 16.dp, end = 16.dp, top = 10.dp, bottom = 4.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f).padding(end = 8.dp)) {
                    Text("${view.label} is using your computer", style = MaterialTheme.typography.titleSmall, fontWeight = FontWeight.SemiBold,
                        color = ink, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    val line = when {
                        view.paused -> "You paused Rem. Tap Resume to give control back."
                        view.status.isNotBlank() -> view.status
                        else -> ComputerRemote.NAME
                    }
                    Text(line, style = MaterialTheme.typography.bodySmall, color = ink, maxLines = 2, overflow = TextOverflow.Ellipsis,
                        modifier = Modifier.semantics { liveRegion = LiveRegionMode.Polite }.testTag("computerRemoteStatus"))
                    if (live != null && view.voice.isNotEmpty()) {
                        val mic = if (view.phoneListening) "Phone mic on" else "Mic on"
                        Text(listOf(mic, view.voiceStatus).filter { it.isNotBlank() }.joinToString(" · "), style = MaterialTheme.typography.labelMedium,
                            color = ink, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.testTag("computerRemoteVoice"))
                    }
                }
                Button(onClick = { send(ComputerRemote.CONTROL, ComputerRemote.stop()) }, enabled = enabled && !requests.stopping,
                    colors = ButtonDefaults.buttonColors(containerColor = MaterialTheme.colorScheme.error, contentColor = MaterialTheme.colorScheme.onError),
                    contentPadding = PaddingValues(horizontal = 16.dp), modifier = Modifier.testTag("computerRemoteStop")) { Text("Stop") }
            }
            view.approvals.forEach { approval ->
                Surface(color = MaterialTheme.colorScheme.surface, shape = MaterialTheme.shapes.small, modifier = Modifier.fillMaxWidth().testTag("computerApproval-${approval.id}")) {
                    Column(Modifier.padding(horizontal = 12.dp, vertical = 8.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                        Text(approval.text, style = MaterialTheme.typography.bodyMedium)
                        if (approval.app.isNotBlank() && !approval.question) Text("In ${approval.app}", style = MaterialTheme.typography.labelSmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant)
                        Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.fillMaxWidth()) {
                            val answers = if (approval.question) approval.choices.map { it to it } else listOf("Deny" to "deny", "Allow" to "allow")
                            answers.forEach { (label, value) ->
                                val primary = value == "allow" || (approval.question && label == answers.first().first)
                                val modifier = Modifier.testTag("computerAnswer-${approval.id}-$value")
                                if (primary) Button(onClick = { send(ComputerRemote.CONTROL, ComputerRemote.answer(approval, value)) }, enabled = canTap, modifier = modifier) { Text(label) }
                                else OutlinedButton(onClick = { send(ComputerRemote.CONTROL, ComputerRemote.answer(approval, value)) }, enabled = canTap, modifier = modifier) { Text(label) }
                            }
                        }
                    }
                }
            }
            if (live != null) ComputerLiveDetails(view, canTap, live, send)
            Row(horizontalArrangement = Arrangement.spacedBy(4.dp), verticalAlignment = Alignment.CenterVertically) {
                if (view.paused && !waiting) TextButton(onClick = { send(ComputerRemote.CONTROL, ComputerRemote.resume()) }, enabled = canTap,
                    modifier = Modifier.testTag("computerRemoteResume")) { Text("Resume") }
                view.threadId?.let { thread ->
                    TextButton(onClick = { onOpenThread(thread) }, modifier = Modifier.testTag("computerRemoteOpen")) { Text("Open thread") }
                }
                if (error != null) Text(error, style = MaterialTheme.typography.labelSmall, color = ink, maxLines = 2, overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.weight(1f).testTag("computerRemoteError"))
            }
        }
    }
}

/** While RT Computer Use is idle: start live voice from this phone, or listen for the computer's wake word here. */
@Composable
private fun ComputerReadyRow(view: ComputerRemote.View, canTap: Boolean, live: ComputerLiveActions, error: String?) {
    Surface(color = MaterialTheme.colorScheme.surfaceVariant, modifier = Modifier.fillMaxWidth().testTag("computerReady")) {
        Column(Modifier.padding(horizontal = 16.dp, vertical = 6.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f).padding(end = 8.dp)) {
                    Text("${ComputerRemote.NAME} is ready", style = MaterialTheme.typography.titleSmall, fontWeight = FontWeight.SemiBold,
                        maxLines = 1, overflow = TextOverflow.Ellipsis)
                    val line = when (live.mic) {
                        ComputerMicMode.WAKE -> "Say “${view.wakeWord}” and your request."
                        ComputerMicMode.STARTING -> "Starting the microphone…"
                        else -> "Talk to Rem on your computer through this phone."
                    }
                    Text(line, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 2,
                        overflow = TextOverflow.Ellipsis, modifier = Modifier.testTag("computerReadyStatus"))
                }
                TalkButton(live, canTap, view)
            }
            if (view.wakeWord.isNotEmpty() && live.mic != ComputerMicMode.VOICE) WakeButton(view, live, canTap)
            if (error != null) Text(error, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.error, maxLines = 2,
                overflow = TextOverflow.Ellipsis, modifier = Modifier.testTag("computerRemoteError"))
        }
    }
}

@Composable
private fun TalkButton(live: ComputerLiveActions, canTap: Boolean, view: ComputerRemote.View) {
    when (live.mic) {
        ComputerMicMode.VOICE -> FilledTonalButton(onClick = live.onStopTalking, modifier = Modifier.testTag("computerTalkStop")) { Text("Stop talking") }
        ComputerMicMode.STARTING -> OutlinedButton(onClick = {}, enabled = false, modifier = Modifier.testTag("computerTalk")) { Text("Starting…") }
        ComputerMicMode.OFF -> if (view.canStart) Button(onClick = live.onTalk, enabled = canTap, modifier = Modifier.testTag("computerTalk")) { Text("Talk to Rem") }
        ComputerMicMode.WAKE -> Unit
    }
}

@Composable
private fun WakeButton(view: ComputerRemote.View, live: ComputerLiveActions, canTap: Boolean) {
    val listening = live.mic == ComputerMicMode.WAKE
    TextButton(onClick = { live.onWake(!listening) }, enabled = listening || (canTap && live.mic == ComputerMicMode.OFF),
        modifier = Modifier.testTag("computerWake")) {
        Text(if (listening) "Stop listening for “${view.wakeWord}”" else "Listen for “${view.wakeWord}”", maxLines = 1, overflow = TextOverflow.Ellipsis)
    }
}

/** Live voice on an active card: the queue, Rem's latest reply, this phone's microphone and the screen preview. */
@Composable
private fun ComputerLiveDetails(view: ComputerRemote.View, canTap: Boolean, live: ComputerLiveActions, send: (String, JSONObject) -> Unit) {
    if (view.queue.isNotEmpty()) {
        Surface(color = MaterialTheme.colorScheme.surface, shape = MaterialTheme.shapes.small, modifier = Modifier.fillMaxWidth().testTag("computerQueue")) {
            Column(Modifier.padding(horizontal = 12.dp, vertical = 8.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text("Queue", style = MaterialTheme.typography.labelLarge, fontWeight = FontWeight.SemiBold, modifier = Modifier.weight(1f))
                    if (view.queue.any { !it.running }) TextButton(onClick = { send(ComputerRemote.CONTROL, ComputerRemote.clearQueue()) }, enabled = canTap,
                        contentPadding = PaddingValues(horizontal = 8.dp), modifier = Modifier.testTag("computerQueueClear")) { Text("Clear queue") }
                }
                view.queue.take(8).forEach { item ->
                    Row(verticalAlignment = Alignment.Top) {
                        Text(if (item.running) "Now" else "Next", style = MaterialTheme.typography.labelMedium, fontWeight = FontWeight.SemiBold,
                            color = if (item.running) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurfaceVariant,
                            modifier = Modifier.width(44.dp))
                        Text(item.text, style = MaterialTheme.typography.bodySmall, maxLines = 2, overflow = TextOverflow.Ellipsis)
                    }
                }
                if (view.queue.size > 8) Text("${view.queue.size - 8} more waiting", style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
        }
    }
    if (view.reply.isNotBlank()) {
        Text(view.reply, style = MaterialTheme.typography.bodySmall, maxLines = 4, overflow = TextOverflow.Ellipsis,
            color = if (view.failed) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurface,
            modifier = Modifier.semantics { liveRegion = LiveRegionMode.Polite }.testTag("computerReply"))
    }
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
        if (view.canStart || live.mic != ComputerMicMode.OFF) TalkButton(live, canTap, view)
        if (view.preview) TextButton(onClick = { live.onPreview(!live.previewShown) }, modifier = Modifier.testTag("computerPreviewToggle")) {
            Text(if (live.previewShown) "Hide screen" else "Show screen")
        }
        if (view.wakeWord.isNotEmpty() && live.mic == ComputerMicMode.WAKE) WakeButton(view, live, canTap)
    }
    if (live.previewShown && view.preview) {
        val picture = live.preview
        if (picture == null) Text("Waiting for your computer's screen…", style = MaterialTheme.typography.bodySmall,
            modifier = Modifier.testTag("computerPreviewWaiting"))
        else Image(picture, contentDescription = "Your computer's screen", contentScale = ContentScale.Fit,
            modifier = Modifier.fillMaxWidth().heightIn(max = 260.dp).aspectRatio(picture.width.toFloat() / picture.height, matchHeightConstraintsFirst = false)
                .testTag("computerPreview"))
    }
}
