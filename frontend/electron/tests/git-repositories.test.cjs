require("./test-tmp.cjs");
// Source Control's git actions against real repositories made with the git on PATH:
// staging, commits, branches, stashes, worktrees, merges and their previews. Moved out
// of App.test.mjs so these slow tests (about a minute together) run in their own process.
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

test("worktree removal deletes the folder and registration while preserving the branch", async () => {
  const { execFileSync } = require("node:child_process");
  const { removeGitWorktree } = require("../git-status.cjs");
  const temporaryRoot = fs.mkdtempSync(path.join(os.tmpdir(), "raticode-remove-worktree-"));
  const projectRoot = path.join(temporaryRoot, "main");
  const targetPath = path.join(temporaryRoot, "feature");
  const git = (...args) => execFileSync("git", args, { encoding: "utf8", stdio: ["ignore", "pipe", "pipe"] });
  try {
    git("init", "-b", "main", projectRoot);
    git("-C", projectRoot, "-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "--allow-empty", "-m", "Initial");
    git("-C", projectRoot, "worktree", "add", "-b", "feature", targetPath);
    fs.writeFileSync(path.join(targetPath, "unsaved.txt"), "Keep this until removal is safe");
    assert.deepEqual(await removeGitWorktree(projectRoot, targetPath), { requiresForce: true });
    assert.equal(fs.existsSync(targetPath), true);
    git("-C", targetPath, "add", "unsaved.txt");
    fs.writeFileSync(path.join(targetPath, "unsaved.txt"), "Unstaged changes too");
    fs.writeFileSync(path.join(targetPath, "untracked.txt"), "Untracked file");
    const result = await removeGitWorktree(projectRoot, targetPath, { force: true });
    assert.equal(fs.existsSync(targetPath), false);
    assert.deepEqual(result.worktrees.map((worktree) => worktree.path), [projectRoot]);
    assert.equal(git("-C", projectRoot, "branch", "--list", "feature").trim(), "feature");
  } finally {
    fs.rmSync(temporaryRoot, { recursive: true, force: true });
  }
});

test("Git file actions preserve staged edits, handle literal paths, and switch branches", async () => {
  const { runGit, readGitStatus, changeGitFiles, switchGitBranch } = require("../git-status.cjs");
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "rem-git-"));
  const git = (...args) => runGit(["-C", root, ...args]);
  try {
    await git("init", "-b", "main");
    await git("config", "user.name", "Test");
    await git("config", "user.email", "test@example.invalid");
    fs.writeFileSync(path.join(root, "file.txt"), "base\n");
    await git("add", "file.txt");
    await git("commit", "-m", "base");
    fs.writeFileSync(path.join(root, "file.txt"), "staged\n");
    await changeGitFiles(root, ["file.txt"], "stage");
    fs.writeFileSync(path.join(root, "file.txt"), "unstaged\n");
    let snapshot = await readGitStatus(root);
    assert.equal(snapshot.entries[0].staged, true);
    assert.equal(snapshot.entries[0].unstaged, true);
    await assert.rejects(changeGitFiles(root, ["file.txt"], "revert-staged"), /also has unstaged/);
    await changeGitFiles(root, ["file.txt"], "revert");
    assert.equal(fs.readFileSync(path.join(root, "file.txt"), "utf8"), "staged\n");
    assert.equal(await git("show", ":file.txt"), "staged\n");
    await changeGitFiles(root, ["file.txt"], "revert-staged");
    fs.writeFileSync(path.join(root, "[literal].txt"), "new\n");
    await changeGitFiles(root, ["[literal].txt"], "stage");
    await changeGitFiles(root, ["[literal].txt"], "unstage");
    snapshot = await readGitStatus(root);
    assert.equal(snapshot.entries.find((entry) => entry.path === "[literal].txt").staged, false);
    await assert.rejects(changeGitFiles(root, ["../outside"], "stage"), /no longer present/);
    await git("branch", "feature");
    snapshot = await switchGitBranch(root, "feature");
    assert.equal(snapshot.branch, "feature");
  } finally { fs.rmSync(root, { recursive: true, force: true }); }
});

