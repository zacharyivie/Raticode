import test from "node:test";
import assert from "node:assert/strict";
import {
  BOARD_FILTERS_KEY, GLOBAL_BOARD, GLOBAL_BOARD_FILTERS, GLOBAL_FILTER_KEYS,
  activeFilterCount, cleanBoardFilters, liveGlobalFilters, loadBoardFilters, resetFilters, saveBoardFilters,
} from "./boardFilters.js";

// Another board with its own defaults, as a later board would have.
const OTHER = Object.freeze({ fProject: "all", fWorker: "all", mine: false });
const other = id => `other:${id}`;

function memory() { const data = new Map(); return { data, getItem: key => data.get(key) ?? null, setItem: (key, value) => data.set(key, String(value)), removeItem: key => data.delete(key) }; }

test("each board keeps its own filters across a reload", () => {
  const storage = memory();
  saveBoardFilters(GLOBAL_BOARD, { ...GLOBAL_BOARD_FILTERS, owner: "rem", view: "people" }, GLOBAL_BOARD_FILTERS, storage);
  saveBoardFilters(other("acme"), { ...OTHER, fWorker: "w1", mine: true }, OTHER, storage);
  saveBoardFilters(other("beta"), { ...OTHER, fProject: "site" }, OTHER, storage);
  assert.deepEqual(loadBoardFilters(GLOBAL_BOARD, GLOBAL_BOARD_FILTERS, storage), { ...GLOBAL_BOARD_FILTERS, owner: "rem", view: "people" });
  assert.deepEqual(loadBoardFilters(other("acme"), OTHER, storage), { ...OTHER, fWorker: "w1", mine: true });
  assert.deepEqual(loadBoardFilters(other("beta"), OTHER, storage), { ...OTHER, fProject: "site" });
  assert.deepEqual(loadBoardFilters(other("new"), OTHER, storage), OTHER, "a board never filtered starts with everything");
});

test("the Proposed view is kept like the Board and People views", () => {
  const storage = memory();
  saveBoardFilters(GLOBAL_BOARD, { ...GLOBAL_BOARD_FILTERS, view: "proposed" }, GLOBAL_BOARD_FILTERS, storage);
  assert.equal(loadBoardFilters(GLOBAL_BOARD, GLOBAL_BOARD_FILTERS, storage).view, "proposed");
  assert.deepEqual(resetFilters({ ...GLOBAL_BOARD_FILTERS, view: "proposed", owner: "rem" }, GLOBAL_BOARD_FILTERS, GLOBAL_FILTER_KEYS), { ...GLOBAL_BOARD_FILTERS, view: "proposed" }, "Clear filters keeps the view");
});

test("a board back at its defaults is removed from storage", () => {
  const storage = memory();
  saveBoardFilters(GLOBAL_BOARD, { ...GLOBAL_BOARD_FILTERS, closed: true }, GLOBAL_BOARD_FILTERS, storage);
  saveBoardFilters(GLOBAL_BOARD, GLOBAL_BOARD_FILTERS, GLOBAL_BOARD_FILTERS, storage);
  assert.deepEqual(JSON.parse(storage.getItem(BOARD_FILTERS_KEY)).boards, {});
});

test("damaged or wrongly typed saved values fall back one at a time", () => {
  const storage = memory();
  storage.setItem(BOARD_FILTERS_KEY, "{not json");
  assert.deepEqual(loadBoardFilters(GLOBAL_BOARD, GLOBAL_BOARD_FILTERS, storage), GLOBAL_BOARD_FILTERS);
  storage.setItem(BOARD_FILTERS_KEY, JSON.stringify({ version: 1, boards: { global: { owner: 7, query: "voice", closed: "yes", view: "chart", person: "rem" } } }));
  assert.deepEqual(loadBoardFilters(GLOBAL_BOARD, GLOBAL_BOARD_FILTERS, storage), { ...GLOBAL_BOARD_FILTERS, query: "voice", person: "rem" });
  assert.deepEqual(cleanBoardFilters({ mine: 1, fProject: "x".repeat(600), fWorker: "w2" }, OTHER), { ...OTHER, fWorker: "w2" });
  assert.deepEqual(cleanBoardFilters(null, OTHER), OTHER);
});

test("storage that refuses writes leaves the board working", () => {
  const storage = { getItem: () => null, setItem: () => { throw new Error("full"); } };
  assert.doesNotThrow(() => saveBoardFilters(GLOBAL_BOARD, { ...GLOBAL_BOARD_FILTERS, owner: "rem" }, GLOBAL_BOARD_FILTERS, storage));
});

test("only the most recently changed boards are kept, and never at the global board's cost", () => {
  const storage = memory();
  saveBoardFilters(GLOBAL_BOARD, { ...GLOBAL_BOARD_FILTERS, owner: "rem" }, GLOBAL_BOARD_FILTERS, storage);
  const now = Date.now;
  Date.now = () => 1000; // Every save in the same millisecond.
  try {
    for (let index = 0; index < 105; index += 1) saveBoardFilters(other(`b-${index}`), { ...OTHER, mine: true }, OTHER, storage);
  } finally { Date.now = now; }
  const boards = JSON.parse(storage.getItem(BOARD_FILTERS_KEY)).boards;
  assert.equal(Object.keys(boards).length, 101);
  assert.ok(boards[other("b-104")]);
  assert.ok(!boards[other("b-0")]);
  assert.equal(loadBoardFilters(GLOBAL_BOARD, GLOBAL_BOARD_FILTERS, storage).owner, "rem");
});

test("a removed owner or person on the global board shows everyone without touching the other filters", () => {
  const board = { participants: [{ participant_id: "rem" }, { participant_id: "acme/w1" }] };
  const saved = { ...GLOBAL_BOARD_FILTERS, owner: "gone", person: "gone/w9", query: "voice", closed: true, view: "board" };
  assert.deepEqual(liveGlobalFilters(saved, board), { ...saved, owner: "all", person: "" });
  const kept = { ...saved, owner: "rem", person: "acme/w1" };
  assert.deepEqual(liveGlobalFilters(kept, board), kept);
  assert.equal(liveGlobalFilters({ ...saved, owner: "rem" }, board).owner, "rem");
  assert.deepEqual(liveGlobalFilters(saved, null), saved, "nothing is dropped before the board loads");
});

test("the count of filters on and the reset leave the view alone", () => {
  const filters = { ...GLOBAL_BOARD_FILTERS, owner: "rem", query: "x", view: "people" };
  assert.equal(activeFilterCount(filters, GLOBAL_BOARD_FILTERS, GLOBAL_FILTER_KEYS), 2);
  assert.deepEqual(resetFilters(filters, GLOBAL_BOARD_FILTERS, GLOBAL_FILTER_KEYS), { ...GLOBAL_BOARD_FILTERS, view: "people" });
});
