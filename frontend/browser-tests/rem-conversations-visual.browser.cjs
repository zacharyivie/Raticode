/* global __dirname, console, setTimeout, clearTimeout, process */
// The Conversations pane beside Rem's chat, in a real Chromium, light and dark. Run through
// run-rem-conversations-visual.cjs. A mock backend serves the conversation; no providers.
//
// The pane takes the Rem workspace's own colours (not the app's near-black canvas in dark
// mode), its rows have room between them, each stacks the pictures of the Rems that wrote in
// it with a slight overlap and names who started it in a pill, its text keeps readable
// contrast, keyboard focus shows, Back returns the focus to the thread it left, and nothing
// spills sideways at the narrowest and widest pane. For you sits between Pinned and Unread, and
// each section's header closes and opens it. Mine, in the header, lists only the threads you
// started or replied in, read or not, and the keyboard reaches and turns it on; with a Rem picked
// at the top of the chat it lists only that Rem's.
require("../electron/tests/background-display.cjs").runInBackgroundDisplay();
const { testViteCacheDir } = require("../electron/tests/test-vite-cache.cjs");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { app, BrowserWindow } = require("electron");
const root = path.resolve(__dirname, "..");
const out = process.env.CAPTURE_DIR || path.join(os.tmpdir(), "raticode-rem-conversations-visual");
fs.mkdirSync(out, { recursive: true });
app.setPath("userData", fs.mkdtempSync(path.join(os.tmpdir(), "rem-conversations-")));
app.disableHardwareAcceleration();
app.commandLine.appendSwitch("no-sandbox");
app.commandLine.appendSwitch("disable-dev-shm-usage");
let vite, win;
const timeout = setTimeout(() => { console.error("Conversations pane visual checks ran out of time"); app.exit(1); }, 240000);
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));

