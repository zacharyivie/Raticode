/* global __dirname, console, process, setTimeout, clearTimeout */
// Several tickets at once on the Global board, in a real Chromium page with real mouse and key
// input. Ctrl-click and Shift-click choose tickets, the bar under the board moves or cancels them
// all with one notice and one Undo, a running ticket is skipped and named, X and Mod+A choose
// from the keyboard, Escape clears, a drag of a chosen card moves them all, and a refused change
// is named while the others stay.
// Isolated: a fake board served by Vite that answers each change, no backend, no visible window.
require("../electron/tests/background-display.cjs").runInBackgroundDisplay();
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { testViteCacheDir } = require("../electron/tests/test-vite-cache.cjs");
const { app, BrowserWindow } = require("electron");
const profile = fs.mkdtempSync(path.join(os.tmpdir(), "raticode-kanban-selection-"));
app.setPath("userData", profile);
app.disableHardwareAcceleration();
app.commandLine.appendSwitch("no-sandbox");
app.commandLine.appendSwitch("disable-dev-shm-usage");
const timer = setTimeout(() => { console.error("Kanban selection test timed out"); app.exit(1); }, 180000);
const shots = process.env.KANBAN_SELECTION_SCREENSHOTS || "";

function ticket(n, status, extras = {}) {
  return { ticket_id: `t-${n}`, scope: "rem", key: `REM-${n}`, title: `Ticket number ${n} on the board`, description: "", status, priority: "medium",
    assignee_id: "rem", assignee: "Rem", proposed: false, auto_approved: false, proposal_reason: "", duplicate_of: "", created_by: "user",
    created_at: "2026-12-01T11:00:00Z", updated_at: "2026-12-01T11:00:00Z", revision: 1, running: false, paused: "", block_reason: "", summary: "",
    type: "develop", project_dir: "/work/Raticode", project: "Raticode", backlog_score: 0, skip_reason: "", self_work_scope: "assigned",
    run_id: "", thread_id: "", branch: "", landed: false, waits_for: [], waiting: false, wait_notice: "", usage: null, ...extras };
}
// Backlog shows REM-1, REM-2 and REM-3 in that order (by Rem's ranking).
const tickets = [
  ticket(1, "backlog", { backlog_score: 3 }), ticket(2, "backlog", { backlog_score: 2 }), ticket(3, "backlog", { backlog_score: 1 }),
  ticket(4, "todo"), ticket(9, "in_progress", { running: true }),
];
let version = 1;
const changes = [];
// A change the fake desktop refuses, by ticket id, with its message.
const refuse = new Map();
const fixture = () => ({
  version: `v${version}`,
  board: { tickets, counts: {}, earlier: 0,
    participants: [{ participant_id: "rem", kind: "rem", name: "Rem", title: "Coordinator", projects: ["/work/Raticode"], assignable: ["/work/Raticode"], unavailable: [], hidden_projects: 0, revision: 1 }],
    projects: [{ root: "/work/Raticode", name: "Raticode", available: true }] },
  self_work: null,
});

// The desktop's side of a change: a move or edit at the right revision, answered with its ticket.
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
  if (item.running) return [409, { detail: `${item.key} is running.` }];
  if (change.action === "move") item.status = change.column;
  else if (change.action === "edit" && change.priority) item.priority = change.priority;
  else return [400, { detail: "Not in this test." }];
  item.revision += 1;
  version += 1;
  return [200, { ticket: item }];
}

let vite;

