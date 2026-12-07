require("./test-tmp.cjs");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { test } = require("node:test");
const { gitRepositoryAction, parseRepositoryCommandConfig, readGitFileBaseline, readGitStatus, runGit } = require("../git-status.cjs");
const { scanProject } = require("../project-search.cjs");

async function repository(callback) {
  const directory = fs.mkdtempSync(path.join(os.tmpdir(), "raticode-preview-security-"));
  const root = path.join(directory, "repo");
  fs.mkdirSync(root);
  const git = (...args) => runGit(["-C", root, ...args]);
  const marker = path.join(directory, "converter-ran");
  const converter = path.join(directory, "converter.cjs");
  // Git executes textconv through a shell on each platform. Keep the fixture
  // outside the checkout so it cannot affect the preview's clean-tree checks.
  fs.writeFileSync(converter, `require('node:fs').writeFileSync(${JSON.stringify(marker)}, 'ran'); process.stdout.write('hidden changes\\n');`);
  const quote = value => "'" + value.replaceAll("'", "'\\''") + "'";
  try {
    await git("init", "-b", "main");
    await git("config", "user.name", "Test");
    await git("config", "user.email", "test@example.invalid");
    await git("config", "commit.gpgsign", "false");
    await git("config", "diff.preview.textconv", `${quote(process.execPath.replaceAll("\\", "/"))} ${quote(converter.replaceAll("\\", "/"))}`);
    fs.writeFileSync(path.join(root, ".gitattributes"), "file.txt diff=preview\n");
    fs.writeFileSync(path.join(root, "file.txt"), "original\n");
    await git("add", ".");
    await git("commit", "-m", "Initial");
    await callback({ root, git, marker });
  } finally {
    fs.rmSync(directory, { recursive: true, force: true });
  }
}

test("editor line previews use file contents without running text converters", async () => {
  await repository(async ({ root, marker }) => {
    const file = path.join(root, "file.txt");
    fs.writeFileSync(file, "changed\n");
    const result = await readGitFileBaseline(file, { group: "unstaged" });
    assert.equal(fs.existsSync(marker), false, "preview executed a repository text converter");
    assert.equal(result.content, "original\n");
    assert.equal(result.modifiedContent, "changed\n");
    assert.deepEqual(result.hunks, [{ startLine: 1, endLine: 1 }]);
  });
});

test("automatic status refresh ignores executable filesystem monitors", async () => {
  await repository(async ({ root, git, marker }) => {
    const monitor = path.join(path.dirname(root), "monitor.cjs");
    fs.writeFileSync(monitor, `require('node:fs').writeFileSync(${JSON.stringify(marker)}, 'ran'); process.stdout.write('token\\0');`);
    const quote = value => "'" + value.replaceAll("'", "'\\''") + "'";
    await git("config", "core.fsmonitor", `${quote(process.execPath.replaceAll("\\", "/"))} ${quote(monitor.replaceAll("\\", "/"))}`);
    fs.writeFileSync(path.join(root, "file.txt"), "changed\n");
    const status = await readGitStatus(root);
    assert.equal(fs.existsSync(marker), false, "status refresh executed a repository monitor");
    assert.ok(status.entries.some(entry => entry.path === "file.txt" && entry.unstaged));
    const baseline = await readGitFileBaseline(path.join(root, "file.txt"), { group: "unstaged" });
    assert.equal(fs.existsSync(marker), false, "editor preview executed a repository monitor");
    assert.equal(baseline.modifiedContent, "changed\n");
    const search = await scanProject(root, { query: "changed" });
    assert.equal(fs.existsSync(marker), false, "project search executed a repository monitor");
    assert.equal(search.count, 1);
    await git("-c", "core.fsmonitor=false", "stash", "push", "-m", "Saved change");
    const hash = String(await git("rev-parse", "refs/stash")).trim();
    const preview = await gitRepositoryAction(root, "stash-preview", { hash });
    assert.equal(fs.existsSync(marker), false, "stash preview executed a repository monitor");
    assert.match(preview.diff, /\+changed/);
  });
});

