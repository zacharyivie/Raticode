import { useMemo, useState } from "react";
import { useCopied } from "../lib/useCopied.js";
import { Brain, Check, Copy, Undo2 } from "lucide-react";
import { relativeWhen } from "../lib/remHome.js";
import { SETTINGS_LOADERS, settingsReadKey, useSettingsRead } from "../lib/settingsReads.js";
import { shortDate } from "../lib/timeText.js";
import SettingsSkeleton from "./SettingsSkeleton.jsx";
import { useConfirm } from "./ConfirmDialog.jsx";
import { addRemMemory, forgetRemMemory, saveRemMemory, setRemMemoryMode, undoRemMemory } from "../lib/remMemory.js";

const MODES = [
  { value: "on", label: "On", hint: "Rem uses what it remembers and saves new facts and preferences you state." },
  { value: "paused", label: "Paused", hint: "Rem uses what it remembers but saves nothing new. Asking it to correct or forget something still works." },
  { value: "off", label: "Off", hint: "Rem neither uses nor saves memories. Nothing here is deleted." },
];

// YYYY-MM-DD for a date input, in local time.
const inputDay = value => {
  const day = new Date(value);
  return Number.isNaN(day.getTime()) ? "" : `${day.getFullYear()}-${String(day.getMonth() + 1).padStart(2, "0")}-${String(day.getDate()).padStart(2, "0")}`;
};

// What Forget asks: the memory, quoted up to 200 characters, and what forgetting it erases.
function forgetMemoryMessage(text) {
  const quote = text.length > 200 ? `${text.slice(0, 200)}…` : text;
  return `“${quote}”\n\nRem stops using this and it is erased, including from the notes under the replies that saved it. The conversations it came from stay. This can't be undone.`;
}

// When a move changes the filter, the affected row can be far down the list.
function showConflict(node) {
  node?.scrollIntoView?.({ block: "nearest" });
}

// The filter's choices besides a project root.
const ALL = "*";
const EVERY_PROJECT = "";

// Where a memory applies: every project, or one project picked from the open ones.
// A project that is no longer open stays listed while a memory still belongs to it.
export function ProjectPicker({ label, value, projects, disabled, onChange }) {
  return <label className="rem-memory-project">
    <span>{label}</span>
    <select aria-label={label} value={value} disabled={disabled} onChange={event => onChange(event.target.value)}>
      <option value={EVERY_PROJECT}>Every project</option>
      {projects.map(project => <option key={project.root} value={project.root} title={project.root}>{project.name}{project.open === false ? " (not open)" : ""}</option>)}
    </select>
  </label>;
}

