import test from "node:test";
import assert from "node:assert/strict";
import { clamp, plural } from "./numbers.js";
import { withSetValue, withoutSetValue } from "./sets.js";

test("plural adds an s unless the count is one, or uses the given plural form", () => {
  assert.equal(plural(0, "file"), "0 files");
  assert.equal(plural(1, "file"), "1 file");
  assert.equal(plural(2, "comment"), "2 comments");
  assert.equal(plural(1, "thing needs", "things need"), "1 thing needs");
  assert.equal(plural(3, "thing needs", "things need"), "3 things need");
});

test("plural writes the count with the format it is given", () => {
  const localized = value => value.toLocaleString("en-US");
  assert.equal(plural(1234, "time", "times", localized), "1,234 times");
  assert.equal(plural(1, "time", "times", localized), "1 time");
});

test("clamp keeps a value within its bounds", () => {
  assert.equal(clamp(5, 0, 10), 5);
  assert.equal(clamp(-3, 0, 10), 0);
  assert.equal(clamp(12, 0, 10), 10);
  assert.equal(clamp(0.1, 0.25, 5), 0.25);
});

test("set helpers return a new set and leave the old one alone", () => {
  const start = new Set(["a"]);
  const added = withSetValue(start, "b");
  assert.deepEqual([...added], ["a", "b"]);
  assert.deepEqual([...start], ["a"]);
  const removed = withoutSetValue(added, "a");
  assert.deepEqual([...removed], ["b"]);
  assert.deepEqual([...added], ["a", "b"]);
});
