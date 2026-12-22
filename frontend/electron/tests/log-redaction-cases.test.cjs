// The Electron log redactor against the cases app_log.py's tests read too, so the two
// copies of the redactor can't drift apart.
const assert = require("node:assert/strict");
const test = require("node:test");
const { redactLog } = require("../app-log.cjs");
const { cases } = require("../../../tests/fixtures/log-redaction-cases.json");

test("redactLog gives each shared case's expected text", () => {
  assert.ok(cases.filter(item => item.group === "round 16 probe").length >= 14);
  for (const item of cases) {
    assert.equal(redactLog(item.input), item.expected, item.name);
    if (item.group === "kept") assert.equal(item.expected, item.input, item.name);
    else assert.notEqual(item.expected, item.input, item.name);
  }
});

test("repeated token starts are redacted in linear time", () => {
  for (const text of ["eyJ-".repeat(100000), "-----BEGIN " + "PRIVATE KEY ".repeat(33000)]) {
    const started = performance.now();
    redactLog(text);
    assert.ok(performance.now() - started < 1000, text.slice(0, 20));
  }
  const token = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.c2lnbmF0dXJl";
  assert.ok(!redactLog(`Bearer-less ${token} here`).includes(token));
});
