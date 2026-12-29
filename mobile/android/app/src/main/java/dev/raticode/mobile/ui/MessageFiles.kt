package dev.raticode.mobile.ui

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Icon
import androidx.compose.material3.LocalContentColor
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.draw.clip
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.IntrinsicSize
import androidx.compose.foundation.layout.width
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.runtime.snapshotFlow
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.unit.dp
import dev.raticode.mobile.live.ChatLinks
import dev.raticode.mobile.live.ChatMedia
import dev.raticode.mobile.live.FileKinds
import dev.raticode.mobile.live.FileTransfers
import dev.raticode.mobile.live.LinkSource
import dev.raticode.mobile.live.LiveClient
import dev.raticode.mobile.live.MediaKind
import dev.raticode.mobile.live.MediaPreview
import dev.raticode.mobile.live.RemAttachments
import dev.raticode.mobile.live.RemFile
import dev.raticode.mobile.live.RemLinkedFile
import dev.raticode.mobile.live.RemMessage
import dev.raticode.mobile.live.UploadQueue

/** A picture of a message this phone holds, as the message's picture set shows it. [key] names its tile. */
internal data class SetPicture(val key: String, val fileId: String, val name: String)

/**
 * The files attached to a message, grouped as on the desktop: pictures and videos as a grid of equal tiles, other
 * files as one row each under it, and files that are gone on the computer in one quiet line at the end. Tapping a
 * picture this phone holds opens all the message's pictures it holds, to swipe or step through. [messageId] is set
 * for a Rem chat message, whose files the phone can fetch from the computer.
 */
@OptIn(ExperimentalLayoutApi::class)
@Composable
internal fun MessageAttachments(files: List<RemFile>, messageId: String? = null) {
    val host = LocalAttachments.current
    val fetches = host?.fetches?.invoke().orEmpty()
    val groups = ChatMedia.groupAttachments(files, { it.name }) { fetches[it.id] == RemAttachments.Fetch.Gone }
    val pictures = groups.pictures.filter { ChatMedia.kind(it.name) == MediaKind.IMAGE }.mapNotNull { file ->
        host.localCopy(file.id, messageId != null)?.takeIf { FileTransfers.holds(it.direction, it.state) }?.let { SetPicture(file.id, it.id, file.name) }
    }
    var viewing by remember(files) { mutableStateOf<String?>(null) }
    Column(Modifier.testTag("messageAttachments"), verticalArrangement = Arrangement.spacedBy(6.dp)) {
        if (groups.pictures.isNotEmpty()) FlowRow(Modifier.testTag("attachmentGrid"), horizontalArrangement = Arrangement.spacedBy(6.dp),
            verticalArrangement = Arrangement.spacedBy(6.dp)) {
            groups.pictures.forEach { file ->
                AttachmentTile(file.id, file.name, file.size, messageId = messageId, grid = true,
                    onView = if (ChatMedia.kind(file.name) == MediaKind.IMAGE) ({ viewing = file.id }) else null)
            }
        }
        if (groups.rows.isNotEmpty()) Column(Modifier.width(IntrinsicSize.Max), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            groups.rows.forEach { file -> AttachmentTile(file.id, file.name, file.size, messageId = messageId, wide = true) }
        }
        if (groups.gone.isNotEmpty()) GoneFilesLine(groups.gone.map { it.name })
    }
    viewing?.let { key -> if (host != null) PictureSetViewer(host, pictures, key) { viewing = null } }
}

/**
 * Files a Rem message or a worker's reply links to, grouped like attachments. Linked pictures download by themselves
 * through the same checks as a tapped link, so they show as thumbnails and open as one set; other files, and pictures
 * the computer won't send, open the usual sheet when tapped. A desktop that streams files sends a thumbnail of every
 * one, so they show as tiles at once. With an older desktop [compact], as Rem's conversations show files, lists them as
 * small chips that fetch nothing until tapped. Show previews and Hide previews switch between the two.
 */
