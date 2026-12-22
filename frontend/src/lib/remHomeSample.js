// Explicit Rem home fixtures for tests, the visual harness and development previews.
// Times are relative to load so cards read naturally whenever they are shown.

const ago = minutes => new Date(Date.now() - minutes * 60000).toISOString();
function nextWeekday(target, hour, minute) {
  const date = new Date();
  date.setHours(hour, minute, 0, 0);
  const shift = (target - date.getDay() + 7) % 7 || 7;
  date.setDate(date.getDate() + shift);
  return date.toISOString();
}
function tomorrowAt(hour, minute) {
  const date = new Date();
  date.setDate(date.getDate() + 1);
  date.setHours(hour, minute, 0, 0);
  return date.toISOString();
}

const PROJECT = "/home/rem/Projects/Raticode/rembot";
const MOBILE = "/home/rem/Projects/Raticode Mobile/raticode-mobile";

function tasks() {
  return [
    {
      id: "task-sync-research", revision: 1, state: "enabled", type: "research", title: "Local-first sync engines",
      prompt: "Research local-first sync engines that could back Raticode Mobile. Compare conflict handling, offline support, licensing and maturity. Save a cited report.",
      project_dir: MOBILE, schedule: { kind: "once" },
      acceptance_criteria: [
        { id: "c-1", description: "Compares at least four engines on the same criteria", authored_by: "rem_recommended" },
        { id: "c-2", description: "Every claim links to a source", authored_by: "rem_recommended" },
        { id: "c-3", description: "Report is saved to Second Brain and opens", authored_by: "rem_recommended" },
      ],
      active_run: { id: "run-sync-1", state: "verifying", started_at: ago(14), thread_id: "thread-sync-worker", verification_thread_id: "thread-sync-review", criteria: [{ id: "c-1", result: "pass" }, { id: "c-2", result: "unknown" }, { id: "c-3", result: "pass" }] },
    },
    {
      id: "task-flaky-test", revision: 2, state: "enabled", type: "maintain", title: "Fix the flaky scheduler test",
      prompt: "test_scheduler_resumes_after_sleep fails about one run in ten. Find the cause and fix it without weakening the test.",
      project_dir: PROJECT, schedule: { kind: "once" },
      acceptance_criteria: [
        { id: "c-4", description: "The test passes 20 runs in a row", authored_by: "user" },
        { id: "c-5", description: "Ruff, mypy and the scheduler tests pass", authored_by: "project_rules" },
      ],
      active_run: { id: "run-flaky-1", state: "repairing", phase_label: "Second pass after review", started_at: ago(6), thread_id: "thread-flaky-worker", verification_thread_id: "thread-flaky-review", criteria: [
        { id: "c-4", description: "The test passes 20 runs in a row", result: "fail", evidence: "Run 14 of 20 timed out waiting for the resume event." },
        { id: "c-5", description: "Ruff, mypy and the scheduler tests pass", result: "pass", evidence: "ruff, mypy and 42 scheduler tests passed." },
      ] },
    },
    {
      id: "task-csv-export", revision: 1, state: "enabled", type: "develop", title: "CSV export for Runs",
      prompt: "Add a CSV export button to the Runs list that exports the visible rows.",
      project_dir: PROJECT, schedule: { kind: "once" },
      acceptance_criteria: [
        { id: "c-6", description: "Exported rows match the filtered list", authored_by: "rem_recommended" },
        { id: "c-6b", description: "The export test covers an empty list", authored_by: "user" },
        { id: "c-6c", description: "The button is keyboard reachable", authored_by: "rem_recommended" },
      ],
      last_run: { id: "run-csv-1", state: "blocked", summary_short: "Needs a test database", finished_at: ago(95), thread_id: "thread-csv-worker", criteria: [
        { id: "c-6", description: "Exported rows match the filtered list", result: "fail", evidence: "The export ignores the status filter: with Failed selected, the file still held all 48 rows. " + "Checked runs_export.py and the Runs list filter state; the query builder drops the status clause when the date range is empty. ".repeat(3) },
        { id: "c-6b", description: "The export test covers an empty list", result: "unknown", evidence: "Not accepted: no project check receipts. The test file exists, but no test run was recorded." },
        { id: "c-6c", description: "The button is keyboard reachable", result: "pass", evidence: "Tab reaches Export CSV after the filter bar." },
      ] },
    },
    {
      id: "task-weekly-health", revision: 4, state: "enabled", type: "maintain", title: "Weekly workflow health",
      prompt: "Look at last week's failed workflow runs. Fix project-local defects and explain anything you can't fix.",
      project_dir: PROJECT, schedule: { kind: "weekly", weekdays: ["monday"], local_time: "09:00" }, next_occurrence_at: nextWeekday(1, 9, 0),
      acceptance_criteria: [{ id: "c-7", description: "Each failed run is fixed or explained", authored_by: "rem_recommended" }],
      last_run: { id: "run-health-3", state: "succeeded", finished_at: ago(60 * 24 * 3) },
    },
    {
      id: "task-deps", revision: 1, state: "enabled", type: "maintain", title: "Dependency check",
      prompt: "Check for security advisories in Python and npm dependencies. Open a fix thread for anything critical.",
      project_dir: PROJECT, schedule: { kind: "daily", local_time: "08:30" }, next_occurrence_at: tomorrowAt(8, 30),
      acceptance_criteria: [{ id: "c-8", description: "Advisories are listed with severity", authored_by: "rem_recommended" }],
      last_run: { id: "run-deps-9", state: "succeeded", finished_at: ago(150) },
    },
    {
      id: "task-digest", revision: 1, state: "paused", type: "reminder", title: "Morning digest",
      prompt: "Each weekday morning, tell me what finished overnight and what's due.",
      project_dir: "", schedule: { kind: "weekly", weekdays: ["monday", "tuesday", "wednesday", "thursday", "friday"], local_time: "08:00" },
      acceptance_criteria: [],
    },
    {
      id: "task-vector-db", revision: 1, state: "enabled", type: "research", title: "Vector search for Second Brain",
      prompt: "Compare a few vector search options for Second Brain.",
      project_dir: "", schedule: { kind: "once" },
      acceptance_criteria: [{ id: "c-9", description: "Recommends one option with reasons", authored_by: "rem_recommended" }],
      last_run: { id: "run-vector-1", state: "succeeded", finished_at: ago(60 * 22), thread_id: "thread-vector-worker", criteria: [{ id: "c-9", result: "pass" }, { id: "c-x", result: "pass" }, { id: "c-y", result: "pass" }] },
    },
  ];
}

