import { useEffect, useRef, useState } from "react";
import { AlertTriangle, ArrowDown, ArrowUp, Plus, X } from "lucide-react";
import { STOP_BUTTON, fallbackLine, moveEntry, onFallbacksRequest } from "../lib/providerFallbacks.js";
import { CLI_PROVIDER_IDS } from "../lib/providerNames.js";
import { menuModels } from "../lib/providerModels.js";
import { useProviderCapabilities } from "./ProviderModelEffortFields.jsx";
import { SettingsGroup } from "./SettingsGroup.jsx";
import { useMinuteClock } from "../lib/timeText.js";

// What an older backend without fallback_hours and fallback_max uses.
const DEFAULT_HOURS = 4;
const DEFAULT_MAX = 5;
const FIELD = "h-8 rounded-md border border-line bg-white px-2 text-xs text-ink outline-none transition focus:border-brand";
const ICON = "grid h-7 w-6 shrink-0 place-items-center rounded-md text-muted hover:bg-line/40 hover:text-ink disabled:opacity-30 disabled:hover:bg-transparent";
const MODEL = `${FIELD} ml-[22px] min-w-0 basis-[calc(100%-22px)]`;

// "ready", "unavailable", or "" while unknown: the catalog is still loading, the provider is
// being checked, or it isn't in the catalog. Only a provider found not ready is called so.
function providerReadiness(capability, checked) {
  // Rem can record a sign-in failure after the catalog was last checked.
  if (checked === false) return "unavailable";
  if (!capability || capability.refreshing || capability.discoveryStatus === "pending") return "";
  return capability.available && capability.enabled !== false && capability.discoveryStatus === "ready" && !capability.refreshError
    ? "ready" : "unavailable";
}

const READINESS_LABEL = { ready: "Ready", unavailable: "Unavailable" };
const READINESS_DOT = { ready: "bg-emerald-500", unavailable: "bg-amber-500", "": "border border-muted/70 bg-transparent" };

// The chosen provider's readiness as a dot at the start of its closed menu: green when it is
// ready here, amber when it isn't, an empty ring while it is checked or not yet known.
function ReadinessDot({ choice }) {
  const readiness = choice?.readiness || "";
  const label = READINESS_LABEL[readiness] || (choice?.capability?.refreshing ? "Checking…" : "Not checked yet");
  return <span role="img" aria-label={label} title={label} data-fallback-readiness={readiness || "unknown"}
    className={`pointer-events-none absolute left-2.5 top-1/2 h-2 w-2 -translate-y-1/2 rounded-full ${READINESS_DOT[readiness]}`} />;
}

function modelName(value) {
  const name = (value || "").trim();
  return name === "cli-default" ? "" : name;
}

function workSelection(rem, defaults, providers) {
  const own = rem.config || {};
  const provider = own.provider || defaults?.provider || "codex";
  // The listing resolves provider defaults and inheritance using the runner's rules.
  if (typeof rem.work_model === "string") return { provider, model: modelName(rem.work_model) };
  // Older listings only have raw overrides. A provider change resets the inherited model.
  const inherited = !own.provider || own.provider === defaults?.provider;
  const model = modelName(own.model || (inherited ? defaults?.model : ""));
  const capability = providers.find(item => item.id === provider)?.capability;
  return { provider, model: model || modelName(capability?.defaultModel ?? capability?.defaultModelOverride) };
}

// Leave the row being edited out of the used pairs. A provider without a model
// catalog still accepts typed names even when its default has been taken.
function fallbackChoices(providers, listed, work, editing) {
  const saved = listed[editing];
  return providers.map(provider => {
    const previous = saved?.provider === provider.id ? modelName(saved.model) : "";
    // The runner skips the work provider's default and the model that just failed.
    const reserved = new Set(provider.id === work.provider ? ["", work.model] : []);
    const used = new Set(listed.filter((item, index) => index !== editing && item.provider === provider.id)
      .map(item => modelName(item.model)));
    const names = new Map([["", "Default model"]]);
    for (const model of menuModels(provider.capability, previous)) {
      const id = modelName(model?.id);
      if (id && id.toLowerCase() !== "default") names.set(id, model.displayName || id);
    }
    const typed = names.size === 1;
    if (previous && !names.has(previous)) names.set(previous, `${previous} (not listed here)`);
    for (const name of used) names.delete(name);
    for (const name of reserved) names.delete(name);
    return { ...provider, typed, used, reserved, names };
  }).filter(item => item.typed || item.names.size || item.id === saved?.provider);
}

function firstChoice(item) {
  return { provider: item.id, model: item.names.keys().next().value || "" };
}

