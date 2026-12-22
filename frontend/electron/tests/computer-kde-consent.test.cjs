require("./test-tmp.cjs");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { spawnSync } = require("node:child_process");
const test = require("node:test");
const { tempFolder } = require("./temp-folder.cjs");

const linux = { skip: process.platform !== "linux" };
const first = "0123456789abcdef123456";
const second = "fedcba9876543210abcdef";
const streams = [[32, 20, 0, 20, 20]];

function fixture(t, { offline = false } = {}) {
  const { createKdeConsent } = require("../computer-kde-consent.cjs");
  const data = tempFolder("kde-consent-", t);
  const calls = [];
  const revoked = [];
  const connectBus = async () => ({
    call: async request => {
      if (offline) throw new Error("Could not delete " + request.body[1]);
      revoked.push(request);
    },
    close() {},
  });
  const open = (profile = "one") => createKdeConsent({ dataDir: () => data, userData: path.join(data, profile), connectBus });
  const start = (consent, restoreToken) => consent.start({
    call: async (...args) => { calls.push(args); return { streams, restoreToken }; },
  }, () => true);
  return { data, open, start, calls, revoked, connectBus };
}

test("disabling RT Computer Use on X11 or without a driver forgets the profile's KDE consent", linux, async t => {
  const main = fs.readFileSync(path.join(__dirname, "../main.js"), "utf8");
  const end = main.indexOf("\n}\n", main.indexOf("async function setFeaturePreview("));
  const source = main.slice(main.indexOf("function featurePreviewFile()"), end + 2);
  const { createKdeConsent } = require("../computer-kde-consent.cjs");
  for (const computerUse of [{ support: { kind: "x11" } }, null]) {
    const { data, open, start, revoked, connectBus } = fixture(t);
    const profile = path.join(data, "one");
    const consent = open();
    await consent.set(true);
    await start(consent, first);
    const context = {
      ...require("../feature-preview.cjs"), path, process: { platform: "linux", env: {} }, computerUse,
      getGoferDataDir: () => data, app: { getPath: () => profile },
      createKdeConsent: options => createKdeConsent({ ...options, connectBus }),
      prepareLifecycle: async () => true, restartBackendInPlace: async () => {},
    };
    vm.runInNewContext(source, context);
    context.writeFeatureChoice(context.featurePreviewFile(), "computer-use", true);
    assert.equal(context.featurePreview()["computer-kde"], undefined);
    const result = await context.setFeaturePreview(null, { id: "computer-use", enabled: false });
    assert.equal(result.revoked, true);
    assert.deepEqual(revoked.map(r => r.body), [["remote-desktop", first]]);
    context.computerUse = { kdeConsent: open() };
    const { features } = await context.setFeaturePreview(null, { id: "computer-use", enabled: true });
    assert.equal(features["computer-kde"], false);
    assert.equal(features["computer-kde-saved"], false);
  }
});

test("KDE setup failure before SelectDevices leaves the token revocable across restart, never restorable", linux, async t => {
  for (const freshRequest of [false, true]) {
    const { open, start, calls, revoked } = fixture(t);
    const consent = open();
    await consent.set(true);
    await start(consent, first);
    await assert.rejects(consent.start({ call: async (...args) => {
      calls.push(args);
      throw new Error("CreateSession failed");
    } }, () => true), /CreateSession failed/);
    assert.deepEqual(calls, [["start", true, ""], ["start", true, first]]);
    const restarted = open();
    assert.deepEqual(restarted.status(), { enabled: true, saved: false });
    if (freshRequest) {
      await start(restarted, second);
      assert.deepEqual(calls.slice(2), [["start", true, ""]]);
    }
    assert.equal(await restarted.set(false), true);
    assert.deepEqual(revoked.map(r => r.body), (freshRequest ? [first, second] : [first]).map(token => ["remote-desktop", token]));
    assert.deepEqual(open().status(), { enabled: false, saved: false });
  }
});

test("KDE keeps the previous deletion request when the store is offline and a new session starts", linux, async t => {
  const { open, start, calls } = fixture(t, { offline: true });
  const consent = open();
  await consent.set(true);
  await start(consent, first);
  await assert.rejects(consent.start({ call: async () => { throw new Error("helper exited"); } }, () => true), /helper exited/);
  await start(open(), second);
  assert.deepEqual(calls.at(-1), ["start"], "only fresh, temporary access while cleanup is unconfirmed");
  assert.deepEqual(open().status(), { enabled: true, saved: false });
  assert.equal(await open().set(false), false, "forget reports that portal removal could not be confirmed");
  assert.equal(open().status().enabled, false);
});

test("KDE consent defaults to fresh, rotates once across restarts and forgets only this profile", linux, async t => {
  const { data, open, start, calls, revoked } = fixture(t);
  const consent = open();
  assert.deepEqual(consent.status(), { enabled: false, saved: false });
  assert.deepEqual(await start(consent, first), streams);
  assert.deepEqual(calls.pop(), ["start"]);
  assert.deepEqual(fs.readdirSync(data), []);
  await consent.set(true);
  assert.deepEqual(await start(consent, first), streams);
  assert.deepEqual(calls.pop(), ["start", true, ""]);
  const folder = path.join(data, "computer-grants");
  const [file] = fs.readdirSync(folder);
  assert.equal(fs.statSync(folder).mode & 0o777, 0o700);
  assert.equal(fs.statSync(path.join(folder, file)).mode & 0o777, 0o600);
  assert.deepEqual(open().status(), { enabled: true, saved: true });
  await start(open("two"), second);
  assert.deepEqual(calls.pop(), ["start"]);
  const restarted = open();
  await start(restarted, second);
  assert.deepEqual(calls.pop(), ["start", true, first]);
  assert.equal(await restarted.set(false), true);
  assert.deepEqual(revoked.map(r => [r.member, r.body]), [["Delete", ["remote-desktop", second]]]);
  assert.deepEqual(fs.readdirSync(folder), []);
  await start(open(), first);
  assert.deepEqual(calls.pop(), ["start"]);
});

