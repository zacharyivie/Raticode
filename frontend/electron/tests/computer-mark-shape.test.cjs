// RT Computer Use's bar and marks are cut to what they draw (computer-overlay-shape.cjs),
// so on a desktop without a compositor their transparent parts don't show black over the
// button Rem points at. computer-mark-display.test.cjs checks the real pixels.
const test = require("node:test");
const assert = require("node:assert/strict");
const { EventEmitter } = require("node:events");
const { MAX_RECTS, barShape, markShape, ringRects, roundedRects } = require("../computer-overlay-shape.cjs");
const { createOverlay } = require("../computer-desktop.cjs");
const { createComputerControl } = require("../computer-control.cjs");

function covers(rects, x, y) {
  return rects.some((item) => x >= item.x && y >= item.y && x < item.x + item.width && y < item.y + item.height);
}

function overlapping(rects) {
  for (let a = 0; a < rects.length; a += 1) {
    for (let b = a + 1; b < rects.length; b += 1) {
      const one = rects[a];
      const two = rects[b];
      if (one.x < two.x + two.width && two.x < one.x + one.width && one.y < two.y + two.height && two.y < one.y + one.height) return true;
    }
  }
  return false;
}

test("a ring's shape covers the band and leaves its centre open", () => {
  const rects = ringRects({ cx: 36, cy: 36, outer: 36, inner: 31 });
  assert.equal(covers(rects, 36, 36), false, "the centre shows what is below");
  assert.equal(covers(rects, 50, 50), false);
  // Every point of the drawn band (radius 32 to 36) is kept, all the way round.
  for (let degrees = 0; degrees < 360; degrees += 5) {
    const angle = (degrees * Math.PI) / 180;
    for (const radius of [32.5, 34, 35.5]) {
      const x = Math.floor(36 + radius * Math.cos(angle));
      const y = Math.floor(36 + radius * Math.sin(angle));
      assert.equal(covers(rects, x, y), true, `ring point at ${degrees}° r${radius}`);
    }
  }
  // Nothing outside the circle, so the window's corners show through.
  assert.equal(covers(rects, 0, 0), false);
  assert.equal(covers(rects, 71, 71), false);
  assert.equal(overlapping(rects), false);
  // Rows with the same spans merge, so a ring is a few dozen rectangles, not 72 rows.
  assert.ok(rects.length < 120, `${rects.length} rectangles`);
});

test("rounded boxes keep their middle and cut their corners", () => {
  const rects = roundedRects({ x: 4, y: 4, width: 100, height: 40, radius: 8 });
  assert.equal(covers(rects, 54, 24), true);
  assert.equal(covers(rects, 4, 24), true, "the straight left edge");
  assert.equal(covers(rects, 4, 4), false, "the corner itself is cut");
  assert.equal(covers(rects, 103, 43), false);
  assert.equal(covers(rects, 12, 4), true, "the top edge past the corner");
  assert.equal(covers(rects, 3, 24), false, "nothing outside the box");
  assert.equal(overlapping(rects), false);
});

test("a mark keeps its ring and label and nothing else of its window", () => {
  const label = { x: 78, y: 24, width: 110, height: 24 };
  const rects = markShape({ size: 72, ringWidth: 4, label, width: 320, height: 72 });
  assert.equal(covers(rects, 36, 36), false, "the button under the ring's centre shows");
  assert.equal(covers(rects, 36, 1), true, "the ring's top");
  assert.equal(covers(rects, 130, 36), true, "the label");
  assert.equal(covers(rects, 250, 36), false, "the empty rest of the window");
  assert.equal(covers(rects, 130, 10), false, "above the label");
  // Without a label (or with a bad one) it is the ring alone.
  for (const bad of [null, { x: 78, y: 24, width: Number.NaN, height: 24 }, { x: 1, y: 1, width: 0, height: 5 }, "label"]) {
    const ring = markShape({ size: 72, ringWidth: 3, label: bad, width: 320, height: 72 });
    assert.equal(covers(ring, 130, 36), false);
    assert.equal(covers(ring, 36, 1), true);
  }
  // Rectangles stay inside the window, however big the page says the label is.
  const huge = markShape({ size: 72, ringWidth: 4, label: { x: -50, y: -50, width: 9e6, height: 9e6 }, width: 320, height: 72 });
  assert.ok(huge.every((item) => item.x >= 0 && item.y >= 0 && item.x + item.width <= 320 && item.y + item.height <= 72));
  assert.ok(huge.length <= MAX_RECTS);
});

