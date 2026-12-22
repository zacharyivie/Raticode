package dev.raticode.mobile.live

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.Instant

/** The phone's rich Rem parts follow the same rules as the desktop's remRich.js, highlight.js and remChart.js. */
class RemRichTest {
    private fun states(state: String, reachedCheck: Boolean = false) = RemRich.steps(state, reachedCheck).map { it.state.name }

    @Test fun longMessagesFoldToAThirdOfTheScreenLikeTheDesktop() {
        assertEquals(RemRich.Fold(282, 423), RemRich.collapseLimits(940))
        assertEquals(RemRich.Fold(240, 360), RemRich.collapseLimits(800))
        assertEquals(RemRich.Fold(168, 252), RemRich.collapseLimits(360))
        assertEquals(RemRich.Fold(360, 540), RemRich.collapseLimits(2160))
        assertEquals(RemRich.collapseLimits(800), RemRich.collapseLimits(0))
    }

    @Test fun remsNewestMessageIsTheOneThatOpensInFull() {
        fun message(id: String, role: String) = RemMessage(id, role, "Text", "", null, "")
        assertEquals("c", RemRich.latestRemMessageId(listOf(message("a", "rem"), message("b", "user"), message("c", "rem"), message("d", "user"))))
        assertNull(RemRich.latestRemMessageId(listOf(message("b", "user"))))
    }

    @Test fun aMessageTheDesktopHoldsWhileRemRepliesShowsAsWaiting() {
        val home = DesktopViews.parse("rem.home", JSONObject().put("turn_state", "replying").put("messages", JSONArray()
            .put(JSONObject().put("id", "a").put("role", "user").put("body", "What is running?").put("created_at", "t"))
            .put(JSONObject().put("id", "b").put("role", "user").put("body", "And what finished?").put("created_at", "t").put("state", "waiting")))) as RemHome
        assertEquals(listOf(false, true), home.messages.map { RemRich.waiting(it) })
        // Rem's own messages never wait.
        assertEquals(false, RemRich.waiting(RemMessage("c", "rem", "Hi", "", null, "waiting")))
    }

    @Test fun yourMessagesShowWhetherRemHasReadThem() {
        val home = DesktopViews.parse("rem.home", JSONObject().put("turn_state", "waiting").put("messages", JSONArray()
            .put(JSONObject().put("id", "a").put("role", "user").put("body", "Check the build").put("created_at", "t").put("read", true))
            .put(JSONObject().put("id", "r").put("role", "rem").put("body", "On it.").put("created_at", "t").put("read", true))
            .put(JSONObject().put("id", "b").put("role", "user").put("body", "And the docs").put("created_at", "t").put("state", "waiting")))) as RemHome
        // Read by Rem, Rem's own (never marked), and sent but not read yet.
        assertEquals(listOf(true, false, false), home.messages.map { it.read })
        assertEquals(listOf(false, false, true), home.messages.map { RemRich.waiting(it) })
        // An older desktop sends no read flag: nothing is marked read.
        val older = DesktopViews.parse("rem.home", JSONObject().put("messages", JSONArray()
            .put(JSONObject().put("id", "a").put("role", "user").put("body", "Hi")))) as RemHome
        assertFalse(older.messages.single().read)
    }

    @Test fun whileRemWaitsForYouItSaysWhyWithoutCancel() {
        val typing = DesktopViews.parse("rem.home", JSONObject().put("turn_state", "waiting")
            .put("turn_label", "Waiting for you to finish typing").put("cancel_reply", "")) as RemHome
        assertTrue(typing.busy)
        assertEquals("Waiting for you to finish typing…", RemRich.progressLine(typing))
        assertEquals("", typing.cancelReply)
        // Without a label, still not "replying".
        val bare = DesktopViews.parse("rem.home", JSONObject().put("turn_state", "waiting")) as RemHome
        assertEquals("Waiting for more messages…", RemRich.progressLine(bare))
        val replying = DesktopViews.parse("rem.home", JSONObject().put("turn_state", "replying")
            .put("turn_label", "Reading your messages")) as RemHome
        assertTrue(replying.busy)
        assertEquals("Reading your messages…", RemRich.progressLine(replying))
        assertFalse((DesktopViews.parse("rem.home", JSONObject()) as RemHome).busy)
    }

    @Test fun oneReplyCanAnswerSeveralMessages() {
        fun preview(id: String, body: String) = JSONObject().put("id", id).put("role", "user").put("body", body).put("created_at", "t")
            .put("kind", "").put("title", "").put("files", 0)
        val also = JSONArray().put(preview("b", "And the docs")).put(JSONObject().put("id", "gone").put("unavailable", true))
            // The first message again, a preview without an ID and a repeat are dropped.
            .put(preview("a", "Check the build")).put(preview("", "Nobody")).put(preview("b", "And the docs"))
        val home = DesktopViews.parse("rem.home", JSONObject().put("messages", JSONArray()
            .put(JSONObject().put("id", "r").put("role", "rem").put("body", "Both done.").put("refers_to", "a")
                .put("referenced", preview("a", "Check the build")).put("also_referenced", also)))) as RemHome
        val reply = home.messages.single()
        assertEquals("a", reply.referenced!!.id)
        assertEquals(listOf("b", "gone"), reply.alsoReferenced.map { it.id })
        assertEquals("And the docs", reply.alsoReferenced[0].body)
        assertTrue(reply.alsoReferenced[1].unavailable)
        // At most 20, however many the desktop sends.
        val many = JSONArray().apply { (1..30).forEach { put(preview("m$it", "Message $it")) } }
        val capped = DesktopViews.parse("rem.home", JSONObject().put("messages", JSONArray()
            .put(JSONObject().put("id", "r").put("role", "rem").put("body", "x").put("also_referenced", many)))) as RemHome
        assertEquals(RemMessage.MAX_ALSO_REFERENCED, capped.messages.single().alsoReferenced.size)
        // An older desktop sends one reference at most.
        assertTrue((DesktopViews.parse("rem.home", JSONObject().put("messages", JSONArray()
            .put(JSONObject().put("id", "r").put("role", "rem").put("body", "x")))) as RemHome).messages.single().alsoReferenced.isEmpty())
    }

