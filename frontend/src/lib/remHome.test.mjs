import assert from "node:assert/strict";
import { test } from "node:test";
import { changesActiveWork, needsYouCount, needsYouText, checkGroups, dismissibleUpdates, criteriaSummary, finishedRunNotifications, latestWorkMessageIds, taskResultMessageIds, describeSchedule, draftTitle, draftToRequest, formatClock, relativeWhen, groupTasks, messageStamp, newTaskDraft, olderRepliesLabel, recentReplies, repliesLabel, replyGroups, replyPreview, replyRows, replySummary, moreTasksLabel, moreFilesLabel, rowsByDay, taskMessageId, plainMarkdown, taskActivity, taskMessages, taskRecap, taskToDraft, validateDraft, workStatus, prerequisites, afterChoices, afterEditable, startsWhen, runSleep, sleepBudget, canRetryPrerequisite, selfWorkReportItems, selfWorkReportStats, usdText, workflowDraftSummary, reviewNotes, workingCounts } from "./remHome.js";
import { remReplyNotices } from "./backgroundNotices.js";

const NOW = new Date(2026, 9, 7, 10, 0); // Wednesday, 7 October 2026, 10:00 local
const at = (days, hour, minute = 0) => new Date(2026, 9, 7 + days, hour, minute).toISOString();

test("schedules read as plain language", () => {
  assert.equal(describeSchedule({ kind: "once" }), "Once, right away");
  assert.equal(describeSchedule({ kind: "daily", local_time: "08:30" }), "Every day at 8:30 AM");
  assert.equal(describeSchedule({ kind: "weekly", weekdays: ["monday"], local_time: "09:00" }), "Every Monday at 9 AM");
  assert.equal(describeSchedule({ kind: "weekly", weekdays: ["friday", "monday", "tuesday", "wednesday", "thursday"], local_time: "17:15" }), "Weekdays at 5:15 PM");
  assert.equal(describeSchedule({ kind: "weekly", weekdays: ["wednesday", "monday", "friday"], local_time: "12:00" }), "Mon, Wed and Fri at 12 PM");
  assert.equal(describeSchedule({ kind: "interval", every_minutes: 120 }), "Every 2 hours");
  assert.equal(describeSchedule({ kind: "cron", cron: "0 9 * * 1" }), "Custom (0 9 * * 1)");
  assert.equal(describeSchedule({ kind: "cron", cron: "0 9 * * 1" }, "Every Monday at 9:00"), "Every Monday at 9:00");
  assert.equal(formatClock("00:05"), "12:05 AM");
  assert.equal(formatClock("nope"), "");
});

test("relative times stay short and human", () => {
  assert.equal(relativeWhen(at(0, 10, 20), NOW), "in 20 min");
  assert.equal(relativeWhen(at(0, 15), NOW), "today 3:00 PM");
  assert.equal(relativeWhen(at(1, 8, 30), NOW), "tomorrow 8:30 AM");
  assert.equal(relativeWhen(at(5, 9), NOW), "Mon 9:00 AM");
  assert.equal(relativeWhen(at(0, 9, 55), NOW, { past: true }), "5 min ago");
  assert.equal(relativeWhen(at(-1, 9), NOW, { past: true }), "yesterday 9:00 AM");
  assert.equal(relativeWhen(at(30, 9), NOW), "Nov 6");
  assert.equal(relativeWhen(new Date(2027, 0, 4, 9).toISOString(), NOW), "Jan 4, 2027");
  assert.equal(relativeWhen("not a date", NOW), "");
});

test("a sleeping worker reads as sleeping with its next check, and only while parked", () => {
  const sleep = { asleep: true, waiting_for: "CI run 4294", until: at(0, 10, 20), wakes: 2, slept_seconds: 25 * 60, budget_hours: 12 };
  const task = { id: "ci", active_run: { id: "run", state: "queued", waiting_reason: "Sleeping until 10:20 UTC · waiting for CI run 4294", sleep } };
  const activity = taskActivity(task, NOW);
  assert.deepEqual([activity.kind, activity.sleeping, activity.spinning, activity.tone], ["queued", true, false, "neutral"]);
  assert.equal(activity.label, "Sleeping · waiting for CI run 4294, next check in 20 min");
  assert.equal(groupTasks([task], NOW)[0].id, "now");
  assert.equal(sleepBudget(sleep), "Woke 2 times · 25 min of 12 h wait budget used");
  assert.equal(sleepBudget({ wakes: 0, slept_seconds: 0, budget_hours: 1.5 }), "First sleep · 0 min of 1.5 h wait budget used");
  // Awake again, or from a desktop without sleeps, it reads as before.
  assert.equal(runSleep({ ...task.active_run, state: "executing" }), null);
  assert.equal(taskActivity({ active_run: { state: "queued", waiting_reason: "Waiting for a free worker" } }, NOW).sleeping, undefined);
  const card = workStatus({ task_id: "ci", run_id: "run" }, [task]);
  assert.equal(card.sleeping, true);
  assert.match(card.label, /^Sleeping · waiting for CI run 4294/);
});

test("running, verifying and repairing spin; queued and blocked do not", () => {
  const running = state => taskActivity({ active_run: { state } }, NOW);
  assert.equal(running("executing").spinning, true);
  assert.equal(running("verifying").label, "Checking the work");
  assert.equal(running("repairing").spinning, true);
  assert.equal(running("cancelling").label, "Stopping");
  assert.deepEqual([running("queued").kind, running("queued").spinning], ["queued", false]);
  assert.equal(taskActivity({ active_run: { state: "executing", phase_label: "Second pass" } }, NOW).label, "Second pass");
  const blocked = taskActivity({ last_run: { state: "blocked", summary_short: "Needs a test database" } }, NOW);
  assert.deepEqual([blocked.kind, blocked.spinning, blocked.label], ["attention", false, "Needs a test database"]);
  assert.equal(taskActivity({ last_run: { state: "blocked", acknowledged: true } }, NOW).kind, "done");
  assert.equal(taskActivity({ state: "paused", next_occurrence_at: at(1, 9) }, NOW).kind, "paused");
  assert.equal(taskActivity({ next_occurrence_at: at(1, 9) }, NOW).label, "Next tomorrow 9:00 AM");
  // An unknown state is reported honestly instead of animating forever.
  assert.deepEqual([taskActivity({ active_run: { state: "mystery" } }, NOW).spinning, taskActivity({ active_run: { state: "mystery" } }, NOW).label], [false, "Not scheduled"]);
});

test("tasks group by what they need, hiding deleted tasks and empty groups", () => {
  const groups = groupTasks([
    { id: "a", active_run: { state: "executing", started_at: at(0, 9) } },
    { id: "b", active_run: { state: "verifying", started_at: at(0, 9, 30) } },
    { id: "c", next_occurrence_at: at(3, 9) },
    { id: "d", next_occurrence_at: at(1, 9) },
    { id: "e", last_run: { state: "failed" } },
    { id: "f", deleted_at: at(0, 8), active_run: { state: "executing" } },
  ], NOW);
  assert.deepEqual(groups.map(group => [group.id, group.items.map(item => item.task.id)]), [["now", ["b", "a"]], ["attention", ["e"]], ["scheduled", ["d", "c"]]]);
  assert.equal(needsYouCount([{ last_run: { state: "failed" } }, { active_run: { state: "executing" } }], NOW), 1);
});

