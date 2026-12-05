import { useCallback, useEffect, useRef, useState } from "react";
import { ChevronRight, Plus, Trash2 } from "lucide-react";
import { request as remRequest } from "../lib/remHomeStore.js";
import { openSelfWorkSettings, saveQueue } from "../lib/remKanban.js";
import { newRemName, pendingRems, remListLine, remNamesLine } from "../lib/rems.js";
import { NumberControl } from "./SettingControls.jsx";
import RemPicture from "./RemPicture.jsx";
import { SettingsGroup } from "./SettingsGroup.jsx";
import { ProviderModelEffortFields } from "./ProviderModelEffortFields.jsx";
import { useRovingChoice } from "../lib/useRovingChoice.js";

// The backend's Settings › Rems listing with safe defaults; one without a list of Rems is
// an older backend that has none to show.
function listing(raw) {
  if (!Array.isArray(raw?.rems)) return { unavailable: true };
  const list = field => (Array.isArray(raw[field]) ? raw[field] : []);
  return { ...raw, revision: raw.revision ?? 0, defaults: raw.defaults || {}, projects: list("projects"), pictures: list("pictures"), accounts: list("accounts"), providers: list("providers"),
    rems: raw.rems.map(rem => ({ ...rem, projects: Array.isArray(rem.projects) ? rem.projects : [], self_work: rem.self_work || {}, config: rem.config || {}, max_threads: rem.max_threads ?? 2 })) };
}

const NO_PROVIDERS = { capabilities: [], loading: false };
const WORK = ["provider", "model", "effort"];
const CHAT = ["chat_provider", "chat_model", "chat_effort"];

const FIELD = "h-8 rounded-md border border-line bg-white px-2 text-xs text-ink outline-none transition focus:border-brand";

// The Rems listing, read every 10 seconds, and its changes. Changes still saving show over
// the listing; saves go one at a time, each with the newest revision, and a listing read
// while one was out is older than its answer. ``save(id, change)`` shows the change at once.
export function useRemsListing() {
  const [view, setView] = useState(null);
  const [error, setError] = useState("");
  const [pending, setPending] = useState([]);
  const latest = useRef(null);
  const writes = useRef(0);
  const queue = useRef(null);
  queue.current ??= saveQueue();
  const show = useCallback(next => { latest.current = next; setView(next); }, []);
  const load = useCallback(async () => {
    const before = writes.current;
    try {
      const next = listing(await remRequest("/rems"));
      if (writes.current === before) { show(next); setError(""); }
    } catch (failure) { if (writes.current === before) setError(failure.message); }
  }, [show]);
  useEffect(() => {
    void load();
    const timer = window.setInterval(load, 10000);
    return () => window.clearInterval(timer);
  }, [load]);
  const run = useCallback(operation => queue.current(async () => {
    writes.current += 1;
    try { const next = await operation(latest.current?.revision); if (Array.isArray(next?.rems)) show(listing(next)); setError(""); return next; }
    catch (failure) { setError(failure.message); return null; }
    finally { writes.current += 1; }
  }), [show]);
  const save = useCallback((id, change) => {
    const entry = { rem: id, change };
    setPending(list => [...list, entry]);
    return run(revision => remRequest(`/rems/${encodeURIComponent(id)}`, { method: "PATCH", body: { ...change, revision } }))
      .finally(() => setPending(list => list.filter(item => item !== entry)));
  }, [run]);
  const remove = useCallback(id => run(revision => remRequest(`/rems/${encodeURIComponent(id)}`, { method: "DELETE", body: { revision } })), [run]);
  return { view: view && !view.unavailable ? pendingRems(view, pending) : view, raw: view, error, setError, run, save, remove };
}

// The name of a provider, from this computer's apps or the listing's own names.
const providerLabelOf = (providerState, view) => id => providerState.capabilities?.find(item => item.id === id)?.displayName
  || view?.providers?.find(item => item.id === id)?.label || id;

