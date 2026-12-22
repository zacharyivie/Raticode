---
title: Source control
description: Review diffs, stage changes, create commits, and work with branches and worktrees.
pageClass: docs-layout
---

# Source control

Review a change before you commit it. Staged and unstaged files are listed separately.

Source control has three tabs:

| Tab | What it's for |
| --- | --- |
| **History** (opens first) | The branch graph and past commits |
| **Changes** | Diffs, staging and the commit box |
| **Branches** | Branches, stashes, worktrees, merge and rebase |

## Inspect a change

Open Source control in a Git project and select a file to see its diff.

- **Staged** changes compare HEAD with the index.
- **Unstaged** changes compare the index with the working file.
- New and deleted text files show one empty side.
- Images and PDFs show both versions side by side, with their sizes. Other binary files say a text comparison isn't available.

Staged and deleted-file views are read-only. To correct something, edit the working file and review its new diff.

## Stage and commit

- **Stage** and **Unstage** act on one file. **Stage all**, **Unstage all** and **Discard all** act on a group.
- The commit box commits staged changes only.
- Ctrl+Enter (Cmd+Enter on macOS) in the message box commits.

To stage part of a file, open its **Unstaged** diff. Each changed block has a **+** button beside its first line in the margin of the changed side; click it, or right-click inside the block and choose **Stage this change**. The **Stage this change** button beside **Diff** stages the block your cursor is in. Only that block goes into the index, and the rest of the file stays unstaged. In a **Staged** diff the same places offer **Unstage this change**. Raticode takes the change from Git's own diff of the file, so Windows line endings and a missing newline at the end of the file are kept exactly. Save the file before you stage part of it. A file with a conflict, a binary file, and a new, deleted or renamed file are staged and unstaged whole; the button is greyed out and says why. A file in a Git repository inside the open project's repository, such as a folder an agent turned into its own repository, can't be staged one change at a time: writing that repository's index would run its own hooks as you, so stage it from a terminal in that repository. A linked worktree inside the project's folder, such as `.worktrees/<name>`, shares the project's Git folder and works as usual. A project that is itself a repository inside another one, such as a project in a home folder kept in Git, stages its own changes as usual. Raticode goes by the project open in the Studio, so opening a file inside a nested repository from that project doesn't make the nested repository the project. Staging or unstaging one change turns off Git hooks for that one command: the hooks folder (`core.hooksPath`) and every hook named in Git config (`hook.<name>.command`, whatever its name), set through Git's environment settings rather than the command line. A layout the refusal doesn't recognise can't run a planted hook that way; the whole-file **Stage** and the **Commit** button still run your repository's hooks. *New in Raticode 0.7.1. No hooks from Raticode 0.8.0.*

A letter before each file says what changed. Hover over it to see the word. A screen reader reads the word when the file has focus.

| Letter | Meaning |
| --- | --- |
| **M** | Modified: the file's content changed. |
| **A** | Added: a new file Git is tracking. A renamed or copied file also shows **A**, with the path it came from. |
| **D** | Deleted |
| **U** | Untracked: a new file Git isn't tracking yet. Stage it to add it. |
| **!** | Conflict: a merge or rebase left the file unresolved. Fix the file, then stage it. |

<AppScreenshot name="source-control" caption="Changes with one staged file. Its diff marks the added line, and the commit message is ready." />

The Rem button drafts a message from the change. It doesn't replace reading the diff.

Set up messages in **Settings > Rem > Commits and landing > Commit messages**: the template, the provider and model that write them, and **Auto commit changes**. The default template is a `fix`, `feat`, `test` or `chore` subject followed by one to eight short change bullets.

If Raticode can't load your commit settings, select **Retry**. The controls appear once your settings load. If a later refresh fails, Raticode shows a warning and keeps your last saved values on screen. *Changed in Raticode 0.8.0.*

### Remove Co-authored-by lines

**Settings > Rem > Commits and landing > Remove Co-authored-by lines** is off by default. Turn it on and Raticode deletes every line that starts with `Co-authored-by:` (any capitalization, any co-author) just before each commit is made. The rest of the message stays exactly as written, apart from blank lines the removal leaves at the end. A model never does this step. It's a small Python check that gives the same result every time.

