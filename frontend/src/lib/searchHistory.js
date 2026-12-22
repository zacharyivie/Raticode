// The Search plugin's earlier searches on this computer, newest first, and the
// window event that steps through a search's results from the command palette.
const SEARCH_HISTORY_STORAGE_KEY = "raticode.search.history.v1";
const SEARCH_HISTORY_LIMIT = 20;
const STEP_EVENT = "raticode:search-result-step";
// Longer text is kept cut, so a pasted file can't fill the storage.
const TEXT_LIMIT = 2000;

const TEXT_FIELDS = ["query", "include", "exclude"];
const FLAG_FIELDS = ["matchCase", "wholeWord", "regex", "excludeRegex"];

// One search with every field it was made with, or null when it has no query.
function searchEntry(value) {
  if (!value || typeof value !== "object" || typeof value.query !== "string" || !value.query) return null;
  const entry = {};
  for (const field of TEXT_FIELDS) entry[field] = typeof value[field] === "string" ? value[field].slice(0, TEXT_LIMIT) : "";
  for (const field of FLAG_FIELDS) entry[field] = value[field] === true;
  return entry;
}

export function sameSearch(left, right) {
  return Boolean(left && right) && [...TEXT_FIELDS, ...FLAG_FIELDS].every((field) => left[field] === right[field]);
}

export function loadSearchHistory(storage = globalThis.window?.localStorage) {
  try {
    const value = JSON.parse(storage?.getItem(SEARCH_HISTORY_STORAGE_KEY) || "[]");
    return Array.isArray(value) ? value.map(searchEntry).filter(Boolean).slice(0, SEARCH_HISTORY_LIMIT) : [];
  } catch {
    return [];
  }
}

function saveSearchHistory(entries, storage) {
  try {
    if (entries.length) storage?.setItem(SEARCH_HISTORY_STORAGE_KEY, JSON.stringify(entries));
    else storage?.removeItem(SEARCH_HISTORY_STORAGE_KEY);
  } catch {
    // History is a convenience; Search works without storage.
  }
}

// Puts the search first. The same search made again moves up instead of repeating.
export function rememberSearch(search, storage = globalThis.window?.localStorage) {
  const entry = searchEntry(search);
  const entries = loadSearchHistory(storage);
  if (!entry) return entries;
  const next = [entry, ...entries.filter((existing) => !sameSearch(existing, entry))].slice(0, SEARCH_HISTORY_LIMIT);
  saveSearchHistory(next, storage);
  return next;
}

export function clearSearchHistory(storage = globalThis.window?.localStorage) {
  saveSearchHistory([], storage);
}

// Asks the Search panel to open its next (1) or previous (-1) result. Direction 0
// only asks. Returns whether a Search panel had results to step through.
export function stepSearchResults(direction) {
  const detail = { direction, handled: false };
  globalThis.window?.dispatchEvent(new CustomEvent(STEP_EVENT, { detail }));
  return detail.handled;
}

// The Search panel's side: listener(direction) returns whether it had results.
export function onSearchResultStep(listener) {
  const handle = (event) => {
    const detail = event?.detail;
    if (!detail || detail.handled) return;
    detail.handled = Boolean(listener(detail.direction));
  };
  window.addEventListener(STEP_EVENT, handle);
  return () => window.removeEventListener(STEP_EVENT, handle);
}
