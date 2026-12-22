const { execFile } = require("node:child_process");
const fs = require("node:fs");
const path = require("node:path");
const safeFiles = require("./safe-files.cjs");

const GIT_OUTPUT_LIMIT = 16 * 1024 * 1024;

const repositoryLocations = new Map();
const statusReads = new Map();
const worktreeReads = new WeakMap();
const metadataCaches = new WeakMap();
const METADATA_MAX_AGE_MS = 15000;

function runnerMap(collection, runner) {
  if (!collection.has(runner)) collection.set(runner, new Map());
  return collection.get(runner);
}

function isGitRead(args) {
  const offset = args[0] === "-C" ? 2 : 0;
  const [command, subcommand] = args.slice(offset);
  return ["status", "rev-parse", "for-each-ref", "rev-list", "show", "diff", "log", "check-ref-format", "cat-file", "ls-files", "grep"].includes(command)
    || (command === "branch" && subcommand === "--show-current")
    || (command === "remote" && !subcommand)
    || (command === "stash" && ["list", "show"].includes(subcommand))
    || (command === "worktree" && subcommand === "list")
    || (command === "config" && args.slice(offset).some(arg => arg === "--get-all" || arg === "--get-regexp"));
}

async function readSlowMetadata(projectRoot, branch, runner, options) {
  const cache = runnerMap(metadataCaches, runner);
  const key = path.resolve(projectRoot);
  const now = (options.now || Date.now)();
  const existing = cache.get(key);
  if (!options.forceMetadata && existing?.generation === gitReadGeneration
      && existing.branch === branch && now - existing.at < METADATA_MAX_AGE_MS) return existing.pending;
  const generation = gitReadGeneration;
  const pending = (async () => {
    const [refs, remoteNames, stashes] = await Promise.allSettled([
      runner(["-C", projectRoot, "for-each-ref", "--format=%(refname:lstrip=2)", "refs/heads/"]),
      runner(["-C", projectRoot, "remote"]),
      runner(["-C", projectRoot, "stash", "list", "--format=%gd"]),
    ]);
    const lines = result => result.status === "fulfilled" ? String(result.value).trim().split("\n").filter(Boolean) : [];
    return { branches: lines(refs), remotes: lines(remoteNames), stashCount: lines(stashes).length,
      ...(refs.status === "rejected" ? { branchesUnavailable: true } : {}) };
  })();
  cache.delete(key);
  cache.set(key, { branch, generation, at: now, pending });
  if (cache.size > 64) cache.delete(cache.keys().next().value);
  return pending;
}
let gitReadGeneration = 0;

async function repositoryLocation(projectRoot, runner) {
  if (runner !== runGit) return { root: String(await runner(["-C", projectRoot, "rev-parse", "--show-toplevel"])).trim() };
  let root = path.resolve(projectRoot);
  while (true) {
    const marker = path.join(root, ".git");
    try {
      const info = await fs.promises.stat(marker);
      const revision = `${info.dev}:${info.ino}:${info.isFile() ? `${info.mtimeMs}:${info.size}` : "directory"}`;
      const existing = repositoryLocations.get(marker);
      if (existing?.revision === revision) return existing;
      const [gitDir, repositoryRoot] = (await Promise.all([
        runner(["-C", projectRoot, "rev-parse", "--absolute-git-dir"]),
        runner(["-C", projectRoot, "rev-parse", "--show-toplevel"]),
      ])).map(value => String(value).trim());
      const location = { root: repositoryRoot, gitDir, revision };
      repositoryLocations.set(marker, location);
      if (repositoryLocations.size > 64) repositoryLocations.delete(repositoryLocations.keys().next().value);
      return location;
    } catch (error) {
      if (error.code !== "ENOENT" && error.code !== "ENOTDIR") throw error;
    }
    const parent = path.dirname(root);
    if (parent === root) throw new Error("Not a Git repository");
    root = parent;
  }
}

const branchCaches = new WeakMap();
async function readGitBranches(projectRoot, options = {}) {
  const runner = options.runner || runGit;
  const cache = runnerMap(branchCaches, runner);
  const key = path.resolve(projectRoot);
  const now = (options.now || Date.now)();
  const existing = cache.get(key);
  if (existing && existing.generation === gitReadGeneration && (!existing.settled || (!options.force && now - existing.at < METADATA_MAX_AGE_MS))) return existing.pending;
  const pending = (async () => {
    const { root } = await repositoryLocation(projectRoot, runner);
    const [refs, current] = await Promise.all([
      runner(["-C", root, "for-each-ref", "--format=%(refname:lstrip=2)", "refs/heads/"]),
      runner(["-C", root, "branch", "--show-current"]),
    ]);
    return { active: true, root, branch: String(current).trim(), branches: String(refs).trim().split("\n").filter(Boolean) };
  })();
  const record = { pending, at: now, generation: gitReadGeneration };
  cache.set(key, record);
  if (cache.size > 64) cache.delete(cache.keys().next().value);
  try { return await pending; }
  catch (error) { if (cache.get(key) === record) cache.delete(key); throw error; }
  finally { record.settled = true; }
}

function readPorcelain(projectRoot, runner, includeBranch = false) {
  const read = () => runner(["-C", projectRoot, "status", "--porcelain=v2", ...(includeBranch ? ["--branch"] : []), "-z", "--untracked-files=all", "--", "."]);
  if (runner !== runGit) return read();
  const base = `${gitReadGeneration}:${projectRoot}`;
  // Baselines can share a pending branch read, but need no ahead/behind traversal themselves.
  if (!includeBranch && statusReads.has(`${base}:true`)) return statusReads.get(`${base}:true`);
  const key = `${base}:${includeBranch}`;
  if (statusReads.has(key)) return statusReads.get(key);
  const pending = read().finally(() => statusReads.delete(key));
  statusReads.set(key, pending);
  return pending;
}

// A folder's own .git/config can name commands that reads run: `git status` and
// `git diff` run a clean filter or process filter on any file whose timestamps changed,
// and diff drivers can name textconv or external commands. Git 2.54 and later also run
// hooks named in config (`hook.<name>.command`), which `core.hooksPath` doesn't stop. An
// unpacked archive or synced folder can carry such a config, so automatic reads blank
// every command a repository-scoped setting names (CWE-78). An empty hook command makes
// git fail, so hooks become `true` instead. Filters from the user's global or system
// config, and git-lfs set up with `git lfs install --local`, still run.
// The gpg keys name the program `git log` and `git show` run to check a signed commit's
// signature when the repository also sets `log.showSignature`; reads pin that off too.
const REPOSITORY_COMMAND_KEYS = "^(filter\\..+\\.(clean|smudge|process)|diff\\..+\\.(textconv|command)|hook\\..+\\.command|gpg\\.program|gpg\\.(openpgp|x509|ssh)\\.program|gpg\\.ssh\\.defaultkeycommand)$";
const TRUSTED_FILTER_COMMAND = /^git-lfs (?:filter-process|clean -- %f|smudge -- %f)$/;
const REPOSITORY_SCOPES = new Set(["local", "worktree"]);
const commandOverrideReads = new Map();
const COMMAND_OVERRIDE_MAX_AGE_MS = 15000;

function parseRepositoryCommandConfig(output) {
  const parts = String(output || "").split("\0");
  const overrides = new Set();
  for (let index = 0; index + 1 < parts.length; index += 2) {
    const scope = parts[index];
    const newline = parts[index + 1].indexOf("\n");
    const key = newline < 0 ? parts[index + 1] : parts[index + 1].slice(0, newline);
    const value = newline < 0 ? "" : parts[index + 1].slice(newline + 1);
    if (!REPOSITORY_SCOPES.has(scope) || !key) continue;
    if (key.startsWith("filter.") && TRUSTED_FILTER_COMMAND.test(value.trim())) continue;
    overrides.add(key);
    // A required filter with no command fails the read; mark it optional instead.
    if (key.startsWith("filter.")) overrides.add(`${key.slice(0, key.lastIndexOf("."))}.required`);
  }
  return [...overrides].map(key => [key, harmlessCommand(key)]);
}

