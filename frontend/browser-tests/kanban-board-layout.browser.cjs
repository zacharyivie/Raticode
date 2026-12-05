/* global __dirname, console, process, setTimeout, clearTimeout */
// The Global board's columns in a real Chromium layout. Every card stays inside its own
// column, long text wraps, and the board scrolls sideways when the columns don't fit. A
// card's bottom row (person, token usage, Auto-approved) used to set the width of its
// whole column's cards, so Done's cards painted over Blocked's. A card shows at most 3 lines
// of title and 2 of its block, skip or wait line, while the tooltip, the screen-reader text
// and the open ticket keep all of it.
// Isolated: a fake board served by Vite, no backend, no real data, no visible window.
require("../electron/tests/background-display.cjs").runInBackgroundDisplay();
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { testViteCacheDir } = require("../electron/tests/test-vite-cache.cjs");
const { app, BrowserWindow } = require("electron");
const profile = fs.mkdtempSync(path.join(os.tmpdir(), "raticode-kanban-layout-"));
app.setPath("userData", profile);
app.disableHardwareAcceleration();
app.commandLine.appendSwitch("no-sandbox");
app.commandLine.appendSwitch("disable-dev-shm-usage");
const timer = setTimeout(() => { console.error("Kanban board layout test timed out"); app.exit(1); }, 120000);
const shots = process.env.KANBAN_LAYOUT_SCREENSHOTS || "";

const longWord = "Supercalifragilisticexpialidocious".repeat(4);
// Long enough to run past a card's 3 title lines and 2 block lines at every width.
const longTitle = "Keep the board readable when a ticket title runs long: ".padEnd(160, "wrap this title over many lines on the card ");
const longReason = "The review left these checks unresolved: ".padEnd(1000, "run the regression tests again and say which ones failed and why. ");
const skipReason = `Rem left this out because ${longWord} `.padEnd(600, "it is outside every open objective. ");
const longNote ="REM-8 was cancelled, so this ticket won't start on its own: ".padEnd(400, "remove it from the list, restore it, or start this one. ");
function ticket(n, status, extras = {}) {
  return { ticket_id: `t-${status}-${n}`, scope: "rem", key: `REM-${n}`,
    title: `Back up Rem's database and start safely when it's damaged, number ${n}`, description: "", status, priority: "medium",
    assignee_id: "rem", assignee: "Rem", proposed: false, auto_approved: true, proposal_reason: "", duplicate_of: "", created_by: "self_work",
    created_at: "2026-11-14T11:00:00Z", updated_at: "2026-11-14T11:00:00Z", revision: 1, running: false, paused: "", block_reason: "", summary: "",
    type: "develop", project_dir: "/work/Raticode", project: "Raticode", backlog_score: 0, skip_reason: "", self_work_scope: "assigned",
    run_id: "", thread_id: "", branch: "", landed: false, waits_for: [], waiting: false, wait_notice: "",
    usage: { calls: 12, total_tokens: 14_600_000 + n * 1000, unknown_calls: n % 3 === 0 ? 2 : 0, partial_calls: 0 }, ...extras };
}
const tickets = [
  ...Array.from({ length: 53 }, (_, i) => ticket(100 + i, "done", i === 0 ? { title: `An unbroken ${longWord} title` } : {})),
  ...Array.from({ length: 14 }, (_, i) => ticket(50 + i, "blocked", { project: "second-brain-with-a-long-project-name",
    block_reason: `The review left these checks unresolved: requested maintenance issue within ${longWord} scope. Run relevant regression tests and required checks` })),
  ticket(1, "todo", { auto_approved: false, paused: "user", waits_for: [{ ticket_id: "t-x", key: "REM-9", title: `Waits on ${longWord}`, status: "todo" }] }),
  ticket(2, "in_progress", { running: true }),
  ticket(3, "backlog", { proposed: true, auto_approved: false }),
  ticket(4, "in_review", { skip_reason: skipReason }),
  ticket(5, "todo", { wait_notice: longNote }),
  ticket(7, "blocked", { title: longTitle, block_reason: longReason }),
];
const fixture = {
  version: "v1",
  board: { tickets, counts: {}, earlier: 0,
    participants: [{ participant_id: "rem", kind: "rem", name: "Rem", title: "Coordinator", projects: ["/work/Raticode"], assignable: ["/work/Raticode"], unavailable: [], hidden_projects: 0, revision: 1 }],
    projects: [{ root: "/work/Raticode", name: "Raticode", available: true }] },
  self_work: null,
};
let vite;

