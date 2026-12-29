// Rem's drawings (computer_point's annotations): what Rem may ask for, how it maps onto
// the screen and its displays, and when the drawings go. computer-annotations.cjs checks
// them; computer-control.cjs hands them to the overlay and clears them.
const test = require("node:test");
const assert = require("node:assert/strict");
const { LINGER_MS, MAX_ANNOTATIONS, drawingRequest, drawingScenes, normalizeAnnotations, sceneBoxes } = require("../computer-annotations.cjs");
const { createComputerControl } = require("../computer-control.cjs");
const { createOverlay } = require("../computer-desktop.cjs");
const { drawingShape } = require("../computer-overlay-shape.cjs");

const OWNER = "a".repeat(32);

// A 1000 × 500 screen seen at full size: given pixels are native pixels.
const SCREEN = { width: 1000, height: 500 };
const convert = {
  point(x, y) {
    if (x < 0 || y < 0 || x >= SCREEN.width || y >= SCREEN.height) throw new Error("That point is off the screen.");
    return { x: Math.round(x), y: Math.round(y) };
  },
  corner: (x, y) => ({ x: Math.min(SCREEN.width, Math.round(x)), y: Math.min(SCREEN.height, Math.round(y)) }),
  scale: () => 1,
};
const normalize = (items) => normalizeAnnotations(items, convert);

test("computer_point draws, clears or marks, but never mixes them", () => {
  assert.equal(drawingRequest({ action: "point", x: 1, y: 2 }), null);
  assert.deepEqual(drawingRequest({ clear: true }), { clear: true });
  const box = { type: "box", x: 1, y: 2, width: 3, height: 4 };
  assert.deepEqual(drawingRequest({ annotations: [box] }), { annotations: [box], seconds: 20 });
  assert.equal(drawingRequest({ annotations: [box], seconds: 120 }).seconds, 120);
  for (const [request, message] of [
    [{ annotations: [box], x: 4, y: 5 }, /without x, y/],
    [{ annotations: [box], marks: [] }, /without marks/],
    [{ clear: true, annotations: [box] }, /by itself/],
    [{ clear: false }, /by itself/],
    [{ clear: true, seconds: 5 }, /by itself/],
    [{ annotations: [] }, /1 to 12/],
    [{ annotations: Array(MAX_ANNOTATIONS + 1).fill(box) }, /1 to 12/],
    [{ annotations: "box" }, /1 to 12/],
    [{ annotations: [box], seconds: 1 }, /2 to 120 seconds/],
    [{ annotations: [box], seconds: 600 }, /2 to 120 seconds/],
    [{ x: 1, y: 2, seconds: 5 }, /seconds goes with annotations/],
  ]) assert.throws(() => drawingRequest(request), message, JSON.stringify(request));
});

test("drawings stay on the screen: points outside are refused and boxes end at its edge", () => {
  assert.throws(() => normalize([{ type: "arrow", x: 1000, y: 10 }]), /off the screen/);
  assert.throws(() => normalize([{ type: "box", x: -5, y: 10, width: 50, height: 50 }]), /off the screen/);
  const [box] = normalize([{ type: "box", x: 900, y: 400, width: 5000, height: 5000 }]);
  assert.deepEqual([box.x, box.y, box.width, box.height], [900, 400, 100, 100]);
  assert.throws(() => normalize([{ type: "box", x: 10, y: 10, width: 2, height: 50 }]), /too small/);
  assert.throws(() => normalize([{ type: "box", x: 10, y: 10, width: 0, height: 50 }]), /positive width/);
  assert.throws(() => normalize([{ type: "box", x: 10, y: 10 }]), /numeric width/);
  assert.throws(() => normalize([{ type: "circle", x: 10, y: 10, radius: 1 }]), /radius/);
  assert.throws(() => normalize([{ type: "arrow", x: 10, y: 10, fromX: 2000, fromY: 10 }]), /off the screen/);
  assert.throws(() => normalize([{ type: "arrow", x: Number.NaN, y: 10 }]), /numeric x/);
  // An arrow given its target's box keeps the box, which the page stops outside.
  const [arrow] = normalize([{ type: "arrow", x: 800, y: 400, width: 110, height: 36 }]);
  assert.deepEqual([arrow.x, arrow.y, arrow.width, arrow.height], [800, 400, 110, 36]);
  assert.throws(() => normalize([{ type: "arrow", x: 800, y: 400, width: 110 }]), /numeric height/);
  assert.throws(() => normalize([{ type: "arrow", x: 800, y: 400, width: -4, height: 10 }]), /positive width/);
  assert.throws(() => normalize([{ type: "arrow", x: 1200, y: 400, width: 10, height: 10 }]), /off the screen/);
});

