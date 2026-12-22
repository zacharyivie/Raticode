import assert from "node:assert/strict";
import test from "node:test";

import { createMicWatchdog, pcmHasSound } from "./micWatchdog.js";

const MIC_LOST = "waiting for the microphone";

function watchWith({ reopen = null, attempts } = {}) {
  let clock = 0;
  const reports = [];
  const failures = [];
  const watch = createMicWatchdog({
    reopen, now: () => clock, attempts,
    report: problem => reports.push(problem),
    fail: () => failures.push(MIC_LOST),
  });
  return { watch, reports, failures, advance: ms => { clock += ms; } };
}

test("a microphone that stops delivering sound is reopened, and the bar hears about it", async () => {
  const reopened = [];
  const { watch, reports, advance } = watchWith({ reopen: async () => reopened.push("again") });
  watch.heard(true, 85);
  advance(2900);
  await watch.check();
  assert.deepEqual(reopened, [], "under three seconds without sound is not a stall");
  advance(200);
  await watch.check();
  assert.deepEqual(reopened, ["again"]);
  assert.deepEqual(reports, ["reconnecting"]);
  // Sound from the new microphone clears the warning.
  watch.heard(true, 85);
  assert.deepEqual(reports, ["reconnecting", ""]);
  assert.equal(watch.problem, "");
});

test("an ended track is reopened at once", async () => {
  let opens = 0;
  const { watch, reports } = watchWith({ reopen: async () => { opens++; } });
  await watch.ended();
  assert.equal(opens, 1);
  assert.deepEqual(reports, ["reconnecting"]);
});

test("after reopening never brings sound back, the watch hands the microphone over once", async () => {
  const { watch, failures, advance } = watchWith({
    attempts: 2,
    reopen: async () => { throw Object.assign(new Error("gone"), { name: "NotFoundError" }); },
  });
  for (let second = 0; second < 12; second++) {
    advance(1000);
    await watch.check();
  }
  assert.deepEqual(failures, [MIC_LOST]);
  // It fails once and then stays quiet.
  advance(10_000);
  await watch.check();
  assert.equal(failures.length, 1);
});

test("a muted microphone that sends only zeros is reported, not reopened", async () => {
  let opens = 0;
  const { watch, reports, advance } = watchWith({ reopen: async () => { opens++; } });
  for (let buffer = 0; buffer < 30; buffer++) {
    advance(85);
    watch.heard(false, 85);
    await watch.check();
  }
  assert.equal(opens, 0, "zeros still arrive, so the stream itself works");
  assert.deepEqual(reports, ["no-sound"]);
  watch.heard(true, 85);
  assert.deepEqual(reports, ["no-sound", ""]);
});

test("the phone's microphone can only be reported, since the phone restarts it", async () => {
  const { watch, reports, failures, advance } = watchWith();
  advance(4000);
  await watch.check();
  advance(60_000);
  await watch.check();
  assert.deepEqual(reports, ["no-sound"]);
  assert.deepEqual(failures, []);
  watch.heard(true, 250);
  assert.deepEqual(reports, ["no-sound", ""]);
});

test("a closed watch reports nothing more", async () => {
  const { watch, reports, advance } = watchWith({ reopen: async () => {} });
  watch.close();
  advance(10_000);
  await watch.check();
  watch.heard(false, 5000);
  assert.deepEqual(reports, []);
});

test("pcmHasSound tells exact zeros from sound", () => {
  assert.equal(pcmHasSound(new ArrayBuffer(8)), false);
  const samples = new Int16Array([0, 0, 1, 0]);
  assert.equal(pcmHasSound(samples.buffer), true);
  assert.equal(pcmHasSound(new Uint8Array(samples.buffer, 0, 4)), false);
});
