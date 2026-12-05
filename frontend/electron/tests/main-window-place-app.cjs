// One start of the real desktop entry point for main-window-place.test.cjs, which runs
// it several times with the same profile and data folder. It prints the main window's
// state as `MAIN_WINDOW_PLACE {json}` and, when RATICODE_WINDOW_RESIZE is set
// ("900x700"), unmaximizes the window to that size and closes it first.
const fs = require("node:fs");
const path = require("node:path");
const http = require("node:http");
// main-window-place.test.cjs already starts this on a hidden display; run directly, it moves there.
require("./background-display.cjs").runInBackgroundDisplay();
const { app } = require("electron");

const profile = process.env.RATICODE_WINDOW_PROFILE;
if (!profile) throw new Error("RATICODE_WINDOW_PROFILE names the test's profile folder.");
app.setPath("userData", profile);
fs.mkdirSync(path.join(profile, "logs"), { recursive: true });
app.setPath("logs", path.join(profile, "logs"));
app.disableHardwareAcceleration();
app.commandLine.appendSwitch("no-sandbox");
app.commandLine.appendSwitch("disable-dev-shm-usage");
process.env.GOFER_ELECTRON_MODE = "production";
process.env.GOFER_DATA_DIR = path.join(profile, "data");
const record = path.join(profile, "data", "main-window.json");
const resize = /^(\d+)x(\d+)$/.exec(process.env.RATICODE_WINDOW_RESIZE || "");
const timer = setTimeout(() => { console.error("The main window place test timed out"); app.exit(1); }, 30000);
const api = http.createServer((_request, response) => {
  response.setHeader("Content-Type", "application/json");
  response.setHeader("Access-Control-Allow-Origin", "*");
  response.end(JSON.stringify({ workflows: [], providers: [], runs: [], queue: [], entries: [] }));
});

const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
async function until(check, ms = 5000) {
  const end = Date.now() + ms;
  while (!check() && Date.now() < end) await pause(50);
  return check();
}
// Xvfb has no window manager, and on X11 Chromium only asks one to maximize, so
// isMaximized() stays false there. The test also reads whether main.js asked.
let maximizeCalls = 0;
function state(window) {
  return { bounds: window.getBounds(), maximized: window.isMaximized(), maximizeRequested: maximizeCalls > 0, visible: window.isVisible() };
}

async function run() {
  await new Promise((resolve) => api.listen(0, "127.0.0.1", resolve));
  process.env.GOFER_API_BASE_URL = `http://127.0.0.1:${api.address().port}`;
  const created = new Promise((resolve) => app.once("browser-window-created", (_event, window) => {
    const maximize = window.maximize.bind(window);
    window.maximize = () => { maximizeCalls += 1; maximize(); };
    resolve(window);
  }));
  const hadRecord = fs.existsSync(record);
  await import("../main.js");
  const window = await created;
  await until(() => window.isVisible());
  // A window manager can take a moment to maximize a window; wait for it.
  await until(() => window.isMaximized(), hadRecord ? 1000 : 5000);
  const opened = state(window);
  let saved = null;
  if (resize) {
    const [width, height] = [Number(resize[1]), Number(resize[2])];
    // Xvfb has no window manager, and Chromium leaves unmaximizing a shown X11 window
    // to one, so the window is unmaximized while hidden, the way it works with or without.
    window.hide();
    window.unmaximize();
    window.setBounds({ x: 120, y: 90, width, height });
    window.show();
    await until(() => window.isVisible() && !window.isMaximized() && window.getBounds().width === width && window.getBounds().height === height);
    // Closing Raticode's window hides it in the tray; it saves its place first.
    window.close();
    await until(() => !window.isVisible());
    saved = JSON.parse(fs.readFileSync(record, "utf8"));
  }
  clearTimeout(timer);
  console.log(`MAIN_WINDOW_PLACE ${JSON.stringify({ hadRecord, opened, saved })}`);
  api.close();
  app.exit(0);
}

run().catch((error) => { console.error(error); api.close(); app.exit(1); });
