package dev.raticode.mobile

import android.app.Application
import android.view.KeyEvent
import android.view.ViewGroup
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Surface
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.asAndroidBitmap
import androidx.compose.ui.platform.ViewRootForTest
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.DialogWindowProvider
import androidx.test.platform.app.InstrumentationRegistry
import dev.raticode.mobile.live.RemPictureChoice
import dev.raticode.mobile.live.RemPictureParts
import dev.raticode.mobile.live.Rems
import dev.raticode.mobile.ui.AddRemForm
import dev.raticode.mobile.ui.Header
import dev.raticode.mobile.ui.PictureEditor
import dev.raticode.mobile.ui.RaticodeTheme
import dev.raticode.mobile.ui.RemForm
import dev.raticode.mobile.ui.RemPictureArt
import kotlin.random.Random
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test

class RemPictureEditorTest {
    @get:Rule val compose = createComposeRule()
    private val original = RemPictureParts("cheerful", "round", "teal", "teal")
    private val choices = RemPictureParts("curious", "folded", "amber", "sky")
    private val sent = mutableListOf<JSONObject>()
    private fun listing(revision: Int, parts: RemPictureParts = original) = Rems.parseSettings(
        JSONObject().put("picture_parts_version", 1).put("revision", revision).put("suggested_name", "Kit")
            .put("rems", JSONArray().put(JSONObject().put("id", "pax").put("name", "Pax")
                .put("picture", parts.fur).put("picture_parts", parts.toJson())))
    )
    private var view by mutableStateOf(listing(4))

    private fun form(adding: Boolean) {
        val app = InstrumentationRegistry.getInstrumentation().targetContext.applicationContext as Application
        val client = compose.runOnUiThread { TestClients.make(app).apply { publish("connected", true) } }
        compose.setContent {
            RaticodeTheme(darkTheme = !adding) {
                Surface(Modifier.fillMaxSize()) {
                    Column(Modifier.safeDrawingPadding()) {
                        Header(if (adding) "Add a Rem" else "Rems")
                        Column(Modifier.verticalScroll(rememberScrollState()).padding(16.dp)) {
                            if (adding) AddRemForm(view, busy = false) { sent.add(it) }
                            else RemForm(client, view, view.rems.single { it.person.id == "pax" }, busy = false,
                                onChange = { sent.add(it) }, onSavePicture = { params, done -> sent.add(params); done(null) }, onRemove = {})
                        }
                    }
                }
            }
        }
    }

    private fun open() = compose.onNodeWithText("Edit picture").performScrollTo().performClick()
    private fun save() = compose.onNodeWithTag("remsPictureSave")
    private fun preview(label: String, parts: RemPictureParts) = compose.onNodeWithContentDescription(
        "$label, ${parts.face} face, ${parts.ears} ears, ${parts.fur} fur, ${parts.background} background"
    ).assertIsDisplayed()

    private fun images(parts: RemPictureParts) = listOf("Preview", "In chat").map {
        preview(it, parts).captureToImage().asAndroidBitmap().copy(android.graphics.Bitmap.Config.ARGB_8888, false)
    }

    private fun pressEnter(control: SemanticsNodeInteraction) {
        // Switch Android out of touch mode before moving keyboard focus.
        val keyboardInput = InstrumentationRegistry.getInstrumentation()
        keyboardInput.sendKeyDownUpSync(KeyEvent.KEYCODE_TAB)
        control.requestFocus().assertIsFocused()
        keyboardInput.sendKeyDownUpSync(KeyEvent.KEYCODE_ENTER)
    }

    private fun checkTilePicture(label: String, parts: RemPictureParts) {
        val picture = compose.onNode(hasTestTag("remPicture-${parts.fur}") and hasAnyAncestor(hasContentDescription(label)),
            useUnmergedTree = true).assertIsDisplayed().captureToImage().asAndroidBitmap()
        val resources = InstrumentationRegistry.getInstrumentation().targetContext.resources
        val expected = RemPictureArt.image(resources, parts).asAndroidBitmap()
        // Sample the background, forehead, ear and eye inside the circular crop before selecting the tile.
        for ((x, y) in listOf(16 to 2, 16 to 13, 10 to 8, 10 to 18)) {
            assertEquals("$label at ($x, $y)", expected.getPixel(x, y),
                picture.getPixel(picture.width * (2 * x + 1) / (2 * expected.width),
                    picture.height * (2 * y + 1) / (2 * expected.height)))
        }
    }

