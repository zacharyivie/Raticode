import { useSyncExternalStore } from "react";
import { apiJson } from "./api.js";
import { uploadChatAttachments } from "./chatAttachments.js";
import { encodeScreen } from "./screenContext.js";
import { startPolling } from "./refresh.js";
import { conversationRepository } from "./conversationRepository.js";
import { mergeInServerOrder } from "./conversationCache.js";
import { mergeTaskThreadMetadata, threadIndexEntry } from "./threadActivity.js";
import { dropIndexEntries, putIndexEntries, readThreadIndex, readThreadMeta, removeThreadMeta, threadMetaKey, writeThreadMeta } from "./threadStorage.js";
import { NO_OBJECTIVES, OBJECTIVES_PAGE, applyObjectiveChange, previewObjectiveChange, sameObjectives, withProjectPage } from "./remObjectives.js";
import { CONFLICT_MESSAGE, GONE_MESSAGE, NO_DECISIONS, applyDecisionChange, sameDecisions, scanSummary, settleEditLocally } from "./remDecisions.js";
import { DEFAULT_REMS, sameRems } from "./rems.js";
import { sameFallbacks } from "./providerFallbacks.js";
import { backgroundNoticesAllowed, remReplyNotices, showBackgroundNotice } from "./backgroundNotices.js";

// Shared state for the Rem sidebar and conversation. The backend control service
// (GET/POST /api/rem/...) is authoritative: the renderer submits commands and
// renders what the server reports. It never launches work or decides completion.

const NO_TICKETS = Object.freeze({});
// Archived tasks (rem_task_archive): every poll counts them by Rem id; the tasks themselves
// load a page at a time once the user opens the group. `rem` is the Rem the items were read
// for (null: every Rem), `wanted` how many the user has asked to see, `tickets` the board
// tickets the loaded ones name, and `undo` the tasks Archive all just moved, for Undo.
const NO_ARCHIVED = Object.freeze({ counts: NO_TICKETS, items: [], total: 0, rem: null, wanted: 0, loading: false, error: "", tickets: NO_TICKETS, undo: null });
export const ARCHIVED_PAGE = 50;

// The ticket index from a poll, or the one already held when nothing in it changed, so
// chat rows that show pills re-render only when a ticket they name changes.
function sameTickets(next, current) {
  if (!next || !Object.keys(next).length) return NO_TICKETS;
  return JSON.stringify(next) === JSON.stringify(current) ? current : next;
}

function initialState() {
  // chatTickets and taskTickets: board tickets named in chat and on task cards, by key,
  // as the board has them now. Only these keys show as ticket pills.
  // messages: what the chat shows, oldest first: `older` (pages read with Show earlier
  // messages), then the server's newest window, then unsent messages. `earlier` counts
  // the stored messages before the first one shown; olderTickets are the pages' tickets.
  // replyExtras: roots and replies of the groups shown that aren't among messages
  // (rem_chat_replies), from the window and the pages, so each group is whole.
  // cached: what shows came from this computer's copy of the last chat (restoreRemHomeCache)
  // and the backend hasn't answered yet. cancelling: messages whose reply Cancel is stopping.
  return { status: "loading", cached: false, error: "", contextIssue: "", conversation: null, messages: [], older: [], replyExtras: [], conversationThreads: [], earlier: 0, loadingEarlier: false, tasks: [], archived: NO_ARCHIVED, objectives: NO_OBJECTIVES, decisions: NO_DECISIONS, decisionsLoaded: false, chatTickets: NO_TICKETS, taskTickets: NO_TICKETS, olderTickets: NO_TICKETS, fixture: false, resetting: false, notice: "", sideNotice: "", sheet: null, composerRequest: null, messageRequest: null, groupRequest: null, rems: DEFAULT_REMS, remsFormer: {}, remFilter: null, previousRemFilter: null, cancelling: [], providerFallbacks: [] };
}

// This computer's copy of the chat as the backend last sent it: the newest window, its
// tasks, decisions and Rems. The chat shows it the moment the window opens, before the
// backend has answered, and every answer replaces it. Only what the backend sent goes in:
// no unsent messages, no pages read with Show earlier messages, nothing Rem was doing.
export const REM_HOME_CACHE_KEY = "gofer-flow-rem-home-cache";
const CACHE_VERSION = 1;
// Characters at most, so a long chat can't crowd the threads' copies out of storage.
export const REM_HOME_CACHE_LIMIT = 1_500_000;
const CACHE_SAVE_DELAY_MS = 1500;
// How long a command made before the first read waits for it before giving up.
const FIRST_READ_WAIT_MS = 20000;
// What Rem was doing when the copy was saved isn't true later, so a copy never shows Rem replying.
const LIVE_CONVERSATION_FIELDS = ["draft_reply", "turn_label", "read_due_at", "pending", "processed", "acting_on", "other_replies", "lanes", "waiting_for"];
function restingConversation(conversation) {
  if (!conversation || typeof conversation !== "object") return null;
  const resting = { ...conversation, turn_state: "idle" };
  for (const field of LIVE_CONVERSATION_FIELDS) delete resting[field];
  return resting;
}
function storage() {
  try { return globalThis.window?.localStorage ?? null; } catch { return null; }
}
// The copy to save from the state now, or null when there's nothing worth saving.
function remHomeCacheEntry(current = state) {
  if (!current.conversation?.id) return null;
  const listed = new Set(serverWindow.map(message => message.id));
  // The server's window and the messages waiting for Rem to read them, as the server sent them.
  const messages = current.messages.filter(message => listed.has(message.id) || (message.waiting && message.unread))
    .map(message => { const copy = { ...message }; delete copy.screen; return copy; });
  const entry = {
    version: CACHE_VERSION, saved_at: new Date().toISOString(),
    conversation: restingConversation(current.conversation), messages, earlier: serverEarlier,
    replyExtras: serverWindowExtras, conversationThreads: serverThreads, tasks: current.tasks,
    decisions: current.decisionsLoaded ? current.decisions : null, chatTickets: current.chatTickets,
    taskTickets: current.taskTickets, rems: current.rems, remsFormer: current.remsFormer,
  };
  let text = JSON.stringify(entry);
  if (text.length <= REM_HOME_CACHE_LIMIT) return text;
  // Too long: keep only the tasks the chat's cards name, then fewer messages, newest kept.
  const named = new Set(messages.map(message => message.work?.task_id).filter(Boolean));
  entry.tasks = entry.tasks.filter(task => named.has(task.id));
  while (entry.messages.length > 1) {
    text = JSON.stringify(entry);
    if (text.length <= REM_HOME_CACHE_LIMIT) return text;
    const drop = Math.ceil(entry.messages.length / 2);
    entry.earlier += entry.messages.filter((message, index) => index < drop && !message.waiting).length;
    entry.messages = entry.messages.slice(drop);
  }
  text = JSON.stringify(entry);
  return text.length <= REM_HOME_CACHE_LIMIT ? text : null;
}
// The save waiting to run: the window it was scheduled in and that window's storage, so
// it saves there and is cancelled there even when another window has taken over since.
let cacheTimer = null;
function saveRemHomeCacheSoon() {
  if (cacheTimer || state.fixture) return;
  const host = globalThis.window;
  if (!host?.setTimeout) return;
  const generation = historyGeneration;
  const store = storage();
  const pending = { host, id: null };
  pending.id = host.setTimeout(() => {
    if (cacheTimer === pending) cacheTimer = null;
    if (generation === historyGeneration) saveRemHomeCache(store);
  }, CACHE_SAVE_DELAY_MS);
  cacheTimer = pending;
}
function cancelRemHomeCacheSave() {
  if (cacheTimer) cacheTimer.host.clearTimeout?.(cacheTimer.id);
  cacheTimer = null;
}
export function saveRemHomeCache(store = storage()) {
  if (state.fixture || state.resetting || pendingClear || state.status !== "ready") return false;
  if (!store) return false;
  try {
    const text = remHomeCacheEntry();
    if (text) store.setItem(REM_HOME_CACHE_KEY, text);
    else store.removeItem(REM_HOME_CACHE_KEY);
    return Boolean(text);
  } catch (error) {
    // Storage full: the chat still works, it just opens empty next time.
    console.warn(`Rem couldn't keep a copy of its chat on this computer: ${error?.message || error}`);
    return false;
  }
}
function forgetRemHomeCache() {
  cancelRemHomeCacheSave();
  try { storage()?.removeItem(REM_HOME_CACHE_KEY); } catch { /* nothing to forget */ }
}
// Shows the chat as it was last time, until the backend's first answer replaces it. Only
// a window that hasn't read anything yet uses it. Returns whether it showed anything.
export function restoreRemHomeCache() {
  if (state.status !== "loading" || state.fixture || state.resetting || state.conversation || state.messages.length) return false;
  let cached;
  try { cached = JSON.parse(storage()?.getItem(REM_HOME_CACHE_KEY) || "null"); } catch { cached = null; }
  if (cached?.version !== CACHE_VERSION || !cached.conversation?.id || !Array.isArray(cached.messages)) return false;
  const list = value => (Array.isArray(value) ? value : []);
  const index = value => (value && typeof value === "object" && Object.keys(value).length ? value : NO_TICKETS);
  serverWindow = list(cached.messages).filter(message => !message.waiting);
  serverWindowExtras = list(cached.replyExtras);
  serverThreads = list(cached.conversationThreads);
  serverEarlier = Number(cached.earlier) || 0;
  const decisions = cached.decisions && Array.isArray(cached.decisions.items) ? cached.decisions : null;
  set({
    cached: true, conversation: restingConversation(cached.conversation), messages: list(cached.messages),
    earlier: serverEarlier, replyExtras: serverWindowExtras, conversationThreads: serverThreads, tasks: list(cached.tasks),
    ...(decisions ? { decisions, decisionsLoaded: true } : {}), chatTickets: index(cached.chatTickets), taskTickets: index(cached.taskTickets),
    rems: Array.isArray(cached.rems) && cached.rems.length ? cached.rems : DEFAULT_REMS,
    remsFormer: cached.remsFormer && typeof cached.remsFormer === "object" ? cached.remsFormer : {},
  });
  return true;
}
// Resolves once the first read has answered, or after FIRST_READ_WAIT_MS.
function firstRead() {
  if (state.status !== "loading" || state.fixture) return Promise.resolve();
  return new Promise(resolve => {
    let timer = null;
    const done = () => { if (timer) globalThis.window?.clearTimeout?.(timer); listeners.delete(listener); resolve(); };
    const listener = () => { if (state.status !== "loading" || state.resetting) done(); };
    listeners.add(listener);
    timer = globalThis.window?.setTimeout?.(done, FIRST_READ_WAIT_MS) ?? null;
  });
}

// Files attached in Rem's chat upload to this chat attachment thread.
const REM_ATTACHMENT_THREAD = "rem-home";
const REPLY_WAIT_MS = 10 * 60 * 1000;
const REPLY_POLL_MS = 1500;
// How long live voice waits for Rem's reply to show it on RT Computer Use's bar.
const VOICE_REPLY_MS = 90 * 1000;
let sendQueue = Promise.resolve();
let state = initialState();
let stopPolling = null;
let connections = 0;
let sequence = 0;
let contextFactory = null;
let stopContextPolling = null;
let configuredContext = "";
let historyGeneration = 0;
let contextPending = Promise.resolve();
const mirroredThreads = new Map();
const threadSyncPending = new Map();
const finishedThreadVersions = new Map();
const threadSyncFailures = new Map();
// How many task threads one poll reads at once. The first poll after the window opens
// reads every task's thread. With about 1,350 of them sent together, Chromium refused
// every other request from the window until they finished (ERR_INSUFFICIENT_RESOURCES),
// including the app's own code that loads on demand, so Rem's view crashed. The browser
// opens six connections to one server, so more at once would only wait in its queue.
export const THREAD_SYNC_LIMIT = 6;

// Promise.allSettled for `items`, running at most `limit` of them at a time. The
// outcomes are in the order of `items`.
export async function settleInTurns(items, limit, work) {
  const outcomes = new Array(items.length);
  let next = 0;
  const worker = async () => {
    while (next < items.length) {
      const index = next++;
      try {
        outcomes[index] = { status: "fulfilled", value: await work(items[index], index) };
      } catch (reason) {
        outcomes[index] = { status: "rejected", reason };
      }
    }
  };
  await Promise.all(Array.from({ length: Math.min(Math.max(1, limit), items.length) }, worker));
  return outcomes;
}
// Content versions of what this window last applied. The backend answers
// "unchanged" for a matching version, so a poll while nothing happens downloads,
// parses and re-renders nothing. Older backends send no version.
let versions = { conversation: "", tasks: "", decisions: "" };
// The newest messages the server last sent (GET /api/rem/conversation sends only these).
// When the window moves on while earlier pages are loaded, the messages it let go of
// join `older`, so no gap opens between the pages and the window.
let serverWindow = [];
// How many stored messages come before that window, as the server last said.
let serverEarlier = 0;
// Roots and replies the pages read so far brought with them (the window's come with each poll).
let pageExtras = [];
// Board tickets the conversation threads read by ID name, kept across polls like the pages' are.
let threadTickets = NO_TICKETS;
let serverWindowExtras = [];
// The reply extras the chat holds: the pages', then the window's, once each. The list kept
// when nothing in it changed, so the chat doesn't redraw its groups for nothing.
function mergedExtras(windowExtras, current) {
  const byId = new Map();
  for (const message of [...pageExtras, ...(windowExtras ?? [])]) byId.set(message.id, message);
  const next = [...byId.values()];
  return JSON.stringify(next) === JSON.stringify(current) ? current : next;
}
const threadVersions = new Map();
// Each task thread's meta entry keeps the versions above as `remVersions`: { thread, run },
// the snapshot version its local copy holds and the finished run it was read for. The
// first poll after the store starts loads them, so a restart doesn't read every finished
// thread again. `savedVersionsLoaded` names the threads already looked up; a thread with
// no meta entry has no local copy and is read in full.
const savedVersionsLoaded = new Set();
const savedMeta = id => readThreadMeta(window.localStorage, id);
function loadSavedVersions(id) {
  if (savedVersionsLoaded.has(id)) return;
  savedVersionsLoaded.add(id);
  const saved = savedMeta(id)?.remVersions;
  if (typeof saved?.thread !== "string" || !saved.thread) return;
  if (!threadVersions.has(id)) threadVersions.set(id, saved.thread);
  if (typeof saved.run === "string" && saved.run && !finishedThreadVersions.has(id)) finishedThreadVersions.set(id, saved.run);
}
const savedVersions = (thread, run) => (thread ? { thread, ...(run ? { run } : {}) } : undefined);
function withSavedVersions(metadata, versions) {
  const rest = { ...metadata };
  delete rest.remVersions;
  return versions ? { ...rest, remVersions: versions } : rest;
}
// Task threads last seen running, so a finish between polls still counts as completion.
const runningThreads = new Set();
const clearedThreads = new Set();
let pendingClear = null;
export const remThreadWasCleared = id => clearedThreads.has(id);
const listeners = new Set();
const requestId = prefix => `${prefix}-${Date.now().toString(36)}-${(++sequence).toString(36)}`;

