/* global requestAnimationFrame, PerformanceObserver, performance, DataTransfer, File, HTMLInputElement, indexedDB, IDBDatabase, localStorage, Storage, Response, ReadableStream, HTMLTextAreaElement, Event, TextEncoder, __dirname, clearTimeout, console, document, getComputedStyle, KeyboardEvent, MouseEvent, process, self, setTimeout, window */

require("../electron/tests/background-display.cjs").runInBackgroundDisplay();
const assert = require("node:assert/strict");
const fs = require("node:fs");
const http = require("node:http");
const path = require("node:path");
const { URL, pathToFileURL } = require("node:url");
const { app, BrowserWindow } = require("electron");

const frontendRoot = path.resolve(__dirname, "..");
const distRoot = process.env.GOFER_PERF_DIST_ROOT || path.join(frontendRoot, "dist");
const timeout = setTimeout(() => fail(new Error("Browser studio smoke test timed out.")), 30000);

let server;
let windowRef;
// GOFER_REM_PANE_PERF=1 serves a long, busy Rem history and times moving Rem's chat
// between the main area and the side pane. GOFER_REM_PANE_PERF_OUTPUT saves the result.
let remPerf = null;
// GOFER_LOAD_PERF=1 reproduces a busy desktop and measures the window's CPU
// (busy-load-perf.cjs). GOFER_LOAD_PERF_OUTPUT saves the result.
let busyLoad = null;
const rendererErrors = [];

app.disableHardwareAcceleration();
app.commandLine.appendSwitch("disable-gpu");
app.commandLine.appendSwitch("disable-dev-shm-usage");
app.commandLine.appendSwitch("no-sandbox");
app.commandLine.appendSwitch("disable-setuid-sandbox");

process.on("unhandledRejection", fail);
process.on("uncaughtException", fail);
app.whenReady().then(run).catch(fail);

function observeRendererErrors(browserWindow) {
  browserWindow.webContents.on("console-message", (details) => {
    if (details.level === "error") rendererErrors.push(details.message);
  });
}

async function run() {
  if (process.env.GOFER_REM_PANE_PERF === "1") remPerf = await remPerfFixture();
  if (process.env.GOFER_LOAD_PERF === "1") busyLoad = await require("./busy-load-perf.cjs").busyLoadFixture(frontendRoot);
  const baseUrl = await startServer();
  const additionalArguments = [];
  if (busyLoad && process.env.GOFER_LOAD_PERF_CROSS_ORIGIN === "1") {
    const api = await require("./busy-load-perf.cjs").startApiServer(busyLoad, (url, response, request) => {
      if (request.method === "GET") routeApi(url.pathname, response); else { response.writeHead(200, { "Content-Type": "application/json" }); response.end("{}"); }
    });
    busyLoad.apiServer = api.server;
    additionalArguments.push(`--gofer-api-base-url=${api.base}`, "--gofer-api-token=load-perf-token");
  }
  windowRef = new BrowserWindow({
    width: 1440,
    height: 900,
    // Map the window on Xvfb so Chromium paints Monaco and handles native input.
    show: true,
    webPreferences: {
      // An in-memory partition prevents earlier runs from restoring UI state.
      partition: "studio-browser-test",
      contextIsolation: false,
      nodeIntegration: false,
      preload: path.join(__dirname, "studio-preload-mock.cjs"),
      sandbox: false,
      additionalArguments,
    },
  });

  observeRendererErrors(windowRef);
  const startupAt = process.hrtime.bigint();
  await windowRef.loadURL(baseUrl);
  if (process.env.GOFER_STARTUP_PERF_OUTPUT) {
    windowRef.webContents.debugger.attach("1.3");
    await windowRef.webContents.debugger.sendCommand("Performance.enable");
  }
  windowRef.show();
  windowRef.focus();
  windowRef.webContents.focus();
  await waitFor(() => evaluate(() => Boolean(document.querySelector("[aria-label='Project sidebar views']"))));
  if (process.env.GOFER_EMPTY_WORKSPACE_ONLY === "1") {
    await require("./empty-workspace.browser.cjs")({ windowRef, evaluate, waitFor });
    clearTimeout(timeout);
    assert.deepEqual(rendererErrors, [], "Renderer must not log errors");
    console.log("Browser empty workspace responsiveness regressions passed.");
    await cleanup(0);
    return;
  }
  if (busyLoad) {
    clearTimeout(timeout);
    const result = await require("./busy-load-perf.cjs").measureBusyLoad({ app, windowRef, evaluate, waitFor, state: busyLoad });
    if (process.env.GOFER_LOAD_PERF_OUTPUT) fs.writeFileSync(process.env.GOFER_LOAD_PERF_OUTPUT, JSON.stringify(result, null, 2));
    console.log(JSON.stringify(result, null, 2));
    await cleanup(0);
    return;
  }
  if (remPerf) {
    clearTimeout(timeout);
    const result = await measureRemPaneSwitch();
    if (process.env.GOFER_REM_PANE_PERF_OUTPUT) fs.writeFileSync(process.env.GOFER_REM_PANE_PERF_OUTPUT, JSON.stringify(result, null, 2));
    console.log(JSON.stringify(result, null, 2));
    assert.deepEqual(rendererErrors, [], "Renderer must not log errors");
    await cleanup(0);
    return;
  }
  if (process.env.GOFER_STARTUP_PERF_OUTPUT) {
    const readyMs = Number(process.hrtime.bigint() - startupAt) / 1e6;
    await new Promise(resolve => setTimeout(resolve, 1000));
    const { metrics } = await windowRef.webContents.debugger.sendCommand("Performance.getMetrics");
    const values = Object.fromEntries(metrics.map(item => [item.name, item.value]));
    const result = { readyMs, postLoadScriptCpuMs: values.ScriptDuration * 1000,
      postLoadTaskCpuMs: values.TaskDuration * 1000, jsHeapBytes: values.JSHeapUsedSize,
      processes: app.getAppMetrics().map(item => ({ type: item.type, workingSetKiB: item.memory.workingSetSize })),
      images: await evaluate(() => [...document.querySelectorAll(".rem-avatar img")].map(img => ({ width: img.naturalWidth, height: img.naturalHeight }))),
    };
    fs.writeFileSync(process.env.GOFER_STARTUP_PERF_OUTPUT, JSON.stringify(result, null, 2));
    console.log(JSON.stringify(result, null, 2));
    clearTimeout(timeout);
    await cleanup(0);
    return;
  }
  if (process.env.GOFER_PALETTE_ONLY === "1") {
    await exerciseActivityRailKeys();
    await require("./command-palette.browser.cjs")({ windowRef, evaluate, waitFor, pressNativeKey, wait });
    clearTimeout(timeout);
    assert.deepEqual(rendererErrors, [], "Renderer must not log errors");
    console.log("Browser command palette regressions passed.");
    await cleanup(0);
    return;
  }
  if (process.env.GOFER_COMPACT_ONLY === "1") {
    await waitFor(() => evaluate(() => Boolean(document.querySelector("[data-assistant-home]"))));
    const steps = await require("./compact-window.browser.cjs")({ windowRef, evaluate, waitFor, wait, screenshots: process.env.RATICODE_TEST_COMPACT_SCREENSHOTS || "" });
    clearTimeout(timeout);
    assert.deepEqual(rendererErrors, [], "Renderer must not log errors");
    console.log(`Compact window: at 640×480, ${steps.join(", ")} each fit the window with the top bar reachable.`);
    await cleanup(0);
    return;
  }
  if (process.env.GOFER_TERMINAL_ONLY === "1") {
    await exerciseBottomPanelTerminal();
    clearTimeout(timeout);
    console.log("Browser terminal regression test passed.");
    await cleanup(0);
    return;
  }
  if (process.env.GOFER_MONACO_ONLY === "1") {
    await exerciseMonacoEditor();
    await exercisePackagedMonacoWorker(baseUrl);
    clearTimeout(timeout);
    console.log("Browser Monaco regression test passed.");
    await cleanup(0);
    return;
  }
  if (process.env.GOFER_CHAT_ONLY === "1") {
    await exerciseConversationEfficiency();
    await exerciseLazyThoughtHistory();
    await exerciseRemThreadAuthors();
    clearTimeout(timeout);
    assert.deepEqual(rendererErrors, [], "Renderer must not log errors");
    console.log("Browser conversation efficiency regressions passed.");
    await cleanup(0);
    return;
  }
  if (process.env.GOFER_STEERING_ONLY === "1") {
    await exerciseRemSteering();
    clearTimeout(timeout);
    assert.deepEqual(rendererErrors, [], "Renderer must not log errors");
    console.log("Browser Rem steering regressions passed.");
    await cleanup(0);
    return;
  }
  if (process.env.GOFER_REM_ONLY === "1") {
    await exerciseRemAvatar();
    await exerciseSidebarKeepsMainContent();
    await exerciseRemSidePane();
    clearTimeout(timeout);
    console.log("Browser Rem avatar regression test passed.");
    await cleanup(0);
    return;
  }
  await waitFor(() => evaluate(() => window.innerWidth >= 1000));
  await exerciseCreateDialog();
  await exerciseDesignRegressions();
  await exerciseMonacoEditor();
  await exercisePackagedMonacoWorker(baseUrl);
  await exerciseSourceControl();
  await exerciseConversationEfficiency();
  await exerciseLazyThoughtHistory();
  await exerciseRemThreadAuthors();
  await exerciseRemSteering();

  clearTimeout(timeout);
  assert.deepEqual(rendererErrors, [], "Renderer must not log errors");
  console.log("Browser studio accessibility smoke test passed.");
  await cleanup(0);
}

