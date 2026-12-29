// RT Computer Use in the desktop app: the loopback service the backend grants turns on,
// the driver for this desktop, the on-screen bar with Stop, the marks Rem draws, and
// the Esc Esc stop. main.js starts it only while the Feature Preview is on.
const crypto = require("node:crypto");
const path = require("node:path");
const { setImmediate: yieldToEvents } = require("node:timers/promises");
const { createCapabilityRegistry, startAgentBrowserService } = require("./agent-browser.cjs");
const { IMAGE_CHUNK_BYTES, createActionLog, createComputerControl } = require("./computer-control.cjs");
const { barShape, drawingShape, excludeBox, markShape } = require("./computer-overlay-shape.cjs");
const { drawingScenes, sceneBoxes } = require("./computer-annotations.cjs");
const { waylandDriver } = require("./computer-wayland.cjs");
const { createKdeConsent } = require("./computer-kde-consent.cjs");
const { createOverlayMedia } = require("./computer-overlay-media.cjs");
const { computerApps } = require("./computer-apps.cjs");
const { createMacDriver, macApps, macHelper } = require("./computer-macos.cjs");
const { createX11Driver } = require("./computer-x11.cjs");
const { createWindowsDriver, windowsPixels } = require("./computer-windows.cjs");
const { linuxSession } = require("./linux-session.cjs");

// most: the tallest the bar grows, for a long message with the queue open.
const BAR = { width: 460, height: 64, tall: 196, most: 440, margin: 4 };
const MARK = { size: 72, labelWidth: 320 };
// Offsets from the target. Leave the first six pixels clear on both axes.
const ARROW = [[6, 6], [32, 12], [25, 19], [51, 45], [45, 51], [19, 25], [12, 32]];
const HORIZONTAL_ARROW = [[8, 0], [30, -14], [30, -5], [52, -5], [52, 5], [30, 5], [30, 14]];
const MARK_HIDE_MS = 80;
// How long drawings take to fade when their time is up (the page's own fade is shorter).
const DRAW_FADE_MS = 260;
// The ring's border width in computer-overlay.html: 3 px for the pointer, 4 px otherwise.
const RING_WIDTH = { pointer: 3, circle: 4 };
const ENDED = "RT Computer Use access ended: the user stopped Rem, or this turn ended. Don't try again; tell the user what you did and what is left.";

// Which driver this desktop gets, or why there is none. Each platform's driver has the
// X11 driver's shape (computer-x11.cjs), so the controller needs no platform checks.
function driverSupport({ platform = process.platform, env = process.env, ozone = "" } = {}) {
  // Windows 10 and 11: a helper built with Windows' own .NET Framework (computer-windows.cjs).
  if (platform === "win32") return { kind: "windows" };
  if (platform === "linux") {
    // The driver talks to the X server itself, so it works while Raticode's own windows are
    // native Wayland too; on a Wayland desktop it reaches only XWayland apps.
    if (env.DISPLAY && ozone !== "wayland") return { kind: linuxSession({ env, ozone }).wayland ? "xwayland" : "x11" };
    return { kind: "unsupported", reason: "RT Computer Use needs X11 in this preview. Start Raticode under X11 or XWayland (an X11 session, or ozone-platform=x11)." };
  }
  // macOS asks for Accessibility and Screen & System Audio Recording on first use
  // (computer-macos.cjs); the driver says which one is missing when Rem tries.
  if (platform === "darwin") return { kind: "macos" };
  return { kind: "unsupported", reason: `RT Computer Use isn't available on ${platform} yet in this preview. It runs on Windows, on macOS and on Linux with X11.` };
}

// The driver for this desktop, made with driverSupport()'s answer so the Settings status,
// the app log and the driver's own kind (Rem's XWayland note) always agree.
// electron: { screen, desktopCapturer, systemPreferences } for the macOS driver.
function desktopDriver({ platform = process.platform, env = process.env, ozone = "", dataDir, userData, electron = {} } = {}) {
  const support = driverSupport({ platform, env, ozone });
  if (support.kind === "macos") return { support, driver: createMacDriver({ ...electron, helper: macHelper() }) };
  if (support.kind === "windows") return { support, driver: createWindowsDriver({ folder: path.join(userData || dataDir || ".", "computer-use") }) };
  const kde = /(^|:)KDE(:|$)/i.test(env.XDG_CURRENT_DESKTOP);
  const driver = support.kind === "unsupported" ? null : createX11Driver({ display: env.DISPLAY, kind: support.kind, kde });
  if (driver?.desktopWindows) {
    const consent = dataDir && createKdeConsent({ dataDir, userData });
    driver.wayland = target => waylandDriver(target, { consent });
    return { support, driver, consent };
  }
  return { support, driver };
}

function jpegEncoder(nativeImage) {
  return async (image, { width, height }, shouldStop = () => false, { quality = 75 } = {}) => {
    if (shouldStop()) return null;
    // Keep the masked bytes used for comparison intact. Only the private
    // bitmap needs opaque alpha, and every byte is copied before native use.
    const pixels = Buffer.allocUnsafe(image.data.length);
    for (let offset = 0; offset < pixels.length; offset += IMAGE_CHUNK_BYTES) {
      const end = Math.min(offset + IMAGE_CHUNK_BYTES, pixels.length);
      image.data.copy(pixels, offset, offset, end);
      for (let index = offset + 3; index < end; index += 4) pixels[index] = 255;
      // Give Stop a chance even during the last chunk before synchronous JPEG work.
      await yieldToEvents();
      if (shouldStop()) return null;
    }
    let picture = nativeImage.createFromBitmap(pixels, { width: image.width, height: image.height });
    if (width !== image.width || height !== image.height) picture = picture.resize({ width, height, quality: "good" });
    return { data: picture.toJPEG(quality).toString("base64"), mimeType: "image/jpeg" };
  };
}

