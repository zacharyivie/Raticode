// Files attached as context, in the composer and on sent messages: a thumbnail for
// pictures and videos, a file-type tile for everything else, and a preview on click.
// Thumbnails come from the picked file itself before sending, and afterwards from the
// stored upload through the desktop's media preview, the path the editor uses.
import { lazy, Suspense, useEffect, useRef, useState } from "react";
import { File, FileArchive, FileAudio, FileCode, FileImage, FileSpreadsheet, FileText, FileVideo, FileX, Play, Presentation, X } from "lucide-react";
import { useGalleryPicture } from "./MessageGallery.jsx";
import { apiUrl } from "../lib/api.js";
import { formatBytes } from "../lib/sizeText.js";
import { fileKind } from "../lib/fileKinds.js";

const AttachmentPreview = lazy(() => import("./AttachmentPreview.jsx"));

const ICONS = { image: FileImage, video: FileVideo, audio: FileAudio, pdf: FileText, sheet: FileSpreadsheet, code: FileCode, text: FileText, archive: FileArchive, document: Presentation, file: File };
const TINTS = {
  image: "bg-sky-100 text-sky-800 dark:bg-sky-950 dark:text-sky-200",
  video: "bg-violet-100 text-violet-800 dark:bg-violet-950 dark:text-violet-200",
  audio: "bg-pink-100 text-pink-800 dark:bg-pink-950 dark:text-pink-200",
  pdf: "bg-red-100 text-red-800 dark:bg-red-950 dark:text-red-200",
  sheet: "bg-emerald-100 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-200",
  code: "bg-indigo-100 text-indigo-800 dark:bg-indigo-950 dark:text-indigo-200",
  text: "bg-slate-100 text-slate-700 dark:bg-slate-800 dark:text-slate-200",
  archive: "bg-amber-100 text-amber-900 dark:bg-amber-950 dark:text-amber-200",
  document: "bg-blue-100 text-blue-800 dark:bg-blue-950 dark:text-blue-200",
  file: "bg-slate-100 text-slate-700 dark:bg-slate-800 dark:text-slate-200",
};

// Attachments found gone this session, so a message drawn again groups them at once. Each
// is keyed by what was checked: its path when it has one, else the stored name the desktop
// looked up. So a message just sent, which knows only the stored name, never hides the
// same file once the desktop's copy of the message gives its path.
const goneSources = new Set();
const sourceKey = attachment => attachment?.path || attachment?.storageName || "";

// Whether a failed lookup of a stored upload means the file is gone. Only the desktop's
// own answer says so; any other 404, such as a wrong address, leaves the file where it was.
async function locateSaysGone(response) {
  if (response.status !== 404) return false;
  const payload = await response.json().catch(() => null);
  return /no longer available/i.test(String(payload?.error || ""));
}

// Whether an attachment is known to be gone: the desktop said so, or a preview found it missing.
export function isGoneAttachment(attachment) {
  return attachment?.missing === true || goneSources.has(sourceKey(attachment));
}

// Whether a failed preview means the file is gone. Only the code or message survives the
// trip from the desktop bridge, so both are checked. Anything else, such as a refused
// path, leaves the file where it was.
export function isMissingFileError(error) {
  return error?.code === "ENOENT" || /\bENOENT\b|does not exist/.test(String(error?.message || ""));
}

