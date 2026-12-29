// RT Computer Use's Windows driver. It has the X11 driver's shape (computer-x11.cjs), so
// the controller treats both alike, and works through a small helper program
// (computer-windows.cs) that Windows' own .NET Framework compiler builds on first use: no
// native module ships with Raticode. The helper uses physical pixels; this driver shifts
// them so the virtual desktop's top-left corner is 0,0, as on X11, and the overlay maps
// them back (windowsPixels).
const crypto = require("node:crypto");
const fs = require("node:fs");
const path = require("node:path");
const { spawn: spawnProcess, execFile } = require("node:child_process");
const { KeyboardRefusal, parseCombo } = require("./computer-x11.cjs");
const { writeFileAtomicSync } = require("./atomic-file.cjs");

const SOURCE = path.join(__dirname, "computer-windows.cs");
// csc.exe from .NET Framework 4, which every Windows 10 and 11 has.
const COMPILERS = ["Framework64", "Framework"].map((folder) => path.join("Microsoft.NET", folder, "v4.0.30319", "csc.exe"));
const COMPILE_MS = 60_000;
const CALL_MS = 8000;
// A frame is at most 64 million pixels (the helper's own cap), four bytes each.
const MAX_BYTES = 64 * 1024 * 1024 * 4;
const NOT_STARTED = "Raticode couldn't start its Windows input helper.";

// X11 keysyms (computer-x11.cjs's NAMED_KEYS) → Windows virtual-key codes. 0x10D is the
// helper's code for Return on the number pad.
const VIRTUAL_KEYS = new Map([
  [0xff0d, 0x0d], [0xff8d, 0x10d], [0xff09, 0x09], [0xff1b, 0x1b], [0xff08, 0x08], [0xffff, 0x2e], [0xff63, 0x2d],
  [0xff50, 0x24], [0xff57, 0x23], [0xff55, 0x21], [0xff56, 0x22], [0xff51, 0x25], [0xff52, 0x26], [0xff53, 0x27],
  [0xff54, 0x28], [0x20, 0x20], [0xff67, 0x5d], [0xff61, 0x2c], [0xffe1, 0x10], [0xffe3, 0x11], [0xffe9, 0x12],
  [0xffeb, 0x5b],
  ...Array.from({ length: 24 }, (_, index) => [0xffbe + index, 0x70 + index]),
]);
const VK_SHIFT = 0x10;
const VK_RETURN = 0x0d;
const VK_TAB = 0x09;

// The character an X11 keysym stands for (computer-x11.cjs's keysymFor, reversed).
function keysymCharacter(symbol) {
  if (symbol >= 0x01000000) return String.fromCodePoint(symbol - 0x01000000);
  if ((symbol >= 0x20 && symbol <= 0x7e) || (symbol >= 0xa0 && symbol <= 0xff)) return String.fromCharCode(symbol);
  return "";
}

// A program's name as the deny list reads it: the file name without ".exe".
function exeName(file) {
  return path.win32.basename(String(file || "")).replace(/\.exe$/i, "");
}

// The helper's window → the controller's window: positions from the desktop's top-left
// corner, the program as the app name and its window class as the instance.
function windowFrom(raw, offset, foreground) {
  const program = exeName(raw.exe);
  return {
    id: raw.id,
    app: program || raw.cls || "",
    appInstance: raw.cls || "",
    ...(raw.aumid ? { desktopFile: raw.aumid } : {}),
    title: String(raw.title || ""),
    pid: raw.pid,
    programs: program ? [program.toLowerCase()] : [],
    // Windows drops input from Raticode into a program running as administrator (UIPI).
    elevated: raw.elevated === true,
    popup: raw.popup === true,
    // Save and Open dialogs have Windows' dialog class. So do smaller dialogs, which get
    // the same rules for hidden files and folders.
    ...(raw.cls === "#32770" ? { dialog: true } : {}),
    focused: raw.id === foreground,
    focusedByManager: raw.id === foreground,
    x: raw.x - offset.x, y: raw.y - offset.y, width: raw.width, height: raw.height,
  };
}

