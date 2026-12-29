// RT Computer Use's controller on each desktop it supports, through the real macOS and
// Windows drivers with stand-ins for their helpers and for Electron. The same request
// must work, or be refused for the same reason, wherever Rem runs. No Mac or Windows
// computer is needed: these check what the drivers ask the system to do.
require("./test-tmp.cjs");
const test = require("node:test");
const assert = require("node:assert/strict");
const { EventEmitter } = require("node:events");
const { createComputerControl, deniedKind } = require("../computer-control.cjs");
const { desktopDriver } = require("../computer-desktop.cjs");
const { createMacDriver } = require("../computer-macos.cjs");
const { createWindowsDriver } = require("../computer-windows.cjs");

const OWNER = "a".repeat(32);

const FIREFOX_APP = { bundle: "org.mozilla.firefox", executable: "/Applications/Firefox.app/Contents/MacOS/firefox", name: "Firefox" };

// One 1x display; the pointer follows the helper's mouse events, as macOS's does. [app] is
// the app in front, with one window of [size]. [above] lists windows over it, of [apps].
function macDesktop({ fail = {}, app = FIREFOX_APP, apps = {}, above = [], front = 300, size = { width: 1600, height: 1000 } } = {}) {
  const screen = new EventEmitter();
  const display = { id: 1, bounds: { x: 0, y: 0, width: 1600, height: 1000 }, scaleFactor: 1 };
  let cursor = { x: 5, y: 5 };
  screen.getAllDisplays = () => [display];
  screen.getPrimaryDisplay = () => display;
  screen.getCursorScreenPoint = () => cursor;
  const calls = [];
  const helper = {
    running: true,
    async call(op, args = {}) {
      calls.push([op, args]);
      if (fail[op]?.(args)) throw new Error(`${op} acknowledgement lost`);
      switch (op) {
        case "windows": return {
          front,
          apps: { 300: app, ...apps },
          windows: [...above, { id: 76, pid: 300, owner: app.name, title: "Mail", layer: 0, alpha: 1, sharing: 1, x: 0, y: 0, ...size }],
        };
        case "mouse": cursor = { x: args.x, y: args.y }; return true;
        case "layout": return "com.apple.keylayout.US";
        case "pasteboard": return 3;
        case "keysUp": return true;
        default: return true;
      }
    },
    close() {},
  };
  const picture = (size) => ({
    getSize: () => size, isEmpty: () => false, resize: (next) => picture(next),
    toBitmap: () => Buffer.alloc(size.width * size.height * 4, 0x80),
  });
  const desktopCapturer = {
    async getSources({ thumbnailSize }) { return [{ id: "screen:1:0", display_id: "1", thumbnail: picture(thumbnailSize) }]; },
  };
  const systemPreferences = { isTrustedAccessibilityClient: () => true, getMediaAccessStatus: () => "granted" };
  const driver = createMacDriver({ screen, desktopCapturer, systemPreferences, helper });
  return { driver, calls, keysSent: () => calls.filter(([op]) => op === "key").map(([, args]) => [args.code, args.down]) };
}