// Where an attachment's bytes are, and a URL to show it when `media` is set. status is
// loading, ready, missing (the stored file is gone), unsupported (a picture or video the
// window can't decode, such as HEIC; the path is kept so it can open in its app), failed
// (the preview couldn't open for another reason) or unavailable (no desktop bridge).
export function useAttachmentSource(attachment, media) {
  const file = typeof Blob !== "undefined" && attachment?.file instanceof Blob ? attachment.file : null;
  const known = attachment?.path || "";
  const storage = attachment?.storageName || "";
  // The desktop already knows the file is gone, such as a ticket's deleted evidence.
  const gone = attachment?.missing === true;
  const [state, setState] = useState({ url: "", path: known, status: "loading" });
  useEffect(() => {
    let disposed = false;
    let previewId = "";
    let objectUrl = "";
    const bridge = typeof window === "undefined" ? null : window.goferDesktop?.textFiles;
    const settle = next => {
      if (next.status === "missing" && (known || storage)) goneSources.add(known || storage);
      if (!disposed) setState(next);
    };
    setState({ url: "", path: known, status: "loading" });
    if (gone) {
      setState({ url: "", path: known, status: "missing" });
      return undefined;
    }
    let path = known;
    (async () => {
      if (file) {
        if (media) objectUrl = URL.createObjectURL(file);
        return settle({ url: objectUrl, path: "", status: "ready" });
      }
      if (!path && storage) {
        const response = await fetch(apiUrl(`/chat/attachments/locate?storageName=${encodeURIComponent(storage)}`));
        if (!response.ok) return settle({ url: "", path: "", status: await locateSaysGone(response) ? "missing" : "unavailable" });
        path = String((await response.json()).path || "");
      }
      if (!path) return settle({ url: "", path: "", status: "unavailable" });
      if (!media) return settle({ url: "", path, status: "ready" });
      if (!bridge?.openPreview) return settle({ url: "", path, status: "unavailable" });
      const payload = await bridge.openPreview(path);
      previewId = payload?.id || "";
      if (disposed) return;
      settle(payload?.url ? { url: payload.url, path, status: "ready" }
        : { url: "", path, status: payload?.unsupported ? "unsupported" : "unavailable" });
    })().catch(error => settle({ url: "", path, status: isMissingFileError(error) ? "missing" : known || storage ? "failed" : "unavailable" }));
    return () => {
      disposed = true;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
      if (previewId) void Promise.resolve(bridge?.closePreview?.(previewId)).catch(() => {});
    };
  }, [file, known, storage, media, gone]);
  return state;
}

// The first `limit` bytes of an attachment, from the picked file or the stored copy.
// `more` is set on the result when the file goes on past them.
export async function readAttachmentBytes(attachment, path, limit) {
  if (typeof Blob !== "undefined" && attachment.file instanceof Blob) {
    const bytes = new Uint8Array(await attachment.file.slice(0, limit + 1).arrayBuffer());
    return bytes.length > limit ? Object.assign(bytes.subarray(0, limit), { more: true }) : bytes;
  }
  const read = window.goferDesktop?.textFiles?.readAttachment;
  if (!read) throw new Error("unavailable");
  const binary = atob((await read(path)).data || "");
  const bytes = new Uint8Array(Math.min(binary.length, limit));
  for (let index = 0; index < bytes.length; index += 1) bytes[index] = binary.charCodeAt(index);
  // Only the start is kept; the rest is never decoded.
  return binary.length > bytes.length ? Object.assign(bytes, { more: true }) : bytes;
}

export function KindBadge({ kind, label, large = false }) {
  const Icon = ICONS[kind] || File;
  return <span aria-hidden="true" className={`grid h-full w-full place-items-center rounded-[inherit] ${TINTS[kind] || TINTS.file}`}>
    <span className="flex flex-col items-center gap-0.5">
      <Icon size={large ? 26 : 16} />
      <span className={`font-semibold ${large ? "text-[11px] tracking-wide" : "max-w-9 truncate text-[10px] leading-none"}`}>{label}</span>
    </span>
  </span>;
}

// Over a file on a message that is still uploading: a turning ring on a dimmed tile.
// The upload is one request, so the ring shows it's under way, not how far.
function UploadRing({ small = false }) {
  const size = small ? 20 : 28;
  return <span aria-hidden="true" className="absolute inset-0 grid place-items-center bg-black/35" data-upload-ring="">
    <svg className="motion-safe:animate-spin" width={size} height={size} viewBox="0 0 24 24" fill="none">
      <circle cx="12" cy="12" r="9" stroke="white" strokeOpacity="0.35" strokeWidth="3" />
      <path d="M12 3a9 9 0 0 1 9 9" stroke="white" strokeWidth="3" strokeLinecap="round" />
    </svg>
  </span>;
}

