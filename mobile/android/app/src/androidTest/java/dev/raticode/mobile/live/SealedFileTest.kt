package dev.raticode.mobile.live

import androidx.test.platform.app.InstrumentationRegistry
import org.junit.After
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Before
import org.junit.Test
import java.io.File
import java.security.KeyStore

/**
 * SealedFile keeps the phone board and people list sealed under a Keystore key. These checks use their own Keystore
 * aliases and a folder of their own, and remove both afterwards; only the last one touches the phone board's file, and
 * it puts back whatever was there.
 */
class SealedFileTest {
    private val aliasA = "raticode.test.sealed-file.a"
    private val aliasB = "raticode.test.sealed-file.b"
    private lateinit var dir: File
    private lateinit var path: File

    @Before fun setUp() {
        // The app's no-backup folder, not the test APK's: the test runs under the app's uid, which can't write there.
        dir = File(InstrumentationRegistry.getInstrumentation().targetContext.noBackupFilesDir, "sealed-file-test")
        dir.deleteRecursively()
        assertTrue(dir.mkdirs())
        path = File(dir, "sealed.bin")
    }

    @After fun tearDown() {
        dir.deleteRecursively()
        val store = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        listOf(aliasA, aliasB).forEach { if (store.containsAlias(it)) store.deleteEntry(it) }
    }

    private fun sealed(alias: String = aliasA, aad: String = "test-v1", maxBytes: Int = 4096) = SealedFile(path, alias, aad, maxBytes)

    private fun assertThrows(what: String, block: () -> Unit) {
        try { block() } catch (_: Exception) { return }
        fail("$what should have thrown")
    }

    private val plain = "Water the plants every morning".toByteArray()

    @Test fun writeThenReadReturnsTheSameBytes() {
        sealed().write(plain.copyOf())
        assertArrayEquals(plain, sealed().read())
        // The file holds the version byte, the IV and the sealed bytes, never the plain text.
        assertFalse(String(path.readBytes(), Charsets.ISO_8859_1).contains("Water the plants"))
    }

    @Test fun readOfAMissingFileIsNull() {
        assertNull(sealed().read())
    }

    @Test fun writeOfNullRemovesTheFile() {
        sealed().write(plain.copyOf())
        assertTrue(path.exists())
        sealed().write(null)
        assertFalse(path.exists())
        assertNull(sealed().read())
    }

    @Test fun aFlippedByteAfterTheIvIsRefused() {
        sealed().write(plain.copyOf())
        val bytes = path.readBytes()
        for (index in listOf(13, bytes.size / 2, bytes.size - 1)) {
            val tampered = bytes.copyOf().also { it[index] = (it[index].toInt() xor 0x01).toByte() }
            path.writeBytes(tampered)
            assertThrows("a flipped byte at $index") { sealed().read() }
        }
    }

    @Test fun aFileFromAnotherKeyOrAadIsRefused() {
        sealed().write(plain.copyOf())
        // A restored phone: the file came back but the Keystore key behind it didn't.
        assertThrows("another alias") { sealed(alias = aliasB).read() }
        assertThrows("another aad") { sealed(aad = "test-v2").read() }
        assertArrayEquals(plain, sealed().read())
    }

    @Test fun aWrongVersionByteOrAShortFileIsRefused() {
        sealed().write(plain.copyOf())
        val bytes = path.readBytes()
        path.writeBytes(bytes.copyOf().also { it[0] = 2 })
        assertThrows("version byte 2") { sealed().read() }
        path.writeBytes(bytes.copyOf(28))
        assertThrows("a 28-byte file") { sealed().read() }
    }

    @Test fun sizeLimitsAreKept() {
        val max = 256
        path.writeBytes(ByteArray(max + 1).also { it[0] = 1 })
        assertThrows("a file over maxBytes") { sealed(maxBytes = max).read() }
        path.delete()
        assertThrows("plain bytes over maxBytes - 29") { sealed(maxBytes = max).write(ByteArray(max - 28)) }
        assertFalse(path.exists())
        val largest = ByteArray(max - 29) { it.toByte() }
        sealed(maxBytes = max).write(largest.copyOf())
        assertTrue(path.length() == max.toLong())
        assertArrayEquals(largest, sealed(maxBytes = max).read())
    }

    @Test fun onlyTheBakFileStillReads() {
        sealed().write(plain.copyOf())
        val bak = File(path.path + ".bak")
        assertTrue(path.renameTo(bak))
        assertFalse(path.exists())
        // AtomicFile puts the backup back in place before reading it.
        assertArrayEquals(plain, sealed().read())
    }

    @Test fun junkInThePhoneBoardStartsANewBoardWithTheLostNotice() {
        val app = InstrumentationRegistry.getInstrumentation().targetContext.applicationContext
        val board = File(app.noBackupFilesDir, "phone-board-v1.bin")
        val bak = File(board.path + ".bak")
        val savedBoard = board.takeIf { it.exists() }?.readBytes()
        val savedBak = bak.takeIf { it.exists() }?.readBytes()
        try {
            bak.delete()
            board.parentFile?.mkdirs()
            board.writeBytes("this is not a sealed phone board, only junk text".toByteArray())
            PhoneBoardStore.reset()
            PhoneBoardStore.load(app)
            assertTrue(PhoneBoardStore.tickets.isEmpty())
            assertTrue(PhoneBoardStore.lost)
            assertFalse(board.exists())
            assertFalse(bak.exists())
        } finally {
            PhoneBoardStore.reset()
            board.delete(); bak.delete()
            savedBoard?.let { board.writeBytes(it) }
            savedBak?.let { bak.writeBytes(it) }
        }
    }
}
