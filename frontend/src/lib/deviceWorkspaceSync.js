import { mergeDeviceMessages, phoneSettings } from "./deviceMessages.js";
import { reportThemeContext } from "./reportThemes.js";
import { apiUrl } from "./api.js";
import { inspectThreadScopes, organizeThreads, threadIndexEntry } from "./threadActivity.js";
import { conversationRepository } from "./conversationRepository.js";
import { phoneLocks } from "./phoneLocks.js";
import { forkedCopy } from "./forkThread.js";
import { putIndexEntries, readThreadIndex, readThreadMeta, writeThreadMeta } from "./threadStorage.js";
import { andList } from "./listText.js";

const read = (storage, key, fallback) => { try { return JSON.parse(storage.getItem(key)) || fallback; } catch { return fallback; } };

// Phone updates append stable message IDs. Desktop edits made during a poll win
// over the older mirror; only an explicit phone setting change replaces settings.
export function reconcileDesktopThread(local, remote) {
  if (!local) return remote.metadata;
  const base = remote.base_metadata || remote.metadata;
  const fields = ["provider", "model", "effort", "projectRoot", "projectName", "scopeMode", "permissionsByProvider", "accountsByProvider", "resources"];
  const unchanged = fields.every(key => JSON.stringify(local[key]) === JSON.stringify(base[key]));
  let result = remote.context_modified && unchanged
    ? { ...local, ...Object.fromEntries(fields.filter(key => key in remote.metadata).map(key => [key, remote.metadata[key]])) }
    : local;
  // Placement and read state reconcile separately: reading on the phone must not
  // undo a desktop pin, and a desktop read must not be undone by the phone.
  for (const organization of [["pinned", "archived", "updatedAt"], ["unread", "readAt"]]) {
    if (remote.organization_modified && organization.every(key => JSON.stringify(local[key]) === JSON.stringify(base[key]))) {
      result = { ...result, ...Object.fromEntries(organization.filter(key => key in remote.metadata).map(key => [key, remote.metadata[key]])) };
    }
  }
  if (remote.title_modified && local.title === base.title) result = { ...result, title: remote.metadata.title };
  return result;
}

