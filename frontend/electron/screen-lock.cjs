"use strict";
const { execFile } = require("node:child_process");

const ASK_MS = 2000;

// Whether this computer's screen is locked, so live voice started from the phone can say so.
// Linux desktops report it to logind (LockedHint: GNOME, KDE and others); macOS and Windows
// tell Electron. False when nothing says.
async function screenLocked({ platform = process.platform, env = process.env, powerMonitor, run = execFile } = {}) {
  if (platform !== "linux") return powerMonitor?.getSystemIdleState?.(60) === "locked";
  return new Promise(resolve => {
    run("loginctl", ["show-session", env.XDG_SESSION_ID || "auto", "--property=LockedHint", "--value"], { timeout: ASK_MS },
      (error, stdout) => resolve(!error && String(stdout).trim() === "yes"));
  });
}

module.exports = { screenLocked };
