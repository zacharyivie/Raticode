// RT Computer Use's X11 driver: it reads the screen and windows and sends real pointer
// and key input with XTEST, over Raticode's own X11 client (no native module, no
// xdotool). It works on X11 desktops and on Xvfb. Under Wayland it reaches only the
// apps that run through XWayland.
const { EVENT, MASK, X11Client } = require("./x11-client.cjs");
const { kdeDesktop } = require("./computer-kde.cjs");
const { readControls } = require("./computer-atspi.cjs");

const XTEST = { KeyPress: 2, KeyRelease: 3, ButtonPress: 4, ButtonRelease: 5, Motion: 6 };
const VIEWABLE = 2;
const WINDOW_ATOM = 33;
const ATOM_ATOM = 4;
// At most 21 outstanding requests per scan: four windows with five detail
// reads each, and the scan's one XRes request. Visibility comes first and the
// legacy title is a fallback.
const WINDOWS_PER_BATCH = 4;
// Single reads, such as window attributes, in flight at once while looking for popups.
const READS_PER_BATCH = 20;
// XRes's BadRequest: a server older than XRes 1.2 has no QueryClientIds.
const BAD_REQUEST = 1;
// How long Rem's own input may take to come back as raw input through KWin (a few ms
// measured on KWin 6.8), and how much of it the device watch keeps track of at most.
const ECHO_MS = 1000;
const MAX_ECHOES = 256;

// X keysyms for named keys. Letters, digits and punctuation use their own code.
const NAMED_KEYS = Object.freeze({
  enter: 0xff0d, return: 0xff0d, kp_enter: 0xff8d, tab: 0xff09, escape: 0xff1b, esc: 0xff1b, backspace: 0xff08,
  delete: 0xffff, del: 0xffff, insert: 0xff63, home: 0xff50, end: 0xff57, pageup: 0xff55, pagedown: 0xff56,
  pgup: 0xff55, pgdn: 0xff56,
  left: 0xff51, up: 0xff52, right: 0xff53, down: 0xff54, arrowleft: 0xff51, arrowup: 0xff52, arrowright: 0xff53,
  arrowdown: 0xff54, space: 0x20, plus: 0x2b, menu: 0xff67, printscreen: 0xff61,
  shift: 0xffe1, ctrl: 0xffe3, control: 0xffe3, alt: 0xffe9, super: 0xffeb, meta: 0xffeb, cmd: 0xffeb, win: 0xffeb,
  // F1 to F24 have consecutive keysyms.
  ...Object.fromEntries(Array.from({ length: 24 }, (_, index) => [`f${index + 1}`, 0xffbe + index])),
});
const SHIFT = NAMED_KEYS.shift;

// Only for a shortcut or character refused before its first press. A transport
// error can leave input unconfirmed and must still propagate as a driver error.
class KeyboardRefusal extends Error {
  constructor(message, sent = 0) {
    super(message);
    this.sent = sent;
  }
}

function keysymFor(character) {
  if (character === "\n" || character === "\r" || character === "\r\n") return NAMED_KEYS.return;
  if (character === "\t") return NAMED_KEYS.tab;
  const code = character.codePointAt(0);
  if (code >= 0x20 && code <= 0x7e) return code;
  if (code >= 0xa0 && code <= 0xff) return code;
  return 0x01000000 + code;
}

// "ctrl+shift+t" → its key names, trimmed, as written. A last "+" after another "+" (or
// alone) is the plus key, so "ctrl++" is ctrl+plus. RT Computer Use's refusal check reads
// combinations with this too, so it sees the keys the driver presses.
function comboParts(combo) {
  const text = String(combo || "").trim();
  const plus = /(^|\+)\s*\+$/.test(text);
  const parts = (plus ? text.slice(0, -1) : text).split("+").map((part) => part.trim()).filter(Boolean);
  return plus ? [...parts, "plus"] : parts;
}

// "ctrl+shift+t" → keysyms in press order. Unknown names fail before anything is sent.
function parseCombo(combo) {
  const parts = comboParts(combo);
  if (!parts.length || parts.length > 5) throw new KeyboardRefusal(`Name a key or a combination such as ctrl+a, not "${combo}".`);
  return parts.map((part) => {
    const named = NAMED_KEYS[part.toLowerCase()];
    if (named) return named;
    if ([...part].length === 1) return keysymFor(part.length === 1 ? part.toLowerCase() : part);
    throw new KeyboardRefusal(`Unknown key "${part}".`);
  });
}

function windowClass(buffer) {
  const [instance = "", name = ""] = buffer.toString("latin1").split("\0");
  return { instance, name };
}

function readActiveWindowId(connection) {
  return connection.cardinal(connection.root, "_NET_ACTIVE_WINDOW").catch(() => 0);
}

