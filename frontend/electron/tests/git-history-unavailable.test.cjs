const test = require("node:test");
const assert = require("node:assert/strict");
const childProcess = require("node:child_process");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { readGitHistory } = require("../git-status.cjs");

// Git itself, not a wrapper on PATH that might drop GIT_OBJECT_DIRECTORY for this repository.
function realGit() {
  const execPath = childProcess.execFileSync("git", ["--exec-path"], { encoding: "utf8" }).trim();
  const binary = path.join(execPath, process.platform === "win32" ? "git.exe" : "git");
  return fs.existsSync(binary) ? binary : "git";
}

function cleanEnv(extra = {}) {
  const env = Object.fromEntries(Object.entries(process.env).filter(([key]) => !/^GIT_(OBJECT_DIRECTORY|ALTERNATE_OBJECT_DIRECTORIES|DIR|WORK_TREE|INDEX_FILE)$/.test(key)));
  return { ...env, GIT_AUTHOR_NAME: "Test", GIT_AUTHOR_EMAIL: "test@example.invalid", GIT_COMMITTER_NAME: "Test", GIT_COMMITTER_EMAIL: "test@example.invalid", ...extra };
}

// A sandboxed worker's turn writes its commits to an objects folder of its own and
// copies them in when it ends. Until then its branch names a commit the repository lacks.
test("history shows the other branches while a worker's branch tip is still in its own objects folder", async () => {
  const base = fs.mkdtempSync(path.join(os.tmpdir(), "rem-history-unavailable-"));
  const root = path.join(base, "repo");
  const worktree = path.join(base, "worker");
  const quarantine = path.join(base, "quarantine");
  const git = (cwd, args, env = cleanEnv()) => childProcess.execFileSync(realGit(), ["-C", cwd, ...args], { encoding: "utf8", stdio: "pipe", env }).trim();
  const saved = { GIT_OBJECT_DIRECTORY: process.env.GIT_OBJECT_DIRECTORY, GIT_ALTERNATE_OBJECT_DIRECTORIES: process.env.GIT_ALTERNATE_OBJECT_DIRECTORIES };
  delete process.env.GIT_OBJECT_DIRECTORY;
  delete process.env.GIT_ALTERNATE_OBJECT_DIRECTORIES;
  try {
    fs.mkdirSync(root);
    git(root, ["init", "-q", "-b", "main"]);
    git(root, ["commit", "-q", "--allow-empty", "-m", "base"]);
    git(root, ["tag", "-a", "v1", "-m", "version"]);
    git(root, ["commit", "-q", "--allow-empty", "-m", "main work"]);
    git(root, ["worktree", "add", "-q", "-b", "task-branch", worktree]);
    fs.mkdirSync(quarantine);
    const objects = path.join(root, ".git", "objects");
    git(worktree, ["commit", "-q", "--allow-empty", "-m", "worker commit"], cleanEnv({ GIT_OBJECT_DIRECTORY: quarantine, GIT_ALTERNATE_OBJECT_DIRECTORIES: objects }));
    // An annotated tag whose tag object is also still with the worker.
    git(worktree, ["tag", "-a", "worker-tag", "-m", "worker tag"], cleanEnv({ GIT_OBJECT_DIRECTORY: quarantine, GIT_ALTERNATE_OBJECT_DIRECTORIES: objects }));
    const workerCommit = git(worktree, ["rev-parse", "HEAD"]);
    assert.notEqual(git(root, ["cat-file", "-t", "main"]), "");
    assert.throws(() => git(root, ["cat-file", "-t", workerCommit]), "The worker's commit must not be in the shared objects folder yet");

    let history = await readGitHistory(root);
    assert.equal(history.active, true);
    assert.deepEqual(history.commits.map(commit => commit.subject), ["main work", "base"]);
    assert.deepEqual(history.unavailable, [
      { id: "refs/heads/task-branch", name: "task-branch", type: "local" },
      { id: "refs/tags/worker-tag", name: "worker-tag", type: "tag" },
    ]);
    assert.deepEqual(history.refs.map(ref => ref.name).sort(), ["main", "v1"]);
    // The annotated tag still sits on the commit it points at.
    assert.ok(history.commits.find(commit => commit.subject === "base").labels.some(ref => ref.name === "v1"));
    assert.ok(history.commits[0].isHead);

    // A filter saved while the branch was there keeps working without it.
    history = await readGitHistory(root, { refs: ["refs/heads/main", "refs/heads/task-branch"] });
    assert.deepEqual(history.commits.map(commit => commit.subject), ["main work", "base"]);
    assert.deepEqual((await readGitHistory(root, { refs: ["refs/heads/task-branch"] })).commits, []);
    assert.deepEqual((await readGitHistory(root, { ref: "tag" })).commits.map(commit => commit.subject), ["base"]);

    // The turn ends and its objects join the repository: the branch shows up.
    fs.cpSync(quarantine, objects, { recursive: true });
    history = await readGitHistory(root);
    assert.deepEqual(history.unavailable, []);
    assert.deepEqual(history.commits.map(commit => commit.subject), ["worker commit", "main work", "base"]);
    assert.ok(history.commits[0].labels.some(ref => ref.name === "task-branch"));
  } finally {
    for (const [key, value] of Object.entries(saved)) if (value !== undefined) process.env[key] = value;
    fs.rmSync(base, { recursive: true, force: true });
  }
});

test("history passes its stdin input to git and asks cat-file only about object names", async () => {
  const calls = [];
  const runner = async (args, options = {}) => {
    calls.push({ args, input: options.input });
    const command = args[2];
    if (command === "rev-parse" && args.includes("--show-toplevel")) return "/repo\n";
    if (command === "rev-parse") return `${"a".repeat(40)}\n`;
    if (command === "symbolic-ref") return "refs/heads/main\n";
    if (command === "for-each-ref") return `refs/heads/main\t${"a".repeat(40)}\t\t\t\nrefs/heads/gone\t${"b".repeat(40)}\t\t\t\n`;
    if (command === "cat-file") return `${"a".repeat(40)} commit 10\n${"b".repeat(40)}^{} missing\n${"a".repeat(40)} commit 10\n`;
    if (command === "log") return "";
    throw new Error(`unexpected ${args.join(" ")}`);
  };
  const history = await readGitHistory("/repo", { runGit: runner });
  assert.deepEqual(history.unavailable, [{ id: "refs/heads/gone", name: "gone", type: "local" }]);
  assert.equal(calls.find(call => call.args[2] === "cat-file").input, `${"a".repeat(40)}^{}\n${"b".repeat(40)}^{}\n${"a".repeat(40)}^{}\n`);
  const log = calls.find(call => call.args[2] === "log");
  assert.ok(!log.args.some(arg => ["--branches", "--remotes", "--tags", "--all"].includes(arg)));
  assert.equal(log.input, "HEAD\nrefs/heads/main\n");
});