function messages() {
  return [
    { id: "m-1", role: "user", created_at: ago(60 * 24 + 40), body: "Compare a few vector search options for Second Brain?" },
    { id: "m-2", role: "rem", created_at: ago(60 * 24 + 40), body: "On it. I'll save a cited comparison to Second Brain.", work: { task_id: "task-vector-db", run_id: "run-vector-1", thread_id: "thread-vector-worker" } },
    {
      id: "m-3", role: "rem", kind: "task_update", created_at: ago(60 * 22),
      body: "Done. Short version: SQLite full-text search plus a small vector index is plenty for now.\n\n[vector-search-options](</home/rem/Projects/second-brain/Reports/vector-search-options.html>)",
      work: { task_id: "task-vector-db", run_id: "run-vector-1", thread_id: "thread-vector-worker" },
      details: "| Option | Setup | Recall@10 |\n|---|---|---|\n| SQLite FTS5 + sqlite-vec | none | 0.91 |\n| LanceDB | small | 0.93 |\n| Qdrant | server | 0.94 |\n\n```rem-chart\n{\"type\":\"bar\",\"title\":\"Recall@10\",\"labels\":[\"SQLite\",\"LanceDB\",\"Qdrant\"],\"series\":[{\"name\":\"Recall\",\"values\":[0.91,0.93,0.94]}]}\n```\n\n```python\n# Index a note\ndb.execute(\"INSERT INTO notes VALUES (?, ?)\", (path, text))\n```",
      suggestions: ["Set up the SQLite option", "What would make Qdrant worth it?"],
      meta: { provider: "claude_code", model: "claude-sonnet-5-5", seconds: 6.4 },
      result: {
        title: "Compare vector search options", type: "research", state: "succeeded", thread_id: "thread-vector-worker",
        checks: { passed: 3, failed: 0, total: 3 },
        artifacts: [{ name: "vector-search-options.html", title: "Vector search for Second Brain", path: "/home/rem/Projects/second-brain/Reports/vector-search-options.html", link: "[vector-search-options](</home/rem/Projects/second-brain/Reports/vector-search-options.html>)", kind: "html", size: 41230 }],
        sources: [
          { url: "https://www.sqlite.org/fts5.html", title: "SQLite FTS5 Extension", kind: "cited" },
          { url: "https://lancedb.github.io/lancedb/", title: "LanceDB", kind: "read" },
          { url: "https://qdrant.tech/documentation/", title: "Qdrant Documentation", kind: "found" },
        ],
      },
    },
    { id: "m-4", role: "rem", created_at: ago(95), body: "Morning! Dependencies look clean. The CSV export is stuck: it needs a test database. Want me to set one up?", work: { task_id: "task-csv-export", run_id: "run-csv-1", thread_id: "thread-csv-worker", decision: decisionCard(sampleDecisions().items[0]) } },
    { id: "m-5", role: "user", created_at: ago(15), body: "Not yet. Can you research local-first sync engines for the mobile app?" },
    { id: "m-6", role: "rem", created_at: ago(14), body: "Started a research thread. I'll check its sources before calling it done.", work: { task_id: "task-sync-research", run_id: "run-sync-1", thread_id: "thread-sync-worker" } },
    { id: "m-7", role: "user", created_at: ago(8), body: "Also the scheduler test keeps flaking, fix it?" },
    { id: "m-8", role: "rem", created_at: ago(7), body: "Yep. Done when it passes 20 runs in a row.", work: { task_id: "task-flaky-test", run_id: "run-flaky-1", thread_id: "thread-flaky-worker" } },
    { id: "m-9", role: "user", created_at: ago(1), read_at: ago(1), body: "What's running?" },
    { id: "m-10", role: "rem", created_at: ago(1), body: "Two things. The sync research is being checked, and the test fix is on its second pass.", suggestions: ["How long will the sync research take?", "Show me the flaky test"], meta: { provider: "claude_code", model: "claude-sonnet-5-5", seconds: 3.1 } },
  ];
}

