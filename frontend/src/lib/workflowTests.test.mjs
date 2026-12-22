import assert from "node:assert/strict";
import test from "node:test";

import {
  caseChanges,
  caseFromDraft,
  checkSummary,
  comparisonSentence,
  costLabel,
  draftFromCase,
  formatUsd,
  newCheckDraft,
  nextCaseId,
  rattishProviderId,
  shortRevision,
  starterInputs,
  useModelMutations,
  variantLabel,
} from "./workflowTests.js";

const sample = {
  id: "cats",
  name: "Cats",
  inputs: { topic: "cats" },
  expectStatus: "failed",
  checks: [
    { type: "text", target: "outputs.summary", contains: "Cats", ignoreCase: true },
    { type: "json", target: "nodes.write.score", oneOf: [1, 2] },
    { type: "json", target: "outputs.extra", exists: false },
    { type: "command", command: "grep -q cat", exitCode: 1, timeoutSeconds: 5 },
    { type: "judge", criteria: "Mentions cats.", provider: "codex", label: "On topic" },
  ],
};

test("a case survives a round trip through the editor draft", () => {
  const draft = draftFromCase(sample);
  assert.equal(draft.otherInputs, JSON.stringify({ topic: "cats" }, null, 2));
  assert.deepEqual(draft.checks.map((check) => check.operator), ["contains", "oneOf", "missing", "", ""]);
  assert.equal(draft.checks[1].value, "[1,2]");
  assert.deepEqual(caseFromDraft(draft).case, sample);
});

test("a command check keeps its shell through the editor, and auto is left out", () => {
  const withShell = { id: "shell", inputs: {}, checks: [{ type: "command", command: "cmp -s a b", shell: "bash" }] };
  const draft = draftFromCase(withShell);
  assert.equal(draft.checks[0].shell, "bash");
  assert.deepEqual(caseFromDraft(draft).case, withShell);
  draft.checks[0].shell = "auto";
  assert.equal("shell" in caseFromDraft(draft).case.checks[0], false);
  assert.equal(draftFromCase({ id: "x", checks: [{ type: "command", command: "ls", shell: "zsh" }] }).checks[0].shell, "auto");
});

test("editing a case keeps its trigger events", () => {
  const webhookCase = {
    id: "approved",
    inputs: {},
    triggerEvents: [{ type: "webhook", trigger_id: "test", payload: { action: "publish" } }],
    checks: [],
  };
  const draft = draftFromCase(webhookCase);
  draft.name = "Approved request";
  assert.deepEqual(caseFromDraft(draft).case, { ...webhookCase, name: "Approved request" });
});

test("editor drafts stay text until save and explain bad values", () => {
  const draft = draftFromCase(sample);
  // A half-typed JSON value is kept as typed; only saving checks it.
  draft.checks[1].value = "[1,";
  assert.equal(draft.checks[1].value, "[1,");
  assert.match(caseFromDraft(draft).error, /Check 2: the value must be JSON/);
  draft.checks[1].value = "3";
  assert.match(caseFromDraft(draft).error, /needs a JSON list/);
  draft.checks[1].value = "[3]";
  draft.otherInputs = "[1]";
  assert.match(caseFromDraft(draft).error, /Other inputs must be a JSON object/);
  draft.otherInputs = "";
  assert.deepEqual(caseFromDraft(draft).case.inputs, {});
  draft.checks[3].exitCode = "300";
  assert.match(caseFromDraft(draft).error, /exit code must be a whole number/);
  draft.checks[3].exitCode = "0";
  draft.checks[4].criteria = "  ";
  assert.match(caseFromDraft(draft).error, /describe what the model should check/);
});

const SPECS = {
  topic: { type: "string", required: true, schema: { type: "string" } },
  count: { type: "integer", required: false, default: 3, schema: { type: "integer", minimum: 1 } },
  tags: { type: "array", required: false, schema: { type: "array" } },
  note: { type: "string", required: false, schema: { type: "string" } },
};

test("declared inputs become typed fields and every other key stays in the Other inputs JSON", () => {
  const stored = { id: "x", inputs: { tags: ["a"], old_name: "kept", topic: "cats", note: "" }, checks: [] };
  const draft = draftFromCase(stored, SPECS);
  assert.deepEqual(draft.inputValues, { tags: ["a"], topic: "cats", note: "" });
  assert.deepEqual(JSON.parse(draft.otherInputs), { old_name: "kept" });
  assert.equal(draft.showOtherInputs, true);
  // Loading and saving changes nothing, key order and the empty string included.
  assert.equal(JSON.stringify(caseFromDraft(draft).case), JSON.stringify(stored));

  // Field drafts are typed when saved, and an emptied optional field is left out.
  draft.inputValues = { ...draft.inputValues, count: "7", tags: '["b", "c"]' };
  assert.deepEqual(caseFromDraft(draft).case.inputs, { tags: ["b", "c"], old_name: "kept", topic: "cats", note: "", count: 7 });
  draft.inputValues = { ...draft.inputValues, count: "" };
  assert.equal("count" in caseFromDraft(draft).case.inputs, false);

  // Bad values are named per field, and a declared key can't hide in the JSON box.
  draft.inputValues = { ...draft.inputValues, count: "1.5", topic: "" };
  const refused = caseFromDraft(draft);
  assert.deepEqual(refused.inputErrors, { count: "Enter a whole number", topic: "Required" });
  draft.expectStatus = "failed";
  assert.deepEqual(caseFromDraft(draft).inputErrors, { count: "Enter a whole number" }, "a failing case may leave a required input out");
  draft.inputValues = { ...draft.inputValues, count: "2" };
  draft.otherInputs = '{"topic": "dogs"}';
  assert.match(caseFromDraft(draft).error, /topic has its own field/);
});

