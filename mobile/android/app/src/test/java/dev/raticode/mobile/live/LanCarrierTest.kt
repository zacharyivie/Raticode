package dev.raticode.mobile.live

import org.junit.Assert.*
import org.junit.Test
import java.net.ServerSocket
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit

class LanCarrierTest {
    @Test fun refusedSocketReportsReachabilityBeforeAuthentication() {
        val port = ServerSocket(0).use { it.localPort }
        val failure = assertThrows(ConnectionFailure::class.java) { LanCarrier("127.0.0.1", port) {} }
        assertTrue(failure.guidance.contains("Desktop address could not be reached"))
        assertFalse(failure.guidance.contains("authentication"))
    }

    @Test fun missingWifiStopsBeforeAnySocketConnects() {
        ServerSocket(0).use { server ->
            server.soTimeout = 300
            val failure = assertThrows(ConnectionFailure::class.java) {
                LanCarrier("127.0.0.1", server.localPort) { throw ConnectionFailure(NO_WIFI_GUIDANCE) }
            }
            assertEquals(NO_WIFI_GUIDANCE, failure.guidance)
            assertThrows(java.net.SocketTimeoutException::class.java) { server.accept() }
        }
    }

    @Test fun delayedHeaderAndBodySurvivePollingTimeoutsWithoutLosingNextFrame() {
        ServerSocket(0).use { server ->
            val worker = Executors.newSingleThreadExecutor()
            // The desktop sends each part only after the phone's read has timed out mid-frame, so each
            // receive() below ends on a polling timeout at a known point instead of racing a sleep.
            val headerStarted = CountDownLatch(1)
            val bodyStarted = CountDownLatch(1)
            try {
                val sent = worker.submit {
                    server.accept().use { socket ->
                        val output = socket.getOutputStream()
                        output.write(byteArrayOf(0)); output.flush()
                        check(headerStarted.await(10, TimeUnit.SECONDS))
                        output.write(byteArrayOf(0, 0, 3, 11)); output.flush()
                        check(bodyStarted.await(10, TimeUnit.SECONDS))
                        output.write(byteArrayOf(22, 33, 0, 0, 0, 1, 44)); output.flush()
                    }
                }
                LanCarrier("127.0.0.1", server.localPort) {}.use { carrier ->
                    assertNull(carrier.receive())
                    headerStarted.countDown()
                    assertNull(carrier.receive())
                    bodyStarted.countDown()
                    assertArrayEquals(byteArrayOf(11, 22, 33), carrier.receive())
                    assertArrayEquals(byteArrayOf(44), carrier.receive())
                }
                sent.get(5, TimeUnit.SECONDS)
            } finally { worker.shutdownNow() }
        }
    }

    @Test fun oversizedFrameIsRejectedBeforeReadingItsBody() {
        ServerSocket(0).use { server ->
            val worker = Executors.newSingleThreadExecutor()
            try {
                val sent = worker.submit {
                    server.accept().use { socket ->
                        java.io.DataOutputStream(socket.getOutputStream()).writeInt(3073)
                    }
                }
                LanCarrier("127.0.0.1", server.localPort) {}.use { carrier ->
                    assertThrows(IllegalArgumentException::class.java) { carrier.receive() }
                }
                sent.get(5, TimeUnit.SECONDS)
            } finally { worker.shutdownNow() }
        }
    }

    @Test fun wakeEndsAWaitingReceiveAtOnceSoATapIsSentWithoutWaitingForTheDesktop() {
        ServerSocket(0).use { server ->
            val worker = Executors.newSingleThreadExecutor()
            try {
                val accepted = worker.submit<java.net.Socket> { server.accept() }
                LanCarrier("127.0.0.1", server.localPort) {}.use { carrier ->
                    accepted.get(5, TimeUnit.SECONDS).use {
                        val reading = Executors.newSingleThreadExecutor()
                        try {
                            // The sync thread waits for the desktop, which has nothing to say; the user taps Stop.
                            val waiting = reading.submit<ByteArray?> { carrier.receive() }
                            Thread.sleep(100)
                            val tapped = System.nanoTime()
                            carrier.wake()
                            assertNull(waiting.get(5, TimeUnit.SECONDS))
                            val millis = (System.nanoTime() - tapped) / 1_000_000.0
                            println("LanCarrier wake to free sync thread: %.2f ms".format(millis))
                            // Before the reader thread this wait could last up to the 1 s socket timeout.
                            assertTrue("took $millis ms", millis < 100)
                        } finally { reading.shutdownNow() }
                    }
                }
            } finally { worker.shutdownNow() }
        }
    }
}
