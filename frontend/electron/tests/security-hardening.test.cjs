require("./test-tmp.cjs");
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const fsp = fs.promises;
const os = require("node:os");
const path = require("node:path");
const vm = require("node:vm");
const { pathToFileURL } = require("node:url");
const { createIpcSecurity, isPathInside } = require("../security.cjs");
const { inspectPath } = require("../path-info.cjs");
const safeFiles = require("../safe-files.cjs");
const { writeFileAtomicSync } = require("../atomic-file.cjs");
const policy = require("../studio-policy.cjs");
const corpus = require("../../../tests/fixtures/path-containment.json");
const mainSource = fs.readFileSync(path.join(__dirname, "../main.js"), "utf8");

function mainFunction(name, context) {
  if (name !== "resolveWorkflowSource" && context.resolveExactPath) {
    context.resolveWorkflowSource = mainFunction("resolveWorkflowSource", {
      resolveExactPath: context.resolveExactPath,
      migrateSource: require("../rattish-migration.cjs").migrateSource,
    });
  }
  const start = mainSource.search(new RegExp(`^(?:async )?function ${name}\\(`, "m"));
  assert.ok(start >= 0);
  const remainder = mainSource.slice(start);
  const end = remainder.search(/\n(?:async )?function /);
  return vm.runInNewContext(`(${remainder.slice(0, end < 0 ? undefined : end).trim()}\n)`, context);
}

async function fixture(t) {
  const base = await fsp.mkdtemp(path.join(os.tmpdir(), "raticode-security-"));
  // A backend a test started can still be writing under base while it exits.
  t.after(() => fsp.rm(base, { recursive: true, force: true, maxRetries: 10, retryDelay: 100 }));
  const inside = path.join(base, "inside");
  const outside = path.join(base, "outside");
  await fsp.mkdir(inside);
  await fsp.mkdir(outside);
  return { base, inside, outside, security: createIpcSecurity({ getDataDir: () => inside }) };
}

test("listing 100 worktrees never registers backend grants", async () => {
  const worktrees = Array.from({ length: 100 }, (_, i) => ({ path: `/project/tree-${i}` }));
  const list = mainFunction("gitWorktrees", {
    resolveGitProjectDirectory: async () => "/project",
    readGitWorktrees: async () => ({ active: true, worktrees }),
    entryPathHandle: target => ({ path: target, grantId: "existing-agent-grant" }),
    getIpcSecurity: () => ({ isUserGrant: () => false }),
    registerBackendPathGrant: () => assert.fail("Enumeration must not contact the backend"),
  });
  for (let i = 0; i < 3; i++) {
    const result = await list(null, { projectRoot: "/project" });
    assert.equal(result.worktrees.length, 100);
    assert.equal(result.worktrees[99].grantId, "existing-agent-grant");
  }
});

test("Git watches require folder access and report only change categories to their window", async (t) => {
  const { outside, security } = await fixture(t);
  const sent = [];
  let invalidated = 0;
  let watched;
  const sender = { id: 7, isDestroyed: () => false, send: (channel, payload) => sent.push({ channel, payload }) };
  const context = {
    resolveGitProjectDirectory: async options => security.resolveAllowedPath(options.projectRoot, { grantId: options.grantId, mustExist: true }),
    invalidateGitReads: () => { invalidated += 1; },
    gitWatcher: { watch: async (projectRoot, options) => { watched = { projectRoot, ...options }; return { watchId: "git-watch-1", mode: "watch" }; } },
  };
  const watch = mainFunction("gitWatch", context);
  await assert.rejects(watch({ sender }, { projectRoot: outside }), /outside/);
  assert.equal(watched, undefined);
  const { grantId } = security.trustPath(outside);
  const plain = async (value) => JSON.parse(JSON.stringify(await value));
  assert.deepEqual(await plain(watch({ sender }, { projectRoot: outside, grantId })), { active: true, watchId: "git-watch-1", mode: "watch" });
  assert.equal(watched.ownerId, 7);
  watched.onChange(["index"], "git-watch-1");
  assert.equal(invalidated, 0);
  watched.onChange(["refs", "worktrees"], "git-watch-1");
  assert.equal(invalidated, 1);
  assert.deepEqual(JSON.parse(JSON.stringify(sent)), [
    { channel: "gofer:git-changed", payload: { watchId: "git-watch-1", kinds: ["index"] } },
    { channel: "gofer:git-changed", payload: { watchId: "git-watch-1", kinds: ["refs", "worktrees"] } },
  ]);
  context.gitWatcher.watch = async () => { throw new Error("Not a Git repository"); };
  assert.deepEqual(await plain(watch({ sender }, { projectRoot: outside, grantId })), { active: false });
});

for (const entry of corpus.cases) {
  test(`shared containment: ${entry.name}`, async (t) => {
    const { base, security } = await fixture(t);
    for (const directory of entry.directories || []) await fsp.mkdir(path.join(base, directory), { recursive: true });
    for (const file of entry.files || []) {
      await fsp.mkdir(path.dirname(path.join(base, file)), { recursive: true });
      await fsp.writeFile(path.join(base, file), "fixture");
    }
    for (const link of entry.links || []) {
      await fsp.mkdir(path.dirname(path.join(base, link.path)), { recursive: true });
      try { await fsp.symlink(path.join(base, link.target), path.join(base, link.path)); }
      catch (error) { if (process.platform === "win32" && error.code === "EPERM") return t.skip("Windows requires symlink privileges"); throw error; }
    }
    const check = () => security.resolveAllowedPath(path.join(base, entry.candidate), { mustExist: entry.must_exist });
    if (entry.allowed) assert.doesNotThrow(check);
    else assert.throws(check);
  });
}

test("copy rejects a descendant with two leading dots before creating directories", async (t) => {
  const { inside } = await fixture(t);
  const source = path.join(inside, "source");
  const destination = path.join(source, "..copy");
  await fsp.mkdir(source);
  let checks = 0;
  const authorize = () => {
    // Bound the regression if the self-copy guard fails and recursion begins.
    if (++checks > 40) throw new Error("Copy recursed into its destination");
  };
  await assert.rejects(safeFiles.copyPath(source, destination, {
    authorizeSource: authorize, authorizeDestination: authorize,
  }), /Cannot copy a directory into itself/);
  assert.equal(fs.existsSync(destination), false);
});

test("actual editor save rejects dangling and hard links without touching outside content", async (t) => {
  const { inside, outside, security } = await fixture(t);
  const save = mainFunction("writeTextFile", {
    resolveExactPath: security.resolveAllowedPath, safeFiles,
    pathHandle: (target) => ({ path: target }),
  });
  const link = path.join(inside, "draft.txt");
  const target = path.join(outside, "new.txt");
  await fsp.symlink(target, link);
  await assert.rejects(save(null, { targetPath: link, content: "escaped" }));
  assert.equal(fs.existsSync(target), false);
  await fsp.unlink(link);
  await fsp.writeFile(target, "original");
  await fsp.link(target, link);
  await assert.rejects(save(null, { targetPath: link, content: "escaped" }), /linked/);
  assert.equal(await fsp.readFile(target, "utf8"), "original");
  const ordinary = path.join(inside, "ordinary.txt");
  await save(null, { targetPath: ordinary, content: "long text" });
  await save(null, { targetPath: ordinary, content: "short" });
  assert.equal(await fsp.readFile(ordinary, "utf8"), "short");
});

