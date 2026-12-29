// Presentation helpers for the Rem home: one conversation plus Rem's task list.
// The backend owns task authority, scheduling and completion; these helpers only
// describe server state in plain words and shape editor drafts into requests.

import { selfWorkRoundTag } from "./backgroundNotices.js";
import { clockTime, localTimeZone, longDate, shortDate, timeAgo, weekdayName } from "./timeText.js";
import { plural } from "./numbers.js";
import { andList } from "./listText.js";

export const TASK_TYPES = Object.freeze({
  research: { label: "Research", blurb: "Reads and searches the web, then saves a report." },
  maintain: { label: "Maintain", blurb: "Keeps a project working. Can edit that project." },
  develop: { label: "Develop", blurb: "Builds something new in a project." },
  operations: { label: "Errand", blurb: "Does one thing in Raticode for you." },
  reminder: { label: "Reminder", blurb: "Reminds you at the right time." },
});
// The three types offered when people create a task; Rem may add the others.
export const CREATABLE_TYPES = ["research", "maintain", "develop"];

export const WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"];
const WEEKDAY_SHORT = { monday: "Mon", tuesday: "Tue", wednesday: "Wed", thursday: "Thu", friday: "Fri", saturday: "Sat", sunday: "Sun" };
const WEEKDAY_LONG = { monday: "Monday", tuesday: "Tuesday", wednesday: "Wednesday", thursday: "Thursday", friday: "Friday", saturday: "Saturday", sunday: "Sunday" };
export const weekdayShort = day => WEEKDAY_SHORT[day] || day;

// Run states from the backend contract, phrased the way Rem would say them.
export const RUN_STATES = Object.freeze({
  queued: { label: "Waiting to start", tone: "neutral", active: true, spinning: false },
  executing: { label: "Working", tone: "active", active: true, spinning: true },
  verifying: { label: "Checking the work", tone: "active", active: true, spinning: true },
  repairing: { label: "Fixing what the check found", tone: "active", active: true, spinning: true },
  cancelling: { label: "Stopping", tone: "neutral", active: true, spinning: true },
  blocked: { label: "Needs you", tone: "attention", active: false, spinning: false },
  outcome_unknown: { label: "Result unclear", tone: "attention", active: false, spinning: false },
  failed: { label: "Didn't finish", tone: "danger", active: false, spinning: false },
  cancelled: { label: "Stopped", tone: "neutral", active: false, spinning: false },
  succeeded: { label: "Done", tone: "success", active: false, spinning: false },
  // Neither running nor finished: kept with its thread and worktree until it is resumed.
  paused: { label: "Paused", tone: "neutral", active: false, spinning: false },
  // Not run states: a task card for a task that waits for other tasks (task.dependency).
  waiting: { label: "Waiting for another task", tone: "neutral", active: false, spinning: false },
  held: { label: "On hold", tone: "attention", active: false, spinning: false },
  deleted: { label: "Deleted", tone: "neutral", active: false, spinning: false },
});
export const runState = (state, needsUser, pausedBy) => state === "blocked" && needsUser === false
  ? { ...RUN_STATES.blocked, label: "Couldn't finish", tone: "danger" }
  : state === "paused" && pausedBy === "priority"
    ? { ...RUN_STATES.paused, label: PAUSED_FOR_YOU }
    : RUN_STATES[state] || { label: "Status unavailable", tone: "neutral", active: false, spinning: false };
// Self-work that made way for the user's own work; it resumes on its own afterwards.
export const PAUSED_FOR_YOU = "Paused for your work";

// Who paused a run: "user", "priority" (self-work making way for the user), or "" if it isn't.
export const pausedBy = run => run?.state !== "paused" ? "" : (run.paused_by || run.paused?.by) === "priority" ? "priority" : "user";

// What a task's controls can do with its current run: pause one that is going or waiting,
// resume one that is paused. Stopping stays separate.
export function runControls(task) {
  const active = task?.active_run;
  const last = task?.last_run;
  if (active && runState(active.state).active && active.state !== "cancelling") return { pause: active.id };
  if (last?.state === "paused") return { resume: last.id };
  return {};
}

// A worker that parked itself while it waits for something outside Raticode, such as a
// CI run (rem_home_sleep). It holds no worker and wakes in the same thread on its own.
export const runSleep = run => (run?.state === "queued" && run.sleep?.asleep ? run.sleep : null);
function sleepLabel(sleep, now = new Date()) {
  const next = relativeWhen(sleep.until, now);
  return `Sleeping · waiting for ${sleep.waiting_for || "an outside event"}${next ? `, next check ${next}` : ""}`;
}
// "Woke 2 times · 25 min of 12 h wait budget used", for the task sheet.
export function sleepBudget(sleep) {
  const span = minutes => (minutes >= 60 ? `${Math.round(minutes / 6) / 10} h` : `${Math.round(minutes)} min`);
  const wakes = Number(sleep.wakes) || 0;
  const used = (Number(sleep.slept_seconds) || 0) / 60;
  const budget = (Number(sleep.budget_hours) || 12) * 60;
  return `${wakes ? `Woke ${wakes} ${wakes === 1 ? "time" : "times"}` : "First sleep"} · ${span(used)} of ${span(budget)} wait budget used`;
}

// Queued work says why it is waiting; running work names its current phase.
const activeLabel = run => (run?.state === "queued" && run.waiting_reason) || run?.phase_label || "";

