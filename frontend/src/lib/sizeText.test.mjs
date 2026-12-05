import test from "node:test";
import assert from "node:assert/strict";
import { formatBytes } from "./sizeText.js";

test("byte counts step by 1024 and drop a trailing .0", () => {
  const cases = [
    [0, "0 bytes"],
    [1, "1 byte"],
    [1023, "1023 bytes"],
    [1024, "1 KB"],
    [1025, "1 KB"],
    [1536, "1.5 KB"],
    [20 * 1024 ** 2, "20 MB"],
    [3 * 1024 ** 3, "3 GB"],
  ];
  for (const [size, text] of cases) assert.equal(formatBytes(size), text, `${size} bytes`);
});

test("a missing or impossible size gives the caller's own text", () => {
  for (const value of [undefined, null, "", -1, Number.NaN, Infinity, "many"]) {
    assert.equal(formatBytes(value), "", String(value));
    assert.equal(formatBytes(value, "Unknown size"), "Unknown size", String(value));
  }
  assert.equal(formatBytes("2048"), "2 KB", "a numeric string still counts");
});
