// What needs you, on the app icon (app-badge.cjs): the dock or LauncherEntry count on
// macOS and Linux, a taskbar overlay on Windows, and nothing while the Settings switch is off.
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const { createAppBadge } = require("../app-badge.cjs");

const read = (name) => fs.readFileSync(path.join(__dirname, "..", name), "utf8");

function fakeApp() {
  const counts = [];
  return { counts, setBadgeCount: (count) => { counts.push(count); return true; } };
}

function fakeWindow() {
  const overlays = [];
  return {
    overlays,
    destroyed: false,
    isDestroyed() { return this.destroyed; },
    setOverlayIcon: (icon, description) => overlays.push({ icon, description }),
  };
}

const nativeImage = {
  createFromBitmap: (buffer, size) => ({ buffer, size }),
};

for (const platform of ["darwin", "linux"]) {
  test(`${platform}: the dock count follows the sent count and only changes when it does`, () => {
    const app = fakeApp();
    const badge = createAppBadge({ app, nativeImage, getWindow: () => null, platform });
    badge.update({ count: 0, show: true });
    assert.deepEqual(app.counts, [], "0 is where the icon starts");
    badge.update({ count: 2, show: true });
    badge.update({ count: 2, show: true });
    badge.update({ count: 0, show: true });
    assert.deepEqual(app.counts, [2, 0]);
  });
}

test("with the Settings switch off the icon never shows a count, and turning it off clears one", () => {
  const app = fakeApp();
  const window = fakeWindow();
  const off = createAppBadge({ app, nativeImage, getWindow: () => window, platform: "linux" });
  for (const count of [2, 5, 0, 3]) off.update({ count, show: false });
  assert.deepEqual(app.counts, [], "setBadgeCount isn't called while the switch is off");
  const windows = createAppBadge({ app, nativeImage, getWindow: () => window, platform: "win32" });
  for (const count of [2, 5, 0, 3]) windows.update({ count, show: false });
  assert.deepEqual(window.overlays, [], "no overlay while the switch is off");

  const on = createAppBadge({ app, nativeImage, getWindow: () => window, platform: "darwin" });
  on.update({ count: 2, show: true });
  on.update({ count: 2, show: false });
  on.update({ count: 4, show: false });
  assert.deepEqual(app.counts, [2, 0]);
});

test("win32: a dot overlay that says how many things need you, cleared at 0", () => {
  const app = fakeApp();
  let window = fakeWindow();
  const badge = createAppBadge({ app, nativeImage, getWindow: () => window, platform: "win32" });
  badge.update({ count: 2, show: true });
  badge.update({ count: 2, show: true });
  badge.update({ count: 1, show: true });
  badge.update({ count: 0, show: true });
  assert.deepEqual(app.counts, [], "Windows has no setBadgeCount");
  assert.deepEqual(window.overlays.map(({ description }) => description), ["2 things need you", "1 thing needs you", ""]);
  const [{ icon }] = window.overlays;
  assert.deepEqual(icon.size, { width: 16, height: 16 });
  assert.equal(icon.buffer.length, 16 * 16 * 4, "raw BGRA pixels");
  assert.equal(window.overlays[2].icon, null, "0 clears the overlay");

  // A new main window, for example after a backend restart, gets the overlay again.
  badge.update({ count: 3, show: true });
  const replaced = window;
  window = fakeWindow();
  replaced.destroyed = true;
  badge.update({ count: 3, show: true });
  assert.deepEqual(window.overlays.map(({ description }) => description), ["3 things need you"]);
  // No window: nothing to put the overlay on, and nothing breaks.
  window = null;
  assert.doesNotThrow(() => badge.update({ count: 4, show: true }));
});

test("odd counts from the renderer are cleaned before they reach the OS", () => {
  const app = fakeApp();
  const badge = createAppBadge({ app, nativeImage, getWindow: () => null, platform: "linux" });
  for (const count of ["3", -1, Number.NaN, 2.7, 1e9, undefined]) badge.update({ count, show: true });
  assert.deepEqual(app.counts, [3, 0, 2, 9999, 0]);
  badge.update({ count: 5, show: "yes" });
  assert.deepEqual(app.counts, [3, 0, 2, 9999, 0], "only show: true shows a count");
});

test("the renderer reaches the badge over one IPC channel", () => {
  assert.match(read("ipc-handlers.cjs"), /\["gofer:app-badge", "updateAppBadge"\]/);
  assert.match(read("preload.cjs"), /appIconBadge: \{ update: \(\{ count, show \}\) => invokeDesktop\("gofer:app-badge", \{ count, show \}\) \}/);
  assert.match(read("main.js"), /updateAppBadge: \(_event, \{ count, show \} = \{\}\) => \{[^}]*return appBadge\.update\(\{ count, show \}\);/);
  assert.match(read("main.js"), /createAppBadge\(\{ app, nativeImage, getWindow: \(\) => mainWindow \}\)/);
});
