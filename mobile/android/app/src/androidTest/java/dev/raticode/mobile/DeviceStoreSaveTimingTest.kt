package dev.raticode.mobile

import android.app.Application
import android.os.SystemClock
import android.util.Log
import androidx.test.platform.app.InstrumentationRegistry
import dev.raticode.mobile.live.DeviceStore
import dev.raticode.mobile.live.LiveHistory
import dev.raticode.mobile.live.LiveJournal
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assume.assumeTrue
import org.junit.Test
import java.io.File
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey

/**
 * Measures how long DeviceStore.save takes for states of growing size (UI-wait audit
 * finding 17: every save rewrites the whole encrypted state on the live sync thread).
 * It only measures, so it runs on request:
 * `am instrument -w -e storeTiming true -e class dev.raticode.mobile.DeviceStoreSaveTimingTest ...`
 * Each size logs one "StoreTiming" line with the median and slowest of five runs: the
 * whole save and load, then its possible parts: Android's own JSON text, AES-GCM with
 * the AndroidKeyStore key (how DeviceStore sealed files before DataSeal), the same with
 * a key held in the app's memory (how it does now), and writing the file. `-e storeTimingMaxBytes N` skips larger sizes.
 */
class DeviceStoreSaveTimingTest {
    private fun state(target: Int): JSONObject {
        val history = JSONArray()
        val text = "Rem replied with a summary of the change and the checks it ran. ".repeat(14)
        var size = 0
        var index = 0
        while (size < target - 2048) {
            val entry = JSONObject().put("id", "msg-%08d".format(index)).put("role", if (index % 2 == 0) "user" else "rem")
                .put("created_at", "2026-12-09T14:45:25.469480+00:00").put("thread_id", "d1b5bc6b-9fa7-43a0-b333-309714bca7a2").put("body", text)
            history.put(entry)
            size += entry.toString().length + 1
            index++
        }
        return JSONObject().put("device_id", "timing").put("peer", JSONObject()).put("history", history).put("outbox", JSONArray())
    }

    @Test
    fun timeSaves() {
        assumeTrue(InstrumentationRegistry.getArguments().getString("storeTiming") == "true")
        val app = InstrumentationRegistry.getInstrumentation().targetContext.applicationContext as Application
        val store = DeviceStore(app)
        store.reset()
        // 256 KiB and 1 MiB: a phone with little history. 8 MiB: a full thread-history
        // cache (LiveHistory.CACHE_BYTES). The last is the journal's hard cap.
        val maxBytes = InstrumentationRegistry.getArguments().getString("storeTimingMaxBytes")?.toIntOrNull() ?: Int.MAX_VALUE
        val sizes = listOf(256 * 1024, 1024 * 1024, 4 * 1024 * 1024, LiveHistory.CACHE_BYTES, 16 * 1024 * 1024, LiveJournal.MAX_JOURNAL_BYTES - 64 * 1024)
            .filter { it <= maxBytes }
        val memoryKey = KeyGenerator.getInstance("AES").apply { init(256) }.generateKey()
        val scratch = File(app.cacheDir, "store-timing.bin")
        fun encrypt(key: SecretKey, plain: ByteArray) = Cipher.getInstance("AES/GCM/NoPadding").run { init(Cipher.ENCRYPT_MODE, key); updateAAD("device-v2".toByteArray()); doFinal(plain) }
        for (size in sizes) {
            val json = state(size)
            val bytes = json.toString().length
            val str = mutableListOf<Long>(); val saves = mutableListOf<Long>(); val loads = mutableListOf<Long>()
            repeat(5) {
                var t = SystemClock.elapsedRealtimeNanos(); json.toString(); str += SystemClock.elapsedRealtimeNanos() - t
                t = SystemClock.elapsedRealtimeNanos(); store.save(json); saves += SystemClock.elapsedRealtimeNanos() - t
                t = SystemClock.elapsedRealtimeNanos(); store.load(); loads += SystemClock.elapsedRealtimeNanos() - t
            }
            val plain = json.toString().toByteArray()
            // DeviceStore's own key, which its first save made.
            val keystoreKey = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }.getKey("raticode.device.data.v2", null) as? SecretKey
            val keystore = mutableListOf<Long>(); val memory = mutableListOf<Long>(); val writes = mutableListOf<Long>()
            repeat(5) {
                var t = SystemClock.elapsedRealtimeNanos()
                if (keystoreKey != null) { encrypt(keystoreKey, plain); keystore += SystemClock.elapsedRealtimeNanos() - t }
                t = SystemClock.elapsedRealtimeNanos(); val sealed = encrypt(memoryKey, plain); memory += SystemClock.elapsedRealtimeNanos() - t
                t = SystemClock.elapsedRealtimeNanos(); scratch.writeBytes(sealed); writes += SystemClock.elapsedRealtimeNanos() - t
            }
            fun ms(list: List<Long>) = if (list.isEmpty()) "n/a" else list.sorted().let { "median=%.1f max=%.1f".format(it[it.size / 2] / 1e6, it.last() / 1e6) }
            Log.i("StoreTiming", "size=$bytes toString ${ms(str)} | save ${ms(saves)} | load ${ms(loads)}")
            Log.i("StoreTiming", "size=$bytes parts: keystore AES-GCM ${ms(keystore)} | in-memory-key AES-GCM ${ms(memory)} | file write ${ms(writes)}")
            System.gc()
        }
        scratch.delete()
        store.reset()
    }
}
