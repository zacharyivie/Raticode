import { fetchLastKnown, prefetchLastKnown, readLastKnown } from "./lastKnown.js";
import { readTimeline } from "./remKanban.js";

// A hover over something already held starts no read: opening it refreshes what changes.
function prefetchOnce(key, load, recent) {
  if (readLastKnown(key) === undefined) prefetchLastKnown(key, load, { recent });
}

// For what never changes once written (a commit, a finished reply's thoughts, one version
// of a file): a kept copy is the answer, so only a missing one is read.
function loadKept(key, load, recent) {
  const known = readLastKnown(key, { recent });
  return known !== undefined ? Promise.resolve(known) : fetchLastKnown(key, load, { recent });
}

// Detail panes that load when opened (a ticket's history, a commit's diff, a reply's
// thoughts, a Second Brain original) start their read on hover or keyboard focus, so
// it is usually done by the click, and keep a few recently opened ones so going back
// is instant. Memory only, for this window.
const RECENT_TIMELINES = 40;
// Diffs carry both revisions of every changed file, so only a few are kept.
const RECENT_DIFFS = 6;
const RECENT_THOUGHTS = 40;
const RECENT_ORIGINALS = 4;

const timelineKey = ticket => `ticket.timeline:${ticket.scope}:${ticket.ticket_id}`;

export function lastTicketTimeline(ticket) {
  return readLastKnown(timelineKey(ticket), { recent: RECENT_TIMELINES }) ?? null;
}

// `fresh` after a change (a comment, a status move) that a read under way can't show.
export function loadTicketTimeline(ticket, { fresh = false } = {}) {
  return fetchLastKnown(timelineKey(ticket), () => readTimeline(ticket), { fresh, recent: RECENT_TIMELINES });
}

export function prefetchTicketTimeline(ticket) {
  if (ticket?.ticket_id) prefetchOnce(timelineKey(ticket), () => readTimeline(ticket), RECENT_TIMELINES);
}

// A commit never changes, so its diff is kept by project and hash.
const diffKey = (projectRoot, hash) => `commit.diff:${projectRoot}:${hash}`;

async function readCommitDiff(projectRoot, hash) {
  const payload = await globalThis.window?.goferDesktop?.workspace?.gitRepoAction?.(projectRoot, "commit-diff", { hash });
  if (!payload || payload.error) throw new Error(payload?.error || "Commit diffs require the desktop app.");
  return payload;
}

export function lastCommitDiff(projectRoot, hash) {
  return hash ? readLastKnown(diffKey(projectRoot, hash), { recent: RECENT_DIFFS }) ?? null : null;
}

export function loadCommitDiff(projectRoot, hash) {
  return loadKept(diffKey(projectRoot, hash), () => readCommitDiff(projectRoot, hash), RECENT_DIFFS);
}

export function prefetchCommitDiff(projectRoot, hash) {
  if (projectRoot && hash) prefetchOnce(diffKey(projectRoot, hash), () => readCommitDiff(projectRoot, hash), RECENT_DIFFS);
}

// A finished reply's thoughts never change; `read` is the thread repository's thoughts().
const thoughtsKey = (threadId, lazy) => `thread.thoughts:${threadId}:${lazy.id}`;

export function lastThoughts(threadId, lazy) {
  return readLastKnown(thoughtsKey(threadId, lazy), { recent: RECENT_THOUGHTS });
}

export function loadThoughts(threadId, lazy, read) {
  return loadKept(thoughtsKey(threadId, lazy), () => read(threadId, lazy.ids), RECENT_THOUGHTS);
}

export function prefetchThoughts(threadId, lazy, read) {
  if (threadId && lazy?.id) prefetchOnce(thoughtsKey(threadId, lazy), () => read(threadId, lazy.ids), RECENT_THOUGHTS);
}

// A Second Brain document's original file, by document and version.
const originalKey = doc => `brain.original:${doc.id}:${doc.version}`;

async function readOriginal(doc) {
  const { brainRequest } = await import("./secondBrainApi.js");
  return brainRequest("original", { id: doc.id });
}

export function loadOriginal(doc) {
  return loadKept(originalKey(doc), () => readOriginal(doc), RECENT_ORIGINALS);
}

export function prefetchOriginal(doc) {
  if (doc?.id) prefetchOnce(originalKey(doc), () => readOriginal(doc), RECENT_ORIGINALS);
}
