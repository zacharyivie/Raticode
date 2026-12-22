// Markdown for RT Computer Use's bar: Rem's reply as paragraphs, headings, lists, quotes,
// code, tables, links, pictures and video cards. It turns text into a plain tree of
// blocks and inline pieces; computer-overlay.js builds the page from that tree with
// createElement and textContent only, so nothing in a reply ever becomes markup.
// Raw HTML in a reply stays literal text.
//
// Links keep only web and mail addresses, the ones Raticode opens elsewhere
// (security.cjs isSafeExternalUrl): http, https and mailto, and //host as https. Any
// other address (javascript:, file:, data:, a relative path) shows as plain text.
// Pictures keep only http and https; the bar shows a button that names the site and
// loads the picture through Raticode's backend on a click, as chat does for a reply
// without web sources. YouTube links also get a card with the video's thumbnail.
//
// A classic script: the bar loads it before computer-overlay.js, and tests run it in a
// separate context. It only defines globalThis.overlayMarkdown.
(function defineOverlayMarkdown(root) {
  const MAX_TEXT = 8000;
  const MAX_DEPTH = 4;
  const MAX_URL = 2048;
  const MAX_VIDEOS = 2;
  const YOUTUBE_ID = /^[A-Za-z0-9_-]{11}$/;
  // Hidden and direction-changing characters have no place in an address.
  // Control characters, soft hyphens, zero-width and direction marks, word joiners and
  // the byte-order mark: each code point range is [first, last].
  const INVISIBLE = [[0x00, 0x1f], [0x7f, 0x9f], [0xad, 0xad], [0x200b, 0x200f], [0x202a, 0x202e],
    [0x2060, 0x2064], [0x2066, 0x2069], [0xfeff, 0xfeff]];
  const invisible = text => [...text].some(char => INVISIBLE.some(([first, last]) => char.codePointAt(0) >= first && char.codePointAt(0) <= last));

  // A web or mail address Raticode may open, or "" when it may not.
  function safeLink(value) {
    const text = String(value || "").trim();
    if (!text || text.length > MAX_URL || invisible(text)) return "";
    const candidate = text.startsWith("//") ? `https:${text}` : text;
    let url;
    try { url = new URL(candidate); } catch { return ""; }
    if (url.protocol === "mailto:") return url.href;
    if ((url.protocol !== "https:" && url.protocol !== "http:") || !url.hostname || url.username || url.password) return "";
    return url.href;
  }

  // A picture address: only http and https, never mail.
  function safeImage(value) {
    const url = safeLink(value);
    return url.startsWith("https:") || url.startsWith("http:") ? url : "";
  }

  // The 11-character video ID of a YouTube watch, short, embed, shorts or live link.
  function youtubeId(value) {
    let url;
    try { url = new URL(value); } catch { return ""; }
    const host = url.hostname.toLowerCase().replace(/^(?:www|m)\./, "");
    let id = "";
    if (host === "youtu.be") id = url.pathname.split("/")[1] || "";
    else if (["youtube.com", "music.youtube.com", "youtube-nocookie.com"].includes(host)) {
      if (url.pathname === "/watch") id = url.searchParams.get("v") || "";
      else {
        const [kind, rest] = url.pathname.split("/").filter(Boolean);
        if (["embed", "shorts", "live", "v"].includes(kind)) id = rest || "";
      }
    }
    return YOUTUBE_ID.test(id) ? id : "";
  }

  // ---- Inline pieces -------------------------------------------------------------

  const BARE_URL = /^(?:https?:\/\/|www\.)[^\s<>"'`]+/i;

  // Trailing punctuation usually ends the sentence, not the address. A closing
  // parenthesis stays when the address opened one, as Wikipedia links do.
  function trimUrl(text) {
    let end = text.length;
    while (end > 0) {
      const last = text[end - 1];
      if (".,;:!?'\"*_~".includes(last)) end -= 1;
      else if (last === ")" && (text.slice(0, end).match(/\(/g) || []).length < (text.slice(0, end).match(/\)/g) || []).length) end -= 1;
      else break;
    }
    return text.slice(0, end);
  }

  // Finds the end of [text] starting at an opening bracket, honoring nesting and escapes.
  function closingBracket(text, start) {
    let depth = 0;
    for (let i = start; i < text.length; i += 1) {
      if (text[i] === "\\") { i += 1; continue; }
      if (text[i] === "[") depth += 1;
      else if (text[i] === "]") {
        depth -= 1;
        if (depth === 0) return i;
      }
    }
    return -1;
  }

  // "(address "title")" right after a link's text: the address and where it ends.
  function linkTarget(text, start) {
    if (text[start] !== "(") return null;
    let i = start + 1;
    while (text[i] === " ") i += 1;
    let url;
    if (text[i] === "<") {
      const end = text.indexOf(">", i);
      if (end < 0) return null;
      url = text.slice(i + 1, end);
      i = end + 1;
    } else {
      let depth = 0;
      const from = i;
      for (; i < text.length; i += 1) {
        const char = text[i];
        if (char === "\\") { i += 1; continue; }
        if (char === "(") depth += 1;
        else if (char === ")") {
          if (depth === 0) break;
          depth -= 1;
        } else if (char === " " || char === "\n") break;
      }
      url = text.slice(from, i);
    }
    // An optional title, which the bar doesn't show.
    const rest = /^\s*(?:"[^"]*"|'[^']*'|\([^)]*\))?\s*\)/.exec(text.slice(i));
    if (!rest) return null;
    return { url, end: i + rest[0].length };
  }

  function pushText(nodes, text) {
    if (!text) return;
    const last = nodes[nodes.length - 1];
    if (last?.type === "text") last.text += text;
    else nodes.push({ type: "text", text });
  }

  const EMPHASIS = [
    ["**", "strong"], ["__", "strong"], ["~~", "del"], ["*", "em"], ["_", "em"],
  ];

  function inline(text, depth = 0) {
    const nodes = [];
    let i = 0;
    let plain = "";
    const flush = () => { pushText(nodes, plain); plain = ""; };
    while (i < text.length) {
      const char = text[i];
      const rest = text.slice(i);
      if (char === "\\" && i + 1 < text.length && /[\\`*_{}[\]()#+\-.!~|<>]/.test(text[i + 1])) {
        plain += text[i + 1];
        i += 2;
        continue;
      }
      if (char === "\n") {
        flush();
        nodes.push({ type: "br" });
        i += 1;
        continue;
      }
      if (char === "`") {
        const ticks = /^`+/.exec(rest)[0];
        const end = text.indexOf(ticks, i + ticks.length);
        if (end > 0) {
          flush();
          nodes.push({ type: "code", text: text.slice(i + ticks.length, end).replace(/^ (.*) $/s, "$1") });
          i = end + ticks.length;
          continue;
        }
        plain += ticks;
        i += ticks.length;
        continue;
      }
      if ((char === "!" && text[i + 1] === "[") || char === "[") {
        const image = char === "!";
        const open = image ? i + 1 : i;
        const close = closingBracket(text, open);
        const target = close > 0 ? linkTarget(text, close + 1) : null;
        if (target) {
          flush();
          const label = text.slice(open + 1, close);
          if (image) {
            const url = safeImage(target.url);
            if (url) nodes.push({ type: "image", url, alt: plainText(label).slice(0, 200) });
            else pushText(nodes, plainText(label));
          } else {
            const url = safeLink(target.url);
            const children = depth < MAX_DEPTH ? inline(label, depth + 1) : [{ type: "text", text: label }];
            if (url) nodes.push({ type: "link", url, children: children.length ? children : [{ type: "text", text: url }] });
            else nodes.push(...children);
          }
          i = target.end;
          continue;
        }
      }
      if (char === "<") {
        const auto = /^<((?:https?:\/\/|mailto:)[^\s<>]+)>/i.exec(rest);
        const url = auto && safeLink(auto[1]);
        if (url) {
          flush();
          nodes.push({ type: "link", url, children: [{ type: "text", text: auto[1] }] });
          i += auto[0].length;
          continue;
        }
      }
      if ((char === "h" || char === "H" || char === "w" || char === "W") && !/[\w/]$/.test(plain)) {
        const bare = BARE_URL.exec(rest);
        if (bare) {
          const shown = trimUrl(bare[0]);
          const url = safeLink(shown.toLowerCase().startsWith("www.") ? `https://${shown}` : shown);
          if (url) {
            flush();
            nodes.push({ type: "link", url, children: [{ type: "text", text: shown }] });
            i += shown.length;
            continue;
          }
        }
      }
      const marker = EMPHASIS.find(([mark]) => rest.startsWith(mark));
      if (marker && depth < MAX_DEPTH) {
        const [mark, type] = marker;
        const after = text[i + mark.length];
        // Underscores inside words (snake_case) aren't emphasis.
        const wordBefore = mark[0] === "_" && /\w$/.test(plain);
        const end = after && after !== " " && !wordBefore ? findClose(text, mark, i + mark.length) : -1;
        if (end > i + mark.length) {
          flush();
          nodes.push({ type, children: inline(text.slice(i + mark.length, end), depth + 1) });
          i = end + mark.length;
          continue;
        }
      }
      plain += char;
      i += 1;
    }
    flush();
    return nodes;
  }

  // The closing emphasis marker: not after a space, and for _ not inside a word.
  function findClose(text, mark, from) {
    let at = text.indexOf(mark, from);
    while (at >= from) {
      const before = text[at - 1];
      const after = text[at + mark.length];
      const single = mark.length === 1 && text[at + 1] === mark;
      if (before !== " " && before !== "\n" && !single && !(mark[0] === "_" && after && /\w/.test(after))) return at;
      at = text.indexOf(mark, at + mark.length + (single ? 1 : 0));
    }
    return -1;
  }

  // A label's text without its markup, for picture descriptions.
  function plainText(text) {
    return inlineText(inline(text));
  }

  function inlineText(nodes) {
    return nodes.map(node => node.type === "text" || node.type === "code" ? node.text
      : node.type === "br" ? " " : node.type === "image" ? node.alt : inlineText(node.children || [])).join("");
  }

  // ---- Blocks --------------------------------------------------------------------

  const FENCE = /^ {0,3}(`{3,}|~{3,})\s*([\w+#.-]*)/;
  const HEADING = /^ {0,3}(#{1,6})(?:\s+(.*?))?\s*#*\s*$/;
  const RULE = /^ {0,3}(?:(?:-\s*){3,}|(?:\*\s*){3,}|(?:_\s*){3,})$/;
  const QUOTE = /^ {0,3}> ?/;
  const ITEM = /^( {0,3})([-*+]|\d{1,9}[.)])\s+(.*)$/;
  const TABLE_RULE = /^\s*\|?\s*:?-{2,}:?\s*(?:\|\s*:?-{2,}:?\s*)*\|?\s*$/;

  function tableCells(line) {
    let row = line.trim();
    if (row.startsWith("|")) row = row.slice(1);
    if (row.endsWith("|") && !row.endsWith("\\|")) row = row.slice(0, -1);
    return row.split(/(?<!\\)\|/).map(cell => cell.trim().replace(/\\\|/g, "|"));
  }

  function startsBlock(line) {
    return FENCE.test(line) || HEADING.test(line) || RULE.test(line) || QUOTE.test(line) || ITEM.test(line);
  }

  function blocks(lines, depth = 0) {
    const out = [];
    let i = 0;
    while (i < lines.length) {
      const line = lines[i];
      if (!line.trim()) { i += 1; continue; }
      const fence = FENCE.exec(line);
      if (fence) {
        const code = [];
        i += 1;
        while (i < lines.length && !lines[i].trimStart().startsWith(fence[1])) code.push(lines[i++]);
        i += 1;
        out.push({ type: "code", language: fence[2].slice(0, 30), text: code.join("\n") });
        continue;
      }
      const heading = HEADING.exec(line);
      if (heading) {
        out.push({ type: "heading", level: heading[1].length, children: inline(heading[2] || "") });
        i += 1;
        continue;
      }
      if (RULE.test(line)) {
        out.push({ type: "rule" });
        i += 1;
        continue;
      }
      if (QUOTE.test(line)) {
        const quoted = [];
        while (i < lines.length && lines[i].trim() && (QUOTE.test(lines[i]) || !startsBlock(lines[i]))) {
          quoted.push(lines[i].replace(QUOTE, ""));
          i += 1;
        }
        out.push(depth < MAX_DEPTH ? { type: "quote", children: blocks(quoted, depth + 1) }
          : { type: "paragraph", children: inline(quoted.join("\n")) });
        continue;
      }
      const item = ITEM.exec(line);
      if (item) {
        const ordered = /\d/.test(item[2]);
        const list = { type: "list", ordered, start: ordered ? Math.min(Number.parseInt(item[2], 10), 1e6) : 1, items: [] };
        while (i < lines.length) {
          const next = ITEM.exec(lines[i]);
          if (!next || /\d/.test(next[2]) !== ordered || next[1].length > item[1].length + 1) break;
          const body = [next[3]];
          const indent = next[1].length + next[2].length + 1;
          i += 1;
          // Indented lines, including nested lists, belong to this item; so does a lazy
          // continuation line right after the item's text.
          while (i < lines.length) {
            const current = lines[i];
            const lead = current.length - current.trimStart().length;
            if (!current.trim()) {
              const following = lines[i + 1] ?? "";
              if (following.trim() && following.length - following.trimStart().length >= Math.min(indent, 2)) {
                body.push("");
                i += 1;
                continue;
              }
              break;
            }
            if (lead >= Math.min(indent, 2) && lead > item[1].length) body.push(current.slice(Math.min(lead, indent)));
            else if (!startsBlock(current) && body[body.length - 1] !== "") body.push(current.trim());
            else break;
            i += 1;
          }
          list.items.push(depth < MAX_DEPTH ? blocks(body, depth + 1) : [{ type: "paragraph", children: inline(body.join("\n")) }]);
          while (i < lines.length && !lines[i].trim() && ITEM.exec(lines[i + 1] ?? "")) i += 1;
        }
        out.push(list);
        continue;
      }
      if (line.includes("|") && TABLE_RULE.test(lines[i + 1] ?? "")) {
        const head = tableCells(line);
        const rows = [];
        i += 2;
        while (i < lines.length && lines[i].trim() && lines[i].includes("|")) rows.push(tableCells(lines[i++]));
        out.push({
          type: "table",
          head: head.map(cell => inline(cell)),
          rows: rows.slice(0, 50).map(row => head.map((_, index) => inline(row[index] || ""))),
        });
        continue;
      }
      const paragraph = [];
      while (i < lines.length && lines[i].trim() && (!paragraph.length || !startsBlock(lines[i]))) {
        if (paragraph.length && lines[i].includes("|") && TABLE_RULE.test(lines[i + 1] ?? "")) break;
        paragraph.push(lines[i].trim());
        i += 1;
      }
      out.push({ type: "paragraph", children: inline(paragraph.join("\n")) });
    }
    return out;
  }

  // Every link in the tree, in reading order.
  function links(nodes, found = []) {
    for (const node of nodes) {
      if (node.type === "link") found.push(node.url);
      for (const key of ["children", "head"]) if (Array.isArray(node[key])) links(node[key].flat(), found);
      if (Array.isArray(node.items)) for (const item of node.items) links(item, found);
      if (Array.isArray(node.rows)) for (const row of node.rows) links(row.flat(), found);
    }
    return found;
  }

  // The reply as blocks. YouTube links add one card each, at most two, after the text.
  function overlayBlocks(text) {
    const source = String(text ?? "").slice(0, MAX_TEXT).replace(/\r\n?/g, "\n");
    const tree = blocks(source.split("\n"));
    const videos = [];
    for (const url of links(tree)) {
      const id = youtubeId(url);
      if (id && !videos.some(video => video.id === id) && videos.length < MAX_VIDEOS) {
        videos.push({ type: "video", id, url: `https://www.youtube.com/watch?v=${id}` });
      }
    }
    return [...tree, ...videos];
  }

  root.overlayMarkdown = Object.freeze({ overlayBlocks, safeLink });
})(globalThis);
