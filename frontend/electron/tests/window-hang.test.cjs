require("./test-tmp.cjs");
// A freeze of the Raticode window (window-hang.cjs): one warning with the machine's
// load and memory however often Electron repeats "unresponsive", how long it lasted,
// and the hung page's JavaScript stack when Chromium hands it over in time.
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { EventEmitter } = require("node:events");
const { DOCUMENT_POLICY, STACK_WAIT_MS, watchWindowHangs } = require("../window-hang.cjs");

const GB = 1024 ** 3;
const fakeOs = (platform = "linux") => ({
  platform: () => platform,
  loadavg: () => [7.25, 3, 1],
  availableParallelism: () => 8,
  cpus: () => new Array(8).fill({}),
  freemem: () => 1.5 * GB,
  totalmem: () => 16 * GB,
});

function fakeWindow(collectJavaScriptCallStack) {
  const window = new EventEmitter();
  const webContents = {
    isDestroyed: () => false,
    mainFrame: collectJavaScriptCallStack ? { collectJavaScriptCallStack } : {},
  };
  const lines = [];
  const log = (level, message) => lines.push({ level, message });
  return { window, webContents, lines, log };
}

const settle = (ms = 0) => new Promise((resolve) => setTimeout(resolve, ms));

test("a freeze logs one warning with the load and memory, and how long it lasted", async () => {
  let clock = 1_000_000;
  const { window, webContents, lines, log } = fakeWindow(() => new Promise(() => {}));
  watchWindowHangs(window, webContents, log, fakeOs(), { now: () => clock, stackWaitMs: 20 });

  window.emit("unresponsive");
  clock += 5_000;
  window.emit("unresponsive");
  clock += 7_400;
  window.emit("responsive");
  await settle(40);

  assert.deepEqual(lines, [
    { level: "warn", message: "The Raticode window stopped responding: load average 7.25 over 1 minute on 8 CPUs, 1.5 GB of 16.0 GB memory free" },
    { level: "info", message: "The Raticode window is responding again after 12 s" },
  ]);
  // A second "responsive" is not a second recovery.
  window.emit("responsive");
  assert.equal(lines.length, 2);

  // The next freeze is a new one, timed from its own start.
  window.emit("unresponsive");
  clock += 3_000;
  window.emit("responsive");
  assert.equal(lines.filter((line) => line.level === "warn").length, 2);
  assert.equal(lines.at(-1).message, "The Raticode window is responding again after 3 s");
});

test("a stack that never arrives doesn't hold back the warning or log anything later", async () => {
  let asked = 0;
  const { window, webContents, lines, log } = fakeWindow(() => { asked += 1; return new Promise(() => {}); });
  const timers = [];
  watchWindowHangs(window, webContents, log, fakeOs(), {
    stackWaitMs: 30,
    setTimer: (callback, ms) => { const timer = setTimeout(callback, ms); timers.push({ timer, ms }); return timer; },
  });

  const started = Date.now();
  window.emit("unresponsive");
  // Written in the same tick, long before the stack's cap runs out.
  assert.equal(lines.length, 1);
  assert.equal(lines[0].level, "warn");
  assert.ok(Date.now() - started < 30);
  assert.equal(asked, 1);
  assert.deepEqual(timers.map(({ ms }) => ms), [30]);
  // The cap's timer must not keep Raticode from quitting.
  assert.equal(timers[0].timer.hasRef(), false);

  await settle(60);
  assert.equal(lines.length, 1);
  assert.equal(STACK_WAIT_MS, 3000);
});

