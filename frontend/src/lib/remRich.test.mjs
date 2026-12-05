import assert from "node:assert/strict";
import { test } from "node:test";
import { canHighlight, codeLanguage, tokenize } from "./highlight.js";
import { chartScale, chartSummary, parseRemChart } from "./remChart.js";
import {
  bodyWithoutCardLinks, checksSummary, collapseLimits, editableCancelledRequest, elapsedLabel, latestRemMessageId, latestSuggestionMessageId, messageCopyText, newestEditableMessage, referenceLines,
  replyTarget, replyMeta, resultActions, runSteps, shouldCollapse, stepText, turnStatus,
} from "./remRich.js";

test("long messages fold to about a third of the screen, and only when that hides a useful amount", () => {
  // The screenshot's window: a 940 px tall Rem fills with one pasted log.
  assert.deepEqual(collapseLimits(940), { preview: 282, threshold: 423 });
  // A phone (800 dp) and a landscape phone or short window keep a readable preview.
  assert.deepEqual(collapseLimits(800), { preview: 240, threshold: 360 });
  assert.deepEqual(collapseLimits(360), { preview: 168, threshold: 252 });
  // A tall monitor doesn't let one message take most of the screen.
  assert.deepEqual(collapseLimits(2160), { preview: 360, threshold: 540 });
  assert.deepEqual(collapseLimits(undefined), collapseLimits(800));
  assert.equal(shouldCollapse(423, 940), false);
  assert.equal(shouldCollapse(424, 940), true);
  // About 12 lines of 14 px text never fold on a laptop screen.
  assert.equal(shouldCollapse(12 * 21, 940), false);
});

test("Rem's newest message is the one that opens in full", () => {
  assert.equal(latestRemMessageId([{ id: "a", role: "rem" }, { id: "b", role: "user" }, { id: "c", role: "rem" }, { id: "d", role: "user" }]), "c");
  assert.equal(latestRemMessageId([{ id: "b", role: "user" }]), null);
  assert.equal(latestRemMessageId([]), null);
});

test("progress steps follow the run and say their state in words", () => {
  assert.deepEqual(runSteps("queued").map(step => step.state), ["current", "todo", "todo", "todo"]);
  assert.deepEqual(runSteps("executing").map(step => step.state), ["done", "current", "todo", "todo"]);
  assert.deepEqual(runSteps("repairing").map(step => step.state), ["done", "done", "current", "todo"]);
  assert.deepEqual(runSteps("succeeded").map(step => step.state), ["done", "done", "done", "done"]);
  assert.deepEqual(runSteps("failed").map(step => step.state), ["done", "stopped", "todo", "todo"]);
  assert.deepEqual(runSteps("blocked", { reachedCheck: true }).map(step => step.state), ["done", "done", "stopped", "todo"]);
  assert.deepEqual(runSteps("mystery"), []);
  assert.equal(stepText(runSteps("executing")[1]), "Work in progress");
});

test("elapsed time reads in seconds, minutes and hours", () => {
  const start = "2026-11-01T10:00:00Z";
  assert.equal(elapsedLabel(start, new Date("2026-11-01T10:00:20Z")), "20 s");
  assert.equal(elapsedLabel(start, "2026-11-01T10:04:10Z"), "4 min");
  assert.equal(elapsedLabel(start, "2026-11-01T11:05:00Z"), "1 h 5 min");
  assert.equal(elapsedLabel("", new Date()), "");
});

test("check counts carry a symbol and words, never only a color", () => {
  assert.equal(checksSummary({ passed: 3, failed: 0, total: 3 }).text, "3 of 3 checks passed");
  assert.equal(checksSummary({ passed: 3, failed: 0, total: 3 }).symbol, "✓");
  assert.equal(checksSummary({ passed: 1, failed: 1, total: 3 }).text, "1 of 3 checks failed");
  assert.equal(checksSummary({ passed: 0, failed: 0, total: 2 }).text, "2 checks not run yet");
  assert.equal(checksSummary({ passed: 1, failed: 0, total: 2 }).text, "1 of 2 checks passed so far");
  assert.equal(checksSummary({ total: 0 }), null);
});

