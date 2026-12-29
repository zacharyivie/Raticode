// Run inside a fresh network namespace (see README.md). Only Xvfb and the
// benchmark share its loopback interface. Never use the desktop's DISPLAY.
if (process.versions.electron) require("../frontend/electron/tests/background-display.cjs").runInBackgroundDisplay();
const assert = require("node:assert/strict");
const { execFileSync, spawn, spawnSync } = require("node:child_process");
const { once } = require("node:events");
const { createRequire } = require("node:module");
const fs = require("node:fs");
const path = require("node:path");
const net = require("node:net");
const os = require("node:os");
const { compileFunction } = require("node:vm");
const { X11Client } = require("../frontend/electron/x11-client.cjs");
const { createComputerControl } = require("../frontend/electron/computer-control.cjs");
const { createX11Driver } = require("../frontend/electron/computer-x11.cjs");

const REACTION = process.argv.includes("--reaction");
const WITH_WAIT = process.argv.includes("--wait");
const TITLE_WAIT = process.argv.includes("--title-wait");
const CHECK_OVERLAY = process.argv.includes("--check-overlay");
const OVERLAY = CHECK_OVERLAY || process.argv.includes("--overlay");
const CAPTURE_4K = process.argv.includes("--capture-4k");
const CAPTURE = CAPTURE_4K || process.argv.includes("--capture");
assert.ok([OVERLAY, WITH_WAIT, TITLE_WAIT, CAPTURE, REACTION].filter(Boolean).length <= 1, "Choose one comparison at a time.");
const SCREEN = CAPTURE_4K ? "3840x2160x24" : CAPTURE ? "1920x1080x24" : "640x480x24";
const [BASE, FILE] = REACTION ? ["8191f46e3e7c3017eebc2e66f06069b9f464a8b5", "computer-control.cjs"]
  : OVERLAY ? ["6285d92183e180a751ebfa994497223b37507a3b", "computer-control.cjs"]
  : CAPTURE_4K ? ["5de54ac25cd46843c3afa76e83e1bc385115de2e", "x11-client.cjs"]
  : CAPTURE ? ["d0927ae098dc4ae912680f2de2863025111c3051", "x11-client.cjs"]
  : TITLE_WAIT ? ["4e1d4f704a3bd887feb7d57a6e757bff98d24ffb", "computer-control.cjs"]
  : WITH_WAIT ? ["a58ee9978b8ee26e7fa6fc726f533e11eb1da877", "computer-control.cjs"]
  : ["3b11b117d96b53036a2c48bb058288129dc2af5c", "computer-x11.cjs"];
const DISPLAY = "/nonexistent/benchmark/X0"; // Never fall back to a real display on reconnect.
const WARMUPS = TITLE_WAIT ? 1 : 5;
const RUNS = TITLE_WAIT ? 6 : 40;

// Change only the module under measurement.
function baseline() {
  const file = "frontend/electron/" + FILE;
  const source = execFileSync("git", ["show", BASE + ":" + file], { encoding: "utf8" });
  const before = { exports: {} };
  compileFunction(source, ["module", "require"])(before, createRequire(require.resolve("../" + file)));
  return before.exports;
}

async function fixture(client) {
  const words = X11Client.words;
  async function property(id, name, type, format, value) {
    const header = words(id, await client.atom(name), await client.atom(type), format, value.length * 8 / format);
    client.send(18, 0, Buffer.concat([header, value])); // ChangeProperty, Replace
  }
  const ids = Array.from({ length: TITLE_WAIT ? 64 : 12 }, (_, index) => client.ridBase + index + 1);
  for (const [index, id] of ids.entries()) {
    const x = index % 4 * 160;
    const y = Math.floor(index / 4) % 3 * 160;
    // CreateWindow with the root's depth and visual, and a white background.
    client.send(1, 0, words(id, client.root, x | (y << 16), 160 | (160 << 16), 0, 0, 2, 0xffffff));
    const app = index === 11 ? "Konsole" : "Notes";
    await property(id, "WM_CLASS", "STRING", 8, Buffer.from(`fixture\0${app}\0`));
    await property(id, "_NET_WM_NAME", "UTF8_STRING", 8, Buffer.from(`Document ${index}`));
    await property(id, "_NET_WM_PID", "CARDINAL", 32, words(process.pid));
    client.mapWindow(id);
  }
  client.setInputFocus(ids[0]);
  await property(client.root, "_NET_CLIENT_LIST_STACKING", "WINDOW", 32, words(...ids));
  await property(client.root, "_NET_ACTIVE_WINDOW", "WINDOW", 32, words(ids[0]));
  await client.sync();
  return { ids, property };
}

