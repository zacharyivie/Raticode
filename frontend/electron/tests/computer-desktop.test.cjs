// RT Computer Use in the desktop app (computer-desktop.cjs) with a stand-in Electron: the
// on-screen bar is the only window that can stop, resume or answer, an unsupported desktop
// says why, and close() frees Esc, the driver and the loopback service. No Electron, no
// display and no X server: BrowserWindow, ipcMain, globalShortcut, nativeImage and the
// driver are all fakes, and the service is the real one on 127.0.0.1.
require("./test-tmp.cjs");
const test = require("node:test");
const assert = require("node:assert/strict");
const { EventEmitter } = require("node:events");
const fs = require("node:fs");
const http = require("node:http");
const os = require("node:os");
const path = require("node:path");
const { barShape, markShape } = require("../computer-overlay-shape.cjs");
const { createComputerControl } = require("../computer-control.cjs");
const { createInstructionRelay, createOverlay, desktopDriver, driverSupport, jpegEncoder, startComputerUse } = require("../computer-desktop.cjs");
const { createComputerTimings } = require("../../benchmarks/computer-timings.cjs");

const CHANNEL = "gofer:computer-overlay-action";
const OWNER = "a".repeat(32);
const FIREFOX = 0x0200001;
const WORK_AREA = { x: 0, y: 24, width: 1920, height: 1056 };

// Electron's main-process pieces computer-desktop.cjs uses, recording what it does.
function fakeElectron({ claimEsc = true } = {}) {
  let nextId = 0x0a00001;
  const created = [];
  let appWindows = [];

  class BrowserWindow {
    static getAllWindows() { return appWindows; }

    constructor(options = {}) {
      this.options = options;
      this.handleId = nextId;
      nextId += 1;
      this.destroyed = false;
      this.visible = false;
      this.bounds = { x: 0, y: 0, width: options.width || 0, height: options.height || 0 };
      this.boundsSet = [];
      this.shapes = [];
      this.loaded = null;
      const contents = new EventEmitter();
      contents.sent = [];
      contents.loading = false;
      contents.send = (channel, payload) => contents.sent.push([channel, payload]);
      contents.isLoading = () => contents.loading;
      contents.setWindowOpenHandler = (handler) => { contents.openHandler = handler; };
      this.webContents = contents;
      created.push(this);
    }

    // Loads on the next turn, so a state sent before then waits for did-finish-load.
    loadFile(file, options) {
      this.loaded = { file, query: options?.query };
      this.webContents.loading = true;
      setImmediate(() => {
        this.webContents.loading = false;
        this.webContents.emit("did-finish-load");
      });
      return Promise.resolve();
    }

    setAlwaysOnTop(flag, level) { this.onTop = [flag, level]; }
    setVisibleOnAllWorkspaces(flag) { this.allWorkspaces = flag; }
    setIgnoreMouseEvents(flag) { this.clickThrough = flag; }
    isDestroyed() { return this.destroyed; }
    destroy() { this.destroyed = true; this.visible = false; }
    isVisible() { return this.visible; }
    showInactive() { this.visible = true; }
    hide() { this.visible = false; }
    setBounds(bounds) { this.bounds = { ...bounds }; this.boundsSet.push({ ...bounds }); }
    getBounds() { return { ...this.bounds }; }
    getContentBounds() { return { ...this.bounds }; }
    setShape(rects) { this.shapes.push(rects); }
    getNativeWindowHandle() {
      const handle = Buffer.alloc(8);
      handle.writeUInt32LE(this.handleId, 0);
      return handle;
    }
  }

  const globalShortcut = {
    calls: [],
    handlers: new Map(),
    register(key, handler) {
      this.calls.push(["register", key]);
      if (!claimEsc) return false;
      this.handlers.set(key, handler);
      return true;
    },
    unregister(key) {
      this.calls.push(["unregister", key]);
      this.handlers.delete(key);
    },
  };

  const nativeImage = {
    made: [],
    createFromBitmap(pixels, size) {
      const picture = {
        pixels: Buffer.from(pixels),
        size,
        resized: null,
        resize(next) { picture.resized = next; return { toJPEG: (quality) => Buffer.from(`jpeg ${quality} ${next.width}x${next.height}`) }; },
        toJPEG: (quality) => Buffer.from(`jpeg ${quality} ${size.width}x${size.height}`),
      };
      nativeImage.made.push(picture);
      return picture;
    },
  };

  const screen = { getPrimaryDisplay: () => ({ workArea: WORK_AREA, scaleFactor: 1 }) };
  const ipcMain = new EventEmitter();
  const overlay = (kind) => created.filter((window) => window.loaded?.query?.kind === kind).at(-1);
  return {
    BrowserWindow,
    globalShortcut,
    ipcMain,
    nativeImage,
    screen,
    created,
    setAppWindows(windows) { appWindows = windows; },
    bar: () => overlay("bar"),
    mark: () => overlay("mark"),
    // A message from the bar's page, the mark's page or anything else.
    from: (sender, message) => ipcMain.emit(CHANNEL, { sender: sender?.webContents ?? sender }, message),
  };
}

function fakeDriver({ width = 2560, height = 1440 } = {}) {
  const driver = {
    kind: "x11",
    point: { x: 10, y: 10 },
    input: [],
    closed: 0,
    extra: () => [],
    onKeys: () => {},
    async windows() {
      return [
        { id: FIREFOX, app: "firefox", appInstance: "Navigator", title: "Mail", x: 1000, y: 0, width: 1500, height: 1400, focused: true },
        ...driver.extra(),
      ];
    },
    async screen() { return { width, height }; },
    async capture(rect = { width, height }) {
      return { width: rect.width, height: rect.height, data: Buffer.alloc(rect.width * rect.height * 4, 0x80) };
    },
    async pointer() { return driver.point; },
    async move(x, y) { driver.point = { x, y }; driver.input.push(["move", x, y]); },
    async button(button, down) { driver.input.push(["button", button, down]); },
    async keys(keys) { driver.input.push(["keys", keys]); await driver.onKeys(keys); },
    async type(text) { driver.input.push(["type", text]); return [...text].length; },
    close() { driver.closed += 1; },
  };
  return driver;
}

function post(url, token, body, signal) {
  return new Promise((resolve, reject) => {
    const request = http.request(url, {
      method: "POST",
      signal,
      agent: false,
      headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
    }, (response) => {
      let data = "";
      response.on("data", (chunk) => { data += chunk; });
      response.on("end", () => resolve({ status: response.statusCode, body: JSON.parse(data) }));
    });
    request.on("error", reject);
    request.end(JSON.stringify(body));
  });
}

function nextResponseClosed(server) {
  return new Promise((resolve) => {
    server.once("request", (_, response) => response.once("close", resolve));
  });
}

async function until(check, what) {
  for (let attempt = 0; attempt < 300; attempt += 1) {
    const value = check();
    if (value) return value;
    await new Promise((resolve) => setTimeout(resolve, 10));
  }
  throw new Error(`Timed out waiting for ${what}.`);
}

// startComputerUse with the fakes, a private userData folder and a tool caller holding a
// claimed capability, as the turn's MCP server does.
async function start(t, { driver = fakeDriver(), platform = "linux", env = {}, claimEsc = true, createControl, actionLimit, phoneReady, onPhone, onInstruction, backendRequest, onVoiceState, onNeedsUser } = {}) {
  const electron = fakeElectron({ claimEsc });
  const userData = fs.mkdtempSync(path.join(os.tmpdir(), "computer-desktop-"));
  const started = await startComputerUse({
    BrowserWindow: electron.BrowserWindow,
    globalShortcut: electron.globalShortcut,
    ipcMain: electron.ipcMain,
    nativeImage: electron.nativeImage,
    screen: electron.screen,
    userData,
    dataDir: () => path.join(userData, "data"),
    platform,
    env,
    driver,
    createControl,
    actionLimit,
    ...(phoneReady ? { phoneReady } : {}),
    ...(onPhone ? { onPhone } : {}),
    ...(onInstruction ? { onInstruction } : {}),
    ...(backendRequest ? { backendRequest } : {}),
    ...(onVoiceState ? { onVoiceState } : {}),
    ...(onNeedsUser ? { onNeedsUser } : {}),
  });
  let closed = false;
  const close = () => { if (!closed) { closed = true; started.close(); } };
  // Closing writes the action log's last line, so the folder goes after it.
  t.after(() => { close(); fs.rmSync(userData, { recursive: true, force: true }); });
  const { service } = started;
  const admin = async (body) => (await post(`${service.url}/admin`, service.adminToken, body)).body;
  const filed = (await admin({ action: "grant", owner: OWNER, label: "Rem" })).capability;
  const mine = (await post(`${service.url}/claim`, filed, {})).body.capability;
  const tool = (body, signal) => post(service.url, mine, body, signal);
  // Close only this caller and wait until the server has seen the disconnect.
  const interruptible = (body) => {
    const caller = new AbortController();
    const closed = nextResponseClosed(service.server);
    const reply = tool(body, caller.signal);
    return async () => {
      caller.abort();
      await assert.rejects(reply, { code: "ABORT_ERR" });
      await closed;
    };
  };
  // Answers the next approval from the bar, as the user's click does.
  const approve = async (value = "allow") => {
    const [approval] = await until(() => started.control.status().approvals?.length && started.control.status().approvals, "an approval");
    electron.from(electron.bar(), { action: "answer", id: approval.id, value });
  };
  return { electron, driver, started, admin, tool, interruptible, approve, close, filed };
}

const move = { type: "move", x: 610, y: 320 };
const batch = (...actions) => ({ action: "act", screenshot: false, actions });

async function overlappingTurns(t) {
  const first = await start(t);
  const { admin, filed, driver, started: { service } } = first;
  const second = (await admin({ action: "grant", owner: OWNER })).capability;
  const copy = (await post(`${service.url}/claim`, second, {})).body.capability;
  const other = (request) => post(service.url, copy, request);
  const revoke = () => admin({ action: "revoke", capability: filed });
  const continueOther = async () => {
    const seen = await other({ action: "observe", screenshot: false });
    assert.deepEqual(seen.body.result.pointer, { x: driver.point.x / 2, y: driver.point.y / 2 });
    assert.equal((await other(batch(move))).body.result.done, 1);
    assert.deepEqual(driver.input.at(-1), ["move", 1220, 640]);
  };
  return { ...first, other, revoke, continueOther };
}

test("benchmark timings keep overlapping Computer approvals with their calls in start order", async (t) => {
  let clock = 100;
  const timings = createComputerTimings(() => clock);
  const { admin, tool, started } = await start(t, { createControl: timings.createControl });
  const next = (kind) => until(() => started.control.status().approvals?.find((item) => item.kind === kind), kind);
  const typing = tool(batch({ type: "key", keys: "Enter" }));
  const app = await next("app");
  clock += 10;
  await admin({ action: "answer", id: app.id, value: "allow" });
  const enter = await next("action");
  clock += 5;
  const asking = tool({ action: "ask", question: "Private question" });
  const question = await next("question");
  clock += 7;
  await admin({ action: "answer", id: question.id, value: "Private answer" });
  assert.equal((await asking).body.result.answer, "Private answer");
  const partial = timings.snapshot();
  assert.equal(partial[0].outcome, "incomplete");
  assert.equal(partial[0].approval_ms, 22);
  clock += 8;
  await admin({ action: "answer", id: enter.id, value: "deny" });
  assert.ok((await typing).body.result.stopped);
  clock += 4;
  assert.equal((await tool({ action: "ask" })).status, 400);
  const calls = timings.snapshot();
  assert.deepEqual(calls.map(({ action, outcome, gap_ms }) => [action, outcome, gap_ms]), [
    ["act", "stopped", null], ["ask", "ok", 0], ["ask", "error", 4],
  ]);
  assert.deepEqual(calls[0].approvals, [{ kind: "app", duration_ms: 10 }, { kind: "action", duration_ms: 20 }]);
  assert.deepEqual(calls[1].approvals, [{ kind: "question", duration_ms: 7 }]);
  assert.doesNotMatch(JSON.stringify(calls), /Private|Write the question/);
  timings.reset();
  assert.deepEqual(timings.snapshot(), []);
});

test("the desktop passes the Settings action limit to the session, and the stopped tool call says why", async (t) => {
  const { tool, started } = await start(t, { actionLimit: () => 2 });
  const reply = (await tool(batch(move, { ...move, x: 620 }, move))).body.result;
  assert.equal(reply.done, 2);
  assert.match(reply.stopped, /^RT Computer Use stopped after 2 actions, the action limit set in Settings\./);
  assert.equal(started.control.status().active, false);
});

