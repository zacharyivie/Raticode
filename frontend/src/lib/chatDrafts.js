import { localChatStorage } from "./threadStorage.js";

// Unsent chat text, kept in localStorage so it survives a restart, an update or a reload.
// Only the text is kept: attachments, screenshots and reply-to previews stay in memory.
// Entries are [key, text] pairs, oldest first, for threads, Rem chat, conversations and task answers.
const CHAT_DRAFTS_KEY = "raticode.chatDrafts.v1";
// The chat cache is saved later and may never have been written. All Rem
// drafts share one history ID, kept separately from the existing text pairs.
const REM_DRAFT_HISTORY_KEY = "raticode.remDraftHistory.v1";
export const REM_CHAT_DRAFT_KEY = "rem";
const REM_CONVERSATION_PREFIX = "rem:";
const REM_ANSWER_PREFIX = "rem-answer:";
const REM_DRAFT_DELETIONS = "raticode.remDraftDeletions.v1";
const ALL_REM_DRAFTS = "*";
const NEW_THREAD_DRAFT_KEY = "new-thread";
const CHAT_DRAFT_MAX_CHARS = 20000;
const CHAT_DRAFT_MAX_COUNT = 50;
const CHAT_DRAFT_SAVE_DELAY_MS = 500;
const MAX_KEY_LENGTH = 512;

export const threadDraftKey = threadId => threadId ? `thread:${threadId}` : NEW_THREAD_DRAFT_KEY;

// Keep the original main chat key so drafts from earlier versions still open.
export const remConversationDraftKey = rootId => REM_CONVERSATION_PREFIX + rootId;
export const remTaskAnswerDraftKey = (rootId, questionId) => REM_ANSWER_PREFIX + JSON.stringify([rootId, questionId]);

const isRemDraft = key => key === REM_CHAT_DRAFT_KEY || (typeof key === "string" &&
  (key.startsWith(REM_CONVERSATION_PREFIX) || key.startsWith(REM_ANSWER_PREFIX)));

function savedRemHistory(storage, drafts) {
  if (![...drafts.keys()].some(isRemDraft)) return null;
  try { return storage?.getItem(REM_DRAFT_HISTORY_KEY) || null; }
  catch { return null; }
}

// Return the previous owner so the first live read can invalidate old drafts
// even when the desktop restarted without a cached chat.
export function setRemDraftHistory(id, { cached = false } = {}) {
  const current = currentStore();
  const previous = current.historyId;
  // A cached chat is useful for typing before the first poll, but a saved
  // draft can be newer than that chat.
  if (cached && previous) return previous;
  current.historyId = id;
  if (current.recoveredHistory) {
    // Either copy may be newer. Only the server can tell us which one to keep.
    if (current.recoveredHistory !== id) {
      current.deletionHistory = current.recoveredHistory;
      current.deletions.add(ALL_REM_DRAFTS);
    }
    current.recoveredHistory = null;
  }
  if (!previous && !current.deletions.size && [...current.drafts.keys()].some(isRemDraft)) {
    // Adopt drafts written before history IDs were saved.
    try { current.storage?.setItem(REM_DRAFT_HISTORY_KEY, id); }
    catch { /* The next draft save will retry. */ }
  }
  return previous;
}

// Remember only which saved texts to remove. A reload must never restore
// those texts while storage is still refusing the deletion.
function pendingRemDeletions(storage, owner) {
  try {
    const saved = JSON.parse(storage?.getItem(REM_DRAFT_DELETIONS) || "[]");
    if (owner && saved.historyId && saved.historyId !== owner) return new Set();
    const keys = Array.isArray(saved) ? saved : saved.keys;
    return new Set(keys.filter(key => key === ALL_REM_DRAFTS || isRemDraft(key)));
  } catch { return new Set(); }
}

function matchesDeletion(keys, key) {
  return keys.has(ALL_REM_DRAFTS) ? isRemDraft(key) : keys.has(key);
}