// The window's ID as the desktop lists it. On macOS the native handle is an NSView
// pointer, so the window server's number comes from the media source ID
// ("window:<CGWindowID>:0").
function nativeId(window, platform = process.platform) {
  try {
    if (platform === "darwin") return Number(/^window:(\d+):/.exec(window.getMediaSourceId())?.[1]) || 0;
    const handle = window.getNativeWindowHandle();
    return handle.length >= 4 ? handle.readUInt32LE(0) : 0;
  } catch { return 0; }
}

// How the driver's physical pixels map to Electron's DIPs. X11 reports one scale for the
// whole screen, the primary display's; Windows has one per monitor (windowsPixels).
function screenPixels(screen) {
  const scale = () => screen.getPrimaryDisplay().scaleFactor || 1;
  return {
    toDip: (point) => ({ x: point.x / scale(), y: point.y / scale() }),
    scaleAt: scale,
  };
}

// The driver gives physical pixels. Keep the point fixed in DIPs even when the window
// has to move inward, and mirror the arrow and label toward the available space.
function placeMark(screen, target, other, pixels = screenPixels(screen)) {
  const primary = screen.getPrimaryDisplay();
  const scale = pixels.scaleAt(target);
  const point = pixels.toDip(target);
  // Rounding the last physical pixel up could select the next display.
  const display = screen.getDisplayNearestPoint?.({ x: Math.floor(point.x), y: Math.floor(point.y) }) ?? primary;
  const area = display.bounds ?? display.workArea;
  // Short paired labels can face outward even on a small display.
  const labelWidth = other ? Math.min(MARK.labelWidth, 96 + target.label.length * 14) : MARK.labelWidth;
  const width = Math.min(area.width, target.label ? labelWidth : MARK.size);
  // Reserve a line per ten wide characters. The page measures the actual
  // wrapped label and only that part of the window is shown.
  const lines = Math.ceil((target.label?.length || 0) / 10);
  const labelHeight = lines * 17 + 8;
  const arrow = target.kind === "arrow";
  // Leave a gap between neighboring rings. When the targets are closer
  // than a small ring, keep both inside the open centers of full-size rings.
  const distance = other && Math.hypot(other.x - target.x, other.y - target.y) / scale;
  const size = distance >= 20 ? Math.min(MARK.size, 2 * Math.floor((distance - 4) / 2)) : MARK.size;
  const inset = arrow ? 8 : size / 2;
  function axis(coordinate, start, length, extent, neighbor, margin = inset) {
    const value = Math.round(coordinate);
    const room = start + length - value;
    // Point away from the other control when both sides have room.
    const fitsBothWays = Math.min(value - start, room) >= extent - margin;
    const reverse = fitsBothWays ? neighbor > coordinate : room < extent - margin && room < value - start;
    const origin = value - (reverse ? extent - margin : margin);
    const position = Math.max(start, Math.min(start + length - extent, origin));
    return { position, offset: value - position, sign: reverse ? -1 : 1 };
  }
  const neighbor = other && pixels.toDip(other);
  const { position: x, offset: cx, sign: dx } = axis(point.x, area.x, area.width, width, neighbor?.x);
  // Near an edge the label may have to face the neighboring control. Keep
  // it above or below the row instead of covering the other ring's centre.
  const across = other && dx * (other.x - target.x) / scale;
  const stack = !arrow && across > 0 && across < width && Math.abs(other.y - target.y) / scale < MARK.size;
  const height = Math.min(area.height, stack ? MARK.size + 6 + labelHeight : Math.max(MARK.size, labelHeight));
  // Near a corner there may be only one diagonal with enough room.
  // Point horizontally if that diagonal runs through the other control.
  const level = arrow && across > 0 && across < 60 && Math.abs(other.y - target.y) / scale >= 20
    && distance < 85 && point.y >= area.y + 16 && point.y <= area.y + area.height - 16;
  const { position: y, offset: cy, sign: dy } = axis(point.y, area.y, area.height, height, neighbor?.y, level ? MARK.size / 2 : inset);
  const polygon = level ? HORIZONTAL_ARROW : ARROW;
  return {
    bounds: { x, y, width, height },
    cx, cy, size,
    arrow: arrow ? polygon.map(([u, v]) => [cx + dx * u, cy + dy * v]) : null,
    labelLeft: dx < 0,
    labelInset: (dx < 0 ? width - cx : cx) + (arrow ? 58 : stack ? 0 : inset + 6),
    labelY: cy + dy * (arrow && !level ? 48 : stack ? inset + 6 + labelHeight / 2 : 0),
  };
}

// One click-through window, one paint and one lifetime for both marks. Keep
// each mark's coordinates local so its label still wraps at its display edge.
function placeMarks(screen, targets, pixels) {
  const marks = targets.map((target, i) => ({
    ...target, placement: placeMark(screen, target, targets[1 - i], pixels),
  }));
  const boxes = marks.map(({ placement }) => placement.bounds);
  const x = Math.min(...boxes.map((box) => box.x));
  const y = Math.min(...boxes.map((box) => box.y));
  const width = Math.max(...boxes.map((box) => box.x + box.width)) - x;
  const height = Math.max(...boxes.map((box) => box.y + box.height)) - y;
  for (const { placement } of marks) {
    placement.left = placement.bounds.x - x;
    placement.top = placement.bounds.y - y;
  }
  return { marks, bounds: { x, y, width, height } };
}

