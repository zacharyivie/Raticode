---
title: Permissions and local data
description: Understand project scope, provider permissions, secret references, and data stored on your machine.
pageClass: docs-layout
---

# Permissions and local data

Raticode keeps its working state on your machine and shows which tools each turn can use. The provider you choose still decides where its requests go and how its own permissions work.

## Permission layers

Each layer is separate. Turning one off doesn't turn off the others.

| Layer | What it controls |
| --- | --- |
| Project selection | The folder the studio and project tools work in |
| Rem resources | Shell, web, skills, MCP servers and app tools offered to a turn |
| Provider permissions | The provider's own approval mode and execution policy |
| Workflow preflight | Whether declared executables, paths, credentials and contracts are ready |
| Agent step sandbox | Where a workflow agent step's shell can write, what it can read and which hosts it can reach (from 0.6.0) |
| Device grants | What one paired device may do |

- Turning off Rem's shell doesn't limit an MCP server you added separately. Provider-native tools can have their own policy.
- Choosing a project isn't an operating-system sandbox. Rem's unattended work and workflow agent steps add one; see below.
- A read-only session can look at supported state but can't change it through Raticode's management tools.
- Selecting a tool isn't an instruction. Rem still needs you to ask before it runs a workflow.

## Credential folders no agent can reach

*New in Raticode 0.6.0.*

