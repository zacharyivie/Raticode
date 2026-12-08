package dev.raticode.mobile.live

import org.json.JSONArray
import org.json.JSONObject

/**
 * One of the user's Rems: the default Rem (id `rem`, always named Rem) or one they added on the desktop. [picture] is a
 * built-in colour of Rem's rat. A desktop from before several Rems sends none, and the phone then knows only Rem.
 */
data class RemPerson(val id: String, val name: String, val picture: String, val isDefault: Boolean = false,
                     val removed: Boolean = false)

/**
 * An added Rem's own reply while it is written: [cancelReply] names the message Cancel stops, or is blank. [answering] is
 * the message it answers, quoted while that Rem writes other replies beside it; blank from an older desktop.
 */
data class RemLane(val turnState: String, val turnLabel: String, val draftReply: String, val cancelReply: String,
                   val answering: String = "") {
    val replying get() = turnState == "replying"
}

/**
 * One of a Rem's replies beside its first, to messages it read while that one ran, written at the same time. [remId] is
 * the Rem writing it, [answering] the message it answers and [cancelReply] the one its own Cancel stops, or blank once
 * it acts on its reply.
 */
data class RemOtherReply(val id: String, val turnLabel: String, val draftReply: String, val cancelReply: String, val answering: String,
                         val remId: String = Rems.DEFAULT_ID)

/** Settings › Rems as the desktop sends it ([Rems.READ]); projects by catalog ID. */
data class RemsSettings(val revision: Int, val rems: List<RemSettingsRow>, val projects: List<RemProjectChoice>, val pictures: List<String>,
                        val accounts: List<RemAccountChoice>, val providers: List<Pair<String, String>>, val added: String = "",
                        /** A random unused rat name the desktop picked for Add a Rem's blank Name box; blank from an older desktop. */
                        val suggestedName: String = "",
                        /** What "Same as Rem" runs: Rem's own [Rems.CONFIG_KEYS]; empty from an older desktop. */
                        val defaults: Map<String, String> = emptyMap())
/** One Rem's own settings. [config] holds its chat and work providers and models and its accounts, blank for Rem's own. */
data class RemSettingsRow(val person: RemPerson, val instructions: String, val projects: List<String>, val hiddenProjects: Int,
                          val maxThreads: Int, val selfWork: Boolean, val pullBacklog: Boolean, val approveOwn: Boolean,
                          val config: Map<String, String>, val accounts: Map<String, String>, val running: Int)
data class RemProjectChoice(val id: String, val name: String, val rems: List<String>)
data class RemAccountChoice(val provider: String, val label: String, val accounts: List<String>)

/**
 * Several Rems in one chat, the same rules as the desktop's frontend/src/lib/rems.js: who wrote a message, what the
 * chat shows when filtered to one Rem, the small "Auto-routed to" note and "@" completion in the message box.
 */
object Rems {
    const val DEFAULT_ID = "rem"
    /** Settings › Rems, read from a desktop whose overview says `rems`. */
    const val READ = "rem.rems"
    /** Add, change or remove a Rem: `action` add, edit or remove, with `rem_id` and the fields that change. */
    const val CHANGE = "rem.rems.change"
    val DEFAULT = RemPerson(DEFAULT_ID, "Rem", "rem", isDefault = true)
    /** An added Rem's own provider, model and effort for its chat and its work; each edit sends them all back. */
    val CONFIG_KEYS = listOf("chat_provider", "chat_model", "chat_effort", "provider", "model", "effort")

    /** [params] for [remId]'s own self-work (`selfwork.read`, `selfwork.objectives`, `selfwork.settings`): `rem_id` for an added Rem, none for Rem. */
    fun forRem(params: JSONObject, remId: String?): JSONObject =
        params.apply { if (!remId.isNullOrBlank() && remId != DEFAULT_ID) put("rem_id", remId) }

