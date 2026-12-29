// RT Computer Use on macOS (computer-macos.cjs) with stand-ins for Electron's screen,
// desktopCapturer and systemPreferences and for the osascript helper. No Mac is needed:
// these check what the driver asks macOS to do, not that macOS does it.
require("./test-tmp.cjs");
const test = require("node:test");
const assert = require("node:assert/strict");
const { EventEmitter } = require("node:events");
const { PassThrough } = require("node:stream");
const path = require("node:path");
const { createMacDriver, macApps, macCombo, macHelper } = require("../computer-macos.cjs");
const { createComputerControl, deniedKind } = require("../computer-control.cjs");
const { desktopDriver, driverSupport } = require("../computer-desktop.cjs");

const US = "com.apple.keylayout.US";
const OWNER = "a".repeat(32);

// A 2x main display at 0,0 (1440x900 points) and a 1x display to its left.
function fakeScreen({ cursor = { x: 100, y: 50 } } = {}) {
  const screen = new EventEmitter();
  screen.displays = [
    { id: 1, bounds: { x: 0, y: 0, width: 1440, height: 900 }, scaleFactor: 2 },
    { id: 2, bounds: { x: -1280, y: 0, width: 1280, height: 720 }, scaleFactor: 1 },
  ];
  screen.cursor = cursor;
  screen.getAllDisplays = () => screen.displays;
  screen.getPrimaryDisplay = () => screen.displays[0];
  screen.getCursorScreenPoint = () => screen.cursor;
  return screen;
}

// The helper: records each request and answers from [answers] by op.
function fakeHelper(answers = {}) {
  const calls = [];
  return {
    calls,
    running: true,
    closed: false,
    async call(op, args = {}) {
      calls.push([op, args]);
      const answer = answers[op];
      return typeof answer === "function" ? answer(args) : answer;
    },
    close() { this.closed = true; },
  };
}

function permissions({ accessibility = true, screen = "granted" } = {}) {
  const asked = [];
  return {
    asked,
    isTrustedAccessibilityClient(prompt) { asked.push(["accessibility", prompt]); return accessibility; },
    getMediaAccessStatus(kind) { asked.push(["media", kind]); return screen; },
  };
}

// A thumbnail of one solid BGRA color at [size].
function thumbnail(size, color) {
  const image = {
    size,
    getSize: () => image.size,
    isEmpty: () => false,
    resize: ({ width, height }) => thumbnail({ width, height }, color),
    toBitmap: () => {
      const data = Buffer.alloc(image.size.width * image.size.height * 4);
      for (let i = 0; i < data.length; i += 4) data.set(color, i);
      return data;
    },
  };
  return image;
}

function fakeCapturer() {
  const requests = [];
  return {
    requests,
    async getSources(options) {
      requests.push(options);
      if (options.types[0] === "window") return [{ id: "window:77:0", thumbnail: thumbnail(options.thumbnailSize, [9, 9, 9, 255]) }];
      return [
        { id: "screen:1:0", display_id: "1", thumbnail: thumbnail({ width: 2880, height: 1800 }, [1, 2, 3, 255]) },
        { id: "screen:2:0", display_id: "2", thumbnail: thumbnail({ width: 1280, height: 720 }, [4, 5, 6, 255]) },
      ];
    },
  };
}

const RAW_WINDOWS = {
  front: 300,
  apps: {
    300: { bundle: "org.mozilla.firefox", executable: "/Applications/Firefox.app/Contents/MacOS/firefox", name: "Firefox" },
    400: { bundle: "com.apple.Terminal", executable: "/System/Applications/Utilities/Terminal.app/Contents/MacOS/Terminal", name: "Terminal" },
    500: { bundle: "com.apple.appkit.xpc.openAndSavePanelService", executable: "/System/Library/Open and Save Panel Service", name: "Open and Save Panel Service" },
  },
  // Front to back, in points, as CGWindowListCopyWindowInfo lists them.
  windows: [
    { id: 90, pid: 600, owner: "Window Server", title: "Menubar", layer: 24, alpha: 1, sharing: 1, x: -1280, y: 0, width: 2720, height: 24 },
    { id: 76, pid: 300, owner: "Firefox", title: "Mail", layer: 0, alpha: 1, sharing: 1, x: 10, y: 30, width: 800, height: 600 },
    { id: 77, pid: 300, owner: "Firefox", title: "Mail", layer: 0, alpha: 1, sharing: 1, x: 40, y: 60, width: 800, height: 600 },
    { id: 80, pid: 400, owner: "Terminal", title: "~/secrets", layer: 0, alpha: 1, sharing: 1, x: -1200, y: 30, width: 600, height: 400 },
    { id: 81, pid: 300, owner: "Firefox", title: "", layer: 0, alpha: 1, sharing: 0, x: 900, y: 30, width: 100, height: 100 },
  ],
};
const PANEL = { id: 82, pid: 500, owner: "Open and Save Panel Service", title: "Save", layer: 0, alpha: 1, sharing: 1, x: 100, y: 100, width: 500, height: 400 };
RAW_WINDOWS.windows.splice(1, 0, PANEL);

