/* global __dirname, process, console, clearTimeout, setTimeout, document, window, KeyboardEvent */
// Reopen closed tab in the code editor, with the real Monaco editor: Mod+Shift+T brings a
// closed file back at its cursor line, Close all comes back one press per tab, the tab
// menu offers it, a deleted file is skipped with a notice, and Settings > Keybindings
// lists it without a conflict. Set RATICODE_TEST_REOPEN_SHOTS to a folder to save screenshots.
require("../electron/tests/background-display.cjs").runInBackgroundDisplay();
const { testViteCacheDir } = require("../electron/tests/test-vite-cache.cjs");
const { app, BrowserWindow } = require("electron");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
app.disableHardwareAcceleration();
app.commandLine.appendSwitch("disable-dev-shm-usage");
app.commandLine.appendSwitch("no-sandbox");
app.commandLine.appendSwitch("disable-setuid-sandbox");
// Chromium's headless platform (for sandboxes without Xvfb) has no screen size of its own.
if (process.argv.includes("--ozone-platform=headless")) app.commandLine.appendSwitch("ozone-override-screen-size", "1280,900");
process.chdir(path.resolve(__dirname, ".."));
const deadline = setTimeout(() => { console.error("Reopen closed tabs test timed out"); app.exit(1); }, 90000);
const shots = process.env.RATICODE_TEST_REOPEN_SHOTS || "";
let server;

const wait = ms => new Promise(resolve => setTimeout(resolve, ms));

