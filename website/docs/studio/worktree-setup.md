---
title: Project setup for new worktrees
description: New worktrees reuse a project's installed packages. An approved setup file can also install dependencies, link folders and copy files. Approve it in the app or in chat.
pageClass: docs-layout
---

# Project setup for new worktrees

Rem often gives an agent its own Git worktree, so several can work on one project at once, and a workflow with [**Run in a worktree**](../workflows/rattish.md#run-in-a-worktree) on gets one for each run (from 0.6.0). A fresh worktree only has the files Git tracks: no installed packages, no virtual environment, no local `.env`. Raticode links the packages the project folder already has into each new worktree on its own, so most projects need no setup. A project's setup file tells Raticode how to prepare each new worktree when that isn't enough.

Worktree setup is new in Raticode 0.5.5. It also runs in the [worktree Raticode makes for each Rem task](../rem/home.md#changes-land-on-the-project-s-branch) under a project's worktree skill (new in 0.7.0).

## Installed packages, with no setup

When a project has no setup file, or one you haven't approved yet, Raticode looks at the manifests and lockfiles the project commits and links the folders their tools installed in the project folder into the new worktree (new in 0.7.0):

| Next to | Raticode links | When the worktree's copy matches the project folder's |
| --- | --- | --- |
| `package.json` | `node_modules` | `package-lock.json`, `npm-shrinkwrap.json`, `yarn.lock`, `pnpm-lock.yaml`, `bun.lock` or `bun.lockb` |
| `pyproject.toml`, `requirements.txt`, `setup.py`, `setup.cfg` or `Pipfile` | `.venv` | `uv.lock`, `poetry.lock`, `pdm.lock`, `Pipfile.lock` or `pylock.toml` |
| `composer.json` | `vendor` | `composer.lock` |

- It checks manifests up to four folders deep, so `frontend/package.json` gets `frontend/node_modules`. A package without its own lockfile uses the nearest one above it, as in a workspace. With no lockfile at all, the manifest itself must match.
- A folder is linked only when it is installed in the project folder, Git ignores it, and the lockfile in the worktree is the same as the project folder's. A branch that changed its dependencies doesn't get packages that don't match them: the result says which lockfile differs, and the agent installs what it needs.
- Installed packages that don't match the lockfile aren't linked either, such as a project folder that hasn't installed since the lockfile last changed. Raticode compares what is installed (the `.dist-info` folder names in `.venv`, and the version in each top-level `node_modules/<name>/package.json`) with the exact versions in `uv.lock`, `poetry.lock`, `package-lock.json`, `npm-shrinkwrap.json` and the `name==version` lines of `requirements.txt`. When a pinned package is missing or at another version, the result names the first one, such as `Not linked: the project folder's .venv has Django 5.0.1, requirements.txt pins 5.2.19`. Any version the lockfile lists for a name counts, so a package `uv.lock` locks at two versions for different Python versions matches either. Packages `uv.lock` or `poetry.lock` list may be missing, since they also cover other systems and optional groups, and so may optional and peer packages in `package-lock.json` and `requirements.txt` lines with an environment marker. Lockfiles without exact versions to compare (`yarn.lock`, `pnpm-lock.yaml`, `pyproject.toml` ranges and the like) are only compared as files, as above. *New in Raticode 0.7.1.*
- A folder that loads the project folder's own code isn't linked, because the worktree would run the project folder's code instead of its own, and installing packages there would change the project folder's packages. That's a `.venv` with a package installed in editable mode from inside the project folder (`pip install -e .`, or `uv sync` of the project itself), a `node_modules` with a package that links back into the project folder, as npm, yarn and pnpm workspaces make, or a `vendor` whose Composer autoloader loads the project's own classes or files. The result names the first such package, and the agent installs what it needs. An editable install from outside the project folder, such as a library you're working on beside it, is still linked.
- Nothing is installed and no command runs, so this needs no approval, and it doesn't matter which package manager installed the folder.
- An approved setup file replaces this: Raticode then does only what the file says, and links each folder its `link` lists as it is. A linked `.venv` or `node_modules` whose packages don't match the lockfile is still linked, since you approved it, but its step and the setup's summary name the first package that doesn't match. The agent's instructions and the project check's receipt show that summary, so they say the checks ran on other packages than the lockfile pins. *New in Raticode 0.7.1.*

The result shows each folder Raticode linked or left out, with the reason.

## The setup file

Commit `.raticode/worktree-setup.json` at the root of the project folder:

```json
{
  "setup": ["npm ci --prefix frontend"],
  "link": [".venv", "frontend/node_modules"],
  "copy": [".env"],
  "timeoutSeconds": 900,
  "os": {
    "windows": { "setup": "npm.cmd ci --prefix frontend" }
  }
}
```

| Field | What it does |
| --- | --- |
| `setup` | A command, or a list of commands run in order. Each runs in the new worktree's project folder: with `sh` on macOS and Linux, and `cmd` on Windows. Setup stops at the first command that fails. See [what setup commands can change](#what-setup-commands-can-change). |
| `link` | Paths in the project folder to link into the worktree, such as installed packages. The worktree uses the same files, so nothing is installed twice. |
| `copy` | Paths in the project folder to copy into the worktree, such as a local settings file the worktree may change. |
| `timeoutSeconds` | The time limit for all the commands together, from 1 to 7200 seconds. The default is 900 (15 minutes). |
| `os` | Overrides for `linux`, `macos` or `windows`. A field set there replaces the same field above on that system; fields it leaves out keep their values. |

Links and copies are made first, then the commands run. Paths are relative to the project folder and can't leave it or point into `.git`. A path that is already in the worktree is left as it is.

Commands get these environment variables:

- `RATICODE_PROJECT_ROOT`: the project folder the worktree was made from.
- `RATICODE_WORKTREE_PATH`: the new worktree's project folder.
- `RATICODE_WORKTREE_SETUP`: set to `1`.

## What setup commands can change

On Linux with [bubblewrap](https://github.com/containers/bubblewrap) (`bwrap`) installed, setup commands run in a sandbox where the disk is read-only (new in 0.7.0):

| Setup commands can | Setup commands can't |
| --- | --- |
| Write anywhere in the new worktree, such as `node_modules` or `.venv` installed there | Change the project folder, including the files a `link` points to |
| Write their own temporary folder, removed when setup ends | Change the worktree's `.git` file, the repository's `.git` folder, or anything else in your home folder |
| Reach the network, so `npm ci`, `pip install` and `uv sync` can download packages | See Raticode's sign-in folders and paired-device keys |

- `TMPDIR` points at the temporary folder, and so do the npm, pip, uv and Yarn caches (`npm_config_cache`, `PIP_CACHE_DIR`, `UV_CACHE_DIR`, `YARN_CACHE_FOLDER`, `XDG_CACHE_HOME`). Each setup downloads what it installs, since your own caches are read-only to it. A tool that writes elsewhere in your home folder fails with a read-only error.
- A linked folder stays read-only through its link, so a command that installs into one, such as `npm ci` with `node_modules` in `link`, fails. The step names the link: copy that folder instead, or drop it from `link` and install it in the worktree.
- Your session's sockets are out of reach: your runtime folder (`/run/user/<uid>`), the system bus folder and X11's socket folder are empty for setup commands, an SSH agent's socket folder is hidden (or, for a socket directly in your home folder or `/tmp`, such as `~/.bitwarden-ssh-agent.sock` or a `dbus-launch` bus at `/tmp/dbus-XXXX`, the socket itself), and the variables naming them (`DBUS_SESSION_BUS_ADDRESS`, `SSH_AUTH_SOCK`, `DISPLAY` and others) are unset. A read-only folder would still let a command connect to the session bus and have systemd run a program outside the sandbox. Commands that fetch private packages over SSH need a key the command can read, since the SSH agent isn't reachable; credential files such as `~/.npmrc` stay readable.
- No other Unix socket on this computer is reachable either, such as Docker's (`/var/run/docker.sock`) or systemd's journal: setup commands start with Raticode's [socket filter](../advanced/security.md#unix-sockets-on-your-computer), so a command can't make a Unix socket: one that talks to a local service that way, such as `docker compose`, fails, and so does one that listens on a socket of its own. Pipes, connected socket pairs and the network work as before. *New in Raticode 0.7.1.*
- If bubblewrap is installed but can't start, for example where the system doesn't allow user namespaces, the command fails and the step says bubblewrap couldn't start. Setup doesn't fall back to running it with full access.

On macOS, on Windows, and on Linux without bubblewrap, setup commands run as you with full access on this computer, outside the agent's sandbox, as they did before. **Review setup** says which applies on this computer.

### When bubblewrap goes away after you approved

Your approval records what **Review setup** said the commands could change. A setup you approved to run write-limited never runs with full access without asking you again. If bubblewrap is later uninstalled or Raticode can't use it, new worktrees still get the setup's links and copies, but its commands don't run. The run says **Project setup is waiting for your approval** and gives the reason, such as `bubblewrap (bwrap) isn't installed`. *New in Raticode 0.7.1.*

- **Review setup** shows the same file again with that reason, and says its commands would now run with full access. Select **Approve this setup** to run them that way, or install bubblewrap and they run write-limited again under your existing approval.
- Rem's chat lists it again too, and you can approve it there as before.
- An approval made before Raticode recorded this counts as write-limited on Linux. On macOS and Windows, setup commands always ran with full access, so nothing changes there.
- A setup with only links and copies keeps its approval: they don't depend on bubblewrap.
- `Raticode projects setup PATH` shows the reason.

### Keep linked and copied files out of Git

Every link and copy must be ignored by Git, so it never gets committed with the agent's work. Raticode removes one that isn't and reports the step as failed. Anything your commands create, such as a build folder, should be ignored too, or it shows up as a change on the branch.

Git sees a linked folder as a file, so a `.gitignore` line with a trailing slash, such as `node_modules/`, matches the folder in the project folder but not its link (new in 0.7.0). When Git ignores a folder only that way, Raticode adds the exact path, such as `/node_modules`, to the repository's shared `.git/info/exclude` before it makes the link: once per path, under a comment line saying Raticode wrote it for worktree package links. It never edits `.gitignore`. The line only ignores a name Git already ignores as a folder, so `git status` doesn't change in the project folder or any worktree. A folder Git doesn't ignore at all still isn't linked. Copies don't need this: a copied folder is a real folder, so `node_modules/` matches it.

## Approve the setup

A repository you cloned could carry a harmful setup command, and setup runs as you, outside the agent's sandbox: with the network on, and with full access on this computer where Raticode can't [limit what it changes](#what-setup-commands-can-change). So setup only runs once you've approved it, for each project, and again whenever the file changes.

1. The first time a worktree of the project is made, its setup doesn't run. The run says **Project setup is waiting for your approval**, and the agent is told to prepare what it needs itself. The installed packages Raticode finds on its own are still linked.
2. Select **Review setup**. Raticode shows what runs, links and copies on this computer, what the commands can change here, and the whole file.
3. Select **Approve this setup**. Worktrees made from then on run it.

### Approve it in Rem's chat

You can also tell [Rem](../rem/home.md) to approve it, in your own words: "approve the worktree setup for this project", or "yes, go ahead" after Rem asked (new in 0.7.0). Rem sees each committed setup version waiting for you, with what it runs, links and copies and what its commands can change on this computer, and tells you that before asking. Its reply says what was approved.

- Only committed versions can be approved in chat: the setup file committed at the tip of the project's branch (its landing branch when the project has one, otherwise the branch the project folder has checked out), or the version a new worktree found in a commit on that branch. Raticode reads it from the repository with Git, not from the file on disk. An uncommitted setup file, or one only a worker's branch holds, waits for **Approve this setup** in the app, where its commands are shown in full, and Rem's reply says so (new in 0.7.0).
- The approval is bound to the exact text Rem listed, by its SHA-256. Raticode must have seen that version before you sent your message, by its own clock rather than the file's date. A version that changed since, or that Raticode first saw after your message, isn't approved and keeps waiting.
- Only a message you typed, on the computer or on your paired phone, approves. Text from a task, worker, ticket, file or workflow never does, however it is worded.
- The approval is recorded as made by Rem on your instruction, with your message.

Approval belongs to the project, not to one folder: approving from any worktree of a repository covers all of them. You approve the exact text you reviewed. If the file changed while you were reading it, Raticode asks you to review it again.

When the file changes later, worktrees keep running the version you approved, and the run says **Ran the earlier approved setup**. Rem works while you're away, so no setup file you haven't seen runs. Review and approve the new version to switch to it. **Stop running setup** removes the approval.

When a version you approved changed, **Review setup** shows the changes since the approved version first, as a diff headed **Changes since you approved it**: added lines in green, removed lines in red. The new version and the one you approved stay folded below it in full. A long diff is cut at 2,000 lines, and the review says so. A first setup has no diff, and neither does one waiting again only because [bubblewrap went away](#when-bubblewrap-goes-away-after-you-approved), since its text didn't change. *New in Raticode 0.8.0.*

::: warning Approval covers the setup file, not the files its commands run
A command such as `npm ci`, `uv sync`, `make` or `./scripts/setup.sh` runs whatever the worktree's own `package.json` scripts, `Makefile` or script say at that moment, and a change to those needs no new approval. Even in the sandbox they can read your files and reach the network. Approve only commands whose project files you'd trust to run as you.
:::

Approvals are kept in Raticode's data folder on this computer, readable only by your account. They aren't committed with the project.

## Where setup runs

| Created by | Which worktrees | Where the result shows |
| --- | --- | --- |
| [Rem](../rem/home.md) | The worktree Raticode makes for each develop or maintain task in a project with a worktree skill on (new in 0.7.0), and a task's temporary worktree when another task is already changing the project | The task's status in its sheet |
| [Raticode's project check](../rem/home.md#raticode-runs-the-project-s-check-itself) | The fresh worktree each run of the project's decided check and proving test gets (from 0.6.0). Only links and copies: the setup's commands would run files the worker committed outside the sandbox. When an approved setup fails, the check fails without running; when it has commands, the check runs in the task's folder instead. In both cases the proving test isn't run. A setup you haven't approved is skipped, and the check and proving test run without it, with the installed packages Raticode finds on its own (new in 0.7.0) | The check's receipt in the review, with the reason |

Setup runs only when a worktree is made. A worktree that already exists, such as one kept for a paused task, isn't set up again; the exception is a Rem task that goes on in the worktree an earlier attempt left, when setup didn't finish there (see below). Worktrees you or a worktree skill make yourself don't run it.

### A branch an agent already committed to

Sometimes the worktree's branch already holds an agent's commits: a Rem task that starts again after its worktree was removed, or a Rem task that goes on in the worktree an earlier attempt left. Nobody has reviewed those commits yet, and a command such as `./setup.sh` or `npm ci` would run the files they changed, as you, outside the sandbox. So setup there works as it does for Raticode's project check (new in 0.7.0):

- A setup with commands isn't applied at all. The result says **Project setup's commands didn't run**, and the agent is told to prepare what it needs itself.
- A setup with only links and copies still makes them.
- The branch's setup file is never offered for your approval, since an agent may have written it.

A worktree made fresh from the project's branch, or from a branch still at the commit it started from, runs the approved commands as before.

When setup fails, the run continues; a workflow run with **Run in a worktree** on fails instead, with `RATTISH_WORKTREE_SETUP_FAILED`, before any step starts. The result shows each step, with the end of each command's output, and the agent is told what failed.

## From the command line

`Raticode projects setup PATH` shows a project's setup file, whether you approved it, what it runs on this computer, and the same diff as **Review setup** when the file changed since you approved it. Without a path, it lists projects whose setup is waiting for your approval. To approve, use the app, where the commands are shown in full, or tell Rem in chat.