const dayIds = days => days.map(day => [day.key, day.label, day.rows.map(row => row.key)]);

test("messages split by day in order", () => {
  const days = rowsByDay(replyRows([{ id: "1", created_at: at(-1, 9) }, { id: "2", created_at: at(0, 8) }, { id: "3", created_at: at(0, 9) }]), NOW);
  assert.deepEqual(days.map(day => [day.label, day.rows.map(row => row.message.id)]), [["Yesterday", ["1"]], ["Today", ["2", "3"]]]);
});

test("messages without a usable date stay with their neighbors", () => {
  const days = rowsByDay(replyRows([{ id: "a" }, { id: "b", created_at: "soon" }, { id: "c", created_at: at(0, 8) }, { id: "d", created_at: null }, { id: "e", created_at: at(0, 9) }, { id: "f", created_at: at(-1, 9) }, { id: "g", created_at: at(0, 10) }]), NOW);
  assert.deepEqual(dayIds(days), [["a", "Earlier", ["a", "b"]], ["c", "Today", ["c", "d", "e"]], ["f", "Yesterday", ["f"]], ["g", "Today", ["g"]]]);
});

test("replies fold under their root, and the group stands where its newest message is", () => {
  const messages = [
    { id: "card", role: "rem", work: { task_id: "t1", run_id: "r1" }, created_at: at(-1, 9), replies: { count: 2, ids: ["done", "why"] } },
    { id: "u1", role: "user", body: "Something else", created_at: at(-1, 10) },
    { id: "reply-u1", role: "rem", body: "Sure", created_at: at(-1, 10) },
    { id: "done", role: "rem", kind: "task_update", refers_to: "card", reply_root: "card", created_at: at(0, 8) },
    { id: "plain", role: "rem", body: "Unrelated", created_at: at(0, 8) },
    { id: "why", role: "user", refers_to: "done", reply_root: "card", created_at: at(0, 9) },
  ];
  const rows = replyRows(messages);
  // The root left its place when it was answered: the whole group is one row, at the end.
  assert.deepEqual(rows.map(row => row.root ? [row.root.id, row.replies.map(reply => reply.id)] : row.message.id), ["u1", "reply-u1", "plain", ["card", ["done", "why"]]]);
  // Its day is the day of its newest message.
  assert.deepEqual(dayIds(rowsByDay(rows, NOW)), [["u1", "Yesterday", ["u1", "reply-u1"]], ["plain", "Today", ["plain", "replies-card"]]]);
  assert.equal(repliesLabel(1), "1 reply");
  assert.equal(repliesLabel(2), "2 replies");
});

test("open replies show the newest 5, with the count of older ones above them", () => {
  const replies = Array.from({ length: 8 }, (_, index) => ({ id: `r${index + 1}` }));
  const recent = recentReplies(replies);
  assert.equal(recent.older, 3);
  assert.deepEqual(recent.shown.map(reply => reply.id), ["r4", "r5", "r6", "r7", "r8"]);
  // View older replies shows every one.
  assert.deepEqual(recentReplies(replies, true), { older: 0, shown: replies });
  // Five or fewer show whole, with nothing above them.
  assert.deepEqual(recentReplies(replies.slice(0, 5)), { older: 0, shown: replies.slice(0, 5) });
  assert.deepEqual(recentReplies(replies.slice(0, 6)).shown.map(reply => reply.id), ["r2", "r3", "r4", "r5", "r6"]);
  assert.deepEqual(recentReplies(), { older: 0, shown: [] });
  assert.equal(olderRepliesLabel(1), "View 1 older reply");
  assert.equal(olderRepliesLabel(3), "View 3 older replies");
});

test("a group's root and older replies come from the extras, and an unsent reply joins its group", () => {
  const extras = [
    { id: "root", role: "rem", body: "Audit done", replies: { count: 2, ids: ["old", "reply-new"] } },
    { id: "old", role: "user", refers_to: "root", reply_root: "root" },
  ];
  const messages = [
    { id: "reply-new", role: "rem", reply_root: "root" },
    { id: "plain", role: "user" },
    // Sending: not on the desktop yet, so it has no reply_root of its own.
    { id: "sending", role: "user", pending: true, refers_to: "old" },
    // What it replies to is gone: it stays on its own.
    { id: "orphan", role: "user", refers_to: "missing", reply_root: "missing" },
  ];
  const groups = replyGroups(messages, extras);
  assert.equal(groups.groupOf.get("sending"), "root");
  const rows = replyRows(messages, extras, groups);
  assert.deepEqual(rows.map(row => row.root ? [row.root.id, row.replies.map(reply => reply.id)] : row.message.id), ["plain", ["root", ["old", "reply-new", "sending"]], "orphan"]);
});

test("self-work cards started together each show as their own message", () => {
  const card = id => ({ id, role: "rem", work: { task_id: id, run_id: id, self_work: "ticket" }, self_work: { kind: "ticket", batch: "pass" } });
  assert.deepEqual(replyRows([card("a"), card("b"), card("c")]).map(row => row.message.id), ["a", "b", "c"]);
});

test("a root sums up the other tasks its replies carry and their files", () => {
  const root = {
    id: "card", work: { task_id: "t1" },
    replies: { tasks: [{ task_id: "t1", state: "succeeded" }, { task_id: "t2", state: "executing" }], files: [{ name: "a.png", path: "/a.png" }] },
  };
  assert.deepEqual(replySummary(root), { tasks: [{ task_id: "t2", state: "executing" }], files: [{ name: "a.png", path: "/a.png" }] });
  assert.deepEqual(replySummary({ id: "x" }), { tasks: [], files: [] });
});

test("a root lists the 3 tasks heard from most recently and only their messages' files", () => {
  // The desktop lists the tasks with the one heard from last at the end.
  const work = Array.from({ length: 7 }, (_, index) => ({ task_id: `t${index + 1}`, state: index === 0 ? "executing" : "succeeded" }));
  const file = (name, taskIds) => ({ name, path: `/${name}`, task_ids: taskIds });
  const files = [
    file("old.png", ["t1"]), file("shared.png", ["t2", "t6"]), file("t5.log", ["t5"]),
    file("t6-a.png", ["t6"]), file("t7.png", ["t7"]), file("answer.html", []), file("own.png", ["own"]),
  ];
  const preview = replyPreview({ id: "root", work: { task_id: "own" }, replies: { tasks: [{ task_id: "own", state: "executing" }, ...work], files } });
  // The newest first; the root's own task is its card, not a row.
  assert.deepEqual(preview.tasks.map(item => item.task_id), ["t7", "t6", "t5"]);
  assert.equal(preview.moreTasks, 4);
  // Files of those 3 tasks, of the root's own task and of Rem's own answers; a file an older
  // task showed too still counts when a shown task's message shows it.
  assert.deepEqual(preview.files.map(item => item.name), ["shared.png", "t5.log", "t6-a.png", "t7.png", "answer.html", "own.png"]);
  assert.equal(preview.moreFiles, 1);
  // At most the newest 6 of those files.
  const many = Array.from({ length: 9 }, (_, index) => file(`f${index + 1}.png`, ["t7"]));
  const capped = replyPreview({ id: "x", replies: { tasks: work, files: many } });
  assert.deepEqual(capped.files.map(item => item.name), ["f4.png", "f5.png", "f6.png", "f7.png", "f8.png", "f9.png"]);
  assert.equal(capped.moreFiles, 3);
  // A desktop that doesn't name a file's tasks lists the newest files, as before.
  assert.equal(replyPreview({ id: "x", replies: { tasks: work, files: [{ name: "a", path: "/a" }] } }).files.length, 1);
  // Few enough shows every one, with nothing more.
  assert.deepEqual(replyPreview({ id: "x", replies: { tasks: work.slice(0, 2), files: files.slice(0, 1) } }), { tasks: [work[1], work[0]], moreTasks: 0, files: files.slice(0, 1), moreFiles: 0 });
  assert.equal(moreTasksLabel(7), "7 more tasks");
  assert.equal(moreTasksLabel(1), "1 more task");
  assert.equal(moreFilesLabel(4), "4 more files");
  assert.equal(moreFilesLabel(1), "1 more file");
});