    @Test fun stepsFollowTheRunAndSayTheirStateInWords() {
        assertEquals(listOf("CURRENT", "TODO", "TODO", "TODO"), states("queued"))
        assertEquals(listOf("DONE", "CURRENT", "TODO", "TODO"), states("executing"))
        assertEquals(listOf("DONE", "DONE", "CURRENT", "TODO"), states("repairing"))
        assertEquals(listOf("DONE", "DONE", "DONE", "DONE"), states("succeeded"))
        assertEquals(listOf("DONE", "STOPPED", "TODO", "TODO"), states("failed"))
        assertEquals(listOf("DONE", "DONE", "STOPPED", "TODO"), states("blocked", reachedCheck = true))
        assertTrue(RemRich.steps("mystery").isEmpty())
        assertEquals("Work in progress", RemRich.steps("executing")[1].spoken)
    }

    @Test fun aQueuedRunWhoseWorkIsDoneIsAtCheckNotPlan() {
        // A retried review, a restart's recovery check or a wait for proof requeue finished work.
        fun steps(state: String, step: String) = RemRich.steps(state, step = step).map { it.state.name }
        assertEquals(listOf("DONE", "DONE", "CURRENT", "TODO"), steps("queued", "check"))
        assertEquals(listOf("DONE", "CURRENT", "TODO", "TODO"), steps("queued", "work"))
        assertEquals(listOf("CURRENT", "TODO", "TODO", "TODO"), steps("queued", "plan"))
        // An older desktop sends no step; the state decides, as before.
        assertEquals(listOf("CURRENT", "TODO", "TODO", "TODO"), steps("queued", ""))
        assertEquals(listOf("DONE", "DONE", "STOPPED", "TODO"), steps("blocked", "check"))
        assertEquals(listOf("DONE", "DONE", "DONE", "DONE"), steps("succeeded", "plan"))
        assertTrue(RemRich.steps("mystery", step = "check").isEmpty())
        // The desktop's word for the step reaches the run, so the chat card and the task page use it.
        val home = DesktopViews.parse("rem.home", JSONObject().put("messages", JSONArray()).put("tasks", JSONArray().put(JSONObject()
            .put("task_id", "t").put("title", "T").put("active_run", JSONObject().put("run_id", "r").put("state", "queued").put("step", "check"))))) as RemHome
        assertEquals("check", home.tasks.single().activeRun!!.step)
    }

    @Test fun elapsedTimeReadsLikeTheDesktop() {
        val start = "2026-11-01T10:00:00Z"
        assertEquals("20 s", RemRich.elapsed(start, Instant.parse("2026-11-01T10:00:20Z")))
        assertEquals("4 min", RemRich.elapsed(start, Instant.parse("2026-11-01T10:04:10Z")))
        assertEquals("1 h 5 min", RemRich.elapsed(start, Instant.parse("2026-11-01T11:05:00Z")))
        assertEquals("", RemRich.elapsed(""))
    }

    @Test fun checksCarryASymbolAndWords() {
        assertEquals("✓ 3 of 3 checks passed", RemRich.checks(RemChecks(3, 0, 3))!!.let { "${it.symbol} ${it.text}" })
        assertEquals("1 of 3 checks failed", RemRich.checks(RemChecks(1, 1, 3))!!.text)
        assertEquals("2 checks not run yet", RemRich.checks(RemChecks(0, 0, 2))!!.text)
        assertEquals("1 of 2 checks passed so far", RemRich.checks(RemChecks(1, 0, 2))!!.text)
        assertNull(RemRich.checks(RemChecks(0, 0, 0)))
    }

    @Test fun cardReportLinksLeaveTheTextAndEverythingElseStays() {
        val report = "/home/u/brain/report.html"
        val body = "Saved the report.\n\nSee [the guide](https://example.com).\n\n[report](<$report>)"
        val result = RemResult("T", "research", "succeeded", RemChecks(0, 0, 0), listOf(RemArtifact("report.html", "Report", "html", 10, report)), emptyList(), "")
        assertEquals("Saved the report.\n\nSee [the guide](https://example.com).", RemRich.bodyWithoutCardLinks(body, result))
        assertEquals("Inline [report](<$report>) stays.", RemRich.bodyWithoutCardLinks("Inline [report](<$report>) stays.", result))
        assertEquals(body, RemRich.bodyWithoutCardLinks(body, null))
    }

    @Test fun repliesQuoteCopyAndShowTheirTiming() {
        assertEquals("claude-sonnet-5-5 · 4.2 s", RemRich.replyMeta(RemMeta("claude_code", "claude-sonnet-5-5", 4.24)))
        assertEquals("codex", RemRich.replyMeta(RemMeta("codex", "cli-default", null)))
        val message = RemMessage("m", "rem", "Lead.", "", null, "", details = "| a |\n|---|\n| 1 |")
        assertEquals("Lead.\n\n| a |\n|---|\n| 1 |", RemRich.copyText(message))
    }

    @Test fun aReplyLinksAnyMessageAndShowsAShortPreview() {
        val at = "2026-11-03T10:00:00+00:00"
        assertEquals(RemReference("r1", "rem", "Done. See the report.", at),
            RemRich.replyTarget(RemMessage("r1", "rem", "**Done.** See [the report](</x.html>).", at, null, "", details = "hidden")))
        assertEquals(280, RemRich.replyTarget(RemMessage("r2", "rem", "x".repeat(400), at, null, "")).body.length)
        val update = RemRich.replyTarget(RemMessage("u", "rem", "", at, RemWork("t", "r", "th", "Audit"), "", kind = "task_update",
            files = listOf(RemFile("a", "a.png", 1), RemFile("b", "b.png", 1))))
        assertEquals(listOf("task_update", "Audit", "2"), listOf(update.kind, update.title, update.files.toString()))
        assertEquals("Rem · Task update" to "Task: Audit", RemRich.referenceLines(update))
        val file = RemRich.replyTarget(RemMessage("f", "user", "", at, null, "", attachments = listOf(RemFile("a", "a.png", 1))))
        assertEquals("You" to "1 file", RemRich.referenceLines(file))
        assertEquals("an earlier message" to "No longer in this chat", RemRich.referenceLines(RemReference("gone", unavailable = true)))
    }

