const assert = require("node:assert/strict");
const { EventEmitter } = require("node:events");
const Module = require("node:module");
const test = require("node:test");

const PRELOAD_PATH = require.resolve("../preload.cjs");

// Load the real preload with a stand-in electron module. Its ipcRenderer is an
// EventEmitter, as Electron's is, so listenerCount shows what the preload added.
function loadPreload(t) {
  const ipcRenderer = new EventEmitter();
  ipcRenderer.invoke = async () => null;
  ipcRenderer.send = () => {};
  ipcRenderer.sendSync = () => null;
  const exposed = {};
  const electron = {
    contextBridge: { exposeInMainWorld: (name, value) => { exposed[name] = value; } },
    ipcRenderer,
    webFrame: {},
    webUtils: {},
  };
  // The unit tests share one process, and several leave a plain `window` object behind.
  // The preload adds error listeners to `window`, so it gets a window of its own here.
  const windowListeners = [];
  const ownWindow = { addEventListener: (type) => windowListeners.push(type) };
  const hadWindow = Object.hasOwn(globalThis, "window");
  const previousWindow = globalThis.window;
  globalThis.window = ownWindow;
  const originalLoad = Module._load;
  t.mock.method(Module, "_load", function load(request, ...rest) {
    return request === "electron" ? electron : originalLoad.call(this, request, ...rest);
  });
  delete require.cache[PRELOAD_PATH];
  try {
    require(PRELOAD_PATH);
  } finally {
    delete require.cache[PRELOAD_PATH];
    t.mock.restoreAll();
    if (hadWindow) globalThis.window = previousWindow;
    else delete globalThis.window;
  }
  return { exposed, ipcRenderer, windowListeners };
}

test("the preload loads beside a plain window another test left behind, and puts it back", (t) => {
  const hadWindow = Object.hasOwn(globalThis, "window");
  const previousWindow = globalThis.window;
  const leftBehind = { goferApiBaseUrl: "http://127.0.0.1:8765" };
  globalThis.window = leftBehind;
  try {
    const { exposed, windowListeners } = loadPreload(t);
    assert.equal(typeof exposed.goferBrowser.onState, "function");
    assert.deepEqual(windowListeners, ["error", "unhandledrejection"]);
    assert.equal(globalThis.window, leftBehind);
  } finally {
    if (hadWindow) globalThis.window = previousWindow;
    else delete globalThis.window;
  }
});

test("twenty browser-state subscribers share one ipcRenderer listener and each gets every event", (t) => {
  const { exposed, ipcRenderer } = loadPreload(t);
  const channel = "gofer:browser-state";
  const received = Array.from({ length: 20 }, () => []);
  const unsubscribes = received.map((events) => exposed.goferBrowser.onState((payload) => events.push(payload)));

  assert.equal(ipcRenderer.listenerCount(channel), 1);

  ipcRenderer.emit(channel, {}, { id: "tab-1" });
  ipcRenderer.emit(channel, {}, { id: "tab-2" });
  for (const events of received) assert.deepEqual(events, [{ id: "tab-1" }, { id: "tab-2" }]);

  unsubscribes.slice(0, 19).forEach((unsubscribe) => unsubscribe());
  assert.equal(ipcRenderer.listenerCount(channel), 1);
  unsubscribes[19]();
  unsubscribes[19]();
  assert.equal(ipcRenderer.listenerCount(channel), 0);

  ipcRenderer.emit(channel, {}, { id: "tab-3" });
  for (const events of received) assert.equal(events.length, 2);

  // The channel comes back when a new tab subscribes after the last one left.
  const late = [];
  const unsubscribeLate = exposed.goferBrowser.onState((payload) => late.push(payload));
  assert.equal(ipcRenderer.listenerCount(channel), 1);
  ipcRenderer.emit(channel, {}, { id: "tab-4" });
  assert.deepEqual(late, [{ id: "tab-4" }]);
  unsubscribeLate();
  assert.equal(ipcRenderer.listenerCount(channel), 0);
});

