import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { apiUrl } from "./api.js";

const SOURCE_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");

function sourceFiles(directory) {
  return fs.readdirSync(directory, { withFileTypes: true }).flatMap(entry => {
    const full = path.join(directory, entry.name);
    if (entry.isDirectory()) return sourceFiles(full);
    return /\.(?:js|jsx|mjs)$/.test(entry.name) && !/\.test\.mjs$/.test(entry.name) ? [full] : [];
  });
}

test("apiUrl already adds /api, so a path that starts with /api asks for an address the backend doesn't have", () => {
  const previousWindow = globalThis.window;
  globalThis.window = { goferApiBaseUrl: "http://127.0.0.1:8765" };
  try {
    assert.equal(apiUrl("/chat/attachments/locate"), "http://127.0.0.1:8765/api/chat/attachments/locate");
    assert.equal(apiUrl("/api/chat/attachments/locate"), "http://127.0.0.1:8765/api/api/chat/attachments/locate");
  } finally {
    if (previousWindow === undefined) delete globalThis.window;
    else globalThis.window = previousWindow;
  }
});

// A sent picture was listed as "No longer available" because its tile looked the file up
// at /api/api/chat/attachments/locate, which the backend answers with 404.
test("no window code passes apiUrl a path that already starts with /api", () => {
  const doubled = sourceFiles(SOURCE_ROOT).flatMap(file => fs.readFileSync(file, "utf8").split("\n")
    .flatMap((line, index) => /apiUrl\(\s*[`"']\/api\//.test(line) ? [`${path.relative(SOURCE_ROOT, file)}:${index + 1}`] : []));
  assert.deepEqual(doubled, []);
});