function targetBox({ placement: { bounds, cx, cy } }) {
  return { x: bounds.x + cx - 6, y: bounds.y + cy - 6, width: 12, height: 12 };
}

// shape: cut each window to what it draws (Linux, where a desktop without a compositor
// shows a transparent window's empty part black; computer-overlay-shape.cjs).
// composited: async, whether a compositor runs. Drawings then use see-through fills and
// a dimmed spotlight; without one they keep to outlines and labels.
// pixels: how the driver's pixels map to DIPs (screenPixels, or windowsPixels on Windows).
function createOverlay({ BrowserWindow, screen, ipcMain, onAction, shape = process.platform === "linux", composited = async () => !shape, pixels = screenPixels(screen) }) {
  let bar = null;
  // Rem's drawings: one click-through window per display they touch.
  const drawWindows = new Map();
  let scenes = [];
  let drawBoxes = [];
  let protectedAreas = [];
  let drawVersion = 0;
  let drawTimer = null;
  let drawEndsAt = 0;
  let drawHidden = false;
  let drawLingering = false;
  let plain = false;
  let mark = null;
  let markQuestionId = null;
  let marks = [];
  let pairRects = [];
  let pointerTargets = null;
  let markVersion = 0;
  // Whether the bar was last sized for approvals; the page's layout then fits it exactly.
  let barTall = null;
  let markTimer = null;
  let marksHidden = Promise.resolve();
  let lastView = { active: false };

  function windowOptions(extra) {
    return {
      show: false, frame: false, transparent: true, resizable: false, movable: false, minimizable: false, maximizable: false,
      fullscreenable: false, focusable: false, skipTaskbar: true, alwaysOnTop: true, hasShadow: false,
      webPreferences: { preload: path.join(__dirname, "computer-overlay-preload.cjs"), contextIsolation: true, nodeIntegration: false, sandbox: true, spellcheck: false },
      ...extra,
    };
  }

  function prepare(window, kind) {
    window.setAlwaysOnTop(true, "screen-saver");
    window.setVisibleOnAllWorkspaces?.(true, { visibleOnFullScreen: true });
    window.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
    window.webContents.on("will-navigate", (event) => event.preventDefault());
    void window.loadFile(path.join(__dirname, "computer-overlay.html"), { query: { kind } });
  }

  function send(window, payload) {
    if (!window || window.isDestroyed()) return;
    const deliver = () => window.webContents.send("gofer:computer-overlay-state", payload);
    if (window.webContents.isLoading()) window.webContents.once("did-finish-load", deliver);
    else deliver();
  }

  function setShape(window, rects) {
    if (!shape || !window || window.isDestroyed() || typeof window.setShape !== "function") return;
    try { window.setShape(rects); } catch { /* Shaping is cosmetic. */ }
  }

  function placeBar(height) {
    const hasBar = bar && !bar.isDestroyed();
    if (hasBar) positionBar(height);
    if (marks.length !== 2 || !mark || mark.isDestroyed()) return;
    // Leave Stop exposed even if a tall approval card cannot fit between labels.
    const origin = mark.getBounds();
    const visible = hasBar ? excludeBox(pairRects, bar.getBounds()) : pairRects;
    setShape(mark, visible.map((r) => ({ ...r, x: r.x - origin.x, y: r.y - origin.y })));
  }

  function positionBar(height) {
    const current = bar.getBounds();
    height ??= current.height;
    const area = screen.getPrimaryDisplay().workArea;
    const x = Math.round(area.x + (area.width - BAR.width) / 2);
    const top = area.y + 12;
    const bottom = area.y + area.height - height - 12;
    // The two controls can occupy opposite edges. The space between the
    // marks is transparent, so the bar can still sit there.
    const boxes = [...(marks[0]?.kind === "pointer" ? [] : marks.map(({ placement }) => placement.bounds)), ...drawBoxes];
    const overlaps = (row, box) => box.x < x + BAR.width && box.x + box.width > x
      && box.y < row + height && box.y + box.height > row;
    const positions = [top, bottom, Math.round((top + bottom) / 2), ...boxes.map((box) => box.y + box.height)];
    // Keep the checked position through a click or drag whenever possible.
    if (pointerTargets) positions.unshift(current.y);
    const safe = (row) => row >= top && row <= bottom && !pointerTargets?.some((point) =>
      point.x >= x && point.x < x + BAR.width && point.y >= row && point.y < row + height);
    let y = positions.find((row) => safe(row) && !boxes.some((box) => overlaps(row, box)));
    if (y === undefined && marks.length === 2) {
      // Tall label estimates can fill the screen. Try the painted rows
      // instead, protecting both centers even before the labels are measured.
      const targets = marks.map(targetBox);
      positions.push(...pairRects.map((r) => r.y + r.height), ...targets.map((r) => r.y + r.height));
      const clear = (row) => safe(row) && !targets.some((box) => overlaps(row, box));
      y = positions.find((row) => clear(row) && !pairRects.some((r) => overlaps(row, r))) ?? positions.find(clear);
    }
    y ??= positions.find(safe);
    if (y === undefined) return;
    if (x !== current.x || y !== current.y || height !== current.height) {
      bar.setBounds({ x, y, width: BAR.width, height });
      keepAreasClear();
    }
  }

  // Where the bar sits in a drawing window's coordinates: the page leaves it empty, so
  // nothing Rem draws ever covers Stop,
  // nor a protected window (protectedAreas, in native pixels).
  function clearAreas(bounds) {
    const areas = protectedAreas.map(({ x, y, width, height }) => {
      const from = pixels.toDip({ x, y });
      const to = pixels.toDip({ x: x + width, y: y + height });
      return { x: from.x, y: from.y, width: to.x - from.x, height: to.y - from.y };
    });
    if (bar && !bar.isDestroyed()) areas.unshift(bar.getBounds());
    return areas.map((area) => ({ x: area.x - bounds.x, y: area.y - bounds.y, width: area.width, height: area.height }));
  }

  function keepAreasClear() {
    for (const scene of scenes) send(drawWindows.get(scene.display), { keepClear: clearAreas(scene.bounds) });
  }

  function drawWindow(display) {
    let window = drawWindows.get(display);
    if (!window || window.isDestroyed()) {
      window = new BrowserWindow(windowOptions({ title: "RT Computer Use drawing", width: 64, height: 64 }));
      window.setIgnoreMouseEvents(true);
      prepare(window, "draw");
      window.shownVersion = 0;
      drawWindows.set(display, window);
    }
    return window;
  }

  function liveDrawWindows() {
    return [...drawWindows.values()].filter((window) => !window.isDestroyed());
  }

  // The page painted this version: shape the window to it (no compositor) and show it.
  function fitDrawing(window, layout) {
    if (layout?.version !== drawVersion) return;
    const scene = scenes.find((item) => drawWindows.get(item.display) === window);
    if (!scene) return;
    if (plain) setShape(window, drawingShape(layout.rects, scene.bounds.width, scene.bounds.height));
    window.shownVersion = drawVersion;
    if (drawHidden || window.isVisible()) return;
    window.showInactive();
    // Stop stays above every drawing.
    if (bar && !bar.isDestroyed()) bar.moveTop?.();
  }

  // Hide every drawing window now. Resolves once the display has had time to clear.
  function hideDrawWindows() {
    const shown = liveDrawWindows().filter((window) => window.isVisible());
    for (const window of shown) window.hide();
    return shown.length ? new Promise((resolve) => setTimeout(resolve, MARK_HIDE_MS)) : Promise.resolve();
  }

  function clearDrawings() {
    clearTimeout(drawTimer);
    drawTimer = null;
    drawLingering = false;
    drawHidden = false;
    const had = scenes.length > 0;
    scenes = [];
    drawBoxes = [];
    drawVersion += 1;
    const hidden = hideDrawWindows();
    for (const window of liveDrawWindows()) send(window, { drawing: null });
    if (had) placeBar();
    return hidden;
  }

  // Time is up: fade out where a compositor can show it, then clear.
  function fadeDrawings() {
    const version = drawVersion;
    if (plain || drawHidden) return void clearDrawings();
    for (const window of liveDrawWindows()) send(window, { leaving: true });
    clearTimeout(drawTimer);
    drawTimer = setTimeout(() => { if (drawVersion === version) clearDrawings(); }, DRAW_FADE_MS);
  }

  // After a screenshot: show the drawings again if they are still current.
  function restoreDrawings() {
    if (!drawHidden) return;
    drawHidden = false;
    for (const scene of scenes) {
      const window = drawWindows.get(scene.display);
      if (window && !window.isDestroyed() && window.shownVersion === drawVersion && !window.isVisible()) window.showInactive();
    }
    if (bar && !bar.isDestroyed()) bar.moveTop?.();
  }

  function scheduleFade(ms) {
    clearTimeout(drawTimer);
    drawEndsAt = Date.now() + ms;
    drawTimer = setTimeout(fadeDrawings, ms);
  }

  // Until the page reports its card, the shape is the whole card area.
  function guessBarShape(height) {
    const card = { x: BAR.margin, y: BAR.margin, width: BAR.width - 2 * BAR.margin, height: height - 2 * BAR.margin };
    setShape(bar, barShape({ card, width: BAR.width, height }));
  }

  // The bar fits its card exactly, so no empty window part covers what is below it.
  function fitBar(card) {
    const bottom = Number(card?.y) + Number(card?.height);
    if (!Number.isFinite(bottom)) return;
    const height = Math.min(BAR.most, Math.max(BAR.height, Math.ceil(bottom + BAR.margin)));
    if (bar.getBounds().height !== height) placeBar(height);
    setShape(bar, barShape({ card, width: BAR.width, height }));
  }

  function fitMark(layout) {
    if (!marks.length || (layout?.version != null && layout.version !== markVersion)) return;
    const rects = marks.flatMap(({ placement, kind }, i) => {
      const local = markShape({
        ...placement, ...placement.bounds, ringWidth: RING_WIDTH[kind || "circle"],
        label: layout?.labels?.[i],
      });
      if (marks.length === 1) return local;
      return local.map((r) => ({ ...r, x: r.x + placement.bounds.x, y: r.y + placement.bounds.y }));
    });
    if (marks.length === 1) setShape(mark, rects);
    else {
      pairRects = marks.map(targetBox).reduce(excludeBox, rects);
      placeBar();
    }
  }

  const listener = (event, message) => {
    if (!message || typeof message !== "object") return;
    const fromBar = bar && !bar.isDestroyed() && event.sender === bar.webContents;
    const fromMark = mark && !mark.isDestroyed() && event.sender === mark.webContents;
    if (message.action === "layout") {
      const boxes = message.boxes && typeof message.boxes === "object" ? message.boxes : {};
      if (fromBar) fitBar(boxes.card);
      else if (fromMark) fitMark(boxes);
      else {
        const drawn = liveDrawWindows().find((window) => event.sender === window.webContents);
        if (drawn) fitDrawing(drawn, boxes);
      }
      return;
    }
    if (fromBar) onAction(message);
  };
  ipcMain.on("gofer:computer-overlay-action", listener);

  // A second observation can arrive after hide() but before the display has
  // cleared. Every capture must wait for the same hide to finish.
  // For a screenshot, drawings hide too and come back afterwards (restoreDrawings), except
  // ones left from a turn that ended, which go. Ending a session leaves them to endDrawings.
  function hideMarks({ ending = false } = {}) {
    clearTimeout(markTimer);
    markTimer = null;
    if (mark && !mark.isDestroyed() && mark.isVisible()) {
      mark.hide();
      marksHidden = new Promise((resolve) => setTimeout(resolve, MARK_HIDE_MS));
    }
    if (!ending && scenes.length) {
      let drawingsHidden;
      if (drawLingering) drawingsHidden = clearDrawings();
      else {
        drawHidden = true;
        drawingsHidden = hideDrawWindows();
      }
      marksHidden = Promise.all([marksHidden, drawingsHidden]).then(() => {});
    }
    // Keep the bar in place while the question's mark is hidden for a capture.
    if (!markQuestionId && marks.length) {
      const pointer = marks[0].kind === "pointer";
      marks = [];
      pairRects = [];
      if (!pointer) placeBar();
    }
    return marksHidden;
  }

  return {
    state(view) {
      lastView = view;
      if (markQuestionId && !view.approvals?.some(({ id }) => id === markQuestionId)) {
        markQuestionId = null;
        markVersion += 1; // Clearing the mark can move the bar during a capture.
        hideMarks();
      }
      if (!view.active) {
        if (bar && !bar.isDestroyed()) bar.destroy();
        bar = null;
        barTall = null;
        return;
      }
      if (!bar || bar.isDestroyed()) {
        bar = new BrowserWindow(windowOptions({ title: "RT Computer Use", width: BAR.width, height: BAR.height }));
        prepare(bar, "bar");
      }
      const tall = Boolean(view.approvals?.length);
      if (barTall !== tall) {
        barTall = tall;
        const height = tall ? BAR.tall : BAR.height;
        placeBar(height);
        guessBarShape(height);
      }
      send(bar, view);
      if (!bar.isVisible()) bar.showInactive();
    },
    // An image or video preview for the bar's message (computer-overlay-media.cjs).
    media(payload) {
      if (bar && !bar.isDestroyed()) bar.webContents.send("gofer:computer-overlay-media", payload);
    },
    get markVersion() { return markVersion; },
    protectPointer(action) {
      const targets = [pixels.toDip({ x: action.x, y: action.y })];
      if (action.type === "drag") targets.push(pixels.toDip({ x: action.toX, y: action.toY }));
      pointerTargets = targets;
      placeBar();
      return () => {
        if (pointerTargets !== targets) return;
        pointerTargets = null;
        placeBar();
      };
    },
    mark(target, questionId = null) {
      markVersion += 1;
      markQuestionId = questionId;
      clearTimeout(markTimer);
      const group = placeMarks(screen, Array.isArray(target) ? target : [target], pixels);
      marks = group.marks;
      if (!mark || mark.isDestroyed()) {
        mark = new BrowserWindow(windowOptions({ title: "RT Computer Use mark", ...group.bounds }));
        mark.setIgnoreMouseEvents(true);
        prepare(mark, "mark");
      }
      mark.setBounds(group.bounds);
      if (marks.length === 1) placeBar();
      fitMark();
      send(mark, { marks, version: markVersion });
      if (!mark.isVisible()) mark.showInactive();
      markTimer = questionId ? null : setTimeout(hideMarks, marks[0].hold ? 8000 : 900);
    },
    restoreQuestionMark() {
      if (markQuestionId && mark && !mark.isDestroyed() && !mark.isVisible()) mark.showInactive();
    },
    settlePointer(ms) {
      if (marks[0]?.kind !== "pointer" || !mark || mark.isDestroyed() || !mark.isVisible()) return;
      // Give a newly created window time to load before counting the visible
      // feedback. A replacement mark or Stop cancels this timer.
      const previous = markTimer;
      const schedule = () => {
        if (markTimer !== previous) return;
        clearTimeout(markTimer);
        markTimer = setTimeout(hideMarks, ms - MARK_HIDE_MS);
      };
      if (mark.webContents.isLoading()) mark.webContents.once("did-finish-load", schedule);
      else schedule();
    },
    hideMarks,
    // items: computer-annotations.cjs's checked drawings in native pixels. They replace
    // earlier drawings and teaching marks, and fade after `seconds`.
    async draw(items, { seconds, origin = null, keepClear = [] } = {}) {
      protectedAreas = keepClear;
      markVersion += 1; // A screenshot in progress must not catch them half drawn.
      clearTimeout(markTimer);
      markTimer = null;
      markQuestionId = null;
      if (mark && !mark.isDestroyed() && mark.isVisible()) mark.hide();
      marks = [];
      pairRects = [];
      clearTimeout(drawTimer);
      drawVersion += 1;
      const version = drawVersion;
      drawLingering = false;
      drawHidden = false;
      const next = drawingScenes(screen, items, origin, pixels);
      // Windows on displays this drawing doesn't use go blank.
      const used = new Set(next.map((scene) => scene.display));
      for (const [display, window] of drawWindows) {
        if (!used.has(display) && !window.isDestroyed()) {
          window.hide();
          send(window, { drawing: null });
        }
      }
      scenes = next;
      drawBoxes = sceneBoxes(scenes);
      placeBar();
      let isComposited = false;
      try { isComposited = await composited(); } catch { /* Outlines work everywhere. */ }
      if (version !== drawVersion) return;
      plain = !isComposited;
      for (const scene of scenes) {
        const window = drawWindow(scene.display);
        window.setBounds(scene.bounds);
        const { width, height } = scene.bounds;
        send(window, { drawing: { items: scene.items, width, height, keepClear: clearAreas(scene.bounds), plain, version } });
      }
      scheduleFade(seconds * 1000);
    },
    // The protected windows moved while drawings are up.
    keepClear(areas) {
      if (!scenes.length || JSON.stringify(areas) === JSON.stringify(protectedAreas)) return;
      protectedAreas = areas;
      keepAreasClear();
    },
    clearDrawings,
    restoreDrawings,
    // The session ended: keep drawings at most lingerMs longer, or clear them now.
    endDrawings(lingerMs) {
      if (!scenes.length) return;
      if (!lingerMs) return void clearDrawings();
      drawLingering = true;
      restoreDrawings();
      if (drawEndsAt - Date.now() > lingerMs) scheduleFade(lingerMs);
    },
    ids() {
      return [bar, mark, ...liveDrawWindows()].filter((window) => window && !window.isDestroyed()).map((window) => nativeId(window));
    },
    // Click-through windows: never a target and never a cover.
    markIds() {
      return [mark, ...liveDrawWindows()].filter((window) => window && !window.isDestroyed()).map((window) => nativeId(window));
    },
    view: () => lastView,
    close() {
      clearTimeout(markTimer);
      markTimer = null;
      clearTimeout(drawTimer);
      drawTimer = null;
      ipcMain.removeListener("gofer:computer-overlay-action", listener);
      for (const window of [bar, mark, ...drawWindows.values()]) if (window && !window.isDestroyed()) window.destroy();
      drawWindows.clear();
      scenes = [];
      bar = null;
      mark = null;
    },
  };
}

