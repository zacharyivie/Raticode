/* global document, requestAnimationFrame, window */
// How the project sidebar holds up when a project has thousands of Git changes: arrow keys
// in the file tree, opening a folder, the Changes tab, staging a file, and the window's work
// while nothing happens. It loads a production build (PERF_DIST, default dist) with a fake
// bridge, sends real key and mouse input, and times each one to the next paint.
//   PERF_CHANGES=11687 PERF_RESULT=out.json node_modules/.bin/electron --no-sandbox benchmarks/git-changes.cjs
require("../electron/tests/background-display.cjs").runInBackgroundDisplay();
const fs = require("node:fs");
const http = require("node:http");
const os = require("node:os");
const path = require("node:path");
const { app, BrowserWindow } = require("electron");

const root = path.resolve(process.env.PERF_DIST || path.join(__dirname, "../dist"));
const changes = Number(process.env.PERF_CHANGES ?? 11687);
const KEYS = 20;
const IDLE_SECONDS = Number(process.env.PERF_IDLE_SECONDS || 5);
// A slow build stops repeating a step after this long, so a run ends within about a minute.
const STEP_BUDGET_MS = 8000;
const TYPES = { ".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml", ".wasm": "application/wasm" };
app.setPath("userData", fs.mkdtempSync(path.join(os.tmpdir(), "raticode-git-changes-")));
app.disableHardwareAcceleration();
for (const name of ["disable-gpu", "no-sandbox", "disable-setuid-sandbox", "disable-dev-shm-usage"]) app.commandLine.appendSwitch(name);
const timeout = setTimeout(() => { console.error("Git changes benchmark timed out."); app.exit(1); }, 110000);
const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

const workflow = {
  agents: {}, edges: [], nodes: [], parameters: {}, tags: ["ready"], status: "Ready", readOnly: true, sourceFormat: "rattish",
  id: "notes", name: "Notes", projectName: "notes", projectRoot: "/workspace/notes",
  workflowRoot: "/workspace/notes/.raticode/notes", sourcePath: "/workspace/notes/.raticode/notes/workflow.rattish",
};
const source = "Rattish: 1\n\nWorkflow:\n  name: Notes\n\nNode collect:\n  type: bash-command\n  command: echo ready\n";
const rattishDocument = {
  workflowId: "notes", workflow: { name: "Notes" }, projectRoot: workflow.projectRoot, sourcePath: workflow.sourcePath, source, dirty: false, runnable: true,
  savedRevision: "sha256:source", sourceRevision: "sha256:source", metadataRevision: "sha256:metadata", diagnostics: [], invalidRegions: [], preflight: { diagnostics: [], ready: true },
  compilation: { fingerprint: "sha256:test", irVersion: 1, lastValidFingerprint: "sha256:test", state: "valid" },
  graph: { edges: [], nodes: [{ id: "collect", label: "Collect", type: "bash-command", status: "valid", configuration: { command: "echo ready" }, diagnostics: [], execution: { allow_fail: false, max_concurrency: 1, retry_count: 0, retry_delay_ms: 0, timeout_ms: null } }] },
  metadata: { metadataVersion: 1, canvas: { nodes: {}, pan: { x: 0, y: 0 }, zoom: 1 }, editor: { foldedDeclarations: [] } },
};
const provider = { id: "codex", displayName: "Codex", available: true, discoveryStatus: "ready", defaultModel: "sample", models: [{ id: "sample", displayName: "Sample model", defaultEffort: "medium", efforts: [{ id: "medium", displayName: "Medium" }] }] };
function api(pathname) {
  if (/\/document(\/analyze)?$/.test(pathname)) return { document: rattishDocument };
  if (pathname === "/api/provider/capabilities") return { providers: [provider] };
  if (pathname === "/api/workflows") return { dataDir: "/workspace", promptAgentIds: [], workflows: [workflow] };
  if (pathname.endsWith("/logs")) return { runs: [] };
  if (pathname.endsWith("/approvals")) return { approvals: [] };
  if (pathname === "/api/doctor") return { errors: [], warnings: [] };
  return {};
}
const server = http.createServer((request, response) => {
  const { pathname } = new URL(request.url, "http://127.0.0.1");
  if (pathname.startsWith("/api/")) { response.setHeader("Content-Type", "application/json"); response.end(JSON.stringify(api(pathname))); return; }
  const file = path.join(root, pathname === "/" ? "index.html" : decodeURIComponent(pathname));
  fs.readFile(file, (error, data) => {
    if (error) { response.writeHead(404).end(); return; }
    response.setHeader("Content-Type", TYPES[path.extname(file)] || "application/octet-stream");
    response.end(data);
  });
});

