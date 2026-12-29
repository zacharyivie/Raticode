// What this computer's copy of Rem's chat holds (remHomeStore's saveRemHomeCache), fitted
// into the characters storage has for it.

// Run details no view draws from the copy: the task sheet reads them again once the backend
// answers. With them, a few dozen tasks alone were longer than the whole copy may be.
const RUN_DETAILS = ["proving_test", "project_check", "worktree_setup", "worktree_cleanups", "branch_tips", "after_results", "turns", "placement"];

function without(item, fields) {
  if (!item || typeof item !== "object") return item;
  const rest = { ...item };
  for (const field of fields) delete rest[field];
  return rest;
}
// Earlier runs stay out too: a chat card of one shows the state stored with its message.
const leanTask = task => {
  const lean = without(task, ["recent_runs", "delegation_context"]);
  for (const run of ["active_run", "last_run"]) if (lean[run]) lean[run] = without(lean[run], RUN_DETAILS);
  return lean;
};
const leanMessage = message => without(message, ["screen"]);

// Each task and message as the copy keeps it, with its length as JSON. The store replaces an
// object when it changes, so only changed ones are measured again.
const measured = new WeakMap();
function measure(item, lean) {
  let found = measured.get(item);
  if (!found) {
    const copy = lean(item);
    found = { copy, size: JSON.stringify(copy).length + 1 };
    measured.set(item, found);
  }
  return found;
}

const groupOf = message => message.reply_root || message.id;
// Still in the side pane's list whether or not the chat names it.
const unfinished = task => Boolean(task.active_run || task.next_occurrence_at || task.dependency);

// The copy as text, at most `limit` characters, or null when not even the newest message
// fits. `entry` has every field of the copy; its messages, reply extras and tasks may be
// too many. Then finished tasks no chat card names go first, and after them the oldest
// messages, each with the replies and tasks only it needed.
export function chatCopyText(entry, limit) {
  const { messages, replyExtras, tasks } = entry;
  const taskSize = tasks.reduce((sum, task) => sum + measure(task, leanTask).size, 0);
  const chatSize = [...messages, ...replyExtras].reduce((sum, message) => sum + measure(message, leanMessage).size, 0);
  // Room for a larger count of earlier messages than the one measured here.
  const room = limit - JSON.stringify({ ...entry, messages: [], replyExtras: [], tasks: [] }).length - 16;
  const copy = (items, lean) => items.map(item => measure(item, lean).copy);
  if (taskSize + chatSize <= room) return JSON.stringify({ ...entry, messages: copy(messages, leanMessage), replyExtras: copy(replyExtras, leanMessage), tasks: copy(tasks, leanTask) });

  const byId = new Map(tasks.map(task => [task.id, task]));
  const extras = new Map();
  for (const message of replyExtras) extras.set(groupOf(message), [...(extras.get(groupOf(message)) || []), message]);
  const keptTasks = new Set(tasks.filter(unfinished));
  const keptGroups = new Set();
  let used = [...keptTasks].reduce((sum, task) => sum + measure(task, leanTask).size, 0);
  let start = messages.length;
  while (start > 0) {
    const message = messages[start - 1];
    const replies = keptGroups.has(groupOf(message)) ? [] : extras.get(groupOf(message)) || [];
    const named = new Set([message, ...replies].map(item => byId.get(item.work?.task_id)).filter(task => task && !keptTasks.has(task)));
    const size = [message, ...replies].reduce((sum, item) => sum + measure(item, leanMessage).size, 0)
      + [...named].reduce((sum, task) => sum + measure(task, leanTask).size, 0);
    if (used + size > room) break;
    used += size;
    keptGroups.add(groupOf(message));
    for (const task of named) keptTasks.add(task);
    start -= 1;
  }
  if (messages.length && start === messages.length) return null;
  return JSON.stringify({
    ...entry,
    // Messages waiting for Rem to read them aren't among the stored ones `earlier` counts.
    earlier: entry.earlier + messages.slice(0, start).filter(message => !message.waiting).length,
    messages: copy(messages.slice(start), leanMessage),
    replyExtras: copy(replyExtras.filter(message => keptGroups.has(groupOf(message))), leanMessage),
    tasks: copy(tasks.filter(task => keptTasks.has(task)), leanTask),
  });
}
