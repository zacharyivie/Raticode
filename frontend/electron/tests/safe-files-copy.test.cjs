const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { copyPath, movePath } = require("../safe-files.cjs");
const { isPathInside, realpathForContainment } = require("../security.cjs");

const fsp = fs.promises;

// root/
//   grant/      the folder the copy may read from and write to
//   outside/    a folder the grant does not cover
function fixture(t) {
  const root = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), "raticode-safe-copy-")));
  t.after(() => fs.rmSync(root, { force: true, recursive: true }));
  const grant = path.join(root, "grant"), outside = path.join(root, "outside");
  fs.mkdirSync(grant); fs.mkdirSync(outside);
  fs.writeFileSync(path.join(outside, "secret.txt"), "outside the grant");
  const within = (label) => (target) => {
    if (!isPathInside(realpathForContainment(target), grant)) throw new Error(`${label} is outside the grant: ${target}`);
    return target;
  };
  return { root, grant, outside, authorize: { authorizeSource: within("Source"), authorizeDestination: within("Destination") } };
}

function canSymlink(t, root) {
  const probe = path.join(root, "probe");
  try { fs.symlinkSync("target", probe); fs.unlinkSync(probe); return true; }
  catch (error) {
    if (["EPERM", "EACCES"].includes(error.code)) { t.skip("Symlinks unavailable"); return false; }
    throw error;
  }
}

// Sorted listings make "a-first.txt" copy before the link, so a refusal always
// happens after part of the folder is already on disk.
function sortedReaddir(t) {
  const readdir = fsp.readdir;
  t.mock.method(fsp, "readdir", async (...args) => (await readdir(...args)).sort());
}

function assertNothingLeft(parent, destination) {
  assert.equal(fs.existsSync(destination), false, `${destination} should not exist`);
  assert.deepEqual(fs.readdirSync(parent).filter(name => name.startsWith(".raticode-transfer-")), []);
}

test("a link inside the copied folder keeps its relative target", async t => {
  const { grant, authorize } = fixture(t);
  if (!canSymlink(t, grant)) return;
  const source = path.join(grant, "source"), destination = path.join(grant, "copy");
  fs.mkdirSync(path.join(source, "sub"), { recursive: true });
  fs.writeFileSync(path.join(source, "note.txt"), "inside");
  fs.symlinkSync("../note.txt", path.join(source, "sub", "link"));
  fs.symlinkSync("note.txt", path.join(source, "alias"));
  await copyPath(source, destination, authorize);
  assert.equal(fs.readlinkSync(path.join(destination, "sub", "link")), "../note.txt");
  assert.equal(fs.readlinkSync(path.join(destination, "alias")), "note.txt");
  // The copied links lead to the copy's own file, not back into the source.
  assert.equal(fs.realpathSync(path.join(destination, "sub", "link")), path.join(destination, "note.txt"));
  assert.equal(fs.readFileSync(path.join(destination, "alias"), "utf8"), "inside");
  assert.deepEqual(fs.readdirSync(grant).sort(), ["copy", "source"]);
});

for (const [name, linkTarget] of [
  ["an absolute link", (outside) => path.join(outside, "secret.txt")],
  ["a relative '../..' link", () => path.join("..", "..", "outside", "secret.txt")],
]) {
  test(`${name} that leaves the grant is refused and the copy leaves nothing behind`, async t => {
    const { grant, outside, authorize } = fixture(t);
    if (!canSymlink(t, grant)) return;
    sortedReaddir(t);
    const source = path.join(grant, "source"), destination = path.join(grant, "copy");
    fs.mkdirSync(source);
    fs.writeFileSync(path.join(source, "a-first.txt"), "copied before the refusal");
    fs.symlinkSync(linkTarget(outside), path.join(source, "z-link"));
    await assert.rejects(copyPath(source, destination, authorize), /Source is outside the grant/);
    assertNothingLeft(grant, destination);
    assert.deepEqual(fs.readdirSync(source).sort(), ["a-first.txt", "z-link"]);
    assert.equal(fs.readFileSync(path.join(outside, "secret.txt"), "utf8"), "outside the grant");
  });
}

