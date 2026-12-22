// security.cjs on its own: which windows may send IPC messages, which URLs count as
// trusted or safe to open, and where the file picker starts. It requires the module
// directly, not through vm, so coverage counts it.
require("./test-tmp.cjs");
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { pathToFileURL } = require("node:url");
const { createIpcSecurity, isSafeExternalUrl, isTrustedSenderUrl } = require("../security.cjs");

function tempFolders(t) {
  const base = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), "raticode-security-unit-")));
  t.after(() => fs.rmSync(base, { recursive: true, force: true }));
  const appRoot = path.join(base, "app");
  const data = path.join(base, "data");
  const outside = path.join(base, "outside");
  for (const folder of [appRoot, data, outside]) fs.mkdirSync(folder);
  return { base, appRoot, data, outside };
}

// The main window as Electron hands it to an IPC handler: the sender is the main
// webContents and the sending frame is its main frame, so only the URL decides.
function mainWindowAt(url) {
  const mainFrame = { url };
  const webContents = { mainFrame, getURL: () => url };
  return { webContents, event: { sender: webContents, senderFrame: mainFrame } };
}

function securityFor(t, options = {}) {
  const folders = tempFolders(t);
  const security = createIpcSecurity({
    appRoot: folders.appRoot,
    getDataDir: () => folders.data,
    ...options,
  });
  return { ...folders, security };
}

test("the main window's own frame is refused at every untrusted URL", (t) => {
  const folders = tempFolders(t);
  const outsideFile = pathToFileURL(path.join(folders.outside, "index.html")).toString();
  const cases = [
    { url: "https://example.com/" },
    { url: "about:blank" },
    { url: "blob:https://example.com/0b6f3c52-5d5b-4c38-9a59-0a3b1f0d7f1e" },
    { url: "http://[not-a-host/" },
    { url: outsideFile },
    { url: "http://localhost:5173/", isProduction: true },
  ];
  for (const { url, isProduction = false } of cases) {
    const { webContents, event } = mainWindowAt(url);
    const security = createIpcSecurity({
      appRoot: folders.appRoot,
      getDataDir: () => folders.data,
      getMainWebContents: () => webContents,
      isProduction,
    });
    assert.throws(() => security.assertTrustedSender(event), /untrusted sender/, url);
  }
});

test("the main window's own frame is accepted at the app's files and the dev server", (t) => {
  const folders = tempFolders(t);
  const appFile = pathToFileURL(path.join(folders.appRoot, "index.html")).toString();
  for (const { url, isProduction } of [
    { url: appFile, isProduction: true },
    { url: "http://localhost:5173/", isProduction: false },
  ]) {
    const { webContents, event } = mainWindowAt(url);
    const security = createIpcSecurity({
      appRoot: folders.appRoot,
      getDataDir: () => folders.data,
      getMainWebContents: () => webContents,
      isProduction,
    });
    assert.equal(security.assertTrustedSender(event), true, url);
  }
});

test("without a sending frame the URL comes from the sender's webContents", (t) => {
  const folders = tempFolders(t);
  const appFile = pathToFileURL(path.join(folders.appRoot, "index.html")).toString();
  for (const [url, trusted] of [["https://example.com/", false], [appFile, true]]) {
    const { webContents } = mainWindowAt(url);
    const security = createIpcSecurity({
      appRoot: folders.appRoot,
      getDataDir: () => folders.data,
      getMainWebContents: () => webContents,
      isProduction: true,
    });
    const event = { sender: webContents };
    if (trusted) assert.equal(security.assertTrustedSender(event), true);
    else assert.throws(() => security.assertTrustedSender(event), /untrusted sender: https:\/\/example\.com\//);
  }
});

test("with no main window yet, an untrusted URL is still refused", (t) => {
  const { security } = securityFor(t, { getMainWebContents: () => null, isProduction: true });
  const sender = { getURL: () => "https://example.com/" };
  assert.throws(() => security.assertTrustedSender({ sender, senderFrame: { url: "https://example.com/" } }), /untrusted sender/);
  assert.throws(() => security.assertTrustedSender({ sender }), /untrusted sender/);
  assert.throws(() => security.assertTrustedSender({}), /untrusted sender: unknown/);
});

test("malformed URLs are neither trusted senders nor safe to open", () => {
  for (const value of ["not a url", "", undefined, null, "http://[not-a-host/", 42]) {
    assert.equal(isTrustedSenderUrl(value), false, String(value));
    assert.equal(isSafeExternalUrl(value), false, String(value));
  }
  // A malformed dev server setting fails closed instead of trusting every local origin.
  assert.equal(isTrustedSenderUrl("http://localhost:5173/", { devServerUrl: "::bad" }), false);
  assert.equal(isTrustedSenderUrl("http://localhost:5173/"), true);
  assert.equal(isSafeExternalUrl("https://example.com/"), true);
});

test("the file picker starts in the nearest existing folder", (t) => {
  const { base, data, outside, security } = securityFor(t);
  const file = path.join(outside, "notes.txt");
  fs.writeFileSync(file, "notes");
  const real = path.join(base, "real");
  fs.mkdirSync(real);
  const link = path.join(base, "link");
  fs.symlinkSync(real, link);

  assert.equal(security.resolvePickerPath(outside), outside);
  assert.equal(security.resolvePickerPath(file), outside);
  // A missing path starts at its nearest existing parent, with links resolved.
  assert.equal(security.resolvePickerPath(path.join(link, "missing", "deeper", "name.txt")), real);
  for (const empty of ["", "   ", undefined, null, 7, {}]) {
    assert.equal(security.resolvePickerPath(empty), data, String(empty));
  }
  // An unknown grant doesn't stop the picker from starting where it was asked to.
  assert.equal(security.resolvePickerPath(outside, { grantId: "no-such-grant" }), outside);
  assert.equal(security.resolvePickerPath(file, { grantId: "no-such-grant" }), outside);
});

test("a child path needs both a directory and a name", (t) => {
  const { data, security } = securityFor(t);
  for (const directory of ["", undefined, null, 5]) {
    assert.throws(() => security.resolveAllowedChildPath(directory, "file.txt"), { message: "A directory is required." });
  }
  for (const name of ["", undefined, null, 5]) {
    assert.throws(() => security.resolveAllowedChildPath(data, name), { message: "A name is required." });
  }
  assert.equal(security.resolveAllowedChildPath(data, "file.txt"), path.join(data, "file.txt"));
});