// One task card state, derived from the task and its runs. Task state and run
// state stay separate on the server; the card only needs a single summary.
export function taskActivity(task, now = new Date()) {
  const run = task?.active_run;
  if (run && runState(run.state).active) {
    const sleep = runSleep(run);
    if (sleep) return { kind: "queued", sleeping: true, label: sleepLabel(sleep, now), spinning: false, tone: "neutral" };
    const info = runState(run.state);
    return { kind: run.state === "queued" ? "queued" : "running", label: activeLabel(run) || info.label, spinning: info.spinning, tone: info.tone };
  }
  // A task that starts after other tasks: waiting, or held because one of them didn't succeed.
  const dependency = task?.dependency;
  if (dependency && task.state !== "paused") {
    if (dependency.state === "held") return { kind: "attention", label: dependency.reason || RUN_STATES.held.label, spinning: false, tone: "attention", held: true };
    return { kind: "waiting", label: dependency.state === "met" ? "Starting soon" : dependency.reason || RUN_STATES.waiting.label, spinning: false, tone: "neutral" };
  }
  const last = task?.last_run;
  if (last && ["blocked", "outcome_unknown", "failed"].includes(last.state) && !last.acknowledged) {
    const info = runState(last.state, last.needs_user);
    return { kind: "attention", label: plainMarkdown(last.summary_short) || info.label, spinning: false, tone: info.tone };
  }
  if (last?.state === "paused") {
    const by = pausedBy(last);
    return { kind: "paused", label: by === "priority" ? PAUSED_FOR_YOU : "Paused", spinning: false, tone: "neutral", pausedRun: true, pausedBy: by };
  }
  if (task?.state === "paused") return { kind: "paused", label: "Schedule paused", spinning: false, tone: "neutral" };
  if (task?.next_occurrence_at) return { kind: "scheduled", label: `Next ${relativeWhen(task.next_occurrence_at, now)}`, spinning: false, tone: "neutral" };
  if (last?.state === "succeeded") return { kind: "done", label: `Done ${relativeWhen(last.finished_at, now, { past: true })}`, spinning: false, tone: "success" };
  if (last) {
    const info = runState(last.state, last.needs_user);
    return { kind: "done", label: info.label, spinning: false, tone: info.tone };
  }
  return { kind: "idle", label: "Not scheduled", spinning: false, tone: "neutral" };
}

const GROUPS = [
  { id: "now", label: "Working on", kinds: ["running", "queued"] },
  { id: "attention", label: "Needs you", kinds: ["attention"] },
  { id: "scheduled", label: "Coming up", kinds: ["waiting", "scheduled", "idle"] },
  { id: "paused", label: "Paused", kinds: ["paused"] },
  { id: "done", label: "Done", kinds: ["done"] },
];
export function groupTasks(tasks = [], now = new Date()) {
  const kinds = new Map(GROUPS.flatMap(group => group.kinds.map(kind => [kind, group.id])));
  const grouped = new Map(GROUPS.map(group => [group.id, []]));
  // Each task's state and sort key are worked out once: Done alone can hold hundreds.
  for (const task of tasks) {
    if (task.deleted_at) continue;
    const activity = taskActivity(task, now);
    const id = kinds.get(activity.kind);
    grouped.get(id)?.push({ item: { task, activity }, key: sortKey({ task }, id) });
  }
  return GROUPS.map(group => {
    const items = grouped.get(group.id).sort((a, b) => a.key.localeCompare(b.key)).map(entry => entry.item);
    return { ...group, label: group.id === "attention" && items.every(item => item.task.last_run?.needs_user === false) ? "Updates" : group.label, items };
  }).filter(group => group.items.length);
}
// Done lists tasks that finished within the last week, newest first, DONE_PAGE rows at a
// time; older ones and those the user archived are in Archived tasks (rem_task_archive).
export const DONE_PAGE = 50;
const DONE_FOR_MS = 7 * 86400000;
// Whether an archived task can move back to Done: the user archived it and it finished
// within the last week. An older one would stay in Archived tasks.
export function canMoveBackToDone(task, now = new Date()) {
  if (task?.archived_by !== "user") return false;
  const ended = Date.parse(task.last_run?.finished_at || "");
  return Number.isNaN(ended) || now - ended < DONE_FOR_MS;
}
// What Dismiss all clears: tasks whose last run stopped, failed or ended unclear and
// wasn't dismissed. A run still waiting for the user's answer and a task on hold stay,
// as the backend's rem_home_store.attention decides.
export function dismissibleUpdates(tasks = [], now = new Date()) {
  return tasks.filter(task => {
    if (task.deleted_at) return false;
    const activity = taskActivity(task, now);
    return activity.kind === "attention" && !activity.held && task.last_run?.needs_user !== true;
  });
}
function sortKey({ task }, group) {
  if (group === "scheduled") return task.next_occurrence_at || "9999";
  if (group === "done") return invertIso(task.last_run?.finished_at);
  return invertIso(task.active_run?.started_at || task.last_run?.finished_at || task.updated_at);
}
// Newest first while comparing strings.
const invertIso = iso => (iso ? String(9e15 - Date.parse(iso)).padStart(16, "0") : "9");

// How many tasks need the user: the "2 things need you" behind the side pane's header,
// the badge on Rem's rail button and the one on the app icon, so all three agree.
// A run that stopped with an update only (needs_user false) doesn't count.
export function needsYouCount(tasks = [], now = new Date()) {
  return tasks.filter(task => !task.deleted_at && taskActivity(task, now).kind === "attention" && task.last_run?.needs_user !== false).length;
}
export const needsYouText = count => `${plural(count, "thing needs", "things need")} you`;

// How many things each Rem is working on now, by Rem id: its own tasks with a run going or
// queued to start, as the Working on group counts them. A Rem with none isn't listed. Each
// picture in the Rem strip shows its Rem's number.
export function workingCounts(tasks = [], now = new Date()) {
  const counts = {};
  for (const task of tasks) {
    if (task.deleted_at) continue;
    const kind = taskActivity(task, now).kind;
    if (kind !== "running" && kind !== "queued") continue;
    const id = task.rem_id || "rem";
    counts[id] = (counts[id] || 0) + 1;
  }
  return counts;
}

