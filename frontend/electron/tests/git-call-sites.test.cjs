// The desktop's counterpart of tests/unit/test_git_repository_programs.py.
//
// A worker can write .git/config and .gitattributes in a checkout it edits. Git run on
// that checkout without Raticode's settings can start a filesystem monitor, a filter or
// a diff program the worker named there, outside any sandbox. git-status.cjs runGit adds
// those settings to every command, so Electron code runs git only through runGit, apart
// from the few read-only calls listed in ALLOWED below, each with the reason it is safe.
//
// Part 1 reads every non-test .cjs, .js and .mjs file under frontend/electron and fails
// on a call that runs git anywhere else, naming the file and line.
// Part 2 runs each Source Control change on a scratch repository through runGit with a
// recording execFileImpl and checks that every git command that changes the repository
// starts with MUTATING_SETTINGS, and every other one is a read.
require("./test-tmp.cjs");
const assert = require("node:assert/strict");
const childProcess = require("node:child_process");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { test } = require("node:test");
const { MUTATING_SETTINGS, changeGitFiles, changeGitHunk, gitRepositoryAction, runGit, switchGitBranch } = require("../git-status.cjs");

const ELECTRON = path.join(__dirname, "..");

// ---------------------------------------------------------------------------------
// Part 1: where Electron code runs git.

