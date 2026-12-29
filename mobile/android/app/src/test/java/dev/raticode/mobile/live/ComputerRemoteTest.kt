package dev.raticode.mobile.live

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** RT Computer Use's remote: the status the desktop sends and the only answers the phone can send back. */
class ComputerRemoteTest {
    private fun status() = JSONObject("""{"supported":true,"reason":"","active":true,"label":"Rem","status":"Rem is waiting for your OK.",
        "paused":false,"steps":4,"thread_id":"thread-computer-1","digest":"abc","approvals":[
        {"id":"a1","kind":"app","app":"Firefox","text":"Let Rem use Firefox?","choices":["ignored"]},
        {"id":"a2","kind":"question","app":"","text":"Keep going?","choices":["Continue","Stop"]},
        {"id":"../a3","kind":"app","app":"x","text":"forged id"},
        {"id":"a4","kind":"shell","app":"x","text":"unknown kind"}]}""")

    @Test fun readsWhatTheBarShowsAndDropsWhatItCantAnswer() {
        val view = DesktopViews.parse(ComputerRemote.STATUS, status()) as ComputerRemote.View
        assertTrue(view.active); assertFalse(view.paused); assertEquals(4, view.steps)
        assertEquals("thread-computer-1", view.threadId)
        assertEquals(listOf("a1", "a2"), view.approvals.map { it.id })
        assertEquals(emptyList<String>(), view.approvals[0].choices)
        assertEquals(listOf("Continue", "Stop"), view.approvals[1].choices)
        val idle = ComputerRemote.parse(JSONObject("""{"supported":true,"reason":"","active":false}"""))
        assertFalse(idle.active); assertNull(idle.threadId); assertTrue(idle.approvals.isEmpty())
    }

    @Test fun aQuestionWithoutChoicesOffersContinueAndStop() {
        val view = ComputerRemote.parse(JSONObject("""{"active":true,"approvals":[{"id":"a9","kind":"question","text":"Go on?"}]}"""))
        assertEquals(listOf("Continue", "Stop"), view.approvals.single().choices)
    }

    @Test fun thePhoneSendsOnlyAnswersResumeAndStop() {
        val approval = ComputerRemote.parse(status()).approvals[0]
        val allow = ComputerRemote.answer(approval, "allow")
        assertEquals(setOf("control", "approval_id", "value"), allow.keys().asSequence().toSet())
        assertEquals("answer", allow.getString("control")); assertEquals("a1", allow.getString("approval_id"))
        assertEquals("resume", ComputerRemote.resume().getString("control"))
        assertEquals("stop", ComputerRemote.stop().getString("control"))
        assertEquals(ComputerRemote.STATUS, DesktopViews.key(ComputerRemote.CONTROL, allow))
        assertTrue(ComputerRemote.CONTROL in DesktopViews.ACTIONS); assertTrue(ComputerRemote.STATUS in DesktopViews.READS)
    }

    @Test fun anOlderDesktopOrAPreviewThatIsOffGetsNoAnswers() {
        assertEquals(ComputerRemote.UPDATE_DESKTOP, DesktopFeatures.NONE.actionUpdate(ComputerRemote.CONTROL))
        val overview = DesktopViews.parse("overview", JSONObject("""{"projects":[],"computer_use":true}""")) as DesktopOverview
        assertNull(DesktopFeatures.from(overview).actionUpdate(ComputerRemote.CONTROL))
    }

    @Test fun stopSupersedesThePendingAnswerAndOlderStatusReads() {
        val requests = ComputerRemote.Requests()
        val answer = ComputerRemote.answer(ComputerRemote.parse(status()).approvals.first(), "allow")
        assertTrue(requests.start("answer", answer))
        assertFalse(requests.start("second", answer))
        requests.reading("before")
        assertTrue(requests.start("stop", ComputerRemote.stop()))
        assertFalse(requests.start("duplicate", ComputerRemote.stop()))
        assertFalse(requests.start("resume", ComputerRemote.resume()))
        requests.reading("during")
        assertTrue(requests.finish("stop", true))
        assertFalse(requests.busy)
        requests.reading("next")
        assertFalse(requests.finish("answer", true))
        assertFalse(requests.finish("before", true))
        assertFalse(requests.finish("during", true))
        assertTrue(requests.finish("next", true))
    }

    @Test fun aRefusedStopCanBeRetriedWhileResumeStillWaits() {
        val requests = ComputerRemote.Requests()
        assertTrue(requests.start("resume", ComputerRemote.resume()))
        assertTrue(requests.start("stop", ComputerRemote.stop()))
        assertTrue(requests.finish("stop", false))
        assertTrue(requests.busy)
        assertFalse(requests.stopping)
        assertTrue(requests.start("retry", ComputerRemote.stop()))
        assertFalse(requests.finish("resume", false))
        assertTrue(requests.stopping)
        assertTrue(requests.finish("retry", true))
        assertFalse(requests.busy)
    }

    @Test fun theBannerShowsOnEveryPageOfAPairedPhoneButTheBrowser() {
        for (page in listOf("Rem", "Threads", "Chat", "Files", "Kanban", "More", "Desktop")) assertTrue(page, ComputerRemote.showsBanner(paired = true, page))
        assertFalse(ComputerRemote.showsBanner(paired = true, "Browser"))
        assertFalse(ComputerRemote.showsBanner(paired = false, "Rem"))
    }
}
