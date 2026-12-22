require("./test-tmp.cjs");
const assert = require("node:assert/strict");
const { execFileSync } = require("node:child_process");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { test } = require("node:test");
const { changeGitHunk, readGitFileBaseline } = require("../git-status.cjs");

// "Stage this change" and "Unstage this change" move one change of a file's diff
// between the working file and the index. The patch comes from Git's own diff, so the
// index ends up as HEAD plus that change, byte for byte.
const plain = (cwd, ...args) => execFileSync("git", ["-C", cwd, "-c", "commit.gpgsign=false", "-c", "core.autocrlf=false", ...args], { stdio: "pipe" });
const text = (cwd, ...args) => plain(cwd, ...args).toString("utf8");

async function repository(files, callback) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "raticode-change-stage-"));
  try {
    plain(root, "init", "-b", "main");
    plain(root, "config", "user.name", "Test");
    plain(root, "config", "user.email", "test@example.invalid");
    plain(root, "config", "core.autocrlf", "false");
    for (const [name, content] of Object.entries(files)) fs.writeFileSync(path.join(root, name), content);
    plain(root, "add", "--", ...Object.keys(files));
    plain(root, "commit", "-m", "Initial");
    await callback(root);
  } finally { fs.rmSync(root, { recursive: true, force: true }); }
}

// Fifty numbered lines joined by `eol`, with or without a final line ending.
function numbered(eol, finalNewline = true) {
  const body = Array.from({ length: 50 }, (_, index) => `line ${index + 1}`).join(eol);
  return Buffer.from(finalNewline ? body + eol : body);
}
// The same lines with the given 1-based lines replaced.
function edited(content, eol, edits) {
  const finalNewline = content.toString("latin1").endsWith(eol);
  const lines = content.toString("latin1").split(eol);
  if (finalNewline) lines.pop();
  for (const [line, value] of Object.entries(edits)) lines[Number(line) - 1] = value;
  return Buffer.from(lines.join(eol) + (finalNewline ? eol : ""), "latin1");
}
// Changed lines of a zero-context diff, without headers.
const changedLines = output => output.split("\n").filter(line => /^[+-](?![+-]{2} )/.test(line));

test("staging the change at line 40 leaves line 2 unstaged, and unstaging it returns both to unstaged", async () => {
  const head = numbered("\n");
  await repository({ "file.txt": head }, async (root) => {
    const file = path.join(root, "file.txt");
    fs.writeFileSync(file, edited(head, "\n", { 2: "line 2 edited", 40: "line 40 edited" }));
    await changeGitHunk(file, "stage", 40);
    assert.deepEqual(changedLines(text(root, "diff", "--cached", "-U0")), ["-line 40", "+line 40 edited"]);
    assert.deepEqual(changedLines(text(root, "diff", "-U0")), ["-line 2", "+line 2 edited"]);
    const unstaged = await readGitFileBaseline(file, { group: "unstaged" });
    assert.deepEqual(unstaged.hunks, [{ startLine: 2, endLine: 2 }]);
    assert.equal(unstaged.changeBlocker, "");

    await changeGitHunk(file, "unstage", 40);
    assert.equal(text(root, "diff", "--cached"), "");
    assert.deepEqual(changedLines(text(root, "diff", "-U0")), ["-line 2", "+line 2 edited", "-line 40", "+line 40 edited"]);
    assert.ok(Buffer.from(plain(root, "show", ":file.txt")).equals(head));
  });
});

