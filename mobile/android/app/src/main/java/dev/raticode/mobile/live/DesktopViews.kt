package dev.raticode.mobile.live

import org.json.JSONArray
import org.json.JSONObject
import java.time.ZoneId

/**
 * Phone views of desktop Rem, workflows, source control, settings and usage.
 * The desktop owns this data and carries out every action. The phone keeps only the last answer of a few screens, so they
 * show at once on the next start ([SavedViews]).
 */
object DesktopViews {
    const val MAX_PARTS = 48
    val READS = setOf("overview", "media.image", "media.preview", "rem.home", "rem.draft", "rem.memories", RemDecisions.READ, "rem.notices", "rem.task", "rem.thread", RemSearch.SEARCH, RemSearch.HISTORY, "settings.get", "usage.overview", DeveloperLog.OP, DesktopBrowser.TABS, ThreadAccounts.OP, Computers.READ, Computers.PLACEMENT, Rems.READ) + Kanban.READS + Workflows.READS + SourceControl.READS + FileExplorer.READS + Posts.READS + ComputerRemote.READS
    val ACTIONS = setOf("rem.message", "rem.instruct", RemTaskForm.CREATE, RemTaskForm.EDIT, "rem.task.run", "rem.task.pause", "rem.task.resume",
        "rem.task.delete", "rem.run.cancel", "rem.run.acknowledge", RemHome.DISMISS_ALL, RemHome.CANCEL_REPLY, RemHome.READ_NOW, RemHome.TAKE_BACK, RemHome.SEND_TO, RemHome.COMPUTER_CONTINUE, RemConversations.CHANGE, RemConversations.READ_ALL, Rems.CHANGE, RemTyping.OP, "rem.run.retry_review", RunPause.PAUSE, RunPause.RESUME, RemSleep.WAKE,
        "rem.memory.add", "rem.memory.edit", "rem.memory.forget", "rem.memory.mode", "rem.memory.undo", RemDecisions.CHANGE, VoiceTidy.KEY, "settings.update", "files.link", FileExplorer.OPEN, RemAttachments.OP, DesktopBrowser.OPEN, ThreadAccounts.SIGN_IN, Computers.SET, Computers.PLACE, RunThere.OP) + Kanban.ACTIONS + Workflows.ACTIONS + Workflows.TEST_ACTIONS + Posts.ACTIONS + ComputerRemote.ACTIONS
    val OPERATIONS = READS + ACTIONS

    /** The screen a read or action result refreshes. */
    fun key(op: String, params: JSONObject): String = when (op) {
        // Edit answers with the task's page at its new revision.
        "rem.task", RemTaskForm.EDIT -> "rem.task:" + params.optString("task_id")
        "rem.thread", "rem.instruct" -> "rem.thread:" + params.optString("thread_id")
        "settings.update" -> "settings.get"
        // Changing a computer's limit answers with the whole list.
        Computers.SET -> Computers.READ
        // Changing where work runs answers with every placement.
        Computers.PLACE -> Computers.PLACEMENT
        // A change shown on the tap waits under its own key, so the board isn't busy while it saves.
        Kanban.TICKET -> if (params.optString("only") == Kanban.ONLY_TICKET) Kanban.CHANGE else Kanban.BOARD
        Kanban.PARTICIPANT -> Kanban.BOARD
        Kanban.TIMELINE -> Kanban.timelineKey(params)
        // An added Rem's own self-work (rem_id) answers into its own view, never Rem's.
        Kanban.SELF_WORK, Kanban.SETTINGS, Kanban.SEEN, Kanban.STOP, Kanban.OBJECTIVES, Kanban.WINDOW -> Kanban.selfWorkKey(params.optString("rem_id"))
        "media.image" -> ChatImages.KEY + params.optString("url")
        "media.preview" -> ChatPreviews.KEY + params.optString("url")
        "rem.draft" -> "rem.draft"
        "rem.notices" -> "rem.notices"
        // One search and one page of earlier messages at a time; each answer says what it is for.
        RemSearch.SEARCH -> RemSearch.SEARCH
        RemSearch.HISTORY -> RemSearch.HISTORY
        // Every memory change answers with the memory list; Undo's reply note refreshes with the chat.
        // Continuations must never replace the first page or its poll digest, even on replay.
        "rem.memories" -> if (params.has("cursor")) RemMemories.PAGE else "rem.memories"
        "rem.memory.add", "rem.memory.edit", "rem.memory.forget", "rem.memory.mode", "rem.memory.undo" -> "rem.memories"
        // Every decision change answers with the whole list; the chat's cards read their status from it too.
        RemDecisions.READ, RemDecisions.CHANGE -> RemDecisions.READ
        // Adding, changing or removing a Rem answers with Settings › Rems.
        Rems.READ, Rems.CHANGE -> Rems.READ
        "files.link" -> ChatLinks.KEY + params.optString("href")
        in FileExplorer.READS -> FileExplorer.viewKey(op, params)
        FileExplorer.OPEN -> FileExplorer.KEY + params.optString("project_id") + "\n" + params.optString("path")
        RemAttachments.OP -> RemAttachments.KEY + params.optString("file_id")
        VoiceTidy.KEY -> VoiceTidy.KEY
        // Its answer is never a screen; the phone drops it.
        RemTyping.OP -> RemTyping.OP
        // Pausing all triggers answers on the workflow list, where its switch is.
        Workflows.PAUSE -> Workflows.LIST
        // Trying a model and using it answer with the workflow's tests view.
        Workflows.TESTS, in Workflows.TEST_ACTIONS -> Workflows.testsKey(params.optString("workflow_id"))
        // Each candidate has its own estimate, so a changed choice never shows the last one's cost.
        Workflows.ESTIMATE -> Workflows.ESTIMATE + ":" + params.optString("workflow_id") + "|" + params.optJSONArray("models")?.toString().orEmpty()
        // Run, stop, resume and a trigger's switch refresh the workflow screen, whichever run it shows.
        Workflows.READ, in Workflows.ACTIONS -> Workflows.READ + ":" + params.optString("workflow_id")
        // One trigger's changes at a time, named by its workflow and trigger.
        Workflows.CHANGES -> Workflows.CHANGES + ":" + params.optString("workflow_id") + "/" + params.optString("trigger_id")
        // One run's Ask Rem attachment, read once when asked for; it is never a screen.
        Workflows.FAILURE -> Workflows.failureKey(params)
        // Each filter has its own view, so changing one never shows the last filter's runs as this one's.
        Workflows.RUNS -> Workflows.RUNS + ":" + listOf("since", "status", "workflow_id").joinToString("|") { params.optString(it) }
        in SourceControl.READS - SourceControl.LIST -> SourceControl.viewKey(op, params)
        // Every decision answers with the whole list.
        Posts.DECIDE -> Posts.LIST
        // Answers, Resume and Stop answer with the new status.
        ComputerRemote.CONTROL -> ComputerRemote.STATUS
        // Each thread's menu has its own choices; a new thread's has none.
        ThreadAccounts.OP -> ThreadAccounts.key(params.optString("thread_id"))
        // A sign-in answers with that account's state; provider.accounts carries its code after that.
        ThreadAccounts.SIGN_IN -> ThreadAccounts.signInKey(params)
        else -> if (op.startsWith("rem.")) "rem.home" else op
    }

