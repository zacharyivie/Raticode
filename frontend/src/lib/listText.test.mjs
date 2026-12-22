import { test } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { andList } from "./listText.js";

test("andList joins words with commas and a final and, without a comma before and", () => {
  assert.equal(andList([]), "");
  assert.equal(andList(), "");
  assert.equal(andList(["a"]), "a");
  assert.equal(andList(["a", "b"]), "a and b");
  assert.equal(andList(["a", "b", "c"]), "a, b and c");
  assert.equal(andList(["X", "LinkedIn", "Discord", "Bluesky"]), "X, LinkedIn, Discord and Bluesky");
});

test("andList leaves the list it was given as it was", () => {
  const items = ["a", "b", "c"];
  andList(items);
  assert.deepEqual(items, ["a", "b", "c"]);
});

test("the renderer has no other copy of the a, b and c join", () => {
  const root = fileURLToPath(new URL("../", import.meta.url));
  // Built in two parts so this file doesn't match itself.
  const join = "slice(0, -1)" + '.join(", ")';
  const copies = fs.readdirSync(root, { recursive: true })
    .filter(file => /\.(jsx?|mjs)$/.test(file) && file !== path.join("lib", "listText.js"))
    .filter(file => fs.readFileSync(path.join(root, file), "utf8").includes(join));
  assert.deepEqual(copies, []);
});
