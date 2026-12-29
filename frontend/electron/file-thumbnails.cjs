// Draws small pictures of files for paired phones, with the Chromium the app already ships.
// The backend asks over a loopback service (devices/thumbnails.py) after checking that the
// phone may read the file; this side only draws. Nothing is shown on screen.
//
// - Pictures, videos and text are drawn on a canvas by one hidden page of our own. A file
//   only ever loads there as an <img> or a <video>, which run no scripts.
// - An HTML page or a PDF's first page loads in a hidden window of its own. HTML has
//   JavaScript off. The PDF is one page the backend rebuilt without its scripts.
// - Both use sessions kept in memory, where every request but the file itself is cancelled.
const http = require("node:http");
const crypto = require("node:crypto");
const { createMediaPreviews } = require("./media-preview.cjs");

const PAGE = "raticode-media://preview/";
const PAGE_POLICY = "default-src 'none'; img-src 'self'; media-src 'self'";
// Chromium's own PDF viewer.
const PDF_VIEWER = ["chrome-extension://mhjfbmdgcfjbbpaeojofohoefgiehjai/", "chrome://resources/", "chrome://theme/"];
const VIEWER_GRAY = 40;
const AT_ONCE = 3;
const DRAW_MS = 20000;
const PDF_MS = 12000;
const IDLE_MS = 60000;
const REQUEST_BYTES = 48 * 1024 * 1024;
const SIDES = [480, 2048];
const PAGE_SIZE = { width: 900, height: 1200 };

// Runs inside our own hidden page; it is sent there as source.
/* global document, Image, FileReader */
async function drawInPage({ kind, url, text, side }) {
  const canvas = document.createElement("canvas");
  const context = canvas.getContext("2d");
  const fit = (width, height) => {
    if (!(width > 0 && height > 0)) throw new Error("This file has no picture.");
    const scale = Math.min(1, side / Math.max(width, height));
    canvas.width = Math.max(1, Math.round(width * scale));
    canvas.height = Math.max(1, Math.round(height * scale));
    context.imageSmoothingQuality = "high";
  };
  let duration = 0;
  if (kind === "image") {
    const image = new Image();
    image.src = url;
    await image.decode();
    fit(image.naturalWidth || side, image.naturalHeight || side);
    context.drawImage(image, 0, 0, canvas.width, canvas.height);
  } else if (kind === "video") {
    const video = document.createElement("video");
    const when = (name) => new Promise((resolve, reject) => {
      video.addEventListener(name, resolve, { once: true });
      video.addEventListener("error", () => reject(new Error("This video can't be decoded.")), { once: true });
    });
    video.muted = true;
    video.preload = "auto";
    try {
      const ready = when("loadeddata");
      video.src = url;
      await ready;
      duration = Number.isFinite(video.duration) ? Math.round(video.duration * 1000) : 0;
      // The very first frame is often black.
      const seeked = when("seeked");
      video.currentTime = Math.min(1, duration / 10000);
      await seeked;
      fit(video.videoWidth, video.videoHeight);
      context.drawImage(video, 0, 0, canvas.width, canvas.height);
    } finally {
      video.removeAttribute("src");
      video.load();
    }
  } else {
    canvas.width = side;
    canvas.height = Math.round(side * 0.75);
    const size = side / 34;
    context.fillStyle = "#ffffff";
    context.fillRect(0, 0, canvas.width, canvas.height);
    context.fillStyle = "#1f2430";
    context.font = `${size}px monospace`;
    context.textBaseline = "top";
    const lines = text.replaceAll("\t", "  ").split(/\r\n|\r|\n/);
    for (let row = 0; size * (1 + row * 1.35) < canvas.height && row < lines.length; row += 1) {
      context.fillText(lines[row].slice(0, 120), size, size * (1 + row * 1.35));
    }
  }
  const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/webp", 0.8));
  const data = await new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result.slice(reader.result.indexOf(",") + 1));
    reader.onerror = () => reject(reader.error);
    reader.readAsDataURL(blob);
  });
  return { mime: blob.type, width: canvas.width, height: canvas.height, duration_ms: duration, data };
}

function withTimeout(work, ms, message) {
  let timer;
  return Promise.race([work, new Promise((_, reject) => { timer = setTimeout(() => reject(new Error(message)), ms); })])
    .finally(() => clearTimeout(timer));
}

