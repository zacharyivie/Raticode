package dev.raticode.mobile.live

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** The global board and Rem's self-work on the phone: reading the desktop's answers and the rules for what is offered. */
class KanbanTest {
    private val boardJson = JSONObject("""{"digest":"d","earlier":2,
        "tickets":[
          {"ticket_id":"1","scope":"rem","key":"REM-1","title":"Mine","status":"todo","priority":"low","assignee_id":"rem","assignee":"Rem","revision":3,"created_at":"2026-11-08T10:00:00Z"},
          {"ticket_id":"5","scope":"rem","key":"REM-5","title":"Theirs","status":"in_progress","priority":"high","assignee_id":"juno","assignee":"Juno","revision":7,"running":true},
          {"ticket_id":"2","scope":"rem","key":"REM-2","title":"Idea","status":"backlog","priority":"medium","proposed":true,"proposal_reason":"People asked","duplicate_of":"REM-1","revision":1,"created_at":"2026-11-08T11:00:00Z"},
          {"ticket_id":"3","scope":"rem","title":"Stuck","status":"blocked","revision":1,"block_reason":"Needs a key"},
          {"ticket_id":"4","scope":"rem","title":"Gone","status":"cancelled","revision":1},
          {"ticket_id":"8","scope":"organization","organization_id":"acme","organization_name":"Acme","key":"ACM-1","title":"An old organization's","status":"todo","revision":1},
          {"title":"no id","status":"todo"}
        ]}""")
    private val board = DesktopViews.parse(Kanban.BOARD, boardJson) as KanbanBoard

    private val selfJson = JSONObject("""{"settings":{"enabled":true,"max_threads":3,"auto_pull_backlog":false,"idle_minutes":15,"revision":9},
        "limits":{"max_threads_min":1,"max_threads_max":6},
        "state":{"mode":"working","active_threads":2,"thread_limit":3,"proposals_waiting":1,"todo_remaining":4,"last_prompt_at":"2026-11-08T09:00:00Z","starts_at":"","detail":""},
        "report":{"since":"2026-11-08T09:15:00Z","updated_at":"2026-11-08T12:00:00Z","unseen":true,"summary":"Good progress.",
          "tickets_added":[{"ticket_id":"2","title":"Idea","scope":"rem","proposed":true,"at":"2026-11-08T11:00:00Z"},
                           {"ticket_id":"8","title":"Done idea","scope":"rem","proposed":false,"at":""}],
          "work_done":[{"ticket_id":"1","title":"Mine","state":"done","summary":"Finished","thread_id":"t","at":"2026-11-08T11:30:00Z"}],
          "duplicates_merged":[{"ticket_id":"9","title":"Twin","kept_title":"Idea","reason":"Same work","at":"2026-11-08T11:40:00Z"}],
          "notes":[{"text":"Research stopped","at":"2026-11-08T11:50:00Z"}]}}""")
    private val selfWork = DesktopViews.parse(Kanban.SELF_WORK, selfJson) as SelfWorkView

    private fun ticket(id: String) = board.tickets.first { it.uid == id }

    @Test fun readsTheBoardAndSkipsTicketsWithoutAnIdOrFromOrganizations() {
        // An organization's ticket from a desktop before Organizations was removed is left out.
        assertEquals(5, board.tickets.size)
        assertTrue(board.tickets.none { it.id == "8" })
        assertEquals(2, board.earlier)
        assertEquals("critical", (DesktopViews.parse(Kanban.BOARD, JSONObject("""{"tickets":[{"ticket_id":"1","priority":"urgent"}]}""")) as KanbanBoard).tickets.single().priority)
        assertTrue(ticket("2").proposed)
        assertEquals("People asked", ticket("2").proposalReason)
    }

    @Test fun boardLeavesOutProposalsAndCancelledWork() {
        assertEquals(listOf("1", "5", "3"), Kanban.shown(board, Kanban.ANY).map { it.uid })
        assertEquals(listOf("2"), Kanban.proposed(board).map { it.uid })
    }

    @Test fun filtersByAssignee() {
        assertEquals(listOf("5"), Kanban.shown(board, "juno").map { it.uid })
        assertEquals(listOf("1"), Kanban.shown(board, Kanban.REM).map { it.uid })
        assertEquals(listOf("3"), Kanban.shown(board, Kanban.UNASSIGNED).map { it.uid })
    }

    @Test fun runningThenBlockedThenPriorityComesFirst() {
        assertEquals(listOf("5", "3", "1"), Kanban.ordered(Kanban.shown(board, Kanban.ANY)).map { it.uid })
    }

    @Test fun assigneesAreTheBoardsPeopleOrRemAlone() {
        // A board without participants offers Rem alone.
        assertEquals(listOf(Kanban.REM to "Rem"), Kanban.assignChoices(board))
        assertEquals(listOf(Kanban.ANY, Kanban.UNASSIGNED, Kanban.REM), Kanban.assigneeFilters(board).map { it.first })
        // Every ticket has a Rem now, so Unassigned would only ever show an empty board.
        val assigned = board.copy(tickets = board.tickets.filter { it.assigneeId.isNotBlank() })
        assertEquals(listOf(Kanban.ANY, Kanban.REM), Kanban.assigneeFilters(assigned).map { it.first })
        assertEquals(listOf("rem", "juno", "pax"), Kanban.assignChoices(people).map { it.first })
        assertTrue("juno" in Kanban.assigneeFilters(people).map { it.first })
    }

    @Test fun readsRealAnswersFromTheDesktop() {
        // Written by the desktop's own handlers (test_rem_kanban.py's phone tests build the same state), so a renamed field fails here.
        fun read(name: String) = JSONObject(javaClass.getResource("/desktop/$name")!!.readText())
        val real = DesktopViews.parse(Kanban.BOARD, read("kanban-board.json")) as KanbanBoard
        val rem = real.tickets.first { it.title == "Rem todo" }
        assertEquals(Kanban.REM, rem.assigneeId); assertEquals("high", rem.priority)
        assertEquals("The board shows it\nnpm test passes", rem.doneWhen)
        assertEquals(listOf("The board shows it", "npm test passes"), rem.doneWhenLines)
        assertEquals(emptyList<String>(), real.tickets.first { it.title == "Proposed idea" }.doneWhenLines)
        // The organization ticket this answer was recorded with, before Organizations was removed, is left out.
        assertTrue(real.tickets.none { it.title == "Org ticket" })
        assertEquals(listOf("Proposed idea", "Second idea"), Kanban.proposed(real).map { it.title }.sorted())
        assertEquals("Why it helps", real.tickets.first { it.title == "Proposed idea" }.proposalReason)
        assertEquals("done", real.tickets.first { it.title == "Done work" }.status)
        assertEquals(real.tickets.size, real.tickets.map { it.uid }.toSet().size)
        val view = DesktopViews.parse(Kanban.SELF_WORK, read("selfwork-read.json")) as SelfWorkView
        assertEquals(1, view.limits.min); assertEquals(16, view.limits.max)
        assertEquals(15, view.settings.idleMinutes)
        val report = view.report!!
        assertTrue(report.unseen); assertEquals(1, report.workDone.size); assertEquals("done", report.workDone.single().state)
        assertEquals(2, report.ticketsAdded.count { it.proposed })
        assertEquals("Research stopped for now", report.notes.single().text)
        assertEquals("2 tickets added · 2 to approve · 1 done", Kanban.reportHeadline(report))
        assertTrue(Kanban.status(view).isNotBlank())
    }

    private val peopleJson = JSONObject("""{"tickets":[
          {"ticket_id":"1","scope":"rem","title":"Mine","status":"todo","assignee_id":"rem","assignee":"Rem","project":"App","project_id":"p1"},
          {"ticket_id":"2","scope":"rem","title":"Other","status":"backlog","assignee_id":"rem","assignee":"Rem","project":"Site","project_id":"p2"},
          {"ticket_id":"9","scope":"rem","title":"Finished","status":"done","assignee_id":"rem","project":"App","project_id":"p1"},
          {"ticket_id":"3","scope":"rem","title":"Juno's","status":"in_progress","assignee_id":"juno","assignee":"Juno","project":"Site","project_id":"p2"},
          {"ticket_id":"6","scope":"rem","title":"Nobody's","status":"todo","assignee_id":""},
          {"ticket_id":"4","scope":"organization","organization_id":"beta","organization_name":"Beta","title":"An old organization's","status":"todo","assignee_id":"ana"}],
        "projects":[{"project_id":"p1","name":"App"},{"project_id":"p2","name":"Site"},{"project_id":"","name":"dropped"}],
        "participants":[
          {"participant_id":"juno","kind":"rem","name":"Juno","title":"Security","projects":["p2"],"assignable":["p2"],"hidden_projects":0,"revision":4},
          {"participant_id":"pax","kind":"rem","name":"Pax","paused":true,"projects":[],"assignable":[],"hidden_projects":2,"revision":1},
          {"participant_id":"agent:beta:ana","kind":"agent","name":"Ana","organization_id":"beta","employee_id":"ana","projects":[],"assignable":[],"revision":1},
          {"participant_id":"rem","kind":"rem","name":"Rem","title":"Coordinator","projects":["p1"],"assignable":["p1","p2"],"hidden_projects":1,"revision":7},
          {"name":"no id"}]}""")
    private val people = DesktopViews.parse(Kanban.BOARD, peopleJson) as KanbanBoard
    private fun who(id: String) = people.participants.first { it.id == id }

    @Test fun readsPeopleAndTheirProjects() {
        assertTrue(people.participantsKnown)
        // An organization's worker from a desktop before Organizations was removed is left out.
        assertEquals(3, people.participants.size)
        assertEquals(listOf("p1", "p2"), people.projects.map { it.id })
        assertTrue(who("rem").isRem); assertFalse(who("juno").isRem)
        assertEquals(listOf("p1", "p2"), who("rem").assignable)
        assertTrue(who("pax").paused); assertEquals(2, who("pax").hiddenProjects)
        assertEquals("p1", people.tickets.first().projectId)
    }

