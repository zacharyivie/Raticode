// RT Computer Use's held controls (computer-held.cjs) and how computer-control.cjs runs them:
// keys, buttons and a steady mouse movement that keep going between Rem's decisions under a
// lease, local reflexes (stuck, changed, target lock, watch rules, pulses), and every way
// they let go: the lease, Stop, takeover, a focus change, the end of the turn, another batch
// and a failure. The driver is a stand-in that draws a simple scene for the window's pixels.
const test = require("node:test");
const assert = require("node:assert/strict");
const {
  bestShift, createHeldRunner, createMeter, createTracker, frameDiff, greyFrame, heldInputs, prepareHeld,
} = require("../computer-held.cjs");
const { createComputerControl } = require("../computer-control.cjs");

const OWNER = "a".repeat(32);
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

// A BGRA image painted by paint(x, y) → [r, g, b].
function picture(width, height, paint) {
  const data = Buffer.alloc(width * height * 4);
  for (let y = 0; y < height; y += 1) {
    for (let x = 0; x < width; x += 1) {
      const [r, g, b] = paint(x, y);
      const offset = (y * width + x) * 4;
      data[offset] = b;
      data[offset + 1] = g;
      data[offset + 2] = r;
      data[offset + 3] = 255;
    }
  }
  return { width, height, data };
}

// A textured backdrop that slides with the camera: smooth blobs, so lining frames up works.
const texture = (x, y) => {
  const value = 110 + 60 * Math.sin(x / 9) * Math.cos(y / 13) + 40 * Math.sin((x + 2 * y) / 23);
  return [value, value * 0.9, value * 0.8];
};

// A game window on an X11 screen. scene(rect, driver) paints what the window shows; by
// default a backdrop that moves on its own, so the view never looks stuck.
const GAME = { id: 7, app: "ArenaGame", appInstance: "arena", title: "Arena", x: 0, y: 0, width: 320, height: 200, focused: true };
function heldDriver({ scene = null, failPress = null } = {}) {
  const input = [];
  const devices = { own: 0, closed: false, stop() {} };
  let onUser = () => {};
  const started = Date.now();
  const driver = {
    kind: "x11",
    point: { x: 160, y: 100 },
    list: [GAME],
    input,
    devices,
    // The sum of Rem's relative mouse movement: the camera's heading in this stand-in.
    heading: { x: 0, y: 0 },
    captures: 0,
    async windows() { return driver.list; },
    async screen() { return { width: 1280, height: 720 }; },
    async capture(rect = { x: 0, y: 0, width: 1280, height: 720 }) {
      driver.captures += 1;
      if (scene) return scene(rect, driver);
      const shift = (Date.now() - started) / 10;
      return picture(rect.width, rect.height, (x, y) => texture(x + shift, y));
    },
    async pointer() { return driver.point; },
    async move(x, y) { driver.point = { x, y }; input.push(["move", x, y]); },
    async moveBy(dx, dy, active) {
      if (active && !active()) return false;
      devices.own += 1;
      driver.heading.x += dx;
      driver.heading.y += dy;
      input.push(["moveBy", dx, dy]);
      return true;
    },
    async button(button, down, active) {
      if (down && active && !active()) return false;
      devices.own += 1;
      input.push(["button", button, down, Date.now()]);
      return true;
    },
    async press(key, down, active) {
      if (failPress?.(key, down)) throw new Error("X11 rejected keyboard input (error 2).");
      if (down && active && !active()) return false;
      devices.own += 1;
      input.push([down ? "down" : "up", key, Date.now()]);
      return true;
    },
    async keys(keys, active, hold) {
      devices.own += 1;
      input.push(["keys", keys]);
      await hold?.();
      return true;
    },
    async type(text) { input.push(["type", text]); return [...text].length; },
    async allKeysUp() { return true; },
    async watchInput(callback) { onUser = callback; return devices; },
    user: (event) => onUser(event),
  };
  return driver;
}