test("a task in the side pane leads to the message that started its newest run", () => {
  const messages = [
    { id: "first", work: { task_id: "t1" } },
    { id: "update", kind: "task_update", work: { task_id: "t1" } },
    { id: "second", work: { task_id: "t1" } },
  ];
  assert.equal(taskMessageId({ id: "t1", message_id: "from-desktop" }, messages), "from-desktop");
  assert.equal(taskMessageId({ id: "t1" }, messages), "second");
  assert.equal(taskMessageId({ id: "t9" }, messages), "");
});

test("each message has a time stamp, with the day on older messages", () => {
  const today = messageStamp(at(0, 9, 5), NOW);
  assert.equal(today.label, "9:05 AM");
  assert.equal(today.iso, at(0, 9, 5));
  assert.match(today.full, /Wednesday.*October.*7.*2026, 9:05 AM/);
  assert.equal(messageStamp(at(0, 14), NOW).label, "2:00 PM");
  assert.equal(messageStamp(at(-1, 23, 59), NOW).label, "Yesterday, 11:59 PM");
  assert.match(messageStamp(at(-6, 0, 30), NOW).label, /^Oct 1, 12:30 AM$/);
  assert.match(messageStamp(new Date(2025, 11, 31, 8).toISOString(), NOW).label, /^Dec 31, 2025, 8:00 AM$/);
  for (const value of [undefined, null, "", "not a date", "2026-13-45T99:00:00Z"]) assert.equal(messageStamp(value, NOW), null, String(value));
});

test("each Rem's picture counts only that Rem's own running and queued tasks", () => {
  const tasks = [
    { id: "a", active_run: { state: "executing", started_at: at(0, 9) } },
    { id: "b", rem_id: "rem", active_run: { state: "queued" } },
    { id: "c", rem_id: "cody-f70f", active_run: { state: "verifying", started_at: at(0, 9) } },
    { id: "d", rem_id: "cody-f70f", next_occurrence_at: at(1, 9) },
    { id: "e", rem_id: "cody-f70f", last_run: { state: "failed" } },
    { id: "f", rem_id: "pax-1", deleted_at: at(0, 8), active_run: { state: "executing" } },
    { id: "g", rem_id: "pax-1", last_run: { state: "succeeded", finished_at: at(0, 8) } },
  ];
  assert.deepEqual(workingCounts(tasks, NOW), { rem: 2, "cody-f70f": 1 });
  assert.deepEqual(workingCounts([], NOW), {});
});

test("operational problems are updates, while essential questions need the user", () => {
  const problem = { id: "audit", last_run: { id: "run", state: "blocked", needs_user: false } };
  assert.equal(groupTasks([problem], NOW)[0].label, "Updates");
  assert.equal(needsYouCount([problem], NOW), 0);
  assert.equal(taskActivity(problem, NOW).label, "Couldn't finish");
  assert.equal(workStatus({ task_id: "audit", run_id: "run" }, [problem]).label, "Couldn't finish");
  assert.equal(workStatus({ state: "blocked", needs_user: false }).label, "Couldn't finish");
  const question = { ...problem, last_run: { ...problem.last_run, needs_user: true } };
  assert.equal(groupTasks([question], NOW)[0].label, "Needs you");
  assert.equal(needsYouCount([question], NOW), 1);
  assert.equal(workStatus({ task_id: "audit", run_id: "run" }, [question]).label, "Needs you");
});

test("the rail and app icon count what needs you", () => {
  const question = id => ({ id, last_run: { id: `run-${id}`, state: "blocked", needs_user: true } });
  const tasks = [
    question("a"),
    question("b"),
    { id: "update", last_run: { id: "u", state: "blocked", needs_user: false } },
    { id: "dismissed", last_run: { id: "d", state: "failed", acknowledged: true } },
    { id: "gone", deleted_at: at(0, 8), last_run: { id: "g", state: "failed" } },
    { id: "held", dependency: { state: "held", reason: "An earlier task failed" } },
    { id: "busy", active_run: { state: "executing" } },
  ];
  assert.equal(needsYouCount(tasks, NOW), 3);
  assert.equal(needsYouText(1), "1 thing needs you");
  assert.equal(needsYouText(2), "2 things need you");
  assert.equal(needsYouCount([], NOW), 0);
});

test("task completion appends a recap without hiding or moving earlier messages", () => {
  const message = (id, run, body = id) => ({ id, role: "rem", body, work: { task_id: run === "c" ? "a" : run, run_id: run, thread_id: `thread-${run}` } });
  const messages = [
    { id: "user", role: "user", body: "Start a thread" },
    message("queued-a", "a"), message("queued-b", "b"),
    { id: "qa", role: "rem", body: "No other threads are running" },
    message("finished-a", "a", "Reviewed the latest commits."),
    message("rerun", "c"),
  ];
  const visible = messages;
  assert.deepEqual(visible.map(m => m.id), ["user", "queued-a", "queued-b", "qa", "finished-a", "rerun"]);
  assert.equal(visible[4].work.thread_id, "thread-a");
  assert.equal(messages.length, 6);
  assert.deepEqual(taskMessages(messages, "a").map(m => [m.id, m.work.thread_id]), [
    ["queued-a", "thread-a"], ["finished-a", "thread-a"], ["rerun", "thread-c"],
  ]);
  assert.equal(visible[1].body, "queued-a");
  assert.equal(taskRecap("Reviewed the latest commits."), "Reviewed the latest commits.");
  assert.ok(taskRecap("Detailed findings ".repeat(100)).length <= 320);
});

test("work cards follow the live run and keep their thread link", () => {
  const tasks = [{ id: "t", title: "Sync research", type: "research", active_run: { id: "r2", state: "verifying", thread_id: "th2", verification_thread_id: "rv2" }, last_run: { id: "r1", state: "succeeded", thread_id: "th1" } }];
  const live = workStatus({ task_id: "t", run_id: "r2", thread_id: "stale" }, tasks);
  assert.deepEqual([live.state, live.threadId, live.verificationThreadId, live.spinning], ["verifying", "th2", "rv2", true]);
  tasks[0].last_run.phase_label = "Reading the reply";
  assert.equal(workStatus({ task_id: "t", run_id: "r1" }, tasks).label, "Done");
  const gone = workStatus({ task_id: "deleted", run_id: "r9", thread_id: "th9", title: "Old task", state: "cancelled" }, tasks);
  assert.deepEqual([gone.task, gone.taskId, gone.threadId, gone.label], [undefined, "deleted", "th9", "Stopped"]);
});

