package dev.raticode.mobile

import android.app.Application
import android.content.ContentValues
import android.graphics.Bitmap
import android.net.Uri
import android.provider.MediaStore
import androidx.activity.compose.setContent
import androidx.compose.ui.test.ComposeTimeoutException
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.test.onAllNodesWithContentDescription
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.performClick
import androidx.lifecycle.ViewModelStore
import androidx.test.platform.app.InstrumentationRegistry
import dev.raticode.mobile.live.*
import dev.raticode.mobile.ui.LiveScreen
import dev.raticode.mobile.ui.RaticodeTheme
import org.junit.Assert.assertEquals
import org.junit.Assume.assumeTrue
import org.junit.Rule
import org.junit.Test
import java.io.ByteArrayOutputStream
import java.io.File
import java.util.Random

/**
 * A message waiting on the phone for its files goes first, against `live-device-fixture.py --workspace --remote
 * --desktop --slow-files`, whose desktop takes 150 ms per 16 KiB chunk. A second message sent right after it, before
 * the chat shows it waiting and turns Send off, doesn't overtake it: it comes back with the reason, and the desktop
 * gets only the first, once its picture has arrived.
 */
class LiveHeldSendOrderTest {
    @get:Rule val compose = createAndroidComposeRule<MainActivity>()
    private val instrumentation = InstrumentationRegistry.getInstrumentation()

    private fun waitFor(what: String, client: LiveClient, timeout: Long = 30000, condition: () -> Boolean) {
        try { compose.waitUntil(timeout, condition) }
        catch (failure: ComposeTimeoutException) {
            val home = client.desktopViews["rem.home"] as? RemHome
            throw AssertionError("$what: held=${client.remHeld}; error=${client.requestError}; files=${client.files}; " +
                "messages=${home?.messages?.map { it.role to it.body }}; status=${client.status}", failure)
        }
    }

    private fun screenshot(name: String) {
        compose.waitForIdle()
        instrumentation.uiAutomation.executeShellCommand("screencap -p /data/local/tmp/raticode-$name").use {
            android.os.ParcelFileDescriptor.AutoCloseInputStream(it).readBytes()
        }
    }

    @Test fun aMessageSentRightAfterOneWaitingForItsFilesDoesntOvertakeIt() {
        val path = InstrumentationRegistry.getArguments().getString("heldOrderInvitationFile")
        assumeTrue("Requires a disposable fixture with --workspace --remote --desktop --slow-files", path != null)
        val app = instrumentation.targetContext.applicationContext as Application
        DeviceStore(app).reset()
        val owners = ViewModelStore()
        lateinit var client: LiveClient
        compose.runOnUiThread {
            client = LiveClient(app)
            owners.put("held", client)
            compose.activity.setContent { RaticodeTheme { LiveScreen(liveClient = client, startPage = "Threads") } }
            client.preview(File(path!!).readText()); client.pair()
        }
        val home = { client.desktopViews["rem.home"] as? RemHome }
        val mine = { home()?.messages.orEmpty().filter { it.role == "user" }.map { it.body } }
        val picture = noisePicture(app, "0-held-order-${System.currentTimeMillis()}.png")
        try {
            waitFor("desktop control", client) { client.connected && client.desktopControl }
            compose.waitUntil(5000) { compose.onAllNodesWithContentDescription("Rem").fetchSemanticsNodes().isNotEmpty() }
            compose.onNodeWithContentDescription("Rem").performClick()
            waitFor("Rem's file channel", client) { home()?.filesThread != null }

            // 1. A picture starts uploading; it takes a few seconds on this desktop.
            var fileId: String? = null
            compose.runOnUiThread { client.importRemFile(picture, "held-order.png") { fileId = it } }
            waitFor("upload under way", client) { client.files.firstOrNull { it.id == fileId }?.state == "receiving" }

            // 2. A message with it, then another at once, before the chat can show the first waiting.
            var failed = false
            var committed = false
            compose.runOnUiThread {
                client.sendRemMessage("Sent with a picture", listOf(fileId!!), hold = true)
                client.sendRemMessage("Sent right after", emptyList(), onCommitted = { committed = true }, onFailed = { failed = true })
            }
            waitFor("first waiting for its picture", client) { client.remHeld?.text == "Sent with a picture" }

            // 3. The second comes back with the reason instead of going ahead of the first.
            waitFor("second refused", client) { failed || committed }
            assertEquals("the second message was queued ahead of the waiting one", true, failed)
            assertEquals(RemSend.BEHIND_HELD, client.requestError)
            waitFor("reason shown", client) { compose.onAllNodesWithText(RemSend.BEHIND_HELD).fetchSemanticsNodes().isNotEmpty() }
            screenshot("held-order-refused.png")

            // 4. The first goes once its picture arrives, and the desktop never gets the second.
            waitFor("first sent and answered", client, 90_000) {
                client.remHeld == null && home()?.messages?.any { it.body == "Fixture Rem reply" } == true
            }
            assertEquals(listOf("Sent with a picture"), mine())
        } finally {
            app.contentResolver.delete(picture, null, null)
            compose.runOnUiThread { client.dismissRequestError(); client.reset(); owners.clear() }
        }
    }

    /** A noise PNG of about 600 KB, which doesn't compress, saved in Downloads. */
    private fun noisePicture(app: Application, name: String, side: Int = 440): Uri {
        val random = Random(7)
        val pixels = IntArray(side * side) { 0xFF000000.toInt() or (random.nextInt() and 0xFFFFFF) }
        val bitmap = Bitmap.createBitmap(pixels, side, side, Bitmap.Config.ARGB_8888).apply { setHasAlpha(false) }
        val bytes = ByteArrayOutputStream().also { bitmap.compress(Bitmap.CompressFormat.PNG, 100, it) }.toByteArray()
        bitmap.recycle()
        val values = ContentValues().apply { put(MediaStore.Downloads.DISPLAY_NAME, name); put(MediaStore.Downloads.MIME_TYPE, "image/png") }
        val uri = app.contentResolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values)!!
        app.contentResolver.openOutputStream(uri)!!.use { it.write(bytes) }
        return uri
    }
}
