/* global __dirname, console, setTimeout, clearTimeout, process */
// The "new messages" button in Rem's chat, in a real Chromium. Run through run-rem-new-messages.cjs.
// A mock backend serves the conversation; no providers.
//
// While you read further up and new messages arrive, the button sits just above the composer:
// it never covers the text field, also when the composer grows with several lines. Clicking it
// shows the newest message, smoothly, or in one jump when the system asks for reduced motion.
require("../electron/tests/background-display.cjs").runInBackgroundDisplay();
const { testViteCacheDir } = require("../electron/tests/test-vite-cache.cjs");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { app, BrowserWindow } = require("electron");
const root = path.resolve(__dirname, "..");
const userData = fs.mkdtempSync(path.join(os.tmpdir(), "rem-new-messages-"));
app.setPath("userData", userData);
app.disableHardwareAcceleration();
app.commandLine.appendSwitch("no-sandbox");
app.commandLine.appendSwitch("disable-dev-shm-usage");
let vite, win;
const timeout = setTimeout(() => { console.error("Rem new-messages button test timed out"); app.exit(1); }, 180000);
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));

const entry = `import React from "react"; import { createRoot } from "react-dom/client";
import RemHomeWorkspace from "/src/components/RemHomeWorkspace.jsx";
import * as store from "/src/lib/remHomeStore.js";
import * as composer from "/src/lib/remComposer.js";
import "/src/styles/index.css";
window.__rem = store;
window.__composer = composer;
const at = new Date().toISOString();
const paragraph = n => Array.from({ length: n }, (_, i) => "Line " + i + " of a longer reply that wraps across the column and keeps going for a while.").join(" ");
window.__chat = Array.from({ length: 40 }, (_, index) => ({
  id: "m" + index, role: index % 2 ? "rem" : "user", created_at: at,
  body: index % 2 ? paragraph(3 + (index % 4)) : "Question " + index,
}));
window.fetch = async input => {
  const url = String(input);
  const payload = url.endsWith("/conversation") ? { conversation: { id: "rem", turn_state: "idle" }, messages: window.__chat }
    : url.endsWith("/tasks") ? { tasks: [] } : {};
  return new Response(JSON.stringify(payload), { headers: { "Content-Type": "application/json" } });
};
window.__arrive = ids => {
  window.__chat = [...window.__chat, ...ids.map(id => ({ id, role: "rem", body: "Arrived while you were reading: " + id, created_at: new Date().toISOString() }))];
  return store.refreshRemHome();
};
// Every scroll position the chat takes after a click, with its distance from the bottom.
window.__positions = [];
window.__watch = () => {
  const stream = document.querySelector(".rem-stream");
  window.__positions = [];
  if (stream.dataset.watched) return;
  stream.dataset.watched = "true";
  stream.addEventListener("scroll", () => window.__positions.push(Math.round(stream.scrollHeight - stream.scrollTop - stream.clientHeight)));
};
function App() {
  return <main style={{ height: "100vh", display: "flex" }}><section style={{ flex: 1, minWidth: 0, display: "flex" }}><RemHomeWorkspace /></section></main>;
}
createRoot(document.getElementById("root")).render(<App />);`;

