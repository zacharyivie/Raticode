require("./test-tmp.cjs");
// terminal-editor-server.cjs is the socket a terminal's Git editor (terminal-editor.cjs)
// sends its request to. These tests run the real server with a fake terminal and window.
//
// It listens on a socket file, as in the app. Some agent sandboxes refuse every Unix
// socket (EPERM or EACCES); there the server listens on loopback TCP instead, which
// runs the same connection code, and only the tests that need the socket file skip.

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const net = require("node:net");
const os = require("node:os");
const path = require("node:path");
const { createTerminalEditorServer } = require("../terminal-editor-server.cjs");
const { runClient } = require("../terminal-editor.cjs");

const TOKEN = "a".repeat(64);
const TERMINAL_ID = "terminal-1";
const OWNER_ID = 7;
const BLOCKED = new Set(["EPERM", "EACCES"]);
// The longest socket path macOS accepts is 103 bytes; Linux allows 107.
const MAX_SOCKET_PATH = 103;
// raticode-editor-<pid>-<uuid>.sock, with room for a seven-digit pid.
const SOCKET_NAME_BYTES = "raticode-editor-".length + 7 + 1 + 36 + ".sock".length;

// A folder for the socket file. With a socket file, it must be short enough for the
// socket path limit: the run's temp folder is used when it fits, otherwise /tmp.
function socketFolder(t, { forSocketFile }) {
  const fits = (base) => Buffer.byteLength(path.join(base, "te-XXXXXX")) + 1 + SOCKET_NAME_BYTES <= MAX_SOCKET_PATH;
  const short = !forSocketFile || process.platform === "win32" || fits(os.tmpdir());
  const folder = fs.mkdtempSync(path.join(short ? os.tmpdir() : "/tmp", "te-"));
  t.after(() => fs.rmSync(folder, { recursive: true, force: true }));
  return folder;
}

// Null when this run can listen on a socket file, or the refusal's code.
let socketsRefused;
async function unixSocketsRefused() {
  if (process.platform === "win32") return null;
  socketsRefused ??= new Promise((resolve, reject) => {
    const folder = fs.mkdtempSync(path.join(os.tmpdir(), "te-"));
    const done = (result, error) => {
      fs.rmSync(folder, { recursive: true, force: true });
      if (error) reject(error);
      else resolve(result);
    };
    const probe = net.createServer();
    probe.once("error", (error) => (BLOCKED.has(error.code) ? done(error.code) : done(null, error)));
    probe.listen(path.join(folder, "p.sock"), () => probe.close(() => done(null)));
  });
  return socketsRefused;
}

function fakeOwner(id = OWNER_ID) {
  const sent = [];
  return {
    sent,
    contents: {
      id,
      destroyed: false,
      isDestroyed() { return this.destroyed; },
      send: (channel, payload) => sent.push({ channel, payload }),
    },
  };
}

// The real server with one terminal (TERMINAL_ID) owned by a fake window.
async function harness(t, { owner = fakeOwner() } = {}) {
  const refused = await unixSocketsRefused();
  const ptyCalls = [];
  const sessions = new Map([[TERMINAL_ID, {
    id: TERMINAL_ID,
    editorToken: TOKEN,
    ownerId: OWNER_ID,
    terminal: { pause: () => ptyCalls.push("pause"), resume: () => ptyCalls.push("resume") },
  }]]);
  const logs = [];
  const editor = createTerminalEditorServer({
    terminalSession: (id) => sessions.get(id),
    ownerContents: () => owner.contents,
    pathHandle: (targetPath) => ({ grantId: "grant-1", path: targetPath }),
    tempDir: socketFolder(t, { forSocketFile: !refused }),
    log: (level, message) => logs.push({ level, message }),
    endpoint: refused ? { host: "127.0.0.1", port: 0 } : undefined,
  });
  await editor.start();
  t.after(() => editor.close());
  return { editor, logs, owner, ptyCalls, sessions, tcp: Boolean(refused) };
}

