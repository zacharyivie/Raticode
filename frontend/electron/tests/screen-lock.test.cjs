const assert = require("node:assert/strict");
const test = require("node:test");

const { screenLocked } = require("../screen-lock.cjs");

test("Linux asks logind about this session, and anything but yes means not locked", async () => {
  const asked = [];
  const answer = (error, stdout) => (program, args, options, done) => { asked.push([program, ...args]); done(error, stdout); };
  assert.equal(await screenLocked({ platform: "linux", env: { XDG_SESSION_ID: "3" }, run: answer(null, "yes\n") }), true);
  assert.equal(await screenLocked({ platform: "linux", env: {}, run: answer(null, "no\n") }), false);
  assert.equal(await screenLocked({ platform: "linux", env: {}, run: answer(new Error("no loginctl"), "") }), false);
  assert.deepEqual(asked.map(call => call.slice(0, 3)), [["loginctl", "show-session", "3"], ["loginctl", "show-session", "auto"], ["loginctl", "show-session", "auto"]]);
});

test("macOS and Windows ask Electron", async () => {
  const says = state => ({ getSystemIdleState: () => state });
  assert.equal(await screenLocked({ platform: "darwin", powerMonitor: says("locked") }), true);
  assert.equal(await screenLocked({ platform: "win32", powerMonitor: says("active") }), false);
  assert.equal(await screenLocked({ platform: "win32" }), false);
});
