package dev.raticode.mobile.live

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.ImageDecoder
import android.media.MediaDataSource
import android.media.MediaMetadataRetriever
import android.os.Build
import androidx.core.graphics.scale
import dev.raticode.mobile.data.OpenedFiles

/** What a file Rem sent previews as on this phone. */
enum class MediaKind { IMAGE, VIDEO }

/** The inline preview of a picture or video Rem sent. */
sealed interface MediaPreview {
    data object Loading : MediaPreview
    /** [poster] is the picture, or the video's first frame (null when it has none); [durationMs] is 0 for pictures. */
    data class Ready(val poster: Bitmap?, val durationMs: Long = 0) : MediaPreview
    data object Failed : MediaPreview
}

/**
 * Pictures and videos Rem sends arrive through the normal file offer, so they stay inside end-to-end TLS and
 * the desktop's reply-file checks. The phone makes previews from the verified download in memory; nothing is
 * written out in plaintext to show or play them.
 */
object ChatMedia {
    const val CACHE = 24
    const val THUMB_SIDE = 720
    const val FULL_SIDE = 2048
    private const val BUFFER = 64 * 1024
    private val IMAGES = setOf("jpg", "jpeg", "png", "gif", "webp", "bmp", "heic", "heif")
    private val VIDEOS = setOf("mp4", "m4v", "webm", "3gp", "mkv", "mov")

    /** Decided from the file name; the desktop offers every file as application/octet-stream. */
    fun kind(name: String): MediaKind? = when (OpenedFiles.extension(name)) {
        in IMAGES -> MediaKind.IMAGE
        in VIDEOS -> MediaKind.VIDEO
        else -> null
    }

    /** Decodes at most [side] pixels on the longer side so one picture cannot exhaust memory. */
    fun decodeImage(data: ByteArray, side: Int): Bitmap = decodeImage({ data.inputStream() }, side)

    /** Like the other [decodeImage], from a stream that is opened twice: for the picture's size, then the picture. */
    fun decodeImage(open: () -> java.io.InputStream, side: Int): Bitmap {
        val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        open().buffered(BUFFER).use { BitmapFactory.decodeStream(it, null, bounds) }
        require(bounds.outWidth in 1..20000 && bounds.outHeight in 1..20000)
        var sample = 1
        while (maxOf(bounds.outWidth, bounds.outHeight) / sample > side) sample *= 2
        return requireNotNull(open().buffered(BUFFER).use { BitmapFactory.decodeStream(it, null, BitmapFactory.Options().apply { inSampleSize = sample }) })
    }

    /** Decodes with Android's own decoder, at most about 2,048 pixels on the longer side. HEIC and AVIF need a phone that reads them. */
    @androidx.annotation.RequiresApi(29)
    fun drawable(bytes: ByteArray): android.graphics.drawable.Drawable {
        val source = ImageDecoder.createSource(java.nio.ByteBuffer.wrap(bytes.copyOf()))
        return ImageDecoder.decodeDrawable(source) { decoder, info, _ ->
            val side = maxOf(info.size.width, info.size.height)
            var sample = 1
            while (side / sample > FULL_SIDE) sample *= 2
            decoder.setTargetSampleSize(sample)
            decoder.allocator = ImageDecoder.ALLOCATOR_SOFTWARE
        }
    }

    /** The video's first frame, fitted inside [side], and its length. Fails when the phone can't read the video. */
    fun videoPoster(source: MediaDataSource, side: Int): MediaPreview.Ready {
        val retriever = MediaMetadataRetriever()
        try {
            retriever.setDataSource(source)
            val duration = retriever.extractMetadata(MediaMetadataRetriever.METADATA_KEY_DURATION)?.toLongOrNull() ?: 0
            val hasVideo = retriever.extractMetadata(MediaMetadataRetriever.METADATA_KEY_HAS_VIDEO) == "yes"
            require(hasVideo || duration > 0)
            val frame = if (!hasVideo) null else if (Build.VERSION.SDK_INT >= 27)
                retriever.getScaledFrameAtTime(0, MediaMetadataRetriever.OPTION_CLOSEST_SYNC, side, side)
            else retriever.getFrameAtTime(0)?.let { fit(it, side) }
            return MediaPreview.Ready(frame, duration)
        } finally { retriever.release() }
    }

