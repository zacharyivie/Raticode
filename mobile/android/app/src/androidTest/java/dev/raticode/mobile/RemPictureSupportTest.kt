package dev.raticode.mobile

import android.app.Application
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Surface
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.asAndroidBitmap
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.unit.dp
import androidx.test.platform.app.InstrumentationRegistry
import dev.raticode.mobile.live.DeviceStore
import dev.raticode.mobile.live.LiveJournal
import dev.raticode.mobile.live.Outbox
import dev.raticode.mobile.live.RemPictureDraft
import dev.raticode.mobile.live.RemPictureReplay
import dev.raticode.mobile.live.RemPictureParts
import dev.raticode.mobile.live.Rems
import dev.raticode.mobile.ui.AddRemForm
import dev.raticode.mobile.ui.Header
import dev.raticode.mobile.ui.RaticodeTheme
import dev.raticode.mobile.ui.RemForm
import dev.raticode.mobile.ui.RemPictureArt
import dev.raticode.mobile.ui.RemsSettingsPage
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test

class RemPictureSupportTest {
    @get:Rule val compose = createComposeRule()

    private val choices = RemPictureParts("curious", "folded", "amber", "sky")
    private val sent = mutableListOf<JSONObject>()
    private val listing = JSONObject().put("suggested_name", "Pax")
    private var view by mutableStateOf(Rems.parseSettings(listing))

    private fun version(number: Int?) {
        compose.runOnIdle { view = Rems.parseSettings(listing.put("picture_parts_version", number)) }
    }

    private fun form(adding: Boolean, savePicture: (JSONObject, (String?) -> Unit) -> Unit = { params, done ->
        sent.add(params)
        done(null)
    }) {
        val app = InstrumentationRegistry.getInstrumentation().targetContext.applicationContext as Application
        val client = compose.runOnUiThread { TestClients.make(app).apply { publish("connected", true) } }
        compose.setContent {
            RaticodeTheme(darkTheme = !adding) {
                Surface(Modifier.fillMaxSize()) {
                    Column(Modifier.safeDrawingPadding()) {
                        Header(if (adding) "Add a Rem" else "Rems")
                        Column(Modifier.verticalScroll(rememberScrollState()).padding(16.dp)) {
                            if (adding) AddRemForm(view, busy = false) { sent.add(it) }
                            else RemForm(client, view, view.rems.single(), busy = false,
                                onChange = { sent.add(it) }, onSavePicture = savePicture, onRemove = {})
                        }
                    }
                }
            }
        }
    }

    private fun coloursOnly() {
        compose.onNodeWithTag("remsEditPicture").assertDoesNotExist()
        for (colour in listOf("teal", "amber", "rose", "violet", "lime", "sky", "coral", "slate")) {
            compose.onNodeWithTag("remsPicture-$colour").assertIsDisplayed().assertIsEnabled()
        }
    }

    private fun choosePicture() {
        compose.onNodeWithTag("remsEditPicture").performClick()
        compose.onNodeWithText("Curious").performScrollTo().performClick()
        compose.onNodeWithText("Folded").performScrollTo().performClick()
        compose.onNodeWithTag("remsFur-amber").performScrollTo().performClick()
        compose.onNodeWithTag("remsBackground-sky").performScrollTo().performClick()
    }

    private fun checkDraft() {
        compose.onNodeWithText("Curious").assertIsSelected()
        compose.onNodeWithText("Folded").assertIsSelected()
        compose.onNodeWithTag("remsFur-amber").assertIsSelected()
        compose.onNodeWithTag("remsBackground-sky").assertIsSelected()
    }

    private fun checkBackgroundSwatches() {
        val resources = InstrumentationRegistry.getInstrumentation().targetContext.resources
        for (colour in Rems.pictureColours) {
            val tile = compose.onNodeWithTag("remsBackground-$colour").performScrollTo().captureToImage().asAndroidBitmap()
            val picture = RemPictureArt.image(resources, choices.copy(background = colour)).asAndroidBitmap()
            assertEquals(colour, picture.getPixel(0, 0), tile.getPixel(tile.width / 2, tile.height / 2))
        }
    }

    private fun checkSaved() {
        compose.runOnIdle {
            assertEquals(choices, RemPictureParts.parse(sent.single()))
            assertEquals("amber", sent.single().getString("picture"))
        }
    }

