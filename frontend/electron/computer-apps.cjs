// Resolve an app by its installed desktop entry. A model cannot supply an
// executable, arguments, a file path or a URL to the launcher.
const os = require("node:os");
const path = require("node:path");
const { execFile, spawn } = require("node:child_process");
const { createOpenWith, desktopExecArgv } = require("./open-with.cjs");

const normal = text => String(text || "").trim().toLowerCase().replace(/\.desktop$/, "");

function matchesApp(window, app) {
  const names = [window.app, window.appInstance, window.desktopFile].map(normal).filter(Boolean);
  return [app.id, app.name, app.startupClass].some(value => names.includes(normal(value)));
}

// The installed apps an instruction names, at most MAX_NAMED: by their whole name, or by one
// of its words that few installed apps share, such as "Bitwig" for Bitwig Studio. "Open the
// editor" names no app when many are called an editor.
const MAX_NAMED = 5;
const FEW_APPS = 3;
const nameWords = text => normal(text).split(/[^\p{L}\p{N}]+/u).filter(Boolean);

function appsNamedIn(apps, text) {
  const words = nameWords(text);
  const spoken = ` ${words.join(" ")} `;
  const said = new Set(words.filter(word => word.length >= 5));
  const whole = [];
  const sharing = new Map();
  for (const app of apps) {
    const name = nameWords(app.name);
    if (name.join("").length >= 3 && spoken.includes(` ${name.join(" ")} `)) whole.push(app);
    for (const word of new Set(name)) if (said.has(word)) sharing.set(word, [...(sharing.get(word) || []), app]);
  }
  const few = Array.from(sharing.values()).filter(found => found.length <= FEW_APPS).flat();
  return Array.from(new Set([...whole, ...few])).slice(0, MAX_NAMED);
}

// Some apps keep the launcher's output descriptors open until they quit.
// Wait for gio's exit without holding a pipe into the newly launched app.
function launchDesktopEntry(command, args, options) {
  return new Promise((resolve, reject) => {
    const child = spawn(command, args, { ...options, stdio: "ignore" });
    child.once("error", reject);
    child.once("exit", code => code === 0 || options.anyExit ? resolve() : reject(new Error("App launch failed.")));
  });
}

// Shells and script interpreters: a desktop entry that starts one runs a command its
// name doesn't show.
const SHELLS = /^(?:sh|bash|dash|zsh|fish|ksh|mksh|csh|tcsh|busybox|nu|xonsh|python[0-9.]*|pypy[0-9.]*|perl[0-9.]*|ruby[0-9.]*|node|nodejs|deno|bun|lua[0-9.]*|php[0-9.]*|tclsh|wish|osascript|pwsh|powershell)$/i;

// The program a desktop entry's Exec starts, past an ``env`` and its settings.
function launchedProgram(argv) {
  let index = 0;
  if (path.basename(argv[0] || "") === "env") {
    index = 1;
    while (index < argv.length && (argv[index].startsWith("-") || argv[index].includes("="))) index += 1;
  }
  return path.basename(argv[index] || "");
}

// Windows: the Start menu's apps, as Get-StartApps lists them (a name and an app ID, which
// is a Store app's ID, an app's own ID or a program's path). The controller reads the
// list without waiting, so it comes from a copy refreshed in the background, at most
// once a minute. Launching goes through shell:AppsFolder, as the Start menu does.
const START_APPS_MS = 60_000;
const START_APPS = "[Console]::OutputEncoding = [Text.Encoding]::UTF8; Get-StartApps | Select-Object Name, AppID | ConvertTo-Json -Compress";

function listStartApps({ env = process.env, run = execFile } = {}) {
  const shell = path.win32.join(env.SystemRoot || "C:\\Windows", "System32", "WindowsPowerShell", "v1.0", "powershell.exe");
  return new Promise((resolve) => {
    run(shell, ["-NoProfile", "-NonInteractive", "-Command", START_APPS], { windowsHide: true, timeout: 20_000, maxBuffer: 8 * 1024 * 1024 },
      (error, stdout) => {
        if (error) return resolve(null);
        try {
          const parsed = JSON.parse(String(stdout || "[]"));
          resolve((Array.isArray(parsed) ? parsed : [parsed]).filter((app) => typeof app?.Name === "string" && typeof app?.AppID === "string"));
        } catch { resolve(null); }
      });
  });
}