test("a new case starts from the declared defaults, and a workflow that doesn't compile keeps every input as JSON", () => {
  assert.deepEqual(starterInputs(SPECS), { count: 3 });
  assert.deepEqual(starterInputs(null), {});
  const fresh = draftFromCase({ id: "case-1", inputs: starterInputs(SPECS) }, SPECS);
  assert.equal(fresh.otherInputs, "");
  assert.equal(fresh.showOtherInputs, false);
  fresh.inputValues = { ...fresh.inputValues, topic: "birds" };
  assert.deepEqual(caseFromDraft(fresh).case.inputs, { count: 3, topic: "birds" });

  const uncompiled = draftFromCase({ id: "x", inputs: { topic: "cats" } }, null);
  assert.deepEqual(uncompiled.inputValues, {});
  assert.equal(uncompiled.showOtherInputs, true);
  assert.deepEqual(caseFromDraft(uncompiled).case.inputs, { topic: "cats" });
});

test("case IDs must be valid and unique", () => {
  const draft = draftFromCase({ id: "bad id" });
  assert.match(caseFromDraft(draft).error, /case ID must start/);
  draft.id = "taken";
  assert.match(caseFromDraft(draft, ["taken"]).error, /already uses the ID taken/);
  assert.equal(nextCaseId([{ id: "case-2" }, { id: "other" }]), "case-3");
  assert.equal(nextCaseId([{ id: "case-1" }]), "case-2");
});

test("new checks default to the workflow outputs and omit defaults when saved", () => {
  const draft = draftFromCase({ id: "x", checks: [] });
  draft.checks.push(newCheckDraft("text"));
  draft.checks[0].value = "hello";
  draft.checks.push(newCheckDraft("command"));
  draft.checks[1].command = "true";
  assert.deepEqual(caseFromDraft(draft).case.checks, [
    { type: "text", contains: "hello" },
    { type: "command", command: "true" },
  ]);
});

test("costs, revisions and comparisons read as short sentences", () => {
  assert.equal(formatUsd(0), "$0");
  assert.equal(formatUsd(0.004), "$0.0040");
  assert.equal(formatUsd(1.234), "$1.23");
  assert.equal(formatUsd(null), "unknown");
  assert.equal(costLabel({ modelCalls: 0, costUsd: 0, costComplete: true }), "$0");
  assert.equal(costLabel({ modelCalls: 4, costUsd: 0.04, costComplete: true }), "~$0.04");
  assert.equal(costLabel({ modelCalls: 4, costUsd: 0.02, costComplete: false }), "≥$0.02");
  assert.equal(costLabel({ modelCalls: 4, costUsd: null, costComplete: false }), "cost unknown");
  assert.equal(shortRevision("sha256:abcdef0123456789"), "abcdef012345");
  const comparison = {
    previousRevision: "sha256:0011223344556677",
    summary: { broke: 1, fixed: 2, same: 3 },
    cases: [{ id: "a", change: "broke" }, { id: "b", change: "fixed" }],
  };
  assert.equal(comparisonSentence(comparison), "Compared with revision 001122334455: 1 broke, 2 fixed.");
  assert.deepEqual(caseChanges(comparison), { a: "broke", b: "fixed" });
  assert.equal(checkSummary(sample.checks[0]), 'outputs.summary contains "Cats"');
  assert.equal(checkSummary(sample.checks[2]), "outputs.extra is missing");
  assert.equal(checkSummary(sample.checks[4]), "On topic");
});

test("Try another model labels the variant and writes it the way the graph editor does", () => {
  assert.equal(rattishProviderId("claude_code"), "claude-code");
  assert.equal(rattishProviderId("openai_api"), "openai-api");
  const models = [{ node: "write", provider: "claude-code", model: "claude-sonnet-5-5" }];
  assert.equal(variantLabel({ models }), "write: claude-code claude-sonnet-5-5");
  assert.equal(variantLabel(null), "");
  assert.deepEqual(useModelMutations(models), [
    { kind: "set_field", target: { node: "write" }, field: "provider", valueSource: "claude-code" },
    { kind: "set_field", target: { node: "write" }, field: "model", value: "claude-sonnet-5-5" },
  ]);
});
