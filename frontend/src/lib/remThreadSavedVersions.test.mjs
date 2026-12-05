// Each poll reads the task threads named by Rem's tasks. Before, every start read all of
// them again (about 1,350 on the user's desktop) because the versions that let a poll
// skip a finished thread lived only in memory, and each changed thread parsed and
// rewrote the whole thread index. The versions are now saved with each thread's copy,
// and a poll writes the index once.
import test from "node:test";
import assert from "node:assert/strict";

const INDEX = "gofer-flow-chat-threads";
const FINISHED = "2026-11-28T12:00:00.000Z";
const runVersion = run => JSON.stringify([run.state, run.epoch, run.finished_at]);
const task = (index, finishedAt = FINISHED) => ({
  id: `task-${index}`, title: `Task ${index}`, type: "maintain", revision: 1, state: "enabled", schedule: { kind: "daily" },
  active_run: null,
  last_run: { id: `run-${index}`, state: "succeeded", epoch: 1, needs_user: false, finished_at: finishedAt, thread_id: `thread-${index}` },
});
const snapshot = (id, version) => ({
  version,
  running: false,
  metadata: { id, title: `Worker ${id}`, managedRunId: `run-${id}`, managedRole: "execute", projectRoot: "/project", updatedAt: FINISHED },
  messages: [{ id: `${id}-final`, role: "assistant", kind: "final", body: `Done (${version}).` }],
});

// One window's storage and backend, kept across store starts like a restarted app.
function desktop() {
  const data = new Map();
  const indexWrites = [];
  const reads = [];
  const backend = { tasks: [], threadVersion: id => `v1-${id}` };
  const host = new EventTarget();
  host.localStorage = {
    getItem: key => data.get(key) ?? null,
    setItem: (key, value) => { if (key === INDEX) indexWrites.push(value); data.set(key, String(value)); },
    removeItem: key => data.delete(key),
  };
  const reply = payload => new Response(JSON.stringify(payload), { status: 200, headers: { "Content-Type": "application/json" } });
  const fetch = async (url, init = {}) => {
    const path = String(url).split("?")[0];
    if (path === "/api/rem/conversation") return reply({ conversation: { id: "rem", turn_state: "idle" }, messages: [] });
    if (path === "/api/rem/tasks") return reply({ tasks: backend.tasks, version: `t-${backend.tasks.length}` });
    if (!path.startsWith("/api/rem/threads/")) return reply({});
    const id = decodeURIComponent(path.slice("/api/rem/threads/".length));
    const known = init.headers?.["X-Gofer-Known"] || "";
    reads.push({ id, known });
    const version = backend.threadVersion(id);
    return reply(known === version ? { unchanged: true } : snapshot(id, version));
  };
  return { data, indexWrites, reads, backend, host, fetch };
}

// Starts a fresh copy of the store module, as a restarted window would.
let starts = 0;
async function startStore(machine) {
  globalThis.window = machine.host;
  globalThis.fetch = machine.fetch;
  const store = await import(`./remHomeStore.js?start=${++starts}`);
  store.resetRemHomeStore();
  return store;
}

test("a restarted store doesn't read finished task threads again, and reads changed ones with their saved version", async () => {
  const previousWindow = globalThis.window;
  const previousFetch = globalThis.fetch;
  try {
    const machine = desktop();
    machine.backend.tasks = Array.from({ length: 1000 }, (_, index) => task(index));
    const first = await startStore(machine);
    await first.refreshRemHome();
    assert.equal(machine.reads.length, 1000, "the first start reads every thread");
    const saved = JSON.parse(machine.data.get("gofer-flow-chat-thread-meta:thread-7"));
    assert.deepEqual(saved.remVersions, { thread: "v1-thread-7", run: runVersion(machine.backend.tasks[7].last_run) });
    assert.equal(JSON.parse(machine.data.get(INDEX)).length, 1000);
    first.resetRemHomeStore();

    // Started again with nothing changed: no thread is requested.
    machine.reads.length = 0;
    const second = await startStore(machine);
    await second.refreshRemHome();
    assert.deepEqual(machine.reads, [], "no GET /api/rem/threads/{id} on the first poll");
    second.resetRemHomeStore();

    // Thread 3's run finished again and thread 5's copy was removed: both are read.
    // Thread 3 sends its saved version, so an unchanged thread costs nothing.
    machine.backend.tasks[3] = task(3, "2026-11-29T08:00:00.000Z");
    machine.data.delete("gofer-flow-chat-thread-meta:thread-5");
    machine.reads.length = 0;
    const third = await startStore(machine);
    await third.refreshRemHome();
    assert.deepEqual(machine.reads.sort((a, b) => a.id.localeCompare(b.id)), [
      { id: "thread-3", known: "v1-thread-3" },
      { id: "thread-5", known: "" },
    ]);
    assert.equal(JSON.parse(machine.data.get("gofer-flow-chat-thread-meta:thread-3")).remVersions.run, runVersion(machine.backend.tasks[3].last_run));
    assert.ok(machine.data.has("gofer-flow-chat-thread-meta:thread-5"), "the removed copy is restored");

    // Neither is read again on the next poll.
    machine.reads.length = 0;
    await third.refreshRemHome();
    assert.deepEqual(machine.reads, []);
    third.resetRemHomeStore();
  } finally {
    globalThis.window = previousWindow;
    globalThis.fetch = previousFetch;
  }
});

test("a poll that changes 500 threads writes the thread index once", async () => {
  const previousWindow = globalThis.window;
  const previousFetch = globalThis.fetch;
  try {
    const machine = desktop();
    machine.data.set(INDEX, JSON.stringify([{ id: "mine", updatedAt: FINISHED, scopeIndexed: true }]));
    machine.data.set("gofer-flow-chat-thread-meta:mine", JSON.stringify({ id: "mine", title: "My own thread", updatedAt: FINISHED }));
    machine.backend.tasks = Array.from({ length: 500 }, (_, index) => task(index));
    const store = await startStore(machine);
    await store.refreshRemHome();
    assert.equal(machine.reads.length, 500);
    assert.ok(machine.indexWrites.length <= 1, `the index was written ${machine.indexWrites.length} times`);
    const index = JSON.parse(machine.data.get(INDEX));
    assert.equal(index.length, 501);
    assert.deepEqual(new Set(index.map(entry => entry.id)), new Set(["mine", ...machine.backend.tasks.map(item => item.last_run.thread_id)]));

    // The same 500 threads changing again replace their entries instead of adding more.
    machine.backend.threadVersion = id => `v2-${id}`;
    machine.backend.tasks = Array.from({ length: 500 }, (_, index) => task(index, "2026-11-29T08:00:00.000Z"));
    machine.indexWrites.length = 0;
    await store.refreshRemHome();
    assert.equal(machine.indexWrites.length, 1);
    assert.equal(JSON.parse(machine.data.get(INDEX)).length, 501);
    store.resetRemHomeStore();
  } finally {
    globalThis.window = previousWindow;
    globalThis.fetch = previousFetch;
  }
});
