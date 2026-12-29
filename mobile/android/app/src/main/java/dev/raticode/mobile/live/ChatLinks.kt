package dev.raticode.mobile.live

/**
 * Links in desktop messages. Web addresses open in the phone's browser. File links name a
 * file on the paired desktop; tapping one asks the desktop for it with the `files.link`
 * action, which runs no model. The phone sends the link exactly as the message has it plus
 * the message it came from, and the desktop resolves and checks it. The phone never builds
 * a path itself.
 */
sealed interface ChatLink {
    data class Web(val url: String) : ChatLink
    /** [destination] is the link text exactly as written in the message. */
    data class File(val destination: String, val name: String) : ChatLink
}

/**
 * The message a link came from. [kind] is `rem` for Rem's chat (no thread), `thread` for a
 * shared thread, `rem_thread` for a Rem work thread and `ticket` for a ticket's Evidence.
 * [messageId] is the desktop's message ID, or for `ticket` the file's ID in the Evidence.
 */
data class LinkSource(val kind: String, val threadId: String?, val messageId: String,
                      /** For `ticket`, the ticket's address (`ticket_id`, and `scope` rem for older desktops) sent with the file's ID. */
                      val ticket: Map<String, String> = emptyMap()) {
    init {
        require(kind in KINDS && messageId.isNotEmpty() && messageId.length <= 200)
        require((kind == "rem" || kind == "ticket") == (threadId == null))
        require((kind == "ticket") == ticket.isNotEmpty())
    }
    companion object {
        val KINDS = setOf("rem", "thread", "rem_thread", "ticket")
        /** Null when the message can't be named to the desktop; its file links are then shown but not fetched. */
        fun of(kind: String, threadId: String?, messageId: String): LinkSource? = runCatching { LinkSource(kind, threadId, messageId) }.getOrNull()
        /**
         * A file in a ticket's Evidence, named by its ID there. The desktop opens only a file that ticket's workers
         * linked, with the same link; null when the ticket or file can't be named.
         */
        fun evidence(ticketId: String, fileId: String): LinkSource? =
            if (ticketId.isBlank() || ticketId.length > 128) null
            else runCatching { LinkSource("ticket", null, fileId, mapOf("ticket_id" to ticketId, "scope" to "rem")) }.getOrNull()
    }
}

object ChatLinks {
    const val MAX_LINK = 2048
    const val KEY = "files.link:"
    private val scheme = Regex("^[A-Za-z][A-Za-z0-9+.-]*:")
    private val drive = Regex("^[A-Za-z]:[\\\\/]")
    // `src/a.py:12` is a file and line, not a scheme. Same rule as desktop fileLinks.js.
    private val lineSuffix = Regex("(\\.[^:/?#]+):[1-9]\\d*(?::[1-9]\\d*)?$")
    private val bareUrl = Regex("https?://[^\\s<>\"'`]+")
    private val barePath = Regex("(?<![\\w/.~:-])(?:~/|/)(?:[\\w.+@-]+/)+[\\w+@-][\\w.+@-]*\\.[A-Za-z0-9]{1,10}(?::[1-9]\\d*(?::[1-9]\\d*)?)?")

    /** Classifies a Markdown link destination; null when the phone should not act on it. */
    fun classify(destination: String): ChatLink? {
        val value = destination.trim()
        if (value.isEmpty() || value.length > MAX_LINK || value.any { it.isISOControl() }) return null
        if (value.startsWith("#") || value.startsWith("//")) return null
        if (drive.containsMatchIn(value) || value.startsWith("\\\\")) return ChatLink.File(value, fileName(value))
        val schemeFree = value.split('?', '#').first().replace(lineSuffix, "$1")
        val found = scheme.find(schemeFree)?.value?.dropLast(1)?.lowercase()
        return when (found) {
            null -> ChatLink.File(value, fileName(value))
            "file" -> ChatLink.File(value, fileName(value))
            "http", "https" -> value.takeIf(::webAddress)?.let { ChatLink.Web(it) }
            else -> null
        }
    }