// Measure the same input on a private display. Only the controller differs.
// Verify events at the receiving window, independently of the action counts.
async function compareReactions(client, ids, property, variants) {
  const { setTimeout: delay } = require("node:timers/promises");
  const first = client.minKeycode;
  const keys = await client.keyboardMapping(first, client.maxKeycode - first + 1);
  const events = [];
  for (const id of ids) client.selectInput(id, 1 | 4); // KeyPress and ButtonPress
  client.on("event", ({ type, data }) => {
    if (type === 4 || type === 2) events.push({
      at: performance.now(), window: data.readUInt32LE(12), ctrl: Boolean(data.readUInt16LE(28) & 4),
      value: type === 4 ? [data.readInt16LE(20), data.readInt16LE(22)] : keys.keysyms[(data[1] - first) * keys.perKeycode],
    });
  });
  const focus = async (id) => {
    client.setInputFocus(id);
    await property(client.root, "_NET_ACTIVE_WINDOW", "WINDOW", 32, X11Client.words(id));
    await client.sync();
  };
  const title = (text) => property(ids[0], "_NET_WM_NAME", "UTF8_STRING", 8, Buffer.from(text));
  const runs = 30;
  for (const variant of variants) variant.times = { firstClick: [], edit: [], type64: [], title: [], focus: [], stop: [] };
  variants[0].times.unguardedEdit = [];
  for (let i = -2; i < runs; i++) {
    for (const variant of i % 2 ? variants.toReversed() : variants) {
      const { control, times, driver } = variant;
      const guarded = variant === variants[1];
      const record = (key, ms) => { if (i >= 0) times[key].push(+ms.toFixed(3)); };
      await focus(ids[0]);
      await title("Draft");
      await client.sync();
      const x = 20 + (i + 2) * 47 % 120;
      const y = 20 + (i + 2) * 19 % 120;
      const edit = [{ type: "click", x, y }, { type: "key", keys: "ctrl+a" }, { type: "type", text: "notes" }];
      for (const mode of guarded ? ["edit"] : ["edit", "unguardedEdit"]) {
        const separate = !guarded && mode === "edit";
        events.length = 0;
        const start = performance.now();
        for (const actions of separate ? edit.map((action) => [action]) : [edit]) {
          const { result, image } = await control.handle({ action: "act", actions, sameWindow: guarded });
          assert.equal(result.done, actions.length, result.stopped);
          assert.equal(image.data.at(-4), 0x2a);
        }
        record(mode, performance.now() - start);
        await client.sync();
        assert.deepEqual(events.map((e) => e.value), [[x, y], 0xffe3, ...Array.from("anotes", (c) => c.charCodeAt(0))]);
        assert.deepEqual(events.filter((e) => e.ctrl).map((e) => e.value), [97]);
        assert.ok(events.every((e) => e.window === ids[0]));
        if (mode === "edit") record("firstClick", events[0].at - start);
        control.stop();
      }
      const type = (text) => control.handle({
        action: "act", sameWindow: guarded, screenshot: false, actions: [{ type: "type", text }],
      });
      events.length = 0;
      const started = performance.now();
      const typed = await type("n".repeat(64));
      record("type64", performance.now() - started);
      assert.equal(typed.result.done, 1, typed.result.stopped);
      await client.sync();
      assert.equal(events.length, 64);
      assert.ok(events.every((e) => e.window === ids[0] && e.value === 0x6e));
      control.stop();
      if (guarded) {
        // Switch to the restricted fixture after the first character was
        // acknowledged, before the driver can start the second character.
        events.length = 0;
        const activeWindowId = driver.activeWindowId;
        let checks = 0;
        driver.activeWindowId = async () => {
          if (++checks === 2) await focus(ids[11]);
          return activeWindowId();
        };
        try {
          const { result } = await type("notes");
          assert.equal(result.done, 0);
          assert.equal(result.targetChanged, true);
          assert.match(result.stopped, /1 of 5/);
          await client.sync();
          assert.deepEqual(events.map((e) => [e.window, e.value]), [[ids[0], 0x6e]]);
        } finally {
          driver.activeWindowId = activeWindowId;
          control.stop();
          await focus(ids[0]);
        }
      }
      for (const key of ["title", "focus", "stop"]) {
        const wait = key === "focus" ? { until: "focus_changed" } : { until: "title_contains", title: "Saved" };
        if (key === "stop") await title("Draft");
        const pending = control.handle({ action: "act", screenshot: false, actions: [{ type: "wait", seconds: 1, ...wait }] });
        await delay(key === "stop" ? 10 : 25 + ((i + 2) * 13 % 60));
        const changed = performance.now();
        if (key === "title") await title("Saved");
        else if (key === "focus") await focus(ids[1]);
        else control.stop();
        const { result } = await pending;
        record(key, performance.now() - changed);
        if (key === "stop") {
          assert.equal(result.done, 0);
          assert.match(result.stopped, /stopped/);
        } else {
          assert.equal(result[key === "title" ? "titleMatched" : "focusChanged"], true);
          assert.equal(result.windows.find((w) => w.focused).title, key === "title" ? "Saved" : "Document 1");
        }
      }
      if (guarded) {
        // A second Notes window takes focus synchronously with the first click.
        await focus(ids[0]);
        events.length = 0;
        const button = driver.button;
        driver.button = async (...args) => {
          const ok = await button(...args);
          if (!args[1]) await focus(ids[1]);
          return ok;
        };
        try {
          const { result } = await control.handle({ action: "act", sameWindow: true, screenshot: false, actions: edit });
          assert.equal(result.done, 1);
          assert.equal(result.targetChanged, true);
          await client.sync();
          assert.deepEqual(events.map((e) => e.value), [[x, y]]);
        } finally {
          driver.button = button;
          control.stop();
        }
      }
    }
  }
  const [before, after] = variants.map(({ times }) => Object.fromEntries(Object.entries(times).map(([key, ms]) => [
    key, { p50: +median(ms).toFixed(3), p95: ms.toSorted((a, b) => a - b)[Math.ceil(0.95 * runs) - 1] },
  ])));
  console.log(JSON.stringify({ base: BASE, node: process.version, runs, windows: ids.length, unit: "ms", before, after }, null, 2));
}

