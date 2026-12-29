// Rem's chat never waits to change the screen. On start it shows the chat as it was last
// time, with the message box open, before the first read or the context upload answers; the
// reads don't wait for the context upload. Take back, Cancel, Send to… and task saves change
// the chat at once without rebuilding the context or waiting for a refresh, and a refusal
// puts things back and says why.
import test from "node:test";
import assert from "node:assert/strict";

const at = "2026-12-09T10:00:00.000Z";
const said = (id, role = "user", extra = {}) => ({ id, request_id: id, role, body: `Message ${id}`, created_at: at, ...extra });
const task = (id, extra = {}) => ({ id, title: `Task ${id}`, type: "errand", revision: 3, state: "enabled", schedule: { kind: "once" }, active_run: null, last_run: null, ...extra });

// A backend the test answers by hand. Reads answer from `server` unless `holdReads` is set;
// then each waits in `reads` until the test answers it. Commands always wait in `commands`.
function fakeBackend() {
  const server = { version: 1, conversation: { id: "conv-1", turn_state: "idle" }, messages: [], waiting: [], earlier: 0, tasks: [] };
  const reads = [];
  const commands = [];
  const posts = [];
  let holdReads = false;
  const reply = (status, payload) => new Response(JSON.stringify(payload), { status, headers: { "Content-Type": "application/json" } });
  const answerRead = path => {
    const copy = structuredClone(server);
    if (path === "/api/rem/conversation") return reply(200, { conversation: copy.conversation, messages: copy.messages, waiting: copy.waiting, earlier: copy.earlier, version: `c${copy.version}` });
    if (path === "/api/rem/tasks") return reply(200, { tasks: copy.tasks, version: `t${copy.version}` });
    return reply(200, {});
  };
  const fetch = async (url, init = {}) => {
    const path = String(url).split("?")[0];
    const method = init.method || "GET";
    if (method === "GET") {
      if (!holdReads) return answerRead(path);
      return new Promise(resolve => reads.push({ path, answer: () => resolve(answerRead(path)) }));
    }
    const body = JSON.parse(init.body || "{}");
    posts.push({ path, body });
    let settle;
    const answered = new Promise(resolve => { settle = resolve; });
    commands.push({ path, body, answer: (status, payload) => settle(reply(status, payload)) });
    return answered;
  };
  return { server, reads, commands, posts, fetch, hold(on) { holdReads = on; }, answerReads() { for (const read of reads.splice(0)) read.answer(); } };
}

async function withStore(run) {
  const previousWindow = globalThis.window;
  const previousFetch = globalThis.fetch;
  const host = new EventTarget();
  const data = new Map();
  host.localStorage = { getItem: key => data.get(key) ?? null, setItem: (key, value) => data.set(key, String(value)), removeItem: key => data.delete(key) };
  host.setTimeout = (callback, delay) => setTimeout(callback, delay);
  host.clearTimeout = timer => clearTimeout(timer);
  globalThis.window = host;
  const backend = fakeBackend();
  globalThis.fetch = backend.fetch;
  const store = await import("./remHomeStore.js");
  store.resetRemHomeStore();
  try {
    await run(store, backend, data);
  } finally {
    store.setRemHomeContext(null);
    store.resetRemHomeStore();
    globalThis.window = previousWindow;
    globalThis.fetch = previousFetch;
  }
}

const flush = () => new Promise(resolve => setTimeout(resolve, 0));
const until = async (check, what) => {
  for (let attempt = 0; attempt < 200; attempt += 1) {
    if (check()) return;
    await flush();
  }
  assert.fail(`Timed out waiting for ${what}`);
};
const ids = store => store.getState().messages.map(message => message.id);

// What the last window kept: a session that read the chat once and saved its copy.
async function savedCopy(store, backend, data) {
  backend.server.messages = [said("m1"), said("r1", "rem"), said("m2")];
  backend.server.earlier = 40;
  backend.server.conversation = { id: "conv-1", turn_state: "replying", pending: "m2", turn_label: "Thinking", draft_reply: "Half a repl" };
  backend.server.tasks = [task("t1")];
  await store.refreshRemHome();
  // A message still sending is this window's alone; it doesn't go in the copy.
  const sending = store.sendRemMessage("not sent yet");
  await until(() => backend.commands.length === 1, "the message going out");
  assert.equal(store.saveRemHomeCache(), true);
  const saved = data.get(store.REM_HOME_CACHE_KEY);
  backend.commands[0].answer(500, { error: "Not now." });
  assert.equal(await sending, false);
  store.resetRemHomeStore();
  backend.commands.splice(0);
  backend.posts.splice(0);
  return saved;
}

test("a new window shows the chat as it was last time, with the box open, before the first read answers", async () => {
  await withStore(async (store, backend, data) => {
    const saved = await savedCopy(store, backend, data);
    data.set(store.REM_HOME_CACHE_KEY, saved);
    assert.equal(store.getState().messages.length, 0);

    // The backend hasn't answered anything yet.
    backend.hold(true);
    assert.equal(store.restoreRemHomeCache(), true);
    const shown = store.getState();
    assert.equal(shown.status, "loading");
    assert.equal(shown.cached, true);
    assert.deepEqual(ids(store), ["m1", "r1", "m2"]);
    assert.equal(shown.earlier, 40);
    assert.deepEqual(shown.tasks.map(item => item.id), ["t1"]);
    // What Rem was doing then isn't shown as happening now.
    assert.equal(shown.conversation.turn_state, "idle");
    assert.equal(shown.conversation.draft_reply, undefined);
    assert.equal(shown.conversation.pending, undefined);

    // A message typed now shows at once as sending and goes once the first read answers.
    const sent = store.sendRemMessage("Hello early");
    const pending = store.getState().messages.at(-1);
    assert.equal(pending.body, "Hello early");
    assert.equal(pending.pending, true);
    await flush();
    assert.equal(backend.commands.length, 0, "nothing is sent before the first read answers");

    // The first read replaces the copy.
    backend.server.messages = [said("m1"), said("r1", "rem"), said("m2"), said("r2", "rem")];
    backend.server.conversation = { id: "conv-1", turn_state: "idle" };
    const read = store.refreshRemHome();
    await until(() => backend.reads.length >= 3, "the first reads");
    backend.answerReads();
    await read;
    assert.equal(store.getState().status, "ready");
    assert.equal(store.getState().cached, false);
    assert.deepEqual(ids(store).slice(0, 4), ["m1", "r1", "m2", "r2"]);
    await until(() => backend.commands.some(command => command.path === "/api/rem/messages"), "the early message going to Rem");
    const message = backend.commands.find(command => command.path === "/api/rem/messages");
    assert.equal(message.body.body, "Hello early");
    backend.hold(false);
    message.answer(200, { message: { id: message.body.request_id } });
    assert.equal(await sent, true);
  });
});

test("the saved copy has the server's window only, and a cleared history forgets it", async () => {
  await withStore(async (store, backend, data) => {
    const saved = JSON.parse(await savedCopy(store, backend, data));
    assert.deepEqual(saved.messages.map(message => message.id), ["m1", "r1", "m2"]);
    assert.equal(saved.conversation.turn_state, "idle");
    assert.equal(saved.conversation.draft_reply, undefined);

    // Too long a chat keeps the newest messages within the limit.
    backend.server.messages = Array.from({ length: 30 }, (_, index) => said(`long-${index}`, "rem", { body: "x".repeat(store.REM_HOME_CACHE_LIMIT / 20) }));
    backend.server.version += 1;
    await store.refreshRemHome();
    assert.equal(store.saveRemHomeCache(), true);
    const trimmed = JSON.parse(data.get(store.REM_HOME_CACHE_KEY));
    assert.ok(data.get(store.REM_HOME_CACHE_KEY).length <= store.REM_HOME_CACHE_LIMIT);
    assert.ok(trimmed.messages.length > 0 && trimmed.messages.length < 30);
    assert.equal(trimmed.messages.at(-1).id, "long-29");
    assert.equal(trimmed.earlier, 40 + 30 - trimmed.messages.length);

    // Clear history and tasks removes the copy with everything else.
    const clearing = store.clearRemHistory();
    assert.equal(data.has(store.REM_HOME_CACHE_KEY), false);
    await until(() => backend.commands.some(command => command.path === "/api/rem/reset"), "the reset request");
    backend.commands.find(command => command.path === "/api/rem/reset").answer(200, { conversation: { id: "conv-2", turn_state: "idle" }, removed_thread_ids: [] });
    assert.equal(await clearing, true);
  });
});

