// Done and Archived tasks: Archive all and Archive take tasks out of Done at once and count
// them under Archived tasks, Undo and Move back to Done send them back, and the archived
// tasks themselves load only when the group opens, a page at a time.
import test from "node:test";
import assert from "node:assert/strict";
import { DONE_PAGE, canMoveBackToDone, groupTasks } from "./remHome.js";

const NOW = new Date("2026-12-17T12:00:00.000Z");
const daysAgo = days => new Date(NOW.getTime() - days * 86400000).toISOString();
const finishedTask = (id, days = 1, extra = {}) => ({
  id, title: `Task ${id}`, type: "research", revision: 1, state: "enabled", schedule: { kind: "once" },
  active_run: null, last_run: { id: `${id}-run`, state: "succeeded", finished_at: daysAgo(days) }, ...extra,
});

// A backend the test answers by hand: polls answer from `server`, archived pages from
// `server.archived`, and each command waits until the test settles it.
function fakeBackend() {
  const server = { tasks: [], archived: [], version: 0 };
  const commands = [];
  const reads = [];
  const reply = (status, payload) => new Response(JSON.stringify(payload), { status, headers: { "Content-Type": "application/json" } });
  const fetch = async (url, init = {}) => {
    const [path, search = ""] = String(url).split("?");
    const query = new URLSearchParams(search);
    const method = init.method || "GET";
    if (method === "GET") {
      if (path === "/api/rem/conversation") return reply(200, { conversation: { id: "rem", turn_state: "idle" }, messages: [] });
      if (path === "/api/rem/tasks" && query.get("archived") === "1") {
        reads.push(Object.fromEntries(query));
        const rem = query.get("rem_id");
        const mine = server.archived.filter(task => !rem || (task.rem_id || "rem") === rem);
        const offset = Number(query.get("offset")), limit = Number(query.get("limit"));
        return reply(200, { tasks: structuredClone(mine.slice(offset, offset + limit)), total: mine.length, tickets: {} });
      }
      if (path === "/api/rem/tasks") {
        const counts = {};
        for (const task of server.archived) counts[task.rem_id || "rem"] = (counts[task.rem_id || "rem"] || 0) + 1;
        return reply(200, { tasks: structuredClone(server.tasks), archived: { counts }, version: `v${server.version}` });
      }
      return reply(200, {});
    }
    let settle;
    const answered = new Promise(resolve => { settle = resolve; });
    commands.push({ path, body: JSON.parse(init.body || "{}"), answer: (status, payload) => settle(reply(status, payload)) });
    return answered;
  };
  return { server, commands, reads, fetch };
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
const doneIds = store => groupTasks(store.getState().tasks, NOW).find(group => group.id === "done")?.items.map(item => item.task.id) ?? [];

test("Archive all empties Done at once, counts the tasks as archived and Undo brings them back", async () => {
  await withStore(async (store, backend) => {
    backend.server.tasks = [finishedTask("a", 1), finishedTask("b", 2), finishedTask("c", 3)];
    backend.server.archived = [finishedTask("old", 30, { archived_by: "age" })];
    await store.refreshRemHome();
    assert.deepEqual(doneIds(store), ["a", "b", "c"]);
    assert.equal(store.archivedTotal(store.getState().archived.counts), 1);
    // The poll only counted the archived task: nothing was read page by page.
    assert.equal(backend.reads.length, 0);

    const done = groupTasks(store.getState().tasks, NOW).find(group => group.id === "done");
    const archiving = store.archiveRemTasks(done.items.map(item => item.task));
    // Before the backend answers, Done is empty and the tasks count as archived.
    assert.deepEqual(doneIds(store), []);
    assert.equal(store.archivedTotal(store.getState().archived.counts), 4);
    await until(() => backend.commands.length === 1, "the archive request");
    assert.equal(backend.commands[0].path, "/api/rem/tasks/archive");
    assert.deepEqual(backend.commands[0].body.task_ids, ["a", "b", "c"]);
    assert.notEqual(backend.commands[0].body.archived, false);

    // A poll that still has the old list keeps them out of Done.
    backend.server.version += 1;
    await store.refreshRemHome();
    assert.deepEqual(doneIds(store), []);

    // The backend archives them and its next list agrees; Undo is offered.
    backend.server.archived = [...backend.server.tasks.map(task => ({ ...task, archived_at: NOW.toISOString(), archived_by: "user" })), ...backend.server.archived];
    backend.server.tasks = [];
    backend.server.version += 1;
    backend.commands[0].answer(200, { archived: ["a", "b", "c"], count: 3, skipped: 0 });
    assert.equal(await archiving, true);
    await store.refreshRemHome();
    assert.deepEqual(doneIds(store), []);
    assert.equal(store.archivedTotal(store.getState().archived.counts), 4);
    assert.deepEqual(store.getState().archived.undo, { ids: ["a", "b", "c"] });

    // Undo sends them back to Done: nothing was deleted, only the archive mark changes.
    const restoring = store.restoreRemTasks(store.getState().archived.undo.ids);
    await until(() => backend.commands.length === 2, "the Undo request");
    assert.equal(backend.commands[1].path, "/api/rem/tasks/archive");
    assert.deepEqual(backend.commands[1].body, { ...backend.commands[1].body, task_ids: ["a", "b", "c"], archived: false });
    assert.equal(store.getState().archived.undo, null);
    backend.server.tasks = backend.server.archived.filter(task => task.archived_by === "user").map(task => { const shown = { ...task }; delete shown.archived_at; delete shown.archived_by; return shown; });
    backend.server.archived = backend.server.archived.filter(task => task.archived_by !== "user");
    backend.server.version += 1;
    backend.commands[1].answer(200, { restored: ["a", "b", "c"], count: 3, skipped: 0 });
    assert.equal(await restoring, true);
    assert.deepEqual(doneIds(store), ["a", "b", "c"]);
    assert.equal(store.archivedTotal(store.getState().archived.counts), 1);
  });
});

test("a refused archive puts the tasks back in Done and says why", async () => {
  await withStore(async (store, backend) => {
    backend.server.tasks = [finishedTask("a"), finishedTask("b")];
    await store.refreshRemHome();
    const archiving = store.archiveRemTasks([store.getState().tasks[0]]);
    assert.deepEqual(doneIds(store), ["b"]);
    await until(() => backend.commands.length === 1, "the archive request");
    backend.commands[0].answer(400, { detail: "task_ids must be a list" });
    assert.equal(await archiving, null);
    await until(() => doneIds(store).length === 2, "task a back in Done");
    assert.deepEqual(doneIds(store), ["a", "b"]);
    assert.match(store.getState().sideNotice, /Couldn't archive that task/);
  });
});

test("archived tasks load only when asked, a page at a time, for the Rem picked", async () => {
  await withStore(async (store, backend) => {
    backend.server.archived = Array.from({ length: 120 }, (_, index) => finishedTask(`old-${index}`, 8 + index, { rem_id: index % 4 ? "rem" : "cody", archived_by: "age" }));
    await store.refreshRemHome();
    assert.equal(store.archivedTotal(store.getState().archived.counts), 120);
    assert.equal(store.archivedTotal(store.getState().archived.counts, "cody"), 30);
    assert.equal(backend.reads.length, 0);

    await store.loadArchivedTasks(null);
    assert.deepEqual(backend.reads, [{ archived: "1", offset: "0", limit: String(store.ARCHIVED_PAGE) }]);
    assert.equal(store.getState().archived.items.length, store.ARCHIVED_PAGE);
    assert.equal(store.getState().archived.total, 120);
    assert.equal(store.getState().archived.items[0].id, "old-0");

    // Show more reads the next page only and adds it below.
    await store.loadArchivedTasks(null, { more: true });
    assert.deepEqual(backend.reads.at(-1), { archived: "1", offset: String(store.ARCHIVED_PAGE), limit: String(store.ARCHIVED_PAGE) });
    assert.equal(store.getState().archived.items.length, store.ARCHIVED_PAGE * 2);
    assert.equal(new Set(store.getState().archived.items.map(task => task.id)).size, store.ARCHIVED_PAGE * 2);

    // Another Rem picked reads its own archived tasks from the start.
    await store.loadArchivedTasks("cody");
    assert.deepEqual(backend.reads.at(-1), { archived: "1", offset: "0", limit: String(store.ARCHIVED_PAGE), rem_id: "cody" });
    assert.equal(store.getState().archived.items.length, 30);
    assert.ok(store.getState().archived.items.every(task => task.rem_id === "cody"));

    // Closing the group lets the loaded tasks go.
    store.closeArchivedTasks();
    assert.deepEqual(store.getState().archived.items, []);
    assert.equal(store.archivedTotal(store.getState().archived.counts), 120);
  });
});

test("Done shows a page of rows and only tasks the user archived this week can move back", () => {
  assert.equal(DONE_PAGE, 50);
  assert.equal(canMoveBackToDone(finishedTask("mine", 2, { archived_by: "user" }), NOW), true);
  assert.equal(canMoveBackToDone(finishedTask("old", 9, { archived_by: "user" }), NOW), false);
  assert.equal(canMoveBackToDone(finishedTask("aged", 9, { archived_by: "age" }), NOW), false);
});
