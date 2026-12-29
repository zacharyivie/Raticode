// RT Computer Use's macOS driver. Pixels come from Electron's desktopCapturer (Screen &
// System Audio Recording permission). The window list, mouse and keyboard go through a
// small JavaScript for Automation helper run by /usr/bin/osascript
// (computer-macos-helper.js), which macOS lets act only once Raticode has Accessibility
// permission. No native module and no build step.
//
// Coordinates: the controller works in native pixels from the top left of the desktop's
// bounding box. macOS reports points, so a point becomes (point - desktop top left) *
// the main display's scale factor, the same scale the overlay divides by. A display left
// of or above the main one gives the desktop a negative top left, reported as `origin`
// so the overlay's marks and drawings land where Rem aimed.
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { spawn } = require("node:child_process");
const { createInterface } = require("node:readline");
const { appsNamedIn } = require("./computer-apps.cjs");
const { KeyboardRefusal, comboParts } = require("./computer-x11.cjs");

const ACCESSIBILITY = "macOS hasn't given Raticode Accessibility access, so Rem can't use the mouse or keyboard. Allow Raticode in System Settings > Privacy & Security > Accessibility, then try again.";
const SCREEN = "macOS hasn't given Raticode Screen & System Audio Recording access, so Rem can't see the screen. Allow Raticode in System Settings > Privacy & Security > Screen & System Audio Recording, then quit and reopen Raticode.";
const HELPER_GONE = "RT Computer Use's macOS helper stopped. Rem will start it again on the next action.";
const HELPER_MS = 8000;

// CGEventType values for mouse events.
const MOUSE = Object.freeze({
  moved: 5,
  1: { down: 1, up: 2, dragged: 6, button: 0 },
  3: { down: 3, up: 4, dragged: 7, button: 1 },
  2: { down: 25, up: 26, dragged: 27, button: 2 },
});
// X11 buttons 4 to 7 are scroll steps: up, down, left, right.
const SCROLL = Object.freeze({ 4: { dy: 1, dx: 0 }, 5: { dy: -1, dx: 0 }, 6: { dy: 0, dx: 1 }, 7: { dy: 0, dx: -1 } });
// A second press of the same button this soon, this close, is a double click.
const DOUBLE_CLICK_MS = 500;
const DOUBLE_CLICK_PX = 4;

// CGEventFlags for the modifiers.
const FLAG = Object.freeze({ shift: 0x20000, ctrl: 0x40000, alt: 0x80000, cmd: 0x100000 });
// macOS virtual key codes (Carbon's kVK_*). Modifiers carry their flag.
const MODIFIER_KEYS = Object.freeze({
  shift: { code: 0x38, flag: FLAG.shift }, ctrl: { code: 0x3b, flag: FLAG.ctrl }, control: { code: 0x3b, flag: FLAG.ctrl },
  alt: { code: 0x3a, flag: FLAG.alt }, option: { code: 0x3a, flag: FLAG.alt }, opt: { code: 0x3a, flag: FLAG.alt },
  cmd: { code: 0x37, flag: FLAG.cmd }, command: { code: 0x37, flag: FLAG.cmd }, super: { code: 0x37, flag: FLAG.cmd },
  meta: { code: 0x37, flag: FLAG.cmd }, win: { code: 0x37, flag: FLAG.cmd },
});
const NAMED_CODES = Object.freeze({
  enter: 0x24, return: 0x24, kp_enter: 0x4c, tab: 0x30, escape: 0x35, esc: 0x35, backspace: 0x33,
  delete: 0x75, del: 0x75, home: 0x73, end: 0x77, pageup: 0x74, pagedown: 0x79, pgup: 0x74, pgdn: 0x79,
  left: 0x7b, right: 0x7c, down: 0x7d, up: 0x7e, arrowleft: 0x7b, arrowright: 0x7c, arrowdown: 0x7d, arrowup: 0x7e,
  space: 0x31, insert: 0x72, help: 0x72,
  f1: 0x7a, f2: 0x78, f3: 0x63, f4: 0x76, f5: 0x60, f6: 0x61, f7: 0x62, f8: 0x64, f9: 0x65, f10: 0x6d,
  f11: 0x67, f12: 0x6f, f13: 0x69, f14: 0x6b, f15: 0x71, f16: 0x6a, f17: 0x40, f18: 0x4f, f19: 0x50, f20: 0x5a,
});
// The keys of an ANSI (US) keyboard by the character they type, and the Shift-level
// characters on the same keys.
const ANSI_CODES = Object.freeze({
  a: 0x00, s: 0x01, d: 0x02, f: 0x03, h: 0x04, g: 0x05, z: 0x06, x: 0x07, c: 0x08, v: 0x09, b: 0x0b, q: 0x0c,
  w: 0x0d, e: 0x0e, r: 0x0f, y: 0x10, t: 0x11, 1: 0x12, 2: 0x13, 3: 0x14, 4: 0x15, 6: 0x16, 5: 0x17, "=": 0x18,
  9: 0x19, 7: 0x1a, "-": 0x1b, 8: 0x1c, 0: 0x1d, "]": 0x1e, o: 0x1f, u: 0x20, "[": 0x21, i: 0x22, p: 0x23,
  l: 0x25, j: 0x26, "'": 0x27, k: 0x28, ";": 0x29, "\\": 0x2a, ",": 0x2b, "/": 0x2c, n: 0x2d, m: 0x2e, ".": 0x2f,
  "`": 0x32,
});
const ANSI_SHIFTED = Object.freeze({
  "!": "1", "@": "2", "#": "3", $: "4", "%": "5", "^": "6", "&": "7", "*": "8", "(": "9", ")": "0", _: "-", "+": "=",
  "{": "[", "}": "]", "|": "\\", ":": ";", "\"": "'", "<": ",", ">": ".", "?": "/", "~": "`",
});
// Keyboard layouts whose letters, digits and punctuation sit where an ANSI keyboard has
// them. With any other layout a key code could type another letter (on AZERTY the A
// position types Q, so cmd+a would quit), so shortcuts with a character are refused.
const ANSI_LAYOUTS = /^com\.apple\.keylayout\.(US|ABC|USExtended|ABC-Extended|USInternational-PC|British|British-PC|Australian|Canadian|Irish|IrishExtended)$/;