test("KDE never retries a denied restore or reuses a spent or missing token", linux, async t => {
  const { open, start, calls } = fixture(t);
  const consent = open();
  await consent.set(true);
  await start(consent, first);
  await assert.rejects(consent.start({ call: async (...args) => {
    calls.push(args);
    assert.equal(open().status().saved, false);
    throw new Error("KDE didn't grant desktop sharing.");
  } }, () => true), /didn't grant/);
  assert.deepEqual(calls, [["start", true, ""], ["start", true, first]]);
  await start(open(), second);
  await start(open(), undefined);
  await start(open(), "bad\ntoken");
  assert.deepEqual(calls.slice(2), [["start", true, ""], ["start", true, second], ["start", true, ""]]);
  assert.equal(open().status().saved, false);
});

test("KDE ignores damaged or exposed credentials, refuses symlinks and forgets locally if the store is offline", linux, async t => {
  const { open, start, data, calls } = fixture(t, { offline: true });
  const consent = open();
  await assert.rejects(consent.set("true"), /on or off/);
  await consent.set(true);
  await start(consent, first);
  const folder = path.join(data, "computer-grants");
  const file = path.join(folder, fs.readdirSync(folder)[0]);
  fs.chmodSync(file, 0o644);
  await start(open(), second);
  assert.deepEqual(calls.pop(), ["start"]);
  fs.chmodSync(file, 0o600);
  const other = path.join(data, "other.key");
  fs.renameSync(file, other);
  fs.symlinkSync(other, file);
  assert.equal(open().status().enabled, false);
  await consent.set(true);
  assert.equal(JSON.parse(fs.readFileSync(other, "utf8")).token, first);
  fs.writeFileSync(file, "{");
  assert.equal(open().status().enabled, false);
  await consent.set(true);
  await start(consent, second);
  assert.equal(await consent.set(false), false);
  assert.equal(fs.existsSync(file), false);
  assert.deepEqual(open().status(), { enabled: false, saved: false });
});

test("KDE forget and Stop during Start cannot save a late reply or race another restore", linux, async t => {
  for (const forget of [true, false]) {
    const { open, start, revoked } = fixture(t);
    const consent = open();
    await consent.set(true);
    await start(consent, first);
    let active = true;
    const reply = Promise.withResolvers();
    const pending = consent.start({ call: () => reply.promise }, () => active);
    await assert.rejects(start(consent, second), /progress/);
    if (forget) {
      await consent.set(false);
      await consent.set(true);
      assert.deepEqual(revoked[0].body, ["remote-desktop", first]);
    } else active = false;
    reply.resolve({ streams, restoreToken: second });
    await assert.rejects(pending, /ended/);
    assert.deepEqual(open().status(), { enabled: true, saved: false });
  }
});

// Exercise the actual Python request builder without opening the session bus,
// importing PyGObject or accessing any desktop. Only the portal replies are fake.
test("KDE helper uses RemoteDesktop v2 only, with no persistence on ScreenCast or older portals", linux, () => {
  const code = fs.readFileSync(path.join(__dirname, "../computer-wayland.py"), "utf8");
  const check = spawnSync("python3", ["-I", "-c", `
import ast, sys, uuid
tree = ast.parse(sys.stdin.read())
tree.body = [node for node in tree.body if isinstance(node, ast.FunctionDef)]
exec(compile(tree, 'computer-wayland.py', 'exec'))
desktop, root, remote, cast = 'desktop', '/', 'RemoteDesktop', 'ScreenCast'
variant = lambda kind, value: (kind, value)
def call(service, path, interface, method, args):
    assert (interface, method, args) == ('org.freedesktop.DBus.Properties', 'Get', ('(ss)', (remote, 'version')))
    if version is None:
        raise RuntimeError('unavailable')
    return (version,)
def request(interface, method, signature, *args, **opts):
    requests.append((interface, method, opts))
    return dict(session_handle='/session', devices=devices, restore_token='new',
                streams=[(7, dict(source_type=1, position=(0,0), size=(20,20)))])
for version, args, expected in [
    (2, [], {}),
    (1, [True, 'old'], {}),
    (None, [True, 'old'], {}),
    (2, [True, ''], dict(persist_mode=('u', 2))),
    (2, [True, 'old'], dict(persist_mode=('u', 2), restore_token=('s', 'old'))),
]:
    devices, requests = 3, []
    result = dispatch('start', args)
    assert requests[1] == (remote, 'SelectDevices', dict(types=('u', 3), **expected))
    assert requests[2] == (cast, 'SelectSources', dict(types=('u', 1), multiple=('b', True), cursor_mode=('u', 1)))
    assert result['streams'] == [(7,0,0,20,20)]
    assert result['restoreToken'] == ('new' if expected else '')
devices = 1
try:
    dispatch('start', [True, 'old'])
except RuntimeError:
    pass
else:
    raise AssertionError('accepted missing pointer permission')
`], { input: code, encoding: "utf8" });
  assert.equal(check.status, 0, check.stderr);
});
