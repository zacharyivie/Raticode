require("./test-tmp.cjs");
// RT Computer Use's X11 driver against a real X server (a private Xvfb): a window gets
// the keys and text the driver sends, with the Ctrl and Shift state they need, and the
// keymap is the same afterwards. The window reads its events the way an app does, and
// decodes each keycode through the server's own keyboard mapping, refreshed on every
// MappingNotify after APP_REFRESH_MS, so a character typed through the driver's spare
// keycode decodes only if the driver waited for the app before pressing the key.
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const { findExecutable, startXvfb } = require("./background-display.cjs");
const { skipWithoutUnixSockets } = require("./fake-desktop-bus.cjs");
const { EVENT, MASK, X11Client } = require("../x11-client.cjs");
const { KeyboardRefusal, createX11Driver } = require("../computer-x11.cjs");
const { createComputerControl } = require("../computer-control.cjs");

const XVFB = process.platform === "linux" ? findExecutable("Xvfb") : "";
const KEY_PRESS = 2;
const KEY_RELEASE = 3;
const MAPPING_NOTIFY = 34;
const MAPPING_KEYBOARD = 1;
const STATE = { shift: 1, lock: 2, control: 4 };
const MASK_KEYS = 1 | 2; // KeyPress, KeyRelease
// How long the window takes to read the keyboard mapping again after a MappingNotify,
// as a busy app's event loop does: well inside the driver's 30 ms wait for it.
const APP_REFRESH_MS = 10;
const NAMES = new Map([
  [0xffe3, "Control_L"], [0xffe1, "Shift_L"], [0xff09, "Tab"], [0xfe20, "ISO_Left_Tab"],
  [0x73, "s"], [0x2b, "plus"], [0x21, "exclam"], [0x41, "A"], [0x62, "b"], [0xe9, "eacute"],
]);

// A display number nothing else uses: no socket and no lock file.
function freeDisplay() {
  for (let tries = 0; tries < 50; tries += 1) {
    const number = 200 + Math.floor(Math.random() * 400);
    if (!fs.existsSync(`/tmp/.X11-unix/X${number}`) && !fs.existsSync(`/tmp/.X${number}-lock`)) return `:${number}`;
  }
  throw new Error("No free X display number between 200 and 599.");
}

// CreateWindow with the root's depth and visual, a white background, and the
// events an app asks for; then its WM_CLASS and title, mapped.
async function createFixture(client, { wmClass, title }) {
  const words = X11Client.words;
  const id = client.ridBase + 1;
  const events = MASK_KEYS | MASK.FocusChange;
  client.send(1, 0, words(id, client.root, 40 | (40 << 16), 400 | (300 << 16), 0, 0, 0x2 | 0x800, 0xffffff, events));
  async function property(name, type, value) {
    const header = words(id, await client.atom(name), await client.atom(type), 8, value.length);
    client.send(18, 0, Buffer.concat([header, value, Buffer.alloc((4 - (value.length % 4)) % 4)])); // ChangeProperty, Replace
  }
  await property("WM_CLASS", "STRING", Buffer.from(`${wmClass.instance}\0${wmClass.name}\0`, "latin1"));
  await property("_NET_WM_NAME", "UTF8_STRING", Buffer.from(title, "utf8"));
  client.mapWindow(id);
  await client.sync();
  return id;
}

// What the window received, as an app reads it: each key event decoded through the
// keyboard mapping it read last, read again APP_REFRESH_MS after each MappingNotify.
async function watchKeys(client, window) {
  const first = client.minKeycode;
  const count = client.maxKeycode - first + 1;
  const readMapping = () => client.keyboardMapping(first, count);
  let mapping = await readMapping();
  const received = [];
  let focused = false;
  let queue = Promise.resolve();
  let failure = null;
  client.on("event", ({ type, data }) => {
    queue = queue.then(async () => {
      if (type === MAPPING_NOTIFY && data[4] === MAPPING_KEYBOARD) {
        await new Promise((resolve) => setTimeout(resolve, APP_REFRESH_MS));
        mapping = await readMapping();
      } else if (type === EVENT.FocusIn && data.readUInt32LE(4) === window) {
        focused = true;
      } else if (type === KEY_PRESS || type === KEY_RELEASE) {
        const keycode = data[1];
        const state = data.readUInt16LE(28);
        const row = mapping.keysyms.slice((keycode - first) * mapping.perKeycode, (keycode - first + 1) * mapping.perKeycode);
        const shift = Boolean(state & STATE.shift);
        // The core protocol's rule for group 1: Shift picks the second keysym when there is one.
        const keysym = (shift && row[1]) || row[0];
        received.push({
          type: type === KEY_PRESS ? "press" : "release",
          window: data.readUInt32LE(12),
          keycode,
          keysym,
          control: Boolean(state & STATE.control),
          shift,
          lock: Boolean(state & STATE.lock),
        });
      }
    }).catch((error) => { failure ??= error; });
  });
  return {
    readMapping,
    get focused() { return focused; },
    // Everything the server sent before now, decoded, and then forgotten.
    async take() {
      await client.sync();
      await queue;
      if (failure) throw failure;
      return received.splice(0);
    },
  };
}