    /** Rems whose own objectives the self-work page can show, Rem first; none with only Rem or a desktop without Rems. */
    fun objectiveChoices(rems: List<RemPerson>, desktopRems: Boolean): List<RemPerson> {
        if (!desktopRems) return emptyList()
        val listed = rems.filterNot { it.removed }
        val ordered = listOf(listed.firstOrNull { it.isDefault } ?: DEFAULT) + listed.filterNot { it.isDefault }
        return if (ordered.size > 1) ordered else emptyList()
    }

    /** The objectives card's title: "Objectives" for Rem, "Hamtaro's objectives" for an added Rem. */
    fun objectivesTitle(person: RemPerson?): String = if (person == null || person.isDefault) "Objectives" else "${person.name}'s objectives"

    /** `rem.rems.change` fields for "Approve its own backlog tickets": turning it on carries the confirmation the user gave. */
    fun approveOwnParams(on: Boolean): JSONObject = JSONObject().put("auto_approve_proposals", on).apply { if (on) put("confirm_auto_approve", true) }

    /** What the phone asks before a Rem may approve its own tickets, as the desktop's Settings › Rems does. */
    fun approveOwnQuestion(name: String) = "Let $name approve tickets it proposes?"
    fun approveOwnWarning(name: String) = "Ideas its self-work research finds go to Backlog already approved, for as long as self-work " +
        "runs, without you reading them first. With backlog pulls on, $name then works on them."

    /** Each picture's hue turn from Rem's indigo, in degrees; slate is grey. Same numbers as the desktop. */
    val HUES = mapOf("rem" to 0f, "teal" to -70f, "amber" to 160f, "rose" to 95f, "violet" to 30f, "lime" to -130f,
        "sky" to -35f, "coral" to 125f, "slate" to 0f)

    /** The rat's fur in the desktop's picture of Rem, before any hue turn. */
    private val FUR = intArrayOf(104, 110, 163)

    /**
     * The 3x3 colour matrix of a picture's filter: CSS's own grayscale(0.85) for slate and hue-rotate() by [HUES] for the
     * rest, the same numbers the desktop's pictureFilter hands the browser.
     */
    private fun pictureMatrix(picture: String): Array<DoubleArray> = if (picture == "slate") {
        val s = 1.0 - 0.85
        arrayOf(doubleArrayOf(0.2126 + 0.7874 * s, 0.7152 - 0.7152 * s, 0.0722 - 0.0722 * s),
            doubleArrayOf(0.2126 - 0.2126 * s, 0.7152 + 0.2848 * s, 0.0722 - 0.0722 * s),
            doubleArrayOf(0.2126 - 0.2126 * s, 0.7152 - 0.7152 * s, 0.0722 + 0.9278 * s))
    } else {
        val turn = Math.toRadians((HUES[picture] ?: 0f).toDouble())
        val c = kotlin.math.cos(turn)
        val s = kotlin.math.sin(turn)
        arrayOf(doubleArrayOf(0.213 + c * 0.787 - s * 0.213, 0.715 - c * 0.715 - s * 0.715, 0.072 - c * 0.072 + s * 0.928),
            doubleArrayOf(0.213 - c * 0.213 + s * 0.143, 0.715 + c * 0.285 + s * 0.14, 0.072 - c * 0.072 - s * 0.283),
            doubleArrayOf(0.213 - c * 0.213 - s * 0.787, 0.715 - c * 0.715 + s * 0.715, 0.072 + c * 0.928 + s * 0.072))
    }

    /**
     * A picture's filter as Android's 4x5 colour matrix (20 numbers, row by row, alpha kept), for the phone's copy of the
     * desktop's picture of Rem; null for Rem's own indigo, which needs none.
     */
    fun pictureColorMatrix(picture: String): FloatArray? {
        if (picture != "slate" && (HUES[picture] ?: 0f) == 0f) return null
        val matrix = pictureMatrix(picture)
        return FloatArray(20).also { out ->
            for (row in 0..2) for (column in 0..2) out[row * 5 + column] = matrix[row][column].toFloat()
            out[18] = 1f
        }
    }