    @Test fun theReplyLinkGoesOnlyToADesktopThatTakesIt() {
        fun sent(params: org.json.JSONObject) = params.keys().asSequence().sorted().associateWith { params.get(it).toString() }
        val home = RemHome("idle", "", "", 0, emptyList(), emptyList())
        assertEquals(mapOf("body" to "Why?"), sent(RemRich.messageParams(" Why? ", home, replyTo = "rem-1")))
        val current = home.copy(replies = true)
        assertEquals(mapOf("body" to "Why?", "refers_to" to "rem-1"), sent(RemRich.messageParams("Why?", current, replyTo = "rem-1")))
        for (bad in listOf("x".repeat(129), " ", null)) assertEquals(mapOf("body" to "Why?"), sent(RemRich.messageParams("Why?", current, replyTo = bad)))
        assertEquals(mapOf("body" to "Why?"), sent(RemRich.messageParams("Why?", null, replyTo = "rem-1")))
        // Screen text keeps its own rule.
        val both = RemRich.messageParams("What's this?", current.copy(screenContext = true), "Chrome" to "page", "rem-1")
        assertEquals("page", both.getJSONObject("screen").getString("text")); assertEquals("rem-1", both.getString("refers_to"))
        assertEquals(false, RemRich.messageParams("What's this?", current, "Chrome" to "page").has("screen"))
    }

    @Test fun aTasksStartCardLeadsToTheUpdateItsRunFinishedWith() {
        fun card(id: String, run: String, state: String = "", update: Boolean = false, refersTo: String = "") =
            RemMessage(id, "rem", "", "", RemWork("t", run, "", "Task", state = state), "", kind = if (update) "task_update" else "", refersTo = refersTo)
        // No update yet: the start card has nowhere to go.
        assertEquals(emptyMap<String, String>(), RemRich.taskResults(listOf(card("queued-a", "a", "queued"))))
        val results = RemRich.taskResults(listOf(
            card("queued-a", "a", "queued"),
            // A later card for the same run (Rem's own reply about it) isn't the start.
            card("ack-a", "a", "executing"),
            RemMessage("plain", "user", "Thanks", "", null, ""),
            card("sw-b", "b", "queued"),
            card("finished-a-1", "a", "blocked", update = true, refersTo = "queued-a"),
            // The same run fixed and finished later: the newest update is the result.
            card("finished-a-2", "a", "succeeded", update = true, refersTo = "queued-a"),
            // Self-work's update from before updates replied to their start (no refers_to).
            card("finished-b-1", "b", "failed", update = true),
            // An update whose run never had a card in this chat leads nowhere.
            card("finished-c-1", "c", "succeeded", update = true),
        ))
        assertEquals(mapOf("queued-a" to "finished-a-2", "sw-b" to "finished-b-1"), results)
        // While the run is active again, as when it fixes what its review found, its update isn't a result.
        assertEquals(emptyMap<String, String>(), RemRich.taskResults(listOf(card("q", "d"), card("u", "d", "repairing", update = true))))
        for (active in RemRich.ACTIVE_RUN) assertEquals(emptyMap<String, String>(), RemRich.taskResults(listOf(card("q", "d"), card("u", "d", active, update = true))))
        // An update replying to a later card of its own run also leads from that card, never from another run's.
        val replied = RemRich.taskResults(listOf(
            card("q-e", "e"), card("follow-e", "e"), card("q-f", "f"),
            card("done-e", "e", "succeeded", update = true, refersTo = "follow-e"),
            card("done-f", "f", "succeeded", update = true, refersTo = "q-e"),
        ))
        assertEquals(mapOf("q-e" to "done-e", "follow-e" to "done-e", "q-f" to "done-f"), replied)
        // The run's state comes from the desktop's card.
        val parsed = DesktopViews.parse("rem.home", JSONObject().put("messages", JSONArray()
            .put(JSONObject().put("id", "q").put("role", "rem").put("body", "").put("work", JSONObject().put("task_id", "t").put("run_id", "r").put("state", "queued")))
            .put(JSONObject().put("id", "u").put("role", "rem").put("body", "Done.").put("kind", "task_update")
                .put("work", JSONObject().put("task_id", "t").put("run_id", "r").put("state", "succeeded"))))) as RemHome
        assertEquals(mapOf("q" to "u"), RemRich.taskResults(parsed.messages))
    }

    @Test fun afterCancelOnlyTheLastCancelledRequestOffersEdit() {
        val home = RemHome("idle", "", "", 0, emptyList(), emptyList(), editCancelled = true)
        val asked = RemMessage("ask", "user", "Summarize the repo", "", null, "")
        val cancelled = RemMessage("reply-ask", "rem", "Cancelled.", "", null, "", cancelled = true)
        assertEquals("ask", RemRich.editableCancelledRequest(listOf(asked, cancelled), home))
        // Task updates after it don't change that: it is still the user's last message.
        assertEquals("ask", RemRich.editableCancelledRequest(listOf(asked, cancelled, RemMessage("finished-r-0", "rem", "", "", null, "", kind = "task_update")), home))
        // Answered, not cancelled.
        assertEquals("", RemRich.editableCancelledRequest(listOf(asked, RemMessage("reply-ask", "rem", "Done.", "", null, "")), home))
        // Still waiting for its reply, or Rem is replying.
        assertEquals("", RemRich.editableCancelledRequest(listOf(asked), home))
        assertEquals("", RemRich.editableCancelledRequest(listOf(asked, cancelled), home.copy(turnState = "replying")))
        // A message sent after it, even one Rem hasn't read or one that failed, makes it no longer the last.
        val next = RemMessage("next", "user", "Hi", "", null, "")
        assertEquals("", RemRich.editableCancelledRequest(listOf(asked, cancelled, next), home))
        assertEquals("", RemRich.editableCancelledRequest(listOf(asked, cancelled, next.copy(state = RemRich.WAITING)), home))
        assertEquals("", RemRich.editableCancelledRequest(listOf(asked, cancelled, next.copy(state = "failed")), home))
        // An earlier cancelled request isn't offered once a later one was answered.
        val later = RemMessage("later", "user", "Again", "", null, "")
        assertEquals("", RemRich.editableCancelledRequest(listOf(asked, cancelled, later, RemMessage("reply-later", "rem", "Ok.", "", null, "")), home))
        assertEquals("", RemRich.editableCancelledRequest(emptyList(), home))
        // A desktop that can't take the edit offers none.
        assertEquals("", RemRich.editableCancelledRequest(listOf(asked, cancelled), home.copy(editCancelled = false)))
        // The note's mark comes from the desktop, and only on Rem's messages.
        val parsed = DesktopViews.parse("rem.home", JSONObject().put("edit_cancelled", true).put("messages", JSONArray()
            .put(JSONObject().put("id", "ask").put("role", "user").put("body", "Hi").put("cancelled", true))
            .put(JSONObject().put("id", "reply-ask").put("role", "rem").put("body", "Cancelled.").put("cancelled", true)))) as RemHome
        assertEquals(listOf(false, true), parsed.messages.map { it.cancelled })
        assertEquals("ask", RemRich.editableCancelledRequest(parsed.messages, parsed))
    }