export function formatClock(value) {
  const match = /^(\d{1,2}):(\d{2})$/.exec(String(value || ""));
  if (!match) return "";
  const hour = Number(match[1]);
  const minute = match[2];
  return `${hour % 12 || 12}${minute === "00" ? "" : `:${minute}`} ${hour < 12 ? "AM" : "PM"}`;
}

// `cronSummary` is a Custom schedule in words from the preview route; "" keeps the expression.
export function describeSchedule(schedule, cronSummary = "") {
  if (!schedule || schedule.kind === "once" || schedule.kind === "now") {
    if (schedule?.at) return `Once, ${relativeWhen(schedule.at)}`;
    return "Once, right away";
  }
  const at = formatClock(schedule.local_time);
  const time = at ? ` at ${at}` : "";
  if (schedule.kind === "daily") return `Every day${time}`;
  if (schedule.kind === "weekly") {
    const days = WEEKDAYS.filter(day => (schedule.weekdays || []).includes(day));
    if (!days.length) return `Weekly${time}`;
    if (days.length === 7) return `Every day${time}`;
    if (days.length === 5 && !days.includes("saturday") && !days.includes("sunday")) return `Weekdays${time}`;
    if (days.length === 2 && days.includes("saturday") && days.includes("sunday")) return `Weekends${time}`;
    if (days.length === 1) return `Every ${WEEKDAY_LONG[days[0]]}${time}`;
    return `${andList(days.map(day => WEEKDAY_SHORT[day]))}${time}`;
  }
  if (schedule.kind === "interval") {
    const minutes = Number(schedule.every_minutes) || 0;
    if (minutes && minutes % 1440 === 0) return minutes === 1440 ? "Every day" : `Every ${minutes / 1440} days`;
    if (minutes && minutes % 60 === 0) return minutes === 60 ? "Every hour" : `Every ${minutes / 60} hours`;
    if (minutes === 1) return "Every minute";
    return minutes ? `Every ${minutes} minutes` : "On an interval";
  }
  if (schedule.kind === "cron") return cronSummary || (schedule.cron ? `Custom (${schedule.cron})` : "Custom schedule");
  return "Custom schedule";
}

function startOfDay(date) { const copy = new Date(date); copy.setHours(0, 0, 0, 0); return copy; }
const dayDiff = (date, now) => Math.round((startOfDay(date) - startOfDay(now)) / 86400000);

// Short, human time for task cards: "in 20 min", "today 3:00 PM", "tomorrow 9:00 AM", "Mon 9:00 AM".
export function relativeWhen(iso, now = new Date(), { past = false } = {}) {
  const date = new Date(iso);
  if (!iso || Number.isNaN(date.getTime())) return "";
  const minutes = Math.round((date - now) / 60000);
  if (!past && minutes >= 0 && minutes < 60) return minutes <= 1 ? "in a minute" : `in ${minutes} min`;
  if (past && minutes <= 0 && minutes > -60) return timeAgo(date, now);
  const days = dayDiff(date, now);
  if (days === 0) return `today ${clockTime(date)}`;
  if (days === 1) return `tomorrow ${clockTime(date)}`;
  if (days === -1) return `yesterday ${clockTime(date)}`;
  if (days > 1 && days < 7) return `${weekdayName(date)} ${clockTime(date)}`;
  return shortDate(date, { now });
}

function dayLabel(iso, now = new Date()) {
  const date = iso ? new Date(iso) : null;
  if (!date || Number.isNaN(date.getTime())) return "";
  const days = dayDiff(date, now);
  if (days === 0) return "Today";
  if (days === -1) return "Yesterday";
  return longDate(date);
}

// The stamp under each message: the time for today's messages, the day and time for
// older ones, and the full date for hover and screen readers. Null when the date is unusable.
export function messageStamp(iso, now = new Date()) {
  const date = iso ? new Date(iso) : null;
  if (!date || Number.isNaN(date.getTime())) return null;
  const time = clockTime(date);
  const days = dayDiff(date, now);
  const day = days === 0 ? "" : days === -1 ? "Yesterday" : shortDate(date, { now });
  return {
    iso: date.toISOString(),
    label: day ? `${day}, ${time}` : time,
    full: `${longDate(date)}, ${time}`,
  };
}

export function taskMessages(messages = [], taskId) {
  return messages.filter(message => message.work?.task_id === taskId);
}

