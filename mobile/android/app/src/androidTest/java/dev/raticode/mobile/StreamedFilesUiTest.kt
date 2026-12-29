package dev.raticode.mobile

import android.app.Application
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.os.ParcelFileDescriptor
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.ui.Modifier
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.graphics.asAndroidBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.unit.dp
import androidx.test.platform.app.InstrumentationRegistry
import dev.raticode.mobile.live.*
import dev.raticode.mobile.protocol.v2.PinnedPeerTrust
import dev.raticode.mobile.protocol.v2.PinnedTlsEngine
import dev.raticode.mobile.protocol.v2.TlsProbeChecks
import dev.raticode.mobile.ui.*
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import java.io.ByteArrayOutputStream
import java.io.DataInputStream
import java.net.InetAddress
import java.security.MessageDigest
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.ConcurrentLinkedQueue
import java.util.concurrent.atomic.AtomicLong
import javax.net.ssl.SSLContext
import javax.net.ssl.SSLServerSocket
import javax.net.ssl.SSLSocket

/**
 * Rem's chat on a phone whose desktop streams files, against a small desktop inside the test that speaks the same
 * protocol over pinned TLS 1.3. Every kind of file shows its thumbnail without the file being read, and a 3 GB video
 * plays from the few parts the player asks for. No fixture is needed.
 */
class StreamedFilesUiTest {
    @get:Rule val compose = createComposeRule()
    private val fixtures = TlsProbeChecks { name -> InstrumentationRegistry.getInstrumentation().context.assets.open(name).use { it.readBytes() } }
    private val desktop = Desktop()

    @After fun stop() = desktop.close()

    @Test fun everyFileShowsItsThumbnailAndAHugeVideoPlaysWithoutBeingDownloaded() {
        val client = connected()
        val mine = listOf("photo.jpg", "clip.mp4", "report.pdf", "page.html", "data.tar").map { RemFile(it, it, desktop.size(it)) }
        val linked = listOf("huge.mp4", "chart.png", "notes.md", "slides.pdf")
            .map { RemLinkedFile(it, desktop.size(it), ChatLink.File("/work/$it", it)) }
        compose.setContent {
            RaticodeTheme {
                CompositionLocalProvider(LocalAttachments provides AttachmentHost.of(client) { _, _ -> }) {
                    Surface(Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.background) {
                        Column(Modifier.safeDrawingPadding().verticalScroll(rememberScrollState()).padding(12.dp), verticalArrangement = Arrangement.spacedBy(16.dp)) {
                            MessageAttachments(mine, messageId = "m1")
                            LinkedFileTiles(linked, LinkSource.of("rem", null, "m2"), compact = true)
                        }
                    }
                }
            }
        }
        val names = mine.map { it.name } + linked.map { it.name }
        compose.waitUntil(30_000) { desktop.drawn.containsAll(names) && client.mediaPreviews.count { it.value is MediaPreview.Ready } == names.size - 1 }
        compose.waitForIdle()
        shot("streamed-thumbnails")
        // Nine files, 3 GB in all: thumbnails came, and not one byte of the files themselves.
        assertEquals(0L, desktop.read.get())
        assertTrue(client.files.all { it.state == "available" && it.streamed })
        // An archive has no picture; its tile says what it is.
        compose.onNodeWithContentDescription("data.tar", substring = true).assertExists()

    }

