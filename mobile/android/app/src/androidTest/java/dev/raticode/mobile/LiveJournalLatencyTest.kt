package dev.raticode.mobile

import android.app.Application
import android.os.SystemClock
import android.util.Log
import androidx.lifecycle.ViewModelStore
import androidx.test.platform.app.InstrumentationRegistry
import dev.raticode.mobile.live.DeviceStore
import dev.raticode.mobile.live.LiveClient
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assume.assumeTrue
import org.junit.Test
import java.io.File
import java.util.UUID
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

/**
 * Times what a user waits for on a paired phone whose journal has grown to `-e journalLatencyBytes N`, against
 * `live-device-fixture.py` over the real TLS connection. It only measures, so it needs its own invitation argument:
 * `am instrument -w -e journalLatencyInvitationFile <path> -e class dev.raticode.mobile.LiveJournalLatencyTest ...`
 *
 * It logs one "JournalLatency" line with each sample in milliseconds: `start`, from creating the client to its saved
 * threads being ready; `commit`, from Send to the message leaving the box, just before it goes to the desktop; and
 * `reply`, from Send to the fixture's canned reply showing; and `cpu`, the sync thread's CPU time for that whole exchange. Every message must be answered exactly once.
 */
class LiveJournalLatencyTest {
    private val instrumentation = InstrumentationRegistry.getInstrumentation()
    private val app = instrumentation.targetContext.applicationContext as Application

    private fun waitFor(what: String, client: LiveClient, timeout: Long = 60_000, condition: () -> Boolean): Long {
        val started = SystemClock.elapsedRealtimeNanos()
        while (!condition()) {
            if (SystemClock.elapsedRealtimeNanos() - started > timeout * 1_000_000) throw AssertionError("$what: connected=${client.connected}; status=${client.status}")
            Thread.sleep(1)
        }
        return SystemClock.elapsedRealtimeNanos()
    }

    /** CPU time of the phone's one sync thread, in nanoseconds. Unlike the other samples it leaves out the Keystore's process and waiting. */
    private fun syncCpu(): Long = File("/proc/self/task").listFiles().orEmpty()
        .filter { runCatching { File(it, "comm").readText().trim() }.getOrNull() == "device-sync" }
        .sumOf { File(it, "schedstat").readText().substringBefore(' ').toLong() }

    /** Cached pages of other threads, shaped like the desktop's: Markdown text, a trace, and the received-event record. */
    private fun fill(state: JSONObject, target: Int) {
        val messages = state.optJSONArray("messages") ?: JSONArray()
        val received = state.optJSONObject("received") ?: JSONObject()
        val text = "Checked `LiveClient.kt` and ran the tests:\n\n- **667** passed\n- \"saved\" state kept its order\n\n".repeat(16)
        val trace = JSONObject().put("tools", "Read app/src/main/java/dev/raticode/mobile/live/LiveClient.kt\n".repeat(30)).put("notes", "Looked at the journal → saved it once.\n".repeat(12))
        var size = state.toString().length
        var index = 0
        while (size < target && index < 1900) {
            val thread = UUID.nameUUIDFromBytes("thread-${index / 40}".toByteArray()).toString()
            val id = UUID.nameUUIDFromBytes("message-$index".toByteArray()).toString()
            val message = JSONObject().put("id", id).put("thread", thread).put("text", text).put("history_index", index % 40)
                .put("state", if (index % 2 == 0) "Completed" else "Rem").put("source_id", id).put("offset", 0)
                .put("presentation", JSONObject().put("kind", "answer").put("groupId", id).put("trace", trace).put("durationMs", 48211).put("completedAt", "2026-12-20T14:45:25.469480+00:00"))
            messages.put(message)
            size += message.toString().length + 1
            repeat(2) { received.put(UUID.nameUUIDFromBytes("event-$index-$it".toByteArray()).toString(), "0123456789abcdef".repeat(4)); size += 108 }
            index++
        }
        state.put("messages", messages).put("received", received)
    }

    @Test fun startsSendsAndHearsBackWithAGrownJournal() {
        val arguments = InstrumentationRegistry.getArguments()
        val path = arguments.getString("journalLatencyInvitationFile")
        assumeTrue("Requires a fresh disposable fixture", path != null)
        val target = arguments.getString("journalLatencyBytes")?.toInt() ?: (4 * 1024 * 1024)
        val sends = arguments.getString("journalLatencySends")?.toInt() ?: 8
        DeviceStore(app).reset()
        val owners = ViewModelStore()
        lateinit var client: LiveClient
        fun open() = instrumentation.runOnMainSync { client = LiveClient(app); owners.put("latency", client) }
        open()
        try {
            instrumentation.runOnMainSync { client.preview(File(path!!).readText()); client.pair() }
            waitFor("paired", client) { client.connected && client.threads.isNotEmpty() }
            instrumentation.runOnMainSync { client.disconnect() }
            waitFor("disconnected", client) { !client.connected }
            instrumentation.runOnMainSync { owners.clear() }
            Thread.sleep(500)

            val store = DeviceStore(app)
            val state = store.load()
            fill(state, target)
            store.save(state)
            val bytes = state.toString().length
            store.close()

            val starts = mutableListOf<Long>()
            repeat(3) {
                if (it > 0) { instrumentation.runOnMainSync { owners.clear() }; Thread.sleep(300) }
                System.gc()
                val started = SystemClock.elapsedRealtimeNanos()
                open()
                starts += waitFor("started", client) { client.loaded && client.threads.isNotEmpty() } - started
            }
            instrumentation.runOnMainSync { client.foreground() }
            waitFor("reconnected", client) { client.connected }
            Thread.sleep(3000)

            val thread = client.threads.first().first
            val commits = mutableListOf<Long>(); val replies = mutableListOf<Long>(); val cpu = mutableListOf<Long>()
            repeat(sends) { index ->
                val before = client.messages.count { it.thread == thread && it.state == "Rem" }
                val committed = CountDownLatch(1)
                var at = 0L
                val busy = syncCpu()
                val started = SystemClock.elapsedRealtimeNanos()
                instrumentation.runOnMainSync { client.send(thread, "Latency question $index") { at = SystemClock.elapsedRealtimeNanos(); committed.countDown() } }
                check(committed.await(60, TimeUnit.SECONDS)) { "Not committed: ${client.status}" }
                commits += at - started
                replies += waitFor("reply $index", client) { client.messages.count { it.thread == thread && it.state == "Rem" } > before } - started
                Thread.sleep(400)
                cpu += syncCpu() - busy
            }
            assertEquals(sends, client.messages.count { it.thread == thread && it.text.startsWith("Latency question") && it.state != "Rem" })
            assertEquals(sends, client.messages.count { it.thread == thread && it.state == "Rem" })
            fun ms(list: List<Long>) = list.joinToString(",") { "%.1f".format(java.util.Locale.US, it / 1e6) }
            Log.i("JournalLatency", "bytes=$bytes start=${ms(starts)} commit=${ms(commits)} reply=${ms(replies)} cpu=${ms(cpu)}")
        } finally {
            instrumentation.runOnMainSync { owners.clear() }
            DeviceStore(app).reset()
        }
    }
}
