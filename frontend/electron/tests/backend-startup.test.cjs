const test = require('node:test');
const assert = require('node:assert/strict');
const { EventEmitter, once } = require('node:events');
const http = require('node:http');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const os = require('node:os');
const { computerActionLimit, computerPermissions, featureEnv, featureStates, readFeatureChoices, writeFeatureChoice } = require('../feature-preview.cjs');
const { createBackendOutput } = require('../backend-log.cjs');
const { createCapabilityRegistry, startAgentBrowserService } = require('../agent-browser.cjs');
const { createComputerControl } = require('../computer-control.cjs');
const { createTerminalOutput } = require('../main-errors.cjs');

const source = fs.readFileSync(path.join(__dirname, '../main.js'), 'utf8');
const startupSource = source.slice(source.indexOf('function startBackend('), source.indexOf('function getBackendCommand()'));

// A terminal stderr that fails each write the way a closed pipe does in Node:
// asynchronously, through an `error` event.
function closedPipe() {
  const stream = new EventEmitter();
  stream.writes = 0;
  stream.write = () => {
    stream.writes += 1;
    process.nextTick(() => stream.emit('error', Object.assign(new Error('write EPIPE'), { code: 'EPIPE', syscall: 'write', errno: -32 })));
    return false;
  };
  return stream;
}

function harness(t, { stderr = { write() {} } } = {}) {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  const child = new EventEmitter();
  child.stdout = new EventEmitter();
  child.stderr = new EventEmitter();
  const stopped = [];
  const crashes = [];
  const exits = [];
  const logs = [];
  const entries = [];
  const terminalLog = [];
  const agentBrowserCapabilities = createCapabilityRegistry();
  const computerCapabilities = createCapabilityRegistry();
  const context = {
    applicationLog: { write: (...args) => entries.push(args) },
    createBackendOutput, path, Date,
    reportPdfService: { env: { RATICODE_REPORT_PDF_URL: 'http://127.0.0.1:1234/pdf', RATICODE_REPORT_PDF_TOKEN: 'pdf-test-token' } },
    thumbnailService: { env: { GOFER_THUMBNAIL_URL: 'http://127.0.0.1:1235/thumbnail', GOFER_THUMBNAIL_TOKEN: 'thumbnail-test-token' } },
    backendPathGrants: { reset() {} }, loggedPathGrants: new Set(),
    process: { env: {}, stderr: { write() {} } },
    featureEnv,
    // Settings turned pairing on.
    featureChoices: () => ({ 'device-network': true }),
    console: { log() {} },
    setTimeout, clearTimeout,
    // Keep the old deadline available so this test also fails against the old code.
    BACKEND_START_TIMEOUT_MS: 15000,
    BACKEND_READY_PREFIX: 'GOFER_UI_READY ',
    repoRoot: '/app', desktopGrantSecret: 'test-secret',
    agentBrowserService: {
      url: 'http://127.0.0.1:4100/browser', adminToken: 'b'.repeat(64),
      revokeBackendAccess: agentBrowserCapabilities.revokeAll,
    },
    agentBrowserCapabilities,
    // RT Computer Use's service, started because its Feature Preview is on.
    computerUse: { service: {
      url: 'http://127.0.0.1:4200/computer', adminToken: 'c'.repeat(64),
      capabilities: computerCapabilities, revokeBackendAccess: computerCapabilities.revokeAll,
    } },
    singleInstanceSocket: { GOFER_SINGLE_INSTANCE_SOCKET_DIR: '/tmp/scoped_dirTest' },
    getBackendCommand: () => ({ command: 'test-backend', args: [] }),
    getGoferDataDir: () => '/data',
    app: { getPath: (name) => (name === 'userData' ? '/profile' : `/${name}`) },
    spawn: (_command, _args, options) => {
      assert.equal(options.env.RATICODE_REPORT_PDF_TOKEN, 'pdf-test-token');
      assert.equal(options.env.GOFER_THUMBNAIL_TOKEN, 'thumbnail-test-token');
      // The backend alone may grant and revoke Rem's browser access.
      assert.equal(options.env.GOFER_BROWSER_SERVICE_URL, 'http://127.0.0.1:4100/browser');
      assert.equal(options.env.GOFER_BROWSER_ADMIN_TOKEN, 'b'.repeat(64));
      assert.equal(options.env.GOFER_COMPUTER_SERVICE_URL, 'http://127.0.0.1:4200/computer');
      assert.equal(options.env.GOFER_COMPUTER_ADMIN_TOKEN, 'c'.repeat(64));
      // The backend hides the single-instance socket's folder from sandboxed commands.
      assert.equal(options.env.GOFER_SINGLE_INSTANCE_SOCKET_DIR, '/tmp/scoped_dirTest');
      // The backend hides the sign-ins in the app's own profile from sandboxed turns.
      assert.equal(options.env.GOFER_ELECTRON_USER_DATA, '/profile');
      // Feature Preview choices replace the inherited environment.
      assert.equal(options.env.RATICODE_DEVICE_EXPERIMENTAL_NETWORK, '1');
      // Backend log records come back as JSON lines the desktop can file by level.
      assert.equal(options.env.GOFER_LOG_FORMAT, 'desktop');
      assert.equal(options.env.GOFER_LOG_LEVEL, 'debug');
      return child;
    },
    createBackendLogStream: () => null,
    closeBackendLogStream() {},
    writeBackendLog: line => logs.push(line),
    stopBackend: () => stopped.push(child),
    expectedBackendStops: new WeakSet(), isQuitting: false,
    quitPending: false, backendStoppedDuringQuit: false, BACKEND_CRASH_GRACE_MS: 2000,
    terminalOutput: createTerminalOutput({ stderr, log: (...args) => terminalLog.push(args) }),
    isSmokeTest: false,
    // A stop after readiness goes to the crash restarts (backend-restart.cjs) with its exit.
    backendCrashed: (exit, error) => { exits.push(exit); crashes.push(error); },
  };
  const start = vm.runInNewContext(`${startupSource}\nstartBackend`, context);
  return { start, child, stopped, crashes, exits, logs, entries, terminalLog, context };
}

