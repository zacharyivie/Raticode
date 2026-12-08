// The Conversations pane beside Rem's chat: every conversation thread (a message with the
// replies under it) listed like Rem threads are, newest activity first. The desktop works out
// the list (rem_chat_replies.conversation_threads); this groups it and finds a thread's
// messages among those the chat has loaded.
import { replyGroups } from "./remHome.js";
import { remById } from "./rems.js";

// How many Rems' pictures a listed thread stacks before "+N" stands for the rest.
const THREAD_PICTURES = 3;

// Who a listed thread shows: [starter] wrote its first message ("You", or that Rem's name,
// with the Rem), [pictures] are the first Rems that wrote in it, [more] counts the rest and
// [names] lists every one of them. An older desktop sends neither field: its thread shows
// no pill and no pictures.
export function threadPeople(thread, rems = [], former = {}) {
  const started = String(thread?.started_by || "");
  const starter = !started ? null
    : started === "user" ? { label: "You", rem: null }
      : (rem => ({ label: rem.name, rem }))(remById(rems, started, former));
  const everyone = [...new Set((Array.isArray(thread?.rems) ? thread.rems : []).filter(id => typeof id === "string" && id))]
    .map(id => remById(rems, id, former));
  // An unknown ID falls back to the default Rem; it shows once.
  const seen = new Set();
  const people = everyone.filter(rem => !seen.has(rem.id) && seen.add(rem.id));
  const shown = people.length > THREAD_PICTURES ? THREAD_PICTURES - 1 : people.length;
  return { starter, pictures: people.slice(0, shown), more: people.length - shown, names: people.map(rem => rem.name) };
}

// Pinned first, then For you, then unread, then read; each newest activity first, as the desktop
// sends it. A pinned thread stays in Pinned whether or not it is read, as Rem threads do. For you
// holds the unread threads you started or replied in: the desktop decides it (for_you), so the
// phone lists the same ones. Read, such a thread goes to Read like any other; an older desktop
// sends no for_you and lists every unread thread in Unread.
export function groupConversationThreads(threads = []) {
  const groups = { pinned: [], forYou: [], unread: [], read: [] };
  for (const thread of threads) {
    if (!thread?.id) continue;
    if (thread.pinned) groups.pinned.push(thread);
    else if (thread.unread && thread.for_you) groups.forYou.push(thread);
    else if (thread.unread) groups.unread.push(thread);
    else groups.read.push(thread);
  }
  const newest = (a, b) => (Number(b.seq) || 0) - (Number(a.seq) || 0);
  for (const list of Object.values(groups)) list.sort(newest);
  return groups;
}

// Whether you are in a thread: you started it or replied in it, read or not. The desktop
// decides (involved); an older desktop sends no involved, so a thread it lists in For you or
// one you started counts.
export function threadIsMine(thread) {
  if (typeof thread?.involved === "boolean") return thread.involved;
  return Boolean(thread?.for_you) || thread?.started_by === "user";
}

// Whether the Rem [remId] started a thread or wrote in it.
export const threadHasRem = (thread, remId) =>
  thread?.started_by === remId || (Array.isArray(thread?.rems) && thread.rems.includes(remId));

// The threads the pane lists: with [mine], only those you are in; with [remId] (a Rem picked at
// the top of Rem's chat), only those that Rem started or wrote in. Both together narrow to both.
// The sections (groupConversationThreads) then sort what is left.
export function filterConversationThreads(threads = [], { mine = false, remId = null } = {}) {
  return (threads || []).filter(thread => (!mine || threadIsMine(thread)) && (!remId || threadHasRem(thread, remId)));
}

// Whether Mine is on, kept on this computer so the pane comes back the way it was left.
const MINE_KEY = "raticode.remConversations.mine";

export function mineConversationsOnly(storage = globalThis.window?.localStorage) {
  try { return storage?.getItem(MINE_KEY) === "true"; } catch { return false; }
}

export function saveMineConversationsOnly(on, storage = globalThis.window?.localStorage) {
  try { storage?.setItem(MINE_KEY, on ? "true" : "false"); } catch { /* not kept: still filters */ }
  return Boolean(on);
}

// Which sections of the Conversations pane are closed, by name ("pinned", "for-you", "unread",
// "read"), kept on this computer so a closed one stays closed after the pane comes back.
const COLLAPSED_KEY = "raticode.remConversations.collapsed";
const SECTIONS = new Set(["pinned", "for-you", "unread", "read"]);

export function collapsedConversationGroups(storage = globalThis.window?.localStorage) {
  try {
    const saved = JSON.parse(storage?.getItem(COLLAPSED_KEY) || "[]");
    return new Set(Array.isArray(saved) ? saved.filter(name => SECTIONS.has(name)) : []);
  } catch {
    return new Set();
  }
}

// [collapsed] with the section [name] opened if closed or closed if open, saved for next time.
export function toggleConversationGroup(collapsed, name, storage = globalThis.window?.localStorage) {
  const next = new Set(collapsed);
  if (next.has(name)) next.delete(name);
  else if (SECTIONS.has(name)) next.add(name);
  try { storage?.setItem(COLLAPSED_KEY, JSON.stringify([...next])); } catch { /* not kept: still toggles */ }
  return next;
}

// A conversation thread's messages, its root first and then its replies oldest first, from
// the chat's loaded messages and the groups' messages from outside them. Empty while its root
// isn't loaded yet.
export function conversationThreadMessages(rootId, messages = [], extras = []) {
  if (!rootId) return [];
  const { byId, members } = replyGroups(messages, extras);
  const root = byId.get(rootId);
  return root ? [root, ...(members.get(rootId) || [])] : [];
}

// The IDs (their first messages) of the unread conversation threads, so the chat can mark
// their "N replies" with a dot.
export const unreadThreadIds = (threads = []) => new Set((threads || []).filter(thread => thread?.id && thread.unread).map(thread => thread.id));

// The unread conversation threads that reading their replies in the chat marks read: those in
// [shown] (replies open and on screen) while [looking] (the window visible and focused). [seen]
// maps a thread to the newest message (seq) this chat already counted for it, and is updated
// here: a thread seen read at a seq counts as seen, so one request goes per new message and
// "Mark as unread" from the pane sticks until the next one.
export function threadsReadInChat(threads = [], shown = new Set(), seen = new Map(), looking = false) {
  const marks = [];
  for (const thread of threads) {
    if (!thread?.id) continue;
    const seq = Number(thread.seq) || 0;
    if (!thread.unread) { seen.set(thread.id, seq); continue; }
    if (!looking || !shown.has(thread.id) || seen.get(thread.id) === seq) continue;
    seen.set(thread.id, seq);
    marks.push(thread.id);
  }
  return marks;
}

// Whether the person can be reading the chat: its window is visible and has the focus.
export function windowAttentive(doc = globalThis.document) {
  return Boolean(doc) && doc.visibilityState !== "hidden" && doc.hasFocus?.() !== false;
}

// Whether the thread's root needs loading before its messages can show.
export const needsThreadLoad = (rootId, messages = [], extras = []) =>
  Boolean(rootId) && !messages.some(message => message.id === rootId) && !extras.some(message => message.id === rootId);