    @Test fun readsRealPeopleFromTheDesktop() {
        // Written by the desktop's own handlers.
        fun read(name: String) = JSONObject(javaClass.getResource("/desktop/$name")!!.readText())
        val real = DesktopViews.parse(Kanban.BOARD, read("kanban-board-people.json")) as KanbanBoard
        assertTrue(real.participantsKnown)
        val rem = Kanban.people(real).first()
        assertTrue(rem.isRem); assertEquals("Rem", rem.name); assertEquals("Coordinator", rem.title)
        assertEquals(listOf("project"), Kanban.projectNames(real, rem))
        assertEquals(2, Kanban.projectChoices(real, rem).size)
        // The organization worker this answer was recorded with is left out.
        assertTrue(Kanban.people(real).none { it.id.startsWith("agent:") })
        assertEquals("", Kanban.outsideProject(real.tickets.first { it.title == "Inside" }))
        assertTrue(Kanban.outsideProject(real.tickets.first { it.title == "Outside" }).startsWith("Rem isn't assigned to notes"))
        assertTrue(Kanban.outsideProject(real.tickets.first { it.title == "No project" }).startsWith("This ticket has no project"))
        val view = DesktopViews.parse(Kanban.SELF_WORK, read("selfwork-read-people.json")) as SelfWorkView
        assertEquals(1, view.state.assignedProjects); assertEquals(2, view.state.outsideProjects)
    }

    @Test fun aDesktopWithoutPeopleIsToldApart() {
        assertFalse(board.participantsKnown)
        assertTrue(board.participants.isEmpty())
    }

    @Test fun remComesFirstThenTheOthersByName() {
        assertEquals(listOf("rem", "juno", "pax"), Kanban.people(people).map { it.id })
    }

    @Test fun findsPeopleByNameOrTitle() {
        assertEquals(listOf("juno"), people.participants.filter { Kanban.matchesPerson(it, "security") }.map { it.id })
        assertEquals(listOf("juno"), people.participants.filter { Kanban.matchesPerson(it, "juno sec") }.map { it.id })
        assertEquals(3, people.participants.count { Kanban.matchesPerson(it, "  ") })
    }

    @Test fun projectNamesFollowTheDesktopsOrderAndNeverShowAnId() {
        assertEquals(listOf("App"), Kanban.projectNames(people, who("rem")))
        val gone = who("rem").copy(projects = listOf("p2", "gone", "p1"))
        assertEquals(listOf("App", "Site", "A project that isn't open"), Kanban.projectNames(people, gone))
    }

    @Test fun saysWhereSomeoneCanWork() {
        assertEquals("No projects, so no self-work.", Kanban.boundaryText(who("pax").copy(hiddenProjects = 0)))
        assertEquals("2 projects this phone can't see.", Kanban.boundaryText(who("pax")))
        assertEquals("Plus 1 this phone can't see.", Kanban.boundaryText(who("rem")))
        assertEquals("", Kanban.boundaryText(who("juno")))
    }

    @Test fun projectChoicesKeepAnAssignedProjectThatCanNoLongerBeGiven() {
        val odd = who("juno").copy(projects = listOf("p1", "p2"), assignable = listOf("p2"))
        assertEquals(listOf("p1", "p2"), Kanban.projectChoices(people, odd).map { it.id })
        assertEquals(listOf("p2"), Kanban.projectChoices(people, who("juno").copy(projects = emptyList())).map { it.id })
    }

    @Test fun togglingAndComparingProjects() {
        assertEquals(listOf("a", "b"), Kanban.toggled(listOf("a"), "b"))
        assertEquals(listOf("a"), Kanban.toggled(listOf("a", "b"), "b"))
        assertTrue(Kanban.sameProjects(listOf("a", "b"), listOf("b", "a")))
        assertFalse(Kanban.sameProjects(listOf("a"), listOf("a", "b")))
    }

    @Test fun savingSendsTheRevisionTheEditBeganFrom() {
        val params = Kanban.participantParams(who("rem"), listOf("p2", "p1", "p2"), revision = 3)
        assertEquals("rem", params.getString("participant_id"))
        assertEquals(3L, params.getLong("expected_revision"))
        assertEquals(listOf("p1", "p2"), (0 until params.getJSONArray("projects").length()).map { params.getJSONArray("projects").getString(it) })
        assertEquals(7L, Kanban.participantParams(who("rem"), emptyList()).getLong("expected_revision"))
        assertEquals(0, Kanban.participantParams(who("rem"), emptyList()).getJSONArray("projects").length())
    }

    @Test fun eachPersonHoldsTheTicketsAssignedToThemAndRemTheRest() {
        // Rem also holds a ticket nobody on the board has.
        assertEquals(setOf("1", "2", "6"), Kanban.openTicketsOf(people, who("rem")).map { it.uid }.toSet())
        assertEquals(listOf("3"), Kanban.openTicketsOf(people, who("juno")).map { it.uid })
        assertEquals(emptyList<String>(), Kanban.openTicketsOf(people, who("pax")).map { it.uid })
        assertEquals("juno", Kanban.assignedPerson(people, people.tickets.first { it.uid == "3" })!!.id)
        assertEquals("rem", Kanban.assignedPerson(people, people.tickets.first { it.uid == "6" })!!.id)
    }

    @Test fun warnsWhenSelfWorkWontTakeARemTicket() {
        val base = people.tickets.first { it.uid == "1" }
        assertEquals("", Kanban.outsideProject(base.copy(selfWorkScope = "assigned")))
        assertTrue(Kanban.outsideProject(base.copy(selfWorkScope = "no_project")).startsWith("This ticket has no project"))
        assertTrue(Kanban.outsideProject(base.copy(selfWorkScope = "unassigned")).startsWith("Rem isn't assigned to App"))
        assertTrue(Kanban.outsideProject(base.copy(selfWorkScope = "unavailable")).startsWith("App isn't open"))
        assertEquals("", Kanban.outsideProject(base.copy(selfWorkScope = "unassigned", status = "done")))
        assertEquals("", Kanban.outsideProject(people, "p1"))
        assertEquals("Rem isn't assigned to Site, so it won't pick this up during self-work.", Kanban.outsideProject(people, "p2"))
        assertEquals("With no project, Rem won't pick this up during self-work.", Kanban.outsideProject(people, ""))
        assertEquals("", Kanban.outsideProject(board, "p1"))
    }

    @Test fun aClosedProjectCanOnlyBeRemoved() {
        val rem = who("rem").copy(unavailable = listOf("p1"))
        assertFalse(Kanban.canAdd(rem, KanbanProject("p1", "App")))
        assertTrue(Kanban.canAdd(rem, KanbanProject("p2", "Site")))
        assertFalse(Kanban.canAdd(rem, KanbanProject("p2", "Site", available = false)))
        assertEquals("1 not open on your computer, so unused for now.", Kanban.boundaryText(rem.copy(hiddenProjects = 0)))
        assertEquals(listOf("A project that isn't open"), Kanban.projectChoices(people, who("rem").copy(projects = listOf("gone"), assignable = emptyList())).map { it.name })
        assertFalse(Kanban.projectChoices(people, who("rem").copy(projects = listOf("gone"), assignable = emptyList())).single().available)
    }

    @Test fun onePersonsBoardFilterAndTheProjectFilter() {
        assertEquals(Kanban.REM, Kanban.boardFilterFor(who("rem")))
        assertEquals("juno", Kanban.boardFilterFor(who("juno")))
        assertEquals(listOf(Kanban.ALL, "App", "Site"), Kanban.projectFilters(people).map { it.first })
        assertEquals(listOf("2", "3"), Kanban.shown(people, Kanban.ANY, "Site").map { it.uid })
        assertTrue(Kanban.projectFilters(board).isEmpty())
    }

    @Test fun selfWorkSaysHowManyProjectsRemHas() {
        val json = JSONObject(selfJson.toString()); json.getJSONObject("state").put("assigned_projects", 2).put("outside_projects", 3)
        val view = DesktopViews.parse(Kanban.SELF_WORK, json) as SelfWorkView
        assertEquals(2, view.state.assignedProjects); assertEquals(3, view.state.outsideProjects)
        assertNull(selfWork.state.assignedProjects)
    }

    @Test fun selfWorkKnowsWhenTheBoardIsOffAndOlderDesktopsCountAsOn() {
        // An older desktop never says, and always worked with the board.
        assertTrue(selfWork.state.boardEnabled)
        assertNull(Kanban.boardOffNote(selfWork))
        assertEquals(Kanban.afterTodos(false), Kanban.autoPullDetail(selfWork))
        val json = JSONObject(selfJson.toString()); json.getJSONObject("state").put("board_enabled", false)
        val off = DesktopViews.parse(Kanban.SELF_WORK, json) as SelfWorkView
        assertFalse(off.state.boardEnabled)
        assertTrue(Kanban.boardOffNote(off)!!.startsWith("The Kanban board is off on your computer"))
        assertTrue(Kanban.autoPullDetail(off).startsWith("Needs the Kanban board"))
        // The saved settings read the same either way.
        assertEquals(selfWork.settings, off.settings)
    }

    @Test fun readsARealSelfWorkAnswerWithTheBoardOff() {
        val sample = JSONObject(javaClass.getResource("/desktop/selfwork-read-board-off.json")!!.readText())
        val view = DesktopViews.parse(Kanban.SELF_WORK, sample) as SelfWorkView
        assertFalse(view.state.boardEnabled)
        assertEquals(0, view.state.proposalsWaiting)
        val research = view.report!!.workDone.first { it.state == "researched" }
        assertTrue(research.summary.startsWith("Found 1 idea"))
        assertTrue(view.report!!.ticketsAdded.isEmpty())
    }

    @Test fun participantChangesRefreshTheBoardAndOverviewAdvertisesThem() {
        assertEquals(Kanban.BOARD, DesktopViews.key(Kanban.PARTICIPANT, JSONObject()))
        assertTrue(Kanban.PARTICIPANT in DesktopViews.ACTIONS)
        assertTrue((DesktopViews.parse("overview", JSONObject().put("kanban_participants", true)) as DesktopOverview).kanbanParticipants)
        assertFalse((DesktopViews.parse("overview", JSONObject().put("kanban", true)) as DesktopOverview).kanbanParticipants)
    }

    @Test fun aProposalMustBeAnsweredBeforeItMoves() {
        assertTrue(Kanban.move(ticket("2"), "todo") is Kanban.Move.Refused)
    }

    @Test fun remTicketsFollowRemsRules() {
        val todo = ticket("1")
        assertTrue(Kanban.move(todo, "backlog") is Kanban.Move.Allowed)
        assertNull(Kanban.move(todo, "todo"))
        assertTrue((Kanban.move(todo, "running") as Kanban.Move.Allowed).pull)
        assertTrue(Kanban.move(todo, "review") is Kanban.Move.Refused)
        assertTrue(Kanban.move(todo, "done") is Kanban.Move.Allowed)
        assertTrue(Kanban.move(todo.copy(running = true), "backlog") is Kanban.Move.Refused)
        val blocked = todo.copy(status = "blocked", blockReason = "No key")
        assertTrue((Kanban.move(blocked, "todo") as Kanban.Move.Allowed).reopen)
        assertTrue(Kanban.move(blocked, "running") is Kanban.Move.Refused)
        // Blocked is where work lands on its own, never a place to drag it.
        assertNull(Kanban.move(blocked, "blocked"))
        assertTrue(Kanban.move(todo, "blocked") is Kanban.Move.Refused)
        assertTrue((Kanban.move(todo.copy(status = "done"), "todo") as Kanban.Move.Allowed).reopen)
    }