function emit() { for (const listener of listeners) listener(); }
function set(next) { state = typeof next === "function" ? next(state) : { ...state, ...next }; emit(); }
export function subscribe(listener) { listeners.add(listener); return () => listeners.delete(listener); }
export const getState = () => state;
export function useRemHome() { return useSyncExternalStore(subscribe, getState, getState); }

class RemServiceError extends Error {
  constructor(message, status) { super(message); this.status = status; }
}

// `known` is the version this window already has. It goes in a header, not the
// URL, so a poll's address never changes and the browser can reuse its
// cross-origin permission check instead of asking the backend again each time.
export async function request(path, { method = "GET", body, known = "" } = {}) {
  try {
    return await apiJson(`/rem${path}`, {
      method, body, headers: known ? { "X-Gofer-Known": known } : undefined,
      detailFirst: true, failure: status => `Rem request failed (${status}).`,
    });
  } catch (failure) {
    // No status means nothing answered.
    if (typeof failure?.status !== "number") throw new RemServiceError("Raticode's backend isn't reachable.", 0);
    const error = new RemServiceError(failure.message, failure.status);
    // Switch over names the files it couldn't show in full when it refuses, as triggers do.
    if (failure.unseen) error.unseen = failure.unseen;
    // Decisions name why they refused (conflict, not_found, invalid), apart from a missing route.
    if (failure.code) error.code = failure.code;
    throw error;
  }
}
// The service is absent (older backend) or unreachable; nothing can run.
const unavailable = error => error?.status === 0 || error?.status === 404 || error?.status === 501;

// Folders Rem opened or created for a request. The window lists them as its own
// projects, which renews their access and stops the backend reporting them.
let openedProjectsListener = null;
export function onRemOpenedProjects(listener) {
  openedProjectsListener = listener;
  return () => { if (openedProjectsListener === listener) openedProjectsListener = null; };
}
const trimRoot = root => (typeof root === "string" ? root.trim().replace(/(?<=.)[\\/]+$/, "") : "");
// [current] recent project roots with Rem's opened projects in front; the same array when
// every one is already listed, so a repeated report changes nothing.
export function adoptRemProjects(current = [], opened = []) {
  const listed = new Set(current.map(trimRoot));
  const missing = [...new Set((Array.isArray(opened) ? opened : []).map(project => trimRoot(project?.root)))]
    .filter(root => root.startsWith("/") || /^[A-Za-z]:[\\/]/.test(root))
    .filter(root => !listed.has(root));
  return missing.length ? [...missing, ...current] : current;
}

export function setRemHomeContext(factory) {
  stopContextPolling?.();
  stopContextPolling = null;
  contextFactory = factory;
  contextPending = Promise.resolve();
  configuredContext = "";
  if (factory) stopContextPolling = startPolling(syncContext, { interval: 60000, immediate: true, documentTarget: null });
}

// Context uploads still out. Reads and commands never wait for one, except a message to Rem
// before any context has been sent (whenContextSent).
let contextRunning = 0;
// Starts sending the context when none has been sent and none is on its way.
function startContextIfMissing() {
  if (!configuredContext && !contextRunning) void syncContext();
}
// Before a message to Rem: the upload on its way, or the first one, so Rem reads the message
// with the user's projects and settings. Once sent, nothing is rebuilt or waited for; the
// context goes again when its inputs change (setRemHomeContext) and once a minute.
async function whenContextSent() {
  await contextPending.catch(() => {});
  if (!configuredContext) await syncContext();
}

async function syncContext() {
  if (!contextFactory || state.fixture || state.resetting || pendingClear) return;
  const factory = contextFactory;
  const generation = historyGeneration;
  contextRunning += 1;
  const job = contextPending.catch(() => {}).then(async () => {
    if (factory !== contextFactory || generation !== historyGeneration || state.resetting) return;
    const context = await factory();
    if (factory !== contextFactory || generation !== historyGeneration || state.resetting) return;
    const fingerprint = JSON.stringify(context);
    if (fingerprint === configuredContext) return;
    const result = await request("/context", { method: "POST", body: context });
    if (factory !== contextFactory || generation !== historyGeneration) return;
    configuredContext = fingerprint;
    setContextIssue((result.warnings || []).join(" "));
  }).catch(error => {
    // Rem keeps working with the context it last received. The reason is shown
    // instead of blocking the conversation and every task command.
    if (factory === contextFactory && generation === historyGeneration && !unavailable(error)) setContextIssue(`Rem couldn't load your projects and settings. ${error.message}`);
  }).finally(() => { contextRunning -= 1; });
  contextPending = job;
  return job;
}
function setContextIssue(contextIssue) { if (state.contextIssue !== contextIssue) set({ contextIssue }); }

// `poll` marks the routine refresh: an unchanged thread then costs nothing and
// isn't announced again. Opening a thread always delivers its snapshot. `run` is the
// finished-run version the poll read the thread for (null while it runs), saved with the
// thread's copy. `index` collects the poll's thread index entries so the index is
// written once per poll instead of once per thread.
export function syncRemThread(threadId, { poll = false, run, index } = {}) {
  // Serialize reads and writes so a slow active snapshot cannot overwrite completion.
  const previous = threadSyncPending.get(threadId) || Promise.resolve();
  const result = previous.catch(() => {}).then(() => syncThreadSnapshot(threadId, { poll, run, index }));
  threadSyncPending.set(threadId, result);
  void result.finally(() => {
    if (threadSyncPending.get(threadId) === result) threadSyncPending.delete(threadId);
  }).catch(() => {});
  return result;
}

// Puts `entries` (id -> index entry) in the thread index with one read and one write.
// Threads whose meta entry is gone meanwhile stay out.
function writeThreadIndex(entries) {
  const storage = window.localStorage;
  putIndexEntries(storage, [...entries].filter(([id]) => storage.getItem(threadMetaKey(id)) !== null).map(([, entry]) => entry));
}
// Index entries polls have collected but not written yet; a history reset looks here too.
const pendingIndexEntries = new Set();

// Saves the thread's current versions in its meta entry when they changed. A thread
// without a meta entry has no local copy, so nothing is saved for it.
function saveThreadVersions(threadId, run) {
  const meta = savedMeta(threadId);
  if (!meta) return;
  const next = savedVersions(threadVersions.get(threadId), run === undefined ? meta.remVersions?.run : run);
  if (JSON.stringify(meta.remVersions) === JSON.stringify(next)) return;
  writeThreadMeta(window.localStorage, threadId, withSavedVersions(meta, next));
}

async function syncThreadSnapshot(threadId, { poll, run, index }) {
  const generation = historyGeneration;
  if (state.resetting || clearedThreads.has(threadId)) return null;
  const { version = "", ...remote } = await request(`/threads/${encodeURIComponent(threadId)}`, { known: poll ? threadVersions.get(threadId) : "" });
  if (generation !== historyGeneration || state.resetting) return null;
  if (remote.unchanged) { if (poll) saveThreadVersions(threadId, run); return null; }
  if (!remote.metadata) return null;
  const fingerprint = JSON.stringify(remote);
  const storage = window.localStorage;
  const saved = () => savedMeta(threadId);
  if (mirroredThreads.get(threadId) === fingerprint) {
    if (version) threadVersions.set(threadId, version);
    // Everything here already has this snapshot; only a newly opened pane needs it.
    if (poll) { saveThreadVersions(threadId, run); return null; }
    // A newly mounted thread pane still needs the transcript and terminal state.
    const local = saved();
    const detail = { ...remote, metadata: withSavedVersions(mergeTaskThreadMetadata(local, remote.metadata), local?.remVersions) };
    window.dispatchEvent(new CustomEvent("gofer:device-thread-sync", { detail }));
    return detail;
  }
  const repository = conversationRepository();
  const current = await repository.all(threadId);
  if (generation !== historyGeneration || state.resetting) return null;
  // Messages this desktop hasn't seen are new activity; a final reply among
  // them while nothing runs is a completion the user hasn't seen yet.
  const known = new Set(current.map(message => String(message.id)));
  const added = (remote.messages || []).filter(message => !known.has(String(message.id)));
  const completed = remote.running === false && (runningThreads.has(threadId)
    || added.some(message => ["final", "error", "stopped"].includes(message.kind)));
  // Reuse unchanged local copies so only new or edited messages are written.
  const localMessages = new Map(current.map(message => [String(message.id), message]));
  const server = (remote.messages || []).map(message => {
    const saved = localMessages.get(String(message.id));
    return saved && JSON.stringify(saved) === JSON.stringify(message) ? saved : message;
  });
  const messages = mergeInServerOrder(current, server);
  // Messages saved out of order, like an early one that arrived late, are
  // stored again in the server's order.
  const resequence = current.some((message, index) => String(messages[index].id) !== String(message.id));
  await repository.save(threadId, messages, current, current, { resequence });
  if (generation !== historyGeneration || state.resetting) return null;
  // Read the desktop's copy after the awaits so a thread opened meanwhile stays read.
  const local = saved();
  // The versions go in the same write as the metadata, after the messages are saved.
  const versions = savedVersions(version, run === undefined ? local?.remVersions?.run : run);
  const metadata = withSavedVersions(mergeTaskThreadMetadata(local, remote.metadata, { activity: added.length > 0, completed }), versions);
  writeThreadMeta(storage, threadId, metadata);
  const entry = threadIndexEntry(metadata);
  if (index) { index.delete(threadId); index.set(threadId, entry); }
  else writeThreadIndex([[threadId, entry]]);
  mirroredThreads.set(threadId, fingerprint);
  if (version) threadVersions.set(threadId, version);
  else threadVersions.delete(threadId);
  if (remote.running) runningThreads.add(threadId);
  else runningThreads.delete(threadId);
  const detail = { ...remote, metadata, completed };
  window.dispatchEvent(new CustomEvent("gofer:device-thread-sync", { detail }));
  return detail;
}