It covers:

- commits from the Source Control commit box, and **Auto commit changes**
- `git commit` and `git merge` that Rem, its task workers and workflow steps run in their own shell
- commits Raticode makes itself when it lands a ticket or keeps a workflow run's or Rem task's worktree changes
- *New in Raticode 0.8.0:* every commit of a Rem task's worktree branch, just before Rem lands it on your landing branch, however the worker made it
- *New in Raticode 0.8.0:* pushes. A `git push` that Rem, a worker or a workflow step runs stops, naming the commits, when it would send a commit that still has a `Co-authored-by:` line and that no remote-tracking branch has yet. Reword those commits and push again.

*New in Raticode 0.8.0:* Claude Code turns also start with Claude Code's own attribution setting off (`attribution` with empty texts, and the older `includeCoAuthoredBy: false`). Without it, Claude Code tells its model to end every commit message with a `Co-Authored-By: Claude` line and every pull request description with a "Generated with Claude Code" line.

Agents' own commits and pushes need Git 2.54 or later, which can run hooks named in Git settings. With an older Git, Settings says so, and only the commits Raticode makes or lands itself are checked. Raticode passes the hooks to Claude Code in a second form that survives Claude Code's sandbox, and to Codex in the form its shell settings keep. Cursor, Copilot, OpenCode, Grok and Antigravity get the hooks too, but commits from their shells haven't been tested yet. Commits and pushes you make yourself in a terminal outside Raticode aren't checked. The setting reaches a thread or task when it starts, so one already running keeps the choice it started with. Git doesn't run the commit check for `git commit --no-verify`, `commit-tree`, `cherry-pick`, `rebase` or `revert`, so a commit made that way keeps the line until Rem lands it or a push stops on it. `git push --no-verify` skips the push check. A message made only of `Co-authored-by:` lines is left empty, and Git refuses to commit it.

The same switch is on the phone under **Desktop settings › Rem**.

## History

**History** draws the branch graph with branch and tag labels and their ahead and behind counts.

