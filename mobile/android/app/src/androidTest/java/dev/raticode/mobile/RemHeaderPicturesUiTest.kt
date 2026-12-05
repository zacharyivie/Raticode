package dev.raticode.mobile

import android.graphics.Bitmap
import androidx.compose.foundation.layout.width
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.asAndroidBitmap
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.unit.dp
import androidx.test.platform.app.InstrumentationRegistry
import dev.raticode.mobile.live.RemHome
import dev.raticode.mobile.live.RemPerson
import dev.raticode.mobile.live.RemRun
import dev.raticode.mobile.live.RemSchedule
import dev.raticode.mobile.live.RemTask
import dev.raticode.mobile.live.Rems
import dev.raticode.mobile.ui.RaticodeTheme
import dev.raticode.mobile.ui.RemHeader
import dev.raticode.mobile.ui.ThreadIcons
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import java.io.File

/**
 * The top of the Rem tab, as the desktop's chat header: every Rem's picture, the working ones pulsing in their own colour
 * with a count over them, no status words, and Tasks as its own button.
 */
class RemHeaderPicturesUiTest {
    @get:Rule val compose = createComposeRule()

    private fun run(state: String) = RemRun("r-$state", state, "2026-12-04T10:00:00+00:00", "", "", false, false, "", "")
    private fun task(id: String, rem: String, active: RemRun? = null) =
        RemTask(id, id, "errand", "enabled", 1, RemSchedule("once", "", "", emptyList(), 0), "", "", active, null, remId = rem)

    private val rems = listOf(Rems.DEFAULT, RemPerson("cody-f70f", "Cody", "teal"), RemPerson("pax-9f00", "Pax", "amber"))
    private val home = RemHome("idle", "", "", 0, emptyList(), listOf(
        task("a", "rem", run("executing")), task("b", "rem", run("queued")), task("c", "cody-f70f", run("verifying")), task("d", "pax-9f00"),
    ), rems = rems)

    private fun shot(name: String) {
        val bitmap = compose.onNodeWithTag("remHeader").captureToImage().asAndroidBitmap()
        val app = InstrumentationRegistry.getInstrumentation().targetContext
        val file = File(app.getExternalFilesDir(null), "rem-header-$name.png")
        file.outputStream().use { bitmap.compress(Bitmap.CompressFormat.PNG, 100, it) }
        InstrumentationRegistry.getInstrumentation().uiAutomation.executeShellCommand("cp ${file.absolutePath} /data/local/tmp/raticode-rem-header-$name.png").close()
    }

    @Test fun workingRemsPulseWithTheirCountAndNoStatusWordsShow() {
        var selected by mutableStateOf<String?>(null)
        var dark by mutableStateOf(false)
        var opened = 0
        compose.setContent {
            RaticodeTheme(darkTheme = dark) {
                Surface(Modifier.width(400.dp), color = MaterialTheme.colorScheme.background) {
                    RemHeader(home, selected, { selected = it }, onOpenTasks = { opened += 1 }, tasksLabel = "4 tasks") {
                        IconButton(onClick = {}) { Icon(ThreadIcons.Search, "Search chat") }
                    }
                }
            }
        }
        // Each Rem's own running and queued tasks; idle Pax has no number and no ring.
        compose.onNodeWithTag("remCount-rem", useUnmergedTree = true).onChild().assertTextEquals("2")
        compose.onNodeWithTag("remCount-cody-f70f", useUnmergedTree = true).onChild().assertTextEquals("1")
        compose.onNodeWithTag("remCount-pax-9f00", useUnmergedTree = true).assertDoesNotExist()
        compose.onNodeWithTag("remPulse-rem", useUnmergedTree = true).assertExists()
        compose.onNodeWithTag("remPulse-cody-f70f", useUnmergedTree = true).assertExists()
        compose.onNodeWithTag("remPulse-pax-9f00", useUnmergedTree = true).assertDoesNotExist()
        // TalkBack hears the count in words; no status words show anywhere.
        compose.onNodeWithTag("remStrip-rem").assertContentDescriptionEquals("Rem, working on 2 things. Show only Rem's messages")
        compose.onNodeWithTag("remStrip-pax-9f00").assertContentDescriptionEquals("Pax. Show only Pax's messages")
        for (words in listOf("Working on", "needs you", "All caught up", "Here when you need me", "Not connected")) {
            compose.onAllNodesWithText(words, substring = true).assertCountEquals(0)
        }
        shot("light")
        dark = true
        compose.waitForIdle()
        shot("dark")
        // Tapping a picture still filters to that Rem; Tasks opens from its own button.
        compose.onNodeWithTag("remStrip-cody-f70f").performClick()
        compose.waitForIdle()
        assertEquals("cody-f70f", selected)
        assertTrue(compose.onNodeWithTag("remStrip-cody-f70f").fetchSemanticsNode().config[SemanticsProperties.Selected])
        compose.onNodeWithTag("remTasks").assertContentDescriptionEquals("Tasks").performClick()
        assertEquals(1, opened)
    }

    @Test fun withOnlyRemItsPictureShowsTheCountButFiltersNothing() {
        val alone = home.copy(rems = listOf(Rems.DEFAULT), tasks = home.tasks.filter { it.remId == "rem" })
        compose.setContent { RaticodeTheme { RemHeader(alone, null, {}) } }
        compose.onNodeWithTag("remCount-rem", useUnmergedTree = true).onChild().assertTextEquals("2")
        compose.onNodeWithTag("remStrip-rem").assertContentDescriptionEquals("Rem, working on 2 things").assertHasNoClickAction()
    }
}
