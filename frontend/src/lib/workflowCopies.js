import { readLastKnown, writeLastKnown } from "./lastKnown.js";
import { pathKey } from "./workspacePaths.js";

// Last-known copies of the workflow list and of each workflow's graph, so the
// sidebar and a graph tab draw what they showed last time at once, after a restart
// too, and the backend's answer replaces them. Workflow summaries and graphs hold
// names, paths and node settings, never secrets.

const LIST_PREFIX = "workflows.list:";
const DOCUMENT_PREFIX = "workflows.document:";
const STORED = { stored: true };

function listKey(projectRoot) {
  return LIST_PREFIX + (pathKey(projectRoot || "") || "");
}

export function readWorkflowListCopy(projectRoot) {
  const copy = readLastKnown(listKey(projectRoot), STORED);
  return Array.isArray(copy) && copy.every(item => item && typeof item.id === "string") ? copy : undefined;
}

export function saveWorkflowListCopy(projectRoot, workflows) {
  if (!Array.isArray(workflows)) return;
  writeLastKnown(listKey(projectRoot), workflows, STORED);
}

// What the workflow list's load state becomes when a load starts. A silent load
// changes nothing. A load with a list already on screen keeps it and only marks
// that the app is checking for new workflows; only an empty screen with no copy
// waits behind "Loading workflows".
export function workflowLoadStarting(state, { silent = false, listShown = false } = {}) {
  if (silent) return state;
  if (listShown) return { ...state, loading: false, checking: true };
  return { loading: true, checking: false, error: "" };
}

// The part of a workflow document the graph needs to draw read-only. The node
// contracts, syntax tree and preflight are left out: they make the copy hundreds
// of kilobytes and only editing uses them.
function graphCopy(document) {
  return {
    workflowId: document.workflowId,
    sourcePath: document.sourcePath,
    projectRoot: document.projectRoot,
    sourceRevision: document.sourceRevision,
    savedRevision: document.savedRevision,
    metadata: document.metadata,
    metadataRevision: document.metadataRevision,
    workflow: document.workflow,
    graph: document.graph,
    diagnostics: document.diagnostics,
    compilation: document.compilation,
  };
}

export function readWorkflowDocumentCopy(workflowId) {
  if (!workflowId) return undefined;
  const copy = readLastKnown(DOCUMENT_PREFIX + workflowId, STORED);
  return copy?.workflowId === workflowId && copy.graph ? copy : undefined;
}

// Keeps the saved document's graph as the workflow's copy. A document with unsaved
// edits isn't kept: the copy shows the saved file. Writing is skipped when the copy
// already has this source and layout revision.
export function saveWorkflowDocumentCopy(document) {
  if (!document?.workflowId || !document.graph || document.dirty) return;
  const current = readWorkflowDocumentCopy(document.workflowId);
  if (current && current.sourceRevision === document.sourceRevision
    && current.metadataRevision === document.metadataRevision
    && current.compilation?.state === document.compilation?.state) return;
  writeLastKnown(DOCUMENT_PREFIX + document.workflowId, graphCopy(document), STORED);
}