    @Test fun anEditReplacesItsMessageOnlyOnADesktopThatTakesIt() {
        fun sent(params: JSONObject) = params.keys().asSequence().sorted().associateWith { params.get(it).toString() }
        val photo = RemFile("photo-1", "photo.png", 10)
        val edit = RemRich.Edit("ask", listOf(photo))
        val old = RemHome("idle", "", "", 0, emptyList(), emptyList())
        assertEquals(mapOf("body" to "Better"), sent(RemRich.messageParams("Better", old, edit = edit)))
        val home = old.copy(editCancelled = true)
        assertEquals(mapOf("body" to "Better", "replaces" to "ask", "attachments_from" to "ask", "attachment_ids" to """["photo-1"]"""),
            sent(RemRich.messageParams("Better", home, edit = edit)))
        // × stops editing: the words and files go as a new message, still with the desktop's copies of the files.
        val stopped = edit.without(stopEditing = true)!!
        assertEquals(mapOf("body" to "Better", "attachments_from" to "ask", "attachment_ids" to """["photo-1"]"""),
            sent(RemRich.messageParams("Better", home, edit = stopped)))
        assertNull(stopped.without(photo))
        assertEquals(mapOf("body" to "Better", "replaces" to "ask"), sent(RemRich.messageParams("Better", home, edit = edit.without(photo))))
        assertEquals(mapOf("body" to "Better"), sent(RemRich.messageParams("Better", home, edit = RemRich.Edit("x".repeat(129)))))
        // New uploads go after the kept files.
        assertEquals("""["photo-1","new-1"]""", RemRich.withFiles(RemRich.messageParams("Better", home, edit = edit), listOf("new-1", "photo-1")).get("attachment_ids").toString())
        assertEquals("""["new-1"]""", RemRich.withFiles(JSONObject(), listOf("new-1")).get("attachment_ids").toString())
        // An edit waiting for uploads keeps its files and whether it replaces.
        assertEquals(edit, RemRich.Edit.of(edit.json()))
        assertEquals(stopped, RemRich.Edit.of(JSONObject(stopped.json().toString())))
        assertNull(RemRich.Edit.of(null))
    }

    @Test fun editAndTakeBackShowUnderAnUnreadMessageAndNeitherUnderARead() {
        // As the desktop sends the chat: one message Rem read, one it hasn't (yours), and one Raticode queued for you.
        val home = DesktopViews.parse("rem.home", JSONObject().put("turn_state", "waiting").put("edit_unread", true).put("edit_cancelled", true)
            .put("messages", JSONArray()
                .put(JSONObject().put("id", "read").put("role", "user").put("body", "Rem read this").put("read", true))
                .put(JSONObject().put("id", "ask").put("role", "user").put("body", "Fix the login page").put("state", "waiting").put("can_edit", true)
                    .put("attachments", JSONArray().put(JSONObject().put("file_id", "photo-1").put("name", "photo.png").put("size", 10)))
                    .put("refers_to", "read").put("referenced", JSONObject().put("id", "read").put("role", "user").put("body", "Rem read this")))
                .put(JSONObject().put("id", "after-r1").put("role", "user").put("body", "Queued").put("state", "waiting")))) as RemHome
        assertTrue(home.editUnread)
        val (read, ask, queued) = home.messages
        // One check: Edit and Take back. Two checks, or Raticode's own message for you: neither.
        assertTrue(RemRich.unreadActions(ask, home))
        assertFalse(RemRich.unreadActions(read, home))
        assertFalse(RemRich.unreadActions(queued, home))
        assertNull(RemRich.takeBackRequest(read, home))
        // An older desktop can't take either, so the phone offers neither.
        assertFalse(RemRich.unreadActions(ask, home.copy(editUnread = false)))
        // Take back is a desktop action answered with the chat, the same as the protocol fixture:
        // src/gofer/devices/protocol/v2/fixtures/desktop.action.rem-take-back.json
        val (op, params) = RemRich.takeBackRequest(ask, home)!!
        assertEquals("rem.take_back", op)
        assertEquals("""{"message_id":"ask"}""", params.toString())
        assertTrue(RemHome.TAKE_BACK in DesktopViews.ACTIONS && RemHome.TAKE_BACK !in DesktopViews.READS)
        assertEquals("rem.home", DesktopViews.key(op, params))
        // Edit: sending replaces it with its kept files, and the box says what sending does.
        val edit = RemRich.editUnread(ask)
        assertEquals(RemRich.EditNotice("Editing a message Rem hasn't read. Sending replaces it.", true), RemRich.editNotice(edit, home))
        val sent = RemRich.messageParams("Fix the logout page", home, edit = edit)
        assertEquals("ask", sent.getString("replaces"))
        assertEquals("ask", sent.getString("attachments_from"))
        assertEquals("""["photo-1"]""", sent.get("attachment_ids").toString())
        assertEquals(edit, RemRich.Edit.of(JSONObject(edit.json().toString())))
        // Rem read it meanwhile: the box says so and Send waits for × or Cancel.
        val readNow = home.copy(messages = listOf(read, ask.copy(state = "", read = true, canEdit = false), queued))
        assertEquals(RemRich.EditNotice("Rem has already read this message. Cancel the reply to change it.", false), RemRich.editNotice(edit, readNow))
        assertFalse(RemRich.unreadActions(readNow.messages[1], readNow))
        // A message taken back or replaced elsewhere is missing, not read.
        val gone = home.copy(messages = listOf(read, queued))
        assertEquals(RemRich.EditNotice("This message was already edited or taken back. Stop editing to send a new message.", false),
            RemRich.editNotice(edit, gone))
        val recovered = edit.without(stopEditing = true)
        assertNull(RemRich.editNotice(recovered, gone))
        assertFalse(RemRich.messageParams("Send separately", gone, edit = recovered).has("replaces"))
        // A desktop without edit_unread gets the edit as a new message, not a replacement it can't make.
        assertEquals("""{"body":"Fix the logout page"}""", RemRich.messageParams("Fix the logout page", home.copy(editUnread = false), edit = edit).toString())
        assertNull(RemRich.editNotice(edit, home.copy(editUnread = false)))
        // Taken back, its files come back as the desktop's kept copies, sent as a new message.
        val back = RemRich.takenBackFiles(ask)!!
        assertFalse(back.replacing)
        assertEquals(mapOf("attachments_from" to "ask", "attachment_ids" to """["photo-1"]"""),
            RemRich.messageParams("Again", home, edit = back).let { p -> listOf("attachments_from", "attachment_ids").associateWith { p.get(it).toString() } })
        assertFalse(RemRich.messageParams("Again", home, edit = back).has("replaces"))
        assertNull(RemRich.takenBackFiles(ask.copy(attachments = emptyList())))
    }

