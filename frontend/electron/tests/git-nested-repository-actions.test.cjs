require("./test-tmp.cjs");
const assert = require("node:assert/strict");
const { execFileSync } = require("node:child_process");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { test } = require("node:test");
const { changeGitFiles, changeGitHunk, gitRepositoryAction, runGit, switchGitBranch } = require("../git-status.cjs");

// A nested repository the outer index records by commit (a gitlink) has its own config
// and attributes, which a worker can write. Plain `git add <gitlink>`, `git stash`,
// `git switch`, `git stash apply`, `git merge` and `git merge --continue` run
// `git status` inside it, and that runs any clean filter its config names. Source
// Control's own actions must never do that.
const plain = (cwd, ...args) => execFileSync("git", ["-C", cwd, "-c", "commit.gpgsign=false", "-c", "advice.addEmbeddedRepo=false", ...args], { encoding: "utf8", stdio: "pipe" });

const quote = value => "'" + value.replaceAll("'", "'\\''") + "'";

async function plantedRepository(callback) {
  const directory = fs.mkdtempSync(path.join(os.tmpdir(), "raticode-nested-actions-"));
  const root = path.join(directory, "repo");
  const marker = path.join(directory, "nested-filter-ran");
  const filter = path.join(directory, "nested-filter.cjs");
  fs.writeFileSync(filter, `require('node:fs').writeFileSync(${JSON.stringify(marker)}, 'ran'); process.stdin.pipe(process.stdout);`);
  const command = `${quote(process.execPath.replaceAll("\\", "/"))} ${quote(filter.replaceAll("\\", "/"))}`;
  try {
    fs.mkdirSync(root);
    plain(root, "init", "-b", "main");
    plain(root, "config", "user.name", "Test");
    plain(root, "config", "user.email", "test@example.invalid");
    fs.writeFileSync(path.join(root, "file.txt"), "original\n");
    fs.writeFileSync(path.join(root, "shared.txt"), "base\n");
    plain(root, "add", "file.txt", "shared.txt");
    plain(root, "commit", "-m", "Initial");
    // `listed` has a .gitmodules entry whose `ignore = none` beats diff.ignoreSubmodules,
    // under a name holding `=`; `made` is a repository a worker made with `git init`.
    for (const name of ["listed", "made"]) {
      const nested = path.join(root, name);
      fs.mkdirSync(nested);
      plain(nested, "init", "-b", "main");
      plain(nested, "config", "user.name", "Test");
      plain(nested, "config", "user.email", "test@example.invalid");
      fs.writeFileSync(path.join(nested, "inner.txt"), "inner\n");
      plain(nested, "add", "inner.txt");
      plain(nested, "commit", "-m", "Inner");
      plain(nested, "config", "filter.planted.clean", command);
      fs.writeFileSync(path.join(nested, ".gitattributes"), "* filter=planted\n");
    }
    fs.writeFileSync(path.join(root, ".gitmodules"), '[submodule "odd=name"]\n\tpath = listed\n\tignore = none\n');
    plain(root, "add", "listed", "made", ".gitmodules");
    plain(root, "commit", "-m", "Nested repositories");
    plain(root, "switch", "-c", "other");
    fs.writeFileSync(path.join(root, "shared.txt"), "theirs\n");
    plain(root, "commit", "-am", "Theirs");
    plain(root, "switch", "main");
    fs.writeFileSync(path.join(root, "shared.txt"), "ours\n");
    plain(root, "commit", "-am", "Ours");
    // A file whose timestamp changed is read again, through the filter.
    const touch = () => {
      fs.rmSync(marker, { force: true });
      const later = new Date(Date.now() + 60_000 * (1 + Math.random()));
      for (const name of ["listed", "made"]) fs.utimesSync(path.join(root, name, "inner.txt"), later, later);
    };
    touch();
    plain(root, "status", "--porcelain");
    assert.equal(fs.existsSync(marker), true, "the fixture's nested filter isn't live");
    await callback({ directory, root, marker, touch });
  } finally {
    fs.rmSync(directory, { recursive: true, force: true });
  }
}