@OptIn(ExperimentalLayoutApi::class)
@Composable
internal fun LinkedFileTiles(files: List<RemLinkedFile>, source: LinkSource?, compact: Boolean = false) {
    val links = LocalChatLinks.current
    val host = LocalAttachments.current
    val copies = host?.linkCopies?.invoke().orEmpty()
    val held = host?.files?.invoke().orEmpty()
    fun local(file: RemLinkedFile) = copies[ChatLinks.KEY + file.link.destination]?.let { id -> held.firstOrNull { it.id == id } }
    val groups = ChatMedia.groupAttachments(files, { it.name }) { false }
    val pictures = groups.pictures.filter { ChatMedia.kind(it.name) == MediaKind.IMAGE }.mapNotNull { file ->
        local(file)?.takeIf { FileTransfers.holds(it.direction, it.state) }?.let { SetPicture(file.link.destination, it.id, file.name) }
    }
    var viewing by remember(files) { mutableStateOf<String?>(null) }
    val openLink = { file: RemLinkedFile -> if (source != null) links?.open(file.link, source) }
    val thumbnails = host?.thumbnails?.invoke() == true
    var chosen by rememberSaveable(files.map { it.link.destination }) { mutableStateOf<Boolean?>(null) }
    // Thumbnails need no download, so they show at once where the desktop sends them.
    val previews = chosen ?: thumbnails
    // Without them, previews show more than a chip only for pictures and videos.
    val toggle: @Composable () -> Unit = {
        if (compact && (thumbnails || groups.pictures.isNotEmpty())) TextButton(onClick = { chosen = !previews }, contentPadding = PaddingValues(horizontal = 8.dp),
            modifier = Modifier.heightIn(min = 40.dp).testTag("remFilePreviews").semantics { stateDescription = if (previews) "Expanded" else "Collapsed" }) {
            Icon(if (previews) ThreadIcons.ChevronUp else ThreadIcons.Image, null, Modifier.size(14.dp))
            Spacer(Modifier.width(4.dp))
            Text(if (previews) "Hide previews" else "Show previews", style = MaterialTheme.typography.labelMedium)
        }
    }
    if (compact && !previews) {
        FlowRow(Modifier.testTag("remLinkedFiles"), horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(6.dp),
            itemVerticalAlignment = Alignment.CenterVertically) {
            files.forEach { file ->
                LinkedFileChip(file) { if (pictures.any { it.key == file.link.destination }) viewing = file.link.destination else openLink(file) }
            }
            toggle()
        }
        viewing?.let { key -> if (host != null) PictureSetViewer(host, pictures, key) { viewing = null } }
        return
    }
    Column(Modifier.testTag("remLinkedFiles"), verticalArrangement = Arrangement.spacedBy(6.dp)) {
        if (groups.pictures.isNotEmpty()) FlowRow(Modifier.testTag("attachmentGrid"), horizontalArrangement = Arrangement.spacedBy(6.dp),
            verticalArrangement = Arrangement.spacedBy(6.dp)) {
            groups.pictures.forEach { file ->
                LinkedTile(host, file, local(file), source, grid = true) {
                    if (pictures.any { it.key == file.link.destination }) viewing = file.link.destination else openLink(file)
                }
            }
        }
        if (groups.rows.isNotEmpty()) Column(Modifier.width(IntrinsicSize.Max), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            groups.rows.forEach { file ->
                LinkedTile(host, file, local(file), source, grid = false) { openLink(file) }
            }
        }
        toggle()
    }
    viewing?.let { key -> if (host != null) PictureSetViewer(host, pictures, key) { viewing = null } }
}

