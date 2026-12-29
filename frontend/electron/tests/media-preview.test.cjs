// Media previews for chat attachments: SVG pictures stay inert, and pictures or videos
// the window can't decode are an answer, so a chat never lists them as gone.
require("./test-tmp.cjs");
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const vm = require("node:vm");
const { createIpcSecurity } = require("../security.cjs");
const { createMediaPreviews, hasMediaPreview, isUndrawableMedia } = require("../media-preview.cjs");

const mainSource = fs.readFileSync(path.join(__dirname, "../main.js"), "utf8");
const preloadSource = fs.readFileSync(path.join(__dirname, "../preload.cjs"), "utf8");

// One top-level function from main.js or preload.cjs, run with only what `context` gives it.
function sourceFunction(source, name, context) {
  const start = source.search(new RegExp(`^(?:async )?function ${name}\\(`, "m"));
  assert.ok(start >= 0, `${name} is defined`);
  const rest = source.slice(start);
  const end = rest.search(/\n(?:async )?function /);
  return vm.runInNewContext(`(${rest.slice(0, end < 0 ? undefined : end).trim()}\n)`, context);
}

function fixture(t) {
  const root = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), "rem-media-preview-")));
  t.after(() => fs.rmSync(root, { force: true, recursive: true }));
  return root;
}

test("an SVG picture is served as image/svg+xml under a policy that runs nothing and loads nothing", async t => {
  const root = fixture(t), file = path.join(root, "diagram.svg");
  fs.writeFileSync(file, '<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script><rect width="4" height="4"/></svg>');
  const previews = createMediaPreviews(), preview = previews.open(file, 3);
  assert.equal(preview.mimeType, "image/svg+xml");
  const response = await previews.handle(new Request(preview.url));
  assert.equal(response.status, 200);
  assert.equal(response.headers.get("content-type"), "image/svg+xml");
  assert.equal(response.headers.get("content-security-policy"), "default-src 'none'; style-src 'unsafe-inline'; sandbox");
  assert.equal(response.headers.get("x-content-type-options"), "nosniff");
  assert.match(await response.text(), /<rect/);
  // A seek or HEAD request carries the same policy.
  const head = await previews.handle(new Request(preview.url, { method: "HEAD" }));
  assert.equal(head.headers.get("content-security-policy"), "default-src 'none'; style-src 'unsafe-inline'; sandbox");
  // Pictures that can't hold scripts don't need it.
  fs.writeFileSync(path.join(root, "dot.png"), "png");
  const png = await previews.handle(new Request(previews.open(path.join(root, "dot.png"), 3).url));
  assert.equal(png.headers.get("content-security-policy"), null);
});

test("a preview checks the full file number again when serving the file", async t => {
  // Two distinct file numbers on a 64-bit filesystem can round to the same Number.
  const first = 2n ** 54n;
  const stat = ino => ({ isFile: () => true, dev: 1n, ino, size: 12n });
  t.mock.method(fs, "lstatSync", () => stat(first));
  let current = first;
  t.mock.method(fs.promises, "open", async () => ({
    async stat(options) {
      return options?.bigint ? stat(current) : { ...stat(current), dev: 1, ino: Number(current), size: 12 };
    },
    async close() {},
  }));
  const previews = createMediaPreviews();
  const { url } = previews.open("image.png", "thumbnail", { identity: { dev: "1", ino: String(first) } });
  const read = () => previews.handle(new Request(url, { method: "HEAD" }));
  assert.equal((await read()).status, 200);
  current += 1n;
  assert.equal((await read()).status, 404);
});

test("HEIC, HEIF, TIFF and 3GP files are the ones the window can't decode", () => {
  for (const name of ["photo.heic", "PHOTO.HEIC", "burst.heif", "scan.tif", "scan.tiff", "clip.3gp"]) assert.equal(isUndrawableMedia(name), true, name);
  for (const name of ["cat.png", "diagram.svg", "movie.mp4", "notes.txt", "heic", ""]) assert.equal(isUndrawableMedia(name), false, name);
});