test("a relative link that only escapes once copied to a different depth is refused", async t => {
  const { root, grant, authorize } = fixture(t);
  if (!canSymlink(t, grant)) return;
  sortedReaddir(t);
  // grant/deep/source/z-link -> ../../note.txt is grant/note.txt, inside the grant.
  // Copied to grant/copy, the same text would lead to root/note.txt.
  const source = path.join(grant, "deep", "source"), destination = path.join(grant, "copy");
  fs.mkdirSync(source, { recursive: true });
  fs.writeFileSync(path.join(grant, "note.txt"), "inside");
  fs.writeFileSync(path.join(source, "a-first.txt"), "copied before the refusal");
  fs.symlinkSync(path.join("..", "..", "note.txt"), path.join(source, "z-link"));
  assert.equal(fs.readFileSync(path.join(source, "z-link"), "utf8"), "inside");
  await assert.rejects(copyPath(source, destination, authorize), /Destination is outside the grant/);
  assertNothingLeft(grant, destination);
  assert.equal(fs.existsSync(path.join(root, "note.txt")), false);
});

test("a destination that appears during the copy is kept and the copy is not installed", async t => {
  const { grant, authorize } = fixture(t);
  const source = path.join(grant, "source"), destination = path.join(grant, "copy");
  fs.mkdirSync(source);
  fs.writeFileSync(path.join(source, "note.txt"), "incoming");
  const open = fsp.open;
  t.mock.method(fsp, "open", async (...args) => {
    const handle = await open(...args);
    if (path.basename(args[0]) === "note.txt" && (args[1] & fs.constants.O_CREAT)) fs.writeFileSync(destination, "someone else's file");
    return handle;
  });
  await assert.rejects(copyPath(source, destination, authorize), /already exists/);
  assert.equal(fs.readFileSync(destination, "utf8"), "someone else's file");
  assert.deepEqual(fs.readdirSync(grant).sort(), ["copy", "source"]);
});

test("a refused cross-volume move keeps the original and leaves nothing at the destination", async t => {
  const { grant, authorize } = fixture(t);
  if (!canSymlink(t, grant)) return;
  sortedReaddir(t);
  // The link stays inside the grant where it is, so the move gets as far as
  // copying, and is refused only when the link is checked at its new depth.
  const source = path.join(grant, "deep", "source"), destination = path.join(grant, "moved");
  fs.mkdirSync(source, { recursive: true });
  fs.writeFileSync(path.join(grant, "note.txt"), "inside");
  fs.writeFileSync(path.join(source, "a-first.txt"), "copied before the refusal");
  fs.symlinkSync(path.join("..", "..", "note.txt"), path.join(source, "z-link"));
  const rename = fsp.rename;
  t.mock.method(fsp, "rename", async (from, to) => {
    if (path.basename(from).endsWith(".incoming")) return rename(from, to);
    throw Object.assign(new Error("Cross-device"), { code: "EXDEV" });
  });
  await assert.rejects(movePath(source, destination, authorize), /Destination is outside the grant/);
  assertNothingLeft(grant, destination);
  assert.deepEqual(fs.readdirSync(source).sort(), ["a-first.txt", "z-link"]);
});

test("a nested edit made while a cross-volume move installs its copy keeps the original", async t => {
  const { grant, authorize } = fixture(t);
  const source = path.join(grant, "source"), destination = path.join(grant, "moved");
  fs.mkdirSync(source);
  fs.writeFileSync(path.join(source, "nested.txt"), "original");
  const rename = fsp.rename;
  t.mock.method(fsp, "rename", async (from, to) => {
    if (!path.basename(from).endsWith(".incoming")) throw Object.assign(new Error("Cross-device"), { code: "EXDEV" });
    const installed = await rename(from, to);
    // Someone saves the file in the original right after the copy is in place.
    fs.writeFileSync(path.join(source, "nested.txt"), "edit made during the move");
    return installed;
  });
  await assert.rejects(movePath(source, destination, authorize), /The original and copied destination were kept/);
  assert.equal(fs.readFileSync(path.join(source, "nested.txt"), "utf8"), "edit made during the move");
  assert.equal(fs.readFileSync(path.join(destination, "nested.txt"), "utf8"), "original");
});
