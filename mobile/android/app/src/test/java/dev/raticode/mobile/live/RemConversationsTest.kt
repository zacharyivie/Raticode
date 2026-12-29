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

    @Test fun historyClearDropsPagesEvenWithReusedIdsAndConversationTicketsSurviveParsing() {
        val old = DesktopViews.parse("rem.home", JSONObject().put("conversation_id", "first")
            .put("messages", JSONArray().put(JSONObject().put("id", "same"))).put("earlier", 1)) as RemHome
        val fresh = old.copy(historyId = "second")
        assertEquals("first", old.historyId)
        assertTrue(RemSearch.keepEarlier(listOf(message("old")), old, fresh).isEmpty())
        val ticket = JSONObject().put("ticket_id", "t12").put("title", "Pairing guide").put("status", "done")
        val page = DesktopViews.parse(RemSearch.HISTORY, JSONObject().put("tickets", JSONObject().put("REM-12", ticket))) as RemHistoryPage
        assertEquals(RemTicket("t12", "REM-12", "Pairing guide", "done"), page.tickets["REM-12"])
    }

    @Test fun pagesJoinTheLatest200InOrderEvenWithOverlapAndAnOlderChatPage() {
        val thread = RemConversationThread("plan", "Plan", replies = 205)
        val root = message(thread.id, replies = RemReplies(200, (6..205).map { "r$it" }))
        val replies = (1..205).map { message("r$it", root.id).copy(replySeq = it.toLong(), previousReplySeq = it - 1L) }
        val held = RemConversations.messages(root.id, listOf(replies.first(), root) + replies.takeLast(200))
        assertEquals("r6", RemConversations.before(thread, held))
        val key = DesktopViews.key("rem.history", JSONObject().put("root_id", root.id).put("before", "r6"))
        assertEquals(RemSearch.HISTORY, key)
        assertEquals(RemSearch.HISTORY, DesktopViews.key("rem.history", JSONObject().put("before", "r6")))
        val rows = JSONArray().put(JSONObject().put("id", root.id))
        for (n in 1..6) rows.put(JSONObject().put("id", "r$n").put("reply_root", root.id)
            .put("reply_seq", n).put("previous_reply_seq", n - 1))
        val page = DesktopViews.parse(key, JSONObject().put("messages", rows)) as RemHistoryPage
        assertFalse(page.messages.any { it.openQuestion })
        val complete = RemConversations.messages(root.id, page.messages + held + replies.takeLast(80))
        assertEquals(listOf(root.id) + replies.map { it.id }, complete.map { it.id })
        assertNull(RemConversations.before(thread, complete))
        assertEquals("", RemConversations.before(thread, emptyList()))
    }

    @Test
    fun onlyRemsMessageCanBeAnOpenQuestion() {
        fun row(role: String) = JSONObject().put("id", role).put("role", role).put("reply_root", "ask").put("open_question", true)
        val page = DesktopViews.parse(RemSearch.HISTORY, JSONObject().put("messages", JSONArray().put(row("rem")).put(row("user")))) as RemHistoryPage
        assertEquals(listOf(true, false), page.messages.map { it.openQuestion })
    }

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
    fun overlappingCachedHistoryKeepsNewestLastBeforeAndAfterLoadingEarlierReplies() {
        val replies = (0 until 120).map { message("note-$it", "root") }
        val root = message("root", replies = RemReplies(120, replies.map { it.id }))
        val direct = listOf(root) + replies.drop(23)
        val cached = listOf(root.copy(replies = RemReplies(115, replies.drop(5).map { it.id }))) + replies.drop(5)
        val opened = RemConversations.messages("root", cached, direct)
        assertEquals("note-119", opened.last().id)
        assertEquals(listOf("root") + replies.drop(5).map { it.id }, opened.map { it.id })
        val expanded = RemConversations.messages("root", cached, listOf(root) + replies)
        assertEquals("note-119", expanded.last().id)
        assertEquals(listOf("root") + replies.map { it.id }, expanded.map { it.id })
    }

    @Test
    fun historyBeyondTheReplyIdLimitMergesBothEndsOfTheCache() {
        val replies = (0..250).map { message("note-$it", "root") }
        val root = message("root", replies = RemReplies(250, replies.take(RemReplies.MAX_IDS).map { it.id }))
        val direct = listOf(root) + replies.subList(220, 250)
        val cached = replies.drop(210) + message("elsewhere", "other")
        assertEquals(listOf("root") + replies.drop(210).map { it.id },
            RemConversations.messages("root", cached, direct).map { it.id })
        // Other cached pages need not overlap and may arrive out of order.
        val older = message("earlier", "root").copy(createdAt = "2026-12-04T10:30:00+01:00")
        val newer = message("later", "root").copy(createdAt = "2026-12-04T11:30:00+01:00")
        assertEquals(listOf("root", "earlier") + direct.drop(1).map { it.id } + "later",
            RemConversations.messages("root", listOf(newer, older), direct).map { it.id })
    }

    @Test
    fun directPagesKeepEarlierRepliesAheadOfTheCachedTail() {
        val direct = listOf(message("r"), message("first", "r"), message("last", "r"))
        val cached = listOf(message("r", replies = RemReplies(2, listOf("last"))), message("last", "r"), message("new", "r"))
        assertEquals(listOf("r", "first", "last", "new"), RemConversations.messages("r", cached, direct).map { it.id })
    }

    @Test
    fun markAllReadSends60DisplayedSequencesInOneActionOnlyWhenSupported() {
        val visible = (1..60).map { RemConversationThread("t$it", "Task $it", unread = true, forYou = it <= 30,
            involved = it <= 30, rems = listOf("cody"), seq = 3000000000L + it) }
        val all = visible + listOf(visible.first().copy(id = "pinned", pinned = true),
            visible.first().copy(id = "hidden", rems = listOf("rem")), visible.last().copy(id = "read", unread = false))
        fun actions(batch: Boolean, mine: Boolean = false): List<Pair<String, JSONObject>> {
            val overview = DesktopViews.parse("overview", if (batch) JSONObject().put("rem_conversation_reads", true) else JSONObject()) as DesktopOverview
            val groups = RemConversations.groups(RemConversations.filter(all, mine, remId = "cody"))
            val sent = mutableListOf<Pair<String, JSONObject>>()
            RemConversations.markAllRead(groups.forYou + groups.unread, DesktopFeatures.from(overview)) { op, params -> sent.add(op to params) }
            return sent
        }
        val (op, params) = actions(true).single()
        assertEquals("rem.conversation_threads.read", op)
        assertTrue(op in DesktopViews.ACTIONS)
        assertEquals("rem.home", DesktopViews.key(op, params))
        fun marks(reads: JSONArray) = (0 until reads.length()).map { i ->
            val item = reads.getJSONObject(i)
            item.getString("root_id") to item.getLong("read_seq")
        }
        val expected = visible.map { it.id to it.seq }
        assertEquals(expected, marks(params.getJSONArray("reads")))
        assertEquals(expected.take(30), marks(actions(true, mine = true).single().second.getJSONArray("reads")))
        assertEquals(expected, actions(false).map { (action, change) ->
            assertEquals(RemConversations.CHANGE, action)
            assertTrue(change.getBoolean("read"))
            change.getString("root_id") to change.getLong("read_seq")
        })
    }

    @Test
    fun onlyDesktopsThatCheckNamesReceiveTheOriginalName() {
        val thread = RemConversationThread("u1", "Train times")
        val overview = DesktopViews.parse("overview", JSONObject().put("rem_conversation_renames", true)) as DesktopOverview
        val reset = RemConversations.rename(thread, " ", DesktopFeatures.from(overview))
        assertEquals("Train times", reset.getString("expected_title"))
        assertEquals("", reset.getString("title"))
        val old = RemConversations.rename(thread, "Hotels", DesktopFeatures.NONE)
        assertEquals("Hotels", old.getString("title"))
        assertFalse(old.has("expected_title"))
    }

    @Test
    fun changesNameTheThreadByItsFirstMessage() {
        val change = RemConversations.change(RemConversationThread("u1", "Login"), pinned = true, title = "  Login bug ")
        assertEquals("u1", change.getString("root_id"))
        assertTrue(change.getBoolean("pinned"))
        assertEquals("Login bug", change.getString("title"))
        assertFalse(change.has("read"))
    }

    @Test
    fun aChangeIsAnActionThePhoneSends() {
        // Opening an unread thread marks it read; missing from the actions, that tap closed the app.
        assertTrue(RemConversations.CHANGE in DesktopViews.ACTIONS)
        assertEquals("rem.home", DesktopViews.key(RemConversations.CHANGE, RemConversations.change(RemConversationThread("u1", "Login"), read = true)))
    }

    @Test
    fun theSelectedSequenceNeedsItsOwnMessageEvenWithTheSameReplyCount() {
        val thread = RemConversations.parse(JSONArray().put(JSONObject().put("id", "root").put("latest_id", "new")
            .put("replies", 1).put("seq", 42)))!!.single()
        val root = message("root")
        assertNull(RemConversations.readTarget(thread, listOf(root, message("old", "root"))))
        assertEquals("new", RemConversations.readTarget(thread, listOf(root, message("new", "root"))))
        assertEquals("root", RemConversations.readTarget(thread.copy(latestId = "root", replies = 0), listOf(root)))
        assertNull(RemConversations.readTarget(thread.copy(latestId = ""), listOf(root)))
        assertEquals("old", RemConversations.readTarget(thread.copy(latestId = ""), listOf(root, message("old", "root"))))
    }

    @Test
    fun readsCarryTheDisplayedSequenceEvenWhenTwoUpdatesHaveTheSameTimeAndCount() {
        val thread = RemConversations.parse(JSONArray().put(JSONObject().put("id", "u1")
            .put("unread", true).put("seq", 3000000000L)))!!.single()
        val seen = HashMap<String, String>()
        fun read(t: RemConversationThread) = RemConversations.readInChat(listOf(t), setOf("u1"), seen, true).single()
        val displayed = read(thread)
        val next = read(thread.copy(seq = 3000000001L))
        assertEquals(3000000000L, RemConversations.change(displayed, read = true).getLong("read_seq"))
        assertEquals(3000000001L, RemConversations.change(next, read = true).getLong("read_seq"))
        assertFalse(RemConversations.change(next, read = false).has("read_seq"))
        val older = RemConversations.parse(JSONArray().put(JSONObject().put("id", "old")))!!.single()
        assertFalse(RemConversations.change(older, read = true).has("read_seq"))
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
        assertEquals(emptyList<RemConversationThread>(), RemConversations.readInChat(listOf(thread(2, true)), shown, seen, looking = false))
        assertEquals(emptyList<RemConversationThread>(), RemConversations.readInChat(listOf(thread(2, true, id = "b")), shown, seen, looking = true))
        // Looking at its open replies marks it read, once for that message.
        assertEquals(listOf(thread(2, true)), RemConversations.readInChat(listOf(thread(2, true)), shown, seen, looking = true))
        assertEquals(emptyList<RemConversationThread>(), RemConversations.readInChat(listOf(thread(2, true)), shown, seen, looking = true))
        // Read with three replies, then marked unread: it stays unread until a new message.
        assertEquals(emptyList<RemConversationThread>(), RemConversations.readInChat(listOf(thread(3, false)), shown, seen, looking = true))
        assertEquals(emptyList<RemConversationThread>(), RemConversations.readInChat(listOf(thread(3, true)), shown, seen, looking = true))
        assertEquals(listOf(thread(4, true)), RemConversations.readInChat(listOf(thread(4, true)), shown, seen, looking = true))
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

    @Test
    fun aSelfWorkThreadsFirstMessageNamesItsThreadAsConversationsListsIt() {
        val root = RemMessage("sw", "rem", "Started Tidy the chat.", "2026-12-04T10:00:00Z", null, "",
            selfWorkThread = "objective:abc", threadTitle = "Improve UX quality across Raticode")
        assertEquals("Self-work · Improve UX quality", RemConversations.selfWorkLine(root, listOf(RemConversationThread("sw", "Improve UX quality"))))
        // Renamed in Conversations, the line follows; not listed yet, it keeps the name self-work gave it.
        assertEquals("Self-work · Polish Raticode", RemConversations.selfWorkLine(root, listOf(RemConversationThread("sw", "Polish Raticode"))))
        assertEquals("Self-work · Improve UX quality across Raticode", RemConversations.selfWorkLine(root, null))
        assertEquals("Self-work · Other self-work",
            RemConversations.selfWorkLine(root.copy(selfWorkThread = "other:rem", threadTitle = "Other self-work"), emptyList()))
        // Any other message has none.
        assertNull(RemConversations.selfWorkLine(message("plain"), listOf(RemConversationThread("plain", "Plain"))))
        assertNull(RemConversations.selfWorkLine(root.copy(id = "reply", replyRoot = "sw"), null))
    }

    @Test
    fun readsASelfWorkThreadsKeyAndNameOnlyOnRemsMessages() {
        val json = JSONObject().put("messages", JSONArray()
            .put(JSONObject().put("id", "sw").put("role", "rem").put("body", "Started.").put("self_work_thread", "objective:abc")
                .put("thread_title", "Improve UX quality"))
            .put(JSONObject().put("id", "u").put("role", "user").put("body", "Hi").put("self_work_thread", "objective:abc")
                .put("thread_title", "Not mine")))
        val home = DesktopViews.parse("rem.home", json) as RemHome
        val (sw, mine) = home.messages
        assertEquals("objective:abc" to "Improve UX quality", sw.selfWorkThread to sw.threadTitle)
        assertEquals("" to "", mine.selfWorkThread to mine.threadTitle)
    }
}