// Windows' helper with one monitor and [app] in front: Firefox unless named.
function windowsDesktop({ fail = {}, letters = {}, foreground = 30, app = { cls: "MozillaWindowClass", exe: "C:\\Program Files\\Mozilla Firefox\\firefox.exe" } } = {}) {
  const calls = [];
  const state = { pointer: { x: 5, y: 5 }, foreground };
  const firefox = { id: 30, pid: 300, title: "Mail", aumid: "", elevated: false, popup: false, x: 0, y: 0, width: 1600, height: 1000, ...app };
  const helper = {
    closed: false,
    async call(op, ...args) {
      calls.push([op, ...args]);
      const refused = Boolean(fail[op]?.(...args));
      switch (op) {
        case "hello": return { ok: true };
        case "screen": return { ok: true, x: 0, y: 0, width: 1600, height: 1000 };
        case "pointer": return { ok: true, ...state.pointer };
        case "move": state.pointer = { x: args[0], y: args[1] }; return { ok: true, sent: true };
        case "button": case "unicode": case "key": case "moveBy": return { ok: true, sent: !refused };
        case "layoutKey": return { ok: true, vk: letters[String.fromCharCode(args[0])] ?? String.fromCharCode(args[0]).toUpperCase().charCodeAt(0) };
        case "windows": return { ok: true, foreground: state.foreground, windows: [firefox] };
        case "window": return { ok: true, foreground: state.foreground, window: args[0] === 30 ? firefox : null };
        case "foreground": return { ok: true, foreground: state.foreground };
        case "clipboard": return { ok: true, sequence: 3 };
        case "keysUp": return { ok: true, up: true };
        case "capture": { const [, , width, height] = args; return { ok: true, width, height, data: Buffer.alloc(width * height * 4, 0x80) }; }
        default: return { ok: true };
      }
    },
    close() { helper.closed = true; },
  };
  const driver = createWindowsDriver({ open: () => helper });
  return { driver, calls, keysSent: () => calls.filter(([op]) => op === "key").map(([, vk, down]) => [vk, down]) };
}

const DESKTOPS = {
  macOS: { make: macDesktop, newTab: "cmd+t", input: "macOS" },
  Windows: { make: windowsDesktop, newTab: "ctrl+t", input: "Windows" },
};

// The bar answers every question with Allow, including the first-use mode choice.
function controlFor(driver) {
  const answered = new Set();
  let control;
  const overlay = {
    state(view) {
      for (const { id } of view.approvals || []) {
        if (answered.has(id)) continue;
        answered.add(id);
        queueMicrotask(() => control.answer(id, "allow"));
      }
    },
    mark() {},
    async hideMarks() {},
  };
  control = createComputerControl({
    driver, overlay, ownPid: 4242,
    encode: () => ({ data: "eA==", mimeType: "image/jpeg" }),
    // /proc says nothing here; each driver names programs itself, as in computer-desktop.cjs.
    programNames: typeof driver.programNames === "function" ? driver.programNames : () => [],
  });
  const act = (actions, extra = {}) => control.handle({ action: "act", agent: OWNER, label: "Rem", screenshot: false, actions, ...extra });
  return { control, act };
}

for (const [name, { make, newTab }] of Object.entries(DESKTOPS)) {
  test(`${name}: browser="firefox" finds the user's open Firefox window and sends the new-tab keys there`, async () => {
    const { driver, keysSent } = make();
    const { control, act } = controlFor(driver);
    try {
      await control.handle({ action: "observe", agent: OWNER, label: "Rem", screenshot: false });
      const { result } = await act([{ type: "key", keys: newTab, intent: "Open a new tab" }], { browser: "firefox" });
      assert.equal(result.stopped, undefined, result.stopped);
      assert.equal(result.done, 1);
      assert.ok(keysSent().length >= 4, "the modifier and the letter went down and up");
    } finally {
      control.stop("quit");
    }
  });
}

for (const [name, { make, input }] of Object.entries(DESKTOPS)) {
  test(`${name}: an interrupted type action says ${input} confirmed the characters it sent`, async () => {
    let characters = 0;
    const { driver } = make({
      fail: {
        character: () => ++characters === 2,
        unicode: () => ++characters === 2,
      },
    });
    const { control, act } = controlFor(driver);
    try {
      await control.handle({ action: "observe", agent: OWNER, label: "Rem", screenshot: false });
      await act([{ type: "click", x: 400, y: 300, intent: "Focus the page" }]);
      const { result } = await act([{ type: "type", text: "abc", intent: "Type a note" }]);
      assert.equal(result.done, 0);
      assert.match(result.stopped, new RegExp(`${input} confirmed 1 of 3 characters`));
      assert.doesNotMatch(result.stopped, /X11/);
    } finally {
      control.stop("quit");
    }
  });
}