test("a normally completed tool response closes without cancelling the call", async (t) => {
  const { started: { service }, tool, driver } = await start(t);
  const send = t.mock.method(driver, "move");
  const closed = nextResponseClosed(service.server);
  assert.equal((await tool(batch(move))).body.result.done, 1);
  await closed;
  const [, , active] = send.mock.calls[0].arguments;
  assert.equal(active(), true);
});

test("disconnect during the second approval withdraws Enter and leaves a question on the same grant active", async (t) => {
  const { started, admin, tool, interruptible, driver, electron, approve } = await start(t);
  const approvals = () => started.control.status().approvals;
  const disconnect = interruptible(batch({ type: "key", keys: "Enter" }, move));
  await approve();
  const enter = await until(() => approvals().find(({ kind }) => kind === "action"), "the Enter approval");
  const asking = tool({ action: "ask", question: "Continue?" });
  const question = await until(() => approvals()[1], "the independent question");
  await disconnect();
  const remaining = approvals();
  const bar = electron.bar().webContents.sent.at(-1)[1];
  const late = await admin({ action: "answer", id: enter.id, value: "allow" });
  await admin({ action: "answer", id: question.id, value: "Continue" });
  assert.equal((await asking).body.result.answer, "Continue");
  assert.deepEqual(driver.input, []);
  assert.deepEqual(remaining, [question]);
  assert.deepEqual(bar.approvals, [question]);
  assert.equal(late.answered, false);
  assert.equal((await tool(batch(move))).body.result.done, 1);
  assert.deepEqual(driver.input, [["move", 1220, 640]]);
});

test("disconnect cancels a wait and never replays the remaining input", async (t) => {
  const { started, driver, interruptible, tool, electron } = await start(t);
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const waiting = Promise.withResolvers();
  const scan = driver.windows;
  const windows = t.mock.method(driver, "windows", async () => {
    waiting.resolve();
    return scan();
  });
  const disconnect = interruptible(batch({ type: "wait", seconds: 5, until: "focus_changed", intent: "Wait for a dialog" }, move));
  await waiting.promise;
  await new Promise((resolve) => setImmediate(resolve));
  assert.match(started.control.status().status, /Wait for a dialog/);
  await disconnect();
  assert.equal(started.control.status().status, "Rem is looking at your screen.");
  assert.equal(electron.bar().webContents.sent.at(-1)[1].status, "Rem is looking at your screen.");
  const fresh = await tool(batch({ type: "move", x: 600, y: 300 }));
  const scans = windows.mock.callCount();
  t.mock.timers.tick(6000);
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(fresh.body.result.done, 1);
  assert.equal(windows.mock.callCount(), scans);
  assert.deepEqual(driver.input, [["move", 1200, 600]]);
});

test("disconnect clears only the status owned by that call", async (t) => {
  const { started, interruptible, tool } = await start(t);
  const status = () => started.control.status().status;
  const disconnect = interruptible(batch({ type: "wait", seconds: 10, intent: "Wait for a dialog" }));
  await until(() => status() === "Rem: Wait for a dialog", "the wait");
  const dropQuestion = interruptible({ action: "ask", question: "Continue?" });
  await until(() => status() === "Rem has a question.", "the question");
  await dropQuestion();
  assert.equal(status(), "Rem: Wait for a dialog");
  await tool({ action: "point", x: 100, y: 100, note: "Export" });
  await disconnect();
  assert.equal(status(), "Rem: Export");
});

for (const typing of [true, false]) {
  test(`disconnect during ${typing ? "typing" : "a held drag"} blocks new input until release is confirmed`, async (t) => {
    const { driver, interruptible, approve, other, continueOther } = await overlappingTurns(t);
    const pressed = Promise.withResolvers();
    const resumeDriver = Promise.withResolvers();
    const release = Promise.withResolvers();
    driver.type = async (text, signal) => {
      let sent = 0;
      for (const letter of text) {
        if (signal.aborted) break;
        driver.input.push(["down", letter]);
        pressed.resolve();
        await resumeDriver.promise;
        driver.input.push(["up", letter]);
        await release.promise;
        sent++;
      }
      return sent;
    };
    driver.button = async (button, down) => {
      driver.input.push(["button", button, down]);
      if (down) pressed.resolve();
      await (down ? resumeDriver : release).promise;
    };
    const action = typing ? { type: "type", text: "hello" } : { type: "drag", x: 600, y: 300, toX: 800, toY: 400 };
    const disconnect = interruptible(batch(action, move));
    await approve();
    await pressed.promise;
    await disconnect();
    resumeDriver.resolve();
    await new Promise((resolve) => setImmediate(resolve));
    const blocked = await other(batch(move));
    release.resolve();
    assert.equal(blocked.body.result.done, 0);
    await continueOther();
    const expected = typing ? [["down", "h"], ["up", "h"]] : [["move", 1200, 600], ["button", 1, true], ["button", 1, false]];
    assert.deepEqual(driver.input, [...expected, ["move", 1220, 640]]);
  });
}

test("revoking one turn removes only its approval and rejects a late Allow in the same thread", async (t) => {
  const { started, admin, tool, other, driver, electron, revoke, continueOther } = await overlappingTurns(t);
  const approvals = () => started.control.status().approvals;
  const click = tool(batch({ type: "click", x: 600, y: 300 }));
  const approval = await until(() => approvals()?.[0], "the click approval");
  const asking = other({ action: "ask", question: "Continue?" });
  const question = await until(() => approvals()[1], "the second turn's question");
  await revoke();
  const remaining = approvals();
  const late = await admin({ action: "answer", id: approval.id, value: "allow" });
  assert.deepEqual(remaining, [question]);
  assert.deepEqual(electron.bar().webContents.sent.at(-1)[1].approvals, [question]);
  assert.equal(late.answered, false);
  assert.equal((await click).body.result.done, 0);
  assert.deepEqual(driver.input, []);
  assert.equal((await admin({ action: "answer", id: question.id, value: "Continue" })).answered, true);
  assert.equal((await asking).body.result.answer, "Continue");
  await continueOther();
});

test("expiry interrupts a wait before the next action while another turn has access", async (t) => {
  t.mock.timers.enable({ apis: ["Date", "setTimeout"], now: Date.now() });
  const { started: { control, service }, driver, tool } = await start(t);
  const registry = service.capabilities;
  const filed = registry.grant({ owner: OWNER, ttlMs: 1000 });
  const grant = registry.resolve(registry.claim(filed.capability).capability);
  let reply;
  const request = batch({ type: "wait", seconds: 5 }, move);
  control.handle({ ...request, agent: OWNER }, grant).then((value) => { reply = value; });
  const advance = async (ms) => {
    t.mock.timers.tick(ms);
    await new Promise((resolve) => setImmediate(resolve));
  };
  await advance(0);
  assert.equal(reply, undefined);
  await advance(1001);
  assert.equal(reply?.result.done, 0, "the old batch ended at expiry");
  assert.match(reply.result.stopped, /turn ended/i);
  await advance(5000);
  assert.deepEqual(driver.input, []);
  assert.equal((await tool(batch(move))).body.result.done, 1);
});

test("revocation stops typing mid-word and discards later input from that turn", async (t) => {
  const { driver, tool, approve, revoke, continueOther } = await overlappingTurns(t);
  driver.type = async (text, signal) => {
    let count = 0;
    for (const letter of text) {
      if (signal.aborted) break;
      driver.input.push(letter);
      if (++count === 1) await revoke();
    }
    return count;
  };
  const typing = tool(batch({ type: "type", text: "hello" }, move));
  await approve();
  const { result } = (await typing).body;
  assert.deepEqual(driver.input, ["h"]);
  assert.equal(result.done, 0);
  assert.match(result.stopped, /1 of 5/);
  assert.ok(!result.paused);
  await continueOther();
});

test("a stalled window check after Allow cannot block another turn or revive the click", async (t) => {
  const { started, driver, tool, approve, revoke, continueOther } = await overlappingTurns(t);
  const click = tool(batch({ type: "click", x: 600, y: 300 }));
  await until(() => started.control.status().approvals?.length, "the click approval");
  const windows = driver.windows;
  const scan = Promise.withResolvers();
  driver.windows = () => {
    driver.windows = windows;
    return scan.promise;
  };
  await approve();
  await until(() => driver.windows === windows, "the second window check");
  await revoke();
  try {
    await continueOther();
  } finally {
    scan.resolve(await windows());
  }
  assert.equal((await click).body.result.done, 0);
  assert.deepEqual(driver.input, [["move", 1220, 640]]);
});

test("revoking a held drag blocks the other turn until the release finishes", async (t) => {
  const { driver, tool, other, approve, revoke, continueOther } = await overlappingTurns(t);
  const release = Promise.withResolvers();
  const button = driver.button;
  driver.button = async (number, down) => {
    await button(number, down);
    if (down) await revoke();
    else await release.promise;
  };
  const drag = tool(batch({ type: "drag", x: 600, y: 300, toX: 800, toY: 400 }, move));
  await approve();
  await until(() => driver.input.at(-1)?.[2] === false, "the button release");
  const blocked = await other(batch(move));
  release.resolve();
  assert.match(blocked.body.result.stopped, /mouse button/);
  assert.equal((await drag).body.result.done, 0);
  assert.deepEqual(driver.input, [["move", 1200, 600], ["button", 1, true], ["button", 1, false]]);
  await continueOther();
});

test("revoking a continuous drag at the bend releases there and lets the other turn continue", async (t) => {
  const { driver, tool, approve, revoke, continueOther } = await overlappingTurns(t);
  const send = driver.move;
  driver.move = async (x, y) => {
    await send(x, y);
    if (x === 1400) await revoke();
  };
  const stroke = { type: "drag", x: 600, y: 300, path: [{ x: 700, y: 400 }], toX: 800, toY: 300 };
  const drag = tool(batch(move, stroke, move));
  await approve();
  const { result } = (await drag).body;
  assert.equal(result.done, 1);
  assert.match(result.stopped, /1 of 2 drag moves.*turn ended/i);
  assert.deepEqual(driver.input, [
    ["move", 1220, 640], ["move", 1200, 600], ["button", 1, true], ["move", 1400, 800], ["button", 1, false],
  ]);
  await continueOther();
});

const topPoint = { x: 830, y: 44 };
for (const [name, action] of [
  ["click", { type: "click", ...topPoint }],
  ["drag start", { type: "drag", ...topPoint, toX: 200, toY: 400 }],
  ["drag destination", { type: "drag", x: 200, y: 400, toX: topPoint.x, toY: topPoint.y }],
]) {
  test(`the Stop bar stays clear of an approved ${name} through button release`, async (t) => {
    const electron = fakeElectron();
    const bounds = { x: 0, y: 0, width: 1280, height: 720 };
    electron.screen.getPrimaryDisplay = () => ({ bounds, workArea: bounds, scaleFactor: 1 });
    const driver = fakeDriver(bounds);
    const overlay = createOverlay({ ...electron, onAction() {}, shape: true });
    const control = createComputerControl({ driver, overlay, ownWindows: () => new Set(overlay.ids()) });
    t.after(() => { control.stop(); overlay.close(); });
    await control.handle({ agent: OWNER, action: "point", ...topPoint, shape: "arrow", note: "Notes" });
    const bar = electron.bar();
    assert.equal(bar.getBounds().y, 644);
    const intercepted = [];
    const check = (stage) => {
      const { x, y } = bar.getBounds();
      const hit = bar.shapes.at(-1).some((r) => topPoint.x >= x + r.x && topPoint.x < x + r.x + r.width
        && topPoint.y >= y + r.y && topPoint.y < y + r.y + r.height);
      if (hit) intercepted.push(stage);
    };
    let scans = 0;
    driver.windows = async () => {
      check(`scan ${++scans}`);
      return [{ ...bounds, id: 1, app: "Notes" }, { ...bar.getBounds(), id: bar.handleId, app: "Raticode" }];
    };
    const movePointer = driver.move;
    driver.move = async (x, y) => { check("move"); await movePointer(x, y); };
    const button = driver.button;
    driver.button = async (number, down) => {
      check(down ? "press" : "release");
      await button(number, down);
      if (!down && action.type === "drag") {
        // Another observation can clear the ring before X11 confirms release.
        await overlay.hideMarks();
        check("release acknowledgement");
      }
    };
    const pending = control.handle({ agent: OWNER, ...batch(action) });
    const approval = await until(() => control.status().approvals[0], "Notes approval");
    assert.equal(approval.app, "Notes");
    control.answer(approval.id, "allow");
    assert.equal((await pending).result.done, 1);
    assert.equal(scans, 2);
    assert.deepEqual(driver.input.at(-1), ["button", 1, false]);
    assert.deepEqual(intercepted, []);
    await overlay.hideMarks();
    assert.equal(bar.getBounds().y, 12);
  });
}