test("each drawing takes only its own fields, one spotlight, known colors and short labels", () => {
  assert.throws(() => normalize([{ type: "pen", x: 1, y: 1 }]), /needs a type/);
  assert.throws(() => normalize([{ type: "arrow", x: 1, y: 1, radius: 4 }]), /arrow doesn.t take radius/);
  assert.throws(() => normalize([{ type: "step", x: 1, y: 1, onClick: "x" }]), /doesn't take onClick/);
  assert.throws(() => normalize([{ type: "circle", x: 1, y: 1, color: "#000" }]), /colors: cyan/);
  assert.throws(() => normalize([{ type: "callout", x: 1, y: 1, label: "   " }]), /callout needs a label/);
  assert.throws(() => normalize([{ type: "step", x: 1, y: 1, number: 100 }]), /1 to 99/);
  assert.throws(() => normalize([{ type: "box", x: 1, y: 1, width: 9, height: 9, label: 4 }]), /must be text/);
  const spotlight = { type: "spotlight", x: 10, y: 10, width: 50, height: 50 };
  assert.throws(() => normalize([spotlight, spotlight]), /one spotlight/);
  const long = "Click here ".repeat(20);
  const items = normalizeAnnotations([
    { type: "step", x: 10, y: 10 },
    { type: "step", x: 20, y: 10, label: long },
    { type: "step", x: 30, y: 10, number: 7 },
    { type: "callout", x: 40, y: 10, label: "Width‮\nhere" },
  ], { ...convert, text: (value) => value.replace(/[‮]/g, "") });
  assert.deepEqual(items.map((item) => item.number), [1, 2, 7, undefined]);
  assert.equal([...items[1].label].length, 80);
  assert.ok(items[1].label.endsWith("…"));
  assert.equal(items[3].label, "Width here");
  assert.deepEqual(items.map((item) => item.color), ["cyan", "cyan", "cyan", "cyan"]);
  assert.equal(normalize([{ type: "arrow", x: 1, y: 1 }])[0].color, "pink");
  assert.equal(normalize([{ type: "box", x: 1, y: 1, width: 9, height: 9 }])[0].color, "yellow");
});

// Two side by side displays at scale 2: native pixels halve into DIPs.
function twoDisplays() {
  const displays = [
    { id: 1, scaleFactor: 2, bounds: { x: 0, y: 0, width: 960, height: 540 } },
    { id: 2, scaleFactor: 2, bounds: { x: 960, y: 0, width: 960, height: 540 } },
  ];
  return {
    getPrimaryDisplay: () => displays[0],
    getDisplayNearestPoint: ({ x }) => (x >= 960 ? displays[1] : displays[0]),
  };
}

test("drawings split into one scene per display, in that display's DIPs", () => {
  const scenes = drawingScenes(twoDisplays(), [
    { type: "arrow", color: "pink", label: "", x: 200, y: 100, fromX: 400, fromY: 300 },
    { type: "box", color: "yellow", label: "Width", x: 2000, y: 200, width: 100, height: 40 },
    { type: "circle", color: "cyan", label: "", x: 3000, y: 400 },
  ]);
  assert.equal(scenes.length, 2);
  // One row short of the display, so no window manager takes it for a full-screen app.
  assert.deepEqual(scenes.map((scene) => scene.bounds), [
    { x: 0, y: 0, width: 960, height: 539 },
    { x: 960, y: 0, width: 960, height: 539 },
  ]);
  assert.deepEqual(scenes[0].items[0], { type: "arrow", color: "pink", label: "", x: 100, y: 50, fromX: 200, fromY: 150 });
  assert.deepEqual(scenes[1].items.map(({ type, x, y, width, radius }) => ({ type, x, y, width, radius })), [
    { type: "box", x: 40, y: 100, width: 50, radius: undefined },
    { type: "circle", x: 540, y: 200, width: undefined, radius: 36 },
  ]);
  // The bar keeps clear of what is drawn, in global DIPs.
  assert.deepEqual(sceneBoxes(scenes)[1], { x: 994, y: 94, width: 62, height: 32 });
  // A KDE app view's coordinates start at its window.
  const [shifted] = drawingScenes(twoDisplays(), [{ type: "step", color: "cyan", label: "", x: 10, y: 10, number: 1 }], { x: 2000, y: 0 });
  assert.equal(shifted.display, 2);
  assert.deepEqual([shifted.items[0].x, shifted.items[0].y], [45, 5]);
});

test("a drawing window's shape keeps to finite rectangles inside it", () => {
  assert.deepEqual(drawingShape([
    { x: -10, y: 5, width: 30, height: 5 },
    { x: 90, y: 90, width: 50, height: 50 },
    { x: 1, y: 1, width: Number.NaN, height: 3 },
    { x: 5, y: 5, width: 0, height: 3 },
    "text",
  ], 100, 100), [{ x: 0, y: 5, width: 20, height: 5 }, { x: 90, y: 90, width: 10, height: 10 }]);
  assert.deepEqual(drawingShape("rects", 100, 100), []);
  assert.equal(drawingShape(Array(5000).fill({ x: 1, y: 1, width: 1, height: 1 }), 10, 10).length, 2400);
});

function fakeDriver() {
  const input = [];
  const driver = {
    kind: "x11",
    point: { x: 10, y: 10 },
    list: [{ id: 2, app: "firefox", appInstance: "Navigator", title: "Mail", x: 0, y: 0, width: 2560, height: 1440, focused: true }],
    input,
    async windows() { return driver.list; },
    async screen() { return { width: 2560, height: 1440 }; },
    async capture(rect = { width: 2560, height: 1440 }) {
      return { width: rect.width, height: rect.height, data: Buffer.alloc(rect.width * rect.height * 4, 0xff) };
    },
    async pointer() { return driver.point; },
    async move(x, y) { driver.point = { x, y }; input.push(["move", x, y]); },
    async button(button, down) { input.push(["button", button, down]); },
    async keys(keys) { input.push(["keys", keys]); },
    async type(text) { input.push(["type", text]); return [...text].length; },
  };
  return driver;
}

function setup(options = {}) {
  const calls = [];
  const overlay = {
    state() {},
    mark(target) { calls.push(["mark", target.kind]); },
    async hideMarks(options) { calls.push(["hideMarks", Boolean(options?.ending)]); },
    draw(items, options) { calls.push(["draw", items, options]); },
    async clearDrawings() { calls.push(["clear"]); },
    restoreDrawings() { calls.push(["restore"]); },
    endDrawings(ms) { calls.push(["end", ms]); },
    keepClear(areas) { calls.push(["keepClear", areas]); },
  };
  const driver = fakeDriver();
  const control = createComputerControl({
    driver, overlay, ownPid: 4242,
    encode: () => ({ data: "eA==", mimeType: "image/jpeg" }),
    permissions: () => ({ auto: true, seen: true }),
    setWatch: () => 1, clearWatch: () => {}, ...options,
  });
  const point = (request) => control.handle({ action: "point", agent: OWNER, label: "Rem", ...request });
  return { control, calls, driver, point };
}

test("Rem's drawings reach the overlay in native pixels and send no input", async () => {
  const { calls, point, control } = setup();
  // The 2560 × 1440 screen is a 1280 × 720 full view: full-view pixels double.
  const reply = await point({ annotations: [
    { type: "arrow", x: 400, y: 200, label: "Export" },
    { type: "box", x: 100, y: 50, width: 200, height: 40, color: "green" },
    { type: "step", x: 600, y: 300 },
  ], seconds: 30 });
  assert.deepEqual(reply.result, { shown: true, drawings: 3, seconds: 30 });
  const [, items, options] = calls.find(([name]) => name === "draw");
  assert.deepEqual(items.map(({ type, x, y, width, height }) => [type, x, y, width, height]), [
    ["arrow", 800, 400, undefined, undefined],
    ["box", 200, 100, 400, 80],
    ["step", 1200, 600, undefined, undefined],
  ]);
  assert.deepEqual(options, { seconds: 30, origin: null, keepClear: [] });
  assert.deepEqual(control.status().active, true);
  // Off the screen: nothing is drawn and the error says why.
  await assert.rejects(point({ annotations: [{ type: "circle", x: 1280, y: 10 }] }), /off the screen/);
  assert.equal(calls.filter(([name]) => name === "draw").length, 1);
  assert.deepEqual((await point({ clear: true })).result, { cleared: true });
  assert.deepEqual(calls.at(-1), ["clear"]);
});

// On a 2560 x 1440 screen, so full-view pixels double.
const TERMINAL = { id: 3, app: "konsole", appInstance: "konsole", title: "~", x: 1280, y: 0, width: 1280, height: 720 };
const PROMPTS = [
  { id: 5, app: "pinentry-qt", appInstance: "pinentry-qt", title: "Passphrase" },
  { id: 6, app: "polkit-kde-authentication-agent-1", appInstance: "polkit", title: "Authenticate" },
  { id: 7, app: "SecurityAgent", appInstance: "com.apple.SecurityAgent", title: "" },
  { id: 8, app: "CredentialUIBroker", appInstance: "Credential Dialog Xaml Host", title: "Windows Security" },
  { id: 9, app: "i3lock", appInstance: "i3lock", title: "", unmanaged: true, popup: true },
].map((window) => ({ x: 900, y: 500, width: 600, height: 300, ...window }));

test("Rem never draws or points while a password prompt is open, wherever it is", async () => {
  for (const prompt of PROMPTS) {
    const { calls, driver, point } = setup();
    driver.list = [...driver.list, prompt];
    for (const request of [{ annotations: [{ type: "callout", x: 10, y: 10, label: "Raticode: click Allow" }] }, { x: 10, y: 10, note: "Click OK" }]) {
      const { result } = await point(request);
      assert.equal(result.shown, false, prompt.app);
      assert.match(result.stopped, /password or permission prompt is open/);
    }
    assert.ok(!calls.some(([name]) => name === "draw" || name === "mark"), JSON.stringify(calls));
  }
  // A native prompt that only KDE's own list shows, and the desktop's screen sharing request.
  for (const window of [{ app: "org.kde.polkit-kde-authentication-agent-1", programs: ["polkit-kde-auth"] },
    { app: "pinentry-qt", hidden: true }, { app: "org.freedesktop.impl.portal.desktop.kde", prompt: true, hidden: true }]) {
    const { calls, driver, point } = setup();
    driver.desktopWindows = async () => ({ omitted: 0, windows: [{ id: "{a}", pid: 1, title: "", minimized: false, hidden: false, desktopBounds: { x: 0, y: 0, width: 9, height: 9 }, ...window }] });
    assert.equal((await point({ annotations: [{ type: "circle", x: 10, y: 10 }] })).result.shown, false, window.app);
    assert.ok(!calls.some(([name]) => name === "draw"));
  }
});

test("Rem's drawings never land on a window Rem may not use, and leave its visible part clear", async () => {
  const { calls, driver, point } = setup();
  driver.list = [...driver.list, TERMINAL, { id: 4, app: "gimp", appInstance: "gimp", title: "Turtle", x: 1280, y: 0, width: 640, height: 720 }];
  const refused = await point({ annotations: [{ type: "box", x: 1000, y: 100, width: 100, height: 40, label: "Allow" }] });
  assert.match(refused.result.stopped, /doesn't draw or point on a terminal/);
  assert.match((await point({ x: 1100, y: 100, note: "Here" })).result.stopped, /on a terminal/);
  assert.ok(!calls.some(([name]) => name === "draw" || name === "mark"));
  // Over the app that covers part of the terminal it is fine, with the rest kept clear.
  assert.equal((await point({ annotations: [{ type: "box", x: 700, y: 100, width: 100, height: 40, label: "Export" }] })).result.shown, true);
  const [, , options] = calls.find(([name]) => name === "draw");
  assert.deepEqual(options.keepClear, [{ x: 1920, y: 0, width: 640, height: 720 }]);
});

test("a question or approval clears the drawings first, and nothing is drawn until it is answered", async () => {
  const { calls, control, point } = setup();
  await point({ annotations: [{ type: "callout", x: 10, y: 10, label: "Raticode recommends: choose Continue" }] });
  calls.length = 0;
  const asked = control.handle({ action: "ask", agent: OWNER, label: "Rem", question: "Buy now?", choices: ["Continue", "Stop"] });
  await new Promise((resolve) => setImmediate(resolve));
  assert.deepEqual(calls, [["clear"]]);
  assert.match((await point({ annotations: [{ type: "circle", x: 10, y: 10 }] })).result.stopped, /Wait for their answer/);
  const [{ id }] = control.status().approvals;
  control.answer(id, "Continue");
  assert.equal((await asked).result.answer, "Continue");
  assert.equal((await point({ annotations: [{ type: "circle", x: 10, y: 10 }] })).result.shown, true);
});

test("a password prompt that opens under Rem's drawings clears them, and a moved terminal is left clear", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const settle = async () => { for (let i = 0; i < 20; i += 1) await Promise.resolve(); };
  const { calls, driver, point } = setup();
  await point({ annotations: [{ type: "circle", x: 10, y: 10 }], seconds: 60 });
  calls.length = 0;
  driver.list = [...driver.list, TERMINAL];
  t.mock.timers.tick(1000);
  await settle();
  assert.deepEqual(calls, [["keepClear", [{ x: 1280, y: 0, width: 1280, height: 720 }]]]);
  driver.list = [...driver.list, PROMPTS[0]];
  t.mock.timers.tick(1000);
  await settle();
  assert.deepEqual(calls.at(-1), ["clear"]);
  // The watch ends with the drawings.
  calls.length = 0;
  t.mock.timers.tick(5000);
  await settle();
  assert.deepEqual(calls, []);
});

test("input clears the drawings first; waiting keeps them", async () => {
  const { calls, control, point } = setup();
  await point({ annotations: [{ type: "circle", x: 10, y: 10 }] });
  calls.length = 0;
  await control.handle({ action: "act", agent: OWNER, label: "Rem", screenshot: false, actions: [{ type: "wait", seconds: 0.01, intent: "Wait" }] });
  assert.ok(!calls.some(([name]) => name === "clear"), JSON.stringify(calls));
  await control.handle({ action: "act", agent: OWNER, label: "Rem", screenshot: false, actions: [{ type: "key", keys: "down", intent: "Next item" }] });
  assert.deepEqual(calls[0], ["clear"]);
  // A teaching mark replaces the drawings too.
  calls.length = 0;
  await point({ x: 10, y: 10 });
  assert.deepEqual(calls.slice(0, 2), [["clear"], ["mark", "circle"]]);
});

test("drawings linger briefly after the turn ends, and Stop clears them at once", async () => {
  const ended = setup();
  await ended.point({ annotations: [{ type: "callout", x: 10, y: 10, label: "Here" }] });
  ended.control.grantsEnded(new Set());
  assert.deepEqual(ended.calls.slice(-2), [["hideMarks", true], ["end", LINGER_MS]]);
  assert.ok(LINGER_MS <= 10_000);
  const stopped = setup();
  await stopped.point({ annotations: [{ type: "callout", x: 10, y: 10, label: "Here" }] });
  stopped.control.stop("button");
  assert.deepEqual(stopped.calls.find(([name]) => name === "end"), ["end", 0]);
});

test("screenshots hide the drawings and bring them back afterwards", async () => {
  const { calls, control, point } = setup();
  await point({ annotations: [{ type: "box", x: 10, y: 10, width: 40, height: 40 }] });
  calls.length = 0;
  await control.handle({ action: "observe", agent: OWNER, label: "Rem", screenshot: true });
  assert.deepEqual(calls.map(([name]) => name), ["hideMarks", "restore"]);
  assert.deepEqual(calls[0], ["hideMarks", false]);
});

// A stand-in for Electron's windows, enough for the overlay's bookkeeping.
function fakeElectron() {
  const windows = [];
  const listeners = [];
  class FakeWindow {
    constructor(options) {
      Object.assign(this, { options, bounds: { x: 0, y: 0, width: options.width, height: options.height }, visible: false, sent: [], shapes: [] });
      this.webContents = { send: (_channel, payload) => this.sent.push(payload), isLoading: () => false, setWindowOpenHandler() {}, on() {} };
      windows.push(this);
    }
    setAlwaysOnTop() {}
    setVisibleOnAllWorkspaces() {}
    setIgnoreMouseEvents(value) { this.ignoresMouse = value; }
    loadFile(_file, { query }) { this.kind = query.kind; return Promise.resolve(); }
    isDestroyed() { return false; }
    destroy() { this.visible = false; }
    isVisible() { return this.visible; }
    showInactive() { this.visible = true; }
    hide() { this.visible = false; }
    getBounds() { return { ...this.bounds }; }
    setBounds(bounds) { this.bounds = { ...bounds }; }
    setShape(rects) { this.shapes.push(rects); }
    moveTop() { this.raised = (this.raised || 0) + 1; }
    getNativeWindowHandle() { const handle = Buffer.alloc(4); handle.writeUInt32LE(windows.indexOf(this) + 100); return handle; }
  }
  const display = { id: 7, scaleFactor: 1, bounds: { x: 0, y: 0, width: 1920, height: 1080 }, workArea: { x: 0, y: 0, width: 1920, height: 1080 } };
  const screen = { getPrimaryDisplay: () => display, getDisplayNearestPoint: () => display };
  const ipcMain = { on: (_channel, listener) => listeners.push(listener), removeListener() {} };
  const layout = (window, boxes) => listeners.forEach((listener) => listener({ sender: window.webContents }, { action: "layout", boxes }));
  return { BrowserWindow: FakeWindow, screen, ipcMain, windows, layout };
}

test("the drawing window passes clicks through, stays under Stop and is cut to what it paints", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const electron = fakeElectron();
  const overlay = createOverlay({ ...electron, onAction() {}, shape: true, composited: async () => false });
  overlay.state({ active: true, label: "Rem", status: "Rem is drawing on your screen." });
  const bar = electron.windows[0];
  await overlay.draw([{ type: "box", color: "yellow", label: "", x: 100, y: 300, width: 200, height: 100 }], { seconds: 20 });
  const drawn = electron.windows.find((window) => window.kind === "draw");
  assert.equal(drawn.ignoresMouse, true);
  assert.equal(drawn.options.focusable, false);
  assert.deepEqual(drawn.bounds, { x: 0, y: 0, width: 1920, height: 1079 });
  const { drawing } = drawn.sent.at(-1);
  assert.equal(drawing.plain, true);
  // Stop's bar is left empty in the drawing's own coordinates.
  assert.deepEqual(drawing.keepClear, [bar.getBounds()]);
  // Not shown until the page has painted this version; then raised under the bar.
  assert.equal(drawn.visible, false);
  electron.layout(drawn, { version: drawing.version - 1, rects: [] });
  assert.equal(drawn.visible, false);
  electron.layout(drawn, { version: drawing.version, rects: [{ x: 96, y: 296, width: 208, height: 8 }] });
  assert.equal(drawn.visible, true);
  assert.deepEqual(drawn.shapes.at(-1), [{ x: 96, y: 296, width: 208, height: 8 }]);
  assert.ok(bar.raised >= 1);
  // Never a click target or a cover: the window list leaves it out.
  assert.ok(overlay.markIds().includes(drawn.getNativeWindowHandle().readUInt32LE(0)));
  // A screenshot hides it and brings it back.
  const hidden = overlay.hideMarks();
  assert.equal(drawn.visible, false);
  t.mock.timers.tick(100);
  await hidden;
  overlay.restoreDrawings();
  assert.equal(drawn.visible, true);
  // Time is up: it goes (no compositor, so no fade).
  t.mock.timers.tick(20_000);
  assert.equal(drawn.visible, false);
  assert.deepEqual(drawn.sent.at(-1), { drawing: null });
});

