// Read now beside "Waiting for more messages" changes the chat at once: the waiting line
// becomes "Reading your messages" and the messages Rem reads get their double check before
// the backend has answered, or even been asked. A poll from before the read can't bring the
// wait back, and a refusal puts the chat back as it was and says why.
import test from "node:test";
import assert from "node:assert/strict";
import { readCountdown } from "./remRich.js";

const sentAt = new Date().toISOString();
const ask = (id, extra = {}) => ({ id, request_id: id, role: "user", body: `Message ${id}`, created_at: sentAt, ...extra });

// A backend the test answers by hand: polls answer from `server`, and Read now waits until
// the test settles it, so the test sees the chat while the request is out.
function fakeBackend() {
  const due = new Date(Date.now() + 9_000).toISOString();
  const server = {
    version: 1,
    conversation: { id: "rem", turn_state: "waiting", turn_label: "Waiting for more messages", read_due_at: due },
    messages: [],
    waiting: [ask("one"), ask("two")],
  };
  const reads = [];
  const reply = (status, payload) => new Response(JSON.stringify(payload), { status, headers: { "Content-Type": "application/json" } });
  const fetch = async (url, init = {}) => {
    const path = String(url).split("?")[0];
    if (path === "/api/rem/read-now") {
      let settle;
      const answered = new Promise(resolve => { settle = resolve; });
      reads.push({ body: JSON.parse(init.body || "{}"), answer: (status, payload) => settle(reply(status, payload)) });
      return answered;
    }
    if (path === "/api/rem/conversation") {
      const { conversation, messages, waiting, version } = structuredClone(server);
      return reply(200, { conversation, messages, waiting, version: `c${version}` });
    }
    if (path === "/api/rem/tasks") return reply(200, { tasks: [], version: "t1" });
    return reply(200, {});
  };
  return { server, reads, fetch };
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

const flush = () => new Promise(resolve => setTimeout(resolve, 0));
const until = async (check, what) => {
  for (let attempt = 0; attempt < 200; attempt += 1) {
    if (check()) return;
    await flush();
  }
  assert.fail(`Timed out waiting for ${what}`);
};
const unread = store => store.getState().messages.filter(message => message.unread).map(message => message.id);
const readMarks = store => store.getState().messages.filter(message => !message.unread && message.read_at).map(message => message.id);

test("Read now shows Rem reading at once, and a poll from before the read can't bring the wait back", async () => {
  await withStore(async (store, backend) => {
    await store.refreshRemHome();
    assert.equal(store.getState().conversation.turn_state, "waiting");
    assert.deepEqual(unread(store), ["one", "two"]);
    assert.ok(readCountdown(store.getState().conversation) > 0);

    const done = store.readRemNow();
    // Before the backend has answered, or even been asked: Rem reads both, with no countdown.
    const shown = store.getState().conversation;
    assert.equal(shown.turn_state, "replying");
    assert.equal(shown.turn_label, "Reading your messages");
    assert.equal(readCountdown(shown), null);
    assert.equal(shown.pending, undefined, "No Cancel until the backend has the read");
    assert.deepEqual(unread(store), []);
    assert.deepEqual(readMarks(store), ["one", "two"]);
    // A second press while the first is out sends nothing more.
    assert.deepEqual(await store.readRemNow(), []);
    await until(() => backend.reads.length === 1, "the Read now request");
    assert.deepEqual(backend.reads[0].body, {});

    // A poll that still has Rem waiting (a keystroke changed the label) keeps showing the read.
    backend.server.conversation = { id: "rem", turn_state: "waiting", turn_label: "Waiting for you to finish typing" };
    backend.server.version += 1;
    await store.refreshRemHome();
    assert.equal(store.getState().conversation.turn_state, "replying");
    assert.deepEqual(unread(store), []);

    // The backend reads them; what it sends next stands.
    backend.server.conversation = { id: "rem", turn_state: "replying", turn_label: "Reading your messages", pending: "two", batch: ["one", "two"] };
    backend.server.messages = [ask("one", { read_at: sentAt }), ask("two", { read_at: sentAt })];
    backend.server.waiting = [];
    backend.server.version += 1;
    backend.reads[0].answer(200, { read: ["one", "two"] });
    assert.deepEqual(await done, ["one", "two"]);
    assert.equal(store.getState().conversation.pending, "two");
    assert.deepEqual(readMarks(store), ["one", "two"]);
    assert.equal(store.getState().notice, "");
  });
});

test("a refused Read now puts the wait and the unread messages back and says why", async () => {
  await withStore(async (store, backend) => {
    await store.refreshRemHome();
    const before = store.getState().conversation;
    const done = store.readRemNow();
    assert.equal(store.getState().conversation.turn_state, "replying");
    assert.deepEqual(unread(store), []);
    await until(() => backend.reads.length === 1, "the Read now request");
    backend.reads[0].answer(500, { error: "The database is busy." });
    assert.deepEqual(await done, []);
    const conversation = store.getState().conversation;
    assert.equal(conversation.turn_state, "waiting");
    assert.equal(conversation.read_due_at, before.read_due_at, "The countdown comes back");
    assert.deepEqual(unread(store), ["one", "two"]);
    assert.deepEqual(readMarks(store), []);
    assert.match(store.getState().notice, /Rem couldn't read your messages now\. The database is busy\./);
    // Read now works again after a refusal.
    const again = store.readRemNow();
    assert.equal(store.getState().conversation.turn_state, "replying");
    await until(() => backend.reads.length === 2, "the second Read now request");
    backend.reads[1].answer(500, { error: "Still busy." });
    await again;
  });
});

test("Read now marks only the messages Rem reads together", async () => {
  await withStore(async (store, backend) => {
    // A message that shares the screen ends the batch; the one after it waits for the next read.
    backend.server.waiting = [ask("one"), ask("two", { screen_capture: "screen.png" }), ask("three")];
    await store.refreshRemHome();
    const done = store.readRemNow();
    assert.equal(store.getState().conversation.turn_label, "Reading your messages");
    assert.deepEqual(unread(store), ["three"]);
    await until(() => backend.reads.length === 1, "the Read now request");
    backend.reads[0].answer(500, { error: "No." });
    await done;
    assert.deepEqual(unread(store), ["one", "two", "three"]);
  });
});