// Session storage can survive a reload even when local storage refuses writes.
// If neither accepts the marker, keep retrying in memory.
function rememberRemDeletions({ deletions, deletionHistory, storage, session }) {
  const marker = JSON.stringify({ historyId: deletionHistory, keys: [...deletions] });
  for (const source of [storage, session]) {
    if (!source) continue;
    try { source.setItem(REM_DRAFT_DELETIONS, marker); break; }
    catch { continue; }
  }
  return false;
}

function removeSavedRemDrafts(current) {
  const { win, storage, session, deletions, deletionHistory } = current;
  if (!deletions.size) return true;
  if (win && !storage) return rememberRemDeletions(current);
  try {
    const owner = storage?.getItem(REM_DRAFT_HISTORY_KEY);
    if (owner && deletionHistory && owner !== deletionHistory) {
      // Another window already replaced the old drafts. Pick up what it
      // saved without overwriting edits made here while cleanup was pending.
      if (owner === current.historyId) {
        for (const [key, text] of loadChatDrafts(storage)) {
          if (!current.drafts.has(key)) current.drafts.set(key, text);
        }
        keepNewest(current.drafts);
      }
    } else {
      // An unrelated edit may exceed the quota. Shrink only the saved copy.
      const saved = savedDraftEntries(storage);
      const kept = saved.filter(entry => !Array.isArray(entry) || !matchesDeletion(deletions, entry[0]));
      if (kept.length !== saved.length) writeDraftEntries(storage, kept);
    }
    for (const source of [storage, session]) {
      if (pendingRemDeletions(source, deletionHistory).size) source.removeItem(REM_DRAFT_DELETIONS);
    }
    deletions.clear();
    return true;
  } catch { return rememberRemDeletions(current); }
}

export function deleteRemChatDrafts(key = ALL_REM_DRAFTS, historyId) {
  const current = currentStore();
  if (key === ALL_REM_DRAFTS) {
    for (const id of current.drafts.keys()) if (isRemDraft(id)) current.drafts.delete(id);
    current.deletions.clear();
  } else current.drafts.delete(key);
  if (!current.deletions.size) current.deletionHistory = historyId || current.historyId;
  current.deletions.add(key);
  return removeSavedRemDrafts(current);
}

// A retry touches only storage. The user may already be writing a new message.
export function retryRemDraftCleanup() {
  const current = currentStore();
  if (!current.deletions.size) return true;
  if (!removeSavedRemDrafts(current)) return false;
  if (current.dirty) scheduleSave();
  return true;
}

// Malformed data has no restorable drafts. A failed storage read must still
// reach the caller, especially when confirming a deletion.
function savedDraftEntries(storage) {
  const raw = storage?.getItem(CHAT_DRAFTS_KEY);
  if (!raw) return [];
  try {
    const entries = JSON.parse(raw);
    return Array.isArray(entries) ? entries : [];
  } catch { return []; }
}

function loadChatDrafts(storage) {
  const drafts = new Map();
  try {
    for (const entry of savedDraftEntries(storage)) {
      if (!Array.isArray(entry) || entry.length !== 2) continue;
      const [key, text] = entry;
      if (typeof key !== "string" || !key || key.length > MAX_KEY_LENGTH) continue;
      if (typeof text !== "string" || !text || text.length > CHAT_DRAFT_MAX_CHARS) continue;
      drafts.delete(key);
      drafts.set(key, text);
    }
  } catch { return new Map(); }
  return keepNewest(drafts);
}

function writeDraftEntries(storage, entries, historyId) {
  const hasRem = entries.some(entry => Array.isArray(entry) && isRemDraft(entry[0]));
  if (hasRem && historyId && storage.getItem(REM_DRAFT_HISTORY_KEY) !== historyId) {
    storage.setItem(REM_DRAFT_HISTORY_KEY, historyId);
  }
  if (entries.length) storage.setItem(CHAT_DRAFTS_KEY, JSON.stringify(entries));
  else storage.removeItem(CHAT_DRAFTS_KEY);
  if (!hasRem && storage.getItem(REM_DRAFT_HISTORY_KEY)) storage.removeItem(REM_DRAFT_HISTORY_KEY);
}