// Settings › Rem › Rems: the default Rem and the Rems you add, one compact row each, and Add a
// Rem. A Rem's own settings (its name, picture, projects, self-work, limits, models and
// accounts) are in the Rem plugin's settings pane; a row opens it there.
export default function RemsSettings({ providerState = NO_PROVIDERS }) {
  const { view, raw, error, run } = useRemsListing();
  const [adding, setAdding] = useState(false);
  const group = (summary, children, ready = false) => (
    <SettingsGroup id="rems" title="Rems" summary={summary} defaultOpen sectionId="settings-rems" testId={ready ? "rems-settings" : undefined}>{children}</SettingsGroup>
  );
  if (view?.unavailable) {
    return group(null, <p className="text-[11px] text-muted">This computer&rsquo;s Raticode is too old to add Rems. Update it to add more.</p>);
  }
  if (!view) {
    return group(null, error ? <p role="alert" className="text-xs text-red-600">{error}</p> : <p role="status" className="text-xs text-muted">Loading…</p>);
  }
  const providerLabel = providerLabelOf(providerState, view);
  return group(remNamesLine(view.rems), (
    <div className="space-y-3">
      <p className="text-[11px] text-muted">Each Rem is one more coordinator in Rem&rsquo;s chat, working in its own projects. Projects no added Rem has go to Rem. A Rem&rsquo;s own settings open beside its chat in the Rem plugin.</p>
      {error ? <p role="alert" className="text-xs text-red-600">{error}</p> : null}
      <ul className="rems-list" aria-label="Rems">
        {view.rems.map(item => (
          <li key={item.id} className="rems-list-row" data-rem-row={item.id}>
            <div className="rems-list-head">
              <RemPicture rem={item} size={24} />
              <div className="min-w-0 flex-1">
                <button type="button" className="rems-list-name" aria-describedby={`rem-line-${item.id}`} title={`Open ${item.name}'s settings in the Rem plugin`}
                  onClick={() => openSelfWorkSettings(item.id)}>{item.name}</button>
                <p id={`rem-line-${item.id}`} className="rems-list-meta">{remListLine(item, providerLabel)}</p>
              </div>
              <ChevronRight aria-hidden="true" className="rems-list-chevron" size={14} />
            </div>
          </li>
        ))}
      </ul>
      {adding
        ? <div className="rounded-lg border border-line p-3">
            <AddRem view={raw} providerState={providerState} onCancel={() => setAdding(false)} onAdd={async body => {
              const next = await run(revision => remRequest("/rems", { method: "POST", body: { ...body, revision } }));
              if (next) { setAdding(false); if (next.added?.id) openSelfWorkSettings(next.added.id); }
            }} />
          </div>
        : <button type="button" id="settings-rems-add" className="rems-add" onClick={() => setAdding(true)}><Plus size={13} aria-hidden="true" />Add a Rem</button>}
    </div>
  ), true);
}

function PictureChoice({ value, pictures, onChange, name }) {
  const choice = useRovingChoice({ keys: pictures, selected: value, onSelect: onChange });
  return (
    <fieldset className="space-y-1">
      <legend className="text-xs font-medium text-ink">Picture</legend>
      <div className="flex flex-wrap gap-1.5" role="radiogroup" aria-label={`${name}'s picture`}>
        {pictures.map(picture => (
          <button key={picture} type="button" role="radio" aria-checked={value === picture} aria-label={picture}
            className="rems-picture-choice" onClick={() => onChange(picture)} {...choice(picture)}>
            <RemPicture rem={{ picture }} size={26} />
          </button>
        ))}
      </div>
    </fieldset>
  );
}

