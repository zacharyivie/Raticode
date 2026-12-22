package dev.raticode.mobile.live

import org.json.JSONObject
import java.time.Duration
import java.time.Instant
import java.time.OffsetDateTime
import kotlin.math.roundToInt

/**
 * Rules for the rich parts of Rem's chat: task progress, check counts, result cards, follow-ups and
 * reply details. The desktop has the same rules in frontend/src/lib/remRich.js, so both apps say the same thing.
 */
object RemRich {
    enum class StepState { DONE, CURRENT, STOPPED, PAUSED, TODO }
    data class Step(val key: String, val label: String, val state: StepState) {
        /** Said in words as well as shown, so the step never depends on color. */
        val spoken get() = "$label " + when (state) { StepState.DONE -> "done"; StepState.CURRENT -> "in progress"; StepState.STOPPED -> "stopped"; StepState.PAUSED -> "paused"; StepState.TODO -> "not started" }
        val symbol get() = when (state) { StepState.DONE -> "✓"; StepState.CURRENT -> "▶"; StepState.STOPPED -> "■"; StepState.PAUSED -> "⏸"; StepState.TODO -> "○" }
    }

    private val LABELS = listOf("plan" to "Plan", "work" to "Work", "check" to "Check", "report" to "Report")
    private val AT = mapOf("queued" to 0, "executing" to 1, "cancelling" to 1, "verifying" to 2, "repairing" to 2)
    private val ENDED = setOf("failed", "blocked", "cancelled", "outcome_unknown")

    private val STEP_AT = mapOf("plan" to 0, "work" to 1, "check" to 2)

    /**
     * Plan · Work · Check · Report for a run in [state]; empty for a state with no steps. [step] is the desktop's word for
     * where the run is: a queued run whose work is done but waits to be checked again (a retried review, a restart's
     * recovery check) is at Check, not Plan. An older desktop sends none, and [state] decides as before.
     */
    fun steps(state: String, reachedCheck: Boolean = false, step: String = ""): List<Step> {
        val at = when {
            state == "succeeded" -> 4
            state !in AT && state !in ENDED && state != RunPause.PAUSED -> return emptyList()
            step in STEP_AT -> STEP_AT.getValue(step)
            state in AT -> AT.getValue(state)
            else -> if (reachedCheck) 2 else 1
        }
        val stopped = state in ENDED
        return LABELS.mapIndexed { index, (key, label) ->
            Step(key, label, when {
                index < at -> StepState.DONE
                index == at -> if (stopped) StepState.STOPPED else if (state == RunPause.PAUSED) StepState.PAUSED else StepState.CURRENT
                else -> StepState.TODO
            })
        }
    }

    fun elapsed(from: String, until: Instant = Instant.now()): String {
        val start = instant(from) ?: return ""
        if (until.isBefore(start)) return ""
        val seconds = Duration.between(start, until).seconds
        if (seconds < 60) return "${maxOf(seconds, 1)} s"
        val minutes = Math.round(seconds / 60.0)
        if (minutes < 60) return "$minutes min"
        val hours = minutes / 60
        return if (minutes % 60 == 0L) "$hours h" else "$hours h ${minutes % 60} min"
    }

    fun instant(value: String): Instant? = if (value.isBlank()) null else runCatching { OffsetDateTime.parse(value).toInstant() }.getOrNull()

    enum class Tone { SUCCESS, DANGER, NEUTRAL }
    data class Checks(val tone: Tone, val symbol: String, val text: String)

    /** A check count with a symbol and words; null when there are no checks. */
    fun checks(checks: RemChecks): Checks? {
        val (passed, failed, total) = checks
        if (total <= 0) return null
        return when {
            failed > 0 -> Checks(Tone.DANGER, "✕", "$failed of $total checks failed")
            passed == total -> Checks(Tone.SUCCESS, "✓", "$passed of $total checks passed")
            passed == 0 -> Checks(Tone.NEUTRAL, "○", if (total == 1) "Check not run yet" else "$total checks not run yet")
            else -> Checks(Tone.NEUTRAL, "◐", "$passed of $total checks passed so far")
        }
    }