// A call counts when its first argument names the git program, whatever the callee is
// called: child_process functions reach git under other names too (promisify(execFile)
// as `run`, options.execFileImpl, a destructured `spawn: spawnProcess`). The program is
// the string "git" (or a path ending in git or git.exe), a shell command starting with
// it for exec, or a variable whose value is one of those.
const GIT_PROGRAM = /^\s*(?:[^\s"'`]*[\\/])?git(?:\.[eE][xX][eE])?(?:\s|$)/;

// Each allowed site is one call, found by its file and the named function around it.
// `needs` are texts the call must still contain, so an allowed read can't quietly lose
// the setting that makes it safe.
const ALLOWED = [
  {
    file: "git-status.cjs", owner: "runGit", needs: ["MUTATING_SETTINGS", "\"core.fsmonitor=false\"", "\"diff.submodule=short\""],
    reason: "The one runner. It adds MUTATING_SETTINGS to every change and the read settings, the repository's command overrides and GIT_OPTIONAL_LOCKS=0 to every read.",
  },
  {
    file: "git-status.cjs", owner: "repositoryCommandOverrides", needs: ["\"config\"", "\"--show-scope\"", "\"--get-regexp\""],
    reason: "runGit's own read of which commands the repository names, so runGit can blank them. `git config --get-regexp` reads config files and runs nothing.",
  },
  {
    file: "project-search.cjs", owner: "scanProject", needs: ["\"core.fsmonitor=false\"", "\"ls-files\""],
    reason: "Project search's file list. ls-files with core.fsmonitor=false reads the index and the folder; it runs no filter, and it ignores submodule.recurse, so it never enters a nested repository.",
  },
  {
    file: "project-search.cjs", owner: "listProjectFiles", needs: ["\"core.fsmonitor=false\"", "\"ls-files\""],
    reason: "Quick Open's file list. The same ls-files read as project search: core.fsmonitor=false, no filter, no nested repository.",
  },
];

let espreeModule;
async function parse(text, file) {
  espreeModule ||= await import("espree");
  const kinds = file.endsWith(".cjs") ? ["commonjs"] : file.endsWith(".mjs") ? ["module"] : ["module", "script"];
  let failure;
  for (const sourceType of kinds) {
    try { return espreeModule.parse(text, { ecmaVersion: "latest", sourceType, loc: true, range: true }); }
    catch (error) { failure = error; }
  }
  throw new Error(`${file} could not be read as JavaScript, so its git calls can't be checked: ${failure.message}`);
}

function walk(node, visit, ancestors = []) {
  if (!node || typeof node.type !== "string") return;
  visit(node, ancestors);
  ancestors.push(node);
  for (const key of espreeModule.VisitorKeys[node.type] || []) {
    const child = node[key];
    if (Array.isArray(child)) for (const item of child) walk(item, visit, ancestors);
    else walk(child, visit, ancestors);
  }
  ancestors.pop();
}

function isGitValue(node, names) {
  if (!node) return false;
  if (node.type === "Literal") return typeof node.value === "string" && GIT_PROGRAM.test(node.value);
  if (node.type === "TemplateLiteral") return GIT_PROGRAM.test(node.quasis[0].value.cooked ?? "");
  if (node.type === "Identifier") return names.has(node.name);
  if (node.type === "LogicalExpression") return isGitValue(node.left, names) || isGitValue(node.right, names);
  if (node.type === "ConditionalExpression") return isGitValue(node.consequent, names) || isGitValue(node.alternate, names);
  return false;
}

// The nearest named function around a node: a declaration's name, or the variable,
// property or method an unnamed function is stored in. Unnamed callbacks are skipped.
function ownerName(ancestors, text) {
  for (let index = ancestors.length - 1; index >= 0; index -= 1) {
    const node = ancestors[index];
    if (!/Function/.test(node.type)) continue;
    if (node.id?.name) return node.id.name;
    const parent = ancestors[index - 1];
    if (parent?.type === "VariableDeclarator" && parent.id.type === "Identifier") return parent.id.name;
    if ((parent?.type === "Property" || parent?.type === "MethodDefinition") && parent.key.type === "Identifier") return parent.key.name;
    if (parent?.type === "AssignmentExpression") return text.slice(...parent.left.range);
  }
  return "(top level)";
}

// Every call in `text` whose first argument is the git program.
async function gitCallSites(text, file = "probe.cjs") {
  const tree = await parse(text, file);
  // Names that hold the git program: `const GIT = "git"`, `program = process.env.GIT || "git"`.
  const names = new Set();
  let grew = true;
  while (grew) {
    grew = false;
    walk(tree, (node) => {
      const [target, value] = node.type === "VariableDeclarator" ? [node.id, node.init]
        : node.type === "AssignmentPattern" || node.type === "AssignmentExpression" ? [node.left, node.right] : [];
      if (target?.type === "Identifier" && !names.has(target.name) && isGitValue(value, names)) { names.add(target.name); grew = true; }
    });
  }
  const sites = [];
  walk(tree, (node, ancestors) => {
    if (node.type !== "CallExpression" || !isGitValue(node.arguments[0], names)) return;
    sites.push({ line: node.loc.start.line, owner: ownerName(ancestors, text), text: text.slice(...node.range) });
  });
  return sites;
}

function sourceFiles(directory = ELECTRON) {
  const files = [];
  for (const entry of fs.readdirSync(directory, { withFileTypes: true })) {
    const target = path.join(directory, entry.name);
    if (entry.isDirectory()) {
      if (entry.name !== "tests" && entry.name !== "node_modules") files.push(...sourceFiles(target));
    } else if (/\.(?:c|m)?js$/.test(entry.name) && !/\.test\.(?:c|m)?js$/.test(entry.name)) files.push(target);
  }
  return files.sort();
}

test("Electron code runs git only through runGit and the listed read-only calls", async () => {
  const files = sourceFiles();
  assert.ok(files.some(file => file.endsWith(`${path.sep}git-status.cjs`)) && files.some(file => file.endsWith(`${path.sep}main.js`)), "the scan reads the Electron sources");
  const problems = [];
  const used = new Map(ALLOWED.map(entry => [entry, 0]));
  for (const file of files) {
    const relative = path.relative(ELECTRON, file).replaceAll("\\", "/");
    for (const site of await gitCallSites(fs.readFileSync(file, "utf8"), file)) {
      const where = `frontend/electron/${relative}:${site.line}`;
      const entry = ALLOWED.find(item => item.file === relative && item.owner === site.owner);
      if (!entry) {
        problems.push(`${where} runs git in ${site.owner}() outside runGit. Run it through runGit in git-status.cjs, which adds Raticode's git settings, or add the site to ALLOWED in electron/tests/git-call-sites.test.cjs with the reason it is safe.`);
        continue;
      }
      used.set(entry, used.get(entry) + 1);
      for (const need of entry.needs) if (!site.text.includes(need)) problems.push(`${where}: the allowed git call in ${site.owner}() no longer passes ${need}.`);
    }
  }
  for (const [entry, count] of used) {
    if (count === 0) problems.push(`ALLOWED lists a git call in ${entry.file} ${entry.owner}() that is no longer there. Remove the entry.`);
    if (count > 1) problems.push(`frontend/electron/${entry.file} ${entry.owner}() runs git ${count} times; ALLOWED covers one call there. Route the new one through runGit.`);
  }
  if (problems.length) assert.fail(problems.join("\n"));
  for (const entry of ALLOWED) assert.ok(entry.reason.length > 40, `${entry.file} ${entry.owner}() needs a written reason`);
});

test("the scan finds git under any name and on the right line, but not other programs", async () => {
  const code = [
    "const { execFile, spawn: spawnProcess } = require(\"node:child_process\");", // 1
    "const run = require(\"node:util\").promisify(execFile);",
    "const GIT = \"git\";",
    "const program = process.env.RATICODE_GIT || \"git\";",
    "function planted() { execFile(\"git\", [\"status\"]); }", // 5
    "async function aliased() { await run('git', ['log']); }",
    "const viaConstant = () => spawnProcess(GIT, [\"fetch\"]);",
    "function fromEnvironment(options) { options.execFileImpl(program, []); }",
    "require(\"node:child_process\").execSync(`git status --porcelain`);",
    "function absolute() { execFile(\"/usr/bin/git\", [\"add\", \".\"]); }", // 10
    "execFile(\"busctl\", [\"--user\"]);",
    "log.write(\"warn\", \"git\", \"Git failed\");",
    "execFile(\"github-cli\", []);",
    "log(`Git status failed in ${root}`);",
    "const word = \"git\".length;",
  ].join("\n");
  const sites = await gitCallSites(code);
  assert.deepEqual(sites.map(site => [site.line, site.owner]), [
    [5, "planted"], [6, "aliased"], [7, "viaConstant"], [8, "fromEnvironment"], [9, "(top level)"], [10, "absolute"],
  ]);
  assert.deepEqual(await gitCallSites("export function f() { return spawn(\"git\", []); }\n", "probe.mjs").then(found => found.map(site => site.line)), [1]);
});

// ---------------------------------------------------------------------------------
// Part 2: every Source Control change carries MUTATING_SETTINGS.

const READ_SETTINGS = ["-c", "core.fsmonitor=false", "-c", "diff.submodule=short", "-c", "status.submoduleSummary=false"];
const READS = new Set(["status", "rev-parse", "for-each-ref", "rev-list", "show", "diff", "log", "check-ref-format", "cat-file", "ls-files", "grep"]);

// The git command and the word after it, past -C, -c and --config-env options.
function command(args) {
  let index = 0;
  while (index < args.length) {
    if (args[index] === "-C" || args[index] === "-c") index += 2;
    else if (String(args[index]).startsWith("--config-env=")) index += 1;
    else break;
  }
  return args.slice(index);
}

function isRead(args) {
  const [name, next] = command(args);
  return READS.has(name)
    || (name === "branch" && next === "--show-current")
    || (name === "remote" && next === undefined)
    || (name === "stash" && ["list", "show"].includes(next))
    || (name === "worktree" && next === "list")
    || (name === "config" && command(args).some(arg => arg === "--get-all" || arg === "--get-regexp"));
}

const startsWith = (args, prefix) => prefix.every((value, index) => args[index] === value);

// runGit with an execFileImpl that records each git command and runs it for real.
function recordingGit() {
  const commands = [];
  const execFileImpl = (file, args, options, callback) => {
    commands.push({ file, args });
    return childProcess.execFile(file, args, options, callback);
  };
  return { commands, runGit: (args, extra = {}) => runGit(args, { ...extra, execFileImpl }) };
}

const plain = (cwd, ...args) => childProcess.execFileSync("git", ["-C", cwd, ...args], { encoding: "utf8", stdio: "pipe" }).trim();

function scratchRepository() {
  const root = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), "raticode-git-call-sites-")));
  plain(root, "init", "-b", "main");
  plain(root, "config", "user.name", "Test");
  plain(root, "config", "user.email", "test@example.invalid");
  plain(root, "config", "commit.gpgsign", "false");
  fs.writeFileSync(path.join(root, "tracked.txt"), "one\ntwo\nthree\n");
  plain(root, "add", "tracked.txt");
  plain(root, "commit", "-m", "Initial");
  plain(root, "switch", "-c", "other");
  fs.writeFileSync(path.join(root, "other.txt"), "from other\n");
  plain(root, "add", "other.txt");
  plain(root, "commit", "-m", "Other");
  plain(root, "switch", "main");
  return root;
}

