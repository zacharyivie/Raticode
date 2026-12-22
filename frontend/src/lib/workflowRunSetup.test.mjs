import assert from "node:assert/strict";
import test from "node:test";

import { coerceWorkflowParameters } from "./workflowRunSetup.js";

test("an input pattern JavaScript can't compile is left to the backend instead of throwing", () => {
  // Python's inline flag is valid for the backend's check but not for JavaScript.
  const workflow = { inputs: { animal: { type: "string", schema: { type: "string", pattern: "(?i)^cats$" } } } };
  const checked = coerceWorkflowParameters(workflow, { animal: "Cats" });
  assert.deepEqual(checked.errors, {});
  assert.equal(checked.parameters.animal, "Cats");
  // A pattern JavaScript can compile still checks the value here.
  const strict = { inputs: { code: { type: "string", schema: { type: "string", pattern: "^[A-Z]{3}$" } } } };
  assert.deepEqual(coerceWorkflowParameters(strict, { code: "ABC" }).errors, {});
  assert.equal(coerceWorkflowParameters(strict, { code: "abcd" }).errors.code, "Does not match the required format");
});