export async function refreshRemHome() {
  if (state.fixture || state.resetting || pendingClear) return;
  const generation = historyGeneration;
  try {
    // Context is sent when it changes and once a minute, beside the reads, never in front of
    // them: building it asks the desktop about every recent project. The backend reads without
    // it, and a backend that lost it says so (context_ready below).
    startContextIfMissing();
    // Decisions are read on their own: an older backend without them (or a failed read)
    // leaves the chat and tasks working.
    const [conversation, tasks, decisions] = await Promise.all([
      request("/conversation", { known: versions.conversation }),
      request("/tasks", { known: versions.tasks }),
      request("/decisions", { known: versions.decisions }).catch(() => null),
    ]);
    if (state.fixture || state.resetting || generation !== historyGeneration) return;
    versions = { conversation: conversation.version || "", tasks: tasks.version || "", decisions: decisions?.version || "" };
    // A restarted backend lost the context; queued tasks wait until it's sent again.
    if (conversation.context_ready === false && configuredContext) { configuredContext = ""; void syncContext(); }
    if (conversation.opened_projects?.length) openedProjectsListener?.(conversation.opened_projects);
    const previousTasks = state.status === "ready" ? state.tasks : null;
    const previousMessages = state.status === "ready" ? state.messages : null;
    // Once read, the list stays loaded through a failed poll, so chat cards don't flicker.
    const decisionsLoaded = state.decisionsLoaded || Boolean(decisions && (decisions.unchanged || Array.isArray(decisions.items)));
    const nextDecisions = decisions && !decisions.unchanged ? sameDecisions(decisions, state.decisions) : state.decisions;
    if (nextDecisions !== state.decisions || decisionsLoaded !== state.decisionsLoaded) { set({ decisions: nextDecisions, decisionsLoaded }); saveRemHomeCacheSoon(); }
    if (conversation.unchanged && tasks.unchanged) {
      // Nothing re-renders unless an earlier failed poll needs clearing.
      if (state.status !== "ready" || state.error || state.cached) set({ status: "ready", cached: false, error: "" });
    } else {
      // Read now pressed meanwhile: a poll that still has Rem waiting shows it reading.
      set(current => withReadingNow({
        ...current,
        status: "ready",
        cached: false,
        error: "",
        ...(conversation.unchanged ? {} : {
          conversation: conversation.conversation ?? current.conversation,
          // Every Rem, the default first; an older backend sends none and only Rem shows.
          rems: sameRems(conversation.rems, current.rems),
          remsFormer: conversation.rems_former && typeof conversation.rems_former === "object" ? conversation.rems_former : current.remsFormer,
          // Each Rem's fallback provider standing in now, or why its self-work stopped.
          providerFallbacks: sameFallbacks(conversation.provider_fallbacks, current.providerFallbacks),
          ...windowedMessages(conversation, current),
          // The Conversations pane's list, newest activity first, with changes not yet sent.
          conversationThreads: withThreadChanges(serverThreads = conversation.conversation_threads ?? serverThreads),
          chatTickets: sameTickets(conversation.tickets, current.chatTickets),
        }),
        ...(tasks.unchanged ? {} : { tasks: withTaskEdits(withArchiving(withDismissals(mergeTasks(tasks.tasks ?? [], current.tasks), { settle: true }), { settle: true })), taskTickets: sameTickets(tasks.tickets, current.taskTickets), objectives: shownObjectives(tasks.objectives), archived: polledArchive(tasks, current.archived) }),
      }));
      // Archived tasks the user has open follow a changed count.
      if (!tasks.unchanged && state.archived.wanted && !state.archived.loading && archivedTotal(state.archived.counts, state.archived.rem) !== state.archived.total) void loadArchivedTasks(state.archived.rem);
      // The poll sends the first page; a changed list reloads as many as the user had loaded.
      if (!tasks.unchanged && loadedObjectives > OBJECTIVES_PAGE && state.objectives.items.length < Math.min(loadedObjectives, state.objectives.total ?? Infinity)) void loadRemObjectives(loadedObjectives);
      if (!tasks.unchanged) reloadProjectObjectives();
      if (!tasks.unchanged) notifyFinishedRuns(previousTasks, tasks.tasks ?? [], state.messages);
      if (!conversation.unchanged) notifyRemReply(previousMessages, conversation.messages ?? []);
      saveRemHomeCacheSoon();
    }
    settleCancelling();
    // Include finished runs so the final reply and unread state reach the
    // thread list even when a run completes between polls. Runs come newest
    // first, and a thread reused by a later run keeps that run's version, so an
    // older finished run can't mark a running thread as already synced.
    const threads = new Map();
    for (const task of state.tasks) {
      for (const run of [task.active_run, task.last_run, ...(task.recent_runs || [])].filter(Boolean)) {
        const version = run.finished_at ? JSON.stringify([run.state, run.epoch, run.finished_at]) : null;
        for (const id of [run.thread_id, run.verification_thread_id].filter(Boolean)) if (!threads.has(id)) threads.set(id, version);
      }
    }
    // Versions saved with each thread's copy load the first time a poll sees the thread,
    // so after a restart a finished thread whose run hasn't changed isn't read again.
    for (const id of threads.keys()) loadSavedVersions(id);
    const indexEntries = new Map();
    pendingIndexEntries.add(indexEntries);
    let outcomes;
    try {
      outcomes = await settleInTurns([...threads], THREAD_SYNC_LIMIT, async ([id, version]) => {
        if (version && finishedThreadVersions.get(id) === version) return;
        await syncRemThread(id, { poll: true, run: version, index: indexEntries });
        if (version) finishedThreadVersions.set(id, version);
        else finishedThreadVersions.delete(id);
      });
    } finally {
      pendingIndexEntries.delete(indexEntries);
    }
    if (generation === historyGeneration && !state.resetting) {
      for (const id of clearedThreads) indexEntries.delete(id);
      try { writeThreadIndex(indexEntries); }
      catch (error) { console.warn(`Rem couldn't update its thread list: ${error?.message || error}`); }
    }
    // A thread copy that can't be saved (storage full, IndexedDB error) fails on every
    // poll; report each distinct problem once instead of dropping it.
    [...threads.keys()].forEach((id, index) => {
      const outcome = outcomes[index];
      if (outcome.status !== "rejected") { threadSyncFailures.delete(id); return; }
      const error = outcome.reason;
      // A busy database (503) is asked again on the next poll, like a missing backend.
      if (error?.name === "AbortError" || unavailable(error) || error?.status === 503) return;
      const message = error?.message || String(error);
      if (threadSyncFailures.get(id) === message) return;
      threadSyncFailures.set(id, message);
      console.warn(`Rem couldn't update its copy of thread ${id}: ${message}`);
    });
  } catch (error) {
    if (state.fixture || state.resetting || generation !== historyGeneration) return;
    // A busy database (503) clears in seconds: keep what's shown and ask on the next poll.
    if (error?.status === 503) return;
    set(unavailable(error) ? { status: "offline", error: "" } : { status: state.status === "loading" ? "error" : state.status, error: error.message });
  }
}
// Finished work reaches the user even while Raticode is in the background
// (backgroundNotices.js). The presentation helpers load on demand so they stay
// out of the app's first chunk.
function notifyFinishedRuns(previous, tasks, messages) {
  if (!previous || !backgroundNoticesAllowed()) return;
  void import("./remHome.js").then(({ finishedRunNotifications }) => {
    for (const notice of finishedRunNotifications(previous, tasks, messages)) {
      showBackgroundNotice({ ...notice, open: () => {
        window.dispatchEvent(new CustomEvent("gofer:rem-show-task", { detail: { taskId: notice.taskId } }));
        openTaskSheet(notice.taskId);
      } });
    }
  }, () => {});
}
// Rem's replies in its own chat: one notice for the newest, and one per self-work round
// whose cards arrived, each opening Rem's chat at its message.
function notifyRemReply(previous, messages) {
  for (const notice of remReplyNotices(previous, messages)) showBackgroundNotice({ ...notice, open: () => showRemMessage(notice.messageId) });
}
// Tasks the server didn't change keep their objects, so only the chat rows
// showing a changed task re-render while Rem works.
export function mergeTasks(server, current = []) {
  const previous = new Map(current.map(task => [task.id, task]));
  return server.map(task => {
    const old = previous.get(task.id);
    return old && JSON.stringify(old) === JSON.stringify(task) ? old : task;
  });
}
// The chat after a poll: earlier pages that are still next to the server's window, the
// window, then messages waiting on the server and unsent ones.
function windowedMessages(conversation, current) {
  const window = conversation.messages ?? [];
  const inWindow = new Set(window.map(message => message.id));
  // History cleared elsewhere (another window or a phone) starts a new conversation.
  const cleared = Boolean(current.conversation?.id && conversation.conversation?.id && conversation.conversation.id !== current.conversation.id);
  let older = cleared ? [] : current.older;
  let earlier = Number(conversation.earlier) || 0;
  if (older.length) {
    // Messages the window moved past stay, oldest first, after the loaded pages.
    const start = window.length ? serverWindow.findIndex(message => message.id === window[0].id) : serverWindow.length;
    if (start < 0) {
      // So much arrived at once that the window skipped past what was loaded; start over.
      older = [];
    } else {
      const kept = new Set(older.map(message => message.id));
      older = [...older, ...serverWindow.slice(0, start).filter(message => !inWindow.has(message.id) && !kept.has(message.id))]
        .filter(message => !inWindow.has(message.id));
      earlier = current.earlier;
    }
  }
  serverWindow = window;
  serverEarlier = Number(conversation.earlier) || 0;
  serverWindowExtras = conversation.reply_extras ?? [];
  // Keep optimistic messages until the server reports their request. Messages Rem hasn't
  // read yet, from here or a phone, wait on the server: `unread` tells them apart from a
  // message this window hasn't delivered, and they show as sent but not read.
  const server = [...older, ...window, ...(conversation.waiting ?? []).map(message => ({ ...message, pending: true, waiting: true, unread: true }))];
  if (cleared) { pageExtras = []; threadTickets = NO_TICKETS; }
  return { older, earlier, messages: withoutTakenBack(mergeMessages(server, current.messages)), replyExtras: mergedExtras(conversation.reply_extras, current.replyExtras), ...(older.length ? {} : { olderTickets: threadTickets }) };
}

// A jump can arrive while a page is on its way. The latest target determines
// whether we need another page, and the jump waits for the same load to finish.
let earlierLoad = null;

// Reads the page of Rem's chat before the oldest message shown (GET /api/rem/history,
// the desktop's side of the phone's rem.history). With `through`, pages back until that
// message is shown, such as a search result. Returns whether anything was added.
export async function loadEarlierRemMessages({ through = null, notifyOnError = true } = {}) {
  if (state.fixture || state.resetting || !state.earlier) return false;
  if (state.loadingEarlier) {
    if (!through) return false;
    earlierLoad.through = through;
    earlierLoad.notifyOnError = notifyOnError;
    return earlierLoad.done;
  }
  const load = { through, notifyOnError };
  earlierLoad = load;
  load.done = readEarlierPages(load);
  return load.done;
}

async function readEarlierPages(load) {
  const generation = historyGeneration;
  set({ loadingEarlier: true });
  let added = 0;
  try {
    while (state.earlier > 0) {
      const { through } = load;
      if (through && state.messages.some(message => message.id === through)) break;
      const first = state.messages.find(message => !message.pending && !message.failed);
      if (!first) break;
      const params = new URLSearchParams({ before: first.id });
      if (through) params.set("through", through);
      const page = await request(`/history?${params}`);
      if (generation !== historyGeneration || state.resetting) return false;
      const fresh = (page.messages ?? []).filter(message => !state.messages.some(shown => shown.id === message.id));
      added += fresh.length;
      pageExtras = [...(page.reply_extras ?? []), ...pageExtras];
      set(current => ({
        ...current,
        older: [...fresh, ...current.older],
        messages: [...fresh, ...current.messages],
        replyExtras: mergedExtras(serverWindowExtras, current.replyExtras),
        earlier: Number(page.earlier) || 0,
        olderTickets: page.tickets && Object.keys(page.tickets).length ? { ...current.olderTickets, ...page.tickets } : current.olderTickets,
      }));
      // A page that adds nothing would ask for the same page again.
      if (!load.through || !fresh.length) break;
    }
  } catch (error) {
    if (generation === historyGeneration && load.notifyOnError) notify(error.status === 404 ? "That part of Rem's chat is no longer stored." : `Couldn't load earlier messages. ${error.message}`);
  } finally {
    if (earlierLoad === load) earlierLoad = null;
    if (generation === historyGeneration) set({ loadingEarlier: false });
  }
  return added > 0;
}

// Settings can receive a newly posted report before the chat's next poll. Check the
// newest window first, then page back. The summary shows its own unavailable notice.
export async function loadSelfWorkReportMessage(id) {
  const loaded = () => state.messages.some(message => message.id === id);
  if (!loaded()) await refreshRemHome();
  if (!loaded()) await loadEarlierRemMessages({ through: id, notifyOnError: false });
  return loaded();
}

// Reads one conversation thread by its first message (GET /api/rem/conversation-threads/{id})
// for the Conversations pane, so an older thread opens without paging back through the
// whole chat. Its messages join the groups kept from outside the chat's window, as an
// earlier page's do. Returns whether the thread was read; throws when it couldn't be.
export async function loadConversationThread(rootId) {
  if (!rootId || state.fixture || state.resetting) return false;
  const generation = historyGeneration;
  const page = await request(`/conversation-threads/${encodeURIComponent(rootId)}`);
  if (generation !== historyGeneration || state.resetting) return false;
  const read = page.messages ?? [];
  const ids = new Set(read.map(message => message.id));
  // The fresh copy goes last, so it wins over an older one of the same message.
  pageExtras = [...pageExtras.filter(message => !ids.has(message.id)), ...read];
  if (page.tickets && Object.keys(page.tickets).length) threadTickets = { ...threadTickets, ...page.tickets };
  set(current => ({
    ...current,
    replyExtras: mergedExtras(serverWindowExtras, current.replyExtras),
    olderTickets: { ...current.olderTickets, ...threadTickets },
  }));
  return read.length > 0;
}

function mergeMessages(server, current) {
  const known = new Set(server.map(message => message.request_id).filter(Boolean));
  // Messages the server didn't change keep their objects, so their rows stay cached.
  const previous = new Map(current.filter(message => !message.pending && !message.failed).map(message => [message.id, message]));
  const merged = server.map(message => {
    const old = previous.get(message.id);
    return old && JSON.stringify(old) === JSON.stringify(message) ? old : message;
  });
  // Unsent messages stay, so "Try again" is still there after the next poll. An unread one the
  // server listed before is gone once it isn't listed: taken back, or replaced by its edit.
  return [...merged, ...current.filter(message => ((message.pending && !message.unread) || message.failed) && !known.has(message.request_id))];
}

// Starts polling while a Rem surface is mounted. Event replay can replace this
// without changing callers.
export function connectRemHome() {
  connections += 1;
  // After Exit on a preview, the chat as it was last time shows again while the reads go.
  restoreRemHomeCache();
  if (!stopPolling && !state.fixture) stopPolling = startPolling(refreshRemHome, { interval: 2500, immediate: true });
  return () => {
    connections -= 1;
    if (connections > 0) return;
    stopPolling?.();
    stopPolling = null;
  };
}

export function dismissNotice() { set({ notice: "" }); }

// View state shared by the sidebar and the conversation pane.
// A task opens in the Rem sidebar; the app brings that sidebar forward when the
// request came from elsewhere, such as a task card in the chat.
export function openTaskSheet(taskId) { set({ sheet: { mode: "task", taskId } }); announceTaskSheet(); }
export function openNewTask() { set({ sheet: { mode: "new" } }); announceTaskSheet(); }
function announceTaskSheet() { globalThis.window?.dispatchEvent?.(new CustomEvent("gofer:rem-task-sheet")); }
// "Stop using fallback model": the Rem's work goes back to its own provider. The banner goes
// at once; a refused stop shows its reason and the next poll brings the banner back.
export async function stopUsingFallback(remId) {
  set(current => ({ ...current, providerFallbacks: current.providerFallbacks.filter(item => !(item.rem_id === remId && item.kind === "fallback")) }));
  try {
    await request(`/rems/${encodeURIComponent(remId)}`, { method: "PATCH", body: { stop_fallback: true } });
    return true;
  } catch (failure) {
    set({ notice: failure.message || "Couldn't stop using the fallback model." });
    return false;
  } finally { void refreshRemHome(); }
}