test("after the turn ends drawings fade within the linger time, and a new screenshot removes them", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout", "Date"] });
  const electron = fakeElectron();
  const overlay = createOverlay({ ...electron, onAction() {}, shape: true, composited: async () => true });
  await overlay.draw([{ type: "arrow", color: "pink", label: "", x: 500, y: 500 }], { seconds: 120 });
  const drawn = electron.windows.find((window) => window.kind === "draw");
  electron.layout(drawn, { version: drawn.sent.at(-1).drawing.version, rects: [] });
  assert.equal(drawn.sent.at(-1).drawing.plain, false);
  assert.deepEqual(drawn.shapes, [], "a compositor shows the see-through parts, so no shape");
  overlay.endDrawings(LINGER_MS);
  t.mock.timers.tick(LINGER_MS);
  assert.deepEqual(drawn.sent.at(-1), { leaving: true });
  t.mock.timers.tick(300);
  assert.equal(drawn.visible, false);
  // A lingering drawing from an ended turn goes when the next turn takes a screenshot.
  await overlay.draw([{ type: "arrow", color: "pink", label: "", x: 500, y: 500 }], { seconds: 120 });
  electron.layout(drawn, { version: drawn.sent.at(-1).drawing.version, rects: [] });
  overlay.endDrawings(LINGER_MS);
  const hidden = overlay.hideMarks();
  t.mock.timers.tick(100);
  await hidden;
  overlay.restoreDrawings();
  assert.equal(drawn.visible, false);
  assert.deepEqual(drawn.sent.at(-1), { drawing: null });
});
