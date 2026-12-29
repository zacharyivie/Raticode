package dev.raticode.mobile.live

import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.async
import kotlinx.coroutines.delay
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import org.json.JSONArray
import org.json.JSONObject

/** Rapid-fire messages in Rem's chat on the phone, as on the desktop: Rem replying never blocks the next message. */
class RemSendTest {
    private fun send(held: Boolean = false, filesReady: Boolean = true, reading: Boolean = false,
                     editCanSend: Boolean = true, hasContent: Boolean = true) =
        RemSend.canSend(held, filesReady, reading, editCanSend, hasContent)

    @Test fun sendWorksWhileRemRepliesOrAnEarlierMessageIsOnItsWay() {
        // Nothing about Rem's reply or a message still waiting for the desktop's answer is an input any more.
        assertTrue(send())
    }

    @Test fun sendWaitsOnlyForWhatThisPhoneMustFinishFirst() {
        // A message waiting here for its files goes first, so the next one can't overtake it.
        assertFalse("held for uploads", send(held = true))
        assertFalse("a file stopped uploading", send(filesReady = false))
        assertFalse("files still being read", send(reading = true))
        assertFalse("edit of a message Rem has read", send(editCanSend = false))
        assertFalse("empty box", send(hasContent = false))
    }

    @Test fun suggestedRepliesSendWhileRemRepliesOrThePhoneReconnects() {
        assertTrue(RemSend.canFollowUp(desktopControl = true, held = false))
        assertFalse(RemSend.canFollowUp(desktopControl = false, held = false))
        assertFalse(RemSend.canFollowUp(desktopControl = true, held = true))
    }

    @Test fun sendStaysOnWhileThePhoneReconnectsAndTheMessageWaitsOnThePhone() {
        // The phone was disconnected 27 to 62 times a day; a message typed meanwhile goes in the outbox, like a thread's.
        assertTrue(send())
        assertEquals("Queued on phone", RemSend.queuedNote(connected = false))
        assertEquals("Sending…", RemSend.queuedNote(connected = true))
    }

    private fun outbox(vararg events: JSONObject) = JSONArray().apply { events.forEach { put(it.toString()) } }
    private fun remMessage(id: String, body: String, files: List<String> = emptyList(), refersTo: String? = null) = JSONObject()
        .put("request_id", id).put("type", "desktop.action").put("payload", JSONObject().put("op", "rem.message").put("params",
            JSONObject().put("body", body).apply { if (files.isNotEmpty()) put("attachment_ids", JSONArray(files)); refersTo?.let { put("refers_to", it) } }))

    @Test fun queuedMessagesShowFromTheOutboxUntilTheChatHasThem() {
        val read = JSONObject().put("request_id", "r").put("type", "desktop.read").put("payload", JSONObject().put("op", "rem.home").put("params", JSONObject()))
        val other = JSONObject().put("request_id", "k").put("type", "desktop.action").put("payload", JSONObject().put("op", "kanban.ticket").put("params", JSONObject()))
        val queue = outbox(remMessage("m1", "First"), read, other, remMessage("m2", "Second", listOf("f1"), refersTo = "earlier"))
        assertEquals(listOf(RemSend.Queued("m1", "First", emptyList(), null), RemSend.Queued("m2", "Second", listOf("f1"), "earlier")), RemSend.queued(queue))
        // The desktop's chat has the first one: only the second still shows as queued.
        assertEquals(listOf("m2"), RemSend.queued(queue, shown = setOf("m1")).map { it.id })
        assertEquals(emptyList<RemSend.Queued>(), RemSend.queued(null))
    }

    @Test fun aQueuedMessageRefusedAfterARestartComesBackWithItsWords() {
        val queue = outbox(remMessage("m1", "First"), remMessage("m2", "Second", listOf("f1")))
        assertEquals(RemSend.Queued("m2", "Second", listOf("f1"), null), RemSend.queuedMessage(queue, "m2"))
        assertEquals(null, RemSend.queuedMessage(queue, "missing"))
    }

    @Test fun refusedMessagesKeepSendOrderAlongsideNewSendsAndRetries() {
        val queue = outbox(remMessage("first", "Check the notes").put("sequence", 10),
            remMessage("second", "Check the totals").put("sequence", 12),
            remMessage("third", "Check the notes").put("sequence", 15))
        val (first, second, third) = RemSend.queued(queue)
        val refused = listOf(second, first, second)
        // A refusal can be visible before the outbox refresh removes the same request.
        assertEquals(listOf(first, second, third), RemSend.pending(RemSend.queued(queue), refused, emptySet()))
        assertEquals(listOf(first, second, third), RemSend.pending(listOf(third), refused, emptySet()))
        assertEquals(listOf(second, third), RemSend.pending(listOf(third), listOf(second), emptySet()))
        assertEquals(listOf(second), RemSend.pending(listOf(third), listOf(second), setOf(third.id)))
    }

