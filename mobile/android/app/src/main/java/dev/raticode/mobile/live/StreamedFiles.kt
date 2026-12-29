package dev.raticode.mobile.live

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.media.MediaMetadataRetriever
import android.os.ParcelFileDescriptor
import android.os.ProxyFileDescriptorCallback
import android.os.storage.StorageManager
import android.system.ErrnoException
import android.system.OsConstants
import androidx.annotation.RequiresApi
import androidx.compose.runtime.*
import org.json.JSONObject
import java.io.IOException
import java.util.UUID
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.Executors
import java.util.concurrent.LinkedBlockingDeque
import java.util.concurrent.ThreadPoolExecutor
import java.util.concurrent.TimeUnit

/** The user stopped a copy on its way to another app. */
class CopyStopped : IOException("Stopped.")

/**
 * The desktop files Rem's chat, threads and the file explorer show through file streams. Each is listed among the phone's
 * files as `available` although nothing was downloaded: its thumbnail comes from the desktop, and opening, playing or
 * saving it reads the parts it needs. Lookups and state changes happen on the main thread, reads on [pool].
 */
@RequiresApi(29)
class StreamedFiles(private val streams: FileStreams, private val cache: StreamCache, private val main: android.os.Handler) {
    private val pool = Executors.newFixedThreadPool(6) { Thread(it, "device-stream-worker").apply { isDaemon = true } }
    /** Thumbnails have threads of their own, so a tapped file never waits behind them, and the newest request goes first:
     *  what the user scrolled to shows before what they scrolled past. */
    private val drawing = ThreadPoolExecutor(4, 4, 30, TimeUnit.SECONDS, object : LinkedBlockingDeque<Runnable>() {
        override fun offer(e: Runnable) = offerFirst(e)
    }) { Thread(it, "device-stream-thumbnail").apply { isDaemon = true } }
    private val sources = ConcurrentHashMap<String, JSONObject>()
    /** Whether this desktop takes file streams. Kept through a dropped connection, so what is open stays open. */
    var on by mutableStateOf(false); private set
    var files by mutableStateOf<Map<String, LiveClient.LiveFile>>(emptyMap()); private set
    var attachments by mutableStateOf<Map<String, String>>(emptyMap()); private set
    var links by mutableStateOf<Map<String, String>>(emptyMap()); private set
    var previews by mutableStateOf<Map<String, MediaPreview>>(emptyMap()); private set
    /** How much of a file being saved or handed to another app has arrived, from 0 to 1. */
    var copying by mutableStateOf<Map<String, Float>>(emptyMap()); private set
    private val asked = HashSet<String>()
    private val stopped = java.util.Collections.synchronizedSet(HashSet<String>())

    fun turn(value: Boolean) { if (on != value) { on = value; if (value) warm() } }
    /** Opens the connection before it is needed, so the first thumbnail doesn't wait for it and the desktop knows this phone streams. */
    private fun warm() = pool.execute { runCatching { streams.link() } }
    /** After a reconnect, previews that failed are asked for again when they show. */
    fun connected() {
        previews = previews.filterValues { it != MediaPreview.Failed }
        asked.retainAll(previews.keys)
        if (on) warm()
    }
    fun holds(id: String) = sources.containsKey(id)

    /** Use Raticode from this phone went off: only files offered in shared threads, which each thread's grant covers, stay. */
    fun keepOffers() {
        on = false; attachments = emptyMap(); links = emptyMap()
        sources.entries.removeAll { it.value.optString("kind") != "offer" }
        files = files.filterKeys(::holds); previews = previews.filterKeys(::holds); asked.retainAll(sources.keys)
    }

    fun forget() {
        on = false; files = emptyMap(); attachments = emptyMap(); links = emptyMap(); previews = emptyMap(); copying = emptyMap()
        asked.clear(); sources.clear()
        pool.execute { streams.close() }
    }

    /** Lists [source] under [id], a stable ID made from the source when none is given. */
    fun add(source: JSONObject, name: String, size: Long, id: String = idOf(source)): String {
        sources[id] = source
        val listed = LiveClient.LiveFile(id, source.optString("thread_id"), name, "available", "download", size, size, streamed = true)
        if (files[id] != listed) files = files + (id to listed)
        return id
    }
    fun addAttachment(attachment: String, source: JSONObject, name: String, size: Long): String {
        val id = add(source, name, size)
        if (attachments[attachment] != id) attachments = attachments + (attachment to id)
        return id
    }
    fun addLink(key: String, source: JSONObject, name: String, size: Long): String {
        val id = add(source, name, size)
        if (links[key] != id) links = links + (key to id)
        return id
    }

    private fun problem(failure: Throwable): StreamRefused = failure as? StreamRefused ?: StreamRefused("offline", "Your computer couldn't be reached. Try again once it's connected.")

