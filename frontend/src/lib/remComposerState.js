import { useLayoutEffect, useSyncExternalStore } from "react";
import { deleteRemChatDrafts, getChatDraft, REM_CHAT_DRAFT_KEY, remConversationDraftKey, remTaskAnswerDraftKey, setChatDraft } from "./chatDrafts.js";

// Each unsent Rem message lives here, not in its view, so it survives switching
// to another plugin. It stays out of the Rem store so typing doesn't re-render
// the sidebar.
// replyTo is the preview of the message being replied to, sent as refers_to.
// screen is a screenshot for this one message (screenContext.js), kept only in memory.
// replaces is the ID of the user's message they are editing: one whose reply they cancelled,
// or one Rem hasn't read yet (unreadEdit). It is sent with the edit, which takes its place.
// The draft's text is also saved on this computer (chatDrafts.js) so it survives a restart.
const emptyComposer = () => ({ draft: "", attachments: [], error: "", replyTo: null, screen: null, replaces: null, unreadEdit: false });
const composers = new Map();
const listeners = new Set();
let activeRoot = null;

function subscribe(listener) { listeners.add(listener); return () => listeners.delete(listener); }
function emit() { for (const listener of listeners) listener(); }

function sameFile(left, right) {
  return left === right || (left.id && left.id === right.id);
}

// Files and the reply target can be replayed in click order. Text is edited
// in place, so each pending message tracks its own range in the live draft.
function applyFilesAndReply(draft, { files, replyTo = draft.replyTo }) {
  return {
    ...draft,
    attachments: [...files, ...draft.attachments.filter(file => !files.some(back => sameFile(file, back)))],
    replyTo,
  };
}

function shiftRanges(items, from, delta) {
  for (const { range } of items) {
    if (range && range.start >= from) {
      range.start += delta;
      range.end += delta;
    }
  }
}

// Locate the changed part of the textarea value. Only messages touched by
// this edit become user text. Unchanged messages after it move with the edit.
function trackTextEdit(items, before, after) {
  let start = 0;
  while (start < before.length && before[start] === after[start]) start++;
  let end = before.length;
  const delta = after.length - before.length;
  while (end > start && end + delta > start && before[end - 1] === after[end + delta - 1]) end--;
  // Text added or removed next to text that starts the same could sit in several
  // places: a removed line "Send the report." above "Send the email." looks like an
  // edit across both. Take the place where it is whole lines, so it touches one message.
  if (end === start || end + delta === start) {
    const longer = delta < 0 ? before : after;
    const length = Math.abs(delta);
    let line = start;
    while (line && longer[line - 1] !== "\n" && longer[line - 1] === longer[line + length - 1]) line--;
    if (!line || longer[line - 1] === "\n") {
      end -= start - line;
      start = line;
    }
  }
  for (const item of items) {
    const { range } = item;
    if (!range) continue;
    if (range.start < end && range.end > start) item.range = null;
  }
  shiftRanges(items, end, delta);
  // Typing at either edge also edits that message unless the new text
  // is on a separate line.
  for (const item of items) {
    const { range } = item;
    if (!range) continue;
    if ((range.start && after[range.start - 1] !== "\n") ||
        (range.end < after.length && after[range.end] !== "\n")) item.range = null;
  }
}

function removeMessageText(items, draft, range) {
  if (!range) return draft;
  let { start, end } = range;
  // Remove one joining newline, even when this is now the last message.
  if (end < draft.length) end++;
  else if (start) start--;
  shiftRanges(items, end, start - end);
  return draft.slice(0, start) + draft.slice(end);
}

function keepDraftEdits(batch, previous, changes) {
  batch.answer = null;
  const base = { ...batch.base, ...changes };
  if ("draft" in changes && changes.draft !== previous.draft) {
    trackTextEdit(batch.items, previous.draft, changes.draft);
  }
  if ("replyTo" in changes) {
    for (const item of batch.items) delete item.replyTo;
  }
  if (changes.attachments) {
    const kept = file => changes.attachments.some(next => sameFile(next, file));
    for (const item of batch.items) item.files = item.files.filter(kept);
    const added = changes.attachments.filter(file => !previous.attachments.some(old => sameFile(old, file)));
    base.attachments = [...batch.base.attachments.filter(kept), ...added];
  }
  batch.base = base;
}

