package dev.raticode.mobile.live

import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

/** The New task form and Edit on a task's page: what each sends the desktop, and what Edit leaves alone. */
class RemTaskFormTest {
    private val weekly = RemSchedule("weekly", "", "09:00", listOf("monday"), 0, timezone = "Europe/Lisbon")
    private val running = RemRun("r", "executing", "", "", "", false, false, "thread", "")
    private fun task(schedule: RemSchedule = weekly, prompt: String = "Look for failed builds", active: RemRun? = null,
                     projectId: String = "p-code", project: String = "Code") =
        RemTask("t1", "Weekly check", "maintain", "enabled", 4, schedule, "", project, active, null, prompt = prompt,
            criteria = listOf("Failures listed"), projectId = projectId, remId = "rem")

    @Test fun editSendsOnlyWhatChangedWithTheRevisionShown() {
        val shown = task()
        assertNull("An untouched form has nothing to save", RemTaskForm.edit(shown, RemTaskForm.draft(shown), "UTC"))
        val draft = RemTaskForm.draft(shown).copy(prompt = "  Look for failed builds and flaky tests ", criteria = listOf("Failures listed", " Flaky tests named ", ""))
        val params = RemTaskForm.edit(shown, draft, "UTC")!!
        assertEquals(setOf("task_id", "expected_revision", "prompt", "criteria"), params.keys().asSequence().toSet())
        assertEquals("t1", params.getString("task_id"))
        assertEquals(4L, params.getLong("expected_revision"))
        assertEquals("Look for failed builds and flaky tests", params.getString("prompt"))
        assertEquals(listOf("Failures listed", "Flaky tests named"), params.getJSONArray("criteria").let { a -> (0 until a.length()).map(a::getString) })
        // Removing every line sends an empty list, which clears them.
        assertEquals(0, RemTaskForm.edit(shown, RemTaskForm.draft(shown).copy(criteria = emptyList()), "UTC")!!.getJSONArray("criteria").length())
    }

    @Test fun aScheduleChangeKeepsTheTasksOwnTimeZone() {
        val shown = task()
        val params = RemTaskForm.edit(shown, RemTaskForm.draft(shown).copy(time = "10:30"), "America/Denver")!!
        val schedule = params.getJSONObject("schedule")
        assertEquals("10:30", schedule.getString("local_time"))
        assertEquals("Europe/Lisbon", schedule.getString("timezone"))
        // A once task with a set time isn't sent back as "now" unless its schedule changed.
        val once = task(RemSchedule("once", "2026-12-24T09:00:00+00:00", "", emptyList(), 0))
        assertNull(RemTaskForm.edit(once, RemTaskForm.draft(once), "UTC"))
    }

    @Test fun aTaskWithoutASavedZoneUsesThePhoneZoneOnlyWhenItsScheduleChanges() {
        val shown = task(weekly.copy(timezone = ""))
        val draft = RemTaskForm.draft(shown)
        val phoneZone = "America/Denver"
        assertEquals(phoneZone, RemTaskForm.scheduleZone(shown, phoneZone))
        assertFalse(RemTaskForm.edit(shown, draft.copy(title = "Renamed"), phoneZone)!!.has("schedule"))
        val changed = RemTaskForm.edit(shown, draft.copy(time = "10:30"), phoneZone)!!
        assertEquals(phoneZone, changed.getJSONObject("schedule").getString("timezone"))
    }

    @Test fun aCustomScheduleShowsAsTextAndIsNeverSent() {
        val cron = task(RemSchedule("cron", "", "", emptyList(), 0, cron = "0 9 * * 1-5", summary = "Weekdays at 9:00", timezone = "UTC"))
        assertFalse(RemTaskForm.scheduleEditable(cron.schedule))
        val params = RemTaskForm.edit(cron, RemTaskForm.draft(cron).copy(kind = "daily", title = "Renamed"), "UTC")!!
        assertFalse(params.has("schedule"))
        assertEquals("Renamed", params.getString("title"))
    }