    fun parse(key: String, json: JSONObject): Any = when (key.substringBefore(':')) {
        "overview" -> DesktopOverview(json.objects("projects").map { it.optString("project_id") to it.optString("name") },
            json.optBoolean("rem"), json.optBoolean("settings"), json.optBoolean("usage"),
            json.optBoolean("media"), json.optBoolean("file_links"), json.optBoolean("workflows"), json.optBoolean("rich_results"),
            json.optBoolean("draft_deltas"), json.optBoolean("review_retry"), json.optBoolean("memories"), json.optBoolean("thread_read"),
            json.optBoolean("rem_notices"), json.optBoolean("voice_tidy"), json.optBoolean("source_control"),
            json.optBoolean("source_control_history"), json.optBoolean("attachment_files"), json.optBoolean("developer_log"),
            json.optBoolean("file_explorer"), fileStreams = json.optBoolean("file_streams"), browser = json.optBoolean("browser"), kanban = json.optBoolean("kanban"), kanbanParticipants = json.optBoolean("kanban_participants"),
            kanbanComments = json.optBoolean("kanban_comments"),
            remNoticesFilter = json.optBoolean("rem_notices_filter"), remNoticesWorkflow = json.optBoolean("rem_notices_workflow"), wakeMac = json.opt(WakeOnLan.FIELD) as? String,
            runPause = json.optBoolean("run_pause"), threadPurge = json.optBoolean("thread_purge"),
            threadEditFork = json.optBoolean("thread_edit_fork"),
            workflowRuns = json.optBoolean("workflows") && json.optBoolean("workflow_runs"),
            workflowTriggers = json.optBoolean("workflows") && json.optBoolean("workflow_triggers"),
            workflowTriggerApproval = json.optBoolean("workflows") && json.optBoolean("workflow_trigger_approval"),
            workflowFailures = json.optBoolean("workflows") && json.optBoolean("workflow_failures"),
            workflowTests = json.optBoolean("workflows") && json.optBoolean("workflow_tests"),
            posts = json.optBoolean("posts"), threadAccounts = json.optBoolean("thread_accounts"),
            accountSignIn = json.optBoolean("account_sign_in"), remDecisions = json.optBoolean("rem_decisions"),
            computers = json.optBoolean("computers"), computerPlacement = json.optBoolean("computer_placement"),
            runThere = json.optBoolean("run_there"), rems = json.optBoolean("rems"), remTaskEdit = json.optBoolean("rem_task_edit"),
            remConversationReads = json.optBoolean("rem_conversation_reads"),
            remConversationRenames = json.optBoolean("rem_conversation_renames"), computerUse = json.optBoolean("computer_use"),
            phoneTools = json.optBoolean("phone_tools"), computerLive = json.optBoolean("computer_live"),
            computerWake = json.optBoolean("computer_wake"))
        Kanban.BOARD -> Kanban.parseBoard(json)
        Computers.READ -> Computers.parse(json)
        Computers.PLACEMENT -> Computers.parsePlacement(json)
        Kanban.SELF_WORK -> Kanban.parseSelfWork(json)
        Kanban.TIMELINE -> Kanban.parseTimeline(json)
        DesktopBrowser.TABS -> DesktopBrowser.parse(json)
        DesktopBrowser.OPEN -> DesktopBrowser.parseSent(json)
        "rem.draft" -> RemDraftDelta(json.optBoolean("replying"), json.optString("turn_label"), json.optInt("start"), json.optString("text"),
            json.optInt("length"), json.optBoolean("reset"), json.optLong("attempt", -1).takeIf { it >= 0 && !json.isNull("attempt") })
        "rem.notices" -> RemNoticeText.parse(json)
        RemSearch.SEARCH -> RemSearch.parse(json)
        RemSearch.HISTORY -> RemHistoryPage(json.objects("messages").map(::remMessage), json.optInt("earlier"),
            TicketMentions.parseIndex(json.optJSONObject("tickets")), json.objects("reply_extras").map(::remMessage))
        Workflows.LIST -> Workflows.parseList(json)
        Workflows.READ -> Workflows.parse(json)
        Workflows.RUNS -> Workflows.parseRuns(json)
        Workflows.CHANGES -> Workflows.parseChanges(json)
        Workflows.TESTS -> Workflows.parseTests(json)
        Workflows.ESTIMATE -> Workflows.parseEstimate(json)
        Posts.LIST -> Posts.parse(json)
        ComputerRemote.STATUS -> ComputerRemote.parse(json)
        in SourceControl.READS -> SourceControl.parseView(key, json)
        in FileExplorer.READS -> FileExplorer.parseView(key, json)
        "rem.home" -> RemHome(json.optString("turn_state", "idle"), json.optString("provider"), json.optString("model"), json.optInt("earlier"),
            json.objects("messages").map(::remMessage), json.objects("tasks").map(::remTask),
            json.optString("files_thread").takeIf(::canonicalId), json.optBoolean("media"), json.optBoolean("file_links"),
            json.optString("turn_label"), json.optString("draft_reply"), json.optBoolean("rich_results"),
            json.optBoolean("draft_deltas"), json.optBoolean("review_retry"), json.optBoolean("memories"),
            json.optBoolean("screen_context"), json.optBoolean("replies"), json.optBoolean("voice_tidy"), json.optBoolean("attachment_files"),
            TicketMentions.parseIndex(json.optJSONObject("tickets")), json.optBoolean("search"), json.optBoolean("run_pause"),
            json.optBoolean("dismiss_all"), json.optBoolean("decisions"), json.optLong("decisions_revision").coerceAtLeast(0),
            json.optInt("decisions_waiting").coerceAtLeast(0), json.optString("cancel_reply").take(128), json.optBoolean("typing"),
            json.optBoolean("edit_cancelled"), json.optBoolean("read_now"), json.optString("read_due_at").take(40),
            json.optInt("read_in").coerceIn(0, 3600), json.optBoolean("edit_unread"),
            // Several Rems: who there is, removed Rems' kept names, and each added Rem's own reply.
            Rems.parse(json.optJSONArray("rems")), Rems.parseFormer(json.optJSONObject("rems_former")),
            Rems.parseLanes(json.optJSONObject("lanes")), Rems.parseIds(json.optJSONArray("waiting_for")),
            // Replies grouped under their root message, with that group's messages from outside these.
            json.optBoolean("reply_groups"), json.objects("reply_extras").map(::remMessage),
            // The Conversations screen: each conversation thread, newest activity first.
            RemConversations.parse(json.optJSONArray("conversation_threads")),
            // Rem's replies to batches it read while its first reply ran, and the message that first one answers.
            otherReplies = Rems.parseOtherReplies(json.optJSONArray("other_replies")), answering = json.optString("answering").take(128),
            // The desktop takes Send to… under a routed message.
            sendTo = json.optBoolean("send_to"), fileStreams = json.optBoolean("file_streams"),
            // Each Rem's fallback standing in now, or why its self-work stopped; none from a desktop without them.
            providerFallbacks = RemFallbacks.parse(json.optJSONArray("provider_fallbacks")),
            conversationSearch = json.optBoolean("conversation_search"),
            conversationPages = json.optBoolean("conversation_pages"), historyId = json.optString("conversation_id").take(128))
        Rems.READ -> Rems.parseSettings(json)
        RemDecisions.READ -> RemDecisions.parse(json)
        "rem.memories" -> RemMemories(json.optString("mode", "on"), json.objects("memories").map {
            RemMemory(it.optString("id"), it.optString("text"), it.optString("created_at"), it.optString("edited_at"), it.optBoolean("added_by_user"),
                it.optString("project").take(200), it.optString("until").take(80), it.optBoolean("ended"), it.optLong("revision")) },
            memoryZone(json), json.optInt("total").takeIf { json.has("total") },
            json.optString("next_cursor").takeIf { !json.isNull("next_cursor") && it.isNotBlank() })
        "rem.task" -> remTask(json).copy(ticketIndex = TicketMentions.parseIndex(json.optJSONObject("tickets")))
        "rem.thread" -> RemThread(json.optString("thread_id"), json.optString("title"), json.optBoolean("running"), json.optInt("earlier"),
            json.objects("messages").map { RemThreadMessage(it.optString("id"), it.optString("role"), it.optString("body"), it.optString("kind"),
                it.optInt("count"), it.objects("steps").map { s -> RemThreadStep(s.optString("kind"), s.optString("title"), s.optString("detail"),
                    s.optString("body"), s.optString("command"), s.optString("status")) }, it.optString("sender"),
                if (it.optString("role") == "user") emptyList() else linkedFiles(it)) })
        DeveloperLog.OP -> DeveloperLog.parse(json)
        "settings.get" -> DesktopSettings(json.optBoolean("available"), json.optInt("pending"),
            json.optJSONObject("values")?.let { v -> v.keys().asSequence().associateWith { k -> v.opt(k)?.takeUnless { it == JSONObject.NULL } } }.orEmpty(),
            json.objects("settings").map { s -> DesktopSetting(s.optString("key"), s.optString("group"), s.optString("label"), s.optString("kind"),
                (s.optJSONArray("options") ?: JSONArray()).let { a -> (0 until a.length()).map { a.getJSONArray(it).let { o -> o.getString(0) to o.getString(1) } } },
                s.optDouble("min", 0.0), s.optDouble("max", 0.0), s.optDouble("step", 1.0)) })
        "usage.overview" -> json.optJSONObject("activity").let { activity -> DesktopUsage(json.optInt("days", 30), json.optString("observed_at"),
            json.objects("accounts").map { a -> UsageAccount(a.optString("label"), a.optString("status"), a.optString("reason"),
                a.objects("windows").map { w -> UsageWindow(w.optString("label"), w.optDoubleOrNull("used_percent"), w.optString("resets_at"), w.optString("id").take(80)) },
                a.optString("provider").take(80), a.optString("profile").take(128), a.optString("observed_at").take(80),
                a.optString("sign_in_state").take(40), a.optJSONObject("rem_next")?.optString("why")?.take(300),
                UsageCards.parseBurndown(a.optJSONObject("weekly_burndown")), a.optBoolean("phone_sign_in")) },
            activity?.optInt("calls") ?: 0, activity?.optLongOrNull("input_tokens"), activity?.optLongOrNull("output_tokens"),
            activity?.objects("providers").orEmpty().map { UsageProvider(it.optString("provider"), it.optInt("calls"), it.optLongOrNull("input_tokens"), it.optLongOrNull("output_tokens"), it.optLongOrNull("total_tokens")) },
            activity?.optLongOrNull("total_tokens"), UsageHistory.parseRange(json.optJSONObject("range")), UsageHistory.parseSeries(json.optJSONObject("series")),
            UsageCosts.parse(json.optJSONObject("api_cost")), UsageVerified.parse(json.optJSONObject("verified_work"))) }
        else -> json
    }

