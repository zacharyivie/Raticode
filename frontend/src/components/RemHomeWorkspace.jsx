import { Fragment, memo, useCallback, useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from "react";
import { ArrowDown, Brain, Check, CheckCheck, ChevronUp, MessageSquare, MoreHorizontal, Paperclip, Pencil, Search, Settings, Settings2, ShieldCheck, Sparkles, Trash2, Undo2, X } from "lucide-react";
import ChatComposer, { MessageAttachments } from "./ChatComposer.jsx";
import MarkdownContent from "./MarkdownContent.jsx";
import RatFaceIcon from "./RatFaceIcon.jsx";
import RemAvatar from "./RemAvatar.jsx";
import RemPicture from "./RemPicture.jsx";
import RemStrip from "./RemStrip.jsx";
import { belongsTo, completeMention, hasAddedRems, mentionAt, mentionKey, mentionMatches, otherReplies, remById, remOf, replyingLanes, replyingRems, routedNote, routedTo, showsRemNames, startsRun, waitingRems } from "../lib/rems.js";
import RemMemoryPanel, { MemoryNote } from "./RemMemoryPanel.jsx";
import RemChatSearch from "./RemChatSearch.jsx";
// Files on a reply; a paired phone that asked receives them too.
import { ReplyFiles } from "./RemMedia.jsx";
import { MessageGallery } from "./MessageGallery.jsx";
import { OutcomeGlyph, RemMenu, typeLabel } from "./RemHomeParts.jsx";
import { WorkflowDraftForMessage } from "./RemWorkflowDraft.jsx";
import { DecisionCard, DecisionEditCard } from "./RemDecisions.jsx";
import { FoldPinContext, FoldableText, revealFold, FollowUps, MessageActions, MessageDetails, NewMessagesPill, ProgressSteps, ReplyQuote, ResultActions, ResultCard } from "./RemRichParts.jsx";
import { ALREADY_READ, EDITING_UNREAD, WAITING_LABEL, bodyWithoutCardLinks, cancellableReply, editableCancelledRequest, editableUnread, latestRemMessageId, newestEditableMessage, latestSuggestionMessageId, readCountdown, readCountdownText, turnStatus } from "../lib/remRich.js";
import { selfWorkVerifiedLine } from "../lib/verifiedWork.js";
import { criteriaSummary, messageStamp, repliesLabel, replyGroups, replyRows, replySummary, rowsByDay, selfWorkReportItems, selfWorkReportStats, latestWorkMessageIds, taskResultMessageIds, workStatus, workingCounts } from "../lib/remHome.js";
import { cardTickets } from "../lib/ticketMentions.js";
import { TicketPills } from "./TicketPill.jsx";
import AwayReport from "./RemAwayReport.jsx";
import { JUMP_HOLD_MS, followsAfterScroll, gapToEnd, readingPlace, restoreReadingPlace, wheelLeavesEnd } from "../lib/remScroll.js";
import { searchWords } from "../lib/remSearch.js";
import { threadsReadInChat, unreadThreadIds, windowAttentive } from "../lib/remConversations.js";
import { cancelRemReply, changeConversationThread, clearRemHistory, connectRemHome, dismissNotice, editCancelledRemMessage, editRemMessage, editUnreadRemMessage, loadEarlierRemMessages, loadRemHomeFixture, noteRemTyping, openRemThread, openTaskSheet, readRemNow, resetRemHomeStore, retryRemMessage, sendRemMessage, setRemFilter, suggestMessage, takeBackRemMessage, useRemHome } from "../lib/remHomeStore.js";
import { openSelfWorkSettings } from "../lib/remKanban.js";
import { applyRemComposerRequest, attachToRemComposer, restoreRemComposerDraft, updateRemComposer, useRemComposerState } from "../lib/remComposer.js";
import { clipboardAttachmentFiles, largePasteFile, transferContainsFiles } from "../lib/chatAttachments.js";
import { copiedFilePaths, readFileAttachments } from "../lib/fileAttachments.js";
import { ScreenButton, ScreenSentChip, ScreenTile, screenNote } from "./ScreenContext.jsx";
import { providerProblem, remChatProviderId, remProviderProblemText } from "../lib/remProviderStatus.js";
import { apiUrl } from "../lib/api";
import "./RemHome.css";

const SUGGESTIONS = [
  "What's running right now?",
  "Research a topic and save a report",
  "Every Monday, check for failed workflow runs",
  "Remind me Friday to send the release notes",
];
const devPreview = Boolean(import.meta.env?.DEV);

// Scrolling up to within this many pixels of the top loads earlier messages.
const EARLIER_MARGIN = 240;

// Rows of messages without a task card get this instead of the task list, so a
// task update doesn't re-render them.
const NO_TASKS = [];

// Each task-card row gets a list holding only its own task, kept while that task
// is unchanged, so a poll re-renders just the rows whose task moved.
function useTaskLists(tasks) {
  const cache = useRef(new Map());
  return useMemo(() => {
    const next = new Map();
    for (const task of tasks) {
      const old = cache.current.get(task.id);
      next.set(task.id, old?.[0] === task ? old : [task]);
    }
    cache.current = next;
    return next;
  }, [tasks]);
}

export default function RemHomeWorkspace({ avatar = {}, onOpenLink, onOpenSettings, remProvider = null }) {
  const store = useRemHome();
  // The app passes a new function on every render; a stable one keeps message rows cached.
  const openLinkRef = useRef(onOpenLink);
  useLayoutEffect(() => { openLinkRef.current = onOpenLink; });
  const openLink = useCallback(href => openLinkRef.current?.(href), []);
  const [confirmClear, setConfirmClear] = useState(false);
  const [showMemories, setShowMemories] = useState(false);
  const [messageFocus, setMessageFocus] = useState(null);
  const showMessage = useCallback(id => setMessageFocus({ id }), []);
  const [searching, setSearching] = useState(false);
  const searchButton = useRef(null);
  const canSearch = store.status === "ready" && !store.fixture;
  // Closing search hands focus back to its button; the chat stays where it was.
  const closeSearch = useCallback(() => { setSearching(false); window.setTimeout(() => searchButton.current?.focus?.(), 0); }, []);
  // A result jumps to its message, opens it if it is folded and marks it for a moment.
  const jumpToResult = useCallback((id, query = "") => { setSearching(false); revealFold(id); setMessageFocus({ id, found: true, words: searchWords(query) }); }, []);
  // "View in conversation" in an opened task (in the Rem sidebar) lands here.
  useEffect(() => { if (store.messageRequest) setMessageFocus({ id: store.messageRequest.id }); }, [store.messageRequest]);
  useEffect(() => connectRemHome(), []);
  const now = useNow();
  const replying = store.conversation?.turn_state === "replying";
  // Rem waits to read the user's unread messages together until they stop typing.
  const waiting = store.conversation?.turn_state === "waiting";
  const working = useMemo(() => workingCounts(store.tasks, now), [store.tasks, now]);
  const added = hasAddedRems(store.rems);
  // The Rem whose messages the chat shows, from the pictures at the top; gone Rems show everyone.
  const filter = added && store.rems.some(rem => rem.id === store.remFilter) ? store.remFilter : null;
  const filtered = filter ? remById(store.rems, filter) : null;
  return <section className="rem-home" aria-label="Rem" onKeyDown={event => {
    // Ctrl+F (Cmd+F on a Mac) inside Rem's chat searches it.
    if ((event.ctrlKey || event.metaKey) && !event.altKey && !event.shiftKey && event.key.toLowerCase() === "f" && canSearch) {
      event.preventDefault();
      event.stopPropagation();
      setSearching(true);
    }
  }}>
    {/* Every Rem's picture leads the header: each pulses in its own colour while it works and
        shows how many things it is working on. Clicking one shows only its messages. */}
    <header className="rem-home-header">
      <div className="rem-home-rems">
        <RemStrip rems={store.rems} selected={filter} replying={replyingRems(store.conversation, store.rems)} working={working} onSelect={added ? setRemFilter : null}
          onAdd={onOpenSettings ? () => onOpenSettings({ selectors: ["#settings-rems-add", "#settings-rems"] }) : null} />
        {filtered ? <p className="rem-strip-showing" role="status">Showing {filtered.name}<span aria-hidden="true"> · </span><button type="button" onClick={() => setRemFilter(null)}>Show everyone</button></p> : null}
      </div>
      <button ref={searchButton} type="button" className="rem-home-search" aria-label="Search chat" title="Search chat (Ctrl+F)" aria-expanded={searching}
        disabled={!canSearch} onClick={() => setSearching(current => !current)}><Search size={17} aria-hidden="true" /></button>
      {/* One Rem's own settings, beside the chat in place of the threads. */}
      <button type="button" className="rem-home-search rem-home-settings" aria-label={filtered ? `${filtered.name}'s settings` : "Rem settings"}
        title={filtered ? `${filtered.name}'s self-work, projects and limits` : "Each Rem's self-work, projects and limits"} disabled={store.fixture}
        onClick={() => openSelfWorkSettings()}><Settings2 size={17} aria-hidden="true" /></button>
      {store.fixture ? <span className="rem-preview-pill">Preview<button type="button" onClick={() => { resetRemHomeStore(); connectRemHome(); }}>Exit</button></span> : null}
      <RemMenu label="Rem options" className="rem-home-options" trigger={<MoreHorizontal size={18} />} items={[
        { label: "Provider, model and effort…", icon: Settings, onSelect: onOpenSettings },
        { label: "What Rem remembers…", icon: Brain, disabled: store.fixture || store.status !== "ready", onSelect: () => setShowMemories(true) },
        { label: "Clear history and tasks…", icon: Trash2, danger: true, disabled: store.resetting || store.status !== "ready", onSelect: () => setConfirmClear(true) },
      ]} />
    </header>
    {confirmClear ? <div className="rem-clear-confirm" role="alertdialog" aria-labelledby="rem-clear-title" aria-describedby="rem-clear-description">
      <h3 id="rem-clear-title">Start fresh with Rem?</h3>
      <p id="rem-clear-description">Stop Rem’s running work and permanently remove its conversation, tasks, memories, and task threads, including archived copies. Your own threads, project files, and saved reports stay.</p>
      <div><button type="button" disabled={store.resetting} onClick={() => setConfirmClear(false)}>Keep history</button><button type="button" data-danger="true" disabled={store.resetting} onClick={async () => { if (await clearRemHistory()) setConfirmClear(false); }}>{store.resetting ? "Clearing…" : "Clear history and tasks"}</button></div>
    </div> : null}
    {showMemories ? <RemMemoryPanel now={now} onClose={() => setShowMemories(false)} /> : null}
    {store.notice ? <div role="status" className="rem-home-notice"><span>{store.notice}</span><button type="button" aria-label="Dismiss" title="Dismiss" onClick={dismissNotice}><X size={14} /></button></div> : null}
    {store.status === "error" && store.error ? <div role="alert" className="rem-home-notice" data-tone="danger"><span>{store.error}</span></div> : null}
    {store.contextIssue ? <div role="status" className="rem-home-notice" data-tone="attention"><span>{store.contextIssue}</span></div> : null}
    {/* An opened task shows in the Rem sidebar, so the conversation keeps its width. */}
    <div className="rem-home-main">
      {searching ? <RemChatSearch now={now} onJump={jumpToResult} onClose={closeSearch} /> : null}
      <Conversation key={store.conversation?.id || "loading"} store={store} filter={filter} added={added} now={now} replying={replying} waiting={waiting} avatar={avatar} onOpenLink={openLink} messageFocus={messageFocus} onShowMessage={showMessage} remProvider={remProvider} onOpenSettings={onOpenSettings} />
    </div>
  </section>;
}

function useNow() {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => { const timer = window.setInterval(() => setNow(new Date()), 30000); return () => window.clearInterval(timer); }, []);
  return now;
}