    /**
     * [value] when it is a web address the phone may hand to a browser (http or https with a host and no user info),
     * otherwise null. Links the computer sends outside chat, such as a post's address, go through this too, so a
     * changed computer can't make a tap open another app's scheme, a `content:` file or a `file:` path.
     */
    fun web(value: String?): String? = (value?.let(::classify) as? ChatLink.Web)?.url

    // Characters that reorder the text around them, so "https://evil.com/moc.knab//:sptth" can read "https://bank.com/…".
    private val reordering = Regex("[\\u061C\\u200E\\u200F\\u202A-\\u202E\\u2066-\\u2069]")
    // Characters nobody sees in a name: format and control characters, hair-thin spaces, fillers, and marks that join
    // the letter before. One beside the dot of "bank.com" would stop it from being read as a site.
    private val unseen = Regex("[\\p{Cf}\\p{Cc}\\p{M}\\u115F\\u1160\\u2000-\\u200A\\u202F\\u205F\\u3164\\uFFA0]")
    private const val OCTET = "(?:25[0-5]|2[0-4][0-9]|[01]?[0-9]?[0-9])"
    // The sites a label can name: whatever follows http(s)://, a name such as "bank.com", and an IP address.
    private val afterScheme = Regex("https?://([\\p{L}\\p{N}._~%:@\\[\\]-]+)")
    private val namedSite = Regex("(?:[\\p{L}\\p{N}-]+\\.)+\\p{L}[\\p{L}\\p{N}-]+")
    private val ipv4 = Regex("(?<![0-9.])(?:$OCTET\\.){3}$OCTET(?!\\.?[0-9])")
    private val ipv6 = Regex("(?<![\\p{L}\\p{N}:])(?:[0-9a-f:]*::[0-9a-f:.]*|(?:[0-9a-f]{1,4}:){7}[0-9a-f]{1,4})(?![\\p{L}\\p{N}:])")

    /** [text] without the characters that change the order later ones are drawn in; a link must read as it is. */
    fun inOrder(text: String): String = if (reordering.containsMatchIn(text)) text.replace(reordering, "") else text

    /**
     * The site [link] opens, when its [label] names another one, so "https://bank.com" can't open evil.com unseen.
     * The label is read as it looks: without characters nobody sees, and with wide or look-alike dots, letters and
     * digits as plain ones. Null when they agree or the label names no site: then the browser's address bar shows
     * where it went.
     */
    fun otherSite(label: String, link: ChatLink): String? {
        val host = (link as? ChatLink.Web)?.let { runCatching { java.net.URI(it.url).host }.getOrNull() }?.lowercase() ?: return null
        val read = java.text.Normalizer.normalize(label.replace(unseen, ""), java.text.Normalizer.Form.NFKC)
            .replace(unseen, "").replace('\u3002', '.').lowercase()
        val named = afterScheme.findAll(read).map { it.groupValues[1].substringAfterLast('@').replace(Regex(":[0-9]*$"), "") } +
            listOf(namedSite, ipv4, ipv6).asSequence().flatMap { it.findAll(read) }.map { it.value }
        val opened = siteName(host)
        return host.takeIf { named.map(::siteName).filter { site -> site.any(Char::isLetterOrDigit) }.any { site -> opened != site && !opened.endsWith(".$site") } }
    }

    private fun siteName(host: String): String = host.trim('[', ']').trimEnd('.').removePrefix("www.")

    private fun webAddress(value: String): Boolean = runCatching {
        val uri = java.net.URI(value)
        !uri.host.isNullOrBlank() && uri.rawUserInfo == null
    }.getOrDefault(false)

    /** Mentions from the desktop, bounded and longest first so a longer path wins over its own prefix. */
    fun mentions(values: List<String>): List<String> = values.asSequence()
        .filter { (it.startsWith("/") || it.startsWith("~/")) && it.length in 2..1024 && it.none(Char::isISOControl) }
        .distinct().take(32).sortedByDescending { it.length }.toList()

