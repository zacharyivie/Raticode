package dev.raticode.mobile.live

import dev.raticode.mobile.data.FileMetadata
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test
import java.util.Base64
import java.util.UUID

/** The phone's checks on files the desktop sends: offers, chunks and the finished file, against in-memory storage. */
class FileTransfersTest {
    /** Keeps copies, as DeviceStore does: FileTransfers zeroes the arrays it writes and reads. */
    private class MemoryBlobs : TransferBlobs {
        val blobs = mutableMapOf<String, ByteArray>()
        override fun writeBlob(name: String, plain: ByteArray) { blobs[name] = plain.copyOf() }
        override fun readBlob(name: String): ByteArray = blobs[name]?.copyOf() ?: throw java.io.FileNotFoundException(name)
        override fun cleanupTransfers(removed: Set<String>, completed: Set<String>) {
            blobs.keys.toList().forEach { name ->
                val id = name.take(36); val chunk = name.length > 37 && name[36] == '-'
                if ((id in removed) || (id in completed && chunk)) blobs.remove(name)
            }
        }
    }

    private val blobs = MemoryBlobs()
    private val transfers = FileTransfers(blobs)
    private val state = JSONObject()
    private val thread = UUID.randomUUID().toString()
    private fun now() = System.currentTimeMillis() / 1000

    /** Events go through JSON text, as they do off the wire, so numbers have the types the phone really sees. */
    private fun event(type: String, payload: JSONObject, threadId: String = thread) =
        JSONObject(JSONObject().put("type", type).put("thread_id", threadId).put("payload", payload).toString())

    private fun offer(
        id: String, bytes: ByteArray, name: String = "notes.bin", size: Long = bytes.size.toLong(),
        sha: String = FileMetadata.digest(bytes), expiresAt: Long = now() + 3600, mime: String = "application/octet-stream",
    ) = event("file.offer", JSONObject().put("file_id", id).put("name", name).put("mime", mime).put("size", size)
        .put("sha256", sha).put("expires_at", expiresAt))

    private fun encode(bytes: ByteArray) = Base64.getUrlEncoder().withoutPadding().encodeToString(bytes)

    private fun chunk(id: String, offset: Long, data: String, eof: Boolean, threadId: String = thread) =
        event("file.chunk", JSONObject().put("file_id", id).put("offset", offset).put("data", data).put("eof", eof), threadId)

    private fun chunk(id: String, offset: Long, bytes: ByteArray, eof: Boolean) = chunk(id, offset, encode(bytes), eof)

    private fun record(id: String): JSONObject? = state.optJSONObject("files")?.optJSONObject(id)

    private fun bytes(size: Int) = ByteArray(size) { (it * 31 + 7).toByte() }

    private fun refused(event: JSONObject) {
        assertThrows(IllegalArgumentException::class.java) { transfers.receive(state, event) }
    }

    /** Offers [content] and returns its id, after checking the phone took it. */
    private fun offered(content: ByteArray): String {
        val id = UUID.randomUUID().toString()
        assertNull(transfers.receive(state, offer(id, content)))
        assertEquals("offered", record(id)!!.getString("state"))
        return id
    }

    @Test fun anOfferNamingAPathIsRefused() {
        val id = UUID.randomUUID().toString()
        refused(offer(id, bytes(4), name = "a/b.bin"))
        refused(offer(id, bytes(4), name = "a\\b.bin"))
        refused(offer(id, bytes(4), name = ".."))
        assertNull(record(id))
    }

    @Test fun anOfferOfAnySizeIsTakenButOnlySmallOnesComeInChunks() {
        val id = UUID.randomUUID().toString()
        refused(offer(id, ByteArray(0), size = -1, sha = "a".repeat(64)))
        assertNull(record(id))
        assertNull(transfers.receive(state, offer(id, ByteArray(0), size = 5L * 1024 * 1024 * 1024, sha = "a".repeat(64))))
        assertEquals(5L * 1024 * 1024 * 1024, record(id)!!.getLong("size"))
        // Chunks are joined in memory, so a large file is only ever streamed.
        refused(chunk(id, 0, bytes(FileTransfers.CHUNK), false))
        assertTrue(blobs.blobs.isEmpty())
    }

    @Test fun anOfferExpiringInThePastNowOrMoreThanADayAheadIsRefused() {
        val id = UUID.randomUUID().toString()
        refused(offer(id, bytes(4), expiresAt = now() - 60))
        refused(offer(id, bytes(4), expiresAt = now()))
        refused(offer(id, bytes(4), expiresAt = now() + 86400 + 60))
        assertNull(record(id))
    }

    @Test fun anOfferWithAnUppercaseOrShortHashIsRefused() {
        val id = UUID.randomUUID().toString()
        val content = bytes(4)
        refused(offer(id, content, sha = FileMetadata.digest(content).uppercase()))
        refused(offer(id, content, sha = FileMetadata.digest(content).dropLast(1)))
        refused(offer(id, content, sha = "g".repeat(64)))
        assertNull(record(id))
    }

