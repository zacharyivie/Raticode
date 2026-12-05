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

// Pinned first, then unread, then read; each newest activity first, as the desktop sends it.
// A pinned thread stays in Pinned whether or not it is read, as Rem threads do.
export function groupConversationThreads(threads = []) {
  const groups = { pinned: [], unread: [], read: [] };
  for (const thread of threads) {
    if (!thread?.id) continue;
    if (thread.pinned) groups.pinned.push(thread);
    else if (thread.unread) groups.unread.push(thread);
    else groups.read.push(thread);
  }
  const newest = (a, b) => (Number(b.seq) || 0) - (Number(a.seq) || 0);
  for (const list of Object.values(groups)) list.sort(newest);
  return groups;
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

// Whether the thread's root needs loading before its messages can show.
export const needsThreadLoad = (rootId, messages = [], extras = []) =>
  Boolean(rootId) && !messages.some(message => message.id === rootId) && !extras.some(message => message.id === rootId);
