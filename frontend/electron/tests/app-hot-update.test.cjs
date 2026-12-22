require("./test-tmp.cjs");
// A dev-server hot update to the studio swaps the new code in place, end to end:
// browser-tests/app-hot-update.browser.cjs loads the real index.html, main.jsx and App.jsx
// with the project's Vite config in headless Electron, tells Vite App.jsx and useRemPane.js
// changed, and checks Vite never reloaded the page and the studio kept its mounted DOM.
// Before, every such update ended in "hmr invalidate /src/main.jsx No exports" and a page
// reload, which blanked the window and cut off the requests it had open.
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { spawnSync } = require("node:child_process");
const { backgroundLaunch } = require("./background-display.cjs");

const FRONTEND = path.join(__dirname, "..", "..");
const SCRIPT = path.join(FRONTEND, "browser-tests", "app-hot-update.browser.cjs");

function electronBinary() {
  try {
    const binary = require("electron");
    return typeof binary === "string" && fs.existsSync(binary) ? binary : "";
  } catch {
    return "";
  }
}

const electron = electronBinary();

test("A hot update to App.jsx or a module only it uses swaps the studio in place without reloading the page", { skip: electron ? false : "Electron isn't installed (run npm ci in frontend/)", timeout: 150000 }, () => {
  const env = { ...process.env, ELECTRON_DISABLE_SANDBOX: "1" };
  delete env.ELECTRON_RUN_AS_NODE;
  const launch = backgroundLaunch(electron, ["--ozone-platform=headless", SCRIPT], env);
  const result = spawnSync(launch.command, launch.args, { cwd: FRONTEND, encoding: "utf8", env: launch.env, timeout: 140000 });
  const output = `${result.stdout ?? ""}${result.stderr ?? ""}`;
  assert.equal(result.status, 0, output.split("\n").filter((line) => !/^\[\d+:|dconf|^\s*$|^\(process/.test(line)).slice(-40).join("\n"));
  assert.match(result.stdout, /App hot update: .* passed\./);
});
