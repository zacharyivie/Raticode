package dev.raticode.mobile

import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.material3.Surface
import androidx.compose.ui.Modifier
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.unit.dp
import dev.raticode.mobile.live.ApprovalNext
import dev.raticode.mobile.live.LiveClient
import dev.raticode.mobile.ui.ApprovalCard
import dev.raticode.mobile.ui.RaticodeTheme
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test

/** The Approvals card shows, under each answer, what that answer runs next. */
class ApprovalNextUiTest {
    @get:Rule val compose = createComposeRule()

    private fun approval(id: String, title: String, next: List<ApprovalNext>, options: List<String> = emptyList()) =
        LiveClient.Approval(id, "a".repeat(64), "workflow", title, "Publish these release notes?", "now", false, options, "none", next)

    @Test fun eachAnswerShowsItsThenLine() {
        val answers = mutableListOf<Pair<Boolean, String?>>()
        val guarded = approval("1", "Workflow release-notes", listOf(
            ApprovalNext("approve", null, listOf("act"), emptyList()), ApprovalNext("reject", null, listOf("record"), emptyList())))
        val unguarded = approval("2", "Workflow publish", listOf(
            ApprovalNext("approve", null, listOf("publish"), listOf("notify")), ApprovalNext("reject", null, listOf("publish"), emptyList()),
            ApprovalNext("timeout", null, emptyList(), emptyList())))
        val options = approval("3", "Workflow channel", listOf(
            ApprovalNext("option", "Stable", listOf("ship"), emptyList()), ApprovalNext("option", "Hold back", emptyList(), emptyList())),
            options = listOf("Stable", "Hold back"))
        val older = approval("4", "Workflow from an older desktop", emptyList())
        compose.setContent {
            RaticodeTheme(darkTheme = true) {
                Surface(Modifier.fillMaxSize()) {
                    Column(Modifier.safeDrawingPadding().padding(16.dp), verticalArrangement = Arrangement.spacedBy(16.dp)) {
                        listOf(guarded, unguarded, options, older).forEach { approval ->
                            ApprovalCard(approval, enabled = true) { approve, choice -> answers += approve to choice }
                        }
                    }
                }
            }
        }
        compose.onNodeWithText("Then: act").assertIsDisplayed()
        compose.onNodeWithText("Then: record").assertIsDisplayed()
        compose.onNodeWithText("Then: publish, notify (may run)").assertIsDisplayed()
        compose.onNodeWithText("Then: publish").assertIsDisplayed()
        compose.onNodeWithText("If time runs out: the run ends").assertIsDisplayed()
        compose.onNodeWithText("Then: ship").assertIsDisplayed()
        compose.onNodeWithText("Then: the run ends").assertIsDisplayed()
        // Seven lines in all; the older desktop's card has none.
        compose.onAllNodesWithTag("approvalNext").assertCountEquals(7)
        Screenshots.take("raticode-approval-next.png")
        compose.onAllNodesWithText("Reject")[1].performClick()
        assertEquals(listOf(false to null), answers)
    }
}
