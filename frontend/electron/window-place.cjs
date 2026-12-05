// Where a window opens and how it remembers its place: Raticode's main window
// (main-window.json in the data folder) and the Browser's own window
// (browser-window.json, see browser-window.cjs). A saved place is kept only while
// part of the window's title bar is on a connected screen, so a window left on a
// monitor that has since been unplugged opens on one that is there.
const fs = require("node:fs");
const path = require("node:path");
const { writeFileAtomicSync } = require("./atomic-file.cjs");

// Enough of the window on a screen to grab its title bar.
const MIN_VISIBLE = 80;
const SAVE_DELAY_MS = 400;
// Half of a 1280×960 screen, for side-by-side snapping. Below Settings > Layout's
// compact width the renderer shows one side pane at a time over the main view.
const MAIN_WINDOW = { minSize: { width: 640, height: 480 }, defaultSize: { width: 1440, height: 960 } };
const SAVED_EVENTS = ["move", "resize", "maximize", "unmaximize", "enter-full-screen", "leave-full-screen"];

function whole(value) {
  return Number.isFinite(value) ? Math.round(value) : NaN;
}

function overlap(a, b) {
  const width = Math.min(a.x + a.width, b.x + b.width) - Math.max(a.x, b.x);
  const height = Math.min(a.y + a.height, b.y + b.height) - Math.max(a.y, b.y);
  return width > 0 && height > 0 ? { width, height } : null;
}

// The saved place when it is still on a screen, else the saved (or default) size
// centred on the fallback display's work area. Never smaller than minSize, and
// never larger than the screen it lands on.
function placeOnScreen(saved, displays = [], fallback = null, { minSize, defaultSize }) {
  const areas = displays.map((display) => display?.workArea).filter((area) => area && area.width > 0 && area.height > 0);
  const home = fallback?.workArea || areas[0] || { x: 0, y: 0, width: 1280, height: 800 };
  const size = {
    width: whole(saved?.width),
    height: whole(saved?.height),
  };
  const widthOk = size.width >= minSize.width;
  const heightOk = size.height >= minSize.height;
  const x = whole(saved?.x);
  const y = whole(saved?.y);
  if (widthOk && heightOk && Number.isFinite(x) && Number.isFinite(y)) {
    const rect = { x, y, width: size.width, height: size.height };
    // The top strip, where the title bar is, has to be reachable.
    const titleBar = { x, y, width: size.width, height: Math.min(size.height, 40) };
    const area = areas.find((candidate) => {
      const shared = overlap(titleBar, candidate);
      return shared && shared.width >= MIN_VISIBLE;
    });
    if (area) {
      return {
        ...rect,
        width: Math.min(rect.width, Math.max(minSize.width, area.width)),
        height: Math.min(rect.height, Math.max(minSize.height, area.height)),
      };
    }
  }
  const width = Math.max(minSize.width, Math.min(widthOk ? size.width : defaultSize.width, home.width));
  const height = Math.max(minSize.height, Math.min(heightOk ? size.height : defaultSize.height, home.height));
  return {
    x: Math.round(home.x + (home.width - width) / 2),
    y: Math.round(home.y + (home.height - height) / 2),
    width,
    height,
  };
}

// How the main window opens: its saved place on a connected screen (or centred on
// the primary one), maximized when it was left maximized or full screen, or when
// nothing is saved yet, so a first start still fills the screen.
function mainWindowStart(saved, displays = [], primary = null) {
  return {
    bounds: placeOnScreen(saved, displays, primary, MAIN_WINDOW),
    maximize: !saved || saved.maximized === true || saved.fullScreen === true,
  };
}

// One window's saved place in `file`. track() saves it a moment after the window
// moves, resizes, maximizes or leaves either; call save() when it closes.
function createWindowPlaceStore(file, { log = () => {}, what = "window", delayMs = SAVE_DELAY_MS } = {}) {
  let timer = null;

  function read() {
    try {
      const saved = JSON.parse(fs.readFileSync(file, "utf8"));
      return saved && typeof saved === "object" && !Array.isArray(saved) ? saved : null;
    } catch {
      return null;
    }
  }

  function save(window) {
    clearTimeout(timer);
    timer = null;
    // A hidden or minimized window keeps the place it was last seen in.
    if (!window || window.isDestroyed() || window.isVisible?.() === false || window.isMinimized?.() === true) return;
    // A maximized or full-screen window remembers the size it goes back to. Any other
    // window keeps the size it shows: on X11, a maximize no window manager carried out
    // leaves getNormalBounds() at the size from before it.
    const maximized = window.isMaximized?.() === true;
    const fullScreen = window.isFullScreen?.() === true;
    const bounds = (maximized || fullScreen) && typeof window.getNormalBounds === "function" ? window.getNormalBounds() : window.getBounds();
    const record = {
      x: bounds.x,
      y: bounds.y,
      width: bounds.width,
      height: bounds.height,
      maximized,
      fullScreen,
    };
    try {
      fs.mkdirSync(path.dirname(file), { recursive: true });
      writeFileAtomicSync(file, JSON.stringify(record), { durable: false });
    } catch (error) {
      log("warn", `Could not remember the ${what}'s place: ${error.message}`);
    }
  }

  function saveSoon(window) {
    clearTimeout(timer);
    timer = setTimeout(() => save(window), delayMs);
    timer.unref?.();
  }

  function track(window) {
    const soon = () => saveSoon(window);
    for (const name of SAVED_EVENTS) window.on(name, soon);
  }

  return { read, save, track };
}

module.exports = { MAIN_WINDOW, createWindowPlaceStore, mainWindowStart, placeOnScreen };