function macDriver({ answers = {}, allowed = {}, cursor, now } = {}) {
  const helper = fakeHelper({ windows: RAW_WINDOWS, layout: US, pasteboard: 41, keysUp: true, ...answers });
  const screen = fakeScreen({ cursor });
  const systemPreferences = permissions(allowed);
  const desktopCapturer = fakeCapturer();
  const driver = createMacDriver({ screen, desktopCapturer, systemPreferences, helper, ...(now ? { now } : {}) });
  return { driver, helper, screen, systemPreferences, desktopCapturer };
}

test("macOS gets its own driver, which starts no helper until Rem acts", () => {
  assert.deepEqual(driverSupport({ platform: "darwin", env: {} }), { kind: "macos" });
  const { support, driver } = desktopDriver({ platform: "darwin", env: {}, electron: { screen: fakeScreen(), desktopCapturer: fakeCapturer() } });
  assert.equal(support.kind, "macos");
  assert.equal(driver.kind, "macos");
  driver.close();
});

test("the desktop spans every display in the main display's pixels, with the left display's offset as origin", async () => {
  const { driver, screen } = macDriver();
  // 2720 x 900 points at scale 2.
  assert.deepEqual(await driver.screen(), { width: 5440, height: 1800 });
  assert.deepEqual(driver.origin, { x: -2560, y: 0 });
  // The cursor at (100, 50) points is 1380 points from the desktop's left edge.
  assert.deepEqual(await driver.pointer(), { x: 2760, y: 100 });
  const before = driver.screenVersion;
  screen.displays = [screen.displays[0]];
  assert.notEqual(driver.screenVersion, before, "a display going away changes the screen");
  assert.equal(driver.origin, null);
});

test("windows come back bottom first with apps, programs, focus and protected windows marked", async () => {
  const { driver } = macDriver();
  const windows = await driver.windows();
  assert.deepEqual(windows.map((window) => window.id), [81, 80, 77, 76, 82, 90]);
  const firefox = windows.find((window) => window.id === 76);
  assert.deepEqual(firefox, {
    id: 76, app: "Firefox", appInstance: "org.mozilla.firefox", title: "Mail", pid: 300, popup: false,
    // The open Save panel has its keyboard.
    focused: true, focusedByManager: true, dialog: true, x: 2580, y: 60, width: 1600, height: 1200,
  });
  assert.equal(windows.filter((window) => window.focused).length, 1, "only the frontmost window of the front app");
  assert.equal(windows.find((window) => window.id === 90).popup, true, "the menu bar is above the apps");
  assert.equal(windows.find((window) => window.id === 81).protected, true, "a window kept out of screen capture");
  assert.equal(windows.find((window) => window.id === 82).dialog, true, "a sandboxed app's Save panel");
  assert.deepEqual(driver.programNames(400), ["Terminal"]);
  assert.deepEqual(driver.programNames(999), []);
  // The deny list knows macOS apps by name, bundle ID and program.
  const terminal = windows.find((window) => window.id === 80);
  assert.equal(deniedKind({ ...terminal, programs: driver.programNames(400) }), "terminal");
  for (const [app, appInstance, kind] of [["Keychain Access", "com.apple.keychainaccess", "passwords"], ["Passwords", "com.apple.Passwords", "passwords"],
    ["System Settings", "com.apple.systempreferences", "settings"], ["Dock", "com.apple.dock", "launcher"], ["iTerm2", "com.googlecode.iterm2", "terminal"],
    ["Code", "com.microsoft.VSCode", "editor"], ["Finder", "com.apple.finder", "files"], ["SecurityAgent", "com.apple.SecurityAgent", "secret-prompt"],
    ["Screen Sharing", "com.apple.ScreenSharing", "remote"]]) {
    assert.equal(deniedKind({ app, appInstance, programs: [] }), kind, app);
  }
  assert.equal(await driver.activeWindowId(), 76);
  assert.equal((await driver.focusedWindow(76, () => true)).id, 76);
  assert.deepEqual(await driver.focusedWindow(77, () => true), { targetChanged: true });
});