function escapeShortcut(globalShortcut) {
  let handler = null;
  const claim = () => handler && globalShortcut.register("Escape", handler);
  return {
    claimEscape(next) { handler = next; if (!claim()) console.warn("RT Computer Use couldn't claim Esc; use the Stop button."); },
    releaseEscape() { if (handler) globalShortcut.unregister("Escape"); handler = null; },
    async pauseEscape(fn) {
      if (handler) globalShortcut.unregister("Escape");
      try { return await fn(); } finally { claim(); }
    },
  };
}

// What the paired phone may ask the window for (admin "phone"). Audio is 16 kHz 16-bit
// PCM in base64url, at most 6400 bytes (200 ms) a piece.
const PHONE_EVENTS = new Set(["start", "stop", "audio", "wake"]);
const PHONE_AUDIO_CHARS = 8534;
const PHONE_CANT_START = "Live voice can't start on your computer right now. Open Raticode there, turn on Computer in Rem resources and stop any recording.";
const WINDOW_CLOSED = "Raticode's window on your computer isn't open.";

function phoneRequest(body, { control, support, phoneReady, onPhone }) {
  const event = String(body?.event || "");
  if (!PHONE_EVENTS.has(event)) return { ok: false, detail: "Unknown phone request." };
  if (!control) return { ok: false, detail: support.reason || WINDOW_CLOSED };
  let payload = { event };
  if (event === "start") {
    const now = control.status();
    // The phone heard the wake word: its sound starts with that phrase. While its live voice
    // is muted, that unmutes it, as the wake word on this computer's microphone does.
    const wake = body.wake === true;
    if (!(wake && now.active && now.muted && now.voiceSource === "phone")) {
      if (now.active) return { ok: false, detail: "Stop the current RT Computer Use session first." };
      if (phoneReady()?.canStart !== true) return { ok: false, detail: PHONE_CANT_START };
    }
    if (wake) payload = { event, wake };
  } else if (event === "audio") {
    const data = typeof body.data === "string" ? body.data : "";
    const stream = typeof body.stream === "string" ? body.stream.slice(0, 64) : "";
    if (data.length > PHONE_AUDIO_CHARS || !/^[A-Za-z0-9_-]*$/.test(data) || !stream) return { ok: false, detail: "Invalid phone audio." };
    payload = { event, data, stream, purpose: body.purpose === "wake" ? "wake" : "voice", end: body.end === true };
  } else if (event === "wake") payload = { event, on: body.on === true };
  // The phone's connection dropped: nobody pressed Stop.
  else if (event === "stop" && body.lost === true) payload = { event, lost: true };
  return onPhone(payload) ? { ok: true } : { ok: false, detail: WINDOW_CLOSED };
}