function setup(driver, { grant = null } = {}) {
  const logged = [];
  const control = createComputerControl({
    driver,
    encode: async (image, size) => ({ data: Buffer.from(`${size.width}x${size.height}`).toString("base64"), mimeType: "image/jpeg" }),
    programNames: () => [],
    permissions: () => ({ auto: true, seen: true }),
    setWatch: () => 1,
    clearWatch: () => {},
    log: { write: (entry) => logged.push(entry) },
  });
  const held = (action, extra = {}) => control.handle({
    action: "act", agent: OWNER, label: "Rem", screenshot: false, actions: [{ type: "held_controls", ...action }], ...extra,
  }, grant);
  return { control, held, logged };
}

// Keys still down in the stand-in's input log.
function keysDown(input) {
  const down = new Set();
  for (const [kind, key] of input) {
    if (kind === "down") down.add(key);
    if (kind === "up") down.delete(key);
  }
  return [...down];
}
const buttonsDown = (input) => {
  const down = new Set();
  for (const [kind, button, pressed] of input) if (kind === "button") (pressed ? down.add(button) : down.delete(button));
  return [...down];
};
const moves = (input) => input.filter(([kind]) => kind === "moveBy");
const sum = (input, index) => moves(input).reduce((total, step) => total + step[index], 0);
async function until(check, ms = 2000) {
  const end = Date.now() + ms;
  while (!check()) {
    if (Date.now() > end) return false;
    await sleep(5);
  }
  return true;
}

// ---- Validation -----------------------------------------------------------------------

