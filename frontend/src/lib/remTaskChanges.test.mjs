// A poll of Rem's task list brings only the tasks that changed, and the window's copy of the
// chat is saved however much run history the tasks carry.
import test from "node:test";
import assert from "node:assert/strict";

const at = "2026-12-22T10:00:00.000Z";
const task = (id, extra = {}) => ({ id, title: `Task ${id}`, type: "develop", revision: 1, state: "enabled", schedule: { kind: "once" }, active_run: null, last_run: null, recent_runs: [], ...extra });
const run = (id, extra = {}) => ({ id, state: "succeeded", finished_at: at, ...extra });
const said = (id, extra = {}) => ({ id, request_id: id, role: "rem", body: `Message ${id}`, created_at: at, ...extra });

// A backend that keeps every task list it sent and answers ?changes=1 the way
// rem_task_list.changes does. `changes: false` is an older backend, which ignores it.
function fakeBackend() {
  const server = { conversation: { id: "conv-1", turn_state: "idle" }, messages: [], tasks: [], version: 1, changes: true, base: "" };
  const sent = new Map();
  const asked = [];
  const answers = [];
  const reply = payload => new Response(JSON.stringify(payload), { status: 200, headers: { "Content-Type": "application/json" } });
  const listTasks = (query, known) => {
    const version = `t${server.version}`;
    const tasks = structuredClone(server.tasks);
    sent.set(version, tasks);
    if (known === version) return { unchanged: true, version };
    const held = sent.get(known);
    if (!server.changes || query.get("changes") !== "1" || !held) return { tasks, version };
    const before = new Map(held.map(item => [item.id, JSON.stringify(item)]));
    return { base: server.base || known, changed: tasks.filter(item => before.get(item.id) !== JSON.stringify(item)), order: tasks.map(item => item.id), version };
  };
  const fetch = async (url, init = {}) => {
    const [path, query = ""] = String(url).split("?");
    if ((init.method || "GET") !== "GET") return new Promise(() => {});
    if (path === "/api/rem/conversation") return reply({ conversation: server.conversation, messages: server.messages, waiting: [], earlier: 5, version: `c${server.version}` });
    if (path !== "/api/rem/tasks") return reply({});
    const answer = listTasks(new URLSearchParams(query), new Headers(init.headers).get("X-Gofer-Known") || "");
    asked.push(query);
    answers.push(answer);
    return reply(answer);
  };
  return { server, asked, answers, fetch };
}

async function withStore(work) {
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
    await work(store, backend, data);
  } finally {
    store.resetRemHomeStore();
    globalThis.window = previousWindow;
    globalThis.fetch = previousFetch;
  }
}

test("a poll reads only the changed tasks and every other task keeps its object", async () => {
  await withStore(async (store, backend) => {
    backend.server.tasks = [task("a"), task("b"), task("c")];
    await store.refreshRemHome();
    const [a, , c] = store.getState().tasks;

    backend.server.tasks = [task("a"), task("c"), task("b", { active_run: { id: "b-run", state: "executing", phase_label: "Running checks" } })];
    backend.server.version += 1;
    await store.refreshRemHome();
    assert.deepEqual(backend.answers.at(-1).changed.map(item => item.id), ["b"], "only the changed task was sent");
    const shown = store.getState().tasks;
    assert.deepEqual(shown, backend.server.tasks);
    assert.equal(shown[0], a);
    assert.equal(shown[1], c);

    // A deleted task and a new one, counted from the version the window holds now.
    backend.server.tasks = [task("c"), task("d")];
    backend.server.version += 1;
    await store.refreshRemHome();
    assert.deepEqual(backend.answers.at(-1).changed.map(item => item.id), ["d"]);
    assert.deepEqual(store.getState().tasks, backend.server.tasks);
  });
});

test("a dismissed update stays hidden while other tasks' changes arrive", async () => {
  await withStore(async (store, backend) => {
    backend.server.tasks = [task("a", { last_run: run("a-run", { state: "failed" }) }), task("b")];
    await store.refreshRemHome();
    void store.acknowledgeRemRun(store.getState().tasks[0]);
    assert.equal(store.getState().tasks[0].last_run.acknowledged, true);

    backend.server.tasks = [backend.server.tasks[0], task("b", { title: "Renamed" })];
    backend.server.version += 1;
    await store.refreshRemHome();
    assert.deepEqual(backend.answers.at(-1).changed.map(item => item.id), ["b"]);
    assert.equal(store.getState().tasks[0].last_run.acknowledged, true);
    assert.equal(store.getState().tasks[1].title, "Renamed");
  });
});

test("changes that don't fit the list held here are dropped for the whole list, and older backends still work", async () => {
  await withStore(async (store, backend) => {
    backend.server.tasks = [task("a"), task("b")];
    await store.refreshRemHome();
    backend.server.base = "another-list";
    backend.server.tasks = [task("a", { title: "Changed" }), task("b")];
    backend.server.version += 1;
    await store.refreshRemHome();
    assert.deepEqual(backend.asked, ["", "changes=1", ""], "the whole list is read again at once");
    assert.deepEqual(store.getState().tasks, backend.server.tasks);

    backend.server.changes = false;
    backend.server.tasks = [task("b"), task("e")];
    backend.server.version += 1;
    await store.refreshRemHome();
    assert.deepEqual(store.getState().tasks, backend.server.tasks);
  });
});

