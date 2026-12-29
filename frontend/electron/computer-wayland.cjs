// One KDE app, one RemoteDesktop session, one Computer grant. Never send
// Wayland coordinates to XTEST. The portal supplies monitor mappings, not
// window identity. KWin supplies focus, occlusion and the physical pointer.
const fs = require("node:fs");
const path = require("node:path");
const { spawn } = require("node:child_process");
const { createInterface } = require("node:readline");
const { setTimeout: wait } = require("node:timers/promises");
const { parseCombo, keysymFor } = require("./computer-x11.cjs");
const { fileChooserTitle } = require("./computer-kde.cjs");

function helper() {
  const code = fs.readFileSync(path.join(__dirname, "computer-wayland.py"), "utf8");
  const child = spawn("/usr/bin/python3", ["-I", "-c", code], { stdio: ["pipe", "pipe", "ignore"] });
  const pending = [];
  let closed = false;
  function close() {
    if (closed) return;
    closed = true;
    child.kill();
    for (const item of pending.splice(0)) {
      clearTimeout(item.timer);
      item.reject(new Error("KDE desktop access ended. Check Python 3, PyGObject and the desktop portal."));
    }
  }
  child.on("exit", close);
  child.on("error", close);
  child.stdin.on("error", close);
  createInterface({ input: child.stdout }).on("line", line => {
    if (closed) return;
    const item = pending.shift();
    if (!item) return close();
    clearTimeout(item.timer);
    try {
      const reply = JSON.parse(line);
      if (reply.failed) item.reject(new Error(item.op === "start" ? "KDE didn't grant desktop sharing."
        : item.op === "capture" ? "KDE capture failed. Check PipeWire and the GStreamer PipeWire plugin."
          : "KDE couldn't verify the window or confirm input."));
      else item.resolve(reply.result);
    } catch { item.reject(new Error("Invalid desktop reply.")); close(); }
  });
  function call(op, ...args) {
    if (closed) return Promise.reject(new Error("KDE desktop access ended."));
    return new Promise((resolve, reject) => {
      pending.push({ op, resolve, reject, timer: setTimeout(close, op === "start" ? 120000 : 8000) });
      child.stdin.write(JSON.stringify([op, args]) + "\n");
    });
  }
  return { call, close, get closed() { return closed; } };
}

// Linux evdev modifiers and navigation keys. The portal's keysym path
// is for text input. Keep modifiers held across the full shortcut.
const physical = new Map([
  [0xffe3, 29], [0xffe1, 42], [0xffe9, 56], [0xffeb, 125],
  [0xff0d, 28], [0xff09, 15], [0xff1b, 1], [0xff08, 14], [0xffff, 111],
  [0xff55, 104], [0xff56, 109], [0xff50, 102], [0xff57, 107],
  [0xff51, 105], [0xff52, 103], [0xff53, 106], [0xff54, 108],
]);

const changed = "KDE could no longer verify the selected window. Observe it again before sending input.";
const dialogOpened = "A dialog of this app took focus. If it is a Save or Open dialog, observe the desktop again and use "
  + "the dialog's waylandApp from desktopWindows to work in it. Any other dialog, such as screen sharing, is the user's to answer.";
const anotherWindow = "Another window of this app took focus, such as a new window it opened. Observe the desktop again: "
  + "desktopWindows lists that window with new=true and its own window handle. Pass the handle as window to use it.";
const contains = (rect, x, y) => x >= rect.x && y >= rect.y && x < rect.x + rect.width && y < rect.y + rect.height;
const overlap = (a, b) => a.x < b.x + b.width && b.x < a.x + a.width && a.y < b.y + b.height && b.y < a.y + a.height;
const valid = r => [r.x, r.y, r.width, r.height].every(Number.isFinite) && r.width > 0 && r.height > 0;
const sameRect = (a, b) => a.x === b.x && a.y === b.y && a.width === b.width && a.height === b.height;
// After Rem's own drag lets go, KWin can still be applying the last step of a move or
// resize: read the frame until two reads agree, this many times at most.
const SETTLE_READS = 10;
const SETTLE_MS = 40;
// While Rem holds a button the pointer moves in steps, each checked against the
// window as it is now. A step may end outside the window, by at most STEP_PX, only
// when the drag is visibly moving or resizing it. A drag that began on the edge
// (KWin's resize border) may try one step out; if the window doesn't change, the
// pointer comes back inside before the button can go up. Otherwise steps stay inside
// and are at most EDGE_PX long, so a drag of the app's own content never carries
// anything into another window.
const STEP_PX = 24;
const EDGE_PX = 8;
const outsideWindow = "A drag can leave the window only while it moves or resizes the window, "
  + "such as from its title bar or an edge. Rem kept the pointer inside the window.";
