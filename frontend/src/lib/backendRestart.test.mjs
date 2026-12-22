import assert from "node:assert/strict";
import test from "node:test";

import { backendRestartView } from "./backendRestart.js";

const states = view => view.steps.map(step => `${step.id}:${step.state}`);

test("nothing restarting shows nothing", () => {
  assert.equal(backendRestartView(null), null);
  assert.equal(backendRestartView({}), null);
  assert.equal(backendRestartView({ step: "something-else" }), null);
});

test("each restart step marks the ones before it done", () => {
  const stopping = backendRestartView({ step: "stopping", reason: "feature-preview" });
  assert.equal(stopping.title, "Restarting the backend");
  assert.match(stopping.detail, /Feature Preview changed/);
  assert.match(stopping.detail, /Your window and open work stay as they are/);
  assert.deepEqual(states(stopping), ["stopping:active", "starting:waiting", "ready:waiting"]);

  const starting = backendRestartView({ step: "starting", reason: "restart" });
  assert.match(starting.detail, /as you asked/);
  assert.deepEqual(states(starting), ["stopping:done", "starting:active", "ready:waiting"]);

  const ready = backendRestartView({ step: "ready", reason: "restart" });
  assert.equal(ready.title, "The backend is ready");
  assert.deepEqual(states(ready), ["stopping:done", "starting:done", "ready:done"]);
  assert.equal(ready.failed, false);
});

test("a failed start marks the start step failed and shows why", () => {
  const failed = backendRestartView({ step: "failed", reason: "restart", message: "Port in use" });
  assert.equal(failed.failed, true);
  assert.equal(failed.title, "The backend didn't start");
  assert.equal(failed.output, "Port in use");
  assert.equal(failed.detail, "Open logs has the whole error.");
  assert.equal(failed.retry, "Restart backend");
  assert.deepEqual(states(failed), ["stopping:done", "starting:failed", "ready:waiting"]);
  // With the window on screen no backend error window opens, so the overlay doesn't point to one.
  assert.equal(backendRestartView({ step: "failed" }).detail, "Open logs has what went wrong.");
  assert.equal(backendRestartView({ step: "starting", reason: "restart" }).retry, undefined);
});

test("a backend that didn't start at launch shows its error with Try again and no restart steps", () => {
  const startup = backendRestartView({ step: "failed", reason: "startup", message: "Another Raticode is using this data folder.\nRemove it or quit that copy." });
  assert.equal(startup.failed, true);
  assert.equal(startup.title, "The backend didn't start");
  assert.equal(startup.output, "Another Raticode is using this data folder.\nRemove it or quit that copy.");
  assert.match(startup.detail, /Open logs has the whole error/);
  assert.equal(startup.retry, "Try again");
  assert.deepEqual(startup.steps, []);
  assert.match(backendRestartView({ step: "failed", reason: "startup" }).detail, /Open logs has what went wrong/);
});

test("a restart after the backend stopped by itself says why, with the exit code or signal", () => {
  const starting = backendRestartView({ step: "starting", reason: "crash", exitCode: 1, signal: null });
  assert.equal(starting.detail, "The backend stopped unexpectedly (exit code 1), so Raticode is starting it again. Your window and open work stay as they are.");
  assert.equal(starting.steps[0].label, "The backend stopped");
  assert.deepEqual(states(starting), ["stopping:done", "starting:active", "ready:waiting"]);
  assert.match(backendRestartView({ step: "stopping", reason: "crash", signal: "SIGKILL" }).detail, /\(signal SIGKILL\)/);
  assert.equal(backendRestartView({ step: "stopping", reason: "restart" }).steps[0].label, "Stopping the backend");
});

test("the stop that reaches the cap shows no restart steps", () => {
  const capped = backendRestartView({ step: "failed", reason: "crash", restarted: false, exitCode: 3, message: "The backend stopped unexpectedly 3 times in 10 minutes (last exit code 3), so Raticode didn't start it again." });
  assert.equal(capped.failed, true);
  assert.equal(capped.title, "The backend keeps stopping");
  assert.match(capped.detail, /3 times in 10 minutes/);
  assert.deepEqual(capped.steps, []);
  assert.equal(capped.retry, "Restart backend");
  // A crash restart that was tried and failed keeps its steps.
  assert.deepEqual(states(backendRestartView({ step: "failed", reason: "crash", message: "No module named gofer" })), ["stopping:done", "starting:failed", "ready:waiting"]);
});