// One attachment. `variant` is composer (a compact chip with a small thumbnail and a
// remove button) or message (pictures and videos get a larger thumbnail).
export function AttachmentTile({ attachment, variant = "message", inverse = false, onRemove, onOpenLink }) {
  const { kind, label } = fileKind(attachment.name, attachment.type);
  const visual = kind === "image" || kind === "video";
  const source = useAttachmentSource(attachment, visual);
  const [broken, setBroken] = useState(false);
  const [open, setOpen] = useState(false);
  useEffect(() => setBroken(false), [source.url]);
  const media = visual && source.url && !broken;
  const large = variant === "message" && media;
  const size = formatBytes(attachment.size);
  const missing = source.status === "missing";
  const thumb = media
    ? kind === "image"
      ? <img alt="" className="h-full w-full object-cover" src={source.url} onError={() => setBroken(true)} />
      : <>
        <video aria-hidden="true" className="pointer-events-none h-full w-full object-cover" muted playsInline preload="metadata" tabIndex={-1} src={`${source.url}#t=0.1`} onError={() => setBroken(true)} />
        <span aria-hidden="true" className="absolute inset-0 grid place-items-center"><span className="grid h-7 w-7 place-items-center rounded-full bg-black/60 text-white"><Play fill="currentColor" size={12} /></span></span>
      </>
    : <KindBadge kind={kind} label={label} large={large} />;
  const tone = inverse ? "border-white/25 bg-white/10 text-white" : "border-line bg-slate-50 text-muted dark:bg-[#1f1f22]";
  return (
    <span className={`relative inline-flex min-w-0 max-w-full rounded-lg border ${tone}`} data-attachment-kind={kind} data-attachment-missing={missing || undefined}>
      <button
        type="button"
        aria-label={`Preview ${attachment.name}`}
        title={`${attachment.name} · ${size}${missing ? " · no longer available" : ""}`}
        className={`flex min-w-0 max-w-full rounded-[inherit] text-left outline-none focus-visible:ring-2 focus-visible:ring-indigo-500/60 ${large ? "flex-col" : "items-center gap-2 p-1 pr-2"}`}
        onClick={() => setOpen(true)}
      >
        <span className={`relative shrink-0 overflow-hidden ${large ? "h-28 w-40 rounded-t-[7px] bg-black/5" : "h-10 w-10 rounded-md"}`}>{thumb}</span>
        <span className={`flex min-w-0 flex-col ${large ? "w-40 px-2 py-1" : ""}`}>
          <span className={`attachment-name truncate text-[11px] ${inverse ? "text-white" : "text-ink"} ${large ? "" : "max-w-40"}`}>{attachment.name}</span>
          <span className={`attachment-meta text-[10px] ${inverse ? "text-white/70" : "text-muted"}`}>{missing ? "No longer available" : `${label} · ${size}`}</span>
        </span>
      </button>
      {onRemove ? (
        <button
          aria-label={`Remove ${attachment.name}`}
          className="mr-1 grid h-5 w-5 shrink-0 place-items-center self-center rounded text-muted transition hover:bg-slate-200 hover:text-ink dark:hover:bg-white/10"
          title={`Remove ${attachment.name}`}
          type="button"
          onClick={onRemove}
        >
          <X aria-hidden="true" size={11} />
        </button>
      ) : null}
      {open ? <Suspense fallback={null}><AttachmentPreview attachment={attachment} onClose={() => setOpen(false)} onOpenLink={onOpenLink} /></Suspense> : null}
    </span>
  );
}

// The viewer's buttons for an attachment at `path`.
function previewActions(path, onOpenLink, close) {
  const actions = [];
  if (path && onOpenLink) actions.push({ label: "Open in editor", onClick: () => { close(); onOpenLink(path); } });
  const openPath = typeof window === "undefined" ? null : window.goferDesktop?.workspace?.openPath;
  if (path && openPath) actions.push({ label: "Open in its app", onClick: () => { close(); void Promise.resolve(openPath(path)).catch(() => {}); } });
  return actions;
}

const CAPTION_INK = inverse => inverse ? "text-white" : "text-ink";
const CAPTION_MUTED = inverse => inverse ? "text-white/70" : "text-muted";
const TILE_TONE = inverse => inverse ? "border-white/25 bg-white/10 text-white" : "border-line bg-slate-50 text-muted dark:bg-[#1f1f22]";

