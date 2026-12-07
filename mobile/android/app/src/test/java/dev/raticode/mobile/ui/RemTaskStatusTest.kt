package dev.raticode.mobile.ui

import dev.raticode.mobile.live.RemRun
import dev.raticode.mobile.live.RemSchedule
import dev.raticode.mobile.live.RemSleep
import dev.raticode.mobile.live.RemTask
import dev.raticode.mobile.ui.RemTaskStatus.Kind
import dev.raticode.mobile.ui.RemTaskStatus.Tone
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.ZoneId
import java.time.ZonedDateTime
import java.util.Locale

/** A task's status, color family and group match the desktop's lib/remHome.js taskActivity and groupTasks. */
class RemTaskStatusTest {
    private val stamp: (String, Boolean) -> String = { value, past -> if (past) "at $value" else "on $value" }
    private fun run(state: String, needsUser: Boolean = true, acknowledged: Boolean = false, summary: String = "") =
        RemRun("r-$state", state, "2026-11-09T10:00:00+00:00", "2026-11-09T11:00:00+00:00", summary, needsUser, acknowledged, "", "")
    private fun task(id: String, state: String = "enabled", active: RemRun? = null, last: RemRun? = null, next: String = "", type: String = "errand") =
        RemTask(id, id, type, state, 1, RemSchedule("once", "", "", emptyList(), 0), next, "", active, last)
    private fun activity(task: RemTask) = RemTaskStatus.activity(task, stamp)

    @Test fun runStatesUseTheDesktopsWordsAndTones() {
        assertEquals(RemTaskStatus.RunInfo("Working", Tone.ACTIVE, active = true, spinning = true), RemTaskStatus.run("executing"))
        assertEquals("Waiting to start", RemTaskStatus.run("queued").label)
        assertFalse(RemTaskStatus.run("queued").spinning)
        assertEquals("Checking the work", RemTaskStatus.run("verifying").label)
        assertEquals("Fixing what the check found", RemTaskStatus.run("repairing").label)
        assertEquals(Tone.ATTENTION, RemTaskStatus.run("blocked").tone)
        assertEquals("Needs you", RemTaskStatus.run("blocked").label)
        // Blocked without a question for the user couldn't finish, in the danger color.
        assertEquals(RemTaskStatus.RunInfo("Couldn't finish", Tone.DANGER, active = false, spinning = false), RemTaskStatus.run("blocked", needsUser = false))
        assertEquals("Didn't finish", RemTaskStatus.run("failed").label)
        assertEquals(Tone.DANGER, RemTaskStatus.run("failed").tone)
        assertEquals("Stopped", RemTaskStatus.run("cancelled").label)
        assertEquals("Result unclear", RemTaskStatus.run("outcome_unknown").label)
        assertEquals(Tone.SUCCESS, RemTaskStatus.run("succeeded").tone)
        assertEquals("Status unavailable", RemTaskStatus.run("something_new").label)
    }

    @Test fun aSleepingWorkerReadsAsTheDesktopSaysIt() {
        val sleep = RemSleep("CI run 4294", "2026-11-11T02:45:00+00:00", 2, 25, 720)
        val asleep = activity(task("z", active = run("queued").copy(waitingReason = "Sleeping until 02:45 UTC · waiting for CI run 4294", sleep = sleep)))
        assertEquals(Kind.QUEUED, asleep.kind); assertFalse(asleep.spinning); assertEquals(Tone.NEUTRAL, asleep.tone)
        assertEquals("Sleeping · waiting for CI run 4294, next check on 2026-11-11T02:45:00+00:00", asleep.label)
        assertEquals(RemTaskStatus.SLEEPING, asleep.state)
        assertEquals("Woke 2 times · 25 min of 12 h wait budget used", RemTaskStatus.sleepBudget(sleep))
        assertEquals("First sleep · 0 min of 1.5 h wait budget used", RemTaskStatus.sleepBudget(RemSleep("x", "", 0, 0, 90)))
        // An older desktop sends no sleep: the phone shows its waiting reason, as before.
        val older = activity(task("o", active = run("queued").copy(waitingReason = "Waiting for CI run 4294 before checking again")))
        assertEquals("Waiting for CI run 4294 before checking again", older.label); assertEquals("queued", older.state)
        // A sleep only counts while the run is parked.
        assertEquals(Kind.RUNNING, activity(task("a", active = run("executing").copy(sleep = sleep))).kind)
        assertEquals(null, RemSleep.parse(null))
        assertEquals(sleep, RemSleep.parse(org.json.JSONObject().put("waiting_for", "CI run 4294").put("until", "2026-11-11T02:45:00+00:00")
            .put("wakes", 2).put("slept_minutes", 25).put("budget_minutes", 720)))
    }