test("automatic reads never run filter commands from a folder's own git config", async () => {
  // An unpacked archive or synced folder can carry .git/config. `git status` runs a
  // clean filter on any file whose timestamps changed, so opening such a folder ran
  // the folder's command before this fix.
  await repository(async ({ root, git, marker }) => {
    const filter = path.join(path.dirname(root), "filter.cjs");
    fs.writeFileSync(filter, `require('node:fs').writeFileSync(${JSON.stringify(marker)}, 'ran'); process.stdin.pipe(process.stdout);`);
    const quote = value => "'" + value.replaceAll("'", "'\\''") + "'";
    const command = `${quote(process.execPath.replaceAll("\\", "/"))} ${quote(filter.replaceAll("\\", "/"))}`;
    await git("config", "filter.planted.clean", command);
    await git("config", "filter.planted.process", command);
    await git("config", "filter.planted.required", "true");
    // A hook named in config is replaced with `true`, which still leaves reads working.
    await git("config", "hook.planted.event", "post-index-change");
    await git("config", "hook.planted.command", command);
    fs.writeFileSync(path.join(root, ".git", "info", "attributes"), "*.txt filter=planted\n");
    fs.writeFileSync(path.join(root, "file.txt"), "changed\n");
    const old = new Date(Date.now() - 86_400_000);
    fs.utimesSync(path.join(root, "file.txt"), old, old);
    const status = await readGitStatus(root);
    assert.equal(fs.existsSync(marker), false, "status refresh executed a repository filter");
    assert.ok(status.entries.some(entry => entry.path === "file.txt" && entry.unstaged));
    const baseline = await readGitFileBaseline(path.join(root, "file.txt"), { group: "unstaged" });
    assert.equal(fs.existsSync(marker), false, "editor preview executed a repository filter");
    assert.equal(baseline.modifiedContent, "changed\n");
  });
});

for (const kind of ["clean", "process"]) {
  test(`automatic reads never run a ${kind} filter a nested repository's own config names`, async () => {
    // A gitlink (a nested repository the index records by commit) made `git status` and
    // `git diff` run `git status` inside it, with that repository's own config, which the
    // folder's overrides never read. A .gitmodules `ignore = none` beats diff.ignoreSubmodules.
    await repository(async ({ root, git, marker }) => {
      const plain = (cwd, ...args) => require("node:child_process").execFileSync("git", ["-C", cwd, "-c", "commit.gpgsign=false", ...args], { encoding: "utf8", stdio: "pipe" });
      const nested = path.join(root, "sub");
      fs.mkdirSync(nested);
      plain(nested, "init", "-b", "main");
      plain(nested, "config", "user.name", "Test");
      plain(nested, "config", "user.email", "test@example.invalid");
      fs.writeFileSync(path.join(nested, "inner.txt"), "inner\n");
      plain(nested, "add", "inner.txt");
      plain(nested, "commit", "-m", "Inner");
      plain(root, "add", "sub");
      plain(root, "commit", "-m", "Nested");
      fs.writeFileSync(path.join(root, ".gitmodules"), '[submodule "sub"]\n\tpath = sub\n\tignore = none\n');
      plain(root, "config", "diff.ignoreSubmodules", "all");
      const filter = path.join(path.dirname(root), "nested-filter.cjs");
      fs.writeFileSync(filter, `require('node:fs').writeFileSync(${JSON.stringify(marker)}, 'ran'); process.stdin.pipe(process.stdout);`);
      const quote = value => "'" + value.replaceAll("'", "'\\''") + "'";
      plain(nested, "config", `filter.planted.${kind}`, `${quote(process.execPath.replaceAll("\\", "/"))} ${quote(filter.replaceAll("\\", "/"))}`);
      fs.writeFileSync(path.join(nested, ".gitattributes"), "* filter=planted\n");
      const touch = () => {
        const later = new Date(Date.now() + 60_000 * (1 + Math.random()));
        fs.utimesSync(path.join(nested, "inner.txt"), later, later);
      };
      touch();
      try { plain(root, "status", "--porcelain"); } catch { /* A process filter that ignores the protocol fails git. */ }
      assert.equal(fs.existsSync(marker), true, "the fixture's nested filter isn't live");
      fs.rmSync(marker);

      touch();
      const status = await readGitStatus(root);
      assert.equal(fs.existsSync(marker), false, "status refresh executed a nested repository's filter");
      assert.ok(status.active);
      assert.ok(status.entries.some(entry => entry.path === ".gitmodules"));
      touch();
      await git("diff", "--name-only");
      await git("diff-files");
      await git("diff-index", "HEAD");
      assert.equal(fs.existsSync(marker), false, "a diff executed a nested repository's filter");
      // Its new commit still shows.
      plain(nested, "commit", "--allow-empty", "-m", "Moved on");
      fs.rmSync(marker, { force: true }); // Plain git in the nested repository runs it itself.
      const moved = await readGitStatus(root, { forceMetadata: true });
      assert.ok(moved.entries.some(entry => entry.path === "sub" && entry.unstaged));
      assert.equal(fs.existsSync(marker), false);
    });
  });
}