    @Test fun goingOfflineExplainsWhySaveIsDisabledUntilSupportIsConfirmedAgain() {
        val app = InstrumentationRegistry.getInstrumentation().targetContext.applicationContext as Application
        val client = compose.runOnUiThread { TestClients.make(app) }
        compose.waitUntil(10000) { client.loaded }
        listing.put("rems", JSONArray().put(JSONObject().put("id", "pax").put("name", "Pax").put("picture", "teal")))
        val supported = Rems.parseSettings(listing.put("picture_parts_version", 1))
        compose.runOnIdle {
            client.publish("desktopControl", true)
            client.publish("connected", true)
            client.publish("desktopViews", mapOf(Rems.READ to supported))
        }
        compose.setContent {
            RaticodeTheme(darkTheme = false) {
                Surface(Modifier.safeDrawingPadding()) { RemsSettingsPage(client) {} }
            }
        }
        choosePicture()
        val save = compose.onNodeWithTag("remsPictureSave")
        save.assertIsEnabled()
        // The last listing still says version 1 when the connection goes away.
        compose.runOnIdle { client.publish("connected", false) }
        save.assertIsNotEnabled().performClick()
        compose.onNodeWithText("You're disconnected from your computer", substring = true).assertIsDisplayed()
        checkDraft()
        Screenshots.take("rem-picture-offline.png")
        compose.runOnIdle {
            client.publish("desktopViews", mapOf(Rems.READ to supported.copy(supportsPictureParts = false)))
            client.publish("connected", true)
        }
        save.assertIsNotEnabled()
        compose.onNodeWithText("Your computer can't save custom pictures", substring = true).assertIsDisplayed()
        compose.runOnIdle { client.publish("desktopViews", mapOf(Rems.READ to supported)) }
        compose.onNodeWithTag("remsPictureUnavailable").assertDoesNotExist()
        save.assertIsEnabled()
        checkDraft()

        compose.onNodeWithText("Cancel").performClick()
        compose.onNodeWithTag("remsAdd").performClick()
        choosePicture()
        save.assertTextEquals("Use picture").performClick()
        compose.runOnIdle { client.publish("connected", false) }
        compose.onNodeWithTag("remsAddSave").assertIsNotEnabled()
        compose.onNodeWithTag("remsPicture-amber").assertIsSelected()
        compose.onNodeWithText("You're disconnected from your computer", substring = true).assertIsDisplayed()
        Screenshots.take("rem-add-picture-offline.png")
    }

    @Test fun reconnectKeepsTheWholeQueuedPictureUntilAFreshReadConfirmsSupport() {
        val app = InstrumentationRegistry.getInstrumentation().targetContext.applicationContext as Application
        val client = compose.runOnUiThread { TestClients.make(app) }
        compose.waitUntil(10000) { client.loaded }
        val params = JSONObject().put("action", "edit").put("rem_id", "pax").put("picture", choices.fur)
            .put("picture_parts", choices.toJson()).put("revision", 4)
        val (journal, original) = LiveJournal.prepare(JSONObject(), "desktop.action", null,
            JSONObject().put("op", Rems.CHANGE).put("params", params))
        val outbox = journal.getJSONArray("outbox")
        val replay = RemPictureReplay()
        val wire = mutableListOf<JSONObject>()
        replay.reading("old")
        replay.reconnect(outbox) { wire.add(it) }
        replay.reading("current")
        listing.put("rems", JSONArray().put(JSONObject().put("id", "rem").put("name", "Rem").put("picture", "rem"))
            .put(JSONObject().put("id", "pax").put("name", "Pax").put("picture", "teal")))
        fun answer(id: String, version: Int?) {
            val result = replay.listing(id, Rems.parseSettings(listing.put("picture_parts_version", version)))
            replay.release(outbox) { wire.add(it) }
            compose.runOnIdle { client.publish("desktopViews", mapOf(Rems.READ to result)) }
        }
        answer("old", 1)
        answer("current", null)
        assertTrue(wire.isEmpty())
        compose.runOnIdle {
            client.publish("connected", true)
            client.publish("desktopControl", true)
        }
        compose.setContent {
            RaticodeTheme(darkTheme = false) {
                Surface(Modifier.safeDrawingPadding()) { RemsSettingsPage(client) {} }
            }
        }
        compose.onNodeWithTag("remsTab-pax").performClick()
        compose.onNodeWithTag("remsPictureQueued").assertIsDisplayed()
        coloursOnly()
        Screenshots.take("rem-picture-queued.png")
        replay.reading("restored")
        answer("restored", 1)
        compose.onNodeWithTag("remsPictureQueued").assertDoesNotExist()
        assertEquals(original.toString(), wire.single().toString())
        assertEquals(choices, RemPictureParts.parse(wire.single().getJSONObject("payload").getJSONObject("params")))
    }