function createThumbnailer({ BrowserWindow, session }) {
  const previews = createMediaPreviews();

  function isolated(allowed) {
    const made = session.fromPartition(`thumbnails-${crypto.randomUUID()}`);
    made.setPermissionRequestHandler((_contents, _permission, callback) => callback(false));
    made.setPermissionCheckHandler(() => false);
    made.webRequest.onBeforeRequest((details, callback) => callback({ cancel: !allowed.some((prefix) => details.url.startsWith(prefix)) }));
    made.on("will-download", (event) => event.preventDefault());
    made.protocol.handle("raticode-media", (request) => request.url === PAGE
      ? new Response("<!doctype html><title>Thumbnails</title>", { headers: { "Content-Type": "text/html", "Content-Security-Policy": PAGE_POLICY } })
      : previews.handle(request));
    return made;
  }

  function hidden(own, size, webPreferences = {}) {
    const win = new BrowserWindow({ show: false, focusable: false, skipTaskbar: true, frame: false, enableLargerThanScreen: true, ...size,
      webPreferences: { session: own, offscreen: true, sandbox: true, contextIsolation: true, nodeIntegration: false,
        webSecurity: true, backgroundThrottling: false, spellcheck: false, ...webPreferences } });
    // Creation clamps a window to the screen; an offscreen one can be any shape.
    win.setContentSize(size.width, size.height);
    win.webContents.setAudioMuted(true);
    win.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
    win.webContents.on("will-navigate", (event) => event.preventDefault());
    return win;
  }

  let canvasSession;
  let pageSession;
  let canvas = null;
  let idle;

  // Our own page, opened when a picture is first needed and closed after a quiet minute.
  function canvasWindow() {
    if (canvas && !canvas.win.isDestroyed()) return canvas;
    canvasSession ||= isolated([PAGE]);
    const win = hidden(canvasSession, { width: 64, height: 64 });
    const made = { win, ready: win.loadURL(PAGE) };
    win.webContents.on("render-process-gone", () => closeCanvas(made));
    canvas = made;
    return made;
  }

  function closeCanvas(which = canvas) {
    if (canvas === which) canvas = null;
    if (which && !which.win.isDestroyed()) which.win.destroy();
  }

  async function drawCanvas(request) {
    const opened = request.kind === "text" ? null : previews.open(request.path, "thumbnail", { identity: request });
    clearTimeout(idle);
    let page;
    try {
      page = canvasWindow();
      return await withTimeout((async () => {
        await page.ready;
        const work = JSON.stringify({ kind: request.kind, url: opened?.url, text: request.text, side: request.side });
        const made = await page.win.webContents.executeJavaScript(`(${drawInPage})(${work})`);
        return { ...made, data: Buffer.from(made.data, "base64") };
      })(), DRAW_MS, "Drawing this file took too long.");
    } catch (error) {
      // A file that hangs the page doesn't hold up the next one.
      if (page && /too long/.test(error.message)) closeCanvas(page);
      throw error;
    } finally {
      if (opened) previews.close(opened.id, "thumbnail");
      clearTimeout(idle);
      idle = setTimeout(() => closeCanvas(), IDLE_MS);
      idle.unref?.();
    }
  }

  // The page's last frame once it stops changing. A frame that is still [empty] doesn't count until PDF_MS has passed.
  function settled(win, empty) {
    let last = null;
    let quiet;
    let deadline;
    let stopped = false;
    const stop = () => {
      stopped = true;
      clearTimeout(quiet);
      clearTimeout(deadline);
    };
    const started = Date.now();
    return {
      stop,
      frame: new Promise((resolve) => {
        const done = () => {
          if (stopped) return;
          if (empty && Date.now() - started < PDF_MS && (!last || empty(last))) {
            clearTimeout(quiet);
            quiet = setTimeout(done, 250);
            win.webContents.invalidate();
          } else {
            stop();
            resolve(last);
          }
        };
        win.webContents.on("paint", (_event, _dirty, image) => {
          if (stopped) return;
          last = image;
          clearTimeout(quiet);
          if (loaded) quiet = setTimeout(done, 250);
        });
        let loaded = false;
        win.webContents.once("did-finish-load", () => {
          if (stopped) return;
          loaded = true;
          quiet = setTimeout(done, 700);
          deadline = setTimeout(done, 4000);
          deadline.unref?.();
          win.webContents.invalidate();
        });
      }),
    };
  }

  async function drawPage(request) {
    pageSession ||= isolated([PAGE, "data:", "blob:", ...PDF_VIEWER]);
    const pdf = request.kind === "pdf";
    const size = pdf ? pageSize(request) : PAGE_SIZE;
    const opened = pdf ? null : previews.open(request.path, "thumbnail", { mimeType: "text/html", identity: request });
    let win;
    let drawing;
    try {
      win = hidden(pageSession, size, pdf ? { plugins: true } : { javascript: false });
      const url = pdf ? `data:application/pdf;base64,${request.data}#toolbar=0&navpanes=0&scrollbar=0&view=Fit` : opened.url;
      drawing = settled(win, pdf ? isEmptyViewer : null);
      return await withTimeout((async () => {
        await win.loadURL(url);
        const image = await drawing.frame;
        if (!image || image.isEmpty()) throw new Error("This page drew nothing.");
        const { width, height } = image.getSize();
        const scale = Math.min(1, request.side / Math.max(width, height));
        const small = image.resize({ width: Math.max(1, Math.round(width * scale)), quality: "best" });
        return { mime: "image/jpeg", ...small.getSize(), duration_ms: 0, data: small.toJPEG(82) };
      })(), DRAW_MS, "Drawing this page took too long.");
    } finally {
      drawing?.stop();
      if (opened) previews.close(opened.id, "thumbnail");
      if (win && !win.isDestroyed()) win.destroy();
    }
  }

  return { draw: (request) => (["html", "pdf"].includes(request.kind) ? drawPage : drawCanvas)(request), close: () => { clearTimeout(idle); closeCanvas(); } };
}