test("Git commit, protected switch, stash, publish, pull and staged comparisons use real repositories", async () => {
  const { runGit, gitRepositoryAction, switchGitBranch, readGitFileBaseline } = require("../git-status.cjs");
  const base = fs.mkdtempSync(path.join(os.tmpdir(), "raticode-scm-"));
  const root = path.join(base, "repo");
  const remote = path.join(base, "remote.git");
  fs.mkdirSync(root);
  const git = (...args) => runGit(["-C", root, ...args]);
  try {
    await git("init", "-b", "main");
    await git("config", "user.name", "Test"); await git("config", "user.email", "test@example.invalid");
    fs.writeFileSync(path.join(root, "note.md"), "base\n");
    await git("add", ".");
    await gitRepositoryAction(root, "commit", "Initial commit");
    await git("switch", "-c", "feature");
    fs.writeFileSync(path.join(root, "note.md"), "feature\n"); await git("add", ".");
    await gitRepositoryAction(root, "commit", "Feature"); await git("switch", "main");
    fs.writeFileSync(path.join(root, "note.md"), "local\n");
    const blocked = await switchGitBranch(root, "feature");
    assert.equal(blocked.switchBlocked, true);
    assert.equal(blocked.branch, "main");
    assert.equal(fs.readFileSync(path.join(root, "note.md"), "utf8"), "local\n");
    const switched = await gitRepositoryAction(root, "stash-switch", "feature");
    assert.equal(switched.branch, "feature"); assert.equal(switched.stashCount, 1);
    await switchGitBranch(root, "main"); await gitRepositoryAction(root, "stash-apply");
    assert.equal(fs.readFileSync(path.join(root, "note.md"), "utf8"), "local\n");
    await git("add", "note.md"); fs.writeFileSync(path.join(root, "note.md"), "unstaged\n");
    const staged = await readGitFileBaseline(path.join(root, "note.md"), { group: "staged" });
    assert.equal(staged.content, "base\n"); assert.equal(staged.modifiedContent, "local\n");
    const unstaged = await readGitFileBaseline(path.join(root, "note.md"), { group: "unstaged" });
    assert.equal(unstaged.content, "local\n"); assert.equal(unstaged.modifiedContent, "unstaged\n");
    await gitRepositoryAction(root, "commit", "Only staged");
    assert.equal(await git("show", "HEAD:note.md"), "local\n");
    await assert.rejects(gitRepositoryAction(root, "commit", "No staged files"), /Stage changes/);
    fs.unlinkSync(path.join(root, "note.md"));
    const deleted = await readGitFileBaseline(path.join(root, "note.md"), { group: "unstaged" });
    assert.equal(deleted.deleted, true); assert.equal(deleted.content, "local\n");
    fs.writeFileSync(path.join(root, "new.md"), "new\n");
    const added = await readGitFileBaseline(path.join(root, "new.md"), { group: "unstaged" });
    assert.equal(added.content, ""); assert.equal(added.changed, true);
    await git("restore", "note.md");
    await runGit(["init", "--bare", remote]); await git("remote", "add", "origin", remote);
    const published = await gitRepositoryAction(root, "publish", "origin");
    assert.equal(published.ahead, 0);
    await gitRepositoryAction(root, "push"); await gitRepositoryAction(root, "pull");
  } finally { fs.rmSync(base, { recursive: true, force: true }); }
});

test("Git comparisons cover empty additions, renamed files, and binary versions", async () => {
  const { runGit, readGitFileBaseline } = require("../git-status.cjs");
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "raticode-diff-"));
  const git = (...args) => runGit(["-C", root, ...args]);
  try {
    await git("init", "-b", "main"); await git("config", "user.name", "Test"); await git("config", "user.email", "test@example.invalid");
    fs.writeFileSync(path.join(root, "empty.txt"), "");
    assert.equal((await readGitFileBaseline(path.join(root, "empty.txt"), { group: "unstaged" })).changed, true);
    fs.writeFileSync(path.join(root, "old.txt"), "retained content\n".repeat(20));
    fs.writeFileSync(path.join(root, "image.png"), Buffer.from([137, 80, 78, 71, 0, 1]));
    await git("add", "."); await git("commit", "-m", "Initial");
    await git("mv", "old.txt", "renamed.txt");
    const renamed = await readGitFileBaseline(path.join(root, "renamed.txt"), { group: "staged" });
    assert.equal(renamed.content, "retained content\n".repeat(20));
    fs.writeFileSync(path.join(root, "image.png"), Buffer.from([137, 80, 78, 71, 0, 2]));
    const binary = await readGitFileBaseline(path.join(root, "image.png"), { group: "unstaged" });
    assert.equal(binary.binary, true); assert.equal(binary.originalBytes, 6);
    assert.deepEqual(Buffer.from(binary.originalData, "base64"), Buffer.from([137, 80, 78, 71, 0, 1]));
    assert.notEqual(binary.originalData, binary.modifiedData);
  } finally { fs.rmSync(root, { recursive: true, force: true }); }
});

