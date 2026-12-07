require("./test-tmp.cjs");
// Raticode's real main window reopens at the size it was left, maximized only when it
// was: main-window-place-app.cjs starts the real desktop entry point (main.js) on a
// hidden Xvfb display, as background-lifecycle.browser.cjs does, and this test starts
// it again with the same profile and data folder. (Chromium's headless platform can't
// run main.js: its tray icon crashes there.) main.js takes the single-instance lock, a
// Unix socket, as are Xvfb's display and the private session bus, so it is skipped by
// name where sockets are refused, such as an agent's sandbox; run-tests.cjs runs it on
// its own. window-place.test.cjs covers unplugged screens.
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { spawnSync } = require("node:child_process");
const { backgroundLaunch } = require("./background-display.cjs");
const { tempFolder } = require("./temp-folder.cjs");
const { skipWithoutUnixSockets } = require("./fake-desktop-bus.cjs");

const FRONTEND = path.join(__dirname, "..", "..");
const SCRIPT = path.join(__dirname, "main-window-place-app.cjs");

function electronBinary() {
  try {
    const binary = require("electron");
    return typeof binary === "string" && fs.existsSync(binary) ? binary : "";
  } catch {
    return "";
  }
}

const electron = electronBinary();

function start(profile, resize = "") {
  const env = { ...process.env, ELECTRON_DISABLE_SANDBOX: "1", RATICODE_WINDOW_PROFILE: profile, RATICODE_WINDOW_RESIZE: resize };
  delete env.ELECTRON_RUN_AS_NODE;
  delete env.GOFER_DATA_DIR;
  delete env.GOFER_API_BASE_URL;
  const launch = backgroundLaunch(electron, [SCRIPT], env);
  const result = spawnSync(launch.command, launch.args, { cwd: FRONTEND, encoding: "utf8", env: launch.env, timeout: 60000 });
  const output = `${result.stdout ?? ""}${result.stderr ?? ""}`;
  const shown = output.split("\n").filter((line) => !/^\[\d+:|dconf|^\s*$|^\(process/.test(line)).slice(-40).join("\n");
  assert.equal(result.status, 0, shown);
  const line = (result.stdout || "").split("\n").find((entry) => entry.startsWith("MAIN_WINDOW_PLACE "));
  assert.ok(line, shown);
  return JSON.parse(line.slice("MAIN_WINDOW_PLACE ".length));
}

// Maximized, or asked to be where no window manager acts on it (Xvfb in CI).
function maximized(opened) {
  return opened.maximized || opened.maximizeRequested;
}

test("the real main window reopens at its last size, maximized only when it was", { skip: electron ? false : "Electron isn't installed (run npm ci in frontend/)", timeout: 200000 }, async (t) => {
  if (await skipWithoutUnixSockets(t)) return;
  // Removed when the test ends.
  const profile = tempFolder("raticode-main-window-");

  // A first start, with nothing saved, opens maximized; it is then unmaximized to 900×700 and closed.
  const first = start(profile, "900x700");
  assert.equal(first.hadRecord, false);
  assert.equal(maximized(first.opened), true, JSON.stringify(first.opened));
  assert.deepEqual({ width: first.saved.width, height: first.saved.height, maximized: first.saved.maximized }, { width: 900, height: 700, maximized: false });

  // Started again with the same data folder: 900×700, not maximized.
  const again = start(profile);
  assert.equal(again.hadRecord, true);
  assert.equal(again.opened.visible, true);
  assert.deepEqual({ width: again.opened.bounds.width, height: again.opened.bounds.height }, { width: 900, height: 700 });
  assert.equal(maximized(again.opened), false, JSON.stringify(again.opened));

  // Without a saved record it is maximized again.
  fs.rmSync(path.join(profile, "data", "main-window.json"));
  const fresh = start(profile);
  assert.equal(fresh.hadRecord, false);
  assert.equal(maximized(fresh.opened), true, JSON.stringify(fresh.opened));
});
