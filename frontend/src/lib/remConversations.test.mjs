import assert from "node:assert/strict";
import { test } from "node:test";
import { replyGroups } from "./remHome.js";
import { collapsedConversationGroups, conversationThreadMessages, filterConversationThreads, groupConversationThreads, mineConversationsOnly, needsThreadLoad, saveMineConversationsOnly, selfWorkLine, threadHasRem, threadIsMine, threadPeople, threadsReadInChat, toggleConversationGroup, windowAttentive } from "./remConversations.js";

test("conversation threads list pinned, then unread, then read, newest activity first", () => {
  const groups = groupConversationThreads([
    { id: "a", seq: 5 },
    { id: "b", seq: 9, unread: true },
    { id: "c", seq: 7, pinned: true, unread: true },
    { id: "d", seq: 8 },
    { id: "e", seq: 12, unread: true },
    { title: "no id" },
  ]);
  assert.deepEqual(groups.pinned.map(thread => thread.id), ["c"]);
  assert.deepEqual(groups.unread.map(thread => thread.id), ["e", "b"]);
  assert.deepEqual(groups.read.map(thread => thread.id), ["d", "a"]);
  assert.deepEqual(groups.forYou, []);
});

test("unread threads you started or replied in list in For you, read ones in Read, and new activity brings them back to For you", () => {
  const ids = list => list.map(thread => thread.id);
  const threads = [
    { id: "mine", seq: 9, unread: true, for_you: true },
    { id: "rems", seq: 8, unread: true },
    { id: "older-mine", seq: 4, unread: true, for_you: true },
    { id: "pinned-mine", seq: 7, unread: true, for_you: true, pinned: true },
    { id: "read-mine", seq: 6 },
  ];
  const groups = groupConversationThreads(threads);
  assert.deepEqual([ids(groups.pinned), ids(groups.forYou), ids(groups.unread), ids(groups.read)],
    [["pinned-mine"], ["mine", "older-mine"], ["rems"], ["read-mine"]]);
  // Read, the desktop sends it with neither flag: it goes to Read, not back to Unread.
  const read = groupConversationThreads(threads.map(thread => thread.id === "mine" ? { ...thread, unread: false, for_you: false } : thread));
  assert.deepEqual([ids(read.forYou), ids(read.unread), ids(read.read)], [["older-mine"], ["rems"], ["mine", "read-mine"]]);
  // A new message in it: unread and yours again, so For you, first.
  const again = groupConversationThreads(threads.map(thread => thread.id === "read-mine" ? { ...thread, seq: 12, unread: true, for_you: true } : thread));
  assert.deepEqual([ids(again.forYou), ids(again.unread)], [["read-mine", "mine", "older-mine"], ["rems"]]);
  // A for_you mark on a read thread doesn't keep it out of Read.
  assert.deepEqual(ids(groupConversationThreads([{ id: "x", seq: 1, for_you: true }]).read), ["x"]);
});

test("Mine lists every thread you started or replied in, read or not, in the usual sections", () => {
  const ids = list => list.map(thread => thread.id);
  const threads = [
    { id: "for-you", seq: 9, unread: true, involved: true, for_you: true },
    { id: "rems-unread", seq: 8, unread: true, involved: false },
    { id: "mine-read", seq: 7, involved: true },
    { id: "rems-read", seq: 6, involved: false },
    { id: "mine-pinned", seq: 5, pinned: true, involved: true },
    { id: "rems-pinned", seq: 4, pinned: true, unread: true, involved: false },
  ];
  assert.deepEqual(filterConversationThreads(threads), threads);
  const mine = groupConversationThreads(filterConversationThreads(threads, { mine: true }));
  assert.deepEqual([ids(mine.pinned), ids(mine.forYou), ids(mine.unread), ids(mine.read)],
    [["mine-pinned"], ["for-you"], [], ["mine-read"]]);
  // An older desktop sends no involved: For you and the threads you started count.
  assert.equal(threadIsMine({ for_you: true }), true);
  assert.equal(threadIsMine({ started_by: "user" }), true);
  assert.equal(threadIsMine({ started_by: "rem", unread: true }), false);
  assert.equal(threadIsMine({ started_by: "user", involved: false }), false);
  assert.equal(threadIsMine(null), false);
});

