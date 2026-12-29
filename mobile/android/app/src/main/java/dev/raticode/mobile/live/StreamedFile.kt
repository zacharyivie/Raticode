package dev.raticode.mobile.live

import android.media.MediaDataSource
import androidx.annotation.RequiresApi
import org.json.JSONObject
import java.io.File
import java.io.IOException
import java.io.InputStream
import java.io.OutputStream
import java.io.RandomAccessFile
import java.security.MessageDigest

/**
 * Parts of desktop files this phone has read, encrypted in the app's cache so a file opened again needs no network and an
 * interrupted one goes on where it stopped. Every block is sealed on its own with the file, its version and its place, so a
 * changed or moved block fails to open and is read again. Android may clear this folder; the least recently used files also
 * make way at [limit], the user's own setting ([PhoneStorage]), and when the phone runs short of space, and unused ones
 * after [KEEP_DAYS] days. A file with no room for all of it still opens; only the parts that fit are kept.
 */
class StreamCache(private val folder: File, private val seal: (ByteArray, ByteArray) -> ByteArray, private val open: (ByteArray, ByteArray) -> ByteArray,
                  private val free: () -> Long = { folder.usableSpace }, private val occupied: (File) -> Long = File::length) {
    /** How many bytes this cache may fill. */
    @Volatile var limit: () -> Long = { Long.MAX_VALUE }
    /** What the cache holds, counted on first use and kept current; -1 when it must be counted again. */
    private var held = -1L

    /** A file with parts here: its [bytes] on this phone, and its [size] on the computer. */
    data class Kept(val key: String, val name: String, val bytes: Long, val size: Long, val usedAt: Long)

    private fun file(key: String, kind: String): File { require(key.matches(Regex("[0-9a-f]{64}"))); return File(folder, "$key.$kind") }

    /** A cached block, or null when it isn't here or doesn't open. */
    fun block(key: String, version: String, index: Long): ByteArray? = runCatching {
        RandomAccessFile(file(key, "blocks"), "r").use { data ->
            val at = index * RECORD
            if (at + 4 > data.length()) return null
            data.seek(at)
            val size = data.readInt()
            if (size !in 1..RECORD - 4) return null
            open(ByteArray(size).also(data::readFully), aad(key, version, "block $index"))
        }
    }.getOrNull()

    fun put(key: String, version: String, index: Long, plain: ByteArray) {
        try {
            val sealed = seal(plain, aad(key, version, "block $index"))
            if (!makeRoom(key, RECORD)) return
            RandomAccessFile(file(key, "blocks"), "rw").use { data ->
                val at = index * RECORD
                data.seek(at + 4); data.write(sealed)
                data.seek(at); data.writeInt(sealed.size)
            }
        } catch (_: IOException) { /* Out of space: the file still opens, only without a copy to reuse. */ }
    }

    /** What the last answer about a file said, with [bytes] that belong to it, such as a thumbnail's picture. */
    fun note(key: String, kind: String): Pair<JSONObject, ByteArray>? = runCatching {
        val source = file(key, kind)
        val plain = open(source.readBytes(), aad(key, "", kind))
        source.setLastModified(System.currentTimeMillis())
        val end = plain.indexOf('\n'.code.toByte())
        JSONObject(String(plain, 0, end)) to plain.copyOfRange(end + 1, plain.size)
    }.getOrNull()

    fun putNote(key: String, kind: String, about: JSONObject, bytes: ByteArray = ByteArray(0)) {
        try {
            if (!makeRoom(key, bytes.size + 1024L)) return
            val target = file(key, kind); val partial = File(folder, "${target.name}.${System.nanoTime()}")
            partial.writeBytes(seal(about.toString().toByteArray() + '\n'.code.toByte() + bytes, aad(key, "", kind)))
            if (!partial.renameTo(target)) partial.delete()
        } catch (_: IOException) { /* Asked for again next time. */ }
    }

    /** Forgets a file's blocks, for example when it changed on the computer. */
    @Synchronized fun drop(key: String) { file(key, "blocks").delete(); held = -1 }

    @Synchronized fun clear() { folder.deleteRecursively(); held = -1 }

    /** Removes files not used for [KEEP_DAYS] days. */
    @Synchronized fun prune(now: Long = System.currentTimeMillis()) {
        groups().values.forEach { parts -> if (now - used(parts) > KEEP_DAYS * 86_400_000L) parts.forEach { it.delete() } }
        held = -1
    }

    /** The files with parts here, the one used last first. */
    @Synchronized fun kept(): List<Kept> = groups().also { held = -1 }.mapNotNull { (key, parts) ->
        val bytes = parts.filter { it.extension != THUMB }.sumOf(occupied)
        val at = used(parts)
        if (parts.none { it.extension == "blocks" }) return@mapNotNull null
        // Read without note(), which would count as using the file.
        val about = runCatching { JSONObject(String(open(file(key, "about").readBytes(), aad(key, "", "about"))).substringBefore('\n')) }.getOrNull()
        Kept(key, about?.optString("name").orEmpty().ifBlank { "File from your computer" }, bytes, about?.optLong("size") ?: bytes, at)
    }.sortedByDescending { it.usedAt }

    /** Removes what is kept of the files in [keys], thumbnails aside. */
    @Synchronized fun remove(keys: Collection<String>) {
        keys.forEach { key -> groups()[key]?.forEach { if (it.extension != THUMB) it.delete() } }
        held = -1
    }

    /** Removes thumbnails and pictures of files that have no parts here; they come again when they show. */
    @Synchronized fun removePreviews() {
        groups().values.forEach { parts -> parts.forEach { if (it.extension == THUMB || parts.none { part -> part.extension == "blocks" }) it.delete() } }
        held = -1
    }

    /** Everything kept here, in bytes. */
    @Synchronized fun total(): Long { if (held < 0) held = folder.listFiles().orEmpty().sumOf(occupied); return held }

    /** Removes the files used longest ago until the cache fits [limit]. */
    @Synchronized fun trim() { makeRoom("", 0) }

    private fun groups(): Map<String, List<File>> = folder.listFiles().orEmpty().groupBy { it.name.substringBefore('.') }
    private fun used(parts: List<File>) = parts.maxOf { it.lastModified() }

    /** Makes room for [adding] bytes of [keep] and counts them; false when there is none even without the other files. */
    @Synchronized private fun makeRoom(keep: String, adding: Long): Boolean {
        folder.mkdirs()
        val most = limit()
        fun fits() = total() + adding <= most && free() - adding >= KEEP_FREE
        if (!fits()) {
            // Counted again first: a rewritten block was counted twice, and Android may have cleared some.
            held = -1
            val others = groups().filterKeys { it != keep }.values.sortedBy(::used)
            // Whole files first. Thumbnails are small and spare the chat from asking for them again.
            for (thumbs in listOf(false, true)) for (parts in others) {
                if (fits()) break
                parts.forEach { if ((it.extension == THUMB) == thumbs) { val size = occupied(it); if (it.delete()) held -= size } }
            }
            if (!fits()) return false
        }
        held += adding
        return true
    }

    companion object {
        /** Bytes the desktop sends at once; each is sealed and kept on its own. */
        const val BLOCK = 256 * 1024
        /** A block and what sealing adds to it. */
        const val RECORD = BLOCK + 256L
        const val KEEP_FREE = 512L * 1024 * 1024
        const val KEEP_DAYS = 14
        /** The kind of a [putNote] that holds a small picture. */
        const val THUMB = "thumb"
        fun key(source: JSONObject): String {
            val text = source.keys().asSequence().sorted().joinToString("\n") { "$it=${source.get(it)}" }
            return MessageDigest.getInstance("SHA-256").digest(text.toByteArray()).joinToString("") { "%02x".format(it) }
        }
        private fun aad(key: String, version: String, place: String) = "device-stream-v1:$key:$version:$place".toByteArray()
    }
}

