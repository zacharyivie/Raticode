/* global __dirname, process, console, setTimeout, clearTimeout */
// A dev-server hot update to the studio (src/pages/App.jsx or a module only it reaches)
// must swap the new code in place instead of reloading the whole window. App.jsx exports
// helpers beside its component, so React Fast Refresh used to reject the update, hand it
// to src/main.jsx, which has no exports and rejected it too, and Vite reloaded the page:
// the studio blanked for a moment, lost what was open, and the backend logged a broken
// pipe for each request the reload cut off. This loads the real index.html, main.jsx and
// App.jsx with the project's own Vite config (the backend is a stand-in that answers {}),
// then tells Vite App.jsx and useRemPane.js changed, and checks the window kept its page
// and the studio kept its mounted DOM.
require("../electron/tests/background-display.cjs").runInBackgroundDisplay();
const { testViteCacheDir } = require("../electron/tests/test-vite-cache.cjs");
const { app, BrowserWindow } = require("electron");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
app.disableHardwareAcceleration();
app.commandLine.appendSwitch("disable-dev-shm-usage");
app.commandLine.appendSwitch("no-sandbox");
app.commandLine.appendSwitch("disable-setuid-sandbox");
const FRONTEND = path.resolve(__dirname, "..");
process.chdir(FRONTEND);
// vite.config.js proxies /api to this address. Point it at a closed port so nothing here
// can reach a Raticode backend that is running on this computer; the stand-in below
// answers first anyway.
process.env.VITE_API_BASE_URL = "http://127.0.0.1:9";
const userData = fs.mkdtempSync(path.join(os.tmpdir(), "raticode-test-app-hot-update-"));
process.once("exit", () => fs.rmSync(userData, { recursive: true, force: true }));
app.setPath("userData", userData);
const deadline = setTimeout(() => { console.error("Timed out"); app.exit(1); }, 100000);
let server;

app.whenReady().then(async () => {
  const { createServer } = await import("vite");
  const hotMessages = [];
  server = await createServer({
    configLoader: "runner",
    cacheDir: testViteCacheDir("app-hot-update-vite"),
    logLevel: "error",
    root: FRONTEND,
    server: { host: "127.0.0.1", port: 0 },
    plugins: [{
      name: "app-hot-update-backend",
      configureServer(dev) {
        dev.middlewares.use((request, response, next) => {
          if (!request.url.startsWith("/api/")) return next();
          response.setHeader("Content-Type", "application/json");
          response.end("{}");
        });
        // What Vite tells the page: a full-reload is the bug.
        const send = dev.ws.send.bind(dev.ws);
        dev.ws.send = (payload, ...rest) => {
          if (payload && typeof payload === "object") hotMessages.push(payload.type);
          return send(payload, ...rest);
        };
      },
    }],
  });
  await server.listen();
  const win = new BrowserWindow({ width: 1280, height: 800, show: true, webPreferences: { partition: "app-hot-update", contextIsolation: true } });
  const errors = [];
  win.webContents.on("console-message", ({ level, message }) => { if (level === "error") errors.push(message); });
  let navigations = 0;
  win.webContents.on("did-start-navigation", ({ isMainFrame, isSameDocument }) => { if (isMainFrame && !isSameDocument) navigations += 1; });
  const evaluate = source => win.webContents.executeJavaScript(source, true);
  const pause = ms => new Promise(resolve => setTimeout(resolve, ms));
  const waitFor = async (source, message, ms = 40000) => {
    const end = Date.now() + ms;
    while (!(await evaluate(source).catch(() => false))) {
      if (Date.now() > end) assert.fail(`${message}. Console errors: ${errors.slice(-5).join(" | ")}`);
      await pause(100);
    }
  };
  await win.loadURL(server.resolvedUrls.local[0]);
  // The studio, not the startup animation or the crash page, is on screen.
  await waitFor("Boolean(document.querySelector('.studio-panes'))", "The studio never mounted");
  const loadsBefore = navigations;
  await evaluate("window.__appHotUpdateMark = 'kept'; window.__appHotUpdatePanes = document.querySelector('.studio-panes'); true");

  const updates = () => hotMessages.filter(type => type === "update").length;
  for (const file of ["src/pages/App.jsx", "src/lib/useRemPane.js"]) {
    const updatesBefore = updates();
    server.watcher.emit("change", path.join(FRONTEND, file));
    const end = Date.now() + 20000;
    while (updates() === updatesBefore && Date.now() < end) await pause(50);
    assert.ok(updates() > updatesBefore, `Vite sent no hot update after ${file} changed (messages: ${hotMessages.join(", ")})`);
    // Fast Refresh runs after a short debounce; a reload would have started by now too.
    await pause(2500);
    assert.ok(!hotMessages.includes("full-reload"), `Vite reloaded the page after ${file} changed (messages: ${hotMessages.join(", ")})`);
    assert.equal(navigations, loadsBefore, `The window loaded the page again after ${file} changed`);
    assert.equal(await evaluate("window.__appHotUpdateMark"), "kept", `The page was replaced after ${file} changed`);
    assert.equal(await evaluate("window.__appHotUpdatePanes === document.querySelector('.studio-panes')"), true,
      `The studio was mounted again from scratch after ${file} changed`);
  }
  console.log(`App hot update: ${updates()} hot updates applied in place without a page reload, passed.`);
  win.destroy(); await server.close(); clearTimeout(deadline); app.quit();
}).catch(async (error) => {
  console.error(error?.stack || error);
  await server?.close().catch(() => {});
  app.exit(1);
});
