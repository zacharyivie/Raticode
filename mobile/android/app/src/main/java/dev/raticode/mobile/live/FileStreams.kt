package dev.raticode.mobile.live

import androidx.annotation.RequiresApi
import dev.raticode.mobile.protocol.v2.PinnedPeerTrust
import org.json.JSONObject
import java.io.DataInputStream
import java.io.IOException
import java.net.InetSocketAddress
import java.net.Socket
import java.security.MessageDigest
import java.util.UUID
import java.util.concurrent.CompletableFuture
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.TimeUnit
import java.util.concurrent.TimeoutException
import java.util.concurrent.atomic.AtomicLong
import javax.net.ssl.KeyManager
import javax.net.ssl.SSLContext
import javax.net.ssl.SSLSocket

/** The desktop answered a file request with a reason instead of bytes. [detail] is written for the user. */
class StreamRefused(val code: String, val detail: String) : IOException(detail)

/** Where a file stream connects: the address the live connection uses, and how its socket is bound to that network. */
class StreamRoute(val endpoint: DeviceEndpoint, val bind: (Socket) -> Unit, val identity: Array<KeyManager>, val pin: ByteArray,
                  val phone: String, val desktop: String)

/**
 * The phone's file streams: a second connection to the paired desktop that carries nothing but file reads, so files of
 * any size arrive as fast as the network allows. It uses TLS 1.3 with the same pinned identities as [DeviceConnection] and
 * its own protocol name. Requests go out without waiting for earlier answers, and answers come back as raw blocks, each
 * checked against its SHA-256. Nothing here is saved or replayed: after a dropped connection the next request opens a new
 * one ([StreamedFile] reads on from the blocks it has). Calls block, so they run on worker threads.
 */
@RequiresApi(29)
class FileStreams(private val route: () -> StreamRoute?) : AutoCloseable {
    /** What opening a file told: [version] changes whenever the file does. */
    data class Info(val name: String, val size: Long, val version: String)
    /** A small picture of a file, drawn by the desktop; [data] is null when it has none, or when it is still [unchanged]. */
    class Thumb(val version: String, val name: String, val size: Long, val durationMs: Long, val data: ByteArray?, val unchanged: Boolean)

    private val numbers = AtomicLong()
    private var link: Link? = null

    /** The open connection, or a new one. A connection that died is replaced. */
    @Synchronized fun link(): Link {
        link?.takeIf { !it.closed }?.let { return it }
        val target = route() ?: throw IOException("Not connected to your computer.")
        return Link(target).also { link = it }
    }

    @Synchronized override fun close() { link?.close(); link = null }

    fun thumb(source: JSONObject, side: Int, version: String?): Thumb {
        val request = JSONObject().put("source", source).put("side", side)
        if (version != null) request.put("version", version)
        val (head, data) = link().call("thumb", request, THUMB_SECONDS)
        return Thumb(head.getString("version"), head.optString("name"), head.optLong("size"), head.optLong("duration_ms"),
            data.takeIf { it.isNotEmpty() }, head.optBoolean("unchanged"))
    }

