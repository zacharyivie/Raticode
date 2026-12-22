/* global __dirname, process, console, clearTimeout, setTimeout, document, window, localStorage, DragEvent, DataTransfer */
// Terminal tabs coming back with the real xterm: open two terminals, rename one, put it in
// a renamed group of its own and cd into a subfolder, then remount the pane (as a Terminal
// location switch does) and reload the window. Both tabs must come back with the same
// names and groups, and the fixture's create calls must ask for the saved folders. Set
// RATICODE_TEST_TERMINAL_SCREENSHOTS to a folder to save what each step looks like.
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
// Keep Electron's caches and local storage out of the developer's own Electron folder.
const userData = fs.mkdtempSync(path.join(os.tmpdir(), "raticode-test-terminal-restore-"));
process.once("exit", () => fs.rmSync(userData, { recursive: true, force: true }));
app.setPath("userData", userData);
const screenshots = process.env.RATICODE_TEST_TERMINAL_SCREENSHOTS || "";
const deadline = setTimeout(() => { console.error("Timed out"); app.exit(1); }, 60000);
let server;
app.whenReady().then(async () => {
  const { createServer } = await import("vite");
  server = await createServer({
    cacheDir: testViteCacheDir("terminal-restore"),
    configFile: false,
    logLevel: "error",
    root: path.resolve(__dirname, ".."),
    server: { host: "127.0.0.1", port: 0 },
    plugins: [(await import("@vitejs/plugin-react")).default(), { name: "terminal-restore-fixture", configureServer(dev) {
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
  const noTransitions = () => (screenshots ? win.webContents.insertCSS("*, *::before, *::after { transition: none !important; }") : null);
  await noTransitions();
  const evaluate = fn => win.webContents.executeJavaScript(`Promise.resolve((${fn})())`).catch(error => { throw new Error(`${error.message} in ${fn}`); });
  const pause = ms => new Promise(resolve => setTimeout(resolve, ms));
  const waitFor = async (fn, message) => {
    for (let i = 0; i < 100; i++) {
      if (await evaluate(new Function(`return Boolean((${fn})());`))) return;
      await pause(50);
    }
    const seen = await evaluate(() => ({ calls: window.createCalls, groups: [...document.querySelectorAll('aside[aria-label="Terminal tabs"] section')].map(section => section.getAttribute("aria-label")) }));
    assert.fail(`${message}: ${JSON.stringify(seen)}`);
  };
  win.webContents.debugger.attach("1.3");
  await win.webContents.debugger.sendCommand("Emulation.setDeviceMetricsOverride", { width: 1000, height: 520, deviceScaleFactor: 1, mobile: false });
  await win.webContents.debugger.sendCommand("Emulation.setFocusEmulationEnabled", { enabled: true });
  const shot = async name => {
    if (!screenshots) return;
    win.webContents.invalidate();
    await pause(150);
    // The headless platform sometimes has no frame to capture yet (UnknownVizError).
    let image = null;
    for (let tries = 0; tries < 5 && !image; tries++) {
      image = await Promise.race([win.webContents.capturePage(), pause(5000).then(() => null)]).catch(() => null);
      if (!image) await pause(300);
    }
    if (!image) { console.error(`No screenshot for ${name}`); return; }
    fs.mkdirSync(screenshots, { recursive: true });
    fs.writeFileSync(path.join(screenshots, `${name}.png`), image.toPNG());
  };
  // Each group's name and its terminals' names, in the order the list shows them.
  const tabList = () => evaluate(() => [...document.querySelectorAll('aside[aria-label="Terminal tabs"] section')].map(section => ({
    group: section.getAttribute("aria-label").replace(/ terminals$/, ""),
    tabs: [...section.querySelectorAll("[draggable] button span.flex-1")].map(item => item.textContent),
  })));
  const activeName = () => evaluate(() => document.querySelector('aside[aria-label="Terminal tabs"] .bg-indigo-50 button span.truncate')?.textContent ?? null);
  const clickMenuItem = label => evaluate(new Function(`[...document.querySelectorAll('[role="menuitem"]')].find(item => item.textContent.trim() === ${JSON.stringify(label)}).click();`));
  const rightClick = selector => evaluate(new Function(`
    const target = ${selector};
    const box = target.getBoundingClientRect();
    target.dispatchEvent(new MouseEvent("contextmenu", { bubbles: true, cancelable: true, clientX: box.left + 20, clientY: box.top + 10 }));
  `));
  const typeName = name => evaluate(new Function(`
    const input = document.querySelector(".terminal-rename-input");
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set.call(input, ${JSON.stringify(name)});
    input.dispatchEvent(new Event("input", { bubbles: true }));
    input.blur();
  `));
  // Every line a terminal's xterm holds.
  const terminalText = index => evaluate(new Function(`
    const buffer = window.terminals.at(${index}).buffer.active;
    const lines = [];
    for (let row = 0; row < buffer.length; row++) lines.push(buffer.getLine(row)?.translateToString(true) ?? "");
    return lines.join("\\n");
  `));
  const activeRow = 'document.querySelector(\'aside[aria-label="Terminal tabs"] .bg-indigo-50\')';
  const listArea = 'document.querySelector(\'aside[aria-label="Terminal tabs"] .workflow-scrollbar\')';
  const sectionHeader = group => `document.querySelector('section[aria-label=${JSON.stringify(`${group} terminals`)}]').firstElementChild`;

  // Two terminals in the project's group.
  await waitFor(() => window.sessionReady() && document.querySelector('aside[aria-label="Terminal tabs"] .bg-indigo-50 button span.truncate')?.textContent === "bash 1", "The first terminal must start");
  await evaluate(() => document.querySelector('button[aria-label="New terminal"]').click());
  await waitFor(() => window.createCalls.length === 2 && document.querySelector('aside[aria-label="Terminal tabs"] .bg-indigo-50 button span.truncate')?.textContent === "bash 2", "A second terminal must start");

  // Rename the second one Build.
  await rightClick(activeRow);
  await waitFor(() => document.querySelector('[role="menuitem"]'), "The tab menu must open");
  await clickMenuItem("Rename terminal");
  await waitFor(() => document.querySelector(".terminal-rename-input"), "Rename must open the name field");
  await typeName("Build");
  await waitFor(() => document.querySelector('aside[aria-label="Terminal tabs"] .bg-indigo-50 button span.truncate')?.textContent === "Build", "The tab must take the new name");

  // Add a group, name it Servers, and drag Build into it.
  await rightClick(listArea);
  await waitFor(() => document.querySelector('[role="menuitem"]'), "The list menu must open");
  await clickMenuItem("Add new group");
  await waitFor(() => document.querySelector('section[aria-label="Group 1 terminals"]'), "Group 1 must appear");
  await rightClick(sectionHeader("Group 1"));
  await waitFor(() => document.querySelector('[role="menuitem"]'), "The group menu must open");
  await clickMenuItem("Rename group");
  await waitFor(() => document.querySelector(".terminal-rename-input"), "Rename group must open the name field");
  await typeName("Servers");
  await waitFor(() => document.querySelector('section[aria-label="Servers terminals"]'), "The group must take the new name");
  await evaluate(() => {
    window.dragData = new DataTransfer();
    const row = [...document.querySelectorAll('aside[aria-label="Terminal tabs"] [draggable="true"]')].find(item => item.textContent.includes("Build"));
    row.dispatchEvent(new DragEvent("dragstart", { bubbles: true, cancelable: true, dataTransfer: window.dragData }));
  });
  await pause(50);
  await evaluate(() => {
    const target = document.querySelector('section[aria-label="Servers terminals"]');
    for (const type of ["dragenter", "dragover", "drop"]) target.dispatchEvent(new DragEvent(type, { bubbles: true, cancelable: true, dataTransfer: window.dragData }));
  });
  await waitFor(() => document.querySelector('section[aria-label="Servers terminals"] [draggable]')?.textContent.includes("Build"), "Build must move to Servers");
  const before = await tabList();
  assert.deepEqual(before, [
    { group: "fixture", tabs: ["bash 1"] },
    { group: "Servers", tabs: ["Build"] },
  ]);

  // Build's shell prints something secret and moves into src.
  await evaluate(() => window.printInTerminal("export TOKEN=do-not-save\r\n\x1b]633;P;Cwd=/fixture/src\x07"));
  await waitFor(() => localStorage.getItem("raticode.terminalTabs.v1")?.includes("/fixture/src"), "The folder must be saved");
  assert.doesNotMatch(await evaluate(() => localStorage.getItem("raticode.terminalTabs.v1")), /do-not-save|TOKEN/, "No output is saved");
  await shot("1-before");

  // The pane goes away and comes back, as a Terminal location switch does.
  await evaluate(() => window.remountTerminals());
  await waitFor(() => window.createCalls.length === 4 && window.closedSessions.length === 2, "Both terminals must close and start again");
  const remounted = await evaluate(() => window.createCalls.slice(2).map(call => call.cwd));
  assert.deepEqual(remounted, ["/fixture", "/fixture/src"], "Each new shell starts in its terminal's last folder");
  await waitFor(() => document.querySelectorAll('aside[aria-label="Terminal tabs"] [draggable]').length === 2 && [...document.querySelectorAll('aside[aria-label="Terminal tabs"] [draggable] span.flex-1')].map(item => item.textContent).join() === "bash 1,Build", "The tabs must take their names again");
  assert.deepEqual(await tabList(), before, "Both terminals come back with the same names and groups");
  assert.equal(await activeName(), "Build", "The terminal that was showing shows again");
  await waitFor(() => window.terminals.at(-1).buffer.active.getLine(0)?.translateToString(true).includes("Restored · new shell in src"), "The restored terminal must say so");
  const buildText = await terminalText(-1);
  assert.match(buildText, /^── Restored · new shell in src ─+$/m);
  assert.doesNotMatch(buildText, /do-not-save/, "The old output doesn't come back");
  assert.match(await terminalText(-2), /^── Restored · new shell in fixture ─+$/m);
  await shot("2-remounted");

  // A new terminal takes the next number, after the restored ones.
  await evaluate(() => document.querySelector('button[aria-label="New terminal"]').click());
  await waitFor(() => window.createCalls.length === 5 && document.querySelector('aside[aria-label="Terminal tabs"] .bg-indigo-50 button span.truncate')?.textContent === "bash 3", "A new terminal must be bash 3");
  assert.doesNotMatch(await terminalText(-1), /Restored/, "A brand-new terminal has no restored line");
  await evaluate(() => document.querySelector('button[aria-label="Close bash 3"]').click());
  await waitFor(() => !document.querySelector('button[aria-label="Close bash 3"]'), "bash 3 must close");

  // A window reload brings them back too, with their folders.
  win.webContents.reload();
  await new Promise(resolve => win.webContents.once("did-finish-load", resolve));
  await noTransitions();
  await waitFor(() => window.createCalls?.length === 2 && [...document.querySelectorAll('aside[aria-label="Terminal tabs"] [draggable] span.flex-1')].map(item => item.textContent).join() === "bash 1,Build", "The terminals must come back after a reload");
  assert.deepEqual(await evaluate(() => window.createCalls.map(call => call.cwd)), ["/fixture", "/fixture/src"]);
  assert.deepEqual(await tabList(), before);
  await shot("3-reloaded");

  assert.deepEqual(errors, []);
  console.log("Terminal restore: names, groups, folders and no output came back after a remount and a reload passed.");
  win.destroy(); await server.close(); clearTimeout(deadline); app.quit();
}).catch(async error => { console.error(error); if (server) await server.close(); app.exit(1); });
