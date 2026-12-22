// RT Computer Use opened Steam, Steam stopped to install an update, and Rem gave up:
// open_app returned as soon as the launch request went out and a wait lasted at most
// ten seconds. Rem now waits for the app's first window after a launch, can keep
// waiting with until="app_ready" while the app updates or loads, shows how long on the
// bar, and stops only for Stop, takeover, the end of its access or after ten minutes.
//
// Then, asked to play Skyrim, Rem said it was waiting for Steam to finish starting for
// minutes after Steam's library had loaded. Rem's screenshot showed Steam's window empty:
// Raticode's own window behind Steam was masked over it. And a wait only ended when a
// window opened, closed or changed, so an already loaded window never ended one. A wait
// now ends once the app's window stops changing, and a window that hasn't changed in two
// minutes stops the waiting.
const test = require("node:test");
const assert = require("node:assert/strict");
const { createComputerControl } = require("../computer-control.cjs");
const { computerApps } = require("../computer-apps.cjs");
const { pixelPrint, titleProgress, waitingStatus } = require("../computer-patience.cjs");

const STEAM = "/usr/share/applications/steam.desktop";

// Every read of the window list takes one second of the fake clock, so a 45-second wait
// is 45 polls and the test runs in milliseconds.
// With pixels, the driver can read one window's pixels; state.pixel(window) picks the
// byte that fills them, so a test can keep a window still or make it move.
function fixture(t, { pixels = false } = {}) {
  let clock = 1_000_000;
  const inputs = [];
  const statuses = [];
  const files = { [STEAM]: "[Desktop Entry]\nName=Steam\nType=Application\nExec=/usr/bin/steam %U\nStartupWMClass=steam" };
  const apps = computerApps({
    fileSystem: {
      readdirSync(dir) {
        return Object.keys(files).filter(p => p.startsWith(dir + "/")).map(p => ({ isDirectory: () => false, name: p.slice(dir.length + 1) }));
      },
      readFileSync: file => files[file],
    },
    home: "/home/test",
    env: { DISPLAY: ":2" },
    run: async (...args) => inputs.push(args),
  });
  const windows = [{ id: 10, app: "Notes", focused: true, title: "Notes", x: 0, y: 0, width: 100, height: 100 }];
  const state = { reads: 0, onRead: () => {}, pointer: { x: 10, y: 10 }, pixel: () => 7, captures: [] };
  const driver = {
    kind: "x11",
    pointer: async () => ({ ...state.pointer }),
    screen: async () => ({ width: 100, height: 100 }),
    windows: async () => {
      clock += 1000;
      state.reads += 1;
      state.onRead(state.reads);
      return windows.map(w => ({ ...w }));
    },
    type: async text => { inputs.push(text); return [...text].length; },
    keys: async keys => inputs.push(keys),
    requestActivation: async id => inputs.push(id),
  };
  if (pixels) {
    driver.captureWindow = async (window, box, cancelled, options) => {
      state.captures.push({ id: window.id, box, options });
      return { width: box.width, height: box.height, data: Buffer.alloc(box.width * box.height * 4, state.pixel(window)) };
    };
  }
  let control;
  control = createComputerControl({
    driver, apps, permissions: () => ({ seen: true, auto: true }), log: { write() {} },
    setWatch: fn => { driver.watch = fn; }, programNames: () => [], encode: image => image,
    now: () => clock,
    limits: { sessionMs: 60 * 60 * 1000, appPollMs: 1 },
    overlay: { state: view => statuses.push(view.status || ""), hideMarks: async () => {}, restoreQuestionMark() {} },
  });
  t.after(() => control.stop());
  const grant = { owner: "", label: "Rem", isActive: () => true };
  const send = body => control.handle({ action: "act", screenshot: false, ...body }, grant);
  const waitFor = (seconds = 45) => send({ actions: [{ type: "wait", until: "app_ready", app: "Steam", seconds, intent: "Wait for Steam" }] });
  return { control, driver, windows, inputs, statuses, state, grant, send, waitFor, elapsed: () => clock };
}

