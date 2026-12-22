import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { CLI_PROVIDER_IDS, PROVIDER_NAMES } from "./providerNames.js";

// The backend's table, read from its source so the two can't drift apart unnoticed.
function backendNames() {
  const source = readFileSync(new URL("../../../src/gofer/core/provider_groups.py", import.meta.url), "utf8");
  const table = source.match(/^PROVIDER_LABELS: dict\[str, str\] = \{\n([\s\S]*?)^\}/m);
  assert.ok(table, "PROVIDER_LABELS is in provider_groups.py");
  return Object.fromEntries([...table[1].matchAll(/^\s+"([^"]+)": "([^"]+)",$/gm)].map(([, id, name]) => [id, name]));
}

test("every provider the backend names has the same name here", () => {
  const backend = backendNames();
  assert.ok(Object.keys(backend).length >= CLI_PROVIDER_IDS.length);
  for (const [id, name] of Object.entries(backend)) assert.equal(PROVIDER_NAMES[id], name, id);
});

test("the coding apps are the backend's CLI providers, in its order, and each has a name", () => {
  const source = readFileSync(new URL("../../../src/gofer/core/provider_groups.py", import.meta.url), "utf8");
  const literal = source.match(/^ProviderId = Literal\[([^\]]+)\]/m);
  assert.ok(literal);
  assert.deepEqual(CLI_PROVIDER_IDS, [...literal[1].matchAll(/"([^"]+)"/g)].map(([, id]) => id));
  for (const id of CLI_PROVIDER_IDS) assert.ok(PROVIDER_NAMES[id], id);
  assert.equal(PROVIDER_NAMES.grok, "Grok");
});
