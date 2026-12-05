import { useEffect, useMemo, useRef, useState } from "react";
import { ArrowLeft, Check, CheckCheck, ListTree, MessageSquare, MessagesSquare, MoreVertical, Pin, Reply } from "lucide-react";
import RemPicture from "./RemPicture.jsx";
import SteadySpinner from "./SteadySpinner.jsx";
import { RemMenu } from "./RemHomeParts.jsx";
import { changeConversationThread, loadEarlierRemMessages, showRemMessage, useRemHome } from "../lib/remHomeStore.js";
import { replyToRemMessage } from "../lib/remComposer.js";
import { conversationThreadMessages, groupConversationThreads, needsThreadLoad, threadPeople } from "../lib/remConversations.js";
import { messageStamp, repliesLabel, workStatus } from "../lib/remHome.js";
import { replyTarget } from "../lib/remRich.js";
import { remById } from "../lib/rems.js";
import { useMinuteClock } from "../lib/timeText.js";
import "./RemHome.css";

// Reply under a message here, or at the end of a thread, puts the reply's quote in Rem's
// message box in the main area and the cursor after it: the pane itself has no message box.
function replyFromPane(message) {
  showRemMessage(message.id);
  replyToRemMessage(replyTarget(message));
}

// The side pane beside Rem's chat while the Rem plugin is open: the conversation threads,
// listed like Rem threads (Pinned, Unread, Read), newest activity first. It only reads, apart
// from pinning, renaming, marking read and Reply, which writes in the main message box.
// [onShowThreads] brings back the Rem threads list.
export default function RemConversations({ onShowThreads }) {
  const store = useRemHome();
  const now = useMinuteClock(30000);
  const [openId, setOpenId] = useState(null);
  // The thread opened last stays marked in the list, and Back puts the focus on it.
  const [lastId, setLastId] = useState(null);
  const [focusId, setFocusId] = useState(null);
  const threads = store.conversationThreads;
  const open = openId ? threads.find(thread => thread.id === openId) || { id: openId, title: "Conversation", replies: 0 } : null;
  const openThread = thread => {
    setOpenId(thread.id);
    setLastId(thread.id);
    // The main chat goes to it too, so the pane and the chat show the same conversation.
    showRemMessage(thread.id);
    if (thread.unread) void changeConversationThread(thread.id, { read: true });
  };
  const back = () => { setFocusId(lastId); setOpenId(null); };
  const marks = { current: lastId, focusId, onFocused: () => setFocusId(null) };
  return <section className="rem-conversations flex min-h-0 flex-1 flex-col" aria-label="Conversations">
    <div className="rem-conversations-head">
      {open ? <button type="button" className="rem-side-icon" aria-label="Back to conversations" title="Back to conversations" onClick={back}><ArrowLeft size={16} aria-hidden="true" /></button>
        : <MessagesSquare size={16} aria-hidden="true" />}
      <h2 title={open?.title}>{open ? open.title : "Conversations"}</h2>
      <button type="button" className="rem-side-icon" aria-label="Show Rem threads" title="Show Rem threads" onClick={onShowThreads}><ListTree size={16} aria-hidden="true" /></button>
    </div>
    <div className="rem-conversations-scroll workflow-scrollbar">
      {open ? <ConversationThread thread={open} store={store} now={now} />
        : <ConversationList threads={threads} now={now} loading={store.status === "loading"} onOpen={openThread} marks={marks} />}
    </div>
  </section>;
}

function ConversationList({ threads, now, loading, onOpen, marks }) {
  const groups = useMemo(() => groupConversationThreads(threads), [threads]);
  if (!threads.length) {
    return <p className="rem-conversations-empty">{loading ? "Checking in with Rem…" : "No conversation threads yet. Reply to a message in Rem's chat and it starts one here."}</p>;
  }
  return <div className="rem-thread-sections">
    {groups.pinned.length ? <ConversationGroup label="Pinned" icon={<Pin aria-hidden="true" size={12} />} threads={groups.pinned} now={now} onOpen={onOpen} marks={marks} /> : null}
    {groups.unread.length ? <ConversationGroup label="Unread" icon={<span aria-hidden="true" className="rem-conversation-dot" />} threads={groups.unread} now={now} onOpen={onOpen} marks={marks}
      action={<button type="button" className="rem-thread-group-action" title="Mark all as read"
        aria-label={`Mark all ${groups.unread.length} unread conversation ${groups.unread.length === 1 ? "thread" : "threads"} as read`}
        onClick={() => { for (const thread of groups.unread) void changeConversationThread(thread.id, { read: true }); }}><CheckCheck aria-hidden="true" size={12} />Mark all read</button>} /> : null}
    <ConversationGroup label="Read" icon={<Check aria-hidden="true" size={12} />} threads={groups.read} now={now} onOpen={onOpen} marks={marks} />
  </div>;
}