    @Test fun activityTellsWorkingStoppedBlockedAndDoneApart() {
        val working = activity(task("w", active = run("executing").copy(phaseLabel = "Running the tests")))
        assertEquals(Kind.RUNNING, working.kind); assertTrue(working.spinning); assertEquals("Running the tests", working.label)
        val queued = activity(task("q", active = run("queued").copy(waitingReason = "Waiting for a free slot")))
        assertEquals(Kind.QUEUED, queued.kind); assertFalse(queued.spinning); assertEquals("Waiting for a free slot", queued.label)
        val stopping = activity(task("s", active = run("cancelling")))
        assertEquals(Kind.RUNNING, stopping.kind); assertEquals("Stopping", stopping.label); assertEquals(Tone.NEUTRAL, stopping.tone)
        val blocked = activity(task("b", last = run("blocked", summary = "**Which** [branch](x)?")))
        assertEquals(Kind.ATTENTION, blocked.kind); assertEquals(Tone.ATTENTION, blocked.tone); assertEquals("Which branch?", blocked.label)
        val failed = activity(task("f", last = run("failed", needsUser = false)))
        assertEquals(Kind.ATTENTION, failed.kind); assertEquals(Tone.DANGER, failed.tone)
        // Dismissed, a failure is just its outcome.
        val dismissed = activity(task("d", last = run("failed", acknowledged = true)))
        assertEquals(Kind.DONE, dismissed.kind); assertEquals("Didn't finish", dismissed.label)
        val stopped = activity(task("c", last = run("cancelled")))
        assertEquals(Kind.DONE, stopped.kind); assertEquals("Stopped", stopped.label); assertEquals("cancelled", stopped.state)
        val done = activity(task("ok", last = run("succeeded")))
        assertEquals(Kind.DONE, done.kind); assertEquals(Tone.SUCCESS, done.tone); assertEquals("Done at 2026-11-09T11:00:00+00:00", done.label)
        assertEquals(Kind.PAUSED, activity(task("p", state = "paused", last = run("succeeded"))).kind)
        assertEquals("Next on 2026-11-10T09:00:00+00:00", activity(task("n", next = "2026-11-10T09:00:00+00:00")).label)
        assertEquals(Kind.IDLE, activity(task("i")).kind)
    }

    @Test fun groupsFollowTheDesktopSidebar() {
        val tasks = listOf(
            task("done", last = run("succeeded")), task("next", next = "2026-11-10T09:00:00+00:00"),
            task("blocked", last = run("blocked")), task("paused", state = "paused"),
            task("working", active = run("executing")), task("waiting", active = run("queued")),
        )
        val groups = RemTaskStatus.groups(tasks, stamp)
        assertEquals(listOf("now", "attention", "scheduled", "paused", "done"), groups.map { it.id })
        assertEquals(listOf("Working on", "Needs you", "Coming up", "Paused", "Done"), groups.map { it.label })
        // The phone's order inside a group stays as given.
        assertEquals(listOf("working", "waiting"), groups.first().tasks.map { it.first.id })
        // Failures that ask nothing of the user are Updates.
        assertEquals("Updates", RemTaskStatus.groups(listOf(task("f", last = run("failed", needsUser = false))), stamp).single().label)
        assertTrue(RemTaskStatus.groups(emptyList(), stamp).isEmpty())
    }

    @Test fun eachRemCountsOnlyItsOwnRunningAndQueuedTasks() {
        val tasks = listOf(task("a", active = run("executing")), task("b", active = run("queued")),
            task("c", active = run("verifying")).copy(remId = "cody-f70f"), task("d", last = run("failed")).copy(remId = "cody-f70f"),
            task("e", next = "2026-11-10T09:00:00+00:00").copy(remId = "pax-1"))
        assertEquals(mapOf("rem" to 2, "cody-f70f" to 1), RemTaskStatus.workingCounts(tasks))
        assertEquals(emptyMap<String, Int>(), RemTaskStatus.workingCounts(emptyList()))
    }

    @Test fun selfWorkReportStatesReadAsWhatHappenedToTheTicket() {
        assertEquals("Done", reportStatus("done").second.label)
        assertEquals("succeeded", reportStatus("done").first)
        assertEquals("Picked back up", reportStatus("unblocked").second.label)
        assertEquals("Still needs you", reportStatus("still_blocked").second.label)
        assertEquals("blocked", reportStatus("still_blocked").first)
        assertEquals("Needs you", reportStatus("blocked").second.label)
    }

    @Test fun aPausedRunReadsAsPausedByYouOrForYourWorkAndOffersResume() {
        val paused = run("paused").copy(pausedBy = "user")
        val byYou = task("a", last = paused)
        assertEquals(Kind.PAUSED, activity(byYou).kind)
        assertEquals("Paused", activity(byYou).label)
        assertEquals("Paused for your work", activity(task("b", last = paused.copy(pausedBy = "priority"))).label)
        assertEquals(listOf("Paused"), RemTaskStatus.groups(listOf(byYou), stamp).map { it.label })
        // Neither attention nor finished, and the run controls pause what runs and resume what is paused.
        assertFalse(RemTaskStatus.run("paused").active)
        assertEquals(dev.raticode.mobile.live.RunPause.Control.Resume(paused.id), dev.raticode.mobile.live.RunPause.control(byYou, supported = true))
        assertEquals(dev.raticode.mobile.live.RunPause.Control.Pause("r-executing"),
            dev.raticode.mobile.live.RunPause.control(task("c", active = run("executing")), supported = true))
        assertEquals(dev.raticode.mobile.live.RunPause.Control.None,
            dev.raticode.mobile.live.RunPause.control(task("d", active = run("cancelling")), supported = true))
        // An older desktop can't pause runs, so the phone offers nothing.
        assertEquals(dev.raticode.mobile.live.RunPause.Control.None,
            dev.raticode.mobile.live.RunPause.control(task("c", active = run("executing")), supported = false))
    }