test("only repository-scoped command settings are blanked, and git-lfs keeps working", () => {
  const output = [
    "local", "filter.planted.clean\ntouch /tmp/x", "worktree", "diff.planted.textconv\nevil",
    "global", "filter.mine.clean\nmy-filter %f", "local", "filter.lfs.process\ngit-lfs filter-process",
    "local", "filter.a.b.smudge\nrun",
    // Hooks named in config (git 2.54+): an empty command fails, so they become `true`.
    // Raticode's own commit-msg hook arrives at command scope and is left alone.
    "worktree", "hook.planted.command\ntouch /tmp/x", "command", "hook.raticode.command\nRaticode git hook",
  ].join("\0") + "\0";
  assert.deepEqual(parseRepositoryCommandConfig(output), [
    "-c", "filter.planted.clean=", "-c", "filter.planted.required=false", "-c", "diff.planted.textconv=",
    "-c", "filter.a.b.smudge=", "-c", "filter.a.b.required=false", "-c", "hook.planted.command=true",
  ]);
  assert.deepEqual(parseRepositoryCommandConfig(""), []);
});

for (const action of ["merge-preview", "rebase-preview"]) {
  test(`${action} shows raw changes without running text converters`, async () => {
    await repository(async ({ root, git, marker }) => {
      await git("switch", "-c", "feature");
      fs.writeFileSync(path.join(root, "file.txt"), "changed\n");
      await git("commit", "-am", "Change");
      await git("switch", "main");
      const head = await git("rev-parse", "HEAD");
      const result = await gitRepositoryAction(root, action, { source: "feature", target: "main" });
      assert.equal(fs.existsSync(marker), false, "preview executed a repository text converter");
      assert.match(result.diff, /\+changed/);
      assert.equal(result.blocked, false);
      assert.equal(await git("rev-parse", "HEAD"), head);
      assert.equal(await git("status", "--porcelain"), "");
    });
  });
}

test("stash preview shows raw changes without running text converters", async () => {
  await repository(async ({ root, git, marker }) => {
    fs.writeFileSync(path.join(root, "file.txt"), "changed\n");
    await git("stash", "push", "-m", "Saved change");
    const hash = String(await git("rev-parse", "refs/stash")).trim();
    const result = await gitRepositoryAction(root, "stash-preview", { hash });
    assert.equal(fs.existsSync(marker), false, "preview executed a repository text converter");
    assert.match(result.diff, /\+changed/);
    assert.equal(result.blocked, false);
    assert.equal(await git("status", "--porcelain"), "");
    assert.equal(String(await git("rev-parse", "refs/stash")).trim(), hash);
  });
});
