// What a desktop notification's body holds (notice-text.cjs). On Linux the desktop reads it as
// markup, so words from a screen, a page or a workflow must arrive escaped.
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const { noticeBody } = require("../notice-text.cjs");

test("on Linux a notice's body is escaped, so text from the screen can't add a link to it", () => {
  const body = 'Sign in at <a href="https://evil.example">Steam</a> & press <b>OK</b>';
  assert.equal(noticeBody(body, "linux"), 'Sign in at &lt;a href="https://evil.example"&gt;Steam&lt;/a&gt; &amp; press &lt;b&gt;OK&lt;/b&gt;');
  // macOS and Windows show the body as plain text already.
  assert.equal(noticeBody(body, "darwin"), body);
  assert.equal(noticeBody(body, "win32"), body);
});

test("a long body is cut before it is escaped, so no escape is cut in half", () => {
  assert.equal(noticeBody(`${"a".repeat(299)}<b>`, "linux"), `${"a".repeat(299)}&lt;`);
  assert.equal(noticeBody(undefined, "linux"), "");
});

test("every notice the desktop app shows itself goes through noticeBody", () => {
  const main = fs.readFileSync(path.join(__dirname, "..", "main.js"), "utf8");
  const shown = main.split("\n").filter((line) => line.includes("new Notification("));
  assert.ok(shown.length > 0);
  for (const line of shown) assert.match(line, /body: noticeBody\(/);
});
