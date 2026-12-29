package dev.raticode.mobile.ui

import android.content.ClipData
import android.content.ClipboardManager
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.luminance
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.*
import androidx.compose.foundation.text.appendInlineContent
import androidx.compose.ui.text.font.*
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import dev.raticode.mobile.live.ChatImageMode
import dev.raticode.mobile.live.ChatLink
import dev.raticode.mobile.live.ChatLinks
import dev.raticode.mobile.live.CodeHighlight
import dev.raticode.mobile.live.LinkSource
import dev.raticode.mobile.live.RemChartSpec
import kotlinx.coroutines.delay
import org.commonmark.ext.gfm.strikethrough.Strikethrough
import org.commonmark.ext.gfm.strikethrough.StrikethroughExtension
import org.commonmark.ext.gfm.tables.TableBlock
import org.commonmark.ext.gfm.tables.TableCell
import org.commonmark.ext.gfm.tables.TableHead
import org.commonmark.ext.gfm.tables.TableRow
import org.commonmark.ext.gfm.tables.TablesExtension
import org.commonmark.ext.task.list.items.TaskListItemMarker
import org.commonmark.ext.task.list.items.TaskListItemsExtension
import org.commonmark.node.*
import org.commonmark.parser.Parser

/** GitHub-style Markdown, as the desktop renders it: tables, strikethrough and task lists. */
private val markdownParser = Parser.builder()
    .extensions(listOf(TablesExtension.create(), StrikethroughExtension.create(), TaskListItemsExtension.create()))
    .build()

/** Opens a tapped link: web addresses in the browser, file links by asking the desktop for the file. */
internal fun interface ChatLinkHandler { fun open(link: ChatLink, source: LinkSource?) }
internal val LocalChatLinks = staticCompositionLocalOf<ChatLinkHandler?> { null }

/**
 * [mentions] are full paths the desktop found in the text (longest first); they link exactly as written.
 * [tickets] are board tickets the desktop found by key; each key shows as the pill in [inline]. In a table cell
 * ([inTable]) it shows only the key, as a link [keyWidths] wide, so the pill's title can't spill into the next column.
 */
internal class LinkContext(val handler: ChatLinkHandler?, val source: LinkSource?, val style: TextLinkStyles, val mentions: List<String> = emptyList(),
                           val tickets: Map<String, dev.raticode.mobile.live.RemTicket> = emptyMap(),
                           val inline: Map<String, androidx.compose.foundation.text.InlineTextContent> = emptyMap(),
                           val keyWidths: Map<String, Dp> = emptyMap(), val inTable: Boolean = false,
                           val images: ChatImageMode = ChatImageMode.TAP) {
    /** The same links for text in a table cell. */
    fun inTableCell() = LinkContext(handler, source, style, mentions, tickets, inline, keyWidths, inTable = true, images = images)
}

/**
 * CommonMark parsing avoids showing markup delimiters in thoughts and replies. No HTML execution.
 * [source] names the desktop message, so a tapped file link can be fetched from it. [mentions] are the full
 * paths of existing desktop files in the text, from the desktop; paths with spaces link only through them.
 */
/** Text sizes and block spacing for Markdown. Shared threads use desktop's thread sizes; Rem chat keeps its own. */
internal data class MarkdownStyle(val body: TextStyle, val compactBody: TextStyle, val spacing: Dp, val compactSpacing: Dp, val headings: List<TextStyle>,
                                   val listSpacing: Dp)

internal val LocalMarkdownStyle = staticCompositionLocalOf<MarkdownStyle?> { null }

/** Desktop thread Markdown: 14px text on 24px lines, 16px between blocks, 24/20/16/14/14/12px headings. */
@Composable
internal fun threadMarkdownStyle(): MarkdownStyle {
    val type = MaterialTheme.typography
    fun heading(size: Int, line: Int) = type.bodyMedium.copy(fontSize = size.sp, lineHeight = line.sp, fontWeight = FontWeight.SemiBold)
    return MarkdownStyle(type.bodyMedium.copy(lineHeight = 22.sp), type.bodySmall.copy(lineHeight = 20.sp), 14.dp, 8.dp,
        listOf(heading(24, 30), heading(20, 26), heading(16, 22), heading(14, 20), heading(14, 20), heading(12, 18)), 4.dp)
}