// A picture or video on a sent message: an equal-size thumbnail in the message's grid with
// its name under it. A picture opens in the message's gallery; a video plays in the viewer.
// One the window can't decode, such as a HEIC photo, keeps its place with its file type
// instead. Calls onGone only when the file turns out to be gone, so the message lists it
// with the others.
export function AttachmentThumb({ attachment, inverse = false, onOpenLink, onGone }) {
  const { kind, label } = fileKind(attachment.name, attachment.type);
  const source = useAttachmentSource(attachment, true);
  const [broken, setBroken] = useState(false);
  const [open, setOpen] = useState(false);
  const node = useRef(null);
  useEffect(() => setBroken(false), [source.url]);
  useEffect(() => { if (source.status === "missing") onGone?.(attachment); }, [source.status, attachment, onGone]);
  const shown = source.url && !broken ? source.url : "";
  const openInGallery = useGalleryPicture({ url: kind === "image" ? shown : "", name: attachment.name, node,
    actions: close => previewActions(source.path, onOpenLink, close) });
  const size = formatBytes(attachment.size);
  return (
    <span ref={node} className={`relative inline-flex w-[140px] min-w-0 max-w-[calc(50%-3px)] flex-col overflow-hidden rounded-lg border ${TILE_TONE(inverse)}`}
      data-attachment-kind={kind} data-attachment-name={attachment.name} data-attachment-thumb="">
      <button type="button" aria-label={`Preview ${attachment.name}`} title={`${attachment.name} · ${size}`}
        className="flex min-w-0 flex-col rounded-[inherit] text-left outline-none focus-visible:ring-2 focus-visible:ring-indigo-500/60"
        onClick={() => (openInGallery ? openInGallery() : setOpen(true))}>
        <span className="relative block aspect-[7/5] w-full shrink-0 overflow-hidden bg-black/5 dark:bg-black/30">
          {shown
            ? kind === "image"
              ? <img alt="" className="h-full w-full object-cover" src={shown} onError={() => setBroken(true)} />
              : <>
                <video aria-hidden="true" className="pointer-events-none h-full w-full object-cover" muted playsInline preload="metadata" tabIndex={-1} src={`${shown}#t=0.1`} onError={() => setBroken(true)} />
                <span aria-hidden="true" className="absolute inset-0 grid place-items-center"><span className="grid h-8 w-8 place-items-center rounded-full bg-black/60 text-white"><Play fill="currentColor" size={13} /></span></span>
              </>
            : source.status === "loading"
              ? <span aria-hidden="true" className="block h-full w-full animate-pulse bg-slate-200/70 motion-reduce:animate-none dark:bg-white/5" />
              : <KindBadge kind={kind} label={label} large />}
          {attachment.uploading ? <UploadRing /> : null}
        </span>
        <span className="flex min-w-0 flex-col px-2 py-1">
          <span className={`attachment-name truncate text-[11px] ${CAPTION_INK(inverse)}`}>{attachment.name}</span>
          <span className={`attachment-meta truncate text-[10px] ${CAPTION_MUTED(inverse)}`}>{attachment.uploading ? `Uploading · ${size}` : `${label} · ${size}`}</span>
        </span>
      </button>
      {open ? <Suspense fallback={null}><AttachmentPreview attachment={attachment} onClose={() => setOpen(false)} onOpenLink={onOpenLink} /></Suspense> : null}
    </span>
  );
}

// Any other file on a sent message, as one compact row: its type, name and size. Clicking
// it previews the file. Calls onGone when the file turns out to be gone.
export function AttachmentRow({ attachment, inverse = false, onOpenLink, onGone }) {
  const { kind, label } = fileKind(attachment.name, attachment.type);
  const source = useAttachmentSource(attachment, false);
  const [open, setOpen] = useState(false);
  useEffect(() => { if (source.status === "missing") onGone?.(attachment); }, [source.status, attachment, onGone]);
  const size = formatBytes(attachment.size);
  return (
    <span className={`relative flex min-w-0 rounded-lg border ${TILE_TONE(inverse)}`} data-attachment-kind={kind} data-attachment-name={attachment.name} data-attachment-row="">
      <button type="button" aria-label={`Preview ${attachment.name}`} title={`${attachment.name} · ${size}`}
        className="flex min-w-0 flex-1 items-center gap-2 rounded-[inherit] p-1.5 text-left outline-none focus-visible:ring-2 focus-visible:ring-indigo-500/60"
        onClick={() => setOpen(true)}>
        <span className="relative h-9 w-9 shrink-0 overflow-hidden rounded-md"><KindBadge kind={kind} label={label} />{attachment.uploading ? <UploadRing small /> : null}</span>
        <span className="flex min-w-0 flex-1 flex-col">
          <span className={`attachment-name truncate text-xs font-medium ${CAPTION_INK(inverse)}`}>{attachment.name}</span>
          <span className={`attachment-meta truncate text-[11px] ${CAPTION_MUTED(inverse)}`}>{attachment.uploading ? `Uploading · ${size}` : `${label} · ${size}`}</span>
        </span>
      </button>
      {open ? <Suspense fallback={null}><AttachmentPreview attachment={attachment} onClose={() => setOpen(false)} onOpenLink={onOpenLink} /></Suspense> : null}
    </span>
  );
}

