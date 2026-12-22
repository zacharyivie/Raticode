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
import androidx.compose.runtime.setValue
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
 * the computer won't send, open the usual sheet when tapped. [compact], as Rem's conversations show files, lists them
 * as small chips that fetch nothing until tapped, with Show previews to see them as tiles and Hide previews to fold
 * them back.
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
    var previews by rememberSaveable(files.map { it.link.destination }) { mutableStateOf(false) }
    // Previews show more than a chip only for pictures and videos.
    val toggle: @Composable () -> Unit = {
        if (compact && groups.pictures.isNotEmpty()) TextButton(onClick = { previews = !previews }, contentPadding = PaddingValues(horizontal = 8.dp),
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
                LinkedPictureTile(host, file, local(file), source) {
                    if (pictures.any { it.key == file.link.destination }) viewing = file.link.destination else openLink(file)
                }
            }
        }
        if (groups.rows.isNotEmpty()) Column(Modifier.width(IntrinsicSize.Max), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            groups.rows.forEach { file ->
                AttachmentTileView(file.name, file.size, null, FileKinds.previewMode(file.name), sending = false, missing = false,
                    onOpen = { openLink(file) }, wide = true)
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

/** A linked picture or video in the grid: fetched without a tap where the computer allows it, then its thumbnail. */
@Composable
private fun LinkedPictureTile(host: AttachmentHost?, file: RemLinkedFile, local: LiveClient.LiveFile?, source: LinkSource?, onOpen: () -> Unit) {
    val canFetch = host?.canFetchLinks?.invoke() == true
    val refused = host?.linkRefusals?.invoke().orEmpty().contains(ChatLinks.KEY + file.link.destination)
    LaunchedEffect(file.link.destination, canFetch, source) { if (canFetch && source != null && local == null) host?.fetchLink?.invoke(file.link, source, file.size) }
    val held = local != null && FileTransfers.holds(local.direction, local.state)
    val preview = if (held) host?.previews?.invoke()?.get(local!!.id) else null
    LaunchedEffect(local?.id, held, preview == null) { if (held && preview == null) host?.requestPreview?.invoke(local!!.id) }
    val poster = (preview as? MediaPreview.Ready)?.poster
    val bitmap = remember(poster) { poster?.asImageBitmap() }
    val downloading = local != null && local.state in setOf("offered", "receiving")
    val asking = canFetch && source != null && local == null && !refused && file.size <= FileTransfers.MAX_FILE
    AttachmentTileView(file.name, file.size, bitmap, FileKinds.previewMode(file.name), sending = downloading || asking, missing = false,
        onOpen = onOpen, progress = local?.takeIf { downloading }?.let { UploadQueue.progress(it.state, it.bytes, it.size) },
        downloading = downloading, grid = true)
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
