import { apiModelChoices, menuModels } from "../lib/providerModels.js";
import { useProviderSettingsCapabilities } from "../lib/useProviderSettingsCapabilities.js";

// These fields also accept a remote computer's model ID. Suggest local choices
// without replacing the draft or limiting the field to this computer's models.
export function ModelSuggestions({ id, provider, speedModels }) {
  const direct = provider === "openai_api" || provider === "anthropic_api";
  const { capabilities } = useProviderSettingsCapabilities(!direct && Boolean(provider));
  const models = direct ? apiModelChoices(speedModels)
    : menuModels(capabilities.find(item => item.id === provider));
  return <>
    <datalist id={id}>{models.map(model =>
      <option key={model.id} value={model.id}>{model.displayName || model.id}</option>)}</datalist>
    {models.some(item => item.speed) && <p className="text-[11px] leading-4 text-muted">
      {provider === "cursor" ? "Choose a Fast model for faster replies." : "Choose a model ending in @fast for faster replies."} This can cost more.
    </p>}
  </>;
}