/**
 * One desktop file, read in any order without downloading it first. A read takes the block from memory, then the cache,
 * then the desktop, and reads ahead while the reader keeps going forward, so a video plays while it loads and a seek asks
 * only for the part it needs. After a dropped connection it opens the file again and goes on, as long as the file is still
 * the same version. Reads block; close it when done.
 */
@RequiresApi(29)
class StreamedFile(private val streams: FileStreams, private val cache: StreamCache, private val source: JSONObject) : AutoCloseable {
    private val key = StreamCache.key(source)
    private val lock = Object()
    /** Blocks that just arrived, for readers that are waiting; the cache holds the rest. */
    private val recent = object : LinkedHashMap<Long, ByteArray>(64, .75f, true) {
        override fun removeEldestEntry(eldest: Map.Entry<Long, ByteArray>) = size > RECENT
    }
    /** Ranges on their way, as [next, end) blocks. */
    private class Run(var next: Long, val end: Long, var id: Long, val link: FileStreams.Link)
    private val runs = mutableListOf<Run>()
    private var link: FileStreams.Link? = null
    private var handle = 0L
    private var failure: IOException? = null
    private var ahead = FIRST_AHEAD
    private var expected = -1L
    private var closed = false
    val info: FileStreams.Info

    init {
        val known = cache.note(key, "about")?.first
        info = try { attach() } catch (refused: StreamRefused) { throw refused } catch (offline: IOException) {
            // Without the computer, a file read before can still be shown from the copy here.
            known?.let { FileStreams.Info(it.getString("name"), it.getLong("size"), it.getString("version")) } ?: throw offline
        }
        if (known?.optString("version") != info.version) {
            cache.drop(key)
            cache.putNote(key, "about", about())
        }
    }