// Re-exported for existing callers; App loads only deviceMessages.js eagerly.
export { applyPhoneSettings, mergeDeviceMessages, orderDeviceMessages, phoneSettings } from "./deviceMessages.js";
// A Rem task thread changes on nearly every poll while its worker runs, and each
// exchange sends its whole transcript, which the backend decrypts, stores and
// returns. The phone shows live task progress from Rem itself, so while a task
// thread keeps running in the same place, its shared copy is refreshed at most
// this often. Starting, finishing and moving between groups go at once.
export const RUNNING_TASK_RESEND_MS = 30_000;
// A thread the desktop refuses to share, such as one too long for the phone, is
// retried when it changes or after this long. It used to be retried every 5
// seconds, and it stopped every thread after it.
export const REFUSED_THREAD_RETRY_MS = 10 * 60_000;
// A full phone makes room for a thread by taking out older ones: archived threads
// first, then the least recently updated. It refuses a thread only when every thread
// it could take out is newer, so after a refusal, threads no newer than the refused
// one wait this long unless they don't grow. Retrying each thread on its own made
// about 150 refusals after every restart.
const FULL_PHONE_RETRY_MS = REFUSED_THREAD_RETRY_MS;
const PHONE_FULL = "workspace_history_quota";
// One thread's own limit on the phone, as the desktop backend counts it
// (gofer/devices/workspace.py). A thread over it isn't sent at all.
const TOO_LONG = "workspace_thread_too_large";
export const THREAD_MAX_MESSAGES = 10_000;
export const THREAD_MAX_BYTES = 8 * 1024 * 1024;
const TOO_LONG_MESSAGE = "A thread is too long to share with the phone (8 MB or 10,000 messages per thread). It stays off the phone; the others keep syncing.";
// The UTF-8 size of Python's json.dumps(value): ", " and ": " between items, and
// every character outside printable ASCII written as \uXXXX, so each byte is ASCII.
function pythonJsonBytes(value) {
  if (value === null) return 4;
  if (typeof value === "string") {
    let size = 2;
    for (let i = 0; i < value.length; i += 1) {
      const code = value.charCodeAt(i);
      if (code === 0x22 || code === 0x5c || code === 0x0a || code === 0x0d || code === 0x09 || code === 0x08 || code === 0x0c) size += 2;
      else size += code >= 0x20 && code <= 0x7e ? 1 : 6;
    }
    return size;
  }
  if (Array.isArray(value)) {
    return value.reduce((size, item) => size + pythonJsonBytes(item === undefined || typeof item === "function" ? null : item), 2 + Math.max(0, value.length - 1) * 2);
  }
  if (typeof value === "object") {
    const entries = Object.entries(value).filter(([, item]) => item !== undefined && typeof item !== "function");
    return entries.reduce((size, [key, item]) => size + pythonJsonBytes(key) + 2 + pythonJsonBytes(item), 2 + Math.max(0, entries.length - 1) * 2);
  }
  return String(JSON.stringify(value)).length;
}
// Whether a thread's messages are past what the phone takes for one thread.
export function threadTooLong(messages) {
  if (messages.length > THREAD_MAX_MESSAGES) return true;
  let size = 2 + Math.max(0, messages.length - 1) * 2;
  for (const message of messages) {
    size += pythonJsonBytes(message);
    if (size > THREAD_MAX_BYTES) return true;
  }
  return false;
}
// A thread's place in the phone's room order, as the desktop backend ranks it.
const roomRank = (group, metadata) => `${group === "archived" ? 0 : 1}${String(metadata.updatedAt || "")}`;
// Settings › Devices shows this while older threads aren't on the phone.
export function phoneRoomNote(count) {
  if (!count) return "";
  return `The phone keeps your newest threads. ${count === 1 ? "1 older thread is" : `${count} older threads are`} on this computer only.`;
}
// Settings › Devices names the threads too long for the phone.
export function tooLongNote(titles) {
  if (!titles.length) return "";
  const named = titles.slice(0, 3).map(title => `“${title}”`);
  const more = titles.length - named.length;
  const list = more ? `${named.join(", ")} and ${more} more ${more === 1 ? "thread" : "threads"}`
    : andList(named);
  const one = titles.length === 1;
  return `${list} ${one ? "is" : "are"} too long to share with the phone (8 MB or 10,000 messages per thread). ${one ? "It stays" : "They stay"} on this computer; other threads keep syncing.`;
}

