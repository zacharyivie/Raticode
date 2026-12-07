// Runs one web browser engine's studio test on a hidden display, checks that
// no browser started from the test's profile is still running, then removes
// the profile folder.
//
//   node browser-tests/run-engine-browser.cjs chrome|edge|firefox
const { spawn } = require("node:child_process");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const electronPath = require("electron");
const { backgroundLaunch } = require("../electron/tests/background-display.cjs");

const ENGINES = {
  chrome: { name: "Chrome", test: "chromium-studio.browser.cjs", args: ["chrome"], profileFolder: "chrome-profile" },
  edge: { name: "Edge", test: "chromium-studio.browser.cjs", args: ["edge"], profileFolder: "edge-profile" },
  firefox: { name: "Firefox", test: "firefox-studio.browser.cjs", args: [], profileFolder: "firefox-profile" },
};

function testEnv(base) {
  const env = { ...base, ELECTRON_DISABLE_SANDBOX: "1", LIBGL_ALWAYS_SOFTWARE: base.LIBGL_ALWAYS_SOFTWARE || "1" };
  delete env.ELECTRON_RUN_AS_NODE;
  return env;
}

function leftover(folder) {
  if (process.platform !== "linux") return [];
  return fs.readdirSync("/proc").filter((entry) => /^\d+$/.test(entry)).filter((pid) => {
    try { return fs.readFileSync(`/proc/${pid}/cmdline`, "utf8").includes(folder); } catch { return false; }
  });
}

// `electron`, `env` and `output` let the runner's own test start a stand-in for Electron.
async function runEngine(engineId, { electron = electronPath, env = process.env, output = process.stdout } = {}) {
  const engine = Object.hasOwn(ENGINES, engineId || "") ? ENGINES[engineId] : null;
  if (!engine) throw new Error(`Usage: run-engine-browser.cjs ${Object.keys(ENGINES).join("|")}`);
  const script = path.join(__dirname, "../electron/tests", engine.test);
  const launch = backgroundLaunch(electron, [script, ...engine.args], testEnv(env));
  const child = spawn(launch.command, launch.args, { env: launch.env, stdio: ["ignore", "pipe", "inherit"] });
  let profile = "";
  child.stdout.on("data", (data) => {
    output.write(data);
    profile ||= /RATICODE_TEST_PROFILE=(\S+)/.exec(String(data))?.[1] || "";
  });
  const code = await new Promise((resolve) => child.on("exit", (exitCode, signal) => resolve(signal ? 1 : exitCode)));
  // Skipped runs print no profile and leave nothing behind.
  if (!profile) {
    if (code !== 0) throw new Error(`${engine.name} studio test exited with ${code}.`);
    return;
  }
  const folder = path.join(profile, engine.profileFolder);
  try {
    const deadline = Date.now() + 15000;
    while (leftover(folder).length && Date.now() < deadline) await new Promise((resolve) => setTimeout(resolve, 200));
    if (code !== 0) throw new Error(`${engine.name} studio test exited with ${code}.`);
    const left = leftover(folder);
    if (left.length) throw new Error(`${engine.name} kept running after Raticode quit (pids ${left.join(", ")}).`);
    console.log(`No ${engine.name} left running after quit.`);
  } finally {
    // Only a test profile the studio test made in the temp folder is removed.
    if (path.dirname(profile) === os.tmpdir() && path.basename(profile).startsWith("raticode-")) fs.rmSync(profile, { recursive: true, force: true });
  }
}

module.exports = { ENGINES, runEngine };

if (require.main === module) {
  runEngine(process.argv[2]).catch((error) => {
    console.error(error);
    process.exitCode = 1;
  });
}
