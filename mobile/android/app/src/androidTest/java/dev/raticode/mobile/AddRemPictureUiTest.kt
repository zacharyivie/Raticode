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
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.unit.dp
import androidx.test.platform.app.InstrumentationRegistry
import dev.raticode.mobile.live.Rems
import dev.raticode.mobile.ui.AddRemForm
import dev.raticode.mobile.ui.Header
import dev.raticode.mobile.ui.RaticodeTheme
import dev.raticode.mobile.ui.RemForm
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test

class AddRemPictureUiTest {
    @get:Rule val compose = createComposeRule()

    private fun checkPictures(selected: String) {
        compose.onNodeWithTag("remsPictureName").assertIsDisplayed().assertTextEquals(selected)
        compose.onNodeWithTag("remsPictureCheck", useUnmergedTree = true).assertIsDisplayed()
            .assert(hasAnyAncestor(hasTestTag("remsPicture-${selected.lowercase()}")))
        val radio = SemanticsMatcher.expectValue(SemanticsProperties.Role, Role.RadioButton)
        val horizontalScroll = SemanticsMatcher.keyIsDefined(SemanticsProperties.HorizontalScrollAxisRange)
        compose.onAllNodes(radio).assertCountEquals(8)
        for (picture in listOf("teal", "amber", "rose", "violet", "lime", "sky", "coral", "slate")) {
            val choice = compose.onNodeWithTag("remsPicture-$picture")
            choice.assert(radio).assertIsEnabled().assertHasClickAction().assertContentDescriptionEquals(picture)
                .assert(!hasAnyAncestor(horizontalScroll)).assertIsDisplayed()
            if (picture == selected.lowercase()) choice.assertIsSelected() else choice.assertIsNotSelected()
            // A sliver of Slate counts as displayed. Check the full touch target after clipping.
            val bounds = choice.getBoundsInRoot()
            assertTrue("$picture clipped to $bounds", bounds.right - bounds.left >= 47.5.dp && bounds.bottom - bounds.top >= 47.5.dp)
        }
    }

    @Test fun refreshKeepsTheSuggestionAndSavesAManualDuplicate() {
        val items = JSONArray()
        fun add(picture: String) {
            items.put(JSONObject().put("id", "rat-${items.length()}").put("picture", picture))
        }
        val listing = JSONObject().put("rems", items).put("suggested_name", "Pax")
        Rems.parseSettings(listing).pictures.filterNot { it == "slate" }.forEach(::add)
        var view by mutableStateOf(Rems.parseSettings(listing))
        var saved = JSONObject()
        compose.setContent {
            RaticodeTheme(darkTheme = false) {
                Surface {
                    Column(Modifier.width(320.dp).fillMaxHeight().safeDrawingPadding()) {
                        Header("Add a Rem")
                        Column(Modifier.verticalScroll(rememberScrollState()).padding(16.dp)) {
                            AddRemForm(view, busy = false) { saved = it }
                        }
                    }
                }
            }
        }
        val slate = compose.onNodeWithTag("remsPicture-slate")
        checkPictures("Slate")
        Screenshots.take("raticode-add-rem-picture-320.png")

        // The suggestion is now the most used colour. Keep it until the user picks another.
        add("slate")
        add("slate")
        view = Rems.parseSettings(listing.put("suggested_name", "Cody"))
        slate.assertIsSelected()
        compose.onNodeWithTag("remsPicture-teal").performClick()
        add("teal")
        view = Rems.parseSettings(listing)
        checkPictures("Teal")
        assertEquals(0, saved.length())
        compose.onNodeWithTag("remsAddSave").assertTextEquals("Add Pax").performScrollTo().performClick()
        compose.runOnIdle {
            assertEquals("teal", saved.getString("picture"))
            assertEquals("Pax", saved.getString("suggested_name"))
        }
    }

    @Test fun editingShowsTheSavedPictureAndSendsTheTalkBackChoice() {
        val app = InstrumentationRegistry.getInstrumentation().targetContext.applicationContext as Application
        val client = compose.runOnUiThread { TestClients.make(app) }
        val pax = JSONObject().put("id", "pax").put("name", "Pax").put("picture", "slate")
        val listing = JSONObject().put("rems", JSONArray().put(pax))
        var view by mutableStateOf(Rems.parseSettings(listing))
        val changes = mutableListOf<String>()
        compose.setContent {
            RaticodeTheme(darkTheme = true) {
                Surface {
                    Column(Modifier.width(360.dp).fillMaxHeight().safeDrawingPadding()) {
                        Header("Rems")
                        Column(Modifier.verticalScroll(rememberScrollState()).padding(16.dp)) {
                            RemForm(client, view, view.rems.single(), busy = false, onChange = {
                                changes.add(it.getString("picture"))
                            }, onSavePicture = { _, _ -> error("Expected a colour only") }, onRemove = {})
                        }
                    }
                }
            }
        }
        checkPictures("Slate")
        Screenshots.take("raticode-edit-rem-picture-360.png")
        compose.onNodeWithContentDescription("rose").performSemanticsAction(SemanticsActions.OnClick)
        compose.runOnIdle {
            assertEquals(listOf("rose"), changes)
            pax.put("picture", changes.single())
            view = Rems.parseSettings(listing)
        }
        checkPictures("Rose")
        Screenshots.take("raticode-edit-rem-picture-rose.png")
    }
}
