package dev.raticode.mobile.live

import android.app.Activity
import android.app.KeyguardManager
import android.content.Context
import android.os.SystemClock
import androidx.annotation.RequiresApi
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import dev.raticode.mobile.applock.AppLockRuntime
import dev.raticode.mobile.childlock.ChildLockRuntime
import dev.raticode.mobile.ui.openInBrowser
import dev.raticode.mobile.ui.startSpec
import dev.raticode.mobile.voice.CommandPlan
import dev.raticode.mobile.voice.PhoneEffects
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONObject

/** Strict live records. A response has no text field, including for errors and contact matches. */
internal data class PhoneTool(val turn: String, val id: String, val name: String, val query: String, val body: String, val stream: String? = null) {
    fun result(status: String) = JSONObject().put("version", 2).put("type", "live.phone.result")
        .put("turn", turn).put("id", id).put("status", status)

    companion object {
        private val uuid = Regex("[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
        private val hidden = Regex("[\\p{Cc}\\p{Cf}]")
        private val base = setOf("version", "type", "turn", "id")
        fun ready(turn: String, source: String) = JSONObject().put("version", 2).put("type", "live.phone.ready")
            .put("turn", turn).put("source", source)

        private fun identity(record: JSONObject, key: String) =
            (record.opt(key) as? String)?.takeIf { uuid.matches(it) }

        /** A malformed tool with valid correlation IDs must not leave Rem waiting for a timeout. */
        fun rejection(record: JSONObject): JSONObject? {
            if (record.opt("type") != "live.phone.tool") return null
            val turn = identity(record, "turn") ?: return null
            val id = identity(record, "id") ?: return null
            return PhoneTool(turn, id, "", "", "").result("failed")
        }

        fun parse(record: JSONObject): PhoneTool? {
            // The connection's reader (StrictJson) makes every whole number a Long, which never equals an Int.
            if (record.opt("version").let { it != 2L && it != 2 }) return null
            val turn = identity(record, "turn") ?: return null
            val id = identity(record, "id") ?: return null
            val keys = record.keys().asSequence().toSet()
            val type = record.opt("type")
            if (type == "live.phone.cancel" || type == "live.phone.run")
                return if (keys == base) PhoneTool(turn, id, type.toString(), "", "") else null
            if (type != "live.phone.tool") return null
            val name = record.opt("name") as? String ?: return null
            val query = record.opt("query") as? String ?: return null
            if (query.isBlank() || hidden.containsMatchIn(query)) return null
            when (name) {
                "contacts", "call", "text" -> if (query.length > 60 || query.any(Char::isDigit) || query.count(Char::isLetter) < 2) return null
                "navigate" -> if (query.length > 200) return null
                "browser" -> if (ChatLinks.web(query) != query || query.any(Char::isWhitespace) ||
                    runCatching { java.net.URI(query).port }.getOrDefault(0).let { it != -1 && it !in 1..65535 }) return null
                else -> return null
            }
            val stream = if (record.has("stream")) identity(record, "stream") ?: return null else null
            if (stream == turn) return null
            val fields = base + "name" + "query" + if (stream == null) emptySet() else setOf("stream")
            if (name != "text") return if (keys == fields) PhoneTool(turn, id, name, query, "", stream) else null
            val body = record.opt("body") as? String ?: return null
            if (keys != fields + "body" || body.isBlank() || body.length > 1000 || hidden.containsMatchIn(body)) return null
            return PhoneTool(turn, id, name, query, body, stream)
        }
    }
}

/** A tap chooses one exact operation. A later permission change can only cancel it. */
internal enum class PhoneUse(val label: String, val status: String) {
    CALL("Call", "calling"), TEXT("Send text", "sent"), DIAL("Open dialer", "dialer"),
    DRAFT("Open draft", "draft"), DIRECTIONS("Start navigation", "navigation"), WEB("Open in browser", "browser")
}

@RequiresApi(29)
internal class PhoneTools(
    private val context: Context,
    private val scope: CoroutineScope,
    private val effects: PhoneEffects = PhoneEffects(context),
    private val search: (String) -> PhoneContacts.Search = { PhoneContacts.search(context, it) },
) {
    // Main thread only. Each offer's predicates close over the actual TLS connection and, for audio, mic stream.
    private class Offer(val words: String?, val stream: String?, val active: () -> Boolean, val send: (JSONObject) -> Unit) {
        val seen = mutableSetOf<String>()
        val cancelled = mutableSetOf<String>()
        var lookup = false
        var action = false
        var authorizedName: String? = null
    }
    // A voice stream identifies the connection only. A screened phrase has its own
    // turn ID, one lookup and one action. Only the phone can authorize the search.
    private var microphone: Offer? = null
    private val offers = linkedMapOf<String, Offer>()
    internal class Review(val tool: PhoneTool, val choices: List<SavedPerson>, val askSearch: Boolean = false)
    private class Tap(val activity: Activity, val view: android.view.View, val use: PhoneUse, val number: String, val at: Long)
    @Volatile var picking = false
    private var tap: Tap? = null
    var review by mutableStateOf<Review?>(null); private set
    var approved by mutableStateOf(false); private set

    fun offer(turn: String, words: String?, active: () -> Boolean, send: (JSONObject) -> Unit) {
        if (words == null) {
            microphone = Offer(null, turn, active, send)
            return
        }
        remember(turn, Offer(words, null, active, send))
    }

    private fun remember(turn: String, offer: Offer) {
        offers.entries.removeAll { !it.value.active() }
        if (offers.size >= 16) offers.remove(offers.keys.first())
        offers[turn] = offer
        scope.launch {
            delay(180_000)
            offers.remove(turn, offer)
        }
    }

    fun forget(turn: String) {
        review?.takeIf { it.tool.turn == turn }?.let { decline(it) }
        offers.remove(turn)
    }

    private fun unlocked() = !context.getSystemService(KeyguardManager::class.java).isKeyguardLocked &&
        !AppLockRuntime.locked(context) && !ChildLockRuntime.locked(context)

    private fun phrase(tool: PhoneTool): Offer? {
        val mic = microphone ?: return null
        if (tool.stream != mic.stream || tool.turn == mic.stream || !mic.active()) return null
        // Keep consumed IDs even after the short-lived offer expires. Fail closed on overflow.
        if (mic.seen.size >= 256 || !mic.seen.add(tool.turn)) return null
        val offer = Offer(null, tool.stream, { microphone === mic && mic.active() }, mic.send)
        remember(tool.turn, offer)
        return offer
    }

    fun receive(tool: PhoneTool, reject: (JSONObject) -> Unit = {}) {
        val control = tool.name == "live.phone.run" || tool.name == "live.phone.cancel"
        val offer = offers[tool.turn] ?: if (!control && tool.stream != null) phrase(tool) else null
        if (offer == null || (!control && tool.stream != offer.stream)) {
            if (!control) reject(tool.result("unavailable"))
            return
        }
        val current = review?.takeIf { it.tool.id == tool.id && it.tool.turn == tool.turn }
        if (tool.name == "live.phone.cancel") {
            if (tool.id in offer.seen) offer.cancelled.add(tool.id)
            if (current != null) clear()
            return
        }
        if (tool.name == "live.phone.run") {
            val chosen = tap ?: return
            if (current == null) return
            clear()
            if (!offer.active() || !unlocked() || SystemClock.elapsedRealtime() - chosen.at > 4000 ||
                chosen.activity.isFinishing || chosen.activity.isDestroyed || !chosen.view.hasWindowFocus()) {
                offer.send(tool.result("unavailable"))
                return
            }
            runCatching { perform(current.tool, chosen) { offer.send(tool.result(it)) } }
                .onFailure { offer.send(tool.result("unknown")) }
            return
        }
        if (tool.id in offer.seen) return
        val lookup = tool.name == "contacts"
        if (offer.action || (lookup && offer.lookup)) { offer.send(tool.result("failed")); return }
        if (lookup) offer.lookup = true else offer.action = true
        offer.seen.add(tool.id)
        val person = tool.name in setOf("contacts", "call", "text")
        if (person && offer.words != null && !Regex("(?<![\\p{L}\\p{N}_])" + Regex.escape(tool.query) +
                "(?![\\p{L}\\p{N}_])", RegexOption.IGNORE_CASE).containsMatchIn(offer.words)) {
            offer.send(tool.result("failed"))
            return
        }
        if (!offer.active() || !unlocked() || review != null) { offer.send(tool.result("unavailable")); return }
        if (person && offer.stream != null) {
            if (offer.authorizedName == null) {
                show(Review(tool, emptyList(), askSearch = true), offer)
                return
            }
            if (!tool.query.equals(offer.authorizedName, ignoreCase = true)) {
                offer.send(tool.result("failed"))
                return
            }
        }
        resolve(tool, offer)
    }

    fun allowSearch(shown: Review, view: android.view.View) {
        if (shown !== review || !shown.askSearch) return
        val offer = offers[shown.tool.turn] ?: return
        if (!offer.active() || !unlocked() || !view.hasWindowFocus()) { decline(shown); return }
        clear()
        offer.authorizedName = shown.tool.query
        resolve(shown.tool, offer)
    }

    private fun resolve(tool: PhoneTool, offer: Offer) {
        val person = tool.name in setOf("contacts", "call", "text")
        scope.launch {
            val found = if (person) withContext(Dispatchers.IO) {
                try { search(tool.query) } catch (_: RuntimeException) { null }
            } else null
            if (tool.id in offer.cancelled) return@launch
            if (offers[tool.turn] !== offer || !offer.active() || !unlocked() || review != null) {
                offer.send(tool.result("unavailable"))
                return@launch
            }
            if (person && found == null) { offer.send(tool.result("failed")); return@launch }
            if (tool.name == "contacts") { offer.send(tool.result(requireNotNull(found).status)); return@launch }
            show(Review(tool, found?.people.orEmpty()), offer)
        }
    }

    private fun show(shown: Review, offer: Offer) {
        review = shown
        val until = SystemClock.elapsedRealtime() + 55_000
        scope.launch {
            while (review === shown) {
                delay(250)
                if (review === shown && (offers[shown.tool.turn] !== offer || !offer.active() ||
                    !unlocked() || SystemClock.elapsedRealtime() >= until)) decline(shown)
            }
        }
    }

    private fun clear() { picking = false; review = null; tap = null; approved = false }

    fun decline(shown: Review) {
        if (shown !== review) return
        clear()
        offers[shown.tool.turn]?.send(shown.tool.result("declined"))
    }

    // Short codes need the dialer or messaging app, even if Android grants direct access.
    private fun direct(number: String) = number.count(Char::isDigit) >= 7 && effects.hasTelephony() &&
        !effects.isEmergency(number)

    fun use(tool: PhoneTool, number: String): PhoneUse = when (tool.name) {
        "call" -> if (effects.canCall() && direct(number)) PhoneUse.CALL else PhoneUse.DIAL
        "text" -> if (effects.mayText() && effects.canText() && direct(number)) PhoneUse.TEXT else PhoneUse.DRAFT
        "browser" -> PhoneUse.WEB
        else -> PhoneUse.DIRECTIONS
    }

    fun approve(shown: Review, activity: Activity, view: android.view.View, use: PhoneUse, number: String) {
        if (shown !== review || shown.askSearch || approved) return
        val offer = offers[shown.tool.turn] ?: return
        if (!offer.active() || !unlocked() || !view.hasWindowFocus()) { decline(shown); return }
        if (shown.tool.name in setOf("call", "text") && !PhoneActions.validNumber(number)) return
        if (use != use(shown.tool, number)) { decline(shown); return }
        tap = Tap(activity, view, use, number, SystemClock.elapsedRealtime())
        approved = true
        offer.send(shown.tool.result("approved"))
    }

    private fun perform(tool: PhoneTool, tap: Tap, finish: (String) -> Unit) {
        val activity = tap.activity
        val number = tap.number
        if (use(tool, number) != tap.use) { finish("unavailable"); return }
        val ok = when (tap.use) {
            PhoneUse.WEB -> openInBrowser(activity, tool.query)
            PhoneUse.DIRECTIONS -> startSpec(activity, PhoneActions.navigation(tool.query)) == null
            PhoneUse.DIAL, PhoneUse.DRAFT -> startSpec(activity, CommandPlan.fallback(tap.use == PhoneUse.DIAL, number, tool.body)) == null
            PhoneUse.CALL -> effects.placeCall(number) == null
            PhoneUse.TEXT -> {
                effects.sendText(number, tool.body) { finish(if (it == null) "sent" else "unknown") }
                return
            }
        }
        finish(if (ok) tap.use.status else "failed")
    }
}
