package dev.raticode.mobile.open

import android.content.Intent
import android.net.Uri
import android.os.Build
import android.media.MediaDataSource
import android.os.Bundle
import android.os.ParcelFileDescriptor
import android.provider.OpenableColumns
import android.system.Os
import android.system.OsConstants
import androidx.activity.ComponentActivity
import androidx.activity.SystemBarStyle
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.annotation.RequiresApi
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.MoreVert
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.IconToggleButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.unit.dp
import dev.raticode.mobile.data.OpenedFiles
import dev.raticode.mobile.live.FileExplorer
import dev.raticode.mobile.live.FileKinds
import dev.raticode.mobile.live.ChatMedia
import dev.raticode.mobile.live.FileViewer
import dev.raticode.mobile.live.PdfSource
import dev.raticode.mobile.ui.CodeLines
import dev.raticode.mobile.ui.Header
import dev.raticode.mobile.ui.PdfView
import dev.raticode.mobile.ui.PictureView
import dev.raticode.mobile.ui.ProblemCard
import dev.raticode.mobile.ui.RaticodeTheme
import dev.raticode.mobile.ui.TextContent
import dev.raticode.mobile.ui.ThreadIcons
import dev.raticode.mobile.ui.VideoPlayerDialog
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/**
 * Shows a file another app opened with Raticode: a web page, PDF, picture, SVG, video, sound, Markdown, text or code
 * ([OpenTypes.kinds]). It runs in that app's task, where Android's one-time read grant for the file's `content://` address
 * holds, and reads only that file. A file can be any size: video, sound, PDFs and pictures are read from their place as
 * they show ([OpenedFile.Ready.file]). Raticode keeps no copy, beyond a nameless temporary one while it shows a file from
 * an app that can only send it from start to end.
 * When Raticode is the phone's default app for a type, Open on a file Rem or the computer sent lands here too, with the
 * copy Raticode just handed out ([OpenedFiles.handedOut]); every other file of Raticode's own is refused. Such a copy is
 * Raticode's own data: the app lock counts this screen while it shows one ([ownFile]), and the copy is refused, and the
 * bytes dropped, whenever the app lock or child lock is on, checked on reading and every time the screen comes back.
 *
 * What it shows is untrusted. A web page or SVG is drawn with JavaScript, network loads and file access off (WebPreview),
 * the same as a web page from your computer's files. The screen has no Ask Rem and nothing here reaches Rem, a
 * thread, the computer or the browser's tabs.
 */
class OpenFileActivity : ComponentActivity() {
    /** Showing a copy Raticode handed out, not another app's file. Set before the screen starts, so the app lock counts it. */
    var ownFile = false
        private set
    private var locked by mutableStateOf(false)

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val uri = intent?.takeIf { it.action == Intent.ACTION_VIEW }?.data
        if (Build.VERSION.SDK_INT < 29 || uri == null) { finish(); return }
        ownFile = OpenedFiles.handedOut.contains(uri.toString())
        locked = raticodeLocked()
        enableEdgeToEdge(
            statusBarStyle = SystemBarStyle.dark(android.graphics.Color.TRANSPARENT),
            navigationBarStyle = SystemBarStyle.dark(android.graphics.Color.TRANSPARENT),
        )
        val type = intent.type
        setContent { RaticodeTheme { OpenedFileScreen(uri, type, ownFile, locked, onClose = ::finish) } }
    }

    override fun onResume() {
        super.onResume()
        locked = raticodeLocked()
    }

    private fun raticodeLocked() =
        dev.raticode.mobile.applock.AppLockRuntime.locked(this) || dev.raticode.mobile.childlock.ChildLockRuntime.locked(this)
}

/** What the screen has read: the file, or why it can't show it. */
internal sealed interface OpenedFile {
    data object Loading : OpenedFile
    data class Problem(val name: String, val message: String) : OpenedFile
    /** Text is in [bytes], at most its start; any other kind is read from the open [file]. */
    data class Ready(val name: String, val viewer: FileViewer, val bytes: ByteArray = ByteArray(0), val file: ParcelFileDescriptor? = null) : OpenedFile {
        /** Lets go of the file: nothing of it stays in memory or open. Viewers hold descriptors of their own while they show. */
        fun drop() { bytes.fill(0); runCatching { file?.close() } }
    }
}