test("report links the card shows as buttons leave the text, other text stays", () => {
  const link = "[report](</tmp/reports/report.html>)";
  const body = `Saved the report.\n\nSee [the guide](https://example.com) too.\n\n${link}`;
  const result = { artifacts: [{ link, path: "/tmp/reports/report.html" }] };
  assert.equal(bodyWithoutCardLinks(body, result), "Saved the report.\n\nSee [the guide](https://example.com) too.");
  assert.equal(bodyWithoutCardLinks(`Inline ${link} stays.`, result), `Inline ${link} stays.`);
  assert.equal(bodyWithoutCardLinks(body, null), body);
});

test("reply details, quotes and copy text", () => {
  assert.equal(replyMeta({ provider: "claude_code", model: "claude-sonnet-5-5", seconds: 4.24 }), "claude-sonnet-5-5 · 4.2 s");
  assert.equal(replyMeta({ provider: "codex", model: "cli-default", seconds: null }), "codex");
  assert.equal(replyMeta(null), "");
  assert.equal(messageCopyText({ body: "Lead.", details: "| a |\n|---|\n| 1 |" }), "Lead.\n\n| a |\n|---|\n| 1 |");
});

test("a reply links any message and shows a short preview of it", () => {
  const at = "2026-11-03T10:00:00+00:00";
  assert.deepEqual(replyTarget({ id: "r1", role: "rem", body: "**Done.** See [the report](</x.html>).", created_at: at, details: "hidden" }),
    { id: "r1", role: "rem", body: "Done. See the report.", created_at: at });
  assert.equal(replyTarget({ id: "r2", role: "rem", body: "x".repeat(400) }).body.length, 280);
  const update = replyTarget({ id: "u", role: "rem", kind: "task_update", body: "", work: { title: "Audit" }, files: [{}, {}] });
  assert.deepEqual([update.kind, update.title, update.files], ["task_update", "Audit", 2]);
  assert.deepEqual(referenceLines(update), { author: "Rem · Task update", text: "Task: Audit" });
  assert.deepEqual(referenceLines(replyTarget({ id: "f", role: "user", body: "", attachments: [{}] })), { author: "You", text: "1 file" });
  assert.deepEqual(referenceLines({ id: "gone", unavailable: true }), { author: "an earlier message", text: "No longer in this chat" });
  assert.equal(referenceLines(null), null);
});

test("a screen reader hears a retry notice as written and other labels as what Rem is doing", () => {
  assert.equal(turnStatus(""), "Rem is replying");
  assert.equal(turnStatus(undefined), "Rem is replying");
  assert.equal(turnStatus("Reading earlier messages"), "Rem is reading earlier messages");
  const notice = "Rem timed out waiting for Claude Code. Retrying (attempt 2 of 3)";
  assert.equal(turnStatus(notice), notice);
  assert.equal(turnStatus("Rem and Pax are waiting for you to finish typing"), "Rem and Pax are waiting for you to finish typing");
  assert.equal(turnStatus("Pax is waiting for more messages"), "Pax is waiting for more messages");
  assert.equal(turnStatus("Waiting for more messages"), "Rem is waiting for more messages");
});

test("follow-ups belong to the newest Rem message only", () => {
  const rem = { id: "a", role: "rem", suggestions: ["Why?"] };
  assert.equal(latestSuggestionMessageId([rem]), "a");
  assert.equal(latestSuggestionMessageId([rem, { id: "b", role: "user" }]), null);
  assert.equal(latestSuggestionMessageId([{ id: "c", role: "rem" }]), null);
});

test("code tokens keep every character and mark keywords, strings and comments", () => {
  const code = "const x = 'a'; // note\nreturn 42;";
  const tokens = tokenize(code, "js");
  assert.equal(tokens.map(token => token.text).join(""), code);
  assert.deepEqual(tokens.filter(token => token.type !== "text").map(token => [token.type, token.text]), [
    ["keyword", "const"], ["string", "'a'"], ["comment", "// note"], ["keyword", "return"], ["number", "42"],
  ]);
  assert.deepEqual(tokenize("# hi\nx = None", "py").filter(token => token.type !== "text").map(token => token.type), ["comment", "keyword"]);
  assert.equal(codeLanguage("language-TypeScript"), "ts");
  assert.equal(canHighlight("brainfuck"), false);
  assert.deepEqual(tokenize("<b>x</b>", "html").map(token => token.type), ["tag", "text", "tag"]);
  assert.deepEqual(tokenize("x", "unknown"), [{ type: "text", text: "x" }]);
});