// The chat and side pane share the filter. A search jump can offer a way back.
// Any explicit choice, including one in the side pane, replaces that offer.
export function setRemFilter(remId, previousRemFilter = null) {
  set({ remFilter: remId || null, previousRemFilter });
}

// An added Rem's objectives, read and changed with its id. The default Rem's go through the
// side pane's own list above (changeRemObjectives), which shows changes at once.
export async function loadObjectivesOf(remId) {
  return request(`/objectives?rem_id=${encodeURIComponent(remId)}&limit=200`);
}
export async function changeObjectivesOf(remId, change, revision) {
  return request("/objectives", { method: "POST", body: { ...change, rem_id: remId, limit: 200, expected_revision: revision } });
}

// Scrolls Rem's chat to a message where it shows, without bringing the chat forward in
// place of what the main area shows (a task clicked in the side pane).
export function scrollRemChatTo(id, { reveal = false } = {}) { set({ messageRequest: { id, seq: ++sequence, reveal } }); }
export function showRemMessage(id, options) {
  scrollRemChatTo(id, options);
  globalThis.window?.dispatchEvent?.(new CustomEvent("gofer:rem-show-message", { detail: { id } }));
}
// Words to find in Rem's whole saved chat, newest first. The desktop searches its own
// history; no model reads the words. `before` asks for the page after an earlier one.
export async function searchRemHistory(query, { before = null, limit = 50 } = {}) {
  const params = new URLSearchParams({ q: query, limit: String(limit) });
  if (before != null) params.set("before", String(before));
  return request(`/search?${params}`);
}
// Only names, over all saved conversation threads. Each cursor belongs to these filters.
export async function searchConversationNames(query, { mine, remId, before }) {
  const params = new URLSearchParams({ scope: "conversations", q: query });
  if (mine) params.set("mine", "1");
  if (remId) params.set("rem_id", remId);
  if (before != null) params.set("before", String(before));
  const page = await request(`/search?${params}`);
  if (!Array.isArray(page.conversation_threads)) throw new Error("Conversation search unavailable");
  return page;
}

export function closeTaskSheet() { set({ sheet: null }); }
// The tray's Open what needs you: the side pane's task list, scrolled to one group.
// The group settles the request once it has shown itself, or the side pane does when
// there is no such group.
export function showRemGroup(id) { set({ sheet: null, groupRequest: { id, seq: ++sequence } }); }
export function settleRemGroup(seq) { if (state.groupRequest?.seq === seq) set({ groupRequest: null }); }
export function suggestMessage(text) { set({ composerRequest: { text, id: ++sequence } }); }
// Pin or mark read one conversation thread (the Conversations pane). The list shows
// the change at once; a refusal puts it back and says why in the side pane.
const threadChanges = new Map();
let serverThreads = [];
function withThreadChanges(threads) {
  if (!threadChanges.size) return threads;
  return threads.map(thread => {
    const change = threadChanges.get(thread.id);
    if (!change) return thread;
    const next = { ...thread };
    if ("pinned" in change) next.pinned = change.pinned;
    // A poll can bring a new reply before the previous read finishes.
    if ("read" in change && !(change.read && thread.seq > change.read_seq)) next.unread = !change.read;
    return next;
  });
}
// Apply the whole selection together. A later change to a row owns its pending state.
async function saveThreadChanges(changes, send) {
  if (state.fixture) serverThreads = state.conversationThreads;
  const generation = historyGeneration;
  const pending = changes.map(([id, change]) => {
    const next = { ...threadChanges.get(id), ...change };
    threadChanges.set(id, next);
    return [id, next];
  });
  set({ conversationThreads: withThreadChanges(serverThreads) });
  try {
    if (state.fixture) serverThreads = state.conversationThreads;
    else await send();
    return generation === historyGeneration;
  } catch (failure) {
    if (generation === historyGeneration) tellSidePane(`Couldn't change that conversation thread: ${failure.message}`);
  } finally {
    for (const [id, change] of pending) {
      if (threadChanges.get(id) === change) threadChanges.delete(id);
    }
    if (generation === historyGeneration) set({ conversationThreads: withThreadChanges(serverThreads) });
  }
}
function postThreadChange(id, body) {
  return request(`/conversation-threads/${encodeURIComponent(id)}`, { method: "POST", body });
}
// The editor owns the draft until its own request succeeds. Polls keep showing the
// saved name, including a change from another device while the editor is open.
export async function renameConversationThread(id, title, expectedTitle) {
  if (state.fixture) {
    set({ conversationThreads: state.conversationThreads.map(thread => thread.id === id
      ? { ...thread, title: title || thread.title, renamed: Boolean(title) } : thread) });
    return;
  }
  try {
    await postThreadChange(id, { title, expected_title: expectedTitle });
  } finally {
    await refreshRemHome();
  }
}
export function changeConversationThread({ id, seq }, change) {
  // Use the thread the user saw, even if a newer snapshot has arrived since.
  if (change.read && seq != null) change = { ...change, read_seq: seq };
  return saveThreadChanges([[id, change]], async () => {
    await postThreadChange(id, change);
    await refreshRemHome();
  });
}
export async function markConversationThreadsRead(threads) {
  if (!threads.length) return;
  const generation = historyGeneration;
  const changes = threads.map(({ id, seq }) => [id, { read: true, read_seq: seq }]);
  await saveThreadChanges(changes, async () => {
    const reads = changes.map(([root_id, { read_seq }]) => ({ root_id, read_seq }));
    if (reads.every(item => item.read_seq != null)) {
      try {
        const before = serverThreads;
        const result = await request("/conversation-threads", { method: "POST", body: { reads } });
        if (generation !== historyGeneration) return;
        if (serverThreads === before) {
          serverThreads = result.conversation_threads;
        } else {
          // A poll replaced the list during the request. Keep its rows and order.
          // Read marks can change without a new message, even on an unrelated pin.
          const selected = new Map(reads.map(item => [item.root_id, item.read_seq]));
          const returned = new Map(result.conversation_threads.map(thread => [thread.id, thread]));
          serverThreads = serverThreads.map(thread => {
            const readSeq = selected.get(thread.id);
            if (thread.pinned || readSeq == null) return thread;
            const answer = returned.get(thread.id);
            if (!answer || answer.seq < thread.seq) return thread;
            if (answer.seq > thread.seq) return answer;
            // For the same reply, only apply the read mark the user requested.
            if (thread.seq !== readSeq || answer.unread) return thread;
            return { ...thread, unread: false, for_you: false };
          });
        }
        // This refreshed the list without reading the rest of the chat. The old
        // poll version no longer describes what we show.
        versions.conversation = "";
        saveRemHomeCacheSoon();
        return;
      } catch (failure) {
        if (failure.status !== 404 && failure.status !== 501) throw failure;
      }
    }
    // An older backend takes individual changes. Refresh once even if a thread disappeared.
    const results = await settleInTurns(changes, THREAD_SYNC_LIMIT, ([id, change]) => postThreadChange(id, change));
    await refreshRemHome();
    const failed = results.find(result => result.status === "rejected");
    if (failed) throw failed.reason;
  });
}
export function focusRemComposer() { set({ composerRequest: { id: ++sequence } }); }
function notify(message) { set({ notice: message }); }
// A refusal of something the user did in the side pane, shown there: Rem's chat, where
// `notice` shows, may not be open.
export function tellSidePane(message) { set({ sideNotice: message }); }
export function dismissSideNotice() { set({ sideNotice: "" }); }

// `conflict` explains a 409 for commands that send the revision they edited. A command made
// before the first read waits for it. The context isn't rebuilt first: a message to Rem waits
// only for an upload still on its way (`context`). A command that changed the screen before
// asking (`undo` puts it back when the request fails) doesn't wait for the refresh that follows,
// nor does one marked `background`; any other waits for it, so its button never shows the old
// state again. `refreshed` runs once that refresh has finished.
async function command(run, failure, conflict = "", { context = false, undo = null, refreshed = null, background = Boolean(undo) } = {}) {
  const refused = message => { undo?.(); notify(message); return null; };
  if (state.resetting) { undo?.(); return null; }
  if (state.status === "loading" && !state.fixture) await firstRead();
  if (state.resetting) { undo?.(); return null; }
  if (state.status !== "ready" && !state.fixture) return refused("Rem's task service isn't connected, so nothing changed.");
  try {
    if (context) await whenContextSent();
    const result = await run();
    if (state.fixture) { refreshed?.(result); return result ?? true; }
    const refreshing = refreshRemHome().catch(() => {}).finally(() => refreshed?.(result));
    if (!background) await refreshing;
    return result ?? true;
  } catch (error) {
    return refused(error.status === 409 && conflict ? conflict : `${failure} ${error.message}`);
  }
}

// `reference` is the preview of the message this one replies to (replyTarget in remRich.js).
// `screen` is a screenshot from Show Rem your screen (screenContext.js). It is held here
// only until Rem accepts the message, so Try again can send it again; Rem uses it for one
// reply and the message keeps only its name (screen_capture).
// `replaces` is the ID of the user's message this one edits. One Rem hasn't read yet is swapped
// for the edit where it stands. One whose reply they cancelled leaves the chat with Rem's
// "Cancelled." note, and this one takes their place at the end.
// [voice]: words said aloud through RT Computer Use's live voice (sendRemVoiceMessage): true,
// or { session } naming the live voice session, whose phrases Rem keeps in one conversation.
export async function sendRemMessage(body, attachments = [], retryId = null, reference = null, screen = null, replaces = null, retryUnreadEdit = false, voice = false) {
  const text = body.trim();
  if (!text && !attachments.length && !screen) return false;
  const id = retryId || requestId("rem-msg");
  const link = reference?.id ? { refers_to: reference.id, referenced: reference } : {};
  const shown = screen ? { screen, screen_capture: screen.name } : {};
  const edit = replaces ? { replaces } : {};
  const beforeSend = state.conversation;
  const unread = replaces && state.messages.find(message => message.id === replaces && message.unread);
  // A retry still edits the same unread message even if Rem has since read it.
  const unreadEdit = Boolean(unread || retryUnreadEdit);
  const pending = {
    id, request_id: id, role: "user", body: text, created_at: new Date().toISOString(), pending: true,
    ...(attachments.length ? { attachments } : {}), ...shown, ...link, ...edit, unreadEdit,
  };
  const replaced = replaces && !unreadEdit ? new Set([replaces, `reply-${replaces}`]) : null;
  set(current => ({ ...current, messages: unread ? current.messages.map(message => message.id === replaces ? pending : message)
    : [...(replaced ? current.messages.filter(message => !replaced.has(message.id)) : current.messages), pending] }));
  if (state.fixture) {
    set(current => ({
      ...current,
      conversation: { ...current.conversation, turn_state: "idle" },
      messages: [...current.messages.map(message => message.id === id ? { ...message, pending: false } : message),
        { id: requestId("rem-reply"), role: "rem", created_at: new Date().toISOString(), body: "I'm in preview mode, so I can't start anything yet." }],
    }));
    return true;
  }
  // Messages go to Rem one at a time, in the order they were written.
  const turn = sendQueue.then(() => command(async () => {
    // Uploaded references replace local files, so a retry doesn't upload them again.
    const uploaded = await uploadChatAttachments(attachments, REM_ATTACHMENT_THREAD);
    if (uploaded !== attachments) patchMessage(id, { attachments: uploaded });
    const said = voice ? { voice: true, ...(voice.session ? { voice_session: voice.session } : {}),
      ...(voice.session && voice.interruption > 0 ? { voice_interruption: voice.interruption } : {}) } : {};
    const payload = { request_id: id, body: text, ...said, ...(uploaded.length ? { attachments: uploaded } : {}), ...(link.refers_to ? { refers_to: link.refers_to } : {}), ...edit, ...(screen ? { screen_image: await encodeScreen(screen) } : {}) };
    // An edit isn't held back: a refusal (Rem read the message meanwhile) won't change by waiting.
    const send = () => request("/messages", { method: "POST", body: payload });
    return replaces ? send() : whenRemIsFree(id, send);
  }, "Rem didn't get that.", "", { context: true, background: true }));
  sendQueue = turn.catch(() => {});
  const result = await turn;
  if (!result) {
    // Undo the swap unless a newer conversation already tells us what Rem has read.
    set(current => ({ ...current, messages: current.messages.flatMap(message => {
      if (message.id !== id || !message.pending || message.unread) return message;
      const failed = { ...message, pending: false, waiting: false, failed: true };
      return unread && current.conversation === beforeSend ? [unread, failed] : failed;
    }) }));
  }
  // Rem has the picture now; this window lets go of it.
  else if (screen) patchMessage(id, { screen: null });
  return Boolean(result);
}

// Rem's reply to the message [id]: the default Rem's, an added Rem's or a later part of it.
function remReplyTo(messages, id) {
  const reply = messages.find(message => message.role === "rem" && !message.pending
    && (message.id === `reply-${id}` || String(message.id).startsWith(`reply-${id}@`)));
  return typeof reply?.body === "string" ? reply.body : null;
}

// Words the user said aloud to Rem through RT Computer Use's live voice. Rem reads them at
// once (source "voice" in rem_home), hands what is for the screen to RT Computer Use and
// starts tasks as for a typed message, but they can't approve setup or change decisions or
// landing. Resolves with Rem's reply once it arrives, "" if none came within
// [replyTimeoutMs], or false when Rem didn't get the words. [session] names the live voice
// session: Rem keeps all of its phrases in one conversation, which a new session doesn't join.
// [onSent] is called once Rem has the words, before its reply (live voice's phrase trace).
// [interruption]: the session's count of takeovers and questions when the words were heard;
// Rem tags reads it makes early for them with it.
// Live voice or the wake word "started" or "stopped" in any window, for its [session]: Rem
// warms its reads at the start and drops reads made early for the session at the end.
export function noteLiveVoice(voice, session) {
  if (!session || state.fixture) return;
  void request("/typing", { method: "POST", body: { voice, voice_session: session } }).catch(() => {});
}