// Git settings for one command as GIT_CONFIG_COUNT, GIT_CONFIG_KEY_<n> and
// GIT_CONFIG_VALUE_<n>, added after any entries `environment` already holds. Keys a
// repository named (a filter `x=y`, a hook `a=b`, a diff driver with a space) never go
// through `-c key=value`: `-c` splits at the first "=", so `filter.x=y.clean=` became
// the key `filter.x` and the planted command still ran, and a key with a space and "="
// made every read fail. Settings here are command scope, like `-c`.
function configEnvironment(settings, environment = process.env) {
  const inherited = /^\d+$/.test(String(environment.GIT_CONFIG_COUNT ?? "")) ? Number(environment.GIT_CONFIG_COUNT) : 0;
  if (!settings.length) return {};
  const env = { GIT_CONFIG_COUNT: String(inherited + settings.length) };
  settings.forEach(([key, value], index) => {
    env[`GIT_CONFIG_KEY_${inherited + index}`] = key;
    env[`GIT_CONFIG_VALUE_${inherited + index}`] = value;
  });
  return env;
}

function harmlessCommand(key) {
  if (key.endsWith(".required") || key.startsWith("gpg.")) return "false";
  return key.startsWith("hook.") ? "true" : "";
}

function repositoryCommandOverrides(args, options, execFileImpl) {
  const directory = path.resolve(args[0] === "-C" ? String(args[1]) : options.cwd || process.cwd());
  const now = Date.now();
  const existing = commandOverrideReads.get(directory);
  if (existing && now - existing.at < COMMAND_OVERRIDE_MAX_AGE_MS) return existing.pending;
  const pending = new Promise(resolve => {
    // Reading config runs nothing. Exit code 1 means no such keys.
    execFileImpl("git", ["-C", directory, "config", "--show-scope", "-z", "--get-regexp", REPOSITORY_COMMAND_KEYS],
      { encoding: "utf8", maxBuffer: 1024 * 1024, windowsHide: true, timeout: 30000, env: { ...process.env, GIT_TERMINAL_PROMPT: "0" } },
      (_error, stdout) => resolve(parseRepositoryCommandConfig(stdout)));
  });
  commandOverrideReads.set(directory, { at: now, pending });
  if (commandOverrideReads.size > 64) commandOverrideReads.delete(commandOverrideReads.keys().next().value);
  return pending;
}

// A nested repository the index records by commit (a gitlink, such as a submodule or
// a repository an agent made with `git init` and staged) makes `git status` and
// `git diff` run `git status` inside it. That child reads the nested repository's own
// config and attributes, which the overrides above never saw, and runs any filter they
// name. `--ignore-submodules=dirty` on the command line keeps git out of every nested
// repository, including one made after the overrides were read; no repository setting
// overrides it (a `.gitmodules` entry's `ignore = none` beats `diff.ignoreSubmodules`).
// A nested repository's new commit still shows; changes inside it don't.
const FILE_COMPARING_COMMANDS = new Set(["status", "diff", "diff-files", "diff-index"]);

function withoutNestedStatus(args) {
  const offset = args[0] === "-C" ? 2 : 0;
  if (!FILE_COMPARING_COMMANDS.has(args[offset])) return args;
  return [...args.slice(0, offset + 1), "--ignore-submodules=dirty", ...args.slice(offset + 1)];
}

// Source Control's own changes (stage, restore, stash, switch, reset, merge, rebase)
// need the same care, and have no `--ignore-submodules` option. Every one of them
// carries these settings: no filesystem monitor, a nested repository's change shown
// as its old and new commit, and no command reaching into nested repositories. Then:
// - `git add` runs `git status` inside a gitlink its paths name, so staging works on a
//   private copy of the index with every gitlink left out (stagePaths);
// - `git stash push` runs it inside every gitlink, so stash leaves them out by path;
// - `switch` and `stash apply` print a status report, so they run with `-q`;
// - `git stash`, and `git merge`, which saves a stash first, follow the ignore setting,
//   so they get nestedRepositorySettings, and merges and rebases skip the autostash and
//   the status a commit message template carries.
// `reset` and `restore` don't look inside nested repositories. The Commit button keeps
// the repository's hooks and signing, since the user runs it on purpose.
// `submodule.recurse=false` on the command line beats `submodule.recurse`,
// `fetch.recurseSubmodules` and `push.recurseSubmodules` in any config file. Commands
// that take NO_RECURSE also pass it, so recursion stays off without relying on that.
const MUTATING_SETTINGS = ["-c", "core.fsmonitor=false", "-c", "diff.submodule=short", "-c", "submodule.recurse=false", "-c", "status.submoduleSummary=false"];
const NO_RECURSE = "--no-recurse-submodules";
const SUBMODULE_IGNORE_ENV = "RATICODE_SUBMODULE_IGNORE";

async function submoduleNames(root, runner) {
  const read = source => Promise.resolve(runner(["-C", root, "config", ...source, "-z", "--name-only", "--get-regexp", "^submodule\\."]))
    .then(output => String(output).split("\0").filter(Boolean), () => []);
  // Git reads .gitmodules from the checkout, or else the index, or else HEAD. Take all three.
  const keys = (await Promise.all([["--file", path.join(root, ".gitmodules")], ["--blob", ":.gitmodules"], ["--blob", "HEAD:.gitmodules"]].map(read))).flat();
  return [...new Set(keys.map(key => key.slice("submodule.".length, key.lastIndexOf("."))).filter(Boolean))];
}

// `diff.ignoreSubmodules=dirty` keeps `git stash` and `git merge` out of nested
// repositories without a .gitmodules entry, and a .gitmodules entry's own `ignore`
// beats it, so each named submodule gets `submodule.<name>.ignore=dirty`, which
// beats .gitmodules. Through --config-env, a name holding `=` stays one key.
async function nestedRepositorySettings(root, runner) {
  const names = await submoduleNames(root, runner);
  return {
    args: ["-c", "diff.ignoreSubmodules=dirty", ...names.map(name => `--config-env=submodule.${name}.ignore=${SUBMODULE_IGNORE_ENV}`)],
    env: { [SUBMODULE_IGNORE_ENV]: "dirty" },
  };
}

// Paths of every gitlink in an index, relative to the repository's top.
async function indexGitlinks(root, runner, env) {
  const listed = String(await runner(["-C", root, "ls-files", "--stage", "-z", "--full-name", "--", ":/"], env ? { env } : {}));
  return [...new Set(listed.split("\0").filter(entry => entry.startsWith("160000 ") && entry.includes("\t")).map(entry => entry.slice(entry.indexOf("\t") + 1)))];
}

// `git add` for the given paths, without git looking inside any nested repository,
// as the backend's _stage_all does: under git's own index.lock, on a private copy of
// the index, add the paths with every gitlink left out, record each named gitlink's
// commit from its HEAD file with update-index, then move the copy into place. A
// nested repository not in the index yet is added by reading its HEAD.
async function stagePaths(projectRoot, relativePaths, runner) {
  const [top, indexPath] = String(await runner(["-C", projectRoot, "rev-parse", "--path-format=absolute", "--show-toplevel", "--git-path", "index"])).split("\n");
  if (!top || !indexPath) throw new Error("Not a Git repository");
  const lock = `${indexPath}.lock`;
  let handle;
  try { handle = await fs.promises.open(lock, "wx"); }
  catch (error) {
    if (error.code === "EEXIST") throw new Error(`Another git process seems to be running in this repository (${lock} exists).`, { cause: error });
    throw error;
  }
  // From here on the lock is this attempt's own: every step, the temporary folder's
  // creation included, runs inside the try so a failure closes the handle and removes it.
  let folder = null;
  let replaced = false;
  let failed = false;
  let failure;
  try {
    folder = await fs.promises.mkdtemp(path.join(require("node:os").tmpdir(), "raticode-index-"));
    const privateIndex = path.join(folder, "index");
    const env = { GIT_INDEX_FILE: privateIndex };
    let before = null;
    try { before = await fs.promises.readFile(indexPath); await fs.promises.writeFile(privateIndex, before); }
    catch (error) { if (error.code !== "ENOENT") throw error; }
    const gitlinks = await indexGitlinks(top, runner, env);
    const fromTop = name => path.relative(top, path.resolve(projectRoot, name)).replaceAll("\\", "/");
    const named = relativePaths.filter(name => gitlinks.includes(fromTop(name)));
    const files = relativePaths.filter(name => !named.includes(name));
    if (files.length) {
      const pathspecs = [...files.map(name => `:(literal)${name}`), ...gitlinks.map(link => `:(top,exclude,literal)${link}`)];
      await runner(["-C", projectRoot, "add", "--pathspec-from-file=-", "--pathspec-file-nul"], { env, input: pathspecs.map(spec => `${spec}\0`).join("") });
    }
    if (named.length) {
      await runner(["-C", top, "update-index", "--add", "--remove", "-z", "--stdin"], { env, input: named.map(name => `${fromTop(name)}\0`).join("") });
    }
    const staged = await fs.promises.readFile(privateIndex).catch(() => null);
    if (staged && !(before && staged.equals(before))) {
      await handle.writeFile(staged);
      await handle.sync();
      await handle.close();
      handle = null;
      await fs.promises.rename(lock, indexPath);
      replaced = true;
      gitReadGeneration += 1;
    }
  } catch (error) {
    failed = true;
    failure = error;
  }
  // Every cleanup step runs, and a cleanup failure never hides the error that stopped
  // staging. The handle closes before the lock goes, for Windows.
  const problems = [];
  const settle = async step => { try { await step(); } catch (error) { problems.push(error); } };
  if (handle) await settle(() => handle.close());
  if (!replaced) await settle(() => fs.promises.rm(lock, { force: true }));
  if (folder) await settle(() => fs.promises.rm(folder, { recursive: true, force: true }));
  if (failed) throw failure;
  if (problems.length) throw problems[0];
}