    /** The text without paragraphs that are only one of the card's report links; the card shows those as buttons. */
    fun bodyWithoutCardLinks(body: String, result: RemResult?): String {
        val hrefs = result?.artifacts?.map { it.href }?.filter { it.isNotBlank() }.orEmpty()
        if (hrefs.isEmpty()) return body
        val link = Regex("""^\[[^\]\n]*]\(<([^>\n]+)>\)$""")
        return body.split(Regex("\n{2,}")).filterNot { paragraph ->
            link.matchEntire(paragraph.trim())?.groupValues?.get(1)?.let { it in hrefs } == true
        }.joinToString("\n\n").trim()
    }

    fun fileSize(bytes: Long): String = when {
        bytes < 1024 -> "$bytes B"
        bytes < 1024 * 1024 -> "${Math.round(bytes / 1024.0)} KB"
        else -> String.format(java.util.Locale.US, "%.1f MB", bytes / (1024.0 * 1024))
    }

    fun artifactLine(artifact: RemArtifact) = "${artifact.kind.ifBlank { "file" }.uppercase()} · ${fileSize(artifact.size)}"

    /** "claude-sonnet-5-5 · 4.2 s" for a reply, when the desktop recorded it. */
    fun replyMeta(meta: RemMeta?): String {
        if (meta == null) return ""
        val seconds = meta.seconds?.let { String.format(java.util.Locale.US, "%.1f s", it) }.orEmpty()
        val model = meta.model.takeIf { it.isNotBlank() && it != "cli-default" } ?: meta.provider
        return listOf(model, seconds).filter { it.isNotBlank() }.joinToString(" · ")
    }

    /** Reply links a new message to this one. The desktop stores the ID and builds the same preview (reference_preview). */
    fun replyTarget(message: RemMessage, limit: Int = 280): RemReference {
        val plain = plainText(message.body).replace(Regex("\\s+"), " ").trim()
        return RemReference(message.id, message.role.ifBlank { "rem" }, if (plain.length > limit) plain.take(limit - 1).trimEnd() + "…" else plain,
            message.createdAt, if (message.kind == "task_update") "task_update" else "", message.work?.title.orEmpty(),
            message.attachments.size + message.files.size)
    }

    /** Who wrote the message a reply refers to, and the line shown from it. */
    fun referenceLines(reference: RemReference): Pair<String, String> {
        if (reference.unavailable) return "an earlier message" to "No longer in this chat"
        val author = when {
            reference.role == "user" -> "You"
            reference.kind == "task_update" -> "Rem · Task update"
            else -> "Rem"
        }
        val files = when (reference.files) { 0 -> ""; 1 -> "1 file"; else -> "${reference.files} files" }
        return author to (reference.body.ifBlank { null } ?: reference.title.takeIf { it.isNotBlank() }?.let { "Task: $it" } ?: files.ifBlank { "Message" })
    }

    /**
     * Your message put back in the message box with Edit after you cancelled Rem's reply to it, or, when [unread], with
     * Edit or Take back before Rem read it. While [replacing], sending names it in `replaces` and the edit takes its place;
     * × sends a new message instead. [files] are its attachments still in the box: the desktop sends its own stored copies
     * of them (`attachments_from`), since the phone gave its copies up.
     */
    data class Edit(val id: String, val files: List<RemFile> = emptyList(), val replacing: Boolean = true, val unread: Boolean = false) {
        /** What is left after the user stops editing or removes a file; null once nothing is left to send with it. */
        fun without(file: RemFile? = null, stopEditing: Boolean = false): Edit? =
            copy(files = files - setOfNotNull(file), replacing = replacing && !stopEditing).takeIf { it.replacing || it.files.isNotEmpty() }

        /** Kept with a message that waits for its uploads, so Edit and Try again bring the kept files back too. */
        fun json(): JSONObject = JSONObject().put("id", id).put("replacing", replacing).put("unread", unread).put("files", org.json.JSONArray(files.map {
            JSONObject().put("file_id", it.id).put("name", it.name).put("size", it.size)
        }))

        companion object {
            fun of(json: JSONObject?): Edit? = json?.let { e ->
                val files = e.optJSONArray("files")?.let { a -> (0 until a.length()).mapNotNull { a.optJSONObject(it) } }.orEmpty()
                    .map { RemFile(it.optString("file_id"), it.optString("name"), it.optLong("size")) }
                Edit(e.optString("id"), files, e.optBoolean("replacing"), e.optBoolean("unread")).takeIf { it.id.isNotBlank() }
            }
        }
    }

