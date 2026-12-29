package dev.raticode.mobile.live

import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import dev.raticode.mobile.browser.VideoFullscreenRules
import org.json.JSONObject

/**
 * RT Computer Use from the phone: the phone is its remote, never its hands. `computer.status` says whether Rem is
 * using the computer, in which thread, what the computer's on-screen bar says and what waits for the user's OK there;
 * `computer.control` answers one of those (Allow, Deny or a question's choice), resumes Rem after the user took over the
 * mouse, or stops Rem. The phone can't click, type or see the screen through it. To start or steer, the user turns on
 * Computer in the thread's tools and sends the thread a message, as with any tool. The desktop offers it only while
 * RT Computer Use is on in its Feature Preview (overview `computer_use`).
 */
object ComputerRemote {
    const val STATUS = "computer.status"
    const val CONTROL = "computer.control"
    val READS = setOf(STATUS)
    val ACTIONS = setOf(CONTROL)
    const val NAME = "RT Computer Use"
    const val UPDATE_DESKTOP = "Update Raticode on your computer, and turn on RT Computer Use in its Feature Preview, to answer Rem from here."
    /** How often the phone asks while the app is on screen: an approval waits two minutes on the computer. */
    const val INTERVAL_MS = 3000L
    /** How long an error takes the place of Rem's status on the banner's one line. */
    const val ERROR_LINE_MS = 8000L

    /** Every page of a paired phone has the banner except the Browser, where the web page (or its full-screen video) gets the room. */
    fun showsBanner(paired: Boolean, page: String): Boolean = paired && page != VideoFullscreenRules.BROWSER_PAGE

    /** Main thread. Reserve each tap before the next one can arrive, even before the card redraws. */
    internal class Requests {
        private var answerOrResume by mutableStateOf<String?>(null)
        private var stop by mutableStateOf<String?>(null)
        private var read: String? = null

        val stopping get() = stop != null
        val busy get() = stopping || answerOrResume != null

        fun start(request: String, params: JSONObject): Boolean {
            if (stopping) return false
            if (params.optString("control") == "stop") stop = request
            else if (busy) return false
            else answerOrResume = request
            read = null
            return true
        }

        fun reading(request: String) {
            if (!stopping) read = request
        }

        /** Only a current reply may replace the card or show an error. A refused Stop can be retried. */
        fun finish(request: String, success: Boolean): Boolean {
            when (request) {
                stop -> {
                    stop = null
                    if (success) answerOrResume = null
                }
                answerOrResume -> {
                    answerOrResume = null
                    if (stopping) return false
                }
                read -> Unit
                else -> return false
            }
            read = null
            return true
        }

        fun clear() {
            answerOrResume = null
            stop = null
            read = null
        }
    }

    /** One OK Rem waits for: an app ("app"), a risky action ("action") or a question with [choices] ("question"). */
    data class Approval(val id: String, val kind: String, val app: String, val text: String, val choices: List<String>,
                        /** What needs a tap or click instead of a spoken answer: [ALLOW] for a warning, [ANY] for the first permission choice. */
                        val click: String = "") {
        val question get() = kind == "question"
    }

    /** One instruction in live voice's queue; [running] is the one Rem works on now. */
    data class Instruction(val text: String, val running: Boolean)

    /**
     * What the card shows. The fields after [threadId] come from a desktop that pushes `live.computer` (overview
     * `computer_live`), and also in its `computer.status` answers; an older desktop leaves them at their defaults.
     * [session] names the session the state belongs to, so a late Stop can't end a newer one. [voiceSource] is "phone"
     * while this phone's microphone feeds live voice, "desktop" for the computer's own. [wakeWord] is the computer's
     * wake word, empty while it's off.
     */
    data class View(val supported: Boolean, val reason: String, val active: Boolean, val label: String, val status: String,
                    val paused: Boolean, val steps: Int, val approvals: List<Approval>, val threadId: String?,
                    val session: String = "", val voice: String = "", val voiceStatus: String = "", val voiceSource: String = "",
                    val queue: List<Instruction> = emptyList(), val reply: String = "", val failed: Boolean = false,
                    val canStart: Boolean = false, val wakeWord: String = "",
                    val preview: Boolean = false,
                    /** Goes up with every [reply], so the same words said twice are two replies; 0 from an older desktop. */
                    val replyNumber: Long = 0) {
        /** This phone's microphone feeds live voice now. */
        val phoneListening get() = voiceSource == PHONE
        /** Live voice is muted: the computer drops what it hears until "unmute" or the wake word. */
        val muted get() = voiceStatus == MUTED
    }