test("the Rem picked at the top of the chat narrows the pane to its threads, and Mine narrows them further", () => {
  const ids = list => list.map(thread => thread.id);
  const threads = [
    { id: "cody-started", seq: 5, started_by: "cody", rems: ["cody"], involved: false },
    { id: "cody-replied", seq: 4, started_by: "user", rems: ["rem", "cody"], involved: true },
    { id: "rem-only", seq: 3, started_by: "user", rems: ["rem"], involved: true },
    { id: "old", seq: 2 },
  ];
  assert.deepEqual(ids(filterConversationThreads(threads, { remId: "cody" })), ["cody-started", "cody-replied"]);
  assert.deepEqual(ids(filterConversationThreads(threads, { remId: "cody", mine: true })), ["cody-replied"]);
  assert.deepEqual(ids(filterConversationThreads(threads, { remId: "rem" })), ["cody-replied", "rem-only"]);
  assert.equal(threadHasRem({ id: "x" }, "cody"), false);
});

test("Mine stays on this computer until it is turned off", () => {
  const saved = new Map();
  const storage = { getItem: key => saved.get(key) ?? null, setItem: (key, value) => saved.set(key, value) };
  assert.equal(mineConversationsOnly(storage), false);
  assert.equal(saveMineConversationsOnly(true, storage), true);
  assert.equal(mineConversationsOnly(storage), true);
  assert.equal(saveMineConversationsOnly(false, storage), false);
  assert.equal(mineConversationsOnly(storage), false);
  // Missing or failing storage: off, and turning it on still works for now.
  assert.equal(mineConversationsOnly(null), false);
  assert.equal(mineConversationsOnly({ getItem() { throw new Error("denied"); } }), false);
  assert.equal(saveMineConversationsOnly(true, { setItem() { throw new Error("full"); } }), true);
});

test("a closed Conversations section stays closed on this computer until its header opens it", () => {
  const saved = new Map();
  const storage = { getItem: key => saved.get(key) ?? null, setItem: (key, value) => saved.set(key, value) };
  assert.deepEqual([...collapsedConversationGroups(storage)], []);
  let collapsed = toggleConversationGroup(new Set(), "for-you", storage);
  collapsed = toggleConversationGroup(collapsed, "read", storage);
  assert.deepEqual([...collapsedConversationGroups(storage)], ["for-you", "read"]);
  collapsed = toggleConversationGroup(collapsed, "for-you", storage);
  assert.deepEqual([...collapsed], ["read"]);
  assert.deepEqual([...collapsedConversationGroups(storage)], ["read"]);
  // An unknown name isn't kept; damaged or missing storage opens every section.
  assert.deepEqual([...toggleConversationGroup(collapsed, "archived", storage)], ["read"]);
  saved.set("raticode.remConversations.collapsed", "{not json");
  assert.deepEqual([...collapsedConversationGroups(storage)], []);
  assert.deepEqual([...collapsedConversationGroups(null)], []);
  assert.deepEqual([...toggleConversationGroup(new Set(), "unread", { setItem() { throw new Error("full"); } })], ["unread"]);
});

test("a conversation thread's messages are its root, then its replies in the desktop's order", () => {
  const root = { id: "r", body: "Fix the build", replies: { ids: ["x2", "x1"] } };
  const messages = [
    { id: "x1", reply_root: "r", body: "later" },
    { id: "other", body: "elsewhere" },
    { id: "x2", reply_root: "r", body: "first" },
  ];
  assert.deepEqual(conversationThreadMessages("r", messages, [root]).map(message => message.id), ["r", "x2", "x1"]);
  // Its root isn't loaded yet: nothing shows, and the chat reads back to it.
  assert.deepEqual(conversationThreadMessages("r", messages, []), []);
  assert.equal(needsThreadLoad("r", messages, []), true);
  assert.equal(needsThreadLoad("r", messages, [root]), false);
  assert.equal(needsThreadLoad("", messages, []), false);
});

test("a listed thread names who started it and stacks every Rem that wrote in it, with +N past three", () => {
  const rems = [
    { id: "rem", name: "Rem", picture: "rem", default: true },
    { id: "cody", name: "Cody", picture: "teal" },
    { id: "ada", name: "Ada", picture: "rose" },
    { id: "max", name: "Max", picture: "amber" },
  ];
  const former = { gone: { name: "Old Rem", picture: "slate" } };
  const mine = threadPeople({ started_by: "user", rems: ["rem", "cody"] }, rems, former);
  assert.equal(mine.starter.label, "You");
  assert.equal(mine.starter.rem, null);
  assert.deepEqual(mine.pictures.map(rem => rem.id), ["rem", "cody"]);
  assert.equal(mine.more, 0);
  // Three fit; a fourth turns the third place into "+2".
  assert.deepEqual(threadPeople({ started_by: "cody", rems: ["cody", "rem", "ada"] }, rems).pictures.map(rem => rem.id), ["cody", "rem", "ada"]);
  const crowd = threadPeople({ started_by: "cody", rems: ["cody", "rem", "ada", "max", "cody"] }, rems);
  assert.equal(crowd.starter.label, "Cody");
  assert.deepEqual([crowd.pictures.map(rem => rem.id), crowd.more, crowd.names], [["cody", "rem"], 2, ["Cody", "Rem", "Ada", "Max"]]);
  // A removed Rem keeps its name; an unknown one shows as the default Rem, once.
  const old = threadPeople({ started_by: "gone", rems: ["gone", "nobody", "rem"] }, rems, former);
  assert.equal(old.starter.label, "Old Rem");
  assert.deepEqual(old.names, ["Old Rem", "Rem"]);
  // An older desktop sends neither field: no pill, no pictures.
  assert.deepEqual(threadPeople({ id: "x" }, rems), { starter: null, pictures: [], more: 0, names: [] });
});