- Each commit shows its author, time, short ID (with a copy button), and lines added and removed, or how many binary files changed.
- A commit a Rem task made shows that Rem's name before the author, such as **Cody**, from Raticode's own record of [which Rem made it](../rem/rems.md#which-rem-made-a-commit). Nothing about the Rem is written into the commit. Other commits show no name. *New in Raticode 0.8.0.*
- Click a commit to expand its full message and files.
- Filter by branch, or by message, author, branch name or ID.
- **Load more history** loads older commits, up to 5,000.

### A worker's branch that isn't shown yet

A worker's turn keeps its new commits in [a folder of its own](../advanced/security.md#new-git-objects-go-to-a-per-turn-folder) until the turn ends. While it runs, its branch already points at a commit the repository doesn't have yet. History still shows every other branch and names the one it can't show in one line above the graph, for example *1 branch isn't shown yet: task-branch. Its newest commit is still with a worker.* The branch filter lists that branch greyed out with the same reason. When the turn ends and its commits join the repository, History shows the branch within 15 seconds, without a refresh. *New in Raticode 0.7.0.*

Right-click a commit for **Open commit diff**, **Soft reset**, **Hard reset**, **Checkout new branch here**, **Create worktree here** and **Detach at commit**.

::: warning
**Hard reset** discards uncommitted changes.
:::

## Branches and remote work

**Switching branches** uses Git's own checks. If changes would be overwritten, **Stash & switch** saves them, untracked files included.

**Stashes** are listed under **Stashes** in Branches:

- **Preview stash** shows its diff and any conflicts.
- **Apply stash** restores it and keeps the stash as a backup.
- **Discard** and **Discard stashes** delete them.

Resolve conflicts before you continue.

**Remotes:**

- **Fetch** downloads new commits from the branch's upstream remote, or from every remote when the branch has no upstream, and drops remote branches that were deleted there. It doesn't change your branch or your files, and it never fetches inside nested repositories. *New in Raticode 0.7.1.*
- **Pull** is fast-forward only. If your branch and its upstream have both moved, the error says so and offers **Rebase onto origin/main** (named for your upstream). It opens the rebase in Branches with that upstream as the target and checks for conflicts first. Nothing changes until you click **Rebase** there. *New in Raticode 0.7.1; before, the error only said to merge or rebase in the terminal.*
- **Push** uses the branch's upstream. **Publish** picks an existing remote for a branch that has none. If the remote has commits you don't have, the push is refused and the error offers the same **Rebase onto** button, which fetches first. Raticode never force-pushes. Push again after the rebase.
- Git's credential helper handles remote sign-in.
- Ahead and behind counts come from local tracking refs, so they are as of your last fetch. The line under the branch says when that was, such as `1 ahead · 2 behind · fetched 3 h ago`, or `never fetched`. *New in Raticode 0.7.1.*
- Raticode only fetches when you click **Fetch** or **Pull**. It never fetches in the background, which would keep asking remotes that need a password to sign in.

## Revert deliberately

- Reverting unstaged changes restores the index version.
- Reverting staged changes refuses a file that also has unstaged edits.
- New files go to the operating system's trash.

A revert changes files on disk, not unsaved editor drafts. Save any draft you want to keep first.

## Worktrees

A worktree gives another branch its own working folder, for isolated review or implementation.

- Create one from the worktree controls, or from a commit with **Create worktree here**.
- Click a worktree to switch the project to it.
- Removing a worktree with uncommitted changes asks you to confirm **Discard changes and remove**. That permanently deletes those changes and untracked files, but keeps the branch. Save what you need first.

## Merge and rebase a branch

Right-click a branch or worktree, or use its merge icon, then choose **Merge**, **Squash merge**, **Fast-forward only**, **Merge with a merge commit** or **Rebase**.

**Target branch** is a list you can type in:

- Typing filters it. Enter, a click or an exact name picks a branch.
- Escape, or leaving the field with a partial name, keeps the branch you had.
- With nothing typed, the order is:
  1. **Recommended**: the checked-out branch, the branch's upstream, protected branches (see below) and each remote's default branch, such as `origin/main`.
  2. Local branches, alphabetical.
  3. Remote branches, alphabetical.

Rebase and merge targets differ:

- **Rebase** can target a remote branch, so you can rebase onto `origin/main` without updating local `main`. The remote branch is as of your last fetch, so click **Fetch** first to rebase onto its newest commits.
- **Merges** change their target, so they only go into local branches. Remote branches show as **Rebase only**.

Every operation first checks for conflicts in a separate copy. It refuses to run over uncommitted changes and stops if either branch moved since that check.

If a merge or rebase stops on conflicts, a conflict panel lists the files with **Continue**, **Abort** and **Resolve conflicts with Rem**. The last one hands the conflicts to Rem in a thread.

## Clean up branches

**Clean up branches** (the eraser in Branches) lists local branches with no commits of their own, together with their worktrees. A branch qualifies when a newer branch contains it, or when a protected branch is on the same commit.

**Protected branches are never deleted:** `main`, `master`, the remote's default branch, and anything under **Always keep**. **Always keep** takes names and patterns such as `release/*`, for this project or all projects.

Cleanup also keeps:

- the current worktree and the main folder
- worktrees with uncommitted or untracked files
- a merge or rebase in progress
- locked worktrees
- worktrees a program is working in (Linux only)
- worktrees whose branch has no commits yet
- worktrees Raticode's own tasks are using

Ignored files such as builds and a linked `node_modules` go with the worktree folder; a link's target is left alone. Each branch is checked again just before deletion. One that moved, gained files or is no longer contained is kept and reported.

## Live updates

The Worktrees list, branches, Changes and an open History view update on their own when:

- worktrees are added, removed or pruned, including by agents and `git worktree` in a terminal
- commits or staged changes land

Raticode watches only the repository's Git metadata, not your files. Edits to working files show up within a few seconds. **Refresh source control** reads everything again.

A worktree is still part of the same repository and shares its Git metadata.