async function main() {
  await app.whenReady();
  const { createServer } = await import("vite");
  vite = await createServer({ configLoader: "runner", root, logLevel: "error", cacheDir: testViteCacheDir("rem-new-messages"), server: { host: "127.0.0.1", port: 0 }, plugins: [{
    name: "rem-new-messages",
    resolveId(id) { if (id === "/rem-new-messages-entry.jsx") return id; },
    load(id) { if (id === "/rem-new-messages-entry.jsx") return entry; },
    configureServer(server) { server.middlewares.use(async (request, response, next) => {
      if (!request.url.startsWith("/rem-new-messages-test")) return next();
      response.setHeader("Content-Type", "text/html");
      response.end(await server.transformIndexHtml("/rem-new-messages-test", '<html><body><div id="root"></div><script type="module" src="/rem-new-messages-entry.jsx"></script></body></html>'));
    }); },
  }] });
  await vite.listen();
  win = new BrowserWindow({ width: 1000, height: 760, show: true, webPreferences: { nodeIntegration: false, contextIsolation: true } });
  const errors = [];
  win.webContents.on("console-message", details => { if (details.level === "error") { errors.push(details.message); console.error(`[page] ${details.message}`); } });
  const evaluate = code => win.webContents.executeJavaScript(code, true);
  const wait = async (source, ms = 10000) => {
    const deadline = Date.now() + ms;
    while (!await evaluate(`Boolean(${source})`)) { if (Date.now() > deadline) throw new Error(`Missing condition: ${source}`); await sleep(30); }
  };
  const gap = () => evaluate("(() => { const s = document.querySelector('.rem-stream'); return Math.round(s.scrollHeight - s.scrollTop - s.clientHeight); })()");
  const layout = () => evaluate(`(() => {
    const rect = selector => { const b = document.querySelector(selector).getBoundingClientRect(); return { top: Math.round(b.top), bottom: Math.round(b.bottom) }; };
    return { pill: rect(".rem-new-pill"), composer: rect(".rem-composer"), input: rect(".rem-composer textarea"), stream: rect(".rem-stream") };
  })()`);
  const aboveComposer = (box, label) => {
    assert.ok(box.pill.bottom <= box.composer.top, `The new-messages button sits above the composer (${label}): ${JSON.stringify(box)}`);
    assert.ok(box.pill.bottom <= box.input.top, `The new-messages button doesn't cover the text field (${label}): ${JSON.stringify(box)}`);
    assert.ok(box.pill.top >= box.stream.top, `The new-messages button stays inside the chat (${label}): ${JSON.stringify(box)}`);
  };
  const clickPill = async () => {
    const center = await evaluate("(() => { const b = document.querySelector('.rem-new-pill').getBoundingClientRect(); return { x: Math.round(b.left + b.width / 2), y: Math.round(b.top + b.height / 2) }; })()");
    await evaluate("window.__watch()");
    win.webContents.sendInputEvent({ type: "mouseMove", x: center.x, y: center.y });
    win.webContents.sendInputEvent({ type: "mouseDown", x: center.x, y: center.y, button: "left", clickCount: 1 });
    win.webContents.sendInputEvent({ type: "mouseUp", x: center.x, y: center.y, button: "left", clickCount: 1 });
    await wait("!document.querySelector('.rem-new-pill')");
    const deadline = Date.now() + 5000;
    while (await gap() > 1 && Date.now() < deadline) await sleep(50);
    assert.ok(await gap() <= 1, "Clicking the new-messages button shows the newest message");
    await sleep(200);
    return evaluate("window.__positions");
  };
  // Opens the chat, reads further up and lets new messages arrive, so the button shows.
  const readUpAndReceive = async ids => {
    await win.loadURL(`http://127.0.0.1:${vite.httpServer.address().port}/rem-new-messages-test`);
    await wait("document.querySelector('[data-message-id=\"m39\"]')");
    await sleep(400);
    assert.ok(await gap() <= 1, "The chat opens at its newest message");
    // A wheel turn up leaves the bottom, as reading back does.
    const box = await evaluate("(() => { const b = document.querySelector('.rem-stream').getBoundingClientRect(); return { x: Math.round(b.left + b.width / 2), y: Math.round(b.top + b.height / 2) }; })()");
    for (let index = 0; index < 4; index++) {
      win.webContents.sendInputEvent({ type: "mouseMove", x: box.x, y: box.y });
      win.webContents.sendInputEvent({ type: "mouseWheel", x: box.x, y: box.y, deltaX: 0, deltaY: 100, wheelTicksX: 0, wheelTicksY: 1, canScroll: true, hasPreciseScrollingDeltas: false });
      await sleep(120);
    }
    await sleep(300);
    assert.ok(await gap() >= 200, "Wheel turns up move away from the bottom");
    await evaluate(`window.__arrive(${JSON.stringify(ids)})`);
    await wait("document.querySelector('.rem-new-pill')");
  };

  // 1. The button counts the new messages and sits above an empty composer.
  await readUpAndReceive(["n1", "n2"]);
  assert.equal(await evaluate("document.querySelector('.rem-new-pill').textContent"), "2 new messages");
  const short = await layout();
  aboveComposer(short, "empty composer");

  // 2. Several typed lines make the composer taller; the button moves up with its top edge.
  await evaluate("window.__composer.updateRemComposer({ draft: Array.from({ length: 8 }, (_, i) => 'Line ' + i + ' of what I am typing').join('\\n') })");
  await wait(`document.querySelector('.rem-composer').getBoundingClientRect().top < ${short.composer.top - 40}`);
  await sleep(100);
  const tall = await layout();
  aboveComposer(tall, "several lines typed");
  assert.equal(tall.composer.top - tall.pill.bottom, short.composer.top - short.pill.bottom, "The button keeps the same gap above a taller composer");
  // REM_NEW_MESSAGES_SHOT=<file.png> saves a picture of this moment, for a person to look at.
  if (process.env.REM_NEW_MESSAGES_SHOT) fs.writeFileSync(process.env.REM_NEW_MESSAGES_SHOT, (await win.webContents.capturePage()).toPNG());

  // 3. Clicking it scrolls smoothly to the newest message and the button goes away.
  const smooth = await clickPill();
  assert.ok(smooth.length >= 3 && smooth.some(value => value > 1), `Without reduced motion the jump animates: ${JSON.stringify(smooth)}`);
  await evaluate("window.__composer.updateRemComposer({ draft: '' })");

  // 4. With reduced motion the click jumps straight to the newest message; one new message reads "1 new message".
  win.webContents.debugger.attach("1.3");
  await win.webContents.debugger.sendCommand("Emulation.setEmulatedMedia", { features: [{ name: "prefers-reduced-motion", value: "reduce" }] });
  await readUpAndReceive(["n3"]);
  assert.equal(await evaluate("document.querySelector('.rem-new-pill').textContent"), "1 new message");
  aboveComposer(await layout(), "reduced motion");
  const instant = await clickPill();
  assert.ok(instant.length >= 1 && instant.every(value => value <= 1), `With reduced motion the jump is instant: ${JSON.stringify(instant)}`);
  win.webContents.debugger.detach();

  assert.deepEqual(errors, []);
  console.log(`Rem new-messages button checks passed: ${short.composer.top - short.pill.bottom}px above the composer, also with a ${tall.composer.bottom - tall.composer.top}px composer of typed lines; the click shows the newest message (${smooth.length} smooth steps, 1 instant step with reduced motion).`);
}
main().then(() => finish()).catch(error => finish(error));
async function finish(error) {
  clearTimeout(timeout);
  win?.destroy();
  await vite?.close();
  fs.rmSync(userData, { recursive: true, force: true });
  if (error) console.error(error);
  app.exit(error ? 1 : 0);
}
