---
title: Import and export
description: Share portable Raticode workflow bundles and review them before execution.
pageClass: docs-layout
---

# Import and export

A `.raticode` bundle moves a workflow and its packaged resources into another project or onto another computer.

## Export a workflow

Select a registered workflow, choose its export action, pick an output folder and note the bundle's path.

- The bundle holds the workflow source and the resources it can package.
- It isn't an export of your whole project, or a backup of Rem conversations.
- For normal Git review, keep `workflow.rattish` and its scripts in source control. Bundles are for handing a workflow to another installation.
- For a [workflow found outside `.raticode`](./projects.md#workflows-anywhere-in-the-project), the bundle carries its folder without the folders of other workflows inside it, and without `.env`, keys, logs and dependency folders unless a `.raticodeignore` there says otherwise. A workflow at the very top of a project can't be exported or duplicated until you move it into its own folder (from 0.5.5).

## Import a bundle

Choose **Import** in Workflows, select a `.raticode` bundle and choose the destination project. Raticode checks the bundle, adds it and shows the workflow. The ID can differ from the sender's.

Before anything is added, the **Import workflow** dialog lists what the workflow runs (from 0.8.0). Raticode unpacks the bundle into a temporary folder and compiles `workflow.rattish` there, without running any step, then lists by step ID:

- **Commands and scripts**: each `bash-command` command, each `shell-script` or `python-script` file with its arguments, and each app an `open-resource` step starts. Under a command or script, **Sets** names the environment variables the step sets, and a variable that changes what runs, such as `BASH_ENV`, `PATH`, `LD_PRELOAD`, `NODE_OPTIONS` or a `PYTHON` or `GIT_` name, gets a warning badge such as **BASH_ENV can change what runs**. *New in Raticode 0.8.0.*
- **Files**: each path a step reads, writes, appends to, moves away, deletes, opens or runs a program in: `read-file`, `file`, `folder`, `write-file`, `copy-file`, `move-file` and `delete-file` paths, a `prompt-file` step's template and output, a `local-vectorize` step's source and index, a `local-search` step's index, a `loop` step's directory or table, a file or folder an `open-resource` step opens, an agent step's prompt file and extra paths, and the working folder of `bash-command`, agent, `common-llm-task` and `mcp-tool` steps when it isn't the project itself. A path outside the project the workflow is imported into, such as `~/.bashrc`, `/etc/hosts` or `../shared`, is marked **Outside the project**, because these steps can reach any file your account can. A path from a `with` binding shows as *set when it runs*. *New in Raticode 0.8.0.*
- **Web addresses**: the host and address of each `http-request` and `read-web-page` step and each web address an `open-resource` step opens, and where each `notification` step sends outside this computer: the webhook, Slack or Teams address, or an email's mail server and recipients. An address that comes from a `with` binding or a <span v-pre>`{{...}}`</span> placeholder shows as *set when it runs*.
- **Agent steps**: the provider and model each uses, marked **Sandbox off** when the step turns its sandbox off.
- **Rem steps**: each `rem-prompt` step's prompt, marked **Rem can act** when `allow-actions` lets Rem start or change tasks, memories and files, and the task each `rem-task` step runs.
- **MCP servers**: each server an `mcp-tool` step calls, and whether Rem's MCP server list on this computer has it.
- **Child workflows**: each `workflow` step's child, and whether it's **In this bundle**, **On this computer** or **Not on this computer**. The steps of a child in the bundle are listed too, under the step that calls it, such as `tidy › clean`.
- The number of approval gates.

When the workflow doesn't compile, the dialog says so with the first error, and names any child workflow that isn't on this computer, instead of the list. **Import workflow** stays available, but import compiles the workflow too, so it then stops with that error. `Raticode rattish import BUNDLE --project FOLDER --preview` prints the same list as `review`.

Before running it, open the source and graph and read what the list doesn't cover:

- agent prompts
- the scripts' own contents, and the files and folders a command or script opens itself

Importing a workflow isn't permission to run it.

From 0.6.1, **Import** takes only `.raticode` bundles. A `.toml` workflow or a `.gof.zip` bundle from an older version can't be imported. Convert a `.toml` workflow with `Raticode rattish convert` instead; see [Convert a TOML workflow](../workflows/rattish.md#convert-a-toml-workflow).

## Check the receiving computer

Compile and run preflight on the destination. It still needs its own interpreters, provider CLIs, API profiles and credentials.

- A bundle doesn't carry your provider login or turn secret references into plain text.
- If a path or outside resource can't be packaged, set it up on the receiving computer. Don't expect an absolute path from the sender's computer to exist there.

## What to share separately

| Item | How to share it |
| --- | --- |
| Workflow and packaged resources | `.raticode` workflow bundle |
| Project code | Your repository or another file transfer |
| Report design | `.raticode-theme.json` export |
| Conversation history | The conversation archive |
| Provider login | Sign in again on the destination |

See [Report themes](../knowledge/themes.md), [Conversation archive](../knowledge/archive.md), and [Validation and preflight](../workflows/validation.md).