    @Test fun aRepeatedOfferMayNotChangeAField() {
        val content = bytes(4)
        val id = UUID.randomUUID().toString()
        val first = offer(id, content)
        assertNull(transfers.receive(state, first))
        val kept = record(id).toString()
        // The same offer again changes nothing.
        assertNull(transfers.receive(state, JSONObject(first.toString())))
        assertEquals(kept, record(id).toString())
        val expiresAt = first.getJSONObject("payload").getLong("expires_at")
        refused(offer(id, content, name = "other.bin", expiresAt = expiresAt))
        refused(offer(id, content, mime = "text/plain", expiresAt = expiresAt))
        refused(offer(id, content, expiresAt = expiresAt + 1))
        refused(offer(id, bytes(5), expiresAt = expiresAt))
        assertEquals(kept, record(id).toString())
    }

    @Test fun filesFromTheDesktopHaveNoQuotaAndLeaveTheRoomForUploadsAlone() {
        repeat(120) {
            assertNull(transfers.receive(state, offer(UUID.randomUUID().toString(), ByteArray(0), size = FileTransfers.MAX_FILE, sha = "a".repeat(64))))
        }
        assertEquals(120, state.getJSONObject("files").length())
        transfers.offer(state, UUID.randomUUID().toString(), "small.txt", bytes(1))
        // Past the 50 MiB uploads once stopped at.
        repeat(8) { transfers.offer(state, UUID.randomUUID().toString(), "$it.bin", bytes(FileTransfers.MAX_FILE.toInt())) }
        assertThrows(LiveStorageLimit::class.java) { transfers.offer(state, UUID.randomUUID().toString(), "big.bin", bytes(FileTransfers.MAX_FILE.toInt() + 1)) }
    }

    @Test fun uploadsTheDesktopHasMakeWayAtTheUsersLimit() {
        val kept = FileTransfers(blobs) { 1000L }
        fun send(name: String) = kept.offer(state, UUID.randomUUID().toString(), name, bytes(400)).getString("file_id")
        val old = send("old.bin"); val waiting = send("waiting.bin")
        // Nothing has arrived yet, so nothing may go.
        val full = assertThrows(LiveStorageLimit::class.java) { send("new.bin") }
        assertTrue(full.message!!.contains("Storage"))
        // Just arrived: it may belong to a message still being written.
        record(old)!!.put("state", "available")
        assertThrows(LiveStorageLimit::class.java) { send("new.bin") }
        record(old)!!.put("expires_at", record(old)!!.getLong("expires_at") - 3700)
        val added = send("new.bin")
        assertNull(record(old)); assertNotNull(record(waiting)); assertNotNull(record(added))
        kept.cleanup(state)
        assertFalse(old in blobs.blobs); assertTrue(waiting in blobs.blobs)
    }

    @Test fun aChunkFromAnotherThreadIsRefused() {
        val content = bytes(8)
        val id = offered(content)
        refused(chunk(id, 0, encode(content), true, threadId = UUID.randomUUID().toString()))
        assertEquals(0, record(id)!!.getLong("offset"))
        assertTrue(blobs.blobs.isEmpty())
    }

    @Test fun aChunkThatSkipsAheadIsRefused() {
        val content = bytes(FileTransfers.CHUNK * 3)
        val id = offered(content)
        refused(chunk(id, FileTransfers.CHUNK.toLong(), content.copyOfRange(FileTransfers.CHUNK, FileTransfers.CHUNK * 2), false))
        assertNull(transfers.receive(state, chunk(id, 0, content.copyOfRange(0, FileTransfers.CHUNK), false)))
        refused(chunk(id, FileTransfers.CHUNK * 2L, content.copyOfRange(FileTransfers.CHUNK * 2, FileTransfers.CHUNK * 3), true))
        assertEquals(FileTransfers.CHUNK.toLong(), record(id)!!.getLong("offset"))
        assertEquals(setOf("$id-0"), blobs.blobs.keys)
    }

    @Test fun aChunkInNonCanonicalBase64IsRefused() {
        val content = bytes(1)
        val id = offered(content)
        // Padding, the standard alphabet's characters, and stray bits after the last byte.
        refused(chunk(id, 0, encode(content) + "==", true))
        refused(chunk(id, 0, Base64.getEncoder().encodeToString(byteArrayOf(-5)).trimEnd('='), true))
        refused(chunk(id, 0, encode(content).dropLast(1) + "B", true))
        assertEquals("offered", record(id)!!.getString("state"))
        assertTrue(blobs.blobs.isEmpty())
    }

    @Test fun aChunkPastTheOfferedSizeIsRefused() {
        val content = bytes(10)
        val id = offered(content)
        refused(chunk(id, 0, content + bytes(1), true))
        refused(chunk(id, 0, content + bytes(1), false))
        assertTrue(blobs.blobs.isEmpty())
    }

