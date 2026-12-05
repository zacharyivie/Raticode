// Checks that frontend/node_modules holds what package-lock.json asks for, before
// `npm run dev` (and so `npm run electron:dev`) starts Vite.
//
// A pull that adds a package (such as @xterm/addon-search for the terminal's find bar)
// changes package.json and package-lock.json, but not the folder npm installed earlier.
// Vite then fails on the first import of the new package, and the app shows "Failed to
// resolve import" in the middle of a screen. This stops first and says to run npm ci.
//
// Only top-level packages are checked: a missing or wrong-version top-level package is
// what a skipped install leaves. Optional packages (other platforms' builds) and packages
// that are only there as another package's peer (left out under legacy-peer-deps) may be
// absent; when they are installed, their version still has to match.
const fs = require("node:fs");
const path = require("node:path");

const FRONTEND = path.join(__dirname, "..");

function readJson(file) {
  return JSON.parse(fs.readFileSync(file, "utf8"));
}

// Top-level lock entries, such as "node_modules/@xterm/addon-search", as [name, entry].
function topLevelPackages(lock) {
  const packages = lock.packages || {};
  return Object.entries(packages)
    .filter(([key]) => key.startsWith("node_modules/") && !key.slice("node_modules/".length).includes("/node_modules/"))
    .map(([key, entry]) => [key.slice("node_modules/".length), entry]);
}

// Each package the lockfile lists that node_modules lacks or holds at another version.
function stalePackages(frontend = FRONTEND) {
  const lock = readJson(path.join(frontend, "package-lock.json"));
  const stale = [];
  for (const [name, entry] of topLevelPackages(lock)) {
    if (entry.link) continue;
    let installed = null;
    try {
      installed = readJson(path.join(frontend, "node_modules", name, "package.json")).version || null;
    } catch (error) {
      if (error.code !== "ENOENT" && error.code !== "ENOTDIR") throw error;
    }
    if (installed === null) {
      if (!entry.optional && !entry.peer) stale.push({ name, wanted: entry.version, installed: null });
    } else if (entry.version && installed !== entry.version) {
      stale.push({ name, wanted: entry.version, installed });
    }
  }
  return stale;
}

function message(stale, frontend = FRONTEND) {
  const shown = stale.slice(0, 10).map(({ name, wanted, installed }) =>
    installed === null ? `  ${name}@${wanted} is not installed` : `  ${name} is ${installed}, package-lock.json wants ${wanted}`,
  );
  if (stale.length > shown.length) shown.push(`  and ${stale.length - shown.length} more`);
  return [
    `The installed npm packages in ${path.join(frontend, "node_modules")} don't match package-lock.json:`,
    ...shown,
    `Run npm ci --include=dev in ${frontend}, then start again.`,
  ].join("\n");
}

function main() {
  if (!fs.existsSync(path.join(FRONTEND, "node_modules"))) {
    console.error(`${path.join(FRONTEND, "node_modules")} is missing. Run npm ci --include=dev in ${FRONTEND}, then start again.`);
    return 1;
  }
  const stale = stalePackages();
  if (!stale.length) return 0;
  console.error(message(stale));
  return 1;
}

if (require.main === module) process.exitCode = main();

module.exports = { message, stalePackages, topLevelPackages };
