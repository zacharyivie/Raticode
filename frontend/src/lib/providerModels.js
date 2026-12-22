// A provider can hide an alias whose full model is already listed. The alias still
// appears where it is the saved choice, so saved work never shows as unavailable.
export function menuModels(provider, ...selected) {
  return (provider?.models ?? []).filter(model => model.listed !== false || selected.includes(model.id));
}

// Automatic follows the provider's default. A missing explicit model must never
// borrow the default model's effort options.
export function modelForSelection(provider, model) {
  const id = model && model !== "cli-default" ? model : provider?.defaultModel || provider?.models?.[0]?.id;
  return provider?.models?.find(item => item.id === id);
}

export function supportedEffort(model, effort) {
  return model?.efforts?.some(item => item.id === effort) ? effort : "";
}

// Antigravity lists each effort as its own model ID (gemini-4-neon-xhigh); the backend
// groups them under the first one listed (antigravity_models.ANTIGRAVITY_EFFORTS).
const ANTIGRAVITY_EFFORT = /-(low|medium|high|xhigh|max)$/;

// The listed Antigravity model a saved ID belongs to, and the effort its suffix names.
export function antigravityFamily(models, model) {
  if (!model) return { family: null, effort: "" };
  const base = model.replace(ANTIGRAVITY_EFFORT, "");
  const family = (models ?? []).find(item => item.id.replace(ANTIGRAVITY_EFFORT, "") === base) ?? null;
  const effort = family && model !== family.id ? model.match(ANTIGRAVITY_EFFORT)?.[1] ?? "" : "";
  return { family, effort };
}

// Only an official API profile supplies this map. A local server can name its
// models freely, even when one happens to have an official model's name.
export function apiModelChoices(speedModels, models = []) {
  const choices = new Map();
  for (const id of [...models, ...Object.values(speedModels || {}).flat()]) {
    if (!choices.has(id)) choices.set(id, { id });
    for (const [speed, supported] of Object.entries(speedModels || {})) {
      if (!supported.includes(id)) continue;
      const key = `${id}@${speed}`;
      choices.set(key, { id: key, baseModel: id, speed, displayName: `${id} · ${speed === "fast" ? "Fast" : "Ultrafast"}` });
    }
  }
  return [...choices.values()];
}