// A client socket that collects everything the server sends until it closes.
async function connect(editor) {
  const address = editor.address();
  const socket = typeof address === "string"
    ? net.createConnection(address)
    : net.createConnection({ host: "127.0.0.1", port: address.port });
  socket.setEncoding("utf8");
  let received = "";
  socket.on("data", (chunk) => { received += chunk; });
  // Writes after the server has answered may fail; the test reads what it got.
  socket.on("error", () => {});
  const closed = new Promise((resolve) => socket.once("close", () => resolve(received)));
  await new Promise((resolve, reject) => {
    socket.once("connect", resolve);
    socket.once("error", reject);
  });
  return { socket, closed, get received() { return received; } };
}

function answers(text) {
  return text.split("\n").filter(Boolean).map((line) => JSON.parse(line));
}

// Sends one request line and returns every answer the server sent before closing.
async function ask(editor, payload) {
  const client = await connect(editor);
  client.socket.write(`${JSON.stringify(payload)}\n`);
  return answers(await client.closed);
}

function requestFor(targetPath, extra = {}) {
  return { targetPath, terminalId: TERMINAL_ID, token: TOKEN, ...extra };
}

async function waitFor(condition, what, ms = 5000) {
  const deadline = Date.now() + ms;
  while (!condition()) {
    if (Date.now() > deadline) throw new Error(`Timed out waiting for ${what}`);
    await new Promise((resolve) => setTimeout(resolve, 5));
  }
}

const turn = () => new Promise((resolve) => setImmediate(resolve));

// Records every uncaught exception while the test runs.
function watchUncaught(t) {
  const errors = [];
  const listener = (error) => errors.push(error);
  process.on("uncaughtException", listener);
  t.after(() => process.off("uncaughtException", listener));
  return {
    async assertNone() {
      // An error a socket emits after closing arrives a few turns later.
      for (let i = 0; i < 20; i += 1) await turn();
      await new Promise((resolve) => setTimeout(resolve, 50));
      assert.deepEqual(errors.map((error) => `${error.code || ""} ${error.message}`), []);
    },
  };
}

function textFile(t, contents = "Fix the editor socket\n") {
  const folder = fs.mkdtempSync(path.join(os.tmpdir(), "te-file-"));
  t.after(() => fs.rmSync(folder, { recursive: true, force: true }));
  const file = path.join(folder, "COMMIT_EDITMSG");
  fs.writeFileSync(file, contents);
  return file;
}

test("a wrong token or an unknown terminal is rejected and opens nothing", async (t) => {
  const { editor, owner } = await harness(t);
  const file = textFile(t);
  const rejected = [{ error: "Git editor request was rejected.", ok: false }];
  assert.deepEqual(await ask(editor, requestFor(file, { token: "b".repeat(64) })), rejected);
  assert.deepEqual(await ask(editor, requestFor(file, { token: undefined })), rejected);
  assert.deepEqual(await ask(editor, requestFor(file, { terminalId: "terminal-2" })), rejected);
  assert.deepEqual(owner.sent, []);
});

test("a folder, a binary file and a file over 2 MiB are refused", async (t) => {
  const { editor, owner } = await harness(t);
  const file = textFile(t);
  const binary = path.join(path.dirname(file), "image.bin");
  fs.writeFileSync(binary, Buffer.from([0x47, 0x49, 0x46, 0x00, 0x01]));
  const large = path.join(path.dirname(file), "large.txt");
  fs.writeFileSync(large, "x".repeat(2 * 1024 * 1024 + 1));
  const notEditable = [{ error: "Git editor target is not an editable text file.", ok: false }];

  assert.deepEqual(await ask(editor, requestFor(path.dirname(file))), notEditable);
  assert.deepEqual(await ask(editor, requestFor(binary)), [{ error: "Git editor target is not a text file.", ok: false }]);
  assert.deepEqual(await ask(editor, requestFor(large)), notEditable);
  const [missing] = await ask(editor, requestFor(path.join(path.dirname(file), "gone")));
  assert.equal(missing.ok, false);
  assert.match(missing.error, /ENOENT/);
  assert.deepEqual(owner.sent, []);
});

test("a line that isn't JSON is refused", async (t) => {
  const { editor } = await harness(t);
  const client = await connect(editor);
  client.socket.write("not json\n");
  const [refusal] = answers(await client.closed);
  assert.equal(refusal.ok, false);
});

