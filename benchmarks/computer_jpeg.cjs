// Time RT Computer Use pixel preparation up to the first native image call.
const assert = require("node:assert/strict");
const { execFileSync } = require("node:child_process");
const { createRequire } = require("node:module");
const os = require("node:os");
const { compileFunction } = require("node:vm");

const BASE = "83f9994f91f5d8d21c47650351c52ea5a2a71b4f";
const FILE = "frontend/electron/computer-desktop.cjs";
const WARMUPS = 5;
const PAIRS = 31;
const source = execFileSync("git", ["show", BASE + ":" + FILE], { encoding: "utf8" });
const baseline = { exports: {} };
compileFunction(source, ["module", "require"])(baseline, createRequire(require.resolve("../" + FILE)));

async function sample(encoder, frame, expected) {
  let preparationMs, bitmap;
  const encode = encoder({
    createFromBitmap(pixels) {
      preparationMs = performance.now() - start;
      bitmap = pixels;
      return { toJPEG: () => Buffer.from("jpeg") };
    },
  });
  const start = performance.now();
  const queued = new Promise((resolve) => setImmediate(() => resolve(performance.now() - start)));
  await encode(frame, frame, () => false);
  const callbackMs = await queued;
  assert.ok(bitmap.equals(expected));
  return { preparationMs: +preparationMs.toFixed(3), callbackMs: +callbackMs.toFixed(3) };
}

function summarize(samples) {
  const preparationMs = samples.map((row) => row.preparationMs);
  const callbackMs = samples.map((row) => row.callbackMs);
  const median = (values) => values.toSorted((a, b) => a - b)[Math.floor(values.length / 2)];
  return { medianPreparationMs: median(preparationMs), medianCallbackMs: median(callbackMs), preparationMs, callbackMs };
}

async function compare(width, height) {
  const data = Buffer.alloc(width * height * 4, Buffer.from([1, 2, 3, 0]));
  const frame = { width, height, data };
  const expected = Buffer.alloc(data.length, Buffer.from([1, 2, 3, 255]));
  const encoders = { before: baseline.exports.jpegEncoder, after: require("../" + FILE).jpegEncoder };
  const samples = { before: [], after: [] };
  for (let i = -WARMUPS; i < PAIRS; i++) {
    for (const side of i % 2 ? ["after", "before"] : ["before", "after"]) {
      const row = await sample(encoders[side], frame, expected);
      if (i >= 0) samples[side].push(row);
    }
  }
  assert.ok(data.equals(Buffer.alloc(data.length, Buffer.from([1, 2, 3, 0]))));
  return { width, height, before: summarize(samples.before), after: summarize(samples.after) };
}

async function main() {
  const results = [await compare(1920, 1080), await compare(3840, 2160)];
  console.log(JSON.stringify({
    baseline: BASE, node: process.version, cpu: os.cpus()[0].model, platform: os.platform(),
    action: "Simulated BGRA frame to createFromBitmap entry and delay to a queued setImmediate, excluding native work",
    warmups: WARMUPS, pairs: PAIRS, results,
  }, null, 2));
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