    /**
     * A full path the desktop found in Rem's text. The link is the text as written, which the desktop
     * reads exactly, so spaces, "#" and "?" stay part of the name.
     */
    fun mention(text: String): ChatLink.File = ChatLink.File(text, text.trimEnd('/').substringAfterLast('/').ifBlank { "File" }.take(160))

    // Like the desktop's fileMentions.js, a mention starts where a path can start, not partway into one.
    private val mentionStart = Regex("[\\s(\\[{<\"'`*_]")

    /** Where each mention appears in [text], earliest first and never overlapping; longer mentions win ties. */
    fun mentioned(text: String, mentions: List<String>): List<Pair<IntRange, ChatLink>> {
        val found = mutableListOf<Pair<IntRange, ChatLink>>()
        var cursor = 0
        while (cursor < text.length) {
            var best: Pair<Int, String>? = null
            for (mention in mentions) {
                var index = text.indexOf(mention, cursor)
                while (index > 0 && !mentionStart.matches(text[index - 1].toString())) index = text.indexOf(mention, index + 1)
                if (index >= 0 && (best == null || index < best.first)) best = index to mention
            }
            val (index, mention) = best ?: break
            found.add(index until index + mention.length to mention(mention))
            cursor = index + mention.length
        }
        return found
    }

    /** Links in a stretch of plain text: the desktop's mentions first, then addresses and paths found here. */
    fun inText(text: String, mentions: List<String>): List<Pair<IntRange, ChatLink>> {
        val found = mentioned(text, mentions).toMutableList()
        for (item in bare(text)) if (found.none { it.first.first <= item.first.last && item.first.first <= it.first.last }) found.add(item)
        return found.sortedBy { it.first.first }
    }

    /**
     * Inline code that is exactly a link: a mention, a web or file: address, or a full path. Other code,
     * such as `npm test` or `src/a.py`, stays plain.
     */
    fun inCode(code: String, mentions: List<String>): ChatLink? {
        val value = code.trim()
        if (value.isEmpty()) return null
        if (value in mentions) return mention(value)
        if (value.startsWith("http://", true) || value.startsWith("https://", true) || value.startsWith("file:", true)) return classify(value)
        return bare(value).singleOrNull()?.takeIf { it.first == 0 until value.length }?.second
    }

    /** The file's own name, for the download sheet. */
    fun fileName(destination: String): String {
        var path = destination.split('?', '#').first()
        if (path.startsWith("file:", ignoreCase = true)) path = path.substring(5)
        path = path.replace(lineSuffix, "$1")
        val decoded = runCatching { java.net.URLDecoder.decode(path.replace("+", "%2B"), "UTF-8") }.getOrDefault(path)
        return decoded.trimEnd('/', '\\').substringAfterLast('/').substringAfterLast('\\').ifBlank { "File" }.take(160)
    }

    /**
     * Web addresses and absolute file paths written as plain text, like desktop GitHub-style
     * autolinks. Each match keeps the text as written, minus trailing sentence punctuation.
     */
    fun bare(text: String): List<Pair<IntRange, ChatLink>> {
        val found = mutableListOf<Pair<IntRange, ChatLink>>()
        for (match in bareUrl.findAll(text) + barePath.findAll(text)) {
            val raw = trimTrailing(match.value)
            if (raw.isEmpty()) continue
            val range = match.range.first until match.range.first + raw.length
            if (found.any { it.first.first <= range.last && range.first <= it.first.last }) continue
            classify(raw)?.let { found.add(range to it) }
        }
        return found.sortedBy { it.first.first }
    }

    private fun trimTrailing(value: String): String {
        var end = value.length
        while (end > 0) {
            val c = value[end - 1]
            end = when {
                c in ".,;:!?*_~" -> end - 1
                c == ')' && value.substring(0, end).count { it == '(' } < value.substring(0, end).count { it == ')' } -> end - 1
                c == ']' && value.substring(0, end).count { it == '[' } < value.substring(0, end).count { it == ']' } -> end - 1
                else -> break
            }
        }
        return value.substring(0, end)
    }
}