function emitReady(child) {
  child.stdout.emit('data', Buffer.from('GOFER_UI_READY {"port":43210,"apiToken":"test-token"}\n'));
}

// Wait until the service has accepted the headers and is reading the body.
// The test chooses when that body finishes, without depending on a timer.
async function pendingGrant(service, token) {
  const reading = once(service.server, 'request');
  const request = http.request(service.url + '/admin', {
    method: 'POST', headers: { Authorization: `Bearer ${token}` }, agent: false,
  });
  const reply = once(request, 'response');
  request.flushHeaders();
  await reading;
  return async () => {
    request.end(JSON.stringify({ action: 'grant', owner: 'thread-one' }));
    const [response] = await reply;
    let body = '';
    for await (const chunk of response) body += chunk;
    return { status: response.statusCode, ...JSON.parse(body) };
  };
}

test('shutdown rejects outstanding Computer and browser grants without revoking replacement grants', async t => {
  const { start, child, context } = harness(t);
  const browser = await startAgentBrowserService(async () => ({}), context.agentBrowserCapabilities);
  t.after(() => { browser.server.closeAllConnections(); browser.close(); });
  const computer = await startAgentBrowserService(async () => ({}), undefined, { route: '/computer', claimOnce: true });
  t.after(() => { computer.server.closeAllConnections(); computer.close(); });
  context.agentBrowserService = browser;
  context.computerUse = { service: computer };
  context.BACKEND_STOP_WAIT_MS = 5000;
  vm.runInContext(source.slice(source.indexOf('function stopBackend()'), source.indexOf('function createBackendLogStream()')), context);
  const launch = async backend => {
    let env;
    context.spawn = (_command, _args, options) => { env = options.env; return backend; };
    const ready = start();
    emitReady(backend);
    await ready;
    return [env.GOFER_BROWSER_ADMIN_TOKEN, env.GOFER_COMPUTER_ADMIN_TOKEN];
  };
  child.kill = () => {};
  const services = [browser, computer];
  const old = await launch(child);
  const pending = tokens => Promise.all(services.map((service, i) => pendingGrant(service, tokens[i])));
  const finish = requests => Promise.all(requests.map(send => send()));
  const duringStop = await pending(old);
  const acrossRestart = await pending(old);
  const stopped = context.stopBackend();
  const late = await finish(duringStop);
  child.emit('exit', 0, null);
  await stopped;
  const ownersAtExit = services.map(service => service.capabilities.activeOwners().size);

  const replacement = await launch(Object.assign(new EventEmitter(), { stdout: new EventEmitter(), stderr: new EventEmitter() }));
  const fresh = await finish(await pending(replacement));
  const delayed = await finish(acrossRestart);
  assert.deepEqual(late.map(reply => reply.status), [403, 403]);
  assert.deepEqual(ownersAtExit, [0, 0]);
  assert.deepEqual(delayed.map(reply => reply.status), [403, 403]);
  assert.deepEqual((await finish(await pending(old))).map(reply => reply.status), [403, 403]);
  assert.equal(browser.capabilities.resolve(fresh[0].capability)?.owner, 'thread-one');
  const claimed = computer.capabilities.claim(fresh[1].capability);
  assert.equal(computer.capabilities.resolve(claimed?.capability)?.owner, 'thread-one');
});