    /** Asks whether the phone may read [source], and what it is. */
    fun check(source: JSONObject, onDone: (FileStreams.Info?, StreamRefused?) -> Unit) = pool.execute {
        val found = runCatching { StreamedFile(streams, cache, source).use { it.info } }.recoverCatching { failure ->
            // Offline, a thumbnail kept here is enough to list the file.
            val kept = if (failure is StreamRefused) null else cache.note(StreamCache.key(source), StreamCache.THUMB)?.first?.takeIf { it.has("name") }
            kept?.let { FileStreams.Info(it.getString("name"), it.getLong("size"), it.getString("version")) } ?: throw failure
        }
        main.post { onDone(found.getOrNull(), found.exceptionOrNull()?.let(::problem)) }
    }

    /** The small picture of a file, from this phone's copy at once when it has one, then checked against the computer. */
    fun preview(id: String) {
        val source = sources[id] ?: return
        val name = files[id]?.name ?: return
        if (!asked.add(id)) return
        show(id, MediaPreview.Loading)
        thumbnail(source, name) { found, _ -> show(id, found ?: MediaPreview.Failed) }
    }

    private fun show(id: String, preview: MediaPreview) {
        var next = previews - id + (id to preview)
        while (next.size > KEPT) next.keys.first().let { old -> next = next - old; asked.remove(old) }
        previews = next
    }

    /**
     * Draws [source]'s thumbnail. [onDone] runs on the main thread, and a second time when the file changed since this
     * phone's copy. A refusal means the desktop won't send the file at all.
     */
    fun thumbnail(source: JSONObject, name: String, onDone: (MediaPreview.Ready?, StreamRefused?) -> Unit) = drawing.execute {
        val key = StreamCache.key(source); val kind = StreamCache.THUMB
        val kept = cache.note(key, kind)
        val shown = kept?.let { (about, bytes) -> decoded(bytes)?.let { MediaPreview.Ready(it, about.optLong("duration")) } }
        if (shown != null) main.post { onDone(shown, null) }
        val result = runCatching {
            val made = streams.thumb(source, FileStreams.THUMB, kept?.first?.optString("version")?.takeIf { shown != null })
            when {
                made.unchanged -> null
                made.data != null -> {
                    cache.putNote(key, kind, JSONObject().put("version", made.version).put("duration", made.durationMs).put("name", made.name).put("size", made.size), made.data)
                    decoded(made.data)?.let { MediaPreview.Ready(it, made.durationMs) }
                }
                else -> drawHere(source, name)
            }
        }
        val failure = result.exceptionOrNull()
        val drawn = if (shown == null && failure is IOException && failure !is StreamRefused) drawHere(source, name) else result.getOrNull()
        // Offline with a copy here: the copy stays.
        if (shown != null && (failure is IOException && failure !is StreamRefused || failure == null && result.getOrNull() == null)) return@execute
        main.post { onDone(drawn, failure as? StreamRefused) }
    }

    /** A picture or video the desktop couldn't draw, such as HEIC, drawn here from the parts of the file that needs. */
    private fun drawHere(source: JSONObject, name: String): MediaPreview.Ready? = runCatching {
        when (ChatMedia.kind(name)) {
            MediaKind.IMAGE -> StreamedFile(streams, cache, source).use { file ->
                if (file.size > DRAW_HERE) null else MediaPreview.Ready(ChatMedia.decodeImage(file::input, ChatMedia.THUMB_SIDE))
            }
            MediaKind.VIDEO -> StreamedSource(StreamedFile(streams, cache, source)).use { ChatMedia.videoPoster(it, ChatMedia.THUMB_SIDE) }
            null -> null
        }
    }.getOrNull()

    private fun decoded(bytes: ByteArray): Bitmap? = BitmapFactory.decodeByteArray(bytes, 0, bytes.size)

    /** Runs [work] on the open file away from the main thread and hands its result, or null, to [onReady] there. */
    private fun <T> read(id: String, onReady: (T?) -> Unit, work: (StreamedFile) -> T?) {
        val source = sources[id] ?: return onReady(null)
        pool.execute {
            val made = runCatching { StreamedFile(streams, cache, source).use(work) }.getOrNull()
            main.post { onReady(made) }
        }
    }

    /** A picture at viewing size: drawn by the desktop, or here when it can't, so a huge photo needn't arrive whole. */
    fun picture(id: String, onReady: (Bitmap?) -> Unit) {
        val source = sources[id] ?: return onReady(null)
        pool.execute {
            val key = StreamCache.key(source)
            val made = runCatching {
                val kept = cache.note(key, "view")
                val sent = streams.thumb(source, FileStreams.VIEW, kept?.first?.optString("version"))
                if (sent.unchanged) return@runCatching decoded(kept!!.second)
                if (sent.data != null) cache.putNote(key, "view", JSONObject().put("version", sent.version), sent.data)
                sent.data?.let(::decoded)
            }.getOrElse { if (it is StreamRefused) null else cache.note(key, "view")?.second?.let(::decoded) }
                ?: runCatching { StreamedFile(streams, cache, source).use { file -> ChatMedia.decodeImage(file::input, ChatMedia.FULL_SIDE) } }.getOrNull()
            main.post { onReady(made) }
        }
    }