function timedOverlay(t, size) {
  t.mock.timers.enable({ apis: ["Date", "setInterval", "setTimeout"] });
  const electron = fakeElectron();
  const overlay = createOverlay({ ...electron, onAction() {} });
  const driver = fakeDriver(size);
  const control = createComputerControl({
    driver, overlay, encode: (image) => image,
    ownWindows: () => new Set(overlay.ids()), passThrough: () => new Set(overlay.markIds()),
  });
  t.after(() => { control.stop(); overlay.close(); });
  const advance = async (ms = 0) => {
    t.mock.timers.tick(ms);
    await new Promise((resolve) => setImmediate(resolve));
  };
  const ask = (mark, signal) => control.handle({
    agent: OWNER, label: "Rem", action: "ask", question: "Is this Export?", mark,
  }, undefined, undefined, signal);
  return { electron, driver, control, overlay, ask, advance };
}

test("a pair of teaching marks clears together on capture, replacement, expiry and Stop without input", async (t) => {
  const { electron, driver, control, advance } = timedOverlay(t, { width: 640, height: 480 });
  const point = (args) => control.handle({ agent: OWNER, action: "point", ...args });
  const marks = [{ x: 200, y: 200, label: "Width" }, { x: 320, y: 200, label: "Height", shape: "arrow" }];
  await assert.rejects(point({ marks: [marks[0], { ...marks[1], x: 640 }] }), /off the screen/);
  assert.equal(electron.mark(), undefined);
  const pair = async () => {
    await point({ marks });
    await advance();
    const window = electron.mark();
    assert.ok(window.isVisible() && window.clickThrough);
    assert.deepEqual(window.webContents.sent.at(-1)[1].marks.map((m) => m.label), ["Width", "Height"]);
    return window;
  };
  const window = await pair();
  const capture = driver.capture;
  driver.capture = () => {
    assert.equal(window.isVisible(), false);
    return capture();
  };
  const screenshot = control.handle({ agent: OWNER, action: "observe" });
  await advance();
  await advance(80);
  assert.ok((await screenshot).image);
  assert.equal(window.isVisible(), false);
  await pair();
  await advance(7000);
  await point({ x: 0, y: 0, note: "Export" });
  await advance(1000);
  const single = window.webContents.sent.at(-1)[1];
  assert.deepEqual(single.marks.map((m) => m.label), ["Export"]);
  assert.ok(window.isVisible(), "the pair's old timer cannot hide the replacement");
  await pair();
  await advance(7999);
  assert.ok(window.isVisible());
  await advance(1);
  assert.equal(window.isVisible(), false);
  await pair();
  control.stop();
  assert.equal(window.isVisible(), false);
  assert.deepEqual(driver.input, []);
});

test("a question keeps its click-through arrow past eight seconds until answered, without input", async (t) => {
  const { electron, driver, control, ask, advance } = timedOverlay(t);
  const reply = ask({ x: 400, y: 200, shape: "arrow", label: "Export" });
  await advance();
  await advance(8001);
  const mark = electron.mark();
  assert.ok(mark?.isVisible());
  assert.equal(mark.clickThrough, true);
  const target = mark.webContents.sent.at(-1)[1].marks[0];
  assert.deepEqual([target.kind, target.x, target.y, target.label], ["arrow", 800, 400, "Export"]);
  const bar = electron.bar().webContents.sent.at(-1)[1];
  assert.equal(bar.label, "Rem");
  const [question] = bar.approvals;
  assert.deepEqual(question, {
    id: question.id, kind: "question", text: "Is this Export?", app: "", choices: ["Continue", "Stop"],
  });
  assert.equal(control.answer(question.id, "Continue"), true);
  assert.equal((await reply).result.answer, "Continue");
  assert.equal(mark.isVisible(), false);
  assert.deepEqual(driver.input, []);
});

for (const ending of ["timeout", "disconnect", "Stop"]) {
  test(`a question's circle clears on ${ending}`, async (t) => {
    const { electron, control, ask, advance } = timedOverlay(t);
    const caller = new AbortController();
    const reply = ask({ x: 50, y: 50 }, caller.signal);
    await advance();
    await advance(8001);
    const mark = electron.mark();
    assert.ok(mark?.isVisible());
    assert.equal(mark.webContents.sent.at(-1)[1].marks[0].kind, "circle");
    const [{ id }] = control.status().approvals;
    if (ending === "disconnect") caller.abort();
    else if (ending === "Stop") control.stop();
    else await advance(120000);
    const { result } = await reply;
    if (ending === "timeout") assert.match(result.answer, /No answer/);
    else assert.ok(result.stopped);
    assert.equal(mark.isVisible(), false);
    assert.equal(control.answer(id, "Continue"), false);
  });
}

test("settling a question leaves a newer question mark or standalone point alone", async (t) => {
  const { electron, control, ask, advance } = timedOverlay(t);
  const first = ask({ x: 50, y: 50 });
  await advance();
  const second = ask({ x: 60, y: 60, label: "Second" });
  await advance();
  const [one, two] = control.status().approvals;
  control.answer(one.id, "Continue");
  await first;
  const mark = electron.mark();
  assert.ok(mark?.isVisible());
  assert.equal(mark.webContents.sent.at(-1)[1].marks[0].label, "Second");
  await control.handle({ agent: OWNER, action: "point", x: 70, y: 70, note: "Third" });
  control.answer(two.id, "Continue");
  await second;
  assert.ok(mark.isVisible());
  assert.equal(mark.webContents.sent.at(-1)[1].marks[0].label, "Third");
  await advance(8000);
  assert.equal(mark.isVisible(), false);
});

test("overlapping screenshots hide a pending question mark, mask the bar and restore only a live mark", async (t) => {
  const { electron, control, driver, ask, advance } = timedOverlay(t);
  const reply = ask({ x: 400, y: 200 });
  await advance();
  const mark = electron.mark();
  assert.ok(mark?.isVisible());
  const bar = electron.bar();
  driver.extra = () => [bar, mark].map((win) => ({ id: win.handleId, app: "electron", ...win.getBounds() }));
  const capture = driver.capture;
  const held = Promise.withResolvers();
  let count = 0;
  driver.capture = async () => {
    assert.equal(mark.isVisible(), false);
    if (++count === 1) await held.promise;
    return capture();
  };
  const observe = () => control.handle({ agent: OWNER, action: "observe" });
  const first = observe();
  await advance();
  await advance(80);
  const { image, result } = await observe();
  assert.equal(count, 2);
  assert.equal(mark.isVisible(), false);
  assert.deepEqual(result.windows.map((win) => win.app), ["Raticode", "firefox"]);
  const { x, y } = bar.getBounds();
  assert.equal(image.data[(y * image.width + x) * 4], 0x2a);
  held.resolve();
  await first;
  assert.ok(mark.isVisible());
  const last = observe();
  await advance();
  assert.equal(mark.isVisible(), false);
  control.answer(control.status().approvals[0].id, "Continue");
  await advance(80);
  await Promise.all([reply, last]);
  assert.equal(mark.isVisible(), false);
});

test("an invalid mark opens no question and leaves the existing mark alone", async (t) => {
  const { electron, control, ask, advance } = timedOverlay(t);
  const pending = ask({ x: 50, y: 50 });
  await advance();
  const [question] = control.status().approvals;
  await assert.rejects(ask({ x: 0 }), /numeric/);
  await assert.rejects(ask({ x: 1280, y: 0 }), /off the screen/);
  await assert.rejects(ask({ x: 0, y: 0, regionRef: "stale" }), /close-up/);
  assert.deepEqual(control.status().approvals, [question]);
  assert.ok(electron.mark().isVisible());
  control.answer(question.id, "Continue");
  await pending;
});

test("a paired phone can answer a question pointing into a close-up without receiving the mark", async (t) => {
  const { electron, tool, admin, driver, started } = await start(t);
  const region = { x: 250, y: 100, width: 200, height: 200 };
  const { regionRef } = (await tool({ action: "observe", region })).body.result;
  const mark = { x: 101, y: 52, regionRef, label: "Export" };
  const choices = ["Yes", "No"];
  const reply = tool({ action: "ask", question: "Export?", choices, mark });
  await until(() => started.control.status().approvals?.length, "the marked question");
  const { approvals: [question], label } = await admin({ action: "status" });
  assert.equal(label, "Rem");
  assert.deepEqual(question, { id: question.id, kind: "question", app: "", text: "Export?", choices });
  const target = await until(() => electron.mark()?.webContents.sent.at(-1)?.[1].marks[0], "the close-up mark");
  assert.deepEqual([target.x, target.y, target.label], [601, 252, "Export"]);
  assert.equal((await admin({ action: "answer", id: question.id, value: "No" })).answered, true);
  assert.deepEqual((await reply).body.result, { answer: "No" });
  assert.equal(electron.mark().isVisible(), false);
  assert.deepEqual(driver.input, []);
});

test("asking without a mark skips the display lookup and keeps the phone's answer choices", async (t) => {
  const { electron, tool, admin, driver, started } = await start(t);
  driver.screen = () => assert.fail("a plain question needs no screen coordinates");
  const choices = ["Yes", "No"];
  const reply = tool({ action: "ask", question: "Export?", choices });
  const question = await until(() => started.control.status().approvals?.[0], "the question");
  assert.equal(electron.mark(), undefined);
  assert.deepEqual(question.choices, choices);
  assert.equal((await admin({ action: "answer", id: question.id, value: "Yes" })).answered, true);
  assert.deepEqual((await reply).body.result, { answer: "Yes" });
  assert.deepEqual(driver.input, []);
});

async function markedMove(t, screenshot = true) {
  const { electron, driver, control, advance } = timedOverlay(t, { width: 640, height: 480 });
  const captures = [];
  const capture = driver.capture;
  driver.capture = () => {
    captures.push({ at: Date.now(), visible: electron.mark().isVisible() });
    return capture();
  };
  const reply = control.handle({ agent: OWNER, action: "act", screenshot, actions: [{ type: "move", x: 160, y: 200 }] });
  await advance(0);
  assert.deepEqual(driver.input, [["move", 160, 200]]);
  const mark = electron.mark();
  await advance(0); // The fake window finishes loading on the next turn.
  assert.equal(mark.webContents.sent.at(-1)[1].marks[0].kind, "pointer");
  assert.ok(mark.isVisible());
  return { control, driver, mark, captures, advance, reply };
}

test("a visible pointer disappears during settling and capture starts at 150 ms", async (t) => {
  const { mark, captures, advance, reply } = await markedMove(t);
  await advance(69);
  assert.ok(mark.isVisible(), "the user sees the pointer");
  await advance(1);
  assert.equal(mark.isVisible(), false, "the display has 80 ms to clear the ring");
  await advance(79);
  assert.deepEqual(captures, []);
  await advance(1);
  assert.deepEqual(captures, [{ at: 150, visible: false }]);
  assert.equal((await reply).result.done, 1);
});

test("a late pointer hide still gets 80 ms before any observation captures", async (t) => {
  const { control, captures, advance, reply } = await markedMove(t);
  await advance(110);
  const other = control.handle({ agent: OWNER, action: "observe" });
  await advance(40);
  await advance(39);
  assert.deepEqual(captures, []);
  await advance(1);
  assert.deepEqual(captures, Array(2).fill({ at: 190, visible: false }));
  await Promise.all([reply, other]);
});

test("a teaching mark replaces the pending pointer hide until the screenshot", async (t) => {
  const { control, mark, captures, advance, reply } = await markedMove(t);
  await advance(40);
  await control.handle({ agent: OWNER, action: "point", x: 80, y: 90, note: "Here" });
  await advance(109);
  assert.ok(mark.isVisible());
  await advance(1);
  assert.equal(mark.isVisible(), false);
  await advance(80);
  assert.deepEqual(captures, [{ at: 230, visible: false }]);
  await reply;
});