app.whenReady().then(async () => {
  const { createServer } = await import("vite");
  const { monacoPatches } = await import("../dev/monaco-patches.js");
  server = await createServer({ cacheDir: testViteCacheDir(), root: path.resolve(__dirname, ".."), configFile: false, logLevel: "error", optimizeDeps: { rolldownOptions: { plugins: [monacoPatches()] } }, server: { host: "127.0.0.1", port: 0 }, plugins: [monacoPatches(),
    (await import("@vitejs/plugin-react")).default(),
    { name: "reopen-closed-tabs-fixture", configureServer(dev) {
      dev.middlewares.use(async (req, res, next) => {
        if (req.url !== "/" && !req.url.startsWith("/?")) return next();
        res.setHeader("Content-Type", "text/html");
        res.end(await dev.transformIndexHtml("/", '<html><body><div id="root"></div><script type="module" src="/browser-tests/reopen-closed-tabs.jsx"></script></body></html>'));
      });
    } },
  ] });
  await server.listen();
  // Chromium's headless platform (for sandboxes without Xvfb) can only capture offscreen pages.
  const offscreen = process.argv.includes("--ozone-platform=headless");
  const win = new BrowserWindow({ width: 1100, height: 760, show: true, webPreferences: { sandbox: false, contextIsolation: true, offscreen } });
  const errors = [];
  win.webContents.on("console-message", ({ level, message }) => { if (level === "error") errors.push(message); });
  const evaluate = fn => win.webContents.executeJavaScript(`Promise.resolve((${fn})()).then(value => value instanceof Node || value instanceof NodeList ? true : value)`);
  const until = async (fn, message) => {
    for (let attempt = 0; attempt < 150; attempt++) {
      if (await evaluate(fn)) return;
      await wait(100);
    }
    assert.fail(message);
  };
  const capture = async name => {
    if (!shots) return;
    await wait(300);
    fs.mkdirSync(shots, { recursive: true });
    fs.writeFileSync(path.join(shots, name), (await win.webContents.capturePage({ x: 0, y: 0, width: 1100, height: 760 })).toPNG());
  };
  const state = () => evaluate(() => window.fixtureState());
  // Mod+Shift+T, pressed with focus on the page body: it works wherever focus is.
  const pressReopen = async () => {
    await evaluate(() => {
      document.activeElement?.blur?.();
      window.dispatchEvent(new KeyboardEvent("keydown", { key: "T", code: "KeyT", ctrlKey: true, shiftKey: true, bubbles: true, cancelable: true }));
    });
    await wait(150);
  };
  const editorFor = async (name) => {
    await until(`() => window.monacoEditors().then(editors => editors.some(editor => editor.getModel()?.uri.path.endsWith("/${name}") && editor.getModel().getLineCount() === 80 && editor.getDomNode()?.offsetParent))`, `${name} must open in a visible Monaco editor with its text`);
  };
  const cursorIn = name => evaluate(`() => window.monacoEditors().then(editors => {
    const editor = editors.find(item => item.getModel()?.uri.path.endsWith("/${name}"));
    return editor ? { line: editor.getPosition().lineNumber, scrollTop: editor.getScrollTop() } : null;
  })`);
  const tabMenu = async (name) => {
    await evaluate(`() => {
      const tab = [...document.querySelectorAll('[role="tab"]')].find(item => item.textContent.includes("${name}"));
      const box = tab.getBoundingClientRect();
      tab.dispatchEvent(new MouseEvent("contextmenu", { bubbles: true, cancelable: true, clientX: box.left + 20, clientY: box.bottom - 4 }));
    }`);
    await until(() => Boolean(document.querySelector('[role="menu"]')), "the tab menu must open");
  };
  const menuItem = label => evaluate(`() => {
    const item = [...document.querySelectorAll('[role="menuitem"]')].find(node => node.textContent.startsWith("${label}"));
    return item ? { disabled: item.disabled, text: item.textContent } : null;
  }`);
  const clickMenuItem = label => evaluate(`() => [...document.querySelectorAll('[role="menuitem"]')].find(node => node.textContent.startsWith("${label}")).click()`);

  try {
    await win.loadURL(server.resolvedUrls.local[0]);
    await editorFor("beta.js");

    // Before anything closes, the tab menu offers Reopen closed tab, dimmed.
    await tabMenu("beta.js");
    assert.deepEqual(await menuItem("Reopen closed tab"), { disabled: true, text: "Reopen closed tabCtrl+Shift+T" });
    await evaluate(() => window.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true })));
    await until(() => !document.querySelector('[role="menu"]'), "Escape must close the menu");

    // Put beta.js's cursor on line 60, then close its tab.
    await evaluate(() => window.monacoEditors().then(editors => {
      const editor = editors.find(item => item.getModel()?.uri.path.endsWith("/beta.js"));
      editor.setPosition({ lineNumber: 60, column: 4 });
      editor.revealLineInCenter(60, 1); // ScrollType.Immediate, not the smooth scroll
    }));
    await wait(300);
    const before = await cursorIn("beta.js");
    assert.equal(before.line, 60);
    assert.ok(before.scrollTop > 0, "line 60 must be scrolled into view");
    await evaluate(() => document.querySelector('[aria-label="Close beta.js"]')?.click() ?? [...document.querySelectorAll("button")].find(button => button.getAttribute("aria-label")?.startsWith("Close beta.js")).click());
    await until(() => !window.fixtureState().paths.includes("/fixture/beta.js"), "beta.js must close");

    await pressReopen();
    await until(() => window.fixtureState().paths.includes("/fixture/beta.js"), "Mod+Shift+T must bring beta.js back");
    assert.deepEqual(await state(), { paths: ["/fixture/alpha.js", "/fixture/beta.js", "/fixture/gamma.js"], active: "/fixture/beta.js" }, "beta.js comes back at its old place, in front");
    await editorFor("beta.js");
    await until(`() => window.monacoEditors().then(editors => editors.find(item => item.getModel()?.uri.path.endsWith("/beta.js"))?.getPosition()?.lineNumber === 60)`, "the reopened tab must keep its cursor line");
    const after = await cursorIn("beta.js");
    assert.equal(after.line, 60);
    assert.ok(Math.abs(after.scrollTop - before.scrollTop) < 2, `the reopened tab must keep its scroll position (${before.scrollTop} then ${after.scrollTop})`);
    assert.equal(await evaluate(() => document.querySelector('[role="tab"][aria-selected="true"]')?.textContent.includes("beta.js") ?? false), true, "beta.js's tab is the selected one");
    await capture("reopened-at-cursor.png");

    // Close all on the three tabs; three presses bring all three back, in order.
    await tabMenu("gamma.js");
    await clickMenuItem("Close all");
    await until(() => window.fixtureState().paths.length === 0, "Close all must close every tab");
    for (let press = 1; press <= 3; press++) {
      await pressReopen();
      await until(`() => window.fixtureState().paths.length === ${press}`, `press ${press} must bring back one more tab`);
    }
    assert.deepEqual((await state()).paths, ["/fixture/alpha.js", "/fixture/beta.js", "/fixture/gamma.js"]);
    await editorFor("gamma.js");

    // The tab menu offers it now that tabs have closed (beta.js's own close is still behind).
    await tabMenu("alpha.js");
    assert.deepEqual(await menuItem("Reopen closed tab"), { disabled: false, text: "Reopen closed tabCtrl+Shift+T" });
    await capture("tab-menu.png");
    // Close others, then reopen from the menu: the most recent close comes back first.
    await clickMenuItem("Close others");
    await until(() => window.fixtureState().paths.length === 1, "Close others must leave alpha.js");
    await tabMenu("alpha.js");
    await clickMenuItem("Reopen closed tab");
    await until(() => window.fixtureState().paths.length === 2, "the menu item must reopen a tab");
    assert.deepEqual(await state(), { paths: ["/fixture/alpha.js", "/fixture/beta.js"], active: "/fixture/beta.js" });
    await pressReopen();
    await until(() => window.fixtureState().paths.length === 3, "the next press brings back gamma.js");

    // A file deleted since it closed is skipped and named; the next closed tab opens.
    await tabMenu("alpha.js");
    await clickMenuItem("Close others");
    await until(() => window.fixtureState().paths.length === 1, "Close others must leave alpha.js");
    await evaluate(() => window.deleteFixtureFile("/fixture/beta.js"));
    await pressReopen();
    await until(() => window.fixtureState().paths.includes("/fixture/gamma.js"), "gamma.js must reopen after the deleted beta.js is skipped");
    assert.deepEqual((await state()).paths, ["/fixture/alpha.js", "/fixture/gamma.js"]);
    await until(() => Boolean(document.querySelector('[data-testid="browser-tab-notice"]')), "a notice must name the skipped file");
    assert.equal(await evaluate(() => document.querySelector('[data-testid="browser-tab-notice"]').textContent), "beta.js no longer exists, so it wasn't reopened.");
    await capture("deleted-file-notice.png");

    // Settings > Keybindings: the new command with Mod+Shift+T, and no conflict on either.
    await win.loadURL(`${server.resolvedUrls.local[0]}?view=keybindings`);
    await until(() => Boolean(document.querySelector('[aria-label="Change Reopen closed tab keybinding"]')), "Keybindings must list Reopen closed tab");
    const rows = await evaluate(() => ["Reopen closed tab", "Reopen closed browser tab"].map(label => {
      const button = document.querySelector(`[aria-label="Change ${label} keybinding"]`);
      return { label, keys: button.textContent, conflict: button.title || "", red: button.className.includes("border-red-300") };
    }));
    assert.deepEqual(rows, [
      { label: "Reopen closed tab", keys: "Ctrl+Shift+T", conflict: "", red: false },
      { label: "Reopen closed browser tab", keys: "Ctrl+Shift+T", conflict: "", red: false },
    ]);
    await evaluate(() => document.querySelector('[aria-label="Change Reopen closed tab keybinding"]').scrollIntoView({ block: "center" }));
    await capture("keybindings.png");
    await evaluate(() => document.querySelector('[aria-label="Change Reopen closed browser tab keybinding"]').scrollIntoView({ block: "center" }));
    await capture("keybindings-browser.png");

    const unexpected = errors.filter(message => !/Download the React DevTools|ResizeObserver loop/.test(message));
    assert.deepEqual(unexpected, [], "the page must log no errors");
    console.log("reopen closed tabs: ok");
    clearTimeout(deadline);
    await server.close();
    app.exit(0);
  } catch (error) {
    console.error(error);
    await capture("failure.png").catch(() => {});
    clearTimeout(deadline);
    await server?.close();
    app.exit(1);
  }
});
