// Raticode's tray (background-tray.cjs): what needs you, Open what needs you, Pause all
// triggers from the backend's pause endpoint, Open Raticode and Quit, rebuilt only when
// the count or the pause changes.
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const { createTray } = require("../background-tray.cjs");

const read = (name) => fs.readFileSync(path.join(__dirname, "..", name), "utf8");
const PAUSE = "/api/rattish/triggers/pause";

function fakeTimers() {
  const pending = new Set();
  return {
    pending,
    setTimeout(callback, delay) { const timer = { callback, delay }; pending.add(timer); return timer; },
    clearTimeout(timer) { pending.delete(timer); },
  };
}

// A backend that answers the pause endpoint, or can't be reached while `reachable` is false.
function fakeBackend(paused = false) {
  const backend = { paused, reachable: true, failPost: false, calls: [] };
  backend.request = async (method, requestPath, body) => {
    backend.calls.push(body === undefined ? [method, requestPath] : [method, requestPath, body]);
    if (!backend.reachable) throw new Error("Raticode's backend isn't ready yet. Try again in a moment.");
    if (method === "POST") {
      if (backend.failPost) throw new Error("The backend answered 500.");
      backend.paused = body.paused;
    }
    return { pause: { paused: backend.paused, pausedAt: backend.paused ? "2026-11-28T12:00:00Z" : null }, triggers: 3, enabled: 2 };
  };
  return backend;
}

function fakeWindow({ loading = false } = {}) {
  const sent = [];
  const once = {};
  return {
    sent,
    once,
    isDestroyed: () => false,
    webContents: {
      isDestroyed: () => false,
      isLoading: () => loading,
      send: (channel, payload) => sent.push([channel, payload]),
      once: (name, callback) => { once[name] = callback; },
    },
  };
}

function harness({ paused = false, window = fakeWindow() } = {}) {
  const menus = [];
  const tooltips = [];
  const handlers = {};
  const counts = { shown: 0, quit: 0 };
  class Tray {
    setToolTip(text) { tooltips.push(text); }
    setContextMenu(menu) { menus.push(menu); }
    on(name, callback) { handlers[name] = callback; }
  }
  const Menu = { buildFromTemplate: (template) => ({ template }) };
  const backend = fakeBackend(paused);
  const timers = fakeTimers();
  const logs = [];
  const tray = createTray({
    Tray, Menu, image: {}, request: backend.request, timers,
    showWindow: () => { counts.shown += 1; }, getWindow: () => window, quit: () => { counts.quit += 1; },
    log: (message) => logs.push(message),
  });
  const settle = () => new Promise((resolve) => setImmediate(resolve));
  const menu = () => menus.at(-1).template;
  const item = (label) => menu().find((entry) => entry.label?.startsWith(label));
  return { tray, menus, tooltips, handlers, counts, backend, timers, logs, settle, menu, item, window };
}

const shape = (template) => template.map((entry) => entry.type === "separator" ? "---"
  : `${entry.label}${entry.type === "checkbox" ? ` [${entry.checked ? "x" : " "}]` : ""}${entry.enabled === false ? " (disabled)" : ""}`);

test("the tray menu reads what needs you, Open what needs you, Pause all triggers, Open Raticode and Quit, in that order", async () => {
  const { tray, settle, menu, backend } = harness({ paused: true });
  tray.setNeedsYou(2);
  await settle();
  assert.deepEqual(backend.calls, [["GET", PAUSE]], "the checked state comes from the pause endpoint");
  assert.deepEqual(shape(menu()), [
    "2 things need you (disabled)",
    "Open what needs you",
    "---",
    "Pause all triggers [x]",
    "---",
    "Open Raticode",
    "---",
    "Quit Raticode and stop background work",
  ]);
  tray.setNeedsYou(1);
  assert.equal(menu()[0].label, "1 thing needs you");
  tray.setNeedsYou(0);
  assert.equal(menu()[0].label, "Nothing needs you");
});

test("clicking Pause all triggers posts paused true to the endpoint Workflow runs uses, and the menu shows it checked", async () => {
  const { item, settle, backend } = harness({ paused: false });
  await settle();
  assert.equal(item("Pause all triggers").checked, false);
  item("Pause all triggers").click();
  await settle();
  assert.deepEqual(backend.calls.at(-1), ["POST", PAUSE, { paused: true }]);
  assert.equal(item("Pause all triggers").checked, true);
  item("Pause all triggers").click();
  await settle();
  assert.deepEqual(backend.calls.at(-1), ["POST", PAUSE, { paused: false }]);
  assert.equal(item("Pause all triggers").checked, false);
});