async function sample({ driver, control, overlay, scanMs, actionMs }, ids, x, warmup) {
  const start = performance.now();
  const windows = await driver.windows();
  const scan = performance.now() - start;
  assert.deepEqual(windows.map((window) => window.id), ids);
  assert.equal(windows[0].focused, true);
  assert.ok(windows.every((window, i) => window.pid === process.pid && window.title === `Document ${i}`));

  const y = OVERLAY ? 240 : 20;
  const actions = [{ type: "move", x, y }];
  if (WITH_WAIT) actions.push({ type: "wait", seconds: 0.5 });
  const markVersion = overlay?.markVersion;
  const actionStart = performance.now();
  const { result, image } = await control.handle({ agent: "benchmark", action: "act", actions });
  const action = performance.now() - actionStart;
  if (!OVERLAY) control.stop(); // The overlay comparison keeps the same bar open.
  assert.equal(result.done, actions.length, result.stopped);
  assert.deepEqual(result.pointer, { x, y });
  if (overlay) {
    assert.equal(overlay.markVersion, markVersion + 1);
    assertClear(image, x, y);
  }
  assert.equal(result.windows.length, ids.length);
  assert.equal(result.windows[0].title, "(hidden)");
  assert.equal(image.data.at(-4), 0x2a);
  assert.equal(image.data[0], 0xff);
  if (!warmup) {
    scanMs.push(Number(scan.toFixed(3)));
    actionMs.push(Number(action.toFixed(3)));
  }
}

