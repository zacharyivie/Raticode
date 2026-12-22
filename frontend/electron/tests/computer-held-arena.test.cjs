// Read before test-tmp.cjs, which clears inherited RATICODE_ settings.
const EVIDENCE = process.env.RATICODE_ARENA_EVIDENCE || "";
require("./test-tmp.cjs");
// RT Computer Use's held controls end to end on a real X server: the X11 driver, the
// controller and the arena (computer-arena.cjs), a first-person world in its own process
// that reads raw XInput like a game. No model takes part: each scenario sends the
// held_controls Rem would send and measures, from the arena's own log, what a player of
// that world would notice: walking and turning at once, keys that stay down across
// updates, the lease letting go, stopping at a wall, keeping a moving target centred,
// blocking when the health bar drops, holding on through the user's own click, and letting go on
// Pause and Stop.
//
// RATICODE_ARENA_EVIDENCE=<folder> also writes the measurements (arena-metrics.json) and
// PNG pictures of the arena's window there.
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const zlib = require("node:zlib");
const { findExecutable, startXvfb } = require("./background-display.cjs");
const { skipWithoutUnixSockets } = require("./fake-desktop-bus.cjs");
const { X11Client } = require("../x11-client.cjs");
const { createX11Driver } = require("../computer-x11.cjs");
const { createComputerControl } = require("../computer-control.cjs");
const { startArena } = require("./computer-arena.cjs");

const XVFB = process.platform === "linux" ? findExecutable("Xvfb") : "";
const OWNER = "a".repeat(32);
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function freeDisplay() {
  for (let tries = 0; tries < 50; tries += 1) {
    const number = 200 + Math.floor(Math.random() * 400);
    if (!fs.existsSync(`/tmp/.X11-unix/X${number}`) && !fs.existsSync(`/tmp/.X${number}-lock`)) return `:${number}`;
  }
  throw new Error("No free X display number between 200 and 599.");
}

// A PNG of a BGRA image, for the evidence folder.
function png({ width, height, data }) {
  const crcTable = Array.from({ length: 256 }, (_, n) => {
    let c = n;
    for (let k = 0; k < 8; k += 1) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
    return c >>> 0;
  });
  const crc = (buffer) => {
    let c = 0xffffffff;
    for (const byte of buffer) c = crcTable[(c ^ byte) & 0xff] ^ (c >>> 8);
    return (c ^ 0xffffffff) >>> 0;
  };
  const chunk = (type, body) => {
    const head = Buffer.alloc(8);
    head.writeUInt32BE(body.length, 0);
    head.write(type, 4, "latin1");
    const tail = Buffer.alloc(4);
    tail.writeUInt32BE(crc(Buffer.concat([head.subarray(4), body])), 0);
    return Buffer.concat([head, body, tail]);
  };
  const rows = Buffer.alloc((width * 3 + 1) * height);
  for (let y = 0; y < height; y += 1) {
    for (let x = 0; x < width; x += 1) {
      const from = (y * width + x) * 4;
      const to = y * (width * 3 + 1) + 1 + x * 3;
      rows[to] = data[from + 2];
      rows[to + 1] = data[from + 1];
      rows[to + 2] = data[from];
    }
  }
  const header = Buffer.alloc(13);
  header.writeUInt32BE(width, 0);
  header.writeUInt32BE(height, 4);
  header[8] = 8;
  header[9] = 2;
  return Buffer.concat([Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]), chunk("IHDR", header),
    chunk("IDAT", zlib.deflateSync(rows)), chunk("IEND", Buffer.alloc(0))]);
}