// What Rem remembers between conversations. Each fact can be corrected,
// moved to a project or forgotten without clearing the rest of Rem's history.
export default function RemMemoryPanel({ onClose, now = new Date() }) {
  const [memories, setMemories] = useState(null);
  const [projects, setProjects] = useState([]);
  const [filter, setFilter] = useState(ALL);
  const [draftProject, setDraftProject] = useState(EVERY_PROJECT);
  const [mode, setMode] = useState("on");
  const [error, setError] = useState("");
  const [conflict, setConflict] = useState(null);
  // Keep the opening row with each draft. The panel can refresh while the user types.
  const [editing, setEditing] = useState(null);
  const [ending, setEnding] = useState(null);
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const { copied, copy: copyToClipboard } = useCopied({ resetMs: 2000 });
  const [confirm, confirmDialog] = useConfirm();
  const show = result => { setMemories(result.memories); setMode(result.mode); setProjects(result.projects || []); };
  // The panel shows what it listed last time at once and refreshes behind it.
  const copy = useMemo(() => (memories === null ? undefined : { memories, mode, projects }), [memories, mode, projects]);
  const read = useSettingsRead(settingsReadKey("memories"), SETTINGS_LOADERS.memories, show, { saving: busy, shown: copy });
  async function review(target) {
    const latest = await read.reload();
    if (!latest) return; // The read shows its error. Keep the original revision for the next attempt.
    show(latest);
    const saved = latest.memories.find(item => item.id === target.id);
    setConflict(target.id);
    if (!saved) return;
    if (filter !== ALL && filter !== (saved.project || EVERY_PROJECT)) setFilter(ALL);
    if (editing?.id === target.id) {
      // Carry over only fields the user changed, so a text retry doesn't undo a move.
      const changed = changes(editing.original, editing);
      setEditing({
        id: saved.id, original: saved, text: changed.text ?? saved.text,
        project: ("project" in changed ? changed.project : saved.project) || EVERY_PROJECT,
      });
    }
    if (ending?.id === target.id) setEnding({ ...ending, original: saved });
  }
  async function apply(action, { target, adding = false } = {}) {
    setBusy(true);
    setError("");
    try {
      show(await action());
      if (editing && target?.id === editing.id) setEditing(null);
      if (ending && target?.id === ending.id) setEnding(null);
      if (target?.id === conflict) setConflict(null);
      if (adding) {
        setDraft("");
        if (shownFilter !== ALL) setFilter(addingFor);
      }
    } catch (failure) {
      if (target && [409, 404].includes(failure.status)) await review(target);
      else {
        if (adding && failure.status === 409) {
          // The matching memory may have ended since the panel opened, or be filtered out.
          const latest = await read.reload();
          if (latest) show(latest);
          setFilter(addingFor);
        }
        setError(failure.message);
      }
    } finally {
      setBusy(false);
    }
  }
  async function forget(memory) {
    if (!(await confirm({ label: "Forget this memory", confirmLabel: "Forget", danger: true, message: forgetMemoryMessage(memory.text) }))) return;
    await apply(() => forgetRemMemory(memory), { target: memory });
  }
  function save(memory, changed) {
    return apply(() => saveRemMemory(memory, changed), { target: memory });
  }
  function cancel() {
    setConflict(null);
    setEditing(null);
    setEnding(null);
  }
  async function copyAll() {
    const text = (memories || []).map(memory => `- ${memory.text}`).join("\n");
    if (!(await copyToClipboard(text))) setError("Couldn't copy to the clipboard.");
  }
  const hint = MODES.find(item => item.value === mode)?.hint;
  const openProjects = projects.filter(project => project.open !== false);
  const addingFor = openProjects.some(project => project.root === draftProject) ? draftProject : EVERY_PROJECT;
  // A filter for a project that no memory or open project names any more shows everything.
  const shownFilter = filter === ALL || filter === EVERY_PROJECT || projects.some(project => project.root === filter) ? filter : ALL;
  const active = editing || ending;
  const missing = active && !memories?.some(memory => memory.id === active.id);
  const shown = memories?.filter(memory => shownFilter === ALL || (memory.project || EVERY_PROJECT) === shownFilter);
  const pickable = memory => memory.project && !openProjects.some(project => project.root === memory.project)
    ? [...openProjects, { root: memory.project, name: memory.project_name || memory.project, open: false }]
    : openProjects;
  const changes = (memory, edit) => ({
    ...(edit.text !== memory.text ? { text: edit.text } : {}),
    ...(edit.project !== (memory.project || EVERY_PROJECT) ? { project: edit.project || null } : {}),
  });
  // The confirm box sits outside the panel so the panel's own button and text styles don't reach it.
  return <><div className="rem-clear-confirm rem-memory-panel" role="dialog" aria-labelledby="rem-memory-title">
    <h3 id="rem-memory-title">What Rem remembers</h3>
    <p>Rem saves facts and preferences you state so it doesn’t have to ask again, and you can ask it in chat to change or forget one. A memory tagged with a project only goes to work in that project. A memory with an end date stops going to Rem after that day and stays here, dimmed, until you keep or forget it. Each message sends these to the chat model’s provider, so Rem never keeps passwords, keys or tokens.</p>
    <fieldset className="rem-memory-mode" disabled={busy || memories === null}>
      <legend>Memory</legend>
      <div role="radiogroup" aria-label="Memory">
        {MODES.map(item => <label key={item.value} data-checked={mode === item.value || undefined}>
          <input type="radio" name="rem-memory-mode" value={item.value} checked={mode === item.value} onChange={() => apply(() => setRemMemoryMode(item.value))} />
          {item.label}
        </label>)}
      </div>
      {hint ? <small>{hint}</small> : null}
    </fieldset>
    {error || read.error ? <p role="alert" className="rem-memory-error" ref={showConflict}>{error || read.error}</p> : null}
    {memories === null && !error && !read.error ? <SettingsSkeleton label="Loading…" rows={3} rowHeight={40} /> : null}
    {missing ? <section role="alert">
      <p>This memory is no longer saved.{editing ? " You can copy your draft." : ""}</p>
      {editing ? <textarea aria-label="Memory text" value={editing.text} readOnly /> : null}
      <button type="button" onClick={cancel}>Cancel</button>
    </section> : null}
    {memories?.length === 0 ? <p>Rem hasn’t saved anything yet.</p> : null}
    {memories?.length && projects.length ? <label className="rem-memory-project rem-memory-filter">
      <span>Show</span>
      <select aria-label="Show" value={shownFilter} onChange={event => setFilter(event.target.value)}>
        <option value={ALL}>All memories</option>
        <option value={EVERY_PROJECT}>For every project</option>
        {projects.map(project => <option key={project.root} value={project.root} title={project.root}>{project.name}</option>)}
      </select>
    </label> : null}
    {memories?.length && shown.length === 0 ? <p>No memories here yet.</p> : null}
    {shown?.length ? <ul className="rem-memory-list">
      {shown.map(memory => <li key={memory.id} data-ended={memory.ended ? true : undefined}>
        {conflict === memory.id ? <section className="rem-memory-conflict" role="alert" ref={showConflict}>
          <strong>This memory changed elsewhere.</strong>
          {active?.id === memory.id ? <>
            <b>Latest saved memory</b>
            <span>{memory.text}</span>
            <small>{memory.project_name || memory.project || "Every project"} · {memory.until ? `${memory.ended ? "Ended" : "Until"} ${shortDate(memory.until, { now })}` : "No end date"}</small>
            <b>Your draft</b>
          </> : <span>Review it before trying again.</span>}
        </section> : null}
        {editing?.id === memory.id ? <>
          <textarea aria-label="Memory text" value={editing.text} maxLength={2000} rows={3} disabled={busy} onChange={event => setEditing({ ...editing, text: event.target.value })} />
          <ProjectPicker label="Applies to" value={editing.project} projects={pickable(memory)} disabled={busy} onChange={project => setEditing({ ...editing, project })} />
          <div>
            <button type="button" disabled={busy || !editing.text.trim()} onClick={() => {
              const changed = changes(editing.original, editing);
              return Object.keys(changed).length ? save(editing.original, changed) : cancel();
            }}>{conflict === memory.id ? "Save draft" : "Save"}</button>
            <button type="button" disabled={busy} onClick={cancel}>Cancel</button>
          </div>
        </> : ending?.id === memory.id ? <>
          {conflict !== memory.id ? <span>{ending.original.text}</span> : null}
          <label className="rem-memory-project rem-memory-until">
            <span>Rem uses this through</span>
            <input type="date" aria-label="End date" value={ending.day} min={inputDay(now)} disabled={busy} onChange={event => setEnding({ ...ending, day: event.target.value })} />
          </label>
          <div>
            <button type="button" disabled={busy || !ending.day} onClick={() => save(ending.original, { until: ending.day })}>Save</button>
            {memory.until ? <button type="button" disabled={busy} onClick={() => save(ending.original, { until: null })}>No end date</button> : null}
            <button type="button" disabled={busy} onClick={cancel}>Cancel</button>
          </div>
        </> : <>
          <span>{memory.text}</span>
          <small>
            {memory.project ? <span className="rem-memory-tag" title={`Rem uses this only for work in ${memory.project}`}>{memory.project_name || memory.project}</span> : null}
            {memory.until ? <span className="rem-memory-end" title={memory.ended ? "Rem no longer uses this. Keep it to use it again." : "Rem stops using this after this day."}>{memory.ended ? `Ended ${shortDate(memory.until, { now })}` : `Until ${shortDate(memory.until, { now })}`}</span> : null}
            {[relativeWhen(memory.created_at, now, { past: true }), memory.added_by === "user" ? "added by you" : "", memory.edited_at ? "edited" : ""].filter(Boolean).join(" · ")}
          </small>
          <div>
            {memory.ended ? <button type="button" disabled={busy} title="Remove the end date so Rem uses this again" onClick={() => save(memory, { until: null })}>Keep</button> : <>
              <button type="button" disabled={busy} onClick={() => { cancel(); setEditing({ id: memory.id, original: memory, text: memory.text, project: memory.project || EVERY_PROJECT }); }}>Edit</button>
              <button type="button" disabled={busy} onClick={() => { cancel(); setEnding({ id: memory.id, original: memory, day: memory.until ? inputDay(memory.until) : "" }); }}>Set an end date</button>
            </>}
            <button type="button" data-danger="true" disabled={busy} onClick={() => forget(memory)}>Forget</button>
          </div>
        </>}
      </li>)}
    </ul> : null}
    <div className="rem-memory-add">
      <textarea aria-label="Something for Rem to remember" placeholder="Add something for Rem to remember" value={draft} maxLength={2000} rows={2} disabled={busy || memories === null} onChange={event => setDraft(event.target.value)} />
      {openProjects.length ? <ProjectPicker label="For" value={addingFor} projects={openProjects} disabled={busy || memories === null} onChange={setDraftProject} /> : null}
      <button type="button" disabled={busy || !draft.trim()} onClick={() => apply(() => addRemMemory(draft, addingFor), { adding: true })}>Add</button>
    </div>
    <div>
      <button type="button" disabled={!memories?.length} onClick={copyAll} title="Copy every memory as a list">
        {copied ? <Check size={13} aria-hidden="true" /> : <Copy size={13} aria-hidden="true" />}<span aria-live="polite">{copied ? "Copied" : "Copy all"}</span>
      </button>
      <button type="button" onClick={onClose}>Done</button>
    </div>
  </div>{confirmDialog}</>;
}