export function startDeviceWorkspaceSync({ storage = window.localStorage, repository = conversationRepository(), interval = 5000, getContext = () => ({}), deleteThread = null, archiveThread = null, now = Date.now } = {}) {
  const host = window;
  if (!host.goferDesktop?.workspace?.pathGrantForApi) return () => {};
  const emit = (name, detail) => { if (!stopped && host.dispatchEvent) host.dispatchEvent(new CustomEvent(name, { detail })); };
  let stopped = false;
  let timer;
  const controller = new AbortController();
  const sent = new Map();
  // When each thread was last sent, and whether it was running and in which group.
  const sentState = new Map();
  const peers = new Map();
  const runningByThread = new Map();
  // Threads the desktop refused to share: the fingerprint refused, when, and why.
  const refused = new Map();
  // Phones whose history was full: when the desktop last heard so, the reason, and the
  // newest place in the room order that was refused.
  const full = new Map();
  // Threads that aren't on a phone because newer threads filled it, by peer and thread.
  const offPhone = new Set();
  // The size of what was last sent for each thread, so a full phone still gets
  // changes that don't grow a thread, such as pinning or reading it.
  const sentSize = new Map();
  // Rem home reports when its task threads run. Without this, a running task
  // thread past the Read limit would reach the phone as archived.
  const runningTaskThreads = new Set();
  const taskThreadSync = ({ detail }) => {
    if (!detail?.metadata?.managedRunId || typeof detail.running !== "boolean") return;
    if (detail.running) runningTaskThreads.add(detail.metadata.id);
    else runningTaskThreads.delete(detail.metadata.id);
  };
  host.addEventListener?.("gofer:device-thread-sync", taskThreadSync);
  let appliedSettings = [];
  // Pages phones sent to this window's browser: opened ones are acknowledged on the
  // next exchange, and remembered so a repeated offer never opens a second tab.
  let openedPages = [];
  const openedPageIds = new Set();
  async function action(body) {
    const response = await fetch(apiUrl("/devices"), { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body), signal: controller.signal });
    const result = await response.json();
    if (!response.ok) {
      const error = new Error(result.error || "Desktop thread sync failed.");
      error.status = response.status;
      error.code = result.code;
      throw error;
    }
    return result;
  }
  async function openProjects() {
    const index = readThreadIndex(storage);
    const desktop = getContext();
    const settings = desktop.settings || {};
    const memory = settings.memory || {};
    const assistant = settings.assistant || {};
    const workspace = host.goferDesktop.workspace;
    const roots = [...new Set([...(desktop.roots || []), ...index.map(entry => (readThreadMeta(storage, entry.id) || entry).projectRoot)].filter(Boolean))];
    const labels = read(storage, "gofer.projectLabels", {});
    const projects = [];
    for (const root of roots.slice(0, 100)) {
      if (workspace.getPathInfo && !(await workspace.getPathInfo(root))?.isDirectory) continue;
      await workspace.trustProjectRoot?.(root);
      projects.push({ root, name: labels[root] || root.split(/[\\/]/).pop(), grantId: workspace.pathGrantForApi(root) });
    }
    if (memory.secondBrainEnabled) await workspace.trustProjectRoot?.(memory.secondBrainRoot);
    return { index, desktop, settings, memory, assistant, workspace, projects };
  }
  // Writes the imported threads' index entries in one go, from their meta entries as they
  // are now: the chat pane may have marked one read meanwhile, and a deleted one stays out.
  function indexImported(ids) {
    putIndexEntries(storage, [...ids].flatMap(id => {
      const metadata = readThreadMeta(storage, id);
      return metadata ? [threadIndexEntry({ ...metadata, id })] : [];
    }));
  }
  // `imported` collects the thread's id so a poll updates the index once after its
  // loop; without it the index entry is written at once.
  async function importThread(remote, imported = null) {
    if (!remote.metadata || remote.revoked) return;
    const id = remote.metadata.id;
    const local = readThreadMeta(storage, id);
    let metadata = reconcileDesktopThread(local, remote);
    // Rem home runs task threads and reports their state. The phone mirror
    // never runs them, so its "not running" would flip them to unread.
    const running = metadata.managedRunId ? undefined : remote.running;
    const current = await repository.all(id);
    const byId = new Map(current.map(m => [String(m.id), m]));
    // A phone edit replaced the thread from this message: it and every later one go.
    const cut = remote.replace_from == null ? -1 : current.findIndex(m => String(m.id) === String(remote.replace_from));
    // A fork made on the phone keeps this window's own copy of each message it has in
    // the parent, with source cards and banners the shared copy never carries.
    const parentId = !local && remote.mobile_created && metadata.forkedFromThreadId;
    const parent = parentId ? new Map((await repository.all(parentId)).map(m => [String(m.id), m])) : null;
    const incoming = parent ? remote.messages.map(m => parent.has(String(m.id)) ? forkedCopy(parent.get(String(m.id))) : m) : remote.messages;
    const merged = mergeDeviceMessages(cut >= 0 ? current.slice(0, cut) : current, incoming);
    const additions = merged.filter(m => JSON.stringify(m) !== JSON.stringify(byId.get(String(m.id))));
    if (additions.length || cut >= 0) {
      await repository.save(id, merged, current, current);
    }
    const submitted = additions.some(m => m.role === "user" && !byId.has(String(m.id)));
    const completed = running === false && (runningByThread.get(id) === true
      || additions.some(m => m.kind === "final" || m.kind === "error" || (m.kind === "turn-summary" && m.completedAt)));
    if (typeof running === "boolean") runningByThread.set(id, running);
    // A turn sent or finished from another device is new activity, which brings
    // an archived thread back. The window marks a finished turn unread.
    if (submitted || completed) {
      metadata = { ...metadata, archived: false, updatedAt: new Date().toISOString() };
    }
    if (JSON.stringify(metadata) !== JSON.stringify(local) || additions.length || cut >= 0 || typeof running === "boolean") {
      writeThreadMeta(storage, id, metadata);
      if (imported) imported.add(id);
      else putIndexEntries(storage, [threadIndexEntry(metadata)]);
      emit("gofer:device-thread-sync", { metadata, messages: additions, running, activeTurn: remote.active_turn, completed,
        ...(cut >= 0 ? { replaceFrom: String(remote.replace_from) } : {}) });
    }
    // The conversation archive keeps the edit's removed messages as journal records,
    // and a fork gets its own copy.
    if ((cut >= 0 || parent) && archiveThread) await archiveThread(id, () => repository.all(id));
  }
  // The status only shows while Settings is open; the log keeps each new problem once.
  // The cause decides what is new, so a changing thread count doesn't log again.
  let reported = "";
  function report(message, { warn = true, cause = message } = {}) {
    emit("gofer:device-sync-status", message);
    if (message && cause !== reported && warn) console.warn(`Phone thread sync: ${message}`);
    reported = cause;
  }
  // Removing a thread frees space, so a full phone gets another try at once.
  async function remove(peer, thread) {
    await action({ action: "workspace_remove", device_id: peer, thread_id: thread });
    // A thread too long for the phone stays refused until it changes.
    if (full.delete(peer)) for (const [key, refusal] of refused) if (key.startsWith(`${peer}:`) && refusal.code !== TOO_LONG) refused.delete(key);
  }
  // The phone took these threads out to make room. This window's copies stay as they
  // are; forgetting what was sent lets each go back once it is newer again.
  function takenOut(peer, ids, { revisions, known, threads }) {
    for (const id of Array.isArray(ids) ? ids : []) {
      const key = `${peer}:${id}`;
      for (const map of [sent, sentSize, sentState, refused]) map.delete(key);
      revisions.delete(id);
      if (threads.has(id)) delete known[threads.get(id)];
      threads.delete(id);
      offPhone.add(key);
    }
  }
  async function tick() {
    // Threads this round left off a full phone, or behind on it, until it has room.
    const waiting = new Set();
    try {
      const response = await fetch(apiUrl("/devices"), { signal: controller.signal, cache: "no-store" });
      if (!response.ok) {
        // 4xx means paired devices are off or not allowed here, which is routine.
        report(`Desktop device status unavailable (HTTP ${response.status})`, { warn: response.status >= 500 });
        return;
      }
      const status = await response.json();
      emit("gofer:phone-locked", phoneLocks(status));
      for (const peer of status.workspace_peers || []) {
        if (!peers.has(peer)) peers.set(peer, { revisions: new Map(), known: {}, threads: new Map() });
        const { revisions, known, threads } = peers.get(peer);
        const snapshot = await action({ action: "workspace_poll", device_id: peer, known });
        takenOut(peer, snapshot.removed_threads, peers.get(peer));
        const imported = new Set();
        try {
          for (const remote of snapshot.threads || []) {
            if (remote.metadata) {
              revisions.set(remote.metadata.id, remote.revision);
              threads.set(remote.metadata.id, remote.thread_id);
            }
            if (remote.delete_requested && remote.metadata) {
              if (!deleteThread) throw new Error("Open the desktop thread view to finish deleting this thread.");
              await importThread(remote, imported);
              await deleteThread(remote.metadata.id, { purge: remote.purge_requested === true });
              await remove(peer, remote.thread_id);
              threads.delete(remote.metadata.id);
              emit("gofer:device-thread-deleted", { id: remote.metadata.id });
              continue;
            }
            const present = remote.metadata && readThreadMeta(storage, remote.metadata.id);
            if (!present && remote.metadata && !remote.mobile_created) {
              await remove(peer, remote.thread_id);
            } else await importThread(remote, imported);
            if (remote.sync_token) known[remote.thread_id] = remote.sync_token;
          }
        } finally {
          indexImported(imported);
        }
        for (const [native, wire] of threads) {
          if (!readThreadMeta(storage, native)) {
            await remove(peer, wire);
            threads.delete(native);
          }
        }
        const { index, settings, memory, assistant, workspace, projects } = await openProjects();
        const stored = index.map(entry => readThreadMeta(storage, entry.id) || entry);
        const scopes = await inspectThreadScopes(stored, workspace);
        const running = new Set([...runningTaskThreads, ...[...runningByThread].filter(([, active]) => active).map(([id]) => id)]);
        const groups = organizeThreads(stored, { running, ...scopes });
        const pinnedIds = new Set(groups.pinned.map(entry => entry.id));
        const archivedIds = new Set(groups.archived.map(entry => entry.id));
        const listed = new Set(index.map(entry => `${peer}:${entry.id}`));
        for (const map of [refused, sentSize, offPhone]) for (const key of map.keys()) if (key.startsWith(`${peer}:`) && !listed.has(key)) map.delete(key);
        for (const entry of index) {
          if (stopped) return;
          const metadata = readThreadMeta(storage, entry.id) || (typeof entry.title === "string" ? entry : null);
          if (!metadata) continue;
          const workflow = {
            remThreads: { projects }, remResources: metadata.resources || assistant.resources || {},
            remReportTheme: reportThemeContext(memory),
            remBrowser: { target: settings.browser?.agentBrowser || "raticode" },
            remSecondBrain: { enabled: memory.secondBrainEnabled === true, root: memory.secondBrainRoot,
              format: memory.secondBrainFormat,
              grantId: workspace.pathGrantForApi(memory.secondBrainRoot) },
          };
          const mobileGroup = pinnedIds.has(entry.id) ? "pinned" : archivedIds.has(entry.id) ? "archived" : "active";
          const sharedMetadata = { ...metadata, mobileGroup };
          const fingerprint = JSON.stringify({ metadata, workflow, mobileGroup, revision: revisions.get(entry.id) });
          const key = `${peer}:${entry.id}`;
          if (sent.get(key) === fingerprint) continue;
          const last = sentState.get(key);
          if (metadata.managedRunId && running.has(entry.id) && last?.running && last.group === mobileGroup
            && now() - last.at < RUNNING_TASK_RESEND_MS) continue;
          // A thread left off for room is on this computer only; one already on the
          // phone that couldn't grow there is behind.
          const noRoom = () => (sentSize.has(key) ? waiting : offPhone).add(key);
          const refusal = refused.get(key);
          // A thread too long for the phone is tried again only once it changes.
          if (refusal?.fingerprint === fingerprint && (refusal.code === TOO_LONG || now() - refusal.at < REFUSED_THREAD_RETRY_MS)) {
            if (refusal.code === PHONE_FULL) noRoom();
            continue;
          }
          const fullPhone = full.get(peer);
          const rank = roomRank(mobileGroup, metadata);
          // Pinned and running threads always fit, since the phone takes others out for them.
          const outranked = fullPhone && now() - fullPhone.at < FULL_PHONE_RETRY_MS
            && mobileGroup !== "pinned" && !running.has(entry.id) && rank <= fullPhone.rank;
          // Without an earlier size there is nothing to compare, and it would be refused.
          if (outranked && !sentSize.has(key)) { noRoom(); continue; }
          const messages = (await repository.all(entry.id)).filter(m => ["user", "assistant", "system"].includes(m.role)).map(m => ({ id: String(m.id), role: m.role, body: m.body, ...Object.fromEntries(["kind", "groupId", "trace", "running", "startedAt", "completedAt", "durationMs", "attachments"].filter(key => m[key] != null).map(key => [key, m[key]])) }));
          const title = typeof metadata.title === "string" && metadata.title.trim() ? metadata.title.trim() : "Untitled thread";
          if (threadTooLong(messages)) {
            refused.set(key, { fingerprint, at: now(), message: TOO_LONG_MESSAGE, code: TOO_LONG, title });
            continue;
          }
          const size = JSON.stringify({ metadata: sharedMetadata, workflow, messages }).length;
          if (outranked && size > sentSize.get(key)) { waiting.add(key); continue; }
          let result;
          try {
            result = await action({ action: "workspace_exchange", device_id: peer, metadata: sharedMetadata, workflow, messages,
              revision: revisions.get(entry.id), grantId: window.goferDesktop?.workspace?.pathGrantForApi?.(metadata.projectRoot),
              running_threads: [...running] });
          } catch (error) {
            // The desktop refused this thread (HTTP 400). Skip it and keep syncing
            // the rest; network and server failures still stop this round.
            if (error?.status !== 400) throw error;
            refused.set(key, { fingerprint, at: now(), message: error.message, code: error.code, title });
            if (error.code === PHONE_FULL) {
              const before = fullPhone && now() - fullPhone.at < FULL_PHONE_RETRY_MS ? fullPhone.rank : "";
              full.set(peer, { at: now(), message: error.message, rank: rank > before ? rank : before });
              noRoom();
            }
            continue;
          }
          refused.delete(key);
          offPhone.delete(key);
          takenOut(peer, result.removed_threads, peers.get(peer));
          sentSize.set(key, size);
          await importThread(result);
          revisions.set(entry.id, result.revision);
          sent.set(key, JSON.stringify({ metadata: readThreadMeta(storage, entry.id) || metadata, workflow, mobileGroup, revision: result.revision }));
          sentState.set(key, { at: now(), running: running.has(entry.id), group: mobileGroup });
        }
      }
      // Paired desktops this one can run threads on, for the composer's Run on menu.
      emit("gofer:device-machines", (status.peers || [])
        .filter(peer => peer.role === "desktop" && peer.state === "active")
        .map(peer => ({ id: peer.device_id, name: peer.name || "Paired desktop" })));
      // Desktops allowed to run threads here see this computer's open projects.
      if ((status.thread_host_peers || []).length) {
        const { syncThreadHosting } = await import("./deviceThreadHosting.js");
        await syncThreadHosting(status.thread_host_peers, await openProjects(), action, sent);
      }
      if ((status.desktop_control_peers || []).length) {
        const desktop = getContext();
        if (desktop.settings) {
          const { changes = [] } = await action({ action: "settings_exchange", settings: phoneSettings(desktop.settings), applied: appliedSettings });
          // Applying is idempotent; acknowledge after the window saved the change.
          appliedSettings = [];
          if (changes.length && desktop.updateSettings) {
            desktop.updateSettings(changes);
            appliedSettings = changes.map(change => change.id);
          }
        }
        if (desktop.browser) {
          const { opens = [] } = await action({ action: "browser_exchange", tabs: desktop.browser.tabs(), search_url: desktop.browser.searchUrl || "", engine: desktop.browser.engine || "raticode", opened: openedPages });
          openedPages = [];
          for (const page of opens) {
            if (typeof page?.id !== "string" || typeof page.url !== "string") continue;
            if (!openedPageIds.has(page.id)) {
              openedPageIds.add(page.id);
              if (openedPageIds.size > 200) openedPageIds.delete(openedPageIds.values().next().value);
              desktop.browser.open(page.url);
            }
            openedPages.push(page.id);
          }
        }
      }
      // Threads off the phone for room aren't a problem, so they get a note of their own.
      emit("gofer:device-phone-room", phoneRoomNote(new Set([...offPhone].map(key => key.slice(key.indexOf(":") + 1))).size));
      // So are threads too long for the phone, which stay here until they change.
      const tooLong = new Map([...refused].filter(([, refusal]) => refusal.code === TOO_LONG).map(([key, refusal]) => [key.slice(key.indexOf(":") + 1), refusal.title]));
      emit("gofer:device-thread-too-long", tooLongNote([...tooLong.values()]));
      const problems = [...refused].filter(([key, refusal]) => refusal.code !== PHONE_FULL && refusal.code !== TOO_LONG && !offPhone.has(key));
      const behind = new Set([...problems.map(([key]) => key), ...waiting]).size;
      const fullReason = [...full.values()].find(entry => now() - entry.at < FULL_PHONE_RETRY_MS)?.message || [...waiting].map(key => refused.get(key)?.message).find(Boolean);
      const reason = (waiting.size && fullReason) || problems[0]?.[1].message;
      report(behind
        ? `${reason} ${behind === 1 ? "1 thread isn't" : `${behind} threads aren't`} up to date on the phone.`
        : "", { cause: behind ? reason : "" });
    } catch (error) {
      if (stopped || error?.name === "AbortError") return;
      report(error.message);
    } finally { if (!stopped) timer = setTimeout(tick, interval); }
  }
  tick();
  return () => { stopped = true; clearTimeout(timer); controller.abort(); host.removeEventListener?.("gofer:device-thread-sync", taskThreadSync); };
}
