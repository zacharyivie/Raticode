import assert from "node:assert/strict";
import test from "node:test";

import { lastCommitDiff, lastThoughts, lastTicketTimeline, loadCommitDiff, loadThoughts, loadTicketTimeline, prefetchCommitDiff, prefetchThoughts, prefetchTicketTimeline } from "./detailPrefetch.js";
import { forgetLastKnown } from "./lastKnown.js";

const settle = () => new Promise(resolve => setTimeout(resolve, 0));

function withDesktop(t, gitRepoAction) {
  const previous = globalThis.window;
  globalThis.window = { location: { href: "http://127.0.0.1:5173/" }, goferApiBaseUrl: "http://127.0.0.1:8765/api", goferDesktop: { workspace: { gitRepoAction } } };
  t.after(() => {
    if (previous === undefined) delete globalThis.window;
    else globalThis.window = previous;
    forgetLastKnown("");
  });
}

test("a commit diff read when its menu opens is the one the diff tab shows, with one request", async t => {
  const calls = [];
  withDesktop(t, async (root, action, body) => { calls.push([root, action, body.hash]); return { files: [{ path: "a.txt" }], subject: "Add a" }; });
  assert.equal(lastCommitDiff("/repo", "abc123"), null);
  prefetchCommitDiff("/repo", "abc123");
  const opened = await loadCommitDiff("/repo", "abc123");
  assert.deepEqual(opened.files, [{ path: "a.txt" }]);
  assert.deepEqual(calls, [["/repo", "commit-diff", "abc123"]]);
  // Going back to it shows the kept copy, and hovering again asks for nothing.
  assert.equal(lastCommitDiff("/repo", "abc123"), opened);
  prefetchCommitDiff("/repo", "abc123");
  await settle();
  assert.equal(calls.length, 1);
});

test("only the few most recent commit diffs are kept", async t => {
  withDesktop(t, async (root, action, body) => ({ files: [], hash: body.hash }));
  for (const hash of ["h1", "h2", "h3", "h4", "h5", "h6", "h7"]) await loadCommitDiff("/repo", hash);
  assert.equal(lastCommitDiff("/repo", "h1"), null);
  assert.equal(lastCommitDiff("/repo", "h7").hash, "h7");
  assert.equal(lastCommitDiff("/repo", "h2").hash, "h2");
});

test("a failed commit diff isn't kept, so Retry reads it again", async t => {
  let fail = true;
  withDesktop(t, async () => (fail ? { error: "bad object" } : { files: [] }));
  await assert.rejects(loadCommitDiff("/repo", "bad"), /bad object/);
  assert.equal(lastCommitDiff("/repo", "bad"), null);
  fail = false;
  assert.deepEqual(await loadCommitDiff("/repo", "bad"), { files: [] });
});

test("thoughts read on hover are there when the group opens", async t => {
  withDesktop(t, async () => ({}));
  const reads = [];
  const read = async (threadId, ids) => { reads.push([threadId, ids]); return [{ id: "t1", role: "thought" }]; };
  const lazy = { id: "group-1", ids: ["t1"] };
  prefetchThoughts("thread-1", lazy, read);
  await settle();
  assert.deepEqual(lastThoughts("thread-1", lazy), [{ id: "t1", role: "thought" }]);
  assert.deepEqual(await loadThoughts("thread-1", lazy, read), [{ id: "t1", role: "thought" }]);
  assert.equal(reads.length, 1);
  // Another thread's group with the same id is its own.
  assert.equal(lastThoughts("thread-2", lazy), undefined);
});

test("a ticket's history read on hover opens at once, and a fresh read after a comment replaces it", async t => {
  withDesktop(t, async () => ({}));
  const previousFetch = globalThis.fetch;
  t.after(() => { globalThis.fetch = previousFetch; });
  const bodies = [];
  let comments = [{ id: "c1", body: "first" }];
  globalThis.fetch = async (url, init) => {
    bodies.push([String(url), JSON.parse(init.body)]);
    return new Response(JSON.stringify({ comments }), { status: 200, headers: { "Content-Type": "application/json" } });
  };
  const ticket = { scope: "global", ticket_id: "T-1" };
  assert.equal(lastTicketTimeline(ticket), null);
  prefetchTicketTimeline(ticket);
  await settle();
  await settle();
  assert.deepEqual(lastTicketTimeline(ticket).comments, [{ id: "c1", body: "first" }]);
  assert.match(bodies[0][0], /\/rem\/kanban\/timeline$/);
  assert.deepEqual(bodies[0][1], { ticket_id: "T-1", scope: "global" });
  comments = [...comments, { id: "c2", body: "second" }];
  const fresh = await loadTicketTimeline(ticket, { fresh: true });
  assert.equal(fresh.comments.length, 2);
  assert.equal(lastTicketTimeline(ticket).comments.length, 2);
});