// The X server's pid for each window's client (XRes), as window → pid. A window it has
// none for keeps its own _NET_WM_PID. The XRes opcode is looked up once per connection,
// and a server without XRes, or without QueryClientIds, isn't asked again.
const xresMajors = new WeakMap();
function serverPids(connection, ids) {
  if (typeof connection.clientPids !== "function" || !ids.length) return Promise.resolve(new Map());
  if (!xresMajors.has(connection)) xresMajors.set(connection, connection.extension("X-Resource").catch(() => 0));
  return xresMajors.get(connection)
    .then((major) => (major ? connection.clientPids(major, ids) : new Map()))
    .catch((error) => {
      if (error?.code === BAD_REQUEST) xresMajors.set(connection, Promise.resolve(0));
      return new Map();
    });
}

async function readWindow(connection, id, { managed, active, activeWindow, notViewable = null, pids = null }) {
  try {
    const attributes = await connection.attributes(id);
    if (attributes.mapState !== VIEWABLE) return notViewable;
    const serverPidsRead = pids ?? serverPids(connection, [id]);
    // Drain every reply even if the window closes, so its pending reads
    // don't carry over into the next batch.
    const details = await Promise.allSettled([
      connection.geometry(id),
      connection.translate(id, connection.root),
      connection.property(id, "WM_CLASS", 64),
      connection.text(id, "_NET_WM_NAME"),
      connection.cardinal(id, "_NET_WM_PID"),
    ]);
    if (details.some((reply) => reply.status === "rejected")) return null;
    const [geometry, origin, classProperty, name, reportedPid] = details.map((reply) => reply.value);
    // The pid the server recorded for the window's client, which the window can't
    // change. Its own _NET_WM_PID only when the server has none.
    const pid = (await serverPidsRead).get(id) || reportedPid;
    const wmClass = windowClass(classProperty.value);
    const title = name || (await connection.property(id, "WM_NAME", 1024)).value.toString("latin1");
    if (!managed && !wmClass.instance && !title && !attributes.overrideRedirect) return null;
    return {
      id,
      app: wmClass.name || wmClass.instance,
      appInstance: wmClass.instance,
      title,
      pid,
      popup: attributes.overrideRedirect,
      focused: id === active,
      focusedByManager: managed && id === activeWindow,
      x: origin.x, y: origin.y, width: geometry.width, height: geometry.height,
    };
  } catch {
    // The window closed while it was being read.
    return null;
  }
}

// Whether a window says it is a dialog, as Save and Open dialogs do. Other dialogs say so
// too, and get the same rules for hidden files and folders.
async function isDialog(connection, id) {
  try {
    const [types, dialog] = await Promise.all([
      connection.atoms32(id, "_NET_WM_WINDOW_TYPE", ATOM_ATOM), connection.atom("_NET_WM_WINDOW_TYPE_DIALOG"),
    ]);
    return types.includes(dialog);
  } catch {
    return false; // It closed, or names no type.
  }
}

async function inBatches(items, read) {
  const results = [];
  for (let start = 0; start < items.length; start += READS_PER_BATCH) {
    results.push(...await Promise.all(items.slice(start, start + READS_PER_BATCH).map(read)));
  }
  return results;
}

// A window manager lists only the windows it manages. Menus, tooltips and other
// override-redirect windows stay outside that list, usually above everything. Add each
// visible one where X11 really stacks it, marked unmanaged: the root's children are
// bottom first, and a managed window stands at the place of its top-level frame. The
// window manager's own order is kept. When a managed window's place can't be found,
// such as a window mapped during the reads, throw rather than guess what is on top, or
// with guard put every popup on top: that caller only hides and refuses by it.
async function withPopups(connection, windows, focus, guard) {
  const { root } = connection;
  const { children } = await connection.queryTree(root);
  const listed = new Set(windows.map(({ id }) => id));
  const others = children.filter((id) => !listed.has(id));
  const attributes = await inBatches(others, (id) => connection.attributes(id).catch(() => null));
  const ids = others.filter((id, index) => attributes[index]?.overrideRedirect && attributes[index].mapState === VIEWABLE);
  if (!ids.length) return windows;
  const reading = { ...focus, managed: false, pids: serverPids(connection, ids) };
  const popups = (await inBatches(ids, (id) => readWindow(connection, id, reading)))
    .filter(Boolean).map((window) => ({ ...window, popup: true, unmanaged: true }));
  if (!popups.length) return windows;
  const place = new Map(children.map((id, index) => [id, index]));
  const places = await inBatches(windows, async ({ id }) => {
    let window = id;
    for (let depth = 0; depth < 16; depth += 1) {
      if (place.has(window)) return place.get(window);
      const tree = await connection.queryTree(window).catch(() => null);
      if (!tree?.parent || tree.parent === root) return -1;
      window = tree.parent;
    }
    return -1;
  });
  if (places.includes(-1) && guard) return [...windows, ...popups];
  if (places.includes(-1)) throw new Error("X11 couldn't tell which window is on top of a menu or tooltip.");
  // Each popup goes just above the highest listed window X11 stacks below it.
  const above = new Map();
  for (const popup of popups.sort((a, b) => place.get(a.id) - place.get(b.id))) {
    let slot = 0;
    places.forEach((at, index) => { if (at < place.get(popup.id)) slot = index + 1; });
    above.set(slot, [...(above.get(slot) ?? []), popup]);
  }
  const stack = [...(above.get(0) ?? [])];
  windows.forEach((window, index) => stack.push(window, ...(above.get(index + 1) ?? [])));
  return stack;
}