// The user's own mouse: Xvfb's pointer device, clicked through XInput 1 device events.
async function userMouse(client) {
  const xi = await client.extension("XInputExtension");
  await client.xiQueryVersion(xi);
  const devices = await client.xiDevices(xi);
  const text = Buffer.from("XInputExtension");
  const query = Buffer.alloc(4 + text.length + ((4 - (text.length % 4)) % 4));
  query.writeUInt16LE(text.length, 0);
  text.copy(query, 4);
  const firstEvent = (await client.request(98, 0, query))[10];
  const xtest = await client.extension("XTEST");
  const mouse = devices.find(({ use, name }) => use === 3 && !/XTEST/.test(name));
  await client.request(xi, 3, Buffer.from([mouse.id, 0, 0, 0]));
  const send = (type, detail) => {
    const body = Buffer.alloc(32);
    body[0] = type;
    body[1] = detail;
    body.writeUInt32LE(client.root, 8);
    body[31] = mouse.id;
    client.send(xtest, 2, body);
  };
  return {
    async click() {
      send(firstEvent + 3, 1);
      send(firstEvent + 4, 1);
      await client.sync();
    },
  };
}

const percentile = (values, share) => {
  const sorted = [...values].sort((a, b) => a - b);
  return sorted.length ? sorted[Math.min(sorted.length - 1, Math.floor(share * sorted.length))] : null;
};
const round = (value) => (value === null ? null : Math.round(value * 10) / 10);
const degrees = (radians) => (radians * 180) / Math.PI;