// An instruction Rem handed to RT Computer Use (rem_computer_use.py). Live voice's queue
// takes it when a session is on; otherwise the window starts RT Computer Use's own thread
// with it (onInstruction), so RT Computer Use's model does it, never Rem's. The window
// answers whether it started the thread, and why not, so Rem never says it handed over
// work that went nowhere.
const INSTRUCTION_CHARS = 500;
const COMPUTER_BUSY = "Rem is using your computer in another thread. Try again when it finishes.";
const WINDOW_SILENT = "Raticode's window didn't say whether RT Computer Use started.";
// Under the backend's 10-second wait for the admin answer (rem_computer_use.py).
const INSTRUCTION_ANSWER_MS = 8000;
// Where Rem puts an instruction in live voice's queue (rem_computer_use.ORDERS less stop).
const INSTRUCTION_ORDERS = new Set(["add", "first", "replace"]);

// Rem's goal for RT Computer Use (rem_computer_goals.py): its ID, the token of the turn this
// hand-over starts, and the user's own words. The message that resumes a goal is longer than
// an instruction the user gave.
const GOAL_MESSAGE_CHARS = 2000;
const GOAL_ID = /^[A-Za-z0-9_-]{1,128}$/;
function goalOf(body) {
  const goal = body?.goal;
  if (!goal || typeof goal !== "object") return null;
  const text = typeof goal.text === "string" ? goal.text.replace(/\s+/g, " ").trim() : "";
  if (!GOAL_ID.test(String(goal.id)) || !GOAL_ID.test(String(goal.turn)) || !text || text.length > INSTRUCTION_CHARS) return undefined;
  return { id: goal.id, turn: goal.turn, text };
}