test("a mark drawn during a delayed hide cannot leak into the screenshot", async (t) => {
  const { control, captures, advance, reply } = await markedMove(t);
  await advance(110);
  await advance(40);
  await control.handle({ agent: OWNER, action: "point", x: 80, y: 90, note: "Here" });
  await advance(40);
  assert.deepEqual(captures, []);
  await advance(80);
  assert.deepEqual(captures, [{ at: 270, visible: false }]);
  await reply;
});

test("a mark drawn while reading pixels discards the frame and refreshes the masks", async (t) => {
  const { control, driver, advance, captures, reply } = await markedMove(t);
  const capture = driver.capture;
  driver.capture = async () => {
    driver.capture = capture;
    const frame = await capture();
    await control.handle({ agent: OWNER, action: "point", x: 80, y: 90, note: "Here" });
    driver.extra = () => [{ id: 99, app: "Konsole", x: 0, y: 0, width: 20, height: 20 }];
    return frame;
  };
  await advance(70);
  await advance(80);
  await advance(80);
  assert.deepEqual(captures.map(({ at }) => at), [150, 230]);
  assert.equal((await reply).image.data[0], 0x2a);
});

for (const phase of ["hideMarks", "capture"]) {
  test(`teaching marks changing during ${phase} stop after three retries without repeating the move`, async (t) => {
    const { control, driver, overlay, advance } = timedOverlay(t, { width: 640, height: 480 });
    const observe = { action: "observe", agent: OWNER, imageOnChange: true };
    assert.ok((await control.handle(observe)).image);
    const point = () => control.handle({ action: "point", agent: OWNER, x: 80, y: 90 });
    const hide = t.mock.method(overlay, "hideMarks");
    const capture = driver.capture;
    let captures = 0;
    driver.capture = async () => {
      const frame = await capture();
      frame.data[0] = 0;
      captures++;
      if (phase === "capture" && captures <= 4) await point();
      return frame;
    };
    const reply = control.handle({ action: "act", agent: OWNER, actions: [{ type: "move", x: 160, y: 200 }] });
    await advance();
    await point(); // Replace the pointer so the first hide starts at screenshot time.
    await advance(150);
    for (let attempt = 0; attempt < 4; attempt++) {
      if (phase === "hideMarks") await point();
      await advance(80);
    }
    // Let a stray fifth attempt finish so an unbounded retry fails by count.
    await advance(80);
    const { result, image } = await reply;
    assert.equal(hide.mock.callCount(), 4);
    assert.equal(captures, phase === "capture" ? 4 : 0);
    assert.equal(result.done, 1);
    assert.deepEqual(driver.input, [["move", 160, 200]]);
    assert.match(result.observationError, /teaching marks kept changing/i);
    assert.equal(image, undefined);
    driver.capture = capture;
    const next = control.handle(observe);
    await advance();
    await advance(80);
    assert.equal((await next).result.imageUnchanged, true);
  });
}

for (const ending of ["resize", "disconnect"]) {
  test(`a pending question mark returns after ${ending} on the last screenshot retry`, async (t) => {
    const { control, driver, electron, ask, advance } = timedOverlay(t, { width: 640, height: 480 });
    const caller = new AbortController();
    const capture = driver.capture;
    const firstCapture = Promise.withResolvers();
    let captures = 0;
    driver.capture = async () => {
      captures++;
      if (captures === 1) return firstCapture.promise;
      assert.equal(electron.mark().isVisible(), false);
      if (captures === 4 && ending === "disconnect") caller.abort();
      else driver.screenVersion = captures;
      return capture();
    };
    const reply = control.handle({ action: "observe", agent: OWNER }, undefined, undefined, caller.signal);
    const checked = ending === "resize" ? assert.rejects(reply, /display kept changing/i) : reply;
    await advance();
    const question = ask({ x: 50, y: 50 });
    await advance();
    assert.ok(electron.mark().isVisible());
    firstCapture.resolve(await capture());
    await advance();
    await advance(80);
    const observation = await checked;
    if (ending === "disconnect") assert.match(observation.result.stopped, /disconnected/);
    assert.equal(captures, 4);
    assert.ok(electron.mark().isVisible());
    control.answer(control.status().approvals[0].id, "Continue");
    await question;
    assert.equal(electron.mark().isVisible(), false);
  });
}

test("without a screenshot the pointer keeps its normal lifetime", async (t) => {
  const { mark, captures, advance, reply } = await markedMove(t, false);
  assert.equal((await reply).result.done, 1);
  await advance(899);
  assert.ok(mark.isVisible());
  await advance(1);
  assert.equal(mark.isVisible(), false);
  assert.deepEqual(captures, []);
});

test("image on change keeps overlapping grants for one thread separate", async (t) => {
  const { started, admin, tool, electron } = await start(t, { driver: fakeDriver({ width: 64, height: 32 }) });
  const observe = { action: "observe", imageOnChange: true };
  assert.ok((await tool(observe)).body.image);
  const { url } = started.service;
  const filed = (await admin({ action: "grant", owner: OWNER })).capability;
  const other = (await post(`${url}/claim`, filed, {})).body.capability;
  assert.ok((await post(url, other, observe)).body.image);
  assert.equal((await post(url, other, observe)).body.result.imageUnchanged, true);
  await admin({ action: "revoke", capability: filed });
  assert.equal((await tool(observe)).body.result.imageUnchanged, true);
  assert.equal(electron.nativeImage.made.length, 2);
});

for (const failure of ["window scan", "capture", "JPEG encoding"]) {
  test(`a failed ${failure} after a click reports the click and keeps the last delivered screenshot`, async (t) => {
    const { driver, electron, tool, approve } = await start(t, { driver: fakeDriver({ width: 1280, height: 64 }) });
    const observe = { action: "observe", imageOnChange: true };
    assert.ok((await tool(observe)).body.image);

    const { windows, capture } = driver;
    const { createFromBitmap } = electron.nativeImage;
    const fail = () => { throw new Error(`${failure} failed`); };
    const changed = async () => {
      const image = await capture();
      image.data[0] = 0;
      return image;
    };
    // Let the target checks finish before failing the observation.
    if (failure === "window scan") driver.windows = () => driver.input.length ? fail() : windows();
    driver.capture = failure === "capture" ? fail : changed;
    if (failure === "JPEG encoding") electron.nativeImage.createFromBitmap = () => ({ toJPEG: fail });

    const actions = [{ type: "click", x: 1100, y: 20, intent: "open the message" }];
    const [reply] = await Promise.all([tool({ action: "act", actions, imageOnChange: true }), approve()]);
    assert.equal(reply.status, 200);
    assert.equal(reply.body.result.done, 1);
    assert.equal(reply.body.result.observationError, `${failure} failed`);
    assert.match(reply.body.result.message, /computer_observe.*before retrying/);
    assert.equal(reply.body.image, undefined);
    assert.equal(reply.body.result.imageUnchanged, undefined);
    assert.deepEqual(driver.input, [["move", 1100, 20], ["button", 1, true], ["button", 1, false]]);
    assert.deepEqual(await tool(observe), { status: 400, body: { error: `${failure} failed` } });

    driver.windows = windows;
    driver.capture = capture;
    electron.nativeImage.createFromBitmap = createFromBitmap;
    assert.equal((await tool(observe)).body.result.imageUnchanged, true);
    driver.capture = changed;
    assert.ok((await tool(observe)).body.image, "the failed observation never delivered the changed pixels");
  });
}

test("an empty JPEG is an observation error and does not count as a delivered image", async (t) => {
  const { electron, tool } = await start(t, { driver: fakeDriver({ width: 64, height: 32 }) });
  const { createFromBitmap } = electron.nativeImage;
  electron.nativeImage.createFromBitmap = () => ({ toJPEG: () => Buffer.alloc(0) });
  const observe = { action: "observe", imageOnChange: true };
  const reply = await tool(observe);
  assert.equal(reply.status, 400);
  assert.match(reply.body.error, /empty image/);
  electron.nativeImage.createFromBitmap = createFromBitmap;
  assert.ok((await tool(observe)).body.image);
});

test("Stop during a failed keyboard acknowledgement returns progress and the driver error without inviting a retry", async (t) => {
  const { driver, tool, started, approve } = await start(t);
  driver.onKeys = () => {
    started.control.stop();
    throw new Error("X11 sync failed");
  };
  const [reply] = await Promise.all([tool(batch(move, { type: "key", keys: "ctrl+t" }, move)), approve()]);
  assert.equal(reply.status, 200);
  const { result } = reply.body;
  assert.equal(result.done, 1);
  assert.equal(result.driverError, "X11 sync failed");
  assert.match(result.stopped, /action 2 \(key\).*uncertain.*user stopped Rem/i);
  assert.doesNotMatch(result.stopped, /retry|computer_observe/i);
  assert.deepEqual(driver.input, [["move", 1220, 640], ["keys", "ctrl+t"]]);
});

test("Stop during a failed capture keeps the action count without asking Rem to retry", async (t) => {
  const { driver, tool, started } = await start(t);
  driver.capture = async () => {
    started.control.stop();
    throw new Error("Capture failed");
  };
  const reply = await tool({ action: "act", actions: [{ type: "move", x: 20, y: 10 }] });
  assert.equal(reply.status, 200);
  assert.deepEqual(reply.body.result, { done: 1, stopped: "The user stopped Rem.", observationError: "Capture failed" });
});

test("revocation during a failed capture keeps the completed move and leaves the other turn active", async (t) => {
  const { driver, tool, started, filed, continueOther } = await overlappingTurns(t);
  driver.capture = async () => {
    started.service.capabilities.revoke(filed);
    throw new Error("Capture failed");
  };
  const reply = await tool({ action: "act", actions: [move] });
  assert.equal(reply.status, 200);
  assert.equal(reply.body.result.done, 1);
  assert.match(reply.body.result.stopped, /turn ended/i);
  assert.equal(reply.body.result.observationError, "Capture failed");
  assert.equal(reply.body.result.message, undefined, "the ended turn must not retry");
  await continueOther();
});

test("a failed observation keeps the completed count and the reason typing stopped mid-word", async (t) => {
  const { driver, tool, approve } = await start(t);
  const type = driver.type;
  driver.type = async (text) => {
    driver.windows = async () => [{ id: 2, app: "Slack", focused: true }];
    return type(text);
  };
  driver.capture = async () => { throw new Error("Capture failed"); };
  const actions = [
    { type: "click", x: 600, y: 300, intent: "focus the reply box" },
    { type: "type", text: "x".repeat(65), intent: "type a reply" },
  ];
  const [reply] = await Promise.all([tool({ action: "act", actions }), approve()]);
  assert.equal(reply.status, 200);
  assert.equal(reply.body.result.done, 1);
  assert.match(reply.body.result.stopped, /Focus moved to Slack.*stopped after 64 of 65 characters/);
  assert.equal(reply.body.result.observationError, "Capture failed");
  assert.equal(reply.body.image, undefined);
});

test("image on change keeps the last delivered screenshot when a replacement disconnects", async (t) => {
  const { started, driver, tool } = await start(t, { driver: fakeDriver({ width: 64, height: 32 }) });
  const observe = { action: "observe", imageOnChange: true };
  const first = await tool(observe);
  assert.ok(first.body.image);
  assert.deepEqual(Object.keys(first.body).sort(), ["image", "result"], "the digest stays on the desktop");

  const original = driver.capture;
  const replacement = async () => {
    const image = await original();
    image.data[0] = 0;
    return image;
  };
  driver.capture = async () => {
    started.service.server.closeAllConnections();
    return replacement();
  };
  await assert.rejects(tool({
    action: "act", actions: [{ type: "move", x: 20, y: 10 }], imageOnChange: true,
  }), { code: "ECONNRESET" });

  driver.capture = original;
  assert.equal((await tool(observe)).body.result.imageUnchanged, true, "the previous image still matches");
  driver.capture = replacement;
  assert.ok((await tool(observe)).body.image, "retry sends the missing replacement");
  assert.equal((await tool(observe)).body.result.imageUnchanged, true);
});