const entry = `import React from "react"; import { createRoot } from "react-dom/client";
import RemHomeSidebar from "/src/components/RemHomeSidebar.jsx";
import RemHomeWorkspace from "/src/components/RemHomeWorkspace.jsx";
import RemConversations from "/src/components/RemConversations.jsx";
import * as store from "/src/lib/remHomeStore.js";
import "/src/styles/index.css";
window.__rem = store;
const minutes = n => new Date(Date.now() - n * 60000).toISOString();
const rems = [
  { id: "rem", name: "Rem", picture: "rem", default: true },
  { id: "cody", name: "Cody", picture: "teal" },
  { id: "ada", name: "Ada", picture: "rose" },
  { id: "max", name: "Max", picture: "amber" },
];
const titles = [
  // Unread threads you started: For you.
  ["Messages in the Rem conversation should act like a Teams channel", "user", ["rem", "cody", "ada", "max"], { unread: true, running: true, for_you: true }],
  ["These self work reports need to not show summaries of each task", "user", ["rem"], { unread: true, for_you: true }],
  ["Self-work found a flaky test in the sync engine", "cody", ["cody", "rem"], { pinned: true }],
  ["When a task gets restarted or updated with new instructions", "user", ["rem", "ada"], {}],
  ["Don't use Hamtaro as the default new Rem name", "user", ["rem"], {}],
  // A self-work task's card no one has answered yet: listed with 0 replies while it runs.
  // Unread, but you never wrote in it: Unread.
  ["Started “Find work for Audit the current state of Raticode”", "rem", ["rem"], { replies: 0, running: true, unread: true }],
  ["The default right side pane on Rem plugin should show conversations", "user", ["rem", "cody"], {}],
  // You replied in this one: it's yours though Ada started it.
  ["Audit the Antigravity integration", "ada", ["ada", "rem", "cody"], { involved: true }],
  ["The pace limits for Codex on the $20 pro plan", "user", ["rem"], {}],
  ["Pulled REM-921 (project: auto-day-trading) from the backlog", "max", ["max"], {}],
];
const threads = titles.map(([title, started, who, flags], index) => ({
  id: "t" + index, title, renamed: false, pinned: false, unread: false, running: false,
  replies: 1 + (index * 3) % 7, updated_at: minutes(index * 47), seq: 100 - index, started_by: started, rems: who, involved: started === "user", ...flags,
}));
const messages = [
  { id: "t0", role: "user", body: threads[0].title + ". Replies should fold under the message they answer.", created_at: minutes(90), replies: { count: 3, ids: ["t0-a", "t0-b", "t0-c"], tasks: [], files: [] } },
  { id: "t0-a", role: "rem", body: "On it: I'll fold replies under their first message and list them beside the chat.", created_at: minutes(88), reply_root: "t0" },
  { id: "t0-b", role: "rem", rem_id: "cody", body: "I'll take the phone side.", created_at: minutes(60), reply_root: "t0" },
  { id: "t0-c", role: "user", body: "Thanks, both of you.", created_at: minutes(1), reply_root: "t0" },
];
const long = new URLSearchParams(location.search).has("long");
const checks = ["I started with the desktop build.", "The installer opened on a clean machine.", "I checked the pairing guide.",
  "The phone connected over Wi-Fi.", "I sent a message from the phone.", "The reply appeared on both devices.",
  "Do the timestamps match?", "Yes. They also reflect the phone's time zone.", "What happened when the phone went offline?",
  "The draft stayed in the message box.", "Did it send after reconnecting?", "Yes, and the conversation kept its place."];
const all = Array.from({ length: 205 }, (_, i) => ({
  id: "r" + (i + 1), role: checks[i]?.endsWith("?") ? "user" : "rem", created_at: minutes(205 - i),
  body: checks[i] || "Release check " + (i + 1) + " passed.", reply_root: "plan", reply_seq: i + 2, previous_reply_seq: i ? i + 1 : 0,
}));
const plan = { id: "plan", role: "user", body: "Walk me through the release checklist.", created_at: minutes(206),
  replies: { count: 200, ids: all.slice(5).map(m => m.id) } };
window.fetch = async (input, options) => {
  const url = String(input);
  const params = new URL(url, location.href).searchParams;
  if (params.get("scope") === "conversations" && params.get("q") === "lighthouse" && params.get("rem_id") === "cody" && params.get("mine") === "1") {
    const next = params.get("before") === "8";
    const match = { ...threads[6], id: next ? "old" : "plan", title: next ? "North Lighthouse" : "Lighthouse restoration plan",
      seq: next ? 5 : 8, replies: 1, updated_at: minutes(next ? 50000 : 43000), renamed: true, rems: ["cody"] };
    return Response.json({ conversation_threads: [match], next: next ? null : 8 });
  }
  if (url.endsWith("/conversation-threads/old") && options?.method === "GET") {
    return Response.json({ messages: [
      { id: "old", role: "user", body: "When is the tour?", created_at: minutes(50001) },
      { id: "answer", role: "rem", rem_id: "cody", body: "On Friday.", reply_root: "old", created_at: minutes(50000) },
    ] });
  }
  if (long && url.endsWith("/conversation")) return Response.json({
    conversation: { id: "rem", turn_state: "idle" }, messages: all.slice(5), reply_extras: [plan],
    conversation_threads: [{ id: plan.id, title: "Release checklist", started_by: "user", replies: 205, seq: 206 }],
  });
  if (long && url.endsWith("/conversation-threads/plan?before=r6")) return Response.json({ messages: [plan, ...all.slice(0, 5)], has_more: false });
  const payload = url.endsWith("/conversation") ? { conversation: { id: "rem", turn_state: "idle" }, messages, conversation_threads: threads, rems }
    : url.endsWith("/tasks") ? { tasks: [] } : {};
  return new Response(JSON.stringify(payload), { headers: { "Content-Type": "application/json" } });
};
const pane = Number(new URLSearchParams(location.search).get("pane")) || 380;
function App() {
  return <main style={{ height: "100vh", display: "flex" }}>
    <aside className="studio-sidebar bg-white" style={{ width: 260, flexShrink: 0, display: "flex", borderRight: "1px solid rgb(var(--color-line))" }}>
      <RemHomeSidebar active open onOpen={() => {}} projectOptions={[]} />
    </aside>
    <section style={{ flex: 1, minWidth: 0, display: "flex" }}><RemHomeWorkspace /></section>
    <aside className="studio-rem-pane relative flex h-full min-h-0 shrink-0 flex-col overflow-hidden border-l border-line" data-rem-pane="true" style={{ width: pane }}>
      <RemConversations onShowThreads={() => {}} />
    </aside>
  </main>;
}
createRoot(document.getElementById("root")).render(<App />);`;