test("Git integration previews preserve worktrees, detect conflicts, and support resolution and abort", async () => {
  const { runGit, gitRepositoryAction, readGitStatus, changeGitFiles, readGitFileBaseline } = require("../git-status.cjs");
  const base = fs.mkdtempSync(path.join(os.tmpdir(), "raticode-integration-"));
  const root = path.join(base, "main"); const feature = path.join(base, "feature");
  fs.mkdirSync(root);
  const git = (...args) => runGit(["-C", root, ...args]);
  try {
    await git("init", "-b", "main"); await git("config", "user.name", "Test"); await git("config", "user.email", "test@example.invalid");
    fs.writeFileSync(path.join(root, "note.txt"), "base\n"); await git("add", "."); await git("commit", "-m", "Base");
    await git("worktree", "add", "-b", "feature", feature);
    fs.writeFileSync(path.join(feature, "note.txt"), "feature\n"); await runGit(["-C", feature, "commit", "-am", "Feature"]);
    fs.writeFileSync(path.join(root, "note.txt"), "main\n"); await git("commit", "-am", "Main");
    const before = await git("status", "--porcelain=v1");
    const preview = await gitRepositoryAction(feature, "merge-preview", { source: "feature", target: "main" });
    assert.deepEqual(preview.conflicts, ["note.txt"]); assert.equal(preview.blocked, false);
    assert.equal(await git("status", "--porcelain=v1"), before);
    assert.equal(fs.readFileSync(path.join(root, "note.txt"), "utf8"), "main\n");
    let result = await gitRepositoryAction(feature, "merge-branch", { source: "feature", target: "main", ...preview });
    assert.equal(result.error, undefined);
    assert.deepEqual(result.conflicts, ["note.txt"]);
    assert.match(result.notice, /Merge paused in main/);
    assert.equal(result.destinationRoot, root); assert.equal(result.destinationStatus.operation, "merge");
    assert.equal(result.destinationStatus.entries[0].status, "!"); assert.equal(result.destinationStatus.entries[0].staged, false);
    const baseline = await readGitFileBaseline(path.join(root, "note.txt"), { group: "unstaged" });
    assert.equal(baseline.conflict, true); assert.equal(baseline.content, "main\n"); assert.equal(baseline.incomingContent, "feature\n");
    await assert.rejects(changeGitFiles(root, ["note.txt"], "stage"), /conflict markers/);
    await assert.rejects(gitRepositoryAction(root, "merge-continue"), /Resolve and stage/);
    await gitRepositoryAction(root, "merge-abort"); assert.equal((await readGitStatus(root)).operation, undefined);
    const failed = await gitRepositoryAction(feature, "merge-branch", { source: "feature", target: "main", ...preview }, {
      runGit: args => {
        if (args.includes("--no-edit")) throw Object.assign(new Error("Merge failed"), { stderr: "Merge hook refused the operation." });
        return runGit(args);
      },
    });
    assert.equal(failed.error, "Merge hook refused the operation.");
    assert.equal(failed.conflicts, undefined);
    const rebase = await gitRepositoryAction(root, "rebase-preview", { source: "feature", target: "main" });
    assert.deepEqual(rebase.conflicts, ["note.txt"]);
    result = await gitRepositoryAction(root, "rebase-branch", { source: "feature", target: "main", ...rebase });
    assert.equal(result.error, undefined);
    assert.deepEqual(result.conflicts, ["note.txt"]);
    assert.equal(result.destinationStatus.operation, "rebase");
    await gitRepositoryAction(feature, "rebase-abort");
    await gitRepositoryAction(feature, "merge-branch", { source: "feature", target: "main", ...preview });
    fs.writeFileSync(path.join(root, "note.txt"), "resolved\n"); await changeGitFiles(root, ["note.txt"], "stage");
    await gitRepositoryAction(root, "merge-continue"); assert.equal((await readGitStatus(root)).operation, undefined);
    assert.equal((await readGitStatus(root)).entries.length, 0);
    await assert.rejects(gitRepositoryAction(root, "merge-branch", { source: "feature", target: "main", ...preview }), /branch changed/);
  } finally { fs.rmSync(base, { recursive: true, force: true }); }
});

