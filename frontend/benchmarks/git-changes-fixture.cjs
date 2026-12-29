// A notes project whose changes sit mostly in one untracked folder, like a folder of
// exported conversations nobody committed. The folders on screen don't depend on the count.
const ROOT = "/workspace/notes";
const TOP_FOLDERS = 18;
const TOP_FILES = 12;
const OPEN_FOLDER_FILES = 300;

function project(changes) {
  const entries = Array.from({ length: changes }, (_, index) => {
    const path = index % 50 === 0 && index / 50 < OPEN_FOLDER_FILES ? `folder-00/note-${String(index / 50).padStart(4, "0")}.md`
      : index % 10 === 1 ? `folder-${String(index % TOP_FOLDERS).padStart(2, "0")}/reports/report-${index}.html`
        : `folder-17/archive/threads/thread-${String(index).padStart(6, "0")}.md`;
    return { path, status: index % 50 ? "U" : "M", staged: false, unstaged: true, indexStatus: index % 50 ? "?" : ".", worktreeStatus: index % 50 ? "?" : "M" };
  });
  let status = { active: true, root: ROOT, branch: "main", branches: ["main"], remotes: [], stashCount: 0, entries };
  const item = (directory, name, isDirectory) => ({ name, path: `${directory}/${name}`, isDirectory, isFile: !isDirectory, hidden: false });
  return {
    root: ROOT,
    status: () => status,
    list(directory) {
      if (directory === ROOT) return [
        ...Array.from({ length: TOP_FOLDERS }, (_, index) => item(ROOT, `folder-${String(index).padStart(2, "0")}`, true)),
        ...Array.from({ length: TOP_FILES }, (_, index) => item(ROOT, `file-${index}.md`, false)),
      ];
      if (directory === `${ROOT}/folder-00`) return Array.from({ length: OPEN_FOLDER_FILES }, (_, index) => item(directory, `note-${String(index).padStart(4, "0")}.md`, false));
      return [];
    },
    stage(paths, staged) {
      const chosen = new Set([paths].flat());
      status = { ...status, entries: status.entries.map((entry) => chosen.has(entry.path) ? { ...entry, staged, unstaged: !staged } : entry) };
      return structuredClone(status);
    },
  };
}

module.exports = { project };
