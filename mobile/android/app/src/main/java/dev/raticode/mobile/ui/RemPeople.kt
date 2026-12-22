package dev.raticode.mobile.ui

import androidx.annotation.RequiresApi
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.drawWithContent
import androidx.compose.ui.graphics.BlendMode
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.ColorFilter
import androidx.compose.ui.graphics.ColorMatrix
import androidx.compose.ui.graphics.FilterQuality
import androidx.compose.ui.graphics.CompositingStrategy
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalResources
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.hideFromAccessibility
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.unit.dp
import dev.raticode.mobile.R
import dev.raticode.mobile.live.*
import org.json.JSONObject

/**
 * Several Rems on the phone, as on the desktop (frontend/src/lib/rems.js, RemStrip.jsx): each Rem's picture is Rem's
 * rat face in its own colour, the row of pictures filters the chat, and each added Rem's own reply shows with its name.
 */

/** Colour-only pictures keep the keyed sprite and theme background. */
@Composable
internal fun RemPicture(person: RemPerson, size: Dp = 28.dp) {
    val modifier = Modifier.size(size).clip(CircleShape).testTag("remPicture-${person.picture}")
    val parts = person.pictureParts
    if (parts != null) {
        val resources = LocalResources.current
        val image = remember(parts) { RemPictureArt.image(resources, parts) }
        // Keep enlarged pixels crisp, but sample the whole drawing for tiny badges.
        val enlarged = with(LocalDensity.current) { size.roundToPx() >= 2 * image.width }
        Image(image, null, modifier, filterQuality = if (enlarged) FilterQuality.None else FilterQuality.High)
        return
    }
    val back = if (person.picture == "slate") MaterialTheme.colorScheme.surfaceVariant else LocalRemColors.current.sage
    val filter = remember(person.picture) { Rems.pictureColorMatrix(person.picture)?.let { ColorFilter.colorMatrix(ColorMatrix(it)) } }
    Image(painterResource(R.drawable.rem_picture), null, modifier.background(back), contentScale = ContentScale.Crop, colorFilter = filter)
}

/** A Rem beside its messages, as the desktop chat's Face: that Rem's picture, the default Rem's as well as an added Rem's. */
@Composable
internal fun RemMessageFace(person: RemPerson) {
    Box(Modifier.testTag("remFace-${person.id}")) { RemPicture(person) }
}

/** A Rem's picture and name above the first of a run of its messages. */
@Composable
internal fun RemByline(person: RemPerson) {
    Text(person.name, style = MaterialTheme.typography.labelMedium, color = LocalRemColors.current.muted,
        modifier = Modifier.padding(bottom = 2.dp).testTag("remByline"))
}

/**
 * Every Rem's picture with its name, leading the Rem tab's header as on the desktop (RemStrip.jsx). A Rem with work going,
 * or replying, pulses in its own skin colour ([Rems.skin]), and the number of things it is working on sits over its
 * picture on a dark veil; TalkBack reads the same in words. With several Rems, tapping one shows only its messages and
 * those it was given; tapping it again shows everyone. With only Rem there is nothing to filter, so it isn't a button.
 */
