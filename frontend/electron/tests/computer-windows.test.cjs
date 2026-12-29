// RT Computer Use on Windows (computer-windows.cjs): the driver with a stand-in for its
// helper program, the helper's reply stream, building the helper, Start menu apps, the
// overlay's per-monitor pixels and the rules for windows Rem may not touch.
require("./test-tmp.cjs");
const test = require("node:test");
const assert = require("node:assert/strict");
const { execFileSync, spawnSync } = require("node:child_process");
const { EventEmitter } = require("node:events");
const fs = require("node:fs");
const path = require("node:path");
const { PassThrough } = require("node:stream");
const { tempFolder } = require("./temp-folder.cjs");
const { VIRTUAL_KEYS, buildHelper, createWindowsDriver, startHelper, windowFrom, windowsPixels } = require("../computer-windows.cjs");
const { windowsApps } = require("../computer-apps.cjs");
const { createComputerControl, deniedKind } = require("../computer-control.cjs");
const { drawingScenes } = require("../computer-annotations.cjs");
const { createOverlay } = require("../computer-desktop.cjs");
const { KeyboardRefusal } = require("../computer-x11.cjs");

// A second monitor left of the primary one: Windows' desktop starts at -1920,0.
const DESKTOP = { x: -1920, y: 0, width: 4480, height: 1440 };

// What the helper would answer, in its own physical screen coordinates.
function fakeHelper({ layout = {}, windows = null, refuseKeys = false } = {}) {
  const calls = [];
  const state = { pointer: { x: 100, y: 200 }, foreground: 30, clipboard: 7 };
  const helper = {
    calls,
    state,
    closed: false,
    windows: windows || [
      // Top of the stack first, as EnumWindows lists them.
      { id: 30, pid: 300, title: "Inbox", cls: "MozillaWindowClass", exe: "C:\\Program Files\\Mozilla Firefox\\firefox.exe", aumid: "", elevated: false, popup: false, x: -1900, y: 10, width: 1000, height: 800 },
      { id: 20, pid: 200, title: "Administrator: Windows PowerShell", cls: "ConsoleWindowClass", exe: "", aumid: "", elevated: true, popup: false, x: 0, y: 0, width: 800, height: 600 },
      { id: 10, pid: 100, title: "Calculator", cls: "ApplicationFrameWindow", exe: "C:\\Program Files\\WindowsApps\\Microsoft.WindowsCalculator\\CalculatorApp.exe", aumid: "Microsoft.WindowsCalculator_8wekyb3d8bbwe!App", elevated: false, popup: false, x: 1000, y: 100, width: 400, height: 600 },
    ],
    async call(op, ...args) {
      calls.push([op, ...args]);
      switch (op) {
        case "hello": return { ok: true };
        case "screen": return { ok: true, ...DESKTOP };
        case "pointer": return { ok: true, ...state.pointer };
        case "move": state.pointer = { x: args[0], y: args[1] }; return { ok: true, sent: true };
        case "moveBy": case "button": case "unicode": return { ok: true, sent: true };
        case "key": return { ok: true, sent: !refuseKeys };
        case "layoutKey": return { ok: true, vk: 0, ...layout[String.fromCharCode(args[0])] };
        case "windows": return { ok: true, foreground: state.foreground, windows: helper.windows };
        case "window": return { ok: true, foreground: state.foreground, window: helper.windows.find((window) => window.id === args[0]) || null };
        case "foreground": return { ok: true, foreground: state.foreground };
        case "activate": state.foreground = args[0]; return { ok: true, foreground: args[0] };
        case "clipboard": return { ok: true, sequence: state.clipboard };
        case "keysUp": return { ok: true, up: true };
        case "watch": return { ok: true };
        case "capture": case "printwindow": {
          const [width, height] = op === "capture" ? args.slice(2) : args.slice(3);
          return { ok: true, width, height, data: Buffer.alloc(width * height * 4, 0x80) };
        }
        default: throw new Error(`unexpected ${op}`);
      }
    },
    close() { helper.closed = true; },
  };
  return helper;
}

function driverWith(helper) {
  let events = null;
  const driver = createWindowsDriver({ open: (onEvent) => { events = onEvent; return helper; } });
  return { driver, emit: (message) => events(message) };
}

