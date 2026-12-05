// Rem reads the user's unread messages together once they stop typing, so Rem's message box
// tells the backend they are typing (POST /api/rem/typing). The first keystroke goes at once,
// then at most one every 2 s while typing goes on, plus one at the end of that time so the
// backend knows when typing stopped. It never shows an error and never goes in preview mode.
import test from "node:test";
import assert from "node:assert/strict";

// A window whose timers and clock the test moves by hand, and a backend that records each
// typing note.
async function withStore(run, { failTyping = false } = {}) {
  const previousWindow = globalThis.window;
  const previousFetch = globalThis.fetch;
  const realNow = Date.now;
  let clock = 1_000_000;
  const timers = new Map();
  let nextTimer = 1;
  const host = new EventTarget();
  const data = new Map();
  host.localStorage = { getItem: key => data.get(key) ?? null, setItem: (key, value) => data.set(key, String(value)), removeItem: key => data.delete(key) };
  host.setTimeout = (callback, delay = 0) => { const id = nextTimer++; timers.set(id, { callback, at: clock + delay }); return id; };
  host.clearTimeout = id => { timers.delete(id); };
  globalThis.window = host;
  Date.now = () => clock;
  const notes = [];
  globalThis.fetch = async (url, init = {}) => {
    const path = String(url).split("?")[0];
    const reply = (status, payload) => new Response(JSON.stringify(payload), { status, headers: { "Content-Type": "application/json" } });
    if (path === "/api/rem/typing") {
      notes.push({ at: clock, body: JSON.parse(init.body || "{}") });
      return failTyping ? reply(500, { error: "Typing is broken" }) : reply(200, { typing: true, dictating: Boolean(JSON.parse(init.body || "{}").dictating) });
    }
    if (path === "/api/rem/conversation") return reply(200, { conversation: { id: "rem", turn_state: "idle" }, messages: [] });
    if (path === "/api/rem/tasks") return reply(200, { tasks: [] });
    return reply(200, {});
  };
  // Moves the clock, running each timer that falls due on the way.
  const advance = async ms => {
    const end = clock + ms;
    for (;;) {
      const due = [...timers].filter(([, timer]) => timer.at <= end).sort((a, b) => a[1].at - b[1].at)[0];
      if (!due) break;
      clock = Math.max(clock, due[1].at);
      timers.delete(due[0]);
      due[1].callback();
      await new Promise(resolve => setImmediate(resolve));
    }
    clock = end;
    await new Promise(resolve => setImmediate(resolve));
  };
  const store = await import("./remHomeStore.js");
  store.resetRemHomeStore();
  try {
    await run({ store, notes, advance, at: () => clock });
  } finally {
    store.resetRemHomeStore();
    Date.now = realNow;
    globalThis.window = previousWindow;
    globalThis.fetch = previousFetch;
  }
}

test("the first keystroke tells Rem at once, then at most every 2 s with one at the end", async () => {
  await withStore(async ({ store, notes, advance, at }) => {
    await store.refreshRemHome();
    const start = at();
    store.noteRemTyping();
    await advance(0);
    assert.deepEqual(notes.map(note => note.at - start), [0], "The first keystroke goes at once");
    // Typing every 100 ms for 5 s.
    for (let elapsed = 100; elapsed <= 5000; elapsed += 100) {
      await advance(100);
      store.noteRemTyping();
    }
    await advance(10_000);
    const times = notes.map(note => note.at - start);
    assert.deepEqual(times, [0, 2000, 4000, 6000], "One every 2 s while typing goes on, and one after the last keystroke");
    for (let index = 1; index < times.length; index += 1) assert.ok(times[index] - times[index - 1] >= 2000);
    assert.ok(notes.every(note => JSON.stringify(note.body) === "{}"));
  });
});

test("a single keystroke sends once, and typing again after a quiet spell sends at once", async () => {
  await withStore(async ({ store, notes, advance, at }) => {
    await store.refreshRemHome();
    const start = at();
    store.noteRemTyping();
    await advance(10_000);
    assert.equal(notes.length, 1, "Nothing more goes when the user stopped");
    store.noteRemTyping();
    await advance(0);
    assert.deepEqual(notes.map(note => note.at - start), [0, 10_000]);
  });
});

test("dictating is said when any note in the throttled stretch was dictation", async () => {
  await withStore(async ({ store, notes, advance }) => {
    await store.refreshRemHome();
    store.noteRemTyping({ dictating: true });
    await advance(500);
    store.noteRemTyping();
    store.noteRemTyping({ dictating: true });
    store.noteRemTyping();
    await advance(5000);
    assert.deepEqual(notes.map(note => note.body), [{ dictating: true }, { dictating: true }]);
  });
});

test("typing notes stay quiet: no error, no notice, and none in preview mode or while clearing", async () => {
  await withStore(async ({ store, notes, advance }) => {
    await store.refreshRemHome();
    store.noteRemTyping();
    await advance(5000);
    assert.equal(notes.length, 1);
    assert.equal(store.getState().notice, "", "A failed typing note says nothing");
    assert.equal(store.getState().error, "");
    assert.equal(store.getState().status, "ready");
  }, { failTyping: true });

  await withStore(async ({ store, notes, advance }) => {
    await store.loadRemHomeFixture();
    store.noteRemTyping();
    store.noteRemTyping({ dictating: true });
    await advance(5000);
    assert.equal(notes.length, 0, "Preview mode never tells the backend");
  });

  await withStore(async ({ store, notes, advance }) => {
    await store.refreshRemHome();
    store.noteRemTyping();
    await advance(500);
    // A note waiting for the end of its 2 s doesn't go once the chat is reset.
    store.noteRemTyping();
    store.resetRemHomeStore();
    await advance(5000);
    assert.equal(notes.length, 1);
  });
});

test("a typing note never waits behind a message being sent", async () => {
  await withStore(async ({ store, notes, advance }) => {
    await store.refreshRemHome();
    let release;
    const held = new Promise(resolve => { release = resolve; });
    const fetch = globalThis.fetch;
    globalThis.fetch = async (url, init) => {
      if (String(url) === "/api/rem/messages") { await held; return new Response(JSON.stringify({ accepted: true }), { status: 200, headers: { "Content-Type": "application/json" } }); }
      return fetch(url, init);
    };
    const sent = store.sendRemMessage("First thought");
    await advance(0);
    store.noteRemTyping();
    await advance(0);
    assert.equal(notes.length, 1, "The typing note went while the message was still on its way");
    release();
    assert.equal(await sent, true);
  });
});