    @Test fun faceAndEarTilesPreviewTheDraftAt320And360Dp() {
        form(false)
        for (width in listOf(320, 360)) {
            open()
            // The editor has its own window, independent of the width of the form underneath.
            val dialog = compose.onNode(isDialog())
            val root = dialog.fetchSemanticsNode().root as ViewRootForTest
            compose.runOnIdle {
                val window = (root.view.parent as DialogWindowProvider).window
                window.setLayout(with(compose.density) { width.dp.roundToPx() }, ViewGroup.LayoutParams.WRAP_CONTENT)
            }
            dialog.assertWidthIsEqualTo(width.dp)
            preview("Preview", original)
            var draft = if (width == 320) original.copy(fur = "amber", background = "sky")
                        else original.copy(fur = "violet", background = "rose")
            compose.onNodeWithTag("remsFur-${draft.fur}").performScrollTo().performClick()
            compose.onNodeWithTag("remsBackground-${draft.background}").performScrollTo().performClick()
            var before = images(draft)
            fun pick(category: String, choice: String, next: RemPictureParts) {
                val label = "$category, $choice"
                val tile = compose.onNodeWithContentDescription(label).performScrollTo()
                tile.assertIsDisplayed().assertIsEnabled().assertHasClickAction().assertIsNotSelected()
                    .assert(SemanticsMatcher.expectValue(SemanticsProperties.Role, Role.RadioButton))
                    .assertContentDescriptionEquals(label).assertTextEquals(choice.replaceFirstChar { it.uppercase() })
                checkTilePicture(label, next)
                if (width == 360 && choice == "folded") pressEnter(tile) else tile.performClick()
                tile.assertIsSelected()
                val after = images(next)
                assertTrue(label, before.zip(after).all { (a, b) -> !a.sameAs(b) })
                before = after
                draft = next
                compose.runOnIdle { assertTrue(sent.isEmpty()) }
            }
            pick("Face", "curious", draft.copy(face = "curious"))
            pick("Ears", "folded", draft.copy(ears = "folded"))
            pick("Face", "cheerful", draft.copy(face = "cheerful"))
            pick("Ears", "pointed", draft.copy(ears = "pointed"))
            pick("Face", "sleepy", draft.copy(face = "sleepy"))
            pick("Ears", "round", draft.copy(ears = "round"))
            compose.onNodeWithText("Starting pictures").performScrollTo()
            Screenshots.take("phone-picture-tiles-$width.png")
            compose.onNodeWithText("Cancel").performClick()
        }
        compose.runOnIdle { assertTrue(sent.isEmpty()) }
    }

    @Test fun previousPicturePreviewsAndRestoresBothOriginalAndCustomArtwork() {
        val colour = JSONObject().put("picture", "teal")
        val custom = JSONObject().put("picture", choices.fur).put("picture_parts", choices.toJson())
        fun saved(revision: Int, picture: JSONObject, previous: JSONObject? = null) {
            val row = JSONObject(picture.toString()).put("id", "pax").put("name", "Pax").put("previous_picture", previous)
            view = Rems.parseSettings(JSONObject().put("picture_parts_version", 1).put("supports_colour_only_picture", true)
                .put("revision", revision).put("rems", JSONArray().put(row)))
        }
        saved(4, colour)
        form(false)
        val previous = compose.onNodeWithText("Previous picture")
        open()
        previous.assertDoesNotExist()
        compose.onNodeWithText("Scout").performClick()
        save().performClick()
        compose.runOnIdle {
            assertEquals(choices, RemPictureParts.parse(sent.single()))
            saved(5, custom, colour)
        }
        open()
        previous.assertIsDisplayed().performClick().assertIsSelected()
        compose.onNodeWithContentDescription("Preview, teal fur").assertIsDisplayed()
        compose.onNodeWithContentDescription("In chat, teal fur").assertIsDisplayed()
        Screenshots.take("phone-previous-colour.png")
        compose.onNodeWithText("Cancel").performClick()
        open()
        preview("Preview", choices)
        previous.performClick()
        compose.onNodeWithText("Shuffle").performClick()
        compose.onNodeWithText("Undo shuffle").performClick()
        compose.onNodeWithContentDescription("Preview, teal fur").assertIsDisplayed()
        compose.runOnIdle { assertEquals(1, sent.size) }
        save().performClick()
        compose.runOnIdle {
            val change = sent[1]
            assertEquals("teal", change.getString("colour_only_picture"))
            assertEquals(5, change.getInt("revision"))
            assertEquals(2, change.length())
            saved(6, colour, custom)
        }
        open()
        compose.onNodeWithContentDescription("Preview, teal fur").assertIsDisplayed()
        previous.assertIsDisplayed().performClick()
        preview("Preview", choices)
        preview("In chat", choices)
        Screenshots.take("phone-previous-custom.png")
        compose.runOnIdle { assertEquals(2, sent.size) }
        save().performClick()
        compose.runOnIdle {
            assertEquals(choices, RemPictureParts.parse(sent[2]))
            assertEquals(6, sent[2].getInt("revision"))
        }
    }

