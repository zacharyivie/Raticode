import assert from "node:assert/strict";
import test from "node:test";

import { fetchLastKnown, forgetLastKnown, prefetchLastKnown, readLastKnown, writeLastKnown } from "./lastKnown.js";

function memoryStorage() {
  const items = new Map();
  return {
    get length() { return items.size; },
    key: index => [...items.keys()][index] ?? null,
    getItem: name => (items.has(name) ? items.get(name) : null),
    setItem: (name, value) => items.set(name, String(value)),
    removeItem: name => items.delete(name),
    items,
  };
}

test("a copy written in memory comes back without touching storage", () => {
  const storage = memoryStorage();
  writeLastKnown("t1.memory", { rows: [1, 2] }, { storage });
  assert.deepEqual(readLastKnown("t1.memory", { storage }), { rows: [1, 2] });
  assert.equal(storage.items.size, 0);
  forgetLastKnown("t1.", { storage });
});

test("a stored copy survives a new window, and a copy too large stays in memory only", () => {
  const storage = memoryStorage();
  writeLastKnown("t2.stored", ["a", "b"], { stored: true, storage });
  forgetLastKnown("t2.never", { storage });
  // A new window starts with empty memory; simulate it by clearing memory only.
  const raw = storage.getItem("raticode.lastKnown.v1.t2.stored");
  forgetLastKnown("t2.stored", { storage });
  assert.equal(readLastKnown("t2.stored", { stored: true, storage }), undefined);
  storage.setItem("raticode.lastKnown.v1.t2.stored", raw);
  assert.deepEqual(readLastKnown("t2.stored", { stored: true, storage }), ["a", "b"]);

  writeLastKnown("t2.big", "x".repeat(300 * 1024), { stored: true, storage });
  assert.equal(storage.getItem("raticode.lastKnown.v1.t2.big"), null);
  assert.equal(readLastKnown("t2.big", { storage }).length, 300 * 1024);
  forgetLastKnown("t2.", { storage });
  assert.equal(readLastKnown("t2.big", { storage }), undefined);
});

test("a broken stored copy reads as nothing", () => {
  const storage = memoryStorage();
  storage.setItem("raticode.lastKnown.v1.t3.bad", "{not json");
  assert.equal(readLastKnown("t3.bad", { stored: true, storage }), undefined);
});

test("reads of one key already under way are shared and keep their answer", async () => {
  const storage = memoryStorage();
  let calls = 0;
  let finish;
  const load = () => { calls += 1; return new Promise(resolve => { finish = resolve; }); };
  prefetchLastKnown("t4.shared", load, { storage });
  const second = fetchLastKnown("t4.shared", load, { storage });
  await Promise.resolve();
  await Promise.resolve();
  assert.equal(calls, 1);
  finish({ ok: true });
  assert.deepEqual(await second, { ok: true });
  assert.deepEqual(readLastKnown("t4.shared", { storage }), { ok: true });
  // The next read starts a new request.
  const third = fetchLastKnown("t4.shared", async () => { calls += 1; return { ok: 2 }; }, { storage });
  assert.deepEqual(await third, { ok: 2 });
  assert.equal(calls, 2);
  forgetLastKnown("t4.", { storage });
});

test("a failed read keeps the copy that was there", async () => {
  const storage = memoryStorage();
  writeLastKnown("t5.keep", "old", { storage });
  await assert.rejects(fetchLastKnown("t5.keep", async () => { throw new Error("offline"); }, { storage }), /offline/);
  assert.equal(readLastKnown("t5.keep", { storage }), "old");
  forgetLastKnown("t5.", { storage });
});

test("a recently-used family keeps only its newest copies", () => {
  const storage = memoryStorage();
  writeLastKnown("t6.diff:a", 1, { recent: 2, storage });
  writeLastKnown("t6.diff:b", 2, { recent: 2, storage });
  // Reading a counts as using it, so b is the oldest when c arrives.
  assert.equal(readLastKnown("t6.diff:a", { recent: 2, storage }), 1);
  writeLastKnown("t6.diff:c", 3, { recent: 2, storage });
  assert.equal(readLastKnown("t6.diff:b", { storage }), undefined);
  assert.equal(readLastKnown("t6.diff:a", { storage }), 1);
  assert.equal(readLastKnown("t6.diff:c", { storage }), 3);
  // Other families aren't counted.
  writeLastKnown("t6.other:x", 9, { recent: 1, storage });
  assert.equal(readLastKnown("t6.diff:a", { storage }), 1);
  forgetLastKnown("t6.", { storage });
});

test("a fresh read replaces one under way, whose older answer isn't kept", async () => {
  const storage = memoryStorage();
  let finishOld;
  const old = fetchLastKnown("t7.fresh", () => new Promise(resolve => { finishOld = resolve; }), { storage });
  const fresh = fetchLastKnown("t7.fresh", async () => "new", { fresh: true, storage });
  assert.equal(await fresh, "new");
  await Promise.resolve();
  finishOld("old");
  assert.equal(await old, "old");
  assert.equal(readLastKnown("t7.fresh", { storage }), "new");
  forgetLastKnown("t7.", { storage });
});

test("a save replaces a pending read without letting it displace the next read", async () => {
  const key = "t8.saved";
  const old = Promise.withResolvers();
  const pending = fetchLastKnown(key, () => old.promise);
  writeLastKnown(key, "saved", { replacePending: true });
  const next = Promise.withResolvers();
  const fresh = fetchLastKnown(key, () => next.promise);
  assert.notEqual(fresh, pending);
  old.resolve("old");
  assert.equal(await pending, "old");
  assert.equal(readLastKnown(key), "saved");
  assert.equal(fetchLastKnown(key, () => "unexpected"), fresh);
  next.resolve("external");
  await fresh;
  assert.equal(readLastKnown(key), "external");
  forgetLastKnown(key);
});