// Tasks that start after other tasks: one waiting for a running audit, one held because
// the task it waits for was blocked, with the chat's hold notice and a queued request.
function waitingTasks() {
  const blocked = tasks().find(task => task.id === "task-csv-export");
  return [
    {
      id: "task-cli-audit", revision: 1, state: "enabled", type: "research", title: "Audit the CLI against the app",
      prompt: "Find where the CLI is out of step with the app and save a cited report.", project_dir: PROJECT, schedule: { kind: "once" },
      acceptance_criteria: [{ id: "c-a", description: "Lists every gap with evidence", authored_by: "rem_recommended" }],
      active_run: { id: "run-audit-1", state: "executing", phase_label: "Reading the CLI commands", started_at: ago(12), thread_id: "thread-audit-worker" },
    },
    {
      id: "task-cli-fixes", revision: 1, state: "enabled", type: "develop", title: "Fix the CLI gaps the audit finds",
      prompt: "Fix every gap in the audit report.", project_dir: PROJECT, schedule: { kind: "once" }, after: ["task-cli-audit"],
      prerequisites: [{ task_id: "task-cli-audit", title: "Audit the CLI against the app", since: ago(12) }],
      acceptance_criteria: [{ id: "c-f", description: "Each gap from the report is fixed or explained", authored_by: "rem_recommended" }],
      active_run: null, last_run: null, recent_runs: [],
      dependency: { state: "waiting", reason: "Waiting for “Audit the CLI against the app” to finish", prerequisites: [
        { task_id: "task-cli-audit", title: "Audit the CLI against the app", state: "waiting", reason: "Waiting for “Audit the CLI against the app” to finish", run_id: "run-audit-1", run_state: "executing", retryable: false },
      ] },
    },
    blocked,
    {
      id: "task-release-notes", revision: 1, state: "enabled", type: "develop", title: "Write release notes for the export",
      prompt: "Add the CSV export to the changelog and the website.", project_dir: PROJECT, schedule: { kind: "once" }, after: ["task-csv-export"],
      prerequisites: [{ task_id: "task-csv-export", title: "CSV export for Runs", since: ago(200) }],
      acceptance_criteria: [{ id: "c-r", description: "Changelog and website mention the export", authored_by: "rem_recommended" }],
      active_run: null, last_run: null, recent_runs: [],
      dependency: { state: "held", reason: "On hold: “CSV export for Runs” was blocked. Retry it, or start this task now.", prerequisites: [
        { task_id: "task-csv-export", title: "CSV export for Runs", state: "held", reason: "“CSV export for Runs” was blocked", run_id: "run-csv-1", run_state: "blocked", retryable: true },
      ] },
    },
  ];
}

