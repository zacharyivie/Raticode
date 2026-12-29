package dev.raticode.mobile.live

import dev.raticode.mobile.protocol.v2.TlsProbeChecks
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.*
import org.junit.Assume.assumeTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.IOException
import java.security.MessageDigest

/** The phone's file streams against this checkout's desktop listener, over real TCP and TLS. */
class FileStreamsInteropTest {
    @get:Rule val folder = TemporaryFolder()
    private val fixtures = TlsProbeChecks { name -> javaClass.classLoader!!.getResourceAsStream(name)!!.use { it.readBytes() } }
    private var desktop: Process? = null
    private lateinit var about: JSONObject
    private lateinit var streams: FileStreams
    private lateinit var cache: StreamCache
    private var online = true

    private fun start(delay: Int = 0, pin: String? = null) {
        val root = File("../../..").canonicalFile
        assumeTrue("Needs the repository .venv", File(root, ".venv/bin/python").canExecute())
        val certificate = folder.newFile("phone.pem").apply {
            writeText("-----BEGIN CERTIFICATE-----\n" + java.util.Base64.getMimeEncoder(64, "\n".toByteArray()).encodeToString(fixtures.certificate("mobile").encoded) + "\n-----END CERTIFICATE-----\n")
        }
        desktop = ProcessBuilder(File(root, ".venv/bin/python").path, "-u", "-m", "tests.helpers.file_stream_desktop", folder.newFolder("desktop").path,
            certificate.path, "--delay", "$delay").directory(root).apply {
            environment()["PYTHONPATH"] = File(root, "src").path + File.pathSeparator + root.path
            redirectError(ProcessBuilder.Redirect.INHERIT)
        }.start()
        about = answer()
        val expected = (pin ?: about.getString("pin")).chunked(2).map { it.toInt(16).toByte() }.toByteArray()
        streams = FileStreams {
            if (!online) null else StreamRoute(DeviceEndpoint("127.0.0.1", about.getInt("port"), DevicePath.WIFI), {}, fixtures.identity("mobile"), expected,
                about.getString("phone"), about.getString("desktop"))
        }
        // The cache's own checks: sealed bytes open only for the file, version and place they were sealed for.
        cache = StreamCache(folder.newFolder("cache"), { plain, aad -> sha(aad) + sha(plain) + plain }, { sealed, aad ->
            val plain = sealed.copyOfRange(64, sealed.size)
            require(sealed.copyOfRange(0, 32).contentEquals(sha(aad)) && sealed.copyOfRange(32, 64).contentEquals(sha(plain))); plain
        })
    }

    private fun sha(bytes: ByteArray) = MessageDigest.getInstance("SHA-256").digest(bytes)
    private fun hex(bytes: ByteArray) = bytes.joinToString("") { "%02x".format(it) }
    private fun source(name: String) = about.getJSONObject("sources").getJSONObject(name)
    private fun tell(command: String): JSONObject {
        desktop!!.outputStream.write("$command\n".toByteArray()); desktop!!.outputStream.flush()
        return answer()
    }
    /** One line at a time, so no reader holds back lines for the next. */
    private fun answer(): JSONObject {
        val line = StringBuilder()
        while (true) { val c = desktop!!.inputStream.read(); if (c < 0 || c == '\n'.code) break; line.append(c.toChar()) }
        return JSONObject(line.toString())
    }

    @After fun stop() { if (::streams.isInitialized) streams.close(); desktop?.destroyForcibly()?.waitFor() }

    @Test(timeout = 60000) fun aLargeFileStreamsWholeAndByPartsWithoutBeingHeld() {
        start()
        StreamedFile(streams, cache, source("large")).use { file ->
            assertEquals(about.getLong("size"), file.size)
            assertEquals("film.mp4", file.info.name)
            // A seek near the end asks only for that part.
            val end = ByteArray(1000)
            assertEquals(1000, file.readAt(file.size - 1000, end, 0, 1000))
            assertEquals(-1, file.readAt(file.size, end, 0, 1000))
            val digest = MessageDigest.getInstance("SHA-256"); var most = 0
            file.copyTo(object : java.io.OutputStream() {
                override fun write(b: Int) = error("byte at a time")
                override fun write(b: ByteArray, off: Int, len: Int) { digest.update(b, off, len); most = maxOf(most, len) }
            })
            assertEquals(about.getString("sha256"), hex(digest.digest()))
            assertTrue(most <= FileStreams.BLOCK)
        }
        // A file read before opens again, whole and checked, without the computer.
        streams.close(); online = false
        val again = ByteArrayOutputStream()
        StreamedFile(streams, cache, source("large")).use { it.copyTo(again) }
        assertEquals(about.getString("sha256"), hex(sha(again.toByteArray())))
    }