test('a backend crash ends Computer and browser access before any restart, including live voice and unused grants', async t => {
  const { start, child, context } = harness(t);
  const ready = start();
  emitReady(child);
  await ready;
  const { computerUse, agentBrowserCapabilities } = context;
  const { capabilities } = computerUse.service;
  const owner = 'thread-one';
  const control = createComputerControl({
    driver: { kind: 'x11' }, revokeOwner: id => capabilities.revokeOwner(id),
  });
  computerUse.control = control;
  t.after(() => control.stop());
  capabilities.onEnd(() => control.grantsEnded(capabilities.activeOwners()));
  control.liveVoice('start', 'mic', owner);
  const claimed = capabilities.claim(capabilities.grant({ owner }).capability);
  capabilities.grant({ owner: 'thread-two' });
  agentBrowserCapabilities.grant({ owner });
  assert.ok(control.status().voice);
  assert.ok(capabilities.resolve(claimed.capability));
  child.emit('exit', null, 'SIGKILL');
  assert.equal(capabilities.activeOwners().size, 0);
  assert.equal(control.status().active, false);
  assert.equal(agentBrowserCapabilities.activeOwners().size, 0);
});

test('slow backend stays alive and all readiness waiters resume after ten minutes', async t => {
  const { start, child, stopped, logs, entries } = harness(t);
  const ready = start(43210);
  let state = 'pending';
  ready.then(() => { state = 'ready'; }, () => { state = 'failed'; });
  const waiters = [ready.then(value => value), ready.then(value => value)];
  // Attach rejection handlers before advancing the old timeout.
  const results = Promise.allSettled(waiters);
  t.mock.timers.tick(10 * 60 * 1000);
  await Promise.resolve();
  assert.equal(state, 'pending');
  assert.equal(stopped.length, 0);
  child.stdout.emit('data', Buffer.from('Loading backend\r\nGOFER_UI_'));
  child.stdout.emit('data', Buffer.from('READY {"port":43210,"apiToken":"test-token"}\r\n'));
  for (const result of await results) {
    assert.equal(result.status, 'fulfilled');
    assert.equal(result.value.apiBaseUrl, 'http://127.0.0.1:43210');
    assert.equal(result.value.apiToken, 'test-token');
  }
  assert.equal(stopped.length, 0);
  assert.doesNotMatch(logs.join(''), /test-token/);
  assert.doesNotMatch(JSON.stringify(entries), /test-token/);
  assert.ok(entries.some(([level, source, message]) => level === 'info' && source === 'backend' && message === 'Loading backend'));
  assert.ok(entries.some(([level, , message]) => level === 'info' && /^Backend ready at http:\/\/127\.0\.0\.1:43210 after \d+\.\d s$/.test(message)));
});