test("drafts validate the essentials and become minimal edits", () => {
  const draft = newTaskDraft({ type: "maintain", timezone: "America/New_York" });
  assert.deepEqual(Object.keys(validateDraft(draft)).sort(), ["project_dir", "prompt"]);
  const weekly = { ...draft, prompt: "Fix links.", project_dir: "/p", schedule: { ...draft.schedule, kind: "weekly", weekdays: [] } };
  assert.equal(validateDraft(weekly).schedule, "Pick at least one day.");
  assert.equal(validateDraft({ ...weekly, schedule: { ...weekly.schedule, kind: "cron", cron: "0 9 *" } }).schedule, "Use five cron fields, like 0 9 * * 1.");
  assert.deepEqual(validateDraft({ ...weekly, type: "research", project_dir: "", schedule: { ...weekly.schedule, kind: "once" } }), {});
  assert.deepEqual(validateDraft({ ...weekly, type: "develop", project_dir: "", schedule: { ...weekly.schedule, kind: "once" } }), {});

  const request = draftToRequest({ ...weekly, title: "", prompt: "  Keep the docs site building. \nDetails here", schedule: { ...weekly.schedule, weekdays: ["friday", "monday"] }, criteria: [{ description: " Links resolve " }, { description: " " }] });
  assert.equal(request.title, "Keep the docs site building");
  assert.deepEqual(request.schedule, { kind: "weekly", weekdays: ["monday", "friday"], local_time: "09:00", timezone: "America/New_York" });
  assert.deepEqual(request.acceptance_criteria, [{ description: "Links resolve", authored_by: "user" }]);

  const task = { id: "t", type: "maintain", title: "Docs", prompt: "Keep docs building.", project_dir: "/p", schedule: { kind: "daily", local_time: "08:00", timezone: "UTC" }, acceptance_criteria: [{ id: "c1", description: "Builds", authored_by: "rem_recommended" }] };
  assert.deepEqual(draftToRequest(taskToDraft(task), task), {});
  const retimed = taskToDraft(task);
  retimed.schedule.local_time = "09:30";
  const patch = draftToRequest(retimed, task);
  assert.deepEqual(Object.keys(patch), ["schedule"]);
  assert.equal(changesActiveWork(patch), false);
  assert.equal(changesActiveWork(draftToRequest({ ...taskToDraft(task), prompt: "Keep docs and examples building." }, task)), true);
  assert.equal(draftTitle({ title: "", prompt: "x".repeat(80) }).length, 58);
});

test("picking another Rem as a task's owner is an edit of rem_id alone, and the default Rem is rem", () => {
  const task = { id: "t", type: "maintain", title: "Docs", prompt: "Keep docs building.", project_dir: "/p", schedule: { kind: "daily", local_time: "08:00", timezone: "UTC" }, acceptance_criteria: [], rem_id: "cody-1a2b" };
  assert.equal(taskToDraft(task).rem_id, "cody-1a2b");
  assert.deepEqual(draftToRequest(taskToDraft(task), task), {});
  assert.deepEqual(draftToRequest({ ...taskToDraft(task), rem_id: "rem" }, task), { rem_id: "rem" });
  // A task without rem_id is the default Rem's; giving it to Cody sends Cody's id.
  const mine = { ...task, rem_id: undefined };
  assert.equal(taskToDraft(mine).rem_id, "rem");
  assert.deepEqual(draftToRequest({ ...taskToDraft(mine), rem_id: "cody-1a2b" }, mine), { rem_id: "cody-1a2b" });
  assert.equal(changesActiveWork({ rem_id: "cody-1a2b" }), false);
  // A new task leaves the owner to the Rem that makes it.
  assert.equal("rem_id" in draftToRequest({ ...taskToDraft(mine), rem_id: "cody-1a2b" }), false);
});

test("queued work explains why it is waiting", () => {
  const waiting = { id: "t", active_run: { id: "r", state: "queued", waiting_reason: "Waiting for another task in this project to finish", phase_label: "Checking the work" } };
  assert.equal(taskActivity(waiting, NOW).label, "Waiting for another task in this project to finish");
  assert.equal(workStatus({ task_id: "t", run_id: "r" }, [waiting]).label, "Waiting for another task in this project to finish");
  const running = { id: "t", active_run: { id: "r", state: "verifying", waiting_reason: "stale", phase_label: "Rechecking the work" } };
  assert.equal(taskActivity(running, NOW).label, "Rechecking the work");
  assert.equal(taskActivity({ active_run: { state: "queued" } }, NOW).label, "Waiting to start");
});

test("only the newest message for a run shows live status", () => {
  const work = run => ({ task_id: "t", run_id: run });
  const live = latestWorkMessageIds([
    { id: "queued-a", work: work("a") },
    { id: "ack-a", work: work("a") },
    { id: "plain" },
    { id: "queued-b", work: work("b") },
    { id: "finished-a", work: work("a") },
  ]);
  assert.deepEqual([...live].sort(), ["finished-a", "queued-b"]);
});

test("a task's start card leads to the update its run finished with", () => {
  const work = (run, state) => ({ task_id: "t", run_id: run, ...(state ? { state } : {}) });
  // No update yet: the start card has nowhere to go.
  assert.deepEqual([...taskResultMessageIds([{ id: "queued-a", work: work("a", "queued") }])], []);
  const results = taskResultMessageIds([
    { id: "queued-a", role: "rem", work: work("a", "queued") },
    // A later card for the same run (Rem's own reply about it) isn't the start.
    { id: "ack-a", role: "rem", work: work("a", "executing") },
    { id: "plain", role: "user", body: "Thanks" },
    { id: "sw-b", role: "rem", self_work: { batch: "x" }, work: { ...work("b", "queued"), self_work: "ticket" } },
    { id: "finished-a-1", role: "rem", kind: "task_update", refers_to: "queued-a", work: work("a", "blocked") },
    // The same run fixed and finished later: the newest update is the result.
    { id: "finished-a-2", role: "rem", kind: "task_update", refers_to: "queued-a", work: work("a", "succeeded") },
    // Self-work's update, from before updates replied to their start (no refers_to).
    { id: "finished-b-1", role: "rem", kind: "task_update", work: work("b", "failed") },
    // An update whose run never had a card in this chat leads nowhere.
    { id: "finished-c-1", role: "rem", kind: "task_update", work: work("c", "succeeded") },
  ]);
  assert.deepEqual(Object.fromEntries(results), { "queued-a": "finished-a-2", "sw-b": "finished-b-1" });
  // An update that says the run is still going isn't a result.
  assert.deepEqual([...taskResultMessageIds([{ id: "q", work: work("d") }, { id: "u", kind: "task_update", work: work("d", "repairing") }])], []);
  // An update that replies to a later card of its own run also leads from that card, never from another run's.
  const replied = taskResultMessageIds([
    { id: "q-e", work: work("e") },
    { id: "follow-e", work: work("e") },
    { id: "q-f", work: work("f") },
    { id: "done-e", kind: "task_update", refers_to: "follow-e", work: work("e", "succeeded") },
    { id: "done-f", kind: "task_update", refers_to: "q-e", work: work("f", "succeeded") },
  ]);
  assert.deepEqual(Object.fromEntries(replied), { "q-e": "done-e", "follow-e": "done-e", "q-f": "done-f" });
});