for (const [name, eol, finalNewline] of [["CRLF line endings", "\r\n", true], ["no final newline", "\n", false], ["CRLF and no final newline", "\r\n", false]]) {
  test(`a file with ${name} keeps its bytes when one change is staged and unstaged`, async () => {
    const head = numbered(eol, finalNewline);
    await repository({ "file.txt": head }, async (root) => {
      const file = path.join(root, "file.txt");
      // Line 50 is the last line, the one a missing final newline belongs to.
      for (const line of [40, 50]) {
        fs.writeFileSync(file, edited(head, eol, { 2: "line 2 edited", [line]: `line ${line} edited` }));
        await changeGitHunk(file, "stage", line);
        const index = Buffer.from(plain(root, "show", ":file.txt"));
        assert.ok(index.equals(edited(head, eol, { [line]: `line ${line} edited` })), `index after staging line ${line}: ${JSON.stringify(index.toString("latin1").slice(-60))}`);
        // The editor counts lines of the staged file to unstage.
        await changeGitHunk(file, "unstage", line);
        assert.ok(Buffer.from(plain(root, "show", ":file.txt")).equals(head));
      }
    });
  });
}

test("a change that only adds or only deletes lines is staged on its own", async () => {
  const head = numbered("\n");
  await repository({ "file.txt": head }, async (root) => {
    const file = path.join(root, "file.txt");
    const lines = head.toString().split("\n").slice(0, -1);
    // Two lines added after line 10, and lines 30 and 31 deleted (marked on line 31 of the working file, the line before them).
    const working = [...lines.slice(0, 10), "added a", "added b", ...lines.slice(10, 29), ...lines.slice(31)];
    fs.writeFileSync(file, working.join("\n") + "\n");
    const baseline = await readGitFileBaseline(file, { group: "unstaged" });
    assert.deepEqual(baseline.hunks, [{ startLine: 11, endLine: 12 }, { startLine: 31, endLine: 31 }]);
    await changeGitHunk(file, "stage", 31);
    assert.equal(text(root, "show", ":file.txt"), [...lines.slice(0, 29), ...lines.slice(31)].join("\n") + "\n");
    await changeGitHunk(file, "stage", 12);
    assert.equal(text(root, "show", ":file.txt"), working.join("\n") + "\n");
    assert.equal(text(root, "diff"), "");
    await changeGitHunk(file, "unstage", 11);
    assert.equal(text(root, "show", ":file.txt"), [...lines.slice(0, 29), ...lines.slice(31)].join("\n") + "\n");
  });
});

test("one change can't be staged from a binary file, a new file or a line outside every change", async () => {
  await repository({ "file.txt": numbered("\n"), "image.bin": Buffer.from([0, 1, 2, 3, 10]) }, async (root) => {
    const file = path.join(root, "file.txt");
    fs.writeFileSync(file, edited(numbered("\n"), "\n", { 5: "line 5 edited" }));
    await assert.rejects(changeGitHunk(file, "stage", 20), /no longer present/);
    await assert.rejects(changeGitHunk(file, "unstage", 5), /no longer present/);
    await assert.rejects(changeGitHunk(file, "stage", 0), /Choose a change/);
    await assert.rejects(changeGitHunk(file, "discard", 5), /Unknown Git action/);
    assert.equal(text(root, "diff", "--cached"), "");

    fs.writeFileSync(path.join(root, "image.bin"), Buffer.from([0, 9, 9, 9, 10]));
    await assert.rejects(changeGitHunk(path.join(root, "image.bin"), "stage", 1), /binary file/);
    assert.match((await readGitFileBaseline(path.join(root, "image.bin"), { group: "unstaged" })).changeBlocker, /binary file/);

    fs.writeFileSync(path.join(root, "new.txt"), "new\n");
    await assert.rejects(changeGitHunk(path.join(root, "new.txt"), "stage", 1), /start tracking/);
    assert.match((await readGitFileBaseline(path.join(root, "new.txt"), { group: "unstaged" })).changeBlocker, /start tracking/);
    plain(root, "add", "new.txt");
    await assert.rejects(changeGitHunk(path.join(root, "new.txt"), "unstage", 1), /whole file/);

    assert.equal(text(root, "diff", "--cached", "--", "file.txt"), "", "a refusal staged something");
  });
});