export async function sendRemVoiceMessage(text, { replyTimeoutMs = VOICE_REPLY_MS, session = "", onSent = null, interruption = 0 } = {}) {
  const id = requestId("rem-msg");
  let stop = () => {};
  const replied = new Promise(resolve => {
    const check = () => {
      const body = remReplyTo(state.messages, id);
      if (body !== null) finish(body);
    };
    const timer = window.setTimeout(() => finish(""), replyTimeoutMs);
    const unsubscribe = subscribe(check);
    function finish(body) {
      window.clearTimeout(timer);
      unsubscribe();
      resolve(body);
    }
    stop = () => finish(false);
  });
  if (!await sendRemMessage(text, [], id, null, null, null, false, session ? { session, interruption } : true)) {
    stop();
    return false;
  }
  onSent?.();
  return replied;
}

function patchMessage(id, patch) { set(current => ({ ...current, messages: current.messages.map(message => message.id === id ? { ...message, ...patch } : message) })); }

// Rem keeps a few messages sent while it replies and refuses more, or answers an
// older backend's refusal the same way. A refused message waits for the reply,
// then goes with the same request ID, so a retry can never deliver it twice.
async function whenRemIsFree(id, send) {
  const deadline = Date.now() + REPLY_WAIT_MS;
  for (let checkedIdle = false; ;) {
    try { return await send(); } catch (error) {
      if (error.status !== 409 || state.resetting || Date.now() > deadline) throw error;
      await refreshRemHome();
      if (state.conversation?.turn_state !== "replying") {
        // The reply may have just finished; anything else is a real conflict.
        if (checkedIdle) throw error;
        checkedIdle = true;
        continue;
      }
      checkedIdle = false;
      patchMessage(id, { waiting: true });
      await new Promise(resolve => window.setTimeout(resolve, REPLY_POLL_MS));
    }
  }
}

export function retryRemMessage(id) {
  const message = state.messages.find(item => item.id === id);
  if (!message) return;
  set(current => ({ ...current, messages: current.messages.filter(item => item.id !== id) }));
  void sendRemMessage(message.body, message.attachments || [], message.request_id || message.id,
    message.referenced, message.screen || null, message.replaces || null, message.unreadEdit);
}

// Moves an unsent message back into the composer to change it before sending.
export function editRemMessage(id) {
  const message = state.messages.find(item => item.id === id);
  if (!message) return;
  const composerRequest = {
    text: message.body, attachments: message.attachments || [], replyTo: message.referenced || null,
    screen: message.screen || null, replaces: message.replaces || null, unreadEdit: message.unreadEdit, id: ++sequence,
  };
  set(current => ({ ...current, messages: current.messages.filter(item => item.id !== id), composerRequest }));
}

// Edit on the user's last message after they cancelled Rem's reply to it: the message goes back
// in the message box, with its files and what it replied to. It stays in the chat until the
// edit is sent, which takes its place and starts a new reply.
export function editCancelledRemMessage(id) {
  const message = state.messages.find(item => item.id === id);
  if (!message) return;
  set(current => ({ ...current, composerRequest: { text: message.body || "", attachments: message.attachments || [], replyTo: message.referenced || null, replaces: id, id: ++sequence } }));
}

// Edit under a message Rem hasn't read yet: its words, files and the message it replied to go
// back in the message box, after anything typed there already. It stays in the chat, unread,
// until the edit is sent, which takes its place and restarts Rem's wait to read.
export function editUnreadRemMessage(id) {
  const message = state.messages.find(item => item.id === id);
  if (!message) return;
  set(current => ({ ...current, composerRequest: { text: message.body || "", attachments: message.attachments || [], replyTo: message.referenced || null, replaces: id, unreadEdit: true, keep: true, id: ++sequence } }));
}

// Take back under a message Rem hasn't read yet (POST /api/rem/messages/<id>/take-back): Rem
// never reads it, and its words, files and quote go back in the message box, after anything
// typed there, so nothing is lost. Once Rem has read it the backend refuses and says why.
// The message leaves the chat and its words go in the box at once, before the backend is
// asked. A refusal puts the message back where it was, takes its words out of the box again
// when nothing was typed there meanwhile (restoreComposer), and says why.
export async function takeBackRemMessage(id, { restoreComposer = null } = {}) {
  const index = state.messages.findIndex(item => item.id === id);
  const message = state.messages[index];
  if (!message || state.fixture || takingBack.has(id)) return false;
  takingBack.add(id);
  const back = { text: message.body || "", attachments: message.attachments || [], replyTo: message.referenced || null, keep: true, id: ++sequence };
  set(current => ({ ...current, messages: current.messages.filter(item => item.id !== id), composerRequest: back }));
  const undo = () => {
    takingBack.delete(id);
    set(current => {
      // A box that hasn't taken the words yet never will.
      const composerRequest = current.composerRequest === back ? null : current.composerRequest;
      if (current.messages.some(item => item.id === id)) return { ...current, composerRequest };
      const messages = [...current.messages];
      messages.splice(Math.min(index, messages.length), 0, message);
      return { ...current, messages, composerRequest };
    });
    restoreComposer?.(back);
  };
  const result = await command(() => request(`/messages/${encodeURIComponent(id)}/take-back`, { method: "POST", body: {} }), "Couldn't take the message back.", "", { undo });
  // Taken back for good: the id stays hidden, so a poll from before can't bring it back.
  return Boolean(result);
}
// Messages taken back, or on their way back, by id. A poll never shows them again.
const takingBack = new Set();
function withoutTakenBack(messages) {
  return takingBack.size && messages.some(message => takingBack.has(message.id)) ? messages.filter(message => !takingBack.has(message.id)) : messages;
}

// Send to… beside "Auto-routed to Hamtaro" under the user's message (POST
// /api/rem/messages/<id>/route): the Rem they chose answers it instead, and the line reads "Sent to
// Pax by you". A reply the first Rem is writing keeps going; its own Cancel stops it.
// The line changes at once; a refusal puts it back as it was and says why.
export async function sendRemMessageTo(id, remId) {
  if (!id || !remId || state.fixture) return false;
  const before = state.messages.find(message => message.id === id);
  if (!before) return false;
  const routed = { routed_to: [remId], sent_by_you: true, auto_routed: false, route_guess: false };
  patchMessage(id, routed);
  const undo = () => set(current => ({ ...current, messages: current.messages.map(message => {
    if (message.id !== id || !Object.keys(routed).every(key => JSON.stringify(message[key]) === JSON.stringify(routed[key]))) return message;
    const restored = { ...message };
    for (const key of Object.keys(routed)) { if (key in before) restored[key] = before[key]; else delete restored[key]; }
    return restored;
  }) }));
  const result = await command(() => request(`/messages/${encodeURIComponent(id)}/route`, { method: "POST", body: { rem_id: remId } }), "Couldn't send the message to that Rem.", "", { undo });
  return Boolean(result);
}

// Cancel beside Rem's progress line (POST /api/rem/reply/cancel). It names the message the
// user saw, so a newer reply is never stopped. A reply that finished or started acting on its
// decision meanwhile is left alone; either way the refresh shows the chat as it is now.
// The progress line shows "Cancelling…" from the store at once (state.cancelling), and keeps
// showing it until the refresh after the answer shows the chat as it is now. A refusal shows
// Cancel again and says why.
export async function cancelRemReply(messageId, remId = "") {
  if (!messageId || state.fixture || state.cancelling.includes(messageId)) return false;
  set(current => ({ ...current, cancelling: [...current.cancelling, messageId] }));
  const stop = () => set(current => ({ ...current, cancelling: current.cancelling.filter(id => id !== messageId) }));
  // An added Rem's reply is cancelled in that Rem's own lane.
  const body = remId && remId !== "rem" ? { message_id: messageId, rem_id: remId } : { message_id: messageId };
  const result = await command(() => request("/reply/cancel", { method: "POST", body }), "Couldn't cancel the reply.", "", { undo: stop, refreshed: stop });
  return Boolean(result?.cancelled);
}
// The message a reply's Cancel names, as cancellableReply (remRich.js) finds it, which stays
// out of the app's first chunk.
function cancellablePending(reply) {
  if (reply?.turn_state !== "replying" || !reply.pending || reply.pending === reply.processed || reply.pending === reply.acting_on) return "";
  return String(reply.pending);
}
// A Cancel whose reply no longer shows a Cancel (it stopped, finished or is acting) is done.
function settleCancelling() {
  if (!state.cancelling.length) return;
  const conversation = state.conversation;
  const shown = new Set([conversation, ...(Array.isArray(conversation?.other_replies) ? conversation.other_replies : []),
    ...Object.values(conversation?.lanes && typeof conversation.lanes === "object" ? conversation.lanes : {}).flatMap(lane => [lane, ...(Array.isArray(lane?.other_replies) ? lane.other_replies : [])])]
    .map(cancellablePending).filter(Boolean));
  const still = state.cancelling.filter(id => shown.has(id));
  if (still.length !== state.cancelling.length) set({ cancelling: still });
}

// Read now beside "Waiting for more messages" (POST /api/rem/read-now): Rem reads every unread
// message at once, still together, instead of when the wait ends. While Rem replies, the
// backend answers them in a reply of their own beside it. Returns the messages read.
// The chat changes at once, before the backend is even asked: the waiting line becomes
// "Reading your messages" and the messages Rem reads get their double check. A poll from
// before the read can't bring the wait back (withReadingNow), and a refusal puts the chat
// back as it was and says why.
export async function readRemNow() {
  if (state.fixture || readingNow || state.conversation?.turn_state !== "waiting") return [];
  const ids = readNowBatch(state.messages);
  readingNow = { ids: new Set(ids), readAt: new Date().toISOString() };
  set(withReadingNow);
  const result = await command(() => request("/read-now", { method: "POST", body: {} }), "Rem couldn't read your messages now.");
  readingNow = null;
  const read = Array.isArray(result?.read) ? result.read : [];
  // Nothing read (refused, or the backend was busy elsewhere): the wait shows again.
  if (!read.length) set(withoutReadingNow);
  return read;
}

// Read now on its way: the messages it reads and when it was pressed, or null.
let readingNow = null;
// What Read now's view covered, by the object shown in its place, so a refusal can undo it.
const beforeReadingNow = new WeakMap();
const MAX_READ_TOGETHER = 20;

// The unread messages Read now has Rem read, picked as rem_unread.next_batch picks them: a
// message Raticode sent for the user alone, else the typed ones from the first, at most
// MAX_READ_TOGETHER, ending with one that shares the screen.
function readNowBatch(messages) {
  const batch = [];
  for (const message of messages) {
    if (!message.unread) continue;
    const typed = message.source == null || message.source === "phone";
    if (!typed) { if (!batch.length) batch.push(message.id); break; }
    if (batch.length >= MAX_READ_TOGETHER) break;
    batch.push(message.id);
    if (message.screen_app || message.screen_capture) break;
  }
  return batch;
}

// The chat as Read now shows it while its request is out: Rem reading, no countdown, and the
// messages it reads marked read. Once the server no longer says Rem waits, its view stands.
function withReadingNow(current) {
  if (!readingNow || current.conversation?.turn_state !== "waiting") return current;
  const { ids, readAt } = readingNow;
  const conversation = { ...current.conversation, turn_state: "replying", turn_label: ids.size > 1 ? "Reading your messages" : "Reading your message" };
  delete conversation.read_due_at;
  beforeReadingNow.set(conversation, current.conversation);
  const messages = current.messages.map(message => {
    if (!ids.has(message.id) || !message.unread) return message;
    const shown = { ...message, unread: false, waiting: false, pending: false, read_at: readAt };
    beforeReadingNow.set(shown, message);
    return shown;
  });
  return { ...current, conversation, messages };
}

function withoutReadingNow(current) {
  return {
    ...current,
    conversation: beforeReadingNow.get(current.conversation) ?? current.conversation,
    messages: current.messages.map(message => beforeReadingNow.get(message) ?? message),
  };
}

// Rem reads the user's unread messages together once they have stopped typing or dictating
// for a while (POST /api/rem/typing tells it they haven't). Each keystroke or dictation
// heartbeat calls this: the first goes at once, then at most one every TYPING_NOTE_MS while
// it goes on, plus one at the end of that time if any came meanwhile, so the backend's
// last-typed time stays close. It never waits behind a message being sent, and a failure
// says nothing: the backend only waits less.
const TYPING_NOTE_MS = 2000;
const typingNote = { last: 0, timer: null, dictating: null };
const typingNoteAllowed = () => !state.fixture && !state.resetting && !pendingClear && state.status !== "offline";
function sendTypingNote(dictating) {
  typingNote.last = Date.now();
  void request("/typing", { method: "POST", body: dictating ? { dictating: true } : {} }).catch(() => {});
}
function flushTypingNote() {
  typingNote.timer = null;
  const dictating = typingNote.dictating;
  typingNote.dictating = null;
  if (dictating !== null && typingNoteAllowed()) sendTypingNote(dictating);
}
export function noteRemTyping({ dictating = false } = {}) {
  if (!typingNoteAllowed()) return;
  const wait = typingNote.last + TYPING_NOTE_MS - Date.now();
  if (wait <= 0 && !typingNote.timer) { sendTypingNote(dictating); return; }
  typingNote.dictating = Boolean(typingNote.dictating || dictating);
  if (!typingNote.timer) typingNote.timer = window.setTimeout(flushTypingNote, Math.max(0, wait));
}
function resetTypingNote() {
  if (typingNote.timer) globalThis.window?.clearTimeout?.(typingNote.timer);
  Object.assign(typingNote, { last: 0, timer: null, dictating: null });
}