    private fun rejectedPicture(state: JSONObject): JSONObject {
        val params = JSONObject().put("action", "edit").put("rem_id", "pax").put("picture", choices.fur)
            .put("picture_parts", choices.toJson()).put("revision", 4)
        val (journal, original) = LiveJournal.prepare(state, "desktop.action", null,
            JSONObject().put("op", Rems.CHANGE).put("params", params))
        Outbox.acknowledge(journal, original.getString("request_id"), "desktop.result", JSONObject().put("ok", false))
        return journal
    }

    @Test fun keepSavedDiscardsTheRejectedDraftWhenThePictureChangesDuringReview() {
        val app = InstrumentationRegistry.getInstrumentation().targetContext.applicationContext as Application
        val store = DeviceStore(app)
        store.reset()
        store.save(rejectedPicture(store.load().put("desktop_control", true)))
        store.close()
        try {
            val client = compose.runOnUiThread { TestClients.make(app) }
            compose.waitUntil(10000) { client.loaded && client.desktopControl }
            val pax = JSONObject().put("id", "pax").put("name", "Pax")
            listing.put("picture_parts_version", 1).put("rems", JSONArray()
                .put(JSONObject().put("id", "rem").put("name", "Rem").put("picture", "rem")).put(pax))
            fun refresh(revision: Int, colour: String) {
                pax.put("picture", colour)
                val updated = Rems.parseSettings(listing.put("revision", revision))
                compose.runOnIdle { client.publish("desktopViews", mapOf(Rems.READ to updated)) }
            }
            compose.runOnIdle { client.publish("connected", true) }
            refresh(5, "teal")
            compose.setContent {
                RaticodeTheme(darkTheme = false) {
                    Surface(Modifier.safeDrawingPadding()) { RemsSettingsPage(client) {} }
                }
            }
            compose.onNodeWithTag("remsTab-pax").performClick()
            val review = compose.onNodeWithTag("remsReviewPicture")
            review.performClick()
            compose.onNodeWithText("Cancel").performClick()
            review.assertIsDisplayed().performClick()
            refresh(6, "rose")
            compose.onNodeWithContentDescription("Saved, rose fur").assertIsDisplayed()
            checkDraft()
            Screenshots.take("rem-picture-review-conflict.png")
            compose.onNodeWithText("Keep saved").performClick()
            compose.waitUntil(10000) { client.remPictureDrafts.isEmpty() }
            compose.onNodeWithTag("remsPictureDraft").assertDoesNotExist()
            compose.onNodeWithTag("remsPicture-rose").assertIsSelected()
            Screenshots.take("rem-picture-kept.png")
            TestClients.clear()
            val saved = DeviceStore(app).load()
            assertTrue(RemPictureDraft.read(saved).isEmpty())
            assertEquals(0, saved.getJSONArray("outbox").length())
        } finally {
            TestClients.clear()
            DeviceStore(app).reset()
        }
    }