test("clearing Rem under storage quota pressure removes its drafts across restart and keeps saved personal text", async () => {
  await withStore(async (store, backend, data) => {
    await store.refreshRemHome();
    const key = "raticode.chatDrafts.v1";
    const saved = JSON.stringify([["thread:mine", "saved"], ["rem", "main draft"], ["rem:m1", "conversation draft"]]);
    data.set(key, saved);
    const drafts = await import("./chatDrafts.js");
    const pending = "x".repeat(20000);
    drafts.setChatDraft("thread:mine", pending);
    const { setItem } = window.localStorage;
    window.localStorage.setItem = (name, value) => {
      if (name === key && value.length > saved.length) throw new DOMException("Storage full", "QuotaExceededError");
      setItem(name, value);
    };
    assert.equal(drafts.flushChatDrafts(), false);

    const clearing = store.clearRemHistory();
    await until(() => backend.commands.length, "the reset request");
    backend.commands[0].answer(200, { conversation: { id: "conv-2" }, removed_thread_ids: [] });
    assert.equal(await clearing, true);
    assert.equal(data.has("gofer-flow-rem-reset-pending"), false);
    const restarted = await import("./chatDrafts.js?after-quota-reset");
    assert.equal(restarted.getChatDraft("rem"), "");
    assert.equal(restarted.getChatDraft("rem:m1"), "");
    assert.equal(restarted.getChatDraft("thread:mine"), "saved");

    // The larger edit can still be saved when space becomes available.
    assert.equal(drafts.getChatDraft("thread:mine"), pending);
    window.localStorage.setItem = setItem;
    assert.equal(drafts.flushChatDrafts(), true);
    assert.deepEqual(JSON.parse(data.get(key)), [["thread:mine", pending]]);
  });
});

test("a confirmed reset removes drafts before storing a result too large to save", async () => {
  await withStore(async (store, backend, data) => {
    const key = "raticode.chatDrafts.v1";
    const marker = "gofer-flow-rem-reset-pending";
    data.set(key, JSON.stringify([["thread:mine", "saved"], ["rem", "main"], ["rem:m1", "reply"]]));
    await store.refreshRemHome();
    const { setItem } = window.localStorage;
    window.localStorage.setItem = (name, value) => {
      if (name === marker && JSON.parse(value).result) throw new DOMException("Storage full", "QuotaExceededError");
      setItem(name, value);
    };
    const clearing = store.clearRemHistory();
    await until(() => backend.commands.length, "the reset request");
    backend.commands[0].answer(200, { conversation: { id: "conv-2" }, removed_thread_ids: [] });
    const cleared = await clearing;
    const restarted = await import("./chatDrafts.js?after-confirmation-quota");
    assert.equal(restarted.getChatDraft("rem"), "");
    assert.equal(restarted.getChatDraft("rem:m1"), "");
    assert.equal(restarted.getChatDraft("thread:mine"), "saved");
    assert.equal(cleared, true);
    assert.equal(data.has(marker), false);
  });
});

test("Rem keeps polling chat and tasks when localStorage is unavailable", async () => {
  await withStore(async (store, backend, data) => {
    const key = "raticode.chatDrafts.v1";
    const storage = window.localStorage;
    data.set(key, JSON.stringify([["thread:mine", "saved"], ["rem:m1", "old reply"]]));
    Object.defineProperty(window, "localStorage", {
      configurable: true,
      get() { throw new DOMException("Storage disabled", "SecurityError"); },
    });
    backend.server.messages = [said("first")];
    backend.server.tasks = [task("one")];
    backend.hold(true);
    const first = store.refreshRemHome();
    await flush();
    assert.deepEqual(backend.reads.map(read => read.path).sort(), ["/api/rem/conversation", "/api/rem/decisions", "/api/rem/tasks"]);
    backend.answerReads();
    await first;
    assert.equal(store.getState().status, "ready");
    assert.deepEqual(ids(store), ["first"]);
    assert.equal(store.getState().tasks[0].id, "one");

    const drafts = await import("./chatDrafts.js");
    drafts.setChatDraft("rem", "in memory");
    backend.hold(false);
    backend.server.messages.push(said("second", "rem"));
    backend.server.tasks = [task("two", { active_run: { id: "run", thread_id: "worker" } })];
    backend.server.version += 1;
    await store.refreshRemHome();
    assert.equal(store.getState().status, "ready");
    assert.equal(store.getState().error, "");
    assert.deepEqual(ids(store), ["first", "second"]);
    assert.equal(store.getState().tasks[0].id, "two");
    assert.equal(drafts.getChatDraft("rem"), "in memory");

    // The Conversations pane reads these options when it mounts beside the chat.
    const pane = await import("./remConversations.js");
    assert.equal(pane.mineConversationsOnly(), false);
    assert.equal(pane.saveMineConversationsOnly(true), true);
    assert.deepEqual([...pane.toggleConversationGroup(pane.collapsedConversationGroups(), "read")], ["read"]);

    // A clear from another device during the outage must survive storage returning.
    backend.server.conversation.id = "conv-2";
    await store.refreshRemHome();
    assert.equal(store.getState().conversation.id, "conv-2");
    assert.equal(drafts.getChatDraft("rem"), "");
    drafts.setChatDraft("rem", "new draft");
    Object.defineProperty(window, "localStorage", { value: storage });
    await store.refreshRemHome();
    assert.equal(drafts.getChatDraft("rem:m1"), "");
    assert.equal(drafts.getChatDraft("rem"), "new draft");
    assert.equal(drafts.flushChatDrafts(), true);
    assert.deepEqual(JSON.parse(data.get(key)), [["thread:mine", "saved"], ["rem", "new draft"]]);
  });
});

test("storage recovery drops stale saved Rem drafts without resetting the live composers", async () => {
  await withStore(async (store, backend, data) => {
    const drafts = await import("./chatDrafts.js");
    const { remComposerFor } = await import("./remComposerState.js");
    const key = "raticode.chatDrafts.v1";
    const storage = window.localStorage;
    data.set(key, JSON.stringify([["thread:mine", "personal"], ["rem", "old"], ["rem:old", "old reply"]]));
    data.set("raticode.remDraftHistory.v1", "conv-1");
    window.localStorage = null;
    backend.server.conversation.id = "conv-2";
    await store.refreshRemHome();
    const attachments = [{ name: "current.txt" }];
    remComposerFor(null).update({ draft: "new main", attachments });
    remComposerFor("fresh").update({ draft: "new reply", replyTo: said("fresh") });
    window.localStorage = storage;
    await store.refreshRemHome();
    assert.equal(remComposerFor(null).read().draft, "new main");
    assert.deepEqual(remComposerFor(null).read().attachments, attachments);
    assert.equal(remComposerFor("fresh").read().replyTo.id, "fresh");
    assert.equal(drafts.getChatDraft("rem:old"), "");
    assert.equal(drafts.flushChatDrafts(), true);
    assert.deepEqual(JSON.parse(data.get(key)), [["thread:mine", "personal"], ["rem", "new main"], ["rem:fresh", "new reply"]]);
    assert.equal(data.get("raticode.remDraftHistory.v1"), "conv-2");
  });
});