    /**
     * A Rem's skin colour as 0xRRGGBB: the fur of its picture after the picture's filter, worked out with CSS's own
     * hue-rotate() and grayscale() matrices exactly as the desktop's pictureSkin does, so a working Rem pulses in the same
     * colour on both.
     */
    fun skin(picture: String): Int = pictureMatrix(picture).fold(0) { colour, row ->
        val channel = Math.round(row[0] * FUR[0] + row[1] * FUR[1] + row[2] * FUR[2]).toInt().coerceIn(0, 255)
        (colour shl 8) or channel
    }

    /** What a Rem is busy with, for its picture's TalkBack label, as the desktop's workingWords: "working on 2 things". */
    fun workingWords(count: Int): String = if (count > 0) "working on $count ${if (count == 1) "thing" else "things"}" else ""

    fun parse(array: JSONArray?): List<RemPerson> {
        val found = buildList {
            for (i in 0 until (array?.length() ?: 0)) {
                val item = array?.optJSONObject(i) ?: continue
                val id = item.optString("id")
                if (id.isBlank()) continue
                add(RemPerson(id, item.optString("name").ifBlank { "Rem" }, item.optString("picture").ifBlank { "rem" },
                    isDefault = id == DEFAULT_ID))
            }
        }
        return if (found.any { it.id == DEFAULT_ID }) found else listOf(DEFAULT) + found
    }

    /** `other_replies`: each Rem's replies beside its first, oldest first; none from an older desktop. */
    fun parseOtherReplies(array: JSONArray?): List<RemOtherReply> = buildList {
        for (i in 0 until (array?.length() ?: 0)) {
            val reply = array?.optJSONObject(i) ?: continue
            val id = reply.optString("id").take(64)
            if (id.isBlank() || reply.optString("turn_state") != "replying") continue
            add(RemOtherReply(id, reply.optString("turn_label").take(120), reply.optString("draft_reply").take(4000),
                reply.optString("cancel_reply").take(128), reply.optString("answering").take(128),
                reply.optString("rem_id").take(64).ifBlank { DEFAULT_ID }))
        }
    }.take(24)

    fun parseLanes(json: JSONObject?): Map<String, RemLane> = buildMap {
        json?.keys()?.forEach { id ->
            val lane = json.optJSONObject(id) ?: return@forEach
            put(id.take(64), RemLane(lane.optString("turn_state", "idle").take(40), lane.optString("turn_label").take(120),
                lane.optString("draft_reply").take(4000), lane.optString("cancel_reply").take(128), lane.optString("answering").take(128)))
        }
    }

    /** `waiting_for`: the Rem ids the waiting line is for, at most a dozen. */
    fun parseIds(array: JSONArray?): List<String> = strings(array).map { it.take(64) }.take(12)

    /** The Rems the waiting line is for ([RemHome.waitingFor]); empty with only Rem or from an older desktop. */
    fun waitingRems(home: RemHome): List<RemPerson> =
        if (home.turnState != RemHome.WAITING) emptyList() else home.waitingFor.map { byId(home.rems, it, home.remsFormer) }

    /**
     * Whether the chat names who wrote each run of messages: while there are added Rems, and after one is removed while
     * its messages are still in the chat, so they keep its name and picture instead of looking like Rem's. As on the desktop.
     */
    fun showsNames(severalRems: Boolean, authors: List<Pair<String, String>>): Boolean =
        severalRems || authors.any { (role, remId) -> role != "user" && authorOf(remId) != DEFAULT_ID }