    @Test fun repeatReopensExactlyAndOnlySendsChangesInMinutes() {
        for (minutes in listOf(1, 59, 60, 90, 120, 525599, 525600)) {
            val shown = task(RemSchedule("interval", "", "", emptyList(), minutes))
            assertTrue(RemTaskForm.scheduleEditable(shown.schedule))
            val draft = RemTaskForm.draft(shown)
            val hours = minutes % 60 == 0
            assertEquals(if (hours) RepeatUnit.HOURS else RepeatUnit.MINUTES, draft.repeatUnit)
            assertEquals((if (hours) minutes / 60 else minutes).toString(), draft.repeatEvery)
            assertNull(RemTaskForm.edit(shown, draft, "UTC"))
            val renamed = draft.copy(title = "Renamed", repeatEvery = minutes.toString(), repeatUnit = RepeatUnit.MINUTES)
            assertFalse(RemTaskForm.edit(shown, renamed, "UTC")!!.has("schedule"))
            val changed = draft.copy(repeatEvery = "2", repeatUnit = RepeatUnit.HOURS)
            if (minutes != 120) assertEquals(120, RemTaskForm.edit(shown, changed, "UTC")!!.getJSONObject("schedule").getInt("every_minutes"))
        }
    }

    @Test fun missingRepeatDetailsDoNotPreventRenaming() {
        val shown = task(RemSchedule("interval", "", "", emptyList(), 0))
        assertFalse(RemTaskForm.scheduleEditable(shown.schedule))
        val renamed = RemTaskForm.draft(shown).copy(title = "Renamed")
        assertTrue(RemTaskForm.valid(renamed))
        assertFalse(RemTaskForm.edit(shown, renamed, "UTC")!!.has("schedule"))
    }

    @Test fun repeatValidatesBeforeConvertingWithoutFilteringOrOverflow() {
        val newTask = RemTaskForm.draft(null).copy(title = "Check", prompt = "Check builds", kind = "interval")
        for ((unit, max) in listOf(RepeatUnit.MINUTES to 525600, RepeatUnit.HOURS to 8760)) {
            for (text in listOf("", "0", "-1", "1.5", "1e3", (max + 1).toString(), "2147483647", "999999999999")) {
                val draft = newTask.copy(repeatUnit = unit, repeatEvery = text)
                assertFalse(RemTaskForm.valid(draft))
                assertNull(RemTaskForm.edit(task(), draft, "UTC"))
            }
            for (value in listOf(1, 2, 90, max)) {
                val draft = newTask.copy(repeatUnit = unit, repeatEvery = value.toString())
                assertTrue(RemTaskForm.valid(draft))
                val schedule = RemTaskForm.create(draft, "UTC", true).getJSONObject("schedule")
                assertEquals("interval", schedule.getString("kind"))
                assertEquals(if (unit == RepeatUnit.MINUTES) value else value * 60, schedule.getInt("every_minutes"))
            }
        }
    }

    @Test fun projectsGoByCatalogIdAndAProjectNotOpenStaysUnlessChanged() {
        val shown = task()
        assertEquals("", RemTaskForm.edit(shown, RemTaskForm.draft(shown).copy(projectId = null), "UTC")!!.getString("project_id"))
        assertEquals("p-notes", RemTaskForm.edit(shown, RemTaskForm.draft(shown).copy(projectId = "p-notes"), "UTC")!!.getString("project_id"))
        val closed = task(projectId = "", project = "Old site")
        assertEquals(RemTaskForm.KEPT_PROJECT, RemTaskForm.draft(closed).projectId)
        assertNull(RemTaskForm.edit(closed, RemTaskForm.draft(closed), "UTC"))
        assertNull(RemTaskForm.draft(task(projectId = "", project = "")).projectId)
    }

    @Test fun aLongPromptTheDesktopCutIsNeverSentBack() {
        val long = task(prompt = "x".repeat(RemTaskForm.PROMPT_LIMIT))
        assertTrue(RemTaskForm.promptLocked(long))
        assertNull(RemTaskForm.edit(long, RemTaskForm.draft(long).copy(prompt = "short"), "UTC"))
        assertFalse(RemTaskForm.promptLocked(task()))
    }

