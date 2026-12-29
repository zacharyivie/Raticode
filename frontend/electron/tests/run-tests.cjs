// Runs the frontend test suite (`npm test`) on several cores.
//
// The unit tests share one process (--experimental-test-isolation=none), as they always
// have. The files listed in SEPARATE drive real Firefox, Chrome and Edge tabs, the media
// bar and real git repositories, and take most of the run's time, so each one runs in its
// own process alongside the unit tests, a few at a time. Each process's output is printed
// in one piece when it finishes, followed by the totals for the whole run.
//
// RATICODE_TEST_JOBS sets how many separate files run at once. The default is 2 (1 on a
// two-core machine): with the unit process that fits the nightly's 4 GB memory cap even if
// each browser file needs about 1 GB. Inside a capped scope the run ends with its memory
// peak (ℹ memory_peak_mib), which shows whether more would fit. `npm run test:serial`
// runs everything in one process.
//
// Every process shares one temp folder for the run (test-tmp.cjs), removed when the run
// ends, even after a failure. The totals end with how many entries the tests left in it
// (ℹ temp_left_behind), so a test that stops cleaning up shows.
//
// A run nobody watches still ends with a clear result:
// - A Node older than package.json's engines.node is refused before anything starts.
//   Node 20 rejects --experimental-test-isolation=none, so every file used to fail at once
//   while the totals read "fail 0".
// - A file whose process ends without the reporter's summary, so before or while running
//   its tests, is named under the totals.
// - A process that prints nothing for RATICODE_TEST_SILENCE_MINUTES (default 10) is stopped
//   with everything it started, and named as stopped after that long with no output.
const { spawn } = require("node:child_process");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { dropInheritedSettings } = require("./test-env.cjs");

const FRONTEND = path.join(__dirname, "..", "..");

// Slowest first, so the longest file starts at once and the short ones fill the gaps.
// Times are from the 13 November 2026 nightly run, when all of these ran in one process.
// The agent guards took 84 s then, about 60 s of it a Firefox tab waiting for a frame that
// never loaded; since 16 November its Firefox part takes about 20 s.
const SEPARATE = [
  "electron/tests/task-command.test.cjs", // Real Electron with interactive command review
  "electron/tests/chrome-signin.test.cjs", // 36 s
  // Held controls in a first-person arena on its own Xvfb; times reflexes, so not beside
  // the busy unit process: 13 s.
  "electron/tests/computer-held-arena.test.cjs",
  // Real git: 4 s alone, but 65 s inside the unit process on 5 December 2026.
  "electron/tests/git-nested-repository-actions.test.cjs",
  "electron/git-efficiency.test.cjs", // git integration: 35 s
  "electron/tests/stream-tab-media.test.cjs", // media bar controls, three engines: 28 s
  "electron/tests/stream-agent-guards.test.cjs", // Firefox, Chrome and Edge tabs: about 26 s
  "electron/tests/stream-tab-sound.test.cjs", // media bar sound, three engines: 26 s
  "electron/tests/gecko-rem-prefs.test.cjs", // real headless Firefox: 20 s
  "electron/tests/stream-agent-actions.test.cjs", // 17 s
  "electron/tests/firefox-browser.test.cjs", // 15 s
  "electron/tests/gecko-rem-control.test.cjs", // real windowed Firefox on its own Xvfb: 8 s
  "electron/tests/firefox-settings.test.cjs", // 14 s
  "electron/tests/branch-targets.test.cjs", // git: 9 s
  "electron/tests/firefox-signin.test.cjs", // 7 s
  "electron/tests/edge-browser.test.cjs", // 7 s
  "electron/tests/chrome-browser.test.cjs", // 6 s
  "electron/tests/git-watch.test.cjs", // 6 s
  // Real git: 5 s alone, but 57 s inside the unit process when these were in App.test.mjs.
  "electron/tests/git-repositories.test.cjs",
  "electron/tests/startup-theme.test.cjs", // vite build and real Electron: 5 s
  "electron/tests/rem-picture-editor.test.cjs", // Vite build and headless Electron
  "electron/tests/app-hot-update.test.cjs", // Vite dev server, the real studio and headless Electron
  "electron/tests/git-preview-security.test.cjs", // 3 s
  "electron/tests/git-call-sites.test.cjs", // real git, 15 scratch repositories: 4 s
  "electron/tests/terminal-find.test.cjs", // real Electron, xterm and search addon: 3 s
  "electron/tests/terminal-restart.test.cjs", // real Electron and xterm: 2 s
  "electron/tests/terminal-restore.test.cjs", // real Electron and xterm, remount and reload: 3 s
  "electron/tests/terminal-busy-close.test.cjs", // real Electron and xterm: 2 s
  "electron/tests/terminal-links.test.cjs", // real Electron and xterm, trusted mouse input: 3 s
  "electron/tests/main-window-place.test.cjs", // real main.js on Xvfb, started three times
  "electron/tests/computer-mark-display.test.cjs", // real Electron on Xvfb, RT Computer Use's bar and mark: 3 s
  "electron/tests/computer-drawing-display.test.cjs", // real Electron on Xvfb, Rem's drawings: 5 s
  "electron/tests/computer-bar.test.cjs", // real Electron on Xvfb, RT Computer Use's bar buttons
  "electron/tests/computer-bar-markdown.test.cjs", // real Electron, Rem's reply as Markdown on RT Computer Use's bar
  "electron/tests/computer-bar-mute.test.cjs", // real Electron, live voice's microphone button on RT Computer Use's bar
  "electron/tests/microphone-busy-window.test.cjs", // real Electron, live voice's microphone while the window is busy: 5 s
  "electron/tests/computer-bar-question.test.cjs", // real Electron, Rem's note under a question on RT Computer Use's bar
];

