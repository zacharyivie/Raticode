require("./test-tmp.cjs");
const test = require("node:test");
const assert = require("node:assert/strict");
const { spawnSync } = require("node:child_process");
const fs = require("node:fs");
const path = require("node:path");
const { tempFolder } = require("./temp-folder.cjs");
const { backgroundLaunch } = require("./background-display.cjs");
const { checkUnchanged, commandFiles, resolveProgram, reviewTaskCommand } = require("../task-command.cjs");

test("command review refuses hidden text, shell syntax and extra whitespace before opening", async () => {
  for (const command of ["echo ok\n", "echo ok\nbye", "echo \u202eok", "echo a\0", "echo a\u200b", "echo a\u00a0b", "echo a\tb",
    "echo  ok", " echo ok", "echo ok ", "echo " + "a".repeat(176), "echo ok;id", "echo $(id)", "echo 'x'", "echo a|b", ["echo"]]) {
    await assert.rejects(reviewTaskCommand({ command }, {}), /single plain command/);
  }
});

test("a program a worker put in a project is never the one a bare name runs", { skip: process.platform === "win32" }, () => {
  const root = fs.realpathSync(tempFolder("task-program-"));
  const home = path.join(root, "home");
  const plant = (folder, name = "gh") => {
    fs.mkdirSync(folder, { recursive: true });
    fs.writeFileSync(path.join(folder, name), "#!/bin/sh\n", { mode: 0o755 });
    return folder;
  };
  const checkout = path.join(home, "Projects", "app");
  fs.mkdirSync(path.join(checkout, ".git"), { recursive: true });
  const venv = path.join(home, "envs", "tools");
  fs.mkdirSync(venv, { recursive: true });
  fs.writeFileSync(path.join(venv, "pyvenv.cfg"), "");
  // A home folder kept in Git doesn't rule out the user's own programs in it.
  fs.mkdirSync(path.join(home, ".git"), { recursive: true });
  const planted = [plant(path.join(checkout, "bin")), plant(path.join(checkout, "frontend", "node_modules", ".bin")),
    plant(path.join(home, "node_modules", ".bin")), plant(path.join(venv, "bin"))];
  const own = plant(path.join(home, ".local", "bin"));
  const linked = path.join(root, "linked");
  fs.symlinkSync(planted[0], linked);
  const env = { PATH: [...planted, linked, "relative/bin", "", own].join(path.delimiter), HOME: home };
  const found = resolveProgram("gh", { env, home });
  assert.equal(found.file, path.join(own, "gh"));
  assert.equal(found.env.PATH, own, "the program gets the same safe PATH");
  assert.equal(found.env.HOME, home);
  assert.equal(resolveProgram(path.join(own, "gh"), { env, home }).file, path.join(own, "gh"));
  assert.throws(() => resolveProgram("gh", { env: { PATH: planted.join(path.delimiter) }, home }), /couldn’t find the program gh outside your projects/);
  assert.throws(() => resolveProgram("/no/such/program", { env, home }), /couldn’t find/);
});

test("programs in a version manager's or Homebrew's own Git clone still run, with that folder on their PATH", { skip: process.platform === "win32" }, (t) => {
  const root = fs.realpathSync(tempFolder("task-tools-"));
  const home = path.join(root, "home");
  const install = (folder, ...names) => {
    fs.mkdirSync(folder, { recursive: true });
    for (const name of names) fs.writeFileSync(path.join(folder, name), "#!/usr/bin/env node\n", { mode: 0o755 });
    return folder;
  };
  const clone = (folder) => {
    fs.mkdirSync(path.join(folder, ".git"), { recursive: true });
    return folder;
  };
  const run = (program, folders, extra = {}) => resolveProgram(program, { env: { PATH: folders.join(path.delimiter), ...extra }, home });
  const checkout = clone(path.join(home, "Projects", "app"));
  fs.mkdirSync(path.join(checkout, ".venv"));
  fs.writeFileSync(path.join(checkout, ".venv", "pyvenv.cfg"), "");
  // npm run from a checkout puts these first, as on the developer's computer.
  const project = [install(path.join(checkout, ".venv", "bin"), "codex"), install(path.join(checkout, "frontend", "node_modules", ".bin"), "codex", "node")];

  // Everything sits under home, where the search for a checkout stops: a parent of the temp
  // folder can hold a .git of its own.
  // nvm links a global package's command from bin to lib/node_modules.
  const node = path.join(clone(path.join(home, ".nvm")), "versions", "node", "v22.23.4");
  const cli = install(path.join(node, "lib", "node_modules", "@openai", "codex", "bin"), "codex.js");
  install(path.join(node, "bin"), "node");
  fs.symlinkSync(path.join(cli, "codex.js"), path.join(node, "bin", "codex"));
  const local = install(path.join(home, ".local", "bin"), "gh");
  const found = run("codex", [...project, path.join(node, "bin"), local]);
  assert.equal(found.file, path.join(node, "bin", "codex"));
  assert.equal(found.env.PATH, [path.join(node, "bin"), local].join(path.delimiter), "codex finds its own node, not the project's");

  const shims = install(path.join(clone(path.join(home, ".pyenv")), "shims"), "aws");
  assert.equal(run("aws", [...project, shims]).file, path.join(shims, "aws"));
  // Moved with the tool's own variable.
  const moved = clone(path.join(home, "tools", "nvm"));
  const bin = install(path.join(moved, "versions", "node", "v24", "bin"), "claude");
  assert.throws(() => run("claude", [bin]), /couldn’t find/);
  assert.equal(run("claude", [bin], { NVM_DIR: moved }).file, path.join(bin, "claude"));

  // Homebrew on Apple Silicon is a clone at /opt/homebrew, with no variable set when Finder starts the app.
  const brew = clone(path.join(home, "homebrew"));
  const folders = [install(path.join(brew, "bin"), "gh"), install(path.join(brew, "sbin"), "gh")];
  const real = fs.realpathSync;
  assert.throws(() => run("gh", folders), /couldn’t find/);
  t.mock.method(fs, "realpathSync", (name) => (name === "/opt/homebrew" ? brew : real(name)));
  for (const folder of folders) assert.equal(run("gh", [folder]).file, path.join(folder, "gh"));

  // What a worker can write there stays refused: a checkout, packages and environments inside a tool's folder.
  const inside = install(path.join(clone(path.join(home, ".nvm", "work")), "bin"), "gh");
  const environment = path.join(home, ".pyenv", "versions", "app");
  const packages = install(path.join(environment, "bin"), "gh");
  fs.writeFileSync(path.join(environment, "pyvenv.cfg"), "");
  assert.throws(() => run("gh", [...project, inside, packages, install(path.join(node, "lib", "node_modules", ".bin"), "gh")]), /couldn’t find/);
});

