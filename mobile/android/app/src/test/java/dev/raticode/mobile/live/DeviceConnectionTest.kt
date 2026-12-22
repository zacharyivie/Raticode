package dev.raticode.mobile.live

import dev.raticode.mobile.protocol.v2.OpaqueTlsFrame
import dev.raticode.mobile.protocol.v2.PinnedTlsEngine
import dev.raticode.mobile.protocol.v2.TlsJsonRecords
import dev.raticode.mobile.protocol.v2.TlsProbeChecks
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test
import java.util.Base64
import java.util.UUID
import javax.net.ssl.KeyManager

/**
 * The phone's pairing and resume handshake against a fake desktop: real pinned TLS 1.3 with the public fixture keys,
 * carried in opaque frames, with the desktop's answers to session.bind scripted per test.
 */
class DeviceConnectionTest {
    private val probe = TlsProbeChecks { name -> javaClass.classLoader!!.getResourceAsStream(name)!!.use { it.readBytes() } }
    private val desktopPin = hex(PinnedTlsEngine.pin(probe.certificate("desktop")))
    private val desktopId = UUID.randomUUID().toString()

    /** Keeps the last saved state as JSON text, as DeviceStore keeps a copy rather than the caller's object. */
    private inner class MemoryStore : ConnectionStore {
        var saved: String? = null
        var saves = 0
        override fun identity(state: JSONObject): Array<KeyManager> = probe.identity("mobile")
        override fun save(state: JSONObject) { saved = state.toString(); saves++ }
        fun load() = JSONObject(saved!!)
    }

    /**
     * The desktop's side of one connection. It runs the responder TLS engine, echoes the phone's session.bind as its
     * first record, then sends [script]'s answers to that binding. Everything happens inside [send], so [receive]
     * only hands back frames already queued.
     */
    private inner class FakeDesktop(private val script: (bind: JSONObject) -> List<JSONObject>) : DeviceCarrier {
        private val tls = probe.peer(client = false)
        private val records = TlsJsonRecords()
        private val outgoing = java.util.ArrayDeque<ByteArray>()
        private var session: String? = null
        private var mode: String? = null
        private var index = 0L
        val received = mutableListOf<JSONObject>()
        var closed = false

        override fun send(bytes: ByteArray) {
            val frame = OpaqueTlsFrame.parse(bytes)
            assertEquals("initiator_to_responder", frame.direction)
            if (session == null) { session = frame.sessionId; mode = frame.mode }
            assertEquals(session, frame.sessionId)
            val progress = tls.step(frame.body)
            queue(progress.encrypted)
            for (record in records.feed(progress.plaintext)) {
                received.add(record)
                if (record.getString("type") == "session.bind") {
                    reply(record)
                    script(record).forEach { reply(it) }
                }
            }
        }

        override fun receive(): ByteArray? = outgoing.pollFirst()
        override fun close() { closed = true }

        private fun reply(record: JSONObject) = queue(tls.step(plaintext = TlsJsonRecords.encode(record.toString().toByteArray())).encrypted)

        private fun queue(encrypted: ByteArray) {
            for (offset in encrypted.indices step OpaqueTlsFrame.MAX_BODY_BYTES) {
                val body = encrypted.copyOfRange(offset, minOf(offset + OpaqueTlsFrame.MAX_BODY_BYTES, encrypted.size))
                outgoing.add(OpaqueTlsFrame(session!!, mode!!, "responder_to_initiator", index++, body).encode())
            }
        }
    }

    /** Moves one millisecond each time it is read, so a desktop that never answers hits the deadline without waiting. */
    private class TickingClock { var now = 1_000L; fun read() = now++ }

    /** JSON as maps and lists, so two objects compare by content whatever order their keys print in. */
    private fun plain(value: Any?): Any? = when (value) {
        is JSONObject -> value.keys().asSequence().associateWith { plain(value.get(it)) }
        is JSONArray -> (0 until value.length()).map { plain(value.get(it)) }
        else -> value
    }
    private fun hex(bytes: ByteArray) = bytes.joinToString("") { "%02x".format(it) }
    private fun token(seed: Int) = Base64.getUrlEncoder().withoutPadding().encodeToString(ByteArray(32) { (it * 7 + seed).toByte() })
    private fun now() = System.currentTimeMillis() / 1000

    private fun invitation(): DeviceInvitation {
        val json = JSONObject().put("version", 2).put("profile", "raticode-tls13-v2")
            .put("invitation_id", UUID.randomUUID().toString()).put("responder_id", desktopId)
            .put("responder_name", "Test desktop").put("responder_role", "desktop").put("responder_spki_sha256", desktopPin)
            .put("secret", token(1)).put("expires_at", now() + 200).put("relay", "https://relay.example")
            .put("pair_initiator_topic", token(2)).put("pair_responder_topic", token(3))
            .put("lan_endpoint", JSONObject().put("host", "192.168.1.20").put("port", 8765))
        val data = Base64.getUrlEncoder().withoutPadding().encodeToString(json.toString().toByteArray())
        return DeviceInvitation.parse("raticode://pair?v=2&data=$data")
    }

