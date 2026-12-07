// Skips a real Chrome or Edge test where Chrome can't start its sandbox, and only there.
//
// Raticode never starts Chrome with --no-sandbox, and Chrome's sandbox on Linux needs an
// unprivileged user namespace. Some agent sandboxes refuse those, as does Ubuntu 23.10+
// AppArmor, and then every Chrome start ends with "No usable sandbox!". A test is skipped
// only when both hold: `unshare -Ur true` fails here, and the test's error is that start
// error. On a computer that can make a user namespace the same error still fails the test,
// so a change that breaks how Raticode starts Chrome can't hide behind the skip. Tests that
// only some agent sandboxes break skip by name the same way for Unix sockets
// (terminal-editor.test.cjs, fake-desktop-bus.cjs).
const { spawnSync } = require("node:child_process");

const START_ERROR = /(\w+) exited before it was ready[^\n]*No usable sandbox/;

/**
 * Why this process can't make an unprivileged user namespace, or null when it can or
 * when that can't be told (not Linux, or no `unshare`), so nothing is skipped on a guess.
 */
function userNamespaceRefusal({ platform = process.platform, run = spawnSync } = {}) {
  if (platform !== "linux") return null;
  const result = run("unshare", ["-Ur", "true"], { encoding: "utf8", timeout: 10000 });
  if (result.error) return null;
  if (result.status === 0) return null;
  const said = String(result.stderr || "").trim().split("\n").pop();
  return said || `exit ${result.status ?? result.signal}`;
}

let refusal;
function cachedRefusal() {
  if (refusal === undefined) refusal = userNamespaceRefusal();
  return refusal;
}

// The browser named in the start error, looked for in the error itself, what it wraps,
// and what an assertion compared, for a test that expected some other page error and got
// Chrome's start error instead. Null when there is no such error.
function startErrorIn(error) {
  const seen = new Set();
  for (let current = error; current && !seen.has(current); ) {
    seen.add(current);
    const match = START_ERROR.exec(String(current.message ?? current));
    if (match) return match[1];
    current = current.cause || (current.actual instanceof Error ? current.actual : null);
  }
  return null;
}

/** The skip reason for this error, or null when the test should fail with it. */
function noSandboxSkipReason(error, probe = cachedRefusal) {
  const browser = startErrorIn(error);
  if (!browser) return null;
  const refused = probe();
  if (!refused) return null;
  return `${browser} has no usable sandbox here: this environment can't create an unprivileged user namespace (unshare -Ur true: ${refused})`;
}

/**
 * Wraps the function of a test that starts a real Chrome or Edge, as
 * `test(name, options, skipWithoutChromeSandbox(async () => {...}))`, so the error above
 * skips it instead of failing it.
 */
function skipWithoutChromeSandbox(fn, probe = cachedRefusal) {
  return async function chromeSandboxed(t, ...rest) {
    try {
      return await fn.call(this, t, ...rest);
    } catch (error) {
      const reason = noSandboxSkipReason(error, probe);
      if (!reason) throw error;
      t.skip(reason);
    }
  };
}

module.exports = { userNamespaceRefusal, noSandboxSkipReason, skipWithoutChromeSandbox };
