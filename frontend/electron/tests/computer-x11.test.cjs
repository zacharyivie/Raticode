// RT Computer Use's X11 driver (computer-x11.cjs) against a fake X11 client: what it
// reads from the screen and windows, and the exact key and pointer events it sends.
// No display is needed.
const test = require("node:test");
const assert = require("node:assert/strict");
const { setImmediate: tick } = require("node:timers/promises");
const { createComputerControl } = require("../computer-control.cjs");
const { EVENT, MASK, X11Client } = require("../x11-client.cjs");
const { createX11Driver, keysymFor } = require("../computer-x11.cjs");

const XTEST = { KeyPress: 2, KeyRelease: 3, ButtonPress: 4, ButtonRelease: 5, Motion: 6 };
const ROOT = 1;
const MIN_KEYCODE = 8;
const SHIFT_L = 0xffe1;
const CONTROL_L = 0xffe3;
const DIALOG_ATOM = 401;

// A US layout, two keysyms per keycode: Shift_L, "!" on the 1 key's Shift level, "+" on
// the = key's, and one empty spare keycode.
const ROWS = [
  [0xff1b, 0], // Escape
  [0x31, 0x21], // 1 !
  [0x32, 0x40], // 2 @
  [0x3d, 0x2b], // = +
  [0xff09, 0], // Tab
  [0xff0d, 0], // Return
  [CONTROL_L, 0],
  [SHIFT_L, 0],
  [0xffe9, 0], // Alt_L
  [0x20, 0], // space
  [0x2e, 0x3e], // . >
  ...Array.from({ length: 26 }, (_, index) => [0x61 + index, 0x41 + index]), // a A … z Z
  [0, 0], // the spare keycode
  [0xffbe, 0], // F1
];
const keycodeOf = (symbol) => MIN_KEYCODE + ROWS.findIndex((row) => row.includes(symbol));
const SPARE = MIN_KEYCODE + ROWS.findIndex((row) => row[0] === 0);
const KEY = {
  shift: keycodeOf(SHIFT_L), ctrl: keycodeOf(CONTROL_L), one: keycodeOf(0x31), equals: keycodeOf(0x3d),
  t: keycodeOf(0x74), h: keycodeOf(0x68), i: keycodeOf(0x69), enter: keycodeOf(0xff0d),
};

function fakeClient({ rows = ROWS, windows = {}, stacking = null, active = 0, focus = 0, tree = {} } = {}) {
  const log = [];
  const mappings = [];
  const client = {
    closed: false, root: ROOT, screenWidth: 1920, screenHeight: 1080,
    minKeycode: MIN_KEYCODE, maxKeycode: MIN_KEYCODE + rows.length - 1,
    log, mappings, active,
    async keyboardMapping(first, count) {
      assert.equal(first, MIN_KEYCODE);
      assert.equal(count, rows.length);
      return { perKeycode: 2, keysyms: rows.flat() };
    },
    changeKeyboardMapping(keycode, keysyms, perKeycode) {
      mappings.push({ keycode, keysyms: [...keysyms], perKeycode });
      log.push(["map", keycode, keysyms.length ? keysyms[0] : null]);
    },
    fakeInput(major, type, detail, x = 0, y = 0) {
      log.push(type === XTEST.Motion ? ["motion", x, y] : [type, detail]);
    },
    async sync() {},
    async image(window, x, y, width, height) { return { window, x, y, width, height, data: Buffer.alloc(4) }; },
    async pointer() { return { x: 12, y: 34 }; },
    async atoms32(window, name) {
      if (name === "_NET_WM_WINDOW_TYPE") return windows[window]?.dialog ? [DIALOG_ATOM] : [];
      assert.equal(name, "_NET_CLIENT_LIST_STACKING");
      return stacking ?? [];
    },
    async atom(name) {
      assert.equal(name, "_NET_WM_WINDOW_TYPE_DIALOG");
      return DIALOG_ATOM;
    },
    async queryTree(window) {
      if (window === ROOT) return { parent: 0, children: Object.keys(windows).map(Number) };
      if (!(window in tree)) throw new Error("BadWindow");
      return { parent: tree[window], children: [] };
    },
    async cardinal(window, name) {
      if (window === ROOT && name === "_NET_ACTIVE_WINDOW") {
        if (!client.active) throw new Error("no property");
        return client.active;
      }
      return windows[window]?.pid || 0;
    },
    async inputFocus() { return focus; },
    async attributes(id) {
      const window = windows[id];
      if (!window || window.gone) throw new Error("BadWindow");
      return { mapState: window.mapped === false ? 0 : 2, overrideRedirect: Boolean(window.popup) };
    },
    async geometry(id) {
      if (id === ROOT) return { width: client.screenWidth, height: client.screenHeight };
      return { width: windows[id].width || 100, height: windows[id].height || 50 };
    },
    async translate(id) { return { x: windows[id].x || 0, y: windows[id].y || 0 }; },
    async property(id, name) {
      const window = windows[id];
      if (name === "WM_CLASS") return { value: Buffer.from(window.wmClass ? `${window.wmClass.join("\0")}\0` : "", "latin1") };
      if (name === "WM_NAME") return { value: Buffer.from(window.wmName || "", "latin1") };
      throw new Error(`unexpected property ${name}`);
    },
    async text(id) { return windows[id].netName || ""; },
    close() { this.closed = true; log.push(["close"]); },
  };
  return client;
}

function driverWith(options) {
  const client = fakeClient(options);
  const driver = createX11Driver({
    client, wait: async () => {},
    // The fake X11 windows must never query applications on the desktop bus.
    connectBus: async () => { throw new Error("No accessibility bus"); },
  });
  return { client, driver };
}

// Report Rem's own motion, so only a simulated takeover pauses the batch.
function trackPointer(client) {
  client.pointer = async () => {
    const motion = client.log.findLast(([type]) => type === "motion");
    return motion ? { x: motion[1], y: motion[2] } : { x: 12, y: 34 };
  };
}

// Exercise the real GetProperty request and reply handling for the stack.
// The other window details still come from fakeClient.
function stackingReads(client, respond) {
  const wire = new X11Client();
  wire.atoms.set("_NET_CLIENT_LIST_STACKING", 123);
  const limits = [];
  wire.request = async (opcode, detail, body) => {
    const limit = body.readUInt32LE(16);
    limits.push(limit);
    assert.equal(opcode, 20);
    assert.deepEqual(body, X11Client.words(ROOT, 123, 0, 0, limit));
    return respond(limit);
  };
  client.atoms32 = wire.atoms32.bind(wire);
  return limits;
}

function stackingReply(ids, { type = 33, format = 32, bytesAfter = 0, count = ids.length } = {}) {
  const reply = Buffer.alloc(32 + ids.length * 4);
  reply[0] = 1;
  reply[1] = format;
  reply.writeUInt32LE(ids.length, 4);
  reply.writeUInt32LE(type, 8); // WINDOW
  reply.writeUInt32LE(bytesAfter, 12);
  reply.writeUInt32LE(count, 16);
  X11Client.words(...ids).copy(reply, 32);
  return reply;
}

const press = (keycode) => [XTEST.KeyPress, keycode];
const release = (keycode) => [XTEST.KeyRelease, keycode];

test("screen, capture and pointer come straight from the display", async () => {
  const { client, driver } = driverWith();
  assert.equal(driver.kind, "x11");
  assert.deepEqual(await driver.screen(), { width: 1920, height: 1080 });
  const image = await driver.capture();
  assert.deepEqual({ ...image, data: undefined }, { window: ROOT, x: 0, y: 0, width: 1920, height: 1080, data: undefined });
  assert.deepEqual(await driver.pointer(), { x: 12, y: 34 });
  assert.equal(createX11Driver({ client, kind: "xwayland" }).kind, "xwayland");
});

test("XWayland BadMatch retries a fresh scan then reports restricted window details without pixels", async t => {
  const client = fakeClient({ windows: { 2: { wmClass: ["xterm", "XTerm"], wmName: "secret" } } });
  const driver = createX11Driver({ client, kind: "xwayland" });
  const control = createComputerControl({ driver, encode: image => image });
  t.after(() => control.stop());
  let reads = 0;
  client.image = async () => {
    reads++;
    throw Object.assign(new Error("X11 error 8"), { code: 8 });
  };
  const { result, image } = await control.handle({ action: "observe" });
  assert.ok(reads > 1 && reads < 10);
  assert.equal(image, undefined);
  assert.equal(result.windows[0].title, "(hidden)");
  assert.match(result.observationError, /XWayland.*X11/);
  assert.deepEqual(client.log, []);
  client.image = async () => { throw Object.assign(new Error("other"), { code: 3 }); };
  await assert.rejects(control.handle({ action: "observe" }), /other/);
});

test("a 4K region reads only its native rectangle from X11 on each observation", async (t) => {
  const { client, driver } = driverWith();
  client.screenWidth = 3840;
  client.screenHeight = 2160;
  const reads = [];
  client.image = async (window, x, y, width, height) => {
    reads.push([window, x, y, width, height]);
    return { width, height, data: Buffer.alloc(width * height * 4) };
  };
  const encode = t.mock.fn((image) => image);
  const control = createComputerControl({ driver, encode });
  t.after(() => control.stop());
  const region = { x: 250, y: 100, width: 200, height: 200 };
  const request = { action: "observe", region, imageOnChange: true };
  const first = await control.handle(request);
  const repeat = await control.handle(request);
  const expected = [ROOT, 750, 300, 600, 600];
  assert.deepEqual(reads, [expected, expected]);
  assert.equal(first.image.data.length, 600 * 600 * 4);
  assert.deepEqual(first.result.region, { ...region, scale: { x: 3, y: 3 } });
  assert.deepEqual(repeat.result.region, first.result.region);
  assert.equal(repeat.result.imageUnchanged, true);
  assert.equal(repeat.image, undefined);
  assert.equal(encode.mock.callCount(), 1);
});

test("a live X11 resize invalidates a close-up even when the rounded view size stays the same", async (t) => {
  const { client, driver } = driverWith();
  const control = createComputerControl({ driver, encode: (image) => image });
  t.after(() => control.stop());
  client.screenWidth = 3840;
  client.screenHeight = 2160;
  const { result: { regionRef } } = await control.handle({
    action: "observe", region: { x: 250, y: 100, width: 200, height: 200 },
  });
  client.geometry = async (id) => {
    assert.equal(id, ROOT);
    return { width: 3840, height: 2161 };
  };
  const pixel = { x: 101, y: 52, regionRef };
  await assert.rejects(control.handle({ action: "act", actions: [{ type: "click", ...pixel }] }), /regionRef/);
  await assert.rejects(control.handle({ action: "point", ...pixel }), /regionRef/);
  assert.deepEqual(client.log, []);
  assert.equal((await driver.capture()).height, 2161);
});

function watchedControl(t, options, programNames) {
  const { client, driver } = driverWith(options);
  const wire = new X11Client();
  client.on = wire.on.bind(wire);
  client.off = wire.off.bind(wire);
  client.atoms = wire.atoms;
  let sequence = 0;
  client.selectInput = t.mock.fn(() => ++sequence);
  client.image = async (window, x, y, width, height) => ({ width, height, data: Buffer.alloc(width * height * 4) });
  client.screenWidth = 2560;
  client.screenHeight = 1440;
  const control = createComputerControl({ driver, programNames, encode: (image) => image, setWatch: () => null });
  t.after(() => control.stop());
  trackPointer(client);
  return { client, wire, control, driver };
}

// Pause at approval so only the reads immediately before input can race.
async function closeUpAtApproval(t, focusedWindow = false, type = "click", desktop = false) {
  const { client, driver } = driverWith({
    stacking: [11, 12, 13], active: 11,
    windows: {
      11: { wmClass: ["Navigator", "firefox"], x: 1000, y: 200, width: 102, height: 100 },
      12: { wmClass: ["konsole", "Konsole"], x: 500, y: 350, width: 200, height: 100 },
      13: { wmClass: ["konsole", "Konsole"], x: 1102, y: 200, width: 100, height: 100 },
    },
  });
  const wire = new X11Client();
  client.on = wire.on.bind(wire);
  client.off = wire.off.bind(wire);
  client.atoms = wire.atoms;
  let sequence = 0;
  client.selectInput = t.mock.fn(() => ++sequence);
  client.image = async (window, x, y, width, height) => ({ width, height, data: Buffer.alloc(width * height * 4) });
  client.screenWidth = 2560;
  client.screenHeight = 1440;
  const control = createComputerControl({ driver, encode: (image) => image, setWatch: () => null });
  t.after(() => control.stop());
  const { result: { regionRef } } = await control.handle({
    action: "observe", focusedWindow,
    region: focusedWindow ? undefined : { x: desktop ? 400 : 500, y: 100, width: 100, height: 100 },
  });
  const pending = control.handle({
    action: "act", screenshot: false, actions: [
      { type, regionRef, x: 101, y: 52 },
      { type: "move", x: 10, y: 10 },
    ],
  });
  await tick();
  const [approval] = control.status().approvals;
  assert.equal(approval.kind, "app");
  assert.equal(approval.app, desktop ? "the desktop" : "firefox");
  const stage = () => client.log.length ? "press" : "move";
  trackPointer(client);
  async function allow() {
    assert.equal(control.answer(approval.id, "allow"), true);
    if (type === "middle_click") {
      await tick();
      const [paste] = control.status().approvals;
      assert.equal(paste.kind, "action");
      assert.equal(paste.app, "firefox");
      assert.match(paste.text, /paste/);
      assert.equal(control.answer(paste.id, "allow"), true);
    }
    return (await pending).result;
  }
  return { client, wire, stage, allow };
}

async function guardedInput(control, action) {
  const pending = control.handle({
    action: "act", sameWindow: true, screenshot: false, actions: [action, { type: "key", keys: "Tab" }],
  });
  await tick();
  const [approval] = control.status().approvals;
  assert.equal(approval.app, "firefox");
  assert.equal(control.answer(approval.id, "allow"), true);
  return (await pending).result;
}

for (const kind of ["click", "focused close-up", "held drag", "held close-up drag"]) {
  test(`a guarded ${kind} stops when the last pointer read exposes a restricted terminal`, async (t) => {
    const bounds = { x: 1000, y: 200, width: 102, height: 100 };
    const windows = {
      11: { ...bounds, wmClass: ["Navigator", "firefox"] },
      12: { ...bounds, wmClass: ["konsole", "Konsole"], netName: "Sensitive terminal" },
    };
    const { client, wire, control } = watchedControl(t, { windows, stacking: [12, 11], active: 11 });
    const held = kind.startsWith("held");
    const action = { type: "click", x: 510, y: 105 };
    if (held) Object.assign(action, { type: "drag", path: [{ x: 520, y: 115 }], toX: 535, toY: 120 });
    if (kind.includes("close-up")) {
      const { result: { regionRef } } = await control.handle({ action: "observe", focusedWindow: true });
      Object.assign(action, { regionRef, x: 20, y: 10 });
      if (held) Object.assign(action, { path: [{ x: 40, y: 30 }], toX: 70, toY: 40 });
    }
    const attributes = client.attributes;
    const pointer = client.pointer;
    let scanned = false;
    let closed = false;
    client.attributes = async (id) => {
      if (id === 11 && client.log.length === (held ? 2 : 1)) scanned = true;
      return attributes(id);
    };
    client.pointer = async () => {
      const point = await pointer();
      if (scanned && !closed) {
        closed = true;
        windows[11].gone = true;
        client.active = 12;
        const event = Buffer.alloc(32);
        event[0] = EVENT.DestroyNotify;
        event.writeUInt32LE(11, 4);
        event.writeUInt32LE(11, 8);
        wire.receive(event);
      }
      return point;
    };
    const result = await guardedInput(control, action);
    assert.equal(closed, true);
    const expected = [["motion", 1020, 210]];
    if (held) expected.push([XTEST.ButtonPress, 1], [XTEST.ButtonRelease, 1]);
    assert.deepEqual(client.log, expected);
    assert.equal(result.done, 0);
    assert.equal(result.targetChanged, true);
    assert.equal(result.windows[0].title, "(hidden)");
    assert.equal(wire.listenerCount("event"), 1);
    assert.equal(wire.listenerCount("x11-error"), 0);
    const common = MASK.StructureNotify | MASK.PropertyChange | MASK.PointerMotion | MASK.LeaveWindow;
    assert.deepEqual(client.selectInput.mock.calls.slice(-4).map((call) => call.arguments), [
      [ROOT, common | MASK.SubstructureNotify], [11, common | MASK.FocusChange],
      [ROOT, MASK.StructureNotify], [11, 0],
    ]);
    if (action.regionRef) {
      windows[11].gone = false;
      client.active = 11;
      await assert.rejects(control.handle({ action: "act", sameWindow: true, actions: [action] }), /regionRef/);
      assert.deepEqual(client.log, expected);
    }
  });
}