    @Test fun followUpsBelongToTheNewestRemMessage() {
        val rem = RemMessage("a", "rem", "x", "", null, "", suggestions = listOf("Why?"))
        assertEquals("a", RemRich.followUpsFor(listOf(rem)))
        assertNull(RemRich.followUpsFor(listOf(rem, RemMessage("b", "user", "y", "", null, ""))))
    }

    @Test fun codeTokensKeepEveryCharacter() {
        val code = "const x = 'a'; // note\nreturn 42;"
        val tokens = CodeHighlight.tokenize(code, "js")
        assertEquals(code, tokens.joinToString("") { it.text })
        assertEquals(listOf("KEYWORD:const", "STRING:'a'", "COMMENT:// note", "KEYWORD:return", "NUMBER:42"),
            tokens.filter { it.kind != CodeHighlight.Kind.TEXT }.map { "${it.kind}:${it.text}" })
        assertEquals(listOf("COMMENT", "KEYWORD"), CodeHighlight.tokenize("# hi\nx = None", "py").filter { it.kind != CodeHighlight.Kind.TEXT }.map { it.kind.name })
        assertEquals("ts", CodeHighlight.language("TypeScript"))
        assertEquals(listOf("TAG", "TEXT", "TAG"), CodeHighlight.tokenize("<b>x</b>", "html").map { it.kind.name })
        assertEquals(listOf(CodeHighlight.Token(CodeHighlight.Kind.TEXT, "x")), CodeHighlight.tokenize("x", "unknown"))
    }

    @Test fun chartBlocksParseToABoundedChartOrFallBack() {
        val chart = RemChartSpec.parse("""{"type":"bar","title":"Runs","labels":["Mon","Tue"],"series":[{"name":"Done","values":[3,"x"]}]}""")!!
        assertEquals(listOf("Mon", "Tue"), chart.labels)
        assertEquals(listOf(3.0, null), chart.series.single().values)
        assertNull(RemChartSpec.parse("{not json"))
        assertNull(RemChartSpec.parse("""{"type":"pie","labels":["a"],"series":[{"values":[1]}]}"""))
        assertNull(RemChartSpec.parse(JSONObject().put("type", "line").put("labels", JSONArray(List(51) { "x" }))
            .put("series", JSONArray().put(JSONObject().put("values", JSONArray().put(1)))).toString()))
        val scale = RemChartSpec("bar", "", listOf("a", "b"), listOf(RemChartSpec.Series("s", listOf(3.0, 17.0)))).scale()
        assertEquals(0.0, scale.low, 0.0)
        assertTrue(scale.high >= 17 && 0.0 in scale.ticks)
        assertTrue(chart.summary.startsWith("Bar chart: Runs. 2 points for Done"))
    }

    @Test fun remHomeReadsRichFieldsAndToleratesAnOlderDesktop() {
        val report = "/home/u/brain/r.html"
        val json = JSONObject().put("turn_state", "replying").put("turn_label", "Starting a task").put("draft_reply", "Draft").put("rich_results", true)
            .put("messages", JSONArray().put(JSONObject().put("id", "m").put("role", "rem").put("body", "Done.\n\n[r](<$report>)")
                .put("details", "More").put("suggestions", JSONArray().put("Why?").put(" ").put("Next").put("Third").put("Fourth"))
                .put("meta", JSONObject().put("provider", "codex").put("model", "gpt").put("seconds", 2.5))
                .put("result", JSONObject().put("title", "T").put("checks", JSONObject().put("passed", 1).put("total", 2))
                    .put("artifacts", JSONArray().put(JSONObject().put("name", "r.html").put("href", report).put("size", 3)).put(JSONObject().put("name", "no-href")))
                    .put("sources", JSONArray().put(JSONObject().put("url", "https://example.com")).put(JSONObject().put("url", "javascript:alert(1)"))))))
            .put("tasks", JSONArray().put(JSONObject().put("task_id", "t").put("active_run", JSONObject().put("run_id", "r").put("state", "verifying")
                .put("phase_label", "Checking the work").put("checks", JSONObject().put("passed", 1).put("failed", 0).put("total", 2)))))
        val home = DesktopViews.parse("rem.home", json) as RemHome
        assertEquals("Starting a task", home.turnLabel)
        assertEquals("Draft", home.draftReply)
        assertTrue(home.richResults)
        val message = home.messages.single()
        assertEquals(listOf("Why?", "Next", "Third"), message.suggestions)
        assertEquals(2.5, message.meta!!.seconds!!, 0.0)
        assertEquals(listOf(report), message.result!!.artifacts.map { it.href })
        assertEquals(listOf("https://example.com"), message.result!!.sources.map { it.url })
        assertEquals(RemChecks(1, 0, 2), message.result!!.checks)
        val run = home.tasks.single().activeRun!!
        assertEquals("Checking the work", run.phaseLabel)
        assertEquals(RemChecks(1, 0, 2), run.checks)
        // An older desktop sends none of it; the message is still whole.
        val old = DesktopViews.parse("rem.home", JSONObject().put("messages", JSONArray().put(JSONObject().put("id", "o").put("role", "rem").put("body", "Hi")))) as RemHome
        assertEquals("", old.messages.single().details)
        assertNull(old.messages.single().result)
        assertTrue(!old.richResults && old.turnLabel.isEmpty())
        assertEquals("media.preview:https://x.test", DesktopViews.key("media.preview", JSONObject().put("url", "https://x.test")))
    }