test("parent replacement is rejected before a write and copy cannot install an escaping link", async (t) => {
  const { inside, outside, security } = await fixture(t);
  const parent = path.join(inside, "parent");
  await fsp.mkdir(parent);
  let checks = 0;
  const authorize = (target) => {
    const result = security.resolveAllowedPath(target);
    if (++checks === 3) {
      fs.renameSync(parent, path.join(inside, "moved"));
      fs.symlinkSync(outside, parent, "dir");
    }
    return result;
  };
  await assert.rejects(safeFiles.writeFile(path.join(parent, "new.txt"), "escaped", { authorize }));
  assert.equal(fs.existsSync(path.join(outside, "new.txt")), false);
  const source = path.join(inside, "source");
  await fsp.mkdir(source);
  await fsp.writeFile(path.join(outside, "secret"), "original");
  await fsp.symlink(path.join(outside, "secret"), path.join(source, "link"));
  await assert.rejects(safeFiles.copyPath(source, path.join(inside, "copy"), {
    authorizeSource: security.resolveAllowedPath,
    authorizeDestination: security.resolveAllowedPath,
  }));
  assert.equal(fs.existsSync(path.join(inside, "copy", "link")), false);
});

test("project selection accepts arbitrary roots and persists access without a picker", async (t) => {
  const { inside, outside, security } = await fixture(t);
  const registered = [];
  const common = { path, fs, getIpcSecurity: () => security,
    registerBackendPathGrant: async (handle) => registered.push(handle),
    restoreBackendTrustedRoots: async () => {},
  };
  const renew = mainFunction("grantPath", common);
  assert.equal((await renew(null, { targetPath: outside })).path, outside);
  const select = mainFunction("selectPath", {
    ...common, mainWindow: null, resolvePickerDefaultPath: () => inside,
    dialog: { showOpenDialog: async () => ({ canceled: false, filePaths: [outside] }) },
  });
  const handle = await select(null, { directoryOnly: true });
  assert.equal(handle.path, outside);
  assert.equal((await renew(null, { targetPath: outside })).grantId, handle.grantId);
  const reopened = createIpcSecurity({ getDataDir: () => inside, trustedRoots: [outside] });
  assert.equal(reopened.renewPath(outside).path, outside);
  const failRenew = mainFunction("grantPath", { ...common, registerBackendPathGrant: async () => { throw new Error("registration failed"); } });
  await assert.rejects(failRenew(null, { targetPath: outside }), /registration failed/);
  assert.equal((await renew(null, { targetPath: path.dirname(outside) })).path, path.dirname(outside));
});

test("native export picker grants the chosen parent and cancellation grants nothing", async (t) => {
  const { inside, outside, security } = await fixture(t);
  const file = path.join(outside, "export.zip");
  const select = mainFunction("selectPath", { path, fs, mainWindow: null, resolvePickerDefaultPath: () => inside, getIpcSecurity: () => security, dialog: { showSaveDialog: async () => ({ canceled: false, filePath: file }) } });
  const handle = await select(null, { save: true });
  assert.equal(handle.path, file);
  assert.equal(security.resolveAllowedPath(file, { grantId: handle.grantId, mustExist: false }), file);
  assert.equal(fs.existsSync(file), false);
  const cancel = mainFunction("selectPath", { path, mainWindow: null, resolvePickerDefaultPath: () => inside, getIpcSecurity: () => ({ trustPath: () => assert.fail("Cancellation must not grant access") }), dialog: { showSaveDialog: async () => ({ canceled: true }) } });
  assert.equal(await cancel(null, { save: true }), null);
});

test("agent resolver requires an existing grant for every directory listing mode", async (t) => {
  const { outside, security } = await fixture(t);
  const list = mainFunction("listDirectory", {
    path, fs, resolveExactPath: security.resolveAllowedPath,
    pathHandle: (target) => security.renewPath(target),
    entryPathHandle: (target) => ({ path: target }),
  });
  for (const create of [false, true, undefined]) await assert.rejects(list(null, { currentPath: outside, create }), /outside/);
  const grant = security.trustPath(outside);
  assert.equal((await list(null, { currentPath: outside, grantId: grant.grantId })).directory, outside);
});

test("remote capabilities are denied while studio audio and clipboard writes remain available", () => {
  const fakeSession = () => ({
    setPermissionRequestHandler(fn) { this.request = fn; },
    setPermissionCheckHandler(fn) { this.check = fn; },
    setDevicePermissionHandler(fn) { this.device = fn; },
  });
  const remote = fakeSession();
  const studio = fakeSession();
  const indexPath = path.resolve(__dirname, "../../dist/index.html");
  const contents = { getURL: () => pathToFileURL(indexPath).href };
  const options = { indexPath, isProduction: true, devServerUrl: "http://127.0.0.1:5173" };
  policy.installPermissionPolicy(remote, studio, () => contents, options);
  for (const permission of ["media", "geolocation", "notifications", "clipboard-read", "display-capture"]) {
    let allowed;
    remote.request(contents, permission, (value) => { allowed = value; });
    assert.equal(allowed, false);
    assert.equal(remote.check(contents, permission), false);
  }
  assert.equal(studio.check(contents, "media", "", { mediaType: "audio" }), true);
  assert.equal(studio.check(contents, "media", "", { mediaType: "video" }), false);
  assert.equal(studio.check({}, "media", "", { mediaType: "audio" }), false);
  assert.equal(studio.check(contents, "clipboard-sanitized-write"), true);
  assert.equal(studio.check(contents, "notifications"), true);
  assert.equal(studio.check({}, "notifications"), false);
  assert.equal(studio.check(contents, "notifications", "", { isMainFrame: false }), false);
  let microphone;
  studio.request(contents, "media", (value) => { microphone = value; }, { mediaTypes: ["audio"], requestingUrl: contents.getURL() });
  assert.equal(microphone, true);
  assert.equal(policy.isStudioDocument("https://attacker.invalid", options), false);
  assert.equal(policy.isStudioDocument(pathToFileURL(path.join(path.dirname(indexPath), "injected.html")).href, options), false);
  const csp = policy.studioCsp({ ...options, apiBaseUrl: "http://127.0.0.1:43817" });
  assert.match(csp, /connect-src 'self' http:\/\/127.0.0.1:43817;/);
  assert.match(csp, /worker-src 'self' blob:/);
  assert.doesNotMatch(csp, /unsafe-eval/);
  assert.match(csp, /script-src 'self';/);
});