    @Test fun undoFollowsTheCasesTheDesktopIsTestedAgainst() {
        // undo-move.json is shared with frontend/src/lib/remKanban.test.mjs, so both apps offer Undo for the same moves. The phone
        // only ever holds Rem's tickets, so cases of any other scope, which the desktop refuses, don't reach it.
        val cases = JSONObject(javaClass.getResource("/undo-move.json")!!.readText()).getJSONArray("cases")
        assertTrue(cases.length() > 0)
        val base = ticket("1")
        var checked = 0
        for (i in 0 until cases.length()) {
            val case = cases.getJSONObject(i)
            if (case.getString("scope") != "rem") { assertFalse(case.getBoolean("undo")); continue }
            val paused = case.getString("paused")
            val column = case.getString("column")
            val before = base.copy(status = case.getString("status"), paused = paused)
            val why = case.optString("why").let { if (it.isBlank()) "" else ": $it" }
            val name = "${before.status}${if (paused.isNotBlank()) " paused" else ""} to $column$why"
            assertEquals(name, case.getBoolean("undo"), Kanban.canUndoMove(before, column))
            checked++
        }
        assertTrue(checked > 0)
    }

    @Test fun aMoveSaysWhatItDidInTheDesktopsWords() {
        val rem = ticket("1").copy(key = "REM-12")
        assertEquals("REM-12 moved to Backlog.", Kanban.moveNotice(rem, "backlog"))
        assertEquals("REM-12 moved to To do.", Kanban.moveNotice(rem, "todo"))
        assertEquals("REM-12 moved to Done.", Kanban.moveNotice(rem, "done"))
        assertEquals("REM-12 cancelled.", Kanban.moveNotice(rem, "cancelled"))
        assertEquals("REM-12 started.", Kanban.moveNotice(rem, "running"))
        assertEquals("REM-12 resumed.", Kanban.moveNotice(rem.copy(paused = "user"), "running"))
        assertEquals("REM-5 started.", Kanban.moveNotice(ticket("5").copy(status = "todo"), "running"))
        assertEquals("The ticket moved to Backlog.", Kanban.moveNotice(rem.copy(key = ""), "backlog"))
    }

    @Test fun undoSendsTheTicketBackAtItsNewRevision() {
        val before = ticket("1").copy(key = "REM-12")
        val move = KanbanMove(before, "backlog")
        assertEquals("backlog", move.params().getString("column"))
        // Waits for the board to show the ticket at a newer revision.
        assertNull(Kanban.landed(move, board.tickets))
        val moved = before.copy(status = "backlog", revision = before.revision + 1)
        assertEquals(moved, Kanban.landed(move, listOf(ticket("5"), moved)))
        val back = Kanban.undo(move, moved)!!
        assertTrue(back.back)
        val params = back.params()
        assertEquals("move", params.getString("action")); assertEquals("todo", params.getString("column"))
        assertEquals(moved.revision, params.getLong("expected_revision")); assertEquals(before.id, params.getString("ticket_id"))
        assertEquals("REM-12 moved back to To do.", Kanban.notice(back))
        // An Undo has no Undo of its own, and starting work has none.
        assertNull(Kanban.undo(back, moved.copy(status = "todo", revision = moved.revision + 1)))
        assertNull(Kanban.undo(KanbanMove(before, "running"), moved.copy(status = "in_progress")))
    }

    @Test fun onlyRemsOpenTicketsCanBeCancelledFromTheirPage() {
        val rem = ticket("1")
        assertTrue(Kanban.canCancel(rem))
        assertTrue(Kanban.canCancel(rem.copy(status = "blocked")))
        assertFalse(Kanban.canCancel(rem.copy(status = "done")))
        assertFalse(Kanban.canCancel(rem.copy(status = "cancelled")))
        assertFalse(Kanban.canCancel(rem.copy(running = true)))
        assertFalse(Kanban.canCancel(rem.copy(paused = "user")))
        assertFalse(Kanban.canCancel(ticket("2")))
    }

    @Test fun blockedWorkHasItsOwnColumn() {
        assertEquals(listOf("backlog", "todo", "running", "review", "blocked", "done"), Kanban.COLUMNS)
        assertEquals("blocked", Kanban.column(ticket("3")))
        assertEquals("review", Kanban.column(ticket("1").copy(status = "in_review")))
        // A blocked ticket reopens straight into To do or Backlog, as on the desktop.
        assertTrue((Kanban.move(ticket("3"), "todo") as Kanban.Move.Allowed).reopen)
        assertTrue(Kanban.move(ticket("3"), "review") is Kanban.Move.Refused)
    }

    @Test fun aTicketGoesToAnotherOfTheBoardsPeopleWhileItWaits() {
        assertEquals("juno", Kanban.assignParams(ticket("1"), "juno").getString("assignee_id"))
        assertTrue(Kanban.canReassign(ticket("1")))
        assertTrue(Kanban.canReassign(ticket("3")))
        assertFalse(Kanban.canReassign(ticket("2")))
        assertFalse(Kanban.canReassign(ticket("5")))
        assertFalse(Kanban.canReassign(ticket("1").copy(status = "done")))
    }

    @Test fun actionsNameTheTicketAndItsRevision() {
        val assign = Kanban.assignParams(ticket("5"), "rem")
        assertEquals("assign", assign.getString("action")); assertFalse(assign.has("organization_id"))
        // Every action names Rem's board, as a desktop from before Organizations was removed needs.
        assertEquals(7L, assign.getLong("expected_revision")); assertEquals("rem", assign.getString("scope"))
        val rem = Kanban.moveParams(ticket("1"), "backlog")
        assertFalse(rem.has("organization_id")); assertEquals("backlog", rem.getString("column"))
        val decline = Kanban.decideParams(ticket("2"), false, " not now ")
        assertEquals("decline", decline.getString("action")); assertEquals("not now", decline.getString("reason"))
        assertFalse(Kanban.decideParams(ticket("2"), true, "x").has("reason"))
    }

    @Test fun editingARemTicketSendsOnlyWhatChangedAtItsRevision() {
        val mine = ticket("1").copy(description = "Old details", kind = "develop", doneWhen = "It builds", doneWhenKnown = true)
        val start = Kanban.draftOf(mine)
        assertEquals(TicketDraft("Mine", "Old details", "low", "develop", "It builds", 3), start)
        fun edit(title: String = "Mine", description: String = "Old details", priority: String = "low", kind: String = "develop", doneWhen: String = "It builds") =
            Kanban.editParams(mine, start, start.copy(title = title, description = description, priority = priority, kind = kind, doneWhen = doneWhen))
        val params = edit(" Mine, renamed ", "New details", "critical", "research", " It builds \n\n The tests pass ")!!
        assertEquals("edit", params.getString("action")); assertEquals("1", params.getString("ticket_id")); assertEquals("rem", params.getString("scope"))
        assertEquals(3L, params.getLong("expected_revision")); assertFalse(params.has("organization_id"))
        assertEquals("Mine, renamed", params.getString("title")); assertEquals("New details", params.getString("description"))
        assertEquals("critical", params.getString("priority")); assertEquals("research", params.getString("type"))
        assertEquals("It builds\nThe tests pass", params.getString("done_when"))
        // Only the changed fields go; nothing changed, or no title, sends nothing.
        val one = edit(description = "Old details ", priority = "high", doneWhen = "It builds\n")!!
        assertEquals(setOf("action", "ticket_id", "scope", "expected_revision", "priority"), one.keys().asSequence().toSet())
        assertNull(edit())
        assertNull(edit(title = "  ", description = "Other"))
        // A description the board may have cut, and Done when from a desktop that doesn't send it, stay as they are.
        val long = mine.copy(description = "x".repeat(Kanban.DESCRIPTION_SHOWN), doneWhenKnown = false)
        val longStart = Kanban.draftOf(long)
        assertNull(Kanban.editParams(long, longStart, longStart.copy(description = "shorter", doneWhen = "A new check")))
        // Tickets that aren't running or paused can be edited, proposals included.
        assertTrue(Kanban.canEdit(mine)); assertTrue(Kanban.canEdit(ticket("2")))
        assertFalse(Kanban.canEdit(mine.copy(running = true))); assertFalse(Kanban.canEdit(mine.copy(paused = "user")))
        assertFalse(Kanban.canEdit(mine.copy(status = "done"))); assertFalse(Kanban.canEdit(ticket("5")))
        assertEquals(listOf("develop", "research", "maintain"), Kanban.editKinds(mine).map { it.first })
        assertEquals("errand", Kanban.editKinds(mine.copy(kind = "errand")).last().first)
        // The board says whether the desktop sends Done when.
        assertFalse(ticket("1").doneWhenKnown)
        val sent = DesktopViews.parse(Kanban.BOARD, JSONObject("""{"tickets":[{"ticket_id":"5","scope":"rem","title":"T","status":"todo","done_when":""}]}""")) as KanbanBoard
        assertTrue(sent.tickets.single().doneWhenKnown)
    }

    @Test fun aTicketThatChangesWhileItsEditSheetIsOpenKeepsTheOtherChange() {
        val mine = ticket("1").copy(description = "Old details", kind = "develop", doneWhen = "It builds", doneWhenKnown = true)
        val start = Kanban.draftOf(mine)
        // The user renames it while the desktop raises its priority and adds a check, at a newer revision.
        val typed = start.copy(title = "Mine, renamed")
        val newer = mine.copy(priority = "high", doneWhen = "It builds\nThe tests pass", revision = 4)
        // Sent against the snapshot the sheet opened with, the save carries the old revision, so the desktop refuses it as stale
        // instead of undoing the other change.
        val stale = Kanban.editParams(newer, start, typed)!!
        assertEquals(3L, stale.getLong("expected_revision"))
        assertEquals(setOf("action", "ticket_id", "scope", "expected_revision", "title"), stale.keys().asSequence().toSet())
        // Moved onto the newer copy, the untouched fields follow it and the typed title stays; Save sends only the title, at the new revision.
        val rebased = Kanban.rebaseDraft(start, typed, Kanban.draftOf(newer))
        assertEquals(TicketDraft("Mine, renamed", "Old details", "high", "develop", "It builds\nThe tests pass", 4), rebased)
        val params = Kanban.editParams(newer, Kanban.draftOf(newer), rebased)!!
        assertEquals(4L, params.getLong("expected_revision"))
        assertEquals(setOf("action", "ticket_id", "scope", "expected_revision", "title"), params.keys().asSequence().toSet())
        assertEquals("Mine, renamed", params.getString("title"))
        // A field the user changed stays theirs even when the desktop changed it too.
        assertEquals("medium", Kanban.rebaseDraft(start, typed.copy(priority = "medium"), Kanban.draftOf(newer)).priority)
    }