    @Test(timeout = 60000) fun aDroppedConnectionGoesOnWhereItStopped() {
        start()
        StreamedFile(streams, cache, source("large")).use { file ->
            val received = ByteArrayOutputStream(); var dropped = false
            file.copyTo(received) { done -> if (!dropped && done > file.size / 3) { dropped = true; tell("cut") } }
            assertEquals(about.getString("sha256"), hex(sha(received.toByteArray())))
        }
        assertTrue(tell("counts").getInt("opened") >= 2)
    }

    @Test(timeout = 60000) fun aChangedFileIsNeverMixedWithItsOldParts() {
        start()
        StreamedFile(streams, cache, source("small")).use { file ->
            assertEquals("hello", String(file.start(100)))
        }
        tell("change")
        StreamedFile(streams, cache, source("small")).use { file -> assertEquals("changed", String(file.start(100))) }
    }

    @Test(timeout = 60000) fun retryingAfterAChangeCannotReadNewBytesUnderTheOldVersion() {
        start()
        StreamedFile(streams, cache, source("small")).use { file ->
            streams.close()
            tell("change")
            repeat(2) {
                val refused = assertThrows(StreamRefused::class.java) { file.start(5) }
                assertEquals("changed", refused.code)
            }
            assertNull(cache.block(StreamCache.key(source("small")), file.info.version, 0))
        }
        StreamedFile(streams, cache, source("small")).use { assertEquals("changed", String(it.start(10))) }
    }

    @Test(timeout = 60000) fun aRefusalSaysWhyAndTheConnectionStays() {
        start()
        val refused = assertThrows(StreamRefused::class.java) { StreamedFile(streams, cache, source("secret")) }
        assertTrue(refused.detail, refused.detail.isNotBlank())
        StreamedFile(streams, cache, source("small")).use { assertEquals(5, it.size) }
        assertEquals(1, tell("counts").getInt("opened"))
    }

    /** A connection that stops answering is given up, so it can't hold up the files opened after it. */
    @Test(timeout = 60000) fun anAnswerThatNeverComesEndsTheConnection() {
        start()
        val stuck = streams.link()
        assertThrows(IOException::class.java) { stuck.call("open", JSONObject().put("source", source("large")), 0) }
        assertTrue(stuck.closed)
        StreamedFile(streams, cache, source("small")).use { assertEquals("hello", String(it.start(100))) }
        assertEquals(2, tell("counts").getInt("opened"))
    }

    @Test(timeout = 60000) fun anotherComputersIdentityIsRefused() {
        start(pin = "00".repeat(32))
        assertThrows(IOException::class.java) { StreamedFile(streams, cache, source("small")) }
    }

    /** On a network with a 20 ms round trip, reading ahead keeps the data coming instead of waiting for each part. */
    @Test(timeout = 60000) fun aSlowRoundTripDoesntSlowEachPart() {
        start(delay = 10)
        StreamedFile(streams, cache, source("small")).use { it.start(5) }
        val started = System.nanoTime()
        StreamedFile(streams, cache, source("large")).use { it.copyTo(ByteArrayOutputStream()) }
        val millis = (System.nanoTime() - started) / 1_000_000
        println("11 MB at a 20 ms round trip: $millis ms")
        // One 256 KiB block for each round trip would take 44 trips, and the old 16 KiB chunks 700.
        assertTrue("$millis ms", millis < 5000)
    }