function describe({ keysym, control, shift }) {
  const name = NAMES.get(keysym) ?? `0x${keysym.toString(16)}`;
  return `${control ? "Ctrl+" : ""}${shift ? "Shift+" : ""}${name}`;
}

// The presses in order, as "Ctrl+Shift+plus", after checking that every event went to
// the fixture and that each pressed key was released, last pressed first.
function presses(events, window) {
  assert.ok(events.every((event) => event.window === window), JSON.stringify(events));
  assert.ok(events.every((event) => !event.lock), "Caps Lock was on");
  const held = [];
  for (const event of events) {
    if (event.type === "press") held.push(event.keycode);
    else assert.equal(event.keycode, held.pop(), `released out of order: ${JSON.stringify(events)}`);
  }
  assert.deepEqual(held, [], "a key was left pressed");
  return events.filter((event) => event.type === "press").map(describe);
}

test("a real X window receives the keys and text RT Computer Use sends, and the keymap is left as it was", {
  skip: process.platform !== "linux" ? "X11 input runs on Linux" : XVFB ? false : "Xvfb is not installed",
  timeout: 60000,
}, async (t) => {
  if (await skipWithoutUnixSockets(t)) return;
  const display = freeDisplay();
  // Without GLX: the keyboard needs no OpenGL, and loading the machine's OpenGL driver
  // crashed Xvfb in Raticode's check sandbox (SIGABRT after a segfault in libEGL).
  const { xvfb, ready } = startXvfb(display, { screen: "640x480x24", args: ["-extension", "GLX"] });
  const watcher = new X11Client({ display });
  const driver = createX11Driver({ display });
  t.after(() => {
    driver.close();
    watcher.close();
    xvfb.kill();
  });
  await ready;
  await watcher.connect();

  const fixture = await createFixture(watcher, { wmClass: { instance: "raticode-keys", name: "KeyFixture" }, title: "Keys — fixture" });
  const keys = await watchKeys(watcher, fixture);
  watcher.setInputFocus(fixture);
  await keys.take();
  assert.equal(keys.focused, true, "the fixture window never got the keyboard focus");
  assert.equal(await watcher.inputFocus(), fixture);

  const windows = await driver.windows();
  assert.deepEqual(windows.map(({ id, app, appInstance, title, focused }) => ({ id, app, appInstance, title, focused })),
    [{ id: fixture, app: "KeyFixture", appInstance: "raticode-keys", title: "Keys — fixture", focused: true }]);

  const before = await keys.readMapping();

  assert.equal(await driver.keys("ctrl+s"), true);
  assert.deepEqual(presses(await keys.take(), fixture), ["Control_L", "Ctrl+s"]);

  // The plus and the exclamation mark are on the Shift level of a US layout, so the
  // driver holds Shift for them inside the shortcut.
  assert.equal(await driver.keys("ctrl++"), true);
  assert.deepEqual(presses(await keys.take(), fixture), ["Control_L", "Ctrl+Shift_L", "Ctrl+Shift+plus"]);

  assert.equal(await driver.keys("ctrl+!"), true);
  assert.deepEqual(presses(await keys.take(), fixture), ["Control_L", "Ctrl+Shift_L", "Ctrl+Shift+exclam"]);

  // An app reads Shift+Tab as ISO_Left_Tab, the Tab key's Shift level.
  assert.equal(await driver.keys("shift+tab"), true);
  assert.deepEqual(presses(await keys.take(), fixture), ["Shift_L", "Shift+ISO_Left_Tab"]);

  // "é" isn't on a US layout: the driver puts it on a spare keycode for one press.
  assert.equal(await driver.type("Ab!é"), 4);
  assert.deepEqual(presses(await keys.take(), fixture), ["Shift_L", "Shift+A", "b", "Shift_L", "Shift+exclam", "eacute"]);
  assert.deepEqual(await keys.readMapping(), before, "type('Ab!é') left the keymap changed");

  assert.equal(await driver.type("é"), 1);
  assert.deepEqual(presses(await keys.take(), fixture), ["eacute"]);
  assert.deepEqual(await keys.readMapping(), before, "type('é') left the keymap changed");

  // A shortcut never borrows the spare keycode: it is refused before anything is sent.
  await assert.rejects(driver.keys("ctrl+é"), (error) => error instanceof KeyboardRefusal && /no key for "ctrl\+é"/.test(error.message));
  assert.deepEqual(await keys.take(), [], "a refused shortcut still sent keys");
  assert.deepEqual(await keys.readMapping(), before, "a refused keys('ctrl+é') changed the keymap");

  assert.equal(await driver.allKeysUp(), true);

  // The paste check reads who holds the CLIPBOARD: nobody yet, then the window that
  // took it as an app does when it copies (SetSelectionOwner, CurrentTime).
  assert.equal(await driver.clipboardOwner(), 0);
  watcher.send(22, 0, X11Client.words(fixture, await watcher.atom("CLIPBOARD"), 0));
  await watcher.sync();
  assert.equal(await driver.clipboardOwner(), fixture);
});