test("the bar is cut to its card", () => {
  const rects = barShape({ card: { x: 4, y: 4, width: 452, height: 108 }, width: 460, height: 116 });
  assert.equal(covers(rects, 230, 60), true);
  assert.equal(covers(rects, 230, 114), false, "the window's margin below the card");
  assert.equal(covers(rects, 5, 5), false, "the card's rounded corner");
  assert.deepEqual(barShape({ card: null, width: 460, height: 116 }), []);
});

// Stand-ins for Electron: windows record their bounds and shapes; IPC is an emitter.
function fakeElectron() {
  const windows = [];
  class FakeWindow {
    constructor(options) {
      this.options = options;
      this.bounds = { x: 0, y: 0, width: options.width, height: options.height };
      this.shapes = [];
      this.visible = false;
      this.destroyed = false;
      this.webContents = Object.assign(new EventEmitter(), {
        sent: [],
        send: (channel, payload) => this.webContents.sent.push({ channel, payload }),
        isLoading: () => false,
        setWindowOpenHandler() {},
      });
      windows.push(this);
    }
    setAlwaysOnTop() {}
    setVisibleOnAllWorkspaces() {}
    setIgnoreMouseEvents() {}
    loadFile() { return Promise.resolve(); }
    setBounds(bounds) { this.bounds = { ...this.bounds, ...bounds }; }
    getBounds() { return { ...this.bounds }; }
    getContentBounds() { return { ...this.bounds }; }
    setShape(rects) { this.shapes.push(rects); }
    isVisible() { return this.visible; }
    showInactive() { this.visible = true; }
    hide() { this.visible = false; }
    isDestroyed() { return this.destroyed; }
    destroy() { this.destroyed = true; }
    getNativeWindowHandle() { return Buffer.alloc(4); }
  }
  const ipcMain = new EventEmitter();
  const screen = { getPrimaryDisplay: () => ({ workArea: { x: 0, y: 0, width: 1920, height: 1080 }, scaleFactor: 1 }) };
  return { BrowserWindow: FakeWindow, ipcMain, screen, windows };
}

function layout(ipcMain, window, boxes) {
  ipcMain.emit("gofer:computer-overlay-action", { sender: window.webContents }, { action: "layout", boxes });
}

test("the bar fits its card when approvals come and go, so no empty window part covers the app below", () => {
  const electron = fakeElectron();
  const actions = [];
  const overlay = createOverlay({ ...electron, onAction: (message) => actions.push(message), shape: true });
  overlay.state({ active: true, status: "Rem is waiting for your OK.", approvals: [{ id: "a1", kind: "app", text: "Let Rem use Tk?" }] });
  const [bar] = electron.windows;
  assert.equal(bar.bounds.height, 196, "a first guess while the page lays out");
  assert.equal(covers(bar.shapes.at(-1), 230, 100), true);
  // The card the page drew is 108 px tall: the window shrinks to it and is cut to it.
  layout(electron.ipcMain, bar, { card: { x: 4, y: 4, width: 452, height: 108 } });
  assert.equal(bar.bounds.height, 116);
  assert.equal(covers(bar.shapes.at(-1), 230, 150), false);
  assert.equal(covers(bar.shapes.at(-1), 230, 60), true);
  // Another state with approvals keeps the fitted size instead of jumping back to 196.
  overlay.state({ active: true, status: "Rem is waiting for your OK.", approvals: [{ id: "a1", kind: "app", text: "Let Rem use Tk?" }] });
  assert.equal(bar.bounds.height, 116);
  // Approvals answered: back to the short bar.
  overlay.state({ active: true, status: "Rem is using your computer.", approvals: [] });
  assert.equal(bar.bounds.height, 64);
  // A layout or action from any other page changes nothing.
  layout(electron.ipcMain, { webContents: new EventEmitter() }, { card: { x: 0, y: 0, width: 460, height: 300 } });
  electron.ipcMain.emit("gofer:computer-overlay-action", { sender: new EventEmitter() }, { action: "stop" });
  assert.equal(bar.bounds.height, 64);
  assert.deepEqual(actions, []);
  electron.ipcMain.emit("gofer:computer-overlay-action", { sender: bar.webContents }, { action: "stop" });
  assert.deepEqual(actions, [{ action: "stop" }]);
  overlay.close();
});