test("held controls take only single movement keys and buttons: never Esc, Enter, function keys, typing or combos", () => {
  assert.deepEqual(prepareHeld({ type: "held_controls", hold: ["W", "Shift", "space"], turn: { dx: 300 } }),
    { hold: ["w", "shift", "space"], turn: { dx: 300, dy: 0 } });
  assert.throws(() => prepareHeld({ hold: ["esc"] }), /never hold or press Esc/);
  assert.throws(() => prepareHeld({ hold: ["enter"] }), /single keys/);
  assert.throws(() => prepareHeld({ hold: ["f4"] }), /single keys/);
  assert.throws(() => prepareHeld({ hold: ["ctrl+w"] }), /single keys/);
  assert.throws(() => prepareHeld({ hold: ["super"] }), /single keys/);
  assert.throws(() => prepareHeld({ hold: ["a", "b", "c", "d", "e", "f", "g"] }), /up to 6/);
  assert.throws(() => prepareHeld({ seconds: 5 }), /lease, from 0.1 to 3/);
  assert.throws(() => prepareHeld({ turn: { dx: 9000 } }), /-4000 to 4000/);
  assert.throws(() => prepareHeld({ text: "hello" }), /doesn't take text/);
  assert.throws(() => prepareHeld({ watch: [{ region: { x: 0, y: 0, width: 10, height: 10 }, when: "shrinks", do: [{ type: "type", text: "x" }] }] }),
    /never type/);
  assert.throws(() => prepareHeld({ watch: [{ region: { x: 0, y: 0, width: 10, height: 10 }, when: "shrinks", do: [{ type: "key", keys: "escape" }] }] }),
    /never hold or press Esc/);
  assert.throws(() => prepareHeld({ pulse: [{ keys: "return", every: 0.5 }] }), /single keys/);
  assert.throws(() => prepareHeld({ track: { x: 1, y: 1, width: 10, height: 10 }, turn: { dx: 100 } }), /turn or track, not both/);
  assert.throws(() => prepareHeld({ release: true, hold: ["w"] }), /by itself/);
  // Everything that could be down at once, modifiers first, for the gate.
  assert.deepEqual(heldInputs({
    hold: ["w"], buttons: ["right"], pulse: [{ button: "left", every: 1, hold: 0.05 }, { key: "e", every: 1, hold: 0.05 }],
    watch: [{ steps: [{ type: "key", key: "shift" }, { type: "button", button: "middle" }] }],
  }), { keys: ["shift", "e", "w"], buttons: ["right", "left", "middle"] });
});

// ---- Frames ---------------------------------------------------------------------------

test("the frame analysis finds how far the view turned, a target that moved and a bar that shrank", () => {
  const a = picture(320, 200, (x, y) => texture(x, y));
  const b = picture(320, 200, (x, y) => texture(x + 24, y));
  const shift = bestShift(greyFrame(a), greyFrame(b));
  // The view moved 24 window pixels left: 9 analysis pixels at 120 wide.
  assert.equal(shift.dx, -9);
  assert.equal(shift.dy, 0);
  assert.ok(shift.diff < 3, `lined up, the frames match (${shift.diff})`);
  assert.ok(frameDiff(greyFrame(a), greyFrame(b)).diff > 10, "unaligned they don't");

  const target = (cx, cy) => (x, y) => (Math.abs(x - cx) < 10 && Math.abs(y - cy) < 10 ? [230, 40, 40] : texture(x, y));
  const tracker = createTracker(picture(320, 200, target(100, 80)), { x: 90, y: 70, width: 20, height: 20 });
  for (let step = 1; step <= 5; step += 1) tracker.step(picture(320, 200, target(100 + step * 6, 80 + step * 2)));
  assert.equal(tracker.lost, false);
  assert.ok(Math.abs(tracker.center.x - 130) <= 2 && Math.abs(tracker.center.y - 90) <= 2, JSON.stringify(tracker.center));
  tracker.step(picture(320, 200, () => [20, 20, 20]));
  tracker.step(picture(320, 200, () => [20, 20, 20]));
  tracker.step(picture(320, 200, () => [20, 20, 20]));
  assert.equal(tracker.lost, true, "three frames without it: lost");

  const bar = (fill) => (x, y) => (y >= 180 && y < 190 && x >= 20 && x < 120 ? (x < 20 + fill ? [40, 200, 60] : [30, 30, 30]) : texture(x, y));
  const rule = { region: { x: 20, y: 180, width: 100, height: 10 }, when: "shrinks", by: 0.1 };
  const meter = createMeter(picture(320, 200, bar(100)), rule);
  assert.ok(meter.measure(picture(320, 200, bar(95))).amount < 0.1, "5% gone isn't enough");
  assert.ok(meter.measure(picture(320, 200, bar(85))).amount >= 0.1, "15% gone is");
  // A frame where the bar seemed gone (drawn half way) fires once; the bar's return raises
  // the baseline again, so the next real drop still counts.
  const flicker = createMeter(picture(320, 200, bar(80)), rule);
  const gone = flicker.measure(picture(320, 200, bar(0)));
  assert.ok(gone.amount > 0.5);
  gone.rebase();
  assert.ok(flicker.measure(picture(320, 200, bar(80))).amount <= 0);
  assert.ok(flicker.measure(picture(320, 200, bar(65))).amount >= 0.1, "a real 15% drop after the flicker");
  const grows = createMeter(picture(320, 200, bar(50)), { ...rule, when: "grows" });
  assert.ok(grows.measure(picture(320, 200, bar(70))).amount >= 0.15);
  const changes = createMeter(picture(320, 200, texture), { region: { x: 200, y: 20, width: 60, height: 60 }, when: "changes", by: 0.25 });
  assert.ok(changes.measure(picture(320, 200, texture)).amount < 0.01);
  assert.ok(changes.measure(picture(320, 200, (x, y) => (x > 210 && x < 250 ? [250, 250, 0] : texture(x, y)))).amount > 0.4);
});

// ---- The lease ------------------------------------------------------------------------

test("held controls walk and turn at once, keep keys down across updates without letting go, and the lease lets go of everything", async () => {
  const driver = heldDriver();
  const { control, held } = setup(driver);
  const first = await held({ hold: ["w"], turn: { dx: 600 }, seconds: 1, returnAfter: 0.2, intent: "Walk and turn right" });
  assert.equal(first.result.done, 1, JSON.stringify(first.result));
  assert.equal(first.result.held.active, true);
  assert.deepEqual(first.result.held.holding, ["w"]);
  assert.deepEqual(keysDown(driver.input), ["w"], "w is still down after the reply");
  const turned = sum(driver.input, 1);
  assert.ok(turned >= 60 && turned <= 200, `turning at 600 steps a second for about 0.2 s (${turned})`);
  // Steps go out every 16 ms or so, not in one jump.
  assert.ok(moves(driver.input).every(([, dx]) => Math.abs(dx) <= 30), "small steps");
  assert.ok(first.frames?.length >= 1, "a filmstrip came with the reply");

  const update = await held({ hold: ["w", "shift"], turn: { dx: -400 }, seconds: 0.3, returnAfter: 0.05 });
  assert.equal(update.result.held.active, true, JSON.stringify(update.result));
  const ups = driver.input.filter(([kind]) => kind === "up");
  assert.deepEqual(ups, [], "the update never let go of w");
  assert.deepEqual(keysDown(driver.input).sort(), ["shift", "w"]);
  const updatedAt = Date.now();
  // No update: the lease runs out and everything comes up.
  assert.ok(await until(() => keysDown(driver.input).length === 0, 1500), "the lease let go of the keys");
  const releasedAt = driver.input.filter(([kind]) => kind === "up").at(-1)[2];
  assert.ok(releasedAt - updatedAt <= 300 + 120, `released within the 0.3 s lease plus a tick or two (${releasedAt - updatedAt} ms)`);
  // Modifiers come up last.
  assert.deepEqual(driver.input.filter(([kind]) => kind === "up").map(([, key]) => key), ["w", "shift"]);
  const stepsAfter = moves(driver.input).length;
  await sleep(80);
  assert.equal(moves(driver.input).length, stepsAfter, "no movement after the lease");
  const seen = await control.handle({ action: "observe", agent: OWNER, label: "Rem", screenshot: false });
  assert.equal(seen.result.held.active, false);
  assert.equal(seen.result.held.ended, "lease_ended");
  control.stop();
});

test("a key of the user's or Pause during held controls pauses Rem and lets go at once; the user's mouse doesn't", async () => {
  for (const event of [{ kind: "key", detail: 30 }, { kind: "Pause" }]) {
    const driver = heldDriver();
    const { control, held } = setup(driver);
    await held({ hold: ["w"], buttons: ["right"], turn: { dx: 300 }, seconds: 3, returnAfter: 0 });
    assert.deepEqual(keysDown(driver.input), ["w"]);
    assert.deepEqual(buttonsDown(driver.input), [3]);
    // Moving the mouse or pressing its buttons doesn't pause Rem or let go.
    driver.user({ kind: "motion", dx: 140, dy: 0, source: 9 });
    driver.user({ kind: "button", detail: 1 });
    assert.equal(control.status().paused, false, "the user's mouse");
    assert.deepEqual(keysDown(driver.input), ["w"]);
    const at = Date.now();
    if (event.kind === "Pause") control.pause();
    else driver.user(event);
    assert.equal(control.status().paused, true, event.kind);
    assert.ok(await until(() => !keysDown(driver.input).length && !buttonsDown(driver.input).length, 200), `${event.kind}: let go`);
    assert.ok(Date.now() - at < 100, `${event.kind}: within a tick (${Date.now() - at} ms)`);
    // The button comes up before the key.
    const order = driver.input.filter(([kind, , down]) => kind === "up" || (kind === "button" && down === false)).map(([kind]) => kind);
    assert.deepEqual(order, ["button", "up"]);
    const count = driver.input.length;
    await sleep(60);
    assert.equal(driver.input.length, count, "nothing after the pause");
    // The next held_controls waits for Resume instead of sending anything.
    const next = held({ hold: ["w"], returnAfter: 0 });
    await sleep(30);
    assert.equal(driver.input.length, count);
    control.stop();
    await next;
  }
});

test("Stop, the end of Rem's turn, a focus change and another batch each let go of everything", async () => {
  // Stop.
  let driver = heldDriver();
  let harness = setup(driver);
  await harness.held({ hold: ["w", "a"], seconds: 3, returnAfter: 0 });
  assert.equal(keysDown(driver.input).length, 2);
  harness.control.stop();
  assert.ok(await until(() => !keysDown(driver.input).length, 100), "Stop let go");

  // The turn's access ends while the controls run between calls.
  driver = heldDriver();
  let active = true;
  harness = setup(driver, { grant: { isActive: () => active } });
  await harness.held({ hold: ["w"], turn: { dx: 200 }, seconds: 3, returnAfter: 0 });
  active = false;
  assert.ok(await until(() => !keysDown(driver.input).length, 100), "the end of the turn let go");
  harness.control.stop();

  // Focus moves to another window.
  driver = heldDriver();
  harness = setup(driver);
  await harness.held({ hold: ["w"], seconds: 3, returnAfter: 0 });
  driver.list = [{ ...GAME, focused: false }, { id: 8, app: "Notes", appInstance: "notes", title: "Notes", x: 400, y: 0, width: 300, height: 300, focused: true }];
  assert.ok(await until(() => !keysDown(driver.input).length, 400), "a focus change let go");
  const seen = await harness.control.handle({ action: "observe", agent: OWNER, label: "Rem", screenshot: false });
  assert.equal(seen.result.held.ended, "check");
  assert.match(seen.result.held.events.find((item) => item.kind === "stopped").reason, /Focus moved to Notes/);
  harness.control.stop();

  // Another batch takes over: the keys come up before its input goes out.
  driver = heldDriver();
  harness = setup(driver);
  await harness.held({ hold: ["w"], seconds: 3, returnAfter: 0 });
  const other = await harness.control.handle({ action: "act", agent: OWNER, label: "Rem", screenshot: false, actions: [{ type: "key", keys: "e", intent: "Open the door" }] });
  assert.equal(other.result.heldReleased, true, JSON.stringify(other.result));
  const order = driver.input.map(([kind, key]) => `${kind} ${key}`);
  assert.ok(order.indexOf("up w") < order.indexOf("keys e"), order.join(", "));
  harness.control.stop();
});

test("release lets go at once, and a refused key, a desktop shortcut or a driver failure sends nothing more", async () => {
  let driver = heldDriver();
  let harness = setup(driver);
  await harness.held({ hold: ["d"], seconds: 3, returnAfter: 0 });
  const released = await harness.held({ release: true });
  assert.equal(released.result.held.active, false);
  assert.equal(released.result.held.ended, "released");
  assert.deepEqual(keysDown(driver.input), []);
  harness.control.stop();

  driver = heldDriver();
  harness = setup(driver);
  await assert.rejects(harness.held({ hold: ["escape"] }), /never hold or press Esc/);
  // alt+tab switches windows, and ctrl+alt is a desktop-wide shortcut: refused before any key.
  const switcher = await harness.held({ hold: ["alt", "tab"], returnAfter: 0 });
  assert.equal(switcher.result.done, 0);
  assert.match(switcher.result.stopped, /switch windows/);
  const shortcut = await harness.held({ hold: ["w"], pulse: [{ keys: "ctrl", every: 1 }, { keys: "alt", every: 1 }], returnAfter: 0 });
  assert.equal(shortcut.result.done, 0);
  assert.match(shortcut.result.stopped, /desktop-wide shortcuts/);
  assert.deepEqual(driver.input, [], "nothing went down");
  harness.control.stop();

  // The driver fails to press the second key: the first comes up and Rem hears why.
  driver = heldDriver({ failPress: (key, down) => key === "a" && down });
  harness = setup(driver);
  const failed = await harness.held({ hold: ["w", "a"], seconds: 3, returnAfter: 0.3 });
  assert.match(failed.result.stopped, /input error/, JSON.stringify(failed.result));
  assert.match(failed.result.driverError, /rejected keyboard input/);
  assert.deepEqual(keysDown(driver.input), []);
  harness.control.stop();
});

// ---- Reflexes -------------------------------------------------------------------------

test("walking into a wall stops by itself: the view stops changing while keys are held", async () => {
  // The scene moves only while the stand-in's wall isn't reached: after 300 ms it freezes.
  const started = Date.now();
  const driver = heldDriver({ scene: (rect) => {
    const walked = Math.min(Date.now() - started, 300) / 5;
    return picture(rect.width, rect.height, (x, y) => texture(x + walked, y + walked / 3));
  } });
  const { control, held } = setup(driver);
  const reply = await held({ hold: ["w"], seconds: 3, returnAfter: 2.5, stopOn: ["stuck"], intent: "Walk forward" });
  const elapsed = Date.now() - started;
  assert.equal(reply.result.held.ended, "stuck", JSON.stringify(reply.result));
  assert.match(reply.result.stopped, /stopped moving/);
  assert.ok(elapsed < 1600, `stopped soon after the wall, not at the lease (${elapsed} ms)`);
  assert.deepEqual(keysDown(driver.input), []);
  assert.ok(reply.result.held.events.some((item) => item.kind === "stuck"));
  control.stop();
});

test("a watch rule blocks within a fraction of a second when a bar shrinks, then wakes Rem", async () => {
  let hitAt = null;
  const driver = heldDriver({ scene: (rect) => {
    const fill = hitAt && Date.now() >= hitAt ? 70 : 100;
    return picture(rect.width, rect.height, (x, y) => (y >= 180 && y < 190 && x >= 20 && x < 120
      ? (x < 20 + fill ? [40, 200, 60] : [30, 30, 30]) : texture(x + Date.now() / 20, y)));
  } });
  const { control, held } = setup(driver);
  const call = held({
    hold: ["w"], seconds: 3, returnAfter: 2.5,
    watch: [{ region: { x: 20, y: 180, width: 100, height: 10 }, when: "shrinks", by: 0.1, intent: "Block when hit",
      do: [{ type: "button", button: "right", seconds: 0.2 }, { type: "key", keys: "s", seconds: 0.1 }], then: "wake" }],
  });
  await sleep(300);
  hitAt = Date.now();
  const reply = await call;
  assert.ok(await until(() => driver.input.some(([kind, button, down]) => kind === "button" && button === 3 && down), 500), JSON.stringify(reply.result));
  const block = driver.input.find(([kind, button, down]) => kind === "button" && button === 3 && down);
  const reaction = block[3] - hitAt;
  assert.ok(reaction <= 300, `the block went down ${reaction} ms after the hit`);
  assert.ok(reply.result.held.events.some((item) => item.kind === "watch" && item.rule === 1));
  assert.equal(reply.result.held.active, true, "wake only returns the call; the controls keep running");
  assert.ok(await until(() => driver.input.some(([kind, key]) => kind === "up" && key === "s"), 800), "the back-off step ran");
  assert.deepEqual(buttonsDown(driver.input), [], "the block came up after its 0.2 s");
  assert.deepEqual(keysDown(driver.input), ["w"], "w stayed down through the reflex");
  control.stop();
});

test("a target lock turns the view to keep a moving target at the window's centre, without the model", async () => {
  // The stand-in camera: each mouse step turns the view 0.5 pixels; the target also drifts.
  const started = Date.now();
  const GAIN = 0.5;
  const targetAt = (driver) => ({
    x: 230 + (Date.now() - started) / 40 - driver.heading.x * GAIN,
    y: 100 - driver.heading.y * GAIN,
  });
  const scene = (rect, driver) => {
    const { x: tx, y: ty } = targetAt(driver);
    const pan = driver.heading.x * GAIN;
    return picture(rect.width, rect.height, (x, y) => (Math.abs(x - tx) < 9 && Math.abs(y - ty) < 9
      ? [230, 30, 30] : texture(x + pan, y + driver.heading.y * GAIN)));
  };
  const driver = heldDriver({ scene });
  const { control, held } = setup(driver);
  // Rem boxes the target in the full view (here 1:1 with the screen) and asks for a lock.
  const reply = await held({ track: { x: 221, y: 91, width: 18, height: 18 }, seconds: 3, returnAfter: 2 });
  assert.equal(reply.result.held.active, true, JSON.stringify(reply.result));
  const { x, y } = targetAt(driver);
  assert.ok(Math.abs(x - 160) <= 16 && Math.abs(y - 100) <= 16, `the target is near the centre: ${Math.round(x)}, ${Math.round(y)}`);
  assert.equal(reply.result.held.tracking.lost, false);
  assert.ok(Math.abs(reply.result.held.pixelsPerStep + GAIN) < 0.2, `learned the camera's ${-GAIN} pixels per step: ${reply.result.held.pixelsPerStep}`);
  control.stop();
});

test("a pulse presses a button on a rhythm while keys stay held, and each press counts toward the action limit", async () => {
  const driver = heldDriver();
  const { control, held } = setup(driver);
  await held({ hold: ["w"], pulse: [{ button: "left", every: 0.1, holdSeconds: 0.03 }], seconds: 3, returnAfter: 0.55 });
  const presses = driver.input.filter(([kind, button, down]) => kind === "button" && button === 1 && down);
  assert.ok(presses.length >= 4 && presses.length <= 7, `about five presses in half a second (${presses.length})`);
  assert.ok(control.status().steps >= presses.length + 1, "each press counted");
  control.stop();
  assert.ok(await until(() => !buttonsDown(driver.input).length && !keysDown(driver.input).length, 100));
});

// ---- The runner on its own -------------------------------------------------------------

test("the runner keeps a steady 60 Hz beat and lets go when the lease runs out", async () => {
  const sent = [];
  let live = true;
  const runner = createHeldRunner({ io: {
    live: () => live,
    async press(key, down) { sent.push([down ? "down" : "up", key, performance.now()]); return true; },
    async button() { return true; },
    async moveBy(dx) { sent.push(["move", dx, performance.now()]); return true; },
    async confirmOwn() { return true; },
    async capture() { return null; },
    async check() { return ""; },
    step: () => true,
    window: { width: 100, height: 100 },
    aim: { x: 50, y: 50 },
  } });
  runner.update({ hold: ["w"], turn: { dx: 1000, dy: 0 }, seconds: 0.5 }, { first: true });
  const { reason } = await runner.ended;
  assert.equal(reason, "lease_ended");
  const times = sent.filter(([kind]) => kind === "move").map(([, , at]) => at);
  const gaps = times.slice(1).map((at, index) => at - times[index]).sort((a, b) => a - b);
  const p90 = gaps[Math.floor(gaps.length * 0.9)];
  assert.ok(p90 < 30, `ticks every ~16 ms (p90 gap ${p90.toFixed(1)} ms)`);
  const total = sent.filter(([kind]) => kind === "move").reduce((all, [, dx]) => all + dx, 0);
  assert.ok(total >= 420 && total <= 520, `about 500 steps in 0.5 s (${total})`);
  assert.deepEqual(sent.at(-1).slice(0, 2), ["up", "w"]);
  const stats = runner.stats();
  assert.ok(stats.ticks >= 25);
  live = false;
});

test("live voice: held controls keep moving through a soft hold, and a strong word stops them at once", async () => {
  const driver = heldDriver();
  const { control, held } = setup(driver);
  control.liveVoice("start", "voice", OWNER);
  control.liveVoice("update-queue", "voice", OWNER, 0, { items: [{ id: null, text: "Walk to the bridge" }], heard: "walk to the bridge" });
  await control.handle({ agent: OWNER, action: "next" });
  await held({ hold: ["w"], turn: { dx: 300 }, seconds: 3, returnAfter: 0 });
  assert.deepEqual(keysDown(driver.input), ["w"]);
  // "No, …": a soft hold. The character keeps walking and turning.
  control.liveVoice("hold", "voice", OWNER, 0, { sequence: 5, soft: true });
  const turnedBefore = sum(driver.input, 1);
  await sleep(120);
  assert.deepEqual(keysDown(driver.input), ["w"], "keys stay down through a soft hold");
  assert.ok(sum(driver.input, 1) > turnedBefore, "the turn keeps going");
  // Rem may keep its held controls going during it, but a new ordinary batch waits.
  const renewed = await held({ hold: ["w"], turn: { dx: 300 }, seconds: 3, returnAfter: 0 });
  assert.equal(renewed.result.done, 1, JSON.stringify(renewed.result));
  let typed = false;
  const batch = control.handle({ agent: OWNER, action: "act", label: "Rem", screenshot: false,
    actions: [{ type: "key", keys: "e", intent: "Open the door" }] }).then(reply => { typed = true; return reply; });
  await sleep(60);
  assert.equal(typed, false, "no new batch during a soft hold");
  assert.deepEqual(keysDown(driver.input), ["w"]);
  // "…wait": the hold turns hard and everything comes up within a tick or two.
  const at = Date.now();
  control.liveVoice("hold", "voice", OWNER, 0, 6);
  assert.ok(await until(() => !keysDown(driver.input).length, 200), "a strong word let go");
  assert.ok(Date.now() - at < 120, `within a tick or two (${Date.now() - at} ms)`);
  const count = moves(driver.input).length;
  await sleep(60);
  assert.equal(moves(driver.input).length, count, "no movement after the strong word");
  control.liveVoice("release", "voice", OWNER, 0, 6);
  await assert.rejects(batch, /Observe the screen again/);
  control.stop();
});
