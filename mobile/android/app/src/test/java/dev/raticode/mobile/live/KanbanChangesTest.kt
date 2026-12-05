package dev.raticode.mobile.live

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** Board changes on the phone: shown on the tap, saved one at a time at the newest revision, and put back when refused. */
class KanbanChangesTest {
    private val boardJson = JSONObject("""{"earlier":0,
        "participants":[{"participant_id":"rem","kind":"rem","name":"Rem"},{"participant_id":"cody","kind":"rem","name":"Cody"}],
        "tickets":[
          {"ticket_id":"t30","scope":"rem","key":"REM-30","title":"Speed up the board","status":"todo","priority":"medium","assignee_id":"rem","assignee":"Rem","revision":7},
          {"ticket_id":"t31","scope":"rem","key":"REM-31","title":"Other","status":"backlog","priority":"low","assignee_id":"rem","assignee":"Rem","revision":2},
          {"ticket_id":"t32","scope":"rem","key":"REM-32","title":"Idea","status":"backlog","priority":"medium","proposed":true,"revision":1}
        ]}""")
    private val board = Kanban.parseBoard(boardJson)
    private fun ticket(board: KanbanBoard?, id: String) = board!!.tickets.first { it.id == id }
    private fun answer(ticket: String) = JSONObject("""{"ticket":$ticket,"digest":"d"}""")

    @Test fun onlyBoardChangesShowOnTheTapAndTheEditSheetsSaveDoesNot() {
        val t = ticket(board, "t30")
        assertTrue(Kanban.showsAtOnce(Kanban.assignParams(t, "cody")))
        assertTrue(Kanban.showsAtOnce(Kanban.moveParams(t, "backlog")))
        assertTrue(Kanban.showsAtOnce(Kanban.decideParams(t, true)))
        assertTrue(Kanban.showsAtOnce(Kanban.decideParams(t, false, "No")))
        assertTrue(Kanban.showsAtOnce(Kanban.priorityParams(t, "high")))
        assertTrue(Kanban.showsAtOnce(Kanban.waitsParams(t, listOf("t31"))))
        // The Edit sheet saves at the revision it opened on, as before, so it doesn't join the queue.
        val start = Kanban.draftOf(t)
        assertFalse(Kanban.showsAtOnce(Kanban.editParams(t, start, start.copy(title = "New title", priority = "high"))!!))
        assertFalse(Kanban.showsAtOnce(Kanban.commentParams(t, "Hi")))
        assertFalse(Kanban.showsAtOnce(Kanban.createParams("New", "", "medium", "todo", Kanban.UNASSIGNED)))
    }

    @Test fun aChangeShowsOnItsTicketBeforeTheDesktopAnswers() {
        val t = ticket(board, "t30")
        val pending = listOf(
            KanbanChange(1, "t30", Kanban.assignParams(t, "cody"), ""),
            KanbanChange(2, "t30", Kanban.priorityParams(t, "high"), ""),
            KanbanChange(3, "t30", Kanban.moveParams(t, "backlog"), ""),
        )
        val shown = Kanban.shownBoard(board, pending)!!
        val moved = ticket(shown, "t30")
        assertEquals("cody", moved.assigneeId)
        assertEquals("Cody", moved.assignee)
        assertEquals("high", moved.priority)
        assertEquals("backlog", moved.status)
        assertEquals(7L, moved.revision)
        assertEquals(ticket(board, "t31"), ticket(shown, "t31"))
        assertEquals("the desktop's answer is left as it was, so a refusal shows it again", "todo", ticket(board, "t30").status)
        assertEquals(board, Kanban.shownBoard(board, emptyList()))
        val idea = ticket(Kanban.shownBoard(board, listOf(KanbanChange(4, "t32", Kanban.decideParams(ticket(board, "t32"), true), "")))!!, "t32")
        assertFalse(idea.proposed)
        assertEquals("todo", idea.status)
        assertEquals("in_progress", Kanban.preview(t, Kanban.moveParams(t, "running"), board).status)
        assertEquals("critical", Kanban.preview(t, Kanban.priorityParams(t, "urgent"), board).priority)
    }