// Where each column and card sits, and anything that spills out of a card or column.
const MEASURE = `(() => {
  const r = el => { const b = el.getBoundingClientRect(); return { left: b.left, right: b.right, top: b.top, bottom: b.bottom, width: b.width }; };
  const wrap = document.querySelector('.oh-board-wrap');
  const columns = [...document.querySelectorAll('.oh-board > .col')].map(col => ({
    label: col.getAttribute('aria-label'), box: r(col), header: r(col.querySelector('header')),
    cards: [...col.querySelectorAll('.oh-card')].map(card => ({ key: card.querySelector('.oh-key').textContent, box: r(card),
      spill: card.scrollWidth - card.clientWidth,
      // Text spilling out of a row can hide in the card's padding, so each row is measured too.
      rows: [...card.children].filter(row => row.getClientRects().length && !row.classList.contains('livebar')).map(row => ({ name: row.className, spill: row.scrollWidth - row.clientWidth })),
      parts: [...card.querySelectorAll('*')].filter(el => el.getClientRects().length && !el.closest('.livebar')).map(el => ({ tag: el.className?.baseVal ?? el.className, box: r(el) })) })),
  }));
  return { columns, wrap: { scrollWidth: wrap.scrollWidth, clientWidth: wrap.clientWidth }, page: document.documentElement.scrollWidth - document.documentElement.clientWidth };
})()`;

// How many lines a card's title and status lines take, and the full text it keeps for tooltips and screen readers.
const CLAMP = key => `(() => {
  const card = [...document.querySelectorAll('.oh-board .oh-card')].find(c => c.querySelector('.oh-key')?.textContent === ${JSON.stringify(key)});
  const lines = el => el ? el.getBoundingClientRect().height / parseFloat(getComputedStyle(el).lineHeight) : 0;
  const top = el => el ? el.getBoundingClientRect().top : 0;
  const flag = card.querySelector('.flag');
  return { title: lines(card.querySelector('.title')), flag: lines(card.querySelector('.flag > span')),
    scope: lines(card.querySelector('.kb-scope > span')), wait: lines(card.querySelector('.kb-wait-notice > span')),
    flagTitle: flag?.getAttribute('title') || '', iconDrop: flag?.querySelector('svg') ? top(flag.querySelector('svg')) - top(flag.querySelector('span')) : 0,
    label: card.getAttribute('aria-label'),
    description: (card.getAttribute('aria-describedby') || '').split(' ').filter(Boolean).map(id => document.getElementById(id)?.textContent || '') };
})()`;

function check(layout, width, board, count) {
  const where = `on ${board} at ${width} px`;
  assert.equal(layout.columns.length, count, `${count} columns ${where}`);
  layout.columns.forEach((col, index) => {
    const next = layout.columns[index + 1];
    if (next) assert.ok(col.box.right <= next.box.left + 0.5, `${col.label} overlaps ${next.label} ${where}`);
    for (const card of col.cards) {
      assert.ok(card.box.left >= col.box.left - 0.5 && card.box.right <= col.box.right + 0.5,
        `${card.key} in ${col.label} is ${Math.round(card.box.width)} px wide and spills past its column (${Math.round(col.box.left)}-${Math.round(col.box.right)}) ${where}`);
      assert.ok(card.spill <= 1, `${card.key} in ${col.label} overflows inside itself by ${card.spill} px ${where}`);
      for (const row of card.rows) {
        assert.ok(row.spill <= 1, `${row.name} in ${card.key} (${col.label}) overflows by ${row.spill} px ${where}`);
      }
      for (const part of card.parts) {
        assert.ok(part.box.right <= card.box.right + 0.5 && part.box.left >= card.box.left - 0.5,
          `${part.tag} in ${card.key} (${col.label}) pokes out of its card ${where}`);
      }
    }
  });
  assert.equal(layout.page, 0, `the page itself doesn't scroll sideways ${where}`);
}

