package dev.raticode.mobile.live

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

/**
 * A reconnect clears what the desktop said it takes until its overview answers again, while Rem's chat and other
 * screens still show the last session's messages and buttons. A tap in that window must wait, not tell the user to
 * update a computer that is current (the reported "Update Raticode on your computer to get files from links").
 */
class FeatureGateTest {
    private val nothing = DesktopOverview(emptyList(), rem = false, settings = false, usage = false)

    @Test fun aTapBeforeThisSessionsOverviewAnswersWaitsInsteadOfSayingUpdate() {
        // Just reconnected: every field is off and the overview hasn't answered.
        assertEquals(FeatureGate.WAIT, FeatureGate.of(DesktopFeatures.NONE.fileLinks, known = false))
        // The overview answered with file_links, as 0.7.0 and later desktops send.
        val current = DesktopFeatures.from(nothing.copy(fileLinks = true))
        assertEquals(FeatureGate.SEND, FeatureGate.of(current.fileLinks, known = true))
        // Only an overview that answered without it means the desktop is older.
        assertEquals(FeatureGate.UPDATE, FeatureGate.of(DesktopFeatures.from(nothing).fileLinks, known = true))
    }

    @Test fun aFeatureRemHomeAlreadyTurnedOnIsSentWithoutWaiting() {
        // Rem's home view can turn file links on before the overview answers.
        assertEquals(FeatureGate.SEND, FeatureGate.of(supported = true, known = false))
    }

    @Test fun eachGatedActionNamesItsUpdateOnlyWhileItsFeatureIsOff() {
        val gated = mapOf(
            "workflows.run" to Workflows.UPDATE_DESKTOP,
            DesktopBrowser.OPEN to DesktopBrowser.UPDATE_DESKTOP,
            Posts.ACTIONS.first() to Posts.UPDATE_DESKTOP,
            RunPause.PAUSE to RunPause.UPDATE_DESKTOP,
            RunPause.RESUME to RunPause.UPDATE_DESKTOP,
            RemDecisions.CHANGE to RemDecisions.UPDATE_DESKTOP,
        )
        for ((op, update) in gated) assertEquals(op, update, DesktopFeatures.NONE.actionUpdate(op))
        // A workflow action that came after workflows names its own update once workflows are on.
        val workflowsOnly = DesktopFeatures.from(nothing.copy(workflows = true))
        val later = mapOf(
            Workflows.TRIGGER to Workflows.UPDATE_TRIGGERS,
            Workflows.APPROVE to Workflows.UPDATE_APPROVAL,
            Workflows.TEST_ACTIONS.first() to Workflows.UPDATE_TESTS,
        )
        for ((op, update) in later) {
            assertEquals(op, Workflows.UPDATE_DESKTOP, DesktopFeatures.NONE.actionUpdate(op))
            assertEquals(op, update, workflowsOnly.actionUpdate(op))
        }
        val everything = DesktopFeatures.from(nothing.copy(workflows = true, browser = true, posts = true, computers = true,
            computerPlacement = true, runThere = true, runPause = true, remDecisions = true, workflowTriggers = true,
            workflowTriggerApproval = true, workflowTests = true))
        for (op in gated.keys + later.keys) assertNull(op, everything.actionUpdate(op))
    }

    @Test fun actionsWithoutAFeatureNeedNoUpdate() {
        assertNull(DesktopFeatures.NONE.actionUpdate("rem.message"))
    }
}
