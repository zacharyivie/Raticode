// Where Rem's thread copies are kept on this computer: the storage names of each thread's
// meta entry and messages, and the index that lists the threads, newest first. The chat
// pane, Rem home and the phone sync all use these, so this module imports nothing.
export const THREAD_INDEX_KEY = "gofer-flow-chat-threads";
export const threadMetaKey = id => `gofer-flow-chat-thread-meta:${id}`;
export const threadMessagesKey = id => `gofer-flow-chat-thread:${id}`;

// The getter itself can throw SecurityError before a window reads any key.
export function localChatStorage() {
  try { return globalThis.window?.localStorage ?? null; } catch { return null; }
}

const newestFirst = (a, b) => String(b.updatedAt || "").localeCompare(String(a.updatedAt || ""));

// Only entries with a string id; a missing, unreadable or non-list index reads as empty.
export function readThreadIndex(storage) {
  let index;
  try { index = JSON.parse(storage.getItem(THREAD_INDEX_KEY) || "[]"); } catch { return []; }
  return Array.isArray(index) ? index.filter(entry => entry && typeof entry === "object" && typeof entry.id === "string") : [];
}

export function readThreadMeta(storage, id) {
  try { return JSON.parse(storage.getItem(threadMetaKey(id)) || "null"); } catch { return null; }
}
export function writeThreadMeta(storage, id, meta) { storage.setItem(threadMetaKey(id), JSON.stringify(meta)); }
export function removeThreadMeta(storage, id) { storage.removeItem(threadMetaKey(id)); }

// Adds or replaces index entries with one read and one write. A later entry for the same
// id wins, and the index stays newest first by updatedAt.
export function putIndexEntries(storage, entries) {
  const fresh = new Map();
  for (const entry of entries) fresh.set(entry.id, entry);
  if (!fresh.size) return;
  const kept = readThreadIndex(storage).filter(entry => !fresh.has(entry.id));
  storage.setItem(THREAD_INDEX_KEY, JSON.stringify([...fresh.values(), ...kept].sort(newestFirst)));
}

export function dropIndexEntries(storage, ids) {
  const dropped = new Set(ids);
  storage.setItem(THREAD_INDEX_KEY, JSON.stringify(readThreadIndex(storage).filter(entry => !dropped.has(entry.id))));
}
