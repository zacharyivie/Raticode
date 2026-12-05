// The first poll after the window opens reads every task's thread. Sent all at once
// for about 1,350 tasks, they filled Chromium's limit on one page's open requests, so
// every other request from the window failed, including the code Rem's view loads on
// demand. The poll now reads a few threads at a time and still reads them all.
import test from "node:test";
import assert from "node:assert/strict";

const FINISHED = "2026-11-28T12:00:00.000Z";
const task = index => ({
  id: `task-${index}`, title: `Task ${index}`, type: "maintain", revision: 1, state: "enabled", schedule: { kind: "daily" },
  active_run: null,
  last_run: { id: `run-${index}`, state: "succeeded", needs_user: false, finished_at: FINISHED, thread_id: `thread-${index}`, ...(index % 4 === 0 ? { verification_thread_id: `check-${index}` } : {}) },
});

async function withStore(tasks, run) {
  const previousWindow = globalThis.window;
  const previousFetch = globalThis.fetch;
  const host = new EventTarget();
  const data = new Map();
  host.localStorage = { getItem: key => data.get(key) ?? null, setItem: (key, value) => data.set(key, String(value)), removeItem: key => data.delete(key) };
  globalThis.window = host;
  const reads = [];
  let open = 0;
  let mostOpen = 0;
  const reply = payload => new Response(JSON.stringify(payload), { status: 200, headers: { "Content-Type": "application/json" } });
  globalThis.fetch = async url => {
    const path = String(url).split("?")[0];
    if (path === "/api/rem/conversation") return reply({ conversation: { id: "rem", turn_state: "idle" }, messages: [] });
    if (path === "/api/rem/tasks") return reply({ tasks, version: "t1" });
    if (!path.startsWith("/api/rem/threads/")) return reply({});
    reads.push(path.slice("/api/rem/threads/".length));
    open += 1;
    mostOpen = Math.max(mostOpen, open);
    // Answer later, so reads that start together are all open at the same time.
    await new Promise(resolve => setTimeout(resolve, 2));
    open -= 1;
    return reply({ unchanged: true });
  };
  const store = await import("./remHomeStore.js");
  store.resetRemHomeStore();
  try {
    await run(store, { reads, mostOpen: () => mostOpen });
  } finally {
    store.resetRemHomeStore();
    globalThis.window = previousWindow;
    globalThis.fetch = previousFetch;
  }
}

test("the first poll reads every task thread, a few at a time, and later polls skip finished ones", async () => {
  const tasks = Array.from({ length: 60 }, (_, index) => task(index));
  await withStore(tasks, async (store, backend) => {
    await store.refreshRemHome();
    const expected = tasks.flatMap(item => [item.last_run.thread_id, item.last_run.verification_thread_id].filter(Boolean));
    assert.deepEqual([...backend.reads].sort(), [...expected].sort(), "every task thread is read once");
    assert.ok(backend.mostOpen() <= store.THREAD_SYNC_LIMIT, `at most ${store.THREAD_SYNC_LIMIT} reads were open at once, saw ${backend.mostOpen()}`);
    assert.ok(backend.mostOpen() > 1, "reads still overlap");

    // Finished runs already read aren't read again.
    backend.reads.length = 0;
    await store.refreshRemHome();
    assert.deepEqual(backend.reads, []);
  });
});

test("settleInTurns keeps each outcome in order and never runs more than the limit", async () => {
  const { settleInTurns } = await import("./remHomeStore.js");
  let open = 0;
  let mostOpen = 0;
  const outcomes = await settleInTurns([1, 2, 3, 4, 5, 6, 7], 3, async value => {
    open += 1;
    mostOpen = Math.max(mostOpen, open);
    await new Promise(resolve => setTimeout(resolve, value % 3));
    open -= 1;
    if (value === 5) throw new Error("five failed");
    return value * 10;
  });
  assert.equal(mostOpen, 3);
  assert.deepEqual(outcomes.map(item => item.status), ["fulfilled", "fulfilled", "fulfilled", "fulfilled", "rejected", "fulfilled", "fulfilled"]);
  assert.deepEqual(outcomes.filter(item => item.status === "fulfilled").map(item => item.value), [10, 20, 30, 40, 60, 70]);
  assert.equal(outcomes[4].reason.message, "five failed");
  assert.deepEqual(await settleInTurns([], 6, async () => 1), []);
});