// `git stash push` for the whole repository with every gitlink left out by path, so
// git never looks inside one; a gitlink's staged commit stays where it is.
async function stashWithoutNestedRepositories(root, runner, options) {
  const [gitlinks, nested] = await Promise.all([indexGitlinks(root, runner), nestedRepositorySettings(root, runner)]);
  const pathspecs = gitlinks.length ? ["--", ":/", ...gitlinks.map(link => `:(top,exclude,literal)${link}`)] : [];
  return runner(["-C", root, ...nested.args, "stash", "push", "--quiet", ...options, ...pathspecs], { env: nested.env });
}

async function applyStash(root, runner, stash) {
  const nested = await nestedRepositorySettings(root, runner);
  return runner(["-C", root, ...nested.args, "stash", "apply", "--quiet", "--index", stash], { env: nested.env });
}

async function runGit(args, options = {}) {
  const execFileImpl = options.execFileImpl || execFile;
  const mutates = !isGitRead(args);
  // Raticode's own writes, such as `git config`, can change which commands apply.
  if (mutates) commandOverrideReads.clear();
  const overrides = mutates ? [] : await repositoryCommandOverrides(args, options, execFileImpl);
  if (mutates) gitReadGeneration += 1;
  const command = withoutNestedStatus(args);
  const environment = { ...process.env, ...options.env };
  return new Promise((resolve, reject) => {
    const child = execFileImpl(
      "git",
      // Status/index reads can execute core.fsmonitor even with optional locks
      // disabled. Automatic refreshes must inspect files without running it.
      // `diff.submodule=short` pins git's default against a global `diff.submodule=diff`,
      // which makes a patch diff run `git diff` inside a nested repository whose commit
      // changed, where that repository's own diff programs run.
      // `log.showSignature=false`: a folder's own config could turn on signature checks,
      // so `git log` and `git show` would run its `gpg.program` on a signed commit.
      mutates ? [...MUTATING_SETTINGS, ...command] : ["-c", "core.fsmonitor=false", "-c", "diff.submodule=short", "-c", "status.submoduleSummary=false", "-c", "log.showSignature=false", ...command],
      {
        cwd: options.cwd,
        encoding: options.encoding || "utf8",
        maxBuffer: GIT_OUTPUT_LIMIT,
        windowsHide: true,
        timeout: options.timeout || 120000,
        // The repository's command overrides go in the environment (configEnvironment).
        // GIT_NO_LAZY_FETCH: in a folder whose own config names a promisor remote, a read
        // that needs a missing object would fetch it, running the folder's core.sshCommand
        // (or any transport it names). Automatic reads never fetch; they fail instead.
        // Git older than 2.44 ignores GIT_NO_LAZY_FETCH; GIT_ALLOW_PROTOCOL=none allows no
        // transport, so the fetch fails there too.
        env: { ...environment, ...configEnvironment(overrides, environment), GIT_TERMINAL_PROMPT: "0", ...(!mutates ? { GIT_OPTIONAL_LOCKS: "0", GIT_NO_LAZY_FETCH: "1", GIT_ALLOW_PROTOCOL: "none" } : {}) },
      },
      (error, stdout, stderr) => {
        if (mutates) gitReadGeneration += 1;
        if (error) {
          reject(options.withStderr ? Object.assign(error, { stdout, stderr }) : error);
          return;
        }
        resolve(options.withStderr ? { stdout, stderr } : stdout);
      },
    );
    if (options.input != null && child?.stdin) {
      // Git may exit before reading all of it; its exit code reports that, not EPIPE.
      child.stdin.on("error", () => {});
      child.stdin.end(options.input);
    }
  });
}

function sourceControlStatus(xy) {
  if (["DD", "AU", "UD", "UA", "DU", "AA", "UU"].includes(xy)) return "!";
  if (xy === "??") return "U";
  if (xy === "!!") return "";
  if (xy.includes("D")) return "D";
  if (/[ARC]/.test(xy)) return "A";
  return "M";
}

function parseGitStatus(output = "") {
  const records = String(output).split("\0");
  const entries = [];
  for (let index = 0; index < records.length; index += 1) {
    let record = records[index];
    if (!record || record.startsWith("# ")) continue;
    // v2 has fixed metadata fields, followed by the unquoted path. Keep spaces/newlines.
    if (/^[12u] /.test(record)) {
      const fields = record[0] === "1" ? 8 : record[0] === "2" ? 9 : 10;
      const parts = record.split(" ");
      record = `${parts[1].replaceAll(".", " ")} ${parts.slice(fields).join(" ")}`;
    } else if (record.startsWith("? ")) record = `?? ${record.slice(2)}`;
    else if (record.startsWith("! ")) continue;
    if (record.length < 4) continue;
    const xy = record.slice(0, 2);
    const relativePath = record.slice(3);
    const status = sourceControlStatus(xy);
    const originalPath = /[RC]/.test(xy) ? records[index + 1] : undefined;
    if (status && relativePath) entries.push({ path: relativePath, status,
      indexStatus: xy[0], worktreeStatus: xy[1],
      staged: status !== "!" && xy[0] !== " " && xy !== "??",
      unstaged: status === "!" || xy[1] !== " ",
      ...(originalPath ? { originalPath } : {}),
    });
    if (/[RC]/.test(xy)) index += 1;
  }
  return entries;
}

// "Not a repository" and a missing folder are normal answers. Anything else (git
// missing, "dubious ownership", a lock, a timeout) used to look the same, so say
// why once per folder and reason. The result shape stays the same for callers.
const reportedGitFailures = new Set();
function noteGitFailure(what, projectRoot, error, log = console.warn) {
  const text = String(error?.stderr || error?.message || error || "");
  if (error?.code === "ENOENT" && !/spawn/i.test(text)) return;
  if (/not a git repository|No such file or directory|cannot change to/i.test(text)) return;
  const reason = text.split("\n").map((line) => line.trim()).find(Boolean)?.slice(0, 200) || error?.code || "unknown error";
  const key = `${what}:${projectRoot}:${reason}`;
  if (reportedGitFailures.has(key)) return;
  reportedGitFailures.add(key);
  log(`Git ${what} failed in ${projectRoot}: ${reason}`);
}

// When this repository last fetched, in milliseconds, or null if it never has. Git
// writes FETCH_HEAD in the git folder of the worktree that fetched, while the
// remote-tracking refs it updates are shared, so the newer of this worktree's and the
// main checkout's FETCH_HEAD counts.
async function lastFetchTime(projectRoot, gitDir, runner) {
  try {
    const folders = gitDir
      ? [gitDir, await commonGitDir(gitDir)]
      : String(await runner(["-C", projectRoot, "rev-parse", "--path-format=absolute", "--git-dir", "--git-common-dir"])).trim().split("\n");
    const times = await Promise.all([...new Set(folders.filter(Boolean))].map(folder =>
      fs.promises.stat(path.join(folder, "FETCH_HEAD")).then(info => info.mtimeMs, () => 0)));
    const newest = Math.max(0, ...times);
    return newest ? Math.round(newest) : null;
  } catch { return null; }
}

