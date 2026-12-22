package dev.raticode.mobile.live

/** What one answer to a workflow approval runs next. [answer] is approve, reject, option (with [option]) or timeout;
 *  [runs] start for that answer and [mayRun] may, since their condition also reads something besides the answer. */
data class ApprovalNext(val answer: String, val option: String?, val runs: List<String>, val mayRun: List<String>) {
    /** The line under the answer's button, in the desktop approval dialog's words. */
    val line: String get() {
        val targets = (runs + mayRun.map { "$it (may run)" }).joinToString(", ").ifEmpty { "the run ends" }
        return if (answer == "timeout") "If time runs out: $targets" else "Then: $targets"
    }
}

/** The entry for one answer: Approve, Reject, an option's button, or the timeout; null when the desktop didn't say. */
fun List<ApprovalNext>.forAnswer(answer: String, option: String? = null): ApprovalNext? =
    firstOrNull { it.answer == answer && (answer != "option" || it.option == option) }
