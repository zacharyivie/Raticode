import { Fragment, memo, useCallback, useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from "react";
import { ArrowDown, ArrowLeft, Brain, Check, CheckCheck, ChevronDown, ChevronUp, ChevronsUp, Maximize2, MessageSquare, MoreHorizontal, Paperclip, Pencil, Search, Settings, Settings2, ShieldCheck, Sparkles, Target, Trash2, Undo2, X } from "lucide-react";
import ChatComposer, { AttachmentPreviewsToggle, MessageAttachments } from "./ChatComposer.jsx";
import MarkdownContent from "./MarkdownContent.jsx";
import RatFaceIcon from "./RatFaceIcon.jsx";
import RemAvatar from "./RemAvatar.jsx";
import RemPicture from "./RemPicture.jsx";
import RemStrip from "./RemStrip.jsx";
import SteadySpinner from "./SteadySpinner.jsx";
import { belongsTo, completeMention, hasAddedRems, mentionAt, mentionKey, mentionMatches, otherReplies, remById, remOf, replyingLanes, replyingRems, routedNote, routedTo, sendToChoices, showsRemNames, startsRun, waitingRems } from "../lib/rems.js";
import RemMemoryPanel, { MemoryNote } from "./RemMemoryPanel.jsx";
import RemChatSearch from "./RemChatSearch.jsx";
import EarlierReplies from "./EarlierReplies.jsx";
// Files on a reply; a paired phone that asked receives them too.
import { ReplyFiles } from "./RemMedia.jsx";
import { MessageGallery } from "./MessageGallery.jsx";
import { OutcomeGlyph, RemMenu, typeLabel } from "./RemHomeParts.jsx";
import { WorkflowDraftForMessage } from "./RemWorkflowDraft.jsx";
import { DecisionCard, DecisionEditCard } from "./RemDecisions.jsx";
import { RemComputerStep } from "./RemComputerStep.jsx";
import { FoldPinContext, FoldableText, revealFold, FollowUps, MessageActions, MessageDetails, NewMessagesPill, ProgressSteps, ReplyQuote, ResultActions, ResultCard } from "./RemRichParts.jsx";
import { ALREADY_READ, EDITING_UNREAD, READ_NOW_HINT, WAITING_LABEL, bodyWithoutCardLinks, cancellableReply, editableCancelledRequest, editableUnread, latestRemMessageId, newestEditableMessage, latestSuggestionMessageId, readCountdown, readCountdownText, replyTarget, runSteps, turnStatus } from "../lib/remRich.js";
import { selfWorkVerifiedLine } from "../lib/verifiedWork.js";
import { criteriaSummary, messageStamp, moreFilesLabel, moreTasksLabel, olderRepliesLabel, recentReplies, repliesLabel, replyGroups, replyPreview, replyRows, rowsByDay, selfWorkReportItems, selfWorkReportStats, latestWorkMessageIds, taskResultMessageIds, workStatus, workingCounts } from "../lib/remHome.js";
import { cardTickets } from "../lib/ticketMentions.js";
import { TicketPills } from "./TicketPill.jsx";
import AwayReport from "./RemAwayReport.jsx";
import { JUMP_HOLD_MS, followsAfterScroll, gapToEnd, readingPlace, restoreReadingPlace, wheelLeavesEnd } from "../lib/remScroll.js";
import { searchWords } from "../lib/remSearch.js";
import { selfWorkLine, threadsReadInChat, unreadThreadIds, useConversationLink, useConversationTickets, useConversationVisibility, useWindowAttention, windowAttentive } from "../lib/remConversations.js";
import { cancelRemReply, changeConversationThread, clearRemHistory, connectRemHome, dismissNotice, editCancelledRemMessage, editRemMessage, editUnreadRemMessage, loadEarlierRemMessages, loadRemHomeFixture, noteRemTyping, openRemThread, openTaskSheet, readRemNow, resetRemHomeStore, retryRemHistoryCleanup, retryRemMessage, sendRemMessage, setRemFilter, sendRemMessageTo, suggestMessage, takeBackRemMessage, useRemHome } from "../lib/remHomeStore.js";
import ProviderFallbackBanners from "./ProviderFallbackBanners.jsx";
import { openSelfWorkSettings } from "../lib/remKanban.js";
import { replyToRemMessage, applyRemComposerRequest, attachToRemComposer, updateRemComposer } from "../lib/remComposer.js";
import { remComposerFor, useRemComposerState } from "../lib/remComposerState.js";
import { clipboardAttachmentFiles, largePasteFile, transferContainsFiles } from "../lib/chatAttachments.js";
import { copiedFilePaths, readFileAttachments } from "../lib/fileAttachments.js";
import { ScreenButton, ScreenSentChip, ScreenTile, screenNote } from "./ScreenContext.jsx";
import { providerSettingsTarget, remChatProviderId, remProviderProblem, remProviderProblemText, remProviderSwitch, remProviderSwitchChanges } from "../lib/remProviderStatus.js";
import { apiUrl } from "../lib/api";
import { useMinuteClock } from "../lib/timeText.js";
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

// An Enter in the empty message box while the message just sent is on its way presses Read
// now if it shows within this many milliseconds; later, the Enter is forgotten.
const READ_SOON_MS = 4000;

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

export default function RemHomeWorkspace({ onStartComputer, avatar = {}, onOpenLink, onOpenSettings, onChangeSetting, remProvider = null }) {
  const store = useRemHome();
  const openLink = useConversationLink(onOpenLink);
  const [confirmClearId, setConfirmClearId] = useState(null);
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
  useEffect(() => {
    const request = store.messageRequest;
    if (!request) return;
    // Opening a report also closes search and reveals a folded or filtered message.
    if (request.reveal) jumpToResult(request.id);
    else setMessageFocus(request);
  }, [store.messageRequest, jumpToResult]);
  useEffect(() => connectRemHome(), []);
  const now = useMinuteClock(30000);
  const replying = store.conversation?.turn_state === "replying";
  // Rem waits to read the user's unread messages together until they stop typing.
  const waiting = store.conversation?.turn_state === "waiting";
  const working = useMemo(() => workingCounts(store.tasks, now), [store.tasks, now]);
  const added = hasAddedRems(store.rems);
  // The Rem whose messages the chat shows, from the pictures at the top; gone Rems show everyone.
  const filter = added && store.rems.some(rem => rem.id === store.remFilter) ? store.remFilter : null;
  const filtered = filter ? remById(store.rems, filter) : null;
  const previous = added && !filter && store.rems.find(rem => rem.id === store.previousRemFilter);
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
        {filtered || previous ? <p className="rem-strip-showing" role="status">
          Showing {filtered?.name || "everyone"}<span aria-hidden="true"> · </span>
          <button type="button" onClick={() => setRemFilter(previous?.id || null)}>{previous ? `Back to ${previous.name}` : "Show everyone"}</button>
        </p> : null}
        {/* The chat as it was last time shows at once; this says it's being brought up to date.
            It sits in the header, so it never covers a message. */}
        {store.cached && store.status === "loading" ? <p className="rem-updating" role="status"><SteadySpinner aria-hidden="true" className="motion-safe:animate-spin" size={12} />Updating…</p> : null}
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
        { label: "Clear history and tasks…", icon: Trash2, danger: true, disabled: store.resetting || store.cleaningHistory || Boolean(store.cleanupError) || store.status !== "ready", onSelect: () => setConfirmClearId(store.conversation?.id) },
      ]} />
    </header>
    {confirmClearId && confirmClearId === store.conversation?.id ? <div className="rem-clear-confirm" role="alertdialog" aria-labelledby="rem-clear-title" aria-describedby="rem-clear-description">
      <h3 id="rem-clear-title">Start fresh with Rem?</h3>
      <p id="rem-clear-description">Stop Rem’s running work and permanently remove its conversation, tasks, memories, and task threads, including archived copies. Your own threads, project files, and saved reports stay.</p>
      <div><button type="button" disabled={store.resetting} onClick={() => setConfirmClearId(null)}>Keep history</button><button type="button" data-danger="true" disabled={store.resetting} onClick={async () => { if (await clearRemHistory()) setConfirmClearId(null); }}>{store.resetting ? "Clearing…" : "Clear history and tasks"}</button></div>
    </div> : null}
    {showMemories ? <RemMemoryPanel now={now} onClose={() => setShowMemories(false)} /> : null}
    {store.cleanupError ? <div role="status" className="rem-home-notice" data-tone="attention">
      <span>History cleared. {store.cleanupError}</span>
      <button type="button" className="rem-stopped-retry" disabled={store.cleaningHistory} onClick={retryRemHistoryCleanup}>
        {store.cleaningHistory ? "Retrying…" : "Retry cleanup"}
      </button>
    </div> : null}
    {store.notice ? <div role="status" className="rem-home-notice"><span>{store.notice}</span><button type="button" aria-label="Dismiss" title="Dismiss" onClick={dismissNotice}><X size={14} /></button></div> : null}
    {store.status === "error" && store.error ? <div role="alert" className="rem-home-notice" data-tone="danger"><span>{store.error}</span></div> : null}
    {store.contextIssue ? <div role="status" className="rem-home-notice" data-tone="attention"><span>{store.contextIssue}</span></div> : null}
    <ProviderFallbackBanners items={store.providerFallbacks} rems={store.rems} filter={filter} added={added} now={now} />
    {store.cached && store.status === "offline" ? <div role="status" className="rem-home-notice" data-cached="true"><span>Rem isn't connected. This is the chat as it was last time.</span></div> : null}
    {/* An opened task shows in the Rem sidebar, so the conversation keeps its width. */}
    <div className="rem-home-main">
      {searching ? <RemChatSearch now={now} onJump={jumpToResult} onClose={closeSearch} /> : null}
      <Conversation onStartComputer={onStartComputer} key={store.conversation?.id || "loading"} store={store} filter={filter} added={added} now={now} replying={replying} waiting={waiting} avatar={avatar} onOpenLink={openLink} messageFocus={messageFocus} onShowMessage={showMessage} remProvider={remProvider} onOpenSettings={onOpenSettings} onChangeSetting={onChangeSetting} />
    </div>
  </section>;
}

