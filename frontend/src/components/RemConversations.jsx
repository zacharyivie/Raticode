import { useEffect, useId, useMemo, useRef, useState } from "react";
import { ArrowLeft, Check, CheckCheck, ChevronDown, ListTree, MessageSquare, MessagesSquare, MoreVertical, Pin, Reply, User } from "lucide-react";
import { MessageAttachments } from "./ChatComposer.jsx";
import MarkdownContent from "./MarkdownContent.jsx";
import { MessageGallery } from "./MessageGallery.jsx";
import RemPicture from "./RemPicture.jsx";
import SteadySpinner from "./SteadySpinner.jsx";
import { RemMenu } from "./RemHomeParts.jsx";
import { FoldableText } from "./RemRichParts.jsx";
import { changeConversationThread, loadEarlierRemMessages, openTaskSheet, setRemFilter, showRemMessage, useRemHome } from "../lib/remHomeStore.js";
import { replyToRemMessage } from "../lib/remComposer.js";
import { collapsedConversationGroups, conversationThreadMessages, filterConversationThreads, groupConversationThreads, mineConversationsOnly, needsThreadLoad, saveMineConversationsOnly, threadPeople, toggleConversationGroup } from "../lib/remConversations.js";
import { messageStamp, repliesLabel, workStatus } from "../lib/remHome.js";
import { replyTarget } from "../lib/remRich.js";
import { hasAddedRems, remById } from "../lib/rems.js";
import { useMinuteClock } from "../lib/timeText.js";
import "./RemHome.css";

// Reply under a message here, or at the end of a thread, puts the reply's quote in Rem's
// message box in the main area and the cursor after it: the pane itself has no message box.
function replyFromPane(message) {
  showRemMessage(message.id);
  replyToRemMessage(replyTarget(message));
}

// The side pane beside Rem's chat while the Rem plugin is open: the conversation threads,
// listed like Rem threads (Pinned, For you, Unread, Read), newest activity first. For you holds
// the unread threads you started or replied in. Each section's header opens and closes it.
// Mine, in the header, lists only the threads you started or replied in, read or not; the Rem
// picked at the top of Rem's chat lists only the threads it wrote in. It only reads, apart
// from pinning, renaming, marking read and Reply, which writes in the main message box.
// [onShowThreads] brings back the Rem threads list. [onOpenLink] opens a file or page a message
// links to, as it does in Rem's chat.
export default function RemConversations({ onShowThreads, onOpenLink }) {
  const store = useRemHome();
  const now = useMinuteClock(30000);
  const [openId, setOpenId] = useState(null);
  // The thread opened last stays marked in the list, and Back puts the focus on it.
  const [lastId, setLastId] = useState(null);
  const [focusId, setFocusId] = useState(null);
  // Closed sections stay closed while a thread is open, and the next time the pane shows.
  const [collapsed, setCollapsed] = useState(() => collapsedConversationGroups());
  const toggleGroup = name => setCollapsed(current => toggleConversationGroup(current, name));
  // Mine stays on after the pane closes and the app restarts, as closed sections do.
  const [mine, setMine] = useState(() => mineConversationsOnly());
  const toggleMine = () => setMine(current => saveMineConversationsOnly(!current));
  const threads = store.conversationThreads;
  // The Rem picked at the top of Rem's chat, as the chat and the Rem sidebar use it.
  const remId = hasAddedRems(store.rems) && store.rems.some(rem => rem.id === store.remFilter) ? store.remFilter : null;
  const picked = remId ? remById(store.rems, remId) : null;
  const shown = useMemo(() => filterConversationThreads(threads, { mine, remId }), [threads, mine, remId]);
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
      {open ? null : <button type="button" className="rem-conversations-mine" aria-pressed={mine} onClick={toggleMine}
        title={mine ? "Show every conversation thread" : "Show only the conversation threads you started or replied in"}>
        {mine ? <Check size={13} aria-hidden="true" /> : <User size={13} aria-hidden="true" />}Mine<span className="sr-only">: only conversation threads you started or replied in</span>
      </button>}
      <button type="button" className="rem-side-icon" aria-label="Show Rem threads" title="Show Rem threads" onClick={onShowThreads}><ListTree size={16} aria-hidden="true" /></button>
    </div>
    <div className="rem-conversations-scroll workflow-scrollbar">
      {open ? <ConversationThread thread={open} store={store} now={now} onOpenLink={onOpenLink} />
        : <>
          {picked ? <p className="rem-conversations-showing" role="status">Showing {picked.name}<span aria-hidden="true"> · </span>
            <button type="button" onClick={() => setRemFilter(null)}>Show everyone</button></p> : null}
          <ConversationList threads={shown} total={threads.length} now={now} loading={store.status === "loading"} onOpen={openThread} marks={marks}
            collapsed={collapsed} onToggle={toggleGroup} mine={mine} picked={picked} onShowAll={toggleMine} />
        </>}
    </div>
  </section>;
}