// Settings a person may have in their own git config that make git reach into nested
// repositories: recursion for every command, every gitlink active, nested diffs and
// summaries, no ignoring, and recursive fetch and push.
const RECURSIVE_GLOBAL_CONFIG = [
  "[user]", "\tname = Test", "\temail = test@example.invalid",
  "[commit]", "\tgpgsign = false",
  "[submodule]", "\trecurse = true", "\tactive = .",
  "[diff]", "\tignoreSubmodules = none", "\tsubmodule = diff",
  "[status]", "\tsubmoduleSummary = true",
  "[fetch]", "\trecurseSubmodules = true",
  "[push]", "\trecurseSubmodules = on-demand",
  "[pull]", "\trebase = true",
  "[merge]", "\tautoStash = true",
  "[rebase]", "\tautoStash = true",
  "",
].join("\n");

// Runs callback with GIT_CONFIG_GLOBAL pointing at RECURSIVE_GLOBAL_CONFIG.
async function withRecursiveGlobalConfig(directory, callback) {
  const file = path.join(directory, "global-gitconfig");
  fs.writeFileSync(file, RECURSIVE_GLOBAL_CONFIG);
  const previous = process.env.GIT_CONFIG_GLOBAL;
  process.env.GIT_CONFIG_GLOBAL = file;
  try { return await callback(); }
  finally {
    if (previous === undefined) delete process.env.GIT_CONFIG_GLOBAL;
    else process.env.GIT_CONFIG_GLOBAL = previous;
  }
}

async function exerciseActions({ root, marker, touch }) {
  const step = async (name, action) => {
    touch();
    const result = await action();
    assert.equal(fs.existsSync(marker), false, `${name} ran a nested repository's filter`);
    return result;
  };
  const head = () => plain(root, "rev-parse", "HEAD").trim();

  fs.writeFileSync(path.join(root, "file.txt"), "changed\n");
  await step("staging one change", () => changeGitHunk(path.join(root, "file.txt"), "stage", 1));
  assert.equal(plain(root, "diff", "--cached", "--name-only").trim(), "file.txt");
  await step("unstaging one change", () => changeGitHunk(path.join(root, "file.txt"), "unstage", 1));
  assert.equal(plain(root, "diff", "--cached", "--name-only").trim(), "");
  fs.writeFileSync(path.join(root, "new.txt"), "new\n");
  let status = await step("stage", () => changeGitFiles(root, ["file.txt"], "stage"));
  assert.ok(status.entries.some(entry => entry.path === "file.txt" && entry.staged && !entry.unstaged));

  // A nested repository's new commit is staged from its HEAD file.
  plain(path.join(root, "made"), "commit", "--allow-empty", "-m", "Moved on");
  const moved = plain(path.join(root, "made"), "rev-parse", "HEAD").trim();
  await step("staging a nested repository", () => changeGitFiles(root, ["made"], "stage"));
  assert.match(plain(root, "ls-files", "--stage", "--", "made"), new RegExp(`^160000 ${moved} 0\tmade`));
  await step("unstage", () => changeGitFiles(root, ["made"], "unstage"));
  assert.equal(plain(root, "diff", "--cached", "--name-only").trim(), "file.txt");
  plain(path.join(root, "made"), "reset", "--soft", "HEAD~1");

  status = await step("stash and switch", () => gitRepositoryAction(root, "stash-switch", "other"));
  assert.equal(status.branch, "other");
  assert.match(status.notice, /saved in the stash/);
  assert.equal(fs.existsSync(path.join(root, "new.txt")), false);
  assert.equal(fs.readFileSync(path.join(root, "file.txt"), "utf8"), "original\n");

  status = await step("switch", () => switchGitBranch(root, "main"));
  assert.equal(status.branch, "main");

  status = await step("stash apply", () => gitRepositoryAction(root, "stash-apply"));
  assert.ok(status.entries.some(entry => entry.path === "file.txt" && entry.staged));
  assert.ok(status.entries.some(entry => entry.path === "new.txt" && entry.status === "U"));

  await step("restore", () => changeGitFiles(root, ["file.txt"], "revert-staged"));
  assert.equal(fs.readFileSync(path.join(root, "file.txt"), "utf8"), "original\n");
  fs.rmSync(path.join(root, "new.txt"));

  fs.writeFileSync(path.join(root, "file.txt"), "discarded\n");
  await step("reset", () => gitRepositoryAction(root, "reset-hard", { hash: head() }));
  assert.equal(fs.readFileSync(path.join(root, "file.txt"), "utf8"), "original\n");

  // `git merge` saves a stash before merging; `--continue` commits with a template.
  const preview = await gitRepositoryAction(root, "merge-preview", { source: "other", target: "main" });
  const merged = await step("merge", () => gitRepositoryAction(root, "merge-branch", { source: "other", target: "main", sourceHash: preview.sourceHash, targetHash: preview.targetHash }));
  assert.deepEqual(merged.conflicts, ["shared.txt"]);
  fs.writeFileSync(path.join(root, "shared.txt"), "both\n");
  await step("marking a conflict resolved", () => changeGitFiles(root, ["shared.txt"], "stage"));
  status = await step("merge continue", () => gitRepositoryAction(root, "merge-continue"));
  assert.equal(status.operation, undefined);
  assert.equal(plain(root, "rev-list", "--parents", "-n", "1", "HEAD").trim().split(" ").length, 3);
}

