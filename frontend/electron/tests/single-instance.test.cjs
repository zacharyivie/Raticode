const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { SINGLE_INSTANCE_SOCKET_ENV, singleInstanceSocketEnv, singleInstanceSocketFolder } = require("../single-instance.cjs");

const source = fs.readFileSync(path.join(__dirname, "../main.js"), "utf8");

// Windows uses a named pipe, and making a symbolic link there needs Developer Mode.
test("the backend is told the folder the single-instance socket link points into", { skip: process.platform === "win32" }, (t) => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "single-instance-"));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  const userData = path.join(root, "profile");
  const scoped = path.join(root, "scoped_dirAbc");
  fs.mkdirSync(userData);
  fs.mkdirSync(scoped);
  // Chromium links the profile's SingletonSocket to the socket in a temporary folder.
  fs.writeFileSync(path.join(scoped, "SingletonSocket"), "");
  fs.symlinkSync(path.join(scoped, "SingletonSocket"), path.join(userData, "SingletonSocket"));

  const real = fs.realpathSync(scoped);
  assert.equal(SINGLE_INSTANCE_SOCKET_ENV, "GOFER_SINGLE_INSTANCE_SOCKET_DIR");
  assert.equal(singleInstanceSocketFolder(userData), real);
  assert.deepEqual(singleInstanceSocketEnv(userData), { GOFER_SINGLE_INSTANCE_SOCKET_DIR: real });
});

test("no link (Windows' named pipe, a smoke test) leaves the backend's environment alone", (t) => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "single-instance-"));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  assert.equal(singleInstanceSocketFolder(root), "");
  assert.deepEqual(singleInstanceSocketEnv(root), {});
  assert.deepEqual(singleInstanceSocketEnv(""), {});
});

test("main resolves the socket after taking the lock and passes it to the backend", () => {
  const lock = source.indexOf("app.requestSingleInstanceLock()");
  const resolved = source.indexOf('singleInstanceSocketEnv(app.getPath("userData"))');
  assert.ok(lock > 0 && resolved > lock, "the socket is resolved after the lock is taken");
  const startup = source.slice(source.indexOf("function startBackend("), source.indexOf("function getBackendCommand()"));
  assert.match(startup, /env: \{[\s\S]*\.\.\.singleInstanceSocket,[\s\S]*\}/);
});
