package dev.raticode.mobile

import androidx.compose.material3.Surface
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createComposeRule
import dev.raticode.mobile.live.DesktopViews
import dev.raticode.mobile.live.Posts
import dev.raticode.mobile.live.PostsView
import dev.raticode.mobile.ui.PostsContent
import dev.raticode.mobile.ui.RaticodeTheme
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test

/**
 * The phone's Posts list: Approve, Post now and the Publishing switch each ask once more before anything goes, and the
 * confirm button sends exactly one posts.decide carrying the hash of the version the phone showed. The list is the
 * desktop's own answer, posts-list.json, which the unit tests read too.
 */
class PostsDecisionUiTest {
    @get:Rule val compose = createComposeRule()

    /** What the list handed to send. */
    private data class Sent(val op: String, val params: JSONObject)

    private val review = "post-15c3d7864c3d"
    private val reviewHash = "d3e995609e928d9a4a42ee86c70b2cd1626b48f30b5bdab08a5ce29fea8abe11"

    /** posts-list.json as the desktop answered it, with [change] applied to the parsed JSON first. */
    private fun view(change: JSONObject.() -> Unit = {}): PostsView {
        val json = JSONObject(javaClass.getResource("/posts-list.json")!!.readText()).apply(change)
        return DesktopViews.parse(Posts.LIST, json) as PostsView
    }

    private fun JSONObject.reviewPost(): JSONObject = getJSONArray("posts").getJSONObject(0).also { assertEquals(review, it.getString("id")) }

    private fun show(view: PostsView, sent: MutableList<Sent>) = compose.setContent {
        RaticodeTheme(darkTheme = true) { Surface { PostsContent(view, busy = false) { op, params -> sent += Sent(op, params) } } }
    }

    private fun scrollTo(tag: String) = compose.onNodeWithTag("postsList").performScrollToNode(hasTestTag(tag))

    // Approve -----------------------------------------------------------------------------------------------------------

    @Test fun approveOpensTheDialogAndSendsNothing() {
        val sent = mutableListOf<Sent>()
        show(view(), sent)
        compose.onNodeWithTag("postDecision").assertDoesNotExist()
        scrollTo("approve-$review")
        compose.onNodeWithTag("approve-$review").assertTextContains("Approve").performClick()
        compose.onNodeWithTag("postDecision").assertIsDisplayed()
        compose.onNodeWithText("Approve “Raticode 0.6 is out”?").assertIsDisplayed()
        compose.waitForIdle()
        assertTrue(sent.isEmpty())
    }

    @Test fun backingOutOfApproveSendsNothing() {
        val sent = mutableListOf<Sent>()
        show(view(), sent)
        scrollTo("approve-$review")
        compose.onNodeWithTag("approve-$review").performClick()
        compose.onNodeWithText("Back").performClick()
        compose.waitForIdle()
        compose.onNodeWithTag("postDecision").assertDoesNotExist()
        assertTrue(sent.isEmpty())
    }

    @Test fun confirmingApproveSendsOneDecisionWithThePostsContentHash() {
        val sent = mutableListOf<Sent>()
        show(view(), sent)
        scrollTo("approve-$review")
        compose.onNodeWithTag("approve-$review").performClick()
        // Every part of this post is on the phone, so the dialog doesn't warn about unseen parts.
        compose.onNodeWithText("Part of this post isn't shown on the phone", substring = true).assertDoesNotExist()
        compose.onNodeWithTag("postDecisionConfirm").assertTextContains("Approve").performClick()
        compose.waitForIdle()
        assertEquals(1, sent.size)
        val (op, params) = sent.single()
        assertEquals(Posts.DECIDE, op)
        assertEquals("approve", params.getString("decision"))
        assertEquals(review, params.getString("post_id"))
        assertEquals(reviewHash, params.getString("content_hash"))
        assertFalse(params.has("unseen_confirmed"))
        compose.onNodeWithTag("postDecision").assertDoesNotExist()
    }

    @Test fun aPostWithUnseenPartsWarnsAndItsApproveSaysTheUserChecked() {
        val sent = mutableListOf<Sent>()
        show(view { reviewPost().put("unseen", true) }, sent)
        scrollTo("approve-$review")
        compose.onNodeWithTag("approve-$review").performClick()
        compose.onNodeWithText("Part of this post isn't shown on the phone", substring = true).assertIsDisplayed()
        assertTrue(sent.isEmpty())
        compose.onNodeWithTag("postDecisionConfirm").performClick()
        compose.waitForIdle()
        val params = sent.single().params
        assertEquals("approve", params.getString("decision"))
        assertEquals(reviewHash, params.getString("content_hash"))
        assertTrue(params.getBoolean("unseen_confirmed"))
    }

    // Post now ----------------------------------------------------------------------------------------------------------

    @Test fun postNowShowsForAScheduledPostAndSendsApproveNowAfterConfirm() {
        val sent = mutableListOf<Sent>()
        show(view(), sent)
        scrollTo("approveNow-$review")
        compose.onNodeWithTag("approveNow-$review").assertTextContains("Post now").performClick()
        compose.onNodeWithText("Post “Raticode 0.6 is out” now?").assertIsDisplayed()
        assertTrue(sent.isEmpty())
        compose.onNodeWithTag("postDecisionConfirm").assertTextContains("Post now").performClick()
        compose.waitForIdle()
        val (op, params) = sent.single()
        assertEquals(Posts.DECIDE, op)
        assertEquals("approve_now", params.getString("decision"))
        assertEquals(reviewHash, params.getString("content_hash"))
    }

    @Test fun postNowIsHiddenForAPostWithNoPlannedTime() {
        val sent = mutableListOf<Sent>()
        // The desktop still lists approve_now; without a planned time, Approve already posts at once.
        show(view { reviewPost().put("scheduled_at", JSONObject.NULL) }, sent)
        scrollTo("approve-$review")
        compose.onNodeWithTag("approve-$review").assertTextContains("Approve and post")
        compose.onNodeWithTag("approveNow-$review").assertDoesNotExist()
        compose.onNodeWithText("Post now").assertDoesNotExist()
        assertTrue(sent.isEmpty())
    }

    // Publishing --------------------------------------------------------------------------------------------------------

    @Test fun switchingPublishingOffPausesAtOnce() {
        val sent = mutableListOf<Sent>()
        show(view(), sent)
        compose.onNodeWithTag("postsPublishing").assertIsOn().performClick()
        compose.waitForIdle()
        compose.onNodeWithTag("postsResume").assertDoesNotExist()
        val (op, params) = sent.single()
        assertEquals(Posts.DECIDE, op)
        assertEquals("pause", params.getString("decision"))
    }

    @Test fun switchingPublishingOnResumesOnlyAfterResumeAndKeepPausedSendsNothing() {
        val sent = mutableListOf<Sent>()
        show(view { put("paused", true) }, sent)
        compose.onNodeWithTag("postsPublishing").assertIsOff().performClick()
        compose.onNodeWithTag("postsResume").assertIsDisplayed()
        compose.waitForIdle()
        assertTrue(sent.isEmpty())

        compose.onNodeWithText("Keep paused").performClick()
        compose.waitForIdle()
        compose.onNodeWithTag("postsResume").assertDoesNotExist()
        assertTrue(sent.isEmpty())

        compose.onNodeWithTag("postsPublishing").performClick()
        compose.onNodeWithText("Resume").performClick()
        compose.waitForIdle()
        compose.onNodeWithTag("postsResume").assertDoesNotExist()
        val (op, params) = sent.single()
        assertEquals(Posts.DECIDE, op)
        assertEquals("resume", params.getString("decision"))
    }
}
