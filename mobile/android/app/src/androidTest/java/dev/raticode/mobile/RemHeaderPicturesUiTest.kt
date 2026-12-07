package dev.raticode.mobile

import android.graphics.Bitmap
import androidx.compose.foundation.layout.width
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.asAndroidBitmap
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.unit.Density
import androidx.compose.ui.unit.dp
import androidx.test.platform.app.InstrumentationRegistry
import dev.raticode.mobile.live.RemConversationThread
import dev.raticode.mobile.live.RemHome
import dev.raticode.mobile.live.RemPerson
import dev.raticode.mobile.live.RemRun
import dev.raticode.mobile.live.RemSchedule
import dev.raticode.mobile.live.RemTask
import dev.raticode.mobile.live.Rems
import dev.raticode.mobile.ui.RaticodeTheme
import dev.raticode.mobile.ui.RemHeader
import dev.raticode.mobile.ui.RemHeaderItem
import dev.raticode.mobile.ui.conversationsMenuItem
import dev.raticode.mobile.ui.ThreadIcons
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import java.io.File

/**
 * The top of the Rem tab, as the desktop's chat header: every Rem's picture, the working ones pulsing in their own colour
 * with a count over them, no status words, and everything else (Tasks, search, Decisions…) in one More options menu, so the
 * pictures swipe sideways when they don't fit and never sit under a button.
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

    private val app get() = InstrumentationRegistry.getInstrumentation().targetContext

    /** Saves [bitmap] as evidence where `adb pull` reaches it. */
    private fun save(name: String, bitmap: Bitmap) {
        val file = File(app.getExternalFilesDir(null), "rem-header-$name.png")
        file.outputStream().use { bitmap.compress(Bitmap.CompressFormat.PNG, 100, it) }
        InstrumentationRegistry.getInstrumentation().uiAutomation.executeShellCommand("cp ${file.absolutePath} /data/local/tmp/raticode-rem-header-$name.png").close()
    }

    private fun shot(name: String) = save(name, compose.onNodeWithTag("remHeader").captureToImage().asAndroidBitmap())

    /** The whole screen, with the open menu's popup, which a node's capture leaves out. */
    private fun screen(name: String) {
        compose.waitForIdle()
        InstrumentationRegistry.getInstrumentation().uiAutomation.takeScreenshot()?.let { save(name, it) }
    }

    @Test fun workingRemsPulseWithTheirCountAndNoStatusWordsShow() {
        var selected by mutableStateOf<String?>(null)
        var dark by mutableStateOf(false)
        var opened = 0
        var searched = 0
        compose.setContent {
            RaticodeTheme(darkTheme = dark) {
                Surface(Modifier.width(400.dp), color = MaterialTheme.colorScheme.background) {
                    RemHeader(home, selected, { selected = it }, listOf(
                        RemHeaderItem("Tasks", ThreadIcons.Log, "remTasks", detail = "4 tasks") { opened += 1 },
                        RemHeaderItem("Search chat", ThreadIcons.Search, "remSearch") { searched += 1 },
                    ))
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
        // Only the pictures and one More options button: Tasks and search wait in its menu.
        compose.onNodeWithTag("remTasks").assertDoesNotExist()
        compose.onNodeWithTag("remSearch").assertDoesNotExist()
        shot("light")
        dark = true
        compose.waitForIdle()
        shot("dark")
        // Tapping a picture still filters to that Rem.
        compose.onNodeWithTag("remStrip-cody-f70f").performClick()
        compose.waitForIdle()
        assertEquals("cody-f70f", selected)
        assertTrue(compose.onNodeWithTag("remStrip-cody-f70f").fetchSemanticsNode().config[SemanticsProperties.Selected])
        // The menu holds the same actions; Tasks says how many there are, and choosing one closes the menu.
        compose.onNodeWithTag("remMenu").assertContentDescriptionEquals("More options").performClick()
        compose.onNodeWithTag("remTasks").assertTextEquals("Tasks").assert(SemanticsMatcher.expectValue(SemanticsProperties.StateDescription, "4 tasks"))
        compose.onNodeWithTag("remSearch").assertTextEquals("Search chat")
        screen("menu")
        compose.onNodeWithTag("remTasks").performClick()
        compose.waitForIdle()
        assertEquals(1, opened)
        compose.onNodeWithTag("remSearch").assertDoesNotExist()
        compose.onNodeWithTag("remMenu").performClick()
        compose.onNodeWithTag("remSearch").performClick()
        assertEquals(1, searched)
    }

    @Test fun decisionsWaitingShowOnTheMenuButtonAndItsEntry() {
        var decided = 0
        compose.setContent {
            RaticodeTheme {
                RemHeader(home, null, {}, listOf(RemHeaderItem("Decisions", ThreadIcons.Scale, "remDecisions", waiting = 3) { decided += 1 }))
            }
        }
        compose.onNodeWithTag("remMenu").assertContentDescriptionEquals("More options, 3 waiting for you").performClick()
        compose.onNodeWithTag("remDecisions").assert(SemanticsMatcher.expectValue(SemanticsProperties.StateDescription, "3 waiting for you"))
            .performClick()
        assertEquals(1, decided)
    }

    @Test fun conversationsCountsUnreadThreadsBesideItsEntryWithoutAWaitingBadge() {
        var threads by mutableStateOf(listOf(RemConversationThread("a", "A", unread = true), RemConversationThread("b", "B", unread = true),
            RemConversationThread("c", "C")))
        var opened = 0
        compose.setContent {
            RaticodeTheme {
                RemHeader(home, null, {}, listOfNotNull(conversationsMenuItem(threads) { opened += 1 }))
            }
        }
        // Unread threads are news, not something waiting for you: no badge on the button, a count beside the entry.
        compose.onNodeWithTag("remMenu").assertContentDescriptionEquals("More options").performClick()
        compose.onNodeWithTag("remConversationsButton").assertTextEquals("Conversations")
            .assert(SemanticsMatcher.expectValue(SemanticsProperties.StateDescription, "2 unread"))
        // The count beside the entry is drawn for the eye only (TalkBack hears the state above), so it has no text node:
        // the entry shows its label and, beside it, the count.
        compose.onNodeWithTag("remConversationsButton", useUnmergedTree = true).onChildren().assertCountEquals(2)
        compose.onNodeWithTag("remConversationsButton", useUnmergedTree = true).onChildAt(1).assertIsDisplayed()
        screen("conversations-unread")
        compose.onNodeWithTag("remConversationsButton").performClick()
        assertEquals(1, opened)
        // With none unread, the entry has no count.
        threads = threads.map { it.copy(unread = false) }
        compose.onNodeWithTag("remMenu").performClick()
        compose.onNodeWithTag("remConversationsButton").assert(SemanticsMatcher.keyNotDefined(SemanticsProperties.StateDescription))
        compose.onNodeWithTag("remConversationsButton", useUnmergedTree = true).onChildren().assertCountEquals(1)
    }

    @Test fun everyRemShowsItsOwnPicture() {
        val all = Rems.HUES.keys.mapIndexed { index, picture -> if (picture == "rem") Rems.DEFAULT else RemPerson("r$index", "Rem $index", picture) }
        compose.setContent { RaticodeTheme { Surface { RemHeader(home.copy(rems = all, tasks = emptyList()), null, {}) } } }
        shot("pictures")
        // Rem's own face, not a stand-in icon, for the default Rem and every added one, in each picture's colour.
        for (person in all) {
            compose.onNodeWithTag("remStrip-${person.id}").performScrollTo()
            compose.onNode(hasTestTag("remPicture-${person.picture}") and hasAnyAncestor(hasTestTag("remStrip-${person.id}")),
                useUnmergedTree = true).assertIsDisplayed()
        }
    }

    @Test fun manyRemsSwipeSidewaysWithNothingOverlappingAtANarrowWidthAndLargeFont() {
        val many = listOf(Rems.DEFAULT) + listOf("Cody", "Pax", "Juniper", "Marlowe", "Quill", "Sable", "Tamsin", "Wren", "Ozzie")
            .mapIndexed { index, name -> RemPerson("rem-$index", name, Rems.HUES.keys.filter { it != "rem" }[index % 8]) }
        compose.setContent {
            val density = LocalDensity.current
            // A small phone with the system font at its largest.
            CompositionLocalProvider(LocalDensity provides Density(density.density, fontScale = 2f)) {
                RaticodeTheme {
                    Surface(Modifier.width(320.dp)) {
                        RemHeader(home.copy(rems = many), null, {}, listOf(RemHeaderItem("Tasks", ThreadIcons.Log, "remTasks") {}))
                    }
                }
            }
        }
        val header = compose.onNodeWithTag("remHeader").fetchSemanticsNode().boundsInRoot
        val strip = compose.onNodeWithTag("remStrip").fetchSemanticsNode().boundsInRoot
        val menu = compose.onNodeWithTag("remMenu").fetchSemanticsNode().boundsInRoot
        val facts = "header=$header strip=$strip menu=$menu"
        // The menu button sits beside the pictures, inside the header, never over them.
        assertTrue("Pictures run under More options. $facts", strip.right <= menu.left + 1)
        assertTrue("More options runs off the header. $facts", menu.right <= header.right + 1 && menu.top >= header.top - 1 && menu.bottom <= header.bottom + 1)
        // Every picture and name stays inside the scroller's window: none is drawn past it under the menu.
        for (person in many) {
            val item = compose.onNodeWithTag("remStrip-${person.id}").fetchSemanticsNode().boundsInRoot
            assertTrue("${person.name} spills out of the row. $facts item=$item", item.width == 0f || (item.left >= strip.left - 1 && item.right <= strip.right + 1))
        }
        compose.onNodeWithTag("remStrip-rem").assertIsDisplayed()
        compose.onNodeWithTag("remStrip-rem-8").assertIsNotDisplayed()
        shot("narrow-start")
        // A swipe brings the last Rems into view.
        repeat(3) { compose.onNodeWithTag("remStrip").performTouchInput { swipeLeft() } }
        compose.waitForIdle()
        compose.onNodeWithTag("remStrip-rem-8").assertIsDisplayed()
        compose.onNodeWithTag("remStrip-rem").assertIsNotDisplayed()
        shot("narrow-swiped")
        // Swiping back returns to the first.
        repeat(3) { compose.onNodeWithTag("remStrip").performTouchInput { swipeRight() } }
        compose.waitForIdle()
        compose.onNodeWithTag("remStrip-rem").assertIsDisplayed()
    }

    @Test fun withOnlyRemItsPictureShowsTheCountButFiltersNothing() {
        val alone = home.copy(rems = listOf(Rems.DEFAULT), tasks = home.tasks.filter { it.remId == "rem" })
        compose.setContent { RaticodeTheme { RemHeader(alone, null, {}) } }
        compose.onNodeWithTag("remCount-rem", useUnmergedTree = true).onChild().assertTextEquals("2")
        compose.onNodeWithTag("remStrip-rem").assertContentDescriptionEquals("Rem, working on 2 things").assertHasNoClickAction()
        compose.onNodeWithTag("remMenu").assertDoesNotExist()
    }
}