const offMonitor = "That point is outside the shared monitor.";
const near = (rect, x, y, margin) => x >= Math.floor(rect.x) - margin && y >= Math.floor(rect.y) - margin
  && x < Math.ceil(rect.x + rect.width) + margin && y < Math.ceil(rect.y + rect.height) + margin;
const onEdge = (rect, point) => near(rect, point.x, point.y, 0) && !near({
  x: rect.x + EDGE_PX, y: rect.y + EDGE_PX, width: rect.width - 2 * EDGE_PX, height: rect.height - 2 * EDGE_PX }, point.x, point.y, 0);
// KWin can place a window at a fractional logical position even at scale 1.
// Capture crops from the first whole desktop pixel inside the frame, so input,
// pointer reads and covers use that same whole-pixel origin. The portal puts
// the pointer exactly where it is told, and a fractional point never matches
// the whole-pixel cursor check before a press.
const pixelOrigin = rect => ({ x: Math.ceil(rect.x), y: Math.ceil(rect.y) });

// The target's own menus and panels, such as Firefox's downloads panel: popups
// of the same process whose parent chain reaches the target. An X11 app's menus,
// such as Steam's, have no parent in KWin, so for those the process alone decides:
// the target has focus, and a menu closes when its window loses it. The user sees
// all of them as part of the app, so they are neither masked nor treated as covers.
// Any other window above the target, including the app's other windows and
// dialogs, stays a cover.
function ownPopups(windows, target) {
  const byId = new Map(windows.map(w => [w.id, w]));
  const own = new Set();
  for (const w of windows) {
    if (w.unmanaged === true && !w.parent && w.pid === target.pid) own.add(w.id);
    let item = w;
    for (let depth = 0; item?.popup === true && item.pid === target.pid && depth < windows.length; depth++) {
      if (item.parent === target.id) {
        own.add(w.id);
        break;
      }
      item = byId.get(item.parent);
    }
  }
  return own;
}

// The window at the top of a transient chain: for a dialog, the app window it
// belongs to. Null for a loop, a missing parent or a chain that isn't a dialog's.
function chainTop(windows, window) {
  const byId = new Map(windows.map(w => [w.id, w]));
  let item = window;
  for (let depth = 0; item?.parent && depth < windows.length; depth++) item = byId.get(item.parent);
  return item && !item.parent && item !== window ? item : null;
}

