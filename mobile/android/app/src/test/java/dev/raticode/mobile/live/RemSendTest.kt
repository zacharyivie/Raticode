package dev.raticode.mobile.live

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** Rapid-fire messages in Rem's chat on the phone, as on the desktop: Rem replying never blocks the next message. */
class RemSendTest {
    private fun send(connected: Boolean = true, held: Boolean = false, filesReady: Boolean = true, reading: Boolean = false,
                     editCanSend: Boolean = true, hasContent: Boolean = true) =
        RemSend.canSend(connected, held, filesReady, reading, editCanSend, hasContent)

    @Test fun sendWorksWhileRemRepliesOrAnEarlierMessageIsOnItsWay() {
        // Nothing about Rem's reply or a message still waiting for the desktop's answer is an input any more.
        assertTrue(send())
    }

    @Test fun sendWaitsOnlyForWhatThisPhoneMustFinishFirst() {
        assertFalse("not connected", send(connected = false))
        // A message waiting here for its files goes first, so the next one can't overtake it.
        assertFalse("held for uploads", send(held = true))
        assertFalse("a file stopped uploading", send(filesReady = false))
        assertFalse("files still being read", send(reading = true))
        assertFalse("edit of a message Rem has read", send(editCanSend = false))
        assertFalse("empty box", send(hasContent = false))
    }

    @Test fun suggestedRepliesSendWhileRemReplies() {
        assertTrue(RemSend.canFollowUp(connected = true, desktopControl = true, held = false))
        assertFalse(RemSend.canFollowUp(connected = false, desktopControl = true, held = false))
        assertFalse(RemSend.canFollowUp(connected = true, desktopControl = false, held = false))
        assertFalse(RemSend.canFollowUp(connected = true, desktopControl = true, held = true))
    }

    @Test fun aMessageThatCouldntBeQueuedComesBackAheadOfWhatWasTypedSince() {
        assertEquals("First thought", RemSend.restoredDraft("First thought", ""))
        assertEquals("First thought\nSecond thought", RemSend.restoredDraft("First thought", "Second thought"))
        assertEquals("Typed since", RemSend.restoredDraft("  ", "Typed since"))
        assertEquals(RemSend.MAX_CHARS, RemSend.restoredDraft("a".repeat(3000), "b".repeat(3000)).length)
        assertEquals(listOf("f1", "f2", "f3"), RemSend.restoredFiles(listOf("f1", "f2"), listOf("f2", "f3"), 8))
        assertEquals(listOf("f1", "f2"), RemSend.restoredFiles(listOf("f1", "f2"), listOf("f3"), 2))
    }

    @Test fun theBoxSaysYouCanKeepTypingWhileRemReplies() {
        assertEquals("Rem is replying… keep typing", RemSend.placeholder(connected = true, held = false, replying = true, hasFiles = false, severalRems = false))
        assertEquals("Rem isn't connected", RemSend.placeholder(connected = false, held = false, replying = true, hasFiles = false, severalRems = false))
        assertEquals("Your message sends once its files upload", RemSend.placeholder(connected = true, held = true, replying = true, hasFiles = false, severalRems = false))
        assertEquals("Add a note about the attached file", RemSend.placeholder(connected = true, held = false, replying = false, hasFiles = true, severalRems = false))
        assertEquals("Message your Rems · @ to pick one", RemSend.placeholder(connected = true, held = false, replying = false, hasFiles = false, severalRems = true))
    }
}