test("open_app waits for a slow app's first window instead of returning at once", async t => {
  const { send, windows, state, statuses, inputs } = fixture(t);
  // Steam's updater window appears 12 seconds after the launch.
  state.onRead = reads => {
    if (reads === 14) windows.push({ id: 20, app: "steam", title: "Steam - Updating 12%", x: 10, y: 10, width: 40, height: 20 });
  };
  const { result } = await send({ actions: [{ type: "open_app", app: "Steam" }] });
  assert.equal(result.appRequest, "launch");
  assert.equal(inputs[0][1][1], STEAM);
  assert.equal(result.appWindow, true);
  assert.ok(result.waited >= 10 && result.waited < 30, `waited ${result.waited}`);
  assert.equal(result.progress, "12%");
  assert.match(result.message, /until="app_ready"/);
  assert.ok(statuses.some(text => /^Waiting for Steam to open · 0:0\d$/.test(text)), statuses.join("\n"));
});

test("open_app tells Rem to keep waiting when a launched app shows no window in 30 seconds", async t => {
  const { send, statuses } = fixture(t);
  const { result } = await send({ actions: [{ type: "open_app", app: "Steam" }] });
  assert.equal(result.appWindow, false);
  assert.equal(result.waited, 30);
  assert.match(result.message, /"until":"app_ready","app":"Steam"/);
  assert.match(result.message, /Don't open it again/);
  assert.ok(statuses.includes("Waiting for Steam to open · 0:30"), statuses.join("\n"));
});

test("a wait for app_ready keeps going through an update and ends when the main window opens", async t => {
  const { windows, state, statuses, waitFor, inputs } = fixture(t);
  windows.push({ id: 20, app: "steam", title: "Steam - Updating 45%", x: 10, y: 10, width: 40, height: 20 });
  // Nothing changes for a whole wait: Rem hears that Steam's windows didn't change, with its progress.
  const first = (await waitFor()).result;
  assert.equal(first.done, 1);
  assert.equal(first.appChanged, false);
  assert.equal(first.waited, 45);
  assert.equal(first.progress, "45%");
  assert.match(first.message, /windows didn't change in 45 seconds/);
  assert.match(first.message, /Wait only for what the user's instruction needs/);
  assert.ok(statuses.some(text => text.startsWith("Waiting for Steam to finish starting · 0:4") && text.endsWith(" · 45%")), statuses.join("\n"));
  // The updater closes and the main window opens 20 seconds into the next wait.
  const start = state.reads;
  state.onRead = reads => {
    if (reads === start + 20) windows.splice(1, 1, { id: 21, app: "steam", title: "Steam", x: 0, y: 0, width: 90, height: 90 });
  };
  const second = (await waitFor()).result;
  assert.equal(second.appChanged, true);
  assert.ok(second.waited < 45, `waited ${second.waited}`);
  assert.match(second.message, /opened, closed or changed/);
  // The bar counts the time across both waits.
  assert.ok(statuses.some(text => text.startsWith("Waiting for Steam to finish starting · 1:0")), statuses.join("\n"));
  assert.deepEqual(inputs, [], "waiting sends no input");
});

test("a wait for an app whose window already finished loading ends within seconds", async t => {
  // Steam's library is open and still, as in the user's screenshot.
  const { windows, state, statuses, waitFor, inputs } = fixture(t, { pixels: true });
  windows.push({ id: 21, app: "steam", title: "Steam", x: 0, y: 0, width: 90, height: 90 });
  const { result } = await waitFor();
  assert.equal(result.done, 1);
  assert.equal(result.settled, true);
  assert.equal(result.appChanged, false);
  assert.ok(result.waited >= 5 && result.waited <= 7, `waited ${result.waited}`);
  assert.match(result.message, /looks ready\. Go on with the user's instruction/);
  assert.match(result.message, /an update or download for something else, news or a notification doesn't block it/);
  assert.ok(statuses.includes("Steam looks ready. Rem is checking it."), statuses.join("\n"));
  // Only Steam's own window is read, and never redirected.
  assert.ok(state.captures.length >= 5);
  assert.ok(state.captures.every(capture => capture.id === 21 && capture.options?.redirect === false));
  assert.deepEqual(inputs, []);
});

test("a moving update bar keeps the wait going until ten minutes, never counting as a stall", async t => {
  const { windows, state, waitFor, statuses } = fixture(t, { pixels: true });
  windows.push({ id: 20, app: "steam", title: "Steam - Updating", x: 10, y: 10, width: 40, height: 20 });
  // Every read shows the bar a little further along.
  state.pixel = () => state.reads % 251;
  let result;
  let calls = 0;
  do {
    ({ result } = await waitFor());
    calls += 1;
    if (!result.stopped) {
      assert.equal(result.settled, undefined);
      assert.equal(result.contentChanged, true);
      assert.match(result.message, /its pixels did, so something in it is moving/);
    }
  } while (!result.stopped && calls < 30);
  assert.equal(calls, 14, "45-second waits until ten minutes have passed");
  assert.match(result.stopped, /waited 10:00 for Steam, the most it waits for one app/);
  assert.match(result.stopped, /Tell the user what the screen shows/);
  assert.equal(result.patienceLeft, 0);
  assert.ok(statuses.includes("Rem stopped waiting for Steam after 10:00."), statuses.join("\n"));
  // Another wait ends at once with the same explanation.
  const again = (await waitFor()).result;
  assert.match(again.stopped, /the most it waits for one app/);
  assert.equal(again.waited, 0);
});

test("a window that doesn't change for two minutes stops the waiting with a clear message", async t => {
  const { windows, waitFor, statuses } = fixture(t);
  windows.push({ id: 20, app: "steam", title: "Steam", x: 10, y: 10, width: 40, height: 20 });
  let result;
  let calls = 0;
  do {
    ({ result } = await waitFor());
    calls += 1;
  } while (!result.stopped && calls < 30);
  assert.equal(calls, 3, "two minutes of waits, not ten");
  assert.equal(result.unchanged, 120);
  assert.match(result.stopped, /Nothing in Steam's windows changed for 2:00, so Rem stopped waiting for it/);
  assert.match(result.stopped, /go on with the instruction/);
  assert.match(result.stopped, /plain gray or empty, observe again with focusedWindow/);
  assert.ok(statuses.includes("Rem stopped waiting: Steam unchanged for 2:00."), statuses.join("\n"));
  // Waiting again for the same still window ends at once.
  const again = (await waitFor()).result;
  assert.match(again.stopped, /Nothing in Steam's windows changed/);
  assert.ok(again.waited <= 1, "only the one read of its windows");
  // Once the window changes, Rem may wait again.
  windows[1] = { ...windows[1], title: "Steam - Updating 10%" };
  const changed = (await waitFor(5)).result;
  assert.equal(changed.stopped, undefined);
  assert.equal(changed.waited, 5);
});

test("a still splash screen that Rem keeps waiting on stops after two minutes too", async t => {
  const { windows, waitFor } = fixture(t, { pixels: true });
  windows.push({ id: 22, app: "steam", title: "Steam", x: 10, y: 10, width: 40, height: 20 });
  let result;
  let calls = 0;
  do {
    ({ result } = await waitFor());
    calls += 1;
    if (!result.stopped) assert.equal(result.settled, true);
  } while (!result.stopped && calls < 40);
  assert.ok(calls > 3 && calls < 40, `calls ${calls}`);
  assert.match(result.stopped, /Nothing in Steam's windows changed for 2:0\d/);
});

test("a launched app with no window yet keeps the whole ten minutes", async t => {
  const { waitFor } = fixture(t, { pixels: true });
  let result;
  let calls = 0;
  do {
    ({ result } = await waitFor());
    calls += 1;
  } while (!result.stopped && calls < 30);
  assert.equal(calls, 14);
  assert.match(result.stopped, /the most it waits for one app/);
});

test("a screenshot built from app windows keeps the app over Raticode's own window behind it", async t => {
  // KDE's XWayland refuses the root screenshot, so the view is built from each window.
  // Raticode's window lies under Steam; masking it again covered Steam's library.
  const windows = [
    { id: 3, app: "electron", title: "Raticode", pid: 4242, x: 0, y: 6, width: 100, height: 94 },
    { id: 21, app: "steam", title: "Steam", pid: 77, x: 0, y: 0, width: 100, height: 100, focused: true },
    { id: 5, app: "Konsole", appInstance: "konsole", title: "~/secrets", pid: 78, x: 60, y: 60, width: 30, height: 30 },
  ];
  const driver = {
    kind: "xwayland",
    pointer: async () => ({ x: 1, y: 1 }),
    screen: async () => ({ width: 100, height: 100 }),
    windows: async () => windows.map(w => ({ ...w })),
    capture: async () => { throw Object.assign(new Error("BadMatch"), { code: 8 }); },
    captureWindow: async (window, box) => ({ width: box.width, height: box.height,
      data: Buffer.alloc(box.width * box.height * 4, window.id === 21 ? 99 : 200) }),
  };
  const control = createComputerControl({
    driver, ownPid: 4242, permissions: () => ({ seen: true, auto: true }), log: { write() {} },
    programNames: pid => ({ 77: ["steam"], 78: ["konsole"] })[pid] || [], encode: image => image,
  });
  t.after(() => control.stop());
  const { result, image } = await control.handle({ action: "observe", screenshot: true });
  assert.match(result.capture, /Plain gray areas are windows Rem can't show/);
  const pixel = (x, y) => image.data[4 * (y * image.width + x)];
  assert.equal(pixel(50, 50), 99, "Steam's library shows over Raticode's window behind it");
  assert.equal(pixel(50, 2), 99);
  assert.equal(pixel(70, 70), 0x2a, "a terminal above Steam stays covered");
  assert.ok(!image.data.includes(200), "no restricted window's own pixels");
});

for (const cause of ["Stop", "Pause", "grant expiry"]) {
  test(`${cause} ends a wait for a slow app`, async t => {
    const { control, grant, state, waitFor } = fixture(t);
    let triggered = false;
    state.onRead = reads => {
      if (reads !== 5 || triggered) return;
      triggered = true;
      if (cause === "Stop") control.stop();
      else if (cause === "Pause") control.pause();
      else {
        grant.isActive = () => false;
        control.grantsEnded(new Set());
      }
    };
    const started = Date.now();
    const { result } = await waitFor();
    assert.ok(triggered);
    assert.equal(result.done, 0);
    if (cause === "Pause") assert.equal(result.paused, true);
    else assert.match(result.stopped, cause === "Stop" ? /The user stopped Rem/ : /turn ended|stopped Rem/);
    assert.ok(Date.now() - started < 5000);
  });
}

test("a wait for app_ready stands alone and never waits on a restricted app", async t => {
  const { send } = fixture(t);
  await assert.rejects(send({ actions: [{ type: "wait", until: "app_ready", app: "Steam" }, { type: "key", keys: "enter" }] }),
    /by itself/);
  const terminal = (await send({ actions: [{ type: "wait", until: "app_ready", app: "Konsole" }] })).result;
  assert.equal(terminal.done, 0);
  assert.match(terminal.stopped, /doesn't control/);
  const nameless = (await send({ actions: [{ type: "wait", until: "app_ready" }] })).result;
  assert.match(nameless.stopped, /Give app/);
});

test("a pixel fingerprint changes when a sampled pixel does", () => {
  const frame = fill => ({ width: 16, height: 16, data: Buffer.alloc(16 * 16 * 4, fill) });
  const still = frame(5);
  assert.equal(pixelPrint(still), pixelPrint(frame(5)));
  const moved = frame(5);
  moved.data[8 * 16 * 4 + 8 * 4] = 9;
  assert.notEqual(pixelPrint(moved), pixelPrint(still));
  assert.equal(pixelPrint({ width: 0, height: 0, data: Buffer.alloc(0) }), "");
});

test("the bar's waiting line shows only the elapsed time and a progress number from the title", () => {
  assert.equal(titleProgress([{ title: "Steam - Updating 45.5%" }]), "45%");
  assert.equal(titleProgress([{ title: "Downloading 150%" }, { title: "Installing 7 %" }]), "7%");
  assert.equal(titleProgress([{ title: "Version 1.2" }]), "");
  assert.equal(waitingStatus("Steam", { waitedMs: 65_000, windows: 1, progress: "45%" }), "Waiting for Steam to finish starting · 1:05 · 45%");
  assert.equal(waitingStatus("Steam", { waitedMs: 4000, windows: 0, progress: "" }), "Waiting for Steam to open · 0:04");
});
