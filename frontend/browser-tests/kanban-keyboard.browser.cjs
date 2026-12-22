/* global __dirname, console, process, setTimeout, clearTimeout */
// The Global board from the keyboard, in a real Chromium page with real key input. The board is
// one Tab stop: Tab from the toolbar lands on one card and the next Tab leaves the board. Arrow
// keys move between cards (Down in the column, Right to the nearest card in the next column that
// has cards), Home and End go to the column's first and last, Ctrl+Home and Ctrl+End to the
// board's, Enter and Space open the focused ticket, closing it puts focus back on that card, and
// Shift+Tab returns to the card focused last.
// Isolated: a fake board served by Vite, no backend, no visible window.
require("../electron/tests/background-display.cjs").runInBackgroundDisplay();
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { testViteCacheDir } = require("../electron/tests/test-vite-cache.cjs");
const { app, BrowserWindow } = require("electron");
const profile = fs.mkdtempSync(path.join(os.tmpdir(), "raticode-kanban-keyboard-"));
app.setPath("userData", profile);
app.disableHardwareAcceleration();
app.commandLine.appendSwitch("no-sandbox");
app.commandLine.appendSwitch("disable-dev-shm-usage");
const timer = setTimeout(() => { console.error("Kanban keyboard test timed out"); app.exit(1); }, 180000);
const shots = process.env.KANBAN_KEYBOARD_SCREENSHOTS || "";

function ticket(n, status, extras = {}) {
  return { ticket_id: `t-${n}`, scope: "rem", key: `REM-${n}`, title: `Ticket number ${n} on the board`, description: "", status, priority: "medium",
    assignee_id: "rem", assignee: "Rem", proposed: false, auto_approved: false, proposal_reason: "", duplicate_of: "", created_by: "user",
    created_at: "2026-12-01T11:00:00Z", updated_at: "2026-12-01T11:00:00Z", revision: 1, running: false, paused: "", block_reason: "", summary: "",
    type: "develop", project_dir: "/work/Raticode", project: "Raticode", backlog_score: 0, skip_reason: "", self_work_scope: "assigned",
    run_id: "", thread_id: "", branch: "", landed: false, waits_for: [], waiting: false, wait_notice: "", usage: null, ...extras };
}
// Twelve tickets. Backlog shows REM-1, REM-2, REM-3 (by Rem's ranking), To do is empty, In progress
// shows REM-4 to REM-7 (newest first), In review REM-8 and REM-9, Blocked is empty and Done shows
// REM-10 to REM-12.
const day = n => `2026-12-${String(n).padStart(2, "0")}T11:00:00Z`;
const tickets = [
  ticket(1, "backlog", { backlog_score: 3 }), ticket(2, "backlog", { backlog_score: 2 }), ticket(3, "backlog", { backlog_score: 1 }),
  ticket(4, "in_progress", { created_at: day(14) }), ticket(5, "in_progress", { created_at: day(13) }), ticket(6, "in_progress", { created_at: day(12) }), ticket(7, "in_progress", { created_at: day(11) }),
  ticket(8, "in_review", { created_at: day(14) }), ticket(9, "in_review", { created_at: day(13) }),
  ticket(10, "done", { created_at: day(14) }), ticket(11, "done", { created_at: day(13) }), ticket(12, "done", { created_at: day(12) }),
];
const fixture = () => ({
  version: "v1",
  board: { tickets, counts: {}, earlier: 0,
    participants: [{ participant_id: "rem", kind: "rem", name: "Rem", title: "Coordinator", projects: ["/work/Raticode"], assignable: ["/work/Raticode"], unavailable: [], hidden_projects: 0, revision: 1 }],
    projects: [{ root: "/work/Raticode", name: "Raticode", available: true }] },
  self_work: null,
});

let vite;