    @Test fun aPossiblyCutDoneWhenLineKeepsTheWholeListOutOfEdits() {
        // Two different checks can look identical on the phone, even ending in a space.
        val prefix = "x".repeat(599) + " "
        val shown = task().copy(criteria = listOf("Failures listed", prefix, prefix))
        val draft = RemTaskForm.draft(shown)
        assertNull(RemTaskForm.edit(shown, draft.copy(criteria = emptyList()), "UTC"))
        val changed = draft.copy(title = "Daily check", criteria = listOf("New line", prefix))
        val params = RemTaskForm.edit(shown, changed, "UTC")!!
        assertEquals(setOf("task_id", "expected_revision", "title"), params.keys().asSequence().toSet())
        assertEquals("Daily check", params.getString("title"))
    }

    @Test fun aShorterCheckStaysEditableEvenWithALockedPrompt() {
        val line = "📋".repeat(599)
        val shown = task(prompt = "x".repeat(RemTaskForm.PROMPT_LIMIT)).copy(criteria = listOf(line))
        val edited = RemTaskForm.limitCriterion(line + "📋extra")
        assertEquals("📋".repeat(600), edited)
        val changed = RemTaskForm.draft(shown).copy(prompt = "short", criteria = listOf(edited))
        val params = RemTaskForm.edit(shown, changed, "UTC")!!
        assertFalse(params.has("prompt"))
        assertEquals(edited, params.getJSONArray("criteria").getString(0))
        assertTrue(RemTaskForm.criteriaLocked(shown.copy(criteria = listOf(edited))))
    }

    @Test fun theRemMenuChangesTheOwnerAndTheButtonSaysWhatSavingDoes() {
        val shown = task()
        assertEquals("cody-f70f", RemTaskForm.edit(shown, RemTaskForm.draft(shown).copy(remId = "cody-f70f"), "UTC")!!.getString("rem_id"))
        assertEquals("Add task", RemTaskForm.saveLabel(null, null))
        val prompt = JSONObject().put("prompt", "x")
        assertEquals("Save changes", RemTaskForm.saveLabel(shown, prompt))
        val busy = task(active = running)
        assertEquals("Save and update", RemTaskForm.saveLabel(busy, prompt))
        assertEquals("Save and update", RemTaskForm.saveLabel(busy, JSONObject().put("criteria", org.json.JSONArray())))
        // A new name doesn't change the work, so the running thread isn't told.
        assertEquals("Save changes", RemTaskForm.saveLabel(busy, JSONObject().put("title", "x")))
    }

    @Test fun aNewTaskSendsDoneWhenOnlyToADesktopThatTakesIt() {
        val draft = RemTaskForm.draft(null).copy(title = "Notes", prompt = "Sum up", criteria = listOf("A summary saved", " "))
        assertTrue(RemTaskForm.valid(draft))
        val sent = RemTaskForm.create(draft, "UTC", withCriteria = true)
        assertEquals(listOf("A summary saved"), sent.getJSONArray("criteria").let { a -> (0 until a.length()).map(a::getString) })
        assertEquals("once", sent.getJSONObject("schedule").getString("kind"))
        assertFalse(RemTaskForm.create(draft, "UTC", withCriteria = false).has("criteria"))
        assertFalse(RemTaskForm.valid(draft.copy(kind = "daily", time = "25:00")))
    }

    @Test fun editRefreshesTheTaskPageAndOnlyADesktopThatSaysSoGetsIt() {
        assertEquals("rem.task:t1", DesktopViews.key(RemTaskForm.EDIT, JSONObject().put("task_id", "t1")))
        assertTrue(RemTaskForm.EDIT in DesktopViews.ACTIONS)
        assertEquals(RemTaskForm.UPDATE_DESKTOP, DesktopFeatures().actionUpdate(RemTaskForm.EDIT))
        assertNull(DesktopFeatures(remTaskEdit = true).actionUpdate(RemTaskForm.EDIT))
        val overview = DesktopViews.parse("overview", JSONObject().put("rem_task_edit", true)) as DesktopOverview
        assertTrue(DesktopFeatures.from(overview).remTaskEdit)
        val read = DesktopViews.parse("rem.task:t1", JSONObject().put("task_id", "t1").put("project_id", "p-code")) as RemTask
        assertEquals("p-code", read.projectId)
    }
}
