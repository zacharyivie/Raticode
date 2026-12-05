// A provider can hide an alias whose full model is already listed. The alias still
// appears where it is the saved choice, so saved work never shows as unavailable.
export function menuModels(provider, ...selected) {
  return (provider?.models ?? []).filter(model => model.listed !== false || selected.includes(model.id));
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