// Status entries inside the project, with paths relative to it.
function projectEntries(output, root, projectRoot) {
  const projectPrefix = path.relative(root, projectRoot).replaceAll("\\", "/");
  return parseGitStatus(output).flatMap((entry) => {
    if (!projectPrefix) return [entry];
    const prefix = `${projectPrefix}/`;
    return entry.path.startsWith(prefix)
      ? [{ ...entry, path: entry.path.slice(prefix.length), ...(entry.originalPath ? { originalPath: path.relative(projectRoot, path.join(root, entry.originalPath)) } : {}) }]
      : [];
  });
}

async function readGitStatus(projectRoot, options = {}) {
  const runner = options.runGit || runGit;
  try {
    const { root, gitDir } = await repositoryLocation(projectRoot, runner);
    const output = await readPorcelain(projectRoot, runner, true);
    const entries = projectEntries(output, root, projectRoot);
    let branch = "", upstream = "", ahead = null, behind = null;
    for (const record of String(output).split("\0")) {
      if (record.startsWith("# branch.head ")) {
        branch = record.slice(14);
        if (branch === "(detached)") branch = "";
      }
      if (record.startsWith("# branch.upstream ")) upstream = record.slice(18);
      const counts = /^# branch\.ab \+(\d+) -(\d+)$/.exec(record);
      if (counts) { ahead = Number(counts[1]); behind = Number(counts[2]); }
    }
    const { branches, remotes, stashCount, branchesUnavailable } = await readSlowMetadata(projectRoot, branch, runner, options);
    let operation;
    for (const [marker, kind] of [["rebase-merge", "rebase"], ["rebase-apply", "rebase"], ["MERGE_HEAD", "merge"]]) {
      try {
        const markerPath = gitDir ? path.join(gitDir, marker) : String(await runner(["-C", projectRoot, "rev-parse", "--git-path", marker])).trim();
        if (markerPath && fs.existsSync(path.resolve(projectRoot, markerPath))) { operation = kind; break; }
      } catch { /* Optional operation metadata. */ }
    }
    // Only a repository with a remote has a fetch time, null when it never fetched.
    const fetched = remotes.length ? { fetchedAt: await lastFetchTime(projectRoot, gitDir, runner) } : {};
    return { active: true, entries, root, branch, branches, ahead, behind, ...(upstream ? { upstream } : {}), remotes, ...fetched, stashCount, ...(branchesUnavailable ? { branchesUnavailable } : {}), ...(operation ? { operation } : {}) };
  } catch (error) {
    noteGitFailure("status", projectRoot, error, options.log);
    return { active: false, entries: [], root: "" };
  }
}

// Only literal paths from a fresh status snapshot may be mutated. One file or a group
// (Stage all, Unstage all, Discard all): one status read checks every path before
// anything changes, then one git command changes the whole group.
// New files being discarded still go to the OS trash one at a time.
async function changeGitFiles(projectRoot, relativePaths, action, options = {}) {
  const runner = options.runGit || runGit;
  if (!["stage", "unstage", "revert", "revert-staged"].includes(action)) throw new Error("Unknown Git action.");
  if (!Array.isArray(relativePaths) || !relativePaths.length || relativePaths.some(name => typeof name !== "string")) throw new Error("Choose the files to change.");
  const names = [...new Set(relativePaths)];
  // The checks need only the file list, not branches, remotes or stashes.
  const { root } = await repositoryLocation(projectRoot, runner);
  const byPath = new Map(projectEntries(await readPorcelain(projectRoot, runner), root, projectRoot).map(entry => [entry.path, entry]));
  const project = path.resolve(projectRoot);
  const inside = name => path.resolve(projectRoot, name).startsWith(project + path.sep);
  // Every check runs before the first change, so a group is refused whole.
  const entries = names.map((name) => {
    const entry = byPath.get(name);
    if (!entry) throw new Error(`${names.length > 1 ? `${name} is` : "This change is"} no longer present. Refresh source control.`);
    return entry;
  });
  const pathsOf = entry => [entry.path, ...(entry.originalPath && action !== "revert" ? [entry.originalPath] : [])];
  for (const entry of entries) {
    if (!pathsOf(entry).every(inside)) throw new Error("This rename crosses the project boundary. Open the repository root to change it.");
    if (entry.status === "!" && action !== "stage") throw new Error("Resolve this conflict and stage the result, or abort the merge or rebase.");
    if (action === "revert-staged" && entry.unstaged) throw new Error("This file also has unstaged edits. Unstage it first to preserve those edits, or discard the unstaged edits before reverting the staged change.");
    if (action === "stage" && entry.status === "!" && fs.existsSync(path.resolve(projectRoot, entry.path))) {
      const content = (await safeFiles.readFile(path.resolve(projectRoot, entry.path), { maxBytes: GIT_OUTPUT_LIMIT })).toString("utf8");
      if (/^(<{7}|={7}|>{7})(?: |$)/m.test(content)) throw new Error("Remove the conflict markers before marking this file resolved.");
    }
  }
  const pathsFor = group => [...new Set(group.flatMap(pathsOf))];
  // Paths go to git on standard input, so a large group never hits the argument limit.
  const git = (paths, ...args) => runner(["-C", projectRoot, ...args, "--pathspec-from-file=-", "--pathspec-file-nul"], { input: paths.map(name => `:(literal)${name}\0`).join("") });
  if (action === "stage") await stagePaths(projectRoot, pathsFor(entries), runner);
  if (action === "unstage") {
    let hasHead = true;
    try { await runner(["-C", projectRoot, "rev-parse", "--verify", "HEAD"]); } catch { hasHead = false; }
    if (hasHead) await git(pathsFor(entries), "restore", NO_RECURSE, "--staged");
    else await git(pathsFor(entries), "rm", "--cached", "--quiet");
  }
  if (action === "revert" || action === "revert-staged") {
    // New files have no HEAD version: unstage them, then use recoverable OS trash.
    const isNew = entry => entry.indexStatus === "?" || (action === "revert-staged" && entry.indexStatus === "A");
    const created = entries.filter(isNew);
    const tracked = entries.filter(entry => !isNew(entry));
    if (created.length && !options.trashItem) throw new Error("Trash is unavailable for this file.");
    if (tracked.length) {
      if (action === "revert") await git(pathsFor(tracked), "restore", NO_RECURSE, "--worktree");
      else await git(pathsFor(tracked), "restore", NO_RECURSE, "--source=HEAD", "--staged", "--worktree");
    }
    const stagedNew = created.filter(entry => entry.staged);
    if (stagedNew.length) await git(pathsFor(stagedNew), "rm", "--cached", "--quiet");
    for (const entry of created) await options.trashItem(path.resolve(projectRoot, entry.path));
  }
  return readGitStatus(projectRoot, options);
}

// Why one change of a file's diff can't be staged on its own (group "unstaged") or
// unstaged on its own (group "staged"), or "" when it can. Only an edit to a file Git
// already tracks splits into changes; a new, deleted, renamed or conflicted file moves whole.
const NESTED_REPOSITORY_BLOCKER = "This file is in a Git repository inside another one, so Raticode won't change its index: that repository's own hooks would run. Stage it from a terminal in that repository.";

// Why one change of a file in the repository at `root` can't be staged, or "". Writing
// a repository's index runs its post-index-change hooks, and a repository inside
// another one's folder can be one an agent made, with hooks of its own. Only a
// repository with no repository around it, or one sharing the surrounding
// repository's Git folder (a linked worktree such as .worktrees/<name>), is changed.
// With `projectRoot`, the opened project's own repository is changed too, even when
// the project sits inside another repository (a home folder kept in Git): the
// refusal covers only repositories inside the project's repository.
async function nestedRepositoryBlocker(root, runner, projectRoot = "") {
  const parent = path.dirname(root);
  if (parent === root) return "";
  if (projectRoot) {
    try {
      const project = await repositoryLocation(projectRoot, runner);
      const [inner, own] = await Promise.all([fs.promises.realpath(root), fs.promises.realpath(project.root)]);
      if (inner === own) return "";
    } catch {
      // The project isn't in a repository: a repository inside it is judged by what surrounds it.
    }
  }
  let outer;
  try {
    outer = await repositoryLocation(parent, runner);
  } catch {
    return "";
  }
  const commonDir = async (folder) => fs.promises.realpath(path.resolve(folder, String(await runner(["-C", folder, "rev-parse", "--git-common-dir"])).trim()));
  try {
    const [inner, outside] = await Promise.all([commonDir(root), commonDir(outer.root)]);
    return inner === outside ? "" : NESTED_REPOSITORY_BLOCKER;
  } catch {
    return NESTED_REPOSITORY_BLOCKER;
  }
}

