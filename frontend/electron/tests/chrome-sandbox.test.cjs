const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { userNamespaceRefusal, noSandboxSkipReason, skipWithoutChromeSandbox } = require("./chrome-sandbox.cjs");

// What chromium-engine.cjs throws when Chrome aborts at start for want of a sandbox.
const START_ERROR = new Error("Chrome exited before it was ready (SIGABRT). No usable sandbox! If you are running on Ubuntu 23.10+ … Chrome can't start its sandbox on this computer, which Ubuntu 23.10 and later cause by restricting unprivileged user namespaces.");
const REFUSED = () => "unshare: unshare failed: Operation not permitted";
const ALLOWED = () => null;

test("unshare's refusal is the reason, and an unknown answer never counts as a refusal", () => {
  const calls = [];
  const run = (result) => (command, args) => { calls.push([command, ...args]); return result; };
  assert.equal(userNamespaceRefusal({ platform: "linux", run: run({ status: 1, stderr: "unshare: unshare failed: Operation not permitted\n" }) }), "unshare: unshare failed: Operation not permitted");
  assert.deepEqual(calls[0], ["unshare", "-Ur", "true"]);
  assert.equal(userNamespaceRefusal({ platform: "linux", run: run({ status: 0, stderr: "" }) }), null);
  assert.equal(userNamespaceRefusal({ platform: "linux", run: run({ status: 1, stderr: "" }) }), "exit 1");
  assert.equal(userNamespaceRefusal({ platform: "linux", run: run({ error: Object.assign(new Error("spawn unshare ENOENT"), { code: "ENOENT" }) }) }), null);
  assert.equal(userNamespaceRefusal({ platform: "darwin", run: () => assert.fail("not run off Linux") }), null);
});

test("Chrome's no-sandbox start error skips only where user namespaces are refused", () => {
  const reason = noSandboxSkipReason(START_ERROR, REFUSED);
  assert.match(reason, /^Chrome has no usable sandbox here: this environment can't create an unprivileged user namespace \(unshare -Ur true: unshare: unshare failed: Operation not permitted\)$/);
  // A computer that can make namespaces: the same error is a real failure.
  assert.equal(noSandboxSkipReason(START_ERROR, ALLOWED), null);
  // Any other error fails, namespaces or not.
  assert.equal(noSandboxSkipReason(new Error("Chrome exited before it was ready (exit 1). Missing libnss3.so"), REFUSED), null);
  assert.equal(noSandboxSkipReason(new Error("the tab did not come back"), REFUSED), null);
  assert.equal(noSandboxSkipReason(undefined, REFUSED), null);
});

test("the start error is found inside a failed assertion or a wrapping error", () => {
  let assertion;
  try { assert.match(String(START_ERROR), /ERR_CERT_AUTHORITY_INVALID/); } catch (error) { assertion = error; }
  assert.ok(noSandboxSkipReason(assertion, REFUSED));
  assert.ok(noSandboxSkipReason(new Error("the helper failed", { cause: START_ERROR }), REFUSED));
  assert.ok(noSandboxSkipReason(new Error(`helper exited 2: ${START_ERROR.stack}`), REFUSED));
  assert.match(noSandboxSkipReason(new Error(START_ERROR.message.replaceAll("Chrome", "Edge")), REFUSED), /^Edge has no usable sandbox here: /);
});

test("a wrapped test is skipped with the reason, or fails with its own error", async () => {
  const skipped = [];
  const t = { skip: (reason) => skipped.push(reason) };
  await skipWithoutChromeSandbox(async () => { throw START_ERROR; }, REFUSED)(t);
  assert.equal(skipped.length, 1);
  assert.match(skipped[0], /unprivileged user namespace/);
  await assert.rejects(skipWithoutChromeSandbox(async () => { throw START_ERROR; }, ALLOWED)(t), START_ERROR);
  await assert.rejects(skipWithoutChromeSandbox(async () => { throw new Error("frames never came"); }, REFUSED)(t), /frames never came/);
  assert.equal(await skipWithoutChromeSandbox(async (context) => context === t, REFUSED)(t), true);
  assert.equal(skipped.length, 1);
});

test("every test that starts a real Chrome or Edge is wrapped", () => {
  for (const name of ["chrome-browser", "chrome-signin", "edge-browser", "stream-agent-actions", "stream-agent-guards", "stream-tab-media", "stream-tab-sound"]) {
    const source = fs.readFileSync(path.join(__dirname, `${name}.test.cjs`), "utf8");
    assert.match(source, /require\("\.\/chrome-sandbox\.cjs"\)/, name);
    // Tests gated on a real browser being installed are the ones that start it.
    const gated = source.split("\n").filter((line) => /^\s*test\(.*, (?:realChrome|realEdge|realWindow|skip|\{ skip: (?:ENGINES|browser)[^}]*\}), (?:skipWithoutChromeSandbox\()?async/.test(line));
    assert.ok(gated.length, `${name} has real-browser tests`);
    for (const line of gated) assert.match(line, /, skipWithoutChromeSandbox\(async /, `${name}: ${line.trim().slice(0, 80)}`);
  }
});
