require("./test-tmp.cjs");
// The colour Raticode's windows show behind the page (window-theme.cjs): main.js
// paints the main and pop-out windows in the theme the renderer last reported, saved
// in window-theme.json beside main-window.json, and in the system's theme before one
// is saved. startup-theme.test.cjs checks the startup screen on top of it.
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { WINDOW_BACKGROUND, createWindowThemeStore, windowBackground } = require("../window-theme.cjs");
const { tempFolder } = require("./temp-folder.cjs");

const mainSource = fs.readFileSync(path.join(__dirname, "../main.js"), "utf8");

function createWindowOptions() {
  const start = mainSource.indexOf("function createWindow(");
  const body = mainSource.slice(start, mainSource.indexOf("\nfunction ", start + 1));
  return body.slice(body.indexOf("mainWindow = new BrowserWindow({"), body.indexOf("webPreferences:"));
}

// The main window's backgroundColor after a start in this data folder.
function mainWindowBackground(dataDir, nativeTheme) {
  const store = createWindowThemeStore(path.join(dataDir, "window-theme.json"));
  return windowBackground(store.read(), nativeTheme);
}

test("the main window's background follows the saved theme, else the system's", (t) => {
  const dataDir = tempFolder("raticode-window-theme-", t);
  const systemDark = { shouldUseDarkColors: true };
  const systemLight = { shouldUseDarkColors: false };

  // Nothing saved yet: nativeTheme decides.
  assert.equal(mainWindowBackground(dataDir, systemDark), "#1f1f1f");
  assert.equal(mainWindowBackground(dataDir, systemLight), "#e4dfd5");

  // The renderer reported light: the next start is light even under a dark system theme.
  createWindowThemeStore(path.join(dataDir, "window-theme.json")).save("light");
  assert.equal(mainWindowBackground(dataDir, systemDark), "#e4dfd5");

  createWindowThemeStore(path.join(dataDir, "window-theme.json")).save("dark");
  assert.equal(mainWindowBackground(dataDir, systemLight), "#1f1f1f");
  assert.deepEqual(JSON.parse(fs.readFileSync(path.join(dataDir, "window-theme.json"), "utf8")), { theme: "dark" });
});

test("the theme store keeps only light or dark and survives a bad file", (t) => {
  const dataDir = tempFolder("raticode-window-theme-", t);
  const file = path.join(dataDir, "nested", "window-theme.json");
  const store = createWindowThemeStore(file);
  assert.equal(store.read(), "");
  assert.equal(store.save("system"), "");
  assert.equal(fs.existsSync(file), false, "an unknown theme writes nothing");
  assert.equal(store.save("light"), "light");
  assert.equal(store.save({ theme: "dark" }), "light");

  fs.writeFileSync(file, "{not json");
  assert.equal(createWindowThemeStore(file).read(), "");
  fs.writeFileSync(file, JSON.stringify({ theme: "#000" }));
  assert.equal(createWindowThemeStore(file).read(), "");
  assert.deepEqual(WINDOW_BACKGROUND, { light: "#e4dfd5", dark: "#1f1f1f" });
});

test("a theme that can't be saved is logged and still used", (t) => {
  const dataDir = tempFolder("raticode-window-theme-", t);
  // A file where the store's folder should be.
  const blocker = path.join(dataDir, "blocked");
  fs.writeFileSync(blocker, "");
  const logged = [];
  const store = createWindowThemeStore(path.join(blocker, "window-theme.json"), { log: (level, message) => logged.push([level, message]) });
  assert.equal(store.save("light"), "light");
  assert.equal(store.read(), "light");
  assert.equal(logged.length, 1);
  assert.equal(logged[0][0], "warn");
});

test("main.js paints the main and pop-out windows in the window theme and repaints on a change", () => {
  assert.match(createWindowOptions(), /backgroundColor: windowBackgroundColor\(\),/);
  assert.doesNotMatch(createWindowOptions(), /backgroundColor: "#/);
  assert.match(mainSource, /path\.join\(getGoferDataDir\(\), "window-theme\.json"\)/);
  assert.match(mainSource, /windowBackground\(windowThemeStore\(\)\.read\(\), nativeTheme\)/);
  // The pop-out window reads the colour each time it opens.
  const manager = mainSource.slice(mainSource.indexOf("createBrowserWindowManager({"));
  assert.match(manager.slice(0, manager.indexOf("});")), /backgroundColor: windowBackgroundColor,/);
  // A theme change repaints whichever windows are open.
  const setTheme = mainSource.slice(mainSource.indexOf("function setWindowTheme("), mainSource.indexOf("\n}\n", mainSource.indexOf("function setWindowTheme(")));
  assert.match(setTheme, /\[mainWindow, browserWindowManager\?\.window\]/);
  assert.match(setTheme, /setBackgroundColor\(color\)/);
  assert.match(mainSource, /windowTheme: \(_event, options = \{\}\) => setWindowTheme\(options\?\.theme\),/);
});