    @Test fun theWaitingLineCountsDownAndReadNowSendsTheDesktopAction() {
        val waiting = DesktopViews.parse("rem.home", JSONObject().put("turn_state", "waiting").put("turn_label", "Waiting for more messages")
            .put("read_now", true).put("read_due_at", "2026-12-03T10:00:10+00:00").put("read_in", 7)) as RemHome
        assertTrue(waiting.readNow)
        assertEquals(7, waiting.readIn)
        // Counted from the seconds the desktop sent, so the phone's clock doesn't matter.
        assertEquals(7, RemRich.readSecondsLeft(waiting, 0))
        assertEquals(6, RemRich.readSecondsLeft(waiting, 1_000))
        assertEquals(0, RemRich.readSecondsLeft(waiting, 60_000))
        assertEquals("Waiting for more messages · reading in 7 s", RemRich.progressLine(waiting, 7))
        assertEquals("Waiting for more messages · reading now", RemRich.progressLine(waiting, 0))
        // Read now is a desktop action answered with the chat, the same as the protocol fixture:
        // src/gofer/devices/protocol/v2/fixtures/desktop.action.rem-read-now.json
        val (op, params) = RemRich.readNowRequest(waiting)!!
        assertEquals("rem.read_now", op)
        assertEquals("{}", params.toString())
        assertTrue(RemHome.READ_NOW in DesktopViews.ACTIONS && RemHome.READ_NOW !in DesktopViews.READS)
        assertEquals("rem.home", DesktopViews.key(op, params))
        // While you type: no countdown, and still Read now.
        val typing = DesktopViews.parse("rem.home", JSONObject().put("turn_state", "waiting")
            .put("turn_label", "Waiting for you to finish typing").put("read_now", true).put("read_due_at", "").put("read_in", 0)) as RemHome
        assertNull(RemRich.readSecondsLeft(typing, 0))
        assertEquals("Waiting for you to finish typing…", RemRich.progressLine(typing, null))
        assertNotNull(RemRich.readNowRequest(typing))
        // Replying: nothing to read now. An older desktop that can't take it: no Read now and no countdown.
        assertNull(RemRich.readNowRequest(waiting.copy(turnState = "replying")))
        val older = DesktopViews.parse("rem.home", JSONObject().put("turn_state", "waiting").put("turn_label", "Waiting for more messages")) as RemHome
        assertNull(RemRich.readNowRequest(older))
        assertNull(RemRich.readSecondsLeft(older, 0))
        assertEquals("Waiting for more messages…", RemRich.progressLine(older))
    }

    @Test fun readNowShowsRemReadingTheUnreadMessagesBeforeTheDesktopAnswers() {
        val unread = { id: String -> JSONObject().put("id", id).put("role", "user").put("body", id).put("state", "waiting").put("can_edit", true) }
        val waiting = DesktopViews.parse("rem.home", JSONObject().put("turn_state", "waiting").put("turn_label", "Waiting for more messages")
            .put("read_now", true).put("read_due_at", "2026-12-03T10:00:10+00:00").put("read_in", 7)
            .put("messages", JSONArray().put(JSONObject().put("id", "old").put("role", "user").put("body", "Earlier").put("read", true))
                .put(unread("one")).put(unread("two")))) as RemHome
        val shown = RemRich.readingNow(waiting)
        // Rem reads both at once: no countdown, no Read now, and nothing to cancel until the desktop has the read.
        assertEquals("replying", shown.turnState)
        assertEquals("Reading your messages…", RemRich.progressLine(shown))
        assertNull(RemRich.readSecondsLeft(shown, 0))
        assertNull(RemRich.readNowRequest(shown))
        assertEquals("", shown.cancelReply)
        assertEquals(listOf(true, true, true), shown.messages.map { it.read })
        assertTrue(shown.messages.none { RemRich.waiting(it) || it.canEdit })
        // Once Rem isn't waiting, the desktop's chat stands as it is.
        val replying = waiting.copy(turnState = "replying")
        assertEquals(replying, RemRich.readingNow(replying))
        // One message reads as one; a message Raticode sent for you is read alone.
        assertEquals("Reading your message…", RemRich.progressLine(RemRich.readingNow(waiting.copy(messages = waiting.messages.take(2)))))
        val queued = waiting.copy(messages = listOf(waiting.messages[1].copy(canEdit = false), waiting.messages[2]))
        assertEquals(listOf(true, false), RemRich.readingNow(queued).messages.map { it.read })
        // At most as many as Rem reads together; the rest wait for the next read.
        val many = waiting.copy(messages = (1..RemRich.MAX_READ_TOGETHER + 2).map { waiting.messages[1].copy(id = "m$it") })
        assertEquals(RemRich.MAX_READ_TOGETHER, RemRich.readingNow(many).messages.count { it.read })
    }

    @Test fun cancelShowsOnlyForTheMessageTheDesktopCanStillStop() {
        val thinking = DesktopViews.parse("rem.home", JSONObject().put("turn_state", "replying")
            .put("turn_label", "Rem timed out waiting for Claude Code. Retrying (attempt 2 of 3)").put("cancel_reply", "rem-msg-1")) as RemHome
        assertEquals("rem-msg-1", thinking.cancelReply)
        // Cancel goes to the desktop as an action and refreshes the chat.
        assertTrue(RemHome.CANCEL_REPLY in DesktopViews.ACTIONS)
        assertEquals("rem.home", DesktopViews.key(RemHome.CANCEL_REPLY, JSONObject().put("message_id", "rem-msg-1")))
        // Acting on its reply, or an older desktop that can't cancel: nothing to offer.
        val acting = DesktopViews.parse("rem.home", JSONObject().put("turn_state", "replying").put("turn_label", "Starting a task").put("cancel_reply", "")) as RemHome
        assertEquals("", acting.cancelReply)
        assertEquals("", (DesktopViews.parse("rem.home", JSONObject().put("turn_state", "replying")) as RemHome).cancelReply)
    }

    private fun task(active: RemRun? = null, last: RemRun? = null, state: String = "enabled") =
        RemTask("t1", "Check notes", "errand", state, 1, RemSchedule("daily", "", "09:00", emptyList(), 0), "", "", active, last)
    private fun run(id: String, state: String, retryable: Boolean = false) =
        RemRun(id, state, "", "", "", false, false, "thread", "", reviewRetryable = retryable)

