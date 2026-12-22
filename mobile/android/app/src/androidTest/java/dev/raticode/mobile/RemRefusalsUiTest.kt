package dev.raticode.mobile

import android.app.Application
import android.content.Intent
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.material3.Surface
import androidx.compose.ui.Modifier
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.test.platform.app.InstrumentationRegistry
import dev.raticode.mobile.live.*
import dev.raticode.mobile.share.ShareSession
import dev.raticode.mobile.ui.RaticodeTheme
import dev.raticode.mobile.ui.RemPage
import dev.raticode.mobile.voice.VoiceController
import dev.raticode.mobile.voice.VoiceState
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.*
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import java.time.OffsetDateTime
import java.util.UUID

class RemRefusalsUiTest {
    @get:Rule val compose = createComposeRule()
    private val app = InstrumentationRegistry.getInstrumentation().targetContext.applicationContext as Application
    private lateinit var client: LiveClient
    private var sequence = 0L

    @Before fun offline() {
        val store = DeviceStore(app)
        store.reset()
        store.save(store.load().put("desktop_control", true))
        store.close()
        client = compose.runOnUiThread { TestClients.make(app) }
        compose.waitUntil(10000) { client.loaded && client.desktopControl }
    }

    @After fun clear() {
        TestClients.clear()
        DeviceStore(app).reset()
    }

    // Feed the real receipt handler on the sync thread, including outbox removal and duplicate checks.
    private fun refuse(request: String, detail: String, error: Boolean = false) {
        val payload = JSONObject().put("detail", detail)
        if (error) payload.put("code", "conflict").put("retryable", true)
        else payload.put("op", "rem.message").put("ok", false).put("code", "unavailable")
            .put("part", 0).put("parts", 1).put("body", "")
        val event = JSONObject().put("version", 2).put("id", UUID.randomUUID().toString())
            .put("type", if (error) "error" else "desktop.result").put("sequence", ++sequence)
            .put("thread_id", JSONObject.NULL).put("request_id", request).put("payload", payload)
        val receive = LiveClient::class.java.getDeclaredMethod("receive", JSONObject::class.java).apply { isAccessible = true }
        val enqueue = LiveClient::class.java.getDeclaredMethod("enqueue", Function0::class.java).apply { isAccessible = true }
        val deliver: () -> Unit = { receive.invoke(client, event) }
        assertEquals(true, enqueue.invoke(client, deliver))
    }

    @Test fun voiceAndShareHandleOnlyTheirOwnRefusals() {
        val voice = compose.runOnUiThread {
            LiveRuntime.install(client)
            VoiceController(app)
        }
        val share = compose.runOnUiThread {
            ShareSession(app).apply {
                load(Intent(Intent.ACTION_SEND).setType("text/plain").putExtra(Intent.EXTRA_TEXT, "Shared text"), app.packageName)
            }
        }
        compose.waitUntil(5000) { share.phase == ShareSession.Phase.REVIEW }
        compose.runOnIdle {
            client.publish("paired", true)
            client.publish("remReady", true)
            voice.sendSuggestion("Voice request")
            share.send()
            client.sendRemMessage("Chat request", emptyList())
        }
        compose.waitUntil(10000) { voice.state is VoiceState.Waiting && share.watching && client.remQueued.size == 3 }
        val ids = client.remQueued.associate { it.text to it.id }
        refuse(ids.getValue("Voice request"), "Voice failed")
        refuse(ids.getValue("Shared text"), "Share failed")
        refuse(ids.getValue("Chat request"), "Chat failed")
        compose.waitUntil(10000) { voice.state is VoiceState.Failed && share.error != null && client.remQueued.isEmpty() }
        assertEquals(VoiceState.Failed("Voice request", "Voice failed", true), voice.state)
        assertEquals("Rem didn't take it: Share failed", share.error)
        // Share keeps its own draft. The voice and chat messages still need recovery in Rem's chat.
        assertEquals(setOf(ids.getValue("Voice request"), ids.getValue("Chat request")), client.remUnsent.keys)
    }

    @Test fun refusedMessagesStayInSendOrderAndRecoverIndividually() {
        val first = "Check the release notes."
        val second = "Send me the sales totals."
        val third = "What changed today?"
        val notes = "The project is closed."
        val totals = "The report is no longer available."
        val home = RemHome("idle", "", "", 0, listOf(
            RemMessage("hello", "rem", "What would you like me to check?", OffsetDateTime.now().toString(), null, "")
        ), emptyList())
        compose.runOnIdle {
            client.publish("desktopViews", mapOf("rem.home" to home))
            client.sendRemMessage(first, emptyList())
            client.sendRemMessage(second, emptyList())
        }
        compose.waitUntil(10000) { client.remQueued.size == 2 }
        val (one, two) = client.remQueued
        refuse(two.id, totals)
        refuse(two.id, totals)
        refuse(one.id, notes, error = true)
        compose.waitUntil(10000) { client.remQueued.isEmpty() }
        compose.setContent {
            RaticodeTheme(darkTheme = false) {
                Surface(Modifier.safeDrawingPadding()) { RemPage(client) }
            }
        }
        fun row(text: String) = hasAnyAncestor(hasAnyChild(hasText("Didn't send: $text")))
        fun checkRow(body: String, reason: String) {
            compose.onNodeWithText("Didn't send: $reason").assertIsDisplayed()
            compose.onNode(hasText(body) and row(reason)).assertIsDisplayed()
            for (label in listOf("Try again", "Edit")) compose.onNode(hasText(label) and row(reason)).assertIsDisplayed().assertIsEnabled()
        }
        checkRow(first, notes)
        checkRow(second, totals)
        assertTrue(compose.onNodeWithText(first).fetchSemanticsNode().boundsInRoot.top <
            compose.onNodeWithText(second).fetchSemanticsNode().boundsInRoot.top)

        compose.runOnIdle { client.sendRemMessage(third, emptyList()) }
        compose.waitUntil(10000) { client.remQueued.singleOrNull()?.text == third }
        compose.onNodeWithText(third).assertIsDisplayed()
        checkRow(first, notes)
        checkRow(second, totals)
        compose.waitForIdle()
        Screenshots.take("rem-refused-messages.png")

        compose.onNode(hasText("Try again") and row(notes)).performClick()
        compose.waitUntil(10000) { client.remQueued.map { it.text } == listOf(third, first) }
        compose.onNodeWithText("Didn't send: $notes").assertDoesNotExist()
        checkRow(second, totals)
        val retry = client.remQueued.last()
        assertNotEquals(one.id, retry.id)
        refuse(retry.id, notes)
        compose.waitUntil(10000) { client.remQueued.size == 1 }
        checkRow(first, notes)
        compose.onNode(hasText("Edit") and row(totals)).performClick()
        compose.onNodeWithTag("remComposer").assertTextContains(second)
        compose.onNodeWithText("Didn't send: $totals").assertDoesNotExist()
        checkRow(first, notes)
        assertEquals(listOf(third), client.remQueued.map { it.text })
    }
}