export async function sendManagedRemInstruction(threadId, body) {
  await whenContextSent();
  const result = await request(`/threads/${encodeURIComponent(threadId)}/messages`, {
    method: "POST", body: { request_id: requestId("rem-instruction"), body },
  });
  await syncRemThread(result.run.thread_id);
  return result;
}

function localTask(id, patch) { set(current => ({ ...current, tasks: current.tasks.map(task => task.id === id ? { ...task, ...patch, revision: (task.revision || 0) + 1 } : task) })); }

export function createRemTask(recipe) {
  if (state.fixture) {
    const task = { id: requestId("task"), revision: 1, state: "enabled", ...recipe, acceptance_criteria: recipe.acceptance_criteria.map(item => ({ id: requestId("criterion"), ...item })), active_run: recipe.schedule.kind === "once" ? { id: requestId("run"), state: "queued" } : null };
    set(current => ({ ...current, tasks: [task, ...current.tasks] }));
    return Promise.resolve(task);
  }
  return command(async () => (await request("/tasks", { method: "POST", body: { request_id: requestId("task-create"), ...recipe } })).task, "Couldn't save the task.");
}

// One task with its prompt, which the polled task list leaves out (GET /api/rem/tasks/{id}).
// Null when it can't be read; the sheet then offers to try again.
export async function loadRemTask(taskId) {
  if (state.fixture) return state.tasks.find(task => task.id === taskId) ?? null;
  try {
    return (await request(`/tasks/${encodeURIComponent(taskId)}`)).task ?? null;
  } catch {
    return null;
  }
}

// The task shows the edit at once; a refusal puts it back and says why, and the sheet keeps
// the edits so nothing typed is lost.
export function updateRemTask(task, patch, { applyTo = "current_and_future" } = {}) {
  const shown = { ...patch, ...(patch.acceptance_criteria ? { acceptance_criteria: patch.acceptance_criteria.map(item => ({ id: item.id || requestId("criterion"), ...item })) } : {}) };
  if (state.fixture) {
    localTask(task.id, shown);
    return Promise.resolve({ task: state.tasks.find(item => item.id === task.id) });
  }
  return editTask(task, shown, () => request(`/tasks/${encodeURIComponent(task.id)}`, { method: "PATCH", body: { request_id: requestId("task-edit"), expected_revision: task.revision, apply_to: applyTo, ...patch } }), "Couldn't save your changes.", "Someone changed this first. Your edits are still here.");
}

// Task edits on their way, by task id, oldest first: each laid over the task the server
// sends for that revision, so an older poll cannot undo the edit on screen.
const taskEdits = new Map();
function withTaskEdits(tasks) {
  if (!taskEdits.size) return tasks;
  return tasks.map(task => {
    // An optimistic change must never hide a newer revision from the editor.
    const edits = taskEdits.get(task.id)?.filter(edit => task.revision <= edit.revision);
    if (!edits?.length) return task;
    const next = Object.assign({ ...task }, ...edits.map(edit => edit.patch));
    return JSON.stringify(next) === JSON.stringify(task) ? task : next;
  });
}
// A task command that shows its change at once. The revision isn't changed, so the next edit
// still sends the one the server has.
function editTask(task, patch, run, failure, conflict = "") {
  const edit = { patch, revision: task.revision };
  const settle = () => {
    const edits = (taskEdits.get(task.id) || []).filter(item => item !== edit);
    if (edits.length) taskEdits.set(task.id, edits);
    else taskEdits.delete(task.id);
  };
  const before = state.tasks.find(item => item.id === task.id);
  taskEdits.set(task.id, [...(taskEdits.get(task.id) || []), edit]);
  set(current => ({ ...current, tasks: withTaskEdits(current.tasks) }));
  const undo = () => {
    settle();
    // The fields this edit changed go back to what they were; a poll meanwhile may have
    // brought newer values for the rest. Any other edit still on its way stays laid over it.
    if (before) set(current => ({ ...current, tasks: withTaskEdits(current.tasks.map(item => {
      if (item.id !== task.id || item.revision > task.revision) return item;
      const restored = { ...item };
      for (const key of Object.keys(patch)) { if (key in before) restored[key] = before[key]; else delete restored[key]; }
      return restored;
    })) }));
  };
  return command(run, failure, conflict, { undo, refreshed: settle });
}

// How many objectives the side pane has asked for: the first page, plus one more page each
// time the user scrolls to the bottom. Polls and changes then load as many again.
let loadedObjectives = OBJECTIVES_PAGE;
let loadingObjectives = null;

async function loadRemObjectives(limit) {
  if (loadingObjectives) return loadingObjectives;
  loadingObjectives = (async () => {
    try {
      const view = await request(`/objectives?limit=${limit}`);
      if (Array.isArray(view?.items)) { set({ objectives: shownObjectives(view) }); reloadProjectObjectives(); }
    } catch {
      // The next scroll or poll tries again.
    } finally {
      loadingObjectives = null;
    }
  })();
  return loadingObjectives;
}

// The user scrolled to the bottom of the objectives: load the next page.
export function loadMoreRemObjectives() {
  if (state.fixture || state.status !== "ready") return Promise.resolve();
  loadedObjectives = Math.max(loadedObjectives, state.objectives.items.length) + OBJECTIVES_PAGE;
  return loadRemObjectives(loadedObjectives);
}

// Each project's section pages on its own: how many of its objectives the user has loaded,
// by project folder, when more than the first page the poll sends.
const loadedProjectObjectives = new Map();
const loadingProjectObjectives = new Map();

function loadProjectObjectives(root, limit, offset) {
  if (loadingProjectObjectives.has(root)) return loadingProjectObjectives.get(root);
  const loading = (async () => {
    try {
      const page = await request(`/objectives?project=${encodeURIComponent(root)}&limit=${limit}&offset=${offset}`);
      const merged = withProjectPage(serverObjectives, root, page);
      if (merged) { serverObjectives = merged; showObjectives(); }
    } catch {
      // The next Show more or poll tries again.
    } finally {
      loadingProjectObjectives.delete(root);
    }
  })();
  loadingProjectObjectives.set(root, loading);
  return loading;
}

// Show more in a project's section: the next page from where its loaded list ends.
export function loadMoreProjectObjectives(root) {
  if (state.fixture || state.status !== "ready") return Promise.resolve();
  const section = serverObjectives.projects?.[root] || NO_OBJECTIVES;
  const offset = (section.offset || 0) + section.items.length;
  loadedProjectObjectives.set(root, Math.max(loadedProjectObjectives.get(root) || 0, offset) + OBJECTIVES_PAGE);
  return loadProjectObjectives(root, OBJECTIVES_PAGE, offset);
}

// A changed list comes with each project's first page: load again as many as the user had.
function reloadProjectObjectives() {
  for (const [root, limit] of loadedProjectObjectives) {
    const section = serverObjectives.projects?.[root];
    if (!section) loadedProjectObjectives.delete(root);
    else if (section.items.length < Math.min(limit, section.total ?? Infinity)) void loadProjectObjectives(root, limit, 0);
  }
}

// The objectives as the server last sent them. What the side pane shows is this with the
// user's changes still on their way laid over it (pendingObjectives).
let serverObjectives = NO_OBJECTIVES;
// Changes waiting for the backend, oldest first. Each one goes after the one before it has
// answered, with the revision that answer carried, so quick clicks never trip over each other.
const pendingObjectives = [];
let sendingObjectives = null;

// A view from the server becomes the base; one older than the base (a poll that set off
// before the last change landed) is ignored. Returns what the side pane should show.
function shownObjectives(view) {
  if (Array.isArray(view?.items) && (view.revision ?? 0) >= (serverObjectives.revision ?? 0)) serverObjectives = sameObjectives(view, serverObjectives);
  if (!pendingObjectives.length) return serverObjectives;
  const shown = pendingObjectives.reduce((current, entry) => previewObjectiveChange(current, entry.change) || current, serverObjectives);
  // Not sameObjectives: a removal shows fewer items at the same revision, which it would
  // take for a shorter page and ignore.
  return JSON.stringify(shown) === JSON.stringify(state.objectives) ? state.objectives : shown;
}
function showObjectives() {
  const objectives = shownObjectives(null);
  if (objectives !== state.objectives) set({ objectives });
}

async function sendObjectives() {
  const generation = historyGeneration;
  while (pendingObjectives.length && !state.resetting) {
    const entry = pendingObjectives[0];
    entry.sent = true;
    const limit = loadedObjectives > OBJECTIVES_PAGE ? { limit: loadedObjectives } : {};
    try {
      const view = await request("/objectives", { method: "POST", body: { ...entry.change, ...limit, expected_revision: serverObjectives.revision } });
      // A reset meanwhile emptied the queue and started over; this answer is for neither.
      if (generation !== historyGeneration) return;
      pendingObjectives.shift();
      // The answer is the list with this change in it, so it replaces the base even when a
      // poll has already shown the same revision.
      if (Array.isArray(view?.items)) serverObjectives = sameObjectives(view, serverObjectives);
      showObjectives();
      reloadProjectObjectives();
      entry.settle(view ?? true);
    } catch (error) {
      if (generation !== historyGeneration) return;
      if (error.status === 409) {
        // Someone else changed the list first (Rem, the phone, the CLI). Every change still
        // waiting was made on the list this one assumed, so none of them is sent.
        const dropped = pendingObjectives.splice(0);
        showObjectives();
        tellSidePane("The objectives changed meanwhile, so your last changes weren't saved. Check them and try again.");
        for (const item of dropped) item.settle(null);
        await loadRemObjectives(Math.max(loadedObjectives, OBJECTIVES_PAGE));
      } else {
        pendingObjectives.shift();
        showObjectives();
        tellSidePane(`Couldn't change the objectives. ${error.message}`);
        entry.settle(null);
      }
    }
  }
}

// Ask Rem in a project's section: the backend starts Rem writing objectives for it and
// answers with the list, whose ``asking`` the polls then follow. Throws the backend's reason.
export async function askRemObjectives(root) {
  if (state.fixture) return true;
  if (state.status !== "ready") throw new Error("Rem's task service isn't connected.");
  const limit = loadedObjectives > OBJECTIVES_PAGE ? { limit: loadedObjectives } : {};
  const view = await request("/objectives/ask", { method: "POST", body: { project: root, ...limit } });
  if (Array.isArray(view?.items)) set({ objectives: shownObjectives(view) });
  return true;
}

// The user's change to the self-work objectives: add, edit, remove, check, uncheck. A check,
// uncheck or remove shows at once and is sent in the background; it goes back, with the
// reason in the side pane, when the backend refuses it. A check undone before it was sent
// cancels out, so nothing goes. Every change carries the revision it was made on, so it
// never overwrites a change made meanwhile. Resolves to the new list, or null.
export function changeRemObjectives(change) {
  if (state.fixture) { set(current => ({ ...current, objectives: applyObjectiveChange(current.objectives, change) })); return Promise.resolve(true); }
  if (state.resetting) return Promise.resolve(null);
  if (state.status !== "ready") { tellSidePane("Rem's task service isn't connected, so nothing changed."); return Promise.resolve(null); }
  const opposite = { check: "uncheck", uncheck: "check" }[change.action];
  const waiting = opposite && pendingObjectives.findIndex(entry => !entry.sent && entry.change.id === change.id && entry.change.action === opposite);
  if (opposite && waiting >= 0) {
    const [undone] = pendingObjectives.splice(waiting, 1);
    undone.settle(null);
    showObjectives();
    return Promise.resolve(state.objectives);
  }
  return new Promise(resolve => {
    pendingObjectives.push({ change, sent: false, settle: resolve });
    showObjectives();
    if (!sendingObjectives) {
      const loop = sendObjectives().finally(() => { if (sendingObjectives === loop) sendingObjectives = null; });
      sendingObjectives = loop;
    }
  });
}

// The user's answer or change to Rem's decisions: use, change, edit, reject, reopen, forget,
// add. It carries the revision this window shows, so a change made meanwhile (on the phone,
// the CLI or in chat) is never overwritten: the list reloads and the user tries again.
// Resolves to {ok: true} or {ok: false, message} so the row that acted can say what happened.
export async function changeRemDecisions(change) {
  if (state.fixture) { set(current => ({ ...current, decisions: applyDecisionChange(current.decisions, change) })); return { ok: true }; }
  if (state.resetting) return { ok: false, message: "Rem is being cleared, so nothing changed." };
  if (state.status !== "ready") return { ok: false, message: "Rem's task service isn't connected, so nothing changed." };
  try {
    const view = await request("/decisions", { method: "POST", body: { ...change, expected_revision: state.decisions.revision } });
    set({ decisions: sameDecisions(view, state.decisions), decisionsLoaded: true });
    // A task that waited on this answer may move on; its card catches up now.
    void refreshRemHome();
    return { ok: true };
  } catch (error) {
    const stale = error.code === "conflict" || error.code === "not_found" || (error.status === 409 && !error.code);
    if (stale) await reloadRemDecisions();
    return { ok: false, message: stale ? (error.code === "not_found" ? GONE_MESSAGE : CONFLICT_MESSAGE) : `Couldn't save that. ${error.message}` };
  }
}