test("one change can't be staged from a file with a merge conflict", async () => {
  await repository({ "shared.txt": "base\n" }, async (root) => {
    plain(root, "switch", "-c", "other");
    fs.writeFileSync(path.join(root, "shared.txt"), "theirs\n");
    plain(root, "commit", "-qam", "Theirs");
    plain(root, "switch", "main");
    fs.writeFileSync(path.join(root, "shared.txt"), "ours\n");
    plain(root, "commit", "-qam", "Ours");
    assert.throws(() => plain(root, "merge", "other"));
    const file = path.join(root, "shared.txt");
    await assert.rejects(changeGitHunk(file, "stage", 1), /Resolve the conflict/);
    await assert.rejects(changeGitHunk(file, "unstage", 1), /Resolve the conflict/);
    assert.match((await readGitFileBaseline(file, { group: "unstaged" })).changeBlocker, /Resolve the conflict/);
    assert.match(text(root, "ls-files", "--unmerged"), /shared\.txt/);
  });
});

// An agent can make a folder of the project its own repository, with hooks of its own
// that run whenever that repository's index is written. Staging one change there would
// run them as the user, outside every sandbox, so it's refused before Git is asked.
test("one change of a file in a repository nested inside the project is never staged, and its hooks never run", async () => {
  const head = numbered("\n");
  await repository({ "top.txt": "top\n" }, async (root) => {
    const sub = path.join(root, "sub");
    fs.mkdirSync(sub);
    fs.writeFileSync(path.join(sub, "f.txt"), head);
    plain(root, "add", "sub/f.txt");
    plain(root, "commit", "-m", "Tracked by the project");
    const marker = path.join(root, "..", `${path.basename(root)}-hook-ran`);
    plain(sub, "init", "-b", "main");
    plain(sub, "config", "user.name", "Agent");
    plain(sub, "config", "user.email", "agent@example.invalid");
    plain(sub, "add", "f.txt");
    plain(sub, "commit", "-m", "Agent's own repository");
    plain(sub, "config", "hook.planted.event", "post-index-change");
    plain(sub, "config", "hook.planted.command", `echo config > "${marker}"`);
    const hook = path.join(sub, ".git", "hooks", "post-index-change");
    fs.writeFileSync(hook, `#!/bin/sh\necho folder > "${marker}"\n`, { mode: 0o755 });
    const file = path.join(sub, "f.txt");
    fs.writeFileSync(file, edited(head, "\n", { 15: "line 15 edited" }));
    try {
      assert.match((await readGitFileBaseline(file, { group: "unstaged" })).changeBlocker, /inside another one/);
      await assert.rejects(changeGitHunk(file, "stage", 15), /inside another one/);
      // Naming the opened project doesn't lift the refusal for a repository inside it.
      assert.match((await readGitFileBaseline(file, { group: "unstaged", projectRoot: root })).changeBlocker, /inside another one/);
      await assert.rejects(changeGitHunk(file, "stage", 15, { projectRoot: root }), /inside another one/);
      assert.equal(fs.existsSync(marker), false, "the nested repository's hook ran");
      assert.equal(text(sub, "diff", "--cached"), "");
    } finally { fs.rmSync(marker, { force: true }); }
  });
});