    @Test fun onlyAnotherAddedRemWithTheSamePictureIsNamedAndSaveStillWorks() {
        val others = Rems.parseSettings(JSONObject().put("rems", JSONArray()
            .put(JSONObject().put("id", "rem").put("picture", "teal"))
            .put(JSONObject().put("id", "finn").put("name", "Finn").put("picture", "teal").put("removed", true))
        )).rems
        val pax = view.rems.single()
        val pip = pax.copy(person = pax.person.copy(id = "pip", name = "Pip", pictureParts = null))
        view = view.copy(rems = others + pax)
        form(false)
        open()
        val hint = compose.onNodeWithText("uses this picture too.", substring = true)
        hint.assertDoesNotExist()
        compose.runOnIdle { view = view.copy(rems = view.rems + pip, revision = 5) }
        hint.assertIsDisplayed().assertTextEquals("Pip uses this picture too.")
        compose.onNodeWithText("Pointed").performScrollTo().performClick()
        hint.assertDoesNotExist()
        compose.onNodeWithText("Round").performScrollTo().performClick()
        hint.assertIsDisplayed()
        compose.onNodeWithTag("remsBackground-sky").performScrollTo().performClick()
        hint.assertDoesNotExist()
        compose.onNodeWithText("Scout").performScrollTo().performClick()
        hint.assertDoesNotExist()
        val moss = pax.copy(person = pax.person.copy(id = "moss", name = "Moss", picture = choices.fur, pictureParts = choices))
        compose.runOnIdle { view = view.copy(rems = listOf(pax, moss), revision = 6) }
        compose.onNodeWithText("Copy from a Rem").assertDoesNotExist()
        preview("Preview", choices)
        hint.assertIsDisplayed().assertTextEquals("Moss uses this picture too.")
        Screenshots.take("phone-picture-match.png")
        save().assertIsEnabled().performClick()
        compose.runOnIdle {
            assertEquals(choices, RemPictureParts.parse(sent.single()))
            assertEquals(6, sent.single().getInt("revision"))
        }
    }

    @Test fun startingPicturesChangeBothPreviewsAndReopenWithAllFourChoices() {
        form(false)
        open()
        val pictures = mapOf(
            "Sunny" to RemPictureParts("cheerful", "round", "coral", "lime"),
            "Scout" to choices,
            "Dusk" to RemPictureParts("sleepy", "pointed", "violet", "rose"),
        )
        var before = images(original)
        for ((name, parts) in pictures) {
            compose.onNodeWithText(name).assertIsDisplayed().performClick().assertIsSelected()
            compose.onNodeWithContentDescription("Face, ${parts.face}").assertIsSelected()
            compose.onNodeWithContentDescription("Ears, ${parts.ears}").assertIsSelected()
            compose.onNodeWithTag("remsFur-${parts.fur}").assertIsSelected()
            compose.onNodeWithTag("remsBackground-${parts.background}").assertIsSelected()
            val after = images(parts)
            assertTrue(name, before.zip(after).all { (a, b) -> !a.sameAs(b) })
            before = after
        }
        Screenshots.take("phone-starting-pictures.png")
        compose.onNodeWithText("Round").performScrollTo().performClick()
        compose.onNodeWithText("Dusk").assertIsNotSelected()
        images(pictures.getValue("Dusk").copy(ears = "round"))
        compose.onNodeWithText("Cancel").performClick()
        open()
        preview("Preview", original)
        compose.runOnIdle { assertTrue(sent.isEmpty()) }
        compose.onNodeWithText("Scout").performClick()
        val saved = images(choices)
        save().performClick()
        compose.runOnIdle {
            val params = sent.single()
            assertEquals(choices, RemPictureParts.parse(params))
            assertEquals(choices.fur, params.getString("picture"))
            view = listing(5, RemPictureParts.parse(params)!!)
        }
        open()
        compose.onNodeWithText("Scout").assertIsSelected()
        assertTrue(saved.zip(images(choices)).all { (a, b) -> a.sameAs(b) })
    }

