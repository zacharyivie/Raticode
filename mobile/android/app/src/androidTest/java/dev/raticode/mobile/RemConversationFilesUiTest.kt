package dev.raticode.mobile

import android.app.Application
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.material3.Surface
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.ui.Modifier
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.test.platform.app.InstrumentationRegistry
import dev.raticode.mobile.live.*
import dev.raticode.mobile.ui.*
import org.junit.Rule
import org.junit.Test
import java.time.OffsetDateTime

class RemConversationFilesUiTest {
    @get:Rule val compose = createComposeRule()

    @Test fun aQueuedAttachmentStillPreviewsAfterDeliveryAlongsideRemsReplyFiles() {
        val app = InstrumentationRegistry.getInstrumentation().targetContext.applicationContext as Application
        val client = compose.runOnUiThread { TestClients.make(app) }
        compose.waitUntil(10000) { client.loaded }
        val now = OffsetDateTime.now().toString()
        val first = RemMessage("totals", "rem", "Send the sales figures and I'll check the totals.", now, null, "")
        val csv = RemFile("upload", "sales.csv", 900)
        val pdf = RemFile("report", "totals.pdf", 8192)
        val thread = RemConversationThread(first.id, "Sales totals")
        val home = RemHome("idle", "", "", 0, listOf(first), emptyList(), filesThread = "rem",
            replies = true, conversationThreads = listOf(thread))
        val host = AttachmentHost(files = { client.files }, previews = { emptyMap() }, requestPreview = {},
            openImage = { _, done -> done(null) }, openMedia = { _, done -> done(null) },
            readText = { _, done -> done(TextPreview("month,sales\nApril,1250", false)) }, open = { _, _ -> })
        compose.runOnIdle {
            client.publish("desktopControl", true)
            client.publish("desktopViews", mapOf("rem.home" to home))
            client.publish("storedFiles", listOf(LiveClient.LiveFile(csv.id, "rem", csv.name, "available", "upload", csv.size, csv.size),
                LiveClient.LiveFile(pdf.id, "rem", pdf.name, "available", "download", pdf.size, pdf.size)))
            client.publish("remQueued", listOf(RemSend.Queued("mine", "", listOf(csv.id), first.id)))
        }
        compose.setContent {
            RaticodeTheme {
                CompositionLocalProvider(LocalAttachments provides host) {
                    Surface(Modifier.fillMaxSize()) {
                        Column(Modifier.safeDrawingPadding()) {
                            RemConversationsScreen(client, client.desktopViews["rem.home"] as RemHome, thread.id, onOpen = {}, onTask = {}) {}
                        }
                    }
                }
            }
        }
        compose.onNode(hasText(csv.name) and hasAnyAncestor(hasTestTag("remQueued"))).assertIsDisplayed()
        // The desktop copy arrives while the outbox still has the same message. Neither file needs a caption.
        val mine = RemMessage("mine", "user", "", now, null, "", replyRoot = first.id, attachments = listOf(csv))
        val notes = RemLinkedFile("notes.md", 150, ChatLink.File("/work/notes.md", "notes.md"))
        val sent = RemMessage("sent", "rem", "", now, null, "", replyRoot = first.id,
            files = listOf(pdf, RemFile("expired", "chart.png", 6400)), linkedFiles = listOf(notes))
        compose.runOnIdle {
            client.publish("connected", true)
            client.publish("desktopViews", mapOf("rem.home" to home.copy(messages = listOf(first, mine, sent),
                conversationThreads = listOf(thread.copy(replies = 2)))))
        }
        compose.onNodeWithTag("remQueued").assertDoesNotExist()
        compose.runOnIdle { client.publish("remQueued", emptyList<RemSend.Queued>()) }
        val attachment = compose.onNode(hasContentDescription(csv.name, substring = true) and hasAnyAncestor(hasTestTag("conversationMessage-mine")))
        attachment.assertIsDisplayed().assertHasClickAction()
        val reply = hasAnyAncestor(hasTestTag("conversationMessage-sent"))
        compose.onNode(hasText(pdf.name) and reply).assertHasClickAction().assertIsDisplayed()
        compose.onNode(hasContentDescription("Save totals.pdf") and reply).assertIsDisplayed()
        compose.onNode(hasContentDescription("Open totals.pdf") and reply).assertIsDisplayed()
        compose.onNode(hasText(notes.name) and reply and hasAnyAncestor(hasTestTag("remFileChip"))).assertHasClickAction()
        compose.onNode(hasTestTag("remGoneFiles") and reply).assertTextEquals("No longer available: chart.png")
        Screenshots.take("rem-conversation-files.png")
        attachment.performClick()
        compose.onNodeWithText("April,1250", substring = true).assertIsDisplayed()
    }
}
