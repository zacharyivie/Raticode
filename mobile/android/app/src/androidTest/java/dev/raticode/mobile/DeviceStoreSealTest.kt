package dev.raticode.mobile

import android.app.Application
import android.os.SystemClock
import android.util.Log
import androidx.test.platform.app.InstrumentationRegistry
import dev.raticode.mobile.live.DeviceStore
import org.json.JSONArray
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import java.io.File
import java.security.KeyStore
import java.util.UUID
import javax.crypto.Cipher
import javax.crypto.SecretKey

/**
 * [DeviceStore] against the real Android Keystore and Android's own JSON. A phone updated from an older version still
 * has files the Keystore key sealed itself; they open, and the next save rewrites the journal in the new format.
 */
class DeviceStoreSealTest {
    private val app = InstrumentationRegistry.getInstrumentation().targetContext.applicationContext as Application
    private val journal = File(app.noBackupFilesDir, "device-v2.bin")
    private lateinit var store: DeviceStore

    @Before fun fresh() { store = DeviceStore(app); store.reset(); store.save(store.load()) }
    @After fun clean() { store.reset(); store.close() }

    private fun keystoreKey() = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }.getKey("raticode.device.data.v2", null) as SecretKey
    private fun sealedByTheKeystore(plain: ByteArray, purpose: String) = Cipher.getInstance("AES/GCM/NoPadding").run {
        init(Cipher.ENCRYPT_MODE, keystoreKey()); updateAAD(purpose.toByteArray()); byteArrayOf(2) + iv + doFinal(plain)
    }
    private fun state(messages: Int) = JSONObject().put("device_id", "phone").put("sequence", 5_000_000_000L).put("ratio", 0.5).put("peer", JSONObject.NULL)
        .put("messages", JSONArray().also { list -> repeat(messages) { list.put(JSONObject().put("id", "m$it").put("history_index", it.toLong()).put("text", "Line \"$it\"\n\tC:\\a/b é 漢 😀 \u0001\u2028 ".repeat(30))) } })

    /**
     * Fails before the change, whatever the phone's speed: every save then sealed the whole journal with the Keystore
     * key, and so took longer than that step alone takes here.
     */
    @Test fun savingALargeJournalTakesLessTimeThanTheKeystoreNeedsToSealIt() {
        val state = state(4000)
        val plain = state.toString().toByteArray()
        assertTrue("${plain.size}", plain.size > 4 * 1024 * 1024)
        val saves = mutableListOf<Long>(); val seals = mutableListOf<Long>()
        repeat(5) {
            var at = SystemClock.elapsedRealtimeNanos(); store.save(state); saves += SystemClock.elapsedRealtimeNanos() - at
            at = SystemClock.elapsedRealtimeNanos(); sealedByTheKeystore(plain, "device-v2"); seals += SystemClock.elapsedRealtimeNanos() - at
        }
        val save = saves.sorted()[2] / 1e6; val seal = seals.sorted()[2] / 1e6
        Log.i("DeviceStoreSeal", "bytes=${plain.size} save=$save ms keystore=$seal ms")
        assertTrue("A save took $save ms; the Keystore alone takes $seal ms", save < seal)
        assertEquals(state.toString(), store.load().toString())
    }

    @Test fun aJournalFromAnOlderVersionOpensAndMovesToTheNewSeal() {
        val state = state(20)
        journal.writeBytes(sealedByTheKeystore(state.toString().toByteArray(), "device-v2"))
        store.close(); store = DeviceStore(app)
        assertEquals(state.toString(), store.load().toString())
        store.save(store.load())
        assertEquals(3, journal.readBytes()[0].toInt())
        // The next start of the app reads it with the Keystore's help alone.
        store.close(); store = DeviceStore(app)
        assertEquals(state.toString(), store.load().toString())
    }

    @Test fun filesAndScreensFromAnOlderVersionStillOpen() {
        val id = UUID.randomUUID().toString(); val bytes = ByteArray(40_000) { it.toByte() }
        File(File(app.noBackupFilesDir, "device-files-v2"), id).writeBytes(sealedByTheKeystore(bytes, "device-file-v2:$id"))
        File(app.noBackupFilesDir, "device-views-v2.bin").writeBytes(sealedByTheKeystore(bytes, "device-views-v2"))
        assertArrayEquals(bytes, store.readBlob(id))
        assertArrayEquals(bytes, store.readViews())
    }

    @Test fun nothingReadableIsWrittenToTheFile() {
        store.save(state(3).put("secret", "do-not-find-this-text"))
        assertFalse(String(journal.readBytes(), Charsets.ISO_8859_1).contains("do-not-find-this-text"))
    }

    @Test fun theSavedTextIsWhatAndroidWrites() {
        val state = state(3)
        for (code in 0..0xff) state.put("k${code.toChar()}", "v${code.toChar()}")
        state.put("f", 0.1f).put("d", 1e300).put("whole", 3.0).put("min", Long.MIN_VALUE).put("other", StringBuilder("text"))
        store.save(state)
        assertEquals(state.toString(), store.load().toString())
        assertEquals(JSONObject(state.toString()).toString(), store.load().toString())
    }
}
