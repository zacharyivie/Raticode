// Whether the app Rem is set to use can run here, read from provider capabilities
// (GET /provider/capabilities). Settings › Rem and Rem home's welcome both use it, so a
// saved app that isn't installed, is turned off or needs sign-in is named, never swapped
// for the first app that works. The welcome may offer that app as a button; only the
// user's press saves it.

import { PROVIDER_NAMES } from "./providerNames.js";

// Short words for a select option, such as "Codex (not installed)".
export const PROVIDER_PROBLEM_LABELS = {
  missing: "not installed",
  off: "turned off",
  sign_in: "needs sign-in",
};

/** The app's display name, from capabilities when they list it. */
export function providerName(capabilities, id) {
  const listed = Array.isArray(capabilities) ? capabilities.find((item) => item.id === id) : null;
  return listed?.displayName || PROVIDER_NAMES[id] || id;
}

/** True when Rem and the settings selects may use this app. */
export function providerUsable(provider) {
  return Boolean(provider?.available) && provider.enabled !== false;
}

/**
 * Why the saved app can't run here: { kind: "missing" | "off" | "sign_in", name }, or null
 * when it is fine or its state isn't known yet (capabilities still loading). An id the
 * capabilities don't list counts as not installed.
 */
export function providerProblem(capabilities, id) {
  if (!id || !Array.isArray(capabilities) || !capabilities.length) return null;
  const provider = capabilities.find((item) => item.id === id);
  const name = providerName(capabilities, id);
  if (!provider) return { kind: "missing", name };
  if (typeof provider.available !== "boolean") return null;
  if (!provider.available) return { kind: "missing", name };
  if (provider.enabled === false) return { kind: "off", name };
  if (provider.discoveryStatus === "unauthenticated") return { kind: "sign_in", name };
  return null;
}

/**
 * True when the capabilities list apps, each one's state is known, and none of them can
 * run here: no coding app is installed and turned on.
 */
function noProviderUsable(capabilities) {
  if (!Array.isArray(capabilities) || !capabilities.length) return false;
  return capabilities.every((item) => typeof item.available === "boolean" && !providerUsable(item));
}

/**
 * Why Rem can't run here: { kind: "none" } when no app at all is usable, else the saved app's
 * own problem from providerProblem, or null.
 */
export function remProviderProblem(capabilities, id) {
  if (noProviderUsable(capabilities)) return { kind: "none", name: id ? providerName(capabilities, id) : "" };
  return providerProblem(capabilities, id);
}

/**
 * The app Rem's welcome offers in place of a saved app that isn't installed or is turned off:
 * { id, name } of the first other usable app in Settings order, skipping apps known to
 * need sign-in. If the saved app needs sign-in, the welcome offers no switch.
 */
export function remProviderSwitch(capabilities, id, problem) {
  if (problem?.kind !== "missing" && problem?.kind !== "off") return null;
  if (!Array.isArray(capabilities)) return null;
  const other = capabilities.find((item) =>
    item.id !== id && !item.settingsPending && providerUsable(item) && item.discoveryStatus !== "unauthenticated"
  );
  return other ? { id: other.id, name: providerName(capabilities, other.id) } : null;
}

export const REM_MODEL_FIELDS = {
  provider: ["model", "effort"],
  chatProvider: ["chatModel", "chatEffort"],
  computerProvider: ["computerModel", "computerEffort"],
};

/** Switching provider resets only that row's model and effort. */
export function remProviderSwitchChanges(field, id) {
  const [model, effort] = REM_MODEL_FIELDS[field];
  return [
    [`assistant.${field}`, id],
    [`assistant.${model}`, ""],
    [`assistant.${effort}`, ""],
  ];
}

/**
 * Where Settings › Providers fixes a problem: an app that isn't installed, or no app at all,
 * opens the Not installed group; any other app opens its own row.
 */
export function providerSettingsTarget(id, problem) {
  const missing = problem?.kind === "missing" || problem?.kind === "none";
  return { category: "providers", selectors: [
    missing ? '[data-provider-group="missing"] button' : `[data-provider="${id}"] button`,
    '[data-provider-part="coding-apps"]',
  ] };
}

/** The app that writes Rem's chat replies: its own chat provider, else the default provider. */
export function remChatProviderId(assistant) {
  return assistant?.chatProvider || assistant?.provider || "";
}

/** Rem home's welcome line for an app Rem can't use, or for no usable app at all. */
export function remProviderProblemText(problem) {
  if (!problem) return "";
  if (problem.kind === "none") return "No coding app is ready on this computer. Rem needs one, such as Claude Code or Codex, installed and signed in.";
  if (problem.kind === "sign_in") return `Rem's app, ${problem.name}, needs you to sign in. Sign in from Settings › Providers, or choose another in Settings › Rem.`;
  if (problem.kind === "off") return `Rem's app, ${problem.name}, is turned off on this computer. Choose another in Settings › Rem.`;
  return `Rem's app, ${problem.name}, isn't installed on this computer. Choose another in Settings › Rem.`;
}