    private fun remMessage(m: JSONObject) = RemMessage(m.optString("id"), m.optString("role"), m.optString("body"), m.optString("created_at"),
        m.optJSONObject("work")?.let { RemWork(it.optString("task_id"), it.optString("run_id"), it.optString("thread_id"), it.optString("title"),
            it.optBoolean("task_available", true), it.optBoolean("thread_available", true), TicketMentions.parseRefs(it.optJSONArray("tickets")),
            it.optString("self_work").take(20), RunPause.by(it.optString("paused_by")), RemDecisions.parseCard(it.optJSONObject("decision")),
            it.optString("state").take(40)) },
        m.optString("state"),
        m.objects("attachments").map { RemFile(it.optString("file_id"), it.optString("name"), it.optLong("size")) },
        m.objects("files").map { RemFile(it.optString("file_id"), it.optString("name"), it.optLong("size"),
            it.optInt("position", -1).takeIf { at -> at >= 0 }?.let { at -> RemFile.Reply(m.optString("id"), at) }) },
        m.optString("details"), m.strings("suggestions").filter { it.isNotBlank() }.take(3),
        m.optJSONObject("meta")?.let { RemMeta(it.optString("provider"), it.optString("model"), it.optDoubleOrNull("seconds")) },
        m.optJSONObject("result")?.let(::remResult), m.optString("kind"), m.optJSONObject("memory")?.let(::remMemoryNote),
        // Only Rem's own replies may suggest phone actions; the phone checks each against its allowlist.
        if (m.optString("role") == "user") PhoneActionList.EMPTY else PhoneActions.parse(m.optJSONArray("phone_actions")),
        m.optString("refers_to").take(128), m.optJSONObject("referenced")?.let { remReference(m.optString("refers_to"), it) },
        // Full paths of files the desktop found in Rem's text; tapping one still goes through files.link.
        if (m.optString("role") == "user") emptyList() else ChatLinks.mentions(m.strings("file_mentions")),
        TicketMentions.parseSelfWork(m.optJSONObject("self_work")).takeIf { m.optJSONObject("work") != null },
        if (m.optString("role") == "user") m.strings("queued_after").filter { it.isNotBlank() }.take(10).map { it.take(160) } else emptyList(),
        if (m.optString("role") == "user") null else m.optJSONObject("self_work_report")?.let(::selfWorkReport),
        // Changes the user asked Rem for, each waiting for OK or settled; only on Rem's own replies.
        if (m.optString("role") == "user") emptyList() else RemDecisions.parseEdits(m.optJSONArray("decision_edits")),
        if (m.optString("role") == "user") emptyList() else linkedFiles(m),
        // Only the user's own messages are read by Rem; one Rem reply can answer several of them.
        m.optString("role") == "user" && m.optBoolean("read"), alsoReferenced(m),
        // Rem's note in place of a reply the user cancelled.
        m.optString("role") != "user" && m.optBoolean("cancelled"),
        // Yours and not read yet: Edit and Take back show under it.
        m.optString("role") == "user" && m.optBoolean("can_edit"),
        // Which Rem wrote it; on yours, which Rems it went to and whether Rem chose.
        if (m.optString("role") == "user") "" else m.optString("rem_id").take(64),
        if (m.optString("role") == "user") m.strings("routed_to").filter { it.isNotBlank() }.take(13).map { it.take(64) } else emptyList(),
        m.optString("role") == "user" && m.optBoolean("auto_routed"),
        // The root of the group of replies it is in, and on a root, what its replies hold.
        m.optString("reply_root").take(128).takeIf { it != m.optString("id") }.orEmpty(), m.optJSONObject("replies")?.let(::remReplies),
        // Why Rem chose, and whether you sent it on yourself; only on your own messages.
        routeGuess = m.optString("role") == "user" && m.optBoolean("route_guess"),
        sentByYou = m.optString("role") == "user" && m.optBoolean("sent_by_you"),
        // Whether its web images load on sight; a desktop that sends no mark gets tap-to-load (ChatImageMode.reply).
        loadWebImages = m.optString("role") != "user" && m.opt("load_web_images") == true,
        // The first message of a self-work thread, with the name self-work gave the thread; only Rem starts one.
        selfWorkThread = if (m.optString("role") == "user") "" else m.optString("self_work_thread").take(128),
        threadTitle = if (m.optString("role") == "user") "" else m.optString("thread_title").take(200),
        replySeq = m.optLong("reply_seq"), previousReplySeq = m.optLong("previous_reply_seq"),
        openQuestion = m.optString("role") != "user" && m.optBoolean("open_question"),
        // What RT Computer Use waits on the user for, on Rem's own lines only.
        computerStep = if (m.optString("role") == "user") null else m.optJSONObject("computer_step")?.let {
            RemComputerStep(it.optString("label").take(80), it.optString("step").take(600), it.optBoolean("open"), it.optString("note").take(200))
        })

    /**
     * What a root message's replies hold: how many, which, the newest card of each task and the files, once each, each
     * file with the tasks whose messages show it. The desktop lists the task heard from most recently last and the files
     * in the order they first showed; past the limits the newest are kept.
     */
    private fun remReplies(r: JSONObject): RemReplies? {
        val ids = r.strings("ids").filter { it.isNotBlank() }.take(RemReplies.MAX_IDS).map { it.take(128) }
        val count = r.optInt("count").coerceAtLeast(ids.size)
        val tasks = r.objects("tasks").takeLast(RemReplies.MAX_TASKS).mapNotNull { t ->
            t.optString("task_id").takeIf { it.isNotBlank() }?.let { id ->
                RemGroupTask(RemWork(id.take(128), t.optString("run_id").take(128), t.optString("thread_id").take(128), t.optString("title").take(160),
                    t.optBoolean("task_available", true), t.optBoolean("thread_available", true), state = t.optString("state").take(40)),
                    t.optString("message_id").take(128))
            }
        }.distinctBy { it.work.taskId }
        return RemReplies(count, ids, tasks, linkedFiles(r, "files", RemReplies.MAX_FILES, newest = true)).takeIf { count > 0 }
    }

    /**
     * The other messages one reply answers, after [RemMessage.referenced]. Each preview names its own message; a blank
     * or repeated one is dropped, and at most [RemMessage.MAX_ALSO_REFERENCED] show.
     */
    private fun alsoReferenced(m: JSONObject): List<RemReference> {
        val first = m.optString("refers_to")
        return m.objects("also_referenced").mapNotNull { remReference(it.optString("id"), it) }
            .filter { it.id != first }.distinctBy { it.id }.take(RemMessage.MAX_ALSO_REFERENCED)
    }

    /**
     * At most 8, each with a file link the phone may send back; instructions and the user's own messages have none. With
     * [newest], the last [limit] are kept rather than the first.
     */
    private fun linkedFiles(m: JSONObject, key: String = "linked_files", limit: Int = 8, newest: Boolean = false) = m.objects(key).mapNotNull { f ->
        (ChatLinks.classify(f.optString("href")) as? ChatLink.File)?.let { link ->
            RemLinkedFile(f.optString("name").take(160).ifBlank { link.name }, f.optLong("size").coerceAtLeast(0), link,
                f.strings("task_ids").filter { it.isNotBlank() }.take(RemReplies.MAX_TASKS).map { it.take(128) })
        }
    }.distinctBy { it.link.destination }.let { if (newest) it.takeLast(limit) else it.take(limit) }