// [threads] are those Mine and the picked Rem leave; [total] counts every listed thread.
function ConversationList({ threads, total, now, loading, onOpen, marks, collapsed, onToggle, mine = false, picked = null, onShowAll }) {
  const groups = useMemo(() => groupConversationThreads(threads), [threads]);
  if (!total) {
    return <p className="rem-conversations-empty">{loading ? "Checking in with Rem…" : "No conversation threads yet. Reply to a message in Rem's chat and it starts one here."}</p>;
  }
  if (!threads.length) {
    const words = mine
      ? picked ? `You haven't started or replied in a conversation thread with ${picked.name} yet.` : "You haven't started or replied in a conversation thread yet."
      : `${picked?.name || "Rem"} hasn't written in a conversation thread yet.`;
    return <div className="rem-conversations-empty text-center">
      <p>{words}</p>
      {mine ? <button type="button" className="rem-conversations-show-all" onClick={onShowAll}>Show every conversation thread</button> : null}
    </div>;
  }
  // Mark all read clears For you and Unread together. It sits on the first of the two shown.
  const unread = [...groups.forYou, ...groups.unread];
  const markAll = <button type="button" className="rem-thread-group-action" title="Mark all as read"
    aria-label={`Mark all ${unread.length} unread conversation ${unread.length === 1 ? "thread" : "threads"} as read`}
    onClick={() => { for (const thread of unread) void changeConversationThread(thread.id, { read: true }); }}><CheckCheck aria-hidden="true" size={12} />Mark all read</button>;
  const shared = { now, onOpen, marks, collapsed, onToggle };
  return <div className="rem-thread-sections">
    {groups.pinned.length ? <ConversationGroup name="pinned" label="Pinned" icon={<Pin aria-hidden="true" size={12} />} threads={groups.pinned} {...shared} /> : null}
    {groups.forYou.length ? <ConversationGroup name="for-you" label="For you" icon={<User aria-hidden="true" size={12} />} threads={groups.forYou} {...shared}
      action={markAll} /> : null}
    {groups.unread.length ? <ConversationGroup name="unread" label="Unread" icon={<span aria-hidden="true" className="rem-conversation-dot" />} threads={groups.unread} {...shared}
      action={groups.forYou.length ? null : markAll} /> : null}
    <ConversationGroup name="read" label="Read" icon={<Check aria-hidden="true" size={12} />} threads={groups.read} {...shared} />
  </div>;
}