    /**
     * A `rem.message` request's params. Screen text and the reply link go only to a desktop that says it takes them;
     * an older desktop would drop the link without a word, so the phone doesn't offer Reply there. An [edit] goes only to
     * a desktop that takes it ([editTaken]), with its kept files' IDs in `attachment_ids`; [withFiles] adds new uploads.
     */
    fun messageParams(text: String, home: RemHome?, screen: Pair<String, String>? = null, replyTo: String? = null, edit: Edit? = null): JSONObject {
        val params = JSONObject().put("body", text.trim())
        if (screen != null && home?.screenContext == true) params.put("screen", JSONObject().put("app", screen.first).put("text", screen.second))
        if (!replyTo.isNullOrBlank() && replyTo.length <= 128 && home?.replies == true) params.put("refers_to", replyTo)
        if (edit != null && edit.id.isNotBlank() && edit.id.length <= 128 && editTaken(edit, home)) {
            if (edit.replacing) params.put("replaces", edit.id)
            if (edit.files.isNotEmpty()) params.put("attachments_from", edit.id).put("attachment_ids", org.json.JSONArray(edit.files.map { it.id }.distinct()))
        }
        return params
    }

    /** Whether [home]'s desktop takes [edit]: [RemHome.editUnread] for a message Rem hadn't read, else [RemHome.editCancelled]. */
    fun editTaken(edit: Edit?, home: RemHome?): Boolean =
        edit != null && if (edit.unread) home?.editUnread == true else home?.editCancelled == true

    /** What the message box says while it edits your message after Cancel, as on the desktop. */
    const val EDITING_CANCELLED = "Editing your message. Sending replaces it and Rem answers the new one."
    /** What it says while it edits a message Rem hasn't read, as on the desktop. */
    const val EDITING_UNREAD = "Editing a message Rem hasn't read. Sending replaces it."
    /** Once Rem has read the message being edited or taken back: the desktop's refusal (rem_home.ALREADY_READ). */
    const val ALREADY_READ = "Rem has already read this message. Cancel the reply to change it."

    /** The notice above the message box while it edits a message, and whether Send can replace it now. */
    data class EditNotice(val text: String, val canSend: Boolean)

    /**
     * The notice for [edit] in the message box, or null when sending would go as a new message. An edit after Cancel holds
     * while that message is still the one to edit ([editableCancelledRequest]). An edit of a message Rem hadn't read holds
     * while it is still unread; once Rem has read it the box says so and Send waits for × or Cancel, as on the desktop.
     */
    fun editNotice(edit: Edit?, home: RemHome?): EditNotice? {
        if (edit == null || !edit.replacing || home == null) return null
        if (edit.id == editableCancelledRequest(home.messages, home)) return EditNotice(EDITING_CANCELLED, true)
        if (!edit.unread || !home.editUnread) return null
        val original = home.messages.find { it.id == edit.id }
            ?: return EditNotice("This message was already edited or taken back. Stop editing to send a new message.", false)
        return if (waiting(original)) EditNotice(EDITING_UNREAD, true) else EditNotice(ALREADY_READ, false)
    }

    /**
     * Whether Edit and Take back show under [message]: yours, not read by Rem yet, and from a desktop that takes them.
     * The desktop marks which waiting messages you wrote ([RemMessage.canEdit]); its own messages for you aren't yours to
     * change. The desktop has the same rule (editableUnread in frontend/src/lib/remRich.js).
     */
    fun unreadActions(message: RemMessage, home: RemHome?): Boolean = home?.editUnread == true && message.canEdit && waiting(message)

    /** Edit under an unread [message]: the edit that takes its place, with its files kept on the desktop. */
    fun editUnread(message: RemMessage) = Edit(message.id, message.attachments, unread = true)

    /** What Take back sends for [message], or null when it isn't offered ([unreadActions]). */
    fun takeBackRequest(message: RemMessage, home: RemHome?): Pair<String, JSONObject>? =
        if (unreadActions(message, home) && message.id.length <= 128) RemHome.TAKE_BACK to JSONObject().put("message_id", message.id) else null