// One file in a conversation's condensed list: a small chip with a tiny picture (or its
// file type's icon) and its name. A picture opens in the message's gallery; anything else,
// an HTML page too, opens in the viewer. Calls onGone when the file turns out to be gone.
export function AttachmentChip({ attachment, onOpenLink, onGone }) {
  const { kind, label } = fileKind(attachment.name, attachment.type);
  const source = useAttachmentSource(attachment, kind === "image");
  const [broken, setBroken] = useState(false);
  const [open, setOpen] = useState(false);
  const node = useRef(null);
  useEffect(() => setBroken(false), [source.url]);
  useEffect(() => { if (source.status === "missing") onGone?.(attachment); }, [source.status, attachment, onGone]);
  const shown = kind === "image" && source.url && !broken ? source.url : "";
  const openInGallery = useGalleryPicture({ url: shown, name: attachment.name, node,
    actions: close => previewActions(source.path, onOpenLink, close) });
  const Icon = ICONS[kind] || File;
  const size = formatBytes(attachment.size);
  return (
    <span ref={node} className="attachment-chip inline-flex min-w-0 max-w-[15rem] rounded-md border border-line bg-slate-50 dark:bg-[#1f1f22]"
      data-attachment-kind={kind} data-attachment-name={attachment.name} data-attachment-chip="">
      <button type="button" aria-label={`Preview ${attachment.name}`} title={`${attachment.name} · ${label} · ${size}`}
        className="flex h-7 min-w-0 items-center gap-1.5 rounded-[inherit] py-0.5 pl-0.5 pr-2 text-left outline-none hover:bg-slate-100 focus-visible:ring-2 focus-visible:ring-indigo-500/60 dark:hover:bg-white/10"
        onClick={() => (openInGallery ? openInGallery() : setOpen(true))}>
        <span aria-hidden="true" className={`grid h-6 w-6 shrink-0 place-items-center overflow-hidden rounded ${shown ? "bg-black/5" : TINTS[kind] || TINTS.file}`}>
          {shown ? <img alt="" className="h-full w-full object-cover" src={shown} onError={() => setBroken(true)} /> : <Icon size={13} />}
        </span>
        <span className="attachment-name min-w-0 truncate text-xs text-ink">{attachment.name}</span>
      </button>
      {open ? <Suspense fallback={null}><AttachmentPreview attachment={attachment} onClose={() => setOpen(false)} onOpenLink={onOpenLink} /></Suspense> : null}
    </span>
  );
}

// Files on a message that are no longer on this computer, together in one quiet line
// after the rest, instead of full tiles mixed in with the files that still open.
export function GoneAttachments({ files, inverse = false }) {
  if (!files.length) return null;
  return (
    <div role="group" aria-label="No longer available" data-attachment-gone=""
      className={`flex min-w-0 max-w-[560px] flex-wrap items-center gap-x-3 gap-y-1 rounded-md border border-dashed px-2 py-1 text-[11px] ${inverse ? "border-white/25 text-white/70" : "border-line text-muted"}`}>
      <span className="font-medium">No longer available</span>
      {files.map(file => (
        <span key={file.id ?? file.path ?? file.name} className="inline-flex min-w-0 max-w-full items-center gap-1 opacity-80" title={`${file.name} is no longer on this computer`} data-attachment-name={file.name}>
          <FileX aria-hidden="true" className="shrink-0" size={12} />
          <span className="truncate">{file.name}</span>
        </span>
      ))}
    </div>
  );
}
