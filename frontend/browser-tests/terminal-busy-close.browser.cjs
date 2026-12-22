/* global __dirname, process, console, clearTimeout, setTimeout, document, window, Event, HTMLInputElement */
// Closing a terminal that's running a program asks first, with the real terminal pane and
// xterm. The fixture's bridge answers the busy query from window.busyPrograms and records
// each session it was asked to close. Set RATICODE_TEST_TERMINAL_SCREENSHOTS to a folder to save
// what each question looks like.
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
process.chdir(path.resolve(__dirname, ".."));
// Keep Electron's caches out of the developer's own Electron folder.
const userData = fs.mkdtempSync(path.join(os.tmpdir(), "raticode-test-terminal-busy-"));
process.once("exit", () => fs.rmSync(userData, { recursive: true, force: true }));
app.setPath("userData", userData);
const screenshots = process.env.RATICODE_TEST_TERMINAL_SCREENSHOTS || "";
const deadline = setTimeout(() => { console.error("Timed out"); app.exit(1); }, 60000);
let server;
app.whenReady().then(async () => {
  const { createServer } = await import("vite");
  server = await createServer({
    cacheDir: testViteCacheDir("terminal-busy"),
    configFile: false,
    logLevel: "error",
    root: path.resolve(__dirname, ".."),
    server: { host: "127.0.0.1", port: 0 },
    plugins: [(await import("@vitejs/plugin-react")).default(), { name: "terminal-busy-fixture", configureServer(dev) {
      dev.middlewares.use(async (req, res, next) => {
        if (req.url !== "/") return next();
        res.setHeader("Content-Type", "text/html");
        res.end(await dev.transformIndexHtml("/", '<html><body><div id="root"></div><script type="module" src="/browser-tests/terminal-fixture.jsx"></script></body></html>'));
      });
    } }],
  });
  await server.listen();
  const win = new BrowserWindow({ width: 1000, height: 520, show: true, webPreferences: { sandbox: false, contextIsolation: true } });
  const errors = [];
  win.webContents.on("console-message", ({ level, message }) => { if (level === "error") errors.push(message); });
  await win.loadURL(server.resolvedUrls.local[0]);
  if (screenshots) await win.webContents.insertCSS("*, *::before, *::after { transition: none !important; }");
  const evaluate = fn => win.webContents.executeJavaScript(`Promise.resolve((${fn})())`).catch(error => { throw new Error(`${error.message} in ${fn}`); });
  const pause = ms => new Promise(resolve => setTimeout(resolve, ms));
  const waitFor = async (fn, message) => {
    for (let i = 0; i < 100; i++) {
      if (await evaluate(new Function(`return Boolean((${fn})());`))) return;
      await pause(50);
    }
    const seen = await evaluate(() => ({ closed: window.closedSessions, dialog: document.querySelector('[data-testid="confirm-dialog"]')?.textContent ?? null, tabs: [...document.querySelectorAll('aside[aria-label="Terminal tabs"] button span.truncate')].map(item => item.textContent) }));
    assert.fail(`${message}: ${JSON.stringify(seen)}`);
  };
  win.webContents.debugger.attach("1.3");
  await win.webContents.debugger.sendCommand("Emulation.setDeviceMetricsOverride", { width: 1000, height: 520, deviceScaleFactor: 1, mobile: false });
  await win.webContents.debugger.sendCommand("Emulation.setFocusEmulationEnabled", { enabled: true });
  const shot = async name => {
    if (!screenshots) return;
    win.webContents.invalidate();
    await pause(150);
    const image = await Promise.race([win.webContents.capturePage(), pause(5000).then(() => null)]);
    if (!image) { console.error(`No screenshot for ${name}`); return; }
    fs.mkdirSync(screenshots, { recursive: true });
    fs.writeFileSync(path.join(screenshots, `${name}.png`), image.toPNG());
  };
  const tabNames = () => evaluate(() => [...document.querySelectorAll('aside[aria-label="Terminal tabs"] button span.truncate')].map(item => item.textContent).filter(name => name !== "fixture"));
  const question = () => evaluate(() => {
    const dialog = document.querySelector('[data-testid="confirm-dialog"]');
    if (!dialog) return null;
    return {
      buttons: [...dialog.querySelectorAll("button")].map(button => button.textContent.trim()),
      focused: document.activeElement?.closest('[data-testid="confirm-dialog"]') ? document.activeElement.textContent.trim() : null,
      message: dialog.querySelector("p").textContent,
    };
  });
  const clickButton = label => evaluate(new Function(`[...document.querySelectorAll("button")].find(item => item.textContent.trim() === ${JSON.stringify(label)}).click();`));
  const clickMenuItem = label => evaluate(new Function(`[...document.querySelectorAll('[role="menuitem"]')].find(item => item.textContent.trim() === ${JSON.stringify(label)}).click();`));
  const rightClick = selector => evaluate(new Function(`
    const target = ${selector};
    const box = target.getBoundingClientRect();
    target.dispatchEvent(new MouseEvent("contextmenu", { bubbles: true, cancelable: true, clientX: box.left + 20, clientY: box.top + 10 }));
  `));
  const activeRow = 'document.querySelector(\'aside[aria-label="Terminal tabs"] .bg-indigo-50\')';
  const groupHeader = 'document.querySelector(\'aside[aria-label="Terminal tabs"] section\').firstElementChild';

  await waitFor(() => window.sessionReady() && document.querySelector('aside[aria-label="Terminal tabs"] .bg-indigo-50 button span.truncate')?.textContent === "bash 1", "The terminal session must start");

  // Name the terminal Dev server, then run node in it.
  await rightClick(activeRow);
  await waitFor(() => document.querySelector('[role="menuitem"]'), "The tab menu must open");
  await clickMenuItem("Rename terminal");
  await waitFor(() => document.querySelector(".terminal-rename-input"), "Rename must open the name field");
  await evaluate(() => {
    const input = document.querySelector(".terminal-rename-input");
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set.call(input, "Dev server");
    input.dispatchEvent(new Event("input", { bubbles: true }));
    input.blur();
  });
  await waitFor(() => document.querySelector('aside[aria-label="Terminal tabs"] .bg-indigo-50 button span.truncate')?.textContent === "Dev server", "The tab must take the new name");
  await evaluate(() => { window.busyPrograms["fixture-session"] = "node"; });

  // The tab's close button asks, naming the program; Cancel is focused and keeps it.
  await evaluate(() => document.querySelector('button[aria-label="Close Dev server"]').click());
  await waitFor(() => document.querySelector('[data-testid="confirm-dialog"]'), "Closing a busy terminal must ask first");
  assert.deepEqual(await question(), {
    buttons: ["Cancel", "Stop and close"],
    focused: "Cancel",
    message: "node is still running in Dev server. Close it and stop node?",
  });
  await shot("1-close-busy-terminal");
  await clickButton("Cancel");
  await waitFor(() => !document.querySelector('[data-testid="confirm-dialog"]'), "Cancel must close the question");
  assert.deepEqual(await tabNames(), ["Dev server"], "Cancel keeps the terminal");
  assert.deepEqual(await evaluate(() => window.closedSessions), [], "Cancel stops nothing");

  // Close terminal in the tab menu asks too; Stop and close closes it.
  await rightClick(activeRow);
  await waitFor(() => document.querySelector('[role="menuitem"]'), "The tab menu must open");
  await clickMenuItem("Close terminal");
  await waitFor(() => document.querySelector('[data-testid="confirm-dialog"]'), "Close terminal must ask first");
  assert.equal((await question()).message, "node is still running in Dev server. Close it and stop node?");
  await clickButton("Stop and close");
  await waitFor(() => !document.querySelector('button[aria-label="Close Dev server"]'), "Stop and close must close the terminal");
  assert.deepEqual(await evaluate(() => window.closedSessions), ["fixture-session"]);

  // An idle terminal closes with no question.
  await clickButton("New terminal");
  await waitFor(() => window.sessionId === "fixture-session-2" && document.querySelector('button[aria-label="Close bash 2"]'), "A new terminal must start");
  await evaluate(() => document.querySelector('button[aria-label="Close bash 2"]').click());
  await waitFor(() => !document.querySelector('button[aria-label="Close bash 2"]'), "An idle terminal must close");
  assert.equal(await question(), null, "An idle terminal closes without asking");
  assert.deepEqual(await evaluate(() => window.closedSessions), ["fixture-session", "fixture-session-2"]);

  // Delete group and terminals names every busy terminal in the group.
  await clickButton("New terminal");
  await waitFor(() => window.sessionId === "fixture-session-3" && document.querySelector('button[aria-label="Close bash 3"]'), "A third terminal must start");
  await evaluate(() => document.querySelector('button[aria-label="New terminal"]').click());
  await waitFor(() => window.sessionId === "fixture-session-4" && document.querySelector('button[aria-label="Close bash 4"]'), "A fourth terminal must start");
  await evaluate(() => { window.busyPrograms = { "fixture-session-3": "vim", "fixture-session-4": "npm" }; });
  await rightClick(groupHeader);
  await waitFor(() => document.querySelector('[role="menuitem"]'), "The group menu must open");
  await clickMenuItem("Delete group and terminals");
  await waitFor(() => document.querySelector('[data-testid="confirm-dialog"]'), "Deleting a group with busy terminals must ask first");
  assert.deepEqual(await question(), {
    buttons: ["Cancel", "Stop and delete"],
    focused: "Cancel",
    message: "Programs are still running in 2 terminals: vim in bash 3 and npm in bash 4. Delete fixture and its terminals and stop them?",
  });
  await shot("2-delete-busy-group");
  await clickButton("Cancel");
  await waitFor(() => !document.querySelector('[data-testid="confirm-dialog"]'), "Cancel must close the question");
  assert.deepEqual(await tabNames(), ["bash 3", "bash 4"], "Cancel keeps the group's terminals");
  await rightClick(groupHeader);
  await waitFor(() => document.querySelector('[role="menuitem"]'), "The group menu must open");
  await clickMenuItem("Delete group and terminals");
  await waitFor(() => document.querySelector('[data-testid="confirm-dialog"]'), "The question must come back");
  await clickButton("Stop and delete");
  await waitFor(() => !document.querySelector('aside[aria-label="Terminal tabs"] button[aria-label^="Close"]'), "Stop and delete must remove the group's terminals");
  assert.deepEqual(await evaluate(() => window.closedSessions.slice(2).sort()), ["fixture-session-3", "fixture-session-4"]);

  assert.deepEqual(errors, []);
  console.log("Terminal busy close: Close terminal, Cancel, Stop and close, idle close and Delete group passed.");
  win.destroy(); await server.close(); clearTimeout(deadline); app.quit();
}).catch(async error => { console.error(error); if (server) await server.close(); app.exit(1); });
