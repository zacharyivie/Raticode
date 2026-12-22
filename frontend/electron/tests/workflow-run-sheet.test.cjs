// The workflow Run sheet window (workflow-run-sheet.cjs): where it opens, how its window
// is locked down, which actions it accepts and from whom, and how one sheet replaces
// another. BrowserWindow, ipcMain and screen are fakes, so no window opens.
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { EventEmitter } = require("node:events");

const {
  ACTION_CHANNEL,
  SHEET_SIZE,
  STATE_CHANNEL,
  createRunSheet,
  placement,
} = require("../workflow-run-sheet.cjs");

const electronDir = path.join(__dirname, "..");
const read = (name) => fs.readFileSync(path.join(electronDir, name), "utf8");

function fakeScreen(workArea = { x: 1920, y: 0, width: 2560, height: 1440 }) {
  const calls = [];
  return {
    calls,
    getCursorScreenPoint: () => ({ x: 2000, y: 300 }),
    getDisplayNearestPoint(point) {
      calls.push(point);
      return { workArea };
    },
  };
}

function fakeElectron({ loading = false } = {}) {
  const windows = [];
  class BrowserWindow extends EventEmitter {
    constructor(options) {
      super();
      this.options = options;
      this.destroyed = false;
      this.shown = 0;
      this.focused = 0;
      this.titles = [];
      this.loaded = [];
      this.openHandler = null;
      this.webContents = new EventEmitter();
      this.webContents.sent = [];
      this.webContents.loading = loading;
      this.webContents.send = (channel, payload) => this.webContents.sent.push([channel, payload]);
      this.webContents.isLoading = () => this.webContents.loading;
      this.webContents.setWindowOpenHandler = (handler) => { this.openHandler = handler; };
      windows.push(this);
    }
    isDestroyed() { return this.destroyed; }
    // Electron sends "closed" later; tests emit it themselves when they need it.
    destroy() { this.destroyed = true; }
    show() { this.shown += 1; }
    focus() { this.focused += 1; }
    setTitle(title) { this.titles.push(title); }
    setAlwaysOnTop(flag, level) { this.alwaysOnTop = [flag, level]; }
    setMenuBarVisibility(visible) { this.menuBar = visible; }
    loadFile(file) { this.loaded.push(file); return Promise.resolve(); }
  }
  const ipcMain = new EventEmitter();
  return { BrowserWindow, ipcMain, windows };
}

function setup({ loading = false, quitting } = {}) {
  const electron = fakeElectron({ loading });
  const screen = fakeScreen();
  const sheet = createRunSheet({
    BrowserWindow: electron.BrowserWindow,
    screen,
    ipcMain: electron.ipcMain,
    pagePath: "/app/workflow-run-sheet.html",
    preloadPath: "/app/workflow-run-sheet-preload.cjs",
    ...(quitting ? { quitting } : {}),
  });
  const handlers = () => {
    const calls = { run: [], cancel: 0, focus: 0 };
    return {
      calls,
      onRun: (text) => { calls.run.push(text); },
      onCancel: () => { calls.cancel += 1; },
      onFocus: () => { calls.focus += 1; },
    };
  };
  // What a page would send: an ipcMain event whose sender is that page's webContents.
  const act = (sender, request) => electron.ipcMain.emit(ACTION_CHANNEL, { sender }, request);
  return { ...electron, screen, sheet, handlers, act };
}

const stateA = { id: "aaaaaaaaaaa1", workflowName: "Summarise", text: "hello", busy: false };
const stateB = { id: "bbbbbbbbbbb2", workflowName: "Translate", text: "bonjour", busy: false };

test("placement centres the sheet on the work area of the display under the cursor", () => {
  const screen = fakeScreen({ x: 1920, y: 0, width: 2560, height: 1440 });
  assert.deepEqual(placement(screen), {
    x: Math.round(1920 + (2560 - SHEET_SIZE.width) / 2),
    y: Math.round((1440 - SHEET_SIZE.height) / 3),
  });
  assert.deepEqual(screen.calls, [{ x: 2000, y: 300 }]);
  // A short work area still keeps the sheet 24 pixels below its top.
  assert.deepEqual(placement(fakeScreen({ x: 0, y: 30, width: 800, height: 420 })), { x: 140, y: 54 });
});

test("placement returns no position when the screen can't be read", () => {
  const screen = { getCursorScreenPoint() { throw new Error("no display yet"); } };
  assert.deepEqual(placement(screen), {});
});