    @Test fun theUsersLimitHoldsAndAnyFileCanBeRemoved() {
        val place = folder.newFolder("limited")
        val kept = StreamCache(place, { plain, _ -> plain }, { sealed, _ -> sealed }, { 1L shl 40 })
        val names = listOf("a", "b", "c").map { it.repeat(64) }
        val block = ByteArray(FileStreams.BLOCK) { 7 }
        fun read(key: String, blocks: Int, at: Long) {
            kept.putNote(key, "about", JSONObject().put("name", "$key.mp4").put("size", 9L * FileStreams.BLOCK).put("version", "v"))
            kept.putNote(key, StreamCache.THUMB, JSONObject().put("version", "v"), ByteArray(100))
            repeat(blocks) { kept.put(key, "v", it.toLong(), block) }
            place.listFiles()!!.filter { it.name.startsWith(key) }.forEach { it.setLastModified(at) }
        }
        var limit = Long.MAX_VALUE
        kept.limit = { limit }
        val now = System.currentTimeMillis()
        read(names[0], 3, now - 3000); read(names[1], 3, now - 2000)
        assertEquals(listOf(names[1], names[0]), kept.kept().map { it.key })
        assertEquals("${names[0]}.mp4", kept.kept()[1].name); assertEquals(9L * FileStreams.BLOCK, kept.kept()[0].size)
        assertEquals(place.listFiles()!!.sumOf { it.length() }, kept.total())
        // Lowered: the file opened longest ago goes, its thumbnail stays.
        limit = 4 * StreamCache.RECORD
        kept.trim()
        assertEquals(listOf(names[1]), kept.kept().map { it.key })
        assertNotNull(kept.note(names[0], StreamCache.THUMB))
        // A file larger than the limit keeps what fits and never goes past it.
        read(names[2], 9, now)
        assertTrue(kept.total() <= limit); assertEquals(listOf(names[2]), kept.kept().map { it.key })
        assertNotNull(kept.block(names[2], "v", 0)); assertNull(kept.block(names[2], "v", 8))
        kept.remove(listOf(names[2]))
        assertTrue(kept.kept().isEmpty()); assertNotNull(kept.note(names[2], StreamCache.THUMB))
        kept.removePreviews()
        assertEquals(0, place.listFiles()!!.size); assertEquals(0, kept.total())
    }

    @Test fun limitsToChooseFromFitThePhone() {
        val gb = 1L shl 30
        assertEquals(listOf(gb / 2, gb, 2 * gb, 3 * gb, PhoneStorage.NO_LIMIT), PhoneStorage.choices(4 * gb, PhoneStorage.NO_LIMIT))
        // A limit set when the phone had more room stays a choice.
        assertEquals(listOf(gb / 2, 50 * gb, PhoneStorage.NO_LIMIT), PhoneStorage.choices(gb, 50 * gb))
    }

    @Test fun blocksOpenOnlyInTheirPlaceAndLeastUsedFilesMakeWay() {
        var short = false
        val place = folder.newFolder("small-cache")
        fun free() = if (short && place.listFiles()!!.isNotEmpty()) 0 else 1L shl 40
        val kept = StreamCache(place, { plain, aad -> sha(aad) + plain }, { sealed, aad ->
            require(sealed.copyOfRange(0, 32).contentEquals(sha(aad))); sealed.copyOfRange(32, sealed.size) }, ::free)
        val a = "a".repeat(64); val b = "b".repeat(64)
        kept.put(a, "v1", 3, byteArrayOf(1, 2, 3))
        assertArrayEquals(byteArrayOf(1, 2, 3), kept.block(a, "v1", 3))
        assertNull(kept.block(a, "v2", 3)); assertNull(kept.block(a, "v1", 2)); assertNull(kept.block(b, "v1", 3))
        // Short on space, another file makes way, never the one being read.
        short = true
        kept.put(b, "v1", 0, byteArrayOf(4))
        assertNull(kept.block(a, "v1", 3)); assertArrayEquals(byteArrayOf(4), kept.block(b, "v1", 0))
        // With no other file to make way, a part isn't kept, and the phone's last space is left alone.
        kept.put(b, "v1", 1, byteArrayOf(5)); assertNull(kept.block(b, "v1", 1))
        kept.prune(System.currentTimeMillis() + 15 * 86_400_000L)
        assertEquals(0, place.listFiles()!!.size)
    }
}
