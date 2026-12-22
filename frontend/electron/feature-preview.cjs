const fs = require("node:fs");
const path = require("node:path");

// Feature previews the backend reads at startup. A stored choice wins over the
// inherited environment, so developers who launch with the variable keep it
// until they choose otherwise in Settings.
const BACKEND_FEATURES = Object.freeze({
  "device-network": "RATICODE_DEVICE_EXPERIMENTAL_NETWORK",
  "computer-use": "RATICODE_COMPUTER_USE",
});
// RT Computer Use has no action limit unless the user sets one in Settings.
const ACTION_LIMIT_ID = "computer-action-limit";
const MAX_ACTION_LIMIT = 100_000;

function validActionLimit(value) {
  return Number.isSafeInteger(value) && value >= 1 && value <= MAX_ACTION_LIMIT;
}

function readFeatureChoices(file) {
  let stored;
  try { stored = JSON.parse(fs.readFileSync(file, "utf8")); }
  catch (error) { if (error.code === "ENOENT" || error instanceof SyntaxError) return {}; throw error; }
  const choices = {};
  for (const id of [...Object.keys(BACKEND_FEATURES), "computer-auto", "computer-notice"]) {
    if (typeof stored?.[id] === "boolean") choices[id] = stored[id];
  }
  if (validActionLimit(stored?.[ACTION_LIMIT_ID])) choices[ACTION_LIMIT_ID] = stored[ACTION_LIMIT_ID];
  return choices;
}

// The action limit takes a number of actions, or false to turn it off.
function writeFeatureChoice(file, id, enabled) {
  if (id === ACTION_LIMIT_ID) {
    if (enabled !== false && !validActionLimit(enabled)) {
      throw new Error(`Choose a whole number of actions from 1 to ${MAX_ACTION_LIMIT.toLocaleString("en-US")}.`);
    }
    return saveChoices(file, { [id]: enabled === false ? undefined : enabled });
  }
  if (id !== "computer-auto" && !Object.hasOwn(BACKEND_FEATURES, id)) throw new Error("Unknown feature preview.");
  if (typeof enabled !== "boolean") throw new Error("Choose on or off.");
  return saveChoices(file, { [id]: enabled });
}

function saveChoices(file, changes) {
  const choices = { ...readFeatureChoices(file), ...changes };
  fs.mkdirSync(path.dirname(file), { recursive: true });
  fs.writeFileSync(file, `${JSON.stringify(choices, null, 2)}\n`, "utf8");
  return choices;
}

// Read once per session. A settings change never upgrades a running turn.
function computerPermissions(file) {
  const choices = readFeatureChoices(file);
  return {
    auto: choices["computer-auto"] !== false,
    seen: choices["computer-notice"] === true && typeof choices["computer-auto"] === "boolean",
    save: auto => saveChoices(file, { "computer-auto": auto, "computer-notice": true }),
  };
}

// Read once per session, like the permissions. 0 means no limit.
function computerActionLimit(file) {
  return readFeatureChoices(file)[ACTION_LIMIT_ID] ?? 0;
}

function featureStates(choices, env) {
  const states = Object.fromEntries(Object.entries(BACKEND_FEATURES).map(([id, variable]) => [
    id, typeof choices[id] === "boolean" ? choices[id] : env[variable] === "1",
  ]));
  if (states["computer-use"]) {
    states["computer-auto"] = choices["computer-auto"] !== false;
    states[ACTION_LIMIT_ID] = choices[ACTION_LIMIT_ID] ?? 0;
  }
  return states;
}

function featureEnv(choices, env) {
  const next = { ...env };
  for (const [id, variable] of Object.entries(BACKEND_FEATURES)) {
    if (choices[id] === true) next[variable] = "1";
    else if (choices[id] === false) delete next[variable];
  }
  return next;
}

module.exports = { ACTION_LIMIT_ID, BACKEND_FEATURES, computerActionLimit, computerPermissions, featureEnv, featureStates, readFeatureChoices, writeFeatureChoice };