test('backend log records keep their level and an unexpected exit is an error entry', async t => {
  const { start, child, crashes, entries } = harness(t);
  const ready = start();
  emitReady(child);
  await ready;
  const record = JSON.stringify({ level: 'warn', logger: 'gofer.devices.service', message: 'Phone could not sign in' });
  child.stderr.emit('data', Buffer.from(`GOFER_LOG ${record}\nTraceback (most recent call last):\nValueError: boom\n`));
  child.emit('exit', 1, null);
  t.mock.timers.tick(2000);
  assert.deepEqual(entries.find(entry => entry[3] === 'gofer.devices.service'), ['warn', 'devices', 'Phone could not sign in', 'gofer.devices.service']);
  assert.deepEqual(entries.find(entry => entry[3] === 'stderr'), ['error', 'backend', 'Traceback (most recent call last):\nValueError: boom', 'stderr']);
  assert.match(entries.at(-1)[2], /^Backend stopped unexpectedly after \d+\.\d s \(exit code 1\)$/);
  assert.equal(entries.at(-1)[0], 'error');
  // The crash window shows readable lines, not raw JSON.
  assert.match(crashes[0].message, /WARN gofer\.devices\.service: Phone could not sign in/);
  assert.doesNotMatch(crashes[0].message, /GOFER_LOG/);
});

test('backend spawn errors still reject startup', async t => {
  const { start, child, stopped } = harness(t);
  const rejected = assert.rejects(start(), /spawn failed/);
  child.emit('error', new Error('spawn failed'));
  await rejected;
  assert.equal(stopped.length, 1);
});

test('backend exit before readiness reports stderr even after a long wait', async t => {
  const { start, child, crashes } = harness(t);
  const rejected = assert.rejects(start(), /Unable to open database/);
  t.mock.timers.tick(10 * 60 * 1000);
  child.stderr.emit('data', Buffer.from('Unable to open database'));
  child.emit('exit', 1, null);
  await rejected;
  assert.equal(crashes.length, 0);
});

test('invalid readiness messages still reject startup', async t => {
  const { start, child, stopped } = harness(t);
  const rejected = assert.rejects(start(), /valid port/);
  child.stdout.emit('data', Buffer.from('GOFER_UI_READY {}\n'));
  await rejected;
  assert.equal(stopped.length, 1);
});

test('backend crash after readiness still reaches crash handling', async t => {
  const { start, child, crashes, exits } = harness(t);
  const ready = start();
  emitReady(child);
  await ready;
  child.emit('exit', 1, null);
  // Ctrl+C reaches the backend and Electron together, so a crash waits for a quit to start.
  t.mock.timers.tick(1999);
  assert.equal(crashes.length, 0);
  t.mock.timers.tick(1);
  assert.equal(crashes.length, 1);
  assert.match(crashes[0].message, /Backend exited with code 1/);
  assert.equal(JSON.stringify(exits), JSON.stringify([{ exitCode: 1, signal: null }]));
});

test('feature preview choices persist and fall back to the launch environment', t => {
  const directory = fs.mkdtempSync(path.join(os.tmpdir(), 'raticode-features-'));
  t.after(() => fs.rmSync(directory, { recursive: true, force: true }));
  const file = path.join(directory, 'feature-preview.json');
  const env = { RATICODE_DEVICE_EXPERIMENTAL_NETWORK: '1' };
  assert.deepEqual(readFeatureChoices(file), {});
  // RT Computer Use is off unless chosen or launched with RATICODE_COMPUTER_USE=1.
  assert.deepEqual(featureStates({}, env), { 'device-network': true, 'computer-use': false });
  writeFeatureChoice(file, 'device-network', false);
  assert.deepEqual(readFeatureChoices(file), { 'device-network': false });
  assert.deepEqual(featureStates(readFeatureChoices(file), env), { 'device-network': false, 'computer-use': false });
  writeFeatureChoice(file, 'computer-use', true);
  assert.equal(featureEnv(readFeatureChoices(file), {}).RATICODE_COMPUTER_USE, '1');
  writeFeatureChoice(file, 'computer-use', false);
  assert.equal(featureEnv(readFeatureChoices(file), { RATICODE_COMPUTER_USE: '1' }).RATICODE_COMPUTER_USE, undefined);
  // A choice saved for the removed Organizations preview is ignored, and it can't be set.
  fs.writeFileSync(file, JSON.stringify({ organizations: true, 'device-network': true }));
  assert.deepEqual(readFeatureChoices(file), { 'device-network': true });
  assert.throws(() => writeFeatureChoice(file, 'organizations', true), /Unknown feature preview/);
  assert.throws(() => writeFeatureChoice(file, 'device-network', 'yes'), /Choose on or off/);
  fs.writeFileSync(file, '{not json');
  assert.deepEqual(readFeatureChoices(file), {});
  assert.deepEqual(featureEnv({}, env), env);
});