    @Test fun rejectedPictureCanBeReviewedAfterAnotherEditRenamesTheRem() {
        val app = InstrumentationRegistry.getInstrumentation().targetContext.applicationContext as Application
        val client = compose.runOnUiThread { TestClients.make(app) }
        compose.waitUntil(10000) { client.loaded }
        val journal = rejectedPicture(JSONObject())
        val drafts = RemPictureDraft.read(JSONObject(journal.toString()))
        listing.put("revision", 5).put("rems", JSONArray().put(JSONObject().put("id", "rem").put("name", "Rem").put("picture", "rem"))
            .put(JSONObject().put("id", "pax").put("name", "Kit").put("picture", "teal")))
        fun update(version: Int?) {
            compose.runOnIdle {
                client.publish("desktopViews", mapOf(Rems.READ to Rems.parseSettings(listing.put("picture_parts_version", version))))
            }
        }
        compose.runOnIdle {
            client.publish("connected", true)
            client.publish("desktopControl", true)
            client.publish("remPictureDrafts", drafts)
        }
        update(1)
        compose.setContent {
            RaticodeTheme(darkTheme = false) {
                Surface(Modifier.safeDrawingPadding()) { RemsSettingsPage(client) {} }
            }
        }
        compose.onNodeWithTag("remsTab-pax").performClick()
        compose.onNodeWithText("Couldn’t save Kit’s picture").assertIsDisplayed()
        Screenshots.take("rem-picture-draft.png")
        val review = compose.onNodeWithTag("remsReviewPicture")
        compose.runOnIdle { client.publish("connected", false) }
        review.assertIsNotEnabled()
        compose.onNodeWithText("Reconnect to your computer to review this draft.").assertIsDisplayed()
        Screenshots.take("rem-picture-draft-offline.png")
        compose.runOnIdle { client.publish("connected", true) }
        update(null)
        review.assertIsNotEnabled()
        Screenshots.take("rem-picture-draft-unavailable.png")
        update(1)
        review.assertIsEnabled().performClick()
        checkDraft()
        compose.onNodeWithText("Picture for Kit").assertIsDisplayed()
        compose.onNodeWithTag("remsPictureSave").assertIsEnabled()
        checkBackgroundSwatches()
        Screenshots.take("rem-picture-review.png")
        compose.onNodeWithText("Cancel").performClick()
        review.performClick()
        checkDraft()
        update(2)
        compose.onNodeWithTag("remsPictureSave").assertIsNotEnabled()
        checkDraft()
    }

    @Test fun missingOrUnfamiliarPictureOpensAndSavesWithASupportedColour() {
        val row = JSONObject().put("id", "pax").put("name", "Pax")
        listing.put("rems", JSONArray().put(row)).put("picture_parts_version", 1)
        view = Rems.parseSettings(listing)
        form(adding = false)
        for (colour in listOf(null, "mint")) {
            compose.runOnIdle {
                row.put("picture", colour)
                view = Rems.parseSettings(listing)
            }
            compose.onNodeWithTag("remsEditPicture").performClick()
            compose.onNodeWithTag("remsFur-teal").assertIsSelected()
            compose.onNodeWithTag("remsBackground-teal").assertIsSelected()
            if (colour == null) Screenshots.take("rem-picture-fallback.png")
            compose.onNodeWithTag("remsPictureSave").performClick()
            compose.runOnIdle {
                assertEquals(RemPictureParts("cheerful", "round", "teal", "teal"), RemPictureParts.parse(sent.single()))
                assertEquals("teal", sent.single().getString("picture"))
                sent.clear()
            }
        }
    }

    @Test fun noVersionOrUnknownVersionSendsOnlyColourEvenWithSavedParts() {
        listing.put("rems", JSONArray().put(JSONObject().put("id", "pax").put("name", "Pax")
            .put("picture", "amber").put("picture_parts", choices.toJson())))
        view = Rems.parseSettings(listing)
        form(adding = false)
        for (number in listOf(null, 2)) {
            version(number)
            coloursOnly()
            compose.onNodeWithTag("remsPicture-rose").performClick()
            compose.runOnIdle {
                assertEquals("""{"picture":"rose"}""", sent.single().toString())
                sent.clear()
            }
        }
        Screenshots.take("rem-colours-only.png")
    }

    @Test fun firstCustomPictureStaysWithNewRemUntilItCanBeAdded() {
        form(adding = true)
        coloursOnly()
        compose.onNodeWithTag("remsPicture-teal").performClick()
        version(2)
        coloursOnly()
        val add = compose.onNodeWithTag("remsAddSave")
        add.performScrollTo().performClick()
        compose.runOnIdle {
            assertFalse(sent.single().has("picture_parts"))
            assertEquals("teal", sent.single().getString("picture"))
            sent.clear()
        }
        version(1)
        compose.onNodeWithTag("remsEditPicture").performScrollTo()
        choosePicture()
        checkDraft()
        Screenshots.take("rem-first-picture.png")
        compose.onNodeWithTag("remsPictureSave").assertTextEquals("Use picture").performClick()
        compose.onNodeWithTag("remsPicture-amber").performScrollTo().assertIsSelected()
        Screenshots.take("rem-add-picture.png")
        version(null)
        compose.onNodeWithTag("remsPictureUnavailable").performScrollTo().assertIsDisplayed()
        add.assertIsNotEnabled()
        compose.onNodeWithTag("remsPicture-rose").assertIsNotEnabled()
        Screenshots.take("rem-add-picture-unavailable.png")
        compose.runOnIdle { assertTrue(sent.isEmpty()) }
        version(1)
        add.performScrollTo().assertIsEnabled().performClick()
        checkSaved()
    }