/** One linked file as a small chip: its file type's badge and its name. Tapping it opens the file as a tile would. */
@Composable
private fun LinkedFileChip(file: RemLinkedFile, onOpen: () -> Unit) {
    val ink = LocalContentColor.current
    val meta = "${FileKinds.label(file.name)} · ${fileBytes(file.size)}"
    Surface(shape = RoundedCornerShape(8.dp), color = ink.copy(alpha = .07f), border = BorderStroke(1.dp, ink.copy(alpha = .22f)),
        modifier = Modifier.testTag("remFileChip")) {
        Row(Modifier.heightIn(min = 40.dp).clickable(onClickLabel = "Preview", role = Role.Button, onClick = onOpen)
            .semantics { contentDescription = "${file.name}, $meta" }.padding(start = 4.dp, end = 10.dp),
            verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            KindIcon(file.name, Modifier.size(26.dp).clip(RoundedCornerShape(5.dp)))
            Text(file.name, Modifier.widthIn(max = 180.dp), style = MaterialTheme.typography.labelMedium, maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
    }
}

/**
 * A linked file: a picture or video in the [grid], or a row for another file. It is fetched without a tap where the
 * computer allows it, then shows its thumbnail. A row waits for a tap on a desktop that sends no thumbnails.
 */
@Composable
private fun LinkedTile(host: AttachmentHost?, file: RemLinkedFile, local: LiveClient.LiveFile?, source: LinkSource?, grid: Boolean, onOpen: () -> Unit) {
    val thumbnails = host?.thumbnails?.invoke() == true
    val canFetch = host?.canFetchLinks?.invoke() == true && (grid || thumbnails)
    val refused = host?.linkRefusals?.invoke().orEmpty().contains(ChatLinks.KEY + file.link.destination)
    // With thumbnails, also while offline: the phone may have the file's picture from before.
    LaunchedEffect(file.link.destination, canFetch, thumbnails, source) { if ((canFetch || thumbnails) && source != null && local == null) host?.fetchLink?.invoke(file.link, source, file.size) }
    val held = local != null && FileTransfers.holds(local.direction, local.state)
    val drawn = held && (grid || local?.streamed == true)
    val preview = if (drawn) host?.previews?.invoke()?.get(local!!.id) else null
    LaunchedEffect(local?.id, drawn, preview == null) { if (drawn && preview == null) host?.requestPreview?.invoke(local!!.id) }
    val poster = (preview as? MediaPreview.Ready)?.poster
    val bitmap = remember(poster) { poster?.asImageBitmap() }
    val downloading = local != null && local.state in setOf("offered", "receiving")
    val asking = canFetch && source != null && local == null && !refused && (thumbnails || file.size <= FileTransfers.MAX_FILE)
    AttachmentTileView(file.name, file.size, bitmap, FileKinds.previewMode(file.name), sending = downloading || grid && asking, missing = false,
        onOpen = onOpen, progress = local?.takeIf { downloading }?.let { UploadQueue.progress(it.state, it.bytes, it.size) },
        downloading = downloading, grid = grid, wide = !grid)
}

/** The full-screen pictures of one message, opened at [key]'s picture, with Open for the picture shown. */
@Composable
private fun PictureSetViewer(host: AttachmentHost, pictures: List<SetPicture>, key: String, onClose: () -> Unit) {
    val start = pictures.indexOfFirst { it.key == key }
    if (start < 0) { LaunchedEffect(key) { onClose() }; return }
    PictureGalleryViewer(pictures.map { it.name }, start, onClose = onClose,
        ready = { index -> host.files().any { it.id == pictures[index].fileId && FileTransfers.holds(it.direction, it.state) } },
        poster = { index -> (host.previews()[pictures[index].fileId] as? MediaPreview.Ready)?.poster },
        load = { index, done -> host.openImage(pictures[index].fileId, done) }) { index ->
        TextButton(onClick = { onClose(); host.open(pictures[index].fileId, pictures[index].name) }, colors = ViewerButton) { Text("Open in another app") }
    }
}

/** Messages beyond each edge of the screen whose thumbnails load, so they are there when they scroll into view. */
private const val NEARBY = 6

/** Loads the thumbnails of the messages on screen and [NEARBY] either way, as [list] scrolls. [message] is a row's message. */
@androidx.annotation.RequiresApi(29)
@Composable
internal fun NearbyThumbnails(client: LiveClient, list: androidx.compose.foundation.lazy.LazyListState, message: (Int) -> RemMessage?) {
    val at by rememberUpdatedState(message)
    if (client.fileStreams && client.connected) LaunchedEffect(list) {
        snapshotFlow {
            val shown = list.layoutInfo.visibleItemsInfo
            // The rows on screen first, then outward, so what is being read comes first.
            val first = shown.firstOrNull()?.index ?: 0; val last = shown.lastOrNull()?.index ?: -1
            ((1..NEARBY).flatMap { listOf(last + it, first - it) }.reversed() + (first..last)).mapNotNull(at)
        }.collect { messages -> messages.forEach(client::showSoon) }
    }
}