    fun parseSettings(json: JSONObject): RemsSettings {
        val rows = buildList {
            val array = json.optJSONArray("rems")
            for (i in 0 until (array?.length() ?: 0)) {
                val r = array?.optJSONObject(i) ?: continue
                val id = r.optString("id").take(64)
                if (id.isBlank()) continue
                val work = r.optJSONObject("self_work")
                val config = r.optJSONObject("config")
                val accounts = config?.optJSONObject("provider_accounts")
                add(RemSettingsRow(RemPerson(id, r.optString("name").ifBlank { "Rem" }.take(40), r.optString("picture").ifBlank { "rem" }.take(20),
                    isDefault = id == DEFAULT_ID), r.optString("instructions").take(2000), strings(r.optJSONArray("projects")),
                    r.optInt("hidden_projects").coerceAtLeast(0), r.optInt("max_threads", 2).coerceIn(1, 16),
                    work?.optBoolean("enabled") == true, work?.optBoolean("auto_pull_backlog") == true,
                    work?.optBoolean("auto_approve_proposals") == true,
                    CONFIG_KEYS.associateWith { config?.optString(it).orEmpty().take(160) },
                    accounts?.keys()?.asSequence()?.associate { it.take(40) to accounts.optString(it).take(80) }.orEmpty(),
                    r.optInt("running").coerceAtLeast(0)))
            }
        }
        val projects = json.optJSONArray("projects")
        val accounts = json.optJSONArray("accounts")
        val providers = json.optJSONArray("providers")
        return RemsSettings(json.optInt("revision"), rows,
            (0 until (projects?.length() ?: 0)).mapNotNull { i -> projects?.optJSONObject(i)?.let {
                RemProjectChoice(it.optString("project_id"), it.optString("name").take(160), strings(it.optJSONArray("rems"))) } },
            strings(json.optJSONArray("pictures")).ifEmpty { HUES.keys.filter { it != "rem" } },
            (0 until (accounts?.length() ?: 0)).mapNotNull { i -> accounts?.optJSONObject(i)?.let {
                RemAccountChoice(it.optString("provider"), it.optString("label"), strings(it.optJSONArray("accounts"))) } },
            (0 until (providers?.length() ?: 0)).mapNotNull { i -> providers?.optJSONObject(i)?.let { it.optString("id") to it.optString("label") } },
            json.optJSONObject("added")?.optString("id").orEmpty(), json.optString("suggested_name").trim().take(40),
            json.optJSONObject("defaults")?.let { d -> CONFIG_KEYS.associateWith { d.optString(it).take(160) } }.orEmpty())
    }

    /** A work or chat provider, model and effort; a blank model is the provider's own default. */
    data class Selection(val provider: String, val model: String, val effort: String)

    private fun selection(config: Map<String, String>, keys: Triple<String, String, String>) = Selection(config[keys.first].orEmpty(),
        config[keys.second].orEmpty().takeIf { it != "cli-default" }.orEmpty(), config[keys.third].orEmpty())

    /**
     * What an added Rem's work or chat runs with on "Same as Rem", as the desktop's inheritedSelections: Rem's, and for a
     * chat without its own provider, the work selection (`rems.config_for` on the desktop). [chat] picks the chat's keys.
     */
    fun inherited(defaults: Map<String, String>, config: Map<String, String>, chat: Boolean): Selection {
        val workKeys = Triple("provider", "model", "effort")
        val work = selection(if (config["provider"].orEmpty().isNotBlank()) config else defaults, workKeys)
        if (!chat) return work
        return if (defaults["chat_provider"].orEmpty().isNotBlank()) selection(defaults, Triple("chat_provider", "chat_model", "chat_effort")) else work
    }

    /** Where "Its own" starts, as on the desktop: what it ran on "Same as Rem", else [firstProvider] on its own default model. */
    fun startOwn(inherited: Selection, firstProvider: String?): Selection? =
        inherited.takeIf { it.provider.isNotBlank() } ?: firstProvider?.let { Selection(it, "", "") }

    /** The line under "Same as Rem": what it runs, such as "Codex · gpt-5.5 · high"; blank when the desktop didn't say. */
    fun inheritedLine(inherited: Selection, providers: List<Pair<String, String>>): String =
        if (inherited.provider.isBlank()) "" else listOf(providers.firstOrNull { it.first == inherited.provider }?.second ?: inherited.provider,
            inherited.model.ifBlank { "Default model" }, inherited.effort).filter { it.isNotBlank() }.joinToString(" · ")

    /**
     * Add a Rem's name fields, as the desktop's newRemName: the name the user typed, kept as typed, or, left blank,
     * the suggested rat name the form showed. The desktop keeps that one if it is still free, else picks another.
     */
    fun newRemName(typed: String, suggested: String): JSONObject = JSONObject().apply {
        val name = typed.trim()
        if (name.isNotEmpty()) put("name", name) else if (suggested.isNotBlank()) put("suggested_name", suggested)
    }