// Capture the destination when a paste, screenshot or Take back starts. A late
// result belongs to that draft even if the user is now writing somewhere else.
export function remComposerFor(rootId = activeRoot) {
  if (!composers.has(rootId)) {
    const key = rootId ? remConversationDraftKey(rootId) : REM_CHAT_DRAFT_KEY;
    let state = { ...emptyComposer(), draft: getChatDraft(key) };
    let savedDraft = null;
    let answerKey = null;
    let takeBacks = null;
    function restoreDraft() {
      if (!savedDraft) return;
      state = savedDraft;
      savedDraft = null;
      answerKey = null;
    }
    const composer = {
      rootId,
      read: () => state,
      reply(reference) {
        if (composers.get(rootId) !== composer) return;
        // Switching boxes is not a text edit. Leave the ordinary draft on disk
        // and reopen an answer only when the user picks that exact question.
        if (reference?.taskQuestion) {
          const nextKey = remTaskAnswerDraftKey(rootId, reference.id);
          if (nextKey === answerKey) return;
          savedDraft ??= state;
          answerKey = nextKey;
          if (takeBacks) takeBacks.answer = null;
          state = { ...emptyComposer(), draft: getChatDraft(answerKey), replyTo: reference };
          emit();
        } else {
          restoreDraft();
          composer.update({ replyTo: reference });
        }
      },
      putBack(message, { edit = false } = {}) {
        const answer = answerKey && { state, key: answerKey };
        restoreDraft();
        if (edit && answer && state.replaces === message.id) {
          emit();
          return;
        }

        const text = message.body || "";
        const prefix = text && state.draft ? text + "\n" : text;
        const item = {
          range: !edit && text ? { start: 0, end: text.length } : null,
          files: message.attachments || [], replyTo: message.referenced || null, pending: !edit,
        };
        if (!edit) takeBacks ??= { base: state, items: [], answer: null };
        if (takeBacks) {
          shiftRanges(takeBacks.items, 0, prefix.length);
          takeBacks.items.push(item);
          if (answer) takeBacks.answer = answer;
        }
        state = applyFilesAndReply({ ...state, draft: prefix + state.draft }, item);
        if (edit) {
          const editing = { replaces: message.id, unreadEdit: true };
          state = { ...state, ...editing };
          if (takeBacks) keepDraftEdits(takeBacks, state, editing);
        }
        setChatDraft(key, state.draft);
        emit();
        if (edit) return;

        return accepted => {
          if (composers.get(rootId) !== composer || !item.pending) return;
          const batch = takeBacks;
          item.pending = false;
          if (!accepted) batch.items = batch.items.filter(entry => entry !== item);
          if (!batch.items.some(entry => entry.pending)) takeBacks = null;
          if (accepted) return;

          const draft = removeMessageText(batch.items, (savedDraft ?? state).draft, item.range);
          const ordinary = batch.items.reduce(applyFilesAndReply, { ...batch.base, draft });
          setChatDraft(key, draft);
          if (savedDraft) savedDraft = ordinary;
          else if (!batch.items.length && batch.answer) {
            savedDraft = ordinary;
            answerKey = batch.answer.key;
            state = batch.answer.state;
          } else state = ordinary;
          emit();
        };
      },
      cancelReply() {
        if (composers.get(rootId) !== composer) return;
        if (!answerKey) return composer.update({ replyTo: null });
        deleteRemChatDrafts(answerKey);
        restoreDraft();
        emit();
      },
      clear() {
        if (composers.get(rootId) !== composer) return;
        if (answerKey) return composer.cancelReply();
        composers.delete(rootId);
        deleteRemChatDrafts(key);
        emit();
      },
      update(next) {
        if (composers.get(rootId) !== composer) return;
        const previous = state;
        const changes = typeof next === "function" ? next(state) : next;
        if (takeBacks && !answerKey) keepDraftEdits(takeBacks, previous, changes);
        state = { ...state, ...changes };
        if (state.draft !== previous.draft) setChatDraft(answerKey ?? key, state.draft);
        emit();
      },
    };
    composers.set(rootId, composer);
  }
  return composers.get(rootId);
}

export function useRemComposerState(rootId) {
  // Commands from outside the message box go to the visible conversation.
  useLayoutEffect(() => {
    activeRoot = rootId;
    return () => { activeRoot = null; };
  }, [rootId]);
  const snapshot = () => remComposerFor(rootId).read();
  const state = useSyncExternalStore(subscribe, snapshot, snapshot);
  return { ...state, composer: remComposerFor(rootId) };
}

export const REM_DRAFT_CLEANUP_FAILED = "This computer couldn't remove the saved Rem drafts.";

export function resetRemComposer(previousHistory) {
  composers.clear();
  const cleared = deleteRemChatDrafts(undefined, previousHistory);
  emit();
  if (!cleared) throw new Error(REM_DRAFT_CLEANUP_FAILED);
}