test("the sheet window is sandboxed, isolated and has no Node", () => {
  const { sheet, windows, handlers } = setup();
  sheet.open(stateA, handlers());
  assert.equal(windows.length, 1);
  const { options } = windows[0];
  assert.equal(options.width, SHEET_SIZE.width);
  assert.equal(options.height, SHEET_SIZE.height);
  assert.equal(options.show, false);
  assert.equal(options.webPreferences.sandbox, true);
  assert.equal(options.webPreferences.contextIsolation, true);
  assert.equal(options.webPreferences.nodeIntegration, false);
  assert.equal(options.webPreferences.preload, "/app/workflow-run-sheet-preload.cjs");
  assert.deepEqual(windows[0].loaded, ["/app/workflow-run-sheet.html"]);
  assert.equal(windows[0].titles.at(-1), "Run Summarise – Raticode");
});

test("the sheet can't open new windows or navigate away", () => {
  const { sheet, windows, handlers } = setup();
  sheet.open(stateA, handlers());
  const [window] = windows;
  assert.deepEqual(window.openHandler({ url: "https://example.com/" }), { action: "deny" });
  let prevented = false;
  window.webContents.emit("will-navigate", { preventDefault: () => { prevented = true; } }, "https://example.com/");
  assert.equal(prevented, true);
});

test("the sheet's state reaches the page once it has loaded", () => {
  const { sheet, windows, handlers } = setup();
  sheet.open(stateA, handlers());
  const [window] = windows;
  window.emit("ready-to-show");
  assert.deepEqual(window.webContents.sent, [[STATE_CHANNEL, stateA]]);
  assert.equal(window.shown, 1);
  assert.equal(window.focused, 1);
  sheet.update({ busy: true });
  assert.deepEqual(window.webContents.sent.at(-1), [STATE_CHANNEL, { ...stateA, busy: true }]);
});

test("a run from any page but the sheet's own is ignored", () => {
  const { sheet, windows, handlers, act } = setup();
  const own = handlers();
  sheet.open(stateA, own);
  act(new EventEmitter(), { action: "run", text: "from somewhere else" });
  act({}, { action: "cancel" });
  act(undefined, { action: "run", text: "no sender" });
  assert.deepEqual(own.calls.run, []);
  assert.equal(own.calls.cancel, 0);
  act(windows[0].webContents, { action: "run", text: "mine" });
  assert.deepEqual(own.calls.run, ["mine"]);
});

test("a run with text that isn't a string runs with empty text", () => {
  const { sheet, windows, handlers, act } = setup();
  const own = handlers();
  sheet.open(stateA, own);
  act(windows[0].webContents, { action: "run", text: { toString: () => "sneaky" } });
  act(windows[0].webContents, { action: "run" });
  assert.deepEqual(own.calls.run, ["", ""]);
});

test("a run while the sheet is busy is ignored", () => {
  const { sheet, windows, handlers, act } = setup();
  const own = handlers();
  sheet.open({ ...stateA, busy: true }, own);
  act(windows[0].webContents, { action: "run", text: "twice" });
  assert.deepEqual(own.calls.run, []);
  sheet.update({ busy: false });
  act(windows[0].webContents, { action: "run", text: "once" });
  assert.deepEqual(own.calls.run, ["once"]);
});

test("cancel calls onCancel, and unknown or missing requests do nothing", () => {
  const { sheet, windows, handlers, act } = setup();
  const own = handlers();
  sheet.open(stateA, own);
  const sender = windows[0].webContents;
  act(sender, { action: "cancel" });
  assert.equal(own.calls.cancel, 1);
  assert.doesNotThrow(() => act(sender, null));
  assert.doesNotThrow(() => act(sender, undefined));
  assert.doesNotThrow(() => act(sender, "run"));
  act(sender, { action: "close" });
  assert.deepEqual(own.calls.run, []);
  assert.equal(own.calls.cancel, 1);
});

test("a failed run doesn't become an unhandled rejection", async () => {
  const { sheet, windows, act } = setup();
  const unhandled = [];
  const listener = (reason) => unhandled.push(reason);
  process.on("unhandledRejection", listener);
  try {
    let ran = 0;
    sheet.open(stateA, {
      onRun: () => { ran += 1; return Promise.reject(new Error("backend went away")); },
      onCancel: () => {},
    });
    act(windows[0].webContents, { action: "run", text: "go" });
    assert.equal(ran, 1);
    await new Promise((resolve) => setImmediate(resolve));
    await new Promise((resolve) => setTimeout(resolve, 10));
  } finally {
    process.off("unhandledRejection", listener);
  }
  assert.deepEqual(unhandled, []);
});

