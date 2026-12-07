require("./test-tmp.cjs");
const assert = require("node:assert/strict");
const { execFileSync } = require("node:child_process");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { test } = require("node:test");
const { changeGitFiles, readGitStatus, runGit } = require("../git-status.cjs");

// Stage all, Unstage all and Discard all send the whole group in one call: one status
// read checks every path, one git command changes them, and a group with any path
// gone is refused before anything changes.
const plain = (cwd, ...args) => execFileSync("git", ["-C", cwd, "-c", "commit.gpgsign=false", ...args], { encoding: "utf8", stdio: "pipe" });

async function repository(callback) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "raticode-group-actions-"));
  try {
    plain(root, "init", "-b", "main");
    plain(root, "config", "user.name", "Test");
    plain(root, "config", "user.email", "test@example.invalid");
    fs.writeFileSync(path.join(root, "tracked.txt"), "original\n");
    plain(root, "add", "tracked.txt");
    plain(root, "commit", "-m", "Initial");
    await callback(root);
  } finally { fs.rmSync(root, { recursive: true, force: true }); }
}

function countingGit() {
  const calls = [];
  return { calls, runGit: (args, extra) => { calls.push(args); return runGit(args, extra); } };
}

const stagedNames = root => plain(root, "diff", "--cached", "--name-only", "-z").split("\0").filter(Boolean).sort();

test("staging 100 new files as a group runs at most 15 git processes and stages all of them", async () => {
  await repository(async (root) => {
    const names = Array.from({ length: 100 }, (_, index) => `new ${String(index).padStart(3, "0")} [x].txt`);
    for (const name of names) fs.writeFileSync(path.join(root, name), `${name}\n`);
    const { calls, runGit: counted } = countingGit();
    const result = await changeGitFiles(root, names, "stage", { runGit: counted });
    assert.ok(calls.length <= 15, `ran ${calls.length} git processes:\n${calls.map(args => args.join(" ")).join("\n")}`);
    assert.equal(calls.filter(args => args.includes("add")).length, 1, "one git add for the group");
    assert.deepEqual(stagedNames(root), [...names].sort());
    assert.equal(result.entries.filter(entry => entry.staged).length, 100);
  });
});

test("a group with a path gone since the status read is refused before anything is staged", async () => {
  await repository(async (root) => {
    const names = ["a.txt", "b.txt", "c.txt"];
    for (const name of names) fs.writeFileSync(path.join(root, name), "new\n");
    fs.writeFileSync(path.join(root, "tracked.txt"), "changed\n");
    const shown = await readGitStatus(root);
    assert.deepEqual(shown.entries.map(entry => entry.path).sort(), [...names, "tracked.txt"].sort());
    fs.rmSync(path.join(root, "b.txt"));
    await assert.rejects(changeGitFiles(root, ["a.txt", "b.txt", "c.txt", "tracked.txt"], "stage"), /b\.txt is no longer present/);
    assert.deepEqual(stagedNames(root), []);
    await assert.rejects(changeGitFiles(root, ["tracked.txt", "b.txt"], "revert", { trashItem: async () => { throw new Error("trashed"); } }), /no longer present/);
    assert.equal(fs.readFileSync(path.join(root, "tracked.txt"), "utf8"), "changed\n", "nothing was discarded");
  });
});

test("unstaging and discarding a group run one git command each, and new files still go to the trash one by one", async () => {
  await repository(async (root) => {
    for (const name of ["one.txt", "two.txt"]) {
      fs.writeFileSync(path.join(root, name), "committed\n");
    }
    plain(root, "add", "one.txt", "two.txt");
    plain(root, "commit", "-m", "More");
    for (const name of ["tracked.txt", "one.txt", "two.txt"]) fs.writeFileSync(path.join(root, name), "edited\n");
    fs.writeFileSync(path.join(root, "fresh.txt"), "new\n");
    fs.writeFileSync(path.join(root, "added.txt"), "new\n");
    plain(root, "add", "tracked.txt", "one.txt", "two.txt", "added.txt");

    const { calls, runGit: counted } = countingGit();
    const commandCount = verb => calls.filter(args => args.includes(verb)).length;
    let status = await changeGitFiles(root, ["tracked.txt", "one.txt", "two.txt", "added.txt"], "unstage", { runGit: counted });
    assert.equal(commandCount("restore"), 1, "one git restore --staged for the group");
    assert.deepEqual(stagedNames(root), []);
    assert.ok(status.entries.every(entry => !entry.staged));

    plain(root, "add", "added.txt");
    calls.length = 0;
    const trashed = [];
    status = await changeGitFiles(root, ["tracked.txt", "one.txt", "two.txt", "fresh.txt"], "revert", { runGit: counted, trashItem: async (target) => { trashed.push(target); fs.rmSync(target); } });
    assert.equal(commandCount("restore"), 1, "one git restore --worktree for the group");
    assert.deepEqual(status.entries.map(entry => entry.path), ["added.txt"]);
    for (const name of ["tracked.txt", "one.txt", "two.txt"]) assert.notEqual(fs.readFileSync(path.join(root, name), "utf8"), "edited\n");
    assert.deepEqual(trashed, [path.join(root, "fresh.txt")]);

    calls.length = 0;
    trashed.length = 0;
    fs.writeFileSync(path.join(root, "one.txt"), "edited again\n");
    plain(root, "add", "one.txt");
    status = await changeGitFiles(root, ["one.txt", "added.txt"], "revert-staged", { runGit: counted, trashItem: async (target) => { trashed.push(target); fs.rmSync(target); } });
    assert.equal(commandCount("restore"), 1);
    assert.equal(commandCount("rm"), 1, "staged new files leave the index in one git rm");
    assert.deepEqual(trashed, [path.join(root, "added.txt")]);
    assert.deepEqual(stagedNames(root), []);
    assert.deepEqual(status.entries, []);
  });
});

test("a group is refused whole when one file has unstaged edits or is outside the project, or it isn't a list of paths", async () => {
  await repository(async (root) => {
    fs.writeFileSync(path.join(root, "tracked.txt"), "staged\n");
    plain(root, "add", "tracked.txt");
    fs.writeFileSync(path.join(root, "tracked.txt"), "staged then edited\n");
    fs.writeFileSync(path.join(root, "fresh.txt"), "new\n");
    plain(root, "add", "fresh.txt");
    await assert.rejects(changeGitFiles(root, ["fresh.txt", "tracked.txt"], "revert-staged", { trashItem: async () => { throw new Error("trashed"); } }), /also has unstaged edits/);
    assert.deepEqual(stagedNames(root), ["fresh.txt", "tracked.txt"]);
    await assert.rejects(changeGitFiles(root, [], "stage"), /Choose the files/);
    await assert.rejects(changeGitFiles(root, ["fresh.txt", 3], "stage"), /Choose the files/);
    await assert.rejects(changeGitFiles(root, ["fresh.txt", "../outside"], "unstage"), /no longer present/);
    assert.deepEqual(stagedNames(root), ["fresh.txt", "tracked.txt"]);
  });
});