for (const entry of corpus.lexicalCases) {
  test(`shared grant matching: ${entry.platform} ${entry.candidate}`, () => {
    const source = fs.readFileSync(path.join(__dirname, "../preload.cjs"), "utf8");
    const start = source.indexOf("function grantForPath(");
    const end = source.indexOf("async function invokeDesktop", start);
    const matcher = vm.runInNewContext(`${source.slice(start, end)}; grantForPath`, {
      process: { platform: entry.platform },
      pathGrants: new Map([[entry.root, "fixture-grant"]]),
    });
    assert.equal(Boolean(matcher(entry.candidate)), entry.allowed);
    const implementation = entry.platform === "win32" ? path.win32 : path.posix;
    const relative = implementation.relative(entry.root, entry.candidate);
    const contained = relative === "" || relative !== ".." && !relative.startsWith(`..${implementation.sep}`) && !implementation.isAbsolute(relative);
    assert.equal(contained, entry.allowed);
  });
}

test("replacing an approved root with an outside symlink does not transfer its grant", async (t) => {
  const { inside, outside, security } = await fixture(t);
  const granted = path.join(inside, "project");
  await fsp.mkdir(granted);
  const handle = security.trustPath(granted);
  await fsp.rename(granted, path.join(inside, "old-project"));
  await fsp.symlink(outside, granted, "dir");
  assert.throws(() => security.resolveAllowedPath(path.join(granted, "escape.txt"), { grantId: handle.grantId }));
});

// A real backend starts here: making its stores took over 15 s on a computer short of memory.
test("desktop grant registration renews an expired grant through the real Python HTTP boundary", { timeout: 60000 }, async (t) => {
  const { spawn } = require("node:child_process");
  const { createInterface } = require("node:readline");
  const { base, inside, outside, security } = await fixture(t);
  const python = path.resolve(__dirname, "../../../.venv/bin/python");
  if (!fs.existsSync(python)) return t.skip("Run with the project Python development environment installed");
  const script = `
import json, sys, threading
from dataclasses import replace
from pathlib import Path
from gofer.ui import server
server.ensure_local_gofer_cli = lambda directory: Path(sys.executable)
http = server.GoferUiServer(("127.0.0.1", 0), Path(sys.argv[1]), api_token="fixture-token")
threading.Thread(target=http.serve_forever, daemon=True).start()
print(json.dumps({"port": http.server_address[1]}), flush=True)
for line in sys.stdin:
    request = json.loads(line)
    if request.get("expire"):
        grant_id = request["grantId"]
        http.path_grants._grants[grant_id] = replace(http.path_grants._grants[grant_id], expires_at=0)
    print(json.dumps({"allowed": http.path_grants.covers(Path(request["path"]), request["grantId"])}), flush=True)
http.shutdown()
http.server_close()
`;
  const child = spawn(python, ["-u", "-c", script, path.join(base, "backend")], {
    cwd: path.resolve(__dirname, "../../.."),
    env: { ...process.env, GOFER_DESKTOP_GRANT_SECRET: "fixture-secret" },
    stdio: ["pipe", "pipe", "pipe"],
  });
  const exited = new Promise(resolve => child.once("exit", resolve));
  t.after(() => child.kill());
  child.stderr.resume();
  const lines = createInterface({ input: child.stdout });
  const iterator = lines[Symbol.asyncIterator]();
  const ready = JSON.parse((await iterator.next()).value);
  const registrationContext = {
    getIpcSecurity: () => security,
    backendReady: Promise.resolve(),
    Date, fetch, AbortSignal, activeApiBaseUrl: `http://127.0.0.1:${ready.port}`,
    activeUiApiToken: "fixture-token", desktopGrantSecret: "fixture-secret", writeBackendLog: () => {},
    loggedPathGrants: new Set(),
  };
  let grantTime = 0;
  registrationContext.backendPathGrants = require("../path-grant-queue.cjs").createPathGrantQueue({ now: () => grantTime });
  registrationContext.sendBackendPathGrant = mainFunction("sendBackendPathGrant", registrationContext);
  const register = mainFunction("registerBackendPathGrant", registrationContext);
  const allowed = async (handle, expire = false) => {
    child.stdin.write(`${JSON.stringify({ ...handle, expire })}\n`);
    return JSON.parse((await iterator.next()).value).allowed;
  };
  const userFile = path.join(base, "user-note.md");
  await fsp.writeFile(userFile, "Local note");
  const userHandle = security.grantUserPath(userFile);
  await assert.rejects(register(userHandle), /does not grant agent access/);
  assert.equal(await allowed(userHandle), false);
  assert.throws(() => security.renewPath(userFile), /outside/);
  const handle = security.trustPath(outside);
  await register(handle);
  assert.equal(await allowed(handle), true);
  assert.equal(await allowed(handle, true), false);
  grantTime += 15 * 60 * 1000;
  await register(security.renewPath(outside));
  assert.equal(await allowed(handle), true);
  assert.throws(() => security.renewPath(path.dirname(inside)), /outside/);
  lines.close();
  child.stdin.end();
  // Let the backend finish writing its data folder before the fixture removes it.
  await exited;
});

test("failed creation cannot redirect cleanup through a replaced parent on the portable path", async (t) => {
  const { inside, outside, security } = await fixture(t);
  const parent = path.join(inside, "parent");
  await fsp.mkdir(parent);
  await fsp.writeFile(path.join(outside, "draft.txt"), "outside sentinel");
  const safeSource = fs.readFileSync(path.join(__dirname, "../safe-files.cjs"), "utf8");
  const module = { exports: {} };
  const fakeFs = { ...fs, promises: { ...fsp, async open(target, ...args) {
    const handle = await fsp.open(target, ...args);
    if (target !== path.join(parent, "draft.txt")) return handle;
    let replaced = false;
    return {
      async stat() {
        const result = await handle.stat();
        if (!replaced) {
          replaced = true;
          await fsp.rename(parent, path.join(inside, "moved"));
          await fsp.symlink(outside, parent, "dir");
        }
        return result;
      },
      close: () => handle.close(),
    };
  } } };
  vm.runInNewContext(safeSource, { module, process: { platform: "darwin" }, Buffer,
    require: (name) => name === "node:fs" ? fakeFs : name === "./security.cjs" ? require("../security.cjs") : require(name),
  });
  await assert.rejects(module.exports.writeFile(path.join(parent, "draft.txt"), "new", { authorize: security.resolveAllowedPath }), /replaced|Directory changed/);
  assert.equal(await fsp.readFile(path.join(outside, "draft.txt"), "utf8"), "outside sentinel");
});


test("grant renewal returns missing without rejecting IPC after a trusted folder is deleted", async (t) => {
  const { inside, outside, security } = await fixture(t);
  security.trustPath(outside);
  await fsp.rm(outside, { recursive: true });
  let registrations = 0;
  const grant = mainFunction("grantPath", {
    restoreBackendTrustedRoots: async () => {},
    getIpcSecurity: () => security,
    registerBackendPathGrant: async () => { registrations++; },
  });
  assert.equal((await grant(null, { targetPath: outside })).missing, true);
  assert.equal(registrations, 0);
  await fsp.mkdir(outside);
  assert.equal((await grant(null, { targetPath: outside })).path, outside);
  const untrusted = path.join(path.dirname(inside), "untrusted");
  await fsp.mkdir(untrusted);
  assert.equal((await grant(null, { targetPath: untrusted })).path, untrusted);
});