@Composable
private fun markdownStyle(): MarkdownStyle = LocalMarkdownStyle.current ?: MaterialTheme.typography.let { type ->
    MarkdownStyle(type.bodyLarge, type.bodySmall, 6.dp, 6.dp, listOf(type.titleLarge, type.titleMedium) + List(4) { type.titleSmall }, 6.dp)
}

/**
 * [images] is how web images load, by the desktop's rules: a reply's RemMessage.imageMode, [ChatImageMode.LOAD] for an
 * opened file, [ChatImageMode.NONE] for ticket text, and tap-to-load ([ChatImageMode.TAP]) everywhere else.
 */
@Composable
internal fun ChatMarkdown(value: String, compact: Boolean = false, source: LinkSource? = null, mentions: List<String> = emptyList(),
                          images: ChatImageMode = ChatImageMode.TAP) {
    val document = remember(value) { markdownParser.parse(value) }
    val color = MaterialTheme.colorScheme.primary
    // Board ticket keys the desktop found on the board show as pills; Rem's chat provides them.
    val known = LocalRemTickets.current
    val named = remember(value, known) { dev.raticode.mobile.live.TicketMentions.keys(value).filter { it in known } }
    val tickets = remember(named, known) { named.associateWith { known.getValue(it) } }
    // Tables draw keys in their cells' text style, so the key-only link is measured in it.
    val ticketInline = ticketInlineContent(named, tickets, tableTextStyle())
    val links = LinkContext(LocalChatLinks.current, source,
        TextLinkStyles(SpanStyle(color = color, textDecoration = TextDecoration.Underline), pressedStyle = SpanStyle(color = color, background = color.copy(alpha = .14f))),
        mentions, tickets, ticketInline.content, ticketInline.keyWidths, images = images)
    val style = markdownStyle()
    Column(verticalArrangement = Arrangement.spacedBy(if (compact) style.compactSpacing else style.spacing)) { MarkdownBlocks(document, compact, links) }
}

@Composable
private fun MarkdownBlocks(parent: Node, compact: Boolean, links: LinkContext) {
    val style = markdownStyle()
    val body = if (compact) style.compactBody else style.body
    var node = parent.firstChild
    while (node != null) {
        val block = node
        when (block) {
            is FencedCodeBlock -> {
                val language = CodeHighlight.language(block.info.orEmpty())
                val chart = if (language == "rem-chart") remember(block.literal) { RemChartSpec.parse(block.literal) } else null
                if (chart != null) RemChartView(chart) else CodeBlock(block.literal, language)
            }
            is IndentedCodeBlock -> CodeBlock(block.literal, "")
            is BulletList, is OrderedList -> {
                var child = block.firstChild
                var number = (block as? OrderedList)?.markerStartNumber ?: 1
                // Items sit closer together than blocks, like desktop's space-y-1 lists.
                Column(verticalArrangement = Arrangement.spacedBy(style.listSpacing)) { while (child != null) {
                    val task = child.firstChild as? TaskListItemMarker
                    val marker = when {
                        task != null -> if (task.isChecked) "☑ " else "☐ "
                        block is OrderedList -> "${number++}. "
                        else -> "• "
                    }
                    Row {
                        Text(marker, Modifier.alignByBaseline().semantics { if (task != null) contentDescription = if (task.isChecked) "Done" else "Not done" },
                            style = body)
                        Column(Modifier.weight(1f).alignByBaseline()) { MarkdownBlocks(child!!, compact, links) }
                    }
                    child = child.next
                } }
            }
            is TaskListItemMarker -> {}
            // The rule grows with the quote instead of stopping after one line.
            is BlockQuote -> Row(Modifier.height(IntrinsicSize.Min)) {
                Box(Modifier.width(2.dp).fillMaxHeight().background(MaterialTheme.colorScheme.outline))
                Column(Modifier.padding(start = 10.dp)) { MarkdownBlocks(block, compact, links) }
            }
            is ThematicBreak -> HorizontalDivider()
            is TableBlock -> MarkdownTable(block, links)
            is Heading -> Text(inlineMarkdown(block, links), Modifier.semantics { heading() },
                style = style.headings[(block.level - 1).coerceIn(0, style.headings.lastIndex)], inlineContent = links.inline)
            else -> {
                // Images render below their paragraph's text, in order, like desktop's inline images. Without images
                // their alt text stays in the paragraph instead.
                val text = inlineMarkdown(block, links)
                val shown = if (links.images == ChatImageMode.NONE) emptyList() else markdownImages(block)
                if (text.isNotBlank() || shown.isEmpty())
                    Text(text, style = body, inlineContent = links.inline)
                shown.forEach { (url, alt) -> ChatImageView(url, alt, links.images) }
            }
        }
        node = block.next
    }
}

