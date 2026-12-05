package dev.raticode.mobile.live

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Test

/** Board filters kept on the phone, read back after a restart, with gone values falling back one at a time. */
class BoardFiltersTest {
    private val board = DesktopViews.parse(Kanban.BOARD, JSONObject("""{"digest":"d","earlier":0,
        "participants":[{"participant_id":"rem","kind":"rem","name":"Rem","projects":[],"assignable":[],"revision":1}],
        "tickets":[
          {"ticket_id":"1","scope":"rem","key":"REM-1","title":"Mine","status":"todo","priority":"low","assignee_id":"rem","assignee":"Rem","revision":3,"project":"Raticode"},
          {"ticket_id":"2","scope":"rem","key":"REM-2","title":"Site","status":"todo","priority":"high","assignee_id":"","assignee":"","revision":7,"project":"Site"}
        ]}""")) as KanbanBoard

    @Test fun theGlobalBoardsFiltersComeBackAfterARestart() {
        val filters = GlobalBoardFilters(assignee = Kanban.REM, project = "Raticode", column = "review")
        assertEquals(filters, BoardFilters.parseGlobal(BoardFilters.encode(filters, 1L)))
        assertEquals(2, filters.active)
        assertEquals(GlobalBoardFilters(column = "review"), filters.cleared())
    }

    @Test fun nothingSavedOrSomethingDamagedStartsWithEverything() {
        assertEquals(GlobalBoardFilters(), BoardFilters.parseGlobal(null))
        assertEquals(GlobalBoardFilters(), BoardFilters.parseGlobal("{not json"))
        // Wrong types and unknown columns fall back on their own; the rest is kept. A scope saved before Organizations
        // was removed is ignored.
        assertEquals(GlobalBoardFilters(project = "Site"), BoardFilters.parseGlobal("""{"scope":"acme","assignee":7,"project":"Site","column":"later"}"""))
        assertEquals("board", BoardFilters.parseTab(null))
        assertEquals("board", BoardFilters.parseTab("chart"))
        assertEquals("people", BoardFilters.parseTab("people"))
    }

    @Test fun theSavedTabsAreTheBoardsSections() {
        assertEquals(setOf(dev.raticode.mobile.ui.KanbanTabs.BOARD, dev.raticode.mobile.ui.KanbanTabs.PROPOSED, dev.raticode.mobile.ui.KanbanTabs.PEOPLE,
            dev.raticode.mobile.ui.KanbanTabs.SELF), BoardFilters.TABS)
    }

    @Test fun aGonePersonOrProjectShowsEverythingAndKeepsTheRest() {
        val kept = GlobalBoardFilters(assignee = Kanban.REM, project = "Site", column = "done")
        assertEquals(kept, BoardFilters.live(kept, board))
        assertEquals(kept.copy(assignee = Kanban.ANY), BoardFilters.live(kept.copy(assignee = "left"), board))
        assertEquals(kept.copy(assignee = Kanban.UNASSIGNED), BoardFilters.live(kept.copy(assignee = Kanban.UNASSIGNED), board))
        // A project with no tickets left on the board has no menu entry, so it can't hide every ticket.
        assertEquals(kept.copy(project = Kanban.ALL), BoardFilters.live(kept.copy(project = "Old"), board))
    }

    @Test fun theRemovedOrganizationsSavedFiltersAreForgotten() {
        val keys = setOf(BoardFilters.GLOBAL, BoardFilters.GLOBAL_TAB, "organization:acme", "organization:beta")
        assertEquals(setOf("organization:acme", "organization:beta"), BoardFilters.removed(keys).toSet())
    }
}