// Rem writes Markdown. Places that show its text as one plain line keep link
// labels and drop the markup, so a link never shows as "[label](</long/path>)".
// Each pattern caps how far one match may reach. Unbounded, a long reply full of
// unclosed "[" or "**" made every opener rescan to the end, freezing the window
// for seconds (CWE-1333). Real labels and bold runs are far shorter than the caps.
const MARKDOWN_LINK = /(!?)\[([^\]]{0,500})\]\((?:<[^>\n]{0,2000}>|[^()\s]{0,2000}(?:\([^()\s]{0,500}\)[^()\s]{0,500})*)(?:\s+"[^"\n]{0,500}")?\)/g;
export function plainMarkdown(text = "") {
  return String(text ?? "")
    .replace(MARKDOWN_LINK, (_, image, label) => label || (image ? "" : _))
    .replace(/<((?:https?|mailto):[^>\s]+)>/gi, "$1")
    .replace(/`([^`\n]+)`/g, "$1")
    .replace(/(\*\*|__)(?=\S)([^\n]{0,500}?\S)\1/g, "$2")
    .replace(/(^|[^\w*])\*(?=\S)([^*\n]*?\S)\*(?![\w*])/g, "$1$2")
    .replace(/^[ \t]{0,3}#{1,6}[ \t]+/gm, "");
}

export function taskRecap(text = "") {
  text = plainMarkdown(text);
  if (text.length <= 320) return text;
  const short = text.slice(0, 317);
  const sentence = [...short.matchAll(/[.!?](?=\s|$)/g)].at(-1)?.index;
  if (sentence > 40) return short.slice(0, sentence + 1);
  const space = short.lastIndexOf(" ");
  return `${short.slice(0, space > 0 ? space : short.length)}…`;
}

// The live state of work a message refers to, preferring current task data
// over the snapshot stored with the message.
// What a waiting task waits for, as the card and the task sheet list it. Each entry is a
// named task ("task", the default), a run that was going when the user asked ("run"), a
// clock time ("time"), nothing else running ("idle") or the self-work window ending
// ("self_work"). Only entries with a task can be opened, and only named tasks retried.
const CONDITION_MET = Object.freeze({ run: "Finished", time: "Time reached", idle: "Nothing running", self_work: "Ended" });
const prerequisiteKind = item => item?.kind || "task";
export const canRetryPrerequisite = item => Boolean(item?.retryable && item.task_id) && prerequisiteKind(item) === "task";
export function prerequisites(task) {
  return (task?.dependency?.prerequisites || []).map((item, index) => {
    const kind = prerequisiteKind(item);
    const named = kind === "task";
    return {
      ...item,
      kind,
      key: `${kind}-${item.task_id || item.run_id || item.title || ""}-${index}`,
      opens: Boolean(item.task_id) && (named || kind === "run"),
      retryable: canRetryPrerequisite(item),
      label: item.state === "met" ? (named ? "Done" : CONDITION_MET[kind] || "Done")
        : item.state === "held" ? (item.run_state ? runState(item.run_state).label : item.reason || "On hold")
          : kind === "run" ? "Running"
            : !named ? "Waiting"
              : item.run_state && RUN_STATES[item.run_state]?.active ? "Running" : "Not started",
      tone: item.state === "met" ? "success" : item.state === "held" ? "attention" : "neutral",
    };
  });
}

// The tasks a new or waiting task may wait for: one-time or repeating, never itself or deleted.
export function afterChoices(tasks = [], task = null) {
  return tasks.filter(item => !item.deleted_at && item.id !== task?.id).map(item => ({ id: item.id, title: item.title }));
}

// Whether the "Start after" field can change: new one-time tasks, and waiting tasks before they start.
export function afterEditable(task, draft) {
  if ((draft?.schedule?.kind || "once") !== "once" && (draft?.schedule?.kind || "once") !== "now") return false;
  if (!task) return true;
  return !task.after_started && !task.last_run && !task.active_run;
}

export function workStatus(work, tasks = []) {
  if (!work) return null;
  const task = tasks.find(item => item.id === work.task_id);
  // A card without a run follows the task while it waits and when its first run starts.
  const run = !work.run_id ? task?.active_run || task?.last_run || undefined
    : task?.active_run && task.active_run.id === work.run_id ? task.active_run
      : task?.last_run && task.last_run.id === work.run_id ? task.last_run
        : (task?.recent_runs || []).find(item => item.id === work.run_id);
  // The card's own state is the run's as the desktop last served the chat; it covers
  // a run the task list no longer has, such as one of a deleted task.
  const dependency = !work.run_id && !run ? task?.dependency : null;
  let state = run?.state || work.state;
  if (dependency) {
    state = task.state === "paused" ? "paused" : dependency.state === "held" ? "held" : "waiting";
  }
  const status = runState(state, run?.needs_user ?? work.needs_user, run?.paused_by || run?.paused?.by || work.paused_by);
  const sleep = runSleep(run);
  return {
    task,
    run,
    state,
    step: run ? run.step : work.step,
    title: task?.title || work.title || "Task",
    type: task?.type || work.type,
    threadId: run?.thread_id || work.thread_id,
    verificationThreadId: run?.verification_thread_id || work.verification_thread_id,
    criteria: run?.criteria || work.criteria || null,
    // The task the card opens. One the list leaves out (archived, or deleted) still opens:
    // the task sheet reads it, and says so when it is gone.
    taskId: task?.id || work.task_id || "",
    // Paused by you, or by self-work making way for your own work.
    pausedBy: state === "paused" ? (run ? pausedBy(run) : work.paused_by === "priority" ? "priority" : "user") : "",
    ...status,
    label: (state === "waiting" && dependency?.state === "met" && "Starting soon")
      || (sleep && sleepLabel(sleep)) || (status.active && activeLabel(run)) || status.label,
    sleeping: Boolean(sleep),
  };
}

// Rem's chat in rows, the way a Teams channel shows it. A message that replies to another
// joins the replies of its group's root (reply_root, which the desktop works out when the
// message is written: rem_chat_replies), and the group is one row: the root with its
// replies folded under it. The row stands where the group's newest message is, so a group
// someone answers moves down to the end of the chat. [extras] are roots and replies the
// desktop sent from outside the loaded messages, so every group is whole. A message the
// user is still sending joins the group of the message it replies to.
export function replyGroups(messages = [], extras = []) {
  const byId = new Map();
  for (const message of extras) byId.set(message.id, message);
  for (const message of messages) byId.set(message.id, message);
  const groupOf = new Map();
  const members = new Map();
  for (const message of byId.values()) {
    let root = message.reply_root || "";
    if (!root && message.pending && message.refers_to) {
      const target = byId.get(message.refers_to);
      root = target ? target.reply_root || target.id : "";
    }
    if (!root || root === message.id || !byId.has(root)) continue;
    groupOf.set(message.id, root);
    if (!members.has(root)) members.set(root, []);
    members.get(root).push(message);
  }
  // Each summary lists only its own window. Stored positions span pages. Keep
  // summary order for older backends and put unsent replies last.
  for (const [root, replies] of members) {
    const order = new Map((byId.get(root).replies?.ids || []).map((id, index) => [id, index]));
    const rank = message => (order.has(message.id) ? order.get(message.id) : order.size);
    const position = message => message.reply_seq || Infinity;
    replies.sort((a, b) => position(a) - position(b) || rank(a) - rank(b));
  }
  return { byId, groupOf, members };
}

// Rows for the chat: { key, message, at } for a message on its own, { key, root, replies, at }
// for a group. `at` is the message the row stands at, whose day it is shown under.
export function replyRows(messages = [], extras = [], groups = replyGroups(messages, extras)) {
  const { byId, groupOf, members } = groups;
  const rootOf = message => groupOf.get(message.id) || (members.has(message.id) ? message.id : "");
  const last = new Map();
  messages.forEach((message, index) => { const root = rootOf(message); if (root) last.set(root, index); });
  const rows = [];
  messages.forEach((message, index) => {
    const root = rootOf(message);
    if (!root) rows.push({ key: message.id, message, at: message });
    else if (last.get(root) === index) rows.push({ key: `replies-${root}`, root: byId.get(root), replies: members.get(root), at: message });
  });
  return rows;
}

// Rows under day separators, each under the day of the message it stands at. A row
// without a usable date stays with the rows around it; only leading ones get "Earlier".
export function rowsByDay(rows = [], now = new Date()) {
  const groups = [];
  for (const row of rows) {
    const label = dayLabel(row.at?.created_at, now);
    const current = groups.at(-1);
    if (current && (!label || current.label === label)) current.rows.push(row);
    else groups.push({ key: row.key, label: label || "Earlier", rows: [row] });
  }
  return groups;
}

// Every task a group of replies carries, as the root shows them: the newest card of each,
// leaving out the root's own task, whose card the root shows. Its files, once each.
export function replySummary(root) {
  const summary = root?.replies || {};
  const own = root?.work?.task_id;
  return {
    tasks: (summary.tasks || []).filter(work => work?.task_id && work.task_id !== own),
    files: summary.files || [],
  };
}

// What a conversation's first message lists of its replies' tasks and files: the 3 tasks
// heard from most recently, newest first, and the files their messages show, with those Rem's
// own answers show, at most the newest 6. The root's own task counts as shown, since its card
// is the root. [moreTasks] and [moreFiles] count the rest, which the conversation itself shows
// ("7 more tasks"). The desktop lists the tasks with the one heard from last at the end, and
// names on each file the tasks whose messages show it (rem_chat_replies.summarize).
const REPLY_PREVIEW_TASKS = 3;
const REPLY_PREVIEW_FILES = 6;
export function replyPreview(root) {
  const summary = replySummary(root);
  const shownTasks = summary.tasks.slice(-REPLY_PREVIEW_TASKS).reverse();
  const shownIds = new Set([root?.work?.task_id, ...shownTasks.map(work => work.task_id)].filter(Boolean));
  // A file no task's message shows, or one from a desktop that doesn't say, stays listed.
  const fromShown = file => !Array.isArray(file.task_ids) || !file.task_ids.length || file.task_ids.some(id => shownIds.has(id));
  const shownFiles = summary.files.filter(fromShown).slice(-REPLY_PREVIEW_FILES);
  return {
    tasks: shownTasks,
    moreTasks: summary.tasks.length - shownTasks.length,
    files: shownFiles,
    moreFiles: summary.files.length - shownFiles.length,
  };
}
export const moreTasksLabel = count => plural(count, "more task", "more tasks");
export const moreFilesLabel = count => plural(count, "more file", "more files");

// The chat message a click on a task in the side pane scrolls to: the one that started its
// newest run (message_id, from the desktop), or else the newest card for it in [messages].
export function taskMessageId(task, messages = []) {
  if (task?.message_id) return task.message_id;
  const card = messages.findLast(message => message.work?.task_id === task?.id && message.kind !== "task_update");
  return card?.id || "";
}

export const repliesLabel = count => `${count} ${count === 1 ? "reply" : "replies"}`;

// Open replies in the chat show the newest few; "View 3 older replies" above them shows the
// rest. [all] shows every reply. Opening the conversation itself shows them all as well.
const RECENT_REPLIES = 5;
export function recentReplies(replies = [], all = false) {
  const older = all ? 0 : Math.max(0, replies.length - RECENT_REPLIES);
  return { older, shown: older ? replies.slice(older) : replies };
}
export const olderRepliesLabel = count => `View ${count} older ${count === 1 ? "reply" : "replies"}`;

// The report Rem posts when a self-work period ends: one row per thing it worked on, with
// how that went. A row opens its task like a task card does, or its thread when the task
// is gone. Messages without a report, from older desktops, have no rows.
const REPORT_OUTCOMES = Object.freeze({
  finished: ["Finished", "success"], running: ["Still running", "active"], paused: ["Paused", "neutral"],
  blocked: ["Blocked", "attention"], failed: ["Failed", "danger"], stopped: ["Stopped", "neutral"],
});
export function selfWorkReportItems(message, tasks) {
  if (message?.kind !== "self_work_report" || !Array.isArray(message.self_work_report?.items)) return [];
  return message.self_work_report.items.filter(item => item && typeof item === "object").map((item, index) => {
    const [outcome, tone] = REPORT_OUTCOMES[item.outcome] || [item.outcome ? String(item.outcome) : "", "neutral"];
    const known = Boolean(item.task_id) && (!tasks || tasks.some(task => task.id === item.task_id && !task.deleted_at));
    return {
      key: `${item.run_id || item.task_id || "item"}-${index}`,
      title: plainMarkdown(item.title) || "Task",
      outcome,
      tone,
      taskId: known ? item.task_id : "",
      threadId: known ? "" : item.thread_id || "",
    };
  });
}

// The report's numbers, as the desktop laid them out (rem_self_work_stats.rows): the
// headline, then label and value rows in a fixed order, with each project's own row after
// them. Null for a report from an older desktop, which shows its text instead.
export function selfWorkReportStats(message) {
  const report = message?.kind === "self_work_report" ? message.self_work_report : null;
  if (!Array.isArray(report?.rows) || !report.rows.length) return null;
  const rows = report.rows.filter(row => row && typeof row === "object" && row.label).map((row, index) => ({
    key: String(row.key || index), label: String(row.label), value: String(row.value ?? ""), group: row.group === "projects" ? "projects" : "",
  }));
  const [title, ...span] = String(report.headline || "Self-work report").split(": ");
  return { title, span: span.join(": "), rows: rows.filter(row => !row.group), projects: rows.filter(row => row.group === "projects") };
}

// Several messages can refer to one run: its start, an acknowledgement and its
// result. Only the newest shows live status so the same state isn't repeated.
export function latestWorkMessageIds(messages = []) {
  const latest = new Map();
  for (const message of messages) {
    const work = message.work;
    if (work?.run_id) {
      latest.set(work.run_id, message.id);
      // A card from before the task had a run (on hold) gives way to the run's own card.
      latest.delete(`task:${work.task_id}`);
    } else if (work?.task_id) latest.set(`task:${work.task_id}`, message.id);
  }
  return new Set(latest.values());
}

// Where "Go to result" under a task's start card leads: start message ID → the newest
// update Raticode posted when that run finished (kind task_update, the same run_id, later
// in the chat). The start is the run's first card that isn't an update, as the backend
// picks it (rem_home_store.task_start_message); an update that replies to another of the
// run's cards (refers_to) counts for that card too. A run with no update yet has no entry,
// and neither does an update that says the run is still going.
export function taskResultMessageIds(messages = []) {
  const starts = new Map();
  const cards = new Map();
  const results = new Map();
  for (const message of messages) {
    const run = message?.work?.run_id;
    if (!run) continue;
    if (message.kind !== "task_update") {
      if (!starts.has(run)) starts.set(run, message.id);
      cards.set(message.id, run);
      continue;
    }
    if (RUN_STATES[message.work.state]?.active) continue;
    const start = starts.get(run);
    if (start) results.set(start, message.id);
    if (message.refers_to && message.refers_to !== start && cards.get(message.refers_to) === run) results.set(message.refers_to, message.id);
  }
  return results;
}

// Unchecked criteria are not failures, so "0 of 5 passed" would mislead when
// the review never ran. Counts are split by outcome and empty parts omitted.
export function criteriaSummary(criteria) {
  const { failed, unresolved, passed, unchecked } = checkGroups(criteria);
  const total = failed.length + unresolved.length + passed.length + unchecked.length;
  if (!total) return "";
  if (unchecked.length === total) return total === 1 ? "Not checked yet" : `${total} checks not run yet`;
  if (passed.length === total) return `${total} of ${total} checks passed`;
  return [
    `${passed.length} of ${total} passed`,
    failed.length ? `${failed.length} failed` : "",
    unresolved.length ? `${unresolved.length} unresolved` : "",
    unchecked.length ? `${unchecked.length} not checked` : "",
  ].filter(Boolean).join(", ");
}

// A run's checks by outcome, for the task pane. The review answers pass, fail or
// unknown with its reason; an unknown check with a reason was looked at but not
// confirmed (unresolved), one without a reason hasn't been checked. A check whose
// description is missing, as from an older backend, is numbered instead.
export function checkGroups(criteria) {
  const items = (Array.isArray(criteria) ? criteria : [])
    .map((item, index) => [item, index])
    .filter(([item]) => item && typeof item === "object")
    .map(([item, index]) => {
      const reason = typeof item.evidence === "string" ? plainMarkdown(item.evidence).trim() : "";
      const title = typeof item.description === "string" ? plainMarkdown(item.description).trim() : "";
      const outcome = item.result === "pass" ? "passed" : item.result === "fail" ? "failed" : reason ? "unresolved" : "unchecked";
      return { key: item.id ? String(item.id) : `check-${index}`, title: title || `Check ${index + 1}`, reason, outcome };
    });
  const by = outcome => items.filter(item => item.outcome === outcome);
  const groups = { failed: by("failed"), unresolved: by("unresolved"), passed: by("passed"), unchecked: by("unchecked") };
  return { ...groups, reviewed: items.length > groups.unchecked.length };
}

// The review's notes on a run: findings that didn't send the work back (notes, and
// should-fix findings after their one return). Each reads "Note · standards · file".
const NOTE_SEVERITY = { note: "Note", should_fix: "Should fix", blocker: "Blocker" };
const NOTE_AXIS = { spec: "task", standards: "standards" };
export function reviewNotes(notes) {
  return (Array.isArray(notes) ? notes : [])
    .filter(item => item && typeof item === "object" && typeof item.explanation === "string" && item.explanation.trim())
    .map((item, index) => ({
      key: `note-${index}`,
      title: plainMarkdown(item.explanation).trim(),
      reason: [NOTE_SEVERITY[item.severity] || "Note", NOTE_AXIS[item.axis], typeof item.file === "string" ? item.file.trim() : ""].filter(Boolean).join(" · "),
    }));
}

// Desktop notifications for runs that finished since the previous poll. Only a
// run seen active before can notify, so the first load and old results stay quiet.
// Runs self-work started notify once per self-work round as they end: they share one
// notice, apart from the round's start notice, tagged by the round (the run's `self_work.batch`, else its chat card's), so the rest of the
// round stays quiet. `messages` are Rem's chat, for runs that predate the run's own batch.
export function finishedRunNotifications(previous, tasks, messages = []) {
  if (!Array.isArray(previous) || !Array.isArray(tasks)) return [];
  const active = new Set();
  for (const task of previous) {
    for (const run of [task.active_run, task.last_run]) if (run?.id && runState(run.state).active) active.add(run.id);
  }
  const cardRounds = new Map();
  for (const message of Array.isArray(messages) ? messages : []) {
    const runId = message?.work?.run_id;
    const batch = message?.self_work?.batch;
    if (runId && typeof batch === "string" && batch) cardRounds.set(runId, batch);
  }
  const notices = [];
  const rounds = new Map();
  for (const task of tasks) {
    const run = task.last_run;
    if (task.deleted_at || !run?.id || !active.has(run.id) || runState(run.state).active || task.active_run?.id === run.id) continue;
    if (run.state === "cancelled") continue;
    const info = runState(run.state, run.needs_user);
    const summary = String(run.state === "succeeded" ? taskRecap(run.summary_short || "") : plainMarkdown(run.summary_short)).trim();
    const notice = { tag: `rem-run-${run.id}`, kind: "run", taskId: task.id, title: `${info.label}: ${task.title}`, body: summary.length > 180 ? `${summary.slice(0, 179)}…` : summary };
    const work = run.self_work && typeof run.self_work === "object" ? run.self_work : null;
    // A ticket the user moved to In progress is theirs, and keeps its own notice.
    if (!work || work.origin === "user") { notices.push(notice); continue; }
    // Without a known round, this poll's self-work runs count as one.
    const round = (typeof work.batch === "string" && work.batch) || cardRounds.get(run.id) || "";
    const group = rounds.get(round);
    if (group) { group.runs.push({ info, notice }); continue; }
    const created = { round: round || `run-${run.id}`, runs: [{ info, notice }] };
    rounds.set(round, created);
    notices.push(created);
  }
  return notices.map(item => item.runs ? selfWorkRoundNotice(item) : item);
}

function selfWorkRoundNotice({ round, runs }) {
  const [{ notice }] = runs;
  const tag = selfWorkRoundTag(round, "ended");
  if (runs.length === 1) return { ...notice, tag, kind: "self-work round" };
  const counts = new Map();
  for (const { info } of runs) counts.set(info.label, (counts.get(info.label) || 0) + 1);
  return {
    tag,
    kind: "self-work round",
    taskId: notice.taskId,
    title: `${runs.length} self-work tasks ended`,
    body: [...counts].map(([label, count]) => `${label}: ${count}`).join(" · "),
  };
}

// Editor drafts keep raw strings; they only become a request on save.
function scheduleDraft({ every_minutes, ...schedule }, timezone) {
  // Other schedule kinds can carry the server's unused every_minutes default.
  const minutes = schedule.kind === "interval" ? every_minutes : 24 * 60;
  const hours = minutes % 60 === 0;
  return {
    local_time: "09:00", weekdays: ["monday"], cron: "", timezone, ...schedule,
    repeatEvery: String(hours ? minutes / 60 : minutes), repeatUnit: hours ? "hours" : "minutes",
  };
}

function repeatMinutes({ repeatEvery, repeatUnit }) {
  if (!/^\d+$/.test(repeatEvery)) return null;
  const minutes = Number(repeatEvery) * (repeatUnit === "hours" ? 60 : 1);
  return minutes >= 1 && minutes <= 525600 ? minutes : null;
}

export function repeatError(schedule) {
  if (schedule.kind !== "interval" || repeatMinutes(schedule) !== null) return null;
  return schedule.repeatUnit === "hours"
    ? "Enter a whole number from 1 to 8,760 hours."
    : "Enter a whole number from 1 to 525,600 minutes.";
}

export function newTaskDraft({ type = "research", project_dir = "", timezone = localTimeZone() } = {}) {
  return { title: "", type, prompt: "", project_dir, schedule: scheduleDraft({ kind: "once" }, timezone), criteria: [], after: [] };
}
export function taskToDraft(task) {
  const schedule = task.schedule || { kind: "once" };
  return {
    title: task.title || "",
    type: task.type || "research",
    prompt: task.prompt || "",
    project_dir: task.project_dir || "",
    schedule: scheduleDraft(schedule, localTimeZone()),
    criteria: (task.acceptance_criteria || []).map(item => ({ id: item.id, description: item.description, authored_by: item.authored_by })),
    after: [...(task.after || [])],
    // Set by Rem from the user's words; the form shows them but doesn't edit them.
    after_running: task.after_running || null,
    after_self_work: Boolean(task.after_self_work),
    // The Rem that owns it; a task without rem_id is the default Rem's.
    rem_id: task.rem_id || "rem",
  };
}

export function scheduleIsEditable(schedule) { return ["once", "now", "daily", "weekly", "interval", "cron"].includes(schedule?.kind || "once"); }

export function validateDraft(draft) {
  const errors = {};
  if (!draft.prompt.trim()) errors.prompt = "Tell Rem what to do.";
  if (draft.type === "maintain" && !draft.project_dir) errors.project_dir = `${TASK_TYPES[draft.type].label} tasks need a project.`;
  const schedule = draft.schedule;
  const error = repeatError(schedule);
  if (error) errors.schedule = error;
  if ((schedule.kind === "daily" || schedule.kind === "weekly") && !/^([01]?\d|2[0-3]):[0-5]\d$/.test(schedule.local_time || "")) errors.schedule = "Pick a time.";
  if (schedule.kind === "weekly" && !(schedule.weekdays || []).length) errors.schedule = "Pick at least one day.";
  if (schedule.kind === "cron" && String(schedule.cron || "").trim().split(/\s+/).length !== 5) errors.schedule = "Use five cron fields, like 0 9 * * 1.";
  return errors;
}

export function draftTitle(draft) {
  const explicit = draft.title.trim();
  if (explicit) return explicit;
  const firstLine = draft.prompt.trim().split(/\n/)[0].trim().replace(/[.!?]+$/, "");
  return firstLine.length > 60 ? `${firstLine.slice(0, 57).trimEnd()}…` : firstLine;
}

// Compare only active controls. Keep unfinished cron and repeat text intact
// across refreshes until the request is built.
export function activeScheduleFields(schedule) {
  const { kind, timezone } = schedule;
  if (kind === "once" || kind === "now") return schedule.at ? { kind: "once", at: schedule.at, timezone } : { kind: "once", timezone };
  if (kind === "daily") return { kind, local_time: schedule.local_time, timezone };
  if (kind === "weekly") return { kind, weekdays: WEEKDAYS.filter(day => schedule.weekdays.includes(day)), local_time: schedule.local_time, timezone };
  if (kind === "cron") return { kind, cron: schedule.cron, timezone };
  if (kind === "interval") return { kind, repeatEvery: schedule.repeatEvery, repeatUnit: schedule.repeatUnit, timezone };
  return schedule;
}

// Full recipe for POST, or only changed fields for PATCH. Criteria the person
// wrote are marked as theirs; untouched suggestions keep their origin.
export function draftToRequest(draft, task = null) {
  const schedule = draft.schedule.kind === "interval"
    ? { kind: "interval", every_minutes: repeatMinutes(draft.schedule), timezone: draft.schedule.timezone }
    : activeScheduleFields(draft.schedule);
  if (schedule.kind === "cron") schedule.cron = schedule.cron.trim();
  const request = {
    title: draftTitle(draft),
    type: draft.type,
    prompt: draft.prompt.trim(),
    project_dir: draft.project_dir || null,
    schedule,
    acceptance_criteria: draft.criteria
      .filter(item => item.description.trim())
      .map(item => ({ ...(item.id ? { id: item.id } : {}), description: item.description.trim(), authored_by: item.authored_by || "user" })),
  };
  // Only one-time tasks can wait for others; a new task leaves the field out when empty.
  const after = request.schedule.kind === "once" ? [...(draft.after || [])] : [];
  if (task || after.length) request.after = after;
  if (!task) return request;
  // Only an edit picks the owner; Owner changes who runs it from its next run.
  request.rem_id = draft.rem_id || "rem";
  const before = { ...draftToRequest(taskToDraft(task)), after: [...(task.after || [])], rem_id: task.rem_id || "rem" };
  return Object.fromEntries(Object.entries(request).filter(([key, value]) => JSON.stringify(value) !== JSON.stringify(before[key])));
}

// Changes that alter the work itself; Rem steers the running thread for these.
// The draft's "When" summary: a task that waits starts once all it waits for is met, the
// tasks above succeeding and any condition Rem set from the user's words.
export function startsWhen(draft, isNew) {
  const once = draft.schedule.kind === "once" || draft.schedule.kind === "now";
  const waits = once ? [
    (draft.after || []).length ? "every task above finishes successfully" : "",
    draft.after_running === "snapshot" ? "the tasks that were running when you asked have ended" : "",
    draft.after_running === "idle" ? "nothing else is running" : "",
    draft.after_self_work ? "the self-work window ends" : "",
  ].filter(Boolean) : [];
  if (waits.length) return `Starts by itself once ${andList(waits)}.`;
  return isNew ? "Starts as soon as you save." : "Runs once. Run it again any time.";
}

export function changesActiveWork(patch) { return ["type", "prompt", "project_dir", "acceptance_criteria"].some(key => key in patch); }

export function projectLabel(path) {
  if (!path) return "";
  return String(path).replace(/[/\\]+$/, "").split(/[/\\]/).at(-1) || path;
}

// Make it a workflow: what the drafting task's finished card says. Costs are dollars the
// providers reported; a cost nobody reported reads as unknown, never as $0.
export function usdText(value) {
  if (typeof value !== "number" || !Number.isFinite(value)) return "";
  return value > 0 && value < 0.01 ? `$${value.toFixed(3)}` : `$${value.toFixed(2)}`;
}

export function workflowDraftSummary(result) {
  if (!result || result.status === "drafting") return null;
  const source = result.source_title ? `“${result.source_title}”` : "The task";
  if (result.status === "unfinished") return { tone: "attention", title: "The workflow draft didn't finish", lines: [`${source} keeps running as a Rem task. Open the thread to see why, or run the draft again.`] };
  if (result.status === "not_worth_it") return { tone: "neutral", title: "Switching won't save much", lines: [result.reason, `${source} needs judgment every run, so it keeps running as a Rem task.`].filter(Boolean) };
  if (result.status === "missing") return { tone: "attention", title: "No workflow to switch to", lines: [result.reason].filter(Boolean) };
  const task = result.task_cost || {};
  const test = result.test_cost;
  const taskCost = typeof task.average_usd === "number" ? task.average_usd : null;
  const testCost = typeof test?.cost_usd === "number" ? test.cost_usd : null;
  const calls = test?.model_calls ?? 0;
  const costs = {
    task: taskCost !== null
      ? `${usdText(taskCost)} a run on average (${task.runs_with_cost} of its last ${task.runs} runs)`
      : "Unknown: its provider didn't report what its runs cost",
    workflow: !test ? "Not tested yet"
      : testCost !== null ? `${usdText(testCost)} for its test run${calls === 0 ? ", with no model calls" : ""}`
        : `Unknown: ${calls} model call${calls === 1 ? "" : "s"} didn't report a cost`,
  };
  let saving = "";
  if (taskCost !== null && testCost !== null) {
    const difference = taskCost - testCost;
    saving = Math.abs(difference) < 0.005 ? "About the same per run."
      : difference > 0 ? `About ${usdText(difference)} less per run with the workflow.`
        : `The workflow costs about ${usdText(-difference)} more per run.`;
  }
  const lines = result.source_deleted ? [`${source} was deleted, so there's no schedule to switch.`] : [];
  return { tone: "success", title: "Workflow draft ready", lines, costs, saving, path: result.workflow_path, switched: Boolean(result.switch?.active), canSwitch: !result.source_deleted };
}
