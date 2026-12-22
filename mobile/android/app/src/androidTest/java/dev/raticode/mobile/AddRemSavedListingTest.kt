package dev.raticode.mobile

import android.app.Application
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.material3.Surface
import androidx.compose.ui.Modifier
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.test.platform.app.InstrumentationRegistry
import dev.raticode.mobile.live.Rems
import dev.raticode.mobile.ui.RaticodeTheme
import dev.raticode.mobile.ui.RemsSettingsPage
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Rule
import org.junit.Test

class AddRemSavedListingTest {
    @get:Rule val compose = createComposeRule()

    @Test fun firstLiveListingKeepsSuggestedPicture() = refresh(manual = false)

    @Test fun firstLiveListingKeepsManualDuplicate() = refresh(manual = true)

    @Test fun addedRemShowsItsSavedFurColourBesideColourOnlyPictures() {
        val app = InstrumentationRegistry.getInstrumentation().targetContext.applicationContext as Application
        val client = compose.runOnUiThread { TestClients.make(app) }
        compose.waitUntil(10000) { client.loaded }
        val listing = Rems.parseSettings(JSONObject("""
            {"rems":[
              {"id":"rem","name":"Rem","picture":"rem"},
              {"id":"pax","name":"Pax","picture":"amber","instructions":"Review changes to the phone app.",
               "picture_parts":{"version":1,"face":"curious","ears":"folded","fur":"amber","background":"sky"}},
              {"id":"kit","name":"Kit","picture":"teal","instructions":"Keep the website up to date."}
            ]}
        """))
        compose.runOnIdle {
            client.publish("connected", true)
            client.publish("desktopControl", true)
            client.publish("desktopViews", mapOf(Rems.READ to listing))
        }
        compose.setContent {
            RaticodeTheme(darkTheme = false) {
                Surface(Modifier.safeDrawingPadding()) { RemsSettingsPage(client) {} }
            }
        }
        for ((id, colour) in listOf("pax" to "amber", "kit" to "teal")) {
            compose.onNodeWithTag("remsTab-$id").performClick()
            compose.onNodeWithTag("remsForm-$id").assertIsDisplayed()
            compose.onNodeWithTag("remsPicture-$colour").assertIsSelected().assertIsDisplayed()
            compose.waitForIdle()
            Screenshots.take("raticode-saved-picture-$id.png")
        }
    }

    private fun refresh(manual: Boolean) {
        val app = InstrumentationRegistry.getInstrumentation().targetContext.applicationContext as Application
        val client = compose.runOnUiThread { TestClients.make(app) }
        compose.waitUntil(10000) { client.loaded }
        fun listing(suggested: String, pictures: Map<String, String>): Map<String, Any> {
            val rows = JSONArray()
            for ((name, picture) in mapOf("Rem" to "rem") + pictures) {
                rows.put(JSONObject().put("id", name.lowercase()).put("name", name).put("picture", picture))
            }
            return mapOf(Rems.READ to Rems.parseSettings(JSONObject().put("rems", rows).put("suggested_name", suggested)))
        }
        val saved = listing("Pax", mapOf("Kit" to "teal", "Juno" to "amber", "Pip" to "rose", "Ash" to "violet",
            "Tess" to "lime", "Reed" to "sky", "Finn" to "coral"))
        compose.runOnIdle {
            client.publish("connected", true)
            client.publish("desktopControl", true)
            client.publish("desktopViews", saved)
            client.publish("savedViewAt", mapOf(Rems.READ to System.currentTimeMillis()))
        }
        compose.setContent {
            RaticodeTheme(darkTheme = false) {
                Surface(Modifier.safeDrawingPadding()) { RemsSettingsPage(client) {} }
            }
        }
        compose.onNodeWithTag("savedViewNote").assertIsDisplayed()
        compose.onNodeWithTag("remsAdd").performScrollTo().performClick()
        compose.onNodeWithTag("remsPicture-slate").assertIsSelected()
        val picture = if (manual) "teal" else "slate"
        val choice = compose.onNodeWithTag("remsPicture-$picture")
        if (manual) choice.performScrollTo().performClick()
        choice.assertIsSelected()
        compose.onNodeWithContentDescription("More threads").performScrollTo().performClick()

        // Neither choice can be suggested by a freshly opened form after this update.
        compose.runOnIdle {
            client.publish("desktopViews", listing("Cody", mapOf("Kit" to "teal", "Zoe" to "slate")))
            client.publish("savedViewAt", emptyMap<String, Long>())
        }
        compose.onNodeWithTag("savedViewNote").assertDoesNotExist()
        compose.onNodeWithTag("remsTab-zoe").assertExists()
        compose.onNodeWithTag("remsAdd").assertIsSelected()
        choice.assertIsSelected().assertIsDisplayed()
        compose.onNodeWithTag("remsThreads").assertTextEquals("3")
        compose.onNodeWithTag("remsAddSave").assertTextEquals("Add Pax")
        Screenshots.take("raticode-add-rem-live-$picture.png")
    }
}