function median(values) {
  const sorted = values.toSorted((a, b) => a - b);
  const mid = Math.floor(sorted.length / 2);
  return (sorted[mid] + sorted[sorted.length - 1 - mid]) / 2;
}

async function compareTitleWaits(variants, ids) {
  const actions = [{ type: "wait", until: "title_contains", title: "Saved", seconds: 1 }];
  for (const variant of variants) {
    const { driver, connection } = variant;
    variant.samples = [];
    variant.pending = [];
    for (const [object, method, count] of [
      [driver, "windows", "fullScans"], [connection, "text", "titleReads"], [driver, "capture", "captures"],
    ]) {
      const read = object[method].bind(object);
      object[method] = (...args) => {
        variant.counts[count]++;
        const result = read(...args);
        if (method === "windows") variant.pending.push(result);
        return result;
      };
    }
  }
  for (let i = 0; i < WARMUPS + RUNS; i++) {
    for (const variant of i % 2 ? variants.toReversed() : variants) {
      variant.counts = { fullScans: 0, titleReads: 0, captures: 0 };
      const start = performance.now();
      const { result } = await variant.control.handle({ action: "act", actions, screenshot: false });
      const elapsedMs = Number((performance.now() - start).toFixed(3));
      variant.control.stop();
      // Include all reads started by the deadline scan, even if the reply won the race.
      await Promise.all(variant.pending.splice(0));
      assert.equal(result.titleMatched, false);
      assert.equal(result.windows?.length, ids.length, result.observationError);
      assert.equal(result.windows.find((window) => window.focused).title, "Document 0");
      assert.equal(variant.counts.captures, 0);
      if (i >= WARMUPS) variant.samples.push({ elapsedMs, ...variant.counts });
    }
  }
  const [before, after] = variants.map(({ samples }) => ({
    medianElapsedMs: Number(median(samples.map((s) => s.elapsedMs)).toFixed(3)),
    medianFullScans: median(samples.map((s) => s.fullScans)),
    medianTitleReads: median(samples.map((s) => s.titleReads)), samples,
  }));
  console.log(JSON.stringify({
    base: BASE, node: process.version, display: `Xvfb ${SCREEN}, private TCP loopback`,
    action: "One-second title_contains timeout, including initial scan and text reply",
    windows: ids.length, warmups: WARMUPS, runs: RUNS, before, after,
  }, null, 2));
}

// Count full-frame copies on a separate capture so the probes don't affect timing.
async function captureCopies(driver, pixels) {
  const { concat, from } = Buffer;
  let assemblyBytes = 0;
  let pixelCopyBytes = 0;
  Buffer.concat = (...args) => {
    const result = concat(...args);
    if (result.length >= pixels.length) assemblyBytes += result.length;
    return result;
  };
  Buffer.from = (source, ...args) => {
    const result = from(source, ...args);
    if (Buffer.isBuffer(source) && result.length >= pixels.length) pixelCopyBytes += result.length;
    return result;
  };
  try {
    const image = await driver.capture();
    assert.ok(image.data.equals(pixels));
    return { assemblyBytes, pixelCopyBytes };
  } finally {
    Buffer.concat = concat;
    Buffer.from = from;
  }
}