function ProjectChecklist({ projects, chosen, onChange, legend }) {
  const set = new Set(chosen);
  return (
    <fieldset className="space-y-1">
      <legend className="text-xs font-medium text-ink">{legend}</legend>
      {projects.length ? null : <p className="text-[11px] text-muted">Open a project in Raticode first.</p>}
      {projects.map(project => (
        <label key={project.root} className="flex items-center gap-2 text-xs text-ink" title={project.root}>
          <input type="checkbox" checked={set.has(project.root)} onChange={event => {
            const next = event.target.checked ? [...chosen, project.root] : chosen.filter(root => root !== project.root);
            onChange(next);
          }} />
          <span className="min-w-0 truncate">{project.name}</span>
          {project.rems?.length ? <span className="ml-auto shrink-0 text-[11px] text-muted">{project.rems.join(", ")}</span> : null}
        </label>
      ))}
    </fieldset>
  );
}

const selectionOf = (config, [provider, model, effort]) => ({
  provider: config[provider] || "", model: config[model] === "cli-default" ? "" : config[model] || "", effort: config[effort] || "",
});

// What a Rem's work and chat run with on "Same as Rem": the default Rem's, and for a chat
// without its own provider, the work selection (rems.config_for on the backend).
function inheritedSelections(defaults, config) {
  const work = config.provider ? selectionOf(config, WORK) : selectionOf(defaults, WORK);
  return { work, chat: defaults.chat_provider ? selectionOf(defaults, CHAT) : work };
}

// A Rem's work or chat provider, model and effort, in the picker threads use. "Same as
// Rem" follows the default Rem; off, the Rem keeps its own. A new provider starts on that
// provider's own default model, never the previous provider's.
function SelectionRow({ label, hint, keys, config, inherited, providerState, onCommit }) {
  const [providerKey, modelKey, effortKey] = keys;
  const own = Boolean(config[providerKey]);
  const shown = own ? selectionOf(config, keys) : inherited;
  const { capabilities = [], loading = false, refresh } = providerState;
  const write = next => onCommit({ [providerKey]: next.provider, [modelKey]: next.model, [effortKey]: next.effort });
  const startOwn = () => {
    const provider = shown.provider || capabilities.find(item => item.available && item.enabled !== false)?.id || "";
    write(provider === shown.provider ? shown : { provider, model: "", effort: "" });
  };
  return (
    <div className="space-y-1.5" data-rem-selection={providerKey}>
      <div className="flex items-center gap-2">
        <div className="min-w-0 flex-1">
          <span className="block text-xs font-medium text-ink">{label}</span>
          <span className="block text-[11px] text-muted">{hint}</span>
        </div>
        <label className="flex shrink-0 items-center gap-1.5 text-[11px] text-ink">
          <input type="checkbox" checked={!own} onChange={event => (event.target.checked ? write({ provider: "", model: "", effort: "" }) : startOwn())} />
          Same as Rem
        </label>
      </div>
      <ProviderModelEffortFields capabilities={capabilities} loading={loading} onRefresh={refresh} disabled={!own} menuPlacement="below"
        provider={shown.provider || undefined} model={shown.model} effort={shown.effort}
        onChange={patch => write({ ...shown, ...patch })} />
    </div>
  );
}

function SelectionRows({ config, defaults, providerState, onCommit }) {
  const inherited = inheritedSelections(defaults, config);
  return (
    <fieldset className="space-y-3">
      <legend className="sr-only">Providers and models</legend>
      <SelectionRow label="Work" hint="Tasks, self-work and threads it starts." keys={WORK} config={config} inherited={inherited.work}
        providerState={providerState} onCommit={onCommit} />
      <SelectionRow label="Chat" hint="Its replies in Rem's chat." keys={CHAT} config={config} inherited={inherited.chat}
        providerState={providerState} onCommit={onCommit} />
    </fieldset>
  );
}

// How many tasks a Rem runs at once; each computer's worker limit still caps all Rems.
function ThreadsRow({ value, onCommit }) {
  return (
    <div className="flex items-center gap-3">
      <div className="min-w-0 flex-1">
        <span className="block text-xs font-medium text-ink">Max threads</span>
        <span className="block text-[11px] text-muted">Tasks it runs at once. Each computer&rsquo;s worker limit still caps all Rems together.</span>
      </div>
      <div className="w-20 shrink-0"><NumberControl label="Max threads" min={1} max={16} value={value} onCommit={onCommit} /></div>
    </div>
  );
}