test("check counts separate failures from checks that never ran", () => {
  const criteria = results => results.map((result, index) => ({ id: String(index), result }));
  assert.equal(criteriaSummary([]), "");
  assert.equal(criteriaSummary(criteria(["unknown", "unknown", "unknown", "unknown", "unknown"])), "5 checks not run yet");
  assert.equal(criteriaSummary(criteria(["unknown"])), "Not checked yet");
  assert.equal(criteriaSummary(criteria(["pass", "pass"])), "2 of 2 checks passed");
  assert.equal(criteriaSummary(criteria(["pass", "fail", "unknown"])), "1 of 3 passed, 1 failed, 1 not checked");
  assert.equal(criteriaSummary(criteria(["fail", "fail"])), "0 of 2 passed, 2 failed");
  // A reviewed check the review couldn't confirm is unresolved, not unchecked.
  assert.equal(criteriaSummary([{ id: "a", result: "pass" }, { id: "b", result: "unknown", evidence: "Not accepted: no receipts." }]), "1 of 2 passed, 1 unresolved");
  assert.equal(criteriaSummary([null, "x"]), "");
});

test("check groups list each failed or unresolved check with its reason", () => {
  const groups = checkGroups([
    { id: "a", description: "Tests pass", result: "fail", evidence: "`test_export` failed: **3** rows missing." },
    { id: "b", description: "Docs updated", result: "unknown", evidence: "Not accepted: no project check receipts. Looked fine." },
    { id: "c", description: "Lint clean", result: "pass", evidence: "ruff passed." },
    { id: "d", description: "Not reviewed", result: "unknown" },
    { id: "e", result: "fail" },
    null,
  ]);
  const view = list => list.map(item => [item.key, item.title, item.reason]);
  assert.deepEqual(view(groups.failed), [["a", "Tests pass", "test_export failed: 3 rows missing."], ["e", "Check 5", ""]]);
  assert.deepEqual(view(groups.unresolved), [["b", "Docs updated", "Not accepted: no project check receipts. Looked fine."]]);
  assert.deepEqual(view(groups.passed), [["c", "Lint clean", "ruff passed."]]);
  assert.deepEqual(view(groups.unchecked), [["d", "Not reviewed", ""]]);
  assert.equal(groups.reviewed, true);
});

test("check groups stay quiet until a review looked at a check", () => {
  for (const criteria of [undefined, null, [], [{ id: "a", result: "unknown" }, { id: "b", result: "unknown", evidence: "  " }]]) {
    const groups = checkGroups(criteria);
    assert.equal(groups.reviewed, false);
    assert.equal(groups.failed.length + groups.unresolved.length + groups.passed.length, 0);
  }
  // An older backend sends no descriptions or IDs: checks are numbered.
  assert.deepEqual(checkGroups([{ result: "pass" }, { result: "fail", evidence: "Broke." }]).failed.map(item => [item.key, item.title]), [["check-1", "Check 2"]]);
});

test("review notes read as the finding with its severity, axis and file", () => {
  const notes = reviewNotes([
    { axis: "standards", severity: "note", file: "src/app.py", explanation: "Name the **helper** for what it returns." },
    { axis: "spec", severity: "should_fix", file: "", explanation: "Mention the limit in the docs." },
    { axis: "spec", severity: "note", explanation: "  " },
    null,
  ]);
  assert.deepEqual(notes.map(item => [item.title, item.reason]), [
    ["Name the helper for what it returns.", "Note · standards · src/app.py"],
    ["Mention the limit in the docs.", "Should fix · task"],
  ]);
  for (const empty of [undefined, null, "x", []]) assert.deepEqual(reviewNotes(empty), []);
});

test("one-line recaps stay fast on long replies full of unclosed markup", () => {
  // Unbounded patterns rescanned to the end from every "[" or "**", so these took
  // two to three seconds each and froze the task list while it rendered.
  for (const text of ["[".repeat(50_000), "**a ".repeat(25_000), `[${"x".repeat(60_000)}`, `**${"y ".repeat(40_000)}`]) {
    // CPU time, so other work on a busy computer doesn't count.
    const started = process.cpuUsage();
    plainMarkdown(text);
    const { user, system } = process.cpuUsage(started);
    assert.ok(user + system < 400_000, `took ${Math.round((user + system) / 1000)} ms of CPU`);
  }
  assert.equal(plainMarkdown(`**${"word ".repeat(20)}done** and [${"label ".repeat(30)}](https://example.com)`), `${"word ".repeat(20)}done and ${"label ".repeat(30)}`);
});

test("one-line recaps show Rem's link labels instead of Markdown", () => {
  const report = "/home/me/Projects/second-brain/reports/rem/Reports/Raticode/launch plan.html";
  assert.equal(plainMarkdown(`The [cited report](<${report}>) covers it.`), "The cited report covers it.");
  assert.equal(plainMarkdown("Uses **Claude Code with `opus` at high effort** and *one* setting."), "Uses Claude Code with opus at high effort and one setting.");
  assert.equal(plainMarkdown("[Cat](https://en.wikipedia.org/wiki/Cat_(disambiguation)) ![A cat](https://x/c.jpg) <https://example.com>"), "Cat A cat https://example.com");
  assert.equal(plainMarkdown("2*3*4 keeps snake_case_names and [notes](notes.md \"Notes\")"), "2*3*4 keeps snake_case_names and notes");
  // Shortening never cuts a link in half, because the markup goes first.
  const recap = taskRecap(`${"Checked the build. ".repeat(14)}[Download the APK](</home/me/Raticode Mobile/apks/app.apk>) is ready.`);
  assert.ok(recap.length <= 320);
  assert.doesNotMatch(recap, /\]\(|<\/home/);
  const blocked = { id: "t", title: "Audit", last_run: { id: "r", state: "blocked", summary_short: `Saved the [audit](<${report}>) but \`npm test\` failed.` } };
  assert.equal(taskActivity(blocked).label, "Saved the audit but npm test failed.");
  const before = { ...blocked, active_run: { id: "r", state: "executing" }, last_run: { id: "r", state: "executing" } };
  assert.equal(finishedRunNotifications([before], [blocked])[0].body, "Saved the audit but npm test failed.");
});

test("only runs seen working before notify when they finish", () => {
  const running = { id: "t1", title: "Digest", active_run: { id: "r1", state: "verifying" }, last_run: { id: "r1", state: "verifying" } };
  const done = { id: "t1", title: "Digest", active_run: null, last_run: { id: "r1", state: "succeeded", summary_short: "Saved today's digest." } };
  const stuck = { id: "t2", title: "Assess Rem", active_run: null, last_run: { id: "r2", state: "blocked", needs_user: false, summary_short: "The save tool was refused." } };
  const stuckBefore = { ...stuck, active_run: { id: "r2", state: "executing" }, last_run: { id: "r2", state: "executing" } };
  assert.deepEqual(finishedRunNotifications(null, [done]), []);
  assert.deepEqual(finishedRunNotifications([done], [done]), []);
  assert.deepEqual(finishedRunNotifications([running, stuckBefore], [done, stuck]), [
    { tag: "rem-run-r1", kind: "run", taskId: "t1", title: "Done: Digest", body: "Saved today's digest." },
    { tag: "rem-run-r2", kind: "run", taskId: "t2", title: "Couldn't finish: Assess Rem", body: "The save tool was refused." },
  ]);
  const cancelled = { ...done, last_run: { id: "r1", state: "cancelled" } };
  assert.deepEqual(finishedRunNotifications([running], [cancelled]), []);
  const waiting = { ...running, active_run: { id: "r1", state: "queued", waiting_reason: "Waiting for the 03:00 run before checking again" }, last_run: { id: "r1", state: "queued" } };
  assert.deepEqual(finishedRunNotifications([running], [waiting]), []);
});