@Composable
internal fun RemPictures(home: RemHome, selected: String?, onSelect: (String?) -> Unit, modifier: Modifier = Modifier) {
    val working = remember(home.tasks) { RemTaskStatus.workingCounts(home.tasks) }
    val replying = buildSet {
        if (home.turnState == "replying") add(Rems.DEFAULT_ID)
        home.lanes.forEach { (id, lane) -> if (lane.replying) add(id) }
    }
    // The pictures swipe sideways when they don't fit, and a soft fade at an edge shows more Rems wait past it.
    val scroll = rememberScrollState()
    val fade = with(LocalDensity.current) { 24.dp.toPx() }
    Row(modifier.graphicsLayer { compositingStrategy = CompositingStrategy.Offscreen }.drawWithContent {
            drawContent()
            if (scroll.canScrollBackward) drawRect(Brush.horizontalGradient(listOf(Color.Transparent, Color.Black), endX = fade), blendMode = BlendMode.DstIn)
            if (scroll.canScrollForward) drawRect(Brush.horizontalGradient(listOf(Color.Black, Color.Transparent), startX = size.width - fade,
                endX = size.width), blendMode = BlendMode.DstIn)
        }.horizontalScroll(scroll).testTag("remStrip"), horizontalArrangement = Arrangement.spacedBy(2.dp),
        verticalAlignment = Alignment.CenterVertically) {
        home.rems.forEach { person ->
            val active = selected == person.id
            val count = working[person.id] ?: 0
            val doing = Rems.workingWords(count)
            val who = if (doing.isEmpty()) person.name else "${person.name}, $doing"
            val label = if (!home.severalRems) who else "$who. " + if (active) "Show every Rem's messages" else "Show only ${person.name}'s messages"
            val shape = RoundedCornerShape(12.dp)
            val tap = if (home.severalRems) Modifier.clickable(role = Role.Button) { onSelect(if (active) null else person.id) } else Modifier
            Column(Modifier.clip(shape).background(if (active) MaterialTheme.colorScheme.primary.copy(alpha = .14f) else Color.Transparent, shape)
                .then(tap).semantics(mergeDescendants = true) { contentDescription = label; this.selected = active }
                .padding(horizontal = 6.dp, vertical = 3.dp).testTag("remStrip-${person.id}"),
                horizontalAlignment = Alignment.CenterHorizontally) {
                RemWorkingPicture(person, count, busy = count > 0 || person.id in replying)
                Text(person.name, style = MaterialTheme.typography.labelSmall, maxLines = 1, overflow = TextOverflow.Ellipsis,
                    fontWeight = if (active) FontWeight.SemiBold else null, modifier = Modifier.widthIn(max = 64.dp).clearAndSetSemantics { })
            }
        }
    }
}

/** One picture in [RemPictures]: a ring in the Rem's skin colour swells and fades while [busy] (still with animations off), and [count] sits over it. */
@Composable
private fun RemWorkingPicture(person: RemPerson, count: Int, busy: Boolean) {
    val skin = Color(0xFF000000.toInt() or Rems.skin(person.picture))
    val still = animationsOff()
    val pulse = if (busy && !still) rememberInfiniteTransition(label = "working").animateFloat(0f, 1f,
        infiniteRepeatable(tween(800), RepeatMode.Reverse), label = "pulse").value else 0f
    Box(Modifier.size(40.dp).testTag("remWorking-${person.id}"), contentAlignment = Alignment.Center) {
        if (busy) Box(Modifier.size(38.dp).graphicsLayer { scaleX = 1f + .14f * pulse; scaleY = 1f + .14f * pulse; alpha = 1f - .65f * pulse }
            .border(2.dp, skin, CircleShape).testTag("remPulse-${person.id}"))
        RemPicture(person, 32.dp)
        // TalkBack already hears the count in the picture's label, so the number itself is hidden from it.
        if (count > 0) Box(Modifier.size(32.dp).background(Color.Black.copy(alpha = .6f), CircleShape).semantics { hideFromAccessibility() }
            .testTag("remCount-${person.id}"), contentAlignment = Alignment.Center) {
            Text(if (count > 99) "99+" else "$count", color = Color.White, fontWeight = FontWeight.Bold, style = MaterialTheme.typography.labelLarge)
        }
    }
}

/** The current filter, or a way back to it after a search result showed everyone. */
@Composable
internal fun RemShowing(home: RemHome, selected: String?, onSelect: (String?) -> Unit, previous: String? = null) {
    val shown = selected?.let { Rems.byId(home.rems, it, home.remsFormer) }
    val back = home.rems.firstOrNull { it.id == previous }
    if (shown == null && back == null) return
    Row(Modifier.padding(horizontal = 16.dp), verticalAlignment = Alignment.CenterVertically) {
        Text("Showing ${shown?.name ?: "everyone"}", style = MaterialTheme.typography.labelMedium, color = LocalRemColors.current.muted)
        if (back != null) TextButton(onClick = { onSelect(back.id) }) { Text("Back to ${back.name}") }
        else TextButton(onClick = { onSelect(null) }, modifier = Modifier.testTag("remShowEveryone")) { Text("Show everyone") }
    }
}

/**
 * Each added Rem replying now in its own lane: its picture, "NAME is replying…", its draft and a Cancel for it, then its
 * replies beside that one ([beside]). While it writes more than one, each names the message it answers ([quote]).
 */