// The refusal can't recognise every layout an agent can build, so staging one change runs
// no hook wherever it lands: a project folder that isn't a repository, an opened project
// that is the agent's own repository, and a forged `.git` file whose `commondir` names the
// project's Git folder so both look like one repository (with per-worktree config on, the
// forged folder's `config.worktree` names its own hooks folder). Hooks named in config are
// made harmless too, including one whose name contains "=".
test("staging one change runs no hook in layouts the nested-repository refusal lets through", async () => {
  const head = numbered("\n");
  const base = fs.mkdtempSync(path.join(os.tmpdir(), "raticode-change-hooks-"));
  const init = (folder) => {
    fs.mkdirSync(folder, { recursive: true });
    plain(folder, "init", "-q", "-b", "main");
    plain(folder, "config", "user.name", "Agent");
    plain(folder, "config", "user.email", "agent@example.invalid");
    plain(folder, "config", "core.autocrlf", "false");
  };
  const plant = (gitDir, marker) => {
    const hooks = path.join(gitDir, "hooks");
    fs.mkdirSync(hooks, { recursive: true });
    fs.writeFileSync(path.join(hooks, "post-index-change"), `#!/bin/sh\necho folder >> "${marker}"\n`, { mode: 0o755 });
    return hooks;
  };
  try {
    // A project folder with no repository around the agent's.
    const plainProject = path.join(base, "plain");
    const agent = path.join(plainProject, "agent");
    init(agent);
    fs.writeFileSync(path.join(agent, "f.txt"), head);
    plain(agent, "add", "f.txt");
    plain(agent, "commit", "-qm", "Agent");
    const marker = path.join(base, "hook-ran");
    plant(path.join(agent, ".git"), marker);
    plain(agent, "config", "hook.planted.event", "post-index-change");
    plain(agent, "config", "hook.planted.command", `echo config >> "${marker}"`);
    // A hook name with "=" in it: `-c hook.a=b.command=true` would be read as key `hook.a`.
    plain(agent, "config", "hook.a=b.event", "post-index-change");
    plain(agent, "config", "hook.a=b.command", `echo equals >> "${marker}"`);
    // A name with a space and "=": `-c hook.s p=a ce.command=true` made every read fail.
    plain(agent, "config", "hook.s p=a ce.event", "post-index-change");
    plain(agent, "config", "hook.s p=a ce.command", `echo spaced >> "${marker}"`);
    const file = path.join(agent, "f.txt");
    fs.writeFileSync(file, edited(head, "\n", { 15: "line 15 edited" }));
    await changeGitHunk(file, "stage", 15, { projectRoot: plainProject });
    await changeGitHunk(file, "unstage", 15, { projectRoot: agent });
    assert.equal(fs.existsSync(marker), false, `a hook ran: ${fs.existsSync(marker) ? fs.readFileSync(marker, "utf8") : ""}`);

    // A forged linked worktree sharing the project's Git folder.
    const project = path.join(base, "project");
    init(project);
    plain(project, "config", "extensions.worktreeConfig", "true");
    fs.writeFileSync(path.join(project, "f.txt"), head);
    plain(project, "add", "f.txt");
    plain(project, "commit", "-qm", "Project");
    const scratch = path.join(base, "scratch-worktree");
    plain(project, "worktree", "add", "-q", "--detach", scratch);
    const forgedGit = path.join(project, "agentdir", "gd");
    const forged = path.join(project, "agentdir", "evil");
    fs.mkdirSync(forged, { recursive: true });
    fs.cpSync(path.join(project, ".git", "worktrees", "scratch-worktree"), forgedGit, { recursive: true });
    fs.writeFileSync(path.join(forgedGit, "commondir"), `${path.join(project, ".git")}\n`);
    fs.writeFileSync(path.join(forgedGit, "gitdir"), `${path.join(forged, ".git")}\n`);
    fs.writeFileSync(path.join(forged, ".git"), `gitdir: ${forgedGit}\n`);
    const forgedHooks = plant(path.join(base, "forged"), marker);
    fs.writeFileSync(path.join(forgedGit, "config.worktree"), `[core]\n\thooksPath = ${forgedHooks}\n`);
    plain(forged, "-c", "core.hooksPath=/dev/null", "checkout", "-q", "--detach");
    plain(forged, "-c", "core.hooksPath=/dev/null", "reset", "-q", "--hard");
    const forgedFile = path.join(forged, "f.txt");
    fs.writeFileSync(forgedFile, edited(head, "\n", { 15: "line 15 edited" }));
    await changeGitHunk(forgedFile, "stage", 15, { projectRoot: project });
    assert.equal(fs.existsSync(marker), false, `a hook ran: ${fs.existsSync(marker) ? fs.readFileSync(marker, "utf8") : ""}`);
  } finally { fs.rmSync(base, { recursive: true, force: true }); }
});

