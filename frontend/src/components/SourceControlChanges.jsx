import { memo, useEffect, useMemo, useRef, useState } from "react";
import { Minus, Plus, Trash2 } from "lucide-react";
import { joinWorkspacePath, samePath, workspaceBasename } from "../lib/workspacePaths.js";
import { withSetValue, withoutSetValue } from "../lib/sets.js";

// Rows are drawn in blocks, and only the blocks near the visible part of the list. The
// others keep their space, so the scrollbar and every row's place stay the same.
const BLOCK = 50;
const FIRST_BLOCKS = new Set([0, 1]);
// .min-h-12: every row is one height, since its two lines of text never wrap.
const ROW_REM = 3;

// The letter sourceControlStatus gives a change, in words. A rename or copy also
// comes back as A, with the path it came from.
const CHANGE_WORDS = { M: "Modified", A: "Added", D: "Deleted", U: "Untracked", "!": "Conflict" };

function changeDescription(entry) {
  const word = CHANGE_WORDS[entry.status] || entry.status;
  if (entry.status === "!") return `${word}: unresolved index conflict. Stage the working file to resolve.`;
  if (!entry.originalPath) return word;
  const moved = entry.indexStatus === "C" || entry.worktreeStatus === "C" ? "copied" : "renamed";
  if (entry.status === "A") return `${moved === "copied" ? "Copied" : "Renamed"} from ${entry.originalPath}`;
  return `${word}, ${moved} from ${entry.originalPath}`;
}

// The files in one group of Source control's Changes, Staged or Unstaged.
export default function SourceControlChanges({ entries, group, rootPath, activeFilePath, stagingBusy, gitBusy, onOpenFile, onChange }) {
  const listRef = useRef(null);
  const latest = useRef({});
  latest.current = { rootPath, onOpenFile, onChange };
  // The same functions on every render, so a row is drawn again only when it changes.
  const { open, change } = useMemo(() => ({
    open: (path, gitGroup) => latest.current.onOpenFile?.(joinWorkspacePath(latest.current.rootPath, path), { diff: true, gitGroup }),
    change: (action, path) => void latest.current.onChange(action, path),
  }), []);
  const blocks = useMemo(() => Array.from({ length: Math.ceil(entries.length / BLOCK) }, (_, index) => entries.slice(index * BLOCK, (index + 1) * BLOCK)), [entries]);
  const windowed = blocks.length > FIRST_BLOCKS.size && typeof IntersectionObserver !== "undefined";
  const [shown, setShown] = useState(FIRST_BLOCKS);
  useEffect(() => {
    if (!windowed) return undefined;
    const observer = new IntersectionObserver(records => {
      for (const { target, isIntersecting, boundingClientRect } of records) {
        // Another sidebar view is showing, or the group is folded: keep what is drawn.
        if (!isIntersecting && !boundingClientRect.height) continue;
        // A focused button scrolled out of view keeps the keyboard's place.
        if (!isIntersecting && target.contains(document.activeElement)) continue;
        const index = Number(target.getAttribute("data-block"));
        setShown(current => current.has(index) === isIntersecting ? current
          : isIntersecting ? withSetValue(current, index) : withoutSetValue(current, index));
      }
    }, { root: document.getElementById("scm-content"), rootMargin: "1000px 0px" });
    for (const block of listRef.current.childNodes) observer.observe(block);
    return () => observer.disconnect();
  }, [windowed, blocks.length]);
  return <div ref={listRef}>{blocks.map((block, index) => {
    const drawn = !windowed || shown.has(index);
    return <div key={index} data-block={index} style={drawn ? undefined : { height: `${block.length * ROW_REM}rem` }}>
      {drawn ? block.map(entry => <ChangeRow key={entry.path} path={entry.path} status={entry.status} description={changeDescription(entry)} group={group}
        selected={samePath(activeFilePath, joinWorkspacePath(rootPath, entry.path))} stagingBusy={stagingBusy} gitBusy={gitBusy} onOpen={open} onChange={change} />) : null}
    </div>;
  })}</div>;
}

const ChangeRow = memo(function ChangeRow({ path, status, description, group, selected, stagingBusy, gitBusy, onOpen, onChange }) {
  const staged = group === "staged";
  return <div className={`scm-file flex min-h-12 items-center gap-1 rounded px-2 ${selected ? "bg-indigo-50" : "hover:bg-slate-50"}`}>
    <span aria-hidden="true" title={description} className="w-3 shrink-0 text-[10px] text-muted">{status}</span>
    <button className="min-w-0 flex-1 truncate text-left text-[11px] text-ink" title={path} type="button" onClick={() => onOpen(path, status === "!" ? "unstaged" : group)}><span className="block truncate text-xs font-medium">{workspaceBasename(path)}</span><span className="block truncate text-[11px] text-muted">{path.includes("/") ? path.slice(0, path.lastIndexOf("/")) : ""}</span><span className="sr-only">, {description}</span></button>
    <button aria-label={`${staged ? "Unstage" : "Stage"} ${path}`} title={staged ? "Unstage change" : "Stage change"} className="grid h-7 w-7 shrink-0 place-items-center rounded text-muted hover:bg-slate-100 focus-visible:outline disabled:opacity-40" disabled={stagingBusy || (staged && status === "!")} type="button" onClick={() => onChange(staged ? "unstage" : "stage", path)}>{staged ? <Minus size={12} /> : <Plus size={12} />}</button>
    <button aria-label={`Discard ${group} changes to ${path}`} title="Discard changes" className="grid h-7 w-7 shrink-0 place-items-center rounded text-muted hover:bg-slate-100 hover:text-red-700 focus-visible:outline disabled:opacity-40" disabled={gitBusy || status === "!"} type="button" onClick={() => onChange(staged ? "revert-staged" : "revert", path)}><Trash2 size={12} /></button>
  </div>;
});