function ConversationGroup({ label, icon, threads, now, onOpen, marks, action = null }) {
  const [shown, setShown] = useState(15);
  return <section aria-label={`${label} conversation threads`} className="rem-thread-group" data-thread-group={label.toLowerCase()}>
    <div className="rem-thread-group-header">
      <h3 className="rem-thread-group-title">
        <span className="grid h-3.5 w-3.5 shrink-0 place-items-center">{icon}</span>
        <span>{label}</span>
        <span className="rem-thread-count">{threads.length}<span className="sr-only">{threads.length === 1 ? " thread" : " threads"}</span></span>
      </h3>
      {action}
    </div>
    {threads.length ? <ul className="rem-conversation-rows">
      {threads.slice(0, shown).map(thread => <ConversationRow key={thread.id} thread={thread} now={now} onOpen={onOpen} current={thread.id === marks.current}
                focus={thread.id === marks.focusId} onFocused={marks.onFocused} />)}
    </ul> : <p className="rem-conversations-empty text-center">No read conversation threads.</p>}
    {threads.length > shown ? <button type="button" className="rem-conversation-more" onClick={() => setShown(shown + 15)}>Show older conversation threads ({threads.length - shown})</button> : null}
  </section>;
}

// The Rems that wrote in a thread, their pictures stacked left to right, overlapping, with
// "+N" for any beyond the first few. Hovering names them all.
function ThreadPictures({ pictures, more, names }) {
  if (!pictures.length) return null;
  const label = `Rems in it: ${names.join(", ")}`;
  return <span className="rem-conversation-pictures" title={label}>
    {pictures.map(rem => <RemPicture key={rem.id} rem={rem} size={22} />)}
    {more > 0 ? <span className="rem-conversation-more-rems" aria-hidden="true">+{more}</span> : null}
    <span className="sr-only">{label}</span>
  </span>;
}

function ConversationRow({ thread, now, onOpen, current = false, focus = false, onFocused }) {
  const [renaming, setRenaming] = useState(false);
  const button = useRef(null);
  useEffect(() => {
    if (!focus || !button.current) return;
    button.current.focus();
    onFocused?.();
  }, [focus, onFocused]);
  const [name, setName] = useState(thread.title);
  const { rems, remsFormer } = useRemHome();
  const people = useMemo(() => threadPeople(thread, rems, remsFormer), [thread, rems, remsFormer]);
  const stamp = messageStamp(thread.updated_at, now);
  if (renaming) {
    const save = () => { setRenaming(false); if (name.trim() !== thread.title) void changeConversationThread(thread.id, { title: name.trim() }); };
    return <li className="rem-conversation-row" data-renaming="true">
      <form className="rem-conversation-rename" onSubmit={event => { event.preventDefault(); save(); }}>
        <input aria-label="Conversation thread name" autoFocus maxLength={160} value={name} onChange={event => setName(event.target.value)}
          onFocus={event => event.target.select?.()} onKeyDown={event => { if (event.key === "Escape") { event.stopPropagation(); setName(thread.title); setRenaming(false); } }} />
        <button type="submit">Save</button>
      </form>
      <p className="rem-conversation-rename-hint">An empty name goes back to the first message's words.</p>
    </li>;
  }
  const starter = people.starter;
  return <li className="rem-conversation-row" data-thread-id={thread.id} data-unread={thread.unread || undefined} data-current={current || undefined}>
    <button ref={button} type="button" className="rem-conversation-open" onClick={() => onOpen(thread)} title={thread.title} aria-current={current ? "true" : undefined}>
      <span className="rem-conversation-line">
        <strong className="rem-conversation-title" data-unread={thread.unread || undefined}>{thread.title}</strong>
        {stamp ? <time className="rem-conversation-time" dateTime={stamp.iso}>{stamp.label}</time> : null}
      </span>
      <span className="rem-conversation-line">
        <ThreadPictures {...people} />
        {starter ? <span className="rem-conversation-starter" data-by={starter.rem ? "rem" : "user"} title={`Started by ${starter.label}`}>
          <span className="sr-only">Started by </span>{starter.label}
        </span> : null}
        <span className="rem-conversation-replies"><MessageSquare size={12} aria-hidden="true" />{repliesLabel(thread.replies)}</span>
        {thread.running ? <span className="rem-conversation-state" title="Tasks running"><SteadySpinner aria-hidden="true" className="motion-safe:animate-spin" size={13} /><span className="sr-only">Tasks running</span></span>
          : thread.unread ? <span className="rem-conversation-state" title="New activity"><span aria-hidden="true" className="rem-conversation-dot" /><span className="sr-only">Unread</span></span> : null}
      </span>
    </button>
    <RemMenu label={`Options for ${thread.title}`} className="rem-conversation-menu" trigger={<MoreVertical size={15} aria-hidden="true" />} items={[
      { label: "Rename", onSelect: () => { setName(thread.title); setRenaming(true); } },
      { label: thread.unread ? "Mark as read" : "Mark as unread", onSelect: () => void changeConversationThread(thread.id, { read: thread.unread }) },
      { label: thread.pinned ? "Unpin" : "Pin", onSelect: () => void changeConversationThread(thread.id, { pinned: !thread.pinned }) },
    ]} />
  </li>;
}

