// The one runner behind test:chrome-browser, test:edge-browser and
// test:firefox-browser: it starts the right studio test for each engine and
// removes the test's profile folder afterwards, for every engine.
require("./test-tmp.cjs");
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const FRONTEND = path.join(__dirname, "..", "..");
const { ENGINES, runEngine } = require("../../browser-tests/run-engine-browser.cjs");

// A stand-in for Electron: it makes a test profile the way the studio tests do,
// prints it, writes its arguments where the test can read them, and exits with
// FAKE_EXIT.
function fakeElectron(dir) {
  const file = path.join(dir, "fake-electron");
  fs.writeFileSync(file, `#!${process.execPath}
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const profile = fs.mkdtempSync(path.join(os.tmpdir(), "raticode-fake-studio-test-"));
fs.mkdirSync(path.join(profile, process.env.FAKE_PROFILE_FOLDER));
fs.writeFileSync(process.env.FAKE_ARGS_FILE, JSON.stringify(process.argv.slice(2)));
console.log("RATICODE_TEST_PROFILE=" + profile);
process.exit(Number(process.env.FAKE_EXIT || 0));
`, { mode: 0o755 });
  return file;
}

async function runFake(engineId, exitCode = 0) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "run-engine-browser-"));
  const argsFile = path.join(dir, "args.json");
  const env = {
    ...process.env,
    RATICODE_TEST_VISIBLE: "1",
    FAKE_ARGS_FILE: argsFile,
    FAKE_EXIT: String(exitCode),
    FAKE_PROFILE_FOLDER: ENGINES[engineId].profileFolder,
  };
  let error = null;
  let printed = "";
  const output = { write: (chunk) => { printed += String(chunk); } };
  try {
    await runEngine(engineId, { electron: fakeElectron(dir), env, output });
  } catch (caught) {
    error = caught;
  }
  const args = JSON.parse(fs.readFileSync(argsFile, "utf8"));
  fs.rmSync(dir, { recursive: true, force: true });
  const profile = /RATICODE_TEST_PROFILE=(\S+)/.exec(printed)[1];
  return { args, error, profile };
}

// The stand-in is a script started through its #! line, which Windows can't run.
const POSIX_ONLY = { skip: process.platform === "win32" };

for (const [engineId, testFile, engineArgs] of [
  ["chrome", "chromium-studio.browser.cjs", ["chrome"]],
  ["edge", "chromium-studio.browser.cjs", ["edge"]],
  ["firefox", "firefox-studio.browser.cjs", []],
]) {
  test(`${engineId} runs ${testFile} and removes the test profile folder`, POSIX_ONLY, async () => {
    const { args, error, profile } = await runFake(engineId);
    assert.equal(error, null);
    assert.deepEqual(args, [path.join(__dirname, testFile), ...engineArgs]);
    assert.equal(fs.existsSync(path.join(__dirname, testFile)), true);
    assert.equal(fs.existsSync(profile), false, `${engineId} left its test profile behind`);
  });

  test(`${engineId} removes the test profile folder when its studio test fails`, POSIX_ONLY, async () => {
    const { error, profile } = await runFake(engineId, 3);
    assert.match(String(error?.message), /studio test exited with 3/);
    assert.equal(fs.existsSync(profile), false, `${engineId} left its test profile behind`);
  });
}

test("an unknown engine is refused before anything starts", async () => {
  await assert.rejects(runEngine("safari", { electron: "/nonexistent/electron" }), /Usage: run-engine-browser\.cjs chrome\|edge\|firefox/);
});

test("each engine's npm script runs the one runner with its engine", () => {
  const { scripts } = JSON.parse(fs.readFileSync(path.join(FRONTEND, "package.json"), "utf8"));
  for (const engineId of Object.keys(ENGINES)) {
    assert.equal(scripts[`test:${engineId}-browser`], `node browser-tests/run-engine-browser.cjs ${engineId}`);
  }
});
