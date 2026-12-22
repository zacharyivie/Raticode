const fs = require("node:fs/promises");
const path = require("node:path");
const os = require("node:os");

async function unixTerminalShell({ choice = "system", env = process.env, platform = process.platform, userShell, directory }) {
  if (!["system", "bash", "zsh"].includes(choice)) throw new Error("Choose the system shell, bash, or zsh.");
  if (!userShell) { try { userShell = os.userInfo().shell; } catch { /* Use the environment/default below. */ } }
  const command = choice === "system" ? userShell || env.SHELL || (platform === "darwin" ? "/bin/zsh" : "/bin/bash") : `/bin/${choice}`;
  if (!path.isAbsolute(command)) throw new Error("The login shell must be an absolute path.");
  const label = path.basename(command);
  if (label !== "zsh") return { command, label, args: ["-il"] };
  const dotdir = path.join(directory, "zsh");
  await fs.mkdir(dotdir, { recursive: true, mode: 0o700 });
  // Forward startup files to the user's real ZDOTDIR. The final rcfile restores
  // it before registering a precmd hook, preserving aliases and prompt hooks.
  const startup = name => `if [ -f "$RATICODE_USER_ZDOTDIR/${name}" ]; then source "$RATICODE_USER_ZDOTDIR/${name}"; fi\n`;
  await fs.writeFile(path.join(dotdir, ".zshenv"), [
    'ZDOTDIR="$RATICODE_USER_ZDOTDIR"', startup(".zshenv"),
    'RATICODE_USER_ZDOTDIR="${ZDOTDIR:-$HOME}"', 'ZDOTDIR="$RATICODE_INTEGRATION_ZDOTDIR"', "",
  ].join("\n"), { mode: 0o600 });
  await fs.writeFile(path.join(dotdir, ".zprofile"), [
    'ZDOTDIR="$RATICODE_USER_ZDOTDIR"', startup(".zprofile"),
    'RATICODE_USER_ZDOTDIR="${ZDOTDIR:-$HOME}"', 'ZDOTDIR="$RATICODE_INTEGRATION_ZDOTDIR"', "",
  ].join("\n"), { mode: 0o600 });
  await fs.writeFile(path.join(dotdir, ".zshrc"), [
    'ZDOTDIR="$RATICODE_USER_ZDOTDIR"', startup(".zshrc"),
    "__raticode_report_cwd() { printf '\\033]633;P;Cwd=%s\\007' \"$PWD\"; }",
    'typeset -ga precmd_functions', 'precmd_functions+=(__raticode_report_cwd)', "",
  ].join("\n"), { mode: 0o600 });
  return { command, label, args: ["-il"], env: {
    ZDOTDIR: dotdir, RATICODE_USER_ZDOTDIR: env.ZDOTDIR || os.homedir(), RATICODE_INTEGRATION_ZDOTDIR: dotdir,
  } };
}

// The program a terminal's shell runs in the foreground, by the name node-pty gives the
// foreground process (its command line's first word on Linux, its command name on macOS),
// or "" while the shell itself waits at its prompt or the name can't be read. On Windows
// node-pty's `process` is only the terminal name the shell was started with, never the
// running program, so every terminal reads as idle there.
function terminalProgram(terminal, shellCommand, platform = process.platform) {
  if (platform === "win32") return "";
  let title;
  try { title = String(terminal?.process ?? ""); } catch { return ""; }
  const program = programName(title);
  return program && program !== programName(shellCommand) ? program : "";
}

// "/usr/bin/node" and a title such as "npm run dev" both name their first word's file;
// a login shell's leading "-" isn't part of the name.
function programName(title) {
  const first = String(title ?? "").trim().split(/\s+/)[0] || "";
  return path.posix.basename(first).replace(/^-/, "");
}

// The owner window's terminals that are running something other than their shell, each
// with that program's name: [{ id, program }].
function busyTerminals(sessions, ownerId, platform = process.platform) {
  const busy = [];
  for (const session of sessions.values()) {
    if (session.ownerId !== ownerId) continue;
    const program = terminalProgram(session.terminal, session.shellCommand, platform);
    if (program) busy.push({ id: session.id, program });
  }
  return busy;
}

module.exports = { busyTerminals, unixTerminalShell };
