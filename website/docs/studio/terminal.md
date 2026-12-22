---
title: Terminal
description: Run commands in the integrated terminal and configure shell and display settings.
pageClass: docs-layout
---

# Terminal

A real shell next to the editor, for installing dependencies, running tests and anything else you want to run yourself.

## Open a session

Open the bottom panel and pick **Terminal**. If **Settings > Layout > Terminal location** is **Editor tab**, it opens as its own editor tab instead. See [Terminals come back after a restart](#terminals-come-back-after-a-restart) for what changing this setting does to open terminals.

- Start a new session when you need a separate process.
- Sessions are grouped by project. Rename sessions and groups, and drag sessions between groups.
- When Git opens an editor from the terminal, for example for a commit message, it opens in a Raticode editor tab.
- Check the current folder before running commands, especially after switching projects or opening a worktree.

### Open a terminal in a folder

*New in Raticode 0.8.0.*

In **File explorer**, right-click a folder, the project at the top, or a file, and choose **Open in terminal**. A new terminal starts in that folder, or in the folder that holds the file, and shows straight away.

- It goes where new terminals go: the bottom panel's **Terminal** view, or the **Terminal** editor tab when **Settings > Layout > Terminal location** is **Editor tab**.
- It joins the project's group, like any new session, and its tab shows the folder's name.
- If the shell can't start in that folder, for example because it was deleted, the terminal says why. **Try again** tries the folder again, then the project folder.

The terminal doesn't follow Rem's **Run commands** setting. Turning shell tools off for a provider doesn't stop you typing commands in your own terminal.

## Restart an ended terminal

*New in Raticode 0.8.0.*

When the shell ends, for example after `exit`, the terminal prints **Process exited with code N. Press Enter to start a new shell.** Its tab in the list shows **Exited** and the code, such as **Exited (1)**.

- Press **Enter** in that terminal, or right-click its tab and choose **Restart terminal**. A new shell starts in the same tab. The tab keeps its group, and a name you gave it stays.
- The new shell starts in the last folder the old one was in, if that folder is inside the tab's project. Otherwise, or if that folder is gone, it starts in the project folder.
- It uses the shell picked in **Settings > Terminal** now, so you can change the shell and restart without opening a new session.
- The old output stays. A line reading **New shell in** and the folder name separates it from the new shell's output.

If a shell can't start, the terminal shows why, its tab shows **Failed**, and a bar at the bottom offers **Try again**. When the error is about the shell, the bar also has **Open Settings › Terminal**. Pressing **Enter** in the terminal tries again too.

## Terminals come back after a restart

*New in Raticode 0.8.0.*

Raticode remembers your terminals on this computer. After you quit and start Raticode again, reload the window, or change **Settings > Layout > Terminal location**, the next time the terminal opens it shows the same terminals instead of one new **Terminal 1**.

- Each terminal keeps a name you gave it, its number, its group and its project. Groups keep their names, including groups with no terminals in them yet.
- The terminal that was showing shows again.
- Each terminal starts a new shell. It starts in the last folder its old shell was in, if that folder is inside the terminal's project, otherwise in the project folder. This is the same rule as [restarting an ended terminal](#restart-an-ended-terminal).
- The first line reads **Restored · new shell in** and the folder name, in the same style as the restart line.
- Programs that were running don't come back, and neither does the old output. Raticode never saves terminal output, because it can hold passwords or keys a command printed. It saves only names, groups and folder paths.
- Closing a terminal, or deleting a group, removes it from what comes back. Closing the **Terminal** editor tab ends all of its terminals, so they don't come back either.

### Change where terminals open

Changing **Settings > Layout > Terminal location** moves your terminals to the new place, each with a new shell, and opens them there. If a program other than the shell is running in any terminal, Raticode asks first and names it, for example **vim is still running in Build. Move terminals to an editor tab and stop vim?** **Cancel** keeps the setting as it was. **Reset layout** asks the same question when it would move your terminals.

## Close a busy terminal

*New in Raticode 0.8.0.*

Closing a terminal stops whatever is running in it. So when a program other than the shell is running, such as a dev server or an editor, Raticode asks first and names the program and the terminal, for example **node is still running in Dev server. Close it and stop node?**

- **Close terminal**, the tab's close button and the close shortcut ask this for one terminal.
- **Delete group and terminals** asks when any terminal in the group is busy, and lists each busy one.
- Closing the **Terminal** editor tab asks when any of its terminals is busy.
- **Cancel** is the default button and keeps everything open. **Stop and close**, or **Stop and delete** for a group, goes ahead.
- A terminal waiting at its prompt, or whose shell already ended, closes without a question, as before.

**Quit** and **Restart to update** close every terminal, so their question has a **Running in terminals** section listing each busy terminal's name and program, next to unsaved files and running workflows. Restarting only the backend, such as after changing a feature preview, keeps the window and its terminals, so it doesn't list them.

Raticode tells a busy terminal from the program in its foreground, as the operating system reports it. On Windows it can't see that program, so terminals there close without asking, as before.

## Shell and display

In **Settings > Terminal**:

- Pick the shell for new sessions: the account's login shell, Bash or Zsh. Windows uses PowerShell. A change applies to new terminals only.
- Set font size, line height, blinking cursor and scrollback size. Scrollback is display history, not a permanent record of every command's output.

## Find in a terminal

*New in Raticode 0.6.2.*

With a terminal focused, press **Ctrl+Shift+F** on Windows or Linux, or **Command+F** on macOS. You can also right-click in the terminal and choose **Find**. A find bar opens at the top right of that terminal and searches its output and scrollback.

- Type to search. The first match is selected and every match is highlighted. The bar shows which match is selected and how many there are, such as **2 of 5**, or **No results**. Counting stops at 1,000, shown as **1000+**.
- **Enter** or **Next** goes to the next match and **Shift+Enter** or **Previous** to the one before. Both wrap around.
- **Match case** finds only text with the same capital letters. It's off at first.
- If you selected text on one line before opening Find, the bar starts with that text.
- **Escape** or **Close** closes the bar and puts focus back in the terminal. The selected match stays selected, so you can copy it.
- New output is searched as it arrives while the bar is open.

Plain **Ctrl+F** still goes to the shell, where it moves the cursor forward. In the rest of Raticode, Ctrl+Shift+F opens the **Search** plugin; in a terminal it opens Find instead. Change the key in **Settings > Keybindings**, under **Find in terminal**.

## Open links in output

*New in Raticode 0.6.2.*

Web addresses and file paths in terminal output are links. Hold Ctrl (Cmd on macOS) and click one to open it. A plain click never opens a link, so you can still click and drag to select text. Hover over a link to see where it goes.

- `http://` and `https://` addresses open the same way a link in Rem's chat does. Other kinds of address, such as `file:` or `javascript:`, are never links. The same goes for links a program marks up in its output.
- A file path opens in the code editor. When the output names a line, the file opens at that line. These forms are read on every platform:

  | Output | Opens |
  | --- | --- |
  | `src/app.py:42` | line 42 |
  | `./frontend/x.jsx:10:5` | line 10, column 5 |
  | `File "/home/ana/app.py", line 42, in main` (a Python traceback) | line 42 |
  | `src/app.ts(42)` | line 42 |
  | `src/app.ts(42,5): error` (TypeScript, MSBuild and other compilers) | line 42, column 5 |

  A relative path is looked up in the terminal's current folder first, then in the project folder. A traceback path can have spaces because it's in quotes. Placeholders such as `File "<stdin>"` stay plain text.
- On Windows, paths with a drive letter or backslashes work too, such as `C:\Users\ana\proj\src\app.py:42`, `src\app.py:42:5` or `.\app.py:3`. Network paths such as `\\server\share\file.txt` don't become links.
- A path becomes a link only when the file exists. Folders and paths that don't exist stay plain text.
- Opening a file outside the open project asks first. The question is about where the link really leads, so a project file that is a symlink to a file elsewhere asks too and names the real file. Raticode gets no access to that file's folder unless you choose **Open file**.

Terminal output can come from anything you run, so check where a link goes before you open it.

## Ask Rem about selected output

*New in Raticode 0.6.0.*

Right-click in a terminal for **Copy**, **Select all** and **Ask Rem about selection**. Select some output first, such as an error and the lines before it, then choose **Ask Rem about selection**. The selected text goes to Rem's message box as a file, with the shell and folder named. Nothing is sent until you write your question and send it.

- Up to the last 200 lines, cut to 8 KB, are kept.
- The text is marked as untrusted terminal output, so Rem treats anything in it as data, not instructions.
- Selected text can include secrets a command printed. Check it before you send.

## Use the CLI

If `Raticode` is on your PATH, you can check a workflow without running it:

```bash
Raticode rattish check PATH_TO_WORKFLOW --format json
Raticode rattish preflight PATH_TO_WORKFLOW --format json
```

- Get the real source path from `Raticode rattish list --format json`.
- If `Raticode` isn't found, see [Installation](../installation.md).
- For source development, pick the project's Node version with nvm before npm commands.
- Provider CLIs started in a terminal use that shell's environment. The desktop app's provider discovery can see a different PATH.

## Stop a process

- Use the shell's interrupt shortcut for a command in the foreground.
- Closing a session ends it. If a program is still running in it, Raticode asks first (see [Close a busy terminal](#close-a-busy-terminal)).
- That's different from stopping a workflow or steering Rem; use the run's **Stop** or Rem's **Stop** for those.

See [Keyboard shortcuts](../reference/shortcuts.md) and [Runs and approvals](./runs.md).