// One section. Its header opens and closes it; closed, it keeps its count and Mark all read.
function ConversationGroup({ name, label, icon, threads, now, onOpen, marks, collapsed, onToggle, action = null }) {
  const [shown, setShown] = useState(15);
  const bodyId = useId();
  const open = !collapsed.has(name);
  return <section aria-label={`${label} conversation threads`} className="rem-thread-group" data-thread-group={name} data-collapsed={open ? undefined : "true"}>
    <div className="rem-thread-group-header">
      <h3 className="rem-thread-group-heading">
        <button type="button" className="rem-thread-group-toggle" aria-expanded={open} aria-controls={bodyId}
          title={open ? `Hide ${label.toLowerCase()} conversation threads` : `Show ${label.toLowerCase()} conversation threads`} onClick={() => onToggle(name)}>
          <span className="grid h-3.5 w-3.5 shrink-0 place-items-center">{icon}</span>
          <span>{label}</span>
          <span className="rem-thread-count">{threads.length}<span className="sr-only">{threads.length === 1 ? " thread" : " threads"}</span></span>
          <ChevronDown aria-hidden="true" size={13} className="rem-thread-group-caret" />
        </button>
      </h3>
      {action}
    </div>
    {open ? <div id={bodyId}>
      {threads.length ? <ul className="rem-conversation-rows">
        {threads.slice(0, shown).map(thread => <ConversationRow key={thread.id} thread={thread} now={now} onOpen={onOpen} current={thread.id === marks.current}
                  focus={thread.id === marks.focusId} onFocused={marks.onFocused} />)}
      </ul> : <p className="rem-conversations-empty text-center">No read conversation threads.</p>}
      {threads.length > shown ? <button type="button" className="rem-conversation-more" onClick={() => setShown(shown + 15)}>Show older conversation threads ({threads.length - shown})</button> : null}
    </div> : null}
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
function ConversationThread({ thread, store, now, onOpenLink }) {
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
  // Ticket keys show as pills that open the board, as in Rem's chat.
  const tickets = { ...store.olderTickets, ...store.taskTickets, ...store.chatTickets };
  return <div className="rem-conversation-thread">
    <ol>{messages.map(message => <ThreadMessage key={message.id} message={message} store={store} now={now} tickets={tickets} onOpenLink={onOpenLink} />)}</ol>
    <button type="button" className="rem-conversation-reply-all" onClick={() => replyFromPane(root)}><Reply size={14} aria-hidden="true" />Reply</button>
  </div>;
}

// One message as Rem's chat shows it, smaller: Rem's words as Markdown with its file mentions,
// ticket keys and links, yours as you wrote them, the files it links as tiles, and its task as
// a button that opens the task. A long message folds with Show more, apart from the chat's
// own fold, so opening one here leaves the chat's copy as it was.
function ThreadMessage({ message, store, now, tickets, onOpenLink }) {
  const rem = message.role === "user" ? null : remById(store.rems, message.rem_id || "rem", store.remsFormer);
  const author = rem ? rem.name || "Rem" : "You";
  const stamp = messageStamp(message.created_at, now);
  const work = message.work ? workStatus(message.work, store.tasks) : null;
  const body = String(message.body || "").trim();
  return <li className="rem-conversation-message" data-role={message.role === "user" ? "user" : "rem"} data-message-id={message.id}>
    <div className="rem-conversation-meta">{rem ? <RemPicture rem={rem} size={18} /> : null}<strong>{author}</strong>{stamp ? <time dateTime={stamp.iso}>{stamp.label}</time> : null}</div>
    <MessageGallery>
      {body ? <div className="rem-conversation-body"><FoldableText id={`conversations:${message.id}`}>
        {rem ? <MarkdownContent onOpenRelativeLink={onOpenLink} compact className="rem-markdown" fileMentions={message.file_mentions}
          loadWebImages={Boolean(message.sources?.length || message.result?.sources?.length)} tickets={tickets} value={body} />
          : <p className="rem-conversation-text">{body}</p>}
      </FoldableText></div> : null}
      {message.linked_files?.length ? <div role="group" aria-label="Linked files"><MessageAttachments attachments={message.linked_files} onOpenLink={onOpenLink} htmlRows /></div> : null}
    </MessageGallery>
    {work ? <button type="button" className="rem-conversation-task" data-tone={work.tone} disabled={!work.task} onClick={() => work.task && openTaskSheet(work.task.id)}
      title={work.task ? "Task details" : work.deleted ? "This task was deleted" : undefined}>{work.title} · {work.label}</button> : null}
    {!message.pending && !message.failed ? <button type="button" className="rem-conversation-reply" onClick={() => replyFromPane(message)} aria-label={`Reply to ${author}'s message`}>
      <Reply size={12} aria-hidden="true" />Reply
    </button> : null}
  </li>;
}
