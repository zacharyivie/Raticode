// A poll that finds Rem's database busy (503 with Retry-After) keeps what the app shows
// and sets no error; the next poll asks again.
import test from "node:test";
import assert from "node:assert/strict";

const at = "2026-12-11T09:00:00+00:00";

function fakeBackend() {
  let busy = false;
  const reply = (status, payload, headers = {}) => new Response(JSON.stringify(payload), { status, headers: { "Content-Type": "application/json", ...headers } });
  const fetch = async url => {
    const [path] = String(url).split("?");
    if (busy && (path === "/api/rem/conversation" || path === "/api/rem/tasks")) {
      return reply(503, { error: "Raticode's database is busy. Try again shortly." }, { "Retry-After": "5" });
    }
    if (path === "/api/rem/conversation") {
      return reply(200, { conversation: { id: "rem" }, messages: [{ id: "m1", role: "assistant", body: "Hello", created_at: at }], version: "c1" });
    }
    if (path === "/api/rem/tasks") return reply(200, { tasks: [], version: "t1" });
    return reply(200, {});
  };
  return { fetch, setBusy: value => { busy = value; } };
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

test("a 503 poll after a ready state keeps the state ready with no error", async () => {
  await withStore(async (store, backend) => {
    await store.refreshRemHome();
    const ready = store.getState();
    assert.equal(ready.status, "ready");
    assert.deepEqual(ready.messages.map(message => message.id), ["m1"]);

    backend.setBusy(true);
    await store.refreshRemHome();
    const busy = store.getState();
    assert.equal(busy.status, "ready");
    assert.equal(busy.error, "");
    assert.equal(busy.messages, ready.messages, "the chat shown is kept as it was");

    backend.setBusy(false);
    await store.refreshRemHome();
    assert.equal(store.getState().status, "ready");
    assert.equal(store.getState().error, "");
  });
});

test("a 500 poll after a ready state still shows its error", async () => {
  await withStore(async (store, backend) => {
    await store.refreshRemHome();
    const fetch = globalThis.fetch;
    globalThis.fetch = async url => (String(url).includes("/api/rem/conversation")
      ? new Response(JSON.stringify({ error: "Raticode hit an unexpected error." }), { status: 500, headers: { "Content-Type": "application/json" } })
      : fetch(url));
    await store.refreshRemHome();
    assert.equal(store.getState().status, "ready");
    assert.equal(store.getState().error, "Raticode hit an unexpected error.");
    globalThis.fetch = backend.fetch;
  });
});