// What the page measures: colours as the eye sees them (each layer composited onto the ones
// behind it), contrast ratios, row spacing and the pictures' overlap.
const helpers = `window.__h = (() => {
  const parse = value => {
    let m = /rgba?\\(([^)]+)\\)/.exec(value);
    if (m) { const p = m[1].split(/[\\s,/]+/).filter(Boolean).map(Number); return [p[0], p[1], p[2], p[3] ?? 1]; }
    m = /color\\(srgb ([^)]+)\\)/.exec(value);
    if (m) { const p = m[1].split(/[\\s/]+/).filter(Boolean).map(Number); return [p[0] * 255, p[1] * 255, p[2] * 255, p[3] ?? 1]; }
    throw new Error("Unknown colour " + value);
  };
  const over = (top, bottom) => [0, 1, 2].map(i => top[i] * top[3] + bottom[i] * (1 - top[3])).concat(1);
  const backdrop = el => {
    const layers = [];
    for (let node = el; node && node.nodeType === 1; node = node.parentElement) {
      const colour = parse(getComputedStyle(node).backgroundColor);
      if (colour[3] > 0) layers.push(colour);
      if (colour[3] >= 1) break;
    }
    return layers.reverse().reduce((below, layer) => over(layer, below), [255, 255, 255, 1]);
  };
  const lum = c => { const [r, g, b] = c.slice(0, 3).map(v => { v /= 255; return v <= .03928 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4; }); return .2126 * r + .7152 * g + .0722 * b; };
  const ratio = (a, b) => { const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p); return (x + .05) / (y + .05); };
  const contrast = el => { const bg = backdrop(el); return Math.round(ratio(over(parse(getComputedStyle(el).color), bg), bg) * 100) / 100; };
  return { parse, backdrop, lum, contrast };
})(); true;`;

const measure = `(() => {
  const { parse, backdrop, lum, contrast } = window.__h;
  const paneEl = document.querySelector(".rem-conversations");
  // The Rem workspace's own panel colour, read through its token.
  const probe = document.createElement("div");
  probe.style.background = "var(--rem-panel)";
  document.querySelector(".rem-home").append(probe);
  const panel = getComputedStyle(probe).backgroundColor;
  probe.remove();
  const rows = [...document.querySelectorAll(".rem-conversation-row")].map(row => row.getBoundingClientRect());
  const gaps = rows.slice(1).map((box, i) => Math.round(box.top - rows[i].bottom));
  const stacks = [...document.querySelectorAll(".rem-conversation-pictures")].map(stack => {
    const items = [...stack.children].filter(el => el.matches(".rem-picture, .rem-conversation-more-rems")).map(el => el.getBoundingClientRect());
    return items.slice(1).map((box, i) => Math.round(items[i].right - box.left));
  });
  const row = document.querySelector("[data-thread-id=t0]");
  const texts = { title: ".rem-conversation-title", time: ".rem-conversation-time", replies: ".rem-conversation-replies", starter: ".rem-conversation-starter" };
  const lowest = Object.fromEntries(Object.entries(texts).map(([name, selector]) =>
    [name, Math.min(...[...document.querySelectorAll(selector)].map(contrast))]));
  return {
    paneBg: getComputedStyle(paneEl).backgroundColor, panel,
    paneLum: lum(backdrop(paneEl)), canvasLum: lum(parse("rgb(" + getComputedStyle(document.documentElement).getPropertyValue("--color-canvas").trim().split(/\\s+/).join(",") + ")")),
    minRow: Math.min(...rows.map(box => Math.round(box.height))), gaps,
    stacks, starter: [...row.querySelectorAll(".rem-conversation-starter")].map(el => el.textContent),
    starters: [...document.querySelectorAll(".rem-conversation-row")].map(el => [el.dataset.threadId, el.querySelector(".rem-conversation-starter")?.textContent || ""]),
    more: row.querySelector(".rem-conversation-more-rems")?.textContent || "", lowest,
  };
})()`;