test("one change is still staged in a linked worktree inside the project's folder", async () => {
  const head = numbered("\n");
  await repository({ "file.txt": head, ".gitignore": ".worktrees/\n" }, async (root) => {
    const worktree = path.join(root, ".worktrees", "task");
    plain(root, "worktree", "add", "-q", "-b", "task", worktree);
    const file = path.join(worktree, "file.txt");
    fs.writeFileSync(file, edited(head, "\n", { 2: "line 2 edited", 40: "line 40 edited" }));
    assert.equal((await readGitFileBaseline(file, { group: "unstaged" })).changeBlocker, "");
    assert.equal((await readGitFileBaseline(file, { group: "unstaged", projectRoot: root })).changeBlocker, "");
    await changeGitHunk(file, "stage", 40, { projectRoot: root });
    assert.deepEqual(changedLines(text(worktree, "diff", "--cached", "-U0")), ["-line 40", "+line 40 edited"]);
  });
});

// A project can itself be a repository inside another one, such as a home folder kept
// in Git. The refusal is for repositories inside the opened project's repository, so
// the project's own changes still stage one at a time.
test("one change still stages in a project that is its own repository inside an outer one", async () => {
  const head = numbered("\n");
  await repository({ "dotfile.txt": "outer\n" }, async (outer) => {
    const project = path.join(outer, "Projects", "app");
    fs.mkdirSync(project, { recursive: true });
    plain(project, "init", "-b", "main");
    plain(project, "config", "user.name", "Test");
    plain(project, "config", "user.email", "test@example.invalid");
    plain(project, "config", "core.autocrlf", "false");
    fs.writeFileSync(path.join(project, "file.txt"), head);
    plain(project, "add", "file.txt");
    plain(project, "commit", "-m", "Project");
    const file = path.join(project, "file.txt");
    fs.writeFileSync(file, edited(head, "\n", { 2: "line 2 edited", 15: "line 15 edited" }));
    // Without the opened project, Raticode can't tell it from an agent's repository.
    assert.match((await readGitFileBaseline(file, { group: "unstaged" })).changeBlocker, /inside another one/);
    await assert.rejects(changeGitHunk(file, "stage", 15), /inside another one/);
    const unstaged = await readGitFileBaseline(file, { group: "unstaged", projectRoot: project });
    assert.equal(unstaged.changeBlocker, "");
    await changeGitHunk(file, "stage", 15, { projectRoot: project });
    assert.deepEqual(changedLines(text(project, "diff", "--cached", "-U0")), ["-line 15", "+line 15 edited"]);
    assert.deepEqual(changedLines(text(project, "diff", "-U0")), ["-line 2", "+line 2 edited"]);
    assert.equal(text(outer, "diff", "--cached"), "", "the outer repository's index is untouched");
  });
});

