// Chrome or Microsoft Edge as the web browser, end to end through the desktop
// entry point: the choice in Settings > Browser with the engine's section, a
// web tab drawn from the engine's stream with the user's clicks and typing
// passed back, and Rem driving a tab in the background. The engine runs
// headless; Electron runs on a hidden display.
//
// The engine comes from an argument (`chrome` or `edge`) or from
// RATICODE_STUDIO_ENGINE.
require("./background-display.cjs").runInBackgroundDisplay();
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const http = require("node:http");
const { app } = require("electron");
const { checkSlowFramePage, createSlowFramePages } = require("./slow-frame-page.cjs");
const { BROWSERS, findBrowser } = require("../chromium-engine.cjs");
const { chromiumForTesting, waitFor } = require("./test-wait.cjs");
const WAIT = { timeout: 20_000, interval: 100 };

const engineId = process.argv.slice(2).find((arg) => Object.hasOwn(BROWSERS, arg)) || process.env.RATICODE_STUDIO_ENGINE || "";
if (!Object.hasOwn(BROWSERS, engineId)) {
  console.error(`Name the engine to test: ${Object.keys(BROWSERS).join(" or ")}.`);
  process.exit(1);
}
const engine = BROWSERS[engineId];
const { name } = engine;

// A Chrome for Testing build that Playwright downloaded stands in when the
// engine itself isn't installed: Chrome and Edge are both Chromium with the
// same DevTools protocol.
if (!findBrowser(engine)) {
  const stand = process.platform === "linux" ? chromiumForTesting() : "";
  if (!stand) {
    console.log(`${name} is not installed; skipping the ${name} studio test.`);
    app.exit(0);
  }
  process.env[engine.envPath] = stand;
}

const profile = fs.mkdtempSync(path.join(os.tmpdir(), `raticode-${engine.id}-studio-test-`));
const engineProfile = path.join(profile, engine.profileFolder);
// The runner checks that no browser from this profile outlives the app.
console.log(`RATICODE_TEST_PROFILE=${profile}`);
app.setPath("userData", profile);
fs.mkdirSync(path.join(profile, "logs"));
app.setPath("logs", path.join(profile, "logs"));
app.disableHardwareAcceleration();
app.commandLine.appendSwitch("no-sandbox");
app.commandLine.appendSwitch("disable-dev-shm-usage");
process.env.GOFER_ELECTRON_MODE = "production";
process.env.GOFER_DATA_DIR = path.join(profile, "data");
process.env.GOFER_ELECTRON_TEST_HOOKS = "1";
const timer = setTimeout(() => { console.error(`${name} studio test timed out`); app.exit(1); }, 180000);
const api = http.createServer((_request, response) => {
  response.setHeader("Content-Type", "application/json");
  response.setHeader("Access-Control-Allow-Origin", "*");
  response.end(JSON.stringify({ workflows: [], providers: [], runs: [], queue: [], entries: [] }));
});
const slowPages = createSlowFramePages();
const site = http.createServer((request, response) => {
  if (slowPages.serve(request, response)) return;
  response.setHeader("Content-Type", "text/html");
  if (request.url === "/rem") {
    response.end("<title>Rem page</title><label>Query <input id=q></label><button onclick=\"document.title='done:'+document.getElementById('q').value\">Run</button>");
    return;
  }
  response.end(`<title>${name} page</title><body style="margin:0">
    <input id=field style="position:absolute;left:20px;top:20px;width:300px;height:40px" oninput="document.title='typed:'+this.value">
    <button style="position:absolute;left:20px;top:100px;width:200px;height:60px" onclick="document.title='clicked:'+event.isTrusted+':'+navigator.userAgent.includes('HeadlessChrome')">Press</button>
  </body>`);
});

function enginePids() {
  if (process.platform !== "linux") return [];
  return fs.readdirSync("/proc").filter((entry) => /^\d+$/.test(entry)).filter((pid) => {
    try { return fs.readFileSync(`/proc/${pid}/cmdline`, "utf8").includes(engineProfile); } catch { return false; }
  });
}