// The helper reads ASCII only, so a request never splits a character between reads.
function asciiJson(value) {
  return JSON.stringify(value).replace(/[\u007f-￿]/g, (char) => `\\u${char.charCodeAt(0).toString(16).padStart(4, "0")}`);
}

// The osascript helper, started on first use and again after it stops.
function macHelper({ run = spawn, file = path.join(__dirname, "computer-macos-helper.js"), timeoutMs = HELPER_MS } = {}) {
  let child = null;
  let pending = [];
  function stop() {
    const current = child;
    child = null;
    if (current) current.kill();
    for (const item of pending.splice(0)) {
      clearTimeout(item.timer);
      item.reject(new Error(HELPER_GONE));
    }
  }
  function start() {
    // Electron reads files inside app.asar; osascript can't, so the code goes as an argument.
    const code = fs.readFileSync(file, "utf8");
    const started = run("/usr/bin/osascript", ["-l", "JavaScript", "-e", code], { stdio: ["pipe", "pipe", "ignore"] });
    const mine = () => child === started;
    started.on("exit", () => { if (mine()) stop(); });
    started.on("error", () => { if (mine()) stop(); });
    started.stdin.on("error", () => { if (mine()) stop(); });
    createInterface({ input: started.stdout }).on("line", (line) => {
      if (!mine()) return;
      const item = pending.shift();
      if (!item) return;
      clearTimeout(item.timer);
      let reply;
      try { reply = JSON.parse(line); } catch { item.reject(new Error("RT Computer Use's macOS helper sent an invalid reply.")); stop(); return; }
      if (reply && typeof reply.failed === "string") item.reject(new Error(`macOS refused the request: ${reply.failed}`));
      else item.resolve(reply?.result);
    });
    child = started;
  }
  return {
    call(op, args = {}) {
      if (!child) start();
      return new Promise((resolve, reject) => {
        pending.push({ resolve, reject, timer: setTimeout(stop, timeoutMs) });
        child.stdin.write(`${asciiJson([op, [args]])}\n`);
      });
    },
    close: stop,
    get running() { return Boolean(child); },
  };
}

