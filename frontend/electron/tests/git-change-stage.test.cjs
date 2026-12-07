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