@RequiresApi(29)
@Composable
internal fun RemLaneRows(client: LiveClient, home: RemHome, filter: String?, quote: @Composable (String) -> Unit = {},
                         beside: @Composable (String) -> Unit = {}) {
    val besideOf = home.otherReplies.map { it.remId }.toSet()
    val shown = (home.lanes.filter { (_, lane) -> lane.replying }.keys + besideOf).filter { it != Rems.DEFAULT_ID && (filter == null || filter == it) }
    shown.forEach { id ->
        val lane = home.lanes[id]?.takeIf { it.replying }
        if (lane != null) RemLaneRow(client, home, id, lane, if (id in besideOf) ({ quote(lane.answering) }) else ({}))
        beside(id)
    }
}

@RequiresApi(29)
@Composable
private fun RemLaneRow(client: LiveClient, home: RemHome, id: String, lane: RemLane, quote: @Composable () -> Unit) {
    val person = Rems.byId(home.rems, id, home.remsFormer)
    Row(Modifier.padding(top = 10.dp).testTag("remLane-$id"), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
        RemPicture(person)
        Column(Modifier.weight(1f).padding(top = 3.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            quote()
            if (lane.draftReply.isNotBlank()) ChatMarkdown(lane.draftReply)
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(Rems.laneLine(person, lane), Modifier.weight(1f, fill = false), style = MaterialTheme.typography.bodyMedium,
                    color = LocalRemColors.current.muted)
                if (lane.cancelReply.isNotBlank()) {
                    var tapped by remember(lane.cancelReply) { mutableStateOf(false) }
                    TextButton(onClick = {
                        tapped = true
                        client.desktopAction(RemHome.CANCEL_REPLY, JSONObject().put("message_id", lane.cancelReply).put("rem_id", id))
                    }, enabled = client.connected && !tapped, modifier = Modifier.testTag("remLaneCancel-$id")
                        .semantics { contentDescription = "Cancel ${person.name}'s reply" }) {
                        Text(if (tapped) "Cancelling…" else "Cancel", style = MaterialTheme.typography.labelMedium)
                    }
                }
            }
        }
    }
}

/** Rems whose name starts with what follows "@" at the caret, above the message box; tapping one completes the name. */
@Composable
internal fun RemMentionList(matches: List<RemPerson>, onPick: (RemPerson) -> Unit) {
    if (matches.isEmpty()) return
    Surface(shape = RoundedCornerShape(12.dp), tonalElevation = 3.dp, modifier = Modifier.padding(horizontal = 12.dp).testTag("remMentions")) {
        Column(Modifier.padding(vertical = 4.dp)) {
            matches.take(6).forEachIndexed { index, person ->
                Row(Modifier.fillMaxWidth().heightIn(min = 44.dp).clickable(role = Role.Button) { onPick(person) }
                    .padding(horizontal = 12.dp).testTag("remMention-${person.id}")
                    .semantics { contentDescription = "Send to ${person.name}" },
                    verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    RemPicture(person, 24.dp)
                    Text(person.name, style = if (index == 0) MaterialTheme.typography.titleSmall else MaterialTheme.typography.bodyMedium)
                }
            }
        }
    }
}

/** Send to… beside a routed message's note: [choices] each with its picture; picking one has that Rem answer the message instead. */
@Composable
internal fun RemSendTo(choices: List<RemPerson>, enabled: Boolean, onSend: (String) -> Unit) {
    var open by remember { mutableStateOf(false) }
    Box {
        TextButton(onClick = { open = true }, enabled = enabled, contentPadding = PaddingValues(horizontal = 8.dp, vertical = 0.dp),
            modifier = Modifier.heightIn(min = 32.dp).testTag("remSendTo")) {
            Text("Send to…", style = MaterialTheme.typography.labelMedium)
        }
        DropdownMenu(expanded = open, onDismissRequest = { open = false }) {
            choices.forEach { person ->
                DropdownMenuItem(text = { Text(person.name) }, leadingIcon = { RemPicture(person, 24.dp) },
                    onClick = { open = false; onSend(person.id) }, modifier = Modifier.testTag("remSendTo:${person.id}"))
            }
        }
    }
}