test("a file the command names that changes while the user reads it stops the command", { skip: process.platform === "win32" }, () => {
  const root = fs.realpathSync(tempFolder("task-files-"));
  const script = path.join(root, "fix.sh");
  const write = (text) => fs.writeFileSync(script, text, { mode: 0o755 });
  const edits = {
    "written in place": () => {
      const { atime, mtime } = fs.statSync(script);
      write("#!/bin/sh\necho two\n");
      // The same length and dates don't hide it.
      fs.utimesSync(script, atime, mtime);
    },
    replaced: () => {
      fs.writeFileSync(script + ".new", "#!/bin/sh\necho one\n", { mode: 0o755 });
      fs.renameSync(script + ".new", script);
    },
    removed: () => fs.rmSync(script),
  };
  for (const [how, edit] of Object.entries(edits)) {
    for (const [program, args] of [[script, []], ["/bin/sh", [script]], ["/bin/sh", ["--rcfile=" + script]]]) {
      write("#!/bin/sh\necho one\n");
      const files = commandFiles(program, args);
      assert.doesNotThrow(() => checkUnchanged(files));
      edit();
      assert.throws(() => checkUnchanged(files), new RegExp(`fix\\.sh changed while this window was open`), how);
    }
  }
  // The task writes the command, so it picks the form: from the home folder it runs in, or inside an option.
  fs.mkdirSync(path.join(root, "app"));
  const relative = path.join(root, "app", "fix.sh");
  fs.symlinkSync(path.join(root, "app"), path.join(root, "linked"));
  for (const arg of ["app/fix.sh", "./app/fix.sh", "linked/../app/fix.sh", "--rcfile=app/fix.sh", "-fapp/fix.sh", "-f" + relative,
    "@app/fix.sh", "script:app/fix.sh", "a=1,b=app/fix.sh"]) {
    fs.writeFileSync(relative, "#!/bin/sh\necho one\n");
    const files = commandFiles("/bin/sh", [arg], root);
    assert.doesNotThrow(() => checkUnchanged(files), arg);
    fs.writeFileSync(relative, "#!/bin/sh\necho two\n");
    assert.throws(() => checkUnchanged(files), /fix\.sh changed while this window was open/, arg);
  }
  const bare = commandFiles("/bin/sh", ["fix.sh"], root);
  fs.appendFileSync(script, "# more\n");
  assert.throws(() => checkUnchanged(bare), /fix\.sh changed/);
  // One that wasn't there yet counts too; ordinary words and a folder never stop a command.
  fs.rmSync(script);
  const later = commandFiles("/bin/sh", [script]);
  write("#!/bin/sh\n");
  assert.throws(() => checkUnchanged(later), /changed/);
  const folder = commandFiles("/bin/sh", ["auth", "login", "--web", "-C", root, "app", "x=1", "https://example.com/a"], root);
  fs.writeFileSync(path.join(root, "other"), "");
  fs.writeFileSync(path.join(root, "app", "other"), "");
  assert.doesNotThrow(() => checkUnchanged(folder));
});

test("real desktop review requires a trusted click on the complete command", { timeout: 90000 }, () => {
  const env = { ...process.env, ELECTRON_DISABLE_SANDBOX: "1", RATICODE_TEST_PROFILE: tempFolder("task-command-") };
  delete env.ELECTRON_RUN_AS_NODE;
  const launch = backgroundLaunch(require("electron"), ["--ozone-platform=headless", require.resolve("./task-command-window.cjs")], env);
  const result = spawnSync(launch.command, launch.args, { encoding: "utf8", env: launch.env, timeout: 85000 });
  assert.equal(result.status, 0, result.stdout + result.stderr);
  assert.match(result.stdout, /Command checks passed/);
});