    /** After Take back, [message]'s files go back in the message box as the desktop's kept copies; null without files. */
    fun takenBackFiles(message: RemMessage): Edit? =
        Edit(message.id, message.attachments, replacing = false, unread = true).takeIf { it.files.isNotEmpty() }

    /** [params] with this phone's uploaded [ids] after any kept files already in `attachment_ids`. */
    fun withFiles(params: JSONObject, ids: List<String>): JSONObject {
        val kept = params.optJSONArray("attachment_ids")?.let { a -> (0 until a.length()).map { a.getString(it) } }.orEmpty()
        return params.put("attachment_ids", org.json.JSONArray((kept + ids).distinct()))
    }

    /** Run states in which a run is still working, as the desktop's RUN_STATES marks active. */
    val ACTIVE_RUN = setOf("queued", "executing", "verifying", "repairing", "cancelling")

    /**
     * Where "Go to result" under a task's start card leads: start message ID → the newest update the desktop posted when
     * that run finished (kind task_update, the same run, later in the chat). The start is the run's first card that isn't
     * an update, as the desktop picks it; an update that replies to another of the run's cards (refers_to) counts for that
     * card too. A run with no update yet has no entry, and neither does an update that says the run is still going.
     * The desktop has the same rule (taskResultMessageIds in frontend/src/lib/remHome.js).
     */
    fun taskResults(messages: List<RemMessage>): Map<String, String> {
        val starts = mutableMapOf<String, String>()
        val cards = mutableMapOf<String, String>()
        val results = linkedMapOf<String, String>()
        for (message in messages) {
            val work = message.work ?: continue
            val run = work.runId
            if (run.isBlank()) continue
            if (message.kind != "task_update") {
                starts.putIfAbsent(run, message.id)
                cards[message.id] = run
                continue
            }
            if (work.state in ACTIVE_RUN) continue
            val start = starts[run]
            if (start != null) results[start] = message.id
            if (message.refersTo.isNotBlank() && message.refersTo != start && cards[message.refersTo] == run) results[message.refersTo] = message.id
        }
        return results
    }

    /**
     * The user's newest message whose reply they cancelled, or "". Its Edit puts it back in the message box, and the edit
     * takes its place when sent. A message sent after it, or one still sending or waiting, means it isn't the last
     * unanswered one any more, and nothing shows while Rem replies or with a desktop that can't take the edit. The desktop
     * has the same rule (editableCancelledRequest in frontend/src/lib/remRich.js) and checks it again before replacing.
     */
    fun editableCancelledRequest(messages: List<RemMessage>, home: RemHome?): String {
        if (home?.editCancelled != true || home.turnState == "replying") return ""
        val last = messages.lastOrNull { it.role == "user" } ?: return ""
        if (last.state == "failed" || waiting(last)) return ""
        return last.id.takeIf { id -> messages.any { it.id == "reply-$id" && it.cancelled } }.orEmpty()
    }

    /** Copy puts the reply and its details on the clipboard as Markdown. */
    fun copyText(message: RemMessage) = listOf(message.body, message.details).map { it.trim() }.filter { it.isNotEmpty() }.joinToString("\n\n")

    /** Markdown without link targets, code ticks, emphasis or heading marks. */
    fun plainText(text: String): String = text
        .replace(Regex("""!?\[([^\]]*)]\((?:<[^>\n]*>|[^()\s]*)\)"""), "$1")
        .replace(Regex("`([^`\n]+)`"), "$1")
        .replace(Regex("""(\*\*|__)(\S[^\n]*?\S|\S)\1"""), "$2")
        .replace(Regex("""(^|[^\w*])\*(\S[^*\n]*?\S|\S)\*(?![\w*])"""), "$1$2")
        .replace(Regex("(?m)^ {0,3}#{1,6}[ \t]+"), "")

    /** An action chip under a finished task's update; [artifact] is set for Open report. */
    data class Action(val id: String, val label: String, val taskId: String = "", val runId: String = "", val artifact: RemArtifact? = null)