const always = () => true;
const keyCalls = (helper) => helper.calls.filter(([op]) => op === "key").map(([, vk, down]) => [vk, down]);

test("positions start at the desktop's top-left corner even when a monitor sits left of the primary one", async () => {
  const helper = fakeHelper();
  const { driver } = driverWith(helper);
  assert.deepEqual(await driver.screen(), { width: 4480, height: 1440 });
  assert.deepEqual(driver.offset, { x: -1920, y: 0 });
  // The pointer at Windows' 100,200 is 2020,200 from the desktop's corner.
  assert.deepEqual(await driver.pointer(), { x: 2020, y: 200 });
  assert.equal(await driver.move(5, 6, always), true);
  assert.deepEqual(helper.calls.at(-1), ["move", -1915, 6]);
  const region = await driver.capture({ x: 10, y: 20, width: 3, height: 2 });
  assert.deepEqual(helper.calls.at(-1), ["capture", -1910, 20, 3, 2]);
  assert.equal(region.data.length, 3 * 2 * 4);
  const whole = await driver.capture();
  assert.deepEqual([whole.width, whole.height], [4480, 1440]);
  assert.deepEqual(helper.calls.at(-1), ["capture", -1920, 0, 4480, 1440]);
});

test("windows come bottom first with their program, Store app ID, focus and administrator flag", async () => {
  const { driver } = driverWith(fakeHelper());
  await driver.screen();
  const windows = await driver.windows();
  assert.deepEqual(windows.map((window) => [window.id, window.app, window.appInstance, window.programs, window.focused, window.elevated, window.x]), [
    [10, "CalculatorApp", "ApplicationFrameWindow", ["calculatorapp"], false, false, 2920],
    [20, "ConsoleWindowClass", "ConsoleWindowClass", [], false, true, 1920],
    [30, "firefox", "MozillaWindowClass", ["firefox"], true, false, 20],
  ]);
  assert.equal(windows[0].desktopFile, "Microsoft.WindowsCalculator_8wekyb3d8bbwe!App");
  assert.equal(windows[2].focusedByManager, true);
});

test("a window running as administrator, a console and Windows' own tools are never Rem's", () => {
  const offset = { x: 0, y: 0 };
  const raw = { id: 1, pid: 2, title: "", cls: "Chrome_WidgetWin_1", aumid: "", popup: false, x: 0, y: 0, width: 10, height: 10 };
  const kind = (fields) => deniedKind(windowFrom({ ...raw, ...fields }, offset, 0));
  assert.equal(kind({ exe: "C:\\Windows\\regedit.exe", elevated: true }), "elevated");
  assert.equal(kind({ exe: "C:\\Program Files\\WindowsApps\\Microsoft.WindowsTerminal\\WindowsTerminal.exe" }), "terminal");
  assert.equal(kind({ exe: "", cls: "ConsoleWindowClass" }), "terminal");
  assert.equal(kind({ exe: "C:\\Program Files\\Git\\usr\\bin\\mintty.exe" }), "terminal");
  assert.equal(kind({ exe: "C:\\Windows\\explorer.exe", cls: "Shell_TrayWnd" }), "files");
  assert.equal(kind({ exe: "C:\\Windows\\System32\\Taskmgr.exe" }), "settings");
  assert.equal(kind({ exe: "C:\\Windows\\System32\\CredentialUIBroker.exe" }), "secret-prompt");
  assert.equal(kind({ exe: "C:\\Windows\\System32\\mstsc.exe" }), "remote");
  assert.equal(kind({ exe: "C:\\Program Files\\Microsoft Visual Studio\\Common7\\IDE\\devenv.exe" }), "editor");
  assert.equal(kind({ exe: "C:\\Program Files\\Mozilla Firefox\\firefox.exe" }), "");
});