test("rem-chart blocks parse to a bounded chart or fall back", () => {
  const chart = parseRemChart(JSON.stringify({ type: "bar", title: "Runs", labels: ["Mon", "Tue"], series: [{ name: "Done", values: [3, "x"] }] }));
  assert.deepEqual(chart, { type: "bar", title: "Runs", labels: ["Mon", "Tue"], series: [{ name: "Done", values: [3, null] }] });
  assert.equal(parseRemChart("{not json"), null);
  assert.equal(parseRemChart(JSON.stringify({ type: "pie", labels: ["a"], series: [{ values: [1] }] })), null);
  assert.equal(parseRemChart(JSON.stringify({ type: "line", labels: Array(51).fill("x"), series: [{ values: [1] }] })), null);
  const scale = chartScale({ series: [{ values: [3, 17] }] });
  assert.equal(scale.low, 0);
  assert.ok(scale.high >= 17 && scale.ticks.includes(0));
  assert.match(chartSummary(chart), /^Bar chart: Runs\. 2 points for Done/);
});

test("action chips come from the task record and show only when their control works", () => {
  const work = { task_id: "t1", run_id: "r1" };
  const report = { path: "/r/report.html", title: "Report" };
  const update = { id: "u1", role: "rem", kind: "task_update", work, result: { artifacts: [report] } };
  const finished = { id: "t1", last_run: { id: "r1", state: "succeeded" }, active_run: null };
  const ids = (message, tasks, options) => resultActions(message, tasks, options).map(action => action.id);
  assert.deepEqual(ids(update, [finished]), ["open", "run"]);
  // A run whose review was interrupted can retry it; the desktop decides with review_retryable.
  const interrupted = { ...finished, last_run: { id: "r1", state: "blocked", review_retryable: true } };
  assert.deepEqual(ids(update, [interrupted]), ["open", "retry", "run"]);
  assert.equal(resultActions(update, [interrupted])[1].run.id, "r1");
  // An older run's update never offers to retry the newer run's review.
  assert.deepEqual(ids({ ...update, work: { ...work, run_id: "r0" } }, [interrupted]), ["open", "run"]);
  // A running task, a deleted or missing task, or a stale card offers no task controls.
  assert.deepEqual(ids(update, [{ ...interrupted, active_run: { id: "r2", state: "executing" } }]), ["open"]);
  assert.deepEqual(ids(update, [{ ...finished, deleted_at: "now" }]), ["open"]);
  assert.deepEqual(ids(update, []), ["open"]);
  assert.deepEqual(ids(update, [finished], { live: false }), []);
  // Only task updates get chips, whatever Rem wrote; a reply that merely mentions a task gets none.
  assert.deepEqual(ids({ ...update, kind: undefined, body: "Run again? Retry review?" }, [interrupted]), []);
  assert.deepEqual(ids({ ...update, result: undefined }, [finished]), ["run"]);
});

test("a queued run whose work is done is at Check, not Plan", () => {
  // A retried review, a restart's recovery check or a wait for proof requeue finished work.
  assert.deepEqual(runSteps("queued", { step: "check" }).map(step => step.state), ["done", "done", "current", "todo"]);
  assert.deepEqual(runSteps("queued", { step: "work" }).map(step => step.state), ["done", "current", "todo", "todo"]);
  assert.deepEqual(runSteps("queued", { step: "plan" }).map(step => step.state), ["current", "todo", "todo", "todo"]);
  // An older desktop sends no step; the state decides, as before.
  assert.deepEqual(runSteps("queued").map(step => step.state), ["current", "todo", "todo", "todo"]);
  assert.deepEqual(runSteps("blocked", { step: "check" }).map(step => step.state), ["done", "done", "stopped", "todo"]);
  assert.deepEqual(runSteps("succeeded", { step: "plan" }).map(step => step.state), ["done", "done", "done", "done"]);
  assert.deepEqual(runSteps("mystery", { step: "check" }), []);
});

