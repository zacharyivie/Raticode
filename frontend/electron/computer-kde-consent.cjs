// One desktop profile in one data folder. Only the Electron main process and
// the portal helper see the token. The Computer tool gets its own per-turn
// grant file, never this one, under the same credential mask.
const fs = require("node:fs");
const path = require("node:path");
const { createHash } = require("node:crypto");
const { writeFileAtomicSync } = require("./atomic-file.cjs");
const { connect } = require("./dbus-session.cjs");

const store = "org.freedesktop.impl.portal.PermissionStore";
const storageError = "Couldn’t update remembered KDE access. Check permissions on the data folder.";
// XDG Desktop Portal issues 22-character tokens, or UUIDs on older versions.
function validToken(value) {
  return typeof value === "string" && /^(?:[A-Za-z0-9_]{22}|[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})$/i.test(value);
}

function privateEntry(info) {
  return info.uid === process.getuid() && !(info.mode & 0o077);
}

function read(file) {
  try {
    const folder = fs.lstatSync(path.dirname(file));
    if (!folder.isDirectory() || !privateEntry(folder)) return null;
    const fd = fs.openSync(file, fs.constants.O_RDONLY | fs.constants.O_NOFOLLOW | fs.constants.O_NONBLOCK);
    try {
      const info = fs.fstatSync(fd);
      if (!info.isFile() || !privateEntry(info) || info.nlink !== 1 || info.size > 512) return null;
      const state = JSON.parse(fs.readFileSync(fd, "utf8"));
      if (state?.remember === true) {
        const revokeOnly = validToken(state.revokeOnly) ? state.revokeOnly : "";
        return { token: !revokeOnly && validToken(state.token) ? state.token : "", revokeOnly };
      }
    } finally { fs.closeSync(fd); }
  } catch { /* Missing, damaged or unsafe storage never opts anyone in. */ }
  return null;
}

function write(file, token, revokeOnly = "") {
  const folder = path.dirname(file);
  try {
    fs.mkdirSync(folder, { recursive: true, mode: 0o700 });
    const info = fs.lstatSync(folder);
    if (!info.isDirectory() || !privateEntry(info)) throw new Error(storageError);
    if (token === null) {
      fs.rmSync(file, { force: true });
      return;
    }
    writeFileAtomicSync(file, JSON.stringify({ remember: true, token, revokeOnly }), { syncDirectory: true });
  } catch { throw new Error(storageError); }
}

function createKdeConsent({ dataDir, userData, connectBus = connect }) {
  const profile = createHash("sha256").update(userData).digest("hex");
  const filename = () => path.join(dataDir(), "computer-grants", `kde-${profile}.key`);
  let pending = null;

  // Delete only the entry keyed by our one-use token. Never enumerate other
  // apps or edit KDE's separate pre-authorization table.
  async function revoke(token) {
    if (!token) return true;
    try {
      const bus = await connectBus({ timeoutMs: 2000 });
      try {
        await bus.call({ destination: store, path: "/org/freedesktop/impl/portal/PermissionStore",
          interface: store, member: "Delete", signature: "ss", body: ["remote-desktop", token], timeoutMs: 2000 });
        return true;
      } finally { bus.close(); }
    } catch (error) {
      return error?.dbusName === "org.freedesktop.portal.Error.NotFound";
    }
  }

  return {
    status() {
      const state = read(filename());
      return { enabled: state !== null, saved: Boolean(state?.token) };
    },
    async set(enabled) {
      if (typeof enabled !== "boolean") throw new Error("Choose on or off.");
      const file = filename();
      const state = read(file);
      if (enabled) {
        if (!state) write(file, "");
        return true;
      }
      const current = pending?.file === file ? pending : null;
      if (current) current.forgotten = true;
      write(file, null);
      return revoke(state?.token || state?.revokeOnly);
    },
    async start(portal, active) {
      if (!active()) throw new Error("KDE desktop access ended.");
      if (pending) throw new Error("KDE desktop sharing setup is already in progress.");
      const file = filename();
      const state = read(file);
      if (!state) return (await portal.call("start")).streams;

      // CreateSession can fail before SelectDevices spends the token. Move it
      // to deletion-only storage first, so even a crash can't cause a replay.
      const { token, revokeOnly } = state;
      if (token) write(file, "", token);
      pending = { file, forgotten: false };
      const ended = () => !active() || pending.forgotten || file !== filename();
      try {
        if (revokeOnly) {
          // A separate, fresh request after failed setup. Don't overwrite the
          // old entry with a new one until we can confirm the old one is gone.
          const removed = await revoke(revokeOnly);
          if (ended()) throw new Error("KDE desktop access ended.");
          if (!removed) return (await portal.call("start")).streams;
          write(file, "");
        }
        const { streams, restoreToken } = await portal.call("start", true, token);
        if (ended()) {
          if (pending.forgotten && validToken(restoreToken)) await revoke(restoreToken);
          throw new Error("KDE desktop access ended.");
        }
        if (validToken(restoreToken)) write(file, restoreToken);
        return streams;
      } finally { pending = null; }
    },
  };
}

module.exports = { createKdeConsent };