/** Opens the file at [uri] for the viewer, on the IO thread: its name, the viewer for it, and its content, or why not. */
@RequiresApi(29)
internal suspend fun readOpened(context: android.content.Context, uri: Uri, type: String?, ownFile: Boolean, locked: Boolean): OpenedFile = withContext(Dispatchers.IO) {
    if (!OpenTypes.readableFrom(uri.scheme, uri.authority, context.packageName, handedOut = ownFile, locked = locked)) {
        return@withContext OpenedFile.Problem("File",
            if (ownFile) LOCKED_NOTE else "Raticode only opens files shared with it by another app. Open this file from a file manager.")
    }
    val resolver = context.contentResolver
    var name = uri.lastPathSegment?.substringAfterLast('/')?.take(200).orEmpty()
    runCatching {
        resolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use { cursor ->
            if (cursor.moveToFirst()) {
                cursor.getColumnIndex(OpenableColumns.DISPLAY_NAME).takeIf { it >= 0 && !cursor.isNull(it) }?.let { name = cursor.getString(it).take(200) }
            }
        }
    }
    val shown = name.ifBlank { "File" }
    val mime = type ?: runCatching { resolver.getType(uri) }.getOrNull()
    val viewer = OpenTypes.viewer(mime, name) ?: return@withContext OpenedFile.Problem(shown, "Raticode can't show this kind of file.")
    try {
        if (FileExplorer.readsText(viewer)) resolver.openInputStream(uri)?.use { input -> OpenedFile.Ready(shown, viewer, bytes = readAtMost(input, OpenTypes.MAX_TEXT_BYTES.toLong())) }
        else seekable(context, uri)?.let { OpenedFile.Ready(shown, viewer, file = it) }
    } catch (_: SecurityException) {
        OpenedFile.Problem(shown, "Raticode wasn't allowed to read this file. Open it again from the app that has it.")
    } catch (_: Exception) {
        null
    } ?: OpenedFile.Problem(shown, "This file couldn't be read.")
}

/**
 * The file at [uri] open for reading in any order. An app that can only send a file from start to end has it copied, a
 * piece at a time, to a temporary file with no name, which is gone when it is closed.
 */
@RequiresApi(29)
private fun seekable(context: android.content.Context, uri: Uri): ParcelFileDescriptor? {
    val direct = try { context.contentResolver.openFileDescriptor(uri, "r") } catch (_: java.io.FileNotFoundException) { null }
    if (direct != null && runCatching { Os.lseek(direct.fileDescriptor, 0, OsConstants.SEEK_CUR) }.isSuccess) return direct
    direct?.close()
    val input = context.contentResolver.openInputStream(uri) ?: return null
    val copy = java.io.File.createTempFile("shown", null, context.cacheDir)
    try {
        input.use { from -> copy.outputStream().use { from.copyTo(it, 256 * 1024) } }
        return ParcelFileDescriptor.open(copy, ParcelFileDescriptor.MODE_READ_ONLY)
    } finally { copy.delete() }
}

/** Reads an open file by place, so players and decoders sharing it never move each other's position. Closes [file]. */
private class DescriptorSource(private val file: ParcelFileDescriptor) : MediaDataSource() {
    override fun getSize(): Long = Os.fstat(file.fileDescriptor).st_size
    override fun readAt(position: Long, buffer: ByteArray, offset: Int, size: Int): Int {
        if (size == 0) return 0
        val count = try { Os.pread(file.fileDescriptor, buffer, offset, size, position) } catch (failure: android.system.ErrnoException) { throw java.io.IOException(failure) }
        return if (count == 0) -1 else count
    }
    fun input(): java.io.InputStream = object : java.io.InputStream() {
        private var at = 0L
        override fun read(): Int { val one = ByteArray(1); return if (read(one, 0, 1) < 0) -1 else one[0].toInt() and 0xff }
        override fun read(b: ByteArray, off: Int, len: Int): Int = readAt(at, b, off, len).also { if (it > 0) at += it }
    }
    override fun close() = file.close()
}