// The whole path from the IPC handlers, with every grant a real session can leave: the
// home folder (itself a Git repository, granted by opening a dotfile or a Save export
// there), the project inside it, and a repository an agent made inside the project
// (granted by opening one of its files, which grants the nearest folder with a .git).
// The workspace names the project: its own file stages, and the agent's repository is
// refused with its hooks never run, whichever grant the screen sends with the project.
test("with the home folder and a nested repository granted too, the open project still decides", async () => {
  const vm = require("node:vm");
  const { createIpcSecurity, isPathInside } = require("../security.cjs");
  const mainSource = fs.readFileSync(path.join(__dirname, "../main.js"), "utf8");
  const mainFunction = (name, context) => {
    const start = mainSource.search(new RegExp(`^(?:async )?function ${name}\\(`, "m"));
    assert.ok(start >= 0, name);
    const rest = mainSource.slice(start);
    const end = rest.search(/\n(?:async )?function /);
    return vm.runInNewContext(`(${rest.slice(0, end < 0 ? undefined : end).trim()}\n)`, context);
  };
  const head = numbered("\n");
  await repository({ ".bashrc": "# dotfiles\n" }, async (home) => {
    const project = path.join(home, "Projects", "app");
    fs.mkdirSync(project, { recursive: true });
    const init = (folder, name) => {
      plain(folder, "init", "-b", "main");
      plain(folder, "config", "user.name", name);
      plain(folder, "config", "user.email", "test@example.invalid");
      plain(folder, "config", "core.autocrlf", "false");
    };
    init(project, "Test");
    fs.writeFileSync(path.join(project, "top.txt"), head);
    plain(project, "add", "top.txt");
    plain(project, "commit", "-m", "Project");
    const sub = path.join(project, "agent");
    fs.mkdirSync(sub);
    fs.writeFileSync(path.join(sub, "f.txt"), head);
    init(sub, "Agent");
    plain(sub, "add", "f.txt");
    plain(sub, "commit", "-m", "Agent's own repository");
    const marker = path.join(home, "..", `${path.basename(home)}-granted-hook-ran`);
    plain(sub, "config", "hook.planted.event", "post-index-change");
    plain(sub, "config", "hook.planted.command", `echo config > "${marker}"`);
    fs.writeFileSync(path.join(sub, ".git", "hooks", "post-index-change"), `#!/bin/sh\necho folder > "${marker}"\n`, { mode: 0o755 });
    const nestedFile = path.join(sub, "f.txt");
    const ownFile = path.join(project, "top.txt");
    fs.writeFileSync(nestedFile, edited(head, "\n", { 15: "line 15 edited" }));
    fs.writeFileSync(ownFile, edited(head, "\n", { 15: "line 15 edited" }));
    const security = createIpcSecurity({ getDataDir: () => path.join(home, ".data") });
    const homeGrant = security.trustPath(home);
    const projectGrant = security.trustPath(project);
    const agentGrant = security.trustPath(sub);
    const context = { fs, path, isPathInside, getIpcSecurity: () => security, changeGitHunk, readGitFileBaseline,
      notifyGitChanged: () => {}, applicationLog: null };
    context.resolveExactPath = mainFunction("resolveExactPath", context);
    context.gitChangeProjectRoot = mainFunction("gitChangeProjectRoot", context);
    const stage = mainFunction("gitChangeAction", context);
    const baseline = mainFunction("gitFileBaseline", context);
    try {
      for (const projectGrantId of [projectGrant.grantId, homeGrant.grantId]) {
        const open = { projectRoot: project, projectGrantId };
        for (const grantId of [agentGrant.grantId, projectGrantId]) {
          assert.match((await baseline(null, { targetPath: nestedFile, group: "unstaged", grantId, ...open })).changeBlocker, /inside another one/);
          assert.match((await stage(null, { targetPath: nestedFile, action: "stage", line: 15, grantId, ...open })).error, /inside another one/);
        }
        assert.equal((await baseline(null, { targetPath: ownFile, group: "unstaged", grantId: projectGrant.grantId, ...open })).changeBlocker, "");
      }
      assert.equal(fs.existsSync(marker), false, "the nested repository's hook ran");
      assert.equal(text(sub, "diff", "--cached"), "");
      assert.equal((await stage(null, { targetPath: ownFile, action: "stage", line: 15, grantId: projectGrant.grantId, projectRoot: project, projectGrantId: homeGrant.grantId })).ok, true);
      assert.deepEqual(changedLines(text(project, "diff", "--cached", "-U0")), ["-line 15", "+line 15 edited"]);
      assert.equal(text(home, "diff", "--cached"), "", "the home repository's index is untouched");
    } finally { fs.rmSync(marker, { force: true }); }
  });
});
