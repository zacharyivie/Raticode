require("./test-tmp.cjs");
const assert = require("node:assert/strict");
const { execFileSync } = require("node:child_process");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { test } = require("node:test");
const { gitRepositoryAction, invalidateGitReads, readGitStatus, runGit } = require("../git-status.cjs");

const plain = (cwd, ...args) => execFileSync("git", ["-C", cwd, "-c", "commit.gpgsign=false", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", ...args], { encoding: "utf8", stdio: "pipe" });

// A bare upstream, a clone Source Control looks at, and a second clone that pushes a
// commit the first one hasn't fetched yet.
async function upstreamWithNewCommit(callback) {
  const directory = fs.mkdtempSync(path.join(os.tmpdir(), "raticode-fetch-"));
  try {
    const seed = path.join(directory, "seed");
    const upstream = path.join(directory, "upstream.git");
    const root = path.join(directory, "repo");
    const other = path.join(directory, "other");
    fs.mkdirSync(seed);
    plain(seed, "init", "--quiet", "-b", "main");
    fs.writeFileSync(path.join(seed, "file.txt"), "one\n");
    plain(seed, "add", "file.txt");
    plain(seed, "commit", "--quiet", "-m", "One");
    plain(directory, "clone", "--quiet", "--bare", seed, upstream);
    plain(directory, "clone", "--quiet", upstream, root);
    plain(directory, "clone", "--quiet", upstream, other);
    fs.writeFileSync(path.join(other, "file.txt"), "two\n");
    plain(other, "commit", "--quiet", "-am", "Two");
    plain(other, "push", "--quiet", "origin", "main");
    plain(other, "push", "--quiet", "origin", "main:gone");
    invalidateGitReads();
    await callback({ directory, upstream, root, other });
  } finally {
    fs.rmSync(directory, { recursive: true, force: true });
  }
}

test("Fetch brings in the upstream's new commit, so status shows it behind and when it fetched", async () => {
  await upstreamWithNewCommit(async ({ root }) => {
    const before = await readGitStatus(root, { forceMetadata: true });
    assert.equal(before.behind, 0);
    assert.equal(before.fetchedAt, null, "a fresh clone has never fetched");
    const started = Date.now();
    const after = await gitRepositoryAction(root, "fetch");
    assert.equal(after.behind, 1);
    assert.equal(after.ahead, 0);
    assert.equal(typeof after.fetchedAt, "number");
    assert.ok(after.fetchedAt >= started - 2000 && after.fetchedAt <= Date.now() + 2000, `fetchedAt ${after.fetchedAt} isn't now`);
    // Fetch only moves remote-tracking refs: the branch and files stay as they were.
    assert.equal(fs.readFileSync(path.join(root, "file.txt"), "utf8"), "one\n");
  });
});

test("Fetch prunes deleted remote branches and fetches every remote when the branch has no upstream", async () => {
  await upstreamWithNewCommit(async ({ directory, root, other }) => {
    const mirror = path.join(directory, "mirror.git");
    plain(directory, "clone", "--quiet", "--bare", other, mirror);
    plain(root, "remote", "add", "mirror", mirror);
    plain(root, "fetch", "--quiet", "origin");
    assert.match(plain(root, "branch", "-r"), /origin\/gone/);
    plain(other, "push", "--quiet", "origin", "--delete", "gone");
    plain(root, "switch", "--quiet", "-c", "local-only");
    const calls = [];
    await gitRepositoryAction(root, "fetch", "", { runGit: (args, extra) => { calls.push(args); return runGit(args, extra); } });
    const fetch = calls.find(args => args.includes("fetch"));
    assert.ok(fetch.includes("--all") && fetch.includes("--prune") && fetch.includes("--no-recurse-submodules"), fetch.join(" "));
    const remoteBranches = plain(root, "branch", "-r");
    assert.match(remoteBranches, /mirror\/main/);
    assert.doesNotMatch(remoteBranches, /origin\/gone/);
  });
});

test("Fetch names only the upstream's remote when the branch has one", async () => {
  await upstreamWithNewCommit(async ({ directory, root }) => {
    const unreachable = path.join(directory, "missing.git");
    plain(root, "remote", "add", "missing", unreachable);
    const calls = [];
    const status = await gitRepositoryAction(root, "fetch", "", { runGit: (args, extra) => { calls.push(args); return runGit(args, extra); } });
    const fetch = calls.find(args => args.includes("fetch"));
    assert.deepEqual(fetch.slice(fetch.indexOf("fetch")), ["fetch", "--prune", "--no-recurse-submodules", "--", "origin"]);
    assert.equal(status.behind, 1);
  });
});

test("A linked worktree shows the main checkout's last fetch, and its own once it fetches", async () => {
  await upstreamWithNewCommit(async ({ directory, root }) => {
    const linked = path.join(directory, "linked");
    plain(root, "worktree", "add", "--quiet", "-b", "side", linked, "origin/main");
    plain(root, "fetch", "--quiet", "origin");
    const mainFetch = fs.statSync(path.join(root, ".git", "FETCH_HEAD")).mtimeMs;
    invalidateGitReads();
    const status = await readGitStatus(linked, { forceMetadata: true });
    assert.equal(status.fetchedAt, Math.round(mainFetch));
    const old = new Date(Date.now() - 3 * 3600_000);
    fs.utimesSync(path.join(root, ".git", "FETCH_HEAD"), old, old);
    const fetched = await gitRepositoryAction(linked, "fetch");
    assert.ok(fetched.fetchedAt > old.getTime() + 3600_000, "the linked worktree's own fetch isn't counted");
  });
});

test("A repository with no remote has no fetch time", async () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "raticode-fetch-none-"));
  try {
    plain(root, "init", "--quiet", "-b", "main");
    const status = await readGitStatus(root, { forceMetadata: true });
    assert.equal(status.active, true);
    assert.equal("fetchedAt" in status, false);
  } finally { fs.rmSync(root, { recursive: true, force: true }); }
});