// OK or Cancel on a change the user asked Rem for in chat. No revision goes with it: the
// desktop applies the change only while the decision is as the card showed it, and says
// why when it isn't. Resolves to {ok: true} or {ok: false, message}.
export async function settleRemDecisionEdit(id, ok) {
  if (state.fixture) { set(current => settleEditLocally(current, id, ok ? "applied" : "cancelled")); return { ok: true }; }
  if (state.resetting) return { ok: false, message: "Rem is being cleared, so nothing changed." };
  if (state.status !== "ready") return { ok: false, message: "Rem's task service isn't connected, so nothing changed." };
  try {
    const view = await request("/decisions", { method: "POST", body: { action: ok ? "confirm_edit" : "cancel_edit", id } });
    set({ decisions: sameDecisions(view, state.decisions), decisionsLoaded: true });
    // The card under Rem's reply now says what happened.
    void refreshRemHome();
    return { ok: true };
  } catch (error) {
    if (error.code === "conflict" || error.code === "not_found") void reloadRemDecisions();
    return { ok: false, message: error.message || "Couldn't save that." };
  }
}

// Look for a project's check command, landing branch and decision folder in its own files.
// No model is asked and nothing runs; what is found goes through the decisions like any
// request, so a decision in force never changes. Resolves to {ok, message}.
export async function scanRemDecisions(project) {
  if (state.fixture) return { ok: true, message: scanSummary([]) };
  if (state.status !== "ready") return { ok: false, message: "Rem's task service isn't connected, so nothing was scanned." };
  try {
    const result = await request("/decisions/scan", { method: "POST", body: { project } });
    const view = { ...(result || {}) };
    const outcomes = view.outcomes || [];
    delete view.scan;
    delete view.outcomes;
    set({ decisions: sameDecisions(view, state.decisions), decisionsLoaded: true });
    return { ok: true, message: scanSummary(outcomes) };
  } catch (error) {
    return { ok: false, message: `Couldn't look through this project. ${error.message}` };
  }
}

// How many tracked files typed record paths match on the project's landing branch, before
// the user saves them. `target` is {project} for a new record or {id} for an edit or
// replacement. Resolves to the path_counts object, or null when they can't be counted.
export async function countRemDecisionPaths(target, appliesTo, forbids) {
  if (state.fixture || state.status !== "ready") return null;
  try {
    const result = await request("/decisions/paths", { method: "POST", body: { ...target, applies_to: appliesTo, forbids } });
    return result?.path_counts || null;
  } catch {
    return null;
  }
}

// Reads the whole list again, whatever version this window holds.
async function reloadRemDecisions() {
  if (state.fixture) return;
  try {
    const view = await request("/decisions");
    versions.decisions = view.version || "";
    set({ decisions: sameDecisions(view, state.decisions), decisionsLoaded: true });
  } catch {
    // The next poll tries again.
  }
}

export function runRemTaskNow(task) {
  if (state.fixture) { localTask(task.id, { active_run: { id: requestId("run"), state: "queued" } }); return Promise.resolve(true); }
  return command(() => request(`/tasks/${encodeURIComponent(task.id)}/run`, { method: "POST", body: { request_id: requestId("task-run") } }), "Couldn't start the task.");
}

// Retries an interrupted review with the saved work, like asking Rem to "retry the review".
export function retryRemReview(run) {
  if (!run?.review_retryable) return Promise.resolve(false);
  if (state.fixture) {
    set(current => ({ ...current, tasks: current.tasks.map(task => task.last_run?.id === run.id ? { ...task, active_run: { ...run, state: "verifying", review_retryable: false } } : task) }));
    return Promise.resolve(true);
  }
  return command(() => request(`/runs/${encodeURIComponent(run.id)}/retry_review`, { method: "POST", body: { request_id: requestId("run-retry-review") } }), "Couldn't retry the review.");
}

export function pauseRemTask(task) {
  if (state.fixture) { localTask(task.id, { state: "paused" }); return Promise.resolve(true); }
  return editTask(task, { state: "paused" }, () => request(`/tasks/${encodeURIComponent(task.id)}/pause`, { method: "POST", body: { request_id: requestId("task-pause"), cancel_current: false } }), "Couldn't pause the task.");
}

export function resumeRemTask(task) {
  if (state.fixture) { localTask(task.id, { state: "enabled" }); return Promise.resolve(true); }
  return editTask(task, { state: "enabled" }, () => request(`/tasks/${encodeURIComponent(task.id)}`, { method: "PATCH", body: { request_id: requestId("task-resume"), expected_revision: task.revision, enabled: true } }), "Couldn't resume the task.", "This task changed just now. Try resuming it again.");
}

// Make it a workflow: a new Rem task drafts a workflow from this repeating task's runs.
export function draftRemWorkflow(task) {
  if (state.fixture) return Promise.resolve(true);
  return command(() => request(`/tasks/${encodeURIComponent(task.id)}/workflow`, { method: "POST", body: { request_id: requestId("task-workflow"), action: "draft" } }), "Couldn't start the workflow draft.", "A draft for this task is already going.");
}

// Switch over, step one: the cron trigger it would add and the workflow's files to review.
export function previewRemWorkflowSwitch(task) {
  return request(`/tasks/${encodeURIComponent(task.id)}/workflow`, { method: "POST", body: { action: "preview" } });
}

// Switch over, step two: approves exactly the version reviewed (its fingerprint), adds the
// trigger and pauses the task's schedule. Errors reach the review, which shows them.
export async function switchRemWorkflow(task, fingerprint, { acceptUnseen = false } = {}) {
  const result = await request(`/tasks/${encodeURIComponent(task.id)}/workflow`, { method: "POST", body: { action: "switch", fingerprint, accept_unseen: acceptUnseen } });
  // The review closes on the answer; the task's card catches up with the refresh.
  void refreshRemHome().catch(() => {});
  return result;
}

export function cancelRemRun(task) {
  const run = task.active_run;
  if (!run) return Promise.resolve(false);
  // "Cancelling" until the server confirms every attempt stopped.
  if (state.fixture) { localTask(task.id, { active_run: { ...run, state: "cancelling" } }); return Promise.resolve(true); }
  return command(() => request(`/runs/${encodeURIComponent(run.id)}/cancel`, { method: "POST", body: { request_id: requestId("run-cancel") } }), "Couldn't stop the run.");
}

// Pauses a run that is going: its turn stops, its thread and worktree stay, its slot frees up.
export function pauseRemRun(task) {
  const run = task.active_run;
  if (!run) return Promise.resolve(false);
  if (state.fixture) { localTask(task.id, { active_run: null, last_run: { ...run, state: "paused", paused_by: "user" } }); return Promise.resolve(true); }
  return command(() => request(`/runs/${encodeURIComponent(run.id)}/pause`, { method: "POST", body: { request_id: requestId("run-pause") } }), "Couldn't pause the task.");
}

// Resumes a paused run in the same thread, with what it already did.
export function resumeRemRun(task) {
  const run = task.last_run;
  if (run?.state !== "paused") return Promise.resolve(false);
  if (state.fixture) { localTask(task.id, { active_run: { ...run, state: "queued", paused_by: undefined } }); return Promise.resolve(true); }
  return command(() => request(`/runs/${encodeURIComponent(run.id)}/resume`, { method: "POST", body: { request_id: requestId("run-resume") } }), "Couldn't resume the task.");
}

// Wake now: a sleeping worker resumes in its own thread without waiting out its sleep.
export function wakeRemRun(task) {
  const run = task.active_run;
  if (!run?.sleep?.asleep) return Promise.resolve(false);
  if (state.fixture) { localTask(task.id, { active_run: { ...run, sleep: { ...run.sleep, asleep: false }, waiting_reason: "" } }); return Promise.resolve(true); }
  return command(() => request(`/runs/${encodeURIComponent(run.id)}/wake`, { method: "POST", body: { request_id: requestId("run-wake") } }), "Couldn't wake the task.");
}

// Run there: the user's pick of the paired desktop a waiting run suggests. Nothing goes
// to another computer without it; the desktop checks the suggestion is still current.
export function runRemRunThere(task) {
  const run = task.active_run;
  const suggestion = run?.suggestion;
  if (run?.state !== "queued" || !suggestion?.pick) return Promise.resolve(false);
  if (state.fixture) { localTask(task.id, { active_run: { ...run, suggestion: null, waiting_reason: `Starting on ${suggestion.computer_name}` } }); return Promise.resolve(true); }
  return command(() => request(`/runs/${encodeURIComponent(run.id)}/run_there`, { method: "POST", body: { request_id: requestId("run-there"), computer_id: suggestion.computer_id } }), "Couldn't send the task to that computer.");
}

// Runs the user dismissed that the task list may not show as dismissed yet: run id to
// "sending" while the request is out, then "sent" until a poll shows it dismissed.
const dismissing = new Map();

// The task list with every dismissal on its way shown as done. With `settle`, `tasks` is
// what the server just sent: a sent dismissal it now shows, or whose run is no longer a
// task's latest, has nothing left to cover.
function withDismissals(tasks, { settle = false } = {}) {
  if (!dismissing.size) return tasks;
  if (settle) {
    const latest = new Map(tasks.filter(task => task.last_run?.id).map(task => [task.last_run.id, task.last_run]));
    for (const [id, stage] of dismissing) if (stage === "sent" && (!latest.has(id) || latest.get(id).acknowledged === true)) dismissing.delete(id);
  }
  return tasks.map(task => (dismissing.has(task.last_run?.id) && task.last_run.acknowledged !== true ? { ...task, last_run: { ...task.last_run, acknowledged: true } } : task));
}

// Dismiss and Dismiss all: the updates leave the list at once and the request goes in the
// background, so the user can move on to the next one. Runs the backend didn't dismiss come
// back, with its reason in the side pane when it refused.
function dismissRuns(ids, send, failure) {
  const fresh = ids.filter(id => !dismissing.has(id));
  if (!fresh.length) return Promise.resolve(false);
  if (state.resetting) return Promise.resolve(null);
  if (state.status !== "ready") { tellSidePane("Rem's task service isn't connected, so nothing changed."); return Promise.resolve(null); }
  const previous = new Map(state.tasks.filter(task => fresh.includes(task.last_run?.id)).map(task => [task.last_run.id, task.last_run.acknowledged]));
  for (const id of fresh) dismissing.set(id, "sending");
  set(current => ({ ...current, tasks: withDismissals(current.tasks) }));
  const undo = undone => {
    if (!undone.length) return;
    for (const id of undone) dismissing.delete(id);
    set(current => ({ ...current, tasks: current.tasks.map(task => {
      const run = task.last_run;
      if (!run || !undone.includes(run.id) || !previous.has(run.id)) return task;
      const restored = { ...run };
      if (previous.get(run.id) === undefined) delete restored.acknowledged;
      else restored.acknowledged = previous.get(run.id);
      return { ...task, last_run: restored };
    }) }));
  };
  const generation = historyGeneration;
  return (async () => {
    try {
      const result = await send(fresh);
      if (generation !== historyGeneration) return null;
      const done = Array.isArray(result?.dismissed) ? new Set(result.dismissed.map(item => item.run_id)) : new Set(fresh);
      for (const id of fresh) if (done.has(id) && dismissing.has(id)) dismissing.set(id, "sent");
      undo(fresh.filter(id => !done.has(id)));
      void refreshRemHome();
      return true;
    } catch (error) {
      if (generation !== historyGeneration) return null;
      undo(fresh);
      tellSidePane(`${failure} ${error.message}`);
      return null;
    }
  })();
}

export function acknowledgeRemRun(task) {
  if (!task.last_run) return Promise.resolve(false);
  if (state.fixture) { localTask(task.id, { last_run: { ...task.last_run, acknowledged: true } }); return Promise.resolve(true); }
  return dismissRuns([task.last_run.id], ([id]) => request(`/runs/${encodeURIComponent(id)}/acknowledge`, { method: "POST", body: { request_id: requestId("run-ack") } }), "Couldn't dismiss that.");
}

// Dismiss all: one request for every task update in `tasks` (see dismissibleUpdates).
// Only the runs shown are sent, so an update that arrives meanwhile stays.
export function acknowledgeAllRemRuns(tasks) {
  const runs = tasks.map(task => task.last_run?.id).filter(Boolean);
  if (!runs.length) return Promise.resolve(false);
  if (state.fixture) {
    const ids = new Set(runs);
    set(current => ({ ...current, tasks: current.tasks.map(task => (ids.has(task.last_run?.id) ? { ...task, last_run: { ...task.last_run, acknowledged: true } } : task)) }));
    return Promise.resolve(true);
  }
  return dismissRuns(runs, ids => request("/runs/acknowledge", { method: "POST", body: { request_id: requestId("run-ack-all"), run_ids: ids } }), "Couldn't dismiss the updates.");
}

// Tasks on their way to Archived tasks: "sending" while the request is out, then "sent"
// until a poll leaves them out. They leave Done at once (Archive all, Archive).
const archiving = new Map();

// The task list without the tasks being archived. With `settle`, `tasks` is what the
// server just sent: a sent task it no longer lists is archived, and one it lists with
// `archived_at` ran again since, so neither needs hiding any more.
function withArchiving(tasks, { settle = false } = {}) {
  if (!archiving.size) return tasks;
  if (settle) {
    const listed = new Map(tasks.map(task => [task.id, task]));
    for (const [id, stage] of archiving) if (stage === "sent" && (!listed.has(id) || listed.get(id).archived_at)) archiving.delete(id);
  }
  return tasks.filter(task => !archiving.has(task.id));
}