function waylandDriver(target, { createHelper = helper, consent } = {}) {
  // Capture can block on a frame. Keep the takeover watcher independent.
  const portal = createHelper();
  const kwin = createHelper();
  let screen;
  let monitor;
  let monitors = [];
  // For a dialog, the app window it belongs to, fixed when access starts.
  let ownerId;
  let closed = false;
  let expected;
  let held;
  // The window's frame and the pointer when the button went down.
  let pressed;
  // RemoteDesktop has no QueryKeymap. Track only this session's presses,
  // including presses whose replies were lost. Never replay a key-down.
  const down = new Set();
  let pressing = false;
  let releasing;
  // While Rem holds a mouse button the window may move or resize under the drag,
  // such as from its title bar or an edge. Input keeps the frame it had when the
  // button went down, so the stroke lands on the desktop pixels Rem chose.
  async function snapshot({ anyFrame = false } = {}) {
    const { cursor, windows, info } = await kwin.call("snapshot", target.id);
    const index = windows.findIndex(w => w.id === target.id);
    const w = windows[index];
    // A dialog that belongs to the target, such as Firefox's Save Image dialog from
    // the desktop portal, took focus: say so, so Rem switches to it instead of giving up.
    if (w && !w.active && !target.dialog && windows.some(other => other.active && chainTop(windows, other)?.id === w.id)) {
      throw new Error(dialogOpened);
    }
    // A second window of the same app, such as one ctrl+n opened, took focus. Say so,
    // so Rem picks a window by its handle instead of taking the two for one.
    if (w && !w.active && !target.dialog && windows.some(other => other.active && other.id !== w.id && other.pid === w.pid
        && other.app === w.app && !other.popup && !other.parent)) {
      throw new Error(anotherWindow);
    }
    // A dialog stays a Save or Open dialog on every read, never a portal prompt.
    const kind = target.dialog ? info?.hasTransientParent === true && (info.type === 0 || info.type === 5)
      && fileChooserTitle(info.caption) && (!ownerId || chainTop(windows, w)?.id === ownerId)
      : info?.type === 0 && info.hasTransientParent === false;
    if (!w?.active || w.pid !== target.pid || w.app !== target.app || !valid(w.frame)
        || info?.uuid !== w.id || info.pid !== w.pid || info.resourceClass !== w.app
        || info.minimized !== false || info.localhost !== true || info.excludeFromCapture !== false
        || !kind) throw new Error(changed);
    const rect = w.frame;
    if (screen && !held && !anyFrame && !sameRect(screen, rect)) throw new Error(changed);
    const higher = windows.slice(index + 1);
    if (higher.some(item => !valid(item.frame))) throw new Error(changed);
    const own = ownPopups(windows, target);
    const above = higher.filter(item => !own.has(item.id)).map(item => item.frame);
    return { cursor, rect, above: above.filter(box => overlap(rect, box)), higher: above, title: info.caption };
  }
  function shared(rect) {
    return monitors.find(m => valid(m) && m.width * m.height <= 32 * 1024 * 1024
      && contains(m, rect.x, rect.y) && contains(m, rect.x + rect.width - 1, rect.y + rect.height - 1));
  }
  // Once Rem's drag lets go, use the window where it ended up: the same window,
  // still focused, now at its new place and size. Coordinates and the image
  // follow it, and the screen version changes so older close-ups expire.
  async function follow() {
    let last;
    for (let read = 0; read < SETTLE_READS && !closed; read++) {
      let rect;
      try { ({ rect } = await snapshot({ anyFrame: true })); } catch { return; }
      if (last && sameRect(last, rect)) break;
      last = rect;
      await wait(SETTLE_MS);
    }
    if (closed || !last || sameRect(last, screen)) return;
    screen = last;
    monitor = shared(last);
  }
  // The pointer must be where Rem left it (anything else is the user's hand) and no
  // other window may sit over that point. Returns the snapshot, or null when stopped.
  async function verify(active, point) {
    if (closed || !active()) return null;
    const seen = await snapshot();
    if (point && (Math.floor(seen.cursor.x) !== point.x || Math.floor(seen.cursor.y) !== point.y
        || seen.higher.some(rect => contains(rect, point.x, point.y)))) throw new Error(changed);
    return !closed && active() ? seen : null;
  }
  // Moves the held pointer to `to` in checked steps; see STEP_PX.
  async function dragTo(to, active) {
    while (expected.x !== to.x || expected.y !== to.y) {
      const seen = await verify(active, expected);
      if (!seen) return false;
      const managed = !sameRect(seen.rect, pressed.rect) || onEdge(pressed.rect, pressed.point);
      const limit = managed ? STEP_PX : EDGE_PX;
      // A destination inside the window as it is now needs no steps, as when drawing.
      const next = near(seen.rect, to.x, to.y, 0) ? to : {
        x: expected.x + Math.max(-limit, Math.min(limit, to.x - expected.x)),
        y: expected.y + Math.max(-limit, Math.min(limit, to.y - expected.y)),
      };
      if (!near(seen.rect, next.x, next.y, managed ? STEP_PX : 0)) throw stoppedInside();
      if (seen.higher.some(rect => contains(rect, next.x, next.y))) throw new Error(changed);
      const previous = expected;
      expected = next;
      await portal.call("PointerMotionAbsolute", monitor.node, next.x - monitor.x, next.y - monitor.y);
      await wait(12);
      // A step out from the edge must start a resize. If KWin leaves the window as it
      // was, the edge was the app's own content: bring the pointer back inside before
      // the button can go up, so nothing drops into another window.
      if (!near(seen.rect, next.x, next.y, 0) && sameRect(seen.rect, pressed.rect) && !await frameChanged()) {
        expected = previous;
        await portal.call("PointerMotionAbsolute", monitor.node, previous.x - monitor.x, previous.y - monitor.y);
        await wait(12);
        throw stoppedInside();
      }
    }
    return true;
  }
  // Whether KWin moved or resized the window since the press, given time to apply it.
  async function frameChanged() {
    for (let read = 0; read < SETTLE_READS && !closed; read++) {
      if (!sameRect((await snapshot()).rect, pressed.rect)) return true;
      await wait(SETTLE_MS);
    }
    return false;
  }
  // The drag stops with the pointer where the checked steps left it, in view pixels,
  // so Rem's own position isn't taken for the user's hand.
  function stoppedInside() {
    const origin = pixelOrigin(screen);
    return Object.assign(new Error(outsideWindow), { pointer: { x: expected.x - origin.x, y: expected.y - origin.y } });
  }
  async function releaseKeys() {
    let failure;
    for (const key of [...down].reverse()) {
      try {
        await portal.call(...key, 0);
        down.delete(key);
      } catch (error) {
        failure ||= error;
      }
    }
    if (failure) throw failure;
  }
  function release() {
    // A controller timeout may finish before the portal replies.
    releasing ??= releaseKeys().finally(() => { releasing = null; });
    return releasing;
  }
  // hold, when given, runs once every key is down; the releases follow when
  // it settles, fails or the session ends.
  async function press(symbols, active, hold) {
    if (down.size || pressing) throw new Error("KDE has not confirmed the previous key releases.");
    pressing = true;
    try {
      for (const symbol of symbols) {
        if (closed || !active()) return false;
        const key = physical.has(symbol) ? ["KeyboardKeycode", physical.get(symbol)] : ["KeyboardKeysym", symbol];
        down.add(key);
        await portal.call(...key, 1);
      }
      if (hold && !closed && active()) await hold();
      return true;
    } finally {
      try { await release(); }
      finally {
        pressing = false;
        if (closed) portal.close();
      }
    }
  }
  return {
    kind: "wayland",
    get closed() { return closed || portal.closed || kwin.closed; },
    target,
    // For a dialog, before any access: the app window it belongs to, with its process
    // and class, so the caller can refuse a dialog of an app Rem never uses.
    async owner() {
      const { windows } = await kwin.call("snapshot", target.id);
      const top = chainTop(windows, windows.find(w => w.id === target.id));
      ownerId = top?.id;
      return top ? { id: top.id, pid: top.pid, app: top.app } : null;
    },
    async start(activate, active) {
      const streams = consent
        ? await consent.start(portal, () => !closed && active())
        : (await portal.call("start")).streams;
      if (closed || !active()) return;
      await activate();
      // KDE restores focus asynchronously when the permission dialog closes.
      for (let attempt = 0; active(); attempt++) {
        try { screen = (await snapshot()).rect; break; }
        catch (error) {
          if (attempt >= 12) throw error;
          await wait(60);
        }
      }
      if (!active()) return;
      monitors = streams.map(([node, x, y, width, height]) => ({ node, x, y, width, height }));
      monitor = shared(screen);
      // Keyboard input needs verified focus but no monitor mapping.
      await wait(80);
    },
    // Observing again takes the window where it is now, after place_window or the user
    // moved or resized it. The screen version changes, so older close-ups expire.
    // Returns how far the window's whole-pixel origin moved, or null when it didn't.
    async reframe() {
      if (closed || held || !screen) return null;
      const before = pixelOrigin(screen);
      const previous = screen;
      await follow();
      if (screen === previous) return null;
      const after = pixelOrigin(screen);
      return { dx: after.x - before.x, dy: after.y - before.y };
    },
    get screenVersion() { return closed ? null : target.id + JSON.stringify(screen); },
    get origin() { return screen && { ...screen, ...pixelOrigin(screen) }; },
    // Where a straight drag may end, in view pixels: the whole shared monitor.
    get dragArea() {
      if (closed || !monitor || !screen) return null;
      const origin = pixelOrigin(screen);
      return { x: monitor.x - origin.x, y: monitor.y - origin.y, width: monitor.width, height: monitor.height };
    },
    async screen() {
      return { width: Math.floor(screen.width), height: Math.floor(screen.height) };
    },
    async pointer() {
      const { cursor } = await kwin.call("snapshot");
      const origin = pixelOrigin(screen);
      return { x: Math.floor(cursor.x) - origin.x, y: Math.floor(cursor.y) - origin.y };
    },
    async windows() {
      const { title, above } = await snapshot();
      const origin = pixelOrigin(screen);
      // Covers grow outward to whole pixels plus one, so a partly covered pixel counts as covered.
      return [{ ...target, ...await this.screen(), title, x: 0, y: 0, focused: true, native: true },
        ...above.map((box, i) => {
          const x = Math.floor(box.x) - origin.x;
          const y = Math.floor(box.y) - origin.y;
          return { ...box, x, y, width: Math.ceil(box.x + box.width) - origin.x - x + 1,
            height: Math.ceil(box.y + box.height) - origin.y - y + 1, id: "cover" + i, protected: true };
        })];
    },
    async capture(region) {
      if (!monitor) throw new Error("No shared monitor contains this entire window.");
      const rect = region || { ...await this.screen(), x: 0, y: 0 };
      const before = await snapshot();
      const pixels = Buffer.from(await portal.call("capture", monitor.node), "base64");
      const after = await snapshot();
      if (pixels.length !== monitor.width * monitor.height * 4
          || JSON.stringify(before.above) !== JSON.stringify(after.above)) throw new Error(changed);
      const data = Buffer.alloc(rect.width * rect.height * 4, 42);
      const origin = pixelOrigin(screen);
      const left = origin.x + rect.x;
      const top = origin.y + rect.y;
      for (let y = 0; y < rect.height; y++) {
        const start = ((top + y - monitor.y) * monitor.width + left - monitor.x) * 4;
        data.set(pixels.subarray(start, start + rect.width * 4), y * rect.width * 4);
        for (const box of after.above) {
          if (top + y < Math.floor(box.y) || top + y >= box.y + box.height) continue;
          const from = Math.max(0, Math.floor(box.x) - left);
          const to = Math.min(rect.width, Math.ceil(box.x + box.width) - left);
          if (to > from) data.fill(42, (y * rect.width + from) * 4, (y * rect.width + to) * 4);
        }
      }
      return { data, width: rect.width, height: rect.height };
    },
    async move(x, y, active) {
      if (!monitor) throw new Error("KDE did not provide an input mapping for this window.");
      const origin = pixelOrigin(screen);
      const to = { x: origin.x + x, y: origin.y + y };
      if (!contains(monitor, to.x, to.y)) throw new Error(offMonitor);
      if (held) return dragTo(to, active);
      if (!await verify(active)) return false;
      if (!near(screen, to.x, to.y, 0)) throw new Error(outsideWindow);
      expected = to;
      await portal.call("PointerMotionAbsolute", monitor.node, expected.x - monitor.x, expected.y - monitor.y);
      await wait(12);
      return true;
    },
    async button(number, down, active) {
      const seen = down ? await verify(active, expected) : null;
      if (down && !seen) return false;
      if (down && number < 4) pressed = { rect: seen.rect, point: expected };
      if (number >= 4) {
        if (down) await portal.call("PointerAxisDiscrete", number >= 6 ? 1 : 0, number % 2 ? 1 : -1);
      } else if (!closed) {
        const released = held && !down;
        held = down;
        await portal.call("PointerButton", [0, 272, 274, 273][number], Number(down));
        if (released) await follow();
      }
      return true;
    },
    async keys(combo, active, hold) {
      const symbols = parseCombo(combo);
      return await verify(active) && press(symbols, active, hold);
    },
    async allKeysUp() {
      if (pressing) return false;
      if (down.size && !closed) await release();
      return !down.size;
    },
    async type(text, signal, active) {
      let sent = 0;
      const allowed = () => !signal.aborted && active();
      try {
        for (const char of text) {
          if (!await verify(allowed) || !await press([keysymFor(char)], allowed)) break;
          sent++;
        }
      } catch (error) { throw Object.assign(error, { sent, uncertain: true }); }
      return sent;
    },
    close() {
      if (closed) return;
      closed = true;
      kwin.close();
      // Stop prevents any further presses. Give the matching releases a
      // chance to finish before killing the portal helper.
      if (pressing) return;
      if (down.size) void release().then(portal.close, portal.close);
      else portal.close();
    },
  };
}

module.exports = { waylandDriver };
