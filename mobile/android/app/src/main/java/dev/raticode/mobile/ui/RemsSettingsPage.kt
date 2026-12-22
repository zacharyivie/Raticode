package dev.raticode.mobile.ui

import androidx.activity.compose.BackHandler
import androidx.annotation.RequiresApi
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.Saver
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.platform.LocalResources
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.role
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import dev.raticode.mobile.live.*
import org.json.JSONArray
import org.json.JSONObject
import kotlin.random.Random

/**
 * Desktop settings › Rems, as Settings › Rems on the desktop: every Rem, adding one (picture, one-word name, what it's for,
 * its projects and max threads), and changing or removing an added one. The default Rem keeps its name.
 */
@RequiresApi(29)
@Composable
internal fun RemsSettingsPage(client: LiveClient, onBack: () -> Unit) {
    DisposableEffect(Unit) { client.openDesktop(Rems.READ); onDispose { client.openDesktop(null) } }
    BackHandler(onBack = onBack)
    val view = client.desktopViews[Rems.READ] as? RemsSettings
    val busy = Rems.READ in client.desktopBusy || !client.connected
    var selected by rememberSaveable { mutableStateOf(Rems.DEFAULT_ID) }
    var adding by rememberSaveable { mutableStateOf(false) }
    // A Rem just added opens once the desktop answers.
    LaunchedEffect(view?.added) { view?.added?.takeIf { it.isNotBlank() }?.let { selected = it; adding = false } }
    fun change(params: JSONObject) {
        if (!params.has("revision")) params.put("revision", view?.revision ?: 0)
        client.desktopAction(Rems.CHANGE, params)
    }
    Column(Modifier.fillMaxSize().testTag("remsSettings")) {
        Header("Rems", if (busy && client.connected) "Saving…" else "Each Rem works in its own projects", onBack)
        Box(Modifier.weight(1f)) {
            DesktopGate(client, Rems.READ, "Loading your Rems…") {
                if (view != null) Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(16.dp), verticalArrangement = Arrangement.spacedBy(16.dp)) {
                    client.remPictureDrafts.forEach { draft ->
                        key(draft.request) {
                            RejectedPicture(view, draft, busy, offline = !client.connected, onDiscard = { client.discardRemPicture(draft.request) },
                                onSave = { picture, done -> client.saveRemPicture(draft.retry(view, picture), draft.request, done) })
                        }
                    }
                    if (view.pictureQueued) Note("Your picture is queued on this phone. It will be sent when your computer can save it.",
                        Modifier.semantics { liveRegion = LiveRegionMode.Polite }.testTag("remsPictureQueued"))
                    else if (client.remPictureDrafts.isEmpty()) Note("Each Rem is one more coordinator in Rem's chat. Projects no added Rem has go to Rem. Several Rems can share a project.")
                    Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        view.rems.forEach { row ->
                            FilterChip(selected = !adding && row.person.id == selected, onClick = { adding = false; selected = row.person.id },
                                label = { Text(row.person.name) }, leadingIcon = { RemPicture(row.person, 20.dp) },
                                modifier = Modifier.testTag("remsTab-${row.person.id}"))
                        }
                        FilterChip(selected = adding, onClick = { adding = true }, label = { Text("Add a Rem") }, modifier = Modifier.testTag("remsAdd"))
                    }
                    val row = view.rems.firstOrNull { it.person.id == selected } ?: view.rems.firstOrNull()
                    if (adding) AddRemForm(view, busy, offline = !client.connected) { params -> change(params.put("action", "add")) }
                    else if (row != null) key(row.person.id) {
                        fun edit(params: JSONObject) = params.put("action", "edit").put("rem_id", row.person.id)
                        RemForm(client, view, row, busy, onChange = { params -> change(edit(params)) },
                            onSavePicture = { params, done -> client.saveRemPicture(edit(params), onResult = done) },
                            onRemove = { change(JSONObject().put("action", "remove").put("rem_id", row.person.id)); selected = Rems.DEFAULT_ID })
                    }
                }
            }
        }
    }
}

@Composable
private fun PictureLabel(label: String, colour: String?, modifier: Modifier = Modifier) {
    Row(modifier, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        Text(label, style = MaterialTheme.typography.labelLarge)
        if (colour != null) Text(colour.replaceFirstChar { it.uppercase() }, style = MaterialTheme.typography.labelLarge,
            color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.testTag("rems${label}Name"))
    }
}

private val PictureEditorInset = Modifier.padding(horizontal = 20.dp)

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun PicturePicker(pictures: List<String>, selected: String, enabled: Boolean, label: String = "Picture",
                          parts: RemPictureParts? = null, onPick: (String) -> Unit) {
    val colors = MaterialTheme.colorScheme
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        if (label == "Picture") PictureLabel(label, selected)
        BoxWithConstraints {
            val tile = 48.dp
            val gap = if (label == "Picture") 8.dp else 0.dp
            // Keep the two rows balanced when all eight won't fit on one line.
            val columns = if (maxWidth >= tile * 8 + gap * 7) 8 else 4
            // The editor can use its side margins for the outer touch targets.
            val inset = if (label != "Picture" && columns == 4) PictureEditorInset else Modifier
            FlowRow(inset.fillMaxWidth().selectableGroup(), maxItemsInEachRow = columns,
                horizontalArrangement = if (label == "Picture") Arrangement.spacedBy(gap) else Arrangement.SpaceBetween, verticalArrangement = Arrangement.spacedBy(4.dp)) {
                pictures.forEach { picture ->
                    val chosen = picture == selected
                    Box(Modifier.size(tile).selectable(selected = chosen, enabled = enabled, role = Role.RadioButton) { onPick(picture) }
                        .semantics { contentDescription = if (label == "Picture") picture else "$label, $picture" }
                        .testTag("rems$label-$picture"), contentAlignment = Alignment.Center) {
                        Box(Modifier.border(2.dp, if (chosen) colors.primary else Color.Transparent, CircleShape).padding(4.dp)) {
                            if (label == "Background") {
                                val background = Color(RemPictureArt.background(LocalResources.current, picture))
                                Box(Modifier.size(32.dp).background(background, CircleShape).border(1.dp, colors.outlineVariant, CircleShape))
                            } else RemPicture(RemPerson("picture", picture, picture, pictureParts = parts?.copy(fur = picture)), 32.dp)
                        }
                        if (chosen) Icon(ThreadIcons.Check, null, Modifier.align(Alignment.BottomEnd).size(18.dp)
                            .background(colors.primary, CircleShape).padding(2.dp).testTag("rems${label}Check"), tint = colors.onPrimary)
                    }
                }
            }
        }
    }
}