function saveChatDrafts({ drafts, storage, historyId }) {
  try {
    const entries = [...drafts].slice(-CHAT_DRAFT_MAX_COUNT);
    if (!storage) return entries.length === 0;
    // A typing timer in an older window can fire before it learns of a reset.
    const owner = storage.getItem(REM_DRAFT_HISTORY_KEY);
    if (owner && historyId && owner !== historyId) return false;
    writeDraftEntries(storage, entries, historyId);
    return true;
  } catch { return false; }
}

function keepNewest(drafts) {
  for (const key of drafts.keys()) {
    if (drafts.size <= CHAT_DRAFT_MAX_COUNT) break;
    drafts.delete(key);
  }
  return drafts;
}

// The drafts are read from the window's storage the first time they're needed, and
// again if that storage changes, so every write goes back to the storage it came from.
// Closing or reloading that window saves at once instead of after the typing pause.
let store = null;
let saveTimer;
const watchedWindows = new WeakSet();

function currentStore() {
  const win = globalThis.window;
  const storage = localChatStorage();
  if (store?.storage !== storage || store?.win !== win) {
    // When access returns in this window, apply pending deletions to the
    // saved copy before merging any text typed while storage was unavailable.
    const pending = store && store.win === win && !store.storage ? store : null;
    if (store) flushChatDrafts();
    const drafts = loadChatDrafts(storage);
    let session;
    try { session = win?.sessionStorage; } catch { /* unavailable in some windows */ }
    const owner = savedRemHistory(storage, drafts);
    const deletions = pendingRemDeletions(storage, owner);
    for (const key of pendingRemDeletions(session, owner)) deletions.add(key);
    if (!owner || !pending?.deletionHistory || owner === pending.deletionHistory) {
      for (const key of pending?.deletions || []) deletions.add(key);
    }
    // Keep saved texts from a different history out of the live composers
    // until the next poll identifies which history has been cleared.
    const recoveredHistory = pending?.historyId && owner !== pending.historyId ? owner : null;
    for (const key of drafts.keys()) {
      if (matchesDeletion(deletions, key) || (recoveredHistory && isRemDraft(key))) drafts.delete(key);
    }
    const historyId = pending?.historyId || savedRemHistory(storage, drafts);
    store = { win, storage, session, drafts, deletions, historyId, recoveredHistory, deletionHistory: owner || pending?.deletionHistory, dirty: false };
    removeSavedRemDrafts(store);
    if (pending?.dirty) {
      for (const [key, text] of pending.drafts) {
        drafts.delete(key);
        drafts.set(key, text);
      }
      keepNewest(drafts);
      scheduleSave();
    }
  }
  if (typeof win?.addEventListener === "function" && !watchedWindows.has(win)) {
    watchedWindows.add(win);
    win.addEventListener("beforeunload", flushChatDrafts);
    win.addEventListener("pagehide", flushChatDrafts);
  }
  return store;
}

function scheduleSave() {
  store.dirty = true;
  clearTimeout(saveTimer);
  saveTimer = setTimeout(flushChatDrafts, CHAT_DRAFT_SAVE_DELAY_MS);
}

export function getChatDraft(key) {
  return currentStore().drafts.get(key) || "";
}

// An empty composer clears its draft; the newest change moves to the end, so the oldest drafts go first.
export function setChatDraft(key, text) {
  const { drafts } = currentStore();
  const value = String(text ?? "").slice(0, CHAT_DRAFT_MAX_CHARS);
  if (!value) return deleteChatDraft(key);
  if (drafts.get(key) === value) return;
  drafts.delete(key);
  drafts.set(key, value);
  keepNewest(drafts);
  scheduleSave();
}

export function deleteChatDraft(key) {
  if (currentStore().drafts.delete(key)) scheduleSave();
}

export function flushChatDrafts() {
  clearTimeout(saveTimer);
  if (store && !removeSavedRemDrafts(store)) return false;
  if (!store?.dirty) return true;
  const saved = saveChatDrafts(store);
  if (saved) store.dirty = false;
  return saved;
}
