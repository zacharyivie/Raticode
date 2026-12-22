package dev.raticode.mobile

import android.app.Application
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.asAndroidBitmap
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.unit.dp
import androidx.test.platform.app.InstrumentationRegistry
import dev.raticode.mobile.live.*
import dev.raticode.mobile.ui.*
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import java.security.MessageDigest

class RemPictureLayersUiTest {
    @get:Rule val compose = createComposeRule()
    private val app get() = InstrumentationRegistry.getInstrumentation().targetContext.applicationContext as Application
    private val colours = listOf("teal", "amber", "rose", "violet", "lime", "sky", "coral", "slate")
    private val faces = listOf("cheerful", "sleepy", "curious")
    private val ears = listOf("round", "pointed", "folded")

    @Test fun everyPictureMatchesDesktopPixels() {
        // Hash the same 576 RGBA buffers, in the same order, as remPicture.test.mjs.
        val digest = MessageDigest.getInstance("SHA-256")
        val pixels = IntArray(32 * 32)
        for (face in faces) for (ear in ears) for (fur in colours) for (background in colours) {
            val parts = RemPictureParts(face, ear, fur, background)
            val image = RemPictureArt.image(app.resources, parts)
            image.readPixels(pixels)
            for (pixel in pixels) {
                digest.update((pixel ushr 16).toByte())
                digest.update((pixel ushr 8).toByte())
                digest.update(pixel.toByte())
                digest.update((pixel ushr 24).toByte())
            }
        }
        assertEquals("1c007f9cf0bbc6a36bc883c13533bec59c4d1a5bf0b90f4d51599cda07222351",
            digest.digest().joinToString("") { "%02x".format(it) })
    }

    private fun person(index: Int): RemPerson {
        val fur = if (index == 8) "amber" else colours[index]
        val background = if (index == 8) "sky" else colours[(index + 3) % colours.size]
        val parts = RemPictureParts(faces[index / 3], ears[index % 3], fur, background)
        return RemPerson("rat$index", listOf("Pax", "Cody", "Pip")[index % 3], fur, pictureParts = parts)
    }

    @Test fun savedPicturesAtBadgeChatAndSettingsSizesKeepTheWorkingCount() {
        val run = RemRun("r", "executing", "2026-12-04T10:00:00+00:00", "", "", false, false, "", "")
        val task = RemTask("t", "t", "errand", "enabled", 1, RemSchedule("once", "", "", emptyList(), 0), "", "", run, null, remId = "rat4")
        val home = RemHome("idle", "", "", 0, emptyList(), listOf(task),
            rems = listOf(Rems.DEFAULT, person(0), person(4), person(8), RemPerson("legacy", "Dot", "rose")))
        compose.setContent {
            RaticodeTheme(darkTheme = false) {
                Surface(Modifier.fillMaxSize()) {
                    Column(Modifier.safeDrawingPadding(), verticalArrangement = Arrangement.spacedBy(16.dp),
                        horizontalAlignment = Alignment.CenterHorizontally) {
                        RemHeader(home, null, {})
                        for ((index, face) in faces.withIndex()) {
                            Text(face.replaceFirstChar { it.uppercase() }, style = MaterialTheme.typography.titleMedium)
                            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceEvenly) {
                                ears.forEachIndexed { column, ear ->
                                    val person = person(index * 3 + column)
                                    Column(horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(6.dp)) {
                                        Box(Modifier.testTag("sample-${person.id}")) { RemPicture(person, 64.dp) }
                                        Text(ear, style = MaterialTheme.typography.labelMedium)
                                        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                                            RemPicture(person, 20.dp)
                                            RemMessageFace(person)
                                            RemPicture(person, 44.dp)
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
        compose.onNodeWithTag("remPulse-rat4", useUnmergedTree = true).assertExists()
        compose.onNodeWithTag("remCount-rat4", useUnmergedTree = true).onChild().assertTextEquals("1")
        compose.onNodeWithTag("remStrip-legacy").assertIsDisplayed()
        for (index in 0..8) {
            val person = person(index)
            val bitmap = compose.onNodeWithTag("sample-${person.id}").captureToImage().asAndroidBitmap()
            checkColours(bitmap, person.pictureParts!!)
        }
        Screenshots.take("raticode-rem-picture-layers.png")
    }

    private fun checkColours(bitmap: android.graphics.Bitmap, parts: RemPictureParts) {
        // Sample the background and forehead, well inside each patch.
        val original = RemPictureArt.image(app.resources, parts).asAndroidBitmap()
        for (y in listOf(2, 13)) assertEquals(original.getPixel(16, y),
            bitmap.getPixel(bitmap.width / 2, bitmap.height * (2 * y + 1) / 64))
    }

    @Test fun settingsPreviewsChangeOnlyTheFur() {
        val client = compose.runOnUiThread { TestClients.make(app) }
        val parts = RemPictureParts("curious", "folded", "amber", "sky")
        val rem = JSONObject().put("id", "pax").put("name", "Pax").put("picture", parts.fur).put("picture_parts", parts.toJson())
        val offered = JSONArray(colours).put("mint").put("rem")
        val view = Rems.parseSettings(JSONObject().put("rems", JSONArray().put(rem)).put("pictures", offered))
        var change = JSONObject()
        compose.setContent {
            RaticodeTheme(darkTheme = true) {
                Surface(Modifier.fillMaxSize()) {
                    Column(Modifier.safeDrawingPadding()) {
                        Header("Rems")
                        Column(Modifier.verticalScroll(rememberScrollState()).padding(16.dp)) {
                            RemForm(client, view, view.rems.single(), busy = false, onChange = { change = it },
                                onSavePicture = { _, _ -> error("Expected a colour only") }, onRemove = {})
                        }
                    }
                }
            }
        }
        compose.onNodeWithTag("remsPicture-mint").assertDoesNotExist()
        compose.onNodeWithTag("remsPicture-rem").assertDoesNotExist()
        compose.onNodeWithTag("remsPicture-amber").assertIsSelected()
        for (fur in colours) {
            val tile = compose.onNode(hasTestTag("remPicture-$fur") and hasAnyAncestor(hasTestTag("remsPicture-$fur")),
                useUnmergedTree = true).captureToImage().asAndroidBitmap()
            checkColours(tile, parts.copy(fur = fur))
        }
        Screenshots.take("raticode-rem-picture-settings.png")
        compose.onNodeWithTag("remsPicture-rose").performClick()
        // Saved parts are enough to preview the picture. This listing didn't advertise picture_parts_version.
        compose.runOnIdle { assertEquals("""{"picture":"rose"}""", change.toString()) }
    }
}
