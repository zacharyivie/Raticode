import test from "node:test";
import assert from "node:assert/strict";
import { formatRunTime } from "./durationText.js";

test("short durations read as people say them", () => {
  const cases = [
    [-5, "0 s"],
    [undefined, "0 s"],
    [45, "45 s"],
    [60, "1 min"],
    [90, "1 min 30 s"],
    [720, "12 min"],
    [3600, "1 h"],
    [25920, "7 h 12 min"],
    [25920 + 59, "7 h 12 min"],
  ];
  for (const [seconds, text] of cases) assert.equal(formatRunTime(seconds), text, String(seconds));
});