/** Token colors that keep at least 4.5:1 on the code background in light and dark themes. */
@Composable
internal fun codeTokenStyles(): Map<CodeHighlight.Kind, SpanStyle?> {
    val dark = MaterialTheme.colorScheme.surface.luminance() < .5f
    return CodeHighlight.Kind.entries.associateWith { kind ->
        when (kind) {
            CodeHighlight.Kind.KEYWORD -> SpanStyle(color = if (dark) Color(0xFFC4B5FD) else Color(0xFF6D28D9), fontWeight = FontWeight.SemiBold)
            CodeHighlight.Kind.STRING -> SpanStyle(color = if (dark) Color(0xFF5EEAD4) else Color(0xFF0F766E))
            CodeHighlight.Kind.NUMBER -> SpanStyle(color = if (dark) Color(0xFFFCD34D) else Color(0xFF92400E))
            CodeHighlight.Kind.COMMENT -> SpanStyle(color = if (dark) Color(0xFF94A3B8) else Color(0xFF475569), fontStyle = FontStyle.Italic)
            CodeHighlight.Kind.TAG -> SpanStyle(color = if (dark) Color(0xFFF9A8D4) else Color(0xFFBE185D))
            CodeHighlight.Kind.TEXT -> null
        }
    }
}

/** A code block that scrolls sideways instead of wrapping, with a Copy button like the desktop's. */
@Composable
private fun CodeBlock(value: String, language: String) {
    val code = value.trimEnd()
    val styles = codeTokenStyles()
    val text = remember(code, language, styles) {
        buildAnnotatedString {
            for (token in CodeHighlight.tokenize(code, language)) {
                val style = styles[token.kind]
                if (style == null) append(token.text) else withStyle(style) { append(token.text) }
            }
        }
    }
    val context = LocalContext.current
    var copied by remember { mutableStateOf(false) }
    LaunchedEffect(copied) { if (copied) { delay(2000); copied = false } }
    Column(Modifier.fillMaxWidth().clip(RoundedCornerShape(8.dp)).border(1.dp, MaterialTheme.colorScheme.outlineVariant, RoundedCornerShape(8.dp))
        .background(MaterialTheme.colorScheme.surface)) {
        Text(text, Modifier.horizontalScroll(rememberScrollState()).padding(horizontal = 10.dp, vertical = 8.dp),
            fontFamily = FontFamily.Monospace, style = MaterialTheme.typography.bodySmall, softWrap = false)
        HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
        TextButton(onClick = {
            context.getSystemService(ClipboardManager::class.java)?.setPrimaryClip(ClipData.newPlainText("Code", code))
            copied = true
        }, Modifier.align(Alignment.End).semantics { liveRegion = LiveRegionMode.Polite }) {
            Text(if (copied) "Copied" else "Copy code", style = MaterialTheme.typography.labelMedium)
        }
    }
}

/** Text in Markdown table cells. */
@Composable
private fun tableTextStyle() = MaterialTheme.typography.bodyMedium

/** Room a table cell's text has on each side. */
private val TABLE_CELL_PADDING = 8.dp

/**
 * How wide each table column is: its longest cell at about 8 dp a character, within 64 to 260 dp, and never narrower than
 * the widest ticket key link in it, which can't wrap. [rows] are each row's cells.
 */
internal fun tableColumnWidths(rows: List<List<TableCell>>, links: LinkContext): List<Dp> {
    val columns = rows.maxOfOrNull { it.size } ?: 0
    return (0 until columns).map { column ->
        val cells = rows.mapNotNull { it.getOrNull(column) }
        val longest = cells.maxOfOrNull(::plainLength) ?: 0
        val keys = cells.maxOfOrNull { cell ->
            dev.raticode.mobile.live.TicketMentions.inText(linkableText(cell), links.tickets)
                .maxOfOrNull { (_, ticket) -> links.keyWidths[ticket.key]?.value ?: 0f } ?: 0f
        } ?: 0f
        maxOf((longest * 8 + 24).coerceIn(64, 260).dp, keys.dp + TABLE_CELL_PADDING * 2)
    }
}