for (const [name, bytes, chunkBytes] of [
  ["just over 16 KiB", 16 * 1024 + 512, 512],
  ["200 KiB", 200 * 1024, 1024],
]) {
  test(`a request of ${name} sent in many chunks gets one answer and no uncaught exception`, async (t) => {
    const uncaught = watchUncaught(t);
    const { editor, owner } = await harness(t);
    const client = await connect(editor);
    // A request line that never ends, as a client that keeps sending would write.
    const text = `{"targetPath":"${"x".repeat(bytes)}`;
    for (let offset = 0; offset < text.length && !client.socket.destroyed; offset += chunkBytes) {
      await new Promise((resolve) => client.socket.write(text.slice(offset, offset + chunkBytes), () => resolve()));
      await turn();
    }
    client.socket.end();
    assert.deepEqual(answers(await client.closed), [{ error: "Git editor request was too large.", ok: false }]);
    assert.deepEqual(owner.sent, []);
    await uncaught.assertNone();
  });
}

test("a client that resets mid-request raises no uncaught exception", async (t) => {
  const uncaught = watchUncaught(t);
  const { editor, logs, tcp } = await harness(t);
  const file = textFile(t);

  // Half a request, then gone.
  const partial = await connect(editor);
  partial.socket.write(JSON.stringify(requestFor(file)).slice(0, 20));
  await turn();
  if (tcp) partial.socket.resetAndDestroy();
  else partial.socket.destroy();
  await partial.closed;

  // A whole request whose client is gone before the refusal is written: writing it
  // fails with EPIPE (socket file) or meets the reset (TCP).
  const gone = await connect(editor);
  gone.socket.write(`${JSON.stringify(requestFor(file, { token: "wrong" }))}\n`);
  if (tcp) gone.socket.resetAndDestroy();
  else gone.socket.destroy();
  await gone.closed;

  await waitFor(() => logs.some(({ message }) => /ended early/.test(message)), "the server to log the reset");
  assert.ok(logs.every(({ level }) => level === "info"), JSON.stringify(logs));
  await uncaught.assertNone();
});

test("a client that leaves while its file is open has its request finished", async (t) => {
  const uncaught = watchUncaught(t);
  const { editor, owner, tcp } = await harness(t);
  const client = await connect(editor);
  client.socket.write(`${JSON.stringify(requestFor(textFile(t)))}\n`);
  await waitFor(() => owner.sent.length === 1, "the editor to open");
  if (tcp) client.socket.resetAndDestroy();
  else client.socket.destroy();
  await client.closed;
  const { requestId } = owner.sent[0].payload;
  await waitFor(() => !editor.complete(requestId, OWNER_ID), "the request to be finished");
  await uncaught.assertNone();
});

test("a valid request opens the file in the window's editor and the finished answer reaches the client", async (t) => {
  const { editor, owner, ptyCalls } = await harness(t);
  const file = textFile(t);
  const client = await connect(editor);
  // The line arrives in two pieces.
  const line = `${JSON.stringify(requestFor(file))}\n`;
  client.socket.write(line.slice(0, 10));
  await turn();
  client.socket.write(line.slice(10));
  await waitFor(() => owner.sent.length === 1, "the editor to open");

  const [{ channel, payload }] = owner.sent;
  assert.equal(channel, "gofer:terminal-open-editor");
  assert.equal(payload.path, file);
  assert.match(payload.requestId, /^[0-9a-f-]{36}$/);
  assert.equal(client.received, "", "the client waits until the edit is finished");
  assert.equal(editor.complete(payload.requestId, OWNER_ID + 1), false, "another window can't finish it");
  assert.equal(editor.complete("not-a-request", OWNER_ID), false);
  assert.equal(editor.complete(payload.requestId, OWNER_ID), true);
  assert.deepEqual(answers(await client.closed), [{ ok: true }]);
  assert.equal(editor.complete(payload.requestId, OWNER_ID), false, "a request finishes once");
  // The handoff never pauses the terminal, so its output keeps flowing.
  assert.deepEqual(ptyCalls, []);
});

