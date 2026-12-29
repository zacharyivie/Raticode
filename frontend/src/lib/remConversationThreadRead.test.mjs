// An older conversation thread in the Conversations pane is read by its first message's ID
// (GET /api/rem/conversation-threads/{id}), not by paging Rem's chat back to it.
import test from "node:test";
import assert from "node:assert/strict";
import { beforeReply, conversationThreadMessages, needsThreadLoad, threadPreviewMessage } from "./remConversations.js";

const at = "2026-11-01T09:00:00+00:00";
const message = (id, extra = {}) => ({ id, role: "assistant", body: `Message ${id}`, created_at: at, ...extra });

function fakeBackend() {
  const calls = [];
  const reply = (status, payload) => new Response(JSON.stringify(payload), { status, headers: { "Content-Type": "application/json" } });
  const fetch = async url => {
    const [path] = String(url).split("?");
    calls.push(path);
    if (path === "/api/rem/conversation") {
      return reply(200, { conversation: { id: "rem" }, messages: [message("m200"), message("m201")], earlier: 200, version: "c1" });
    }
    if (path === "/api/rem/conversation-threads/m2") {
      return reply(200, {
        messages: [message("m2", { role: "user", body: "Fix REM-7" }), message("m7", { reply_root: "m2" }), message("m40", { reply_root: "m2" })],
        tickets: { "REM-7": { key: "REM-7", title: "A ticket" } },
      });
    }
    if (path === "/api/rem/conversation-threads/gone") return reply(404, { error: "That part of Rem's chat is no longer stored." });
    if (path === "/api/rem/tasks") return reply(200, { tasks: [], version: "t1" });
    return reply(200, {});
  };
  return { calls, fetch };
}

async function withStore(run) {
  const previousWindow = globalThis.window;
  const previousFetch = globalThis.fetch;
  const host = new EventTarget();
  const data = new Map();
  host.localStorage = { getItem: key => data.get(key) ?? null, setItem: (key, value) => data.set(key, String(value)), removeItem: key => data.delete(key) };
  globalThis.window = host;
  const backend = fakeBackend();
  globalThis.fetch = backend.fetch;
  const store = await import("./remHomeStore.js");
  store.resetRemHomeStore();
  try {
    await run(store, backend);
  } finally {
    store.resetRemHomeStore();
    globalThis.window = previousWindow;
    globalThis.fetch = previousFetch;
  }
}

test("a pending conversation thread read leaves a newer reply unread across polls", async () => {
  await withStore(async (store, backend) => {
    const pending = Promise.withResolvers();
    let seq = 9;
    let sent;
    globalThis.fetch = (url, options) => {
      if (url === "/api/rem/conversation") return Response.json({
        conversation: { id: "rem" }, messages: [], conversation_threads: [{ id: "ask", seq, unread: true }],
      });
      if (url === "/api/rem/conversation-threads/ask") {
        sent = JSON.parse(options.body);
        return pending.promise;
      }
      return backend.fetch(url, options);
    };
    const thread = () => store.getState().conversationThreads[0];
    await store.refreshRemHome();
    const request = store.changeConversationThread(thread(), { read: true });
    try {
      assert.equal(thread().unread, false);
      seq++;
      await store.refreshRemHome();
      assert.deepEqual(sent, { read: true, read_seq: 9 });
      assert.deepEqual(thread(), { id: "ask", seq: 10, unread: true });
    } finally {
      pending.resolve(Response.json({}));
      await request;
    }
    assert.equal(thread().unread, true);
  });
});

test("Mark all read on an older backend sends individual displayed sequences and refreshes once", async () => {
  await withStore(async (store, backend) => {
    const threads = [{ id: "first", seq: 8, unread: true }, { id: "last", seq: 9, unread: true }];
    const sent = [];
    let polls = 0;
    globalThis.fetch = (url, options) => {
      if (url === "/api/rem/conversation") {
        polls++;
        return Response.json({ messages: [], conversation_threads: threads });
      }
      if (url === "/api/rem/conversation-threads") return Response.json({ error: "Unknown Rem endpoint" }, { status: 404 });
      if (url.startsWith("/api/rem/conversation-threads/")) {
        sent.push([url, JSON.parse(options.body)]);
        return Response.json({});
      }
      return backend.fetch(url, options);
    };
    await store.refreshRemHome();
    polls = 0;
    await store.markConversationThreadsRead(store.getState().conversationThreads);
    assert.deepEqual(sent, [
      ["/api/rem/conversation-threads/first", { read: true, read_seq: 8 }],
      ["/api/rem/conversation-threads/last", { read: true, read_seq: 9 }],
    ]);
    assert.equal(polls, 1);
  });
});