    /** One connection. Its reader thread hands every answer to the request it names. */
    inner class Link(target: StreamRoute) : AutoCloseable {
        private val socket: SSLSocket
        private val input: DataInputStream
        private val waiting = ConcurrentHashMap<Long, (JSONObject?, ByteArray) -> Unit>()
        @Volatile var closed = false; private set

        init {
            val raw = Socket()
            try {
                target.bind(raw)
                raw.tcpNoDelay = true
                raw.receiveBufferSize = 4 * 1024 * 1024
                raw.connect(InetSocketAddress(target.endpoint.host, target.endpoint.port), connectTimeout(target.endpoint.path))
                raw.soTimeout = 15_000
                val context = SSLContext.getInstance("TLSv1.3").apply { init(target.identity, arrayOf(PinnedPeerTrust(target.pin)), null) }
                socket = context.socketFactory.createSocket(raw, target.endpoint.host, target.endpoint.port, true) as SSLSocket
                socket.useClientMode = true
                socket.enabledProtocols = arrayOf("TLSv1.3")
                socket.sslParameters = socket.sslParameters.apply { applicationProtocols = arrayOf(PROTOCOL) }
                socket.startHandshake()
                if (socket.session.protocol != "TLSv1.3" || socket.applicationProtocol != PROTOCOL || socket.session.peerCertificates.isEmpty())
                    throw IOException("Unexpected file stream protocol")
                input = DataInputStream(socket.inputStream.buffered(64 * 1024))
                val binding = JSONObject().put("type", "session.bind").put("version", 2).put("profile", "raticode-tls13-v2")
                    .put("session_id", UUID.randomUUID().toString()).put("mode", "resume").put("initiator_id", target.phone)
                    .put("responder_id", target.desktop).put("initiator_role", "controller").put("responder_role", "desktop")
                    .put("invitation_sha256", JSONObject.NULL).put("secret", JSONObject.NULL)
                write(binding)
                val echoed = JSONObject(String(ByteArray(input.readInt().also { require(it in 1..4096) }).also(input::readFully)))
                require(echoed.length() == binding.length() && binding.keys().asSequence().all { echoed.opt(it) == binding.get(it) })
                raw.soTimeout = 0
            } catch (failure: Exception) {
                runCatching { raw.close() }
                closed = true
                throw failure as? IOException ?: IOException("The file connection failed.", failure)
            }
            Thread(::readAnswers, "device-file-stream").apply { isDaemon = true; start() }
        }

        private fun write(record: JSONObject) {
            val body = record.toString().toByteArray()
            val framed = java.nio.ByteBuffer.allocate(4 + body.size).putInt(body.size).put(body).array()
            synchronized(waiting) { socket.outputStream.write(framed); socket.outputStream.flush() }
        }

        private fun readAnswers() {
            try {
                while (!closed) {
                    val head = input.readInt(); val size = input.readInt()
                    require(head in 2..MAX_HEAD && size in 0..MAX_BODY)
                    val header = JSONObject(String(ByteArray(head).also(input::readFully)))
                    val body = ByteArray(size).also(input::readFully)
                    if (size > 0) require(MessageDigest.isEqual(MessageDigest.getInstance("SHA-256").digest(body), hexBytes(header.getString("sha256"))))
                    val id = header.getLong("id")
                    val ends = header.optBoolean("end") || !header.getBoolean("ok")
                    (if (ends) waiting.remove(id) else waiting[id])?.invoke(header, body)
                }
            } catch (_: Exception) {
                // The desktop left, the network changed, or an answer failed its check. Every waiting request is told.
            } finally { close() }
        }

        /** Sends a request whose answers, in order, go to [onAnswer]; a null answer means the connection ended. */
        fun send(op: String, fields: JSONObject, onAnswer: (JSONObject?, ByteArray) -> Unit): Long {
            val id = numbers.incrementAndGet()
            waiting[id] = onAnswer
            try { write(fields.put("op", op).put("id", id)) } catch (failure: Exception) { waiting.remove(id); close(); throw IOException("The file connection ended.", failure) }
            if (closed) waiting.remove(id)?.invoke(null, ByteArray(0))
            return id
        }

        /** Ends a request early, or closes the file it opened. */
        fun end(op: String, id: Long) {
            waiting.remove(id)
            if (!closed) runCatching { write(JSONObject().put("op", op).put("id", id)) }.onFailure { close() }
        }

        /** One request with one answer. */
        fun call(op: String, fields: JSONObject, seconds: Long): Pair<JSONObject, ByteArray> {
            val answer = CompletableFuture<Pair<JSONObject, ByteArray>>()
            send(op, fields) { header, body ->
                if (header == null) answer.completeExceptionally(IOException("The file connection ended."))
                else refusal(header)?.let(answer::completeExceptionally) ?: answer.complete(header to body)
            }
            try { return answer.get(seconds, TimeUnit.SECONDS) }
            catch (failure: java.util.concurrent.ExecutionException) { throw failure.cause as? IOException ?: IOException(failure) }
            catch (failure: TimeoutException) {
                // A connection that stopped answering would hold up every later file too; the next request opens a new one.
                close()
                throw IOException("Your computer took too long to answer.", failure)
            }
        }

        /** Opens a file; the returned number names it in reads on this connection. */
        fun open(source: JSONObject): Pair<Long, Info> {
            val (head, _) = call("open", JSONObject().put("source", source), ANSWER_SECONDS)
            return head.getLong("id") to Info(head.getString("name"), head.getLong("size"), head.getString("version"))
        }

        override fun close() {
            closed = true
            runCatching { socket.close() }
            waiting.keys.toList().forEach { waiting.remove(it)?.invoke(null, ByteArray(0)) }
        }
    }

    companion object {
        const val PROTOCOL = "raticode-files/1"
        const val BLOCK = StreamCache.BLOCK
        const val THUMB = 480
        const val VIEW = 2048
        private const val MAX_HEAD = 256 * 1024
        private const val MAX_BODY = 8 * 1024 * 1024
        const val ANSWER_SECONDS = 20L
        private const val THUMB_SECONDS = 40L
        private fun hexBytes(value: String): ByteArray { require(value.length == 64); return ByteArray(32) { value.substring(it * 2, it * 2 + 2).toInt(16).toByte() } }
        internal fun refusal(header: JSONObject): StreamRefused? =
            if (header.getBoolean("ok")) null else StreamRefused(header.optString("code"), header.optString("detail").ifBlank { "Your computer couldn't send this file." })
    }
}