// A game's view of the display: XInput 2 raw input from every device, as a game that
// captured the pointer reads it, in the order the server delivered it.
async function rawReader(client) {
  const xi = await client.extension("XInputExtension");
  await client.xiQueryVersion(xi);
  const devices = await client.xiDevices(xi);
  const name = new Map(devices.map(({ id, name: deviceName }) => [id, deviceName]));
  client.xiSelectRaw(xi, ["Motion", "ButtonPress", "ButtonRelease", "KeyPress", "KeyRelease"]);
  await client.sync();
  const events = [];
  client.on("event", (event) => {
    const raw = X11Client.rawEvent(event, xi);
    if (raw) events.push({ ...raw, from: name.get(raw.source) });
  });
  return {
    xi,
    devices,
    async take() {
      await client.sync();
      return events.splice(0);
    },
  };
}

// The user's own mouse: Xvfb's built-in pointer device, pressed through XInput 1 device
// events, so the server reports it from that device rather than from XTEST.
async function userMouse(client, { xi, devices }) {
  const text = Buffer.from("XInputExtension");
  const query = Buffer.alloc(4 + text.length + ((4 - (text.length % 4)) % 4));
  query.writeUInt16LE(text.length, 0);
  text.copy(query, 4);
  const firstEvent = (await client.request(98, 0, query))[10];
  const xtest = await client.extension("XTEST");
  const mouse = devices.find(({ use, name }) => use === 3 && !/XTEST/.test(name));
  await client.request(xi, 3, Buffer.from([mouse.id, 0, 0, 0])); // XI 1 OpenDevice
  const send = (type, detail) => {
    const body = Buffer.alloc(32);
    body[0] = type;
    body[1] = detail;
    body.writeUInt32LE(client.root, 8);
    body[31] = mouse.id;
    client.send(xtest, 2, body);
  };
  return {
    name: mouse.name,
    async click() {
      send(firstEvent + 3, 1); // DeviceButtonPress
      send(firstEvent + 4, 1); // DeviceButtonRelease
      await client.sync();
    },
  };
}