    @Test fun dismissAllClearsUpdatesAndKeepsQuestionsAndHolds() {
        val tasks = listOf(
            task("failed", last = run("failed", needsUser = false)),
            task("blocked", last = run("blocked", needsUser = false)),
            task("unclear", last = run("outcome_unknown", needsUser = false)),
            task("question", last = run("blocked", needsUser = true)),
            task("seen", last = run("failed", needsUser = false, acknowledged = true)),
            task("done", last = run("succeeded", needsUser = false)),
            task("running", active = run("executing"), last = run("failed", needsUser = false)),
            task("held").copy(dependency = dev.raticode.mobile.live.RemDependency("held", "Audit failed", emptyList())),
        )
        assertEquals(listOf("failed", "blocked", "unclear"), RemTaskStatus.dismissible(tasks).map { it.id })
        // What it leaves under Needs you still needs the user, so the heading goes back to Needs you.
        val left = tasks.map { t -> if (t in RemTaskStatus.dismissible(tasks)) t.copy(lastRun = t.lastRun!!.copy(acknowledged = true)) else t }
        val attention = RemTaskStatus.groups(left, stamp).single { it.id == "attention" }
        assertEquals(listOf("question", "held"), attention.tasks.map { it.first.id })
        assertEquals("Needs you", attention.label)
        assertTrue(RemTaskStatus.dismissible(emptyList()).isEmpty())
    }

    /**
     * A task's next and last run read as the desktop's relativeWhen words them. The phone used to print the whole date
     * with this year's number ("Next Dec 7, 2026, 7:00 AM") where the desktop says "Next tomorrow 7:00 AM".
     */
    @Test fun whenReadsAsOnTheDesktop() {
        val zone = ZoneId.of("America/Denver")
        val now = ZonedDateTime.of(2026, 12, 6, 14, 0, 0, 0, zone) // A Sunday.
        fun at(day: Int, hour: Int, minute: Int = 0, month: Int = 12, year: Int = 2026) = ZonedDateTime.of(year, month, day, hour, minute, 0, 0, zone).toOffsetDateTime().toString()
        fun relative(value: String, past: Boolean = false) = RemTaskStatus.relativeWhen(value, past, now, locale = Locale.US)
        assertEquals("in a minute", relative(at(6, 14, 1)))
        assertEquals("in 20 min", relative(at(6, 14, 20)))
        assertEquals("just now", relative(at(6, 14), past = true))
        assertEquals("25 min ago", relative(at(6, 13, 35), past = true))
        assertEquals("today 7:00 PM", relative(at(6, 19)))
        assertEquals("today 9:05 AM", relative(at(6, 9, 5), past = true))
        assertEquals("tomorrow 7:00 AM", relative(at(7, 7)))
        assertEquals("yesterday 4:30 PM", relative(at(5, 16, 30), past = true))
        assertEquals("Wed 12:15 AM", relative(at(9, 0, 15)))
        assertEquals("Dec 20", relative(at(20, 7)))
        assertEquals("Nov 30", relative(at(30, 7, month = 11), past = true))
        assertEquals("Jan 4, 2027", relative(at(4, 7, month = 1, year = 2027)))
        assertEquals("not a date", relative("not a date"))
        // On a phone set to 24-hour time, the clock reads as Rem's chat stamps do there.
        fun relative24(value: String, past: Boolean = false) = RemTaskStatus.relativeWhen(value, past, now, use24Hour = true, locale = Locale.US)
        assertEquals("today 19:00", relative24(at(6, 19)))
        assertEquals("tomorrow 07:00", relative24(at(7, 7)))
        assertEquals("yesterday 16:30", relative24(at(5, 16, 30), past = true))
        assertEquals("Wed 00:15", relative24(at(9, 0, 15)))
        assertEquals("Dec 20", relative24(at(20, 7)))
        assertEquals(clockText(ZonedDateTime.of(2026, 12, 7, 7, 0, 0, 0, zone), true), relative24(at(7, 7)).removePrefix("tomorrow "))
        assertEquals("Next tomorrow 07:00", RemTaskStatus.activity(task("n24", next = at(7, 7)), { value, past ->
            RemTaskStatus.relativeWhen(value, past, now, use24Hour = true, locale = Locale.US) }).label)
        // The task status uses it unless told otherwise, so a scheduled task's line has no year in it.
        val tomorrow = ZonedDateTime.now(ZoneId.systemDefault()).plusDays(1).withHour(7).withMinute(0).toOffsetDateTime().toString()
        assertEquals("Next tomorrow 7:00 AM", RemTaskStatus.activity(task("n", next = tomorrow)).label)
    }
}
