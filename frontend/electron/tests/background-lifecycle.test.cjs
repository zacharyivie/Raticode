const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const source = fs.readFileSync(path.join(__dirname, '../main.js'), 'utf8');

test('window close hides the UI without quitting, but explicit quit closes it', () => {
  const start = source.indexOf('  mainWindow.on("close",');
  const end = source.indexOf('  mainWindow.on("closed",', start);
  let close, hidden = 0, prevented = 0;
  const saved = [];
  const window = { on: (_name, callback) => { close = callback; }, hide: () => hidden++ };
  const context = {
    isQuitting: false, isSmokeTest: false, mainWindow: window, window,
    place: { save: value => saved.push(value) },
  };
  vm.runInNewContext(source.slice(start, end), context);
  close({ preventDefault: () => prevented++ });
  assert.equal(hidden, 1); assert.equal(prevented, 1);
  context.isQuitting = true;
  close({ preventDefault: () => prevented++ });
  assert.equal(hidden, 1); assert.equal(prevented, 1);
  // Both closes keep the window's size and place for the next start.
  assert.equal(saved.length, 2); assert.ok(saved.every(value => value === window));
});

test('cold startup creates the shell while backend and terminal readiness are pending', async () => {
  const start = source.indexOf('app.whenReady().then(');
  const end = source.indexOf('function showMainWindow()', start);
  let releaseBackend, releaseShellPath, readyCallback;
  const backend = new Promise(resolve => { releaseBackend = resolve; });
  const never = new Promise(() => {});
  const windows = [];
  const context = {
    shellPathReady: new Promise(resolve => { releaseShellPath = resolve; }),
    BrowserWindow: {}, session: {}, protocol: { handle() {} }, startReportPdfService: async () => ({ env: {} }),
    startThumbnailService: async () => ({ env: {} }), thumbnailService: undefined,
    reportPdfService: undefined, agentBrowserService: undefined,
    startAgentBrowserService: async () => ({}), agentBrowser: { handle() {} }, agentBrowserCapabilities: {},
    removeLegacyAgentBrowserConnection() {}, getGoferDataDir: () => '/data',
    // RT Computer Use's Feature Preview is off, so nothing starts for it.
    featurePreview: () => ({}), computerUse: null,
    app: { whenReady: () => ({ then: callback => { readyCallback = callback; } }),
      getPath: () => '/logs', getVersion: () => 'test', on() {} },
    createAppLog: () => ({ write() {}, emergency() {} }), captureMainConsole() {},
    process: { on() {}, env: {}, platform: 'win32', arch: 'x64' },
    Menu: { setApplicationMenu() {} },
    setupIpcHandlers() {}, setupAutoUpdater() {}, createBackgroundTray() {},
    allocateBackendPort: async () => 43210,
    startBackend: port => { assert.equal(port, 43210); return backend; },
    terminalEditorServer: { start: () => never },
    createWindow: url => windows.push(url),
    showMainWindow() {}, isSmokeTest: false,
    createBackendErrorWindow: error => { throw error; },
    workflowShortcuts: { sync: async () => { context.shortcutSyncs += 1; } }, shortcutSyncs: 0,
  };
  vm.runInNewContext(source.slice(start, end), context);
  const startup = readyCallback();
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(windows, ['http://127.0.0.1:43210']);
  assert.equal(context.activeApiBaseUrl, undefined);
  releaseShellPath();
  releaseBackend({ apiBaseUrl: windows[0], apiToken: 'test-token' });
  await startup;
  assert.equal(context.activeUiApiToken, 'test-token');
  assert.equal(windows.length, 1, 'backend readiness must not reload the UI');
  // Workflow shortcuts are registered once the backend that keeps them is ready.
  assert.equal(context.shortcutSyncs, 1);
});

test('reopening shows the retained window, and closing all windows does not stop services', () => {
  let show = 0, focus = 0, restore = 0, quit = 0, allClosed;
  const mainWindow = { isDestroyed: () => false, isMinimized: () => true,
    show: () => show++, focus: () => focus++, restore: () => restore++ };
  const context = {
    mainWindow, shownWindows: new WeakSet([mainWindow]), lastWindowArgs: null, createWindow() {},
    isQuitting: false, isSmokeTest: false,
    app: { on: (_name, callback) => { allClosed = callback; }, quit: () => quit++ },
  };
  const start = source.indexOf('function showMainWindow()');
  const end = source.indexOf('function createBackgroundTray()', start);
  vm.runInNewContext(`${source.slice(start, end)}\nshowMainWindow();`, context);
  assert.deepEqual([show, focus, restore], [1, 1, 1]);
  const closedStart = source.indexOf('app.on("window-all-closed",');
  const closedEnd = source.indexOf('function setupIpcHandlers()', closedStart);
  vm.runInNewContext(source.slice(closedStart, closedEnd), context);
  allClosed(); assert.equal(quit, 0);
  context.isQuitting = true;
  allClosed(); assert.equal(quit, 1);
});


test('API session returns backend readiness data before startup globals are populated', async () => {
  const start = source.indexOf('    apiSession: async () => {');
  const end = source.indexOf('    installDownloadedUpdate,', start);
  let resolveBackend;
  const context = { backendReady: new Promise(resolve => { resolveBackend = resolve; }), activeApiBaseUrl: undefined, activeUiApiToken: undefined };
  const handler = vm.runInNewContext(`({${source.slice(start, end)}}).apiSession`, context);
  const pending = handler();
  resolveBackend({ apiBaseUrl: 'http://127.0.0.1:43210', apiToken: 'session-token' });
  const session = await pending;
  assert.equal(session.apiBaseUrl, 'http://127.0.0.1:43210');
  assert.equal(session.apiToken, 'session-token');
});

