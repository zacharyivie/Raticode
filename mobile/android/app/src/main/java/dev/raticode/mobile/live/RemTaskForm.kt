package dev.raticode.mobile.live

import org.json.JSONArray
import org.json.JSONObject

enum class RepeatUnit(val label: String, val minutes: Int) {
    MINUTES("Minutes", 1), HOURS("Hours", 60);

    val maximum = 525600 / minutes
}

/** Keep the Repeat text as typed, even while the user clears it or switches units. */
data class RemTaskDraft(val title: String, val prompt: String, val type: String, val projectId: String?, val kind: String,
                        val time: String, val days: List<String>, val repeatEvery: String, val criteria: List<String>,
                        val remId: String = Rems.DEFAULT_ID, val repeatUnit: RepeatUnit = RepeatUnit.HOURS) {
    fun repeatMinutes(): Int? = repeatEvery.takeIf { text -> text.all { it in '0'..'9' } }
        ?.toIntOrNull()?.takeIf { it in 1..repeatUnit.maximum }?.times(repeatUnit.minutes)
}

/**
 * The New task form and Edit on a task's page, as the desktop's task sheet: [create] sends a new task with its Done when
 * lines, [edit] sends only what the user changed, with the revision the page showed. A desktop that has moved past that
 * revision refuses the edit, and the phone reads the task again.
 */
object RemTaskForm {
    const val CREATE = "rem.task.create"
    const val EDIT = "rem.task.edit"
    const val UPDATE_DESKTOP = "Update Raticode on your computer to edit Rem's tasks from the phone."
    val WEEKDAYS = listOf("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
    /** The longest prompt the phone types and the task page shows; one this long may have been cut short. */
    const val PROMPT_LIMIT = 8000
    const val CRITERION_LIMIT = 600
    const val CRITERIA_LIMIT = 40
    private val TIME = Regex("([01]?\\d|2[0-3]):[0-5]\\d")
    /** [RemTaskDraft.projectId] of a task whose project isn't open on the desktop now: Edit keeps it unless the user picks another. */
    const val KEPT_PROJECT = "\u0000kept"

    fun draft(task: RemTask?): RemTaskDraft {
        if (task == null) return RemTaskDraft("", "", "errand", null, "once", "09:00", listOf("monday"), "24", emptyList())
        val s = task.schedule
        val minutes = if (s.kind == "interval" && scheduleEditable(s)) s.everyMinutes else 24 * 60
        val unit = if (minutes % 60 == 0) RepeatUnit.HOURS else RepeatUnit.MINUTES
        return RemTaskDraft(task.title, task.prompt, task.type, task.projectId.ifBlank { if (task.project.isNotBlank()) KEPT_PROJECT else null }, s.kind, s.localTime.ifBlank { "09:00" },
            s.weekdays.ifEmpty { listOf("monday") }, (minutes / unit.minutes).toString(), task.criteria, task.remId, unit)
    }

    /** Custom (cron) schedules stay read-only on the phone. */
    fun scheduleEditable(schedule: RemSchedule): Boolean = when (schedule.kind) {
        "once", "daily", "weekly" -> true
        "interval" -> schedule.everyMinutes in 1..RepeatUnit.MINUTES.maximum
        else -> false
    }

    /** Whether the prompt is too long for the phone to change without losing its end. */
    fun promptLocked(task: RemTask?): Boolean = task != null && task.prompt.length >= PROMPT_LIMIT

    /** Edit replaces the whole list. At the desktop's cutoff two distinct checks can look identical. */
    fun criteriaLocked(task: RemTask?): Boolean =
        task?.criteria?.any { it.codePointCount(0, it.length) >= CRITERION_LIMIT } == true

    /** Match the desktop's character count, including when one character takes two UTF-16 units. */
    fun limitCriterion(text: String): String =
        if (text.codePointCount(0, text.length) > CRITERION_LIMIT) text.substring(0, text.offsetByCodePoints(0, CRITERION_LIMIT)) else text

    fun timeOk(time: String): Boolean = time.matches(TIME)

    fun scheduleZone(task: RemTask?, phoneZone: String): String =
        task?.schedule?.timezone.orEmpty().ifBlank { phoneZone }

    fun valid(d: RemTaskDraft): Boolean = d.title.isNotBlank() && d.prompt.isNotBlank() &&
        (d.kind !in setOf("daily", "weekly") || timeOk(d.time)) && (d.kind != "weekly" || d.days.isNotEmpty()) &&
        (d.kind != "interval" || d.repeatMinutes() != null)

    fun schedule(d: RemTaskDraft, timezone: String): JSONObject {
        val schedule = JSONObject().put("kind", d.kind)
        if (d.kind in setOf("daily", "weekly")) schedule.put("local_time", d.time).put("timezone", timezone)
        if (d.kind == "weekly") schedule.put("weekdays", JSONArray(WEEKDAYS.filter { it in d.days }))
        if (d.kind == "interval") schedule.put("every_minutes", requireNotNull(d.repeatMinutes()))
        return schedule
    }

    fun criteria(d: RemTaskDraft): List<String> = d.criteria.map { it.trim() }.filter { it.isNotEmpty() }

    /** A new task. Done when goes only to a desktop that takes it ([withCriteria]); an older one would drop it unsaid. */
    fun create(d: RemTaskDraft, timezone: String, withCriteria: Boolean): JSONObject =
        JSONObject().put("title", d.title.trim()).put("type", d.type).put("prompt", d.prompt.trim()).put("schedule", schedule(d, timezone)).apply {
            d.projectId?.let { put("project_id", it) }
            if (withCriteria && criteria(d).isNotEmpty()) put("criteria", JSONArray(criteria(d)))
        }

    /**
     * Edit's [EDIT] params: [task]'s ID and revision and each field that differs from [task] as the page showed it, or null
     * when nothing changed. Read-only fields are never sent.
     */
    fun edit(task: RemTask, d: RemTaskDraft, phoneZone: String): JSONObject? {
        if (d.kind == "interval" && d.repeatMinutes() == null) return null
        val before = draft(task)
        val zone = scheduleZone(task, phoneZone)
        val params = JSONObject()
        if (d.title.trim() != before.title.trim()) params.put("title", d.title.trim())
        if (!promptLocked(task) && d.prompt.trim() != before.prompt.trim()) params.put("prompt", d.prompt.trim())
        if (d.type != before.type) params.put("type", d.type)
        if (d.projectId != before.projectId) params.put("project_id", d.projectId.orEmpty())
        if (d.remId != before.remId) params.put("rem_id", d.remId)
        if (scheduleEditable(task.schedule) && schedule(d, zone).toString() != schedule(before, zone).toString()) params.put("schedule", schedule(d, zone))
        if (!criteriaLocked(task) && criteria(d) != criteria(before)) params.put("criteria", JSONArray(criteria(d)))
        if (params.length() == 0) return null
        return params.put("task_id", task.id).put("expected_revision", task.revision)
    }

    /** Whether saving [params] changes the work itself, so Rem updates the running thread with it, as on the desktop. */
    fun changesWork(params: JSONObject?): Boolean = params != null && listOf("type", "prompt", "project_id", "criteria").any(params::has)

    /** The form's button: Add task, or for an edit Save changes, and Save and update while the task runs and the work changes. */
    fun saveLabel(task: RemTask?, params: JSONObject?): String = when {
        task == null -> "Add task"
        running(task) && changesWork(params) -> "Save and update"
        else -> "Save changes"
    }

    fun running(task: RemTask): Boolean = task.activeRun?.active == true
}
