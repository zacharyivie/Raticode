import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { apiJson } from "./api.js";
import { fetchLastKnown, prefetchLastKnown, readLastKnown, writeLastKnown } from "./lastKnown.js";

// Settings sections draw the last answer they had at once and refresh behind it, instead
// of a "Loading…" line on every visit. The copies stay in memory only: some answers name
// secrets or credentials, and a first visit after a restart is covered by starting the
// reads when Settings opens (prefetchSettingsReads), before its sections have drawn.

export const SETTINGS_READ_KEYS = Object.freeze({
  shortcuts: "settings:workflow-shortcuts",
  jev: "settings:jev",
  profiles: "settings:provider-profiles",
  computers: "settings:computers",
  memories: "settings:rem-memories",
  rems: "settings:rems",
  commit: "settings:commit-settings",
});

export const settingsReadKey = (name, ...scope) => [SETTINGS_READ_KEYS[name] || `settings:${name}`, ...scope.map(part => String(part ?? ""))].join(":");

// The reads Settings makes for every user, whatever project is open. Each module is
// imported when the read starts, so Settings' code stays out of the window's first load.
export const SETTINGS_LOADERS = Object.freeze({
  shortcuts: () => import("./workflowShortcuts.js").then(module => module.listWorkflowShortcuts({ details: true })),
  jev: () => apiJson("/classifiers/jev", { failure: "Jev settings couldn't be loaded." }),
  profiles: () => apiJson("/provider/profiles", { failure: "Local model server profiles couldn't be loaded." }),
  computers: async () => {
    const [listed, placement] = await Promise.all(["/computers", "/computers/placement"].map(
      path => apiJson(path, { cache: "no-store", failure: "Computers could not be loaded." }),
    ));
    return { computers: listed.computers ?? [], placement };
  },
  memories: () => import("./remMemory.js").then(module => module.loadRemMemories()),
  rems: () => import("./remHomeStore.js").then(module => module.request("/rems")),
  commit: async () => {
    const failure = "Could not load commit settings.";
    const value = await apiJson("/provider/commit-settings", { failure });
    // apiJson returns {} for an empty or unreadable reply. Don't cache it as a preference.
    if (typeof value.template !== "string" || typeof value.autoCommit !== "boolean" || typeof value.stripCoAuthors !== "boolean") {
      throw new Error(failure);
    }
    return value;
  },
});

// Starts every read above; sections that mount while one is under way share it.
export function prefetchSettingsReads(loaders = SETTINGS_LOADERS) {
  for (const [name, load] of Object.entries(loaders)) prefetchLastKnown(settingsReadKey(name), load);
}

const useBeforePaint = typeof window === "undefined" ? useEffect : useLayoutEffect;

// One section's read with its last-known copy. `apply(value)` puts an answer on screen; it
// runs before the first paint with the copy, then again with the fresh answer. A save that
// started while the read was out makes the read's answer older than what the save
// returned, so that answer isn't applied: pass the section's busy flag as `saving`.
// The section passes what it shows now as `shown`, so the copy follows its saves.
// `loading` is true only while there is no copy and no answer yet.
export function useSettingsRead(key, load, apply, { saving = false, shown } = {}) {
  const [state, setState] = useState(() => ({ key, ready: Boolean(key) && readLastKnown(key) !== undefined, error: "" }));
  const applyRef = useRef(apply);
  applyRef.current = apply;
  const loadRef = useRef(load);
  loadRef.current = load;
  const saves = useRef(0);
  const shownRef = useRef(shown);
  shownRef.current = shown;
  useEffect(() => { if (saving) saves.current += 1; }, [saving]);
  useEffect(() => { if (key && shown != null) writeLastKnown(key, shown); }, [key, shown]);

  // Only the newest read's answer is applied; one replaced by a later read is older.
  const generation = useRef(0);
  const read = useCallback((fresh = false) => {
    if (!key) return Promise.resolve(undefined);
    const mine = ++generation.current;
    const before = saves.current;
    return fetchLastKnown(key, () => loadRef.current(), { fresh }).then(value => {
      if (generation.current !== mine) return value;
      if (saves.current === before) applyRef.current(value);
      // What a save returned is newer than this answer, so it stays the copy.
      else if (shownRef.current != null) writeLastKnown(key, shownRef.current);
      setState({ key, ready: true, error: "" });
      return value;
    }, failure => {
      if (generation.current === mine) setState(current => ({ ...current, key, error: failure?.message || String(failure) }));
      return undefined;
    });
  }, [key]);

  useBeforePaint(() => {
    if (!key) return undefined;
    const cached = readLastKnown(key);
    if (cached !== undefined) applyRef.current(cached);
    setState({ key, ready: cached !== undefined, error: "" });
    void read();
    // A section that closes drops its read's answer.
    return () => { generation.current += 1; };
  }, [key, read]);

  // A new read after a change; it replaces any read under way, and its answer becomes the copy.
  const reload = useCallback(() => read(true), [read]);
  const current = state.key === key;
  return { loading: Boolean(key) && !(current && (state.ready || state.error)), error: current ? state.error : "", reload };
}