function singleChangeBlocker(entry, group) {
  if (!entry) return "This change is no longer present. Refresh source control.";
  if (entry.status === "!") return "Resolve the conflict, then stage the whole file.";
  if (entry.indexStatus === "?") return "Stage the whole file to start tracking it.";
  const side = group === "staged" ? entry.indexStatus : entry.worktreeStatus;
  if (side === " ") return "This change is no longer present. Refresh source control.";
  if (side !== "M") return `${group === "staged" ? "Unstage" : "Stage"} the whole file: it was added, deleted or renamed.`;
  return "";
}

// A patch with the file's header and only the hunk of a `git diff -U0` covering `line`
// on the newer side. Lines stay Git's bytes, "\ No newline at end of file" included.
function singleHunkPatch(diff, line, action) {
  const verb = action === "unstage" ? "Unstage" : "Stage";
  const lines = [];
  for (let start = 0; start < diff.length;) {
    const end = diff.indexOf(0x0a, start);
    lines.push(diff.subarray(start, end < 0 ? diff.length : end + 1));
    start = end < 0 ? diff.length : end + 1;
  }
  const text = item => item.toString("latin1");
  const first = lines.findIndex(item => text(item).startsWith("@@ "));
  const header = first < 0 ? lines : lines.slice(0, first);
  if (header.filter(item => text(item).startsWith("diff --git ")).length > 1) throw new Error("Git compared more than one file. Refresh source control.");
  if (header.some(item => /^(index \S+ 160000|(old|new) mode 160000|new file mode 160000)/.test(text(item)))) throw new Error(`A nested repository can't be split into changes. ${verb} it whole.`);
  if (header.some(item => /^(Binary files |GIT binary patch)/.test(text(item)))) throw new Error(`A binary file can't be split into changes. ${verb} the whole file.`);
  if (first < 0) throw new Error("This change is no longer present. Refresh source control.");
  const hunks = [];
  for (let index = first; index < lines.length; index++) {
    const match = /^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@/.exec(text(lines[index]));
    if (match) hunks.push({ start: Number(match[1]), count: match[2] == null ? 1 : Number(match[2]), lines: [] });
    hunks.at(-1)?.lines.push(lines[index]);
  }
  // A hunk that only deletes lines sits after line `start`; the editor marks it on that line.
  const hunk = hunks.find(item => item.count > 0 && line >= item.start && line < item.start + item.count)
    || hunks.find(item => item.count === 0 && line === Math.max(1, item.start));
  if (!hunk) throw new Error("This change is no longer present. Refresh the diff.");
  const kept = header.filter(item => /^(diff --git |--- |\+\+\+ )/.test(text(item)));
  return Buffer.concat([...kept, ...hunk.lines]);
}

// Stage (or, with "unstage", unstage) the one change of a file's diff that covers
// `line`, counted in the newer side the diff editor shows: the working file for an
// Unstaged diff, the staged file for a Staged one. The patch is cut from Git's own
// `git diff -U0` output for that file and applied to the index alone, so CRLF line
// endings and a missing final newline reach the index byte for byte; the editor's text
// is never used. `git apply` carries the same no-recursion settings as every other
// Source Control change (MUTATING_SETTINGS through runGit).
async function changeGitHunk(targetPath, action, line, options = {}) {
  const runner = options.runGit || runGit;
  if (!["stage", "unstage"].includes(action)) throw new Error("Unknown Git action.");
  if (!Number.isInteger(line) || line < 1) throw new Error("Choose a change first.");
  let directory = path.dirname(targetPath);
  while (!fs.existsSync(directory) && path.dirname(directory) !== directory) directory = path.dirname(directory);
  const { root } = await repositoryLocation(directory, runner);
  const relativePath = path.relative(root, targetPath).replaceAll("\\", "/");
  if (!relativePath || relativePath.startsWith("../") || path.isAbsolute(relativePath)) throw new Error("This file is outside the repository.");
  const nested = await nestedRepositoryBlocker(root, runner, options.projectRoot);
  if (nested) throw new Error(nested);
  const group = action === "stage" ? "unstaged" : "staged";
  const entry = parseGitStatus(await readPorcelain(root, runner)).find(item => item.path === relativePath);
  const blocker = singleChangeBlocker(entry, group);
  if (blocker) throw new Error(blocker);
  const diff = await runner(["-C", root, "diff", ...(group === "staged" ? ["--cached"] : []), "--no-color", "--no-ext-diff", "--no-textconv",
    "--no-relative", "--src-prefix=a/", "--dst-prefix=b/", "--unified=0", "--", `:(literal)${relativePath}`], { encoding: "buffer" });
  const patch = singleHunkPatch(Buffer.isBuffer(diff) ? diff : Buffer.from(String(diff)), line, action);
  await runner(["-C", root, "apply", "--cached", "--unidiff-zero", "--whitespace=nowarn", ...(action === "unstage" ? ["--reverse"] : []), "-"], { input: patch, env: await noIndexHooks(root, runner) });
  return { root };
}

// Writing the index runs the repository's post-index-change hooks. The nested-repository
// refusal can't see every layout an agent can build (a forged `.git` file whose
// `commondir` names the project's Git folder, a project folder that isn't a repository,
// an opened project that is the agent's own repository), so staging one change runs no
// hook at all: no hooks folder, and every `hook.<name>.command` in any config made
// harmless. The whole-file Stage and the Commit button keep the repository's hooks.
// The settings go in the environment (configEnvironment), never `-c key=value`: a hook
// named `a=b` (`hook.a=b.command`) would become the key `hook.a` and keep its command.
const NO_HOOKS_FOLDER = "/dev/null";

async function noIndexHooks(root, runner, environment = process.env) {
  // Exit code 1 means no hook is named in config.
  const named = await Promise.resolve(runner(["-C", root, "config", "-z", "--name-only", "--get-regexp", "^hook\\..+\\.command$"]))
    .then(output => String(output), () => "");
  const keys = [...new Set(named.split("\0").filter(Boolean))];
  return configEnvironment([["core.hooksPath", NO_HOOKS_FOLDER], ...keys.map(key => [key, "true"])], environment);
}

async function switchGitBranch(projectRoot, branch, options = {}) {
  const runner = options.runGit || runGit;
  const snapshot = await readGitStatus(projectRoot, { ...options, forceMetadata: true });
  if (!snapshot.branches?.includes(branch) || branch.startsWith("-")) throw new Error("Choose an existing local branch.");
  try {
    await runner(["-C", projectRoot, "switch", "--quiet", NO_RECURSE, "--no-guess", branch]);
  } catch (error) {
    if (/overwritten|local changes|untracked working tree/i.test(error.message)) {
      return { ...snapshot, switchBlocked: true, requestedBranch: branch,
        notice: "Commit your changes, or stash them before switching branches." };
    }
    throw error;
  }
  return readGitStatus(projectRoot, options);
}

