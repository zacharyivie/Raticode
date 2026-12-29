package dev.raticode.mobile.live

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertThrows
import org.junit.Test
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey

class DataSealTest {
    private val aad = "journal".toByteArray()
    private val plain = ByteArray(100_000) { (it * 31).toByte() }
    private fun aes(): SecretKey = KeyGenerator.getInstance("AES").apply { init(256) }.generateKey()
    private var keystore = aes()
    private var keystoreUses = 0
    private fun seal() = DataSeal { keystoreUses++; keystore }

    /** What the app wrote before: the Keystore key sealing the whole file. */
    private fun sealedBefore(): ByteArray = Cipher.getInstance("AES/GCM/NoPadding").run {
        init(Cipher.ENCRYPT_MODE, keystore); updateAAD(aad); byteArrayOf(2) + iv + doFinal(plain)
    }

    @Test fun theKeystoreWrapsOneKeyHoweverManyFilesAreSealed() {
        val seal = seal()
        val files = List(20) { seal.seal(plain, aad) }
        files.forEach { assertArrayEquals(plain, seal.open(it, aad)) }
        assertEquals(1, keystoreUses)
        assertEquals(plain.size + DataSeal.OVERHEAD, files[0].size)
        // Each save has its own IV, so equal journals don't look equal on disk.
        assertEquals(20, files.map { it.copyOfRange(61, 73).toList() }.toSet().size)
    }

    @Test fun anotherProcessOpensAFileWithOneMoreKeystoreUse() {
        val file = seal().seal(plain, aad)
        keystoreUses = 0
        val next = seal()
        repeat(3) { assertArrayEquals(plain, next.open(file, aad)) }
        assertEquals(1, keystoreUses)
        // It seals with a data key of its own.
        assertFalse(file.copyOfRange(1, 61).contentEquals(next.seal(plain, aad).copyOfRange(1, 61)))
    }

    @Test fun filesFromBeforeStillOpen() = assertArrayEquals(plain, seal().open(sealedBefore(), aad))

    @Test fun anEmptyFileKeepsItsSeal() {
        val seal = seal()
        assertArrayEquals(ByteArray(0), seal.open(seal.seal(ByteArray(0), aad), aad))
    }

    @Test fun alteredShortenedAndMovedFilesAreRefused() {
        val seal = seal()
        for (file in listOf(seal.seal(plain, aad), sealedBefore())) {
            for (at in listOf(0, 1, 12, 13, 60, 61, 72, 73, 5000, file.size - 1)) {
                val altered = file.copyOf().also { it[at] = (it[at].toInt() xor 1).toByte() }
                assertThrows("byte $at", Exception::class.java) { seal.open(altered, aad) }
            }
            for (length in listOf(0, 1, 28, 60, 88, file.size - 1))
                assertThrows("length $length", Exception::class.java) { seal.open(file.copyOf(length), aad) }
            assertThrows(Exception::class.java) { seal.open(file, "another file".toByteArray()) }
        }
    }

    @Test fun aResetSealsUnderTheNewKeystoreKeyAndTheOldFilesStayShut() {
        val seal = seal()
        val old = seal.seal(plain, aad)
        seal.forget(); keystore = aes()
        assertThrows(Exception::class.java) { seal.open(old, aad) }
        assertArrayEquals(plain, seal().open(seal.seal(plain, aad), aad))
    }
}
