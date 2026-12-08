package dev.raticode.mobile.live

/**
 * When Rem's message box on the phone can send, as on the desktop: Rem replying, or an earlier message still on its
 * way to the desktop, never stops the next one. The desktop keeps each message unread and Rem reads them together
 * after its quiet wait ([RemHome.WAITING]), so you can send several in a row. The box empties the moment you tap Send,
 * ready for the next message; one the phone couldn't queue comes back ahead of anything typed meanwhile.
 */
object RemSend {
    /** The longest message the phone sends ([LiveClient.sendRemMessage]). */
    const val MAX_CHARS = 4000
    /** The most files one message carries, its own and those an edit keeps. */
    const val MAX_FILES = 8

    /**
     * Whether Send works. Only a message waiting on this phone for its files ([held]) holds the next one back, so it
     * can't overtake it. [filesReady]: none of this message's files stopped uploading. [reading]: files still being
     * read into the message. [editCanSend]: false while an edit waits on a message Rem has read meanwhile.
     */
    fun canSend(connected: Boolean, held: Boolean, filesReady: Boolean, reading: Boolean, editCanSend: Boolean, hasContent: Boolean): Boolean =
        connected && !held && filesReady && !reading && editCanSend && hasContent

    /** Whether a suggested reply under Rem's newest message sends on a tap; Rem replying doesn't stop it either. */
    fun canFollowUp(connected: Boolean, desktopControl: Boolean, held: Boolean): Boolean = connected && desktopControl && !held

    /** The message box's words when a message the phone couldn't queue comes back: its own [sent] words, then what was [typed] since. */
    fun restoredDraft(sent: String, typed: String): String =
        listOf(sent, typed).filter { it.isNotBlank() }.joinToString("\n").take(MAX_CHARS)

    /** The message box's files when such a message comes back: its own [sent] files first, then any added since. */
    fun restoredFiles(sent: List<String>, added: List<String>, max: Int): List<String> = (sent + added).distinct().take(max)

    /** What the empty message box says. */
    fun placeholder(connected: Boolean, held: Boolean, replying: Boolean, hasFiles: Boolean, severalRems: Boolean): String = when {
        !connected -> "Rem isn't connected"
        held -> "Your message sends once its files upload"
        replying -> REPLYING
        hasFiles -> "Add a note about the attached file"
        else -> Rems.hint(severalRems)
    }

    /** Why a message sent while another waits on this phone for its files ([LiveClient.remHeld]) didn't go. */
    const val BEHIND_HELD = "Your last message is still waiting for its files to upload, so this one wasn't sent. Send it again once that one has gone."

    /** The box while Rem replies, as on the desktop: what you type now joins the messages Rem reads next. */
    const val REPLYING = "Rem is replying… keep typing"
}