// Builds the helper once per version of its source, in Raticode's own folder for RT
// Computer Use, and returns the program's path. A half-written file never gets the name.
async function buildHelper({
  folder, windir = process.env.SystemRoot || process.env.windir || "C:\\Windows", fileSystem = fs, run = execFile, source = SOURCE,
  writeAtomic = writeFileAtomicSync,
} = {}) {
  const code = fileSystem.readFileSync(source);
  const hash = crypto.createHash("sha256").update(code).digest("hex").slice(0, 16);
  const exe = path.join(folder, `rt-computer-use-${hash}.exe`);
  if (fileSystem.existsSync(exe)) return exe;
  const compiler = COMPILERS.map((file) => path.join(windir, file)).find((file) => fileSystem.existsSync(file));
  if (!compiler) throw new Error(`${NOT_STARTED} Windows' .NET Framework 4 compiler (csc.exe) is missing. Turn on .NET Framework 4.8 in Windows Features.`);
  fileSystem.mkdirSync(folder, { recursive: true });
  const file = path.join(folder, `rt-computer-use-${hash}.cs`);
  const partial = path.join(folder, `rt-computer-use-${hash}.${process.pid}.tmp.exe`);
  fileSystem.writeFileSync(file, code);
  await new Promise((resolve, reject) => {
    run(compiler, ["/nologo", "/target:exe", "/platform:anycpu", "/optimize+", `/out:${partial}`, file],
      { windowsHide: true, timeout: COMPILE_MS, maxBuffer: 1024 * 1024 }, (error, stdout) => {
        if (!error) return resolve();
        const detail = String(stdout || error.message).split(/\r?\n/).find((line) => /error/i.test(line)) || error.message;
        reject(new Error(`${NOT_STARTED} Building it failed: ${detail.trim().slice(0, 200)}`));
      });
  });
  writeAtomic(exe, fileSystem.readFileSync(partial), { mode: 0o700 });
  fileSystem.rmSync(partial, { force: true });
  return exe;
}

// One running helper: requests out, replies (some with pixels) and events back.
function startHelper(program, { spawn = spawnProcess, onEvent = () => {}, callMs = CALL_MS } = {}) {
  const child = spawn(program, [], { stdio: ["pipe", "pipe", "ignore"], windowsHide: true });
  const pending = new Map();
  let next = 1;
  let closed = false;
  let buffer = Buffer.alloc(0);
  let frame = null;
  function close(reason = "Raticode's Windows input helper stopped.") {
    if (closed) return;
    closed = true;
    frame = null;
    buffer = Buffer.alloc(0);
    try { child.kill(); } catch { /* already gone */ }
    for (const item of pending.values()) {
      clearTimeout(item.timer);
      item.reject(new Error(reason));
    }
    pending.clear();
  }
  function settle(reply, data) {
    const item = pending.get(reply.id);
    if (!item) return;
    pending.delete(reply.id);
    clearTimeout(item.timer);
    if (reply.ok) item.resolve(data ? { ...reply, data } : reply);
    else item.reject(new Error(String(reply.error || "Windows refused the request.").slice(0, 300)));
  }
  function read(chunk) {
    if (closed) return;
    buffer = buffer.length ? Buffer.concat([buffer, chunk]) : chunk;
    while (buffer.length) {
      if (frame) {
        // A desktop frame can span hundreds of pipe reads. Copy each byte once
        // into its final position and leave any following reply in the buffer.
        const copied = buffer.copy(frame.data, frame.offset);
        frame.offset += copied;
        buffer = buffer.subarray(copied);
        if (frame.offset < frame.data.length) return;
        const { reply, data } = frame;
        frame = null;
        settle(reply, data);
        continue;
      }
      const end = buffer.indexOf(10);
      if (end < 0) {
        if (buffer.length > 1024 * 1024) close("Raticode's Windows input helper sent an invalid reply.");
        return;
      }
      let message;
      try { message = JSON.parse(buffer.subarray(0, end).toString("utf8")); }
      catch { return close("Raticode's Windows input helper sent an invalid reply."); }
      buffer = buffer.subarray(end + 1);
      if (message.event) { onEvent(message); continue; }
      if (Number.isInteger(message.bytes) && message.bytes > 0) {
        if (message.bytes > MAX_BYTES) return close("Raticode's Windows input helper sent an invalid reply.");
        frame = { reply: message, data: Buffer.allocUnsafe(message.bytes), offset: 0 };
        continue;
      }
      settle(message);
    }
  }
  child.stdout.on("data", read);
  child.on("exit", () => close());
  child.on("error", (error) => close(`${NOT_STARTED} ${error.message}`));
  child.stdin.on("error", () => close());
  return {
    get closed() { return closed; },
    call(op, ...args) {
      if (closed) return Promise.reject(new Error("Raticode's Windows input helper stopped."));
      const id = String(next++);
      return new Promise((resolve, reject) => {
        const timer = setTimeout(() => {
          pending.delete(id);
          reject(new Error("Windows didn't answer in time."));
        }, callMs);
        pending.set(id, { resolve, reject, timer });
        child.stdin.write(`${[id, op, ...args.map((arg) => String(arg))].join("\t")}\n`);
      });
    },
    close({ release = false } = {}) {
      if (closed) return;
      if (!release) return close();
      // Let go of what Rem holds before the helper goes.
      try { child.stdin.end(`0\trelease\n`); } catch { close(); }
      setTimeout(() => close(), 1000).unref?.();
    },
  };
}

