require("./test-tmp.cjs");
// Fires a Raticode tab's page events at browser-guest.cjs with a stand-in page,
// so the leave prompt, full screen, load errors, find results, page messages
// and keyboard shortcuts are covered without launching Chromium.
const test = require("node:test");
const assert = require("node:assert/strict");
const { EventEmitter } = require("node:events");
const { createBrowserGuest } = require("../browser-guest.cjs");
const { RATICODE_HOME_URL } = require("../browser-utils.cjs");
const { DEFAULT_APP_SETTINGS, updateSetting } = require("../../src/lib/settings.js");
const { browserApplicationKeybindings } = require("../../src/lib/browserShortcuts.js");

class FakeContents extends EventEmitter {
  constructor({ url = "https://example.com/page", streamed = false } = {}) {
    super();
    this.url = url;
    this.streamed = streamed;
    this.loading = false;
    this.devToolsOpen = false;
    this.calls = [];
    this.mainFrame = { name: "main" };
    this.history = { back: true, forward: true };
    const record = (name) => () => { this.calls.push(name); };
    this.navigationHistory = {
      canGoBack: () => this.history.back,
      canGoForward: () => this.history.forward,
      goBack: record("goBack"),
      goForward: record("goForward"),
    };
    this.reload = record("reload");
    this.reloadIgnoringCache = record("reloadIgnoringCache");
    this.stop = record("stop");
    this.closeDevTools = () => { this.calls.push("closeDevTools"); this.devToolsOpen = false; };
    this.openDevTools = (options) => { this.calls.push(`openDevTools:${options?.mode}`); this.devToolsOpen = true; };
  }
  getURL() { return this.url; }
  getTitle() { return "Page"; }
  isLoading() { return this.loading; }
  isDestroyed() { return false; }
  isDevToolsOpened() { return this.devToolsOpen; }
  isCurrentlyAudible() { return false; }
  setZoomFactor(factor) { this.calls.push(`setZoomFactor:${factor}`); }
  setPageZoom(factor) { this.calls.push(`setPageZoom:${factor}`); }
  setWindowOpenHandler(handler) { this.windowOpenHandler = handler; }
  executeJavaScriptInIsolatedWorld() { return Promise.resolve(null); }
}

function fakeWindow({ fullScreen = false, destroyed = false } = {}) {
  const window = {
    fullScreen,
    destroyed,
    changes: [],
    isDestroyed: () => window.destroyed,
    isFullScreen: () => window.fullScreen,
    setFullScreen: (value) => { window.changes.push(value); window.fullScreen = value; },
  };
  return window;
}

// One tab wired through configure(). messageBoxAnswer is the button the
// "Leave this site?" prompt returns: 0 is Leave, 1 is Stay.
function guestTab({ session: sessionFields = {}, contents: contentsOptions = {}, messageBoxAnswer = 1, policy = {}, platform = "linux" } = {}) {
  const contents = new FakeContents(contentsOptions);
  const mainWindow = fakeWindow();
  const events = { states: 0, commands: [], navigations: [], prompts: [], siteUpdates: [], prints: 0 };
  const session = {
    kind: "user",
    agent: null,
    contents,
    owner: { isDestroyed: () => false, send() {} },
    pageZoomFactor: 1,
    ownerZoomFactor: 1,
    blockedPopups: [],
    lastUserInputAt: 0,
    findRequestId: null,
    certificateError: null,
    ...sessionFields,
  };
  const guest = createBrowserGuest({
    getPolicy: () => policy,
    sessions: new Map(),
    childWindows: new Map(),
    prompts: new Map(),
    settlePrompt() {},
    profileKind: () => "user",
    store: { updateTitle() {}, recordVisit() {} },
    dialog: {
      showMessageBoxSync: (owner, options) => {
        events.prompts.push({ owner, options });
        return messageBoxAnswer;
      },
    },
    getMainWindow: () => mainWindow,
    platform,
    liveContents: (tab) => tab.contents,
    isStreamed: (target) => target.streamed === true,
    emitState: () => { events.states += 1; },
    emitCommand: (_tab, command, payload) => { events.commands.push(payload === undefined ? [command] : [command, payload]); },
    emitMedia() {},
    run: (_tab, task) => task(),
    navigate: async (_tab, url) => { events.navigations.push(url); },
    showContextMenu() {},
    print: async () => { events.prints += 1; },
    localFilePath: () => "",
    previewMayRead: () => false,
    previewBelongsOnline: () => false,
    moveToProfile() {},
    siteOf: () => ({}),
    updateSiteOf: (_tab, origin, change) => { events.siteUpdates.push([origin, change]); },
    certificateExceptionFor: () => null,
    hostZoomFactor: () => 1,
  });
  guest.configure(session);
  test.after(() => session.mediaWatch?.stop());
  return { contents, events, guest, mainWindow, session };
}

