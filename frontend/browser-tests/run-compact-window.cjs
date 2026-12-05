// The 640×480 main window in the studio fixture (compact-window.browser.cjs).
// Build first: npm run test:compact-window-browser does. Extra arguments go to
// Electron, such as --ozone-platform=headless where Xvfb can't start.
const { spawnSync } = require("node:child_process");
const path = require("node:path");
const { backgroundLaunch } = require("../electron/tests/background-display.cjs");
const env = { ...process.env, ELECTRON_DISABLE_SANDBOX: "1", LIBGL_ALWAYS_SOFTWARE: process.env.LIBGL_ALWAYS_SOFTWARE || "1", GOFER_COMPACT_ONLY: "1" };
delete env.ELECTRON_RUN_AS_NODE;
const launch = backgroundLaunch(require("electron"), [...process.argv.slice(2), path.join(__dirname, "studio.browser.cjs")], env);
const result = spawnSync(launch.command, launch.args, { env: launch.env, stdio: "inherit" });
if (result.error) throw result.error;
process.exitCode = result.status ?? 1;