async function instructRequest(body, { control, support, onInstruction }) {
  const goal = goalOf(body);
  if (goal === undefined) return { ok: false, detail: "Invalid goal." };
  const text = typeof body?.text === "string" ? body.text.replace(/\s+/g, " ").trim() : "";
  if (!text || text.length > (goal ? GOAL_MESSAGE_CHARS : INSTRUCTION_CHARS)) return { ok: false, detail: "Invalid instruction." };
  const order = body?.order === undefined ? "add" : body.order;
  if (!INSTRUCTION_ORDERS.has(order)) return { ok: false, detail: "Invalid instruction order." };
  // The thread a goal worked in, so its next turn goes on there.
  const thread = typeof body?.thread === "string" && body.thread.length <= 128 ? body.thread : "";
  if (!control) return { ok: false, detail: support.reason || WINDOW_CLOSED };
  if (control.queueInstruction(text, order, goal)) return { ok: true, queued: true };
  if (control.status().active) return { ok: false, detail: COMPUTER_BUSY };
  const answer = await onInstruction({ text, ...(goal ? { goal: goal.id } : {}), ...(thread ? { thread } : {}) });
  if (answer?.ok === true) {
    // Rem directs the thread it started: its questions go to Rem first (askRem), and when its
    // turn ends Rem settles its goal (checkTurn).
    if (typeof answer.owner === "string" && answer.owner) control.directByRem(answer.owner, goal ? goal.text : text, goal);
    return { ok: true, started: true, ...(typeof answer.threadId === "string" ? { thread: answer.threadId } : {}) };
  }
  const detail = typeof answer?.detail === "string" && answer.detail.trim() ? answer.detail.trim().slice(0, 300) : WINDOW_CLOSED;
  return { ok: false, detail };
}

