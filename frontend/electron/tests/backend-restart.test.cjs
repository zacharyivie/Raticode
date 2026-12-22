const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const { redactLog } = require("../app-log.cjs");
const { BACKEND_RESTART_CHANNEL, backendErrorSummary, createCrashRestarts, restartBackendKeepingWindow } = require("../backend-restart.cjs");

function recorder() {
  const events = [];
  return {
    events,
    notify: (status) => events.push(`notify:${status.step}:${status.reason}`),
    stop: async () => { events.push("stop"); },
  };
}

test("a restart stops the old backend, starts the new one on the window's port and keeps the window", async () => {
  const { events, notify, stop } = recorder();
  const result = await restartBackendKeepingWindow({
    reason: "feature-preview",
    windowApiBaseUrl: "http://127.0.0.1:43123",
    stop,
    notify,
    start: async (port) => { events.push(`start:${port}`); return { apiBaseUrl: `http://127.0.0.1:${port}`, apiToken: "new-token" }; },
  });
  assert.deepEqual(events, ["notify:stopping:feature-preview", "stop", "notify:starting:feature-preview", "start:43123"]);
  assert.equal(result.keepWindow, true);
  assert.equal(result.backend.apiToken, "new-token");
});

test("when the old port can't be taken again, the backend starts on a new port and the window is rebuilt", async () => {
  const { events, notify, stop } = recorder();
  const logged = [];
  const result = await restartBackendKeepingWindow({
    reason: "restart",
    windowApiBaseUrl: "http://127.0.0.1:43124",
    stop,
    notify,
    log: (message) => logged.push(message),
    start: async (port) => {
      events.push(`start:${port}`);
      if (port) throw new Error("address already in use");
      return { apiBaseUrl: "http://127.0.0.1:50000", apiToken: "t" };
    },
  });
  assert.deepEqual(events.slice(-2), ["start:43124", "start:0"]);
  assert.equal(result.keepWindow, false);
  assert.match(logged[0], /port 43124.*address already in use/);
});

test("a backend that doesn't start at all fails the restart", async () => {
  const { notify, stop } = recorder();
  await assert.rejects(restartBackendKeepingWindow({
    windowApiBaseUrl: "http://127.0.0.1:43125",
    stop,
    notify,
    start: async () => { throw new Error("python missing"); },
  }), /python missing/);
});

test("an external backend address is kept as it is", async () => {
  const { notify, stop } = recorder();
  const result = await restartBackendKeepingWindow({
    windowApiBaseUrl: "http://localhost:9000",
    stop,
    notify,
    start: async () => ({ apiBaseUrl: "http://localhost:9000", apiToken: "" }),
  });
  assert.equal(result.keepWindow, true);
});

// The Feature Preview toggle and Developer › Restart used to destroy the window and load a
// new one, losing scroll positions, open views and loaded data. Only a data folder change
// still replaces the window.
test("feature preview and restart keep the window; only a data folder change replaces it", () => {
  const main = fs.readFileSync(path.join(__dirname, "..", "main.js"), "utf8");
  const body = (name) => {
    const start = main.indexOf(`async function ${name}(`);
    assert.ok(start >= 0, `${name} is defined`);
    return main.slice(start, main.indexOf("\n}\n", start));
  };
  assert.match(body("setFeaturePreview"), /restartBackendInPlace\("feature-preview"\)/);
  assert.doesNotMatch(body("setFeaturePreview"), /replaceBackendWindow/);
  assert.match(body("restartBackend"), /restartBackendInPlace\("restart"\)/);
  assert.doesNotMatch(body("restartBackend"), /replaceBackendWindow/);
  assert.match(body("setDataDir"), /replaceBackendWindow\(\)/);
  const preload = fs.readFileSync(path.join(__dirname, "..", "preload.cjs"), "utf8");
  assert.ok(preload.includes(`"${BACKEND_RESTART_CHANNEL}"`), "the preload listens on the restart channel");
});