const overflow = `(() => {
  const pane = document.querySelector("[data-rem-pane]").getBoundingClientRect();
  const name = e => (e.tagName.toLowerCase() + "." + String(e.className?.baseVal ?? e.className).trim().split(/\\s+/).slice(0, 2).join(".")).slice(0, 60);
  const all = [...document.querySelectorAll("[data-rem-pane] *")].filter(e => !e.closest(".rem-menu, .sr-only"));
  const scrollers = all.filter(e => e.scrollWidth > e.clientWidth + 1 && ["auto", "scroll"].includes(getComputedStyle(e).overflowX)).map(name);
  const outside = all.filter(e => { const box = e.getBoundingClientRect(); return box.width > 0 && box.height > 0 && (box.right > pane.right + 1 || box.left < pane.left - 1); }).map(name);
  return { scrollers, outside: outside.slice(0, 8) };
})()`;

async function main() {
  await app.whenReady();
  const { createServer } = await import("vite");
  vite = await createServer({ configLoader: "runner", root, logLevel: "error", cacheDir: testViteCacheDir("rem-conversations"), server: { host: "127.0.0.1", port: 0 }, plugins: [{
    name: "rem-conversations",
    resolveId(id) { if (id === "/rem-conversations-entry.jsx") return id; },
    load(id) { if (id === "/rem-conversations-entry.jsx") return entry; },
    configureServer(server) { server.middlewares.use(async (request, response, next) => {
      if (!request.url.startsWith("/rem-conversations-test")) return next();
      response.setHeader("Content-Type", "text/html");
      response.end(await server.transformIndexHtml("/rem-conversations-test", '<html><body><div id="root"></div><script type="module" src="/rem-conversations-entry.jsx"></script></body></html>'));
    }); },
  }] });
  await vite.listen();
  const base = `http://127.0.0.1:${vite.httpServer.address().port}/rem-conversations-test`;
  win = new BrowserWindow({ width: 1440, height: 900, show: false, webPreferences: { offscreen: true, nodeIntegration: false, contextIsolation: true } });
  win.webContents.setFrameRate(30);
  // The headless platform can start at 1x1 even with the window size set above.
  win.setContentSize(1440, 900);
  let frame;
  win.webContents.on("paint", (_event, _rect, image) => { frame = image; });
  const errors = [];
  win.webContents.on("console-message", details => { if (details.level === "error") { errors.push(details.message); console.error(`[page] ${details.message}`); } });
  const evaluate = code => win.webContents.executeJavaScript(code, true);
  const key = async keyCode => { for (const type of ["keyDown", "char", "keyUp"]) { if (type !== "char" || keyCode === "Enter") win.webContents.sendInputEvent({ type, keyCode }); } await sleep(200); };
  const shot = async name => {
    const image = frame || await win.webContents.capturePage();
    assert.ok(image.getSize().width >= 1000, `Missing desktop image for ${name}`);
    fs.writeFileSync(path.join(out, `${name}.png`), image.toPNG());
  };
  // A routine refresh already has the root and replies 6..205. Both readers
  // must insert 1..5 without moving reply 6, even as offscreen rows lay out.
  for (const [name, open, scroll] of [
    ["pane", ".rem-conversation-open", ".rem-conversations-scroll"],
    ["full", ".rem-reply-open", ".rem-conversation-view .rem-stream"],
  ]) {
    await win.loadURL(`${base}?long`);
    await evaluate("__rem.refreshRemHome()");
    await sleep(500);
    assert.equal(await evaluate("document.querySelector('.rem-reply-toggle[aria-expanded]').textContent"), "205 replies");
    await evaluate(`document.querySelector('${open}').click()`);
    await sleep(450);
    const stream = `document.querySelector('${scroll}')`;
    const ids = `[...${stream}.querySelectorAll('[data-message-id]')].map(m => m.dataset.messageId)`;
    const top = `${stream}.querySelector('[data-message-id=r6]').getBoundingClientRect().top`;
    await evaluate(`${stream}.scrollTop = 0`);
    await sleep(450);
    assert.equal((await evaluate(ids)).length, 201);
    const y = await evaluate(top);
    assert.ok(y > 0 && y < 750);
    await shot(`earlier-replies-${name}`);
    await evaluate(`${stream}.querySelector('.rem-earlier button').click()`);
    await sleep(700);
    assert.deepEqual(await evaluate(ids), ["plan", ...Array.from({ length: 205 }, (_, i) => "r" + (i + 1))]);
    assert.ok(Math.abs(await evaluate(top) - y) < 2, name + ": reply 6 stays in place");
    assert.equal(await evaluate(`Boolean(${stream}.querySelector('.rem-earlier button'))`), false);
    await evaluate(`${stream}.scrollTop = 0`);
    await sleep(300);
    await shot(`first-reply-${name}`);
  }
  if (process.argv.includes("--pages-only")) {
    assert.deepEqual(errors, []);
    console.log("Both conversation views kept reply 6 in place and showed replies 1 through 205 in order.");
    return;
  }
  for (const theme of (process.env.CAPTURE_THEMES || "light,dark").split(",")) {
    for (const width of [300, 380, 520]) {
      const tag = `${theme}-${width}`;
      await win.loadURL(`${base}?pane=${width}`);
      await evaluate(`document.documentElement.classList.toggle('dark', ${theme === "dark"})`);
      await evaluate("localStorage.removeItem('raticode.remConversations.collapsed'); localStorage.removeItem('raticode.remConversations.mine'); __rem.setRemFilter(null); __rem.refreshRemHome()"); await sleep(700);
      win.focus(); win.webContents.focus();
      await evaluate(helpers);
      const found = await evaluate(measure);
      // (1) The pane is the Rem workspace's panel, so it matches the rest of the plugin; in
      // dark mode it is clearly lighter than the app's near-black canvas.
      assert.equal(found.paneBg, found.panel, `${tag}: the pane uses the Rem workspace's panel colour`);
      if (theme === "dark") assert.ok(found.paneLum > found.canvasLum * 1.5, `${tag}: the pane is lighter than the canvas (${found.paneLum} vs ${found.canvasLum})`);
      // (2) Room between rows, and pictures that overlap a little, left to right.
      assert.ok(found.minRow >= 52, `${tag}: rows are at least 52px tall (${found.minRow})`);
      assert.ok(found.gaps.every(gap => gap >= 3), `${tag}: rows have space between them (${found.gaps})`);
      assert.ok(found.stacks.length >= 10, `${tag}: every thread with Rems stacks their pictures`);
      for (const overlaps of found.stacks) assert.ok(overlaps.every(px => px >= 4 && px <= 8), `${tag}: pictures overlap slightly (${overlaps})`);
      assert.equal(found.more, "+2", `${tag}: four Rems show two pictures and +2`);
      // (3) Who started each thread.
      assert.deepEqual(found.starters.slice(0, 4).map(([, text]) => text), ["Started by Cody", "Started by You", "Started by You", "Started by Rem"]);
      assert.ok(found.starters.some(([, text]) => text === "Started by Rem") && found.starters.some(([, text]) => text === "Started by Ada"));
      assert.deepEqual(await evaluate("(() => { const row = document.querySelector('[data-thread-id=t5]'); return [row.querySelector('.rem-conversation-replies').textContent, row.querySelector('.rem-conversation-state')?.textContent]; })()"),
        ["0 replies", "Tasks running"], `${tag}: a self-work card with no replies yet shows 0 replies and its spinner`);
      // Readable text everywhere (WCAG AA for small text).
      for (const [name, value] of Object.entries(found.lowest)) assert.ok(value >= 4.5, `${tag}: ${name} contrast ${value} is below 4.5`);
      assert.deepEqual(await evaluate(overflow), { scrollers: [], outside: [] }, `${tag}: nothing spills sideways`);
      // (4) Pinned, For you, Unread, Read, each header a readable button that's open.
      const sections = `[...document.querySelectorAll(".rem-conversations .rem-thread-group")].map(group => [group.dataset.threadGroup,
        group.querySelector(".rem-thread-group-toggle").getAttribute("aria-expanded"), [...group.querySelectorAll("[data-thread-id]")].map(row => row.dataset.threadId).join(" ")])`;
      assert.deepEqual(await evaluate(sections), [["pinned", "true", "t2"], ["for-you", "true", "t0 t1"], ["unread", "true", "t5"], ["read", "true", "t3 t4 t6 t7 t8 t9"]], `${tag}: For you sits above Unread`);
      const headerContrast = await evaluate("Math.min(...[...document.querySelectorAll('.rem-conversations .rem-thread-group-toggle > span:nth-child(2), .rem-conversations .rem-thread-group-action')].map(el => __h.contrast(el)))");
      assert.ok(headerContrast >= 4.5, `${tag}: section header contrast ${headerContrast}`);
      // (5) Mine: Shift+Tab from the list button reaches it, a toggle button with a focus ring;
      // Space turns it on and the pane lists only your threads, read ones in Read.
      const mine = "document.querySelector('.rem-conversations-mine')";
      await evaluate("document.querySelector('[aria-label=\"Show Rem threads\"]').focus()");
      for (const type of ["keyDown", "keyUp"]) win.webContents.sendInputEvent({ type, keyCode: "Tab", modifiers: ["shift"] });
      await sleep(200);
      assert.deepEqual(await evaluate(`(() => { const el = document.activeElement; const style = getComputedStyle(el); return [el === ${mine}, el.getAttribute('aria-pressed'), el.matches(':focus-visible') && style.outlineStyle === 'solid'] })()`),
        [true, "false", true], `${tag}: Shift+Tab reaches Mine, off, with a focus ring`);
      assert.ok(await evaluate(`__h.contrast(${mine})`) >= 4.5, `${tag}: Mine is readable`);
      for (const type of ["keyDown", "keyUp"]) win.webContents.sendInputEvent({ type, keyCode: "Space" });
      win.webContents.sendInputEvent({ type: "char", keyCode: " " });
      await sleep(250);
      assert.equal(await evaluate(`${mine}.getAttribute('aria-pressed')`), "true", `${tag}: Space turns Mine on`);
      assert.ok(await evaluate(`__h.contrast(${mine})`) >= 4.5, `${tag}: Mine on is readable`);
      assert.deepEqual(await evaluate(sections), [["for-you", "true", "t0 t1"], ["read", "true", "t3 t4 t6 t7 t8"]], `${tag}: Mine lists your threads, read ones too`);
      assert.deepEqual(await evaluate(overflow), { scrollers: [], outside: [] }, `${tag}: Mine on doesn't spill sideways`);
      if (width !== 520) await shot(`conversations-${tag}-mine`);
      // With Cody picked at the top of the chat: only Cody's threads, and of those only yours.
      await evaluate("__rem.setRemFilter('cody')"); await sleep(250);
      assert.match(await evaluate("document.querySelector('.rem-conversations-showing').textContent"), /^Showing Cody/);
      assert.deepEqual(await evaluate(sections), [["for-you", "true", "t0"], ["read", "true", "t6 t7"]], `${tag}: Mine with Cody picked`);
      assert.deepEqual(await evaluate(overflow), { scrollers: [], outside: [] }, `${tag}: Showing Cody doesn't spill sideways`);
      if (width === 380) await shot(`conversations-${tag}-mine-cody`);
      // Both filters must reach the server on every page. The second match isn't in the recent list or chat.
      const names = "document.querySelector('.rem-conversations input[type=search]')";
      await evaluate(`${names}.focus()`);
      await win.webContents.insertText("lighthouse");
      await sleep(500);
      await evaluate("document.querySelector('.rem-conversation-more').click()");
      await sleep(200);
      assert.deepEqual(await evaluate("[...document.querySelectorAll('.rem-conversation-title')].map(el => el.textContent)"),
        ["Lighthouse restoration plan", "North Lighthouse"]);
      assert.deepEqual(await evaluate(overflow), { scrollers: [], outside: [] });
      if (width === 380) await shot(`conversation-names-${theme}`);
      await evaluate("document.querySelector('[data-thread-id=old] .rem-conversation-open').click()");
      await sleep(350);
      assert.equal(await evaluate("document.querySelector('.rem-conversations h2').textContent"), "North Lighthouse");
      assert.deepEqual(await evaluate("[...document.querySelectorAll('.rem-conversation-message')].map(el => el.dataset.messageId)"), ["old", "answer"]);
      assert.equal(await evaluate("__rem.getState().messageRequest"), null);
      if (width === 380) await shot(`conversation-match-${theme}`);
      await evaluate(`document.querySelector('[aria-label="Back to conversations"]').click()`);
      await sleep(200);
      assert.equal(await evaluate("document.activeElement.closest('[data-thread-id]')?.dataset.threadId"), "old");
      await evaluate("document.querySelector('.rem-conversations .rem-search-clear').click()");
      await sleep(150);
      assert.deepEqual(await evaluate(sections), [["for-you", "true", "t0"], ["read", "true", "t6 t7"]], "Clear restores Mine and Cody");
      await evaluate(`${mine}.click()`); await sleep(200);
      assert.deepEqual(await evaluate(sections), [["pinned", "true", "t2"], ["for-you", "true", "t0"], ["read", "true", "t6 t7"]], `${tag}: Cody's threads, Mine off`);
      await evaluate("document.querySelector('.rem-conversations-showing button').click(); document.activeElement?.blur(); true"); await sleep(200);
      assert.deepEqual(await evaluate(sections), [["pinned", "true", "t2"], ["for-you", "true", "t0 t1"], ["unread", "true", "t5"], ["read", "true", "t3 t4 t6 t7 t8 t9"]], `${tag}: Show everyone lists every thread`);
      if (width !== 380) continue;
      await shot(`conversations-${tag}`);
      // Clicking each header closes its section, keeping the header, count and Mark all read;
      // clicking again opens it.
      const header = name => `document.querySelector('[data-thread-group="${name}"] .rem-thread-group-toggle')`;
      for (const name of ["pinned", "for-you", "unread", "read"]) {
        const box = await evaluate(`(() => { const b = ${header(name)}.getBoundingClientRect(); return { x: Math.round(b.left + 30), y: Math.round(b.top + b.height / 2) }; })()`);
        for (const type of ["mouseDown", "mouseUp"]) win.webContents.sendInputEvent({ type, ...box, button: "left", clickCount: 1 });
        await sleep(200);
      }
      win.webContents.sendInputEvent({ type: "mouseMove", x: 5, y: 5 }); await sleep(150);
      assert.deepEqual(await evaluate(sections), [["pinned", "false", ""], ["for-you", "false", ""], ["unread", "false", ""], ["read", "false", ""]], `${tag}: every section closes from its header`);
      assert.equal(await evaluate("Boolean(document.querySelector('[data-thread-group=\"for-you\"] .rem-thread-group-action'))"), true, `${tag}: a closed For you keeps Mark all read`);
      assert.deepEqual(await evaluate(overflow), { scrollers: [], outside: [] }, `${tag}: closed sections don't spill sideways`);
      await shot(`conversations-${tag}-collapsed`);
      // Some closed, some open, as the pane comes back.
      await win.loadURL(`${base}?pane=${width}`);
      await evaluate(`document.documentElement.classList.toggle('dark', ${theme === "dark"})`);
      await evaluate("__rem.refreshRemHome()"); await sleep(700);
      win.focus(); win.webContents.focus();
      await evaluate(helpers);
      assert.deepEqual((await evaluate(sections)).map(([name, open]) => [name, open]), [["pinned", "false"], ["for-you", "false"], ["unread", "false"], ["read", "false"]], `${tag}: closed sections stay closed`);
      await evaluate(`${header("for-you")}.click(); ${header("read")}.click(); true`); await sleep(200);
      assert.deepEqual((await evaluate(sections)).map(([name, open]) => [name, open]), [["pinned", "false"], ["for-you", "true"], ["unread", "false"], ["read", "true"]], `${tag}: a header opens its section again`);
      await shot(`conversations-${tag}-partly-collapsed`);
      await evaluate(`${header("pinned")}.click(); ${header("unread")}.click(); true`); await sleep(200);
      assert.deepEqual(await evaluate(sections), [["pinned", "true", "t2"], ["for-you", "true", "t0 t1"], ["unread", "true", "t5"], ["read", "true", "t3 t4 t6 t7 t8 t9"]], `${tag}: every section opens again`);
      await shot(`conversations-${tag}-expanded`);
      // Hover softly lifts a row.
      const hoverBox = await evaluate("(() => { const b = document.querySelector('[data-thread-id=t3]').getBoundingClientRect(); return { x: Math.round(b.left + 40), y: Math.round(b.top + 12) }; })()");
      win.webContents.sendInputEvent({ type: "mouseMove", ...hoverBox }); await sleep(250);
      assert.notEqual(await evaluate("getComputedStyle(document.querySelector('[data-thread-id=t3]')).backgroundColor"), found.paneBg, `${tag}: hover changes the row`);
      await shot(`conversations-${tag}-hover`);
      win.webContents.sendInputEvent({ type: "mouseMove", x: 5, y: 5 });
      // The keyboard reaches the first thread with a visible focus ring, Enter opens it, and
      // Back returns the focus to it, marked as the thread opened last.
      await evaluate("document.querySelector('[aria-label=\"Show Rem threads\"]').focus()");
      await key("Tab");
      assert.equal(await evaluate(`document.activeElement === ${names}`), true, "Tab reaches name search");
      // The Pinned header comes next, a button with its own focus ring.
      await key("Tab");
      assert.deepEqual(await evaluate("(() => { const el = document.activeElement; const style = getComputedStyle(el); return [el.closest('[data-thread-group]')?.dataset.threadGroup, el.getAttribute('aria-expanded'), el.matches(':focus-visible') && style.outlineStyle === 'solid']; })()"),
        ["pinned", "true", true], `${tag}: Tab reaches the Pinned header first`);
      await key("Tab");
      const focused = await evaluate("(() => { const el = document.activeElement; const style = getComputedStyle(el); return { thread: el.closest('[data-thread-id]')?.dataset.threadId, ring: el.matches(':focus-visible') && style.outlineStyle === 'solid' && parseFloat(style.outlineWidth) >= 2 }; })()");
      assert.deepEqual(focused, { thread: "t2", ring: true }, `${tag}: Tab reaches the first thread with a focus ring`);
      await evaluate("document.querySelector('[data-thread-id=t0] .rem-conversation-open').focus()");
      await key("Enter"); await sleep(300);
      await evaluate("document.querySelector('[aria-label=\"Back to conversations\"]').focus()");
      await key("Enter");
      assert.deepEqual(await evaluate("[document.activeElement.closest('[data-thread-id]')?.dataset.threadId, document.activeElement.closest('[data-thread-id]')?.dataset.current]"), ["t0", "true"], `${tag}: Back returns the focus to the thread`);
      await shot(`conversations-${tag}-current`);
      // An opened thread: each message with its author's picture, yours tinted.
      await evaluate("document.querySelector('[data-thread-id=t0] .rem-conversation-open').click()"); await sleep(400);
      assert.deepEqual(await evaluate("[...document.querySelectorAll('.rem-conversation-message')].map(el => [el.dataset.messageId, el.querySelectorAll('.rem-conversation-meta .rem-picture').length])"),
        [["t0", 0], ["t0-a", 1], ["t0-b", 1], ["t0-c", 0]], `${tag}: Rem's messages show their picture`);
      const bodyContrast = await evaluate("Math.min(...[...document.querySelectorAll('.rem-conversation-body, .rem-conversation-meta strong, .rem-conversation-meta time')].map(el => __h.contrast(el)))");
      assert.ok(bodyContrast >= 4.5, `${tag}: opened thread text contrast ${bodyContrast}`);
      assert.deepEqual(await evaluate(overflow), { scrollers: [], outside: [] }, `${tag}: the opened thread doesn't spill sideways`);
      await shot(`conversations-${tag}-thread`);
    }
  }
  assert.deepEqual(errors, []);
  console.log(`Conversations pane visual checks passed. Screenshots: ${out}`);
}
main().then(async () => { clearTimeout(timeout); await vite?.close(); win?.destroy(); app.exit(0); }).catch(async error => { console.error(error); clearTimeout(timeout); await vite?.close(); app.exit(1); });