    private var editing by mutableStateOf(true)

    private fun shuffleEditor() {
        val first = object : Random() {
            override fun nextBits(bitCount: Int) = 0
        }
        compose.setContent {
            RaticodeTheme(darkTheme = false) {
                val saved = view.rems.single { it.person.id == "pax" }.person
                if (editing) PictureEditor(view, RemPictureChoice(saved.pictureParts!!), false, false, "Edit picture", "Save",
                    saved = saved, random = first, onDismiss = { editing = false }, onSave = { parts, done ->
                        sent.add(view.pictureChange(parts)!!)
                        done(null)
                    })
            }
        }
    }

    private fun action(name: String) = compose.onNodeWithContentDescription(name).performScrollTo()

    @Test fun shufflePrefersUnusedPicturesAndAllowsMatchesWhenBothEarShapesAreTaken() {
        val pax = view.rems.single()
        val round = choices.copy(ears = "round")
        val pointed = choices.copy(ears = "pointed")
        fun addOther(name: String, parts: RemPictureParts) = compose.runOnIdle {
            val other = pax.copy(person = pax.person.copy(id = name.lowercase(), name = name, picture = parts.fur, pictureParts = parts))
            view = view.copy(revision = view.revision + 1, rems = view.rems + other)
        }
        shuffleEditor()
        val shuffle = compose.onNodeWithText("Shuffle")
        val undo = compose.onNodeWithText("Undo shuffle")
        val hint = compose.onNodeWithText("uses this picture too.", substring = true)
        compose.onNodeWithText("Scout").performClick()
        addOther("Pip", round)
        action("Shuffle ears").performClick()
        preview("Preview", pointed)
        undo.performClick()
        preview("Preview", choices)
        for (part in listOf("face", "fur", "background")) action("Lock $part").performClick()
        action("Shuffle ears").assertIsEnabled()
        shuffle.performClick()
        preview("Preview", pointed)
        hint.assertDoesNotExist()
        Screenshots.take("phone-shuffle-unused.png")
        undo.performClick()
        preview("Preview", choices)
        action("Ears, round").performClick()
        hint.assertIsDisplayed().assertTextEquals("Pip uses this picture too.")
        save().assertIsEnabled()
        compose.onNodeWithText("Scout").performScrollTo().performClick()
        addOther("Fern", pointed)
        action("Shuffle ears").assertIsEnabled()
        shuffle.performClick()
        preview("Preview", round)
        hint.assertIsDisplayed().assertTextEquals("Pip uses this picture too.")
        Screenshots.take("phone-shuffle-match.png")
        compose.runOnIdle { assertTrue(sent.isEmpty()) }
        save().assertIsEnabled().performClick()
        compose.runOnIdle { assertEquals(round, RemPictureParts.parse(sent.single())) }
    }

    @Test fun shuffleRespectsLocksAndOnlySavesTheSelectedParts() {
        shuffleEditor()
        val shuffle = compose.onNodeWithText("Shuffle")
        val undo = compose.onNodeWithText("Undo shuffle")
        val reset = compose.onNodeWithText("Reset")
        undo.assertIsNotEnabled()
        reset.assertIsNotEnabled()
        compose.onNodeWithText("Folded").performScrollTo().performClick()
        val manual = original.copy(ears = "folded")
        for ((part, expected) in mapOf(
            "face" to manual.copy(face = "sleepy"), "ears" to original,
            "fur" to manual.copy(fur = "amber"), "background" to manual.copy(background = "amber"),
        )) {
            action("Shuffle $part").performClick()
            preview("Preview", expected)
            undo.performClick()
            preview("Preview", manual)
        }
        action("Lock ears").performClick().assertIsOn()
        action("Lock fur").performClick()
        action("Shuffle ears").assertIsNotEnabled()
        shuffle.performClick()
        val shuffled = manual.copy(face = "sleepy", background = "amber")
        preview("Preview", shuffled)
        preview("In chat", shuffled)
        Screenshots.take("phone-shuffle.png")
        action("Shuffle background").performClick()
        preview("Preview", shuffled.copy(background = "teal"))
        undo.performClick().assertIsNotEnabled()
        preview("Preview", shuffled)
        action("Lock background").performClick()
        action("Lock face").performClick()
        shuffle.assertIsNotEnabled()
        for (part in listOf("face", "ears", "fur", "background")) action("Shuffle $part").assertIsNotEnabled()
        Screenshots.take("phone-locked.png")
        reset.performClick()
        preview("Preview", original)
        shuffle.assertIsNotEnabled()
        action("Lock fur").performClick()
        shuffle.performClick()
        val result = original.copy(fur = "amber")
        preview("Preview", result)
        compose.runOnIdle { assertTrue(sent.isEmpty()) }
        save().performClick()
        compose.runOnIdle {
            val params = sent.single()
            assertEquals("amber", params.getString("picture"))
            assertEquals(result, RemPictureParts.parse(params))
            assertEquals(2, params.length())
            view = listing(5, RemPictureParts.parse(params)!!)
            editing = true
        }
        preview("Preview", result)
        action("Lock face").assertIsOff()
        undo.assertIsNotEnabled()
        shuffle.assertIsEnabled().performClick()
        preview("Preview", RemPictureParts("sleepy", "pointed", "teal", "amber"))
    }

