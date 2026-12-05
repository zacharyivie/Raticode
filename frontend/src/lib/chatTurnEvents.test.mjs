import assert from "node:assert/strict";
import test from "node:test";
import { handleChatTurnEvent, withAssistantMessage } from "./chatTurnEvents.js";

function turnState(patch = {}) {
  return { turnId: "turn-1", generation: 0, ready: false, finalReceived: false, resumeAvailable: false, contextBoundaryId: "user-1", ...patch };
}

// Records every callback the handler makes, with a thread of messages and a live turn it can update.
function fakeContext() {
  let nextId = 0;
  const context = {
    calls: [], messages: [], liveTurn: { id: "summary", startedAt: 5 }, threads: [{ id: "thread-1" }, { id: "other" }],
    threadId: "thread-1", selection: { provider: "claude_code" }, thoughtGroupId: "group-1", turnSummaryId: "summary", startedAt: 100,
    newId: () => `id-${++nextId}`,
    appendAssistantMessage(body, kind = "final", extra = {}) { context.calls.push(["append", body, kind, extra]); },
    appendTurnSummary(event) { context.calls.push(["summary", event]); },
    attachTurnSources(body) { context.calls.push(["sources", body]); },
    updateThreadMessages(update) { context.messages = update(context.messages); },
    setLiveTurn(update) { context.liveTurn = update(context.liveTurn); },
    setAnnouncement(text) { context.calls.push(["announce", text]); },
    setThreads(update) { context.threads = update(context.threads); },
    scopeThread: (thread, projectRoot, projectName) => ({ ...thread, projectRoot, projectName }),
    spawnThread(event) { context.calls.push(["spawn", event.title]); },
    checkpoint(messages, boundaryId) { context.calls.push(["checkpoint", messages.length, boundaryId]); },
    recordSteering(receipt) { context.calls.push(["steering", receipt]); },
    stopAssistant() { context.calls.push(["stop"]); },
  };
  return context;
}

test("an event from a different turn changes nothing", () => {
  const turn = turnState();
  const context = fakeContext();
  for (const type of ["turn", "steering", "final", "error", "stopped", "interrupted"]) {
    handleChatTurnEvent({ type, turnId: "turn-2", generation: 0, message: { body: "Hi" } }, turn, context);
  }
  assert.deepEqual(turn, turnState());
  assert.deepEqual(context.calls, []);
});

test("a turn event from an older generation is skipped and a newer one becomes current", () => {
  const turn = turnState({ generation: 2 });
  const context = fakeContext();
  handleChatTurnEvent({ type: "turn", turnId: "turn-1", generation: 1 }, turn, context);
  assert.equal(turn.generation, 2);
  assert.equal(turn.ready, false);
  handleChatTurnEvent({ type: "turn", turnId: "turn-1", generation: 3 }, turn, context);
  assert.equal(turn.generation, 3);
  assert.equal(turn.ready, true);
  assert.deepEqual(context.calls, []);
});

test("a stop asked for before the turn was ready is sent once the turn starts", () => {
  const turn = turnState({ stopRequested: true });
  const context = fakeContext();
  handleChatTurnEvent({ type: "turn", generation: 0 }, turn, context);
  assert.deepEqual(context.calls, [["stop"]]);
});

test("events from an older generation are skipped, even stopped and error", () => {
  const turn = turnState({ generation: 1 });
  const context = fakeContext();
  for (const type of ["thought", "final", "changes", "recovery", "compaction", "stopped", "error", "interrupted"]) {
    handleChatTurnEvent({ type, generation: 0, text: "old", message: { body: "old" }, changes: { files: 1 } }, turn, context);
  }
  assert.deepEqual(turn, turnState({ generation: 1 }));
  assert.deepEqual(context.calls, []);
  assert.deepEqual(context.liveTurn, { id: "summary", startedAt: 5 });
});

test("steering receipts are recorded whatever their generation", () => {
  const context = fakeContext();
  handleChatTurnEvent({ type: "steering", generation: 7, receipt: { requestId: "r1" } }, turnState(), context);
  assert.deepEqual(context.calls, [["steering", { requestId: "r1" }]]);
});

test("interrupted raises the generation, adds the continuation and checkpoints it", () => {
  const turn = turnState();
  const context = fakeContext();
  handleChatTurnEvent({
    type: "interrupted", generation: 0,
    partial: { changes: { files: 2 }, completedAt: "2026-12-01T00:00:00Z", durationMs: 40 },
    messages: [
      { role: "user", body: "first" },
      { role: "system", body: "Continue from here" },
      { role: "user", body: "Also do this" },
    ],
  }, turn, context);
  assert.equal(turn.generation, 1);
  assert.deepEqual(context.messages, [
    { role: "system", body: "Continue from here", id: "id-1", kind: "continuation-context" },
    { role: "user", body: "Also do this", id: "id-2", kind: undefined, remModelSelection: { provider: "claude_code" } },
  ]);
  assert.equal(turn.contextBoundaryId, "id-2");
  assert.deepEqual(context.calls, [
    ["append", "", "turn-summary", { changes: { files: 2 }, completedAt: "2026-12-01T00:00:00Z", durationMs: 40 }],
    ["checkpoint", 3, "id-2"],
  ]);
  // Events from the old generation no longer count.
  handleChatTurnEvent({ type: "final", generation: 0, message: { body: "stale" } }, turn, context);
  assert.equal(turn.finalReceived, false);
});

test("interrupted without a system message keeps the boundary and skips the checkpoint", () => {
  const turn = turnState();
  const context = fakeContext();
  handleChatTurnEvent({ type: "interrupted", messages: [{ role: "user", body: "first" }] }, turn, context);
  assert.equal(turn.generation, 1);
  assert.equal(turn.contextBoundaryId, "user-1");
  assert.deepEqual(context.calls, []);
});