async function exerciseRemSteering() {
  await windowRef.reload();
  windowRef.focus();
  windowRef.webContents.focus();
  await waitFor(() => evaluate(() => Boolean(document.querySelector("[data-assistant-home]"))));
  await evaluate(() => {
    const original = window.fetch;
    window.__steeringRequests = [];
    window.__steeringKeys = [];
    document.addEventListener("keydown", event => window.__steeringKeys.push({ key: event.key, target: event.target.tagName, composing: event.isComposing }));
    window.__steeringReceipts = [];
    window.fetch = async (url, options = {}) => {
      const endpoint = String(url);
      const json = value => new Response(JSON.stringify(value), { headers: { "Content-Type": "application/json" } });
      if (endpoint.includes("/provider/capabilities")) return json({ providers: ["cursor", "copilot", "opencode", "antigravity", "grok"].map(id => ({ id, displayName: id, available: true, discoveryStatus: "ready", defaultModel: "cli-default", models: [{ id: "cli-default" }], supportsCustomModel: true, permissionModes: [{ id: "default", displayName: "CLI default" }], defaultPermissionMode: "default" })) });
      if (endpoint.includes("/chat/steering?")) return json({ receipts: window.__steeringReceipts });
      if (endpoint.endsWith("/chat/stream")) {
        window.__steeringTurn = JSON.parse(options.body);
        return new Response(new ReadableStream({ start(controller) {
          window.__steeringStream = controller;
          controller.enqueue(new TextEncoder().encode(JSON.stringify({ type: "turn", turnId: window.__steeringTurn.turnId, generation: 0 }) + "\n"));
        } }));
      }
      if (endpoint.endsWith("/chat/attachments")) {
        window.__steeringUpload = JSON.parse(options.body);
        return json({ attachments: [{ id: "evidence", name: "evidence.txt", size: 8, type: "text/plain", storageName: "stored-evidence.txt" }] });
      }
      if (endpoint.endsWith("/chat/steer")) {
        const request = JSON.parse(options.body);
        window.__steeringRequests.push(request);
        if (request.text === "Reject this draft") return new Response(JSON.stringify({ error: "Turn already completed" }), { status: 409 });
        const receipt = { ...request, status: "interrupting", provider: window.__steeringTurn.provider, model: window.__steeringTurn.model };
        window.__steeringReceipts.push(receipt);
        return json({ receipt });
      }
      if (endpoint.endsWith("/rem-resources")) {
        window.__remLibrary ??= { skillsDir: "/data/skills", skills: [], mcpServers: [] };
        if (options.method === "POST") {
          const body = JSON.parse(options.body);
          const library = window.__remLibrary;
          if (body.action === "add_skill") library.skills.push({ path: body.path, name: body.path.split("/").pop(), description: "", origin: "added", available: true, registered: true });
          if (body.action === "save_mcp") library.mcpServers.push({ args: [], command: "", url: "", ...body.server, addedBy: "app" });
        }
        return json(window.__remLibrary);
      }
      if (endpoint.endsWith("/chat/stop")) {
        window.__steeringStop = JSON.parse(options.body);
        window.__steeringStream.enqueue(new TextEncoder().encode(JSON.stringify({ type: "stopped", turnId: window.__steeringTurn.turnId }) + "\n"));
        window.__steeringStream.close();
        return json({ stopped: true });
      }
      return original(url, options);
    };
    document.querySelector("button[title='New thread']")?.click();
  });
  await waitFor(() => evaluate(() => Boolean(document.querySelector("[data-chat-composer] textarea"))));
  await evaluate(() => document.querySelector('button[aria-label$="tools, skills & MCP"]').click());
  await waitFor(() => evaluate(() => Boolean(document.querySelector('[role="switch"][aria-label="Search the web"]'))));
  await evaluate(() => {
    const web = document.querySelector('[role="switch"][aria-label="Search the web"]');
    if (web.checked) web.click();
  });
  await evaluate(() => document.querySelector('button[aria-label$="tools, skills & MCP"]').click());
  assert.equal(await evaluate(() => Boolean(document.querySelector(".rem-tools-popover"))), false);
  // Use the current provider if this pane was already mounted. Catalog selection is
  // exercised separately by React tests; this rendered flow exercises steering.
  await evaluate(() => {
    const textarea = document.querySelector("[data-chat-composer] textarea");
    textarea.focus();
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value").set.call(textarea, "Build the feature");
    textarea.dispatchEvent(new Event("input", { bubbles: true }));
  });
  await waitFor(() => evaluate(() => !document.querySelector("button[title='Send message']").disabled), 25, "Rem draft ready to send");
  await evaluate(() => document.querySelector("button[title='Send message']").click());
  await waitFor(() => evaluate(() => Boolean(document.querySelector("button[aria-label='Steer Rem']"))));
  await waitFor(() => evaluate(() => Boolean(window.__steeringTurn)));
  assert.equal(await evaluate(() => document.querySelector("[data-chat-composer] textarea").disabled), false);
  assert.equal(await evaluate(() => [...document.querySelectorAll("[data-chat-pane] [data-picker-trigger]")].every(button => button.disabled)), true);
  assert.equal(await evaluate(() => window.__steeringTurn.workflow.remResources.web), false);
  await evaluate(() => document.querySelector('button[aria-label$="tools, skills & MCP"]').click());
  await waitFor(() => evaluate(() => document.body.textContent.includes("Changes apply when you send your next instruction")));
  await evaluate(() => document.querySelector('[role="switch"][aria-label="Search the web"]').click());
  await evaluate(() => document.querySelector('button[aria-label="Add skill"]').click());
  const typeResource = (label, value) => evaluate(async ({ label, value }) => {
    const input = document.querySelector(`[aria-label="${label}"]`);
    input.focus();
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set.call(input, value);
    input.dispatchEvent(new Event("input", { bubbles: true }));
    await new Promise(requestAnimationFrame);
  }, { label, value });
  await typeResource("Skill folder", "/temporary");
  await typeResource("Skill folder", "");
  assert.equal(await evaluate(() => document.querySelector('[aria-label="Skill folder"]').value), "");
  await typeResource("Skill folder", "/skills/research");
  await evaluate(() => document.querySelector('[aria-label="Skill folder"]').form.requestSubmit());
  await waitFor(() => evaluate(() => document.querySelector('[role="switch"][aria-label="research"]')?.checked === true), 25, "added skill is on");
  await evaluate(() => document.querySelector('button[aria-label="Add MCP server"]').click());
  await typeResource("Server name", "docs");
  await typeResource("Server URL", "https://example.com/mcp");
  await evaluate(() => document.querySelector('[aria-label="Server URL"]').form.requestSubmit());
  await waitFor(() => evaluate(() => document.querySelector('[role="switch"][aria-label="docs"]')?.checked === true), 25, "added server is on");
  const typeDraft = text => evaluate(text => {
    const textarea = document.querySelector("[data-chat-composer] textarea");
    textarea.focus();
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value").set.call(textarea, text);
    textarea.dispatchEvent(new Event("input", { bubbles: true }));
    textarea.blur();
  }, text);
  await typeDraft("temporary"); await typeDraft(""); await typeDraft("Reject this draft");
  await waitFor(() => evaluate(() => !document.querySelector("button[aria-label='Steer Rem']").disabled), 25, "steering draft ready");
  await evaluate(() => document.querySelector("button[aria-label='Steer Rem']").click());
  await waitFor(() => evaluate(() => document.querySelector("[data-chat-pane]").textContent.includes("Turn already completed")));
  assert.equal(await evaluate(() => document.querySelector("[data-chat-composer] textarea").value), "Reject this draft");
  await typeDraft("Preserve the API");
  await waitFor(() => evaluate(() => !document.querySelector("button[aria-label='Steer Rem']").disabled));
  await evaluate(() => {
    const textarea = document.querySelector("[data-chat-composer] textarea");
    textarea.focus();
    textarea.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
  });
  await waitFor(() => evaluate(() => window.__steeringRequests.some(request => request.text === "Preserve the API")));
  const resources = await evaluate(() => window.__steeringRequests.at(-1).resources);
  assert.equal(resources.web, true);
  assert.deepEqual(resources.skills, [{ path: "/skills/research", enabled: true }]);
  assert.equal(resources.mcpServers[0].name, "docs");
  assert.equal(resources.mcpServers[0].url, "https://example.com/mcp");
  assert.equal(resources.mcpServers[0].library, true);
  assert.equal(await evaluate(() => document.querySelector("[data-chat-composer] textarea").value), "");
  assert.equal(await evaluate(() => document.querySelector("button[aria-label='Attach files']").disabled), false);
  await evaluate(() => {
    const files = new DataTransfer();
    files.items.add(new File(["evidence"], "evidence.txt", { type: "text/plain" }));
    const input = document.querySelector("[data-chat-composer] input[type='file']");
    input.files = files.files;
    input.dispatchEvent(new Event("change", { bubbles: true }));
  });
  await waitFor(() => evaluate(() => !document.querySelector("button[aria-label='Steer Rem']").disabled));
  await evaluate(() => document.querySelector("button[aria-label='Steer Rem']").click());
  await waitFor(() => evaluate(() => window.__steeringRequests.some(request => request.attachments?.length)));
  assert.equal(await evaluate(() => window.__steeringRequests.at(-1).text), "");
  assert.equal(await evaluate(() => window.__steeringRequests.at(-1).attachments[0].name), "evidence.txt");
  assert.equal(await evaluate(() => window.__steeringUpload.threadId === window.__steeringTurn.conversationId), true);
  await typeDraft("Keep this unsent draft");
  fs.writeFileSync("/tmp/raticode-rem-steering.png", (await windowRef.webContents.capturePage()).toPNG());
  await evaluate(() => document.querySelector("button[title='Stop Rem']").click());
  await waitFor(() => evaluate(() => document.querySelector("[data-chat-pane]").textContent.includes("Rem stopped.")));
  assert.equal(await evaluate(() => window.__steeringStop.turnId === window.__steeringTurn.turnId), true);
  assert.equal(await evaluate(() => document.querySelector("[data-chat-composer] textarea").value), "Keep this unsent draft");
}

async function exerciseConversationEfficiency() {
  await evaluate(() => {
    // The thread home lists the seven most recently read threads; older ones are archived.
    const threads = Array.from({ length: 7 }, (_, i) => ({ id: `efficiency-${i}`, title: `Efficiency thread ${i}`, updatedAt: new Date().toISOString(), projectRoot: "/workspace", provider: "codex", model: "gpt-5.6-sol" }));
    localStorage.setItem("gofer-flow-chat-threads", JSON.stringify(threads.map(({ id, updatedAt }) => ({ id, updatedAt }))));
    for (const thread of threads) {
      localStorage.setItem(`gofer-flow-chat-thread-meta:${thread.id}`, JSON.stringify(thread));
      localStorage.setItem(`gofer-flow-chat-thread:${thread.id}`, JSON.stringify([{ id: `${thread.id}-initial`, role: "assistant", body: `History for ${thread.title}` }]));
    }
  });
  await windowRef.reload();
  await waitFor(() => evaluate(() => Boolean(document.querySelector("[data-assistant-home]"))));
  await evaluate(() => {
    window.__conversationReads = {};
    window.__conversationWrites = {};
    const read = Storage.prototype.getItem;
    window.__historyTransactions = 0;
    const transaction = IDBDatabase.prototype.transaction;
    IDBDatabase.prototype.transaction = function (stores, mode, ...args) {
      const tx = transaction.call(this, stores, mode, ...args);
      if (mode === "readwrite" && Array.from(stores).includes("messages")) tx.addEventListener("complete", () => { window.__historyTransactions += 1; });
      return tx;
    };
    const write = Storage.prototype.setItem;
    Storage.prototype.getItem = function (key) {
      if (key.startsWith("gofer-flow-chat-thread:")) window.__conversationReads[key] = (window.__conversationReads[key] || 0) + 1;
      return read.call(this, key);
    };
    Storage.prototype.setItem = function (key, value) {
      if (key.startsWith("gofer-flow-chat-thread:")) window.__conversationWrites[key] = (window.__conversationWrites[key] || 0) + 1;
      return write.call(this, key, value);
    };
    const fetch = window.fetch;
    window.fetch = (...args) => String(args[0]).includes("/chat/stream")
      ? Promise.resolve(new Response(new ReadableStream({ start(controller) { window.__conversationStream = controller; } })))
      : fetch(...args);
  });
  async function open(index) {
    await evaluate((index) => [...document.querySelectorAll("[data-assistant-home] button")].find((button) => button.textContent.includes(`Efficiency thread ${index}`)).click(), index);
    await waitFor(() => evaluate((index) => document.querySelector("[data-chat-pane]").textContent.includes(`History for Efficiency thread ${index}`), index));
  }
  async function back() {
    await evaluate(() => document.querySelector("button[title='Back to active threads']").click());
    await waitFor(() => evaluate(() => Boolean(document.querySelector("[data-assistant-home]"))));
  }
  for (let i = 0; i < 7; i++) { await open(i); await back(); }
  assert.equal(await evaluate(() => window.__conversationReads["gofer-flow-chat-thread:efficiency-0"]), 1, "Initial visit parses history once");
  await open(0);
  assert.equal(await evaluate(() => window.__conversationReads["gofer-flow-chat-thread:efficiency-0"]), 1, "Revisiting migrated history reads IndexedDB, not legacy localStorage");
  await evaluate(() => {
    const textarea = document.querySelector("[data-chat-composer] textarea");
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value").set.call(textarea, "Test batched thought stream");
    textarea.dispatchEvent(new Event("input", { bubbles: true }));
  });
  await waitFor(() => evaluate(() => !document.querySelector("button[title='Send message']").disabled));
  await evaluate(() => document.querySelector("button[title='Send message']").click());
  await waitFor(() => evaluate(() => Boolean(window.__conversationStream)));
  await evaluate(() => {
    window.__historyTransactions = 0;
    window.__conversationStream.enqueue(new TextEncoder().encode(JSON.stringify({ type: "compaction", messages: [{ id: "memory", role: "system", kind: "memory", body: "Saved model summary" }] }) + "\n"));
  });
  await waitFor(() => evaluate(() => window.__historyTransactions === 2));
  assert.equal(await evaluate(() => document.querySelector("[data-chat-pane]").textContent.includes("History for Efficiency thread 0")), true, "Compaction retains visible history");
  await evaluate(() => {
    window.__conversationWrites = {};
    window.__historyTransactions = 0;
    window.__conversationStream.enqueue(new TextEncoder().encode(Array.from({ length: 100 }, (_, i) => JSON.stringify({ type: "thought", text: `Thought ${i}` })).join("\n") + "\n"));
  });
  await waitFor(() => evaluate(() => window.__historyTransactions === 1));
  await back();
  await open(1);
  await evaluate(() => {
    window.__conversationStream.enqueue(new TextEncoder().encode(JSON.stringify({ type: "final", message: { body: "Background response complete" } }) + "\n"));
    window.__conversationStream.close();
  });
  await waitFor(() => evaluate(() => window.__historyTransactions === 2));
  await back();
  assert.equal(await evaluate(() => [...document.querySelectorAll("[data-assistant-home] button")].find((button) => button.textContent.includes("Efficiency thread 0")).textContent.includes("Completed")), true);
  await evaluate(() => [...document.querySelectorAll("[data-assistant-home] button")].find(button => button.textContent.includes("Efficiency thread 0")).click());
  await waitFor(() => evaluate(() => document.querySelector("[data-chat-pane]").textContent.includes("Background response complete")));
  const history = await evaluate(async () => {
    const database = await new Promise((resolve, reject) => { const request = indexedDB.open("gofer-flow-conversations"); request.onsuccess = () => resolve(request.result); request.onerror = () => reject(request.error); });
    return new Promise(resolve => { const request = database.transaction("messages").objectStore("messages").getAll(); request.onsuccess = () => { database.close(); resolve(request.result.filter(row => row.threadId === "efficiency-0").sort((a, b) => a.sequence - b.sequence).map(row => row.message)); }; });
  });
  assert.equal(history.filter((message) => message.kind === "thought").length, 100);
  assert.equal(history.at(-1).body, "Background response complete");
  // Pages count conversation messages, so 100 thoughts don't push the first message out.
  assert.equal(await evaluate(() => document.querySelector("[data-chat-pane]").textContent.includes("History for Efficiency thread 0")), true, "Thoughts do not count toward a history page");
  await evaluate(() => document.querySelector("button[aria-label='Search threads']").click());
  await waitFor(() => evaluate(() => document.activeElement?.getAttribute("aria-label") === "Search all thread history"));
  await evaluate(() => {
    const input = document.querySelector("input[aria-label='Search all thread history']");
    Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set.call(input, "History for Efficiency thread 0");
    input.dispatchEvent(new Event("input", { bubbles: true }));
  });
  await waitFor(() => evaluate(() => document.querySelector("[aria-label='Thread search results']")?.textContent.includes("Efficiency thread 0")));
  await wait(220);
  const searchInputStyle = await evaluate(() => {
    const input = document.querySelector("input[aria-label='Search all thread history']");
    const style = getComputedStyle(input);
    return { outline: style.outlineStyle, color: style.outlineColor, width: style.outlineWidth };
  });
  // Tailwind's outline-none is a transparent solid outline when focus-visible is absent.
  const invisibleOutline = searchInputStyle.outline === "none" || searchInputStyle.width === "0px"
    || searchInputStyle.color === "transparent" || /^rgba\(.*,[ ]*0(?:\.0+)?\)$/.test(searchInputStyle.color);
  assert.equal(invisibleOutline, true, `Search input must not draw an extra outline: ${JSON.stringify(searchInputStyle)}`);
  fs.writeFileSync("/tmp/rem-thread-search.png", (await windowRef.webContents.capturePage()).toPNG());
  await evaluate(() => document.querySelector("input[aria-label='Search all thread history']").dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true })));
  assert.equal(await evaluate(() => document.activeElement?.getAttribute("aria-label")), "Search threads");
  // Scroll restoration keeps a visible message at the same viewport position.
  const anchor = await evaluate(() => {
    const scroll = document.querySelector("[data-chat-scroll]");
    scroll.scrollTop = 0;
    const message = scroll.querySelector("[data-history-anchor]");
    const anchor = { id: message?.dataset.historyAnchor, top: message?.getBoundingClientRect().top };
    scroll.dispatchEvent(new Event("scroll", { bubbles: true }));
    return anchor;
  });
  await waitFor(() => evaluate(() => !document.querySelector(".rem-history-loader [role='status']")));
  if (anchor.id) assert.ok(Math.abs(await evaluate(id => document.querySelector('[data-history-anchor="' + id + '"]').getBoundingClientRect().top, anchor.id) - anchor.top) < 3, "Prepending preserves the visible message position");
  for (let i = 0; i < 4; i++) {
    const button = await evaluate(() => [...document.querySelectorAll(".rem-history-loader button")].some(button => button.textContent.includes("Load earlier")));
    if (!button) break;
    await evaluate(() => document.querySelector(".rem-history-loader button").click());
    await waitFor(() => evaluate(() => !document.querySelector(".rem-history-loader [role='status']")));
  }
  assert.equal(await evaluate(() => document.querySelector("[data-chat-pane]").textContent.includes("History for Efficiency thread 0")), true);
  fs.writeFileSync("/tmp/rem-thread-history.png", (await windowRef.webContents.capturePage()).toPNG());
  console.log("Conversation fixture: 8 thread visits; one load per first visit; 100 thoughts in one chunk -> one history write; background completion and unread preserved.");
  await exerciseThreadSearchNavigation();
}

