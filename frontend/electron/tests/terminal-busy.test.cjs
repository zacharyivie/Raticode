require("./test-tmp.cjs");
// Which terminals are running a program: main.js answers gofer:terminal-busy, and the Quit
// question, with busyTerminals() over its terminal sessions. These tests start a real shell
// in node-pty, as main.js does, and run a command in it.
const test = require("node:test");
const assert = require("node:assert/strict");
const os = require("node:os");
const { busyTerminals } = require("../terminal-shell.cjs");

const unix = process.platform !== "win32";

async function waitFor(check, message) {
  const deadline = Date.now() + 10000;
  while (Date.now() < deadline) {
    const value = check();
    if (value) return value;
    await new Promise((resolve) => setTimeout(resolve, 50));
  }
  assert.fail(message);
}

test("a terminal running a command is busy with that program's name, and an idle shell isn't", { skip: unix ? false : "node-pty can't name the program on Windows", timeout: 30000 }, async () => {
  const pty = require("node-pty");
  const terminal = pty.spawn("/bin/sh", [], { cwd: os.tmpdir(), env: { ...process.env, PS1: "$ " }, name: "xterm-256color" });
  let output = "";
  terminal.onData((data) => { output += data; });
  const sessions = new Map([
    ["shell-1", { id: "shell-1", ownerId: 7, shellCommand: "/bin/sh", terminal }],
  ]);
  try {
    await waitFor(() => output.includes("$"), `the shell never showed its prompt: ${JSON.stringify(output)}`);
    assert.deepEqual(busyTerminals(sessions, 7), [], "a shell at its prompt is idle");

    terminal.write("sleep 30\r");
    const busy = await waitFor(() => busyTerminals(sessions, 7).length && busyTerminals(sessions, 7), "sleep never showed as running");
    assert.deepEqual(busy, [{ id: "shell-1", program: "sleep" }]);
    assert.deepEqual(busyTerminals(sessions, 8), [], "another window's terminals aren't listed");
    assert.deepEqual(busyTerminals(sessions, 7, "win32"), [], "Windows never reports a program");

    terminal.write("\x03");
    await waitFor(() => !busyTerminals(sessions, 7).length, "the shell didn't go back to idle after Ctrl+C");
  } finally {
    terminal.kill();
  }
});

test("program names drop the folder, a login shell's dash and a title's arguments", () => {
  const session = (title, shellCommand = "/bin/zsh") => ({ id: title, ownerId: 1, shellCommand, terminal: { process: title } });
  const sessions = new Map([
    ["/usr/bin/node", session("/usr/bin/node")],
    ["npm run dev", session("npm run dev")],
    ["-zsh", session("-zsh")],
    ["/bin/zsh", session("/bin/zsh")],
    ["", session("")],
  ]);
  assert.deepEqual(busyTerminals(sessions, 1, "linux"), [
    { id: "/usr/bin/node", program: "node" },
    { id: "npm run dev", program: "npm" },
  ]);
  // A pty that's already closed throws when asked; that terminal reads as idle.
  const closed = { id: "closed", ownerId: 1, shellCommand: "/bin/bash", terminal: { get process() { throw new Error("EBADF"); } } };
  assert.deepEqual(busyTerminals(new Map([["closed", closed]]), 1, "linux"), []);
});