async function main() {
  await app.whenReady();
  const { createServer } = await import("vite");
  vite = await createServer({ configLoader: "runner", root: path.join(__dirname, ".."), logLevel: "error", cacheDir: testViteCacheDir("kanban-selection"),
    server: { host: "127.0.0.1", port: 0 }, plugins: [{
      name: "kanban-selection-test",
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
  const win = new BrowserWindow({ width: 1400, height: 760, show: true, webPreferences: { partition: "kanban-selection", contextIsolation: true } });
  // The page's errors go to the test's output, so a board that never draws says why.
  win.webContents.on("console-message", details => { if (details.level === "error") console.error(`page: ${details.message}`); });
  const evaluate = source => win.webContents.executeJavaScript(source, true);
  const wait = async (source, ms = 15000) => {
    const deadline = Date.now() + ms;
    while (!(await evaluate(source))) {
      if (Date.now() > deadline) throw new Error(`Missing UI condition: ${source}\nThe page showed: ${await evaluate(`location.href + ' ' + document.body.innerText.slice(0, 600)`)}`);
      await new Promise(r => setTimeout(r, 50));
    }
  };
  const shoot = async name => {
    if (!shots) return;
    await new Promise(r => setTimeout(r, 250));
    fs.writeFileSync(path.join(shots, name), (await win.webContents.capturePage()).toPNG());
  };
  const card = key => `[...document.querySelectorAll('.oh-board .oh-card')].find(c => c.querySelector('.oh-key')?.textContent === ${JSON.stringify(key)})`;
  const inColumn = (label, keys) => `(() => { const col = [...document.querySelectorAll('.oh-board > .col')].find(c => c.getAttribute('aria-label') === ${JSON.stringify(label)});
    const shown = [...col.querySelectorAll('.oh-card .oh-key')].map(k => k.textContent); return ${JSON.stringify(keys)}.every(k => shown.includes(k)) && !col.querySelector('.oh-card[aria-busy]'); })()`;
  const bar = `document.querySelector('[data-testid=kanban-selection]')`;
  const barCount = `(${bar}?.querySelector('.kb-bulk-count')?.textContent || '')`;
  const toasts = `[...document.querySelectorAll('.oh-toast')].map(t => ({ text: t.querySelector('.oh-toast-text').textContent, actions: [...t.querySelectorAll('.oh-toast-action')].map(b => b.textContent) }))`;
  const press = text => evaluate(`[...${bar}.querySelectorAll('button')].find(b => b.textContent === ${JSON.stringify(text)}).click()`);
  // A real click on a card, with the keys held that the user would hold.
  const click = async (key, modifiers = []) => {
    const at = await evaluate(`(() => { const b = ${card(key)}.getBoundingClientRect(); return { x: Math.round(b.left + 24), y: Math.round(b.top + 12) }; })()`);
    win.webContents.sendInputEvent({ type: "mouseDown", x: at.x, y: at.y, button: "left", clickCount: 1, modifiers });
    win.webContents.sendInputEvent({ type: "mouseUp", x: at.x, y: at.y, button: "left", clickCount: 1, modifiers });
    await new Promise(r => setTimeout(r, 60));
  };
  const key = async (keyCode, modifiers = []) => {
    win.webContents.sendInputEvent({ type: "keyDown", keyCode, modifiers });
    if (keyCode.length === 1 && !modifiers.length) win.webContents.sendInputEvent({ type: "char", keyCode, modifiers });
    win.webContents.sendInputEvent({ type: "keyUp", keyCode, modifiers });
    await new Promise(r => setTimeout(r, 60));
  };
  const picked = `[...document.querySelectorAll('.oh-card.is-picked .oh-key')].map(k => k.textContent).sort().join(',')`;

  await win.loadURL(`http://127.0.0.1:${vite.httpServer.address().port}/kanban-test`);
  // The first load can wait for Vite to bundle the app's dependencies.
  await wait(`document.querySelectorAll('.oh-board .oh-card').length === 5`, 90000);
  // A headless window starts at 1 by 1 px until it's sized, and every column must fit for the clicks.
  win.setContentSize(1400, 760);
  await wait(`window.innerWidth === 1400`);

  // Ctrl-click two Backlog tickets and Shift-click a third: all three are chosen.
  await click("REM-1", ["control"]);
  await click("REM-2", ["control"]);
  await click("REM-3", ["shift"]);
  await wait(`${barCount} === '3 selected'`);
  assert.equal(await evaluate(picked), "REM-1,REM-2,REM-3");
  assert.equal(await evaluate(`!!document.querySelector('.kb-sheet')`), false, "choosing tickets doesn't open one");
  const offered = await evaluate(`[...${bar}.querySelectorAll('button, select')].map(b => b.tagName === 'SELECT' ? b.options[0].textContent : b.textContent || b.getAttribute('aria-label'))`);
  assert.deepEqual(offered, ["To do", "Mark done", "Cancel tickets", "Priority…", "Clear selection"]);
  await shoot("kanban-selection-bar.png");

  // To do moves all three, with one notice and one Undo, and ends the selection.
  await press("To do");
  await wait(inColumn("To do", ["REM-1", "REM-2", "REM-3"]));
  await wait(`${toasts}.length === 1`);
  assert.deepEqual(await evaluate(toasts), [{ text: "3 tickets moved to To do.", actions: ["Undo"] }]);
  assert.equal(await evaluate(`!${bar}`), true, "the bar goes once the tickets have moved");
  assert.deepEqual(changes.map(change => [change.ticket_id, change.column]), [["t-1", "todo"], ["t-2", "todo"], ["t-3", "todo"]]);
  await shoot("kanban-selection-moved.png");

  // Undo puts all three back in Backlog.
  await evaluate(`[...document.querySelectorAll('.oh-toast-action')].find(b => b.textContent === 'Undo').click()`);
  await wait(inColumn("Backlog", ["REM-1", "REM-2", "REM-3"]));
  await wait(`${toasts}.some(t => t.text === '3 tickets moved back to Backlog.')`);
  await evaluate(`document.querySelectorAll('.oh-toast-dismiss').forEach(b => b.click())`);

  // A running ticket and two Backlog tickets: Cancel tickets cancels the two and names the running one.
  changes.length = 0;
  await click("REM-9", ["control"]);
  await click("REM-1", ["control"]);
  await click("REM-2", ["control"]);
  await wait(`${barCount} === '3 selected'`);
  assert.match(await evaluate(`[...${bar}.querySelectorAll('button')].find(b => b.textContent === 'Cancel tickets').title`), /^Skips REM-9 \(running\)$/);
  await press("Cancel tickets");
  await wait(`${toasts}.some(t => t.text === '2 tickets cancelled. Skipped REM-9 (running).')`);
  await wait(`!${card("REM-1")} && !${card("REM-2")}`);
  assert.ok(await evaluate(inColumn("In progress", ["REM-9"])), "the running ticket stays where it was");
  assert.deepEqual(changes.map(change => [change.ticket_id, change.column]), [["t-1", "cancelled"], ["t-2", "cancelled"]], "nothing is sent for the running ticket");
  assert.deepEqual((await evaluate(toasts)).find(t => t.text.startsWith("2 tickets cancelled")).actions, ["Undo"]);
  await shoot("kanban-selection-skipped.png");
  await evaluate(`document.querySelectorAll('.oh-toast-dismiss').forEach(b => b.click())`);

  // X chooses the focused ticket, Mod+A every ticket shown, and Escape clears.
  await evaluate(`${card("REM-3")}.focus()`);
  await key("x");
  await wait(`${barCount} === '1 selected'`);
  await key("a", ["control"]);
  await wait(`${barCount} === '3 selected'`);
  assert.equal(await evaluate(picked), "REM-3,REM-4,REM-9");
  await key("Escape");
  await wait(`!${bar}`);
  assert.equal(await evaluate(picked), "", "Escape clears every chosen ticket");

  // Dragging a chosen card moves every chosen ticket.
  changes.length = 0;
  await click("REM-3", ["control"]);
  await click("REM-4", ["control"]);
  await wait(`${barCount} === '2 selected'`);
  await evaluate(`(() => { const dt = new DataTransfer(); ${card("REM-3")}.dispatchEvent(new DragEvent('dragstart', { bubbles: true, cancelable: true, dataTransfer: dt }));
    const target = document.querySelector('.col-body[data-col=done]');
    target.dispatchEvent(new DragEvent('dragover', { bubbles: true, cancelable: true, dataTransfer: dt }));
    target.dispatchEvent(new DragEvent('drop', { bubbles: true, cancelable: true, dataTransfer: dt })); })()`);
  await wait(inColumn("Done", ["REM-3", "REM-4"]));
  await wait(`${toasts}.some(t => t.text === '2 tickets moved to Done.')`);
  assert.deepEqual(changes.map(change => [change.ticket_id, change.column]), [["t-3", "done"], ["t-4", "done"]]);
  await evaluate(`document.querySelectorAll('.oh-toast-dismiss').forEach(b => b.click())`);

  // A refused change is named, and the others stay.
  refuse.set("t-4", "REM-4 changed on another computer.");
  await click("REM-3", ["control"]);
  await click("REM-4", ["control"]);
  await wait(`${barCount} === '2 selected'`);
  await press("Backlog");
  await wait(inColumn("Backlog", ["REM-3"]));
  await wait(`${toasts}.some(t => t.text === 'REM-3 moved to Backlog.')`);
  await wait(inColumn("Done", ["REM-4"]));
  assert.equal(await evaluate(`[...document.querySelectorAll('.kb-error span')].map(s => s.textContent).join(' ')`),
    "Couldn't move REM-4 to Backlog, so it's back as it was. REM-4 changed on another computer.");
  await shoot("kanban-selection-refused.png");

  console.log("Selection: Ctrl/Shift-click, X, Mod+A and Escape choose and clear tickets; To do, Undo, Cancel tickets (skipping a running one), a drag and a refused change each end in one notice.");
}

main().then(() => { clearTimeout(timer); return vite?.close(); }).then(() => { fs.rmSync(profile, { recursive: true, force: true }); app.exit(0); }).catch(async (error) => {
  console.error(error);
  await vite?.close().catch(() => {});
  fs.rmSync(profile, { recursive: true, force: true });
  app.exit(1);
});