    fun preview(kind: MediaKind, data: ByteArray): MediaPreview.Ready = when (kind) {
        MediaKind.IMAGE -> MediaPreview.Ready(decodeImage(data, THUMB_SIDE))
        MediaKind.VIDEO -> videoPoster(BytesSource(data), THUMB_SIDE)
    }

    private fun fit(frame: Bitmap, side: Int): Bitmap {
        val scale = side.toFloat() / maxOf(frame.width, frame.height)
        if (scale >= 1f) return frame
        return frame.scale((frame.width * scale).toInt().coerceAtLeast(1), (frame.height * scale).toInt().coerceAtLeast(1))
            .also { if (it !== frame) frame.recycle() }
    }

    /** The picture [delta] steps from [index] among [count], wrapping at both ends, as the viewer's arrows and swipes go. */
    fun step(index: Int, count: Int, delta: Int): Int = if (count <= 0) 0 else Math.floorMod(index + delta, count)

    /** "2 of 4" in the viewer's bar; empty for a single picture, which shows no arrows either. */
    fun position(index: Int, count: Int): String = if (count > 1) "${index + 1} of $count" else ""

    /** Whether a file Rem sent, in download [state] on this phone, can still be fetched or shown. */
    fun available(state: String?): Boolean = state in setOf("offered", "receiving", "available")

    /**
     * A message's files grouped as the chat shows them, each group in the order they came: pictures (a grid of equal
     * tiles when there are several), then videos and other files as rows, then pictures and videos that are gone,
     * listed together. Other files keep their row, which says itself when they are gone.
     */
    fun <T> group(files: List<T>, name: (T) -> String, state: (T) -> String?): MediaGroups<T> {
        val (present, gone) = files.partition { available(state(it)) || kind(name(it)) == null }
        return MediaGroups(present.filter { kind(name(it)) == MediaKind.IMAGE }, present.filter { kind(name(it)) != MediaKind.IMAGE }, gone)
    }

    /**
     * Files attached to a message or linked from it, grouped as the desktop shows them, each group in the order they
     * came: pictures and videos (a grid of equal tiles), then other files as rows, then the files that are [gone].
     */
    fun <T> groupAttachments(files: List<T>, name: (T) -> String, gone: (T) -> Boolean): MediaGroups<T> {
        val (lost, present) = files.partition(gone)
        return MediaGroups(present.filter { kind(name(it)) != null }, present.filter { kind(name(it)) == null }, lost)
    }

    /** 1:05 or 1:02:03, as the player and the preview badge show it. */
    fun duration(ms: Long): String {
        val total = (ms.coerceAtLeast(0) + 500) / 1000
        val h = total / 3600; val m = total % 3600 / 60; val s = total % 60
        return if (h > 0) "$h:${m.toString().padStart(2, '0')}:${s.toString().padStart(2, '0')}" else "$m:${s.toString().padStart(2, '0')}"
    }
}

/** A message's files in the groups [ChatMedia.group] makes. */
data class MediaGroups<T>(val pictures: List<T>, val rows: List<T>, val gone: List<T>)

/** Plays or reads verified bytes from memory, so a video never needs a plaintext copy on disk. Closing zeroes them. */
class BytesSource(private val data: ByteArray) : MediaDataSource() {
    override fun readAt(position: Long, buffer: ByteArray, offset: Int, size: Int): Int {
        if (position < 0 || position >= data.size) return -1
        val count = minOf(size.toLong(), data.size - position).toInt()
        System.arraycopy(data, position.toInt(), buffer, offset, count)
        return count
    }
    override fun getSize(): Long = data.size.toLong()
    override fun close() { data.fill(0) }
}