    @Test fun cancelSendsNothingAndEachChoiceRedrawsBothPreviewsBeforeOneSave() {
        form(false)
        open()
        compose.onNodeWithText("Sleepy").performClick()
        compose.onNodeWithText("Cancel").performClick()
        open()
        var before = images(original)
        var parts = original
        fun change(label: String, next: RemPictureParts, keyboard: Boolean = false) {
            val control = compose.onNodeWithContentDescription(label).performScrollTo()
            if (keyboard) pressEnter(control) else control.performClick()
            control.assertIsSelected()
            val after = images(next)
            assertTrue(label, before.zip(after).all { (a, b) -> !a.sameAs(b) })
            before = after
            parts = next
        }
        change("Face, curious", parts.copy(face = "curious"), keyboard = true)
        change("Ears, folded", parts.copy(ears = "folded"))
        change("Fur, amber", parts.copy(fur = "amber"))
        change("Background, sky", choices)
        compose.runOnIdle { view = listing(5); assertTrue(sent.isEmpty()) }
        preview("Preview", choices)
        Screenshots.take("phone-picture-editor.png")
        save().assertTextEquals("Save").performClick()
        compose.runOnIdle {
            assertEquals(choices, RemPictureParts.parse(sent.single()))
            assertEquals(5, sent.single().getInt("revision"))
        }
    }

    @Test fun faceOnlyChangeShowsBothPicturesUntilAnExplicitChoice() {
        form(false)
        val other = original.copy(face = "sleepy")
        for (replace in listOf(false, true)) {
            compose.runOnIdle { view = listing(6) }
            open()
            compose.onNodeWithText("Folded").performClick()
            compose.runOnIdle { view = listing(7, other) }
            preview("Saved", other)
            preview("Your draft", original.copy(ears = "folded"))
            preview("In chat", original.copy(ears = "folded"))
            compose.onNodeWithText("Save").assertDoesNotExist()
            compose.runOnIdle { assertTrue(sent.isEmpty()) }
            if (!replace) compose.onNodeWithText("Keep saved").performClick()
            else {
                compose.onNodeWithText("Reset").performClick()
                preview("Your draft", original)
                compose.onNodeWithText("Folded").performScrollTo().performClick()
                preview("Your draft", original.copy(ears = "folded"))
                Screenshots.take("phone-picture-conflict.png")
                compose.onNodeWithText("Save mine").performClick()
            }
        }
        compose.runOnIdle {
            assertEquals(7, sent.single().getInt("revision"))
            assertEquals(original.copy(ears = "folded"), RemPictureParts.parse(sent.single()))
        }
    }

