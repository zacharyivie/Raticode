const fs = require("node:fs");
const crypto = require("node:crypto");
const path = require("node:path");
const { Readable } = require("node:stream");

const MEDIA_TYPES = {
  ".avif": "image/avif", ".bmp": "image/bmp", ".gif": "image/gif", ".ico": "image/x-icon",
  ".jpeg": "image/jpeg", ".jpg": "image/jpeg", ".png": "image/png", ".svg": "image/svg+xml", ".webp": "image/webp",
  ".mp4": "video/mp4", ".m4v": "video/mp4", ".mov": "video/quicktime", ".webm": "video/webm",
  ".ogv": "video/ogg", ".mkv": "video/x-matroska", ".avi": "video/x-msvideo",
  ".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".aac": "audio/aac", ".wav": "audio/wav",
  ".ogg": "audio/ogg", ".oga": "audio/ogg", ".opus": "audio/ogg", ".flac": "audio/flac", ".aif": "audio/aiff", ".aiff": "audio/aiff",
};

// Pictures and videos people send that Chromium can't decode. A chat shows them as their
// file type with Open in its app, so asking to preview one is an answer, not an error.
const UNDRAWABLE_MEDIA = new Set([".heic", ".heif", ".tif", ".tiff", ".3gp"]);

// An SVG is drawn in an <img>, which never runs its scripts. This header keeps it inert
// however else the URL is loaded: no scripts, no requests, a sandboxed document.
const SVG_POLICY = "default-src 'none'; style-src 'unsafe-inline'; sandbox";
// A page drawn as a thumbnail (file-thumbnails.cjs) shows only what is inside the file.
const PAGE_POLICY = "default-src 'none'; style-src 'unsafe-inline'; img-src data:; font-src data:; base-uri 'none'; form-action 'none'; sandbox";
const POLICIES = { "image/svg+xml": SVG_POLICY, "text/html": PAGE_POLICY };

function isUndrawableMedia(targetPath) {
  return UNDRAWABLE_MEDIA.has(path.extname(String(targetPath || "")).toLowerCase());
}

// Whether the window can show the file as a picture, video or sound. Anything else, such
// as a .tap test log another tool calls image/vnd.tencent.tap, keeps its file-type tile.
function hasMediaPreview(targetPath) {
  const extension = path.extname(String(targetPath || "")).toLowerCase();
  return Object.hasOwn(MEDIA_TYPES, extension) && !UNDRAWABLE_MEDIA.has(extension);
}

function byteRange(value, size) {
  if (!value) return null;
  const match = /^bytes=(\d*)-(\d*)$/.exec(value);
  if (!match || (!match[1] && !match[2]) || !size) throw new Error("Invalid range.");
  const start = match[1] ? Number(match[1]) : Math.max(0, size - Number(match[2]));
  const end = match[1] && match[2] ? Math.min(Number(match[2]), size - 1) : size - 1;
  if (!Number.isSafeInteger(start) || !Number.isSafeInteger(end) || start >= size || end < start || (!match[1] && Number(match[2]) === 0)) throw new Error("Invalid range.");
  return { start, end };
}

// Windows gives Python and Node different widths of the same volume number, so only the part
// both have is compared there.
function sameFile(stat, { dev, ino }, platform = process.platform) {
  const bits = platform === "win32" ? 32 : 64;
  return BigInt.asUintN(bits, stat.dev) === BigInt.asUintN(bits, BigInt(dev)) && BigInt.asUintN(64, stat.ino) === BigInt.asUintN(64, BigInt(ino));
}

function createMediaPreviews() {
  const previews = new Map();
  return {
    // [mimeType] serves a type the window has no media preview for, and [identity] is the
    // device and inode the caller already checked, so no other file is served in its place.
    open(targetPath, ownerId, { mimeType = MEDIA_TYPES[path.extname(targetPath).toLowerCase()], identity = null } = {}) {
      if (!mimeType) throw new Error("This file type does not have a media preview.");
      const stat = fs.lstatSync(targetPath, { bigint: true });
      if (!stat.isFile()) throw new Error("Media previews require an ordinary file.");
      if (identity && !sameFile(stat, identity)) throw new Error("Media file changed.");
      const id = crypto.randomUUID();
      previews.set(id, { targetPath, mimeType, ownerId, dev: stat.dev, ino: stat.ino });
      return { id, url: `raticode-media://preview/${id}`, mimeType };
    },
    close(id, ownerId) {
      if (previews.get(id)?.ownerId === ownerId) previews.delete(id);
    },
    closeOwner(ownerId) {
      for (const [id, preview] of previews) if (preview.ownerId === ownerId) previews.delete(id);
    },
    async handle(request) {
      const url = new URL(request.url);
      const preview = url.hostname === "preview" && previews.get(url.pathname.slice(1));
      if (!preview || url.protocol !== "raticode-media:") return new Response(null, { status: 404 });
      if (!["GET", "HEAD"].includes(request.method)) return new Response(null, { status: 405 });
      let handle;
      try {
        handle = await fs.promises.open(preview.targetPath, fs.constants.O_RDONLY | (fs.constants.O_NOFOLLOW || 0) | (fs.constants.O_NONBLOCK || 0));
        const stat = await handle.stat({ bigint: true });
        if (!stat.isFile() || stat.dev !== preview.dev || stat.ino !== preview.ino) throw new Error("Media file changed.");
        const size = Number(stat.size);
        if (!Number.isSafeInteger(size)) throw new Error("Media file is too large.");
        const headers = { "Content-Type": preview.mimeType, "Accept-Ranges": "bytes", "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff" };
        if (POLICIES[preview.mimeType]) headers["Content-Security-Policy"] = POLICIES[preview.mimeType];
        let range;
        try { range = byteRange(request.headers.get("range"), size); }
        catch {
          await handle.close(); handle = null;
          return new Response(null, { status: 416, headers: { ...headers, "Content-Range": `bytes */${stat.size}` } });
        }
        headers["Content-Length"] = String(range ? range.end - range.start + 1 : stat.size);
        if (range) headers["Content-Range"] = `bytes ${range.start}-${range.end}/${stat.size}`;
        const status = range ? 206 : 200;
        if (request.method === "HEAD" || !stat.size) {
          await handle.close(); handle = null;
          return new Response(null, { status, headers });
        }
        const stream = handle.createReadStream({ ...(range || {}), autoClose: true });
        handle = null;
        return new Response(Readable.toWeb(stream), { status, headers });
      } catch {
        if (handle) await handle.close();
        return new Response(null, { status: 404 });
      }
    },
  };
}

module.exports = { byteRange, createMediaPreviews, hasMediaPreview, isUndrawableMedia, MEDIA_TYPES };
