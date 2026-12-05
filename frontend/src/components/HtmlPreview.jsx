// HTML files drawn as pages in the chat: the frame both previews use, and the row an HTML
// file gets under a Rem message, with Preview and Open. Preview unfolds the page under
// that same row; nothing is read or drawn until then, and Fold removes it again, so a
// chat full of reports stays light. The frame follows htmlPreview.js: no scripts,
// nothing from the network, and links open only when clicked, outside the frame.
import { lazy, Suspense, useEffect, useId, useMemo, useRef, useState } from "react";
import { ChevronDown, ChevronUp, ExternalLink, Maximize2 } from "lucide-react";
import { KindBadge, readAttachmentBytes, useAttachmentSource } from "./AttachmentTiles.jsx";
import { formatBytes } from "../lib/sizeText.js";
import { fileKind, previewMode } from "../lib/fileKinds.js";
import { guardHtmlPreviewFrame, HTML_PREVIEW_BYTES, HTML_PREVIEW_SANDBOX, htmlPreviewDocument, htmlPreviewText, htmlPreviewTitle, htmlWithNearbyPictures, nearbyPicturesNote } from "../lib/htmlPreview.js";

// The large preview, as an attachment tile opens it.
const AttachmentPreview = lazy(() => import("./AttachmentPreview.jsx"));

// Opens what a preview's link points to: a website in a Browser tab, a file in the editor.
export function openHtmlPreviewLink(target, onOpenLink) {
  if (target?.kind === "web") window.open(target.url, "_blank", "noopener,noreferrer");
  else if (target?.kind === "file") onOpenLink?.(target.path);
}

// One picture next to a page, for htmlWithNearbyPictures. The desktop reads it only
// when its real path, after links, is inside the page's folder.
async function readNearbyPicture(path, folder) {
  const read = window.goferDesktop?.textFiles?.readAttachment;
  if (!read) return null;
  try { return { data: (await read(path, { within: folder })).data }; }
  catch (error) { return /larger than/i.test(String(error?.message || "")) ? { tooLarge: true } : null; }
}

// An attachment's HTML, read once `enabled` and its source is ready, with the pictures
// in its own folder drawn in. status is idle, loading, ready, binary (not text) or
// error; `left` counts the pictures that didn't fit.
export function useAttachmentHtml(attachment, source, enabled) {
  const [page, setPage] = useState({ status: "idle" });
  useEffect(() => {
    if (!enabled) { setPage({ status: "idle" }); return undefined; }
    if (source.status !== "ready") { setPage({ status: "loading" }); return undefined; }
    let current = true;
    setPage({ status: "loading" });
    readAttachmentBytes(attachment, source.path, HTML_PREVIEW_BYTES).then(async bytes => {
      if (!current) return;
      const shown = htmlPreviewText(bytes);
      if (!shown) { setPage({ status: "binary" }); return; }
      const { html, left } = await htmlWithNearbyPictures(shown.html, source.path, readNearbyPicture);
      if (current) setPage({ status: "ready", html, left, title: htmlPreviewTitle(shown.html), truncated: shown.truncated || Boolean(bytes.more) });
    }).catch(() => { if (current) setPage({ status: "error" }); });
    return () => { current = false; };
  }, [attachment, enabled, source.path, source.status]);
  return page;
}

// The line above a page that names more pictures than its preview shows.
export function NearbyPicturesNote({ left, className = "" }) {
  const note = nearbyPicturesNote(left);
  return note ? <p role="note" className={className} data-nearby-pictures-note="">{note}</p> : null;
}

export function HtmlPreviewFrame({ html, title, filePath = "", onOpen, className = "" }) {
  const frame = useRef(null);
  const openRef = useRef(onOpen);
  useEffect(() => { openRef.current = onOpen; });
  const page = useMemo(() => htmlPreviewDocument(html), [html]);
  const release = useRef(() => {});
  useEffect(() => () => release.current(), []);
  const guard = () => {
    release.current();
    release.current = guardHtmlPreviewFrame(frame.current, { filePath, onOpen: target => openRef.current?.(target) });
  };
  return <iframe
    ref={frame}
    title={title}
    sandbox={HTML_PREVIEW_SANDBOX}
    referrerPolicy="no-referrer"
    srcDoc={page}
    data-html-preview=""
    className={`block border-0 bg-white ${className}`}
    onLoad={guard}
  />;
}

// Whether a file ({ name, path, type }) is an HTML page that gets a Preview.
export function isHtmlFile(file) {
  return previewMode(file?.name || file?.path, file?.type) === "html";
}

function fileName(file) {
  return file?.name || String(file?.path || "").split(/[\\/]/).at(-1);
}

// Preview or Fold on an HTML file's row. The page itself is HtmlInlinePreview, which the
// row mounts only while this is open.
export function HtmlPreviewToggle({ open, onToggle, name, controls, className = "" }) {
  return <button type="button" className={className} aria-expanded={open} aria-controls={open ? controls : undefined}
    aria-label={`${open ? "Fold" : "Preview"} ${name}`} data-html-preview-toggle="" onClick={onToggle}>
    {open ? <ChevronUp aria-hidden="true" size={13} /> : <ChevronDown aria-hidden="true" size={13} />}{open ? "Fold" : "Preview"}
  </button>;
}

