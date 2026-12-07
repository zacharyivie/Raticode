package dev.raticode.mobile.ui

import dev.raticode.mobile.live.RemGroupTask
import dev.raticode.mobile.live.RemMessage
import dev.raticode.mobile.live.RemReplies
import dev.raticode.mobile.live.RemSelfWork
import dev.raticode.mobile.live.RemWork
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** Replies gather under their root message, as on the desktop (rem_chat_replies). */
class RemReplyGroupsTest {
    private val now = java.time.OffsetDateTime.now().withHour(9).withMinute(0).toString()

    private fun message(id: String, role: String = "rem", root: String = "", refersTo: String = "", replies: RemReplies? = null,
                        work: RemWork? = null, selfWork: RemSelfWork? = null) =
        RemMessage(id, role, id, now, work, "", refersTo = refersTo, replyRoot = root, replies = replies, selfWork = selfWork)

    private fun shape(rows: List<RemRow>) = rows.map {
        when (it) {
            is DayRow -> "day"
            is GroupRow -> "group:${it.root.id}(${it.count}${if (it.open) ",open" else ""})"
            is MessageRow -> if (it.group.isBlank()) it.message.id else "${it.group}>${it.message.id}"
            is GroupEndRow -> "${it.root}>hide"
        }
    }

    @Test fun aGroupShowsOnceWhereItsNewestMessageIsWithItsRepliesFolded() {
        val messages = listOf(message("r", replies = RemReplies(2, listOf("a", "c"))), message("u1", "user"),
            message("a", "user", root = "r", refersTo = "r"), message("b"), message("c", root = "r"))
        // A reply moves its group to the end, like a Teams channel; the replies stay folded.
        assertEquals(listOf("day", "u1", "b", "group:r(2)"), shape(remRows(messages, grouped = true)))
        // Open, its replies follow it in order, then Hide replies again.
        val open = remRows(messages, grouped = true, open = setOf("r"))
        assertEquals(listOf("day", "u1", "b", "group:r(2,open)", "r>a", "r>c", "r>hide"), shape(open))
        assertEquals(open.size, open.map { it.key }.toSet().size)
        // Quotes show only inside a group.
        val quoted = open.filterIsInstance<MessageRow>().associate { it.message.id to it.quote }
        assertEquals(mapOf("u1" to false, "b" to false, "a" to true, "c" to true), quoted)
        // A quote or a search finds the root and, once open, each reply.
        assertEquals(4, rowIndex(open, "r"))
        assertEquals(6, rowIndex(open, "c"))
    }

    @Test fun aRootFromBeforeThePhonesMessagesComesFromTheExtrasWithItsTasksAndFiles() {
        val task = RemGroupTask(RemWork("t", "run", "w", "Fix it", state = "succeeded"), "root")
        val root = message("root", work = RemWork("t", "run", "w", "Fix it"), replies = RemReplies(1, listOf("done"), listOf(task)))
        val rows = remRows(listOf(message("x"), message("done", root = "root")), extras = listOf(root), grouped = true)
        assertEquals(listOf("day", "x", "group:root(1)"), shape(rows))
        val group = rows.filterIsInstance<GroupRow>().single()
        assertEquals(listOf(task), group.tasks)
        assertEquals("root", ReplyGroups(listOf(message("done", root = "root")), listOf(root)).keyOf("done"))
    }

    @Test fun aChatFilteredToOneRemKeepsItsRepliesInTheirGroupWithEveryRemsReplies() {
        // You asked Rem; Hamtaro and Rem both replied in that thread.
        val root = message("ask", "user", replies = RemReplies(2, listOf("ham", "rem")))
        val loaded = listOf(root, message("ham", root = "ask").copy(remId = "hamtaro"), message("rem", root = "ask"))
        val shown = loaded.filter { dev.raticode.mobile.live.Rems.belongsTo(it.role, it.remId, it.routedTo, "hamtaro") }
        assertEquals(listOf("ham"), shown.map { it.id })
        // Filtered to Hamtaro, its reply still sits in the thread, with Rem's reply beside it, as on the desktop.
        val rows = remRows(shown, extras = groupExtras(emptyList(), loaded, "hamtaro"), grouped = true, open = setOf("ask"))
        assertEquals(listOf("day", "group:ask(2,open)", "ask>ham", "ask>rem", "ask>hide"), shape(rows))
        // Unfiltered, nothing more is added.
        assertEquals(emptyList<RemMessage>(), groupExtras(emptyList(), loaded, null))
    }