    /**
     * Open report, Retry review and Run again under the newest update about a finished task. They come only from the
     * task record, never from what Rem wrote, and only when the control would work: a saved report, a task that isn't
     * running, and for Retry review the run the desktop marks `review_retryable` (and a desktop that has that action).
     */
    fun resultActions(message: RemMessage, tasks: List<RemTask>, live: Boolean, reviewRetry: Boolean): List<Action> {
        val work = message.work
        if (!live || message.role == "user" || message.kind != "task_update" || work == null) return emptyList()
        val actions = mutableListOf<Action>()
        message.result?.artifacts?.firstOrNull()?.let { actions.add(Action("open", "Open report", artifact = it)) }
        val task = tasks.firstOrNull { it.id == work.taskId } ?: return actions
        if (task.state == "deleted" || task.activeRun?.active == true) return actions
        // A task waiting for others: retry each prerequisite that didn't succeed, or start it now.
        task.dependency?.let { dependency ->
            dependency.prerequisites.filter { it.canRetry }.forEach { actions.add(Action("retry-after:${it.taskId}", "Retry “${it.title}”", it.taskId)) }
            actions.add(Action("run", "Start now", task.id))
            return actions
        }
        val run = task.lastRun
        // Run on a paused task resumes that same run in its thread.
        if (run != null && run.paused) {
            actions.add(Action("run", "Resume", task.id))
            return actions
        }
        if (reviewRetry && run != null && run.id == work.runId && run.reviewRetryable) actions.add(Action("retry", "Retry review", task.id, run.id))
        actions.add(Action("run", "Run again", task.id))
        return actions
    }

    /**
     * The messages whose task card is the live one: the newest card of each run. A card from before its task had a run
     * (a task on hold) is keyed by the task and gives way to the first card of that task's run.
     */
    fun liveWork(messages: List<RemMessage>): Set<String> {
        val latest = linkedMapOf<String, String>()
        for (message in messages) {
            val work = message.work ?: continue
            if (work.runId.isNotBlank()) { latest[work.runId] = message.id; latest.remove("task:" + work.taskId) }
            else if (work.taskId.isNotBlank()) latest["task:" + work.taskId] = message.id
        }
        return latest.values.toSet()
    }

    /** The note under a request the user queued behind other tasks, as the desktop words it. */
    fun queuedNote(titles: List<String>): String =
        "Queued until ${titles.joinToString(", ") { "“$it”" }.ifBlank { "earlier tasks" }} finished"

    /** Follow-ups show under the newest Rem message only, until you answer it. */
    fun followUpsFor(messages: List<RemMessage>): String? = messages.lastOrNull()?.takeIf { it.role != "user" && it.suggestions.isNotEmpty() }?.id

    /** A long message folds to [preview] dp; only one taller than [threshold] dp folds, so folding hides a useful amount. */
    data class Fold(val preview: Int, val threshold: Int)

    /** About a third of the screen, the same numbers as the desktop's collapseLimits in px. */
    fun collapseLimits(screenHeight: Int): Fold {
        val height = if (screenHeight > 0) screenHeight else 800
        val preview = (height * .3).coerceIn(168.0, 360.0).roundToInt()
        return Fold(preview, (preview * 1.5).roundToInt())
    }

    /** Rem's newest message opens in full, since it is the one being read; older long messages start folded. */
    fun latestRemMessageId(messages: List<RemMessage>): String? = messages.lastOrNull { it.role != "user" }?.id

    /**
     * A message Rem hasn't read yet. The desktop holds new messages unread until you pause, then Rem reads them all
     * together; an older desktop held only messages sent while Rem was still replying. It is sent, so it shows a single
     * check, and once Rem has read it ([RemMessage.read]) a double check, as on the desktop.
     */
    const val WAITING = "waiting"
    const val WAITING_NOTE = "Sent, not read yet"
    const val READ_NOTE = "Read by Rem"
    fun waiting(message: RemMessage): Boolean = message.role == "user" && message.state == WAITING

    /**
     * The line under the chat while Rem replies or waits, such as "Waiting for you to finish typing…". With [secondsLeft]
     * (see [readSecondsLeft]) it counts down as on the desktop: "Waiting for more messages · reading in 7 s".
     */
    fun progressLine(home: RemHome, secondsLeft: Int? = null): String {
        val label = home.turnLabel.ifBlank { if (home.turnState == RemHome.WAITING) "Waiting for more messages" else "" }
        if (label.isBlank()) return "Rem is replying…"
        val countdown = if (home.turnState == RemHome.WAITING) readCountdownText(secondsLeft) else ""
        return if (countdown.isEmpty()) "$label…" else "$label · $countdown"
    }