async function gitRepositoryAction(projectRoot, action, value = "", options = {}) {
  if (/^(merge-|rebase-|stash-(list|preview|drop|clear|apply-selected)$|integration-targets$)/.test(action)) {
    return require("./git-integration.cjs").integrationAction(projectRoot, action, value, options);
  }
  if (["branch-cleanup-preview", "branch-cleanup", "branch-cleanup-keep"].includes(action)) {
    return require("./git-cleanup.cjs").branchCleanupAction(projectRoot, action, value, options);
  }
  const runner = options.runGit || runGit;
  const git = (...args) => runner(["-C", projectRoot, ...args]);
  if (action === "commit-diff") {
    if (!value || !/^[0-9a-f]{40,64}$/.test(value.hash)) throw new Error("Choose a valid commit.");
    const metadata = String(await git("show", "--no-patch", "--format=%H%x00%P%x00%s", `${value.hash}^{commit}`, "--"));
    const [hash, parents, subject] = metadata.trimEnd().split("\0");
    const parentHash = parents.split(" ")[0] || "";
    try {
      // NUL-delimited raw records preserve tabs, newlines and non-ASCII filenames.
      // Blob IDs read exactly these revisions, without consulting the index or worktree.
      const raw = String(await git("show", "--format=", "--raw", "-z", "--no-abbrev", "--root", "--diff-merges=first-parent", "--find-renames", "--no-ext-diff", "--no-textconv", "--no-color", hash, "--"));
      const records = raw.split("\0");
      const files = [];
      let totalBytes = 0;
      const readBlob = async (oid, mode) => {
        if (/^0+$/.test(oid)) return "";
        if (mode === "160000") return `Subproject commit ${oid}\n`;
        const content = String(await git("show", "--no-ext-diff", "--no-textconv", oid, "--"));
        totalBytes += Buffer.byteLength(content);
        if (totalBytes > GIT_OUTPUT_LIMIT) throw Object.assign(new Error("Commit content exceeds limit"), { code: "ERR_CHILD_PROCESS_STDIO_MAXBUFFER" });
        return content;
      };
      for (let index = 0; index < records.length && records[index];) {
        const [oldMode, newMode, oldOid, newOid, status] = records[index++].trim().slice(1).split(" ");
        const oldPath = records[index++];
        const newPath = /^[RC]/.test(status) ? records[index++] : oldPath;
        const [original, modified] = await Promise.all([readBlob(oldOid, oldMode), readBlob(newOid, newMode)]);
        const binary = original.includes("\0") || modified.includes("\0");
        files.push({ oldPath, path: newPath, status: status[0], oldMode, newMode, binary,
          submodule: oldMode === "160000" || newMode === "160000",
          original: binary ? null : original, modified: binary ? null : modified });
      }
      return { hash, parentHash, subject, files };
    } catch (error) {
      if (error.code === "ERR_CHILD_PROCESS_STDIO_MAXBUFFER") throw new Error("This commit diff is too large to display in the editor.", { cause: error });
      throw error;
    }
  }
  if (["staged-diff", "reset-soft", "reset-hard", "detach-commit", "branch-commit"].includes(action)) {
    const root = String(await git("rev-parse", "--show-toplevel")).trim();
    if (path.resolve(root) !== path.resolve(projectRoot)) throw new Error("Open the repository root to review all affected changes first.");
  }
  if (action === "staged-diff") {
    const conflicts = String(await git("diff", "--name-only", "--diff-filter=U"));
    if (conflicts.trim()) throw new Error("Resolve and stage conflicts before generating a commit message.");
    const tree = String(await git("write-tree")).trim();
    let diff;
    try {
      diff = String(await git("diff", "--cached", "--no-ext-diff", "--no-textconv", "--no-color"));
    } catch (error) {
      if (error.code === "ERR_CHILD_PROCESS_STDIO_MAXBUFFER") return { tree, inspectStaged: true };
      throw error;
    }
    if (diff.length > 120000) return { tree, inspectStaged: true };
    if (!diff.trim()) throw new Error("Stage changes before generating a commit message.");
    return { diff, tree };
  } else if (["reset-soft", "reset-hard", "detach-commit", "branch-commit"].includes(action)) {
    if (!value || !/^[0-9a-f]{40,64}$/.test(value.hash)) throw new Error("Choose a valid commit.");
    await git("rev-parse", "--verify", `${value.hash}^{commit}`);
    const snapshot = await readGitStatus(projectRoot, { ...options, forceMetadata: true });
    if (snapshot.operation || snapshot.entries.some(entry => entry.status === "!")) throw new Error("Finish or abort the current operation first.");
    if (action.startsWith("reset-")) await git("reset", NO_RECURSE, action === "reset-soft" ? "--soft" : "--hard", value.hash);
    else if (action === "detach-commit") await git("switch", "--quiet", NO_RECURSE, "--detach", value.hash);
    else {
      if (typeof value.branch !== "string" || value.branch.startsWith("-")) throw new Error("Enter a valid branch name.");
      await git("check-ref-format", "--branch", value.branch);
      await git("switch", "--quiet", NO_RECURSE, "-c", value.branch, value.hash);
    }
  } else if (action === "branch-delete" || action === "branch-delete-force") {
    if (typeof value !== "string" || !value || value.startsWith("-")) throw new Error("Choose an existing local branch.");
    await git("check-ref-format", "--branch", value);
    await git("show-ref", "--verify", `refs/heads/${value}`);
    // Even forced deletion refuses branches checked out in any worktree.
    try {
      await runner(["-C", projectRoot, "branch", action === "branch-delete-force" ? "-D" : "--delete", "--", value], { env: { LC_ALL: "C" } });
    } catch (error) {
      if (action === "branch-delete" && /not fully merged/.test(String(error.stderr || error.message))) {
        return { branchDeleteUnmerged: true };
      }
      throw error;
    }
    return readGitStatus(projectRoot, { ...options, forceMetadata: true });
  } else if (action === "commit") {
    if (typeof value !== "string" || !value.trim() || value.length > 72000) throw new Error("Enter a commit message.");
    const repositoryRoot = String(await git("rev-parse", "--show-toplevel")).trim();
    if (path.resolve(repositoryRoot) !== path.resolve(projectRoot)) throw new Error("Open the repository root to review and commit all staged changes.");
    const staged = String(await git("diff", "--cached", "--name-only"));
    if (!staged.trim()) throw new Error("Stage changes before committing.");
    await git("commit", "-m", value);
  } else if (action === "pull") {
    const nested = await nestedRepositorySettings(projectRoot, runner);
    await runner(["-C", projectRoot, ...nested.args, "pull", "--ff-only", NO_RECURSE], { env: nested.env });
  } else if (action === "fetch") {
    // The branch's upstream remote, or every remote for a detached HEAD, a branch with
    // no upstream, or one that tracks another local branch (remote ".").
    const { branch } = await readGitStatus(projectRoot, options);
    const upstream = branch ? String(await git("for-each-ref", "--format=%(upstream:remotename)", `refs/heads/${branch}`)).trim() : "";
    const nested = await nestedRepositorySettings(projectRoot, runner);
    await runner(["-C", projectRoot, ...nested.args, "fetch", "--prune", NO_RECURSE, ...(upstream && upstream !== "." ? ["--", upstream] : ["--all"])], { env: nested.env });
  } else if (action === "push") {
    await git("push", NO_RECURSE);
  } else if (action === "publish") {
    const snapshot = await readGitStatus(projectRoot, { ...options, forceMetadata: true });
    if (!snapshot.branch) throw new Error("Switch to a branch before publishing.");
    const remotes = String(await git("remote")).trim().split("\n").filter(Boolean);
    if (!remotes.includes(value)) throw new Error("Choose an existing remote.");
    await git("push", NO_RECURSE, "--set-upstream", "--", value, `refs/heads/${snapshot.branch}:refs/heads/${snapshot.branch}`);
  } else if (action === "stash-switch") {
    const snapshot = await readGitStatus(projectRoot, { ...options, forceMetadata: true });
    if (!snapshot.branches?.includes(value) || value.startsWith("-")) throw new Error("Choose an existing local branch.");
    // Leave the stash intact even if switching fails. Never pop onto another branch automatically.
    await stashWithoutNestedRepositories(projectRoot, runner, ["--include-untracked", "-m", `Raticode: before switching from ${snapshot.branch} to ${value}`]);
    const result = await switchGitBranch(projectRoot, value, options);
    return { ...result, notice: result.switchBlocked ? result.notice : "Branch switched. Your changes are saved in the stash." };
  } else if (action === "stash-apply") {
    await applyStash(projectRoot, runner, "stash@{0}");
  } else throw new Error("Unknown repository action.");
  return readGitStatus(projectRoot, options);
}

function parseGitHistory(output = "") {
  return String(output)
    .split("\0")
    .filter(Boolean)
    .map((record) => {
      const normalizedRecord = record.replace(/^\n+/, "");
      const [hash = "", shortHash = "", author = "", authoredAt = "", subject = "", message = "", refs = "", parentsAndStats = ""] = normalizedRecord.split("\x1f");
      const [parents = "", ...statLines] = parentsAndStats.split("\n");
      let binaryFiles = 0;
      let insertions = 0;
      let deletions = 0;
      for (const line of statLines) {
        const [added, deleted] = line.split("\t");
        if (added === "-" && deleted === "-") binaryFiles += 1;
        if (/^\d+$/.test(added)) insertions += Number(added);
        if (/^\d+$/.test(deleted)) deletions += Number(deleted);
      }
      return {
        author,
        authoredAt,
        binaryFiles,
        deletions,
        hash,
        insertions,
        message: message.trimEnd(),
        parents: parents.split(" ").filter(Boolean),
        refs,
        shortHash,
        subject,
      };
    })
    .filter((entry) => entry.hash);
}