test("another app's Save panel behind the front window doesn't make it a dialog, and an invisible launcher has no keyboard", async () => {
  const others = RAW_WINDOWS.windows.filter((window) => window !== PANEL);
  const alfred = { id: 95, pid: 700, owner: "Alfred", title: "", layer: 25, alpha: 0, sharing: 1, x: 200, y: 200, width: 900, height: 600 };
  const { driver } = macDriver({ answers: { windows: { ...RAW_WINDOWS, windows: [alfred, ...others, PANEL] } } });
  const windows = await driver.windows();
  assert.equal(windows.find((window) => window.focused).dialog, undefined);
  assert.equal(windows.find((window) => window.id === 82).dialog, true, "the panel itself still counts");
  assert.equal(windows.find((window) => window.id === 95).transparent, true);
});

test("a screenshot puts each display in its place, scaled to the main display's pixels", async () => {
  const { driver, desktopCapturer } = macDriver();
  const image = await driver.capture();
  assert.deepEqual([image.width, image.height], [5440, 1800]);
  const at = (x, y) => [...image.data.subarray((y * image.width + x) * 4, (y * image.width + x) * 4 + 4)];
  assert.deepEqual(at(10, 10), [4, 5, 6, 255], "the left display, scaled up 2x");
  assert.deepEqual(at(2559, 1439), [4, 5, 6, 255]);
  assert.deepEqual(at(10, 1500), [0, 0, 0, 0], "below the shorter display is empty");
  assert.deepEqual(at(3000, 1700), [1, 2, 3, 255], "the main display");
  // A close-up reads only the display it covers.
  const close = await driver.capture({ x: 3000, y: 100, width: 40, height: 30 });
  assert.deepEqual([close.width, close.height, close.data.length], [40, 30, 4800]);
  assert.deepEqual(desktopCapturer.requests.at(-1), { types: ["screen"], thumbnailSize: { width: 2880, height: 1800 } });
  // A covered window's own pixels.
  const own = await driver.captureWindow({ id: 77, x: 100, y: 100, width: 50, height: 40 }, { x: 110, y: 110, width: 10, height: 10 });
  assert.deepEqual([...own.data.subarray(0, 4)], [9, 9, 9, 255]);
  assert.equal(await driver.captureWindow({ id: 5, x: 0, y: 0, width: 5, height: 5 }, { x: 0, y: 0, width: 5, height: 5 }), null);
});

test("without Screen Recording access the screenshot fails with where to allow it, asking macOS once", async () => {
  const { driver, desktopCapturer } = macDriver({ allowed: { screen: "not-determined" } });
  await assert.rejects(driver.capture(), /Screen & System Audio Recording/);
  await assert.rejects(driver.capture(), /Privacy & Security/);
  assert.equal(desktopCapturer.requests.length, 1, "only the first try shows macOS's prompt");
  const denied = macDriver({ allowed: { screen: "denied" } });
  await assert.rejects(denied.driver.capture(), /quit and reopen Raticode/);
  assert.equal(denied.desktopCapturer.requests.length, 0);
});

test("without Accessibility access no input goes out, and macOS's prompt shows once", async () => {
  const { driver, helper, systemPreferences } = macDriver({ allowed: { accessibility: false } });
  await assert.rejects(driver.move(10, 10, () => true), /Accessibility/);
  await assert.rejects(driver.keys("cmd+c", () => true), /Accessibility/);
  await assert.rejects(driver.type("hi"), /Accessibility/);
  assert.deepEqual(systemPreferences.asked.filter(([, prompt]) => prompt === true), [["accessibility", true]]);
  assert.deepEqual(helper.calls.filter(([op]) => op !== "layout"), []);
});