    @Test fun aFieldBothSidesChangedDifferentlyIsAConflict() {
        val mine = ticket("1").copy(description = "Old details", kind = "develop", doneWhen = "It builds", doneWhenKnown = true)
        val start = Kanban.draftOf(mine)
        val newer = Kanban.draftOf(mine.copy(title = "Theirs", revision = 4))
        // The user and the computer both renamed it, to different titles: that's the title.
        val conflicts = Kanban.draftConflicts(start, start.copy(title = "Mine, renamed"), newer)
        assertEquals(listOf("title"), conflicts)
        assertEquals("The title changed somewhere else while you were editing, so Save would undo that. Copy what you typed, then Cancel to see the new version.",
            Kanban.draftConflictNotice(conflicts))
        assertEquals("Now: Theirs", Kanban.conflictLine("title", newer))
        // Several fields read as the desktop's sentence does, with the kind and Done when in the sheet's words.
        val both = Kanban.draftConflicts(start, start.copy(kind = "research", doneWhen = "It ships"),
            Kanban.draftOf(mine.copy(kind = "maintain", doneWhen = "It deploys", revision = 4)))
        assertEquals(listOf("type", "done_when"), both)
        assertTrue(Kanban.draftConflictNotice(both).startsWith("The kind and Done when changed somewhere else"))
        assertEquals("Now: Maintain", Kanban.conflictLine("type", Kanban.draftOf(mine.copy(kind = "maintain"))))
        assertEquals("Now empty", Kanban.conflictLine("description", Kanban.draftOf(mine.copy(description = ""))))
    }

    @Test fun onlyTheComputersChangeOrTheSameChangeIsNoConflict() {
        val mine = ticket("1").copy(description = "Old details", kind = "develop", doneWhen = "It builds", doneWhenKnown = true)
        val start = Kanban.draftOf(mine)
        val newer = Kanban.draftOf(mine.copy(title = "Theirs", priority = "high", revision = 4))
        // Only the computer changed the title; the user changed something else.
        assertEquals(emptyList<String>(), Kanban.draftConflicts(start, start.copy(description = "New details"), newer))
        // Both made the same change, whitespace around the title aside.
        assertEquals(emptyList<String>(), Kanban.draftConflicts(start, start.copy(title = "Theirs ", priority = "high"), newer))
        // Only the user changed it.
        assertEquals(emptyList<String>(), Kanban.draftConflicts(start, start.copy(priority = "critical"), Kanban.draftOf(mine.copy(revision = 4))))
    }

    @Test fun doneWhenAndDescriptionsAreComparedTrimmed() {
        val mine = ticket("1").copy(description = "Old details", kind = "develop", doneWhen = "It builds", doneWhenKnown = true)
        val start = Kanban.draftOf(mine)
        // The computer kept Done when as one check per line; the user typed the same checks with spaces and blank lines.
        val newer = Kanban.draftOf(mine.copy(doneWhen = "It builds\nThe tests pass", description = "New details", revision = 4))
        val typed = start.copy(doneWhen = "  It builds \n\n The tests pass  ", description = "  New details\n")
        assertEquals(emptyList<String>(), Kanban.draftConflicts(start, typed, newer))
        // A Done when that differs after trimming still conflicts.
        assertEquals(listOf("done_when"), Kanban.draftConflicts(start, start.copy(doneWhen = " It builds \n The docs say so "), newer))
        // Spaces alone aren't a change on either side.
        assertEquals(emptyList<String>(), Kanban.draftConflicts(start, start.copy(description = " Old details "), newer))
    }

    @Test fun aNewTicketNamesItsAssigneeKindAndProject() {
        // A new ticket's title is kept to the desktop's 500 characters, as Edit keeps it.
        assertEquals(Kanban.TITLE_MAX, Kanban.createParams("x".repeat(600), "", "low", "todo", Kanban.REM).getString("title").length)
        assertEquals(500, Kanban.TITLE_MAX)
        val rem = Kanban.createParams(" Title ", "", "high", "todo", Kanban.REM, project = "p1")
        assertEquals("p1", rem.getString("project_id"))
        assertEquals("rem", rem.getString("scope")); assertEquals("Title", rem.getString("title")); assertEquals("todo", rem.getString("status"))
        assertFalse(rem.has("organization_id")); assertEquals("rem", rem.getString("assignee_id")); assertEquals("develop", rem.getString("type"))
        val juno = Kanban.createParams("T", "", "low", "backlog", "juno", kind = "research")
        assertEquals("juno", juno.getString("assignee_id")); assertEquals("backlog", juno.getString("status")); assertFalse(juno.has("project_id"))
        assertEquals("research", juno.getString("type"))
        assertFalse(Kanban.createParams("T", "", "low", "backlog", Kanban.UNASSIGNED).has("assignee_id"))
    }

    @Test fun readsSelfWork() {
        assertEquals(3, selfWork.settings.maxThreads)
        assertEquals(SelfWorkLimits(1, 6), selfWork.limits)
        assertEquals(2, selfWork.state.activeThreads)
        assertEquals(2, selfWork.report!!.ticketsAdded.size)
        assertEquals("done", selfWork.report!!.workDone.single().state)
        assertEquals("Idea", selfWork.report!!.duplicatesMerged.single().keptTitle)
        assertEquals("Research stopped", selfWork.report!!.notes.single().text)
    }

    @Test fun settingsSendOnlyWhatChangedAtTheKnownRevision() {
        val params = Kanban.settingsParams(selfWork.settings, maxThreads = 5)
        assertEquals(9L, params.getLong("expected_revision")); assertEquals(5, params.getInt("max_threads"))
        assertFalse(params.has("enabled")); assertFalse(params.has("auto_pull_backlog"))
        assertTrue(Kanban.settingsParams(selfWork.settings, autoPull = true).getBoolean("auto_pull_backlog"))
    }

    @Test fun retryBlockedTasksShowsFromDesktopsThatHaveItAndSendsOnlyItself() {
        // This test's desktop answer predates the switch: the phone shows none.
        assertNull(selfWork.settings.retryBlocked)
        fun parsed(value: Boolean) = (DesktopViews.parse(Kanban.SELF_WORK,
            JSONObject("""{"settings":{"enabled":true,"max_threads":2,"retry_blocked":$value,"revision":4},"limits":{},"state":{}}""")) as SelfWorkView).settings
        assertEquals(true, parsed(true).retryBlocked)
        assertEquals(false, parsed(false).retryBlocked)
        val off = Kanban.settingsParams(parsed(true), retryBlocked = false)
        assertFalse(off.getBoolean("retry_blocked")); assertEquals(4L, off.getLong("expected_revision"))
        assertFalse(off.has("auto_pull_backlog")); assertFalse(off.has("enabled"))
        assertFalse(Kanban.settingsParams(parsed(true), maxThreads = 3).has("retry_blocked"))
        assertTrue(Kanban.retryBlockedDetail(true).contains("blocked in the last 24 hours, at most twice each"))
        assertTrue(Kanban.retryBlockedDetail(false).startsWith("Off: Rem leaves its blocked tasks as they are"))
    }

    @Test fun autoApprovalIsHiddenFromOlderDesktopsAndAsksBeforeTurningOn() {
        // This test's desktop answer predates the setting: no switch, and the ticket isn't marked.
        assertNull(selfWork.settings.autoApprove)
        assertFalse(ticket("2").autoApproved)
        // A real desktop answer with it on, after research approved one idea on its own.
        val view = DesktopViews.parse(Kanban.SELF_WORK, JSONObject(javaClass.getResource("/desktop/selfwork-read-auto-approve.json")!!.readText())) as SelfWorkView
        assertEquals(true, view.settings.autoApprove)
        assertEquals(1, view.state.autoApprovedSession)
        val added = view.report!!.ticketsAdded.single()
        assertTrue(added.autoApproved); assertFalse(added.proposed)
        assertTrue(Kanban.reportHeadline(view.report).contains("1 auto-approved"))
        assertFalse(Kanban.reportHeadline(view.report).contains("to approve"))
        assertEquals("On: new ideas go to Backlog approved, marked Auto-approved, until self-work ends (1 this session). They wait in Backlog until you move them, or turn on backlog pulling.",
            Kanban.autoApproveDetail(view))
        val off = view.copy(settings = view.settings.copy(autoApprove = false))
        assertEquals("Off: ideas from Rem's research wait in Backlog for your approval.", Kanban.autoApproveDetail(off))
        assertTrue(Kanban.autoApproveDetail(view.copy(state = view.state.copy(boardEnabled = false))).startsWith("Needs the Kanban board"))
        val warning = Kanban.autoApproveWarning(off)
        assertTrue(warning.first().contains("for as long as self-work runs, without you reading them first"))
        assertFalse(warning.joinToString(" ").contains("a session,"))
        assertTrue(warning.last().contains("stay yours to decide"))
        // Turning it on carries the user's confirmation; turning it off doesn't need one.
        val on = Kanban.settingsParams(off.settings, autoApprove = true)
        assertTrue(on.getBoolean("auto_approve_proposals")); assertTrue(on.getBoolean("confirm_auto_approve"))
        val turnOff = Kanban.settingsParams(view.settings, autoApprove = false)
        assertFalse(turnOff.getBoolean("auto_approve_proposals")); assertFalse(turnOff.has("confirm_auto_approve"))
        assertFalse(Kanban.settingsParams(view.settings, maxThreads = 2).has("auto_approve_proposals"))
        // A ticket self-work approved is marked, and isn't a proposal waiting for the user.
        val marked = (DesktopViews.parse(Kanban.BOARD, JSONObject("""{"tickets":[{"ticket_id":"7","scope":"rem","key":"REM-7","title":"Voice","status":"backlog","auto_approved":true,"revision":1}]}""")) as KanbanBoard).tickets.single()
        assertTrue(marked.autoApproved); assertFalse(marked.proposed)
        assertTrue(Kanban.onBoard(marked))
    }

