import test from "node:test";
import assert from "node:assert/strict";
import { deleteChatDraft, flushChatDrafts, getChatDraft, REM_CHAT_DRAFT_KEY, setChatDraft, threadDraftKey } from "./chatDrafts.js";
import { replyTarget } from "./remRich.js";

const KEY = "raticode.chatDrafts.v1";

// Each test gets its own window and storage, as a new app window would.
function freshWindow(initial = {}) {
  const values = new Map(Object.entries(initial));
  const listeners = {};
  globalThis.window = {
    localStorage: { getItem: key => values.get(key) ?? null, setItem: (key, value) => values.set(key, String(value)), removeItem: key => values.delete(key) },
    addEventListener: (type, listener) => { (listeners[type] ??= []).push(listener); },
    close: type => { for (const listener of listeners[type] ?? []) listener(); },
  };
  return { values, saved: () => JSON.parse(values.get(KEY) ?? "null") };
}

test("Answer task keeps the edit and the answer separate through pagehide and a restart", async () => {
  const { values, saved } = freshWindow();
  const { remComposerFor } = await import("./remComposerState.js?before-answer-reload");
  const question = replyTarget({ id: "task-question-a", body: "Which branch?", running_task: { question: true } });
  const edit = "Check the revised release notes.";
  const composer = remComposerFor();
  composer.update({ draft: edit, replaces: "unread", unreadEdit: true, attachments: [{ name: "notes.txt" }] });
  assert.equal(flushChatDrafts(), true);
  assert.deepEqual(saved(), [[REM_CHAT_DRAFT_KEY, edit]]);
  composer.reply(question);
  assert.equal(composer.read().draft, "");
  window.close("pagehide");
  assert.deepEqual(saved(), [[REM_CHAT_DRAFT_KEY, edit]]);
  composer.update({ draft: "Use dev." });
  window.close("pagehide");
  const reopened = freshWindow(Object.fromEntries(values));
  const restarted = await import("./remComposerState.js?after-answer-reload");
  const box = restarted.remComposerFor();
  assert.equal(box.read().draft, edit);
  assert.equal(box.read().replyTo, null);
  assert.equal(box.read().replaces, null);
  assert.deepEqual(box.read().attachments, []);
  box.reply(question);
  assert.equal(box.read().draft, "Use dev.");
  box.reply({ ...question, id: "task-question-b" });
  assert.equal(box.read().draft, "");
  box.update({ draft: "Try stage." });
  box.cancelReply();
  assert.equal(box.read().draft, edit);
  box.reply(question);
  assert.equal(box.read().draft, "Use dev.");
  box.clear();
  window.close("pagehide");
  assert.equal(box.read().draft, edit);
  assert.deepEqual(reopened.saved(), [[REM_CHAT_DRAFT_KEY, edit]]);
});

test("answer drafts belong to their conversation and are removed with Rem history", async () => {
  const { saved } = freshWindow();
  const { remComposerFor, resetRemComposer } = await import("./remComposerState.js?answer-history");
  const question = replyTarget({ id: "task-question-a", body: "Which branch?", running_task: { question: true } });
  const conversation = remComposerFor("release");
  const main = remComposerFor();
  setChatDraft(threadDraftKey("other"), "Keep this thread");
  conversation.update({ draft: "Conversation edit", replaces: "message" });
  conversation.reply(question);
  conversation.update({ draft: "Use dev." });
  main.reply(question);
  assert.equal(main.read().draft, "");
  main.update({ draft: "Use stage." });
  window.close("pagehide");
  assert.equal(saved().length, 4);
  resetRemComposer();
  window.close("pagehide");
  assert.deepEqual(saved(), [[threadDraftKey("other"), "Keep this thread"]]);
  const fresh = remComposerFor("release");
  fresh.reply(question);
  assert.equal(fresh.read().draft, "");
});

test("saved chat drafts are checked on load and malformed entries are dropped", () => {
  freshWindow({ [KEY]: JSON.stringify([
    ["thread:a", "keep me"], ["thread:b", 42], ["thread:c", ""], [7, "bad key"], "not a pair",
    ["thread:d", "x".repeat(20001)], ["thread:e", "one", "extra"], [REM_CHAT_DRAFT_KEY, "Rem text"],
  ]) });
  assert.equal(getChatDraft(threadDraftKey("a")), "keep me");
  assert.equal(getChatDraft(REM_CHAT_DRAFT_KEY), "Rem text");
  for (const id of ["b", "c", "d", "e"]) assert.equal(getChatDraft(threadDraftKey(id)), "");
  freshWindow({ [KEY]: "{not json" });
  assert.equal(getChatDraft(REM_CHAT_DRAFT_KEY), "");
  freshWindow({ [KEY]: JSON.stringify({ drafts: [] }) });
  assert.equal(getChatDraft(REM_CHAT_DRAFT_KEY), "");
});

test("chat drafts are capped at 20,000 characters and the 50 newest, and an empty composer clears its draft", () => {
  const { saved, values } = freshWindow();
  setChatDraft(threadDraftKey(null), "y".repeat(25000));
  assert.equal(getChatDraft("new-thread").length, 20000);
  for (let index = 0; index < 55; index += 1) setChatDraft(threadDraftKey(`t${index}`), `draft ${index}`);
  assert.equal(values.has(KEY), false, "nothing is written until typing pauses or the window closes");
  window.close("pagehide");
  const entries = saved();
  assert.equal(entries.length, 50);
  assert.deepEqual(entries[0], ["thread:t5", "draft 5"]);
  assert.deepEqual(entries.at(-1), ["thread:t54", "draft 54"]);
  setChatDraft(threadDraftKey("t54"), "");
  deleteChatDraft(threadDraftKey("t53"));
  assert.equal(flushChatDrafts(), true);
  assert.deepEqual(saved().at(-1), ["thread:t52", "draft 52"]);
});

test("a typing pause saves chat drafts without a window close", (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const { saved } = freshWindow();
  setChatDraft(REM_CHAT_DRAFT_KEY, "typed");
  t.mock.timers.tick(499);
  assert.equal(saved(), null, "still typing");
  t.mock.timers.tick(1);
  assert.deepEqual(saved(), [[REM_CHAT_DRAFT_KEY, "typed"]]);
});

test("a failed save is retried instead of claiming the drafts were kept", () => {
  freshWindow();
  let full = true;
  const values = new Map();
  globalThis.window.localStorage = { getItem: () => null, setItem: (key, value) => { if (full) throw Error("quota"); values.set(key, value); }, removeItem: () => {} };
  setChatDraft(REM_CHAT_DRAFT_KEY, "keep trying");
  assert.equal(flushChatDrafts(), false);
  full = false;
  assert.equal(flushChatDrafts(), true);
  assert.deepEqual(JSON.parse(values.get(KEY)), [[REM_CHAT_DRAFT_KEY, "keep trying"]]);
});