// The keys of a combination as macOS key codes and modifier flags, in press order. A
// character on the Shift level ("!" on an ANSI keyboard) gets Shift added before it.
// layout: the keyboard layout's input source ID, which decides whether a character key
// can be pressed by its code at all.
function macCombo(combo, layout) {
  const parts = comboParts(combo);
  if (!parts.length || parts.length > 5) throw new KeyboardRefusal(`Name a key or a combination such as cmd+a, not "${combo}".`);
  const keys = [];
  const add = (key) => { if (!keys.some((item) => item.code === key.code)) keys.push(key); };
  const names = parts.map((part) => part.toLowerCase());
  for (const [index, part] of parts.entries()) {
    const name = names[index];
    if (MODIFIER_KEYS[name]) { add(MODIFIER_KEYS[name]); continue; }
    if (NAMED_CODES[name] !== undefined) { add({ code: NAMED_CODES[name], flag: 0 }); continue; }
    const character = name === "plus" ? "+" : [...part].length === 1 ? part.toLowerCase() : "";
    if (!character) throw new KeyboardRefusal(`Unknown key "${part}".`);
    const base = ANSI_SHIFTED[character] ?? character;
    const code = ANSI_CODES[base];
    if (code === undefined) throw new KeyboardRefusal(`The keyboard has no key for "${part}" in a shortcut. Type text with a type action instead.`);
    if (!ANSI_LAYOUTS.test(layout || "")) {
      throw new KeyboardRefusal(`macOS's keyboard layout here (${layout || "unknown"}) doesn't put "${part}" where Rem would press it. Shortcuts with letters, digits or punctuation need the ABC or U.S. layout; named keys such as return, tab, escape and the arrows work with any layout.`);
    }
    if (ANSI_SHIFTED[character] && !names.includes("shift")) add(MODIFIER_KEYS.shift);
    add({ code, flag: 0 });
  }
  return keys;
}

// The desktop as one picture: the bounding box of every display, in native pixels.
function desktopLayout(screen) {
  const displays = screen.getAllDisplays();
  const primary = screen.getPrimaryDisplay();
  const scale = primary.scaleFactor || 1;
  const left = Math.min(...displays.map(({ bounds }) => bounds.x));
  const top = Math.min(...displays.map(({ bounds }) => bounds.y));
  const right = Math.max(...displays.map(({ bounds }) => bounds.x + bounds.width));
  const bottom = Math.max(...displays.map(({ bounds }) => bounds.y + bounds.height));
  return {
    scale, left, top,
    width: Math.round((right - left) * scale),
    height: Math.round((bottom - top) * scale),
    displays: displays.map((display) => ({
      id: String(display.id),
      rect: {
        x: Math.round((display.bounds.x - left) * scale), y: Math.round((display.bounds.y - top) * scale),
        width: Math.round(display.bounds.width * scale), height: Math.round(display.bounds.height * scale),
      },
    })),
    key: displays.map(({ id, bounds, scaleFactor }) => `${id}:${bounds.x},${bounds.y},${bounds.width}x${bounds.height}@${scaleFactor}`).join(";"),
  };
}

function overlap(a, b) {
  const x = Math.max(a.x, b.x);
  const y = Math.max(a.y, b.y);
  const right = Math.min(a.x + a.width, b.x + b.width);
  const bottom = Math.min(a.y + a.height, b.y + b.height);
  return right > x && bottom > y ? { x, y, width: right - x, height: bottom - y } : null;
}

// Copies the part of a BGRA picture placed at [at] that falls inside [frame] (at [origin]).
function paste(frame, origin, picture, at) {
  const area = overlap({ x: origin.x, y: origin.y, width: frame.width, height: frame.height }, { ...at, width: picture.width, height: picture.height });
  if (!area) return;
  for (let row = 0; row < area.height; row += 1) {
    const from = ((area.y - at.y + row) * picture.width + (area.x - at.x)) * 4;
    const to = ((area.y - origin.y + row) * frame.width + (area.x - origin.x)) * 4;
    picture.data.copy(frame.data, to, from, from + area.width * 4);
  }
}

// A thumbnail at exactly width x height, as BGRA pixels.
function pixels(image, width, height) {
  const size = image.getSize();
  const exact = size.width === width && size.height === height ? image : image.resize({ width, height, quality: "best" });
  const actual = exact.getSize();
  return { width: actual.width, height: actual.height, data: exact.toBitmap() };
}

