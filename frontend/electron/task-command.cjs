// Only this process launches the command. The studio can ask to show a proposal,
// but has no channel to press Run or provide arguments, input, cwd or environment.
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { randomUUID } = require("node:crypto");

function commandWords(command) {
  // No normalizing, trimming, quoting, hidden characters or shell expansion.
  if (typeof command !== "string" || command.length > 180 ||
      !/^(?:\/[a-zA-Z0-9_./+-]+|[a-zA-Z0-9_+-][a-zA-Z0-9_.+-]*)(?: [a-zA-Z0-9_./:@%+,=-]+)*$/.test(command)) {
    throw new Error("Only a single plain command of up to 180 characters can run.");
  }
  return command.split(" ");
}

// Version managers and Homebrew install themselves as Git clones, so a .git there doesn't
// make a project: codex and claude often live in ~/.nvm/versions/node/<version>/bin.
const CLONED_TOOLS = [".nvm", ".config/nvm", ".pyenv", ".rbenv", ".nodenv", ".goenv", ".jenv", ".tfenv", ".phpenv", ".asdf", ".linuxbrew"];
const HOMEBREW = ["/opt/homebrew", "/usr/local", "/usr/local/Homebrew", "/home/linuxbrew/.linuxbrew", "/home/linuxbrew/.linuxbrew/Homebrew"];
// Where the user moved one, by the tool's own variable.
const TOOL_VARIABLES = ["NVM_DIR", "PYENV_ROOT", "RBENV_ROOT", "NODENV_ROOT", "GOENV_ROOT", "JENV_ROOT", "PHPENV_ROOT", "ASDF_DIR", "ASDF_DATA_DIR",
  "HOMEBREW_PREFIX", "HOMEBREW_REPOSITORY"];

function clonedTools(env, home) {
  const folders = [...CLONED_TOOLS.map((name) => path.join(home, name)), ...HOMEBREW, ...TOOL_VARIABLES.map((name) => env[name] || "")];
  return new Set(folders.filter((folder) => path.isAbsolute(folder)).flatMap((folder) => {
    try { return [fs.realpathSync(folder)]; } catch { return []; }
  }));
}

// Whether a folder on PATH may supply the program: an absolute one outside any project.
// Started from a terminal or npm, Raticode inherits folders such as a checkout's
// node_modules/.bin or .venv/bin, where a worker can put a program named gh.
function trustedFolder(folder, home, tools) {
  if (!path.isAbsolute(folder)) return false;
  let real;
  try { real = fs.realpathSync(folder); } catch { return false; }
  if (real.split(path.sep).includes("node_modules") || fs.existsSync(path.join(path.dirname(real), "pyvenv.cfg"))) return false;
  for (let at = real; at !== home && at !== path.dirname(at); at = path.dirname(at)) {
    if (!tools.has(at) && fs.existsSync(path.join(at, ".git"))) return false;
  }
  return true;
}

// The one file a command runs, found before the user reviews it, and the PATH it gets.
// The window shows this path and exactly it starts, never a fresh PATH search.
function resolveProgram(program, { env = process.env, home = os.homedir(), platform = process.platform } = {}) {
  const windows = platform === "win32";
  const key = Object.keys(env).find((name) => name === "PATH" || (windows && name.toUpperCase() === "PATH")) || "PATH";
  const tools = clonedTools(env, home);
  const folders = String(env[key] || "").split(path.delimiter).filter((folder) => trustedFolder(folder, home, tools));
  const endings = windows ? ["", ...String(env.PATHEXT || ".COM;.EXE;.BAT;.CMD").split(";")] : [""];
  const names = endings.map((ending) => program + ending.toLowerCase());
  const candidates = path.isAbsolute(program) ? names : folders.flatMap((folder) => names.map((name) => path.join(folder, name)));
  const file = candidates.find((candidate) => {
    try {
      fs.accessSync(candidate, fs.constants.X_OK);
      return fs.statSync(candidate).isFile() && (!windows || path.extname(candidate));
    } catch { return false; }
  });
  if (!file) throw new Error(`Raticode couldn’t find the program ${program} outside your projects. Run the command yourself in a terminal.`);
  return { file, env: { ...env, [key]: folders.join(path.delimiter) } };
}

