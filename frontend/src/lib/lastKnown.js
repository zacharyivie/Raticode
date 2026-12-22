// Last-known copies of what a view showed, so the next time it opens it draws that
// copy at once and refreshes behind it instead of starting from "Loading…".
// Every copy is kept in memory for this window. A caller that passes `stored: true`
// also keeps it in localStorage so it survives a restart: only for small data that
// holds no secret, since localStorage is a plain file on disk.
const memory = new Map();
const pending = new Map();
const STORAGE_PREFIX = "raticode.lastKnown.v1.";
// A stored copy larger than this stays in memory only.
const MAX_STORED_CHARS = 256 * 1024;

function defaultStorage() {
  return globalThis.window?.localStorage ?? null;
}

export function readLastKnown(key, { stored = false, recent = 0, storage = defaultStorage() } = {}) {
  if (memory.has(key)) {
    const value = memory.get(key);
    // Reading a copy counts as using it, so a recently-used family keeps it longest.
    if (recent > 0) { memory.delete(key); memory.set(key, value); }
    return value;
  }
  if (!stored || !storage) return undefined;
  try {
    const raw = storage.getItem(STORAGE_PREFIX + key);
    if (raw == null) return undefined;
    const value = JSON.parse(raw)?.value;
    if (value === undefined) return undefined;
    memory.set(key, value);
    return value;
  } catch {
    return undefined;
  }
}

// A key's family is the text before its first ":", such as "commit.diff".
function family(key) {
  const end = key.indexOf(":");
  return end < 0 ? key : key.slice(0, end);
}

// With `recent: N`, only the N copies of this key's family used last are kept, so
// detail panes (diffs, histories) keep a small recently-used set rather than everything.
function trimFamily(key, recent) {
  if (!(recent > 0)) return;
  const name = family(key);
  const same = [...memory.keys()].filter(item => family(item) === name);
  for (const item of same.slice(0, Math.max(0, same.length - recent))) memory.delete(item);
}

export function writeLastKnown(key, value, { stored = false, recent = 0, storage = defaultStorage(), replacePending = false } = {}) {
  if (value === undefined) return;
  // A successful save can supersede an older read. Its callers still get the
  // original promise, but it can't overwrite this copy or serve new readers.
  if (replacePending) pending.delete(key);
  // Moves the key to the end, so the family's oldest copies are the ones dropped.
  memory.delete(key);
  memory.set(key, value);
  trimFamily(key, recent);
  if (!stored || !storage) return;
  try {
    const raw = JSON.stringify({ value });
    if (raw.length > MAX_STORED_CHARS) storage.removeItem(STORAGE_PREFIX + key);
    else storage.setItem(STORAGE_PREFIX + key, raw);
  } catch { /* A full or missing localStorage only costs the copy after a restart. */ }
}

// Drops every copy whose key starts with `prefix`, such as after the data folder changes.
export function forgetLastKnown(prefix = "", { storage = defaultStorage() } = {}) {
  for (const key of [...memory.keys()]) if (key.startsWith(prefix)) memory.delete(key);
  for (const key of [...pending.keys()]) if (key.startsWith(prefix)) pending.delete(key);
  if (!storage) return;
  try {
    const names = [];
    for (let index = 0; index < storage.length; index += 1) {
      const name = storage.key(index);
      if (name?.startsWith(STORAGE_PREFIX + prefix)) names.push(name);
    }
    for (const name of names) storage.removeItem(name);
  } catch { /* Nothing stored to forget. */ }
}

// Starts a read and keeps its answer as the last-known copy. Reads of the same key
// already under way are shared, so a hover, a focus and the click make one request.
// `fresh: true` starts a new read even when one is under way (after a change the
// older read can't have seen); the older read's answer is then not kept.
export function fetchLastKnown(key, load, { fresh = false, ...options } = {}) {
  const running = pending.get(key);
  if (running && !fresh) return running;
  const promise = Promise.resolve()
    .then(load)
    .then(value => {
      if (pending.get(key) === promise) writeLastKnown(key, value, options);
      return value;
    })
    .finally(() => {
      if (pending.get(key) === promise) pending.delete(key);
    });
  pending.set(key, promise);
  return promise;
}

// Fire-and-forget form of fetchLastKnown for hover, focus and button-press prefetches.
export function prefetchLastKnown(key, load, options = {}) {
  if (!key) return;
  fetchLastKnown(key, load, options).catch(() => {});
}
