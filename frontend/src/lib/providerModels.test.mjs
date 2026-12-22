import assert from "node:assert/strict";
import test from "node:test";
import { antigravityFamily, apiModelChoices, menuModels } from "./providerModels.js";

const provider = {
  models: [
    { id: "claude-haiku-5-5", displayName: "Haiku 5.5", listed: true },
    { id: "sonnet[1m]", displayName: "Sonnet 5.5 (1M context)", listed: true },
    { id: "haiku", displayName: "Haiku alias (Haiku 5.5)", listed: false },
    { id: "gpt", displayName: "From a provider that doesn't send the field" },
  ],
};

test("menus leave out aliases of models that are already listed", () => {
  assert.deepEqual(menuModels(provider).map(model => model.id), ["claude-haiku-5-5", "sonnet[1m]", "gpt"]);
});

test("a saved alias stays visible where it is selected", () => {
  assert.deepEqual(menuModels(provider, "haiku").map(model => model.id), ["claude-haiku-5-5", "sonnet[1m]", "haiku", "gpt"]);
});

test("a missing provider has no models", () => {
  assert.deepEqual(menuModels(undefined, "haiku"), []);
});

// agy 1.5.24 lists gemini-4-hydrogen-xhigh, and Google's docs name gemini-4-neon-xhigh for
// Neon's Extra High level: a saved xhigh ID belongs to its model, with xhigh as its effort.
test("a saved Antigravity xhigh model ID picks its model and the Extra High effort", () => {
  const models = [{ id: "gemini-4-neon-high", displayName: "Gemini 4 Neon" }, { id: "gemini-4-hydrogen-high", displayName: "Gemini 4 Hydrogen" }];
  assert.deepEqual(antigravityFamily(models, "gemini-4-neon-xhigh"), { family: models[0], effort: "xhigh" });
  assert.deepEqual(antigravityFamily(models, "gemini-4-hydrogen-low"), { family: models[1], effort: "low" });
  assert.deepEqual(antigravityFamily(models, "gemini-4-neon-high"), { family: models[0], effort: "" });
  assert.deepEqual(antigravityFamily(models, "gemini-4-carbon-xhigh"), { family: null, effort: "" });
  assert.deepEqual(antigravityFamily(models, ""), { family: null, effort: "" });
});

test("official API profiles offer only supported model speeds and local IDs stay verbatim", () => {
  const speeds = { fast: ["terra", "sol"], ultrafast: ["sol"] };
  assert.deepEqual(apiModelChoices(speeds, ["terra", "terra@fast"]).map(item => item.id),
    ["terra", "terra@fast", "sol", "sol@fast", "sol@ultrafast"]);
  assert.deepEqual(apiModelChoices(undefined, ["terra"]), [{ id: "terra" }]);
});