test("a window discovering a history clear preserves drafts another window already saved in the new chat", async () => {
  await withStore(async (store, backend, data) => {
    const drafts = await import("./chatDrafts.js");
    const { remComposerFor, resetRemComposer } = await import("./remComposerState.js");
    resetRemComposer();
    await store.refreshRemHome();
    remComposerFor(null).update({ draft: "old", attachments: [{ name: "old.txt" }] });
    assert.equal(drafts.flushChatDrafts(), true);
    const key = "raticode.chatDrafts.v1";
    const fresh = [["thread:mine", "personal"], ["rem", "new main"], ["rem:fresh", "new reply"]];
    data.set(key, JSON.stringify(fresh));
    data.set("raticode.remDraftHistory.v1", "conv-2");
    remComposerFor(null).update({ draft: "last edit before the poll" });
    drafts.flushChatDrafts();
    assert.deepEqual(JSON.parse(data.get(key)), fresh);
    backend.server.conversation.id = "conv-2";
    await store.refreshRemHome();
    assert.deepEqual(JSON.parse(data.get(key)), fresh);
    assert.equal(remComposerFor(null).read().draft, "new main");
    assert.deepEqual(remComposerFor(null).read().attachments, []);
    assert.equal(remComposerFor("fresh").read().draft, "new reply");
    resetRemComposer();
  });
});

test("the first poll after a restart without a chat cache removes drafts from a cleared history", async t => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  await withStore(async (store, backend, data) => {
    const drafts = await import("./chatDrafts.js");
    const key = "raticode.chatDrafts.v1";
    backend.server.messages = [said("old")];
    await store.refreshRemHome();
    drafts.setChatDraft("thread:mine", "keep");
    drafts.setChatDraft("rem", "old main");
    drafts.setChatDraft("rem:old", "old reply");
    t.mock.timers.tick(700);
    assert.equal(data.has(store.REM_HOME_CACHE_KEY), false);
    assert.equal(JSON.parse(data.get(key)).length, 3);

    // This window closed before its first chat cache write. Another window
    // cleared history before the desktop reopened.
    store.resetRemHomeStore();
    window.localStorage = { ...window.localStorage };
    assert.equal(store.restoreRemHomeCache(), false);
    assert.equal(drafts.getChatDraft("rem"), "old main");
    backend.server.conversation.id = "conv-2";
    backend.server.messages = [said("fresh")];
    await store.refreshRemHome();
    assert.deepEqual(ids(store), ["fresh"]);
    assert.equal(drafts.getChatDraft("rem"), "");
    assert.equal(drafts.getChatDraft("rem:old"), "");
    assert.deepEqual(JSON.parse(data.get(key)), [["thread:mine", "keep"]]);
  });
});

test("a delayed mark-read refresh cannot replace newer history or clear its drafts, files and quotes", async () => {
  await withStore(async (store, backend, data) => {
    const { remComposerFor, resetRemComposer } = await import("./remComposerState.js");
    const drafts = await import("./chatDrafts.js");
    resetRemComposer();
    backend.server.messages = [said("old")];
    await store.refreshRemHome();
    backend.hold(true);
    const marking = store.changeConversationThread({ id: "old", seq: 1 }, { read: true });
    await until(() => backend.commands.length, "mark read");
    backend.commands[0].answer(200, {});
    await until(() => backend.reads.length === 3, "mark-read refresh");
    // Its conversation was already read. Only the tasks response is late.
    const delayed = backend.reads.splice(backend.reads.findIndex(read => read.path === "/api/rem/tasks"), 1)[0];
    backend.answerReads();
    backend.hold(false);
    backend.server.conversation.id = "conv-2";
    backend.server.messages = [said("fresh")];
    backend.server.version++;
    await store.refreshRemHome();
    const reply = { draft: "new reply", attachments: [{ name: "notes.txt" }], replyTo: said("fresh") };
    remComposerFor(null).update({ draft: "new main" });
    remComposerFor("fresh").update(reply);
    assert.equal(drafts.flushChatDrafts(), true);
    const saved = data.get("raticode.chatDrafts.v1");
    delayed.answer();
    await marking;
    assert.equal(store.getState().conversation.id, "conv-2");
    assert.deepEqual(ids(store), ["fresh"]);
    await store.refreshRemHome();
    assert.equal(remComposerFor(null).read().draft, "new main");
    const { draft, attachments, replyTo } = remComposerFor("fresh").read();
    assert.deepEqual({ draft, attachments, replyTo }, reply);
    assert.equal(data.get("raticode.chatDrafts.v1"), saved);
    resetRemComposer();
  });
});

test("new Rem drafts survive a restart between the draft save and the chat cache save after an external reset", async t => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  await withStore(async (store, backend, data) => {
    const drafts = await import("./chatDrafts.js");
    backend.server.messages = [said("old")];
    await store.refreshRemHome();
    assert.equal(store.saveRemHomeCache(), true);

    backend.server.conversation.id = "conv-2";
    backend.server.messages = [said("fresh")];
    backend.server.version++;
    await store.refreshRemHome();
    assert.equal(data.has(store.REM_HOME_CACHE_KEY), false);
    const fresh = [["rem", "new main"], ["rem:fresh", "new reply"]];
    for (const [key, text] of fresh) drafts.setChatDraft(key, text);
    t.mock.timers.tick(700);
    assert.deepEqual(JSON.parse(data.get("raticode.chatDrafts.v1")), fresh);

    store.resetRemHomeStore();
    window.localStorage = { ...window.localStorage };
    store.restoreRemHomeCache();
    assert.equal(drafts.getChatDraft("rem"), "new main");
    await store.refreshRemHome();
    assert.deepEqual(ids(store), ["fresh"]);
    assert.equal(drafts.getChatDraft("rem"), "new main");
    assert.equal(drafts.getChatDraft("rem:fresh"), "new reply");
    assert.deepEqual(JSON.parse(data.get("raticode.chatDrafts.v1")), fresh);
  });
});

test("saved Rem drafts take precedence over an older chat cache on the first poll", async () => {
  await withStore(async (store, backend, data) => {
    const drafts = await import("./chatDrafts.js");
    backend.server.messages = [said("old")];
    await store.refreshRemHome();
    assert.equal(store.saveRemHomeCache(), true);
    const olderCache = data.get(store.REM_HOME_CACHE_KEY);
    backend.server.conversation.id = "conv-2";
    backend.server.messages = [said("fresh")];
    await store.refreshRemHome();
    drafts.setChatDraft("rem:fresh", "new reply");
    assert.equal(drafts.flushChatDrafts(), true);

    store.resetRemHomeStore();
    window.localStorage = { ...window.localStorage };
    data.set(store.REM_HOME_CACHE_KEY, olderCache);
    store.restoreRemHomeCache();
    await store.refreshRemHome();
    assert.deepEqual(ids(store), ["fresh"]);
    assert.equal(drafts.getChatDraft("rem:fresh"), "new reply");
  });
});

test("an interrupted reset retries only the old managed threads across restarts", async () => {
  await withStore(async (store, backend, data) => {
    const marker = "gofer-flow-rem-reset-pending";
    const index = "gofer-flow-chat-threads";
    const meta = id => "gofer-flow-chat-thread-meta:" + id;
    const old = ["worker", "reviewer"];
    const addThread = (id, metadata) => {
      data.set(index, JSON.stringify([...JSON.parse(data.get(index) || "[]"), { id }]));
      data.set(meta(id), JSON.stringify(metadata));
    };
    addThread("mine", { title: "Personal" });
    for (const id of old) addThread(id, { managedRunId: "old-run" });
    await store.refreshRemHome();
    const clearing = store.clearRemHistory();
    await until(() => backend.commands.length, "reset request");
    backend.commands[0].answer(503, { error: "Connection lost" });
    assert.equal(await clearing, false);

    store.resetRemHomeStore();
    window.localStorage = { ...window.localStorage };
    backend.server.conversation.id = "conv-2";
    addThread("new-worker", { managedRunId: "new-run" });
    const calls = [];
    window.goferDesktop = { rem: { forget: async ids => {
      calls.push([...ids]);
      if (calls.length === 1) throw Error("Archive unavailable");
    } } };
    await store.refreshRemHome();
    assert.deepEqual(calls, [old]);
    assert.equal(data.has(marker), true);
    assert.match(store.getState().notice, /Archive unavailable/);

    const drafts = await import("./chatDrafts.js");
    drafts.setChatDraft("rem", "after the reset");
    assert.equal(drafts.flushChatDrafts(), true);
    store.resetRemHomeStore();
    window.localStorage = { ...window.localStorage };
    await store.refreshRemHome();
    assert.deepEqual(calls, [old, old]);
    assert.deepEqual(JSON.parse(data.get(index)), [{ id: "mine" }, { id: "new-worker" }]);
    for (const id of old) assert.equal(data.has(meta(id)), false);
    assert.equal(data.has(meta("mine")), true);
    assert.equal(data.has(meta("new-worker")), true);
    assert.equal(drafts.getChatDraft("rem"), "after the reset");
    assert.equal(data.has(marker), false);
    assert.equal(backend.posts.length, 1);
  });
});