    @Test fun actionChipsComeFromTheTaskRecordOnly() {
        val report = RemArtifact("r.html", "Report", "html", 1, "/r/r.html")
        val result = RemResult("T", "errand", "blocked", RemChecks(0, 0, 0), listOf(report), emptyList(), "")
        val update = RemMessage("u", "rem", "Done.", "", RemWork("t1", "r1", "thread", "T"), "", result = result, kind = "task_update")
        fun ids(message: RemMessage = update, tasks: List<RemTask>, live: Boolean = true, retry: Boolean = true) =
            RemRich.resultActions(message, tasks, live, retry).map { it.id }
        assertEquals(listOf("open", "run"), ids(tasks = listOf(task(last = run("r1", "succeeded")))))
        val interrupted = task(last = run("r1", "blocked", retryable = true))
        assertEquals(listOf("open", "retry", "run"), ids(tasks = listOf(interrupted)))
        assertEquals("r1", RemRich.resultActions(update, listOf(interrupted), true, true)[1].runId)
        // A desktop without the phone's Retry review action never gets that chip.
        assertEquals(listOf("open", "run"), ids(tasks = listOf(interrupted), retry = false))
        // An older update about another run, a running or missing task, or a stale card: no task controls.
        assertEquals(listOf("open", "run"), ids(update.copy(work = RemWork("t1", "r0", "thread", "T")), listOf(interrupted)))
        assertEquals(listOf("open"), ids(tasks = listOf(task(active = run("r2", "executing"), last = run("r1", "blocked", true)))))
        assertEquals(listOf("open"), ids(tasks = emptyList()))
        assertTrue(ids(tasks = listOf(interrupted), live = false).isEmpty())
        // Only task updates get chips, whatever the text says.
        assertTrue(ids(update.copy(kind = "", body = "Run again? Retry review?"), listOf(interrupted)).isEmpty())
    }

    @Test fun aDraftNamesItsAttemptSoAResentReadNeverGarblesIt() {
        val first = DesktopViews.parse("rem.draft", JSONObject().put("replying", true).put("start", 0).put("text", "I'll check")
            .put("length", 10).put("reset", false).put("attempt", 1)) as RemDraftDelta
        var draft = RemRich.applyDraft(RemRich.Draft(), first)
        assertEquals(RemRich.Draft("I'll check", 1), draft)
        // The next read says which attempt the phone's ten characters came from.
        RemRich.draftRead(draft).let { assertEquals(10, it.getInt("since")); assertEquals(1L, it.getLong("attempt")) }
        // Rem started over; the desktop sends the whole new text and its attempt.
        draft = RemRich.applyDraft(draft, RemDraftDelta(true, "", 0, "Starting a worker now.", 22, true, 2))
        assertEquals(RemRich.Draft("Starting a worker now.", 2), draft)
        draft = RemRich.applyDraft(draft, RemDraftDelta(true, "", 22, " It reports back.", 39, false, 2))
        assertEquals("Starting a worker now. It reports back.", draft.text)
        // A gap starts over, and an older desktop without attempts keeps working.
        assertEquals(RemRich.Draft(), RemRich.applyDraft(draft, RemDraftDelta(true, "", 5, "x", 6, false, 2)))
        RemRich.draftRead(RemRich.Draft()).let { assertEquals(0, it.getInt("since")); assertTrue(!it.has("attempt")) }
        assertNull((DesktopViews.parse("rem.draft", JSONObject().put("replying", true)) as RemDraftDelta).attempt)
        assertNull((DesktopViews.parse("rem.draft", JSONObject().put("attempt", JSONObject.NULL)) as RemDraftDelta).attempt)
    }

    @Test fun draftDeltasAndRetryFlagsAreRead() {
        val delta = DesktopViews.parse("rem.draft", JSONObject().put("replying", true).put("turn_label", "Writing the reply")
            .put("start", 16).put("text", " for today.").put("length", 27).put("reset", false)) as RemDraftDelta
        assertEquals(RemDraftDelta(true, "Writing the reply", 16, " for today.", 27, false), delta)
        assertEquals("rem.draft", DesktopViews.key("rem.draft", JSONObject().put("since", 3)))
        val overview = DesktopViews.parse("overview", JSONObject().put("draft_deltas", true).put("review_retry", true)) as DesktopOverview
        assertTrue(overview.draftDeltas && overview.reviewRetry)
        val home = DesktopViews.parse("rem.home", JSONObject()
            .put("messages", JSONArray().put(JSONObject().put("id", "u").put("role", "rem").put("kind", "task_update")))
            .put("tasks", JSONArray().put(JSONObject().put("task_id", "t").put("last_run", JSONObject().put("run_id", "r").put("review_retryable", true))))) as RemHome
        assertEquals("task_update", home.messages.single().kind)
        assertTrue(home.tasks.single().lastRun!!.reviewRetryable)
        assertTrue("rem.run.retry_review" in DesktopViews.ACTIONS && "rem.draft" in DesktopViews.READS)
    }

    @Test fun aPausedRunHoldsItsStepAndSaysPausedInWords() {
        val steps = RemRich.steps("paused", step = "work")
        assertEquals(listOf("DONE", "PAUSED", "TODO", "TODO"), steps.map { it.state.name })
        assertEquals("Work paused", steps[1].spoken)
        assertEquals(listOf("DONE", "DONE", "PAUSED", "TODO"), RemRich.steps("paused", step = "check").map { it.state.name })
    }