// A reopened thread shows its last 15 messages. Earlier turns' thoughts are
// collapsed placeholders that read storage only when expanded.
async function exerciseLazyThoughtHistory() {
  await evaluate(() => {
    const thread = { id: "lazy-thoughts", title: "Lazy thoughts", updatedAt: new Date().toISOString(), projectRoot: "/workspace", provider: "codex", model: "gpt-5.6-sol" };
    const index = JSON.parse(localStorage.getItem("gofer-flow-chat-threads") || "[]");
    localStorage.setItem("gofer-flow-chat-threads", JSON.stringify([{ id: thread.id, updatedAt: thread.updatedAt }, ...index]));
    localStorage.setItem(`gofer-flow-chat-thread-meta:${thread.id}`, JSON.stringify(thread));
    localStorage.setItem(`gofer-flow-chat-thread:${thread.id}`, JSON.stringify(Array.from({ length: 20 }, (_, turn) => [
      { id: `lazy-u${turn}`, role: "user", body: `Question ${turn}` },
      ...Array.from({ length: 5 }, (_, index) => ({ id: `lazy-t${turn}-${index}`, role: "assistant", kind: "thought", groupId: `lazy-turn-${turn}`, body: `Turn ${turn} thought ${index}` })),
      { id: `lazy-a${turn}`, role: "assistant", body: `Answer ${turn}` },
    ]).flat()));
  });
  await windowRef.reload();
  await waitFor(() => evaluate(() => Boolean(document.querySelector("[data-assistant-home]"))));
  await evaluate(() => [...document.querySelectorAll("[data-assistant-home] button")].find(button => button.textContent.includes("Lazy thoughts")).click());
  await waitFor(() => evaluate(() => Boolean(document.querySelector('[data-message-id="lazy-a19"]')) && !document.querySelector(".rem-history-loader [role='status']")));
  const shown = () => evaluate(() => {
    const pane = document.querySelector("[data-chat-pane]");
    return {
      messages: pane.querySelectorAll('[data-message-id^="lazy-u"], [data-message-id^="lazy-a"]').length,
      placeholders: [...pane.querySelectorAll("button[aria-expanded]")].filter(button => button.textContent.includes("Show thoughts")).length,
      thoughtText: pane.textContent.includes(" thought "),
    };
  });
  assert.deepEqual(await shown(), { messages: 15, placeholders: 8, thoughtText: false }, "Last 15 messages with collapsed, unloaded thoughts");
  assert.equal(await evaluate(() => Boolean(document.querySelector('[data-message-id="lazy-u12"]'))), false);
  await evaluate(() => [...document.querySelectorAll("[data-chat-pane] button[aria-expanded='false']")].filter(button => button.textContent.includes("Show thoughts")).at(-1).click());
  await waitFor(() => evaluate(() => document.querySelector("[data-chat-pane]").textContent.includes("Turn 19 thought 4")));
  assert.equal(await evaluate(() => document.querySelector("[data-chat-pane]").textContent.includes("Turn 18 thought")), false, "Expanding loads only that turn's thoughts");
  await evaluate(() => document.querySelector(".rem-history-loader button").click());
  await waitFor(() => evaluate(() => Boolean(document.querySelector('[data-message-id="lazy-u12"]')) && !document.querySelector(".rem-history-loader [role='status']")));
  const earlier = await shown();
  assert.equal(earlier.messages, 30, "Load earlier adds 15 messages");
  assert.equal(earlier.placeholders, 14, "Earlier thoughts stay collapsed");
  fs.writeFileSync("/tmp/rem-lazy-thoughts.png", (await windowRef.webContents.capturePage()).toPNG());
}

// A Rem task thread labels who wrote each instruction: Rem's prompts and the
// user's own messages both reach the worker as user messages but must not look alike.
const remAuthorsThread = {
  metadata: { id: "rem-authors", title: "Rem authors", managedRunId: "run-authors", managedRole: "execute", scopeMode: "global", projectRoot: "", provider: "codex", model: "cli-default", updatedAt: new Date().toISOString() },
  messages: [
    { id: "authors-goal", role: "user", sender: "rem", body: "Implement the feature and run its tests." },
    { id: "authors-done", role: "assistant", kind: "final", body: "Implemented it; the tests pass." },
    { id: "authors-mine", role: "user", sender: "user", body: "Also cover the empty case." },
    { id: "authors-again", role: "assistant", kind: "final", body: "Added the empty case." },
  ],
  running: false,
};

async function exerciseRemThreadAuthors() {
  await evaluate(thread => {
    const index = JSON.parse(localStorage.getItem("gofer-flow-chat-threads") || "[]");
    localStorage.setItem("gofer-flow-chat-threads", JSON.stringify([{ id: thread.metadata.id, updatedAt: thread.metadata.updatedAt }, ...index]));
    localStorage.setItem(`gofer-flow-chat-thread-meta:${thread.metadata.id}`, JSON.stringify(thread.metadata));
    localStorage.setItem(`gofer-flow-chat-thread:${thread.metadata.id}`, JSON.stringify(thread.messages));
  }, remAuthorsThread);
  await windowRef.reload();
  await waitFor(() => evaluate(() => Boolean(document.querySelector("[data-assistant-home]"))));
  await evaluate(() => [...document.querySelectorAll("[data-assistant-home] button")].find(button => button.textContent.includes("Rem authors")).click());
  await waitFor(() => evaluate(() => Boolean(document.querySelector('[data-message-id="authors-again"]'))), 50, "Rem task thread");
  const authors = await evaluate(() => [...document.querySelectorAll("[data-chat-pane] [data-author]")].map(node => ({
    id: node.getAttribute("data-message-id"),
    author: node.getAttribute("data-author"),
    label: node.textContent.trim(),
    background: getComputedStyle(node.firstElementChild).backgroundColor,
  })));
  assert.deepEqual(authors.map(({ id, author }) => [id, author]), [["authors-goal", "rem"], ["authors-mine", "user"]]);
  assert.match(authors[0].label, /^Written by Rem/);
  assert.match(authors[1].label, /^Written by You/);
  assert.notEqual(authors[0].background, authors[1].background, "Rem's prompt and the user's message look different");
  await evaluate(() => document.querySelector('[data-message-id="authors-goal"]').scrollIntoView({ block: "start" }));
  await wait(300);
  fs.writeFileSync("/tmp/rem-thread-authors.png", (await windowRef.webContents.capturePage()).toPNG());
}