// will-prevent-unload: preventDefault() lets the page go.
function leavePage(contents) {
  let left = false;
  contents.emit("will-prevent-unload", { preventDefault: () => { left = true; } });
  return left;
}

function pressKey(contents, input) {
  let prevented = false;
  contents.emit("before-input-event", { preventDefault: () => { prevented = true; } }, { type: "keyDown", ...input });
  return prevented;
}

const fromMainFrame = (contents) => ({ senderFrame: contents.mainFrame });
const fromSubframe = () => ({ senderFrame: { name: "ad-frame" } });

test("Rem's own tab leaves a page with unsaved work without asking", () => {
  const { contents, events } = guestTab({ session: { kind: "rem", agent: { shared: false } } });
  assert.equal(leavePage(contents), true);
  assert.equal(events.prompts.length, 0, "Rem's tab never shows the Leave this site? prompt");
});

test("A tab the user shares with Rem asks before leaving, and Stay keeps the page", () => {
  const { contents, events, mainWindow } = guestTab({ session: { agent: { shared: true } }, messageBoxAnswer: 1 });
  assert.equal(leavePage(contents), false);
  assert.equal(events.prompts.length, 1);
  assert.equal(events.prompts[0].owner, mainWindow);
  assert.equal(events.prompts[0].options.message, "Leave this site?");
});

test("A user tab's Leave this site? prompt lets the page go on Leave", () => {
  const { contents, events } = guestTab({ messageBoxAnswer: 0 });
  assert.equal(leavePage(contents), true);
  assert.equal(events.prompts.length, 1);
  assert.deepEqual(events.prompts[0].options.buttons, ["Leave", "Stay"]);
  assert.equal(events.prompts[0].options.cancelId, 1, "closing the prompt counts as Stay");
});

test("A user tab's Leave this site? prompt keeps the page on Stay", () => {
  const { contents, events } = guestTab({ messageBoxAnswer: 1 });
  assert.equal(leavePage(contents), false);
  assert.equal(events.prompts.length, 1);
});

test("The Leave this site? prompt has no parent once the main window is closed", () => {
  const { contents, events, mainWindow } = guestTab({ messageBoxAnswer: 1 });
  mainWindow.destroyed = true;
  leavePage(contents);
  assert.equal(events.prompts[0].owner, undefined);
});

test("A subframe's back and zoom messages are ignored", () => {
  const { contents, events, session } = guestTab();
  contents.emit("ipc-message", fromSubframe(), "gofer:browser-navigation", { action: "back" });
  contents.emit("ipc-message", fromSubframe(), "gofer:browser-zoom", { direction: 1 });
  assert.deepEqual(contents.calls, []);
  assert.equal(session.pageZoomFactor, 1);
  assert.deepEqual(events.siteUpdates, []);
});

test("The main frame's back and zoom messages act", () => {
  const { contents, events, session } = guestTab();
  contents.emit("ipc-message", fromMainFrame(contents), "gofer:browser-navigation", { action: "back" });
  assert.deepEqual(contents.calls, ["goBack"]);
  contents.emit("ipc-message", fromMainFrame(contents), "gofer:browser-zoom", { direction: 1 });
  assert.equal(session.pageZoomFactor, 1.1);
  assert.deepEqual(events.siteUpdates, [["https://example.com", { zoom: 1.1 }]]);
  assert.equal(contents.calls.at(-1), "setZoomFactor:1.1");
  contents.emit("ipc-message", fromMainFrame(contents), "gofer:browser-zoom", { direction: -1 });
  assert.equal(session.pageZoomFactor, 1);
  assert.deepEqual(events.siteUpdates.at(-1), ["https://example.com", { zoom: null }], "the default zoom is not saved");
});