function AccountRows({ rows, chosen = {}, onChange, idPrefix }) {
  if (!rows?.length) return null;
  return (
    <fieldset className="space-y-1">
      <legend className="text-xs font-medium text-ink">Coding agent accounts</legend>
      {rows.map(row => (
        <div key={row.provider} className="flex items-center gap-2">
          <label htmlFor={`${idPrefix}-${row.provider}`} className="min-w-0 flex-1 text-xs text-ink">{row.label}</label>
          <select id={`${idPrefix}-${row.provider}`} className={`${FIELD} w-48`} value={chosen[row.provider] || ""}
            onChange={event => onChange({ ...chosen, [row.provider]: event.target.value })}>
            <option value="">Same as Rem</option>
            <option value="auto">Choose by usage</option>
            {row.accounts.map(name => <option key={name} value={name}>{name}</option>)}
          </select>
        </div>
      ))}
    </fieldset>
  );
}

// "Same as Rem", or the provider and model a Rem runs with, for its Models and accounts header.
function selectionLine(config, providerLabel) {
  if (!config.provider && !config.chat_provider) return "Same as Rem";
  const part = (provider, model) => [providerLabel(provider), model && model !== "cli-default" ? model : null].filter(Boolean).join(" · ");
  const work = config.provider ? part(config.provider, config.model) : "Same as Rem";
  return config.chat_provider ? `${work}; chat: ${part(config.chat_provider, config.chat_model)}` : work;
}

// An added Rem's own profile in its settings pane: its name, picture and what it's for, its
// models and accounts, and Remove. Its projects and self-work are the pane's other groups.
export function RemProfile({ rem, view, providerState = NO_PROVIDERS, save, onRemove }) {
  const [name, setName] = useState(rem.name);
  const [instructions, setInstructions] = useState(rem.instructions || "");
  const [confirming, setConfirming] = useState(false);
  useEffect(() => { setName(rem.name); }, [rem.name]);
  const config = rem.config || {};
  const providerLabel = providerLabelOf(providerState, view);
  return (
    <div className="space-y-3" data-rem={rem.id} data-testid="rem-profile">
      <div className="space-y-1">
        <label className="block text-xs font-medium text-ink" htmlFor={`rem-name-${rem.id}`}>Name</label>
        <input id={`rem-name-${rem.id}`} className={`${FIELD} w-full`} value={name} maxLength={24}
          onChange={event => setName(event.target.value)}
          onBlur={() => { if (name.trim() && name.trim() !== rem.name) save({ name: name.trim() }); }}
          onKeyDown={event => { if (event.key === "Enter") event.currentTarget.blur(); }} />
      </div>
      <PictureChoice value={rem.picture} pictures={view.pictures} name={rem.name} onChange={picture => save({ picture })} />
      <div className="space-y-1">
        <label className="block text-xs font-medium text-ink" htmlFor={`rem-for-${rem.id}`}>What {rem.name} is for</label>
        <textarea id={`rem-for-${rem.id}`} rows={3} className="w-full rounded-md border border-line bg-white p-2 text-xs text-ink outline-none focus:border-brand"
          placeholder="Security reviews with Codex: find problems and file tickets for Pax." value={instructions}
          onChange={event => setInstructions(event.target.value)}
          onBlur={() => { if (instructions !== (rem.instructions || "")) save({ instructions }); }} />
        <p className="text-[11px] text-muted">{rem.name} reads this on every reply, and Rem uses it to pick who gets a request.</p>
      </div>
      <SettingsGroup nested id={`rem-${rem.id}-models`} title="Models and accounts" summary={selectionLine(config, providerLabel)}>
        <div className="space-y-3">
          <SelectionRows config={config} defaults={view.defaults} providerState={providerState}
            onCommit={change => save({ config: { ...config, ...change } })} />
          <AccountRows idPrefix={`rem-account-${rem.id}`} rows={view.accounts} chosen={config.provider_accounts}
            onChange={accounts => save({ config: { ...config, provider_accounts: accounts } })} />
        </div>
      </SettingsGroup>
      <div className="border-t border-line pt-2">
        {confirming
          ? <div className="flex flex-wrap items-center gap-2 text-xs">
              <span className="text-ink">Remove {rem.name}? Its open tickets go back to Rem. Running work finishes, and old messages keep its name.</span>
              <button type="button" className="rounded-md bg-red-600 px-2 py-1 text-white" onClick={onRemove}>Remove</button>
              <button type="button" className="rounded-md border border-line px-2 py-1" onClick={() => setConfirming(false)}>Cancel</button>
            </div>
          : <button type="button" className="inline-flex items-center gap-1 text-xs text-red-700 hover:underline" onClick={() => setConfirming(true)}><Trash2 size={13} aria-hidden="true" />Remove {rem.name}…</button>}
      </div>
    </div>
  );
}

