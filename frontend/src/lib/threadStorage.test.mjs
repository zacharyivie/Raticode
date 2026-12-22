import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import {
  THREAD_INDEX_KEY, dropIndexEntries, putIndexEntries, readThreadIndex, readThreadMeta, removeThreadMeta,
  threadMessagesKey, threadMetaKey, writeThreadMeta,
} from "./threadStorage.js";

function memoryStorage(initial = {}) {
  const values = new Map(Object.entries(initial));
  const calls = { getItem: 0, setItem: 0 };
  return {
    values, calls,
    getItem: key => { calls.getItem += 1; return values.get(key) ?? null; },
    setItem: (key, value) => { calls.setItem += 1; values.set(key, String(value)); },
    removeItem: key => values.delete(key),
  };
}
const index = storage => JSON.parse(storage.values.get(THREAD_INDEX_KEY));

test("thread copies keep the storage names existing copies were saved under", () => {
  assert.equal(THREAD_INDEX_KEY, "gofer-flow-chat-threads");
  assert.equal(threadMetaKey("a"), "gofer-flow-chat-thread-meta:a");
  assert.equal(threadMessagesKey("a"), "gofer-flow-chat-thread:a");
});

test("the thread index reads only object entries with a string id", () => {
  for (const stored of [undefined, "{}", "{not json", "null", "\"text\"", "42"]) {
    const storage = memoryStorage(stored === undefined ? {} : { [THREAD_INDEX_KEY]: stored });
    assert.deepEqual(readThreadIndex(storage), [], `index stored as ${stored}`);
  }
  const storage = memoryStorage({ [THREAD_INDEX_KEY]: JSON.stringify([null, { id: "a" }, {}, { id: 7 }, "b", [1], { id: "c", updatedAt: "2" }]) });
  assert.deepEqual(readThreadIndex(storage), [{ id: "a" }, { id: "c", updatedAt: "2" }]);
});

test("meta entries are read, written and removed by thread id", () => {
  const storage = memoryStorage({ [threadMetaKey("bad")]: "{not json" });
  assert.equal(readThreadMeta(storage, "missing"), null);
  assert.equal(readThreadMeta(storage, "bad"), null);
  writeThreadMeta(storage, "a", { id: "a", title: "First" });
  assert.equal(storage.values.get("gofer-flow-chat-thread-meta:a"), JSON.stringify({ id: "a", title: "First" }));
  assert.deepEqual(readThreadMeta(storage, "a"), { id: "a", title: "First" });
  removeThreadMeta(storage, "a");
  assert.equal(readThreadMeta(storage, "a"), null);
});

test("putting index entries reads and writes the index once and keeps it newest first", () => {
  const storage = memoryStorage({ [THREAD_INDEX_KEY]: JSON.stringify([
    { id: "old", updatedAt: "2026-01-01" }, null, { id: "kept", updatedAt: "2026-03-01" },
  ]) });
  const entries = Array.from({ length: 500 }, (_, n) => ({ id: `t${n}`, updatedAt: `2026-02-${String(n % 28 + 1).padStart(2, "0")}T${String(n).padStart(4, "0")}` }));
  entries.push({ id: "old", updatedAt: "2026-04-01", title: "replaced" });
  putIndexEntries(storage, entries);
  assert.deepEqual(storage.calls, { getItem: 1, setItem: 1 });
  const saved = index(storage);
  assert.equal(saved.length, 502);
  assert.deepEqual(saved.slice(0, 2).map(entry => entry.id), ["old", "kept"]);
  assert.equal(saved[0].title, "replaced", "a put entry replaces the stored one");
  const times = saved.map(entry => entry.updatedAt);
  assert.deepEqual(times, [...times].sort().reverse(), "newest first");
});

test("an empty put leaves the index alone and the last entry for an id wins", () => {
  const storage = memoryStorage();
  putIndexEntries(storage, []);
  assert.deepEqual(storage.calls, { getItem: 0, setItem: 0 });
  putIndexEntries(storage, new Map([["a", { id: "a", updatedAt: "1" }]]).values());
  putIndexEntries(storage, [{ id: "b", updatedAt: "3" }, { id: "b", updatedAt: "2" }]);
  assert.deepEqual(index(storage), [{ id: "b", updatedAt: "2" }, { id: "a", updatedAt: "1" }]);
});

test("dropping index entries removes only those ids", () => {
  const storage = memoryStorage({ [THREAD_INDEX_KEY]: JSON.stringify([{ id: "a" }, { id: "b" }, { id: "c" }]) });
  dropIndexEntries(storage, new Set(["a", "c", "missing"]));
  assert.deepEqual(index(storage), [{ id: "b" }]);
});

test("the module is a leaf: it imports nothing from the app", () => {
  const source = readFileSync(new URL("./threadStorage.js", import.meta.url), "utf8");
  assert.doesNotMatch(source, /\bimport\b/);
});