test("injected agent resolver distinguishes missing folders from access violations", async (t) => {
  const { outside, security } = await fixture(t);
  const handle = security.trustPath(outside);
  await fsp.rm(outside, { recursive: true });
  for (const name of ["gitStatus", "gitBranches", "gitHistory", "gitWorktrees", "listDirectory"]) {
    const read = mainFunction(name, {
      resolveExactPath: security.resolveAllowedPath,
      resolveGitProjectDirectory: async options => security.resolveAllowedPath(options.projectRoot, { grantId: options.grantId, mustExist: true }),
    });
    assert.equal((await read(null, { currentPath: outside, projectRoot: outside, grantId: handle.grantId })).missing, true);
    await fsp.mkdir(outside);
    await assert.rejects(read(null, { currentPath: outside, projectRoot: outside }), /outside/);
    await fsp.rm(outside, { recursive: true });
  }
});

test("user file navigation opens outside roots without granting agent access", async (t) => {
  const { inside, outside, security } = await fixture(t);
  const file = path.join(outside, "My notes.md");
  await fsp.writeFile(file, "# Local notes");
  const grant = mainFunction("grantUserPath", { getIpcSecurity: () => security });
  const handle = grant(null, { targetPath: file });
  assert.equal(handle.path, file);
  assert.equal(security.grantForPath(file), "");
  assert.throws(() => security.renewPath(file), /outside/);
  assert.equal(security.resolveAllowedPath(outside, { grantId: handle.grantId }), outside);
  assert.throws(() => security.resolveAllowedPath(path.dirname(outside), { grantId: handle.grantId }), /outside/);
  const pathHandle = mainFunction("pathHandle", { getIpcSecurity: () => security });
  const read = mainFunction("readTextFile", { fs, safeFiles, resolveExactPath: security.resolveAllowedPath, pathHandle });
  assert.equal((await read(null, { targetPath: file, grantId: handle.grantId })).content, "# Local notes");
  assert.equal(pathHandle(file).grantId, handle.grantId);
  const save = mainFunction("writeTextFile", { safeFiles, resolveExactPath: security.resolveAllowedPath, pathHandle });
  await save(null, { targetPath: file, grantId: handle.grantId, content: "Edited by the user" });
  assert.equal(await fsp.readFile(file, "utf8"), "Edited by the user");
  assert.throws(() => grant(null, { targetPath: path.join(outside, "missing") }), /does not exist/);
  assert.throws(() => grant(null, {}), /path is required/);
  // The desktop capability does not follow a link outside its directory.
  await fsp.unlink(file);
  const other = path.join(inside, "other.md");
  await fsp.writeFile(other, "other");
  await fsp.symlink(other, file);
  await assert.rejects(read(null, { targetPath: file, grantId: handle.grantId }), /outside/);
});