test("a window that isn't the terminal's owner gets nothing and the client hears why", async (t) => {
  const destroyed = fakeOwner();
  destroyed.contents.destroyed = true;
  for (const owner of [fakeOwner(OWNER_ID + 1), destroyed, { sent: [], contents: undefined }]) {
    const { editor } = await harness(t, { owner });
    assert.deepEqual(await ask(editor, requestFor(textFile(t))), [{ error: "Raticode's editor is unavailable.", ok: false }]);
    assert.deepEqual(owner.sent, []);
  }
});

test("cancel answers only that terminal's requests and close answers the rest", async (t) => {
  const { editor, owner, sessions } = await harness(t);
  sessions.set("terminal-2", { id: "terminal-2", editorToken: TOKEN, ownerId: OWNER_ID });
  const first = await connect(editor);
  first.socket.write(`${JSON.stringify(requestFor(textFile(t)))}\n`);
  const second = await connect(editor);
  second.socket.write(`${JSON.stringify(requestFor(textFile(t), { terminalId: "terminal-2" }))}\n`);
  await waitFor(() => owner.sent.length === 2, "both editors to open");

  editor.cancel(TERMINAL_ID, "The terminal was closed.");
  assert.deepEqual(answers(await first.closed), [{ error: "The terminal was closed.", ok: false }]);
  assert.equal(second.received, "");

  editor.close();
  assert.deepEqual(answers(await second.closed), [{ error: "Raticode was closed.", ok: false }]);
  assert.equal(editor.endpoint, "");
  assert.equal(editor.address(), null);
});

test("close removes the socket file on Linux and macOS", async (t) => {
  const refused = await unixSocketsRefused();
  if (process.platform === "win32") {
    t.skip("Windows uses a named pipe, not a file");
    return;
  }
  if (refused) {
    t.skip(`this sandbox doesn't allow Unix sockets (${refused})`);
    return;
  }
  const { editor } = await harness(t);
  const endpoint = editor.endpoint;
  assert.match(path.basename(endpoint), /^raticode-editor-\d+-[0-9a-f-]{36}\.sock$/);
  assert.ok(fs.statSync(endpoint).isSocket());
  editor.close();
  assert.equal(fs.existsSync(endpoint), false);
  // A second close and a restart are safe.
  editor.close();
  await editor.start();
  assert.ok(fs.statSync(editor.endpoint).isSocket());
});

test("git's editor client gets ok once the user finishes the file", async (t) => {
  const refused = await unixSocketsRefused();
  if (refused) {
    t.skip(`this sandbox doesn't allow Unix sockets (${refused})`);
    return;
  }
  const { editor, owner } = await harness(t);
  const file = textFile(t);
  const stderr = { text: "", write(text) { this.text += text; } };
  const exitCode = runClient({
    argv: ["node", "terminal-editor.cjs", file],
    env: {
      RATICODE_EDITOR_ENDPOINT: editor.endpoint,
      RATICODE_EDITOR_TOKEN: TOKEN,
      RATICODE_TERMINAL_ID: TERMINAL_ID,
    },
    stderr,
  });
  await waitFor(() => owner.sent.length === 1, "the editor to open");
  assert.equal(editor.complete(owner.sent[0].payload.requestId, OWNER_ID), true);
  assert.equal(await exitCode, 0);
  assert.equal(stderr.text, "");
});

test("a socket that can't be listened on rejects start, and a later start tries again", async (t) => {
  const folder = fs.mkdtempSync(path.join(os.tmpdir(), "te-"));
  t.after(() => fs.rmSync(folder, { recursive: true, force: true }));
  const editor = createTerminalEditorServer({
    terminalSession: () => null,
    ownerContents: () => null,
    pathHandle: (targetPath) => ({ path: targetPath }),
    tempDir: path.join(folder, "missing"),
    platform: "linux",
  });
  t.after(() => editor.close());
  await assert.rejects(editor.start());
  assert.equal(editor.endpoint, "");
  assert.equal(editor.address(), null);
  await assert.rejects(editor.start(), "start runs again instead of reporting the failed server as started");
});