// open: () → a running helper (startHelper's shape). The default builds and starts the
// real one; tests pass their own.
function createWindowsDriver({ open, folder } = {}) {
  let helper = null;
  let starting = null;
  let closed = false;
  let offset = { x: 0, y: 0 };
  let screenKey = "";
  let screenChanges = 0;
  const watches = new Set();
  const heldKeys = new Map();
  const opener = open || (async () => startHelper(await buildHelper({ folder }), { onEvent: event }));

  function event(message) {
    if (message.event === "display") screenChanges++;
    else if (message.event === "input") for (const watch of watches) watch.input(message);
  }

  async function connect() {
    if (closed) throw new Error("Raticode's Windows input helper stopped.");
    if (helper && !helper.closed) return helper;
    starting ??= Promise.resolve().then(() => opener(event)).then(async (started) => {
      try {
        if (!closed) await started.call("hello");
        if (closed) throw new Error("Raticode's Windows input helper stopped.");
      } catch (error) {
        started.close();
        throw error;
      }
      helper = started;
      screenChanges++;
      return started;
    }).finally(() => { starting = null; });
    return starting;
  }

  async function call(op, ...args) {
    return (await connect()).call(op, ...args);
  }

  // A key name or character → its virtual key and whether it needs Shift. Unknown keys
  // and characters this keyboard layout can't type without AltGr fail before anything is sent.
  async function virtualKey(symbol, combo) {
    if (VIRTUAL_KEYS.has(symbol)) return { vk: VIRTUAL_KEYS.get(symbol), shift: false };
    const character = keysymCharacter(symbol);
    if ([...character].length !== 1 || character.length !== 1) throw new KeyboardRefusal(`The keyboard layout has no key for "${combo}".`);
    const key = await call("layoutKey", character.charCodeAt(0));
    if (!key.vk || key.other) throw new KeyboardRefusal(`The keyboard layout has no key for "${combo}".`);
    return { vk: key.vk, shift: key.shift === true };
  }

  async function pressKeys(keys, active, hold) {
    let pressed = 0;
    let failure;
    try {
      for (const vk of keys) {
        if (active && !active()) break;
        pressed++;
        const reply = await call("key", vk, 1);
        if (!reply.sent) throw new Error("Windows refused keyboard input.");
      }
      if (hold && pressed === keys.length && (!active || active())) await hold();
    } catch (error) {
      failure = error;
    }
    for (let i = pressed - 1; i >= 0; i--) {
      try { await call("key", keys[i], 0); } catch (error) { failure ??= error; }
    }
    if (failure) throw failure;
    return pressed === keys.length;
  }

  async function sendCharacter(character) {
    if (character === "\n" || character === "\r" || character === "\r\n" || character === "\t") {
      const vk = character === "\t" ? VK_TAB : VK_RETURN;
      const down = await call("key", vk, 1);
      const up = await call("key", vk, 0);
      return down.sent && up.sent;
    }
    const hex = [...character].join("").split("").map((unit) => unit.charCodeAt(0).toString(16).padStart(4, "0")).join("");
    return (await call("unicode", hex)).sent;
  }

  return {
    kind: "windows",
    dragInterval: 32,
    // Where 0,0 is in Windows' physical screen coordinates (the virtual desktop's corner).
    get offset() { return offset; },

    get screenVersion() {
      return helper && !helper.closed ? `${screenChanges}:${screenKey}` : null;
    },

    async screen() {
      const reply = await call("screen");
      const key = `${reply.x},${reply.y},${reply.width}x${reply.height}`;
      if (key !== screenKey) {
        if (screenKey) screenChanges++;
        screenKey = key;
      }
      offset = { x: reply.x, y: reply.y };
      return { width: reply.width, height: reply.height };
    },

    // BGRA pixels, defaulting to the whole virtual desktop.
    async capture(region) {
      if (!screenKey) await this.screen();
      const [width, height] = screenKey.split(",")[2].split("x").map(Number);
      const { x = 0, y = 0, width: w = width, height: h = height } = region ?? {};
      const reply = await call("capture", x + offset.x, y + offset.y, w, h);
      return { width: reply.width, height: reply.height, data: reply.data };
    },

    // One window's own pixels for rect (desktop coordinates), even where it is covered.
    async captureWindow(window, rect, cancelled = () => false) {
      if (cancelled()) return null;
      const reply = await call("printwindow", window.id, rect.x + offset.x, rect.y + offset.y, rect.width, rect.height);
      return cancelled() ? null : { width: reply.width, height: reply.height, data: reply.data };
    },

    async pointer() {
      const reply = await call("pointer");
      return { x: reply.x - offset.x, y: reply.y - offset.y };
    },

    // Top-level windows, bottom first, as on X11.
    async windows() {
      const reply = await call("windows");
      return reply.windows.map((raw) => windowFrom(raw, offset, reply.foreground)).reverse();
    },

    async activeWindowId() {
      if (!helper || helper.closed) return 0;
      return (await helper.call("foreground")).foreground || 0;
    },

    // The focused window read on its own, checking focus on both sides of the read.
    async focusedWindow(id, active) {
      if (!helper || helper.closed) return null;
      const before = (await helper.call("foreground")).foreground;
      if (!before || !active()) return null;
      if (before !== id) return { targetChanged: true };
      const reply = await helper.call("window", id);
      if (!reply.window) return { targetChanged: true };
      if (!active()) return null;
      const after = (await helper.call("foreground")).foreground;
      if (!after) return null;
      return after === id ? windowFrom(reply.window, offset, after) : { targetChanged: true };
    },

    // Windows can refuse; the controller waits to see the window take focus.
    async requestActivation(id, active) {
      await connect();
      if (!active()) return;
      await call("activate", id);
    },

    // Changes whenever anything copies, so the paste check can tell whether the clipboard
    // still holds what Rem copied.
    async clipboardOwner() {
      return (await call("clipboard")).sequence;
    },

    // Windows always composites (DWM).
    async compositing() { return true; },

    async move(x, y, active) {
      await connect();
      if (active && !active()) return false;
      return (await call("move", x + offset.x, y + offset.y)).sent;
    },
    // Relative motion: a game reading raw mouse input sees exactly dx and dy.
    async moveBy(dx, dy, active) {
      await connect();
      if (active && !active()) return false;
      return (await call("moveBy", dx, dy)).sent;
    },
    async button(button, down, active) {
      await connect();
      if (down && active && !active()) return false;
      if (!(await call("button", button, down ? 1 : 0)).sent) throw new Error("Windows refused mouse input.");
      return true;
    },

    // The user's own input while Rem holds keys or looks around, from Windows' raw input:
    // what came from a device is the user's, what SendInput made (no device) is Rem's.
    // Only a key going down is reported, never which key. Null when the helper has no
    // raw input.
    async watchInput(onUser) {
      const started = await connect();
      const waiting = new Set();
      const positions = new Map();
      const watch = {
        own: 0,
        get closed() { return started.closed; },
        seenOwn(count, ms) {
          if (watch.own > count || started.closed) return Promise.resolve(watch.own > count);
          return new Promise((resolve) => {
            const waiter = { count, resolve, timer: setTimeout(() => { waiting.delete(waiter); resolve(false); }, ms) };
            waiting.add(waiter);
          });
        },
        input(message) {
          if (message.source === "own") {
            watch.own += 1;
            for (const waiter of waiting) {
              if (watch.own <= waiter.count) continue;
              clearTimeout(waiter.timer);
              waiting.delete(waiter);
              waiter.resolve(true);
            }
            return;
          }
          if (message.kind === "motion") {
            let { dx, dy } = message;
            if (message.absolute) {
              const last = positions.get("absolute");
              positions.set("absolute", { x: dx, y: dy });
              if (!last) return;
              dx -= last.x;
              dy -= last.y;
            }
            if (!dx && !dy) return;
            onUser({ kind: "motion", dx, dy });
          } else if (message.kind === "button" || message.kind === "key") onUser({ kind: message.kind, press: true });
        },
        stop() {
          if (!watches.delete(watch)) return;
          for (const waiter of waiting) { clearTimeout(waiter.timer); waiter.resolve(false); }
          waiting.clear();
          if (!watches.size && !started.closed) started.call("watch", 0).catch(() => {});
        },
      };
      watches.add(watch);
      try {
        if ((await started.call("watch", 1)).ok) return watch;
      } catch (error) {
        watch.stop();
        throw error;
      }
      watch.stop();
      return null;
    },

    async allKeysUp() {
      return (await call("keysUp")).up === true;
    },

    // A combination is pressed in order and released in reverse. A character on the Shift
    // level gets Shift pressed just before it, unless the combination names Shift itself.
    async keys(combo, active, hold) {
      const symbols = parseCombo(combo);
      const keys = [];
      for (const symbol of symbols) {
        const key = await virtualKey(symbol, combo);
        // Ctrl with a letter of another alphabet is the shortcut of the Latin key it shares:
        // Russian ctrl+м pastes. The checks read the letter, so only the Latin name works.
        if (symbols.length > 1 && key.vk >= 0x41 && key.vk <= 0x5a && !/^[a-z]$/i.test(keysymCharacter(symbol))) {
          throw new KeyboardRefusal(`Name the Latin letter on that key instead of "${combo}".`);
        }
        if (key.shift && !keys.includes(VK_SHIFT) && !symbols.includes(0xffe1)) keys.push(VK_SHIFT);
        keys.push(key.vk);
      }
      return pressKeys(keys, active, hold);
    },

    // One key down or up on its own, for held controls. A press checks active first; a
    // release always goes out.
    async press(name, down, active) {
      const symbols = parseCombo(name);
      if (symbols.length !== 1) throw new KeyboardRefusal(`Hold one key at a time, not "${name}".`);
      const symbol = symbols[0];
      // A layout switch can move the letter, but the old key is still down.
      const key = down ? await virtualKey(symbol, name) : heldKeys.get(symbol);
      if (!key) return true;
      if (key.shift) throw new KeyboardRefusal(`The keyboard layout has no key for "${name}".`);
      await connect();
      if (down && active && !active()) return false;
      if (!(await call("key", key.vk, down ? 1 : 0)).sent) throw new Error("Windows refused keyboard input.");
      if (down) heldKeys.set(symbol, key);
      else heldKeys.delete(symbol);
      return true;
    },

    // Text as Unicode input, one character at a time, so the keyboard layout doesn't matter.
    async type(text, signal, grantActive) {
      const active = () => !signal?.aborted && (!grantActive || grantActive());
      const progress = { sent: 0, uncertain: false };
      try {
        for (const [character] of String(text).matchAll(/\r\n|./gsu)) {
          if (!active()) break;
          progress.uncertain = true;
          const sent = await sendCharacter(character);
          progress.uncertain = false;
          if (!sent) throw new Error("Windows refused keyboard input.");
          progress.sent += character === "\r\n" ? 2 : 1;
        }
      } catch (cause) {
        if (cause instanceof KeyboardRefusal) throw cause;
        throw Object.assign(new Error(cause.message, { cause }), progress);
      }
      return progress.sent;
    },

    // Quitting can't wait for a hold or a click to finish: the helper releases what Rem
    // still holds before it exits.
    close() {
      closed = true;
      for (const watch of [...watches]) watch.stop();
      const current = helper;
      helper = null;
      current?.close({ release: true });
    },
  };
}

// Physical pixels from the desktop's top-left corner → Electron's DIPs, for the overlay.
// Each monitor can have its own scale on Windows, which screen.screenToDipPoint knows.
function windowsPixels(screen, driver) {
  const dip = (point) => {
    const { x, y } = driver.offset;
    return screen.screenToDipPoint({ x: point.x + x, y: point.y + y });
  };
  return {
    toDip: dip,
    scaleAt(point) {
      const at = dip(point);
      return (screen.getDisplayNearestPoint({ x: Math.floor(at.x), y: Math.floor(at.y) }) ?? screen.getPrimaryDisplay()).scaleFactor || 1;
    },
  };
}

module.exports = { VIRTUAL_KEYS, buildHelper, createWindowsDriver, exeName, startHelper, windowFrom, windowsPixels };