test("the controller refuses a window running as administrator and hides its title, with the driver's own program names", async () => {
  const helper = fakeHelper();
  const { driver } = driverWith(helper);
  const overlay = { state() {}, mark() {}, async hideMarks() {} };
  const control = createComputerControl({
    driver, overlay, encode: () => ({ data: "eA==", mimeType: "image/jpeg" }),
    // /proc says nothing on Windows: the names must come from the driver.
    programNames: () => [],
  });
  const seen = await control.handle({ action: "observe", agent: "a".repeat(32), label: "Rem" });
  // Listed top first.
  assert.deepEqual(seen.result.windows.map((window) => [window.app, window.title, window.controllable]), [
    ["firefox", "Inbox", true],
    ["a window running as administrator", "(hidden)", false],
    ["CalculatorApp", "Calculator", true],
  ]);
  const { width } = seen.result.screen;
  const scale = width / 4480;
  const refused = await control.handle({
    action: "act", agent: "a".repeat(32), label: "Rem", screenshot: false,
    actions: [{ type: "click", x: Math.round(2000 * scale), y: Math.round(100 * scale), intent: "run a command" }],
  });
  assert.equal(refused.result.done, 0);
  assert.match(refused.result.stopped, /doesn't control a window running as administrator/);
  assert.equal(helper.calls.some(([op]) => op === "button"), false);
  control.stop("quit");
});

test("shortcuts press in order and release in reverse; a Shift character gets Shift; AltGr characters are refused before any key", async () => {
  const helper = fakeHelper({ layout: { t: { vk: 0x54 }, "!": { vk: 0x31, shift: true }, "@": { vk: 0x51, other: true } } });
  const { driver } = driverWith(helper);
  assert.equal(await driver.keys("ctrl+shift+t", always), true);
  assert.deepEqual(keyCalls(helper), [[0x11, 1], [0x10, 1], [0x54, 1], [0x54, 0], [0x10, 0], [0x11, 0]]);
  helper.calls.length = 0;
  await driver.keys("!", always);
  assert.deepEqual(keyCalls(helper), [[0x10, 1], [0x31, 1], [0x31, 0], [0x10, 0]]);
  helper.calls.length = 0;
  await driver.keys("kp_enter", always);
  assert.deepEqual(keyCalls(helper), [[0x10d, 1], [0x10d, 0]], "Return on the number pad keeps its own code");
  helper.calls.length = 0;
  await assert.rejects(driver.keys("ctrl+@", always), KeyboardRefusal);
  await assert.rejects(driver.keys("ctrl+nosuchkey", always), KeyboardRefusal);
  await assert.rejects(driver.press("!", true, always), KeyboardRefusal);
  assert.deepEqual(keyCalls(helper), []);
  // F1 to F24 and the arrows have their own virtual keys.
  assert.equal(VIRTUAL_KEYS.get(0xffbe), 0x70);
  assert.equal(VIRTUAL_KEYS.get(0xffbe + 23), 0x87);
  assert.equal(VIRTUAL_KEYS.get(0xff51), 0x25);
});

test("Windows releases the key it held even if the keyboard layout changes", async () => {
  const layout = { w: { vk: 0x57 } };
  const helper = fakeHelper({ layout });
  const { driver } = driverWith(helper);
  await driver.press("w", true, always);
  layout.w.vk = 0x5a;
  await driver.press("w", false);
  await driver.press("w", true, always);
  await driver.press("w", false);
  assert.deepEqual(keyCalls(helper), [[0x57, 1], [0x57, 0], [0x5a, 1], [0x5a, 0]]);
});

test("Windows releases the original scan code when a layout moves the same virtual key", async (t) => {
  const cwd = tempFolder("windows-keys-", t);
  const options = { cwd, encoding: "utf8", windowsHide: true, timeout: 60000 };
  // Compile the real Key and ReleaseAll paths. Replace the native calls so this
  // never sends input or depends on the keyboard layouts installed on the host.
  const source = fs.readFileSync(path.join(__dirname, "../computer-windows.cs"), "utf8")
    .replace("static IntPtr ForegroundLayout()", "static IntPtr RealLayout()")
    .replace("extern uint MapVirtualKeyEx(", "extern uint RealMap(")
    .replace("extern uint SendInput(", "extern uint RealSend(")
    .replace("static void Main()", `
    static int scan;
    static IntPtr ForegroundLayout() { return new IntPtr(scan); }
    static uint MapVirtualKeyEx(uint vk, uint type, IntPtr layout) { return (uint)layout.ToInt32(); }
    static uint SendInput(uint count, INPUT[] inputs, int size) {
        KEYBDINPUT key = inputs[0].u.ki;
        Console.WriteLine("{0:X2} {1:X2} {2}", key.wVk, key.wScan, key.dwFlags);
        return count;
    }
    static void Main() {
        scan = 0x11;
        Key(0x57, true);
        scan = 0x2C;
        Key(0x57, false);
        Key(0x57, true);
        scan = 0x11;
        ReleaseAll();
        ReleaseAll();
    }
    static void RealMain()`);
  fs.writeFileSync(path.join(cwd, "keys.cs"), source);
  let output;
  if (process.platform === "win32") {
    const program = await buildHelper({ folder: cwd, source: path.join(cwd, "keys.cs") });
    output = execFileSync(program, [], options);
  } else {
    const build = spawnSync("mcs", ["-langversion:5", "keys.cs"], options);
    if (build.error?.code === "ENOENT") return t.skip("The Windows helper needs .NET Framework or Mono.");
    if (build.error) throw build.error;
    assert.equal(build.status, 0, build.stderr || build.stdout);
    output = execFileSync("mono", ["keys.exe"], options);
  }
  assert.deepEqual(output.trim().split(/\r?\n/), ["57 11 0", "57 11 2", "57 2C 0", "57 2C 2"]);
});

test("a stop part way through a shortcut releases what went down and reports it incomplete", async () => {
  const helper = fakeHelper({ layout: { a: { vk: 0x41 } } });
  const { driver } = driverWith(helper);
  let presses = 0;
  const active = () => presses++ < 1;
  assert.equal(await driver.keys("ctrl+a", active), false);
  assert.deepEqual(keyCalls(helper), [[0x11, 1], [0x11, 0]]);
});

test("a hold keeps every key down until it settles, and a refused key still releases the rest", async () => {
  const helper = fakeHelper({ layout: { w: { vk: 0x57 } } });
  const { driver } = driverWith(helper);
  let during = null;
  await driver.keys("shift+w", always, async () => { during = keyCalls(helper).length; });
  assert.equal(during, 2);
  assert.deepEqual(keyCalls(helper).slice(2), [[0x57, 0], [0x10, 0]]);

  const refusing = fakeHelper({ refuseKeys: true });
  const second = driverWith(refusing).driver;
  await assert.rejects(second.keys("ctrl", always), /refused keyboard input/);
  assert.deepEqual(keyCalls(refusing), [[0x11, 1], [0x11, 0]]);
});

test("text goes as Unicode characters with Enter and Tab as keys, counting CRLF as two", async () => {
  const helper = fakeHelper();
  const { driver } = driverWith(helper);
  assert.equal(await driver.type("é\r\n😀\tb", null, always), 6);
  assert.deepEqual(helper.calls.filter(([op]) => op === "unicode" || op === "key").map((call) => call.slice(1).join(",")), [
    "00e9", "13,1", "13,0", "d83dde00", "9,1", "9,0", "0062",
  ]);
  const aborted = new AbortController();
  aborted.abort();
  assert.equal(await driver.type("abc", aborted.signal, always), 0);
});

test("focus checks read the foreground window on both sides, and activation goes through the helper", async () => {
  const helper = fakeHelper();
  const { driver } = driverWith(helper);
  await driver.screen();
  assert.equal(await driver.activeWindowId(), 30);
  assert.equal((await driver.focusedWindow(30, always)).app, "firefox");
  assert.deepEqual(await driver.focusedWindow(10, always), { targetChanged: true });
  await driver.requestActivation(10, () => false);
  assert.equal(helper.calls.some(([op]) => op === "activate"), false, "a turn that ended sends nothing");
  await driver.requestActivation(10, always);
  assert.equal(await driver.activeWindowId(), 10);
  assert.equal(await driver.clipboardOwner(), 7);
  assert.equal(await driver.compositing(), true);
});

test("the screen version changes when the desktop changes, whether read or announced", async () => {
  const helper = fakeHelper();
  const { driver, emit } = driverWith(helper);
  await driver.screen();
  const first = driver.screenVersion;
  await driver.screen();
  assert.equal(driver.screenVersion, first);
  emit({ event: "display" });
  assert.notEqual(driver.screenVersion, first);
  const second = driver.screenVersion;
  helper.call = ((call) => async (op, ...args) => (op === "screen" ? { ok: true, ...DESKTOP, width: 1920 } : call(op, ...args)))(helper.call);
  await driver.screen();
  assert.notEqual(driver.screenVersion, second);
});

test("the input watch counts Rem's own input and passes on the user's, never which key", async () => {
  const helper = fakeHelper();
  const { driver, emit } = driverWith(helper);
  const seen = [];
  const watch = await driver.watchInput((event) => seen.push(event));
  const waiting = watch.seenOwn(0, 1000);
  emit({ event: "input", source: "own", kind: "motion", dx: 4, dy: 0 });
  assert.equal(await waiting, true);
  emit({ event: "input", source: "device", kind: "motion", dx: 3, dy: -2 });
  emit({ event: "input", source: "device", kind: "key", press: true });
  emit({ event: "input", source: "device", kind: "motion", absolute: true, dx: 1000, dy: 1000 });
  emit({ event: "input", source: "device", kind: "motion", absolute: true, dx: 1010, dy: 995 });
  assert.deepEqual(seen, [{ kind: "motion", dx: 3, dy: -2 }, { kind: "key", press: true }, { kind: "motion", dx: 10, dy: -5 }]);
  watch.stop();
  emit({ event: "input", source: "device", kind: "key", press: true });
  assert.equal(seen.length, 3);
  assert.deepEqual(helper.calls.filter(([op]) => op === "watch"), [["watch", 1], ["watch", 0]]);
});

test("the helper's replies are read across chunks, with pixels right after their line and events between replies", async () => {
  const child = new EventEmitter();
  child.stdout = new PassThrough();
  child.stdin = new PassThrough();
  child.kill = () => {};
  const events = [];
  const helper = startHelper("helper.exe", { spawn: () => child, onEvent: (event) => events.push(event) });
  const written = [];
  child.stdin.on("data", (chunk) => written.push(String(chunk)));
  const capture = helper.call("capture", 0, 0, 1, 2);
  const failed = helper.call("activate", 5);
  await new Promise((resolve) => setImmediate(resolve));
  assert.deepEqual(written.join("").split("\n").filter(Boolean), ["1\tcapture\t0\t0\t1\t2", "2\tactivate\t5"]);
  const header = Buffer.from('{"id":"1","ok":true,"width":1,"height":2,"bytes":8}\n');
  child.stdout.write(header.subarray(0, 20));
  child.stdout.write(Buffer.concat([header.subarray(20), Buffer.from([1, 2, 3])]));
  child.stdout.write(Buffer.concat([Buffer.from([4, 5, 6, 7, 8]), Buffer.from('{"event":"display"}\n')]));
  child.stdout.write('{"id":"2","ok":false,"error":"The window closed."}\n');
  const image = await capture;
  assert.deepEqual([image.width, image.height, [...image.data]], [1, 2, [1, 2, 3, 4, 5, 6, 7, 8]]);
  await assert.rejects(failed, /The window closed/);
  assert.deepEqual(events, [{ event: "display" }]);
  const pending = helper.call("pointer");
  child.emit("exit", 1);
  await assert.rejects(pending, /helper stopped/);
  assert.equal(helper.closed, true);
});

test("a fragmented screenshot never copies the growing frame again for each chunk", async (t) => {
  const child = new EventEmitter();
  child.stdout = new EventEmitter();
  child.stdin = new PassThrough();
  child.kill = () => {};
  const helper = startHelper("helper.exe", { spawn: () => child });
  t.after(() => helper.close());
  const capture = helper.call("capture", 0, 0, 256, 256);
  const bytes = 256 * 256 * 4;
  child.stdout.emit("data", Buffer.from(JSON.stringify({ id: "1", ok: true, width: 256, height: 256, bytes }) + "\n"));
  // Count bytes instead of timing the machine running the test.
  const concat = Buffer.concat;
  let copied = 0;
  const counter = t.mock.method(Buffer, "concat", (...args) => {
    const joined = concat(...args);
    copied += joined.length;
    return joined;
  });
  for (let i = 0; i < 64; i++) child.stdout.emit("data", Buffer.alloc(bytes / 64, i));
  counter.mock.restore();
  const image = await capture;
  assert.equal(image.data.length, bytes);
  assert.equal(image.data.at(-1), 63);
  assert.ok(copied <= bytes, `joined ${copied} bytes for a ${bytes}-byte screenshot`);
});

test("a Windows helper that fails to start or finishes starting after shutdown closes", async () => {
  for (const failed of [true, false]) {
    const helper = fakeHelper();
    const { driver } = driverWith(helper);
    helper.call = async (op) => {
      assert.equal(op, "hello");
      if (failed) throw new Error("No hello");
      driver.close();
      return { ok: true };
    };
    await assert.rejects(driver.screen(), failed ? /No hello/ : /stopped/);
    assert.equal(helper.closed, true);
    assert.equal(driver.screenVersion, null);
  }
});

test("a failed Windows input watch leaves no listener for later sessions", async () => {
  const helper = fakeHelper();
  const { driver, emit } = driverWith(helper);
  const call = helper.call;
  helper.call = async (op, ...args) => {
    if (op === "watch" && args[0]) throw new Error("No raw input");
    return call(op, ...args);
  };
  const seen = [];
  await assert.rejects(driver.watchInput(event => seen.push(event)), /No raw input/);
  helper.call = call;
  const watch = await driver.watchInput(() => {});
  emit({ event: "input", source: "device", kind: "key" });
  watch.stop();
  assert.deepEqual(seen, []);
  assert.deepEqual(helper.calls.at(-1), ["watch", 0]);
});

test("the helper is built once per version with Windows' own compiler, and a missing compiler says what to turn on", async () => {
  const files = new Map([[path.join("src", "computer-windows.cs"), Buffer.from("class A {}")]]);
  const fileSystem = {
    readFileSync: (file) => files.get(file),
    existsSync: (file) => files.has(file),
    mkdirSync() {},
    writeFileSync: (file, data) => files.set(file, data),
    rmSync: (file) => files.delete(file),
  };
  const writeAtomic = (file, data) => files.set(file, data);
  const source = path.join("src", "computer-windows.cs");
  const windir = "WIN";
  const compiler = path.join(windir, "Microsoft.NET", "Framework64", "v4.0.30319", "csc.exe");
  await assert.rejects(buildHelper({ folder: "out", windir, fileSystem, source, writeAtomic, run() { throw new Error("no"); } }), /Turn on \.NET Framework 4\.8/);
  files.set(compiler, Buffer.from(""));
  const runs = [];
  const run = (program, args, options, done) => {
    runs.push(program);
    assert.equal(options.windowsHide, true);
    files.set(args.find((arg) => arg.startsWith("/out:")).slice(5), Buffer.from("MZ"));
    done(null, "");
  };
  const exe = await buildHelper({ folder: "out", windir, fileSystem, source, run, writeAtomic });
  assert.match(path.basename(exe), /^rt-computer-use-[0-9a-f]{16}\.exe$/);
  assert.equal(await buildHelper({ folder: "out", windir, fileSystem, source, run, writeAtomic }), exe);
  assert.deepEqual(runs, [compiler]);
  files.set(source, Buffer.from("class B {}"));
  const failing = (program, args, options, done) => done(new Error("exit 1"), "helper.cs(3,1): error CS1002: ; expected\n");
  await assert.rejects(buildHelper({ folder: "out", windir, fileSystem, source, run: failing, writeAtomic }), /Building it failed: helper\.cs\(3,1\): error CS1002/);
});

test("Start menu apps are found by name, ID or program and launched through shell:AppsFolder", async () => {
  const launched = [];
  const apps = windowsApps({
    env: { SystemRoot: "C:\\Windows" },
    list: async () => [
      { Name: "Calculator", AppID: "Microsoft.WindowsCalculator_8wekyb3d8bbwe!App" },
      { Name: "Notepad++", AppID: "{6D809377-6AF0-444B-8957-A3773F02200E}\\Notepad++\\notepad++.exe" },
      { Name: "Windows PowerShell", AppID: "{D65231B0-B2F1-4857-A4CE-A8E7C6EA7D27}\\WindowsPowerShell\\v1.0\\powershell.exe" },
    ],
    launcher: async (program, args, options) => { launched.push([program, ...args, options.anyExit]); },
  });
  await apps.refresh();
  const [calculator] = apps.find("calculator", true);
  assert.equal(calculator.id, "Microsoft.WindowsCalculator_8wekyb3d8bbwe!App");
  assert.equal(apps.find("notepad++", true)[0].program, "notepad++");
  const [shell] = apps.find("Windows PowerShell", true);
  assert.equal(shell.shellLaunch, true);
  assert.equal(deniedKind({ app: shell.name, appInstance: shell.startupClass, desktopFile: shell.id, programs: [shell.program] }), "terminal");
  assert.equal(await apps.launch(calculator, () => false), false);
  assert.equal(await apps.launch(calculator, always), true);
  assert.deepEqual(launched, [["C:\\Windows\\explorer.exe", "shell:AppsFolder\\Microsoft.WindowsCalculator_8wekyb3d8bbwe!App", true]]);
  await assert.rejects(apps.launch({ ...calculator, name: "Other" }, always), /changed/);
});

// Two monitors: the primary at 150% from 0,0 (3840x2160 pixels), and one at 100% to its
// right. Windows' screenToDipPoint knows each monitor's own scale.
function mixedScreen() {
  const displays = [
    { id: 1, scaleFactor: 1.5, bounds: { x: 0, y: 0, width: 2560, height: 1440 }, workArea: { x: 0, y: 0, width: 2560, height: 1400 } },
    { id: 2, scaleFactor: 1, bounds: { x: 2560, y: 0, width: 1920, height: 1080 }, workArea: { x: 2560, y: 0, width: 1920, height: 1080 } },
  ];
  return {
    getPrimaryDisplay: () => displays[0],
    getAllDisplays: () => displays,
    getDisplayNearestPoint: (point) => displays.find((display) => point.x >= display.bounds.x && point.x < display.bounds.x + display.bounds.width) ?? displays[0],
    screenToDipPoint: (point) => (point.x < 3840 ? { x: point.x / 1.5, y: point.y / 1.5 } : { x: 2560 + (point.x - 3840), y: point.y }),
  };
}

test("on Windows each monitor's own scale places drawings and marks, not the primary's", async () => {
  const screen = mixedScreen();
  const pixels = windowsPixels(screen, { offset: { x: 0, y: 0 } });
  assert.deepEqual(pixels.toDip({ x: 3000, y: 300 }), { x: 2000, y: 200 });
  assert.equal(pixels.scaleAt({ x: 3000, y: 300 }), 1.5);
  assert.deepEqual(pixels.toDip({ x: 4000, y: 300 }), { x: 2720, y: 300 });
  assert.equal(pixels.scaleAt({ x: 4000, y: 300 }), 1);
  // A box on the second monitor keeps its size: 100 pixels are 100 DIPs there.
  const [scene] = drawingScenes(screen, [{ type: "box", x: 4000, y: 300, width: 100, height: 50 }], null, pixels);
  assert.equal(scene.display, 2);
  assert.deepEqual([scene.items[0].x, scene.items[0].y, scene.items[0].width, scene.items[0].height], [160, 300, 100, 50]);
  // Without the Windows mapping the primary's 1.5 would have shrunk it to two thirds.
  assert.equal(Math.round(drawingScenes(screen, [{ type: "box", x: 4000, y: 300, width: 100, height: 50 }])[0].items[0].width), 67);

  const windows = [];
  class BrowserWindow extends EventEmitter {
    constructor(options) {
      super();
      this.options = options;
      this.bounds = { x: 0, y: 0, width: options.width, height: options.height };
      this.webContents = Object.assign(new EventEmitter(), { send() {}, isLoading: () => false, setWindowOpenHandler() {} });
      windows.push(this);
    }
    setAlwaysOnTop() {} setVisibleOnAllWorkspaces() {} setIgnoreMouseEvents() {} loadFile() { return Promise.resolve(); }
    isDestroyed() { return false; } isVisible() { return false; } showInactive() {} hide() {} destroy() {} moveTop() {}
    setBounds(bounds) { this.bounds = bounds; } getBounds() { return this.bounds; }
  }
  const ipcMain = { on() {}, removeListener() {} };
  const overlay = createOverlay({ BrowserWindow, screen, ipcMain, onAction() {}, shape: false, pixels });
  overlay.mark({ kind: "circle", x: 4000, y: 300, label: "" });
  const mark = windows.find((window) => window.options.title === "RT Computer Use mark");
  // The ring's centre is at the point's DIPs on the second monitor.
  assert.equal(mark.bounds.x + 36, 2720);
  assert.equal(mark.bounds.y + 36, 300);
  overlay.close();
});