async function compareCaptures(variants) {
  const [width, height] = SCREEN.split("x").map(Number);
  let pixels;
  for (const variant of variants) {
    variant.connection.socket.on("data", (chunk) => variant.chunks.push(chunk.length));
  }
  for (let i = 0; i < WARMUPS + RUNS; i += 1) {
    for (const { driver, chunks, chunkCountsByBytes, captureMs } of i % 2 ? variants.toReversed() : variants) {
      chunks.length = 0;
      const start = performance.now();
      const image = await driver.capture();
      const elapsed = performance.now() - start;
      assert.deepEqual([image.width, image.height, image.data.length], [width, height, width * height * 4]);
      assert.equal(chunks.reduce((sum, size) => sum + size, 0), image.data.length + 32);
      pixels ??= image.data;
      assert.ok(image.data.equals(pixels));
      if (i < WARMUPS) continue;
      captureMs.push(Number(elapsed.toFixed(3)));
      for (const size of chunks) chunkCountsByBytes[size] = (chunkCountsByBytes[size] ?? 0) + 1;
    }
  }
  const [before, after] = variants.map(({ captureMs, chunkCountsByBytes }) => ({
    medianCaptureMs: median(captureMs), captureMs, chunkCountsByBytes,
  }));
  if (CAPTURE_4K) {
    before.copies = await captureCopies(variants[0].driver, pixels);
    after.copies = await captureCopies(variants[1].driver, pixels);
  }
  console.log(JSON.stringify({
    base: BASE, node: process.version, display: `Xvfb ${SCREEN}, private TCP loopback`,
    platform: `${os.type()} ${os.release()} ${os.arch()}`, cpu: os.cpus()[0].model,
    action: "RT Computer Use driver.capture() through BGRA pixel delivery, excluding encoding",
    warmups: WARMUPS, runs: RUNS, before, after,
  }, null, 2));
}

// The fixture is white behind the entire mark, including the label area.
function assertClear(image, x, y) {
  for (let row = y - 36; row < y + 36; row += 1) {
    for (let col = x - 36; col < x + 284; col += 1) {
      const i = (row * image.width + col) * 4;
      assert.equal(image.data.readUInt32LE(i) & 0xffffff, 0xffffff, `mark at ${col}, ${row}`);
    }
  }
}

// Xvfb is already running in this private network namespace. Electron and
// the driver both use its loopback display, with no desktop bus or profile.
function launchOverlay() {
  const { backgroundLaunch, NO_SESSION_BUS } = require("../frontend/electron/tests/background-display.cjs");
  const electron = createRequire(require.resolve("../frontend/package.json"))("electron");
  const home = fs.mkdtempSync(path.join(os.tmpdir(), "computer-overlay-"));
  const env = {
    ...process.env, HOME: home, XDG_CONFIG_HOME: home, XDG_CACHE_HOME: home, XDG_RUNTIME_DIR: home,
    RATICODE_TEST_BACKGROUND_DISPLAY: "1", XDG_SESSION_TYPE: "x11", DISPLAY: "127.0.0.1:0",
    XAUTHORITY: "/dev/null", DBUS_SESSION_BUS_ADDRESS: NO_SESSION_BUS, NO_AT_BRIDGE: "1",
  };
  delete env.WAYLAND_DISPLAY;
  delete env.DBUS_SESSION_BUS_PID;
  delete env.ELECTRON_RUN_AS_NODE;
  const launch = backgroundLaunch(electron, ["--ozone-platform=x11", "--no-sandbox", "--password-store=basic",
    "--user-data-dir=" + home + "/overlay", __filename, CHECK_OVERLAY ? "--check-overlay" : "--overlay"], env);
  try {
    const result = spawnSync(launch.command, launch.args, { env: launch.env, encoding: "utf8", timeout: 90000 });
    if (result.error) throw result.error;
    assert.equal(result.status, 0, result.stderr);
    process.stdout.write(result.stdout);
  } finally {
    fs.rmSync(home, { recursive: true, force: true });
  }
}

async function main() {
  assert.deepEqual(Object.keys(os.networkInterfaces()), ["lo"], "Run in a private network namespace as described in benchmarks/README.md");
  const xvfb = spawn("Xvfb", [":0", "-displayfd", "1", "-screen", "0", SCREEN, "-extension", "GLX",
    "-nolock", "-nolisten", "unix", "-nolisten", "local", "-listen", "tcp"], { stdio: ["ignore", "pipe", "inherit"] });
  try {
    const ready = await Promise.race([
      once(xvfb.stdout, "data", { signal: AbortSignal.timeout(10000) }),
      once(xvfb, "exit").then(([code]) => { throw new Error(`Xvfb exited with ${code}`); }),
    ]);
    assert.equal(ready[0].toString().trim(), "0");
    if (OVERLAY) return launchOverlay();
    await run();
  } finally {
    xvfb.kill();
  }
}

