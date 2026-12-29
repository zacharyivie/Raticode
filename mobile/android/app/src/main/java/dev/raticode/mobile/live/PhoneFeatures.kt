package dev.raticode.mobile.live

/**
 * Which pages work on this phone alone and which need the paired computer. Before pairing, the app keeps its bottom bar
 * and More: a page that works on the phone opens as usual, and one that needs the computer says why, with the pairing
 * controls under it. A page that isn't listed here needs the computer, so a new desktop page never opens unpaired by
 * accident.
 */
object PhoneFeatures {
    /** A page that works without a computer, as the pairing screen offers it: its name, a shorter one for a tile, and what it does. */
    data class OnPhone(val page: String, val title: String, val line: String, val short: String = title)

    /** Offered on the pairing screen, in this order. */
    val offered = listOf(
        OnPhone("Browser", "Browser", "Browse the web in Raticode (chromium) or Raticode (gecko)"),
        OnPhone("Kanban", "Board", "Plan tickets on a board kept on this phone"),
        OnPhone("Explorer", "Files", "Open files from folders you choose on this phone"),
        OnPhone("Voice", "Voice assistant", "Calls, texts, timers and other phone commands by voice", short = "Voice"),
    )

    /** Pages that need no computer: [offered], plus More and the phone's own settings pages reached from it. */
    private val onPhone = offered.map { it.page }.toSet() + setOf("More", "NavBar", "People", "AppLock", "OpenWith", "Storage")

    /** Why each page needs the computer, shown on that page until the phone is paired. */
    private val reasons = mapOf(
        "Rem" to "Rem runs on your computer. Pair this phone to chat with Rem and follow its tasks here.",
        "Threads" to "Threads are conversations on your computer. Pair this phone to read and continue them here.",
        "Chat" to "Threads are conversations on your computer. Pair this phone to read and continue them here.",
        "Files" to "A thread's files are on your computer. Pair this phone to send and receive them.",
        "Workflows" to "Workflows run on your computer. Pair this phone to see, run and stop them here.",
        "Approvals" to "Approvals are decisions your computer's workflows wait for. Pair this phone to answer them here.",
        "Settings" to "These are Raticode's settings on your computer. Pair this phone to change them here.",
        "Usage" to "Usage shows your computer's provider limits and activity. Pair this phone to see them here.",
        "Computers" to "Worker limits belong to your computers. Pair this phone to see them here.",
        "SelfWork" to "Self-work is Rem working on your computer. Pair this phone to follow and set it here.",
        "SourceControl" to "Source control reads the Git repositories of projects open on your computer. Pair this phone to see them here.",
        "Developer" to "The developer log is your computer's application log. Pair this phone to follow it here.",
        "Posts" to "Social posts are drafted and published by Raticode on your computer. Pair this phone to review them here.",
    )
    private const val GENERIC = "This page shows Raticode on your computer. Pair this phone to use it here."

    /** True when [page] can't work until the phone is paired with a computer. */
    fun needsComputer(page: String) = page !in onPhone

    /** Why [page] needs the computer, for its pairing screen. */
    fun reason(page: String) = reasons[page] ?: GENERIC

    /** The More row's line for a page that needs the computer, on a phone that isn't paired. */
    const val MORE_LINE = "Needs your computer. Pair to use it"
}