private const val WHOLE_PICTURE = 32L * 1024 * 1024
private const val LOCKED_NOTE = "Raticode is locked. Unlock it, then open this file again."

/** Up to [limit] bytes, plus one more when the stream goes on, so a caller can tell it was too long. */
internal fun readAtMost(input: java.io.InputStream, limit: Long): ByteArray {
    val out = java.io.ByteArrayOutputStream()
    val buffer = ByteArray(64 * 1024)
    var total = 0L
    while (true) {
        val count = input.read(buffer)
        if (count < 0) break
        out.write(buffer, 0, count)
        total += count
        if (total > limit) break
    }
    return out.toByteArray()
}

@RequiresApi(29)
@Composable
private fun OpenedFileScreen(uri: Uri, type: String?, ownFile: Boolean, locked: Boolean, onClose: () -> Unit) {
    val context = androidx.compose.ui.platform.LocalContext.current
    var opened by remember { mutableStateOf<OpenedFile>(OpenedFile.Loading) }
    // Raticode's own copy is read again once unlocked, and dropped the moment a lock is found on.
    LaunchedEffect(uri, locked) {
        (opened as? OpenedFile.Ready)?.takeIf { ownFile && locked }?.drop()
        opened = if (ownFile && locked) OpenedFile.Problem("File", LOCKED_NOTE) else readOpened(context, uri, type, ownFile, locked)
    }
    val shown = opened
    DisposableEffect(shown) { onDispose { (shown as? OpenedFile.Ready)?.drop() } }
    OpenedFileView(shown, if (ownFile) "Opened from Raticode. Stays on this phone" else "Opened from another app. Stays on this phone",
        onClose, edgeToEdge = true)
}

/**
 * The file [current] full screen, with the viewer for its kind: pictures, PDFs, video and sound, or text, code, Markdown,
 * HTML and SVG. [edgeToEdge] keeps it clear of the system bars on a screen of its own. [onOpenElsewhere], when given, is
 * offered where Raticode can't show the file.
 */