async function run(overlay = null) {
  const variants = (CHECK_OVERLAY ? [{}] : [baseline(), {}]).map((implementation) => {
    if (CAPTURE) {
      const connection = new (implementation.X11Client ?? X11Client)({ display: DISPLAY });
      const driver = createX11Driver({ display: DISPLAY, client: connection });
      return { driver, connection, chunks: [], chunkCountsByBytes: {}, captureMs: [] };
    }
    const connection = TITLE_WAIT ? new X11Client({ display: DISPLAY }) : undefined;
    const driver = (implementation.createX11Driver ?? createX11Driver)({ display: DISPLAY, client: connection });
    if (CHECK_OVERLAY) return { driver };
    const autoApprove = {
      state(view) {
        for (const { id } of view.approvals || []) queueMicrotask(() => control.answer(id, "allow"));
      },
      mark() {},
      async hideMarks() {},
    };
    const control = (implementation.createComputerControl ?? createComputerControl)({
      driver, overlay: REACTION ? autoApprove : overlay, encode: (image) => image,
    });
    return { driver, connection, control, overlay, scanMs: [], actionMs: [] };
  });
  const client = new X11Client({ display: DISPLAY });
  const connect = net.connect;
  try {
    // The sandbox disallows Unix sockets. Substitute only the transport for
    // the three connections, leaving X11 framing, sequence numbers and XTEST intact.
    process.env.XAUTHORITY = "/dev/null";
    net.connect = () => net.createConnection({ host: "127.0.0.1", port: 6000, noDelay: true });
    await client.connect();
    for (const { driver, connection } of variants) {
      if (connection) await connection.connect();
      else await driver.screen();
    }
    net.connect = connect;
    const { ids, property } = await fixture(client);
    if (REACTION) return await compareReactions(client, ids, property, variants);
    if (CAPTURE) return await compareCaptures(variants);
    if (TITLE_WAIT) return await compareTitleWaits(variants, ids);
    if (CHECK_OVERLAY) {
      const { checkPointer } = require("../frontend/electron/tests/computer-pointer.cjs");
      return await checkPointer(variants[0].driver, assertClear, client);
    }
    // Keep both sessions open on one bar. Four pixels stays within the
    // takeover threshold of either watcher as the two drivers alternate.
    const [left, right] = OVERLAY ? [200, 204] : [20, 40];
    let x = left;
    for (let i = 0; i < WARMUPS + RUNS; i += 1) {
      for (const variant of i % 2 ? variants.toReversed() : variants) {
        x = x === left ? right : left;
        await sample(variant, ids, x, i < WARMUPS);
      }
    }
    const [before, after] = variants.map(({ scanMs, actionMs }) => ({
      medianScanMs: median(scanMs), medianActionMs: median(actionMs), scanMs, actionMs,
    }));
    console.log(JSON.stringify({
      base: BASE, node: process.version, display: "Xvfb 640x480x24, private TCP loopback",
      ...(OVERLAY ? { electron: process.versions.electron, overlay: "Electron bar and pointer ring" } : {}),
      action: WITH_WAIT
        ? "XTEST move and explicit 500 ms wait through masked capture, excluding JPEG encoding"
        : "XTEST move through masked capture, including 150 ms wait, excluding JPEG encoding",
      windows: ids.length, warmups: WARMUPS, runs: RUNS, before, after,
    }, null, 2));
  } finally {
    net.connect = connect;
    for (const { driver, control } of variants) {
      control?.stop();
      driver.close();
    }
    client.close();
  }
}

if (process.versions.electron) {
  const { app, BrowserWindow, ipcMain, screen } = require("electron");
  const { createOverlay } = require("../frontend/electron/computer-desktop.cjs");
  app.disableHardwareAcceleration();
  app.whenReady().then(async () => {
    assert.deepEqual(Object.keys(os.networkInterfaces()), ["lo"]);
    assert.equal(process.env.DISPLAY, "127.0.0.1:0");
    const overlay = CHECK_OVERLAY ? null : createOverlay({ BrowserWindow, screen, ipcMain, onAction() {} });
    try { await run(overlay); } finally { overlay?.close(); }
    app.exit(0);
  }).catch((error) => { console.error(error); app.exit(1); });
} else {
  main().catch((error) => { console.error(error); process.exitCode = 1; });
}