test("listing a project gives a link that leads outside it no access to where it leads", async (t) => {
  const { base, outside, security } = await fixture(t);
  const project = path.join(base, "project");
  await fsp.mkdir(path.join(project, "src"), { recursive: true });
  await fsp.writeFile(path.join(project, "readme.md"), "# Project");
  await fsp.writeFile(path.join(outside, "id_ed25519"), "PRIVATE KEY");
  await fsp.symlink("../outside/id_ed25519", path.join(project, "notes.txt"));
  await fsp.symlink("../outside", path.join(project, "keys"));
  await fsp.symlink("readme.md", path.join(project, "about.md"));
  await fsp.symlink("missing.txt", path.join(project, "broken.txt"));
  const trusted = security.trustPath(project);
  const context = { fs, path, safeFiles, getIpcSecurity: () => security };
  context.resolveExactPath = mainFunction("resolveExactPath", context);
  context.pathHandle = mainFunction("pathHandle", context);
  context.entryPathHandle = mainFunction("entryPathHandle", context);
  // Absent before this fix, when every entry went through entryPathHandle.
  if (/^function listedEntryHandle\(/m.test(mainSource)) context.listedEntryHandle = mainFunction("listedEntryHandle", context);
  const listing = await mainFunction("listDirectory", context)(null, { currentPath: project, grantId: trusted.grantId });
  assert.equal(listing.grantId, trusted.grantId);
  const entry = name => listing.entries.find(item => item.name === name);
  assert.equal(entry("notes.txt").grantId, "", "a link to a key outside the project gets no grant");
  assert.equal(entry("notes.txt").isLink, true);
  assert.equal(entry("keys").grantId, "");
  assert.equal(entry("broken.txt").grantId, "");
  // Plain entries and a link that stays in the project keep the project's grant.
  assert.equal(entry("readme.md").grantId, trusted.grantId);
  assert.equal(entry("readme.md").isLink, undefined);
  assert.equal(entry("src").grantId, trusted.grantId);
  assert.equal(entry("about.md").grantId, trusted.grantId);
  assert.equal(entry("about.md").isLink, true);
  assert.equal(security.userGrantForPath(outside), "", "listing issued no user grant for the outside folder");
  assert.equal(security.grantForPath(outside), "");
  // Reading the link as a desktop action still grants nothing; only the question's yes does.
  const read = await mainFunction("readTextFile", context)(null, { targetPath: path.join(project, "notes.txt") });
  assert.equal(read.grantId, "");
  assert.equal(security.userGrantForPath(outside), "");
  const agreed = security.grantUserPath(path.join(outside, "id_ed25519"));
  assert.equal(security.userGrantForPath(outside), agreed.grantId);
  assert.throws(() => security.resolveGrantedPath(path.join(outside, "id_ed25519"), { grantId: trusted.grantId, mustExist: true }), /outside the granted folder/);
});

test("Rem, Markdown and HTML shared file opener requests a user grant and uses its canonical path", async (t) => {
  const { outside, security } = await fixture(t);
  const file = path.join(outside, "report.html");
  await fsp.writeFile(file, "<h1>Report</h1>");
  const link = path.join(outside, "shortcut.html");
  await fsp.symlink(file, link);
  const appSource = await fsp.readFile(path.join(__dirname, "../../src/pages/App.jsx"), "utf8");
  const start = appSource.indexOf("  async function openLinkedCodeFile(");
  const end = appSource.indexOf("  openLinkedCodeFileRef.current", start);
  const opened = [];
  const notices = [];
  const open = vm.runInNewContext(`(${appSource.slice(start, end).trim()})`, {
    window: { goferDesktop: { workspace: {
      grantUserPath: target => security.grantUserPath(target),
      trustProjectRoot: () => { throw new Error("must not grant agent access"); },
      // Like main.js's pathInfo: it needs no grant, follows links and grants nothing.
      getPathInfo: target => inspectPath(security.resolveDesktopPath(target, { mustExist: false })),
    } } },
    openCodeFile: (...args) => opened.push(args),
    setTopBarNotice: notice => notices.push(notice),
    // Files another app opened with Raticode are kept out of what Rem sees; this is how they're recorded.
    setExternalFilePaths: (update) => { external = update(external); },
  });
  let external = new Set();
  await open(link, { lineNumber: 12, column: 3, preview: true, external: true });
  assert.deepEqual([...external], [file]);
  await open(link, { lineNumber: 12, column: 3, preview: true });
  assert.deepEqual([...external], []);
  opened.shift();
  assert.equal(opened.length, 1);
  assert.equal(opened[0][0], file);
  assert.equal(opened[0][1].lineNumber, 12);
  assert.equal(notices.length, 0);
  assert.throws(() => security.renewPath(file), /outside/);
  await open(path.join(outside, "missing.md"));
  assert.equal(notices.length, 1);
  assert.equal(opened.length, 1);
  const recentStart = appSource.indexOf("  async function openRecentCodeFile(");
  const recentEnd = appSource.indexOf("  async function openAssistantFile(", recentStart);
  const recent = vm.runInNewContext(`(${appSource.slice(recentStart, recentEnd).trim()})`, { openLinkedCodeFile: open });
  await recent(file);
  assert.equal(opened.length, 2);
  assert.equal(opened[1][1].preview, false);
});

test("desktop Git and files work outside agent roots with absent or stale grants", async (t) => {
  const { outside, security } = await fixture(t);
  const { execFileSync } = require("node:child_process");
  const git = require("../git-status.cjs");
  execFileSync("git", ["init", "-b", "main", outside]);
  execFileSync("git", ["-C", outside, "-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "--allow-empty", "-m", "Desktop history"]);
  const file = path.join(outside, "draft.txt");
  await fsp.writeFile(file, "draft");
  const context = { fs, path, safeFiles, getIpcSecurity: () => security, ...git };
  context.resolveExactPath = mainFunction("resolveExactPath", context);
  context.resolveGitProjectDirectory = mainFunction("resolveGitProjectDirectory", context);
  context.pathHandle = mainFunction("pathHandle", context);
  context.entryPathHandle = mainFunction("entryPathHandle", context);
  context.listedEntryHandle = mainFunction("listedEntryHandle", context);
  context.registerBackendPathGrant = () => assert.fail("Desktop navigation must not grant agent access");
  for (const grantId of [undefined, "expired-grant"]) {
    const options = { projectRoot: outside, currentPath: outside, targetPath: file, grantId };
    const status = await mainFunction("gitStatus", context)(null, options);
    assert.equal(status.active, true);
    assert.equal(status.entries[0].path, "draft.txt");
    const history = await mainFunction("gitHistory", context)(null, options);
    assert.equal(history.active, true);
    assert.equal(history.commits.length, 1);
    assert.equal((await mainFunction("gitHistory", context)(null, { ...options, refs: [] })).commits.length, 0);
    assert.equal((await mainFunction("gitHistory", context)(null, { ...options, refs: ["refs/heads/main"] })).commits.length, 1);
    assert.equal((await mainFunction("gitWorktrees", context)(null, options)).worktrees.length, 1);
    assert.equal((await mainFunction("listDirectory", context)(null, options)).directory, outside);
    assert.equal((await mainFunction("readTextFile", context)(null, options)).content, "draft");
  }
  assert.equal(security.grantForPath(outside), "");
  assert.throws(() => security.renewPath(outside), /outside/);
  assert.throws(() => security.resolveAllowedPath(outside), /outside/);
  await fsp.rm(outside, { recursive: true });
  for (const name of ["gitStatus", "gitBranches", "gitHistory", "gitWorktrees", "listDirectory"]) {
    assert.equal((await mainFunction(name, context)(null, { projectRoot: outside, currentPath: outside })).missing, true);
  }
});

test("IPC path checks refuse a network share before any disk call", async (t) => {
  const { base, inside, outside, security } = await fixture(t);
  const grant = security.trustPath(outside);
  await fsp.mkdir(path.join(base, "opened"));
  const userGrant = security.grantUserPath(path.join(base, "opened"));
  assert.equal(security.isUserGrant(userGrant.grantId), true);
  const lstat = t.mock.method(fs, "lstatSync");
  const realpath = t.mock.method(fs.realpathSync, "native");
  const realpathPlain = t.mock.method(fs, "realpathSync");
  const exists = t.mock.method(fs, "existsSync");
  const shares = ["\\\\host\\share\\x", "//host/share/x", "\\\\?\\UNC\\host\\share\\x", "\\\\.\\UNC\\host\\share\\x", "file://host/share/x"];
  for (const share of shares) {
    for (const grantId of ["", grant.grantId, userGrant.grantId]) {
      assert.throws(() => security.resolveAllowedPath(share, { grantId }), /not files on another computer/, share);
      assert.throws(() => security.resolveDesktopPath(share), /not files on another computer/, share);
      assert.throws(() => security.resolveAllowedChildPath(share, "x.txt", { grantId, desktop: !grantId }), /not files on another computer/, share);
      assert.throws(() => security.resolvePickerPath(share, { grantId }), /not files on another computer/, share);
      if (grantId) assert.throws(() => security.resolveGrantedPath(share, { grantId }), /not files on another computer/, share);
    }
  }
  assert.equal(lstat.mock.callCount(), 0);
  assert.equal(realpath.mock.callCount(), 0);
  assert.equal(realpathPlain.mock.callCount(), 0);
  assert.equal(exists.mock.callCount(), 0);
  // \\?\C:\ is a long form of a local path, not a share.
  assert.equal(require("../security.cjs").isNetworkPath("\\\\?\\C:\\Users\\me\\x"), false);
  assert.equal(security.resolveDesktopPath(path.join(inside, "new.txt")), path.join(inside, "new.txt"));
  assert.ok(lstat.mock.callCount() > 0);
});

test("desktop child paths retain name validation without requiring agent grants", async (t) => {
  const { outside, security } = await fixture(t);
  const resolve = mainFunction("resolveNewChildPath", { getIpcSecurity: () => security });
  assert.equal(resolve(outside, "new.txt", "expired"), path.join(outside, "new.txt"));
  assert.throws(() => resolve(outside, "../escape"), /plain file or folder name/);
  assert.equal(security.grantForPath(outside), "");
});


test("native selection, file project lookup and settings do not wait for backend grants", async (t) => {
  const { inside, outside, security } = await fixture(t);
  // A formerly trusted root must behave just like a newly visited directory.
  security.trustPath(outside);
  await fsp.mkdir(path.join(outside, ".git"));
  const file = path.join(outside, "readme.md");
  await fsp.writeFile(file, "hello");
  const context = {
    fs, path, LEGACY_BRANDS: [], getIpcSecurity: () => security,
    registerBackendPathGrant: () => assert.fail("User actions must not contact the backend"),
    mainWindow: null, resolvePickerDefaultPath: () => inside,
    dialog: { showOpenDialog: async () => ({ canceled: false, filePaths: [file] }) },
    remSettings: () => ({}), app: { getPath: () => inside }, writeFileAtomicSync,
    // Choosing an archive folder checks archive retention, which is off unless the user sets an age.
    retentionRuns: 0, runArchiveRetention: () => { context.retentionRuns += 1; },
  };
  for (const name of ["resolveExactPath", "pathHandle", "nearestProjectRoot"]) context[name] = mainFunction(name, context);
  assert.equal((await mainFunction("selectPath", context)(null)).path, file);
  assert.equal((await mainFunction("grantDroppedPath", context)(null, { targetPath: file })).path, file);
  assert.equal((await mainFunction("resolveProjectFile", context)(null, { selectedPath: file })).directory, outside);
  for (const key of ["archiveFolder", "secondBrainRoot"]) {
    assert.equal((await mainFunction("configureRem", context)(null, { key, value: outside, grantId: "expired" }))[key], outside);
  }
  assert.equal(context.retentionRuns, 1, "only the archive folder change rechecks retention");
});

test("a sibling worktree can be created, selected and checked out without prior approval", async (t) => {
  const { base, outside, security } = await fixture(t);
  const { execFileSync } = require("node:child_process");
  const git = require("../git-status.cjs");
  execFileSync("git", ["init", "-b", "main", outside]);
  execFileSync("git", ["-C", outside, "-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "--allow-empty", "-m", "Initial"]);
  execFileSync("git", ["-C", outside, "branch", "other"]);
  security.trustPath(outside);
  const sibling = path.join(base, "sibling-worktree");
  await fsp.mkdir(sibling);
  const notified = [];
  const context = { fs, path, ...git, getIpcSecurity: () => security,
    registerBackendPathGrant: () => assert.fail("Creating a worktree must not need the backend"),
    notifyGitChanged: (projectRoot, kinds) => notified.push({ projectRoot, kinds: [...kinds] }),
  };
  for (const name of ["resolveExactPath", "resolveGitProjectDirectory", "pathHandle"]) context[name] = mainFunction(name, context);
  const created = await mainFunction("gitWorktreeAdd", context)(null, {
    projectRoot: outside, targetPath: sibling, branch: "feature", createBranch: true, grantId: "expired",
  });
  assert.equal(created.createdPath, sibling);
  // Other open views of this repository list the new worktree without a refresh.
  assert.deepEqual(notified, [{ projectRoot: outside, kinds: ["refs", "worktrees"] }]);
  // Creating it issues no grant: the folder picker already granted the folder the user chose.
  assert.equal(created.grantId, "");
  const registered = [];
  context.registerBackendPathGrant = async handle => registered.push(handle);
  const selected = await mainFunction("grantPath", context)(null, { targetPath: sibling });
  assert.equal(selected.path, sibling);
  assert.equal(registered.length, 1);
  assert.equal(security.isUserGrant(selected.grantId), false);
  await mainFunction("gitSwitchBranch", context)(null, { projectRoot: sibling, branch: "other", grantId: "expired" });
  assert.equal(execFileSync("git", ["-C", sibling, "branch", "--show-current"], { encoding: "utf8" }).trim(), "other");
});

for (const name of ["readTextFile", "readBinaryPreview", "readAttachmentFile"]) {
  for (const swapParent of [false, true]) {
    test(`${name} rejects ${swapParent ? "parent" : "file"} links swapped after authorization`, async (t) => {
      const { inside, outside } = await fixture(t);
      const parent = path.join(inside, "folder");
      await fsp.mkdir(parent);
      const target = path.join(parent, "image.png");
      await fsp.writeFile(target, "original");
      await fsp.writeFile(path.join(outside, "image.png"), "private text");
      try {
        await fsp.symlink(outside, path.join(inside, "probe"), "dir");
        await fsp.unlink(path.join(inside, "probe"));
      } catch (error) {
        if (["EPERM", "EACCES"].includes(error.code)) return t.skip("Symlinks unavailable");
        throw error;
      }
      const resolve = () => {
        if (swapParent) {
          fs.renameSync(parent, path.join(inside, "moved"));
          fs.symlinkSync(outside, parent, "dir");
        } else {
          fs.unlinkSync(target);
          fs.symlinkSync(path.join(outside, "image.png"), target);
        }
        return target;
      };
      const read = mainFunction(name, {
        fs, path, safeFiles, resolveWorkflowSource: resolve,
        ...(name !== "readTextFile" ? { resolveExactPath: resolve } : {}),
        imageMimeType: () => "image/png", pathHandle: target => ({ path: target }),
      });
      await assert.rejects(read(null, { targetPath: target }));
    });
  }
}

test("media previews answer missing for moved files and still refuse anything else", async t => {
  const { createMediaPreviews, hasMediaPreview } = require("../media-preview.cjs");
  const { inside, security } = await fixture(t);
  const open = mainFunction("openMediaPreview", {
    resolveExactPath: (target, options) => security.resolveDesktopPath(target, options),
    mediaPreviews: createMediaPreviews(), hasMediaPreview,
  });
  const owner = { sender: { id: 1 } };
  const video = path.join(inside, "clip.mp4");
  await fsp.writeFile(video, "frames");
  await fsp.writeFile(path.join(inside, "notes.txt"), "text");
  await fsp.mkdir(path.join(inside, "folder.mp4"));
  assert.match(open(owner, { targetPath: video }).url, /^raticode-media:\/\/preview\//);
  // A chat can still show a video from a worktree that was deleted since.
  assert.deepEqual({ ...open(owner, { targetPath: path.join(inside, "gone", "rem-sample.mp4") }) }, { missing: true });
  assert.deepEqual({ ...open(owner, { targetPath: path.join(video, "inner.mp4") }) }, { missing: true });
  // A file with no media preview is an answer too, never an IPC error in the log.
  assert.deepEqual({ ...open(owner, { targetPath: path.join(inside, "notes.txt") }) }, { unsupported: true });
  assert.throws(() => open(owner, { targetPath: path.join(inside, "folder.mp4") }), /ordinary file/);
  const refused = mainFunction("openMediaPreview", {
    resolveExactPath: () => { throw new Error("Path grant is invalid or expired."); },
    mediaPreviews: createMediaPreviews(), hasMediaPreview,
  });
  assert.throws(() => refused(owner, { targetPath: video }), /grant is invalid/);
});

test("the preload turns a missing media preview back into the rejection callers expect", async () => {
  const source = fs.readFileSync(path.join(__dirname, "../preload.cjs"), "utf8");
  const start = source.indexOf("async function openMediaPreview(");
  const end = source.indexOf("\nfunction ", start);
  const answers = { "/gone.mp4": { missing: true }, "/here.mp4": { id: "a", url: "raticode-media://preview/a" } };
  const openPreview = vm.runInNewContext(`(${source.slice(start, end).trim()})`, {
    grantForPath: () => "",
    invokeDesktop: async (channel, payload) => {
      assert.equal(channel, "gofer:open-media-preview");
      return answers[payload.targetPath];
    },
  });
  assert.equal((await openPreview("/here.mp4")).id, "a");
  await assert.rejects(openPreview("/gone.mp4"), error => error.code === "ENOENT" && /Path does not exist: \/gone.mp4/.test(error.message));
});

test("bounded desktop reads preserve text, image bytes and size errors", async t => {
  const { inside } = await fixture(t);
  const context = {
    fs, safeFiles, resolveExactPath: target => target,
    imageMimeType: () => "image/png", pathHandle: target => ({ path: target }),
  };
  const text = mainFunction("readTextFile", context);
  const image = mainFunction("readBinaryPreview", context);
  const target = path.join(inside, "ordinary.png");
  await fsp.writeFile(target, "hello");
  assert.equal((await text(null, { targetPath: target })).content, "hello");
  const bytes = Buffer.from([137, 80, 78, 71, 0, 255]);
  await fsp.writeFile(target, bytes);
  assert.equal((await image(null, { targetPath: target })).dataUrl, `data:image/png;base64,${bytes.toString("base64")}`);
  await assert.rejects(text(null, { targetPath: target }), /Binary files/);
  await fsp.truncate(target, 2 * 1024 * 1024 + 1);
  await assert.rejects(text(null, { targetPath: target }), /too large to edit/);
  await fsp.truncate(target, 25 * 1024 * 1024 + 1);
  await assert.rejects(image(null, { targetPath: target }), /too large to preview/);
});

test("attachment reads return any file's bytes with a type and enforce the chat limit", async t => {
  const { inside } = await fixture(t);
  const read = mainFunction("readAttachmentFile", {
    path, safeFiles, resolveExactPath: target => target,
    imageMimeType: target => target.endsWith(".png") ? "image/png" : "", pathHandle: target => ({ path: target }),
  });
  const image = path.join(inside, "shot.png");
  const bytes = Buffer.from([137, 80, 78, 71, 0, 255]);
  await fsp.writeFile(image, bytes);
  assert.deepEqual({ ...await read(null, { targetPath: image }) }, { name: "shot.png", type: "image/png", data: bytes.toString("base64"), path: image });
  const text = path.join(inside, "code.py");
  await fsp.writeFile(text, "print('hi')");
  assert.equal((await read(null, { targetPath: text })).type, "text/plain");
  const binary = path.join(inside, "data.bin");
  await fsp.writeFile(binary, Buffer.from([1, 0, 2]));
  assert.equal((await read(null, { targetPath: binary })).type, "application/octet-stream");
  await fsp.truncate(binary, 20 * 1024 * 1024 + 1);
  await assert.rejects(read(null, { targetPath: binary }), /data\.bin is larger than 20 MB/);
});

test("a page preview's pictures are read only from inside the page's folder, after links", async t => {
  const { inside, outside, security } = await fixture(t);
  const { isPathInside } = require("../security.cjs");
  const read = mainFunction("readAttachmentFile", {
    path, safeFiles, isPathInside, resolveExactPath: security.resolveDesktopPath,
    NEARBY_PICTURE_EXTENSIONS: new Set([".jpg", ".png"]),
    imageMimeType: target => target.endsWith(".png") ? "image/png" : "", pathHandle: target => ({ path: target }),
  });
  const page = path.join(inside, "report");
  await fsp.mkdir(path.join(page, "shots"), { recursive: true });
  const bytes = Buffer.from([137, 80, 78, 71]);
  await fsp.writeFile(path.join(page, "shots", "a.png"), bytes);
  await fsp.writeFile(path.join(page, "shots", "b.svg"), "<svg/>");
  await fsp.writeFile(path.join(page, "notes.txt"), "text");
  await fsp.writeFile(path.join(inside, "beside.png"), bytes);
  await fsp.writeFile(path.join(outside, "secret.png"), bytes);
  assert.equal((await read(null, { targetPath: path.join(page, "shots", "a.png"), within: page })).data, bytes.toString("base64"));
  await assert.rejects(read(null, { targetPath: path.join(page, "..", "beside.png"), within: page }), /outside the page's folder/);
  await assert.rejects(read(null, { targetPath: path.join(page, "shots", "b.svg"), within: page }), /Only pictures/);
  await assert.rejects(read(null, { targetPath: path.join(page, "notes.txt"), within: page }), /Only pictures/);
  await assert.rejects(read(null, { targetPath: path.join(page, "shots", "a.png"), within: "" }), /A folder is required/);
  try {
    await fsp.symlink(path.join(outside, "secret.png"), path.join(page, "linked.png"));
    await fsp.symlink(outside, path.join(page, "elsewhere"), "dir");
  } catch (error) {
    if (["EPERM", "EACCES"].includes(error.code)) return t.skip("Symlinks unavailable");
    throw error;
  }
  // A link inside the folder that leads out of it is refused; without `within` the chat still reads it.
  await assert.rejects(read(null, { targetPath: path.join(page, "linked.png"), within: page }), /outside the page's folder/);
  await assert.rejects(read(null, { targetPath: path.join(page, "elsewhere", "secret.png"), within: page }), /outside the page's folder/);
  assert.equal((await read(null, { targetPath: path.join(page, "linked.png") })).data, bytes.toString("base64"));
});


test("text reads return a missing result when a file or its worktree disappears", async (t) => {
  const { outside, security } = await fixture(t);
  const directory = path.join(outside, "worktree");
  await fsp.mkdir(directory);
  const file = path.join(directory, "open.txt");
  await fsp.writeFile(file, "Old editor content");
  const handle = security.grantUserPath(directory);
  const read = mainFunction("readTextFile", {
    safeFiles, resolveExactPath: security.resolveAllowedPath,
    pathHandle: target => ({ path: target }),
  });
  const options = { targetPath: file, grantId: handle.grantId };
  assert.equal((await read(null, options)).content, "Old editor content");
  await fsp.unlink(file);
  let result = await read(null, options);
  assert.equal(result.missing, true);
  assert.equal(result.content, null);
  await fsp.rm(directory, { recursive: true });
  result = await read(null, options);
  assert.equal(result.missing, true);
  assert.equal(result.path, file);
  await fsp.writeFile(directory, "Folder replaced by file");
  assert.equal((await read(null, options)).missing, true);
  await assert.rejects(read(null, { targetPath: path.join(outside, "unauthorized.txt") }), /outside/);
});

test("packaged builds encrypt the built-in browser's cookies with the OS key store", () => {
  // Electron leaves cookie values in plaintext unless this fuse is flipped. Session
  // cookies of sites the user signs into from Raticode's browser are credentials.
  const build = require("../../package.json").build;
  assert.equal(build.electronFuses?.enableCookieEncryption, true);
  // The terminal editor launcher runs Electron as Node; keep that fuse untouched.
  assert.equal(build.electronFuses?.runAsNode, undefined);
});

test("the UI's API token never travels on the renderer command line", () => {
  // Renderer argv is world-readable in /proc on Linux, so another local account could
  // read a token placed there and drive the backend. After a backend restart
  // createWindow used to add --gofer-api-token=<token> to every renderer process.
  let options;
  const createWindow = mainFunction("createWindow", {
    BrowserWindow: function BrowserWindow(value) { options = value; throw new Error("stop after options"); },
    trustedProjectStore: () => ({ read: () => ({ legacyRecentProjectsMigrated: true }) }),
    logTrustedRegistryFailure() {}, crypto: { randomUUID: () => "id" }, path, app: { isPackaged: false },
    __dirname: path.join(__dirname, ".."), isSmokeTest: false,
    lastWindowArgs: null, legacyProjectMigrationToken: "", mainWindow: null,
    mainWindowPlace: () => ({ read: () => null, track() {}, save() {} }),
    mainWindowOpening: () => ({ bounds: { width: 1440, height: 960 }, maximize: true }),
    MAIN_WINDOW: { minSize: { width: 640, height: 480 } }, windowBackgroundColor: () => "#1f1f1f",
    dataFolderKey: () => "0123456789abcdef",
  });
  assert.throws(() => createWindow("http://127.0.0.1:8765", "secret-session-token"), /stop after options/);
  const args = options.webPreferences.additionalArguments;
  assert.ok(args.includes("--gofer-api-base-url=http://127.0.0.1:8765"));
  // The page learns which data folder it shows only as a short hash, never its path.
  assert.ok(args.includes("--gofer-data-folder-key=0123456789abcdef"));
  const dataFolderKey = dir => mainFunction("dataFolderKey", { crypto: require("node:crypto"), getGoferDataDir: () => dir, process: { env: {} } })();
  assert.match(dataFolderKey("/home/someone/.local/share/gofer"), /^[0-9a-f]{16}$/);
  assert.notEqual(dataFolderKey("/data/a"), dataFolderKey("/data/b"), "each data folder has its own key");
  assert.equal(dataFolderKey("/data/a"), dataFolderKey("/data/a"));
  assert.equal(args.some(value => /token/i.test(value) || value.includes("secret-session-token")), false);
  assert.doesNotMatch(mainSource, /createWindow\([^)]*apiToken/);

  // A stale argument from an older main process is not exposed to the page either.
  const exposed = {};
  const source = fs.readFileSync(path.join(__dirname, "../preload.cjs"), "utf8");
  vm.runInNewContext(source, {
    URL, process: { argv: ["--gofer-api-token=secret-session-token"] },
    window: { addEventListener() {}, localStorage: { getItem: () => null } },
    require: () => ({ contextBridge: { exposeInMainWorld(key, value) { exposed[key] = value; } },
      ipcRenderer: { sendSync() {}, on() {} }, webFrame: {}, webUtils: {} }),
  });
  assert.ok(exposed.goferDesktop.apiSession, "the renderer still gets the token over gofer:api-session");
  assert.equal(JSON.stringify(exposed).includes("secret-session-token"), false);
});

test("packaged builds ignore NODE_OPTIONS and --inspect so a local process can't inject code", () => {
  // Without these fuses anything that can start Raticode can load a script into the
  // main process with NODE_OPTIONS=--require or attach a debugger with --inspect.
  // Raticode never sets either; runAsNode helpers get their script on the command line.
  const build = require("../../package.json").build;
  assert.equal(build.electronFuses?.enableNodeOptionsEnvironmentVariable, false);
  assert.equal(build.electronFuses?.enableNodeCliInspectArguments, false);
  // The app loads its pages from file://, so that fuse must keep its default.
  assert.equal(build.electronFuses?.grantFileProtocolExtraPrivileges, undefined);
});

// Stage this change is scoped to the project open in the workspace: the renderer names
// it, and it must sit inside a project grant and hold the file. Grants alone can't name
// it, because a home folder kept in Git and a repository an agent nested inside the
// project both get grants of their own. Without a project, the stricter rule applies.
test("a file's diff names the project open in its workspace, checked against a project grant", async (t) => {
  const { base, outside, security } = await fixture(t);
  const home = path.join(base, "home");
  const project = path.join(home, "Projects", "app");
  await fsp.mkdir(path.join(project, "agent"), { recursive: true });
  await fsp.writeFile(path.join(project, "app.js"), "app");
  await fsp.writeFile(path.join(project, "agent", "f.txt"), "agent");
  await fsp.writeFile(path.join(outside, "loose.txt"), "loose");
  // A dotfile opened in the home folder, a Save export there, the project, and a file
  // opened inside the agent's repository: all of them leave project grants.
  const homeGrant = security.trustPath(home);
  const trusted = security.trustPath(project);
  const agentGrant = security.trustPath(path.join(project, "agent"));
  const userGrant = security.grantUserPath(path.join(outside, "loose.txt"));
  const context = { getIpcSecurity: () => security, isPathInside };
  context.resolveExactPath = mainFunction("resolveExactPath", context);
  const projectRoot = mainFunction("gitChangeProjectRoot", context);
  const real = await fsp.realpath(project);
  const own = path.join(real, "app.js");
  const nested = path.join(real, "agent", "f.txt");
  for (const projectGrantId of [trusted.grantId, homeGrant.grantId]) {
    assert.equal(projectRoot(own, { projectRoot: project, projectGrantId }), real);
    assert.equal(projectRoot(nested, { projectRoot: project, projectGrantId }), real, "the agent's own grant never makes it the project");
  }
  // The project must sit inside the grant sent with it, and hold the file.
  assert.equal(projectRoot(own, { projectRoot: project, projectGrantId: agentGrant.grantId }), "");
  assert.equal(projectRoot(own, { projectRoot: project, projectGrantId: userGrant.grantId }), "");
  assert.equal(projectRoot(own, { projectRoot: project, projectGrantId: "unknown-grant" }), "");
  assert.equal(projectRoot(own, { projectRoot: project }), "");
  assert.equal(projectRoot(own, {}), "");
  assert.equal(projectRoot(path.join(await fsp.realpath(outside), "loose.txt"), { projectRoot: project, projectGrantId: trusted.grantId }), "");
  assert.equal(projectRoot(own, { projectRoot: path.join(base, "missing"), projectGrantId: trusted.grantId }), "");
  // Both IPC handlers pass that project to the Git code, and the preload sends it.
  assert.match(mainSource, /changeGitHunk\(targetPath, options\.action, options\.line, \{ projectRoot: gitChangeProjectRoot\(targetPath, options\) \}\)/);
  assert.match(mainSource, /readGitFileBaseline\(targetPath, \{ group: options\.group, projectRoot: gitChangeProjectRoot\(targetPath, options\) \}\)/);
  const preload = await fsp.readFile(path.join(__dirname, "../preload.cjs"), "utf8");
  assert.match(preload, /projectRoot, projectGrantId: grantForPath\(projectRoot\)/);
});