    @Test fun anEofThatDoesNotMatchTheEndIsRefused() {
        val content = bytes(FileTransfers.CHUNK + 10)
        val id = offered(content)
        refused(chunk(id, 0, content.copyOfRange(0, FileTransfers.CHUNK), true))
        assertNull(transfers.receive(state, chunk(id, 0, content.copyOfRange(0, FileTransfers.CHUNK), false)))
        refused(chunk(id, FileTransfers.CHUNK.toLong(), content.copyOfRange(FileTransfers.CHUNK, content.size), false))
        assertEquals("receiving", record(id)!!.getString("state"))
        assertFalse(blobs.blobs.containsKey(id))
    }

    @Test fun aChunkForAnExpiredOfferIsRefused() {
        val content = bytes(8)
        val id = offered(content)
        record(id)!!.put("expires_at", now() - 1)
        refused(chunk(id, 0, content, true))
        assertTrue(blobs.blobs.isEmpty())
    }

    @Test fun aFileWhoseHashDoesNotMatchIsNotKept() {
        val content = bytes(FileTransfers.CHUNK + 5)
        val id = UUID.randomUUID().toString()
        assertNull(transfers.receive(state, offer(id, content, sha = FileMetadata.digest(bytes(3)))))
        assertNull(transfers.receive(state, chunk(id, 0, content.copyOfRange(0, FileTransfers.CHUNK), false)))
        refused(chunk(id, FileTransfers.CHUNK.toLong(), content.copyOfRange(FileTransfers.CHUNK, content.size), true))
        assertFalse(blobs.blobs.containsKey(id))
        assertNotEquals("available", record(id)!!.getString("state"))
    }

    @Test fun aFileInSeveralChunksIsKeptOnceAllArriveAndMatch() {
        val content = bytes(FileTransfers.CHUNK * 2 + 100)
        val id = offered(content)
        var offset = 0
        while (offset < content.size) {
            val end = minOf(content.size, offset + FileTransfers.CHUNK)
            assertNull(transfers.receive(state, chunk(id, offset.toLong(), content.copyOfRange(offset, end), end == content.size)))
            assertEquals(end.toLong(), record(id)!!.getLong("offset"))
            offset = end
        }
        assertEquals("available", record(id)!!.getString("state"))
        assertArrayEquals(content, blobs.blobs[id])
        assertArrayEquals(content, transfers.export(state, id))
        // Cleanup keeps the finished file and drops its chunks.
        transfers.cleanup(state)
        assertEquals(setOf(id), blobs.blobs.keys)
    }

    @Test fun anEmptyFileArrivesInOneEmptyChunk() {
        val id = offered(ByteArray(0))
        assertNull(transfers.receive(state, chunk(id, 0, "", true)))
        assertEquals("available", record(id)!!.getString("state"))
        assertArrayEquals(ByteArray(0), blobs.blobs[id])
    }

    @Test fun aReplayedChunkChangesNothingWhileItMatches() {
        val content = bytes(FileTransfers.CHUNK + 20)
        val id = offered(content)
        val first = content.copyOfRange(0, FileTransfers.CHUNK)
        val last = content.copyOfRange(FileTransfers.CHUNK, content.size)
        assertNull(transfers.receive(state, chunk(id, 0, first, false)))
        val receiving = record(id).toString()
        assertNull(transfers.receive(state, chunk(id, 0, first, false)))
        assertEquals(receiving, record(id).toString())
        // A replay at the same offset with other bytes is refused.
        refused(chunk(id, 0, first.copyOf().also { it[0] = (it[0] + 1).toByte() }, false))
        assertNull(transfers.receive(state, chunk(id, FileTransfers.CHUNK.toLong(), last, true)))
        val available = record(id).toString()
        // Once the file is kept, replays are checked against it.
        assertNull(transfers.receive(state, chunk(id, 0, first, false)))
        assertNull(transfers.receive(state, chunk(id, FileTransfers.CHUNK.toLong(), last, true)))
        assertEquals(available, record(id).toString())
        refused(chunk(id, FileTransfers.CHUNK.toLong(), last.copyOf().also { it[0] = (it[0] + 1).toByte() }, true))
        assertArrayEquals(content, blobs.blobs[id])
    }

    @Test fun anExpiredFilesTombstoneIgnoresALaterOffer() {
        val content = bytes(8)
        val id = offered(content)
        record(id)!!.put("expires_at", now() - 1)
        transfers.expire(state)
        assertNull(record(id))
        assertTrue(state.getJSONObject("expired_files").has(id))
        assertNull(transfers.receive(state, offer(id, content)))
        assertNull(record(id))
        assertNull(transfers.receive(state, chunk(id, 0, content, true)))
        assertNull(record(id))
        assertTrue(blobs.blobs.isEmpty())
    }
}