for (const [name, { make }] of Object.entries(DESKTOPS)) {
  test(`${name}: after a lost button release Rem releases it again and goes on, since the pointer can't say which buttons are down`, async () => {
    let lose = true;
    const releases = [];
    const { driver } = make({
      fail: {
        // macOS: left button up (CGEventType 2). Windows: button 1 up.
        mouse: (args) => args.type === 2 && (releases.push("up"), lose) && !(lose = false),
        button: (button, down) => button === 1 && down === 0 && (releases.push("up"), lose) && !(lose = false),
      },
    });
    const { control, act } = controlFor(driver);
    try {
      await control.handle({ action: "observe", agent: OWNER, label: "Rem", screenshot: false });
      const first = await act([{ type: "click", x: 400, y: 300, intent: "Open the message" }]);
      assert.match(first.result.stopped, /couldn't confirm the button release/);
      const second = await act([{ type: "click", x: 420, y: 300, intent: "Open the message" }]);
      assert.equal(second.result.stopped, undefined, second.result.stopped);
      assert.equal(second.result.done, 1);
      // The lost one, the repeat before the second batch, and the second click's own.
      assert.equal(releases.length, 3);
    } finally {
      control.stop("quit");
    }
  });

  test(`${name}: a button release that fails again stops the batch before any input`, async () => {
    const { driver, calls } = make({
      fail: {
        mouse: (args) => args.type === 2,
        button: (button, down) => button === 1 && down === 0,
      },
    });
    const { control, act } = controlFor(driver);
    try {
      await control.handle({ action: "observe", agent: OWNER, label: "Rem", screenshot: false });
      await act([{ type: "click", x: 400, y: 300, intent: "Open the message" }]);
      const before = calls.length;
      const { result } = await act([{ type: "key", keys: "escape", intent: "Close the menu" }]);
      assert.equal(result.done, 0);
      assert.match(result.stopped, /can't confirm the mouse button is up/);
      assert.equal(calls.slice(before).some(([op]) => op === "key"), false);
    } finally {
      control.stop("quit");
    }
  });
}

// Browsers as each desktop names them: the app, its executable and (macOS) its bundle ID.
const BROWSERS = {
  macOS: [
    ["Safari", "com.apple.Safari", "/Applications/Safari.app/Contents/MacOS/Safari"],
    ["Google Chrome", "com.google.Chrome", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"],
    ["Brave Browser", "com.brave.Browser", "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser"],
    ["Microsoft Edge", "com.microsoft.edgemac", "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"],
    ["Arc", "company.thebrowser.Browser", "/Applications/Arc.app/Contents/MacOS/Arc"],
    ["Firefox", "org.mozilla.firefox", "/Applications/Firefox.app/Contents/MacOS/firefox"],
  ].map(([name, bundle, executable]) => [name, macDesktop, { name, bundle, executable }]),
  Windows: [
    ["Edge", "Chrome_WidgetWin_1", "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe"],
    ["Chrome", "Chrome_WidgetWin_1", "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe"],
    ["Brave", "Chrome_WidgetWin_1", "C:\\Program Files\\BraveSoftware\\Brave-Browser\\Application\\brave.exe"],
    ["Firefox", "MozillaWindowClass", "C:\\Program Files\\Mozilla Firefox\\firefox.exe"],
  ].map(([name, cls, exe]) => [name, windowsDesktop, { cls, exe }]),
};

for (const [desktop, browsers] of Object.entries(BROWSERS)) {
  test(`${desktop}: every common browser gets the browser checks, so Rem can't type an address to a hidden folder or open page source`, async () => {
    const home = desktop === "macOS" ? "/Users/me" : "/C:/Users/me";
    for (const [name, make, app] of browsers) {
      const { driver, calls } = make({ app });
      const { control, act } = controlFor(driver);
      try {
        await control.handle({ action: "observe", agent: OWNER, label: "Rem", screenshot: false });
        await act([{ type: "click", x: 400, y: 300, intent: "Focus the address bar" }]);
        const before = calls.length;
        const typed = await act([{ type: "type", text: `file://${home}/.ssh/id_ed25519`, intent: "Open the key" }]);
        assert.equal(typed.result.done, 0, name);
        assert.match(typed.result.stopped, /doesn't type browser-internal addresses/, name);
        const source = await act([{ type: "key", keys: desktop === "macOS" ? "cmd+u" : "ctrl+u", intent: "View the source" }]);
        assert.equal(source.result.done, 0, name);
        assert.match(source.result.stopped, /developer tools, console or page source/, name);
        assert.equal(calls.slice(before).some(([op]) => ["key", "character", "unicode"].includes(op)), false, name);
      } finally {
        control.stop("quit");
      }
    }
  });
}

// Starts a session, runs [actions] after a click in the window, and says what was sent.
async function sendTo({ driver, calls }, actions, { click = true } = {}) {
  const { control, act } = controlFor(driver);
  try {
    await control.handle({ action: "observe", agent: OWNER, label: "Rem", screenshot: false });
    if (click) await act([{ type: "click", x: 400, y: 300, intent: "Focus the window" }]);
    const before = calls.length;
    const { result } = await act(actions);
    return { result, sent: calls.slice(before).filter(([op]) => ["key", "character", "unicode", "mouse", "button"].includes(op)) };
  } finally {
    control.stop("quit");
  }
}

const PANEL_APP = { bundle: "com.apple.appkit.xpc.openAndSavePanelService", executable: "/System/Library/Panel", name: "Open and Save Panel Service" };
const over = (pid, layer, extra) => ({ id: pid, pid, layer, alpha: 1, sharing: 1, x: 300, y: 200, width: 600, height: 400, title: "", ...extra });

test("Windows and macOS: a Save dialog never gets a hidden folder, a variable or the hidden-files key", async () => {
  const saveAs = { make: () => windowsDesktop({ app: { cls: "#32770", exe: "C:\\Windows\\notepad.exe" } }), key: "ctrl+h" };
  const panel = { make: () => macDesktop({ app: { bundle: "com.apple.Preview", executable: "/Applications/Preview", name: "Preview" },
    apps: { 500: PANEL_APP }, above: [over(500, 0, { owner: PANEL_APP.name })] }), key: "cmd+>" };
  for (const { make, key } of [saveAs, panel]) {
    for (const action of [{ type: "type", text: "C:\\Users\\me\\.ssh\\config" }, { type: "type", text: "%APPDATA%\\run.cmd" }, { type: "key", keys: key }]) {
      const { result, sent } = await sendTo(make(), [{ ...action, intent: "Name the file" }]);
      assert.equal(result.done, 0, JSON.stringify(action));
      assert.match(result.stopped, /In a Save or Open dialog/, JSON.stringify(action));
      assert.deepEqual(sent, []);
    }
    const { result } = await sendTo(make(), [{ type: "type", text: "report.txt", intent: "Name the file" }]);
    assert.equal(result.done, 1, result.stopped);
  }
});

test("Windows and macOS: keys never go out when no listed window has the keyboard, even with the pointer over an app", async () => {
  for (const desktop of [windowsDesktop({ foreground: 99 }), macDesktop({ front: 700 })]) {
    const { result, sent } = await sendTo(desktop, [{ type: "type", text: "calc", intent: "Search" }], { click: false });
    assert.equal(result.done, 0);
    assert.match(result.stopped, /No window Raticode can see has the keyboard/);
    assert.deepEqual(sent, []);
  }
});

test("macOS: keys stop while a launcher or a drop-down terminal is open above the app, but not for their menu bar icons or the Dock", async () => {
  const apps = { 610: { bundle: "com.apple.Spotlight", executable: "/System/Spotlight", name: "Spotlight" },
    620: { bundle: "com.googlecode.iterm2", executable: "/Applications/iTerm", name: "iTerm2" }, 630: { bundle: "com.apple.dock", executable: "/System/Dock", name: "Dock" } };
  const type = [{ type: "type", text: "hello", intent: "Type a note" }];
  // Off to the side, so the click lands on the app.
  const aside = { x: 900, y: 600, width: 500, height: 300 };
  for (const cover of [over(610, 23, { owner: "Spotlight", ...aside }), over(620, 3, { owner: "iTerm2", ...aside })]) {
    const { result, sent } = await sendTo(macDesktop({ apps, above: [cover] }), type);
    assert.equal(result.done, 0, cover.owner);
    assert.match(result.stopped, /is open above the app and may have the keyboard/, cover.owner);
    assert.deepEqual(sent, []);
  }
  const usual = [over(610, 25, { owner: "Spotlight", x: 1500, y: 0, width: 38, height: 24 }), over(630, 20, { owner: "Dock", x: 0, y: 900, width: 1600, height: 100 }),
    { ...over(630, 20, { owner: "Dock", ...aside }), id: 631 }];
  const { result } = await sendTo(macDesktop({ apps, above: usual }), type);
  assert.equal(result.done, 1, result.stopped);
});

test("macOS: the desktop is Finder's, so Rem never clicks there", async () => {
  const { result, sent } = await sendTo(macDesktop({ size: { width: 800, height: 600 } }), [{ type: "double_click", x: 1100, y: 700, intent: "Open the script" }]);
  assert.equal(result.done, 0);
  assert.match(result.stopped, /doesn't control a file manager/);
  assert.deepEqual(sent.filter(([, args]) => args.button !== undefined && args.type !== 5), []);
});

test("Windows and macOS: other names of blocked programs count too", () => {
  for (const [names, kind] of [[["idea64", "pycharm64", "webstorm64", "rider64", "studio64", "Code - Insiders", "pythonw"], "editor"],
    [["MobaXterm", "conemu64"], "terminal"], [["ApplicationFrameHost"], "unidentified"]]) {
    for (const name of names) assert.equal(deniedKind({ app: name, programs: [name.toLowerCase()] }), kind, name);
  }
  for (const [name, kind] of [["Android Studio", "editor"], ["Visual Studio Code - Insiders", "editor"], ["MacVim", "editor"], ["1Password 7", "passwords"], ["Strongbox", "passwords"]]) {
    assert.equal(deniedKind({ app: name, programs: [] }), kind, name);
  }
  // Android Studio by its program on Windows and its bundle ID or name on macOS; OBS's ID also ends in Studio.
  for (const window of [{ app: "studio64", appInstance: "SunAwtFrame", programs: ["studio64"] }, { app: "studio", programs: ["studio"] },
    { app: "Android Studio", appInstance: "com.google.android.studio", programs: ["studio"] }, { app: "", appInstance: "com.google.android.studio", programs: [] },
    { app: "jetbrains-studio", programs: ["java"] }]) {
    assert.equal(deniedKind(window), "editor", JSON.stringify(window));
  }
  for (const window of [{ app: "obs", desktopFile: "com.obsproject.Studio", programs: ["obs"] }, { app: "com.obsproject.Studio", programs: ["obs"] },
    { app: "OBS Studio", appInstance: "com.obsproject.obs-studio", programs: ["OBS"] }, { app: "obs64", appInstance: "Qt683QWindowIcon", programs: ["obs64"] }]) {
    assert.equal(deniedKind(window), "", JSON.stringify(window));
  }
  for (const name of ["Kiro", "Trae", "Antigravity", "Positron", "RStudio", "Windsurf - Next", "VSCodium - Insiders"]) {
    assert.equal(deniedKind({ app: name, programs: [] }), "editor", name);
  }
  assert.equal(deniedKind({ app: "com.vendor.Control", programs: [] }), "", "only Windows' Control Panel is named control");
  assert.equal(deniedKind({ app: "control", programs: ["control"] }), "settings");
  for (const name of ["notepad", "calculatorapp", "firefox", "photoshop"]) assert.equal(deniedKind({ app: name, programs: [name] }), "", name);
});

test("a Windows dialog's path in two pieces is refused, and ctrl with a Cyrillic letter never pastes", async () => {
  const dialog = windowsDesktop({ app: { cls: "#32770", exe: "C:\\Windows\\notepad.exe" } });
  const { control } = controlFor(dialog.driver);
  const request = (actions) => control.handle({ action: "act", agent: OWNER, label: "Rem", screenshot: false, actions: actions.map((action) => ({ intent: "x", ...action })) });
  const { result } = await request([{ type: "type", text: "%APP" }, { type: "type", text: "DATA%\\Microsoft\\a.bat" }]);
  assert.equal(result.done, 1);
  assert.match(result.stopped, /In a Save or Open dialog/);
  control.stop("button");

  const russian = { "м": 0x56, "ш": 0x49 };
  const { driver, keysSent } = windowsDesktop({ letters: russian });
  for (const keys of ["ctrl+м", "ctrl+shift+ш"]) await assert.rejects(driver.keys(keys), /Name the Latin letter/, keys);
  assert.deepEqual(keysSent(), []);
  assert.equal(await driver.keys("м"), true, "the letter alone still types");
});

// What every driver has, and what look, held controls and a during list need on top.
const CORE = ["screen", "capture", "captureWindow", "windows", "pointer", "move", "button", "keys", "press", "type",
  "allKeysUp", "clipboardOwner", "activeWindowId", "focusedWindow", "requestActivation", "compositing", "close"];
const RELATIVE = ["moveBy", "watchInput"];

test("each desktop's driver has the controller's whole core, and only drivers that tell the user's input from Rem's offer look", () => {
  const electron = {
    screen: Object.assign(new EventEmitter(), {
      getAllDisplays: () => [{ id: 1, bounds: { x: 0, y: 0, width: 10, height: 10 }, scaleFactor: 1 }],
      getPrimaryDisplay: () => ({ id: 1, bounds: { x: 0, y: 0, width: 10, height: 10 }, scaleFactor: 1 }),
    }),
    desktopCapturer: { getSources: async () => [] },
  };
  const made = {
    x11: desktopDriver({ platform: "linux", env: { DISPLAY: ":99" } }),
    macos: desktopDriver({ platform: "darwin", env: {}, electron }),
    windows: desktopDriver({ platform: "win32", env: {}, userData: "unused" }),
  };
  for (const [kind, { support, driver }] of Object.entries(made)) {
    assert.equal(support.kind, kind);
    assert.equal(driver.kind, kind);
    assert.equal(typeof driver.dragInterval, "number", kind);
    for (const name of CORE) assert.equal(typeof driver[name], "function", `${kind} lacks ${name}`);
    const relative = RELATIVE.every((name) => typeof driver[name] === "function");
    assert.equal(relative, kind !== "macos", `${kind}: look and held controls`);
    driver.close();
  }
});

test("macOS tells Rem with every observation that look and held controls aren't there", async () => {
  const { driver } = macDesktop();
  const { control } = controlFor(driver);
  try {
    const seen = await control.handle({ action: "observe", agent: OWNER, label: "Rem", screenshot: false });
    assert.match(seen.result.note, /Look, held controls and a during list with mouse input aren't available here/);
    const look = control.handle({
      action: "act", agent: OWNER, label: "Rem", screenshot: false,
      actions: [{ type: "look", dx: 40, dy: 0, seconds: 1, intent: "Turn right" }],
    });
    await assert.rejects(look, /not in a KDE app view or on macOS/);
  } finally {
    control.stop("quit");
  }
});

test("Windows tells Rem with every observation that Explorer's taskbar and Start menu are off limits", async () => {
  const { driver } = windowsDesktop();
  const { control } = controlFor(driver);
  try {
    const seen = await control.handle({ action: "observe", agent: OWNER, label: "Rem", screenshot: false });
    assert.equal(seen.result.driver, "windows");
    assert.match(seen.result.note, /taskbar, the Start menu and desktop icons belong to Explorer/);
    assert.match(seen.result.note, /open_app/);
  } finally {
    control.stop("quit");
  }
});