// Electron objects: screen, desktopCapturer, systemPreferences. helper: macHelper().
function createMacDriver({ screen, desktopCapturer, systemPreferences = null, helper = macHelper(), now = () => Date.now() } = {}) {
  let changes = 0;
  let lastKey = "";
  let lastList = { windows: [], programs: new Map() };
  let askedAccessibility = false;
  let askedScreen = false;
  // What Rem holds down: key codes in press order, with their flags, and mouse buttons.
  const held = { keys: [], buttons: new Set() };
  let lastClick = null;
  let point = null;

  for (const event of ["display-added", "display-removed", "display-metrics-changed"]) screen.on?.(event, () => { changes += 1; });

  function current() {
    const desktop = desktopLayout(screen);
    if (desktop.key !== lastKey) {
      if (lastKey) changes += 1;
      lastKey = desktop.key;
    }
    return desktop;
  }

  const toNative = (desktop, x, y) => ({ x: Math.round((x - desktop.left) * desktop.scale), y: Math.round((y - desktop.top) * desktop.scale) });
  const toPoint = (desktop, x, y) => ({ x: x / desktop.scale + desktop.left, y: y / desktop.scale + desktop.top });
  const flags = () => held.keys.reduce((sum, key) => sum | key.flag, 0);

  function requireInput() {
    if (typeof systemPreferences?.isTrustedAccessibilityClient !== "function") return;
    if (systemPreferences.isTrustedAccessibilityClient(false)) return;
    // The first refusal shows macOS's own prompt, which opens the right settings page.
    if (!askedAccessibility) {
      askedAccessibility = true;
      try { systemPreferences.isTrustedAccessibilityClient(true); } catch { /* The message says where to allow it. */ }
    }
    throw new Error(ACCESSIBILITY);
  }

  async function requireCapture() {
    if (typeof systemPreferences?.getMediaAccessStatus !== "function") return;
    let state = "unknown";
    try { state = systemPreferences.getMediaAccessStatus("screen"); } catch { /* unknown */ }
    if (state === "granted") return;
    // Asking for sources the first time shows macOS's prompt; until it's allowed and
    // Raticode restarts, pictures hold only the wallpaper.
    if (state === "not-determined" && !askedScreen) {
      askedScreen = true;
      await desktopCapturer.getSources({ types: ["screen"], thumbnailSize: { width: 1, height: 1 } }).catch(() => {});
    }
    throw new Error(SCREEN);
  }

  async function keyboardLayout() {
    // Switching apps can also switch the input source. Never reuse an earlier
    // layout for a new shortcut, even in the same turn.
    return helper.call("layout").then((id) => String(id || ""), () => "");
  }

  // The list from the helper as the controller reads windows: bottom first, native pixels.
  function toWindows(raw, desktop) {
    const apps = raw?.apps && typeof raw.apps === "object" ? raw.apps : {};
    const list = Array.isArray(raw?.windows) ? raw.windows : [];
    const front = Number(raw?.front) || 0;
    const focused = list.find((window) => window.pid === front && window.layer === 0 && window.alpha > 0 && window.width > 1 && window.height > 1);
    // Open and Save panels run in this service, over the app that asked. That app stays
    // frontmost, so its window counts as the dialog too: the keys go to the panel.
    const isPanel = (window) => apps[String(window?.pid)]?.bundle === "com.apple.appkit.xpc.openAndSavePanelService";
    // Only a panel in front of that window (the list is front first): another app's panel
    // stays behind it and says nothing about where the keys go.
    const panelOpen = list.slice(0, Math.max(0, list.indexOf(focused))).some((window) => isPanel(window) && window.width > 1 && window.height > 1);
    const programs = new Map();
    const windows = [];
    for (const window of [...list].reverse()) {
      if (!Number.isInteger(window?.id) || window.id <= 0 || !(window.width > 0) || !(window.height > 0)) continue;
      const app = apps[String(window.pid)] || null;
      if (app?.executable) programs.set(window.pid, [path.basename(app.executable)]);
      const origin = toNative(desktop, window.x, window.y);
      const corner = toNative(desktop, window.x + window.width, window.y + window.height);
      windows.push({
        id: window.id,
        app: String(window.owner || app?.name || ""),
        appInstance: String(app?.bundle || ""),
        title: String(window.title || ""),
        pid: window.pid,
        popup: window.layer !== 0,
        focused: window === focused,
        focusedByManager: window === focused,
        // A launcher can keep an invisible window open; it doesn't have the keyboard.
        ...(window.alpha === 0 ? { transparent: true } : {}),
        // Excluded from capture (NSWindowSharingNone), such as a password field's window.
        ...(window.sharing === 0 ? { protected: true } : {}),
        ...(isPanel(window) || (panelOpen && window === focused) ? { dialog: true } : {}),
        x: origin.x, y: origin.y, width: corner.x - origin.x, height: corner.y - origin.y,
      });
    }
    lastList = { windows, programs };
    return windows;
  }

  async function windows() {
    const desktop = current();
    return toWindows(await helper.call("windows"), desktop);
  }

  async function mouse(type, x, y, button = 0, clicks = 0) {
    await helper.call("mouse", { type, x, y, button, clicks, flags: flags() });
  }

  async function keyEvent(key, down) {
    if (down) held.keys.push(key);
    else {
      const index = held.keys.lastIndexOf(key);
      if (index >= 0) held.keys.splice(index, 1);
    }
    await helper.call("key", { code: key.code, down, flags: flags() });
  }

  // Each key goes down in order and up in reverse; a failed press still releases the rest.
  async function pressKeys(keys, active, hold) {
    requireInput();
    let pressed = 0;
    let failure;
    try {
      for (const key of keys) {
        if (active && !active()) break;
        pressed += 1;
        await keyEvent(key, true);
      }
      if (hold && pressed === keys.length && (!active || active())) await hold();
    } catch (error) { failure = error; }
    for (let index = pressed - 1; index >= 0; index -= 1) {
      try { await keyEvent(keys[index], false); } catch (error) { failure ??= error; }
    }
    if (failure) throw failure;
    return pressed === keys.length;
  }

  async function pointer() {
    const cursor = screen.getCursorScreenPoint();
    return toNative(current(), cursor.x, cursor.y);
  }

  async function button(number, down, active) {
    requireInput();
    if (down && active && !active()) return false;
    if (SCROLL[number]) {
      if (down) await helper.call("scroll", { ...SCROLL[number], flags: flags() });
      return true;
    }
    const kind = MOUSE[number];
    if (!kind) throw new Error(`macOS has no mouse button ${number} for Rem to press.`);
    const at = point ?? await pointer();
    const target = toPoint(current(), at.x, at.y);
    let clicks;
    if (down) {
      const time = now();
      const again = lastClick && lastClick.button === number && time - lastClick.at <= DOUBLE_CLICK_MS
        && Math.abs(lastClick.x - at.x) <= DOUBLE_CLICK_PX && Math.abs(lastClick.y - at.y) <= DOUBLE_CLICK_PX;
      clicks = again ? Math.min(3, lastClick.clicks + 1) : 1;
      lastClick = { button: number, at: time, x: at.x, y: at.y, clicks };
      held.buttons.add(number);
    } else {
      clicks = lastClick?.button === number ? lastClick.clicks : 1;
      held.buttons.delete(number);
    }
    await mouse(down ? kind.down : kind.up, target.x, target.y, kind.button, clicks);
    return true;
  }

  return {
    kind: "macos",
    dragInterval: 32,
    // Programs behind a window's pid, from the last window list: the app's executable.
    programNames(pid, { requireExecutable = false } = {}) {
      // Without an executable there is nothing else to go by, required or not.
      void requireExecutable;
      return [...(lastList.programs.get(pid) ?? [])];
    },
    get origin() {
      const desktop = current();
      return desktop.left || desktop.top ? { x: Math.round(desktop.left * desktop.scale), y: Math.round(desktop.top * desktop.scale) } : null;
    },
    get screenVersion() {
      const desktop = current();
      return `${changes}:${desktop.width}x${desktop.height}`;
    },
    async screen() {
      const { width, height } = current();
      return { width, height };
    },
    // macOS always composites, so drawings can use see-through fills.
    async compositing() { return true; },

    // BGRA pixels in native coordinates, the whole desktop by default. Each display is
    // read at its own size and scaled to its part of the desktop.
    async capture(region) {
      await requireCapture();
      const desktop = current();
      const rect = region ?? { x: 0, y: 0, width: desktop.width, height: desktop.height };
      const frame = { width: rect.width, height: rect.height, data: Buffer.alloc(rect.width * rect.height * 4) };
      const shown = desktop.displays.filter((display) => overlap(display.rect, rect));
      if (!shown.length) return frame;
      const thumbnailSize = {
        width: Math.max(...shown.map((display) => display.rect.width)),
        height: Math.max(...shown.map((display) => display.rect.height)),
      };
      const sources = await desktopCapturer.getSources({ types: ["screen"], thumbnailSize });
      for (const display of shown) {
        const source = sources.find((item) => String(item.display_id) === display.id);
        if (!source || source.thumbnail.isEmpty()) throw new Error(`macOS returned no picture of display ${display.id}. ${SCREEN}`);
        paste(frame, rect, pixels(source.thumbnail, display.rect.width, display.rect.height), display.rect);
      }
      return frame;
    },

    // One window's own pixels, even where another window covers it.
    async captureWindow(window, rect, cancelled = () => false) {
      await requireCapture();
      const sources = await desktopCapturer.getSources({ types: ["window"], thumbnailSize: { width: window.width, height: window.height } });
      if (cancelled()) return null;
      const source = sources.find((item) => item.id === `window:${window.id}:0`);
      if (!source || source.thumbnail.isEmpty()) return null;
      const picture = pixels(source.thumbnail, window.width, window.height);
      const frame = { width: rect.width, height: rect.height, data: Buffer.alloc(rect.width * rect.height * 4) };
      paste(frame, rect, picture, { x: window.x, y: window.y });
      return frame;
    },

    pointer,

    windows,

    async activeWindowId() {
      const list = await windows();
      return list.find((window) => window.focused)?.id ?? 0;
    },

    async focusedWindow(id, active) {
      const list = await windows();
      if (!active()) return null;
      const focused = list.find((window) => window.focused);
      if (!focused) return null;
      return focused.id === id ? focused : { targetChanged: true };
    },

    // Asks macOS to bring the window forward: its app comes to the front and the window is
    // raised among the app's windows with the same title. The controller checks focus
    // before it sends any key.
    async requestActivation(id, active) {
      requireInput();
      let target = lastList.windows.find((window) => window.id === id);
      if (!target) target = (await windows()).find((window) => window.id === id);
      if (!target || !active()) return;
      const twins = [...lastList.windows].reverse()
        .filter((window) => window.pid === target.pid && !window.popup && window.title === target.title);
      await helper.call("raise", { pid: target.pid, title: target.title, index: Math.max(0, twins.findIndex((window) => window.id === id)) });
    },

    async move(x, y, active) {
      requireInput();
      if (active && !active()) return false;
      const desktop = current();
      const target = toPoint(desktop, x, y);
      const [button] = held.buttons;
      // With a button down, macOS apps only see a drag as drag events.
      await mouse(button ? MOUSE[button].dragged : MOUSE.moved, target.x, target.y, button ? MOUSE[button].button : 0);
      point = { x, y };
      return true;
    },

    button,

    async keys(combo, active, hold) {
      const keys = macCombo(combo, comboParts(combo).some((part) => [...part].length === 1 || part.toLowerCase() === "plus") ? await keyboardLayout() : "");
      return pressKeys(keys, active, hold);
    },

    // One key down or up on its own (computer-held.cjs). Only a key without Shift added.
    async press(name, down, active) {
      const parts = comboParts(name);
      if (parts.length !== 1) throw new KeyboardRefusal(`Hold one key at a time, not "${name}".`);
      requireInput();
      const heldName = parts[0].toLowerCase();
      if (!down) {
        // Release the original key even if the current layout can't type it.
        const key = held.keys.findLast(item => item.heldName === heldName);
        if (key) await keyEvent(key, false);
        return true;
      }
      const [key, ...extra] = macCombo(name, [...parts[0]].length === 1 ? await keyboardLayout() : "");
      if (!key || extra.length) throw new KeyboardRefusal(`The keyboard has no single key for "${name}".`);
      if (active && !active()) return false;
      await keyEvent({ ...key, heldName }, true);
      return true;
    },

    // Text goes out one character at a time, carried by the event itself, so any
    // keyboard layout types it as written. A line break presses Return; a tab, Tab.
    async type(text, signal, grantActive) {
      requireInput();
      const active = () => !signal?.aborted && (!grantActive || grantActive());
      const progress = { sent: 0, uncertain: false };
      try {
        for (const [character] of String(text).matchAll(/\r\n|./gsu)) {
          if (!active()) break;
          progress.uncertain = true;
          if (/^(\r\n|\r|\n)$/.test(character)) {
            await helper.call("key", { code: NAMED_CODES.return, down: true, flags: flags() });
            await helper.call("key", { code: NAMED_CODES.return, down: false, flags: flags() });
          } else if (character === "\t") {
            await helper.call("key", { code: NAMED_CODES.tab, down: true, flags: flags() });
            await helper.call("key", { code: NAMED_CODES.tab, down: false, flags: flags() });
          } else await helper.call("character", { text: character });
          progress.uncertain = false;
          progress.sent += character === "\r\n" ? 2 : 1;
        }
      } catch (cause) {
        throw Object.assign(new Error(cause.message, { cause }), progress);
      }
      return progress.sent;
    },

    // Lets go of anything Rem still holds, then asks the hardware state whether those keys are up.
    async allKeysUp() {
      for (const number of [...held.buttons]) await button(number, false);
      for (const key of [...held.keys].reverse()) await keyEvent(key, false);
      return Boolean(await helper.call("keysUp", { codes: Object.values(MODIFIER_KEYS).map(({ code }) => code) }));
    },

    // The pasteboard's change count: it changes whenever any app copies, like X11's owner.
    async clipboardOwner() {
      const count = await helper.call("pasteboard");
      return Number.isInteger(count) ? count : null;
    },

    close() {
      const buttons = [...held.buttons];
      const keys = [...held.keys].reverse();
      held.buttons.clear();
      held.keys = [];
      if (helper.running && (buttons.length || keys.length)) {
        const desktop = current();
        const at = point && toPoint(desktop, point.x, point.y);
        for (const button of buttons) if (at && MOUSE[button]) void helper.call("mouse", { type: MOUSE[button].up, ...at, button: MOUSE[button].button, flags: 0 }).catch(() => {});
        for (const key of keys) void helper.call("key", { code: key.code, down: false, flags: 0 }).catch(() => {});
        setTimeout(() => helper.close(), 200).unref?.();
        return;
      }
      helper.close();
    },
  };
}