test("runs one self-work round started share one notice, while the user's own runs keep theirs", () => {
  const task = (id, run) => ({ id: `t-${id}`, title: `Ticket ${id}`, active_run: null, last_run: { id, ...run } });
  const working = (id, self_work) => ({ ...task(id, { state: "executing", self_work }), active_run: { id, state: "executing", self_work } });
  const round = Array.from({ length: 20 }, (_, index) => `sw-${index}`);
  const mine = { kind: "ticket", origin: "user", batch: "round-a" };
  const before = [...round.map(id => working(id, { kind: "ticket", origin: "self_work", batch: "round-a" })), working("user-run", mine), working("plain", undefined)];
  const after = [
    ...round.map((id, index) => task(id, { state: index < 18 ? "succeeded" : "failed", summary_short: "Secret words", self_work: { kind: "ticket", origin: "self_work", batch: "round-a" } })),
    task("user-run", { state: "succeeded", summary_short: "Mine", self_work: mine }),
    task("plain", { state: "succeeded", summary_short: "Asked for" }),
  ];
  assert.deepEqual(finishedRunNotifications(before, after), [
    { tag: "self-work-round-round-a-ended", kind: "self-work round", taskId: "t-sw-0", title: "20 self-work tasks ended", body: "Done: 18 · Didn't finish: 2" },
    { tag: "rem-run-user-run", kind: "run", taskId: "t-user-run", title: "Done: Ticket user-run", body: "Mine" },
    { tag: "rem-run-plain", kind: "run", taskId: "t-plain", title: "Done: Ticket plain", body: "Asked for" },
  ]);

  // A run from before runs kept their round reads it from its chat card; one alone
  // keeps its own wording under the round's tag. Rounds the poll can't tell share one.
  const research = { kind: "research", target: "/p" };
  const cards = [{ id: "queued-old", work: { run_id: "old" }, self_work: { kind: "research", batch: "round-b" } }];
  assert.deepEqual(finishedRunNotifications([working("old", research)], [task("old", { state: "succeeded", summary_short: "Saved.", self_work: research })], cards), [
    { tag: "self-work-round-round-b-ended", kind: "self-work round", taskId: "t-old", title: "Done: Ticket old", body: "Saved." },
  ]);
  const unknown = finishedRunNotifications([working("u1", research), working("u2", research)], [task("u1", { state: "succeeded", self_work: research }), task("u2", { state: "succeeded", self_work: research })]);
  assert.equal(unknown.length, 1);
  assert.equal(unknown[0].tag, "self-work-round-run-u1-ended");
});

test("Rem's new chat cards notify once per self-work round, and its newest own reply once", () => {
  const card = (id, batch) => ({ id, role: "rem", body: "Started REM-1 from my To do while you were away.", self_work: { kind: "ticket", batch } });
  const previous = [{ id: "old", role: "rem", body: "Earlier" }];
  const messages = [...previous, card("c1", "round-a"), card("c2", "round-a"), card("c3", "round-b"), { id: "r1", role: "rem", body: "Yes" }, { id: "r2", role: "rem", body: "Also" }, { id: "u", role: "rem", kind: "task_update", body: "Done" }];
  assert.deepEqual(remReplyNotices(previous, messages), [
    { kind: "self-work round", title: "Rem started work", tag: "self-work-round-round-a-started", messageId: "c1" },
    { kind: "self-work round", title: "Rem started work", tag: "self-work-round-round-b-started", messageId: "c3" },
    { kind: "reply", title: "Rem replied", tag: "rem-reply-r2", messageId: "r2" },
  ]);
  assert.deepEqual(remReplyNotices(null, messages), []);
  // A card for a ticket the user moved to In progress is an ordinary reply, even in a round.
  const moved = { ...card("m1", "round-a"), self_work: { kind: "ticket", batch: "round-a", origin: "user" } };
  assert.deepEqual(remReplyNotices(previous, [...previous, moved]), [{ kind: "reply", title: "Rem replied", tag: "rem-reply-m1", messageId: "m1" }]);
});

test("a card whose run left the task list shows the state chat last served, not its first snapshot", () => {
  // The desktop serves each card with its run's current state and step.
  const done = workStatus({ task_id: "gone", run_id: "r", state: "succeeded", step: "report" }, []);
  assert.equal(done.state, "succeeded");
  assert.equal(done.label, "Done");
  // A listed run's own step wins over the card's.
  const tasks = [{ id: "t", active_run: { id: "r", state: "queued", step: "check", resume_review: true } }];
  assert.equal(workStatus({ task_id: "t", run_id: "r", state: "queued", step: "plan" }, tasks).step, "check");
});

test("a task waiting for others reads as coming up, and a held one needs the user", () => {
  const waiting = { id: "fix", title: "Fix", state: "enabled", schedule: { kind: "once" }, active_run: null, last_run: null,
    dependency: { state: "waiting", reason: "Waiting for “Audit” to finish", prerequisites: [{ task_id: "audit", title: "Audit", state: "waiting", run_state: "executing", retryable: false }] } };
  const activity = taskActivity(waiting, NOW);
  assert.equal(activity.kind, "waiting");
  assert.equal(activity.label, "Waiting for “Audit” to finish");
  assert.deepEqual(groupTasks([waiting], NOW).map(group => [group.id, group.items.length]), [["scheduled", 1]]);
  assert.equal(prerequisites(waiting)[0].label, "Running");

  const held = { ...waiting, dependency: { state: "held", reason: "On hold: “Audit” was blocked. Retry it, or start this task now.",
    prerequisites: [{ task_id: "audit", title: "Audit", state: "held", reason: "“Audit” was blocked", run_state: "blocked", retryable: true }] } };
  const attention = taskActivity(held, NOW);
  assert.equal(attention.kind, "attention");
  assert.equal(attention.held, true);
  assert.match(attention.label, /^On hold/);
  assert.equal(needsYouCount([held], NOW), 1);
  assert.deepEqual(groupTasks([held], NOW).map(group => group.label), ["Needs you"]);
  assert.equal(prerequisites(held)[0].label, "Needs you");
  assert.equal(prerequisites({ dependency: { prerequisites: [{ task_id: "x", title: "X", state: "held", reason: "“X” was deleted" }] } })[0].label, "“X” was deleted");
  assert.equal(prerequisites(held)[0].tone, "attention");
  // Paused waiting tasks read as paused, and a met condition is about to start.
  assert.equal(taskActivity({ ...held, state: "paused" }, NOW).kind, "paused");
  assert.equal(taskActivity({ ...waiting, dependency: { state: "met", prerequisites: [] } }, NOW).label, "Starting soon");
});

