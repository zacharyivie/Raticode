// Which Source control actions can run beside others, and what a commit shows before
// Git answers.

// Fetch, push and publish talk to a remote and leave the index and working tree alone,
// so staging and unstaging can go on while they wait on the network. Pull changes the
// working tree, so it still waits like every other action.
const REMOTE_ONLY_ACTIONS = new Set(["fetch", "push", "publish"]);

export function stagingAllowedDuring(action) {
  return REMOTE_ONLY_ACTIONS.has(action);
}

// What Changes shows the moment Commit is pressed: the staged files leave the list.
// A file with staged and unstaged edits stays, with only its unstaged edits.
// Conflicted files ("!") never commit, so they stay as they were.
export function entriesAfterCommit(entries = []) {
  return entries.flatMap((entry) => {
    if (!entry.staged || entry.status === "!") return [entry];
    return entry.unstaged ? [{ ...entry, staged: false }] : [];
  });
}

// After a failed commit the message comes back, unless something new was typed meanwhile.
export function messageAfterFailedCommit(current, original) {
  return current.trim() ? current : original;
}
