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
    fun unreadThreadsYouStartedOrRepliedInListInForYouAndComeBackThereAfterRead() {
        // The desktop's for_you; an older desktop sends none, and its unread threads stay in Unread.
        val listed = RemConversations.parse(JSONArray().put(JSONObject().put("id", "mine").put("title", "Fix the login").put("unread", true)
            .put("for_you", true)).put(JSONObject().put("id", "rems").put("title", "Audit").put("unread", true))
            .put(JSONObject().put("id", "pin").put("title", "Plan").put("unread", true).put("for_you", true).put("pinned", true))
            .put(JSONObject().put("id", "old").put("title", "Old")))!!
        assertEquals(listOf(true, false, true, false), listed.map { it.forYou })
        val groups = RemConversations.groups(listed)
        assertEquals(listOf(listOf("pin"), listOf("mine"), listOf("rems"), listOf("old")),
            listOf(groups.pinned, groups.forYou, groups.unread, groups.read).map { list -> list.map { it.id } })
        // Read, it goes to Read, not Unread.
        val read = RemConversations.groups(listed.map { if (it.id == "mine") it.copy(unread = false, forYou = false) else it })
        assertEquals(listOf(emptyList(), listOf("rems"), listOf("mine", "old")), listOf(read.forYou, read.unread, read.read).map { list -> list.map { it.id } })
        // Active again: unread and yours, so For you.
        val again = RemConversations.groups(listed.map { if (it.id == "old") it.copy(unread = true, forYou = true) else it })
        assertEquals(listOf("mine", "old"), again.forYou.map { it.id })
        assertEquals(listOf("rems"), again.unread.map { it.id })
    }

    @Test
    fun eachSectionsHeaderClosesAndOpensIt() {
        var collapsed = RemConversations.toggle(emptySet(), "for-you")
        collapsed = RemConversations.toggle(collapsed, "read")
        assertEquals(setOf("for-you", "read"), collapsed)
        assertEquals(setOf("read"), RemConversations.toggle(collapsed, "for-you"))
        // Not one of the sections: nothing changes.
        assertEquals(collapsed, RemConversations.toggle(collapsed, "archived"))
        assertEquals(listOf("pinned", "for-you", "unread", "read"), RemConversations.SECTIONS)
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
    fun aChangeIsAnActionThePhoneSends() {
        // Opening an unread thread marks it read; missing from the actions, that tap closed the app.
        assertTrue(RemConversations.CHANGE in DesktopViews.ACTIONS)
        assertEquals("rem.home", DesktopViews.key(RemConversations.CHANGE, RemConversations.change("u1", read = true)))
    }

    @Test
    fun backFromAThreadGoesToTheListThenTheChat() {
        val open = RemNav(conversations = true, conversationId = "u1")
        assertFalse(open.chatShown)
        assertEquals(RemNav(conversations = true), open.back())
        assertTrue(open.back().back().chatShown)
    }

    @Test
    fun readingAThreadsRepliesMarksItReadOncePerNewMessageAndMarkAsUnreadSticks() {
        val seen = HashMap<String, String>()
        val shown = setOf("a")
        fun thread(replies: Int, unread: Boolean, id: String = "a") = RemConversationThread(id, "A", unread = unread, replies = replies, updatedAt = "t$replies")
        // In the background, or with its replies off screen, nothing is marked.
        assertEquals(emptyList<String>(), RemConversations.readInChat(listOf(thread(2, true)), shown, seen, looking = false))
        assertEquals(emptyList<String>(), RemConversations.readInChat(listOf(thread(2, true, id = "b")), shown, seen, looking = true))
        // Looking at its open replies marks it read, once for that message.
        assertEquals(listOf("a"), RemConversations.readInChat(listOf(thread(2, true)), shown, seen, looking = true))
        assertEquals(emptyList<String>(), RemConversations.readInChat(listOf(thread(2, true)), shown, seen, looking = true))
        // Read with three replies, then marked unread: it stays unread until a new message.
        assertEquals(emptyList<String>(), RemConversations.readInChat(listOf(thread(3, false)), shown, seen, looking = true))
        assertEquals(emptyList<String>(), RemConversations.readInChat(listOf(thread(3, true)), shown, seen, looking = true))
        assertEquals(listOf("a"), RemConversations.readInChat(listOf(thread(4, true)), shown, seen, looking = true))
    }

    @Test
    fun theMenusConversationsEntryCountsUnreadThreadsAndTheChatKnowsWhichAreUnread() {
        val threads = listOf(RemConversationThread("a", "A", unread = true), RemConversationThread("b", "B", unread = true),
            RemConversationThread("c", "C"))
        assertEquals("2 unread", RemConversations.unreadDetail(threads))
        assertEquals("1 unread", RemConversations.unreadDetail(threads.drop(1)))
        assertEquals("", RemConversations.unreadDetail(threads.drop(2)))
        assertEquals("", RemConversations.unreadDetail(null))
        assertTrue(RemConversations.unread(threads, "a"))
        assertFalse(RemConversations.unread(threads, "c"))
        assertFalse(RemConversations.unread(threads, "z"))
        assertFalse(RemConversations.unread(null, "a"))
    }

    @Test
    fun mineListsEveryThreadYouStartedOrRepliedInReadOrNotInTheUsualSections() {
        val listed = RemConversations.parse(JSONArray()
            .put(JSONObject().put("id", "for-you").put("unread", true).put("for_you", true).put("involved", true))
            .put(JSONObject().put("id", "rems-unread").put("unread", true).put("involved", false))
            .put(JSONObject().put("id", "mine-read").put("involved", true))
            .put(JSONObject().put("id", "rems-read").put("involved", false))
            .put(JSONObject().put("id", "mine-pinned").put("pinned", true).put("involved", true))
            .put(JSONObject().put("id", "older").put("started_by", "user")))!!
        assertEquals(listOf(true, false, true, false, true, null), listed.map { it.involved })
        assertEquals(listed, RemConversations.filter(listed))
        val mine = RemConversations.groups(RemConversations.filter(listed, mine = true))
        assertEquals(listOf("mine-pinned"), mine.pinned.map { it.id })
        assertEquals(listOf("for-you"), mine.forYou.map { it.id })
        assertEquals(emptyList<String>(), mine.unread.map { it.id })
        assertEquals(listOf("mine-read", "older"), mine.read.map { it.id })
        // An older desktop sends no involved: For you and the threads you started count, as on the desktop.
        assertTrue(RemConversations.mine(RemConversationThread("a", "A", unread = true, forYou = true)))
        assertTrue(RemConversations.mine(RemConversationThread("b", "B", startedBy = "user")))
        assertFalse(RemConversations.mine(RemConversationThread("c", "C", startedBy = "rem", unread = true)))
        assertFalse(RemConversations.mine(RemConversationThread("d", "D", startedBy = "user", involved = false)))
    }

    @Test
    fun theRemPickedInTheChatNarrowsTheListToItsThreadsAndMineNarrowsThemFurther() {
        val threads = listOf(
            RemConversationThread("cody-started", "A", startedBy = "cody", rems = listOf("cody"), involved = false),
            RemConversationThread("cody-replied", "B", startedBy = "user", rems = listOf("rem", "cody"), involved = true),
            RemConversationThread("rem-only", "C", startedBy = "user", rems = listOf("rem"), involved = true),
            RemConversationThread("old", "D"))
        assertEquals(listOf("cody-started", "cody-replied"), RemConversations.filter(threads, remId = "cody").map { it.id })
        assertEquals(listOf("cody-replied"), RemConversations.filter(threads, mine = true, remId = "cody").map { it.id })
        assertEquals(listOf("cody-replied", "rem-only"), RemConversations.filter(threads, remId = "rem").map { it.id })
        assertFalse(RemConversations.hasRem(RemConversationThread("x", "X"), "cody"))
    }
}
