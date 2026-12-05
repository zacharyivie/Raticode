require("./test-tmp.cjs");
// What Raticode says when Chrome, Edge or Firefox stops before it is ready.
// The browsers here are fake processes handed to the engines' spawn.
const test = require("node:test");
const assert = require("node:assert/strict");
const { EventEmitter } = require("node:events");
const { PassThrough } = require("node:stream");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { createChromiumEngine } = require("../chromium-engine.cjs");
const { createFirefoxEngine } = require("../firefox-engine.cjs");

// What Chrome writes when Ubuntu 23.10+ blocks its sandbox: the FATAL line,
// then crash-reporter noise and the stack of the abort.
const NO_SANDBOX_STDERR = [
  "[4012:4012:1202/101500.123456:FATAL:content/browser/zygote_host/zygote_host_impl_linux.cc:128] No usable sandbox! If you are running on Ubuntu 23.10+ or another Linux distro that has disabled unprivileged user namespaces with AppArmor, see https://chromium.googlesource.com/chromium/src/+/main/docs/security/apparmor-userns-restrictions.md.",
  "[0100/000000.512:ERROR:third_party/crashpad/crashpad/util/file/file_io_posix.cc:145] open /sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq: No such file or directory (2)",
  "[0100/000000.513:ERROR:third_party/crashpad/crashpad/util/linux/ptracer.cc:567] ptrace: Operation not permitted (1)",
  "#0 0x55d0c3a1b2c3 (/opt/google/chrome/chrome+0xb1b2c3)",
  "#1 0x55d0c3a0e4f5 (/opt/google/chrome/chrome+0xb0e4f5)",
  "#2 0x55d0c3a0f6a7 (/opt/google/chrome/chrome+0xb0f6a7)",
  "",
].join("\n");

// A fake Chrome process: stderr and the DevTools pipe on fds 3 and 4. `stop`
// runs once the engine has spawned it.
function fakeChrome(stop) {
  const launches = [];
  const spawnFake = (executable, args, options) => {
    const child = new EventEmitter();
    child.stderr = new PassThrough();
    const fromChrome = new PassThrough();
    child.stdio = [null, null, child.stderr, new PassThrough(), fromChrome];
    child.exitCode = null;
    child.signalCode = null;
    child.killed = [];
    child.kill = (signal) => { child.killed.push(signal || "SIGTERM"); return true; };
    child.exit = (code, signal) => {
      child.exitCode = code;
      child.signalCode = signal;
      child.stderr.end();
      child.emit("exit", code, signal);
    };
    launches.push({ executable, args, options, child });
    setImmediate(() => stop(child, fromChrome));
    return child;
  };
  return { launches, spawn: spawnFake };
}

test("a Chrome that stops at start because it has no sandbox says so, with its FATAL line and the signal", async () => {
  const dataDir = fs.mkdtempSync(path.join(os.tmpdir(), "chrome-no-sandbox-"));
  const fake = fakeChrome((child, fromChrome) => {
    child.stderr.write(NO_SANDBOX_STDERR);
    // Chrome's pipe closes as it aborts; the exit comes a moment later.
    fromChrome.destroy();
    setTimeout(() => child.exit(null, "SIGABRT"), 100);
  });
  try {
    const engine = createChromiumEngine({ dataDir, find: () => "/usr/bin/google-chrome-fake", spawn: fake.spawn, platform: "linux", env: {} });
    const error = await engine.ensure().then(() => null, (reason) => reason);
    assert.ok(error, "starting Chrome should fail");
    assert.match(error.message, /^Chrome exited before it was ready \(SIGABRT\)\. No usable sandbox! /);
    assert.match(error.message, /Chrome can't start its sandbox on this computer, which Ubuntu 23\.10 and later cause by restricting unprivileged user namespaces\.$/);
    assert.doesNotMatch(error.message, /closed the connection|crashpad|#\d 0x|FATAL:/);
    assert.equal(fake.launches.length, 1);
    assert.ok(!fake.launches[0].args.includes("--no-sandbox"), "Raticode must not turn Chrome's sandbox off");
    assert.equal(engine.status().running, false);
  } finally {
    fs.rmSync(dataDir, { recursive: true, force: true });
  }
});

test("a Chrome whose pipe closes at start but doesn't exit is stopped after two seconds", async () => {
  const dataDir = fs.mkdtempSync(path.join(os.tmpdir(), "chrome-pipe-closed-"));
  const fake = fakeChrome((child, fromChrome) => { fromChrome.destroy(); });
  try {
    const engine = createChromiumEngine({ dataDir, find: () => "/usr/bin/google-chrome-fake", spawn: fake.spawn, platform: "linux", env: {} });
    const started = Date.now();
    await assert.rejects(engine.ensure(), /Chrome closed the connection\./);
    assert.ok(Date.now() - started >= 1900, "the engine should wait for Chrome's exit first");
    assert.deepEqual(fake.launches[0].child.killed, ["SIGKILL"]);
  } finally {
    fs.rmSync(dataDir, { recursive: true, force: true });
  }
});

test("a Firefox that stops at start shows its ERROR line, not the noise after it", async () => {
  const dataDir = fs.mkdtempSync(path.join(os.tmpdir(), "firefox-stops-"));
  const spawnFake = () => {
    const child = new EventEmitter();
    child.stderr = new PassThrough();
    child.kill = () => true;
    setImmediate(() => {
      child.stderr.end([
        "[Parent 4012, Main Thread] ERROR: Couldn't open the profile folder: Permission denied",
        "ATTENTION: default value of option mesa_glthread overridden by environment.",
        "console.warn: services.settings: Ignoring preference override of remote settings server",
        "[GFX1-]: glxtest: libEGL missing",
        "Exiting due to channel error.",
        "",
      ].join("\n"));
      setTimeout(() => child.emit("exit", 1, null), 20);
    });
    return child;
  };
  try {
    const engine = createFirefoxEngine({ dataDir, find: () => "/usr/bin/firefox-fake", spawn: spawnFake, watchdog: false });
    await assert.rejects(engine.ensure(), (error) => {
      assert.equal(error.message, "Firefox exited before it was ready (1). [Parent 4012, Main Thread] ERROR: Couldn't open the profile folder: Permission denied");
      return true;
    });
  } finally {
    fs.rmSync(dataDir, { recursive: true, force: true });
  }
});
