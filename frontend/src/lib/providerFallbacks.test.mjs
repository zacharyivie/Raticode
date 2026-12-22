import { test } from "node:test";
import assert from "node:assert/strict";
import { fallbackLine, moveEntry, sameFallbacks, stoppedLine, stoppedRetry, timeLeft } from "./providerFallbacks.js";

const NOW = new Date("2026-12-11T15:00:00Z");
const SWAP = {
  rem_id: "rem", kind: "fallback", provider: "codex", model: "", label: "Codex",
  from_provider: "claude_code", from_label: "Claude Code", cause: "maintenance",
  reason: "it is down for maintenance", until: "2026-12-11T19:00:00+00:00",
};

test("time left counts down in hours and minutes, never below a minute", () => {
  assert.equal(timeLeft(SWAP.until, NOW), "4 h 1 min");
  assert.equal(timeLeft("2026-12-11T17:00:00Z", new Date("2026-12-11T15:00:30Z")), "2 h");
  assert.equal(timeLeft("2026-12-11T15:12:00Z", new Date("2026-12-11T15:00:30Z")), "12 min");
  assert.equal(timeLeft("2026-12-11T14:00:00Z", NOW), "1 min");
  assert.equal(timeLeft("not a time", NOW), "");
});

test("the banner says which fallback, why and when the Rem goes back", () => {
  assert.equal(fallbackLine(SWAP, new Date("2026-12-11T15:40:30Z")),
    "Using fallback Codex. Claude Code failed because it is down for maintenance. Back to Claude Code in 3 h 20 min.");
  assert.match(fallbackLine(SWAP, NOW, "Cody"), /^Cody is using fallback Codex\./);
  const stop = { text: "Stopped starting new work: Codex failed because it is down or overloaded." };
  assert.equal(stoppedLine(stop, "Pax"), "Pax's self-work stopped starting new work. Codex failed because it is down or overloaded.");
  assert.equal(stoppedLine(stop), stop.text);
});

test("a stopped Rem's line says when it starts again, and drops the wait once it is over", () => {
  const stop = { kind: "stopped", provider: "claude_code", label: "Claude Code", cause: "outage", retry_at: "2026-12-11T15:20:00+00:00",
    text: "Stopped starting new work: Claude Code failed because it is down or overloaded." };
  assert.equal(stoppedLine(stop, "", new Date("2026-12-11T15:00:30Z")), `${stop.text} Tries again in 20 min, or as soon as Claude Code answers.`);
  assert.equal(stoppedRetry(stop, new Date("2026-12-11T15:21:00Z")), "");
  assert.equal(stoppedRetry({ ...stop, retry_at: null }, NOW), "");
  assert.equal(stoppedRetry({ ...stop, cause: "signed_out", label: "" }, NOW), "Starts again once you sign in to claude_code.");
});

test("a poll with the same fallbacks keeps the list, so nothing re-renders", () => {
  const first = sameFallbacks([SWAP, { rem_id: 1 }, { rem_id: "x", kind: "other" }]);
  assert.deepEqual(first, [SWAP]);
  assert.equal(sameFallbacks([{ ...SWAP }], first), first);
  assert.deepEqual(sameFallbacks([], first), []);
  assert.equal(sameFallbacks(undefined, first), first);
});

test("moving an entry swaps it with its neighbour and stops at the ends", () => {
  const list = ["a", "b", "c"];
  assert.deepEqual(moveEntry(list, 1, -1), ["b", "a", "c"]);
  assert.deepEqual(moveEntry(list, 1, 1), ["a", "c", "b"]);
  assert.equal(moveEntry(list, 0, -1), list);
  assert.equal(moveEntry(list, 2, 1), list);
});
