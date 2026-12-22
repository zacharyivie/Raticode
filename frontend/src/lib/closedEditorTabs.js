// The code editor's recently closed file and workflow tabs, for Reopen closed tab
// (Mod+Shift+T). Kept in memory only, newest last.
import { matchesCommand } from "./settings.js";
import { samePath } from "./workspacePaths.js";
import { andList } from "./listText.js";

const CLOSED_TAB_LIMIT = 25;

// One record per closed tab, in the order they go on the history: right to left, so
// reopening them one by one puts each back at its old place, left to right.
// kind(path) says "file", "workflow" or "" for tabs that don't come back (terminal,
// commit, web tabs).
export function closedTabRecords(openPaths, targets, kind, details = () => ({})) {
  return targets
    .map((path) => ({ path, index: openPaths.indexOf(path), kind: kind(path) }))
    .filter((record) => record.index >= 0 && record.kind)
    .sort((left, right) => right.index - left.index)
    .map((record) => ({ ...record, ...details(record.path) }));
}

export function pushClosedTabs(history, records, limit = CLOSED_TAB_LIMIT) {
  return [...history, ...records].slice(-limit);
}

// Puts a reopened tab back where it was, or at the end when fewer tabs are open now.
export function insertReopenedPath(openPaths, path, index) {
  if (openPaths.includes(path)) return openPaths;
  const at = Math.max(0, Math.min(Number.isInteger(index) ? index : openPaths.length, openPaths.length));
  return [...openPaths.slice(0, at), path, ...openPaths.slice(at)];
}

export function skippedTabsNotice(names) {
  if (!names.length) return "";
  const list = andList(names);
  return names.length === 1
    ? `${list} no longer exists, so it wasn't reopened.`
    : `${list} no longer exist, so they weren't reopened.`;
}

// App's side of Reopen closed tab: a closed file or workflow tab goes back where it
// was, in front. A workflow that is gone can't come back (false).
export function reopenCodeTab({ path, index, workflowTab }, app) {
  const target = workflowTab ? app.workflows.find((item) => item.id === workflowTab.workflowId)
    : app.workflows.find((item) => samePath(item.sourcePath, path));
  if (workflowTab && !target) return false;
  app.showEditor();
  if (workflowTab) app.setWorkflowTabs((current) => ({ ...current, [path]: workflowTab }));
  app.setCodeOpenPaths((current) => insertReopenedPath(current, path, index));
  app.setActiveCodePath(path);
  if (target) app.setActiveWorkflowId(target.id);
  app.setCodeEditorOpened(true);
  app.setStudioView(workflowTab ? "graph" : "code");
  return true;
}

// With the code editor showing, its own Reopen closed tab takes the key, and the
// Browser plugin's command gives way. Elsewhere the browser's command keeps it.
export function editorTakesReopenKey(event, settings, editorShowing, platform) {
  return Boolean(editorShowing) && matchesCommand(event, settings, "editor.reopenClosedTab", platform);
}

// A reopened file's cursor and scroll position, waiting for its editor to open.
const reopenedViewStates = new Map();

export function rememberReopenedViewState(path, viewState) {
  if (viewState) reopenedViewStates.set(path, viewState);
  else reopenedViewStates.delete(path);
}

export function takeReopenedViewState(path) {
  const viewState = reopenedViewStates.get(path) ?? null;
  reopenedViewStates.delete(path);
  return viewState;
}
