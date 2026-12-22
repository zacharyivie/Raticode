/* global __dirname, console, process, setTimeout, clearTimeout */
// The Global board's Proposed view, in a real Chromium page with real mouse and key input. It
// counts and lists the proposals newest first with why Rem suggests each (folded after 4 lines),
// its Done when and what it might duplicate, whose key opens that ticket. Approve and Decline
// (with a typed reason) each send one change and the row leaves before the desktop answers; a
// refused Decline brings the row back with the reason. The view is kept across a reload.
// Isolated: a fake board served by Vite that answers each change, no backend, no visible window.
require("../electron/tests/background-display.cjs").runInBackgroundDisplay();
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { testViteCacheDir } = require("../electron/tests/test-vite-cache.cjs");
const { app, BrowserWindow } = require("electron");
const profile = fs.mkdtempSync(path.join(os.tmpdir(), "raticode-kanban-proposed-"));
app.setPath("userData", profile);
app.disableHardwareAcceleration();
app.commandLine.appendSwitch("no-sandbox");
app.commandLine.appendSwitch("disable-dev-shm-usage");
const timer = setTimeout(() => { console.error("Kanban Proposed test timed out"); app.exit(1); }, 180000);
const shots = process.env.KANBAN_PROPOSED_SCREENSHOTS || "";

function ticket(n, status, extras = {}) {
  return { ticket_id: `t-${n}`, scope: "rem", key: `REM-${n}`, title: `Ticket number ${n} on the board`, description: "", status, priority: "medium",
    assignee_id: "rem", assignee: "Rem", proposed: false, auto_approved: false, proposal_reason: "", duplicate_of: "", created_by: "user",
    created_at: "2026-12-01T11:00:00Z", updated_at: "2026-12-01T11:00:00Z", revision: 1, running: false, paused: "", block_reason: "", summary: "",
    type: "develop", project_dir: "/work/Raticode", project: "Raticode", backlog_score: 0, skip_reason: "", self_work_scope: "assigned",
    run_id: "", thread_id: "", branch: "", landed: false, waits_for: [], waiting: false, wait_notice: "", usage: null, done_when: "", ...extras };
}
const longWhy = [
  "Two **self-work** runs this week stopped on the same export error, and the user had to restart both by hand.",
  "The log shows the exporter opens the output file before it checks the folder exists, so a fresh project always fails the first time.",
  "Fixing the order of those two steps removes the failure without touching the export format.",
  "A test that exports into a missing folder would catch it coming back.",
  "This also unblocks REM-8, which waits on a clean export.",
].join("\n\n");
// Three proposals, made on different days, and two other tickets.
const tickets = [
  ticket(11, "backlog", { proposed: true, created_by: "self_work", created_at: "2026-12-03T09:00:00Z", title: "Show each provider's sign-in state in Settings",
    proposal_reason: "Users asked twice where to see whether Codex is signed in." }),
  ticket(12, "backlog", { proposed: true, created_by: "self_work", created_at: "2026-12-05T09:00:00Z", title: "Make the exporter create a missing output folder",
    proposal_reason: longWhy, done_when: "Exporting into a missing folder creates it and succeeds\nA test covers the missing-folder case", duplicate_of: "REM-7" }),
  ticket(13, "backlog", { proposed: true, created_by: "self_work", created_at: "2026-12-04T09:00:00Z", title: "Name the failing node in workflow error notices",
    proposal_reason: "Error notices say a run failed but not where.", done_when: "The notice names the node that failed" }),
  ticket(7, "todo", { title: "Exporter fails on a new project" }),
  ticket(8, "in_progress", { title: "Clean export for the release notes", running: true }),
];
let version = 1;
const changes = [];
// A change the fake desktop refuses, by ticket id, with its message.
const refuse = new Map();
// While set, the desktop holds its answers until release() is called.
let held = null;

const fixture = () => ({
  version: `v${version}`,
  board: { tickets, counts: {}, earlier: 0,
    participants: [{ participant_id: "rem", kind: "rem", name: "Rem", title: "Coordinator", projects: ["/work/Raticode"], assignable: ["/work/Raticode"], unavailable: [], hidden_projects: 0, revision: 1 }],
    projects: [{ root: "/work/Raticode", name: "Raticode", available: true }] },
  self_work: null,
});

// The desktop's side of a change: approve or decline at the right revision, answered with its ticket.
function answer(change) {
  changes.push(change);
  const item = tickets.find(entry => entry.ticket_id === change.ticket_id);
  if (!item) return [404, { detail: "No such ticket." }];
  if (refuse.has(item.ticket_id)) {
    const detail = refuse.get(item.ticket_id);
    refuse.delete(item.ticket_id);
    return [409, { detail }];
  }
  if (change.expected_revision !== item.revision) return [409, { detail: `${item.key} changed meanwhile.` }];
  if (change.action === "approve" && item.proposed) Object.assign(item, { proposed: false, status: "todo" });
  else if (change.action === "decline" && item.proposed) Object.assign(item, { proposed: false, status: "cancelled" });
  else return [400, { detail: "Not in this test." }];
  item.revision += 1;
  version += 1;
  return [200, { ticket: item }];
}

