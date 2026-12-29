// Words said aloud through RT Computer Use's live voice reach Rem marked as voice, and the
// voice session gets Rem's reply to show on the bar (sendRemVoiceMessage).
import test from "node:test";
import assert from "node:assert/strict";

const at = "2026-12-20T09:00:00+00:00";

async function withStore(run) {
  const previousWindow = globalThis.window;
  const previousFetch = globalThis.fetch;
  const host = new EventTarget();
  const data = new Map();
  host.localStorage = { getItem: key => data.get(key) ?? null, setItem: (key, value) => data.set(key, String(value)), removeItem: key => data.delete(key) };
  host.setTimeout = setTimeout;
  host.clearTimeout = clearTimeout;
  globalThis.window = host;
  const sent = [];
  let messages = [];
  const reply = (status, payload) => new Response(JSON.stringify(payload), { status, headers: { "Content-Type": "application/json" } });
  globalThis.fetch = async (url, options = {}) => {
    const [path] = String(url).split("?");
    if (path === "/api/rem/messages" && options.method === "POST") {
      const body = JSON.parse(options.body);
      sent.push(body);
      return body.body === "refused" ? reply(400, { error: "No." }) : reply(200, { accepted: true, request_id: body.request_id });
    }
    if (path === "/api/rem/conversation") return reply(200, { conversation: { id: "rem" }, messages, version: `c${messages.length}` });
    if (path === "/api/rem/tasks") return reply(200, { tasks: [], version: "t1" });
    return reply(200, {});
  };
  const store = await import("./remHomeStore.js");
  store.resetRemHomeStore();
  try {
    await run(store, { sent, setMessages: next => { messages = next; } });
  } finally {
    store.resetRemHomeStore();
    globalThis.window = previousWindow;
    globalThis.fetch = previousFetch;
  }
}

test("live voice words go to Rem marked as said aloud, and Rem's reply comes back for the bar", async () => {
  await withStore(async (store, backend) => {
    await store.refreshRemHome();
    const answer = store.sendRemVoiceMessage("open steam and launch skyrim", { replyTimeoutMs: 5000 });
    for (let i = 0; i < 200 && !backend.sent.length; i++) await new Promise(resolve => setTimeout(resolve, 5));
    const [payload] = backend.sent;
    assert.equal(payload.voice, true);
    assert.equal(payload.body, "open steam and launch skyrim");
    backend.setMessages([
      { id: payload.request_id, role: "user", body: payload.body, created_at: at, source: "voice" },
      { id: `reply-${payload.request_id}`, role: "rem", body: "Added to RT Computer Use's queue.", created_at: at },
    ]);
    await new Promise(resolve => setTimeout(resolve, 5));
    await store.refreshRemHome();
    assert.equal(await answer, "Added to RT Computer Use's queue.");
  });
});

test("words Rem refused come back as not sent, and a slow reply as an empty one", async () => {
  await withStore(async store => {
    await store.refreshRemHome();
    assert.equal(await store.sendRemVoiceMessage("refused", { replyTimeoutMs: 5000 }), false);
    assert.equal(await store.sendRemVoiceMessage("what time is it", { replyTimeoutMs: 20 }), "");
  });
});

test("every phrase names its live voice session, so Rem keeps the session in one conversation", async () => {
  await withStore(async (store, backend) => {
    await store.refreshRemHome();
    await store.sendRemVoiceMessage("open steam", { replyTimeoutMs: 20, session: "session-a" });
    await store.sendRemVoiceMessage("launch skyrim", { replyTimeoutMs: 20, session: "session-a" });
    await store.sendRemVoiceMessage("open my notes", { replyTimeoutMs: 20, session: "session-b" });
    assert.deepEqual(backend.sent.map(({ body, voice, voice_session }) => [body, voice, voice_session]), [
      ["open steam", true, "session-a"],
      ["launch skyrim", true, "session-a"],
      ["open my notes", true, "session-b"],
    ]);
  });
});

test("a phone turn goes with the screened voice message and stays out of later messages", async () => {
  await withStore(async (store, backend) => {
    await store.refreshRemHome();
    await store.sendRemVoiceMessage("call my brother", { replyTimeoutMs: 20, session: "session-a", phoneTurn: "one" });
    await store.sendRemVoiceMessage("hello", { replyTimeoutMs: 20, session: "session-a" });
    assert.deepEqual(backend.sent.map(message => message.phone_turn), ["one", undefined]);
  });
});