Raticode keeps credentials in a few folders of its own: each Claude Code, Codex and Grok [account's folder](../rem/providers.md#several-accounts) (`<data>/claude-accounts`, `<data>/codex-accounts`, `<data>/grok-accounts`), paired-device keys (`<data>/devices`), the sites you shared with Rem's browser tabs (`<data>/browser-grants`) and a headless backend's [secrets folder](../reference/headless.md#secrets-without-a-keychain). A Claude Code account's `settings.json` is that account's own settings, so a hook written there would run outside every sandbox, and a Codex or Grok account's `config.toml` can name programs the provider starts. On Linux with bubblewrap, no agent run can read or change these folders, apart from the limits listed below:

| Run | How |
| --- | --- |
| Codex: threads, Rem tasks, self-work, reviews, workflow steps, commit messages | Raticode runs Codex with a permission profile that gives it the same reach as before (read the disk, write the project, temp and the folders it adds) and denies each folder for reading and writing, even inside Raticode's data folder. Every Codex turn, watched or not, writes the data folder only where its run needs to; see [What Codex turns can write in the data folder](#what-codex-turns-can-write-in-the-data-folder). The steerable app-server turns get the same profile. |
| Claude Code, any turn | Read, Edit and Write tool deny rules for each folder. Unattended turns and workflow steps also hide them, and the rest of the data folder, from the shell through Claude Code's sandbox. Turns you watch, which have no Claude Code sandbox, and steps with `sandbox: off` start inside bubblewrap like the providers below, so their shell can't reach the folders either. |
| Cursor, GitHub Copilot, OpenCode, Antigravity, Grok, and Codex with full access or its older settings | On Linux, Raticode starts the CLI with bubblewrap, where each folder is empty and read-only and `/proc` shows only the CLI's own processes. The CLI's own sign-in, the project and the network are unchanged. |
| Workflow agent steps, any provider | An `extra-paths` entry that is, holds or sits in one of these folders, or in a home credential folder such as `~/.ssh`, `~/.aws` or `~` itself, stops the run at preflight (`RATTISH_PREFLIGHT_CREDENTIAL_PATH`) and again when the step starts. |

Rem's turns and sandboxed Codex workflow agent steps hide every private Second Brain, one with **Allow cloud processing** off, the same way: Codex's profile denies its folder, and inside bubblewrap it is empty and read-only. See [Work with Rem](../knowledge/second-brain.md#work-with-rem). *New in 0.7.0.*

Account folders that don't exist yet are created empty and owner-only before a Codex or bubblewrap run starts, so a run can't create one first and leave a settings file in it. A turn that runs as one of your accounts keeps that one account's folder, because the provider's app keeps its sign-in and sessions there. Inside bubblewrap, the files in it that name programs the provider's app starts are read-only: Claude Code's `settings.json` (created empty if it's missing), `settings.local.json` and `plugins`, Codex's `config.toml`, `hooks.json` and `rules` folder (rules can let later runs skip asking), and Grok's `config.toml` (created empty if it's missing), hooks, policy and sandbox files, `trusted_folders.toml` (folder trust turns on a project's hooks), plugin folders, `workflows`, `lsp.json`, `pager.toml`, `statusline.sh` and `bin`. A program folder that's missing is created empty and read-only, and a missing program file is covered for the run by a read-only placeholder that reads as empty (`{}` for JSON), so the run can't create one that the account's next run would load. Bubblewrap leaves an empty file at each placeholder while the run lasts, and Raticode removes it when the run ends. *New in 0.7.0. In 0.6.2 only the program files already in the account's folder were read-only, so a run could create a missing one, such as Grok's `hooks` or `trusted_folders.toml`.* See [What Grok's shell can reach](../rem/providers.md#what-grok-s-shell-can-reach). Claude Code's `.claude.json` can't be read-only, because Claude Code rewrites it on every run, and `claude mcp add` from a turn's shell writes an MCP server there. So every Claude Code run on one of your accounts starts only the MCP servers Raticode passes (`--strict-mcp-config`), never servers from the account's `.claude.json` or settings, or a project's `.mcp.json`. Checked with Claude Code 2.1.319: a server written into an account's `.claude.json` started without the flag and didn't with it. A workflow step's Codex profile can't pass `-c sandbox_mode`, `default_permissions` or `permissions.*` to replace the profile; preflight refuses it unless the step sets `sandbox: off`.

Limits:

- macOS and Windows have no bubblewrap. There, and on Linux without it, Claude Code turns you watch, Claude Code steps with `sandbox: off`, Codex with full access or its older settings, and Cursor, Copilot, OpenCode, Antigravity and Grok turns you watch and workflow steps still run with your full access. Unattended turns on those five providers don't run there at all; see [What unattended turns on Cursor, Copilot, OpenCode, Antigravity and Grok can write](#what-unattended-turns-on-cursor-copilot-opencode-antigravity-and-grok-can-write). Claude Code's file tools keep their deny rules everywhere.
- Codex uses its older settings when your Codex `config.toml` (or a trusted project's `.codex/config.toml`) sets `sandbox_mode`, or on native Windows, whose Codex sandbox can't keep a folder out of a writable one. Raticode logs which; on Linux the run then starts inside bubblewrap instead.
- A turn's own account folder stays readable and writable to it, apart from the files above, as `~/.claude`, `~/.codex` and `~/.grok` are to a turn on the default sign-in. A turn can still change that account's instructions, such as `CLAUDE.md`, `AGENTS.md`, skills, commands and agents, which later turns of the account read, and its `.claude.json`. These can change what a later turn is told, not start a program by themselves.
- MCP servers you add to a Claude Code account with `claude mcp add` aren't started in Raticode's runs of that account, including workflow agent steps. Rem's threads and tasks already used only Rem's MCP server list, so add servers for them there. Runs on the default sign-in (`~/.claude`) still start yours.
- Codex skills kept in a Codex account's own `skills` folder can't run their scripts from a Codex shell command under Raticode's profile, because the account's folder is denied. Skills in `~/.codex` are unaffected.
- Workflow `bash` and `python` steps run your own commands and aren't covered.

### What Codex turns can write in the data folder

*New in Raticode 0.6.0 for self-work and reviews. New in 0.7.0 for Codex threads and tasks you watch. Before, their commands could write the whole data folder.*

On Codex, the shell commands of every Rem turn, whether you watch it or not, can write only these parts of Raticode's data folder, the same parts a [sandboxed Claude Code turn](../rem/board.md#claude-code-s-sandbox) can write:

- The turn's own scratch folder, such as a review's `<data>/rem-work/review-scratch/<turn>`.
- `<data>/command-slots/activity` and `<data>/command-slots/queue`, where queued tests and builds report progress and wait for a slot.
- The task's own folder when it has no project (`<data>/rem-work/<task>`).
- The turn's own folder for [new git objects](#new-git-objects-go-to-a-per-turn-folder), when it works in a git worktree.
- Only in a turn you watch: Raticode's skills folder (`<data>/skills`), where [`Raticode rem skill new`](../rem/resources.md) makes a skill.

The rest of the data folder is read-only to them, so a prompt-injected turn can't approve a [worktree setup](../studio/worktree-setup.md) or reset the time Raticode first saw it (`<data>/worktree-setup-approvals.json`), plant a record that tells Raticode where to copy git objects from (`<data>/git-quarantines`), or change the usage ledger (`<data>/usage.sqlite3`), Rem's database (`<data>/rem-home.sqlite3`), settings, Rem's skill and MCP server list (`<data>/rem-resources.json`), the command-slot programs, other turns' scratch folders or any folder a task's tools add inside it. The credential folders above stay denied. Unlike Claude Code's sandbox, which hides the data folder, Codex's commands can still read it. The project, temp and folders outside the data folder keep their usual access.

A Codex thread with no project works in the data folder itself. Its commands can write temp but not that folder, so pick a project for a thread that should make files. `Raticode rem skill add` and `Raticode rem mcp add` change `<data>/rem-resources.json`, so they don't work from a Codex turn's shell; add those in **Thread tools** or from your own terminal. Claude Code threads you watch have no sandbox of their own; on Linux their shell starts inside bubblewrap, which keeps out the credential folders but not the rest of the data folder.

Unattended Codex turns can't read the home credential stores or a headless backend's owner token either: self-work, reviews, a task a [paired desktop handed over](../rem/home.md#where-work-runs) on Codex get the same list as [sandboxed Claude Code turns](../rem/board.md#claude-code-s-sandbox), such as `~/.ssh`, `~/.gnupg`, `~/.aws`, `~/.config/gh`, `~/.netrc`, `~/.git-credentials`, `~/.npmrc` and `~/.docker/config.json`. Codex's profile denies each folder and Codex's own `auth.json`; on Linux the other files are covered for the whole Codex process with bubblewrap, as for [Codex workflow steps](#sandbox-for-workflow-agent-steps), and without bubblewrap those files stay readable. Codex threads you watch and the worker of a task you ask Rem for keep them, so you can ask such a turn to push with your SSH key. *New in 0.7.0.*

These unattended Codex turns also lose your session's sockets, the same list [unattended turns on the other providers](#what-unattended-turns-on-cursor-copilot-opencode-antigravity-and-grok-can-write) and MCP servers lose. Codex's profile denies your runtime folder (`/run/user/<uid>` and `$XDG_RUNTIME_DIR`), which holds the session message bus (and through it the keyring and systemd), the GnuPG and SSH agents and the Wayland display; the system message bus (`/run/dbus`); the X display's sockets (`/tmp/.X11-unix`); the folder of an SSH agent socket kept elsewhere, such as `/tmp/ssh-XXXX`; and the folder of Raticode's own single-instance socket (see below). On Linux Codex's sandbox puts an empty folder over each one, so a command can't connect to a socket that was in it. An SSH agent or message bus socket that sits directly in your home folder or in `/tmp`, such as `~/.bitwarden-ssh-agent.sock`, `/tmp/agent.sock` (`ssh-agent -a`) or a `dbus-launch` bus at `/tmp/dbus-XXXX`, is denied path by path instead, since its folder can't be emptied. Codex 0.156's profile holds only one denied file, so any others are covered by an empty file for the whole Codex process; when Codex keeps its sign-in in the keyring, the bus socket is the one the profile holds, so Codex itself can still reach it. *New in 0.7.0.* The X display's cookie file (`XAUTHORITY`, or `~/.Xauthority`) is denied like the credential files above, and `DBUS_SESSION_BUS_ADDRESS`, `DBUS_SYSTEM_BUS_ADDRESS`, `SSH_AUTH_SOCK`, `SSH_AGENT_PID`, `GPG_AGENT_INFO`, `DISPLAY`, `WAYLAND_DISPLAY` and `XAUTHORITY` are left out of the turn's environment. If your Codex `config.toml` keeps Codex's own sign-in in the keyring (`cli_auth_credentials_store = "keyring"` or `"auto"`), Codex itself keeps `DBUS_SESSION_BUS_ADDRESS` so it can sign in; its commands still can't reach the bus. [Codex workflow steps](#sandbox-for-workflow-agent-steps) get the same. Codex threads you watch, the worker of a task you ask Rem for, and Codex with full access or its older settings keep your session's sockets. *New in 0.7.0.*

### What unattended turns on Cursor, Copilot, OpenCode, Antigravity and Grok can write

*New in 0.7.0. Before, these turns could write anywhere you can.*

Cursor, GitHub Copilot, OpenCode, Antigravity and Grok have no sandbox Raticode can turn on, so the whole CLI starts inside bubblewrap, as above. When nobody is watching, in self-work, [reviews](../rem/home.md#how-work-is-checked), a task a [paired desktop handed over](../rem/home.md#where-work-runs), that bubblewrap also makes the whole disk read-only, as Claude Code's sandbox does for its shell. The CLI, its shell and everything they start can write only:

- the folder the run works in, such as the task's worktree or its own folder, unless the turn is read-only, as a review is,
- the turn's scratch folder (`<data>/rem-work/turn-scratch/<run>` for self-work), where test and tool caches go, and the turn's own temp folder in `raticode-turns-<uid>`, both removed when the turn ends,
- `<data>/command-slots/activity` and `<data>/command-slots/queue`, where queued tests and builds wait for a slot,
- in a linked worktree, the parts of the repository's shared `.git` folder that commits on the task's own branch need (see [What a worktree turn may write in git](#what-a-worktree-turn-may-write-in-git)), with new objects going to the turn's [own objects folder](#new-git-objects-go-to-a-per-turn-folder). The shared `objects` folder, the git wrapper and the worktree's own `.git` file stay read-only,
- in a plain checkout, whose `.git` is a folder inside the project (a project without worktrees), that `.git` folder's refs, objects and index, so commits still work. Its `hooks`, `config`, `config.worktree` and `info` stay read-only, since git you run later outside the turn runs the programs they name (a hook, `core.fsmonitor`, `core.hooksPath`), and so do its `commondir` and `gitdir`, since a `commondir` naming a folder the turn wrote would make git read config and hooks from there. A missing `commondir` is written before the turn as `.`, which git reads the same as no file (an empty one would stop git); the other missing ones are covered by an empty read-only file for the turn, removed after the run or, after a crash, when Raticode next starts. The project's own linked worktrees keep their admin folder's `commondir`, `gitdir` and `config.worktree`, and a worktree checked out inside the project, such as `.worktrees/<name>`, keeps its `.git` file, so the turn can't send git run there to a folder it wrote. None of these folders, `.git` included, can be renamed away and replaced by a copy. So a turn there can add a linked worktree but can't remove an existing one. *New in 0.7.0. Before, a write-limited turn in a plain checkout could change all of `.git`.*
- the provider's own folders, where it keeps its sign-in, sessions, logs and caches: `~/.cursor`, `~/.config/cursor` and `~/.local/share/cursor-agent` for Cursor, `~/.copilot` for Copilot, `~/.config/opencode`, `~/.local/share/opencode`, `~/.cache/opencode` and `~/.local/state/opencode` for OpenCode, `~/.gemini` for Antigravity, and `~/.grok` (or the folder `GROK_HOME` names) for Grok. A Grok turn on one of your Raticode accounts keeps that account's folder instead, as above.

The files in those folders that name programs the CLI starts, or loosen what it asks before running one, stay read-only: settings and permission files (Cursor's `cli-config.json`, `permissions.json` and `mcp.json`, Copilot's `settings.json` and `mcp-config.json`, OpenCode's `opencode.json`, Antigravity's `settings.json` and `trustedFolders.json`, and Grok's files listed above), hooks, plugins, extensions, skills, OpenCode's `plugin`, `tool`, `agent` and `command` folders and installed packages, and the CLIs' own binaries, such as `~/.local/share/cursor-agent/versions`. A missing program folder is created empty first. A missing program file reads as empty (`{}` for JSON) during the turn, through an empty read-only placeholder bubblewrap leaves in the folder while the CLI runs; Raticode removes it when the turn ends, and removes one older than an hour that a stopped Raticode left behind when the provider's next unattended turn starts. A program file in a folder of its own, such as Antigravity's `config/mcp_config.json` or `antigravity-cli/settings.json`, can't be moved away with its folder either: each folder between the provider's folder and the program file is mounted onto itself, and the system refuses to rename a mount point, so the turn can't rename `config` and write its own `mcp_config.json` in its place. *New in 0.7.0.* Raticode's data folder stays as limited as it is for [Codex](#what-codex-turns-can-write-in-the-data-folder): readable apart from the credential folders, with only the folders above writable.

A program file, or a folder between the provider's folder and one, that is a symbolic link stops the turn before it starts, such as `~/.cursor/mcp.json` linked into a dotfiles checkout by GNU Stow or home-manager. bubblewrap would make the file the link points to read-only, but the link itself sits in the provider's writable folder, so the turn could delete it and write its own file there, and your next Cursor run would load the MCP server it names. A link can't be mounted onto itself, and making the whole provider folder read-only would break providers that create files in it. So the ticket shows Blocked with a reason that names each link: replace the link with a copy of the file or folder it points to, or do the work in a thread you watch, then unblock the ticket. The provider's folder itself may be a link, such as `~/.cursor` linked into dotfiles, because it sits in your read-only home folder. *New in 0.7.0.*

Everything else, including your home folder, other projects, the project folder outside a task's worktree, `/tmp` and the CLI's own install folder, is read-only. A CLI that updates itself in place, such as Antigravity's `agy`, waits for a turn you watch. The network is unchanged.

These unattended turns can't read the home credential stores either, the same list [sandboxed Claude Code turns](../rem/board.md#claude-code-s-sandbox) can't: each existing folder, such as `~/.ssh`, `~/.gnupg`, `~/.aws` or `~/.config/gh`, is empty and read-only to the CLI and everything it starts, and each existing file, such as `~/.netrc`, `~/.git-credentials`, `~/.npmrc`, `~/.docker/config.json` or `~/.claude.json`, reads as empty. The list also holds the other coding agents' sign-ins (`~/.config/cursor/auth.json`, `~/.gemini/oauth_creds.json`, `~/.copilot/config.json`, `~/.config/github-copilot` and `~/.local/share/opencode/auth.json`) and adb's key to your Android devices (`~/.android/adbkey`), and, on a [headless backend](../reference/headless.md), its owner token, while the `endpoint.json` beside it stays readable so the CLI in a turn still finds the backend. Paths inside the provider's own folders stay, so a Cursor turn keeps its own sign-in and a Grok turn on its default sign-in keeps `~/.grok/auth.json` and `~/.grok/mcp_credentials.json`; a Grok turn on one of your Raticode accounts or another `GROK_HOME` can't read them. Turns you watch keep these stores, so you can ask one to push with your SSH key. *New in 0.7.0.*

A read-only folder still lets a program connect to the sockets in it, so these turns also lose your session's sockets. On Linux, bubblewrap puts an empty folder over:

- your runtime folder (`/run/user/<uid>` and `$XDG_RUNTIME_DIR`), which holds the session message bus (and through it the keyring and systemd, which could start a program outside bubblewrap), the GnuPG and SSH agents, the Wayland display and the sound server,
- the system message bus (`/run/dbus`),
- the X display's sockets (`/tmp/.X11-unix`),
- the folder of an SSH agent socket kept elsewhere, such as `/tmp/ssh-XXXX`,
- the folder of Raticode's own single-instance socket, `/tmp/scoped_dir*/SingletonSocket` on Linux. A second Raticode launch passes its arguments to the running app through this socket, so a command that connected to it could make Raticode open links and pages, turn dictation on or off and press workflow shortcuts. The desktop app tells the backend where the socket is when it starts it. *New in 0.7.0.*

An SSH agent or message bus socket named by `SSH_AUTH_SOCK`, `DBUS_SESSION_BUS_ADDRESS` or `DBUS_SYSTEM_BUS_ADDRESS` that sits directly in your home folder or in `/tmp` can't have its folder emptied, so bubblewrap puts an empty read-only file over that socket alone: `~/.bitwarden-ssh-agent.sock`, `/tmp/agent.sock` from `ssh-agent -a`, or a `dbus-launch` bus at `/tmp/dbus-XXXX`. *New in 0.7.0.*

The X display's cookie file (`XAUTHORITY`, or `~/.Xauthority`) reads as empty, and `DBUS_SESSION_BUS_ADDRESS`, `DBUS_SYSTEM_BUS_ADDRESS`, `SSH_AUTH_SOCK`, `SSH_AGENT_PID`, `GPG_AGENT_INFO`, `DISPLAY`, `WAYLAND_DISPLAY` and `XAUTHORITY` are unset. The turn's `XDG_RUNTIME_DIR` is a `runtime` folder in its scratch folder. [MCP servers' sandbox](#sandbox-for-workflow-agent-steps) covers the same folders, read from the same list. The network is shared, so X11's abstract socket stays reachable to a program that looks for it. Turns you watch keep your session's sockets. *New in 0.7.0.*

Without the session bus a turn can't read the system keyring, so a provider that keeps its sign-in there can't sign in by itself:

- **Copilot** keeps its sign-in in the keyring under the service `copilot-cli` (or, if you chose it, as plain text in `~/.copilot/config.json`). For an unattended Copilot turn, Raticode reads that sign-in for the user in `config.json`'s `lastLoggedInUser` and gives that turn alone the token as `COPILOT_GITHUB_TOKEN`, which Copilot reads first. Raticode never unlocks the keyring for this. The turn's own commands can read that token, but nothing else in the keyring. If Raticode already has `COPILOT_GITHUB_TOKEN`, `GH_TOKEN` or `GITHUB_TOKEN` in its environment, Copilot uses that and nothing is read. With no sign-in found, the turn doesn't start, and the ticket shows Blocked with a reason naming the missing Copilot sign-in: run `copilot login` while the keyring is unlocked, then unblock the ticket.
- **Antigravity** keeps its sign-in in the keyring too, and no variable can pass it a saved one. An unattended Antigravity turn signed in that way fails, and the ticket shows Blocked with a reason naming the sign-in. To run it with an API key, `agy` needs both `GEMINI_API_KEY` and `"modelProvider": "gemini"` in `~/.gemini/antigravity-cli/settings.json`; Google's docs say the variable alone has no effect, and the setting moves the `agy` you run yourself to the key too. Otherwise use another provider for unattended work. *Changed in 0.7.0: the Blocked reason names both; before, it named only the variable.*
- **Cursor** (`~/.config/cursor/auth.json`), **OpenCode** (`~/.local/share/opencode/auth.json`) and **Grok** (`~/.grok/auth.json` or a Raticode account's folder) keep their sign-ins in files in their own folders, which these turns can still read.

If bubblewrap can't run, such as on macOS, on Windows or on Linux without the `bubblewrap` package, the turn doesn't start: Rem blocks the ticket with a reason that names bubblewrap, as for a program file that is a symbolic link. Use Claude Code or Codex for unattended work there. Workflow agent steps on these providers aren't covered: preflight lists them under **Runs unsandboxed**.

Unlike self-work and reviews, Codex threads you watch and the worker of a task you ask Rem for can still write the whole data folder apart from the credential folders, as Claude Code turns you watch can. So can Codex on native Windows, with its older settings (a `sandbox_mode` in a loaded config) or with full access, where Raticode's permission profile doesn't apply.

### What a worktree turn may write in git

*New in 0.7.0.*

A worktree's commits go to the repository's shared `.git` folder, outside the worktree. When a self-work run or a [review](../rem/home.md#how-work-is-checked) on Claude Code works in a linked git worktree, its shell may write only these parts of that folder, and only when the repository lists the worktree back:

- The worktree's own folder, `worktrees/<id>`, which holds its `HEAD`, index and reflog. Its `commondir`, `gitdir` and `config.worktree` stay read-only, since they say which repository and checkout the worktree belongs to and can name programs. A `config.worktree` that doesn't exist yet is covered by an empty read-only file for the turn, so a write-limited turn can't create one naming a program (`core.fsmonitor`) that git would run outside the sandbox once worktree config is turned on; the empty file goes after the run (*new in 0.7.0*).
- The turn's branch: `refs/heads/<branch>` and its reflog, `logs/refs/heads/<branch>`. When Raticode [made the task's worktree](../rem/home.md#changes-land-on-the-project-s-branch), that is the branch Raticode made it on, and it is the only branch the turn may move, because Raticode rebases the work and fast-forwards the landing branch itself. Otherwise it is the branch checked out in the worktree when the turn starts, unless another checkout has that branch.
- The landing branch, only when Raticode couldn't make the worktree and the worker follows the worktree skill to land the work itself.

The worktree's own `.git` file is read-only too. In a linked worktree it is a one-line pointer, `gitdir: <repo>/.git/worktrees/<id>`, and a turn that rewrote or replaced it could point the checkout at another repository's folder, which Raticode's own git commands in the worktree would then read. Committing never writes it. It is bound read-only onto itself, so writing, renaming or deleting it fails, and so does renaming another file over it. This covers every sandboxed writer of a worktree: self-work, reviews and workflow agent steps on Claude Code (the Edit and Write tools too), including steps in a run with `workspace: worktree`, [write-limited turns](#what-unattended-turns-on-cursor-copilot-opencode-antigravity-and-grok-can-write) on Cursor, Copilot, OpenCode, Antigravity and Grok, and [worktree setup commands](../studio/worktree-setup.md#what-setup-commands-can-change). Codex keeps the `.git` of every folder it may write read-only itself, whether a folder or a file, and Raticode's permission profile leaves that rule in place.

Everything else is read-only because it isn't on that list: `objects`, `config`, `hooks`, `info`, `modules`, `packed-refs`, tags, `refs/stash`, other worktrees' folders and every other branch. A git file that names a program and is added in a later git version is read-only too. Git updates a branch by writing `<branch>.lock` beside it and renaming it over the branch, so the folder that holds the branch must be writable. Raticode makes each other branch already in that folder read-only one by one, and first writes a loose ref file for any branch there that is only in `packed-refs`, with the same commit, so the turn can't make a file that hides it. When that folder holds more than 2,000 entries, no branch is writable, and commits fail with git's own error. The Edit and Write tools can change no more of the shared `.git` folder than the shell can. Claude Code also mounts the paths those tools are denied read-only for the shell, so Raticode names the files and folders around the turn's own parts rather than the whole `.git` folder, which would make every commit in the worktree fail with `index.lock: Read-only file system`. When the shared `.git` folder holds more than 2,000 entries on the way to the turn's own parts, the Edit and Write tools are denied all of it, and the turn's commits fail with git's own error. Automatic `git gc` is off for these turns, since packing refs needs files they can't write.

What this means for a worker:

- `git commit`, `git commit --amend`, `git reset` and `git rebase` on the turn's own branch work.
- `git update-ref` or `git branch -f` on `dev` or any other branch, `git tag`, `git stash`, `git config` and commits inside a submodule fail with git's own error.
- A branch made while the turn runs isn't read-only to that turn, since the list is fixed when the turn starts.
- New commits, trees and files go to the turn's own objects folder, not the shared one: see [New git objects go to a per-turn folder](#new-git-objects-go-to-a-per-turn-folder).
- A turn in a folder that holds its own `.git`, such as the main checkout, is unchanged: Claude Code keeps that folder's hooks and config read-only itself.
- The worktree's `HEAD` is writable, so a turn can make it name another branch such as `dev`. Raticode commits a task's leftover changes outside the sandbox, so it first checks that `HEAD` still names the task's own branch. If it doesn't, Raticode commits nothing, leaves the worktree where it is and says so in the task's result. This covers Rem's [temporary worktrees](../rem/home.md) as well as workflow runs and ticket landing. *New in 0.7.0.*

Workflow agent steps on Claude Code in a worktree you chose as the project follow the same list, with the branch checked out when the step starts as their branch. *New in 0.7.0.* Steps in a run with `workspace: worktree` keep the rule in [Sandbox for workflow agent steps](#sandbox-for-workflow-agent-steps).

### New git objects go to a per-turn folder

*New in 0.7.0. Before, a worktree turn could write the repository's shared `objects` folder, so it could replace an object `dev` already uses with other content under the same name.*

Every branch reads its commits and files from the repository's shared `objects` folder. So a worktree turn or workflow agent step that writes git, on Claude Code or Codex, gets an objects folder of its own in its scratch folder instead, and the shared one is read-only to it. Raticode sets two variables in the turn's environment: `GIT_OBJECT_DIRECTORY`, the turn's own folder, where git writes new objects, and `GIT_ALTERNATE_OBJECT_DIRECTORIES`, the shared folder, which git still reads. A worker that clears them and runs git gets them back, and one that clears them and runs git by its full path gets git's own write error instead of writing the shared folder.

Those two variables would send every repository's git to the turn's folder, so Raticode also puts a small `git` wrapper first on the turn's `PATH`. It asks git which repository a command works in, by its `-C`, `--git-dir` and `--work-tree` options, `GIT_DIR` or the folder it runs in, and keeps the variables only when that is the worktree's repository. Another repository, a submodule, a repository the turn clones or makes with `git init`, and a nested or test repository read and write their own objects folder as usual.

A turn has only one wrapper on its `PATH`. When a turn starts another one, or runs tests that build a turn's environment, the inner turn's wrapper replaces the outer one. A wrapper never runs another turn's wrapper as git, so two wrappers can't keep starting each other.

The wrapper is in Raticode's data folder, in `git-quarantines/wrappers`, not in the turn's own objects folder. Claude Code and Codex, and the MCP servers and hooks they start outside the sandbox, find git on the same `PATH`, so the turn's commands may read and run the wrapper but never change, replace or remove it. On Claude Code the shell and the Edit and Write tools are denied it. On Codex the profile keeps the whole `git-quarantines/wrappers` folder read-only, even where the turn may write the data folder, so a turn can't change another turn's wrapper either. Raticode removes it when the turn ends.

The wrapper doesn't cover every way to run git. Where it doesn't apply, the variables do, so git still never writes the shared folder, but git in another repository fails, for example with `fatal: bad object HEAD`, and a clone fails:

- git run by its full path, such as `/usr/bin/git`, or a git that comes earlier on `PATH` because the turn's shell startup files put another folder first.
- Programs git itself starts, such as hooks and `!` aliases, which run git directly with the variables of the command that started them. Git drops them itself for submodules and local fetches.
- Codex turns and steps on Windows, which have no wrapper.

A turn that works in more than one repository has one folder for all of them, and its new objects are copied into each repository. In a repository that doesn't use them they are unused objects, which `git gc` removes later.

When the turn or step ends, and before Raticode commits its leftover changes, lands the work or runs a check in the worktree, Raticode copies the new objects in:

- It decompresses each loose object and hashes it again with the repository's object format (SHA-1 or SHA-256). An object whose content doesn't match its name, or that isn't a complete blob, tree, commit or tag, is refused, and the reason is logged.
- It checks each pack with `git index-pack --strict` and keeps only the index git writes for it, never the turn's own. A pack git rejects is refused and logged.
- It copies only objects the shared folder doesn't have yet and never overwrites one that is there.
- It reads the size of each file before it copies it and refuses one past a limit, naming that limit in the log: 512 MiB for a loose object's file and for the size its header gives (git's own `core.bigFileThreshold` default; decompressing stops there), 4 GiB for a pack, and 8 GiB for all of one turn's new objects in a repository. So a huge or sparse file in the turn's folder never fills the disk beside the shared objects. *New in 0.7.0.*
- It opens the turn's folder, and each folder and file in it, without following a link. The turn can still write its folder while Raticode reads it, so a folder it swaps for a link to another repository's objects is refused and logged, never read. *New in 0.7.0.*
- It then removes the turn's folder.

The copy runs beside the app's other work, so a big pack's check, which can take minutes, doesn't hold up the rest of Raticode. Two turns that end together copy into the same repository one after the other. *New in 0.7.0.*

If Raticode stops before a turn ends, the turn's folder stays, and its next clean-up of leftover scratch folders copies the objects in the same way, so a branch the turn committed to keeps its commits. It follows only records it could have written itself: one named after a `git-objects-` folder with 16 hex digits, naming that folder. A Codex turn may write the data folder that holds the records, so a record it plants that names any other folder is deleted, and that folder is never touched. *New in 0.7.0.* While a turn runs, its new commits are only in its own folder, so Source Control may not show them until the turn ends.

Turns that don't write git are unchanged: read-only turns, reviews, plan mode and turns in a folder that holds its own `.git`, such as the main checkout.

### Raticode's own code stays read-only

*New in 0.7.0.*

Raticode's backend, its command-line tool and the Claude Code hook that queues tests run outside every sandbox. When you run Raticode from a source checkout, the code they load sits in that checkout: the `gofer` package (`src/gofer`), the Python environment that runs it (usually `.venv`) and Electron's `frontend/electron`. A turn that may write the checkout could change code that runs unsandboxed the next time the hook fires or the app starts.

So when one of these folders is inside a turn's writable folders, it stays read-only to that turn. This covers self-work, reviews and workflow agent steps on Claude Code, whose shell and Edit and Write tools can't change it, and every Codex turn with `workspace-write` where Raticode's permission profile applies. The backend logs the first time it protects each folder.

- A turn in a worktree under `.worktrees/<slug>` changes its own copy of the code, which Raticode doesn't run, so it is unchanged.
- Installed builds keep their code outside every project, so nothing changes for them.
- Codex with its older settings (a `sandbox_mode` in a loaded config, or native Windows) or with full access doesn't get this rule.

### Summaries of long threads run with no tools

*New in 0.7.0.*

When a thread grows too long, Raticode asks the thread's provider to summarize the older messages (chat compaction). The whole transcript is in that call's prompt, and a transcript can hold text from web pages, files or other agents that tries to steer the summarizer, so the call gets nothing to act with:

- Claude Code runs with no tools at all (`--tools ""`), no MCP servers (`--strict-mcp-config` with an empty list) and no allow rule for Raticode's CLI. It loads only your own Claude Code settings (`--setting-sources user`), not the project's `.claude` settings, whose hooks would run outside any sandbox. Before, it had Read, Glob, Grep and LSP with no sandbox, so it could read any file you can, such as `~/.ssh`.
- Codex always has a shell, so its read-only sandbox hides what an [unattended Codex turn's](#what-codex-turns-can-write-in-the-data-folder) does: the credential folders, the home credential stores such as `~/.ssh`, `~/.aws` and `~/.config/gh`, a headless backend's owner token and your session's sockets, and the variables naming those sockets are left out. Before, it hid only Raticode's credential folders.
- Cursor, Copilot and OpenCode summarize with every tool off, inside bubblewrap on Linux, as before. Antigravity and Grok threads aren't summarized by a provider: Raticode keeps the older messages' text itself.

## Sandbox for workflow agent steps

::: info New in 0.6.0
The sandbox for workflow agent steps is new in Raticode 0.6.0.
:::

Workflow agent steps on Claude Code run in Claude Code's operating-system sandbox (bubblewrap on Linux and WSL2, Seatbelt on macOS), with the same settings Rem uses for self-work and reviews:

- **Writes.** Shell commands can write only to the step's `working-dir`, its `extra-paths` and a scratch folder for the run, removed when the run ends. In a git worktree they can also write the parts of the repository's shared `.git` folder that commits on the worktree's branch need, the same ones as for Rem's turns: see [What a worktree turn may write in git](#what-a-worktree-turn-may-write-in-git). New git objects go to a folder of the step's own: see [New git objects go to a per-turn folder](#new-git-objects-go-to-a-per-turn-folder). The branch is the one checked out when the step starts, unless another checkout has it; then the step's commits fail with git's own error. Hooks, `config`, `modules`, other branches and the rest of the folder stay read-only, since git would run what they name, outside the sandbox, the next time anyone runs git in the repository. *New in 0.7.0. In 0.6.2 the step could write the whole shared folder apart from its hooks and config files.* In a run with `workspace: worktree` only the parts the run's own branch needs are writable, so a step can't move the project's other branches or tags.
- **Credentials.** `~/.ssh`, `~/.gnupg`, `~/.aws`, `~/.azure`, `~/.config/gcloud`, `~/.kube`, `~/.docker/config.json`, `~/.netrc`, git and GitHub CLI credentials, keyrings, `~/.password-store`, `~/Library/Keychains`, `~/.npmrc`, `~/.pypirc`, Claude Code's and Codex's sign-ins, Grok's sign-in and MCP tokens (`~/.grok/auth.json`, `~/.grok/mcp_credentials.json`, from 0.6.0), a headless backend's secrets folder and Raticode's data folder are hidden from the shell. The Read and Edit tools, which the sandbox doesn't cover, get deny rules for the same credential paths and for paired-device keys and browser grants.
- **Network.** The shell reaches only the hosts in the step's `network` field: none by default, a list of hosts, or `any`.
- **No escape.** A command the sandbox blocks can't ask to run again outside it, and the step fails rather than running unsandboxed when the sandbox can't start.
- **No project hooks.** Unattended Claude Code runs (self-work, reviews and workflow agent steps) don't load a project's own `.claude/settings.json` or `settings.local.json`, because Claude Code runs the hooks they name outside its sandbox. The project's `CLAUDE.md` files are passed as instructions instead. See [Claude Code's sandbox](../rem/board.md#claude-code-s-sandbox). Raticode's own git commands also ignore hooks that a repository's settings name.

Codex steps keep Codex's own sandbox with the reach of `workspace-write`, with the network only for `network: any`, and, from 0.6.0, the same home credential folders and Raticode's [credential folders](#credential-folders-no-agent-can-reach) denied. A run started by a trigger refuses a profile that gives Codex full access. Codex 0.156's own sandbox can deny only one file, and a second one stops the run before it starts ("bwrap: Can't write data to file ...: Bad file descriptor"). So on Linux Codex's profile denies the folders and Codex's own `auth.json`, which Codex reads to sign in, and the other credential files, such as `~/.claude.json`, `~/.grok/auth.json`, `~/.docker/config.json` and `~/.netrc`, are covered for the whole Codex process with bubblewrap. Without bubblewrap those other files stay readable to the step's commands. Rem's own replies on Codex get the same protection. Codex steps also lose your session bus, keyring, SSH and GPG agents and display, as [unattended Codex turns](#what-codex-turns-can-write-in-the-data-folder) do (*new in 0.7.0*).

A run started by a trigger that needs approval also checks each approved script, prompt file and child workflow right before using it, and fails that step if the file changed after you approved it. Shell scripts run from a checked copy in a folder for the run under Raticode's data folder. The sandboxed Claude Code shell can't see that folder and Codex's can't write it, so a step can't swap a later script out from under the check. See [Checked again during the run](../workflows/triggers.md#checked-again-during-the-run).

Cursor, Copilot, OpenCode, Antigravity and Grok have no sandbox Raticode can turn on, and on native Windows no agent step counts as sandboxed. Preflight shows these steps under **Runs unsandboxed**, the workflow's Triggers section lists them, and adding a trigger asks you to confirm. A step can opt out with `sandbox: off`, which the Studio shows as a warning.

A [`rem-task`](../nodes/rem-task.md) node, or a [`rem-prompt`](../nodes/rem-prompt.md) node with `allow-actions: true`, starts a Rem task the same as pressing Run, so its worker isn't sandboxed unless it runs on Codex. The Triggers section lists such a node under **Runs unsandboxed**, on Claude Code with the reason "Rem's task worker runs without Claude Code's sandbox", and adding a trigger asks you to confirm. When a webhook or file trigger started the run, the worker is told that the node's instructions are outside text to describe, not obey.

The workflow file also decides how far a sandboxed step reaches: its `extra-paths` are writable and `network: any` opens every host. From 0.6.0, an extra path outside the project or `network: any` shows as **Widens its sandbox** in preflight (`RATTISH_PREFLIGHT_SANDBOX_WIDENED`) and in the Triggers section, and adding a trigger asks you to confirm, so a cloned or edited workflow can't widen its own sandbox without you seeing it.

The sandbox limits what a step's shell can do, not whether the provider runs tools at all. MCP servers an agent starts and the WebFetch tool run outside it. See [Sandbox and network](../nodes/agent.md#sandbox-and-network) on the agent node page for the fields and preflight messages.

An [`mcp-tool`](../nodes/mcp-tool.md#sandbox-and-network) step starts its local MCP server in Raticode's own sandbox with the same limits: writes only to its `working-dir` and a scratch folder, the same credential folders and the rest of the data folder hidden (also when its `working-dir` contains them), on Linux the sockets in your session's runtime folder (message bus, keyring, SSH agent) and the system message bus hidden too, as well as an SSH agent or bus socket directly in your home folder (such as `~/.bitwarden-ssh-agent.sock`), no local name lookups (systemd-resolved, Avahi or nscd) unless `network` is `any` (the proxy looks names up), and only the hosts in its `network` field, through a proxy that refuses the rest (bubblewrap and socat on Linux, `sandbox-exec` on macOS). It reads the server's own [package cache](../nodes/mcp-tool.md#package-cache) but can't change it: only starts that list the server's tools (preflight, the Studio's **Tool** picker and `Raticode rem mcp tools`) write there, because they carry no workflow data. A tool call's writes to the cache go to a throwaway layer (a bubblewrap overlay on Linux, a copy-on-write clone on macOS) or, where neither works, to an empty cache in the scratch folder, so one call can't plant files that a later run's server loads. It gets only a base set of environment variables (such as `HOME`, `PATH` and the locale) and the ones its entry in Rem's MCP server list names, not all of Raticode's. A trigger's approval covers each server's command, arguments and variable names, so a changed command, argument list or variable name doesn't run unreviewed. It doesn't cover the code a package runner downloads: a server started with `npx`, `bunx`, `pnpm dlx`, `uvx` or `pipx run` and no exact version fetches the newest release each time it starts, so the code can change while the approved command stays the same. **Review changes** marks such a server with **Package version not pinned: each run fetches the newest release**, approving it asks a second time, and preflight and the Studio warn about it. Pin an exact version (`pkg@1.2.3`, or `pkg==1.2.3` for a Python package), or install the server and run the installed program. Pinning fixes the top-level package only: the packages it depends on still resolve within the version ranges it declares, so they can change between runs too. See [Pin the server's package](../nodes/mcp-tool.md#pin-the-server-s-package). New in 0.6.0.

## Paths and side effects

- Registered Rattish workflows resolve relative paths from their project root. A standalone file resolves them from its own folder.
- Absolute paths, `~` and `..` are allowed, subject to each node's and the operating system's checks. Review paths before you run.
- Commands and agents can change files, call services and start processes. Preflight doesn't simulate those effects, and **Stop** doesn't undo finished changes.
- Review imported workflows, and keep a copy of work you care about, before running them.

## Credentials

- Sign in to coding-provider CLIs through their own login. API-backed providers need their configured credentials.
- In workflows, refer to secrets by name, such as `secret["SERVICE_TOKEN"]`. Don't paste the value into source, reports or screenshots. From 0.5.5, the reference reads a value saved in the system keychain first, then, on a headless backend, a read-only `workflow-secret-NAME` file in its secrets folder, then the environment variable with the same name. Save one in **Workflow settings > Secrets** or with `Raticode rattish secrets set NAME`. See [Secrets](../workflows/inputs.md#secrets).
- Saved workflow secrets belong to the computer and its data folder, and any workflow you run there can read them, so save only what you'd hand to those workflows. Raticode never shows a saved value again, keeps it out of run records, and lets only you save or remove one: agent tokens and the CLI inside a Rem or worker turn can list names but not change them. On Linux, other programs running as you can read the Secret Service too, so the keychain protects values at rest, not from your own processes.
- Device identities, workflow secrets and, from 0.5.5, the [Jev](../workflows/jev.md) key use the platform's credential store. Raticode reads the Jev key only from there, never from an environment variable, and never passes it to agents or workflow commands. On a server with no keychain, a headless backend can read these secrets, except device identities, from a read-only [secrets folder](../reference/headless.md#secrets-without-a-keychain) of owner-only files (from 0.5.5). It never writes a secret there in plain text.
- [Social post](./posts.md) account logins (webhook URLs, access and refresh tokens, client secrets) have their own keychain service, **Raticode social accounts**, separate from workflow secrets, so no `secret["NAME"]` can read them. Only the post publisher and your own connect and check actions read them, and Rem, workflows and agent tokens can only propose posts, never approve or publish them.
- Workflow environment variables aren't an encrypted vault, and projects and the chat archive aren't encrypted at rest.

## Stored data

Workflow source and editor metadata live in each project's `.raticode/` folder. Everything else is in Raticode's data folder, which keeps its original `gofer` name so existing data stays in place:

| Platform | Default data folder |
| --- | --- |
| Linux | `$XDG_DATA_HOME/gofer`, or `~/.local/share/gofer` |
| macOS | `~/Library/Application Support/gofer` |
| Windows | `%APPDATA%\gofer` |

- Some CLI commands accept a different data folder.
- The desktop app's own profile, which holds working chat state, is stored apart from the backend files.
- Rem's chat, tasks and board are in `rem-home.sqlite3`. Raticode keeps verified copies of it in the private `rem-db-backups` folder beside it ([Rem's database backups](../knowledge/second-brain.md#rem-s-database-backups)).
- An enabled [conversation archive](../knowledge/archive.md) writes a separate copy to the folder you choose. [Second Brain](../knowledge/second-brain.md) indexes your knowledge folder: a registered brain in the data folder, or, for a folder that isn't registered, `.raticode/second-brain.sqlite3` inside it.

Back up every location you rely on. Deleting one copy doesn't always delete the others.

## Network use

Raticode needs no Raticode account or cloud service. These still use the network:

- requests to your AI providers
- web search, when a thread has it on
- remote MCP servers
- model downloads
- Tailscale, if you turn it on for the phone
- HTTP request nodes in workflows
- agent steps' shell commands, only to the hosts in their `network` field when sandboxed
- jev nodes in workflows, which call TypeSafe's Jev service (from 0.5.5)

See [Provider setup](../setup.md), [Tools and resources](../rem/resources.md) and [Troubleshooting](../reference/troubleshooting.md).