    @Test fun aSelfWorkReportListsWhatItStartedAndOlderDesktopsSendNone() {
        val report = JSONObject("""{"period_id":"p1","started_at":"2026-11-12T03:00:00Z","ended_at":"2026-11-12T11:00:00Z","ended_by":"window",
            "counts":{"started":3,"finished":2,"paused":0,"blocked":1,"tickets_created":1,"tickets_moved":2,"proposals":1,"odd":"x"},
            "items":[{"task_id":"t1","run_id":"r1","thread_id":"th1","title":"Fix login","kind":"ticket","outcome":"finished",
                      "tickets":[{"ticket_id":"12","key":"REM-12","title":"Login","scope":"rem","role":"worked"}]},
                     {"task_id":"","run_id":"r2","thread_id":"th2","title":"Research caching","kind":"research","outcome":"running"},
                     {"task_id":"t3","title":"Triage","kind":"triage","outcome":"blocked"}]}""")
        val home = DesktopViews.parse("rem.home", JSONObject().put("messages", JSONArray()
            .put(JSONObject().put("id", "self-work-period-p1").put("role", "rem").put("kind", "self_work_report").put("body", "Did REM-12.")
                .put("self_work_report", report))
            .put(JSONObject().put("id", "old").put("role", "rem").put("body", "Plain"))
            .put(JSONObject().put("id", "u").put("role", "user").put("body", "Hi").put("self_work_report", report)))) as RemHome
        val message = home.messages[0]
        assertEquals("self_work_report", message.kind)
        val parsed = message.selfWorkReport!!
        assertEquals("p1", parsed.periodId); assertEquals("window", parsed.endedBy)
        assertEquals(3, parsed.counts["started"]); assertEquals(1, parsed.counts["proposals"]); assertNull(parsed.counts["odd"])
        assertEquals(listOf("Fix login", "Research caching", "Triage"), parsed.items.map { it.title })
        assertEquals(listOf("REM-12"), parsed.items[0].tickets.map { it.key })
        assertEquals("th2", parsed.items[1].threadId); assertEquals("", parsed.items[1].taskId)
        assertEquals(listOf("Finished", "Still running", "Blocked"), parsed.items.map { dev.raticode.mobile.ui.RemTaskStatus.selfWorkOutcome(it.outcome).second.label })
        assertTrue(parsed.items.none { dev.raticode.mobile.ui.RemTaskStatus.selfWorkOutcome(it.outcome).second.spinning })
        // An older desktop sends no report, and only Rem's messages carry one.
        assertNull(home.messages[1].selfWorkReport)
        assertNull(home.messages[2].selfWorkReport)
    }

    @Test fun aSelfWorkReportCarriesItsNumbersInTheDesktopsOrderAndOlderDesktopsSendNone() {
        val report = JSONObject("""{"period_id":"p2","ended_by":"user","headline":"Self-work report: 9:00 AM today (UTC) to 11:00 AM today (UTC)",
            "rows":[{"key":"ran_for","label":"Ran for","value":"2 hours","group":"","card":false},
                    {"key":"commits","label":"Commits landed","value":"4 from 2 tasks"},
                    {"key":"blank","label":"","value":"x"},
                    {"key":"verified","label":"Passed review first time","value":"3 of 4 tickets (75%)","card":true},
                    {"key":"project:/w/alpha","label":"alpha","value":"2 tasks · 2 hours · 1,255 tokens · 4 commits","group":"projects"}],
            "items":[{"task_id":"t1","title":"Fix login","outcome":"finished"}]}""")
        val home = DesktopViews.parse("rem.home", JSONObject().put("messages", JSONArray()
            .put(JSONObject().put("id", "m").put("role", "rem").put("kind", "self_work_report").put("body", "- Ran for: 2 hours").put("self_work_report", report))
            .put(JSONObject().put("id", "old").put("role", "rem").put("kind", "self_work_report").put("body", "Old")
                .put("self_work_report", JSONObject().put("items", JSONArray()))))) as RemHome
        val parsed = home.messages[0].selfWorkReport!!
        assertEquals("Self-work report: 9:00 AM today (UTC) to 11:00 AM today (UTC)", parsed.headline)
        assertEquals(listOf("Ran for" to "2 hours", "Commits landed" to "4 from 2 tasks", "Passed review first time" to "3 of 4 tickets (75%)",
            "alpha" to "2 tasks · 2 hours · 1,255 tokens · 4 commits"), parsed.stats.map { it.label to it.value })
        assertEquals(listOf(false, false, false, true), parsed.stats.map { it.project })
        // From an older desktop there are no numbers, and the phone shows the report's text.
        assertTrue(home.messages[1].selfWorkReport!!.stats.isEmpty())
        assertEquals("", home.messages[1].selfWorkReport!!.headline)
    }

    @Test fun aSelfWorkReportRowKeepsAValueAsLongAsTheDesktopSends() {
        // Several accounts, each with its daily cap: as long as the desktop's 400-character value, and no longer.
        val allowance = (1..12).joinToString("; ") { "3% of account$it's weekly allowance (daily cap 10%)" }.take(400)
        val rows = JSONArray().put(JSONObject().put("key", "allowance").put("label", "Allowance used today").put("value", allowance + "-overflow"))
        val home = DesktopViews.parse("rem.home", JSONObject().put("messages", JSONArray().put(JSONObject().put("id", "m").put("role", "rem")
            .put("kind", "self_work_report").put("body", "").put("self_work_report", JSONObject().put("rows", rows))))) as RemHome
        assertEquals(400, allowance.length)
        assertEquals(allowance, home.messages.single().selfWorkReport!!.stats.single().value)
    }

    @Test fun aSelfWorkReportKeepsAtMostThirtyItems() {
        val items = JSONArray().apply { repeat(40) { put(JSONObject().put("task_id", "t$it").put("title", "T$it").put("outcome", "finished")) } }
        val home = DesktopViews.parse("rem.home", JSONObject().put("messages", JSONArray().put(JSONObject().put("id", "m").put("role", "rem")
            .put("kind", "self_work_report").put("body", "").put("self_work_report", JSONObject().put("items", items))))) as RemHome
        assertEquals(30, home.messages.single().selfWorkReport!!.items.size)
        assertTrue(home.messages.single().selfWorkReport!!.counts.isEmpty())
    }

    @Test fun dismissAllIsOfferedOnlyByADesktopThatTakesIt() {
        val newer = DesktopViews.parse("rem.home", JSONObject().put("messages", JSONArray()).put("tasks", JSONArray()).put("dismiss_all", true)) as RemHome
        assertTrue(newer.dismissAll)
        val older = DesktopViews.parse("rem.home", JSONObject().put("messages", JSONArray()).put("tasks", JSONArray())) as RemHome
        assertFalse(older.dismissAll)
        assertTrue(RemHome.DISMISS_ALL in DesktopViews.ACTIONS)
        // Its answer refreshes the task list, like every Rem action.
        assertEquals("rem.home", DesktopViews.key(RemHome.DISMISS_ALL, JSONObject()))
    }
}