test('backend lines echoed into a closed terminal stop quietly and stay in the app log', async t => {
  const stderr = closedPipe();
  const { start, child, entries, terminalLog } = harness(t, { stderr });
  const uncaught = [];
  const onUncaught = error => uncaught.push(error);
  process.on('uncaughtException', onUncaught);
  t.after(() => process.removeListener('uncaughtException', onUncaught));
  const ready = start();
  emitReady(child);
  await ready;
  const record = message => `GOFER_LOG ${JSON.stringify({ level: 'info', logger: 'gofer.ui.server', message })}\n`;
  child.stderr.emit('data', Buffer.from(record('Shutting down')));
  await new Promise(resolve => setImmediate(resolve));
  // The same burst the backend writes while Ctrl+C stops it.
  for (let index = 0; index < 50; index += 1) child.stderr.emit('data', Buffer.from(record(`Stopping service ${index}`)));
  child.stderr.emit('data', Buffer.from('KeyboardInterrupt\n'));
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(uncaught.length, 0);
  assert.equal(stderr.writes, 1, 'echo stops after the first failed write');
  assert.deepEqual(terminalLog, [['info', "The terminal stopped reading Raticode's stderr (EPIPE). Later output goes only to the app log."]]);
  assert.ok(entries.some(([, , message]) => message === 'Stopping service 49'));
  assert.ok(entries.some(([, , message]) => message === 'KeyboardInterrupt'));
});

test('a backend stopped by the terminal Ctrl+C is logged, not shown as a crash', async t => {
  // Electron's own SIGINT handler runs before-quit, which sets quitPending; the
  // backend's graceful shutdown on the same SIGINT can finish first or second.
  for (const quitStarts of ['before', 'after']) await t.test(`quit starts ${quitStarts} the backend exits`, async st => {
    const { start, child, crashes, entries, context } = harness(st);
    const ready = start();
    emitReady(child);
    await ready;
    if (quitStarts === 'before') context.quitPending = true;
    child.emit('exit', 0, null);
    if (quitStarts === 'after') { st.mock.timers.tick(500); context.quitPending = true; }
    st.mock.timers.tick(2000);
    assert.equal(crashes.length, 0);
    assert.deepEqual(entries.filter(([level]) => level === 'error'), []);
    assert.match(entries.at(-1)[2], /^Backend stopped after \d+\.\d s \(exit code 0\)$/);
    assert.equal(entries.at(-1)[0], 'info');
    // Kept so a quit cancelled for unsaved files can still say the backend is gone.
    assert.equal(context.backendStoppedDuringQuit, true);
  });
});