const edit = (root, text = "one\nTWO\nthree\n") => fs.writeFileSync(path.join(root, "tracked.txt"), text);
const head = (root, ref = "HEAD") => plain(root, "rev-parse", ref);

// Each Source Control change: what sets it up, the call the app makes, and the git
// commands (and first words after them) it must run with MUTATING_SETTINGS.
const ACTIONS = [
  { name: "stage", changes: ["add"],
    run: (root, options) => { fs.writeFileSync(path.join(root, "new.txt"), "new\n"); return changeGitFiles(root, ["new.txt"], "stage", options); } },
  { name: "unstage", changes: ["restore"],
    run: (root, options) => { edit(root); plain(root, "add", "tracked.txt"); return changeGitFiles(root, ["tracked.txt"], "unstage", options); } },
  { name: "restore (Discard changes)", changes: ["restore"],
    run: (root, options) => { edit(root); return changeGitFiles(root, ["tracked.txt"], "revert", options); } },
  { name: "discard a staged change", changes: ["restore", "rm"],
    run: (root, options) => {
      edit(root);
      fs.writeFileSync(path.join(root, "fresh.txt"), "fresh\n");
      plain(root, "add", "tracked.txt", "fresh.txt");
      return changeGitFiles(root, ["tracked.txt", "fresh.txt"], "revert-staged", { ...options, trashItem: async target => fs.rmSync(target) });
    } },
  { name: "stage and unstage one change", changes: ["apply"],
    run: async (root, options) => {
      edit(root);
      await changeGitHunk(path.join(root, "tracked.txt"), "stage", 2, options);
      return changeGitHunk(path.join(root, "tracked.txt"), "unstage", 2, options);
    } },
  { name: "switch", changes: ["switch"], run: (root, options) => switchGitBranch(root, "other", options) },
  { name: "stash-switch", changes: ["stash push", "switch"],
    run: (root, options) => { edit(root); return gitRepositoryAction(root, "stash-switch", "other", options); } },
  { name: "stash-apply", changes: ["stash apply"],
    run: (root, options) => { edit(root); plain(root, "stash", "push", "--quiet"); return gitRepositoryAction(root, "stash-apply", "", options); } },
  { name: "reset", changes: ["reset"],
    run: async (root, options) => {
      const initial = head(root, "other~1");
      await gitRepositoryAction(root, "reset-soft", { hash: head(root) }, options);
      return gitRepositoryAction(root, "reset-hard", { hash: initial }, options);
    } },
  { name: "merge", changes: ["merge"],
    run: (root, options) => gitRepositoryAction(root, "merge-branch",
      { source: "other", target: "main", strategy: "no-ff", sourceHash: head(root, "other"), targetHash: head(root, "main") }, options) },
  { name: "rebase", changes: ["switch", "rebase"],
    run: (root, options) => {
      plain(root, "switch", "--quiet", "-c", "topic", "main");
      fs.writeFileSync(path.join(root, "topic.txt"), "topic\n");
      plain(root, "add", "topic.txt");
      plain(root, "commit", "--quiet", "-m", "Topic");
      plain(root, "switch", "--quiet", "main");
      return gitRepositoryAction(root, "rebase-branch",
        { source: "topic", target: "other", sourceHash: head(root, "topic"), targetHash: head(root, "other") }, options);
    } },
  { name: "detach-commit", changes: ["switch"], run: (root, options) => gitRepositoryAction(root, "detach-commit", { hash: head(root, "other") }, options) },
  { name: "branch-commit", changes: ["switch"],
    run: (root, options) => gitRepositoryAction(root, "branch-commit", { hash: head(root, "other"), branch: "from-commit" }, options) },
  { name: "branch-delete", changes: ["branch"], run: (root, options) => gitRepositoryAction(root, "branch-delete-force", "other", options) },
];

