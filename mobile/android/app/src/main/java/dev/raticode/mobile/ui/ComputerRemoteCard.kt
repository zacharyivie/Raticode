package dev.raticode.mobile.ui

import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.BorderStroke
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
import androidx.compose.foundation.clickable
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.KeyboardArrowDown
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.heading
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
 * One line above every page except the Browser while Rem uses the computer with RT Computer Use: what the computer's
 * on-screen bar says, Review for the OKs it waits for, Resume after the user paused Rem, and Stop. Tapping the line opens
 * a sheet with the rest: the OKs in full with Allow and Deny (or a question's answers), Open thread to steer Rem there,
 * and, with a desktop that has the live channel (overview `computer_live`), live voice through this phone's microphone,
 * the instruction queue, Rem's latest reply, the screen preview and the wake word. Nothing shows while Rem isn't using
 * the computer or the preview is off, except the same line offering live voice from here when the computer can start it.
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
    // The computer sends stills only while the sheet shows them.
    DisposableEffect(Unit) { onDispose { client.showComputerPreview(false) } }
    val preview = client.computerPreview
    val live = if (!client.desktopComputerLive) null else ComputerLiveActions(
        mic = client.computerMic, preview = remember(preview) { preview?.asImageBitmap() }, previewShown = showScreen,
        onTalk = { withMicrophone { client.startComputerVoice() } },
        onStopTalking = { client.stopComputerMic(tellComputer = true) },
        onWake = { on -> if (on) withMicrophone { client.startComputerWake() } else client.stopComputerListening() },
        wakeOn = client.computerWakeOn, silenced = client.computerMicSilenced,
        readUpdates = client.computerReadUpdates, onReadUpdates = client::chooseReadUpdates,
        onPreview = { shown -> showScreen = shown; client.showComputerPreview(shown) },
    )
    ComputerRemoteContent(view, client.connected, client.desktopControl, client.computerRequests,
        error = client.desktopErrors[ComputerRemote.STATUS], errorNew = client.computerErrorNew, onOpenThread = onOpenThread, live = live) { op, params -> client.desktopAction(op, params) }
}

/** What the card needs for live voice from this phone, when the desktop has the live channel. */
internal class ComputerLiveActions(val mic: ComputerMicMode, val preview: ImageBitmap?, val previewShown: Boolean,
                                   val onTalk: () -> Unit, val onStopTalking: () -> Unit, val onWake: (Boolean) -> Unit,
                                   val onPreview: (Boolean) -> Unit,
                                   /** This phone listens for the wake word, also behind live voice, which gives the microphone back to it. */
                                   val wakeOn: Boolean = false,
                                   /** A phone call or another app has the microphone. */
                                   val silenced: Boolean = false,
                                   val readUpdates: Boolean = false, val onReadUpdates: (Boolean) -> Unit = {})

/**
 * The line for [view] and the sheet it opens, drawn from it alone; [send] gets each tap's desktop action. The sheet shows
 * [error] as long as it's there, the line only while it's new ([errorNew]), so an old one never hides what Rem is doing.
 */
@Composable
internal fun ComputerRemoteContent(view: ComputerRemote.View, connected: Boolean, desktopControl: Boolean,
                                   requests: ComputerRemote.Requests, error: String? = null, errorNew: Boolean = error != null,
                                   onOpenThread: (String) -> Unit = {}, live: ComputerLiveActions? = null,
                                   send: (String, JSONObject) -> Unit) {
    val enabled = connected && desktopControl
    val canTap = enabled && !requests.busy
    val waiting = view.approvals.isNotEmpty()
    val lineError = error.takeIf { errorNew }
    var details by remember { mutableStateOf(false) }
    // Opened with Review: the sheet closes once nothing waits for an answer.
    var reviewing by remember { mutableStateOf(false) }
    LaunchedEffect(view.active, waiting) {
        if (!view.active || (reviewing && !waiting)) details = false
        if (!waiting) reviewing = false
    }
    if (!view.active) {
        if (live == null || !(view.canStart || live.mic != ComputerMicMode.OFF)) return
        ComputerReadyLine(view, canTap, live, lineError) { details = true }
        if (details) ComputerSheet(live, onDismiss = { details = false }) { ComputerReadyDetails(view, canTap, live, error) }
        return
    }
    val (ink, fill) = toneColors(if (waiting || view.paused) PillTone.WAIT else PillTone.RUN)
    val voice = if (live != null) voiceLine(view) else ""
    val line = when {
        waiting -> (if (view.approvals.size > 1) "${view.approvals.size} requests · " else "") + view.approvals.first().text
        lineError != null -> lineError
        view.paused -> "You paused Rem"
        else -> listOf(if (voice.isEmpty()) "" else view.voiceStatus, view.status.ifBlank { "${view.label} is using your computer" })
            .filter { it.isNotBlank() }.joinToString(" · ")
    }
    ComputerLine(line, ink, fill, "computerRemote", "computerRemoteStatus", voice, onOpen = { details = true }) {
        if (waiting) LineButton("Review", "computerRemoteReview", ButtonDefaults.buttonColors(containerColor = ink, contentColor = fill)) { reviewing = true; details = true }
        else if (view.paused) LineButton("Resume", "computerRemoteResume", ButtonDefaults.buttonColors(containerColor = ink, contentColor = fill), canTap) {
            send(ComputerRemote.CONTROL, ComputerRemote.resume())
        }
        LineButton("Stop", "computerRemoteStop", stopColors(), enabled && !requests.stopping) { send(ComputerRemote.CONTROL, ComputerRemote.stop()) }
    }
    if (details) ComputerSheet(live, onDismiss = { details = false; reviewing = false }) {
        ComputerDetails(view, enabled, requests, live, voice, error, onOpenThread = { details = false; onOpenThread(it) }, send)
    }
}