test("a throwing browser-state subscriber doesn't stop the others from getting the event", (t) => {
  const { exposed, ipcRenderer } = loadPreload(t);
  const channel = "gofer:browser-state";
  const failure = new Error("tab filter broke");
  const reported = [];
  t.mock.method(console, "error", (...args) => reported.push(args));
  const before = [];
  const after = [];
  const unsubscribes = [
    exposed.goferBrowser.onState((payload) => before.push(payload)),
    exposed.goferBrowser.onState(() => { throw failure; }),
    exposed.goferBrowser.onState((payload) => after.push(payload)),
  ];

  assert.doesNotThrow(() => ipcRenderer.emit(channel, {}, { id: "tab-1" }));
  assert.deepEqual(before, [{ id: "tab-1" }]);
  assert.deepEqual(after, [{ id: "tab-1" }]);
  assert.equal(reported.length, 1);
  assert.equal(reported[0].at(-1), failure);

  unsubscribes.forEach((unsubscribe) => unsubscribe());
  assert.equal(ipcRenderer.listenerCount(channel), 0);
});

test("each browser and terminal channel keeps its own single listener", (t) => {
  const { exposed, ipcRenderer } = loadPreload(t);
  const subscriptions = [
    ["gofer:browser-command", exposed.goferBrowser.onCommand],
    ["gofer:browser-downloads", exposed.goferBrowser.onDownloads],
    ["gofer:terminal-data", exposed.goferTerminal.onData],
  ];
  const unsubscribes = [];
  const received = new Map(subscriptions.map(([channel]) => [channel, []]));
  for (const [channel, subscribe] of subscriptions) {
    for (let index = 0; index < 12; index += 1) {
      unsubscribes.push(subscribe((payload) => received.get(channel).push(payload)));
    }
    assert.equal(ipcRenderer.listenerCount(channel), 1, channel);
  }

  ipcRenderer.emit("gofer:browser-command", {}, { action: "reload" });
  assert.equal(received.get("gofer:browser-command").length, 12);
  assert.equal(received.get("gofer:browser-downloads").length, 0);
  assert.equal(received.get("gofer:terminal-data").length, 0);

  // A tab that closes while an event is being handed out doesn't get that event.
  const order = [];
  let unsubscribeSecond = () => {};
  const unsubscribeFirst = exposed.goferBrowser.onMedia(() => { order.push("first"); unsubscribeSecond(); });
  unsubscribeSecond = exposed.goferBrowser.onMedia(() => order.push("second"));
  ipcRenderer.emit("gofer:browser-media", {}, {});
  assert.deepEqual(order, ["first"]);
  unsubscribeFirst();
  assert.equal(ipcRenderer.listenerCount("gofer:browser-media"), 0);

  // The same function subscribed twice runs twice, and each unsubscribe drops one.
  const calls = [];
  const callback = () => calls.push(1);
  const unsubscribeOnce = exposed.goferBrowser.onOpenTab(callback);
  const unsubscribeTwice = exposed.goferBrowser.onOpenTab(callback);
  ipcRenderer.emit("gofer:browser-open-tab", {}, {});
  assert.equal(calls.length, 2);
  unsubscribeOnce();
  ipcRenderer.emit("gofer:browser-open-tab", {}, {});
  assert.equal(calls.length, 3);
  unsubscribeTwice();
  assert.equal(ipcRenderer.listenerCount("gofer:browser-open-tab"), 0);

  assert.equal(exposed.goferBrowser.onState(null)(), undefined);
  assert.equal(ipcRenderer.listenerCount("gofer:browser-state"), 0);

  unsubscribes.forEach((unsubscribe) => unsubscribe());
  for (const [channel] of subscriptions) assert.equal(ipcRenderer.listenerCount(channel), 0, channel);
});

test("a backend failure sent before the page subscribed reaches its first subscriber; a later ready clears it", (t) => {
  const { exposed, ipcRenderer } = loadPreload(t);
  const channel = "gofer:backend-restart";
  const failure = { step: "failed", reason: "startup", message: "The data folder is locked." };
  // A backend that didn't start at launch is reported while the app may still be mounting.
  ipcRenderer.emit(channel, {}, failure);
  const early = [];
  const unsubscribe = exposed.goferDesktop.onBackendRestart((status) => early.push(status));
  assert.deepEqual(early, [failure]);
  ipcRenderer.emit(channel, {}, { step: "starting", reason: "restart" });
  ipcRenderer.emit(channel, {}, { step: "ready", reason: "restart" });
  assert.deepEqual(early.map((status) => status.step), ["failed", "starting", "ready"]);
  unsubscribe();

  const late = [];
  exposed.goferDesktop.onBackendRestart((status) => late.push(status))();
  assert.deepEqual(late, [], "nothing is handed over once the backend is ready");
  // An in-progress step isn't kept either; only a failure waits for the page.
  ipcRenderer.emit(channel, {}, { step: "stopping", reason: "restart" });
  exposed.goferDesktop.onBackendRestart((status) => late.push(status))();
  assert.deepEqual(late, []);
});