// Chromium's PDF viewer shows only its own dark gray until the page is drawn, which can take a while on a busy computer.
function isEmptyViewer(image) {
  const pixels = image.getBitmap();
  const step = Math.max(4, Math.floor(pixels.length / 4 / 2000) * 4);
  for (let at = 0; at + 2 < pixels.length; at += step) {
    if (pixels[at] !== VIEWER_GRAY || pixels[at + 1] !== VIEWER_GRAY || pixels[at + 2] !== VIEWER_GRAY) return false;
  }
  return true;
}

// The hidden window takes the PDF page's shape, so the picture has no gray border.
function pageSize({ width, height }) {
  const scale = PAGE_SIZE.height / Math.max(width, height);
  return { width: Math.max(100, Math.round(width * scale)), height: Math.max(100, Math.round(height * scale)) };
}

function checked(request) {
  const { kind, side } = request;
  const file = typeof request.path === "string" && /^\d+$/.test(request.dev) && /^\d+$/.test(request.ino);
  const known = kind === "text" ? typeof request.text === "string"
    : kind === "pdf" ? /^[A-Za-z0-9+/=]+$/.test(request.data) && request.width > 0 && request.height > 0
      : ["image", "video", "html"].includes(kind) && file;
  if (!SIDES.includes(side) || !known) throw new Error("Unknown thumbnail request.");
  return request;
}

async function startThumbnailService(electron) {
  const token = crypto.randomBytes(32).toString("hex");
  const thumbnailer = createThumbnailer(electron);
  const waiting = [];
  let drawing = 0;
  const next = () => {
    drawing -= 1;
    waiting.shift()?.();
  };
  const turn = async () => {
    if (drawing >= AT_ONCE) await new Promise((resolve) => waiting.push(resolve));
    drawing += 1;
  };
  const server = http.createServer(async (request, response) => {
    if (request.method !== "POST" || request.url !== "/thumbnail" || request.headers.authorization !== `Bearer ${token}` || request.headers.origin) {
      response.writeHead(403); response.end("Forbidden"); return;
    }
    let work;
    try {
      const chunks = []; let size = 0;
      for await (const chunk of request) {
        size += chunk.length;
        if (size > REQUEST_BYTES) throw new Error("Thumbnail request is too large.");
        chunks.push(chunk);
      }
      work = checked(JSON.parse(Buffer.concat(chunks).toString("utf8")));
    } catch (error) {
      response.writeHead(400); response.end(error.message); return;
    }
    await turn();
    try {
      // The backend stopped waiting for this one while others were drawn.
      if (response.destroyed) return;
      const { data, ...head } = await thumbnailer.draw(work);
      response.writeHead(200, { "Content-Type": head.mime, "X-Thumbnail": JSON.stringify(head) });
      response.end(data);
    } catch (error) {
      // Many files simply can't be drawn; the phone shows their type instead.
      response.writeHead(422); response.end(error.message);
    } finally { next(); }
  });
  await new Promise((resolve, reject) => { server.once("error", reject); server.listen(0, "127.0.0.1", resolve); });
  server.unref();
  return { server, close: thumbnailer.close, env: { GOFER_THUMBNAIL_URL: `http://127.0.0.1:${server.address().port}/thumbnail`, GOFER_THUMBNAIL_TOKEN: token } };
}

module.exports = { startThumbnailService };