test("a delayed batch keeps the polled conversation list and pinned read mark on screen and in the cache", async () => {
  await withStore(async (store, backend) => {
    const pending = Promise.withResolvers();
    const selected = Array.from({ length: 60 }, (_, i) => ({ id: `thread-${i}`, seq: 61 - i, unread: true, for_you: true }));
    const pinned = { id: "pinned", seq: 1, pinned: true, unread: true };
    let listed = [...selected, pinned];
    let batches = 0;
    globalThis.fetch = (url, options) => {
      if (url === "/api/rem/conversation") return Response.json({
        conversation: { id: "rem" }, messages: [], conversation_threads: listed,
      });
      if (url === "/api/rem/conversation-threads") {
        batches++;
        return pending.promise;
      }
      return backend.fetch(url, options);
    };
    await store.refreshRemHome();
    const request = store.markConversationThreadsRead(selected);
    // A new thread displaces the oldest. Reading the pin elsewhere doesn't change its sequence.
    const newest = { id: "new", seq: 62, unread: true };
    const kept = selected.slice(0, -1);
    const readPin = { ...pinned, unread: false };
    listed = [newest, ...kept, readPin];
    await store.refreshRemHome();
    const marked = selected.map(t => ({ ...t, unread: false, for_you: false }));
    pending.resolve(Response.json({ conversation_threads: [...marked, pinned] }));
    await request;
    assert.equal(batches, 1);
    const expected = [newest, ...marked.slice(0, -1), readPin];
    assert.deepEqual(store.getState().conversationThreads, expected);
    assert.ok(store.saveRemHomeCache());
    store.resetRemHomeStore();
    assert.ok(store.restoreRemHomeCache());
    assert.deepEqual(store.getState().conversationThreads, expected);
  });
});

test("a delayed batch shows and caches a reply newer than the intervening poll", async () => {
  await withStore(async (store, backend) => {
    const pending = Promise.withResolvers();
    let listed = { id: "ask", seq: 8, unread: true, for_you: true };
    let sent;
    globalThis.fetch = (url, options) => {
      if (url === "/api/rem/conversation") return Response.json({
        conversation: { id: "rem" }, messages: [], conversation_threads: [listed],
      });
      if (url === "/api/rem/conversation-threads") {
        sent = JSON.parse(options.body);
        return pending.promise;
      }
      return backend.fetch(url, options);
    };
    await store.refreshRemHome();
    const request = store.markConversationThreadsRead(store.getState().conversationThreads);
    listed = { id: "ask", seq: 9, unread: false, for_you: false };
    await store.refreshRemHome();
    assert.deepEqual(store.getState().conversationThreads, [listed]);
    const newest = { id: "ask", seq: 10, unread: true, for_you: true };
    pending.resolve(Response.json({ conversation_threads: [newest] }));
    await request;
    assert.deepEqual(sent, { reads: [{ root_id: "ask", read_seq: 8 }] });
    assert.deepEqual(store.getState().conversationThreads, [newest]);
    assert.ok(store.saveRemHomeCache());
    store.resetRemHomeStore();
    assert.ok(store.restoreRemHomeCache());
    assert.deepEqual(store.getState().conversationThreads, [newest]);
  });
});

test("a batch read keeps newer replies from a poll and rolls back a refused batch without retrying", async () => {
  await withStore(async (store, backend) => {
    const pending = Promise.withResolvers();
    const thread = () => store.getState().conversationThreads[0];
    let seq = 8;
    globalThis.fetch = (url, options) => {
      if (url === "/api/rem/conversation") return Response.json({ messages: [], conversation_threads: [{ id: "first", seq, unread: true }] });
      if (url === "/api/rem/conversation-threads") return seq === 8 ? pending.promise : Response.json({ error: "Invalid batch" }, { status: 400 });
      return backend.fetch(url, options);
    };
    await store.refreshRemHome();
    const request = store.markConversationThreadsRead([thread()]);
    assert.equal(thread().unread, false);
    seq++;
    await store.refreshRemHome();
    assert.equal(thread().unread, true);
    pending.resolve(Response.json({ conversation_threads: [{ id: "first", seq: 8, unread: false }] }));
    await request;
    assert.deepEqual(thread(), { id: "first", seq: 9, unread: true });
    await store.markConversationThreadsRead([thread()]);
    assert.equal(thread().unread, true);
    assert.match(store.getState().sideNotice, /Invalid batch/);
    assert.ok(!backend.calls.includes("/api/rem/conversation-threads/first"));
  });
});