test("a stack that arrives in time is logged, shortened and redacted", async () => {
  const frames = Array.from({ length: 20 }, (_, i) => `    at step${i} (file:///app/dist/assets/index.js:${i + 1}:9)`);
  const stack = ["", "    at fetchRows (http://127.0.0.1:8765/api/rows?token=abcdef123456)", ...frames].join("\n");
  const { window, webContents, lines, log } = fakeWindow(() => Promise.resolve(stack));
  watchWindowHangs(window, webContents, log, fakeOs());

  window.emit("unresponsive");
  await settle();

  assert.equal(lines.length, 2);
  assert.equal(lines[0].level, "warn");
  const { level, message } = lines[1];
  assert.equal(level, "info");
  assert.match(message, /^The hung Raticode window was running this JavaScript:\n {4}at fetchRows \(http:\/\/127\.0\.0\.1:8765\/api\/rows\?token=\[redacted\]\n/);
  assert.ok(!message.includes("abcdef123456"));
  assert.ok(message.includes("at step10 "));
  assert.ok(!message.includes("at step11 "));
  assert.ok(message.endsWith("\n    ... 9 more lines"));
});

test("a stack that arrives after the cap, or for an earlier freeze, is dropped", async () => {
  let clock = 0;
  const answers = [];
  const { window, webContents, lines, log } = fakeWindow(() => new Promise((resolve) => answers.push(resolve)));
  watchWindowHangs(window, webContents, log, fakeOs(), { now: () => clock, stackWaitMs: 10 });

  window.emit("unresponsive");
  await settle(30);
  answers[0]("\n    at tooLate (index.js:1:1)");
  await settle();
  assert.deepEqual(lines.map((line) => line.level), ["warn"]);

  window.emit("responsive");
  window.emit("unresponsive");
  answers[0]("\n    at earlierFreeze (index.js:1:1)");
  await settle();
  assert.ok(!lines.some((line) => /tooLate|earlierFreeze/.test(line.message)));
});

test("no stack, an empty one or a failed request never stops the freeze lines", async () => {
  for (const collect of [undefined, () => Promise.resolve(undefined), () => Promise.resolve("  "), () => { throw new Error("frame gone"); }, () => Promise.reject(new Error("render frame was disposed"))]) {
    let clock = 0;
    const { window, webContents, lines, log } = fakeWindow(collect);
    watchWindowHangs(window, webContents, log, fakeOs(), { now: () => clock, stackWaitMs: 10 });
    window.emit("unresponsive");
    clock += 2_000;
    window.emit("responsive");
    await settle(20);
    assert.equal(lines[0].level, "warn");
    assert.ok(lines.some((line) => line.message === "The Raticode window is responding again after 2 s"));
    assert.ok(lines.length <= 3);
    assert.ok(!lines.some((line) => line.message.includes("was running this JavaScript")));
  }
  // A destroyed window isn't asked at all.
  let asked = false;
  const { window, webContents, lines, log } = fakeWindow(() => { asked = true; return Promise.resolve("x"); });
  webContents.isDestroyed = () => true;
  watchWindowHangs(window, webContents, log, fakeOs());
  window.emit("unresponsive");
  await settle();
  assert.equal(asked, false);
  assert.equal(lines.length, 1);
});

test("an answer without frames is logged as Chromium's reason, not as a stack", async () => {
  const { window, webContents, lines, log } = fakeWindow(() => Promise.resolve("Website owner has not opted in for JS call stacks in crash reports."));
  watchWindowHangs(window, webContents, log, fakeOs());
  window.emit("unresponsive");
  await settle();
  assert.deepEqual(lines.slice(1), [{ level: "info", message: "Chromium gave no JavaScript stack for the hung Raticode window: Website owner has not opted in for JS call stacks in crash reports." }]);
});

test("Windows has no load average, so the warning says so instead of 0.00", () => {
  const { window, webContents, lines, log } = fakeWindow();
  watchWindowHangs(window, webContents, log, fakeOs("win32"));
  window.emit("unresponsive");
  assert.equal(lines[0].message, "The Raticode window stopped responding: load average unknown on Windows, 1.5 GB of 16.0 GB memory free");
});

test("main.js wires the watcher and gives the studio the Document-Policy the stack needs", () => {
  const source = fs.readFileSync(path.join(__dirname, "../main.js"), "utf8");
  assert.equal(DOCUMENT_POLICY, "include-js-call-stacks-in-crash-reports");
  assert.match(source, /watchWindowHangs\(mainWindow, mainWindow\.webContents, \(level, message\) => applicationLog\?\.write\(level, "renderer", message\), os\)/);
  assert.match(source, /responseHeaders\["Document-Policy"\] = \[HANG_DOCUMENT_POLICY\]/);
  assert.ok(!source.includes('"The Raticode window stopped responding"'));
});