function waitingMessages() {
  return [
    { id: "w-1", role: "user", created_at: ago(14), body: "Audit the CLI. When the audit's done, start up to 4 threads to address all the findings." },
    { id: "w-2", role: "rem", created_at: ago(13), body: "I’m auditing the CLI now. The fixes start by themselves once the audit succeeds.", work: { task_id: "task-cli-audit", run_id: "run-audit-1", thread_id: "thread-audit-worker" } },
    { id: "after-held-task-release-notes-1", role: "rem", kind: "task_update", created_at: ago(90), body: "“Write release notes for the export” is on hold: “CSV export for Runs” was blocked. Retry the earlier task, or start this one now from its card.",
      work: { task_id: "task-release-notes", run_id: "", thread_id: "", title: "Write release notes for the export", type: "develop", state: "held", needs_user: true } },
    { id: "after-run-plan-1", role: "user", source: "after", created_at: ago(2), body: "Start up to 4 threads to address all the findings.", refers_to: "w-1",
      referenced: { id: "w-1", role: "user", body: "Audit the CLI. When the audit's done, start up to 4 threads to address all the findings.", created_at: ago(14) },
      queued_after: [{ task_id: "task-old-audit", title: "Audit the API", run_id: "run-old", thread_id: "thread-old", summary: "Found 6 gaps.", reports: [] }] },
  ];
}

export function remHomeScene(scene = "busy") {
  const conversation = { id: "rem-supervisor", provider: "claude_code", model: "claude-opus-5-5", turn_state: scene === "replying" ? "replying" : "idle", turn_label: scene === "replying" ? "Reading earlier messages" : null };
  // Rem is still reading the newest message, so the replying scene shows Cancel beside the progress line.
  if (scene === "replying") conversation.pending = "m-11";
  if (scene === "empty") return { conversation, messages: [], tasks: [] };
  if (scene === "waiting") return { conversation, messages: waitingMessages(), tasks: waitingTasks() };
  if (scene === "replying") return { conversation, messages: [...messages(), { id: "m-11", role: "user", created_at: ago(0), body: "Remind me Friday to send the release notes." }], tasks: tasks() };
  // Three Rems: Rem runs the sync research, Cody fixes the flaky test, Pax is idle.
  if (scene === "rems") {
    const rems = [{ id: "rem", name: "Rem", picture: "rem", default: true }, { id: "cody-f70f", name: "Cody", picture: "teal" }, { id: "pax-9f00", name: "Pax", picture: "amber" }];
    const owned = servingObjectives(tasks()).map(task => (task.id === "task-flaky-test" ? { ...task, rem_id: "cody-f70f" } : task));
    return { conversation, messages: messages(), tasks: owned, objectives: sampleObjectives(), decisions: sampleDecisions(), rems };
  }
  return { conversation, messages: messages(), tasks: servingObjectives(tasks()), objectives: sampleObjectives(), decisions: sampleDecisions(), archivedTasks: archivedTasks() };
}

// Finished tasks in Archived tasks, newest first: one the user archived, then ones that
// finished more than a week ago. The fixture pages through these as the backend would.
function archivedTasks() {
  const finished = (id, title, type, days, extra = {}) => ({
    id, revision: 1, state: "enabled", type, title, prompt: "", project_dir: PROJECT, schedule: { kind: "once" }, acceptance_criteria: [],
    last_run: { id: `run-${id}`, state: "succeeded", finished_at: ago(60 * 24 * days) }, archived_by: "age", ...extra,
  });
  return [
    finished("task-changelog", "Draft the 0.4 changelog", "develop", 2, { archived_at: ago(60), archived_by: "user" }),
    finished("task-ci-cache", "Speed up the CI cache", "maintain", 9),
    finished("task-sqlite-wal", "Read up on SQLite WAL limits", "research", 12),
    finished("task-onboarding", "Tidy the onboarding steps", "develop", 18, { last_run: { id: "run-task-onboarding", state: "cancelled", finished_at: ago(60 * 24 * 18) } }),
  ];
}