const SILENCE_MINUTES = 10;
const NODE_TEST_ARGS = ["--require", "./electron/tests/test-tmp.cjs", "--test", "--experimental-test-isolation=none", "--test-reporter=spec"];
const COUNTS = ["tests", "suites", "pass", "fail", "cancelled", "skipped", "todo"];

function testsIn(dir, pattern) {
  return fs.readdirSync(path.join(FRONTEND, dir)).filter((name) => pattern.test(name)).sort().map((name) => `${dir}/${name}`);
}

// The same files `npm run test:serial` runs.
function allTestFiles() {
  return [
    "src/pages/App.test.mjs",
    ...testsIn("src/lib", /\.test\.mjs$/),
    ...testsIn("src/components", /\.test\.mjs$/),
    ...testsIn("electron/tests", /\.test\.cjs$/),
    "electron/git-efficiency.test.cjs",
  ];
}

function plan(files = allTestFiles()) {
  const missing = SEPARATE.filter((file) => !files.includes(file));
  if (missing.length) throw new Error(`Not a test file any more, update SEPARATE in run-tests.cjs: ${missing.join(", ")}`);
  return { unit: files.filter((file) => !SEPARATE.includes(file)), separate: [...SEPARATE] };
}

function defaultJobs(env = process.env) {
  const asked = Number.parseInt(env.RATICODE_TEST_JOBS || "", 10);
  if (asked > 0) return asked;
  return Math.max(1, Math.min(2, os.availableParallelism() - 1));
}

// The version package.json's engines.node asks for, such as "22.23.4" from ">=22.23.4".
function wantedNode() {
  const range = JSON.parse(fs.readFileSync(path.join(FRONTEND, "package.json"), "utf8")).engines.node;
  const match = /^>=\s*(\d+\.\d+\.\d+)$/.exec(range.trim());
  if (!match) throw new Error(`run-tests.cjs only reads an engines.node of the form ">=x.y.z", not "${range}"`);
  return match[1];
}

// One line saying why this Node can't run the tests, or null when it can.
function nodeVersionProblem(current = process.versions.node, wanted = wantedNode()) {
  const parts = (version) => version.split(".").map((part) => Number.parseInt(part, 10) || 0);
  const have = parts(current);
  const need = parts(wanted);
  for (let index = 0; index < 3; index += 1) {
    if (have[index] > need[index]) return null;
    if (have[index] < need[index]) {
      return `npm test needs Node ${wanted} or newer (package.json engines.node) but this is Node ${current}: run nvm use in the repo root (.nvmrc).`;
    }
  }
  return null;
}

// How long a test process may print nothing before it is stopped.
function silenceLimitMs(env = process.env) {
  const minutes = Number.parseFloat(env.RATICODE_TEST_SILENCE_MINUTES || "");
  return (minutes > 0 ? minutes : SILENCE_MINUTES) * 60_000;
}

function formatSilence(ms) {
  return ms >= 60_000 ? `${Number((ms / 60_000).toFixed(1))} min` : `${Number((ms / 1000).toFixed(1))} s`;
}