const remOfTask = task => task.rem_id || "rem";
// How many archived tasks the Rem [rem] has (null: every Rem's).
export function archivedTotal(counts, rem = null) {
  if (rem) return Number(counts?.[rem]) || 0;
  return Object.values(counts || {}).reduce((sum, count) => sum + (Number(count) || 0), 0);
}
function addCounts(counts, tasks, sign) {
  const next = { ...counts };
  for (const task of tasks) next[remOfTask(task)] = Math.max(0, (Number(next[remOfTask(task)]) || 0) + sign);
  return next;
}
// A poll's archived counts; loaded archived tasks the list shows again (they ran again or
// were moved back) leave the archived ones.
function polledArchive(tasks, current) {
  const counts = tasks.archived?.counts && typeof tasks.archived.counts === "object" ? tasks.archived.counts : NO_TICKETS;
  const listed = new Set((tasks.tasks ?? []).map(task => task.id));
  const items = current.items.some(task => listed.has(task.id)) ? current.items.filter(task => !listed.has(task.id)) : current.items;
  return JSON.stringify(counts) === JSON.stringify(current.counts) && items === current.items ? current : { ...current, counts, items };
}
// A task as the list shows it once it is back in Done.
function withoutArchiveMark(task) {
  const rest = { ...task };
  delete rest.archived_at;
  delete rest.archived_by;
  return rest;
}
// The sample scene's archived tasks, which the fixture pages through instead of the backend.
let fixtureArchived = [];

// Archive all and Archive: the tasks leave Done at once and count under Archived tasks, and
// the request goes in the background. Nothing is deleted. Tasks the backend didn't archive
// (one started again meanwhile) come back with the next read; a refusal says why.
export function archiveRemTasks(tasks) {
  const fresh = tasks.filter(task => task?.id && !archiving.has(task.id));
  if (!fresh.length) return Promise.resolve(false);
  if (state.resetting) return Promise.resolve(null);
  if (state.status !== "ready" && !state.fixture) { tellSidePane("Rem's task service isn't connected, so nothing changed."); return Promise.resolve(null); }
  const ids = fresh.map(task => task.id);
  if (state.fixture) {
    const now = new Date().toISOString();
    fixtureArchived = [...fresh.map(task => ({ ...task, archived_at: now, archived_by: "user" })), ...fixtureArchived];
    set(current => ({ ...current, tasks: current.tasks.filter(task => !ids.includes(task.id)), archived: { ...current.archived, counts: addCounts(current.archived.counts, fresh, 1), undo: { ids } } }));
    if (state.archived.wanted) void loadArchivedTasks(state.archived.rem);
    return Promise.resolve(true);
  }
  for (const id of ids) archiving.set(id, "sending");
  set(current => ({ ...current, tasks: withArchiving(current.tasks), archived: { ...current.archived, counts: addCounts(current.archived.counts, fresh, 1), undo: null } }));
  const generation = historyGeneration;
  return (async () => {
    try {
      const result = await request("/tasks/archive", { method: "POST", body: { request_id: requestId("task-archive"), task_ids: ids } });
      if (generation !== historyGeneration) return null;
      const done = new Set(Array.isArray(result?.archived) ? result.archived : ids);
      for (const id of ids) if (archiving.has(id)) { if (done.has(id)) archiving.set(id, "sent"); else archiving.delete(id); }
      set(current => ({ ...current, archived: { ...current.archived, undo: done.size ? { ids: ids.filter(id => done.has(id)) } : null } }));
      // A task left in Done comes back with a full read of the list.
      if (done.size < ids.length) versions.tasks = "";
      void refreshRemHome();
      return true;
    } catch (error) {
      if (generation !== historyGeneration) return null;
      for (const id of ids) archiving.delete(id);
      versions.tasks = "";
      tellSidePane(`Couldn't archive ${ids.length === 1 ? "that task" : "those tasks"}. ${error.message}`);
      void refreshRemHome();
      return null;
    }
  })();
}

// Move back to Done, and Undo after Archive all: clears the tasks' archive mark. A task that
// finished more than a week ago stays in Archived tasks.
export async function restoreRemTasks(ids) {
  const wanted = (ids || []).filter(Boolean);
  if (!wanted.length) return false;
  if (state.status !== "ready" && !state.fixture) { tellSidePane("Rem's task service isn't connected, so nothing changed."); return null; }
  const leaving = state.archived.items.filter(task => wanted.includes(task.id));
  set(current => ({ ...current, archived: { ...current.archived, items: current.archived.items.filter(task => !wanted.includes(task.id)), undo: null } }));
  if (state.fixture) {
    const back = fixtureArchived.filter(task => wanted.includes(task.id) && task.archived_by === "user");
    fixtureArchived = fixtureArchived.filter(task => !back.includes(task));
    set(current => ({ ...current, tasks: [...back.map(withoutArchiveMark), ...current.tasks], archived: { ...current.archived, counts: addCounts(current.archived.counts, back, -1) } }));
    if (state.archived.wanted) void loadArchivedTasks(state.archived.rem);
    return true;
  }
  for (const id of wanted) archiving.delete(id);
  let moved = true;
  try {
    await request("/tasks/archive", { method: "POST", body: { request_id: requestId("task-restore"), task_ids: wanted, archived: false } });
  } catch (error) {
    moved = null;
    tellSidePane(`Couldn't move ${wanted.length === 1 ? "that task" : "those tasks"} back to Done. ${error.message}`);
    if (leaving.length) set(current => ({ ...current, archived: { ...current.archived, items: [...leaving, ...current.archived.items.filter(task => !wanted.includes(task.id))] } }));
  }
  versions.tasks = "";
  await refreshRemHome();
  if (state.archived.wanted) void loadArchivedTasks(state.archived.rem);
  return moved;
}

// Opening Archived tasks, and Show more in it: reads the archived tasks of [rem] (null:
// every Rem's), newest first. With `more` the next page joins those loaded; otherwise as
// many as the user had loaded are read again.
let archivedRead = 0;
export async function loadArchivedTasks(rem = null, { more = false } = {}) {
  const current = state.archived;
  const same = current.rem === rem;
  const offset = more && same ? current.items.length : 0;
  const limit = more && same ? ARCHIVED_PAGE : Math.max(same ? current.wanted : 0, ARCHIVED_PAGE);
  const read = ++archivedRead;
  set(next => ({ ...next, archived: { ...next.archived, rem, wanted: offset + limit, loading: true, error: "", items: same ? next.archived.items : [], tickets: same ? next.archived.tickets : NO_TICKETS } }));
  try {
    const pages = [];
    let total = 0;
    let tickets = {};
    if (state.fixture) {
      const mine = fixtureArchived.filter(task => !rem || remOfTask(task) === rem);
      pages.push(...mine.slice(offset, offset + limit));
      total = mine.length;
    } else {
      // At most 200 a request, as the backend pages them.
      for (let at = offset; at < offset + limit;) {
        const size = Math.min(200, offset + limit - at);
        const query = `archived=1&offset=${at}&limit=${size}${rem ? `&rem_id=${encodeURIComponent(rem)}` : ""}`;
        const page = await request(`/tasks?${query}`);
        pages.push(...(page.tasks ?? []));
        total = Number(page.total) || 0;
        tickets = { ...tickets, ...(page.tickets || {}) };
        if ((page.tasks ?? []).length < size) break;
        at += size;
      }
    }
    if (read !== archivedRead) return;
    set(next => ({ ...next, archived: { ...next.archived, items: offset ? [...next.archived.items.slice(0, offset), ...pages] : pages, total, loading: false, tickets: offset ? { ...next.archived.tickets, ...tickets } : sameTickets(tickets, next.archived.tickets) } }));
  } catch (error) {
    if (read !== archivedRead) return;
    set(next => ({ ...next, archived: { ...next.archived, loading: false, error: `Couldn't load archived tasks. ${error.message}` } }));
  }
}

// Closing Archived tasks forgets what it loaded, so the list holds no archived task while
// the group is shut. Undo stays.
export function closeArchivedTasks() {
  ++archivedRead;
  set(current => ({ ...current, archived: { ...NO_ARCHIVED, counts: current.archived.counts, undo: current.archived.undo } }));
}

// Undo after Archive all goes after a while, or once used.
export function forgetArchiveUndo() {
  if (state.archived.undo) set(current => ({ ...current, archived: { ...current.archived, undo: null } }));
}

export function deleteRemTask(task) {
  if (state.fixture) { set(current => ({ ...current, tasks: current.tasks.filter(item => item.id !== task.id) })); return Promise.resolve(true); }
  return command(() => request(`/tasks/${encodeURIComponent(task.id)}?request_id=${encodeURIComponent(requestId("task-delete"))}`, { method: "DELETE" }), "Couldn't delete the task.");
}

// A full reset removes the authoritative records and the renderer's durable
// mirrors. It never archives deleted history or leaves it available for recall.
export async function clearRemHistory() {
  if (state.resetting || !state.conversation) return false;
  const conversationId = state.conversation.id;
  ++historyGeneration;
  set({ resetting: true, loadingEarlier: false, notice: "" });
  try {
    forgetRemHomeCache();
    const storage = window.localStorage;
    pendingClear ||= JSON.parse(storage.getItem("gofer-flow-rem-reset-pending") || "null") || { payload: { request_id: requestId("rem-reset"), conversation_id: conversationId, confirm: true } };
    storage.setItem("gofer-flow-rem-reset-pending", JSON.stringify(pendingClear));
    const result = pendingClear.result || (state.fixture ? { conversation: { id: requestId("preview"), turn_state: "idle" }, removed_thread_ids: [] }
      : await request("/reset", { method: "POST", body: pendingClear.payload }));
    pendingClear.result = result;
    storage.setItem("gofer-flow-rem-reset-pending", JSON.stringify(pendingClear));
    const index = readThreadIndex(storage);
    const removed = new Set(result.removed_thread_ids || []);
    // A poll still running may have saved threads it hasn't added to the index yet.
    const unindexed = [...pendingIndexEntries].flatMap(entries => [...entries.keys()]).map(id => ({ id }));
    for (const entry of [...index, ...unindexed]) {
      if (readThreadMeta(storage, entry.id)?.managedRunId) removed.add(entry.id);
    }
    const ids = [...removed];
    for (const id of ids) clearedThreads.add(id);
    // The archive queue serializes pending saves before physically forgetting.
    await window.goferDesktop?.rem?.forget?.(ids);
    const repository = conversationRepository();
    for (const id of ids) {
      await repository.remove(id);
      // The meta entry holds the thread's saved versions, so they go with it.
      removeThreadMeta(storage, id);
      mirroredThreads.delete(id);
      threadVersions.delete(id);
      finishedThreadVersions.delete(id);
      savedVersionsLoaded.delete(id);
      runningThreads.delete(id);
      window.dispatchEvent(new CustomEvent("gofer:device-thread-deleted", { detail: { id } }));
    }
    dropIndexEntries(storage, removed);
    configuredContext = "";
    versions = { conversation: "", tasks: "", decisions: "" };
    serverWindow = []; serverWindowExtras = []; pageExtras = []; threadTickets = NO_TICKETS; serverThreads = [];
    contextPending = Promise.resolve();
    pendingClear = null;
    storage.removeItem("gofer-flow-rem-reset-pending");
    set({ ...initialState(), status: "ready", fixture: state.fixture, conversation: result.conversation, composerRequest: { text: "", replyTo: null, id: ++sequence } });
    void syncContext();
    return true;
  } catch (error) {
    // Polling stays paused only while a confirmed reset still needs local
    // cleanup. If the server refused, the next attempt starts over; if it was
    // unreachable, the next attempt resends the same request.
    if (!pendingClear?.result) {
      if (error.status >= 400 && error.status < 500) window.localStorage.removeItem("gofer-flow-rem-reset-pending");
      pendingClear = null;
    }
    set({ resetting: false });
    notify(`Couldn't finish clearing Rem. ${error.message}`);
    return false;
  }
}

// Worker threads open in the Rem pane. Fixture thread IDs are not real threads.
export async function openRemThread(threadId) {
  if (!threadId) return;
  if (state.fixture) { notify("Preview threads aren't real, so there's nothing to open."); return; }
  try { await syncRemThread(threadId); }
  catch (error) { notify(`Couldn't open the thread. ${error.message}`); return; }
  window.dispatchEvent(new CustomEvent("gofer:rem-open-thread", { detail: { threadId } }));
}

export function resetRemHomeStore() { ++historyGeneration; resetTypingNote(); serverObjectives = NO_OBJECTIVES; for (const entry of pendingObjectives.splice(0)) entry.settle(null); sendingObjectives = null; dismissing.clear(); archiving.clear(); archivedRead++; fixtureArchived = []; taskEdits.clear(); takingBack.clear(); cancelRemHomeCacheSave(); contextRunning = 0; readingNow = null; stopPolling?.(); stopPolling = null; state = initialState(); configuredContext = ""; versions = { conversation: "", tasks: "", decisions: "" }; serverEarlier = 0; serverWindow = []; serverWindowExtras = []; pageExtras = []; threadTickets = NO_TICKETS; serverThreads = []; threadVersions.clear(); savedVersionsLoaded.clear(); mirroredThreads.clear(); finishedThreadVersions.clear(); runningThreads.clear(); clearedThreads.clear(); pendingClear = null; loadedObjectives = OBJECTIVES_PAGE; loadingObjectives = null; loadedProjectObjectives.clear(); loadingProjectObjectives.clear(); emit(); }
// Explicit fixtures for tests, the visual harness and development previews.
// Production never seeds sample tasks or messages.
export async function loadRemHomeFixture(scene = "busy") {
  stopPolling?.();
  stopPolling = null;
  versions = { conversation: "", tasks: "", decisions: "" };
  serverWindow = []; serverWindowExtras = []; pageExtras = []; threadTickets = NO_TICKETS; serverThreads = [];
  const sample = await import("./remHomeSample.js");
  const { archivedTasks = [], ...shown } = sample.remHomeScene(scene);
  fixtureArchived = archivedTasks;
  set({ ...initialState(), status: "ready", fixture: true, decisionsLoaded: true, ...shown, archived: { ...NO_ARCHIVED, counts: addCounts({}, archivedTasks, 1) } });
}

// The window opens on the chat as it was last time, before the first read or the context
// upload has answered.
restoreRemHomeCache();