    @Test fun copyOnlyAnAddedRemsCustomPictureAndChangeEarsBeforeAdding() {
        val custom = choices.copy(background = "lime")
        val pax = listing(4, custom).rems.single().copy(instructions = "Check releases", projects = listOf("docs"),
            selfWork = true, maxThreads = 7, config = mapOf("provider" to "codex"))
        val moss = view.rems.single().let { it.copy(person = it.person.copy(id = "moss", name = "Moss",
            pictureParts = original.copy(face = "sleepy"))) }
        val other = listOf(
            pax.copy(person = Rems.DEFAULT.copy(pictureParts = custom)),
            pax.copy(person = pax.person.copy(id = "former", name = "Finn", removed = true)),
            pax.copy(person = pax.person.copy(id = "pip", name = "Pip", pictureParts = null)),
        )
        view = view.copy(rems = other)
        form(true)
        val suggestion = compose.onNodeWithTag("remsPictureName").fetchSemanticsNode()
            .config[SemanticsProperties.Text].single().text.lowercase()
        open()
        val copy = compose.onNodeWithText("Copy from a Rem")
        copy.assertDoesNotExist()
        compose.runOnIdle { view = view.copy(revision = 5, rems = other + pax + moss) }
        copy.assertIsDisplayed().performClick()
        preview("Preview", view.initialPicture(suggestion))
        for (name in listOf("Rem", "Finn", "Pip")) compose.onNodeWithText(name).assertDoesNotExist()
        val label = "Pax, curious face, folded ears, amber fur, lime background"
        compose.onNodeWithText("Moss").assertIsDisplayed()
        val source = compose.onNodeWithContentDescription(label).assertTextEquals("Pax")
        checkTilePicture(label, custom)
        Screenshots.take("phone-copy-picture.png")
        source.performClick()
        preview("Preview", custom)
        compose.onNodeWithText("Cancel").performClick()
        compose.onNodeWithTag("remsPicture-$suggestion").assertIsSelected()
        open()
        preview("Preview", view.initialPicture(suggestion))
        copy.performClick()
        source.performClick()
        compose.onNodeWithText("Shuffle").performClick()
        compose.onNodeWithText("Undo shuffle").performClick()
        images(custom)
        action("Ears, pointed").performClick()
        val variation = custom.copy(ears = "pointed")
        val edited = images(variation)
        compose.onNodeWithTag("remsBackground-lime").assertIsSelected().assertHeightIsEqualTo(48.dp)
        Screenshots.take("phone-copy-pointed.png")
        save().assertTextEquals("Use picture").performClick()
        open()
        assertTrue(edited.zip(images(variation)).all { (a, b) -> a.sameAs(b) })
        compose.onNodeWithText("Cancel").performClick()
        compose.runOnIdle { assertTrue(sent.isEmpty()) }
        compose.onNodeWithTag("remsAddSave").performScrollTo().performClick()
        compose.runOnIdle {
            val params = sent.single()
            assertEquals(variation, RemPictureParts.parse(params))
            assertEquals("amber", params.getString("picture"))
            assertEquals("Kit", params.getString("suggested_name"))
            assertEquals("", params.getString("instructions"))
            assertEquals(0, params.getJSONArray("projects").length())
            assertEquals(2, params.getInt("max_threads"))
            assertEquals(6, params.length())
            assertEquals(custom, view.rems.single { it.person.id == "pax" }.person.pictureParts)
        }
    }

    @Test fun newPictureStaysOnFormThroughRefreshUntilAdd() {
        form(true)
        val suggestion = compose.onNodeWithTag("remsPictureName").fetchSemanticsNode()
            .config[SemanticsProperties.Text].single().text.lowercase()
        assertTrue(suggestion != original.fur)
        open()
        preview("Preview", view.initialPicture(suggestion))
        compose.onNodeWithText("Sunny").performClick()
        compose.onNodeWithText("Cancel").performClick()
        compose.onNodeWithTag("remsPicture-$suggestion").assertIsSelected()
        open()
        preview("Preview", view.initialPicture(suggestion))
        compose.onNodeWithText("Shuffle").performClick()
        compose.onNodeWithText("Reset").performClick()
        compose.onNodeWithText("Curious").performClick()
        compose.onNodeWithText("Folded").performClick()
        compose.onNodeWithTag("remsFur-amber").performScrollTo().performClick()
        compose.onNodeWithTag("remsBackground-sky").performScrollTo().performClick()
        compose.runOnIdle { view = listing(8, choices) }
        compose.onNodeWithText("Pax uses this picture too.").assertIsDisplayed()
        preview("Preview", choices)
        preview("In chat", choices)
        Screenshots.take("phone-new-picture.png")
        save().assertTextEquals("Use picture").performClick()
        compose.runOnIdle { view = listing(9, choices) }
        open()
        preview("Preview", choices)
        compose.onNodeWithText("Pax uses this picture too.").assertIsDisplayed()
        compose.onNodeWithText("Cancel").performClick()
        compose.runOnIdle { assertTrue(sent.isEmpty()) }
        compose.onNodeWithTag("remsAddSave").performScrollTo().performClick()
        compose.runOnIdle { assertEquals(choices, RemPictureParts.parse(sent.single())) }
    }
}