test("on a real X server, held controls walk and turn at once, stop at walls, keep a target centred, block when hit, keep going through the user's click and let go on Pause, Stop and the lease", {
  skip: process.platform !== "linux" ? "X11 input runs on Linux" : XVFB ? false : "Xvfb is not installed",
  timeout: 120000,
}, async (t) => {
  if (await skipWithoutUnixSockets(t)) return;
  const display = freeDisplay();
  const { xvfb, ready } = startXvfb(display, { screen: "640x480x24", args: ["-extension", "GLX"] });
  await ready;
  const arena = startArena(display);
  const viewer = new X11Client({ display });
  const driver = createX11Driver({ display });
  let control = null;
  t.after(() => {
    control?.stop();
    arena.close();
    driver.close();
    viewer.close();
    xvfb.kill();
  });
  await arena.ready;
  await viewer.connect();
  const mouse = await userMouse(viewer);
  const metrics = {};
  const shots = [];
  async function shot(name) {
    const { window } = await arena.call("state");
    const image = await viewer.image(viewer.root, window.x, window.y, window.width, window.height);
    shots.push({ name, image: { width: window.width, height: window.height, data: image.data } });
  }

  function newControl() {
    control?.stop();
    control = createComputerControl({
      driver,
      encode: async () => ({ data: "eA==", mimeType: "image/jpeg" }),
      programNames: () => [],
      permissions: () => ({ auto: true, seen: true }),
    });
    return control;
  }
  const held = (action) => control.handle({
    action: "act", agent: OWNER, label: "Rem", screenshot: false, actions: [{ type: "held_controls", ...action }],
  });
  // The arena's window, in screen pixels (Xvfb's 640×480 is also the full view).
  const { window } = await arena.call("state");
  await driver.move(window.x + window.width / 2, window.y + window.height / 2);
  const toView = (box) => ({ x: Math.round(window.x + box.x), y: Math.round(window.y + box.y), width: Math.round(box.width), height: Math.round(box.height) });
  // The arena's clock is its own: compare its log entries with each other only.
  const keyLog = (log, key) => log.filter((entry) => entry.key === key);

  // 1. Walk forward while turning, change direction without letting go, then stop sending.
  newControl();
  await arena.call("reset", { x: 2.5, y: 9.5, heading: -90 });
  await sleep(100);
  const first = await held({ hold: ["w"], turn: { dx: 350 }, seconds: 1.2, returnAfter: 0.5, intent: "Walk and bear right" });
  assert.equal(first.result.held.active, true, JSON.stringify(first.result));
  const update = await held({ turn: { dx: -350 }, seconds: 1.2, returnAfter: 0.5, intent: "Bear left" });
  assert.equal(update.result.held.active, true, JSON.stringify(update.result));
  await shot("walking-and-turning");
  const lastUpdate = (await arena.call("state")).now - 500;
  await sleep(1500);
  let state = await arena.call("state");
  const w = keyLog(state.log, "w");
  assert.deepEqual(w.map((entry) => entry.kind), ["down", "up"], "w went down once and up once: the update never let go");
  const leaseRelease = w[1].at - lastUpdate;
  assert.ok(leaseRelease <= 1200 + 250, `the lease let go ${Math.round(leaseRelease)} ms after the last update (lease 1200 ms)`);
  const share = state.stats.turningWhileWalkingMs / state.stats.walkingMs;
  assert.ok(share >= 0.7, `turning during ${Math.round(share * 100)}% of the walk`);
  assert.equal(state.keys.length, 0);
  metrics.walkWhileTurning = {
    walkingMs: Math.round(state.stats.walkingMs),
    turningShare: round(share * 100),
    keyReleasesDuringUpdates: 0,
    leaseReleaseAfterLastUpdateMs: round(leaseRelease),
    leaseMs: 1200,
    tickLateP90Ms: update.result.held.timing.tickLateP90Ms,
    captureP50Ms: update.result.held.timing.captureP50Ms,
  };

  // 2. Walk at a wall two cells away with stopOn stuck: the keys come up soon after contact.
  await arena.call("reset", { x: 2.5, y: 2.6, heading: -90 });
  await sleep(150);
  const stuck = await held({ hold: ["w"], seconds: 3, returnAfter: 3, stopOn: ["stuck"], intent: "Walk forward" });
  state = await arena.call("state");
  assert.equal(stuck.result.held.ended, "stuck", JSON.stringify(stuck.result));
  assert.match(stuck.result.stopped, /stopped moving/);
  const contact = state.stats.contacts[0]?.at;
  const up = keyLog(state.log, "w").find((entry) => entry.kind === "up")?.at;
  assert.ok(contact !== undefined && up !== undefined, JSON.stringify(state.stats));
  const stuckMs = up - contact;
  assert.ok(stuckMs <= 1500, `keys up ${Math.round(stuckMs)} ms after the wall`);
  await shot("stopped-at-wall");
  metrics.wall = { contactToKeysUpMs: round(stuckMs), blindHoldCapBeforeMs: 5000, leaseMs: 3000 };

  // 3. A target that drifts sideways: Rem boxes it once, the lock keeps it centred.
  await arena.call("reset", { x: 6, y: 9.5, heading: -90 });
  await arena.call("target", { x: 7.5, y: 5.5, speed: 0.5, direction: 180 });
  await sleep(150);
  await control.handle({ action: "observe", agent: OWNER, label: "Rem", screenshot: true });
  state = await arena.call("state");
  const startBearing = degrees(state.bearing);
  const box = toView(state.targetBox);
  await shot("target-before-lock");
  const lock = held({ track: box, seconds: 3, returnAfter: 2.6, intent: "Keep the red target centred" });
  const errors = [];
  const begun = Date.now();
  while (Date.now() - begun < 2500) {
    await sleep(100);
    const sample = await arena.call("state");
    if (Date.now() - begun > 1200) errors.push(Math.abs(degrees(sample.bearing)));
  }
  const locked = await lock;
  assert.equal(locked.result.held.tracking?.lost, false, JSON.stringify(locked.result));
  await shot("target-locked");
  const meanError = errors.reduce((a, b) => a + b, 0) / errors.length;
  assert.ok(Math.abs(startBearing) > 15, `the target started off centre (${round(startBearing)}°)`);
  assert.ok(meanError < 4, `the target stayed within ${round(meanError)}° of the centre on average: ${JSON.stringify(locked.result.held)}`);
  await held({ release: true });
  metrics.targetLock = {
    startOffDegrees: round(Math.abs(startBearing)),
    meanErrorDegrees: round(meanError),
    maxErrorDegrees: round(Math.max(...errors)),
    pixelsPerStepLearned: locked.result.held.pixelsPerStep,
    tickLateP90Ms: locked.result.held.timing.tickLateP90Ms,
    analysisP90Ms: locked.result.held.timing.analysisP90Ms,
    targetSpeedCellsPerSecond: 0.5,
  };

  // 4. Block when the health bar drops: a watch rule on the bar, five hits.
  await arena.call("reset", { x: 6, y: 9.5, heading: -90 });
  await sleep(100);
  state = await arena.call("state");
  const bar = toView(state.bar);
  await held({
    hold: [], seconds: 3, returnAfter: 0.3,
    watch: [{ region: bar, when: "shrinks", by: 0.1, then: "continue", intent: "Block when hit",
      do: [{ type: "button", button: "right", seconds: 0.25 }] }],
  });
  const hits = [];
  const renewals = [];
  for (let index = 0; index < 5; index += 1) {
    hits.push((await arena.call("hit", { amount: 0.15 })).at);
    await sleep(700);
    // Keep the lease alive, as Rem's next decision would.
    renewals.push((await held({ seconds: 3, returnAfter: 0 })).result);
  }
  await shot("after-hits");
  state = await arena.call("state");
  const blocks = state.log.filter((entry) => entry.kind === "press" && entry.button === 3).map((entry) => entry.at);
  const reactions = hits.map((hit) => blocks.find((at) => at >= hit) - hit);
  assert.equal(reactions.filter(Number.isFinite).length, 5, `a block after every hit: ${JSON.stringify({ hits, blocks, renewals })}`);
  assert.ok(percentile(reactions, 0.9) <= 400, `blocks ${reactions.map(Math.round).join(", ")} ms after the hits`);
  await held({ release: true });
  state = await arena.call("state");
  assert.equal(state.buttons.length, 0);
  metrics.blockOnHit = { hits: 5, reactionP50Ms: round(percentile(reactions, 0.5)), reactionP90Ms: round(percentile(reactions, 0.9)), modelDecisionP50Ms: 1970 };

  // 5. The user's own mouse during held controls doesn't pause Rem; Pause does and lets go.
  await arena.call("reset", { x: 2.5, y: 9.5, heading: -90 });
  await held({ hold: ["w"], turn: { dx: 200 }, seconds: 3, returnAfter: 0.2 });
  await mouse.click();
  await sleep(150);
  state = await arena.call("state");
  assert.equal(control.status().paused, false, "the user's click doesn't pause Rem");
  assert.deepEqual(state.keys, ["w"], "w stays down through the user's click");
  const pausedAt = state.now;
  assert.equal(control.pause(), true);
  await sleep(150);
  state = await arena.call("state");
  assert.equal(control.status().paused, true);
  assert.deepEqual(state.keys, [], "w came up at the Pause");
  const pauseUp = keyLog(state.log, "w").find((entry) => entry.kind === "up")?.at;
  const pauseMs = pauseUp - pausedAt;
  assert.ok(pauseMs <= 100, `w up ${round(pauseMs)} ms after Pause`);
  metrics.pause = { pauseToKeysUpMs: round(pauseMs) };

  // 6. Stop.
  newControl();
  await arena.call("reset", { x: 2.5, y: 9.5, heading: -90 });
  await held({ hold: ["w", "shift"], seconds: 3, returnAfter: 0.2 });
  const before = (await arena.call("state")).now;
  control.stop();
  await sleep(100);
  state = await arena.call("state");
  assert.deepEqual(state.keys, []);
  const stopUp = Math.max(...state.log.filter((entry) => entry.kind === "up").map((entry) => entry.at));
  metrics.stop = { stopToKeysUpMs: round(stopUp - before) };
  assert.ok(stopUp - before <= 100, `keys up ${round(stopUp - before)} ms after Stop`);
  assert.equal(await viewer.allKeysUp(), true);
  assert.equal((await viewer.pointer()).buttons, 0);

  if (EVIDENCE) {
    fs.mkdirSync(EVIDENCE, { recursive: true });
    fs.writeFileSync(path.join(EVIDENCE, "arena-metrics.json"), `${JSON.stringify(metrics, null, 2)}\n`);
    for (const { name, image } of shots) fs.writeFileSync(path.join(EVIDENCE, `arena-${name}.png`), png(image));
  }
  t.diagnostic(JSON.stringify(metrics));
});