    /**
     * The progress line of one of a Rem's replies beside its first ([RemOtherReply]): as [progressLine] says the default
     * Rem's, and with the Rem's name as [Rems.laneLine] says an added Rem's.
     */
    fun otherReplyLine(reply: RemOtherReply, person: RemPerson? = null): String = when {
        person != null && !person.isDefault -> Rems.laneLine(person, RemLane("replying", reply.turnLabel, "", ""))
        reply.turnLabel.isBlank() -> "Rem is replying…"
        else -> "${reply.turnLabel.removeSuffix("…")}…"
    }

    /** What the waiting line says after its label: "reading in 7 s", then "reading now"; empty with no countdown. */
    fun readCountdownText(secondsLeft: Int?): String = when {
        secondsLeft == null -> ""
        secondsLeft > 0 -> "reading in $secondsLeft s"
        else -> "reading now"
    }

    /**
     * The whole seconds left before Rem reads, [elapsedMs] after the phone got [home], or null with no countdown: Rem
     * isn't waiting, you are typing, or the desktop is too old to say. It counts from the desktop's [RemHome.readIn], so
     * a phone clock that is off doesn't matter.
     */
    fun readSecondsLeft(home: RemHome, elapsedMs: Long): Int? {
        if (home.turnState != RemHome.WAITING || home.readDueAt.isBlank()) return null
        return secondsLeft(home.readIn, elapsedMs)
    }

    /** The whole seconds left, rounded up, of [readIn] seconds once [elapsedMs] have passed; never below 0. */
    fun secondsLeft(readIn: Int, elapsedMs: Long): Int =
        ((readIn * 1000L - elapsedMs.coerceAtLeast(0) + 999) / 1000).toInt().coerceAtLeast(0)

    /** What Read now sends, or null when it isn't offered: Rem isn't waiting, or the desktop can't take it. */
    fun readNowRequest(home: RemHome?): Pair<String, JSONObject>? =
        if (home != null && home.readNow && home.turnState == RemHome.WAITING) RemHome.READ_NOW to JSONObject() else null

    /** The most unread messages Rem reads in one go, as on the desktop (rem_unread.MAX_BATCH). */
    const val MAX_READ_TOGETHER = 20

    /**
     * The chat as Read now shows it the moment it is tapped, before the desktop answers ([LiveClient.readRemNow]): Rem
     * reading, with no countdown and no Read now, and the messages it reads marked read. Rem reads your own unread
     * messages together, up to [MAX_READ_TOGETHER], or one Raticode sent for you alone. [home] as it is once Rem isn't
     * waiting any more.
     */
    fun readingNow(home: RemHome): RemHome {
        if (home.turnState != RemHome.WAITING) return home
        val batch = mutableSetOf<String>()
        for (message in home.messages.filter(::waiting)) {
            // canEdit marks a message you wrote; one Raticode sent for you is read alone.
            if (!message.canEdit) { if (batch.isEmpty()) batch += message.id; break }
            if (batch.size >= MAX_READ_TOGETHER) break
            batch += message.id
        }
        return home.copy(turnState = "replying", turnLabel = if (batch.size > 1) "Reading your messages" else "Reading your message",
            readDueAt = "", readIn = 0, cancelReply = "",
            messages = home.messages.map { if (it.id in batch) it.copy(state = "", read = true, canEdit = false) else it })
    }

    /** The phone's copy of Rem's reply as it is written, and the attempt (model call) it came from. */
    data class Draft(val text: String = "", val attempt: Long? = null)

    /** Applies a `rem.draft` delta. A gap starts over: the next read asks for the whole draft. */
    fun applyDraft(draft: Draft, delta: RemDraftDelta): Draft = when {
        !delta.replying -> Draft()
        delta.reset -> Draft(delta.text.take(4000), delta.attempt)
        delta.start == draft.text.length -> Draft((draft.text + delta.text).take(4000), delta.attempt ?: draft.attempt)
        else -> Draft()
    }

    /**
     * The next `rem.draft` read. It names the attempt the phone's text came from, so a desktop whose answer to an
     * earlier read was lost still sends the whole new text when Rem started over, instead of adding to old text.
     */
    fun draftRead(draft: Draft): JSONObject = JSONObject().put("since", draft.text.length).apply { draft.attempt?.let { put("attempt", it) } }
}
