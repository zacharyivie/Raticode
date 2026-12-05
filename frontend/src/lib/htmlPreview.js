// HTML files shown as pages inside the app, in a chat preview, with the same limits as
// offline previews: no scripts, nothing from the network, and links open only when
// clicked, in a Browser tab or the editor, never inside the preview.
import { isLocalFileLink, resolveMarkdownLinkPath } from "./fileLinks.js";

// How much of an HTML file a preview reads. Reports often carry their pictures inline.
export const HTML_PREVIEW_BYTES = 5 * 1024 * 1024;

// The frame keeps the app's origin so the app can catch link clicks in it, and gets no
// other permission: no scripts, forms, pop-ups or top-level navigation. A frame without
// allow-scripts runs no code, so sharing the origin gives the page nothing to use it with.
export const HTML_PREVIEW_SANDBOX = "allow-same-origin";

// Put ahead of the page's own markup, so it applies before anything the page asks for.
// Styles and inline pictures stay; everything else is refused. The app's own policy
// (frame-src 'none') also stops the frame from being sent anywhere else.
export const HTML_PREVIEW_POLICY = "default-src 'none'; style-src 'unsafe-inline'; img-src data:; font-src data:; media-src data:; form-action 'none'; base-uri 'none'";

// A byte order mark counts as whitespace (\s) here.
const DOCTYPE = /^(\s*(?:<!--[\s\S]*?-->\s*)*<!doctype[^>]*>)/i;
// Meta refresh would move the frame on its own; the policy blocks where it goes, and it is removed too.
const REFRESH = /<meta\b[^>]*http-equiv\s*=\s*["']?\s*refresh[^>]*>/gi;
// Scripts can't run in the frame anyway; taking them out keeps each one from logging an error.
const SCRIPTS = /<script\b[^>]*>[\s\S]*?<\/script\s*>/gi;

// The page as the frame's srcdoc: the policy first, after any doctype so the page keeps
// its standards-mode layout.
export function htmlPreviewDocument(html) {
  const source = String(html ?? "").replace(REFRESH, "").replace(SCRIPTS, "");
  const policy = `<meta http-equiv="Content-Security-Policy" content="${HTML_PREVIEW_POLICY}"><meta name="referrer" content="no-referrer">`;
  const doctype = source.match(DOCTYPE);
  return doctype ? doctype[1] + policy + source.slice(doctype[1].length) : policy + source;
}

const ENTITIES = { amp: "&", lt: "<", gt: ">", quot: "\"", apos: "'", nbsp: " " };

// Text with the common character references written out (&amp;, &#8212;, &#x2F;).
function decodeEntities(text) {
  return text.replace(/&(#x[\da-f]+|#\d+|[a-z]+);/gi, (whole, name) => {
    if (name[0] === "#") {
      const code = name[1] === "x" || name[1] === "X" ? parseInt(name.slice(2), 16) : parseInt(name.slice(1), 10);
      return Number.isFinite(code) && code > 0 && code < 0x110000 ? String.fromCodePoint(code) : whole;
    }
    return ENTITIES[name.toLowerCase()] ?? whole;
  });
}

// The page's <title>, for the preview's heading, or "".
export function htmlPreviewTitle(html) {
  const match = String(html ?? "").slice(0, 64 * 1024).match(/<title\b[^>]*>([\s\S]*?)<\/title>/i);
  if (!match) return "";
  return decodeEntities(match[1])
    .replace(/\s+/g, " ")
    .trim()
    .slice(0, 200);
}

// Pictures a preview draws from the page's own folder, by file type. SVG stays out: it is
// a document of its own that can carry scripts and links.
const NEARBY_PICTURE_TYPES = {
  ".avif": "image/avif", ".bmp": "image/bmp", ".gif": "image/gif", ".jpeg": "image/jpeg",
  ".jpg": "image/jpeg", ".png": "image/png", ".webp": "image/webp",
};

// At most this many pictures, and this many bytes of them, go into one page's preview.
const NEARBY_PICTURE_COUNT = 60;
const NEARBY_PICTURE_BYTES = 40 * 1024 * 1024;

// Where an <img src> value points inside the page's own folder, as "shots/a.png", or ""
// when it is a web address, a data: URI, an absolute path, leaves the folder with "..",
// or isn't one of the picture types above.
export function nearbyPicturePath(src) {
  let value = decodeEntities(String(src ?? "")).trim();
  // A scheme (https:, data:, file:, or a Windows drive such as C:) or a path from a root.
  if (!value || /^[a-z][a-z\d+.-]*:/i.test(value) || /^[\\/]/.test(value)) return "";
  value = value.replace(/[?#][\s\S]*$/, "");
  try { value = decodeURIComponent(value); } catch { return ""; }
  if (/[\0:]/.test(value) || /^[\\/]/.test(value)) return "";
  const parts = [];
  for (const part of value.split(/[\\/]/)) {
    if (!part || part === ".") continue;
    if (part !== "..") parts.push(part);
    else if (parts.length) parts.pop();
    else return "";
  }
  const name = parts.at(-1) || "";
  const dot = name.lastIndexOf(".");
  return dot > 0 && NEARBY_PICTURE_TYPES[name.slice(dot).toLowerCase()] ? parts.join("/") : "";
}

// Where each "<img" may start, and the tag's attributes.
const IMG_OPEN = /<img\b/gi;
const ATTRIBUTE = /([^\s"'>/=]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+)))?/g;

// Each <img> tag in `source` (quoted values may hold ">") with where it starts, in one
// pass. A tag whose closing quote or ">" never comes runs to the end of the page, and
// everything after it is inside that unclosed value too, so the scan stops there
// instead of trying every later "<img" to the end again: a regex doing that took
// seconds on a few hundred kilobytes of unclosed tags, all on the app's main thread.
function imgTags(source) {
  const tags = [];
  IMG_OPEN.lastIndex = 0;
  for (let open = IMG_OPEN.exec(source); open; open = IMG_OPEN.exec(source)) {
    let at = open.index + open[0].length;
    let end = -1;
    while (at < source.length) {
      const char = source[at];
      if (char === ">") { end = at; break; }
      if (char === "\"" || char === "'") {
        const close = source.indexOf(char, at + 1);
        if (close < 0) break;
        at = close + 1;
      } else at += 1;
    }
    if (end < 0) break;
    tags.push({ index: open.index, tag: source.slice(open.index, end + 1) });
    IMG_OPEN.lastIndex = end + 1;
  }
  return tags;
}

function imgSource(tag) {
  ATTRIBUTE.lastIndex = 4;
  for (let match = ATTRIBUTE.exec(tag); match; match = ATTRIBUTE.exec(tag)) {
    if (match[1].toLowerCase() === "src") return { start: match.index, end: match.index + match[0].length, value: match[2] ?? match[3] ?? match[4] ?? "" };
  }
  return null;
}

// `html` with each <img> whose src is a picture in the page's own folder or below it
// (see nearbyPicturePath) drawing that picture from a data: URI, so the offline policy
// (img-src data:) shows it without the page loading anything. `filePath` is the page's
// own file. `readPicture(path, folder)` reads one picture and returns { data } (base64),
// { tooLarge: true } when it is over a size limit, or null when it can't be read.
// The first NEARBY_PICTURE_COUNT different pictures are read, up to NEARBY_PICTURE_BYTES
// together; `left` counts the pictures that didn't fit, which only Open shows.
export async function htmlWithNearbyPictures(html, filePath, readPicture) {
  const source = String(html ?? "");
  const file = String(filePath ?? "");
  const cut = Math.max(file.lastIndexOf("/"), file.lastIndexOf("\\"));
  if (cut < 0 || typeof readPicture !== "function") return { html: source, left: 0 };
  const separator = file[cut];
  const folder = file.slice(0, cut) || separator;
  const tags = [];
  const wanted = [];
  for (const { index, tag } of imgTags(source)) {
    const attribute = imgSource(tag);
    const picture = attribute && nearbyPicturePath(attribute.value);
    if (!picture) continue;
    tags.push({ start: index, tag, attribute, picture });
    if (!wanted.includes(picture)) wanted.push(picture);
  }
  const shown = new Map();
  let left = Math.max(0, wanted.length - NEARBY_PICTURE_COUNT);
  let bytes = 0;
  for (const picture of wanted.slice(0, NEARBY_PICTURE_COUNT)) {
    const path = `${folder === separator ? "" : folder}${separator}${picture.split("/").join(separator)}`;
    let read;
    try { read = await readPicture(path, folder); } catch { read = null; }
    if (read?.tooLarge) { left += 1; continue; }
    const data = typeof read?.data === "string" ? read.data : "";
    if (!data || !/^[A-Za-z\d+/]*={0,2}$/.test(data)) continue;
    const size = Math.floor(data.length * 3 / 4) - (data.endsWith("==") ? 2 : data.endsWith("=") ? 1 : 0);
    if (bytes + size > NEARBY_PICTURE_BYTES) { left += 1; continue; }
    bytes += size;
    shown.set(picture, `data:${NEARBY_PICTURE_TYPES[picture.slice(picture.lastIndexOf(".")).toLowerCase()]};base64,${data}`);
  }
  if (!shown.size) return { html: source, left };
  let out = "";
  let at = 0;
  for (const { start, tag, attribute, picture } of tags) {
    if (!shown.has(picture)) continue;
    out += source.slice(at, start) + tag.slice(0, attribute.start) + `src="${shown.get(picture)}"` + tag.slice(attribute.end);
    at = start + tag.length;
  }
  return { html: out + source.slice(at), left };
}

// The line above a preview whose page names more pictures than it can show, or "".
export function nearbyPicturesNote(left) {
  if (!(left > 0)) return "";
  return left === 1 ? "1 picture next to this page isn't shown here. Open shows it."
    : `${left} pictures next to this page aren't shown here. Open shows them.`;
}

// What a clicked link in a preview leads to: { kind: "anchor", id } within the page,
// { kind: "web", url } for a website, { kind: "file", path } for a file next to the page
// (resolved against `filePath`), or null for anything else, such as javascript: or data:.
export function htmlPreviewLink(href, filePath = "") {
  const value = String(href ?? "").trim();
  if (!value) return null;
  if (value.startsWith("#")) {
    let id = value.slice(1);
    try { id = decodeURIComponent(id); } catch { /* Keep it as written. */ }
    return { kind: "anchor", id };
  }
  if (/^https?:\/\//i.test(value)) {
    try { return { kind: "web", url: new URL(value).href }; } catch { return null; }
  }
  if (!isLocalFileLink(value)) return null;
  const path = resolveMarkdownLinkPath(filePath, value);
  // A relative link means nothing without the page's own file to start from.
  return path && (path.startsWith("/") || /^[a-z]:[\\/]/i.test(path) || path.startsWith("\\\\")) ? { kind: "file", path } : null;
}

// Catches every link activation in a loaded preview frame. Nothing in the page moves the
// frame: a link to the same page scrolls to its target, and other links go to
// `onOpen(target)` (see htmlPreviewLink), which opens them elsewhere. Returns a function
// that removes the listeners.
export function guardHtmlPreviewFrame(frame, { filePath = "", onOpen } = {}) {
  let document;
  try { document = frame?.contentDocument; } catch { document = null; }
  if (!document) return () => {};
  const linkOf = target => {
    for (let node = target; node && node !== document; node = node.parentNode) {
      if (String(node.localName || "").toLowerCase() === "a" || String(node.localName || "").toLowerCase() === "area") return node;
    }
    return null;
  };
  const onActivate = event => {
    const link = linkOf(event.target);
    if (!link) return;
    event.preventDefault();
    event.stopPropagation();
    if (event.type === "auxclick" && event.button !== 1) return;
    const target = htmlPreviewLink(link.getAttribute("href") ?? link.getAttribute("xlink:href"), filePath);
    if (!target) return;
    if (target.kind === "anchor") {
      const destination = target.id ? document.getElementById(target.id) || document.getElementsByName?.(target.id)?.[0] : document.body;
      destination?.scrollIntoView?.({ block: "start" });
      return;
    }
    onOpen?.(target);
  };
  const onSubmit = event => event.preventDefault();
  document.addEventListener("click", onActivate, true);
  document.addEventListener("auxclick", onActivate, true);
  document.addEventListener("submit", onSubmit, true);
  return () => {
    document.removeEventListener("click", onActivate, true);
    document.removeEventListener("auxclick", onActivate, true);
    document.removeEventListener("submit", onSubmit, true);
  };
}

// The start of `bytes` as HTML, or null when it looks binary.
export function htmlPreviewText(bytes, limit = HTML_PREVIEW_BYTES) {
  const head = bytes.subarray(0, limit);
  if (head.subarray(0, 8192).includes(0)) return null;
  return { html: new TextDecoder("utf-8", { fatal: false }).decode(head), truncated: bytes.length > limit };
}
