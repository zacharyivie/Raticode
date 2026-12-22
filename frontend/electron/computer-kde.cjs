// KWin's window search includes unfocused native and XWayland windows on all
// outputs. Only use its IDs. Never run a search result or treat its label as
// a window title, and never use logical desktop bounds for X11 input.
const crypto = require("node:crypto");
const fs = require("node:fs");
const path = require("node:path");
const { connect } = require("./dbus-session.cjs");

const TIMEOUT = 750;
// Bound the response size and the number of outstanding KWin calls separately.
const MAX_WINDOWS = 512;
const LOOKUP_BATCH = 32;
const WINDOW_ID = /^0_(\{[\da-f]{8}(?:-[\da-f]{4}){3}-[\da-f]{12}\})$/i;
const BUS = "org.freedesktop.DBus";
const KWIN = "org.kde.KWin";
// The titles apps give a Save or Open dialog, such as Firefox's "Save Image" or
// "File Upload", with an optional " — App" suffix. A portal's screen sharing,
// remote control, camera, app chooser ("Open With") or print dialog never
// matches, and neither does a title in another language.
const FILE_CHOOSER = /^(?:save(?: (?:image|link|page|video|audio|file))?(?: as)?|open(?: files?)?|file upload|enter name of file to save to)(?:…|\.\.\.)?(?: [—–-] [^\n]*)?$/i;

function fileChooserTitle(caption) {
  return typeof caption === "string" && FILE_CHOOSER.test(caption.trim());
}

async function firefoxOwner(call, pid) {
  const query = (member, name) => call(BUS, "/org/freedesktop/DBus", BUS, member, name);
  const services = (await query("ListNames")).filter(name => name.startsWith("org.mozilla.firefox."));
  if (services.length !== 1) return null;
  const owner = await query("GetNameOwner", services[0]);
  if (!/^:\d+\.\d+$/.test(owner)) return null;
  return await query("GetConnectionUnixProcessID", owner) === pid ? owner : null;
}

// Firefox's nsUnixRemoteServer reads little-endian argc and argument offsets,
// then a working directory and NUL-terminated arguments. Only the validated
// HTTPS destination varies. No process launch, profile path or shell.
function newTabPacket(url) {
  const args = ["firefox", "--new-tab", url.href];
  const header = Buffer.alloc(4 * (args.length + 1));
  header.writeUInt32LE(args.length);
  const parts = [header, Buffer.from("/\0")];
  let offset = header.length + 2;
  for (const [index, arg] of args.entries()) {
    header.writeUInt32LE(offset, 4 * (index + 1));
    const value = Buffer.from(arg + "\0");
    parts.push(value);
    offset += value.length;
  }
  return Buffer.concat(parts);
}

// A one-shot KWin script that moves and resizes one window to a part of its monitor's
// work area, the area maximized windows use (panels left out). Only a window ID that
// passed WINDOW_ID and four numbers between 0 and 1 go into it. A full area maximizes.
function placeScript(id, [left, top, width, height]) {
  const full = left === 0 && top === 0 && width === 1 && height === 1;
  return `(function () {
  const w = workspace.windowList().find(item => String(item.internalId) === ${JSON.stringify(id)});
  if (!w || !w.normalWindow || w.minimized || !w.moveable || !w.resizeable) return;
  if (w.fullScreen) w.fullScreen = false;
  try { if (w.tile) w.tile = null; } catch (error) { /* KWin without tiles */ }
  if (${full}) { w.setMaximize(true, true); return; }
  w.setMaximize(false, false);
  const area = workspace.clientArea(KWin.MaximizeArea, w);
  const x = Math.round(area.x + area.width * ${left});
  const y = Math.round(area.y + area.height * ${top});
  w.frameGeometry = { x, y, width: Math.round(area.x + area.width * ${left + width}) - x,
    height: Math.round(area.y + area.height * ${top + height}) - y };
})();
`;
}

function validArea(area) {
  return Array.isArray(area) && area.length === 4 && area.every(n => Number.isFinite(n) && n >= 0 && n <= 1)
    && area[2] > 0 && area[3] > 0 && area[0] + area[2] <= 1 && area[1] + area[3] <= 1;
}

