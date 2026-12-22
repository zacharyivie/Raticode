package dev.raticode.mobile.live

import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.AtomicFile
import java.io.File
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/**
 * A small file kept on this phone only, encrypted with AES-GCM under a key Android Keystore holds as [alias]: a version
 * byte, the 12-byte IV, then the sealed bytes, bound to [aad]. Put it in no-backup storage. A file the key can't open,
 * or one that is damaged, fails [read]; callers start again rather than guess.
 */
class SealedFile(file: File, private val alias: String, private val aad: String, private val maxBytes: Int) {
    private val atomic = AtomicFile(file)

    /** The plain bytes, or null when nothing is saved. Throws when the file can't be opened. Clear the bytes after use. */
    fun read(): ByteArray? {
        if (!atomic.baseFile.exists() && !File(atomic.baseFile.path + ".bak").exists()) return null
        val bytes = atomic.readFully()
        require(bytes.size in 29..maxBytes && bytes[0] == 1.toByte())
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.DECRYPT_MODE, secret(), GCMParameterSpec(128, bytes.copyOfRange(1, 13)))
        cipher.updateAAD(aad.toByteArray())
        return cipher.doFinal(bytes, 13, bytes.size - 13)
    }

    /** Saves [plain] in place of what was there, or removes the file for null. The caller clears [plain]. */
    fun write(plain: ByteArray?) {
        if (plain == null) { atomic.delete(); return }
        require(plain.size <= maxBytes - 29)
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.ENCRYPT_MODE, secret()); cipher.updateAAD(aad.toByteArray())
        val bytes = byteArrayOf(1) + cipher.iv + cipher.doFinal(plain)
        val out = atomic.startWrite()
        try { out.write(bytes); atomic.finishWrite(out) } catch (error: Exception) { atomic.failWrite(out); throw error }
    }

    fun delete() = atomic.delete()

    private fun secret(): SecretKey {
        val store = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        (store.getKey(alias, null) as? SecretKey)?.let { return it }
        return KeyGenerator.getInstance("AES", "AndroidKeyStore").apply {
            init(KeyGenParameterSpec.Builder(alias, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                .setKeySize(256).setBlockModes("GCM").setEncryptionPaddings("NoPadding").build())
        }.generateKey()
    }
}
