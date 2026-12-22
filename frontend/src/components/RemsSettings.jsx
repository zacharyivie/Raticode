import { useCallback, useEffect, useRef, useState } from "react";
import { Check, ChevronRight, Pencil, Plus, Trash2 } from "lucide-react";
import { readLastKnown, fetchLastKnown, writeLastKnown } from "../lib/lastKnown.js";
import { request as remRequest } from "../lib/remHomeStore.js";
import { SETTINGS_LOADERS, settingsReadKey } from "../lib/settingsReads.js";
import { openSelfWorkSettings, saveQueue } from "../lib/remKanban.js";
import { newRemName, pendingRems, remListLine, remNamesLine, removeQuestion, suggestPicture, ticketsGoToLine } from "../lib/rems.js";
import { NumberControl } from "./SettingControls.jsx";
import RemPicture from "./RemPicture.jsx";
import RemPictureEditor from "./RemPictureEditor.jsx";
import { SettingsGroup } from "./SettingsGroup.jsx";
import SettingsSkeleton from "./SettingsSkeleton.jsx";
import { ProviderModelEffortFields } from "./ProviderModelEffortFields.jsx";
import { providerPickerState } from "../lib/useProviderSettingsCapabilities.js";
import { useRovingChoice } from "../lib/useRovingChoice.js";

// The backend's Settings › Rems listing with safe defaults; one without a list of Rems is
// an older backend that has none to show.
function listing(raw) {
  if (!Array.isArray(raw?.rems)) return { unavailable: true };
  const list = field => (Array.isArray(raw[field]) ? raw[field] : []);
  return { ...raw, revision: raw.revision ?? 0, defaults: raw.defaults || {}, projects: list("projects"), pictures: list("pictures"), accounts: list("accounts"), providers: list("providers"),
    rems: raw.rems.map(rem => ({ ...rem, projects: Array.isArray(rem.projects) ? rem.projects : [], self_work: rem.self_work || {}, config: rem.config || {}, max_threads: rem.max_threads ?? 2 })) };
}

const NO_PROVIDERS = { capabilities: [] };
const WORK = ["provider", "model", "effort"];
const CHAT = ["chat_provider", "chat_model", "chat_effort"];

const FIELD = "h-8 rounded-md border border-line bg-white px-2 text-xs text-ink outline-none transition focus:border-brand";

// The Rems listing refreshes every 10 seconds. Saves go one at a time and
// supersede any read in progress. Drafts stay local to their editors while
// other pending changes show over the listing.
const REMS_KEY = settingsReadKey("rems");