const summary = (values) => {
  const sorted = [...values].sort((a, b) => a - b);
  const at = (share) => Math.round(sorted[Math.min(sorted.length - 1, Math.ceil(sorted.length * share) - 1)] * 10) / 10;
  return { median: at(0.5), p95: at(0.95), samples: values.map((value) => Math.round(value * 10) / 10) };
};

app.whenReady().then(async () => {
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const win = new BrowserWindow({ width: 1440, height: 900, show: true, webPreferences: {
    contextIsolation: false, nodeIntegration: false, sandbox: false, preload: path.join(__dirname, "git-changes-preload.cjs"), additionalArguments: [`--perf-changes=${changes}`],
  } });
  const evaluate = (callback, argument) => win.webContents.executeJavaScript(`(${callback})(${JSON.stringify(argument) ?? ""})`);
  const until = async (callback, argument, what) => {
    for (let tries = 0; tries < 1200; tries += 1) { if (await evaluate(callback, argument)) return; await wait(25); }
    throw new Error(`Timed out waiting for ${what}.`);
  };
  // From the input event to after the frame that shows its result.
  const timed = async (type, send) => {
    await evaluate((name) => {
      window.__painted = new Promise((resolve) => document.addEventListener(name, (event) => {
        const from = event.timeStamp;
        requestAnimationFrame(() => { const channel = new MessageChannel(); channel.port1.onmessage = () => resolve(performance.now() - from); channel.port2.postMessage(0); });
      }, { capture: true, once: true }));
    }, type);
    send();
    return evaluate(() => window.__painted);
  };
  const press = (keyCode) => timed("keydown", () => { win.webContents.sendInputEvent({ type: "keyDown", keyCode }); win.webContents.sendInputEvent({ type: "keyUp", keyCode }); });
  const click = async (selector) => {
    const at = await evaluate((target) => { const box = document.querySelector(target).getBoundingClientRect(); return { x: Math.round(box.x + box.width / 2), y: Math.round(box.y + box.height / 2) }; }, selector);
    return timed("click", () => { for (const type of ["mouseDown", "mouseUp"]) win.webContents.sendInputEvent({ type, button: "left", clickCount: 1, ...at }); });
  };
  const metrics = async () => Object.fromEntries((await win.webContents.debugger.sendCommand("Performance.getMetrics")).metrics.map(({ name, value }) => [name, value]));
  // The window's CPU time, which other programs' load changes much less than its wall time.
  const cpuMs = () => {
    try { const fields = fs.readFileSync(`/proc/${win.webContents.getOSProcessId()}/stat`, "utf8").split(") ")[1].split(" "); return (Number(fields[11]) + Number(fields[12])) * 10; } catch { return NaN; }
  };
  const repeat = async (count, pause, act) => {
    const times = [];
    const before = cpuMs();
    for (const started = Date.now(); times.length < count && (!times.length || Date.now() - started < STEP_BUDGET_MS);) { times.push(await act()); await wait(pause); }
    return { ...summary(times), cpuMsEach: Math.round((cpuMs() - before) / times.length) };
  };
  const idle = async () => {
    await evaluate(() => { window.__long = []; window.__observer = new PerformanceObserver((list) => window.__long.push(...list.getEntries().map((entry) => entry.duration))); window.__observer.observe({ type: "longtask" }); });
    const before = await metrics();
    await wait(IDLE_SECONDS * 1000);
    const after = await metrics();
    const long = await evaluate(() => { window.__observer.disconnect(); return window.__long; });
    return { busyMsPerSecond: Math.round((after.TaskDuration - before.TaskDuration) * 10000 / IDLE_SECONDS) / 10, longTasks: long.length, longestMs: Math.round(Math.max(0, ...long)) };
  };
  const result = { changes, build: root };
  // Saved after every step, so a build too slow to finish still leaves what it measured.
  const step = (name) => { result.lastStep = name; if (process.env.PERF_RESULT) fs.writeFileSync(process.env.PERF_RESULT, JSON.stringify(result, null, 1)); };
  let failed = false;
  try {
    await win.loadURL(`http://127.0.0.1:${server.address().port}/`);
    win.focus(); win.webContents.focus();
    win.webContents.debugger.attach("1.3");
    await win.webContents.debugger.sendCommand("Performance.enable");
    await until(() => Boolean(document.querySelector("#sidebar-tab-files")), undefined, "the sidebar");
    await click("#sidebar-tab-files");
    await until((count) => document.querySelectorAll("[role=tree] [role=treeitem]").length > 30 && (count === 0 || Boolean(document.querySelector("[data-path$='/folder-00'] [aria-label*='source control changes']"))), changes, "the file tree and its Git marks");
    await wait(1500);
    step("tree shown");
    // The folders everyone sees first, before any is open.
    await evaluate(() => document.querySelector("[data-path$='/folder-01']").focus());
    result.closedFoldersArrowKeyMs = await repeat(10, 40, () => press("Down"));
    step("closed folders");
    // The tree stays mounted behind the other sidebar views.
    await click("#sidebar-tab-workflows");
    await wait(500);
    result.idleOnWorkflows = await idle();
    await click("#sidebar-tab-files");
    await wait(300);
    step("idle on workflows");
    result.openFolderMs = await click("[data-path$='/folder-00']");
    await until(() => document.querySelectorAll("[role=tree] [role=treeitem]").length > 330, undefined, "the open folder");
    step("folder open");
    await wait(300);
    result.treeRows = await evaluate(() => document.querySelectorAll("[role=tree] [role=treeitem]").length);
    result.marks = await evaluate(() => [...document.querySelectorAll("[role=tree] [role=treeitem]")].map((row) => `${row.dataset.path} ${row.querySelector("[aria-label]")?.getAttribute("aria-label") || ""}`).join("\n"));
    result.arrowKeyMs = await repeat(KEYS, 40, () => press("Down"));
    if (process.env.PERF_SCREENSHOTS) fs.writeFileSync(path.join(process.env.PERF_SCREENSHOTS, `files-${changes}.png`), (await win.webContents.capturePage()).toPNG());
    step("keys");
    result.idleOnFiles = await idle();
    step("idle");
    result.openSourceControlMs = await click("#sidebar-tab-source-control");
    await wait(500);
    result.openChangesMs = await click("#scm-tab-changes");
    await until((count) => count === 0 || document.querySelectorAll(".scm-file").length > 0, changes, "the changes");
    await wait(500);
    step("changes open");
    result.changeRows = await evaluate(() => document.querySelectorAll(".scm-file").length);
    result.pageElements = await evaluate(() => document.querySelectorAll("*").length);
    if (process.env.PERF_SCREENSHOTS) fs.writeFileSync(path.join(process.env.PERF_SCREENSHOTS, `changes-${changes}.png`), (await win.webContents.capturePage()).toPNG());
    result.idleOnChanges = await idle();
    step("idle on changes");
    if (changes) {
      // The far end of the list: the last row is there, and nothing moved to make room for it.
      result.scrollToEnd = await evaluate(async () => {
        const list = document.querySelector("#scm-content");
        const height = list.scrollHeight;
        const from = performance.now();
        list.scrollTop = height;
        const lastRow = () => { const box = list.getBoundingClientRect(); return [...list.querySelectorAll(".scm-file")].filter((row) => { const at = row.getBoundingClientRect(); return at.top < box.bottom && at.bottom > box.top; }).at(-1); };
        const wanted = Math.floor(list.clientHeight / 48) - 2;
        const drawn = () => [...list.querySelectorAll(".scm-file")].filter((row) => { const at = row.getBoundingClientRect(); const box = list.getBoundingClientRect(); return at.top < box.bottom && at.bottom > box.top; }).length;
        while (drawn() < wanted && performance.now() - from < 5000) await new Promise((resolve) => requestAnimationFrame(resolve));
        const result = { ms: Math.round(performance.now() - from), rowsInView: drawn(), lastRow: lastRow()?.querySelector("button").title, sameHeight: list.scrollHeight === height, rowsDrawn: list.querySelectorAll(".scm-file").length };
        return result;
      });
      if (process.env.PERF_SCREENSHOTS) { await wait(200); fs.writeFileSync(path.join(process.env.PERF_SCREENSHOTS, `changes-end-${changes}.png`), (await win.webContents.capturePage()).toPNG()); }
      await evaluate(() => { document.querySelector("#scm-content").scrollTop = 0; });
      await wait(300);
      step("scrolled");
      result.stageFileMs = await repeat(5, 700, () => click("details[aria-label=Unstaged] [aria-label^='Stage ']:not([aria-label='Stage all changes'])"));
      result.stagedTitle = await evaluate(() => document.querySelector("details[aria-label=Staged] summary").textContent);
    }
    step("staged");
    result.leaveChangesMs = await click("#sidebar-tab-files");
    result.heapMb = Math.round((await metrics()).JSHeapUsedSize / 1e5) / 10;
    step("done");
    console.log(JSON.stringify({ ...result, marks: undefined }, null, 1));
  } catch (error) {
    console.error(error);
    failed = true;
  } finally {
    clearTimeout(timeout);
    server.close();
    win.destroy();
    app.exit(failed ? 1 : 0);
  }
});