test("a held card in chat follows its task until the task runs", () => {
  const work = { task_id: "fix", run_id: "", thread_id: "", title: "Fix", type: "develop", state: "held", needs_user: true };
  const held = { id: "fix", title: "Fix", dependency: { state: "held", prerequisites: [] } };
  assert.equal(workStatus(work, [held]).label, "On hold");
  assert.equal(workStatus(work, [{ ...held, state: "paused" }]).label, "Paused");
  assert.equal(workStatus(work, [{ ...held, dependency: { state: "met" } }]).label, "Starting soon");
  assert.equal(workStatus(work, [{ ...held, dependency: { state: "waiting", prerequisites: [] } }]).label, "Waiting for another task");
  const started = { id: "fix", title: "Fix", active_run: { id: "r1", state: "executing", thread_id: "t1" }, last_run: null };
  const status = workStatus(work, [started]);
  assert.equal(status.state, "executing");
  assert.equal(status.threadId, "t1");
});

test("cards written before the first run keep the server's result when the task leaves the list", () => {
  const card = { task_id: "bell", run_id: "", thread_id: "", title: "Add the notification bell" };
  const deleted = workStatus({ ...card, state: "deleted" }, []);
  assert.equal(deleted.label, "Deleted");
  assert.equal(deleted.active, false);
  assert.equal(workStatus({ ...card, state: "succeeded", step: "report" }, []).label, "Done");
});

test("start after is part of new one-time tasks and only sent when it changes", () => {
  const draft = { ...newTaskDraft({ timezone: "UTC" }), prompt: "Fix it", after: ["audit"] };
  assert.deepEqual(draftToRequest(draft).after, ["audit"]);
  assert.equal(startsWhen(draft, true), "Starts by itself once every task above finishes successfully.");
  assert.equal(startsWhen({ ...draft, after: [] }, true), "Starts as soon as you save.");
  // An empty field is left out of new tasks; repeating tasks never wait.
  assert.equal("after" in draftToRequest({ ...draft, after: [] }), false);
  assert.equal("after" in draftToRequest({ ...draft, schedule: { kind: "daily", local_time: "09:00", timezone: "UTC" } }), false);

  const task = { id: "fix", title: "Fix it", type: "research", prompt: "Fix it", schedule: { kind: "once", timezone: "UTC" }, acceptance_criteria: [], revision: 2, after: ["audit"] };
  assert.deepEqual(draftToRequest(taskToDraft(task), task), {});
  assert.deepEqual(draftToRequest({ ...taskToDraft(task), after: [] }, task), { after: [] });
  // Tasks saved before this feature have no after; editing them never sends one.
  const old = { ...task, after: undefined };
  assert.deepEqual(draftToRequest({ ...taskToDraft(old), prompt: "Fix it now" }, old), { prompt: "Fix it now" });

  assert.equal(afterEditable(null, draft), true);
  assert.equal(afterEditable(task, taskToDraft(task)), true);
  assert.equal(afterEditable({ ...task, after_started: { how: "prerequisites" } }, taskToDraft(task)), false);
  assert.equal(afterEditable({ ...task, last_run: { id: "r", state: "succeeded" } }, taskToDraft(task)), false);
  assert.equal(afterEditable(null, { ...draft, schedule: { kind: "weekly" } }), false);
  assert.deepEqual(afterChoices([task, { id: "audit", title: "Audit" }, { id: "gone", title: "Gone", deleted_at: "x" }], task), [{ id: "audit", title: "Audit" }]);
});

test("a hold card stays live until a card for the task's run follows it", () => {
  const held = { id: "h", work: { task_id: "fix", run_id: "", state: "held" } };
  const other = { id: "o", work: { task_id: "audit", run_id: "r0" } };
  assert.deepEqual([...latestWorkMessageIds([held, other])].sort(), ["h", "o"]);
  const started = { id: "s", work: { task_id: "fix", run_id: "r1" } };
  assert.deepEqual([...latestWorkMessageIds([held, other, started])].sort(), ["o", "s"]);
});

test("a paused run reads as paused, by you or to make way for your work, with the right controls", async () => {
  const { runControls, pausedBy, runState, PAUSED_FOR_YOU } = await import("./remHome.js");
  const paused = { id: "r1", state: "paused", paused_by: "user", finished_at: null };
  const task = { id: "t", title: "Audit", state: "enabled", active_run: null, last_run: paused };
  const activity = taskActivity(task, NOW);
  assert.equal(activity.kind, "paused");
  assert.equal(activity.label, "Paused");
  assert.equal(groupTasks([task], NOW)[0].id, "paused");
  assert.deepEqual(runControls(task), { resume: "r1" });
  const yielded = { ...task, last_run: { ...paused, paused_by: "priority" } };
  assert.equal(taskActivity(yielded, NOW).label, PAUSED_FOR_YOU);
  assert.equal(pausedBy(yielded.last_run), "priority");
  assert.equal(runState("paused", false, "priority").label, PAUSED_FOR_YOU);
  // A run going can be paused; one stopping can't; a paused schedule says so plainly.
  assert.deepEqual(runControls({ active_run: { id: "r2", state: "executing" } }), { pause: "r2" });
  assert.deepEqual(runControls({ active_run: { id: "r2", state: "cancelling" } }), {});
  assert.equal(taskActivity({ ...task, state: "paused", last_run: null }, NOW).label, "Schedule paused");
  // A chat card follows the run, and an older card without the run uses its own field.
  const card = workStatus({ task_id: "t", run_id: "r1", state: "queued" }, [yielded]);
  assert.equal(card.state, "paused");
  assert.equal(card.label, PAUSED_FOR_YOU);
  assert.equal(card.pausedBy, "priority");
  assert.equal(workStatus({ task_id: "gone", run_id: "x", state: "paused", paused_by: "user" }, []).label, "Paused");
});

test("start conditions other than tasks read as plain waits that can't be opened or retried", () => {
  const task = { id: "fix", title: "Fix", state: "enabled", schedule: { kind: "once" }, active_run: null, last_run: null,
    dependency: { state: "waiting", reason: "Waiting for 1 running task to finish and until 7:00 AM Fri (Asia/Irkutsk)", prerequisites: [
      { kind: "run", task_id: "audit", run_id: "r1", title: "Audit", state: "waiting", reason: "Waiting for “Audit” (running when you asked) to finish", retryable: false },
      { kind: "time", task_id: "", title: "7:00 AM Fri (Asia/Irkutsk)", state: "waiting", reason: "Waiting until 7:00 AM Fri (Asia/Irkutsk)", retryable: false },
      { kind: "self_work", task_id: "", title: "Self-work window", state: "met", retryable: false },
      { kind: "idle", task_id: "", title: "Nothing else running", state: "waiting", retryable: true },
      { task_id: "old", title: "Old", state: "held", reason: "“Old” failed", run_state: "failed", retryable: true },
    ] } };
  const items = prerequisites(task);
  assert.deepEqual(items.map(item => [item.kind, item.label, item.opens, item.retryable]), [
    ["run", "Running", true, false],
    ["time", "Waiting", false, false],
    ["self_work", "Ended", false, false],
    ["idle", "Waiting", false, false],
    ["task", "Didn't finish", true, true],
  ]);
  assert.equal(new Set(items.map(item => item.key)).size, items.length, "rows have their own keys even without a task");
  assert.equal(taskActivity(task, NOW).label, "Waiting for 1 running task to finish and until 7:00 AM Fri (Asia/Irkutsk)");
  assert.equal(canRetryPrerequisite({ kind: "task", task_id: "", retryable: true }), false);
  assert.equal(canRetryPrerequisite({ task_id: "x", retryable: true }), true);
});

