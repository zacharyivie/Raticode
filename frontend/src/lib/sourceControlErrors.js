// Turns Git's error text from a source control action into one plain headline. The
// full text stays under Technical details.

// "diverged" when a fast-forward-only Pull found commits on both sides, "rejected" when
// the remote refused a Push because it has commits this branch doesn't. Both are fixed
// by rebasing onto the upstream; anything else returns "".
export function sourceControlErrorKind(message) {
  const text = String(message || "");
  if (/not possible to fast-forward|diverg(?:ing|ent) branches/i.test(text)) return "diverged";
  if (/\[rejected\]/.test(text) && /fetch first|non-fast-forward/i.test(text)) return "rejected";
  return "";
}

// upstream is the branch's remote-tracking branch, such as origin/main, when it has one.
export function sourceControlErrorSummary(message, upstream = "") {
  const text = String(message || "");
  if (/^(Commit-message generation failed|Could not check commit-message generation):/i.test(text)) return text;
  const remoteBranch = upstream || "the remote branch";
  const kind = sourceControlErrorKind(text);
  if (kind === "diverged") return `Your branch and ${remoteBranch} have both moved. Rebase your commits onto ${remoteBranch}, or merge.`;
  if (kind === "rejected") return `${upstream || "The remote branch"} has commits you don't have. Fetch and rebase before pushing.`;
  if (/unsaved editor/i.test(text)) return "Save your editor changes and try again.";
  if (/conflict|unmerged/i.test(text)) return "Resolve the Git conflicts before continuing.";
  if (/authentication|permission denied|could not read Username/i.test(text)) return "Git authentication failed. Check your remote access and try again.";
  if (/restart the desktop/i.test(text)) return "Restart the desktop app to enable Git actions.";
  if (/network|could not resolve|unable to access/i.test(text)) return "Could not reach the remote. Check your connection and try again.";
  return "Git could not complete this action. Review the details and try again.";
}

// The upstream a Rebase onto button can target: a remote-tracking branch of one of the
// repository's remotes. A branch that tracks another local branch has none.
export function remoteUpstream(sourceControl) {
  const upstream = sourceControl?.upstream || "";
  return upstream && (sourceControl.remotes || []).some(name => upstream.startsWith(`${name}/`)) ? upstream : "";
}