    /** The first [limit] bytes of a file, or all of a shorter one, and whether there is more. */
    fun start(id: String, limit: Int, onReady: (ByteArray?, Boolean) -> Unit) =
        read(id, { found: Pair<ByteArray, Boolean>? -> onReady(found?.first, found?.second == true) }) { it.start(limit) to (it.size > limit) }

    /** A video or sound to play while it loads. The player closes it. */
    fun source(id: String, onReady: (StreamedSource?) -> Unit) {
        val source = sources[id] ?: return onReady(null)
        pool.execute {
            val made = runCatching { StreamedSource(StreamedFile(streams, cache, source)) }.getOrNull()
            main.post { onReady(made) }
        }
    }

    /** A file Android's PDF renderer can read from any place, which reads only the pages that show. */
    fun descriptor(context: android.content.Context, id: String, onReady: (ParcelFileDescriptor?) -> Unit) {
        val source = sources[id] ?: return onReady(null)
        pool.execute {
            val made = runCatching {
                val file = StreamedFile(streams, cache, source)
                val thread = android.os.HandlerThread("device-stream-pdf").apply { start() }
                try {
                    context.getSystemService(StorageManager::class.java).openProxyFileDescriptor(ParcelFileDescriptor.MODE_READ_ONLY,
                        object : ProxyFileDescriptorCallback() {
                            override fun onGetSize(): Long = file.size
                            override fun onRead(offset: Long, size: Int, data: ByteArray): Int =
                                try { file.readAt(offset, data, 0, size).coerceAtLeast(0) } catch (_: IOException) { throw ErrnoException("read", OsConstants.EIO) }
                            override fun onRelease() { file.close(); thread.quitSafely() }
                        }, android.os.Handler(thread.looper))
                } catch (failure: Exception) { file.close(); thread.quitSafely(); throw failure }
            }.getOrNull()
            main.post { onReady(made) }
        }
    }

    /** Copies the whole file with [write], which gets the file's name and a function that fills a stream, checked at the end. */
    fun <T> copy(id: String, write: (String, (java.io.OutputStream) -> Unit) -> T): T {
        val source = sources[id] ?: throw IOException("This file is no longer available.")
        try {
            return StreamedFile(streams, cache, source).use { file ->
                write(file.info.name) { output ->
                    var told = -1
                    file.copyTo(output) { done ->
                        if (id in stopped) throw CopyStopped()
                        val percent = (done * 100 / file.size.coerceAtLeast(1)).toInt()
                        if (percent != told) { told = percent; main.post { copying = copying + (id to percent / 100f) } }
                    }
                }
            }
        } finally { stopped.remove(id); main.post { copying = copying - id } }
    }

    /** Ends a [copy] under way; what arrived stays in the cache, so the next one goes on from there. */
    fun stopCopy(id: String) { if (id in copying) stopped.add(id) }

    /** Removes what this phone keeps of a file; it is read from the desktop again when it is opened. */
    fun removeCopy(id: String) { sources[id]?.let { source -> pool.execute { cache.remove(listOf(StreamCache.key(source))) } } }

    fun prune() = pool.execute { cache.prune() }
    /** Runs [work] away from the main thread. */
    fun aside(work: () -> Unit) = pool.execute(work)

    companion object {
        private const val KEPT = 80
        private const val DRAW_HERE = 32L * 1024 * 1024
        fun idOf(source: JSONObject): String = UUID.nameUUIDFromBytes(StreamCache.key(source).toByteArray()).toString()
        fun reply(reply: RemFile.Reply): JSONObject = JSONObject().put("kind", "reply").put("message_id", reply.message).put("position", reply.position)
        fun attachment(message: String, file: String): JSONObject = JSONObject().put("kind", "attachment").put("message_id", message).put("file_id", file)
        fun explorer(project: String, path: String): JSONObject = JSONObject().put("kind", "explorer").put("project_id", project).put("path", path)
        fun offer(thread: String, file: String): JSONObject = JSONObject().put("kind", "offer").put("thread_id", thread).put("file_id", file)
        fun link(link: ChatLink.File, source: LinkSource): JSONObject = JSONObject().put("kind", "link").put("source", source.kind)
            .put("message_id", source.messageId).put("href", link.destination)
            .apply { source.threadId?.let { put("thread_id", it) }; source.ticket.forEach { (key, value) -> put(key, value) } }
    }
}
