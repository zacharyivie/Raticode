package dev.raticode.mobile.live

import android.app.Application
import dev.raticode.mobile.data.OpenedFiles
import android.os.Build
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import androidx.compose.runtime.*
import kotlinx.coroutines.ensureActive
import dev.raticode.mobile.protocol.*
import dev.raticode.mobile.protocol.v2.MobileCapabilities
import org.json.JSONArray
import org.json.JSONObject
import java.util.concurrent.LinkedBlockingQueue

internal const val DESKTOP_OFF = "To use Rem and desktop settings from this phone, open Paired devices on your computer and turn on Use Raticode from this phone."
internal const val FILE_LINKS_OFF = "To get files from links, open Paired devices on your computer and turn on Use Raticode from this phone."
internal const val FILE_LINKS_OLD = "Update Raticode on your computer to get files from links on this phone."

/** Single worker owns journal and socket; UI never handles session state or private keys. */
@androidx.annotation.RequiresApi(29)
class LiveClient(app: Application,
    private val connectFactory: (DeviceStore, JSONObject, DeviceInvitation?, DeviceEndpoint, (java.net.Socket) -> Unit, (String) -> Unit) -> DeviceConnection =
        { store, state, invitation, target, bind, status -> DeviceConnection(store, state, invitation, bind, status, target = target) }
) : AndroidViewModel(app) {
    internal val phoneTools = PhoneTools(app, viewModelScope)
    private val store = DeviceStore(app)
    /** How much of this phone Raticode's files may fill, and what fills it. */
    val storage = PhoneStorage(app, store.streamCache, store::storedBytes)
    private val transfers = FileTransfers(store) { storage.limit }
    private val imports = dev.raticode.mobile.data.DocumentImport(app.contentResolver)
    private val exportOccupied = java.util.concurrent.atomic.AtomicBoolean()
    /** The files the journal knows: this phone's uploads, and downloads through file events. */
    private var storedFiles by mutableStateOf<List<LiveFile>>(emptyList())
    /** Every file this phone can show. One read through a file stream stands in for its stored entry. */
    val files by derivedStateOf { if (streamed.files.isEmpty()) storedFiles else storedFiles.filter { it.id !in streamed.files } + streamed.files.values }
    /** [streamed] files are read from the desktop as needed ([StreamedFiles]); the phone holds no whole copy. */
    data class LiveFile(val id: String, val thread: String, val name: String, val state: String, val direction: String, val bytes: Long, val size: Long,
                        val streamed: Boolean = false)
    private val main = android.os.Handler(android.os.Looper.getMainLooper())
    /** Where file streams connect: set with each session, so they use the route that just worked. */
    @Volatile private var streamRoute: StreamRoute? = null
    private val streamed = StreamedFiles(FileStreams { streamRoute }, store.streamCache, main)
    /** Whether files of any size open straight from the desktop, with thumbnails that need no download. */
    val fileStreams get() = streamed.on
    /** Whether [id] is read from the desktop as needed instead of from a copy on this phone. */
    fun streams(id: String) = streamed.holds(id)
    /** How much of each file being saved or opened elsewhere has arrived. */
    val copying get() = streamed.copying
    private val offersChecked = HashSet<String>()
    private val commands = LinkedBlockingQueue<() -> Unit>(256)
    private val pendingDrafts = java.util.concurrent.ConcurrentHashMap<String, String>()
    var sending by mutableStateOf(false); private set
    private val sendOccupied = java.util.concurrent.atomic.AtomicBoolean()
    private val queuedImports = java.util.concurrent.ConcurrentHashMap.newKeySet<dev.raticode.mobile.data.DocumentImport.Prepared>()
    private val importOccupied = java.util.concurrent.atomic.AtomicBoolean()
    @Volatile private var stopped = false
    @Volatile private var connection: DeviceConnection? = null
    private var saved = JSONObject()
    // Requests queued while a received event is applied wait until its journal copy is saved.
    private val commits = CommitGate()
    @Volatile private var reconnect = false
    @Volatile private var activeCandidate: DeviceConnection? = null
    private var locked = false
    private var nextConnect = 0L
    private var failures = 0
    private var nextSync = 0L
    var remReady by mutableStateOf<Boolean?>(null); private set
    var route by mutableStateOf(""); private set
    /** The desktop gave its hardware address and this phone is on its Wi-Fi subnet. */
    var wakeAvailable by mutableStateOf(false); private set
    var wakeBusy by mutableStateOf(false); private set
    var wakeNotice by mutableStateOf<String?>(null); private set
    /** The last connection attempt found nothing answering at the desktop's address, so it may be asleep. */
    var cantConnect by mutableStateOf(false); private set
    @Volatile private var wakeTarget: WakeOnLan.Target? = null
    private val wakeSending = java.util.concurrent.atomic.AtomicBoolean()
    var lanAvailable by mutableStateOf(false); private set
    var lanHost by mutableStateOf(""); private set
    var lanPort by mutableStateOf(""); private set
    /** Opt-in Tailscale route. The chosen address is kept until the user changes it. */
    var tailscaleEnabled by mutableStateOf(false); private set
    var tailscaleHost by mutableStateOf(""); private set
    var tailscalePort by mutableStateOf(""); private set
    /** True when the address came from the user rather than an authenticated desktop report. */
    var tailscaleChosen by mutableStateOf(false); private set
    var loaded by mutableStateOf(false); private set
    var backgroundEnabled by mutableStateOf(false)
    var status by mutableStateOf("Disconnected"); private set
    var requestError by mutableStateOf<String?>(null); private set
    fun dismissRequestError() { requestError = null }
    /** The desktop locked this phone after a suspicious request ([PhoneLock]); only the computer unlocks it. */
    var lockedByDesktop by mutableStateOf(false); private set
    var pendingPair by mutableStateOf(false); private set
    var paired by mutableStateOf(false); private set
    var connected by mutableStateOf(false); private set
    var creationTemplates by mutableStateOf<List<Pair<String, String>>>(emptyList()); private set
    data class ThreadContext(val provider: String, val model: String, val revision: Long, val project: String?, val effort: String = "", val group: String = "active", val running: Boolean = false, val updatedAt: String = "", val permission: String = "", val canManage: Boolean = false, val deletePending: Boolean = false,
                             val unread: Boolean = false, val readAt: String = "")
    var threadContexts by mutableStateOf<Map<String, ThreadContext>>(emptyMap()); private set
    data class SearchResult(val thread: String, val title: String, val snippet: String, val message: String?)
    var searchResults by mutableStateOf<List<SearchResult>>(emptyList()); private set
    var searching by mutableStateOf(false); private set
    var searchHasMore by mutableStateOf(false); private set
    var searchError by mutableStateOf(""); private set
    private var searchQuery = ""
    var permissionModes by mutableStateOf<Map<String, List<String>>>(emptyMap()); private set
    var defaultPermissions by mutableStateOf<Map<String, String>>(emptyMap()); private set
    var efforts by mutableStateOf<Map<String, Map<String, List<String>>>>(emptyMap()); private set
    var providers by mutableStateOf<Map<String, List<String>>>(emptyMap()); private set
    var projects by mutableStateOf<Map<String, String>>(emptyMap()); private set
    var historyBefore by mutableStateOf<Map<String, Long>>(emptyMap()); private set
    data class Resource(val id: String, val name: String, val kind: String, val enabled: Boolean)
    var threadResources by mutableStateOf<Map<String, List<Resource>>>(emptyMap()); private set
    var remoteControl by mutableStateOf(false); private set
    @Volatile private var remoteAllowed = false
    /** [options] replace Approve and Reject when set; [reply] is "none", "optional" or "required".
     *  [next] says what each answer runs next; empty from a desktop that doesn't send it. */
    data class Approval(val id: String, val digest: String, val source: String, val title: String, val summary: String,
                        val requestedAt: String, val instructionRequired: Boolean,
                        val options: List<String> = emptyList(), val reply: String = "none",
                        val next: List<ApprovalNext> = emptyList())
    var approvals by mutableStateOf<List<Approval>>(emptyList()); private set
    var approvalsLoaded by mutableStateOf(false); private set
    private val seenApprovals = mutableSetOf<String>()
    var desktopControl by mutableStateOf(false); private set
    @Volatile private var desktopAllowed = false
    /** What this session's desktop overview said it takes; [DesktopFeatures.NONE] until it arrives. */
    @Volatile private var features = DesktopFeatures.NONE
    /** Whether this session's overview has answered, so an off field in [features] means the desktop lacks it. */
    @Volatile private var featuresKnown = false
    /** The desktop's refusal of this session's overview read, which held taps show instead of waiting on. */
    @Volatile private var featuresFailed: String? = null
    /** Taps that need a desktop feature, made before this session's overview answered; see [waitForFeatures]. */
    private val featureWaiting = java.util.concurrent.ConcurrentLinkedQueue<(String?) -> Unit>()
    /**
     * Whether read and unread changes made here reach the desktop. Older desktops reject those
     * actions and drop the connection, so the phone sends them only after the desktop's overview
     * reports `thread_read`, which needs "Use Raticode from this phone". Without it, reading and
     * archiving still update this phone's own read marks.
     */
    var threadReadSync by mutableStateOf(false); private set
    /**
     * Whether the desktop takes Delete permanently, which also removes the thread's conversation
     * archive copy. Older desktops reject the action, so the phone offers it only after the
     * desktop's overview reports `thread_purge`.
     */
    var threadPurgeSync by mutableStateOf(false); private set
    /**
     * Whether the desktop takes Edit on your latest message and Fork thread from here. Older desktops reject
     * `thread.edit` and `thread.fork`, so the phone shows both only after the overview reports `thread_edit_fork`.
     */
    var threadEditFork by mutableStateOf(false); private set
    /** What the status line says when a fork this phone asked for arrives, by its request. */
    private val forkNotes = java.util.concurrent.ConcurrentHashMap<String, String>()
    /** The thread picker's Account menus and the open thread's choices; null until the desktop answers. */
    var threadAccounts by mutableStateOf<ThreadAccounts.View?>(null); private set
    var threadAccountsSync by mutableStateOf(false); private set
    /** The desktop takes `provider.account.sign_in`: Codex and Grok accounts sign in from this phone with a link and a code. */
    var accountSignInSync by mutableStateOf(false); private set
    /** Sign-ins this phone started, by [ThreadAccounts.signInId], with the desktop's latest state (link, code, result). */
    var accountSignIns by mutableStateOf<Map<String, ThreadAccounts.SignIn>>(emptyMap()); private set
    private val signInIds = java.util.concurrent.ConcurrentHashMap.newKeySet<String>()
    private var nextSignInPoll = 0L
    internal var remPictureDrafts by mutableStateOf(emptyList<RemPictureDraft>()); private set
    /** Latest desktop results by screen key. Those in [SavedViews.KEYS] are also kept on this phone for the next start. */
    var desktopViews by mutableStateOf<Map<String, Any>>(emptyMap()); private set
    /** Screens showing the copy kept from an earlier session ([SavedViews]) until this session's answer, with when it came. */
    var savedViewAt by mutableStateOf<Map<String, Long>>(emptyMap()); private set
    // The kept answers' text, written to their own file on [viewWriter] a few seconds after a change.
    private val savedBodies = java.util.concurrent.ConcurrentHashMap<String, SavedViews.Entry>()
    private val viewsDirty = java.util.concurrent.atomic.AtomicBoolean()
    private val viewWriter = java.util.concurrent.Executors.newSingleThreadScheduledExecutor { Thread(it, "device-views").apply { isDaemon = true } }
    /** Rem chat messages sent from this phone that wait in its outbox for the desktop's answer, oldest first. */
    var remQueued by mutableStateOf<List<RemSend.Queued>>(emptyList()); private set
    /** Rem chat search: the words, and what the desktop (or this phone, offline) found for them. */
    var remSearch by mutableStateOf(RemSearchState()); private set
    /** Rem chat messages from before the newest ones rem.home sends, paged back from the desktop, oldest first. */
    var remEarlier by mutableStateOf<List<RemMessage>>(emptyList()); private set
    /** How many messages are still before [remEarlier]; null until a page arrives. */
    var remEarlierCount by mutableStateOf<Int?>(null); private set
    /** Board tickets named in [remEarlier], so its ticket keys show as pills too. */
    var remEarlierTickets by mutableStateOf<Map<String, RemTicket>>(emptyMap()); private set
    /** The roots and replies of the groups [remEarlier]'s pages touch that came with them, from outside the pages. */
    var remEarlierExtras by mutableStateOf<List<RemMessage>>(emptyList()); private set
    // A report can be newer than the chat kept while settings were open. Wait for the first rem.home answer.
    var remHomeRefreshing by mutableStateOf(false); private set
    var remHistoryBusy by mutableStateOf(false); private set
    var remHistoryError by mutableStateOf(""); private set
    /** A message the chat should scroll to now that it is loaded, with a count so asking again counts. */
    var remJump by mutableStateOf<Pair<String, Int>?>(null); private set
    @Volatile private var searchRequest: String? = null
    @Volatile private var searchBefore: Long? = null
    @Volatile private var historyRequest: String? = null
    // Only the main thread chooses the target and checks each incoming page for it.
    private var historyTarget: String? = null
    private var historyHops = 0
    var desktopErrors by mutableStateOf<Map<String, String>>(emptyMap()); private set
    /** Request ID of the last successful memory edit. A list refresh doesn't confirm a save. */
    var lastMemoryEdit by mutableStateOf(""); private set
    /** Only the reply to the submitted Rem edit can retire its draft. */
    var lastRemEdit by mutableStateOf(""); private set
    /** Screens with a desktop action that has not answered yet. */
    var desktopBusy by mutableStateOf<Set<String>>(emptySet()); private set
    /** Board changes shown on the tap and saved one at a time, oldest first; the first may be on its way. Main thread. */
    var kanbanChanges by mutableStateOf<List<KanbanChange>>(emptyList()); private set
    /** What the last refused board change was and why, kept until dismissed. */
    var kanbanRefused by mutableStateOf<String?>(null); private set
    // The changes and the request of the one on its way. Main thread.
    private val kanbanQueue = KanbanChangeQueue()
    private var kanbanSendingRequest: String? = null
    @Volatile private var desktopScreen: Pair<String, JSONObject>? = null
    @Volatile private var desktopFast = false
    private var nextDesktop = 0L
    private val desktopRequests = java.util.concurrent.ConcurrentHashMap<String, Pair<String, Boolean>>()
    private val desktopParts = DesktopParts()
    private val pictureReplay = RemPictureReplay()
    private var nextPictureCheck = 0L
    /** When the phone last told the desktop you were typing or dictating to Rem; shared by the box and voice mode. */
    private val typing = RemTyping { android.os.SystemClock.elapsedRealtime() }
    /** Digest of each screen's latest view; the desktop answers "unchanged" when it still matches. */
    private val desktopDigests = java.util.concurrent.ConcurrentHashMap<String, String>()
    /** Web images in messages. The desktop fetches them over the encrypted link; the phone never contacts their sites. */
    var images by mutableStateOf<Map<String, ChatImage>>(emptyMap()); private set
    /** Whether this desktop fetches message images for the phone. */
    var mediaProxy by mutableStateOf(false); private set
    private var mediaChecked = false
    private val imageQueue = java.util.concurrent.ConcurrentLinkedQueue<String>()
    private val imageRequested = java.util.Collections.synchronizedSet(LinkedHashSet<String>())
    /** Previews of pictures and videos stored on this phone, by file ID; memory only. */
    private var storedPreviews by mutableStateOf<Map<String, MediaPreview>>(emptyMap())
    /** Previews by file ID: the ones made on this phone, and the desktop's thumbnails of streamed files. */
    val mediaPreviews by derivedStateOf { storedPreviews + streamed.previews }
    private val mediaRequested = java.util.Collections.synchronizedSet(LinkedHashSet<String>())
    private val mediaDownloads = java.util.Collections.synchronizedSet(HashSet<String>())
    private val mediaWorker = java.util.concurrent.Executors.newSingleThreadExecutor { Thread(it, "device-media-preview").apply { isDaemon = true } }
    /** The Rem chat's file channel on this desktop, or null when the desktop has none. */
    @Volatile private var remFiles: String? = null
    /** A file link the user tapped: waiting for the desktop, then the file it offered. */
    data class LinkFetch(val key: String, val name: String, val fileId: String? = null, val error: String? = null)
    var linkFetch by mutableStateOf<LinkFetch?>(null); private set
    /** Downloads holding linked files, by link key ([ChatLinks.KEY] and the link as written), once the desktop offered them. */
    private var storedLinks by mutableStateOf<Map<String, String>>(emptyMap())
    val linkCopies by derivedStateOf { storedLinks + streamed.links }
    /** Link keys the desktop refused to send when fetched without a tap; their tiles open the usual sheet, which says why. */
    var linkRefusals by mutableStateOf<Set<String>>(emptySet()); private set
    /** Whether this desktop sends the file behind a tapped file link. */
    var fileLinks by mutableStateOf(false); private set
    /** Whether this desktop offers any Rem chat attachment on request (`rem.attachment`). */
    var attachmentFiles by mutableStateOf(false); private set
    /** Downloads holding Rem chat attachments fetched from the desktop, by attachment ID. */
    private var storedAttachments by mutableStateOf<Map<String, String>>(emptyMap())
    val attachmentCopies by derivedStateOf { storedAttachments + streamed.attachments }
    /** Attachment fetches asked for or refused this session, by attachment ID. */
    var attachmentFetches by mutableStateOf<Map<String, RemAttachments.Fetch>>(emptyMap()); private set
    // Pictures and videos fetched once without a tap this session, so an evicted copy isn't fetched again and again.
    private val attachmentAuto = java.util.Collections.synchronizedSet(HashSet<String>())
    /** Attachments asked for without a tap while the computer couldn't be reached; asked for again once it can. */
    private val attachmentsOffline = HashSet<String>()
    // Fetches asked for before this connection's overview said the desktop takes them; sent once it does.
    private val attachmentWaiting = java.util.concurrent.ConcurrentHashMap<String, Pair<String, RemFile>>()
    /**
     * Whether this desktop sends result cards, progress and source previews. Older desktops reject the
     * `media.preview` read and close the session, so the phone asks only after the desktop reports this.
     */
    var richResults by mutableStateOf(false); private set
    /** Voice tidying is on in desktop Settings: dictated words stay hidden until [tidyVoice] answers. */
    var voiceTidy by mutableStateOf(false); private set
    /** Dictations waiting for the desktop's tidied words, with the words as heard to fall back on. */
    private val tidyWaiters = java.util.concurrent.ConcurrentHashMap<String, Pair<String, kotlinx.coroutines.CompletableDeferred<TidyResult>>>()
    /** Source cards for Rem's results, fetched by the desktop; the phone never contacts the sites. */
    var previews by mutableStateOf<Map<String, ChatPreview>>(emptyMap()); private set
    private val previewQueue = java.util.concurrent.ConcurrentLinkedQueue<String>()
    private val previewRequested = java.util.Collections.synchronizedSet(LinkedHashSet<String>())
    /** Whether this desktop accepts Retry review from the phone (`rem.run.retry_review`). */
    var reviewRetry by mutableStateOf(false); private set
    /** The desktop takes `rem.run.pause` and `rem.run.resume` (RunPause). */
    var runPause by mutableStateOf(false); private set
    /**
     * Rem's reply as it is written, read as small `rem.draft` deltas while Rem replies (a desktop with `draft_deltas`).
     * Deltas are reads, not pushed events, so no fragment is stored in either side's durable outbox or journal.
     */
    var remDraft by mutableStateOf(""); private set
    @Volatile private var homeReplying = false
    private var replyDraft = RemRich.Draft()
    private var nextDraft = 0L
    /** A Rem message the desktop refused, kept so it can be sent again or edited instead of lost. */
    data class RemUnsent(val message: RemSend.Queued, val detail: String, val replyTo: RemReference?, val edit: RemRich.Edit?)
    var remUnsent by mutableStateOf(emptyMap<String, RemUnsent>()); private set
    /** A Rem message sent while its files were uploading; it goes once they have all arrived. Kept in the journal. */
    data class RemHeld(val text: String, val fileIds: List<String>, val replyTo: RemReference? = null, val edit: RemRich.Edit? = null)
    var remHeld by mutableStateOf<RemHeld?>(null); private set
    /** Your unread messages sent to the desktop with Take back, by request, until it answers. */
    private val remTakeBacks = java.util.concurrent.ConcurrentHashMap<String, RemMessage>()
    /** Your message the desktop took back before Rem read it; the chat puts it back in the message box, then calls [restoredTakenBack]. */
    var remTakenBack by mutableStateOf<RemMessage?>(null); private set
    /**
     * Read now tapped and the desktop hasn't answered ([readRemNow]): until then the chat and the voice panel show Rem
     * reading ([RemRich.readingNow]), even when a read from before the tap still has Rem waiting. [readNowRequest] is the
     * request's ID once it is queued, and [remHomeSent] the chat as the desktop last sent it, which a refusal puts back.
     */
    var remReadingNow by mutableStateOf(false); private set
    @Volatile private var readNowRequest: String? = null
    private var remHomeSent: RemHome? = null
    /** The original uploads, quote and edit for each message awaiting a desktop result. */
    private val remSends = java.util.concurrent.ConcurrentHashMap<String, RemHeld>()
    /** Whether this desktop sends Rem's chat alerts: null until its overview arrives. */
    var remAlerts by mutableStateOf<Boolean?>(null); private set
    /** Whether this desktop can send alerts about work this phone didn't start: null until its overview arrives. */
    var remAlertFilter by mutableStateOf<Boolean?>(null); private set
    /** Whether this desktop sends workflow messages: null until its overview arrives. */
    var remAlertWorkflow by mutableStateOf<Boolean?>(null); private set
    private var nextNotices = 0L
    private var nextComputer = 0L
    /** The phone-started runs the last read of Rem's tasks found running. Used only on the sync thread. */
    private var progressRuns = emptyList<TaskProgress.Run>()
    /** When a read last confirmed [progressRuns]; 0 when there's nothing to confirm. */
    private var progressFresh = 0L
    private var nextProgress = 0L
    /** The just-turned-on alert switches the read now out is the first to carry. */
    private var noticeSettling = emptyList<String>()
    /** Whether a connection report this session said if the desktop lets this phone use Rem. */
    @Volatile private var desktopKnown = false
    /** Replies typed into Rem's alert that the desktop hasn't answered yet. */
    private val alertReplies = java.util.concurrent.ConcurrentHashMap.newKeySet<String>()
    /** While a reply from Rem's alert is out, the link stays up until then even with the app closed; 0 when none. */
    @Volatile private var replyUntil = 0L
    /** Whether this desktop shows workflows to the phone: null until its overview arrives this session. */
    var workflows by mutableStateOf<Boolean?>(null); private set
    /** The desktop answers `workflows.runs`; null until its overview says. */
    var workflowRuns by mutableStateOf<Boolean?>(null); private set
    /** The desktop lists triggers and lets the phone turn them on and off and pause them all; null until its overview says. */
    var workflowTriggers by mutableStateOf<Boolean?>(null); private set
    /** The desktop shows each trigger's approval and takes workflows.trigger.changes and .approve; null until it says. */
    var workflowTriggerApproval by mutableStateOf<Boolean?>(null); private set
    /** The desktop answers `workflows.failure` for Ask Rem about this failure; null until its overview says. */
    var workflowFailures by mutableStateOf<Boolean?>(null); private set
    /** The desktop takes Try another model on a workflow's tests; null until its overview says. */
    var workflowTests by mutableStateOf<Boolean?>(null); private set
    /** The Ask Rem about this failure read in progress or just answered; the Workflows page takes it up. */
    var runFailure by mutableStateOf<RunFailureRead?>(null); private set
    /** Whether this desktop shows its projects' Git status to the phone: null until its overview arrives this session. */
    var sourceControl by mutableStateOf<Boolean?>(null); private set
    /** Whether this desktop answers history, commit and diff reads; null until its overview arrives this session. */
    var sourceControlHistory by mutableStateOf<Boolean?>(null); private set
    /** Whether this desktop lets the phone browse its projects' files: null until its overview arrives this session. */
    var fileExplorer by mutableStateOf<Boolean?>(null); private set
    @Volatile private var explorerKnown = false
    /** A file opened in the file explorer: waiting for the desktop, then the download it offered, or why it can't. */
    var explorerFetch by mutableStateOf<FileExplorer.Fetch?>(null); private set
    @Volatile private var awaitingExplorer: String? = null
    // An open asked for before this connection's overview said the desktop takes it; sent once it does.
    @Volatile private var explorerWaiting: FileExplorer.Fetch? = null
    /** The desktop's answer to the latest workflow run, stop or resume, by workflow ID. */
    var workflowNotice by mutableStateOf<Pair<String, String>?>(null); private set
    /** Whether this desktop shares its application log with the phone: null until its overview arrives this session. */
    var developerLogSupported by mutableStateOf<Boolean?>(null); private set
    /** The desktop shows its browser tabs to the phone's browser and opens pages sent to it; null until it says. */
    var desktopBrowser by mutableStateOf<Boolean?>(null); private set
    /** The desktop shares its Posts dashboard (posts.list, posts.decide); null until it says. */
    var desktopPosts by mutableStateOf<Boolean?>(null); private set
    /** RT Computer Use is on and the desktop answers its remote (computer.status, computer.control); null until it says. */
    var desktopComputerUse by mutableStateOf<Boolean?>(null); private set
    /** The desktop pushes RT Computer Use's state and takes live voice from this phone (overview `computer_live`). */
    var desktopComputerLive by mutableStateOf(false); private set
    internal val computerRequests = ComputerRemote.Requests()
    /** The banner's line shows RT Computer Use's error only while it's new; then the line goes back to what Rem is doing. */
    var computerErrorNew by mutableStateOf(false); private set
    private val computerErrorSeen = Runnable { computerErrorNew = false }
    /** Live records waiting for the sync thread: they skip the journal and go out on its next pass. */
    private val liveOut = LinkedBlockingQueue<JSONObject>(64)
    /** The `live.watch` last sent and the connection it went on; a new connection sends it again. */
    @Volatile private var watchSent: Pair<DeviceConnection, Pair<Boolean, Boolean>>? = null
    @Volatile private var previewShown = false
    /** The newest still of the computer's screen while the card shows it ([showComputerPreview]). */
    var computerPreview by mutableStateOf<android.graphics.Bitmap?>(null); private set
    /** What this phone's microphone does for RT Computer Use. Main thread. */
    var computerMic by mutableStateOf(ComputerMicMode.OFF); private set
    @Volatile private var micActive = false
    private var micRecorder: ComputerMicRecorder? = null
    @Volatile private var micStream: ComputerLive.MicStream? = null
    private var micSourceWatch: ComputerLive.VoiceSourceWatch? = null
    private var latestComputer: ComputerRemote.View? = null
    private val liveCallbacks = HashMap<String, (Boolean, String) -> Unit>()
    /** This phone listens for the computer's wake word whenever live voice isn't using its microphone. Main thread. */
    var computerWakeOn by mutableStateOf(false); private set
    /** The computer's wake word as it last said it; empty when it's off there or never told. */
    var computerWakeWord by mutableStateOf(WakePrefs.word(app)); private set
    /** Read RT Computer Use's updates aloud while this phone listens or talks. */
    var computerReadUpdates by mutableStateOf(WakePrefs.readUpdates(app)); private set
    var computerHeadsetMic by mutableStateOf(WakePrefs.headsetMic(app)); private set
    /** A phone call or another app has the microphone. */
    var computerMicSilenced by mutableStateOf(false); private set
    /** What hears the wake word; tests replace it. */
    internal var wakeSpotterFor: (String) -> WakeSpotter = { SherpaWakeSpotter(app, it) }
    internal var stopSpotterFor: () -> WakeSpotter = { SherpaWakeSpotter(app, mapOf(WakeSpotter.STOP to "stop")) }
    @Volatile private var wakeEar: WakeEar? = null
    /** Live voice is muted: the wake word and "unmute" are heard here instead of sending the sound. */
    @Volatile private var micMuted = false
    private var muteAfter = 0L
    /** Failed starts of the microphone since it last gave sound. */
    @Volatile private var micRetries = 0
    private val computerUpdates = UpdateReader()
    private val computerAudio by lazy { ComputerAudio(app) }
    private var stopWatchingHeadsets: (() -> Unit)? = null
    private var nextMicCheck = 0L
    /** Whether the desktop lists its computers; null until its overview answers. */
    var desktopComputers by mutableStateOf<Boolean?>(null); private set
    /** Whether the desktop says where Rem runs; null until its overview answers. */
    var desktopComputerPlacement by mutableStateOf<Boolean?>(null); private set
    /** Whether the desktop takes Run there (`computers.run_there`), from its overview. */
    var desktopRunThere by mutableStateOf(false); private set
    /** The desktop has several Rems and their settings page ([Rems.READ]). */
    var desktopRems by mutableStateOf(false); private set
    /** Whether the desktop takes Edit on a task's page and Done when with a new task ([RemTaskForm]), from its overview. */
    var desktopRemTaskEdit by mutableStateOf(false); private set
    /** Whether this desktop has the global board and Rem's self-work: null until its overview arrives this session. */
    var kanban by mutableStateOf<Boolean?>(null); private set
    /** Whether this desktop lists the board's people and takes their project changes: null until its overview arrives this session. */
    var kanbanParticipants by mutableStateOf<Boolean?>(null); private set
    /** Whether this desktop keeps each ticket's history and takes comments: null until its overview arrives this session. */
    var kanbanComments by mutableStateOf<Boolean?>(null); private set
    @Volatile private var kanbanKnown = false
    /** Board and self-work actions tapped before this session's overview said whether the desktop takes them. */
    private val kanbanWaiting = java.util.concurrent.ConcurrentLinkedQueue<Pair<String, JSONObject>>()
    /** When Rem's chat next asks about self-work's report, so the phone can say what happened while you were away. */
    private var nextSelfWork = 0L
    /** The desktop's log as this phone holds it, oldest first, with where the next read starts. Memory only. */
    var developerLog by mutableStateOf<List<LogEntry>>(emptyList()); private set
    var developerLogInfo by mutableStateOf<LogPage?>(null); private set
    /** True after entries went missing between two reads, such as after a long time offline. */
    var developerLogSkipped by mutableStateOf(false); private set
    @Volatile private var logLevels: Set<String> = DeveloperLog.DEFAULT_LEVELS
    private var logCursor: JSONObject? = null
    private var logHeld: List<LogEntry> = emptyList()
    @Volatile private var logRequest: String? = null
    /** This phone's own connection events, kept in memory for the Developer log. */
    private val phoneLog = PhoneLog()
    private val saveTimes = SaveTimes()
    var phoneLogEntries by mutableStateOf<List<LogEntry>>(emptyList()); private set
    // The link sheet still open, so only its file downloads, and files already sent per link.
    @Volatile private var awaitingLink: String? = null
    private val linkFiles = java.util.concurrent.ConcurrentHashMap<String, String>()
    // Linked pictures fetched without a tap this session, so their thumbnails show and they open as one set.
    private val linkAuto = java.util.Collections.synchronizedSet(HashSet<String>())
    private val linkDownloads = java.util.concurrent.ConcurrentHashMap.newKeySet<String>()
    private var nextApprovals = 0L
    // What approvals are asked for: 2 adds what each answer runs next, 1 option buttons only, 0 neither.
    // An older desktop refuses a flag it doesn't know; after one does, ask one step plainer.
    private var approvalAsk = 2
    private val choiceRequests = mutableMapOf<String, Int>()
    private var nextHistory = 0L
    private var activeThread: String? = null
    // The open chat on screen; only it is marked read on this phone.
    private var viewingThread: String? = null
    private var nextCatalog = 0L
    var creatingThread by mutableStateOf(false); private set
    var createdThread by mutableStateOf<String?>(null); private set
    fun consumeCreatedThread() { createdThread = null }
    var threads by mutableStateOf<List<Pair<String, String>>>(emptyList()); private set
    var messages by mutableStateOf<List<LiveMessage>>(emptyList()); private set
    var preview by mutableStateOf<DeviceInvitation?>(null); private set
    var drafts by mutableStateOf<Map<String, String>>(emptyMap()); private set
    var fleet by mutableStateOf(""); private set
    data class Attachment(val id: String, val name: String, val size: Long)
    data class LiveMessage(val id: String, val thread: String, val text: String, val state: String, val detail: String = "",
        val sourceId: String = id, val offset: Long = 0, val kind: String = "", val groupId: String = "",
        val trace: Map<String, String> = emptyMap(), val attachments: List<Attachment> = emptyList(),
        val running: Boolean = false, val durationMs: Long? = null, val completedAt: String = "", val truncated: Boolean = false,
        val startedAt: Long? = null,
        /** It came in a page of the desktop's history, so [sourceId] names the desktop's own message. */
        val shared: Boolean = false)
    private fun publishStatus(value: String, level: String = "info") {
        phoneLog.add(level, value)
        val entries = phoneLog.snapshot()
        main.post { status = value; phoneLogEntries = entries }
    }
    /** Adds to this phone's own log without changing the status line. */
    private fun notePhone(level: String, value: String) {
        phoneLog.add(level, value)
        val entries = phoneLog.snapshot()
        main.post { phoneLogEntries = entries }
    }
    // Device sockets bind to Wi-Fi, or to Tailscale when the user turns it on. Reconnect promptly
    // when either returns. A new Wi-Fi network tries the direct local route first again.
    @Volatile private var preferTailscale = false
    private val wifi = WifiRoute(app, onLinks = { enqueue { publishWake() } }, onBoundLost = { enqueue { routeLost(DevicePath.WIFI) } }) { enqueue { preferTailscale = false; if (reconnect && connection == null) { nextConnect = 0; failures = 0 } } }
    private val tailscale = TailscaleRoute(app, onBoundLost = { enqueue { routeLost(DevicePath.TAILSCALE) } }) { enqueue {
        if (reconnect && connection == null && DeviceRoutes.tailscaleEnabled(saved)) { nextConnect = 0; failures = 0 }
    } }
    init {
        Thread({
            // A notification left by a process that died has nobody to update it; the first read brings it back if the task still runs.
            TaskNotification.clear(getApplication())
            store.onSave = { bytes, millis -> saveTimes.note(bytes, millis, android.os.SystemClock.elapsedRealtime())?.let { notePhone("warn", it) } }
            try { saved = store.load(); store.save(saved); publish(); restoreViews() }
            catch (failure: Exception) { publishStatus(loadFailureGuidance(failure), "error"); locked = true }
            main.post { loaded = true }
            OpenedFiles.cleanup(getApplication<Application>().cacheDir)
            streamed.prune()
            dev.raticode.mobile.data.CameraCaptures.cleanup(getApplication<Application>().cacheDir)
            dev.raticode.mobile.data.HandoffFiles.cleanup(getApplication<Application>().cacheDir)
            if (!locked) try { recoverImports(); transfers.cleanup(saved) }
            catch (_: Exception) { publishStatus("Some removed files could not be cleaned up. Free device storage and retry removal.") }
            while (!stopped) {
                try {
                    // Every command queued so far runs this pass; a tap never waits behind another read.
                    repeat(commands.size) { commands.poll()?.invoke() }
                    sendLive()
                    flushDrafts()
                    if (reconnect && connection == null && System.currentTimeMillis() >= nextConnect) connectNow(null)
                    connection?.poll()?.let(::receive)
                    connection?.takeIf { it.stalled() }?.let { throw ConnectionFailure(stalledGuidance(it.route), unreached = true) }
                    if (connection != null) {
                        val now = android.os.SystemClock.elapsedRealtime()
                        if (now >= nextSync) requestSync()
                        pollLive(now)
                    }
                    endAlertReply()
                    expireProgress()
                    checkComputerMic()
                    if (connection == null) Thread.sleep(100)
                } catch (_: InterruptedException) { break }
                catch (failure: LiveStorageLimit) {
                    connection?.close(); connection = null; reconnect = false
                    main.post { connected = false }
                    publishStatus(failure.message ?: "Protected storage is full. Clear completed history or remove finished files, then reconnect.", "error")
                }
                catch (failure: Exception) {
                    val signedIn = connection != null
                    connection?.close(); connection = null
                    // Only a desktop that never answered can be asleep. One that took the connection is awake, so
                    // offering to wake it sends a packet it ignores and a reconnect that ends the same way.
                    val unreached = (failure as? ConnectionFailure)?.unreached == true
                    main.post { connected = false; cantConnect = unreached }
                    failures = minOf(failures + 1, 8)
                    // Local reconnects are cheap; regaining Wi-Fi also retries immediately.
                    nextConnect = System.currentTimeMillis() + minOf(30000L, 2000L shl failures) + (0..1000).random()
                    activeCandidate = null
                    publish()
                    val reason = (failure as? ConnectionFailure)?.guidance
                        ?: if (signedIn && !reachesSyncLoop(failure)) PHONE_FAILURE_GUIDANCE
                        else if (DeviceRoutes.tailscaleEnabled(saved)) "Connection interrupted. Check that Raticode is running on your desktop and that this phone is on its Wi-Fi or connected to Tailscale."
                        else "Connection interrupted. Check that Raticode is running on your desktop and both devices use the same Wi-Fi."
                    val recovery = if (reconnect) " Retrying after a delay. Queued messages remain on this phone."
                        else " Retry the connection or scan a fresh invitation."
                    notePhone("warn", "${if (signedIn) "Connection to desktop ended after signing in" else "Connection attempt ended"}: ${failure.javaClass.simpleName}")
                    publishStatus(reason + recovery, "warn")
                }
            }
            transfers.release()
        }, "device-sync").apply { isDaemon = true; start() }
    }
    /** The network under the open session went away: reconnect now instead of waiting for errors. */
    private fun routeLost(path: DevicePath) {
        val current = connection ?: return
        if (current.route != path.label) return
        current.close(); connection = null
        main.post { connected = false }
        if (reconnect) { nextConnect = 0; failures = 0 }
        publish()
        publishStatus("${path.label} changed. Reconnecting to desktop; queued messages stay on this phone.")
    }
    private fun enqueue(action: () -> Unit): Boolean {
        if (stopped || !commands.offer {
            try { action() }
            catch (failure: LiveStorageLimit) { publishStatus(failure.message ?: "Protected storage is full.") }
            // A failure on this phone is not a network problem: say so and keep the connection.
            // Network and disk I/O failures still reach the sync loop, which reconnects.
            catch (failure: Exception) { if (reachesSyncLoop(failure)) throw failure; publishStatus(commandFailureGuidance(failure), "warn") }
        }) {
            publishStatus("Device commands are busy. Your draft is kept. Wait a moment and try again.")
            return false
        }
        connection?.wake()
        return true
    }
    private fun recoverImports() {
        val next = JournalJson.copy(saved)
        if (transfers.recoverImports(next)) { store.save(next); saved = next }
    }
    private var draftSaveError: String? = null
    private fun flushDrafts(): Boolean {
        if (pendingDrafts.isEmpty()) return true
        if (locked) return false
        val changes = pendingDrafts.toMap()
        val next = JournalJson.copy(saved)
        val drafts = next.optJSONObject("drafts") ?: JSONObject()
        changes.forEach { (thread, text) -> drafts.put(thread, text) }
        next.put("drafts", drafts)
        try { store.save(next) }
        catch (error: Exception) {
            val message = (error as? LiveStorageLimit)?.message ?: "Draft could not be saved. Keep this screen open, free device storage and try again."
            if (draftSaveError != message) publishStatus(message)
            draftSaveError = message
            return false
        }
        saved = next; draftSaveError = null
        changes.forEach { (thread, text) -> pendingDrafts.remove(thread, text) }
        publish()
        return true
    }
    fun inform(value: String) { publishStatus(value) }
    fun preview(value: String) {
        preview = null
        try { preview = DeviceInvitation.parse(value.trim()); status = "Review the desktop identity before pairing." }
        catch (error: InvitationException) { status = error.problem.guidance }
        catch (_: Exception) { status = "This is not a valid Raticode desktop invitation. Scan the QR in desktop Device settings or paste its complete invitation link." }
    }
    fun clearPreview() { preview = null }
    fun pair() {
        val invite = preview ?: return
        preview = null
        enqueue {
            check(!saved.has("peer"))
            if (saved.optJSONObject("pending_peer")?.optString("responder_spki_sha256") != invite.pin) {
                // Addresses entered for another desktop do not carry over; the Tailscale switch does.
                val next = JournalJson.copy(saved).apply { remove("lan_override"); optJSONObject("tailscale")?.remove("endpoint") }
                store.save(next); saved = next
            }
            connectNow(invite)
        }
    }
    fun connect() { enqueue { reconnect = true; nextConnect = 0; failures = 0 } }
    /**
     * One tap, one packet. This runs apart from the sync thread, which may be waiting on a
     * connection attempt to the sleeping desktop. Nothing confirms a wake, so the notice only
     * says the signal went out, and the usual reconnect is what finds the desktop.
     */
    fun wakeComputer() {
        val target = wakeTarget ?: return
        if (!wakeSending.compareAndSet(false, true)) return
        wakeBusy = true
        kotlin.concurrent.thread(name = "wake-computer", isDaemon = true) {
            val sent = runCatching { wifi.broadcast(target.desktop, WakeOnLan.packet(target.mac)) }.getOrDefault(false)
            main.post { wakeNotice = if (sent) WakeOnLan.SENT else WakeOnLan.NOT_SENT }
            if (sent) connect()
            main.postDelayed({ wakeNotice = null; wakeBusy = false; wakeSending.set(false) }, WakeOnLan.PAUSE_MILLIS)
        }
    }
    private fun publishWake() {
        val target = WakeOnLan.target(saved)
        wakeTarget = target
        val available = target != null && wifi.sharesSubnetWith(target.desktop)
        main.post { wakeAvailable = available }
    }
    @Volatile private var onScreen = false
    @Volatile private var remChatShown = false
    /** Rem's chat tab is the screen showing in the app. Voice mode opened over it closes once a message is queued. */
    val remChatOnScreen: Boolean get() = userSees && remChatShown
    /** The app is on screen and not hidden behind App lock, so the user can see what it shows. The connection stays either way. */
    private val userSees: Boolean get() = onScreen && !dev.raticode.mobile.applock.AppLockRuntime.locked(getApplication())
    fun showingRemChat(shown: Boolean) { remChatShown = shown }
    fun foreground() { enqueue { onScreen = true; markViewed(); if (remShown()) RemNotifications.clear(getApplication()); if (saved.has("peer")) { reconnect = true; nextConnect = 0; nextSync = 0 } } }
    fun background() {
        enqueue { onScreen = false; saveTimes.summary(android.os.SystemClock.elapsedRealtime())?.let { notePhone("info", it) } }
        runCatching { viewWriter.execute(::flushViews) }
        if (!backgroundEnabled && !voiceActive && !shareActive && !micActive && replyUntil == 0L) {
            if (phoneTools.picking) disconnectAfterPicker() else disconnect()
        }
    }
    // The picker can temporarily cover either voice mode or the app. Its review expires in 55 seconds.
    private fun disconnectAfterPicker() {
        main.postDelayed({ enqueue(::leaveIfUnused) }, 60_000)
    }
    /** Sync thread: disconnects unless the app is on screen or something in the background still needs the link. */
    private fun leaveIfUnused() {
        if (onScreen || backgroundEnabled || voiceActive || shareActive || micActive || replyUntil != 0L) return
        if (phoneTools.picking) return disconnectAfterPicker()
        reconnect = false; connection?.close(); connection = null; main.post { connected = false }
        publishStatus("Disconnected. Pairing is retained.")
    }
    @Volatile private var voiceActive = false
    /**
     * Voice mode is open, possibly with the app closed. Connects like the app coming to the screen and reads Rem's
     * chat about once a second until [voiceStop]. It doesn't mark any thread read.
     */
    fun voiceStart() { voiceActive = true; enqueue { if (saved.has("peer")) { reconnect = true; nextConnect = 0; nextSync = 0; nextDesktop = 0 } } }
    /** Voice mode closed. Disconnects unless the app is on screen or background sync is on. */
    fun voiceStop() {
        voiceActive = false
        enqueue {
            leaveIfUnused()
        }
    }
    @Volatile private var shareActive = false
    /**
     * The Share with Rem screen is open over another app. Like voice mode, it connects and reads Rem's chat without
     * marking any thread read, so the screen can tell when the desktop has accepted what you sent.
     */
    fun shareStart() { shareActive = true; enqueue { if (saved.has("peer")) { reconnect = true; nextConnect = 0; nextSync = 0; nextDesktop = 0 } } }
    /** The share screen left. Anything already queued stays in the encrypted outbox and goes out on the next connection. */
    fun shareStop() {
        shareActive = false
        enqueue {
            leaveIfUnused()
        }
    }
    /** The chat currently on screen, or null on any other page. */
    fun viewThread(thread: String?) { enqueue { viewingThread = thread; markViewed() } }
    private fun markViewed() {
        val next = JournalJson.copy(saved)
        val viewed = viewingThread?.takeIf { userSees }
        val before = readMark(next, viewed)
        if (ThreadActivity.markRead(next, viewed)) { store.save(next); saved = next; publish(); sendViewedRead(viewed, before) }
    }
    private fun readMark(state: JSONObject, thread: String?) = thread?.let { state.optJSONObject("read_marks")?.optString(it) }.orEmpty()
    /** Opening an unread thread here marks it read on the desktop too, when the desktop accepts that. */
    private fun sendViewedRead(thread: String?, before: String) {
        if (thread == null || !features.threadRead) return
        val mark = readMark(saved, thread)
        if (mark.isEmpty() || mark == before) return
        val list = saved.optJSONArray("threads") ?: JSONArray()
        val entry = (0 until list.length()).map { list.getJSONObject(it) }.firstOrNull { it.optString("thread_id") == thread } ?: return
        if (!entry.optBoolean("can_manage") || entry.optBoolean("delete_pending")) return
        try { queue("thread.manage", thread, JSONObject().put("action", "read").put("expected_revision", entry.optLong("revision", 1))) }
        catch (_: LiveStorageLimit) { /* The phone's own mark stays; the desktop catches up on the next open. */ }
    }
    fun useLanAddress(host: String, port: String) {
        val endpoint = try {
            JSONObject().put("host", host.trim()).put("port", port.trim().toInt()).also(DeviceInvitation::validateLanEndpoint)
        } catch (_: Exception) {
            publishStatus("Enter a private IP address and a port from 1 to 65535, as shown in desktop Paired devices.")
            return
        }
        enqueue {
            check(saved.has("peer") || saved.has("pending_peer"))
            val next = JournalJson.copy(saved).put("lan_override", endpoint)
            store.save(next); saved = next; publish()
            // Reconnect to the address the user just entered, even if another one works.
            connection?.close(); connection = null; main.post { connected = false }
            reconnect = true; nextConnect = 0; failures = 0
        }
    }
    /** Turns the opt-in Tailscale route on or off. Turning it off drops a Tailscale session at once. */
    fun setTailscale(enabled: Boolean) { enqueue {
        if (locked) return@enqueue
        val settings = JSONObject((saved.optJSONObject("tailscale") ?: JSONObject()).toString()).put("enabled", enabled)
        val next = JournalJson.copy(saved).put("tailscale", settings)
        // Same save: a queued request for the Tailscale address must not outlive the switch.
        val dropped = !enabled && DeviceRoutes.dropTailnetRequests(next)
        store.save(next); saved = next; publish()
        if (!enabled && connection?.route == DevicePath.TAILSCALE.label) {
            connection?.close(); connection = null; main.post { connected = false }
            publishStatus("Tailscale is off. Raticode connects only over Wi-Fi.")
        }
        preferTailscale = false
        if (dropped && connection != null) requestSync()
        if (saved.has("peer") || saved.has("pending_peer")) { reconnect = true; nextConnect = 0; failures = 0 }
    } }
    /** Saves the desktop's Tailscale address. It is never replaced by a desktop Wi-Fi report. */
    fun useTailscaleAddress(host: String, port: String) {
        val endpoint = try {
            DeviceInvitation.validateTailnetEndpoint(JSONObject().put("host", host.trim()).put("port", port.trim().toInt()))
        } catch (_: Exception) {
            publishStatus("Enter the desktop's Tailscale IP address (100.64.0.0/10 or fd7a:115c:a1e0::/48) and a port from 1 to 65535.")
            return
        }
        enqueue {
            if (locked) return@enqueue
            val settings = JSONObject((saved.optJSONObject("tailscale") ?: JSONObject()).toString())
                .put("enabled", true).put("endpoint", endpoint.json())
            val next = JournalJson.copy(saved).put("tailscale", settings)
            store.save(next); saved = next; publish()
            // Use the new address now unless a direct Wi-Fi session is already working.
            if (connection?.route != DevicePath.WIFI.label) { connection?.close(); connection = null; main.post { connected = false } }
            if (saved.has("peer") || saved.has("pending_peer")) { reconnect = true; nextConnect = 0; failures = 0 }
        }
    }
    fun clearTailscaleAddress() { enqueue {
        if (locked) return@enqueue
        val settings = saved.optJSONObject("tailscale") ?: return@enqueue
        val next = JournalJson.copy(saved).put("tailscale", JSONObject(settings.toString()).apply { remove("endpoint") })
        store.save(next); saved = next; publish()
    } }
    private fun lanEndpoint(): JSONObject? = saved.optJSONObject("lan_override") ?:
        (saved.optJSONObject("peer") ?: saved.optJSONObject("pending_peer"))?.optJSONObject("lan_endpoint")
    private fun requestSync(offset: Long = 0) {
        nextSync = android.os.SystemClock.elapsedRealtime() + 5000
        val pending = saved.optJSONArray("outbox") ?: JSONArray()
        if ((0 until pending.length()).any { JSONObject(pending.getString(it)).optString("type") == "sync.request" }) return
        queue("sync.request", null, DeviceRoutes.requestFields(saved, JSONObject().put("after_sequence", saved.opt("cursor") ?: JSONObject.NULL)
            .put("limit", 100).put("include_connection", true).put("include_thread_details", true).put("include_activity", true).put("threads_offset", offset)))
        if (offset == 0L) {
            if (android.os.SystemClock.elapsedRealtime() >= nextCatalog || saved.optJSONObject("catalog")?.optJSONArray("providers")?.length() == 0) {
                nextCatalog = android.os.SystemClock.elapsedRealtime() + 60000
                queue("catalog.request", null, JSONObject())
            }
            activeThread?.let { requestHistory(it, null) }
        }
    }
    fun disconnect() {
        reconnect = false; activeCandidate?.close(); connection?.close()
        enqueue { reconnect = false; connection?.close(); connection = null; main.post { connected = false; cantConnect = false }; publishStatus("Disconnected. Pairing is retained.") }
    }
    fun reset() { phoneCopyRequests.clear(); phoneCopies = emptySet(); imports.cancel(); importOccupied.set(false); reconnect = false; activeCandidate?.close(); connection?.close(); enqueue {
        reconnect = false; connection?.close(); connection = null; pendingDrafts.clear(); transfers.release(); streamRoute = null
        // The kept screens are the old desktop's; store.reset deletes their file.
        savedBodies.clear(); viewsDirty.set(false); desktopAllowed = false
        remSends.clear()
        main.post { clearConversationPages(); desktopViews = emptyMap(); savedViewAt = emptyMap(); desktopControl = false; computerRequests.clear(); remUnsent = emptyMap() }
        main.post { if (micActive) stopComputerListening(); computerWakeWord = ""; WakePrefs.clear(getApplication()); computerReadUpdates = false; computerHeadsetMic = true }
        store.reset(); saved = store.load(); store.save(saved); locked = false
        OpenedFiles.cleanup(getApplication<Application>().cacheDir, keepMillis = 0); OpenedFiles.handedOut.clear()
        dev.raticode.mobile.data.CameraCaptures.cleanup(getApplication<Application>().cacheDir, keepMillis = 0)
        featureWaiting.clear(); linkFiles.clear(); linkAuto.clear(); linkDownloads.clear(); awaitingLink = null; awaitingExplorer = null; explorerWaiting = null; mediaRequested.clear(); mediaDownloads.clear(); attachmentAuto.clear(); attachmentWaiting.clear()
        main.post { attachmentFetches = emptyMap() }
        alertReplies.clear(); RemNotifications.clearAll(getApplication())
        // Run a workflow's remembered inputs and direct-share shortcuts name the old desktop's workflows.
        dev.raticode.mobile.share.WorkflowShareStore.clear(getApplication()); main.post { dev.raticode.mobile.share.WorkflowShareInbox.clear() }
        progressRuns = emptyList(); progressFresh = 0; TaskNotification.clear(getApplication())
        publish(); main.post { connected = false; cantConnect = false; linkFetch = null; storedLinks = emptyMap(); linkRefusals = emptySet(); storedPreviews = emptyMap(); offersChecked.clear(); streamed.forget() }; publishStatus("Local pairing deleted. Also revoke this phone on desktop.")
    } }
    private fun connectNow(invite: DeviceInvitation?) {
        check(!stopped && !locked)
        check(Build.VERSION.SDK_INT >= 29) { "Android 10 required for TLS 1.3" }
        // The outbox is resent below; never resend a Tailscale address request with the switch off.
        if (!DeviceRoutes.tailscaleEnabled(saved)) {
            val next = JournalJson.copy(saved)
            if (DeviceRoutes.dropTailnetRequests(next)) { store.save(next); saved = next }
        }
        // This desktop may be older than the last one; ask what it supports before polling workflows again.
        features = DesktopFeatures.NONE; featuresKnown = false; featuresFailed = null
        explorerKnown = false; logRequest = null; kanbanKnown = false; nextSelfWork = 0
        // A new connection may reach an updated desktop: ask for approvals with options and next steps again.
        approvalAsk = 2
        JournalJson.copy(saved).let { next ->
            // An open still waiting for its answer is asked again once the desktop says it takes it.
            val explorerDropped = FileExplorer.dropQueued(next)
            if (explorerDropped) explorerFetch?.takeIf { it.fileId == null && it.error == null && it.key == awaitingExplorer }?.let { explorerWaiting = it }
            if (explorerDropped or Workflows.dropQueuedReads(next) or dropQueuedNoticeReads(next) or SourceControl.dropQueuedReads(next) or RemAttachments.dropQueued(next)
                or DesktopBrowser.dropQueuedReads(next) or Outbox.dropRemoved(next) or Outbox.dropSyncRequests(next)
                or dropQueuedReads(next, setOf(DeveloperLog.OP, Rems.READ) + Kanban.READS)) {
                store.save(next); saved = next
            }
        }
        main.post { attachmentFetches = attachmentFetches.filterValues { it != RemAttachments.Fetch.Asking } }
        fun attempt(original: DeviceInvitation?, target: DeviceEndpoint): DeviceConnection {
            publishStatus("Connecting to desktop over ${target.path.label}")
            val bind: (java.net.Socket) -> Unit = when (target.path) {
                DevicePath.WIFI -> wifi::bind
                DevicePath.TAILSCALE -> { socket -> tailscale.bind(socket, target.host) }
            }
            var current: DeviceConnection? = null
            try {
                current = connectFactory(store, saved, original, target, bind, ::publishStatus)
                activeCandidate = current
                publish()
                current.establish()
                val peer = saved.getJSONObject("peer")
                streamRoute = StreamRoute(target, bind, store.identity(saved), peer.getString("responder_spki_sha256").chunked(2).map { it.toInt(16).toByte() }.toByteArray(),
                    saved.getString("device_id"), peer.getString("responder_id"))
                return current
            } catch (failure: Exception) {
                current?.close(); activeCandidate = null
                if (failure is ConnectionFailure || failure is LiveStorageLimit) throw failure
                throw ConnectionFailure(connectionGuidance(
                    if (current == null) ConnectionStage.CONNECTING else ConnectionStage.AUTHENTICATION, failure, target.path))
            }
        }
        // Try each permitted route in order. Every route uses the same pinned TLS and pairing,
        // so moving on after a failure never weakens authentication.
        fun attemptRoutes(original: DeviceInvitation?): DeviceConnection {
            val peer = original?.json ?: saved.optJSONObject("peer") ?: saved.optJSONObject("pending_peer")
            var last: Exception? = null
            for (target in DeviceRoutes.plan(saved, peer, wifi.available, preferTailscale)) {
                if (stopped) break
                try {
                    return attempt(original, target).also { preferTailscale = target.path == DevicePath.TAILSCALE }
                } catch (failure: LiveStorageLimit) { throw failure }
                catch (failure: Exception) { last = failure }
            }
            throw last ?: ConnectionFailure(NO_ADDRESS_GUIDANCE)
        }
        val candidate = try { attemptRoutes(invite) }
        catch (failure: Exception) {
            // A pending identity may not have reached desktop yet. Retry the exact
            // original QR bytes while it is unexpired; a new QR is needed afterwards.
            val routeUp = wifi.available || (DeviceRoutes.tailscaleEnabled(saved) && tailscale.available)
            val pending = if (invite == null && !saved.has("peer") && !stopped && routeUp && failure !is LiveStorageLimit)
                runCatching { DeviceInvitation.parse("raticode://pair?v=2&data=" + saved.getString("pending_invitation")) }.getOrNull()
                else null
            if (pending == null) throw failure
            attemptRoutes(pending)
        }
        check(!stopped)
        activeCandidate = null
        connection = candidate; reconnect = true; failures = 0; mediaChecked = false
        // The computer may have changed versions. Get a full Rems view before allowing custom pictures again.
        desktopDigests.remove(Rems.READ)
        nextPictureCheck = 0
        desktopRequests.forEach { (id, entry) ->
            if (entry.first == Rems.READ && !entry.second) { desktopParts.drop(id); desktopRequests.remove(id) }
        }
        main.post {
            val rems = desktopViews[Rems.READ] as? RemsSettings
            if (rems?.supportsPictureParts == true) desktopViews = desktopViews + (Rems.READ to rems.copy(supportsPictureParts = false))
            streamed.connected()
            attachmentAuto.removeAll(attachmentsOffline); attachmentsOffline.clear()
            connected = true; cantConnect = false; route = candidate.route; workflows = null; workflowRuns = null; workflowTriggers = null; workflowTriggerApproval = null; workflowFailures = null; workflowTests = null; runFailure = null; sourceControl = null; sourceControlHistory = null; fileExplorer = null
            developerLogSupported = null; desktopBrowser = null; desktopPosts = null; desktopComputerUse = null; desktopComputerLive = false; kanban = null; kanbanParticipants = null; kanbanComments = null }
        notePhone("info", "Connected to desktop over ${candidate.route}")
        publish()
        pictureReplay.reconnect(saved.optJSONArray("outbox") ?: JSONArray(), candidate::send)
        requestSync()
        pumpUpload()
    }
    private fun queue(type: String, thread: String?, payload: JSONObject, onCommitted: () -> Unit = {}, requestId: String? = null) {
        check(!locked && !stopped)
        commits.afterCommit { commitQueued(type, thread, payload, onCommitted, requestId) }
    }
    private fun commitQueued(type: String, thread: String?, payload: JSONObject, onCommitted: () -> Unit, requestId: String? = null) {
        val (next, event) = LiveJournal.prepare(saved, type, thread, payload, requestId)
        transfers.expire(next)
        store.save(next); saved = next; publish()
        main.post(onCommitted)
        transfers.cleanup(saved)
        connection?.send(event)
    }
    fun draft(thread: String, text: String) {
        // Keystrokes are coalesced independently of the bounded command queue.
        if (!stopped) pendingDrafts[thread] = text.take(4000)
    }
    fun send(thread: String, text: String, attachment: String? = null, onCommitted: () -> Unit = {}) =
        sendAttachments(thread, text, listOfNotNull(attachment), onCommitted)
    fun sendAttachments(thread: String, text: String, fileIds: List<String>, onCommitted: () -> Unit = {}) {
        if ((text.isBlank() && fileIds.isEmpty()) || fileIds.size > 8 || text.length > 4000 || !sendOccupied.compareAndSet(false, true)) return
        sending = true
        // Preserve even programmatically submitted text before checking outbox/history capacity.
        pendingDrafts.putIfAbsent(thread, text)
        if (!enqueue {
            try {
                if (!flushDrafts()) return@enqueue
                check(threads.any { it.first == thread })
                val attachments = JSONArray()
                for (attachment in fileIds.distinct()) {
                    val file = saved.getJSONObject("files").getJSONObject(attachment)
                    check(file.getString("thread") == thread && file.getString("direction") == "upload" && file.getString("state") == "available")
                    attachments.put(attachment)
                }
                queue("chat.submit", thread, JSONObject().put("text", text).put("attachment_ids", attachments), onCommitted)
            } finally { sendOccupied.set(false); main.post { sending = false } }
        }) { sendOccupied.set(false); sending = false }
    }
    fun stopRequest(thread: String, request: String) { enqueue {
        val (next, event) = LiveJournal.prepare(saved, "request.cancel", thread, JSONObject().put("reason", "Stopped from phone"), request)
        store.save(next); saved = next; publish(); connection?.send(event)
    } }
    fun clearHistory(thread: String) { enqueue {
        val next = LiveJournal.clearHistory(saved, thread)
        store.save(next); saved = next; publish()
        publishStatus("Completed history cleared on this phone. Pending requests and replay protection are retained.")
    } }
    /** Reads what Raticode keeps on this phone, after [change] when there is one, away from the main thread. */
    private fun withStorage(onReady: (PhoneStorage.Use) -> Unit, change: () -> Unit = {}) = streamed.aside {
        change()
        val use = storage.use()
        main.post { onReady(use) }
    }
    fun readStorage(onReady: (PhoneStorage.Use) -> Unit) = withStorage(onReady)
    fun limitStorage(bytes: Long, onReady: (PhoneStorage.Use) -> Unit) = withStorage(onReady) { storage.limit(bytes) }
    fun removePreviews(onReady: (PhoneStorage.Use) -> Unit) = withStorage(onReady, storage::removePreviews)
    fun removeOpened(onReady: (PhoneStorage.Use) -> Unit) = withStorage(onReady, storage::removeOpened)
    /** Removes what is kept of the streamed files [keys], and the whole [files] no queued request needs. */
    fun removeStored(keys: List<String>, files: List<String>, onReady: (PhoneStorage.Use) -> Unit) {
        if (files.isEmpty()) return withStorage(onReady) { storage.remove(keys) }
        enqueue {
            val next = JournalJson.copy(saved)
            val (needed, free) = files.partition { LiveJournal.referencesFile(next, it) }
            free.forEach { transfers.remove(next, it) }
            store.save(next); saved = next; publish(); transfers.cleanup(saved)
            if (needed.isNotEmpty()) publishStatus("Kept ${needed.size} files that a message still waiting to be sent needs.")
            withStorage(onReady) { storage.remove(keys) }
        }
    }
    fun removeFile(id: String) { if (streamed.holds(id)) streamed.removeCopy(id) else enqueue {
        val next = JournalJson.copy(saved)
        transfers.remove(next, id)
        store.save(next); saved = next; publish(); transfers.cleanup(saved)
        publishStatus("File removed from this phone. Exported copies and desktop files are unchanged.")
    } }
    /**
     * Attach a file to Rem's chat. It uploads on the desktop's Rem chat file channel. [name] replaces the provider's
     * display name; [onFailed] gets a reason that is safe to show when the file wasn't queued.
     */
    fun importRemFile(uri: android.net.Uri, name: String? = null, onFailed: (String) -> Unit = {}, onImported: (String) -> Unit = {}) {
        val thread = remFiles
        if (thread == null || !desktopAllowed) {
            publishStatus("Update Raticode on your computer to attach files in Rem's chat."); main.post { onFailed("Update Raticode on your computer to send files to Rem.") }; return
        }
        importFile(thread, uri, name, onFailed, onImported)
    }
    fun importFile(thread: String, uri: android.net.Uri, name: String? = null, onFailed: (String) -> Unit = {}, onImported: (String) -> Unit = {}) {
        val failed = { reason: String -> publishStatus(reason); main.post { onFailed(reason) } }
        if (!importOccupied.compareAndSet(false, true)) { failed("A file import is still busy"); return }
        if (!imports.start(uri, name = name) { result ->
            val prepared = result.getOrNull()
            if (prepared == null) {
                importOccupied.set(false)
                failed((result.exceptionOrNull() as? dev.raticode.mobile.data.DocumentImport.Problem)?.message ?: "File import failed or timed out")
            }
            else if (stopped) { prepared.close(); importOccupied.set(false) }
            else {
                queuedImports.add(prepared)
                if (stopped && queuedImports.remove(prepared)) { prepared.close(); importOccupied.set(false); return@start }
                if (!commands.offer {
                if (!queuedImports.remove(prepared)) return@offer
                var importedId: String? = null
                try {
                    val granted = saved.optJSONArray("threads") ?: JSONArray()
                    if (thread != remFiles && (0 until granted.length()).none { granted.getJSONObject(it).getString("thread_id") == thread }) {
                        failed("Thread access changed. Refresh the shared thread list before importing a file.")
                        return@offer
                    }
                    recoverImports()
                    val id = java.util.UUID.randomUUID().toString()
                    val reservation = JournalJson.copy(saved)
                    transfers.reserveImport(reservation, id)
                    store.save(reservation); saved = reservation; importedId = id
                    val next = JournalJson.copy(saved)
                    transfers.expire(next)
                    val offer = transfers.offer(next, thread, prepared.name, prepared.bytes, id)
                    transfers.finishImport(next, id)
                    val (queued, event) = LiveJournal.prepare(next, "file.offer", thread, offer)
                    store.save(queued); saved = queued; publish(); transfers.cleanup(saved)
                    main.post { onImported(id) }
                    connection?.send(event)
                } catch (failure: LiveStorageLimit) { failed(failure.message ?: "File storage is full.") }
                finally {
                    try { if (importedId != null) recoverImports() }
                    finally { prepared.close(); importOccupied.set(false) }
                }
            }) { queuedImports.remove(prepared); prepared.close(); importOccupied.set(false); failed("Device command queue is full") }
            }
        }) { importOccupied.set(false); failed("A file provider is still busy") }
    }
    fun requestFile(id: String) { enqueue {
        val file = saved.getJSONObject("files").getJSONObject(id)
        queue("file.request", file.getString("thread"), JSONObject().put("file_id", id))
    } }
    /**
     * Cancels a transfer. An upload stops on this phone at once, in the same save that queues the desktop's
     * `file.cancel`, so no more of it is sent and later uploads don't wait behind it.
     */
    fun cancelFile(id: String) { enqueue {
        val file = saved.optJSONObject("files")?.optJSONObject(id) ?: return@enqueue
        if (file.getString("direction") == "upload" && file.getString("state") !in setOf("offered", "receiving")) return@enqueue
        val next = JournalJson.copy(saved)
        UploadQueue.cancel(next, id)
        val (queued, event) = LiveJournal.prepare(next, "file.cancel", file.getString("thread"), JSONObject().put("file_id", id))
        val advanced = advance(queued)
        store.save(advanced.state); saved = advanced.state; publish(); transfers.cleanup(saved)
        connection?.send(event); advanced.finish()
    } }
    fun exportFile(id: String, uri: android.net.Uri) { if (streamed.holds(id)) exportStream(id, uri) else enqueue {
        if (!exportOccupied.compareAndSet(false, true)) { publishStatus("An export provider is still busy"); return@enqueue }
        val bytes = try { transfers.read(saved, id) } catch (error: Exception) { exportOccupied.set(false); throw error }
        Thread({
            try {
                getApplication<Application>().contentResolver.openOutputStream(uri, "wt")!!.use { it.write(bytes) }
                publishStatus("File exported to your chosen destination")
            } catch (_: Exception) { publishStatus("File export failed") }
            finally { bytes.fill(0); exportOccupied.set(false) }
        }, "device-file-export").apply { isDaemon = true; start() }
    } }
    private fun exportStream(id: String, uri: android.net.Uri) {
        if (!exportOccupied.compareAndSet(false, true)) return publishStatus("An export provider is still busy")
        Thread({
            try {
                streamed.copy(id) { _, fill -> getApplication<Application>().contentResolver.openOutputStream(uri, "wt")!!.use(fill) }
                publishStatus("File exported to your chosen destination")
            } catch (failure: Exception) { publishStatus((failure as? StreamRefused)?.detail ?: "File export failed") }
            finally { exportOccupied.set(false) }
        }, "device-file-export").apply { isDaemon = true; start() }
    }
    private fun openStream(id: String, onReady: (Result<java.io.File>) -> Unit) {
        if (!exportOccupied.compareAndSet(false, true)) return publishStatus("Another file is still being saved or opened")
        Thread({
            val result = try { runCatching { streamed.copy(id) { name, fill -> OpenedFiles.write(getApplication<Application>().cacheDir, name, fill = fill) } } }
                finally { exportOccupied.set(false) }
            if (result.exceptionOrNull() !is CopyStopped) main.post { onReady(result) }
        }, "device-file-open").apply { isDaemon = true; start() }
    }
    /** Stops getting a whole file for another app. */
    fun stopCopy(id: String) = streamed.stopCopy(id)
    /**
     * Writes an authenticated copy of a downloaded file for another app to open. The copy
     * stays in this app's cache, is shared only through the viewer's read grant and is
     * deleted after [OpenedFiles.KEEP_MILLIS] or on reset.
     */
    fun openFile(id: String, onReady: (Result<java.io.File>) -> Unit) { if (streamed.holds(id)) openStream(id, onReady) else enqueue {
        if (!exportOccupied.compareAndSet(false, true)) { publishStatus("Another file is still being saved or opened"); return@enqueue }
        val prepared = runCatching {
            val name = saved.getJSONObject("files").getJSONObject(id).getString("name")
            name to transfers.read(saved, id)
        }
        val (name, bytes) = prepared.getOrElse { error -> exportOccupied.set(false); main.post { onReady(Result.failure(error)) }; return@enqueue }
        Thread({
            val result = try { runCatching { OpenedFiles.write(getApplication<Application>().cacheDir, name, bytes) } }
                finally { bytes.fill(0); exportOccupied.set(false) }
            main.post { onReady(result) }
        }, "device-file-open").apply { isDaemon = true; start() }
    } }
    private fun pumpUpload() {
        val advanced = advance(JournalJson.copy(saved))
        if (advanced.events.isEmpty() && advanced.after.isEmpty() && JournalJson.text(advanced.state) == JournalJson.text(saved)) return
        store.save(advanced.state); saved = advanced.state; publish(); transfers.cleanup(saved)
        advanced.finish()
    }
    /** A state that changed before its save, with what to do once it is saved. */
    private inner class Advanced(var state: JSONObject) {
        val events = mutableListOf<JSONObject>()
        val after = mutableListOf<() -> Unit>()
        fun finish() { after.forEach { it() }; events.forEach { connection?.send(it) } }
    }
    /**
     * Fills the upload window with the next chunks and sends a held Rem message whose files have all arrived, in
     * [state] before it is saved, so a desktop answer and the chunks it lets through cost one save.
     */
    private fun advance(state: JSONObject): Advanced {
        val advanced = Advanced(state)
        if (connection != null) while (UploadQueue.inFlight(advanced.state) < UploadQueue.WINDOW) {
            val chunk = transfers.nextUpload(advanced.state) ?: break
            val (queued, event) = try { LiveJournal.prepare(advanced.state, "file.chunk", chunk.thread, chunk.payload) }
                catch (_: LiveStorageLimit) { break }
            queued.getJSONObject("files").getJSONObject(chunk.id).put("sent", chunk.end)
            advanced.state = queued; advanced.events += event
        }
        releaseHeld(advanced)
        return advanced
    }
    private fun releaseHeld(advanced: Advanced) {
        val held = advanced.state.optJSONObject(HeldSends.KEY) ?: return
        val ids = HeldSends.ids(held)
        val sent = RemHeld(held.getString("text"), ids, replyTo = held.optJSONObject("reply")?.let(::referenceOf), edit = RemRich.Edit.of(held.optJSONObject("edit")))
        when (val decision = HeldSends.decide(advanced.state, System.currentTimeMillis()/1000)) {
            HeldSends.Check.Send -> {
                // With phone access off on the desktop it waits until it is back on.
                if (!desktopAllowed || connection == null) return
                val params = RemRich.withFiles(JSONObject(held.getJSONObject("params").toString()), ids)
                val request = java.util.UUID.randomUUID().toString()
                val (queued, event) = try {
                    LiveJournal.prepare(advanced.state, "desktop.action", null, JSONObject().put("op", "rem.message").put("params", params), request)
                } catch (_: LiveStorageLimit) { return }
                queued.remove(HeldSends.KEY)
                TaskProgress.note(queued, "rem.message", params, request, System.currentTimeMillis())
                advanced.state = queued; advanced.events += event
                advanced.after += {
                    desktopRequests[request] = DesktopViews.key("rem.message", params) to true
                    remSends[request] = sent
                    main.post { desktopBusy = desktopBusy + "rem.home" }
                }
            }
            is HeldSends.Check.Fail -> {
                advanced.state.remove(HeldSends.KEY)
                // A failed upload never got a desktop request. Give it its own row before the next send.
                val message = RemSend.Queued(java.util.UUID.randomUUID().toString(), sent.text, ids, sent.replyTo?.id, advanced.state.optLong("sequence"))
                advanced.after += { refuseRem(message, HeldSends.failure(decision.name), sent) }
            }
            else -> {}
        }
    }
    /**
     * Takes back a message waiting for its files, so its words, reply and files can return to the message box. The
     * files keep uploading. [onReturned] gets it on the main thread, or isn't called when it has already gone.
     */
    fun editRemHeld(onReturned: (RemHeld) -> Unit) { enqueue {
        val held = saved.optJSONObject(HeldSends.KEY) ?: return@enqueue
        val next = JournalJson.copy(saved).apply { remove(HeldSends.KEY) }
        store.save(next); saved = next; publish()
        val shown = RemHeld(held.getString("text"), HeldSends.ids(held), held.optJSONObject("reply")?.let(::referenceOf),
            RemRich.Edit.of(held.optJSONObject("edit")))
        main.post { onReturned(shown) }
    } }
    private fun referenceJson(reference: RemReference) = JSONObject().put("id", reference.id).put("role", reference.role).put("body", reference.body)
        .put("created_at", reference.createdAt).put("kind", reference.kind).put("title", reference.title).put("files", reference.files)
        .put("unavailable", reference.unavailable)
    private fun referenceOf(json: JSONObject) = RemReference(json.getString("id"), json.optString("role"), json.optString("body"),
        json.optString("created_at"), json.optString("kind"), json.optString("title"), json.optInt("files"), json.optBoolean("unavailable"))
    fun createThread(template: String, title: String = "New thread", project: String? = null,
                     provider: String? = null, model: String? = null, effort: String = "",
                     permission: String? = null, firstMessage: String = "", draftText: String = "", account: String? = null,
                     onCommitted: () -> Unit = {}) {
        if (title.isBlank() || title.length > 160 || firstMessage.length > 4000 || draftText.length > 4000) return
        if (creatingThread) return
        creatingThread = true
        if (!enqueue {
            try {
                val list = saved.optJSONArray("threads") ?: JSONArray()
                val source = (0 until list.length()).map { list.getJSONObject(it) }.firstOrNull {
                    it.getString("thread_id") == template && it.optBoolean("can_create")
                }
                if (source == null) { main.post { requestError = "Connect to desktop and enable thread sync to create a thread." }; return@enqueue }
                val payload = JSONObject().put("title", title.trim()).put("template_thread_id", template)
                for (field in listOf("project_id", "resource_ids", "provider", "model")) payload.put(field, source.get(field))
                if (provider != null && model != null) {
                    payload.put("project_id", project ?: JSONObject.NULL).put("provider", provider).put("model", model).put("effort", effort)
                    if (!permission.isNullOrBlank()) payload.put("permission_mode", permission)
                    // An older desktop would refuse the unknown field, so only ones that say so get it.
                    if (!account.isNullOrBlank() && features.threadAccounts) payload.put("account", account)
                }
                val (next, event) = LiveJournal.prepare(saved, "thread.create", null, payload)
                // Commit the first-message intent with creation. Its authenticated reply atomically
                // replaces this intent with one chat.submit, including after reconnect/restart.
                val creations = next.optJSONObject("creations") ?: JSONObject()
                creations.put(event.getString("request_id"), JSONObject().put("text", firstMessage).put("draft", draftText))
                next.put("creations", creations)
                if (firstMessage.isNotBlank() || draftText.isNotBlank()) {
                    pendingDrafts.remove("new-thread", firstMessage.ifBlank { draftText })
                    (next.optJSONObject("drafts") ?: JSONObject().also { next.put("drafts", it) }).put("new-thread", "")
                }
                store.save(next); saved = next; publish(); main.post(onCommitted)
                connection?.send(event)
            } catch (failure: LiveStorageLimit) {
                main.post { requestError = failure.message ?: "Protected storage is full. Your draft is kept." }
            } finally {
                val pending = (saved.optJSONObject("creations")?.length() ?: 0) > 0
                main.post { creatingThread = pending }
            }
        }) creatingThread = false
    }
    fun manageThread(thread: String, action: String, expectedRevision: Long) { enqueue {
        require(action in ThreadSelection.MANAGE_ACTIONS)
        manageNow(listOf(thread), action, mapOf(thread to expectedRevision))
    } }
    /** One change for several threads, such as a selection or a whole section. */
    fun manageThreads(threads: Collection<String>, action: String) { enqueue {
        require(action in ThreadSelection.MANAGE_ACTIONS)
        manageNow(threads, action, emptyMap())
    } }
    private fun manageNow(threads: Collection<String>, action: String, revisions: Map<String, Long>) {
        val list = saved.optJSONArray("threads") ?: JSONArray()
        val known = (0 until list.length()).map { list.getJSONObject(it) }.associateBy { it.optString("thread_id") }
        val chosen = threads.distinct().filter { known[it]?.let { t -> t.optBoolean("can_manage") && !t.optBoolean("delete_pending") } == true }
        // Reading, unreading and archiving show here at once; archiving marks a thread read.
        if (action in setOf("read", "unread", "archive")) {
            val next = JournalJson.copy(saved)
            if (ThreadActivity.setRead(next, chosen, read = action != "unread")) { store.save(next); saved = next; publish() }
        }
        if (action in setOf("read", "unread") && !features.threadRead) return
        if (action == "delete_permanently" && !features.threadPurge) return
        var sent = 0
        try {
            for (thread in chosen) {
                queue("thread.manage", thread, JSONObject().put("action", action)
                    .put("expected_revision", revisions[thread] ?: known.getValue(thread).optLong("revision", 1)))
                sent++
            }
        } catch (failure: LiveStorageLimit) {
            val left = chosen.size - sent
            main.post { requestError = "$left ${if (left == 1) "thread was" else "threads were"} not changed. ${failure.message}" }
        }
        // The desktop's answer brings unread back sooner than the next scheduled sync.
        if (action == "unread") nextSync = 0
    }
    /**
     * Edit and resend your latest message: the desktop removes it and every later message, then runs [text] with
     * the files in [attachmentIds] in a new provider session. Sent only to a desktop that takes it.
     */
    fun editMessage(thread: String, messageId: String, text: String, attachmentIds: List<String>) {
        if (text.length > 4000 || attachmentIds.size > 8 || (text.isBlank() && attachmentIds.isEmpty())) return
        enqueue {
            if (!features.threadEditFork) return@enqueue
            val list = saved.optJSONArray("threads") ?: JSONArray()
            val source = (0 until list.length()).map { list.getJSONObject(it) }.firstOrNull { it.optString("thread_id") == thread } ?: return@enqueue
            try {
                queue("thread.edit", thread, JSONObject().put("expected_revision", source.optLong("revision", 1)).put("message_id", messageId)
                    .put("text", text).put("attachment_ids", JSONArray(attachmentIds.distinct())))
            } catch (failure: LiveStorageLimit) { main.post { requestError = failure.message } }
        }
    }
    /** A new thread with the history through [messageId]; one from your message ([yours]) sends it to Rem again. */
    fun forkThread(thread: String, messageId: String, yours: Boolean) { enqueue {
        if (!features.threadEditFork) return@enqueue
        val request = java.util.UUID.randomUUID().toString()
        forkNotes[request] = if (yours) "Thread forked. Sending your message to Rem." else "Thread forked. Continue from here."
        try { queue("thread.fork", thread, JSONObject().put("message_id", messageId), requestId = request) }
        catch (failure: LiveStorageLimit) { forkNotes.remove(request); main.post { requestError = failure.message } }
    } }
    fun openThread(thread: String?) { enqueue { activeThread = thread; if (thread != null && connection != null) requestHistory(thread, null) } }
    private fun requestHistory(thread: String, before: Long?) {
        val outbox = saved.optJSONArray("outbox") ?: JSONArray()
        if ((0 until outbox.length()).any { JSONObject(outbox.getString(it)).let { e -> e.optString("type") == "thread.history.request" && e.optString("thread_id") == thread } }) return
        queue("thread.history.request", thread, JSONObject().put("before", before ?: JSONObject.NULL).put("include_presentation", true))
    }
    fun loadEarlier(thread: String) { enqueue { historyBefore[thread]?.takeIf { it > 0 }?.let { requestHistory(thread, it) } } }
    fun updateContext(thread: String, provider: String, model: String, project: String?, effort: String, expectedRevision: Long? = null, permission: String? = null,
                      resources: List<String>? = null, account: String? = null) { enqueue {
        val list = saved.optJSONArray("threads") ?: JSONArray()
        val source = (0 until list.length()).map { list.getJSONObject(it) }.firstOrNull { it.optString("thread_id") == thread } ?: return@enqueue
        val payload = JSONObject().put("expected_revision", expectedRevision ?: source.optLong("revision", 1)).put("provider", provider).put("model", model)
            .put("project_id", project ?: JSONObject.NULL).put("effort", effort).put("resource_ids", source.optJSONArray("resource_ids") ?: JSONArray())
        if (permission != null) payload.put("permission_mode", permission)
        // Only an explicit choice changes resources; the desktop ignores the copied list otherwise.
        if (resources != null) payload.put("resource_ids", JSONArray(resources.distinct().take(32))).put("set_resources", true)
        if (account != null) {
            if (!features.threadAccounts) {
                main.post { if (!waitForFeatures { failure -> if (failure == null) updateContext(thread, provider, model, project, effort, expectedRevision, permission, resources, account) else requestError = failure })
                    requestError = ThreadAccounts.UPDATE_DESKTOP }
                return@enqueue
            }
            payload.put("account", account)
        }
        queue("thread.context.update", thread, payload)
        // The answer's thread snapshot doesn't carry the choice; read the menu again after it.
        if (account != null) queueDesktop("desktop.read", ThreadAccounts.OP, ThreadAccounts.params(thread))
    } }
    /** Rem's thoughts and tools refresh about every second while the open thread runs. */
    private fun pollLive(now: Long) {
        // A waiting sign-in's code and result come from the Account menu read.
        if (now >= nextSignInPoll && accountSignIns.values.any { it.waiting }) {
            nextSignInPoll = now + 3000
            val params = ThreadAccounts.params(threadAccounts?.thread)
            if (features.threadAccounts && desktopAllowed && connection != null && !pendingDesktop(ThreadAccounts.OP, params))
                queueDesktop("desktop.read", ThreadAccounts.OP, params)
        }
        if (now >= nextHistory) {
            nextHistory = now + 1000
            activeThread?.takeIf(::running)?.let { requestHistory(it, null) }
        }
        if (remoteAllowed && now >= nextApprovals && !pendingRead("approval.request")) {
            nextApprovals = now + 15000
            requestApprovals()
        }
        // Asked before the open screen, so a slow screen read doesn't hold up what taps on it may send.
        if (desktopAllowed && !mediaChecked) { mediaChecked = true; queueDesktop("desktop.read", "overview", JSONObject()) }
        // A queued save must get a fresh answer even if the user left Settings or restarted the phone.
        if (pictureReplay.waiting && desktopAllowed && features.rems && now >= nextPictureCheck && !pendingDesktop(Rems.READ, JSONObject())) {
            nextPictureCheck = now + 30000
            queueDesktop("desktop.read", Rems.READ, JSONObject())
        }
        // Voice mode and the share screen wait on Rem's chat whichever screen the app shows.
        val remWaiting = voiceActive || shareActive
        val screen = if (remWaiting) "rem.home" to JSONObject() else desktopScreen
        if (screen != null && desktopAllowed && now >= nextDesktop && !pendingDesktop(screen.first, screen.second)
            && (features.rems || screen.first != Rems.READ)
            && (features.workflows || !Workflows.isWorkflowOp(screen.first)) && (features.workflowRuns || screen.first != Workflows.RUNS) && (features.workflowTriggerApproval || screen.first != Workflows.CHANGES) && (features.workflowTests || screen.first !in Workflows.TEST_READS) && (features.sourceControl || !SourceControl.isOp(screen.first))
            && (features.sourceControlHistory || screen.first !in SourceControl.LATER) && (features.fileExplorer || !FileExplorer.isOp(screen.first))
            && (features.developerLog || screen.first != DeveloperLog.OP)
            && (features.browser || screen.first != DesktopBrowser.TABS) && (features.kanban || !Kanban.isOp(screen.first))
            && (features.posts || screen.first !in Posts.READS) && !Computers.blocked(screen.first, features.computers) && !Computers.placementBlocked(screen.first, features.computerPlacement)
            && (features.kanbanComments || screen.first != Kanban.TIMELINE)) {
            // Git status runs on every open project, so it refreshes less often; Refresh asks at once.
            // The log follows new entries every two seconds while it is open.
            nextDesktop = now + if (remWaiting) 1000 else if (desktopFast || screen.first == DeveloperLog.OP) 2000 else if (SourceControl.isOp(screen.first) || FileExplorer.isOp(screen.first)) 10000 else 5000
            if (screen.first == DeveloperLog.OP) {
                // Each read continues from the last one, so it never carries a digest of an older answer.
                logRequest = queueDesktop("desktop.read", DeveloperLog.OP, DeveloperLog.readParams(logCursor, logLevels))
            } else {
                val params = JSONObject(screen.second.toString())
                if (screen.first != Rems.READ || !pictureReplay.waiting)
                    desktopDigests[DesktopViews.key(screen.first, params)]?.let { params.put("known", it) }
                queueDesktop("desktop.read", screen.first, params)
            }
        }
        // The outbox holds the read until its answer arrives, so at most one is out.
        if (features.remNotices && desktopAllowed && now >= nextNotices && !pendingDesktop("rem.notices", JSONObject())) {
            nextNotices = now + NOTICE_INTERVAL
            readNotices()
        }
        // RT Computer Use's remote: an approval waits only two minutes on the computer, so ask on any screen while the app shows.
        // A desktop with the live channel pushes the card's state instead; it is asked once per connection with live.watch.
        if (features.computerLive && desktopAllowed) {
            // While this phone listens or talks with the screen off, it still follows live voice and reads updates aloud.
            val want = (userSees || micActive) to (userSees && previewShown)
            val current = connection
            val sent = watchSent
            if (current != null && (sent?.first !== current || sent.second != want)) {
                current.send(ComputerLive.watch(want.first, want.second))
                watchSent = current to want
            }
        }
        if (features.computerUse && !features.computerLive && desktopAllowed && userSees && now >= nextComputer && !pendingDesktop(ComputerRemote.STATUS, JSONObject())) {
            nextComputer = now + ComputerRemote.INTERVAL_MS
            queueDesktop("desktop.read", ComputerRemote.STATUS, JSONObject()) { request ->
                main.post { computerRequests.reading(request) }
            }
        }
        // Only while background sync is on and this phone has work to follow; Rem's chat already reads the same answer while it's open.
        if (backgroundEnabled && desktopAllowed && now >= nextProgress && screen?.first != "rem.home" && !pendingDesktop("rem.home", JSONObject())
            && TaskProgress.watching(TaskProgress.load(saved), System.currentTimeMillis()) && TaskNotification.allowed(getApplication())) {
            nextProgress = now + PROGRESS_INTERVAL
            val params = JSONObject()
            desktopDigests[DesktopViews.key("rem.home", params)]?.let { params.put("known", it) }
            queueDesktop("desktop.read", "rem.home", params)
        }
        // Rem's chat says what self-work did while you were away; the Self-work page reads it itself while open.
        if (features.kanban && desktopAllowed && remChatShown && screen?.first == "rem.home" && now >= nextSelfWork && !pendingDesktop(Kanban.SELF_WORK, JSONObject())) {
            nextSelfWork = now + SELF_WORK_INTERVAL
            val params = JSONObject()
            desktopDigests[Kanban.SELF_WORK]?.let { params.put("known", it) }
            queueDesktop("desktop.read", Kanban.SELF_WORK, params)
        }
        if (features.draftDeltas && homeReplying && screen?.first == "rem.home" && now >= nextDraft && desktopRequests.values.none { it.first == "rem.draft" }) {
            nextDraft = now + 700
            queueDesktop("desktop.read", "rem.draft", RemRich.draftRead(replyDraft))
        }
        pumpImages()
        pumpPreviews()
    }
    private fun pendingRead(type: String): Boolean {
        val outbox = saved.optJSONArray("outbox") ?: return false
        return (0 until outbox.length()).any { JSONObject(outbox.getString(it)).optString("type") == type }
    }
    private fun running(thread: String): Boolean {
        val list = saved.optJSONArray("threads") ?: JSONArray()
        if ((0 until list.length()).any { list.getJSONObject(it).let { t -> t.optString("thread_id") == thread && t.optBoolean("running") } }) return true
        val local = saved.optJSONArray("messages") ?: JSONArray()
        return (0 until local.length()).any { local.getJSONObject(it).let { m ->
            m.optString("thread") == thread && (m.optString("state") in setOf("Queued on phone", "Accepted by desktop", "accepted", "running")
                || m.optJSONObject("presentation")?.optBoolean("running") == true)
        } }
    }
    /** Polls one desktop screen while it is open; null stops polling. */
    fun openDesktop(op: String?, params: JSONObject = JSONObject()) {
        require(op == null || op in DesktopViews.READS)
        desktopScreen = op?.let { it to JSONObject(params.toString()) }
        // Rem's chat on screen shows what its alert would.
        if (op == "rem.home") {
            remHomeRefreshing = connected && desktopControl
            RemNotifications.clear(getApplication())
        }
        enqueue { nextDesktop = 0 }
    }
    fun refreshDesktop() { enqueue { nextDesktop = 0 } }
    /** Asks the desktop again what it supports, such as after updating it. */
    fun checkDesktopFeatures() { enqueue { if (desktopAllowed && connection != null) { mediaChecked = true; queueDesktop("desktop.read", "overview", JSONObject()) } } }
    /**
     * Starts [name]'s sign-in on the desktop, which runs the provider's device sign-in for that account. Its link and
     * one-time code come with the next Account menu reads, which repeat every few seconds until it finishes.
     */
    fun signInAccount(provider: String, name: String) {
        if (!desktopAllowed) { requestError = DESKTOP_OFF; return }
        if (!features.accountSignIn) {
            if (!waitForFeatures { failure -> if (failure == null) signInAccount(provider, name) else requestError = failure })
                requestError = ThreadAccounts.SIGN_IN_UPDATE_DESKTOP
            return
        }
        val id = ThreadAccounts.signInId(provider, name)
        signInIds.add(id)
        accountSignIns = accountSignIns + (id to ThreadAccounts.SignIn("waiting"))
        desktopAction(ThreadAccounts.SIGN_IN, ThreadAccounts.signInParams(provider, name))
        enqueue { nextSignInPoll = android.os.SystemClock.elapsedRealtime() + 1500 }
    }
    /** Stops [name]'s sign-in on the desktop and closes it here. */
    fun cancelAccountSignIn(provider: String, name: String) {
        dismissAccountSignIn(provider, name)
        if (desktopAllowed && features.accountSignIn) desktopAction(ThreadAccounts.SIGN_IN, ThreadAccounts.signInParams(provider, name, cancel = true))
    }
    /** Closes a finished sign-in's panel; the desktop keeps nothing more for it. */
    fun dismissAccountSignIn(provider: String, name: String) {
        val id = ThreadAccounts.signInId(provider, name)
        signInIds.remove(id); accountSignIns = accountSignIns - id
    }
    private fun noteSignIns(states: Map<String, ThreadAccounts.SignIn>) {
        val mine = states.filterKeys { it in signInIds }
        if (mine.isEmpty()) return
        // Signed in: the open screen (Usage, the Account menu) reads its new state again.
        if (mine.values.any { it.done }) nextDesktop = 0
        main.post { accountSignIns = accountSignIns + mine.filterKeys { it in signInIds } }
    }
    /** Reads the Account menus, with [thread]'s own choices when it names a shared thread. Older desktops aren't asked. */
    fun readThreadAccounts(thread: String?) { enqueue {
        if (!features.threadAccounts || !desktopAllowed || connection == null) return@enqueue
        val params = ThreadAccounts.params(thread)
        if (!pendingDesktop(ThreadAccounts.OP, params)) queueDesktop("desktop.read", ThreadAccounts.OP, params)
    } }
    /** Reads Settings › Rems once, such as for the self-work page's Rem picker. Older desktops aren't asked. */
    fun readRems() { enqueue {
        if (!desktopRems || !desktopAllowed || connection == null) return@enqueue
        if (!pendingDesktop(Rems.READ, JSONObject())) queueDesktop("desktop.read", Rems.READ, JSONObject())
    } }
    fun dismissWorkflowNotice() { workflowNotice = null }
    /**
     * Ask Rem about this failure on a run: reads what the desktop attaches for it once. The Workflows page puts the answer in
     * Rem's message box as a file; nothing is sent until the user sends it.
     */
    fun askRemAboutRun(workflowId: String, runId: String, nodeId: String? = null) {
        val params = Workflows.failureParams(workflowId, runId, nodeId)
        val key = Workflows.failureKey(params)
        if (!connected || !desktopAllowed) { runFailure = RunFailureRead(key, error = "Not connected. Ask again once your computer is back."); return }
        // An older desktop would refuse the unknown read; say what's needed instead.
        if (!features.workflowFailures) { runFailure = RunFailureRead(key, error = Workflows.UPDATE_FAILURE); return }
        runFailure = RunFailureRead(key)
        enqueue {
            if (connection == null || !desktopAllowed) { main.post { runFailure = RunFailureRead(key, error = "Not connected. Ask again once your computer is back.") }; return@enqueue }
            queueDesktop("desktop.read", Workflows.FAILURE, params)
        }
    }
    fun clearRunFailure() { runFailure = null }
    internal fun discardRemPicture(request: String) {
        enqueue {
            val next = JournalJson.copy(saved)
            if (RemPictureDraft.remove(next, request)) { store.save(next); saved = next; publish() }
        }
    }

    /** Report success on the main thread only after the complete picture is in protected storage.
     * A later socket failure leaves the committed request in the outbox for replay. */
    internal fun saveRemPicture(params: JSONObject?, pictureDraft: String? = null, onResult: (String?) -> Unit) {
        if (params == null || !connected || (desktopViews[Rems.READ] as? RemsSettings)?.supportsPictureParts != true) {
            return onResult("Your computer can't save custom Rem pictures right now.")
        }
        if (!desktopAllowed) return onResult(DESKTOP_OFF)
        val copy = JSONObject(params.toString())
        desktopBusy = desktopBusy + Rems.READ
        fun finish(error: String?) {
            if (error != null) desktopBusy = desktopBusy - Rems.READ
            onResult(error)
        }
        if (!enqueue {
            if (locked || stopped) main.post { finish("Reconnect to your computer and try again.") }
            else queueDesktop("desktop.action", Rems.CHANGE, copy, pictureDraft, ::finish)
        }) finish("The phone is busy. Try again.")
    }

    // A poll or another action can finish during a save. Only its own reply can close the editor.
    private val editorSaves = java.util.concurrent.ConcurrentHashMap<String, kotlinx.coroutines.CompletableDeferred<String>>()

    internal suspend fun renameConversation(thread: RemConversationThread, name: String): String? {
        if (!desktopAllowed) return DESKTOP_OFF
        if (!connected || !featuresKnown) return "Reconnect to your computer and try again."
        return saveEdit(RemConversations.CHANGE, RemConversations.rename(thread, name, features), "name")
    }

    internal suspend fun saveSelfWorkStop(params: JSONObject): String? {
        if (!desktopAllowed) return DESKTOP_OFF
        if (!connected || !kanbanKnown) return "Reconnect to your computer and try again."
        if (!features.kanban) return Kanban.UPDATE_DESKTOP
        return saveEdit(Kanban.STOP, params, "stop")
    }

    private suspend fun saveEdit(op: String, params: JSONObject, field: String): String? {
        val answer = kotlinx.coroutines.CompletableDeferred<String>()
        if (!enqueue {
            if (!answer.isActive) return@enqueue
            try {
                queueDesktop("desktop.action", op, params) { request ->
                    editorSaves[request] = answer
                    answer.invokeOnCompletion { editorSaves.remove(request) }
                }
            } catch (failure: Exception) {
                answer.complete("The phone couldn't confirm the save. Check the saved $field and try again.")
                throw failure
            }
        }) return "The phone is busy. Try again."
        return try {
            val detail = kotlinx.coroutines.withTimeoutOrNull(30_000) { answer.await() }
                ?: "Your computer hasn't confirmed the save. Check the saved $field before trying again."
            detail.ifEmpty { null }
        } finally { answer.cancel() }
    }

    private val memoryPages = java.util.concurrent.ConcurrentHashMap<String, kotlinx.coroutines.CompletableDeferred<RemMemories?>>()

    /** Only the screen that requested a continuation can append it. Late replies are discarded. */
    internal suspend fun memoryPage(cursor: String): RemMemories? {
        val answer = kotlinx.coroutines.CompletableDeferred<RemMemories?>()
        if (!enqueue {
            if (!answer.isActive) return@enqueue
            if (connection == null || !desktopAllowed) {
                answer.complete(null)
                return@enqueue
            }
            try {
                queueDesktop("desktop.read", "rem.memories", JSONObject().put("cursor", cursor)) { request ->
                    memoryPages[request] = answer
                    answer.invokeOnCompletion { memoryPages.remove(request) }
                }
            } catch (failure: Exception) {
                answer.complete(null)
                throw failure
            }
        }) return null
        return try {
            kotlinx.coroutines.withTimeoutOrNull(30_000) { answer.await() }
        } finally { answer.cancel() }
    }

    internal fun saveRemText(remId: String, params: JSONObject): String {
        val request = java.util.UUID.randomUUID().toString()
        desktopAction(Rems.CHANGE, params.put("action", "edit").put("rem_id", remId), request)
        return request
    }

    /** Let the memory editor match a successful reply even when the saved date or revision looks unchanged. */
    fun memoryAction(op: String, params: JSONObject): String =
        java.util.UUID.randomUUID().toString().also { desktopAction(op, params, it) }

    /** A cached chat can appear before this connection's overview says whether it takes a batch. */
    fun markConversationThreadsRead(unread: List<RemConversationThread>) {
        if (waitForFeatures { failure ->
                if (failure == null) markConversationThreadsRead(unread) else requestError = failure
            }) return
        RemConversations.markAllRead(unread, features, ::desktopAction)
    }

    fun desktopAction(op: String, params: JSONObject) = desktopAction(op, params, null)

    /** Main thread. A tap on the card as a `live.control`, sent at once; [onResult] gets whether the computer did it, and why not. */
    private fun sendLiveControl(params: JSONObject, onResult: (Boolean, String) -> Unit = { _, _ -> }): Boolean {
        val id = java.util.UUID.randomUUID().toString()
        if (!computerRequests.start(id, params)) { onResult(false, COMPUTER_BUSY); return false }
        val record = try { ComputerLive.control(id, params, latestComputer?.session.orEmpty()) }
            catch (_: Exception) { computerRequests.finish(id, false); onResult(false, ""); return false }
        val stopping = params.optString("control") == "stop"
        if (stopping) computerUpdates.stopping(true)
        liveCallbacks[id] = { ok, detail -> if (stopping && !ok) computerUpdates.stopping(false); onResult(ok, detail) }
        desktopErrors = desktopErrors - ComputerRemote.STATUS
        // No answer in time (the link dropped): the card takes taps again, and nothing is replayed later.
        main.postDelayed({
            liveCallbacks.remove(id)?.let { callback ->
                computerRequests.finish(id, false)
                showComputerError(COMPUTER_SILENT)
                callback(false, COMPUTER_SILENT)
            }
        }, ComputerLive.RESULT_WAIT_MS)
        offerLive(record)
        return true
    }

    private fun offerLive(record: JSONObject) {
        // A full queue means the link is stuck; a dropped piece of sound is better than holding the microphone back.
        liveOut.offer(record)
        connection?.wake()
    }

    /** Sync thread: live records go straight to the open session, never to the journal. Without one they're dropped. */
    private fun sendLive() {
        while (true) {
            val record = liveOut.poll() ?: return
            if (micStream?.startsVoice(record) == true)
                offerPhoneTools(record.getString("stream"), "microphone", null)
            connection?.send(record)
        }
    }

    /** Sync thread: ahead of the message or audio, on this connection only. Never part of the outbox. */
    private fun offerPhoneTools(turn: String, source: String, words: String?) {
        val link = connection ?: return
        if (!features.phoneTools || !desktopAllowed) return
        main.post {
            phoneTools.offer(turn, words, active = {
                link === connection && desktopAllowed && !lockedByDesktop && !stopped &&
                    (words != null || micStream?.stream == turn) && (userSees || voiceActive || phoneTools.picking)
            }, send = { result ->
                enqueue { if (link === connection && desktopAllowed) link.send(result) }
            })
        }
        link.send(PhoneTool.ready(turn, source))
    }

    private fun receiveLive(record: JSONObject) {
        if (record.optString("type").startsWith("live.phone.")) {
            val link = connection ?: return
            if (!desktopAllowed || !features.phoneTools) return
            val tool = PhoneTool.parse(record)
            if (tool == null) {
                PhoneTool.rejection(record)?.let { link.send(it) }
                return
            }
            main.post {
                if (link === connection && desktopAllowed && features.phoneTools) {
                    phoneTools.receive(tool) { result ->
                        enqueue { if (link === connection && desktopAllowed) link.send(result) }
                    }
                }
            }
            return
        }
        val incoming = try { ComputerLive.parse(record) }
            catch (_: Exception) { notePhone("debug", "Dropped a ${record.optString("type").take(40)} from the desktop that this phone couldn't read"); return }
        when (incoming) {
            is ComputerLive.Incoming.State -> main.post { applyComputerState(incoming.view) }
            is ComputerLive.Incoming.Result -> main.post { liveResult(incoming) }
            is ComputerLive.Incoming.Preview -> {
                if (!previewShown) return
                val bitmap = android.graphics.BitmapFactory.decodeByteArray(incoming.jpeg, 0, incoming.jpeg.size) ?: return
                main.post { if (previewShown) computerPreview = bitmap }
            }
            null -> Unit
        }
    }

    /** Main thread. The details keep [detail] until the next tap or session; the banner's line shows it for [ComputerRemote.ERROR_LINE_MS]. */
    private fun showComputerError(detail: String) {
        desktopErrors = desktopErrors + (ComputerRemote.STATUS to detail)
        computerErrorNew = true
        main.removeCallbacks(computerErrorSeen)
        main.postDelayed(computerErrorSeen, ComputerRemote.ERROR_LINE_MS)
    }

    private fun applyComputerState(view: ComputerRemote.View) {
        // An error already shown belongs to the session it came from, not to the next one.
        if (!computerErrorNew && latestComputer?.session != view.session) desktopErrors = desktopErrors - ComputerRemote.STATUS
        latestComputer = view
        desktopViews = desktopViews + (ComputerRemote.STATUS to view)
        noteWakeWord(view)
        val update = if (micActive) computerUpdates.next(view)?.also { computerAudio.tell(it, computerReadUpdates) } else null
        val lost = update?.failed == true && !view.active
        if (lost) showComputerError(update.words)
        if (computerMic == ComputerMicMode.VOICE) followComputerVoice(lost)
    }

    /** The computer's wake word changed, was turned off or came back. Another state, such as its window being closed, says nothing about it. */
    private fun noteWakeWord(view: ComputerRemote.View) {
        if (view.wakeWord == computerWakeWord || (view.wakeWord.isEmpty() && !view.canStart)) return
        computerWakeWord = view.wakeWord
        WakePrefs.setWord(getApplication(), view.wakeWord)
        if (!computerWakeOn) { if (onScreen) resumeComputerWake(); return }
        // The microphone stays open: with the screen off, Android wouldn't let it start again.
        val problem = if (view.wakeWord.isEmpty()) "The wake word was turned off on your computer, so this phone stopped listening." else wakeWordProblem(view.wakeWord)
        if (problem == null) { wakeEar?.want(view.wakeWord); ComputerMicService.relabel(getApplication(), view.wakeWord) }
        else { tellComputerProblem(problem); endMic() }
    }

    private fun liveResult(result: ComputerLive.Incoming.Result) {
        val callback = liveCallbacks.remove(result.id)
        computerRequests.finish(result.id, result.ok)
        if (!result.ok && result.code != "ended") showComputerError(result.detail.ifBlank { "Your computer couldn't do that. Try again." })
        callback?.invoke(result.ok, result.detail)
    }

    /** The card shows (true) or hides the computer's screen; the computer sends stills only while it shows. */
    fun showComputerPreview(shown: Boolean) {
        previewShown = shown
        if (!shown) computerPreview = null
        connection?.wake()
    }

    /** Main thread, from a tap in the app with the microphone allowed: talk to Rem on the computer through this phone. */
    fun startComputerVoice() {
        if (computerMic != ComputerMicMode.OFF || !features.computerLive || connection == null || !openMic("")) return
        // Record from the tap: what's said before the computer answers waits in memory (MicStream held).
        askForVoice(ComputerLive.MicStream(held = true), ComputerRemote.voiceStart())
    }

    /**
     * Main thread, from the app on screen: listen for the computer's wake word on this phone until [stopComputerListening],
     * with the screen off and the app closed too, whether or not the computer is reachable now.
     */
    fun startComputerWake() {
        val app = getApplication<Application>()
        val word = computerWakeWord
        if (word.isEmpty()) return showComputerError("Turn on the wake word on your computer first, in Settings > Developer > Feature Preview > RT Computer Use.")
        wakeWordProblem(word)?.let { return showComputerError(it) }
        if (computerMic == ComputerMicMode.OFF) {
            if (!openMic(word)) return
            computerMic = ComputerMicMode.WAKE
        } else ComputerMicService.start(app, word)
        computerWakeOn = true
        WakePrefs.setOn(app, true)
        wakeEar?.want(word)
    }

    private fun wakeWordProblem(word: String) = if (WakePieces.of(getApplication()).spell(word) != null) null
        else "This phone can't listen for “$word”. On your computer, choose a wake word of at least ${WakePieces.MIN_LETTERS} letters from A to Z."

    /** Main thread, as the app comes to the screen: listens again after a restart, if the user left it on. */
    fun resumeComputerWake() {
        val app = getApplication<Application>()
        if (WakePrefs.on(app) && !computerWakeOn && paired && computerWakeWord.isNotEmpty() && ComputerMicService.permitted(app)) startComputerWake()
    }

    fun chooseReadUpdates(on: Boolean) {
        computerReadUpdates = on; WakePrefs.setReadUpdates(getApplication(), on)
        if (!on && micActive) computerAudio.quiet()
    }

    fun chooseHeadsetMic(on: Boolean) {
        computerHeadsetMic = on; WakePrefs.setHeadsetMic(getApplication(), on)
        if (micActive) startRecorder()
    }

    /** Opens the microphone with its notification. [word]: the wake word to listen for, or empty for live voice alone. */
    private fun openMic(word: String): Boolean {
        val app = getApplication<Application>()
        if (!ComputerMicService.permitted(app) || !ComputerMicService.start(app, word)) {
            showComputerError("Allow Raticode to use the microphone to talk to Rem from here.")
            return false
        }
        micActive = true; micMuted = false; computerMicSilenced = false; micRetries = 0
        wakeEar = WakeEar { wakeSpotterFor(it) }
        computerUpdates.clear(); latestComputer?.let(computerUpdates::next)
        startRecorder()
        stopWatchingHeadsets = computerAudio.watchHeadsets { if (micActive) startRecorder() }
        return true
    }

    /** Records from the headset or the phone, whichever is there now; called again when that changes. */
    private fun startRecorder() {
        micRecorder?.stop()
        val headset = computerAudio.useHeadsetMic(computerHeadsetMic)
        lateinit var recorder: ComputerMicRecorder
        recorder = ComputerMicRecorder(headset, onChunk = { if (micRecorder === recorder) micChunk(it) },
            onSilenced = { silenced -> main.post { if (micRecorder === recorder) computerMicSilenced = silenced } },
            onFailed = { main.post {
                // A headset that just left or a restarted audio system: the microphone is usually back a moment later.
                if (micRecorder === recorder) if (micRetries++ < MIC_RETRIES) main.postDelayed({ if (micRecorder === recorder) startRecorder() }, MIC_RETRY_MS)
                    else micFailed("This phone's microphone stopped. Open Raticode to listen again.")
            } })
        micRecorder = recorder
        recorder.start()
    }

    /** The recorder's thread: sound goes to live voice, or to the wake word's model on this phone while it's off or muted. */
    private fun micChunk(raw: ByteArray) {
        micRetries = 0
        // What the phone's own speaker is saying must not come back as the user's words.
        val pcm = if (computerAudio.echoes()) HUSH else raw
        val stream = micStream
        if (stream != null && !micMuted) { stream.chunk(pcm).forEach(::offerLive); return }
        val said = try { wakeEar?.feed(pcm, micMuted) }
            catch (_: Throwable) { wakeEar = null; main.post { if (micActive) micFailed("This phone couldn't start listening for the wake word. Restart Raticode and try again.") }; return }
        if (said == null) return
        val next = ComputerLive.MicStream(held = true, said = said, keep = ComputerLive.WAKE_CHUNKS)
        micStream = next; micMuted = false
        main.post { wakeHeard(next) }
    }

    private fun wakeHeard(stream: ComputerLive.MicStream) {
        if (micStream !== stream || computerMic == ComputerMicMode.OFF) return
        computerMic = ComputerMicMode.STARTING
        micSourceWatch = null
        computerAudio.quiet()
        computerAudio.play(ComputerTone.HEARD)
        if (connection == null) connect()
        reachComputer(stream, android.os.SystemClock.elapsedRealtime() + REACH_WAIT_MS)
    }

    /** What was said waits in memory until the computer is connected and said what it can do. */
    private fun reachComputer(stream: ComputerLive.MicStream, deadline: Long) {
        if (micStream !== stream) return
        when {
            connection != null && featuresKnown -> when {
                !desktopAllowed -> voiceEnded(COMPUTER_REFUSES)
                !features.computerLive -> voiceEnded("RT Computer Use isn't on at your computer. Open Raticode there and turn it on.")
                else -> askForVoice(stream, if (features.computerWake) ComputerRemote.voiceWake() else ComputerRemote.voiceStart())
            }
            android.os.SystemClock.elapsedRealtime() >= deadline -> voiceEnded("This phone can't reach your computer. It may be off, asleep or on another network.")
            else -> main.postDelayed({ reachComputer(stream, deadline) }, 200)
        }
    }

    private fun askForVoice(stream: ComputerLive.MicStream, control: JSONObject) {
        computerMic = ComputerMicMode.STARTING
        micStream = stream
        sendLiveControl(control) { ok, detail ->
            if (micStream !== stream) {
                // The microphone stopped before the computer answered: end what was started there.
                if (ok && micStream == null) sendLiveControl(ComputerRemote.voiceStop())
            } else if (!ok && computerWakeOn && latestComputer?.active == true) listenForStop(stream)
            else if (!ok) voiceEnded(detail.ifBlank { "Live voice couldn't start on your computer." })
            else {
                val now = android.os.SystemClock.elapsedRealtime()
                micSourceWatch = ComputerLive.VoiceSourceWatch(now)
                muteAfter = now + MUTE_GRACE_MS
                stream.release()
                computerMic = ComputerMicMode.VOICE
            }
        }
    }

    /**
     * The wake word while Rem already uses the computer, such as after live voice ended and its work goes on: the computer
     * can't start live voice then. "Computer, stop" still stops Rem. The phrase is checked here and never leaves the phone.
     */
    private fun listenForStop(stream: ComputerLive.MicStream) {
        kotlin.concurrent.thread(name = "wake-stop", isDaemon = true) {
            val stop = try {
                val spotter = stopSpotterFor()
                try {
                    val check = StopCheck(spotter)
                    var fed = 0
                    var answer: Boolean? = null
                    // Up to MicStream's keep, more than the check ever needs, so nothing is dropped from the front meanwhile.
                    val deadline = android.os.SystemClock.elapsedRealtime() + STOP_WAIT_MS
                    while (answer == null && micStream === stream && android.os.SystemClock.elapsedRealtime() < deadline) {
                        val held = stream.held()
                        while (answer == null && fed < held.size) answer = check.feed(held[fed++])
                        if (answer == null) Thread.sleep(50)
                    }
                    answer == true
                } finally { spotter.close() }
            } catch (_: Throwable) { false }
            main.post {
                if (micStream !== stream) return@post
                if (!stop) return@post voiceEnded("Rem is still using your computer. Say “$computerWakeWord, stop”, or ask again when it's done.")
                sendLiveControl(ComputerRemote.stop()) { ok, detail ->
                    if (micStream === stream) voiceEnded(if (ok) null else detail.ifBlank { "Rem couldn't be stopped. Stop it on the computer." })
                }
            }
        }
    }

    /** Live voice is on: notices when the computer ended it, or muted it. [toned]: a tone already said it ended. */
    private fun followComputerVoice(toned: Boolean = false) {
        val now = android.os.SystemClock.elapsedRealtime()
        val watch = micSourceWatch
        if (watch?.ended(latestComputer, now) == true)
            return voiceEnded(if (watch.seenPhone) null else "Live voice didn't start on your computer. Open Raticode there and try again.", toned)
        // Just after the wake word unmuted it, the computer may still say "Muted".
        if (computerWakeOn && now >= muteAfter) {
            val muted = latestComputer?.muted == true
            if (muted && !micMuted) wakeEar?.forget()
            micMuted = muted
        }
    }

    /** Live voice through this phone ended or never started; [problem] says why when that wasn't asked for. */
    private fun voiceEnded(problem: String?, toned: Boolean = false) {
        val hadStarted = computerMic == ComputerMicMode.VOICE
        if (problem == null) { if (!toned) computerAudio.play(ComputerTone.ENDED) }
        // After a tap the error shows on the line the user is looking at; the wake word needs it said.
        else if (computerWakeOn || hadStarted) tellComputerProblem(problem)
        leaveVoice()
    }

    private fun tellComputerProblem(problem: String) {
        showComputerError(problem)
        computerAudio.tell(UpdateReader.Update(problem, failed = true), computerReadUpdates)
    }

    /** Gives the microphone back to the wake word, or turns it off. */
    private fun leaveVoice() {
        if (!computerWakeOn) return endMic()
        micStream?.end()?.let(::offerLive); micStream = null
        micSourceWatch = null; micMuted = false
        wakeEar?.forget()
        computerMic = ComputerMicMode.WAKE
    }

    private fun micFailed(problem: String) { tellComputerProblem(problem); if (computerWakeOn) ComputerMicService.noteStopped(getApplication()); endMic() }

    /** Main thread. Ends live voice through this phone; [tellComputer] also ends it there. The wake word stays on. */
    fun stopComputerMic(tellComputer: Boolean) {
        if (computerMic == ComputerMicMode.OFF || computerMic == ComputerMicMode.WAKE) return
        if (tellComputer && connection != null && computerMic == ComputerMicMode.VOICE) sendLiveControl(ComputerRemote.voiceStop())
        leaveVoice()
    }

    /** Main thread. Turns this phone's microphone off for good: live voice and the wake word. */
    fun stopComputerListening() {
        WakePrefs.setOn(getApplication(), false)
        computerWakeOn = false
        stopComputerMic(tellComputer = true)
        endMic()
    }

    /** Main thread: Android didn't let the microphone's service start. */
    internal fun computerMicRefused() { if (micActive) { showComputerError("Android didn't allow the microphone. Keep Raticode open and try again."); endMic() } }

    private fun endMic() {
        computerWakeOn = false
        if (!micActive) return
        micRecorder?.stop(); micRecorder = null
        micStream?.end()?.let(::offerLive); micStream = null
        micSourceWatch = null; micMuted = false; computerMicSilenced = false
        stopWatchingHeadsets?.invoke(); stopWatchingHeadsets = null
        wakeEar?.let { ear -> kotlin.concurrent.thread(name = "wake-close", isDaemon = true) { ear.close() } }; wakeEar = null
        computerMic = ComputerMicMode.OFF; micActive = false
        computerAudio.close()
        ComputerMicService.stop(getApplication())
        enqueue { leaveIfUnused() }
    }

    /**
     * Sync thread: live voice stops when the link, desktop control or the live channel no longer allow it. App lock stops
     * live voice started with a tap. The wake word is for a phone nobody is looking at, so it goes on behind App lock and
     * the phone's own lock; the user turned it on inside Raticode.
     */
    private fun checkComputerMic() {
        if (!micActive) return
        val now = android.os.SystemClock.elapsedRealtime()
        if (now < nextMicCheck) return
        nextMicCheck = now + 500
        val linked = connection != null
        val allowed = desktopAllowed && features.computerLive
        val hidden = dev.raticode.mobile.applock.AppLockRuntime.locked(getApplication())
        main.post {
            if (hidden && !computerWakeOn) return@post stopComputerMic(tellComputer = linked)
            if (computerMic == ComputerMicMode.STARTING && !computerWakeOn && !linked) return@post stopComputerMic(tellComputer = false)
            if (computerMic != ComputerMicMode.VOICE) return@post
            if (!linked) voiceEnded("This phone lost the connection to your computer, so live voice ended.")
            else if (!allowed) voiceEnded(COMPUTER_REFUSES)
            else followComputerVoice()
        }
    }

    private fun desktopAction(op: String, params: JSONObject, requestId: String?) {
        require(op in DesktopViews.ACTIONS)
        if (op == Rems.CHANGE && (params.has("picture_parts") || params.has("colour_only_picture"))) {
            saveRemPicture(params) { error -> if (error != null) requestError = error }
            return
        }
        // Only a desktop that reports this extension receives these events.
        if (!desktopAllowed) { requestError = DESKTOP_OFF; return }
        // A tap on the live computer card belongs to this connection, never a future overview.
        if (op == ComputerRemote.CONTROL && (!connected || !desktopControl || !features.computerUse)) return
        // An older desktop would reject the unknown op and close the session. Tapped before this session's overview
        // answered, it goes once the desktop says it takes it.
        features.actionUpdate(op)?.let { update ->
            val key = DesktopViews.key(op, params)
            main.post { desktopBusy = desktopBusy + key }
            if (!waitForFeatures { failure -> main.post { desktopBusy = desktopBusy - key }; if (failure == null) desktopAction(op, params, requestId) else requestError = failure }) {
                main.post { desktopBusy = desktopBusy - key }; requestError = update
            }
            return
        }
        val copy = JSONObject(params.toString())
        if (Kanban.isOp(op)) {
            // Tapped before this session's overview answered: it goes once the desktop says it takes it.
            if (!kanbanKnown) { main.post { desktopBusy = desktopBusy + DesktopViews.key(op, copy) }; kanbanWaiting.add(op to copy); return }
            if (!features.kanban) { requestError = Kanban.UPDATE_DESKTOP; return }
            if (op == Kanban.PARTICIPANT && !features.kanbanParticipants) { requestError = Kanban.UPDATE_PARTICIPANTS; return }
            // An older desktop would refuse the unknown action; say what's needed instead.
            if (Kanban.isComment(op, copy) && !features.kanbanComments) { requestError = Kanban.UPDATE_COMMENTS; return }
        }
        if (op == ComputerRemote.CONTROL && features.computerLive) {
            if (android.os.Looper.myLooper() == android.os.Looper.getMainLooper()) sendLiveControl(copy) else main.post { sendLiveControl(copy) }
            return
        }
        if (op == ComputerRemote.CONTROL && copy.optString("control") !in ComputerRemote.REMOTE_CONTROLS) return
        if (op == ComputerRemote.CONTROL) {
            val request = requestId ?: java.util.UUID.randomUUID().toString()
            if (!computerRequests.start(request, copy)) return
            val queued = enqueue {
                if (connection == null || !desktopAllowed || !features.computerUse) {
                    main.post { computerRequests.finish(request, false) }
                    return@enqueue
                }
                try { queueDesktop("desktop.action", op, copy, requestId = request) }
                catch (failure: Exception) {
                    // A saved request survives a send failure and will be replayed on reconnect.
                    if (!desktopRequests.containsKey(request)) main.post { computerRequests.finish(request, false) }
                    throw failure
                }
            }
            if (!queued) computerRequests.finish(request, false)
            return
        }
        main.post { desktopBusy = desktopBusy + DesktopViews.key(op, copy) }
        if (!enqueue { queueDesktop("desktop.action", op, copy, requestId = requestId) }) main.post { desktopBusy = desktopBusy - DesktopViews.key(op, copy) }
    }
    /**
     * A ticket change from the board or a ticket's page. One [Kanban.showsAtOnce] shows on the tap and saves in the background:
     * changes go one at a time, each built in its turn with the ticket's newest revision and asking for that ticket alone.
     * A refused one goes back, with the ones queued after it on the same ticket, and [kanbanRefused] says why. Once the last
     * is answered the board is read again for whatever else a change touched. Anything else goes as [desktopAction]. Main thread.
     */
    fun kanbanChange(params: JSONObject) {
        if (!Kanban.showsAtOnce(params) || !kanbanKnown || !features.kanban || !desktopAllowed || !connected) { desktopAction(Kanban.TICKET, params); return }
        val board = desktopViews[Kanban.BOARD] as? KanbanBoard
        val ticket = board?.tickets?.firstOrNull { it.id == params.optString("ticket_id") }?.let { Kanban.shown(it, kanbanChanges, board) }
        val now = kanbanQueue.add(params, ticket, board)
        kanbanChanges = kanbanQueue.pending
        if (now) sendKanbanChange()
    }
    fun dismissKanbanRefusal() { kanbanRefused = null }

    /** Tickets on this phone being copied to the computer's board, by request ID: each phone ticket's ID. */
    private val phoneCopyRequests = java.util.concurrent.ConcurrentHashMap<String, String>()
    /** Phone tickets whose copy the computer hasn't answered yet; their cards say so. */
    var phoneCopies by mutableStateOf(setOf<String>()); private set

    /**
     * Copies a ticket kept on this phone to the computer's board with the new-ticket form's [params]. The phone ticket is
     * marked copied only when the computer answers that it made the ticket; a refusal shows its reason like any board
     * action and leaves the phone ticket as it was. A copy whose answer never comes, such as one cut off by a restart,
     * stays unmarked.
     */
    fun copyPhoneTicket(phoneTicket: String, params: JSONObject) {
        require(params.optString("action") == "create")
        if (!desktopAllowed) { requestError = DESKTOP_OFF; return }
        if (!kanbanKnown || !features.kanban) { requestError = Kanban.UPDATE_DESKTOP; return }
        val copy = JSONObject(params.toString())
        val key = DesktopViews.key(Kanban.TICKET, copy)
        main.post { desktopBusy = desktopBusy + key; phoneCopies = phoneCopies + phoneTicket }
        val queued = enqueue {
            try { queueDesktop("desktop.action", Kanban.TICKET, copy) { request -> phoneCopyRequests[request] = phoneTicket } }
            catch (failure: Exception) { main.post { phoneCopies = phoneCopies - phoneTicket }; throw failure }
        }
        if (!queued) main.post { desktopBusy = desktopBusy - key; phoneCopies = phoneCopies - phoneTicket; requestError = "The phone is busy. Try again." }
    }

    /** The computer answered a copy of a phone ticket: made it ([accepted]) or refused it. Marks the phone ticket only when made. */
    private fun phoneCopyAnswered(phoneTicket: String, accepted: Boolean) = main.post {
        phoneCopies = phoneCopies - phoneTicket
        if (accepted) PhoneBoardStore.update(getApplication()) { PhoneBoard.copied(it, phoneTicket, System.currentTimeMillis()) }
    }
    private fun sendKanbanChange() {
        val (head, params) = kanbanQueue.next(desktopViews[Kanban.BOARD] as? KanbanBoard) ?: run { refreshDesktop(); return }
        kanbanSendingRequest = null
        val queued = enqueue {
            val request = try { queueDesktop("desktop.action", Kanban.TICKET, params) }
            catch (failure: Exception) { main.post { if (kanbanQueue.sending == head) kanbanChangeDone(null, "The phone couldn't send it.") }; throw failure }
            main.post { if (kanbanQueue.sending == head) kanbanSendingRequest = request }
        }
        if (!queued) kanbanChangeDone(null, "The phone is busy. Try again.")
    }
    /** The desktop answered the change on its way with [body], or refused it with [detail] when [body] is null. Main thread. */
    private fun kanbanChangeAnswered(request: String, body: JSONObject?, detail: String) {
        if (kanbanQueue.sending == null || kanbanSendingRequest != request) return
        kanbanChangeDone(body, detail)
    }
    private fun kanbanChangeDone(body: JSONObject?, detail: String) {
        kanbanSendingRequest = null
        if (body == null) kanbanRefused = kanbanQueue.refused(detail)
        else kanbanQueue.saved(desktopViews[Kanban.BOARD] as? KanbanBoard, body)?.let { desktopViews = desktopViews + (Kanban.BOARD to it); desktopErrors = desktopErrors - Kanban.BOARD }
        kanbanChanges = kanbanQueue.pending
        sendKanbanChange()
    }
    /**
     * Take back under your [message] Rem hasn't read ([RemRich.takeBackRequest]): Rem never reads it. Only once the desktop
     * agrees does it come back as [remTakenBack] for the message box; a refusal (Rem read it meanwhile) shows its reason.
     */
    fun takeBackRemMessage(message: RemMessage) {
        val (op, params) = RemRich.takeBackRequest(message, desktopViews["rem.home"] as? RemHome) ?: return
        if (!desktopAllowed) { requestError = DESKTOP_OFF; return }
        val key = DesktopViews.key(op, params)
        main.post { desktopBusy = desktopBusy + key }
        if (!enqueue { remTakeBacks[queueDesktop("desktop.action", op, params)] = message }) main.post { desktopBusy = desktopBusy - key }
    }
    /**
     * Read now beside "Waiting for more messages", in the chat or the voice panel: Rem reads every unread message at once.
     * The chat shows Rem reading the moment it's tapped and the request goes in the background; the desktop's answer
     * replaces that view, and a refusal puts the wait back with its reason. Main thread.
     */
    fun readRemNow() {
        val home = desktopViews["rem.home"] as? RemHome
        val (op, params) = RemRich.readNowRequest(home) ?: return
        if (!desktopAllowed) { requestError = DESKTOP_OFF; return }
        if (remReadingNow || home == null) return
        remHomeSent = home
        remReadingNow = true
        desktopViews = desktopViews + ("rem.home" to RemRich.readingNow(home))
        desktopBusy = desktopBusy + "rem.home"
        val queued = enqueue {
            try { readNowRequest = queueDesktop("desktop.action", op, params) }
            catch (failure: Exception) { main.post { undoReadNow(null) }; throw failure }
        }
        if (!queued) undoReadNow(null)
    }
    /**
     * Read now's [request] was refused or read nothing: the chat shows the wait again, as the desktop last sent it. With
     * no request, the one that couldn't be queued. Main thread.
     */
    private fun undoReadNow(request: String?) {
        if (!remReadingNow || (request != null && request != readNowRequest)) return
        readNowRequest = null; remReadingNow = false
        desktopBusy = desktopBusy - "rem.home"
        remHomeSent?.let { desktopViews = desktopViews + ("rem.home" to it) }
    }
    /** The chat [view] the desktop sent, as the phone shows it: Rem reading while Read now is on its way. Main thread. */
    private fun shownRemHome(request: String, view: RemHome): RemHome {
        remHomeSent = view
        if (request == readNowRequest) { readNowRequest = null; remReadingNow = false }
        return if (remReadingNow) RemRich.readingNow(view) else view
    }
    /** The chat has put [remTakenBack] back in the message box. */
    fun restoredTakenBack() { remTakenBack = null }
    /**
     * Send a Rem chat message with files already uploaded on the Rem chat file channel.
     * [onRequest] receives the request ID, which is also the message's ID in Rem's chat.
     */
    /**
     * Queues a Rem message. [screen] is text from the phone's screen for this reply only; it is sent only to a desktop
     * that advertises `screen_context`, and leaves the encrypted outbox once the desktop answers. [replyTo] is the
     * earlier message this one replies to; its ID waits in the encrypted outbox with the message. With [hold], files
     * still uploading don't stop it: the message waits on this phone as [remHeld] and goes once they have all arrived.
     * [edit] is your earlier message put back with Edit after Cancel: the desktop replaces it and sends its kept files.
     * Rem replying, or an earlier message still waiting for the desktop's answer, doesn't stop it ([RemSend]): each
     * goes in order behind the last. Only a message waiting for its files ([remHeld]) does: a new one fails with
     * [RemSend.BEHIND_HELD] rather than overtake it. [onFailed] runs on the main thread, instead of [onCommitted], when
     * it wasn't queued. [claim]: a sender that stops waiting can call the message off with it, so a message it said
     * wasn't sent never goes later.
     */
    fun sendRemMessage(text: String, fileIds: List<String>, screen: dev.raticode.mobile.voice.ScreenContext? = null,
                       replyTo: RemReference? = null, hold: Boolean = false, edit: RemRich.Edit? = null,
                       claim: SendClaim? = null, toolSource: String? = null,
                       onCommitted: () -> Unit = {}, onRequest: (String) -> Unit = {}, onFailed: () -> Unit = {}) {
        val home = desktopViews["rem.home"] as? RemHome
        // Kept files go only to a desktop that takes them, like the edit itself.
        val kept = edit?.files.orEmpty().takeIf { RemRich.editTaken(edit, home) }.orEmpty()
        if ((text.isBlank() && fileIds.isEmpty() && kept.isEmpty()) || fileIds.size + kept.size > RemSend.MAX_FILES || text.length > RemSend.MAX_CHARS) {
            main.post(onFailed); return
        }
        if (!desktopAllowed) { requestError = DESKTOP_OFF; main.post(onFailed); return }
        val params = RemRich.messageParams(text, home, screen?.let { it.app to it.text }, replyTo?.id, edit)
        val sentEdit = edit?.takeIf { params.has("replaces") || params.has("attachments_from") }
        val thread = remFiles
        main.post { desktopBusy = desktopBusy + "rem.home" }
        if (!enqueue {
            if (claim?.take() == false) { main.post { desktopBusy = desktopBusy - "rem.home" }; return@enqueue }
            try {
                // A message waiting on this phone for its files goes first. The composer stops Send once it shows, but
                // a message sent just before then would overtake it, so it comes back with the reason instead.
                if (saved.has(HeldSends.KEY)) {
                    main.post { desktopBusy = desktopBusy - "rem.home"; requestError = RemSend.BEHIND_HELD; onFailed() }
                    return@enqueue
                }
                if (hold && fileIds.isNotEmpty() && HeldSends.decide(saved.optJSONObject("files"), fileIds.distinct(), thread,
                        System.currentTimeMillis()/1000) == HeldSends.Check.Wait) {
                    val next = JournalJson.copy(saved)
                    HeldSends.hold(next, text.trim(), params, fileIds.distinct(), thread!!, replyTo?.let(::referenceJson), sentEdit?.json())
                    store.save(next); saved = next
                    // The message box clears as the waiting message appears.
                    main.post { desktopBusy = desktopBusy - "rem.home"; onCommitted() }
                    publish()
                    return@enqueue
                }
                if (fileIds.isNotEmpty()) {
                    val files = saved.getJSONObject("files")
                    for (id in fileIds.distinct()) files.getJSONObject(id).let {
                        check(it.getString("thread") == remFiles && it.getString("direction") == "upload" && it.getString("state") == "available")
                    }
                    RemRich.withFiles(params, fileIds.distinct())
                }
                val tools = toolSource?.takeIf { fileIds.isEmpty() && screen == null && edit == null && replyTo == null }
                val request = queueDesktop("desktop.action", "rem.message", params, toolSource = tools)
                remSends[request] = RemHeld(text.trim(), fileIds.distinct(), replyTo = replyTo?.takeIf { params.has("refers_to") }, edit = sentEdit)
                main.post { onCommitted(); onRequest(request) }
            } catch (failure: Exception) {
                main.post { desktopBusy = desktopBusy - "rem.home"; onFailed() }
                if (failure is LiveStorageLimit) throw failure
                publishStatus("An attachment is no longer ready. Attach it again.")
            }
        }) main.post { desktopBusy = desktopBusy - "rem.home"; onFailed() }
    }
    /**
     * Asks the desktop for the file behind a tapped link. The desktop resolves the link from the
     * named message and applies its file checks; no model runs. The tap is the download request,
     * so the offered file downloads while the sheet is open.
     */
    fun fetchLink(link: ChatLink.File, source: LinkSource) {
        val key = ChatLinks.KEY + link.destination
        if (streamed.on && desktopAllowed) {
            linkFetch = LinkFetch(key, link.name)
            val request = StreamedFiles.link(link, source)
            streamed.check(request) { info, refused ->
                val id = info?.let { streamed.addLink(key, request, it.name, it.size) }
                linkFetch?.takeIf { it.key == key }?.let { linkFetch = it.copy(fileId = id, name = info?.name ?: it.name, error = refused?.detail) }
            }
            return
        }
        val known = linkFiles[key]?.takeIf { id -> files.any { it.id == id && it.state in setOf("offered", "receiving", "available") } }
        val gate = FeatureGate.of(features.fileLinks, featuresKnown)
        linkFetch = when {
            known != null -> LinkFetch(key, link.name, known)
            !desktopAllowed -> LinkFetch(key, link.name, error = FILE_LINKS_OFF)
            gate == FeatureGate.UPDATE -> LinkFetch(key, link.name, error = FILE_LINKS_OLD)
            else -> LinkFetch(key, link.name)
        }
        if (linkFetch?.error != null) return
        // Just after reconnecting the desktop hasn't said yet whether it sends linked files: the sheet asks until it does.
        if (known == null && gate == FeatureGate.WAIT && waitForFeatures { failure ->
                val shown = linkFetch?.takeIf { it.key == key && it.fileId == null && it.error == null } ?: return@waitForFeatures
                if (failure == null) fetchLink(link, source)
                else linkFetch = shown.copy(error = if (failure == DESKTOP_OFF) FILE_LINKS_OFF else failure)
            }) return
        awaitingLink = key
        if (known != null) { if (files.firstOrNull { it.id == known }?.state == "offered") requestFile(known); return }
        val params = JSONObject().put("source", source.kind).put("message_id", source.messageId).put("href", link.destination)
        source.threadId?.let { params.put("thread_id", it) }
        source.ticket.forEach { (key, value) -> params.put(key, value) }
        if (!enqueue { queueDesktop("desktop.action", "files.link", params) }) linkFetch = LinkFetch(key, link.name, error = "The phone is busy. Try again.")
    }
    fun dismissLinkFetch() { awaitingLink = null; linkFetch = null }
    /**
     * Holds a tap that needs a desktop feature while this session's overview hasn't answered, as just after reconnecting,
     * instead of saying the computer needs an update. [retry] runs on the main thread with null once the overview has
     * answered, or with the line to show when it can't: at once when the desktop refused this session's overview read,
     * later when desktop control turns off. False when the overview already answered, so the off feature is missing.
     */
    private fun waitForFeatures(retry: (String?) -> Unit): Boolean {
        if (featuresKnown) return false
        featuresFailed?.let { retry(it); return true }
        featureWaiting.add(retry)
        // The answer may have come between the check and the add.
        if (featuresKnown) releaseFeatureWaits(null) else featuresFailed?.let(::releaseFeatureWaits)
        return true
    }
    private fun releaseFeatureWaits(failure: String?) {
        val waiting = generateSequence { featureWaiting.poll() }.toList()
        if (waiting.isNotEmpty()) main.post { waiting.forEach { it(failure) } }
    }
    /**
     * Fetches a picture a message links to without a tap, once per session, so it shows as a thumbnail and opens with
     * the message's other pictures. The desktop applies the same checks as for a tapped link. Skipped while this phone
     * can't ask (no connection, Use Raticode from this phone off, or a desktop without file links); a later call retries.
     */
    fun autoFetchLink(link: ChatLink.File, source: LinkSource, size: Long) {
        val key = ChatLinks.KEY + link.destination
        if (streamed.on && desktopAllowed) {
            // Its thumbnail follows at once; a file the desktop won't send says why when tapped.
            if (linkAuto.add(key)) StreamedFiles.link(link, source).let { request ->
                streamed.check(request) { info, refused ->
                    if (info != null) streamed.preview(streamed.addLink(key, request, info.name, info.size))
                    else if (refused?.code == "offline") linkAuto.remove(key) else linkRefusals = linkRefusals + key
                }
            }
            return
        }
        if (size > FileTransfers.MAX_FILE || !linkAuto.add(key)) return
        if (!enqueue {
            if (connection == null || !desktopAllowed || !features.fileLinks) { linkAuto.remove(key); return@enqueue }
            linkFiles[key]?.let { id ->
                val file = saved.optJSONObject("files")?.optJSONObject(id)
                if (file != null && file.getString("state") in setOf("offered", "receiving", "available")) {
                    main.post { storedLinks = storedLinks + (key to id) }
                    if (file.getString("state") == "offered") queue("file.request", file.getString("thread"), JSONObject().put("file_id", id))
                    return@enqueue
                }
            }
            if (desktopRequests.values.any { it.first == key }) return@enqueue
            val params = JSONObject().put("source", source.kind).put("message_id", source.messageId).put("href", link.destination)
            source.threadId?.let { params.put("thread_id", it) }
            source.ticket.forEach { (name, value) -> params.put(name, value) }
            queueDesktop("desktop.action", "files.link", params)
        }) linkAuto.remove(key)
    }
    /**
     * Downloads a file the user opened in the file explorer, or reuses a copy of it as it is now, which also opens
     * offline. The desktop checks the project, the path and the file before it offers it; older explorer copies,
     * then older fetched attachments, are removed first when the phone's file space would pass its budget.
     */
    fun openExplorerFile(projectId: String, path: String, size: Long?, modified: String) {
        val fetch = FileExplorer.Fetch(projectId, path, FileExplorer.name(path))
        if (streamed.on && desktopAllowed) {
            explorerFetch = fetch
            val request = StreamedFiles.explorer(projectId, path)
            streamed.check(request) { info, refused ->
                val id = info?.let { streamed.add(request, it.name, it.size) }
                explorerFetch?.takeIf { it.key == fetch.key }?.let { explorerFetch = it.copy(fileId = id, error = refused?.detail) }
            }
            return
        }
        if (size != null && size > FileTransfers.MAX_FILE) { explorerFetch = fetch.copy(error = FileExplorer.TOO_LARGE); return }
        explorerFetch = fetch; awaitingExplorer = fetch.key
        fun failed(message: String) = main.post { if (explorerFetch?.key == fetch.key) explorerFetch = explorerFetch?.copy(error = message) }
        if (!enqueue {
            FileExplorer.copy(saved, projectId, path, size, modified)?.let { id ->
                main.post { if (explorerFetch?.key == fetch.key) explorerFetch = explorerFetch?.copy(fileId = id) }
                val file = saved.getJSONObject("files").getJSONObject(id)
                if (file.getString("state") == "offered" && connection != null) queue("file.request", file.getString("thread"), JSONObject().put("file_id", id))
                return@enqueue
            }
            when {
                connection == null -> { failed(FileExplorer.OFFLINE); return@enqueue }
                !desktopAllowed -> { failed(FileExplorer.OFF); return@enqueue }
                // Just after connecting the desktop hasn't said yet whether it takes opens.
                !features.fileExplorer && !explorerKnown -> { explorerWaiting = fetch; return@enqueue }
                !features.fileExplorer -> { failed(FileExplorer.UPDATE_DESKTOP); return@enqueue }
            }
            if (desktopRequests.values.any { it.first == FileExplorer.KEY + fetch.key }) return@enqueue
            val next = JournalJson.copy(saved)
            val removed = RemAttachments.evictions(next, (size ?: 0).coerceAtLeast(0), storage.limit, FileExplorer.files(next))
            if (removed.isNotEmpty()) {
                removed.forEach { transfers.remove(next, it) }
                RemAttachments.forget(next, removed); FileExplorer.forget(next, removed)
                store.save(next); saved = next; publish(); transfers.cleanup(saved)
            }
            queueDesktop("desktop.action", FileExplorer.OPEN, FileExplorer.openParams(fetch))
        }) explorerFetch = fetch.copy(error = "The phone is busy. Try again.")
    }
    fun dismissExplorerFetch() { awaitingExplorer = null; explorerWaiting = null; explorerFetch = null }
    /** Stores which download holds an opened explorer file and starts it once its offer is here. */
    private fun receiveExplorerFile(state: JSONObject, key: String, body: JSONObject?, detail: String?) {
        val fetchKey = key.removePrefix(FileExplorer.KEY)
        val project = fetchKey.substringBefore('\n'); val path = fetchKey.substringAfter('\n')
        val id = body?.optString("file_id")?.takeIf { runCatching { java.util.UUID.fromString(it).toString() == it }.getOrDefault(false) }
        if (id != null) {
            FileExplorer.remember(state, project, path, id, body.optLong("size"), body.optString("modified").take(40))
            if (awaitingExplorer == fetchKey) linkDownloads.add(id)
        }
        main.post {
            explorerFetch?.takeIf { it.key == fetchKey }?.let { shown ->
                explorerFetch = if (id != null) shown.copy(fileId = id, error = null)
                    else shown.copy(error = detail?.ifBlank { null } ?: "Your computer couldn't send this file.")
            }
        }
    }
    /**
     * Fetches a file attached to one of the user's messages in Rem's chat from the desktop, for a message sent from
     * the desktop window or after this phone's own copy is gone. The desktop offers its stored copy on Rem's file
     * channel and the phone downloads it like any file, checked for size and SHA-256. Older fetched copies are
     * removed first when they would pass the storage limit.
     */
    fun fetchAttachment(messageId: String, attachment: RemFile, auto: Boolean = false) {
        if (attachment.id.isBlank() || attachment.id.length > 128 || messageId.isBlank() || messageId.length > 200) return
        val key = RemAttachments.KEY + attachment.id
        if (streamed.on && desktopAllowed) {
            val request = StreamedFiles.attachment(messageId, attachment.id)
            attachmentFetches = attachmentFetches + (attachment.id to RemAttachments.Fetch.Asking)
            streamed.check(request) { info, refused ->
                if (info != null) streamed.preview(streamed.addAttachment(attachment.id, request, attachment.name, info.size))
                val later = auto && refused?.code == "offline"
                if (later) attachmentsOffline.add(attachment.id)
                attachmentFetches = if (refused == null || later) attachmentFetches - attachment.id
                    else attachmentFetches + (attachment.id to RemAttachments.failure(refused.code, refused.detail))
            }
            return
        }
        if (!enqueue {
            if (!desktopAllowed || connection == null) return@enqueue
            // Just after connecting the desktop hasn't said yet whether it takes fetches.
            if (!features.attachmentFiles) { attachmentWaiting[attachment.id] = messageId to attachment; return@enqueue }
            // Already fetched, or offered and waiting for its download to start.
            RemAttachments.fileFor(saved, attachment.id)?.let { id -> saved.optJSONObject("files")?.optJSONObject(id) }?.let { file ->
                when (file.getString("state")) {
                    "available", "receiving" -> return@enqueue
                    "offered" -> { queue("file.request", file.getString("thread"), JSONObject().put("file_id", file.getString("file_id"))); return@enqueue }
                }
            }
            if (desktopRequests.values.any { it.first == key }) return@enqueue
            val next = JournalJson.copy(saved)
            val removed = RemAttachments.evictions(next, attachment.size.coerceAtLeast(0), storage.limit, FileExplorer.files(next))
            if (removed.isNotEmpty()) {
                removed.forEach { transfers.remove(next, it) }
                RemAttachments.forget(next, removed); FileExplorer.forget(next, removed)
                store.save(next); saved = next; publish(); transfers.cleanup(saved)
            }
            main.post { attachmentFetches = attachmentFetches + (attachment.id to RemAttachments.Fetch.Asking) }
            queueDesktop("desktop.action", RemAttachments.OP, JSONObject().put("message_id", messageId).put("file_id", attachment.id))
        }) main.post { attachmentFetches = attachmentFetches - attachment.id }
    }
    /** Stores which download holds an attachment and starts it once its offer is here; the offer usually comes first. */
    private fun receiveAttachment(state: JSONObject, attachment: String, body: JSONObject?, code: String, detail: String) {
        val id = body?.optString("file_id")?.takeIf { runCatching { java.util.UUID.fromString(it).toString() == it }.getOrDefault(false) }
        if (id != null) { RemAttachments.remember(state, attachment, id); linkDownloads.add(id) }
        val failed = if (id == null) RemAttachments.failure(code, detail) else null
        main.post { attachmentFetches = if (failed == null) attachmentFetches - attachment else attachmentFetches + (attachment to failed) }
    }
    /** Fetches a picture or video attachment once per session without a tap, so its preview can show. */
    fun autoFetchAttachment(messageId: String, attachment: RemFile) {
        if (attachmentAuto.add(attachment.id)) fetchAttachment(messageId, attachment, auto = true)
    }
    private fun receiveLinkFile(key: String, body: JSONObject?, detail: String?) {
        val id = body?.optString("file_id")?.takeIf { runCatching { java.util.UUID.fromString(it).toString() == it }.getOrDefault(false) }
        val name = body?.optString("name").orEmpty().take(160)
        if (id != null) { linkFiles[key] = id; if (awaitingLink == key || key in linkAuto) linkDownloads.add(id) }
        val auto = key in linkAuto
        main.post {
            if (id != null) storedLinks = storedLinks + (key to id) else if (auto) linkRefusals = linkRefusals + key
            linkFetch?.takeIf { it.key == key }?.let { shown ->
                linkFetch = if (id != null) shown.copy(fileId = id, name = name.ifBlank { shown.name }, error = null)
                    else shown.copy(error = detail?.ifBlank { null } ?: "Your desktop couldn't send this file.")
            }
        }
    }
    /** Downloads a tapped link's file once its offer is stored. The offer may arrive before or after the result. */
    private fun startLinkDownloads() {
        if (linkDownloads.isEmpty()) return
        val files = saved.optJSONObject("files") ?: return
        for (id in linkDownloads.toList()) {
            val file = files.optJSONObject(id) ?: continue
            linkDownloads.remove(id)
            if (file.getString("direction") == "download" && file.getString("state") == "offered")
                queue("file.request", file.getString("thread"), JSONObject().put("file_id", id))
        }
    }
    /** Ask the desktop for a web image shown in a message. */
    fun requestImage(url: String) {
        if (!mediaProxy || !ChatImages.fetchable(url) || !imageRequested.add(url)) return
        images = images + (url to ChatImage.Loading)
        imageQueue.add(url)
    }
    private fun pumpImages() {
        if (!features.media || !desktopAllowed) return
        while (desktopRequests.values.count { it.first.startsWith(ChatImages.KEY) } < 2) {
            val url = imageQueue.poll() ?: return
            queueDesktop("desktop.read", "media.image", JSONObject().put("url", url))
        }
    }
    private fun receiveImage(url: String, body: JSONObject?) {
        val bitmap = body?.let { runCatching { ChatImages.decode(it) }.getOrNull() }
        main.post {
            var next = images + (url to (bitmap?.let { ChatImage.Ready(it) } ?: ChatImage.Failed))
            // Keep recent images only; an evicted one is fetched again when shown.
            while (next.size > ChatImages.CACHE) next.keys.first().let { old -> next = next - old; imageRequested.remove(old) }
            images = next
        }
    }
    /**
     * Asks for the thumbnails of a message's files before it scrolls into view ([NearbyThumbnails]), so a long chat loads
     * them where the user reads instead of all at once. Nothing happens with a desktop that would send whole files for it.
     */
    fun showSoon(message: RemMessage) {
        if (!streamed.on || !connected) return
        showReplies(message.files)
        message.files.forEach { if (streamed.holds(it.id)) streamed.preview(it.id) }
        message.attachments.forEach { file ->
            if (files.none { it.id == (attachmentCopies[file.id] ?: file.id) && FileTransfers.holds(it.direction, it.state) }) autoFetchAttachment(message.id, file)
        }
        if (message.linkedFiles.isNotEmpty()) LinkSource.of("rem", null, message.id)?.let { source -> message.linkedFiles.forEach { autoFetchLink(it.link, source, it.size) } }
    }
    /** Lists the files of Rem's replies that this desktop sends through file streams. */
    fun showReplies(files: List<RemFile>) {
        if (streamed.on) files.forEach { file -> file.reply?.let { streamed.add(StreamedFiles.reply(it), file.name, file.size, file.id) } }
    }
    /** Downloads a picture or video on one of Rem's replies once, so its preview can show without a tap. */
    fun autoDownload(id: String) {
        if (files.firstOrNull { it.id == id }?.let { it.direction == "download" && it.state == "offered" } != true) return
        if (mediaDownloads.add(id)) requestFile(id)
    }
    /** Makes the inline preview of a downloaded picture or video, off the main thread and in memory only. */
    fun requestMediaPreview(id: String) {
        if (streamed.holds(id)) return streamed.preview(id)
        val file = files.firstOrNull { it.id == id && FileTransfers.holds(it.direction, it.state) } ?: return
        val kind = ChatMedia.kind(file.name) ?: return
        if (!mediaRequested.add(id)) return
        storedPreviews = storedPreviews + (id to MediaPreview.Loading)
        readMedia(id) { bytes ->
            mediaWorker.execute {
                val preview = try { bytes?.let { runCatching { ChatMedia.preview(kind, it) }.getOrNull() } } finally { bytes?.fill(0) }
                main.post {
                    var next = storedPreviews + (id to (preview ?: MediaPreview.Failed))
                    // Keep recent previews only; an evicted one is made again when shown.
                    while (next.size > ChatMedia.CACHE) next.keys.first().let { old -> next = next - old; mediaRequested.remove(old) }
                    storedPreviews = next
                }
            }
        }
    }
    /** The start of a stored text file, or null when it can't be read or isn't text. */
    fun readText(id: String, onReady: (TextPreview?) -> Unit) = readTextUpTo(id, FileKinds.TEXT_PREVIEW_BYTES, onReady)
    /** The start of a stored HTML file, for its page preview, or null when it can't be read or isn't text. */
    fun readPage(id: String, onReady: (TextPreview?) -> Unit) = readTextUpTo(id, FileKinds.HTML_PREVIEW_BYTES, onReady)
    private fun readTextUpTo(id: String, limit: Int, onReady: (TextPreview?) -> Unit) = readStart(id, limit) { bytes, more ->
        mediaWorker.execute {
            val text = try { bytes?.let { FileKinds.previewText(it, limit) } } finally { bytes?.fill(0) }
            main.post { onReady(text?.let { if (more) it.copy(truncated = true) else it }) }
        }
    }
    /** The first [limit] bytes of a file, or all of a stored one, and whether a streamed file has more. */
    private fun readStart(id: String, limit: Int, onReady: (ByteArray?, Boolean) -> Unit) {
        if (streamed.holds(id)) streamed.start(id, limit, onReady) else readMedia(id) { onReady(it, false) }
    }
    /** A picture at viewing size, or null when it can't be read. */
    fun openImage(id: String, onReady: (android.graphics.Bitmap?) -> Unit) {
        if (streamed.holds(id)) return streamed.picture(id, onReady)
        readMedia(id) { bytes ->
            mediaWorker.execute {
                val bitmap = try { bytes?.let { runCatching { ChatMedia.decodeImage(it, ChatMedia.FULL_SIDE) }.getOrNull() } } finally { bytes?.fill(0) }
                main.post { onReady(bitmap) }
            }
        }
    }
    /** A video or sound for the in-app player, which closes it. A streamed one plays while it loads. */
    fun openMedia(id: String, onReady: (android.media.MediaDataSource?) -> Unit) {
        if (streamed.holds(id)) streamed.source(id, onReady) else readMedia(id) { onReady(it?.let(::BytesSource)) }
    }
    /** A picture for the file viewer, which plays small animated ones. */
    fun openDrawable(id: String, onReady: (android.graphics.drawable.Drawable?) -> Unit) {
        val animated = files.firstOrNull { it.id == id }?.let { it.streamed && it.size > ANIMATED } != true
        if (!animated) return openImage(id) { bitmap -> onReady(bitmap?.let { android.graphics.drawable.BitmapDrawable(getApplication<Application>().resources, it) }) }
        readStart(id, ANIMATED) { bytes, _ -> mediaWorker.execute {
            val drawn = try { bytes?.let { runCatching { ChatMedia.drawable(it) }.getOrNull() } } finally { bytes?.fill(0) }
            // A type this phone can't decode, such as SVG, comes drawn from the desktop.
            if (drawn == null && streamed.holds(id)) openImage(id) { bitmap -> onReady(bitmap?.let { android.graphics.drawable.BitmapDrawable(getApplication<Application>().resources, it) }) }
            else main.post { onReady(drawn) }
        } }
    }
    /** A PDF to draw pages from. Only the parts of a streamed one that show are read. */
    fun openPdf(id: String, onReady: (PdfSource?) -> Unit) {
        if (streamed.holds(id)) streamed.descriptor(getApplication(), id) { onReady(it?.let(PdfSource::Open)) } else readMedia(id) { onReady(it?.let(PdfSource::Bytes)) }
    }
    /** A whole text file, or null when it isn't text or is past [FileKinds.WHOLE_TEXT]. */
    fun readWholeText(id: String, onReady: (String?) -> Unit) = readTextUpTo(id, FileKinds.WHOLE_TEXT) { onReady(it?.takeIf { text -> !text.truncated }?.text) }
    /**
     * The verified bytes of a stored file (a finished download or this phone's own upload) for the in-app player
     * and previews, delivered on the main thread.
     * The caller zeroes them when playback ends.
     */
    private fun readMedia(id: String, onReady: (ByteArray?) -> Unit) {
        if (!enqueue {
            val bytes = runCatching { transfers.read(saved, id) }.getOrNull()
            main.post { onReady(bytes) }
        }) onReady(null)
    }
    /** Rem's chat or voice mode is on screen, so an alert would repeat what the user sees. */
    private fun remShown() = voiceActive || (userSees && desktopScreen?.first == "rem.home")
    /** Updates which runs are this phone's from a full answer about Rem's tasks, saved with the received event. */
    private fun receiveProgress(state: JSONObject, home: RemHome) {
        val claims = TaskProgress.load(state)
        val next = TaskProgress.claim(claims, home, System.currentTimeMillis())
        if (next != claims) TaskProgress.save(state, next)
        progressRuns = TaskProgress.running(next, home)
        progressConfirmed()
    }
    /** A read has just confirmed [progressRuns], so the notification can show them. */
    private fun progressConfirmed() {
        progressFresh = if (progressRuns.isEmpty()) 0 else android.os.SystemClock.elapsedRealtime()
        val app = getApplication<Application>()
        val frame = if (backgroundEnabled) TaskProgress.frame(progressRuns, TaskNotification.showWords(app)) else null
        if (frame != null) TaskNotification.post(app, frame) else if (TaskNotification.showing) TaskNotification.clear(app)
    }
    /** Without the desktop the phone can't say the task is still running, so it stops claiming it. A later read brings it back. */
    private fun expireProgress() {
        if (progressFresh == 0L || android.os.SystemClock.elapsedRealtime() - progressFresh < PROGRESS_STALE) return
        progressRuns = emptyList(); progressFresh = 0
        TaskNotification.clear(getApplication())
    }
    /** The user dismissed the notification. The runs it showed stay out of it, even after a restart. */
    fun hideTaskProgress() { enqueue {
        val app = getApplication<Application>()
        val runs = TaskNotification.shownRuns
        progressRuns = progressRuns.filterNot { it.id in runs }
        TaskNotification.clear(app)
        if (runs.isEmpty() || locked) return@enqueue
        val next = JournalJson.copy(saved)
        TaskProgress.save(next, TaskProgress.hide(TaskProgress.load(next), runs))
        store.save(next); saved = next
        progressConfirmed()
    } }
    /** Asks the desktop for Rem's new messages since the saved position, while Rem's alerts are on. */
    private fun readNotices() {
        val app = getApplication<Application>()
        if (!RemNotifications.active(app)) return
        if (RemNotifications.takeBaseline(app) && (saved.has(NOTICE_CURSOR) || saved.has(NOTICE_MARK) || saved.has(NOTICE_ROUNDS))) {
            val next = JournalJson.copy(saved).apply { remove(NOTICE_CURSOR); remove(NOTICE_MARK); remove(NOTICE_ROUNDS) }
            store.save(next); saved = next
        }
        val include = RemAlertRules.sendable(RemNotifications.include(app), features.remNoticesWorkflow)
        noticeSettling = if (features.remNoticesFilter) RemNotifications.settling(app).filter { it in include } else emptyList()
        queueDesktop("desktop.read", "rem.notices", RemNoticeText.readParams(if (saved.has(NOTICE_CURSOR)) saved.getLong(NOTICE_CURSOR) else null,
            features.remNoticesFilter, include, saved.optString(NOTICE_MARK)))
    }
    /**
     * Saves the new position with the received event, then alerts. A read made before the position was
     * reset only sets it: the user just turned alerts on and shouldn't get older messages.
     */
    private fun receiveNotices(state: JSONObject, body: JSONObject) {
        val read = runCatching { RemNoticeText.parse(body) }.getOrNull() ?: return
        val known = state.has(NOTICE_CURSOR)
        state.put(NOTICE_CURSOR, read.cursor)
        // Without a mark this read carried no filter, so a switch turned on later starts from the desktop's current place.
        if (read.mark.isNotEmpty()) state.put(NOTICE_MARK, read.mark) else state.remove(NOTICE_MARK)
        if (read.more) nextNotices = 0
        val app = getApplication<Application>()
        val settling = RemNotifications.settling(app)
        // A switch stays settling through a backlog read in several parts, so nothing it finds from before alerts.
        if (!read.more && noticeSettling.isNotEmpty()) { RemNotifications.settled(app, noticeSettling); noticeSettling = emptyList() }
        if (!known) return
        val rounds = state.optJSONArray(NOTICE_ROUNDS)
        val seen = (0 until (rounds?.length() ?: 0)).map { rounds!!.getString(it) }
        val incoming = RemAlertRules.incoming(read, RemNotifications.include(app), seen, remShown(), settling)
        if (incoming.rounds != seen) state.put(NOTICE_ROUNDS, JSONArray(incoming.rounds))
        RemNotifications.post(app, incoming.notices, incoming.skipped, incoming.dropped)
    }
    /**
     * Sends a reply typed into Rem's alert, like one sent from Rem's chat. It waits in the encrypted outbox until
     * the phone reaches the desktop; with the app closed, the link stays up for [ALERT_REPLY_MILLIS] so the reply
     * and a quick answer get through. Before this session's first connection report the phone can't know whether the
     * desktop allows Rem from this phone, so it sends and the desktop decides. [onSaved] runs once the reply is in
     * the outbox or has been refused, so the receiver can let Android end the process.
     */
    fun replyToRem(text: String, onSaved: () -> Unit = {}) {
        val body = text.trim()
        if (body.isEmpty() || body.length > RemAlertRules.REPLY_LIMIT) { onSaved(); return }
        val app = getApplication<Application>()
        if (!enqueue {
            try {
                when {
                    locked || !saved.has("peer") -> RemNotifications.note(app, "Not sent. Open Raticode and pair it with your desktop.")
                    desktopKnown && !desktopAllowed -> RemNotifications.note(app, "Not sent. Turn on Use Raticode from this phone in desktop Paired devices.")
                    else -> {
                        val request = queueDesktop("desktop.action", "rem.message", JSONObject().put("body", body))
                        alertReplies.add(request)
                        replyUntil = android.os.SystemClock.elapsedRealtime() + ALERT_REPLY_MILLIS
                        if (connection == null) { reconnect = true; nextConnect = 0; failures = 0 }
                    }
                }
            } catch (failure: LiveStorageLimit) {
                RemNotifications.note(app, "Not sent. Raticode's storage on this phone is full; open Raticode to free space.")
                throw failure
            } catch (failure: Exception) {
                // Nobody sees in-app status while replying from a notification.
                if (!reachesSyncLoop(failure)) RemNotifications.note(app, "Not sent. Open Raticode to check what went wrong.")
                throw failure
            } finally { onSaved() }
        }) { RemNotifications.note(app, "Not sent. Raticode is busy; try again in a moment."); onSaved() }
    }
    /** Closes the link an alert reply opened once its time is up, unless something else still needs it. */
    private fun endAlertReply() {
        if (replyUntil == 0L || android.os.SystemClock.elapsedRealtime() < replyUntil) return
        replyUntil = 0
        if (reconnect) leaveIfUnused()
    }
    /**
     * Tidies dictated words on the desktop with the model chosen in its Settings. Never fails: when tidying is off,
     * the desktop isn't connected, is slow or refuses, the words come back as heard with the reason. The words go
     * end-to-end encrypted and leave the phone's queue as soon as the desktop answers that it started.
     */
    suspend fun tidyVoice(text: String, wait: Long = VoiceTidy.WAIT_MS): TidyResult {
        val heard = text.trim().take(dev.raticode.mobile.data.LongText.MAX_CHARS)
        if (heard.isEmpty()) return TidyResult(heard, false, "Nothing was heard.")
        // Never cut: words past the desktop's limit would be lost. Long dictation stays as heard and goes as a file.
        VoiceTidy.tooLong(heard)?.let { return it }
        if (!features.voiceTidy || !desktopAllowed) return TidyResult(heard, false, VoiceTidy.OFF)
        if (!connected) return TidyResult(heard, false, VoiceTidy.OFFLINE)
        val answer = kotlinx.coroutines.CompletableDeferred<TidyResult>()
        val queued = kotlinx.coroutines.CompletableDeferred<Boolean>()
        val request = java.util.concurrent.atomic.AtomicReference<String?>()
        if (!enqueue {
            runCatching { queueDesktop("desktop.action", VoiceTidy.KEY, JSONObject().put("text", heard)) }.getOrNull()?.let {
                request.set(it); tidyWaiters[it] = heard to answer
            }
            queued.complete(request.get() != null)
        }) return TidyResult(heard, false, VoiceTidy.BUSY)
        return try {
            kotlinx.coroutines.withTimeoutOrNull(wait) {
                if (!queued.await()) TidyResult(heard, false, VoiceTidy.BUSY) else answer.await()
            } ?: TidyResult(heard, false, VoiceTidy.SLOW)
        } finally {
            // Runs after the block above on the same queue, so the request is known. A late answer is dropped.
            enqueue { request.get()?.let { tidyWaiters.remove(it); desktopRequests.remove(it); desktopParts.drop(it) } }
        }
    }
    /** `pending` means the model is working; the tidied words follow as a second result for the same request. */
    private fun receiveTidy(request: String, payload: JSONObject) {
        if (!payload.getBoolean("ok")) {
            desktopRequests.remove(request); desktopParts.drop(request)
            tidyWaiters.remove(request)?.let { (heard, answer) ->
                answer.complete(TidyResult(heard, false, payload.optString("detail").ifBlank { "Your desktop didn't tidy this." }.take(300)))
            }
            return
        }
        val body = desktopParts.add(request, payload) ?: return
        if (body.optBoolean("pending")) return
        desktopRequests.remove(request)
        tidyWaiters.remove(request)?.let { (heard, answer) -> answer.complete(VoiceTidy.parse(heard, body)) }
    }
    /** [named] sees the request's ID before it goes out, so an answer can never arrive before the caller knows it. */
    private fun queueDesktop(type: String, op: String, params: JSONObject, pictureDraft: String? = null,
                             pictureResult: ((String?) -> Unit)? = null, requestId: String? = null, toolSource: String? = null, named: (String) -> Unit = {}): String {
        check(!locked && !stopped)
        val request = requestId ?: java.util.UUID.randomUUID().toString()
        desktopRequests[request] = DesktopViews.key(op, params) to (type == "desktop.action")
        named(request)
        commits.afterCommit {
            val event = try {
                val (next, queued) = LiveJournal.prepare(saved, type, null, JSONObject().put("op", op).put("params", params), request)
                // Replace the reviewed draft only in the write that queues its replacement.
                if (pictureDraft != null && !RemPictureDraft.remove(next, pictureDraft)) {
                    desktopRequests.remove(request)
                    main.post { pictureResult?.invoke("This draft is no longer available.") }
                    return@afterCommit
                }
                TaskProgress.note(next, op, params, request, System.currentTimeMillis())
                store.save(next)
                saved = next
                queued
            } catch (failure: Exception) {
                desktopRequests.remove(request)
                if (pictureResult != null) main.post {
                    pictureResult(if (failure is LiveStorageLimit) failure.message ?: "Protected storage is full."
                        else "The phone couldn't save your picture. Try again.")
                }
                throw failure
            }
            if (pictureResult != null) main.post { pictureResult(null) }
            publish()
            if (type == "desktop.read" && op == Rems.READ) pictureReplay.reading(request)
            if (!pictureReplay.hold(event)) {
                if (toolSource != null) offerPhoneTools(request, toolSource, params.getString("body"))
                connection?.send(event)
            }
        }
        return request
    }
    /** You changed the text in Rem's message box from [before] to [after]: maybe tell the desktop you are typing. */
    fun remTyped(before: String, after: String) { if (remTypingTaken() && typing.edited(before, after)) sendRemTyping(dictating = false) }
    /** Voice mode looked at its microphone: while [listening], tell the desktop you are dictating, about every 2 s. */
    fun remDictating(listening: Boolean) { if (remTypingTaken() && typing.heard(listening)) sendRemTyping(dictating = true) }
    /** Only a desktop whose Rem chat says it takes the signal gets it; an older one would refuse the unknown op. */
    private fun remTypingTaken() = connected && desktopAllowed && (desktopViews["rem.home"] as? RemHome)?.typing == true
    /**
     * Fire-and-forget: nothing shows if it can't go, and its answer is dropped. It never waits in a busy queue or for a
     * connection, since a late signal would only make Rem wait longer.
     */
    private fun sendRemTyping(dictating: Boolean) {
        if (stopped) return
        commands.offer { runCatching { if (connection != null && desktopAllowed && !locked) queueDesktop("desktop.action", RemTyping.OP, RemTyping.params(dictating)) } }
    }
    private fun refuseRem(message: RemSend.Queued, detail: String, sent: RemHeld?) {
        // An edit's kept files already belong to the desktop. Retry only the phone's own uploads.
        val original = if (sent == null) message else message.copy(fileIds = sent.fileIds)
        val unsent = RemUnsent(original, detail.ifBlank { "Your desktop didn't take this message." }, sent?.replyTo, sent?.edit)
        main.post { remUnsent = remUnsent + (message.id to unsent) }
    }
    /** Forgets only the message sent again or moved back into the message box. */
    fun dismissRemUnsent(request: String) { remUnsent = remUnsent - request }
    /**
     * A message the phone couldn't queue while the next draft was already in the message box. It waits in Rem's chat
     * with Try again and Edit, after the messages already sent and before any sent later.
     */
    internal fun keepRemUnsent(held: RemHeld, detail: String) {
        val after = (remQueued.map { it.sequence } + remUnsent.values.map { it.message.sequence }).maxOrNull() ?: 0L
        val message = RemSend.Queued(java.util.UUID.randomUUID().toString(), held.text, held.fileIds, held.replyTo?.id, after + 1)
        remUnsent = remUnsent + (message.id to RemUnsent(message, detail, held.replyTo, held.edit))
    }
    /** Drops queued polling reads of [ops]; an older desktop would close the session on an op it doesn't know. */
    private fun dropQueuedReads(state: JSONObject, ops: Set<String>): Boolean {
        return Outbox.drop(state) { it.optString("type") == "desktop.read" && it.optJSONObject("payload")?.optString("op").orEmpty() in ops }
    }
    /** Shows only [levels]; the desktop filters, so the log starts again from its newest entries. */
    fun setLogLevels(levels: Set<String>) {
        val chosen = levels.filter { it in DeveloperLog.LEVELS.map { l -> l.first } }.toSet().ifEmpty { DeveloperLog.DEFAULT_LEVELS }
        enqueue { logLevels = chosen; restartLog() }
    }
    val developerLogLevels get() = logLevels
    /** Forgets what the phone holds of the desktop's log and reads its newest entries again. */
    fun reloadLog() { enqueue { restartLog() } }
    private fun restartLog() {
        logCursor = null; logHeld = emptyList(); logRequest = null; nextDesktop = 0
        main.post { developerLog = emptyList(); developerLogSkipped = false; desktopErrors = desktopErrors - DeveloperLog.OP }
    }
    private fun receiveLog(request: String, body: JSONObject) {
        // An answer to a read made before the levels changed belongs to the old view.
        if (request != logRequest) return
        val page = DeveloperLog.parse(body)
        logHeld = DeveloperLog.merge(logHeld, page)
        logCursor = page.cursor ?: logCursor
        if (page.more) nextDesktop = 0
        val entries = logHeld
        main.post {
            developerLog = entries; developerLogInfo = page; if (page.reset) developerLogSkipped = false
            if (page.skipped) developerLogSkipped = true
            desktopErrors = desktopErrors - DeveloperLog.OP; desktopViews = desktopViews + (DeveloperLog.OP to page)
        }
    }
    fun requestPreview(url: String) {
        if (!richResults || !ChatImages.fetchable(url) || !previewRequested.add(url)) return
        previews = previews + (url to ChatPreview.Loading)
        previewQueue.add(url)
        enqueue { pumpPreviews() }
    }
    private fun pumpPreviews() {
        if (!features.richResults || !desktopAllowed) return
        while (desktopRequests.values.count { it.first.startsWith(ChatPreviews.KEY) } < 3) {
            val url = previewQueue.poll() ?: return
            queueDesktop("desktop.read", "media.preview", JSONObject().put("url", url))
        }
    }
    /** Applies a `rem.draft` delta. A gap or a new attempt starts over from the whole draft on the next read. */
    private fun applyDraft(delta: RemDraftDelta) {
        replyDraft = RemRich.applyDraft(replyDraft, delta)
        if (!delta.replying) { homeReplying = false; nextDesktop = 0 }
        val shown = replyDraft.text
        main.post { remDraft = shown }
    }
    private fun receivePreview(url: String, body: JSONObject?) {
        val preview = body?.let { runCatching { ChatPreviews.parse(it) }.getOrNull() }
        main.post {
            var next = previews + (url to (preview?.let { ChatPreview.Ready(it) } ?: ChatPreview.Failed))
            while (next.size > ChatPreviews.CACHE) next.keys.first().let { old -> next = next - old; previewRequested.remove(old) }
            previews = next
        }
    }
    private fun pendingDesktop(op: String, params: JSONObject): Boolean {
        val outbox = saved.optJSONArray("outbox") ?: return false
        val key = DesktopViews.key(op, params)
        return (0 until outbox.length()).any { JSONObject(outbox.getString(it)).let { e ->
            e.optString("type") == "desktop.read" && e.getJSONObject("payload").let { p -> DesktopViews.key(p.optString("op"), p.optJSONObject("params") ?: JSONObject()) == key }
        } }
    }
    /** Reassembles a result's parts; the body is parsed only once complete. */
    private fun receiveDesktop(state: JSONObject, request: String, payload: JSONObject, pending: JSONArray? = state.optJSONArray("outbox")) {
        val known = desktopRequests[request] ?: (state.optJSONArray("outbox") ?: JSONArray()).let { outbox ->
            // After a restart, the replayed request in the journal names its screen.
            (0 until outbox.length()).map { JSONObject(outbox.getString(it)) }.firstOrNull { it.optString("request_id") == request }
                ?.let { e -> e.getJSONObject("payload").let { p -> DesktopViews.key(p.getString("op"), p.getJSONObject("params")) to (e.getString("type") == "desktop.action") } }
                ?.also { desktopRequests[request] = it }
        } ?: return
        val (key, action) = known
        if (action && key == Rems.READ) pictureReplay.answered(request)
        // A copy of a phone ticket counts only once the computer says it made the ticket.
        phoneCopyRequests.remove(request)?.let { phoneCopyAnswered(it, payload.getBoolean("ok")) }
        // The outbox still has the original sequence and words, even after a restart.
        val sent = remSends.remove(request)
        if (action && key == "rem.home" && !payload.getBoolean("ok")) {
            RemSend.queuedMessage(pending, request)?.let { refuseRem(it, payload.optString("detail"), sent) }
        }
        // Taken back: its words, files and quote go back in the message box. A refusal shows below, like any action's.
        remTakeBacks.remove(request)?.let { taken -> if (payload.getBoolean("ok")) main.post { remTakenBack = taken } }
        if (alertReplies.remove(request) && !payload.getBoolean("ok")) {
            val detail = payload.optString("detail").ifBlank { "Your desktop didn't take this reply." }
            RemNotifications.note(getApplication(), "Not sent: $detail Open Rem's chat to try again.")
        }
        if (key == "rem.notices") {
            if (!payload.getBoolean("ok")) { desktopRequests.remove(request); desktopParts.drop(request); return }
            val body = desktopParts.add(request, payload) ?: return
            desktopRequests.remove(request); receiveNotices(state, body); return
        }
        if (key == VoiceTidy.KEY) { receiveTidy(request, payload); return }
        // Nothing waits on the typing signal's answer, and a refusal shows nothing.
        if (key == RemTyping.OP) { desktopRequests.remove(request); desktopParts.drop(request); return }
        if (key == DeveloperLog.OP && payload.getBoolean("ok")) {
            val body = desktopParts.add(request, payload) ?: return
            desktopRequests.remove(request); receiveLog(request, body); return
        }
        if (key.startsWith(ChatPreviews.KEY) && !payload.getBoolean("ok")) {
            desktopRequests.remove(request); desktopParts.drop(request); receivePreview(key.removePrefix(ChatPreviews.KEY), null); pumpPreviews(); return
        }
        if (key.startsWith(RemAttachments.KEY)) {
            val attachment = key.removePrefix(RemAttachments.KEY)
            if (!payload.getBoolean("ok")) { desktopRequests.remove(request); desktopParts.drop(request); receiveAttachment(state, attachment, null, payload.optString("code"), payload.optString("detail")); return }
            val body = desktopParts.add(request, payload) ?: return
            desktopRequests.remove(request); receiveAttachment(state, attachment, body, "", ""); return
        }
        if (key.startsWith(FileExplorer.KEY)) {
            if (!payload.getBoolean("ok")) { desktopRequests.remove(request); desktopParts.drop(request); receiveExplorerFile(state, key, null, payload.optString("detail")); return }
            val body = desktopParts.add(request, payload) ?: return
            desktopRequests.remove(request); receiveExplorerFile(state, key, body, null); return
        }
        if (key.startsWith(ChatLinks.KEY)) {
            if (!payload.getBoolean("ok")) { desktopRequests.remove(request); desktopParts.drop(request); receiveLinkFile(key, null, payload.optString("detail")); return }
            val body = desktopParts.add(request, payload) ?: return
            desktopRequests.remove(request); receiveLinkFile(key, body, null); return
        }
        if (key.startsWith(ChatImages.KEY) && !payload.getBoolean("ok")) {
            desktopRequests.remove(request); desktopParts.drop(request); receiveImage(key.removePrefix(ChatImages.KEY), null); return
        }
        if (key.startsWith(Workflows.FAILURE + ":")) {
            if (!payload.getBoolean("ok")) {
                desktopRequests.remove(request); desktopParts.drop(request)
                val detail = payload.optString("detail").ifBlank { "Your computer couldn't read this run." }
                main.post { runFailure?.takeIf { it.key == key }?.let { runFailure = it.copy(error = detail) } }
                return
            }
            val body = desktopParts.add(request, payload) ?: return
            desktopRequests.remove(request)
            val failure = Workflows.parseFailure(body)
            main.post { runFailure?.takeIf { it.key == key }?.let { runFailure = it.copy(failure = failure) } }
            return
        }
        if (key == Kanban.CHANGE) {
            if (!payload.getBoolean("ok")) {
                desktopRequests.remove(request); desktopParts.drop(request)
                val detail = payload.optString("detail")
                notePhone("warn", "Desktop answered a board change with ${payload.optString("code").ifBlank { "an error" }}: $detail")
                main.post { kanbanChangeAnswered(request, null, detail) }
                return
            }
            val body = desktopParts.add(request, payload) ?: return
            desktopRequests.remove(request)
            main.post { kanbanChangeAnswered(request, body, "") }
            return
        }
        if (key == RemMemories.PAGE) {
            val page = if (payload.getBoolean("ok")) {
                val body = desktopParts.add(request, payload) ?: return
                DesktopViews.parse(key, body) as RemMemories
            } else {
                desktopParts.drop(request)
                if (payload.optString("code") == "conflict") nextDesktop = 0
                null
            }
            desktopRequests.remove(request)
            memoryPages.remove(request)?.complete(page)
            return
        }
        if (key == RemSearch.SEARCH || key == RemSearch.HISTORY) {
            if (!payload.getBoolean("ok")) { desktopRequests.remove(request); desktopParts.drop(request); receiveRemSearch(key, request, null, payload.optString("code"), payload.optString("detail")); return }
            val body = desktopParts.add(request, payload) ?: return
            desktopRequests.remove(request); receiveRemSearch(key, request, body, "", ""); return
        }
        if (!payload.getBoolean("ok")) {
            desktopRequests.remove(request); desktopParts.drop(request)
            val detail = payload.optString("detail").ifBlank { "The desktop could not complete this request." }
            // A rename conflict includes the current conversation name. Keep it out of the log.
            if (payload.optString("op") != RemConversations.CHANGE) {
                notePhone(if (action) "warn" else "info", "Desktop answered ${payload.optString("op")} with ${payload.optString("code").ifBlank { "an error" }}: $detail")
            }
            // Keep the refusal in the editor and read the current value again.
            if (editorSaves.remove(request)?.complete(detail) == true) {
                desktopDigests.remove(key)
                nextDesktop = 0
                return
            }
            // Taps held for this session's overview show why it didn't come, rather than waiting on.
            if (key == "overview") { featuresFailed = detail; releaseFeatureWaits(detail) }
            // A refused board action, such as a new ticket, leaves the board as the computer last sent it: the dialog says
            // why, and the board isn't marked as a failed refresh.
            main.post {
                if (key == ComputerRemote.STATUS && !computerRequests.finish(request, false)) return@post
                if (key == "rem.home") remHomeRefreshing = false
                if (key == ComputerRemote.STATUS) showComputerError(detail)
                else if (!(action && key == Kanban.BOARD)) desktopErrors = desktopErrors + (key to detail)
                if (action) { desktopBusy = desktopBusy - key; requestError = detail }
                undoReadNow(request)
            }
            // Get the current revision for an explicit retry, even if the last listing
            // only differs by the phone's local queued-picture notice.
            if (action && key == Rems.READ) { desktopDigests.remove(key); nextDesktop = 0 }
            // A memory may have changed while an editor or confirmation was open.
            if (action && key == "rem.memories" && payload.optString("code") in setOf("conflict", "not_found")) {
                desktopDigests.remove(key)
                nextDesktop = 0
            }
            // A decision that changed on the desktop since the phone showed it: read the open screen again, list or chat.
            if (action && key == RemDecisions.READ && payload.optString("code") == "conflict") nextDesktop = 0
            // An edit of a task that changed on the computer: the open task page reads its newest version.
            if (action && payload.optString("op") == RemTaskForm.EDIT && payload.optString("code") == "conflict") nextDesktop = 0
            return
        }
        val body = desktopParts.add(request, payload) ?: return
        desktopRequests.remove(request)
        editorSaves.remove(request)?.complete("")
        if (body.optBoolean("unchanged")) {
            if (key == "rem.home") progressConfirmed()
            // Read now answered with nothing changed: nothing was read, so the wait shows again.
            main.post {
                if (key == "rem.home") remHomeRefreshing = false
                desktopErrors = desktopErrors - key
                undoReadNow(request)
            }
            return
        }
        if (key.startsWith(ChatImages.KEY)) { receiveImage(key.removePrefix(ChatImages.KEY), body); return }
        if (key.startsWith(ChatPreviews.KEY)) { receivePreview(key.removePrefix(ChatPreviews.KEY), body); pumpPreviews(); return }
        if (key == "rem.draft") { applyDraft(DesktopViews.parse(key, body) as RemDraftDelta); return }
        if (key.startsWith(ThreadAccounts.OP + ":")) {
            val view = ThreadAccounts.parse(key, body)
            noteSignIns(ThreadAccounts.signIns(view))
            main.post { threadAccounts = view }
            return
        }
        if (key.startsWith(ThreadAccounts.SIGN_IN_KEY)) {
            // Started or cancelled: the answer is that account's sign-in; the code follows in the next menu read. The key
            // carries the provider and name this phone sent, so an answer without a provider still finds its account.
            val id = key.removePrefix(ThreadAccounts.SIGN_IN_KEY)
            ThreadAccounts.parseSignIn(body.optJSONObject("sign_in"))?.let { noteSignIns(mapOf(id to it)) }
            nextSignInPoll = 0
            main.post { desktopBusy = desktopBusy - key; desktopErrors = desktopErrors - key }
            return
        }
        // A run, stop or resume answer is a short status line; the screen refreshes on the next read.
        if (action && key.startsWith(Workflows.READ + ":") && !Workflows.isView(body)) {
            nextDesktop = 0
            val notice = key.substringAfter(':') to body.optString("message").ifBlank { "Sent to your desktop." }
            main.post { desktopBusy = desktopBusy - key; desktopErrors = desktopErrors - key; workflowNotice = notice }
            return
        }
        // Pausing or resuming all triggers answers with a line for the list, which the next read refreshes.
        if (action && key == Workflows.LIST && Workflows.isPauseAnswer(body)) {
            nextDesktop = 0
            val notice = "" to body.optString("message").ifBlank { "Sent to your desktop." }
            main.post { desktopBusy = desktopBusy - key; desktopErrors = desktopErrors - key; workflowNotice = notice }
            return
        }
        // An action receipt from before reconnecting must not turn the first full Rems read into "unchanged".
        if (key == Rems.READ && action) desktopDigests.remove(key)
        else body.optString("digest").takeIf { it.isNotBlank() }?.let { desktopDigests[key] = it }
        // An action's short answer must not replace the screen with an empty view; the next read refreshes it.
        if (action && Kanban.isShortAnswer(key, body)) {
            nextDesktop = 0
            main.post { desktopBusy = desktopBusy - key; desktopErrors = desktopErrors - key }
            return
        }
        val parsed = DesktopViews.parse(key, body)
        val view = if (parsed is RemsSettings) {
            val listing = pictureReplay.listing(request, parsed)
            if (listing.pictureQueued) main.post { desktopBusy = desktopBusy - Rems.READ }
            if (pictureReplay.ready && desktopAllowed) commits.afterCommit {
                connection?.let {
                    main.post { desktopBusy = desktopBusy + Rems.READ }
                    pictureReplay.release(saved.getJSONArray("outbox"), it::send)
                }
            }
            listing
        } else parsed
        if (desktopAllowed && key in SavedViews.KEYS) keepView(key, body)
        when (view) {
            is DesktopOverview -> {
                val before = features
                val reported = DesktopFeatures.from(view)
                features = reported; featuresKnown = true; featuresFailed = null
                releaseFeatureWaits(null)
                main.post { accountSignInSync = reported.accountSignIn }
                val accountMenus = reported.threadAccounts
                main.post { threadAccountsSync = accountMenus; if (!accountMenus) threadAccounts = null }
                if (before.remNoticesFilter && !reported.remNoticesFilter) dropQueuedNoticeFilters(state)
                else if (before.remNoticesWorkflow && !reported.remNoticesWorkflow) dropQueuedNoticeFilters(state, workflowOnly = true)
                WakeOnLan.remember(state, view.wakeMac)
                nextNotices = 0
                explorerKnown = true
                main.post { desktopPosts = reported.posts; desktopComputerUse = reported.computerUse; desktopComputerLive = reported.computerLive; desktopComputers = reported.computers; desktopComputerPlacement = reported.computerPlacement; desktopRunThere = reported.runThere; desktopRems = reported.rems; desktopRemTaskEdit = reported.remTaskEdit }
                kanbanKnown = true; nextSelfWork = 0
                val board = reported.kanban
                val boardPeople = reported.kanbanParticipants
                val boardComments = reported.kanbanComments
                main.post { kanban = board; kanbanParticipants = boardPeople; kanbanComments = boardComments }
                generateSequence { kanbanWaiting.poll() }.toList().forEach { (op, params) ->
                    if (board && (op != Kanban.PARTICIPANT || boardPeople) && (!Kanban.isComment(op, params) || boardComments)) enqueue { queueDesktop("desktop.action", op, params) }
                    else main.post { desktopBusy = desktopBusy - DesktopViews.key(op, params)
                        requestError = if (!board) Kanban.UPDATE_DESKTOP else if (op == Kanban.PARTICIPANT) Kanban.UPDATE_PARTICIPANTS else Kanban.UPDATE_COMMENTS }
                }
                val log = reported.developerLog; val browser = reported.browser
                main.post { developerLogSupported = log; desktopBrowser = browser }
                val supported = view.workflows; val reading = view.threadRead; val purging = view.threadPurge; val editing = view.threadEditFork; val alerts = view.remNotices; val alertFilter = view.remNoticesFilter; val alertWorkflow = view.remNoticesFilter && view.remNoticesWorkflow; val git = view.sourceControl; val gitHistory = view.sourceControlHistory
                val files = view.fileExplorer
                val allRuns = view.workflowRuns; val triggerSwitches = view.workflowTriggers; val triggerApproval = view.workflowTriggerApproval; val failures = view.workflowFailures; val tests = view.workflowTests
                main.post { workflows = supported; workflowRuns = allRuns; workflowTriggers = triggerSwitches; workflowTriggerApproval = triggerApproval; workflowFailures = failures; workflowTests = tests; threadReadSync = reading; threadPurgeSync = purging; threadEditFork = editing; remAlerts = alerts; remAlertFilter = alertFilter; remAlertWorkflow = alertWorkflow; sourceControl = git; sourceControlHistory = gitHistory; fileExplorer = files }
                // Runs as a later command, after this event's save.
                enqueue { prefetchViews() }
                explorerWaiting?.let { waiting ->
                    explorerWaiting = null
                    // Runs as a later command, after this event's save.
                    if (files) enqueue { if (awaitingExplorer == waiting.key) queueDesktop("desktop.action", FileExplorer.OPEN, FileExplorer.openParams(waiting)) }
                    else main.post { if (explorerFetch?.key == waiting.key) explorerFetch = explorerFetch?.copy(error = FileExplorer.UPDATE_DESKTOP) }
                }
            }
            is RemHome -> {
                remFiles = view.filesThread
                // Rem home only turns these on; the overview is what turns them off. Voice tidying follows the setting either way.
                val had = features
                features = had.copy(media = had.media || view.media, fileLinks = had.fileLinks || view.fileLinks, richResults = had.richResults || view.richResults,
                    draftDeltas = had.draftDeltas || view.draftDeltas, reviewRetry = had.reviewRetry || view.reviewRetry, runPause = had.runPause || view.runPause,
                    remDecisions = had.remDecisions || view.decisions, voiceTidy = view.voiceTidy, attachmentFiles = had.attachmentFiles || view.attachmentFiles,
                    fileStreams = had.fileStreams || view.fileStreams)
                homeReplying = view.turnState == "replying"
                if (!homeReplying && replyDraft.text.isNotEmpty()) { replyDraft = RemRich.Draft(); main.post { remDraft = "" } }
                receiveProgress(state, view)
            }
        }
        if ((view is DesktopOverview || view is RemHome) && features.attachmentFiles && attachmentWaiting.isNotEmpty()) {
            // Runs as later commands, after this event's save.
            attachmentWaiting.values.toList().also { attachmentWaiting.clear() }.forEach { (message, file) -> fetchAttachment(message, file) }
        }
        if (view is DesktopOverview || view is RemHome) {
            val allowed = features.media; val links = features.fileLinks; val rich = features.richResults; val retry = features.reviewRetry
            val tidy = features.voiceTidy; val attachments = features.attachmentFiles; val pausing = features.runPause
            val streaming = features.fileStreams
            main.post { streamed.turn(streaming); checkOffers(storedFiles.filter { it.direction == "download" && it.state == "offered" }); mediaProxy = allowed; fileLinks = links; richResults = rich; reviewRetry = retry; voiceTidy = tidy; attachmentFiles = attachments; runPause = pausing }
        }
        // An action can change the open screen too, such as a task's runs.
        if (action) nextDesktop = 0
        if (key == desktopScreen?.let { DesktopViews.key(it.first, it.second) }) desktopFast = when (view) {
            // Waiting for you too: the next read shows Rem starting on your messages.
            is RemHome -> view.busy || view.tasks.any { it.activeRun != null }
            is RemThread -> view.running
            is Workflow -> view.activeRun != null
            is WorkflowList -> view.items.any { it.active }
            else -> false
        }
        main.post {
            if (key == ComputerRemote.STATUS && !computerRequests.finish(request, true)) return@post
            if (view is RemHome) {
                remHomeRefreshing = false
                // Messages that slid out of the newest window join the earlier pages, so none go missing between them.
                val previous = desktopViews["rem.home"] as? RemHome
                if (previous != null && previous.historyId != view.historyId) {
                    // An in-flight page may arrive after Clear history. Drop it even if a
                    // thread in the new history happens to have the same message ID.
                    clearConversationPages()
                    historyRequest = null
                    historyTarget = null
                    remHistoryBusy = false
                    remHistoryError = ""
                }
                remEarlier = RemSearch.keepEarlier(remEarlier, previous, view)
                if (remEarlier.isEmpty()) { remEarlierCount = null; remEarlierTickets = emptyMap(); remEarlierExtras = emptyList() }
            }
            val shown = if (key == "rem.home" && view is RemHome) shownRemHome(request, view) else view
            if (action && payload.optString("op") == "rem.memory.edit") lastMemoryEdit = request
            if (action && key == Rems.READ) lastRemEdit = request
            desktopViews = desktopViews + (key to shown); desktopErrors = desktopErrors - key
            if (key in savedViewAt) savedViewAt = savedViewAt - key
            if (action) desktopBusy = desktopBusy - key
        }
    }

    /** Shows the screens kept from the last session at once, before the desktop answers ([SavedViews]). Sync thread. */
    private fun restoreViews() {
        // The desktop control setting as last reported, so a message or tap made before this session's report can wait in the outbox.
        if (!saved.optBoolean(DESKTOP_CONTROL)) { runCatching { store.clearViews() }; return }
        desktopAllowed = true
        val entries = try { store.readViews()?.let { SavedViews.decode(String(it, Charsets.UTF_8)) }.orEmpty() }
            catch (failure: Exception) {
                notePhone("warn", "The screens kept from last time couldn't be read, so they load from your computer: ${failure.javaClass.simpleName}")
                runCatching { store.clearViews() }
                emptyMap()
            }
        entries.forEach { (key, entry) -> savedBodies.putIfAbsent(key, entry) }
        val views = SavedViews.parse(entries)
        val times = entries.filterKeys { it in views }.mapValues { it.value.at }
        main.post {
            desktopControl = true
            savedViewAt = savedViewAt + times.filterKeys { it !in desktopViews }
            desktopViews = views + desktopViews
            // Files read before show again before the computer answers, from the copies here.
            if ((views["rem.home"] as? RemHome)?.fileStreams == true) streamed.turn(true)
        }
    }
    /** Keeps [key]'s newest answer for the next start; written a few seconds later on [viewWriter]. */
    private fun keepView(key: String, body: JSONObject) {
        val text = body.toString()
        if (SavedViews.keeps(key, text)) savedBodies[key] = SavedViews.Entry(System.currentTimeMillis(), text)
        else if (savedBodies.remove(key) == null) return
        if (viewsDirty.compareAndSet(false, true))
            runCatching { viewWriter.schedule(::flushViews, SavedViews.SAVE_DELAY_MS, java.util.concurrent.TimeUnit.MILLISECONDS) }
    }
    /** Writes the kept screens to their file, oldest left out first when they don't fit. [viewWriter] only. */
    private fun flushViews() {
        if (!viewsDirty.getAndSet(false)) return
        try {
            // Read before the copy: a reset or desktop control going off meanwhile makes the store drop this write.
            val epoch = store.viewsEpoch()
            var kept = savedBodies.toMap()
            while (kept.isNotEmpty()) {
                val bytes = SavedViews.encode(kept).toByteArray(Charsets.UTF_8)
                if (bytes.size <= DeviceStore.MAX_VIEWS_BYTES) { store.writeViews(bytes, epoch); return }
                kept = kept - kept.minBy { it.value.at }.key
            }
            store.clearViews()
        } catch (failure: Exception) { notePhone("warn", "The screens to show at the next start couldn't be saved: ${failure.javaClass.simpleName}") }
    }
    /** Desktop control went off: the phone keeps no desktop screens. */
    private fun forgetViews() {
        savedBodies.clear(); viewsDirty.set(false)
        runCatching { viewWriter.execute { runCatching { store.clearViews() } } }
    }
    /** Reads [SavedViews.prefetch]'s screens once the desktop says what it takes, so their first tap shows them current. Sync thread. */
    private fun prefetchViews() {
        if (!desktopAllowed || connection == null) return
        for (op in SavedViews.prefetch(features.kanban, desktopScreen?.first)) {
            val params = JSONObject()
            if (pendingDesktop(op, params)) continue
            desktopDigests[DesktopViews.key(op, params)]?.let { params.put("known", it) }
            queueDesktop("desktop.read", op, params)
        }
    }

    /** The sync thread queues each chat search and history read, or returns null if the connection went away. */
    internal var readRemPage: (String, JSONObject) -> String? = { op, params ->
        if (connection != null && desktopAllowed) queueDesktop("desktop.read", op, params) else null
    }

    // Keep these reads separate from the chat's search, history cursor and jump requests.
    private val conversationReads = java.util.concurrent.ConcurrentHashMap<String, kotlinx.coroutines.CompletableDeferred<JSONObject?>>()

    private suspend fun conversationRead(op: String, params: JSONObject): JSONObject? {
        val answer = kotlinx.coroutines.CompletableDeferred<JSONObject?>()
        if (!enqueue {
            if (!answer.isActive) return@enqueue
            val request = readRemPage(op, params)
            if (request == null) answer.complete(null)
            else {
                conversationReads[request] = answer
                answer.invokeOnCompletion { conversationReads.remove(request) }
            }
        }) return null
        return try {
            kotlinx.coroutines.withTimeoutOrNull(30_000) { answer.await() }
        } finally { answer.cancel() }
    }

    internal suspend fun searchConversations(query: String, mine: Boolean, remId: String?, before: Long?) =
        conversationRead(RemSearch.SEARCH, RemConversations.searchParams(query, mine, remId, before))?.let(RemConversations::page)

    // Keep fetched replies and their tickets together in the view model. The screen can
    // leave composition while showing a task, and long conversations don't fit in a Bundle.
    private val loadedConversations = mutableStateMapOf<Pair<String, String>, RemHistoryPage>()

    private fun clearConversationPages() {
        conversationReads.values.forEach { it.cancel() }
        loadedConversations.clear()
    }

    internal fun loadedConversation(historyId: String, root: String): RemHistoryPage =
        loadedConversations[historyId to root] ?: RemHistoryPage(emptyList(), 0, emptyMap())

    internal var readConversationPage: suspend (String, String) -> RemHistoryPage? = { root, before ->
        readConversationHistory(root, before.ifEmpty { null })
    }

    internal suspend fun loadConversationPage(historyId: String, root: String, before: String): Boolean {
        val page = readConversationPage(root, before) ?: return false
        kotlinx.coroutines.currentCoroutineContext().ensureActive()
        val current = desktopViews["rem.home"] as? RemHome
        if (current?.historyId != historyId || page.messages.firstOrNull()?.id != root) return false
        val previous = loadedConversation(historyId, root)
        loadedConversations[historyId to root] = page.copy(
            messages = RemConversations.messages(root, previous.messages + page.messages),
            tickets = previous.tickets + page.tickets)
        return true
    }

    // Older desktops support direct reads but don't identify a history for caching pages.
    internal suspend fun conversationMessages(id: String, before: String? = null): RemHistoryPage? {
        val page = readConversationHistory(id, before) ?: return null
        remEarlierTickets = remEarlierTickets + page.tickets
        return page
    }

    private suspend fun readConversationHistory(id: String, before: String?): RemHistoryPage? {
        val params = JSONObject().put("root_id", id).put("before", before)
        val body = conversationRead(RemSearch.HISTORY, params) ?: return null
        val page = kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.Default) {
            DesktopViews.parse(RemSearch.HISTORY, body) as RemHistoryPage
        }
        if (page.messages.firstOrNull()?.id != id || (page.earlier > 0 && page.messages.size < 2)) return null
        return page
    }

    /**
     * Searches Rem's chat for [query]'s words. A desktop that says `search` looks through its whole saved chat;
     * offline, or with an older desktop, the phone looks through the messages it holds and says so. [more] asks for
     * the next page of the current results.
     */
    fun searchRem(query: String, more: Boolean = false) {
        val words = RemSearch.normalized(query)
        if (words.isEmpty()) { searchRequest = null; remSearch = RemSearchState(query); return }
        val home = desktopViews["rem.home"] as? RemHome
        if (!connected || !desktopControl || home?.search != true) {
            if (more) return
            searchRequest = null
            val held = RemSearch.joined(remEarlier, home?.messages.orEmpty())
            remSearch = RemSearchState(query, RemSearchState.Status.READY, RemSearch.local(held, words),
                note = if (connected && home != null) RemSearch.UPDATE_DESKTOP else RemSearch.OFFLINE)
            return
        }
        val before = if (more) remSearch.page?.next ?: return else null
        if (more && (remSearch.loadingMore || remSearch.page?.local == true)) return
        remSearch = if (more) remSearch.copy(loadingMore = true, error = "")
            else remSearch.copy(query = query, status = RemSearchState.Status.LOADING, error = "", note = "", loadingMore = false)
        enqueue {
            val request = readRemPage(RemSearch.SEARCH, RemSearch.params(words, before))
            if (request == null) { main.post { if (!more) searchRem(query) }; return@enqueue }
            searchBefore = before
            searchRequest = request
        }
    }

    /**
     * Loads the page of Rem's chat before the oldest message this phone holds. With [through], pages keep loading
     * until that message is here, then [remJump] asks the chat to show it.
     */
    fun loadEarlierRem(through: String? = null) {
        val home = desktopViews["rem.home"] as? RemHome ?: return
        if (!home.search) return
        if (remHistoryBusy) {
            // The page already on its way might contain the selected result. Otherwise
            // its oldest message becomes the starting point for the next request.
            if (through != null && through != historyTarget) {
                historyTarget = through
                historyHops = 0
            }
            return
        }
        if (!connected) { remHistoryError = "Not connected. Earlier messages load from your desktop."; return }
        val oldest = (remEarlier.firstOrNull() ?: home.messages.firstOrNull { it.state != "waiting" })?.id ?: return
        historyHops = if (through != null && through == historyTarget) historyHops + 1 else 0
        historyTarget = through
        remHistoryBusy = true; remHistoryError = ""
        enqueue {
            historyRequest = readRemPage(RemSearch.HISTORY, RemSearch.historyParams(oldest, through))
            if (historyRequest == null) main.post {
                remHistoryBusy = false; historyTarget = null; remHistoryError = "Not connected. Earlier messages load from your desktop."
            }
        }
    }

    fun clearRemHistoryError() { remHistoryError = "" }

    internal fun receiveRemSearch(key: String, request: String, body: JSONObject?, code: String, detail: String) {
        if (conversationReads.remove(request)?.complete(body) == true) return
        if (key == RemSearch.SEARCH) {
            // An answer to words since replaced is dropped.
            if (request != searchRequest) return
            searchRequest = null
            val before = searchBefore
            val page = body?.let { RemSearch.parse(it) }
            main.post {
                val current = remSearch
                remSearch = when {
                    page == null && before != null -> current.copy(loadingMore = false, error = detail.ifBlank { "Couldn't load more results." })
                    page == null -> current.copy(status = RemSearchState.Status.ERROR, loadingMore = false,
                        error = detail.ifBlank { "Your desktop couldn't search Rem's chat." })
                    before != null -> current.copy(page = page.copy(results = current.page?.results.orEmpty() + page.results), loadingMore = false, error = "")
                    else -> current.copy(status = RemSearchState.Status.READY, page = page, error = "", loadingMore = false)
                }
            }
            return
        }
        if (request != historyRequest) return
        val page = body?.let { DesktopViews.parse(RemSearch.HISTORY, it) as RemHistoryPage }
        main.post {
            if (request != historyRequest) return@post
            historyRequest = null
            val target = historyTarget
            remHistoryBusy = false
            if (page == null) {
                historyTarget = null
                remHistoryError = detail.ifBlank { "Your desktop couldn't send earlier messages." }
                // The chat was cleared on the desktop meanwhile; start again from the newest messages.
                if (code == "not_found") { remEarlier = emptyList(); remEarlierCount = null; remEarlierTickets = emptyMap(); remEarlierExtras = emptyList() }
                return@post
            }
            val held = remEarlier.mapTo(HashSet()) { it.id }
            remEarlier = page.messages.filter { it.id !in held } + remEarlier
            remEarlierCount = page.earlier
            remEarlierTickets = remEarlierTickets + page.tickets
            // A newer copy of a group's message replaces the one held.
            remEarlierExtras = RemSearch.joined(remEarlierExtras, page.extras)
            remHistoryError = ""
            if (target == null) return@post
            when {
                remEarlier.any { it.id == target } -> { historyTarget = null; remJump = target to (remJump?.second ?: 0) + 1 }
                page.messages.isNotEmpty() && page.earlier > 0 && historyHops < RemSearch.MAX_HOPS -> loadEarlierRem(target)
                else -> { historyTarget = null; remHistoryError = "That message is no longer in Rem's chat." }
            }
        }
    }
    fun refreshApprovals() { enqueue { nextApprovals = 0; if (!remoteAllowed && connection != null && !pendingRead("approval.request")) requestApprovals() } }
    /** Asks for option buttons and what each answer runs next too, unless this desktop refused that before. */
    private fun requestApprovals() {
        if (approvalAsk == 0) { queue("approval.request", null, JSONObject()); return }
        val request = java.util.UUID.randomUUID().toString()
        choiceRequests[request] = approvalAsk
        val payload = JSONObject().put("include_choices", true)
        if (approvalAsk >= 2) payload.put("include_next", true)
        queue("approval.request", null, payload, requestId = request)
    }
    /** [choice] answers a gate with options; the desktop sets approve or reject from it. */
    fun resolveApproval(approval: Approval, approve: Boolean, instruction: String = "", choice: String? = null) { enqueue {
        val payload = JSONObject().put("approval_id", approval.id).put("action_digest", approval.digest)
            .put("decision", if (approve) "approve" else "deny")
        if (choice != null) { require(choice in approval.options); payload.put("choice", choice) }
        if (instruction.isNotBlank()) payload.put("instruction", instruction.trim().take(2000))
        queue("approval.resolve", null, payload)
    } }
    fun searchThreads(query: String, more: Boolean = false) {
        val trimmed = query.trim().take(300)
        searchQuery = trimmed
        if (!more) searchResults = emptyList()
        searchError = ""; searchHasMore = false
        if (trimmed.isEmpty()) { searching = false; return }
        if (!connected) { searching = false; searchError = "Connect to search saved desktop messages."; return }
        val offset = if (more) searchResults.size else 0
        searching = true
        enqueue { queue("thread.search.request", null, JSONObject().put("query", trimmed).put("offset", offset)) }
    }
    fun openSearchResult(result: SearchResult) { enqueue {
        activeThread = result.thread
        if (connection != null) queue("thread.history.request", result.thread,
            JSONObject().put("before", JSONObject.NULL).put("include_presentation", true).apply { result.message?.let { put("message_id", it) } })
    } }
    fun refreshFleet() { enqueue { queue("fleet.request", null, JSONObject()) } }
    fun refresh() { enqueue { nextCatalog = 0; requestSync() } }
    /**
     * Applies one event from the desktop. One this phone fails on is recorded as received and passed over, with a line
     * in the phone's log, and the connection stays: ending it would only bring the same event back after the reconnect.
     * Network and storage failures still reconnect, and an event without a readable envelope still ends the connection.
     */
    private fun receive(event: JSONObject) {
        // RT Computer Use's live records are never journaled, acknowledged or replayed.
        if (ComputerLive.isLive(event)) { receiveLive(event); return }
        try { commits.during { apply(event) } }
        catch (failure: Exception) {
            if (reachesSyncLoop(failure) || failure is LiveStorageLimit) throw failure
            val next = JournalJson.copy(saved)
            if (!LiveJournal.skipUnapplied(next, event)) throw failure
            store.save(next); saved = next; publish()
            notePhone("warn", "Skipped a ${event.optString("type").take(40)} from the desktop that this phone couldn't apply: ${failure.javaClass.simpleName}")
        }
    }
    private fun apply(event: JSONObject) {
        var next = JournalJson.copy(saved)
        event.fields("version", "id", "thread_id", "request_id", "sequence", "type", "payload")
        require(event.integer("version") == 2L); val id = event.uuid("id")
        val sequence = event.integer("sequence"); val type = event.string("type", 40)
        MobileCapabilities.validateIncomingType(type)
        when (LiveJournal.receive(next, event, id, sequence, type)) {
            LiveJournal.Receipt.DUPLICATE -> return
            LiveJournal.Receipt.SKIPPED -> {
                // A payload this phone can't read is skipped, not retried: reconnecting would only bring it back.
                store.save(next); saved = next; publish()
                notePhone("debug", "Skipped a $type from the desktop that this phone can't read")
                return
            }
            LiveJournal.Receipt.APPLY -> {}
        }
        val received = next.getJSONObject("received")
        val payload = event.getJSONObject("payload")
        PhoneLock.state(type, payload)?.let { locked -> main.post { lockedByDesktop = locked } }
        var local = next.optJSONArray("messages") ?: JSONArray()
        val request = event.optString("request_id")
        when (type) {
            "file.offer", "file.chunk", "file.status" -> transfers.receive(next, event)
            "sync.snapshot" -> {
                if (payload.has("threads_offset")) {
                    val pages = if (payload.getLong("threads_offset") == 0L) JSONArray() else next.optJSONArray("thread_pages") ?: JSONArray()
                    val page = payload.getJSONArray("threads")
                    for (i in 0 until page.length()) pages.put(page.getJSONObject(i))
                    if (payload.isNull("next_threads_offset")) { next.put("threads", keepResources(next, pages)); next.remove("thread_pages") }
                    else next.put("thread_pages", pages)
                } else next.put("threads", keepResources(next, payload.getJSONArray("threads")))
                payload.optJSONObject("connection")?.let { info ->
                    DeviceRoutes.applyReport(next, info)
                    remoteAllowed = info.optBoolean("remote_control")
                    desktopAllowed = info.optBoolean("desktop_control"); desktopKnown = true
                    val allowed = remoteAllowed
                    val full = desktopAllowed
                    next.put(DESKTOP_CONTROL, full)
                    // Without desktop control the phone can't learn the setting changed, so it keeps nothing.
                    if (!full) { WakeOnLan.remember(next, null); forgetViews() }
                    if (!full) { features = DesktopFeatures.NONE; featuresKnown = false; featuresFailed = null; releaseFeatureWaits(DESKTOP_OFF); mediaChecked = false; remFiles = null; imageQueue.clear(); previewQueue.clear()
                        homeReplying = false; replyDraft = RemRich.Draft() }
                    main.post {
                        remReady = info.getBoolean("rem_ready"); remoteControl = allowed; desktopControl = full
                        if (!full) computerRequests.clear()
                        if (!allowed) approvals = emptyList()
                        if (!full) { clearConversationPages(); desktopViews = emptyMap(); savedViewAt = emptyMap(); desktopBusy = emptySet(); kanbanQueue.clear(); kanbanChanges = emptyList(); kanbanSendingRequest = null; remReadingNow = false; readNowRequest = null; remHomeSent = null; desktopDigests.clear(); mediaProxy = false; fileLinks = false; attachmentFiles = false; streamed.keepOffers(); offersChecked.retainAll(streamed::holds); workflows = null; workflowRuns = null; workflowTriggers = null; workflowTriggerApproval = null; workflowFailures = null; workflowTests = null; runFailure = null; sourceControl = null; sourceControlHistory = null; fileExplorer = null; workflowNotice = null
                            richResults = false; previews = emptyMap(); previewRequested.clear(); reviewRetry = false; runPause = false; remDraft = ""; threadReadSync = false; threadPurgeSync = false; threadEditFork = false; remAlerts = null; remAlertFilter = null; remAlertWorkflow = null; desktopBrowser = null; desktopPosts = null; desktopComputerUse = null
                            remSearch = RemSearchState(); remEarlier = emptyList(); remEarlierCount = null; remEarlierTickets = emptyMap(); remEarlierExtras = emptyList(); remHistoryBusy = false; remHistoryError = "" }
                    }
                }
            }
            "thread.snapshot" -> {
                val thread = event.uuid("thread_id")
                val list = next.optJSONArray("threads") ?: JSONArray()
                val updated = JSONArray()
                for (i in 0 until list.length()) if (list.getJSONObject(i).getString("thread_id") != thread) updated.put(list.getJSONObject(i))
                val previous = (0 until list.length()).map { list.getJSONObject(it) }.firstOrNull { it.optString("thread_id") == thread }
                val merged = JSONObject(previous?.toString() ?: "{}")
                payload.keys().forEach { merged.put(it, payload.get(it)) }
                updated.put(merged.put("thread_id", thread).put("can_create", previous?.optBoolean("can_create") ?: false))
                next.put("threads", updated)
                // The desktop took this phone's edit: the edited message and its replies go here too.
                val outbox = next.optJSONArray("outbox") ?: JSONArray()
                (0 until outbox.length()).map { JSONObject(outbox.getString(it)) }
                    .firstOrNull { it.optString("request_id") == request && it.optString("type") == "thread.edit" }
                    ?.let { edit -> local = LiveHistory.cutFrom(local, thread, edit.getJSONObject("payload").getString("message_id"), request) }
                ThreadActivity.keepRead(next, thread, previous?.optString("updated_at"), merged.optString("updated_at"))
            }
            "catalog.snapshot" -> next.put("catalog", payload)
            "thread.search.snapshot" -> {
                val results = payload.getJSONArray("results")
                val found = (0 until results.length()).map { results.getJSONObject(it) }.map { r ->
                    SearchResult(r.getString("thread_id"), r.getString("title"), r.getString("snippet"), r.optString("message_id").takeUnless { it == "null" || it.isBlank() })
                }
                main.post { if (payload.getString("query") == searchQuery) {
                    searchResults = if (payload.getLong("offset") == 0L) found else (searchResults + found).distinctBy { it.thread }
                    searchHasMore = payload.getBoolean("has_more"); searching = false
                } }
            }
            "thread.history.snapshot" -> {
                val thread = event.uuid("thread_id")
                val before = next.optJSONObject("history_before") ?: JSONObject()
                val previous = before.optLong(thread, Long.MAX_VALUE)
                before.put(thread, minOf(previous, payload.getLong("before")))
                next.put("history_before", before)
                if (payload.has("resources")) {
                    val list = next.optJSONArray("threads") ?: JSONArray()
                    for (i in 0 until list.length()) list.getJSONObject(i).takeIf { it.optString("thread_id") == thread }
                        ?.put("resources", payload.getJSONArray("resources"))?.put("resource_ids", payload.getJSONArray("resource_ids"))
                }
                local = LiveHistory.merge(local, thread, payload)
                next.put("messages", local); LiveHistory.makeRoom(next, thread); local = next.getJSONArray("messages")
            }
            "chat.accepted", "request.status", "error" -> {
                // Only an older desktop's "unsupported" means it can't send approvals with options;
                // a locked phone or another refusal must not hide those approvals for the whole process.
                if (type == "error") choiceRequests.remove(request)?.let { asked ->
                    if (payload.optString("code") == "unsupported") approvalAsk = minOf(approvalAsk, asked - 1); nextApprovals = 0
                }
                for (i in 0 until local.length()) if (local.getJSONObject(i).getString("id") == request)
                    local.getJSONObject(i).put("state", when(type) { "chat.accepted" -> "Accepted by desktop"; "error" -> "Desktop rejected request"; else -> payload.optString("status", "Desktop status received") }).put("detail", payload.optString("detail"))
            }
            "chat.message" -> {
                val text = payload.getString("text"); require(text.length <= 4000)
                next.put("messages", local); LiveHistory.makeRoom(next, event.uuid("thread_id"), 1); local = next.getJSONArray("messages")
                if (payload.optBoolean("final")) for (i in 0 until local.length()) {
                    val message = local.getJSONObject(i)
                    if (message.getString("id") == request) message.put("state", "Completed")
                }
                val messageId = payload.getString("message_id")
                if ((0 until local.length()).none { local.getJSONObject(it).getString("id") == messageId })
                    local.put(JSONObject().put("id", messageId).put("thread", event.uuid("thread_id")).put("text", text).put("state", "Rem")
                        .put("attachments", LiveHistory.attachmentSnapshot(next, payload.optJSONArray("attachment_ids") ?: JSONArray())))
            }
            "fleet.snapshot" -> next.put("fleet", payload.toString())
            "desktop.result" -> receiveDesktop(next, request, payload)
            "approval.snapshot" -> {
                val parsed = parseApprovals(payload.getJSONArray("approvals"))
                val fresh = parsed.any { seenApprovals.add(it.id) }
                if (fresh) LiveNotifications.showApproval(getApplication())
                main.post { approvals = parsed; approvalsLoaded = true }
            }
        }
        val pending = next.optJSONArray("outbox") ?: JSONArray()
        Outbox.acknowledge(next, request, type, payload)
        next.put("received", received).put("messages", local).put("cursor", if (type == "sync.snapshot") maxOf(next.optLong("cursor", -1), payload.getLong("through_sequence")) else sequence)
        val viewed = viewingThread?.takeIf { userSees && type == "sync.snapshot" }
        val viewedBefore = readMark(next, viewed)
        if (type == "sync.snapshot") ThreadActivity.markRead(next, viewed)
        val resolved = if (type in setOf("thread.snapshot", "error")) LiveJournal.resolveCreation(next, request,
            if (type == "thread.snapshot") event.getString("thread_id") else null) else next to null
        next = resolved.first
        val firstSend = resolved.second
        // A refused offer or chunk ends that upload instead of leaving it waiting with no answer to come.
        if (type == "error") UploadQueue.failRefused(next, pending, request)
        val advanced = advance(next)
        next = advanced.state
        store.save(next); saved = next; publish(); transfers.cleanup(saved)
        firstSend?.let { connection?.send(it) }
        advanced.finish()
        sendViewedRead(viewed, viewedBefore)
        startLinkDownloads()
        if (type == "thread.snapshot" && (0 until pending.length()).any { JSONObject(pending.getString(it)).let { e -> e.optString("request_id") == request && e.optString("type") == "thread.create" } }) main.post { createdThread = event.getString("thread_id") }
        // A fork opens like a new thread; an edit's thread is read again so its history pages line up.
        if (type == "thread.snapshot") forkNotes.remove(request)?.let { note -> publishStatus(note); main.post { createdThread = event.getString("thread_id") } }
        if (type == "error") forkNotes.remove(request)
        if (type == "thread.snapshot" && (0 until pending.length()).any { JSONObject(pending.getString(it)).let { e -> e.optString("request_id") == request && e.optString("type") == "thread.edit" } })
            event.getString("thread_id").let { thread -> enqueue { if (connection != null) requestHistory(thread, null) } }
        if (type == "sync.snapshot" && payload.has("next_threads_offset") && !payload.isNull("next_threads_offset")) requestSync(payload.getLong("next_threads_offset"))
        if (type == "error") {
            val original = (0 until pending.length()).map { JSONObject(pending.getString(it)) }.firstOrNull { it.optString("request_id") == request }
            original?.takeIf { it.optString("type") in setOf("desktop.read", "desktop.action") }?.let { e ->
                e.getJSONObject("payload").let { p -> desktopRequests.putIfAbsent(request, DesktopViews.key(p.getString("op"), p.optJSONObject("params") ?: JSONObject()) to (e.getString("type") == "desktop.action")) }
            }
            if (desktopRequests.containsKey(request)) {
                // A refused desktop request ends like a failed answer: its preview or image slot frees, a Rem message comes
                // back with Try again, and only an action the user asked for shows the dialog.
                receiveDesktop(saved, request, JSONObject().put("ok", false).put("detail", payload.optString("detail")), pending)
            } else if (original?.optString("type") == "thread.search.request") main.post {
                if (original.getJSONObject("payload").optString("query") == searchQuery) { searching = false; searchError = payload.optString("detail", "Search failed. Try again.") }
            } else main.post { requestError = payload.optString("detail", "The desktop could not accept this request.") }
            publishStatus(payload.optString("detail").takeIf { it.isNotBlank() } ?: when (payload.optString("code")) {
            "unauthorized" -> "Desktop permission is required. Check this phone's thread access in Paired devices."
            "conflict" -> "The desktop rejected a conflicting request. Refresh threads before trying again."
            else -> "The desktop could not accept this request. Check Paired devices on your computer."
        })
        }
        if (type == "file.chunk" && saved.optJSONObject("files")?.optJSONObject(payload.getString("file_id")) != null) {
            val file = saved.getJSONObject("files").getJSONObject(payload.getString("file_id"))
            queue("file.status", file.getString("thread"), JSONObject().put("file_id", payload.getString("file_id"))
                .put("state", file.getString("state")).put("received_size", file.getLong("offset")))
        }
        if (type == "chat.message" && payload.optBoolean("final")) LiveNotifications.show(getApplication(), event.getString("thread_id"))
    }
    /** Sync entries omit per-thread resources; keep the last ones from history or settings replies. */
    private fun keepResources(state: JSONObject, threads: JSONArray): JSONArray {
        val old = state.optJSONArray("threads") ?: return threads
        val byId = (0 until old.length()).map { old.getJSONObject(it) }.filter { it.has("resources") }.associateBy { it.getString("thread_id") }
        for (i in 0 until threads.length()) threads.getJSONObject(i).let { t ->
            byId[t.getString("thread_id")]?.let { if (!t.has("resources")) t.put("resources", it.getJSONArray("resources")) }
        }
        return threads
    }
    /**
     * Reads a shared thread's offers through file streams where the desktop allows it; others keep their Download. While Use
     * Raticode from this phone is off the desktop doesn't say it streams, but an offer too large to download says so itself.
     */
    private fun checkOffers(offers: List<LiveFile>) {
        for (offer in offers) if ((streamed.on || offer.size > FileTransfers.MAX_FILE) && offersChecked.add(offer.id)) {
            val source = StreamedFiles.offer(offer.thread, offer.id)
            streamed.check(source) { info, refused ->
                if (info != null) streamed.add(source, info.name, info.size, offer.id)
                // Not reached: asked again with the next list.
                else if (refused?.code == "offline") offersChecked.remove(offer.id)
            }
        }
    }
    private fun publish() {
        val list = saved.optJSONArray("threads") ?: JSONArray()
        val threadList = (0 until list.length()).map { list.getJSONObject(it).let { item -> item.getString("thread_id") to item.getString("title") } }
        val templates = (0 until list.length()).map { list.getJSONObject(it) }.filter { it.optBoolean("can_create") }
            .map { it.getString("thread_id") to it.getString("title") }
        val local = saved.optJSONArray("messages") ?: JSONArray()
        val messageList = (0 until local.length()).map { local.getJSONObject(it).let { m -> run {
            val p = m.optJSONObject("presentation") ?: JSONObject()
            val trace = p.optJSONObject("trace") ?: JSONObject()
            val attached = m.optJSONArray("attachments") ?: JSONArray()
            LiveMessage(m.getString("id"), m.getString("thread"), m.getString("text"), m.getString("state"), m.optString("detail"),
                m.optString("source_id", m.getString("id")), m.optLong("offset"), p.optString("kind"), p.optString("groupId"),
                trace.keys().asSequence().associateWith { trace.getString(it) },
                (0 until attached.length()).map { attached.getJSONObject(it).let { a -> Attachment(a.getString("id"), a.getString("name"), a.getLong("size")) } },
                p.optBoolean("running"), if (p.has("durationMs")) p.getLong("durationMs") else null, p.optString("completedAt"), p.optBoolean("truncated"),
                if (p.has("startedAt")) p.getLong("startedAt") else null, m.has("source_id"))
        } } }
        val fileObject = saved.optJSONObject("files") ?: JSONObject()
        val fileList = fileObject.keys().asSequence().map { id -> fileObject.getJSONObject(id).let { file ->
            LiveFile(id, file.getString("thread"), file.getString("name"), file.getString("state"), file.getString("direction"), file.getLong("offset"), file.getLong("size"))
        } }.toList()
        // Offers a desktop with file streams may let this phone read at once, at any size.
        val offers = fileList.filter { it.direction == "download" && it.state == "offered" && fileObject.getJSONObject(it.id).getLong("expires_at") > System.currentTimeMillis() / 1000 }
        val marks = saved.optJSONObject("read_marks")
        val contexts = (0 until list.length()).map { list.getJSONObject(it) }.associate { t -> t.getString("thread_id") to ThreadContext(t.optString("provider"), t.optString("model"), t.optLong("revision", 1), t.optString("project_id").takeUnless { it == "null" || it.isBlank() }, t.optString("effort").takeUnless { it == "null" }.orEmpty(), t.optString("group", "active"), t.optBoolean("running"), t.optString("updated_at"), t.optString("permission_mode"), t.optBoolean("can_manage"), t.optBoolean("delete_pending"), ThreadActivity.unread(t, marks), t.optString("read_at")) }
        val catalog = saved.optJSONObject("catalog")
        val available = catalog?.optJSONArray("providers") ?: JSONArray()
        val providerMap = (0 until available.length()).map { available.getJSONObject(it) }.associate { p -> p.getString("id") to p.getJSONArray("models").let { models -> (0 until models.length()).map { models.getString(it) } } }
        val modeMap = (0 until available.length()).map { available.getJSONObject(it) }.associate { p -> p.getString("id") to (p.optJSONArray("permission_modes") ?: JSONArray()).let { a -> (0 until a.length()).map { a.getString(it) } } }
        val defaults = (0 until available.length()).map { available.getJSONObject(it) }.associate { p -> p.getString("id") to p.optString("default_permission", "default") }
        val effortMap = (0 until available.length()).map { available.getJSONObject(it) }.associate { p ->
            p.getString("id") to (p.optJSONObject("efforts") ?: JSONObject()).let { e -> e.keys().asSequence().associateWith { model ->
                e.getJSONArray(model).let { values -> (0 until values.length()).map { values.getString(it) } }
            } }
        }
        val projectList = catalog?.optJSONArray("projects") ?: JSONArray()
        val projectMap = (0 until projectList.length()).map { projectList.getJSONObject(it) }.associate { it.getString("id") to it.getString("name") }
        val resourceMap = (0 until list.length()).map { list.getJSONObject(it) }.filter { it.has("resources") }.associate { t ->
            // The latest synced resource IDs win over the enabled flags from an older reply.
            val enabledIds = t.optJSONArray("resource_ids")?.let { a -> (0 until a.length()).map { a.getString(it) }.toSet() }
            t.getString("thread_id") to t.getJSONArray("resources").let { a -> (0 until a.length()).map { a.getJSONObject(it) }.map {
                Resource(it.getString("id"), it.getString("name"), it.getString("kind"), enabledIds?.contains(it.getString("id")) ?: it.getBoolean("enabled")) } }
        }
        val before = saved.optJSONObject("history_before") ?: JSONObject()
        val beforeMap = before.keys().asSequence().associateWith { before.getLong(it) }
        val hasPeer = saved.has("peer")
        val hasPending = saved.has("pending_peer")
        val draftObject = saved.optJSONObject("drafts") ?: JSONObject()
        val draftMap = draftObject.keys().asSequence().associateWith { draftObject.getString(it) } + pendingDrafts.toMap()
        val fleetSnapshot = saved.optString("fleet")
        val endpoint = lanEndpoint()
        val hasLan = endpoint != null
        val host = endpoint?.optString("host").orEmpty()
        val port = endpoint?.optInt("port")?.toString().orEmpty()
        main.post { lanHost = host; lanPort = port }
        val tailnetOn = DeviceRoutes.tailscaleEnabled(saved)
        val chosen = DeviceRoutes.endpoint(saved.optJSONObject("tailscale")?.optJSONObject("endpoint")) != null
        val tailnet = DeviceRoutes.tailnetEndpoint(saved, saved.optJSONObject("peer") ?: saved.optJSONObject("pending_peer"))
        main.post { tailscaleEnabled = tailnetOn; tailscaleChosen = chosen; tailscaleHost = tailnet?.host.orEmpty(); tailscalePort = tailnet?.port?.toString().orEmpty() }
        publishWake()
        val pendingCreation = (saved.optJSONObject("creations")?.length() ?: 0) > 0
        val held = saved.optJSONObject(HeldSends.KEY)?.let { RemHeld(it.getString("text"), HeldSends.ids(it), it.optJSONObject("reply")?.let(::referenceOf)) }
        val copies = RemAttachments.files(saved)
        val queuedRem = RemSend.queued(saved.optJSONArray("outbox"))
        val pictures = RemPictureDraft.read(saved)
        main.post { remPictureDrafts = pictures; storedAttachments = copies; remHeld = held; remQueued = queuedRem; creatingThread = pendingCreation; permissionModes = modeMap; defaultPermissions = defaults; efforts = effortMap; threadContexts = contexts; threadResources = resourceMap; providers = providerMap; projects = projectMap; historyBefore = beforeMap; creationTemplates = templates; lanAvailable = hasLan; paired = hasPeer; pendingPair = hasPending; storedFiles = fileList; checkOffers(offers); drafts = draftMap; threads = threadList; messages = messageList; fleet = fleetSnapshot }
    }
    companion object {
        /** The desktop control setting as the desktop last reported it, kept in the journal. */
        private const val DESKTOP_CONTROL = "desktop_control"
        private const val NOTICE_CURSOR = "rem_notice_cursor"
        private const val NOTICE_MARK = "rem_notice_mark"
        private const val NOTICE_ROUNDS = "rem_notice_rounds"
        private const val NOTICE_INTERVAL = 10_000L
        private const val PROGRESS_INTERVAL = 15_000L
        private const val ANIMATED = 4 * 1024 * 1024
        private const val PROGRESS_STALE = 120_000L
        private const val SELF_WORK_INTERVAL = 30_000L
        private const val ALERT_REPLY_MILLIS = 120_000L
    }
    override fun onCleared() { stopped = true; viewWriter.shutdown(); imports.cancel(); queuedImports.toList().forEach { if (queuedImports.remove(it)) it.close() }; reconnect = false; activeCandidate?.close(); connection?.close(); streamed.forget(); wifi.close(); tailscale.close(); store.close(); super.onCleared() }
}