// Changes each time the window is shown, hidden, focused or left, so what depends on whether
// the person can see the chat (windowAttentive) is worked out again.
function useWindowAttention() {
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

function Conversation({ store, filter = null, added = false, now, replying, waiting, avatar, onOpenLink, messageFocus, onShowMessage, remProvider, onOpenSettings }) {
  const scrollRef = useRef(null);
  const pinnedRef = useRef(true);
  // Where the last scroll left the chat, so a move up is told apart from a resize.
  const lastScroll = useRef(null);
  // Filtered to one Rem, the chat shows its messages and the ones it was given.
  const visible = useMemo(() => (filter ? store.messages.filter(message => belongsTo(message, filter)) : store.messages), [store.messages, filter]);
  // Replies fold under the message they reply to, as in a Teams channel (replyGroups). A
  // filtered chat still finds a group's root and replies among everyone's messages.
  const groups = useMemo(() => replyGroups(visible, filter ? [...store.replyExtras, ...store.messages] : store.replyExtras), [visible, filter, store.replyExtras, store.messages]);
  const days = useMemo(() => rowsByDay(replyRows(visible, [], groups), now), [visible, groups, now]);
  // Everything the chat can show, the groups' roots and replies from outside the loaded pages too.
  const everything = useMemo(() => (store.replyExtras.length ? [...store.replyExtras, ...store.messages] : store.messages), [store.replyExtras, store.messages]);
  // The groups whose replies are open. One opens when the user sends a reply into it, or when
  // the chat jumps to a message inside it.
  const [openGroups, setOpenGroups] = useState(() => new Set());
  const toggleGroup = useCallback(root => setOpenGroups(current => {
    const next = new Set(current);
    if (next.has(root)) next.delete(root); else next.add(root);
    return next;
  }), []);
  // Messages sent from this window whose thread hasn't opened yet: a reply opens its thread
  // at once, and a new prompt opens its own once a Rem answers it, so the answer is in view.
  const openedFor = useRef(new Set());
  const sentHere = useRef(new Set());
  useEffect(() => {
    const roots = [];
    for (const message of store.messages) {
      if (message.role !== "user" || openedFor.current.has(message.id)) continue;
      if (message.pending) sentHere.current.add(message.id);
      if (!sentHere.current.has(message.id)) continue;
      const root = groups.groupOf.get(message.id) || (groups.members.has(message.id) ? message.id : "");
      if (!root) continue;
      openedFor.current.add(message.id);
      sentHere.current.delete(message.id);
      roots.push(root);
    }
    if (roots.length) setOpenGroups(current => (roots.every(root => current.has(root)) ? current : new Set([...current, ...roots])));
  }, [store.messages, groups]);
  // The groups whose open replies are on screen (ReplyGroup tells). Reading them while this
  // window is visible and focused marks their conversation threads read, as opening one in the
  // Conversations pane does: once per new message, so "Mark as unread" sticks until the next.
  const [onScreen, setOnScreen] = useState(() => new Set());
  const seeReplies = useCallback((root, visible) => setOnScreen(current => {
    if (current.has(root) === visible) return current;
    const next = new Set(current);
    if (visible) next.add(root); else next.delete(root);
    return next;
  }), []);
  const attention = useWindowAttention();
  const seenThreads = useRef(new Map());
  useEffect(() => {
    for (const id of threadsReadInChat(store.conversationThreads, onScreen, seenThreads.current, windowAttentive())) {
      void changeConversationThread(id, { read: true });
    }
  }, [store.conversationThreads, onScreen, attention]);
  // A group whose conversation thread is unread marks its "N replies" as new.
  const unreadThreads = useMemo(() => unreadThreadIds(store.conversationThreads), [store.conversationThreads]);
  const lanes = useMemo(() => replyingLanes(store.conversation, store.rems, store.remsFormer).filter(entry => !filter || entry.rem.id === filter), [store.conversation, store.rems, store.remsFormer, filter]);
  // Each Rem's replies beside its first, each to messages read while that one ran.
  const others = useMemo(() => otherReplies(store.conversation).filter(reply => !filter || reply.rem_id === filter), [store.conversation, filter]);
  const othersOf = id => others.filter(reply => reply.rem_id === id);
  // While several replies run, each names the message it answers so they can be told apart.
  const answering = request => {
    const message = request ? store.messages.find(item => item.id === request) : null;
    return message ? <ReplyQuote reference={message} onShow={canShow(message) ? () => onShowMessage(message.id) : null} /> : null;
  };
  // Names and pictures show while there are added Rems, and for a removed Rem's messages.
  const named = useMemo(() => showsRemNames(store.rems, store.messages), [store.rems, store.messages]);
  const authorOf = message => (named ? remById(store.rems, remOf(message), store.remsFormer) : null);
  // The default Rem, for the picture beside a message nobody else wrote and the replying line.
  const defaultRem = useMemo(() => remById(store.rems), [store.rems]);
  // The Rems the unread messages go to, named on the waiting line ("Cody is waiting…").
  const waitingFor = useMemo(() => waitingRems(store.conversation, store.rems, store.remsFormer), [store.conversation, store.rems, store.remsFormer]);
  const liveWork = useMemo(() => latestWorkMessageIds(everything), [everything]);
  // Each task start card's result: the update its run finished with, for Go to result.
  const results = useMemo(() => taskResultMessageIds(everything), [everything]);
  const taskLists = useTaskLists(store.tasks);
  // Board tickets named in chat and on task cards, as the board has them now.
  const tickets = useMemo(() => ({ ...store.olderTickets, ...store.taskTickets, ...store.chatTickets }), [store.olderTickets, store.taskTickets, store.chatTickets]);
  const followUpsFor = latestSuggestionMessageId(store.messages);
  const newestRem = latestRemMessageId(store.messages);
  // A reply's quote scrolls to the message it refers to when that message is in the chat, or
  // in its earlier pages, which are read back to it first. A task's update replies to the
  // message that started the task, which can be long before it.
  const shown = useMemo(() => new Set(everything.map(message => message.id)), [everything]);
  const canShow = useCallback(reference => Boolean(reference?.id) && !reference.unavailable
    && (shown.has(reference.id) || (store.earlier > 0 && !store.fixture)), [shown, store.earlier, store.fixture]);
  // The user's last message whose reply they cancelled offers Edit, to fix it and send it again.
  const editable = useMemo(() => editableCancelledRequest(store.messages, store.conversation), [store.messages, store.conversation]);
  // Messages Rem hasn't read yet, as one string so the message box re-renders only when they change.
  const unread = useMemo(() => store.messages.filter(message => message.unread).map(message => message.id).join(" "), [store.messages]);
  // The newest message in view that shows Edit, which the Up arrow in an empty message box edits.
  const editLast = useMemo(() => newestEditableMessage(visible, editable), [visible, editable]);
  const [unseen, setUnseen] = useState(0);
  // The newest message the person has seen. What came after it is new; earlier pages
  // loaded above it never count.
  const seenId = useRef(store.messages.at(-1)?.id);
  const offline = store.status === "offline";
  // Follow new messages unless the person has scrolled up to read.
  useLayoutEffect(() => {
    const element = scrollRef.current;
    if (element && pinnedRef.current) element.scrollTop = element.scrollHeight;
    // While you read further up, count what arrived instead of jumping to it.
    if (pinnedRef.current) seenId.current = store.messages.at(-1)?.id;
    if (pinnedRef.current) { setUnseen(0); return; }
    const index = store.messages.findLastIndex(message => message.id === seenId.current);
    if (index >= 0) setUnseen(store.messages.length - 1 - index);
  }, [store.messages, replying, waiting, others.length]);
  // Earlier messages go in above what you are reading without moving it. The message at
  // the top stays put: the chat scrolls by however far adding the page moved it. Keeping
  // the distance from the end instead let the new rows' real heights, known only once they
  // lay out (content-visibility), push the message down by hundreds of pixels.
  const keepPlace = useRef(null);
  // The place is held while the new rows lay out, a frame or more later, for at most
  // HOLD_PLACE_MS and only until you scroll yourself (wheel, touch, keys or the scroll
  // bar) or jump somewhere.
  const holdPlace = useRef(null);
  // Until when a jump to the end keeps the chat following while rows lay out (jumpToLatest).
  const jumpHold = useRef(0);
  const releasePlace = useCallback(() => { holdPlace.current = null; jumpHold.current = 0; }, []);
  const firstId = store.messages[0]?.id;
  useLayoutEffect(() => {
    if (pinnedRef.current) {
      // Jumped to the end while the page was loading: the end wins over the old place.
      const element = scrollRef.current;
      if (element) element.scrollTop = element.scrollHeight;
    } else {
      restoreReadingPlace(scrollRef.current, keepPlace.current);
      if (keepPlace.current) holdPlace.current = keepPlace.current;
    }
    keepPlace.current = null;
  }, [firstId]);
  const showEarlier = useCallback(() => {
    keepPlace.current = readingPlace(scrollRef.current);
    // Reading back: new messages are counted instead of pulling the chat down.
    pinnedRef.current = false;
    void loadEarlierRemMessages().then(added => { if (!added) keepPlace.current = null; });
  }, []);
  // A search result or "View in conversation" can name a message older than those loaded:
  // pages are read back to it, then it is shown as usual.
  const [focusLoads, setFocusLoads] = useState(0);
  useEffect(() => {
    if (!messageFocus || !store.earlier || shown.has(messageFocus.id)) return undefined;
    let current = true;
    void loadEarlierRemMessages({ through: messageFocus.id }).then(added => { if (current && added) setFocusLoads(count => count + 1); });
    return () => { current = false; };
    // Only a new request loads pages; later polls don't repeat it.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [messageFocus]);
  const keepPinned = useCallback(() => {
    const element = scrollRef.current;
    if (element && pinnedRef.current) { holdPlace.current = null; element.scrollTop = element.scrollHeight; }
    else if (holdPlace.current && Date.now() > holdPlace.current.until) holdPlace.current = null;
    else if (holdPlace.current) restoreReadingPlace(element, holdPlace.current);
  }, []);
  // Messages lay out when they scroll near (content-visibility), images load and
  // the pane can change width, so the history grows after it was scrolled to the
  // end. While following the newest message, keep following it.
  useEffect(() => {
    const inner = scrollRef.current?.firstElementChild;
    if (!inner || typeof ResizeObserver === "undefined") return undefined;
    const observer = new ResizeObserver(keepPinned);
    observer.observe(inner);
    return () => observer.disconnect();
  }, [keepPinned]);
  // The new-messages button goes to the very end at once, however far up you are. A smooth
  // scroll aimed at the end as it was measured then stopped short: rows it passed laid out
  // at their real height (content-visibility) and the end moved away, and its first frames
  // read as reading up, which stopped following. Now the chat jumps and keeps following for
  // JUMP_HOLD_MS while rows lay out, and a page of earlier messages loading meanwhile
  // doesn't pull it back to where you were.
  const jumpToLatest = () => {
    const element = scrollRef.current;
    pinnedRef.current = true;
    holdPlace.current = null;
    keepPlace.current = null;
    jumpHold.current = Date.now() + JUMP_HOLD_MS;
    seenId.current = store.messages.at(-1)?.id;
    setUnseen(0);
    if (element) element.scrollTop = element.scrollHeight;
  };
  // A jump to a reply opens its group first; the jump below runs again once it shows.
  const focusOpened = useRef(null);
  useLayoutEffect(() => {
    const root = messageFocus ? groups.groupOf.get(messageFocus.id) : "";
    if (!root || focusOpened.current === messageFocus) return;
    focusOpened.current = messageFocus;
    if (openGroups.has(root)) return;
    setOpenGroups(current => new Set([...current, root]));
    setFocusLoads(count => count + 1);
  }, [messageFocus, groups, openGroups]);
  useLayoutEffect(() => {
    if (!messageFocus) return;
    const message = [...(scrollRef.current?.querySelectorAll?.("[data-message-id]") || [])]
      .find(element => element.dataset.messageId === messageFocus.id);
    if (!message) return undefined;
    pinnedRef.current = false;
    holdPlace.current = null;
    message.focus({ preventScroll: true });
    // A message taller than the chat opens at its start, so it reads from the beginning.
    const tall = (message.getBoundingClientRect?.()?.height || 0) > (scrollRef.current?.clientHeight || Infinity);
    message.scrollIntoView({ block: messageFocus.found || tall ? "start" : "center" });
    // Rows around it lay out as they come into view; the message stays where it landed.
    holdPlace.current = readingPlace(scrollRef.current);
    jumpHold.current = 0;
    // The message is marked for a moment so the eye finds it: a search result, or the message
    // a reply's quote or "View in conversation" jumped to. In a search result taller than the
    // chat the matched words are brought into view and highlighted.
    message.dataset.found = "true";
    let frame = messageFocus.found ? window.requestAnimationFrame?.(() => {
      frame = window.requestAnimationFrame?.(() => { frame = null; showMatch(scrollRef.current, message, messageFocus.words); });
    }) : null;
    const timer = window.setTimeout(() => { delete message.dataset.found; clearMatch(); }, 2400);
    return () => { if (frame) window.cancelAnimationFrame?.(frame); window.clearTimeout(timer); delete message.dataset.found; clearMatch(); };
  }, [messageFocus, focusLoads]);
  // One message's row. [quoted] shows what it replies to: only replies inside a group do.
  // A group's root is drawn [live]: its card shows its task as it is now.
  const renderMessage = (message, { first = true, quoted = false, root = false } = {}) => {
    // The other messages a reply answers, beyond the first, which the chat can show.
    const alsoShown = quoted && message.also_referenced?.length ? message.also_referenced.filter(canShow).map(reference => reference.id).join(" ") : "";
    return <Message key={message.id} message={message} quoted={quoted} rem={message.role === "user" ? null : authorOf(message)} face={message.role === "user" ? null : authorOf(message) || defaultRem} routed={message.role === "user" ? routedNote(message, store.rems, store.remsFormer) : ""} readBy={message.role === "user" && added ? routedTo(message).map(id => remById(store.rems, id, store.remsFormer).name).join(", ") : ""} first={first} now={now} tasks={message.work ? taskLists.get(message.work.task_id) || NO_TASKS : message.kind === "self_work_report" ? store.tasks : NO_TASKS} tickets={tickets} onOpenLink={onOpenLink} live={root || liveWork.has(message.id)} followUps={message.id === followUpsFor} newest={message.id === newestRem} onShowMessage={quoted && message.refers_to && canShow(message.referenced) ? onShowMessage : null} alsoShown={alsoShown} onShowAlso={alsoShown ? onShowMessage : null} editable={message.id === editable} resultId={results.get(message.id) || ""} onShowResult={onShowMessage} />;
  };
  const disabled = offline || store.status === "loading" || store.resetting;
  const drop = useRemDropZone();
  return <div className="rem-convo" {...drop.handlers}>
    {drop.dragging ? <div className="rem-drop" role="status" aria-live="polite"><Paperclip aria-hidden="true" size={20} /><span>Drop files to attach</span></div> : null}
    <div ref={scrollRef} className="rem-stream" onPointerDown={releasePlace} onTouchStart={releasePlace} onKeyDown={releasePlace} onWheel={event => {
      releasePlace();
      if (wheelLeavesEnd(event, scrollRef.current)) pinnedRef.current = false;
    }} onScroll={event => {
      const element = event.currentTarget;
      const position = { top: element.scrollTop, gap: gapToEnd(element) };
      pinnedRef.current = Date.now() < jumpHold.current || followsAfterScroll(pinnedRef.current, position, lastScroll.current);
      // Scrolling up near the top reads the next earlier page.
      if (lastScroll.current && position.top < lastScroll.current.top && position.top < EARLIER_MARGIN && store.earlier && !store.loadingEarlier) showEarlier();
      lastScroll.current = position;
      if (pinnedRef.current && unseen) { seenId.current = store.messages.at(-1)?.id; setUnseen(0); }
    }}>
      <div className="rem-stream-inner" role="log" aria-label="Conversation with Rem" aria-live="polite">
        {store.earlier > 0 && !store.fixture ? <div className="rem-earlier">
          <button type="button" onClick={showEarlier} disabled={store.loadingEarlier} aria-busy={store.loadingEarlier || undefined}>
            {store.loadingEarlier ? "Loading earlier messages…" : "Show earlier messages"}
          </button>
        </div> : null}
        <AwayReport />
        <FoldPinContext.Provider value={keepPinned}>
          {store.messages.length ? days.map(day => <div key={day.key} className="rem-day">
            <div className="rem-day-label" role="separator"><span>{day.label}</span></div>
            {day.rows.map((row, index, rows) => {
              const before = rows[index - 1];
              // A group ends a run of one sender's messages, so what follows shows its face again.
              const first = !before || Boolean(before.root) || Boolean(row.root) || startsRun(before.message, row.message);
              if (row.root) return <ReplyGroup key={row.key} root={row.root} replies={row.replies} open={openGroups.has(row.root.id)} unread={unreadThreads.has(row.root.id)} onToggle={toggleGroup} onSeen={seeReplies} first={first} tasks={store.tasks} onOpenLink={onOpenLink} renderMessage={renderMessage} />;
              return renderMessage(row.message, { first });
            })}
          </div>) : filter && store.messages.length ? <p className="rem-filter-empty">No messages from {remById(store.rems, filter).name} here yet.</p> : <Welcome offline={offline} loading={store.status === "loading"} avatar={avatar} remProvider={remProvider} onOpenSettings={onOpenSettings} />}
        </FoldPinContext.Provider>
        {/* While Rem replies, or waits to read the unread messages until the user stops typing. */}
        {/* Waiting for "@Cody …", the line shows Cody's picture and its label names Cody. */}
        {(replying || waiting) && (!filter || filter === "rem" || waitingFor.some(rem => rem.id === filter)) ? <div className="rem-msg" data-role="rem" data-turn={waiting ? "waiting" : "replying"} data-rem={waiting && waitingFor.length ? waitingFor[0].id : undefined}><Face rem={waiting && waitingFor.length ? waitingFor[0] : defaultRem} /><div className="rem-msg-body">
          {added && !(waiting && waitingFor.length) ? <span className="rem-msg-author">Rem</span> : null}
          {replying && othersOf(defaultRem.id).length ? answering(store.conversation?.pending) : null}
          {/* The reply as it is written. Screen readers hear the finished message instead. */}
          {replying && store.conversation?.draft_reply ? <div className="rem-draft" aria-hidden="true"><MarkdownContent compact className="rem-markdown" value={store.conversation.draft_reply} /></div> : null}
          <TurnLine conversation={store.conversation} />
        </div></div> : null}
        {/* Rem answering messages it read while its first reply ran, at the same time. */}
        {othersOf(defaultRem.id).map(reply => <div key={reply.id} className="rem-msg" data-role="rem" data-turn="replying" data-reply={reply.id}><Face rem={defaultRem} /><div className="rem-msg-body">
          {added ? <span className="rem-msg-author">Rem</span> : null}
          {answering(reply.pending)}
          {reply.draft_reply ? <div className="rem-draft" aria-hidden="true"><MarkdownContent compact className="rem-markdown" value={reply.draft_reply} /></div> : null}
          <TurnLine conversation={reply} />
        </div></div>)}
        {/* Each added Rem answering its own messages at the same time, in its own lane, then
            its replies beside that one, each naming the message it answers. */}
        {lanes.map(({ rem, lane }) => <Fragment key={rem.id}>
          <LaneRow rem={rem} lane={lane} quote={othersOf(rem.id).length ? answering(lane.pending) : null} />
          {othersOf(rem.id).map(reply => <LaneRow key={reply.id} rem={rem} lane={reply} reply={reply.id} quote={answering(reply.pending)} />)}
        </Fragment>)}
        {/* An added Rem whose first reply finished while others it wrote beside it still run. */}
        {others.filter(reply => reply.rem_id !== defaultRem.id && !lanes.some(({ rem }) => rem.id === reply.rem_id)).map(reply => {
          const rem = remById(store.rems, reply.rem_id, store.remsFormer);
          return <LaneRow key={reply.id} rem={rem} lane={reply} reply={reply.id} quote={answering(reply.pending)} />;
        })}
      </div>
    </div>
    {/* A line with no height at the composer's top edge: the button sits just above it,
        so it never covers what you type, however tall the composer grows. */}
    <div className="rem-new-anchor"><NewMessagesPill count={unseen} onClick={jumpToLatest} /></div>
    <Composer rems={added ? store.rems : null} disabled={disabled} replying={replying} request={store.composerRequest} offline={offline} onShowMessage={onShowMessage} canShow={canShow} editable={editable} unread={unread} editLast={editLast} />
  </div>;
}

// Where a search's words are in a message the chat jumped to. The first one is scrolled into
// view when the message is taller than the chat, and all are highlighted where the browser
// supports highlighting text without changing the page (CSS custom highlights).
function showMatch(stream, message, words = []) {
  if (!stream || !message || !words.length || typeof document.createTreeWalker !== "function") return;
  const pattern = new RegExp(words.map(word => word.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|"), "gi");
  const ranges = [];
  const walker = document.createTreeWalker(message, NodeFilter.SHOW_TEXT);
  while (walker.nextNode() && ranges.length < 50) {
    const node = walker.currentNode;
    for (const found of node.textContent.matchAll(pattern)) {
      const range = document.createRange();
      range.setStart(node, found.index);
      range.setEnd(node, found.index + found[0].length);
      ranges.push(range);
    }
  }
  if (!ranges.length) return;
  const view = stream.getBoundingClientRect();
  const first = ranges[0].getBoundingClientRect();
  if (first.top < view.top || first.bottom > view.bottom) stream.scrollTop += first.top - view.top - view.height / 3;
  if (globalThis.CSS?.highlights && typeof Highlight === "function") CSS.highlights.set("rem-found", new Highlight(...ranges));
}
function clearMatch() { globalThis.CSS?.highlights?.delete("rem-found"); }

// Why the app writing Rem's chat replies can't run here, read from the providers' saved
// state without launching any of them, or null. Checked again when providers change.
function useRemProviderProblem(remProvider, active) {
  const id = remChatProviderId(remProvider);
  const [capabilities, setCapabilities] = useState(null);
  useEffect(() => {
    if (!active || !id) return undefined;
    let live = true;
    const load = () => fetch(apiUrl("/provider/capabilities?snapshot=1"))
      .then(response => (response.ok ? response.json() : null))
      .then(payload => { if (live && Array.isArray(payload?.providers)) setCapabilities(payload.providers); })
      .catch(() => {});
    void load();
    window.addEventListener("raticode:providers-changed", load);
    return () => { live = false; window.removeEventListener("raticode:providers-changed", load); };
  }, [active, id]);
  return active && id ? providerProblem(capabilities, id) : null;
}

// Rem's animated sprite greets you here; the rat face stands in when the sprite is turned off.
// When Rem's app can't run here, the welcome says so in place of the ideas.
function Welcome({ offline, loading, avatar, remProvider = null, onOpenSettings }) {
  const problem = useRemProviderProblem(remProvider, !offline && !loading);
  // Rem's chat has its own provider setting when one is chosen; otherwise the default one.
  const field = remProvider?.chatProvider ? "chatProvider" : "provider";
  return <div className="rem-welcome">
    {avatar.enabled !== false
      ? <RemAvatar visible animated={avatar.animated !== false} reducedMotion={avatar.reducedMotion} />
      : <span className="rem-welcome-face"><RatFaceIcon size={44} strokeWidth={1.4} /></span>}
    <h3>{loading ? "Just a sec…" : "Hi, I’m Rem."}</h3>
    {offline ? <>
      <p>My task service isn’t running in this version yet, so I can’t take on work here. Your threads still work in the Rem pane.</p>
      {devPreview ? <button type="button" className="rem-quiet-button" onClick={() => void loadRemHomeFixture()}><Sparkles size={14} aria-hidden="true" />Preview with sample data</button> : null}
    </> : <>
      <p>Tell me what you need. I’ll start the work, check it, and let you know when it’s done.</p>
      {problem ? <div className="rem-provider-problem" role="status" data-provider-problem={problem.kind}>
        <p>{remProviderProblemText(problem)}</p>
        <button type="button" className="rem-quiet-button" onClick={() => onOpenSettings?.({ selectors: [`[data-setting-row="${field}"] select`] })}>
          <Settings size={14} aria-hidden="true" />Open Settings › Rem
        </button>
      </div> : !loading ? <div className="rem-suggestions" aria-label="Ideas">
        {SUGGESTIONS.map(text => <button key={text} type="button" onClick={() => suggestMessage(text)}>{text}</button>)}
      </div> : null}
    </>}
  </div>;
}

// A message one of the user's workflows sent through a Rem prompt node.
function WorkflowSource({ workflow }) {
  const name = workflow?.name || "a workflow";
  return <span className="rem-msg-source" title={workflow?.allow_actions ? "This workflow may start and change tasks." : "This workflow may only ask; Rem won't start or change anything for it."}>From workflow {name}</span>;
}

// A request the user queued behind other tasks, sent to Rem once they succeeded.
function QueuedSource({ after }) {
  const titles = (after || []).map(item => `“${item?.title || "a task"}”`);
  return <span className="rem-msg-source" title="You asked for this earlier. Rem kept it until these tasks finished.">Queued until {titles.join(", ") || "earlier tasks"} finished</span>;
}

// The picture at the start of a run of one Rem's messages: that Rem's picture, the default
// Rem's as well as an added Rem's, as the header shows them.
function Face({ rem }) {
  return <span className="rem-face rem-face-picture" title={rem?.name || "Rem"} data-rem={rem?.id || "rem"}><RemPicture rem={rem} size={26} /></span>;
}

// Rows re-render only when their own props change, not on every keystroke or poll.
// [newest] opens a long reply in full when it first shows; older long messages start folded.
// [alsoShown] names, space-separated, the messages in also_referenced the chat can scroll to.
// [quoted] shows what the message replies to, for a reply inside a group; elsewhere it shows none.
// [rem] names the author while names show; [face] is the Rem whose picture leads the message.
const Message = memo(function Message({ message, quoted = false, rem = null, face = null, routed = "", readBy = "", first, now, tasks, tickets = null, onOpenLink, live = true, followUps = false, newest = false, onShowMessage = null, alsoShown = "", onShowAlso = null, editable = false, resultId = "", onShowResult = null }) {
  const stamp = <MessageStamp iso={message.created_at} now={now} />;
  // A reply to several messages Rem read together has a banner for each, stacked.
  const also = Array.isArray(message.also_referenced) ? message.also_referenced : [];
  const showable = new Set(alsoShown.split(" ").filter(Boolean));
  const quote = quoted && (message.referenced || also.length) ? <>
    {message.referenced ? <ReplyQuote reference={message.referenced} onShow={onShowMessage ? () => onShowMessage(message.refers_to) : null} /> : null}
    {also.map((reference, index) => <ReplyQuote key={reference?.id || index} reference={reference} onShow={onShowAlso && showable.has(reference?.id) ? () => onShowAlso(reference.id) : null} />)}
  </> : null;
  if (message.role === "user") {
    // On the server but not read yet: sent, so not dimmed like a message still sending.
    return <div className="rem-msg" data-message-id={message.id} tabIndex={-1} data-role="user" data-first={first || undefined} data-pending={(message.pending && !message.unread) || undefined}>
      <MessageGallery><div className="rem-bubble">
        {quote}
        {message.attachments?.length ? <div className="rem-bubble-files"><MessageAttachments attachments={message.attachments} inverse onOpenLink={onOpenLink} /></div> : null}
        {message.body ? <FoldableText id={message.id}>{message.body}</FoldableText> : null}
      </div></MessageGallery>
      {message.failed ? <p className="rem-msg-failed">Didn’t send. <button type="button" onClick={() => retryRemMessage(message.id)}>Try again</button> <button type="button" onClick={() => editRemMessage(message.id)}>Edit</button></p>
        : message.pending && message.waiting && !message.unread ? <p className="rem-msg-waiting" role="status">Sends when Rem finishes replying</p>
        : <>{routed ? <p className="rem-msg-routed">{routed}</p> : null}<div className="rem-msg-foot">{editableUnread(message) ? <UnreadActions id={message.id} /> : null}{editable ? <button type="button" className="rem-msg-edit" onClick={() => editCancelledRemMessage(message.id)} title="Put this message back in the message box to change it and send it again. The edit takes its place.">
            <Pencil size={13} aria-hidden="true" />Edit</button> : null}{message.pending ? null : <MessageActions message={message} />}{message.screen_capture ? <ScreenSentChip name={message.screen_capture} /> : null}{message.source === "workflow" ? <WorkflowSource workflow={message.workflow} /> : null}{message.source === "after" ? <QueuedSource after={message.queued_after} /> : null}{message.source === "plan" ? <span className="rem-msg-source" title="Raticode sent this when you settled the plan's last question, so Rem files the work.">Your plan's answers</span> : null}{stamp}<ReadMark message={message} rem={readBy} /></div></>}
    </div>;
  }
  // A self-work report shows its numbers as a table in place of its text.
  const reportStats = selfWorkReportStats(message);
  // A Rem message right after another Rem message gets a faint rule above it (data-follows).
  return <div className="rem-msg" data-message-id={message.id} tabIndex={-1} data-role="rem" data-rem={rem?.id} data-first={first || undefined} data-follows={first ? undefined : true}>
    {first ? <Face rem={face || rem} /> : <span className="rem-face-space" aria-hidden="true" />}
    {/* The message's pictures, in its text, its files and the files it links, open as one set. */}
    <MessageGallery><div className="rem-msg-body">
      {first && rem ? <span className="rem-msg-author">{rem.name}</span> : null}
      {quote}
      {reportStats ? <SelfWorkReportStats stats={reportStats} /> : <FoldableText id={message.id} startOpen={newest}>
        <MarkdownContent onOpenRelativeLink={onOpenLink} compact className="rem-markdown" fileMentions={message.file_mentions} loadWebImages={Boolean(message.sources?.length || message.result?.sources?.length)} tickets={tickets} value={message.result ? bodyWithoutCardLinks(message.body, message.result) : message.body} />
      </FoldableText>}
      <MessageDetails details={message.details} fileMentions={message.file_mentions} tickets={tickets} onOpenLink={onOpenLink} />
      {message.kind === "self_work_report" && !reportStats ? <SelfWorkVerifiedLine message={message} /> : null}
      {message.kind === "self_work_report" ? <SelfWorkReportItems message={message} tasks={tasks} /> : null}
      <ResultCard result={message.result} body={message.body} onOpenLink={onOpenLink} />
      {message.files?.length ? <ReplyFiles files={message.files} onOpenLink={onOpenLink} /> : null}
      {message.work ? <WorkCard work={message.work} tasks={tasks} live={live} tickets={tickets} resultId={resultId} onShowResult={onShowResult} /> : null}
      {message.work?.decision ? <DecisionCard card={message.work.decision} /> : null}
      <ResultActions message={message} tasks={tasks} live={live} onOpenLink={onOpenLink} />
      <WorkflowDraftForMessage message={message} tasks={tasks} live={live} />
      <MemoryNote messageId={message.id} memory={message.memory} />
      {message.role !== "user" && Array.isArray(message.decision_edits) ? message.decision_edits.map(card => <DecisionEditCard key={card.id} card={card} />) : null}
      {/* Files the message links to, shown like the user's attachments. They stay where they are; a tile previews or opens the file. */}
      {message.linked_files?.length ? <div role="group" aria-label="Linked files"><MessageAttachments attachments={message.linked_files} onOpenLink={onOpenLink} htmlRows /></div> : null}
      {followUps ? <FollowUps suggestions={message.suggestions} /> : null}
      {/* The time and the message's actions (Reply, Copy, model and time) share one line. */}
      <div className="rem-msg-foot">{stamp}<MessageActions message={message} /></div>
    </div></MessageGallery>
  </div>;
});

// A message with replies, as a Teams channel shows a post: the message, then what its
// replies carry as it is now (every task in them and the files they show, once each) and
// "3 replies", which opens them below. Open replies show what each one replies to. While its
// conversation thread is [unread], "3 replies" has a dot and is named "3 replies, new".
function ReplyGroup({ root, replies, open, unread = false, onToggle, onSeen, first, tasks, onOpenLink, renderMessage }) {
  const summary = replySummary(root);
  const count = replies.length;
  // Open replies say "Hide replies"; reading them marks the thread read.
  const isNew = unread && !open;
  // Tells the chat while the open replies are on screen. Without IntersectionObserver they
  // count as on screen while open.
  const repliesRef = useRef(null);
  const id = root.id;
  useEffect(() => {
    const element = repliesRef.current;
    if (!open || !element || !onSeen) return undefined;
    if (typeof IntersectionObserver === "undefined") { onSeen(id, true); return () => onSeen(id, false); }
    const observer = new IntersectionObserver(entries => onSeen(id, entries.some(entry => entry.isIntersecting)));
    observer.observe(element);
    return () => { observer.disconnect(); onSeen(id, false); };
  }, [open, id, onSeen]);
  // Hide replies also sits under the last reply, so a long thread closes without scrolling
  // back up. Closing it there moves the focus to the replies toggle above, scrolled into view
  // when the closed thread left it above the chat.
  const toggleRef = useRef(null);
  const closedFromEnd = useRef(false);
  useLayoutEffect(() => {
    if (open || !closedFromEnd.current) return;
    closedFromEnd.current = false;
    const toggle = toggleRef.current;
    if (!toggle) return;
    toggle.focus({ preventScroll: true });
    toggle.scrollIntoView?.({ block: "nearest" });
  }, [open]);
  const hideFromEnd = () => { closedFromEnd.current = true; onToggle(root.id); };
  return <div className="rem-reply-group" data-open={open || undefined} data-root={root.id}>
    {renderMessage(root, { first, root: true })}
    <div className="rem-reply-summary">
      {summary.tasks.length ? <ul className="rem-reply-tasks" aria-label="Tasks in the replies">
        {summary.tasks.map(work => <ReplyTask key={work.task_id} work={work} tasks={tasks} />)}
      </ul> : null}
      {summary.files.length ? <div className="rem-reply-files" role="group" aria-label="Files in the replies"><MessageAttachments attachments={summary.files} onOpenLink={onOpenLink} htmlRows /></div> : null}
      <button ref={toggleRef} type="button" className="rem-reply-toggle" aria-expanded={open} aria-label={isNew ? `${repliesLabel(count)}, new` : undefined} data-unread={isNew || undefined} onClick={() => onToggle(root.id)}>
        {open ? <ChevronUp size={14} aria-hidden="true" /> : <MessageSquare size={14} aria-hidden="true" />}{open ? "Hide replies" : repliesLabel(count)}
        {isNew ? <span aria-hidden="true" className="rem-reply-new" /> : null}
      </button>
    </div>
    {open ? <div ref={repliesRef} className="rem-replies" role="group" aria-label={repliesLabel(count)}>
      {replies.map((reply, index) => renderMessage(reply, { first: index === 0 || startsRun(replies[index - 1], reply), quoted: true }))}
      <button type="button" className="rem-reply-toggle rem-reply-hide-end" aria-expanded="true" onClick={hideFromEnd}>
        <ChevronUp size={14} aria-hidden="true" />Hide replies
      </button>
    </div> : null}
  </div>;
}

// One task a group's replies carry, as it is now. It opens the task like its card does.
function ReplyTask({ work, tasks }) {
  const status = workStatus(work, tasks);
  return <li data-tone={status.tone}>
    <button type="button" className="rem-reply-task" disabled={!status.task} onClick={() => status.task && openTaskSheet(status.task.id)} title={status.task ? "Task details" : status.deleted ? "This task was deleted" : undefined}>
      <span className="rem-work-glyph"><OutcomeGlyph status={status} /></span>
      <strong>{status.title}</strong><small>{status.label}</small>
    </button>
  </li>;
}

// "3 of 4 tickets passed review first time" in the period, from Usage › Verified work. Shown
// on the card only: the report's text, which Rem reads back, never carries it.
function SelfWorkVerifiedLine({ message }) {
  const line = selfWorkVerifiedLine(message);
  return line ? <p className="rem-sw-verified">{line}</p> : null;
}

// A self-work report's numbers: the period it covers, then one label and value per row in
// the desktop's fixed order, and each project's share under By project. No task's story.
function SelfWorkReportStats({ stats }) {
  return <div className="rem-sw-stats-card">
    <p className="rem-sw-headline"><strong>{stats.title}</strong>{stats.span ? <span>{stats.span}</span> : null}</p>
    <dl className="rem-sw-stats" aria-label="Self-work numbers">
      {stats.rows.map(row => <div key={row.key} className="rem-sw-stat"><dt>{row.label}</dt><dd>{row.value}</dd></div>)}
    </dl>
    {stats.projects.length ? <>
      <p className="rem-sw-group">By project</p>
      <dl className="rem-sw-stats" aria-label="Self-work by project">
        {stats.projects.map(row => <div key={row.key} className="rem-sw-stat"><dt title={row.key.replace(/^project:/, "")}>{row.label}</dt><dd>{row.value}</dd></div>)}
      </dl>
    </> : null}
  </div>;
}

// What one self-work period did, under the report Rem posted when it ended: each thing it
// worked on and how it went, folded under Tasks. A row opens its task, or its thread when
// the task is gone.
function SelfWorkReportItems({ message, tasks }) {
  const items = selfWorkReportItems(message, tasks);
  if (!items.length) return null;
  return <details className="rem-sw-tasks"><summary>Tasks ({items.length})</summary><ul className="rem-sw-report" aria-label="What self-work did">
    {items.map(item => {
      const content = <><span className="rem-sw-report-title">{item.title}</span>{item.outcome ? <small>{item.outcome}</small> : null}</>;
      const open = item.taskId ? () => openTaskSheet(item.taskId) : item.threadId ? () => openRemThread(item.threadId) : null;
      return <li key={item.key} data-tone={item.tone}>
        {open ? <button type="button" onClick={open} title={item.taskId ? "Task details" : "Open thread"}>{content}</button> : <span className="rem-sw-report-row">{content}</span>}
      </li>;
    })}
  </ul></details>;
}

// Edit and Take back under the user's message while Rem hasn't read it (one check). Edit puts it
// back in the message box and sending replaces it where it stands; Take back removes it from
// what Rem will read and puts it back in the box, so nothing is lost.
function UnreadActions({ id }) {
  const [taking, setTaking] = useState(false);
  const takeBack = async () => {
    setTaking(true);
    try { await takeBackRemMessage(id); } finally { setTaking(false); }
  };
  return <>
    <button type="button" className="rem-msg-edit" onClick={() => editUnreadRemMessage(id)} title="Put this message back in the message box to change it. Sending replaces it before Rem reads it.">
      <Pencil size={13} aria-hidden="true" />Edit</button>
    <button type="button" className="rem-msg-edit" disabled={taking} onClick={() => void takeBack()} title="Rem won't read this message. Its words and files go back in the message box.">
      <Undo2 size={13} aria-hidden="true" />{taking ? "Taking back…" : "Take back"}</button>
  </>;
}

// After the time on the user's message: one check while it waits for Rem to read it, two
// once Rem has read it. A message still sending, or from before read marks, has none.
function ReadMark({ message, rem = "" }) {
  const read = !message.unread && Boolean(message.read_at);
  if (!message.unread && !read) return null;
  const label = read ? `Read by ${rem || "Rem"}` : "Sent, not read yet";
  const Icon = read ? CheckCheck : Check;
  return <span className="rem-msg-read" data-read={read || undefined} role="img" aria-label={label} title={label}><Icon size={13} aria-hidden="true" /></span>;
}

// Shows nothing when the message has no usable date.
function MessageStamp({ iso, now }) {
  const stamp = messageStamp(iso, now);
  if (!stamp) return null;
  return <time className="rem-msg-time" dateTime={stamp.iso} title={stamp.full}>
    <span aria-hidden="true">{stamp.label}</span><span className="sr-only">{stamp.full}</span>
  </time>;
}

// Live view of the thread Rem started for a request. The thread link is always shown.
// Earlier cards for the same run point to the newest one instead of repeating its state.
// A start card whose run has finished ends with Go to result, which jumps to the update the
// run finished with (resultId) as a reply's quote does. It stays hidden while there is no
// such update, or while the run works again, such as fixing what its review found.
function WorkCard({ work, tasks, live = true, tickets = null, resultId = "", onShowResult = null }) {
  const current = workStatus(work, tasks);
  const refs = cardTickets(work, current.run);
  const status = live ? current : { ...current, tone: "neutral", spinning: false, state: "earlier", label: "Latest update below", verificationThreadId: null };
  const checks = !live || status.state === "succeeded" ? "" : criteriaSummary(status.criteria);
  return <div className="rem-work" data-tone={status.tone} data-spinning={status.spinning || undefined} data-earlier={live ? undefined : true}>
    <span className="rem-work-glyph"><OutcomeGlyph status={status} /></span>
    <button type="button" className="rem-work-main" disabled={!status.task} onClick={() => status.task && openTaskSheet(status.task.id)} title={status.task ? "Task details" : status.deleted ? "This task was deleted" : undefined}>
      <strong>{status.title}</strong>
      <small>{[status.type ? typeLabel(status.type) : "", status.label, checks].filter(Boolean).join(" · ")}</small>
    </button>
    {live ? <ProgressSteps status={status} now={new Date()} /> : null}
    <div className="rem-work-links">
      {status.threadId ? <button type="button" onClick={() => openRemThread(status.threadId)}><MessageSquare size={13} aria-hidden="true" />Open thread</button> : status.state === "held" || status.state === "waiting" ? null : <span className="rem-work-pending">Thread starting…</span>}
      {status.verificationThreadId && status.verificationThreadId !== status.threadId && status.state !== "succeeded" ? <button type="button" onClick={() => openRemThread(status.verificationThreadId)} aria-label="Open review thread" title="Open review thread"><ShieldCheck size={13} aria-hidden="true" /><span>Review</span></button> : null}
    </div>
    {refs.length ? <div className="rem-work-tickets"><TicketPills refs={refs} index={tickets} label={`Tickets for ${status.title}`} withProject /></div> : null}
    {resultId && onShowResult && !(current.run && current.active) ? <div className="rem-work-result">
      <button type="button" onClick={() => onShowResult(resultId)} aria-label={`Go to result for ${status.title}`} title="Show the message this task finished with"><ArrowDown size={13} aria-hidden="true" />Go to result</button>
    </div> : null}
  </div>;
}

// The same composer as threads: files can be attached, pasted or dropped, and long
// pasted text becomes a text attachment. Files copied in Raticode paste as attachments.
// The draft lives outside this view so it survives switching to another plugin.
// Only the composer reads it, so typing doesn't re-render the conversation.
function useRemDropZone() {
  const [dragging, setDragging] = useState(false);
  const dragDepthRef = useRef(0);
  const add = files => attachToRemComposer(files);
  const handlers = {
    onPaste(event) {
      const files = clipboardAttachmentFiles(event.clipboardData);
      const pastedText = event.clipboardData?.getData?.("text/plain") || "";
      const copiedPaths = files.length ? [] : copiedFilePaths(pastedText);
      if (copiedPaths.length) {
        event.preventDefault();
        noteRemTyping();
        void readFileAttachments(copiedPaths).then(add, cause => updateRemComposer({ error: cause.message }));
        return;
      }
      const textFile = largePasteFile(pastedText);
      if (!files.length && !textFile) return;
      event.preventDefault();
      // Pasting files is writing a message too, so Rem waits for it.
      noteRemTyping();
      add(textFile ? [...files, textFile] : files);
    },
    onDragEnter(event) {
      if (!transferContainsFiles(event.dataTransfer)) return;
      event.preventDefault();
      dragDepthRef.current += 1;
      setDragging(true);
    },
    onDragOver(event) {
      if (!transferContainsFiles(event.dataTransfer)) return;
      event.preventDefault();
      event.dataTransfer.dropEffect = "copy";
    },
    onDragLeave(event) {
      if (!transferContainsFiles(event.dataTransfer)) return;
      event.preventDefault();
      dragDepthRef.current = Math.max(0, dragDepthRef.current - 1);
      if (!dragDepthRef.current) setDragging(false);
    },
    onDrop(event) {
      if (!transferContainsFiles(event.dataTransfer)) return;
      event.preventDefault();
      dragDepthRef.current = 0;
      setDragging(false);
      add(event.dataTransfer.files);
    },
  };
  return { dragging, handlers };
}

// Rem's progress line while it replies, with Cancel beside it while Rem is still reading,
// thinking or retrying. Cancel sits outside the status region, so a screen reader announces
// the progress without the button and reaches the button as one. While Rem waits to read
// the unread messages it says so, with the seconds left and Read now instead of Cancel:
// nothing is being answered yet. The seconds are shown, not announced, so a screen reader
// doesn't read out every tick. While the user types there is no countdown.
// An added Rem's reply as it is written: its picture, name, the message it answers when it
// writes more than one reply, the draft and its progress line with Cancel.
function LaneRow({ rem, lane, reply = "", quote = null }) {
  return <div className="rem-msg" data-role="rem" data-turn="replying" data-rem={rem.id} data-reply={reply || undefined}>
    <span className="rem-face rem-face-picture"><RemPicture rem={rem} size={26} /></span>
    <div className="rem-msg-body">
      <span className="rem-msg-author">{rem.name}</span>
      {quote}
      {lane.draft_reply ? <div className="rem-draft" aria-hidden="true"><MarkdownContent compact className="rem-markdown" value={lane.draft_reply} /></div> : null}
      <TurnLine conversation={lane} remId={rem.id} name={rem.name} />
    </div>
  </div>;
}

function TurnLine({ conversation, remId = "", name = "" }) {
  const label = conversation?.turn_label || (conversation?.turn_state === "waiting" ? WAITING_LABEL : "");
  const cancellable = cancellableReply(conversation);
  const waiting = conversation?.turn_state === "waiting";
  const seconds = useReadCountdown(conversation);
  // The message a Cancel was tapped for; the button waits on the backend for that one only.
  const [cancelling, setCancelling] = useState("");
  const cancel = async () => {
    setCancelling(cancellable);
    try { await cancelRemReply(cancellable, remId); } finally { setCancelling(""); }
  };
  const countdown = readCountdownText(seconds);
  return <div className="rem-turn-line">
    <div className="rem-turn" role="status" aria-label={name ? `${name}: ${turnStatus(label)}` : turnStatus(label)}>
      <span className="rem-typing" aria-hidden="true"><i /><i /><i /></span>
      {label ? <span className="rem-turn-label" aria-hidden="true">{countdown ? `${label} · ${countdown}` : `${label}…`}</span> : null}
    </div>
    {cancellable ? <button type="button" className="rem-turn-cancel" title={`Stop ${name ? `${name}'s` : "this"} reply. Your message stays so you can send it again.`} disabled={cancelling === cancellable} onClick={() => void cancel()}>
      {cancelling === cancellable ? "Cancelling…" : "Cancel"}
    </button> : null}
    {/* Read now shows Rem reading at once (readRemNow), so this line goes the moment it's pressed. */}
    {waiting ? <button type="button" className="rem-turn-read-now" title="Have Rem read your messages now instead of waiting. They are still read together." onClick={() => void readRemNow()}>
      Read now
    </button> : null}
  </div>;
}

// The seconds left on Rem's wait to read, updated each second while it counts down.
function useReadCountdown(conversation) {
  const [now, setNow] = useState(() => Date.now());
  const counting = readCountdown(conversation, now) !== null;
  useEffect(() => {
    if (!counting) return undefined;
    setNow(Date.now());
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [counting, conversation?.read_due_at]);
  return readCountdown(conversation, now);
}

// "@" in the message box suggests Rems: the names that start with what follows it, with
// the arrows to move, Enter or Tab to complete the name, and Escape to close the list.
function useMentions(rems, draft) {
  const [caret, setCaret] = useState(null);
  const [index, setIndex] = useState(0);
  const [closedAt, setClosedAt] = useState(null);
  const [caretRequest, setCaretRequest] = useState(null);
  const listId = useId();
  const mention = rems ? mentionAt(draft, Math.min(caret ?? draft.length, draft.length)) : null;
  const matches = mention && closedAt !== mention.start ? mentionMatches(rems, mention.query) : [];
  const shown = matches.length ? Math.min(index, matches.length - 1) : 0;
  const complete = rem => {
    const next = completeMention(draft, mention, rem.name);
    updateRemComposer({ draft: next.draft });
    setCaret(next.caret);
    setIndex(0);
    setCaretRequest({ position: next.caret, id: Date.now() });
  };
  const onKeyDown = event => {
    const step = mentionKey(event.key, shown, matches.length);
    if (!step || event.shiftKey || event.isComposing) return false;
    event.preventDefault();
    if (step.complete) complete(matches[step.index]);
    else if (step.close) setClosedAt(mention.start);
    else setIndex(step.index);
    return true;
  };
  const onCaretChange = position => { setCaret(position); setIndex(0); if (closedAt !== null) setClosedAt(null); };
  const list = matches.length ? <ul id={listId} className="rem-mentions" role="listbox" aria-label="Rems">
    {matches.map((rem, position) => <li key={rem.id} id={`${listId}-${rem.id}`} role="option" aria-selected={position === shown}
      onMouseDown={event => { event.preventDefault(); complete(rem); }} onMouseEnter={() => setIndex(position)}>
      <RemPicture rem={rem} size={20} /><span>{rem.name}</span>{rem.default ? <small>default</small> : null}
    </li>)}
  </ul> : null;
  const textareaProps = matches.length
    ? { role: "combobox", "aria-expanded": true, "aria-controls": listId, "aria-autocomplete": "list", "aria-activedescendant": `${listId}-${matches[shown].id}` }
    : null;
  return { list, onKeyDown, onCaretChange, caretRequest, textareaProps };
}

function Composer({ rems = null, disabled, replying, request, offline, onShowMessage, canShow, editable, unread = "", editLast = "" }) {
  const { draft, attachments, error: attachmentError, replyTo, screen, replaces, unreadEdit } = useRemComposerState();
  // An edit after Cancel only replaces the message while that is still the last one whose reply
  // was cancelled. An edit of a message Rem hasn't read replaces it while Rem still hasn't; once
  // Rem has read it the box says so and Send waits for × (send it as a new message) or Cancel.
  const cancelledEdit = Boolean(replaces) && replaces === editable;
  const editing = cancelledEdit || (replaces && unreadEdit) ? replaces : null;
  const readMeanwhile = Boolean(editing) && !cancelledEdit && !unread.split(" ").includes(editing);
  const editNotice = cancelledEdit ? "Editing your message. Sending replaces it and Rem answers the new one." : readMeanwhile ? ALREADY_READ : EDITING_UNREAD;
  const [focusRequest, setFocusRequest] = useState(0);
  const mentions = useMentions(rems, draft);
  useEffect(() => { restoreRemComposerDraft(); }, []);
  const send = async () => {
    const text = draft.trim();
    if ((!text && !attachments.length && !screen) || disabled || readMeanwhile) return;
    updateRemComposer({ draft: "", attachments: [], error: "", replyTo: null, screen: null, replaces: null, unreadEdit: false });
    // A message that doesn't send stays in the conversation with Try again and Edit.
    await sendRemMessage(text, attachments, null, replyTo, screen, editing);
  };
  useEffect(() => {
    if (applyRemComposerRequest(request)) setFocusRequest(current => current + 1);
  }, [request]);
  // Up arrow in the empty box does what that message's Edit does.
  const editLastMessage = () => {
    if (!editLast) return false;
    if (editLast === editable) editCancelledRemMessage(editLast);
    else editUnreadRemMessage(editLast);
    return true;
  };
  return <div className="rem-composer">
    {editing ? <div className="rem-editing" role="status">
      <Pencil size={13} aria-hidden="true" /><span>{editNotice}</span>
      <button type="button" className="rem-quote-cancel" onClick={() => { updateRemComposer({ replaces: null, unreadEdit: false }); setFocusRequest(current => current + 1); }} aria-label="Stop editing" title="Stop editing: send this as a new message instead"><X size={14} aria-hidden="true" /></button>
    </div> : null}
    {replyTo ? <ReplyQuote composing reference={replyTo} onShow={canShow(replyTo) ? () => onShowMessage(replyTo.id) : null}
      onCancel={() => { updateRemComposer({ replyTo: null }); setFocusRequest(current => current + 1); }} /> : null}
    {mentions.list}
    <ChatComposer
      inputLabel={rems ? "Message your Rems" : "Message Rem"}
      placeholder={offline ? "Rem isn't connected yet" : replying ? "Rem is replying… you can keep typing" : screen ? "Ask Rem about this screenshot" : attachments.length ? "Add a note about the attached file" : rems ? "Message your Rems · @ to pick one" : "Message Rem"}
      onTextareaKeyDown={rems ? mentions.onKeyDown : null}
      onEditLast={editLastMessage}
      onCaretChange={rems ? mentions.onCaretChange : null}
      caretRequest={mentions.caretRequest}
      textareaProps={mentions.textareaProps}
      sendLabel="Send"
      rem
      attachments={attachments}
      attachmentError={attachmentError}
      draft={draft}
      focusRequest={focusRequest}
      permissionOptions={[]}
      sendDisabled={disabled || readMeanwhile}
      onAddAttachments={files => attachToRemComposer(files)}
      onAttachmentErrorChange={error => updateRemComposer({ error })}
      onAttachmentsChange={attachments => updateRemComposer({ attachments })}
      onDraftChange={draft => updateRemComposer({ draft })}
      onActivity={noteRemTyping}
      onSend={() => void send()}
      tools={<ScreenButton disabled={disabled} />}
      extraTiles={screen ? <ScreenTile screen={screen} /> : null}
      extraContent={Boolean(screen)}
      extraNote={screenNote(screen)}
      holdAutoSend={Boolean(screen)}
    />
  </div>;
}