test("The main frame's back message does nothing with no page to go back to, and a bad zoom direction is ignored", () => {
  const { contents, session } = guestTab();
  contents.history.back = false;
  contents.emit("ipc-message", fromMainFrame(contents), "gofer:browser-navigation", { action: "back" });
  contents.emit("ipc-message", fromMainFrame(contents), "gofer:browser-navigation", { action: "forward" });
  contents.emit("ipc-message", fromMainFrame(contents), "gofer:browser-zoom", { direction: 5 });
  contents.emit("ipc-message", fromMainFrame(contents), "gofer:browser-zoom", null);
  assert.deepEqual(contents.calls, []);
  assert.equal(session.pageZoomFactor, 1);
});

test("Rem's tab zooms without saving the zoom for the site", () => {
  const { contents, events, session } = guestTab({ session: { kind: "rem", agent: { shared: false } } });
  contents.emit("ipc-message", fromMainFrame(contents), "gofer:browser-zoom", { direction: 1 });
  assert.equal(session.pageZoomFactor, 1.1);
  assert.deepEqual(events.siteUpdates, []);
});

test("A page's own full screen takes its window full screen and gives it back", () => {
  const { contents, session } = guestTab();
  const window = fakeWindow();
  session.viewWindow = window;
  contents.emit("enter-html-full-screen");
  assert.equal(session.fullscreen, true);
  assert.equal(session.fullscreenWindow, window);
  assert.deepEqual(window.changes, [true]);
  contents.emit("leave-html-full-screen");
  assert.equal(session.fullscreen, false);
  assert.equal(session.fullscreenWindow, null);
  assert.deepEqual(window.changes, [true, false]);
});

test("A page's full screen leaves a window that was already full screen as it was", () => {
  const { contents, session } = guestTab();
  const window = fakeWindow({ fullScreen: true });
  session.viewWindow = window;
  contents.emit("enter-html-full-screen");
  assert.equal(session.fullscreen, true);
  assert.equal(session.fullscreenWindow, undefined, "Raticode did not take this window full screen");
  contents.emit("leave-html-full-screen");
  assert.equal(session.fullscreen, false);
  assert.deepEqual(window.changes, [], "the user's own full screen stays");
  assert.equal(window.fullScreen, true);
});

test("A page's full screen with no window, or a closed one, only marks the tab", () => {
  const { contents, session, events } = guestTab();
  contents.emit("enter-html-full-screen");
  assert.equal(session.fullscreen, true);
  const closed = fakeWindow({ destroyed: true });
  session.viewWindow = closed;
  contents.emit("enter-html-full-screen");
  session.fullscreenWindow = closed;
  contents.emit("leave-html-full-screen");
  assert.equal(session.fullscreen, false);
  assert.deepEqual(closed.changes, []);
  assert.equal(events.states, 3);
});

test("A certificate error in the main frame is kept for the tab's warning", () => {
  const { contents, session, events } = guestTab();
  contents.emit("did-fail-load", {}, -202, "ERR_CERT_AUTHORITY_INVALID", "https://self-signed.test/login", true);
  assert.deepEqual(session.certificateError, { url: "https://self-signed.test/login", host: "self-signed.test", error: "ERR_CERT_AUTHORITY_INVALID" });
  assert.equal(session.loadError.kind, "certificate");
  assert.equal(session.error, "ERR_CERT_AUTHORITY_INVALID: https://self-signed.test/login");
  assert.equal(events.states, 1);
  // A later certificate error keeps the first one the tab reported.
  contents.emit("did-fail-load", {}, -201, "ERR_CERT_DATE_INVALID", "https://other.test/", true);
  assert.equal(session.certificateError.host, "self-signed.test");
});

test("A subframe's failed load, a cancelled load and a plain load error set no certificate error", () => {
  const { contents, session } = guestTab();
  contents.emit("did-fail-load", {}, -202, "ERR_CERT_AUTHORITY_INVALID", "https://ads.test/", false);
  contents.emit("did-fail-load", {}, -3, "ERR_ABORTED", "https://example.com/", true);
  assert.equal(session.error, undefined);
  contents.emit("did-fail-load", {}, -106, "ERR_INTERNET_DISCONNECTED", "https://example.com/", true);
  assert.equal(session.loadError.kind, "offline");
  assert.equal(session.certificateError, null);
});