private val PictureDraftSaver = Saver<RemPictureChoice?, List<String>>(
    save = { choice ->
        choice?.parts?.let { listOf(it.face, it.ears, it.fur, it.background) } ?: listOfNotNull(choice?.colour)
    },
    restore = {
        when (it.size) {
            1 -> RemPictureChoice(it[0])
            4 -> RemPictureChoice(RemPictureParts(it[0], it[1], it[2], it[3]))
            else -> null
        }
    },
)

private val PicturePartsSaver = Saver<RemPictureParts?, List<String>>(
    save = { it?.let { p -> listOf(p.face, p.ears, p.fur, p.background) } ?: emptyList() },
    restore = { if (it.size == 4) RemPictureParts(it[0], it[1], it[2], it[3]) else null },
)

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun StartingPictures(draft: RemPictureParts, enabled: Boolean, sources: List<RemPerson>, onPick: (RemPictureParts) -> Unit) {
    val resources = LocalResources.current
    val pictures = remember(resources) { RemPictureArt.startingPictures(resources) }
    FlowRow(PictureEditorInset.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween,
        itemVerticalAlignment = Alignment.CenterVertically) {
        Text("Starting pictures", style = MaterialTheme.typography.labelLarge, modifier = Modifier.padding(vertical = 4.dp))
        if (sources.isNotEmpty()) Box {
            var expanded by remember { mutableStateOf(false) }
            TextButton(onClick = { expanded = true }, enabled = enabled, contentPadding = PaddingValues(horizontal = 6.dp)) {
                Text("Copy from a Rem")
                Icon(ThreadIcons.ChevronDown, null, Modifier.size(18.dp))
            }
            DropdownMenu(expanded = expanded, onDismissRequest = { expanded = false }) {
                sources.forEach { person ->
                    DropdownMenuItem(text = { Text(person.name) }, leadingIcon = { RemPicture(person, 36.dp) },
                        modifier = Modifier.semantics { contentDescription = "${person.name}, ${person.pictureDescription()}" },
                        onClick = {
                            expanded = false
                            onPick(requireNotNull(person.pictureParts))
                        })
                }
            }
        }
    }
    PictureTiles(pictures, draft, enabled, onPick = onPick)
}

