import assert from "node:assert/strict";
import test from "node:test";
import { createConversationRepository } from "./conversationRepository.js";

// Record message writes and finish the transaction when save() writes the thread.
function fixture(previous = []) {
  function request(result) {
    const pending = { result };
    queueMicrotask(() => pending.onsuccess());
    return pending;
  }
  const rows = new Map(previous.map(({ id }, index) => [id, { sequence: index + 1 }]));
  const writes = [];
  const removed = [];
  const records = {
    get: ([, id]) => request(rows.get(id)),
    put: row => writes.push(row),
    delete: key => removed.push(key),
  };
  const threads = {
    get: id => request({ id, sequence: previous.length }),
    put: () => tx.oncomplete(),
  };
  const tx = {
    objectStore: name => name === "messages" ? records : threads,
    abort: () => tx.onabort(),
  };
  const indexedDB = { open: () => request({ transaction: () => tx }) };
  const repository = createConversationRepository({ indexedDB, storage: { getItem: () => null } });
  return { repository, records, writes, removed };
}

test("saving unchanged messages reads the persisted history once and writes no message rows", async () => {
  async function countReads(length) {
    const messages = Array.from({ length }, (_, id) => ({ id: String(id), body: "Saved" }));
    const { repository, writes } = fixture(messages);
    let reads = 0;
    const persisted = new Proxy(messages, {
      get(target, key) {
        if (typeof key === "string" && /^\d+$/.test(key)) reads++;
        return target[key];
      },
    });
    await repository.save("thread", messages, messages, persisted);
    assert.deepEqual(writes, []);
    return reads;
  }
  assert.deepEqual([await countReads(1000), await countReads(2000)], [1000, 2000]);
});

test("saving an edit writes only the replacement with the same ID and deletes missing messages", async () => {
  const previous = [{ id: "a" }, { id: "b", body: "Old" }, { id: "c" }];
  const { repository, writes, removed } = fixture(previous);
  const edited = { ...previous[1], body: "New" };
  await repository.save("thread", [previous[0], edited], previous);
  assert.deepEqual(writes.map(row => row.message), [edited]);
  assert.equal(writes[0].sequence, 2);
  assert.deepEqual(removed, [["thread", "c"]]);
});

test("resequencing rewrites unchanged messages in server order", async () => {
  const a = { id: "a" };
  const b = { id: "b" };
  const previous = [b, a];
  const { repository, writes } = fixture(previous);
  await repository.save("thread", [a, b], previous, previous, { resequence: true });
  assert.deepEqual(writes.map(row => [row.id, row.sequence]), [["a", 3], ["b", 4]]);
});

test("a message from a failed write is saved with the next update", async t => {
  const saved = { id: "a" };
  const { repository, records, writes } = fixture([saved]);
  const unsaved = { id: "b", body: "Retry me" };
  const next = { id: "c" };
  t.mock.method(records, "put", () => { throw new Error("Quota exceeded"); }, { times: 1 });
  await assert.rejects(repository.save("thread", [saved, unsaved], [saved]), /Quota exceeded/);
  await repository.save("thread", [saved, unsaved, next], [saved, unsaved], [saved]);
  assert.deepEqual(writes.map(row => row.message), [unsaved, next]);
});