// A new row and a switch to a provider whose default is taken wait for Save.
// Other edits keep saving on selection or when leaving the model box.
function FallbackRow({ remId, remName, entry, index, count, choices, onChange, onMove, onRemove }) {
  const id = `rem-fallback-${remId}-${index}`;
  const adding = index === count;
  const [draft, setDraft] = useState(entry);
  const [confirm, setConfirm] = useState(adding);
  const choice = choices.find(item => item.id === draft.provider);
  const label = choice?.label || draft.provider;
  const model = modelName(draft.model);
  const valid = Boolean(choice && (choice.typed ? !choice.used.has(model) && !choice.reserved.has(model) : choice.names.has(model)));
  function changeProvider(provider) {
    const selected = choices.find(item => item.id === provider);
    if (!selected || provider === draft.provider) return;
    if (confirm || !selected.names.has("")) {
      setDraft(firstChoice(selected));
      setConfirm(true);
    } else onChange(firstChoice(selected));
  }
  function commit() {
    if (!valid) return;
    if (adding || draft.provider !== entry.provider || model !== entry.model) onChange({ provider: draft.provider, model });
    setConfirm(false);
  }
  return (
    // The model control has its own line under the provider, so a model name fits in a 300 px pane.
    <li className="flex flex-wrap items-center gap-1.5" data-fallback-row={index}>
      <span className="w-4 shrink-0 text-right text-[11px] tabular-nums text-muted" aria-hidden="true">{index + 1}.</span>
      <label className="sr-only" htmlFor={`${id}-provider`}>Fallback {index + 1} provider</label>
      {/* The closed menu shows only the name, so a long one fits at 300 px; the dot inside it
          says whether that provider is ready, and the other options say it in words. The
          padding is inline: Settings' select rule sets its own and outranks a utility class;
          the right side keeps just room for the arrow. */}
      <span className="relative min-w-0 flex-1">
        <select id={`${id}-provider`} className={`${FIELD} w-full`} value={draft.provider}
          style={{ paddingLeft: 24, paddingRight: 26 }}
          onChange={event => changeProvider(event.target.value)}>
          {choices.map(item => {
            const readiness = item.id === draft.provider ? "" : READINESS_LABEL[item.readiness];
            return <option key={item.id} value={item.id}>{readiness ? `${item.label} · ${readiness}` : item.label}</option>;
          })}
        </select>
        <ReadinessDot choice={choice} />
      </span>
      {!confirm && <>
        <button type="button" className={ICON} aria-label={`Move fallback ${index + 1} up`} title="Move up" disabled={index === 0} onClick={() => onMove(-1)}><ArrowUp size={13} aria-hidden="true" /></button>
        <button type="button" className={ICON} aria-label={`Move fallback ${index + 1} down`} title="Move down" disabled={index === count - 1} onClick={() => onMove(1)}><ArrowDown size={13} aria-hidden="true" /></button>
        <button type="button" className={ICON} aria-label={`Remove fallback ${index + 1}`} title="Remove" onClick={onRemove}><X size={13} aria-hidden="true" /></button>
      </>}
      <label className="sr-only" htmlFor={`${id}-model`}>Fallback {index + 1} model</label>
      {choice?.typed
        ? <input id={`${id}-model`} className={MODEL} value={draft.model || ""} maxLength={120}
            placeholder={choice.names.has("") ? "Default model" : "Enter a model name"}
            onChange={event => setDraft({ ...draft, model: event.target.value })}
            onBlur={() => { if (!confirm) commit(); }}
            onKeyDown={event => { if (event.key === "Enter") event.currentTarget.blur(); }} />
        : <select id={`${id}-model`} className={MODEL} value={draft.model || ""}
            onChange={event => {
              const next = { ...draft, model: event.target.value };
              if (confirm) setDraft(next);
              else if (choice?.names.has(next.model)) onChange(next);
            }}>
            {!valid && <option value={draft.model || ""} disabled>Choose a model</option>}
            {Array.from(choice?.names ?? [], ([value, text]) => <option key={value} value={value}>{text}</option>)}
          </select>}
      {!valid && <p role="status" className="ml-[22px] text-[11px] text-muted">
        {choice?.reserved.has(model) ? "Choose a named model different from the work model."
          : choice?.used.has(model) ? "Already listed. Choose another model or provider." : "Choose an available model or provider."}
      </p>}
      {choice?.readiness === "unavailable"
        ? <p className="ml-[22px] flex basis-[calc(100%-22px)] items-start gap-1 text-[11px] text-amber-800 dark:text-amber-200" data-fallback-unready>
            <AlertTriangle size={12} className="mt-px shrink-0" aria-hidden="true" />
            <span>{label} isn&rsquo;t ready on this computer, so {remName} will skip it.</span>
          </p>
        : null}
      {confirm && <div className="flex basis-full items-center justify-end gap-3 text-xs">
        <button type="button" className="text-muted hover:underline" onClick={() => {
          if (adding) onRemove();
          else { setDraft(entry); setConfirm(false); }
        }}>Cancel</button>
        <button type="button" className="rounded-md bg-brand-solid px-3 py-1.5 text-on-brand disabled:opacity-50" disabled={!valid} onClick={commit}>Save fallback</button>
      </div>}
    </li>
  );
}