@RequiresApi(29)
@Composable
internal fun OpenedFileView(current: OpenedFile, subtitle: String, onClose: () -> Unit, edgeToEdge: Boolean, backLabel: String = "Close",
                            onOpenElsewhere: (() -> Unit)? = null) {
    // The viewers close what they're given once done, so each gets its own descriptor.
    fun descriptor() = runCatching { (current as? OpenedFile.Ready)?.file?.dup() }.getOrNull()
    if (current is OpenedFile.Ready && (current.viewer == FileViewer.VIDEO || current.viewer == FileViewer.AUDIO)) {
        VideoPlayerDialog(current.name, null, load = { done -> done(descriptor()?.let(::DescriptorSource)) }, onClose = onClose, onOpenElsewhere = onOpenElsewhere?.let { open -> { onClose(); open() } },
            audio = current.viewer == FileViewer.AUDIO)
        return
    }
    val context = androidx.compose.ui.platform.LocalContext.current
    var preview by remember { mutableStateOf(true) }
    var wrap by remember { mutableStateOf(true) }
    Surface(Modifier.fillMaxSize().testTag("openedFile")) {
        Column(if (edgeToEdge) Modifier.fillMaxSize().statusBarsPadding() else Modifier.fillMaxSize()) {
            val name = when (current) { is OpenedFile.Ready -> current.name; is OpenedFile.Problem -> current.name; else -> "" }
            val text = current is OpenedFile.Ready && FileExplorer.readsText(current.viewer)
            Header(name, subtitle, onClose, backLabel = backLabel) {
                if (text && current is OpenedFile.Ready && current.viewer != FileViewer.TEXT) IconButton(onClick = { preview = !preview }) {
                    Icon(if (preview) ThreadIcons.Code else ThreadIcons.Eye, if (preview) "Show source" else "Show preview")
                }
                if (text && current is OpenedFile.Ready && (current.viewer == FileViewer.TEXT || !preview)) IconToggleButton(wrap, { wrap = it }) {
                    Icon(ThreadIcons.WrapText, "Wrap long lines", tint = if (wrap) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurfaceVariant)
                }
                if (onOpenElsewhere != null) Box {
                    var menu by remember { mutableStateOf(false) }
                    IconButton(onClick = { menu = true }) { Icon(Icons.Filled.MoreVert, "More options") }
                    androidx.compose.material3.DropdownMenu(menu, { menu = false }) {
                        androidx.compose.material3.DropdownMenuItem({ Text("Open in another app") }, { menu = false; onOpenElsewhere() })
                    }
                }
            }
            // Drawn edge to edge: keep the file's last lines above the navigation bar.
            Box(Modifier.weight(1f).fillMaxWidth().then(if (edgeToEdge) Modifier.navigationBarsPadding() else Modifier)) {
                when (current) {
                    OpenedFile.Loading -> Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) { CircularProgressIndicator(Modifier.size(28.dp), strokeWidth = 2.dp) }
                    is OpenedFile.Problem -> Box(Modifier.fillMaxSize().padding(24.dp).testTag("openedFileProblem"), contentAlignment = Alignment.Center) {
                        ProblemCard(current.message, onOpenElsewhere)
                    }
                    is OpenedFile.Ready -> when (current.viewer) {
                        FileViewer.IMAGE -> PictureView({ done -> decodeAside(context, descriptor(), done) }, current.name, onOpenElsewhere ?: onClose)
                        FileViewer.PDF -> PdfView({ done -> done(descriptor()?.let(PdfSource::Open)) }, current.name, onOpenElsewhere ?: onClose)
                        else -> OpenedText(current, preview, wrap)
                    }
                }
            }
        }
    }
}

/** Text, code, Markdown, HTML and SVG. A file that turns out not to be text says so. No Ask Rem: the text stays here. */
@Composable
private fun OpenedText(file: OpenedFile.Ready, preview: Boolean, wrap: Boolean) {
    val shown = remember(file) { FileKinds.previewText(file.bytes, OpenTypes.MAX_TEXT_BYTES) }
    val lines = remember(shown) { shown?.text?.let(CodeLines::split).orEmpty() }
    if (shown == null) {
        Box(Modifier.fillMaxSize().padding(24.dp), contentAlignment = Alignment.Center) { ProblemCard("${file.name} isn't text, so Raticode can't show it.", null) }
        return
    }
    Column(Modifier.fillMaxSize()) {
        if (shown.truncated) Text("Showing the first ${OpenTypes.MAX_TEXT_BYTES / (1024 * 1024)} MB.", Modifier.padding(horizontal = 16.dp, vertical = 4.dp),
            style = MaterialTheme.typography.bodySmall)
        Box(Modifier.weight(1f)) { TextContent(shown.text, lines, file.name, file.viewer, preview, wrap, "", null, onAskRem = null) }
    }
}

/** Decodes a picture without holding up the screen. One too big to hold whole is read as it is decoded, and doesn't animate. */
@RequiresApi(29)
private fun decodeAside(context: android.content.Context, file: ParcelFileDescriptor?, onReady: (android.graphics.drawable.Drawable?) -> Unit) {
    Thread({
        val drawn = runCatching {
            file?.let(::DescriptorSource)?.use { source ->
                val whole = if (source.size > WHOLE_PICTURE) null
                    else source.input().use { it.readBytes() }.let { bytes -> try { runCatching { ChatMedia.drawable(bytes) }.getOrNull() } finally { bytes.fill(0) } }
                whole ?: android.graphics.drawable.BitmapDrawable(context.resources, ChatMedia.decodeImage(source::input, ChatMedia.FULL_SIDE))
            }
        }.getOrNull()
        android.os.Handler(android.os.Looper.getMainLooper()).post { onReady(drawn) }
    }, "file-picture").apply { isDaemon = true; start() }
}