    @Test fun recoveryNeedsAnEmptyMessageBox() {
        fun occupied(text: String = "", files: List<String> = emptyList(), reading: Boolean = false,
                     reply: RemReference? = null, edit: RemRich.Edit? = null) = RemSend.hasDraft(text, files, reading, reply, edit)
        assertFalse(occupied())
        assertTrue(occupied("Next thought"))
        assertTrue(occupied(" "))
        assertTrue(occupied(files = listOf("screenshot")))
        assertTrue(occupied(reading = true))
        assertTrue(occupied(reply = RemReference("quoted")))
        assertTrue(occupied(edit = RemRich.Edit("editing")))
    }

    @Test fun editRecoversOnlyTheFailedMessagesWordsAvailableFilesAndQuote() {
        val files = listOf("budget", "notes", "missing").map { id ->
            LiveClient.LiveFile(id, "files", "$id.txt", if (id == "missing") "failed" else "available", "upload", 10, 10)
        }
        fun unsent(text: String, fileIds: List<String>, replyTo: RemReference? = null) =
            LiveClient.RemUnsent(RemSend.Queued("id-$text", text, fileIds, replyTo?.id), "Connection lost.", replyTo, null)
        val failed = unsent("Check the totals", listOf("budget", "missing"), RemReference("costs"))
        val next = LiveClient.RemHeld("Review the notes", listOf("notes"), replyTo = RemReference("meeting"))
        val empty = LiveClient.RemHeld("", emptyList())
        fun recover(message: LiveClient.RemUnsent, draft: LiveClient.RemHeld) = RemSend.forEdit(message,
            RemSend.hasDraft(draft.text, draft.fileIds, false, draft.replyTo, draft.edit), files, "files")
        assertEquals(null, recover(failed, next))
        assertEquals(next, recover(unsent(next.text, next.fileIds, next.replyTo), empty))
        assertEquals(LiveClient.RemHeld("Check the totals", listOf("budget"), RemReference("costs")), recover(failed, empty))
        // An upload on another channel, or a download, can't go with the retry either.
        assertEquals(emptyList<String>(), RemSend.availableFiles(listOf("budget"), files, "other"))
        val plain = unsent("Just the words", emptyList())
        assertEquals(null, recover(plain, next))
        assertEquals(LiveClient.RemHeld("Just the words", emptyList()), recover(plain, empty))
    }

    @Test fun theBoxSaysYouCanKeepTypingWhileRemReplies() {
        assertEquals("Rem is replying… keep typing", RemSend.placeholder(connected = true, held = false, replying = true, hasFiles = false, severalRems = false))
        assertEquals("Offline. Sends on reconnect", RemSend.placeholder(connected = false, held = false, replying = true, hasFiles = false, severalRems = false))
        assertEquals("Your message sends once its files upload", RemSend.placeholder(connected = true, held = true, replying = true, hasFiles = false, severalRems = false))
        assertEquals("Add a note about the attached file", RemSend.placeholder(connected = true, held = false, replying = false, hasFiles = true, severalRems = false))
        assertEquals("Message your Rems · @ to pick one", RemSend.placeholder(connected = true, held = false, replying = false, hasFiles = false, severalRems = true))
    }

    /** An opened conversation thread's box says it writes there, as the desktop's open conversation does, unless something else applies. */
    @Test fun anOpenedThreadsBoxSaysItWritesInTheConversation() {
        val thread = { several: Boolean, connected: Boolean -> RemSend.placeholder(connected, held = false, replying = false, hasFiles = false,
            severalRems = several, idle = Rems.threadHint(several)) }
        assertEquals("Message this conversation", thread(false, true))
        assertEquals("Message this conversation · @ to pick a Rem", thread(true, true))
        assertEquals("Offline. Sends on reconnect", thread(false, false))
    }

    @Test fun aMessageThePhoneGaveUpOnNeverGoesLater() = runBlocking {
        // The queue's thread is busy connecting for longer than the sender waits.
        val late = SendClaim(); val answer = CompletableDeferred<String>()
        assertEquals(null, late.queuedWithin(1, answer))
        assertFalse("the queue finds it called off", late.take())
        // One the queue took just before the wait ended is awaited, not reported as unsent.
        val taken = SendClaim(); val slow = CompletableDeferred<String>()
        assertTrue(taken.take()); assertFalse(taken.giveUp())
        val waiting = async { taken.queuedWithin(1, slow) }
        delay(30); assertFalse(waiting.isCompleted)
        slow.complete("request-1")
        assertEquals("request-1", waiting.await())
        // A failure is an answer too.
        val failed = SendClaim().also { it.take() }
        assertEquals(null, failed.queuedWithin(1000, CompletableDeferred("")))
    }
}