    val size get() = info.size

    /** A retry may only publish a handle for the version this reader already has. */
    @Synchronized private fun attach(expected: FileStreams.Info? = null): FileStreams.Info {
        synchronized(lock) {
            if (closed) throw IOException("Closed.")
            if (expected != null && link?.closed == false) return expected
        }
        val current = streams.link()
        val (number, found) = current.open(source)
        if (expected != null && found.version != expected.version) {
            current.end("close", number)
            throw StreamRefused("changed", "This file changed on your computer. Open it again.")
        }
        synchronized(lock) {
            if (!closed) {
                link = current
                handle = number
                return found
            }
        }
        current.end("close", number)
        throw IOException("Closed.")
    }

    /** Fills [buffer] from [position]; returns how many bytes, or -1 at the end. */
    fun readAt(position: Long, buffer: ByteArray, offset: Int, length: Int): Int {
        if (position < 0 || position >= size) return -1
        if (length == 0) return 0
        var done = 0
        while (done < length && position + done < size) {
            val at = position + done
            val block = block(at / FileStreams.BLOCK)
            val inside = (at % FileStreams.BLOCK).toInt()
            val count = minOf(block.size - inside, length - done)
            if (count <= 0) throw IOException("This file arrived incomplete.")
            block.copyInto(buffer, offset + done, inside, inside + count)
            done += count
        }
        return done
    }

    private fun blocks() = (size + FileStreams.BLOCK - 1) / FileStreams.BLOCK

    private fun block(index: Long): ByteArray {
        synchronized(lock) {
            ahead = if (index == expected || index == expected - 1) minOf(ahead * (if (index == expected) 2 else 1), MOST_AHEAD) else FIRST_AHEAD
            expected = index + 1
            recent[index]?.let { readAhead(index); return it }
        }
        cache.block(key, info.version, index)?.let { found ->
            synchronized(lock) { recent[index] = found }
            return found
        }
        val deadline = System.nanoTime() + WAIT_SECONDS * 1_000_000_000L
        var retries = 0
        while (true) {
            var stuck: FileStreams.Link? = null
            synchronized(lock) {
                while (true) {
                    if (closed) throw IOException("Closed.")
                    recent[index]?.let { readAhead(index); return it }
                    failure?.let { problem -> failure = null; if (problem is StreamRefused) throw problem; runs.clear(); link = null }
                    if (link?.closed != false) break
                    if (runs.none { index >= it.next && index < it.end }) {
                        // It may have arrived and moved on to the cache while others were read.
                        cache.block(key, info.version, index)?.let { recent[index] = it; return it }
                        request(index)
                    }
                    val left = (deadline - System.nanoTime()) / 1_000_000
                    if (left <= 0) { stuck = link; break }
                    if (link?.closed == false && failure == null) lock.wait(minOf(left, 1000))
                }
                runs.clear()
            }
            // As in FileStreams.Link.call: the next read opens a new connection instead of waiting on this one.
            stuck?.let { it.close(); throw IOException("Your computer stopped sending this file.") }
            // The connection ended: open the file again and go on, unless it changed meanwhile.
            if (System.nanoTime() > deadline) throw IOException("Not connected to your computer.")
            try {
                attach(info)
            } catch (refused: StreamRefused) { throw refused }
            catch (offline: IOException) { if (++retries > 5) throw offline; Thread.sleep(300L * retries) }
        }
    }

    /** Asks for the blocks from [index] on. Inside [lock]. */
    private fun request(index: Long) {
        // A reader that jumps around keeps a few places going; the oldest makes way.
        while (runs.size >= PLACES) runs.removeAt(0).let { it.link.end("cancel", it.id) }
        val current = link ?: return
        val end = minOf(blocks(), index + ahead)
        val run = Run(index, end, 0, current)
        runs.add(run)
        val offset = index * FileStreams.BLOCK
        try {
            run.id = current.send("read", JSONObject().put("file", handle).put("offset", offset)
                .put("length", minOf(size, end * FileStreams.BLOCK) - offset)) { header, body -> arrived(run, header, body) }
        } catch (ended: IOException) { failure = ended }
    }