async function main() {
  await app.whenReady();
  const { createServer } = await import("vite");
  vite = await createServer({ configLoader: "runner", root: path.join(__dirname, ".."), logLevel: "error", cacheDir: testViteCacheDir("kanban-layout"),
    server: { host: "127.0.0.1", port: 0 }, plugins: [{
      name: "kanban-board-layout-test",
      resolveId(id) { if (id === "/kanban-entry.jsx") return id; },
      load(id) {
        if (id !== "/kanban-entry.jsx") return;
        return `import React from "react"; import { createRoot } from "react-dom/client";
          import KanbanWorkspace from "/src/components/KanbanWorkspace.jsx"; import "/src/styles/index.css";
          document.documentElement.classList.add("dark");
          const h = React.createElement;
          createRoot(document.getElementById("root")).render(h("div", { style: { display: "flex", height: "100vh" } }, h(KanbanWorkspace)));`;
      },
      configureServer(server) {
        server.middlewares.use(async (request, response, next) => {
          if (request.url.split("?")[0] === "/kanban-test") {
            response.setHeader("Content-Type", "text/html");
            response.end(await server.transformIndexHtml("/kanban-test", `<html><body class="bg-canvas" style="margin:0"><div id="root"></div><script type="module" src="/kanban-entry.jsx"></script></body></html>`));
            return;
          }
          if (!request.url.startsWith("/api/")) return next();
          response.setHeader("Content-Type", "application/json");
          response.end(JSON.stringify(request.url.split("?")[0] === "/api/rem/kanban" ? fixture : {}));
        });
      },
    }] });
  await vite.listen();
  // About the width of the user's screenshot, then a laptop and a wide screen.
  const win = new BrowserWindow({ width: 730, height: 720, show: true, webPreferences: { partition: "kanban-board-layout", contextIsolation: true } });
  const evaluate = source => win.webContents.executeJavaScript(source, true);
  const wait = async (source, ms = 20000) => {
    const deadline = Date.now() + ms;
    while (!(await evaluate(source))) { if (Date.now() > deadline) throw new Error(`Missing UI condition: ${source}`); await new Promise(r => setTimeout(r, 50)); }
  };
  const origin = `http://127.0.0.1:${vite.httpServer.address().port}/kanban-test`;
  const boards = [
    { name: "the Global board", url: origin, cards: tickets.length, columns: 6, narrow: "Blocked", wide: "Done", wideCount: 53, narrowCount: 15, usage: ".kb-usage", long: "REM-7" },
  ];
  for (const board of boards) {
    await win.loadURL(board.url);
    await wait(`document.querySelectorAll('.oh-board .oh-card').length === ${board.cards}`);
    for (const width of [730, 1280, 1920]) {
      win.setContentSize(width, 720);
      await wait(`window.innerWidth === ${width}`);
      await new Promise(r => setTimeout(r, 150));
      const layout = await evaluate(MEASURE);
      if (shots) {
        await evaluate(`document.querySelector('.oh-board-wrap').scrollLeft = 1e6`);
        await new Promise(r => setTimeout(r, 100));
        fs.writeFileSync(path.join(shots, `global-${width}.png`), (await win.webContents.capturePage()).toPNG());
        await evaluate(`document.querySelector('.oh-board-wrap').scrollLeft = 0`);
      }
      check(layout, width, board.name, board.columns);
      const where = `on ${board.name} at ${width} px`;
      const wide = layout.columns.find(col => col.label === board.wide);
      const narrow = layout.columns.find(col => col.label === board.narrow);
      assert.equal(wide.cards.length, board.wideCount);
      assert.equal(narrow.cards.length, board.narrowCount);
      // Done's cards line up under Done's header, not shifted towards its neighbour.
      assert.ok(Math.abs(wide.cards[0].box.left - wide.header.left) < 12, `${board.wide}'s cards line up with its header ${where}`);
      // An unbroken title wraps over several lines inside the column.
      assert.ok(wide.cards[0].box.bottom - wide.cards[0].box.top > 90, `a long unbroken title wraps ${where}`);
      if (width === 730) {
        assert.ok(layout.wrap.scrollWidth > layout.wrap.clientWidth + 100, `the board scrolls sideways when its columns don't fit ${where}`);
        await evaluate(`document.querySelector('.oh-board-wrap').scrollLeft = 1e6`);
        assert.ok(await evaluate(`document.querySelector('.oh-board-wrap').scrollLeft`) > 100, `scrolling sideways reaches the last column ${where}`);
      }
      // The right end of a card's bottom row belongs to that card, not to a card from the next column painted over it.
      const hit = await evaluate(`(() => { const col = [...document.querySelectorAll('.oh-board > .col')].find(c => c.getAttribute('aria-label') === ${JSON.stringify(board.narrow)});
        col.scrollIntoView({ inline: 'nearest' }); const part = col.querySelector('.oh-card ${board.usage}'); const b = part.getBoundingClientRect();
        const el = document.elementFromPoint(b.right - 2, b.top + b.height / 2); return el?.closest('.col')?.getAttribute('aria-label') || ''; })()`);
      assert.equal(hit, board.narrow, `the end of a ${board.narrow} card's bottom row is visible, not covered, ${where}`);
      await evaluate(`document.querySelector('.oh-board-wrap').scrollLeft = 0`);
      // A 160-character title stops at 3 lines and a 1,000-character block line at 2, with its icon at the top.
      const clamp = await evaluate(CLAMP(board.long));
      assert.ok(clamp.title > 2.5 && clamp.title <= 3.05, `a 160-character title takes 3 lines, not ${clamp.title.toFixed(2)}, ${where}`);
      assert.ok(clamp.flag > 1.5 && clamp.flag <= 2.05, `a 1,000-character block line takes 2 lines, not ${clamp.flag.toFixed(2)}, ${where}`);
      assert.ok(Math.abs(clamp.iconDrop) < 4, `the block line's icon stays at its first line ${where}`);
      assert.equal(clamp.flagTitle, longReason, `the block line's tooltip holds the whole reason ${where}`);
      assert.equal(clamp.label.endsWith(longTitle), true, `the card's name still holds the whole title ${where}`);
      if (board.columns === 6) {
        // Every card names its ticket's project beside the key; a long name stops inside the card.
        const projects = await evaluate(`[...document.querySelectorAll('.oh-board .oh-card')].map(c => { const chip = c.querySelector('[data-testid=ticket-project]'); const b = chip?.getBoundingClientRect(); const card = c.getBoundingClientRect();
          return chip ? { text: chip.textContent, inside: b.right <= card.right + 0.5 && b.width > 20 } : null; })`);
        assert.ok(projects.every(item => item && item.inside && ["Raticode project", "second-brain-with-a-long-project-name project"].includes(item.text)), `every card shows its project ${where}: ${JSON.stringify(projects.find(item => !item?.inside))}`);
        assert.ok(clamp.description.includes("Raticode project"), `a screen reader hears the card's project ${where}`);
        assert.ok(clamp.description.includes(longReason), `a screen reader still hears the whole block reason ${where}`);
        const skip = await evaluate(CLAMP("REM-4"));
        assert.ok(skip.scope > 1.5 && skip.scope <= 2.05, `a long 'Rem left this out' line takes 2 lines, not ${skip.scope.toFixed(2)}, ${where}`);
        assert.ok(skip.description.includes(`Rem left this out: ${skipReason}`), `a screen reader still hears the whole skip reason ${where}`);
        const wait = await evaluate(CLAMP("REM-5"));
        assert.ok(wait.wait > 1.5 && wait.wait <= 2.05, `a long wait notice takes 2 lines, not ${wait.wait.toFixed(2)}, ${where}`);
        assert.ok(wait.description.includes(longNote), `a screen reader still hears the whole wait notice ${where}`);
      }
    }
    if (board.columns === 6) {
      // The open ticket keeps every word of the reason the card cuts short.
      await evaluate(`[...document.querySelectorAll('.oh-board .oh-card')].find(c => c.querySelector('.oh-key').textContent === 'REM-7').click()`);
      await wait(`!!document.querySelector('.kb-sheet[aria-label="Ticket REM-7"]')`);
      const blocked = await evaluate(`(() => { const section = [...document.querySelectorAll('.kb-sheet .kb-section')].find(s => s.querySelector('h3')?.textContent === 'Blocked');
        const p = section?.querySelector('p'); return p ? { text: p.textContent, clipped: p.scrollHeight > p.clientHeight + 1, lines: p.getBoundingClientRect().height / parseFloat(getComputedStyle(p).lineHeight) } : null; })()`);
      assert.ok(blocked, "the open ticket has a Blocked section");
      assert.equal(blocked.text, longReason, "the open ticket's Blocked section holds the whole 1,000-character reason");
      assert.ok(!blocked.clipped && blocked.lines > 3, `the open ticket shows the whole reason, not ${blocked.lines.toFixed(2)} clipped lines`);
    }
  }
  console.log("Board layout: on the Global board, cards stay in their columns, long text wraps, titles stop at 3 lines and block, skip and wait lines at 2, and the board scrolls sideways at 730, 1280 and 1920 px.");
}

main().then(() => { clearTimeout(timer); return vite?.close(); }).then(() => { fs.rmSync(profile, { recursive: true, force: true }); app.exit(0); }).catch(async (error) => {
  console.error(error);
  await vite?.close().catch(() => {});
  fs.rmSync(profile, { recursive: true, force: true });
  app.exit(1);
});