function windowsApps({ list = listStartApps, launcher = launchDesktopEntry, env = process.env, now = Date.now } = {}) {
  let apps = [];
  let loadedAt = -Infinity;
  let loading = null;
  function refresh() {
    if (loading || now() - loadedAt < START_APPS_MS) return loading;
    loading = Promise.resolve(list({ env })).then((found) => {
      if (found) {
        apps = found.map((app) => {
          // A program's path ends in its file; an app ID doesn't name one.
          const program = /\.exe$/i.test(app.AppID) ? path.win32.basename(app.AppID).replace(/\.exe$/i, "") : "";
          return {
            id: app.AppID, name: app.Name, startupClass: program, program, file: app.AppID, exec: app.AppID,
            shellLaunch: SHELLS.test(program),
          };
        });
        loadedAt = now();
      }
    }).finally(() => { loading = null; });
    return loading;
  }
  refresh();
  function find(query, exact = false) {
    refresh();
    const name = normal(query);
    if (!name || name.length > 160) return [];
    const matches = apps.filter((app) => [app.name, app.id, app.startupClass].map(normal)
      .some((key) => key && (exact ? key === name : key.includes(name))));
    const byId = matches.filter((app) => normal(app.id) === name);
    return exact && byId.length ? byId : matches.sort((a, b) => Number(normal(b.name) === name) - Number(normal(a.name) === name));
  }
  async function launch(app, active) {
    const [latest] = find(app.id, true);
    if (!latest || latest.id !== app.id || latest.name !== app.name) throw new Error("The installed application changed. Check the app list again.");
    if (!active()) return false;
    // Explorer exits with 1 even when the app starts, so only a failure to run it counts.
    const explorer = path.win32.join(env.SystemRoot || "C:\\Windows", "explorer.exe");
    await launcher(explorer, [`shell:AppsFolder\\${latest.id}`], { cwd: os.homedir(), timeout: 10000, anyExit: true });
    return true;
  }
  function named(text) {
    refresh();
    return appsNamedIn(apps, text);
  }
  return { find, named, launch, refresh };
}

function computerApps({ env = process.env, home = os.homedir(), run = launchDesktopEntry, fileSystem, platform = process.platform } = {}) {
  if (platform === "win32") return windowsApps({ env, launcher: run });
  // Developer profiles can redirect XDG_DATA_HOME. Keep the user's own
  // shortcuts and both kinds of Flatpak exports in the search path.
  const share = path.join(home, ".local/share");
  const roots = [share, ...(env.XDG_DATA_DIRS || "/usr/local/share:/usr/share").split(":"),
    path.join(share, "flatpak/exports/share"), "/var/lib/flatpak/exports/share", "/var/lib/snapd/desktop"];
  const { desktopEntries } = createOpenWith({
    homedir: home, fileSystem, env: { ...env, XDG_DATA_DIRS: roots.filter(dir => path.isAbsolute(dir)).join(":") },
  });

  function find(query, exact = false) {
    const name = normal(query);
    if (!name || name.includes("/") || name.length > 160) return [];
    const matches = [];
    for (const [id, entry] of desktopEntries()) {
      const names = [entry.name, id, entry.startupClass].map(normal);
      if (!names.some(key => exact ? key === name : key.includes(name))) continue;
      const program = launchedProgram(desktopExecArgv(entry.exec, ""));
      matches.push({ ...entry, id, program, shellLaunch: SHELLS.test(program) });
    }
    const byId = matches.filter(app => normal(app.id) === name);
    return exact && byId.length ? byId : matches.sort((a, b) => Number(normal(b.name) === name) - Number(normal(a.name) === name));
  }

  async function launch(app, active) {
    const [latest] = find(app.id, true);
    if (!latest || latest.file !== app.file || latest.exec !== app.exec || latest.name !== app.name) {
      throw new Error("The installed application changed. Check the app list again.");
    }
    // Launch as the desktop user, outside Raticode's private data folders.
    const allowed = /^(?:HOME|USER|LOGNAME|SHELL|PATH|DISPLAY|XAUTHORITY|WAYLAND_DISPLAY|DBUS_SESSION_BUS_ADDRESS|XDG_(?:RUNTIME_DIR|SESSION_TYPE|CURRENT_DESKTOP|DATA_DIRS|SESSION_DESKTOP)|LANG|LC_\w+|TZ)$/;
    const desktop = Object.fromEntries(Object.entries(env).filter(([key]) => allowed.test(key)));
    if (!active()) return false;
    await run("/usr/bin/gio", ["launch", latest.file], { env: desktop, cwd: home, timeout: 10000 });
    return true;
  }

  const named = text => appsNamedIn(Array.from(desktopEntries(), ([id, entry]) => ({ id, name: entry.name })), text);

  return { find, named, launch };
}

module.exports = { appsNamedIn, computerApps, matchesApp, windowsApps };