async function main() {
  await app.whenReady();
  const { createServer } = await import("vite");
  vite = await createServer({ configLoader: "runner", root: path.join(__dirname, ".."), logLevel: "error", cacheDir: testViteCacheDir("kanban-keyboard"),
    server: { host: "127.0.0.1", port: 0 }, plugins: [{
      name: "kanban-keyboard-test",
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
          response.end(JSON.stringify(route === "/api/rem/kanban" ? fixture() : {}));
        });
      },
    }] });
  await vite.listen();
  const win = new BrowserWindow({ width: 1400, height: 760, show: true, webPreferences: { partition: "kanban-keyboard", contextIsolation: true } });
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
  const key = async (keyCode, modifiers = []) => {
    win.webContents.sendInputEvent({ type: "keyDown", keyCode, modifiers });
    if (keyCode.length === 1 && !modifiers.length) win.webContents.sendInputEvent({ type: "char", keyCode, modifiers });
    win.webContents.sendInputEvent({ type: "keyUp", keyCode, modifiers });
    await new Promise(r => setTimeout(r, 60));
  };
  const card = name => `[...document.querySelectorAll('.oh-board .oh-card')].find(c => c.querySelector('.oh-key')?.textContent === ${JSON.stringify(name)})`;
  const focused = `(document.activeElement?.closest?.('.oh-card')?.querySelector('.oh-key')?.textContent || '')`;
  // What has focus, as the user would name it: a card's key, a control's label, or "outside".
  const where = `(() => { const el = document.activeElement; if (!el || el === document.body) return 'outside';
    if (el.classList.contains('oh-card')) return 'card ' + el.querySelector('.oh-key').textContent;
    if (el.closest('.oh-board')) return 'in board';
    return el.getAttribute('aria-label') || el.title || el.placeholder || el.closest('label')?.textContent.trim() || el.textContent.trim() || el.tagName; })()`;
  const outside = place => !place.startsWith("card ") && place !== "in board";
  const columnOf = name => `${card(name)}.closest('.col').getAttribute('aria-label')`;
  const tabStops = `[...document.querySelectorAll('.oh-board .oh-card')].filter(c => c.tabIndex === 0).map(c => c.querySelector('.oh-key').textContent)`;
  const expectFocus = async (name, why) => {
    try {
      await wait(`${focused} === ${JSON.stringify(name)}`, 3000);
    } catch {
      assert.fail(`${why}: focus is on ${await evaluate(where)}`);
    }
  };

  await win.loadURL(`http://127.0.0.1:${vite.httpServer.address().port}/kanban-test`);
  // The first load can wait for Vite to bundle the app's dependencies.
  await wait(`document.querySelectorAll('.oh-board .oh-card').length === 12`, 90000);
  // A headless window starts at 1 by 1 px until it's sized, and every column must fit.
  win.setContentSize(1400, 760);
  await wait(`window.innerWidth === 1400`);

  // Every card keeps its name and description, and only the first card is in the Tab order.
  assert.deepEqual(await evaluate(tabStops), ["REM-1"]);
  assert.equal(await evaluate(`[...document.querySelectorAll('.oh-board .oh-card')].every(c => c.getAttribute('role') === 'button'
    && c.getAttribute('aria-label') === c.querySelector('.oh-key').textContent + ' ' + c.querySelector('.title').textContent
    && (c.getAttribute('aria-describedby') || '').split(' ').every(id => id && document.getElementById(id)))`), true,
  "each card is a button named by its key and title, described by the lines it shows");
  assert.equal(await evaluate(`${card("REM-1")}.getAttribute('aria-describedby').split(' ').map(id => document.getElementById(id).textContent).join(' ')`), "Raticode project");

  // Tab from the search box passes the toolbar's last two controls, lands on one card, and the next
  // Tab leaves the board: twelve cards are one Tab stop.
  await evaluate(`document.querySelector('.kb-search input').focus()`);
  const stops = [];
  for (let n = 0; n < 4; n += 1) {
    await key("Tab");
    stops.push(await evaluate(where));
  }
  // Nothing follows the board on this page, so the fourth Tab wraps to the page's first control.
  assert.deepEqual(stops.slice(0, 3), ["Rem", "Closed", "card REM-1"], "the person filter, Closed, then one card");
  assert.ok(outside(stops[3]), `the second Tab from the card leaves the board, not to ${stops[3]}`);

  // Arrow keys from the first card.
  await evaluate(`${card("REM-1")}.focus()`);
  await key("Down");
  await expectFocus("REM-2", "Down goes to the next card in the column");
  assert.deepEqual(await evaluate(tabStops), ["REM-2"], "the focused card becomes the Tab stop");
  // Right skips the empty To do and lands on the In progress card nearest REM-2's height.
  const nearest = await evaluate(`(() => { const mid = el => { const b = el.getBoundingClientRect(); return b.top + b.height / 2; };
    const from = mid(${card("REM-2")}); const col = [...document.querySelectorAll('.oh-board > .col')].find(c => c.getAttribute('aria-label') === 'In progress');
    return [...col.querySelectorAll('.oh-card')].reduce((best, c) => Math.abs(mid(c) - from) < Math.abs(mid(best) - from) ? c : best).querySelector('.oh-key').textContent; })()`);
  assert.equal(nearest, "REM-5", "the fixture puts REM-5 beside REM-2");
  await key("Right");
  await expectFocus("REM-5", "Right goes to the nearest card in the next column with cards");
  assert.equal(await evaluate(columnOf("REM-5")), "In progress");
  await shoot("kanban-keyboard-arrow.png");
  await key("Up");
  await expectFocus("REM-4", "Up goes to the card above");
  await key("Up");
  await expectFocus("REM-4", "Up at the column's top stays");
  await key("End");
  await expectFocus("REM-7", "End goes to the column's last card");
  await key("Home");
  await expectFocus("REM-4", "Home goes to the column's first card");
  await key("Right");
  await expectFocus("REM-8", "Right from In progress goes to In review");
  await key("Right");
  await expectFocus("REM-10", "Right skips the empty Blocked column");
  await key("Right");
  await expectFocus("REM-10", "Right from the last column stays");
  await key("Left");
  await expectFocus("REM-8", "Left skips the empty Blocked column");
  await key("End", ["control"]);
  await expectFocus("REM-12", "Ctrl+End goes to the board's last card");
  await key("Home", ["control"]);
  await expectFocus("REM-1", "Ctrl+Home goes to the board's first card");
  await key("Down");
  await key("Down");
  await expectFocus("REM-3", "Down twice");
  await key("Down");
  await expectFocus("REM-3", "Down at the column's bottom stays");

  // Tab leaves the board and Shift+Tab comes back to the card focused last.
  await key("Tab");
  assert.ok(outside(await evaluate(where)), "Tab from a card leaves the board");
  await key("Tab", ["shift"]);
  await expectFocus("REM-3", "Shift+Tab returns to the card focused last");

  // Enter opens the focused ticket, and closing it puts focus back on that card.
  await key("Right");
  await key("End");
  await expectFocus("REM-7", "End in In progress");
  await key("Return");
  await wait(`document.querySelector('.kb-sheet')?.getAttribute('aria-label') === 'Ticket REM-7'`);
  assert.equal(await evaluate(`${card("REM-7")}.getAttribute('aria-current')`), "true");
  await shoot("kanban-keyboard-open.png");
  await evaluate(`document.querySelector('.kb-sheet [aria-label=Close]').click()`);
  await wait(`!document.querySelector('.kb-sheet')`);
  await expectFocus("REM-7", "closing the ticket puts focus back on its card");
  assert.deepEqual(await evaluate(tabStops), ["REM-7"]);
  // Space opens it too.
  await key("Up");
  await key("Space");
  await wait(`document.querySelector('.kb-sheet')?.getAttribute('aria-label') === 'Ticket REM-6'`);
  await evaluate(`document.querySelector('.kb-sheet [aria-label=Close]').click()`);
  await wait(`!document.querySelector('.kb-sheet')`);
  await expectFocus("REM-6", "closing puts focus back after Space");

  // A search that hides the Tab stop's card hands the Tab stop to the first card shown.
  await evaluate(`(() => { const input = document.querySelector('.kb-search input'); const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
    set.call(input, 'number 1'); input.dispatchEvent(new Event('input', { bubbles: true })); })()`);
  await wait(`document.querySelectorAll('.oh-board .oh-card').length === 4`);
  assert.deepEqual(await evaluate(tabStops), ["REM-1"], "REM-1, REM-10, REM-11 and REM-12 match; the first is the Tab stop");

  console.log("Keyboard: 12 cards are one Tab stop; Up, Down, Left, Right, Home, End, Ctrl+Home and Ctrl+End move between cards, skipping empty columns; Enter and Space open the ticket and closing it returns focus to its card.");
}

main().then(() => { clearTimeout(timer); return vite?.close(); }).then(() => { fs.rmSync(profile, { recursive: true, force: true }); app.exit(0); }).catch(async (error) => {
  console.error(error);
  await vite?.close().catch(() => {});
  fs.rmSync(profile, { recursive: true, force: true });
  app.exit(1);
});
