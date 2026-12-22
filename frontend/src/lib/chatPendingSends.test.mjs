import assert from "node:assert/strict";
import test from "node:test";

import { isForkableMessage } from "./forkThread.js";
import { pendingSendMessage, queuedSendOutcome, restoreUnsentAttachments, restoreUnsentDraft, sendWaitsForHistory, UPLOADING_NOTE } from "./chatPendingSends.js";

test("a pending send marks only files still on this computer as uploading", () => {
  const picked = { id: "a", name: "a.txt", file: { size: 1 } };
  const stored = { id: "b", name: "b.txt", storageName: "b-stored.txt" };
  const message = pendingSendMessage({ id: "m1", text: "Look", attachments: [picked, stored], note: UPLOADING_NOTE });
  assert.equal(message.role, "user");
  assert.equal(message.pending, true);
  assert.equal(message.pendingNote, UPLOADING_NOTE);
  assert.equal(message.attachments[0].uploading, true);
  assert.equal(message.attachments[1].uploading, undefined);
  // The picked file itself is kept so its tile can draw a thumbnail.
  assert.equal(message.attachments[0].file, picked.file);
  assert.equal(isForkableMessage(message), false);
});

test("unsent text goes back without losing what was typed since", () => {
  assert.equal(restoreUnsentDraft("", "Hello"), "Hello");
  assert.equal(restoreUnsentDraft("   ", "Hello"), "Hello");
  assert.equal(restoreUnsentDraft("Hello there", "Hello"), "Hello there");
  assert.equal(restoreUnsentDraft("Next question", "Hello"), "Hello\n\nNext question");
  assert.equal(restoreUnsentDraft("Typed", ""), "Typed");
});

test("unsent files go back before files picked since, once each", () => {
  const a = { id: "a", name: "a.txt" };
  const b = { id: "b", name: "b.txt" };
  const c = { id: "c", name: "c.txt" };
  assert.deepEqual(restoreUnsentAttachments([c, a], [a, b]).map(item => item.id), ["a", "b", "c"]);
  assert.deepEqual(restoreUnsentAttachments(undefined, [a]).map(item => item.id), ["a"]);
});

test("a send waits only while the active thread's history loads", () => {
  const base = { activeThreadId: "t1", historyThreadId: "t1", historyLoading: true, historyError: "" };
  assert.equal(sendWaitsForHistory(base), true);
  assert.equal(sendWaitsForHistory({ ...base, historyLoading: false }), false);
  // A failed load still refuses the send rather than queueing it.
  assert.equal(sendWaitsForHistory({ ...base, historyError: "History could not be loaded." }), false);
  assert.equal(sendWaitsForHistory({ ...base, historyThreadId: "t0" }), false);
  assert.equal(sendWaitsForHistory({ ...base, activeThreadId: null }), false);
  // Sends to another thread and edits of a sent message never wait.
  assert.equal(sendWaitsForHistory({ ...base, targetThread: { id: "t2" } }), false);
  assert.equal(sendWaitsForHistory({ ...base, editing: true }), false);
});

test("a queued send goes out when its thread loads, goes back on failure and follows its thread when the user moves", () => {
  const queued = { threadId: "t1", id: "m1", text: "Hi", attachments: [] };
  assert.equal(queuedSendOutcome(null, { activeThreadId: "t1" }), "wait");
  assert.equal(queuedSendOutcome(queued, { activeThreadId: "t1", historyThreadId: "t1", historyLoading: true, historyError: "" }), "wait");
  assert.equal(queuedSendOutcome(queued, { activeThreadId: "t1", historyThreadId: "t1", historyLoading: false, historyError: "" }), "send");
  assert.equal(queuedSendOutcome(queued, { activeThreadId: "t1", historyThreadId: "t1", historyLoading: false, historyError: "Offline" }), "restore");
  assert.equal(queuedSendOutcome(queued, { activeThreadId: "t1", historyThreadId: null, historyLoading: false, historyError: "" }), "wait");
  assert.equal(queuedSendOutcome(queued, { activeThreadId: "t2", historyThreadId: "t2", historyLoading: true, historyError: "" }), "elsewhere");
});