// A process and everything it started that is still running, on Linux from /proc's
// parent links. Elsewhere only the process itself.
function processTree(pid) {
  if (process.platform !== "linux" || !pid) return pid ? [pid] : [];
  const children = new Map();
  for (const entry of fs.readdirSync("/proc")) {
    if (!/^\d+$/.test(entry)) continue;
    try {
      const stat = fs.readFileSync(`/proc/${entry}/stat`, "utf8");
      // The fields after the command name, which may hold spaces: state, then parent.
      const parent = Number(stat.slice(stat.lastIndexOf(")") + 2).split(" ")[1]);
      if (!children.has(parent)) children.set(parent, []);
      children.get(parent).push(Number(entry));
    } catch {
      // Ended while being read.
    }
  }
  const tree = [pid];
  for (let index = 0; index < tree.length; index += 1) tree.push(...(children.get(tree[index]) || []));
  return tree;
}

// Stops a silent test process and what it started, such as a browser or an X server a
// stuck test never stopped. They stay in the run's process group, so whatever stops the
// whole run still reaches them.
function stopTree(pids, signal) {
  for (const pid of pids) {
    try {
      process.kill(pid, signal);
    } catch {
      // Already gone.
    }
  }
}

// Runs `node <args>` as one lane of the run. lane.done resolves when it has closed.
function runLane(name, args, { env = process.env, silenceMs = silenceLimitMs(env), cwd = FRONTEND } = {}) {
  const child = spawn(process.execPath, args, { cwd, env, stdio: ["ignore", "pipe", "pipe"] });
  const lane = { name, child, output: "", started: Date.now(), code: null, signal: null, silentFor: null };
  let quiet = null;
  let force = null;
  let tree = [];
  const heard = () => {
    clearTimeout(quiet);
    quiet = setTimeout(() => {
      lane.silentFor = silenceMs;
      lane.output += `\nStopped after ${formatSilence(silenceMs)} with no output.\n`;
      tree = processTree(child.pid);
      stopTree(tree, "SIGTERM");
      force = setTimeout(() => stopTree(tree, "SIGKILL"), 5000);
    }, silenceMs);
  };
  heard();
  child.stdout.on("data", (chunk) => { lane.output += chunk; heard(); });
  child.stderr.on("data", (chunk) => { lane.output += chunk; heard(); });
  child.on("error", (error) => { lane.output += `\n${error.stack || error}\n`; });
  lane.done = new Promise((resolve) => {
    child.on("close", (code, signal) => {
      clearTimeout(quiet);
      clearTimeout(force);
      Object.assign(lane, { code, signal, ended: Date.now() });
      // Whatever ignored the polite stop, so the run can end now.
      if (lane.silentFor) stopTree(tree.slice(1), "SIGKILL");
      resolve(lane);
    });
  });
  return lane;
}

// How a lane ended, for its heading and the closing lines.
function laneEnd(lane) {
  if (lane.silentFor) return `stopped after ${formatSilence(lane.silentFor)} with no output`;
  return `exit ${lane.code ?? lane.signal}`;
}

// The closing lines that name what failed: files stopped for silence, files that ended
// without the reporter's summary, then every file that failed.
function failureLines(lanes) {
  const failed = lanes.filter((lane) => lane.code !== 0 || lane.silentFor);
  const lines = [];
  const silent = failed.filter((lane) => lane.silentFor);
  if (silent.length) lines.push(`✖ Stopped with no output: ${silent.map((lane) => `${lane.name} (${laneEnd(lane)})`).join(", ")}`);
  const unfinished = failed.filter((lane) => !lane.silentFor && !Object.keys(summaryOf(lane.output)).length);
  if (unfinished.length) {
    const said = (lane) => {
      const last = lane.output.trim().split("\n").pop().trim();
      return last ? `: ${last.length > 120 ? `${last.slice(0, 119)}…` : last}` : "";
    };
    lines.push(`✖ Ended before any test summary: ${unfinished.map((lane) => `${lane.name} (${laneEnd(lane)}${said(lane)})`).join(", ")}`);
  }
  if (failed.length) lines.push(`✖ Failed: ${failed.map((lane) => lane.name).join(", ")}`);
  return lines.map((line) => `${line}\n`);
}

