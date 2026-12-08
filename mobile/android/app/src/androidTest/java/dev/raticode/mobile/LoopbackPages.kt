package dev.raticode.mobile

import java.net.InetAddress
import java.net.ServerSocket
import java.net.Socket

/**
 * A plain HTTP server on this phone's loopback address, so a test page has a real origin without the internet.
 * Each connection gets its own thread: Gecko opens connections it may never send a request on, and a server that
 * waited on one of those would leave every later page unloaded. Close the returned socket to stop it.
 */
fun servePages(pages: Map<String, String>): ServerSocket {
    val socket = ServerSocket(0, 16, InetAddress.getByAddress(byteArrayOf(127, 0, 0, 1)))
    Thread {
        while (!socket.isClosed) {
            val client = runCatching { socket.accept() }.getOrNull() ?: break
            Thread { answer(client, pages) }.apply { isDaemon = true }.start()
        }
    }.apply { isDaemon = true }.start()
    return socket
}

private fun answer(client: Socket, pages: Map<String, String>) = runCatching {
    client.use {
        it.soTimeout = 30_000
        val path = it.getInputStream().bufferedReader().readLine().orEmpty().split(' ').getOrElse(1) { "/" }
        val body = (pages[path] ?: "").toByteArray()
        val status = if (pages.containsKey(path)) "200 OK" else "404 Not Found"
        it.getOutputStream().apply {
            write("HTTP/1.1 $status\r\nContent-Type: text/html; charset=utf-8\r\nContent-Length: ${body.size}\r\nConnection: close\r\n\r\n".toByteArray())
            write(body); flush()
        }
    }
}