test("clicks, double clicks, drags and scrolls become macOS mouse events at the right points", async () => {
  let time = 1000;
  const { driver, helper } = macDriver({ now: () => time });
  const mouse = () => helper.calls.filter(([op]) => op === "mouse" || op === "scroll").map(([op, args]) => [op, args.type, args.x, args.y, args.button, args.clicks]);
  // Native (2760, 100) is (100, 50) in points.
  await driver.move(2760, 100, () => true);
  await driver.button(1, true, () => true);
  await driver.button(1, false);
  time += 200;
  await driver.button(1, true, () => true);
  await driver.button(1, false);
  assert.deepEqual(mouse(), [
    ["mouse", 5, 100, 50, 0, 0], ["mouse", 1, 100, 50, 0, 1], ["mouse", 2, 100, 50, 0, 1],
    ["mouse", 1, 100, 50, 0, 2], ["mouse", 2, 100, 50, 0, 2],
  ]);
  helper.calls.length = 0;
  time += 2000;
  // A drag with the right button, then two notches down and one left.
  await driver.button(3, true, () => true);
  await driver.move(2860, 200, () => true);
  await driver.button(3, false);
  await driver.button(5, true, () => true);
  await driver.button(5, false);
  await driver.button(5, true, () => true);
  await driver.button(6, true, () => true);
  assert.deepEqual(mouse(), [
    ["mouse", 3, 100, 50, 1, 1], ["mouse", 7, 150, 100, 1, 0], ["mouse", 4, 150, 100, 1, 1],
    ["scroll", undefined, undefined, undefined, undefined, undefined], ["scroll", undefined, undefined, undefined, undefined, undefined],
    ["scroll", undefined, undefined, undefined, undefined, undefined],
  ]);
  assert.deepEqual(helper.calls.filter(([op]) => op === "scroll").map(([, args]) => [args.dy, args.dx]), [[-1, 0], [-1, 0], [0, 1]]);
  assert.equal(await driver.move(0, 0, () => false), false, "nothing goes out once the grant ends");
});

test("shortcuts press macOS key codes with their modifier flags, and refuse layouts that would move letters", async () => {
  assert.deepEqual(macCombo("cmd+c", US), [{ code: 0x37, flag: 0x100000 }, { code: 0x08, flag: 0 }]);
  assert.deepEqual(macCombo("cmd+shift+t", US).map(({ code }) => code), [0x37, 0x38, 0x11]);
  assert.deepEqual(macCombo("cmd+?", US).map(({ code }) => code), [0x37, 0x38, 0x2c], "Shift is added for a Shift-level character");
  assert.deepEqual(macCombo("option+left", "com.apple.keylayout.French").map(({ code }) => code), [0x3a, 0x7b], "named keys work on any layout");
  assert.throws(() => macCombo("cmd+a", "com.apple.keylayout.French"), /ABC or U\.S\. layout/);
  assert.throws(() => macCombo("cmd+é", US), /Type text with a type action/);
  assert.throws(() => macCombo("cmd+hyperspace", US), /Unknown key/);

  const { driver, helper } = macDriver();
  let during = null;
  assert.equal(await driver.keys("cmd+shift+t", () => true, async () => { during = helper.calls.length; }), true);
  const keys = helper.calls.filter(([op]) => op === "key").map(([, args]) => [args.code, args.down, args.flags]);
  assert.deepEqual(keys, [
    [0x37, true, 0x100000], [0x38, true, 0x120000], [0x11, true, 0x120000],
    [0x11, false, 0x120000], [0x38, false, 0x100000], [0x37, false, 0],
  ]);
  assert.ok(during >= 4, "the hold runs with every key down");
  assert.equal(await driver.allKeysUp(), true);
  assert.equal(await driver.clipboardOwner(), 41, "the pasteboard's change count stands for the clipboard's owner");
});

test("macOS rechecks the layout for new shortcuts without trapping a key held across a change", async () => {
  let layout = US;
  const { driver, helper } = macDriver({ answers: { layout: () => layout } });
  await driver.press("a", true);
  layout = "com.apple.keylayout.French";
  await driver.press("a", false);
  await assert.rejects(driver.keys("cmd+a"), /ABC or U\.S\. layout/);
  assert.deepEqual(helper.calls.filter(([op]) => op === "key").map(([, key]) => [key.code, key.down]), [[0, true], [0, false]]);
  layout = US;
  assert.equal(await driver.keys("cmd+a"), true);
});