let vite;

async function main() {
  await app.whenReady();
  const { createServer } = await import("vite");
  vite = await createServer({ configLoader: "runner", root: path.join(__dirname, ".."), logLevel: "error", cacheDir: testViteCacheDir("kanban-proposed"),
    server: { host: "127.0.0.1", port: 0 }, plugins: [{
      name: "kanban-proposed-test",
      resolveId(id) { if (id === "/kanban-entry.jsx") return id; },
      load(id) {
        if (id !== "/kanban-entry.jsx") return;
        return `import React from "react"; import { createRoot } from "react-dom/client";
          import KanbanWorkspace from "/src/components/KanbanWorkspace.jsx"; import "/src/styles/index.css";
          document.documentElement.classList.add("dark");
          // Headless Chromium calls the page hidden, and the board reads only while it's shown.
          Object.defineProperty(document, "hidden", { configurable: true, get: () => false });
          Object.defineProperty(document, "visibilityState", { configurable: true, get: () => "visible" });
          const h = React.createElement;
          createRoot(document.getElementById("root")).render(h("div", { style: { display: "flex", height: "100vh" } }, h(KanbanWorkspace)));`;
      },
      configureServer(server) {
        server.middlewares.use(async (request, response, next) => {
          const route = request.url.split("?")[0];
          if (route === "/kanban-test") {
            response.setHeader("Content-Type", "text/html");
            response.end(await server.transformIndexHtml("/kanban-test", `<html><body class="bg-canvas" style="margin:0"><div id="root"></div><script type="module" src="/kanban-entry.jsx"></script></body></html>`));
            return;
          }
          if (!request.url.startsWith("/api/")) return next();
          response.setHeader("Content-Type", "application/json");
          if (route === "/api/rem/kanban/ticket" && request.method === "POST") {
            let body = "";
            for await (const chunk of request) body += chunk;
            if (held) await held.promise;
            const [status, payload] = answer(JSON.parse(body));
            response.statusCode = status;
            response.end(JSON.stringify(payload));
            return;
          }
          response.end(JSON.stringify(route === "/api/rem/kanban" ? fixture() : {}));
        });
      },
    }] });
  await vite.listen();
  const win = new BrowserWindow({ width: 1280, height: 860, show: true, webPreferences: { partition: "kanban-proposed", contextIsolation: true } });
  // The page's errors go to the test's output, so a board that never draws says why.
  win.webContents.on("console-message", details => { if (details.level === "error") console.error(`page: ${details.message}`); });
  const evaluate = source => win.webContents.executeJavaScript(source, true);
  const wait = async (source, ms = 15000) => {
    const deadline = Date.now() + ms;
    while (!(await evaluate(source))) {
      if (Date.now() > deadline) throw new Error(`Missing UI condition: ${source}\nThe page showed: ${await evaluate(`location.href + ' ' + document.body.innerText.slice(0, 800)`)}`);
      await new Promise(r => setTimeout(r, 50));
    }
  };
  const shoot = async name => {
    if (!shots) return;
    await new Promise(r => setTimeout(r, 300));
    fs.writeFileSync(path.join(shots, name), (await win.webContents.capturePage()).toPNG());
  };
  // A real click in the middle of an element.
  const click = async selector => {
    const at = await evaluate(`(() => { const e = ${selector}; e.scrollIntoView({ block: "center" }); const b = e.getBoundingClientRect(); return { x: Math.round(b.left + b.width / 2), y: Math.round(b.top + b.height / 2) }; })()`);
    win.webContents.sendInputEvent({ type: "mouseDown", x: at.x, y: at.y, button: "left", clickCount: 1 });
    win.webContents.sendInputEvent({ type: "mouseUp", x: at.x, y: at.y, button: "left", clickCount: 1 });
    await new Promise(r => setTimeout(r, 80));
  };
  const type = async text => {
    for (const keyCode of text) {
      win.webContents.sendInputEvent({ type: "keyDown", keyCode });
      win.webContents.sendInputEvent({ type: "char", keyCode });
      win.webContents.sendInputEvent({ type: "keyUp", keyCode });
    }
    await new Promise(r => setTimeout(r, 80));
  };
  const viewButton = `document.querySelector('[data-testid=kanban-proposed-view]')`;
  const rows = `[...document.querySelectorAll('[data-testid=kanban-proposed] .kb-proposal')]`;
  const row = key => `${rows}.find(r => r.dataset.ticket === ${JSON.stringify(key)})`;
  const inRow = (key, text) => `[...${row(key)}.querySelectorAll('button')].find(b => b.textContent === ${JSON.stringify(text)})`;
  const keys = `${rows}.map(r => r.dataset.ticket)`;
  const sheet = `document.querySelector('.kb-sheet')`;
  const toasts = `[...document.querySelectorAll('.oh-toast-text')].map(t => t.textContent)`;
  const errors = `[...document.querySelectorAll('.kb-error span')].map(s => s.textContent).join(' ')`;

  await win.loadURL(`http://127.0.0.1:${vite.httpServer.address().port}/kanban-test`);
  // The first load can wait for Vite to bundle the app's dependencies.
  await wait(`document.querySelectorAll('.oh-board .oh-card').length === 5`, 90000);
  // A headless window starts at 1 by 1 px until it's sized.
  win.setContentSize(1280, 860);
  await wait(`window.innerWidth === 1280`);

  // The button sits between Board and People and counts the proposals.
  assert.deepEqual(await evaluate(`[...document.querySelectorAll('[aria-label="Kanban view"] button')].map(b => b.textContent)`), ["Board", "Proposed (3)", "People"]);
  await shoot("kanban-proposed-button.png");
  await click(viewButton);
  await wait(`${viewButton}.getAttribute('aria-pressed') === 'true' && ${rows}.length === 3`);
  assert.equal(await evaluate(`document.querySelectorAll('.oh-board').length`), 0, "the board's columns give way to the list");
  assert.deepEqual(await evaluate(keys), ["REM-12", "REM-13", "REM-11"], "newest first");
  // Each row: key, project, title, why, Done when, and the buttons.
  const first = await evaluate(`(() => { const r = ${row("REM-12")}; return {
    key: r.querySelector('.oh-key').textContent, project: r.querySelector('[data-testid=ticket-project]').textContent, title: r.querySelector('h2').textContent,
    why: r.querySelector('.kb-proposal-why h3').textContent, done: [...r.querySelectorAll('.kb-done-list li')].map(li => li.textContent),
    buttons: [...r.querySelectorAll('.kb-proposal-actions button')].map(b => b.textContent), reason: r.querySelector('input').placeholder }; })()`);
  assert.deepEqual(first, { key: "REM-12", project: "Raticode project", title: "Make the exporter create a missing output folder", why: "Why Rem suggests this",
    done: ["Exporting into a missing folder creates it and succeeds", "A test covers the missing-folder case"], buttons: ["Approve", "Decline", "Open"], reason: "Reason (optional)" });
  // Exactly one row might duplicate REM-7.
  assert.deepEqual(await evaluate(`${rows}.map(r => r.querySelector('[data-testid=ticket-might-duplicate]')?.textContent || '')`), ["Might duplicate REM-7", "", ""]);
  // A long why is folded to 4 lines with Show all; a short one isn't.
  const fold = await evaluate(`(() => { const box = ${row("REM-12")}.querySelector('.kb-fold'); const lh = parseFloat(getComputedStyle(box).lineHeight);
    return { lines: box.clientHeight / lh, more: box.scrollHeight > box.clientHeight, toggle: ${row("REM-12")}.querySelector('.kb-fold-toggle')?.textContent, shortToggle: !!${row("REM-13")}.querySelector('.kb-fold-toggle') }; })()`);
  assert.ok(fold.lines <= 4.05 && fold.lines > 3, `the why is cut at 4 lines, not ${fold.lines}`);
  assert.equal(fold.more, true);
  assert.equal(fold.toggle, "Show all");
  assert.equal(fold.shortToggle, false, "a short why has no Show all");
  await shoot("kanban-proposed-list.png");
  // In a narrow window and the light theme, the buttons wrap instead of running off the row.
  if (shots) {
    await evaluate(`document.documentElement.classList.remove('dark')`);
    win.setContentSize(720, 860);
    await wait(`window.innerWidth === 720`);
    assert.ok(await evaluate(`${rows}.every(r => r.scrollWidth <= r.clientWidth + 1)`), "nothing runs past a row");
    await shoot("kanban-proposed-narrow-light.png");
    await evaluate(`document.documentElement.classList.add('dark')`);
    win.setContentSize(1280, 860);
    await wait(`window.innerWidth === 1280`);
  }
  await click(`${row("REM-12")}.querySelector('.kb-fold-toggle')`);
  await wait(`${row("REM-12")}.querySelector('.kb-fold-toggle').textContent === 'Show less'`);
  assert.ok(await evaluate(`(() => { const box = ${row("REM-12")}.querySelector('.kb-fold'); return box.scrollHeight <= box.clientHeight + 1; })()`), "Show all shows the whole why");
  await click(`${row("REM-12")}.querySelector('.kb-fold-toggle')`);

  // The key in Might duplicate opens that ticket.
  await click(`${row("REM-12")}.querySelector('.kb-duplicate-key')`);
  await wait(`${sheet}?.getAttribute('aria-label') === 'Ticket REM-7'`);
  await evaluate(`document.querySelector('.kb-sheet button[aria-label=Close]').click()`);
  await wait(`!${sheet}`);
  // Open shows the proposal's sheet, which also says what it might duplicate; closing it
  // gives focus back to its Open button.
  await click(inRow("REM-12", "Open"));
  await wait(`${sheet}?.getAttribute('aria-label') === 'Ticket REM-12'`);
  assert.equal(await evaluate(`${sheet}.querySelector('[data-testid=ticket-might-duplicate]')?.textContent`), "Might duplicate REM-7");
  assert.equal(await evaluate(`${row("REM-12")}.getAttribute('aria-current')`), "true");
  await shoot("kanban-proposed-sheet.png");
  await evaluate(`document.querySelector('.kb-sheet button[aria-label=Close]').click()`);
  await wait(`!${sheet} && document.activeElement === ${inRow("REM-12", "Open")}`);

  // Approve sends one approve change, and the row leaves before the desktop answers.
  changes.length = 0;
  held = {};
  held.promise = new Promise(resolve => { held.resolve = resolve; });
  await click(inRow("REM-13", "Approve"));
  await wait(`!${row("REM-13")} && ${viewButton}.textContent === 'Proposed (2)'`);
  assert.equal(changes.length, 0, "the row left before the desktop answered");
  held.resolve();
  held = null;
  await wait(`${toasts}.includes('REM-13 approved for To do.')`);
  assert.deepEqual(changes.map(({ ticket_id, action }) => ({ ticket_id, action })), [{ ticket_id: "t-13", action: "approve" }]);
  assert.deepEqual(await evaluate(keys), ["REM-12", "REM-11"]);
  await evaluate(`document.querySelectorAll('.oh-toast-dismiss').forEach(b => b.click())`);

  // Decline with a typed reason sends that reason, and the row leaves.
  changes.length = 0;
  await click(`${row("REM-11")}.querySelector('input')`);
  await type("Settings already shows this");
  await click(inRow("REM-11", "Decline"));
  await wait(`!${row("REM-11")} && ${viewButton}.textContent === 'Proposed (1)'`);
  await wait(`${toasts}.includes('REM-11 declined.')`);
  assert.deepEqual(changes.map(({ ticket_id, action, reason }) => ({ ticket_id, action, reason })), [{ ticket_id: "t-11", action: "decline", reason: "Settings already shows this" }]);
  await evaluate(`document.querySelectorAll('.oh-toast-dismiss').forEach(b => b.click())`);

  // A refused Decline brings the row back, and the board says why.
  changes.length = 0;
  refuse.set("t-12", "REM-12 changed on another computer.");
  await click(inRow("REM-12", "Decline"));
  await wait(`${errors} === "Couldn't decline REM-12, so it's back as it was. REM-12 changed on another computer."`);
  await wait(`!!${row("REM-12")} && ${viewButton}.textContent === 'Proposed (1)'`);
  assert.deepEqual(changes.map(({ ticket_id, action }) => ({ ticket_id, action })), [{ ticket_id: "t-12", action: "decline" }]);
  assert.equal("reason" in changes[0], false, "an empty reason isn't sent");
  await shoot("kanban-proposed-refused.png");

  // The chosen view is kept with the board's other filters across a reload.
  await win.webContents.reload();
  await wait(`${viewButton}?.getAttribute('aria-pressed') === 'true' && ${rows}.length === 1`, 30000);
  assert.equal(await evaluate(`JSON.parse(localStorage.getItem('raticode.boardFilters.v1')).boards.global.view`), "proposed");

  // With every proposal decided, the view says there's nothing to review.
  await click(inRow("REM-12", "Approve"));
  await wait(`${viewButton}.textContent === 'Proposed (0)' && document.querySelector('.kb-proposals-empty')?.textContent === 'Nothing to review right now.'`);
  await shoot("kanban-proposed-empty.png");

  console.log("Proposed: counts and lists 3 proposals newest first with why (folded at 4 lines), Done when and Might duplicate REM-7; Approve and Decline with a reason each send one change and the row leaves at once; a refused Decline comes back with its reason; the view survives a reload.");
}

main().then(() => { clearTimeout(timer); return vite?.close(); }).then(() => { fs.rmSync(profile, { recursive: true, force: true }); app.exit(0); }).catch(async (error) => {
  console.error(error);
  await vite?.close().catch(() => {});
  fs.rmSync(profile, { recursive: true, force: true });
  app.exit(1);
});