    @Test fun localRefusalKeepsTheEditorOpenUntilTheRetryCommits() {
        listing.put("rems", JSONArray().put(JSONObject().put("id", "pax").put("name", "Pax").put("picture", "teal")))
        view = Rems.parseSettings(listing.put("picture_parts_version", 1))
        lateinit var finish: (String?) -> Unit
        form(adding = false) { params, done -> sent.add(params); finish = done }
        choosePicture()
        val save = compose.onNodeWithTag("remsPictureSave")
        save.performClick()
        save.assertIsNotEnabled()
        checkDraft()
        compose.runOnIdle { finish("The phone is busy. Try again.") }
        compose.onNodeWithTag("remsPictureSaveError").assertIsDisplayed()
        checkDraft()
        save.assertIsEnabled().performClick()
        compose.runOnIdle {
            assertEquals(listOf(choices, choices), sent.map { RemPictureParts.parse(it) })
            finish(null)
        }
        save.assertDoesNotExist()
    }

    @Test fun fullProtectedQueuePreservesAllFourChoicesAndAllowsAnotherSave() {
        val app = InstrumentationRegistry.getInstrumentation().targetContext.applicationContext as Application
        val store = DeviceStore(app)
        store.reset()
        val outbox = JSONArray()
        repeat(LiveJournal.MAX_OUTBOX) {
            val (_, event) = LiveJournal.prepare(JSONObject().put("sequence", it), "catalog.request", null, JSONObject())
            outbox.put(event.toString())
        }
        store.save(store.load().put("desktop_control", true).put("outbox", outbox).put("sequence", outbox.length()))
        store.close()
        try {
            val client = compose.runOnUiThread { TestClients.make(app) }
            compose.waitUntil(10000) { client.loaded && client.desktopControl }
            listing.put("picture_parts_version", 1).put("revision", 7).put("rems", JSONArray()
                .put(JSONObject().put("id", "pax").put("name", "Pax").put("picture", "teal")))
            compose.runOnIdle {
                client.publish("connected", true)
                client.publish("desktopViews", mapOf(Rems.READ to Rems.parseSettings(listing)))
            }
            compose.setContent {
                RaticodeTheme(darkTheme = false) {
                    Surface(Modifier.safeDrawingPadding()) { RemsSettingsPage(client) {} }
                }
            }
            choosePicture()
            val save = compose.onNodeWithTag("remsPictureSave")
            save.performClick()
            compose.waitUntil(10000) { compose.onAllNodesWithTag("remsPictureSaveError").fetchSemanticsNodes().isNotEmpty() }
            compose.onNodeWithText("The offline queue is full.", substring = true).assertIsDisplayed()
            checkDraft()
            save.assertIsEnabled()
            Screenshots.take("rem-picture-queue-full.png")
            compose.onNodeWithText("Sleepy").performClick().assertIsSelected()
            compose.runOnIdle { assertFalse(Rems.READ in client.desktopBusy) }
        } finally {
            TestClients.clear()
            DeviceStore(app).reset()
        }
    }

    @Test fun supportLossKeepsTheOpenDraftAndBlocksSaveUntilVersionOneReturns() {
        listing.put("rems", JSONArray().put(JSONObject().put("id", "pax").put("name", "Pax").put("picture", "teal")))
        view = Rems.parseSettings(listing.put("picture_parts_version", 1))
        form(adding = false)
        compose.onNodeWithTag("remsEditPicture").assertIsDisplayed()
        Screenshots.take("rem-edit-picture.png")
        choosePicture()
        val save = compose.onNodeWithTag("remsPictureSave")
        save.assertTextEquals("Save").assertIsEnabled()
        version(2)
        checkDraft()
        compose.onNodeWithTag("remsPictureUnavailable").assertIsDisplayed()
        save.assertIsNotEnabled().performClick()
        compose.runOnIdle { assertTrue(sent.isEmpty()) }
        Screenshots.take("rem-edit-picture-unavailable.png")
        version(1)
        checkDraft()
        compose.onNodeWithTag("remsPictureUnavailable").assertDoesNotExist()
        save.assertIsEnabled()
        checkBackgroundSwatches()
        Screenshots.take("rem-edit-picture-restored.png")
        save.performClick()
        checkSaved()
    }
}