test('a restart starts the new backend only after the old one exits and frees the data folder', async t => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  const old = new EventEmitter();
  old.exitCode = null; old.signalCode = null;
  const signals = [];
  old.kill = signal => { signals.push(signal); old.killed = true; };
  const events = [];
  const capabilities = createCapabilityRegistry();
  capabilities.grant({ owner: 'thread-one' });
  const context = {
    agentBrowserService: null,
    computerUse: { service: { capabilities, revokeBackendAccess: capabilities.revokeAll } },
    backendProcess: old, backendPathGrants: { reset() {} }, loggedPathGrants: new Set(),
    agentBrowserCapabilities: { revokeAll() {} }, expectedBackendStops: new WeakSet(),
    closeBackendLogStream() {}, setTimeout, Promise, BACKEND_STOP_WAIT_MS: 5000,
    removeLegacyAgentBrowserConnection() {}, getGoferDataDir: () => '/data',
    workflowShortcuts: { sync: async () => ({}) }, backendErrorWindow: null, mainWindow: null,
    createWindow: () => events.push('window'), createBackendErrorWindow: error => { throw error; },
  };
  vm.createContext(context);
  vm.runInContext(startupSource, context);
  context.startBackend = async () => { events.push('start'); return { apiBaseUrl: 'http://127.0.0.1:1', apiToken: '' }; };
  vm.runInContext(source.slice(source.indexOf('function stopBackend()'), source.indexOf('function createBackendLogStream()')), context);
  vm.runInContext(source.slice(source.indexOf('async function replaceBackendWindow('), source.indexOf('function openLogsFolder()')), context);
  const replaced = context.replaceBackendWindow();
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(signals, ['SIGTERM']);
  assert.equal(capabilities.activeOwners().size, 0, 'Computer access ends before waiting for exit');
  assert.deepEqual(events, []);
  old.emit('exit', 0, null);
  await replaced;
  assert.deepEqual(events, ['start', 'window']);

  // A backend that never reports its exit doesn't hold the restart forever.
  const stuck = new EventEmitter();
  stuck.exitCode = null; stuck.signalCode = null; stuck.kill = () => {};
  context.backendProcess = stuck;
  events.length = 0;
  const later = context.replaceBackendWindow();
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(events, []);
  t.mock.timers.tick(5000);
  await later;
  assert.deepEqual(events, ['start', 'window']);
});

test('Computer starts with Auto mode and remembers the first choice across preview changes', t => {
  const directory = fs.mkdtempSync(path.join(os.tmpdir(), 'raticode-features-'));
  t.after(() => fs.rmSync(directory, { recursive: true, force: true }));
  const file = path.join(directory, 'feature-preview.json');
  const first = writeFeatureChoice(file, 'computer-use', true);
  assert.equal(featureStates(first, {})['computer-auto'], true);
  const original = computerPermissions(file);
  assert.equal(original.auto, true);
  assert.equal(original.seen, false, 'existing preview users also see the notice');
  original.save(false);
  writeFeatureChoice(file, 'device-network', true);
  writeFeatureChoice(file, 'computer-use', false);
  assert.equal(featureStates(readFeatureChoices(file), {})['computer-auto'], undefined);
  writeFeatureChoice(file, 'computer-use', true);
  const manual = computerPermissions(file);
  assert.equal(manual.auto, false);
  assert.equal(manual.seen, true);
  writeFeatureChoice(file, 'computer-auto', true);
  assert.equal(manual.auto, false, 'current session keeps its mode');
  assert.equal(computerPermissions(file).auto, true);
  assert.equal(computerPermissions(file).seen, true);
});

test('RT Computer Use has no action limit until one is set, and keeps a set limit across preview changes', t => {
  const directory = fs.mkdtempSync(path.join(os.tmpdir(), 'raticode-features-'));
  t.after(() => fs.rmSync(directory, { recursive: true, force: true }));
  const file = path.join(directory, 'feature-preview.json');
  assert.equal(computerActionLimit(file), 0);
  const on = writeFeatureChoice(file, 'computer-use', true);
  assert.equal(featureStates(on, {})['computer-action-limit'], 0, 'off by default');
  writeFeatureChoice(file, 'computer-action-limit', 500);
  assert.equal(computerActionLimit(file), 500);
  assert.equal(featureStates(readFeatureChoices(file), {})['computer-action-limit'], 500);
  writeFeatureChoice(file, 'computer-use', false);
  assert.equal(featureStates(readFeatureChoices(file), {})['computer-action-limit'], undefined);
  writeFeatureChoice(file, 'computer-use', true);
  assert.equal(computerActionLimit(file), 500);
  for (const bad of [0, -1, 1.5, 100_001, '300', true, null]) {
    assert.throws(() => writeFeatureChoice(file, 'computer-action-limit', bad), /whole number of actions from 1 to 100,000/);
  }
  writeFeatureChoice(file, 'computer-action-limit', false);
  assert.equal(computerActionLimit(file), 0);
  assert.equal('computer-action-limit' in JSON.parse(fs.readFileSync(file, 'utf8')), false);
  // A hand-edited file with a bad value reads as no limit.
  fs.writeFileSync(file, JSON.stringify({ 'computer-use': true, 'computer-action-limit': 'lots' }));
  assert.equal(computerActionLimit(file), 0);
});