for (const change of ["_NET_ACTIVE_WINDOW", "_NET_CLIENT_LIST_STACKING", "FocusOut", "MotionNotify"]) {
  test(`a guarded second click checks ${change} inside X11 dispatch`, async (t) => {
    const { client, driver, wire, control } = watchedControl(t, {
      windows: { 11: { wmClass: ["Navigator", "firefox"] } }, active: 11,
    });
    const event = Buffer.alloc(32);
    if (change === "MotionNotify") {
      event[0] = EVENT.MotionNotify;
      event.writeUInt32LE(11, 12);
      event.writeInt16LE(21, 20);
      event.writeInt16LE(10, 22);
    } else if (change === "FocusOut") {
      event[0] = EVENT.FocusOut;
      event.writeUInt32LE(11, 4);
    } else {
      client.atoms.set(change, 101);
      event[0] = EVENT.PropertyNotify;
      event.writeUInt32LE(ROOT, 4);
      event.writeUInt32LE(101, 8);
    }
    const button = driver.button;
    let presses = 0;
    driver.button = (number, down, active) => {
      // Deliver the event in fake()'s await connect(), after the controller
      // has already checked the scan, pointer reply and input guard.
      if (down && ++presses === 2) queueMicrotask(() => wire.receive(event));
      return button(number, down, active);
    };
    const result = await guardedInput(control, { type: "double_click", x: 10, y: 5 });
    assert.equal(presses, 2);
    assert.deepEqual(client.log, [["motion", 20, 10], [XTEST.ButtonPress, 1], [XTEST.ButtonRelease, 1]]);
    assert.equal(result.done, 0);
    if (change === "MotionNotify") {
      assert.equal(result.paused, undefined, "moving the mouse doesn't pause Rem");
      assert.match(result.stopped, /pointer isn't where Rem moved it/);
    } else assert.equal(result.targetChanged, true);
    assert.match(result.stopped, /1 of 2 clicks/);
    assert.equal(wire.listenerCount("event"), 1);
    assert.equal(wire.listenerCount("x11-error"), 0);
  });
}

for (const change of ["mapping", "Ctrl down", "first character", "identity", "spare mapping", "last character"]) {
  test(`guarded keyboard input stops on a window change during ${change}`, async (t) => {
    const windows = {
      11: { wmClass: ["notes", "Notes"], netName: "Draft" },
      12: { wmClass: ["konsole", "Konsole"], netName: "Private", x: 200 },
    };
    const { client, wire, control } = watchedControl(t, { windows, stacking: [11, 12], active: 11 });
    const text = change === "spare mapping" ? "Ω" : "notes";
    const actions = [
      { type: "click", x: 10, y: 5 }, { type: "key", keys: "ctrl+a" },
      { type: "type", text },
    ];
    if (change !== "last character") actions.push({ type: "key", keys: "Tab" });
    const pending = control.handle({ action: "act", sameWindow: true, screenshot: false, actions });
    await tick();
    const [approval] = control.status().approvals;
    assert.equal(approval.app, "Notes");
    const focusOut = () => {
      client.active = 12;
      wire.emit("event", { type: EVENT.FocusOut, data: X11Client.words(0, 11) });
    };
    const mapping = client.keyboardMapping;
    client.keyboardMapping = async (...args) => {
      const layout = await mapping(...args);
      // The active property can change before the notification arrives.
      if (change === "mapping") client.active = 12;
      return layout;
    };
    const send = client.fakeInput;
    client.fakeInput = (...args) => {
      send(...args);
      const [, type, code] = args;
      if (type !== XTEST.KeyPress) return;
      if (change === "Ctrl down" && code === KEY.ctrl) focusOut();
      if (change === "first character" && code === keycodeOf(0x6e)) client.active = 12;
      if (change === "last character" && code === keycodeOf(0x73)) focusOut();
      if (change === "identity" && code === keycodeOf(0x6e)) {
        client.atoms.set("WM_CLASS", 91);
        windows[11].wmClass = ["konsole", "Konsole"];
        wire.emit("event", { type: EVENT.PropertyNotify, data: X11Client.words(0, 11, 91) });
      }
    };
    client.sync = async () => {
      if (change === "spare mapping" && client.mappings.length === 1) focusOut();
    };
    control.answer(approval.id, "allow");
    const { result } = await pending;
    const expected = [["motion", 20, 10], [XTEST.ButtonPress, 1], [XTEST.ButtonRelease, 1]];
    const shortcut = change === "mapping" || change === "Ctrl down";
    if (change === "Ctrl down") expected.push(press(KEY.ctrl), release(KEY.ctrl));
    if (!shortcut) {
      const a = keycodeOf(0x61);
      expected.push(press(KEY.ctrl), press(a), release(a), release(KEY.ctrl));
      if (change === "spare mapping") expected.push(["map", SPARE, keysymFor("Ω")], ["map", SPARE, null]);
      else for (const c of change === "last character" ? text : "n") {
        const code = keycodeOf(c.charCodeAt(0));
        expected.push(press(code), release(code));
      }
    }
    assert.deepEqual(client.log, expected);
    assert.equal(result.done, shortcut ? 1 : change === "last character" ? 3 : 2);
    assert.equal(result.targetChanged, true);
    if (change === "first character" || change === "identity") assert.match(result.stopped, /1 of 5/);
    assert.equal(result.windows.find((w) => w.focused).title, "(hidden)");
    assert.equal(wire.listenerCount("event"), 1, "only resize monitoring remains");
    assert.equal(wire.listenerCount("x11-error"), 0);
  });
}

for (const modifier of ["ctrl", "shift"]) {
  test(`guarded keyboard input releases ${modifier} on asynchronous FocusOut before the next press`, async (t) => {
    const { client, wire, control } = watchedControl(t, {
      windows: {
        11: { wmClass: ["Navigator", "firefox"] },
        12: { wmClass: ["konsole", "Konsole"], x: 200 },
      },
      stacking: [11, 12], active: 11,
    });
    // The server has redirected input, but the window manager still reports
    // the old active window. Deliver FocusOut ahead of the next sync reply.
    const send = client.fakeInput;
    client.sync = tick;
    client.fakeInput = (...args) => {
      send(...args);
      if (args[1] === XTEST.KeyPress && args[2] === KEY[modifier]) {
        setImmediate(() => {
          wire.emit("event", { type: EVENT.FocusOut, data: X11Client.words(0, 11) });
          if (modifier === "ctrl") client.active = 12;
        });
      }
    };
    const typing = modifier === "shift";
    const result = await guardedInput(control, typing ? { type: "type", text: "hI" } : { type: "key", keys: "ctrl+a" });
    const expected = typing ? [press(KEY.h), release(KEY.h)] : [];
    assert.deepEqual(client.log, [...expected, press(KEY[modifier]), release(KEY[modifier])]);
    assert.equal(result.targetChanged, true);
    assert.equal(result.done, 0);
    if (typing) assert.match(result.stopped, /1 of 2/);
    assert.equal(wire.listenerCount("event"), 1);
    assert.equal(wire.listenerCount("x11-error"), 0);
  });
}

test("a guarded shortcut releases Ctrl when X11 rejects it during the focus check", async (t) => {
  const { client, wire, control } = watchedControl(t, {
    windows: { 11: { wmClass: ["Navigator", "firefox"] } },
    stacking: [11], active: 11,
  });
  client.sync = async () => {
    if (client.log.length === 1) wire.emit("x11-error", { major: 0, code: 2 });
  };
  const result = await guardedInput(control, { type: "key", keys: "ctrl+a" });
  assert.deepEqual(client.log, [press(KEY.ctrl), release(KEY.ctrl)]);
  assert.equal(result.done, 0);
  assert.match(result.driverError, /X11 rejected keyboard input/);
  assert.equal(wire.listenerCount("x11-error"), 0);
});

for (const change of ["shortcut mapping", "typing mapping", "Ctrl down", "first character", "Shift down"]) {
  test(`guarded keyboard input stops when the same PID starts Konsole during ${change}`, async (t) => {
    let program = "notes";
    const { client, wire, control } = watchedControl(t, {
      windows: { 11: { wmClass: ["Navigator", "firefox"], pid: 42, netName: "Private" } },
      stacking: change === "Shift down" ? null : [11], active: 11,
    }, (pid) => pid === 42 ? [program] : []);
    const mapping = client.keyboardMapping;
    client.keyboardMapping = async (...args) => {
      const layout = await mapping(...args);
      if (change.endsWith("mapping")) program = "konsole";
      return layout;
    };
    const send = client.fakeInput;
    const trigger = { "Ctrl down": KEY.ctrl, "Shift down": KEY.shift, "first character": KEY.h }[change];
    client.fakeInput = (...args) => {
      send(...args);
      if (args[1] === XTEST.KeyPress && args[2] === trigger) program = "konsole";
    };
    const shortcut = change === "shortcut mapping" || change === "Ctrl down";
    const text = change === "Shift down" ? "hIabc" : "hello";
    const result = await guardedInput(control, shortcut ? { type: "key", keys: "ctrl+a" } : { type: "type", text });
    const expected = change === "Shift down" ? [press(KEY.h), release(KEY.h)] : [];
    if (trigger) expected.push(press(trigger), release(trigger));
    assert.deepEqual(client.log, expected);
    assert.equal(result.done, 0);
    assert.equal(result.targetChanged, true);
    if (!shortcut) assert.match(result.stopped, trigger ? /1 of 5/ : /0 of 5/);
    assert.equal(result.windows.find((w) => w.focused).title, "(hidden)");
    assert.equal(wire.listenerCount("event"), 1);
    assert.equal(wire.listenerCount("x11-error"), 0);
  });
}

for (const action of [{ type: "key", keys: "ctrl+a" }, { type: "type", text: "notes" }]) {
  test(`a guarded ${action.type} refuses input when its X11 watch fails`, async (t) => {
    const { client, control, wire } = watchedControl(t, {
      windows: { 11: { wmClass: ["Navigator", "firefox"] } }, active: 11,
    });
    client.selectInput = (id, mask) => {
      if (id === 11 && (mask & MASK.FocusChange)) {
        queueMicrotask(() => wire.emit("x11-error", { sequence: 23 }));
        return 23;
      }
      return 24;
    };
    const result = await guardedInput(control, action);
    assert.equal(result.done, 0);
    assert.equal(result.targetChanged, true);
    assert.deepEqual(client.log, []);
    assert.equal(wire.listenerCount("event"), 1);
    assert.equal(wire.listenerCount("x11-error"), 0);
  });
}

test("a focused close-up click releases the X11 watches after dispatch", async (t) => {
  const { client, wire, allow } = await closeUpAtApproval(t, true);
  const result = await allow();
  assert.equal(result.done, 2);
  assert.deepEqual(client.log, [["motion", 1101, 252], [XTEST.ButtonPress, 1], [XTEST.ButtonRelease, 1], ["motion", 20, 20]]);
  assert.equal(wire.listenerCount("event"), 1);
  assert.equal(wire.listenerCount("x11-error"), 0);
  assert.deepEqual(client.selectInput.mock.calls.slice(-2).map((call) => call.arguments), [[ROOT, MASK.StructureNotify], [11, 0]]);
});

// Inject an event with the first pointer reply after the final window scan.
// The reply still reports the approved pixel, even if the event redirects it.
function onPressConfirmation(client, after, change) {
  const { attributes, pointer } = client;
  let scanned = false;
  client.attributes = (id) => {
    if (client.log.at(-1)?.[0] === after) scanned = true;
    return attributes(id);
  };
  client.pointer = async () => {
    const point = await pointer();
    if (scanned) {
      client.pointer = pointer;
      change(point);
    }
    return point;
  };
}

test("a focused double-click checks X11 events before the second press and releases its watch", async (t) => {
  const { client, wire, allow } = await closeUpAtApproval(t, true, "double_click");
  onPressConfirmation(client, XTEST.ButtonRelease, () => {
    const event = Buffer.alloc(32);
    event[0] = EVENT.ConfigureNotify;
    event.writeUInt32LE(11, 4);
    event.writeUInt32LE(11, 8);
    wire.receive(event);
  });
  const result = await allow();
  assert.equal(result.done, 0);
  assert.equal(result.targetChanged, true);
  assert.match(result.stopped, /confirmed 1 of 2 clicks/);
  assert.deepEqual(client.log, [["motion", 1101, 252], [XTEST.ButtonPress, 1], [XTEST.ButtonRelease, 1]]);
  assert.equal(wire.listenerCount("event"), 1);
  assert.equal(wire.listenerCount("x11-error"), 0);
});

for (const type of ["click", "right_click", "middle_click", "double_click"]) {
  test(`a terminal covering a rectangular close-up during final X11 confirmation stops ${type}`, async (t) => {
    const { client, wire, allow } = await closeUpAtApproval(t, false, type);
    const second = type === "double_click";
    onPressConfirmation(client, second ? XTEST.ButtonRelease : "motion", () => {
      // The scan saw Firefox. Konsole moves one pixel left as the reply arrives.
      const { translate } = client;
      client.translate = async (id) => id === 13 ? { x: 1101, y: 200 } : translate(id);
      const event = Buffer.alloc(32);
      event[0] = EVENT.ConfigureNotify;
      event.writeUInt32LE(ROOT, 4);
      event.writeUInt32LE(13, 8);
      event.writeInt16LE(1101, 16);
      event.writeInt16LE(200, 18);
      wire.receive(event);
    });
    const result = await allow();
    const expected = [["motion", 1101, 252]];
    if (second) expected.push([XTEST.ButtonPress, 1], [XTEST.ButtonRelease, 1]);
    assert.deepEqual(client.log, expected);
    assert.equal(result.done, 0);
    assert.equal(result.targetChanged, true);
    assert.match(result.stopped, second ? /confirmed 1 of 2 clicks/ : /confirmed 0 of 1 click/);
    assert.equal(wire.listenerCount("event"), 1);
    assert.equal(wire.listenerCount("x11-error"), 0);
    assert.deepEqual(client.selectInput.mock.calls.slice(-2).map((call) => call.arguments), [[ROOT, MASK.StructureNotify], [11, 0]]);
  });
}

test("a window appearing over a rectangular desktop pixel stops the X11 press", async (t) => {
  const { client, wire, allow } = await closeUpAtApproval(t, false, "right_click", true);
  onPressConfirmation(client, "motion", () => {
    const event = Buffer.alloc(32);
    event[0] = EVENT.MapNotify;
    event.writeUInt32LE(ROOT, 4);
    event.writeUInt32LE(14, 8);
    wire.receive(event);
  });
  const result = await allow();
  assert.deepEqual(client.log, [["motion", 901, 252]]);
  assert.equal(result.targetChanged, true);
  const subscriptions = client.selectInput.mock.calls.map((call) => call.arguments);
  assert.ok(subscriptions.every(([id]) => id === ROOT));
  const required = MASK.SubstructureNotify | MASK.PointerMotion | MASK.LeaveWindow;
  assert.ok(subscriptions.some(([, mask]) => (mask & required) === required));
  assert.deepEqual(subscriptions.at(-1), [ROOT, MASK.StructureNotify]);
});

test("a rejected X11 window watch blocks focused input even when the scan still finds the dialog", async (t) => {
  const { client, wire, allow } = await closeUpAtApproval(t, true);
  const attributes = client.attributes;
  client.attributes = async (id) => {
    const subscription = client.selectInput.mock.calls.find(({ arguments: [window] }) => window === 11);
    if (subscription) wire.emit("x11-error", { sequence: subscription.result });
    return attributes(id);
  };
  const result = await allow();
  assert.deepEqual(client.log, []);
  assert.equal(result.done, 0);
  assert.equal(result.targetChanged, true);
  assert.equal(wire.listenerCount("x11-error"), 0);
});

for (const [name, eventType, focused] of [
  ["motion", EVENT.MotionNotify, true], ["leave", EVENT.LeaveNotify, true],
  ["motion", EVENT.MotionNotify, false], ["leave", EVENT.LeaveNotify, false],
]) {
  test(`a one-pixel X11 ${name} event with the last pointer reply prevents ${focused ? "focused" : "rectangular"} dispatch`, async (t) => {
    const { client, wire, allow } = await closeUpAtApproval(t, focused);
    onPressConfirmation(client, "motion", (point) => {
      const event = Buffer.alloc(32);
      event[0] = eventType;
      event.writeUInt32LE(11, 12);
      event.writeInt16LE(point.x + 1, 20);
      event.writeInt16LE(point.y, 22);
      wire.receive(event);
    });
    const result = await allow();
    assert.deepEqual(client.log, [["motion", 1101, 252]]);
    assert.equal(result.done, 0);
    assert.equal(result.paused, undefined, "moving the mouse doesn't pause Rem");
    assert.match(result.stopped, /pointer isn't where Rem moved it/);
    assert.equal(wire.listenerCount("event"), 1);
  });
}

for (const before of ["move", "press"]) {
  const expected = before === "move" ? [] : [["motion", 1101, 252]];
  test(`a dialog closing during the pointer read after the X11 window scan prevents the ${before}`, async (t) => {
    const { client, wire, stage, allow } = await closeUpAtApproval(t, true);
    const pointer = client.pointer;
    let reads = 0;
    client.pointer = async () => {
      if (stage() === before && ++reads === 3) {
        const event = Buffer.alloc(32);
        event[0] = EVENT.DestroyNotify;
        event.writeUInt32LE(11, 4);
        event.writeUInt32LE(11, 8);
        wire.receive(event);
      }
      return pointer();
    };
    const result = await allow();
    assert.deepEqual(client.log, expected);
    assert.equal(result.done, 0);
    assert.equal(result.targetChanged, true);
    assert.equal(wire.listenerCount("event"), 1, "only the display resize listener remains");
  });

  for (const distance of ["across the screen", "by one pixel"]) {
    test(`a pointer move ${distance} during the X11 geometry read before a close-up ${before} stops input without pausing Rem`, async (t) => {
      const { client, stage, allow } = await closeUpAtApproval(t);
      const geometry = client.geometry;
      client.geometry = async (id) => {
        if (id === ROOT && stage() === before) {
          await tick();
          // Both (600, 400) and the pixel just right of the approved target are terminals.
          const point = before === "press" ? { x: 1102, y: 252 } : { x: 13, y: 34 };
          client.pointer = async () => distance === "by one pixel" ? point : { x: 600, y: 400 };
        }
        return geometry(id);
      };
      const result = await allow();
      assert.deepEqual(client.log, expected);
      assert.equal(result.done, 0);
      assert.equal(result.paused, undefined);
      assert.match(result.stopped, /pointer isn't where Rem moved it/);
    });
  }

  test(`a resize during the X11 pointer read before a close-up ${before} stops further input`, async (t) => {
    const { client, stage, allow } = await closeUpAtApproval(t);
    const pointer = client.pointer;
    client.pointer = async () => {
      if (stage() === before) {
        await tick();
        client.screenWidth = 1920;
        client.screenHeight = 1080;
      }
      return pointer();
    };
    const result = await allow();
    assert.deepEqual(client.log, expected);
    assert.equal(result.done, 0);
    assert.match(result.stopped, /regionRef/);
  });

  test(`a root resize during the final pointer check before a close-up ${before} stops input`, async (t) => {
    const { client, wire, stage, allow } = await closeUpAtApproval(t);
    assert.deepEqual(client.selectInput.mock.calls.map((call) => call.arguments), [[ROOT, MASK.StructureNotify]]);
    const pointer = client.pointer;
    let reads = 0;
    client.pointer = async () => {
      if (stage() === before && ++reads === 2) {
        const event = Buffer.alloc(32);
        event[0] = EVENT.ConfigureNotify;
        event.writeUInt32LE(ROOT, 4);
        event.writeUInt32LE(ROOT, 8);
        event.writeUInt16LE(1920, 20);
        event.writeUInt16LE(1080, 22);
        wire.receive(event);
      }
      return pointer();
    };
    const result = await allow();
    assert.deepEqual(client.log, expected);
    assert.equal(result.done, 0);
    assert.match(result.stopped, /regionRef/);
  });
}

// A rectangular close-up over Firefox for hover and scroll, which need no app
// approval. active: the window with keyboard focus (14 is Notes, away from the pixel).
async function x11Navigation(t, active = 11) {
  const windows = {
    11: { wmClass: ["Navigator", "firefox"], x: 1000, y: 200, width: 102, height: 100 },
    12: { wmClass: ["konsole", "Konsole"], x: 500, y: 350, width: 200, height: 100 },
    13: { wmClass: ["konsole", "Konsole"], x: 1102, y: 200, width: 100, height: 100 },
    14: { wmClass: ["notes", "Notes"], x: 1400, y: 400 },
  };
  const { client, driver } = driverWith({ stacking: [11, 12, 13, 14], active, windows });
  const wire = new X11Client();
  client.on = wire.on.bind(wire);
  client.off = wire.off.bind(wire);
  client.atoms = wire.atoms;
  let sequence = 0;
  client.selectInput = t.mock.fn(() => ++sequence);
  client.image = async (window, x, y, width, height) => ({ width, height, data: Buffer.alloc(width * height * 4) });
  client.screenWidth = 2560;
  client.screenHeight = 1440;
  const control = createComputerControl({ driver, encode: (image) => image, setWatch: () => null });
  t.after(() => control.stop());
  const region = { x: 500, y: 100, width: 100, height: 100 };
  const { result: { regionRef } } = await control.handle({ action: "observe", region });
  trackPointer(client);
  // Pixel (101, 52) of the close-up is native (1101, 252), the last column of Firefox.
  const run = (...actions) => control.handle({ action: "act", screenshot: false, actions });
  return { client, wire, windows, control, region, regionRef, run };
}

const scrollAt = (regionRef, amount = 3) => ({ type: "scroll", regionRef, x: 101, y: 52, amount });
const hoverAt = (regionRef) => ({ type: "move", regionRef, x: 101, y: 52 });
const awayMove = { type: "move", x: 10, y: 10 };

test("an X11 close-up hover and scroll land on the native pixel and release the watch", async (t) => {
  const { client, wire, run, regionRef } = await x11Navigation(t);
  const { result } = await run(hoverAt(regionRef), scrollAt(regionRef, 2));
  assert.equal(result.done, 2);
  assert.deepEqual(client.log, [
    ["motion", 1101, 252], ["motion", 1101, 252],
    [XTEST.ButtonPress, 5], [XTEST.ButtonRelease, 5], [XTEST.ButtonPress, 5], [XTEST.ButtonRelease, 5],
  ]);
  assert.equal(wire.listenerCount("event"), 1);
  assert.equal(wire.listenerCount("x11-error"), 0);
  assert.deepEqual(client.selectInput.mock.calls.at(-1).arguments, [11, 0]);
});

for (const type of ["move", "scroll"]) {
  test(`an X11 rectangular close-up refuses a ${type} when Notes covers the pixel before the gate`, async (t) => {
    const { client, windows, run, regionRef } = await x11Navigation(t);
    Object.assign(windows[14], { x: 1101, y: 252, width: 1, height: 1 });
    const action = type === "move" ? hoverAt(regionRef) : scrollAt(regionRef);
    const { result } = await run(action, awayMove);
    assert.deepEqual(client.log, []);
    assert.equal(result.done, 0);
    assert.equal(result.targetChanged, true);
    assert.match(result.stopped, /regionRef/);
  });
}

test("an X11 rectangular close-up skips the scroll when the hover opened a window over the pixel", async (t) => {
  const { client, windows, run, regionRef } = await x11Navigation(t);
  client.sync = async () => {
    if (client.log.length === 1) Object.assign(windows[14], { x: 1101, y: 252 });
  };
  const { result } = await run(hoverAt(regionRef), scrollAt(regionRef), awayMove);
  assert.deepEqual(client.log, [["motion", 1101, 252]]);
  assert.equal(result.done, 1);
  assert.equal(result.targetChanged, true);
  assert.match(result.stopped, /regionRef/);
});

test("an X11 rectangular close-up compares only the chosen pixel with the windows it showed", async (t) => {
  const { client, windows, run, regionRef } = await x11Navigation(t);
  // A second Firefox window covers (1101, 252) but leaves (1100, 252) clear.
  Object.assign(windows[14], { x: 1101, y: 252, wmClass: windows[11].wmClass });
  const { result } = await run({ ...hoverAt(regionRef), x: 100 }, scrollAt(regionRef));
  assert.deepEqual(client.log, [["motion", 1100, 252]]);
  assert.equal(result.done, 1);
  assert.equal(result.targetChanged, true);
});

// A menu or tooltip that the window manager doesn't list (override-redirect), over the
// close-up's pixel (1101, 252) in Firefox.
const popupAt = (windows) => {
  windows[15] = { wmClass: ["Popup", "firefox"], popup: true, x: 1060, y: 240, width: 80, height: 40 };
};
const mapped = (id) => {
  const event = Buffer.alloc(32);
  event[0] = EVENT.MapNotify;
  event.writeUInt32LE(ROOT, 4);
  event.writeUInt32LE(id, 8);
  return event;
};

for (const type of ["move", "scroll"]) {
  test(`an X11 rectangular close-up refuses a ${type} when a popup outside the managed stacking list covers the pixel before movement`, async (t) => {
    const { client, windows, run, regionRef } = await x11Navigation(t);
    popupAt(windows);
    const action = type === "move" ? hoverAt(regionRef) : scrollAt(regionRef);
    const { result } = await run(action, awayMove);
    assert.deepEqual(client.log, []);
    assert.equal(result.done, 0);
    assert.equal(result.targetChanged, true);
    assert.match(result.stopped, /regionRef/);
  });
}

test("an X11 rectangular close-up skips the scroll when a popup outside the managed stacking list maps over the pixel during the hover", async (t) => {
  const { client, wire, windows, run, regionRef } = await x11Navigation(t);
  let sent = false;
  client.sync = async () => {
    // The hover's motion is out. The menu maps over the pixel, and its MapNotify arrives
    // while the move is still being confirmed.
    if (client.log.length === 1 && !sent) {
      sent = true;
      popupAt(windows);
      wire.receive(mapped(15));
    }
  };
  const { result } = await run(hoverAt(regionRef), scrollAt(regionRef), awayMove);
  assert.equal(sent, true);
  assert.deepEqual(client.log, [["motion", 1101, 252]]);
  assert.equal(result.done, 1);
  assert.equal(result.targetChanged, true);
  assert.match(result.stopped, /regionRef/);
  assert.equal(wire.listenerCount("event"), 1);
  assert.equal(wire.listenerCount("x11-error"), 0);
});

test("an X11 rectangular close-up hovers and scrolls in a popup it showed, and still lists only managed windows", async (t) => {
  const { client, windows, control, region, run } = await x11Navigation(t);
  popupAt(windows);
  // A fresh close-up shows the menu at the pixel, so hover and scroll go to it.
  const observed = await control.handle({ action: "observe", region });
  assert.equal(observed.result.windows.length, 4, "the reply lists the four managed windows, not the menu");
  const { regionRef } = observed.result;
  const { result } = await run(hoverAt(regionRef), scrollAt(regionRef, 1));
  assert.equal(result.done, 2);
  assert.deepEqual(client.log, [["motion", 1101, 252], ["motion", 1101, 252], [XTEST.ButtonPress, 5], [XTEST.ButtonRelease, 5]]);
  // The menu closing invalidates that close-up's pixel.
  windows[15].mapped = false;
  client.log.length = 0;
  const closed = await run(scrollAt(regionRef, 1));
  assert.equal(closed.result.done, 0);
  assert.equal(closed.result.targetChanged, true);
  assert.deepEqual(client.log, []);
});

test("an X11 focused close-up refuses a hover when a popup outside the managed stacking list covers the pixel", async (t) => {
  const { client, windows, control, run } = await x11Navigation(t);
  const { result: { regionRef } } = await control.handle({ action: "observe", focusedWindow: true });
  // Pixel (101, 52) of Firefox's close-up is native (1101, 252).
  popupAt(windows);
  const { result } = await run(hoverAt(regionRef), awayMove);
  assert.deepEqual(client.log, []);
  assert.equal(result.done, 0);
  assert.equal(result.targetChanged, true);
});

for (const stage of ["move", "first step", "second step"]) {
  for (const change of ["focus", "cover", "pointer", "popup"]) {
    test(`an X11 ${change} event during the final pointer read before the close-up ${stage} stops input`, async (t) => {
      // The pixel is in Firefox, while Notes has keyboard focus.
      const { client, wire, windows, run, regionRef } = await x11Navigation(t, 14);
      const expected = stage === "move" ? [] : [["motion", 1101, 252]];
      if (stage === "second step") expected.push([XTEST.ButtonPress, 5], [XTEST.ButtonRelease, 5]);
      const watching = (id) => client.selectInput.mock.calls.findLast((call) => call.arguments[0] === id)?.arguments[1];
      const { pointer } = client;
      let injected = false;
      client.pointer = async () => {
        const point = await pointer();
        // The first pointer reply after the scan that started this stage's watch. The
        // scan saw nothing new, so only the event can stop the input.
        if (!injected && client.log.length === expected.length && watching(11) && (change !== "focus" || watching(14))) {
          injected = true;
          const event = Buffer.alloc(32);
          if (change === "focus") {
            client.active = 11;
            event[0] = EVENT.FocusOut;
            event.writeUInt32LE(14, 4);
          } else if (change === "popup") {
            // Only the event tells: the scan before this pointer read saw no menu.
            popupAt(windows);
            event.set(mapped(15));
          } else if (change === "cover") {
            windows[13].x--;
            event[0] = EVENT.ConfigureNotify;
            event.writeUInt32LE(ROOT, 4);
            event.writeUInt32LE(13, 8);
          } else {
            event[0] = EVENT.MotionNotify;
            event.writeUInt32LE(11, 12);
            event.writeInt16LE(point.x + 1, 20);
            event.writeInt16LE(point.y, 22);
          }
          wire.receive(event);
        }
        return point;
      };
      const action = stage === "move" ? hoverAt(regionRef) : scrollAt(regionRef);
      const { result } = await run(action, awayMove);
      assert.equal(injected, true);
      assert.deepEqual(client.log, expected);
      assert.equal(result.done, 0);
      if (change === "pointer") {
        assert.equal(result.paused, undefined, "moving the mouse doesn't pause Rem");
        assert.match(result.stopped, /pointer isn't where Rem moved it/);
      } else assert.equal(result.targetChanged, true);
      if (stage === "first step") assert.match(result.stopped, /0 of 3 scroll steps/);
      if (stage === "second step") assert.match(result.stopped, /1 of 3 scroll steps/);
      assert.equal(wire.listenerCount("event"), 1);
      assert.equal(wire.listenerCount("x11-error"), 0);
      for (const id of [11, 14]) {
        const masks = client.selectInput.mock.calls.filter((call) => call.arguments[0] === id);
        assert.ok(masks[0].arguments[1] & MASK.FocusChange);
        assert.equal(masks.at(-1).arguments[1], 0);
      }
    });
  }
}

test("a pointer query reports held buttons separately from keyboard modifiers", async () => {
  const client = new X11Client();
  const reply = Buffer.alloc(32);
  client.request = async () => reply;
  reply.writeUInt16LE(0x1105, 24); // Buttons 1 and 5, Shift and Control.
  assert.equal((await client.pointer()).buttons, 17);
  reply.writeUInt16LE(0x0005, 24);
  assert.equal((await client.pointer()).buttons, 0);
});

test("pointer moves and buttons are XTEST events", async () => {
  const { client, driver } = driverWith();
  await driver.move(300, 200);
  await driver.button(1, true);
  await driver.button(1, false);
  assert.deepEqual(client.log, [["motion", 300, 200], [XTEST.ButtonPress, 1], [XTEST.ButtonRelease, 1]]);
  driver.close();
  assert.equal(client.closed, true);
});

test("windows come from _NET_CLIENT_LIST_STACKING, bottom first, with the active one focused", async () => {
  const { driver } = driverWith({
    stacking: [11, 12, 13, 14, 15, 16],
    active: 12,
    windows: {
      11: { wmClass: ["Navigator", "firefox"], netName: "Docs — Firefox", pid: 501, x: 10, y: 20, width: 800, height: 600 },
      12: { wmClass: ["kwrite", "KWrite"], netName: "", wmName: "notes.txt", pid: 502 },
      13: { wmClass: ["hidden", "Hidden"], netName: "Hidden", mapped: false },
      14: { gone: true },
      15: { wmClass: ["menu", "Menu"], netName: "", popup: true },
      16: { netName: "" }, // unnamed, but a window manager lists it
    },
  });
  const windows = await driver.windows();
  assert.deepEqual(windows.map((window) => window.id), [11, 12, 15, 16], "unmapped and closed windows are skipped");
  assert.deepEqual(windows[0], {
    id: 11, app: "firefox", appInstance: "Navigator", title: "Docs — Firefox", pid: 501,
    popup: false, focused: false, focusedByManager: false, x: 10, y: 20, width: 800, height: 600,
  });
  assert.equal(windows[1].title, "notes.txt", "WM_NAME stands in for an empty _NET_WM_NAME");
  assert.equal(windows[1].focused, true);
  assert.equal(windows[2].popup, true);
  assert.equal(windows[3].app, "");
});

// A reparenting window manager: Firefox (11) and Konsole (12) sit in frames 101 and 102,
// and a Firefox menu (150) that the window manager doesn't list is stacked between them.
function framedDesktop() {
  const { client, driver } = driverWith({
    stacking: [11, 12], active: 11,
    windows: {
      11: { wmClass: ["Navigator", "firefox"], x: 0, y: 0, width: 800, height: 600 },
      12: { wmClass: ["konsole", "Konsole"], x: 400, y: 0, width: 400, height: 600 },
      101: { x: 0, y: 0, width: 800, height: 600 },
      102: { x: 400, y: 0, width: 400, height: 600 },
      150: { wmClass: ["Popup", "firefox"], popup: true, x: 100, y: 100, width: 200, height: 300 },
      151: { popup: true, mapped: false },
    },
    tree: { 11: 101, 12: 102, 101: ROOT, 102: ROOT },
  });
  const queryTree = client.queryTree;
  client.queryTree = t => t === ROOT ? { parent: 0, children: [101, 151, 150, 102] } : queryTree(t);
  return { client, driver };
}

test("windows({ popups: true }) adds visible override-redirect menus where X11 stacks them", async () => {
  const { client, driver } = framedDesktop();
  const queryTree = client.queryTree;
  let trees = 0;
  client.queryTree = (window) => { trees++; return queryTree(window); };
  assert.deepEqual((await driver.windows()).map(({ id }) => id), [11, 12], "the usual list leaves menus out");
  assert.equal(trees, 0, "the usual scan reads no window tree");
  const stack = await driver.windows({ popups: true });
  assert.deepEqual(stack.map(({ id }) => id), [11, 150, 12]);
  assert.deepEqual(stack.map(({ unmanaged }) => unmanaged), [undefined, true, undefined]);
  assert.equal(stack[1].popup, true);
  assert.equal(stack[1].app, "firefox");
});

test("windows({ popups: true }) refuses to guess when a managed window's frame can't be found", async () => {
  const { client, driver } = framedDesktop();
  const queryTree = client.queryTree;
  // Konsole's frame is gone from the root's children, as when it maps during the reads.
  client.queryTree = (window) => window === ROOT ? { parent: 0, children: [101, 150] } : queryTree(window);
  await assert.rejects(driver.windows({ popups: true }), /on top of a menu or tooltip/);
  // A caller that only hides and refuses by popups gets them on top instead.
  assert.deepEqual((await driver.windows({ popups: "guard" })).map(({ id }) => id), [11, 12, 150]);
});

test("a launcher or screen lock the window manager doesn't list is hidden from pictures and refuses clicks and keys", async (t) => {
  const windows = {
    11: { wmClass: ["Navigator", "firefox"], pid: 503, x: 0, y: 0, width: 12, height: 8 },
    20: { wmClass: ["rofi", "Rofi"], pid: 504, popup: true, x: 2, y: 2, width: 4, height: 2 },
    21: { wmClass: ["plasmashell", "plasmashell"], pid: 505, popup: true, x: 8, y: 6, width: 2, height: 1 },
  };
  const client = fakeClient({ windows, stacking: [11], active: 11 });
  client.queryTree = async (id) => id === ROOT ? { parent: 0, children: [11, 20, 21] } : { parent: ROOT, children: [] };
  client.screenWidth = 12;
  client.screenHeight = 8;
  client.image = async (id, x, y, width, height) => ({ width, height, depth: 24, data: Buffer.alloc(width * height * 4, 200) });
  const driver = createX11Driver({ client, wait: async () => {} });
  driver.controls = null;
  const control = createComputerControl({ driver, encode: (image) => image, permissions: () => ({ seen: true, auto: true }),
    programNames: (pid) => [{ 503: "firefox", 504: "rofi", 505: "plasmashell" }[pid]] });
  t.after(() => control.stop());
  const act = async (action) => (await control.handle({ action: "act", screenshot: false, actions: [{ intent: "Try it", ...action }] })).result;
  const { result, image } = await control.handle({ action: "observe", screenshot: true });
  const pixel = (x, y) => image.data[4 * (y * image.width + x)];
  assert.deepEqual([pixel(0, 0), pixel(3, 3), pixel(8, 6)], [200, 42, 42], "the launcher and the shell's popup are hidden, the browser isn't");
  assert.deepEqual(result.windows.map(({ app }) => app), ["firefox"]);
  for (const action of [{ type: "click", x: 3, y: 3 }, { type: "type", text: "konsole" }, { type: "key", keys: "t" }]) {
    const refused = await act(action);
    assert.equal(refused.done, 0, action.type);
    assert.match(refused.stopped, /doesn't control an app launcher/, action.type);
  }
  client.pointer = async () => ({ x: 10, y: 1 });
  const beside = await act({ type: "click", x: 10, y: 1 });
  assert.equal(beside.done, 1, `a click beside it still works: ${beside.stopped}`);
  // The shell's own popup, such as a notification, doesn't take the keyboard.
  windows[20].mapped = false;
  assert.equal((await act({ type: "key", keys: "t" })).done, 1);
  Object.assign(windows[20], { mapped: true, wmClass: ["i3lock", "i3lock"], x: 0, y: 0, width: 12, height: 8 });
  assert.match((await act({ type: "key", keys: "t" })).stopped, /doesn't control (?:a password prompt|an app launcher)/);
});

test("a window's pid comes from XRes, one request per scan, and falls back to _NET_WM_PID", async () => {
  const windows = {
    11: { wmClass: ["notes", "Notes"], netName: "Notes", pid: 501 },
    12: { wmClass: ["notes", "Notes"], netName: "Remote", pid: 502 },
    13: { wmClass: ["notes", "Notes"], netName: "Lying", pid: 503 },
  };
  const { client, driver } = driverWith({ stacking: [11, 12, 13], active: 13, windows });
  const lookups = [];
  const asked = [];
  let failure = null;
  client.extension = async (name) => { lookups.push(name); return 147; };
  client.clientPids = async (opcode, ids) => {
    asked.push([opcode, ids]);
    if (failure) throw failure;
    return new Map([[11, 9011], [13, 9013]]); // None for window 12.
  };
  const pids = async () => (await driver.windows()).map((window) => window.pid);
  assert.deepEqual(await pids(), [9011, 502, 9013], "XRes wins; a window it has no pid for keeps its own");
  assert.deepEqual(asked, [[147, [11, 12, 13]]], "one XRes request covers the whole scan");
  client.active = 11;
  assert.equal((await driver.focusedWindow(11, () => true)).pid, 9011, "the focused-window shortcut asks XRes too");
  assert.deepEqual(asked.at(-1), [147, [11]]);
  assert.deepEqual(lookups, ["X-Resource"], "the opcode is looked up once per connection");

  failure = Object.assign(new Error("X11 error 1"), { code: 1 });
  assert.deepEqual(await pids(), [501, 502, 503], "a server without QueryClientIds falls back to _NET_WM_PID");
  failure = null;
  const before = asked.length;
  assert.deepEqual(await pids(), [501, 502, 503], "and isn't asked again");
  assert.equal(asked.length, before);

  const other = driverWith({ stacking: [11], windows });
  other.client.extension = async () => 0;
  other.client.clientPids = async () => { throw new Error("must not ask a server without XRes"); };
  assert.deepEqual((await other.driver.windows()).map((window) => window.pid), [501]);
});

for (const count of [64, 65, 100]) {
  test(`all ${count} managed windows keep their order and the focused terminal is blocked and masked in both views`, async (t) => {
    const ids = Array.from({ length: count }, (_, i) => 200 - i);
    const top = ids.at(-1);
    const windows = Object.fromEntries(ids.map((id) => [id, { wmClass: ["notes", "Notes"], netName: `Notes ${id}`, x: 1 }]));
    // A visible pixel of the bottom window is outside the provider's 60 descriptions.
    windows[ids[0]] = { wmClass: ["kitty", "kitty"], width: 1, height: 1 };
    windows[top] = { wmClass: ["kitty", "kitty"], netName: "Private", x: 3, y: 1, width: 2, height: 1 };
    const { client, driver } = driverWith({ windows, active: top });
    const limits = stackingReads(client, (limit) => stackingReply(ids.slice(0, limit), {
      bytesAfter: Math.max(0, count - limit) * 4,
    }));
    client.screenWidth = 6;
    client.screenHeight = 2;
    client.image = async (window, x, y, width, height) => ({ width, height, data: Buffer.alloc(width * height * 4, 88) });
    const control = createComputerControl({ driver, encode: (image) => image });
    t.after(() => control.stop());

    const seen = await driver.windows();
    assert.deepEqual(seen.map((window) => window.id), ids);
    assert.equal(seen.at(-1).focusedByManager, true);
    assert.equal(limits.length, count === 64 ? 1 : 2);
    const full = await control.handle({ action: "observe" });
    assert.equal(full.result.windows[0].focused, true);
    assert.equal(full.result.windows[0].title, "(hidden)");
    assert.deepEqual(full.image.data, Buffer.alloc(48, 88).fill(42, 0, 4).fill(42, 36, 44));
    const region = { x: 2, y: 1, width: 2, height: 1 };
    const closeup = await control.handle({ action: "observe", region });
    assert.deepEqual(closeup.image.data, Buffer.alloc(8, 88).fill(42, 4));
    for (const action of [{ type: "move", x: 3, y: 1 }, { type: "key", keys: "a" }]) {
      const { result } = await control.handle({ action: "act", actions: [action], screenshot: false });
      assert.match(result.stopped, /doesn't control a terminal/);
    }
    assert.deepEqual(client.log, []);
  });
}

test("a changed stack is read again from the bottom, without mixing replies", async () => {
  const { client, driver } = driverWith({ windows: { 11: {}, 12: {}, 13: {} }, active: 13 });
  const limits = stackingReads(client, (limit) => limit === 64
    ? stackingReply([11, 12], { bytesAfter: 4 })
    : stackingReply([12, 11, 13]));
  assert.deepEqual((await driver.windows()).map(({ id }) => id), [12, 11, 13]);
  assert.deepEqual(limits, [64, 4096]);
});

for (const [problem, reply, expectedReads = [64]] of [
  ["still incomplete", () => stackingReply([11], { bytesAfter: 4 }), [64, 4096]],
  ["too many windows", (limit) => stackingReply(Array.from({ length: limit }, (_, i) => 11 + i), {
    bytesAfter: (4097 - limit) * 4,
  }), [64, 4096]],
  ["missing on retry", (limit) => limit === 64
    ? stackingReply([11], { bytesAfter: 4 })
    : stackingReply([], { type: 0, format: 0 }), [64, 4096]],
  ["wrong type", () => stackingReply([11], { type: 6 })],
  ["wrong format", () => stackingReply([11], { format: 16 })],
  ["invalid absence", () => stackingReply([], { type: 0, format: 0, bytesAfter: 4 })],
  ["invalid window", () => stackingReply([11, 0])],
  ["duplicate window", () => stackingReply([11, 11])],
  ["unaligned remainder", () => stackingReply([11], { bytesAfter: 1 })],
  ["short payload", () => stackingReply([11], { count: 2 })],
  ["extra payload", () => stackingReply([11, 12], { count: 1 })],
  ["failed request", () => { throw new Error("X11 error"); }],
]) {
  test(`an unreadable X11 stack (${problem}) prevents capture and input without falling back to the root tree`, async (t) => {
    const { client, driver } = driverWith({ windows: { 11: { netName: "Notes" } }, active: 11 });
    const limits = stackingReads(client, reply);
    const tree = t.mock.method(client, "queryTree");
    const capture = t.mock.method(client, "image");
    const control = createComputerControl({ driver, encode: (image) => image });
    t.after(() => control.stop());
    for (const request of [
      { action: "observe" },
      { action: "observe", region: { x: 2, y: 1, width: 2, height: 1 } },
      { action: "act", actions: [{ type: "move", x: 3, y: 1 }] },
      { action: "act", actions: [{ type: "key", keys: "a" }] },
    ]) {
      await assert.rejects(control.handle(request), /X11/);
      assert.deepEqual(limits.splice(0), expectedReads);
    }
    assert.equal(tree.mock.callCount(), 0);
    assert.equal(capture.mock.callCount(), 0);
    assert.deepEqual(client.log, []);
  });
}

async function startFocusWait(t, options, deps = {}, title) {
  t.mock.timers.enable({ apis: ["Date", "setInterval", "setTimeout"] });
  const { driver, client } = driverWith(options);
  const control = createComputerControl({ driver, ...deps });
  t.after(() => control.stop());
  const wait = {
    client, control,
    async advance(ms) {
      t.mock.timers.tick(ms);
      await tick();
    },
  };
  const condition = title ? { until: "title_contains", title } : { until: "focus_changed" };
  const actions = [{ type: "wait", seconds: 1, ...condition }];
  if (title) {
    wait.scans = t.mock.method(client, "atoms32");
    wait.titles = t.mock.method(client, "text");
    wait.captures = t.mock.method(client, "image");
  }
  control.handle({ action: "act", actions, screenshot: false }).then((reply) => { wait.reply = reply; });
  await tick(); // The initial scan establishes which window had focus.
  return wait;
}

test("a one-second title wait on 64 unchanged managed windows takes at most three full scans", async (t) => {
  const stacking = Array.from({ length: 64 }, (_, i) => 11 + i);
  const windows = Object.fromEntries(stacking.map((id) => [id, { netName: `Notes ${id}`, pid: id }]));
  const programs = t.mock.fn(() => ["notes"]);
  const wait = await startFocusWait(t, { stacking, windows, active: 11 }, { programNames: programs }, "Saved");
  assert.equal(wait.titles.mock.callCount(), 64);
  for (let i = 0; i < 6; i += 1) await wait.advance(150);
  await wait.advance(25);
  await wait.advance(65);
  for (let i = 0; i < 9; i += 1) await wait.advance(1);
  assert.equal(wait.reply, undefined);
  await wait.advance(1);
  const scans = wait.scans.mock.callCount();
  const titles = wait.titles.mock.callCount();
  t.diagnostic(`elapsed=${Date.now()} ms, full scans=${scans}, title reads=${titles}, captures=${wait.captures.mock.callCount()}`);
  assert.equal(Date.now(), 1000);
  assert.equal(wait.reply.result.titleMatched, false);
  assert.equal(wait.reply.result.windows.length, 64);
  assert.equal(wait.captures.mock.callCount(), 0);
  assert.ok(scans <= 3);
  assert.ok(titles <= 220);
  const focusedReads = wait.titles.mock.calls.filter(({ arguments: [id] }) => id === 11).length;
  assert.ok(focusedReads >= 18, "check the focused title on every regular and final poll");
  assert.equal(programs.mock.calls.filter(({ arguments: [pid] }) => pid === 11).length, focusedReads);
});

for (const at of [0, 150, 999, 1000]) {
  test(`a managed title match at ${at} ms returns the complete current list`, async (t) => {
    const windows = { 11: { wmName: at ? "Notes" : "Saved" }, 12: { netName: "Inbox" } };
    const wait = await startFocusWait(t, { stacking: [11, 12], active: 11, windows }, {}, "Saved");
    if (at) {
      if (at > 150) {
        await wait.advance(990);
        await wait.advance(at - 991);
      }
      assert.equal(wait.reply, undefined);
      windows[11].wmName = "Saved";
      windows[12].netName = "New message";
      await wait.advance(at === 150 ? 150 : 1);
    }
    assert.equal(Date.now(), at);
    assert.equal(wait.reply.result.titleMatched, true);
    assert.deepEqual(wait.reply.result.windows.map((w) => w.title), [windows[12].netName, "Saved"]);
    assert.equal(wait.captures.mock.callCount(), 0);
  });
}

for (const change of ["pid", "class", "instance", "unmapped", "focus", "restricted"]) {
  test(`a managed title wait rechecks ${change} before accepting a matching title`, async (t) => {
    const notes = { wmClass: ["notes", "Notes"], pid: 501, netName: "Draft" };
    const options = { stacking: [11, 12], active: 11, windows: { 11: notes, 12: { netName: "Saved" } } };
    let program = "notes";
    const wait = await startFocusWait(t, options, { programNames: () => [program] }, "Saved");
    notes.netName = "Saved private draft";
    if (change === "pid") notes.pid++;
    if (change === "class") notes.wmClass[1] = "Mail";
    if (change === "instance") notes.wmClass[0] = "mail";
    if (change === "unmapped") notes.mapped = false;
    if (change === "restricted") program = "kitty";
    if (change === "focus") {
      // Focus moves while the title reply is in flight.
      wait.titles.mock.mockImplementationOnce(async () => {
        wait.client.active = 12;
        return notes.netName;
      });
    }
    await wait.advance(150);
    assert.equal(wait.reply.result.targetChanged, true);
    assert.equal(wait.reply.result.titleMatched, undefined);
    assert.equal(wait.reply.result.done, 0);
    assert.equal(wait.scans.mock.callCount(), 2);
    if (change === "restricted") assert.doesNotMatch(JSON.stringify(wait.reply), /private draft/);
    assert.equal(wait.captures.mock.callCount(), 0);
  });
}

test("a title wait stops after an unmap even if the same window remaps before the fallback scan", async (t) => {
  const notes = { netName: "Draft", mapped: true };
  const wait = await startFocusWait(t, { stacking: [11], active: 11, windows: { 11: notes } }, {}, "Saved");
  notes.mapped = false;
  wait.scans.mock.mockImplementationOnce(async () => {
    notes.mapped = true;
    notes.netName = "Saved";
    return [11];
  });
  await wait.advance(150);
  assert.equal(wait.scans.mock.callCount(), 2);
  assert.equal(wait.titles.mock.callCount(), 2, "the unmapped window has no title read");
  assert.equal(wait.reply.result.windows[0].title, "Saved");
  assert.equal(wait.reply.result.targetChanged, true);
  assert.equal(wait.reply.result.done, 0);
  assert.equal(wait.reply.result.titleMatched, undefined);
  assert.equal(wait.captures.mock.callCount(), 0);
});

for (const changedAt of ["before", "after"]) {
  test(`a title wait remembers transient focus loss ${changedAt} reading the title`, async (t) => {
    const windows = { 11: { netName: "Draft" }, 12: { netName: "Inbox" } };
    const wait = await startFocusWait(t, { stacking: [11, 12], active: 11, windows }, {}, "Saved");
    windows[11].netName = "Saved";
    const cardinal = wait.client.cardinal;
    const focus = changedAt === "before" ? [12, 11] : [11, 12, 11];
    wait.client.cardinal = async (id, name) => name === "_NET_ACTIVE_WINDOW" ? focus.shift() : cardinal(id, name);
    await wait.advance(150);
    assert.deepEqual(focus, []);
    assert.equal(wait.reply.result.targetChanged, true);
    assert.equal(wait.reply.result.titleMatched, undefined);
    assert.equal(wait.reply.result.done, 0);
    assert.equal(wait.reply.result.windows.find((w) => w.focused).title, "Saved");
  });
}

for (const [delay, title] of [[1, "Saving"], [6, "Saved"]]) {
  test(`a delayed final title read of ${title} survives the deadline with current bounds`, async (t) => {
    const windows = { 11: { netName: "Draft" }, 12: { netName: "Inbox" } };
    const wait = await startFocusWait(t, { stacking: [11, 12], active: 11, windows }, {}, "Saved");
    for (let i = 0; i < 6; i++) await wait.advance(150);
    windows[12].netName = "New message";
    await wait.advance(25);
    windows[11].x = 150;
    wait.titles.mock.mockImplementation(async (id) => {
      if (id !== 11) return windows[id].netName;
      await new Promise((resolve) => setTimeout(resolve, delay));
      return title;
    });
    await wait.advance(65);
    for (let i = 0; i < 10; i++) {
      assert.equal(wait.reply, undefined);
      await wait.advance(1);
    }
    assert.equal(Date.now(), 1000);
    assert.equal(wait.reply.result.titleMatched, title === "Saved");
    assert.deepEqual(wait.reply.result.windows.map((w) => w.title), ["New message", title]);
    assert.equal(wait.reply.result.windows[1].bounds.x, 100);
    assert.equal(wait.captures.mock.callCount(), 0);
    await wait.advance(10);
    assert.equal(wait.reply.result.titleMatched, title === "Saved");
  });
}

test("an older full scan cannot overwrite a newer verified title while the refresh stalls", async (t) => {
  const windows = { 11: { netName: "Draft" }, 12: { netName: "Inbox" } };
  const wait = await startFocusWait(t, { stacking: [11, 12], active: 11, windows }, {}, "Saved");
  await wait.advance(900);
  const previous = Promise.withResolvers();
  wait.titles.mock.mockImplementationOnce(() => previous.promise);
  await wait.advance(25);
  windows[11].netName = "Saved";
  const refresh = Promise.withResolvers();
  wait.scans.mock.mockImplementationOnce(() => refresh.promise);
  await wait.advance(65);
  previous.resolve("Draft");
  await wait.advance(1);
  assert.equal(wait.reply.result.titleMatched, true);
  assert.deepEqual(wait.reply.result.windows.map((w) => w.title), ["Inbox", "Saved"]);
  refresh.resolve([11, 12]);
  await wait.advance(0);
});

test("a restriction during the reply scan overrides an earlier verified match", async (t) => {
  const notes = { netName: "Draft", wmClass: ["notes", "Notes"] };
  const wait = await startFocusWait(t, { stacking: [11], active: 11, windows: { 11: notes } }, {}, "Saved");
  await wait.advance(900);
  await wait.advance(25);
  notes.netName = "Saved private draft";
  wait.scans.mock.mockImplementationOnce(async () => {
    notes.wmClass = ["kitty", "kitty"];
    return [11];
  });
  await wait.advance(65);
  assert.equal(wait.reply.result.targetChanged, true);
  assert.equal(wait.reply.result.windows[0].title, "(hidden)");
  assert.doesNotMatch(JSON.stringify(wait.reply), /private draft|titleMatched/);
});

test("a title wait stops even if the original PID returns during the confirming scan", async (t) => {
  const notes = { netName: "Notes", pid: 501 };
  const wait = await startFocusWait(t, { stacking: [11], active: 11, windows: { 11: notes } }, {
    programNames: () => ["notes"],
  }, "Saved");
  notes.pid = 502;
  wait.scans.mock.mockImplementationOnce(async () => {
    notes.pid = 501;
    notes.netName = "Saved";
    return [11];
  });
  await wait.advance(150);
  assert.equal(wait.reply.result.targetChanged, true);
  assert.equal(wait.reply.result.titleMatched, undefined);
  assert.equal(wait.reply.result.windows[0].title, "Saved");
});

test("a late restriction invalidates even a pending full scan of the previous title", async (t) => {
  const notes = { netName: "Draft", wmClass: ["notes", "Notes"] };
  const wait = await startFocusWait(t, { stacking: [11], active: 11, windows: { 11: notes } }, {}, "Saved");
  await wait.advance(900);
  const oldTitle = Promise.withResolvers();
  wait.titles.mock.mockImplementationOnce(() => oldTitle.promise);
  await wait.advance(25);
  assert.equal(wait.scans.mock.callCount(), 2);
  assert.equal(wait.reply, undefined);
  notes.wmClass = ["kitty", "kitty"];
  const scan = Promise.withResolvers();
  wait.scans.mock.mockImplementationOnce(() => scan.promise);
  await wait.advance(65);
  oldTitle.resolve("Draft");
  await wait.advance(0);
  await wait.advance(10);
  assert.equal(wait.reply.result.targetChanged, true);
  assert.match(wait.reply.result.observationError, /window scan/);
  assert.equal(wait.reply.result.windows, undefined);
  scan.resolve([11]);
  await wait.advance(0);
  assert.doesNotMatch(JSON.stringify(wait.reply), /Draft|titleMatched/);
});

for (const managed of [true, false]) {
  test(`a title wait uses keyboard focus when the active property is ${managed ? "lost" : "absent"}`, async (t) => {
    const windows = { 11: { netName: "Notes" }, 12: { netName: "Inbox" } };
    const wait = await startFocusWait(t, {
      stacking: managed ? [11, 12] : null, active: managed ? 11 : 0,
      focus: 111, tree: { 111: 11, 11: ROOT }, windows,
    }, {}, "Saved");
    wait.client.active = 0;
    await wait.advance(150);
    assert.equal(wait.scans.mock.callCount(), 2);
    windows[11].netName = "Saved";
    await wait.advance(150);
    assert.equal(wait.reply.result.titleMatched, true);
    assert.equal(wait.scans.mock.callCount(), 3);
  });
}

for (const stop of [true, false]) {
  test(`a stalled focused title read cannot outlast ${stop ? "Stop" : "the original deadline"}`, async (t) => {
    const windows = { 11: { netName: "Notes" }, 12: { netName: "Inbox" } };
    const wait = await startFocusWait(t, { stacking: [11, 12], active: 11, windows }, {}, "Saved");
    const title = Promise.withResolvers();
    wait.titles.mock.mockImplementation(() => title.promise);
    await wait.advance(150);
    assert.equal(wait.scans.mock.callCount(), 1);
    assert.equal(wait.titles.mock.callCount(), 3);
    if (stop) wait.control.stop();
    await wait.advance(stop ? 0 : 850);
    assert.equal(Date.now(), stop ? 150 : 1000);
    if (stop) assert.match(wait.reply.result.stopped, /stopped/);
    else {
      assert.equal(wait.reply.result.titleMatched, false);
      assert.match(wait.reply.result.observationError, /window scan/);
      assert.equal(wait.reply.result.windows, undefined);
    }
    const scans = wait.scans.mock.callCount();
    title.resolve("Saved");
    await wait.advance(0);
    await wait.advance(1000);
    assert.equal(wait.scans.mock.callCount(), scans);
    assert.equal(wait.captures.mock.callCount(), 0);
    assert.equal(wait.reply.result.titleMatched, stop ? undefined : false);
  });
}

test("a one-second focus wait on 12 unchanged managed windows takes at most two more scans", async (t) => {
  const stacking = Array.from({ length: 12 }, (_, i) => 11 + i);
  const windows = Object.fromEntries(stacking.map((id) => [id, { netName: `Notes ${id}`, pid: id }]));
  const programs = t.mock.fn(() => ["notes"]);
  const wait = await startFocusWait(t, { stacking, windows, active: 11 }, { programNames: programs });
  assert.equal(programs.mock.callCount(), 12);
  const scans = t.mock.method(wait.client, "atoms32");
  const titles = t.mock.method(wait.client, "text");
  const reads = t.mock.method(wait.client, "cardinal");
  for (let i = 0; i < 6; i += 1) await wait.advance(150);
  await wait.advance(90);
  for (let i = 0; i < 9; i += 1) await wait.advance(1);
  assert.equal(wait.reply, undefined);
  await wait.advance(1);
  assert.equal(Date.now(), 1000);
  assert.deepEqual(wait.reply.result, { done: 1 });
  const activeReads = reads.mock.calls.filter((call) => call.arguments[1] === "_NET_ACTIVE_WINDOW").length;
  t.diagnostic(`After the baseline, active-window reads=${activeReads}, full scans=${scans.mock.callCount()}, title reads=${titles.mock.callCount()}`);
  assert.ok(scans.mock.callCount() <= 2);
  assert.ok(titles.mock.callCount() <= 24);
  assert.ok(programs.mock.callCount() <= 36);
  assert.equal(activeReads, 17, "six regular polls and a check every millisecond from 990 through 1000");
});

test("a changed X11 focus needs a fresh permission check even if the new window stays active", async (t) => {
  const windows = { 11: { netName: "Notes" }, 12: { netName: "Inbox", pid: 501 } };
  const wait = await startFocusWait(t, { stacking: [11, 12], windows, active: 11 }, {
    programNames: (pid) => pid === 502 ? ["kitty"] : ["mail"],
  });
  windows[12] = { netName: "Private", pid: 502 };
  wait.client.active = 12;
  await wait.advance(150);
  assert.equal(wait.reply, undefined);
  windows[12] = { netName: "Export", pid: 501 };
  await wait.advance(150);
  assert.equal(wait.reply.result.focusChanged, true);
  assert.equal(wait.reply.result.windows.find((window) => window.focused).title, "Export");
});

for (const managed of [true, false]) {
  const missing = managed ? "the active-window property disappears" : "there is no window manager";
  test(`a focus wait follows keyboard focus when ${missing}`, async (t) => {
    const wait = await startFocusWait(t, {
      stacking: managed ? [11, 12] : null, active: managed ? 11 : 0,
      focus: 111, tree: { 111: 11, 11: ROOT, 121: 12, 12: ROOT },
      windows: { 11: { netName: "Notes" }, 12: { netName: "Export" } },
    });
    wait.client.active = 0;
    wait.client.inputFocus = async () => 121;
    await wait.advance(150);
    assert.equal(wait.reply.result.focusChanged, true);
    assert.equal(wait.reply.result.windows.find((window) => window.focused).title, "Export");
  });
}

test("a restricted initial window and unknown focus both require full scans", async (t) => {
  const windows = { 11: { netName: "Private", wmClass: ["kitty", "kitty"] }, 12: { netName: "Notes" } };
  const wait = await startFocusWait(t, { stacking: [11, 12], active: 11, windows });
  const scans = t.mock.method(wait.client, "atoms32");
  await wait.advance(150);
  wait.client.active = 0;
  await wait.advance(150);
  assert.equal(scans.mock.callCount(), 2);
  assert.equal(wait.reply, undefined);
  wait.client.active = 12;
  await wait.advance(150);
  assert.equal(wait.reply.result.focusChanged, true);
  assert.equal(wait.reply.result.windows.find((window) => window.focused).title, "Notes");
  assert.equal(wait.reply.result.windows.at(-1).title, "(hidden)");
});

test("a stalled X11 active-window read cannot restart a scan after Stop", async (t) => {
  const wait = await startFocusWait(t, { stacking: [11], active: 11, windows: { 11: { netName: "Notes" } } });
  const active = Promise.withResolvers();
  const reads = t.mock.method(wait.client, "cardinal", () => active.promise);
  await wait.advance(150);
  assert.equal(reads.mock.callCount(), 1);
  wait.control.stop();
  await wait.advance(0);
  assert.match(wait.reply.result.stopped, /stopped/);
  const scans = t.mock.method(wait.client, "atoms32");
  active.resolve(12);
  await wait.advance(0);
  t.mock.timers.runAll();
  assert.equal(Date.now(), 150);
  assert.equal(scans.mock.callCount(), 0);
});

for (const stalled of [false, true]) {
  const expected = stalled ? "times out if the title read stalls" : "returns the focused dialog";
  test(`when Export opens at 4999 ms the X11 wait ${expected} at 5000 ms`, async (t) => {
    t.mock.timers.enable({ apis: ["Date", "setInterval", "setTimeout"] });
    const stacking = [11];
    const { driver, client } = driverWith({
      stacking, active: 11,
      windows: {
        11: { wmClass: ["notes", "Notes"], netName: "Notes" },
        12: { wmClass: ["notes", "Notes"], netName: "Export" },
      },
    });
    const control = createComputerControl({ driver });
    t.after(() => control.stop());
    let reply;
    const actions = [{ type: "wait", seconds: 5, until: "focus_changed" }];
    control.handle({ action: "act", actions, screenshot: false }).then((value) => { reply = value; });
    await tick();
    t.mock.timers.tick(4999);
    await tick();
    assert.equal(reply, undefined);

    const title = Promise.withResolvers();
    const text = client.text;
    let readExport = false;
    client.text = (id) => {
      if (id !== 12) return text(id);
      readExport = true;
      return stalled ? title.promise : text(id);
    };
    stacking.push(12);
    client.active = 12;
    const nextTurn = tick();
    t.mock.timers.tick(1);
    await nextTurn;
    assert.equal(Date.now(), 5000);
    assert.ok(readExport, "the final scan reached the dialog title");
    assert.equal(reply.result.done, 1);
    if (stalled) {
      assert.deepEqual(reply.result, { done: 1 });
      title.resolve("Export");
      await tick();
      assert.deepEqual(reply.result, { done: 1 });
    } else {
      assert.equal(reply.result.focusChanged, true);
      assert.equal(reply.result.windows.find((window) => window.focused).title, "Export");
    }
    control.stop();
    t.mock.timers.runAll();
    assert.equal(Date.now(), 5000);
  });
}

test("window scans overlap at most 20 reads and keep stacking order when replies arrive out of order", async () => {
  const stacking = Array.from({ length: 24 }, (_, index) => 50 - index);
  const windows = Object.fromEntries(stacking.map((id) => [id, { netName: `Title ${id}`, pid: id + 100, x: id }]));
  windows[43].mapped = false;
  windows[40] = { wmName: "Legacy title", pid: 140, x: 40 };
  const { driver, client } = driverWith({ windows, stacking, active: 40 });
  const replies = [];
  const pending = new Map();
  let peak = 0;
  let peakWindows = 0;
  let peakPerWindow = 0;
  let readHidden = false;
  for (const method of ["attributes", "geometry", "translate", "property", "text", "cardinal"]) {
    const read = client[method];
    client[method] = async (id, ...args) => {
      if (id === ROOT) return read(id, ...args);
      if (id === 43 && method !== "attributes") readHidden = true;
      pending.set(id, (pending.get(id) || 0) + 1);
      peakWindows = Math.max(peakWindows, pending.size);
      peakPerWindow = Math.max(peakPerWindow, pending.get(id));
      peak = Math.max(peak, [...pending.values()].reduce((sum, count) => sum + count, 0));
      try {
        await tick();
        if (id === 50) await tick();
        if (method === "geometry") {
          replies.push(id);
          if (id === 27) throw new Error("BadWindow");
        } else if (id === 27 && method !== "attributes") {
          await tick(); // The other replies arrive after BadWindow.
        }
        return await read(id, ...args);
      } finally {
        if (pending.get(id) === 1) pending.delete(id);
        else pending.set(id, pending.get(id) - 1);
      }
    };
  }
  const seen = await driver.windows();
  assert.ok(peakPerWindow > 1, "independent details of one window overlap");
  assert.ok(peakWindows > 1 && peakWindows <= 4, `read ${peakWindows} windows at once`);
  assert.ok(peak <= 20, `saw ${peak} requests in flight`);
  assert.equal(pending.size, 0, "even a closed window's reads finished");
  assert.ok(replies.indexOf(49) < replies.indexOf(50), "a higher window replied first");
  assert.equal(readHidden, false);
  assert.deepEqual(seen.map(({ id, title, pid, x, focused }) => [id, title, pid, x, focused]),
    stacking.filter((id) => id !== 43 && id !== 27).map((id) => [id, id === 40 ? "Legacy title" : `Title ${id}`, id + 100, id, id === 40]));
});

test("the X11 scan masks a denied program and rechecks focus after approval before pressing a key", async (t) => {
  const { client, driver } = driverWith({
    stacking: [11, 12], active: 11,
    windows: {
      11: { wmClass: ["notes", "Notes"], netName: "Allowed", pid: 501, width: 1, height: 1 },
      12: { wmClass: ["other", "Other"], netName: "Private", pid: 502, x: 1, width: 1, height: 1 },
    },
  });
  client.image = async () => ({ width: 2, height: 1, data: Buffer.alloc(8, 0xff) });
  const control = createComputerControl({
    driver, encode: (image) => image,
    programNames: (pid) => pid === 502 ? ["kitty"] : ["notes"],
    overlay: {
      hideMarks() {},
      state(view) {
        const approval = view.approvals?.[0];
        if (!approval) return;
        client.active = 12;
        queueMicrotask(() => control.answer(approval.id, "allow"));
      },
    },
  });
  t.after(() => control.stop());
  const { image, result } = await control.handle({ action: "observe" });
  assert.deepEqual(result.windows.map((window) => window.title), ["(hidden)", "Allowed"]);
  assert.deepEqual(image.data, Buffer.concat([Buffer.alloc(4, 0xff), Buffer.alloc(4, 0x2a)]));
  const key = await control.handle({ action: "act", actions: [{ type: "key", keys: "a" }], screenshot: false });
  assert.match(key.result.stopped, /doesn't control a terminal/);
  assert.deepEqual(client.log, []);
});

test("without a window manager, windows come from the root's children and focus walks up to its top-level window", async () => {
  const { client, driver } = driverWith({
    focus: 2100,
    tree: { 2100: 210, 210: 21, 21: ROOT },
    windows: {
      21: { wmClass: ["tk", "Tk"], netName: "RT target" },
      22: { netName: "" }, // unnamed and not a popup: an input-only or helper window
      23: { popup: true, netName: "" }, // an unnamed menu still counts
      24: { gone: true },
    },
  });
  stackingReads(client, () => stackingReply([], { type: 0, format: 0 }));
  const windows = await driver.windows();
  assert.deepEqual(windows.map((window) => [window.id, window.focused, window.popup]), [[21, true, false], [23, false, true]]);
});

test("without a window manager, a focus window that has closed leaves nothing focused", async () => {
  const { driver } = driverWith({ focus: 999, windows: { 21: { wmClass: ["tk", "Tk"], netName: "RT target" } } });
  const [window] = await driver.windows();
  assert.equal(window.focused, false);
});

test("type() holds Shift for capitals and shifted symbols", async () => {
  const { client, driver } = driverWith();
  await driver.type("Hi!");
  assert.deepEqual(client.log, [
    press(KEY.shift), press(KEY.h), release(KEY.h), release(KEY.shift),
    press(KEY.i), release(KEY.i),
    press(KEY.shift), press(KEY.one), release(KEY.one), release(KEY.shift),
  ]);
  assert.deepEqual(client.mappings, []);
});

for (const [name, ending] of [["CRLF", "\r\n"], ["CR", "\r"], ["LF", "\n"]]) {
  test(`type() sends 100 ${name} breaks as 100 Returns without mapping or waiting`, async () => {
    const client = fakeClient();
    const delays = [];
    const driver = createX11Driver({ client, wait: async (ms) => delays.push(ms) });
    const text = ending.repeat(100);
    assert.equal(await driver.type(text), text.length);
    assert.equal(client.mappings.length, 0);
    assert.deepEqual(delays, []);
    assert.deepEqual(client.log, Array(100).fill([press(KEY.enter), release(KEY.enter)]).flat());
  });
}

test("type() refuses a line break without remapping a spare key when Return is missing", async () => {
  const { client, driver } = driverWith({ rows: ROWS.filter(([symbol]) => symbol !== 0xff0d) });
  await assert.rejects(driver.type("\r\n"), /no Return key/);
  assert.deepEqual(client.log, []);
});

function typingBatch(t, { text = "Ω".repeat(64), actions = [{ type: "type", text }], rows, onPress, wait, autoApprove = true, signal, log }) {
  const client = fakeClient({
    rows, active: 11, stacking: [11, 12],
    windows: { 11: { netName: "Notes" }, 12: { wmClass: ["mail", "Mail"], netName: "Inbox" } },
  });
  const driver = createX11Driver({ client, wait });
  const control = createComputerControl({
    driver, log, encode: (image) => image,
    overlay: {
      hideMarks() {}, mark() {},
      state(view) {
        const approval = view.approvals?.[0];
        if (autoApprove && approval) queueMicrotask(() => control.answer(approval.id, "allow"));
      },
    },
  });
  t.after(() => control.stop());
  const send = client.fakeInput;
  client.fakeInput = (major, type, detail, x, y) => {
    send(major, type, detail, x, y);
    if (type === XTEST.KeyPress) onPress?.(control, detail, client);
  };
  const pending = control.handle({
    action: "act", screenshot: true, actions: [...actions, { type: "move", x: 100, y: 100 }],
  }, undefined, undefined, signal);
  return { client, control, pending };
}

const newTab = { type: "key", keys: "ctrl+t" };
const newTabEvents = [press(KEY.ctrl), press(KEY.t), release(KEY.t), release(KEY.ctrl)];

test("mixed line endings work on a layout without a spare key", async (t) => {
  const rows = ROWS.filter(([symbol]) => symbol !== 0);
  const { client, pending } = typingBatch(t, { text: "h\r\n\ri\n", rows });
  trackPointer(client);
  const { result } = await pending;
  assert.equal(result.done, 2, result.stopped);
  assert.deepEqual(client.log.filter(([type]) => type === XTEST.KeyPress),
    [KEY.h, KEY.enter, KEY.enter, KEY.i, KEY.enter].map(press));
});

test("denying Enter for CRLF prevents even the first line from being typed", async (t) => {
  const { client, control, pending } = typingBatch(t, { text: "h\r\ni", autoApprove: false });
  await tick();
  const [app] = control.status().approvals;
  assert.equal(app.kind, "app");
  control.answer(app.id, "allow");
  await tick();
  const [enter] = control.status().approvals;
  assert.match(enter.text, /press Enter/);
  control.answer(enter.id, "deny");
  const { result } = await pending;
  assert.equal(result.done, 0);
  assert.match(result.stopped, /didn't let Rem press Enter/);
  assert.deepEqual(client.log, []);
});

test("the typing limit counts both characters of CRLF before any input", async (t) => {
  const { client, pending } = typingBatch(t, { text: "i".repeat(1999) + "\r\n" });
  await assert.rejects(pending, /Type between 1 and 2000/);
  assert.deepEqual(client.log, []);
});

for (const event of ["Focus change", "Stop"]) {
  test(`${event} on Return counts both characters of CRLF and skips the next line`, async (t) => {
    const { client, pending } = typingBatch(t, {
      text: "h\r\ni",
      onPress(control, keycode, display) {
        if (keycode !== KEY.enter) return;
        if (event === "Stop") control.stop();
        else display.active = 12;
      },
    });
    const { result } = await pending;
    assert.equal(result.done, 0);
    assert.match(result.stopped, /3 of 4 characters/);
    if (event === "Focus change") assert.match(result.stopped, /Focus moved to Mail/);
    assert.deepEqual(client.log, [press(KEY.h), release(KEY.h), press(KEY.enter), release(KEY.enter)]);
  });
}

test("a lost Return acknowledgement leaves both characters of CRLF unconfirmed", async (t) => {
  const { client, pending } = typingBatch(t, { text: "h\r\ni" });
  client.sync = async () => {
    if (client.log.at(-1)[1] === KEY.enter) throw new Error("Return acknowledgement lost");
  };
  const { result } = await pending;
  assert.equal(result.done, 0);
  assert.match(result.stopped, /confirmed 1 of 4 characters.*character 2.*uncertain/i);
  assert.deepEqual(client.log, [press(KEY.h), release(KEY.h), press(KEY.enter), release(KEY.enter)]);
});

test("disconnect with Ctrl down releases it before another session can send input", async (t) => {
  const caller = new AbortController();
  const { client, control, pending } = typingBatch(t, {
    actions: [newTab], signal: caller.signal, onPress: () => caller.abort(),
  });
  const ack = Promise.withResolvers();
  client.sync = () => ack.promise;
  await tick();
  assert.deepEqual(client.log, [press(KEY.ctrl), release(KEY.ctrl)]);
  control.stop();
  const next = { action: "act", agent: "other", actions: [newTab], screenshot: false };
  const blocked = await control.handle(next);
  ack.resolve();
  assert.equal(blocked.result.done, 0);
  assert.equal((await pending).result.done, 0);
  assert.equal((await control.handle(next)).result.done, 1);
  assert.deepEqual(client.log, [press(KEY.ctrl), release(KEY.ctrl), ...newTabEvents]);
});

for (const [failure, action, held] of [
  ["Ctrl release", newTab, KEY.ctrl],
  ["Ctrl acknowledgement", newTab, KEY.ctrl],
  ["Shift release", { type: "type", text: "Hi" }, KEY.shift],
  ["Shift acknowledgement", { type: "type", text: "Hi" }, KEY.shift],
]) {
  test(`a failed ${failure} after disconnect blocks input until X11 confirms all keys are up`, async (t) => {
    const caller = new AbortController();
    const { client, control, pending } = typingBatch(t, {
      actions: [action], signal: caller.signal, onPress: () => caller.abort(),
    });
    const send = client.fakeInput;
    const failedRelease = failure.endsWith("release");
    client.fakeInput = (major, type, key) => {
      if (failedRelease && type === XTEST.KeyRelease && key === held) throw new Error(failure);
      send(major, type, key);
    };
    if (!failedRelease) client.sync = async () => { throw new Error(failure); };
    await assert.rejects(pending, new RegExp(failure));
    const sent = failedRelease ? [press(held)] : [press(held), release(held)];
    assert.deepEqual(client.log, sent);
    client.sync = async () => {};
    client.fakeInput = send;
    control.stop();
    const next = (action) => control.handle({ action: "act", agent: "other", actions: [action], screenshot: false });
    const key = { type: "key", keys: "i" };
    const reply = Buffer.alloc(40);
    reply[0] = 1;
    reply.writeUInt32LE(2, 4);
    reply[8 + (held >> 3)] = 1 << (held & 7);
    client.allKeysUp = X11Client.prototype.allKeysUp;
    client.request = async (opcode) => {
      assert.equal(opcode, 44, "QueryKeymap");
      return reply;
    };
    assert.equal((await next(key)).result.done, 0);
    assert.equal((await next({ type: "move", x: 100, y: 100 })).result.done, 0);
    reply.fill(0, 8);
    const query = client.request;
    client.request = async () => reply.subarray(0, 32);
    assert.equal((await next({ type: "type", text: "hi" })).result.done, 0);
    client.request = async () => { throw new Error("X11 unavailable"); };
    assert.equal((await next(key)).result.done, 0);
    assert.deepEqual(client.log, sent);
    client.request = query;
    assert.equal((await next(key)).result.done, 1);
    assert.deepEqual(client.log, [...sent, press(KEY.i), release(KEY.i)]);
  });
}

test("a failed key release still attempts every modifier release", async () => {
  const { client, driver } = driverWith();
  const send = client.fakeInput;
  client.fakeInput = (major, type, key) => {
    if (type === XTEST.KeyRelease && key === KEY.t) throw new Error("release failed");
    send(major, type, key);
  };
  await assert.rejects(driver.keys("ctrl+shift+t"), /release failed/);
  assert.deepEqual(client.log, [press(KEY.ctrl), press(KEY.shift), press(KEY.t), release(KEY.shift), release(KEY.ctrl)]);
});

test("an XTEST release error blocks the next batch even when sync succeeds", async (t) => {
  const caller = new AbortController();
  const { client, control, pending } = typingBatch(t, {
    actions: [newTab], signal: caller.signal, onPress: () => caller.abort(),
  });
  const wire = new X11Client();
  client.on = wire.on.bind(wire);
  client.off = wire.off.bind(wire);
  client.sync = async () => {
    const packet = Buffer.alloc(32);
    packet[1] = 2;
    packet[10] = 0; // The injected test connection uses major opcode 0 for XTEST.
    wire.receive(packet);
  };
  await assert.rejects(pending, /X11 rejected keyboard input/);
  assert.equal(wire.listenerCount("x11-error"), 0);
  client.sync = async () => {};
  const blocked = await control.handle({ action: "act", actions: [newTab], screenshot: false });
  assert.equal(blocked.result.done, 0);
  assert.deepEqual(client.log, [press(KEY.ctrl), release(KEY.ctrl)]);
});

test("a keyboard refusal after Ctrl+T counts the shortcut once and leaves all keys up", async (t) => {
  for (const [keys, reason] of [["ctrl+é", /no key for "ctrl\+é"/], ["ctrl+hyperspace", /Unknown key/], ["", /Name a key/]]) {
    const invalid = { type: "key", keys };
    const { client, control, pending } = typingBatch(t, { actions: [newTab, invalid] });
    const { result, image } = await pending;
    assert.equal(result.done, 1);
    assert.equal(control.status().steps, 1);
    assert.match(result.stopped, /action 2.*key/i);
    assert.match(result.stopped, reason);
    assert.match(result.stopped, /inspect the screen before retrying/i);
    assert.ok(image);
    await assert.rejects(control.handle({ action: "act", actions: [invalid] }), reason);
    assert.deepEqual(client.log, newTabEvents);
  }
});

test("a layout refusal while typing counts completed pieces and characters without replay", async (t) => {
  const rows = ROWS.filter((row) => row[0] !== 0);
  const text = "i".repeat(65) + "é";
  const { client, control, pending } = typingBatch(t, { rows, actions: [newTab, { type: "type", text }] });
  const { result } = await pending;
  assert.equal(result.done, 1);
  assert.equal(control.status().steps, 2);
  assert.match(result.stopped, /action 2.*65 of 66 characters/i);
  assert.match(result.stopped, /no free key/);
  assert.match(result.stopped, /inspect the screen before retrying/i);
  assert.deepEqual(client.log, [...newTabEvents, ...Array(65).fill([press(KEY.i), release(KEY.i)]).flat()]);
});

test("a lost X11 acknowledgement reports one confirmed shortcut, an uncertain second and skips the third", async (t) => {
  const { client, control, pending } = typingBatch(t, {
    actions: [newTab, { type: "key", keys: "ctrl+h" }, { type: "key", keys: "ctrl+i" }],
  });
  client.sync = async () => {
    if (client.log.length > newTabEvents.length) throw new Error("X11 sync failed");
  };
  const { result, image } = await pending;
  assert.equal(result.done, 1);
  assert.equal(control.status().steps, 1);
  assert.equal(result.driverError, "X11 sync failed");
  assert.match(result.stopped, /action 2 \(key\).*uncertain/i);
  assert.match(result.stopped, /computer_observe.*inspect the screen before retrying/i);
  assert.equal(image, undefined);
  const sent = [...newTabEvents, press(KEY.ctrl), press(KEY.h), release(KEY.h), release(KEY.ctrl)];
  assert.deepEqual(client.log, sent);
  client.sync = async () => {};
  const next = (action) => control.handle({ action: "act", actions: [action], screenshot: false });
  client.allKeysUp = async () => false;
  assert.equal((await next(newTab)).result.done, 0);
  assert.equal((await next({ type: "move", x: 100, y: 100 })).result.done, 0);
  assert.deepEqual(client.log, sent);
  client.allKeysUp = async () => true;
  assert.equal((await next({ type: "key", keys: "i" })).result.done, 1);
  assert.deepEqual(client.log, [...sent, press(KEY.i), release(KEY.i)]);
});

test("a typing acknowledgement failure counts confirmed characters across pieces without logging text", async (t) => {
  const entries = [];
  const text = "i".repeat(64) + "hiSecret";
  const { client, control, pending } = typingBatch(t, {
    actions: [newTab, { type: "type", text }, newTab], log: { write: (entry) => entries.push(entry) },
  });
  client.sync = async () => {
    if (client.log.at(-1)[1] === KEY.shift) throw new Error("Shift acknowledgement lost");
  };
  const { result } = await pending;
  assert.equal(result.done, 1);
  assert.equal(control.status().steps, 2);
  assert.equal(result.driverError, "Shift acknowledgement lost");
  assert.match(result.stopped, /action 2 \(type\).*confirmed 66 of 72 characters.*character 67.*uncertain/i);
  assert.match(result.stopped, /computer_observe.*inspect the screen before retrying/i);
  assert.doesNotMatch(JSON.stringify(result), /Secret|i{64}/);
  assert.deepEqual(entries.filter((entry) => entry.action === "type"), [{ event: "refused", action: "type" }]);
  assert.doesNotMatch(JSON.stringify(entries), /Secret|i{64}/);
  const s = keycodeOf(0x73);
  assert.deepEqual(client.log, [...newTabEvents, ...Array(64).fill([press(KEY.i), release(KEY.i)]).flat(),
    press(KEY.h), release(KEY.h), press(KEY.i), release(KEY.i), press(KEY.shift), press(s), release(s), release(KEY.shift)]);
  client.allKeysUp = async () => false;
  const blocked = await control.handle({ action: "act", actions: [newTab], screenshot: false });
  assert.match(blocked.result.stopped, /all keys are up/);
});

test("a lost first character acknowledgement survives a second error clearing the spare key", async (t) => {
  const { client, pending } = typingBatch(t, { text: "😀hi", wait: async () => {} });
  client.sync = async () => {
    if (client.log.length === 3) throw new Error("Key acknowledgement lost");
    if (client.log.length === 4) throw new Error("Mapping reset failed");
  };
  const { result } = await pending;
  assert.equal(result.done, 0);
  assert.match(result.driverError, /Key acknowledgement lost/);
  assert.match(result.stopped, /action 1 \(type\).*confirmed 0 of 3 characters.*character 1.*uncertain/i);
  assert.deepEqual(client.log, [["map", SPARE, 0x0101f600], press(SPARE), release(SPARE), ["map", SPARE, null]]);
});

test("a spare key reset failure after acknowledgement keeps the confirmed character", async (t) => {
  const { client, pending } = typingBatch(t, { text: "😀hi", wait: async () => {} });
  client.sync = async () => {
    if (client.log.length === 4) throw new Error("Mapping reset failed");
  };
  const { result } = await pending;
  assert.equal(result.done, 0);
  assert.equal(result.driverError, "Mapping reset failed");
  assert.match(result.stopped, /confirmed 1 of 3 characters/i);
  assert.doesNotMatch(result.stopped, /uncertain/i);
  assert.deepEqual(client.log, [["map", SPARE, 0x0101f600], press(SPARE), release(SPARE), ["map", SPARE, null]]);
});

for (const event of ["Stop", "double Esc"]) {
  test(`${event} after the first of 64 characters releases the key and discards the batch`, async (t) => {
    const { client, control, pending } = typingBatch(t, {
      wait: async () => {},
      onPress(control) {
        if (event === "Stop") control.stop();
        else { control.escape(); control.escape(); }
      },
    });
    const { result } = await pending;
    assert.equal(control.status().active, false);
    assert.equal(client.log.filter(([type]) => type === XTEST.KeyPress).length, 1);
    assert.deepEqual(client.log, [["map", SPARE, 0x010003a9], press(SPARE), release(SPARE), ["map", SPARE, null]]);
    assert.equal(result.done, 0);
    assert.match(result.stopped, /1 of 64 characters/);
  });
}

test("Stop during the mapping delay restores the spare key without pressing it", async (t) => {
  const { client, control, pending } = typingBatch(t, {
    text: "😀a", wait: async () => { control.stop(); },
  });
  const { result } = await pending;
  assert.deepEqual(client.log, [["map", SPARE, 0x0101f600], ["map", SPARE, null]]);
  assert.equal(result.done, 0);
  assert.match(result.stopped, /0 of 2 characters/);
});

test("Stop during a later piece counts earlier characters and releases Shift", async (t) => {
  const { client, pending } = typingBatch(t, {
    text: "😀".repeat(64) + "Hi", wait: async () => {},
    onPress(control, keycode) { if (keycode === KEY.h) control.stop(); },
  });
  const { result } = await pending;
  assert.deepEqual(client.log.slice(-4), [press(KEY.shift), press(KEY.h), release(KEY.h), release(KEY.shift)]);
  assert.match(result.stopped, /65 of 66 characters/);
});

test("Stop while Shift is down releases it without counting it as a character", async (t) => {
  const { client, pending } = typingBatch(t, { text: "Hi", onPress: (control) => control.stop() });
  const { result } = await pending;
  assert.deepEqual(client.log, [press(KEY.shift), release(KEY.shift)]);
  assert.match(result.stopped, /0 of 2 characters/);
});

test("Pause during short typing discards the next action", async (t) => {
  const { client, pending } = typingBatch(t, {
    text: "i",
    onPress(control) { control.pause(); },
  });
  const { result } = await pending;
  assert.equal(result.paused, true);
  assert.match(result.stopped, /1 of 1 character/);
  assert.deepEqual(client.log, [press(KEY.i), release(KEY.i)]);
});

test("a mouse move during short typing doesn't pause Rem, and the next action goes out", async (t) => {
  const { client, control, pending } = typingBatch(t, {
    text: "i",
    onPress(control, keycode, display) { display.pointer = async () => ({ x: 112, y: 34 }); },
  });
  const { result } = await pending;
  assert.notEqual(result.paused, true, JSON.stringify(result));
  assert.equal(control.status().paused, false);
  assert.equal(result.done, 2, result.stopped);
  assert.deepEqual(client.log.slice(0, 2), [press(KEY.i), release(KEY.i)]);
});

test("Pause during the screenshot delay preserves the typing count after focus moves", async (t) => {
  t.mock.timers.enable({ apis: ["Date", "setInterval", "setTimeout"] });
  const { client, control, pending } = typingBatch(t, {
    text: "Ω\n" + "i".repeat(62),
    onPress(control, keycode, display) {
      display.active = 12;
      setTimeout(() => control.pause(), 120);
    },
  });
  await tick();
  t.mock.timers.tick(30); // The first character needs a temporary mapping.
  await tick();
  assert.equal(control.status().paused, false);
  assert.equal(control.status().steps, 1);
  t.mock.timers.tick(120); // Pause comes before the screenshot at 180 ms.
  const { result, image } = await pending;
  assert.equal(result.paused, true);
  assert.equal(result.done, 0);
  assert.match(result.stopped, /Focus moved to Mail .*typing stopped after 1 of 64 characters/);
  assert.equal(image, undefined);
  assert.deepEqual(client.log, [["map", SPARE, 0x010003a9], press(SPARE), release(SPARE), ["map", SPARE, null]]);
});

async function resumeDuringApproval(t, client, control) {
  const [approval] = control.status().approvals;
  assert.equal(approval.kind, "app");
  // Pause works even while a prompt is showing.
  assert.equal(control.pause(), true);
  assert.equal(control.status().paused, true);
  assert.equal(control.resume(), true);
  client.pointer = async () => ({ x: 212, y: 34 });
  assert.deepEqual(client.log, []);
  return approval.id;
}

async function checkTypingTakeover(t, { autoApprove }) {
  t.mock.timers.enable({ apis: ["Date", "setInterval", "setTimeout"] });
  let movedAt;
  const { client, control, pending } = typingBatch(t, {
    autoApprove,
    onPress(control) {
      if (movedAt !== undefined) return;
      movedAt = Date.now();
      setTimeout(() => control.pause(), 100);
    },
  });
  await tick();
  if (!autoApprove) {
    const id = await resumeDuringApproval(t, client, control);
    assert.equal(control.answer(id, "allow"), true);
    await tick();
  }
  // Offset the 30 ms mapping delays from the 150 ms pointer samples so
  // Resume arrives while the next character still has the spare key.
  t.mock.timers.tick(40);
  await tick();
  assert.equal(client.log.filter(([type]) => type === XTEST.KeyPress).length, 1);
  for (let step = 0; step < 30 && !control.status().paused; step += 1) {
    t.mock.timers.tick(10);
    await tick();
  }
  assert.equal(control.status().paused, true);
  assert.ok(Date.now() - movedAt <= 300);
  const sent = client.log.filter(([type]) => type === XTEST.KeyPress).length;
  assert.ok(sent > 0 && sent < 64);
  assert.equal(client.mappings.at(-1).keysyms.length, 2);
  control.resume();
  t.mock.timers.tick(30);
  await tick();
  const { result } = await pending;
  assert.equal(result.done, 0);
  assert.equal(result.paused, true);
  assert.match(result.stopped, new RegExp(`${sent} of 64 characters`));
  assert.deepEqual(client.log.filter(([type]) => type !== "map"),
    Array.from({ length: sent }, () => [press(SPARE), release(SPARE)]).flat());
  assert.deepEqual(client.mappings.map(({ keysyms }) => keysyms.length),
    Array.from({ length: sent + 1 }, () => [2, 0]).flat());
}

test("Pause stops typing within 300 ms and Resume cannot replay the batch", async (t) => {
  await checkTypingTakeover(t, { autoApprove: true });
});

test("after Resume during app approval a second Pause stops typing within 300 ms", async (t) => {
  await checkTypingTakeover(t, { autoApprove: false });
});

test("after Resume during app approval an unavailable pointer prevents typing in a focused window", async (t) => {
  t.mock.timers.enable({ apis: ["Date", "setInterval", "setTimeout"] });
  const { client, control, pending } = typingBatch(t, { autoApprove: false, wait: async () => {} });
  await tick();
  const id = await resumeDuringApproval(t, client, control);
  client.pointer = async () => { throw new Error("display unavailable"); };
  assert.equal(control.answer(id, "allow"), true);
  // The pointer reads give up after their short timeout.
  for (let i = 0; i < 10; i++) { await tick(); t.mock.timers.tick(150); }
  const { result } = await pending;
  assert.equal(result.paused, undefined, "a pointer Rem can't read doesn't pause Rem");
  assert.equal(result.done, 0);
  assert.match(result.stopped, /couldn't read where the pointer is.*0 of 64 characters/);
  assert.deepEqual(client.log, []);
});

test("type() puts a missing character on the spare keycode for one press, then clears it", async () => {
  const { client, driver } = driverWith();
  await driver.type("é");
  assert.deepEqual(client.log, [["map", SPARE, 0xe9], press(SPARE), release(SPARE), ["map", SPARE, null]]);
  assert.deepEqual(client.mappings.at(-1), { keycode: SPARE, keysyms: [], perKeycode: 2 });
});

test("type() clears the spare keycode even when a press fails", async () => {
  const { client, driver } = driverWith();
  client.fakeInput = () => { throw new Error("The display connection is closed."); };
  await assert.rejects(driver.type("é"), /connection is closed/);
  assert.deepEqual(client.mappings.map((mapping) => mapping.keysyms.length), [2, 0], "mapped, then cleared");
});

test("type() says so when the layout has no free keycode for a missing character", async () => {
  const { client, driver } = driverWith({ rows: ROWS.filter((row) => row[0] !== 0) });
  await assert.rejects(driver.type("é"), /no free key/);
  assert.deepEqual(client.log, []);
});

test("keys() presses a combination in order and releases it in reverse", async () => {
  const { client, driver } = driverWith();
  await driver.keys("ctrl+shift+t");
  assert.deepEqual(client.log, [
    press(KEY.ctrl), press(KEY.shift), press(KEY.t),
    release(KEY.t), release(KEY.shift), release(KEY.ctrl),
  ]);
});

test("a grant ending with Ctrl held releases it and skips later X11 input", async () => {
  const { client, driver } = driverWith();
  const active = () => client.log.length === 0;
  assert.equal(await driver.keys("ctrl+t", active), false);
  assert.deepEqual(client.log, [press(KEY.ctrl), release(KEY.ctrl)]);
  assert.equal(await driver.type("hi", undefined, active), 0);
  assert.equal(await driver.move(1, 2, active), false);
  assert.equal(await driver.button(1, true, active), false);
  await driver.button(1, false, active);
  assert.deepEqual(client.log, [press(KEY.ctrl), release(KEY.ctrl), [XTEST.ButtonRelease, 1]]);
});

test("keys('ctrl++') and keys('ctrl+plus') press Control, Shift and the = key", async () => {
  for (const combo of ["ctrl++", "ctrl+plus", "Ctrl + +"]) {
    const { client, driver } = driverWith();
    await driver.keys(combo);
    assert.deepEqual(client.log, [
      press(KEY.ctrl), press(KEY.shift), press(KEY.equals),
      release(KEY.equals), release(KEY.shift), release(KEY.ctrl),
    ], combo);
  }
});

test("keys('ctrl+!') presses Shift for the symbol, once even when Shift is named", async () => {
  const shifted = [press(KEY.ctrl), press(KEY.shift), press(KEY.one), release(KEY.one), release(KEY.shift), release(KEY.ctrl)];
  for (const combo of ["ctrl+!", "ctrl+shift+!"]) {
    const { client, driver } = driverWith();
    await driver.keys(combo);
    assert.deepEqual(client.log, shifted, combo);
  }
  const { client, driver } = driverWith();
  await driver.keys("ctrl+1");
  assert.deepEqual(client.log, [press(KEY.ctrl), press(KEY.one), release(KEY.one), release(KEY.ctrl)], "the unshifted key has no Shift");
});

test("keys() refuses a key the layout lacks without touching the keymap", async () => {
  const { client, driver } = driverWith();
  await assert.rejects(driver.keys("ctrl+é"), /no key for "ctrl\+é"/);
  assert.deepEqual(client.mappings, [], "no changeKeyboardMapping call is left uncleared");
  assert.deepEqual(client.log, [], "nothing pressed");
  await assert.rejects(driver.keys("ctrl+hyperspace"), /Unknown key/);
  assert.deepEqual(client.log, []);
});

test("keys() refuses a shifted symbol when the layout has no Shift key", async () => {
  const { client, driver } = driverWith({ rows: ROWS.map((row) => (row[0] === SHIFT_L ? [0x1008ff01, 0] : row)) });
  await assert.rejects(driver.keys("ctrl+!"), /no Shift key/);
  assert.deepEqual(client.log, []);
});

test("connect() opens its own display connection and fails clearly without XTEST", async (t) => {
  const original = { connect: X11Client.prototype.connect, extension: X11Client.prototype.extension, close: X11Client.prototype.close };
  t.after(() => Object.assign(X11Client.prototype, original));
  const closed = [];
  let xtest = 0;
  X11Client.prototype.connect = async function connect() { this.ready = true; this.screenWidth = 640; this.screenHeight = 480; };
  t.mock.method(X11Client.prototype, "selectInput", () => {});
  t.mock.method(X11Client.prototype, "geometry", async () => ({ width: 640, height: 480 }));
  X11Client.prototype.extension = async function extension(name) { assert.equal(name, "XTEST"); return xtest; };
  X11Client.prototype.close = function close() { this.closed = true; closed.push(this.options.display); };

  await assert.rejects(createX11Driver({ display: ":99" }).screen(), /no XTEST extension/);
  assert.deepEqual(closed, [":99"], "the connection without XTEST is closed");

  xtest = 132;
  const driver = createX11Driver({ display: ":98" });
  assert.deepEqual(await driver.screen(), { width: 640, height: 480 });
  assert.deepEqual(await driver.screen(), { width: 640, height: 480 }, "the open connection is reused");
  driver.close();
  driver.close();
  assert.deepEqual(closed, [":99", ":98"]);
});

const firefoxSearch = {
  action: "act", browser: "firefox", screenshot: false, windowDetails: true,
  actions: [
    { type: "key", keys: "ctrl+t", intent: "Open a new tab" },
    { type: "key", keys: "ctrl+l", intent: "Focus the address bar" },
    { type: "type", text: "https://www.youtube.com/results?search_query=Theo", intent: "Search YouTube" },
    { type: "key", keys: "enter", intent: "Run the search" },
    { type: "wait", until: "title_contains", title: "Theo", seconds: 2, intent: "Check the results" },
  ],
};

function firefoxDesktop(t, { active = 12, programs = ["firefox"], second = false, allowFocus = true } = {}) {
  const firefox = { wmClass: ["Navigator", "firefox"], pid: 501, netName: "Mail" };
  const windows = { 11: firefox, 12: { wmClass: ["editor", "Code"], pid: 502 } };
  if (second) windows[13] = { ...firefox, netName: "Other window" };
  const { client, driver } = driverWith({ stacking: Object.keys(windows).map(Number), active, windows });
  const events = [];
  client.atom = async name => {
    assert.equal(name, "_NET_ACTIVE_WINDOW");
    return 77;
  };
  client.send = (opcode, detail, body) => {
    assert.equal(opcode, 25);
    assert.equal(detail, 0);
    assert.deepEqual(body, X11Client.words(ROOT, (1 << 19) | (1 << 20), 33 | (32 << 8), 11, 77, 1, 0, 0, 0, 0));
    events.push("activate");
    if (allowFocus) client.active = 11;
  };
  driver.keys = async keys => {
    events.push([client.active, keys]);
    if (keys === "enter") firefox.netName = "Theo - YouTube — Mozilla Firefox";
  };
  driver.type = async text => { events.push([client.active, text]); return text.length; };
  const control = createComputerControl({
    driver, programNames: pid => pid === 501 ? programs : ["code"], setWatch: () => null,
  });
  t.after(() => control.stop());
  return { control, client, driver, events, windows };
}

test("a Firefox search activates the existing window and opens a new tab with normal approvals", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const { control, events } = firefoxDesktop(t);
  const pending = control.handle(firefoxSearch);
  await tick();
  const [app] = control.status().approvals;
  assert.equal(app?.app, "firefox");
  assert.deepEqual(events, []);
  control.answer(app.id, "allow");
  await tick();
  t.mock.timers.tick(150);
  await tick();
  const [enter] = control.status().approvals;
  assert.match(enter.text, /press Enter in firefox/);
  assert.deepEqual(events, ["activate", [11, "ctrl+t"], [11, "ctrl+l"], [11, firefoxSearch.actions[2].text]]);
  control.answer(enter.id, "allow");
  const { result } = await pending;
  assert.equal(result.done, 5);
  assert.equal(result.titleMatched, true);
  assert.deepEqual(events.at(-1), [11, "enter"]);
  assert.match(result.windows.find(win => win.focused).title, /Theo - YouTube/);
});

test("a declined approval or a replaced Firefox window never receives an activation request", async (t) => {
  for (const approve of [false, true]) {
    const { control, windows, events } = firefoxDesktop(t);
    const pending = control.handle(firefoxSearch);
    await tick();
    if (approve) windows[11].pid += 1;
    control.answer(control.status().approvals[0].id, approve ? "allow" : "deny");
    const { result } = await pending;
    assert.equal(result.done, 0);
    assert.ok(result.stopped);
    assert.deepEqual(events, []);
  }
});

test("when the desktop declines to focus Firefox no keys reach the foreground app", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const { control, events } = firefoxDesktop(t, { allowFocus: false });
  const pending = control.handle(firefoxSearch);
  await tick();
  control.answer(control.status().approvals[0].id, "allow");
  await tick();
  t.mock.timers.tick(1500);
  const { result } = await pending;
  assert.match(result.stopped, /didn't take focus/);
  assert.equal(result.done, 0);
  assert.deepEqual(events, ["activate"]);
});

test("Firefox keyboard batches never follow another Firefox window between actions", async (t) => {
  const { control, client, driver, events } = firefoxDesktop(t, { active: 11, second: true });
  const keys = driver.keys;
  driver.keys = async combo => {
    await keys(combo);
    client.active = 13;
  };
  const pending = control.handle(firefoxSearch);
  await tick();
  control.answer(control.status().approvals[0].id, "allow");
  const { result } = await pending;
  assert.equal(result.done, 1);
  assert.match(result.stopped, /focused/);
  assert.deepEqual(events, [[11, "ctrl+t"]]);
});

test("a Firefox batch stops when another window takes focus, even in the same process", async (t) => {
  const { control, client, events } = firefoxDesktop(t, { active: 11, second: true });
  const pending = control.handle(firefoxSearch);
  await tick();
  control.answer(control.status().approvals[0].id, "allow");
  await tick();
  client.active = 13;
  control.answer(control.status().approvals[0].id, "allow");
  const { result } = await pending;
  assert.equal(result.done, 3);
  assert.ok(result.stopped);
  assert.equal(events.some(([, key]) => key === "enter"), false);
});

test("ambiguous or unverified Firefox windows get no input or focus request", async (t) => {
  for (const opts of [{ second: true }, { programs: ["notes"] }, { programs: ["konsole"] }]) {
    const { control, events } = firefoxDesktop(t, opts);
    const { result } = await control.handle(firefoxSearch);
    assert.equal(result.done, 0);
    assert.match(result.stopped, /Firefox/);
    assert.deepEqual(events, []);
  }
});

function kdeDesktop(t, options = {}) {
  const client = fakeClient({ active: 12, windows: { 12: { wmClass: ["editor", "Code"], pid: 502 } } });
  client.screenWidth = 5760;
  const firefox = {
    uuid: "{00000000-0000-0000-0000-000000000001}", pid: 501, resourceClass: "firefox",
    resourceName: "firefox", desktopFile: "firefox", type: 0, hasTransientParent: false,
    caption: "Original tab", minimized: false, excludeFromCapture: false, localhost: true,
    x: 3840, y: 433, width: 1920, height: 1050,
  };
  const other = { ...firefox, uuid: firefox.uuid.replace("1}", "2}"), pid: 503, x: 0,
    resourceClass: "other", resourceName: "other", desktopFile: "other", caption: "secret" };
  const state = { owner: ":1.56", pid: 501, windows: [firefox, other], calls: [], programs: ["firefox"], views: [] };
  const connectBus = async () => ({
    close() {},
    async call({ destination, path, member, body, signature }) {
      if (member === "GetAddress") throw new Error("No accessibility bus");
      if (member === "Match") {
        await state.lookup?.();
        assert.equal(path, "/WindowsRunner");
        assert.deepEqual(body, [""]);
        const matches = state.windows.map(w => ["0_" + w.uuid, "untrusted search hit"]);
        return [[...matches, ...matches]];
      }
      if (member === "getWindowInfo") {
        if (body[0] === state.missing) throw new Error("window disappeared");
        return [state.windows.find(w => w.uuid === body[0])];
      }
      if (member === "ListNames") return [state.services || ["org.mozilla.firefox.profile"]];
      if (member === "GetNameOwner") return [state.owner];
      if (member === "GetConnectionUnixProcessID") return [state.pid];
      state.calls.push({ destination, path, member, signature, body });
      if (state.noReply) throw new Error("private failure");
      firefox.caption = "Theo - YouTube — Mozilla Firefox";
      return [];
    },
  });
  const driver = createX11Driver({ client, kind: "xwayland", kde: true, connectBus });
  const control = createComputerControl({
    driver, setWatch: fn => { state.watch = fn; }, ...options, programNames: pid => pid === 501 ? state.programs : ["konsole"],
    overlay: { state: view => state.views.push(view), hideMarks() {} },
  });
  t.after(() => control.stop());
  return { client, control, firefox, other, state };
}

test("KDE reports unfocused Wayland apps across monitors without exposing restricted titles or input coordinates", async t => {
  const { control, firefox, other, state } = kdeDesktop(t);
  for (const x of [3840, 1920, -1920]) {
    firefox.x = x;
    const { result } = await control.handle({ action: "observe", screenshot: false });
    assert.equal(result.windows.length, 1);
    assert.equal(result.desktopWindows.length, 2);
    const [browser, restricted] = result.desktopWindows;
    assert.equal(browser.app, "firefox");
    assert.equal(browser.title, "Original tab");
    assert.equal(browser.desktopBounds.x, x);
    assert.equal(browser.controllable, false);
    assert.equal(browser.bounds, undefined);
    assert.equal(restricted.title, "(hidden)");
    assert.doesNotMatch(JSON.stringify(result), /secret|search hit|:1.56|profile|00000000/);
  }
  other.desktopFile = "konsole";
  for (const change of [{ excludeFromCapture: true }, { minimized: true }, { pid: 0 }]) {
    Object.assign(firefox, { excludeFromCapture: false, minimized: false }, change);
    const { result } = await control.handle({ action: "observe", screenshot: false });
    assert.doesNotMatch(JSON.stringify(result), /Original tab/);
  }
  assert.deepEqual(state.calls, []);
});

async function allowFirefoxTab(control) {
  for (const kind of ["app", "action"]) {
    await tick();
    const [approval] = control.status().approvals;
    assert.equal(approval?.kind, kind);
    control.answer(approval.id, "allow");
  }
}

function backgroundWindows(other, count) {
  return Array.from({ length: count }, (_, i) => ({
    ...other, uuid: "{00000000-0000-0000-0000-" + String(i + 2).padStart(12, "0") + "}",
  }));
}

test("KDE finds and verifies Firefox after 128 other windows", async t => {
  const { control, state, other, firefox } = kdeDesktop(t);
  state.windows = [...backgroundWindows(other, 128), firefox];
  const { result } = await control.handle({ action: "observe", screenshot: false });
  assert.equal(result.desktopWindows[128].title, "Original tab");
  const pending = control.handle(firefoxSearch);
  await allowFirefoxTab(control);
  const { result: after } = await pending;
  assert.equal(after.titleMatched, true);
  assert.match(after.desktopWindows[128].title, /Theo - YouTube/);
  assert.equal(state.calls.length, 1);
});

test("KDE reports incomplete lists and never assumes the only visible Firefox is unique", async t => {
  for (const reason of ["limit", "missing"]) {
    const { control, state, other, firefox } = kdeDesktop(t);
    const second = { ...firefox, uuid: firefox.uuid.replace("0000-", "ffff-"), caption: "private" };
    state.windows = [firefox, ...backgroundWindows(other, reason === "limit" ? 511 : 1), second];
    if (reason === "missing") state.missing = second.uuid;
    const { result } = await control.handle({ action: "observe", screenshot: false });
    assert.equal(result.desktopWindows.length, state.windows.length - 1);
    assert.equal(result.desktopWindows[0].title, "Original tab");
    assert.equal(result.desktopWindowsOmitted, 1);
    assert.match(result.note, /incomplete/i);
    if (reason === "limit") assert.match(result.note, /first 512/);
    assert.doesNotMatch(JSON.stringify(result), /private|secret|window disappeared/);
    const pending = control.handle(firefoxSearch);
    await tick();
    assert.deepEqual(control.status().approvals, []);
    assert.equal((await pending).result.done, 0);
    assert.deepEqual(state.calls, []);
  }
});

function checkFirefoxStatus(control, state, expected) {
  const view = control.status();
  assert.deepEqual(view.approvals, []);
  assert.equal(view.status, expected);
  const overlay = state.views.at(-1);
  assert.equal(overlay.status, expected);
  assert.equal(overlay.steps, view.steps);
  assert.deepEqual(overlay.approvals, []);
  for (const update of state.views) {
    if (!update.approvals.length) assert.doesNotMatch(update.status, /waiting for your OK/);
  }
}

test("KDE opens Theo in the verified running Firefox after approval without sending X11 input", async t => {
  const { client, control, state } = kdeDesktop(t);
  const pending = control.handle(firefoxSearch);
  await tick();
  const [app] = control.status().approvals;
  assert.equal(app?.app, "firefox");
  control.answer(app.id, "allow");
  await tick();
  const [tab] = control.status().approvals;
  assert.match(tab.text, /www.youtube.com/);
  assert.deepEqual(state.calls, []);
  control.answer(tab.id, "allow");
  const { result } = await pending;
  assert.equal(result.done, 5);
  assert.equal(result.titleMatched, true);
  assert.match(result.desktopWindows[0].title, /Theo - YouTube/);
  checkFirefoxStatus(control, state, "Firefox title matched.");
  assert.deepEqual(client.log, []);
  assert.equal(state.calls.length, 1);
  const { destination, member, path, signature, body } = state.calls[0];
  assert.equal(destination, ":1.56");
  assert.equal(member, "OpenURL");
  assert.equal(path, "/org/mozilla/firefox/Remote");
  assert.equal(signature, "ay");
  const packet = Buffer.from(body[0]);
  assert.equal(packet.readUInt32LE(0), 3);
  assert.deepEqual([4, 8, 12].map(i => {
    const start = packet.readUInt32LE(i);
    return packet.toString("utf8", start, packet.indexOf(0, start));
  }), ["firefox", "--new-tab", firefoxSearch.actions[2].text]);
});

test("KDE Firefox: moving the mouse to the bar and clicking its buttons never pauses Rem; Pause does", async t => {
  const { control, client, state } = kdeDesktop(t);
  await control.handle({ action: "observe", screenshot: false });
  const move = async x => {
    client.pointer = async () => ({ x, y: 34 });
    await control.handle({ action: "observe", screenshot: false });
  };
  await move(400);
  assert.equal(control.status().paused, false);
  const pending = control.handle(firefoxSearch);
  for (const [kind, x] of [["app", 970], ["action", 1030]]) {
    await tick();
    const [prompt] = control.status().approvals;
    assert.equal(prompt.kind, kind);
    await move(x - 30);
    await move(x);
    assert.equal(control.status().paused, false);
    assert.equal(control.answer(prompt.id, "allow", { fromBar: true }), true);
  }
  assert.equal((await pending).result.titleMatched, true);
  assert.equal(state.calls.length, 1);
  await move(1100);
  assert.equal(control.status().paused, false);
  assert.equal(control.pause(), true);
  // Rem's next input waits for the user to give control back; Stop ends that wait
  // with nothing sent.
  const waiting = control.handle(firefoxSearch);
  await tick();
  assert.equal(control.status().paused, true);
  control.stop();
  assert.equal((await waiting).result.done, 0);
  assert.equal(state.calls.length, 1);
});

test("KDE Firefox in Auto mode checks the running window and never answers a question", async t => {
  const { control, state, firefox } = kdeDesktop(t, { permissions: () => ({ auto: true, seen: true }) });
  const pending = control.handle(firefoxSearch);
  await tick();
  assert.deepEqual(control.status().approvals, []);
  assert.equal((await pending).result.titleMatched, true);
  assert.equal(state.calls.length, 1);
  firefox.excludeFromCapture = true;
  assert.equal((await control.handle(firefoxSearch)).result.done, 0);
  assert.equal(state.calls.length, 1);
  const question = control.handle({ action: "ask", question: "Another tab?" });
  await tick();
  const [prompt] = control.status().approvals;
  assert.equal(prompt.kind, "question");
  control.answer(prompt.id, "Stop", { fromBar: true });
  assert.equal((await question).result.answer, "Stop");
  assert.equal(control.status().active, false);
});

test("KDE Firefox ignores a matching title delivered after the wait deadline", async t => {
  let time = 0;
  const { control, state } = kdeDesktop(t, { now: () => time });
  state.lookup = () => { if (state.calls.length) time += 12000; };
  const pending = control.handle(firefoxSearch);
  await allowFirefoxTab(control);
  assert.equal((await pending).result.titleMatched, false);
  assert.equal(state.calls.length, 1);
});

test("KDE distinguishes delivery from a Firefox title match", async t => {
  const { control, state } = kdeDesktop(t);
  const request = structuredClone(firefoxSearch);
  Object.assign(request.actions[4], { title: "Not loaded yet", seconds: 0.01 });
  const pending = control.handle(request);
  await allowFirefoxTab(control);
  assert.equal((await pending).result.titleMatched, false);
  assert.equal(state.calls.length, 1);
  assert.ok(state.views.some(view => view.status === "Firefox received the tab request."));
  checkFirefoxStatus(control, state, "Firefox title didn't match in time.");
});

test("KDE never sends an ambiguous, restricted, unverified or non-HTTPS Firefox request", async t => {
  for (const change of [
    ({ state, firefox }) => state.windows.push({ ...firefox, uuid: firefox.uuid.replace("1}", "3}") }),
    ({ state }) => { state.pid = 999; },
    ({ state }) => { state.services = ["org.mozilla.firefox.one", "org.mozilla.firefox.two"]; },
    ({ state }) => { state.programs = ["konsole", "firefox"]; },
    ({ state }) => { state.programs = ["other", "firefox"]; },
    ({ state }) => { state.programs = []; },
    ({ firefox }) => { firefox.excludeFromCapture = true; },
    ({ firefox }) => { firefox.hasTransientParent = true; },
    ({ firefox }) => { firefox.desktopFile = "org.kde.konsole"; },
    ({ firefox }) => { firefox.minimized = true; },
    (_, actions) => actions.splice(1, 1),
    (_, actions) => { actions[0].keys = "ctrl+w"; },
    ...["file:///etc/hosts", "http://example.org", "https://me@example.org", "https://example.org/\0--new-window"]
      .map(url => (_, actions) => { actions[2].text = url; }),
  ]) {
    const desktop = kdeDesktop(t);
    const request = structuredClone(firefoxSearch);
    change(desktop, request.actions);
    const pending = desktop.control.handle(request);
    await tick();
    assert.deepEqual(desktop.control.status().approvals, []);
    assert.equal((await pending).result.done, 0);
    assert.deepEqual(desktop.state.calls, []);
    assert.deepEqual(desktop.client.log, []);
  }
});

test("KDE rechecks the Firefox window and service after consent and honors denial, Stop and Pause", async t => {
  for (const change of ["deny", "stop", "pause", "replace", "owner", "restrict", "incomplete", "expire"]) {
    const { control, firefox, client, state } = kdeDesktop(t);
    let active = true;
    const pending = control.handle(firefoxSearch, { isActive: () => active });
    await tick();
    control.answer(control.status().approvals[0].id, "allow");
    await tick();
    const [tab] = control.status().approvals;
    if (change === "replace") firefox.uuid = firefox.uuid.replace("1}", "3}");
    if (change === "owner") state.owner = ":1.99";
    if (change === "incomplete") state.missing = state.windows[1].uuid;
    if (change === "restrict") firefox.excludeFromCapture = true;
    if (change === "pause") control.pause();
    if (change === "expire") { active = false; control.grantsEnded(new Set()); }
    if (change === "stop") control.stop();
    control.answer(tab.id, change === "deny" ? "deny" : "allow");
    assert.equal((await pending).result.done, 0);
    if (change === "deny") checkFirefoxStatus(control, state, "Rem skipped the Firefox tab.");
    if (["owner", "replace", "restrict", "incomplete"].includes(change)) {
      checkFirefoxStatus(control, state, "Firefox changed. No tab requested.");
    }
    assert.deepEqual(state.calls, []);
    assert.deepEqual(client.log, []);
  }
});

test("KDE lookup failure keeps X11 observations and Stop discards late native titles", async t => {
  const { control, state } = kdeDesktop(t);
  state.lookup = () => { throw new Error("private failure"); };
  const request = { action: "observe", screenshot: false };
  const { result } = await control.handle(request);
  assert.equal(result.windows.length, 1);
  assert.equal(result.desktopWindows, undefined);
  assert.doesNotMatch(JSON.stringify(result), /private failure/);
  const late = Promise.withResolvers();
  state.lookup = () => late.promise;
  const pending = control.handle(request);
  await tick();
  control.stop();
  late.resolve();
  const stopped = await pending;
  assert.match(stopped.result.stopped, /stopped/);
  assert.equal(stopped.result.desktopWindows, undefined);
  assert.equal(stopped.result.windows, undefined);
});

test("KDE asks for sensitive intent and the destination, and never retries an unconfirmed tab", async t => {
  const { control, state, client } = kdeDesktop(t);
  state.noReply = true;
  const request = structuredClone(firefoxSearch);
  request.actions[3].intent = "Submit a form";
  const pending = control.handle(request);
  for (const expected of [/use firefox/, /Submit a form/, /www.youtube.com/]) {
    await tick();
    const [approval] = control.status().approvals;
    assert.match(approval.text, expected);
    assert.deepEqual(state.calls, []);
    control.answer(approval.id, "allow");
  }
  const { result } = await pending;
  assert.match(result.stopped, /didn't confirm delivery/);
  checkFirefoxStatus(control, state, "Firefox didn't confirm the request.");
  assert.doesNotMatch(JSON.stringify(result), /private failure/);
  assert.equal(state.calls.length, 1);
  assert.deepEqual(client.log, []);
});

test("XWayland recovers Pixelorama pixels after root BadMatch and keeps protected windows masked", async t => {
  const windows = {
    11: { wmClass: ["Pixelorama", "Pixelorama"], pid: 503, x: 2, y: 1, width: 6, height: 5 },
    12: { wmClass: ["XTerm", "XTerm"], pid: 504, x: 4, y: 2, width: 2, height: 2 },
  };
  const client = fakeClient({ windows, stacking: [11, 12], active: 11 });
  client.screenWidth = 12;
  client.screenHeight = 8;
  const driver = createX11Driver({ client, kind: "xwayland" });
  driver.controls = null;
  const control = createComputerControl({ driver, encode: image => image, programNames: () => ["Pixelorama"] });
  t.after(() => control.stop());
  let changed = false;
  client.image = async (id, x, y, width, height) => {
    if (id === ROOT) throw Object.assign(new Error("BadMatch"), { code: 8 });
    assert.equal(id, 11);
    if (changed) windows[11].wmClass = ["private", "KeePassXC"];
    return { width, height, data: Buffer.alloc(width * height * 4, 99) };
  };
  for (const focusedWindow of [false, true]) {
    const { result, image } = await control.handle({ action: "observe", focusedWindow });
    assert.equal(result.observationError, undefined);
    assert.equal(image.width, focusedWindow ? 6 : 12);
    const pixel = (x, y) => image.data[4 * ((y - Number(focusedWindow)) * image.width + x - (focusedWindow ? 2 : 0))];
    assert.equal(pixel(2, 1), 99);
    assert.equal(pixel(4, 2), 42);
    if (!focusedWindow) assert.equal(pixel(0, 0), 42);
  }
  changed = true;
  assert.equal((await control.handle({ action: "observe" })).image, undefined);
  assert.deepEqual(client.log, []);
});

// The view of every XWayland window showed Steam as if its open menu weren't there.
test("XWayland's composited picture shows a permitted app's open menu and no other app's", async t => {
  const windows = {
    11: { wmClass: ["steamwebhelper", "steam"], pid: 503, x: 0, y: 0, width: 10, height: 8 },
    12: { wmClass: ["XTerm", "XTerm"], pid: 504, x: 10, y: 0, width: 2, height: 8 },
    20: { wmClass: ["steamwebhelper", "steam"], pid: 503, popup: true, x: 1, y: 1, width: 3, height: 2 },
    21: { wmClass: ["steamwebhelper", "steam"], pid: 505, popup: true, x: 5, y: 1, width: 2, height: 2 },
    22: { wmClass: ["XTerm", "XTerm"], pid: 504, popup: true, x: 5, y: 4, width: 2, height: 2 },
    23: { pid: 503, popup: true, x: 1, y: 4, width: 2, height: 2 },
  };
  const client = fakeClient({ windows, stacking: [11, 12], active: 11 });
  client.queryTree = async id => id === ROOT ? { parent: 0, children: [11, 12, 20, 21, 22, 23] } : { parent: ROOT, children: [] };
  client.screenWidth = 12;
  client.screenHeight = 8;
  const driver = createX11Driver({ client, kind: "xwayland" });
  driver.controls = null;
  const control = createComputerControl({ driver, encode: image => image,
    programNames: pid => [pid === 504 ? "xterm" : "steamwebhelper"] });
  t.after(() => control.stop());
  const read = new Set();
  let closing = false;
  client.image = async (id, x, y, width, height) => {
    if (id === ROOT) throw Object.assign(new Error("BadMatch"), { code: 8 });
    read.add(id);
    if (closing) windows[20].mapped = false;
    // 23 is a 32-bit window: half see-through, with premultiplied color.
    const data = Buffer.alloc(width * height * 4, { 11: 100, 20: 200, 23: 60 }[id]);
    if (id === 23) for (let i = 3; i < data.length; i += 4) data[i] = 127;
    return { width, height, depth: id === 23 ? 32 : 24, data };
  };
  const { result, image } = await control.handle({ action: "observe", screenshot: true });
  const pixel = (x, y) => image.data[4 * (y * image.width + x)];
  assert.equal(pixel(0, 0), 100, "Steam's window");
  assert.equal(pixel(1, 1), 200, "Steam's open menu");
  assert.equal(pixel(1, 4), 110, "Steam's see-through tooltip lies over its window");
  assert.equal(pixel(5, 1), 100, "another process's menu isn't shown");
  assert.equal(pixel(11, 0), 42, "a terminal stays gray");
  assert.deepEqual([...read].sort((a, b) => a - b), [11, 20, 23], "no other app's pixels are read");
  assert.deepEqual(result.windows.map(({ app }) => app), ["a terminal", "steam"], "menus aren't listed as windows");
  // A menu that closes while the picture is put together makes it stale.
  closing = true;
  assert.equal((await control.handle({ action: "observe", screenshot: true })).image, undefined);
});

test("rootless XWayland reads a temporary backing store and always releases it", async () => {
  for (const outcome of ["captured", "failed", "cancelled", "empty"]) {
    const client = fakeClient();
    const calls = [];
    const window = { id: 11, x: 5, y: 2 };
    const rect = { x: 9, y: 4, width: 2, height: 3 };
    const driver = createX11Driver({ client, kind: "xwayland", wait: async () => {} });
    client.extension = async name => name === "Composite" ? 142 : 0;
    client.request = async (op, request) => { calls.push([op, request]); return Buffer.alloc(32); };
    client.send = (op, request, body) => calls.push([op, request, body.readUInt32LE(), body.readUInt32LE(4)]);
    let reads = 0;
    client.image = async (...args) => {
      assert.deepEqual(args, [11, 4, 2, 2, 3]);
      if (++reads === 1 || outcome === "failed") throw Object.assign(new Error("BadMatch"), { code: 8 });
      return { data: Buffer.alloc(24, outcome === "empty" || reads === 2 ? 0 : 123) };
    };
    const read = driver.captureWindow(window, rect, () => outcome === "cancelled" && calls.length === 2);
    if (outcome === "failed") await assert.rejects(read, /BadMatch/);
    else if (outcome === "captured") assert.equal((await read).data[0], 123);
    else assert.equal(await read, null);
    assert.equal(reads, { cancelled: 1, failed: 2, captured: 3, empty: 4 }[outcome]);
    assert.deepEqual(calls, [[142, 0], [142, 1, 11, 0], [142, 3, 11, 0]]);
  }
});

test("keys() with a hold syncs every press, holds while the hold runs, then releases in reverse", async () => {
  const { client, driver } = driverWith();
  let synced = 0;
  client.sync = async () => { synced += 1; client.log.push(["sync"]); };
  let during;
  assert.equal(await driver.keys("ctrl+t", undefined, async () => { during = [...client.log]; }), true);
  assert.deepEqual(during, [press(KEY.ctrl), press(KEY.t), ["sync"]], "both keys are down and sent before the hold");
  assert.deepEqual(client.log, [press(KEY.ctrl), press(KEY.t), ["sync"], release(KEY.t), release(KEY.ctrl), ["sync"]]);
  assert.equal(synced, 2);
});

test("keys() releases held keys when the hold fails and reports the failure", async () => {
  const { client, driver } = driverWith();
  await assert.rejects(driver.keys("shift+a", undefined, async () => { throw new Error("scan failed"); }), /scan failed/);
  assert.deepEqual(client.log, [press(KEY.shift), press(keycodeOf(0x61)), release(keycodeOf(0x61)), release(KEY.shift)]);
});

test("keys() skips the hold when the grant ends during the presses", async () => {
  const { client, driver } = driverWith();
  let held = false;
  const active = () => client.log.length < 2;
  assert.equal(await driver.keys("ctrl+t", active, async () => { held = true; }), true);
  assert.equal(held, false);
  assert.deepEqual(client.log, [press(KEY.ctrl), press(KEY.t), release(KEY.t), release(KEY.ctrl)]);
});

// Every FakeInput with its detail byte, which tells a relative move (1) from an absolute one (0).
function recordInput(client) {
  const sentInput = [];
  client.fakeInput = (major, type, detail, x = 0, y = 0) => { sentInput.push([type, detail, x, y]); };
  return sentInput;
}

test("look's moveBy sends relative XTEST motion, while move stays absolute", async () => {
  const { client, driver } = driverWith();
  const sentInput = recordInput(client);
  assert.equal(await driver.moveBy(30, -5, () => true), true);
  assert.equal(await driver.move(400, 300, () => true), true);
  assert.equal(await driver.moveBy(1, 1, () => false), false, "a cancelled step sends nothing");
  assert.deepEqual(sentInput, [[XTEST.Motion, 1, 30, -5], [XTEST.Motion, 0, 400, 300]]);
});

test("closing the driver mid-hold releases the held button and keys before the connection closes", async () => {
  const { client, driver } = driverWith();
  const sentInput = recordInput(client);
  const closed = [];
  client.close = (options) => { closed.push([sentInput.length, options]); client.closed = true; };
  let holding;
  const hold = new Promise((resolve) => { holding = resolve; });
  assert.equal(await driver.button(1, true, () => true), true);
  const pressed = driver.keys("ctrl+=", () => true, async () => { holding(); await new Promise(() => {}); });
  await hold;
  // Raticode quits: the hold never ends on its own.
  driver.close();
  void pressed.catch(() => {});
  assert.deepEqual(sentInput, [
    [XTEST.ButtonPress, 1, 0, 0], [XTEST.KeyPress, KEY.ctrl, 0, 0], [XTEST.KeyPress, KEY.equals, 0, 0],
    [XTEST.ButtonRelease, 1, 0, 0], [XTEST.KeyRelease, KEY.equals, 0, 0], [XTEST.KeyRelease, KEY.ctrl, 0, 0],
  ]);
  assert.deepEqual(closed, [[6, { flush: true }]], "the releases were written first, then the queue was flushed");
});

test("closing the driver with nothing held releases nothing and closes at once", async () => {
  const { client, driver } = driverWith();
  const sentInput = recordInput(client);
  const closed = [];
  client.close = (options) => { closed.push(options); client.closed = true; };
  await driver.keys("ctrl+=", () => true);
  assert.equal(await driver.button(3, true, () => true), true);
  assert.equal(await driver.button(3, false), true);
  driver.close();
  assert.equal(sentInput.length, 6);
  assert.deepEqual(closed, [undefined]);
});

// A client that speaks enough XInput 2 for watchInput: version 2.2, the usual devices,
// and raw events fed through emit, as the server delivers them.
function inputClient(client, { version = { major: 2, minor: 2 }, devices = [] } = {}) {
  const { EventEmitter } = require("node:events");
  const events = new EventEmitter();
  const selected = [];
  const queries = [];
  Object.assign(client, {
    on: events.on.bind(events), off: events.off.bind(events), emit: events.emit.bind(events),
    async extension(name) { return name === "XInputExtension" ? 131 : 0; },
    async xiQueryVersion() { return version; },
    async xiDevices() {
      queries.push(Date.now());
      return [
        { id: 2, use: 1, name: "Virtual core pointer" }, { id: 3, use: 2, name: "Virtual core keyboard" },
        { id: 4, use: 3, name: "Virtual core XTEST pointer" }, { id: 5, use: 4, name: "Virtual core XTEST keyboard" },
        { id: 9, use: 3, name: "xwayland-pointer:16" }, { id: 10, use: 4, name: "xwayland-keyboard:16" },
        ...devices,
      ];
    },
    xiSelectRaw(major, types) { selected.push([major, types]); },
  });
  const raw = (evtype, source, motion, detail = 0) => {
    const data = Buffer.alloc(motion ? 32 + 4 + 32 : 32);
    data[0] = 35;
    data[1] = 131;
    data.writeUInt32LE((data.length - 32) / 4, 4);
    data.writeUInt16LE(evtype, 8);
    data.writeUInt16LE(source === 5 || source === 10 ? 3 : 2, 10);
    data.writeUInt32LE(detail, 16);
    data.writeUInt16LE(source, 20);
    if (motion) {
      data.writeUInt16LE(1, 22);
      data[32] = 0b11;
      data.writeInt32LE(motion[0], 52);
      data.writeInt32LE(motion[1], 60);
    }
    events.emit("event", { type: 35, sent: false, data });
  };
  return { selected, raw, queries };
}

test("watchInput counts Rem's XTEST input as its own and reports every other device as the user's", async () => {
  const { client, driver } = driverWith();
  const { selected, raw } = inputClient(client);
  const user = [];
  const watch = await driver.watchInput((event) => user.push(event));
  assert.deepEqual(selected, [[131, ["Motion", "ButtonPress", "KeyPress"]]]);
  raw(17, 4, [30, 0]); // Rem's relative move
  raw(13, 5); // Rem's key press
  assert.equal(watch.own, 2);
  assert.deepEqual(user, []);
  raw(17, 9, [3, -4]); // the user's mouse, wherever a game keeps the pointer
  raw(15, 9); // the user's button
  raw(16, 9); // its release adds nothing
  raw(13, 10); // the user's key
  assert.deepEqual(user.map(({ kind, source, dx, dy }) => [kind, source, dx, dy]),
    [["motion", 9, 3, -4], ["button", 9, undefined, undefined], ["key", 10, undefined, undefined]]);
  watch.stop();
  assert.deepEqual(selected.at(-1), [131, []]);
  raw(13, 10);
  assert.equal(user.length, 3, "a stopped watch reports nothing");
});

// On KDE Plasma, Xwayland hands XTEST input to KWin through libei, and KWin sends it back
// through the xwayland-* devices the user's own mouse and keyboard use, never the XTEST ones
// (measured on KWin 6.8.1 with Xwayland 24.1.14). Rem's look in Skyrim stopped with "can't
// tell your mouse and keyboard apart" because none of its input ever counted as its own.
test("watchInput counts Rem's input that KWin sends back through Xwayland's own devices as Rem's, and still reports the user's", async () => {
  const { client, driver } = driverWith();
  const { raw, queries } = inputClient(client, { devices: [
    { id: 11, use: 3, name: "xwayland-relative-pointer:16", absolute: false },
    { id: 12, use: 3, name: "xwayland-tablet stylus:16", absolute: true },
  ] });
  const user = [];
  const watch = await driver.watchInput((event) => user.push(event));
  const active = () => true;

  // A look's step comes back a moment after the driver's sync, from the relative pointer.
  await driver.moveBy(30, -5, active);
  assert.equal(watch.own, 0);
  const seen = watch.seenOwn(0, 1000);
  setTimeout(() => raw(17, 11, [30, -5]), 5);
  assert.equal(await seen, true);
  assert.equal(watch.own, 1);
  // A move comes back as its position, a press with Rem's button or keycode.
  await driver.move(400, 300, active);
  raw(17, 12, [400, 300]);
  await driver.button(1, true, active);
  raw(15, 9, null, 1);
  await driver.button(1, false, active);
  await driver.keys("w", active);
  const keycode = client.log.find(([type]) => type === XTEST.KeyPress)?.[1];
  assert.ok(keycode);
  raw(13, 10, null, keycode);
  assert.equal(watch.own, 4);
  assert.deepEqual(user, []);

  // Anything Rem didn't send is the user's: a motion, a step already counted, a press.
  raw(17, 11, [3, -4]);
  raw(17, 11, [30, -5]);
  raw(13, 10, null, keycode);
  raw(15, 9, null, 3);
  // A device that reports positions reports the distance from its last one.
  raw(17, 12, [410, 296]);
  assert.deepEqual(user.map(({ kind, source, dx, dy, detail }) => [kind, source, dx, dy, kind === "motion" ? undefined : detail]),
    [["motion", 11, 3, -4, undefined], ["motion", 11, 30, -5, undefined], ["key", 10, undefined, undefined, keycode],
      ["button", 9, undefined, undefined, 3], ["motion", 12, 10, -4, undefined]]);
  assert.equal(watch.own, 4);
  assert.equal(await watch.seenOwn(4, 20), false, "nothing more of Rem's showed up");

  // A device that appeared after the watch started is looked up before its motion counts.
  const before = queries.length;
  raw(17, 13, [900, 700]);
  assert.equal(queries.length, before + 1);
  assert.equal(user.length, 5);
  watch.stop();
  assert.equal(await watch.seenOwn(4, 1000), false);
});

test("watchInput is null without XInput 2.1, so raw input during a game's grab can't be trusted", async () => {
  const { client, driver } = driverWith();
  inputClient(client, { version: { major: 2, minor: 0 } });
  assert.equal(await driver.watchInput(() => {}), null);
});

async function notifiedWait(t, until = "title_contains") {
  t.mock.timers.enable({ apis: ["Date", "setInterval", "setTimeout"] });
  const windows = { 11: { netName: "Notes" }, 12: { netName: "Export" } };
  const { driver, client } = driverWith({ stacking: [11, 12], active: 11, windows });
  const wire = new X11Client();
  for (const method of ["on", "once", "off"]) client[method] = wire[method].bind(wire);
  client.atoms = new Map([["_NET_ACTIVE_WINDOW", 101], ["_NET_WM_NAME", 102], ["WM_NAME", 39]]);
  const masks = new Map();
  client.selectInput = (window, mask) => masks.set(window, mask);
  const control = createComputerControl({ driver });
  t.after(() => control.stop());
  const abort = new AbortController();
  const wait = { type: "wait", seconds: 1, until };
  if (until === "title_contains") wait.title = "Saved";
  const state = {
    windows, control, client, driver, wire, masks, abort,
    notify(window, atom, sent = false) {
      wire.emit("event", { type: EVENT.PropertyNotify, sent, data: X11Client.words(0, window, atom) });
    },
    async advance(ms) { t.mock.timers.tick(ms); await tick(); },
  };
  const actions = [wait, { type: "move", x: 10, y: 10 }];
  control.handle({ action: "act", actions, screenshot: false }, undefined, undefined, abort.signal)
    .then((reply) => { state.reply = reply; });
  await tick(); // Finish the initial scan at time zero.
  await state.advance(25);
  return state;
}

for (const atom of [102, 39]) {
  test(`X11 title notification ${atom} wakes a verified wait before its first poll`, async (t) => {
    const state = await notifiedWait(t);
    const { driver, masks, wire, notify, advance, windows } = state;
    assert.equal(masks.get(ROOT), MASK.StructureNotify | MASK.PropertyChange);
    assert.equal(masks.get(11), MASK.PropertyChange);
    const scans = t.mock.method(driver, "windows");
    const reads = t.mock.method(driver, "focusedWindow");
    notify(12, atom);
    notify(11, atom, true);
    notify(11, 777);
    await advance(2);
    assert.equal(reads.mock.callCount(), 0);
    assert.equal(scans.mock.callCount(), 0);
    const version = driver.screenVersion;
    wire.emit("event", { type: EVENT.ConfigureNotify, data: X11Client.words(0, ROOT, ROOT) });
    assert.notEqual(driver.screenVersion, version);
    for (let i = 0; i < 100; i++) notify(11, atom);
    await advance(1);
    assert.equal(reads.mock.callCount(), 1);
    assert.equal(scans.mock.callCount(), 0, "an unchanged title only needs the focused window");
    assert.equal(state.reply, undefined, "a notification alone proves nothing");
    windows[11].netName = "Saved";
    for (let i = 0; i < 100; i++) notify(11, atom);
    await advance(33);
    assert.equal(reads.mock.callCount(), 2);
    assert.equal(scans.mock.callCount(), 1, "refresh the whole list after a match");
    assert.equal(state.reply.result.windows.find((w) => w.focused).title, "Saved");
    assert.equal(state.reply.result.titleMatched, true);
    assert.equal(state.reply.result.done, 1);
    assert.ok(Date.now() < 150);
    assert.equal(masks.get(ROOT), MASK.StructureNotify);
    assert.equal(masks.get(11), 0);
    assert.equal(wire.listenerCount("event"), 1, "only resize monitoring remains");
    assert.equal(wire.listenerCount("closed"), 0);
  });
}

test("X11 focus notifications recheck restrictions and return only a permitted dialog", async (t) => {
  const state = await notifiedWait(t, "focus_changed");
  state.client.active = 12;
  state.windows[12].wmClass = ["konsole", "Konsole"];
  state.notify(ROOT, 101);
  await state.advance(1);
  assert.equal(state.reply, undefined);
  state.windows[12].wmClass = ["notes", "Notes"];
  state.notify(ROOT, 101);
  await state.advance(33);
  assert.equal(state.reply.result.focusChanged, true);
  assert.equal(state.reply.result.windows[0].title, "Export");
  assert.deepEqual(state.client.log, []);
  assert.equal(state.wire.listenerCount("event"), 1);
});

test("a missed X11 title event still polls and a flood cannot extend the deadline", async (t) => {
  const state = await notifiedWait(t);
  const scans = t.mock.method(state.driver, "windows");
  const reads = t.mock.method(state.driver, "focusedWindow");
  await state.advance(125);
  assert.equal(reads.mock.callCount(), 1);
  assert.equal(scans.mock.callCount(), 0);
  for (let i = 0; i < 85; i++) {
    state.notify(11, 102);
    await state.advance(10);
  }
  assert.equal(Date.now(), 1000);
  assert.equal(state.reply.result.titleMatched, false);
  assert.ok(reads.mock.callCount() < 32);
  assert.ok(scans.mock.callCount() <= 2);
  assert.equal(state.wire.listenerCount("event"), 1);
  assert.deepEqual(state.client.log, []);
});

for (const event of ["Stop", "disconnect", "Pause"]) {
  test(`${event} removes X11 wait listeners during a pending scan`, async (t) => {
    const state = await notifiedWait(t);
    const scan = Promise.withResolvers();
    const scans = t.mock.method(state.driver, "windows", () => scan.promise);
    state.windows[11].netName = "Saved";
    state.notify(11, 102);
    await state.advance(1);
    state.notify(11, 102);
    if (event === "Stop") state.control.stop();
    if (event === "disconnect") state.abort.abort();
    if (event === "Pause") state.control.pause();
    await state.advance(150);
    assert.equal(state.reply.result.done, 0);
    assert.equal(state.wire.listenerCount("event"), 1);
    assert.equal(state.wire.listenerCount("closed"), 0);
    scan.resolve([]);
    await state.advance(1000);
    assert.equal(scans.mock.callCount(), 1);
    assert.deepEqual(state.client.log, []);
  });
}

test("the X11 driver says when the window with the keyboard is a dialog, so a Save dialog refuses hidden folders", async () => {
  const windows = {
    10: { instance: "gimp", name: "Gimp", x: 0, y: 0, width: 800, height: 600 },
    11: { instance: "gimp", name: "Gimp", title: "Export Image", dialog: true, x: 100, y: 100, width: 400, height: 300 },
  };
  const client = fakeClient({ windows });
  const driver = createX11Driver({ client });
  assert.equal(await driver.isDialog(11), true);
  assert.equal(await driver.isDialog(10), false);
  client.atoms32 = async () => { throw new Error("BadWindow"); };
  assert.equal(await driver.isDialog(11), false);
});