    @Test fun aConversationThreadNamesATasksStateInWordsNotItsRunState() {
        // The phone doesn't list the task: the state the message was written with, in the task list's words.
        assertEquals("Fix it · Working", threadWorkLine(RemWork("t", "run", "w", "Fix it", state = "executing"), null))
        assertEquals("Fix it · Removed from your desktop",
            threadWorkLine(RemWork("t", "run", "w", "Fix it", taskAvailable = false, state = "succeeded"), null))
        assertEquals("Fix it", threadWorkLine(RemWork("t", "run", "w", "Fix it"), null))
    }

    @Test fun aReplyOfYoursWithNoRootYetJoinsTheGroupOfWhatItRepliesTo() {
        val messages = listOf(message("card"), message("later"), message("mine", "user", refersTo = "card"))
        assertEquals(listOf("day", "later", "group:card(1)"), shape(remRows(messages, grouped = true)))
        // A reply to a reply joins the first message's group.
        val deeper = messages + message("again", "user", refersTo = "mine")
        assertEquals("card", ReplyGroups(deeper, emptyList()).keyOf("again"))
        // One whose message is gone stays where it is.
        assertEquals(listOf("day", "orphan"), shape(remRows(listOf(message("orphan", "user", refersTo = "gone")), grouped = true)))
    }

    @Test fun aDesktopThatDoesntGroupRepliesKeepsThemInPlaceWithTheirQuotes() {
        val messages = listOf(message("r"), message("a", "user", refersTo = "r"))
        val rows = remRows(messages)
        assertEquals(listOf("day", "r", "a"), shape(rows))
        assertTrue(rows.filterIsInstance<MessageRow>().all { it.quote })
    }

    @Test fun cardsSelfWorkStartedTogetherAreEachTheirOwnMessage() {
        fun card(id: String) = message(id, work = RemWork("t-$id", "r-$id", "w", id, selfWork = "ticket"), selfWork = RemSelfWork("ticket", "pass"))
        val rows = remRows(listOf(card("a"), card("b"), card("c")), grouped = true)
        assertEquals(listOf("day", "a", "b", "c"), shape(rows))
        assertFalse(rows.filterIsInstance<MessageRow>().any { it.quote })
    }

    @Test fun anOpenGroupEndsWithHideRepliesAfterItsLastReplyAndOnlyWhileOpen() {
        val messages = listOf(message("r", replies = RemReplies(3, listOf("a", "b", "c"))), message("a", root = "r"),
            message("b", root = "r"), message("c", root = "r"), message("later"))
        // Folded, nothing follows the group but the next message.
        assertEquals(listOf("day", "group:r(3)", "later"), shape(remRows(messages, grouped = true)))
        // Open, Hide replies comes straight after the last reply and before the next message.
        val open = remRows(messages, grouped = true, open = setOf("r"))
        assertEquals(listOf("day", "group:r(3,open)", "r>a", "r>b", "r>c", "r>hide", "later"), shape(open))
        assertEquals(open.size, open.map { it.key }.toSet().size)
        // It isn't a message: quotes and searches still find the messages where they were.
        assertEquals(7, rowIndex(open, "later"))
        assertEquals(5, rowIndex(open, "c"))
    }

    @Test fun theRepliesToggleSaysHowManyOrHidesThem() {
        assertEquals("1 reply", repliesLabel(1, open = false))
        assertEquals("4 replies", repliesLabel(4, open = false))
        assertEquals("Hide replies", repliesLabel(4, open = true))
    }
}