    /** A long chat asks for the thumbnails around what is on screen, not for every picture in it, and none needs a tap. */
    @Test fun aLongChatLoadsThumbnailsAroundWhereYouRead() {
        val client = connected()
        val messages = (0 until 80).map { at ->
            RemMessage("m$at", "rem", "Message $at", "2026-12-28T10:00:00Z", null, "", linkedFiles = listOf(RemLinkedFile("shot$at.png", 4_200_000L, ChatLink.File("/work/shot$at.png", "shot$at.png"))))
        }
        lateinit var list: androidx.compose.foundation.lazy.LazyListState
        compose.setContent {
            RaticodeTheme {
                CompositionLocalProvider(LocalAttachments provides AttachmentHost.of(client) { _, _ -> }) {
                    Surface(Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.background) {
                        list = androidx.compose.foundation.lazy.rememberLazyListState()
                        NearbyThumbnails(client, list) { messages.getOrNull(it) }
                        androidx.compose.foundation.lazy.LazyColumn(Modifier.safeDrawingPadding().testTag("chat"), state = list, contentPadding = PaddingValues(12.dp),
                            verticalArrangement = Arrangement.spacedBy(12.dp)) {
                            items(messages.size) { at -> Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                                androidx.compose.material3.Text(messages[at].body)
                                LinkedFileTiles(messages[at].linkedFiles, LinkSource.of("rem", null, messages[at].id), compact = true)
                            } }
                        }
                    }
                }
            }
        }
        fun shown() = list.layoutInfo.visibleItemsInfo.let { it.first().index..it.last().index }
        fun ready(range: IntRange) = range.all { "shot$it.png" in desktop.drawn } &&
            shown().all { at -> client.linkCopies[ChatLinks.KEY + "/work/shot$at.png"]?.let { client.mediaPreviews[it] } is MediaPreview.Ready }
        compose.waitUntil(20_000) { ready(0..shown().last + 6) }
        shot("streamed-chat-top")
        Thread.sleep(1000)
        assertEquals((0..shown().last + 6).map { "shot$it.png" }.toSet(), desktop.drawn.toSet())
        compose.onNodeWithTag("chat").performScrollToIndex(50)
        compose.waitUntil(20_000) { ready(shown().first - 6..shown().last + 6) }
        shot("streamed-chat-scrolled")
        // What was jumped over was never asked for, and no picture was downloaded.
        assertFalse("shot30.png" in desktop.drawn); assertFalse("shot79.png" in desktop.drawn)
        assertEquals(0L, desktop.read.get())
    }

    /** The thumbnail and spinner stand in for a video only until its own picture shows. */
    @Test fun aVideosThumbnailMakesWayOnceItPlays() {
        val source = StreamedSource(StreamedFile(streams(), cache(), JSONObject().put("kind", "test").put("name", "huge.mp4")))
        // Nothing in the video is this color, and a thumbnail over it would cover the whole picture.
        val thumbnail = Bitmap.createBitmap(480, 270, Bitmap.Config.ARGB_8888).apply { eraseColor(THUMBNAIL) }
        var deliver: ((android.media.MediaDataSource?) -> Unit)? = null
        compose.setContent { RaticodeTheme { VideoPlayerDialog("huge.mp4", thumbnail.asImageBitmap(), load = { deliver = it }, onClose = {}, onOpenElsewhere = null) } }
        compose.waitForIdle()
        compose.onNodeWithTag("videoLoading").assertExists()
        shot("streamed-video-loading")
        assertEquals(THUMBNAIL, middle())
        compose.runOnUiThread { deliver!!(source) }
        compose.waitUntil(30_000) { compose.onAllNodesWithTag("videoLoading").fetchSemanticsNodes().isEmpty() }
        shot("streamed-video-with-thumbnail")
        assertNotEquals(THUMBNAIL, middle())
        compose.onNodeWithTag("videoLoading").assertDoesNotExist()
    }

    /** The player's color a little beside its middle, where the video is and a spinner isn't. Read from its own window, so a system
     *  dialog over the app, such as a slow emulator's, doesn't count. */
    private fun middle(): Int = compose.onNodeWithTag("videoPlayer").captureToImage().asAndroidBitmap()
        .copy(Bitmap.Config.ARGB_8888, false).let { it.getPixel(it.width / 2 + it.width / 5, it.height / 2) }

    /** With Use Raticode from this phone off, a shared thread's large file still opens; small ones keep their Download. */
    @Test fun aLargeOfferOpensWithoutDesktopControl() {
        val client = connected()
        fun offer(id: String, size: Long) = LiveClient.LiveFile(id, "thread", id, "offered", "download", 0, size)
        val offers = listOf(offer("huge.mp4", desktop.size("huge.mp4")), offer("notes.md", 500))
        compose.runOnUiThread {
            fun field(name: String) = LiveClient::class.java.getDeclaredField(name).apply { isAccessible = true }
            val streamed = field("streamed").get(client) as StreamedFiles
            streamed.add(StreamedFiles.explorer("p", "shot1.png"), "shot1.png", 100)
            field("desktopAllowed").set(client, false)
            streamed.keepOffers()
            client.publish("storedFiles", offers)
            LiveClient::class.java.getDeclaredMethod("checkOffers", List::class.java).apply { isAccessible = true }.invoke(client, offers)
        }
        compose.waitUntil(20_000) { client.files.any { it.id == "huge.mp4" && it.streamed && it.state == "available" } }
        assertEquals("thread", client.files.single { it.id == "huge.mp4" }.thread)
        assertEquals("offered", client.files.single { it.id == "notes.md" }.state)
        assertEquals(2, client.files.size)
    }

    @Test fun aHugeVideoPlaysFromPartsOfIt() {
        val source = StreamedSource(StreamedFile(streams(), cache(), JSONObject().put("kind", "test").put("name", "huge.mp4")))
        assertEquals(desktop.size("huge.mp4"), source.size)
        val began = System.nanoTime()
        compose.setContent { RaticodeTheme { VideoPlayerDialog("huge.mp4", null, load = { done -> done(source) }, onClose = {}, onOpenElsewhere = null) } }
        compose.waitUntil(30_000) { compose.onAllNodesWithContentDescription("Pause").fetchSemanticsNodes().isNotEmpty() }
        val started = (System.nanoTime() - began) / 1_000_000
        compose.waitUntil(20_000) { listOf("0:01 / 0:03", "0:02 / 0:03", "0:03 / 0:03").any { compose.onAllNodesWithText(it).fetchSemanticsNodes().isNotEmpty() } }
        shot("streamed-video")
        android.util.Log.i("StreamedFilesUiTest", "3 GB video playing after $started ms with ${desktop.read.get()} bytes read")
        assertTrue("Read ${desktop.read.get()} bytes to play", desktop.read.get() in 1..16L * 1024 * 1024)
    }

    @Test fun aPdfDrawsItsPageFromAStreamedFile() {
        val app = InstrumentationRegistry.getInstrumentation().targetContext.applicationContext as Application
        val files = StreamedFiles(streams(), cache(), android.os.Handler(android.os.Looper.getMainLooper()))
        var opened: ParcelFileDescriptor? = null
        InstrumentationRegistry.getInstrumentation().runOnMainSync {
            val id = files.add(JSONObject().put("kind", "test").put("name", "report.pdf"), "report.pdf", desktop.size("report.pdf"))
            files.descriptor(app, id) { opened = it }
        }
        compose.waitUntil(20_000) { opened != null }
        android.graphics.pdf.PdfRenderer(opened!!).use { pdf ->
            assertEquals(1, pdf.pageCount)
            pdf.openPage(0).use { page ->
                val bitmap = Bitmap.createBitmap(page.width, page.height, Bitmap.Config.ARGB_8888)
                page.render(bitmap, null, null, android.graphics.pdf.PdfRenderer.Page.RENDER_MODE_FOR_DISPLAY)
                assertEquals(Color.rgb(200, 30, 30), bitmap.getPixel(page.width / 2, page.height / 2))
            }
        }
    }

    /** A client in a session with [desktop]. */
    private fun connected(): LiveClient {
        val app = InstrumentationRegistry.getInstrumentation().targetContext.applicationContext as Application
        lateinit var client: LiveClient
        InstrumentationRegistry.getInstrumentation().runOnMainSync { client = TestClients.make(app) }
        // The client lists what the phone has stored as it starts, which would replace what a test sets before that.
        compose.waitUntil(20_000) { client.loaded }
        InstrumentationRegistry.getInstrumentation().runOnMainSync {
            // What a session with such a desktop sets.
            fun field(name: String) = LiveClient::class.java.getDeclaredField(name).apply { isAccessible = true }
            field("desktopAllowed").set(client, true)
            field("streamRoute").set(client, StreamRoute(DeviceEndpoint("127.0.0.1", desktop.port, DevicePath.WIFI), {}, fixtures.identity("mobile"),
                PinnedTlsEngine.pin(fixtures.certificate("desktop")), "11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222"))
            (field("streamed").get(client) as StreamedFiles).turn(true)
            for (name in listOf("fileLinks", "attachmentFiles", "connected")) client.publish(name, true)
        }
        return client
    }

    private fun shot(name: String) {
        // Always kept for the run's report: this screen is what the test is about.
        compose.waitForIdle(); Thread.sleep(600)
        InstrumentationRegistry.getInstrumentation().uiAutomation.executeShellCommand("screencap -p /data/local/tmp/raticode-$name.png")
            .use { ParcelFileDescriptor.AutoCloseInputStream(it).readBytes() }
    }

    private fun streams() = FileStreams { StreamRoute(DeviceEndpoint("127.0.0.1", desktop.port, DevicePath.WIFI), {}, fixtures.identity("mobile"),
        PinnedTlsEngine.pin(fixtures.certificate("desktop")), "11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222") }

    private fun cache(): StreamCache {
        val folder = java.io.File(InstrumentationRegistry.getInstrumentation().targetContext.cacheDir, "stream-test-${System.nanoTime()}")
        return StreamCache(folder, { plain, _ -> plain.copyOf() }, { sealed, _ -> sealed.copyOf() })
    }

    /** The desktop's side: opens, ranges and thumbnails of made-up files. [read] counts the file bytes it sent. */
    private inner class Desktop : AutoCloseable {
        val read = AtomicLong()
        val drawn: MutableSet<String> = ConcurrentHashMap.newKeySet()
        private val sockets = ConcurrentLinkedQueue<SSLSocket>()
        private val sample = InstrumentationRegistry.getInstrumentation().context.assets.open("rem-sample.mp4").use { it.readBytes() }
        /** The sample followed by a box players skip, so the file is 3 GB and only its start is a video. */
        private val huge = sample + java.nio.ByteBuffer.allocate(16).putInt(1).put("free".toByteArray()).putLong(PADDING).array()
        private val pdf = ByteArrayOutputStream().also { out ->
            val document = android.graphics.pdf.PdfDocument()
            val page = document.startPage(android.graphics.pdf.PdfDocument.PageInfo.Builder(300, 400, 1).create())
            page.canvas.drawColor(Color.rgb(200, 30, 30)); document.finishPage(page); document.writeTo(out); document.close()
        }.toByteArray()
        private val server: SSLServerSocket = (SSLContext.getInstance("TLSv1.3").apply {
            init(fixtures.identity("desktop"), arrayOf(PinnedPeerTrust(PinnedTlsEngine.pin(fixtures.certificate("mobile")))), null)
        }.serverSocketFactory.createServerSocket(0, 5, InetAddress.getByName("127.0.0.1")) as SSLServerSocket).apply {
            needClientAuth = true; enabledProtocols = arrayOf("TLSv1.3")
        }
        val port get() = server.localPort

        init {
            Thread { runCatching { while (true) (server.accept() as SSLSocket).let { socket -> sockets += socket; Thread { runCatching { serve(socket) } }.start() } } }.start()
        }

        fun size(name: String): Long = when (name) { "huge.mp4" -> sample.size + PADDING; "report.pdf" -> pdf.size.toLong(); "clip.mp4" -> sample.size.toLong(); else -> 4_200_000L }

        private fun part(name: String, offset: Long, length: Int): ByteArray {
            val start = when (name) { "huge.mp4" -> huge; "report.pdf" -> pdf; else -> sample }
            return ByteArray(length).also { if (offset < start.size) start.copyInto(it, 0, offset.toInt(), minOf(start.size.toLong(), offset + length).toInt()) }
        }

        private fun serve(socket: SSLSocket) {
            socket.sslParameters = socket.sslParameters.apply { applicationProtocols = arrayOf(FileStreams.PROTOCOL) }
            socket.startHandshake()
            val input = DataInputStream(socket.inputStream.buffered())
            fun record() = ByteArray(input.readInt()).also(input::readFully)
            val out = socket.outputStream
            val binding = record()
            out.write(java.nio.ByteBuffer.allocate(4).putInt(binding.size).array() + binding); out.flush()
            val files = HashMap<Long, String>()
            fun answer(id: Long, head: JSONObject, body: ByteArray = ByteArray(0)) {
                if (body.isNotEmpty()) head.put("sha256", MessageDigest.getInstance("SHA-256").digest(body).joinToString("") { "%02x".format(it) })
                val text = head.put("id", id).put("ok", true).toString().toByteArray()
                out.write(java.nio.ByteBuffer.allocate(8 + text.size).putInt(text.size).putInt(body.size).put(text).array() + body); out.flush()
            }
            while (true) {
                val request = JSONObject(String(record())); val id = request.getLong("id")
                val name = request.optJSONObject("source")?.let { s -> s.optString("name").ifEmpty { s.optString("file_id") }.ifEmpty { s.optString("href").substringAfterLast('/') } }.orEmpty()
                val about = JSONObject().put("name", name).put("size", size(name)).put("version", "1".repeat(32)).put("end", true)
                when (request.getString("op")) {
                    "open" -> { files[id] = name; answer(id, about) }
                    "close" -> files.remove(id)
                    "thumb" -> { drawn += name; answer(id, about.put("duration_ms", if (name.endsWith(".mp4")) 3000 else 0), if (name.endsWith(".tar")) ByteArray(0) else picture(name)) }
                    "read" -> {
                        val file = files.getValue(request.getLong("file")); var at = request.getLong("offset")
                        val end = minOf(size(file), at + request.getLong("length"))
                        while (at < end) {
                            val block = part(file, at, minOf(FileStreams.BLOCK.toLong(), end - at).toInt())
                            read.addAndGet(block.size.toLong())
                            answer(id, JSONObject().put("offset", at).put("end", at + block.size == end), block); at += block.size
                        }
                    }
                }
            }
        }

        private fun picture(name: String): ByteArray {
            val tall = name.endsWith(".pdf") || name.endsWith(".html")
            val bitmap = Bitmap.createBitmap(if (tall) 360 else 480, if (tall) 480 else 320, Bitmap.Config.ARGB_8888)
            Canvas(bitmap).apply {
                drawColor(if (tall || name.endsWith(".md")) Color.WHITE else Color.HSVToColor(floatArrayOf((name.hashCode() and 255) * 360f / 256, .5f, .8f)))
                val ink = Paint().apply { color = Color.rgb(60, 60, 90); textSize = 34f }
                drawText(name, 24f, 60f, ink)
                for (line in 0..5) drawRect(24f, 100f + line * 34, 300f - line * 20, 112f + line * 34, ink)
            }
            return ByteArrayOutputStream().also { bitmap.compress(Bitmap.CompressFormat.JPEG, 80, it) }.toByteArray()
        }

        override fun close() { runCatching { server.close() }; sockets.forEach { runCatching { it.close() } } }
    }

    private companion object {
        const val PADDING = 3L * 1024 * 1024 * 1024
        val THUMBNAIL = Color.rgb(250, 128, 20)
    }
}
