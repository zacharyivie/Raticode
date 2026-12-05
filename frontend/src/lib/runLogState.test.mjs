import assert from "node:assert/strict";
import test from "node:test";
import { emptyRunLog, runLogFromRun } from "./runLogState.js";

test("empty run log has every key the run log panel reads, all cleared", () => {
  assert.deepEqual(emptyRunLog(), {
    loading: false,
    error: "",
    text: "",
    path: null,
    nodeOutputs: null,
    nodeOutputsTruncated: false,
    nodeOutputsMaxBytes: null,
    usageSummary: null,
    runEvents: [],
    runNodes: {},
    runs: [],
    selectedRunId: null,
    worktree: null,
  });
});

test("each empty run log is a new object so one panel's edits never leak into the next", () => {
  const first = emptyRunLog();
  const second = emptyRunLog();
  assert.notEqual(first, second);
  first.runEvents.push({ type: "started" });
  first.runNodes.a = { status: "done" };
  first.runs.push({ id: "run-1" });
  assert.deepEqual(second.runEvents, []);
  assert.deepEqual(second.runNodes, {});
  assert.deepEqual(second.runs, []);
});

test("run log from a finished run copies its log, outputs, usage and worktree and keeps the run list", () => {
  const runs = [{ id: "run-1" }, { id: "run-2" }];
  const run = {
    logText: "step a ok\n",
    logPath: "/data/logs/run-2.log",
    nodeOutputs: { a: "hello" },
    nodeOutputsTruncated: 1,
    nodeOutputsMaxBytes: 4096,
    usageSummary: { calls: 2 },
    usage: { calls: 99 },
    runEvents: [{ type: "finished" }],
    runNodes: { a: { status: "done" } },
    worktree: { path: "/repo/.worktrees/x" },
    workflowId: "wf-1",
    graphSnapshot: { nodes: [] },
    success: true,
  };
  const state = runLogFromRun(run, runs);
  assert.deepEqual(state, {
    loading: false,
    error: "",
    text: "step a ok\n",
    path: "/data/logs/run-2.log",
    nodeOutputs: { a: "hello" },
    nodeOutputsTruncated: true,
    nodeOutputsMaxBytes: 4096,
    usageSummary: { calls: 2 },
    runEvents: [{ type: "finished" }],
    runNodes: { a: { status: "done" } },
    runs,
    selectedRunId: null,
    worktree: { path: "/repo/.worktrees/x" },
  });
  assert.equal(state.runs, runs, "the run list is passed through, not copied");
});

test("run log from a run leaves out workflowId and graphSnapshot, which the log loaders set", () => {
  const state = runLogFromRun({ workflowId: "wf-1", graphSnapshot: { nodes: [] } }, []);
  assert.equal(Object.hasOwn(state, "workflowId"), false);
  assert.equal(Object.hasOwn(state, "graphSnapshot"), false);
  assert.equal(Object.hasOwn(state, "revision"), false);
});

test("run log from a run falls back to usage when there is no usage summary", () => {
  assert.deepEqual(runLogFromRun({ usage: { calls: 3 } }, []).usageSummary, { calls: 3 });
});

test("run log from a missing or bare run is the empty run log with the given run list", () => {
  const runs = [{ id: "run-1" }];
  assert.deepEqual(runLogFromRun(undefined, runs), { ...emptyRunLog(), runs });
  assert.deepEqual(runLogFromRun(null, []), emptyRunLog());
  assert.deepEqual(runLogFromRun({}, []), emptyRunLog());
});