test("main answers unsupported for a HEIC photo without an IPC error, and still missing or refused for the rest", async t => {
  const root = fixture(t), inside = path.join(root, "inside");
  fs.mkdirSync(inside);
  const security = createIpcSecurity({ getDataDir: () => inside });
  const open = sourceFunction(mainSource, "openMediaPreview", {
    resolveExactPath: (target, options) => security.resolveDesktopPath(target, options),
    mediaPreviews: createMediaPreviews(), hasMediaPreview,
  });
  const owner = { sender: { id: 1 } };
  for (const name of ["photo.heic", "scan.tiff", "clip.3gp"]) {
    fs.writeFileSync(path.join(inside, name), "bytes");
    assert.deepEqual({ ...open(owner, { targetPath: path.join(inside, name) }) }, { unsupported: true }, name);
  }
  // A HEIC photo that has gone is still gone, not unsupported.
  assert.deepEqual({ ...open(owner, { targetPath: path.join(inside, "deleted.heic") }) }, { missing: true });
  fs.writeFileSync(path.join(inside, "diagram.svg"), "<svg/>");
  assert.equal(open(owner, { targetPath: path.join(inside, "diagram.svg") }).mimeType, "image/svg+xml");
  // The answer never skips the path check.
  const refused = sourceFunction(mainSource, "openMediaPreview", {
    resolveExactPath: () => { throw new Error("Path grant is invalid or expired."); },
    mediaPreviews: createMediaPreviews(), hasMediaPreview,
  });
  assert.throws(() => refused(owner, { targetPath: path.join(inside, "photo.heic") }), /grant is invalid/);
});

test("only pictures, videos and sounds the window can decode have a media preview", () => {
  for (const name of ["cat.png", "DIAGRAM.SVG", "movie.mp4", "song.mp3"]) assert.equal(hasMediaPreview(name), true, name);
  for (const name of ["photo.heic", "run.tap", "app.log", "notes.txt", "constructor", "", "png"]) assert.equal(hasMediaPreview(name), false, name);
});

test("main answers unsupported for a .tap or .log a chat drew as a picture, so nothing logs an IPC error", async t => {
  // On 2026-12-01 a Rem reply linked two .tap test logs. Python types .tap as
  // image/vnd.tencent.tap, so the chat asked for a picture preview each time it drew
  // them, and every ask logged "This file type does not have a media preview."
  const root = fixture(t), inside = path.join(root, "inside");
  fs.mkdirSync(inside);
  const security = createIpcSecurity({ getDataDir: () => inside });
  const open = sourceFunction(mainSource, "openMediaPreview", {
    resolveExactPath: (target, options) => security.resolveDesktopPath(target, options),
    mediaPreviews: createMediaPreviews(), hasMediaPreview,
  });
  const owner = { sender: { id: 1 } };
  for (const name of ["proving-sandbox-base-cc74390c.tap", "full-trades-suite.log", "notes"]) {
    fs.writeFileSync(path.join(inside, name), "TAP version 13\nok 1\n");
    assert.deepEqual({ ...open(owner, { targetPath: path.join(inside, name) }) }, { unsupported: true }, name);
  }
  assert.deepEqual({ ...open(owner, { targetPath: path.join(inside, "gone.tap") }) }, { missing: true });
});

test("the preload passes unsupported through to the window", async () => {
  const openPreview = sourceFunction(preloadSource, "openMediaPreview", {
    grantForPath: () => "",
    invokeDesktop: async (channel, payload) => {
      assert.equal(channel, "gofer:open-media-preview");
      return payload.targetPath.endsWith(".heic") ? { unsupported: true } : { missing: true };
    },
  });
  assert.deepEqual({ ...(await openPreview("/photos/photo.heic")) }, { unsupported: true });
  await assert.rejects(openPreview("/photos/gone.png"), error => error.code === "ENOENT");
});
