package dev.raticode.mobile.live

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test
import java.util.UUID

/** The Approvals card's line under each answer: what that answer runs next, from the desktop's approval.snapshot. */
class ApprovalNextTest {
    private fun step(answer: String, runs: List<String>, mayRun: List<String> = emptyList(), option: String? = null) =
        JSONObject().put("answer", answer).put("runs", JSONArray(runs)).put("may_run", JSONArray(mayRun))
            .also { if (option != null) it.put("option", option) }

    private fun approval(vararg steps: JSONObject) = JSONObject().put("approval_id", UUID.randomUUID().toString())
        .put("action_digest", "a".repeat(64)).put("source", "workflow").put("title", "Workflow release")
        .put("summary", "Ship it?").put("requested_at", "now").put("instruction_required", false)
        .put("next", JSONArray(steps.toList()))

    private fun validate(vararg approvals: JSONObject) = IncomingValidation.validate(JSONObject().put("type", "approval.snapshot")
        .put("request_id", UUID.randomUUID().toString()).put("thread_id", JSONObject.NULL)
        .put("payload", JSONObject().put("remote_allowed", true).put("approvals", JSONArray(approvals.toList()))))

    @Test fun eachAnswerSaysWhatRunsNext() {
        // A guarded gate: act after Approve, record after Reject. An unguarded one runs publish either way.
        val guarded = approval(step("approve", listOf("act")), step("reject", listOf("record")))
        val unguarded = approval(step("approve", listOf("publish")), step("reject", listOf("publish")), step("timeout", emptyList()))
        validate(guarded, unguarded)
        val (first, second) = parseApprovals(JSONArray(listOf(guarded, unguarded)))
        assertEquals("Then: act", first.next.forAnswer("approve")?.line)
        assertEquals("Then: record", first.next.forAnswer("reject")?.line)
        assertEquals("Then: publish", second.next.forAnswer("reject")?.line)
        assertEquals("If time runs out: the run ends", second.next.forAnswer("timeout")?.line)
        assertNull(first.next.forAnswer("timeout"))
    }

    @Test fun optionsMayRunAndTheRunEndingReadPlainly() {
        val options = approval(step("option", listOf("ship"), listOf("notify"), option = "Stable"), step("option", emptyList(), option = "Hold"))
            .put("options", JSONArray(listOf("Stable", "Hold")))
        validate(options)
        val next = parseApprovals(JSONArray(listOf(options))).single().next
        assertEquals("Then: ship, notify (may run)", next.forAnswer("option", "Stable")?.line)
        assertEquals("Then: the run ends", next.forAnswer("option", "Hold")?.line)
        assertNull(next.forAnswer("option", "Beta"))
    }

    @Test fun anOlderDesktopSendsNoNextAndTheCardShowsNoLine() {
        val plain = approval().apply { remove("next") }
        validate(plain)
        assertEquals(emptyList<ApprovalNext>(), parseApprovals(JSONArray(listOf(plain))).single().next)
    }

    @Test fun nextIsStrictlyBounded() {
        for (bad in listOf(
            step("maybe", listOf("act")),
            step("approve", listOf("")),
            step("approve", listOf("x".repeat(161))),
            step("approve", List(33) { "n$it" }),
            step("approve", listOf("act")).put("command", "sh"),
            step("approve", listOf("act")).apply { remove("may_run") },
            step("option", listOf("act"), option = ""),
        )) assertThrows(IllegalArgumentException::class.java) { validate(approval(bad)) }
        assertThrows(IllegalArgumentException::class.java) { validate(approval(*Array(11) { step("reject", emptyList()) })) }
    }
}