test("clicking Open what needs you shows the window and tells the page to open Rem's home on Needs you", async () => {
  const { item, settle, counts, window } = harness();
  await settle();
  item("Open what needs you").click();
  assert.equal(counts.shown, 1);
  assert.deepEqual(window.sent, [["gofer:browser-command", { action: "rem-needs-you" }]]);

  // A window still loading gets it once the page is there.
  const loading = harness({ window: fakeWindow({ loading: true }) });
  await loading.settle();
  loading.item("Open what needs you").click();
  assert.deepEqual(loading.window.sent, []);
  loading.window.once["did-finish-load"]();
  assert.deepEqual(loading.window.sent, [["gofer:browser-command", { action: "rem-needs-you" }]]);
});

test("Open Raticode, Quit and a click on the icon still do what they did", async () => {
  const { item, handlers, counts, settle } = harness();
  await settle();
  item("Open Raticode").click();
  handlers.click();
  handlers["double-click"]();
  item("Quit Raticode").click();
  assert.deepEqual(counts, { shown: 3, quit: 1 });
});

test("the tooltip says how many things need you, and listening for Rem wins while dictating", async () => {
  const { tray, tooltips, settle } = harness();
  await settle();
  assert.equal(tooltips.at(-1), "Raticode · running in background");
  tray.setNeedsYou(2);
  assert.equal(tooltips.at(-1), "Raticode · 2 things need you");
  tray.setListening(true);
  assert.equal(tooltips.at(-1), "Raticode · listening for Rem");
  tray.setNeedsYou(3);
  assert.equal(tooltips.at(-1), "Raticode · listening for Rem");
  tray.setListening(false);
  assert.equal(tooltips.at(-1), "Raticode · 3 things need you");
  tray.setNeedsYou(0);
  assert.equal(tooltips.at(-1), "Raticode · running in background");
});

test("the menu is rebuilt only when the count or the pause changes", async () => {
  const { tray, menus, settle, backend } = harness();
  await settle();
  const built = menus.length;
  tray.setNeedsYou(0);
  tray.setListening(true);
  tray.setListening(false);
  await tray.refreshPause();
  assert.equal(menus.length, built, "same count and pause: no new menu");
  tray.setNeedsYou(2);
  tray.setNeedsYou("2");
  assert.equal(menus.length, built + 1);
  backend.paused = true;
  await tray.refreshPause();
  assert.equal(menus.length, built + 2);
  await tray.refreshPause();
  assert.equal(menus.length, built + 2);
});

test("while the backend can't be reached the pause item is disabled and says Raticode isn't ready", async () => {
  const { tray, item, settle, backend, timers } = harness();
  // Before the first answer, and whenever the backend is down.
  assert.equal(item("Pause all triggers").label, "Pause all triggers (Raticode isn't ready)");
  await settle();
  assert.equal(item("Pause all triggers").label, "Pause all triggers");
  backend.reachable = false;
  await tray.refreshPause();
  const pause = item("Pause all triggers");
  assert.equal(pause.label, "Pause all triggers (Raticode isn't ready)");
  assert.equal(pause.enabled, false);
  assert.equal(pause.click, undefined);
  // Not ready, the tray asks again soon; ready, every 15 seconds like Workflow runs.
  assert.deepEqual([...timers.pending].map((timer) => timer.delay), [2000]);
  backend.reachable = true;
  [...timers.pending][0].callback();
  await settle();
  assert.equal(item("Pause all triggers").label, "Pause all triggers");
  assert.deepEqual([...timers.pending].map((timer) => timer.delay), [15000]);
  tray.dispose();
  assert.equal(timers.pending.size, 0);
});

test("a pause the backend refuses is read again and the checkbox goes back", async () => {
  const { item, menus, settle, backend, logs } = harness({ paused: false });
  await settle();
  backend.failPost = true;
  const built = menus.length;
  item("Pause all triggers").click();
  await settle();
  assert.deepEqual(backend.calls.slice(-2), [["POST", PAUSE, { paused: true }], ["GET", PAUSE]]);
  assert.equal(menus.length, built + 1, "redrawn, since the menu flipped its own checkbox");
  assert.equal(item("Pause all triggers").checked, false);
  assert.match(logs[0], /couldn't pause triggers: The backend answered 500/);
});

test("main builds the tray from background-tray.cjs and feeds it the app icon's count and dictation", () => {
  const main = read("main.js");
  assert.match(main, /backgroundTray = createTray\(\{[\s\S]*?request: backendRequest, showWindow: showMainWindow, getWindow: \(\) => mainWindow/);
  assert.match(main, /updateAppBadge: \(_event, \{ count, show \} = \{\}\) => \{\s*\/\/[^\n]*\n\s*backgroundTray\?\.setNeedsYou\(count\);/);
  assert.match(main, /onListening: \(listening\) => backgroundTray\?\.setListening\(listening\)/);
  assert.doesNotMatch(main, /setToolTip\(/, "only background-tray.cjs sets the tooltip");
  assert.match(read("../src/pages/App.jsx"), /command\?\.action === "rem-needs-you"\) openRemNeedsYouRef\.current\?\.\(\)/);
});