// Asks the window to start RT Computer Use's thread with an instruction and waits for its
// answer (main.js: "gofer:computer-instruction" out, "gofer:computer-instruction-result"
// back). [send](payload) → false when no window could take it.
function createInstructionRelay({ send, timeoutMs = INSTRUCTION_ANSWER_MS, newId = () => crypto.randomUUID() }) {
  const waiting = new Map();
  return {
    request(payload) {
      const id = newId();
      return new Promise(resolve => {
        const timer = setTimeout(() => {
          waiting.delete(id);
          resolve({ ok: false, detail: WINDOW_SILENT });
        }, timeoutMs);
        waiting.set(id, { resolve, timer });
        if (!send({ ...payload, id })) {
          clearTimeout(timer);
          waiting.delete(id);
          resolve({ ok: false, detail: WINDOW_CLOSED });
        }
      });
    },
    // The window's answer for one request; a late or unknown one changes nothing.
    settle(answer) {
      const entry = typeof answer?.id === "string" ? waiting.get(answer.id) : null;
      if (!entry) return false;
      waiting.delete(answer.id);
      clearTimeout(entry.timer);
      // The thread the window started, so the main process can name its owner.
      const threadId = typeof answer.threadId === "string" && answer.threadId.length <= 128 ? answer.threadId : "";
      entry.resolve({ ok: answer.ok === true, detail: typeof answer.detail === "string" ? answer.detail : "", ...(threadId ? { threadId } : {}) });
      return true;
    },
  };
}

function clamped(value, low, high, fallback) {
  const number = Number(value);
  return Number.isFinite(number) ? Math.max(low, Math.min(high, Math.round(number))) : fallback;
}

