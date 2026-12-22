package dev.raticode.mobile

import android.content.ClipData
import android.content.ClipboardManager
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.material3.Surface
import androidx.compose.runtime.mutableStateOf
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.test.platform.app.InstrumentationRegistry
import dev.raticode.mobile.live.RemMemories
import dev.raticode.mobile.live.RemMemory
import dev.raticode.mobile.ui.RaticodeTheme
import dev.raticode.mobile.ui.RemMemoryContent
import dev.raticode.mobile.ui.RemMemoryPages
import kotlinx.coroutines.CompletableDeferred
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test

class RemMemoryPagingUiTest {
    @get:Rule val compose = createComposeRule()

    private val facts = listOf("Prefers dark mode", "Works in Eastern time", "Uses metric units", "Prefers HTML reports")
    private val saved = List(501) {
        RemMemory("id-$it", facts.getOrNull(it) ?: "Saved fact ${it + 1}", "2026-11-20T10:00:00Z", "", true, revision = 1)
    }
    private val first = mutableStateOf(RemMemories("on", saved.take(500), total = 501, nextCursor = "500"))
    private val last = RemMemories("on", saved.takeLast(1), total = 501)
    private lateinit var clipboard: ClipboardManager

    private fun show(page: suspend (String) -> RemMemories?) = compose.setContent {
        clipboard = checkNotNull(LocalContext.current.getSystemService(ClipboardManager::class.java))
        RaticodeTheme(darkTheme = true) {
            Surface {
                Column(Modifier.safeDrawingPadding()) {
                    RemMemoryPages(first.value, false, {}, page) { loaded, busy ->
                        RemMemoryContent(checkNotNull(loaded), busy, null, "") { _, _ -> error("Unexpected edit") }
                    }
                }
            }
        }
    }

    private fun copied() = compose.runOnIdle { clipboard.primaryClip?.getItemAt(0)?.text?.toString() }

    private fun screenshot(file: String) {
        // Android's clipboard preview can outlive the test that copied the text.
        if (InstrumentationRegistry.getArguments().getString("screenshots") != "true") return
        Thread.sleep(7_000)
        Screenshots.take(file)
    }

    @Test fun loadMoreReachesAll501MemoriesExactlyOnce() {
        val requests = mutableListOf<String>()
        show { requests.add(it); last }
        compose.onNodeWithText("500 of 501 loaded").assertIsDisplayed()
        screenshot("rem-memory-load-more.png")
        compose.onNodeWithText("Load more").performClick()
        compose.onNodeWithText("501 saved").assertIsDisplayed()
        compose.onNodeWithText("Load more").assertDoesNotExist()
        compose.onNodeWithTag("remMemories").performScrollToIndex(502)
        compose.onNodeWithText("Saved fact 501").assertIsDisplayed()
        Screenshots.take("rem-memory-complete.png")
        compose.onNodeWithText("Copy all").performClick()
        assertEquals(saved.map { "- ${it.text}" }, copied()?.lines())
        assertEquals(listOf("500"), requests)
    }

    private fun showThreePages(requests: MutableList<String>, finalPage: () -> RemMemories?) {
        first.value = first.value.copy(memories = saved.take(250), nextCursor = "250")
        show { cursor ->
            requests.add(cursor)
            when (cursor) {
                "250" -> first.value.copy(memories = saved.subList(250, 500), nextCursor = "500")
                "500" -> finalPage()
                else -> error("Unexpected cursor")
            }
        }
    }

    @Test fun copyAllLoadsEveryRemainingPageInOneTap() {
        val requests = mutableListOf<String>()
        showThreePages(requests) { last }
        compose.onNodeWithText("Copy all").performClick()
        compose.onNodeWithText("501 saved").assertIsDisplayed()
        assertEquals(saved.map { "- ${it.text}" }, copied()?.lines())
        assertEquals(listOf("250", "500"), requests)
    }

    @Test fun failedCopyLeavesClipboardAloneAndRetryCopiesEveryPage() {
        val requests = mutableListOf<String>()
        var fail = true
        showThreePages(requests) { if (fail) null else last }
        compose.runOnIdle { clipboard.setPrimaryClip(ClipData.newPlainText("Before", "Original text")) }
        compose.onNodeWithText("Copy all").performClick()
        compose.onNodeWithText("Nothing was copied", substring = true).assertIsDisplayed()
        assertEquals("Original text", copied())
        compose.onNodeWithText("500 of 501 loaded").assertIsDisplayed()
        screenshot("rem-memory-copy-failed.png")
        compose.runOnIdle { fail = false }
        compose.onNodeWithText("Copy all").performClick()
        compose.onNodeWithText("501 saved").assertIsDisplayed()
        compose.onNodeWithText("Nothing was copied", substring = true).assertDoesNotExist()
        assertEquals(saved.map { "- ${it.text}" }, copied()?.lines())
        assertEquals(listOf("250", "500", "500"), requests)
    }

    @Test fun refreshDuringCopyDiscardsTheLateReply() {
        val answer = CompletableDeferred<RemMemories>()
        show { answer.await() }
        compose.runOnIdle { clipboard.setPrimaryClip(ClipData.newPlainText("Before", "Original text")) }
        compose.onNodeWithText("Copy all").performClick()
        compose.onNodeWithText("Loading…").assertIsNotEnabled()
        compose.onNodeWithText("Copy all").assertIsNotEnabled()
        compose.runOnIdle { first.value = first.value.copy(nextCursor = "changed") }
        compose.waitForIdle()
        answer.complete(last)
        compose.onNodeWithText("Nothing was copied", substring = true).assertIsDisplayed()
        compose.onNodeWithText("500 of 501 loaded").assertIsDisplayed()
        assertEquals("Original text", copied())
    }

    @Test fun legacyLimitIsUncertainButSmallListsStillCopy() {
        first.value = RemMemories("on", saved.take(500))
        show { error("Older computer cannot page") }
        compose.onNodeWithText("500 loaded").assertIsDisplayed()
        compose.onNodeWithText("There may be more memories", substring = true).assertIsDisplayed()
        compose.onNodeWithText("Copy all").assertIsNotEnabled()
        compose.onNodeWithText("Load more").assertDoesNotExist()
        screenshot("rem-memory-older-computer.png")
        compose.runOnIdle { first.value = RemMemories("on", saved.take(2)) }
        compose.onNodeWithText("2 saved").assertIsDisplayed()
        compose.onNodeWithText("Copy all").performClick()
        assertEquals(saved.take(2).map { "- ${it.text}" }, copied()?.lines())
    }
}