async function exerciseThreadSearchNavigation() {
  await evaluate(() => {
    const thread = { id: "search-navigation", title: "Search navigation", updatedAt: new Date(Date.now() - 11 * 86400000).toISOString(), projectRoot: "/workspace", provider: "codex" };
    const other = { ...thread, id: "search-other", title: "Another thread" };
    localStorage.setItem("gofer-flow-chat-threads", JSON.stringify([thread, other].map(({ id, updatedAt }) => ({ id, updatedAt }))));
    localStorage.setItem(`gofer-flow-chat-thread-meta:${thread.id}`, JSON.stringify({ ...thread, archived: true }));
    localStorage.setItem(`gofer-flow-chat-thread-meta:${other.id}`, JSON.stringify(other));
    localStorage.setItem(`gofer-flow-chat-thread:${other.id}`, JSON.stringify([{ id: "other-0", role: "assistant", body: "Other thread marker" }]));
    const messages = Array.from({ length: 200 }, (_, i) => ({ id: `search-${i}`, role: "assistant", body: `Message ${i}\n\nMore context for this message.` }));
    messages[15].body = "Long message introduction.\n\n".repeat(50) + "Find the **archived needle** here.";
    messages[90] = { id: "search-90", role: "user", body: "Unicode ＮＥＥＤＬＥ and literal [a+b]." };
    messages[130] = { id: "search-130", role: "assistant", kind: "thought", groupId: "search-thoughts", body: "Hidden thought needle", trace: { id: "tool-match", kind: "tool", title: "Read", input: "Hidden thought needle" } };
    messages[145].body = "[Documentation](https://example.com/source-only-match)";
    localStorage.setItem(`gofer-flow-chat-thread:${thread.id}`, JSON.stringify(messages));
  });
  await windowRef.reload();
  await waitFor(() => evaluate(() => Boolean(document.querySelector("[data-assistant-home]"))));
  assert.equal(await evaluate(() => document.querySelector("[data-assistant-home]").textContent.includes("Search navigation")), false, "Archived thread stays out of the active list");
  assert.equal(await evaluate(() => document.querySelector("[data-assistant-home] [data-thread-group='archived'] button[aria-expanded]")?.getAttribute("aria-expanded")), "false");
  const search = async (query, failRead = false) => {
    await evaluate(() => document.querySelector("button[aria-label='Search threads']").click());
    await evaluate(value => {
      const input = document.querySelector("input[aria-label='Search all thread history']");
      Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set.call(input, value);
      input.dispatchEvent(new Event("input", { bubbles: true }));
    }, query);
    await waitFor(() => evaluate(() => Boolean(document.querySelector("[aria-label='Thread search results'] button"))));
    if (failRead) await evaluate(() => {
      const get = window.IDBObjectStore.prototype.get;
      window.IDBObjectStore.prototype.get = function (key) {
        if (this.name === "messages" && key[1] === "search-15") {
          window.IDBObjectStore.prototype.get = get;
          throw new Error("Matching history read failed for test");
        }
        return get.call(this, key);
      };
    });
    await evaluate(() => document.querySelector("[aria-label='Thread search results'] button").click());
    if (failRead) {
      await waitFor(() => evaluate(() => document.querySelector("[data-search-history] [role='alert']")?.textContent.includes("read failed")));
      assert.equal(await evaluate(() => Boolean(document.querySelector('[data-message-id="search-199"]'))), false, "A failed seek must not silently open the latest messages");
      await evaluate(() => [...document.querySelectorAll("[data-search-history] button")].find(button => button.textContent === "Retry").click());
    }
    await waitFor(() => evaluate(() => Boolean(window.CSS.highlights.get("rem-thread-match")?.size)));
    const bounds = await evaluate(() => {
      const range = [...window.CSS.highlights.get("rem-thread-match")][0];
      const rect = range.getBoundingClientRect();
      const scroll = document.querySelector("[data-chat-scroll]").getBoundingClientRect();
      return { text: range.toString(), visible: rect.top >= scroll.top && rect.bottom <= scroll.bottom, count: document.querySelectorAll("[data-search-history] [data-message-id]").length };
    });
    assert.equal(bounds.visible, true, `Search match must be in the viewport: ${query}`);
    assert.ok(bounds.count <= 40, "Opening a search result renders a bounded page");
    return bounds.text;
  };
  assert.equal(await search("archived needle"), "archived needle");
  assert.equal(await evaluate(() => Boolean(document.querySelector("[data-thread-search-match] strong"))), true, "Markdown formatting survives highlighting");
  fs.writeFileSync("/tmp/rem-search-match.png", (await windowRef.webContents.capturePage()).toPNG());
  // Search again while this thread is already open, then return to the same hit.
  assert.equal(await search("unicode needle"), "Unicode ＮＥＥＤＬＥ");
  assert.equal(await search("Hidden thought needle"), "Hidden thought needle");
  assert.equal(await evaluate(() => document.querySelector("[data-thread-search-match] button")?.getAttribute("aria-expanded")), "true");
  const thoughtTop = await evaluate(() => [...window.CSS.highlights.get("rem-thread-match")][0].getBoundingClientRect().top);
  await evaluate(() => [...document.querySelectorAll("[data-search-history] button")].find(button => button.textContent === "Load earlier messages").click());
  await waitFor(() => evaluate(() => Boolean(document.querySelector('[data-message-id="search-70"]'))));
  const thoughtTopAfter = await evaluate(() => [...window.CSS.highlights.get("rem-thread-match")][0].getBoundingClientRect().top);
  assert.ok(Math.abs(thoughtTopAfter - thoughtTop) < 3, `Earlier pages preserve the match position: ${thoughtTop} -> ${thoughtTopAfter}`);
  await evaluate(() => document.querySelector("[data-thread-search-match] button").click());
  await evaluate(() => document.querySelector("[data-thread-search-match] button").click());
  await waitFor(() => evaluate(() => Boolean(window.CSS.highlights.get("rem-thread-match")?.size)));
  assert.equal(await search("source-only-match"), "source-only-match");
  assert.equal(await search("Other thread marker"), "Other thread marker");
  assert.equal(await search("archived needle"), "archived needle");
  assert.equal(await search("archived needle", true), "archived needle");
  // A later page must adjoin the search page instead of skipping to recent history.
  await evaluate(() => [...document.querySelectorAll("[data-search-history] button")].find(button => button.textContent === "Load later messages").click());
  await waitFor(() => evaluate(() => Boolean(document.querySelector('[data-message-id="search-79"]'))));
  assert.equal(await evaluate(() => Boolean(document.querySelector('[data-message-id="search-199"]'))), false);
  await evaluate(() => [...document.querySelectorAll("[data-chat-pane] button")].find(button => button.textContent === "Latest messages").click());
  await waitFor(() => evaluate(() => !document.querySelector("[data-search-history]") && !window.CSS.highlights.has("rem-thread-match")));
  assert.equal(await evaluate(() => {
    const scroll = document.querySelector("[data-chat-scroll]");
    return scroll.scrollHeight - scroll.scrollTop - scroll.clientHeight < 3;
  }), true, "Latest messages returns to the bottom");
  // A response completing while the reader is at an old match must not scroll.
  await evaluate(() => {
    const fetch = window.fetch;
    window.fetch = (...args) => String(args[0]).includes("/chat/stream")
      ? Promise.resolve(new Response(new ReadableStream({ start(controller) { window.__searchStream = controller; } }))) : fetch(...args);
    const textarea = document.querySelector("[data-chat-composer] textarea");
    Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype, "value").set.call(textarea, "Continue this thread");
    textarea.dispatchEvent(new Event("input", { bubbles: true }));
  });
  await waitFor(() => evaluate(() => !document.querySelector("button[title='Send message']").disabled));
  await evaluate(() => document.querySelector("button[title='Send message']").click());
  await waitFor(() => evaluate(() => Boolean(window.__searchStream)));
  await search("archived needle");
  const matchTop = await evaluate(() => [...window.CSS.highlights.get("rem-thread-match")][0].getBoundingClientRect().top);
  await evaluate(() => {
    window.__searchStream.enqueue(new TextEncoder().encode(JSON.stringify({ type: "final", message: { body: "Reply while searching history" } }) + "\n"));
    window.__searchStream.close();
  });
  await waitFor(() => evaluate(() => Boolean(document.querySelector("button[title='Send message']"))));
  assert.ok(Math.abs(await evaluate(() => [...window.CSS.highlights.get("rem-thread-match")][0].getBoundingClientRect().top) - matchTop) < 3, "Live completion must preserve the match position");
  console.log("Search navigation: old and same-thread matches, bounded pages, Unicode, Markdown, expanded thoughts, source-only text and return to latest passed.");
}

// Switching plugins changes only the sidebar, so Rem's conversation stays open
// until a workflow is chosen.
// Settings > Layout can put Rem's chat in the side pane. Opening the Rem plugin
// then moves the chat to the main area and puts threads back in the side pane.
async function exerciseRemSidePane() {
  await evaluate(() => {
    const settings = JSON.parse(localStorage.getItem("raticode.settings.v1") || "{}");
    localStorage.setItem("raticode.settings.v1", JSON.stringify({ ...settings, layout: { ...settings.layout, assistantPaneContent: "rem" } }));
  });
  await windowRef.reload();
  // The editor is showing after the earlier steps, so Rem's chat starts in the side pane.
  await waitFor(() => evaluate(() => Boolean(document.querySelector("[data-rem-pane] .rem-home")?.offsetParent)), 25, "Rem in the side pane");
  assert.equal(await evaluate(() => Boolean(document.querySelector("[data-chat-pane]")?.offsetParent)), false, "Threads are hidden while Rem fills the side pane");
  assert.ok(await evaluate(() => document.querySelector("[data-rem-pane]").getBoundingClientRect().left > document.querySelector(".studio-panes > section").getBoundingClientRect().right - 2), "Rem's pane docks right of the editor");
  await wait(300);
  fs.writeFileSync("/tmp/raticode-rem-side-pane.png", (await windowRef.webContents.capturePage()).toPNG());
  await evaluate(() => document.querySelector(".studio-sidebar #sidebar-tab-rem").click());
  await waitFor(() => evaluate(() => !document.querySelector("[data-rem-pane]") && Boolean(document.querySelector(".studio-panes > section .rem-home"))), 25, "Rem moves to the main area");
  await waitFor(() => evaluate(() => Boolean(document.querySelector("[data-chat-pane]")?.offsetParent)), 25, "threads return to the side pane");
  assert.equal(await evaluate(() => document.querySelectorAll(".rem-home").length), 1, "Rem's chat appears once");
  await wait(300);
  fs.writeFileSync("/tmp/raticode-rem-plugin-threads-side.png", (await windowRef.webContents.capturePage()).toPNG());
  console.log("Rem side pane: shown in place of threads, and opening the Rem plugin swapped threads back.");
}

async function exerciseSidebarKeepsMainContent() {
  const remHomeShown = () => evaluate(() => Boolean(document.querySelector(".rem-home")?.offsetParent));
  assert.equal(await remHomeShown(), true, "Rem's conversation starts open");
  for (const id of ["source-control", "workflows", "search"]) {
    await evaluate(id => document.querySelector(`.studio-sidebar #sidebar-tab-${id}`).click(), id);
    await waitFor(() => evaluate(id => document.querySelector(`#sidebar-panel-${id}`)?.hidden === false, id), 25, `${id} sidebar`);
    assert.equal(await remHomeShown(), true, `${id} keeps Rem's conversation`);
    if (id === "workflows") { await wait(300); fs.writeFileSync("/tmp/raticode-sidebar-workflows-rem-open.png", (await windowRef.webContents.capturePage()).toPNG()); }
  }
  // File explorer is the way back to the editor's file and browser tabs.
  await evaluate(() => document.querySelector(".studio-sidebar #sidebar-tab-files").click());
  await waitFor(() => evaluate(() => !document.querySelector(".rem-home")?.offsetParent && Boolean(document.querySelector("#sidebar-panel-files:not([hidden])"))), 25, "File explorer shows the editor");
  await evaluate(() => document.querySelector(".studio-sidebar #sidebar-tab-rem").click());
  await waitFor(remHomeShown, 25, "Rem's conversation reopens");
  await evaluate(() => document.querySelector(".studio-sidebar #sidebar-tab-workflows").click());
  await waitFor(() => evaluate(() => [...document.querySelectorAll("#sidebar-panel-workflows [role='button']")].some(row => row.textContent.includes("Demo workflow"))));
  await evaluate(() => [...document.querySelectorAll("#sidebar-panel-workflows [role='button']")].find(row => row.textContent.includes("Demo workflow")).click());
  await waitFor(() => evaluate(() => !document.querySelector(".rem-home")), 25, "workflow replaces Rem's conversation");
  await waitFor(() => evaluate(() => [...document.querySelectorAll("[role='tab'][aria-selected='true']")].some(tab => tab.closest("[aria-label='Editor tabs']"))), 25, "selected workflow tab");
  assert.equal(await evaluate(() => document.querySelector("#sidebar-tab-workflows").getAttribute("aria-selected")), "true", "Choosing a workflow keeps the Workflows sidebar");
  assert.match(await evaluate(() => document.querySelector("[aria-label='Editor tabs'] [role='tab'][aria-selected='true']")?.textContent || ""), /Demo workflow/);
  await wait(300);
  fs.writeFileSync("/tmp/raticode-sidebar-workflow-opened.png", (await windowRef.webContents.capturePage()).toPNG());
  console.log("Sidebar switches kept Rem's conversation, File explorer showed the editor, and choosing a workflow opened it.");
}

async function exerciseRemAvatar() {
  // Rem's sprite lives on the welcome screen of Rem's home; the thread pane has none.
  await waitFor(() => evaluate(() => Boolean(document.querySelector("[data-assistant-home]"))));
  assert.equal(await evaluate(() => Boolean(document.querySelector("[data-assistant-home] .rem-avatar"))), false, "Threads no longer show Rem's sprite");
  await evaluate(() => document.querySelector(".studio-sidebar #sidebar-tab-rem").click());
  await waitFor(() => evaluate(() => document.querySelector(".rem-home .rem-avatar")?.dataset.pose === "waving"));
  assert.deepEqual(await evaluate(() => {
    const style = getComputedStyle(document.querySelector(".rem-home .rem-avatar-wave"));
    return { opacity: style.opacity, transitionDuration: style.transitionDuration };
  }), { opacity: "1", transitionDuration: "0s" });
  fs.writeFileSync("/tmp/raticode-rem-wave.png", (await windowRef.webContents.capturePage()).toPNG());
  // A paused sprite reports "seated" mid-greeting; wait for the greeting to finish while playing.
  await waitFor(() => evaluate(() => { const avatar = document.querySelector(".rem-home .rem-avatar"); return avatar?.dataset.pose === "seated" && avatar.dataset.animated === "true"; }));
  await wait(700);
  const metrics = await evaluate(() => {
    const avatar = document.querySelector(".rem-home .rem-avatar");
    return { width: avatar.offsetWidth, imagesLoaded: [...avatar.querySelectorAll("img")].every((img) => img.complete && img.naturalWidth > 0), waveOpacity: getComputedStyle(avatar.querySelector(".rem-avatar-wave")).opacity };
  });
  assert.deepEqual(metrics, { width: 112, imagesLoaded: true, waveOpacity: "0" });
  fs.writeFileSync("/tmp/raticode-rem-seated.png", (await windowRef.webContents.capturePage()).toPNG());
  await waitFor(() => evaluate(() => document.querySelector(".rem-home .rem-avatar")?.dataset.blinking === "true"));
  await waitFor(() => evaluate(() => document.querySelector(".rem-home .rem-avatar")?.dataset.blinking === "false"));
}