function kdeDesktop(connectBus = connect, { runtimeDir = () => process.env.XDG_RUNTIME_DIR } = {}) {
  async function withBus(run) {
    const end = performance.now() + TIMEOUT;
    const bus = await connectBus({ timeoutMs: TIMEOUT });
    async function call(destination, path, iface, member, arg) {
      const timeoutMs = Math.ceil(end - performance.now());
      if (timeoutMs <= 0) throw new Error("Desktop window lookup timed out.");
      const [value] = await bus.call({
        destination, path, interface: iface, member, timeoutMs,
        signature: arg === undefined ? "" : "s", body: arg === undefined ? [] : [arg],
      });
      return value;
    }
    try { return await run(call, bus); }
    finally { bus.close(); }
  }

  async function desktopWindows() {
    return withBus(async call => {
      const matches = await call(KWIN, "/WindowsRunner", "org.kde.krunner1", "Match", "");
      // KWin can return the same window twice with different relevance scores.
      const ids = [...new Set(matches.map(([id]) => WINDOW_ID.exec(id)?.[1]).filter(Boolean))];
      async function lookup(id) {
        const w = await call(KWIN, "/KWin", KWIN, "getWindowInfo", id);
        if (w?.uuid !== id || !Number.isSafeInteger(w.pid) || w.pid <= 0
          || typeof w.caption !== "string" || typeof w.resourceClass !== "string" || !w.resourceClass
          || ![w.x, w.y, w.width, w.height].every(Number.isFinite)) return null;
        // A normal or dialog window that belongs to another one, including one the
        // desktop portal shows for an app. Menus and tooltips aren't.
        const transient = w.hasTransientParent === true && (w.type === 0 || w.type === 5);
        return {
          id, pid: w.pid, app: w.resourceClass, appInstance: w.resourceName, desktopFile: w.desktopFile,
          title: w.caption, minimized: w.minimized, popup: w.type !== 0 || w.hasTransientParent !== false,
          // Only a Save or Open dialog. The portal shows its screen sharing, remote
          // control and app choosers the same way, and those stay the user's.
          dialog: transient && fileChooserTitle(w.caption),
          prompt: transient && !fileChooserTitle(w.caption),
          hidden: w.excludeFromCapture !== false || w.localhost !== true || w.minimized !== false,
          desktopBounds: { x: w.x, y: w.y, width: w.width, height: w.height },
        };
      }
      const windows = [];
      const selected = ids.slice(0, MAX_WINDOWS);
      for (let index = 0; index < selected.length; index += LOOKUP_BATCH) {
        // A window can disappear between Match and getWindowInfo. Keep the
        // rest, but never use a partial list to establish uniqueness.
        const batch = selected.slice(index, index + LOOKUP_BATCH);
        const found = await Promise.all(batch.map(id => lookup(id).catch(() => null)));
        windows.push(...found.filter(Boolean));
      }
      return { windows, omitted: ids.length - windows.length, limit: ids.length > MAX_WINDOWS ? MAX_WINDOWS : null };
    }).catch(() => null);
  }

  return {
    desktopWindows,
    async activateDesktopWindow(id, active) {
      if (!WINDOW_ID.test("0_" + id)) throw new Error("Invalid KDE window.");
      await withBus(async (_, bus) => {
        if (active()) await bus.call({
          destination: KWIN, path: "/WindowsRunner", interface: "org.kde.krunner1",
          member: "Run", signature: "ss", body: ["0_" + id, ""], timeoutMs: TIMEOUT,
        });
      });
    },
    // Move and resize one window to a part of its monitor. KWin reads the script from a
    // private file in the user's runtime folder, runs it once and unloads it. Returns the
    // window's frame as KWin reports it afterwards, or null when it can't say.
    async placeDesktopWindow(id, area, active) {
      if (!WINDOW_ID.test("0_" + id)) throw new Error("Invalid KDE window.");
      if (!validArea(area)) throw new Error("Invalid window place.");
      const runtime = runtimeDir();
      if (!runtime || !path.isAbsolute(runtime)) throw new Error("No runtime folder for the KWin script.");
      const folder = fs.mkdtempSync(path.join(runtime, "raticode-place-"));
      try {
        const file = path.join(folder, "place.js");
        fs.writeFileSync(file, placeScript(id, area), { mode: 0o600, flag: "wx" });
        return await withBus(async (call, bus) => {
          if (!active()) return null;
          const name = "raticode-place-" + crypto.randomBytes(8).toString("hex");
          const scripting = { destination: KWIN, path: "/Scripting", interface: "org.kde.kwin.Scripting", timeoutMs: TIMEOUT };
          const [index] = await bus.call({ ...scripting, member: "loadScript", signature: "ss", body: [file, name] });
          if (!Number.isInteger(index) || index < 0) throw new Error("KWin scripting is unavailable.");
          try {
            await bus.call({ destination: KWIN, path: `/Scripting/Script${index}`, interface: "org.kde.kwin.Script",
              member: "run", signature: "", body: [], timeoutMs: TIMEOUT });
          } finally {
            await bus.call({ ...scripting, member: "unloadScript", signature: "s", body: [name] }).catch(() => null);
          }
          const w = await bus.call({ destination: KWIN, path: "/KWin", interface: KWIN, member: "getWindowInfo",
            signature: "s", body: [id], timeoutMs: TIMEOUT }).then(([info]) => info, () => null);
          return w?.uuid === id && [w.x, w.y, w.width, w.height].every(Number.isFinite)
            ? { x: w.x, y: w.y, width: w.width, height: w.height } : null;
        });
      } finally {
        fs.rmSync(folder, { recursive: true, force: true });
      }
    },
    firefoxOwner: pid => withBus(call => firefoxOwner(call, pid)).catch(() => null),
    async openFirefoxTab(pid, owner, url, beforeSend) {
      // Send only to the unique connection verified for this process. If it
      // exits, D-Bus cannot start another browser or follow a new name owner.
      return withBus(async (call, bus) => {
        if (await firefoxOwner(call, pid) !== owner || !await beforeSend()) return false;
        await bus.call({
          destination: owner, path: "/org/mozilla/firefox/Remote", interface: "org.mozilla.firefox",
          member: "OpenURL", signature: "ay", body: [newTabPacket(url)], timeoutMs: 3000,
        });
        return true;
      });
    },
  };
}

module.exports = { kdeDesktop, fileChooserTitle, placeScript };
