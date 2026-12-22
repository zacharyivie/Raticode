require("./test-tmp.cjs");
// Closing busy terminals, end to end: browser-tests/terminal-busy-close.browser.cjs opens
// the real terminal pane with the real xterm in Electron, marks sessions busy through the
// stand-in bridge's busy query, and checks the question Close terminal and Delete group and
// terminals ask, Cancel, the confirm button, and that an idle terminal closes at once.
//
// It launches through backgroundLaunch() with Chromium's headless platform, so it needs no
// display, and on Linux it runs without Xvfb and away from the desktop's session bus.
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { spawnSync } = require("node:child_process");
const { backgroundLaunch } = require("./background-display.cjs");

const FRONTEND = path.join(__dirname, "..", "..");
const SCRIPT = path.join(FRONTEND, "browser-tests", "terminal-busy-close.browser.cjs");

function electronBinary() {
  try {
    const binary = require("electron");
    return typeof binary === "string" && fs.existsSync(binary) ? binary : "";
  } catch {
    return "";
  }
}

const electron = electronBinary();

test("Closing a terminal or its group asks first while a program runs in it, and an idle terminal closes at once", { skip: electron ? false : "Electron isn't installed (run npm ci in frontend/)", timeout: 120000 }, () => {
  const env = { ...process.env, ELECTRON_DISABLE_SANDBOX: "1" };
  delete env.ELECTRON_RUN_AS_NODE;
  const launch = backgroundLaunch(electron, ["--ozone-platform=headless", SCRIPT], env);
  const result = spawnSync(launch.command, launch.args, { cwd: FRONTEND, encoding: "utf8", env: launch.env, timeout: 110000 });
  const output = `${result.stdout ?? ""}${result.stderr ?? ""}`;
  assert.equal(result.status, 0, output.split("\n").filter((line) => !/^\[\d+:|dconf|^\s*$|^\(process/.test(line)).slice(-40).join("\n"));
  assert.match(result.stdout, /Terminal busy close: .* passed\./);
});