    /** Keeps blocks coming while the reader goes forward, so it doesn't wait a round trip for each range. Inside [lock]. */
    private fun readAhead(index: Long) {
        val run = runs.firstOrNull { index < it.end && index >= it.next - RECENT / 2 } ?: return
        if (run.end < blocks() && run.end - index <= ahead / 2 && runs.none { it.next == run.end }) request(run.end)
    }

    private fun arrived(run: Run, header: JSONObject?, body: ByteArray) {
        val problem = if (header == null) IOException("The file connection ended.") else FileStreams.refusal(header)
        val index = run.next
        if (problem == null) {
            val right = header!!.getLong("offset") == index * FileStreams.BLOCK &&
                body.size.toLong() == minOf(size, (index + 1) * FileStreams.BLOCK) - index * FileStreams.BLOCK
            if (!right) { run.link.close(); return }
            // On this connection's reader thread, so a slow phone holds the desktop back instead of filling memory.
            cache.put(key, info.version, index, body)
        }
        synchronized(lock) {
            if (problem != null) { if (runs.remove(run) && !closed) failure = problem }
            else { recent[index] = body; run.next++; if (run.next >= run.end) runs.remove(run) }
            lock.notifyAll()
        }
    }

    /** Writes the whole file to [output] and checks it against the SHA-256 the desktop computes from its own copy. */
    fun copyTo(output: OutputStream, onProgress: (Long) -> Unit = {}) {
        val digest = MessageDigest.getInstance("SHA-256")
        val buffer = ByteArray(FileStreams.BLOCK)
        var at = 0L
        while (at < size) {
            val count = readAt(at, buffer, 0, buffer.size)
            digest.update(buffer, 0, count); output.write(buffer, 0, count)
            at += count
            onProgress(at)
        }
        val here = digest.digest().joinToString("") { "%02x".format(it) }
        val known = cache.note(key, "about")?.first?.takeIf { it.optString("version") == info.version }?.optString("sha256").orEmpty()
        val whole = known.ifEmpty { wholeDigest() }
        if (whole != here) { cache.drop(key); throw IOException("This file didn't arrive intact. Try again.") }
        // Kept with the copy, so the file can be saved again without the computer.
        if (known.isEmpty()) cache.putNote(key, "about", about().put("sha256", whole))
    }

    private fun wholeDigest(): String {
        fun current() = synchronized(lock) { link?.takeIf { !it.closed }?.let { it to handle } }
        val (open, number) = current() ?: run { attach(info); current() } ?: throw IOException("Not connected to your computer.")
        return open.call("digest", JSONObject().put("file", number), DIGEST_SECONDS).first.getString("sha256")
    }

    private fun about() = JSONObject().put("name", info.name).put("size", info.size).put("version", info.version)

    /** The first [limit] bytes, or the whole file when it is shorter. */
    fun start(limit: Int): ByteArray {
        val bytes = ByteArray(minOf(size, limit.toLong()).toInt())
        if (bytes.isNotEmpty() && readAt(0, bytes, 0, bytes.size) != bytes.size) throw IOException("This file arrived incomplete.")
        return bytes
    }

    fun input(): InputStream = object : InputStream() {
        private var at = 0L
        override fun read(): Int { val one = ByteArray(1); return if (read(one, 0, 1) < 0) -1 else one[0].toInt() and 0xff }
        override fun read(b: ByteArray, off: Int, len: Int): Int = readAt(at, b, off, len).also { if (it > 0) at += it }
    }

    override fun close() {
        val open = synchronized(lock) {
            closed = true; lock.notifyAll()
            runs.toList().also { runs.clear(); recent.clear() }
        }
        open.forEach { it.link.end("cancel", it.id) }
        link?.let { current -> if (handle != 0L) current.end("close", handle) }
    }

    companion object {
        private const val RECENT = 48
        private const val PLACES = 3
        private const val FIRST_AHEAD = 4L
        private const val MOST_AHEAD = 16L
        private const val WAIT_SECONDS = 30L
        private const val DIGEST_SECONDS = 600L
    }
}

/** Plays or reads a [StreamedFile] while it loads. */
@RequiresApi(29)
class StreamedSource(private val file: StreamedFile) : MediaDataSource() {
    override fun readAt(position: Long, buffer: ByteArray, offset: Int, size: Int): Int = file.readAt(position, buffer, offset, size)
    override fun getSize(): Long = file.size
    override fun close() = file.close()
}
