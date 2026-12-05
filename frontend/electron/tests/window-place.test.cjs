// Where Raticode's main window opens and how window-place.cjs remembers a window's
// place. main-window-place.test.cjs closes and reopens the real main window.
require("./test-tmp.cjs");
const assert = require("node:assert/strict");
const { EventEmitter } = require("node:events");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const { MAIN_WINDOW, createWindowPlaceStore, mainWindowStart } = require("../window-place.cjs");
const { tempFolder } = require("./temp-folder.cjs");

const PRIMARY = { id: 1, workArea: { x: 0, y: 32, width: 1920, height: 1016 } };
const SIDE = { id: 2, workArea: { x: 1920, y: 0, width: 2560, height: 1440 } };

function inside(bounds, area) {
  return bounds.x >= area.x && bounds.y >= area.y
    && bounds.x + bounds.width <= area.x + area.width && bounds.y + bounds.height <= area.y + area.height;
}

test("a first start opens maximized, centred at the default size underneath", () => {
  const opening = mainWindowStart(null, [PRIMARY, SIDE], PRIMARY);
  assert.equal(opening.maximize, true);
  assert.deepEqual(opening.bounds, { x: 240, y: 60, width: 1440, height: 960 });
});

test("a window left unmaximized on a connected screen opens there, not maximized", () => {
  const saved = { x: 2100, y: 120, width: 900, height: 700, maximized: false, fullScreen: false };
  assert.deepEqual(mainWindowStart(saved, [PRIMARY, SIDE], PRIMARY), { bounds: { x: 2100, y: 120, width: 900, height: 700 }, maximize: false });
});

test("a window left maximized or full screen opens maximized, over the size it goes back to", () => {
  const saved = { x: 100, y: 100, width: 1000, height: 800 };
  assert.deepEqual(mainWindowStart({ ...saved, maximized: true }, [PRIMARY], PRIMARY), { bounds: { x: 100, y: 100, width: 1000, height: 800 }, maximize: true });
  assert.equal(mainWindowStart({ ...saved, fullScreen: true }, [PRIMARY], PRIMARY).maximize, true);
});

test("a window left on a screen that is no longer connected opens inside the primary screen's work area", () => {
  const saved = { x: 2100, y: 120, width: 900, height: 700, maximized: false };
  const opening = mainWindowStart(saved, [PRIMARY], PRIMARY);
  assert.equal(opening.maximize, false);
  assert.ok(inside(opening.bounds, PRIMARY.workArea), JSON.stringify(opening.bounds));
  assert.deepEqual(opening.bounds, { x: 510, y: 190, width: 900, height: 700 });
  // Larger than the primary screen: it shrinks to fit there.
  const large = mainWindowStart({ x: 2000, y: 0, width: 2500, height: 1400 }, [PRIMARY], PRIMARY).bounds;
  assert.ok(inside(large, PRIMARY.workArea), JSON.stringify(large));
});

test("a saved size below the main window's minimum gets the default size", () => {
  const opening = mainWindowStart({ x: 10, y: 40, width: 200, height: 100 }, [PRIMARY], PRIMARY);
  assert.ok(opening.bounds.width >= MAIN_WINDOW.minSize.width && opening.bounds.height >= MAIN_WINDOW.minSize.height);
  assert.deepEqual(opening.bounds, { x: 240, y: 60, width: 1440, height: 960 });
});

class FakeWindow extends EventEmitter {
  constructor() {
    super();
    this.normal = { x: 50, y: 60, width: 900, height: 700 };
    this.maximized = false;
    this.fullScreen = false;
    this.visible = true;
    this.minimized = false;
  }
  isDestroyed() { return false; }
  isVisible() { return this.visible; }
  isMinimized() { return this.minimized; }
  isMaximized() { return this.maximized; }
  isFullScreen() { return this.fullScreen; }
  getBounds() { return this.maximized ? { x: 0, y: 0, width: 1920, height: 1080 } : { ...this.normal }; }
  getNormalBounds() { return { ...this.normal }; }
}

test("the store saves the size a maximized window goes back to, a moment after it changes", async () => {
  const file = path.join(tempFolder("raticode-window-place-"), "nested", "main-window.json");
  const place = createWindowPlaceStore(file, { delayMs: 20 });
  assert.equal(place.read(), null);
  const window = new FakeWindow();
  place.track(window);
  window.maximized = true;
  window.emit("maximize");
  assert.equal(fs.existsSync(file), false, "saving waits for the window to settle");
  await new Promise((resolve) => setTimeout(resolve, 60));
  assert.deepEqual(place.read(), { x: 50, y: 60, width: 900, height: 700, maximized: true, fullScreen: false });
  assert.equal(fs.statSync(file).mode & 0o777, 0o600);
});

test("a window that isn't maximized saves the size it shows, even when its normal bounds are stale", () => {
  // On X11 a maximize no window manager carried out (Xvfb, or one that refused it)
  // leaves getNormalBounds() at the size from before the request.
  const file = path.join(tempFolder("raticode-window-place-"), "main-window.json");
  const place = createWindowPlaceStore(file);
  const window = new FakeWindow();
  window.getNormalBounds = () => ({ x: 240, y: 60, width: 1440, height: 960 });
  place.save(window);
  assert.deepEqual(place.read(), { x: 50, y: 60, width: 900, height: 700, maximized: false, fullScreen: false });
});

test("a hidden or minimized window keeps the place it was last seen in", () => {
  const file = path.join(tempFolder("raticode-window-place-"), "main-window.json");
  const place = createWindowPlaceStore(file);
  const window = new FakeWindow();
  place.save(window);
  window.normal = { x: 0, y: 0, width: 700, height: 500 };
  window.visible = false;
  place.save(window);
  window.visible = true;
  window.minimized = true;
  place.save(window);
  assert.deepEqual(place.read(), { x: 50, y: 60, width: 900, height: 700, maximized: false, fullScreen: false });
});

test("an unreadable record counts as none, and a failed save is logged", () => {
  const folder = tempFolder("raticode-window-place-");
  const file = path.join(folder, "main-window.json");
  fs.writeFileSync(file, "[1, 2]");
  assert.equal(createWindowPlaceStore(file).read(), null);
  fs.writeFileSync(file, "{");
  assert.equal(createWindowPlaceStore(file).read(), null);
  const logged = [];
  const blocked = path.join(folder, "not-a-folder");
  fs.writeFileSync(blocked, "");
  createWindowPlaceStore(path.join(blocked, "main-window.json"), { what: "Raticode window", log: (level, message) => logged.push([level, message]) }).save(new FakeWindow());
  assert.equal(logged.length, 1);
  assert.equal(logged[0][0], "warn");
  assert.match(logged[0][1], /^Could not remember the Raticode window's place: /);
});