for (const blocked of [false, true]) {
  test(`an interrupted reset clears only old Rem drafts after restart (${blocked ? "cleanup needs a retry" : "storage available"})`, async () => {
    await withStore(async (store, backend, data) => {
      const key = "raticode.chatDrafts.v1";
      const marker = "gofer-flow-rem-reset-pending";
      const personal = [["thread:mine", "keep"], ["new-thread", "notes"]];
      const saved = JSON.stringify([...personal, ["rem", "old main"], ["rem:m1", "old reply"]]);
      const { remComposerFor, resetRemComposer } = await import("./remComposerState.js");
      resetRemComposer();
      data.set(key, saved);
      await store.refreshRemHome();
      // The reset reached the server, but the window closed before the answer.
      const clearing = store.clearRemHistory();
      await until(() => backend.commands.length, "reset request");
      const sent = data.get(marker);
      assert.deepEqual(JSON.parse(sent), { payload: backend.commands[0].body, threadIds: [], draftsCleared: false });
      backend.commands[0].answer(503, { error: "Connection lost" });
      assert.equal(await clearing, false);
      store.resetRemHomeStore();
      window.localStorage = { ...window.localStorage };
      const drafts = await import("./chatDrafts.js");
      assert.equal(remComposerFor(null).read().draft, "old main");
      assert.equal(remComposerFor("m1").read().draft, "old reply");
      const { setItem, removeItem } = window.localStorage;
      const atRemoval = [];
      window.localStorage.removeItem = name => {
        if (name === marker) atRemoval.push(JSON.parse(data.get(key)));
        removeItem(name);
      };
      if (blocked) window.localStorage.setItem = (name, value) => {
        if (name === key) throw new DOMException("Storage full", "QuotaExceededError");
        setItem(name, value);
      };
      backend.server.conversation.id = "conv-2";
      backend.server.messages = [said("new-message")];
      await store.refreshRemHome();
      assert.deepEqual(ids(store), ["new-message"]);
      assert.equal(remComposerFor(null).read().draft, "");
      assert.equal(remComposerFor("m1").read().draft, "");
      if (blocked) {
        assert.equal(data.has(marker), true);
        assert.equal(data.get(key), saved);
        assert.match(store.getState().notice, /saved Rem drafts/);
        drafts.setChatDraft("rem", "new main");
        window.localStorage.setItem = setItem;
        await store.refreshRemHome();
        assert.equal(drafts.getChatDraft("rem"), "new main");
        assert.equal(store.getState().notice, "");
      }
      assert.deepEqual(atRemoval, [personal], "finish deleting old drafts before removing the reset record");
      assert.equal(data.has(marker), false);
      assert.deepEqual(JSON.parse(data.get(key)), personal);
      assert.equal(backend.posts.length, 1);
    });
  });
}

test("reload finishes a confirmed reset record and the next clear resets the new conversation", async () => {
  await withStore(async (store, backend, data) => {
    const key = "raticode.chatDrafts.v1";
    const marker = "gofer-flow-rem-reset-pending";
    data.set(key, JSON.stringify([["thread:mine", "saved"], ["rem", "main"], ["rem:m1", "reply"]]));
    await store.refreshRemHome();
    const { setItem } = window.localStorage;
    window.localStorage.setItem = (name, value) => {
      if (name === key) throw new DOMException("Storage full", "QuotaExceededError");
      setItem(name, value);
    };
    const clearing = store.clearRemHistory();
    await until(() => backend.commands.length, "first reset");
    backend.server.conversation.id = "conv-2";
    backend.commands[0].answer(200, { conversation: backend.server.conversation, removed_thread_ids: ["old-worker"] });
    assert.equal(await clearing, false);
    assert.equal(JSON.parse(data.get(marker)).result.conversation.id, "conv-2");

    store.resetRemHomeStore();
    window.localStorage = { ...window.localStorage, setItem };
    data.set("gofer-flow-chat-threads", JSON.stringify([{ id: "old-worker" }, { id: "new-worker" }]));
    data.set("gofer-flow-chat-thread-meta:new-worker", JSON.stringify({ managedRunId: "new-run" }));
    backend.server.messages = [said("new-message")];
    await store.refreshRemHome();
    assert.deepEqual(ids(store), ["new-message"]);
    assert.deepEqual(JSON.parse(data.get(key)), [["thread:mine", "saved"]]);
    assert.deepEqual(JSON.parse(data.get("gofer-flow-chat-threads")), [{ id: "new-worker" }]);
    assert.equal(data.has(marker), false);
    assert.equal(backend.commands.length, 1, "reload only finishes local cleanup");

    const next = store.clearRemHistory();
    await until(() => backend.commands.length === 2, "a fresh reset request");
    const request = backend.commands[1];
    assert.equal(request.path, "/api/rem/reset");
    assert.equal(request.body.conversation_id, "conv-2");
    assert.notEqual(request.body.request_id, backend.commands[0].body.request_id);
    backend.server.conversation.id = "conv-3";
    backend.server.messages = [];
    request.answer(200, { conversation: backend.server.conversation, removed_thread_ids: [] });
    assert.equal(await next, true);
    await store.refreshRemHome();
    assert.deepEqual(ids(store), []);
    assert.equal(store.getState().conversation.id, "conv-3");
  });
});

test("the fresh chat stays live while a confirmed reset waits for the local archive", async () => {
  await withStore(async (store, backend, data) => {
    backend.server.messages = [said("old")];
    await store.refreshRemHome();
    const archive = Promise.withResolvers();
    const calls = [];
    window.goferDesktop = { rem: { forget: ids => { calls.push(ids); return archive.promise; } } };
    const clearing = store.clearRemHistory();
    await until(() => backend.commands.length, "reset request");
    backend.server.conversation.id = "conv-2";
    backend.server.messages = [said("fresh")];
    backend.commands[0].answer(200, { conversation: backend.server.conversation, removed_thread_ids: ["worker"] });
    await until(() => calls.length, "archive cleanup");
    try {
      assert.equal(store.getState().conversation.id, "conv-2");
      assert.deepEqual(ids(store), []);
      assert.equal(await store.retryRemHistoryCleanup(), false, "no duplicate cleanup while busy");
      await store.refreshRemHome();
      assert.deepEqual(ids(store), ["fresh"]);
      assert.equal(data.has("gofer-flow-rem-reset-pending"), true);
    } finally {
      archive.resolve();
      assert.equal(await clearing, true);
    }
    assert.deepEqual(ids(store), ["fresh"]);
    assert.equal(data.has("gofer-flow-rem-reset-pending"), false);
    assert.equal(await store.retryRemHistoryCleanup(), false, "a late click cannot reset the fresh chat");
    assert.deepEqual(calls, [["worker"]]);
    assert.equal(backend.commands.length, 1);
  });
});

test("a blocked draft cleanup keeps the confirmed Rem reset for retry", async () => {
  await withStore(async (store, backend, data) => {
    await store.refreshRemHome();
    const key = "raticode.chatDrafts.v1";
    const marker = "gofer-flow-rem-reset-pending";
    data.set(key, JSON.stringify([["thread:mine", "saved"], ["rem", "main draft"]]));
    const { setItem } = window.localStorage;
    window.localStorage.setItem = (name, value) => {
      if (name === key) throw new DOMException("Storage full", "QuotaExceededError");
      setItem(name, value);
    };
    const clearing = store.clearRemHistory();
    await until(() => backend.commands.length, "the reset request");
    backend.commands[0].answer(200, { conversation: { id: "conv-2" }, removed_thread_ids: [] });
    assert.equal(await clearing, false);
    assert.equal(store.getState().conversation.id, "conv-2");
    assert.match(store.getState().cleanupError, /saved Rem drafts/);
    assert.equal(JSON.parse(data.get(marker)).result.conversation.id, "conv-2");

    window.localStorage.setItem = setItem;
    assert.equal(await store.clearRemHistory(), true);
    assert.equal(backend.commands.length, 1, "retry only finishes local cleanup");
    assert.equal(data.has(marker), false);
    assert.deepEqual(JSON.parse(data.get(key)), [["thread:mine", "saved"]]);
  });
});