test("a mark is shaped to its ring before it shows, then to its label once laid out", () => {
  const electron = fakeElectron();
  const actions = [];
  const overlay = createOverlay({ ...electron, onAction: (message) => actions.push(message), shape: true });
  overlay.mark({ kind: "circle", x: 540, y: 420, label: "Submit is here", hold: true });
  const [mark] = electron.windows;
  assert.deepEqual(mark.bounds, { x: 504, y: 384, width: 320, height: 72 });
  assert.equal(mark.shapes.length, 1, "shaped before it is shown");
  assert.equal(mark.visible, true);
  assert.equal(covers(mark.shapes[0], 36, 36), false, "the button under the ring shows through");
  assert.equal(covers(mark.shapes[0], 130, 36), false, "no label area until the page reports it");
  layout(electron.ipcMain, mark, { labels: [{ x: 78, y: 24, width: 110, height: 24 }] });
  assert.equal(covers(mark.shapes.at(-1), 130, 36), true);
  assert.equal(covers(mark.shapes.at(-1), 36, 36), false);
  // The mark's page can't press Stop or answer for the user.
  electron.ipcMain.emit("gofer:computer-overlay-action", { sender: mark.webContents }, { action: "answer", id: "a1", value: "allow" });
  assert.deepEqual(actions, []);
  // A click ring without a label is a 72 px window cut to a 3 px band.
  overlay.mark({ kind: "pointer", x: 100, y: 100 });
  assert.deepEqual(mark.bounds, { x: 64, y: 64, width: 72, height: 72 });
  assert.equal(covers(mark.shapes.at(-1), 36, 36), false);
  assert.equal(covers(mark.shapes.at(-1), 36, 1), true);
  overlay.close();
});

test("arrows point back at full-view pixels and leave room for labels at all four display edges", async (t) => {
  const electron = fakeElectron();
  const bounds = { x: 0, y: 0, width: 1920, height: 1080 };
  electron.screen.getPrimaryDisplay = () => ({ bounds, workArea: bounds, scaleFactor: 2 });
  const overlay = createOverlay({ ...electron, onAction() {}, shape: true });
  const driver = { screen: async () => ({ width: 3840, height: 2160 }), windows: async () => [] };
  const control = createComputerControl({ driver, overlay, setWatch() {} });
  t.after(() => { control.stop(); overlay.close(); });
  // 1280 x 720 full view -> 3840 x 2160 physical pixels -> 1920 x 1080 window DIPs.
  for (const [x, y, dx, dy] of [[0, 0, 1, 1], [1279, 0, -1, 1], [0, 719, 1, -1], [1279, 719, -1, -1]]) {
    await control.handle({ agent: "test", action: "point", shape: "arrow", x, y, note: "Export" });
    const mark = electron.windows.find((window) => window.options.title === "RT Computer Use mark");
    const box = mark.bounds;
    assert.ok(box.x >= 0 && box.y >= 0 && box.x + box.width <= bounds.width && box.y + box.height <= bounds.height);
    const cx = Math.round(x * 1.5) - box.x;
    const cy = Math.round(y * 1.5) - box.y;
    const painted = (u, v) => covers(mark.shapes.at(-1), cx + dx * u, cy + dy * v);
    assert.equal(painted(0, 0), false, "target");
    assert.equal(painted(3, 3), false, "gap");
    assert.equal(painted(8, 8), true, "tip");
    assert.equal(painted(23, 14), true, "head");
    assert.equal(painted(14, 23), true, "head");
    assert.equal(painted(40, 40), true, "shaft");
    assert.equal(painted(40, 25), false, "beside shaft");
    assert.equal(painted(0, 34), false, "no ring");
  }
});