function AddRem({ view, providerState, onAdd, onCancel }) {
  const used = new Set(view.rems.map(rem => rem.picture));
  const [name, setName] = useState("");
  // A random unused rat name from the backend, kept while the form is open.
  const [suggested] = useState(view.suggested_name || "");
  const shown = name.trim() || suggested;
  const [picture, setPicture] = useState(view.pictures.find(item => !used.has(item)) || view.pictures[0]);
  const [instructions, setInstructions] = useState("");
  const [projects, setProjects] = useState([]);
  const [threads, setThreads] = useState(2);
  const [config, setConfig] = useState({});
  return (
    <form className="space-y-3" aria-label="Add a Rem" onSubmit={event => {
      event.preventDefault();
      if (shown) onAdd({ ...newRemName(name, suggested), picture, instructions, projects, max_threads: threads, config });
    }}>
      <PictureChoice value={picture} pictures={view.pictures} name={shown || "The new Rem"} onChange={setPicture} />
      <div className="space-y-1">
        <label className="block text-xs font-medium text-ink" htmlFor="rem-new-name">Name</label>
        <input id="rem-new-name" className={`${FIELD} w-full`} value={name} maxLength={24} placeholder={suggested} onChange={event => setName(event.target.value)} />
        <p className="text-[11px] text-muted">One word. {suggested ? "Leave it blank to use the name shown. " : ""}Type @{shown || "Name"} in the chat to talk to it.</p>
      </div>
      <div className="space-y-1">
        <label className="block text-xs font-medium text-ink" htmlFor="rem-new-for">What it&rsquo;s for</label>
        <textarea id="rem-new-for" rows={3} className="w-full rounded-md border border-line bg-white p-2 text-xs text-ink outline-none focus:border-brand" value={instructions} onChange={event => setInstructions(event.target.value)} />
      </div>
      <ProjectChecklist legend="Enabled projects" projects={view.projects} chosen={projects} onChange={setProjects} />
      <ThreadsRow value={threads} onCommit={value => setThreads(Math.round(value))} />
      <SelectionRows config={config} defaults={view.defaults} providerState={providerState} onCommit={change => setConfig(current => ({ ...current, ...change }))} />
      <p className="text-[11px] text-muted">A new Rem starts with self-work off and Rem&rsquo;s accounts. Change them after adding it.</p>
      <div className="flex gap-2">
        <button type="submit" className="rounded-md bg-brand-solid px-3 py-1.5 text-xs text-on-brand disabled:opacity-50" disabled={!shown}>Add {shown || "Rem"}</button>
        <button type="button" className="rounded-md border border-line px-3 py-1.5 text-xs" onClick={onCancel}>Cancel</button>
      </div>
    </form>
  );
}
