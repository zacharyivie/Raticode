require("./test-tmp.cjs");
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { secretFile } = require("../secret-files.cjs");

// tests/unit/test_secret_file_names.py checks the same names against rem_home.py.
const FIXTURE = path.join(__dirname, "..", "..", "..", "tests", "fixtures", "secret-file-names.json");

test("the Electron copy of the key and credential file names matches the shared list", () => {
  const { match, no_match: noMatch } = JSON.parse(fs.readFileSync(FIXTURE, "utf8"));
  assert.ok(match.length && noMatch.length);
  for (const name of match) assert.equal(secretFile(path.join("/project", name)), true, name);
  for (const name of noMatch) assert.equal(secretFile(path.join("/project", name)), false, name);
});