    private fun ready(
        bind: JSONObject, initiatorTopic: String = token(10), responderTopic: String = token(11), trustRevision: Long = 1,
        capabilities: List<String> = listOf("chat", "status"), deviceId: String = bind.getString("initiator_id"),
    ): JSONObject = JSONObject().put("type", "session.ready").put("device_id", deviceId).put("role", "controller")
        .put("capabilities", JSONArray(capabilities)).put("initiator_topic", initiatorTopic)
        .put("responder_topic", responderTopic).put("trust_revision", trustRevision)

    private fun pending(bind: JSONObject, expiresAt: Long) = JSONObject().put("type", "session.pending")
        .put("device_id", bind.getString("initiator_id")).put("expires_at", expiresAt)

    private fun connection(store: MemoryStore, state: JSONObject, invite: DeviceInvitation?, desktop: FakeDesktop) =
        DeviceConnection(store, state, invite, {}, {}, carrierFactory = { desktop }, clock = TickingClock()::read)

    /** Pairs a fresh phone with the default ready answer and returns its store. */
    private fun paired(): MemoryStore {
        val store = MemoryStore()
        val state = JSONObject().put("device_id", UUID.randomUUID().toString())
        store.save(state)
        connection(store, state, invitation(), FakeDesktop { listOf(ready(it)) }).use { it.establishSession() }
        return store
    }

    /** Runs one pairing whose desktop answers with [script], and returns why the phone refused it. */
    private fun refusedPair(script: (JSONObject) -> List<JSONObject>): Pair<MemoryStore, Exception> {
        val store = MemoryStore()
        val state = JSONObject().put("device_id", UUID.randomUUID().toString())
        store.save(state)
        val desktop = FakeDesktop(script)
        val failure = connection(store, state, invitation(), desktop).use { session ->
            assertThrows(Exception::class.java) { session.establishSession() }
        }
        assertFalse("The phone acknowledged a refused desktop", desktop.received.any { it.getString("type") == "session.ready_ack" })
        assertFalse(store.load().has("peer"))
        assertTrue(store.load().has("pending_peer"))
        return store to failure
    }

    @Test fun pairSavesPeerWithoutSecretsAndAcknowledges() {
        val store = MemoryStore()
        val deviceId = UUID.randomUUID().toString()
        val state = JSONObject().put("device_id", deviceId)
        store.save(state)
        val desktop = FakeDesktop { listOf(ready(it, trustRevision = 4, capabilities = listOf("chat", "files"))) }
        connection(store, state, invitation(), desktop).use { session ->
            session.establishSession()
            assertTrue(session.bindingSent)
        }
        val saved = store.load()
        assertFalse(saved.has("pending_peer")); assertFalse(saved.has("pending_invitation"))
        val peer = saved.getJSONObject("peer")
        assertEquals(token(10), peer.getString("initiator_topic"))
        assertEquals(token(11), peer.getString("responder_topic"))
        assertEquals(4L, peer.getLong("trust_revision"))
        assertEquals("""["chat","files"]""", peer.getJSONArray("capabilities").toString())
        assertEquals(desktopId, peer.getString("responder_id"))
        assertEquals(desktopPin, peer.getString("responder_spki_sha256"))
        for (field in listOf("secret", "pair_initiator_topic", "pair_responder_topic", "invitation_id", "expires_at"))
            assertFalse("Saved peer kept $field", peer.has(field))
        assertFalse(store.saved!!.contains(token(1)))
        // The state the caller holds moves with the store.
        assertEquals(plain(peer), plain(JSONObject(state.getJSONObject("peer").toString())))

        val bind = desktop.received.first()
        assertEquals("session.bind", bind.getString("type"))
        assertEquals("pair", bind.getString("mode"))
        assertEquals(deviceId, bind.getString("initiator_id"))
        assertEquals(token(1), bind.getString("secret"))
        val ack = desktop.received.last()
        assertEquals("session.ready_ack", ack.getString("type"))
        assertEquals(deviceId, ack.getString("device_id"))
        assertEquals(4L, ack.getLong("trust_revision"))
        assertEquals(2, desktop.received.size)
    }

    @Test fun pairWaitsThroughDesktopConfirmation() {
        val store = MemoryStore()
        val state = JSONObject().put("device_id", UUID.randomUUID().toString())
        store.save(state)
        val statuses = mutableListOf<String>()
        val desktop = FakeDesktop { listOf(pending(it, now() + 120), ready(it)) }
        DeviceConnection(store, state, invitation(), {}, { statuses.add(it) }, carrierFactory = { desktop }, clock = TickingClock()::read)
            .use { it.establishSession() }
        assertTrue(store.load().has("peer"))
        assertTrue(statuses.contains("Confirm this phone's identity on the desktop"))
        assertEquals("session.ready_ack", desktop.received.last().getString("type"))
    }

    @Test fun resumeWithSameTrustKeepsPeer() {
        val store = paired()
        val before = store.load().getJSONObject("peer")
        val desktop = FakeDesktop { listOf(ready(it)) }
        connection(store, store.load(), null, desktop).use { it.establishSession() }
        assertEquals(plain(before), plain(store.load().getJSONObject("peer")))
        val bind = desktop.received.first()
        assertEquals("resume", bind.getString("mode"))
        assertTrue(bind.isNull("secret")); assertTrue(bind.isNull("invitation_sha256"))
        assertEquals("session.ready_ack", desktop.received.last().getString("type"))
    }