// Rem's decisions for the busy scene: one request waiting on the user, with its evidence,
// and one answer the user confirmed earlier that Rem keeps using.
export function sampleDecisions() {
  const items = [
    {
      id: "D-7", project: PROJECT, project_name: "rembot", topic: "tests.csv-export-db", status: "pending", decided_by: null, decided_at: null,
      question: "Which database should the CSV export tests use?", answer: "A throwaway SQLite file per test run", recommended: "A throwaway SQLite file per test run",
      why: "The other export tests already do this, and it needs no server.",
      evidence: [
        { kind: "file", ref: "tests/conftest.py", excerpt: "def export_db(tmp_path): return sqlite3.connect(tmp_path / \"export.db\")" },
        { kind: "command", ref: "pytest tests/unit/test_export.py", excerpt: "14 passed in 0.8s" },
      ],
      alternatives: [{ answer: "The shared Postgres dev server", why_not: "Tests would depend on a running server." }],
      tried: "", history: [{ at: ago(95), actor: "rem", action: "requested" }],
    },
    {
      id: "D-3", project: PROJECT, project_name: "rembot", topic: "checks.fast", status: "confirmed", decided_by: "user", decided_at: ago(60 * 26),
      question: "Which quick check runs before each commit?", answer: "ruff check src tests, then the changed area's tests", recommended: "ruff check src tests",
      why: "Ruff is under 2 seconds; the full suite takes 6 minutes.",
      evidence: [{ kind: "doc", ref: "AGENTS.md", excerpt: "After code changes, run ruff check src tests --fix." }],
      alternatives: [], tried: "", history: [{ at: ago(60 * 26), actor: "user", action: "changed" }],
    },
  ];
  return { revision: 9, updated_at: ago(95), items, waiting: 1, provisional: 0, confirmed: 1 };
}

// The snapshot a task update carries, as rem_decisions.card() writes it.
function decisionCard(item) {
  const { id, topic, question, recommended, why, evidence, alternatives, status, tried } = item;
  return { id, topic, question, recommended, why, evidence, alternatives, status, tried };
}

// Self-work objectives for the busy scene: two open goals, one open-ended, one done, and
// one stale from an earlier session. Ordered as the backend sends them.
function sampleObjectives() {
  const items = [
    { id: "obj-ux", text: "Raise UX quality of the workflow studio", done_when: "", done: false, created_by: "user", created_at: ago(300) },
    { id: "obj-sb", text: "Improve reliability of the Second Brain tools", done_when: "No open reliability tickets for Second Brain and the nightly suite passes 3 nights running", done: false, created_by: "rem", created_at: ago(240) },
    { id: "obj-perf", text: "Optimize performance of file handling", done_when: "Opening a 10,000-file project takes under 2 s", done: true, done_by: "rem", done_evidence: "Measured 1.4 s on the benchmark project after the index change.", created_by: "rem", created_at: ago(600), done_at: ago(30) },
    { id: "obj-cli", text: "Harden the CLI for unattended runs", done_when: "Every CLI command has a JSON error code", done: true, stale: true, done_by: "user", created_by: "user", created_at: ago(4000), done_at: ago(3000) },
  ];
  return { revision: 4, items, offset: 0, total: items.length, open: 2, done: 1, stale: 1 };
}

// The first running task serves the first objective, as a self-work run records it.
function servingObjectives(list) {
  let marked = false;
  return list.map(task => {
    if (marked || !task.active_run) return task;
    marked = true;
    return { ...task, active_run: { ...task.active_run, objective: { id: "obj-ux", text: "Raise UX quality of the workflow studio" } } };
  });
}

export const SAMPLE_PROJECTS = [PROJECT, MOBILE, "/home/rem/Projects/second-brain"];