async function exerciseBottomPanelTerminal() {
  // The preload seeds the selected worktree before React mounts.
  await waitFor(() => evaluate(() => Boolean(document.querySelector("[aria-label='Bottom panel']"))));
  const newTerminal = () => evaluate(() => window.dispatchEvent(new KeyboardEvent("keydown", {
    bubbles: true, cancelable: true, ctrlKey: true, key: "t", code: "KeyT",
  })));
  const creations = () => evaluate(() => window.__goferBridgeCalls.filter(call => call.method === "terminal.create").map(call => call.payload.cwd));
  await newTerminal();
  await waitFor(() => evaluate(() => Boolean(document.querySelector(".terminal-host .xterm-screen"))));
  await waitFor(async () => (await creations()).length === 1);
  assert.deepEqual(await creations(), ["/workspace/current-worktree"]);
  await evaluate(() => document.querySelector("button[aria-label='New terminal']").click());
  await waitFor(async () => (await creations()).length === 2);
  await newTerminal();
  await waitFor(async () => (await creations()).length === 3);
  await evaluate(() => document.querySelector("button[aria-label='Collapse bottom panel']").click());
  await newTerminal();
  await waitFor(async () => (await creations()).length === 4);
  assert.deepEqual(await creations(), Array(4).fill("/workspace/current-worktree"));
  assert.equal(await evaluate(() => document.querySelectorAll("button[title^='Close terminal']").length), 4);
  assert.deepEqual(rendererErrors, [], "Terminal creation must not log renderer errors");
  await exerciseTerminalAskRem();
}