    @Test fun aProposalFromAPairedDesktopNamesItAndStillWaits() {
        val tickets = (DesktopViews.parse(Kanban.BOARD, JSONObject("""{"tickets":[
            {"ticket_id":"7","scope":"rem","key":"REM-7","title":"Voice","status":"backlog","proposed":true,"proposed_on":"Desk B","revision":1},
            {"ticket_id":"8","scope":"rem","key":"REM-8","title":"Local","status":"backlog","auto_approved":true,"revision":1}]}""")) as KanbanBoard).tickets
        val remote = tickets.first { it.id == "7" }
        assertEquals("Desk B", remote.proposedOn)
        assertTrue(remote.proposed); assertFalse(remote.autoApproved)
        assertTrue(Kanban.proposedOnNote(remote).contains("always waits for your approval"))
        assertFalse(Kanban.proposedOnNote(remote.copy(proposed = false)).contains("waits"))
        // A local pass, or an older desktop, names no other computer.
        assertEquals("", tickets.first { it.id == "8" }.proposedOn)
        val report = (DesktopViews.parse(Kanban.SELF_WORK, JSONObject("""{"report":{"tickets_added":[
            {"ticket_id":"7","title":"Voice","scope":"rem","proposed":true,"computer_name":"Desk B"}]}}""")) as SelfWorkView).report!!
        assertEquals("Desk B", report.ticketsAdded.single().computerName)
    }

    @Test fun aTicketThatViolatesDecisionsIsMarkedWithItsIdsAndReason() {
        val reason = "Violates decisions: D-4 (How are workflows written?): it mentions “toml workflows”."
        val parsed = (DesktopViews.parse(Kanban.BOARD, JSONObject("""{"tickets":[
            {"ticket_id":"8","scope":"rem","key":"REM-8","title":"TOML","status":"blocked","revision":2,"block_reason":"$reason",
             "violates_decisions":["D-4","D-7","D-9","D-11"],"violation_reason":"$reason"},
            {"ticket_id":"9","scope":"rem","key":"REM-9","title":"Docs","status":"todo","revision":1}]}""")) as KanbanBoard).tickets
        val marked = parsed.first { it.id == "8" }
        assertEquals(listOf("D-4", "D-7", "D-9", "D-11"), marked.violatesDecisions)
        assertEquals(reason, marked.violationReason)
        assertEquals("Violates D-4, D-7, D-9 +1", Kanban.violatesLine(marked))
        assertEquals(reason, Kanban.blockText(marked))
        // An older desktop sends no marker: nothing shows.
        val plain = parsed.first { it.id == "9" }
        assertTrue(plain.violatesDecisions.isEmpty()); assertEquals("", Kanban.violatesLine(plain))
    }

    @Test fun aGuardrailTicketCarriesItsTagAndOlderDesktopsSendNone() {
        val parsed = (DesktopViews.parse(Kanban.BOARD, JSONObject("""{"tickets":[
            {"ticket_id":"10","scope":"rem","key":"REM-10","title":"Test for the ruff rule","status":"backlog","revision":1,"type":"maintain","tags":["Guardrail"]},
            {"ticket_id":"11","scope":"rem","key":"REM-11","title":"Docs","status":"todo","revision":1}]}""")) as KanbanBoard).tickets
        val guarded = parsed.first { it.id == "10" }
        assertEquals(listOf("Guardrail"), guarded.tags); assertTrue(guarded.guardrail)
        val plain = parsed.first { it.id == "11" }
        assertTrue(plain.tags.isEmpty()); assertFalse(plain.guardrail)
    }

    @Test fun dailyCapIsHiddenFromOlderDesktopsAndSendsOnlyItsPercent() {
        // This test's desktop answer predates the cap: no row.
        assertNull(selfWork.settings.dailyCap)
        assertEquals("", selfWork.state.dailyAllowance)
        // The parts of a desktop answer with the cap on and no current usage reading.
        val view = DesktopViews.parse(Kanban.SELF_WORK, JSONObject("""{"settings":{"enabled":true,"max_threads":2,"auto_pull_backlog":false,"idle_minutes":15,
            "revision":4,"daily_allowance_percent":11},"limits":{"max_threads_min":1,"max_threads_max":16,"daily_allowance_percent_max":100},
            "state":{"mode":"waiting","detail":"","daily_allowance":{"cap_percent":11,"used_percent":2.5,"available":false,
            "message":"No current Claude Code usage reading, so self-work starts nothing new. Used today: about 2.5% of 11%."}}}""")) as SelfWorkView
        assertEquals(11, view.settings.dailyCap)
        assertEquals(100, view.limits.dailyCapMax)
        assertTrue(view.state.dailyAllowanceUnknown)
        assertTrue(view.state.dailyAllowance.startsWith("No current Claude Code usage reading"))
        assertTrue(Kanban.dailyCapDetail(view).contains("Your own use of that account while it runs counts too"))
        assertEquals("Off", Kanban.dailyCapLabel(0)); assertEquals("11%", Kanban.dailyCapLabel(11))
        val params = Kanban.settingsParams(view.settings, dailyCap = 12)
        assertEquals(12, params.getInt("daily_allowance_percent")); assertEquals(4L, params.getLong("expected_revision"))
        assertFalse(params.has("max_threads"))
        assertFalse(Kanban.settingsParams(view.settings, maxThreads = 3).has("daily_allowance_percent"))
        assertEquals(100, Kanban.settingsParams(view.settings, dailyCap = 250).getInt("daily_allowance_percent"))
        // A desktop without Allowance use turns the cap off at 0; with Daily cap chosen the row stops at 1%, as on the desktop.
        assertEquals(0, Kanban.dailyCapMin(view.settings))
        assertEquals(1, Kanban.dailyCapMin(view.settings.copy(allowanceMode = "daily")))
    }

    @Test fun allowanceUseIsOneChoiceAndPaceToResetShowsTheDesktopsLine() {
        // An older desktop has only the daily cap: no Allowance use choice.
        assertNull(selfWork.settings.allowanceMode)
        val view = DesktopViews.parse(Kanban.SELF_WORK, JSONObject("""{"settings":{"enabled":true,"max_threads":2,"auto_pull_backlog":false,"idle_minutes":15,
            "revision":9,"daily_allowance_percent":0,"rate_limit_percent":80,"allowance_mode":"pace","pace_aim_percent":95,"pace_lead_hours":4},
            "limits":{"max_threads_min":1,"max_threads_max":16,"daily_allowance_percent_max":100,"pace_aim_percent_min":1,"pace_aim_percent_max":100,"pace_lead_hours_max":24},
            "state":{"mode":"waiting","detail":"","allowance_pace":{"mode":"pace","state":"ahead","starts":0,
            "message":"Holding new work: Codex's weekly allowance is 60% used, 3.4% ahead of its pace line (56.6%). Next start around 18:20."}}}""")) as SelfWorkView
        assertEquals("pace", view.settings.allowanceMode)
        assertEquals(95, view.settings.paceAim); assertEquals(4, view.settings.paceLead)
        assertEquals(1, view.limits.paceAimMin); assertEquals(24, view.limits.paceLeadMax)
        assertTrue(view.state.paceHolding)
        assertTrue(view.state.allowancePace.startsWith("Holding new work: Codex's weekly allowance is 60% used"))
        assertTrue(Kanban.allowanceDetail("pace").contains("Running work and your own work are never held"))
        assertEquals("Rate limit use stops self-work at 80%, before the pace aim of 95%.", Kanban.paceRateWarning(view.settings, view.settings.rateLimitPercent))
        assertNull(Kanban.paceRateWarning(view.settings, 0))
        val chosen = Kanban.settingsParams(view.settings, allowanceMode = "daily")
        assertEquals("daily", chosen.getString("allowance_mode")); assertFalse(chosen.has("daily_allowance_percent"))
        assertFalse(Kanban.settingsParams(view.settings, allowanceMode = "weekly").has("allowance_mode"))
        assertEquals(100, Kanban.settingsParams(view.settings, paceAim = 120).getInt("pace_aim_percent"))
        // Any aim from 1 to 100: 50 gives self-work half the week, with no 80% floor.
        assertEquals(50, Kanban.settingsParams(view.settings, paceAim = 50).getInt("pace_aim_percent"))
        assertEquals(1, Kanban.settingsParams(view.settings, paceAim = 0).getInt("pace_aim_percent"))
        val half = DesktopViews.parse(Kanban.SELF_WORK, JSONObject("""{"settings":{"allowance_mode":"pace","pace_aim_percent":50},"limits":{},"state":{}}""")) as SelfWorkView
        assertEquals(50, half.settings.paceAim); assertEquals(1, half.limits.paceAimMin)
        assertEquals(24, Kanban.settingsParams(view.settings, paceLead = 30).getInt("pace_lead_hours"))
        // With room under the line, the line isn't a hold.
        val room = DesktopViews.parse(Kanban.SELF_WORK, JSONObject("""{"settings":{"allowance_mode":"pace"},"limits":{},
            "state":{"allowance_pace":{"mode":"pace","state":"room","starts":2,"message":"Pacing Codex's weekly allowance: 40% used, line 48.5%. Up to 2 tasks can start."}}}""")) as SelfWorkView
        assertFalse(room.state.paceHolding)
    }

    @Test fun selfWorkAccountsComeFromTheDesktopAndSendOneProvidersChange() {
        // An older desktop sends no rows, so the phone shows no Accounts group.
        assertTrue(selfWork.accounts.isEmpty())
        val view = DesktopViews.parse(Kanban.SELF_WORK, JSONObject("""{"settings":{"enabled":true,"max_threads":2,"auto_pull_backlog":false,"idle_minutes":15,
            "revision":6,"provider_accounts":{"claude_code":"gone"}},"limits":{"max_threads_min":1,"max_threads_max":16},"state":{"mode":"waiting","detail":""},
            "accounts":[{"provider":"claude_code","label":"Claude Code","choice":"gone","rem_setting":"auto","rem_setting_label":"Choose by usage","accounts":["home","work"]},
            {"provider":"","label":"Nameless","choice":"","accounts":[]}]}""")) as SelfWorkView
        val row = view.accounts.single()
        assertEquals("Claude Code", row.label); assertEquals(listOf("home", "work"), row.accounts)
        assertEquals(listOf("" to "Rem’s setting (Choose by usage)", "@default" to "Default sign-in", "auto" to "Choose by usage", "home" to "home",
            "work" to "work", "gone" to "gone (removed)"), Kanban.accountChoices(row))
        assertEquals("gone (removed)", Kanban.accountLabel(row))
        assertEquals("Rem’s setting (Choose by usage)", Kanban.accountLabel(row.copy(choice = "")))
        val params = Kanban.accountParams(view.settings, "claude_code", "@default")
        assertEquals(6L, params.getLong("expected_revision"))
        assertEquals("@default", params.getJSONObject("provider_accounts").getString("claude_code"))
        assertEquals(1, params.getJSONObject("provider_accounts").length())
        assertFalse(params.has("max_threads"))
    }