for (const savedBeforeRetry of [false, true]) {
  test(`retrying a confirmed reset preserves new text and attachments (${savedBeforeRetry ? "already saved" : "still editing"})`, async () => {
    await withStore(async (store, backend, data) => {
      const { remComposerFor, resetRemComposer } = await import("./remComposerState.js");
      const drafts = await import("./chatDrafts.js");
      resetRemComposer();
      await store.refreshRemHome();
      const key = "raticode.chatDrafts.v1";
      const marker = "gofer-flow-rem-reset-pending";
      drafts.setChatDraft("thread:mine", "personal");
      remComposerFor(null).update({ draft: "old main", attachments: [{ name: "old.txt" }] });
      remComposerFor("old").update({ draft: "old reply" });
      assert.equal(drafts.flushChatDrafts(), true);
      const { setItem } = window.localStorage;
      window.localStorage.setItem = (name, value) => {
        if (name === key) throw new DOMException("Storage full", "QuotaExceededError");
        setItem(name, value);
      };
      const clearing = store.clearRemHistory();
      await until(() => backend.commands.length, "reset request");
      backend.server.conversation.id = "conv-2";
      backend.commands[0].answer(200, { conversation: backend.server.conversation, removed_thread_ids: [] });
      assert.equal(await clearing, false);
      const main = remComposerFor(null);
      assert.equal(main.read().draft, "");
      assert.deepEqual(main.read().attachments, []);
      assert.equal(remComposerFor("old").read().draft, "");

      const attachments = [{ name: "new.txt" }];
      main.update({ draft: "new message", attachments });
      if (!savedBeforeRetry) {
        assert.equal(await store.clearRemHistory(), false, "deletion is still blocked");
        assert.equal(data.has(marker), true);
        assert.equal(remComposerFor(null).read().draft, "new message");
      }
      window.localStorage.setItem = setItem;
      if (savedBeforeRetry) {
        assert.equal(drafts.flushChatDrafts(), true);
        assert.equal(data.get("raticode.remDraftHistory.v1"), "conv-2");
      }
      assert.equal(await store.clearRemHistory(), true);
      await store.refreshRemHome();
      assert.equal(backend.commands.length, 1);
      assert.equal(data.has(marker), false);
      assert.equal(store.getState().conversation.id, "conv-2");
      assert.equal(remComposerFor(null).read().draft, "new message");
      assert.deepEqual(remComposerFor(null).read().attachments, attachments);
      assert.equal(drafts.flushChatDrafts(), true);
      assert.deepEqual(JSON.parse(data.get(key)), [["thread:mine", "personal"], ["rem", "new message"]]);
      resetRemComposer();
    });
  });
}