// The page under an HTML file's row. It exists only while the row is open: mounting it
// reads the file and draws the frame, and folding the row removes both.
export function HtmlInlinePreview({ attachment, id, onOpenLink }) {
  const source = useAttachmentSource(attachment, false);
  const page = useAttachmentHtml(attachment, source, true);
  const [full, setFull] = useState(false);
  const name = fileName(attachment);
  const heading = page.title || name;
  const problem = source.status === "missing" ? "This file is no longer available."
    : source.status === "unavailable" ? "Previews need the Raticode desktop app."
      : page.status === "binary" ? "This file doesn't look like a web page, so it can't be shown here."
        : page.status === "error" ? "This file couldn't be read." : "";
  return (
    <div id={id} className="html-inline-preview mt-1.5 w-full min-w-0 basis-full overflow-hidden rounded-md border border-line bg-white dark:bg-[#1f1f22]" role="region" aria-label={`Preview of ${name}`} data-html-inline-preview="">
      {problem ? <p role="note" className="px-3 py-4 text-center text-xs text-muted">{problem}</p>
        : page.status === "ready"
          ? <><NearbyPicturesNote left={page.left} className="border-b border-line px-3 py-1.5 text-[11px] text-muted" /><HtmlPreviewFrame
            html={page.html}
            title={`Page: ${heading}`}
            filePath={source.path}
            onOpen={target => openHtmlPreviewLink(target, onOpenLink)}
            className="h-80 max-h-[60vh] w-full"
          /></>
          : <p role="status" className="grid h-80 max-h-[60vh] place-items-center text-xs text-muted">Opening {name}…</p>}
      <div className="flex items-center gap-2 border-t border-line px-2 py-1">
        <span className="min-w-0 flex-1 truncate text-[11px] text-muted" title={heading}>
          {page.truncated ? `Showing the first ${formatBytes(HTML_PREVIEW_BYTES)}` : heading}
        </span>
        {problem ? null : <button type="button" className="inline-flex shrink-0 items-center gap-1 rounded-md px-2 py-1 text-[11px] font-medium text-muted hover:bg-slate-100 hover:text-ink focus-visible:outline focus-visible:outline-2 focus-visible:outline-indigo-500 dark:hover:bg-white/10"
          aria-label={`Large preview of ${name}`} onClick={() => setFull(true)}><Maximize2 aria-hidden="true" size={12} />Large preview</button>}
      </div>
      {full ? <Suspense fallback={null}><AttachmentPreview attachment={attachment} onClose={() => setFull(false)} onOpenLink={onOpenLink} /></Suspense> : null}
    </div>
  );
}

const ROW_BUTTON = "inline-flex h-7 shrink-0 items-center gap-1 rounded-md border border-line px-2 text-xs font-medium text-indigo-600 hover:bg-indigo-50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-indigo-500 dark:text-indigo-300 dark:hover:bg-white/10";

// One HTML file in a message, as a single row: its name and size, Preview (the page,
// unfolded under the row) and Open (the file in the editor). Starts folded every time.
export function HtmlFileRow({ file, onOpenLink }) {
  const [open, setOpen] = useState(false);
  const panelId = useId();
  const name = fileName(file);
  const { kind, label } = fileKind(name, file.type);
  const missing = file.missing === true;
  return (
    <div className="html-file-row flex min-w-0 max-w-full flex-wrap items-center gap-2 rounded-lg border border-line bg-slate-50 p-1.5 dark:bg-[#1f1f22]" data-html-file-row={open ? "open" : "folded"}>
      <span className="h-9 w-9 shrink-0 overflow-hidden rounded-md"><KindBadge kind={kind} label={label} /></span>
      {/* In a narrow pane the buttons move under the name rather than squeezing it. */}
      <span className="flex min-w-[min(9rem,100%)] flex-1 basis-0 flex-col">
        <span className="truncate text-xs font-medium text-ink" title={file.path || name}>{name}</span>
        <span className="truncate text-[11px] text-muted">{missing ? "No longer available" : `${label} · ${formatBytes(file.size)}`}</span>
      </span>
      {missing ? null : <span className="ml-auto flex shrink-0 gap-1.5">
        <HtmlPreviewToggle open={open} onToggle={() => setOpen(value => !value)} name={name} controls={panelId} className={ROW_BUTTON} />
        {file.path && onOpenLink
          ? <button type="button" className={ROW_BUTTON} title="Open in editor" aria-label={`Open ${name}`} onClick={() => onOpenLink(file.path)}><ExternalLink aria-hidden="true" size={12} />Open</button>
          : null}
      </span>}
      {open ? <HtmlInlinePreview attachment={file} id={panelId} onOpenLink={onOpenLink} /> : null}
    </div>
  );
}