    private fun strings(array: JSONArray?): List<String> =
        (0 until (array?.length() ?: 0)).mapNotNull { array?.optString(it)?.takeIf { s -> s.isNotBlank() } }

    /** Removed Rems' kept names and pictures, so their old messages still say who wrote them. */
    fun parseFormer(json: JSONObject?): Map<String, RemPerson> = buildMap {
        json?.keys()?.forEach { id ->
            val item = json.optJSONObject(id) ?: return@forEach
            put(id, RemPerson(id, item.optString("name").ifBlank { "Rem" }, item.optString("picture").ifBlank { "slate" }, removed = true))
        }
    }

    fun byId(rems: List<RemPerson>, id: String, former: Map<String, RemPerson> = emptyMap()): RemPerson =
        rems.firstOrNull { it.id == id } ?: former[id] ?: rems.firstOrNull { it.isDefault } ?: DEFAULT

    /** The Rem that wrote [remId]'s message; blank is the default Rem. */
    fun authorOf(remId: String): String = remId.ifBlank { DEFAULT_ID }

    /** Whether a message belongs in the chat filtered to [remId]; null shows every message. */
    fun belongsTo(role: String, remId: String, routedTo: List<String>, filter: String?): Boolean {
        if (filter == null) return true
        if (role == "user") return if (routedTo.isEmpty()) filter == DEFAULT_ID else filter in routedTo
        return authorOf(remId) == filter
    }

    /** "Auto-routed to Hamtaro" under a message Rem routed on its own; blank when the user named the Rem. */
    fun routedNote(routedTo: List<String>, autoRouted: Boolean, rems: List<RemPerson>,
                   former: Map<String, RemPerson> = emptyMap()): String {
        val targets = routedTo.filter { it != DEFAULT_ID }
        if (!autoRouted || targets.isEmpty()) return ""
        return "Auto-routed to " + targets.joinToString(", ") { byId(rems, it, former).name }
    }

    /** The line under an added Rem's reply while it writes: "Pax is replying…", or its own label. */
    fun laneLine(person: RemPerson, lane: RemLane): String =
        if (lane.turnLabel.isBlank()) "${person.name} is replying…" else "${person.name}: ${lane.turnLabel.removeSuffix("…")}…"

    /** Whether a message starts a new run in the chat: another role, or another Rem's message. */
    fun startsRun(previousRole: String?, previousRemId: String, role: String, remId: String): Boolean =
        previousRole == null || previousRole != role || (role != "user" && authorOf(previousRemId) != authorOf(remId))

    /** The message box's hint: "Message your Rems" once there are several, as on the desktop. */
    fun hint(several: Boolean): String = if (several) "Message your Rems · @ to pick one" else "Message Rem"

    /** The "@" fragment the caret ends, as its start index and the letters typed after "@"; null for none. */
    data class Mention(val start: Int, val query: String)

    private val MENTION = Regex("(^|[\\s(])@([\\p{L}\\p{N}_-]{0,24})$")

    fun mentionAt(draft: String, caret: Int = draft.length): Mention? {
        val before = draft.substring(0, caret.coerceIn(0, draft.length))
        val match = MENTION.find(before) ?: return null
        val typed = match.groupValues[2]
        return Mention(before.length - typed.length - 1, typed)
    }

    fun matches(rems: List<RemPerson>, query: String): List<RemPerson> =
        rems.filter { it.name.startsWith(query, ignoreCase = true) }

    /** The draft with the fragment replaced by "@Name ", and where the caret goes after it. */
    fun complete(draft: String, mention: Mention, name: String): Pair<String, Int> {
        val end = mention.start + 1 + mention.query.length
        val rest = draft.substring(end)
        val spacer = if (rest.startsWith(" ")) "" else " "
        return "${draft.substring(0, mention.start)}@$name$spacer$rest" to mention.start + name.length + 2
    }
}