// Installed apps for open_app, found by their bundles in the usual folders. A model can't
// give a path or arguments: Rem names an app and Raticode opens that bundle.
const APP_FOLDERS = ["/Applications", "/Applications/Utilities", "/System/Applications", "/System/Applications/Utilities"];

function bundleInfo(fileSystem, bundle) {
  try {
    const plist = fileSystem.readFileSync(path.join(bundle, "Contents", "Info.plist"), "utf8");
    const value = (key) => plist.match(new RegExp(`<key>${key}</key>\\s*<string>([^<]{1,200})</string>`))?.[1] ?? "";
    return { id: value("CFBundleIdentifier"), executable: value("CFBundleExecutable") };
  } catch {
    return { id: "", executable: "" };
  }
}

function macApps({ home = os.homedir(), fileSystem = fs, run = (command, args) => new Promise((resolve, reject) => {
  const child = spawn(command, args, { stdio: "ignore" });
  child.once("error", reject);
  child.once("exit", (code) => (code === 0 ? resolve() : reject(new Error("App launch failed."))));
}) } = {}) {
  const normal = (text) => String(text || "").trim().toLowerCase().replace(/\.app$/, "");

  function installed() {
    const found = [];
    for (const folder of [...APP_FOLDERS, path.join(home, "Applications")]) {
      let names;
      try { names = fileSystem.readdirSync(folder); } catch { continue; }
      for (const name of names) {
        if (!name.endsWith(".app")) continue;
        const file = path.join(folder, name);
        // Binary plists (most of Apple's own) give no ID; the bundle's name still names the app.
        const info = bundleInfo(fileSystem, file);
        const appName = name.slice(0, -4);
        found.push({ id: info.id || appName, name: appName, startupClass: info.id, file, exec: file, program: info.executable || appName });
      }
    }
    return found;
  }

  function find(query, exact = false) {
    const name = normal(query);
    if (!name || name.includes("/") || name.length > 160) return [];
    const matches = installed().filter((app) => [app.name, app.id].map(normal).some((key) => (exact ? key === name : key.includes(name))));
    const byId = matches.filter((app) => normal(app.id) === name);
    return exact && byId.length ? byId : matches.sort((a, b) => Number(normal(b.name) === name) - Number(normal(a.name) === name));
  }

  async function launch(app, active) {
    const [latest] = find(app.id, true);
    if (!latest || latest.file !== app.file || latest.name !== app.name) throw new Error("The installed application changed. Check the app list again.");
    if (!active()) return false;
    // -a opens the app itself, never a document or address.
    await run("/usr/bin/open", ["-a", latest.file]);
    return true;
  }

  const named = (text) => appsNamedIn(installed(), text);

  return { find, named, launch };
}

module.exports = { createMacDriver, macApps, macCombo, macHelper };