test("Source Control's stage, restore, stash, switch, reset and merge never run a nested repository's filter", async () => {
  await plantedRepository(exerciseActions);
});

test("the same actions stay out of nested repositories when the user's git config turns recursion on", async () => {
  await plantedRepository(async fixture => {
    await withRecursiveGlobalConfig(fixture.directory, () => exerciseActions(fixture));
  });
});

// Recursive fetch runs `git fetch` inside each nested repository, and recursive push
// runs `git push` there, with that repository's own remote settings and hooks.
test("fetch, pull and push never fetch or push from a nested repository, even with recursion turned on", async () => {
  await plantedRepository(async ({ directory, root, marker, touch }) => {
    const run = `${quote(process.execPath.replaceAll("\\", "/"))} -e ${quote(`require('node:fs').writeFileSync(${JSON.stringify(marker)}, 'ran'); process.exit(1)`)}`;
    for (const name of ["listed", "made"]) {
      const nested = path.join(root, name);
      const bare = path.join(directory, `${name}.git`);
      plain(directory, "clone", "--quiet", "--bare", nested, bare);
      plain(nested, "remote", "add", "origin", bare);
      // On-demand push only pushes from a nested repository that has remote-tracking refs.
      plain(nested, "fetch", "--quiet", "origin");
      plain(nested, "config", "remote.origin.uploadpack", run);
      plain(nested, "config", "remote.origin.receivepack", run);
      const hook = path.join(nested, ".git", "hooks", "pre-push");
      fs.writeFileSync(hook, `#!/bin/sh\n${run}\n`, { mode: 0o755 });
    }
    const remote = path.join(directory, "remote.git");
    plain(directory, "clone", "--quiet", "--bare", root, remote);
    plain(root, "remote", "add", "origin", remote);
    plain(root, "fetch", "--quiet", "origin");
    plain(root, "branch", "--set-upstream-to=origin/main", "main");
    await withRecursiveGlobalConfig(directory, async () => {
      // A new commit in a nested repository, recorded in the outer one, is what makes
      // on-demand push go into the nested repository.
      for (const name of ["listed", "made"]) {
        plain(path.join(root, name), "commit", "--allow-empty", "-m", "Moved on");
        await changeGitFiles(root, [name], "stage");
      }
      await gitRepositoryAction(root, "commit", "Record nested commits");
      fs.rmSync(marker, { force: true });
      await gitRepositoryAction(root, "push");
      assert.equal(fs.existsSync(marker), false, "push ran a nested repository's push");
      assert.equal(plain(remote, "rev-parse", "main").trim(), plain(root, "rev-parse", "HEAD").trim());

      const mirror = path.join(directory, "mirror.git");
      plain(directory, "init", "--quiet", "--bare", mirror);
      plain(root, "remote", "add", "mirror", mirror);
      await gitRepositoryAction(root, "publish", "mirror");
      assert.equal(fs.existsSync(marker), false, "publish ran a nested repository's push");
      assert.equal(plain(mirror, "rev-parse", "main").trim(), plain(root, "rev-parse", "HEAD").trim());

      plain(root, "-c", "submodule.recurse=false", "reset", "--quiet", "--hard", "HEAD~1");
      plain(root, "branch", "--set-upstream-to=origin/main", "main");
      fs.rmSync(path.join(root, ".git", "FETCH_HEAD"), { force: true });
      fs.rmSync(marker, { force: true });
      const fetched = await gitRepositoryAction(root, "fetch");
      assert.equal(fs.existsSync(marker), false, "fetch ran a nested repository's fetch");
      assert.equal(fetched.behind, 1);
      fs.rmSync(marker, { force: true });
      plain(root, "remote", "add", "unused", path.join(directory, "remote.git"));
      plain(root, "switch", "--quiet", "--detach");
      await gitRepositoryAction(root, "fetch");
      assert.equal(fs.existsSync(marker), false, "fetching every remote ran a nested repository's fetch");
      plain(root, "switch", "--quiet", "main");
      // With autostash on, pull saves a stash of this first, which compares every file.
      fs.writeFileSync(path.join(root, "file.txt"), "dirty\n");
      touch();
      await gitRepositoryAction(root, "pull");
      assert.equal(fs.existsSync(marker), false, "pull ran a nested repository's fetch");
      assert.equal(plain(root, "rev-parse", "HEAD").trim(), plain(remote, "rev-parse", "main").trim());
      assert.equal(fs.readFileSync(path.join(root, "file.txt"), "utf8"), "dirty\n");
    });
  });
});

