package dev.raticode.mobile.live

import dev.raticode.mobile.ui.RemNav
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** The Conversations screen lists the desktop's conversation threads as its Conversations pane does. */
class RemConversationsTest {
    private fun message(id: String, root: String = "", replies: RemReplies? = null) =
        RemMessage(id, "rem", id, "2026-12-04T10:00:00Z", null, "", replyRoot = root, replies = replies)

    @Test
    fun parsesTheDesktopsListAndNoneFromAnOlderDesktop() {
        val listed = RemConversations.parse(JSONArray().put(JSONObject().put("id", "u1").put("title", "Fix the login").put("unread", true)
            .put("running", true).put("replies", 2).put("updated_at", "2026-12-04T10:00:00Z")).put(JSONObject().put("title", "no id")))!!
        assertEquals(listOf(RemConversationThread("u1", "Fix the login", unread = true, running = true, replies = 2,
            updatedAt = "2026-12-04T10:00:00Z")), listed)
        assertNull(RemConversations.parse(null))
    }

    @Test
    fun namesWhoStartedAThreadAndStacksEveryRemInItWithMorePastThree() {
        val listed = RemConversations.parse(JSONArray().put(JSONObject().put("id", "u1").put("title", "Fix the login")
            .put("started_by", "user").put("rems", JSONArray().put("rem").put("cody").put("ada").put("max").put(""))))!!
        assertEquals(listOf("rem", "cody", "ada", "max"), listed.single().rems)
        val rems = listOf(Rems.DEFAULT, RemPerson("cody", "Cody", "teal"), RemPerson("ada", "Ada", "rose"), RemPerson("max", "Max", "amber"))
        val crowd = RemConversations.people(listed.single(), rems)
        assertEquals("You" to null, crowd.starter)
        assertEquals(listOf("rem", "cody"), crowd.pictures.map { it.id })
        assertEquals(2, crowd.more)
        assertEquals(listOf("Rem", "Cody", "Ada", "Max"), crowd.names)
        // Three fit; Cody started this one.
        val few = RemConversations.people(RemConversationThread("s", "S", startedBy = "cody", rems = listOf("cody", "rem", "ada")), rems)
        assertEquals("Cody", few.starter?.first)
        assertEquals(listOf("cody", "rem", "ada"), few.pictures.map { it.id })
        assertEquals(0, few.more)
        // A removed Rem keeps its name; an unknown one shows as Rem, once. An older desktop names nobody.
        val former = mapOf("gone" to RemPerson("gone", "Old Rem", "slate", removed = true))
        val old = RemConversations.people(RemConversationThread("o", "O", startedBy = "gone", rems = listOf("gone", "nobody", "rem")), rems, former)
        assertEquals(listOf("Old Rem", "Rem"), old.names)
        assertEquals(RemConversations.People(null, emptyList(), 0, emptyList()), RemConversations.people(RemConversationThread("x", "X"), rems))
    }

    @Test
    fun groupsPinnedThenUnreadThenReadKeepingNewestFirst() {
        val groups = RemConversations.groups(listOf(RemConversationThread("a", "A", unread = true), RemConversationThread("b", "B", pinned = true, unread = true),
            RemConversationThread("c", "C"), RemConversationThread("d", "D", unread = true)))
        assertEquals(listOf("b"), groups.pinned.map { it.id })
        assertEquals(listOf("a", "d"), groups.unread.map { it.id })
        assertEquals(listOf("c"), groups.read.map { it.id })
    }

    @Test
    fun aThreadsMessagesAreItsRootThenItsRepliesInTheDesktopsOrder() {
        val root = message("r", replies = RemReplies(2, listOf("x2", "x1")))
        val loaded = listOf(message("x1", "r"), message("other"), root, message("x2", "r"))
        assertEquals(listOf("r", "x2", "x1"), RemConversations.messages("r", loaded).map { it.id })
        assertTrue(RemConversations.messages("r", loaded - root).isEmpty())
    }

    @Test
    fun changesNameTheThreadByItsFirstMessage() {
        val change = RemConversations.change("u1", pinned = true, title = "  Login bug ")
        assertEquals("u1", change.getString("root_id"))
        assertTrue(change.getBoolean("pinned"))
        assertEquals("Login bug", change.getString("title"))
        assertFalse(change.has("read"))
    }

    @Test
    fun backFromAThreadGoesToTheListThenTheChat() {
        val open = RemNav(conversations = true, conversationId = "u1")
        assertFalse(open.chatShown)
        assertEquals(RemNav(conversations = true), open.back())
        assertTrue(open.back().back().chatShown)
    }
}