@Composable
private fun stopColors() = ButtonDefaults.buttonColors(containerColor = MaterialTheme.colorScheme.error, contentColor = MaterialTheme.colorScheme.onError)

/** Which microphone feeds live voice and how it's doing, or nothing while live voice is off. */
private fun voiceLine(view: ComputerRemote.View) = if (view.voice.isEmpty()) "" else
    listOf(if (view.phoneListening) "Phone mic on" else "Mic on", view.voiceStatus).filter { it.isNotBlank() }.joinToString(" · ")

/** One line of text that never wraps, with its buttons beside it. The text opens the details; [microphone] is spoken for the microphone icon. */
@Composable
private fun ComputerLine(text: String, ink: Color, fill: Color, tag: String, textTag: String, microphone: String, onOpen: () -> Unit,
                         buttons: @Composable RowScope.() -> Unit) {
    Surface(color = fill, contentColor = ink, modifier = Modifier.fillMaxWidth().testTag(tag)) {
        Row(Modifier.heightIn(min = 48.dp).padding(end = 12.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Row(Modifier.weight(1f).heightIn(min = 48.dp).clickable(role = Role.Button, onClickLabel = "Show details", onClick = onOpen)
                .semantics { liveRegion = LiveRegionMode.Polite }.testTag(textTag).padding(start = 16.dp), verticalAlignment = Alignment.CenterVertically) {
                if (microphone.isNotEmpty()) Icon(ThreadIcons.Mic, microphone, Modifier.padding(end = 6.dp).size(16.dp))
                Text(text.trim().replace(Regex("\\s+"), " "), Modifier.weight(1f, fill = false), style = MaterialTheme.typography.titleSmall, maxLines = 1, overflow = TextOverflow.Ellipsis)
                Icon(Icons.Default.KeyboardArrowDown, null, Modifier.size(20.dp))
            }
            buttons()
        }
    }
}

/** A button low enough for the line; its touch area is still the line's full height. */
@Composable
private fun LineButton(label: String, tag: String, colors: ButtonColors = ButtonDefaults.buttonColors(), enabled: Boolean = true, onClick: () -> Unit) {
    Button(onClick, Modifier.heightIn(min = 32.dp).testTag(tag), enabled = enabled, colors = colors, contentPadding = PaddingValues(horizontal = 14.dp)) {
        Text(label, maxLines = 1)
    }
}

/** Everything the line has no room for. Closing it also ends the screen preview. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun ComputerSheet(live: ComputerLiveActions?, onDismiss: () -> Unit, content: @Composable ColumnScope.() -> Unit) {
    val latest by rememberUpdatedState(live)
    DisposableEffect(Unit) { onDispose { latest?.let { if (it.previewShown) it.onPreview(false) } } }
    ModalBottomSheet(onDismissRequest = onDismiss, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true), modifier = Modifier.testTag("computerSheet")) {
        Column(Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(start = 20.dp, end = 20.dp, bottom = 20.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp), content = content)
    }
}

@Composable
private fun SheetTitle(text: String) = Text(text, Modifier.semantics { heading() }, style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.SemiBold)

@Composable
private fun SheetError(error: String?) {
    if (error != null) Text(error, Modifier.testTag("computerRemoteError"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error)
}

/** What Rem is doing in full, the OKs it waits for, live voice and the controls. */
@Composable
private fun ComputerDetails(view: ComputerRemote.View, enabled: Boolean, requests: ComputerRemote.Requests, live: ComputerLiveActions?, voice: String,
                            error: String?, onOpenThread: (String) -> Unit, send: (String, JSONObject) -> Unit) {
    val canTap = enabled && !requests.busy
    val waiting = view.approvals.isNotEmpty()
    SheetTitle("${view.label} is using your computer")
    Text(if (view.paused && !waiting) "You paused Rem. Tap Resume to give control back." else view.status.ifBlank { ComputerRemote.NAME },
        Modifier.testTag("computerSheetStatus"), style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
    if (voice.isNotEmpty()) Text(voice, Modifier.testTag("computerRemoteVoice"), style = MaterialTheme.typography.labelMedium)
    SheetError(error)
    view.approvals.forEach { approval ->
        val (ink, fill) = toneColors(PillTone.WAIT)
        Surface(color = fill, contentColor = ink, shape = MaterialTheme.shapes.small, modifier = Modifier.fillMaxWidth().testTag("computerApproval-${approval.id}")) {
            Column(Modifier.padding(horizontal = 12.dp, vertical = 8.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                Text(approval.text, style = MaterialTheme.typography.bodyMedium)
                if (approval.app.isNotBlank() && !approval.question) Text("In ${approval.app}", style = MaterialTheme.typography.labelSmall)
                FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.fillMaxWidth()) {
                    val answers = if (approval.question) approval.choices.map { it to it } else listOf("Deny" to "deny", "Allow" to "allow")
                    answers.forEach { (label, value) ->
                        val primary = value == "allow" || (approval.question && label == answers.first().first)
                        val modifier = Modifier.testTag("computerAnswer-${approval.id}-$value")
                        if (primary) Button(onClick = { send(ComputerRemote.CONTROL, ComputerRemote.answer(approval, value)) }, enabled = canTap, modifier = modifier) { Text(label) }
                        else OutlinedButton(onClick = { send(ComputerRemote.CONTROL, ComputerRemote.answer(approval, value)) }, enabled = canTap, modifier = modifier,
                            colors = ButtonDefaults.outlinedButtonColors(contentColor = ink), border = BorderStroke(1.dp, if (canTap) ink else ink.copy(alpha = .3f))) { Text(label) }
                    }
                }
            }
        }
    }
    if (live != null) ComputerLiveDetails(view, canTap, live, send)
    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), itemVerticalAlignment = Alignment.CenterVertically) {
        Button(onClick = { send(ComputerRemote.CONTROL, ComputerRemote.stop()) }, enabled = enabled && !requests.stopping,
            colors = stopColors(), modifier = Modifier.testTag("computerSheetStop")) { Text("Stop") }
        if (view.paused && !waiting) FilledTonalButton(onClick = { send(ComputerRemote.CONTROL, ComputerRemote.resume()) }, enabled = canTap,
            modifier = Modifier.testTag("computerSheetResume")) { Text("Resume") }
        view.threadId?.let { thread ->
            TextButton(onClick = { onOpenThread(thread) }, modifier = Modifier.testTag("computerRemoteOpen")) { Text("Open thread") }
        }
    }
}