export function useRemsListing() {
  // The last listing shows at once (memory only) while the first read refreshes it.
  const [view, setView] = useState(() => { const cached = readLastKnown(REMS_KEY); return cached === undefined ? null : listing(cached); });
  const [error, setError] = useState("");
  const [pending, setPending] = useState([]);
  const latest = useRef(null);
  const writes = useRef(0);
  const queue = useRef(null);
  queue.current ??= saveQueue();
  latest.current ??= view;
  const show = useCallback(next => { latest.current = next; setView(next); writeLastKnown(REMS_KEY, next); }, []);
  const load = useCallback(async (fresh = false, failedRevision) => {
    const before = writes.current;
    try {
      // The first read shares one Settings started when it opened.
      const next = listing(await fetchLastKnown(REMS_KEY, SETTINGS_LOADERS.rems, { fresh }));
      if (writes.current === before) {
        show(next);
        // A newer listing explains a conflict. Keep a validation error on the same revision.
        if (failedRevision === undefined || next.revision !== failedRevision) setError("");
      }
      // A save's answer is newer than this read, so it stays the copy.
      else if (latest.current) writeLastKnown(REMS_KEY, latest.current);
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
    // Drafts stay in their editors until the server confirms them. An ordinary
    // blur can follow a queued change only if the original field still matches.
    // Explicit replacements and picture saves pin the revision the user saw.
    const textField = "name" in change ? "name" : "instructions" in change ? "instructions" : null;
    if (change.picture_parts || change.colour_only_picture || textField) {
      const { base, ...body } = change;
      return run(revision => {
        if (base !== undefined && revision !== body.revision) {
          const current = latest.current?.rems?.find(item => item.id === id);
          if (!current || (current[textField] ?? "") !== base) return;
          body.revision = revision;
        }
        return remRequest(`/rems/${encodeURIComponent(id)}`, { method: "PATCH", body });
      }).then(async result => {
        if (result === null) await load(true, textField ? body.revision : undefined);
        return result;
      });
    }
    const entry = { rem: id, change };
    setPending(list => [...list, entry]);
    return run(revision => remRequest(`/rems/${encodeURIComponent(id)}`, { method: "PATCH", body: { ...change, revision } }))
      .finally(() => setPending(list => list.filter(item => item !== entry)));
  }, [run, load]);
  const remove = useCallback(id => run(revision => remRequest(`/rems/${encodeURIComponent(id)}`, { method: "DELETE", body: { revision } })), [run]);
  return { view: view && !view.unavailable ? pendingRems(view, pending) : view, raw: view, error, setError, run, save, remove };
}

// The name of a provider, from this computer's apps or the listing's own names.
const providerLabelOf = (providerState, view) => id => providerState.capabilities?.find(item => item.id === id)?.displayName
  || view?.providers?.find(item => item.id === id)?.label || id;

export const REMS_TEXT = {
  title: "Rems",
  description: "Each Rem is one more coordinator in Rem’s chat, working in its own projects. Projects no added Rem has go to Rem. A Rem’s own settings open beside its chat in the Rem plugin.",
  add: "Add a Rem",
};

// Settings › Rem › Rems: the default Rem and the Rems you add, one compact row each, and Add a
// Rem. A Rem's own settings (its name, picture, projects, self-work, limits, models and
// accounts) are in the Rem plugin's settings pane; a row opens it there.
export default function RemsSettings({ providerState = NO_PROVIDERS }) {
  const { view, raw, error, run } = useRemsListing();
  const [adding, setAdding] = useState(false);
  const group = (summary, children, ready = false) => (
    <SettingsGroup id="rems" title={REMS_TEXT.title} summary={summary} defaultOpen sectionId="settings-rems" testId={ready ? "rems-settings" : undefined}>{children}</SettingsGroup>
  );
  if (view?.unavailable) {
    return group(null, <p className="text-[11px] text-muted">This computer&rsquo;s Raticode is too old to add Rems. Update it to add more.</p>);
  }
  if (!view) {
    return group(null, error ? <p role="alert" className="text-xs text-red-600">{error}</p> : <SettingsSkeleton label="Loading…" rows={2} rowHeight={40} />);
  }
  const providerLabel = providerLabelOf(providerState, view);
  return group(remNamesLine(view.rems), (
    <div className="space-y-3">
      <p className="text-[11px] text-muted">{REMS_TEXT.description}</p>
      {error ? <p role="alert" className="text-xs text-red-600">{error}</p> : null}
      <ul className="rems-list" aria-label={REMS_TEXT.title}>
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
        : <button type="button" id="settings-rems-add" className="rems-add" onClick={() => setAdding(true)}><Plus size={13} aria-hidden="true" />{REMS_TEXT.add}</button>}
    </div>
  ), true);
}