    @Test fun statusSaysWhatRemIsDoing() {
        assertEquals("Working in 2 of 2 threads", Kanban.status(selfWork.copy(state = selfWork.state.copy(threadLimit = 2))))
        assertEquals("2 threads working. 4 to-dos left.", Kanban.status(selfWork.copy(state = selfWork.state.copy(detail = "2 threads working. 4 to-dos left."))))
        assertEquals("Self-work is off", Kanban.status(selfWork.copy(settings = selfWork.settings.copy(enabled = false))))
        assertEquals("Starts after 15 minutes without a message from you", Kanban.status(selfWork.copy(state = selfWork.state.copy(mode = "waiting"))))
        assertEquals("Waiting for Raticode to connect.", Kanban.status(selfWork.copy(state = selfWork.state.copy(mode = "paused", detail = "Waiting for Raticode to connect."))))
        assertEquals("Self-work is off", Kanban.status(selfWork.copy(state = selfWork.state.copy(mode = "off"))))
    }

    @Test fun reportHeadlineFollowsTheLatestOutcomeEvenWhenTheThreadChanges() {
        val report = SelfWorkReport("", "", true, "", emptyList(), emptyList())
        val states = listOf("blocked", "still_blocked", "unblocked", "done")
        val work = states.mapIndexed { i, state -> ReportWork("a", "Sign in", state, "", "thread-$i", "") }
        assertEquals(listOf("1 needs you", "1 needs you", "", "1 done"),
            work.indices.map { Kanban.reportHeadline(report.copy(workDone = work.take(it + 1))) })
        val thread = ReportWork("", "Research", "still_blocked", "", "a", "")
        assertEquals("1 needs you", Kanban.reportHeadline(report.copy(workDone = listOf(thread))))
        assertEquals("1 researched", Kanban.reportHeadline(report.copy(workDone = listOf(thread, thread.copy(state = "researched")))))
    }

    @Test fun reportHeadlineOnlyWhenThereIsSomethingNew() {
        assertEquals("2 tickets added · 1 to approve · 1 done · 1 merged", Kanban.reportHeadline(selfWork.report))
        assertEquals("", Kanban.reportHeadline(selfWork.report!!.copy(unseen = false)))
        assertEquals("", Kanban.reportHeadline(null))
        assertEquals("", Kanban.reportHeadline(SelfWorkReport("", "", true, "Nothing to report yet.", emptyList(), emptyList())))
        assertEquals("Only a note", Kanban.reportHeadline(SelfWorkReport("", "", true, "", emptyList(), emptyList(), notes = listOf(ReportNote("Only a note\nmore", "")))))
    }

    @Test fun aShortActionAnswerDoesNotReplaceTheScreen() {
        assertTrue(Kanban.isShortAnswer(Kanban.BOARD, JSONObject().put("message", "ok")))
        assertFalse(Kanban.isShortAnswer(Kanban.BOARD, boardJson))
        assertTrue(Kanban.isShortAnswer(Kanban.SELF_WORK, JSONObject()))
        assertFalse(Kanban.isShortAnswer(Kanban.SELF_WORK, selfJson))
        assertFalse(Kanban.isShortAnswer("rem.home", JSONObject()))
    }

    @Test fun everyOpIsKnownAndActionsRefreshTheirScreen() {
        assertTrue(Kanban.READS.all { it in DesktopViews.READS })
        assertTrue(Kanban.ACTIONS.all { it in DesktopViews.ACTIONS })
        assertEquals(Kanban.BOARD, DesktopViews.key(Kanban.TICKET, JSONObject()))
        assertEquals(Kanban.SELF_WORK, DesktopViews.key(Kanban.SETTINGS, JSONObject()))
        assertEquals(Kanban.SELF_WORK, DesktopViews.key(Kanban.SEEN, JSONObject()))
    }

    @Test fun overviewSaysWhetherTheDesktopHasIt() {
        assertTrue((DesktopViews.parse("overview", JSONObject().put("kanban", true)) as DesktopOverview).kanban)
        assertFalse((DesktopViews.parse("overview", JSONObject()) as DesktopOverview).kanban)
        // An older desktop has the board but no ticket history; the phone says so instead of asking.
        assertTrue((DesktopViews.parse("overview", JSONObject().put("kanban", true).put("kanban_comments", true)) as DesktopOverview).kanbanComments)
        assertFalse((DesktopViews.parse("overview", JSONObject().put("kanban", true)) as DesktopOverview).kanbanComments)
    }

    @Test fun aTicketsHistoryIsReadByItsBoardId() {
        val rem = Kanban.timelineParams("1")
        // A desktop from before Organizations was removed also needs scope rem.
        assertEquals("rem", rem.getString("scope")); assertEquals("1", rem.getString("ticket_id")); assertFalse(rem.has("organization_id"))
        assertTrue(Kanban.TIMELINE in DesktopViews.READS)
        // Each ticket's history is its own screen, so two tickets never share a cached answer.
        assertEquals("kanban.timeline:1", DesktopViews.key(Kanban.TIMELINE, rem))
        assertEquals("kanban.timeline:2", DesktopViews.key(Kanban.TIMELINE, Kanban.timelineParams("2")))
        val comment = Kanban.commentParams(ticket("5"), "  Check the CSV path  ")
        assertEquals("comment", comment.getString("action")); assertEquals("Check the CSV path", comment.getString("body"))
        assertTrue(Kanban.isComment(Kanban.TICKET, comment))
        assertFalse(Kanban.isComment(Kanban.TICKET, Kanban.moveParams(ticket("1"), "todo")))
        assertEquals(Kanban.BOARD, DesktopViews.key(Kanban.TICKET, comment))
    }

    @Test fun readsARealTicketHistoryFromTheDesktop() {
        // Written by the desktop's own kanban.timeline handler for a ticket that reached review, then blocked on its checks.
        val json = JSONObject(javaClass.getResource("/desktop/kanban-timeline.json")!!.readText())
        val history = DesktopViews.parse(Kanban.timelineKey(Kanban.timelineParams("x")), json) as TicketTimeline
        assertEquals("blocked", history.ticket!!.status); assertTrue(history.canComment)
        assertEquals(listOf("Work complete, moved to In review", "Blocked: review checks failed", ""), history.comments.map { it.title })
        val blocked = history.comments[1]
        assertEquals("bad", Kanban.tone(blocked)); assertEquals("In review → Blocked", Kanban.move(blocked))
        assertEquals("0 of 2 checks passed", Kanban.checksLine(blocked.checks))
        assertEquals("README still names the old flag.", blocked.details)
        assertEquals("review", Kanban.tone(history.comments[0])); assertTrue(history.comments[0].threadId.isNotBlank())
        val mine = history.comments.last()
        assertEquals("user", mine.author); assertEquals("You", mine.authorName); assertEquals("note", Kanban.tone(mine)); assertEquals("", Kanban.headline(mine))
    }

    @Test fun aTicketsEvidenceListsFileTilesThatOpenThroughTheTicket() {
        val json = JSONObject("""{"ticket":{"ticket_id":"1","scope":"rem","title":"Mine","status":"in_review","revision":3},"comments":[],
            "earlier":0,"can_comment":true,"evidence_files":[
              {"id":"aa","name":"after fix.png","size":2048,"href":"/p/shots/after fix.png","at":"2026-11-28T10:05:00Z","author":"Worker","missing":false},
              {"id":"bb","name":"check.log","size":9,"href":"/p/check.log","at":"2026-11-28T10:00:00Z","author":"Reviewer","missing":true},
              {"id":"cc","name":"site","size":0,"href":"https://raticode.dev","at":"","author":"Worker"},
              {"name":"no id","size":1,"href":"/p/x.txt"}]}""")
        val history = DesktopViews.parse(Kanban.timelineKey(Kanban.timelineParams("/1")), json) as TicketTimeline
        // File links with an ID only, in the desktop's order (newest first); web pages get no tile.
        val files = history.evidence!!
        assertEquals(listOf("after fix.png", "check.log"), files.map { it.name })
        assertEquals(ChatLink.File("/p/shots/after fix.png", "after fix.png"), files[0].link)
        assertFalse(files[0].missing); assertTrue(files[1].missing)
        assertEquals("Reviewer · 5 min ago", Kanban.evidenceLine(files[1], "5 min ago"))
        // A tap names the ticket and the file's ID; the desktop checks the link against that ticket's evidence.
        val source = Kanban.evidenceSource(ticket("1"), files[0])!!
        assertEquals("ticket", source.kind); assertNull(source.threadId); assertEquals("aa", source.messageId)
        assertEquals(mapOf("ticket_id" to "1", "scope" to "rem"), source.ticket)
        assertNull(LinkSource.evidence("", "aa")); assertNull(LinkSource.evidence("x".repeat(129), "aa"))
        // A desktop with no files yet sends an empty list; an older one sends none, so the phone shows no Evidence.
        assertEquals(emptyList<TicketEvidence>(), Kanban.parseTimeline(JSONObject().put("evidence_files", org.json.JSONArray())).evidence)
        assertNull(Kanban.parseTimeline(JSONObject()).evidence)
        assertNull(Kanban.parseTimeline(JSONObject(javaClass.getResource("/desktop/kanban-timeline.json")!!.readText())).evidence)
    }

    @Test fun historyEntriesHaveHeadlinesAndChecksLines() {
        val moved = TicketComment("1", "", "system", "", "status", "", "", "", "blocked", "todo", emptyList())
        assertEquals("Moved to To do", Kanban.headline(moved)); assertEquals("idle", Kanban.tone(moved))
        assertEquals("All 2 checks passed", Kanban.checksLine(listOf(TicketCheck("a", "pass"), TicketCheck("b", "pass"))))
        assertEquals("The check passed", Kanban.checksLine(listOf(TicketCheck("a", "pass"))))
        assertEquals("", Kanban.checksLine(emptyList()))
        val empty = Kanban.parseTimeline(JSONObject())
        assertNull(empty.ticket); assertTrue(empty.comments.isEmpty()); assertTrue(empty.canComment)
    }

