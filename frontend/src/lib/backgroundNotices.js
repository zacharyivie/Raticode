// Desktop notifications for things that finish while Raticode is in the background:
// a thread's turn, Rem's reply, an approval Rem waits on in a tab, Rem tasks, a trigger
// that stops starting, and a post due or in Problems (both triggerNotices.js).
// Electron grants web notifications; a browser only shows them once allowed.
// A notice names the thread, tab or workflow, never the agent's words, like the phone's default.

let enabled = true;
// Tags already shown, so a thread notifies once per turn and an approval once per request.
const shownTags = new Set();
const REMEMBERED_TAGS = 500;

// Settings > General > Notify me when Raticode is in the background.
export function setBackgroundNotices(on) { enabled = on !== false; }

// True while a notice would show: the switch is on, notifications are allowed and
// the Raticode window isn't focused.
export function backgroundNoticesAllowed() {
  return enabled && globalThis.Notification?.permission === "granted" && globalThis.document?.hasFocus?.() === false;
}

// The kinds a notice can be, as the app log names them.
const NOTICE_KINDS = Object.freeze(["run", "reply", "thread", "approval", "self-work round", "trigger", "post"]);

// Electron on Linux turns a notice's tag into the libnotify ID it replaces, so every
// tagged notice would ask KDE or GNOME to replace a notice that doesn't exist, or another
// app's. There the tag only dedupes here.
function linuxDesktop() {
  const nav = globalThis.navigator;
  return /linux/i.test(`${nav?.userAgentData?.platform || ""} ${nav?.platform || ""} ${nav?.userAgent || ""}`) && !/android/i.test(nav?.userAgent || "");
}

// Electron on Linux also hands the body to the desktop as markup (electron/notice-text.cjs), so
// a page's or task's own `<a href>` would be a link in it. A browser escapes the body itself.
const ENTITIES = { "&": "&amp;", "<": "&lt;", ">": "&gt;" };
function shownBody(body) {
  const markup = linuxDesktop() && Boolean(globalThis.window?.goferDesktop);
  return markup ? String(body).replace(/[&<>]/g, mark => ENTITIES[mark]) : body;
}

// One app-log line per notice shown, naming its kind only, so an audit can see which
// source is noisy without the log holding what a thread or Rem said.
function logNotice(kind) {
  const log = globalThis.window?.goferDesktop?.developer?.log;
  if (typeof log !== "function") return;
  try { void Promise.resolve(log(`Showed a background notice: ${NOTICE_KINDS.includes(kind) ? kind : "other"}`, "info")).catch(() => {}); }
  catch { /* The log is a diagnostic; the notice already showed. */ }
}

export function showBackgroundNotice({ title, body = "", tag = "", kind = "", open }) {
  if (!title || !backgroundNoticesAllowed() || (tag && shownTags.has(tag))) return null;
  try {
    const shown = new globalThis.Notification(title, { body: shownBody(body), tag: tag && !linuxDesktop() ? tag : undefined });
    if (tag) {
      shownTags.add(tag);
      if (shownTags.size > REMEMBERED_TAGS) shownTags.delete(shownTags.values().next().value);
    }
    shown.onclick = () => {
      globalThis.focus?.();
      open?.();
    };
    logNotice(kind);
    return shown;
  } catch {
    // Notifications are a convenience; the result is already in Raticode.
    return null;
  }
}

// The tag of a self-work round's notice: "started" for its chat cards and "ended" for
// its finished runs. A round notifies at most once as it starts and once for all its runs
// that end, so a run that needs you isn't hidden behind the start. The rounds are the
// cards' `self_work.batch`, which the phone also uses to alert once per round of
// proposals; the phone alerts finished self-work tickets one by one instead.
export function selfWorkRoundTag(round, part) { return `self-work-round-${round}-${part}`; }

// A thread's turn ended: "done" or "failed". Clicking opens the thread.
export function notifyThreadTurn({ threadId, title, outcome, turn }) {
  if (!threadId || (outcome !== "done" && outcome !== "failed")) return null;
  const name = String(title || "").trim() || "a thread";
  return showBackgroundNotice({
    title: outcome === "failed" ? `Turn failed in ${name}` : `Reply in ${name}`,
    tag: `thread-${threadId}-${turn || ""}`,
    kind: "thread",
    open: () => window.dispatchEvent(new CustomEvent("gofer:rem-open-thread", { detail: { threadId } })),
  });
}

// Rem's newest replies in its own chat after a poll, given the messages shown before.
// Task updates are left to the Rem task notices.
function newRemReplies(previous, messages) {
  if (!Array.isArray(previous) || !Array.isArray(messages)) return [];
  const known = new Set(previous.map(message => message?.id));
  return messages.filter(message => message?.id && message.role === "rem" && message.kind !== "task_update" && !message.pending && !known.has(message.id));
}

// The self-work round a chat card belongs to: cards one self-work pass posted share a batch.
// A card for a ticket the user moved to In progress is theirs, not the round's.
function messageRound(message) {
  const batch = message?.self_work?.batch;
  return typeof batch === "string" && message.self_work.origin !== "user" ? batch : "";
}

// What new replies notify: one notice per self-work round among them, and one for the
// newest reply that isn't self-work's.
export function remReplyNotices(previous, messages) {
  const replies = newRemReplies(previous, messages);
  const notices = [];
  const rounds = new Set();
  for (const reply of replies) {
    const round = messageRound(reply);
    if (!round || rounds.has(round)) continue;
    rounds.add(round);
    notices.push({ kind: "self-work round", title: "Rem started work", tag: selfWorkRoundTag(round, "started"), messageId: reply.id });
  }
  const reply = replies.filter(item => !messageRound(item)).at(-1);
  if (reply) notices.push({ kind: "reply", title: "Rem replied", tag: `rem-reply-${reply.id}`, messageId: reply.id });
  return notices;
}

// Rem approval requests in tabs that weren't there before, given the request IDs seen.
export function newRemApprovals(seen, approvals) {
  return (approvals || []).filter(item => item?.requestId && !seen.has(item.requestId));
}
