import { useEffect, useMemo, useRef, useState } from "react";
import { Check, ChevronDown, LoaderCircle, Sparkles } from "lucide-react";

import { apiUrl } from "../lib/api";
import { antigravityFamily as antigravityFamilyOf, menuModels } from "../lib/providerModels.js";
import { providerPickerState, useProviderSettingsCapabilities } from "../lib/useProviderSettingsCapabilities.js";

const activePickerStyle = {
  backgroundColor: "var(--model-picker-active-bg)",
  color: "var(--model-picker-active-fg)",
};

// The picker's catalog is the snapshot Settings reads, kept for the session: it shows at once
// and each provider older than 5 minutes is checked again behind it, marked as checking.
// loading is true only until this backend's first snapshot arrives, which starts no CLIs.
// A stale catalog is fine for choosing; the backend checks the choice when the turn runs.
export function useProviderCapabilities(projectRoot = "") {
  return providerPickerState(useProviderSettingsCapabilities(true, projectRoot));
}

export function ProviderModelEffortFields({
  account = null,
  allowInheritedModel = false,
  capabilities = [],
  className = "",
  disabled = false,
  effort,
  loading = false,
  menuPlacement = "above",
  model,
  onChange,
  onRefresh,
  provider,
  showProvider = true,
}) {
  const selectedProvider = useMemo(
    () => capabilities.find((item) => item.id === provider) ?? (provider ? { id: provider, models: [], error: `Provider ${provider} is not in the current catalog. Refresh or choose another provider.` } : capabilities[0] ?? null),
    [capabilities, provider],
  );
  const concreteDefaultModel = useMemo(
    () =>
      selectedProvider?.models?.find(
        (item) => item.id === selectedProvider.defaultModel && item.id.toLowerCase() !== "default",
      ) ?? null,
    [selectedProvider],
  );
  const { family: antigravityFamily, effort: nativeEffort } = provider === "antigravity"
    ? antigravityFamilyOf(selectedProvider?.models, model) : { family: null, effort: "" };
  const configuredModelValue = antigravityFamily?.id ||
    (model?.toLowerCase() === "default" && concreteDefaultModel ? concreteDefaultModel.id : model);
  const selectedModel = useMemo(
    () =>
      selectedProvider?.models?.find((item) => item.id === configuredModelValue) ??
      selectedProvider?.models?.find((item) => item.id === selectedProvider.defaultModel) ??
      selectedProvider?.models?.[0] ??
      null,
    [configuredModelValue, selectedProvider],
  );
  // Still asking this provider's CLI: the last catalog stays usable and nothing is called missing yet.
  const checking = selectedProvider?.refreshing ?? (selectedProvider?.discoveryStatus === "pending");
  const modelOptions = selectableModels(
    selectedProvider,
    configuredModelValue,
    allowInheritedModel,
    checking,
  );
  const effortOptions = selectableEfforts(selectedModel, effort);
  const selectedModelValue =
    configuredModelValue || (allowInheritedModel ? "" : selectedModel?.id ?? "");
  const selectedEffortValue = effort || nativeEffort || selectedModel?.defaultEffort || "";
  const deniedSelection = selectedProvider?.deniedModels?.includes(configuredModelValue);
  const discoveryMessage = deniedSelection ? "This model is denied. Choose an allowed model."
    : checking || ["unauthenticated", "access_denied"].includes(selectedProvider?.discoveryStatus)
    ? null : selectedProvider?.error || (!selectedProvider?.models?.length ? "No models available. Refresh to try discovery again." : "");

  useEffect(() => {
    if (disabled || model?.toLowerCase() !== "default" || !concreteDefaultModel) return;
    onChange({
      model: concreteDefaultModel.id,
      effort: effort || concreteDefaultModel.defaultEffort || "",
    });
  }, [concreteDefaultModel, disabled, effort, model, onChange]);

  useEffect(() => {
    if (disabled || !antigravityFamily || model === antigravityFamily.id) return;
    onChange({ model: antigravityFamily.id, effort: effort || nativeEffort || antigravityFamily.defaultEffort || "" });
  }, [antigravityFamily, disabled, effort, model, nativeEffort, onChange]);

  function updateProvider(nextProviderId, requestedModelId = "") {
    const nextProvider = capabilities.find((item) => item.id === nextProviderId);
    const nextModel =
      nextProvider?.models?.find((item) => item.id === requestedModelId) ??
      nextProvider?.models?.find((item) => item.id === nextProvider.defaultModel) ??
      nextProvider?.models?.[0] ??
      null;
    onChange({
      provider: nextProviderId,
      model: nextModel?.id ?? "",
      effort: nextModel?.defaultEffort ?? "",
    });
  }

  function updateModel(nextModelId) {
    if (!nextModelId) {
      onChange({ model: "", effort: "" });
      return;
    }
    const nextModel = selectedProvider?.models?.find((item) => item.id === nextModelId);
    const supportedEfforts = new Set((nextModel?.efforts ?? []).map((item) => item.id));
    onChange({
      model: nextModelId,
      effort: effort && supportedEfforts.has(effort) ? effort : nextModel?.defaultEffort ?? "",
    });
  }

  if (loading) return <ProviderPickerSkeleton className={className} showProvider={showProvider} />;

  return (
    <div className={`space-y-2 ${className}`.trim()}>
      <ModelPicker
        allowInheritedModel={allowInheritedModel}
        capabilities={capabilities}
        checking={checking}
        disabled={disabled}
        effortOptions={effortOptions}
        modelOptions={modelOptions}
        selectedEffortValue={selectedEffortValue}
        selectedModel={selectedModel}
        selectedModelValue={selectedModelValue}
        selectedProvider={selectedProvider}
        showProvider={showProvider}
        menuPlacement={menuPlacement}
        onEffortChange={(nextEffort) => onChange({ effort: nextEffort })}
        onModelChange={updateModel}
        onProviderChange={updateProvider}
      />
      {account?.menu ? <AccountPicker account={account} disabled={disabled} providerName={selectedProvider?.displayName ?? selectedProvider?.id ?? "Provider"} /> : null}
      <ProviderAuthentication key={selectedProvider?.id} provider={selectedProvider} disabled={disabled} />
      {discoveryMessage ? (
        <div className="flex items-center justify-between gap-3 rounded-[10px] border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800 dark:text-amber-200">
          <span className="min-w-0">{discoveryMessage}</span>
          {onRefresh ? (
            <button
              className="shrink-0 font-semibold text-amber-800 underline underline-offset-2 hover:text-amber-950 disabled:opacity-60 dark:text-amber-200"
              disabled={disabled}
              type="button"
              onClick={onRefresh}
            >
              Refresh
            </button>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}

// The picker's own shape while this backend's first snapshot is read, which starts no CLIs and
// takes a moment, so the message box doesn't jump when the picker fills in.
function ProviderPickerSkeleton({ className = "", showProvider = true }) {
  return <div role="status" aria-label="Loading providers and models" aria-busy="true" className={className}>
    <div aria-hidden="true" data-picker-skeleton className={`grid h-9 w-full items-center gap-2 rounded-full border border-line bg-slate-50 px-3 ${
      showProvider ? "grid-cols-[minmax(0,1.34fr)_minmax(0,1.57fr)_minmax(0,0.89fr)]" : "grid-cols-[minmax(0,1.57fr)_minmax(0,0.89fr)]"}`}>
      {(showProvider ? ["w-3/4", "w-2/3", "w-1/2"] : ["w-2/3", "w-1/2"]).map(width =>
        <span key={width} className={`view-skeleton-bar mx-auto h-2.5 ${width}`} />)}
    </div>
  </div>;
}

function ModelPicker({
  allowInheritedModel,
  capabilities,
  checking = false,
  disabled,
  effortOptions,
  menuPlacement,
  modelOptions,
  onEffortChange,
  onModelChange,
  onProviderChange,
  selectedEffortValue,
  selectedModel,
  selectedModelValue,
  selectedProvider,
  showProvider,
}) {
  const pickerRef = useRef(null);
  const providerTriggerRef = useRef(null);
  const modelTriggerRef = useRef(null);
  const effortTriggerRef = useRef(null);
  const [openMenu, setOpenMenu] = useState(null);

  useEffect(() => {
    if (!openMenu) return undefined;
    window.requestAnimationFrame(() => {
      pickerRef.current
        ?.querySelector(`[data-picker-menu="${openMenu}"] [role="option"]:not(:disabled)`)
        ?.focus();
    });
    function handlePointerDown(event) {
      if (!pickerRef.current?.contains(event.target)) setOpenMenu(null);
    }
    window.addEventListener("pointerdown", handlePointerDown);
    return () => window.removeEventListener("pointerdown", handlePointerDown);
  }, [openMenu]);

  const displayedEffortValue = selectedEffortValue || selectedModel?.defaultEffort || "";
  const selectedEffort = effortOptions.find((item) => item.id === displayedEffortValue);
  const providerName = selectedProvider?.displayName ?? selectedProvider?.id ?? "Provider";
  const modelName = selectedProvider?.deniedModels?.includes(selectedModelValue) ? "Model denied" :
    modelOptions.find((item) => item.id === selectedModelValue)?.label ??
    selectedModel?.displayName ??
    selectedModel?.id ??
    (allowInheritedModel ? "Inherit agent" : "Models unavailable");

  function triggerRefFor(menu) {
    if (menu === "provider") return providerTriggerRef;
    if (menu === "effort") return effortTriggerRef;
    return modelTriggerRef;
  }

  function closePicker({ restoreFocus = true } = {}) {
    const closingMenu = openMenu;
    setOpenMenu(null);
    if (restoreFocus && closingMenu) {
      window.requestAnimationFrame(() => triggerRefFor(closingMenu).current?.focus());
    }
  }

  function toggleMenu(menu) {
    setOpenMenu((current) => current === menu ? null : menu);
  }

  function handlePickerKeyDown(event) {
    if (event.key === "Escape") {
      if (!openMenu) return;
      event.preventDefault();
      closePicker();
      return;
    }
    const menu = event.target.closest?.("[data-picker-trigger]")?.dataset?.pickerTrigger;
    if (menu && ["ArrowDown", "ArrowUp"].includes(event.key)) {
      event.preventDefault();
      setOpenMenu(menu);
    }
  }

  function selectValue(callback, value) {
    callback(value);
    closePicker({ restoreFocus: true });
  }

  return (
    <div ref={pickerRef} className="relative w-full min-w-0" onKeyDown={handlePickerKeyDown}>
      <div
        className={`model-picker-trigger grid h-9 w-full min-w-0 items-stretch overflow-hidden rounded-full border border-line bg-slate-50 text-xs font-semibold text-ink ${
          showProvider
            ? "grid-cols-[minmax(0,1.34fr)_minmax(0,1.57fr)_minmax(0,0.89fr)]"
            : "grid-cols-[minmax(0,1.57fr)_minmax(0,0.89fr)]"
        }`}
      >
        {showProvider ? (
          <button
            ref={providerTriggerRef}
            aria-expanded={openMenu === "provider"}
            aria-haspopup="listbox"
            className={`grid min-w-0 grid-cols-[1rem_minmax(0,1fr)_1rem] items-center gap-0.5 px-1.5 text-center text-xs font-semibold text-ink transition hover:bg-slate-100 disabled:cursor-not-allowed disabled:opacity-60 ${openMenu === "provider" ? "model-picker-option--active" : ""}`}
            data-model-picker-part="provider"
            data-picker-trigger="provider"
            disabled={disabled}
            style={openMenu === "provider" ? activePickerStyle : undefined}
            type="button"
            onClick={() => toggleMenu("provider")}
          >
            <span>
              <ProviderMark providerId={selectedProvider?.id} />
            </span>
            <span className="min-w-0 truncate" data-picker-label>{providerName}</span>
            <ChevronDown aria-hidden="true" className="justify-self-center text-muted" size={12} />
          </button>
        ) : null}
        <button
          ref={modelTriggerRef}
          aria-expanded={openMenu === "model"}
          aria-haspopup="listbox"
          className={`grid min-w-0 grid-cols-[0.625rem_minmax(0,1fr)_0.625rem] items-center gap-0.5 border-l border-line px-1.5 text-center text-xs font-semibold text-ink transition hover:bg-slate-100 disabled:cursor-not-allowed disabled:opacity-60 ${openMenu === "model" ? "model-picker-option--active" : ""}`}
          data-model-picker-part="model"
          data-picker-trigger="model"
          disabled={disabled || !modelOptions.some(option => !option.disabled)}
          style={openMenu === "model" ? activePickerStyle : undefined}
          type="button"
          title={checking ? `Checking ${providerName} for models. You can still choose.` : modelName}
          onClick={() => toggleMenu("model")}
        >
          {checking ? <span aria-hidden="true" className="model-picker-checking" data-provider-checking /> : <span aria-hidden="true" />}
          <span className="flex min-w-0 items-center justify-center gap-1" data-picker-label>
            {selectedModel?.speed && selectedModel.id === selectedModelValue && selectedProvider?.id !== "cursor"
              ? <><span className="truncate">{selectedProvider.models.find(item => item.id === selectedModel.baseModel)?.displayName || selectedModel.baseModel}</span>
                <span className="shrink-0 text-brand"> · {selectedModel.speed === "fast" ? "Fast" : "Ultrafast"}</span></>
              : <span className="truncate">{modelName}</span>}
          </span>
          <ChevronDown aria-hidden="true" className="justify-self-center text-muted" size={12} />
        </button>
        <button
          ref={effortTriggerRef}
          aria-expanded={openMenu === "effort"}
          aria-haspopup="listbox"
          className={`grid min-w-0 grid-cols-[0.625rem_minmax(0,1fr)_0.625rem] items-center border-l border-line px-0.5 text-center text-xs font-semibold text-ink transition hover:bg-slate-100 disabled:cursor-not-allowed disabled:opacity-60 ${openMenu === "effort" ? "model-picker-option--active" : ""}`}
          data-model-picker-part="effort"
          data-picker-trigger="effort"
          disabled={disabled}
          style={openMenu === "effort" ? activePickerStyle : undefined}
          type="button"
          onClick={() => toggleMenu("effort")}
        >
          <span aria-hidden="true" />
          <span className="min-w-0 truncate" data-picker-label>{(selectedEffort?.label ?? displayedEffortValue) || "Default"}</span>
          <ChevronDown aria-hidden="true" className="justify-self-center text-muted" size={12} />
        </button>
      </div>
      {checking ? <span role="status" className="sr-only">Checking {providerName} for models</span> : null}

      {openMenu === "provider" ? (
        <PickerMenu label="Provider" menu="provider" placement={menuPlacement}>
          {capabilities.filter((item) => item.enabled !== false).map((providerOption) => (
            <PickerOption
              key={providerOption.id}
              active={providerOption.id === selectedProvider?.id}
              disabled={!providerOption.available}
              label={providerOption.displayName ?? providerOption.id}
              meta={providerOption.refreshing ? "Checking…" : providerOption.available ? "Ready" : "Unavailable"}
              onSelect={() => selectValue(onProviderChange, providerOption.id)}
            />
          ))}
          <button type="button" role="option" aria-selected={false} className="w-full border-t border-line px-3 py-2 text-left text-xs font-semibold text-brand" onClick={() => {
            closePicker({ restoreFocus: false });
            window.dispatchEvent(new CustomEvent("raticode:open-provider-settings"));
          }}>Add a provider</button>
        </PickerMenu>
      ) : null}

      {openMenu === "model" ? (
        <PickerMenu label="Model" menu="model" placement={menuPlacement}>
          <div className="workflow-scrollbar max-h-64 overflow-y-auto p-1.5">
            {modelOptions.map((option) => (
              <PickerOption
                key={option.id || "inherit"}
              active={option.id === selectedModelValue}
              disabled={option.disabled}
              label={option.menuLabel ?? option.label}
              meta={option.speed ? (selectedProvider?.id === "claude_code" ? "Paid credits" : "More usage") : undefined}
              onSelect={() => selectValue(onModelChange, option.id)}
              />
            ))}
          </div>
        </PickerMenu>
      ) : null}

      {openMenu === "effort" ? (
        <PickerMenu label="Effort" menu="effort" placement={menuPlacement}>
          {effortOptions.map((option) => (
            <PickerOption
              key={option.id || "default"}
              active={option.id === displayedEffortValue}
              disabled={option.disabled}
              label={option.menuLabel ?? option.label}
              onSelect={() => selectValue(onEffortChange, option.id)}
            />
          ))}
        </PickerMenu>
      ) : null}
    </div>
  );
}

/**
 * The thread's account of the selected provider: Rem's setting, the default sign-in or
 * one account. Accounts that need sign-in are listed but can't be picked; each has a
 * Sign in link instead.
 */
function AccountPicker({ account, disabled, providerName }) {
  const { menu, onChange, onSignIn, warning } = account;
  const pickerRef = useRef(null);
  const triggerRef = useRef(null);
  const [open, setOpen] = useState(false);
  useEffect(() => {
    if (!open) return undefined;
    window.requestAnimationFrame(() => {
      pickerRef.current?.querySelector('[data-picker-menu="account"] [role="option"]:not(:disabled)')?.focus();
    });
    function handlePointerDown(event) {
      if (!pickerRef.current?.contains(event.target)) setOpen(false);
    }
    window.addEventListener("pointerdown", handlePointerDown);
    return () => window.removeEventListener("pointerdown", handlePointerDown);
  }, [open]);
  function close() {
    setOpen(false);
    window.requestAnimationFrame(() => triggerRef.current?.focus());
  }
  return (
    <div ref={pickerRef} className="relative w-full min-w-0" data-account-picker
      onKeyDown={(event) => { if (event.key === "Escape" && open) { event.preventDefault(); close(); } }}>
      <button
        ref={triggerRef}
        aria-expanded={open}
        aria-haspopup="listbox"
        aria-label={`${providerName} account: ${menu.label}`}
        className="model-picker-account flex h-7 w-full min-w-0 items-center gap-1.5 rounded-full border border-line bg-slate-50 px-3 text-left text-[11px] text-ink transition hover:bg-slate-100 disabled:cursor-not-allowed disabled:opacity-60"
        data-model-picker-part="account"
        disabled={disabled}
        style={open ? activePickerStyle : undefined}
        type="button"
        onClick={() => setOpen((current) => !current)}
      >
        <span className="shrink-0 text-muted">Account</span>
        <span className="min-w-0 flex-1 truncate font-semibold" data-picker-label>{menu.label}</span>
        <ChevronDown aria-hidden="true" className="shrink-0 text-muted" size={12} />
      </button>
      {open ? (
        <PickerMenu label={`${providerName} account`} menu="account">
          {menu.options.map((option) => (
            <div key={option.id || "rem-setting"} className="flex items-center gap-1">
              <div className="min-w-0 flex-1">
                <PickerOption
                  active={option.id === menu.choice}
                  disabled={option.disabled}
                  label={option.label}
                  meta={option.meta}
                  onSelect={() => { onChange(option.id); close(); }}
                />
              </div>
              {option.needsSignIn && onSignIn ? (
                <button type="button" className="shrink-0 rounded px-2 py-1 text-[11px] font-semibold text-brand hover:underline"
                  aria-label={`Sign in to ${option.label}`}
                  onClick={() => { setOpen(false); onSignIn(option.id); }}>Sign in</button>
              ) : null}
            </div>
          ))}
        </PickerMenu>
      ) : null}
      {warning ? <p role="status" className="mt-1 text-[11px] leading-4 text-amber-800 dark:text-amber-200" data-account-warning>{warning}</p> : null}
    </div>
  );
}

// Menus open above the picker, as in a thread's message box; "below" suits a picker
// near the top of a scrolling panel such as Settings.
function PickerMenu({ children, label, menu, placement = "above" }) {
  return (
    <div
      aria-label={`${label} options`}
      className={`model-picker-popover absolute ${placement === "below" ? "top-[calc(100%+8px)]" : "bottom-[calc(100%+8px)]"} left-0 right-0 z-50 w-full min-w-0 overflow-hidden rounded-[14px] border border-line bg-white p-1.5 shadow-panel`}
      data-picker-menu={menu}
      role="listbox"
    >
      {children}
    </div>
  );
}

function PickerOption({ active, disabled = false, label, meta, onSelect }) {
  return (
    <button
      aria-selected={active}
      className={`model-picker-option flex w-full items-center gap-3 rounded-lg px-2.5 py-2 text-left text-xs transition ${
        active
          ? "model-picker-option--active font-semibold"
          : "text-ink hover:bg-slate-50"
      } disabled:cursor-not-allowed disabled:opacity-40`}
      disabled={disabled}
      role="option"
      style={active ? activePickerStyle : undefined}
      type="button"
      onClick={onSelect}
    >
      <span className="min-w-0 flex-1 truncate">{label}</span>
      {meta ? <span className="shrink-0 text-[10px] text-muted">{meta}</span> : null}
      {active ? <Check aria-hidden="true" className="shrink-0" size={14} /> : null}
    </button>
  );
}

function ProviderMark({ providerId }) {
  const color = providerId === "claude_code" ? "bg-[#d97757]" : providerId === "codex" ? "bg-[#10a37f]" : "bg-indigo-500";
  return (
    <span className={`grid h-4 w-4 shrink-0 place-items-center rounded-[5px] text-white ${color}`}>
      <Sparkles aria-hidden="true" size={9} />
    </span>
  );
}

function selectableModels(provider, configuredModel, allowInheritedModel, checking = false) {
  const options = allowInheritedModel ? [{ id: "", label: "Inherit agent" }] : [];
  const providerModels = menuModels(provider, configuredModel);
  const concreteDefaultModel = providerModels.find(
    (model) => model.id === provider?.defaultModel && model.id.toLowerCase() !== "default",
  );
  const models = providerModels.filter(
    (model) => model.id.toLowerCase() !== "default" || !concreteDefaultModel,
  );
  for (const model of models) {
    const label = model.displayName ?? model.id;
    options.push({
      id: model.id,
      speed: model.speed,
      label,
      menuLabel: model.id === concreteDefaultModel?.id ? `${label} (default)` : label,
    });
  }
  if (configuredModel && !provider?.deniedModels?.includes(configuredModel) && !models.some((item) => item.id === configuredModel)) {
    // While the provider is checked the configured model stays as chosen: the catalog may not have it yet.
    if (checking) options.push({ id: configuredModel, label: configuredModel });
    else options.push({
      id: configuredModel,
      label: `${configuredModel} — configured, not reported by this host`,
      disabled: true,
    });
  }
  return options;
}

function selectableEfforts(model, configuredEffort) {
  const efforts = model?.efforts ?? [];
  const defaultEffort = model?.defaultEffort ?? "";
  const hasReportedDefault = Boolean(
    defaultEffort && efforts.some((effort) => effort.id === defaultEffort),
  );
  const options = hasReportedDefault ? [] : [{ id: "", label: "Default" }];
  for (const effort of efforts) {
    const label = effort.displayName ?? effort.id;
    options.push({
      id: effort.id,
      label,
      menuLabel: effort.id === defaultEffort ? `${label} (default)` : label,
    });
  }
  if (configuredEffort && !efforts.some((item) => item.id === configuredEffort)) {
    options.push({
      id: configuredEffort,
      label: `${configuredEffort} — configured, not reported by this host`,
      disabled: true,
    });
  }
  return options;
}

/** Runs a provider's own browser sign-in and announces completion to every provider view. */
export function useProviderSignIn(providerId) {
  const [pending, setPending] = useState(false);
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState("");
  const generation = useRef(0);
  useEffect(() => () => { generation.current += 1; }, []);
  useEffect(() => {
    if (!pending) return undefined;
    let active = true;
    let timer;
    async function poll() {
      try {
        const response = await fetch(apiUrl(`/provider/auth?provider=${encodeURIComponent(providerId)}`));
        const result = await response.json();
        if (!response.ok) throw new Error(result.error || "Could not check sign-in status.");
        if (!active) return;
        if (result.status === "complete") {
          setPending(false);
          // Every picker shares this event, including settings, Rem, agent editors and usage.
          window.dispatchEvent(new CustomEvent("raticode:providers-changed", { detail: { refresh: true } }));
          return;
        }
        if (result.status === "error" || result.status === "idle") {
          setPending(false);
          setError(result.error || "Sign-in was cancelled.");
          return;
        }
        timer = window.setTimeout(poll, 1000);
      } catch (failure) {
        if (active) { setPending(false); setError(failure.message || "Could not check sign-in status."); }
      }
    }
    void poll();
    return () => { active = false; window.clearTimeout(timer); };
  }, [pending, providerId]);
  async function authenticate(action = "start") {
    const current = ++generation.current;
    setError("");
    setStarting(true);

    try {
      const response = await fetch(apiUrl("/provider/auth"), {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ provider: providerId, action }),
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.error || "Could not start sign-in.");
      if (generation.current === current) setPending(action === "start");
    } catch (failure) {
      if (generation.current === current) { setPending(false); setError(failure.message || "Could not start sign-in."); }
    } finally { if (generation.current === current) setStarting(false); }
  }
  return { pending, starting, error, authenticate };
}

export function ProviderAuthentication({ provider, disabled = false }) {
  const { pending, starting, error, authenticate } = useProviderSignIn(provider?.id);
  if (provider?.discoveryStatus === "access_denied") return <div className="space-y-2 rounded-xl border border-line bg-white px-3 py-2 text-xs">
    <p className="text-muted">{provider.error || "This account does not have access to the provider's model catalog."}</p>
    <div className="flex flex-wrap items-center gap-3">
      {provider.id === "copilot" ? <a className="font-semibold text-brand" href="https://github.com/settings/copilot" target="_blank" rel="noopener noreferrer">Open Copilot settings</a> : null}
      <button type="button" disabled={disabled} className="font-semibold text-brand disabled:opacity-60" onClick={() => window.dispatchEvent(new CustomEvent("raticode:providers-changed", { detail: { refresh: true } }))}>Refresh providers</button>
    </div>
  </div>;
  if (!provider || provider.discoveryStatus !== "unauthenticated") return null;
  if (!provider.supportsBrowserLogin) return provider.discoveryStatus === "unauthenticated"
    ? <div className="space-y-2 text-xs text-muted"><p>{provider.id === "antigravity" ? "Run agy in a terminal to sign in to Antigravity, then refresh providers." : <>Sign in through {provider.displayName || provider.id}&apos;s CLI setup, then refresh providers.</>}</p>
      <button type="button" disabled={disabled} className="font-semibold text-brand" onClick={() => window.dispatchEvent(new CustomEvent("raticode:providers-changed", { detail: { refresh: true } }))}>Refresh providers</button></div> : null;
  return <div className="space-y-2 rounded-xl border border-line bg-white px-3 py-2 text-xs">
    {!pending && !starting && provider.discoveryStatus === "unauthenticated" && provider.error ? <p className="text-muted">{provider.error}</p> : null}
    {pending || starting ? <div role="status" className="flex items-center gap-2"><LoaderCircle aria-hidden="true" className="h-4 w-4 motion-safe:animate-spin" />{starting ? "Opening sign-in…" : "Complete sign-in in your browser."}</div> : null}
    <button type="button" disabled={disabled || starting} className="font-semibold text-brand disabled:opacity-60"
      onClick={() => authenticate(pending ? "cancel" : "start")}>
      {pending ? "Cancel sign-in" : `Sign in to ${provider.displayName || provider.id}`}
    </button>
    {error ? <p role="alert" className="text-red-600 dark:text-red-300">{error}</p> : null}
  </div>;
}
