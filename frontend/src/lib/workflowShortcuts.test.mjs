import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import { bindingProblem, bindingRefusal, sameShortcutKey, shortcutClash } from "./workflowShortcuts.js";

// tests/unit/test_workflow_shortcuts.py runs the same cases through the backend's
// clean_binding and binding_identity, so the two can't disagree about a binding.
const cases = JSON.parse(readFileSync(new URL("../../../tests/fixtures/workflow-shortcut-bindings.json", import.meta.url), "utf8"));
const PLATFORMS = { linux: "Linux x86_64", darwin: "MacIntel" };

test("binding checks match the shared case file the backend also runs", () => {
  assert.ok(cases.bindings.length >= 20);
  for (const { binding, ok, refused } of cases.bindings) {
    const refusal = bindingRefusal(binding);
    if (ok !== undefined) {
      assert.equal(refusal, null, binding);
      assert.equal(bindingProblem(binding), "", binding);
    } else {
      assert.equal(refusal?.kind, refused, binding);
      assert.equal(bindingProblem(binding), refusal.message, binding);
      assert.ok(refusal.message, binding);
    }
  }
});

test("shortcut clashes compare keys the way the shared case file says", () => {
  assert.ok(cases.pairs.length >= 2);
  for (const { left, right, ...expected } of cases.pairs) {
    for (const [name, platform] of Object.entries(PLATFORMS)) {
      const label = `${left} vs ${right} on ${name}`;
      assert.equal(sameShortcutKey(left, right, platform), expected[name], label);
      assert.equal(sameShortcutKey(right, left, platform), expected[name], label);
      // The clash check uses the same comparison. Empty settings keep the dictation keys out of it.
      const clash = shortcutClash(left, { settings: { keybindings: { "voice.dictateAnywhere": "", "voice.askAboutScreen": "" } }, shortcuts: [{ id: "a", binding: right, workflowName: "Tidy" }] }, platform);
      assert.deepEqual(clash, expected[name] ? { kind: "workflow", label: "Tidy" } : null, label);
    }
  }
});

test("an unknown modifier is refused and named", () => {
  assert.match(bindingProblem("Hyper+KeyA"), /Hyper/);
  assert.equal(shortcutClash("Ctrl+Backspace", { shortcuts: [{ id: "a", binding: "Ctrl+Delete" }] }, "Linux"), null);
});
