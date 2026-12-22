import { useEffect, useRef, useState } from "react";
import { ChevronDown, ChevronRight, RefreshCw, Replace, Undo2, X } from "lucide-react";
import { hasUnsavedCodeChanges } from "../lib/codeEditorSessions.js";
import { matchesCommand } from "../lib/settings.js";
import { loadSearchHistory, onSearchResultStep, rememberSearch, sameSearch } from "../lib/searchHistory.js";
import { useConfirm } from "./ConfirmDialog.jsx";

// Shown while the row is hovered or holds focus.
const rowAction = "grid h-6 w-6 place-items-center rounded bg-slate-100 text-muted opacity-0 hover:bg-slate-200 hover:text-ink focus:opacity-100 focus-visible:outline focus-visible:outline-brand group-hover:opacity-100 group-focus-within:opacity-100 disabled:cursor-default disabled:[&>svg]:opacity-40 dark:bg-[#2a2a2e] dark:hover:bg-white/10";

export default function ProjectSearch({ rootPath, active, focusRequest, onOpenFile, onReplace, onBusy, settings, disabled = false }) {
  const inputRef = useRef(null);
  const currentRowRef = useRef(null);
  // Up and Down in the search box: which earlier search is shown, and what was typed before.
  const browsingRef = useRef({ index: -1, draft: null });
  const [confirm, confirmDialog] = useConfirm();
  const previousFocusRequest = useRef(focusRequest);
  const [query, setQuery] = useState("");
  const [matchCase, setMatchCase] = useState(false);
  const [wholeWord, setWholeWord] = useState(false);
  const [regex, setRegex] = useState(false);
  const [include, setInclude] = useState("");
  const [exclude, setExclude] = useState("");
  const [excludeRegex, setExcludeRegex] = useState(false);
  const [showReplace, setShowReplace] = useState(false);
  const [replacement, setReplacement] = useState("");
  const [replacing, setReplacing] = useState(false);
  const [notice, setNotice] = useState("");
  const [replaceError, setReplaceError] = useState("");
  const [undoAvailable, setUndoAvailable] = useState(false);
  // Refresh clears dismissals; the search again after a replace or undo keeps them.
  const [refresh, setRefresh] = useState(0);
  const [reload, setReload] = useState(0);
  const [state, setState] = useState({ status: "idle" });
  // Dismissed files and matches, kept only for the search and refresh they were made in.
  const [dismissed, setDismissed] = useState({ key: "", files: new Set(), matches: new Set() });
  // The highlighted result, kept for the search it was chosen in. step changes on every
  // move so the row scrolls into view; focus says whether the row takes focus too.
  const [current, setCurrent] = useState({ key: "", match: "", step: 0, focus: false });
  useEffect(() => {
    if (active && previousFocusRequest.current !== focusRequest) inputRef.current?.focus();
    previousFocusRequest.current = focusRequest;
  }, [active, focusRequest]);
  // With Replace open, the search also works out what each match becomes.
  const preview = showReplace && replacement ? replacement : undefined;
  const searchKey = JSON.stringify([rootPath, query, matchCase, wholeWord, regex, include, exclude, excludeRegex]);
  useEffect(() => {
    let cancelled = false;
    if (!query || !rootPath) { setState({ status: "idle" }); return; }
    // Keep the same search's results on screen while only the replacement changes.
    setState((current) => current.status === "ready" && current.key === searchKey ? { ...current, pending: true } : { status: "loading" });
    const timer = setTimeout(async () => {
      try {
        const search = window.goferDesktop?.workspace?.searchProject;
        if (!search) throw new Error("Project search requires the desktop app.");
        const result = await search(rootPath, { query, matchCase, wholeWord, regex, include, exclude, excludeRegex, ...(preview === undefined ? {} : { replacement: preview }) });
        // A newer search from this window stopped this one.
        if (result?.cancelled) return;
        if (!cancelled) setState({ status: "ready", key: searchKey, preview, ...result });
      } catch (error) {
        if (!cancelled) setState({ status: "error", message: error.message || String(error) });
      }
    }, 250);
  return () => { cancelled = true; clearTimeout(timer); };
  }, [query, rootPath, matchCase, wholeWord, regex, include, exclude, excludeRegex, preview, searchKey, refresh, reload]);
  const dismissKey = `${searchKey}\n${refresh}`;
  const dismissal = dismissed.key === dismissKey ? dismissed : { files: new Set(), matches: new Set() };
  const matchKey = (file, match) => `${file.path}\n${match.lineNumber}:${match.column}`;
  const results = state.status === "ready" ? state.files : [];
  const shownFiles = results.filter((file) => !dismissal.files.has(file.path))
    .map((file) => ({ ...file, matches: file.matches.filter((match) => !dismissal.matches.has(matchKey(file, match))) }))
    .filter((file) => file.matches.length);
  const shownCount = shownFiles.reduce((total, file) => total + file.matches.length, 0);
  const shownMatches = shownFiles.flatMap((file) => file.matches.map((match) => ({ file, match, id: matchKey(file, match) })));
  const currentId = current.key === searchKey && shownMatches.some((entry) => entry.id === current.match) ? current.match : "";
  // The one row in the list's Tab order: the highlighted one, or the first.
  const tabStopId = currentId || shownMatches[0]?.id || "";
  const dismissedCount = results.reduce((total, file) => total + file.matches.length, 0) - shownCount;
  const searchFields = () => ({ query, matchCase, wholeWord, regex, include, exclude, excludeRegex });
  function showSearch(search) {
    setQuery(search.query);
    setMatchCase(search.matchCase);
    setWholeWord(search.wholeWord);
    setRegex(search.regex);
    setInclude(search.include);
    setExclude(search.exclude);
    setExcludeRegex(search.excludeRegex);
  }
  function rememberShownSearch() {
    if (query && rootPath) rememberSearch(searchFields());
  }
  // Moving to Match case or a filter is still setting up the same search, so only
  // leaving the Search panel keeps it.
  function keepSearchOnLeave(event) {
    if (!event.currentTarget.contains(event.relatedTarget)) rememberShownSearch();
  }
  // Up (older = 1) or Down (newer = -1) through earlier searches, skipping any that
  // match what's in the boxes. Down past the newest puts back what was typed.
  function browseHistory(older) {
    const entries = loadSearchHistory();
    const browsing = browsingRef.current;
    const shown = searchFields();
    if (browsing.index < 0) {
      if (older < 0 || !entries.length) return false;
      browsing.draft = shown;
    }
    let index = browsing.index;
    do index += older; while (index >= 0 && index < entries.length && sameSearch(entries[index], shown));
    if (index >= entries.length) return true;
    if (index < 0) {
      showSearch(browsing.draft);
      browsingRef.current = { index: -1, draft: null };
      return true;
    }
    browsing.index = index;
    showSearch(entries[index]);
    return true;
  }
  function openResult({ file, match, id }, { focus = false } = {}) {
    rememberShownSearch();
    setCurrent((previous) => ({ key: searchKey, match: id, step: previous.step + 1, focus }));
    onOpenFile?.(file.path, { preview: true, lineNumber: match.lineNumber, column: match.column });
  }
  // F4 and Shift+F4: the next or previous result, around the ends.
  function stepResults(direction) {
    if (!shownMatches.length) return false;
    if (!direction) return true;
    const index = shownMatches.findIndex((entry) => entry.id === currentId);
    const next = index < 0 ? (direction > 0 ? 0 : shownMatches.length - 1) : (index + direction + shownMatches.length) % shownMatches.length;
    openResult(shownMatches[next]);
    return true;
  }
  // Up, Down, Home and End in the list move the highlight without opening the file.
  function moveInList(event) {
    if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey || !shownMatches.length) return;
    const index = shownMatches.findIndex((entry) => entry.id === tabStopId);
    const last = shownMatches.length - 1;
    const next = { ArrowDown: Math.min(last, index + 1), ArrowUp: Math.max(0, index - 1), Home: 0, End: last }[event.key];
    if (next === undefined) return;
    event.preventDefault();
    setCurrent((previous) => ({ key: searchKey, match: shownMatches[next].id, step: previous.step + 1, focus: true }));
  }
  const stepRef = useRef(stepResults);
  stepRef.current = stepResults;
  const settingsRef = useRef(settings);
  settingsRef.current = settings;
  useEffect(() => {
    // Keys a focused terminal, an open dialog or another control already used stay theirs.
    function stepOnKey(event) {
      if (event.defaultPrevented || event.target?.closest?.("[role='dialog'], [aria-modal='true']")) return;
      const direction = matchesCommand(event, settingsRef.current, "search.nextResult") ? 1
        : matchesCommand(event, settingsRef.current, "search.previousResult") ? -1 : 0;
      if (direction && stepRef.current(direction)) event.preventDefault();
    }
    window.addEventListener("keydown", stepOnKey);
    const stopListening = onSearchResultStep((direction) => stepRef.current(direction));
    return () => { window.removeEventListener("keydown", stepOnKey); stopListening(); };
  }, []);
  useEffect(() => {
    const row = currentRowRef.current;
    if (!current.step || !row) return;
    const group = row.closest?.("details");
    if (group && !group.open) group.open = true;
    row.scrollIntoView?.({ block: "nearest" });
    if (current.focus) row.focus?.();
  }, [current.step, current.focus]);
  function dismiss(file, match) {
    setDismissed((current) => {
      const next = current.key === dismissKey ? current : { key: dismissKey, files: new Set(), matches: new Set() };
      return match
        ? { ...next, matches: new Set(next.matches).add(matchKey(file, match)) }
        : { ...next, files: new Set(next.files).add(file.path) };
    });
  }
  // A replace moves the columns of later matches on its lines. Dismissed matches in the
  // changed files move with them, or are dropped when the shift isn't known (an undo).
  function keepDismissals(replacedFiles, changedPaths) {
    const changed = new Set(changedPaths);
    setDismissed((current) => {
      if (current.key !== dismissKey || !current.matches.size) return current;
      const matches = new Set();
      for (const key of current.matches) {
        const [filePath, place] = key.split("\n");
        if (!changed.has(filePath)) { matches.add(key); continue; }
        const [lineNumber, column] = place.split(":").map(Number);
        const file = replacedFiles.find((entry) => entry.path === filePath);
        if (!file) continue;
        let shift = 0;
        for (const match of file.matches) {
          if (match.lineNumber !== lineNumber || match.column >= column) continue;
          const text = replacement === "" ? "" : state.preview === replacement && typeof match.replacement === "string" ? match.replacement : null;
          if (text === null) { shift = null; break; }
          shift += text.length - match.length;
        }
        if (shift !== null) matches.add(`${filePath}\n${lineNumber}:${column + shift}`);
      }
      return { ...current, matches };
    });
  }
  async function changeFiles(action) {
    setReplacing(true);
    onBusy?.(true);
    window.dispatchEvent(new CustomEvent("gofer:git-working-tree-busy", { detail: { rootPath, busy: true } }));
    try { await action(); }
    catch (error) { setReplaceError(error.message || String(error)); }
    finally {
      onReplace?.();
      window.dispatchEvent(new CustomEvent("gofer:git-working-tree-busy", { detail: { rootPath, busy: false } }));
      setReplacing(false);
      onBusy?.(false);
      setReload((value) => value + 1);
    }
  }
  async function replaceFiles(files) {
    if (replacing || disabled || state.status !== "ready" || state.truncated) return;
    setReplaceError("");
    setNotice("");
    setUndoAvailable(false);
    if (hasUnsavedCodeChanges(rootPath)) { setReplaceError("Save your unsaved editor changes before replacing."); return; }
    const count = files.reduce((total, file) => total + file.matches.length, 0);
    const fileCount = `${files.length} ${files.length === 1 ? "file" : "files"}`;
    if (!await confirm({ confirmLabel: `Replace in ${fileCount}`, danger: true, message: `Replace ${count} ${count === 1 ? "match" : "matches"} in ${fileCount}? This changes files on disk.` })) return;
    if (hasUnsavedCodeChanges(rootPath)) { setReplaceError("Save your unsaved editor changes before replacing."); return; }
    await changeFiles(async () => {
      const replace = window.goferDesktop?.workspace?.replaceProject;
      if (!replace) throw new Error("Restart the desktop app to enable replacement.");
      // A file with matches left out lists the ones to replace.
      const targets = files.map(({ path, hash, matches }) => matches.length === results.find((file) => file.path === path)?.matches.length
        ? { path, hash }
        : { path, hash, matches: matches.map(({ lineNumber, column }) => ({ lineNumber, column })) });
      const result = await replace(rootPath, { query, matchCase, wholeWord, regex, include, exclude, excludeRegex, replacement, files: targets });
      const tooLarge = result.changed.length && !result.undoable ? " This replace is too large to undo." : "";
      setNotice(`Replaced ${result.count} ${result.count === 1 ? "match" : "matches"} in ${result.changed.length} ${result.changed.length === 1 ? "file" : "files"}.${tooLarge}`);
      setUndoAvailable(Boolean(result.undoable));
      if (result.error) setReplaceError(result.error);
      keepDismissals(files, result.changed || []);
    });
  }
  async function undoReplace() {
    if (replacing || disabled || !undoAvailable) return;
    setReplaceError("");
    if (hasUnsavedCodeChanges(rootPath)) { setReplaceError("Save your unsaved editor changes before undoing the replace."); return; }
    await changeFiles(async () => {
      setUndoAvailable(false);
      setNotice("");
      const undo = window.goferDesktop?.workspace?.undoReplace;
      if (!undo) throw new Error("Restart the desktop app to undo a replace.");
      const { restored, skipped } = await undo(rootPath);
      if (restored.length) setNotice(`Undid the replace in ${restored.length} ${restored.length === 1 ? "file" : "files"}.`);
      keepDismissals([], restored);
      const changed = skipped.filter((file) => file.changed).map((file) => file.relativePath);
      setReplaceError([
        changed.length ? `Not undone: ${changed.join(", ")} changed after the replace.` : "",
        ...skipped.filter((file) => !file.changed).map((file) => `Not undone: ${file.relativePath}: ${file.error}`),
      ].filter(Boolean).join(" "));
    });
  }
  const showPreview = preview !== undefined && state.preview !== undefined;
  return (
    <section id="sidebar-panel-search" onBlur={keepSearchOnLeave} role="tabpanel" aria-labelledby="sidebar-tab-search" hidden={!active} className={`min-h-0 min-w-0 flex-1 flex-col text-ink ${active ? "flex" : "hidden"}`}>
      <div className="ui-panel-header">
        <span className="ui-section-title">Search</span>
        <button type="button" aria-label="Refresh search" title="Refresh search" disabled={!query || !rootPath} onClick={() => setRefresh((value) => value + 1)} className="rounded p-1 text-muted hover:text-ink disabled:opacity-40"><RefreshCw size={14} /></button>
      </div>
      <fieldset disabled={replacing || disabled} className="min-w-0 space-y-2 px-2 pb-2">
        <div className="space-y-1.5">
          <div className="flex items-center gap-1 rounded border border-line bg-white focus-within:border-brand">
            <input ref={inputRef} aria-label="Search project" placeholder={regex ? "Search regular expression" : "Search text"} value={query} disabled={!rootPath} onChange={(event) => { browsingRef.current = { index: -1, draft: null }; setQuery(event.target.value); }} onKeyDown={(event) => {
              if (event.key === "Enter") { rememberShownSearch(); setRefresh((value) => value + 1); }
              const older = { ArrowUp: 1, ArrowDown: -1 }[event.key];
              if (older && !event.altKey && !event.ctrlKey && !event.metaKey && !event.shiftKey && !event.nativeEvent?.isComposing && browseHistory(older)) event.preventDefault();
            }} className="min-w-0 flex-1 bg-transparent px-2 py-1.5 text-xs outline-none" />
            {query && <button type="button" aria-label="Clear search" title="Clear search" onClick={() => { rememberShownSearch(); browsingRef.current = { index: -1, draft: null }; setQuery(""); inputRef.current?.focus(); }} className="mr-1 rounded p-1 text-muted hover:text-ink"><X size={13} /></button>}
          </div>
          <div className="flex gap-1">
            {[["Match case", "Aa", matchCase, setMatchCase], ["Match whole word", "ab", wholeWord, setWholeWord], ["Use regular expression", ".*", regex, setRegex]].map(([label, text, selected, setSelected]) => (
              <button key={label} type="button" aria-label={label} title={label} aria-pressed={selected} onClick={() => setSelected(!selected)} className={`rounded border px-1.5 py-0.5 text-xs focus-visible:outline-brand ${selected ? "border-brand bg-indigo-50 text-brand" : "border-line text-muted hover:text-ink"}`}>{text}</button>
            ))}
          </div>
          {regex && <p className="text-[11px] leading-4 text-muted">Regex: omit the / delimiters.</p>}
          <button type="button" aria-expanded={showReplace} onClick={() => setShowReplace(!showReplace)} className="flex items-center gap-1 rounded text-xs text-muted hover:text-ink focus-visible:outline-brand">
            {showReplace ? <ChevronDown size={13} /> : <ChevronRight size={13} />} Replace
          </button>
          {showReplace && <div className="space-y-2">
            <input aria-label="Replace with" placeholder="Replace with" value={replacement} onChange={(event) => setReplacement(event.target.value)} className="w-full min-w-0 rounded border border-line bg-white px-2 py-1.5 text-xs focus:border-brand focus:outline-none" />
            {regex && <p className="text-xs text-muted">Use $1, $2 or $&amp; for captured text.</p>}
            <button type="button" disabled={state.status !== "ready" || state.pending || !shownCount || state.truncated} onClick={() => void replaceFiles(shownFiles)} className="rounded border border-line px-2 py-1 text-xs hover:bg-slate-100 disabled:opacity-40 focus-visible:outline-brand">{replacing ? "Replacing…" : "Replace all"}</button>
          </div>}
        </div>
        <fieldset className="min-w-0 space-y-2 border-t border-line pt-2" aria-label="File filters">
          <label className="block space-y-1 text-xs text-muted">
            <span>Files to include</span>
            <input aria-label="Files to include" aria-describedby="search-filter-hint" placeholder="e.g. src/**, *.py" value={include} onChange={(event) => setInclude(event.target.value)} className="w-full min-w-0 rounded border border-line bg-white px-2 py-1.5 text-xs text-ink focus:border-brand focus:outline-none" />
          </label>
          <div className="space-y-1 text-xs text-muted">
            <div className="flex items-center justify-between gap-2">
              <label htmlFor="search-exclude">Files to exclude</label>
              <button type="button" aria-label="Use regular expression for exclusions" title="Use regular expression for exclusions" aria-pressed={excludeRegex} onClick={() => setExcludeRegex(!excludeRegex)} className={`rounded border px-1.5 py-0.5 text-xs focus-visible:outline-brand ${excludeRegex ? "border-brand bg-indigo-50 text-brand" : "border-line text-muted hover:text-ink"}`}>.*</button>
            </div>
            <input id="search-exclude" aria-label="Files to exclude" aria-describedby={excludeRegex ? "search-filter-hint search-exclude-hint" : "search-filter-hint"} placeholder={excludeRegex ? "e.g. \\.(log|json)$" : "e.g. *.log, dist/**, lock.json"} value={exclude} onChange={(event) => setExclude(event.target.value)} className="w-full min-w-0 rounded border border-line bg-white px-2 py-1.5 text-xs text-ink focus:border-brand focus:outline-none" />
          </div>
          <p id="search-filter-hint" className="text-[11px] leading-4 text-muted">Comma-separated globs. Empty include searches source files, excluding node_modules, .venv, venv, __pycache__, dist, build, and .next. Explicit includes can search those folders. Git ignores still apply; .git and symbolic links are never searched.</p>
          {excludeRegex && <p id="search-exclude-hint" className="text-[11px] leading-4 text-muted">Exclude regex: case-sensitive paths, | for alternatives, no / delimiters.</p>}
        </fieldset>
        {notice && <div className="flex items-start gap-2">
          <p role="status" className="min-w-0 flex-1 text-xs text-muted">{notice}</p>
          {undoAvailable && <button type="button" onClick={() => void undoReplace()} className="flex shrink-0 items-center gap-1 rounded border border-line px-1.5 py-0.5 text-xs hover:bg-slate-100 disabled:opacity-40 focus-visible:outline-brand"><Undo2 size={12} aria-hidden="true" />Undo</button>}
        </div>}
        {replaceError && <p role="alert" className="break-words text-xs text-red-600">{replaceError}</p>}
        <p role="status" className="text-xs text-muted">
          {!rootPath ? "Open a project to search its files." : state.status === "loading" ? "Searching…" : state.status === "ready" ? state.count ? `${shownCount} results in ${shownFiles.length} files${dismissedCount ? ` · ${dismissedCount} dismissed` : ""}` : "No results found." : state.status === "error" ? "Search failed." : ""}
        </p>
        {state.status === "error" && <p role="alert" className="break-words text-xs text-red-600">{state.message}</p>}
        {state.truncated && <p className="text-xs text-muted">Search limit reached. Narrow your search to see more results.</p>}
        {state.skipped > 0 && <p className="text-xs text-muted">{state.skipped} large or unreadable files skipped.</p>}
      </fieldset>
      {/* One Tab stop: the highlighted row, then its own buttons. A file's buttons come
          before its rows on the page, so they stay out of the Tab order. */}
      <div role="group" aria-label="Search results" onKeyDown={moveInList} className="min-h-0 flex-1 overflow-auto pb-2">
        {shownFiles.map((file) => {
          return (
          <details key={file.path} open className="text-xs">
            <summary tabIndex={-1} title={file.relativePath} className="group relative cursor-pointer truncate py-1 pl-2 pr-8 font-medium hover:bg-slate-100">
              {file.relativePath} <span className="text-muted">{file.matches.length}</span>
              <button type="button" tabIndex={-1} aria-label={`Dismiss file ${file.relativePath}`} title="Dismiss file" onClick={(event) => { event.preventDefault(); dismiss(file); }} className={`${rowAction} absolute right-1 top-1/2 -translate-y-1/2`}><X size={14} aria-hidden="true" /></button>
            </summary>
            {showReplace && <button type="button" tabIndex={-1} disabled={replacing || disabled || state.pending || state.truncated} aria-label={`Replace matches in ${file.relativePath}`} onClick={() => void replaceFiles([file])} className="mx-2 rounded px-1 py-1 text-xs text-brand hover:bg-indigo-50 disabled:opacity-40 focus-visible:outline-brand">Replace in file</button>}
            {file.matches.map((match) => {
              const id = matchKey(file, match);
              const isCurrent = id === currentId;
              const rowTab = id === tabStopId ? 0 : -1;
              return (
              <div key={`${match.lineNumber}:${match.column}`} className={`group relative ${isCurrent ? "bg-surface-muted shadow-[inset_2px_0_0_rgb(var(--color-brand))]" : "hover:bg-slate-100"}`}>
                <button ref={rowTab === 0 ? currentRowRef : undefined} type="button" tabIndex={rowTab} aria-current={isCurrent ? "true" : undefined} title={`${file.relativePath}:${match.lineNumber}:${match.column}`} onClick={() => openResult({ file, match, id }, { focus: true })} className="flex w-full gap-2 px-3 py-1 text-left focus-visible:outline focus-visible:outline-brand">
                  <span className="shrink-0 text-muted">{match.lineNumber}</span>
                  <span className="truncate whitespace-pre font-mono">{match.text.slice(0, match.offset)}{showPreview && typeof match.replacement === "string"
                    ? <><del className="rounded-sm bg-red-100 text-red-800 dark:bg-red-950 dark:text-red-200">{match.text.slice(match.offset, match.offset + match.length)}</del><ins className="rounded-sm bg-emerald-100 text-emerald-800 no-underline dark:bg-emerald-950 dark:text-emerald-200">{match.replacement}</ins></>
                    : <mark className="rounded-sm bg-indigo-100 text-ink">{match.text.slice(match.offset, match.offset + match.length)}</mark>}{match.text.slice(match.offset + match.length)}</span>
                </button>
                <span className="absolute right-1 top-1/2 flex -translate-y-1/2">
                  {showReplace && <button type="button" tabIndex={rowTab} disabled={replacing || disabled || state.pending || state.truncated} aria-label={`Replace this match in ${file.relativePath} at line ${match.lineNumber}, column ${match.column}`} title="Replace this match" onClick={() => void replaceFiles([{ ...file, matches: [match] }])} className={rowAction}><Replace size={14} aria-hidden="true" /></button>}
                  <button type="button" tabIndex={rowTab} aria-label={`Dismiss match in ${file.relativePath} at line ${match.lineNumber}, column ${match.column}`} title="Dismiss" onClick={() => dismiss(file, match)} className={rowAction}><X size={14} aria-hidden="true" /></button>
                </span>
              </div>
              );
            })}
          </details>
          );
        })}
      </div>
      {confirmDialog}
    </section>
  );
}