test("reading a thread's replies in the chat marks it read once per new message, and a mark as unread sticks until the next", () => {
  const seen = new Map();
  const thread = { id: "a", seq: 4, latest_id: "reply", unread: true };
  const shown = new Map([["a", "reply"]]);
  // Hidden or unfocused, or with its replies off screen, nothing is marked.
  assert.deepEqual(threadsReadInChat([thread], shown, seen, false), []);
  assert.deepEqual(threadsReadInChat([{ id: "b", seq: 4, unread: true }], shown, seen, true), []);
  // A refresh can bring the next sequence before its message reaches the screen.
  assert.deepEqual(threadsReadInChat([{ id: "a", seq: 4, latest_id: "later", unread: true }], shown, seen, true), []);
  // Looking at its open replies marks it read, once for that message.
  assert.deepEqual(threadsReadInChat([thread], shown, seen, true), [thread]);
  assert.deepEqual(threadsReadInChat([thread], shown, seen, true), []);
  // Read at seq 5, then marked unread from the pane: it stays unread until a new message.
  assert.deepEqual(threadsReadInChat([{ id: "a", seq: 5 }], shown, seen, true), []);
  assert.deepEqual(threadsReadInChat([{ ...thread, seq: 5 }], shown, seen, true), []);
  assert.deepEqual(threadsReadInChat([{ ...thread, seq: 6 }], shown, seen, true), [{ ...thread, seq: 6 }]);
});

test("inline chat waits for the second listed reply to be visible when an older desktop omits latest_id", () => {
  const thread = { id: "root", seq: 9, replies: 2, unread: true };
  const root = { id: "root", replies: { count: 2, ids: ["first", "second"] } };
  const first = { id: "first", reply_root: "root" };
  const second = { id: "second", reply_root: "root" };
  const seen = new Map();
  const read = (visible, ...replies) => threadsReadInChat([thread], new Map([["root", visible]]), seen, true, replyGroups([root, ...replies]));
  assert.deepEqual(read("first", first), []);
  assert.deepEqual(read("second", first, { ...second, pending: true }), []);
  assert.deepEqual(read("second", first, { ...second, failed: true }), []);
  assert.deepEqual(read("first", first, second), []);
  assert.deepEqual(read("second", first, second), [thread]);
  assert.deepEqual(read("second", first, second), []);
});

test("the chat counts as read only while its window is visible and focused", () => {
  assert.equal(windowAttentive({ visibilityState: "visible", hasFocus: () => true }), true);
  assert.equal(windowAttentive({ visibilityState: "hidden", hasFocus: () => true }), false);
  assert.equal(windowAttentive({ visibilityState: "visible", hasFocus: () => false }), false);
  assert.equal(windowAttentive(null), false);
});

test("a self-work thread's first message names its thread as Conversations lists it, else as self-work named it", () => {
  const root = { id: "sw", role: "rem", self_work_thread: "objective:abc", thread_title: "Improve UX quality across Raticode" };
  assert.equal(selfWorkLine(root, [{ id: "sw", title: "Improve UX quality" }]), "Self-work · Improve UX quality");
  assert.equal(selfWorkLine(root, [{ id: "other", title: "Something else" }]), "Self-work · Improve UX quality across Raticode");
  assert.equal(selfWorkLine({ ...root, self_work_thread: "other:rem", thread_title: "Other self-work" }), "Self-work · Other self-work");
  assert.equal(selfWorkLine({ id: "sw", self_work_thread: "objective:abc" }), "Self-work");
  // Not a self-work thread's first message: no line.
  assert.equal(selfWorkLine({ id: "plain", role: "rem", thread_title: "x" }, [{ id: "plain", title: "Plain" }]), "");
  assert.equal(selfWorkLine({ ...root, id: "reply", reply_root: "sw" }), "");
  assert.equal(selfWorkLine(null), "");
});