    /** What one period of self-work did, under its report message. An older desktop sends none, and only the body shows. */
    private fun selfWorkReport(r: JSONObject) = RemSelfWorkReport(r.optString("period_id").take(128), r.optString("started_at").take(80),
        r.optString("ended_at").take(80), r.optString("ended_by").take(20),
        r.optJSONObject("counts")?.let { c -> c.keys().asSequence().take(20).mapNotNull { k -> (c.opt(k) as? Number)?.let { k.take(40) to it.toInt().coerceAtLeast(0) } }.toMap() }.orEmpty(),
        r.objects("items").take(30).map { RemSelfWorkItem(it.optString("task_id").take(128), it.optString("run_id").take(128), it.optString("thread_id").take(128),
            it.optString("title").take(160), it.optString("kind").take(20), it.optString("outcome").take(20), TicketMentions.parseRefs(it.optJSONArray("tickets"))) },
        UsageVerified.reportLine(r.optJSONObject("verified_work")), r.optString("headline").take(200),
        r.objects("rows").take(50).filter { it.optString("label").isNotBlank() }.map {
            // A value is at most 400 characters, as the desktop sends it (rem_self_work_stats.VALUE_MAX), such as
            // "Allowance used today" listing several accounts with their caps.
            RemSelfWorkStat(it.optString("key").take(200), it.optString("label").take(80), it.optString("value").take(400), it.optString("group") == "projects")
        })

    /** What a reply shows of the message it refers to. The desktop builds it; the phone only bounds it. */
    private fun remReference(id: String, r: JSONObject): RemReference? = when {
        id.isBlank() || r.optString("id") != id -> null
        r.optBoolean("unavailable") -> RemReference(id.take(128), unavailable = true)
        else -> RemReference(id.take(128), r.optString("role").take(20), r.optString("body").take(300), r.optString("created_at").take(80),
            r.optString("kind").take(40), r.optString("title").take(160), r.optInt("files").coerceIn(0, 99))
    }

    // Older computers omit the zone, and a phone's time zone database can be older than the computer's.
    private fun memoryZone(json: JSONObject): ZoneId? = json.optString("timezone").takeIf { it.length in 1..80 }
        ?.let { runCatching { ZoneId.of(it) }.getOrNull() }

    private fun remMemoryNote(n: JSONObject): RemMemoryNote? {
        fun entries(key: String) = n.objects(key).take(10).map {
            RemMemoryEntry(it.optString("id"), it.optString("text"), it.optBoolean("removed"), it.optString("until").take(80),
                it.optString("skipped").takeIf { reason -> reason in listOf("edited", "forgotten", "unverified") })
        }
        val result = n.optString("undo_result").takeIf { it in listOf("complete", "partial", "none") }
        val note = RemMemoryNote(entries("saved"), entries("updated"), entries("forgotten"), n.optInt("refused"), n.optBoolean("undone"), result, memoryZone(n))
        return note.takeIf { it.saved.isNotEmpty() || it.updated.isNotEmpty() || it.forgotten.isNotEmpty() || it.refused > 0 }
    }

    /** A finished task's card. Every field is optional; an older desktop sends none of it. */
    private fun remResult(r: JSONObject) = RemResult(r.optString("title"), r.optString("type"), r.optString("state"),
        remChecks(r.optJSONObject("checks")),
        r.objects("artifacts").filter { it.optString("href").isNotBlank() }.take(4).map {
            RemArtifact(it.optString("name"), it.optString("title"), it.optString("kind"), it.optLong("size"), it.optString("href")) },
        r.objects("sources").filter { ChatImages.fetchable(it.optString("url")) }.take(8).map {
            RemSource(it.optString("url"), it.optString("title"), it.optString("kind")) },
        r.optString("thread_id"))

    private fun remChecks(c: JSONObject?) = RemChecks(c?.optInt("passed") ?: 0, c?.optInt("failed") ?: 0, c?.optInt("total") ?: 0)

    private fun canonicalId(value: String) = runCatching { java.util.UUID.fromString(value).toString() == value }.getOrDefault(false)

    private fun remRun(r: JSONObject?) = r?.let { RemRun(it.optString("run_id"), it.optString("state"), it.optString("created_at"), it.optString("finished_at"),
        it.optString("summary"), it.optBoolean("needs_user"), it.optBoolean("acknowledged"), it.optString("thread_id"), it.optString("verification_thread_id"),
        it.optString("phase_label"), it.optString("waiting_reason"), remChecks(it.optJSONObject("checks")), it.optBoolean("review_retryable"),
        // Each check with its reason, sent only by a desktop that has them and only for a task's newest runs.
        if (it.has("criteria")) it.objects("criteria").take(40).map { c ->
            RemCheck(c.optString("id").take(128), c.optString("description").take(600), c.optString("result").take(20), c.optString("evidence").take(1500))
        } else null, TicketMentions.parseRefs(it.optJSONArray("tickets")), it.optString("step").take(20),
        RunPause.by(it.optString("paused_by")),
        RemSleep.parse(it.optJSONObject("sleep")),
        RunThere.parse(it.optJSONObject("suggestion")),
        // The review's notes, sent with the checks by a desktop that has them.
        it.objects("review_notes").take(40).map { n ->
            RemReviewNote(n.optString("severity").take(20), n.optString("axis").take(20), n.optString("file").take(500), n.optString("explanation").take(1500))
        }) }

    private fun remTask(t: JSONObject) = RemTask(t.optString("task_id"), t.optString("title"), t.optString("type"), t.optString("state"),
        t.optLong("revision", 1), t.optJSONObject("schedule").let { s -> RemSchedule(s?.optString("kind") ?: "once", s?.optString("at").orEmpty(),
            s?.optString("local_time").orEmpty(), s?.strings("weekdays").orEmpty(), s?.optInt("every_minutes") ?: 0,
            s?.optString("cron").orEmpty().take(120), s?.optString("summary").orEmpty().take(120), s?.optString("timezone").orEmpty().take(80)) },
        t.optString("next_occurrence_at"), t.optString("project_name"), remRun(t.optJSONObject("active_run")), remRun(t.optJSONObject("last_run")),
        t.optString("prompt"), t.optString("provider"), t.optString("model"), t.strings("criteria"),
        t.objects("runs").mapNotNull { remRun(it) }, t.optString("ran_at"), (t.opt("listed") as? Boolean), t.optString("cleanup_at"),
        dependency = t.optJSONObject("dependency")?.let(::remDependency), remId = t.optString("rem_id").take(64).ifBlank { Rems.DEFAULT_ID },
        projectId = t.optString("project_id").take(128))

    /** A waiting task's start condition. Older desktops never send one, and the task reads as before. */
    private fun remDependency(d: JSONObject) = RemDependency(d.optString("state").take(20), d.optString("reason").take(600),
        d.objects("prerequisites").take(10).map { RemPrerequisite(it.optString("task_id").take(128), it.optString("title").take(160),
            it.optString("state").take(20), it.optString("reason").take(300), it.optString("run_id").take(128), it.optString("run_state").take(40),
            it.optBoolean("retryable"), it.optString("kind").take(20).ifBlank { RemPrerequisite.TASK }) })

    private fun JSONObject.objects(key: String): List<JSONObject> = optJSONArray(key)?.let { a -> (0 until a.length()).mapNotNull { a.optJSONObject(it) } }.orEmpty()
    private fun JSONObject.strings(key: String): List<String> = optJSONArray(key)?.let { a -> (0 until a.length()).map { a.optString(it) } }.orEmpty()
    private fun JSONObject.optDoubleOrNull(key: String): Double? = (opt(key) as? Number)?.toDouble()
    private fun JSONObject.optLongOrNull(key: String): Long? = (opt(key) as? Number)?.toLong()
}

/** Joins a result's parts. Partial results are bounded so abandoned requests cannot grow without limit. */
internal class DesktopParts(private val limit: Int = 16) {
    private val pending = LinkedHashMap<String, Array<String?>>()

    /** Returns the complete JSON body once every part arrived. */
    fun add(request: String, payload: JSONObject): JSONObject? {
        val count = payload.getInt("parts")
        val parts = pending.getOrPut(request) { arrayOfNulls(count) }
        require(parts.size == count) { "Result part count changed" }
        val index = payload.getInt("part")
        require(parts[index] == null || parts[index] == payload.getString("body")) { "Conflicting result part" }
        parts[index] = payload.getString("body")
        while (pending.size > limit) pending.remove(pending.keys.first())
        if (parts.any { it == null }) return null
        pending.remove(request)
        val body = parts.joinToString("")
        // Android's org.json recurses once per level with no limit, and a stack overflow is an Error the sync loop
        // doesn't catch, so a deeply nested body would end the app. Too deep is refused like any malformed result.
        require(nestingWithin(body, MAX_DEPTH)) { "Result nested too deeply" }
        return JSONObject(body)
    }

