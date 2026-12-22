import assert from "node:assert/strict";
import { test } from "node:test";

import { forgetLastKnown } from "./lastKnown.js";
import { readWorkflowDocumentCopy, readWorkflowListCopy, saveWorkflowDocumentCopy, saveWorkflowListCopy, workflowLoadStarting } from "./workflowCopies.js";

function memoryStorage() {
  const items = new Map();
  return {
    get length() { return items.size; },
    key: index => [...items.keys()][index] ?? null,
    getItem: name => (items.has(name) ? items.get(name) : null),
    setItem: (name, value) => items.set(name, String(value)),
    removeItem: name => items.delete(name),
    items,
  };
}

// Each test sets up its own window: in the shared test process another file's
// beforeEach can replace globalThis.window after a beforeEach of this one.
function freshWindow() {
  forgetLastKnown("", { storage: null });
  globalThis.window = { localStorage: memoryStorage() };
}

test("a load with a list on screen keeps it and only marks the check", () => {
  freshWindow();
  const shown = { loading: false, checking: false, error: "old" };
  assert.equal(workflowLoadStarting(shown, { silent: true, listShown: true }), shown);
  assert.equal(workflowLoadStarting(shown, { silent: true, listShown: false }), shown);
  assert.deepEqual(workflowLoadStarting(shown, { listShown: true }), { loading: false, checking: true, error: "old" });
  // Only an empty screen with nothing saved waits behind "Loading workflows".
  assert.deepEqual(workflowLoadStarting(shown, { listShown: false }), { loading: true, checking: false, error: "" });
});

test("each project's workflow list is kept across a restart", () => {
  freshWindow();
  const storage = globalThis.window.localStorage;
  saveWorkflowListCopy("/work/app/", [{ id: "build", name: "Build" }]);
  saveWorkflowListCopy("/work/site", [{ id: "deploy", name: "Deploy" }]);
  // A restart starts with empty memory; the stored copies come back.
  const saved = new Map(storage.items);
  forgetLastKnown("", { storage: null });
  for (const [name, value] of saved) storage.setItem(name, value);
  assert.deepEqual(readWorkflowListCopy("/work/app"), [{ id: "build", name: "Build" }]);
  assert.deepEqual(readWorkflowListCopy("/work/site"), [{ id: "deploy", name: "Deploy" }]);
  assert.equal(readWorkflowListCopy("/work/other"), undefined);
});

test("a stored list that isn't a list of workflows reads as nothing", () => {
  freshWindow();
  globalThis.window.localStorage.setItem("raticode.lastKnown.v1.workflows.list:/work/bad", JSON.stringify({ value: [{ name: "no id" }] }));
  assert.equal(readWorkflowListCopy("/work/bad"), undefined);
  globalThis.window.localStorage.setItem("raticode.lastKnown.v1.workflows.list:/work/bad2", JSON.stringify({ value: { id: "x" } }));
  assert.equal(readWorkflowListCopy("/work/bad2"), undefined);
});

function savedDocument(patch = {}) {
  return {
    workflowId: "build",
    sourcePath: "/work/app/.raticode/build/workflow.rattish",
    projectRoot: "/work/app",
    source: "Rattish: 1\n",
    sourceRevision: "rev-1",
    savedRevision: "rev-1",
    dirty: false,
    metadata: { canvas: { nodes: { step: { x: 10, y: 20 } } } },
    metadataRevision: "meta-1",
    workflow: { name: "Build" },
    ast: { big: "tree" },
    graph: { nodes: [{ id: "step", type: "bash-command" }], edges: [] },
    nodeContracts: [{ nodeType: "bash-command", configurationSchema: {} }],
    diagnostics: [],
    compilation: { state: "valid" },
    preflight: { ready: true },
    ...patch,
  };
}

test("a workflow's saved graph is kept without the parts only editing uses", () => {
  freshWindow();
  saveWorkflowDocumentCopy(savedDocument());
  const copy = readWorkflowDocumentCopy("build");
  assert.equal(copy.sourceRevision, "rev-1");
  assert.deepEqual(copy.graph, savedDocument().graph);
  assert.deepEqual(copy.metadata, savedDocument().metadata);
  for (const left of ["source", "ast", "nodeContracts", "preflight", "dirty"]) assert.equal(left in copy, false, left);
  const stored = globalThis.window.localStorage.getItem("raticode.lastKnown.v1.workflows.document:build");
  assert.ok(stored && !stored.includes("nodeContracts"));
  assert.equal(readWorkflowDocumentCopy("other"), undefined);
});

test("unsaved edits aren't kept, and a new revision replaces the copy", () => {
  freshWindow();
  saveWorkflowDocumentCopy(savedDocument());
  saveWorkflowDocumentCopy(savedDocument({ dirty: true, sourceRevision: "rev-2", graph: { nodes: [], edges: [] } }));
  assert.equal(readWorkflowDocumentCopy("build").sourceRevision, "rev-1");
  saveWorkflowDocumentCopy(savedDocument({ sourceRevision: "rev-2", savedRevision: "rev-2" }));
  assert.equal(readWorkflowDocumentCopy("build").sourceRevision, "rev-2");
  saveWorkflowDocumentCopy(savedDocument({ sourceRevision: "rev-2", savedRevision: "rev-2", metadataRevision: "meta-2" }));
  assert.equal(readWorkflowDocumentCopy("build").metadataRevision, "meta-2");
});

test("the same revision isn't written again", () => {
  freshWindow();
  saveWorkflowDocumentCopy(savedDocument());
  let writes = 0;
  const storage = globalThis.window.localStorage;
  const setItem = storage.setItem;
  storage.setItem = (name, value) => { writes += 1; setItem(name, value); };
  saveWorkflowDocumentCopy(savedDocument({ ast: { other: "tree" } }));
  assert.equal(writes, 0);
});