/** While RT Computer Use is idle: start live voice from this phone, or stop its microphone. */
@Composable
private fun ComputerReadyLine(view: ComputerRemote.View, canTap: Boolean, live: ComputerLiveActions, error: String?, onOpen: () -> Unit) {
    val line = error ?: when (live.mic) {
        ComputerMicMode.WAKE -> if (live.silenced) MIC_TAKEN else "Listening for “${view.wakeWord}”"
        ComputerMicMode.STARTING -> "Starting the microphone…"
        ComputerMicMode.VOICE -> "Talking to Rem"
        ComputerMicMode.OFF -> "${ComputerRemote.NAME} is ready"
    }
    ComputerLine(line, if (error != null) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurfaceVariant, MaterialTheme.colorScheme.surfaceVariant,
        "computerReady", "computerReadyStatus", if (live.mic == ComputerMicMode.VOICE || live.mic == ComputerMicMode.WAKE) "Phone mic on" else "", onOpen) {
        when (live.mic) {
            ComputerMicMode.OFF -> LineButton("Talk to Rem", "computerTalk", enabled = canTap, onClick = live.onTalk)
            ComputerMicMode.STARTING -> Unit
            ComputerMicMode.VOICE -> LineButton("Stop talking", "computerTalkStop", ButtonDefaults.filledTonalButtonColors(), onClick = live.onStopTalking)
            ComputerMicMode.WAKE -> LineButton("Stop listening", "computerWakeStop", ButtonDefaults.filledTonalButtonColors()) { live.onWake(false) }
        }
    }
}

