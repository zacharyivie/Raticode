import { useCallback, useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from "react";
import { ArrowLeft, Check, CheckCheck, ChevronDown, ListTree, MessageSquare, MessagesSquare, MoreVertical, Pin, Reply, Search, User, X } from "lucide-react";
import { MessageAttachments } from "./ChatComposer.jsx";
import EarlierReplies from "./EarlierReplies.jsx";
import MarkdownContent from "./MarkdownContent.jsx";
import { MessageGallery } from "./MessageGallery.jsx";
import RemPicture from "./RemPicture.jsx";
import SteadySpinner from "./SteadySpinner.jsx";
import { OutcomeGlyph, RemMenu } from "./RemHomeParts.jsx";
import { ReplyFiles } from "./RemMedia.jsx";
import { FoldableText } from "./RemRichParts.jsx";
import { changeConversationThread, loadConversationThread, markConversationThreadsRead, openTaskSheet, renameConversationThread, searchConversationNames, setRemFilter, showRemMessage, useRemHome } from "../lib/remHomeStore.js";
import { replyToRemMessage } from "../lib/remComposer.js";
import { collapsedConversationGroups, conversationReadTarget, conversationThreadMessages, filterConversationThreads, groupConversationThreads, mineConversationsOnly, needsThreadLoad, saveMineConversationsOnly, threadPeople, threadPreviewMessage, toggleConversationGroup, useConversationLink, useConversationTickets, useConversationVisibility, useWindowAttention, windowAttentive } from "../lib/remConversations.js";
import { messageStamp, repliesLabel, workStatus } from "../lib/remHome.js";
import { followsAfterScroll, gapToEnd, wheelLeavesEnd } from "../lib/remScroll.js";
import { replyTarget } from "../lib/remRich.js";
import { hasAddedRems, remById } from "../lib/rems.js";
import { useMinuteClock } from "../lib/timeText.js";
import "./RemHome.css";

// Reply under a message here, or at the end of a thread, puts the reply's quote in Rem's
// message box in the main area and the cursor after it: the pane itself has no message box.
function replyFromPane(message) {
  const rootId = message.reply_root || message.id;
  showRemMessage(message.id, { rootId });
  replyToRemMessage(replyTarget(message), rootId);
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
  const [selected, setSelected] = useState(null);
  const openId = selected?.id;
  const [query, setQuery] = useState("");
  const input = useRef(null);
  // The thread opened last stays marked in the list, and Back puts the focus on it.
  const [lastId, setLastId] = useState(null);
  const [focusId, setFocusId] = useState(null);
  // Keep each draft with its conversation across polls, section changes and navigation.
  const [edits, setEdits] = useState(() => new Map());
  const updateEdit = (id, previous, next) => setEdits(current => {
    // A late response belongs only to the save that sent it.
    if (current.get(id) !== previous) return current;
    const updated = new Map(current);
    if (next) updated.set(id, next);
    else updated.delete(id);
    return updated;
  });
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
  const words = query.trim();
  const search = useConversationSearch(words, mine, remId);
  const open = !selected || words ? selected : threads.find(thread => thread.id === openId) || selected;
  const scrollRef = useRef(null);
  const follow = useFollowEnd(scrollRef, openId);
  // Where the list was scrolled when a thread opened, so Back finds it there.
  const listTop = useRef(0);
  const openThread = thread => {
    listTop.current = scrollRef.current?.scrollTop || 0;
    setSelected(thread);
    setLastId(thread.id);
    // A name match can be years back. Read it in the pane without paging the chat back too.
    if (!words) showRemMessage(thread.id);
  };
  const back = () => { setFocusId(lastId); setSelected(null); };
  useLayoutEffect(() => { listTop.current = 0; }, [words, mine, remId]);
  useLayoutEffect(() => {
    if (scrollRef.current && !openId) scrollRef.current.scrollTop = listTop.current;
  }, [words, mine, remId, openId]);
  const clear = () => { setQuery(""); input.current?.focus(); };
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
    {!open ? <div className="rem-search-bar">
      <Search size={15} aria-hidden="true" />
      <input ref={input} className="studio-search-input" type="search" maxLength={200} aria-label="Search conversation names" placeholder="Search conversation names"
        value={query} onChange={event => setQuery(event.target.value)}
        onKeyDown={event => { if (event.key === "Escape" && query) { event.stopPropagation(); clear(); } }} />
      {query ? <button className="rem-search-clear" type="button" aria-label="Clear search" onClick={clear}><X size={15} aria-hidden="true" /></button> : null}
    </div> : null}
    <div ref={scrollRef} className="rem-conversations-scroll workflow-scrollbar" onScroll={follow.onScroll} onWheel={follow.onWheel}>
      {open ? <ConversationThread key={open.id} thread={open} onRead={search.read} store={store} now={now} onOpenLink={onOpenLink} scrollRef={scrollRef} pinned={follow.pinned} />
        : <>
          {picked ? <p className="rem-conversations-showing" role="status">Showing {picked.name}<span aria-hidden="true"> · </span>
            <button type="button" onClick={() => setRemFilter(null)}>Show everyone</button></p> : null}
          {words ? <ConversationMatches search={search} now={now} onOpen={openThread} marks={marks} />
            : <ConversationList threads={shown} total={threads.length} now={now} loading={store.status === "loading"} onOpen={openThread} marks={marks}
            edits={edits} updateEdit={updateEdit} collapsed={collapsed} onToggle={toggleGroup} mine={mine} picked={picked} onShowAll={toggleMine} />}
        </>}
    </div>
  </section>;
}

// Keep results while a thread covers them. Changing a filter discards both the cursor
// and any late reply, even if the user has already typed the same words again.
function useConversationSearch(words, mine, remId) {
  const filters = useMemo(() => ({ words, mine, remId }), [words, mine, remId]);
  const [page, setPage] = useState(null);
  const [request, setRequest] = useState(null);
  const current = page?.filters === filters ? page : null;
  const before = request?.filters === filters ? request.before : null;
  useEffect(() => {
    const { words, mine, remId } = filters;
    if (!words) return;
    let active = true;
    const timer = setTimeout(async () => {
      try {
        const result = await searchConversationNames(words, { mine, remId, before });
        if (!active) return;
        setPage(previous => {
          const rows = before && previous?.filters === filters ? previous.rows : [];
          const unique = new Map([...rows, ...result.conversation_threads].map(thread => [thread.id, thread]));
          return { filters, request, rows: [...unique.values()], next: result.next };
        });
      } catch {
        if (active) setPage(previous => ({ filters, request, failed: true, rows: previous?.filters === filters ? previous.rows : [] }));
      }
    }, before ? 0 : 250);
    return () => { active = false; clearTimeout(timer); };
  }, [filters, request, before]);
  const read = useCallback(thread => {
    setPage(previous => previous && { ...previous, rows: previous.rows.map(row =>
      row.id === thread.id && row.seq === thread.seq ? { ...row, unread: false, for_you: false } : row) });
  }, []);
  return { ...current, read, loading: !current || current.request !== request,
    more: () => setRequest({ filters, before: current?.failed ? before : current?.next }) };
}

function ConversationMatches({ search, now, onOpen, marks }) {
  return <>
    <ul className="rem-conversation-rows">
      {search.rows?.map(thread => <ConversationRow key={thread.id} thread={thread} now={now} onOpen={onOpen} match
        current={thread.id === marks.current} focus={thread.id === marks.focusId} onFocused={marks.onFocused} />)}
    </ul>
    {search.loading ? <p className="rem-search-state" role="status">Searching conversation names…</p>
      : search.failed ? <p className="rem-search-state" role="alert">Couldn't search conversation names.<button type="button" onClick={search.more}>Retry</button></p>
        : !search.rows.length ? <p className="rem-search-state" role="status">No matching conversation names.</p>
          : search.next ? <button type="button" className="rem-conversation-more" onClick={search.more}>Show more matches</button> : null}
  </>;
}

// While a thread shows in [scrollRef], the pane keeps its newest message in view, as Rem's
// chat does: the thread opens at its end, stays there while its replies load and its pictures
// lay out, and follows new messages until you scroll up; scrolling back to the end follows
// again. [openId] is the open thread's ID, or null while the list shows.
function useFollowEnd(scrollRef, openId) {
  const pinned = useRef(true);
  const last = useRef(null);
  const toEnd = useCallback(() => {
    const element = scrollRef.current;
    if (openId && element && pinned.current) element.scrollTop = element.scrollHeight;
  }, [scrollRef, openId]);
  // Each thread opened starts at its end.
  useLayoutEffect(() => { pinned.current = true; last.current = null; }, [openId]);
  // Every change, such as a new reply or the thread's messages arriving, keeps the end in view.
  useLayoutEffect(toEnd);
  useEffect(() => {
    const inner = scrollRef.current?.firstElementChild;
    if (!openId || !inner || typeof ResizeObserver === "undefined") return undefined;
    const observer = new ResizeObserver(toEnd);
    observer.observe(inner);
    return () => observer.disconnect();
  }, [scrollRef, openId, toEnd]);
  return {
    pinned,
    onScroll: event => {
      if (!openId) return;
      const element = event.currentTarget;
      const position = { top: element.scrollTop, gap: gapToEnd(element) };
      pinned.current = followsAfterScroll(pinned.current, position, last.current);
      last.current = position;
    },
    onWheel: event => { if (openId && wheelLeavesEnd(event, scrollRef.current)) pinned.current = false; },
  };
}

// [threads] are those Mine and the picked Rem leave; [total] counts every listed thread.
function ConversationList({ threads, total, now, loading, onOpen, marks, collapsed, onToggle, edits, updateEdit, mine = false, picked = null, onShowAll }) {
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
    onClick={() => void markConversationThreadsRead(unread)}><CheckCheck aria-hidden="true" size={12} />Mark all read</button>;
  const shared = { now, onOpen, marks, collapsed, onToggle, edits, updateEdit };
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
function ConversationGroup({ name, label, icon, threads, now, onOpen, marks, collapsed, onToggle, edits, updateEdit, action = null }) {
  const [shown, setShown] = useState(15);
  const bodyId = useId();
  const open = !collapsed.has(name);
  // A refresh can move an editor into a closed section or beyond the visible page.
  // Keep just those editors visible without changing which sections the user closed.
  const limit = open ? shown : 0;
  const rows = edits.size ? threads.filter((thread, index) => index < limit || edits.has(thread.id)) : threads.slice(0, limit);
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
    {open || rows.length ? <div id={bodyId}>
      {rows.length ? <ul className="rem-conversation-rows">
        {rows.map(thread => edits.has(thread.id)
          ? <RenameConversation key={thread.id} thread={thread} edit={edits.get(thread.id)} updateEdit={updateEdit} />
          : <ConversationRow key={thread.id} thread={thread} now={now} onOpen={onOpen}
              onRename={() => updateEdit(thread.id, undefined, startRename(thread.title))}
              current={thread.id === marks.current} focus={thread.id === marks.focusId} onFocused={marks.onFocused} />)}
      </ul> : <p className="rem-conversations-empty text-center">No read conversation threads.</p>}
      {open && threads.length > rows.length ? <button type="button" className="rem-conversation-more" onClick={() => setShown(shown + 15)}>Show older conversation threads ({threads.length - rows.length})</button> : null}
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

function ConversationRow({ thread, now, onOpen, onRename, match = false, current = false, focus = false, onFocused }) {
  const button = useRef(null);
  useEffect(() => {
    if (!focus || !button.current) return;
    button.current.focus();
    onFocused?.();
  }, [focus, onFocused]);
  const { rems, remsFormer } = useRemHome();
  const people = useMemo(() => threadPeople(thread, rems, remsFormer), [thread, rems, remsFormer]);
  const stamp = messageStamp(thread.updated_at, now);
  const starter = people.starter;
  return <li className="rem-conversation-row" data-thread-id={thread.id} data-unread={thread.unread || undefined} data-current={current || undefined}>
    <button ref={button} type="button" className="rem-conversation-open" onClick={() => onOpen(thread)} title={thread.title} aria-current={current ? "true" : undefined}>
      <span className="rem-conversation-line">
        <strong className="rem-conversation-title" data-unread={thread.unread || undefined}>{thread.title}</strong>
        {stamp ? <time className="rem-conversation-time" dateTime={stamp.iso}>{stamp.label}</time> : null}
      </span>
      <span className="rem-conversation-line">
        {match && thread.pinned ? <Pin size={13} aria-label="Pinned" /> : null}
        <ThreadPictures {...people} />
        {starter ? <span className="rem-conversation-starter" data-by={starter.rem ? "rem" : "user"} title={`Started by ${starter.label}`}>
          <span className="sr-only">Started by </span>{starter.label}
        </span> : null}
        <span className="rem-conversation-replies"><MessageSquare size={12} aria-hidden="true" />{repliesLabel(thread.replies)}</span>
        {thread.running ? <span className="rem-conversation-state" title="Tasks running"><SteadySpinner aria-hidden="true" className="motion-safe:animate-spin" size={13} /><span className="sr-only">Tasks running</span></span>
          : thread.unread ? <span className="rem-conversation-state" title="New activity"><span aria-hidden="true" className="rem-conversation-dot" /><span className="sr-only">Unread</span></span> : null}
      </span>
    </button>
    {match ? null : <RemMenu label={`Options for ${thread.title}`} className="rem-conversation-menu" trigger={<MoreVertical size={15} aria-hidden="true" />} items={[
      { label: "Rename", onSelect: onRename },
      { label: thread.unread ? "Mark as read" : "Mark as unread", onSelect: () => void changeConversationThread(thread, { read: thread.unread }) },
      { label: thread.pinned ? "Unpin" : "Pin", onSelect: () => void changeConversationThread(thread, { pinned: !thread.pinned }) },
    ]} />}
  </li>;
}

function startRename(title) {
  // Moving between sections remounts the input. Only the first mount after
  // choosing Rename may take focus, or Enter could submit the wrong draft.
  let opened = false;
  return {
    original: title, name: title,
    focusOnOpen(input) {
      if (!input || opened) return;
      opened = true;
      input.focus();
      input.select?.();
    },
  };
}

function RenameConversation({ thread, edit, updateEdit }) {
  const { id } = thread;
  const { original, name, saving, failure } = edit;
  const setEdit = next => updateEdit(id, edit, next);
  const changed = original !== thread.title;
  const replace = changed && Boolean(failure);
  const expected = replace ? thread.title : original;
  const cancel = () => { if (!saving) setEdit(null); };
  const save = async event => {
    event.preventDefault();
    if (saving) return;
    const title = name.trim().replace(/\s+/gu, " ");
    if (title === original || title === thread.title) return cancel();
    if (changed && !replace) return setEdit({ ...edit, failure: "The name changed." });
    const pending = { ...edit, saving: true };
    setEdit(pending);
    try {
      await renameConversationThread(id, title, expected);
      updateEdit(id, pending, null);
    } catch (error) {
      updateEdit(id, pending, { ...edit, attempted: expected, failure: error.message });
    }
  };
  return <li className="rem-conversation-row" data-renaming="true">
    <form className="rem-conversation-rename" aria-label={`Rename ${thread.title}`} onSubmit={save}>
      <input aria-label="Conversation thread name" ref={edit.focusOnOpen} maxLength={160} readOnly={saving} value={name}
        onChange={event => setEdit({ ...edit, name: event.target.value })}
        onKeyDown={event => { if (event.key === "Escape") { event.stopPropagation(); cancel(); } }} />
      <button type="submit" disabled={saving}>{saving ? "Saving…" : replace ? "Replace" : "Save"}</button>
      <button type="button" disabled={saving} aria-label="Cancel rename" title="Cancel rename" onClick={cancel}><X size={15} aria-hidden="true" /></button>
    </form>
    {failure ? <p className="rem-conversation-rename-hint" role="alert">
      {replace && edit.attempted !== thread.title ? <>The name changed to <strong>“{thread.title}”</strong>.</> : <>{failure}<br />Last seen here: <strong>{thread.title}</strong></>}
    </p> : <p className="rem-conversation-rename-hint">Clear the name to use the first message or the objective name.</p>}
  </li>;
}

// One conversation thread, read only: its first message and every reply, each with Reply,
// and Reply at the end for the thread's first message. It opens at its newest message
// (useFollowEnd).
function ConversationThread({ thread, store, now, onOpenLink, onRead, scrollRef, pinned }) {
  const messages = useMemo(() => conversationThreadMessages(thread.id, store.messages, store.replyExtras), [thread.id, store.messages, store.replyExtras]);
  // The row selected at open owns this read. A poll during Retry can already list a later reply.
  const [selected] = useState(thread);
  const target = useMemo(() => selected.unread ? conversationReadTarget(selected, messages) : null, [messages, selected]);
  const missing = needsThreadLoad(thread.id, store.messages, store.replyExtras) || (selected.unread && !target);
  const [attempt, setAttempt] = useState(0);
  const [finished, setFinished] = useState(false);
  useEffect(() => {
    if (!missing || store.status === "loading") return;
    let gone = false;
    setFinished(false);
    // Even a successful response can be incomplete. Only the rows below can confirm a read.
    const done = () => { if (!gone) setFinished(true); };
    loadConversationThread(thread.id).then(done, done);
    return () => { gone = true; };
  }, [missing, thread.id, store.status, attempt]);
  const list = useRef(null);
  const [visible, setVisible] = useState();
  const see = useCallback((root, id) => setVisible(id), []);
  useConversationVisibility(list, thread.id, target?.id, see);
  const attention = useWindowAttention();
  const marked = useRef(false);
  useEffect(() => {
    if (store.status !== "ready" || !thread.unread || marked.current || !visible || visible !== target?.id || !windowAttentive()) return;
    marked.current = true;
    void changeConversationThread(selected, { read: true }).then(saved => { if (saved) onRead(selected); });
  }, [store.status, thread.unread, selected, target, visible, attention, onRead]);
  // Until its messages arrive, the thread shows its first message as the list knows it.
  const root = messages[0];
  const replies = messages.slice(1);
  // Ticket keys show as pills that open the board, as in Rem's chat.
  const tickets = useConversationTickets(store);
  const openLink = useConversationLink(onOpenLink);
  return <div className="rem-conversation-thread">
    <ol ref={list}>
      <ThreadMessage message={root || threadPreviewMessage(thread)} store={store} now={now} tickets={tickets} onOpenLink={onOpenLink && openLink} />
      {root ? <EarlierReplies as="li" root={root} replies={replies} thread={thread} scrollRef={scrollRef} pinned={pinned} /> : null}
      {replies.map(message => <ThreadMessage key={message.id} message={message} store={store} now={now} tickets={tickets} onOpenLink={onOpenLink && openLink} />)}
    </ol>
    {missing ? <div className="rem-conversations-empty" role="status">
      {finished ? <><p>Couldn't load this conversation thread.</p>
        <button type="button" className="rem-conversations-show-all" onClick={() => setAttempt(value => value + 1)}>Retry</button></>
        : "Loading the replies…"}
    </div> : null}
    {root ? <button type="button" className="rem-conversation-reply-all" onClick={() => replyFromPane(root)}><Reply size={14} aria-hidden="true" />Reply</button> : null}
  </div>;
}

// One message as Rem's chat shows it, smaller: Rem's words as Markdown with its file mentions,
// ticket keys and links, yours as you wrote them, attachments and sent files, linked files
// as chips, and a button for the task. A long message folds with Show more, apart from the chat's
// own fold, so opening one here leaves the chat's copy as it was.
function ThreadMessage({ message, store, now, tickets, onOpenLink }) {
  const rem = message.role === "user" ? null : remById(store.rems, message.rem_id || "rem", store.remsFormer);
  const author = rem ? rem.name || "Rem" : "You";
  const stamp = messageStamp(message.created_at, now);
  const work = message.work ? workStatus(message.work, store.tasks) : null;
  const body = String(message.body || "").trim();
  const links = message.linked_files?.filter(link => !link.path || !message.files?.some(file => file.path === link.path));
  return <li className="rem-conversation-message" data-role={message.role === "user" ? "user" : "rem"} data-message-id={message.id}>
    <div className="rem-conversation-meta">{rem ? <RemPicture rem={rem} size={18} /> : null}<strong>{author}</strong>{stamp ? <time dateTime={stamp.iso}>{stamp.label}</time> : null}</div>
    <MessageGallery>
      {body ? <div className="rem-conversation-body"><FoldableText id={`conversations:${message.id}`}>
        {rem ? <MarkdownContent onOpenRelativeLink={onOpenLink} compact className="rem-markdown" fileMentions={message.file_mentions}
          loadWebImages={Boolean(message.sources?.length || message.result?.sources?.length)} tickets={tickets} value={body} />
          : <p className="rem-conversation-text">{body}</p>}
      </FoldableText></div> : null}
      {message.attachments?.length ? <MessageAttachments attachments={message.attachments} onOpenLink={onOpenLink} /> : null}
      {message.files?.length ? <ReplyFiles files={message.files} onOpenLink={onOpenLink} /> : null}
      {links?.length ? <div role="group" aria-label="Linked files"><MessageAttachments attachments={links} onOpenLink={onOpenLink} htmlRows compact /></div> : null}
    </MessageGallery>
    {work ? <button type="button" className="rem-conversation-task" data-tone={work.tone} disabled={!work.taskId} onClick={() => work.taskId && openTaskSheet(work.taskId)}
      title={work.taskId ? "Task details" : undefined}>
      {work.state === "waiting" ? <OutcomeGlyph status={work} size={13} /> : null}
      {work.title} · {work.label}
    </button> : null}
    {!message.pending && !message.failed ? <button type="button" className="rem-conversation-reply" onClick={() => replyFromPane(message)} aria-label={`Reply to ${author}'s message`}>
      <Reply size={12} aria-hidden="true" />Reply
    </button> : null}
  </li>;
}