    fun drop(request: String) { pending.remove(request) }

    companion object {
        /** Far deeper than any desktop view nests. */
        const val MAX_DEPTH = 64

        /** True when [text]'s objects and arrays nest at most [limit] deep, counted without recursion. */
        fun nestingWithin(text: String, limit: Int): Boolean {
            var depth = 0
            var inString = false
            var escaped = false
            for (c in text) {
                if (inString) {
                    when {
                        escaped -> escaped = false
                        c == '\\' -> escaped = true
                        c == '"' -> inString = false
                    }
                } else when (c) {
                    '"' -> inString = true
                    '{', '[' -> if (++depth > limit) return false
                    '}', ']' -> depth--
                }
            }
            return true
        }
    }
}

data class DesktopOverview(val projects: List<Pair<String, String>>, val rem: Boolean,
                           val settings: Boolean, val usage: Boolean, val media: Boolean = false, val fileLinks: Boolean = false,
                           val workflows: Boolean = false, val richResults: Boolean = false, val draftDeltas: Boolean = false,
                           val reviewRetry: Boolean = false, val memories: Boolean = false,
                           /** The desktop accepts thread.manage `read` and `unread` from this phone. */
                           val threadRead: Boolean = false,
                           /** The desktop answers `rem.notices`, the read behind Rem's chat alerts. */
                           val remNotices: Boolean = false,
                           /** Voice tidying is on in desktop Settings, so the phone sends dictations through `rem.tidy`. */
                           val voiceTidy: Boolean = false,
                           /** The desktop answers `source_control.list` and `source_control.read`. */
                           val sourceControl: Boolean = false,
                           /** The desktop also answers `source_control.history`, `.commit` and `.diff`. */
                           val sourceControlHistory: Boolean = false,
                           /** The desktop offers any Rem chat attachment with `rem.attachment`. */
                           val attachmentFiles: Boolean = false,
                           /** The desktop answers `developer.log` with its application log. */
                           val developerLog: Boolean = false,
                           /** The desktop answers `files.list` and `files.text` and takes `files.open`. */
                           val fileExplorer: Boolean = false,
                           /** The desktop takes file streams ([FileStreams]). */
                           val fileStreams: Boolean = false,
                           /** The desktop answers `browser.tabs` and takes `browser.open`. */
                           val browser: Boolean = false,
                           /** The desktop answers `kanban.board` and `selfwork.read` and takes their actions. */
                           val kanban: Boolean = false,
                           /** The board also lists its people, and the desktop takes `kanban.participant`. */
                           val kanbanParticipants: Boolean = false,
                           /** The desktop answers `kanban.timeline` and takes a ticket's `comment` action. */
                           val kanbanComments: Boolean = false,
                           /** `rem.notices` takes `include` and `mark`, for alerts about work the phone didn't start. */
                           val remNoticesFilter: Boolean = false,
                           /** `rem.notices` takes the `workflow` switch, for messages workflows send to the phone. */
                           val remNoticesWorkflow: Boolean = false,
                           /** Set only while the desktop's wake setting is on. */
                           val wakeMac: String? = null,
                           /** The desktop takes `rem.run.pause` and `rem.run.resume`, and runs can be `paused`. */
                           val runPause: Boolean = false,
                           /** The desktop takes thread.manage `delete_permanently`, which also removes its archive copy. */
                           val threadPurge: Boolean = false,
                           /** The desktop takes `thread.edit` and `thread.fork`: Edit on your latest message, and Fork thread from here. */
                           val threadEditFork: Boolean = false,
                           /** The desktop answers `workflows.runs`, every workflow's runs in one list. */
                           val workflowRuns: Boolean = false,
                           /** The desktop lists triggers and takes `workflows.trigger` and `workflows.triggers.pause`. */
                           val workflowTriggers: Boolean = false,
                           /** The desktop lists each trigger's approval and takes workflows.trigger.changes and .approve. */
                           val workflowTriggerApproval: Boolean = false,
                           /** The desktop answers `workflows.failure`, what Ask Rem about this failure attaches. */
                           val workflowFailures: Boolean = false,
                           /** The desktop answers `workflows.tests` and `.estimate` and takes `.try` and `.use_model`. */
                           val workflowTests: Boolean = false,
                           /** The desktop answers `posts.list` and takes `posts.decide`. */
                           val posts: Boolean = false,
                           /** The desktop answers `provider.accounts` and takes an `account` with thread creation and settings. */
                           val threadAccounts: Boolean = false,
                           /** The desktop takes `provider.account.sign_in` and passes on a sign-in's link and code. */
                           val accountSignIn: Boolean = false,
                           /** The desktop answers `rem.decisions` and takes `rem.decision.change`. */
                           val remDecisions: Boolean = false,
                           /** The desktop answers `computers.list` and takes `computers.set`. */
                           val computers: Boolean = false,
                           /** The desktop answers `computers.placement` and takes `computers.place`. */
                           val computerPlacement: Boolean = false,
                           /** Waiting runs and tickets carry a suggestion, and the desktop takes `computers.run_there`. */
                           val runThere: Boolean = false,
                           /** The desktop has several Rems: it answers [Rems.READ] and takes [Rems.CHANGE]. */
                           val rems: Boolean = false,
                           /** The desktop takes [RemTaskForm.EDIT] and Done when lines with a new task. */
                           val remTaskEdit: Boolean = false, val remConversationReads: Boolean = false,
                           val remConversationRenames: Boolean = false,
                           /** RT Computer Use is on: the desktop answers `computer.status` and takes `computer.control`. */
                           val computerUse: Boolean = false,
                           /** The desktop takes RT Computer Use's live records ([ComputerLive]). */
                           val computerLive: Boolean = false, val phoneTools: Boolean = false,
                           /** The desktop starts live voice from a phrase with the wake word this phone heard. */
                           val computerWake: Boolean = false)
/**
 * Rem's reply text added since the phone's last `rem.draft` read; [reset] means [text] is the whole draft. [attempt] numbers
 * Rem's model calls within a reply, so a later read can say which one the phone's text came from; an older desktop omits it.
 */
data class RemDraftDelta(val replying: Boolean, val turnLabel: String, val start: Int, val text: String, val length: Int, val reset: Boolean,
                         val attempt: Long? = null)
/**
 * A chat message's link to a task run and its work thread. It outlives the task's place in the task list.
 * The desktop clears the availability flags once it has removed the task or thread; an older desktop omits them.
 */
data class RemWork(val taskId: String, val runId: String, val threadId: String, val title: String,
                   val taskAvailable: Boolean = true, val threadAvailable: Boolean = true,
                   /** Board tickets the run created, worked on or changed, as they were when the message was written. */
                   val tickets: List<RemTicketRef> = emptyList(),
                   /** "ticket", "triage" or "research" for work Rem started on its own; blank for requested work. */
                   val selfWork: String = "",
                   /** For a paused card: "user", or "priority" when self-work made way for the user's own work. */
                   val pausedBy: String = "",
                   /** The question this run brings the user, with Rem's recommendation; null for none or from an older desktop. */
                   val decision: RemDecisionCard? = null,
                   /** The run's state when the message was written; a finished one's update is a result (RemRich.taskResults). */
                   val state: String = "")
/** A file on a Rem chat message: one the phone attached, or one the desktop offered to this phone. */
data class RemFile(val id: String, val name: String, val size: Long, /** Where a file Rem sent is read from, on a desktop with file streams. */
                   val reply: Reply? = null) {
    /** The [position]th file of the reply [message]. */
    data class Reply(val message: String, val position: Int)
}
/**
 * A Rem chat message. [details], [suggestions], [meta] and [result] add to [body], which stays complete on its own:
 * the result card's report links are also in the body, so an older phone or desktop loses nothing.
 * [phoneActions] are cards the user may tap to open another app; the desktop sends them only to the phone that asked.
 */
