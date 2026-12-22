// One observation, one short-lived connection to Linux's accessibility bus.
// Never ask for the app-wide cache, Text, Value or a description. Even Name
// can contain a field's contents, so only read it for known non-field roles.
const { connect, sessionBusPath } = require("./dbus-session.cjs");
const { warningReason } = require("./computer-intent.cjs");
const { untrustedText } = require("./page-content.js");

const ROOT = "/org/a11y/atspi/accessible/root";
const ACCESSIBLE = "org.a11y.atspi.Accessible";
const DEADLINE_MS = 500;
const MAX_NODES = 160;
const MAX_CONTROLS = 60;
const MAX_PATH_LENGTH = 512;

// AtspiRole and AtspiStateType from atspi-constants.h. Do not let an app's
// localized role names decide what to expose or how to describe it.
const WINDOWS = new Set([2, 16, 19, 23, 69]); // alert, dialog, file chooser, frame, window
const VIEWPORTS = new Set([49, 68]); // scroll pane, viewport
const VISUAL = new Set([3, 6, 18, 27, 80, 100, 107]); // animation, canvas, drawing area, image, chart, image map, video
const ROLES = {
  7: "check box", 8: "check menu item", 10: "column header", 29: "label",
  32: "list item", 33: "menu", 35: "menu item", 37: "tab", 43: "button",
  44: "radio button", 45: "radio menu item", 47: "row header", 54: "status bar",
  56: "table cell", 57: "column header", 58: "row header", 62: "toggle button",
  83: "heading", 88: "link", 91: "tree item", 116: "static text", 129: "menu button", 130: "switch",
};
const FIELDS = {
  11: "combo box", 12: "date editor", 51: "slider", 52: "spin button",
  61: "text", 76: "autocomplete", 77: "edit bar", 79: "entry",
};
const STATES = {
  3: "busy", 4: "checked", 5: "collapsed", 7: "editable", 8: "enabled", 10: "expanded",
  11: "focusable", 12: "focused", 20: "pressed", 23: "selected", 24: "sensitive",
  32: "indeterminate", 33: "required", 39: "default", 43: "read only",
};

// GetState packs state n into bit n % 32 of word n / 32.
function has(state, bit) {
  return Boolean(state[bit >> 5] & (1 << (bit % 32)));
}

function visible(state) {
  return Array.isArray(state) && state.length <= 2 && state.every(Number.isInteger)
    && has(state, 25) && has(state, 30) // showing and visible
    && !has(state, 6) && !has(state, 15) && !has(state, 27); // defunct, iconified, stale
}

function protectedControl(attributes) {
  if (!attributes || typeof attributes !== "object" || Array.isArray(attributes)) return true;
  return Object.entries(attributes).some(([key, value]) =>
    (/protected|password|sensitive-data/i.test(key) && !/^(false|0)$/i.test(value))
    || /password|passcode|protected/i.test(value));
}

function boundsOf(rect) {
  if (!Array.isArray(rect) || rect.length !== 4 || !rect.every(Number.isInteger)) return null;
  const [x, y, width, height] = rect;
  return width > 0 && height > 0 ? { x, y, width, height } : null;
}

function intersection(a, b) {
  const x = Math.max(a.x, b.x);
  const y = Math.max(a.y, b.y);
  const width = Math.min(a.x + a.width, b.x + b.width) - x;
  const height = Math.min(a.y + a.height, b.y + b.height) - y;
  return width > 0 && height > 0 ? { x, y, width, height } : null;
}

function labelText(name) {
  if (typeof name !== "string") return "";
  // The Unicode flag counts code points. Bound the input before sanitizing
  // and the label after trimming, without splitting a surrogate pair.
  const prefix = name.match(/^.{0,300}/su)[0];
  return untrustedText(prefix, "screen-content").trim().match(/^.{0,120}/su)[0];
}

async function applicationOwner(call, window) {
  const apps = await call("org.a11y.atspi.Registry", ROOT, ACCESSIBLE, "GetChildren");
  // Only ask the bus about unrelated applications. A name or window title
  // alone is not an identity, and a child may point into a different process.
  const owners = apps.slice(0, 64).filter(([name, path]) => /^:\d+\.\d+$/.test(name) && path === ROOT);
  const matching = await Promise.all(owners.map(async ([name]) => {
    const pid = await call("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
      "GetConnectionUnixProcessID", "s", [name]).catch(() => null);
    return pid === window.pid ? name : null;
  }));
  const candidates = matching.filter(Boolean);
  return candidates.length === 1 ? candidates[0] : null;
}