    @Test fun resumeRefusesChangedTrust() {
        val changes: List<Pair<String, (JSONObject) -> JSONObject>> = listOf(
            "initiator_topic" to { bind -> ready(bind, initiatorTopic = token(20)) },
            "responder_topic" to { bind -> ready(bind, responderTopic = token(21)) },
            "trust_revision" to { bind -> ready(bind, trustRevision = 2) },
            "capabilities" to { bind -> ready(bind, capabilities = listOf("chat")) },
        )
        for ((field, answer) in changes) {
            val store = paired()
            val before = store.saved
            val saves = store.saves
            val desktop = FakeDesktop { listOf(answer(it)) }
            val failure = connection(store, store.load(), null, desktop).use { session ->
                assertThrows(IllegalArgumentException::class.java) { session.establishSession() }
            }
            assertEquals(field, "Unexpected trust change", failure.message)
            assertEquals(field, before, store.saved)
            assertEquals(field, saves, store.saves)
            assertFalse(field, desktop.received.any { it.getString("type") == "session.ready_ack" })
        }
    }

    @Test fun establishShowsGuidanceForChangedTrust() {
        val store = paired()
        val before = store.saved
        val desktop = FakeDesktop { listOf(ready(it, trustRevision = 9)) }
        val failure = connection(store, store.load(), null, desktop).use { session ->
            assertThrows(ConnectionFailure::class.java) { session.establish() }
        }
        assertEquals("Desktop rejected or could not complete pairing. Check Paired devices and scan a fresh invitation.", failure.guidance)
        assertFalse(failure.unreached)
        assertEquals(before, store.saved)
    }

    @Test fun refusesMalformedOrEqualTopics() {
        val good = token(10)
        val bad = listOf(
            good.dropLast(1), // 42 characters
            good + "A", // 44 characters
            good.dropLast(1) + "=", // padding
            good + "=", // padded: still 32 bytes, so only the 43-character rule refuses it
            good.dropLast(1) + "+", // standard base64, not base64url
            good.dropLast(1) + "/",
            good.dropLast(1) + ".",
        )
        for (token in bad) {
            refusedPair { listOf(ready(it, initiatorTopic = token)) }
            refusedPair { listOf(ready(it, responderTopic = token)) }
        }
        refusedPair { listOf(ready(it, initiatorTopic = good, responderTopic = good)) }
    }

    @Test fun refusesZeroTrustRevision() {
        refusedPair { listOf(ready(it, trustRevision = 0)) }
    }

    @Test fun refusesAnotherDevice() {
        refusedPair { listOf(ready(it, deviceId = UUID.randomUUID().toString())) }
        refusedPair { bind -> listOf(pending(bind, now() + 120).put("device_id", UUID.randomUUID().toString()), ready(bind)) }
    }

    @Test fun refusesExpiredConfirmation() {
        refusedPair { listOf(pending(it, now() - 1), ready(it)) }
        refusedPair { listOf(pending(it, now() - 3600), ready(it)) }
    }

    @Test fun refusesCapabilitiesBeyondController() {
        refusedPair { listOf(ready(it, capabilities = listOf("chat", "worker"))) }
        refusedPair { listOf(ready(it, capabilities = listOf("remote_approval"))) }
    }

    @Test fun failureBeforeReadyKeepsOnlyPendingPeer() {
        val store = MemoryStore()
        val state = JSONObject().put("device_id", UUID.randomUUID().toString())
        store.save(state)
        val desktop = FakeDesktop { listOf(ready(it)) }
        connection(store, state, invitation(), desktop).use { session ->
            session.beforeReadyPersist = { throw java.io.IOException("Disposable lost-ready interruption") }
            assertThrows(java.io.IOException::class.java) { session.establish() }
        }
        assertTrue(desktop.closed)
        val saved = store.load()
        assertTrue(saved.has("pending_peer")); assertTrue(saved.has("pending_invitation")); assertFalse(saved.has("peer"))
        val pendingPeer = saved.getJSONObject("pending_peer")
        assertFalse(pendingPeer.has("secret"))
        assertEquals(token(2), pendingPeer.getString("initiator_topic"))
        assertEquals(token(3), pendingPeer.getString("responder_topic"))
        assertFalse(desktop.received.any { it.getString("type") == "session.ready_ack" })
    }

    @Test fun silentDesktopTimesOutOnTheClock() {
        val store = MemoryStore()
        val state = JSONObject().put("device_id", UUID.randomUUID().toString())
        store.save(state)
        val desktop = FakeDesktop { emptyList() }
        val failure = connection(store, state, invitation(), desktop).use { session ->
            assertThrows(ConnectionFailure::class.java) { session.establish() }
        }
        assertEquals("Desktop pairing response timed out. Check Paired devices on desktop and use a fresh invitation if it expired.", failure.guidance)
        assertFalse(store.load().has("peer"))
    }
}
