// Compare unchanged screenshot observations without a display or provider.
const assert = require("node:assert/strict");
const { execFileSync } = require("node:child_process");
const { createRequire } = require("node:module");
const os = require("node:os");
const { compileFunction } = require("node:vm");

const MASKS = process.argv.includes("--masks") ? 32 : 0;
const BASE = MASKS ? "148668abd58098ce3eb47e99549d26022c2c8ce5" : "d960b70fab0f24b917719b8aed2f470682758ea0";
const FILE = "frontend/electron/computer-control.cjs";
const WARMUPS = 5;
const RUNS = 31;
const request = { action: "observe", agent: "benchmark", imageOnChange: true };

// Use the same driver and dependencies for both controllers.
const source = execFileSync("git", ["show", BASE + ":" + FILE], { encoding: "utf8" });
const baseline = { exports: {} };
compileFunction(source, ["module", "require"])(baseline, createRequire(require.resolve("../" + FILE)));

async function sample(control) {
  const start = performance.now();
  const pending = new Promise((resolve) => setImmediate(() => resolve(performance.now() - start)));
  const reply = await control.handle(request);
  const observationMs = performance.now() - start;
  const callbackMs = await pending;
  assert.equal(reply.result.imageUnchanged, true);
  assert.equal(reply.image, undefined);
  return { callbackMs: +callbackMs.toFixed(3), observationMs: +observationMs.toFixed(3) };
}

function summarize(samples) {
  const callbackMs = samples.map((row) => row.callbackMs);
  const observationMs = samples.map((row) => row.observationMs);
  const median = (values) => values.toSorted((a, b) => a - b)[Math.floor(values.length / 2)];
  return { medianCallbackMs: median(callbackMs), medianObservationMs: median(observationMs), callbackMs, observationMs };
}

async function compare(width, height) {
  const frame = { width, height, data: Buffer.alloc(width * height * 4, 0xff) };
  const windows = Array.from({ length: MASKS }, (_, i) => ({
    id: i + 1, app: "Konsole", x: 0, y: 0, width, height,
  }));
  const options = {
    driver: {
      kind: "x11",
      screen: async () => ({ width, height }),
      windows: async () => windows,
      pointer: async () => ({ x: 10, y: 10 }),
      capture: async () => frame,
    },
    encode: () => ({ data: "eA==" }),
    setWatch: () => {},
  };
  const controls = {
    before: baseline.exports.createComputerControl(options),
    after: require("../frontend/electron/computer-control.cjs").createComputerControl(options),
  };
  // The controller masks in place. Restore the original pixels before starting
  // each timer and compare the whole result with the pinned controller afterwards.
  assert.ok((await controls.before.handle(request)).image);
  const expected = Buffer.from(frame.data);
  if (MASKS) {
    assert.ok(expected.equals(Buffer.alloc(expected.length, 0x2a)));
    frame.data.fill(0xff);
  }
  assert.ok((await controls.after.handle(request)).image);
  assert.ok(expected.equals(frame.data));
  const samples = { before: [], after: [] };
  for (let i = -WARMUPS; i < RUNS; i++) {
    for (const side of i % 2 ? ["after", "before"] : ["before", "after"]) {
      if (MASKS) frame.data.fill(0xff);
      const row = await sample(controls[side]);
      assert.ok(expected.equals(frame.data), `${side} pixels differ from the baseline at pair ${i}`);
      if (i >= 0) samples[side].push(row);
    }
  }
  const before = summarize(samples.before);
  const after = summarize(samples.after);
  const reduction = 100 * (1 - after.medianCallbackMs / before.medianCallbackMs);
  const observationReduction = 100 * (1 - after.medianObservationMs / before.medianObservationMs);
  return {
    width, height, fullScreenMasks: MASKS, pixelsMatch: true,
    callbackReductionPercent: +reduction.toFixed(2), observationReductionPercent: +observationReduction.toFixed(2),
    before, after,
  };
}

async function main() {
  const results = MASKS ? [await compare(3840, 2160)] : [await compare(1920, 1080), await compare(3840, 2160)];
  console.log(JSON.stringify({
    baseline: BASE, node: process.version, cpu: os.cpus()[0].model, platform: os.platform(),
    action: "observe with imageOnChange, fixed BGRA frame, simulated capture and encoder",
    warmups: WARMUPS, pairs: RUNS, results,
  }, null, 2));
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
