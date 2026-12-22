import assert from "node:assert/strict";
import test from "node:test";

import { entriesAfterCommit, messageAfterFailedCommit, stagingAllowedDuring } from "./sourceControlActions.js";

test("staging can run beside fetch, push and publish, but not pull or anything that changes files", () => {
  for (const action of ["fetch", "push", "publish"]) assert.equal(stagingAllowedDuring(action), true, action);
  for (const action of ["pull", "commit", "switch", "stash-switch", "reset-hard", "revert", "merge-continue", ""]) assert.equal(stagingAllowedDuring(action), false, action);
});

test("a commit takes staged files out of Changes and keeps unstaged edits and conflicts", () => {
  const entries = [
    { path: "staged.txt", status: "M", staged: true, unstaged: false },
    { path: "mixed.txt", status: "M", staged: true, unstaged: true },
    { path: "edited.txt", status: "M", staged: false, unstaged: true },
    { path: "conflict.txt", status: "!", staged: false, unstaged: true },
  ];
  assert.deepEqual(entriesAfterCommit(entries), [
    { path: "mixed.txt", status: "M", staged: false, unstaged: true },
    { path: "edited.txt", status: "M", staged: false, unstaged: true },
    { path: "conflict.txt", status: "!", staged: false, unstaged: true },
  ]);
  assert.deepEqual(entriesAfterCommit(), []);
});

test("a failed commit brings its message back unless a new one was typed", () => {
  assert.equal(messageAfterFailedCommit("", "Save changes"), "Save changes");
  assert.equal(messageAfterFailedCommit("  \n", "Save changes"), "Save changes");
  assert.equal(messageAfterFailedCommit("Something newer", "Save changes"), "Something newer");
});
