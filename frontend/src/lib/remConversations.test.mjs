import assert from "node:assert/strict";
import { test } from "node:test";
import { collapsedConversationGroups, conversationThreadMessages, groupConversationThreads, needsThreadLoad, threadPeople, threadsReadInChat, toggleConversationGroup, windowAttentive } from "./remConversations.js";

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
  const shown = new Set(["a"]);
  // Hidden or unfocused, or with its replies off screen, nothing is marked.
  assert.deepEqual(threadsReadInChat([{ id: "a", seq: 4, unread: true }], shown, seen, false), []);
  assert.deepEqual(threadsReadInChat([{ id: "b", seq: 4, unread: true }], shown, seen, true), []);
  // Looking at its open replies marks it read, once for that message.
  assert.deepEqual(threadsReadInChat([{ id: "a", seq: 4, unread: true }], shown, seen, true), ["a"]);
  assert.deepEqual(threadsReadInChat([{ id: "a", seq: 4, unread: true }], shown, seen, true), []);
  // Read at seq 5, then marked unread from the pane: it stays unread until a new message.
  assert.deepEqual(threadsReadInChat([{ id: "a", seq: 5 }], shown, seen, true), []);
  assert.deepEqual(threadsReadInChat([{ id: "a", seq: 5, unread: true }], shown, seen, true), []);
  assert.deepEqual(threadsReadInChat([{ id: "a", seq: 6, unread: true }], shown, seen, true), ["a"]);
});

test("the chat counts as read only while its window is visible and focused", () => {
  assert.equal(windowAttentive({ visibilityState: "visible", hasFocus: () => true }), true);
  assert.equal(windowAttentive({ visibilityState: "hidden", hasFocus: () => true }), false);
  assert.equal(windowAttentive({ visibilityState: "visible", hasFocus: () => false }), false);
  assert.equal(windowAttentive(null), false);
});