@Composable
private fun ComputerReadyDetails(view: ComputerRemote.View, canTap: Boolean, live: ComputerLiveActions, error: String?) {
    SheetTitle("${ComputerRemote.NAME} is ready")
    Text(when (live.mic) {
        ComputerMicMode.WAKE -> if (live.silenced) "$MIC_TAKEN. Listening goes on when it's free."
            else "Say “${view.wakeWord}” and your request, with the screen off too. Nothing you say leaves this phone before the word."
        ComputerMicMode.STARTING -> "Starting the microphone…"
        else -> "Talk to Rem on your computer through this phone."
    }, Modifier.testTag("computerSheetStatus"), style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
    SheetError(error)
    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), itemVerticalAlignment = Alignment.CenterVertically) {
        TalkButton(live, canTap, view)
        if (view.wakeWord.isNotEmpty() && live.mic != ComputerMicMode.VOICE) WakeButton(view, live, canTap)
    }
    ReadUpdates(live)
}

/** Shown while this phone listens or talks, when it has something to say. */
@Composable
private fun ReadUpdates(live: ComputerLiveActions) {
    if (live.mic != ComputerMicMode.OFF) VoiceSwitch(READ_UPDATES, READ_UPDATES_DETAIL, live.readUpdates, "computerReadUpdates", onChange = live.onReadUpdates)
}

private const val MIC_TAKEN = "Another app has the microphone"

@Composable
private fun TalkButton(live: ComputerLiveActions, canTap: Boolean, view: ComputerRemote.View) {
    when (live.mic) {
        ComputerMicMode.VOICE -> FilledTonalButton(onClick = live.onStopTalking, modifier = Modifier.testTag("computerSheetTalkStop")) { Text("Stop talking") }
        ComputerMicMode.STARTING -> OutlinedButton(onClick = {}, enabled = false, modifier = Modifier.testTag("computerSheetTalk")) { Text("Starting…") }
        ComputerMicMode.OFF -> if (view.canStart) Button(onClick = live.onTalk, enabled = canTap, modifier = Modifier.testTag("computerSheetTalk")) { Text("Talk to Rem") }
        ComputerMicMode.WAKE -> Unit
    }
}

@Composable
private fun WakeButton(view: ComputerRemote.View, live: ComputerLiveActions, canTap: Boolean) {
    val listening = live.wakeOn
    TextButton(onClick = { live.onWake(!listening) }, enabled = listening || (canTap && live.mic == ComputerMicMode.OFF),
        modifier = Modifier.testTag("computerWake")) {
        Text(if (listening) "Stop listening for “${view.wakeWord}”" else "Listen for “${view.wakeWord}”", maxLines = 1, overflow = TextOverflow.Ellipsis)
    }
}

/** Live voice in the sheet while Rem works: the queue, Rem's latest reply, this phone's microphone and the screen preview. */
@Composable
private fun ComputerLiveDetails(view: ComputerRemote.View, canTap: Boolean, live: ComputerLiveActions, send: (String, JSONObject) -> Unit) {
    if (view.queue.isNotEmpty()) {
        Surface(color = MaterialTheme.colorScheme.surfaceVariant, contentColor = MaterialTheme.colorScheme.onSurface, shape = MaterialTheme.shapes.small, modifier = Modifier.fillMaxWidth().testTag("computerQueue")) {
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
    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), itemVerticalAlignment = Alignment.CenterVertically) {
        if (view.canStart || live.mic != ComputerMicMode.OFF) TalkButton(live, canTap, view)
        if (view.preview) TextButton(onClick = { live.onPreview(!live.previewShown) }, modifier = Modifier.testTag("computerPreviewToggle")) {
            Text(if (live.previewShown) "Hide screen" else "Show screen")
        }
        if (view.wakeWord.isNotEmpty() && live.wakeOn) WakeButton(view, live, canTap)
    }
    ReadUpdates(live)
    if (live.previewShown && view.preview) {
        val picture = live.preview
        if (picture == null) Text("Waiting for your computer's screen…", style = MaterialTheme.typography.bodySmall,
            modifier = Modifier.testTag("computerPreviewWaiting"))
        else Image(picture, contentDescription = "Your computer's screen", contentScale = ContentScale.Fit,
            modifier = Modifier.fillMaxWidth().heightIn(max = 260.dp).aspectRatio(picture.width.toFloat() / picture.height, matchHeightConstraintsFirst = false)
                .testTag("computerPreview"))
    }
}
