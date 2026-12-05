// The main window's size limits (MAIN_WINDOW in window-place.cjs, used by main.js's
// createWindow). It can shrink to 640×480, half of a 1280×960 screen, for side-by-side
// snapping, and a first start, with nothing saved, still opens maximized.
// compact-window.browser.cjs checks the layout at that size,
// background-lifecycle.browser.cjs reads the minimum from the real window, and
// main-window-place.test.cjs reopens the real window where it was left.
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { MAIN_WINDOW, mainWindowStart } = require("../window-place.cjs");

const source = fs.readFileSync(path.join(__dirname, "../main.js"), "utf8");
const start = source.indexOf("function createWindow(");
const createWindow = source.slice(start, source.indexOf("\nfunction ", start + 1));
const options = createWindow.slice(createWindow.indexOf("mainWindow = new BrowserWindow({"), createWindow.indexOf("webPreferences:"));

test("the main window can shrink to 640×480", () => {
  assert.ok(start >= 0 && options.length > 0, "main.js creates the main window in createWindow");
  assert.match(options, /minWidth: MAIN_WINDOW\.minSize\.width,/);
  assert.match(options, /minHeight: MAIN_WINDOW\.minSize\.height,/);
  const { width, height } = MAIN_WINDOW.minSize;
  assert.ok(width > 0 && width <= 640, `minWidth is ${width}`);
  assert.ok(height > 0 && height <= 480, `minHeight is ${height}`);
});

test("the main window opens large, and maximized when nothing is saved", () => {
  const { width, height } = MAIN_WINDOW.defaultSize;
  assert.ok(width >= 1280 && height >= 800, `the default size is ${width}×${height}`);
  const screen = { workArea: { x: 0, y: 0, width: 2560, height: 1440 } };
  assert.deepEqual(mainWindowStart(null, [screen], screen), { bounds: { x: 560, y: 240, width, height }, maximize: true });
  assert.equal(mainWindowStart({ x: 0, y: 0, width: 900, height: 700, maximized: false }, [screen], screen).maximize, false);
});
