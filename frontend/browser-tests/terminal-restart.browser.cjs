/* global __dirname, process, console, clearTimeout, setTimeout, document, window, MouseEvent, Event, HTMLInputElement */
// Restarting a terminal in place with the real xterm: end the shell, start a new one with
// Enter and with Restart terminal, and retry a shell that didn't start. The fixture's
// bridge records each create call, so the test checks the folder and shell it was asked
// for. Set RATICODE_TEST_TERMINAL_SCREENSHOTS to a folder to save what each step looks like.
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
const userData = fs.mkdtempSync(path.join(os.tmpdir(), "raticode-test-terminal-restart-"));
process.once("exit", () => fs.rmSync(userData, { recursive: true, force: true }));
app.setPath("userData", userData);
const screenshots = process.env.RATICODE_TEST_TERMINAL_SCREENSHOTS || "";
const deadline = setTimeout(() => { console.error("Timed out"); app.exit(1); }, 60000);
let server;
app.whenReady().then(async () => {
  const { createServer } = await import("vite");
  server = await createServer({
    cacheDir: testViteCacheDir("terminal-restart"),
    configFile: false,
    logLevel: "error",
    root: path.resolve(__dirname, ".."),
    server: { host: "127.0.0.1", port: 0 },
    plugins: [(await import("@vitejs/plugin-react")).default(), { name: "terminal-restart-fixture", configureServer(dev) {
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
  // The headless platform draws only after a change and CSS transitions move only while
  // it draws, so a screenshot could catch a tab row partway through its colour change.
  if (screenshots) await win.webContents.insertCSS("*, *::before, *::after { transition: none !important; }");
  const evaluate = fn => win.webContents.executeJavaScript(`Promise.resolve((${fn})())`).catch(error => { throw new Error(`${error.message} in ${fn}`); });
  const pause = ms => new Promise(resolve => setTimeout(resolve, ms));
  const waitFor = async (fn, message) => {
    for (let i = 0; i < 100; i++) {
      if (await evaluate(new Function(`return Boolean((${fn})());`))) return;
      await pause(50);
    }
    const seen = await evaluate(() => ({ calls: window.createCalls, tabs: [...document.querySelectorAll('aside[aria-label="Terminal tabs"] button[title]')].map(item => item.textContent) }));
    assert.fail(`${message}: ${JSON.stringify(seen)}`);
  };
  win.webContents.debugger.attach("1.3");
  await win.webContents.debugger.sendCommand("Emulation.setDeviceMetricsOverride", { width: 1000, height: 520, deviceScaleFactor: 1, mobile: false });
  await win.webContents.debugger.sendCommand("Emulation.setFocusEmulationEnabled", { enabled: true });
  // Enter as the keyboard sends it, to whatever has focus.
  const pressEnter = async () => {
    const event = { code: "Enter", key: "Enter", windowsVirtualKeyCode: 13 };
    await win.webContents.debugger.sendCommand("Input.dispatchKeyEvent", { ...event, type: "keyDown", text: "\r" });
    await win.webContents.debugger.sendCommand("Input.dispatchKeyEvent", { ...event, type: "keyUp" });
    await pause(50);
  };
  const shot = async name => {
    if (!screenshots) return;
    await pause(150);
    const image = await Promise.race([win.webContents.capturePage(), pause(5000).then(() => null)]);
    if (!image) { console.error(`No screenshot for ${name}`); return; }
    fs.mkdirSync(screenshots, { recursive: true });
    fs.writeFileSync(path.join(screenshots, `${name}.png`), image.toPNG());
  };
  // Every line xterm holds, scrollback included.
  const terminalText = () => evaluate(() => {
    const terminal = window.terminals.at(-1);
    const buffer = terminal.buffer.active;
    const lines = [];
    for (let row = 0; row < buffer.length; row++) lines.push(buffer.getLine(row)?.translateToString(true) ?? "");
    return lines.join("\n");
  });
  const tabRow = () => evaluate(() => {
    const row = document.querySelector('aside[aria-label="Terminal tabs"] .bg-indigo-50');
    const status = row?.querySelector("[data-terminal-status]");
    return {
      group: row?.closest("section")?.getAttribute("aria-label") ?? null,
      label: row?.querySelector("button span.truncate")?.textContent ?? null,
      status: status ? { label: status.getAttribute("aria-label"), text: status.textContent } : null,
    };
  });
  const openTabMenu = () => evaluate(() => {
    const row = document.querySelector('aside[aria-label="Terminal tabs"] .bg-indigo-50');
    const box = row.getBoundingClientRect();
    row.dispatchEvent(new MouseEvent("contextmenu", { bubbles: true, cancelable: true, clientX: box.left + 20, clientY: box.top + 10 }));
  });
  const menuItems = () => evaluate(() => [...document.querySelectorAll('[role="menuitem"]')].map(item => item.textContent.trim()));
  const clickMenuItem = label => evaluate(new Function(`[...document.querySelectorAll('[role="menuitem"]')].find(item => item.textContent.trim() === ${JSON.stringify(label)}).click();`));
  const clickButton = label => evaluate(new Function(`[...document.querySelectorAll("button")].find(item => item.textContent.trim() === ${JSON.stringify(label)}).click();`));
  const focusTerminal = () => evaluate(() => document.querySelector(".terminal-host:not(.invisible) .xterm-helper-textarea").focus());
  const alertText = () => evaluate(() => document.querySelector('[role="alert"]')?.textContent ?? null);

  await waitFor(() => window.sessionReady() && window.createCalls.length === 1, "The terminal session must start");
  const first = await evaluate(() => window.createCalls[0]);
  assert.equal(first.cwd, "/fixture");
  assert.equal(first.shell, "system", "The first shell is the Settings › Terminal shell");
  await waitFor(() => document.querySelector('aside[aria-label="Terminal tabs"] .bg-indigo-50 button span.truncate')?.textContent === "bash 1", "The tab takes the shell's name");
  const firstGroup = (await tabRow()).group;

  // The shell reports a folder inside the project, prints, then exits with code 3.
  await evaluate(() => window.printInTerminal("old output line\r\n\x1b]633;P;Cwd=/fixture/src\x07"));
  await evaluate(() => window.exitShell(3));
  await waitFor(() => document.querySelector("[data-terminal-status]")?.textContent === "Exited (3)", "The tab must be marked Exited with its code");
  let row = await tabRow();
  assert.deepEqual(row.status, { label: "Exited with code 3", text: "Exited (3)" });
  assert.equal(row.label, "bash 1");
  await waitFor(() => document.querySelector(".xterm-rows").textContent.includes("Process exited with code 3. Press Enter to start a new shell."), "The terminal must say how to start a new shell");
  assert.match(await terminalText(), /old output line\nProcess exited with code 3\. Press Enter to start a new shell\.\n/, "The notice follows the output without a blank line");
  await shot("1-exited");

  // Typing does nothing to the ended shell; Enter starts a new one in the reported folder.
  await focusTerminal();
  await pressEnter();
  await waitFor(() => window.createCalls.length === 2, "Enter must start a new shell");
  let call = await evaluate(() => window.createCalls[1]);
  assert.equal(call.cwd, "/fixture/src", "A new shell starts in the last folder inside the project");
  assert.equal(call.shell, "system");
  await waitFor(() => !document.querySelector("[data-terminal-status]"), "A running shell's tab has no marker");
  row = await tabRow();
  assert.equal(row.label, "bash 1", "The tab keeps its name");
  assert.equal(row.group, firstGroup, "The tab stays in its group");
  let text = await terminalText();
  assert.match(text, /old output line[\s\S]*Process exited with code 3[\s\S]*── New shell in src ─+/, "The old output stays above the separator");
  assert.deepEqual(await evaluate(() => window.terminals.length), 1, "The same terminal shows the new shell");
  assert.deepEqual(await evaluate(() => window.shellInput), [], "Enter isn't sent to any shell");
  await evaluate(() => window.printInTerminal("new shell prompt $ "));
  await shot("2-restarted");

  // Rename the tab, then a shell that ends outside the project restarts from the menu.
  await openTabMenu();
  await waitFor(() => document.querySelector('[role="menuitem"]'), "The tab menu must open");
  assert.deepEqual(await menuItems(), ["Rename terminal", "Close terminal"], "A running terminal has no Restart terminal");
  await clickMenuItem("Rename terminal");
  await waitFor(() => document.querySelector(".terminal-rename-input"), "Rename must open the name field");
  await evaluate(() => {
    const input = document.querySelector(".terminal-rename-input");
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set.call(input, "Build");
    input.dispatchEvent(new Event("input", { bubbles: true }));
    input.blur();
  });
  await waitFor(() => document.querySelector('aside[aria-label="Terminal tabs"] .bg-indigo-50 button span.truncate')?.textContent === "Build", "The tab must take the new name");
  await evaluate(() => window.printInTerminal("\x1b]633;P;Cwd=/elsewhere\x07"));
  await evaluate(() => window.exitShell(0));
  await waitFor(() => document.querySelector("[data-terminal-status]")?.textContent === "Exited (0)", "A shell that exits with 0 is marked too");
  await openTabMenu();
  await waitFor(() => document.querySelector('[role="menuitem"]'), "The tab menu must open");
  assert.deepEqual(await menuItems(), ["Restart terminal", "Rename terminal", "Close terminal"]);
  await shot("3-restart-menu");
  await clickMenuItem("Restart terminal");
  await waitFor(() => window.createCalls.length === 3, "Restart terminal must start a new shell");
  call = await evaluate(() => window.createCalls[2]);
  assert.equal(call.cwd, "/fixture", "A folder outside the project falls back to the project folder");
  await waitFor(() => !document.querySelector("[data-terminal-status]") && !document.querySelector('[role="menu"]'), "The menu closes and the marker goes");
  row = await tabRow();
  assert.equal(row.label, "Build", "A name the user gave stays");
  assert.equal(row.group, firstGroup);

  // A new shell that can't start shows why, with Try again, and Settings for a shell error.
  await evaluate(() => { window.createErrors.push("Choose the system shell, bash, or zsh."); });
  await evaluate(() => window.exitShell(1));
  await waitFor(() => document.querySelector("[data-terminal-status]"), "The tab must be marked Exited");
  await focusTerminal();
  await pressEnter();
  await waitFor(() => document.querySelector('[role="alert"]'), "A shell that didn't start must say so");
  assert.equal(await alertText(), "Couldn't start the terminal. Choose the system shell, bash, or zsh.Open Settings › TerminalTry again");
  assert.deepEqual((await tabRow()).status, { label: "Couldn't start", text: "Failed" });
  assert.match(await terminalText(), /Could not start the terminal\. Choose the system shell, bash, or zsh\./);
  await shot("4-shell-error");
  await clickButton("Open Settings › Terminal");
  assert.equal(await evaluate(() => window.terminalSettingsRequests), 1, "The button opens Settings › Terminal");
  const before = await evaluate(() => window.createCalls.length);
  await clickButton("Try again");
  await waitFor(new Function(`return window.createCalls.length === ${before + 1} && !document.querySelector('[role="alert"]');`), "Try again must start the shell again");
  assert.equal((await evaluate(() => window.createCalls.at(-1))).cwd, "/fixture");
  await waitFor(() => !document.querySelector("[data-terminal-status]"), "The marker goes once the shell runs");

  // A brand-new terminal whose first shell doesn't start offers Try again too. A folder
  // error isn't about the shell, so there's no Settings button.
  await evaluate(() => { window.createErrors.push("Terminal directory is not a folder: /fixture"); });
  await evaluate(() => document.querySelector('button[aria-label="New terminal"]').click());
  await waitFor(() => document.querySelector('[role="alert"]'), "A new terminal that didn't start must say so");
  assert.equal(await alertText(), "Couldn't start the terminal. Terminal directory is not a folder: /fixtureTry again");
  assert.deepEqual((await tabRow()).status, { label: "Couldn't start", text: "Failed" });
  await shot("5-start-error");
  const tries = await evaluate(() => window.createCalls.length);
  await clickButton("Try again");
  await waitFor(new Function(`return window.createCalls.length === ${tries + 1} && !document.querySelector('[role="alert"]');`), "Try again must call create again");
  call = await evaluate(() => window.createCalls.at(-1));
  assert.equal(call.cwd, "/fixture");
  await waitFor(() => !document.querySelector("[data-terminal-status]"), "The new terminal runs");

  // Closing a tab whose shell ended closes nothing in the main process.
  await evaluate(() => { window.closedSessions = []; });
  await evaluate(() => window.exitShell(0));
  await waitFor(() => document.querySelector("[data-terminal-status]"), "The tab must be marked Exited");
  const closing = await evaluate(() => document.querySelector('aside[aria-label="Terminal tabs"] .bg-indigo-50 button[aria-label^="Close"]').getAttribute("aria-label"));
  await evaluate(new Function(`document.querySelector('button[aria-label=${JSON.stringify(closing)}]').click();`));
  await waitFor(() => document.querySelectorAll('aside[aria-label="Terminal tabs"] button[aria-label^="Close"]').length === 1, "The tab must close");
  assert.deepEqual(await evaluate(() => window.closedSessions), [], "An ended shell isn't closed again");

  assert.deepEqual(errors, []);
  console.log("Terminal restart: Exited marker, Enter, Restart terminal, folder choice, Try again and Settings passed.");
  win.destroy(); await server.close(); clearTimeout(deadline); app.quit();
}).catch(async error => { console.error(error); if (server) await server.close(); app.exit(1); });