    const val PHONE = "phone"
    const val ALLOW = "allow"
    const val ANY = "any"
    private const val MUTED = "Muted"
    val VOICES = setOf("", "starting", "listening", "waiting-for-silence")
    val SOURCES = setOf("", "desktop", PHONE)

    private val APPROVAL_ID = Regex("a\\d{1,9}")
    private val KINDS = setOf("app", "action", "question")

    fun parse(json: JSONObject): View {
        val list = json.optJSONArray("approvals")
        val approvals = (0 until minOf(list?.length() ?: 0, 8)).mapNotNull { list?.optJSONObject(it) }.mapNotNull { item ->
            val id = item.optString("id").takeIf { APPROVAL_ID.matches(it) } ?: return@mapNotNull null
            val kind = item.optString("kind").takeIf { it in KINDS } ?: return@mapNotNull null
            val choices = item.optJSONArray("choices")?.let { array ->
                (0 until minOf(array.length(), 4)).map { array.optString(it).trim().take(40) }.filter { it.isNotEmpty() }
            }.orEmpty()
            Approval(id, kind, item.optString("app").take(60), item.optString("text").take(300),
                if (kind == "question") choices.ifEmpty { listOf("Continue", "Stop") } else emptyList(),
                item.optString("click").takeIf { it == ALLOW || it == ANY }.orEmpty())
        }
        return View(json.optBoolean("supported", true), json.optString("reason").take(300), json.optBoolean("active"),
            json.optString("label").take(60).ifBlank { "Rem" }, json.optString("status").take(200), json.optBoolean("paused"),
            json.optInt("steps").coerceAtLeast(0), approvals, json.optString("thread_id").take(128).takeIf(::canonicalThread),
            session = json.optString("session").take(128), voice = json.optString("voice").takeIf { it in VOICES }.orEmpty(),
            voiceStatus = json.optString("voice_status").take(60), voiceSource = json.optString("voice_source").takeIf { it in SOURCES }.orEmpty(),
            queue = json.optJSONArray("queue")?.let { array ->
                (0 until minOf(array.length(), 32)).mapNotNull { array.optJSONObject(it) }.mapNotNull { item ->
                    item.optString("text").trim().take(300).takeIf { it.isNotEmpty() }?.let { Instruction(it, item.optBoolean("running")) }
                }
            }.orEmpty(),
            reply = json.optString("reply").take(2000), failed = json.optBoolean("failed"), canStart = json.optBoolean("can_start"),
            wakeWord = json.optString("wake_word").trim().take(40),
            preview = json.optBoolean("preview"), replyNumber = json.optLong("reply_number").coerceAtLeast(0))
    }

    private fun canonicalThread(id: String) = id.isNotBlank() && id.all { it.isLetterOrDigit() || it == '-' || it == '_' }

    /** Allow or Deny for an app or action, or a question's choice, for [approval]. */
    fun answer(approval: Approval, value: String): JSONObject =
        JSONObject().put("control", "answer").put("approval_id", approval.id).put("value", value.take(40))

    fun resume(): JSONObject = JSONObject().put("control", "resume")

    fun stop(): JSONObject = JSONObject().put("control", "stop")

    /** Controls only a desktop with `computer_live` takes, sent as `live.control`: this phone's microphone and the queue. */
    fun voiceStart(): JSONObject = JSONObject().put("control", "voice_start")
    /** Live voice from a phrase that starts with the wake word this phone heard, for a desktop with `computer_wake`. */
    fun voiceWake(): JSONObject = voiceStart().put("wake", true)
    fun voiceStop(): JSONObject = JSONObject().put("control", "voice_stop")
    fun clearQueue(): JSONObject = JSONObject().put("control", "clear_queue")
    /** What `computer.control` takes from any desktop; the rest go only as `live.control`. */
    val REMOTE_CONTROLS = setOf("answer", "resume", "stop")
}