data class RemMessage(val id: String, val role: String, val body: String, val createdAt: String, val work: RemWork?, val state: String,
                      val attachments: List<RemFile> = emptyList(), val files: List<RemFile> = emptyList(),
                      val details: String = "", val suggestions: List<String> = emptyList(), val meta: RemMeta? = null,
                      val result: RemResult? = null, val kind: String = "", val memory: RemMemoryNote? = null,
                      val phoneActions: PhoneActionList = PhoneActionList.EMPTY,
                      /** The earlier message this one replies to, and what the desktop shows of it. */
                      val refersTo: String = "", val referenced: RemReference? = null,
                      /** Full paths of existing desktop files written in the body or Details, exactly as written. */
                      val fileMentions: List<String> = emptyList(),
                      /** Set on the card of work Rem started on its own; cards of one pass share its batch. */
                      val selfWork: RemSelfWork? = null,
                      /** On a request the user queued behind other tasks: the titles of those tasks. Rem got it once they succeeded. */
                      val queuedAfter: List<String> = emptyList(),
                      /** On the message posted when self-work stops: the tasks it started in that period. */
                      val selfWorkReport: RemSelfWorkReport? = null,
                      /** Changes to decisions the user asked Rem for in this chat, with before and after; OK applies one. */
                      val decisionEdits: List<RemDecisionEdit> = emptyList(),
                      /** Desktop files the message links to, shown under it like the user's attachments. */
                      val linkedFiles: List<RemLinkedFile> = emptyList(),
                      /** Your message once Rem has read it; a message still [RemRich.WAITING] is sent but not read yet. */
                      val read: Boolean = false,
                      /** The other messages this reply answers, each shown as a quote under [referenced]. */
                      val alsoReferenced: List<RemReference> = emptyList(),
                      /** Rem's note in place of a reply the user cancelled; Edit shows under their message (RemRich.editableCancelledRequest). */
                      val cancelled: Boolean = false,
                      /** Your message that Rem hasn't read yet, which you can still edit or take back (RemRich.unreadActions). */
                      val canEdit: Boolean = false,
                      /** The Rem that wrote it; blank is the default Rem ([Rems]). */
                      val remId: String = "",
                      /** On your message: the Rems it went to, and whether Rem picked them ([autoRouted]) rather than you. */
                      val routedTo: List<String> = emptyList(),
                      val autoRouted: Boolean = false,
                      /** The root of the group of replies this message is in; blank for a message at the top level. */
                      val replyRoot: String = "",
                      /** On a root message: what its replies hold. Null on any other message or from an older desktop. */
                      val replies: RemReplies? = null,
                      /** On your auto-routed message: Rem couldn't decide and gave the work to the first Rem with the project. */
                      val routeGuess: Boolean = false,
                      /** On your message: you sent it to the Rem in [routedTo] with Send to…. */
                      val sentByYou: Boolean = false,
                      /** Rem's reply that used web tools (it or its result has sources): its web images load on sight. */
                      val loadWebImages: Boolean = false,
                      /**
                       * On the first message of a self-work thread: its key, such as "objective:<id>", and the name self-work gave
                       * it ([threadTitle]). Blank on any other message or from an older desktop ([RemConversations.selfWorkLine]).
                       */
                      val selfWorkThread: String = "", val threadTitle: String = "",
                      val replySeq: Long = 0, val previousReplySeq: Long = 0,
                      /** Something waits on the user (an @You question or [computerStep]); it shows even while its group's replies are closed. */
                      val openQuestion: Boolean = false,
                      /** What only the user can do before RT Computer Use goes on; null on any other message or from an older desktop. */
                      val computerStep: RemComputerStep? = null) {
    /** How the message's web images load (ChatMarkdown's images). */
    val imageMode get() = ChatImageMode.reply(loadWebImages)

    companion object {
        const val MAX_ALSO_REFERENCED = 20
    }
}
/**
 * A root message's replies, as the desktop sums them up: [count] replies, their [ids] oldest first, the newest card of
 * each task the group carries ([tasks], the root's own first) and the [files] its messages link, sent or saved, once each.
 */
data class RemReplies(val count: Int, val ids: List<String> = emptyList(), val tasks: List<RemGroupTask> = emptyList(),
                      val files: List<RemLinkedFile> = emptyList()) {
    companion object {
        const val MAX_IDS = 200
        const val MAX_TASKS = 30
        const val MAX_FILES = 40
    }
}
/** One task in a group of replies: its newest card, and [messageId], the card that started it. */
data class RemGroupTask(val work: RemWork, val messageId: String = "")
/**
 * A desktop file a Rem message links to. [link] is the link exactly as the message writes it: opening the file sends
 * it with `files.link`, the same request as tapping the link, so the desktop checks the file again. Nothing is copied
 * until then.
 */
data class RemLinkedFile(val name: String, val size: Long, val link: ChatLink.File, val taskIds: List<String> = emptyList())
/**
 * One period of self-work, from when it started to when it stopped. [endedBy] is `window`, `user` or `condition`; [counts]
 * holds `started`, `finished`, `paused`, `blocked`, `tickets_created`, `tickets_moved` and `proposals`.
 */
data class RemSelfWorkReport(val periodId: String, val startedAt: String, val endedAt: String, val endedBy: String,
                             val counts: Map<String, Int>, val items: List<RemSelfWorkItem>,
                             /** "3 of 4 tickets passed review first time.", blank from an older desktop or with nothing accepted. */
                             val verifiedLine: String = "",
                             /** "Self-work report: 9:00 AM today to 11:00 AM today (UTC)"; blank from an older desktop. */
                             val headline: String = "",
                             /** The report's numbers in the desktop's order; an older desktop sends none, and the body shows instead. */
                             val stats: List<RemSelfWorkStat> = emptyList())
/** One number of a self-work report, such as "Commits landed" and "4 from 2 tasks"; [project] rows go under By project. */
data class RemSelfWorkStat(val key: String, val label: String, val value: String, val project: Boolean = false)
/** A task self-work started: [kind] is `ticket`, `research` or `triage`; [outcome] `finished`, `running`, `paused`, `blocked`, `failed` or `stopped`. */
data class RemSelfWorkItem(val taskId: String, val runId: String, val threadId: String, val title: String, val kind: String, val outcome: String,
                           val tickets: List<RemTicketRef> = emptyList())
/**
 * The message a reply refers to: who wrote it, when, and its opening words. [unavailable] means it is no longer in
 * Rem's chat, such as after the history was cleared; the reply itself stays.
 */
data class RemReference(val id: String, val role: String = "", val body: String = "", val createdAt: String = "",
                        val kind: String = "", val title: String = "", val files: Int = 0, val unavailable: Boolean = false)
/** One memory a reply saved, changed or forgot. [removed] means the user later forgot it, so its words are gone.
 *  [until] is the end date Rem proposed when it saved a fact tied to a date or event; empty for none. */
data class RemMemoryEntry(val id: String, val text: String, val removed: Boolean, val until: String = "", val skipped: String? = null)
/** What one Rem reply did to its memory, with how many secret-looking items it skipped. The desktop can undo it once. */
data class RemMemoryNote(val saved: List<RemMemoryEntry>, val updated: List<RemMemoryEntry>, val forgotten: List<RemMemoryEntry>,
                         val refused: Int, val undone: Boolean, val undoResult: String? = null, val timezone: ZoneId? = null) {
    val undoable get() = !undone && (saved.isNotEmpty() || updated.isNotEmpty() || forgotten.isNotEmpty())
}
/** A fact or preference Rem remembers on the desktop. */
/** [project] names the project the memory belongs to; empty when it applies to every project.
 *  [until] is when Rem stops using it (empty for never); [ended] says that has passed, so it is kept but not sent. */
data class RemMemory(val id: String, val text: String, val createdAt: String, val editedAt: String, val addedByUser: Boolean, val project: String = "",
                     val until: String = "", val ended: Boolean = false, val revision: Long = 0)
/** [mode] is "on" (use and save), "paused" (use, save nothing new) or "off" (neither). */
data class RemMemories(val mode: String, val memories: List<RemMemory>, val timezone: ZoneId? = null,
                       val total: Int? = null, val nextCursor: String? = null) {
    // Older computers send the whole list up to 500, without saying whether they stopped there.
    val complete get() = nextCursor == null && (total?.let { it == memories.size } ?: (memories.size < 500))

    fun append(page: RemMemories): RemMemories? {
        if (nextCursor == null || total == null || page.total != total || page.memories.isEmpty() ||
            page.nextCursor == nextCursor) return null
        val rows = memories + page.memories
        if (rows.size > total || (rows.size == total) != (page.nextCursor == null)) return null
        val ids = HashSet<String>()
        if (rows.any { it.id.isBlank() || !ids.add(it.id) }) return null
        return copy(memories = rows, nextCursor = page.nextCursor)
    }

    companion object { const val PAGE = "rem.memories:page" }
}
/**
 * Under Rem's line about RT Computer Use's goal: [step], what only the user can do or what went wrong, named by [label].
 * While [open], [RemHome.COMPUTER_CONTINUE] goes on with the same goal; afterwards [note] says what became of it.
 */