test("on a real X server Rem walks and turns at once: raw relative deltas inside the key hold, the button up before the key, and the user's own click doesn't pause Rem", {
  skip: process.platform !== "linux" ? "X11 input runs on Linux" : XVFB ? false : "Xvfb is not installed",
  timeout: 60000,
}, async (t) => {
  if (await skipWithoutUnixSockets(t)) return;
  const display = freeDisplay();
  const { xvfb, ready } = startXvfb(display, { screen: "640x480x24", args: ["-extension", "GLX"] });
  const game = new X11Client({ display });
  const driver = createX11Driver({ display });
  let control;
  t.after(() => {
    control?.stop();
    driver.close();
    game.close();
    xvfb.kill();
  });
  await ready;
  await game.connect();
  const fixture = await createFixture(game, { wmClass: { instance: "raticode-game", name: "GameFixture" }, title: "Game — fixture" });
  game.setInputFocus(fixture);
  await game.sync();
  const raw = await rawReader(game);
  const mouse = await userMouse(game, raw);
  // The pointer starts over the game's window.
  assert.equal(await driver.move(100, 100), true);
  await raw.take();

  control = createComputerControl({
    driver,
    encode: async () => ({ data: "eA==", mimeType: "image/jpeg" }),
    programNames: () => [],
    permissions: () => ({ auto: true, seen: true }),
  });
  const act = (actions) => control.handle({ action: "act", agent: "a".repeat(32), label: "Rem", actions, screenshot: false });

  const { result } = await act([{ type: "key", keys: "w", holdSeconds: 0.5, intent: "Walk forward", during: [
    { type: "look", dx: 120, dy: -16, seconds: 0.2, intent: "Turn right" },
    { type: "click", intent: "Swing" },
  ] }]);
  assert.equal(result.done, 1, JSON.stringify(result));
  const events = await raw.take();
  assert.ok(events.every(({ from }) => /^Virtual core XTEST (pointer|keyboard)$/.test(from)), "all of it came from Rem's own devices");
  const order = events.map(({ kind, press }) => (kind === "motion" ? "motion" : `${kind} ${press ? "down" : "up"}`));
  const steps = order.filter((kind) => kind !== "motion");
  assert.deepEqual(steps, ["key down", "button down", "button up", "key up"]);
  const motion = events.filter(({ kind }) => kind === "motion");
  assert.ok(motion.length >= 10, `the look went out in small steps, not one jump (${motion.length})`);
  assert.ok(order.indexOf("motion") > order.indexOf("key down") && order.lastIndexOf("motion") < order.indexOf("button down"),
    "every step arrived while the key was down, before the click");
  // A game reading raw input sees exactly the distance Rem asked for, not screen positions.
  assert.equal(motion.reduce((sum, { dx }) => sum + dx, 0), 120);
  assert.equal(motion.reduce((sum, { dy }) => sum + dy, 0), -16);
  assert.equal(await game.allKeysUp(), true);
  assert.equal((await game.pointer()).buttons, 0);

  // The user clicks their own mouse while Rem holds W: Rem doesn't pause and W stays down.
  // Pause then pauses Rem and W comes up at once, though the pointer never moved.
  const before = await game.pointer();
  const started = Date.now();
  const holding = act([{ type: "key", keys: "w", holdSeconds: 5, during: [{ type: "look", dx: 0, seconds: 4 }] }]);
  await new Promise((resolve) => setTimeout(resolve, 150));
  assert.equal(await game.allKeysUp(), false, "W is down during the hold");
  await mouse.click();
  await new Promise((resolve) => setTimeout(resolve, 150));
  assert.equal(control.status().paused, false, "the user's click doesn't pause Rem");
  assert.equal(await game.allKeysUp(), false, "W is still down after the user's click");
  assert.equal(control.pause(), true);
  const taken = await holding;
  assert.equal(taken.result.paused, true, JSON.stringify(taken.result));
  assert.ok(Date.now() - started < 2500, "Pause ended the hold");
  assert.equal(await game.allKeysUp(), true);
  const after = await game.pointer();
  assert.deepEqual([after.x, after.y], [before.x, before.y]);
  const taking = (await raw.take()).filter(({ kind }) => kind !== "motion").map(({ kind, press, from }) => `${kind} ${press ? "down" : "up"} ${from}`);
  assert.deepEqual(taking, ["key down Virtual core XTEST keyboard", `button down ${mouse.name}`, `button up ${mouse.name}`,
    "key up Virtual core XTEST keyboard"]);
  control.stop();
  control = null;

  // Raticode quits in the middle of a hold: the driver lets go before its connection closes.
  let holdStarted;
  const started2 = new Promise((resolve) => { holdStarted = resolve; });
  const quitting = driver.keys("w", () => true, async () => { holdStarted(); await new Promise(() => {}); });
  void quitting.catch(() => {});
  await started2;
  assert.equal(await driver.button(1, true, () => true), true);
  assert.equal(await game.allKeysUp(), false);
  assert.deepEqual((await raw.take()).filter(({ kind }) => kind !== "motion").map(({ kind, press }) => `${kind} ${press ? "down" : "up"}`),
    ["key down", "button down"]);
  driver.close();
  const released = await raw.take();
  for (let tries = 0; tries < 20 && !released.some(({ kind, press }) => kind === "key" && !press); tries += 1) {
    await new Promise((resolve) => setTimeout(resolve, 25));
    released.push(...await raw.take());
  }
  assert.deepEqual(released.filter(({ kind }) => kind !== "motion").map(({ kind, press, from }) => `${kind} ${press ? "down" : "up"} ${from}`), [
    "button up Virtual core XTEST pointer", "key up Virtual core XTEST keyboard",
  ]);
  assert.equal(await game.allKeysUp(), true);
  assert.equal((await game.pointer()).buttons, 0);
});