/** A cell's text where ticket keys become links: not code, and not inside a link. */
private fun linkableText(node: Node): String = buildString {
    fun visit(parent: Node) {
        var child = parent.firstChild
        while (child != null) {
            when (child) { is org.commonmark.node.Text -> append(child.literal).append(' '); is Code, is Link -> {}; else -> visit(child) }
            child = child.next
        }
    }
    visit(node)
}

/**
 * A Markdown table that scrolls sideways; columns size to their longest cell within limits, and text wraps inside them.
 * A ticket key in a cell shows only the key, as a link, so a pill's title never draws over the next column.
 */
@Composable
private fun MarkdownTable(table: TableBlock, links: LinkContext) {
    val rows = remember(table) {
        val found = mutableListOf<Pair<Boolean, List<TableCell>>>()
        fun collect(parent: Node, header: Boolean) {
            var child = parent.firstChild
            while (child != null) {
                when (child) {
                    is TableHead -> collect(child, true)
                    is TableRow -> found.add(header to generateSequence(child.firstChild) { it.next }.filterIsInstance<TableCell>().toList())
                    else -> collect(child, header)
                }
                child = child.next
            }
        }
        collect(table, false)
        found.toList()
    }
    val columns = rows.maxOfOrNull { it.second.size } ?: 0
    val cellLinks = links.inTableCell()
    val widths = remember(rows, links.tickets, links.keyWidths) { tableColumnWidths(rows.map { it.second }, cellLinks) }
    val line = MaterialTheme.colorScheme.outlineVariant
    Column(Modifier.horizontalScroll(rememberScrollState()).border(1.dp, line, RoundedCornerShape(6.dp)).clip(RoundedCornerShape(6.dp))) {
        rows.forEachIndexed { index, (header, cells) ->
            Row(Modifier.background(if (header) MaterialTheme.colorScheme.surfaceVariant else Color.Transparent)
                .then(if (header) Modifier.semantics { heading() } else Modifier)) {
                for (column in 0 until columns) {
                    Text(cells.getOrNull(column)?.let { inlineMarkdown(it, cellLinks) } ?: AnnotatedString(""),
                        Modifier.width(widths[column]).padding(horizontal = TABLE_CELL_PADDING, vertical = 6.dp),
                        style = tableTextStyle(), fontWeight = if (header) FontWeight.SemiBold else null, inlineContent = links.inline)
                }
            }
            if (index < rows.lastIndex) HorizontalDivider(color = line)
        }
    }
}

private fun plainLength(node: Node): Int {
    var length = 0
    fun visit(parent: Node) {
        var child = parent.firstChild
        while (child != null) {
            when (child) { is org.commonmark.node.Text -> length += child.literal.length; is Code -> length += child.literal.length; else -> visit(child) }
            child = child.next
        }
    }
    visit(node)
    return length
}