// kind is driverSupport()'s answer for this session: "x11", or "xwayland" on a Wayland
// desktop. display falls back to $DISPLAY in X11Client.
function createX11Driver({ display, kind = "x11", kde = false, client = null, connectBus, wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms)) } = {}) {
  let x11 = client;
  let connecting = null;
  let watchedDisplay = null;
  let screenChanges = 0;
  let xtest = 0;
  let keymap = null;
  let spare = 0;
  const redirecting = new Set();
  // What Rem holds down on the current connection: keycodes in press order and buttons.
  // close() releases them before the socket goes.
  const held = { keys: [], buttons: new Set() };
  // Rem's presses and moves still to show up as raw input, while a device watch runs. On
  // KDE Plasma, Xwayland hands XTEST input to KWin (through libei), and KWin sends it back
  // through the xwayland-* devices the user's own mouse and keyboard use, never the XTEST
  // ones. The watch tells it apart by what Rem sent: the same key, the same button, the
  // same distance or the same position, within ECHO_MS.
  let echoes = null;

  function expectEcho(type, detail, x, y) {
    if (!echoes) return;
    const kind = { [XTEST.KeyPress]: "key", [XTEST.ButtonPress]: "button", [XTEST.Motion]: "motion" }[type];
    if (!kind) return;
    if (echoes.length >= MAX_ECHOES) echoes.shift();
    echoes.push({ kind, detail, x, y, at: Date.now() });
  }

  // Finds and drops what Rem sent that this raw event shows. exact: the event came from
  // another device, so it must match what was sent; from an XTEST device any of the same
  // kind will do, so nothing is left over to hide the user's input later.
  function takeEcho(raw, { exact }) {
    if (!echoes) return false;
    const at = Date.now();
    while (echoes.length && at - echoes[0].at > ECHO_MS) echoes.shift();
    const index = echoes.findIndex((echo) => {
      if (echo.kind !== raw.kind) return false;
      if (raw.kind !== "motion") return echo.detail === raw.detail;
      // A move's position and a look's distance are told apart by their values: no hand
      // moves a mouse by hundreds of steps in one event.
      if (!exact) return true;
      return Math.abs(echo.x - raw.dx) <= 1 && Math.abs(echo.y - raw.dy) <= 1;
    });
    if (index === -1) return false;
    echoes.splice(index, 1);
    return true;
  }

  // A session's first look and its input watch start together: both wait for one connection.
  function connect() {
    if (connecting) return connecting;
    if (x11 && !x11.closed) return Promise.resolve(x11);
    const opening = open();
    connecting = opening;
    const settled = () => { if (connecting === opening) connecting = null; };
    opening.then(settled, settled);
    return opening;
  }

  async function open() {
    const connection = new X11Client({ display });
    x11 = connection;
    await connection.connect();
    xtest = await connection.extension("XTEST");
    if (!xtest) {
      connection.close();
      throw new Error("This X11 display has no XTEST extension, so Raticode can't send input to it.");
    }
    keymap = null;
    // The server let go of what the old connection held when it closed.
    held.keys = [];
    held.buttons.clear();
    return connection;
  }

  function keyDown(connection, keycode) {
    connection.fakeInput(xtest, XTEST.KeyPress, keycode);
    if (connection === x11) {
      held.keys.push(keycode);
      expectEcho(XTEST.KeyPress, keycode);
    }
  }

  function keyUp(connection, keycode) {
    connection.fakeInput(xtest, XTEST.KeyRelease, keycode);
    const index = held.keys.lastIndexOf(keycode);
    if (connection === x11 && index >= 0) held.keys.splice(index, 1);
  }

  async function loadKeymap() {
    if (keymap) return keymap;
    const connection = await connect();
    const first = connection.minKeycode;
    const count = connection.maxKeycode - first + 1;
    const { perKeycode, keysyms } = await connection.keyboardMapping(first, count);
    const codes = new Map();
    spare = 0;
    for (let index = 0; index < count; index += 1) {
      const row = keysyms.slice(index * perKeycode, index * perKeycode + perKeycode);
      const keycode = first + index;
      if (row.every((symbol) => symbol === 0)) { spare = keycode; continue; }
      row.slice(0, 2).forEach((symbol, level) => {
        if (symbol && !codes.has(symbol)) codes.set(symbol, { keycode, shift: level === 1 });
      });
    }
    keymap = { codes, perKeycode };
    return keymap;
  }

  async function fake(type, detail, active, x = 0, y = 0) {
    const connection = await connect();
    if (active && !active()) return false;
    connection.fakeInput(xtest, type, detail, x, y);
    expectEcho(type, detail, x, y);
    return true;
  }

  // The keycode (and Shift level) the layout has for a keysym, or null.
  async function lookup(symbol) {
    return (await loadKeymap()).codes.get(symbol) || null;
  }

  // A failed release mustn't strand the remaining modifiers. Even a
  // cancellation between Shift and its character needs an acknowledgement.
  // hold, when given, runs once every key is down and acknowledged; the
  // releases follow when it settles, fails or the grant ends. confirmFocus, when
  // given, checks focus before each press, after a modifier is down for later ones.
  async function pressKeys(connection, keys, active, hold, confirmFocus) {
    let pressed = 0;
    let failure;
    // XTEST has no reply. The server can reject a key event even when the
    // subsequent sync succeeds, and a focus check between presses can drain an
    // earlier rejection, so listen through the chord and its releases.
    const failed = ({ major, code }) => {
      if (major === xtest) failure ??= new Error(`X11 rejected keyboard input (error ${code}).`);
    };
    connection.on?.("x11-error", failed);
    try {
      try {
        for (const keycode of keys) {
          if (confirmFocus && !await confirmFocus(pressed > 0)) break;
          if (failure || (active && !active())) break;
          pressed++;
          keyDown(connection, keycode);
        }
        if (hold && pressed === keys.length) {
          await connection.sync();
          if (!failure && (!active || active())) await hold();
        }
      } catch (error) {
        failure ??= error;
      }
      for (let i = pressed - 1; i >= 0; i--) {
        try { keyUp(connection, keys[i]); }
        catch (error) { failure ??= error; }
      }
      if (pressed) await connection.sync();
    } finally { connection.off?.("x11-error", failed); }
    if (failure) throw failure;
    return pressed === keys.length;
  }

  async function tap(character, active, progress, confirmFocus) {
    const { codes, perKeycode } = await loadKeymap();
    if (!active()) return false;
    const symbol = keysymFor(character);
    const key = codes.get(symbol);
    if (!key && symbol === NAMED_KEYS.return) throw new KeyboardRefusal("The keyboard layout has no Return key.", progress.sent);
    const keycode = key?.keycode ?? spare;
    if (!keycode) throw new KeyboardRefusal("The keyboard layout has no free key to type this character with.", progress.sent);
    const shift = key?.shift && codes.get(SHIFT);
    const connection = x11;
    if (!key) connection.changeKeyboardMapping(keycode, [symbol, symbol], perKeycode);
    let failure;
    let confirmed;
    try {
      if (!key) {
        await connection.sync();
        await wait(30);
      }
      // Only the press and release can leave delivery uncertain. A failed
      // mapping reset mustn't erase an acknowledgement or the original error.
      progress.uncertain = true;
      confirmed = await pressKeys(connection, shift ? [shift.keycode, keycode] : [keycode], active, undefined, confirmFocus);
      progress.uncertain = false;
      if (confirmed) progress.sent += character === "\r\n" ? 2 : 1;
    } catch (error) {
      failure = error;
    }
    if (!key) {
      try {
        connection.changeKeyboardMapping(keycode, [], perKeycode);
        await connection.sync();
      } catch (error) { failure ??= error; }
    }
    if (failure) throw failure;
    return confirmed;
  }

  return {
    kind,
    dragInterval: 32,
    ...(kind === "xwayland" && kde ? kdeDesktop(connectBus) : {}),
    controls: (window) => readControls(window, connectBus),

    // Ask the window manager as an application. It can decline, so the
    // controller must see this window take focus before sending any keys.
    async requestActivation(id, active) {
      const connection = await connect();
      const atom = await connection.atom("_NET_ACTIVE_WINDOW");
      if (!active()) return;
      const clientMessage = 33 | (32 << 8); // ClientMessage, format 32
      const mask = MASK.SubstructureNotify | (1 << 20); // SubstructureRedirect
      connection.send(25, 0, X11Client.words(connection.root, mask, clientMessage, id, atom, 1, 0, 0, 0, 0));
    },

    // A root resize during the final QueryPointer arrives on this same
    // connection. The input guard can check it without another round trip.
    get screenVersion() {
      return x11 && !x11.closed && x11 === watchedDisplay
        ? `${screenChanges}:${x11.screenWidth}x${x11.screenHeight}` : null;
    },

    async screen() {
      const connection = await connect();
      if (watchedDisplay !== connection) {
        connection.selectInput?.(connection.root, MASK.StructureNotify);
        connection.on?.("event", ({ type, sent, data }) => {
          if (!sent && type === EVENT.ConfigureNotify && data.readUInt32LE(8) === connection.root) screenChanges++;
        });
        watchedDisplay = connection;
        screenChanges++;
      }
      // The X11 setup reply doesn't change when the user resizes the display.
      const { width, height } = await connection.geometry(connection.root);
      connection.screenWidth = width;
      connection.screenHeight = height;
      return { width, height };
    },

    // BGRA pixels in native screen coordinates, defaulting to the whole screen.
    async capture(region) {
      const connection = await connect();
      const { x = 0, y = 0, width = connection.screenWidth, height = connection.screenHeight } = region ?? {};
      return connection.image(connection.root, x, y, width, height);
    },

    // redirect: false only reads the window as it is, never redirecting it, as a wait
    // that checks an app's pixels every second does.
    async captureWindow(window, rect, cancelled = () => false, { redirect = true } = {}) {
      const connection = await connect();
      const read = () => connection.image(window.id, rect.x - window.x, rect.y - window.y, rect.width, rect.height);
      try { return await read(); }
      catch (error) {
        if (!redirect || kind !== "xwayland" || error?.code !== 8 || cancelled()) throw error;
        // A rootless X server can also return BadMatch for an unredirected
        // client. Composite's Automatic mode keeps the window visible and
        // grants this connection its own temporary backing store reference.
        const op = await connection.extension("Composite");
        if (!op || cancelled()) throw error;
        await connection.request(op, 0, X11Client.words(0, 4)); // QueryVersion
        if (cancelled() || redirecting.has(window.id)) return null;
        const body = X11Client.words(window.id, 0);
        connection.send(op, 1, body); // RedirectWindow, Automatic
        redirecting.add(window.id);
        try {
          await connection.sync();
          // A newly allocated surface can stay empty until the next
          // redraw, especially in a game or editor running in the background.
          for (const delay of [60, 180, 360]) {
            if (cancelled()) return null;
            await wait(delay);
            if (cancelled()) return null;
            const frame = await read();
            for (let i = 0; i < frame.data.length; i += 4) {
              if (frame.data[i] || frame.data[i + 1] || frame.data[i + 2]) return frame;
            }
          }
          return null;
        } finally {
          redirecting.delete(window.id);
          if (!connection.closed) connection.send(op, 3, body); // UnredirectWindow
        }
      }
    },

    async pointer() {
      return (await connect()).pointer();
    },

    // The controller has one active input batch. Watch the target and the
    // window stack on the same connection as its final QueryPointer, so an
    // intervening change can veto XTEST input without another window scan.
    // focusId: for a hover or scroll in a rectangular close-up, the window that had
    // keyboard focus, which can differ from the window under the pointer.
    // Without exact, a keyboard watch: only focus and the window's identity count.
    watchPointerTarget(id, exact, focusId) {
      const connection = watchedDisplay;
      const { root, atoms } = connection;
      // Select each window once so one subscription can't overwrite another.
      const ids = new Set([id, focusId].filter((window) => window != null && window !== root));
      const watch = {
        exact,
        changed: false,
        moved: null,
        sync: () => connection.sync(),
        stop() {
          connection.off("event", changed);
          connection.off("x11-error", failed);
          if (connection.closed) return;
          connection.selectInput(root, MASK.StructureNotify);
          for (const window of ids) connection.selectInput(window, 0);
        },
      };
      function changed({ type, data, sent }) {
        if (type === EVENT.MotionNotify || type === EVENT.LeaveNotify) {
          const x = data.readInt16LE(20);
          const y = data.readInt16LE(22);
          if (exact && !sent && (x !== exact.x || y !== exact.y)) watch.moved = { x, y };
        } else if (type === EVENT.PropertyNotify) {
          const atom = data.readUInt32LE(8);
          const names = data.readUInt32LE(4) === root
            ? ["_NET_ACTIVE_WINDOW", "_NET_CLIENT_LIST_STACKING"] : ["WM_CLASS", "_NET_WM_PID"];
          if (names.some((name) => atoms.get(name) === atom)) watch.changed = true;
        } else if ([EVENT.FocusOut, EVENT.DestroyNotify, EVENT.UnmapNotify, EVENT.MapNotify,
          EVENT.ReparentNotify, EVENT.ConfigureNotify].includes(type)) {
          watch.changed = true;
        }
      }
      // A desktop pixel has no window of its own. Keep watching the root
      // for pointer motion and windows appearing over that pixel.
      const pointer = exact ? MASK.PointerMotion | MASK.LeaveWindow : 0;
      const common = MASK.StructureNotify | MASK.PropertyChange | pointer;
      const subscriptions = new Set([connection.selectInput(root, common | (exact ? MASK.SubstructureNotify : 0))]);
      for (const window of ids) subscriptions.add(connection.selectInput(window, common | MASK.FocusChange));
      // SelectInput has no success reply. The scan drains any rejection.
      function failed({ sequence }) {
        if (subscriptions.has(sequence)) watch.changed = true;
      }
      connection.on("event", changed);
      connection.on("x11-error", failed);
      return watch;
    },

    async allKeysUp() {
      return (await connect()).allKeysUp();
    },

    // The window that owns the CLIPBOARD selection (what Ctrl+V pastes), or 0 for none.
    // It changes when any app copies, so the paste check can tell whether the
    // clipboard still holds what Rem copied.
    async clipboardOwner() {
      const connection = await connect();
      return connection.selectionOwner(await connection.atom("CLIPBOARD"));
    },

    // Whether a compositor runs (it owns _NET_WM_CM_S0). Without one, a transparent
    // window's empty part draws black, so Rem's drawings skip see-through fills.
    async compositing() {
      const connection = await connect();
      return await connection.selectionOwner(await connection.atom("_NET_WM_CM_S0")) !== 0;
    },

    async activeWindowId() {
      return x11 && !x11.closed ? readActiveWindowId(x11) : 0;
    },

    // Only a managed window from a full scan can take this shortcut. Check
    // focus on both sides of the read in case the user switches apps. A
    // missing property needs a full scan. A different ID or a non-viewable
    // target ends the wait even if the same window returns during that scan.
    async focusedWindow(id, active) {
      const connection = x11;
      if (!connection || connection.closed) return null;
      const before = await readActiveWindowId(connection);
      if (!before || !active()) return null;
      if (before !== id) return { targetChanged: true };
      const window = await readWindow(connection, id, {
        managed: true, active: id, activeWindow: id, notViewable: { targetChanged: true },
      });
      if (window?.targetChanged) return window;
      if (!active()) return null;
      const after = await readActiveWindowId(connection);
      if (!after) return null;
      return after === id ? window : { targetChanged: true };
    },

    // Only the active batch can wait. Its initial scan has already interned
    // these properties. The event is a hint, never proof of focus or a title.
    watchWindowChanges(titleWindow, wake) {
      const connection = x11;
      if (!connection?.selectInput || !connection.off || connection.closed) return;
      const { root, atoms } = connection;
      const changed = ({ type, sent, data }) => {
        if (sent || type !== EVENT.PropertyNotify) return;
        const window = data.readUInt32LE(4);
        const atom = data.readUInt32LE(8);
        if (window === root && atom === atoms.get("_NET_ACTIVE_WINDOW")) wake();
        if (window === titleWindow && (atom === atoms.get("_NET_WM_NAME") || atom === atoms.get("WM_NAME"))) wake();
      };
      const stop = () => {
        connection.off("event", changed);
        connection.off("closed", stop);
        if (connection.closed) return;
        try {
          connection.selectInput(root, MASK.StructureNotify);
          if (titleWindow) connection.selectInput(titleWindow, 0);
        } catch { /* The connection closed. */ }
      };
      try {
        // SelectInput replaces this client's mask. Keep resize detection enabled.
        connection.selectInput(root, MASK.StructureNotify | MASK.PropertyChange);
        if (titleWindow) connection.selectInput(titleWindow, MASK.PropertyChange);
        connection.on("event", changed);
        connection.once("closed", stop);
        return stop;
      } catch {
        stop(); // Polling still works without notifications.
      }
    },

    // Top-level windows, bottom first, with what Raticode needs to tell apps apart.
    // popups: also the visible menus and tooltips a window manager leaves out of its
    // list (withPopups), for close-up hover and scroll, or "guard" for the ones Rem may
    // not use. Without a window manager the root's children already include them.
    async windows({ popups = false } = {}) {
      const connection = await connect();
      const root = connection.root;
      const [stacking, activeWindow] = await Promise.all([
        connection.atoms32(root, "_NET_CLIENT_LIST_STACKING", WINDOW_ATOM),
        readActiveWindowId(connection),
      ]);
      if (stacking.includes(0) || stacking.includes(root) || new Set(stacking).size !== stacking.length) {
        throw new Error("X11 returned an invalid list of managed windows.");
      }
      const managed = stacking.length > 0;
      const ids = managed ? stacking : (await connection.queryTree(root)).children;
      let active = activeWindow;
      if (!active) {
        // No window manager: walk up from the keyboard focus to its top-level window.
        active = await connection.inputFocus().catch(() => 0);
        for (let depth = 0; active > 1 && depth < 16; depth += 1) {
          const tree = await connection.queryTree(active).catch(() => null);
          if (!tree || tree.parent === root || !tree.parent) break;
          active = tree.parent;
        }
      }
      // One XRes request for the whole scan, beside the first batch's reads.
      const focus = { managed, active, activeWindow, pids: serverPids(connection, ids) };
      const windows = [];
      for (let start = 0; start < ids.length; start += WINDOWS_PER_BATCH) {
        const batch = ids.slice(start, start + WINDOWS_PER_BATCH);
        const results = await Promise.all(batch.map((id) => readWindow(connection, id, focus)));
        windows.push(...results.filter(Boolean));
      }
      return popups && managed ? withPopups(connection, windows, focus, popups === "guard") : windows;
    },

    // Asked once for each key or text action, before it is sent; scans don't need it.
    async isDialog(id) {
      return isDialog(await connect(), id);
    },

    async move(x, y, active) {
      if (!await fake(XTEST.Motion, 0, active, x, y)) return false;
      await x11.sync();
      return true;
    },
    // Relative motion (XTEST Motion with detail 1): a game that reads raw mouse input
    // sees exactly dx and dy, where an absolute move would read as a jump from 0,0.
    async moveBy(dx, dy, active) {
      if (!await fake(XTEST.Motion, 1, active, dx, dy)) return false;
      await x11.sync();
      return true;
    },
    async button(button, down, active) {
      if (!await fake(down ? XTEST.ButtonPress : XTEST.ButtonRelease, button, down && active)) return false;
      if (down) held.buttons.add(button);
      else held.buttons.delete(button);
      await x11.sync();
      return true;
    },

    // Raw input from every device, as XInput 2.2 reports it on the root window even while
    // a game grabs the pointer or keyboard. Rem's own input comes from the two XTEST
    // devices, or on KDE Plasma back through KWin from the xwayland-* devices, recognised
    // by what Rem sent (expectEcho). onUser gets every other press and motion: the user's
    // mouse, touchpad or keyboard, wherever the pointer is and wherever a game warps it. A
    // device that reports positions (Xwayland's own pointer, a tablet) reports the distance
    // from its last position instead. own counts Rem's own input, so the caller can check
    // it is seen as Rem's; seenOwn(count, ms) settles to whether own passed count within ms.
    // Null when the display has no XInput 2.1 or no XTEST devices to tell apart.
    async watchInput(onUser) {
      const connection = await connect();
      const major = await connection.extension("XInputExtension");
      if (!major) return null;
      const version = await connection.xiQueryVersion(major);
      if (version.major < 2 || (version.major === 2 && version.minor < 1)) return null;
      const devices = await connection.xiDevices(major);
      const own = new Set(devices.filter(({ name }) => /^Virtual core XTEST (pointer|keyboard)$/.test(name)).map(({ id }) => id));
      if (own.size < 2 || connection.closed) return null;
      const known = new Set();
      const absolute = new Set();
      const learn = (list) => {
        for (const device of list) {
          known.add(device.id);
          if (device.absolute && !own.has(device.id)) absolute.add(device.id);
        }
      };
      learn(devices);
      // Xwayland adds its pointer devices once KWin's seat has a pointer, which can be after
      // the watch starts: look a new device up before judging its motion.
      let learning = null;
      const lookUp = () => {
        learning ??= connection.xiDevices(major).then(learn, () => {}).finally(() => { learning = null; });
      };
      const positions = new Map();
      const waiting = new Set();
      const sent = [];
      let stopped = false;
      const watch = {
        own: 0,
        get closed() { return connection.closed; },
        seenOwn(count, ms) {
          if (watch.own > count || connection.closed || stopped) return Promise.resolve(watch.own > count);
          return new Promise((resolve) => {
            const waiter = { count, resolve, timer: setTimeout(() => { waiting.delete(waiter); resolve(false); }, ms) };
            waiting.add(waiter);
          });
        },
        stop() {
          stopped = true;
          connection.off("event", listen);
          if (echoes === sent) echoes = null;
          for (const waiter of waiting) { clearTimeout(waiter.timer); waiter.resolve(false); }
          waiting.clear();
          if (!connection.closed) connection.xiSelectRaw(major, []);
        },
      };
      function seen() {
        watch.own += 1;
        for (const waiter of waiting) {
          if (watch.own <= waiter.count) continue;
          clearTimeout(waiter.timer);
          waiting.delete(waiter);
          waiter.resolve(true);
        }
      }
      function listen(event) {
        let raw = X11Client.rawEvent(event, major);
        if (!raw || (!raw.press && raw.kind !== "motion")) return;
        if (own.has(raw.source)) {
          takeEcho(raw, { exact: false });
          seen();
          return;
        }
        const motion = raw.kind === "motion";
        const unknown = !known.has(raw.source);
        if (unknown) lookUp();
        if (takeEcho(raw, { exact: true })) {
          if (motion) positions.set(raw.source, { x: raw.dx, y: raw.dy });
          seen();
          return;
        }
        if (motion) {
          const last = positions.get(raw.source);
          positions.set(raw.source, { x: raw.dx, y: raw.dy });
          // A device not looked up yet may report positions: only its next motion counts.
          if (unknown) return;
          if (absolute.has(raw.source)) raw = { ...raw, dx: last ? raw.dx - last.x : 0, dy: last ? raw.dy - last.y : 0 };
          // No distance: a device's first position, or Xwayland's empty motion beside a scroll.
          if (!raw.dx && !raw.dy) return;
        }
        onUser(raw);
      }
      echoes = sent;
      connection.on("event", listen);
      connection.xiSelectRaw(major, ["Motion", "ButtonPress", "KeyPress"]);
      return watch;
    },

    // A combination is pressed in order and released in reverse. A symbol on the
    // Shift level ("!", "+" on a US layout) gets Shift pressed just before it, unless
    // the combination names Shift itself. A key the layout lacks is refused before the
    // keymap changes: the spare keycode is only for typing. hold (optional) keeps every
    // key down until it settles, then the keys are released in reverse.
    async keys(combo, active, hold, confirmFocus) {
      const symbols = parseCombo(combo);
      const keys = [];
      for (const symbol of symbols) {
        const key = await lookup(symbol);
        if (!key) throw new KeyboardRefusal(`The keyboard layout has no key for "${combo}".`);
        if (key.shift && !symbols.includes(SHIFT)) {
          const shift = await lookup(SHIFT);
          if (!shift) throw new KeyboardRefusal(`The keyboard layout has no Shift key for "${combo}".`);
          if (!keys.includes(shift.keycode)) keys.push(shift.keycode);
        }
        keys.push(key.keycode);
      }
      return pressKeys(await connect(), keys, active, hold, confirmFocus);
    },

    // One key down or up on its own, for held controls (computer-held.cjs), which change
    // which keys are down without letting go of the others. Only a key on the layout's
    // first level: held controls never need Shift added for them. A press checks active
    // first; a release always goes out. close() lets go of whatever is still down.
    async press(name, down, active) {
      const symbols = parseCombo(name);
      if (symbols.length !== 1) throw new KeyboardRefusal(`Hold one key at a time, not "${name}".`);
      const key = await lookup(symbols[0]);
      if (!key || key.shift) throw new KeyboardRefusal(`The keyboard layout has no key for "${name}".`);
      const connection = await connect();
      if (down && active && !active()) return false;
      let failure;
      const failed = ({ major, code }) => {
        if (major === xtest) failure ??= new Error(`X11 rejected keyboard input (error ${code}).`);
      };
      connection.on?.("x11-error", failed);
      try {
        if (down) keyDown(connection, key.keycode);
        else keyUp(connection, key.keycode);
        await connection.sync();
      } finally { connection.off?.("x11-error", failed); }
      if (failure) throw failure;
      return true;
    },

    async type(text, signal, grantActive, confirmFocus) {
      const active = () => !signal?.aborted && (!grantActive || grantActive());
      const progress = { sent: 0, uncertain: false };
      try {
        // Keep CRLF together for one acknowledgement. Otherwise take one Unicode code point.
        for (const [character] of String(text).matchAll(/\r\n|./gsu)) {
          if (!active() || !await tap(character, active, progress, confirmFocus)) break;
        }
      } catch (cause) {
        if (cause instanceof KeyboardRefusal) throw cause;
        // A connection error may be shared by several pending X11 requests.
        throw Object.assign(new Error(cause.message, { cause }), progress);
      }
      return progress.sent;
    },

    // Quitting can't wait for a hold or a click to finish. Release whatever Rem still holds,
    // buttons first and keys last pressed first, and let those requests go out before
    // the socket closes. The X server also lets go when a client disconnects, but the
    // XTEST protocol doesn't promise it.
    close() {
      const connection = x11;
      x11 = null;
      connecting = null;
      if (!connection || connection.closed || (!held.keys.length && !held.buttons.size)) {
        connection?.close();
        return;
      }
      for (const button of held.buttons) {
        try { connection.fakeInput(xtest, XTEST.ButtonRelease, button); } catch { /* closing anyway */ }
      }
      for (const keycode of [...held.keys].reverse()) {
        try { connection.fakeInput(xtest, XTEST.KeyRelease, keycode); } catch { /* closing anyway */ }
      }
      held.keys = [];
      held.buttons.clear();
      connection.close({ flush: true });
    },
  };
}

module.exports = { KeyboardRefusal, NAMED_KEYS, comboParts, createX11Driver, keysymFor, parseCombo };