data class RemComputerStep(val label: String, val step: String, val open: Boolean, val note: String)
/** The chat model and how long Rem took to reply. */
data class RemMeta(val provider: String, val model: String, val seconds: Double?)
data class RemChecks(val passed: Int, val failed: Int, val total: Int)
/** A saved report. [href] is the path exactly as the message's own link names it, which is what `files.link` accepts. */
data class RemArtifact(val name: String, val title: String, val kind: String, val size: Long, val href: String)
/** A web page the worker cited, read or found. */
data class RemSource(val url: String, val title: String, val kind: String)
data class RemResult(val title: String, val type: String, val state: String, val checks: RemChecks, val artifacts: List<RemArtifact>,
                     val sources: List<RemSource>, val threadId: String)
data class RemRun(val id: String, val state: String, val createdAt: String, val finishedAt: String, val summary: String,
                  val needsUser: Boolean, val acknowledged: Boolean, val threadId: String, val verificationThreadId: String,
                  val phaseLabel: String = "", val waitingReason: String = "", val checks: RemChecks = RemChecks(0, 0, 0),
                  val reviewRetryable: Boolean = false,
                  /** Null when the desktop sent counts only: an older desktop, or a task list rather than one task. */
                  val details: List<RemCheck>? = null,
                  /** Board tickets this run created, worked on or changed. */
                  val tickets: List<RemTicketRef> = emptyList(),
                  /** "plan", "work" or "check" from the desktop; blank from an older one, where [state] decides. */
                  val step: String = "",
                  /** For a paused run: "user", or "priority" when self-work made way for the user's own work. */
                  val pausedBy: String = "",
                  /** The worker's sleep while it waits for something outside Raticode; null when awake or from an older desktop. */
                  val sleep: RemSleep? = null,
                  /** A paired desktop with room while this run waits, offered as Run there; null otherwise or from an older desktop. */
                  val suggestion: RunThere.Suggestion? = null,
                  /** Review findings that never sent the work back; empty from an older desktop or a task list. */
                  val notes: List<RemReviewNote> = emptyList()) {
    /** Neither running nor finished: kept with its thread and worktree until it is resumed. */
    val paused get() = state == RunPause.PAUSED
    val active get() = state in RemRich.ACTIVE_RUN
    val attention get() = state in setOf("blocked", "failed", "outcome_unknown") && !acknowledged
}
/**
 * A worker that parked itself while it waits for something outside Raticode, such as a CI run. It holds no worker on
 * the desktop and wakes in the same thread at [until]. Only a desktop that sends this accepts [WAKE], so its presence
 * is what offers Wake now; an older desktop sends none and the phone shows its waiting reason instead.
 */
data class RemSleep(val waitingFor: String, val until: String, val wakes: Int, val sleptMinutes: Int, val budgetMinutes: Int) {
    companion object {
        const val WAKE = "rem.run.wake"
        fun parse(json: JSONObject?): RemSleep? = json?.let {
            RemSleep(it.optString("waiting_for").take(160), it.optString("until").take(80), it.optInt("wakes").coerceIn(0, 1000),
                it.optInt("slept_minutes").coerceAtLeast(0), it.optInt("budget_minutes").coerceAtLeast(0))
        }
    }
}
/**
 * A task's schedule. [cron] is a Custom schedule's expression and [summary] the desktop's words for it, such as
 * "Weekdays at 9:00", empty for an unusual expression; an older desktop sends neither. [timezone] is the zone
 * [localTime] and [cron] are read in.
 */
data class RemSchedule(val kind: String, val at: String, val localTime: String, val weekdays: List<String>, val everyMinutes: Int,
                       val cron: String = "", val summary: String = "", val timezone: String = "")
data class RemTask(val id: String, val title: String, val type: String, val state: String, val revision: Long, val schedule: RemSchedule,
                   val nextAt: String, val project: String, val activeRun: RemRun?, val lastRun: RemRun?, val prompt: String = "",
                   val provider: String = "", val model: String = "", val criteria: List<String> = emptyList(), val runs: List<RemRun> = emptyList(),
                   val ranAt: String = "", val listed: Boolean? = null, val cleanupAt: String = "",
                   /** The board tickets this task's runs name, by key, as they are now; only on a single task's read. */
                   val ticketIndex: Map<String, RemTicket> = emptyMap(),
                   /** Set while the task waits for other tasks to succeed before its first run. */
                   val dependency: RemDependency? = null,
                   /** The Rem whose task it is; an older desktop sends none, and the task is Rem's. */
                   val remId: String = Rems.DEFAULT_ID,
                   /** Its project by catalog ID, which Edit preselects; only on a single task's read, blank without one. */
                   val projectId: String = "")
/** What a waiting task waits for: [state] is `waiting`, `held` (one of them didn't succeed) or `met`, with [reason] in words. */
data class RemDependency(val state: String, val reason: String, val prerequisites: List<RemPrerequisite>) {
    val held get() = state == "held"
}
/**
 * One condition a waiting task needs. [kind] is `task` (a named task that must succeed, and what an older desktop sends),
 * `run` (a run that was going when the user asked, which only has to end), `idle` (nothing else running), `time` or
 * `self_work` (the self-work window ending). [retryable] means Run now on it would try it again.
 */
data class RemPrerequisite(val taskId: String, val title: String, val state: String, val reason: String, val runId: String,
                           val runState: String, val retryable: Boolean, val kind: String = TASK) {
    /** Only a named task can be run again, and only one the desktop names. */
    val canRetry get() = retryable && kind == TASK && taskId.isNotBlank()
    /** The task behind it, to open; a time, self-work or idle condition has none. */
    val opensTask get() = taskId.isNotBlank() && (kind == TASK || kind == RUN)

    companion object {
        const val TASK = "task"
        const val RUN = "run"
        const val IDLE = "idle"
        const val TIME = "time"
        const val SELF_WORK = "self_work"
    }
}

/**
 * The phone's Rem task list: whatever ran most recently first, without one-time tasks that already finished.
 * The desktop keeps those for the chat's links and removes them itself later; the phone deletes nothing.
 */
object RemTaskList {
    private val ENDED = setOf("succeeded", "cancelled", "failed", "blocked", "outcome_unknown")

    /**
     * A one-time task whose run ended and needs nothing more from the user. A failed run stays listed until dismissed.
     * The desktop's `listed` decides when present; the same rule covers an older desktop that sends every task.
     */
    fun finishedOnce(task: RemTask): Boolean {
        task.listed?.let { return !it }
        val last = task.lastRun ?: return false
        return task.schedule.kind == "once" && task.activeRun?.active != true && task.nextAt.isBlank() && last.finishedAt.isNotBlank() &&
            last.state in ENDED && !last.attention
    }

    /**
     * Running tasks first, since they are running now; then by the desktop's `ran_at`. Without it (an older desktop)
     * by when the last run finished, and tasks that never ran keep the desktop's order at the end.
     */
    fun shown(tasks: List<RemTask>): List<RemTask> = tasks.filterNot(::finishedOnce)
        .sortedWith(compareByDescending<RemTask> { it.activeRun?.active == true }.thenByDescending(::ranAt))

    private fun ranAt(task: RemTask): java.time.Instant? {
        instant(task.ranAt)?.let { return it }
        val run = task.activeRun?.takeIf { it.active } ?: task.lastRun ?: return null
        return instant(if (run.active) run.createdAt else run.finishedAt.ifBlank { run.createdAt })
    }

    private fun instant(value: String) = runCatching { java.time.OffsetDateTime.parse(value).toInstant() }.getOrNull()
}
/**
 * [turnLabel] says what Rem is doing while it replies, or why it waits; [draftReply] is its reply as it is being written.
 * [turnState] is `idle`, `replying`, or [WAITING] while Rem holds unread messages and hasn't started reading them.
 */
