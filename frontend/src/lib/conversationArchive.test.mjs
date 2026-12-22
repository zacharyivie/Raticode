import assert from "node:assert/strict";
import test from "node:test";
import { createConversationArchiveScheduler } from "./conversationArchive.js";
const tick = () => new Promise((resolve) => setImmediate(resolve));

test("metadata and message updates send one latest snapshot without reading superseded history", async () => {
  const enqueue = createConversationArchiveScheduler();
  const sent = [];
  let historyReads = 0;
  const metadata = enqueue("thread", () => { historyReads++; sent.push(["old"]); });
  const messages = enqueue("thread", () => { sent.push(["latest"]); });
  assert.equal(sent.length, 0);
  assert.deepEqual(await Promise.all([metadata, messages]), [true, true]);
  assert.equal(historyReads, 0);
  assert.deepEqual(sent, [["latest"]]);
});

test("slow archiving coalesces pending updates but deletion waits behind the final snapshot", async () => {
  const enqueue = createConversationArchiveScheduler();
  const sent = [];
  let finish;
  const first = enqueue("thread", () => { sent.push("first"); return new Promise((resolve) => { finish = resolve; }); });
  await tick();
  const older = enqueue("thread", () => { sent.push("older"); });
  const latest = enqueue("thread", () => { sent.push("latest"); });
  let deletionAcknowledged = false;
  const deletion = enqueue("thread", () => { sent.push("deleted"); }, { deleted: true }).then((saved) => { deletionAcknowledged = saved; });
  await tick();
  assert.deepEqual(sent, ["first"]);
  assert.equal(deletionAcknowledged, false);
  finish({});
  await Promise.all([first, older, latest, deletion]);
  assert.deepEqual(sent, ["first", "latest", "deleted"]);
  assert.equal(deletionAcknowledged, true);
});

test("archive failures report once per coalesced job and reject deletion acknowledgement", async () => {
  const errors = [];
  const enqueue = createConversationArchiveScheduler({ reportError: (error) => errors.push(error.message) });
  const first = enqueue("thread", () => {});
  const second = enqueue("thread", () => { throw new Error("Disk unavailable"); });
  assert.deepEqual(await Promise.all([first, second]), [false, false]);
  assert.deepEqual(errors, ["Disk unavailable"]);
  assert.equal(await enqueue("thread", () => Promise.reject(new Error("Deletion failed")), { deleted: true }), false);
  assert.equal(await enqueue("thread", () => ({ warnings: ["Attachment missing"] })), true);
  assert.deepEqual(errors, ["Disk unavailable", "Deletion failed", "Attachment missing"]);
});

test("a burst of saves for many threads sends only a few at a time and saves every one", async () => {
  const enqueue = createConversationArchiveScheduler({ maxActive: 4 });
  let sending = 0;
  let most = 0;
  const sent = [];
  const saves = Array.from({ length: 200 }, (_, index) => enqueue(`thread-${index}`, async () => {
    most = Math.max(most, ++sending);
    await tick();
    sent.push(index);
    sending--;
  }));
  assert.deepEqual(new Set(await Promise.all(saves)), new Set([true]));
  assert.equal(most, 4);
  assert.equal(sent.length, 200);
});

test("a busy archive is asked again after a growing pause and the save is kept", async () => {
  const errors = [];
  const pauses = [];
  const enqueue = createConversationArchiveScheduler({ reportError: (error) => errors.push(error.message), pause: async (ms) => { pauses.push(ms); }, retryMs: 100, maxRetryMs: 300 });
  let calls = 0;
  const saved = await enqueue("thread", () => (++calls < 4 ? { busy: true, warnings: [] } : { warnings: [] }));
  assert.equal(saved, true);
  assert.equal(calls, 4);
  assert.deepEqual(pauses, [100, 200, 300]);
  assert.deepEqual(errors, [], "a busy answer is not an error");
  // The next busy answer starts from the shortest pause again.
  calls = 2;
  await enqueue("thread", () => (++calls < 4 ? { busy: true } : {}));
  assert.deepEqual(pauses, [100, 200, 300, 100]);
});

test("a newer snapshot replaces a busy one, and a busy deletion still runs after it", async () => {
  let resume;
  const enqueue = createConversationArchiveScheduler({ pause: () => new Promise((resolve) => { resume = resolve; }) });
  const sent = [];
  let busy = true;
  const first = enqueue("thread", () => { sent.push("first"); return busy ? { busy: true } : {}; });
  await tick();
  const latest = enqueue("thread", () => { sent.push("latest"); return busy ? { busy: true } : {}; });
  const deletion = enqueue("thread", () => { sent.push("deleted"); return {}; }, { deleted: true });
  await tick();
  busy = false;
  resume();
  assert.deepEqual(await Promise.all([first, latest, deletion]), [true, true, true]);
  assert.deepEqual(sent, ["first", "latest", "deleted"]);
});