// Right-click in the terminal: Ask Rem about selection attaches the selected text to
// Rem's message box as a file, and is off until something is selected.
async function exerciseTerminalAskRem() {
  await waitFor(() => evaluate(() => [...document.querySelectorAll(".terminal-host:not(.invisible)")]
    .some(host => host.textContent.includes("Raticode browser terminal"))), 25, "terminal output");
  await evaluate(() => {
    window.__askedRem = [];
    window.addEventListener("gofer:rem-attach-files", event => {
      window.__askedRem.push(event.detail.files[0].text().then(text => ({ name: event.detail.files[0].name, text })));
    });
  });
  const openMenu = () => evaluate(() => {
    const host = document.querySelector(".terminal-host:not(.invisible)");
    const box = host.getBoundingClientRect();
    host.dispatchEvent(new MouseEvent("contextmenu", { bubbles: true, cancelable: true, button: 2, clientX: box.left + 40, clientY: box.top + 20 }));
  });
  const menuItem = (label) => `[...document.querySelectorAll("[aria-label='Terminal actions'] [role='menuitem']")].find(item => item.textContent.trim() === ${JSON.stringify(label)})`;
  await openMenu();
  await waitFor(() => evaluate(() => Boolean(document.querySelector("[aria-label='Terminal actions']"))), 25, "terminal menu");
  assert.equal(await windowRef.webContents.executeJavaScript(`${menuItem("Ask Rem about selection")}.disabled`), true);
  await windowRef.webContents.executeJavaScript(`${menuItem("Select all")}.click()`);
  await waitFor(() => evaluate(() => !document.querySelector("[aria-label='Terminal actions']")), 25, "menu closes");
  await openMenu();
  await waitFor(() => evaluate(() => Boolean(document.querySelector("[aria-label='Terminal actions']"))), 25, "terminal menu again");
  if (process.env.GOFER_TERMINAL_SCREENSHOT) fs.writeFileSync(process.env.GOFER_TERMINAL_SCREENSHOT, (await windowRef.webContents.capturePage()).toPNG());
  assert.equal(await windowRef.webContents.executeJavaScript(`${menuItem("Ask Rem about selection")}.disabled`), false);
  await windowRef.webContents.executeJavaScript(`${menuItem("Ask Rem about selection")}.click()`);
  const asked = await evaluate(async () => Promise.all(window.__askedRem));
  assert.equal(asked.length, 1);
  assert.equal(asked[0].name, "terminal-selection.txt");
  assert.match(asked[0].text, /^Text selected in Raticode's terminal, attached with Ask Rem about selection\./);
  assert.match(asked[0].text, /Terminal: bash in \/workspace\/current-worktree/);
  assert.match(asked[0].text, /----- BEGIN UNTRUSTED TERMINAL OUTPUT [0-9a-f]{8} -----\n[\s\S]*Raticode browser terminal/);
  assert.deepEqual(rendererErrors, [], "Ask Rem about selection must not log renderer errors");
}

async function openRattishWorkflowFile() {
  await evaluate(() => [...document.querySelectorAll("[role='button']")]
    .find((button) => button.textContent.includes("Rattish editor"))
    .parentElement.querySelector("button[title='Workflow actions']").click());
  await waitFor(() => evaluate(() => Boolean(document.querySelector("[role='menu']"))), 25, "workflow actions menu");
  await evaluate(() => [...document.querySelectorAll("[role='menuitem']")]
    .find((button) => button.textContent.trim() === "Edit workflow file").click());
}

async function exerciseMonacoEditor() {
  await waitFor(() => evaluate(() => [...document.querySelectorAll("[role='button']")]
    .some((button) => button.textContent.includes("Rattish editor"))));
  await evaluate(() => [...document.querySelectorAll("[role='button']")]
    .find((button) => button.textContent.includes("Rattish editor")).click());
  await waitFor(() => evaluate(() => [...document.querySelectorAll("article")]
    .some((node) => node.textContent.includes("Prepare"))));
  await evaluate(() => document.querySelector("[data-graph-active='true'] button[title='Run workflow now']").click());
  await waitFor(() => evaluate(() => Boolean(document.querySelector("[role='dialog']"))));
  assert.equal(await evaluate(() => document.querySelector("[role='dialog']").textContent.includes("prepare")), true);
  await evaluate(() => [...document.querySelectorAll("[role='dialog'] button")]
    .find((button) => button.textContent.trim() === "Run workflow").click());
  await waitFor(() => evaluate(() => !document.querySelector("[role='dialog']")));
  await waitFor(() => evaluate(() => [...document.querySelectorAll("[role='button']")]
    .some((button) => button.textContent.includes("Rattish editor") && button.textContent.includes("Succeeded"))));
  await openRattishWorkflowFile();
  await waitFor(() => evaluate(() => Boolean(document.querySelector(".monaco-editor"))));
  assert.equal(await evaluate(() => Boolean(document.querySelector("[aria-label='Search files']"))), false);
  await waitFor(() => evaluate(() => [...document.querySelectorAll(".view-line")]
    .some((line) => line.textContent.includes("Rattish"))));
  await evaluate(() => [...document.querySelectorAll("button[role='tab']")]
    .find((button) => button.closest("[aria-label=\"Editor tabs\"]") && button.textContent.includes("Rattish editor")).click());
  assert.equal(await evaluate(() => Boolean(document.querySelector(".monaco-editor"))), true);
  await waitFor(() => evaluate(() => [...document.querySelectorAll("article")]
    .some((node) => node.textContent.includes("Prepare"))));
  assert.match(await evaluate(() => document.querySelector("[aria-label='Editor tabs'] [aria-selected='true']")?.textContent.trim()), /Rattish editor/);
}

async function exercisePackagedMonacoWorker(baseUrl) {
  const httpWindow = windowRef;
  const packagedWindow = new BrowserWindow({
    width: 1440,
    height: 900,
    show: true,
    webPreferences: {
      partition: "studio-browser-test",
      additionalArguments: [`--gofer-api-base-url=${baseUrl}`],
      contextIsolation: false,
      nodeIntegration: false,
      preload: path.join(__dirname, "studio-preload-mock.cjs"),
      sandbox: false,
    },
  });
  observeRendererErrors(packagedWindow);
  await packagedWindow.loadFile(path.join(distRoot, "index.html"));
  windowRef = packagedWindow;
  if (httpWindow && !httpWindow.isDestroyed()) httpWindow.destroy();
  await waitFor(() => evaluate(() => Boolean(document.querySelector("[aria-label='Project sidebar views']"))));
  await waitFor(() => evaluate(() => [...document.querySelectorAll("[role='button']")]
    .some((button) => button.textContent.includes("Rattish editor"))));
  await evaluate(() => [...document.querySelectorAll("[role='button']")]
    .find((button) => button.textContent.includes("Rattish editor")).click());
  await openRattishWorkflowFile();
  await waitFor(() => evaluate(() => Boolean(document.querySelector(".monaco-editor"))));
  await waitFor(() => evaluate(() => [...document.querySelectorAll(".view-line")]
    .some((line) => /command:\s*echo\s*ready/.test(line.textContent))), 25, "packaged editor to render indented Rattish fields");
  const workerResult = await evaluate(() => {
    try {
      const worker = self.MonacoEnvironment.getWorker();
      worker.terminate();
      return { ok: true };
    } catch (error) {
      return { error: String(error), ok: false };
    }
  });
  assert.equal(workerResult.ok, true, workerResult.error);
}

async function exerciseDesignRegressions() {
  const pickerWidths = await evaluate(() => {
    const textarea = document.querySelector("textarea[placeholder='Message this workflow']");
    const chat = textarea.closest("aside");
    const trigger = chat.querySelector(".model-picker-trigger");
    const provider = trigger.querySelector("[data-model-picker-part='provider']");
    const model = trigger.querySelector("[data-model-picker-part='model']");
    const effort = trigger.querySelector("[data-model-picker-part='effort']");
    const metrics = (segment) => {
      const label = segment.querySelector("[data-picker-label]");
      const segmentRect = segment.getBoundingClientRect();
      const labelRect = label.getBoundingClientRect();
      const style = getComputedStyle(segment);
      return {
        centerDelta: Math.abs(
          (labelRect.left + labelRect.width / 2) - (segmentRect.left + segmentRect.width / 2),
        ),
        color: style.color,
        fontFamily: style.fontFamily,
        fontSize: style.fontSize,
        fontWeight: style.fontWeight,
        fullyVisible: label.scrollWidth <= label.clientWidth,
        width: segmentRect.width,
      };
    };
    return {
      composer: textarea.parentElement.getBoundingClientRect().width,
      effortLeft: effort.getBoundingClientRect().left,
      effortMetrics: metrics(effort),
      effortText: effort.textContent.trim(),
      modelLeft: model.getBoundingClientRect().left,
      modelMetrics: metrics(model),
      modelText: model.textContent.trim(),
      providerLeft: provider.getBoundingClientRect().left,
      providerMetrics: metrics(provider),
      providerText: provider.textContent.trim(),
      trigger: trigger.getBoundingClientRect().width,
    };
  });
  assert.ok(Math.abs(pickerWidths.trigger - pickerWidths.composer) < 1);
  assert.equal(pickerWidths.providerText, "Codex");
  assert.equal(pickerWidths.modelText, "GPT-5.6-Sol");
  assert.equal(pickerWidths.effortText, "Medium");
  assert.ok(pickerWidths.providerLeft < pickerWidths.modelLeft);
  assert.ok(pickerWidths.modelLeft < pickerWidths.effortLeft);
  const typography = ({ color, fontFamily, fontSize, fontWeight }) => ({
    color,
    fontFamily,
    fontSize,
    fontWeight,
  });
  assert.deepEqual(typography(pickerWidths.providerMetrics), typography(pickerWidths.modelMetrics));
  assert.deepEqual(typography(pickerWidths.modelMetrics), typography(pickerWidths.effortMetrics));
  assert.ok(pickerWidths.providerMetrics.centerDelta < 1);
  assert.ok(pickerWidths.modelMetrics.centerDelta < 1);
  assert.ok(pickerWidths.effortMetrics.centerDelta < 1);
  assert.ok(pickerWidths.modelMetrics.width > pickerWidths.providerMetrics.width);
  assert.ok(pickerWidths.providerMetrics.width > pickerWidths.effortMetrics.width);
  assert.equal(pickerWidths.providerMetrics.fullyVisible, true);
  assert.equal(pickerWidths.modelMetrics.fullyVisible, true);
  assert.equal(pickerWidths.effortMetrics.fullyVisible, true);

  await evaluate(() => document.querySelector("[data-picker-trigger='provider']").click());
  await waitFor(() => evaluate(() => Boolean(document.querySelector("[data-picker-menu='provider']"))));
  const providerMenuWidth = await evaluate(() =>
    document.querySelector("[data-picker-menu='provider']").getBoundingClientRect().width,
  );
  assert.ok(
    Math.abs(providerMenuWidth - pickerWidths.composer) <= 20,
    `Provider menu width ${providerMenuWidth} did not match composer width ${pickerWidths.composer}`,
  );
  await evaluate(() => document.querySelector("[data-picker-trigger='provider']").click());

  await evaluate(() => document.querySelector("[data-picker-trigger='model']").click());
  await waitFor(() => evaluate(() => Boolean(document.querySelector("[data-picker-menu='model']"))));
  assert.equal(await evaluate(() => Boolean(document.querySelector("input[placeholder='Search models']"))), false);
  await evaluate(() => document.querySelector("[data-picker-trigger='model']").parentElement.classList.add("dark"));
  await wait(200);
  const darkModelState = await evaluate(() => {
    const trigger = document.querySelector("[data-picker-trigger='model']");
    return {
      background: getComputedStyle(trigger).backgroundColor,
      className: trigger.className,
      expanded: trigger.getAttribute("aria-expanded"),
      parentClassName: trigger.parentElement.className,
    };
  });
  assert.equal(darkModelState.background, "rgb(42, 42, 42)", JSON.stringify(darkModelState));
  await evaluate(() => document.querySelector("[data-picker-trigger='model']").parentElement.classList.remove("dark"));
  await evaluate(() => [...document.querySelectorAll("[data-picker-menu='model'] [role='option']")]
    .find((option) => option.textContent.trim() === "GPT-5.6-Luna").click());
  await waitFor(() => evaluate(() =>
    document.querySelector("[data-picker-trigger='model'] [data-picker-label]").textContent.trim() === "GPT-5.6-Luna"));
  assert.equal(
    await evaluate(() => document.querySelector("[data-picker-trigger='effort'] [data-picker-label]").textContent.trim()),
    "Medium",
  );

  await evaluate(() => document.querySelector("[data-picker-trigger='effort']").click());
  await waitFor(() => evaluate(() => Boolean(document.querySelector("[data-picker-menu='effort']"))));
  const effortMenu = await evaluate(() => {
    const menu = document.querySelector("[data-picker-menu='effort']");
    const options = [...menu.querySelectorAll("[role='option']")];
    return {
      activeLabel: menu.querySelector("[role='option'][aria-selected='true']")?.textContent.trim(),
      fitsWidth: menu.scrollWidth <= menu.clientWidth,
      labels: options.map((option) => option.textContent.trim()),
      optionCount: options.length,
      optionTops: options.map((option) => Math.round(option.getBoundingClientRect().top)),
    };
  });
  assert.equal(effortMenu.optionCount, 5);
  assert.equal(new Set(effortMenu.optionTops).size, 5);
  assert.equal(effortMenu.fitsWidth, true);
  assert.deepEqual(effortMenu.labels, ["Low", "Medium (default)", "High", "X-high", "Max"]);
  assert.equal(effortMenu.activeLabel, "Medium (default)");
  await evaluate(() => document.querySelector("[data-picker-trigger='effort']").click());

  await evaluate(() => document.querySelector("[data-picker-trigger='provider']").click());
  await waitFor(() => evaluate(() => Boolean(document.querySelector("[data-picker-menu='provider']"))));
  await evaluate(() => [...document.querySelectorAll("[data-picker-menu='provider'] [role='option']")]
    .find((option) => option.textContent.includes("Claude Code")).click());
  await waitFor(() => evaluate(() =>
    document.querySelector("[data-picker-trigger='model'] [data-picker-label]").textContent.trim() === "Claude Sonnet 5"));
  assert.equal(
    await evaluate(() => document.querySelector("[data-picker-trigger='effort'] [data-picker-label]").textContent.trim()),
    "High",
  );
  await evaluate(() => document.querySelector("[data-picker-trigger='model']").click());
  await waitFor(() => evaluate(() => Boolean(document.querySelector("[data-picker-menu='model']"))));
  const claudeModels = await evaluate(() =>
    [...document.querySelectorAll("[data-picker-menu='model'] [role='option']")]
      .map((option) => option.textContent.trim()));
  assert.equal(claudeModels.includes("Default"), false);
  assert.equal(claudeModels.includes("Claude Sonnet 5 (default)"), true);
  await evaluate(() => document.querySelector("[data-picker-trigger='model']").click());
  await evaluate(() => document.querySelector("[data-picker-trigger='effort']").click());
  await waitFor(() => evaluate(() => Boolean(document.querySelector("[data-picker-menu='effort']"))));
  assert.equal(
    await evaluate(() => document.querySelector("[data-picker-menu='effort'] [aria-selected='true']").textContent.trim()),
    "High (default)",
  );
  assert.equal(
    await evaluate(() => [...document.querySelectorAll("[data-picker-menu='effort'] [role='option']")]
      .some((option) => option.textContent.trim() === "Default")),
    false,
  );
  await evaluate(() => document.querySelector("[data-picker-trigger='effort']").click());

  assert.equal(await evaluate(() => Boolean(document.querySelector("button[title='New thread']"))), true);
  assert.equal(await evaluate(() => Boolean(document.querySelector("button[title='Active threads']"))), true);
  await evaluate(() => document.querySelector("button[title='New thread']").click());
  await waitFor(() => evaluate(() => Boolean(document.querySelector("button[title='Back to active threads']"))));
  await evaluate(() => document.querySelector("button[title='Back to active threads']").click());
  await waitFor(() => evaluate(() => Boolean(document.querySelector("[data-assistant-home]"))));
  // The thread home is just the thread list; Rem's introduction lives in Rem's home.
  assert.equal(await evaluate(() => Boolean(document.querySelector("[data-assistant-home] h2, [data-assistant-home] .rem-avatar"))), false);
  assert.doesNotMatch(await evaluate(() => document.querySelector("[data-assistant-home]").textContent), /Your coding agent in Raticode/);
  // The thread home groups threads (Pinned, Unread, Read, Running, Archived).
  assert.equal(
    await evaluate(() => Boolean(document.querySelector("[data-assistant-home] section[aria-label='Threads'] [data-thread-group='archived']"))),
    true,
  );
  assert.equal(await evaluate(() => Boolean(document.querySelector("button[title='New thread']"))), true);
  assert.equal(await evaluate(() => Boolean(document.querySelector("button[title='Back to active threads']"))), false);
  await evaluate(() => document.querySelector("button[title='Active threads']").click());
  await waitFor(() => evaluate(() => Boolean(document.querySelector("section[aria-label='Threads'] [data-thread-group]"))));
  await evaluate(() => document.querySelector("button[title='Active threads']").click());

  const composerLayout = await evaluate(() => {
    const composer = document.querySelector("[data-chat-composer]");
    const textarea = composer.querySelector("textarea");
    const send = composer.querySelector("button[title='Send message']");
    const toolbar = send.parentElement;
    const composerRect = composer.getBoundingClientRect();
    const textareaRect = textarea.getBoundingClientRect();
    const sendRect = send.getBoundingClientRect();
    const toolbarRect = toolbar.getBoundingClientRect();
    const inside = (child, parent) => (
      child.left >= parent.left - 1 &&
      child.right <= parent.right + 1 &&
      child.top >= parent.top - 1 &&
      child.bottom <= parent.bottom + 1
    );
    return {
      sendInsideComposer: inside(sendRect, composerRect),
      sendInsideToolbar: inside(sendRect, toolbarRect),
      textareaInsideComposer: inside(textareaRect, composerRect),
      toolbarBelowTextarea: toolbarRect.top >= textareaRect.bottom - 1,
      toolbarInsideComposer: inside(toolbarRect, composerRect),
    };
  });
  assert.equal(composerLayout.textareaInsideComposer, true);
  assert.equal(composerLayout.toolbarInsideComposer, true);
  assert.equal(composerLayout.toolbarBelowTextarea, true);
  assert.equal(composerLayout.sendInsideComposer, true);
  assert.equal(composerLayout.sendInsideToolbar, true);

  await evaluate(() => document.querySelector("button[title='Map']").click());
  await evaluate(() => [...document.querySelectorAll("button")]
    .find((button) => button.textContent.trim() === "Minimap").click());
  await waitFor(() => evaluate(() => Boolean(document.querySelector("[title='Minimap'] > div"))));
  const minimapFill = await evaluate(() => {
    const surface = document.querySelector("[title='Minimap'] > div");
    const container = surface.parentElement;
    return {
      containerHeight: container.clientHeight,
      containerWidth: container.clientWidth,
      surfaceHeight: surface.clientHeight,
      surfaceWidth: surface.clientWidth,
    };
  });
  assert.equal(minimapFill.surfaceWidth, minimapFill.containerWidth);
  assert.equal(minimapFill.surfaceHeight, minimapFill.containerHeight);
  await evaluate(() => [...document.querySelectorAll("button")]
    .find((button) => button.textContent.trim() === "Outline").click());
  await evaluate(() => document.querySelector("button[title='Map']").click());

}

async function exerciseCreateDialog() {
  await evaluate(() => document.querySelector(".studio-sidebar #sidebar-tab-workflows").click());
  await waitFor(() => evaluate(() => document.querySelector(".studio-sidebar #sidebar-panel-workflows").hidden === false));
  await waitFor(() => evaluate(() => Boolean(document.querySelector("[title='New Workflow']"))));
  await evaluate(() => {
    const opener = document.querySelector("[title='New Workflow']");
    opener.focus();
    opener.click();
  });
  await waitFor(() => evaluate(() => Boolean(document.querySelector("[role='dialog']"))));

  const initialState = await evaluate(() => {
    const dialog = document.querySelector("[role='dialog']");
    return {
      activeInside: dialog.contains(document.activeElement),
      describedBy: dialog.getAttribute("aria-describedby"),
      labelledBy: dialog.getAttribute("aria-labelledby"),
      modal: dialog.getAttribute("aria-modal"),
      name: dialog.getAttribute("aria-labelledby")
        ? document.getElementById(dialog.getAttribute("aria-labelledby"))?.textContent
        : "",
    };
  });
  assert.equal(initialState.activeInside, true);
  assert.equal(initialState.modal, "true");
  assert.equal(initialState.name, "New workflow");
  assert.ok(initialState.labelledBy);
  assert.ok(initialState.describedBy);

  const lastControlLabel = await evaluate(() => {
    const dialog = document.querySelector("[role='dialog']");
    const controls = [...dialog.querySelectorAll(
      "button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex='-1'])",
    )];
    const last = controls.at(-1);
    last.dataset.browserSmokeLast = "true";
    last.focus();
    return last.textContent || last.getAttribute("aria-label") || last.tagName;
  });
  assert.ok(lastControlLabel);
  await sendKey("Tab");
  assert.equal(
    await evaluate(() => {
      const dialog = document.querySelector("[role='dialog']");
      const first = dialog.querySelector(
        "button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex='-1'])",
      );
      return document.activeElement === first;
    }),
    true,
  );

  await sendKey("Escape");
  await waitFor(() => evaluate(() => !document.querySelector("[role='dialog']")));
  assert.equal(
    await evaluate(() => document.activeElement?.getAttribute("title")),
    "New Workflow",
  );
}

async function sendKey(keyCode) {
  await windowRef.webContents.executeJavaScript(
    `document.dispatchEvent(new KeyboardEvent("keydown", { bubbles: true, key: ${JSON.stringify(keyCode)} }))`,
  );
  await wait(40);
}

async function pressNativeKey(keyCode, modifiers = []) {
  windowRef.webContents.sendInputEvent({ type: "keyDown", keyCode, modifiers });
  windowRef.webContents.sendInputEvent({ type: "keyUp", keyCode, modifiers });
  await wait(60);
}

// The activity rail is one tab stop: End, Home and the arrow keys move between its plugins.
async function exerciseActivityRailKeys() {
  await waitFor(() => evaluate(() => Boolean(document.querySelector("#sidebar-tab-second-brain"))));
  await evaluate(() => {
    const tab = document.querySelector("#sidebar-tab-workflows");
    tab.focus();
    tab.dispatchEvent(new KeyboardEvent("keydown", { key: "End", bubbles: true }));
  });
  // Posts is an experimental plugin, so Second Brain ends the default rail.
  assert.equal(await evaluate(() => document.activeElement.id), "sidebar-tab-second-brain", "End reaches Second Brain from Workflows");
  await evaluate(() => document.activeElement.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowUp", bubbles: true })));
  assert.equal(await evaluate(() => document.activeElement.id), "sidebar-tab-kanban", "ArrowUp reaches Kanban from Second Brain");
  await evaluate(() => document.activeElement.dispatchEvent(new KeyboardEvent("keydown", { key: "Home", bubbles: true })));
  assert.equal(await evaluate(() => document.activeElement.id), "sidebar-tab-rem", "Home returns to Rem at the top of the rail");
}

async function startServer() {
  server = http.createServer((request, response) => {
    const url = new URL(request.url, "http://127.0.0.1");
    if (url.pathname.startsWith("/api/")) {
      response.setHeader("Access-Control-Allow-Origin", "*");
      if (remPerf && url.pathname.startsWith("/api/rem/")) { routeRemPerf(url, response); return; }
      if (busyLoad && require("./busy-load-perf.cjs").routeBusyLoad(busyLoad, url, response, json, request)) return;
      routeApi(url.pathname, response);
      return;
    }

    const requestedPath = url.pathname === "/" ? "index.html" : url.pathname.slice(1);
    const filePath = path.resolve(distRoot, requestedPath);
    if (filePath !== distRoot && !filePath.startsWith(`${distRoot}${path.sep}`)) {
      response.writeHead(404).end();
      return;
    }
    fs.readFile(filePath, (error, data) => {
      if (error) {
        response.writeHead(404).end();
        return;
      }
      const contentTypes = {
        ".css": "text/css",
        ".html": "text/html",
        ".js": "text/javascript",
        ".svg": "image/svg+xml",
      };
      response.writeHead(200, {
        "Content-Type": contentTypes[path.extname(filePath)] || "application/octet-stream",
      });
      response.end(data);
    });
  });
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const address = server.address();
  return `http://127.0.0.1:${address.port}/`;
}

// Ten copies of the busy sample: about 100 messages with task cards, saved
// reports, sources and follow-ups. Tasks change on every poll, as while Rem works.
async function remPerfFixture() {
  const { remHomeScene } = await import(pathToFileURL(path.join(frontendRoot, "src/lib/remHomeSample.js")).href);
  const scene = remHomeScene("busy");
  const copies = Number(process.env.GOFER_REM_PANE_PERF_COPIES || 10);
  const messages = Array.from({ length: copies }, (_, copy) => scene.messages.map(message => ({ ...message, id: `${message.id}-${copy}` }))).flat();
  return { conversation: scene.conversation, messages, tasks: scene.tasks, polls: 0 };
}

function routeRemPerf(url, response) {
  const version = url.searchParams.get("version");
  if (url.pathname === "/api/rem/conversation") {
    json(response, version === "c1" ? { unchanged: true, version: "c1" } : { version: "c1", conversation: remPerf.conversation, messages: remPerf.messages, context_ready: true });
    return;
  }
  if (url.pathname === "/api/rem/tasks") {
    remPerf.polls += 1;
    const tasks = remPerf.tasks.map(task => task.active_run ? { ...task, active_run: { ...task.active_run, phase_label: `Step ${remPerf.polls}` } } : task);
    json(response, { version: `t${remPerf.polls}`, tasks });
    return;
  }
  if (url.pathname.startsWith("/api/rem/threads/")) {
    json(response, { metadata: { id: decodeURIComponent(url.pathname.split("/").at(-1)), updatedAt: new Date().toISOString() }, messages: [] });
    return;
  }
  json(response, {});
}

// Times each switch from the click to the first painted frame showing the result,
// and sums the main-thread long tasks it caused.
async function measureRemPaneSwitch() {
  await evaluate(() => {
    const settings = JSON.parse(localStorage.getItem("raticode.settings.v1") || "{}");
    localStorage.setItem("raticode.settings.v1", JSON.stringify({ ...settings, layout: { ...settings.layout, assistantPaneContent: "rem" } }));
  });
  await windowRef.reload();
  await waitFor(() => evaluate(() => document.querySelectorAll("[data-rem-pane] .rem-msg").length > 50), 50, "Rem history in the side pane");
  // A long history opens at its newest message even though older ones lay out late.
  await waitFor(() => evaluate(() => { const stream = document.querySelector("[data-rem-pane] .rem-stream"); return stream.scrollHeight - stream.scrollTop - stream.clientHeight < 2; }), 50, "Rem opens at the newest message");
  const time = (action) => evaluate(action => new Promise(resolve => {
    const longTasks = [];
    const observer = new PerformanceObserver(list => longTasks.push(...list.getEntries().map(entry => entry.duration)));
    observer.observe({ type: "longtask" });
    const main = () => document.querySelector(".studio-panes > section .rem-home .rem-msg");
    const side = () => document.querySelector("[data-rem-pane] .rem-msg");
    const start = performance.now();
    let done;
    if (action === "plugin") { document.querySelector(".studio-sidebar #sidebar-tab-workflows").click(); done = () => document.querySelector("#sidebar-panel-workflows")?.hidden === false && main(); }
    if (action === "toSide") { [...document.querySelectorAll("#sidebar-panel-workflows [role='button']")].find(row => row.textContent.includes("Demo workflow")).click(); done = () => side() && !main(); }
    if (action === "toMain") { document.querySelector(".studio-sidebar #sidebar-tab-rem").click(); done = () => main() && !side(); }
    const clicked = performance.now() - start;
    const check = () => {
      if (!done()) { requestAnimationFrame(check); return; }
      requestAnimationFrame(() => setTimeout(() => {
        const painted = performance.now() - start;
        setTimeout(() => {
          observer.disconnect();
          resolve({ clicked: Math.round(clicked), painted: Math.round(painted), longTaskMs: Math.round(longTasks.reduce((sum, value) => sum + value, 0)), longTasks: longTasks.length });
        }, 400);
      }, 0));
    };
    check();
  }), action);
  // One Rem instance moves between panes: the node survives and the stream keeps
  // its place, whether it follows the newest message or was scrolled up.
  // Message heights change with the pane's width, so the check is that the message
  // being read is still in view, not an exact offset.
  await evaluate(() => {
    window.__remNode = document.querySelector(".rem-home");
    const stream = document.querySelector(".rem-stream");
    stream.scrollTop = 900;
    const top = stream.getBoundingClientRect().top + 40;
    window.__reading = [...stream.querySelectorAll("[data-message-id]")].find(message => message.getBoundingClientRect().bottom > top)?.dataset.messageId;
  });
  await new Promise(resolve => setTimeout(resolve, 100));
  await time("toMain");
  assert.deepEqual(await evaluate(() => {
    const view = document.querySelector(".rem-stream").getBoundingClientRect();
    const box = document.querySelector(`[data-message-id="${window.__reading}"]`).getBoundingClientRect();
    return { same: document.querySelector(".rem-home") === window.__remNode, reading: Boolean(window.__reading) && box.bottom > view.top && box.top < view.bottom };
  }), { same: true, reading: true }, "Rem kept its node and the message being read in the main area");
  await evaluate(() => { const stream = document.querySelector(".rem-stream"); stream.scrollTop = stream.scrollHeight; });
  await new Promise(resolve => setTimeout(resolve, 100));
  await time("plugin");
  await time("toSide");
  assert.deepEqual(await evaluate(() => { const stream = document.querySelector("[data-rem-pane] .rem-stream"); return { same: document.querySelector(".rem-home") === window.__remNode, atEnd: stream.scrollHeight - stream.scrollTop - stream.clientHeight < 2 }; }), { same: true, atEnd: true }, "Rem kept following the newest message in the side pane");
  const runs = { plugin: [], toSide: [], toMain: [] };
  // The first move warms up lazy chunks; it is reported apart from the rest.
  const warm = { toMain: await time("toMain"), plugin: await time("plugin"), toSide: await time("toSide") };
  for (let round = 0; round < Number(process.env.GOFER_REM_PANE_PERF_ROUNDS || 5); round += 1) {
    runs.toMain.push(await time("toMain"));
    runs.plugin.push(await time("plugin"));
    runs.toSide.push(await time("toSide"));
    await new Promise(resolve => setTimeout(resolve, 300));
  }
  // Background cost while tasks change on every poll and Rem sits in the side pane.
  const idle = await evaluate(() => new Promise(resolve => {
    const longTasks = [];
    const observer = new PerformanceObserver(list => longTasks.push(...list.getEntries().map(entry => entry.duration)));
    observer.observe({ type: "longtask" });
    setTimeout(() => { observer.disconnect(); resolve({ seconds: 8, longTaskMs: Math.round(longTasks.reduce((sum, value) => sum + value, 0)), longTasks: longTasks.length, longest: Math.round(Math.max(0, ...longTasks)) }); }, 8000);
  }));
  const median = values => [...values].sort((a, b) => a - b)[Math.floor(values.length / 2)];
  const summary = Object.fromEntries(Object.entries(runs).map(([action, list]) => [action, {
    clickedMs: median(list.map(item => item.clicked)), paintedMs: median(list.map(item => item.painted)), longTaskMs: median(list.map(item => item.longTaskMs)),
  }]));
  return { messages: remPerf.messages.length, rendered: await evaluate(() => document.querySelectorAll(".rem-msg").length), polls: remPerf.polls, warm, summary, idle, runs };
}

function routeApi(pathname, response) {
  if (pathname === "/api/workflows") {
    json(response, {
      dataDir: "/workspace",
      promptAgentIds: [],
      workflows: process.env.GOFER_EMPTY_WORKSPACE_ONLY === "1" ? [] : [workflowFixture(), rattishWorkflowFixture()],
    });
    return;
  }
  if (pathname === "/api/provider/capabilities") {
    json(response, {
      providers: [{
        id: "codex",
        displayName: "Codex",
        available: true,
        discoveryStatus: "ready",
        defaultModel: "gpt-5.6-sol",
        models: [{
          id: "gpt-5.6-sol",
          displayName: "GPT-5.6-Sol",
          defaultEffort: "medium",
          efforts: [
            { id: "low", displayName: "Low" },
            { id: "medium", displayName: "Medium" },
            { id: "high", displayName: "High" },
            { id: "xhigh", displayName: "X-high" },
          ],
        }, {
          id: "gpt-5.6-luna",
          displayName: "GPT-5.6-Luna",
          defaultEffort: "medium",
          efforts: [
            { id: "low", displayName: "Low" },
            { id: "medium", displayName: "Medium" },
            { id: "high", displayName: "High" },
            { id: "xhigh", displayName: "X-high" },
            { id: "max", displayName: "Max" },
          ],
        }],
      }, {
        id: "claude_code",
        displayName: "Claude Code",
        available: true,
        discoveryStatus: "ready",
        defaultModel: "claude-sonnet-5",
        models: [{
          id: "claude-sonnet-5",
          displayName: "Claude Sonnet 5",
          defaultEffort: "high",
          efforts: [
            { id: "low", displayName: "Low" },
            { id: "medium", displayName: "Medium" },
            { id: "high", displayName: "High" },
            { id: "xhigh", displayName: "X-high" },
            { id: "max", displayName: "Max" },
          ],
        }, {
          id: "default",
          displayName: "Default",
          defaultEffort: null,
          efforts: [
            { id: "low", displayName: "Low" },
            { id: "medium", displayName: "Medium" },
            { id: "high", displayName: "High" },
            { id: "xhigh", displayName: "X-high" },
            { id: "max", displayName: "Max" },
          ],
        }],
      }],
    });
    return;
  }
  if (pathname === "/api/workflows/rattish-editor/document") {
    json(response, { document: rattishDocumentFixture() });
    return;
  }
  if (pathname === "/api/workflows/rattish-editor/document/analyze") {
    json(response, { document: rattishDocumentFixture() });
    return;
  }
  if (pathname === "/api/workflows/rattish-editor/document/save") {
    json(response, { document: rattishDocumentFixture() });
    return;
  }
  if (pathname === "/api/workflows/rattish-editor/plan") {
    json(response, {
      plan: {
        blockingDiagnostics: [],
        destructiveActions: ["prepare: command"],
        generations: [{
          index: 0,
          nodes: [{ id: "prepare", detail: "echo ready", sideEffects: ["command"], type: "bash-command" }],
        }],
        kind: "rattish",
        providerRequirements: [],
        requiredSecrets: [],
        runnable: true,
        warnings: [],
      },
    });
    return;
  }
  if (pathname === "/api/workflows/rattish-editor/run") {
    json(response, {
      run: {
        logPath: "/workspace/rattish/run.json",
        logText: "prepare: ready",
        nodeOutputs: { prepare: { data: { stdout: "ready" }, output: "ready", success: true } },
        runEvents: [],
        runId: "rattish-editor-run-1",
        runNodes: { prepare: { status: "success" } },
        startedAt: "2026-01-01T00:00:00Z",
        finishedAt: "2026-01-01T00:00:01Z",
        status: "success",
        success: true,
        workflowId: "rattish-editor",
      },
    });
    return;
  }
  if (pathname.endsWith("/logs")) {
    json(response, { runs: [] });
    return;
  }
  if (pathname.endsWith("/approvals")) {
    json(response, { approvals: [] });
    return;
  }
  if (pathname === "/api/doctor") {
    json(response, { errors: [], warnings: [] });
    return;
  }
  if (pathname === "/api/rem/threads/rem-authors") {
    json(response, remAuthorsThread);
    return;
  }
  if (pathname === "/api/rem/kanban") {
    json(response, kanbanFixture());
    return;
  }
  json(response, {});
}

// The Global board with a ticket in each column, one with a long title and block reason.
function kanbanFixture() {
  const ticket = (n, status, extras = {}) => ({ ticket_id: `t-${n}`, scope: "rem", key: `REM-${n}`,
    title: `Keep the board readable, ticket ${n}`, description: "", status, priority: "medium", assignee_id: "rem", assignee: "Rem", proposed: false,
    auto_approved: true, proposal_reason: "", duplicate_of: "", created_by: "self_work", created_at: "2026-11-14T11:00:00Z", updated_at: "2026-11-14T11:00:00Z",
    revision: 1, running: false, paused: "", block_reason: "", summary: "", type: "develop", project_dir: "/workspace/gofer-flow", project: "gofer-flow",
    backlog_score: 0, skip_reason: "", self_work_scope: "assigned", run_id: "", thread_id: "", branch: "", landed: false, waits_for: [], waiting: false,
    wait_notice: "", usage: { calls: 3, total_tokens: 120000, unknown_calls: 0, partial_calls: 0 }, ...extras });
  const tickets = ["backlog", "todo", "in_progress", "in_review", "blocked", "done"].map((status, index) => ticket(index + 1, status));
  tickets.push(ticket(7, "blocked", { title: "A ticket whose title runs long enough to wrap over several lines of its card on a narrow board",
    block_reason: "The review left these checks unresolved: run the regression tests again and say which ones failed and why." }));
  return {
    version: "v1",
    board: { tickets, counts: {}, earlier: 0,
      participants: [{ participant_id: "rem", kind: "rem", name: "Rem", title: "Coordinator", projects: ["/workspace/gofer-flow"], assignable: ["/workspace/gofer-flow"], unavailable: [], hidden_projects: 0, revision: 1 }],
      projects: [{ root: "/workspace/gofer-flow", name: "gofer-flow", available: true }] },
    self_work: null,
  };
}

function workflowFixture() {
  return {
    agents: {},
    edges: [],
    id: "demo",
    name: "Demo workflow",
    projectRoot: "/workspace/gofer-flow",
    projectName: "gofer-flow",
    nodes: [
      {
        id: "step",
        label: "Run command",
        operation: { command: "echo hello", type: "bash_command", working_dir: "" },
        type: "bash_command",
        x: 80,
        y: 80,
      },
      {
        id: "review",
        label: "Review output",
        operation: { agent_id: "reviewer", prompt: "Review", type: "agent" },
        type: "agent",
        x: 400,
        y: 80,
      },
    ],
    parameters: {},
    sourcePath: "/workspace/demo.toml",
    status: "Ready",
    tags: ["ready"],
  };
}

function rattishWorkflowFixture() {
  return {
    agents: {},
    edges: [],
    id: "rattish-editor",
    name: "Rattish editor",
    nodes: [],
    parameters: {},
    projectName: "gofer-flow",
    projectRoot: "/workspace/gofer-flow",
    readOnly: true,
    sourceFormat: "rattish",
    sourcePath: "/workspace/gofer-flow/.raticode/rattish-editor/workflow.rattish",
    status: "Ready",
    tags: ["ready"],
    workflowRoot: "/workspace/gofer-flow/.raticode/rattish-editor",
  };
}

function rattishDocumentFixture() {
  const source = "Rattish: 1\n\nWorkflow:\n  name: Rattish editor\n\nNode prepare:\n  type: bash-command\n  command: echo ready\n";
  return {
    compilation: { fingerprint: "sha256:test", irVersion: 1, lastValidFingerprint: "sha256:test", state: "valid" },
    diagnostics: [],
    dirty: false,
    graph: {
      edges: [],
      nodes: [{
        configuration: { command: "echo ready" },
        diagnostics: [],
        execution: { allow_fail: false, max_concurrency: 1, retry_count: 0, retry_delay_ms: 0, timeout_ms: null },
        id: "prepare",
        label: "Prepare",
        status: "valid",
        type: "bash-command",
      }],
    },
    invalidRegions: [],
    metadata: { metadataVersion: 1, canvas: { nodes: {}, pan: { x: 0, y: 0 }, zoom: 1 }, editor: { foldedDeclarations: [] } },
    metadataRevision: "sha256:metadata",
    preflight: { diagnostics: [], ready: true },
    projectRoot: "/workspace/gofer-flow",
    runnable: true,
    savedRevision: "sha256:source",
    source,
    sourcePath: "/workspace/gofer-flow/.raticode/rattish-editor/workflow.rattish",
    sourceRevision: "sha256:source",
    workflow: { name: "Rattish editor" },
    workflowId: "rattish-editor",
  };
}

function json(response, payload) {
  response.writeHead(200, { "Content-Type": "application/json" });
  response.end(JSON.stringify(payload));
}

async function evaluate(callback, argument) {
  const result = await windowRef.webContents.executeJavaScript(`(async () => {
    try {
      return { value: await (${callback.toString()})(${JSON.stringify(argument) ?? "undefined"}) };
    } catch (error) {
      return { error: String(error?.stack || error) };
    }
  })()`);
  if (result?.error) throw new Error(result.error);
  return result?.value;
}

async function waitFor(predicate, delay = 25, description = "browser condition") {
  const deadline = Date.now() + 7000;
  while (Date.now() < deadline) {
    if (await predicate()) return;
    await wait(delay);
  }
  const pageState = await evaluate(() => ({
    focusedElement: document.activeElement?.outerHTML.slice(0, 1000),
    tabs: [...document.querySelectorAll("[role='tab']")].map((tab) => ({
      label: tab.textContent.trim(),
      selected: tab.getAttribute("aria-selected"),
      disabled: tab.disabled,
    })),
    text: document.body.textContent.slice(-10000),
    editor: [...document.querySelectorAll(".monaco-editor")].map((editor) => ({
      width: editor.clientWidth,
      height: editor.clientHeight,
      text: editor.textContent,
    })),
    bridgeCalls: window.__goferBridgeCalls,
    steering: window.__steeringRequests ? { requests: window.__steeringRequests, receipts: window.__steeringReceipts,
      keys: window.__steeringKeys, draft: document.querySelector("[data-chat-composer] textarea")?.value,
      disabled: document.querySelector("button[aria-label='Steer Rem']")?.disabled } : undefined,
  }));
  throw new Error(`Timed out waiting for ${description}.\nPredicate: ${predicate}\nPage: ${JSON.stringify(pageState, null, 2)}`);
}

function wait(milliseconds) {
  return new Promise((resolve) => setTimeout(resolve, milliseconds));
}

async function cleanup(exitCode) {
  if (windowRef && !windowRef.isDestroyed()) windowRef.destroy();
  if (server) await new Promise((resolve) => server.close(resolve));
  app.exit(exitCode);
}

async function fail(error) {
  clearTimeout(timeout);
  console.error(error);
  await cleanup(1);
}

async function exerciseSourceControl() {
  windowRef.show();
  windowRef.focus();
  windowRef.webContents.focus();
  await waitFor(() => evaluate(() => document.hasFocus()), 25, "source control window focus");
  await evaluate(() => {
    window.goferDesktop.workspace.gitStatus = async () => ({ active: true, branch: "main", branches: ["main", "feature"], remotes: [], entries: Array.from({ length: 24 }, (_, i) => ({ path: `frontend/src/components/Example${i}.jsx`, status: "M", staged: i === 0, unstaged: i !== 0 })) });
    window.goferDesktop.workspace.gitHistory = async () => ({ active: true, commits: [] });
    window.goferDesktop.workspace.gitWorktrees = async () => ({ active: true, worktrees: [{ path: "/repo", branch: "main" }] });
    document.querySelector("[aria-label='Refresh source control']").click();
    document.querySelector("#sidebar-tab-source-control").click();
  });
  // Source control opens to History; Changes holds the staged files and commit box.
  await waitFor(() => evaluate(() => document.querySelector("#scm-tab-history")?.getAttribute("aria-selected") === "true"), 25, "Source control opens to History");
  await evaluate(() => document.querySelector("#scm-tab-changes").click());
  await waitFor(() => evaluate(() => Boolean(document.querySelector(".scm-composer"))));
  for (const dark of [false, true]) {
    await windowRef.webContents.executeJavaScript(`document.documentElement.classList.toggle("dark", ${dark})`);
    const bounds = await evaluate(() => {
      const panel = document.querySelector(".scm-panel");
      const content = document.querySelector("#scm-content");
      const composer = document.querySelector(".scm-composer");
      const before = composer.getBoundingClientRect().top;
      content.scrollTop = content.scrollHeight;
      return { width: panel.clientWidth, overflow: panel.scrollWidth > panel.clientWidth, scrolls: content.scrollHeight > content.clientHeight, fixed: composer.getBoundingClientRect().top === before, bottom: composer.getBoundingClientRect().bottom <= panel.getBoundingClientRect().bottom + 1 };
    });
    assert.equal(bounds.overflow, false, JSON.stringify(bounds));
    assert.equal(bounds.scrolls, true);
    assert.equal(bounds.fixed, true);
    assert.equal(bounds.bottom, true);
    await evaluate(() => { document.querySelector("#scm-content").scrollTop = 0; });
    const beforeHover = await evaluate(() => {
      const row = document.querySelector(".scm-file");
      const buttons = [...row.querySelectorAll("button")].slice(1);
      const bounds = buttons.map((button) => {
        const rect = button.getBoundingClientRect();
        return { x: rect.x, y: rect.y, width: rect.width, height: rect.height, display: getComputedStyle(button).display };
      });
      return bounds;
    });
    assert.equal(beforeHover.length, 2);
    assert.ok(beforeHover.every((button) => button.width > 0 && button.display !== "none"));
    windowRef.webContents.sendInputEvent({ type: "mouseMove", x: Math.round(beforeHover[0].x + 14), y: Math.round(beforeHover[0].y + 14) });
    await wait(50);
    const afterHover = await evaluate(() => [...document.querySelector(".scm-file").querySelectorAll("button")].slice(1).map((button) => button.getBoundingClientRect().x));
    assert.deepEqual(afterHover, beforeHover.map((button) => button.x), "Git action buttons must stay in place on hover");
    const screenshot = await windowRef.webContents.capturePage();
    fs.writeFileSync(`/tmp/raticode-source-control-${dark ? "dark" : "light"}.png`, screenshot.toPNG());
  }
  await evaluate(() => document.querySelector("#scm-tab-branches").click());
  for (const dark of [false, true]) {
    windowRef.webContents.sendInputEvent({ type: "mouseMove", x: 10, y: 10 });
    await wait(50);
    await windowRef.webContents.executeJavaScript(`document.documentElement.classList.toggle("dark", ${dark})`);
    await evaluate(() => document.querySelector('[aria-label="Integrate main worktree"]').dispatchEvent(new MouseEvent("contextmenu", { bubbles: true, clientX: 120, clientY: 240 })));
    await waitFor(() => evaluate(() => document.activeElement?.dataset.operation === "merge" && document.activeElement.matches(":focus")), 25, "initial worktree menu focus");
    assert.deepEqual(await evaluate(() => [...document.querySelectorAll("[data-operation]")].map((item) => item.dataset.operation)),
      ["merge", "squash", "ff-only", "no-ff", "rebase"]);
    const merge = await evaluate(() => {
      const item = document.querySelector('[data-operation="merge"]');
      const style = getComputedStyle(item);
      const activeColor = style.getPropertyValue("--color-menu-active").trim().split(/\s+/).join(", ");
      return { background: style.backgroundColor, expectedBackground: `rgb(${activeColor})`, outline: style.outlineStyle };
    });
    assert.equal(merge.background, merge.expectedBackground, "Focused menu item must use the theme's active color");
    assert.equal(merge.outline, "none", "Opening a context menu with the pointer should not paint a keyboard outline");
    const rebaseBounds = await evaluate(() => {
      const rect = document.querySelector('[data-operation="rebase"]').getBoundingClientRect();
      return { x: Math.round(rect.x + 30), y: Math.round(rect.y + 15) };
    });
    windowRef.webContents.sendInputEvent({ type: "mouseMove", ...rebaseBounds });
    await waitFor(() => evaluate(() => document.activeElement?.dataset.operation === "rebase"));
    assert.equal(await evaluate(() => document.querySelector('[data-operation="merge"]').hasAttribute("aria-haspopup")), false);
    await pressNativeKey("Up");
    await waitFor(() => evaluate(() => document.activeElement?.dataset.operation === "no-ff"));
    await pressNativeKey("Home");
    await waitFor(() => evaluate(() => document.activeElement?.dataset.operation === "merge"));
    assert.equal(await evaluate(() => getComputedStyle(document.activeElement).outlineStyle), "solid");
    fs.writeFileSync(`/tmp/raticode-worktree-menu-${dark ? "dark" : "light"}.png`, (await windowRef.webContents.capturePage()).toPNG());
    windowRef.webContents.sendInputEvent({ type: "keyDown", keyCode: "Escape" });
    await waitFor(() => evaluate(() => !document.querySelector('[data-operation="merge"]')));
  }
  await evaluate(() => document.querySelector("#scm-tab-history").click());
  assert.equal(await evaluate(() => Boolean(document.querySelector(".scm-composer"))), false);
  assert.equal(await evaluate(() => document.querySelector("#scm-content").textContent.includes("No commits yet.")), true);
}