data class RemHome(val turnState: String, val provider: String, val model: String, val earlier: Int, val messages: List<RemMessage>, val tasks: List<RemTask>,
                   val filesThread: String? = null, val media: Boolean = false, val fileLinks: Boolean = false,
                   val turnLabel: String = "", val draftReply: String = "", val richResults: Boolean = false,
                   val draftDeltas: Boolean = false, val reviewRetry: Boolean = false, val memories: Boolean = false,
                   /** The desktop accepts screen text with a Rem message, for that reply only. */
                   val screenContext: Boolean = false,
                   /** The desktop accepts `refers_to` with a Rem message and shows each message's [RemMessage.referenced]. */
                   val replies: Boolean = false,
                   /** Voice tidying is on in desktop Settings. */
                   val voiceTidy: Boolean = false,
                   /** The desktop offers any Rem chat attachment with `rem.attachment`. */
                   val attachmentFiles: Boolean = false,
                   /** Board tickets named in these messages and on these tasks, by key. Only these keys show as ticket pills. */
                   val tickets: Map<String, RemTicket> = emptyMap(),
                   /** The desktop searches its whole saved chat (`rem.search`) and pages back through it (`rem.history`). */
                   val search: Boolean = false,
                   /** The desktop takes `rem.run.pause` and `rem.run.resume`. */
                   val runPause: Boolean = false,
                   /** The desktop takes [DISMISS_ALL]; an older one would refuse it, so the phone offers Dismiss all only then. */
                   val dismissAll: Boolean = false,
                   /** The desktop answers `rem.decisions` and takes `rem.decision.change`; task updates carry their question's status now. */
                   val decisions: Boolean = false,
                   /** The decisions' revision when this was read, sent back with a change made from a chat card. */
                   val decisionsRevision: Long = 0,
                   /** Requests waiting for the user plus Rem's own auto-mode answers to confirm. */
                   val decisionsWaiting: Int = 0,
                   /**
                    * The message whose reply [CANCEL_REPLY] stops now, while Rem reads, thinks or retries; empty once Rem acts on
                    * its reply, when it isn't replying, or from an older desktop that can't cancel one.
                    */
                   val cancelReply: String = "",
                   /** The desktop takes [RemTyping.OP]; an older one would refuse it, so the phone sends it only then. */
                   val typing: Boolean = false,
                   /**
                    * The desktop takes `replaces` and `attachments_from` with a Rem message and marks a cancelled reply's note,
                    * so the phone offers Edit after Cancel; an older one would send the edit as a new message.
                    */
                   val editCancelled: Boolean = false,
                   /** The desktop takes [READ_NOW], so the phone offers Read now while Rem waits; an older one would refuse it. */
                   val readNow: Boolean = false,
                   /**
                    * While Rem waits with a countdown, when it reads the unread messages ([readDueAt], the desktop's clock) and
                    * the seconds left as the desktop counted them ([readIn]); empty and 0 while you type or Rem isn't waiting.
                    */
                   val readDueAt: String = "",
                   val readIn: Int = 0,
                   /**
                    * The desktop takes `replaces` naming a message Rem hasn't read, which the edit takes the place of, and [TAKE_BACK],
                    * so the phone offers Edit and Take back under unread messages; an older one would send the edit as a new message.
                    */
                   val editUnread: Boolean = false,
                   /** Every Rem, the default first; just Rem from a desktop without several Rems. */
                   val rems: List<RemPerson> = listOf(Rems.DEFAULT),
                   /** Removed Rems' names and pictures, for their old messages. */
                   val remsFormer: Map<String, RemPerson> = emptyMap(),
                   /** Each added Rem's own reply, by its id. */
                   val lanes: Map<String, RemLane> = emptyMap(),
                   /** While Rem waits to read: the Rems the unread messages go to, such as Cody for "@Cody …"; empty otherwise. */
                   val waitingFor: List<String> = emptyList(),
                   /**
                    * The desktop groups replies under their root message ([RemMessage.replyRoot], [RemMessage.replies]); an older
                    * one doesn't, and its replies show in place with their quotes.
                    */
                   val replyGroups: Boolean = false,
                   /** The roots and replies of the groups [messages] touch that aren't among them, oldest first. */
                   val replyExtras: List<RemMessage> = emptyList(),
                   /** Each conversation thread, newest activity first; empty from an older desktop, which has no such list. */
                   val conversationThreads: List<RemConversationThread>? = null,
                   /** Rem's replies beside its first, each to messages read while that one ran; none from an older desktop. */
                   val otherReplies: List<RemOtherReply> = emptyList(),
                   /** The message Rem's first reply answers while it replies; blank otherwise or from an older desktop. */
                   val answering: String = "",
                   /** The desktop takes [SEND_TO], so the phone offers Send to… beside a routed message's note; an older one would refuse it. */
                   val sendTo: Boolean = false,
                   /** The desktop takes file streams ([FileStreams]). */
                   val fileStreams: Boolean = false,
                   /** Each Rem's fallback provider standing in now, or why its self-work stopped, for the banners above the chat. */
                   val providerFallbacks: List<RemFallbackItem> = emptyList(),
                   /** Name search and direct conversation reads, when the computer supports both. */
                   val conversationSearch: Boolean = false,
                   /** rem.history can read one conversation by its first message. */
                   val conversationPages: Boolean = false,
                   /** The desktop replaces this ID when it clears Rem's history. */
                   val historyId: String = "") {
    /** Whether the user added Rems, so names and pictures show. */
    val severalRems get() = rems.size > 1
    /** Rem is reading and replying, or holding unread messages until you finish: either way its progress line shows. */
    val busy get() = turnState == "replying" || turnState == WAITING

    companion object {
        /** Rem holds unread messages until 10 s pass after the newest one and after you last typed or dictated. */
        const val WAITING = "waiting"
        /** Dismiss all: every task update in one action, with the `run_ids` the phone showed. */
        const val DISMISS_ALL = "rem.run.acknowledge_all"
        /** Cancel beside Rem's progress line, with the `message_id` it stops. */
        const val CANCEL_REPLY = "rem.reply.cancel"
        /** Read now beside "Waiting for more messages": Rem reads every unread message at once, still together. */
        const val READ_NOW = "rem.read_now"
        /** Take back under a message Rem hasn't read, with the `message_id`: Rem never reads it. */
        const val TAKE_BACK = "rem.take_back"
        /** Send to… beside a routed message's note, with the `message_id` and the `rem_id` that answers it instead. */
        const val SEND_TO = "rem.send_to"
        /** Continue under what RT Computer Use waits for, with the `message_id`: its goal goes on where it stopped. */
        const val COMPUTER_CONTINUE = "rem.computer_continue"
    }
}
/** One merged tool or thinking step from a worker's thoughts, as the desktop's thought list shows it. */
data class RemThreadStep(val kind: String, val title: String, val detail: String, val body: String, val command: String, val status: String)
/** A work thread entry. Kind `thoughts` is one run of steps: [count] in all, the newest of them in [steps]. */
data class RemThreadMessage(val id: String, val role: String, val body: String, val kind: String,
                            val count: Int = 0, val steps: List<RemThreadStep> = emptyList(),
                            /** Who wrote an instruction: `rem` or `user`; empty from an older desktop. */
                            val sender: String = "",
                            /** Desktop files a worker's reply links to, shown under it as in Rem's chat. */
                            val linkedFiles: List<RemLinkedFile> = emptyList())
data class RemThread(val id: String, val title: String, val running: Boolean, val earlier: Int, val messages: List<RemThreadMessage>)
data class DesktopSetting(val key: String, val group: String, val label: String, val kind: String, val options: List<Pair<String, String>>,
                          val min: Double, val max: Double, val step: Double)
data class DesktopSettings(val available: Boolean, val pending: Int, val values: Map<String, Any?>, val items: List<DesktopSetting>)
/** [id] names the window ("five_hour", "seven_day"); blank from an older desktop. */
data class UsageWindow(val label: String, val usedPercent: Double?, val resetsAt: String, val id: String = "")
/**
 * One provider account on the Usage page. [signInState] is an account row's own sign-in state and
 * [remNext] the reason Rem picks this account next under "choose by usage"; an older desktop sends neither.
 */
data class UsageAccount(val label: String, val status: String, val reason: String, val windows: List<UsageWindow>,
                        val provider: String = "", val profile: String = "", val observedAt: String = "",
                        val signInState: String = "", val remNext: String? = null,
                        /** The current weekly window's readings and pace; null from an older desktop or without a weekly window. */
                        val weekly: UsageBurndown? = null,
                        /** The desktop can sign this account in from the phone (provider.account.sign_in). */
                        val phoneSignIn: Boolean = false)
data class UsageProvider(val provider: String, val calls: Int, val inputTokens: Long?, val outputTokens: Long?, val totalTokens: Long? = null)
/** [range] and [series] are null from a desktop that only shows the last [days] days. */
data class DesktopUsage(val days: Int, val observedAt: String, val accounts: List<UsageAccount>, val calls: Int, val inputTokens: Long?,
                        val outputTokens: Long?, val providers: List<UsageProvider>, val totalTokens: Long? = null,
                        val range: UsageRangeInfo? = null, val series: UsageSeries? = null,
                        /** Null from a desktop without the API-price estimate. */
                        val apiCost: UsageCost? = null,
                        /** Null from a desktop without Usage › Verified work. */
                        val verifiedWork: VerifiedWork? = null)