async function startComputerUse({
  BrowserWindow, globalShortcut, ipcMain, nativeImage, screen, userData, dataDir, onVoiceState, permissions, actionLimit,
  // macOS: pictures of the screen and its privacy permissions (computer-macos.cjs).
  desktopCapturer = null, systemPreferences = null,
  ozone = "", env = process.env, platform = process.platform, driver: suppliedDriver = null,
  createControl = createComputerControl,
  // The paired phone: what the window reported it can do, and how to hand it phone audio and taps.
  phoneReady = () => ({}), onPhone = () => false,
  // Whether this computer's screen is locked, for someone who starts live voice from the phone.
  screenLocked = async () => false,
  // Rem's instructions for RT Computer Use when no live voice session holds a queue:
  // resolves to { ok, detail, owner }, whether the window started RT Computer Use's thread
  // and the owner of that thread's Computer access.
  onInstruction = async () => ({ ok: false }),
  // Links in the bar's message open like chat's, and its images and video previews load
  // through the backend (main.js's backendRequest).
  openLink = () => {}, backendRequest = null,
  // Rem needs the user before RT Computer Use can go on ({ title, body }): the app that covers
  // Raticode may be the one waiting for them, so main.js shows a notification.
  onNeedsUser = () => {},
}) {
  const { support, driver, consent } = suppliedDriver ? { support: { kind: suppliedDriver.kind }, driver: suppliedDriver }
    : desktopDriver({ platform, env, ozone, dataDir, userData, electron: { screen, desktopCapturer, systemPreferences } });
  const capabilities = createCapabilityRegistry();
  const apps = support.kind === "macos" ? macApps() : computerApps({ env });
  const media = backendRequest && createOverlayMedia({ request: backendRequest });
  let control = null;
  const overlay = createOverlay({
    BrowserWindow, screen, ipcMain, shape: platform === "linux",
    ...(driver?.kind === "windows" && typeof screen.screenToDipPoint === "function" ? { pixels: windowsPixels(screen, driver) } : {}),
    // A Wayland desktop always composites XWayland windows; plain X11 may not.
    composited: async () => support.kind !== "x11" || Boolean(await driver?.compositing?.()),
    onAction: ({ action, id, value }) => {
      if (action === "stop") control?.stop("button");
      else if (action === "pause") control?.pause("button");
      else if (action === "resume") control?.resume();
      else if (action === "thread") control?.openVoiceThread();
      else if (action === "mute") control?.toggleMute();
      else if (action === "dismiss") control?.dismissReply();
      else if (action === "answer") control?.answer(String(id || ""), String(value || ""), { fromBar: true });
      else if (action === "link") openLink(String(value || ""));
      else if (action === "image" || action === "preview") void media?.load(action, value)?.then(overlay.media);
    },
  });
  if (driver) {
    control = createControl({
      driver, apps,
      encode: jpegEncoder(nativeImage),
      overlay,
      shortcuts: escapeShortcut(globalShortcut),
      onVoiceState,
      permissions,
      actionLimit,
      phoneReady,
      screenLocked,
      // RT Computer Use's questions in a session Rem directs go to Rem first.
      onQuestion: backendRequest ? (question) => backendRequest("POST", "/api/computer/rem-answer", question) : null,
      onTurnEnded: backendRequest ? async (turn) => {
        const result = await backendRequest("POST", "/api/computer/rem-check", turn);
        const { title, body } = result?.notice || {};
        if (typeof title === "string" && title && typeof body === "string") onNeedsUser({ title, body });
        return result;
      } : null,
      // The user stopped RT Computer Use: Rem's goal for it ends too, even between its turns.
      onGoalStop: backendRequest ? (why) => backendRequest("POST", "/api/computer/goal-stop", { why }) : null,
      // What happened on the bar goes into Rem's record of what RT Computer Use did.
      onActivity: backendRequest ? (activity) => backendRequest("POST", "/api/computer/activity", activity) : null,
      revokeOwner: (owner) => capabilities.revokeOwner(owner),
      ownWindows: () => new Set([...BrowserWindow.getAllWindows().map((window) => nativeId(window)), ...overlay.ids()].filter(Boolean)),
      // /proc tells a window's program on Linux; the macOS driver knows it from the window list.
      ...(typeof driver.programNames === "function" ? { programNames: driver.programNames } : {}),
      passThrough: () => new Set(overlay.markIds()),
      overlayWindows: () => new Set(overlay.ids()),
      ownPid: process.pid,
      log: createActionLog(path.join(userData, "computer-use", "actions.jsonl")),
    });
    capabilities.onEnd(() => control.grantsEnded(capabilities.activeOwners()));
  }
  const handle = async (request, grant, onDelivered, signal) => {
    if (!control) throw new Error(support.reason);
    return control.handle(request, grant, onDelivered, signal);
  };
  const service = await startAgentBrowserService(handle, capabilities, {
    route: "/computer",
    ended: ENDED,
    // The turn's MCP server swaps its grant file for a private copy as it starts.
    claimOnce: true,
    beforeGrant: body => control?.checkVoicePlan(body.owner, body.voicePlan),
    admin: {
      review: async body => {
        const grant = capabilities.resolve(body.capability);
        if (!grant || !control) throw new Error(support.reason || ENDED);
        const allowed = await control.review(body.text, {
          ...grant, isActive: () => capabilities.resolve(body.capability) === grant,
        });
        return { allowed };
      },
      status: () => ({ support: support.kind, reason: support.reason || "", ...(control ? control.status() : { active: false }) }),
      // The backend's push to the paired phone: answers when anything on the bar changes.
      watch: async (body) => ({ support: support.kind, reason: support.reason || "",
        ...(control ? await control.watch(Number(body.after), clamped(body.timeoutMs, 0, 25_000, 20_000)) : { active: false }) }),
      phone: (body) => phoneRequest(body, { control, support, phoneReady, onPhone }),
      instruct: (body) => instructRequest(body, { control, support, onInstruction }),
      clear: () => ({ cleared: Boolean(control?.clearQueue()) }),
      preview: async (body) => (control
        ? control.preview({ maxSide: clamped(body.maxSide, 64, 1280, 640), quality: clamped(body.quality, 20, 90, 60) })
        : { jpeg: "" }),
      answer: (body) => ({ answered: Boolean(control?.answer(String(body.id || ""), String(body.value || ""))) }),
      stop: () => ({ stopped: Boolean(control?.stop("remote")) }),
      resume: () => ({ resumed: Boolean(control?.resume()) }),
    },
  });
  return {
    service,
    control,
    support,
    kdeConsent: consent && {
      status: consent.status,
      set(enabled) {
        if (enabled === false) control.stop("user-stop");
        return consent.set(enabled);
      },
    },
    close() {
      control?.stop("quit");
      overlay.close();
      driver?.close?.();
      service.close();
    },
  };
}

module.exports = { createInstructionRelay, createOverlay, desktopDriver, driverSupport, jpegEncoder, startComputerUse };