    @Test fun defaultsSurviveAnEmptyAnswer() {
        val empty = DesktopViews.parse(Kanban.SELF_WORK, JSONObject()) as SelfWorkView
        assertFalse(empty.settings.enabled); assertEquals(1, empty.settings.maxThreads); assertNull(empty.report)
        assertEquals(15, empty.settings.idleMinutes)
    }

    @Test fun aPausedTicketCanOnlyGoBackToInProgressWhichResumesIt() {
        val json = JSONObject("""{"tickets":[{"ticket_id":"7","scope":"rem","key":"REM-7","title":"Held","status":"blocked","revision":2,
            "running":false,"paused":"priority","block_reason":"Paused so your own work could run first."}]}""")
        val paused = (DesktopViews.parse(Kanban.BOARD, json) as KanbanBoard).tickets.single()
        assertEquals("priority", paused.paused)
        assertFalse(paused.running)
        assertTrue((Kanban.move(paused, "running") as Kanban.Move.Allowed).pull)
        for (column in listOf("todo", "backlog", "done")) assertTrue(Kanban.move(paused, column) is Kanban.Move.Refused)
        // An older desktop sends no paused field.
        assertEquals("", ticket("1").paused)
        assertEquals("Paused for your work", RunPause.label(paused.paused))
    }

    @Test fun anOlderDesktopHasNoWindowsAndItsSwitchIsTheSavedOne() {
        assertNull(selfWork.schedule)
        assertTrue(selfWork.settings.savedEnabled)
        assertNull(Kanban.windowNote(selfWork))
        val off = DesktopViews.parse(Kanban.SELF_WORK, JSONObject(selfJson.toString()).apply { getJSONObject("settings").put("enabled", false) }) as SelfWorkView
        assertFalse(off.settings.savedEnabled)
        assertNull(Kanban.windowNote(off))
    }

    @Test fun readsTimedWindowsAndTheLastPeriod() {
        val json = JSONObject(selfJson.toString()).apply {
            getJSONObject("settings").put("saved_enabled", false)
            put("schedule", JSONObject("""{"timezone":"Asia/Irkutsk",
                "active":{"id":"w1","start_at":"2026-11-12T03:00:00Z","end_at":"2026-11-12T11:00:00Z","until":"","timezone":"Asia/Irkutsk",
                  "after_end":"restore","wait_for_idle":false,"label":"Until 7:00 PM today (Asia/Irkutsk)",
                  "end_label":"7:00 PM Thu 12 Nov (Asia/Irkutsk)","after_label":"then back to off"},
                "upcoming":[{"id":"w2","start_at":"2026-11-12T15:00:00Z","end_at":null,"until":"running_done","timezone":"Asia/Irkutsk",
                  "after_end":"off","wait_for_idle":true,"label":"From 11:00 PM","end_label":"when 2 running tasks finish","after_label":"then off"},
                  {"label":"no id"}],
                "last_period":{"id":"p1","started_at":"2026-11-11T01:00:00Z","ended_at":"2026-11-11T03:00:00Z","ended_by":"user",
                  "summary":"Started 3 tasks, finished 2, proposed 1 ticket.","message_id":"self-work-period-p1"}}"""))
        }
        val view = DesktopViews.parse(Kanban.SELF_WORK, json) as SelfWorkView
        assertTrue(view.settings.enabled); assertFalse(view.settings.savedEnabled)
        val schedule = view.schedule!!
        assertEquals("Asia/Irkutsk", schedule.timezone)
        val active = schedule.active!!
        assertEquals("Until 7:00 PM today (Asia/Irkutsk)", active.label)
        assertEquals("Ends 7:00 PM Thu 12 Nov (Asia/Irkutsk), then back to off", Kanban.windowDetail(active, 15))
        assertEquals("On for this window; goes back to off after it.", Kanban.windowNote(view))
        assertEquals("On for this window; stays on after it.", Kanban.windowNote(view.copy(schedule = schedule.copy(active = active.copy(afterEnd = "on")))))
        // A window without an id is left out; a condition window has no end time.
        val next = schedule.upcoming.single()
        assertEquals("", next.endAt); assertEquals("running_done", next.until)
        assertEquals("Ends when 2 running tasks finish, then off · Waits for 15 quiet minutes first", Kanban.windowDetail(next, 15))
        val period = schedule.lastPeriod!!
        assertEquals("self-work-period-p1", period.messageId)
        assertEquals("Turned off", Kanban.periodEnd(period))
        assertEquals("Its window ended", Kanban.periodEnd(period.copy(endedBy = "window")))
        // Self-work off with its switch off: nothing to note.
        assertNull(Kanban.windowNote(view.copy(settings = view.settings.copy(enabled = false))))
    }

    @Test fun windowsTakeEndNowAndCancelOnlyFromADesktopThatSaysSo() {
        val window = """{"id":"w1","start_at":"2026-11-12T03:00:00Z","end_at":"2026-11-12T11:00:00Z","label":"Until 7 PM"}"""
        val older = DesktopViews.parse(Kanban.SELF_WORK, JSONObject(selfJson.toString()).put("schedule", JSONObject("""{"active":$window}"""))) as SelfWorkView
        assertFalse(older.schedule!!.cancellable)
        val newer = DesktopViews.parse(Kanban.SELF_WORK, JSONObject(selfJson.toString())
            .put("schedule", JSONObject("""{"active":$window,"cancellable":true}"""))) as SelfWorkView
        assertTrue(newer.schedule!!.cancellable)
        val params = Kanban.cancelWindowParams(newer.schedule!!.active!!)
        assertEquals("""{"action":"cancel","window_id":"w1"}""", params.toString())
        assertTrue(Kanban.WINDOW in Kanban.ACTIONS)
        // Its answer is the self-work view, kept under the same key as a read.
        assertEquals(Kanban.SELF_WORK, DesktopViews.key(Kanban.WINDOW, params))
    }

    @Test fun readsTheLimitsAndStepsThem() {
        // An older desktop has no token limits: no Limits group.
        assertNull(selfWork.settings.sessionTokenLimit)
        val json = JSONObject(selfJson.toString()).apply {
            getJSONObject("settings").put("session_token_limit", 1_500_000).put("daily_token_limit", 5_000_000_000L).put("rate_limit_percent", 83)
            getJSONObject("limits").put("token_limit_max", 1_000_000_000_000L).put("rate_limit_percent_max", 100)
            getJSONObject("state").put("limit_reason", "Self-work used 1.5M tokens this session.")
        }
        val view = DesktopViews.parse(Kanban.SELF_WORK, json) as SelfWorkView
        assertEquals(1_500_000L, view.settings.sessionTokenLimit)
        assertEquals(5_000_000_000L, view.settings.dailyTokenLimit)
        assertEquals(83, view.settings.rateLimitPercent)
        assertEquals(1_000_000_000_000L, view.limits.tokenLimitMax)
        assertEquals("Self-work used 1.5M tokens this session.", view.state.limitReason)
        assertEquals("1.5M", Kanban.tokenLabel(1_500_000)); assertEquals("250k", Kanban.tokenLabel(250_000)); assertEquals("0", Kanban.tokenLabel(0))
        // A number set on the computer steps to its neighbours; past the last step + does nothing, and − stops at 0.
        assertEquals(2_000_000L, Kanban.tokenStep(1_500_000, up = true)); assertEquals(1_000_000L, Kanban.tokenStep(1_500_000, up = false))
        assertEquals(5_000_000_000L, Kanban.tokenStep(5_000_000_000L, up = true)); assertEquals(1_000_000_000L, Kanban.tokenStep(5_000_000_000L, up = false))
        assertEquals(0L, Kanban.tokenStep(0, up = false)); assertEquals(100_000L, Kanban.tokenStep(0, up = true))
        assertEquals(250_000L, Kanban.tokenStep(100_000, up = true, max = 300_000)); assertEquals(250_000L, Kanban.tokenStep(250_000, up = true, max = 300_000))
        assertEquals(85, Kanban.rateStep(83, up = true)); assertEquals(80, Kanban.rateStep(83, up = false)); assertEquals(75, Kanban.rateStep(80, up = false))
        assertEquals(100, Kanban.rateStep(100, up = true)); assertEquals(0, Kanban.rateStep(0, up = false))
        val params = Kanban.settingsParams(view.settings, sessionTokens = 2_000_000, dailyTokens = 0, rateLimit = 85)
        assertEquals(2_000_000L, params.getLong("session_token_limit")); assertEquals(0L, params.getLong("daily_token_limit"))
        assertEquals(85, params.getInt("rate_limit_percent")); assertEquals(9L, params.getLong("expected_revision"))
    }

    @Test fun readsWhenSelfWorkStopsAndBuildsTheEditorsParams() {
        // An older desktop sends no stop: the page offers no stop condition.
        assertNull(selfWork.stop)
        val json = JSONObject(selfJson.toString()).put("stop", JSONObject("""{"revision":4,"active":true,
            "condition":"REM-205 to REM-212 are done","no_later_than":"2026-11-21T05:00:00+00:00",
            "no_later_than_label":"12:00 AM tomorrow (America/New_York)","timezone":"America/New_York",
            "label":"Stops when “REM-205 to REM-212 are done”, or at 12:00 AM tomorrow (America/New_York) at the latest",
            "judgment":{"met":false,"evidence":"REM-210 is still in review.","at":"2026-11-21T01:40:00+00:00","at_label":"8:40 PM today (America/New_York)"},
            "judging":false,"judge_failed":false,"stopped":null,
            "last":{"condition":"REM-3 is done","no_later_than":null,"no_later_than_label":"","stopped_by":"done_when","ended_by":"done_when",
              "ended_at":"2026-11-20T20:00:00+00:00","judgment":{"met":true,"evidence":"REM-3 is done.","at_label":"3:00 PM today"}}}"""))
        val stop = (DesktopViews.parse(Kanban.SELF_WORK, json) as SelfWorkView).stop!!
        assertTrue(stop.active); assertEquals(4, stop.revision)
        assertEquals("REM-205 to REM-212 are done", stop.condition)
        assertEquals("Last check 8:40 PM today (America/New_York): not met. REM-210 is still in review.", Kanban.stopJudgmentLine(stop))
        assertEquals("Checking the condition now…", Kanban.stopJudgmentLine(stop.copy(judging = true)))
        assertEquals("Not checked yet: Rem checks it after each self-work task finishes. The last check failed; Rem tries again in 10 minutes.",
            Kanban.stopJudgmentLine(stop.copy(judgment = null, judgeFailed = true)))
        assertEquals("Stopped: “REM-3 is done” was met. REM-3 is done.", Kanban.lastStopLine(stop.last!!))
        assertEquals("Self-work ended before “REM-3 is done” was met.", Kanban.lastStopLine(stop.last!!.copy(stoppedBy = "")))
        assertEquals("Its stop condition was met", Kanban.periodEnd(SelfWorkPeriod("p", "", "", "done_when", "", "")))
        // Save: the condition, a clock time the desktop resolves, and the revision the edit began from.
        val saved = Kanban.stopParams(stop, "  REM-1 is done ", "23:30", "tomorrow")
        assertEquals(4, saved.getLong("expected_revision"))
        assertEquals("REM-1 is done", saved.getString("condition"))
        assertEquals("""{"time":"23:30","day":"tomorrow"}""", saved.getJSONObject("no_later_than").toString())
        assertFalse(Kanban.stopParams(stop, "x", "", "").has("no_later_than"))
        val initial = stop.copy(revision = 0, active = false, condition = "", noLaterThan = "")
        assertEquals("""{"time":"00:00"}""", Kanban.stopParams(initial, "x", "00:00", "").getJSONObject("no_later_than").toString())
        assertTrue(Kanban.stopParams(initial, "x", "", "").isNull("no_later_than"))
        assertEquals(0L, Kanban.stopParams(initial, "x", "", "").getLong("expected_revision"))
        assertEquals("both", Kanban.clearStopParams(stop).getString("clear"))
        assertTrue(Kanban.validClock("7:05")); assertTrue(Kanban.validClock("23:59"))
        assertFalse(Kanban.validClock("24:00")); assertFalse(Kanban.validClock("7pm"))
        assertTrue(Kanban.STOP in Kanban.ACTIONS)
        assertEquals(Kanban.SELF_WORK, DesktopViews.key(Kanban.STOP, JSONObject()))
    }