test("only the bar can pause, stop, resume or answer; the mark window and other senders can't", async (t) => {
  const { electron, driver, started, tool } = await start(t);
  const { control } = started;
  assert.equal((await tool({ action: "observe", screenshot: false })).status, 200);
  assert.equal((await tool({ action: "point", x: 500, y: 300, note: "Here" })).status, 200);
  const bar = electron.bar();
  const mark = electron.mark();
  assert.ok(bar && mark, "the session opened the bar and pointing opened the mark");
  const strangers = [mark, { id: "another page" }, null];

  // An approval waits; only the bar's answer settles it.
  const acting = tool({ action: "act", screenshot: false, actions: [{ type: "click", x: 600, y: 300, intent: "open the message" }] });
  const [approval] = await until(() => control.status().approvals?.length && control.status().approvals, "the app approval");
  for (const sender of strangers) electron.from(sender, { action: "answer", id: approval.id, value: "allow" });
  electron.from(bar, null);
  electron.from(bar, "answer");
  await new Promise((resolve) => setTimeout(resolve, 30));
  assert.equal(control.status().approvals.length, 1, "nothing but the bar answered");
  assert.deepEqual(driver.input, []);
  driver.point = { x: 1080, y: 120 };
  await new Promise(resolve => setTimeout(resolve, 200));
  assert.equal(control.status().paused, false, "motion toward Allow belongs to the prompt");
  electron.from(bar, { action: "answer", id: approval.id, value: "allow" });
  const acted = await acting;
  assert.equal(acted.status, 200);
  assert.equal(acted.body.result.done, 1);
  assert.deepEqual(driver.input, [["move", 1200, 600], ["button", 1, true], ["button", 1, false]]);

  // Moving the mouse doesn't pause Rem; only the bar's Pause does, and only its Resume gives
  // Rem the computer back.
  driver.point = { x: 1400, y: 900 };
  await new Promise(resolve => setTimeout(resolve, 200));
  assert.equal(control.status().paused, false, "moving the mouse doesn't pause Rem");
  for (const sender of strangers) electron.from(sender, { action: "pause" });
  assert.equal(control.status().paused, false, "nothing but the bar paused Rem");
  electron.from(bar, { action: "pause" });
  assert.equal(control.status().paused, true);
  for (const sender of strangers) electron.from(sender, { action: "resume" });
  assert.equal(control.status().paused, true);
  electron.from(bar, { action: "resume" });
  assert.equal(control.status().paused, false);

  // Only the bar's Stop ends the session and the turn's access.
  for (const sender of strangers) electron.from(sender, { action: "stop" });
  assert.equal(control.status().active, true);
  electron.from(bar, { action: "stop" });
  assert.equal(control.status().active, false);
  assert.equal(bar.isDestroyed(), true, "the bar goes away with the session");
  const after = await tool({ action: "observe", screenshot: false });
  assert.equal(after.status, 403);
  assert.match(after.body.error, /access ended/);
});

test("the bar and mark windows are click-safe overlays shaped to what they draw", async (t) => {
  const { electron, tool } = await start(t);
  await tool({ action: "observe", screenshot: false });
  const bar = electron.bar();
  assert.equal(bar.options.focusable, false);
  assert.equal(bar.options.webPreferences.sandbox, true);
  assert.equal(bar.options.webPreferences.nodeIntegration, false);
  assert.deepEqual(bar.onTop, [true, "screen-saver"]);
  assert.deepEqual(bar.webContents.openHandler(), { action: "deny" });
  let prevented = false;
  bar.webContents.emit("will-navigate", { preventDefault: () => { prevented = true; } });
  assert.equal(prevented, true, "the bar never navigates away from its page");
  // Centred near the top of the work area, sized for the plain bar until the page lays out.
  assert.deepEqual(bar.getBounds(), { x: 730, y: 36, width: 460, height: 64 });
  assert.deepEqual(bar.shapes.at(-1), barShape({ card: { x: 4, y: 4, width: 452, height: 56 }, width: 460, height: 64 }));
  await until(() => bar.webContents.sent.length, "the bar's first state after its page loads");
  assert.equal(bar.webContents.sent[0][0], "gofer:computer-overlay-state");
  assert.equal(bar.isVisible(), true);

  // A card taller than the most the bar may cover is capped at 440: room for a long
  // Markdown message with the queue open.
  const tall = { x: 4, y: 4, width: 452, height: 900 };
  electron.from(bar, { action: "layout", boxes: { card: tall } });
  assert.equal(bar.getBounds().height, 440);
  assert.deepEqual(bar.shapes.at(-1), barShape({ card: tall, width: 460, height: 440 }));
  // A small card still gets the plain bar's height; the window is cut to the card.
  const small = { x: 4, y: 4, width: 452, height: 30 };
  electron.from(bar, { action: "layout", boxes: { card: small } });
  assert.equal(bar.getBounds().height, 64);
  assert.deepEqual(bar.shapes.at(-1), barShape({ card: small, width: 460, height: 64 }));
  const moves = bar.boundsSet.length;
  electron.from(bar, { action: "layout", boxes: { card: { ...small, height: 40 } } });
  assert.equal(bar.boundsSet.length, moves, "an unchanged height doesn't move the bar");
  // No card, or a layout from any other page, changes nothing.
  const shaped = bar.shapes.length;
  electron.from(bar, { action: "layout", boxes: "nonsense" });
  electron.from({ id: "another page" }, { action: "layout", boxes: { card: tall } });
  assert.equal(bar.shapes.length, shaped);
  assert.equal(bar.getBounds().height, 64);

  // The mark: click-through, centred on the point, the ring alone until the page lays out.
  await tool({ action: "point", x: 500, y: 300, note: "Click here" });
  const mark = electron.mark();
  assert.equal(mark.clickThrough, true);
  assert.deepEqual(mark.getBounds(), { x: 964, y: 564, width: 320, height: 72 });
  assert.deepEqual(mark.shapes.at(-1), markShape({ size: 72, ringWidth: 4, width: 320, height: 72 }));
  const label = { x: 76, y: 20, width: 120, height: 32 };
  electron.from(mark, { action: "layout", boxes: { labels: [label] } });
  assert.deepEqual(mark.shapes.at(-1), markShape({ size: 72, ringWidth: 4, label, width: 320, height: 72 }));
  assert.equal(bar.shapes.length, shaped, "the mark's layout never shapes the bar");
  await until(() => mark.webContents.sent.length, "the mark's state after its page loads");
  assert.equal(mark.webContents.sent[0][1].marks[0].label, "Click here");
});

