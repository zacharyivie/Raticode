// Tests that start their own Xvfb, dbus-daemon or real main.js (chrome-signin,
// firefox-signin, gecko-rem-control, main-window-place) are skipped by name where this
// process can't listen on a Unix socket, run where it can, and end soon with the reason
// when their display can't start.
const test = require("node:test");
const assert = require("node:assert/strict");
const { spawnSync } = require("node:child_process");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { skipWithoutUnixSockets, unixSocketRefusal } = require("./fake-desktop-bus.cjs");
const { startXvfb } = require("./background-display.cjs");

function fakeTest() {
  const skipped = [];
  return { skipped, skip: (reason) => skipped.push(reason) };
}

test("a real-display test runs where Unix sockets work", async () => {
  const t = fakeTest();
  assert.equal(await skipWithoutUnixSockets(t, async () => null), null);
  assert.deepEqual(t.skipped, []);
});

test("a real-display test is skipped with the reason where Unix sockets are refused", async () => {
  const t = fakeTest();
  const reason = "this sandbox refuses to listen on a Unix socket (EPERM)";
  assert.equal(await skipWithoutUnixSockets(t, async () => reason), reason);
  assert.deepEqual(t.skipped, [reason]);
});

test("the socket check's reason names Unix sockets", async () => {
  const reason = await unixSocketRefusal();
  if (reason !== null) assert.match(reason, /Unix socket/);
});

// A stand-in for Xvfb that fails the way it does where sockets are refused.
function failingXvfb(t) {
  const bin = fs.mkdtempSync(path.join(os.tmpdir(), "raticode-fake-xvfb-"));
  t.after(() => fs.rmSync(bin, { recursive: true, force: true }));
  const xvfb = path.join(bin, "Xvfb");
  fs.writeFileSync(xvfb, "#!/bin/sh\necho '_XSERVTransMakeAllCOTSServerListeners: socket() failed' >&2\necho 'Fatal server error: Cannot establish any listening sockets' >&2\nexit 1\n", { mode: 0o755 });
  return { bin, xvfb };
}

test("a display that can't start says how Xvfb ended and what it printed", async (t) => {
  const { xvfb } = failingXvfb(t);
  const started = Date.now();
  const { ready } = startXvfb(":7319", { command: xvfb });
  await assert.rejects(ready, /Xvfb ended \(exit 1\) before opening its socket \/tmp\/\.X11-unix\/X7319: Fatal server error: Cannot establish any listening sockets/);
  assert.ok(Date.now() - started < 5000);
});

test("gecko-rem-control ends within 30 s and prints the error when its display can't start", (t) => {
  const { bin } = failingXvfb(t);
  // Passes the socket check, so the test goes on to start its site and display.
  const preload = path.join(bin, "sockets-allowed.cjs");
  fs.writeFileSync(preload, `require(${JSON.stringify(path.join(__dirname, "fake-desktop-bus.cjs"))}).skipWithoutUnixSockets = async () => null;\n`);
  // Only found, never started: the display fails first.
  const firefox = path.join(bin, "firefox");
  fs.writeFileSync(firefox, "#!/bin/sh\nexit 1\n", { mode: 0o755 });
  // A child that sees this run's test context would skip its own files.
  const env = { ...process.env, PATH: `${bin}${path.delimiter}${process.env.PATH}`, RATICODE_FIREFOX_PATH: firefox, NO_COLOR: "1" };
  for (const name of ["NODE_TEST_CONTEXT", "FORCE_COLOR", "RATICODE_SKIP_FIREFOX_TESTS"]) delete env[name];
  const started = Date.now();
  const result = spawnSync(process.execPath, ["--require", preload, "--test", "--test-reporter=spec", path.join(__dirname, "gecko-rem-control.test.cjs")], { encoding: "utf8", env, timeout: 60000, killSignal: "SIGKILL" });
  const seconds = (Date.now() - started) / 1000;
  const output = `${result.stdout}${result.stderr}`;
  assert.equal(result.signal, null, `still running after ${seconds} s\n${output}`);
  assert.ok(seconds < 30, `took ${seconds} s\n${output}`);
  assert.notEqual(result.status, 0, output);
  assert.match(output, /Xvfb ended \(exit 1\) before giving its display number: Fatal server error: Cannot establish any listening sockets/, output);
});

// Xvfb's crash report ends with a bare "(EE)" line, after the line that names the cause.
test("a crashed display names the cause, not Xvfb's closing (EE)", async (t) => {
  const bin = fs.mkdtempSync(path.join(os.tmpdir(), "raticode-fake-xvfb-"));
  t.after(() => fs.rmSync(bin, { recursive: true, force: true }));
  const xvfb = path.join(bin, "Xvfb");
  fs.writeFileSync(xvfb, "#!/bin/sh\nprintf '(EE) \\nFatal server error:\\n(EE) Caught signal 11 (Segmentation fault). Server aborting\\n(EE) \\n' >&2\nkill -ABRT $$\n", { mode: 0o755 });
  const { ready } = startXvfb(":7319", { command: xvfb });
  await assert.rejects(ready, /Xvfb ended \(exit SIGABRT\) before opening its socket \/tmp\/\.X11-unix\/X7319: Caught signal 11 \(Segmentation fault\)\. Server aborting$/);
});

test("a test's extra arguments reach Xvfb after the defaults", async (t) => {
  const bin = fs.mkdtempSync(path.join(os.tmpdir(), "raticode-fake-xvfb-"));
  t.after(() => fs.rmSync(bin, { recursive: true, force: true }));
  const xvfb = path.join(bin, "Xvfb");
  fs.writeFileSync(xvfb, "#!/bin/sh\necho \"args: $*\" >&2\nexit 1\n", { mode: 0o755 });
  const { ready } = startXvfb(":7319", { command: xvfb, screen: "640x480x24", args: ["-extension", "GLX"] });
  await assert.rejects(ready, /: args: :7319 -screen 0 640x480x24 -nolisten tcp -extension GLX$/);
});