test("typed text goes out a character at a time, with Return for line breaks, and counts what was sent", async () => {
  const { driver, helper } = macDriver();
  assert.equal(await driver.type("é\r\nb"), 4);
  assert.deepEqual(helper.calls.map(([op, args]) => [op, args.text ?? args.code, args.down]), [
    ["character", "é", undefined], ["key", 0x24, true], ["key", 0x24, false], ["character", "b", undefined],
  ]);
  const failing = macDriver({ answers: { character: (args) => { if (args.text === "c") throw new Error("helper stopped"); return true; } } });
  await assert.rejects(failing.driver.type("abc"), (error) => error.sent === 2 && error.uncertain === true);
});

test("bringing one of several same-titled windows forward names its place among them", async () => {
  const { driver, helper } = macDriver();
  await driver.windows();
  await driver.requestActivation(77, () => true);
  assert.deepEqual(helper.calls.at(-1), ["raise", { pid: 300, title: "Mail", index: 1 }]);
  await driver.requestActivation(76, () => true);
  assert.deepEqual(helper.calls.at(-1), ["raise", { pid: 300, title: "Mail", index: 0 }]);
});

test("the helper speaks ASCII JSON lines, fails pending requests when it stops and starts again", async () => {
  const started = [];
  const run = (command, args) => {
    const child = new EventEmitter();
    child.stdin = new PassThrough();
    child.stdout = new PassThrough();
    child.written = "";
    child.stdin.on("data", (chunk) => { child.written += chunk; });
    child.kill = () => child.emit("exit");
    started.push({ command, args, child });
    return child;
  };
  const helper = macHelper({ run, file: path.join(__dirname, "..", "computer-macos-helper.js"), timeoutMs: 1000 });
  const reply = helper.call("character", { text: "é" });
  const [{ command, args, child }] = started;
  assert.equal(command, "/usr/bin/osascript");
  assert.deepEqual(args.slice(0, 3), ["-l", "JavaScript", "-e"]);
  assert.match(args[3], /CGWindowListCopyWindowInfo/);
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(child.written, "[\"character\",[{\"text\":\"\\u00e9\"}]]\n");
  child.stdout.write("{\"result\":true}\n");
  assert.equal(await reply, true);
  const refused = helper.call("raise", {});
  child.stdout.write("{\"failed\":\"no such app\"}\n");
  await assert.rejects(refused, /macOS refused the request: no such app/);
  const lost = helper.call("windows");
  child.emit("exit");
  await assert.rejects(lost, /helper stopped/);
  void helper.call("windows").catch(() => {});
  assert.equal(started.length, 2, "the next request starts a new helper");
  helper.close();
});

test("open_app finds installed app bundles and opens one with open -a, nothing else", async () => {
  const folders = {
    "/Applications": ["Firefox.app", "notes.txt"],
    "/System/Applications/Utilities": ["Terminal.app"],
  };
  const fileSystem = {
    readdirSync: (folder) => { if (!folders[folder]) throw new Error("ENOENT"); return folders[folder]; },
    readFileSync: (file) => {
      if (file === "/Applications/Firefox.app/Contents/Info.plist") {
        return "<plist><dict><key>CFBundleIdentifier</key>\n<string>org.mozilla.firefox</string><key>CFBundleExecutable</key><string>firefox</string></dict></plist>";
      }
      throw new Error("binary plist");
    },
  };
  const ran = [];
  const apps = macApps({ home: "/Users/me", fileSystem, run: async (command, args) => { ran.push([command, ...args]); } });
  const [firefox] = apps.find("firefox", true);
  assert.deepEqual(firefox, { id: "org.mozilla.firefox", name: "Firefox", startupClass: "org.mozilla.firefox", file: "/Applications/Firefox.app", exec: "/Applications/Firefox.app", program: "firefox" });
  assert.equal(apps.find("org.mozilla.firefox", true)[0].name, "Firefox");
  assert.deepEqual(apps.named("Go to YouTube in Firefox"), [firefox]);
  const [terminal] = apps.find("Terminal", true);
  assert.equal(deniedKind({ app: terminal.name, appInstance: terminal.startupClass, desktopFile: terminal.id, programs: [terminal.program] }), "terminal");
  assert.deepEqual(apps.find("../evil"), []);
  assert.equal(await apps.launch(firefox, () => true), true);
  assert.deepEqual(ran, [["/usr/bin/open", "-a", "/Applications/Firefox.app"]]);
  assert.equal(await apps.launch(firefox, () => false), false);
});

