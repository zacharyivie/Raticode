// Resolve an app by its installed desktop entry. A model cannot supply an
// executable, arguments, a file path or a URL to the launcher.
const os = require("node:os");
const path = require("node:path");
const { spawn } = require("node:child_process");
const { createOpenWith, desktopExecArgv } = require("./open-with.cjs");

const normal = text => String(text || "").trim().toLowerCase().replace(/\.desktop$/, "");

function matchesApp(window, app) {
  const names = [window.app, window.appInstance, window.desktopFile].map(normal).filter(Boolean);
  return [app.id, app.name, app.startupClass].some(value => names.includes(normal(value)));
}

// Some apps keep the launcher's output descriptors open until they quit.
// Wait for gio's exit without holding a pipe into the newly launched app.
function launchDesktopEntry(command, args, options) {
  return new Promise((resolve, reject) => {
    const child = spawn(command, args, { ...options, stdio: "ignore" });
    child.once("error", reject);
    child.once("exit", code => code === 0 ? resolve() : reject(new Error("App launch failed.")));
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

function computerApps({ env = process.env, home = os.homedir(), run = launchDesktopEntry, fileSystem } = {}) {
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

  return { find, launch };
}

module.exports = { computerApps, matchesApp };
