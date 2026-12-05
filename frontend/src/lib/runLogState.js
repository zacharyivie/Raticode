// The run log panel's state: the log text, node outputs, usage and run list
// for the workflow that is open.

export function emptyRunLog() {
  return {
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
  };
}

// State for a run that finished while the user waited on it. The run list is
// kept as given, and workflowId and graphSnapshot are left unset: the log
// loaders fill those in when they next read the run.
export function runLogFromRun(run, runs) {
  return {
    ...emptyRunLog(),
    text: run?.logText ?? "",
    path: run?.logPath ?? null,
    nodeOutputs: run?.nodeOutputs ?? null,
    nodeOutputsTruncated: Boolean(run?.nodeOutputsTruncated),
    nodeOutputsMaxBytes: run?.nodeOutputsMaxBytes ?? null,
    usageSummary: run?.usageSummary ?? run?.usage ?? null,
    runEvents: run?.runEvents ?? [],
    runNodes: run?.runNodes ?? {},
    runs,
    worktree: run?.worktree ?? null,
  };
}