// The controller with a Mac stand-in: cmd is the shortcut key, so the paste, copy and
// system-shortcut checks read it the way they read ctrl on Linux.
function macControl() {
  const input = [];
  const asked = [];
  let control;
  const driver = {
    kind: "macos",
    clipboard: 7,
    point: { x: 10, y: 10 },
    list: [{ id: 2, app: "Firefox", appInstance: "org.mozilla.firefox", title: "Mail", pid: 300, x: 0, y: 0, width: 1500, height: 1000, focused: true }],
    async windows() { return driver.list; },
    async screen() { return { width: 2880, height: 1800 }; },
    async capture(rect = { width: 2880, height: 1800 }) { return { width: rect.width, height: rect.height, data: Buffer.alloc(rect.width * rect.height * 4, 0xff) }; },
    async pointer() { return driver.point; },
    async move(x, y) { driver.point = { x, y }; input.push(["move", x, y]); },
    async button(button, down) { input.push(["button", button, down]); },
    async keys(keys) { input.push(["keys", keys]); if (/^cmd\+c$/.test(keys)) driver.clipboard = 8; },
    async type(text) { input.push(["type", text]); return [...text].length; },
    async clipboardOwner() { return driver.clipboard; },
  };
  const overlay = {
    state(view) {
      for (const approval of view.approvals || []) {
        if (asked.some((item) => item.id === approval.id)) continue;
        asked.push(approval);
        queueMicrotask(() => control.answer(approval.id, "allow"));
      }
    },
    mark() {},
    async hideMarks() {},
  };
  control = createComputerControl({
    driver, overlay, ownPid: 4242, programNames: () => ["firefox"],
    encode: () => ({ data: "eA==", mimeType: "image/jpeg" }),
  });
  const act = (actions) => control.handle({ action: "act", agent: OWNER, label: "Rem", actions, screenshot: false });
  return { control, driver, input, asked, act };
}

test("on macOS, cmd shortcuts are checked as ctrl ones and system shortcuts are refused", async () => {
  const { control, input, asked, act } = macControl();
  const seen = await control.handle({ action: "observe", agent: OWNER, label: "Rem" });
  assert.equal(seen.result.driver, "macos");
  assert.match(seen.result.note, /cmd where Linux uses ctrl/);
  await act([{ type: "click", x: 300, y: 300, intent: "focus the page" }]);
  for (const keys of ["cmd+space", "cmd+tab", "cmd+option+esc", "ctrl+cmd+q", "cmd+shift+q", "cmd+shift+4", "ctrl+left", "ctrl+space"]) {
    const refused = await act([{ type: "key", keys, intent: "switch" }]);
    assert.equal(refused.result.done, 0, keys);
    assert.match(refused.result.stopped, /macOS system shortcuts|desktop-wide shortcuts/, keys);
  }
  // Developer tools in a browser: cmd+option+i reads as ctrl+alt+i, a desktop shortcut on Linux.
  assert.match((await act([{ type: "key", keys: "cmd+option+i", intent: "inspect" }])).result.stopped, /shortcuts/);
  assert.match((await act([{ type: "key", keys: "cmd+u", intent: "source" }])).result.stopped, /developer tools/);
  assert.equal(input.some(([kind]) => kind === "keys"), false);

  // cmd+v asks before pasting what the user copied; after Rem's own cmd+c it doesn't.
  const before = asked.length;
  assert.equal((await act([{ type: "key", keys: "cmd+v", intent: "paste" }])).result.done, 1);
  assert.equal(asked.at(-1).text, "Rem wants to paste what you copied into Firefox");
  assert.equal(asked.length, before + 1);
  await act([{ type: "key", keys: "cmd+c", intent: "copy" }]);
  const after = asked.length;
  assert.equal((await act([{ type: "key", keys: "cmd+v", intent: "paste" }])).result.done, 1);
  assert.equal(asked.length, after, "Rem's own copy pastes without asking");
  assert.deepEqual(input.filter(([kind]) => kind === "keys").map(([, keys]) => keys), ["cmd+v", "cmd+c", "cmd+v"], "the keys sent are the ones Rem asked for");
});