@Composable
private fun PictureTiles(pictures: List<Pair<String, RemPictureParts>>, draft: RemPictureParts, enabled: Boolean,
                         part: PicturePart? = null, onPick: (RemPictureParts) -> Unit) {
    val colors = MaterialTheme.colorScheme
    Row(PictureEditorInset.fillMaxWidth().selectableGroup(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        pictures.forEach { (name, parts) ->
            val selected = draft == parts
            val person = RemPerson("picture", name, parts.fur, pictureParts = parts)
            Surface(selected = selected, onClick = { onPick(parts) }, enabled = enabled,
                modifier = Modifier.weight(1f).semantics {
                    role = Role.RadioButton
                    contentDescription = if (part == null) "$name, ${person.pictureDescription()}" else "${part.name}, $name"
                },
                shape = MaterialTheme.shapes.medium,
                color = if (selected) colors.primaryContainer else colors.surface,
                border = if (selected) BorderStroke(2.dp, colors.primary) else BorderStroke(1.dp, colors.outlineVariant)) {
                Column(Modifier.padding(vertical = 4.dp), horizontalAlignment = Alignment.CenterHorizontally,
                    verticalArrangement = Arrangement.spacedBy(2.dp)) {
                    RemPicture(person, 36.dp)
                    Text(name.replaceFirstChar { it.uppercase() }, style = MaterialTheme.typography.labelLarge)
                }
            }
        }
    }
}

private enum class PicturePart {
    Face, Ears, Fur, Background;

    fun value(parts: RemPictureParts) = when (this) {
        Face -> parts.face
        Ears -> parts.ears
        Fur -> parts.fur
        Background -> parts.background
    }

    fun pick(parts: RemPictureParts, value: String) = when (this) {
        Face -> parts.copy(face = value)
        Ears -> parts.copy(ears = value)
        Fur -> parts.copy(fur = value)
        Background -> parts.copy(background = value)
    }

    fun choices(view: RemsSettings) = when (this) {
        Face -> RemPictureParts.faces
        Ears -> RemPictureParts.earShapes
        Fur, Background -> view.pictures
    }
}

@Composable
private fun PictureCategory(part: PicturePart, choices: List<String>, draft: RemPictureParts, enabled: Boolean,
                            locked: Boolean, canShuffle: Boolean, onLock: () -> Unit, onShuffle: () -> Unit,
                            onPick: (RemPictureParts) -> Unit) {
    val label = part.name
    val value = part.value(draft)
    val colour = part == PicturePart.Fur || part == PicturePart.Background
    val colors = MaterialTheme.colorScheme
    Column {
        Row(PictureEditorInset.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            PictureLabel(label, if (colour) value else null, Modifier.weight(1f))
            IconButton(onClick = onShuffle, enabled = enabled && canShuffle) {
                Icon(ThreadIcons.Shuffle, "Shuffle ${label.lowercase()}", Modifier.size(20.dp))
            }
            IconToggleButton(checked = locked, onCheckedChange = { onLock() }, enabled = enabled,
                colors = IconButtonDefaults.iconToggleButtonColors(checkedContainerColor = colors.primary,
                    checkedContentColor = colors.onPrimary)) {
                Icon(if (locked) ThreadIcons.Lock else ThreadIcons.LockOpen, "Lock ${label.lowercase()}", Modifier.size(20.dp))
            }
        }
        if (colour) PicturePicker(choices, value, enabled, label, parts = draft) { onPick(part.pick(draft, it)) }
        else PictureTiles(choices.map { it to part.pick(draft, it) }, draft, enabled, part, onPick)
    }
}

@Composable
private fun PictureUnavailable(offline: Boolean) {
    val message = if (offline) "You're disconnected from your computer. Keep this draft open and reconnect to save it."
        else "Your computer can't save custom pictures right now. Keep this draft open to save it later."
    Text(message,
        style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.error,
        modifier = Modifier.semantics { liveRegion = LiveRegionMode.Polite }.testTag("remsPictureUnavailable"))
}

@Composable
private fun PictureField(view: RemsSettings, colour: String, parts: RemPictureParts?, busy: Boolean, offline: Boolean, saved: RemPerson?,
                         onColour: (String) -> Unit, onSave: (RemPictureChoice, (String?) -> Unit) -> Unit) {
    var editing by rememberSaveable { mutableStateOf(false) }
    Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
        PicturePicker(view.pictures, colour, !busy, parts = parts, onPick = onColour)
        if (view.supportsPictureParts) {
            if (parts != null) Text("${parts.face.replaceFirstChar { it.uppercase() }} face, ${parts.ears} ears, ${parts.background} background",
                style = MaterialTheme.typography.bodyMedium)
            TextButton(onClick = { editing = true },
                enabled = !busy, modifier = Modifier.testTag("remsEditPicture")) { Text("Edit picture") }
        }
    }
    if (editing) {
        val initial = if (saved != null && parts == null && colour in view.pictures && view.supportsColourOnlyPicture)
            RemPictureChoice(colour) else RemPictureChoice(parts ?: view.initialPicture(colour))
        PictureEditor(view, initial, busy, offline, "Edit picture", if (saved == null) "Use picture" else "Save", saved,
            onDismiss = { editing = false }, onSave = onSave)
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun RejectedPicture(view: RemsSettings, draft: RemPictureDraft, busy: Boolean, offline: Boolean,
                             onDiscard: () -> Unit, onSave: (RemPictureChoice, (String?) -> Unit) -> Unit) {
    val person = view.rems.firstOrNull { it.person.id == draft.remId }?.person
    val name = if (draft.adding) draft.name.ifBlank { "a new Rem" } else person?.name
    var reviewing by rememberSaveable { mutableStateOf(false) }
    val picture = draft.picture
    Surface(color = MaterialTheme.colorScheme.surfaceContainerHigh, shape = MaterialTheme.shapes.medium) {
        Column(Modifier.fillMaxWidth().padding(16.dp).testTag("remsPictureDraft"), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Text(when {
                name == null -> "This Rem is no longer listed"
                draft.adding -> "Couldn’t add $name"
                else -> "Couldn’t save $name’s picture"
            }, style = MaterialTheme.typography.titleMedium, modifier = Modifier.semantics { liveRegion = LiveRegionMode.Polite })
            Text("Draft on this phone · ${picture.preview().pictureDescription()}.",
                style = MaterialTheme.typography.bodyMedium)
            if (offline) Text("Reconnect to your computer to review this draft.", style = MaterialTheme.typography.bodyMedium)
            else if (!view.supportsPictureParts) Text("Your computer can’t save custom pictures right now.", style = MaterialTheme.typography.bodyMedium)
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Button(onClick = { reviewing = true }, enabled = !busy && name != null && view.supportsPictureParts,
                    modifier = Modifier.testTag("remsReviewPicture")) { Text("Review picture") }
                TextButton(onClick = onDiscard) { Text("Discard draft") }
            }
        }
    }
    if (reviewing) {
        PictureEditor(view, picture, busy || name == null, offline, if (draft.adding) "New Rem picture" else "Picture for ${name ?: "removed Rem"}",
            if (draft.adding) "Add $name" else "Save", saved = person, onDiscardDraft = onDiscard,
            onDismiss = { reviewing = false }, onSave = onSave)
    }
}

private fun RemPictureChoice.preview() = RemPerson("draft", "", colour, pictureParts = parts)

@Composable
private fun PreviousPicture(picture: RemPictureChoice, selected: Boolean, enabled: Boolean, besidePreview: Boolean, onPick: () -> Unit) {
    val colors = MaterialTheme.colorScheme
    val person = picture.preview()
    val placement = if (besidePreview) Modifier else PictureEditorInset.fillMaxWidth().padding(top = 6.dp)
    Surface(selected = selected, onClick = onPick, enabled = enabled, shape = MaterialTheme.shapes.medium,
        color = if (selected) colors.primaryContainer else colors.surface,
        border = if (selected) BorderStroke(2.dp, colors.primary) else BorderStroke(1.dp, colors.outlineVariant),
        modifier = placement.semantics {
            contentDescription = "Previous picture, ${person.pictureDescription()}"
        }) {
        if (besidePreview) {
            Column(Modifier.padding(10.dp), horizontalAlignment = Alignment.CenterHorizontally,
                verticalArrangement = Arrangement.spacedBy(6.dp)) {
                RemPicture(person, 52.dp)
                Text("Previous picture", style = MaterialTheme.typography.labelMedium)
            }
        } else Row(Modifier.padding(horizontal = 12.dp, vertical = 6.dp), verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            RemPicture(person, 36.dp)
            Text("Previous picture", Modifier.weight(1f), style = MaterialTheme.typography.labelLarge)
            if (selected) Icon(ThreadIcons.Check, null, Modifier.size(20.dp))
        }
    }
}

private fun RemPerson.pictureDescription(): String = pictureParts?.let {
    "${it.face} face, ${it.ears} ears, ${it.fur} fur, ${it.background} background"
} ?: "$picture fur"

@Composable
private fun PicturePreview(person: RemPerson, label: String, size: Dp) {
    Column(horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Box(Modifier.semantics { contentDescription = "$label, ${person.pictureDescription()}" }) {
            RemPicture(person, size)
        }
        Text(label, style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
internal fun PictureEditor(view: RemsSettings, initial: RemPictureChoice, busy: Boolean, offline: Boolean, title: String, saveLabel: String,
                          saved: RemPerson?, onDiscardDraft: (() -> Unit)? = null, random: Random = Random.Default,
                          onDismiss: () -> Unit, onSave: (RemPictureChoice, (String?) -> Unit) -> Unit) {
    // Keep the opening picture separate from the draft. Other settings can advance the revision safely.
    val openingColour = rememberSaveable { saved?.picture.orEmpty() }
    val openingParts by rememberSaveable(stateSaver = PicturePartsSaver) { mutableStateOf(saved?.pictureParts) }
    val changed = saved != null && (openingColour != saved.picture || openingParts != saved.pictureParts)
    val compare = saved != null && (changed || onDiscardDraft != null)
    // A rejected draft can open alongside a different saved picture. Reset returns to that draft.
    val opening by rememberSaveable(stateSaver = PictureDraftSaver) { mutableStateOf<RemPictureChoice?>(initial) }
    var beforeShuffle by rememberSaveable(stateSaver = PictureDraftSaver) { mutableStateOf<RemPictureChoice?>(null) }
    var locked by rememberSaveable { mutableStateOf(emptyList<PicturePart>()) }
    var current by rememberSaveable(stateSaver = PictureDraftSaver) { mutableStateOf<RemPictureChoice?>(initial) }
    val picture = current ?: return
    val selected = picture.parts ?: view.initialPicture(picture.colour)
    val sources = if (saved == null && onDiscardDraft == null) {
        view.rems.mapNotNull { (person) -> person.takeIf { it.isAddedRem && it.pictureParts != null } }
    } else emptyList()
    val previousPicture = saved?.let { person -> view.rems.firstOrNull { it.person.id == person.id }?.previousPicture }
    val supported = view.supportsPictureParts && (picture.parts != null || view.supportsColourOnlyPicture)
    val available = PicturePart.entries.filter { part ->
        part !in locked && part.choices(view).any { it != part.value(selected) }
    }
    fun shuffle(parts: List<PicturePart>) {
        // At most 2 × 2 × 7 × 7 pictures change every requested part.
        val eligible = parts.fold(listOf(selected)) { drafts, part ->
            val alternatives = part.choices(view) - part.value(selected)
            drafts.flatMap { draft -> alternatives.map { part.pick(draft, it) } }
        }
        val unused = eligible.filter { view.pictureMatch(it, saved?.id) == null }
        beforeShuffle = picture
        current = RemPictureChoice(unused.ifEmpty { eligible }.random(random))
    }
    val draft = picture.preview()
    var saving by remember { mutableStateOf(false) }
    var failure by rememberSaveable { mutableStateOf<String?>(null) }
    Dialog(onDismissRequest = { if (!saving) onDismiss() }, properties = DialogProperties(usePlatformDefaultWidth = false)) {
        Surface(Modifier.padding(12.dp).widthIn(max = 400.dp).fillMaxWidth(), shape = MaterialTheme.shapes.extraLarge,
            color = MaterialTheme.colorScheme.surfaceContainerHigh) {
            BoxWithConstraints {
                val compact = maxHeight < 560.dp
                // Keep Reset on the same line as Shuffle on narrow phones.
                val shufflePadding = if (maxWidth < 320.dp) 8.dp else 14.dp
                // Keep all the swatches in view. In a narrow or comparison layout the button scrolls with the choices.
                val besidePreview = !compact && !compare && maxWidth >= 340.dp && LocalDensity.current.fontScale <= 1.2f
                val match = view.pictureMatch(selected, saved?.id)
                // Make room for the hint without shrinking the preview or the colour targets.
                val inset = when {
                    compact -> 8.dp
                    match != null -> 12.dp
                    else -> 16.dp
                }
                Column(Modifier.padding(vertical = inset),
                    verticalArrangement = Arrangement.spacedBy(if (compact || match != null) 4.dp else 6.dp)) {
                    Text(title, modifier = PictureEditorInset, style = MaterialTheme.typography.titleLarge)
                    val size = when {
                        compact -> 56.dp
                        // The copy button adds a full touch target to the Starting pictures heading.
                        compare || sources.isNotEmpty() -> 80.dp
                        else -> 104.dp
                    }
                    val previous = @Composable {
                        if (previousPicture != null && (previousPicture.parts != null || view.supportsColourOnlyPicture)) {
                            PreviousPicture(previousPicture, previousPicture == picture, !saving, besidePreview) {
                                current = previousPicture
                                beforeShuffle = null
                            }
                        }
                    }
                    Row(PictureEditorInset.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceEvenly, verticalAlignment = Alignment.CenterVertically) {
                        if (compare && saved != null) PicturePreview(saved, "Saved", size)
                        PicturePreview(draft, if (compare) "Your draft" else "Preview", size)
                        PicturePreview(draft, "In chat", 28.dp)
                        if (besidePreview) previous()
                    }
                    if (match != null) {
                        Text("${match.name} uses this picture too.", style = MaterialTheme.typography.bodyMedium,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                            modifier = PictureEditorInset.align(Alignment.CenterHorizontally).semantics { liveRegion = LiveRegionMode.Polite })
                    }
                    if (changed) Text("The picture changed. Which one do you want to keep?",
                        style = MaterialTheme.typography.bodyMedium, modifier = PictureEditorInset.semantics { liveRegion = LiveRegionMode.Polite })
                    val actions = @Composable {
                        FlowRow(PictureEditorInset.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                            FilledTonalButton(onClick = { shuffle(available) }, enabled = !saving && available.isNotEmpty(),
                                contentPadding = PaddingValues(horizontal = shufflePadding)) {
                                Icon(ThreadIcons.Shuffle, null, Modifier.size(18.dp))
                                Spacer(Modifier.width(6.dp))
                                Text("Shuffle")
                            }
                            TextButton(onClick = { current = beforeShuffle; beforeShuffle = null }, enabled = !saving && beforeShuffle != null) {
                                Text("Undo shuffle")
                            }
                            TextButton(onClick = { current = opening; beforeShuffle = null }, enabled = !saving && picture != opening) {
                                Text("Reset")
                            }
                        }
                    }
                    if (!compact) actions()
                    HorizontalDivider(PictureEditorInset)
                    Column(Modifier.weight(1f, fill = false).verticalScroll(rememberScrollState())) {
                        if (compact) actions()
                        if (!besidePreview) previous()
                        StartingPictures(selected, !saving, sources) { current = RemPictureChoice(it) }
                        PicturePart.entries.forEach { part ->
                            PictureCategory(part, part.choices(view), selected, !saving, part in locked, part in available,
                                onLock = { locked = if (part in locked) locked - part else locked + part },
                                onShuffle = { shuffle(listOf(part)) }, onPick = { current = RemPictureChoice(it) })
                        }
                    }
                    if (offline || !supported) Box(PictureEditorInset) { PictureUnavailable(offline) }
                    else failure?.let { message ->
                        Text(message, style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.error,
                            modifier = PictureEditorInset.semantics { liveRegion = LiveRegionMode.Polite }.testTag("remsPictureSaveError"))
                    }
                    FlowRow(PictureEditorInset.fillMaxWidth(), horizontalArrangement = Arrangement.End) {
                        TextButton(onClick = {
                            if (changed) onDiscardDraft?.invoke()
                            onDismiss()
                        }, enabled = !saving) { Text(if (changed) "Keep saved" else "Cancel") }
                        Button(onClick = {
                            saving = true
                            failure = null
                            onSave(picture) { error ->
                                saving = false
                                failure = error
                                if (error == null) onDismiss()
                            }
                        }, enabled = !saving && !busy && !offline && supported,
                            modifier = Modifier.testTag("remsPictureSave")) {
                            Text(if (saving) "Saving…" else if (changed) "Save mine" else saveLabel)
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun ProjectChecks(view: RemsSettings, chosen: List<String>, self: String, enabled: Boolean, onChange: (List<String>) -> Unit) {
    Column {
        Text("Enabled projects", style = MaterialTheme.typography.labelLarge)
        if (view.projects.isEmpty()) Note("Open a project in Raticode on your computer first.")
        view.projects.forEach { project ->
            val on = project.id in chosen
            Row(Modifier.fillMaxWidth().heightIn(min = 48.dp).clickable(enabled = enabled, role = Role.Checkbox) {
                onChange(if (on) chosen - project.id else chosen + project.id)
            }.testTag("remsProject-${project.id}"), verticalAlignment = Alignment.CenterVertically) {
                Checkbox(on, null, enabled = enabled)
                Text(project.name, Modifier.weight(1f))
                val others = project.rems.filter { it != self }
                if (others.isNotEmpty()) Text(others.joinToString(", "), style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
        }
    }
}

@Composable
private fun ThreadsStepper(value: Int, enabled: Boolean, onChange: (Int) -> Unit) {
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Text("Max threads", Modifier.weight(1f))
        TextButton(onClick = { onChange(value - 1) }, enabled = enabled && value > 1,
            modifier = Modifier.semantics { contentDescription = "Fewer threads" }) { Text("−") }
        Text("$value", style = MaterialTheme.typography.bodyLarge, modifier = Modifier.testTag("remsThreads"))
        TextButton(onClick = { onChange(value + 1) }, enabled = enabled && value < 16,
            modifier = Modifier.semantics { contentDescription = "More threads" }) { Text("+") }
    }
}

@Composable
private fun SwitchLine(label: String, checked: Boolean, enabled: Boolean, tag: String, onChange: (Boolean) -> Unit) {
    Row(Modifier.fillMaxWidth().heightIn(min = 48.dp), verticalAlignment = Alignment.CenterVertically) {
        Text(label, Modifier.weight(1f))
        Switch(checked, onChange, enabled = enabled, modifier = Modifier.testTag(tag).semantics { contentDescription = label })
    }
}

@Composable
internal fun AddRemForm(view: RemsSettings, busy: Boolean, offline: Boolean = false, onAdd: (JSONObject) -> Unit) {
    var picture by rememberSaveable { mutableStateOf(Rems.suggestPicture(view)) }
    var parts by rememberSaveable(stateSaver = PicturePartsSaver) { mutableStateOf<RemPictureParts?>(null) }
    val blocked = parts != null && (offline || !view.supportsPictureParts)
    var name by rememberSaveable { mutableStateOf("") }
    // A random unused rat name from the desktop, kept while the form is open.
    val suggested by rememberSaveable { mutableStateOf(view.suggestedName) }
    val shown = name.trim().ifBlank { suggested }
    var purpose by rememberSaveable { mutableStateOf("") }
    var projects by rememberSaveable { mutableStateOf(emptyList<String>()) }
    var threads by rememberSaveable { mutableIntStateOf(2) }
    Column(Modifier.testTag("remsAddForm"), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        PictureField(view, parts?.fur ?: picture, parts, busy || blocked, offline, saved = null,
            onColour = { if (parts == null) picture = it else parts = parts?.copy(fur = it) },
            onSave = { choices, done -> parts = choices.parts; done(null) })
        if (blocked) {
            PictureUnavailable(offline)
            TextButton(onClick = { parts = null }) { Text("Discard custom picture") }
        }
        OutlinedTextField(name, { name = it.take(24) }, Modifier.fillMaxWidth().testTag("remsName"), label = { Text("Name") },
            placeholder = if (suggested.isNotBlank()) {{ Text(suggested) }} else null,
            supportingText = { Text("One word. ${if (suggested.isNotBlank()) "Leave it blank to use the name shown. " else ""}Type @${shown.ifBlank { "Name" }} in the chat to talk to it.") },
            singleLine = true)
        OutlinedTextField(purpose, { purpose = it.take(2000) }, Modifier.fillMaxWidth().testTag("remsPurpose"), label = { Text("What it's for") }, minLines = 2)
        ProjectChecks(view, projects, shown, !busy) { projects = it }
        ThreadsStepper(threads, !busy) { threads = it }
        Note("A new Rem starts with self-work off and Rem's models and accounts. Change them after adding it.")
        Button(onClick = {
            val params = view.pictureChange(picture, parts, Rems.newRemName(name, suggested)) ?: return@Button
            onAdd(params.put("instructions", purpose.trim())
                .put("projects", JSONArray(projects)).put("max_threads", threads))
        }, enabled = !busy && !blocked && shown.isNotBlank(), modifier = Modifier.heightIn(min = 48.dp).testTag("remsAddSave")) {
            Text("Add ${shown.ifBlank { "Rem" }}")
        }
    }
}

private data class RemTextDraft(val saved: String, val revision: Int, val text: String, val request: String? = null)

private val RemTextDraftSaver = Saver<RemTextDraft?, List<String>>(
    save = { it?.let { draft -> listOfNotNull(draft.saved, draft.revision.toString(), draft.text, draft.request) } ?: emptyList() },
    restore = { if (it.isEmpty()) null else RemTextDraft(it[0], it[1].toInt(), it[2], it.getOrNull(3)) },
)

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun RemTextField(field: String, label: String, saved: String, revision: Int, busy: Boolean,
                         lastRemEdit: String, onSave: (JSONObject) -> String) {
    val name = field == "name"
    val tag = if (name) "remsName" else "remsPurpose"
    var draft by rememberSaveable(stateSaver = RemTextDraftSaver) { mutableStateOf<RemTextDraft?>(null) }
    val edit = draft
    // Even an exact match in a poll is not a receipt for this draft.
    val acknowledged = edit != null && edit.request == lastRemEdit && revision > edit.revision &&
        saved == (if (name) edit.text.trim().trimStart('@') else edit.text.trim())
    if (acknowledged) SideEffect { draft = null }
    val value = if (edit == null || acknowledged) saved else edit.text
    val conflict = edit != null && edit.saved != saved && value != saved
    val canSave = !busy && (!name || value.isNotBlank()) && value.trim() != saved
    fun save() {
        // Unrelated changes are safe. A conflict requires the explicit button below
        // and can only replace the revision shown with that button.
        val request = onSave(JSONObject().put(field, value.trim()).put("revision", revision))
        draft = edit?.copy(request = request)
    }
    Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
        OutlinedTextField(value, {
            val text = it.take(if (name) 24 else 2000)
            draft = if (text == saved) null else edit?.copy(text = text, request = null) ?: RemTextDraft(saved, revision, text)
        }, Modifier.fillMaxWidth().testTag(tag),
            label = { Text(if (conflict) "$label (your draft)" else label) },
            singleLine = name, minLines = if (name) 1 else 2, maxLines = if (name) 1 else 6)
        if (conflict) {
            Column(Modifier.fillMaxWidth().semantics { liveRegion = LiveRegionMode.Polite }.testTag("${tag}Conflict")) {
                Text(if (name) "Name changed elsewhere" else "Instructions changed elsewhere",
                    style = MaterialTheme.typography.labelLarge, color = MaterialTheme.colorScheme.primary)
                Text(saved.ifEmpty { "No saved instructions" }, style = MaterialTheme.typography.bodyMedium)
                FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    OutlinedButton(onClick = { draft = null }, enabled = !busy) { Text("Keep saved") }
                    Button(onClick = ::save, enabled = canSave) { Text("Save draft") }
                }
            }
        } else if (value.trim() != saved && (!name || value.isNotBlank())) {
            TextButton(onClick = ::save, enabled = canSave, modifier = if (name) Modifier.testTag("remsRename") else Modifier) {
                Text(if (name) "Rename to ${value.trim()}" else "Save")
            }
        }
    }
}

@RequiresApi(29)
@Composable
internal fun RemForm(client: LiveClient, view: RemsSettings, row: RemSettingsRow, busy: Boolean, onChange: (JSONObject) -> Unit,
                     onSavePicture: (JSONObject, (String?) -> Unit) -> Unit, onRemove: () -> Unit,
                     onSaveText: (JSONObject) -> String = { client.saveRemText(row.person.id, it) }) {
    val person = row.person
    var confirming by remember { mutableStateOf(false) }
    var askingApproval by remember(person.id) { mutableStateOf(false) }
    Column(Modifier.testTag("remsForm-${person.id}"), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            RemPicture(person, 44.dp)
            Text(if (row.running > 0) "${row.running} running" else "Nothing running", style = MaterialTheme.typography.bodyMedium)
        }
        if (person.isDefault) {
            OutlinedTextField(person.name, {}, Modifier.fillMaxWidth().testTag("remsName"), label = { Text("Name") },
                singleLine = true, enabled = false, supportingText = {
                    Text("The default Rem is always named Rem. It routes requests to the Rem that fits and answers the rest.")
                })
        } else {
            RemTextField("name", "Name", person.name, view.revision, busy, client.lastRemEdit, onSaveText)
            PictureField(view, person.picture, person.pictureParts, busy, offline = !client.connected, saved = person,
                onColour = { view.pictureChange(it)?.let(onChange) },
                onSave = { choices, done ->
                    val params = view.pictureChange(choices)
                    if (params == null) done("Your computer can't save custom Rem pictures right now.")
                    else onSavePicture(params.put("revision", view.revision), done)
                })
            RemTextField("instructions", "What ${person.name} is for", row.instructions, view.revision, busy, client.lastRemEdit, onSaveText)
            Rems.ticketsGoToLine(row, view.rems)?.let { Note(it, Modifier.testTag("remsTicketsGoTo")) }
        }
        ProjectChecks(view, row.projects, person.name, !busy) { onChange(JSONObject().put("projects", JSONArray(it))) }
        if (row.hiddenProjects > 0) Note("Also has ${row.hiddenProjects} ${if (row.hiddenProjects == 1) "project" else "projects"} this phone can't see. Saving here keeps them.")
        ThreadsStepper(row.maxThreads, !busy) { onChange(JSONObject().put("max_threads", it)) }
        SwitchLine("Self-work", row.selfWork, !busy, "remsSelfWork") { onChange(JSONObject().put("enabled", it)) }
        SwitchLine("Pull backlog tickets when threads are free", row.pullBacklog, !busy, "remsPull") { onChange(JSONObject().put("auto_pull_backlog", it)) }
        // Only from a desktop that has it; on by default there.
        row.retryBlocked?.let { on ->
            SwitchLine("Retry blocked tasks", on, !busy, "remsRetryBlocked") { onChange(JSONObject().put("retry_blocked", it)) }
        }
        // Turning it on asks first, as on the computer; the desktop refuses it without confirm_auto_approve.
        SwitchLine("Approve its own backlog tickets", row.approveOwn || askingApproval, !busy, "remsApprove") { on ->
            if (on) askingApproval = true else if (askingApproval) askingApproval = false else onChange(Rems.approveOwnParams(false))
        }
        if (askingApproval && !row.approveOwn) Column(Modifier.testTag("remsApproveConfirm"), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(Rems.approveOwnQuestion(person.name), style = MaterialTheme.typography.titleSmall)
            Text(Rems.approveOwnWarning(person.name), style = MaterialTheme.typography.bodyMedium)
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Button(onClick = { askingApproval = false; onChange(Rems.approveOwnParams(true)) }, enabled = !busy,
                    modifier = Modifier.testTag("remsApproveTurnOn")) { Text("Turn on") }
                TextButton(onClick = { askingApproval = false }, modifier = Modifier.testTag("remsApproveKeepAsking")) { Text("Keep asking me") }
            }
        }
        // Only a desktop that sends the list has fallback providers.
        row.fallbackProviders?.let { listed ->
            FallbackProviders(view, row, listed, client.providers, busy, enabled = client.connected && client.desktopControl,
                onSave = { onChange(RemFallbacks.listParams(it)) },
                onStop = { client.desktopAction(Rems.CHANGE, RemFallbacks.stopParams(person.id)) })
        }
        if (person.isDefault) Note("Rem's models, accounts and objectives are in Desktop settings and Rem self-work.")
        else {
            Note("${person.name}'s objectives are on the Rem self-work page: pick ${person.name} at the top.")
            ModelLines(client, view, row, busy, onChange)
            if (confirming) Column(Modifier.testTag("remsRemoveQuestion"), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(Rems.removeQuestion(row))
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Button(onClick = { confirming = false; onRemove() }, enabled = !busy, colors = ButtonDefaults.buttonColors(containerColor = MaterialTheme.colorScheme.error),
                        modifier = Modifier.testTag("remsRemoveConfirm")) { Text("Remove ${person.name}") }
                    TextButton(onClick = { confirming = false }) { Text("Cancel") }
                }
            } else TextButton(onClick = { confirming = true }, enabled = !busy, modifier = Modifier.testTag("remsRemove")) { Text("Remove ${person.name}…") }
        }
    }
}

/**
 * An added Rem's chat and work provider, model and effort in the threads' picker ([ModelControls]), and its account per
 * provider. "Same as Rem" follows Rem's, named under it; "Its own" starts from what that ran, as on the desktop.
 */
@RequiresApi(29)
@Composable
private fun ModelLines(client: LiveClient, view: RemsSettings, row: RemSettingsRow, busy: Boolean, onChange: (JSONObject) -> Unit) {
    val choices = listOf("" to "Same as Rem", "own" to "Its own")
    fun config(change: Map<String, String>, accounts: Map<String, String> = row.accounts) = JSONObject().put("config", JSONObject().apply {
        (row.config + change).forEach { (key, value) -> if (value.isNotBlank()) put(key, value) }
        val chosen = accounts.filterValues { it.isNotBlank() }
        if (chosen.isNotEmpty()) put("provider_accounts", JSONObject(chosen))
    })
    for ((label, keys) in listOf("Work" to Triple("provider", "model", "effort"), "Chat" to Triple("chat_provider", "chat_model", "chat_effort"))) {
        val (providerKey, modelKey, effortKey) = keys
        val provider = row.config[providerKey].orEmpty()
        val inherited = Rems.inherited(view.defaults, row.config, chat = providerKey == "chat_provider")
        fun pick(p: String, m: String, e: String) = onChange(config(mapOf(providerKey to p, modelKey to m, effortKey to e)))
        Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                // The menu's button fills its box, so the box is sized to its text and kept at the right; a weighted label
                // beside a full-width menu got no room and broke one letter per line.
                Text(label, Modifier.weight(1f).padding(end = 12.dp))
                ChoiceMenu(if (provider.isBlank()) "Same as Rem" else "Its own", "$label provider", choices, if (provider.isBlank()) "" else "own",
                    Modifier.width(IntrinsicSize.Max).testTag("remsProvider-$providerKey"), enabled = !busy) { choice ->
                    if (choice.isBlank()) pick("", "", "")
                    else if (provider.isBlank()) Rems.startOwn(inherited, client.providers.keys.firstOrNull())?.let { pick(it.provider, it.model, it.effort) }
                }
            }
            if (provider.isBlank()) Rems.inheritedLine(inherited, view.providers).takeIf { it.isNotBlank() }?.let {
                Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.testTag("remsInherited-$providerKey"))
            }
            if (provider.isNotBlank()) ModelControls(client, provider, row.config[modelKey].orEmpty(), row.config[effortKey].orEmpty(), !busy) { p, m, e -> pick(p, m, e) }
        }
    }
    if (view.accounts.isNotEmpty()) Column {
        Text("Coding agent accounts", style = MaterialTheme.typography.labelLarge)
        view.accounts.forEach { choice ->
            val current = row.accounts[choice.provider].orEmpty()
            val options = listOf("" to "Same as Rem", "auto" to "Choose by usage") + choice.accounts.map { it to it }
            Row(Modifier.fillMaxWidth().heightIn(min = 48.dp), verticalAlignment = Alignment.CenterVertically) {
                Text(choice.label, Modifier.weight(1f).padding(end = 12.dp))
                ChoiceMenu(options.firstOrNull { it.first == current }?.second ?: current, "${choice.label} account", options, current,
                    Modifier.width(IntrinsicSize.Max), enabled = !busy) {
                    onChange(config(emptyMap(), row.accounts + (choice.provider to it)))
                }
            }
        }
    }
}

/**
 * A Rem's ordered fallback providers, as the desktop's Fallback providers group: the fallback standing in now with Stop using
 * fallback model, or why its self-work stopped; then each fallback's provider and model with move up, move down and
 * Remove, and Add a fallback provider up to the desktop's limit. Each change saves the whole list.
 */
@Composable
internal fun FallbackProviders(view: RemsSettings, row: RemSettingsRow, listed: List<RemFallbackEntry>,
                              catalog: Map<String, List<String>>, busy: Boolean, enabled: Boolean,
                              onSave: (List<RemFallbackEntry>) -> Unit, onStop: () -> Unit) {
    val name = row.person.name
    val state = row.fallback
    val now = rememberMinuteClock()
    val canChange = enabled && !busy
    fun choicesFor(editing: Int? = null) = RemFallbacks.choices(view, catalog, listed, row.config, editing, row.workModel)
    val choices = choicesFor()
    var adding by remember(row.person.id, listed) { mutableStateOf(false) }
    Column(Modifier.fillMaxWidth().testTag("remsFallbacks"), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Column {
            Text("Fallback providers", style = MaterialTheme.typography.labelLarge)
            Text(RemFallbacks.summary(state, listed, view.providers), style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.testTag("remsFallbacksSummary"))
        }
        Note(RemFallbacks.explanation(name, view.fallbackHours))
        if (state != null) {
            val (ink, fill) = toneColors(PillTone.WAIT)
            Surface(color = fill, shape = MaterialTheme.shapes.small, modifier = Modifier.fillMaxWidth().testTag("remsFallbackState")) {
                Column(Modifier.padding(start = 12.dp, end = 4.dp, top = 8.dp, bottom = if (state.onFallback) 0.dp else 8.dp)) {
                    Text(if (state.onFallback) RemFallbacks.fallbackLine(state, now) else state.text, style = MaterialTheme.typography.bodySmall, color = ink,
                        modifier = Modifier.padding(end = 8.dp))
                    if (state.onFallback) TextButton(onClick = onStop, enabled = canChange, colors = ButtonDefaults.textButtonColors(contentColor = ink),
                        modifier = Modifier.align(Alignment.End).heightIn(min = 48.dp).testTag("remsFallbackStop")) { Text(RemFallbacks.STOP_BUTTON) }
                }
            }
        }
        if (listed.isEmpty() && !adding) Text("No fallback providers.", style = MaterialTheme.typography.bodyMedium)
        listed.forEachIndexed { index, entry ->
            key(row.person.id, index, entry) {
                FallbackRow(index, listed.size, entry, choicesFor(index), canChange,
                    onChange = { next -> onSave(listed.mapIndexed { at, item -> if (at == index) next else item }) },
                    onMove = { step -> onSave(RemFallbacks.move(listed, index, step)) },
                    onRemove = { onSave(listed.filterIndexed { at, _ -> at != index }) })
            }
        }
        if (listed.size < view.fallbackMax && choices.isNotEmpty()) {
            if (adding) {
                val alternatives = choices.filter { it.reserved.isEmpty() }
                val complete = alternatives.filter { it.models.isNotEmpty() }
                val start = complete.firstOrNull { it.ready == true } ?: complete.firstOrNull()
                    ?: alternatives.firstOrNull { it.ready == true } ?: alternatives.firstOrNull() ?: choices.first()
                FallbackRow(listed.size, listed.size, start.first(), choices, canChange,
                    onChange = { adding = false; onSave(listed + it) }, onRemove = { adding = false })
            } else TextButton(onClick = {
                val ready = RemFallbacks.readyAlternative(choices, listed)
                if (ready == null) adding = true else onSave(listed + ready)
            }, enabled = canChange, modifier = Modifier.heightIn(min = 48.dp).testTag("remsFallbackAdd")) {
                Icon(ThreadIcons.Plus, null, Modifier.size(16.dp)); Spacer(Modifier.width(6.dp)); Text("Add a fallback provider")
            }
        }
    }
}

/** A new row stays local until Save. So does a provider change when its default model is already listed. */
@Composable
private fun FallbackRow(index: Int, count: Int, entry: RemFallbackEntry, choices: List<FallbackChoice>, enabled: Boolean,
                        onChange: (RemFallbackEntry) -> Unit, onMove: ((Int) -> Unit)? = null, onRemove: () -> Unit) {
    val place = index + 1
    val adding = index == count
    var draft by remember { mutableStateOf(entry) }
    var confirm by remember { mutableStateOf(adding) }
    val choice = choices.firstOrNull { it.provider == draft.provider }
    val next = draft.normalized()
    val valid = choice?.allows(next.model) == true
    fun commit() {
        if (!enabled || !valid) return
        if (adding || next != entry) onChange(next)
        confirm = false
    }
    if (index > 0) HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
    Column(Modifier.fillMaxWidth().testTag("remsFallback-$index"), verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            Text("$place.", style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant,
                modifier = Modifier.width(24.dp))
            ChoiceMenu(choice?.label ?: draft.provider, "Fallback $place provider",
                choices.map { it.provider to when (it.ready) {
                    true -> "${it.label} · Ready"
                    false -> "${it.label} · Unavailable"
                    null -> it.label
                } },
                draft.provider, Modifier.weight(1f).wrapContentWidth(Alignment.Start).width(IntrinsicSize.Max)
                    .testTag("remsFallbackProvider-$index"), enabled = enabled) { picked ->
                if (picked != draft.provider) {
                    val selected = choices.first { it.provider == picked }
                    if (confirm || !selected.allows("")) {
                        draft = selected.first()
                        confirm = true
                    } else onChange(selected.first())
                }
            }
            if (!confirm && onMove != null) {
                IconButton(onClick = { onMove(-1) }, enabled = enabled && index > 0,
                    modifier = Modifier.semantics { contentDescription = "Move fallback $place up" }.testTag("remsFallbackUp-$index")) {
                    Icon(ThreadIcons.ChevronUp, null, Modifier.size(18.dp))
                }
                IconButton(onClick = { onMove(1) }, enabled = enabled && index < count - 1,
                    modifier = Modifier.semantics { contentDescription = "Move fallback $place down" }.testTag("remsFallbackDown-$index")) {
                    Icon(ThreadIcons.ChevronDown, null, Modifier.size(18.dp))
                }
                IconButton(onClick = onRemove, enabled = enabled,
                    modifier = Modifier.semantics { contentDescription = "Remove fallback $place" }.testTag("remsFallbackRemove-$index")) {
                    Icon(ThreadIcons.Close, null, Modifier.size(18.dp))
                }
            }
        }
        val field = Modifier.fillMaxWidth().padding(start = 24.dp).testTag("remsFallbackModel-$index")
        if (choice != null && !choice.typed) {
            ChoiceMenu(if (valid) draft.model.ifBlank { "Default model" } else "Choose a model", "Fallback $place model",
                choice.models.map { it to it.ifBlank { "Default model" } }, draft.model,
                field.wrapContentWidth(Alignment.Start).width(IntrinsicSize.Max), enabled) { picked ->
                if (confirm) draft = draft.copy(model = picked)
                else if (picked != entry.model) onChange(entry.copy(model = picked))
            }
        } else {
            var focused by remember { mutableStateOf(false) }
            val focus = LocalFocusManager.current
            OutlinedTextField(draft.model, { draft = draft.copy(model = it.take(120)) },
                field.onFocusChanged { if (focused && !it.isFocused && !confirm) commit(); focused = it.isFocused },
                label = { Text("Fallback $place model") }, singleLine = true, enabled = enabled,
                placeholder = { Text(if (choice?.allows("") == true) "Default model" else "Enter a model name") },
                keyboardOptions = KeyboardOptions(imeAction = ImeAction.Done), keyboardActions = KeyboardActions(onDone = {
                    focus.clearFocus()
                }))
        }
        if (!valid) Note(when {
            choice?.reserved?.contains(next.model) == true -> "Choose a named model different from the work model."
            choice?.used?.contains(next.model) == true -> "Already listed. Choose another model or provider."
            else -> "Choose an available model or provider."
        })
        if (confirm) Row(Modifier.align(Alignment.End), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            TextButton(onClick = { if (adding) onRemove() else { draft = entry; confirm = false } }) { Text("Cancel") }
            Button(onClick = { commit() }, enabled = enabled && valid, modifier = Modifier.testTag("remsFallbackSave-$index")) { Text("Save fallback") }
        }
    }
}
