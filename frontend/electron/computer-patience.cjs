// RT Computer Use's patience with slow apps. Steam updating itself, a game launcher's
// splash screen or an app's first start can take minutes, while one Computer call has
// to answer within a minute for some providers. So Rem waits in pieces of at most
// APP_WAIT_SECONDS, re-reading the app's windows about once a second, and the session
// keeps count of how long it has waited for each app, up to APP_PATIENCE_MS.
// A wait ends early once the app looks ready, and Rem stops waiting for an app that
// hasn't changed in minutes. computer-control.cjs runs the wait; these helpers only
// describe windows, pixels and time.

const crypto = require("node:crypto");

// One wait call, and open_app's own wait for the first window after a launch.
const APP_WAIT_SECONDS = 45;
const LAUNCH_WAIT_MS = 30_000;
// How long Rem may wait for one app in a session, across all its waits.
const APP_PATIENCE_MS = 10 * 60 * 1000;
// How often the app's windows are read while waiting.
const APP_POLL_MS = 1000;
// A wait ends once the app's window has shown the same pixels this long: it has
// finished drawing, so Rem looks at it instead of waiting out the rest. A loading
// spinner or a moving update bar keeps changing and keeps the wait going.
const APP_SETTLE_MS = 5000;
// When neither the app's windows nor their pixels changed for this long, across waits,
// waiting longer can't help: Rem acts on what the screen shows or tells the user. An app
// with no window yet keeps the whole APP_PATIENCE_MS, since it is still opening.
const APP_STALL_MS = 2 * 60 * 1000;

// A fingerprint of a window's pixels, every 8th pixel of every 8th row, so a progress
// bar or a spinner reads as a change. It stays in this process: no pixels are sent.
function pixelPrint(frame) {
  const { data, width, height } = frame;
  if (!data?.length || !(width > 0) || !(height > 0)) return "";
  const hash = crypto.createHash("sha1");
  const rowBytes = width * 4;
  for (let y = 0; y < height; y += 8) {
    for (let offset = y * rowBytes; offset < (y + 1) * rowBytes && offset + 3 < data.length; offset += 32) {
      hash.update(data.subarray(offset, offset + 3));
    }
  }
  return hash.digest("hex");
}

// A window title such as "Updating Steam 45%" or "Installing… 3/7": the progress the
// app shows in its title, for the bar. Only a number and a sign, never the title text.
const PERCENT = /(?:^|[^\d.])(\d{1,3}(?:\.\d)?)\s?%/;

function titleProgress(windows) {
  for (const window of windows) {
    const match = PERCENT.exec(String(window.title || ""));
    const value = match && Number(match[1]);
    if (match && value >= 0 && value <= 100) return `${Math.floor(value)}%`;
  }
  return "";
}

// What changes when an app makes progress: a window opens or closes, or one changes its
// title or size, as Steam's updater closing and its main window opening does.
// KDE's list gives a window's size as desktopBounds.
function appWindowsKey(windows) {
  return windows.map(window => {
    const size = window.desktopBounds ?? window;
    return [window.id, window.title, size.width, size.height, Boolean(window.hidden)]
      .map(value => String(value ?? "")).join("\u0001");
  }).sort().join("\u0002");
}

// 0:05, 1:42, 10:00.
function elapsedLabel(ms) {
  const seconds = Math.max(0, Math.floor(ms / 1000));
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
}

// The bar's line while Rem waits, such as "Waiting for Steam to finish starting · 1:05 · 45%".
function waitingStatus(name, { waitedMs, windows, progress }) {
  const what = windows ? `Waiting for ${name} to finish starting` : `Waiting for ${name} to open`;
  return [what, elapsedLabel(waitedMs), progress].filter(Boolean).join(" · ");
}

module.exports = {
  APP_PATIENCE_MS, APP_POLL_MS, APP_SETTLE_MS, APP_STALL_MS, APP_WAIT_SECONDS, LAUNCH_WAIT_MS,
  appWindowsKey, elapsedLabel, pixelPrint, titleProgress, waitingStatus,
};
