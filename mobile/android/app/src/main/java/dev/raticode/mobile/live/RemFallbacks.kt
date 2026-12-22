package dev.raticode.mobile.live

import org.json.JSONArray
import org.json.JSONObject
import java.time.Instant
import java.time.OffsetDateTime

/** One of a Rem's fallback providers, in its ordered list: a provider and a model, blank for the provider's default. */
data class RemFallbackEntry(val provider: String, val model: String = "") {
    fun normalized() = copy(model = model.trim().let { if (it == "cli-default") "" else it })
}

/** A provider with at least one unused model. Without a catalog the user can type a name. */
data class FallbackChoice(val provider: String, val label: String, val ready: Boolean?,
                          val models: List<String>, val typed: Boolean, val used: Set<String>,
                          val reserved: Set<String>) {
    fun first() = RemFallbackEntry(provider, models.firstOrNull().orEmpty())
    fun allows(model: String) = model !in reserved && model !in used && (typed || model in models)
}

/**
 * A Rem whose provider broke, as the desktop's rem.home `provider_fallbacks` and a Rems row's `fallback` send it. [kind] is
 * [RemFallbacks.FALLBACK] (a fallback stands in until [until]) or [RemFallbacks.STOPPED] (its self-work stopped, [text] says
 * why, [retryAt] is when it tries again by itself). [selfWorkRevision] is that Rem's self-work settings revision, which Try
 * again now sends back; null from a desktop that doesn't send it, and the phone then offers no Try again now.
 */
data class RemFallbackItem(val remId: String, val kind: String, val provider: String, val label: String, val cause: String = "",
                           val model: String = "", val fromProvider: String = "", val fromLabel: String = "", val reason: String = "",
                           val until: String = "", val text: String = "", val retryAt: String = "", val hasFallbacks: Boolean = false,
                           val selfWorkRevision: Long? = null) {
    val onFallback get() = kind == RemFallbacks.FALLBACK
}

/**
 * Fallback providers on the phone, the same words and rules as the desktop's frontend/src/lib/providerFallbacks.js: the
 * banner above Rem's chat, and the Fallback providers section of a Rem in Settings › Rems.
 */
object RemFallbacks {
    const val FALLBACK = "fallback"
    const val STOPPED = "stopped"
    const val STOP_BUTTON = "Stop using fallback model"
    const val TRY_AGAIN_BUTTON = "Try again now"
    /** What a desktop that doesn't say uses: a fallback stands in for 4 hours, and a Rem lists at most 5. */
    const val DEFAULT_HOURS = 4
    const val DEFAULT_MAX = 5
    private const val STOPPED_LEAD = "Stopped starting new work: "

    fun parseItem(json: JSONObject?): RemFallbackItem? {
        json ?: return null
        val kind = json.optString("kind")
        val remId = json.optString("rem_id").take(64)
        if (kind != FALLBACK && kind != STOPPED || remId.isBlank()) return null
        return RemFallbackItem(remId, kind, json.optString("provider").take(40), json.optString("label").take(200),
            json.optString("cause").take(40), json.optString("model").take(160), json.optString("from_provider").take(40),
            json.optString("from_label").take(80), json.optString("reason").take(200), json.optString("until").take(40),
            json.optString("text").take(600), if (json.isNull("retry_at")) "" else json.optString("retry_at").take(40),
            json.optBoolean("has_fallbacks"),
            json.optLong("self_work_revision", -1).takeIf { it >= 0 && json.has("self_work_revision") && !json.isNull("self_work_revision") })
    }

    /** rem.home's `provider_fallbacks`; none from a desktop without fallback providers. */
    fun parse(array: JSONArray?): List<RemFallbackItem> =
        (0 until (array?.length() ?: 0)).mapNotNull { parseItem(array?.optJSONObject(it)) }.take(13)

    /** A Rems row's `fallback_providers`, in order; null when the desktop doesn't send the list. */
    fun parseList(row: JSONObject): List<RemFallbackEntry>? {
        val array = row.optJSONArray("fallback_providers") ?: return null
        return (0 until array.length()).mapNotNull { i ->
            array.optJSONObject(i)?.let { RemFallbackEntry(it.optString("provider").take(40), it.optString("model").take(160)) }
                ?.takeIf { it.provider.isNotBlank() }
        }.take(10)
    }

    private fun instant(text: String): Instant? = runCatching { OffsetDateTime.parse(text).toInstant() }.getOrNull()
        ?: runCatching { Instant.parse(text) }.getOrNull()

    /** "3 h 20 min" or "12 min" until [until], an ISO time; at least a minute, blank when it can't be read. */
    fun timeLeft(until: String, now: Instant = Instant.now()): String {
        val end = instant(until) ?: return ""
        val minutes = maxOf(1L, Math.floorDiv(end.toEpochMilli() - now.toEpochMilli(), 60_000L) + 1)
        val hours = minutes / 60
        val rest = minutes % 60
        if (hours == 0L) return "$rest min"
        return if (rest > 0) "$hours h $rest min" else "$hours h"
    }

    /** The banner's line for a Rem on its fallback; [name] is the Rem's, given when the chat has several. */
    fun fallbackLine(item: RemFallbackItem, now: Instant = Instant.now(), name: String = ""): String {
        val who = if (name.isNotBlank()) "$name is using" else "Using"
        val from = item.fromLabel.ifBlank { item.fromProvider }
        val why = if (item.reason.isNotBlank()) " $from failed because ${item.reason}." else ""
        val left = timeLeft(item.until, now)
        return "$who fallback ${item.label.ifBlank { item.provider }}.$why${if (left.isNotBlank()) " Back to $from in $left." else ""}"
    }