test("two marks leave Stop between opposite edges and keep a label off its neighbor near the left edge", (t) => {
  const electron = fakeElectron();
  const overlay = createOverlay({ ...electron, onAction() {}, shape: true });
  t.after(() => overlay.close());
  overlay.state({ active: true });
  const width = { x: 1150, y: 44, kind: "circle", label: "Width", hold: true };
  const height = { ...width, y: 1036, label: "Height" };
  overlay.mark([width, height]);
  const [bar, window] = electron.windows;
  assert.ok(bar.bounds.y > width.y + 36 && bar.bounds.y + bar.bounds.height < height.y - 36);
  const before = overlay.markVersion;
  overlay.mark([{ ...width, x: 40 }, { ...height, x: 120, y: 44 }]);
  const [first, second] = window.webContents.sent.at(-1).payload.marks;
  const { top, labelY } = first.placement;
  assert.ok(top + labelY > second.placement.top + second.placement.cy + 36, "label below both rings");
  assert.equal(bar.bounds.y, 12);
  const shape = window.shapes.at(-1);
  layout(electron.ipcMain, window, { version: before, labels: [{ x: 0, y: 0, width: 100, height: 24 }] });
  assert.equal(window.shapes.at(-1), shape, "a late layout cannot put the previous labels back");
});

for (const [name, kind, points] of [
  ["nearby arrows", "arrow", [[40, 40], [80, 80]]],
  ["arrows at the display corner", "arrow", [[0, 0], [40, 40]]],
  ["nearby circles", "circle", [[260, 200], [260, 234]]],
  ["long labels at opposite edges", "circle", [[510, 44], [510, 436]]],
]) {
  test(`paired ${name} keep both centers and Stop clear`, (t) => {
    const electron = fakeElectron();
    const bounds = { x: 0, y: 0, width: 640, height: 480 };
    electron.screen.getPrimaryDisplay = () => ({ bounds, workArea: bounds, scaleFactor: 1 });
    const overlay = createOverlay({ ...electron, onAction() {}, shape: true });
    t.after(() => overlay.close());
    overlay.state({ active: true });
    const pair = points.map(([x, y], i) => ({
      x, y, kind, hold: true, label: name.startsWith("long") ? "W".repeat(116 + i) : ["Width", "Height"][i],
    }));
    overlay.mark(pair);
    const [bar, window] = electron.windows;
    const check = () => {
      for (const [x, y] of points) {
        assert.ok(!covers([bar.bounds], x, y), `bar covers (${x}, ${y})`);
        assert.ok(!covers(window.shapes.at(-1), x - window.bounds.x, y - window.bounds.y), `mark covers (${x}, ${y})`);
      }
      assert.ok(window.shapes.at(-1).every((r) =>
        window.bounds.y + r.y + r.height <= bar.bounds.y || window.bounds.y + r.y >= bar.bounds.y + bar.bounds.height
        || window.bounds.x + r.x + r.width <= bar.bounds.x || window.bounds.x + r.x >= bar.bounds.x + bar.bounds.width));
    };
    check();
    if (name.startsWith("long")) {
      const labels = window.webContents.sent.at(-1).payload.marks.map(({ placement: p }) => ({
        x: 0, y: Math.max(0, Math.min(p.bounds.height - 125, p.cy - 62)), width: p.bounds.width - p.labelInset, height: 125,
      }));
      layout(electron.ipcMain, window, { version: overlay.markVersion, labels });
      check();
    }
  });
}

test("without shaping (macOS, Windows) the windows are left as they are", () => {
  const electron = fakeElectron();
  const overlay = createOverlay({ ...electron, onAction() {}, shape: false });
  overlay.state({ active: true, status: "Rem is using your computer.", approvals: [] });
  overlay.mark({ kind: "circle", x: 200, y: 200, label: "Here" });
  for (const window of electron.windows) layout(electron.ipcMain, window, { card: { x: 4, y: 4, width: 452, height: 56 }, labels: [{ x: 78, y: 24, width: 50, height: 24 }] });
  assert.ok(electron.windows.every((window) => window.shapes.length === 0));
  overlay.close();
});