test("a history clear from another window shows the new chat even when local draft removal fails", async () => {
  await withStore(async (store, backend, data) => {
    await store.refreshRemHome();
    const key = "raticode.chatDrafts.v1";
    data.set(key, JSON.stringify([["rem:m1", "conversation draft"]]));
    const { removeItem } = window.localStorage;
    window.localStorage.removeItem = name => {
      if (name === key) throw Error("Storage unavailable");
      removeItem(name);
    };
    backend.server.conversation.id = "conv-2";
    backend.server.version += 1;
    await store.refreshRemHome();
    assert.equal(store.getState().conversation.id, "conv-2");
    assert.match(store.getState().notice, /couldn't remove the saved Rem drafts/);

    // The conversation ID stays the same on the next poll.
    window.localStorage.removeItem = removeItem;
    await store.refreshRemHome();
    assert.equal(data.has(key), false);
    assert.equal(store.getState().notice, "");
    assert.equal(backend.posts.length, 0);
  });
});

for (const blocked of ["draft writes", "all local writes"]) {
  test(`a failed external reset hides old drafts across reload and retries without discarding new text (${blocked})`, async () => {
    await withStore(async (store, backend, data) => {
      const key = "raticode.chatDrafts.v1";
      const saved = JSON.stringify([["thread:mine", "saved"], ["rem", "old main"], ["rem:m1", "old reply"]]);
      data.set(key, saved);
      const session = new Map();
      window.sessionStorage = {
        getItem: name => session.get(name) ?? null,
        setItem: (name, value) => session.set(name, value),
        removeItem: name => session.delete(name),
      };
      await store.refreshRemHome();
      const { setItem } = window.localStorage;
      window.localStorage.setItem = (name, value) => {
        if (name === key || blocked === "all local writes") throw new DOMException("Storage full", "QuotaExceededError");
        setItem(name, value);
      };
      backend.server.conversation.id = "conv-2";
      backend.server.version += 1;
      await store.refreshRemHome();
      assert.equal(data.get(key), saved);

      // A new window has no record of the old conversation ID.
      store.resetRemHomeStore();
      window.localStorage = { ...window.localStorage };
      const drafts = await import("./chatDrafts.js");
      assert.equal(drafts.getChatDraft("rem"), "");
      assert.equal(drafts.getChatDraft("rem:m1"), "");
      assert.equal(drafts.getChatDraft("thread:mine"), "saved");
      drafts.setChatDraft("rem", "new main");
      window.localStorage.setItem = setItem;
      await store.refreshRemHome();
      assert.deepEqual(JSON.parse(data.get(key)), [["thread:mine", "saved"]]);
      assert.equal(drafts.getChatDraft("rem"), "new main");
      assert.equal(drafts.flushChatDrafts(), true);
      const restarted = await import("./chatDrafts.js?after-external-reset");
      assert.equal(restarted.getChatDraft("rem"), "new main");
      assert.equal(restarted.getChatDraft("rem:m1"), "");
      assert.equal(restarted.getChatDraft("thread:mine"), "saved");
      assert.equal(session.size, 0);
      assert.equal(backend.posts.length, 0);
    });
  });
}

test("a delayed save of the copy goes to the window that scheduled it, and a reset cancels it there", async () => {
  await withStore(async (store, backend, data) => {
    // Hold the store's delayed saves so the test decides when they run.
    const first = globalThis.window;
    const held = new Map();
    let nextId = 0;
    const realSetTimeout = first.setTimeout;
    first.setTimeout = (callback, delay) => {
      if (delay !== 1500) return realSetTimeout(callback, delay);
      held.set(++nextId, callback);
      return nextId;
    };
    first.clearTimeout = id => held.delete(id);
    backend.server.messages = [said("m1"), said("r1", "rem")];
    await store.refreshRemHome();
    assert.equal(held.size, 1, "The read schedules one save");

    // Another window takes over before the save runs: one whose storage can't remove.
    const other = new EventTarget();
    const otherData = new Map();
    other.localStorage = { getItem: key => otherData.get(key) ?? null, setItem: (key, value) => otherData.set(key, value) };
    const warnings = [];
    const warn = console.warn;
    console.warn = (...args) => warnings.push(args.join(" "));
    try {
      globalThis.window = other;
      for (const save of [...held.values()]) save();
      held.clear();
      assert.equal(otherData.has(store.REM_HOME_CACHE_KEY), false, "The other window's storage isn't touched");
      assert.ok(data.has(store.REM_HOME_CACHE_KEY), "The copy is saved where the save was scheduled");
      assert.deepEqual(warnings, []);

      // A reset after another window took over cancels the save in the window that scheduled it.
      globalThis.window = first;
      backend.server.version += 1;
      backend.server.messages.push(said("m2"));
      await store.refreshRemHome();
      assert.equal(held.size, 1);
      globalThis.window = other;
      store.resetRemHomeStore();
      assert.equal(held.size, 0, "The reset cleared the timer in the window that set it");
    } finally {
      console.warn = warn;
      globalThis.window = first;
    }
  });
});

test("the reads don't wait for the context upload, and commands never rebuild it", async () => {
  await withStore(async (store, backend) => {
    let builds = 0;
    let finishBuild;
    store.setRemHomeContext(() => { builds += 1; return new Promise(resolve => { finishBuild = () => resolve({ provider: "codex", projects: [] }); }); });
    await until(() => builds === 1, "the first context build");

    // The context is still being built, yet the chat reads and is ready.
    backend.server.messages = [said("m1"), said("m2", "user", { unread: true })];
    await store.refreshRemHome();
    assert.equal(store.getState().status, "ready");
    assert.equal(backend.posts.some(post => post.path === "/api/rem/context"), false);
    // A poll while it's on its way doesn't start another build.
    await store.refreshRemHome();
    assert.equal(builds, 1);

    // A command goes straight away: no context build, no wait for the upload.
    const done = store.sendRemMessageTo("m1", "cody");
    await until(() => backend.commands.some(command => command.path === "/api/rem/messages/m1/route"), "the Send to… request");
    assert.equal(builds, 1);

    // A message to Rem waits for the first upload, so Rem reads it with the user's projects.
    const sent = store.sendRemMessage("What's next?");
    await flush();
    assert.equal(backend.commands.some(command => command.path === "/api/rem/messages"), false);
    finishBuild();
    await until(() => backend.commands.some(command => command.path === "/api/rem/context"), "the context upload");
    backend.commands.find(command => command.path === "/api/rem/context").answer(200, { config: {}, context_ready: true });
    await until(() => backend.commands.some(command => command.path === "/api/rem/messages"), "the message after the upload");
    // Sent once, the context isn't built again for the next command.
    assert.equal(builds, 1);
    backend.commands.find(command => command.path === "/api/rem/messages").answer(200, { message: {} });
    backend.commands.find(command => command.path === "/api/rem/messages/m1/route").answer(200, { message: {} });
    assert.equal(await sent, true);
    assert.equal(Boolean(await done), true);
  });
});

test("Take back empties the message into the box at once, and a refusal puts it back where it was", async () => {
  await withStore(async (store, backend) => {
    backend.server.messages = [said("m1"), said("r1", "rem")];
    backend.server.waiting = [said("u1"), said("u2")];
    await store.refreshRemHome();
    assert.deepEqual(ids(store), ["m1", "r1", "u1", "u2"]);

    const composer = await import("./remComposer.js");
    composer.resetRemComposer();
    const taking = store.takeBackRemMessage("u1");
    composer.applyRemComposerRequest(store.getState().composerRequest);
    // Before the backend is asked, the message is gone and its words are in the box.
    assert.deepEqual(ids(store), ["m1", "r1", "u2"]);
    assert.equal(composer.getRemComposer().draft, "Message u1");
    await until(() => backend.commands.length === 1, "the take-back request");
    // A poll from before the backend answered can't bring it back.
    backend.server.version += 1;
    await store.refreshRemHome();
    assert.deepEqual(ids(store), ["m1", "r1", "u2"]);

    backend.commands[0].answer(409, { error: "Rem has already read that message." });
    assert.equal(await taking, false);
    assert.deepEqual(ids(store), ["m1", "r1", "u1", "u2"]);
    assert.equal(composer.getRemComposer().draft, "");
    assert.match(store.getState().notice, /Couldn't take the message back\. Rem has already read that message\./);

    // Taken back for good: it stays gone after the backend agrees and through later polls.
    const again = store.takeBackRemMessage("u2");
    composer.applyRemComposerRequest(store.getState().composerRequest);
    await until(() => backend.commands.length === 2, "the second take-back request");
    backend.commands[1].answer(200, { taken_back: said("u2") });
    assert.equal(await again, true);
    backend.server.version += 1;
    await store.refreshRemHome();
    assert.equal(ids(store).includes("u2"), false);
    assert.equal(composer.getRemComposer().draft, "Message u2");
    composer.resetRemComposer();
  });
});

test("a delayed Take back 409 restores the task answer and ordinary reply without overwriting later typing", async () => {
  await withStore(async (store, backend, data) => {
    const { remComposerFor, resetRemComposer } = await import("./remComposerState.js");
    const { applyRemComposerRequest } = await import("./remComposer.js");
    const { REM_CHAT_DRAFT_KEY, remTaskAnswerDraftKey } = await import("./chatDrafts.js");
    const question = { id: "task-question-build", taskQuestion: true };
    const message = said("unread", "user", { referenced: said("different"), attachments: [{ id: "back" }] });
    backend.server.waiting = [message];
    await store.refreshRemHome();
    resetRemComposer();
    try {
      const box = remComposerFor();
      box.update({ draft: "Review the notes", replyTo: said("original"), attachments: [{ id: "notes" }] });
      const ordinary = box.read();
      const checkSaved = (draft, answer) => {
        window.dispatchEvent(new Event("pagehide"));
        const saved = new Map(JSON.parse(data.get("raticode.chatDrafts.v1")));
        assert.equal(saved.get(REM_CHAT_DRAFT_KEY), draft);
        assert.equal(saved.get(remTaskAnswerDraftKey(null, question.id)), answer);
      };
      for (const action of ["none", "answer", "cancel", "append", "ordinary"]) {
        box.reply(question);
        box.update({ draft: "Use dev." });
        const answer = box.read();
        const taking = store.takeBackRemMessage(message.id);
        applyRemComposerRequest(store.getState().composerRequest);
        await until(() => backend.commands.length, "the take-back request");
        assert.equal(box.read().draft, "Message unread\nReview the notes");
        assert.equal(box.read().replyTo.id, "different");
        checkSaved(box.read().draft, answer.draft);
        if (action === "answer" || action === "cancel") {
          box.reply(question);
          box.update({ draft: "Use dev for both." });
          if (action === "cancel") box.cancelReply();
        }
        if (action === "ordinary") box.update({ draft: "I kept typing" });
        if (action === "append") box.update({
          draft: box.read().draft + " today", attachments: [...box.read().attachments, { id: "new" }],
        });
        const latest = box.read();
        backend.commands.shift().answer(409, { error: "Rem has already read that message." });
        assert.equal(await taking, false);
        assert.deepEqual(ids(store), [message.id]);
        if (action === "cancel") {
          assert.deepEqual(box.read(), ordinary);
          checkSaved(ordinary.draft, undefined);
          continue;
        }
        if (action === "ordinary" || action === "append") {
          const expected = action === "ordinary" ? { ...ordinary, draft: "I kept typing" }
            : { ...ordinary, draft: "Review the notes today", attachments: [{ id: "notes" }, { id: "new" }] };
          assert.deepEqual(box.read(), expected);
          checkSaved(expected.draft, answer.draft);
          box.reply(question);
          assert.deepEqual(box.read(), answer);
          box.cancelReply();
          assert.deepEqual(box.read(), expected);
          box.update(ordinary);
        } else {
          assert.deepEqual(box.read(), action === "none" ? answer : latest);
          checkSaved(ordinary.draft, box.read().draft);
          box.cancelReply();
          assert.deepEqual(box.read(), ordinary);
        }
      }
    } finally { resetRemComposer(); }
  });
});

for (const order of [[0, 1], [1, 0]]) {
  test(`overlapping Take back requests keep only accepted messages and saved drafts (responses ${order.join(", ")})`, async () => {
    await withStore(async (store, backend, data) => {
      const { remComposerFor, resetRemComposer } = await import("./remComposerState.js");
      const { REM_CHAT_DRAFT_KEY, remTaskAnswerDraftKey } = await import("./chatDrafts.js");
      const question = { id: "task-question-build", taskQuestion: true };
      const messages = ["first", "second"].map(id => said(id, "user", {
        referenced: said("reply-" + id), attachments: [{ id }, { id: "shared" }],
      }));
      const ordinary = { draft: "My notes", replyTo: said("original"), attachments: [{ id: "notes" }, { id: "shared" }] };
      const checkSaved = draft => {
        window.dispatchEvent(new Event("pagehide"));
        const saved = new Map(JSON.parse(data.get("raticode.chatDrafts.v1")));
        assert.equal(saved.get(REM_CHAT_DRAFT_KEY), draft);
        assert.equal(saved.get(remTaskAnswerDraftKey(null, question.id)), "Use dev.");
      };
      for (const accepted of [null, 0, 1]) {
        store.resetRemHomeStore();
        resetRemComposer();
        backend.server.waiting = [...messages];
        await store.refreshRemHome();
        const box = remComposerFor();
        box.update(ordinary);
        const original = box.read();
        box.reply(question);
        box.update({ draft: "Use dev." });
        const answer = box.read();
        const taking = messages.map(message => store.takeBackRemMessage(message.id));
        await until(() => backend.commands.length === 2, "both Take back requests");
        const requests = backend.commands.splice(0);
        checkSaved("Message second\nMessage first\nMy notes");
        const remaining = new Set([0, 1]);
        for (const index of order) {
          const ok = accepted === index;
          if (!ok) remaining.delete(index);
          requests[index].answer(ok ? 200 : 409, ok ? { taken_back: messages[index] } : { error: "Already read." });
          assert.equal(await taking[index], ok);
          if (remaining.size === 1) {
            const message = messages[[...remaining][0]];
            const draft = message.body + "\nMy notes";
            assert.deepEqual(box.read(), { ...original, draft, replyTo: message.referenced,
              attachments: [...message.attachments, { id: "notes" }] });
            checkSaved(draft);
          }
        }
        if (accepted === null) {
          assert.deepEqual(ids(store), ["first", "second"]);
          assert.deepEqual(box.read(), answer);
          checkSaved(ordinary.draft);
          box.cancelReply();
          assert.deepEqual(box.read(), original);
        }
      }
      resetRemComposer();
    });
  });
}

for (const order of [[0, 1], [1, 0]]) {
  for (const accepted of [null, 0, 1]) {
    const outcome = accepted === null ? "both refused" : accepted === 0 ? "older accepted" : "newer accepted";
    test(`editing the newest Take back keeps the older text independent (${outcome}, responses ${order.join(", ")})`, async () => {
      await withStore(async (store, backend, data) => {
        const { remComposerFor, resetRemComposer } = await import("./remComposerState.js");
        const { REM_CHAT_DRAFT_KEY, remTaskAnswerDraftKey } = await import("./chatDrafts.js");
        const question = { id: "task-question-build", taskQuestion: true };
        const messages = [said("older", "user", { body: "Send the email." }), said("newer", "user", { body: "Check the report." })];
        backend.server.waiting = messages;
        await store.refreshRemHome();
        resetRemComposer();
        try {
          const box = remComposerFor();
          box.update({ draft: "My notes", replyTo: said("original") });
          box.reply(question);
          box.update({ draft: "Use dev." });
          const taking = messages.map(message => store.takeBackRemMessage(message.id));
          await until(() => backend.commands.length === 2, "both Take back requests");
          assert.equal(box.read().draft, "Check the report.\nSend the email.\nMy notes");
          box.update({ draft: "Check the report!\nSend the email.\nMy notes" });
          let keepOlder = true;
          for (const index of order) {
            const ok = index === accepted;
            backend.commands[index].answer(ok ? 200 : 409, ok ? { taken_back: messages[index] } : { error: "Already read." });
            assert.equal(await taking[index], ok);
            if (index === 0 && !ok) keepOlder = false;
            const expected = keepOlder ? "Check the report!\nSend the email.\nMy notes" : "Check the report!\nMy notes";
            assert.equal(box.read().draft, expected);
            window.dispatchEvent(new Event("pagehide"));
            const saved = new Map(JSON.parse(data.get("raticode.chatDrafts.v1")));
            assert.equal(saved.get(REM_CHAT_DRAFT_KEY), expected);
            assert.equal(saved.get(remTaskAnswerDraftKey(null, question.id)), "Use dev.");
          }
          if (accepted === null) assert.deepEqual(box.read().replyTo, said("original"));
          box.reply(question);
          assert.equal(box.read().draft, "Use dev.");
        } finally { resetRemComposer(); }
      });
    });
  }
}

test("Take back tracks multiline text through length changes without removing an identical line from my draft", async () => {
  await withStore(async (store, backend, data) => {
    const { remComposerFor, resetRemComposer } = await import("./remComposerState.js");
    const { REM_CHAT_DRAFT_KEY } = await import("./chatDrafts.js");
    const repeated = "Check the files.\nSend the email.";
    backend.server.waiting = [said("older", "user", { body: repeated }), said("newer", "user", { body: "Check." })];
    await store.refreshRemHome();
    resetRemComposer();
    try {
      const box = remComposerFor();
      box.update({ draft: repeated });
      const older = store.takeBackRemMessage("older");
      const newer = store.takeBackRemMessage("newer");
      await until(() => backend.commands.length === 2, "both Take back requests");
      box.update({ draft: box.read().draft.replace("Check.", "Review the report.\nThen check the totals.") });
      box.update({ draft: box.read().draft.replace("Then check", "Check") });
      backend.commands[1].answer(409, { error: "Already read." });
      assert.equal(await newer, false);
      box.update({ draft: box.read().draft + " Tomorrow." });
      backend.commands[0].answer(409, { error: "Already read." });
      assert.equal(await older, false);
      const expected = "Review the report.\nCheck the totals.\n" + repeated + " Tomorrow.";
      assert.equal(box.read().draft, expected);
      window.dispatchEvent(new Event("pagehide"));
      assert.equal(new Map(JSON.parse(data.get("raticode.chatDrafts.v1"))).get(REM_CHAT_DRAFT_KEY), expected);
    } finally { resetRemComposer(); }
  });
});

test("a refused Take back respects a later reply choice and attachment removals", async () => {
  await withStore(async (store, backend, data) => {
    const { remComposerFor, resetRemComposer } = await import("./remComposerState.js");
    const { REM_CHAT_DRAFT_KEY } = await import("./chatDrafts.js");
    resetRemComposer();
    backend.server.waiting = [said("first", "user", { attachments: [{ id: "first" }] }), said("second")];
    await store.refreshRemHome();
    const box = remComposerFor();
    box.update({ draft: "Notes", replyTo: said("original"), attachments: [{ id: "old" }] });
    const first = store.takeBackRemMessage("first");
    box.update({ draft: "New text", replyTo: said("my choice"), attachments: [box.read().attachments[0], { id: "new" }] });
    const second = store.takeBackRemMessage("second");
    await until(() => backend.commands.length === 2, "both Take back requests");
    for (const taking of [first, second]) {
      backend.commands.shift().answer(409, { error: "Already read." });
      assert.equal(await taking, false);
    }
    assert.equal(box.read().draft, "New text");
    assert.deepEqual(box.read().replyTo, said("my choice"));
    assert.deepEqual(box.read().attachments, [{ id: "new" }]);
    window.dispatchEvent(new Event("pagehide"));
    assert.equal(new Map(JSON.parse(data.get("raticode.chatDrafts.v1"))).get(REM_CHAT_DRAFT_KEY), "New text");
    resetRemComposer();
  });
});

test("Cancel shows Cancelling at once, until the chat shows the reply stopped; a refusal brings Cancel back", async () => {
  await withStore(async (store, backend) => {
    backend.server.messages = [said("m1")];
    backend.server.conversation = { id: "conv-1", turn_state: "replying", pending: "m1", turn_label: "Thinking" };
    await store.refreshRemHome();

    const refused = store.cancelRemReply("m1");
    assert.deepEqual(store.getState().cancelling, ["m1"]);
    await until(() => backend.commands.length === 1, "the cancel request");
    backend.commands[0].answer(500, { error: "The reply couldn't be reached." });
    assert.equal(await refused, false);
    assert.deepEqual(store.getState().cancelling, []);
    assert.match(store.getState().notice, /Couldn't cancel the reply\. The reply couldn't be reached\./);

    const cancelled = store.cancelRemReply("m1");
    assert.deepEqual(store.getState().cancelling, ["m1"]);
    await until(() => backend.commands.length === 2, "the second cancel request");
    backend.server.version += 1;
    backend.server.conversation = { id: "conv-1", turn_state: "idle" };
    backend.commands[1].answer(200, { cancelled: true });
    assert.equal(await cancelled, true);
    await until(() => store.getState().cancelling.length === 0, "the refresh after Cancel");
    assert.equal(store.getState().conversation.turn_state, "idle");
  });
});

test("a task save shows at once and is put back with the reason when refused", async () => {
  await withStore(async (store, backend) => {
    backend.server.tasks = [task("t1")];
    await store.refreshRemHome();
    const before = store.getState().tasks[0];

    const saving = store.updateRemTask(before, { title: "Renamed" });
    assert.equal(store.getState().tasks[0].title, "Renamed");
    // The revision stays the server's, so the next edit still sends the one it has.
    assert.equal(store.getState().tasks[0].revision, 3);
    await until(() => backend.commands.length === 1, "the task save");
    assert.equal(backend.commands[0].body.expected_revision, 3);
    // A poll from before the save landed keeps showing the edit.
    backend.server.version += 1;
    await store.refreshRemHome();
    assert.equal(store.getState().tasks[0].title, "Renamed");

    backend.commands[0].answer(409, { error: "Revision mismatch." });
    assert.equal(await saving, null);
    assert.equal(store.getState().tasks[0].title, "Task t1");
    assert.equal(store.getState().notice, "Someone changed this first. Your edits are still here.");

    // Pause shows paused at once and stays once the backend agrees.
    const pausing = store.pauseRemTask(store.getState().tasks[0]);
    assert.equal(store.getState().tasks[0].state, "paused");
    await until(() => backend.commands.length === 2, "the pause request");
    backend.server.version += 1;
    backend.server.tasks = [task("t1", { state: "paused", revision: 4 })];
    backend.commands[1].answer(200, { task: backend.server.tasks[0] });
    assert.equal(Boolean(await pausing), true);
    await until(() => store.getState().tasks[0].revision === 4, "the refresh after Pause");
    assert.equal(store.getState().tasks[0].state, "paused");
  });
});

test("Send to… names the chosen Rem at once and puts the line back when refused", async () => {
  await withStore(async (store, backend) => {
    backend.server.messages = [said("m1", "user", { routed_to: ["rem"], auto_routed: true })];
    await store.refreshRemHome();
    const sending = store.sendRemMessageTo("m1", "cody");
    const shown = store.getState().messages[0];
    assert.deepEqual(shown.routed_to, ["cody"]);
    assert.equal(shown.sent_by_you, true);
    await until(() => backend.commands.length === 1, "the Send to… request");
    backend.commands[0].answer(404, { error: "That Rem was removed." });
    assert.equal(await sending, false);
    const back = store.getState().messages[0];
    assert.deepEqual(back.routed_to, ["rem"]);
    assert.equal(back.auto_routed, true);
    assert.equal("sent_by_you" in back, false);
    assert.match(store.getState().notice, /Couldn't send the message to that Rem\. That Rem was removed\./);
  });
});

test("Edit reopens the suspended message without appending the unfinished task answer", async () => {
  await withStore(async (store, backend) => {
    const composer = await import("./remComposer.js");
    const question = { id: "task-question-build", taskQuestion: true };
    composer.resetRemComposer();
    try {
      backend.server.waiting = [said("unread")];
      await store.refreshRemHome();
      const edit = () => {
        store.editUnreadRemMessage("unread");
        composer.applyRemComposerRequest(store.getState().composerRequest);
      };
      edit();
      composer.updateRemComposer({ draft: "Review the latest notes" });
      composer.replyToRemMessage(question);
      composer.updateRemComposer({ draft: "Use dev." });
      edit();
      assert.equal(composer.getRemComposer().draft, "Review the latest notes");
      assert.equal(composer.getRemComposer().replaces, "unread");
      composer.replyToRemMessage(question);
      assert.equal(composer.getRemComposer().draft, "Use dev.");
      assert.equal(composer.getRemComposer().replaces, null);
    } finally { composer.resetRemComposer(); }
  });
});

test("Edit keeps a failed Rem message separate until the whole message box is free", async () => {
  await withStore(async (store, backend, data) => {
    const composer = await import("./remComposer.js");
    const screen = name => ({ name, file: new File(["pixels"], name) });
    const first = { draft: "Review the budget", attachments: [{ id: "budget", name: "budget.csv" }],
      screen: screen("budget.png"), replyTo: { id: "costs" } };
    const next = { draft: "Review the notes", attachments: [{ id: "notes", name: "notes.txt" }],
      screen: screen("notes.png"), replyTo: { id: "meeting" } };
    const edit = id => {
      store.editRemMessage(id);
      composer.applyRemComposerRequest(store.getState().composerRequest);
    };
    async function fail({ draft, attachments, replyTo, screen }) {
      const sent = store.sendRemMessage(draft, attachments, null, replyTo, screen);
      await until(() => backend.commands.length, "the message going to Rem");
      backend.commands.shift().answer(503, { error: "Offline" });
      assert.equal(await sent, false);
      return store.getState().messages.at(-1);
    }
    composer.resetRemComposer();
    try {
      await store.refreshRemHome();
      const failed = await fail(first);
      for (const draft of [next, { draft: "Next" }, { draft: " " }, { attachments: next.attachments },
        { screen: next.screen }, { replyTo: next.replyTo }, { replaces: "previous" }]) {
        composer.resetRemComposer();
        composer.updateRemComposer(draft);
        const before = composer.getRemComposer();
        edit(failed.id);
        assert.deepEqual(composer.getRemComposer(), before);
        assert.equal(store.getState().messages.at(-1), failed);
        assert.match(store.getState().notice, /send or clear.*Edit/i);
      }
      composer.resetRemComposer();
      edit(failed.id);
      assert.deepEqual(composer.getRemComposer(), { ...first, error: "", replaces: null, unreadEdit: false });
      assert.deepEqual(ids(store), []);
      assert.equal(store.getState().notice, "");
      (await import("./chatDrafts.js")).flushChatDrafts();
      assert.match(data.get("raticode.chatDrafts.v1"), /Review the budget/);
      store.saveRemHomeCache();
      assert.doesNotMatch([...data.values()].join(" "), /budget\.png|notes\.png|pixels/);

      const plain = await fail({ draft: "Just the words" });
      composer.resetRemComposer();
      store.editRemMessage(plain.id);
      // The draft can change between the click and the composer applying the request.
      composer.updateRemComposer(next);
      composer.applyRemComposerRequest(store.getState().composerRequest);
      assert.equal(store.getState().messages.at(-1), plain);
      assert.deepEqual(composer.getRemComposer(), { ...next, error: "", replaces: null, unreadEdit: false });
      composer.resetRemComposer();
      edit(plain.id);
      const restored = composer.getRemComposer();
      assert.deepEqual(restored, { draft: plain.body, attachments: [], screen: null, replyTo: null, error: "", replaces: null, unreadEdit: false });
      const sent = store.sendRemMessage(restored.draft, restored.attachments, null, restored.replyTo, restored.screen);
      await until(() => backend.commands.length, "sending the recovered text");
      const command = backend.commands.shift();
      command.answer(200, {});
      await sent;
      assert.deepEqual(command.body, { body: plain.body, request_id: command.body.request_id });
    } finally { composer.resetRemComposer(); }
  });
});

test("Try again resends only the failed text and leaves the next draft ready to send", async () => {
  await withStore(async (store, backend) => {
    const composer = await import("./remComposer.js");
    composer.resetRemComposer();
    try {
      await store.refreshRemHome();
      const sent = store.sendRemMessage("Just the words");
      await until(() => backend.commands.length, "the original send");
      const first = backend.commands.shift();
      first.answer(503, { error: "Offline" });
      assert.equal(await sent, false);
      composer.updateRemComposer({ draft: "Next message", attachments: [{ id: "next" }],
        screen: { name: "Notes", file: new File(["pixels"], "notes.png") }, replyTo: { id: "quote" } });
      const next = composer.getRemComposer();
      const failed = store.getState().messages.at(-1);
      store.editRemMessage(failed.id);
      composer.applyRemComposerRequest(store.getState().composerRequest);
      store.retryRemMessage(failed.id);
      await until(() => backend.commands.length, "the retry");
      const retry = backend.commands.shift();
      retry.answer(200, {});
      await flush();
      assert.deepEqual(retry.body, first.body);
      assert.equal(composer.getRemComposer(), next);
      assert.equal(store.getState().notice, "");
    } finally { composer.resetRemComposer(); }
  });
});