/** The workflow approvals in an approval.snapshot. An older desktop also lists requests of kinds this phone no longer has; they are left out. */
@androidx.annotation.RequiresApi(29)
internal fun parseApprovals(list: JSONArray): List<LiveClient.Approval> = (0 until list.length()).map { list.getJSONObject(it) }
    .filter { it.getString("source") == "workflow" }.map { a ->
        val options = a.optJSONArray("options")?.let { o -> (0 until o.length()).map(o::getString) }.orEmpty()
        LiveClient.Approval(a.getString("approval_id"), a.getString("action_digest"), a.getString("source"), a.getString("title"),
            a.getString("summary"), a.getString("requested_at"), a.getBoolean("instruction_required"),
            options, a.optString("reply", "none"), parseApprovalNext(a.optJSONArray("next")))
    }

/** What each answer runs next, as the desktop worked it out when the gate started waiting. */
internal fun parseApprovalNext(list: JSONArray?): List<ApprovalNext> {
    if (list == null) return emptyList()
    fun names(array: JSONArray) = (0 until array.length()).map(array::getString)
    return (0 until list.length()).map { list.getJSONObject(it) }.map { step ->
        ApprovalNext(step.getString("answer"), step.optString("option").ifEmpty { null },
            names(step.getJSONArray("runs")), names(step.getJSONArray("may_run")))
    }
}

/** Not quite silence (the smallest sound there is), which the computer would take for a broken microphone. */
private val HUSH = ByteArray(ComputerLive.CHUNK_BYTES) { index -> if (index % 4 == 0) 1 else 0 }
/** How long a wake phrase waits for a computer that isn't connected, within [ComputerLive.WAKE_CHUNKS]. */
private const val REACH_WAIT_MS = 8000L
private const val MUTE_GRACE_MS = 2000L
private const val STOP_WAIT_MS = 6000L
private const val MIC_RETRIES = 3
private const val MIC_RETRY_MS = 2000L
private const val COMPUTER_SILENT = "Your computer didn't answer. Check the connection and try again."
private const val COMPUTER_BUSY = "Your computer is still busy with your last tap. Try again."
private const val COMPUTER_REFUSES = "Your computer doesn't let this phone use RT Computer Use now. Check this phone in its paired devices."

/** What this phone's microphone does for RT Computer Use: off, waiting for the computer's OK, live voice, or wake word. */
enum class ComputerMicMode { OFF, STARTING, VOICE, WAKE }