function PictureChoice({ rem, view, onChange, onSave, revision }) {
  const { name, picture: value, picture_parts: parts } = rem;
  const { pictures, rems } = view;
  const [editing, setEditing] = useState(false);
  const choice = useRovingChoice({ keys: pictures, selected: value, onSelect: onChange });
  return (
    <fieldset className="space-y-1">
      <legend className="text-xs font-medium text-ink">
        Picture {value && <span className="ml-1 text-muted">{value[0].toUpperCase() + value.slice(1)}</span>}
      </legend>
      <div className="flex flex-wrap gap-1.5" role="radiogroup" aria-label={`${name}'s picture`}>
        {pictures.map(picture => (
          <button key={picture} type="button" role="radio" aria-checked={value === picture} aria-label={picture}
            className="rems-picture-choice relative" onClick={() => onChange(picture)} {...choice(picture)}>
            <RemPicture rem={{ picture, picture_parts: parts && { ...parts, fur: picture } }} size={26} />
            {value === picture && <Check aria-hidden="true" size={15} strokeWidth={3}
              className="absolute -bottom-1 -right-1 rounded-full bg-brand-solid p-0.5 text-on-brand" />}
          </button>
        ))}
      </div>
      <div className="pt-1">
        <button type="button" aria-haspopup="dialog" className="inline-flex items-center gap-1.5 rounded-md border border-line px-2.5 py-1.5 text-xs text-ink hover:bg-canvas focus-visible:outline-brand"
          onClick={() => setEditing(true)}><Pencil size={12} aria-hidden="true" />Edit picture</button>
      </div>
      {editing && <RemPictureEditor rem={rem} rems={rems} revision={revision}
        onDismiss={() => setEditing(false)} onSave={onSave} />}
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
  const { capabilities, loading, refresh } = providerPickerState(providerState);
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

function RemTextField({ rem, field, revision, save }) {
  const name = field === "name";
  const id = `rem-${name ? "name" : "for"}-${rem.id}`;
  const saved = rem[field] ?? "";
  const [draft, setDraft] = useState(null);
  const [saving, setSaving] = useState(false);
  const value = draft?.text ?? saved;
  const conflict = draft && draft.saved !== saved && value !== saved;
  const failed = draft?.failed && !conflict;
  const canSave = !saving && (!name || value.trim()) && value.trim() !== saved;

  async function commit() {
    if (!draft || !canSave) return;
    setSaving(true);
    try {
      // A poll can match an unfinished draft. Only this PATCH can acknowledge it.
      const result = await save({ [field]: value.trim(), ...(conflict ? { revision } : { revision: draft.revision, base: draft.saved }) });
      const confirmed = result?.rems?.find(item => item.id === rem.id);
      // The backend strips leading @ characters from names only.
      const expected = name ? value.trim().replace(/^@+/, "") : value.trim();
      const acknowledged = confirmed && (confirmed[field] ?? "") === expected;
      setDraft(current => current !== draft ? current : acknowledged ? null : { ...draft, failed: true });
    } finally { setSaving(false); }
  }

  const input = {
    id, value, readOnly: saving,
    "aria-describedby": conflict ? `${id}-conflict` : failed ? `${id}-failed` : undefined,
    onChange: event => {
      const text = event.target.value;
      setDraft(text === saved ? null : { ...(draft ?? { saved, revision }), text, failed: false });
    },
    onBlur: () => { if (!conflict && !failed) void commit(); },
  };
  return (
    <div className="space-y-1">
      <label className="block text-xs font-medium text-ink" htmlFor={id}>
        {name ? "Name" : `What ${rem.name} is for`}{conflict ? " (your draft)" : ""}
      </label>
      {name
        ? <input {...input} className={`${FIELD} w-full`} maxLength={24}
            onKeyDown={event => { if (event.key === "Enter") event.currentTarget.blur(); }} />
        : <textarea {...input} rows={3} className="w-full rounded-md border border-line bg-white p-2 text-xs text-ink outline-none focus:border-brand"
            placeholder={conflict ? "" : "Security reviews with Codex: find problems and file tickets for Pax."} />}
      {failed && <div id={`${id}-failed`} role="alert" className="flex flex-wrap items-center gap-2 rounded-md bg-canvas p-2 text-xs text-ink">
        <span className="font-medium">{name ? "Name not saved" : "Instructions not saved"}</span>
        <button type="button" className="rounded-md bg-brand-solid px-2 py-1.5 text-on-brand disabled:opacity-50"
          disabled={!canSave} onClick={commit}>{saving ? "Saving…" : "Try again"}</button>
        <button type="button" className="rounded-md border border-line px-2 py-1.5" disabled={saving} onClick={() => setDraft(null)}>Discard draft</button>
      </div>}
      {conflict && <div id={`${id}-conflict`} role="status" className="space-y-1.5 rounded-md bg-canvas p-2 text-xs text-ink">
        <p className="font-medium">{name ? "Name changed elsewhere" : "Instructions changed elsewhere"}</p>
        <p className="max-h-36 overflow-auto whitespace-pre-wrap [overflow-wrap:anywhere]">{saved || "No saved instructions"}</p>
        <div className="flex flex-wrap gap-2">
          <button type="button" className="rounded-md border border-line px-2 py-1.5" disabled={saving} onClick={() => setDraft(null)}>Keep saved</button>
          <button type="button" className="rounded-md bg-brand-solid px-2 py-1.5 text-on-brand disabled:opacity-50"
            disabled={!canSave} onClick={commit}>{saving ? "Saving…" : "Save draft"}</button>
        </div>
      </div>}
    </div>
  );
}

// An added Rem's own profile in its settings pane: its name, picture and what it's for, its
// models and accounts, and Remove. Its projects and self-work are the pane's other groups.
export function RemProfile({ rem, view, providerState = NO_PROVIDERS, save, onRemove }) {
  const [confirming, setConfirming] = useState(false);
  const config = rem.config || {};
  const providerLabel = providerLabelOf(providerState, view);
  const tickets = ticketsGoToLine(rem, view.rems);
  return (
    <div className="space-y-3" data-rem={rem.id} data-testid="rem-profile">
      <RemTextField rem={rem} field="name" revision={view.revision} save={save} />
      <PictureChoice rem={rem} view={view} onChange={picture => save({ picture })}
        revision={view.revision} onSave={save} />
      <div className="space-y-1">
        <RemTextField rem={rem} field="instructions" revision={view.revision} save={save} />
        <p className="text-[11px] text-muted">{rem.name} reads this on every reply, and Rem uses it to pick who gets a request.</p>
        {tickets ? <p className="text-[11px] text-ink" data-testid="rem-tickets-go-to">{tickets}</p> : null}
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
          ? <div className="flex flex-wrap items-center gap-2 text-xs" role="group" aria-label={`Remove ${rem.name}`} data-testid="rem-remove-confirm">
              <p className="w-full text-ink">{removeQuestion(rem)}</p>
              <button type="button" className="rounded-md bg-red-600 px-2 py-1 text-white" onClick={onRemove}>Remove {rem.name}</button>
              <button type="button" className="rounded-md border border-line px-2 py-1" onClick={() => setConfirming(false)}>Cancel</button>
            </div>
          : <button type="button" className="inline-flex items-center gap-1 text-xs text-red-700 hover:underline" onClick={() => setConfirming(true)}><Trash2 size={13} aria-hidden="true" />Remove {rem.name}…</button>}
      </div>
    </div>
  );
}

function AddRem({ view, providerState, onAdd, onCancel }) {
  const [name, setName] = useState("");
  // A random unused rat name from the backend, kept while the form is open.
  const [suggested] = useState(view.suggested_name || "");
  const shown = name.trim() || suggested;
  const [picture, setPicture] = useState(() => ({ picture: suggestPicture(view) }));
  const [instructions, setInstructions] = useState("");
  const [projects, setProjects] = useState([]);
  const [threads, setThreads] = useState(2);
  const [config, setConfig] = useState({});
  return (
    <form className="space-y-3" aria-label="Add a Rem" onSubmit={event => {
      event.preventDefault();
      if (shown) onAdd({ ...newRemName(name, suggested), ...picture, instructions, projects, max_threads: threads, config });
    }}>
      <PictureChoice rem={{ ...picture, name: shown || "The new Rem" }} view={view}
        onChange={fur => setPicture(picture.picture_parts ? { picture: fur, picture_parts: { ...picture.picture_parts, fur } } : { picture: fur })}
        onSave={setPicture} />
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