// One conversation thread, read only: its first message and every reply, each with Reply,
// and Reply at the end for the thread's first message.
function ConversationThread({ thread, store, now }) {
  const messages = useMemo(() => conversationThreadMessages(thread.id, store.messages, store.replyExtras), [thread.id, store.messages, store.replyExtras]);
  const missing = needsThreadLoad(thread.id, store.messages, store.replyExtras);
  const [loadFailed, setLoadFailed] = useState(false);
  useEffect(() => {
    if (!missing || store.status !== "ready") return;
    // An older thread: the chat reads back to its first message, which brings every reply.
    let gone = false;
    void loadEarlierRemMessages({ through: thread.id }).catch(() => { if (!gone) setLoadFailed(true); });
    return () => { gone = true; };
  }, [missing, thread.id, store.status]);
  if (!messages.length) {
    return <p className="rem-conversations-empty" role="status">{loadFailed ? "Couldn't load this conversation thread." : "Loading the conversation thread…"}</p>;
  }
  const root = messages[0];
  return <div className="rem-conversation-thread">
    <ol>{messages.map(message => <ThreadMessage key={message.id} message={message} store={store} now={now} />)}</ol>
    <button type="button" className="rem-conversation-reply-all" onClick={() => replyFromPane(root)}><Reply size={14} aria-hidden="true" />Reply</button>
  </div>;
}

function ThreadMessage({ message, store, now }) {
  const rem = message.role === "user" ? null : remById(store.rems, message.rem_id || "rem", store.remsFormer);
  const author = rem ? rem.name || "Rem" : "You";
  const stamp = messageStamp(message.created_at, now);
  const work = message.work ? workStatus(message.work, store.tasks) : null;
  const body = String(message.body || "").trim();
  return <li className="rem-conversation-message" data-role={message.role === "user" ? "user" : "rem"} data-message-id={message.id}>
    <div className="rem-conversation-meta">{rem ? <RemPicture rem={rem} size={18} /> : null}<strong>{author}</strong>{stamp ? <time dateTime={stamp.iso}>{stamp.label}</time> : null}</div>
    {body ? <p className="rem-conversation-body">{body}</p> : null}
    {work ? <p className="rem-conversation-task" data-tone={work.tone}>{work.title} · {work.label}</p> : null}
    {!message.pending && !message.failed ? <button type="button" className="rem-conversation-reply" onClick={() => replyFromPane(message)} aria-label={`Reply to ${author}'s message`}>
      <Reply size={12} aria-hidden="true" />Reply
    </button> : null}
  </li>;
}
