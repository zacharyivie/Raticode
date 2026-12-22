import { useEffect, useId, useState } from "react";
import { apiUrl } from "../lib/api";

export const LANDING_TEXT = {
  title: "Landing",
  description: "In a project with a worktree skill, Raticode makes each develop or maintain task's worktree from the landing branch, and after the review accepts the work it rebases the work onto that branch and fast-forwards it. Nothing is pushed.",
  automatic: "Land finished work automatically",
  automaticHelp: "When off, finished work stays on its task's branch and worktree for you to land, with Accept on its ticket or by hand. A task you tell Rem to land somewhere else still lands there.",
  branch: "Default landing branch",
  branchHelp: "For a project with no landing branch decision, when its repository has this branch. Changes save when you leave the field.",
  projectBranch: "Landing branch",
  projectAutomatic: "Lands automatically",
};

// Settings > Rem > Landing: where Rem tasks' finished work lands and whether Raticode lands
// it by itself (src/gofer/ui/rem_landing.py). A project's branch is its landing branch
// decision, so changing it here records a decision as the user's.
const AUTOMATIC_CHOICES = [["default", "Use the default"], ["on", "On"], ["off", "Off"]];

// A branch name typed into a draft while the field has focus, saved on blur or Enter.
// suggestions are branch names offered as the user types; any name can still be typed.
function BranchField({ label, value, placeholder, disabled, suggestions = [], onCommit }) {
  const listId = useId();
  const [draft, setDraft] = useState(value);
  const [editing, setEditing] = useState(false);
  useEffect(() => { if (!editing) setDraft(value); }, [value, editing]);
  function commit() {
    setEditing(false);
    const next = draft.trim();
    if (next !== value) void onCommit(next);
  }
  return <>
    <input aria-label={label} value={editing ? draft : value} placeholder={placeholder} disabled={disabled}
      list={suggestions.length ? listId : undefined}
      spellCheck={false} className="mt-1 w-full rounded border border-line bg-white px-2 py-1.5 font-mono text-xs text-ink"
      onFocus={() => { setDraft(value); setEditing(true); }}
      onChange={event => setDraft(event.target.value)}
      onBlur={commit}
      onKeyDown={event => { if (event.key === "Enter") commit(); }} />
    {suggestions.length ? <datalist id={listId}>{suggestions.map(name => <option key={name} value={name} />)}</datalist> : null}
  </>;
}

// The branches every listed project's repository has, for the default branch field.
function sharedBranches(projects) {
  const lists = projects.map(project => project.branches || []);
  if (!lists.length) return [];
  return lists[0].filter(name => lists.every(list => list.includes(name)));
}

function automaticChoice(project) {
  if (project.automatic_from !== "project") return "default";
  return project.automatic ? "on" : "off";
}

export default function LandingSettings() {
  const [settings, setSettings] = useState(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [said, setSaid] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    async function load() {
      try {
        const response = await fetch(apiUrl("/rem/landing"), { signal: controller.signal });
        const payload = await response.json();
        if (!response.ok) throw new Error(payload.error || "Could not load the landing settings");
        if (!controller.signal.aborted) setSettings(payload);
      } catch (failure) { if (!controller.signal.aborted) setError(failure.message); }
    }
    void load();
    return () => controller.abort();
  }, []);
  async function save(change) {
    setSaving(true); setError(""); setSaid("");
    try {
      const response = await fetch(apiUrl("/rem/landing"), {
        method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(change),
      });
      const payload = await response.json();
      if (!response.ok) throw new Error(payload.error || "Could not save the landing settings");
      setSettings(payload);
      setSaid(payload.said || "");
    } catch (failure) { setError(failure.message); }
    finally { setSaving(false); }
  }
  const busy = !settings || saving;
  return <section className="space-y-2 py-3">
    <h3 className="text-xs font-semibold">{LANDING_TEXT.title}</h3>
    <p className="text-xs text-muted">{LANDING_TEXT.description}</p>
    <label className="flex items-center gap-2 text-xs text-ink">
      <input type="checkbox" checked={settings?.automatic !== false} disabled={busy} aria-label={LANDING_TEXT.automatic}
        onChange={event => void save({ automatic: event.target.checked })} />
      {LANDING_TEXT.automatic}
    </label>
    <p className="text-xs text-muted">{LANDING_TEXT.automaticHelp}</p>
    <label className="block text-xs text-muted">{LANDING_TEXT.branch}
      <BranchField label={LANDING_TEXT.branch} value={settings?.branch || ""} placeholder="None" disabled={busy}
        suggestions={sharedBranches(settings?.projects || [])} onCommit={branch => save({ branch })} />
    </label>
    <p className="text-xs text-muted">{LANDING_TEXT.branchHelp}</p>
    {(settings?.projects || []).map(project => <fieldset key={project.project} className="space-y-1 rounded border border-line px-2 py-1.5">
      <legend className="px-1 text-xs font-semibold text-ink" title={project.project}>{project.name}</legend>
      <label className="block text-xs text-muted">{LANDING_TEXT.projectBranch}
        <BranchField label={`${project.name} landing branch`} value={project.branch_from === "decision" ? project.branch : ""}
          placeholder={settings.branch ? `${settings.branch} (the default)` : "None"} disabled={busy}
          suggestions={project.branches || []}
          onCommit={branch => branch ? save({ project: project.project, branch }) : setError("To stop using a project's landing branch, use Forget on its decision in Rem's Decisions list.")} />
      </label>
      {project.branch_missing ? <p className="text-xs text-muted">{project.branch} isn't in this repository, so nothing lands here. Choose one of its branches.</p> : null}
      {project.default_missing ? <p className="text-xs text-muted">{project.default_missing} isn't in this repository, so nothing lands here.</p> : null}
      <label className="block text-xs text-muted">{LANDING_TEXT.projectAutomatic}
        <select aria-label={`${project.name} lands automatically`} value={automaticChoice(project)} disabled={busy}
          className="mt-1 w-full rounded border border-line bg-white px-2 py-1.5 text-xs text-ink"
          onChange={event => void save({ project: project.project, automatic: event.target.value === "default" ? null : event.target.value === "on" })}>
          {AUTOMATIC_CHOICES.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </select>
      </label>
    </fieldset>)}
    {said ? <p role="status" className="text-xs text-muted">{said}</p> : null}
    {error ? <p role="alert" className="text-xs text-red-600">{error}</p> : null}
  </section>;
}