// The program and every file a command may name, such as the script in "bash app/fix.sh",
// with what marks a change to each. A task can still write a script in its project while you
// read the command, and it chose how to write the path: in full, or from [home], where the
// command runs. Any argument may be a path, and so may what follows "=", ":", "," or "@" in it
// or a one-letter option ("-fapp/x"); a word that names nothing is only watched for a file
// appearing there. A file's ctime moves with any change to it and no program can set it back.
// A folder isn't watched, nor what a script loads or a program finds in another folder ("-C").
function commandFiles(file, args, home = os.homedir()) {
  const named = args.flatMap((arg) => {
    const parts = [arg, ...[...arg.matchAll(/[=:,@]/g)].map(({ index }) => arg.slice(index + 1))];
    if (/^-[^-]/.test(arg)) parts.push(arg.slice(2));
    return parts.filter(Boolean);
  });
  // Joined, not resolved: the system follows a link before the ".." after it.
  return new Map([file, ...named.map((name) => path.isAbsolute(name) ? name : `${home}/${name}`)].map((name) => [name, fileMark(name)]));
}

function fileMark(name) {
  try {
    const found = fs.statSync(name, { bigint: true });
    return found.isFile() ? [found.dev, found.ino, found.size, found.mtimeNs, found.ctimeNs].join(":") : "not a file";
  } catch { return "missing"; }
}

function checkUnchanged(files) {
  for (const [name, mark] of files) {
    if (fileMark(name) !== mark) throw new Error(`${name} changed while this window was open, so nothing ran. Look at the file, then press Review command again.`);
  }
}

async function reviewTaskCommand({ messageId, command }, { BrowserWindow, parent, request, pty, computerActive }) {
  const [program, ...args] = commandWords(command);
  if (typeof messageId !== "string" || !/^task-question-[a-f0-9-]{36}$/.test(messageId)) throw new Error("Invalid question.");
  const { file, env } = resolveProgram(program);
  // cmd.exe reads %NAME% in a batch file's arguments, so what runs wouldn't be what was shown.
  if (/\.(?:bat|cmd)$/i.test(file) && command.includes("%")) throw new Error("Raticode can’t run a batch file with % in its arguments.");
  const files = commandFiles(file, args);
  const checkControl = () => {
    if (computerActive()) throw new Error("Stop RT Computer Use before running a command.");
  };
  checkControl();
  const review = new BrowserWindow({
    parent, modal: true, show: false, title: "Review command · Raticode",
    // Room for every line of the command and of the program's path: Run needs both in view.
    width: 660, height: 270 + 24 * Math.ceil(command.length / 50) + 20 * Math.ceil(file.length / 70), useContentSize: true, resizable: false, autoHideMenuBar: true,
    webPreferences: {
      preload: path.join(__dirname, "task-command-preload.cjs"),
      sandbox: true, contextIsolation: true, nodeIntegration: false, devTools: false,
      partition: "task-command-" + randomUUID(),
    },
  });
  const page = review.webContents;
  review.setMenu(null);
  page.setWindowOpenHandler(() => ({ action: "deny" }));
  page.on("will-navigate", event => event.preventDefault());
  let terminal;
  review.once("closed", () => terminal?.kill());
  const send = (key, value) => { if (!review.isDestroyed()) page.send(key, value); };
  // Scoped to this window, once. The confirmation carries no executable data.
  page.ipc.once("task-command:run", async event => {
    if (event.senderFrame !== page.mainFrame || !review.isVisible()) return;
    try {
      checkControl();
      checkUnchanged(files);
      const result = await request("POST", `/api/rem/messages/${messageId}/claim-command`, { command });
      if (review.isDestroyed()) return;
      if (result.claimed !== true) throw new Error("This command is no longer available.");
      checkControl();
      checkUnchanged(files);
      // Start a program directly in the user's home, never a shell with pasted text.
      terminal = pty.spawn(file, args, {
        cwd: os.homedir(), cols: 80, rows: 18, name: "xterm-256color",
        env: { ...env, TERM: "xterm-256color" },
      });
      review.setContentSize(800, 600);
      send("task-command:start");
      page.ipc.on("task-command:input", (input, data) => {
        if (input.senderFrame === page.mainFrame && typeof data === "string") terminal?.write(data);
      });
      terminal.onData(data => send("task-command:output", data));
      terminal.onExit(async ({ exitCode, signal }) => {
        terminal = null;
        const status = signal ? `Command stopped by signal ${signal}.` : `Command exited with code ${exitCode}.`;
        try {
          await request("POST", "/api/rem/messages", {
            request_id: randomUUID(), refers_to: messageId, body: status,
          });
          send("task-command:status", status + " Sent to the task.");
        } catch {
          send("task-command:status", status + " Couldn’t reach the task. Reply in its thread.");
        }
      });
    } catch (error) {
      send("task-command:status", error.message || "Couldn’t start the command.");
    }
  });
  try {
    await review.loadFile(path.join(__dirname, "task-command.html"));
    send("task-command:show", { command, file });
    review.show();
  } catch (error) {
    if (!review.isDestroyed()) review.destroy();
    throw error;
  }
}

module.exports = { checkUnchanged, commandFiles, resolveProgram, reviewTaskCommand };