test("stash previews include untracked files, detect conflicts and guard discard against stale lists", async () => {
  const { runGit, gitRepositoryAction, readGitStatus } = require("../git-status.cjs");
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "raticode-stashes-"));
  const git = (...args) => runGit(["-C", root, ...args]);
  try {
    await git("init", "-b", "main"); await git("config", "user.name", "Test"); await git("config", "user.email", "test@example.invalid");
    fs.writeFileSync(path.join(root, "note.txt"), "base\n"); await git("add", "."); await git("commit", "-m", "Base");
    fs.writeFileSync(path.join(root, "note.txt"), "stash\n"); fs.writeFileSync(path.join(root, "new.txt"), "untracked\n");
    await git("stash", "push", "-u", "-m", "Saved work");
    const { stashes } = await gitRepositoryAction(root, "stash-list");
    let preview = await gitRepositoryAction(root, "stash-preview", stashes[0]);
    assert.match(preview.diff, /untracked/); assert.deepEqual(preview.conflicts, []); assert.equal(preview.blocked, false);
    assert.equal(fs.existsSync(path.join(root, "new.txt")), false); assert.equal((await readGitStatus(root)).entries.length, 0);
    await gitRepositoryAction(root, "stash-apply-selected", stashes[0]);
    assert.equal(fs.readFileSync(path.join(root, "new.txt"), "utf8"), "untracked\n"); assert.equal((await readGitStatus(root)).stashCount, 1);
    preview = await gitRepositoryAction(root, "stash-preview", stashes[0]); assert.equal(preview.blocked, true);
    await git("reset", "--hard", "HEAD"); fs.unlinkSync(path.join(root, "new.txt"));
    fs.writeFileSync(path.join(root, "note.txt"), "main\n"); await git("commit", "-am", "Main");
    preview = await gitRepositoryAction(root, "stash-preview", stashes[0]);
    assert.ok(preview.conflicts?.includes("note.txt") || preview.blocked); assert.equal((await readGitStatus(root)).entries.length, 0);
    await assert.rejects(gitRepositoryAction(root, "stash-clear", { hashes: [] }), /Stashes changed/);
    await gitRepositoryAction(root, "stash-drop", stashes[0]); assert.equal((await readGitStatus(root)).stashCount, 0);
  } finally { fs.rmSync(root, { recursive: true, force: true }); }
});

test("Git merge strategies, commit resets, and worktree starting commits preserve their distinct semantics", async () => {
  const { runGit, gitRepositoryAction, addGitWorktree } = require("../git-status.cjs");
  const base = fs.mkdtempSync(path.join(os.tmpdir(), "raticode-history-"));
  const root = path.join(base, "repo"); fs.mkdirSync(root);
  const git = (...args) => runGit(["-C", root, ...args]);
  try {
    await git("init", "-b", "main"); await git("config", "user.name", "Test"); await git("config", "user.email", "test@example.invalid");
    fs.writeFileSync(path.join(root, "note"), "base\n"); await git("add", "."); await git("commit", "-m", "Base");
    const first = (await git("rev-parse", "HEAD")).trim();
    const subfolder = path.join(root, "nested"); fs.mkdirSync(subfolder);
    await assert.rejects(gitRepositoryAction(subfolder, "reset-hard", { hash: first }), /repository root/);
    await assert.rejects(gitRepositoryAction(subfolder, "staged-diff"), /repository root/);

    await git("switch", "-c", "feature");
    fs.writeFileSync(path.join(root, "note"), "feature\n"); await git("commit", "-am", "Feature");
    const second = (await git("rev-parse", "HEAD")).trim();
    await git("switch", "main");
    for (const strategy of ["squash", "ff-only", "no-ff"]) {
      const preview = await gitRepositoryAction(root, "merge-preview", { source: "feature", target: "main", strategy });
      assert.equal(preview.blocked, false);
      assert.equal((await git("rev-parse", "HEAD")).trim(), first);
      await gitRepositoryAction(root, "merge-branch", { source: "feature", target: "main", strategy, ...preview });
      if (strategy === "squash") {
        assert.equal((await git("rev-parse", "HEAD")).trim(), first);
        assert.match((await gitRepositoryAction(root, "staged-diff")).diff, /\+feature/);
      } else if (strategy === "ff-only") assert.equal((await git("rev-parse", "HEAD")).trim(), second);
      else assert.equal((await git("rev-list", "--parents", "-n", "1", "HEAD")).trim().split(" ").length, 3);
      await gitRepositoryAction(root, "reset-hard", { hash: first });
    }
    await gitRepositoryAction(root, "reset-soft", { hash: second });
    assert.equal(fs.readFileSync(path.join(root, "note"), "utf8"), "base\n");
    assert.match(await git("diff", "--cached"), /\+base/);
    await gitRepositoryAction(root, "reset-hard", { hash: first });
    await gitRepositoryAction(root, "branch-commit", { hash: second, branch: "from-history" });
    assert.equal((await git("branch", "--show-current")).trim(), "from-history");
    await gitRepositoryAction(root, "detach-commit", { hash: first });
    assert.equal((await git("branch", "--show-current")).trim(), "");
    const destination = path.join(base, "worktree"); fs.mkdirSync(destination);
    await addGitWorktree(root, destination, "historic", { createBranch: true, startPoint: second });
    assert.equal((await runGit(["-C", destination, "rev-parse", "HEAD"])).trim(), second);
    await assert.rejects(gitRepositoryAction(root, "reset-hard", { hash: "--bad-option" }), /valid commit/);
    await git("switch", "main");
    fs.writeFileSync(path.join(root, "other"), "diverged\n"); await git("add", "."); await git("commit", "-m", "Diverge");
    const blocked = await gitRepositoryAction(root, "merge-preview", { source: "feature", target: "main", strategy: "ff-only" });
    assert.equal(blocked.blocked, true);
  } finally { fs.rmSync(base, { recursive: true, force: true }); }
});
