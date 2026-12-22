// Vite's default cache is frontend/node_modules/.vite. Worktrees link node_modules
// to the main checkout, so a test's dev server would rewrite the optimized
// dependencies of the developer's running app. Give each test its own cache and
// remove it when the process exits (/tmp is often RAM-backed).
//
// The removal goes ahead of the exit handlers already set up, such as test-tmp.cjs's,
// which a --require loads first and which counts what the tests left behind; otherwise
// that count would include this cache just before it goes.
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

function testViteCacheDir(label = "vite") {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), `raticode-test-${label}-`));
  process.prependOnceListener("exit", () => fs.rmSync(dir, { recursive: true, force: true }));
  return dir;
}

module.exports = { testViteCacheDir };