// main.js starts a backend that stopped by itself again through the same restart that
// keeps the window, with reason "crash", up to 3 stops in 10 minutes.
test("an unexpected stop restarts the backend with reason crash; the third in 10 minutes only reports it", async () => {
  let clock = 1_000_000;
  const sent = [];
  const logged = [];
  const failures = [];
  let starts = 0;
  const backendStopped = createCrashRestarts({
    now: () => clock,
    log: (message) => logged.push(message),
    // As restartBackendInPlace("crash", exit) does: every step carries the exit.
    restart: (exit) => restartBackendKeepingWindow({
      reason: "crash",
      windowApiBaseUrl: "http://127.0.0.1:43126",
      stop: async () => {},
      start: async (port) => { starts += 1; return { apiBaseUrl: `http://127.0.0.1:${port}`, apiToken: "t" }; },
      notify: (status) => sent.push({ ...status, ...exit }),
    }),
    fail: (status, context) => { sent.push(status); failures.push(context); },
  });

  await backendStopped({ exitCode: 1, signal: null }, "first stop");
  assert.equal(starts, 1);
  assert.deepEqual(sent, [
    { step: "stopping", reason: "crash", exitCode: 1, signal: null },
    { step: "starting", reason: "crash", exitCode: 1, signal: null },
  ]);
  assert.equal(logged[0], "Restarting the backend after it stopped unexpectedly (1 of 3 in 10 min)");

  clock += 4 * 60 * 1000;
  sent.length = 0;
  await backendStopped({ exitCode: null, signal: "SIGKILL" });
  assert.equal(starts, 2);
  assert.deepEqual(sent.map(status => `${status.step}:${status.reason}:${status.signal}`), ["stopping:crash:SIGKILL", "starting:crash:SIGKILL"]);
  assert.equal(logged[1], "Restarting the backend after it stopped unexpectedly (2 of 3 in 10 min)");

  clock += 5 * 60 * 1000;
  sent.length = 0;
  await backendStopped({ exitCode: 3 }, "third stop");
  assert.equal(starts, 2, "the third stop in 10 minutes starts no backend");
  assert.equal(sent.length, 1);
  assert.equal(sent[0].step, "failed");
  assert.equal(sent[0].reason, "crash");
  assert.equal(sent[0].exitCode, 3);
  assert.match(sent[0].message, /stopped unexpectedly 3 times in 10 minutes \(last exit code 3\), so Raticode didn't start it again/);
  assert.deepEqual(failures, ["third stop"], "the stop's own error goes with the failure");
});

test("stops older than 10 minutes no longer count toward the cap", async () => {
  let clock = 0;
  const restarts = [];
  const failed = [];
  const backendStopped = createCrashRestarts({ now: () => clock, restart: (exit) => restarts.push(exit), fail: (status) => failed.push(status) });
  backendStopped({ exitCode: 1 });
  clock += 6 * 60 * 1000;
  backendStopped({ exitCode: 1 });
  clock += 4 * 60 * 1000; // The first stop is now 10 minutes old.
  backendStopped({ exitCode: 1 });
  assert.equal(restarts.length, 3);
  assert.equal(failed.length, 0);
  backendStopped({ exitCode: 1 });
  assert.equal(failed.length, 1);
});

test("main.js restarts a backend that stopped after it was ready and reports the capped stop in the window", () => {
  const main = fs.readFileSync(path.join(__dirname, "..", "main.js"), "utf8");
  const exitHandler = main.slice(main.indexOf('child.on("exit"'), main.indexOf("function getBackendCommand("));
  assert.match(exitHandler, /backendCrashed\(\{ exitCode: code, signal \}, exitError\)/);
  assert.doesNotMatch(exitHandler.replace(/if \(isSmokeTest\) \{ showBackendCrash\(exitError\); return; \}/, ""), /showBackendCrash\(exitError\)/);
  assert.match(main, /restart: \(exit\) => restartBackendInPlace\("crash", exit\)/);
  const report = main.slice(main.indexOf("function reportBackendCrash("), main.indexOf("function showBackendCrash("));
  assert.match(report, /webContents\.send\(BACKEND_RESTART_CHANNEL, status\)/);
  assert.match(report, /if \(!visibleMainWindow\(\)\) showBackendCrash\(/);
});

// At launch the main window opens before the backend is ready. A backend that then
// doesn't start shows in that window (reason "startup") instead of a separate error
// window, and nothing starts it again by itself.
const mainSource = fs.readFileSync(path.join(__dirname, "..", "main.js"), "utf8");

function fakeWindow({ visible = true, loading = false } = {}) {
  const sent = [];
  return {
    sent,
    visible,
    loading,
    isDestroyed: () => false,
    isVisible() { return this.visible; },
    webContents: {
      isDestroyed: () => false,
      isLoading() { return this.owner.loading; },
      send: (channel, status) => sent.push([channel, status]),
    },
  };
}

function startupContext(mainWindow) {
  if (mainWindow) mainWindow.webContents.owner = mainWindow;
  const context = {
    mainWindow,
    backendStartupFailure: null,
    errorWindows: [],
    logged: [],
    // The errors come from this realm, as main.js's own do from its.
    Error,
    BACKEND_RESTART_CHANNEL,
    backendErrorSummary,
    redactLog,
    applicationLog: { write: (...entry) => context.logged.push(entry) },
    createBackendErrorWindow: (error) => context.errorWindows.push(error),
  };
  vm.createContext(context);
  vm.runInContext(mainSource.slice(mainSource.indexOf("function visibleMainWindow("), mainSource.indexOf("function reportBackendCrash(")), context);
  vm.runInContext(mainSource.slice(mainSource.indexOf("function logBackendFailure("), mainSource.indexOf("function createBackendErrorWindow(")), context);
  return context;
}

test("a backend that doesn't start at launch fails in the open window; with no main window the error window opens", () => {
  const launch = mainSource.slice(mainSource.indexOf("app.whenReady().then("), mainSource.indexOf('app.on("activate"'));
  assert.match(launch, /\n {4}reportBackendStartupFailure\(error\);\n/);
  assert.doesNotMatch(launch, /createBackendErrorWindow\(/);

  const token = "sk-ant-api03-" + "a".repeat(40);
  const error = new Error(`DEBUG gofer.ui: starting\nERROR gofer.ui: The data folder is locked by another Raticode (pid 4242).\nToken ${token}`);
  const window = fakeWindow();
  const shown = startupContext(window);
  shown.reportBackendStartupFailure(error);
  assert.equal(window.sent.length, 1);
  const [channel, status] = window.sent[0];
  assert.equal(channel, BACKEND_RESTART_CHANNEL);
  assert.equal(status.step, "failed");
  assert.equal(status.reason, "startup");
  assert.match(status.message, /^ERROR gofer\.ui: The data folder is locked by another Raticode \(pid 4242\)\./);
  assert.doesNotMatch(status.message, /DEBUG gofer\.ui/, "routine log lines are left out");
  assert.ok(!status.message.includes(token), "the message is redacted");
  assert.deepEqual(shown.errorWindows, [], "no backend error window over the open window");
  assert.equal(shown.logged.length, 1, "the whole error still goes to the app log");
  assert.equal(shown.backendStartupFailure, status, "kept for a page that loads later");

  // A page still loading gets it from its did-finish-load handler (createWindow).
  const loading = fakeWindow({ loading: true });
  const later = startupContext(loading);
  later.reportBackendStartupFailure(error);
  assert.deepEqual(loading.sent, []);
  assert.equal(later.backendStartupFailure.reason, "startup");
  const created = mainSource.slice(mainSource.indexOf("function createWindow("), mainSource.indexOf("function startBackend("));
  assert.match(created, /webContents\.on\("did-finish-load", \(\) => \{\n\s+if \(backendStartupFailure && !window\.isDestroyed\(\)\) window\.webContents\.send\(BACKEND_RESTART_CHANNEL, backendStartupFailure\);/);

  // A window hidden in the tray gets the status too, but isn't on screen to show it.
  const hidden = fakeWindow({ visible: false });
  const tray = startupContext(hidden);
  tray.reportBackendStartupFailure(error);
  assert.equal(hidden.sent.length, 1);
  assert.deepEqual(tray.errorWindows, [error]);

  // No main window: the backend error window opens as before.
  const none = startupContext(undefined);
  none.reportBackendStartupFailure(error);
  assert.deepEqual(none.errorWindows, [error]);
  assert.equal(none.backendStartupFailure, null);
});

test("a start error shows its first lines and its last line, without routine log lines", () => {
  assert.equal(backendErrorSummary("Port 41597 is in use."), "Port 41597 is in use.");
  assert.equal(backendErrorSummary("INFO gofer: a\nDEBUG gofer: b"), "INFO gofer: a\nDEBUG gofer: b", "kept when nothing else is there");
  const traceback = ["Traceback (most recent call last):", ...Array.from({ length: 20 }, (_, index) => `  File "x.py", line ${index}`), "ModuleNotFoundError: No module named 'gofer'"];
  const summary = backendErrorSummary(traceback.join("\n")).split("\n");
  assert.equal(summary.length, 6);
  assert.equal(summary[0], "Traceback (most recent call last):");
  assert.equal(summary.at(-2), "…");
  assert.equal(summary.at(-1), "ModuleNotFoundError: No module named 'gofer'");
  assert.equal(backendErrorSummary("x".repeat(1000)).length, 300);
});

test("Try again after a failed launch restarts the backend behind the window and keeps a new failure in it", async () => {
  const window = fakeWindow();
  window.webContents.owner = window;
  const failure = { step: "failed", reason: "startup", message: "locked" };
  let starts = 0;
  let next = () => Promise.reject(new Error("The data folder is still locked."));
  const errorWindow = { closed: 0, isDestroyed: () => false, close() { this.closed += 1; } };
  const context = {
    mainWindow: window, lastWindowArgs: ["http://127.0.0.1:43124"], backendStartupFailure: failure,
    backendErrorWindow: errorWindow, errorWindows: [], logged: [], Error,
    prepareLifecycle: async () => true, restartBackendKeepingWindow, BACKEND_RESTART_CHANNEL, backendErrorSummary, redactLog,
    stopBackend: async () => {}, removeLegacyAgentBrowserConnection() {}, getGoferDataDir: () => "/data",
    startServicesAndBackend: (port) => { starts += 1; return next(port); },
    workflowShortcuts: { sync: async () => ({}) },
    applicationLog: { write: (...entry) => context.logged.push(entry) },
    createBackendErrorWindow: (error) => context.errorWindows.push(error),
    createWindow() { throw new Error("the window is kept"); },
  };
  vm.createContext(context);
  vm.runInContext(mainSource.slice(mainSource.indexOf("function visibleMainWindow("), mainSource.indexOf("function reportBackendCrash(")), context);
  vm.runInContext(mainSource.slice(mainSource.indexOf("function logBackendFailure("), mainSource.indexOf("function reportBackendStartupFailure(")), context);
  vm.runInContext(mainSource.slice(mainSource.indexOf("async function restartBackend()"), mainSource.indexOf("async function replaceBackendWindow(")), context);

  // The same port fails, then a new port fails: the window shows it and no error window opens.
  await context.restartBackend();
  assert.equal(starts, 2);
  assert.deepEqual(window.sent.map(([, status]) => `${status.step}:${status.reason}`), ["stopping:restart", "starting:restart", "failed:restart"]);
  assert.equal(window.sent.at(-1)[1].message, "The data folder is still locked.");
  assert.deepEqual(context.errorWindows, []);
  const errors = context.logged.filter(([level]) => level === "error");
  assert.equal(errors.length, 1, "the error goes to the app log instead");
  assert.match(errors[0][2], /^Raticode backend did not start: Error: The data folder is still locked\./);
  assert.equal(context.backendStartupFailure, failure);

  // Off screen, a failed restart still opens the backend error window.
  window.visible = false;
  await context.restartBackend();
  assert.equal(context.errorWindows.length, 1);
  window.visible = true;

  next = (port) => Promise.resolve({ apiBaseUrl: `http://127.0.0.1:${port}`, apiToken: "token" });
  window.sent.length = 0;
  await context.restartBackend();
  assert.equal(window.sent.at(-1)[1].step, "ready");
  assert.equal(context.backendStartupFailure, null, "a reload no longer shows the launch failure");
  assert.equal(errorWindow.closed, 1, "an open backend error window closes once the backend is ready");
  // Services that didn't start at launch start with it.
  assert.match(mainSource, /start: \(port\) => \(backendReady = startServicesAndBackend\(port\)\)/);
  assert.match(mainSource, /backendReady = shellPathReady\.then\(\(\) => startServicesAndBackend\(backendPort\)\)/);
});
