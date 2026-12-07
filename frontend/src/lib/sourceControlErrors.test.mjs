import assert from "node:assert/strict";
import test from "node:test";
import { remoteUpstream, sourceControlErrorKind, sourceControlErrorSummary } from "./sourceControlErrors.js";

const GENERIC = "Git could not complete this action. Review the details and try again.";
const DIVERGED_PULL = [
  "Command failed: git pull --ff-only --no-recurse-submodules",
  "hint: Diverging branches can't be fast-forwarded, you need to either:",
  "hint:",
  "hint: \tgit merge --no-ff",
  "hint:",
  "hint: or:",
  "hint:",
  "hint: \tgit rebase",
  "fatal: Not possible to fast-forward, aborting.",
].join("\n");
const REJECTED_PUSH = [
  "Command failed: git push --no-recurse-submodules",
  "To github.com:example/project.git",
  " ! [rejected]        main -> main (fetch first)",
  "error: failed to push some refs to 'github.com:example/project.git'",
  "hint: Updates were rejected because the remote contains work that you do not",
  "hint: have locally. This is usually caused by another repository pushing to",
  "hint: the same ref. If you want to integrate the remote changes, use",
  "hint: 'git pull' before pushing again.",
].join("\n");

test("a diverged Pull names the upstream and says to rebase or merge", () => {
  const headline = sourceControlErrorSummary(DIVERGED_PULL, "origin/main");
  assert.equal(headline, "Your branch and origin/main have both moved. Rebase your commits onto origin/main, or merge.");
  assert.notEqual(headline, GENERIC);
  assert.equal(sourceControlErrorKind(DIVERGED_PULL), "diverged");
  // Older Git says the branches are divergent without the fast-forward line.
  assert.equal(sourceControlErrorKind("fatal: Need to specify how to reconcile divergent branches."), "diverged");
});

test("a rejected Push names the upstream and says to fetch and rebase", () => {
  const headline = sourceControlErrorSummary(REJECTED_PUSH, "origin/main");
  assert.equal(headline, "origin/main has commits you don't have. Fetch and rebase before pushing.");
  assert.notEqual(headline, GENERIC);
  assert.equal(sourceControlErrorKind(REJECTED_PUSH), "rejected");
  assert.equal(sourceControlErrorKind(" ! [rejected]        main -> main (non-fast-forward)"), "rejected");
});

test("without a known upstream the headlines still read, and other errors keep theirs", () => {
  assert.match(sourceControlErrorSummary(DIVERGED_PULL), /^Your branch and the remote branch have both moved/);
  assert.match(sourceControlErrorSummary(REJECTED_PUSH), /^The remote branch has commits/);
  // A push rejected by a hook is not a missing-commits problem.
  assert.equal(sourceControlErrorKind(" ! [remote rejected] main -> main (pre-receive hook declined)"), "");
  assert.equal(sourceControlErrorSummary("fatal: could not read Username for 'https://github.com'"), "Git authentication failed. Check your remote access and try again.");
  assert.equal(sourceControlErrorSummary("something else"), GENERIC);
});

test("only a remote-tracking upstream can be a rebase target", () => {
  assert.equal(remoteUpstream({ upstream: "origin/main", remotes: ["origin"] }), "origin/main");
  assert.equal(remoteUpstream({ upstream: "main", remotes: ["origin"] }), "");
  assert.equal(remoteUpstream({ remotes: ["origin"] }), "");
});