test('a destroyed window comes back hidden, and opening it from the tray maximizes it once when it was left maximized', () => {
  const start = source.indexOf('  mainWindow.on("closed",');
  const end = source.indexOf('\n}\n\n// Choose the API origin', start);
  const handlers = {}, contentHandlers = {}, timers = [], created = [];
  const window = { on: (name, callback) => { handlers[name] = callback; },
    webContents: { on: (name, callback) => { contentHandlers[name] = callback; } } };
  const context = {
    mainWindow: window, window, terminalOwnerId: 1, browsers: { closeForOwner() {} }, browserWindow: () => ({ destroy() {} }), closeTerminalsForOwner() {},
    isQuitting: false, isSmokeTest: false, lastWindowArgs: ['http://127.0.0.1:43210', 'token'], Date,
    setTimeout: callback => timers.push(callback), createWindow: (...args) => created.push(args),
  };
  vm.runInNewContext(source.slice(start, end), context);
  handlers.closed();
  assert.equal(context.mainWindow, undefined);
  timers.shift()();
  // Values come from the VM realm, so compare their JSON form.
  assert.equal(JSON.stringify(created), JSON.stringify([['http://127.0.0.1:43210', 'token', { show: false }]]));

  let reloads = 0;
  context.mainWindow = { isDestroyed: () => false, webContents: { isDestroyed: () => false, reload: () => reloads++ } };
  for (let i = 0; i < 5; i += 1) contentHandlers['render-process-gone']({}, { reason: 'crashed' });
  contentHandlers['render-process-gone']({}, { reason: 'clean-exit' });
  timers.forEach(callback => callback());
  assert.equal(reloads, 3, 'crash reloads are capped per hour');

  // The first show follows the saved place: maximized only when the window was left so.
  const firstStart = source.indexOf('function showFirstTime(');
  const firstEnd = source.indexOf('\n}\n', firstStart) + 3;
  const showStart = source.indexOf('function showMainWindow()');
  const showEnd = source.indexOf('function createBackgroundTray()', showStart);
  const opens = maximize => {
    let maximized = 0, shown = 0;
    const hidden = { isDestroyed: () => false, isMinimized: () => false, maximize: () => maximized++,
      show: () => shown++, focus() {}, restore() {} };
    const opened = { mainWindow: hidden, shownWindows: new WeakSet(), lastWindowArgs: null, createWindow() {},
      isQuitting: false, mainWindowOpening: () => ({ maximize }) };
    vm.runInNewContext(`${source.slice(firstStart, firstEnd)}\n${source.slice(showStart, showEnd)}\nshowMainWindow(); showMainWindow();`, opened);
    return { maximized, shown };
  };
  assert.equal(opens(true).maximized, 1);
  assert.equal(opens(false).maximized, 0);
  assert.ok(opens(false).shown >= 2);
});

// Ctrl+C in the terminal: Electron runs before-quit and the backend stops on the
// same signal. The backend's exit must read as part of the quit, and a quit that
// unsaved files cancel must then say the backend is gone.
function quitHarness() {
  const start = source.indexOf('let lifecycleApproved = false;');
  const end = source.indexOf('app.on("window-all-closed",', start);
  const listeners = {};
  const sent = [];
  const crashes = [];
  const owner = { id: 7, send: (...args) => sent.push(args), once() {}, removeListener() {} };
  const context = {
    mainWindow: { isDestroyed: () => false, webContents: owner }, isSmokeTest: false, crypto: require('node:crypto'),
    showMainWindow() {}, app: { on: (name, callback) => { listeners[name] = callback; }, quit() {} },
    isQuitting: false, quitPending: false, backendStoppedDuringQuit: false, backendProcess: undefined,
    archivesDrained: false, conversationArchives: { close: () => new Promise(() => {}) },
    showBackendCrash: error => crashes.push(error), logMainError() {}, Promise,
    terminalSessions: new Map(), busyTerminals: () => [],
  };
  vm.runInNewContext(source.slice(start, end), context);
  context.completeLifecycle({ sender: owner }, { requestId: 'renderer-ready', ready: true });
  return { context, listeners, sent, crashes, owner };
}

test('a quit from the terminal marks itself pending before unsaved files are checked', async () => {
  const { context, listeners, sent, crashes, owner } = quitHarness();
  listeners['before-quit']({ preventDefault() {} });
  assert.equal(context.quitPending, true);
  assert.equal(context.isQuitting, false);
  // The backend stopped on the same Ctrl+C meanwhile, then the user kept their unsaved files.
  context.backendStoppedDuringQuit = true;
  context.completeLifecycle({ sender: owner }, { requestId: sent[0][1].requestId, approved: false });
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(context.quitPending, false);
  assert.equal(crashes.length, 1);
  assert.match(crashes[0].message, /quit was cancelled to keep unsaved files/);
});

test('an approved quit after Ctrl+C shows no crash window', async () => {
  const { context, listeners, sent, crashes, owner } = quitHarness();
  listeners['before-quit']({ preventDefault() {} });
  context.backendStoppedDuringQuit = true;
  context.completeLifecycle({ sender: owner }, { requestId: sent[0][1].requestId, approved: true });
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(crashes.length, 0);
  assert.equal(context.quitPending, true);
});
