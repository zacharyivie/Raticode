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

    const restored = [];
    const taking = store.takeBackRemMessage("u1", { restoreComposer: back => restored.push(back) });
    // Before the backend is asked, the message is gone and its words wait for the box.
    assert.deepEqual(ids(store), ["m1", "r1", "u2"]);
    assert.equal(store.getState().composerRequest.text, "Message u1");
    assert.equal(store.getState().composerRequest.keep, true);
    await until(() => backend.commands.length === 1, "the take-back request");
    // A poll from before the backend answered can't bring it back.
    backend.server.version += 1;
    await store.refreshRemHome();
    assert.deepEqual(ids(store), ["m1", "r1", "u2"]);

    backend.commands[0].answer(409, { error: "Rem has already read that message." });
    assert.equal(await taking, false);
    assert.deepEqual(ids(store), ["m1", "r1", "u1", "u2"]);
    assert.equal(restored.length, 1);
    assert.equal(restored[0].text, "Message u1");
    assert.match(store.getState().notice, /Couldn't take the message back\. Rem has already read that message\./);

    // Taken back for good: it stays gone after the backend agrees and through later polls.
    const again = store.takeBackRemMessage("u2");
    await until(() => backend.commands.length === 2, "the second take-back request");
    backend.commands[1].answer(200, { taken_back: said("u2") });
    assert.equal(await again, true);
    backend.server.version += 1;
    await store.refreshRemHome();
    assert.equal(ids(store).includes("u2"), false);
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
