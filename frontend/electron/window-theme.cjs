// The colour Raticode's windows show before their page paints. The renderer tells
// main its resolved theme (light or dark) whenever it changes; main keeps it in
// window-theme.json beside main-window.json, so the next start opens on the
// theme's canvas instead of a near-black window under a light theme.
const fs = require("node:fs");
const path = require("node:path");
const { writeFileAtomicSync } = require("./atomic-file.cjs");

// The canvas token of each theme (frontend/src/styles/index.css and the startup
// screen in frontend/index.html).
const WINDOW_BACKGROUND = Object.freeze({ light: "#e4dfd5", dark: "#1f1f1f" });

function knownTheme(value) {
  return value === "light" || value === "dark" ? value : "";
}

// The saved theme's canvas, or the system's when nothing is saved yet.
function windowBackground(saved, nativeTheme) {
  const theme = knownTheme(saved) || (nativeTheme?.shouldUseDarkColors === false ? "light" : "dark");
  return WINDOW_BACKGROUND[theme];
}

function createWindowThemeStore(file, { log = () => {} } = {}) {
  let cached;

  function read() {
    if (cached !== undefined) return cached;
    try {
      cached = knownTheme(JSON.parse(fs.readFileSync(file, "utf8"))?.theme);
    } catch {
      cached = "";
    }
    return cached;
  }

  // Returns the theme it keeps; an unknown value changes nothing.
  function save(value) {
    const theme = knownTheme(value);
    if (!theme || theme === read()) return read();
    cached = theme;
    try {
      fs.mkdirSync(path.dirname(file), { recursive: true });
      writeFileAtomicSync(file, JSON.stringify({ theme }), { durable: false });
    } catch (error) {
      log("warn", `Could not remember the window theme: ${error.message}`);
    }
    return theme;
  }

  return { read, save };
}

module.exports = { WINDOW_BACKGROUND, createWindowThemeStore, knownTheme, windowBackground };