    @Test fun anEmptyScheduleShowsNothing() {
        val view = DesktopViews.parse(Kanban.SELF_WORK, JSONObject(selfJson.toString())
            .put("schedule", JSONObject().put("active", JSONObject.NULL).put("upcoming", org.json.JSONArray()).put("last_period", JSONObject.NULL))) as SelfWorkView
        val schedule = view.schedule!!
        assertTrue(schedule.isEmpty)
        assertNull(schedule.active)
    }

    @Test fun selfWorkSaysHowManyTasksArePaused() {
        val json = JSONObject(selfJson.toString()).apply {
            getJSONObject("state").put("paused_threads", 2).put("paused_for_you", 1)
        }
        val view = DesktopViews.parse(Kanban.SELF_WORK, json) as SelfWorkView
        assertEquals(2, view.state.pausedThreads)
        assertEquals(1, view.state.pausedForYou)
        assertEquals(0, selfWork.state.pausedThreads)
    }

    @Test fun aTicketShowsWhatItWaitsForAndTheNoticeWhenOneWasCancelled() {
        // Written by the desktop's phone handler: Starter workflows waits for a To do ticket and a Done one; Trigger gallery for a cancelled one.
        val real = DesktopViews.parse(Kanban.BOARD, JSONObject(javaClass.getResource("/desktop/kanban-board-waits.json")!!.readText())) as KanbanBoard
        val starters = real.tickets.first { it.title == "Starter workflows" }
        assertEquals(listOf("REM-1" to "todo", "REM-2" to "done"), starters.waitsFor.map { it.key to it.status })
        assertTrue(starters.waiting); assertEquals("", starters.waitNotice)
        assertEquals("Waits for: Polling triggers", Kanban.waitsLine(starters))
        val gallery = real.tickets.first { it.title == "Trigger gallery" }
        assertTrue(gallery.waitNotice.startsWith("REM-3 “Old plan” was cancelled"))
        val first = real.tickets.first { it.title == "Polling triggers" }
        assertEquals("", Kanban.waitsLine(first)); assertFalse(first.waiting)
        // The picker offers the same board's tickets, not itself or ones already listed; the edit replaces the whole list.
        assertEquals(listOf("REM-5"), Kanban.waitChoices(real, starters).map { it.key })
        val params = Kanban.waitsParams(starters, starters.waitsFor.map { it.id } - starters.waitsFor.first().id)
        assertEquals("edit", params.getString("action")); assertEquals("rem", params.getString("scope"))
        assertEquals(starters.revision, params.getLong("expected_revision"))
        assertEquals(listOf(starters.waitsFor[1].id), (0 until params.getJSONArray("waits_for").length()).map { params.getJSONArray("waits_for").getString(it) })
        assertTrue(Kanban.canEditWaits(starters))
        assertFalse(Kanban.canEditWaits(starters.copy(status = "done")))
        assertTrue(Kanban.canEditWaits(starters.copy(running = true)))
    }

    @Test fun anOlderDesktopsTicketWaitsForNothingAndBadKeysAreDropped() {
        val old = DesktopViews.parse(Kanban.BOARD, JSONObject("""{"tickets":[{"ticket_id":"1","scope":"rem","key":"REM-1","title":"Old","status":"todo"},
            {"ticket_id":"2","scope":"rem","key":"REM-2","title":"New","status":"todo","waiting":true,
             "waits_for":[{"ticket_id":"1","key":"REM-1","title":"Old","status":"todo"},{"ticket_id":"9","key":"<b>x","title":"Odd","status":"removed"},{"key":"REM-3"}]}]}""")) as KanbanBoard
        assertEquals(emptyList<TicketWait>(), old.tickets.first { it.id == "1" }.waitsFor)
        assertEquals(listOf("REM-1", ""), old.tickets.first { it.id == "2" }.waitsFor.map { it.key })
        assertEquals("Waits for: Old and 1 more", Kanban.waitsLine(old.tickets.first { it.id == "2" }))
    }

    @Test fun readsSelfWorkObjectivesAndTheObjectiveEachTicketServes() {
        // An older desktop sends no objectives block, and the page shows no card.
        assertNull(selfWork.objectives)
        // The view as rem_self_work.py sends it: rem_objectives.view() with the prompt list beside it. The done one comes
        // first here so the phone's open-first order shows.
        val json = JSONObject(selfJson.toString()).put("objectives", JSONObject("""{"revision":6,"updated_at":"2026-11-24T10:00:00+00:00","offset":0,
            "total":2,"open":1,"done":1,"stale":0,
            "items":[
              {"id":"a1b2c3d4e5f6","text":"Bolster existing logic","done_when":"Every board read has a test","done":true,"done_by":"rem",
               "done_evidence":"REM-40 and REM-41 landed with tests.","created_by":"rem","source":"self_work","created_at":"2026-11-24T08:00:00+00:00"},
              {"id":"0f9e8d7c6b5a","text":"Improve UX quality","done_when":"The phone shows objectives","done":false,"created_by":"user",
               "source":"user","created_at":"2026-11-24T09:00:00+00:00"}],
            "prompt":[{"id":"0f9e8d7c6b5a","text":"Improve UX quality","done":false,"done_when":"The phone shows objectives"}]}"""))
        val objectives = (DesktopViews.parse(Kanban.SELF_WORK, json) as SelfWorkView).objectives!!
        assertEquals(listOf("Improve UX quality", "Bolster existing logic"), objectives.items.map { it.text })
        val (open, done) = objectives.items
        assertFalse(open.done); assertEquals("The phone shows objectives", open.doneWhen)
        assertTrue(done.done); assertEquals("rem", done.doneBy); assertEquals("REM-40 and REM-41 landed with tests.", done.doneEvidence); assertFalse(done.stale)
        assertEquals("1/2", Kanban.objectivesCount(objectives))
        assertEquals(2, objectives.current.size); assertTrue(objectives.staleItems.isEmpty())
        assertEquals("Done when: The phone shows objectives", Kanban.objectiveDetails(open))
        assertEquals("Done when: Every board read has a test\nRem checked it off: REM-40 and REM-41 landed with tests.\nWritten by Rem.", Kanban.objectiveDetails(done))
        assertEquals("Open-ended: no finish line, so Rem never checks it off.\nYou checked it off.\nStale: done in an earlier self-work session, so it doesn't count toward this one.",
            Kanban.objectiveDetails(open.copy(doneWhen = "", done = true, doneBy = "user", stale = true, createdBy = "user")))
        // Nothing current: the desktop's empty text, which knows whether earlier sessions finished some.
        val none = SelfWorkObjectives(emptyList(), 0, 0, 0, 0)
        assertEquals("", Kanban.objectivesCount(none))
        assertEquals("None yet. When self-work starts with none, Rem writes its own, each with a finish line.", Kanban.objectivesEmpty(none))
        val onlyStale = SelfWorkObjectives(listOf(done.copy(stale = true)), 0, 0, 1, 1)
        assertEquals("None for this session yet.", Kanban.objectivesEmpty(onlyStale))
        assertTrue(onlyStale.current.isEmpty()); assertEquals(1, onlyStale.staleItems.size)

        // The board: one ticket advances an objective, one self-work leaves while objectives are open.
        val tickets = (DesktopViews.parse(Kanban.BOARD, JSONObject("""{"tickets":[
            {"ticket_id":"1","scope":"rem","key":"REM-1","title":"Objectives on the phone","status":"todo","revision":1,
             "objective":{"id":"0f9e8d7c6b5a","text":"Improve UX quality"},"objective_left":""},
            {"ticket_id":"2","scope":"rem","key":"REM-2","title":"Rename a setting","status":"backlog","revision":1,"objective":null,
             "objective_left":"It doesn't advance an open self-work objective, so self-work leaves it where it is. It renames a label."},
            {"ticket_id":"3","scope":"rem","key":"REM-3","title":"Shipped","status":"done","revision":1,"objective":{"id":"0f9e8d7c6b5a","text":"Improve UX quality"}},
            {"ticket_id":"4","scope":"rem","key":"REM-4","title":"Older desktop","status":"todo","revision":1}]}""")) as KanbanBoard).tickets
        val serves = Kanban.objectiveLine(tickets[0])!!
        assertFalse(serves.off); assertEquals("Improve UX quality", serves.short)
        assertEquals("Advances the self-work objective “Improve UX quality”.", Kanban.objectivePageText(serves))
        val left = Kanban.objectiveLine(tickets[1])!!
        assertTrue(left.off); assertEquals("Not on an objective: self-work leaves it", left.short)
        assertEquals("It doesn't advance an open self-work objective, so self-work leaves it where it is. It renames a label. Move it to In progress to start it anyway.",
            Kanban.objectivePageText(left))
        // A done ticket and one from an older desktop say nothing about objectives.
        assertNull(Kanban.objectiveLine(tickets[2])); assertNull(Kanban.objectiveLine(tickets[3]))
    }
}