test("Find results from an old search are ignored", () => {
  const { contents, session, events } = guestTab({ session: { findRequestId: 7 } });
  contents.emit("found-in-page", {}, { requestId: 6, matches: 99, activeMatchOrdinal: 1, finalUpdate: true });
  assert.equal(session.findResult, undefined);
  assert.equal(events.states, 0);
  contents.emit("found-in-page", {}, { requestId: 7, matches: 3, activeMatchOrdinal: 2, finalUpdate: true });
  assert.deepEqual(session.findResult, { matches: 3, activeMatchOrdinal: 2, finalUpdate: true });
  assert.equal(events.states, 1);
});

test("Reload and hard reload keys reload the page", () => {
  const { contents } = guestTab();
  assert.equal(pressKey(contents, { key: "r", control: true }), true);
  assert.equal(pressKey(contents, { key: "F5" }), true);
  assert.equal(pressKey(contents, { key: "r", control: true, shift: true }), true);
  assert.deepEqual(contents.calls, ["reload", "reload", "reloadIgnoringCache"]);
});

test("The reload key retries a failed address instead of reloading the error page", () => {
  const { contents, session } = guestTab();
  const loaded = [];
  contents.loadURL = async (url) => { loaded.push(url); };
  session.loadError = { url: "https://down.test/" };
  pressKey(contents, { key: "F5" });
  assert.deepEqual(loaded, ["https://down.test/"]);
  assert.equal(session.loadError, null);
  assert.deepEqual(contents.calls, []);
});

test("Back and forward keys move through history only when there is somewhere to go", () => {
  const { contents } = guestTab();
  pressKey(contents, { key: "ArrowLeft", alt: true });
  pressKey(contents, { key: "ArrowRight", alt: true });
  assert.deepEqual(contents.calls, ["goBack", "goForward"]);
  contents.history = { back: false, forward: false };
  assert.equal(pressKey(contents, { key: "ArrowLeft", alt: true }), true, "the key is still the tab's");
  pressKey(contents, { key: "ArrowRight", alt: true });
  assert.deepEqual(contents.calls, ["goBack", "goForward"]);
});

test("Back and forward keys on a Mac use Cmd with the brackets", () => {
  const { contents } = guestTab({ platform: "darwin" });
  pressKey(contents, { key: "[", meta: true });
  pressKey(contents, { key: "]", meta: true });
  assert.deepEqual(contents.calls, ["goBack", "goForward"]);
});

test("The home key opens the homepage, or Raticode's home without one", () => {
  const withHome = guestTab({ policy: { homepage: "https://start.test/" } });
  pressKey(withHome.contents, { key: "Home", alt: true });
  assert.deepEqual(withHome.events.navigations, ["https://start.test/"]);
  const without = guestTab();
  pressKey(without.contents, { key: "Home", alt: true });
  assert.deepEqual(without.events.navigations, [RATICODE_HOME_URL]);
});

test("Zoom keys zoom in, out and back to the default", () => {
  const { contents, session } = guestTab();
  pressKey(contents, { key: "=", control: true });
  assert.equal(session.pageZoomFactor, 1.1);
  pressKey(contents, { key: "=", control: true });
  assert.equal(session.pageZoomFactor, 1.25);
  pressKey(contents, { key: "-", control: true });
  assert.equal(session.pageZoomFactor, 1.1);
  pressKey(contents, { key: "0", control: true });
  assert.equal(session.pageZoomFactor, 1);
  assert.equal(contents.calls.at(-1), "setZoomFactor:1");
});

test("A Firefox or Chrome tab zooms its page layout instead", () => {
  const { contents, session } = guestTab({ contents: { streamed: true } });
  pressKey(contents, { key: "=", control: true });
  assert.equal(session.pageZoomFactor, 1.1);
  assert.equal(contents.calls.at(-1), "setPageZoom:1.1");
});

test("The developer tools key opens and closes them, but not for a Firefox or Chrome tab", () => {
  const { contents } = guestTab();
  pressKey(contents, { key: "F12" });
  pressKey(contents, { key: "i", control: true, shift: true });
  assert.deepEqual(contents.calls, ["openDevTools:detach", "closeDevTools"]);
  const streamed = guestTab({ contents: { streamed: true } });
  assert.equal(pressKey(streamed.contents, { key: "F12" }), true);
  assert.deepEqual(streamed.contents.calls, []);
});