internal fun inlineMarkdown(node: Node, links: LinkContext): AnnotatedString = buildAnnotatedString {
    fun linked(link: ChatLink?, body: () -> Unit) {
        val annotation = when {
            link == null -> null
            // Without a handler (tests, previews), web links keep Compose's default opener.
            links.handler == null -> (link as? ChatLink.Web)?.let { LinkAnnotation.Url(it.url, links.style) }
            // A file link needs the message it came from; elsewhere it is shown but not fetched.
            link is ChatLink.File && links.source == null -> null
            else -> LinkAnnotation.Clickable(if (link is ChatLink.Web) link.url else (link as ChatLink.File).destination, links.style) {
                links.handler.open(link, links.source)
            }
        }
        if (annotation != null) withLink(annotation) { body() }
        else if (link is ChatLink.File) withStyle(SpanStyle(fontFamily = FontFamily.Monospace)) { body() }
        else body()
    }
    fun linkedText(value: String) {
        var at = 0
        for ((range, link) in ChatLinks.inText(value, links.mentions)) {
            append(value.substring(at, range.first))
            linked(link) { append(value.substring(range.first, range.last + 1)) }
            at = range.last + 1
        }
        append(value.substring(at))
    }
    // A known ticket key becomes its pill, or in a table cell just its key as a link; the alternate text is what Copy
    // and TalkBack's text get.
    fun text(value: String) {
        var at = 0
        for ((range, ticket) in dev.raticode.mobile.live.TicketMentions.inText(value, links.tickets)) {
            val id = if (links.inTable) ticketKeyInlineId(ticket.key) else ticketInlineId(ticket.key)
            if (id !in links.inline) continue
            linkedText(value.substring(at, range.first))
            appendInlineContent(id, ticket.key)
            at = range.last + 1
        }
        linkedText(value.substring(at))
    }
    fun visit(parent: Node) {
        var child = parent.firstChild
        while (child != null) {
            val current = child
            when (current) {
                is org.commonmark.node.Text -> text(ChatLinks.inOrder(current.literal))
                is SoftLineBreak, is HardLineBreak -> append("\n")
                // Code that is exactly a path or address links, keeping its code style; other code stays text.
                is Code -> ChatLinks.inOrder(current.literal).let { code ->
                    val link = ChatLinks.inCode(code, links.mentions)
                    if (link == null) withStyle(SpanStyle(fontFamily = FontFamily.Monospace)) { append(code) }
                    else linked(link) { withStyle(SpanStyle(fontFamily = FontFamily.Monospace)) { append(code) } }
                }
                is StrongEmphasis -> withStyle(SpanStyle(fontWeight = FontWeight.Bold)) { visit(current) }
                is Emphasis -> withStyle(SpanStyle(fontStyle = FontStyle.Italic)) { visit(current) }
                is Strikethrough -> withStyle(SpanStyle(textDecoration = TextDecoration.LineThrough)) { visit(current) }
                is Link -> {
                    val link = ChatLinks.classify(current.destination)
                    // Text inside a link is not linked again, and an empty label shows the address.
                    if (link == null) visit(current)
                    else {
                        val start = length
                        linked(link) { if (current.firstChild == null) append(current.destination) else visitPlain(current) }
                        ChatLinks.otherSite(toAnnotatedString().text.substring(start), link)?.let { append(" ($it)") }
                    }
                }
                is Image -> if (links.images == ChatImageMode.NONE) append(altText(current))
                is TaskListItemMarker -> {}
                is HtmlInline -> append(ChatLinks.inOrder(current.literal))
                else -> visit(current)
            }
            child = current.next
        }
    }
    visit(node)
}

/** Appends a link's label with its emphasis but without autolinking text inside it. */
private fun AnnotatedString.Builder.visitPlain(parent: Node) {
    var child = parent.firstChild
    while (child != null) {
        val current = child
        when (current) {
            is org.commonmark.node.Text -> append(ChatLinks.inOrder(current.literal))
            is SoftLineBreak, is HardLineBreak -> append(" ")
            is Code -> withStyle(SpanStyle(fontFamily = FontFamily.Monospace)) { append(ChatLinks.inOrder(current.literal)) }
            is StrongEmphasis -> withStyle(SpanStyle(fontWeight = FontWeight.Bold)) { visitPlain(current) }
            is Emphasis -> withStyle(SpanStyle(fontStyle = FontStyle.Italic)) { visitPlain(current) }
            is Strikethrough -> withStyle(SpanStyle(textDecoration = TextDecoration.LineThrough)) { visitPlain(current) }
            is Image -> {}
            is HtmlInline -> append(ChatLinks.inOrder(current.literal))
            else -> visitPlain(current)
        }
        child = current.next
    }
}

/** Images in a block as (address, alt text). */
internal fun markdownImages(node: Node): List<Pair<String, String>> {
    val found = mutableListOf<Pair<String, String>>()
    fun visit(parent: Node) {
        var child = parent.firstChild
        while (child != null) {
            if (child is Image) found.add(child.destination to altText(child)) else visit(child)
            child = child.next
        }
    }
    visit(node)
    return found
}

private fun altText(image: Image): String = buildString {
    fun visit(parent: Node) {
        var child = parent.firstChild
        while (child != null) { if (child is org.commonmark.node.Text) append(ChatLinks.inOrder(child.literal)) else visit(child); child = child.next }
    }
    visit(image)
}