async function snapshot(call, window) {
  const owner = await applicationOwner(call, window);
  if (!owner) return null;
  const get = (path, member) => call(owner, path, ACCESSIBLE, member);
  const nameOf = (path) => call(owner, path, "org.freedesktop.DBus.Properties", "Get", "ss", [ACCESSIBLE, "Name"]);
  const bounds = async (path) => boundsOf(await call(owner, path, "org.a11y.atspi.Component", "GetExtents", "u", [0]));
  let incomplete = false;
  async function localChildren(path) {
    const children = await get(path, "GetChildren");
    if (children.length > MAX_NODES) incomplete = true;
    const paths = [];
    for (const [bus, child] of children.slice(0, MAX_NODES)) {
      if (bus !== owner) continue;
      if (typeof child !== "string" || child.length > MAX_PATH_LENGTH) incomplete = true;
      else paths.push(child);
    }
    return paths;
  }

  // Applications may own several identical windows. Require a unique active
  // top-level match and never follow a second window nested in its tree.
  const frames = await localChildren(ROOT);
  if (incomplete || frames.length > 24) return null;
  const matches = await Promise.all(frames.map(async (path) => {
    const state = await get(path, "GetState");
    if (!visible(state) || !has(state, 1) || !WINDOWS.has(await get(path, "GetRole"))) return null;
    const rect = await bounds(path);
    if (!rect || rect.x !== window.x || rect.y !== window.y || rect.width !== window.width || rect.height !== window.height) return null;
    if (protectedControl(await get(path, "GetAttributes"))) return null;
    return await nameOf(path) === window.title ? path : null;
  }));
  const focused = matches.filter(Boolean);
  if (focused.length !== 1) return null;

  const controls = [];
  const seen = new Set([ROOT, ...frames]);
  let visual = false;
  const queue = [];
  async function enqueue({ path: parent, clip }) {
    for (const path of await localChildren(parent)) {
      if (seen.has(path)) continue;
      if (queue.length >= MAX_NODES) {
        incomplete = true;
        break;
      }
      seen.add(path);
      queue.push({ path, clip });
    }
  }

  async function inspect({ path, clip }) {
    const [role, state] = await Promise.all([get(path, "GetRole"), get(path, "GetState")]);
    // Password text, terminals and nested windows are opaque, including descendants.
    if (!Number.isInteger(role) || role === 40 || role === 60 || WINDOWS.has(role) || !visible(state)) return null;
    if (protectedControl(await get(path, "GetAttributes"))) return null;
    const field = FIELDS[role] || (has(state, 7) ? "entry" : "");
    // SHOWING can remain set on scrolled-out descendants. A nested viewport
    // can only narrow the area inherited from the window and its ancestors.
    if (!field && VIEWPORTS.has(role)) {
      const viewport = await bounds(path);
      if (!viewport) {
        incomplete = true;
        return null;
      }
      const area = intersection(clip, viewport);
      return area ? { children: { path, clip: area } } : null;
    }
    if (!field && !ROLES[role] && !VISUAL.has(role)) return { children: { path, clip } };
    const rect = await bounds(path);
    const area = rect && intersection(clip, rect);
    // One visible row of a drawing needs pixels. An actionable control needs
    // its entire rectangle visible before we even ask for its name.
    if (VISUAL.has(role)) {
      if (!rect || area) visual = true;
      return null;
    }
    if (!area || area.width !== rect.width || area.height !== rect.height) {
      // A clipped item can contain a visible drawing. Check only for children
      // in place of reading its name. Never visit the discarded subtree.
      if (!field && (await get(path, "GetChildren")).length) incomplete = true;
      return null;
    }
    const name = field ? "" : await nameOf(path);
    const label = labelText(name);
    const warning = warningReason(name);
    const states = Object.entries(STATES).filter(([bit]) => has(state, bit)).map(([, value]) => value);
    if (!has(state, 8)) states.push("disabled");
    return { control: { role: field || ROLES[role], label, states, bounds: rect, ...(warning ? { warning } : {}) }, children: field ? null : { path, clip } };
  }

  await enqueue({ path: focused[0], clip: window });
  // Limit outstanding calls and total work, even for a cyclic or very wide tree.
  for (let i = 0; i < queue.length;) {
    const batch = queue.slice(i, i + Math.min(8, MAX_CONTROLS - controls.length));
    i += batch.length;
    const items = await Promise.all(batch.map(inspect));
    for (const item of items) {
      if (item?.control) controls.push(item.control);
    }
    const containers = items.map((item) => item?.children).filter(Boolean);
    // Unvisited siblings or descendants could include graphics. Don't spend
    // more calls looking for them after the snapshot budget is exhausted.
    if (controls.length === MAX_CONTROLS) {
      if (i < queue.length || containers.length) incomplete = true;
      break;
    }
    if (queue.length === MAX_NODES && containers.length) {
      incomplete = true;
    } else {
      await Promise.all(containers.map(enqueue));
    }
  }
  return { controls, visual, incomplete };
}

async function readControls(window, connectBus = connect) {
  const deadline = performance.now() + DEADLINE_MS;
  function remaining() {
    const ms = Math.ceil(deadline - performance.now());
    if (ms <= 0) throw new Error("Accessibility snapshot timed out.");
    return ms;
  }
  let session;
  let bus;
  try {
    session = await connectBus({ timeoutMs: remaining() });
    const [address] = await session.call({
      destination: "org.a11y.Bus", path: "/org/a11y/bus", interface: "org.a11y.Bus",
      member: "GetAddress", timeoutMs: remaining(),
    });
    const socketPath = address && sessionBusPath({ DBUS_SESSION_BUS_ADDRESS: address });
    if (!socketPath) return null;
    bus = await connectBus({ socketPath, timeoutMs: remaining() });
    const call = async (destination, path, iface, member, signature = "", body = []) => {
      const [value] = await bus.call({ destination, path, interface: iface, member, signature, body, timeoutMs: remaining() });
      return value;
    };
    return await snapshot(call, window);
  } catch {
    // Optional service, stale object or malformed reply. No app errors reach the model.
    return null;
  } finally {
    bus?.close();
    session?.close();
  }
}

module.exports = { readControls };
