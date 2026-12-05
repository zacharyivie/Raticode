import assert from "node:assert/strict";
import { test } from "node:test";
import { conversationThreadMessages, groupConversationThreads, needsThreadLoad, threadPeople } from "./remConversations.js";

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
