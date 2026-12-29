const test = require("node:test");
const assert = require("node:assert/strict");
const { spawnSync } = require("node:child_process");
const fs = require("node:fs");
const path = require("node:path");
const { SEPARATE, allTestFiles, plan, defaultJobs, summaryOf, nodeVersionProblem, silenceLimitMs, runLane, failureLines } = require("./run-tests.cjs");

const frontend = path.join(__dirname, "..", "..");

test("npm test runs every test file exactly once, the slow ones in their own processes", () => {
  const files = allTestFiles();
  const { unit, separate } = plan(files);
  assert.deepEqual([...unit, ...separate].sort(), [...files].sort());
  assert.equal(new Set([...unit, ...separate]).size, files.length);
  assert.ok(unit.includes("src/pages/App.test.mjs"));
  assert.ok(unit.includes("electron/tests/run-tests.test.cjs"));
  for (const file of SEPARATE) assert.ok(fs.existsSync(path.join(frontend, file)), file);
});

test("a slow file that was renamed or removed stops the run instead of being skipped", () => {
  assert.throws(() => plan(allTestFiles().filter((file) => file !== SEPARATE[0])), /update SEPARATE/);
});

test("npm test uses the runner and test:serial keeps the one-process command for the same files", () => {
  const scripts = JSON.parse(fs.readFileSync(path.join(frontend, "package.json"), "utf8")).scripts;
  assert.equal(scripts.test, "node electron/tests/run-tests.cjs");
  assert.match(scripts["test:serial"], /--experimental-test-isolation=none/);
  for (const pattern of ["src/pages/App.test.mjs", "src/lib/*.test.mjs", "src/components/*.test.mjs", "electron/tests/*.test.cjs", "electron/git-efficiency.test.cjs"]) {
    assert.ok(scripts["test:serial"].includes(pattern), pattern);
  }
});

test("RATICODE_TEST_JOBS sets how many slow files run at once", () => {
  assert.equal(defaultJobs({ RATICODE_TEST_JOBS: "5" }), 5);
  assert.ok(defaultJobs({}) >= 1 && defaultJobs({}) <= 2);
  assert.equal(defaultJobs({ RATICODE_TEST_JOBS: "0" }), defaultJobs({}));
});

test("the totals come from each process's closing summary", () => {
  const output = "✔ one (1ms)\nℹ tests 12\nℹ suites 0\nℹ pass 10\nℹ fail 1\nℹ cancelled 0\nℹ skipped 1\nℹ todo 0\nℹ duration_ms 5\n";
  assert.deepEqual(summaryOf(output), { tests: 12, suites: 0, pass: 10, fail: 1, cancelled: 0, skipped: 1, todo: 0 });
  assert.deepEqual(summaryOf("crashed before any summary"), {});
  // With FORCE_COLOR set, the reporter colors its summary lines.
  assert.deepEqual(summaryOf("\x1b[34mℹ tests 3\x1b[39m\n\x1b[34mℹ fail 0\x1b[39m\n"), { tests: 3, fail: 0 });
});

test("a Node older than engines.node is refused in one line that names both versions and nvm use", () => {
  const wanted = JSON.parse(fs.readFileSync(path.join(frontend, "package.json"), "utf8")).engines.node.replace(/^>=\s*/, "");
  const problem = nodeVersionProblem("20.20.0");
  assert.match(problem, new RegExp(`Node ${wanted.replaceAll(".", "\\.")} or newer`));
  assert.match(problem, /Node 20\.20\.0/);
  assert.match(problem, /run nvm use in the repo root \(\.nvmrc\)/);
  assert.equal(problem.includes("\n"), false);
  assert.equal(nodeVersionProblem("22.23.3", "22.23.4") !== null, true);
  assert.equal(nodeVersionProblem("22.9.9", "22.23.4") !== null, true);
  for (const fine of ["22.23.4", "22.24.0", "23.0.0", "26.3.0"]) assert.equal(nodeVersionProblem(fine, "22.23.4"), null, fine);
});

test("npm test on an old Node stops before starting any test process", () => {
  const started = Date.now();
  const script = "Object.defineProperty(process.versions, 'node', { value: '20.20.0' }); require('./electron/tests/run-tests.cjs').main();";
  const result = spawnSync(process.execPath, ["-e", script], { cwd: frontend, encoding: "utf8", timeout: 20000 });
  assert.equal(result.status, 1, result.stderr);
  assert.ok(Date.now() - started < 5000, "the refusal should come at once");
  assert.equal(result.stdout, "", "nothing ran");
  const lines = result.stderr.trim().split("\n");
  assert.equal(lines.length, 1, result.stderr);
  assert.match(lines[0], /Node 22\.23\.4 or newer .* this is Node 20\.20\.0: run nvm use/);
});