const quoted = entry => entry.removed ? "a memory you later forgot" : `“${entry.text}”`;

function undoOutcome(entry, action) {
  if (entry.removed || entry.skipped === "forgotten") return "Already forgotten";
  if (entry.skipped === "edited") return `Kept later edit to ${quoted(entry)}`;
  if (entry.skipped === "unverified") return `Kept ${quoted(entry)} because Rem can’t verify later edits.`;
  return `${action} ${quoted(entry)}`;
}

const undoLabels = new Map([["complete", "Undone"], ["partial", "Partly undone"], ["none", "Nothing undone"]]);

// Under a reply: what it saved, changed or forgot, with Undo. The phone shows the same note.
export function MemoryNote({ messageId, memory }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  if (!memory) return null;
  const lines = [];
  const status = undoLabels.get(memory.undo_result);
  function addLine(entry, action, text) {
    // A timestamp on an older note tells us Undo ran, but not what it changed.
    if (memory.undone_at) text = status ? undoOutcome(entry, action) : quoted(entry);
    lines.push({ key: `${action}-${entry.id}`, text });
  }
  for (const entry of memory.saved || []) {
    const until = entry.until && !entry.removed ? ` until ${shortDate(entry.until)}` : "";
    addLine(entry, "Removed", `Saved to memory${until}: ${quoted(entry)}`);
  }
  for (const entry of memory.updated || []) addLine(entry, "Undid update to", `Updated memory: ${quoted(entry)}`);
  for (const entry of memory.forgotten || []) addLine(entry, "Restored", `Forgot: ${quoted(entry)}`);
  const undoable = lines.length && !memory.undone_at;
  if (memory.refused) lines.push({ key: "refused", text: memory.refused === 1 ? "Didn’t save 1 item that looked like a password, key or token." : `Didn’t save ${memory.refused} items that looked like passwords, keys or tokens.` });
  if (!lines.length) return null;
  const undo = async () => {
    setBusy(true);
    setError("");
    try { await undoRemMemory(messageId); } catch (failure) { setError(failure.message); } finally { setBusy(false); }
  };
  return <div className="rem-memory-note">
    <Brain size={13} aria-hidden="true" />
    <div>
      {memory.undone_at ? <strong role="status">{status || "Undo result unavailable"}</strong> : null}
      <ul>{lines.map(line => <li key={line.key}>{line.text}</li>)}</ul>
    </div>
    {undoable ? <button type="button" disabled={busy} onClick={undo}><Undo2 size={12} aria-hidden="true" />Undo</button> : null}
    {error ? <p role="alert">{error}</p> : null}
  </div>;
}