test("the chat is kept for the next start when its tasks carry long run histories", async () => {
  await withStore(async (store, backend, data) => {
    // As in a store used for months: each run carries tens of kilobytes the chat never draws.
    const long = "x".repeat(20_000);
    const history = id => Array.from({ length: 4 }, (_, index) => run(`${id}-run-${index}`, { proving_test: { output: long }, project_check: { output: long }, tickets: [] }));
    const busy = id => { const runs = history(id); return task(id, { last_run: runs[0], recent_runs: runs, message_id: id }); };
    backend.server.tasks = [...Array.from({ length: 60 }, (_, index) => busy(`t${index}`)), task("nightly", { next_occurrence_at: "2026-12-23T04:00:00Z" })];
    backend.server.messages = Array.from({ length: 60 }, (_, index) => said(`m${index}`, { work: { task_id: `t${index}`, run_id: `t${index}-run-0`, state: "succeeded" } }));
    await store.refreshRemHome();
    assert.ok(JSON.stringify(backend.server.tasks).length > 5 * store.REM_HOME_CACHE_LIMIT);

    assert.equal(store.saveRemHomeCache(), true);
    const text = data.get(store.REM_HOME_CACHE_KEY);
    assert.ok(text.length <= store.REM_HOME_CACHE_LIMIT);
    store.resetRemHomeStore();
    data.set(store.REM_HOME_CACHE_KEY, text);
    assert.equal(store.restoreRemHomeCache(), true);
    const shown = store.getState();
    assert.equal(shown.messages.length, 60, "every message is there before the backend answers");
    assert.equal(shown.earlier, 5);
    assert.ok(shown.tasks.some(item => item.id === "nightly"));
    assert.equal(shown.tasks.find(item => item.id === "t3").last_run.state, "succeeded");

    // The first answer brings the details back.
    await store.refreshRemHome();
    assert.deepEqual(store.getState().tasks, backend.server.tasks);
  });
});

test("task progress saves the copy rarely, a new message soon, and closing the window at once", async () => {
  await withStore(async (store, backend, data) => {
    const host = globalThis.window;
    const held = new Map();
    let nextId = 0;
    host.setTimeout = (save, delay) => { held.set(++nextId, { save, delay }); return nextId; };
    host.clearTimeout = id => held.delete(id);
    const delays = () => [...held.values()].map(item => item.delay);
    backend.server.messages = [said("m1")];
    backend.server.tasks = [task("a")];
    await store.refreshRemHome();
    assert.deepEqual(delays(), [1500]);
    for (const item of [...held.values()]) item.save();
    held.clear();

    // A run's progress alone waits; a message arriving meanwhile brings the save forward.
    backend.server.tasks = [task("a", { title: "Step 2" })];
    backend.server.version += 1;
    await store.refreshRemHome();
    assert.deepEqual(delays(), [30_000]);
    backend.server.messages = [said("m1"), said("m2")];
    backend.server.version += 1;
    await store.refreshRemHome();
    assert.deepEqual(delays(), [1500]);
    [...held.values()][0].save();
    held.clear();

    backend.server.tasks = [task("a", { title: "Step 3" })];
    backend.server.version += 1;
    await store.refreshRemHome();
    assert.equal(JSON.parse(data.get(store.REM_HOME_CACHE_KEY)).tasks[0].title, "Step 2");
    host.dispatchEvent(new Event("pagehide"));
    assert.equal(JSON.parse(data.get(store.REM_HOME_CACHE_KEY)).tasks[0].title, "Step 3");
    assert.equal(held.size, 0, "nothing is left to save");
  });
});

test("a chat too long for the copy keeps its newest messages with their replies and tasks", async () => {
  const { chatCopyText } = await import("./remChatCopy.js");
  const body = "y".repeat(1000);
  const messages = Array.from({ length: 20 }, (_, index) => said(`m${index}`, { body, work: { task_id: `t${index}` }, screen: "never saved" }));
  const entry = {
    version: 1, earlier: 3, messages: [...messages, said("late", { waiting: true })],
    replyExtras: messages.map(message => said(`${message.id}-reply`, { reply_root: message.id, body })),
    tasks: [...messages.map((_, index) => task(`t${index}`, { last_run: run(`r${index}`) })), task("running", { active_run: { id: "r", state: "executing" } }), task("unnamed", { last_run: run("old") })],
  };
  const text = chatCopyText(entry, 14_000);
  assert.ok(text.length <= 14_000 && text.length > 11_000, `${text.length} characters`);
  const copy = JSON.parse(text);
  const kept = copy.messages.map(message => message.id);
  assert.ok(kept.length > 2 && kept.length < 21);
  assert.deepEqual(kept, entry.messages.slice(-kept.length).map(message => message.id));
  assert.equal(copy.earlier, 3 + entry.messages.length - kept.length);
  assert.deepEqual(copy.replyExtras.map(message => message.reply_root), kept.filter(id => id !== "late"));
  assert.deepEqual(copy.tasks.map(item => item.id), [...kept.filter(id => id !== "late").map(id => id.replace("m", "t")), "running"]);
  assert.equal(copy.messages[0].screen, undefined);
  assert.equal(JSON.parse(chatCopyText(entry, 1_000_000)).tasks.length, entry.tasks.length, "with room, nothing is left out");
  assert.equal(chatCopyText(entry, 300), null);
});