test("stopped throws an AbortError so the stop path runs", () => {
  assert.throws(() => handleChatTurnEvent({ type: "stopped", generation: 0 }, turnState(), fakeContext()),
    error => error instanceof DOMException && error.name === "AbortError");
});

test("error keeps the partial reply and summary, ends the live turn and throws", () => {
  const turn = turnState();
  const context = fakeContext();
  const event = { type: "error", error: "Provider failed", resumeAvailable: true, message: { body: "Half a reply" }, durationMs: 9 };
  assert.throws(() => handleChatTurnEvent(event, turn, context), { message: "Provider failed" });
  assert.equal(turn.resumeAvailable, true);
  assert.equal(context.liveTurn, null);
  assert.deepEqual(context.calls, [["append", "Half a reply", "final", { interrupted: true }], ["summary", event]]);
  assert.throws(() => handleChatTurnEvent({ type: "error", message: { body: " " } }, turn, fakeContext()), { message: "Rem failed" });
  assert.equal(turn.resumeAvailable, false);
});

test("final adds the reply with its sources and summary and ends the live turn", () => {
  const turn = turnState();
  const context = fakeContext();
  const event = { type: "final", message: { body: "Done" }, completedAt: "2026-12-01T00:00:00Z" };
  handleChatTurnEvent(event, turn, context);
  assert.equal(turn.finalReceived, true);
  assert.equal(context.liveTurn, null);
  assert.deepEqual(context.calls, [["append", "Done", "final", {}], ["sources", "Done"], ["summary", event]]);
});

test("changes update the running summary and keep its start time", () => {
  const context = fakeContext();
  handleChatTurnEvent({ type: "changes", changes: { files: 3 } }, turnState(), context);
  assert.deepEqual(context.liveTurn, { id: "summary", role: "assistant", kind: "turn-summary", running: true, startedAt: 5, changes: { files: 3 } });
  context.liveTurn = null;
  handleChatTurnEvent({ type: "changes", changes: { files: 4 } }, turnState(), context);
  assert.equal(context.liveTurn.startedAt, 100);
});

test("thoughts keep stream text as sent, trim whole thoughts and skip empty ones", () => {
  const context = fakeContext();
  handleChatTurnEvent({ type: "thought", text: "  Reading files  " }, turnState(), context);
  handleChatTurnEvent({ type: "thought", text: " more", deltaStreamId: "s1", trace: { kind: "tool" } }, turnState(), context);
  handleChatTurnEvent({ type: "thought", text: "   " }, turnState(), context);
  assert.deepEqual(context.calls, [
    ["append", "Reading files", "thought", { groupId: "group-1", deltaStreamId: undefined, trace: undefined }],
    ["append", " more", "thought", { groupId: "group-1", deltaStreamId: "s1", trace: { kind: "tool" } }],
  ]);
});

test("recovery shows the partial reply, its changes and a notice", () => {
  const context = fakeContext();
  handleChatTurnEvent({ type: "recovery", message: "Resuming", partial: { body: "So far", changes: { files: 1 }, durationMs: 3 } }, turnState(), context);
  assert.deepEqual(context.calls, [
    ["append", "So far", "final", { interrupted: true }],
    ["append", "", "turn-summary", { id: "id-1", changes: { files: 1 }, completedAt: undefined, durationMs: 3 }],
    ["append", "Resuming", "system", { role: "system" }],
    ["announce", "Resuming"],
  ]);
});

test("compaction checkpoints the compacted messages at the current boundary", () => {
  const context = fakeContext();
  handleChatTurnEvent({ type: "compaction", messages: [{ role: "user" }] }, turnState({ contextBoundaryId: "b-2" }), context);
  handleChatTurnEvent({ type: "compaction", message: "Working" }, turnState(), context);
  assert.deepEqual(context.calls, [
    ["checkpoint", 1, "b-2"],
    ["append", "Rem context compacted. Earlier messages are saved.", "system", { role: "system" }],
    ["append", "Working", "system", { role: "system" }],
  ]);
});

test("project-scope moves only this thread and new-thread spawns one", () => {
  const context = fakeContext();
  handleChatTurnEvent({ type: "project-scope", projectRoot: "/work/app", projectName: "App" }, turnState(), context);
  handleChatTurnEvent({ type: "new-thread", title: "Side task" }, turnState(), context);
  assert.deepEqual(context.threads, [{ id: "thread-1", projectRoot: "/work/app", projectName: "App" }, { id: "other" }]);
  assert.deepEqual(context.calls, [["spawn", "Side task"]]);
});

test("unknown and missing events are ignored", () => {
  const context = fakeContext();
  for (const event of [null, { type: "constructor" }, { type: "toString" }, { type: "something-new" }]) {
    handleChatTurnEvent(event, turnState(), context);
  }
  assert.deepEqual(context.calls, []);
});

test("streamed thoughts join the thought before them and a final reply drops a thought that repeated it", () => {
  const thought = { id: "t1", role: "assistant", kind: "thought", body: "Hel", groupId: "g", deltaStreamId: "s" };
  let messages = withAssistantMessage([], thought, "g");
  messages = withAssistantMessage(messages, { ...thought, id: "t2", body: "lo" }, "g");
  assert.deepEqual(messages, [{ ...thought, body: "Hello" }]);
  messages = withAssistantMessage(messages, { ...thought, id: "t3", body: "Other", deltaStreamId: "s2" }, "g");
  assert.equal(messages.length, 2);
  messages = withAssistantMessage(messages, { id: "f", role: "assistant", kind: "final", body: "Hello" }, "g");
  assert.deepEqual(messages.map(message => message.id), ["t3", "f"]);
});
