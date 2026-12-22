package dev.raticode.mobile.live

import java.io.DataOutputStream
import java.io.EOFException
import java.net.InetSocketAddress
import java.net.Socket
import java.net.SocketTimeoutException
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.TimeUnit

/**
 * Wi-Fi answers at once or not at all. A Tailscale path that has been idle, for example after the
 * phone wakes, may first need a tunnel handshake or a relay, which can take several seconds.
 */
internal fun connectTimeout(path: DevicePath) = if (path == DevicePath.TAILSCALE) 10_000 else 4000

/**
 * Whether a failed connect means nothing answered at the address, as with a computer that is asleep: the attempt timed
 * out, or the network found no host there. A refusal comes from a computer that is awake but has nothing listening.
 */
internal fun silent(failure: Exception) = failure is SocketTimeoutException || failure is java.net.NoRouteToHostException

/**
 * Preserve partial TCP packets across polling ticks, with a bounded frame deadline. A reader thread does the blocking
 * socket reads, so [receive] waits on a queue that [wake] can interrupt: a tap or a live record queued on the phone goes
 * out at once instead of after the read in progress times out (up to a second before).
 */
class LanCarrier(host: String, port: Int, path: DevicePath = DevicePath.WIFI, bindSocket: (Socket) -> Unit) : DeviceCarrier {
    private val socket = Socket().apply {
        try { bindSocket(this); connect(InetSocketAddress(host, port), connectTimeout(path)); soTimeout = 1000 }
        catch (failure: ConnectionFailure) { close(); throw failure }
        catch (failure: Exception) {
            close()
            throw ConnectionFailure(connectionGuidance(ConnectionStage.CONNECTING, failure, path), unreached = silent(failure))
        }
    }
    private val input = socket.getInputStream()
    private val output = DataOutputStream(socket.getOutputStream())
    private val header = ByteArray(4)
    private var headerSize = 0
    private var body: ByteArray? = null
    private var bodySize = 0
    private var frameStarted = 0L
    /** Whole frames, the reader's failure, or [WAKE]. Bounded so a slow sync thread holds the reader back. */
    private val inbox = LinkedBlockingQueue<Any>(1024)
    @Volatile private var closed = false
    private var failed: Throwable? = null
    private val reader = Thread({
        try { while (!closed) readFrame()?.let { inbox.put(it) } }
        catch (_: InterruptedException) {}
        catch (failure: Throwable) { if (!closed) inbox.offer(failure) }
    }, "device-lan-reader").apply { isDaemon = true; start() }

    override fun send(bytes: ByteArray) {
        require(bytes.size in 1..3072)
        output.writeInt(bytes.size); output.write(bytes); output.flush()
    }

    /** The next whole frame, or null after about a second without one or when [wake] was called. */
    override fun receive(): ByteArray? {
        failed?.let { throw it }
        return when (val item = inbox.poll(1000, TimeUnit.MILLISECONDS)) {
            is ByteArray -> item
            is Throwable -> { failed = item; throw item }
            else -> null
        }
    }

    override fun wake() { inbox.offer(WAKE) }

    private fun readFrame(): ByteArray? {
        try {
            while (true) {
                if (headerSize > 0 && System.nanoTime() - frameStarted >= 30_000_000_000L)
                    throw java.io.IOException("LAN frame deadline exceeded")
                val target = body ?: header
                val offset = if (body == null) headerSize else bodySize
                val count = input.read(target, offset, target.size - offset)
                if (count < 0) throw EOFException("Desktop disconnected")
                if (body == null) {
                    if (headerSize == 0) frameStarted = System.nanoTime()
                    headerSize += count
                    if (headerSize == 4) {
                        val size = java.nio.ByteBuffer.wrap(header).int
                        require(size in 1..3072)
                        body = ByteArray(size)
                    }
                } else {
                    bodySize += count
                    if (bodySize == target.size) {
                        headerSize = 0; bodySize = 0; body = null
                        return target
                    }
                }
            }
        } catch (_: SocketTimeoutException) {
            return null
        }
    }

    override fun close() { closed = true; socket.close(); reader.interrupt() }

    private companion object { val WAKE = Any() }
}
