import { test } from "node:test";
import assert from "node:assert/strict";
import { directoryEntriesWithGitChanges, gitChangeIndex, gitStatusForPath } from "./gitChangeIndex.js";
import { displayPath, joinWorkspacePath, pathKey, pathWithin, samePath } from "./workspacePaths.js";

// The file tree used to answer each question by reading every change. These are those
// answers, kept here so the lookup is held to them.
function scannedStatus(root, target, changes, directory) {
  if (directory) return changes.some(change => change.status !== "D" && pathWithin(joinWorkspacePath(root, change.path), target)) ? "changed" : "";
  return changes.find(change => samePath(joinWorkspacePath(root, change.path), target))?.status ?? "";
}

function scannedEntries(root, directory, entries, changes) {
  const next = [...entries];
  const nameKey = name => pathKey(joinWorkspacePath(directory, name));
  const names = new Set(next.map(entry => nameKey(entry.name)));
  for (const change of changes) {
    if (change.status === "D") continue;
    const changed = displayPath(joinWorkspacePath(root, change.path));
    const folder = displayPath(directory);
    if (samePath(changed, folder) || !pathWithin(changed, folder)) continue;
    const [name, ...rest] = changed.slice(folder.endsWith("/") ? folder.length : folder.length + 1).split("/");
    if (!name || name === ".." || names.has(nameKey(name))) continue;
    next.push({ hidden: name.startsWith("."), isDirectory: rest.length > 0, isFile: !rest.length, name, path: joinWorkspacePath(directory, name) });
    names.add(nameKey(name));
  }
  return next.sort((left, right) => left.isDirectory !== right.isDirectory ? (left.isDirectory ? -1 : 1) : left.name.localeCompare(right.name));
}

// The same made-up paths on every run.
function random(seed) {
  let state = seed;
  return limit => { state = (state * 1103515245 + 12345) % 2147483648; return state % limit; };
}

const NAMES = ["src", "Src", "docs", "a", "b.md", "B.md", "é.txt", ".env", "with space", "odd:", "back\\slash", "deep"];

for (const root of ["/repo", "/repo/", "/", "C:\\Repo", "c:/repo", "C:/", "\\\\server\\share\\repo"]) {
  test(`the lookup answers as reading every change did, for a project at ${root}`, () => {
    const pick = random(root.length * 7919 + 1);
    const windows = !root.startsWith("/");
    const names = windows ? NAMES.filter(name => !/[:\\]/.test(name)) : NAMES;
    for (let round = 0; round < 40; round += 1) {
      const changes = Array.from({ length: pick(25) }, () => ({
        path: Array.from({ length: 1 + pick(4) }, () => names[pick(names.length)]).join("/") + (pick(12) ? "" : "/"),
        status: ["M", "A", "D", "U", "!"][pick(5)],
      }));
      const index = gitChangeIndex(root, changes);
      const targets = new Set([root]);
      for (const { path } of changes) {
        const parts = path.split("/").filter(Boolean);
        for (let depth = 1; depth <= parts.length; depth += 1) targets.add(joinWorkspacePath(root, parts.slice(0, depth).join("/")));
        targets.add(joinWorkspacePath(root, `${parts.join("/")}-other`));
        targets.add(joinWorkspacePath(root, parts.join("/").toUpperCase()));
      }
      for (const target of targets) {
        assert.equal(gitStatusForPath(index, target), scannedStatus(root, target, changes, false), `file ${target}`);
        assert.equal(gitStatusForPath(index, target, true), scannedStatus(root, target, changes, true), `folder ${target}`);
        const listed = [names[pick(names.length)]].map(name => ({ name, path: joinWorkspacePath(target, name), isDirectory: false, isFile: true, hidden: false }));
        assert.deepEqual(directoryEntriesWithGitChanges(index, target, listed), scannedEntries(root, target, listed, changes), `entries of ${target}`);
      }
    }
  });
}

test("Git changes do not hide distinct POSIX filenames with different case", () => {
  const entries = [{ name: "File.py", path: "/repo/File.py", isFile: true }];
  const changes = [{ path: "file.py", status: "?" }];
  assert.equal(directoryEntriesWithGitChanges(gitChangeIndex("/repo", changes), "/repo", entries).length, 2);
  assert.equal(directoryEntriesWithGitChanges(gitChangeIndex("C:/repo", changes), "C:/repo", entries).length, 1);
});

test("Git status decoration follows Windows identity and POSIX case", () => {
  const changes = [{ path: "Src/File.py", status: "M" }];
  const windows = gitChangeIndex("C:/Repo", changes);
  assert.equal(gitStatusForPath(windows, "c:\\repo\\src\\file.py"), "M");
  assert.equal(gitStatusForPath(gitChangeIndex("/Repo", changes), "/Repo/src/file.py"), "");
  assert.equal(gitStatusForPath(windows, "c:/repo/src", true), "changed");
  assert.equal(directoryEntriesWithGitChanges(windows, "c:\\repo\\src")[0].name, "File.py");
});