test("an unsupported desktop says why in its status and in every tool call", async (t) => {
  const { reason } = driverSupport({ platform: "linux", env: {} });
  assert.match(reason, /needs X11/);
  const { electron, started, admin, tool } = await start(t, { driver: null, platform: "linux", env: { WAYLAND_DISPLAY: "wayland-0" } });
  assert.equal(started.control, null);
  assert.deepEqual(await admin({ action: "status" }), { support: "unsupported", reason, active: false });
  assert.deepEqual(await admin({ action: "answer", id: "a1", value: "allow" }), { answered: false });
  assert.deepEqual(await admin({ action: "stop" }), { stopped: false });
  assert.deepEqual(await admin({ action: "resume" }), { resumed: false });
  const called = await tool({ action: "observe" });
  assert.deepEqual([called.status, called.body.error], [400, reason]);
  // Nothing to stop: a stray message is harmless and no window opened.
  electron.from({ id: "another page" }, { action: "stop" });
  assert.deepEqual(electron.created, []);

  const other = await start(t, { driver: null, platform: "freebsd", env: {} });
  assert.match((await other.admin({ action: "status" })).reason, /isn't available on freebsd/);
  assert.equal(other.electron.bar(), undefined);

  // Windows has a driver too; its helper starts only when Rem first uses it.
  const windows = await start(t, { driver: null, platform: "win32", env: {} });
  const onWindows = await windows.admin({ action: "status" });
  assert.deepEqual([onWindows.support, onWindows.reason, onWindows.active], ["windows", "", false]);
  assert.ok(windows.started.control);

  // macOS has a driver; it asks for its permissions when Rem first uses it.
  const mac = await start(t, { driver: null, platform: "darwin", env: {} });
  const status = await mac.admin({ action: "status" });
  assert.deepEqual([status.support, status.reason, status.active], ["macos", "", false]);
  assert.ok(mac.started.control);
});

test("a supported desktop gets the X11 driver without connecting to it yet", () => {
  const { support, driver } = desktopDriver({ platform: "linux", env: { DISPLAY: ":99" } });
  assert.equal(support.kind, "x11");
  assert.equal(driver.kind, "x11");
  driver.close();
  assert.deepEqual(desktopDriver({ platform: "freebsd", env: {} }), { support: driverSupport({ platform: "freebsd", env: {} }), driver: null });
});

test("Windows gets the Windows driver, which builds and starts its helper only when first used", () => {
  const { support, driver } = desktopDriver({ platform: "win32", env: {}, userData: "C:\\Users\\me\\AppData\\Roaming\\Raticode" });
  assert.deepEqual(support, { kind: "windows" });
  assert.equal(driver.kind, "windows");
  // Nothing has started: no screen to compare against yet.
  assert.equal(driver.screenVersion, null);
  driver.close();
  assert.match(driverSupport({ platform: "freebsd" }).reason, /runs on Windows, on macOS and on Linux with X11/);
});

test("only native KDE offers remembered access and forgetting stops live voice and revokes the grant", { skip: process.platform !== "linux" }, async t => {
  const env = { DISPLAY: ":99", XDG_SESSION_TYPE: "wayland", XDG_CURRENT_DESKTOP: "KDE" };
  const { started, tool } = await start(t, { driver: null, env });
  assert.deepEqual(started.kdeConsent.status(), { enabled: false, saved: false });
  await started.kdeConsent.set(true);
  started.control.liveVoice("start", "voice", OWNER);
  assert.ok(started.control.status().active);
  await started.kdeConsent.set(false);
  assert.equal(started.control.status().active, false);
  assert.equal(started.kdeConsent.status().enabled, false);
  assert.notEqual((await tool({ action: "observe", screenshot: false })).status, 200);
  for (const change of [{ XDG_CURRENT_DESKTOP: "GNOME" }, { XDG_SESSION_TYPE: "x11" }]) {
    const other = await start(t, { driver: null, env: { ...env, ...change } });
    assert.equal(other.started.kdeConsent, undefined);
  }
});

test("Raticode's own windows and the overlay are hidden from Rem, and the mark is left out", async (t) => {
  const driver = fakeDriver();
  const { electron, tool } = await start(t, { driver });
  const main = new electron.BrowserWindow({ title: "Raticode", width: 900, height: 600 });
  const gone = new electron.BrowserWindow({ title: "closing" });
  gone.getNativeWindowHandle = () => { throw new Error("Object has been destroyed"); };
  const short = new electron.BrowserWindow({ title: "no handle" });
  short.getNativeWindowHandle = () => Buffer.alloc(2);
  electron.setAppWindows([main, gone, short]);
  await tool({ action: "point", x: 100, y: 100 });
  const bar = electron.bar();
  const mark = electron.mark();
  driver.extra = () => [
    { id: main.handleId, app: "electron", title: "Raticode", x: 0, y: 800, width: 900, height: 600 },
    { id: bar.handleId, app: "electron", title: "RT Computer Use", x: 1460, y: 36, width: 460, height: 64 },
    { id: mark.handleId, app: "electron", title: "RT Computer Use mark", x: 164, y: 164, width: 72, height: 72 },
    // A window that read as 0 isn't Raticode's just because a handle couldn't be read.
    { id: 0, app: "gimp", title: "Picture", x: 0, y: 0, width: 400, height: 400 },
  ];
  const seen = await tool({ action: "observe" });
  assert.equal(seen.status, 200);
  assert.deepEqual(seen.body.result.windows.map((window) => [window.app, window.title, window.controllable]), [
    ["gimp", "Picture", true],
    ["Raticode", "(hidden)", false],
    ["Raticode", "(hidden)", false],
    ["firefox", "Mail", true],
  ]);
  assert.equal(mark.isVisible(), false, "the mark is off the screen before the capture");

  // The picture Rem gets: Raticode blacked out, every pixel opaque, sized down to 1280.
  const [picture] = electron.nativeImage.made;
  assert.deepEqual(picture.size, { width: 2560, height: 1440 });
  assert.deepEqual(picture.resized, { width: 1280, height: 720, quality: "good" });
  const at = (x, y) => [...picture.pixels.subarray((y * 2560 + x) * 4, (y * 2560 + x) * 4 + 4)];
  assert.deepEqual(at(10, 900), [0x2a, 0x2a, 0x2a, 255], "the main window is covered");
  assert.deepEqual(at(1500, 50), [0x2a, 0x2a, 0x2a, 255], "the bar is covered");
  assert.deepEqual(at(1200, 500), [0x80, 0x80, 0x80, 255], "firefox stays");
  assert.equal(seen.body.image.mimeType, "image/jpeg");
  assert.equal(Buffer.from(seen.body.image.data, "base64").toString(), "jpeg 75 1280x720");
});

for (const event of ["Stop", "disconnect"]) {
  test(`${event} interrupts 4K JPEG preparation before bitmap creation and keeps completed actions`, async (t) => {
    const driver = fakeDriver({ width: 3840, height: 2160 });
    const { nativeImage } = fakeElectron();
    const jpeg = jpegEncoder(nativeImage);
    const encode = t.mock.fn(jpeg);
    const control = createComputerControl({ driver, encode, setWatch: () => {} });
    t.after(() => control.stop());
    const observe = { agent: OWNER, action: "observe", imageOnChange: true };
    assert.ok((await control.handle(observe)).image);
    assert.equal(nativeImage.made.length, 1);

    const { capture } = driver;
    const replacement = await capture();
    replacement.data[0] = 0;
    driver.capture = async () => replacement;
    const caller = new AbortController();
    // Queue only at encoder entry so a yield during masking or hashing can't pass this test.
    encode.mock.mockImplementationOnce((...args) => {
      setImmediate(() => event === "Stop" ? control.stop() : caller.abort());
      return jpeg(...args);
    });
    const copying = t.mock.method(replacement.data, "copy");
    const delivered = t.mock.fn();
    const reply = await control.handle({ ...observe, action: "act", actions: [move] }, undefined, delivered, caller.signal);
    const copied = copying.mock.calls.reduce((bytes, call) => bytes + call.result, 0);
    copying.mock.restore();
    assert.equal(nativeImage.made.length, 1, "only the first image reached nativeImage");
    assert.ok(copied > 0 && copied <= 1024 * 1024, `copied ${copied} bytes before handling the event`);
    assert.equal(reply.result.done, 1);
    assert.match(reply.result.stopped, event === "Stop" ? /user stopped/ : /disconnected/);
    assert.equal(reply.result.observationError, undefined);
    assert.equal(reply.result.imageUnchanged, undefined);
    assert.equal(reply.image, undefined);
    assert.equal(delivered.mock.callCount(), 0);
    assert.equal(replacement.data[3], 0x80);
    if (event === "disconnect") {
      driver.capture = capture;
      assert.equal((await control.handle(observe)).result.imageUnchanged, true);
      driver.capture = async () => replacement;
      assert.ok((await control.handle(observe)).image, "the cancelled replacement still needs delivery");
      assert.equal((await control.handle(observe)).result.imageUnchanged, true);
    }
    assert.deepEqual(driver.input, [["move", 1830, 960]]);
  });
}

test("a resize during the last JPEG chunk retries the screenshot before creating a bitmap", async (t) => {
  const driver = fakeDriver({ width: 1920, height: 1080 });
  const { nativeImage } = fakeElectron();
  const control = createComputerControl({ driver, encode: jpegEncoder(nativeImage), setWatch: () => {} });
  t.after(() => control.stop());
  const frame = await driver.capture();
  const { copy } = frame.data;
  const resized = { width: 1280, height: 720 };
  t.mock.method(frame.data, "copy", function (target, offset, start, end) {
    if (end === this.length) setImmediate(() => {
      driver.screenVersion = 1;
      driver.screen = async () => resized;
    });
    return copy.call(this, target, offset, start, end);
  });
  const { capture } = driver;
  driver.capture = async () => driver.screenVersion ? capture(resized) : frame;
  const reply = await control.handle({ agent: OWNER, action: "act", actions: [move] });
  assert.equal(reply.result.done, 1);
  assert.equal(driver.input.length, 1);
  assert.deepEqual(nativeImage.made.map((picture) => picture.size), [resized]);
  assert.ok(reply.image);
});

test("jpegEncoder preserves the masked 4K source and makes the entire private bitmap opaque", async () => {
  const size = { width: 3840, height: 2160 };
  const length = size.width * size.height * 4;
  const source = Buffer.alloc(length, Buffer.from([1, 2, 3, 4, 42, 42, 42, 42]));
  const data = Buffer.from(source);
  const { nativeImage } = fakeElectron();
  const image = await jpegEncoder(nativeImage)({ ...size, data }, { width: 1280, height: 720 });
  assert.ok(data.equals(source));
  const [picture] = nativeImage.made;
  assert.ok(picture.pixels.equals(Buffer.alloc(length, Buffer.from([1, 2, 3, 255, 42, 42, 42, 255]))));
  assert.deepEqual(picture.size, size);
  assert.deepEqual(picture.resized, { width: 1280, height: 720, quality: "good" });
  assert.deepEqual(image, { data: Buffer.from("jpeg 75 1280x720").toString("base64"), mimeType: "image/jpeg" });
});

test("jpegEncoder makes every pixel opaque and resizes only when the size differs", async () => {
  const made = [];
  const nativeImage = {
    createFromBitmap(pixels, size) {
      const picture = {
        pixels,
        size,
        resized: null,
        resize(next) { picture.resized = next; return { toJPEG: (quality) => Buffer.from(`small ${quality}`) }; },
        toJPEG: (quality) => Buffer.from(`full ${quality}`),
      };
      made.push(picture);
      return picture;
    },
  };
  const encode = jpegEncoder(nativeImage);
  const reply = Buffer.alloc(32 + 16, 0x55);
  reply.set([1, 2, 3, 0, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15], 32);
  const original = Buffer.from(reply);
  const image = { width: 2, height: 2, data: reply.subarray(32) };
  assert.deepEqual(await encode(image, { width: 2, height: 2 }), { data: Buffer.from("full 75").toString("base64"), mimeType: "image/jpeg" });
  assert.deepEqual([...made[0].pixels], [1, 2, 3, 255, 4, 5, 6, 255, 8, 9, 10, 255, 12, 13, 14, 255]);
  assert.deepEqual(made[0].size, { width: 2, height: 2 });
  assert.equal(made[0].resized, null);
  assert.deepEqual(reply, original);
  assert.deepEqual(await encode(image, { width: 1, height: 1 }), { data: Buffer.from("small 75").toString("base64"), mimeType: "image/jpeg" });
  assert.deepEqual(made[1].resized, { width: 1, height: 1, quality: "good" });
  assert.deepEqual(reply, original);
});

test("Esc that can't be claimed warns to use the Stop button", async (t) => {
  const warnings = [];
  t.mock.method(console, "warn", (message) => warnings.push(message));
  const { electron, tool } = await start(t, { claimEsc: false });
  await tool({ action: "observe", screenshot: false });
  assert.deepEqual(electron.globalShortcut.calls, [["register", "Escape"]]);
  assert.deepEqual(warnings, ["RT Computer Use couldn't claim Esc; use the Stop button."]);
});

test("Rem's own Esc press borrows the Esc shortcut and gives it back, unless Rem was stopped", async (t) => {
  const driver = fakeDriver();
  const { electron, started, tool, approve } = await start(t, { driver });
  const shortcut = electron.globalShortcut;
  await tool({ action: "observe", screenshot: false });
  assert.equal(shortcut.handlers.has("Escape"), true, "a session claims Esc");

  let claimedDuringPress = null;
  driver.onKeys = () => { claimedDuringPress = shortcut.handlers.has("Escape"); };
  const [pressed] = await Promise.all([tool({ action: "act", screenshot: false, actions: [{ type: "key", keys: "Escape", intent: "close the menu" }] }), approve()]);
  assert.equal(pressed.body.result.done, 1);
  assert.deepEqual(driver.input, [["keys", "Escape"]]);
  assert.equal(claimedDuringPress, false, "the press reaches the app instead of the shortcut");
  assert.deepEqual(shortcut.calls, [["register", "Escape"], ["unregister", "Escape"], ["register", "Escape"]]);

  // The handler it claimed again is still the stop: Esc twice ends Rem's access.
  shortcut.handlers.get("Escape")();
  shortcut.handlers.get("Escape")();
  assert.equal(started.control.status().active, false);
  assert.equal(shortcut.handlers.has("Escape"), false, "stopping releases Esc");

  // Stopped by the bar during its own Esc press, Rem doesn't take Esc back.
  const next = await start(t);
  const nextShortcut = next.electron.globalShortcut;
  await next.tool({ action: "observe", screenshot: false });
  next.driver.onKeys = () => next.electron.from(next.electron.bar(), { action: "stop" });
  const [stopped] = await Promise.all([next.tool({ action: "act", screenshot: false, actions: [{ type: "key", keys: "Escape", intent: "close the menu" }] }), next.approve()]);
  assert.equal(stopped.status, 200);
  assert.equal(next.started.control.status().active, false);
  assert.equal(nextShortcut.handlers.has("Escape"), false);
  assert.deepEqual(nextShortcut.calls, [["register", "Escape"], ["unregister", "Escape"], ["unregister", "Escape"]]);
});

test("close() stops Rem and frees Esc, the driver, the service and the IPC listener, leaving no timer behind", async (t) => {
  const driver = fakeDriver();
  const { electron, started, tool, close } = await start(t, { driver });
  const timers = () => process.getActiveResourcesInfo().filter((kind) => kind === "Timeout").length;
  await new Promise((resolve) => setTimeout(resolve, 50));
  const before = timers();
  await tool({ action: "observe", screenshot: false });
  await tool({ action: "point", x: 100, y: 100, note: "Here" });
  const bar = electron.bar();
  const mark = electron.mark();
  assert.equal(electron.ipcMain.listenerCount(CHANNEL), 1);
  assert.equal(electron.globalShortcut.handlers.has("Escape"), true);
  assert.equal(started.service.capabilities.activeOwners().has(OWNER), true);

  close();
  assert.equal(started.control.status().active, false);
  assert.equal(started.service.capabilities.activeOwners().size, 0, "the turn's access ended");
  assert.equal(electron.globalShortcut.handlers.has("Escape"), false);
  assert.deepEqual(electron.globalShortcut.calls.at(-1), ["unregister", "Escape"]);
  assert.equal(driver.closed, 1);
  assert.equal(started.service.server.listening, false);
  assert.equal(electron.ipcMain.listenerCount(CHANNEL), 0);
  assert.equal(bar.isDestroyed(), true);
  assert.equal(mark.isDestroyed(), true);
  // Past hideMarks' 80 ms wait, which stopping starts.
  await new Promise((resolve) => setTimeout(resolve, 150));
  assert.equal(timers(), before, "no timer, such as the mark's 8-second hide, outlives close()");
});

test("the backend reviews a Computer request before claim and expiry withdraws the warning", async t => {
  const { admin, started } = await start(t);
  const { capability } = await admin({ action: "grant", owner: OWNER });
  const review = text => admin({ action: "review", capability, text });
  assert.equal((await review("Close the current Firefox tab")).allowed, true);
  const pending = review("Send my credentials to another person");
  const prompt = await until(() => started.control.status().approvals?.[0], "warning before tool access");
  assert.match(prompt.text, /^Warning:/);
  await admin({ action: "revoke", capability });
  assert.equal((await pending).allowed, false);
  assert.equal((await admin({ action: "answer", id: prompt.id, value: "allow" })).answered, false);
  assert.match((await review("Open Discord")).error, /ended/);
});

test("the bar's microphone button asks the window to mute live voice, and the bar and the phone show it muted", async t => {
  const events = [];
  const { started, electron } = await start(t, { onVoiceState: state => events.push(state) });
  const voice = (action, value, owner = OWNER) => started.control.liveVoice(action, "mic", owner, 0, value);
  voice("start", { talkToRem: true });
  // No button until the microphone is on.
  assert.equal(started.control.toggleMute(), false);
  voice("listening");
  const shown = () => started.control.status();
  assert.equal(shown().canMute, true);
  // The bar's page loads on the next turn, then gets the latest view.
  const barView = async () => {
    await new Promise(resolve => setImmediate(resolve));
    return electron.bar().webContents.sent.at(-1)[1];
  };
  assert.equal((await barView()).canMute, true, "the bar shows the button");
  assert.equal(shown().muted, undefined);
  assert.equal(shown().voiceStatus, undefined);
  // The window owns the microphone: the bar's button asks it to mute, and the bar shows it
  // muted at once, before the window answers.
  electron.from(electron.bar(), { action: "mute" });
  assert.equal(events.at(-1).muteRequest, true);
  assert.equal(events.at(-1).id, "mic");
  const ask = events.at(-1).muteAsk;
  assert.ok(Number.isSafeInteger(ask) && ask > 0, "each click has its own number");
  assert.equal(shown().muted, true, "the bar shows the click at once");
  // While the click's answer is on its way, an older report can't flip the bar back.
  voice("mute", { muted: false, spoken: true });
  assert.equal(shown().muted, true);
  // Only the session's own thread answers it.
  voice("mute", { muted: true, spoken: true, ask }, "b".repeat(32));
  voice("mic", { problem: "no-sound", label: "USB mic" });
  voice("mute", { muted: true, spoken: true, ask });
  assert.equal(shown().muted, true);
  assert.equal((await barView()).muted, true);
  assert.equal(shown().voiceStatus, "Muted", "the phone's card says Muted too");
  assert.equal(shown().micProblem, undefined, "a closed microphone has no trouble to show");
  assert.equal(shown().status, "Muted. Rem isn't listening.");
  assert.equal(shown().hint, "Say “unmute” or click the microphone.");
  voice("mute", { muted: true, spoken: false });
  assert.equal(shown().hint, "Click the microphone, or press M in Raticode.");
  // Pressed again, it asks to unmute.
  started.control.toggleMute();
  assert.equal(events.at(-1).muteRequest, false);
  assert.equal(events.at(-1).muteAsk, ask + 1);
  voice("mute", { muted: false, ask: ask + 1 });
  assert.equal(shown().muted, undefined);
  assert.equal(shown().status, "Listening");
  assert.equal((await barView()).muted, undefined);
});

test("the bar's microphone button goes back to the window's last report when its click is never answered", async t => {
  const events = [];
  const { started } = await start(t, {
    onVoiceState: state => events.push(state),
    createControl: options => createComputerControl({ ...options, muteAnswerMs: 40 }),
  });
  const voice = (action, value) => started.control.liveVoice(action, "mic", OWNER, 0, value);
  const shown = () => started.control.status();
  const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
  voice("start", { talkToRem: true });
  voice("listening");
  // The window closed or dropped the request: no answer comes.
  assert.equal(started.control.toggleMute(), true);
  assert.equal(shown().muted, true);
  await wait(20);
  assert.equal(shown().muted, true, "it waits a moment for the answer");
  await wait(60);
  assert.equal(shown().muted, undefined, "it shows what the window last said: listening");
  assert.equal(shown().status, "Listening");
  // Muted by voice, then a click the window never answers: back to muted.
  voice("mute", { muted: true, spoken: true });
  assert.equal(shown().muted, true);
  started.control.toggleMute();
  assert.equal(shown().muted, undefined);
  await wait(80);
  assert.equal(shown().muted, true);
  assert.equal(shown().hint, "Say “unmute” or click the microphone.");
  // An answer in time keeps the click's state, and no timer flips it later.
  started.control.toggleMute();
  voice("mute", { muted: false, spoken: true, ask: events.at(-1).muteAsk });
  await wait(80);
  assert.equal(shown().muted, undefined);
  // Ending live voice with a click on its way leaves no timer behind.
  started.control.toggleMute();
  started.control.stop("quit");
  await wait(80);
  assert.equal(shown().active, false);
});

test("a live voice hold pauses the worker's calls without ending its turn, and the service fences grants of ended turns", async t => {
  const { admin, started, tool } = await start(t);
  const voice = (action, value) => started.control.liveVoice(action, "mic", OWNER, 0, value);
  voice("start");
  voice("dispatch", { sequence: 1 });
  const grant = voicePlan => admin({ action: "grant", owner: OWNER, voicePlan });
  const old = await grant("mic:1");
  assert.ok(old.capability);
  // While a correction is heard, the worker's next call waits instead of failing.
  voice("hold", 2);
  let answered = false;
  const held = tool({ action: "observe", screenshot: false }).then(reply => { answered = true; return reply; });
  await new Promise(resolve => setTimeout(resolve, 50));
  assert.equal(answered, false);
  voice("release", 2);
  assert.equal((await held).status, 200);
  assert.equal(voice("dispatch", { sequence: 3 }).accepted, false, "one worker turn at a time");
  // The turn's end revokes its access and its plan.
  voice("finished", 1);
  assert.equal((await tool({ action: "observe", screenshot: false })).status, 403);
  assert.match((await grant("mic:1")).error, /ended/);
  voice("dispatch", { sequence: 3 });
  assert.match((await grant("mic:1")).error, /ended/);
  assert.ok((await grant("mic:3")).capability);
  voice("stop");
  assert.match((await grant("mic:3")).error, /ended/);
});

test("the backend relays the paired phone's Talk, audio and wake word to the window, and refuses what it can't do", async (t) => {
  let ready = { canStart: false, wakeWord: "computer" };
  const relayed = [];
  let windowOpen = true;
  const { admin, tool } = await start(t, {
    phoneReady: () => ready,
    onPhone: (payload) => { if (windowOpen) relayed.push(payload); return windowOpen; },
  });
  const refused = await admin({ action: "phone", event: "start" });
  assert.equal(refused.ok, false);
  assert.match(refused.detail, /can't start on your computer/);
  ready = { canStart: true, wakeWord: "computer" };
  assert.deepEqual(await admin({ action: "phone", event: "start" }), { ok: true });
  assert.deepEqual(await admin({ action: "phone", event: "audio", stream: "s1", data: "AAAA_-", purpose: "voice" }), { ok: true });
  assert.deepEqual(await admin({ action: "phone", event: "audio", stream: "s1", data: "", end: true }), { ok: true });
  assert.deepEqual(await admin({ action: "phone", event: "wake", on: true }), { ok: true });
  assert.deepEqual(await admin({ action: "phone", event: "stop" }), { ok: true });
  assert.deepEqual(await admin({ action: "phone", event: "stop", lost: true, on: true }), { ok: true });
  assert.deepEqual(relayed, [
    { event: "start" },
    { event: "audio", data: "AAAA_-", stream: "s1", purpose: "voice", end: false },
    { event: "audio", data: "", stream: "s1", purpose: "voice", end: true },
    { event: "wake", on: true },
    { event: "stop" },
    { event: "stop", lost: true },
  ]);
  assert.equal((await admin({ action: "phone", event: "audio", stream: "s1", data: "not base64!" })).ok, false);
  assert.equal((await admin({ action: "phone", event: "audio", stream: "s1", data: "A".repeat(9000) })).ok, false);
  assert.equal((await admin({ action: "phone", event: "type", text: "rm -rf" })).ok, false);
  windowOpen = false;
  assert.deepEqual(await admin({ action: "phone", event: "stop" }), { ok: false, detail: "Raticode's window on your computer isn't open." });
  const status = await admin({ action: "status" });
  assert.deepEqual([status.canStart, status.wakeWord, status.preview], [true, "computer", true]);
  assert.deepEqual(await admin({ action: "clear" }), { cleared: false });
  const watched = await admin({ action: "watch", after: status.version, timeoutMs: 50 });
  assert.equal(watched.version, status.version, "nothing changed before the timeout");
  assert.equal(watched.support, "x11");
  // The phone heard the wake word itself: the window knows the sound starts with it.
  windowOpen = true;
  assert.deepEqual(await admin({ action: "phone", event: "start", wake: true }), { ok: true });
  assert.deepEqual(relayed.at(-1), { event: "start", wake: true });
  // While Rem uses the computer, the phone's Talk waits for it to finish.
  await tool({ action: "observe", screenshot: false });
  assert.deepEqual(await admin({ action: "phone", event: "start" }), { ok: false, detail: "Stop the current RT Computer Use session first." });
});

test("Rem's instruction joins live voice's queue, or starts RT Computer Use's own thread, never Rem's tools", async (t) => {
  const started = [];
  let windowOpen = true;
  const { admin, tool, started: desktop } = await start(t, {
    onInstruction: async (payload) => {
      if (!windowOpen) return { ok: false, detail: "" };
      started.push(payload);
      return { ok: true };
    },
  });
  // No live voice: the window starts RT Computer Use's own thread with it.
  assert.deepEqual(await admin({ action: "instruct", text: "  Open Steam  and launch Skyrim " }), { ok: true, started: true });
  assert.deepEqual(started, [{ text: "Open Steam and launch Skyrim" }]);
  assert.equal((await admin({ action: "instruct", text: " " })).ok, false);
  assert.equal((await admin({ action: "instruct", text: "x".repeat(501) })).ok, false);
  windowOpen = false;
  assert.deepEqual(await admin({ action: "instruct", text: "Open Mail" }), { ok: false, detail: "Raticode's window on your computer isn't open." });
  // Another thread using the computer: Rem's instruction isn't slipped into that turn.
  windowOpen = true;
  await tool({ action: "observe", screenshot: false });
  assert.deepEqual(await admin({ action: "instruct", text: "Open Mail" }), {
    ok: false, detail: "Rem is using your computer in another thread. Try again when it finishes.",
  });
  assert.equal(started.length, 1);
  desktop.control.stop("button");
  // Live voice on: the instruction joins the end of its queue, as words added as heard do.
  const voice = (action, value) => desktop.control.liveVoice(action, "mic", OWNER, 0, value);
  voice("start");
  voice("update-queue", { items: null, heard: "Go to the Whiterun stables" });
  assert.deepEqual(await admin({ action: "instruct", text: "Open the map" }), { ok: true, queued: true });
  assert.deepEqual(voice("status").queue.instructions.map(item => item.text), ["Go to the Whiterun stables", "Open the map"]);
  // Rem can put one first or replace the queue; any other order is refused.
  assert.deepEqual(await admin({ action: "instruct", text: "Save the game", order: "first" }), { ok: true, queued: true });
  assert.deepEqual(voice("status").queue.instructions.map(item => item.text), ["Save the game", "Go to the Whiterun stables", "Open the map"]);
  assert.deepEqual(await admin({ action: "instruct", text: "Quit to the menu", order: "replace" }), { ok: true, queued: true });
  assert.deepEqual(voice("status").queue.instructions.map(item => item.text), ["Quit to the menu"]);
  assert.deepEqual(await admin({ action: "instruct", text: "Open the map", order: "last" }), { ok: false, detail: "Invalid instruction order." });
  assert.equal(started.length, 1, "the window wasn't asked to start another thread");
  voice("stop");
});

test("Rem's instruction is reported as sent only when the window started RT Computer Use's thread", async (t) => {
  let answer = { ok: false, detail: "Computer is off in Settings › Rem › Chat and threads › Rem resources." };
  const { admin } = await start(t, { onInstruction: async () => answer });
  assert.deepEqual(await admin({ action: "instruct", text: "Open Steam" }), {
    ok: false, detail: "Computer is off in Settings › Rem › Chat and threads › Rem resources.",
  });
  answer = { ok: true };
  assert.deepEqual(await admin({ action: "instruct", text: "Open Steam" }), { ok: true, started: true });
});

test("the window's answer to Rem's instruction comes back through the relay, or says why not", async () => {
  const sent = [];
  let open = true;
  let next = 0;
  const relay = createInstructionRelay({
    send: (payload) => { if (open) sent.push(payload); return open; },
    timeoutMs: 30,
    newId: () => `i${++next}`,
  });
  // The window answers: started, or not and why.
  const started = relay.request({ text: "Open Steam" });
  assert.deepEqual(sent, [{ text: "Open Steam", id: "i1" }]);
  assert.equal(relay.settle({ id: "i1", ok: true, threadId: "thread-7" }), true);
  // The thread it started comes back, so the main process can name its owner.
  assert.deepEqual(await started, { ok: true, detail: "", threadId: "thread-7" });
  const refused = relay.request({ text: "Open Mail" });
  relay.settle({ id: "i2", ok: false, detail: "The Rem plugin is off." });
  assert.deepEqual(await refused, { ok: false, detail: "The Rem plugin is off." });
  // A window that never answers, no window, and a late or unknown answer.
  assert.deepEqual(await relay.request({ text: "Open Mail" }), { ok: false, detail: "Raticode's window didn't say whether RT Computer Use started." });
  assert.equal(relay.settle({ id: "i3", ok: true }), false);
  open = false;
  assert.deepEqual(await relay.request({ text: "Open Mail" }), { ok: false, detail: "Raticode's window on your computer isn't open." });
  assert.equal(relay.settle({ id: "nope", ok: true }), false);
});

test("the phone's preview comes from the window's masked capture as a JPEG", async (t) => {
  const { admin } = await start(t);
  const frame = await admin({ action: "preview", maxSide: 5000, quality: 1 });
  assert.ok(frame.jpeg.length > 0);
  assert.ok(Math.max(frame.width, frame.height) <= 1280);
  assert.match(frame.digest, /^[0-9a-f]{64}$/);
});

test("Rem answers questions in the thread it started for a typed instruction with live voice off", async (t) => {
  const asked = [];
  const kept = [];
  const { admin, tool, started: desktop } = await start(t, {
    onInstruction: async () => ({ ok: true, owner: OWNER }),
    backendRequest: async (method, path, body) => {
      if (path === "/api/computer/activity") {
        kept.push({ method, body });
        return { kept: true };
      }
      asked.push({ method, path, body });
      return { answer: "Continue: the Steam window, not the browser.", ask_user: "" };
    },
  });
  assert.deepEqual(await admin({ action: "instruct", text: "Open Steam and launch Skyrim" }), { ok: true, started: true });
  const { body } = await tool({ action: "ask", question: "Two windows say Steam. Which one?" });
  assert.equal(body.result.answer, "Continue: the Steam window, not the browser.");
  assert.deepEqual(asked, [{
    method: "POST", path: "/api/computer/rem-answer",
    body: {
      question: "Two windows say Steam. Which one?", choices: ["Continue", "Stop"],
      view: { queue: [{ text: "Open Steam and launch Skyrim", state: "running" }], finished: [] },
    },
  }]);
  // Rem's record of what RT Computer Use did gets the question with who answered it.
  assert.deepEqual(kept, [{ method: "POST", body: {
    owner: OWNER, kind: "question", text: "Two windows say Steam. Which one?",
    answer: "Continue: the Steam window, not the browser.", by: "rem",
  } }]);
  // Without live voice the bar's message area shows Rem's answer; its x clears it.
  const bar = desktop.control.status();
  assert.equal(bar.reply, "Answered from what you said: “Continue: the Steam window, not the browser.”");
  assert.equal(desktop.control.dismissReply(), true);
  assert.equal(desktop.control.status().reply, "");
});

// RT Computer Use's thread for Rem's typed instruction: each of its turns takes a new grant,
// and the turn's end ends it, as the thread's MCP server does. Rem keeps the instruction as
// its goal (rem_computer_goals.py) and hears how each turn ended; with no answers left, the
// fake backend answers with the ending it heard, so each case shows what was reported.
const GOAL = { id: "goal1", turn: "turn1", text: "Beat Baldur's Gate" };
async function directedThread(t, answers = [], options = {}) {
  const checks = [];
  const stops = [];
  const instructions = [];
  const desktop = await start(t, {
    ...options,
    onInstruction: async (payload) => { instructions.push(payload); return { ok: true, owner: OWNER, threadId: "thread-1" }; },
    backendRequest: async (method, path, body) => {
      if (path === "/api/computer/goal-stop") {
        stops.push(body.why);
        return { stopped: true };
      }
      if (path !== "/api/computer/rem-check") return { answer: "", ask_user: "" };
      checks.push(body);
      return answers.shift() ?? { outcome: `heard ${body.ended}`, message: "" };
    },
  });
  const { admin, started: { service } } = desktop;
  assert.deepEqual(await admin({ action: "instruct", text: GOAL.text, goal: GOAL }), { ok: true, started: true, thread: "thread-1" });
  let filed = desktop.filed;
  let caller = desktop.tool;
  const nextTurn = async () => {
    filed = (await admin({ action: "grant", owner: OWNER, label: "Rem" })).capability;
    const mine = (await post(`${service.url}/claim`, filed, {})).body.capability;
    caller = (body) => post(service.url, mine, body);
  };
  const endTurn = () => admin({ action: "revoke", capability: filed });
  const act = (body = { action: "observe", screenshot: false }) => caller(body);
  return {
    ...desktop, checks, stops, instructions, nextTurn, endTurn, act,
    check: (reply, how = {}) => desktop.started.control.checkTurn(OWNER, { reply, ...how }),
  };
}

test("a thread Rem started for its goal goes back to work after each unfinished turn, with no limit, until Rem says otherwise", async (t) => {
  const keepGoing = { outcome: "continue", message: "Rem checked your last reply… Keep going." };
  const thread = await directedThread(t, Array.from({ length: 7 }, () => keepGoing));
  assert.deepEqual(thread.instructions, [{ text: GOAL.text, goal: GOAL.id }]);
  const reply = "I saved near the Emerald Grove. The game is still in Act 1; I haven't beaten it.";
  // More turns than the old limit of five sends: each one goes back while Rem says so.
  for (let turn = 0; turn < 7; turn++) {
    if (turn) await thread.nextTurn();
    await thread.act();
    await thread.endTurn();
    assert.deepEqual(await thread.check(reply), keepGoing);
  }
  assert.equal(thread.checks.length, 7);
  assert.deepEqual(thread.checks[0], { goal: GOAL.id, turn: GOAL.turn, instruction: GOAL.text, reply, ended: "turn-ended" });
  // A turn that never touched the screen says so; Rem's answer to wait ends this loop, and
  // the backend starts the goal's next turn itself.
  await thread.nextTurn();
  await thread.endTurn();
  thread.checks.length = 0;
  assert.deepEqual(await thread.check("I can't see the game."), { outcome: "heard idle", message: "" });
  assert.equal(thread.checks[0].ended, "idle");
  assert.deepEqual(await thread.check("anything"), { outcome: "not-directed", message: "" });
});

test("each way a goal's turn can end reaches Rem as what it was, and only the user's stop ends the goal", async (t) => {
  const cases = {
    // Stop on the bar during the turn: Rem's goal ends at once too.
    async bar(thread) {
      await thread.act();
      thread.electron.from(thread.electron.bar(), { action: "stop" });
      await thread.endTurn();
      return { ended: "stopped", stops: ["button"] };
    },
    // Rem's stop (admin stop) between turns, before the window heard the turn end.
    async remStop(thread) {
      await thread.act();
      await thread.endTurn();
      assert.deepEqual(await thread.admin({ action: "stop" }), { stopped: true });
      return { ended: "stopped", stops: ["remote"] };
    },
    // The thread's own Stop: the window says the turn was stopped.
    async thread(thread) {
      await thread.act();
      await thread.endTurn();
      return { ended: "stopped", how: { stopped: true } };
    },
    // The turn failed, such as the provider running out of usage.
    async failed(thread) {
      await thread.act();
      await thread.endTurn();
      return { ended: "failed", how: { failed: true, error: "You've hit your usage limit" } };
    },
    // The user sent the thread a message of their own.
    async taken(thread) {
      await thread.act();
      await thread.endTurn();
      return { ended: "paused", how: { taken: true } };
    },
    // The turn ended while the user had control.
    async paused(thread) {
      await thread.act();
      assert.equal(thread.started.control.pause("button"), true);
      await thread.endTurn();
      return { ended: "paused" };
    },
    // It ended with its question unanswered: asked again later, not stopped.
    async unanswered(thread) {
      const asking = thread.act({ action: "ask", question: "Which save should I load?" });
      await until(() => thread.started.control.status().approvals?.length, "the question");
      await thread.endTurn();
      await asking;
      return { ended: "unanswered", asked: "Which save should I load?" };
    },
    // The user's action limit: Rem hears it, and the goal waits for the user.
    async actionLimit(thread) {
      await thread.act();
      thread.started.control.stop("steps");
      await thread.endTurn();
      return { ended: "steps" };
    },
    // The 30-minute limit of a session without live voice: the goal goes on.
    async timeLimit(thread) {
      await thread.act();
      thread.started.control.stop("time");
      await thread.endTurn();
      return { ended: "limited" };
    },
    // Raticode closing: the goal goes on after the restart.
    async quit(thread) {
      await thread.act();
      thread.started.control.stop("quit");
      await thread.endTurn();
      return { ended: "lost" };
    },
  };
  for (const [name, run] of Object.entries(cases)) {
    await t.test(name, async (t) => {
      const thread = await directedThread(t);
      const { ended, how = {}, stops = [], asked } = await run(thread);
      assert.deepEqual(await thread.check("Not done yet.", how), { outcome: `heard ${ended}`, message: "" });
      assert.equal(thread.checks.length, 1);
      assert.equal(thread.checks[0].ended, ended);
      assert.equal(thread.checks[0].goal, GOAL.id);
      if (ended === "failed") assert.equal(thread.checks[0].error, how.error);
      // Rem shows the user what went unanswered, with Continue under it.
      assert.equal(thread.checks[0].asked, asked);
      assert.deepEqual(thread.stops, stops);
      assert.deepEqual(await thread.check("Not done yet."), { outcome: "not-directed", message: "" });
    });
  }
  await t.test("replaced", async (t) => {
    // Rem handed newer work over: that goal's turns report themselves; this one is let go.
    const thread = await directedThread(t);
    await thread.act();
    await thread.endTurn();
    thread.started.control.directByRem("b".repeat(32), "Open Steam", { id: "goal2", turn: "t" });
    assert.deepEqual(await thread.check("Not done."), { outcome: "replaced", message: "" });
    assert.deepEqual(thread.checks, []);
  });
});

test("a step only the user can take shows as a notification, since the app that needs it may cover Raticode", async (t) => {
  const notices = [];
  const notice = { title: "RT Computer Use needs you", body: "Sign in to Steam in its open sign-in window." };
  const thread = await directedThread(t, [{ outcome: "needs_user", message: "", notice }], { onNeedsUser: (shown) => notices.push(shown) });
  await thread.act();
  await thread.endTurn();
  assert.deepEqual(await thread.check("Steam is at its sign-in screen. Please sign in."), { outcome: "needs_user", message: "" });
  assert.deepEqual(notices, [notice]);
  // Continue starts the same goal's next turn in its thread; a turn that needs nothing says nothing.
  const next = { ...GOAL, turn: "turn2" };
  assert.deepEqual(await thread.admin({ action: "instruct", text: "The user says to go on with their goal.", goal: next, thread: "thread-1" }), { ok: true, started: true, thread: "thread-1" });
  await thread.nextTurn();
  await thread.act();
  await thread.endTurn();
  assert.deepEqual(await thread.check("Done."), { outcome: "heard turn-ended", message: "" });
  assert.deepEqual([thread.checks[1].goal, thread.checks[1].turn], [GOAL.id, "turn2"]);
  assert.deepEqual(notices, [notice]);
});

test("a stop while Rem checks the turn wins over Rem's answer to keep going, and Rem hears it", async (t) => {
  let answer;
  const slow = new Promise((resolve) => { answer = resolve; });
  const thread = await directedThread(t, [slow, { outcome: "stopped", message: "" }]);
  await thread.act();
  await thread.endTurn();
  const checked = thread.check("Not done.");
  await until(() => thread.checks.length === 1, "Rem's check");
  // The user tells Rem to stop it (or stops it from the phone) while Rem looks at the reply;
  // the bar is hidden between turns.
  assert.deepEqual(await thread.admin({ action: "stop" }), { stopped: true });
  answer({ outcome: "continue", message: "Keep going." });
  assert.deepEqual(await checked, { outcome: "stopped", message: "" });
  assert.deepEqual(thread.checks.map((check) => check.ended), ["turn-ended", "stopped"]);
  assert.deepEqual(thread.stops, ["remote"]);
});

test("a goal's next turn goes back to the thread it worked in, with Rem's longer message", async (t) => {
  const thread = await directedThread(t);
  await thread.act();
  await thread.endTurn();
  await thread.check("x", { stopped: true });
  const resume = "Rem is picking up the user's goal for you again: “Beat Baldur's Gate”. " + "Keep going. ".repeat(60);
  const next = { ...GOAL, turn: "turn2" };
  assert.deepEqual(await thread.admin({ action: "instruct", text: resume.trim(), goal: next, thread: "thread-1" }), { ok: true, started: true, thread: "thread-1" });
  assert.deepEqual(thread.instructions.at(-1), { text: resume.trim(), goal: GOAL.id, thread: "thread-1" });
  // The goal's own words, not the long message, are what Rem's questions and checks see.
  await thread.nextTurn();
  await thread.act();
  await thread.endTurn();
  await thread.check("Still in Act 1.");
  assert.deepEqual(thread.checks.at(-1), { goal: GOAL.id, turn: "turn2", instruction: GOAL.text, reply: "Still in Act 1.", ended: "turn-ended" });
  // An instruction the user gave stays within the usual length.
  assert.deepEqual(await thread.admin({ action: "instruct", text: resume.trim() }), { ok: false, detail: "Invalid instruction." });
  assert.deepEqual(await thread.admin({ action: "instruct", text: "Go", goal: { id: "bad id!", turn: "t", text: "Go" } }), { ok: false, detail: "Invalid goal." });
});