test("an older conversation thread is read by its ID and stays whole across polls", async () => {
  await withStore(async (store, backend) => {
    await store.refreshRemHome();
    let state = store.getState();
    assert.equal(needsThreadLoad("m2", state.messages, state.replyExtras), true);

    assert.equal(await store.loadConversationThread("m2"), true);
    state = store.getState();
    assert.deepEqual(conversationThreadMessages("m2", state.messages, state.replyExtras).map(item => item.id), ["m2", "m7", "m40"]);
    assert.equal(needsThreadLoad("m2", state.messages, state.replyExtras), false);
    assert.equal(state.olderTickets["REM-7"].title, "A ticket");
    // One request for the thread, and no page of the chat.
    assert.deepEqual(backend.calls.filter(path => path.startsWith("/api/rem/conversation-threads/")), ["/api/rem/conversation-threads/m2"]);
    assert.equal(backend.calls.some(path => path === "/api/rem/history"), false);

    // A later poll keeps the thread and its ticket pills.
    await store.refreshRemHome();
    state = store.getState();
    assert.deepEqual(conversationThreadMessages("m2", state.messages, state.replyExtras).map(item => item.id), ["m2", "m7", "m40"]);
    assert.equal(state.olderTickets["REM-7"].title, "A ticket");
  });
});

test("a conversation thread that is no longer stored fails its read", async () => {
  await withStore(async store => {
    await store.refreshRemHome();
    await assert.rejects(store.loadConversationThread("gone"));
  });
});

test("while a thread loads, its first message shows as the list knows it", () => {
  assert.deepEqual(threadPreviewMessage({ id: "m2", title: "Fix the login page", started_by: "user" }),
    { id: "m2", role: "user", body: "Fix the login page", pending: true, preview: true });
  assert.deepEqual(threadPreviewMessage({ id: "m9", title: "Research done", started_by: "scout" }),
    { id: "m9", role: "assistant", rem_id: "scout", body: "Research done", pending: true, preview: true });
  // A renamed thread's title isn't its first line, so the preview leaves the text out.
  assert.equal(threadPreviewMessage({ id: "m3", title: "My name", renamed: true, started_by: "user" }).body, "");
});

test("a partial conversation fetches earlier replies once in order and keeps them across refreshes", async () => {
  await withStore(async (store, backend) => {
    const thread = { id: "plan", replies: 205, seq: 206 };
    const replies = Array.from({ length: 205 }, (_, i) => message(`r${i + 1}`, {
      reply_root: "plan", reply_seq: i + 2, previous_reply_seq: i ? i + 1 : 0,
    }));
    const root = message("plan", { replies: { ids: replies.slice(5).map(m => m.id) } });
    const ids = messages => messages.map(m => m.id);
    const read = () => {
      const state = store.getState();
      return conversationThreadMessages("plan", state.messages, state.replyExtras);
    };
    let loads = 0;
    globalThis.fetch = async url => {
      if (url === "/api/rem/conversation") return Response.json({
        conversation: { id: "rem" }, messages: replies.slice(5), reply_extras: [root], conversation_threads: [thread],
      });
      if (url === "/api/rem/conversation-threads/plan?before=r6") {
        loads++;
        return Response.json({ messages: [root, ...replies.slice(0, 5)], has_more: false });
      }
      return backend.fetch(url);
    };
    await store.refreshRemHome();
    assert.equal(read().length, 201);
    assert.equal(loads, 0);
    const cursor = beforeReply(thread, read().slice(1));
    assert.equal(cursor, "r6");
    // One older reply already in a chat page doesn't hide the gap.
    assert.equal(beforeReply(thread, [replies[0], ...read().slice(1)]), cursor);
    assert.equal(await store.loadConversationThread("plan", cursor), true);
    assert.equal(beforeReply(thread, read().slice(1)), null);
    assert.deepEqual(ids(read()), ["plan", ...ids(replies)]);
    await store.refreshRemHome();
    assert.deepEqual(ids(read()), ["plan", ...ids(replies)]);
    assert.equal(loads, 1);
    assert.equal(store.getState().messages.length, 200);
  });
});
