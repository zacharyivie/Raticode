// A project inside a folder that was approved earlier, such as the home folder, keeps
// its own grant when the desktop lists it. Listings used to carry the earlier parent's
// grant, which the backend never received, so Rem dropped the project with "Bundle path
// is outside the approved Raticode desktop roots".
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const fsp = fs.promises;
const os = require("node:os");
const path = require("node:path");
const vm = require("node:vm");
const { createIpcSecurity } = require("../security.cjs");

const mainSource = fs.readFileSync(path.join(__dirname, "../main.js"), "utf8");
const preloadSource = fs.readFileSync(path.join(__dirname, "../preload.cjs"), "utf8");

function mainFunction(name, context) {
  const start = mainSource.search(new RegExp(`^(?:async )?function ${name}\\(`, "m"));
  assert.ok(start >= 0, name);
  const remainder = mainSource.slice(start);
  const end = remainder.search(/\n(?:async )?function /);
  return vm.runInNewContext(`(${remainder.slice(0, end < 0 ? undefined : end).trim()}\n)`, context);
}

// The preload's grant memory: every desktop answer's path and grant, and the lookup
// pathGrantForApi uses for what it sends to the backend.
function preloadGrants() {
  const start = preloadSource.indexOf("function rememberPathGrant(");
  const end = preloadSource.indexOf("async function invokeDesktop", start);
  assert.ok(start >= 0 && end > start);
  return vm.runInNewContext(`${preloadSource.slice(start, end)}; ({ rememberPathGrant, grantForPath })`, {
    process: { platform: process.platform },
    pathGrants: new Map(),
  });
}

async function folders(t) {
  const base = await fsp.realpath(await fsp.mkdtemp(path.join(os.tmpdir(), "raticode-nested-grants-")));
  t.after(() => fsp.rm(base, { recursive: true, force: true }));
  const home = path.join(base, "home");
  const project = path.join(home, "Downloads", "Zackup", "ClaudeAutomation");
  const elsewhere = path.join(base, "elsewhere");
  const data = path.join(base, "data");
  for (const folder of [project, elsewhere, data]) await fsp.mkdir(folder, { recursive: true });
  await fsp.writeFile(path.join(project, "README.md"), "# project\n");
  await fsp.writeFile(path.join(elsewhere, "secret.txt"), "not approved\n");
  await fsp.writeFile(path.join(home, "notes.txt"), "home\n");
  return { home, project, elsewhere, data };
}

test("a project inside an earlier approved parent keeps its own registered grant after a listing", async (t) => {
  const { home, project, data } = await folders(t);
  // Trusted folders come back in the order they were first approved: the home folder
  // before the project inside it.
  const security = createIpcSecurity({ getDataDir: () => data, trustedRoots: [home, project] });
  const backend = new Set();
  const grantPath = mainFunction("grantPath", {
    getIpcSecurity: () => security,
    registerBackendPathGrant: async handle => { backend.add(handle.grantId); },
  });
  const pathHandle = mainFunction("pathHandle", { getIpcSecurity: () => security });
  const preload = preloadGrants();

  // Rem's window context trusts each open project, which registers it with the backend.
  const trusted = preload.rememberPathGrant(await grantPath(null, { targetPath: project }));
  assert.equal(trusted.path, project);
  assert.ok(backend.has(trusted.grantId));
  // Then the file tree lists the project, and a file in it is opened.
  preload.rememberPathGrant({ ...pathHandle(project), directory: project, entries: [{ ...pathHandle(path.join(project, "README.md")), name: "README.md" }] });

  // What the window sends to the backend for the project is the grant it registered.
  const sent = preload.grantForPath(project);
  assert.equal(sent, trusted.grantId);
  assert.ok(backend.has(sent), "the project's grant reached the backend");
  assert.equal(security.grantForPath(project), trusted.grantId);
  assert.equal(security.grantForPath(path.join(project, "README.md")), trusted.grantId);
  assert.equal(security.resolveAllowedPath(path.join(project, "README.md"), { grantId: sent, mustExist: true }), path.join(project, "README.md"));
});

test("the innermost grant still refuses paths outside it", async (t) => {
  const { home, project, elsewhere, data } = await folders(t);
  const security = createIpcSecurity({ getDataDir: () => data, trustedRoots: [home, project] });
  const projectGrant = security.grantForPath(project);
  const homeGrant = security.grantForPath(path.join(home, "notes.txt"));
  assert.ok(projectGrant && homeGrant && projectGrant !== homeGrant);
  // A home file outside the project keeps the home folder's grant, never the project's.
  assert.throws(() => security.resolveAllowedPath(path.join(home, "notes.txt"), { grantId: projectGrant, mustExist: true }), /outside the approved Raticode desktop roots/);
  // A folder nobody approved gets no grant, and the project's grant doesn't reach it.
  assert.equal(security.grantForPath(path.join(elsewhere, "secret.txt")), "");
  assert.throws(() => security.resolveAllowedPath(path.join(elsewhere, "secret.txt"), { grantId: projectGrant, mustExist: true }), /outside the approved Raticode desktop roots/);
  assert.throws(() => security.resolveAllowedPath(path.join(project, "..", "..", "..", "..", "elsewhere", "secret.txt"), { grantId: projectGrant, mustExist: true }), /outside the approved Raticode desktop roots/);
});