test("a second open reuses the window for the new workflow", () => {
  const { sheet, windows, handlers, act } = setup();
  const first = handlers();
  const second = handlers();
  sheet.open(stateA, first);
  windows[0].emit("ready-to-show");
  assert.equal(sheet.isOpen(stateA.id), true);
  sheet.open(stateB, second);
  assert.equal(windows.length, 1);
  assert.equal(windows[0].titles.at(-1), "Run Translate – Raticode");
  assert.deepEqual(windows[0].webContents.sent.at(-1), [STATE_CHANNEL, stateB]);
  assert.equal(windows[0].shown, 2);
  assert.equal(sheet.isOpen(stateA.id), false);
  assert.equal(sheet.isOpen(stateB.id), true);
  act(windows[0].webContents, { action: "run", text: "for B" });
  assert.deepEqual(first.calls.run, []);
  assert.deepEqual(second.calls.run, ["for B"]);
});

test("the old window's late closed event doesn't clear the new sheet", () => {
  const { sheet, windows, handlers, act } = setup();
  sheet.open(stateA, handlers());
  sheet.close();
  const second = handlers();
  sheet.open(stateB, second);
  assert.equal(windows.length, 2);
  windows[0].emit("closed");
  windows[0].emit("focus");
  assert.equal(sheet.isOpen(stateB.id), true);
  assert.equal(second.calls.focus, 0);
  act(windows[1].webContents, { action: "run", text: "still here" });
  assert.deepEqual(second.calls.run, ["still here"]);
  // The new window's own closed event does clear it.
  windows[1].emit("closed");
  assert.equal(sheet.isOpen(stateB.id), false);
});

test("update while the page is still loading sends nothing", () => {
  const { sheet, windows, handlers } = setup({ loading: true });
  sheet.open(stateA, handlers());
  const [window] = windows;
  window.emit("ready-to-show");
  sheet.update({ busy: true });
  assert.deepEqual(window.webContents.sent, []);
  window.webContents.loading = false;
  window.webContents.emit("did-finish-load");
  assert.deepEqual(window.webContents.sent, [[STATE_CHANNEL, { ...stateA, busy: true }]]);
});

test("open while the app is quitting makes no window", () => {
  const { sheet, windows, handlers } = setup({ quitting: () => true });
  sheet.open(stateA, handlers());
  assert.equal(windows.length, 0);
  assert.equal(sheet.isOpen(stateA.id), false);
  assert.doesNotThrow(() => sheet.update({ busy: true }));
  assert.doesNotThrow(() => sheet.focus());
});

test("actions after close are ignored", () => {
  const { sheet, windows, handlers, act } = setup();
  const own = handlers();
  sheet.open(stateA, own);
  const [window] = windows;
  sheet.close();
  assert.equal(window.destroyed, true);
  assert.equal(sheet.isOpen(stateA.id), false);
  act(window.webContents, { action: "run", text: "too late" });
  act(window.webContents, { action: "cancel" });
  assert.deepEqual(own.calls.run, []);
  assert.equal(own.calls.cancel, 0);
  sheet.update({ busy: true });
  assert.deepEqual(window.webContents.sent, []);
  assert.doesNotThrow(() => sheet.close());
});

// These need a browser to run, so they stay checks on the source.
test("the Run sheet page shows text safely and Enter runs it", () => {
  const html = read("workflow-run-sheet.html");
  assert.match(html, /Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'self'"/);
  const script = read("workflow-run-sheet.js");
  assert.doesNotMatch(script, /innerHTML|insertAdjacentHTML|outerHTML/);
  assert.match(script, /event\.key === "Enter" && !event\.shiftKey/);
  const preload = read("workflow-run-sheet-preload.cjs");
  assert.deepEqual([...preload.matchAll(/action: "(\w+)"/g)].map((match) => match[1]), ["run", "cancel"]);
  assert.match(preload, new RegExp(`"${STATE_CHANNEL}"`));
  assert.match(preload, new RegExp(`"${ACTION_CHANNEL}"`));
});