    @Test fun changesGoOneAtATimeEachWithTheNewestRevisionAndAskForTheTicketAlone() {
        val queue = KanbanChangeQueue()
        val t = ticket(board, "t30")
        assertTrue("nothing is on its way, so it goes now", queue.add(Kanban.assignParams(t, "cody"), t, board))
        val (first, request) = queue.next(board)!!
        assertEquals("assign", request.getString("action"))
        assertEquals(7L, request.getLong("expected_revision"))
        assertEquals(Kanban.ONLY_TICKET, request.getString("only"))
        assertEquals(Kanban.CHANGE, DesktopViews.key(Kanban.TICKET, request))
        // A second change waits its turn, even though the tap came with the old revision.
        assertFalse(queue.add(Kanban.priorityParams(t, "high"), t, board))
        assertNull(queue.next(board))
        assertEquals(2, queue.pending.size)
        assertEquals(first, queue.sending)
        // The desktop answers with that ticket alone; it replaces its old copy.
        val after = queue.saved(board, answer("""{"ticket_id":"t30","scope":"rem","key":"REM-30","title":"Speed up the board","status":"todo",
            "priority":"medium","assignee_id":"cody","assignee":"Cody","revision":8}"""))!!
        assertEquals("cody", ticket(after, "t30").assigneeId)
        assertEquals(8L, ticket(after, "t30").revision)
        assertEquals(3, after.tickets.size)
        val (second, next) = queue.next(after)!!
        assertEquals("high", next.getString("priority"))
        assertEquals("built in its turn, with the revision the first left", 8L, next.getLong("expected_revision"))
        assertEquals(listOf(second), queue.pending)
        // An older desktop ignores the request and answers with the whole board, which replaces it.
        val whole = queue.saved(after, boardJson)!!
        assertEquals(board, whole)
        assertTrue(queue.pending.isEmpty())
        assertNull(queue.next(whole))
    }

    @Test fun aRefusedChangeGoesBackWithTheLaterOnesToItsTicketAndSaysWhy() {
        val queue = KanbanChangeQueue()
        val t = ticket(board, "t30"); val other = ticket(board, "t31")
        queue.add(Kanban.priorityParams(t, "high"), t, board)
        queue.next(board)
        queue.add(Kanban.moveParams(t, "backlog"), t, board)
        queue.add(Kanban.moveParams(other, "todo"), other, board)
        assertEquals("Couldn't set REM-30's priority to High, so it's back as it was. This ticket changed. Check it and try again.",
            queue.refused("This ticket changed. Check it and try again."))
        // The move of the same ticket went back with it; the other ticket's change still goes.
        assertEquals(listOf("t31"), queue.pending.map { it.ticketId })
        val shown = Kanban.shownBoard(board, queue.pending)!!
        assertEquals("medium", ticket(shown, "t30").priority)
        assertEquals("todo", ticket(shown, "t30").status)
        assertEquals("todo", ticket(shown, "t31").status)
        assertEquals("t31", queue.next(board)!!.second.getString("ticket_id"))
        assertNull("nothing was on its way", KanbanChangeQueue().refused("No"))
    }

    @Test fun aNullAnswerTakesTheTicketOffTheBoardAndLabelsNameTheChange() {
        val queue = KanbanChangeQueue()
        val idea = ticket(board, "t32")
        queue.add(Kanban.decideParams(idea, false, "No"), idea, board)
        queue.next(board)
        val after = queue.saved(board, JSONObject("""{"ticket":null}"""))!!
        assertTrue(after.tickets.none { it.id == "t32" })
        val t = ticket(board, "t30")
        assertEquals("give REM-30 to Cody", Kanban.changeLabel(t, Kanban.assignParams(t, "cody"), board))
        assertEquals("move REM-30 to Backlog", Kanban.changeLabel(t, Kanban.moveParams(t, "backlog"), board))
        assertEquals("cancel REM-30", Kanban.changeLabel(t, Kanban.moveParams(t, "cancelled"), board))
        assertEquals("start REM-30", Kanban.changeLabel(t, Kanban.moveParams(t, "running"), board))
        assertEquals("approve REM-32", Kanban.changeLabel(idea, Kanban.decideParams(idea, true), board))
        assertEquals("change what REM-30 waits for", Kanban.changeLabel(t, Kanban.waitsParams(t, emptyList()), board))
        assertEquals("set this ticket's priority to Critical", Kanban.changeLabel(null, Kanban.priorityParams(t, "critical"), board))
        // A change without the one-ticket request keeps answering into the board, as before.
        assertEquals(Kanban.BOARD, DesktopViews.key(Kanban.TICKET, Kanban.moveParams(t, "backlog")))
    }

}