// For each object name, the commit (or other object) it peels to, or "" when the
// repository doesn't have it. One cat-file run answers all of them.
async function existingObjects(root, names, runner) {
  const asked = names.map(name => (/^[0-9a-f]{40,64}$/.test(name) ? name : ""));
  const query = asked.filter(Boolean);
  if (!query.length) return asked.map(() => "");
  const output = String(await runner(["-C", root, "cat-file", "--batch-check"], { input: query.map(name => `${name}^{}\n`).join("") }));
  const answers = output.split("\n").slice(0, query.length).map(line => line.match(/^([0-9a-f]{40,64}) \S+ \d+$/)?.[1] || "");
  let next = 0;
  return asked.map(name => (name ? answers[next++] || "" : ""));
}

async function readGitHistory(projectRoot, options = {}) {
  const runner = options.runGit || runGit;
  let root;
  try {
    root = String(await runner(["-C", projectRoot, "rev-parse", "--show-toplevel"])).trim();
  } catch (error) {
    noteGitFailure("history", projectRoot, error, options.log);
    return { active: false, commits: [], refs: [], root: "" };
  }
  // Only atoms that don't read the object: a worker's turn keeps its new commits in
  // its own objects folder until it ends, so a branch can point at a commit this
  // repository doesn't have yet, and peeling or walking it would fail the whole read.
  const [refOutput, headHash, headRef] = await Promise.all([
    runner(["-C", root, "for-each-ref", "--format=%(refname)%09%(objectname)%09%(symref)%09%(upstream:short)%09%(upstream:track)", "refs/heads", "refs/remotes", "refs/tags"]),
    runner(["-C", root, "rev-parse", "--verify", "HEAD"]).then(value => String(value).trim(), () => ""),
    runner(["-C", root, "symbolic-ref", "-q", "HEAD"]).then(value => String(value).trim(), () => ""),
  ]);
  const listed = String(refOutput).trim().split("\n").filter(Boolean).map(line => {
    const [id, object, symbolic, upstream = "", tracking = ""] = line.split("\t");
    const type = id.startsWith("refs/heads/") ? "local" : id.startsWith("refs/remotes/") ? "remote" : "tag";
    return { id, name: id.replace(/^refs\/(heads|remotes|tags)\//, ""), object, type, current: id === headRef, symbolic: Boolean(symbolic), upstream, tracking };
  }).filter(ref => !ref.symbolic);
  const found = await existingObjects(root, [...listed.map(ref => ref.object), headHash], runner);
  const head = headHash && found.at(-1) ? headHash : "";
  const refs = [];
  const unavailable = [];
  listed.forEach(({ id, name, type, current, symbolic, upstream, tracking }, index) => {
    if (!found[index]) { unavailable.push({ id, name, type }); return; }
    // A tag names its tag object; the graph places it on the commit it points at.
    refs.push({ id, name, hash: found[index], type, current, symbolic, upstream, upstreamGone: tracking.includes("[gone]"), ahead: Number(tracking.match(/ahead (\d+)/)?.[1] || 0), behind: Number(tracking.match(/behind (\d+)/)?.[1] || 0) });
  });
  const categories = new Set(["local", "remote", "tag"]);
  if (options.refs != null && !Array.isArray(options.refs)) throw new Error("Choose existing history branches or tags.");
  const selected = options.refs == null ? (options.ref ? [options.ref] : null) : [...new Set(options.refs)];
  const missing = new Set(unavailable.map(ref => ref.id));
  if (selected?.some(ref => ref !== "HEAD" && !categories.has(ref) && !missing.has(ref) && !refs.some(item => item.id === ref))) throw new Error("Choose an existing history branch or tag.");
  const limit = Math.min(5000, Math.max(100, Math.trunc(Number(options.limit) || 100)));
  // The commits checked above, not ref names or --branches/--remotes/--tags: a ref
  // deleted or moved since for-each-ref (landing cleanup removes branches) would
  // otherwise fail the whole log with "bad revision". Labels come from the refs list.
  const revisions = [...new Set((selected ?? ["HEAD", ...categories]).flatMap(ref => {
    if (ref === "HEAD") return head ? [head] : [];
    if (categories.has(ref)) return refs.filter(item => item.type === ref).map(item => item.hash);
    return refs.filter(item => item.id === ref).map(item => item.hash);
  }))];
  if (!revisions.length) return { active: true, commits: [], refs, unavailable, head, root, hasMore: false };
  // Through stdin: a repository with thousands of tags would pass the command line limit.
  const output = await runner([
    "-C", root, "log", "--topo-order", `--max-count=${limit + 1}`, "--date=iso-strict", "--numstat", "--diff-merges=first-parent",
    "--pretty=format:%x00%H%x1f%h%x1f%an%x1f%aI%x1f%s%x1f%B%x1f%D%x1f%P", "--stdin", "--",
  ], { input: `${revisions.join("\n")}\n` });
  const commits = parseGitHistory(output);
  const labels = new Map();
  for (const item of refs) {
    if (!labels.has(item.hash)) labels.set(item.hash, []);
    labels.get(item.hash).push(item);
  }
  return { active: true, commits: commits.slice(0, limit).map(commit => ({ ...commit, labels: labels.get(commit.hash) || [], isHead: commit.hash === head })), refs, unavailable, head, root, hasMore: commits.length > limit };
}

function parseGitWorktrees(output = "") {
  const worktrees = [];
  let current = null;
  // Porcelain -z keeps newlines in paths and lock reasons inside their field.
  for (const line of String(output).split("\0")) {
    if (!line) {
      if (current?.path) worktrees.push(current);
      current = null;
      continue;
    }
    const [key, ...rest] = line.split(" ");
    const value = rest.join(" ");
    if (key === "worktree") current = { bare: false, branch: "", detached: false, head: "", locked: false, path: value, prunable: false };
    else if (!current) continue;
    else if (key === "HEAD") current.head = value;
    else if (key === "branch") current.branch = value.replace(/^refs\/heads\//, "");
    else if (key === "bare") current.bare = true;
    else if (key === "detached") current.detached = true;
    else if (key === "locked") current.locked = true;
    else if (key === "prunable") current.prunable = true;
  }
  if (current?.path) worktrees.push(current);
  return worktrees;
}

async function commonGitDir(gitDir) {
  let commonDir = "";
  try { commonDir = (await fs.promises.readFile(path.join(gitDir, "commondir"), "utf8")).trim(); } catch { /* Main worktree. */ }
  return commonDir ? path.resolve(gitDir, commonDir) : gitDir;
}

// Metadata folders for watching. Linked worktrees have their own HEAD and index.
async function readGitLocation(projectRoot, options = {}) {
  const runner = options.runGit || runGit;
  const location = await repositoryLocation(projectRoot, runner);
  const gitDir = location.gitDir || String(await runner(["-C", projectRoot, "rev-parse", "--absolute-git-dir"])).trim();
  return { root: location.root, gitDir, commonDir: await commonGitDir(gitDir) };
}

// Another process changed repository metadata. Cached branch lists must be reread.
function invalidateGitReads() {
  gitReadGeneration += 1;
  commandOverrideReads.clear();
}

async function readGitWorktrees(projectRoot, options = {}) {
  const runner = options.runGit || runGit;
  try {
    const { root, gitDir } = await repositoryLocation(projectRoot, runner);
    const repository = gitDir ? await commonGitDir(gitDir) : root;
    // Share only pending reads. Every later listing sees externally changed worktrees.
    const reads = runnerMap(worktreeReads, runner);
    const key = `${gitReadGeneration}:${repository}`;
    let pending = reads.get(key);
    if (!pending) {
      pending = Promise.resolve().then(() => runner(["-C", root, "worktree", "list", "--porcelain", "-z"]))
        .finally(() => { if (reads.get(key) === pending) reads.delete(key); });
      reads.set(key, pending);
    }
    const output = await pending;
    return {
      active: true,
      root,
      worktrees: parseGitWorktrees(output).filter((worktree) => fs.existsSync(worktree.path)),
    };
  } catch (error) {
    noteGitFailure("worktree list", projectRoot, error, options.log);
    return { active: false, root: "", worktrees: [] };
  }
}

async function addGitWorktree(projectRoot, targetPath, branch, options = {}) {
  const runner = options.runGit || runGit;
  const args = ["-C", projectRoot, "worktree", "add"];
  if (typeof branch !== "string" || branch.startsWith("-")) throw new Error("Invalid branch name.");
  await runner(["check-ref-format", "--branch", branch]);
  if (options.startPoint) {
    if (!/^[0-9a-f]{40,64}$/.test(options.startPoint) || !options.createBranch) throw new Error("Choose a commit and a new branch for the worktree.");
    await runner(["-C", projectRoot, "rev-parse", "--verify", `${options.startPoint}^{commit}`]);
  }
  if (options.createBranch === true) args.push("-b", branch);
  args.push(targetPath);
  if (options.startPoint) args.push(options.startPoint);
  if (options.createBranch !== true && branch) args.push(branch);
  gitReadGeneration += 1;
  await runner(args);
  gitReadGeneration += 1;
  return readGitWorktrees(projectRoot, options);
}

async function removeGitWorktree(projectRoot, targetPath, options = {}) {
  const runner = options.runGit || runGit;
  gitReadGeneration += 1;
  if (fs.existsSync(targetPath)) {
    const args = ["-C", projectRoot, "worktree", "remove"];
    if (options.force === true) args.push("--force");
    try {
      await runner([...args, targetPath]);
    } catch (error) {
      if (options.force !== true && /contains modified or untracked files/i.test(String(error.stderr || error.message))) {
        return { requiresForce: true };
      }
      throw error;
    }
  } else {
    await runner(["-C", projectRoot, "worktree", "prune", "--expire", "now"]);
  }
  gitReadGeneration += 1;
  return readGitWorktrees(projectRoot, options);
}

function parseGitDiffHunks(output = "") {
  const hunks = [];
  for (const line of String(output).split("\n")) {
    const match = line.match(/^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@/);
    if (!match) continue;
    const startLine = Number(match[1]);
    const lineCount = match[2] == null ? 1 : Number(match[2]);
    hunks.push({
      endLine: lineCount > 0 ? startLine + lineCount - 1 : Math.max(1, startLine),
      startLine: Math.max(1, startLine),
    });
  }
  return hunks;
}

const baselineCache = new Map();
let baselineCacheBytes = 0;
const BASELINE_CACHE_LIMIT = 16 * 1024 * 1024;

async function baselineRevision(gitDir, targetPath) {
  let commonDir = gitDir;
  try { commonDir = path.resolve(gitDir, (await fs.promises.readFile(path.join(gitDir, "commondir"), "utf8")).trim()); } catch { /* Ordinary repository. */ }
  const head = await fs.promises.readFile(path.join(gitDir, "HEAD"), "utf8");
  const ref = head.startsWith("ref: ") ? path.join(commonDir, head.slice(5).trim()) : path.join(gitDir, "HEAD");
  const stamps = await Promise.all([targetPath, path.join(gitDir, "index"), ref, path.join(commonDir, "packed-refs")].map(async (file) => {
    try { const s = await fs.promises.stat(file, { bigint: true }); return `${s.dev}:${s.ino}:${s.size}:${s.mtimeNs}:${s.ctimeNs}`; }
    catch (error) { if (error.code === "ENOENT") return "missing"; throw error; }
  }));
  return `${gitReadGeneration}:${head}:${stamps.join("|")}`;
}

async function readGitFileBaseline(targetPath, options = {}) {
  const runner = options.runGit || runGit;
  // Deleted folders may no longer exist; locate the nearest existing ancestor.
  let directory = path.dirname(targetPath);
  while (!fs.existsSync(directory) && path.dirname(directory) !== directory) directory = path.dirname(directory);
  try {
    const { root, gitDir } = await repositoryLocation(directory, runner);
    const relativePath = path.relative(root, targetPath).replaceAll("\\", "/");
    if (!relativePath || relativePath.startsWith("../")) return { changed: false, content: "", hunks: [], tracked: false };
    const git = (...args) => runner(["-C", root, ...args]);
    const status = parseGitStatus(await readPorcelain(root, runner));
    const entry = status.find((item) => item.path === relativePath);
    const group = options.group;
    const cacheKey = `${root}:${targetPath}:${group || ""}:${options.projectRoot || ""}`;
    const revision = gitDir ? `${await baselineRevision(gitDir, targetPath)}:${JSON.stringify(entry)}` : null;
    const cached = baselineCache.get(cacheKey);
    if (revision && cached?.revision === revision) return structuredClone(cached.result);
    const original = entry?.status === "!" ? `:2:${relativePath}` : group === "unstaged" ? `:${relativePath}` : `HEAD:${entry?.originalPath || relativePath}`;
    const readVersion = async (spec) => {
      try { const output = await runner(["-C", root, "show", spec], { encoding: "buffer" }); return Buffer.isBuffer(output) ? output : Buffer.from(String(output)); }
      catch { return Buffer.alloc(0); }
    };
    const deleted = !fs.existsSync(targetPath);
    // These reads share the same baseline revision, but none needs another's output.
    const [originalBytes, incomingBytes, modifiedBytes, diff] = await Promise.all([
      readVersion(original),
      entry?.status === "!" ? readVersion(`:3:${relativePath}`) : null,
      (async () => {
        if (group === "staged") return readVersion(`:${relativePath}`);
        if (deleted) return Buffer.alloc(0);
        return safeFiles.readFile(targetPath, { maxBytes: GIT_OUTPUT_LIMIT });
      })(),
      (async () => {
        try {
          return String(await git("diff", ...(group === "staged" ? ["--cached"] : group === "unstaged" ? [] : ["HEAD"]), "--no-color", "--no-ext-diff", "--no-textconv", "--unified=0", "--", `:(literal)${relativePath}`));
        } catch { return ""; /* New repository. */ }
      })(),
    ]);
    const content = originalBytes.toString("utf8");
    const modifiedContent = modifiedBytes.toString("utf8");
    const binary = originalBytes.includes(0) || modifiedBytes.includes(0) || /\.(avif|png|jpe?g|gif|webp|ico|bmp|pdf)$/i.test(relativePath);
    // An Unstaged or Staged diff says whether "Stage this change" or "Unstage this change" applies, and if not, why.
    const changeBlocker = group === "unstaged" || group === "staged"
      ? { changeBlocker: (await nestedRepositoryBlocker(root, runner, options.projectRoot)) || (binary ? `A binary file can't be split into changes. ${group === "staged" ? "Unstage" : "Stage"} the whole file.` : singleChangeBlocker(entry, group)) } : {};
    const result = { ...changeBlocker, ...(entry?.status === "!" ? { conflict: true, incomingContent: incomingBytes.toString("utf8") } : {}), changed: Boolean(entry && (group ? entry[group] : true)) || !originalBytes.equals(modifiedBytes), content: binary ? "" : content, modifiedContent: binary ? "" : modifiedContent, deleted, hunks: parseGitDiffHunks(diff), tracked: Boolean(entry) || content.length > 0,
      ...(binary ? { binary: true, originalBytes: originalBytes.length, modifiedBytes: modifiedBytes.length,
        originalData: originalBytes.toString("base64"), modifiedData: modifiedBytes.toString("base64") } : {}) };
    if (revision && revision === `${await baselineRevision(gitDir, targetPath)}:${JSON.stringify(entry)}`) {
      const bytes = Buffer.byteLength(JSON.stringify(result), "utf8");
      if (cached) { baselineCacheBytes -= cached.bytes; baselineCache.delete(cacheKey); }
      if (bytes <= BASELINE_CACHE_LIMIT) {
        while (baselineCache.size && (baselineCacheBytes + bytes > BASELINE_CACHE_LIMIT || baselineCache.size >= 64)) {
          const key = baselineCache.keys().next().value;
          baselineCacheBytes -= baselineCache.get(key).bytes;
          baselineCache.delete(key);
        }
        baselineCache.set(cacheKey, { revision, result: structuredClone(result), bytes });
        baselineCacheBytes += bytes;
      }
    }
    return result;
  } catch (error) {
    noteGitFailure("file comparison", targetPath, error, options.log);
    return { changed: false, content: "", hunks: [], tracked: false };
  }
}

module.exports = {
  gitRepositoryAction,
  changeGitFiles,
  changeGitHunk,
  switchGitBranch,
  parseGitStatus,
  parseGitDiffHunks,
  parseGitHistory,
  readGitFileBaseline,
  parseGitWorktrees,
  invalidateGitReads,
  readGitHistory,
  readGitLocation,
  readGitStatus,
  readGitBranches,
  readGitWorktrees,
  addGitWorktree,
  removeGitWorktree,
  parseRepositoryCommandConfig,
  runGit,
  sourceControlStatus,
  applyStash,
  nestedRepositorySettings,
  MUTATING_SETTINGS,
  NO_RECURSE,
};