function Conversation({ onStartComputer, store, filter = null, added = false, now, replying, waiting, avatar, onOpenLink, messageFocus, onShowMessage, remProvider, onOpenSettings, onChangeSetting }) {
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
  // The open groups showing every reply, not just the newest few (recentReplies). Hiding the
  // replies goes back to the newest few.
  const [wholeGroups, setWholeGroups] = useState(() => new Set());
  const showOlderReplies = useCallback(root => setWholeGroups(current => (current.has(root) ? current : new Set([...current, root]))), []);
  const toggleGroup = useCallback(root => {
    setOpenGroups(current => {
      const next = new Set(current);
      if (next.has(root)) next.delete(root); else next.add(root);
      return next;
    });
    setWholeGroups(current => {
      if (!current.has(root)) return current;
      const next = new Set(current);
      next.delete(root);
      return next;
    });
  }, []);
  // The conversation opened in full in place of the chat: its first message's ID, or null.
  // Back puts the chat back as it was, which stays underneath meanwhile.
  const [openRootId, setOpenRootId] = useState(null);
  const openRoot = openRootId ? groups.byId.get(openRootId) || null : null;
  // A jump made while it is open, to one of its messages (ConversationView's [focus]).
  const [viewFocus, setViewFocus] = useState(null);
  const openConversation = useCallback(id => { setViewFocus(null); setOpenRootId(id); }, []);
  const backFrom = useRef(null);
  const closeConversation = useCallback(() => { backFrom.current = openRootId; setOpenRootId(null); }, [openRootId]);
  // Back puts the focus on the conversation's first message in the chat, without scrolling.
  useLayoutEffect(() => {
    if (openRootId || !backFrom.current) return;
    const id = backFrom.current;
    backFrom.current = null;
    [...(scrollRef.current?.querySelectorAll?.("[data-message-id]") || [])].find(element => element.dataset.messageId === id)?.focus({ preventScroll: true });
  }, [openRootId]);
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
  const [onScreen, setOnScreen] = useState(() => new Map());
  const seeReplies = useCallback((root, messageId) => setOnScreen(current => {
    if (current.get(root) === messageId) return current;
    const next = new Map(current);
    if (messageId) next.set(root, messageId); else next.delete(root);
    return next;
  }), []);
  const attention = useWindowAttention();
  const seenThreads = useRef(new Map());
  useEffect(() => {
    for (const thread of threadsReadInChat(store.conversationThreads, onScreen, seenThreads.current, windowAttentive(), groups)) {
      void changeConversationThread(thread, { read: true });
    }
  }, [store.conversationThreads, onScreen, attention, groups]);
  // A group whose conversation thread is unread marks its "N replies" as new.
  const unreadThreads = useMemo(() => unreadThreadIds(store.conversationThreads), [store.conversationThreads]);
  const threads = useMemo(() => new Map(store.conversationThreads.map(thread => [thread.id, thread])), [store.conversationThreads]);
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
  const tickets = useConversationTickets(store);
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
  // The newest message in view that shows Edit, which the Up arrow in an empty message box edits.
  const editLast = useMemo(() => newestEditableMessage(openRoot ? [openRoot, ...(groups.members.get(openRoot.id) || [])] : visible, editable), [openRoot, groups, visible, editable]);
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
  // A whole reply group has one row if any of its messages is in this part of the
  // chat. A thread fetched separately can be known without having a chat row yet.
  const hasSearchRow = (messages, id) => {
    const root = groups.groupOf.get(id) || id;
    return messages.some(message => (groups.groupOf.get(message.id) || message.id) === root);
  };
  // A search result or "View in conversation" can name a message older than those loaded:
  // pages are read back to it, then it is shown as usual.
  const [focusLoads, setFocusLoads] = useState(0);
  useEffect(() => {
    if (!messageFocus || !store.earlier) return undefined;
    if (messageFocus.found ? hasSearchRow(store.messages, messageFocus.id) : shown.has(messageFocus.id)) return undefined;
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
  // A reply older than the newest few shows every reply in its group. A jump made while a
  // conversation is open in full goes back to the chat first.
  // A jump to a message in the open conversation scrolls it there (ConversationView's [focus]);
  // a jump anywhere else goes back to the chat first.
  const inOpen = id => Boolean(openRootId) && (id === openRootId || groups.groupOf.get(id) === openRootId);
  useLayoutEffect(() => {
    // Reply from the Conversations pane opens that conversation's message box.
    if (messageFocus?.rootId) {
      setOpenRootId(messageFocus.rootId);
      setViewFocus(messageFocus);
      return;
    }
    if (!messageFocus || !openRootId) return;
    if (inOpen(messageFocus.id)) { setViewFocus(messageFocus); return; }
    setOpenRootId(null);
    setFocusLoads(count => count + 1);
    // Only a new jump closes it, not opening a conversation after one.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [messageFocus]);
  const focusOpened = useRef(null);
  useLayoutEffect(() => {
    const root = messageFocus ? groups.groupOf.get(messageFocus.id) : "";
    if (!root || messageFocus.rootId || focusOpened.current === messageFocus) return;
    focusOpened.current = messageFocus;
    // A jump inside the open conversation leaves the chat's groups as they are.
    if (inOpen(messageFocus.id)) return;
    const replies = groups.members.get(root) || [];
    const older = !wholeGroups.has(root) && recentReplies(replies).older > replies.findIndex(reply => reply.id === messageFocus.id);
    if (openGroups.has(root) && !older) return;
    setOpenGroups(current => (current.has(root) ? current : new Set([...current, root])));
    if (older) showOlderReplies(root);
    setFocusLoads(count => count + 1);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [messageFocus, groups, openGroups, wholeGroups, showOlderReplies]);
  useLayoutEffect(() => {
    if (!messageFocus || openRootId) return;
    // Check after paging, before focusing. Another Rem's reply can already
    // be in a visible group, even while that group's replies are folded.
    if (messageFocus.found && filter && !hasSearchRow(visible, messageFocus.id) && hasSearchRow(store.messages, messageFocus.id)) {
      setRemFilter(null, filter);
      setFocusLoads(count => count + 1);
      return;
    }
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
    let frame = messageFocus.words?.length ? window.requestAnimationFrame?.(() => {
      frame = window.requestAnimationFrame?.(() => { frame = null; showMatch(scrollRef.current, message, messageFocus.words); });
    }) : null;
    const timer = window.setTimeout(() => { delete message.dataset.found; clearMatch(); }, 2400);
    return () => { if (frame) window.cancelAnimationFrame?.(frame); window.clearTimeout(timer); delete message.dataset.found; clearMatch(); };
    // Opening or closing a conversation doesn't repeat an earlier jump; closing one for a jump
    // counts a load (focusLoads), which runs this again.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [messageFocus, focusLoads]);
  // One message's row. [quoted] shows what it replies to: only replies inside a group do.
  // A group's root is drawn [live]: its card shows its task as it is now. Clicking a root that
  // [opens] its conversation shows the whole conversation in place of the chat. In the chat
  // ([named]), a self-work thread's first message has the objective it serves above it.
  const renderMessage = (message, { first = true, quoted = false, root = false, opens = false, named = false } = {}) => {
    const line = named ? selfWorkLine(message, store.conversationThreads) : "";
    // A message under the line starts a run of its own: its picture shows and no rule parts it from the line.
    const row = messageRow(message, { first: first || Boolean(line), quoted, root, opens });
    return line ? <Fragment key={message.id}><SelfWorkLine line={line} onOpen={() => openConversation(message.id)} />{row}</Fragment> : row;
  };
  const messageRow = (message, { first, quoted, root, opens }) => {
    // The other messages a reply answers, beyond the first, which the chat can show.
    const alsoShown = quoted && message.also_referenced?.length ? message.also_referenced.filter(canShow).map(reference => reference.id).join(" ") : "";
    return <Message key={message.id} message={message} quoted={quoted} rem={message.role === "user" ? null : authorOf(message)} face={message.role === "user" ? null : authorOf(message) || defaultRem} routed={message.role === "user" ? routedNote(message, store.rems, store.remsFormer) : ""} sendRems={message.role === "user" ? store.rems : null} readBy={message.role === "user" && added ? routedTo(message).map(id => remById(store.rems, id, store.remsFormer).name).join(", ") : ""} first={first} now={now} tasks={message.work ? taskLists.get(message.work.task_id) || NO_TASKS : message.kind === "self_work_report" ? store.tasks : NO_TASKS} tickets={tickets} onOpenLink={onOpenLink} live={root || liveWork.has(message.id)} followUps={message.id === followUpsFor} newest={message.id === newestRem} onShowMessage={quoted && message.refers_to && canShow(message.referenced) ? onShowMessage : null} alsoShown={alsoShown} onShowAlso={alsoShown ? onShowMessage : null} editable={message.id === editable} resultId={results.get(message.id) || ""} onShowResult={onShowMessage} onOpen={opens ? openConversation : null} />;
  };
  // The default Rem's line shows unless the chat is filtered to another Rem it isn't waiting for.
  const lineInFilter = !filter || filter === "rem" || waitingFor.some(rem => rem.id === filter);
  // Read now is on screen: Rem waits to read, in the chat or for a message in the open conversation.
  const readNowShown = waiting && lineInFilter && (!openRoot || store.messages.some(message => message.unread && inOpen(message.id)));
  // Rem's replies as they are written: every one in the chat, or in an open conversation
  // only those answering a message [within] it.
  const liveRows = (within = null) => {
    const mine = id => !within || (Boolean(id) && within(id));
    const replyLine = replying ? mine(store.conversation?.pending) : waiting && (!within || store.messages.some(message => message.unread && within(message.id)));
    return <>
      {/* While Rem replies, or waits to read the unread messages until the user stops typing. */}
      {/* Waiting for "@Cody …", the line shows Cody's picture and its label names Cody. */}
      {replyLine && lineInFilter ? <div className="rem-msg" data-role="rem" data-turn={waiting ? "waiting" : "replying"} data-rem={waiting && waitingFor.length ? waitingFor[0].id : undefined}><Face rem={waiting && waitingFor.length ? waitingFor[0] : defaultRem} /><div className="rem-msg-body">
        {added && !(waiting && waitingFor.length) ? <span className="rem-msg-author">Rem</span> : null}
        {replying && othersOf(defaultRem.id).length ? answering(store.conversation?.pending) : null}
        {/* The reply as it is written. Screen readers hear the finished message instead. */}
        {replying && store.conversation?.draft_reply ? <div className="rem-draft" aria-hidden="true"><MarkdownContent compact className="rem-markdown" value={store.conversation.draft_reply} /></div> : null}
        <TurnLine conversation={store.conversation} />
      </div></div> : null}
      {/* Rem answering messages it read while its first reply ran, at the same time. */}
      {othersOf(defaultRem.id).filter(reply => mine(reply.pending)).map(reply => <div key={reply.id} className="rem-msg" data-role="rem" data-turn="replying" data-reply={reply.id}><Face rem={defaultRem} /><div className="rem-msg-body">
        {added ? <span className="rem-msg-author">Rem</span> : null}
        {answering(reply.pending)}
        {reply.draft_reply ? <div className="rem-draft" aria-hidden="true"><MarkdownContent compact className="rem-markdown" value={reply.draft_reply} /></div> : null}
        <TurnLine conversation={reply} />
      </div></div>)}
      {/* Each added Rem answering its own messages at the same time, in its own lane, then
          its replies beside that one, each naming the message it answers. */}
      {lanes.map(({ rem, lane }) => <Fragment key={rem.id}>
        {mine(lane.pending) ? <LaneRow rem={rem} lane={lane} quote={othersOf(rem.id).length ? answering(lane.pending) : null} /> : null}
        {othersOf(rem.id).filter(reply => mine(reply.pending)).map(reply => <LaneRow key={reply.id} rem={rem} lane={reply} reply={reply.id} quote={answering(reply.pending)} />)}
      </Fragment>)}
      {/* An added Rem whose first reply finished while others it wrote beside it still run. */}
      {others.filter(reply => mine(reply.pending) && reply.rem_id !== defaultRem.id && !lanes.some(({ rem }) => rem.id === reply.rem_id)).map(reply => {
        const rem = remById(store.rems, reply.rem_id, store.remsFormer);
        return <LaneRow key={reply.id} rem={rem} lane={reply} reply={reply.id} quote={answering(reply.pending)} />;
      })}
    </>;
  };
  // The box takes messages before the first read answers: they show as sending and go once it has.
  const disabled = offline || store.resetting;
  const drop = useRemDropZone();
  return <div className="rem-convo" {...drop.handlers}>
    {drop.dragging ? <div className="rem-drop" role="status" aria-live="polite"><Paperclip aria-hidden="true" size={20} /><span>Drop files to attach</span></div> : null}
    {/* The chat, with a conversation opened in full over it. The chat stays underneath as it
        was, so Back finds it where you left it. */}
    <div className="rem-chat-area">
      <div ref={scrollRef} className="rem-stream" aria-hidden={openRoot ? true : undefined} inert={openRoot ? "" : undefined} onPointerDown={releasePlace} onTouchStart={releasePlace} onKeyDown={releasePlace} onWheel={event => {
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
                if (row.root) return <ReplyGroup key={row.key} root={row.root} replies={row.replies} total={threads.get(row.root.id)?.replies} open={openGroups.has(row.root.id)} whole={wholeGroups.has(row.root.id)} unread={unreadThreads.has(row.root.id)} onToggle={toggleGroup} onShowOlder={showOlderReplies} onOpen={openConversation} onSeen={openRoot ? null : seeReplies} first={first} tasks={store.tasks} onOpenLink={onOpenLink} renderMessage={renderMessage} />;
                return renderMessage(row.message, { first, named: true });
              })}
            </div>) : filter && store.messages.length ? <p className="rem-filter-empty">No messages from {remById(store.rems, filter).name} here yet.</p> : <Welcome offline={offline} loading={store.status === "loading"} avatar={avatar} remProvider={remProvider} onOpenSettings={onOpenSettings} onChangeSetting={onChangeSetting} />}
          </FoldPinContext.Provider>
          {liveRows()}
        </div>
      </div>
      {openRoot ? <ConversationView root={openRoot} replies={groups.members.get(openRoot.id) || []} title={conversationTitle(openRoot, store.conversationThreads)}
        thread={threads.get(openRoot.id)}
        onBack={closeConversation} onSeen={seeReplies} renderMessage={renderMessage} live={liveRows(inOpen)} focus={viewFocus} />
        : null}
    </div>
    {/* A line with no height at the composer's top edge: the button sits just above it,
        so it never covers what you type, however tall the composer grows. */}
    <div className="rem-new-anchor">{openRoot ? null : <NewMessagesPill count={unseen} onClick={jumpToLatest} />}</div>
    <Composer key={openRoot?.id || ""} onStartComputer={onStartComputer} rems={added ? store.rems : null} disabled={disabled} replying={replying} request={store.composerRequest} offline={offline} onShowMessage={onShowMessage} canShow={canShow} editable={editable} messages={store.messages} editLast={editLast}
      conversation={openRoot ? replyTarget(openRoot) : null} readNow={readNowShown} />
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

// Why the app writing Rem's chat replies can't run here, or { kind: "none" } when no app
// can, read from the providers' saved state without launching any of them, or null.
// Checked again when providers change. swap is the app the welcome offers instead, or null.
function useRemProviderProblem(remProvider, active) {
  const id = remChatProviderId(remProvider);
  const [capabilities, setCapabilities] = useState(null);
  useEffect(() => {
    if (!active) return undefined;
    let live = true;
    const load = () => fetch(apiUrl("/provider/capabilities?snapshot=1"))
      .then(response => (response.ok ? response.json() : null))
      .then(payload => { if (live && Array.isArray(payload?.providers)) setCapabilities(payload.providers); })
      .catch(() => {});
    void load();
    window.addEventListener("raticode:providers-changed", load);
    return () => { live = false; window.removeEventListener("raticode:providers-changed", load); };
  }, [active]);
  const problem = active ? remProviderProblem(capabilities, id) : null;
  return { problem, swap: remProviderSwitch(capabilities, id, problem) };
}

// Rem's animated sprite greets you here; the rat face stands in when the sprite is turned off.
// When Rem's app can't run here, the welcome says so in place of the ideas. With no app
// ready at all, choosing another in Settings › Rem can't help, so it opens Settings › Providers.
// When the app isn't installed or is turned off and another is ready, Use <app> saves that
// one the way Settings › Rem would; nothing changes until it is pressed.
function Welcome({ offline, loading, avatar, remProvider = null, onOpenSettings, onChangeSetting }) {
  const { problem, swap } = useRemProviderProblem(remProvider, !offline && !loading);
  // Rem's chat has its own provider setting when one is chosen; otherwise the default one.
  const field = remProvider?.chatProvider ? "chatProvider" : "provider";
  const none = problem?.kind === "none";
  const openFix = () => onOpenSettings?.(none ? providerSettingsTarget("", problem) : { selectors: [`[data-setting-row="${field}"] select`] });
  const useOther = () => { for (const [path, value] of remProviderSwitchChanges(field, swap.id)) onChangeSetting(path, value); };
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
        <div className="rem-provider-problem-actions">
          {swap && onChangeSetting ? <button type="button" className="rem-quiet-button" onClick={useOther}>
            <Check size={14} aria-hidden="true" />Use {swap.name}
          </button> : null}
          <button type="button" className="rem-quiet-button" onClick={openFix}>
            <Settings size={14} aria-hidden="true" />{none ? "Open Settings › Providers" : "Open Settings › Rem"}
          </button>
        </div>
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

// Words said aloud through RT Computer Use's live voice. The message shows what Rem understood;
// [heard] is what speech recognition heard, kept for when Rem got it wrong.
function SaidAloud({ heard }) {
  const title = heard ? `What Rem understood. Speech recognition heard: “${heard}”` : "You said this aloud through RT Computer Use's live voice.";
  return <span className="rem-msg-source" data-heard={heard ? true : undefined} title={title}>Said aloud</span>;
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
const Message = memo(function Message({ message, quoted = false, rem = null, face = null, routed = "", sendRems = null, readBy = "", first, now, tasks, tickets = null, onOpenLink, live = true, followUps = false, newest = false, onShowMessage = null, alsoShown = "", onShowAlso = null, editable = false, resultId = "", onShowResult = null, onOpen = null }) {
  const stamp = <MessageStamp iso={message.created_at} now={now} />;
  // A conversation's first message opens the whole conversation when clicked anywhere but on
  // a link, button, file or field, or after selecting its text.
  const opens = onOpen ? { "data-opens": true, title: "Open conversation", onClick: event => { if (opensConversation(event)) onOpen(message.id); } } : null;
  // A reply to several messages Rem read together has a banner for each, stacked.
  const also = Array.isArray(message.also_referenced) ? message.also_referenced : [];
  const showable = new Set(alsoShown.split(" ").filter(Boolean));
  const quote = quoted && (message.referenced || also.length) ? <>
    {message.referenced ? <ReplyQuote reference={message.referenced} onShow={onShowMessage ? () => onShowMessage(message.refers_to) : null} /> : null}
    {also.map((reference, index) => <ReplyQuote key={reference?.id || index} reference={reference} onShow={onShowAlso && showable.has(reference?.id) ? () => onShowAlso(reference.id) : null} />)}
  </> : null;
  if (message.role === "user") {
    // On the server but not read yet: sent, so not dimmed like a message still sending.
    return <div className="rem-msg" data-message-id={message.id} tabIndex={-1} data-role="user" data-first={first || undefined} data-pending={(message.pending && !message.unread) || undefined} {...opens}>
      <MessageGallery><div className="rem-bubble">
        {quote}
        {message.failed && message.screen ? <div>Screenshot of {message.screen.name}</div> : null}
        {message.attachments?.length ? <div className="rem-bubble-files"><MessageAttachments attachments={message.attachments} inverse onOpenLink={onOpenLink} /></div> : null}
        {message.body ? <FoldableText id={message.id}>{message.body}</FoldableText> : null}
      </div></MessageGallery>
      {message.failed ? <p className="rem-msg-failed">Didn’t send. <button type="button" onClick={() => retryRemMessage(message.id)}>Try again</button> <button type="button" onClick={() => editRemMessage(message.id)}>Edit</button></p>
        : message.pending && message.waiting && !message.unread ? <p className="rem-msg-waiting" role="status">Sends when Rem finishes replying</p>
        : <>{routed ? <RoutedNote message={message} note={routed} rems={sendRems} /> : null}<div className="rem-msg-foot">{editableUnread(message) ? <UnreadActions id={message.id} /> : null}{editable ? <button type="button" className="rem-msg-edit" onClick={() => editCancelledRemMessage(message.id)} title="Put this message back in the message box to change it and send it again. The edit takes its place.">
            <Pencil size={13} aria-hidden="true" />Edit</button> : null}{message.pending ? null : <MessageActions message={message} />}{message.screen_capture ? <ScreenSentChip name={message.screen_capture} /> : null}{message.source === "workflow" ? <WorkflowSource workflow={message.workflow} /> : null}{message.source === "after" ? <QueuedSource after={message.queued_after} /> : null}{message.source === "voice" ? <SaidAloud heard={typeof message.heard === "string" ? message.heard : ""} /> : null}{message.source === "plan" ? <span className="rem-msg-source" title="Raticode sent this when you settled the plan's last question, so Rem files the work.">Your plan's answers</span> : null}{stamp}<ReadMark message={message} rem={readBy} /></div></>}
    </div>;
  }
  // A self-work report shows its numbers as a table in place of its text.
  const reportStats = selfWorkReportStats(message);
  // A Rem message right after another Rem message gets a faint rule above it (data-follows).
  return <div className="rem-msg" data-message-id={message.id} tabIndex={-1} data-role="rem" data-rem={rem?.id} data-first={first || undefined} data-follows={first ? undefined : true} {...opens}>
    {first ? <Face rem={face || rem} /> : <span className="rem-face-space" aria-hidden="true" />}
    {/* The message's pictures, in its text, its files and the files it links, open as one set. */}
    <MessageGallery><div className="rem-msg-body">
      {first && rem ? <span className="rem-msg-author">{rem.name}</span> : null}
      {quote}
      {message.running_task ? <RunningTaskMessage message={message} /> : reportStats ? <SelfWorkReportStats stats={reportStats} /> : <FoldableText id={message.id} startOpen={newest}>
        <MarkdownContent onOpenRelativeLink={onOpenLink} compact className="rem-markdown" fileMentions={message.file_mentions} loadWebImages={Boolean(message.sources?.length || message.result?.sources?.length)} tickets={tickets} value={message.result ? bodyWithoutCardLinks(message.body, message.result) : message.body} />
      </FoldableText>}
      {message.computer_step ? <RemComputerStep messageId={message.id} card={message.computer_step} /> : null}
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
      {/* Files the message links to, as small chips; Show previews opens them as tiles. They stay where they are; a chip previews or opens the file. */}
      {message.linked_files?.length ? <div role="group" aria-label="Linked files"><MessageAttachments attachments={message.linked_files} onOpenLink={onOpenLink} htmlRows compact /></div> : null}
      {followUps ? <FollowUps suggestions={message.suggestions} /> : null}
      {/* The time and the message's actions (Reply, Copy, model and time) share one line. */}
      <div className="rem-msg-foot">{stamp}<MessageActions message={message} /></div>
    </div></MessageGallery>
  </div>;
});

// Keep proposals out of Markdown, link previews and folding. Only the separate
// desktop review window can accept a click on Run.
function RunningTaskMessage({ message }) {
  const { question, command, open, answered, claimed } = message.running_task;
  const [title, ...lines] = message.body.split("\n");
  const [error, setError] = useState("");
  const review = window.goferDesktop?.rem?.reviewTaskCommand;
  async function showCommand() {
    setError("");
    try { await review(message.id, command); }
    catch (failure) { setError(failure.message); }
  }
  return <div className="rem-running-task">
    <div className="rem-running-title"><strong>@You</strong>{title.replace(/^@You · /, "")}</div>
    <p>{lines.join(" ")}</p>
    {command ? <code dir="ltr">{command}</code> : null}
    {question && open ? <div className="rem-running-actions">
      <button type="button" onClick={() => replyToRemMessage(replyTarget(message))}>Answer task</button>
      {command && !claimed && review ? <button type="button" onClick={showCommand}>Review command…</button> : null}
      {command && !claimed && !review ? <small>Review this command in the desktop app.</small> : null}
      {claimed ? <small>Command already requested</small> : null}
    </div> : question ? <div className="rem-running-actions">
      <small>{answered ? "Answered" : "This turn has ended"}</small>
      <button type="button" onClick={() => openRemThread(message.running_task.thread_id)}>Open thread</button>
    </div> : null}
    {error ? <p role="alert">{error}</p> : null}
  </div>;
}

// "Self-work · Improve UX quality" above the first message of the thread self-work keeps for
// one objective (remConversations' selfWorkLine). Clicking it opens the conversation. Its hover
// text has the whole line, for an objective's name cut short.
function SelfWorkLine({ line, onOpen }) {
  return <button type="button" className="rem-thread-objective" onClick={onOpen} title={`Open conversation: ${line}`}>
    <Target size={12} aria-hidden="true" /><span>{line}</span>
  </button>;
}

// A message with replies, as a Teams channel shows a post: the message, then what its
// replies carry as it is now (the 3 tasks heard from most recently and their messages' files,
// as small chips, with "7 more tasks" and "4 more files" opening the conversation for the rest) and
// one row of Show previews, "4 more files", "3 replies", which opens them below, and Open conversation. Open replies show what each one replies to. While its
// conversation thread is [unread], "3 replies" has a dot and is named "3 replies, new".
// Closed, it still shows a question a running task waits on, which closes within minutes, and
// what RT Computer Use waits on the user for, until it goes on.
function ReplyGroup({ root, replies, total = 0, open, whole = false, unread = false, onToggle, onShowOlder, onOpen, onSeen, first, tasks, onOpenLink, renderMessage }) {
  const summary = replyPreview(root);
  const count = Math.max(total, replies.length);
  const asking = open ? [] : replies.filter(reply => (reply.running_task?.question && reply.running_task.open) || reply.computer_step?.open);
  // Open, it shows the newest few replies under "View 3 older replies", which shows the rest.
  const { older, shown } = recentReplies(replies, whole);
  // Open replies say "Hide replies"; reading them marks the thread read.
  const isNew = unread && !open;
  const repliesRef = useRef(null);
  useConversationVisibility(repliesRef, root.id, open && shown.at(-1)?.id, onSeen);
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
  // Show previews for the files' chips sits in the row under them, with the rest.
  const [previews, setPreviews] = useState(false);
  const [previewable, setPreviewable] = useState(false);
  const fileActions = (previewable && summary.files.length > 0) || summary.moreFiles > 0;
  return <div className="rem-reply-group" data-open={open || undefined} data-root={root.id}>
    {renderMessage(root, { first, root: true, opens: true, named: true })}
    <div className="rem-reply-summary">
      {summary.tasks.length ? <ul className="rem-reply-tasks" aria-label="Tasks in the replies">
        {summary.tasks.map(work => <ReplyTask key={work.task_id} work={work} tasks={tasks} />)}
      </ul> : null}
      {summary.moreTasks ? <ReplyMore count={summary.moreTasks} label={moreTasksLabel} onOpen={() => onOpen(root.id)} /> : null}
      {summary.files.length ? <div className="rem-reply-files" role="group" aria-label="Files in the replies"><MessageAttachments attachments={summary.files} onOpenLink={onOpenLink} htmlRows compact previews={previews} onPreviews={setPreviews} onPreviewable={setPreviewable} /></div> : null}
      {/* One row: what the files offer (Show previews, 4 more files), then the replies. */}
      <div className="rem-reply-actions">
        {previewable && summary.files.length ? <AttachmentPreviewsToggle previews={previews} onToggle={() => setPreviews(value => !value)} className="rem-reply-toggle rem-reply-previews" /> : null}
        {summary.moreFiles ? <ReplyMore count={summary.moreFiles} label={moreFilesLabel} onOpen={() => onOpen(root.id)} /> : null}
        {fileActions ? <span className="rem-reply-sep" aria-hidden="true" /> : null}
        <button ref={toggleRef} type="button" className="rem-reply-toggle" aria-expanded={open} aria-label={isNew ? `${repliesLabel(count)}, new` : undefined} data-unread={isNew || undefined} onClick={() => onToggle(root.id)}>
          {open ? <ChevronUp size={14} aria-hidden="true" /> : <MessageSquare size={14} aria-hidden="true" />}{open ? "Hide replies" : repliesLabel(count)}
          {isNew ? <span aria-hidden="true" className="rem-reply-new" /> : null}
        </button>
        {/* Clicking the message itself does the same. */}
        <button type="button" className="rem-reply-toggle rem-reply-open" onClick={() => onOpen(root.id)} title="Show every message in this conversation, with a message box to write in it">
          <Maximize2 size={13} aria-hidden="true" />Open conversation
        </button>
      </div>
    </div>
    {open ? <div ref={repliesRef} className="rem-replies" role="group" aria-label={repliesLabel(count)}>
      {older ? <button type="button" className="rem-reply-toggle rem-reply-older" onClick={() => onShowOlder(root.id)}>
        <ChevronsUp size={14} aria-hidden="true" />{olderRepliesLabel(older)}
      </button> : null}
      {shown.map((reply, index) => renderMessage(reply, { first: index === 0 || startsRun(shown[index - 1], reply), quoted: true }))}
      <button type="button" className="rem-reply-toggle rem-reply-hide-end" aria-expanded="true" onClick={hideFromEnd}>
        <ChevronUp size={14} aria-hidden="true" />Hide replies
      </button>
    </div> : asking.length ? <div className="rem-replies" role="group" aria-label="Waiting for you">
      {asking.map((reply, index) => renderMessage(reply, { first: index === 0 || startsRun(asking[index - 1], reply) }))}
    </div> : null}
  </div>;
}

// Whether a click on a conversation's first message opens the conversation: a click on its
// bubble or text, not on a link, button, file tile, field or anything else that does its own
// thing, not beside the message, and not the end of selecting the message's text.
const OWN_CLICKS = new Set(["A", "BUTTON", "INPUT", "TEXTAREA", "SELECT", "SUMMARY", "LABEL", "VIDEO", "AUDIO", "IMG", "DETAILS"]);
const OWN_ROLES = new Set(["button", "link", "menu", "menuitem", "checkbox", "switch", "tab", "dialog"]);
function opensConversation(event) {
  if (String(window.getSelection?.() || "").trim()) return false;
  let inside = false;
  for (let node = event.target; node && node !== event.currentTarget; node = node.parentElement || node.parentNode) {
    if (OWN_CLICKS.has(node.tagName) || OWN_ROLES.has(node.getAttribute?.("role")) || node.isContentEditable) return false;
    if (/(^|\s)(rem-bubble|rem-msg-body)(\s|$)/.test(node.getAttribute?.("class") || "")) inside = true;
  }
  return inside;
}

// A conversation's name: the one it has in the Conversations pane, or its first words.
function conversationTitle(root, threads = []) {
  return threads.find(thread => thread.id === root.id)?.title || replyTarget(root, 80).body || "Conversation";
}

// One conversation in full, in place of the chat: its first message, every reply with what it
// replies to, files and tasks, and Rem's replies as they are written ([live]). It opens at the
// newest message and follows new ones until you scroll up. Back (top left) returns to the chat.
// While it shows, its replies count as read, as open replies on screen do (onSeen), and the
// message box writes in this conversation (Composer's [conversation]).
function ConversationView({ root, replies, thread, title, onBack, onSeen, renderMessage, live, focus = null }) {
  const scrollRef = useRef(null);
  const pinned = useRef(true);
  const last = useRef(null);
  const backRef = useRef(null);
  const toEnd = useCallback(() => {
    const element = scrollRef.current;
    if (element && pinned.current) element.scrollTop = element.scrollHeight;
  }, []);
  useLayoutEffect(() => { backRef.current?.focus({ preventScroll: true }); }, []);
  // A quote of a message in this conversation, clicked here, scrolls to it and marks it a moment.
  useLayoutEffect(() => {
    const message = focus ? [...(scrollRef.current?.querySelectorAll?.("[data-message-id]") || [])].find(element => element.dataset.messageId === focus.id) : null;
    if (!message) return undefined;
    pinned.current = false;
    message.focus({ preventScroll: true });
    message.scrollIntoView({ block: "center" });
    message.dataset.found = "true";
    const timer = window.setTimeout(() => { delete message.dataset.found; }, 2400);
    return () => { window.clearTimeout(timer); delete message.dataset.found; };
  }, [focus]);
  // Every change (a new reply, Rem writing one) keeps the newest message in view while pinned.
  useLayoutEffect(toEnd);
  // Rows lay out at their real height as they come near (content-visibility), and images load.
  useEffect(() => {
    const inner = scrollRef.current?.firstElementChild;
    if (!inner || typeof ResizeObserver === "undefined") return undefined;
    const observer = new ResizeObserver(toEnd);
    observer.observe(inner);
    return () => observer.disconnect();
  }, [toEnd]);
  const id = root.id;
  useConversationVisibility(scrollRef, id, replies.at(-1)?.id || id, onSeen);
  return <section className="rem-conversation-view" aria-label={`Conversation: ${title}`}>
    <div className="rem-conversation-view-head">
      <button ref={backRef} type="button" className="rem-conversation-back" aria-label="Back to all conversations" title="Back to all conversations" onClick={onBack}>
        <ArrowLeft size={17} aria-hidden="true" />
      </button>
      <h2 title={title}>{title}</h2>
      <span className="rem-conversation-view-count">{repliesLabel(Math.max(thread?.replies || 0, replies.length))}</span>
    </div>
    <div ref={scrollRef} className="rem-stream" onWheel={event => { if (wheelLeavesEnd(event, scrollRef.current)) pinned.current = false; }} onScroll={event => {
      const element = event.currentTarget;
      const position = { top: element.scrollTop, gap: gapToEnd(element) };
      pinned.current = followsAfterScroll(pinned.current, position, last.current);
      last.current = position;
    }}>
      <div className="rem-stream-inner" role="log" aria-label="Messages in this conversation" aria-live="polite">
        <FoldPinContext.Provider value={toEnd}>
          {renderMessage(root, { first: true, root: true })}
          <EarlierReplies root={root} replies={replies} thread={thread} scrollRef={scrollRef} pinned={pinned} />
          {/* The first message is right above, so a reply to it shows no quote of it here. */}
          {replies.map((reply, index) => renderMessage(reply, { first: index === 0 || startsRun(replies[index - 1], reply), quoted: reply.refers_to !== id }))}
        </FoldPinContext.Provider>
        {live}
      </div>
    </div>
  </section>;
}

// One task a group's replies carry, as it is now. It opens the task like its card does.
// "7 more tasks" or "4 more files" under what a conversation's first message lists: opens
// the conversation, which shows every task card and file.
function ReplyMore({ count, label, onOpen }) {
  return <button type="button" className="rem-reply-toggle rem-reply-more" onClick={onOpen} title="Open the conversation to see them all">{label(count)}</button>;
}

function ReplyTask({ work, tasks }) {
  const status = workStatus(work, tasks);
  return <li data-tone={status.tone}>
    <button type="button" className="rem-reply-task" disabled={!status.taskId} onClick={() => status.taskId && openTaskSheet(status.taskId)} title={status.taskId ? "Task details" : undefined}>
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
  const counts = message.self_work_report.counts;
  const total = counts?.tasks_total;
  const omitted = counts?.attention_omitted;
  return <details className="rem-sw-tasks">
    <summary>
      Tasks ({total >= items.length ? `${items.length} of ${total} listed` : items.length})
      {omitted > 0 ? <span> · {omitted} failed or blocked {omitted === 1 ? "task" : "tasks"} omitted</span> : null}
    </summary>
    <ul className="rem-sw-report" aria-label="What self-work did">
      {items.map(item => {
        const content = <><span className="rem-sw-report-title">{item.title}</span>{item.outcome ? <small>{item.outcome}</small> : null}</>;
        const open = item.taskId ? () => openTaskSheet(item.taskId) : item.threadId ? () => openRemThread(item.threadId) : null;
        return <li key={item.key} data-tone={item.tone}>
          {open ? <button type="button" onClick={open} title={item.taskId ? "Task details" : "Open thread"}>{content}</button> : <span className="rem-sw-report-row">{content}</span>}
        </li>;
      })}
    </ul>
  </details>;
}

// Edit and Take back under the user's message while Rem hasn't read it (one check). Edit puts it
// back in the message box and sending replaces it where it stands; Take back removes it from
// what Rem will read and puts it back in the box, so nothing is lost.
// The line under your message saying who has it, with Send to… beside it: the other Rems, each
// with its picture. Picking one hands the message to that Rem, which answers it instead.
function RoutedNote({ message, note, rems }) {
  const choices = message.pending ? [] : sendToChoices(message, rems || []);
  const items = choices.map(rem => ({
    label: rem.name,
    title: `${rem.name} answers this message instead`,
    icon: () => <RemPicture rem={rem} size={18} />,
    onSelect: () => void sendRemMessageTo(message.id, rem.id),
  }));
  return <div className="rem-msg-routed">
    <span>{note}</span>
    {items.length ? <RemMenu label="Send to…" className="rem-send-to" trigger={<>Send to…<ChevronDown size={11} aria-hidden="true" /></>} items={items} /> : null}
  </div>;
}

function UnreadActions({ id }) {
  return <>
    <button type="button" className="rem-msg-edit" onClick={() => editUnreadRemMessage(id)} title="Put this message back in the message box to change it. Sending replaces it before Rem reads it.">
      <Pencil size={13} aria-hidden="true" />Edit</button>
    <button type="button" className="rem-msg-edit" onClick={() => void takeBackRemMessage(id)} title="Rem won't read this message. Its words and files go back in the message box.">
      <Undo2 size={13} aria-hidden="true" />Take back</button>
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

// Live view of the thread Rem started for a request, on one line: the task's glyph, its title
// and where it stands, then Open thread, Review and Go to result. The arrow at the end shows
// the run's steps under it. The thread link is always shown. Earlier cards for the same run
// point to the newest one instead of repeating its state. A start card whose run has finished
// offers Go to result, which jumps to the update the run finished with (resultId) as a reply's
// quote does. It stays hidden while there is no such update, or while the run works again,
// such as fixing what its review found.
function WorkCard({ work, tasks, live = true, tickets = null, resultId = "", onShowResult = null }) {
  const [steps, setSteps] = useState(false);
  const stepsId = useId();
  const current = workStatus(work, tasks);
  const refs = cardTickets(work, current.run);
  const status = live ? current : { ...current, tone: "neutral", spinning: false, state: "earlier", label: "Latest update below", verificationThreadId: null };
  const checks = !live || status.state === "succeeded" ? "" : criteriaSummary(status.criteria);
  const hasSteps = live && runSteps(status.state, { reachedCheck: Boolean(status.run?.verification_thread_id), step: status.step }).length > 0;
  const result = resultId && onShowResult && !(current.run && current.active);
  return <div className="rem-work" data-tone={status.tone} data-spinning={status.spinning || undefined} data-earlier={live ? undefined : true}>
    <span className="rem-work-glyph"><OutcomeGlyph status={status} /></span>
    <button type="button" className="rem-work-main" disabled={!status.taskId} onClick={() => status.taskId && openTaskSheet(status.taskId)} title={status.taskId ? "Task details" : undefined}>
      <strong>{status.title}</strong>
      <small>{[status.type ? typeLabel(status.type) : "", status.label, checks].filter(Boolean).join(" · ")}</small>
    </button>
    <div className="rem-work-links">
      {status.threadId ? <button type="button" onClick={() => openRemThread(status.threadId)}><MessageSquare size={13} aria-hidden="true" />Open thread</button> : work.run_id ? <span className="rem-work-pending">Thread starting…</span> : null}
      {status.verificationThreadId && status.verificationThreadId !== status.threadId && status.state !== "succeeded" ? <button type="button" onClick={() => openRemThread(status.verificationThreadId)} aria-label="Open review thread" title="Open review thread"><ShieldCheck size={13} aria-hidden="true" /><span>Review</span></button> : null}
      {result ? <button type="button" onClick={() => onShowResult(resultId)} aria-label={`Go to result for ${status.title}`} title="Show the message this task finished with"><ArrowDown size={13} aria-hidden="true" /><span>Go to result</span></button> : null}
      {hasSteps ? <button type="button" className="rem-work-steps-toggle" aria-expanded={steps} aria-controls={stepsId} aria-label={steps ? "Hide progress" : "Show progress"} title={steps ? "Hide progress" : "Show progress"} onClick={() => setSteps(value => !value)}>
        {steps ? <ChevronUp size={14} aria-hidden="true" /> : <ChevronDown size={14} aria-hidden="true" />}
      </button> : null}
    </div>
    {hasSteps && steps ? <div id={stepsId} className="rem-work-steps"><ProgressSteps status={status} now={new Date()} /></div> : null}
    {refs.length ? <div className="rem-work-tickets"><TicketPills refs={refs} index={tickets} label={`Tickets for ${status.title}`} withProject /></div> : null}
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
        const composer = remComposerFor();
        void readFileAttachments(copiedPaths).then(files => attachToRemComposer(files, composer), cause => composer.update({ error: cause.message }));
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
  // The messages whose Cancel was tapped (state.cancelling): the button says so from the tap
  // until the chat shows the reply stopped, and comes back if the backend refuses.
  const cancelling = useRemHome().cancelling.includes(cancellable);
  const cancel = () => { void cancelRemReply(cancellable, remId); };
  const countdown = readCountdownText(seconds);
  return <div className="rem-turn-line">
    <div className="rem-turn" role="status" aria-label={name ? `${name}: ${turnStatus(label)}` : turnStatus(label)}>
      <span className="rem-typing" aria-hidden="true"><i /><i /><i /></span>
      {label ? <span className="rem-turn-label" aria-hidden="true">{countdown ? `${label} · ${countdown}` : `${label}…`}</span> : null}
    </div>
    {cancellable ? <button type="button" className="rem-turn-cancel" title={`Stop ${name ? `${name}'s` : "this"} reply. Your message stays so you can send it again.`} disabled={cancelling} onClick={cancel}>
      {cancelling ? "Cancelling…" : "Cancel"}
    </button> : null}
    {/* Read now shows Rem reading at once (readRemNow), so this line goes the moment it's pressed. */}
    {waiting ? <button type="button" className="rem-turn-read-now" title="Have Rem read your messages now instead of waiting. They are still read together. Enter in the empty message box does the same." onClick={() => void readRemNow()}>
      Read now
    </button> : null}
  </div>;
}

// A plain Enter, not mid-composition: the key that presses Read now from the empty message box.
function readNowKey(event) {
  if (event.key !== "Enter" || event.shiftKey || event.ctrlKey || event.metaKey || event.altKey) return false;
  return !(event.nativeEvent?.isComposing || event.isComposing);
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

// With a conversation open in full, [conversation] is its first message (replyTarget): a message
// that replies to nothing in particular goes in that conversation, as a reply to its first message.
// [readNow]: Read now is on screen, so Enter in the empty box presses it. After Enter sends a
// message, a second Enter has Rem read it at once instead of waiting for another.
function Composer({ onStartComputer, rems = null, disabled, replying, request, offline, onShowMessage, canShow, editable, messages, editLast = "", conversation = null, readNow = false }) {
  const { composer, draft, attachments, error: attachmentError, replyTo, screen, replaces, unreadEdit } = useRemComposerState(conversation?.id ?? null);
  // An edit after Cancel only replaces the message while that is still the last one whose reply
  // was cancelled. An edit of a message Rem hasn't read replaces it while Rem still hasn't; once
  // Rem has read it the box says so and Send waits for × (send it as a new message) or Cancel.
  const cancelledEdit = Boolean(replaces) && replaces === editable;
  const editing = cancelledEdit || (replaces && unreadEdit) ? replaces : null;
  const original = unreadEdit && messages.find(message => message.id === replaces);
  const editBlocked = Boolean(editing) && !cancelledEdit && !original?.unread;
  const editNotice = cancelledEdit ? "Editing your message. Sending replaces it and Rem answers the new one."
    : !original ? "This message was already edited or taken back. Stop editing to send a new message."
    : editBlocked ? ALREADY_READ : EDITING_UNREAD;
  const [focusRequest, setFocusRequest] = useState(0);
  const mentions = useMentions(rems, draft);
  const send = async () => {
    const text = draft.trim();
    if ((!text && !attachments.length && !screen) || disabled || editBlocked) return;
    composer.clear();
    // A message that doesn't send stays in the conversation with Try again and Edit.
    await sendRemMessage(text, attachments, null, replyTo || conversation, screen, editing);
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
  // Nothing to send and nothing being edited: Enter reads now rather than doing nothing.
  const emptyBox = !disabled && !editing && !draft.trim() && !attachments.length && !screen;
  const enterReadsNow = readNow && emptyBox;
  // A message just sent that Rem doesn't have yet. Read now shows once it does, so an Enter
  // pressed meanwhile (a quick double Enter) is kept and presses Read now when it shows.
  const sendingOwn = messages.some(message => message.role === "user" && message.pending && !message.waiting && !message.failed);
  const readOnceShown = useRef(0);
  useEffect(() => {
    if (!readOnceShown.current) return;
    // Typing a follow-on message, or Read now never came: the early Enter is dropped.
    if (!emptyBox || Date.now() - readOnceShown.current > READ_SOON_MS) readOnceShown.current = 0;
    else if (readNow) { readOnceShown.current = 0; void readRemNow(); }
    else if (!sendingOwn) readOnceShown.current = 0;
  }, [readNow, sendingOwn, emptyBox]);
  const onTextareaKeyDown = event => {
    if (rems && mentions.onKeyDown(event)) return true;
    if (!emptyBox || !(readNow || sendingOwn) || !readNowKey(event)) return false;
    event.preventDefault();
    if (readNow) void readRemNow();
    else readOnceShown.current = Date.now();
    return true;
  };
  return <div className="rem-composer">
    {editing ? <div className="rem-editing" role="status">
      <Pencil size={13} aria-hidden="true" /><span>{editNotice}</span>
      <button type="button" className="rem-quote-cancel" onClick={() => { updateRemComposer({ replaces: null, unreadEdit: false }); setFocusRequest(current => current + 1); }} aria-label="Stop editing" title="Stop editing: send this as a new message instead"><X size={14} aria-hidden="true" /></button>
    </div> : null}
    {replyTo ? <ReplyQuote composing reference={replyTo} onShow={canShow(replyTo) ? () => onShowMessage(replyTo.id) : null}
      onCancel={() => { composer.cancelReply(); setFocusRequest(current => current + 1); }} /> : null}
    {mentions.list}
    <ChatComposer
      inputLabel={conversation && !replyTo ? "Message this conversation" : rems ? "Message your Rems" : "Message Rem"}
      placeholder={offline ? "Rem isn't connected yet" : replying ? "Rem is replying… you can keep typing" : screen ? "Ask Rem about this screenshot" : attachments.length ? "Add a note about the attached file" : conversation && !replyTo ? rems ? "Message this conversation · @ to pick a Rem" : "Message this conversation" : rems ? "Message your Rems · @ to pick one" : "Message Rem"}
      onTextareaKeyDown={onTextareaKeyDown}
      shortcutHint={enterReadsNow ? READ_NOW_HINT : undefined}
      onEditLast={editLastMessage}
      onCaretChange={rems ? mentions.onCaretChange : null}
      caretRequest={mentions.caretRequest}
      textareaProps={mentions.textareaProps}
      sendLabel="Send"
      onStartComputer={onStartComputer}
      rem
      attachments={attachments}
      attachmentError={attachmentError}
      draft={draft}
      focusRequest={focusRequest}
      permissionOptions={[]}
      sendDisabled={disabled || editBlocked}
      onAddAttachments={files => attachToRemComposer(files)}
      onAttachmentErrorChange={error => updateRemComposer({ error })}
      onAttachmentsChange={attachments => updateRemComposer({ attachments })}
      onDraftChange={draft => composer.update({ draft })}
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
