// The thumbnail service without Electron: who may ask, what a request may name, how each
// kind of file is opened, and that a file which can't be drawn is an answer, not a crash.
// file-thumbnails.browser.cjs draws real files in real Electron.
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { startThumbnailService } = require("../file-thumbnails.cjs");

const PICTURE = Buffer.from("picture");

function fakeElectron(draw = async () => ({ mime: "image/webp", width: 480, height: 270, duration_ms: 0, data: PICTURE.toString("base64") })) {
  const sessions = [];
  const windows = [];
  const session = { fromPartition: (partition) => {
    const made = { partition, setPermissionRequestHandler() {}, setPermissionCheckHandler(handler) { this.permitted = handler; }, on() {},
      webRequest: { onBeforeRequest(handler) { made.filter = handler; } }, protocol: { handle(_scheme, handler) { made.serve = handler; } } };
    sessions.push(made);
    return made;
  } };
  class BrowserWindow {
    constructor(options) {
      this.options = options;
      this.listeners = {};
      this.destroyed = false;
      this.webContents = {
        on: (name, listener) => { this.listeners[name] = listener; },
        once: (name, listener) => { this.listeners[name] = listener; },
        setAudioMuted() {}, setWindowOpenHandler() {}, invalidate() {},
        executeJavaScript: (source) => draw(source, sessions[0]),
      };
      windows.push(this);
    }
    setContentSize() {}
    isDestroyed() { return this.destroyed; }
    async loadURL(url) { this.url = url; }
    destroy() { this.destroyed = true; }
  }
  return { electron: { BrowserWindow, session }, sessions, windows };
}

async function started(t, draw) {
  const fake = fakeElectron(draw);
  const service = await startThumbnailService(fake.electron);
  t.after(() => { service.close(); service.server.close(); });
  const folder = fs.mkdtempSync(path.join(os.tmpdir(), "thumbnails-"));
  t.after(() => fs.rmSync(folder, { recursive: true, force: true }));
  const ask = (body, headers = {}) => fetch(service.env.GOFER_THUMBNAIL_URL, { method: "POST",
    headers: { Authorization: `Bearer ${service.env.GOFER_THUMBNAIL_TOKEN}`, ...headers }, body: JSON.stringify(body) });
  const file = (name, data = "data") => {
    const target = path.join(folder, name);
    fs.writeFileSync(target, data);
    const { dev, ino } = fs.lstatSync(target, { bigint: true });
    return { path: target, dev: String(dev), ino: String(ino) };
  };
  return { ...fake, service, ask, file };
}

test("only the backend may ask, and only for a file it checked", async (t) => {
  const { ask, file, service, windows } = await started(t);
  const request = { kind: "image", side: 480, ...file("a.png") };
  assert.equal((await ask(request, { Authorization: "Bearer wrong" })).status, 403);
  assert.equal((await ask(request, { Origin: "https://example.com" })).status, 403);
  assert.equal((await fetch(service.env.GOFER_THUMBNAIL_URL)).status, 403);
  for (const wrong of [{ kind: "script" }, { side: 5000 }, { path: 7 }, { dev: "x" }, { ino: undefined }]) {
    assert.equal((await ask({ ...request, ...wrong })).status, 400, JSON.stringify(wrong));
  }
  assert.equal(windows.length, 0, "nothing was drawn for a refused request");
});

test("a picture is drawn by one hidden page of our own, from the exact file that was checked", async (t) => {
  const seen = [];
  const { ask, file, windows, sessions } = await started(t, async (source, session) => {
    const { url } = JSON.parse(source.slice(source.lastIndexOf("({") + 1, -1));
    seen.push(await (await session.serve(new Request(url))).text());
    return { mime: "image/webp", width: 480, height: 270, duration_ms: 1500, data: PICTURE.toString("base64") };
  });
  const request = { kind: "image", side: 480, ...file("a.png", "one") };
  const answer = await ask(request);
  assert.equal(answer.status, 200);
  assert.deepEqual(JSON.parse(answer.headers.get("x-thumbnail")), { mime: "image/webp", width: 480, height: 270, duration_ms: 1500 });
  assert.deepEqual(Buffer.from(await answer.arrayBuffer()), PICTURE);
  await ask({ kind: "video", side: 480, ...file("b.mp4", "two") });
  assert.deepEqual(seen, ["one", "two"]);
  assert.equal(windows.length, 1, "the page is reused");
  const { show, focusable, webPreferences } = windows[0].options;
  assert.deepEqual([show, focusable, webPreferences.sandbox, webPreferences.offscreen, webPreferences.nodeIntegration, webPreferences.contextIsolation],
    [false, false, true, true, false, true]);
  assert.match(sessions[0].partition, /^thumbnails-/, "kept in memory, not persist:");
  assert.equal(sessions[0].permitted(), false);
  const cancelled = (url) => { let result; sessions[0].filter({ url }, (value) => { result = value.cancel; }); return result; };
  assert.equal(cancelled("raticode-media://preview/x"), false);
  for (const url of ["https://example.com/a", "http://127.0.0.1/a", "file:///etc/passwd"]) assert.equal(cancelled(url), true, url);
  // Another file put in its place is refused, and so is a link to it.
  assert.equal((await ask({ ...request, ino: "1" })).status, 422);
});

test("a file replaced before drawing leaves no hidden thumbnail window open", async (t) => {
  const { ask, file, windows } = await started(t);
  for (const kind of ["html", "image"]) {
    const request = { kind, side: 480, ...file(kind === "html" ? "page.html" : "photo.png") };
    fs.unlinkSync(request.path);
    assert.equal((await ask(request)).status, 422);
    assert.equal(windows.filter(win => !win.isDestroyed()).length, 0, kind);
  }
});

test("a page that can't be drawn answers, frees its place and closes its window", async (t) => {
  const { ask, file, windows } = await started(t, async () => { throw new Error("This file has no picture."); });
  const answers = await Promise.all(Array.from({ length: 8 }, (_, index) => ask({ kind: "image", side: 480, ...file(`${index}.png`) })));
  assert.deepEqual(new Set(answers.map((answer) => answer.status)), new Set([422]));
  assert.equal(windows.length, 1);
});