// A Rem's ordered fallback providers, the fallback standing in now with its Stop button, and
// why its self-work stopped when none was left. `rem` is its row of the Rems listing.
export default function FallbackProviders({ rem, view, save }) {
  const now = useMinuteClock(30000);
  // The thread picker's catalog: which providers are ready here and the models each lists.
  const { capabilities } = useProviderCapabilities();
  // The chat's Set fallback providers: open this group and bring it into view.
  const [openRequest, setOpenRequest] = useState(0);
  const body = useRef(null);
  useEffect(() => onFallbacksRequest(rem.id, () => setOpenRequest(count => count + 1)), [rem.id]);
  useEffect(() => {
    if (!openRequest) return undefined;
    const frame = window.requestAnimationFrame(() => body.current?.closest?.("[data-settings-group]")?.scrollIntoView?.({ block: "nearest" }));
    return () => window.cancelAnimationFrame(frame);
  }, [openRequest]);
  const listed = Array.isArray(rem.fallback_providers) ? rem.fallback_providers : [];
  const providers = (Array.isArray(view?.providers) ? view.providers : [])
    .filter(item => CLI_PROVIDER_IDS.includes(item.id))
    .map(item => {
      const capability = capabilities.find(provider => provider.id === item.id);
      return { ...item, capability, readiness: providerReadiness(capability, view.fallback_readiness?.[item.id]) };
    });
  const labelOf = id => providers.find(item => item.id === id)?.label || id;
  const write = next => save({ fallback_providers: next.map(item => ({ provider: item.provider, model: item.model || "" })) });
  const state = rem.fallback || null;
  // The backend's swap length and list size (rem_provider_fallbacks), sent with the listing.
  const hours = Number.isInteger(view?.fallback_hours) && view.fallback_hours > 0 ? view.fallback_hours : DEFAULT_HOURS;
  const max = Number.isInteger(view?.fallback_max) && view.fallback_max >= 0 ? view.fallback_max : DEFAULT_MAX;
  const summary = state?.kind === "fallback" ? `Using ${state.label}`
    : listed.length ? listed.map(item => (item.model ? `${labelOf(item.provider)} (${item.model})` : labelOf(item.provider))).join(" → ") : "None";
  const [adding, setAdding] = useState(false);
  const work = workSelection(rem, view?.defaults, providers);
  const choices = listed.length < max ? fallbackChoices(providers, listed, work) : [];
  const ready = choices.filter(item => item.id !== work.provider && item.readiness === "ready");
  function add() {
    const pick = ready.find(item => !listed.some(entry => entry.provider === item.id));
    if (pick) write([...listed, firstChoice(pick)]);
    else setAdding(true);
  }
  // Prefer a complete pair over a blank field that still needs a typed name.
  const start = adding && (ready.find(item => item.names.size)
    || choices.find(item => item.id !== work.provider && item.names.size)
    || ready[0] || choices.find(item => item.id !== work.provider) || choices[0]);
  return (
    <SettingsGroup nested id={`rem-${rem.id}-fallbacks`} title="Fallback providers" summary={summary} defaultOpen={Boolean(state)} openRequest={openRequest}>
      <div ref={body} className="space-y-2" data-testid="rem-fallbacks" data-rem={rem.id}>
        <p className="text-[11px] text-muted">If {rem.name}&rsquo;s provider stops working and retrying won&rsquo;t help (its sign-in ran out, it&rsquo;s down for maintenance, or it stays down after retries), {rem.name} moves its work to the first provider here that works, in this order, for {hours} hours, and tries the stopped task again there. With none set, its self-work stops until the provider works again.</p>
        {state?.kind === "fallback"
          ? <div role="status" className="rem-fallback-active" data-testid="rem-fallback-active">
              <span>{fallbackLine(state, now)}</span>
              <button type="button" className="rem-fallback-stop" onClick={() => save({ stop_fallback: true })}>{STOP_BUTTON}</button>
            </div>
          : null}
        {state?.kind === "stopped" ? <p role="status" className="rem-fallback-stopped" data-testid="rem-fallback-stopped">{state.text}</p> : null}
        {listed.length || start
          ? <ol className="space-y-1.5" aria-label={`${rem.name}'s fallback providers, in order`}>
              {listed.map((entry, index) => (
                <FallbackRow key={`${index}-${entry.provider}-${entry.model}`} remId={rem.id} remName={rem.name} entry={entry} index={index} count={listed.length}
                  choices={fallbackChoices(providers, listed, work, index)}
                  onChange={next => write(listed.map((item, at) => (at === index ? next : item)))}
                  onMove={step => write(moveEntry(listed, index, step))}
                  onRemove={() => write(listed.filter((_, at) => at !== index))} />
              ))}
              {start && <FallbackRow key="adding" remId={rem.id} remName={rem.name} entry={firstChoice(start)}
                index={listed.length} count={listed.length} choices={choices}
                onChange={next => { setAdding(false); write([...listed, next]); }} onRemove={() => setAdding(false)} />}
            </ol>
          : <p className="text-[11px] text-ink">No fallback providers.</p>}
        {choices.length && !adding
          ? <button type="button" className="inline-flex items-center gap-1 text-xs text-brand hover:underline" onClick={add}><Plus size={13} aria-hidden="true" />Add a fallback provider</button>
          : null}
      </div>
    </SettingsGroup>
  );
}
