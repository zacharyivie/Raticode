---
title: Tools, skills and MCP
description: Select command execution, web search, skills, and MCP connections for Rem.
pageClass: docs-layout
---

# Tools, skills and MCP

Give each thread the tools and reference material its task needs.

## Open the resource menu

Use **New thread tools, skills & MCP** before starting a conversation, or **Thread tools, skills & MCP** in an existing thread. New threads copy the defaults from **Rem resources** in **Settings > Rem > Chat and threads**; after that, each thread keeps its own choices, even when you change provider.

| Section | What it gives Rem |
| --- | --- |
| **Built-in** | **Run commands** (shell commands, scripts and tests), **Search the web**, **Subagents** (hand parts of a task to helper agents), **Browser**: control of tabs in the [Browser plugin](../studio/browser.md#let-rem-use-the-browser), off by default, and **Computer**: your screen, mouse and keyboard through [RT Computer Use](./computer-use.md), shown only while that Feature Preview is on and off by default |
| **Second Brains** | Search and save in a [Second Brain](../knowledge/second-brain.md). Shown when Second Brain is on. |
| **Skills** | Folders with a `SKILL.md`, from Rem's shared skill library |
| **MCP servers** | **Local** servers (a program plus separate arguments) or **HTTP** servers |

- Rem can set up skills and MCP servers for you. New ones start switched off until you turn them on in a thread.
- Finish or remove half-filled entries before sending. Raticode checks the configuration and won't launch with an incomplete server.

## Skills

Pick the folder that holds the skill's instructions. Rem gets a short index and reads the relevant file only when it needs it, so a skill doesn't bloat every prompt.

A skill describes a procedure. It doesn't grant file access. Skills installed in the provider itself can exist alongside Raticode's selection.

**Remove skill** (the trash can) on a skill you added from a folder asks first, because the list is shared by every thread. Confirm with **Remove** and the skill's name, or keep it with **Keep as is**. Threads can't turn it on any more, threads that already have it on keep it until you remove it there, and its folder and `SKILL.md` stay on disk. A **This thread** skill is removed from the current thread with one click. *New in Raticode 0.8.0.*

## MCP servers

- **HTTP:** use the server's URL, without credentials in it. A key goes in **Keys from workflow secrets** instead.
- **Local:** give the program and each argument separately. Raticode starts the program directly; it doesn't pass the text to a shell. In unattended turns (self-work, reviews and tasks handed to a worker), the server starts in an empty folder no turn can write instead of the project, and a server whose program or an argument is a path in the turn's worktree, project or a temp folder is left out, with an **MCP server left out** entry in the trace. Install such a program outside the project to use it there. See [Local MCP servers in unattended turns](../advanced/security.md#local-mcp-servers-in-unattended-turns). *New in Raticode 0.8.0.*
- **Environment variables for workflows** (local servers, optional): names, one per line, of the variables an [`mcp-tool`](../nodes/mcp-tool.md#environment-variables) workflow step passes to the server, such as its token. Only names are stored. A Rem thread ignores them: the provider starts the server with its own environment. New in 0.6.0.
- **Show tools** (the wrench on a server from Raticode's list): starts the server and lists its tools under the row, as **N tools** and each tool's name with its arguments; `?` marks an optional one. While it waits, the row says **Starting docs…** for a server named `docs`. A server that doesn't start shows why, such as `spawn npx ENOENT` when its program isn't installed, and **Try again**. Click the wrench again to hide the list. The check starts the server the way an [`mcp-tool`](../nodes/mcp-tool.md) workflow step does, with full network, like `Raticode rem mcp tools NAME --network any`. A local server keeps the step's sandbox and gets the environment variables named for workflows. A thread's provider starts the server its own way, so a server that lists its tools here can still fail in a thread, and the other way round. *New in Raticode 0.8.0.*
- **Remove server** (the trash can) on a server from Raticode's list asks first: *Remove docs from Raticode? Every thread that has it on loses it from its next message, and its downloaded packages are deleted.* The packages part appears only for a local server. **Keep as is** starts focused, so Enter changes nothing; **Remove docs** removes it. A server marked **This thread** or **Removed** changes only the current thread, so it goes with one click. *New in Raticode 0.8.0.*
- **Clear package cache** (the eraser on a local server): deletes the packages that [`mcp-tool`](../nodes/mcp-tool.md#package-cache) steps keep for the server between starts, so its next start downloads them again. Rem threads don't use this cache. New in 0.6.0.

### Keys from workflow secrets

A server in Raticode's list can take its key from a saved [workflow secret](../workflows/inputs.md#secrets) instead of from its URL or arguments. In the server's form, **Keys from workflow secrets** (optional) holds one row per key:

- **HTTP server:** a header name, such as `Authorization` or `X-Api-Key`, and the name of the secret whose value is sent in it. **Add header** adds a row. The server needs an `https://` address unless it runs on this computer (`localhost`, a name ending in `.localhost`, or a loopback address such as `127.0.0.1` or `[::1]`), because over plain `http://` anyone on the network between could read the key. Saving `http://example.com/mcp` with a key shows **A server that takes a key from a workflow secret needs an https:// address unless it runs on this computer**, and `Raticode rem mcp add` refuses it with the same message. A server that reaches a turn this way anyway, such as from a list edited by hand, is left out of the turn, with one line in Raticode's log and an **MCP server left out** entry in the thread's trace naming the server, never the key.
- **Local server:** an environment variable name, such as `GITHUB_PERSONAL_ACCESS_TOKEN`, and the secret the program gets in it. **Add variable** adds a row. Variables the provider or Raticode uses themselves, such as `PATH`, `HOME` or a name starting with `CODEX_`, `CLAUDE_`, `RATICODE_` or `GOFER_`, are refused.

The secret field suggests the names saved in **Settings > Secrets**. Only the header or variable name and the secret's name are kept in the list; the value stays where workflow secrets are kept. If a key is in a server's URL (`?api_key=...`) or arguments today, save it as a workflow secret, remove it from the URL or arguments, and add a row for it here.

Under each row, a pill says where a turn would read that secret, the same way **Workflow settings > Secrets** says it: **Saved** (in the system keychain), **Secrets folder** (a headless backend's secrets folder), **From environment** (an environment variable with the secret's name) or **Missing**. A name you type is checked after a short pause. A **Missing** row has **Save value**, which opens a password field for the value: **Save secret** saves it in the keychain, clears the field and the row turns **Saved**. Enter saves too, and Escape closes the field without closing the form. Raticode won't show the value again; saving it in **Workflow settings > Secrets** works just as well. *New in Raticode 0.8.0.*

A server in Raticode's list whose secret is missing also gets a warning on its row, next to any plain-text key warning: **GH_TOKEN isn't saved, so Rem threads leave this server out.** `Raticode rem mcp list` marks that secret *(not saved)*, and `--format json` gives each server's secrets and their states as `secretStatus`, such as `{"GH_TOKEN": "missing"}`. Only names and states are listed, never a value. *New in Raticode 0.8.0.*

Raticode flags a server in its list that still holds a key in plain text: a URL with a user name or password (`https://user:pass@host/mcp`) or a query parameter named like a key (`api_key`, `accessToken`, `client_secret`, `auth`, `password`), or a local server's argument that follows a flag named that way (`--api-key KEY`, `--token=KEY`). Its row shows a warning such as **Its URL has a query parameter named api_key, so the key shows in plain text. Edit the server and move it to Keys from workflow secrets.** `Raticode rem mcp add` prints the same warning, and a Codex turn that starts with such a server writes one line to Raticode's log naming the server and the reason, because Codex gets each server's URL and arguments on its command line. None of these show the key itself, and the server keeps working: nothing is refused. `Raticode rem mcp list --format json` gives the reason as `keyWarning`. *New in Raticode 0.8.0.*

At the start of each turn, Raticode reads every value the way `secret["NAME"]` does in a workflow and hands it to the provider without putting it on a command line, where any account on the computer could read it:

| Provider | Where the value goes |
| --- | --- |
| Claude Code | The MCP configuration file Raticode writes for the turn (`headers` or `env`), readable only by your account, in a folder of the turn's own in `<data>/provider-configs`, and deleted when Claude Code exits |
| Codex | The Codex process's environment, as `RATICODE_MCP_SECRET_1` and so on for headers (`env_http_headers`) and under the variable's own name for a local server (`env_vars`). Raticode also tells Codex to keep these variables out of its shell commands. |
| Cursor and Copilot | The MCP configuration file Raticode writes for the turn, readable only by your account and deleted when the provider exits, even when the turn fails. It's in the thread's saved session folder, or, for a run without one such as a workflow agent step, in a folder of the run's own in `<data>/provider-configs` |

`<data>/provider-configs` is one of the [credential folders no agent can reach](../advanced/security.md#credential-folders-no-agent-can-reach), so no turn can read another turn's file there. Raticode also writes your own tools' addresses there, which carry each turn's token. Whether a turn can read its own file depends on how it runs:

- Unattended Claude Code turns (self-work, reviews and tasks handed to a worker) run in [Claude Code's sandbox](./board.md#claude-code-s-sandbox). Their shell and file tools can't read the folder at all, not even their own file. Claude Code reads the file itself, outside its sandbox.
- Claude Code turns you watch, and Cursor and Copilot runs whose file is in `<data>/provider-configs`, run inside bubblewrap on Linux. bubblewrap covers the provider's app too, so the run gets its own folder back, read-only, to start its servers. That run's shell can then read its own file, including keys from workflow secrets for the servers it was given. Raticode accepts this: those runs' commands already have your account's access apart from the credential folders, and the keys are only for servers that turn uses anyway. A Cursor or Copilot file in the thread's session folder is readable to that turn's shell too.

Before, these files were in `/tmp` (`raticode-mcp-*` and `raticode-provider-*`), where another turn's shell could read them. When the backend starts it removes what a crashed or stopped turn left in `<data>/provider-configs`, and those older folders in `/tmp` that are yours and more than a day old. *New in Raticode 0.8.0.*

Other providers don't take secrets privately, so a server with keys from workflow secrets is left out of their turns. A secret that isn't saved, isn't in the secrets folder and isn't set in the environment also leaves the server out of the turn, and Raticode's log gets one line naming the server and the secret, never a value. Two local servers that set the same variable to different secrets can't share a Codex turn: the second is left out. A key that only a thread's own copy of a server names (a **This thread** row) is never read. [`mcp-tool`](../nodes/mcp-tool.md) workflow steps don't use these keys; they use **Environment variables for workflows**. *New in Raticode 0.8.0.*

Each server left out this way also gets an **MCP server left out** entry in the thread's trace (**Show thoughts**), with the same reason as the log line. It names the server and at most the secret, never a value:

- *github was left out of this turn: workflow secret GH_TOKEN isn't saved. Save it in Workflow settings > Secrets.*
- *github was left out of this turn: OpenCode can't take its workflow secrets privately.*
- *github was left out of this turn: only a server from Raticode's list in Thread tools can use workflow secrets, not this thread's own copy.*
- *github was left out of this turn: a server that takes a key from a workflow secret needs an https:// address unless it runs on this computer.*
- *github was left out of this turn: workflow secret GH_TOKEN holds a line break, which a header can't.* (HTTP servers only)
- *github was left out of this turn: another server sets GITHUB_TOKEN to a different secret.* (Codex turns only)
- *github was left out of this turn: OPENAI_BASE_URL would also change how Codex itself connects, signs in or runs commands. Give the key a name only the server reads.* (Codex turns only.) Codex passes a local server's variables in its own environment, so Codex and every command it runs would get the value too. This applies to proxy variables (`HTTPS_PROXY`, `https_proxy`, `NO_PROXY` and the like), certificate variables (`SSL_CERT_FILE`, `NODE_EXTRA_CA_CERTS`, `REQUESTS_CA_BUNDLE`), shell start-up variables (`BASH_ENV`, `ENV`, `ZDOTDIR`, `PROMPT_COMMAND`), and names starting with `GIT_`, `OPENAI_`, `ANTHROPIC_`, `PIP_`, `UV_` or `NPM_CONFIG_`. Claude Code, Cursor and Copilot give each server its own variables, so they keep such a server. *New in Raticode 0.8.0.*

A secret saved in the keychain that the keychain can't give back gets the keychain's own message instead, such as *Workflow secret 'GH_TOKEN' is missing from the system keychain.* Raticode checks before the provider starts, so the entry appears for every provider, and the turn carries on without that server. *New in Raticode 0.8.0.*

A server or the model can still repeat a key back, for example when a tool's result quotes the header it got. Raticode hides these values in thread messages and traces: wherever a turn's answer, streamed text, tool inputs and results, trace entries or errors hold a value one of its servers got from a workflow secret, the thread shows `[REDACTED]` instead. The same happens to the value's URL-encoded, JSON-escaped and HTML-escaped forms, and to a value that arrives split across two pieces of streamed text. This covers Rem threads, tasks and self-work, the only turns that get these keys, so the saved thread, the app and your paired phone only ever get `[REDACTED]`. A copy the model makes itself, such as the key in base64, isn't recognized. The provider's own session files, such as Claude Code's in `~/.claude/projects`, aren't covered: the provider writes them itself, with what it saw. *New in Raticode 0.8.0.*

Set up the server's own sign-in with its instructions. The provider must support MCP too, and a server's name in the list doesn't prove its tools are available in the current turn.

A Claude Code turn names a server that didn't connect. Its trace gets an **MCP server didn't connect** entry for each one, such as *docs didn't connect, so this turn runs without its tools.* followed by the error Claude Code gave, or *gh needs a sign-in Claude Code doesn't have.* when the server wants a sign-in. Sign in from an interactive Claude Code session, or give the server a token. A server that is still starting isn't named, and the turn carries on and answers as usual. Other providers don't report this yet. *New in Raticode 0.8.0.*

## Add skills and MCP servers from the CLI

The `Raticode rem` commands manage the same shared library:

```bash
Raticode rem resources
Raticode rem skill list
Raticode rem skill path
Raticode rem skill new NAME
Raticode rem skill add PATH
Raticode rem skill remove PATH
Raticode rem mcp list
Raticode rem mcp add NAME ...
Raticode rem mcp remove NAME
Raticode rem mcp clear-cache NAME
Raticode rem mcp tools NAME
```

- `skill path` prints Raticode's own skills folder, where `skill new` creates skills.
- `skill remove` unregisters a skill and leaves its files.
- `mcp add NAME --env VAR -- COMMAND ARGS` names a variable a local server gets in [`mcp-tool`](../nodes/mcp-tool.md#environment-variables) steps. Repeat `--env` for more.
- `mcp add NAME --url URL --secret-header HEADER=SECRET` and `mcp add NAME --secret-env VAR=SECRET -- COMMAND ARGS` give a server a [key from a workflow secret](#keys-from-workflow-secrets) in Rem threads. Repeat them for more. Save the secret first with `Raticode rattish secrets set SECRET`, then move the key out of the URL or arguments. `--secret-header` needs an `https://` URL unless the server runs on this computer. They're refused inside an agent turn, so only you can point a server at a secret. *New in Raticode 0.8.0.*
- `mcp tools NAME` starts a server the way an [`mcp-tool` step](../nodes/mcp-tool.md) would and lists its tools. `--network HOST` (repeat it, or `any`) and `--no-sandbox` match the step's `network` and `sandbox` fields, and `--timeout` defaults to 30 seconds. *New in 0.6.0.*
- `mcp remove` also deletes the server's [package cache](../nodes/mcp-tool.md#package-cache). `mcp clear-cache NAME` clears just the cache, and `--all` clears every server's.
- Entries added here appear in **Thread tools**, off until you turn them on per thread.
- A Codex turn's shell can't change the library: `skill add` and `mcp add` fail there, because Raticode's data folder is read-only to it. `skill new` still works in a Codex thread or task you watch, which may write the skills folder. See [What Codex turns can write in the data folder](../advanced/security.md#what-codex-turns-can-write-in-the-data-folder). *New in 0.7.0.*
- `Raticode rem --help` lists every option.

## When changes take effect

- **Idle thread:** on the next message.
- **During a response:** when a steering message restarts the provider, or on the next normal turn. Toggling a setting doesn't reconfigure a process that's already running.

## Global and project scope

A global thread can use knowledge tools, MCP servers and skills without a project. The provider limits native editing and commands until you pick a project.

An MCP tool keeps its own powers: turning off **Run commands** doesn't turn off a knowledge tool that saves notes. These settings are per provider adapter, not an operating-system sandbox. See [Permissions](../advanced/security.md) and [Second Brain](../knowledge/second-brain.md).
