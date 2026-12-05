import { removeTrailingDuplicateOutputThought } from "./chatThreads.js";

// Adds one of Rem's messages to a thread. A streamed thought joins the thought
// before it, and a final reply drops the thoughts that only repeated it.
export function withAssistantMessage(messages, message, thoughtGroupId) {
  const previous = messages.at(-1);
  if (message.kind === "thought" && message.deltaStreamId && previous?.kind === "thought"
      && previous.groupId === message.groupId && previous.deltaStreamId === message.deltaStreamId) {
    return [...messages.slice(0, -1), { ...previous, body: previous.body + message.body }];
  }
  const kept = message.kind === "final" ? removeTrailingDuplicateOutputThought(messages, message.body, thoughtGroupId) : messages;
  return [...kept, message];
}

// Handles one event from a Rem chat turn's stream.
//
// `turn` is the live turn state shared with the stop and steer buttons:
// { turnId, generation, ready, stopRequested, finalReceived, resumeAvailable, contextBoundaryId }.
// It is changed in place.
//
// `context` holds callbacks already bound to the turn's thread:
// appendAssistantMessage(body, kind, extra), appendTurnSummary(event), attachTurnSources(body),
// updateThreadMessages(update), setLiveTurn(update), setAnnouncement(text),
// setThreads(update), scopeThread(thread, projectRoot, projectName), spawnThread(event),
// checkpoint(messages, boundaryId), recordSteering(receipt), stopAssistant(), newId(),
// and the values threadId, selection, thoughtGroupId, turnSummaryId and startedAt.
//
// A "stopped" event throws an AbortError and an "error" event throws an Error,
// so the caller's catch blocks end the turn.
export function handleChatTurnEvent(event, turn, context) {
  if (!event) return;
  if (event.turnId && event.turnId !== turn.turnId) return;
  if (event.type === "turn") return startGeneration(event, turn, context);
  if (event.type === "steering") return context.recordSteering(event.receipt);
  if (event.generation != null && event.generation !== turn.generation) return;
  HANDLERS.get(event.type)?.(event, turn, context);
}

const HANDLERS = new Map([
  ["interrupted", interruptedTurn],
  ["stopped", () => { throw new DOMException("Rem stopped", "AbortError"); }],
  ["project-scope", scopeToProject],
  ["new-thread", (event, _turn, context) => context.spawnThread(event)],
  ["thought", thoughtEvent],
  ["recovery", recoveryEvent],
  ["compaction", compactionEvent],
  ["final", finalEvent],
  ["changes", changesEvent],
  ["error", errorEvent],
]);

function startGeneration(event, turn, context) {
  if (event.generation < turn.generation) return;
  turn.generation = event.generation;
  turn.ready = true;
  if (turn.stopRequested) void context.stopAssistant();
}

function partialSummary(partial) {
  return { changes: partial.changes, completedAt: partial.completedAt, durationMs: partial.durationMs };
}

// The user steered mid-turn: the server restarts the turn with the transcript so far.
function interruptedTurn(event, turn, context) {
  turn.generation += 1;
  const transcript = Array.isArray(event.messages) ? event.messages : [];
  const start = transcript.findLastIndex(message => message.role === "system");
  const additions = transcript.slice(start < 0 ? transcript.length : start)
    .map(message => ({ ...message, id: context.newId(), kind: message.role === "system" ? "continuation-context" : undefined,
      ...(message.role === "user" ? { remModelSelection: context.selection } : {}),
    }));
  if (event.partial?.changes) context.appendAssistantMessage("", "turn-summary", partialSummary(event.partial));
  if (!additions.length) return;
  context.updateThreadMessages(current => [...current, ...additions]);
  turn.contextBoundaryId = additions.at(-1).id;
  context.checkpoint(transcript, turn.contextBoundaryId);
}

function scopeToProject(event, _turn, context) {
  context.setThreads(current => current.map(thread => thread.id === context.threadId
    ? context.scopeThread(thread, event.projectRoot, event.projectName) : thread));
}

function thoughtEvent(event, _turn, context) {
  const deltaStreamId = typeof event.deltaStreamId === "string" ? event.deltaStreamId : "";
  const thought = deltaStreamId ? String(event.text ?? "") : String(event.text ?? "").trim();
  if (!thought) return;
  context.appendAssistantMessage(thought, "thought", {
    groupId: context.thoughtGroupId,
    deltaStreamId: deltaStreamId || undefined,
    trace: event.trace && typeof event.trace === "object" ? event.trace : undefined,
  });
}

function recoveryEvent(event, _turn, context) {
  const body = event.partial?.body ?? "";
  if (body.trim()) context.appendAssistantMessage(body, "final", { interrupted: true });
  if (event.partial?.changes) {
    context.appendAssistantMessage("", "turn-summary", { id: context.newId(), ...partialSummary(event.partial) });
  }
  context.appendAssistantMessage(event.message || "Rem is resuming the interrupted response.", "system", { role: "system" });
  context.setAnnouncement(event.message);
}

function compactionEvent(event, turn, context) {
  if (!Array.isArray(event.messages)) {
    context.appendAssistantMessage(event.message || "Compacting Rem context", "system", { role: "system" });
    return;
  }
  context.checkpoint(event.messages, turn.contextBoundaryId);
  context.appendAssistantMessage(event.message || "Rem context compacted. Earlier messages are saved.", "system", { role: "system" });
}

function finalEvent(event, turn, context) {
  turn.finalReceived = true;
  const body = event.message?.body ?? "";
  if (body.trim()) {
    context.appendAssistantMessage(body, "final");
    context.attachTurnSources(body);
  }
  context.appendTurnSummary(event);
  context.setLiveTurn(() => null);
}

function changesEvent(event, _turn, context) {
  context.setLiveTurn(current => ({
    ...(current ?? {}),
    id: context.turnSummaryId,
    role: "assistant",
    kind: "turn-summary",
    running: true,
    startedAt: current?.startedAt ?? context.startedAt,
    changes: event.changes,
  }));
}

function errorEvent(event, turn, context) {
  turn.resumeAvailable = event.resumeAvailable === true;
  const body = event.message?.body ?? "";
  if (body.trim()) context.appendAssistantMessage(body, "final", { interrupted: true });
  context.appendTurnSummary(event);
  context.setLiveTurn(() => null);
  throw new Error(event.error || "Rem failed");
}