test("MUTATING_SETTINGS keeps fsmonitor, nested diff programs and submodule recursion off", () => {
  const settings = [];
  for (let index = 0; index < MUTATING_SETTINGS.length; index += 2) {
    assert.equal(MUTATING_SETTINGS[index], "-c");
    settings.push(MUTATING_SETTINGS[index + 1]);
  }
  for (const needed of ["core.fsmonitor=false", "diff.submodule=short", "submodule.recurse=false"]) assert.ok(settings.includes(needed), `MUTATING_SETTINGS sets ${needed}`);
});

for (const action of ACTIONS) {
  test(`Source Control ${action.name}: every git change starts with MUTATING_SETTINGS`, async () => {
    const root = scratchRepository();
    try {
      const { commands, runGit: recorded } = recordingGit();
      const result = await action.run(root, { runGit: recorded });
      assert.ok(!result?.error, `${action.name} failed: ${result?.error}`);
      assert.ok(commands.every(({ file }) => file === "git"));
      const problems = [];
      for (const { args } of commands) {
        if (startsWith(args, MUTATING_SETTINGS)) continue;
        // runGit's own read of the repository's command settings (ALLOWED above).
        if (args[0] === "-C" && args[2] === "config" && args.includes("--show-scope")) continue;
        if (startsWith(args, READ_SETTINGS) && isRead(args)) continue;
        problems.push(`git ${args.join(" ")}`);
      }
      assert.deepEqual(problems, [], `${action.name} ran git commands that change the repository without MUTATING_SETTINGS`);
      for (const name of action.changes) {
        const words = name.split(" ");
        const runs = commands.filter(({ args }) => words.every((word, index) => command(args)[index] === word));
        assert.ok(runs.length, `${action.name} ran git ${name}; it ran:\n${commands.map(({ args }) => args.join(" ")).join("\n")}`);
        for (const { args } of runs) assert.ok(startsWith(args, MUTATING_SETTINGS), `git ${args.join(" ")} starts with MUTATING_SETTINGS`);
      }
    } finally { fs.rmSync(root, { recursive: true, force: true }); }
  });
}

// The named exception: the Commit button runs the repository's hooks and signing on
// purpose, since the user presses it. It still gets MUTATING_SETTINGS, and nothing
// turns hooks or signing off.
test("Source Control commit keeps the repository's hooks and signing, and still starts with MUTATING_SETTINGS", async () => {
  const root = scratchRepository();
  try {
    edit(root);
    plain(root, "add", "tracked.txt");
    const { commands, runGit: recorded } = recordingGit();
    await gitRepositoryAction(root, "commit", "Edit tracked", { runGit: recorded });
    assert.equal(plain(root, "log", "-1", "--format=%s"), "Edit tracked");
    const commits = commands.filter(({ args }) => command(args)[0] === "commit");
    assert.equal(commits.length, 1);
    const [{ args }] = commits;
    assert.ok(startsWith(args, MUTATING_SETTINGS), `git ${args.join(" ")} starts with MUTATING_SETTINGS`);
    assert.ok(!args.some(arg => /hooksPath|gpgsign|^--no-verify$|^--no-gpg-sign$|^-n$/i.test(arg)), `the Commit button keeps hooks and signing: git ${args.join(" ")}`);
  } finally { fs.rmSync(root, { recursive: true, force: true }); }
});
