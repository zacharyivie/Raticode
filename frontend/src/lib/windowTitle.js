// The window's title names what's in front and its project, such as
// "● App.jsx — Raticode — Raticode" or "Rem — Raticode". The taskbar, window
// lists and screen sharing show it, so it never holds thread titles, message
// text, web page titles or full paths: only a file's name, a workflow's name
// or a plugin's name, and the project folder's name.
import { parseCommitDiffPath } from "./commitDiff.js";
import { fileName } from "./fileInputs.js";
import { BROWSER_CONTENT, EDITOR_CONTENT, WORKFLOW_RUNS_CONTENT, sidebarPlugin } from "./plugins.js";
import { isTerminalTabPath } from "./workspaceLayout.js";

const APP_NAME = "Raticode";
const SEPARATOR = " — ";
const UNSAVED_MARK = "● ";

function editorThing({ studioView, codePath, codeDirty, browserTab, workflowName }) {
  if (studioView === "graph") return String(workflowName || "").replace(/\s+/g, " ").trim();
  if (!codePath) return "";
  if (browserTab) return sidebarPlugin(BROWSER_CONTENT).label;
  if (isTerminalTabPath(codePath)) return "Terminal";
  const commitDiff = parseCommitDiffPath(codePath);
  if (commitDiff) return `Diff ${commitDiff.hash.slice(0, 8)}`;
  const name = fileName(codePath);
  return name && codeDirty ? `${UNSAVED_MARK}${name}` : name;
}

// mainContent is App's main area ("editor" or a plugin's id). In the editor,
// studioView "graph" names the workflow and "code" names the tab in front:
// codePath, with browserTab true when that tab is a web page.
export function windowTitle({ mainContent = EDITOR_CONTENT, studioView = "code", codePath = "", codeDirty = false, browserTab = false, workflowName = "", projectRoot = "" } = {}) {
  const thing = mainContent === EDITOR_CONTENT
    ? editorThing({ studioView, codePath, codeDirty, browserTab, workflowName })
    : mainContent === WORKFLOW_RUNS_CONTENT ? "Workflow runs" : sidebarPlugin(mainContent)?.label || "";
  const project = fileName(projectRoot);
  return [thing, project, APP_NAME].filter(Boolean).join(SEPARATOR);
}