async function run() {
  await new Promise((resolve) => api.listen(0, "127.0.0.1", resolve));
  await new Promise((resolve) => site.listen(0, "127.0.0.1", resolve));
  process.env.GOFER_API_BASE_URL = `http://127.0.0.1:${api.address().port}`;
  const created = new Promise((resolve) => app.once("browser-window-created", (_event, window) => resolve(window)));
  await import("../main.js");
  const window = await created;
  await new Promise((resolve) => window.webContents.once("did-finish-load", resolve));
  const page = (code) => window.webContents.executeJavaScript(code);
  const tabTitles = () => page("[...document.querySelectorAll('[role=tab]')].map((tab) => tab.textContent).join('|')");
  const engineView = `[data-engine="${engine.id}"]`;
  await waitFor(() => page("document.querySelector('#root')?.children.length > 0"), "Studio did not render", WAIT);

  // Choose the engine in Settings > Browser, as the user would.
  await page("document.querySelector('[aria-label=\"Open settings\"]').click()");
  await waitFor(() => page("Boolean(document.querySelector('nav[aria-label=\"Settings categories\"]'))"), "Settings did not open", WAIT);
  await page("[...document.querySelectorAll('nav[aria-label=\"Settings categories\"] button')].find((item) => item.textContent.trim() === 'Browser').click()");
  await waitFor(() => page("Boolean(document.querySelector('select[aria-label=\"Default browser for new tabs\"]'))"), "The web browser setting is missing", WAIT);
  await page(`(() => {
    const select = document.querySelector('select[aria-label="Default browser for new tabs"]');
    Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value").set.call(select, ${JSON.stringify(engine.id)});
    select.dispatchEvent(new Event("change", { bubbles: true }));
  })()`);
  await waitFor(async () => JSON.parse(await page("localStorage.getItem('raticode.settings.v1')") || "{}").browser?.engine === engine.id, "The choice was not saved", WAIT);
  await waitFor(() => page(`document.body.innerText.includes(${JSON.stringify(`${engine.fullName} found at`)})`), `Settings did not report the installed ${name}`, WAIT);
  const section = `[data-testid="${engine.id}-settings"]`;
  await waitFor(() => page(`Boolean(document.querySelector(${JSON.stringify(section)}))`), `The ${name} section did not appear`, WAIT);
  await waitFor(() => page(`[...document.querySelectorAll(${JSON.stringify(`${section} button`)})].some((item) => item.textContent.trim() === ${JSON.stringify(`${name} settings`)} && !item.disabled)`), `The ${name} window buttons are not available`, WAIT);
  assert.equal(await page("Boolean(document.querySelector('[data-testid=\"firefox-settings\"]'))"), false);
  await page("document.querySelector('[aria-label=\"Open settings\"]').click()");

  // A web tab now streams from the engine.
  const base = `http://127.0.0.1:${site.address().port}`;
  window.webContents.send("gofer:browser-open-tab", { url: `${base}/`, background: false });
  await waitFor(() => page(`Number(document.querySelector(${JSON.stringify(engineView)})?.dataset.frames || 0) > 0`), `No ${name} frame was drawn`, { ...WAIT, timeout: 30000 });
  await waitFor(async () => (await tabTitles()).includes(`${name} page`), `The tab strip did not show the ${name} page title`, WAIT);
  // Hidden tabs have no visible text; the active one carries the engine's label.
  assert.equal(await page(`[...document.querySelectorAll('[data-integrated-browser]')].some((item) => item.innerText.includes(${JSON.stringify(name)}))`), true);
  assert.equal(await page("document.querySelectorAll('webview').length"), 0);

  // The user's click and typing reach the engine through the studio.
  const box = await page(`JSON.parse(JSON.stringify(document.querySelector(${JSON.stringify(`${engineView} canvas`)}).getBoundingClientRect()))`);
  const click = (x, y) => {
    window.webContents.sendInputEvent({ type: "mouseDown", x: Math.round(box.x + x), y: Math.round(box.y + y), button: "left", clickCount: 1 });
    window.webContents.sendInputEvent({ type: "mouseUp", x: Math.round(box.x + x), y: Math.round(box.y + y), button: "left", clickCount: 1 });
  };
  click(100, 40);
  await waitFor(() => page(`document.activeElement?.getAttribute('aria-label') === ${JSON.stringify(`${name} page`)}`), `The ${name} view did not take keyboard focus`, WAIT);
  for (const key of ["h", "i"]) {
    window.webContents.sendInputEvent({ type: "keyDown", keyCode: key });
    window.webContents.sendInputEvent({ type: "char", keyCode: key });
    window.webContents.sendInputEvent({ type: "keyUp", keyCode: key });
  }
  await waitFor(async () => (await tabTitles()).includes("typed:hi"), `Typing did not reach the ${name} page`, WAIT);
  click(100, 130);
  // Trusted input, and the page doesn't see "HeadlessChrome".
  await waitFor(async () => (await tabTitles()).includes("clicked:true:false"), `The click did not reach ${name} as trusted input`, WAIT);

  // Rem works in its own tab in the background; the user's focus stays put.
  const service = await waitFor(() => globalThis.__raticodeTestHooks?.agentBrowserService, "Browser service did not start", WAIT);
  const grant = await (await fetch(`${service.url}/admin`, {
    method: "POST",
    headers: { Authorization: `Bearer ${service.adminToken}` },
    body: JSON.stringify({ action: "grant", owner: `agent-${engine.id}-thread-01`, ttlSeconds: 600 }),
  })).json();
  const call = async (action, extra = {}) => {
    const response = await fetch(service.url, { method: "POST", headers: { Authorization: `Bearer ${grant.capability}` }, body: JSON.stringify({ action, ...extra }) });
    const body = await response.json();
    if (!response.ok) throw new Error(body.error);
    return body;
  };
  await page(`(() => { const field = document.createElement("input"); field.id = "user-field"; document.body.appendChild(field); field.focus(); })()`);
  const engineViews = () => page(`document.querySelectorAll(${JSON.stringify(engineView)}).length`);
  const before = await engineViews();
  const opened = await call("open", { url: `${base}/rem` });
  assert.equal(opened.title, "Rem page");
  await waitFor(async () => (await engineViews()) === before + 1, `Rem's ${name} tab did not join the studio`, WAIT);
  const { snapshot } = await call("snapshot");
  const ref = (pattern) => snapshot.match(pattern)[1];
  await call("type", { ref: ref(/- textbox "Query" \[ref=(e\d+)\]/), text: engine.id });
  const clicked = await call("click", { ref: ref(/- button "Run" \[ref=(e\d+)\]/) });
  assert.equal(clicked.title, `done:${engine.id}`);
  assert.equal(await page("document.activeElement.id"), "user-field");
  await call("close");
  await waitFor(async () => (await engineViews()) === before, "Closing Rem's tab did not remove it", WAIT);
  // A frame that never finishes doesn't hold up Rem's actions.
  await checkSlowFramePage(call, base, name);

  if (process.platform === "linux") assert.ok(enginePids().length >= 1, `${name} should run from Raticode's own profile`);
  assert.ok(fs.statSync(engineProfile).isDirectory(), `${name} uses a profile inside Raticode's data folder`);
  // No network control port.
  assert.equal(fs.existsSync(path.join(engineProfile, "DevToolsActivePort")), false);

  clearTimeout(timer);
  console.log(`${name} in the studio passed.`);
  api.close();
  slowPages.stop();
  site.close();
  // A normal quit stops the engine; the runner confirms none is left.
  setTimeout(() => app.exit(0), 15000).unref();
  app.quit();
}

run().catch((error) => { console.error(error); app.exit(1); });
