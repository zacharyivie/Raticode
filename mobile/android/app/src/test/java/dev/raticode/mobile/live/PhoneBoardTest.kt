package dev.raticode.mobile.live

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class PhoneBoardTest {
    private fun board(vararg tickets: PhoneTicket) = tickets.toList()
    private fun ticket(id: String, column: String = "backlog", priority: String = "medium", updated: Long = 1) =
        PhoneTicket(id, "Ticket $id", "", priority, column, 1, updated)

    @Test fun addPutsANewTicketFirstAndTidiesItsFields() {
        val added = PhoneBoard.add(board(ticket("a")), "b", "  Buy milk  ", " two litres ", "urgent", "nowhere", 5)!!
        assertEquals(listOf("b", "a"), added.map { it.id })
        val b = added.first()
        assertEquals("Buy milk", b.title)
        assertEquals("two litres", b.description)
        assertEquals("medium", b.priority)
        assertEquals("backlog", b.column)
        assertEquals(5L, b.created)
    }

    @Test fun aBlankTitleOrAFullBoardAddsNothing() {
        assertNull(PhoneBoard.add(emptyList(), "a", "   ", "", "low", "todo", 1))
        val full = (1..PhoneBoard.MAX_TICKETS).map { ticket("t$it") }
        assertNull(PhoneBoard.add(full, "x", "One more", "", "low", "todo", 1))
    }

    @Test fun editKeepsTheOldTitleWhenTheNewOneIsBlank() {
        val edited = PhoneBoard.edit(board(ticket("a"), ticket("b")), "a", " ", "notes", "high", 9)
        assertEquals("Ticket a", edited[0].title)
        assertEquals("notes", edited[0].description)
        assertEquals("high", edited[0].priority)
        assertEquals(9L, edited[0].updated)
        assertEquals(ticket("b"), edited[1])
    }

    @Test fun moveChangesOnlyThatTicketAndOnlyToAColumnTheBoardHas() {
        val moved = PhoneBoard.move(board(ticket("a"), ticket("b")), "a", "running", 7)
        assertEquals("running", moved[0].column)
        assertEquals(7L, moved[0].updated)
        assertEquals("backlog", moved[1].column)
        assertEquals(board(ticket("a")), PhoneBoard.move(board(ticket("a")), "a", "review", 7))
        assertEquals(board(ticket("a")), PhoneBoard.move(board(ticket("a")), "a", "backlog", 7))
    }

    @Test fun columnsShowHighestPriorityThenNewest() {
        val tickets = board(ticket("low", priority = "low", updated = 9), ticket("old", updated = 1), ticket("new", updated = 5),
            ticket("crit", priority = "critical"), ticket("done", column = "done"))
        assertEquals(listOf("crit", "new", "old", "low"), PhoneBoard.inColumn(tickets, "backlog").map { it.id })
        assertEquals(listOf("done"), PhoneBoard.inColumn(tickets, "done").map { it.id })
    }

    @Test fun removeAndCopiedTouchOnlyThatTicket() {
        assertEquals(listOf("b"), PhoneBoard.remove(board(ticket("a"), ticket("b")), "a").map { it.id })
        val copied = PhoneBoard.copied(board(ticket("a"), ticket("b")), "b", 42)
        assertEquals(listOf(0L, 42L), copied.map { it.copiedAt })
    }

    @Test fun aCopyStartsInToDoOnlyFromToDo() {
        assertEquals("todo", PhoneBoard.copyColumn(ticket("a", column = "todo")))
        listOf("backlog", "running", "done").forEach { assertEquals(it, "backlog", PhoneBoard.copyColumn(ticket("a", column = it))) }
    }

    @Test fun savedTicketsReadBackTheSame() {
        val tickets = board(PhoneTicket("a", "Plan trip", "Book the train", "high", "todo", 10, 20, 30), ticket("b", column = "done"))
        assertEquals(tickets, PhoneBoard.decode(PhoneBoard.encode(tickets)))
    }

    @Test fun readingLeavesOutBrokenTicketsAndDuplicates() {
        val text = """{"tickets":[{"id":"a","title":"Keep","column":"odd","priority":"odd"},{"id":"","title":"No id"},
            {"id":"b","title":"   "},{"id":"a","title":"Duplicate"},"not a ticket"]}"""
        val read = PhoneBoard.decode(text)
        assertEquals(1, read.size)
        assertEquals("Keep", read[0].title)
        assertEquals("backlog", read[0].column)
        assertEquals("medium", read[0].priority)
        assertTrue(PhoneBoard.decode("{}").isEmpty())
    }

    @Test fun columnsUseTheGlobalBoardsNames() {
        assertEquals(listOf("Backlog", "To do", "In progress", "Done"), PhoneBoard.COLUMNS.map(PhoneBoard::label))
        assertTrue(PhoneBoard.COLUMNS.all { it in Kanban.COLUMNS })
    }
}