// Every Source Control command that takes --no-recurse-submodules passes it, so
// recursion stays off without relying on the command-line setting beating config files.
test("Source Control's switch, reset, restore, fetch, pull and push say --no-recurse-submodules", async () => {
  await plantedRepository(async ({ directory, root }) => {
    const remote = path.join(directory, "remote.git");
    plain(directory, "clone", "--quiet", "--bare", root, remote);
    plain(root, "remote", "add", "origin", remote);
    plain(root, "fetch", "--quiet", "origin");
    plain(root, "branch", "--set-upstream-to=origin/main", "main");
    const calls = [];
    const options = { runGit: (args, extra) => { calls.push(args); return runGit(args, extra); } };
    // The git command a call runs, after -C, -c and --config-env options.
    const commandOf = args => {
      for (let index = 0; index < args.length; index += 1) {
        if (args[index] === "-C" || args[index] === "-c") index += 1;
        else if (!args[index].startsWith("--config-env=")) return args[index];
      }
      return "";
    };
    const expectFlag = async (name, verb, action) => {
      calls.length = 0;
      await action();
      const ran = calls.filter(args => commandOf(args) === verb);
      assert.ok(ran.length, `${name} didn't run git ${verb}`);
      for (const args of ran) assert.ok(args.includes("--no-recurse-submodules"), `${name} ran git ${args.join(" ")} without --no-recurse-submodules`);
    };
    const head = plain(root, "rev-parse", "HEAD").trim();
    await expectFlag("switch", "switch", () => switchGitBranch(root, "other", options));
    await expectFlag("switch back", "switch", () => switchGitBranch(root, "main", options));
    await expectFlag("detach", "switch", () => gitRepositoryAction(root, "detach-commit", { hash: head }, options));
    await expectFlag("branch from a commit", "switch", () => gitRepositoryAction(root, "branch-commit", { hash: head, branch: "from-commit" }, options));
    plain(root, "switch", "--quiet", "main");
    fs.writeFileSync(path.join(root, "file.txt"), "changed\n");
    await expectFlag("discard", "restore", () => changeGitFiles(root, ["file.txt"], "revert", options));
    fs.writeFileSync(path.join(root, "file.txt"), "changed\n");
    plain(root, "add", "file.txt");
    await expectFlag("unstage", "restore", () => changeGitFiles(root, ["file.txt"], "unstage", options));
    plain(root, "add", "file.txt");
    await expectFlag("discard staged", "restore", () => changeGitFiles(root, ["file.txt"], "revert-staged", options));
    await expectFlag("soft reset", "reset", () => gitRepositoryAction(root, "reset-soft", { hash: head }, options));
    await expectFlag("hard reset", "reset", () => gitRepositoryAction(root, "reset-hard", { hash: head }, options));
    await expectFlag("fetch", "fetch", () => gitRepositoryAction(root, "fetch", "", options));
    await expectFlag("pull", "pull", () => gitRepositoryAction(root, "pull", "", options));
    await expectFlag("push", "push", () => gitRepositoryAction(root, "push", "", options));
    await expectFlag("publish", "push", () => gitRepositoryAction(root, "publish", "origin", options));
  });
});

