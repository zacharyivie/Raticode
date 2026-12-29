import { displayPath, joinWorkspacePath, pathKey } from "./workspacePaths.js";

const nameOrder = new Intl.Collator();
// Git writes a change's path with single forward slashes and no slash at either end,
// except after an untracked repository's folder. Anything else is normalized in full.
const UNUSUAL_PATH = /\\|\/\/|^\/|\/$/;
const NO_CHANGES = { statuses: new Map(), changedFolders: new Set(), children: new Map() };

// Git's changes looked up by path, built once per status. The file tree asks about every
// row each time it renders, and a project can have thousands of changes (a folder of
// exports nobody committed), so a row must not read the whole list.
//   statuses        a changed file's letter
//   changedFolders  every folder that holds a change other than a deletion
//   children        for each of those folders, the names Git says are in it
export function gitChangeIndex(rootPath, changes = []) {
  if (!changes.length) return NO_CHANGES;
  const index = { statuses: new Map(), changedFolders: new Set(), children: new Map() };
  const root = displayPath(rootPath);
  const prefix = root.endsWith("/") ? root : `${root}/`;
  // pathKey ignores case on Windows only.
  const keyOf = pathKey(`${prefix}A`).endsWith("a") ? path => path.toLowerCase() : path => path;
  for (const change of changes) {
    const target = UNUSUAL_PATH.test(change.path) ? displayPath(joinWorkspacePath(rootPath, change.path)) : prefix + change.path;
    const targetKey = keyOf(target);
    if (!index.statuses.has(targetKey)) index.statuses.set(targetKey, change.status);
    if (change.status === "D") continue;
    // A change can name a folder: an untracked repository inside this one.
    index.changedFolders.add(targetKey);
    let end = target.length;
    while (end > 0) {
      const slash = target.lastIndexOf("/", end - 1);
      if (slash < 0) break;
      // The folder that holds them all keeps its slash: "/", or "C:/" on Windows.
      const top = slash === 0 || (slash === 2 && target[1] === ":");
      const folderKey = keyOf(target.slice(0, top ? slash + 1 : slash));
      const childKey = keyOf(target.slice(0, end));
      let children = index.children.get(folderKey);
      if (!children) index.children.set(folderKey, children = new Map());
      // An earlier change under the same name already marked the folders above it.
      if (children.has(childKey)) break;
      children.set(childKey, { name: target.slice(slash + 1, end), isDirectory: end !== target.length });
      index.changedFolders.add(folderKey);
      if (top) break;
      end = slash;
    }
  }
  return index;
}

// The letter for a file, or "changed" for a folder with changes inside; "" for neither.
export function gitStatusForPath(index, path, directory = false) {
  const key = pathKey(path);
  return directory ? (index.changedFolders.has(key) ? "changed" : "") : index.statuses.get(key) ?? "";
}

// A folder's entries plus the changed files and folders its listing lacks, folders first.
export function directoryEntriesWithGitChanges(index, directory, entries = []) {
  const next = [...entries];
  const children = index.children.get(pathKey(directory));
  if (children) {
    const listed = new Set(entries.map(entry => pathKey(joinWorkspacePath(directory, entry.name))));
    for (const [key, { name, isDirectory }] of children) {
      if (!name || name === ".." || listed.has(key)) continue;
      next.push({ hidden: name.startsWith("."), isDirectory, isFile: !isDirectory, name, path: joinWorkspacePath(directory, name) });
    }
  }
  return next.sort((left, right) => left.isDirectory !== right.isDirectory
    ? (left.isDirectory ? -1 : 1) : nameOrder.compare(left.name, right.name));
}
