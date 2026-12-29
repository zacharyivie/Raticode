package dev.raticode.mobile.live

import java.nio.ByteBuffer
import java.security.SecureRandom
import javax.crypto.Cipher
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec
import javax.crypto.spec.SecretKeySpec

/**
 * Seals [DeviceStore]'s files with envelope encryption: AES-256-GCM under a random data key held in this process, and
 * that key stored in each file wrapped by the Android Keystore key ([keystoreKey]), which never leaves the Keystore.
 *
 * The Keystore encrypts in another process, or in secure hardware, and takes longer for each byte the more it is given:
 * a 4 MB journal took about half a second to seal on an emulator, for every message and answer. It now handles only the
 * 32-byte key, once per process and once more for each other process's file read back. The data key is as exposed as the
 * journal itself, which this process already holds decrypted; on disk nothing opens without the Keystore.
 *
 * A file is `3 | wrap IV (12) | wrapped data key and tag (48) | IV (12) | ciphertext and tag`. Each file carries its own
 * wrapped key, so no file depends on another being written first. Files from before this (`2 | IV | ciphertext and tag`,
 * sealed by the Keystore key itself) still open.
 */
internal class DataSeal(private val keystoreKey: () -> SecretKey) {
    /** One process's data key with its wrapped form. Safe to use from any thread, outside the store's lock. */
    class Key internal constructor(private val key: SecretKey, private val wrapped: ByteArray) {
        fun seal(plain: ByteArray, aad: ByteArray): ByteArray {
            val cipher = Cipher.getInstance(AES_GCM)
            cipher.init(Cipher.ENCRYPT_MODE, key); cipher.updateAAD(aad)
            val iv = cipher.iv.also { check(it.size == IV) }
            val header = 1 + WRAPPED + IV
            val out = ByteArray(header + cipher.getOutputSize(plain.size))
            out[0] = VERSION; wrapped.copyInto(out, 1); iv.copyInto(out, 1 + WRAPPED)
            val written = cipher.doFinal(plain, 0, plain.size, out, header)
            return if (header + written == out.size) out else out.copyOf(header + written)
        }
    }

    private var current: Key? = null
    private val opened = object : LinkedHashMap<ByteBuffer, SecretKey>(8, 0.75f, true) {
        override fun removeEldestEntry(eldest: Map.Entry<ByteBuffer, SecretKey>) = size > KEPT_KEYS
    }

    /** This process's data key, made and wrapped on first use. */
    @Synchronized fun key(): Key = current ?: run {
        val raw = ByteArray(KEY).also { SecureRandom().nextBytes(it) }
        try {
            val cipher = Cipher.getInstance(AES_GCM)
            cipher.init(Cipher.ENCRYPT_MODE, keystoreKey()); cipher.updateAAD(WRAP_AAD)
            val wrapped = cipher.iv.also { check(it.size == IV) } + cipher.doFinal(raw)
            check(wrapped.size == WRAPPED)
            val data = SecretKeySpec(raw, "AES")
            opened[ByteBuffer.wrap(wrapped)] = data
            Key(data, wrapped)
        } finally { raw.fill(0) }
    }.also { current = it }

    fun seal(plain: ByteArray, aad: ByteArray): ByteArray = key().seal(plain, aad)

    /** Opens a file of either format; anything altered, cut short or sealed for another purpose ([aad]) throws. */
    @Synchronized fun open(bytes: ByteArray, aad: ByteArray): ByteArray {
        require(bytes.isNotEmpty())
        val cipher = Cipher.getInstance(AES_GCM)
        val start = when (bytes[0]) {
            KEYSTORE_VERSION -> { require(bytes.size >= 1 + IV + TAG); cipher.init(Cipher.DECRYPT_MODE, keystoreKey(), GCMParameterSpec(TAG * 8, bytes, 1, IV)); 1 + IV }
            VERSION -> {
                require(bytes.size >= OVERHEAD)
                cipher.init(Cipher.DECRYPT_MODE, unwrap(bytes.copyOfRange(1, 1 + WRAPPED)), GCMParameterSpec(TAG * 8, bytes, 1 + WRAPPED, IV))
                1 + WRAPPED + IV
            }
            else -> throw IllegalArgumentException("Unknown protected file version")
        }
        cipher.updateAAD(aad)
        return cipher.doFinal(bytes, start, bytes.size - start)
    }

    private fun unwrap(wrapped: ByteArray): SecretKey = opened[ByteBuffer.wrap(wrapped)] ?: run {
        val cipher = Cipher.getInstance(AES_GCM)
        cipher.init(Cipher.DECRYPT_MODE, keystoreKey(), GCMParameterSpec(TAG * 8, wrapped, 0, IV)); cipher.updateAAD(WRAP_AAD)
        val raw = cipher.doFinal(wrapped, IV, wrapped.size - IV)
        try { require(raw.size == KEY); SecretKeySpec(raw, "AES") } finally { raw.fill(0) }
    }.also { opened[ByteBuffer.wrap(wrapped)] = it }

    /** The Keystore key was deleted: the next file is sealed with a new data key, wrapped by the new Keystore key. */
    @Synchronized fun forget() { current = null; opened.clear() }

    companion object {
        private const val AES_GCM = "AES/GCM/NoPadding"
        private const val VERSION: Byte = 3
        private const val KEYSTORE_VERSION: Byte = 2
        private const val KEY = 32
        private const val IV = 12
        private const val TAG = 16
        private const val WRAPPED = IV + KEY + TAG
        /** How much longer than its content a sealed file is. */
        const val OVERHEAD = 1 + WRAPPED + IV + TAG
        private const val KEPT_KEYS = 32
        private val WRAP_AAD = "device-data-key-v3".toByteArray()
    }
}