// Totals from the spec reporter's closing lines, such as "ℹ pass 1669".
function summaryOf(output) {
  // eslint-disable-next-line no-control-regex
  const plain = output.replace(/\x1b\[[0-9;]*m/g, "");
  const counts = {};
  for (const name of COUNTS) {
    const match = new RegExp(`^ℹ ${name} (\\d+)$`, "m").exec(plain);
    if (match) counts[name] = Number(match[1]);
  }
  return counts;
}

// The capped scope's peak memory, when this run is inside one, such as the nightly's
// `systemd-run --scope -p MemoryMax=4G`.
function cgroupMemory() {
  try {
    const entry = fs.readFileSync("/proc/self/cgroup", "utf8").split("\n").find((line) => line.startsWith("0::"));
    const dir = path.join("/sys/fs/cgroup", entry.slice(3));
    const max = fs.readFileSync(path.join(dir, "memory.max"), "utf8").trim();
    if (max === "max") return null;
    return { peak: Number(fs.readFileSync(path.join(dir, "memory.peak"), "utf8")), max: Number(max) };
  } catch {
    return null;
  }
}

function main() {
  const problem = nodeVersionProblem();
  if (problem) {
    process.stderr.write(`${problem}\n`);
    process.exitCode = 1;
    return undefined;
  }
  const started = Date.now();
  const { unit, separate } = plan();
  const jobs = defaultJobs();
  const running = new Set();
  const results = [];
  let stopping = false;

  // On Ctrl+C or a timeout, show what the unfinished files printed and stop them.
  const stop = (signal) => {
    if (stopping) return;
    stopping = true;
    process.stdout.write(`\nStopped by ${signal}. Still running: ${[...running].map((lane) => lane.name).join(", ") || "nothing"}.\n`);
    for (const lane of running) {
      process.stdout.write(`\n── ${lane.name} (unfinished) ──\n${lane.output}`);
      lane.child.kill("SIGTERM");
    }
    process.exitCode = 1;
  };
  process.on("SIGINT", () => stop("SIGINT"));
  process.on("SIGTERM", () => stop("SIGTERM"));
  // After the handlers above, so they run before it removes the run's folder. Every
  // test process shares that folder through RATICODE_TEST_TMP.
  const { reportLeftBehind } = require("./test-tmp.cjs");
  // Without Raticode's push block, commit hook and app settings (test-env.cjs).
  const env = dropInheritedSettings({ ...process.env });
  if (process.stdout.isTTY && !env.NO_COLOR && !env.FORCE_COLOR) env.FORCE_COLOR = "1";

  const report = (lane) => {
    const seconds = ((lane.ended - lane.started) / 1000).toFixed(1);
    process.stdout.write(`\n── ${lane.name} (${seconds} s, ${laneEnd(lane)}) ──\n${lane.output}`);
  };

  const run = async (name, files) => {
    const lane = runLane(name, [...NODE_TEST_ARGS, ...files], { env });
    running.add(lane);
    await lane.done;
    running.delete(lane);
    results.push(lane);
    if (!stopping) report(lane);
    return lane;
  };

  const queue = [...separate];
  const worker = async () => {
    while (queue.length && !stopping) {
      const file = queue.shift();
      await run(file, [file]);
    }
  };
  process.stdout.write(`Running ${unit.length} unit test files in one process and ${separate.length} slow files in their own processes, ${jobs} at a time.\n`);
  return Promise.all([run("unit tests", unit), ...Array.from({ length: jobs }, worker)]).then(() => {
    const totals = Object.fromEntries(COUNTS.map((name) => [name, 0]));
    for (const lane of results) {
      const counts = summaryOf(lane.output);
      for (const name of COUNTS) totals[name] += counts[name] || 0;
    }
    const failed = failureLines(results);
    process.stdout.write("\n── All frontend tests ──\n");
    for (const name of COUNTS) process.stdout.write(`ℹ ${name} ${totals[name]}\n`);
    process.stdout.write(`ℹ duration_ms ${Date.now() - started}\n`);
    const memory = cgroupMemory();
    if (memory) process.stdout.write(`ℹ memory_peak_mib ${Math.round(memory.peak / 2 ** 20)} of ${Math.round(memory.max / 2 ** 20)}\n`);
    // What the tests left in the run's temp folder, which is removed right after.
    reportLeftBehind((line) => process.stdout.write(line));
    for (const line of failed) process.stdout.write(line);
    if (failed.length || stopping) process.exitCode = 1;
  });
}

if (require.main === module) main();

module.exports = { SEPARATE, allTestFiles, plan, defaultJobs, summaryOf, nodeVersionProblem, silenceLimitMs, runLane, failureLines, main };
