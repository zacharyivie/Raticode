// The Conversations pane beside Rem's chat: every conversation thread (a message with the
// replies under it) listed like Rem threads are, newest activity first. The desktop works out
// the list (rem_chat_replies.conversation_threads); this groups it and finds a thread's
// messages among those the chat has loaded.
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { replyGroups } from "./remHome.js";
import { remById } from "./rems.js";
import { localChatStorage } from "./threadStorage.js";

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

export function mineConversationsOnly(storage = localChatStorage()) {
  try { return storage?.getItem(MINE_KEY) === "true"; } catch { return false; }
}

export function saveMineConversationsOnly(on, storage = localChatStorage()) {
  try { storage?.setItem(MINE_KEY, on ? "true" : "false"); } catch { /* not kept: still filters */ }
  return Boolean(on);
}

// Which sections of the Conversations pane are closed, by name ("pinned", "for-you", "unread",
// "read"), kept on this computer so a closed one stays closed after the pane comes back.
const COLLAPSED_KEY = "raticode.remConversations.collapsed";
const SECTIONS = new Set(["pinned", "for-you", "unread", "read"]);

export function collapsedConversationGroups(storage = localChatStorage()) {
  try {
    const saved = JSON.parse(storage?.getItem(COLLAPSED_KEY) || "[]");
    return new Set(Array.isArray(saved) ? saved.filter(name => SECTIONS.has(name)) : []);
  } catch {
    return new Set();
  }
}

// [collapsed] with the section [name] opened if closed or closed if open, saved for next time.
export function toggleConversationGroup(collapsed, name, storage = localChatStorage()) {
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
  return groupMessages(rootId, replyGroups(messages, extras));
}

function groupMessages(rootId, { byId, members }) {
  const root = byId.get(rootId);
  return root ? [root, ...(members.get(rootId) || [])] : [];
}

// Older desktops give only a count. The root comes first, then the listed replies.
// Local drafts and failed sends don't count toward the selected sequence.
export function conversationReadTarget(thread, messages) {
  const sent = messages.filter(message => !message.pending && !message.failed);
  return thread.latest_id ? sent.find(message => message.id === thread.latest_id) : sent[thread.replies || 0];
}

// The reply after the newest gap, including gaps between chat pages and the
// latest window. An empty cursor asks for the latest page, null means complete.
export function beforeReply(thread, replies) {
  const stored = replies.filter(message => !message.pending && !message.failed && !message.waiting);
  const newest = stored.at(-1)?.reply_seq;
  if (newest && newest < thread?.seq) return "";
  for (let i = stored.length - 1; i >= 0; i--) {
    if (stored[i].previous_reply_seq > (stored[i - 1]?.reply_seq || 0)) return stored[i].id;
  }
  return stored.length < thread?.replies ? stored[0]?.id || "" : null;
}

// A listed thread's first message as the list already knows it, shown while the thread's
// messages are read: who started it and its first line (the title, unless renamed). It is
// `pending`, so it offers no Reply until the real message arrives.
export function threadPreviewMessage(thread) {
  const started = String(thread?.started_by || "");
  return {
    id: String(thread?.id || ""),
    role: started === "user" ? "user" : "assistant",
    ...(started && started !== "user" ? { rem_id: started } : {}),
    body: thread?.renamed ? "" : String(thread?.title || ""),
    pending: true,
    preview: true,
  };
}

// The line above a self-work thread's first message, such as "Self-work · Improve UX quality",
// or "" for any other message. Self-work puts each objective's tasks in one thread and marks
// its first message with self_work_thread (rem_chat_replies.self_work_root). The name is the
// thread's in the Conversations list, so a rename shows, else the one the message carries.
const SELF_WORK_LINE = "Self-work";
export function selfWorkLine(message, threads = []) {
  if (!message?.self_work_thread || (message.reply_root && message.reply_root !== message.id)) return "";
  const listed = (threads || []).find(thread => thread?.id === message.id)?.title;
  const name = String(listed || message.thread_title || "").trim();
  return name ? `${SELF_WORK_LINE} · ${name}` : SELF_WORK_LINE;
}