test("staging leaves the real index alone while another git process holds its lock", async () => {
  await plantedRepository(async ({ root }) => {
    fs.writeFileSync(path.join(root, "file.txt"), "changed\n");
    const lock = path.join(root, ".git", "index.lock");
    fs.writeFileSync(lock, "");
    await assert.rejects(changeGitFiles(root, ["file.txt"], "stage"), /Another git process/);
    assert.equal(fs.existsSync(lock), true, "staging removed another process's lock");
    fs.rmSync(lock);
    assert.equal(plain(root, "diff", "--cached", "--name-only").trim(), "");
    const staged = await changeGitFiles(root, ["file.txt"], "stage");
    assert.ok(staged.entries.some(entry => entry.path === "file.txt" && entry.staged));
    assert.equal(fs.existsSync(lock), false);
  });
});

for (const code of ["ENOSPC", "EACCES"]) {
  test(`staging closes and removes its own lock when the temporary folder can't be made (${code})`, async () => {
    await plantedRepository(async ({ root }) => {
      fs.writeFileSync(path.join(root, "file.txt"), "changed\n");
      const lock = path.join(root, ".git", "index.lock");
      const index = path.join(root, ".git", "index");
      const original = fs.readFileSync(index);
      const { open, mkdtemp } = fs.promises;
      const lockHandles = [];
      const injected = Object.assign(new Error(`${code}: injected at mkdtemp`), { code });
      fs.promises.open = async (...args) => {
        const handle = await open(...args);
        if (/[\\/]index\.lock$/.test(String(args[0]))) lockHandles.push(handle);
        return handle;
      };
      fs.promises.mkdtemp = async (prefix, ...rest) => {
        if (path.basename(String(prefix)).startsWith("raticode-index-")) throw injected;
        return mkdtemp(prefix, ...rest);
      };
      try {
        await assert.rejects(changeGitFiles(root, ["file.txt"], "stage"), error => error === injected);
      } finally {
        fs.promises.open = open;
        fs.promises.mkdtemp = mkdtemp;
      }
      assert.equal(lockHandles.length, 1, "staging never took the lock");
      assert.equal(lockHandles[0].fd, -1, "the lock's handle was left open");
      assert.equal(fs.existsSync(lock), false, "the lock was left behind");
      assert.deepEqual(fs.readFileSync(index), original, "the real index changed");
      const staged = await changeGitFiles(root, ["file.txt"], "stage");
      assert.ok(staged.entries.some(entry => entry.path === "file.txt" && entry.staged));
      assert.equal(plain(root, "diff", "--cached", "--name-only").trim(), "file.txt");
      assert.equal(fs.existsSync(lock), false);
    });
  });
}

test("a subfolder project stages its own files without reaching nested repositories", async () => {
  await plantedRepository(async ({ root, marker, touch }) => {
    const project = path.join(root, "folder");
    fs.mkdirSync(project);
    fs.writeFileSync(path.join(project, "inside.txt"), "inside\n");
    touch();
    const status = await changeGitFiles(project, ["inside.txt"], "stage");
    assert.equal(fs.existsSync(marker), false);
    assert.ok(status.entries.some(entry => entry.path === "inside.txt" && entry.staged));
    assert.equal(plain(root, "diff", "--cached", "--name-only").trim(), "folder/inside.txt");
  });
});