    /** When a stopped Rem's self-work starts again by itself: after a sign-in, or once its wait is over. Blank past the wait. */
    fun stoppedRetry(item: RemFallbackItem, now: Instant = Instant.now()): String {
        val name = item.label.ifBlank { item.provider }
        if (item.cause == "signed_out") return "Starts again once you sign in to $name."
        val end = instant(item.retryAt) ?: return ""
        if (!end.isAfter(now)) return ""
        return "Tries again in ${timeLeft(item.retryAt, now)}, or as soon as $name answers."
    }

    /** A stopped Rem's line: the desktop's sentence, naming the Rem when the chat has several, then when it starts again. */
    fun stoppedLine(item: RemFallbackItem, name: String = "", now: Instant = Instant.now()): String {
        val reason = item.text.removePrefix(STOPPED_LEAD)
        val lead = if (name.isNotBlank()) "$name's self-work stopped starting new work. ${reason.replaceFirstChar(Char::uppercaseChar)}" else item.text
        return listOf(lead, stoppedRetry(item, now)).filter { it.isNotBlank() }.joinToString(" ")
    }

    /** The banners the chat shows: every Rem's, or with a Rem picked, only that Rem's. */
    fun shown(items: List<RemFallbackItem>, filter: String?): List<RemFallbackItem> = items.filter { filter == null || it.remId == filter }

    /** Stop using fallback model: `rem.rems.change` for [remId]; it needs no revision. */
    fun stopParams(remId: String): JSONObject = JSONObject().put("action", "edit").put("rem_id", remId).put("stop_fallback", true)

    /** Try again now: `selfwork.settings` start_now for the stopped Rem, as Start now does; null when the desktop didn't say how. */
    fun tryAgainParams(item: RemFallbackItem): JSONObject? {
        val revision = item.selfWorkRevision ?: return null
        return Rems.forRem(JSONObject().put("start_now", true).put("expected_revision", revision), item.remId)
    }

    /** `rem.rems.change` fields that save a Rem's whole list in this order. */
    fun listParams(list: List<RemFallbackEntry>): JSONObject = JSONObject().put("fallback_providers",
        JSONArray(list.map { JSONObject().put("provider", it.provider).put("model", it.model.trim()) }))

    /** The list with the entry at [index] moved by [step] (-1 up, 1 down); unchanged at an end. */
    fun move(list: List<RemFallbackEntry>, index: Int, step: Int): List<RemFallbackEntry> {
        val target = index + step
        if (index !in list.indices || target !in list.indices) return list
        return list.toMutableList().apply { this[index] = list[target]; this[target] = list[index] }
    }

    /** A model catalog can include signed-out providers. Only the desktop's readiness check permits automatic Add. */
    fun choices(view: RemsSettings, catalog: Map<String, List<String>>, listed: List<RemFallbackEntry>,
                config: Map<String, String>, editing: Int? = null, workModel: String? = null): List<FallbackChoice> {
        val own = config["provider"].orEmpty()
        val provider = own.ifBlank { view.defaults["provider"].orEmpty() }.ifBlank { "codex" }
        // Older desktops omit work_model. A blank model inherits only when the provider stays the same.
        val model = workModel ?: config["model"].orEmpty().ifBlank {
            if (own.isBlank() || own == view.defaults["provider"]) view.defaults["model"].orEmpty() else ""
        }
        val work = RemFallbackEntry(provider, model).normalized()
        val others = listed.filterIndexed { index, _ -> index != editing }.map { it.normalized() }
        val saved = editing?.let { listed.getOrNull(it) }
        return view.providers.mapNotNull { (id, label) ->
            // The runner skips the work provider's default and the model that just failed.
            val reserved = if (id == work.provider) setOf("", work.model) else emptySet()
            val used = others.filter { it.provider == id }.map { it.model }.toSet()
            val names = catalog[id].orEmpty().map { it.trim() }.filterNot { it.isBlank() || it.equals("default", true) || it == "cli-default" }
            val previous = saved?.takeIf { it.provider == id }?.normalized()?.model
            val models = (listOf("") + names + listOfNotNull(previous)).distinct().filterNot { it in used || it in reserved }
            if (names.isNotEmpty() && models.isEmpty() && previous == null) null
            else FallbackChoice(id, label, view.fallbackReadiness[id], models, names.isEmpty(), used, reserved)
        }
    }

    /** Only an unused ready alternative can be added without asking for a provider and model. */
    fun readyAlternative(choices: List<FallbackChoice>, listed: List<RemFallbackEntry>): RemFallbackEntry? =
        choices.firstOrNull { it.ready == true && it.allows("") && listed.none { entry -> entry.provider == it.provider } }?.first()

    /** "Codex (gpt-5.5)" or "Codex" for an entry, by the providers' labels. */
    fun entryName(entry: RemFallbackEntry, providers: List<Pair<String, String>>): String {
        val label = providers.firstOrNull { it.first == entry.provider }?.second ?: entry.provider
        return if (entry.model.isNotBlank()) "$label (${entry.model})" else label
    }

    /** What the section says when folded: the fallback in use, the list in order, or None. */
    fun summary(state: RemFallbackItem?, list: List<RemFallbackEntry>, providers: List<Pair<String, String>>): String = when {
        state?.onFallback == true -> "Using ${state.label}"
        list.isNotEmpty() -> list.joinToString(" → ") { entryName(it, providers) }
        else -> "None"
    }

    /** The note above the list, as the desktop's Fallback providers group says it. */
    fun explanation(name: String, hours: Int): String = "If $name's provider stops working and retrying won't help (its sign-in " +
        "ran out, it's down for maintenance, or it stays down after retries), $name moves its work to the first provider here " +
        "that works, in this order, for $hours hours, and tries the stopped task again there. With none set, its self-work " +
        "stops until the provider works again."
}