test("a hold notice offers to retry what it waits for or start it now", () => {
  const message = { id: "h", role: "rem", kind: "task_update", work: { task_id: "fix", run_id: "", state: "held" } };
  const task = { id: "fix", dependency: { state: "held", prerequisites: [
    { task_id: "audit", title: "Audit", state: "held", retryable: true },
    { task_id: "gone", title: "Gone", state: "held", retryable: false },
  ] } };
  assert.deepEqual(resultActions(message, [task]).map(action => [action.id, action.label]), [["retry-after:audit", "Retry “Audit”"], ["run", "Start now"]]);
  assert.deepEqual(resultActions(message, [task])[0].task, { id: "audit" });
  // Times, the self-work window and runs that were going can't be retried.
  const conditions = { id: "fix", dependency: { state: "waiting", prerequisites: [
    { kind: "time", task_id: "", title: "7:00 AM", state: "waiting", retryable: true },
    { kind: "run", task_id: "audit", title: "Audit", state: "waiting", retryable: true },
  ] } };
  assert.deepEqual(resultActions(message, [conditions]).map(action => action.id), ["run"]);
  // Once it runs, the card offers nothing while the run is going.
  assert.deepEqual(resultActions(message, [{ ...task, dependency: undefined, active_run: { id: "r", state: "queued" } }]), []);
});

test("a paused run holds its step without reading as stopped, and offers Resume", () => {
  const steps = runSteps("paused", { step: "work" });
  assert.deepEqual(steps.map(step => step.state), ["done", "paused", "todo", "todo"]);
  assert.equal(stepText(steps[1]), "Work paused");
  assert.deepEqual(runSteps("paused", { step: "check" }).map(step => step.state), ["done", "done", "paused", "todo"]);
  const task = { id: "t", last_run: { id: "r", state: "paused" } };
  const message = { role: "rem", kind: "task_update", work: { task_id: "t", run_id: "r" } };
  assert.deepEqual(resultActions(message, [task]).map(action => action.label), ["Resume"]);
});

test("after Cancel, only the user's last message whose reply was cancelled offers Edit", () => {
  const asked = { id: "ask", role: "user", body: "Summarize the repo" };
  const cancelled = { id: "reply-ask", role: "rem", body: "Cancelled.", cancelled: true };
  assert.equal(editableCancelledRequest([asked, cancelled], { turn_state: "idle" }), "ask");
  // Task updates after it don't change that: it is still the user's last message.
  assert.equal(editableCancelledRequest([asked, cancelled, { id: "finished-r-0", role: "rem", kind: "task_update" }]), "ask");
  // Answered, not cancelled.
  assert.equal(editableCancelledRequest([asked, { id: "reply-ask", role: "rem", body: "Done." }]), "");
  // Still waiting for its reply, or Rem is replying.
  assert.equal(editableCancelledRequest([asked]), "");
  assert.equal(editableCancelledRequest([asked, cancelled], { turn_state: "replying" }), "");
  // A message sent after it, even one still sending, makes it no longer the last.
  assert.equal(editableCancelledRequest([asked, cancelled, { id: "next", role: "user", body: "Hi" }]), "");
  assert.equal(editableCancelledRequest([asked, cancelled, { id: "next", role: "user", body: "Hi", pending: true }]), "");
  assert.equal(editableCancelledRequest([]), "");
});

test("the Up arrow edits the newest message that shows Edit", () => {
  const read = { id: "read", role: "user", body: "Seen", read_at: "2026-12-04T10:00:00Z" };
  const first = { id: "u1", role: "user", body: "One", unread: true };
  const second = { id: "u2", role: "user", body: "Two", unread: true, source: "phone" };
  const queued = { id: "after-1", role: "user", body: "Queued", unread: true, source: "after" };
  const failed = { id: "u3", role: "user", body: "Didn't send", unread: true, failed: true };
  assert.equal(newestEditableMessage([read, first, second, queued, failed]), "u2");
  assert.equal(newestEditableMessage([read]), "");
  // The message whose reply was cancelled.
  assert.equal(newestEditableMessage([read, { id: "reply-read", role: "rem", cancelled: true }], "read"), "read");
  assert.equal(newestEditableMessage([]), "");
});