// The IDs (their first messages) of the unread conversation threads, so the chat can mark
// their "N replies" with a dot.
export const unreadThreadIds = (threads = []) => new Set((threads || []).filter(thread => thread?.id && thread.unread).map(thread => thread.id));

// The unread conversation threads that reading their replies in the chat marks read: those in
// [shown] (root ID to visible reply ID) while [looking] (the window visible and focused). [seen]
// maps a thread to the newest message (seq) this chat already counted for it, and is updated
// here: a thread seen read at a seq counts as seen, so one request goes per new message and
// "Mark as unread" from the pane sticks until the next one.
export function threadsReadInChat(threads = [], shown = new Map(), seen = new Map(), looking = false, groups) {
  const marks = [];
  for (const thread of threads) {
    if (!thread?.id) continue;
    const seq = Number(thread.seq) || 0;
    if (!thread.unread) { seen.set(thread.id, seq); continue; }
    if (!looking || !shown.has(thread.id) || seen.get(thread.id) === seq) continue;
    const target = thread.latest_id || (groups && conversationReadTarget(thread, groupMessages(thread.id, groups))?.id);
    if (!target || shown.get(thread.id) !== target) continue;
    seen.set(thread.id, seq);
    marks.push(thread);
  }
  return marks;
}

// Both the chat and the pane can reuse rendered Markdown until a ticket source changes.
export function useConversationTickets({ olderTickets, taskTickets, chatTickets }) {
  return useMemo(() => ({ ...olderTickets, ...taskTickets, ...chatTickets }), [olderTickets, taskTickets, chatTickets]);
}

// The app passes a new function on every render. Keep the callback stable for Markdown
// while opening links with the latest handler.
export function useConversationLink(onOpenLink) {
  const openLinkRef = useRef(onOpenLink);
  useLayoutEffect(() => { openLinkRef.current = onOpenLink; }, [onOpenLink]);
  return useCallback(href => openLinkRef.current?.(href), []);
}

// Whether the person can be reading the chat: its window is visible and has the focus.
export function windowAttentive(doc = globalThis.document) {
  return Boolean(doc) && doc.visibilityState !== "hidden" && doc.hasFocus?.() !== false;
}

// Changes each time the window is shown, hidden, focused or left, so what depends on whether
// the person can see the chat (windowAttentive) is worked out again.
export function useWindowAttention() {
  const [count, setCount] = useState(0);
  useEffect(() => {
    const update = () => setCount(current => current + 1);
    window.addEventListener("focus", update);
    window.addEventListener("blur", update);
    document.addEventListener("visibilitychange", update);
    return () => {
      window.removeEventListener("focus", update);
      window.removeEventListener("blur", update);
      document.removeEventListener("visibilitychange", update);
    };
  }, []);
  return count;
}

// A visible group or its first line alone doesn't mean the reply at the read sequence is visible.
export function useConversationVisibility(container, root, messageId, onSeen) {
  useEffect(() => {
    if (!onSeen || !messageId || !container.current) return;
    if (typeof IntersectionObserver === "undefined") {
      onSeen(root, messageId);
      return () => onSeen(root, undefined);
    }
    const row = [...container.current.querySelectorAll("[data-message-id]")].find(node => node.dataset.messageId === messageId);
    if (!row) return;
    let active = true;
    const observer = new IntersectionObserver(entries => {
      if (active) onSeen(root, entries.at(-1).isIntersecting ? messageId : undefined);
    });
    observer.observe(row);
    return () => { active = false; observer.disconnect(); onSeen(root, undefined); };
  }, [container, root, messageId, onSeen]);
}

// Whether the thread's root needs loading before its messages can show.
export const needsThreadLoad = (rootId, messages = [], extras = []) =>
  Boolean(rootId) && !messages.some(message => message.id === rootId) && !extras.some(message => message.id === rootId);