test("the When note lists every start condition Rem set", () => {
  const draft = { ...newTaskDraft({ timezone: "UTC" }), prompt: "Fix it" };
  assert.equal(startsWhen({ ...draft, after_running: "snapshot" }, false), "Starts by itself once the tasks that were running when you asked have ended.");
  assert.equal(startsWhen({ ...draft, after: ["a"], after_running: "idle", after_self_work: true }, false),
    "Starts by itself once every task above finishes successfully, nothing else is running and the self-work window ends.");
  const task = { id: "fix", title: "Fix it", type: "research", prompt: "Fix it", schedule: { kind: "once", timezone: "UTC" }, acceptance_criteria: [], revision: 2, after: [], after_running: "snapshot", after_self_work: true };
  assert.equal(taskToDraft(task).after_running, "snapshot");
  // The form never sends conditions it can't edit.
  assert.deepEqual(draftToRequest(taskToDraft(task), task), {});
});

test("a self-work report lists each task with how it went and opens the task, or its thread once the task is gone", () => {
  const message = { id: "self-work-period-p1", role: "rem", kind: "self_work_report", body: "Done.", self_work_report: { period_id: "p1", items: [
    { task_id: "t1", run_id: "r1", thread_id: "th1", title: "Fix **export**", outcome: "finished" },
    { task_id: "t2", run_id: "r2", thread_id: "th2", title: "Audit", outcome: "blocked" },
    { task_id: "", run_id: "", thread_id: "", title: "Rank backlog", outcome: "mystery" },
  ] } };
  const items = selfWorkReportItems(message, [{ id: "t1" }]);
  assert.deepEqual(items.map(item => [item.title, item.outcome, item.tone, item.taskId, item.threadId]), [
    ["Fix export", "Finished", "success", "t1", ""],
    ["Audit", "Blocked", "attention", "", "th2"],
    ["Rank backlog", "mystery", "neutral", "", ""],
  ]);
  assert.deepEqual(selfWorkReportItems({ ...message, kind: "task_update" }), []);
  assert.deepEqual(selfWorkReportItems({ ...message, self_work_report: undefined }), []);
  assert.equal(selfWorkReportItems(message, [])[0].threadId, "th1", "the last task was removed");
});

test("a self-work report's numbers come as the desktop laid them out, projects apart, and older reports have none", () => {
  const message = { id: "self-work-period-p2", role: "rem", kind: "self_work_report", body: "**Self-work report**: 9:00 AM to 11:00 AM\n- Ran for: 2 hours", self_work_report: {
    headline: "Self-work report: 9:00 AM today (UTC) to 11:00 AM today (UTC)",
    rows: [
      { key: "ran_for", label: "Ran for", value: "2 hours" },
      { key: "success", label: "Success rate", value: "75% (3 of 4)" },
      { key: "project:/w/alpha", label: "alpha", value: "4 tasks · 2 hours", group: "projects" },
      { key: "blank", label: "" },
      null,
    ],
  } };
  assert.deepEqual(selfWorkReportStats(message), {
    title: "Self-work report",
    span: "9:00 AM today (UTC) to 11:00 AM today (UTC)",
    rows: [
      { key: "ran_for", label: "Ran for", value: "2 hours", group: "" },
      { key: "success", label: "Success rate", value: "75% (3 of 4)", group: "" },
    ],
    projects: [{ key: "project:/w/alpha", label: "alpha", value: "4 tasks · 2 hours", group: "projects" }],
  });
  assert.equal(selfWorkReportStats({ ...message, self_work_report: { items: [] } }), null);
  assert.equal(selfWorkReportStats({ ...message, kind: "text" }), null);
});

test("a workflow draft card compares the task's average cost with the test run", () => {
  assert.equal(workflowDraftSummary(null), null);
  assert.equal(workflowDraftSummary({ status: "drafting" }), null);
  const ready = workflowDraftSummary({
    status: "ready", source_title: "Morning digest", workflow_path: "/p/.raticode/digest/workflow.rattish",
    task_cost: { runs: 4, runs_with_cost: 3, average_usd: 0.42 }, test_cost: { cost_usd: 0.004, model_calls: 1 },
  });
  assert.equal(ready.title, "Workflow draft ready");
  assert.equal(ready.costs.task, "$0.42 a run on average (3 of its last 4 runs)");
  assert.equal(ready.costs.workflow, "$0.004 for its test run");
  assert.equal(ready.saving, "About $0.42 less per run with the workflow.");
  assert.equal(ready.canSwitch, true);
  assert.equal(ready.switched, false);
  const free = workflowDraftSummary({ status: "ready", task_cost: { runs: 2, runs_with_cost: 0, average_usd: null }, test_cost: { cost_usd: 0, model_calls: 0 }, switch: { active: true } });
  assert.equal(free.costs.task, "Unknown: its provider didn't report what its runs cost");
  assert.equal(free.costs.workflow, "$0.00 for its test run, with no model calls");
  assert.equal(free.saving, "");
  assert.equal(free.switched, true);
  assert.equal(workflowDraftSummary({ status: "ready", task_cost: { runs: 2, runs_with_cost: 2, average_usd: 0.1 } }).costs.workflow, "Not tested yet");
  const skipped = workflowDraftSummary({ status: "not_worth_it", reason: "Every run picks new sources.", source_title: "Research" });
  assert.equal(skipped.title, "Switching won't save much");
  assert.deepEqual(skipped.lines, ["Every run picks new sources.", "“Research” needs judgment every run, so it keeps running as a Rem task."]);
  assert.equal(usdText(1.5), "$1.50");
  assert.equal(usdText(null), "");
});

test("Dismiss all clears updates and keeps questions, holds and other work", () => {
  const update = (id, state, extra = {}) => ({ id, last_run: { id: `run-${id}`, state, needs_user: false, ...extra } });
  const tasks = [
    update("failed", "failed"),
    update("blocked", "blocked"),
    update("unclear", "outcome_unknown", { needs_user: undefined }),
    update("question", "blocked", { needs_user: true }),
    update("seen", "failed", { acknowledged: true }),
    update("done", "succeeded"),
    { ...update("running", "failed"), active_run: { id: "now", state: "executing" } },
    { id: "held", dependency: { state: "held", reason: "Audit failed" } },
    { ...update("deleted", "failed"), deleted_at: "2026-11-16T00:00:00Z" },
  ];
  assert.deepEqual(dismissibleUpdates(tasks, NOW).map(task => task.id), ["failed", "blocked", "unclear"]);
  // Everything it leaves in the Needs you group still needs the user.
  const left = tasks.map(task => (dismissibleUpdates([task], NOW).length ? { ...task, last_run: { ...task.last_run, acknowledged: true } } : task));
  const attention = groupTasks(left, NOW).find(group => group.id === "attention");
  assert.deepEqual(attention.items.map(item => item.task.id), ["question", "held"]);
  assert.equal(attention.label, "Needs you");
  assert.deepEqual(dismissibleUpdates([], NOW), []);
});