test("RATICODE_TEST_SILENCE_MINUTES sets how long a file may print nothing", () => {
  assert.equal(silenceLimitMs({}), 10 * 60_000);
  assert.equal(silenceLimitMs({ RATICODE_TEST_SILENCE_MINUTES: "2.5" }), 150_000);
  assert.equal(silenceLimitMs({ RATICODE_TEST_SILENCE_MINUTES: "0" }), 10 * 60_000);
  assert.equal(silenceLimitMs({ RATICODE_TEST_SILENCE_MINUTES: "soon" }), 10 * 60_000);
});

test("a file silent past the limit is stopped with what it started, and named in the summary", async () => {
  // Prints once, starts a process of its own that would outlive it, then hangs like a
  // test waiting on a browser that never answers.
  const script = [
    "const { spawn } = require('node:child_process');",
    "const helper = spawn(process.execPath, ['-e', 'setInterval(() => {}, 1000)'], { stdio: 'ignore' });",
    "console.log('helper ' + helper.pid);",
    "setInterval(() => {}, 1000);",
  ].join("\n");
  const started = Date.now();
  const lane = runLane("electron/tests/hangs.test.cjs", ["-e", script], { silenceMs: 400 });
  await lane.done;
  assert.ok(Date.now() - started < 8000, "the silent file should be stopped soon after the limit");
  assert.equal(lane.silentFor, 400);
  assert.match(lane.output, /^helper \d+$/m);
  assert.match(lane.output, /Stopped after 0\.4 s with no output\./);
  if (process.platform === "linux") {
    const helper = Number(/^helper (\d+)$/m.exec(lane.output)[1]);
    const gone = () => { try { process.kill(helper, 0); return false; } catch (error) { return error.code === "ESRCH"; } };
    for (let tries = 0; tries < 50 && !gone(); tries += 1) await new Promise((resolve) => setTimeout(resolve, 100));
    assert.ok(gone(), "the process the silent file started should be stopped too");
  }
  const lines = failureLines([lane]).join("");
  assert.match(lines, /^✖ Stopped with no output: electron\/tests\/hangs\.test\.cjs \(stopped after 0\.4 s with no output\)$/m);
  assert.match(lines, /^✖ Failed: electron\/tests\/hangs\.test\.cjs$/m);
  assert.doesNotMatch(lines, /Ended before any test summary/);
});

test("a file that keeps printing is not stopped, however long it runs", async () => {
  // The limit leaves room for Node's own start on a busy computer; the file runs longer.
  const script = "let n = 0; const timer = setInterval(() => { console.log(n); if (++n === 8) { clearInterval(timer); } }, 400);";
  const lane = runLane("chatty", ["-e", script], { silenceMs: 2500 });
  await lane.done;
  assert.equal(lane.silentFor, null);
  assert.equal(lane.code, 0);
  assert.deepEqual(failureLines([lane]), []);
});

test("the summary names files that failed before the reporter's summary, apart from ordinary failures", () => {
  const summary = "ℹ tests 2\nℹ pass 1\nℹ fail 1\n";
  const lanes = [
    { name: "unit tests", code: 1, signal: null, silentFor: null, output: `✖ one\n${summary}` },
    { name: "electron/tests/a.test.cjs", code: 9, signal: null, silentFor: null, output: "node: bad option: --experimental-test-isolation=none\n" },
    { name: "electron/tests/b.test.cjs", code: null, signal: "SIGSEGV", silentFor: null, output: "" },
    { name: "electron/tests/c.test.cjs", code: 0, signal: null, silentFor: null, output: summary.replace("fail 1", "fail 0") },
  ];
  const lines = failureLines(lanes).map((line) => line.trimEnd());
  assert.deepEqual(lines, [
    "✖ Ended before any test summary: electron/tests/a.test.cjs (exit 9: node: bad option: --experimental-test-isolation=none), electron/tests/b.test.cjs (exit SIGSEGV)",
    "✖ Failed: unit tests, electron/tests/a.test.cjs, electron/tests/b.test.cjs",
  ]);
});
