package dev.raticode.mobile.live

/**
 * What the connected desktop told this phone it takes, from its overview (and, for a few, its Rem home view).
 * An older desktop rejects an op it doesn't know and closes the session, so the phone sends each one only after
 * the matching field is on. Every field is false until this session's overview arrives: a reconnect or desktop
 * control turning off goes back to [NONE] in one assignment.
 */
data class DesktopFeatures(
    /** The desktop fetches message images for the phone. */
    val media: Boolean = false,
    /** The desktop sends the file behind a tapped file link. */
    val fileLinks: Boolean = false,
    /** The desktop offers any Rem chat attachment with `rem.attachment`. */
    val attachmentFiles: Boolean = false,
    /** The desktop takes file streams: files of any size, read while they load, and small pictures of them. */
    val fileStreams: Boolean = false,
    /** The desktop sends result cards, progress and source previews (`media.preview`). */
    val richResults: Boolean = false,
    /** Voice tidying is on in desktop Settings, so dictations go through `rem.tidy`. */
    val voiceTidy: Boolean = false,
    /** The desktop takes `rem.run.retry_review`. */
    val reviewRetry: Boolean = false,
    /** The desktop takes `rem.run.pause` and `rem.run.resume`. */
    val runPause: Boolean = false,
    /** The desktop answers `rem.decisions` and takes `rem.decision.change`. */
    val remDecisions: Boolean = false,
    /** The desktop answers `rem.draft` with Rem's reply as it is written. */
    val draftDeltas: Boolean = false,
    /** The desktop accepts thread.manage `read` and `unread`. */
    val threadRead: Boolean = false,
    /** The desktop takes thread.manage `delete_permanently`. */
    val threadPurge: Boolean = false,
    /** The desktop takes `thread.edit` and `thread.fork`. */
    val threadEditFork: Boolean = false,
    /** The desktop answers `provider.accounts` and takes an `account` with thread creation and settings. */
    val threadAccounts: Boolean = false,
    /** The desktop takes `provider.account.sign_in`; needs [threadAccounts]. */
    val accountSignIn: Boolean = false,
    /** The desktop answers `rem.notices`, the read behind Rem's chat alerts. */
    val remNotices: Boolean = false,
    /** `rem.notices` takes `include` and `mark`. An older desktop must never be sent them. */
    val remNoticesFilter: Boolean = false,
    /** `rem.notices` takes the `workflow` switch; needs [remNoticesFilter]. */
    val remNoticesWorkflow: Boolean = false,
    /** The desktop shows workflows to the phone. */
    val workflows: Boolean = false,
    /** The desktop answers `workflows.runs`. */
    val workflowRuns: Boolean = false,
    /** The desktop lists triggers and takes `workflows.trigger` and `workflows.triggers.pause`. */
    val workflowTriggers: Boolean = false,
    /** The desktop shows each trigger's approval and takes workflows.trigger.changes and .approve. */
    val workflowTriggerApproval: Boolean = false,
    /** The desktop answers `workflows.failure`. */
    val workflowFailures: Boolean = false,
    /** The desktop takes Try another model on a workflow's tests. */
    val workflowTests: Boolean = false,
    /** The desktop answers `source_control.list` and `source_control.read`. */
    val sourceControl: Boolean = false,
    /** The desktop also answers `source_control.history`, `.commit` and `.diff`. */
    val sourceControlHistory: Boolean = false,
    /** The desktop answers `files.list` and `files.text` and takes `files.open`. */
    val fileExplorer: Boolean = false,
    /** The desktop answers `developer.log`. */
    val developerLog: Boolean = false,
    /** The desktop answers `browser.tabs` and takes `browser.open`. */
    val browser: Boolean = false,
    /** The desktop answers `posts.list` and takes `posts.decide`. */
    val posts: Boolean = false,
    /** RT Computer Use is on: the desktop answers `computer.status` and takes `computer.control`. */
    val computerUse: Boolean = false,
    /** RT Computer Use's live channel: the desktop pushes the card's state and takes `live.*` records (ComputerLive). */
    val computerLive: Boolean = false,
    val phoneTools: Boolean = false,
    /** Live voice starts from a phrase this phone heard the wake word in (`live.control`'s `wake`). */
    val computerWake: Boolean = false,
    /** The desktop answers `computers.list` and takes `computers.set`. */
    val computers: Boolean = false,
    /** The desktop answers `computers.placement` and takes `computers.place`. */
    val computerPlacement: Boolean = false,
    /** The desktop takes Run there (`computers.run_there`). */
    val runThere: Boolean = false,
    /** The desktop has several Rems: it answers [Rems.READ] and takes [Rems.CHANGE]. */
    val rems: Boolean = false,
    /** The desktop takes [RemTaskForm.EDIT] and Done when lines with a new task. */
    val remTaskEdit: Boolean = false,
    /** Mark all read can send the displayed conversation threads in one action. */
    val remConversationReads: Boolean = false,
    /** Conversation renames can include the name shown when editing started. */
    val remConversationRenames: Boolean = false,
    /** The desktop has the global board and Rem's self-work. */
    val kanban: Boolean = false,
    /** The board lists its people and the desktop takes `kanban.participant`; needs [kanban]. */
    val kanbanParticipants: Boolean = false,
    /** The desktop keeps each ticket's history and takes comments; needs [kanban]. */
    val kanbanComments: Boolean = false,
) {
    /**
     * Why the desktop can't take [op] as a desktop action, as the line the phone shows, or null when it can.
     * Board actions and file explorer opens have their own checks. Only meaningful once this session's overview
     * arrived: before that every field is off, so a gate goes through [FeatureGate.of].
     */
    fun actionUpdate(op: String): String? = when {
        Workflows.isWorkflowOp(op) && !workflows -> Workflows.UPDATE_DESKTOP
        op == DesktopBrowser.OPEN && !browser -> DesktopBrowser.UPDATE_DESKTOP
        op in Posts.ACTIONS && !posts -> Posts.UPDATE_DESKTOP
        op in ComputerRemote.ACTIONS && !computerUse -> ComputerRemote.UPDATE_DESKTOP
        Computers.blocked(op, computers) -> Computers.UPDATE_DESKTOP
        Computers.placementBlocked(op, computerPlacement) -> Computers.UPDATE_PLACEMENT
        RunThere.blocked(op, runThere) -> RunThere.UPDATE_DESKTOP
        (op == RunPause.PAUSE || op == RunPause.RESUME) && !runPause -> RunPause.UPDATE_DESKTOP
        op == RemDecisions.CHANGE && !remDecisions -> RemDecisions.UPDATE_DESKTOP
        op == RemTaskForm.EDIT && !remTaskEdit -> RemTaskForm.UPDATE_DESKTOP
        (op == Workflows.TRIGGER || op == Workflows.PAUSE) && !workflowTriggers -> Workflows.UPDATE_TRIGGERS
        op == Workflows.APPROVE && !workflowTriggerApproval -> Workflows.UPDATE_APPROVAL
        op in Workflows.TEST_ACTIONS && !workflowTests -> Workflows.UPDATE_TESTS
        else -> null
    }

    companion object {
        /** Nothing reported yet this session. */
        val NONE = DesktopFeatures()

        /** What [overview] reports, with each extension that builds on another off unless both are on. */
        fun from(overview: DesktopOverview) = DesktopFeatures(
            media = overview.media,
            fileLinks = overview.fileLinks,
            attachmentFiles = overview.attachmentFiles,
            fileStreams = overview.fileStreams,
            richResults = overview.richResults,
            voiceTidy = overview.voiceTidy,
            reviewRetry = overview.reviewRetry,
            runPause = overview.runPause,
            remDecisions = overview.remDecisions,
            draftDeltas = overview.draftDeltas,
            threadRead = overview.threadRead,
            threadPurge = overview.threadPurge,
            threadEditFork = overview.threadEditFork,
            threadAccounts = overview.threadAccounts,
            accountSignIn = overview.threadAccounts && overview.accountSignIn,
            remNotices = overview.remNotices,
            remNoticesFilter = overview.remNoticesFilter,
            remNoticesWorkflow = overview.remNoticesFilter && overview.remNoticesWorkflow,
            workflows = overview.workflows,
            workflowRuns = overview.workflowRuns,
            workflowTriggers = overview.workflowTriggers,
            workflowTriggerApproval = overview.workflowTriggerApproval,
            workflowFailures = overview.workflowFailures,
            workflowTests = overview.workflowTests,
            sourceControl = overview.sourceControl,
            sourceControlHistory = overview.sourceControlHistory,
            fileExplorer = overview.fileExplorer,
            developerLog = overview.developerLog,
            browser = overview.browser,
            posts = overview.posts,
            computerUse = overview.computerUse,
            phoneTools = overview.phoneTools,
            computerLive = overview.computerUse && overview.computerLive,
            computerWake = overview.computerUse && overview.computerLive && overview.computerWake,
            computers = overview.computers,
            computerPlacement = overview.computerPlacement,
            runThere = overview.runThere,
            rems = overview.rems,
            remTaskEdit = overview.remTaskEdit,
            remConversationReads = overview.remConversationReads,
            remConversationRenames = overview.remConversationRenames,
            kanban = overview.kanban,
            kanbanParticipants = overview.kanban && overview.kanbanParticipants,
            kanbanComments = overview.kanban && overview.kanbanComments,
        )
    }
}

/**
 * What the phone does with a tap that needs one of the desktop's features. Every reconnect clears what the
 * desktop said until its overview answers again, while the screen still shows what the last session read,
 * so "not reported" alone must never mean "update your computer".
 */
enum class FeatureGate {
    /** The desktop said it takes it: send it now. */
    SEND,
    /** This session's overview hasn't answered yet, as just after reconnecting: hold the tap until it does. */
    WAIT,
    /** This session's overview says the desktop doesn't take it: say to update Raticode on the computer. */
    UPDATE;

    companion object {
        /** [supported] is the feature's field now; [known] is whether this session's overview has answered. */
        fun of(supported: Boolean, known: Boolean) = when {
            supported -> SEND
            known -> UPDATE
            else -> WAIT
        }
    }
}