test("The print key prints the page", async () => {
  const { contents, events } = guestTab();
  pressKey(contents, { key: "p", control: true });
  assert.equal(events.prints, 1);
});

for (const platform of ["linux", "win32", "darwin"]) {
  test(`A focused page keeps typing and editing keys when graph shortcuts change on ${platform}`, () => {
    const mod = platform === "darwin" ? { meta: true } : { control: true };
    const { contents, events, session } = guestTab({
      platform,
      session: { applicationKeybindings: browserApplicationKeybindings(DEFAULT_APP_SETTINGS.keybindings) },
    });
    for (const key of ["f", "Tab", "Delete", "=", "-"]) {
      assert.equal(pressKey(contents, { key }), false, key);
    }
    for (const key of ["c", "x", "v", "a", "z", "s", "n"]) {
      assert.equal(pressKey(contents, { key, ...mod }), false, `Mod+${key}`);
    }
    const changed = updateSetting(DEFAULT_APP_SETTINGS, "keybindings.graph.fit", "KeyQ");
    session.applicationKeybindings = browserApplicationKeybindings(changed.keybindings);
    assert.equal(pressKey(contents, { key: "f" }), false);
    assert.equal(pressKey(contents, { key: "q" }), false);
    assert.deepEqual(events.commands, []);

    for (const key of ["f", "l", "r"]) assert.equal(pressKey(contents, { key, ...mod }), true);
    pressKey(contents, { key: "P", shift: true, ...mod });
    pressKey(contents, { key: "F4" });
    assert.deepEqual(events.commands, [
      ["find"], ["focus-location"],
      ["application-shortcut", { commandId: "palette.commands" }],
      ["application-shortcut", { commandId: "search.nextResult" }],
    ]);
    assert.deepEqual(contents.calls, ["reload"]);
  });
}

test("App shortcuts in a page go to the app as commands", () => {
  const { contents, events } = guestTab({ session: { applicationKeybindings: { "workbench.action.quickOpen": "Ctrl+Shift+KeyE" } } });
  assert.equal(pressKey(contents, { key: "t", control: true }), true);
  pressKey(contents, { key: "E", control: true, shift: true });
  pressKey(contents, { key: "f", control: true });
  assert.deepEqual(events.commands, [
    ["application-shortcut", { commandId: "terminal.new" }],
    ["application-shortcut", { commandId: "workbench.action.quickOpen" }],
    ["find"],
  ]);
});

test("The first key of a two-key shortcut waits for the second", () => {
  const { contents, events } = guestTab({ session: { applicationKeybindings: { "project.switch": "Ctrl+KeyJ Ctrl+KeyS" } } });
  assert.equal(pressKey(contents, { key: "j", control: true }), true);
  assert.deepEqual(events.commands, []);
  pressKey(contents, { key: "s", control: true });
  assert.deepEqual(events.commands, [["application-shortcut", { commandId: "project.switch" }]]);
});

test("Escape stops a page only while it loads, and leaves the key to the page otherwise", () => {
  const { contents } = guestTab();
  assert.equal(pressKey(contents, { key: "Escape" }), false);
  assert.deepEqual(contents.calls, []);
  contents.loading = true;
  assert.equal(pressKey(contents, { key: "Escape" }), true);
  assert.deepEqual(contents.calls, ["stop"]);
});

test("Keys that are not shortcuts stay with the page", () => {
  const { contents, events } = guestTab();
  assert.equal(pressKey(contents, { key: "a" }), false);
  assert.equal(pressKey(contents, { key: "r", control: true, isAutoRepeat: true }), false);
  assert.deepEqual(contents.calls, []);
  assert.deepEqual(events.commands, []);
});

test("A shortcut for a tab whose page is gone does nothing", () => {
  const { contents, events, session } = guestTab();
  session.contents = null;
  assert.equal(pressKey(contents, { key: "F5" }), true);
  pressKey(contents, { key: "t", control: true });
  assert.deepEqual(contents.calls, []);
  assert.deepEqual(events.commands, []);
});
