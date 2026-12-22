import { useEffect, useMemo, useRef, useState } from "react";
import { ArrowLeft, ChevronRight, Hourglass, MessageSquare, Plus, ShieldCheck, Sparkles, Trash2, X } from "lucide-react";
import { OutcomeGlyph, TaskGlyph, TaskTypeIcon, taskActions, typeLabel } from "./RemHomeParts.jsx";
import {
  CREATABLE_TYPES, TASK_TYPES, WEEKDAYS, activeScheduleFields, afterChoices, afterEditable, changesActiveWork, criteriaSummary, describeSchedule,
  PAUSED_FOR_YOU, draftTitle, draftToRequest, relativeWhen, newTaskDraft, plainMarkdown, pausedBy, prerequisites, projectLabel, runState, scheduleIsEditable,
  repeatError, runSleep, sleepBudget, startsWhen, taskActivity, taskMessages, taskRecap, taskToDraft, validateDraft, weekdayShort,
} from "../lib/remHome.js";
import TaskChecks from "./RemTaskChecks.jsx";
import { WorkflowDraftCard } from "./RemWorkflowDraft.jsx";
import { WorktreeSetupNotice } from "./WorktreeSetup.jsx";
import { ThreadContextSent } from "./ContextSent.jsx";
import { CronPreview } from "./CronPreview.jsx";
import { TicketPills } from "./TicketPill.jsx";
import { taskTickets } from "../lib/ticketMentions.js";
import { useRovingChoice } from "../lib/useRovingChoice.js";
import { closeTaskSheet, createRemTask, deleteRemTask, loadRemTask, openRemThread, openTaskSheet, runRemRunThere, updateRemTask } from "../lib/remHomeStore.js";

const fieldLabels = { title: "Task name", prompt: "Instructions", type: "Kind of work", project_dir: "Project", rem_id: "Task owner", schedule: "Schedule", after: "Start after", criteria: "Checks" };

const runsOnce = draft => draft.schedule.kind === "once" || draft.schedule.kind === "now";

// Match Recipe and Criterion on the server, which count Unicode code points.
function checkLimitError(checks) {
  if (checks.length > 40) return "Limit of 40 checks. Remove one or clear the last line.";
  if (checks.some(item => [...item.description].length > 4000)) return "Keep each check to 4,000 characters or fewer.";
  return null;
}

// Compare the controls themselves. PATCH trims text and fills an empty title
// from the prompt, losing the distinction between untouched and mid-edit.
function sameField(key, a, b) {
  if (key === "schedule") {
    return JSON.stringify(activeScheduleFields(a.schedule)) === JSON.stringify(activeScheduleFields(b.schedule));
  }
  if (key === "criteria") {
    const nonblank = items => items.filter(item => !item.pending || item.description.trim());
    return JSON.stringify(nonblank(a.criteria)) === JSON.stringify(nonblank(b.criteria));
  }
  return a[key] === b[key] || (typeof a[key] === "object" && JSON.stringify(a[key]) === JSON.stringify(b[key]));
}

function refreshEditor(editor, task) {
  const draft = taskToDraft(task);
  if (!editor.base) return { base: task, draft, conflicts: [] };
  const original = taskToDraft(editor.base);
  const local = editor.draft;
  const conflicts = [];
  // Repeating schedules clear Start after on save. A change on one side can
  // therefore conflict with a different field on the other side.
  const incompatible = runsOnce(local) !== runsOnce(draft) && (
    runsOnce(local)
      ? local.after.length && !sameField("after", local, original) && !sameField("schedule", draft, original)
      : draft.after.length && !sameField("after", draft, original) && !sameField("schedule", local, original)
  );
  for (const key of Object.keys(fieldLabels)) {
    // Always merge Start after independently, even when hidden. Returning to
    // Once can resolve the schedule without resolving the prerequisite list.
    if (key === "schedule" && incompatible) {
      draft.schedule = local.schedule;
      conflicts.push(key);
      continue;
    }
    if (sameField(key, local, original) || sameField(key, local, draft)) continue;
    if (!sameField(key, draft, original) || editor.conflicts.includes(key)) conflicts.push(key);
    draft[key] = local[key];
  }
  return { base: task, draft, conflicts };
}

function savedValue(key, task, rems, tasks) {
  switch (key) {
    case "rem_id": return rems.find(rem => rem.id === (task.rem_id || "rem"))?.name || task.rem_id || "Rem";
    case "type": return typeLabel(task.type);
    case "schedule": {
      const timing = task.after?.length && !task.schedule?.at ? "Once" : describeSchedule(task.schedule);
      const when = [timing, task.schedule?.timezone].filter(Boolean).join(" · ");
      return task.after?.length ? `${when}\nStart after ${savedValue("after", task, rems, tasks)}` : when;
    }
    case "after": return task.after?.map(id => tasks.find(item => item.id === id)?.title || id).join("\n") || "None";
    case "criteria": return task.acceptance_criteria?.map(item => item.description).join("\n") || "None";
    case "project_dir": return task.project_dir || "No project";
    default: return task[key];
  }
}

// One task, shown in the Rem sidebar in place of the task list: live status above
// a small editor with the four task sections plus "Done when". Edits stay local
// until saved, then go to the server as a revision. The back arrow returns to
// every task, like leaving a thread.
// The task [taskId] read from the backend while the task list doesn't have it: undefined
// until the first read answers, then the task, or null once the backend says it's gone.
// "" reads nothing. [tasks] changing reads it again, keeping the last answer meanwhile.
function useOutsideTask(taskId, tasks) {
  const [found, setFound] = useState({ id: "", task: undefined });
  useEffect(() => {
    if (!taskId) return undefined;
    let live = true;
    void loadRemTask(taskId).then(task => { if (live) setFound({ id: taskId, task: task ?? null }); });
    return () => { live = false; };
  }, [taskId, tasks]);
  return taskId && found.id === taskId ? found.task : undefined;
}

export default function TaskSheet({ sheet, tasks, projectOptions, now, messages, onShowMessage, active = true, tickets = null, rems = [] }) {
  const inList = sheet.mode === "task" ? tasks.find(item => item.id === sheet.taskId) : null;
  // A task the list leaves out, such as an archived one opened from its chat card, is read
  // on its own: undefined while reading, null when it was deleted. It is read again when
  // the list changes, so an edit or a new run shows.
  const outside = useOutsideTask(sheet.mode === "task" && !inList ? sheet.taskId : "", tasks);
  const listed = inList || outside || null;
  // Task lists leave prompts out, so the sheet reads this task's on its own, again after
  // each new revision. An older backend still lists prompts and needs no read.
  const needsDetail = Boolean(listed) && !("prompt" in listed);
  const id = listed?.id;
  const revision = listed?.revision;
  const [detail, setDetail] = useState(null);
  const [detailTry, setDetailTry] = useState(0);
  useEffect(() => {
    if (!needsDetail) return undefined;
    let live = true;
    void loadRemTask(id).then(found => {
      if (live) setDetail({ id, requested: revision, revision: found?.revision, prompt: found?.prompt });
    });
    return () => { live = false; };
  }, [id, revision, needsDetail, detailTry]);
  // Never compare a new list revision with the previous revision's prompt.
  // A failed read leaves the last complete draft on screen until a retry.
  const complete = !needsDetail || (detail?.id === id && detail.revision === revision && detail.prompt != null);
  const failed = !complete && detail?.id === id && detail.requested === revision;
  const incoming = !needsDetail ? listed : complete ? { ...listed, prompt: detail.prompt } : null;
  const [editor, setEditor] = useState(() => ({ base: incoming, draft: incoming ? taskToDraft(incoming) : newTaskDraft(), conflicts: [] }));
  const { base, draft, conflicts } = editor;
  const baseline = useMemo(() => base && taskToDraft(base), [base]);
  const projects = useMemo(() => [...new Set([base?.project_dir, ...projectOptions, draft.project_dir].filter(Boolean))], [draft.project_dir, base?.project_dir, projectOptions]);
  const [errors, setErrors] = useState({});
  const [saving, setSaving] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const promptRef = useRef(null);
  const dirtyRef = useRef(false);
  // Reconcile before the form renders. While saving, wait for the response so
  // a poll showing our own changes can't conflict with further typing.
  if (incoming && !saving && (!base || incoming.revision > base.revision)) {
    setEditor(refreshEditor(editor, incoming));
    setErrors({});
  }
  const fresh = !listed || (complete && revision === base?.revision);
  useEffect(() => { if (sheet.mode !== "task") promptRef.current?.focus(); }, []); // eslint-disable-line react-hooks/exhaustive-deps
  // Escape closes an unchanged sheet while it is showing; it never throws away typed edits.
  useEffect(() => {
    if (!active) return undefined;
    const key = event => { if (event.key === "Escape" && !event.defaultPrevented && !dirtyRef.current) closeTaskSheet(); };
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, [active]);

  if (sheet.mode === "task" && !listed && outside === undefined) {
    return <aside className="rem-sheet" aria-label="Task" aria-busy="true">
      <header className="rem-sheet-header"><BackToTasks /><h3>Task</h3></header>
      <p className="rem-sheet-gone" role="status">Loading this task…</p>
    </aside>;
  }
  if (sheet.mode === "task" && !listed) {
    return <aside className="rem-sheet" aria-label="Task">
      <header className="rem-sheet-header"><BackToTasks /><h3>Task</h3></header>
      <p className="rem-sheet-gone">This task was deleted. Its threads and results stay in your thread history.</p>
    </aside>;
  }
  if (listed && !base) {
    // Status and updates show at once; the editor waits for the prompt.
    return <aside className="rem-sheet" aria-label={`Task: ${listed.title}`} aria-busy={!failed}>
      <header className="rem-sheet-header"><BackToTasks /><h3>{listed.title}</h3></header>
      <div className="rem-sheet-scroll">
        <TaskStatus task={listed} activity={taskActivity(listed, now)} now={now} />
        <TaskTickets task={listed} tickets={tickets} />
        <TaskUpdates messages={taskMessages(messages, listed.id)} onShowMessage={onShowMessage} now={now} />
        {failed ? <div className="rem-sheet-gone" role="alert">
          <p>This task's details couldn't be loaded.</p>
          <button type="button" className="rem-button" onClick={() => setDetailTry(count => count + 1)}>Try again</button>
        </div> : <p className="rem-sheet-gone" role="status">Loading this task…</p>}
      </div>
    </aside>;
  }

  const task = incoming ?? listed;
  const activity = task ? taskActivity(task, now) : null;
  const running = activity?.kind === "running" || activity?.kind === "queued";
  const request = draftToRequest(draft, base);
  const checks = request.acceptance_criteria || [];
  const checkError = checkLimitError(checks);
  const dirty = base ? Object.keys(request).length > 0 : Boolean(draft.prompt.trim());
  const unsaved = dirty || (baseline ? Object.keys(fieldLabels).some(key => !sameField(key, draft, baseline)) : checks.length > 0);
  dirtyRef.current = unsaved;
  const steering = running && changesActiveWork(request);
  const update = changes => {
    setEditor(current => {
      const next = { ...current.draft, ...changes };
      if (!current.conflicts.length) return { ...current, draft: next };
      const saved = taskToDraft(current.base);
      return { ...current, draft: next, conflicts: current.conflicts.filter(key => !sameField(key, next, saved)) };
    });
    setErrors({});
  };
  // One choice resolves incompatible schedules and waits together. Keep both
  // conflicts in the editor until the user chooses or changes the schedule.
  const changedRepeat = baseline && runsOnce(baseline) !== runsOnce(draft);
  const choices = changedRepeat && conflicts.includes("schedule") ? conflicts.filter(key => key !== "after") : conflicts;
  const conflict = choices[0];
  const linked = changedRepeat && (conflict === "schedule" || (conflict === "after" && baseline.after.length > 0));
  const resolve = keep => {
    const fields = linked ? ["schedule", "after"] : [conflict];
    const next = { ...draft };
    if (!keep) {
      for (const field of fields) next[field] = baseline[field];
    }
    setEditor({ base, draft: next, conflicts: conflicts.filter(key => !fields.includes(key)) });
    setErrors({});
  };
  const updateSchedule = changes => update({ schedule: { ...draft.schedule, ...changes } });

  const intervalError = repeatError(draft.schedule);
  const canSave = dirty && !saving && fresh && !conflict && !checkError && !intervalError;
  async function save(event) {
    event?.preventDefault();
    if (!canSave) return;
    const found = validateDraft(draft);
    setErrors(found);
    if (Object.keys(found).length) return;
    setSaving(true);
    const result = base ? await updateRemTask(base, request) : await createRemTask(request);
    setSaving(false);
    if (!result) return;
    if (base) {
      if (result.task?.prompt == null) return;
      // The server assigns check IDs and normalizes text. Only carry forward
      // input that changed after the user clicked Save.
      const saved = result.task;
      setEditor(current => {
        const next = taskToDraft(saved);
        for (const key of Object.keys(draft)) {
          if (current.draft[key] !== draft[key]) next[key] = current.draft[key];
        }
        return { base: saved, draft: next, conflicts: [] };
      });
    } else if (result?.id) openTaskSheet(result.id);
    else closeTaskSheet();
  }

  return <aside className="rem-sheet" aria-label={task ? `Task: ${task.title}` : "New task"}>
    <header className="rem-sheet-header">
      <BackToTasks />
      <span className="rem-sheet-type" data-type={draft.type}><TaskTypeIcon type={draft.type} size={16} /></span>
      <input className="rem-sheet-title" aria-label="Task name" value={draft.title} placeholder={draftTitle({ ...draft, title: "" }) || (task ? task.title : "New task")} onChange={event => update({ title: event.target.value })} />
    </header>
    <div className="rem-sheet-scroll">
      {task ? <TaskStatus task={task} activity={activity} now={now} /> : null}
      {task ? <TaskTickets task={task} tickets={tickets} /> : null}
      {task ? <TaskContextSent task={task} /> : null}
      {task ? <TaskUpdates messages={taskMessages(messages, task.id)} onShowMessage={onShowMessage} now={now} /> : null}
      <form id="rem-task-form" className="rem-sheet-form" onSubmit={save}>
        <Field label="What should Rem do?" error={errors.prompt} htmlFor="rem-task-prompt">
          <textarea ref={promptRef} id="rem-task-prompt" rows={4} value={draft.prompt} placeholder="Describe the outcome you want, in plain words." onChange={event => update({ prompt: event.target.value })} aria-invalid={Boolean(errors.prompt) || undefined} />
        </Field>
        <Field label="Kind of work">
          {CREATABLE_TYPES.includes(draft.type) ? <KindOfWork type={draft.type} onChange={type => update({ type })} /> : <p className="rem-static-type"><TaskTypeIcon type={draft.type} size={15} />{typeLabel(draft.type)}</p>}
          <p className="rem-field-note">{TASK_TYPES[draft.type]?.blurb}</p>
        </Field>
        <Field label="Project" error={errors.project_dir} htmlFor="rem-task-project">
          <select id="rem-task-project" value={draft.project_dir} onChange={event => update({ project_dir: event.target.value })} aria-invalid={Boolean(errors.project_dir) || undefined}>
            <option value="">{draft.type === "research" ? "No project · save to Second Brain" : "Choose a project"}</option>
            {projects.map(path => <option key={path} value={path} title={path}>{projectLabel(path)}</option>)}
          </select>
        </Field>
        {task ? <OwnerField value={draft.rem_id} rems={rems} onChange={rem_id => update({ rem_id })} /> : null}
        <Field label="When" error={errors.schedule}>
          {scheduleIsEditable(draft.schedule) ? <ScheduleFields schedule={draft.schedule} onChange={updateSchedule} isNew={!task} note={startsWhen(draft, !task)} intervalError={intervalError} /> : <p className="rem-field-note">{describeSchedule(draft.schedule)}. Ask Rem to change this schedule.</p>}
        </Field>
        <AfterField value={runsOnce(draft) ? draft.after : []} tasks={tasks} choices={afterChoices(tasks, task)} editable={afterEditable(task, draft)} started={Boolean(task?.after_started)} onChange={after => update({ after })} />
        <Field label="Done when">
          <Criteria criteria={draft.criteria} error={checkError} onChange={criteria => update({ criteria })} />
        </Field>
      </form>
    </div>
    <footer className="rem-sheet-footer">
      {confirmDelete ? <div className="rem-sheet-confirm" role="alertdialog" aria-label="Delete task">
        <p>Delete this task?{running ? " Its current run stops." : ""} Finished threads stay in your history.</p>
        <div><button type="button" className="rem-button" data-variant="danger" autoFocus onClick={() => { setConfirmDelete(false); closeTaskSheet(); void deleteRemTask(task); }}>Delete task</button><button type="button" className="rem-button" onClick={() => setConfirmDelete(false)}>Keep</button></div>
      </div> : <>
        {failed ? <p className="rem-sheet-steer" role="alert">This task's newest version couldn't be read, so saving waits. <button type="button" className="rem-quiet-button" onClick={() => setDetailTry(count => count + 1)}>Try again</button></p> : null}
        {conflict ? <div className="rem-sheet-conflict" key={conflict}>
          <strong role="alert">{fieldLabels[conflict]} changed elsewhere{choices.length > 1 ? ` (${choices.length} conflicts)` : ""}</strong>
          <p>Saved version</p>
          <div className="rem-sheet-saved" tabIndex={0}>{savedValue(linked ? "schedule" : conflict, base, rems, tasks)}</div>
          <div className="rem-sheet-actions">
            <button type="button" className="rem-button" disabled={!fresh} onClick={() => resolve(true)}>Keep mine</button>
            <button type="button" className="rem-button" disabled={!fresh} onClick={() => resolve(false)}>Use saved</button>
          </div>
        </div> : null}
        {checkError ? <p className="rem-sheet-steer" role="alert">{checkError}</p>
          : steering && !conflict ? <p className="rem-sheet-steer"><Sparkles size={13} aria-hidden="true" />Rem will update the running thread with these changes.</p> : null}
        <div className="rem-sheet-actions">
          <button type="submit" form="rem-task-form" className="rem-button" data-variant="primary" disabled={!canSave}>{saving ? "Saving…" : task ? (steering ? "Save and update" : "Save changes") : draft.schedule.kind === "once" ? ((draft.after || []).length ? "Queue task" : "Start task") : "Save task"}</button>
          {task && unsaved ? <button type="button" className="rem-button" disabled={saving} onClick={() => { setEditor({ base, draft: baseline, conflicts: [] }); setErrors({}); }}>Discard</button> : null}
          <span className="rem-spacer" />
          {task ? <button type="button" className="rem-button" data-variant="quiet-danger" aria-label="Delete task" title="Delete task" onClick={() => setConfirmDelete(true)}><Trash2 size={14} aria-hidden="true" /></button> : null}
        </div>
      </>}
    </footer>
  </aside>;
}

// The board tickets this task's runs created, worked on or changed.
function TaskTickets({ task, tickets }) {
  const refs = taskTickets(task);
  if (!refs.length) return null;
  return <section className="rem-sheet-tickets" aria-labelledby="rem-sheet-tickets-title">
    <h4 id="rem-sheet-tickets-title">Tickets</h4>
    <TicketPills refs={refs} index={tickets} limit={12} label="Tickets for this task" />
  </section>;
}

// How big each part of the work thread's newest prompt was. Read only once opened.
function TaskContextSent({ task }) {
  const run = task.active_run?.thread_id ? task.active_run : task.last_run;
  const [open, setOpen] = useState(false);
  if (!run?.thread_id) return null;
  return <details className="rem-task-context" onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>Context sent</summary>
    {open ? <ThreadContextSent threadId={run.thread_id} refreshKey={`${run.id}:${run.state}`} heading="Newest worker turn" headingLevel={5} /> : null}
  </details>;
}

function BackToTasks() {
  return <button type="button" className="rem-sheet-back" aria-label="Back to all tasks" title="Back to all tasks" onClick={closeTaskSheet}><ArrowLeft size={16} aria-hidden="true" /></button>;
}

// Every task reply stays accessible, including earlier runs and their own threads.
function TaskUpdates({ messages, onShowMessage, now }) {
  if (!messages.length) return null;
  return <details className="rem-task-updates">
    <summary>Conversation · {messages.length} {messages.length === 1 ? "update" : "updates"}</summary>
    <ol>{messages.map(message => <li key={message.id}>
      <time dateTime={message.created_at}>{relativeWhen(message.created_at, now, { past: true })}</time>
      <button type="button" className="rem-update-message" title="View in conversation" onClick={() => onShowMessage(message.id)}>{taskRecap(message.body)}</button>
      {message.work?.thread_id ? <button type="button" className="rem-quiet-button" onClick={() => openRemThread(message.work.thread_id)}><MessageSquare size={13} aria-hidden="true" />Open thread</button> : null}
    </li>)}</ol>
  </details>;
}

function Field({ label, error, htmlFor, children }) {
  return <div className="rem-field" data-invalid={error ? "true" : undefined}>
    {htmlFor ? <label htmlFor={htmlFor}>{label}</label> : <span className="rem-field-label">{label}</span>}
    {children}
    {error ? <p className="rem-field-error" role="alert">{error}</p> : null}
  </div>;
}

// The Rem that owns the task: whose models, accounts and name its next runs use. Every Rem,
// the default Rem first; shown only once there is more than one Rem to pick from.
function OwnerField({ value, rems, onChange }) {
  // No owner is the default Rem's, as in taskToDraft.
  const owner = value || "rem";
  const listed = rems.some(rem => rem.id === owner) ? rems : [...rems, { id: owner, name: owner }];
  if (listed.length < 2) return null;
  return <Field label="Rem" htmlFor="rem-task-owner">
    <select id="rem-task-owner" value={owner} onChange={event => onChange(event.target.value)}>
      {listed.map(rem => <option key={rem.id} value={rem.id}>{rem.name}{rem.default ? " (default)" : ""}</option>)}
    </select>
    <p className="rem-field-note">Its next runs use this Rem's models and accounts.</p>
  </Field>;
}

const SCHEDULE_KINDS = [["once", "Once"], ["daily", "Daily"], ["weekly", "Weekly"], ["interval", "Repeat"], ["cron", "Custom"]];
// "Start after": the tasks this one-time task waits for. It starts by itself once every one
// of them succeeds. Fixed once the task has started.
function AfterField({ value, tasks, choices, editable, started, onChange }) {
  const titles = Object.fromEntries(tasks.map(item => [item.id, item.title]));
  const open = choices.filter(item => !value.includes(item.id));
  if (!editable && !value.length) return null;
  return <Field label="Start after" htmlFor={editable ? "rem-task-after" : undefined}>
    {value.length ? <ul className="rem-after-list" aria-label="Tasks this waits for">{value.map(id => <li key={id}>
      <Hourglass size={13} aria-hidden="true" />
      {titles[id] ? <button type="button" className="rem-after-open" title="Open this task" onClick={() => openTaskSheet(id)}>{titles[id]}</button> : <span>A task or run that is no longer listed</span>}
      {editable ? <button type="button" aria-label={`Stop waiting for ${titles[id] || "this task"}`} title="Remove" onClick={() => onChange(value.filter(item => item !== id))}><X size={13} /></button> : null}
    </li>)}</ul> : null}
    {editable && open.length ? <select id="rem-task-after" value="" onChange={event => { if (event.target.value) onChange([...value, event.target.value]); }}>
      <option value="">{value.length ? "Wait for another task too…" : "Start right away"}</option>
      {open.map(item => <option key={item.id} value={item.id}>{item.title}</option>)}
    </select> : null}
    <p className="rem-field-note">{started ? "Started after these tasks." : editable ? "Waits until each task here finishes successfully, then starts by itself. If one fails or is stopped, it waits for you." : "Waits for these tasks."}</p>
  </Field>;
}

function KindOfWork({ type, onChange }) {
  const choice = useRovingChoice({ keys: CREATABLE_TYPES, selected: type, onSelect: onChange });
  return <div className="rem-types" role="radiogroup" aria-label="Kind of work">
    {CREATABLE_TYPES.map(item => <button key={item} type="button" role="radio" aria-checked={type === item} data-type={item} onClick={() => onChange(item)} {...choice(item)}>
      <TaskTypeIcon type={item} size={16} /><span>{TASK_TYPES[item].label}</span>
    </button>)}
  </div>;
}

const SCHEDULE_KIND_KEYS = SCHEDULE_KINDS.map(([value]) => value);

function ScheduleFields({ schedule, onChange, isNew, note, intervalError }) {
  const kind = schedule.kind === "now" ? "once" : schedule.kind;
  const often = useRovingChoice({ keys: SCHEDULE_KIND_KEYS, selected: kind, onSelect: value => onChange({ kind: value }) });
  const withZone = text => `${text}${schedule.timezone ? ` · ${schedule.timezone.replace(/_/g, " ")}` : ""}`;
  return <div className="rem-schedule">
    <div className="rem-segments" role="radiogroup" aria-label="How often">
      {SCHEDULE_KINDS.map(([value, label]) => <button key={value} type="button" role="radio" aria-checked={kind === value} onClick={() => onChange({ kind: value })} {...often(value)}>{label}</button>)}
    </div>
    {kind === "weekly" ? <div className="rem-weekdays" role="group" aria-label="Days">
      {WEEKDAYS.map(day => {
        const on = schedule.weekdays.includes(day);
        return <button key={day} type="button" aria-pressed={on} onClick={() => onChange({ weekdays: on ? schedule.weekdays.filter(item => item !== day) : [...schedule.weekdays, day] })}>{weekdayShort(day).slice(0, 2)}</button>;
      })}
    </div> : null}
    {kind === "daily" || kind === "weekly" ? <label className="rem-inline-field"><span>At</span><input type="time" value={schedule.local_time} onChange={event => onChange({ local_time: event.target.value })} /></label> : null}
    {kind === "cron" ? <label className="rem-inline-field"><span>Cron</span><input className="rem-mono" value={schedule.cron} placeholder="0 9 * * 1" spellCheck={false} onChange={event => onChange({ cron: event.target.value })} /></label> : null}
    {kind === "interval" ? <>
      <div className="rem-repeat">
        <label htmlFor="rem-task-repeat">Every</label>
        <input id="rem-task-repeat" inputMode="numeric" value={schedule.repeatEvery} onChange={event => onChange({ repeatEvery: event.target.value })}
          aria-invalid={intervalError ? true : undefined} aria-describedby={intervalError ? "rem-repeat-error" : undefined} />
        <select id="rem-task-repeat-unit" aria-label="Repeat unit" value={schedule.repeatUnit} onChange={event => onChange({ repeatUnit: event.target.value })}>
          <option value="minutes">Minutes</option>
          <option value="hours">Hours</option>
        </select>
      </div>
      {intervalError ? <p id="rem-repeat-error" className="rem-field-error" role="alert">{intervalError}</p> : null}
    </> : kind === "cron"
      ? <CronPreview expression={schedule.cron} timezone={schedule.timezone} describe={summary => withZone(describeSchedule({ ...schedule, kind }, summary))} className="rem-field-note" errorClassName="rem-field-error" />
      : <p className="rem-field-note">{kind === "once" ? note || (isNew ? "Starts as soon as you save." : "Runs once. Run it again any time.") : withZone(describeSchedule({ ...schedule, kind }))}</p>}
  </div>;
}

// A check a paired desktop sent with a task it handed over; edited here, it becomes the user's.
const fromDesktop = item => String(item.authored_by || "").startsWith("desktop:");

function Criteria({ criteria, error, onChange }) {
  // The last line is already part of the draft. Enter and + only move it
  // into the list. draftToRequest trims it and leaves out the pending flag.
  const pending = criteria.at(-1)?.pending ? criteria.at(-1) : null;
  const rows = pending ? criteria.slice(0, -1) : criteria;
  const next = pending?.description || "";
  const setNext = description => onChange(description ? [...rows, { description, authored_by: "user", pending: true }] : rows);
  const canAdd = Boolean(next.trim()) && !error;
  const add = () => { if (canAdd) onChange([...rows, { description: next.trim(), authored_by: "user" }]); };
  return <div className="rem-criteria">
    {rows.length ? <ul>{rows.map((item, index) => <li key={item.id || index}>
      <ShieldCheck size={14} aria-hidden="true" />
      <input aria-label={`Check ${index + 1}`} value={item.description} onChange={event => onChange(criteria.map((entry, at) => at === index ? { ...entry, description: event.target.value, authored_by: entry.authored_by === "rem_recommended" || fromDesktop(entry) ? "user" : entry.authored_by } : entry))} />
      {item.authored_by === "rem_recommended" ? <span className="rem-tag" title="Rem suggested this check">Suggested</span> : item.authored_by === "project_rules" ? <span className="rem-tag" title="Required by the project's instructions">Project</span> : fromDesktop(item) ? <span className="rem-tag" title="Sent with this task by the paired desktop that handed it over">Paired desktop</span> : null}
      <button type="button" aria-label={`Remove check ${index + 1}`} title="Remove" onClick={() => onChange(criteria.filter((_, at) => at !== index))}><X size={13} /></button>
    </li>)}</ul> : <p className="rem-field-note">Leave this empty and Rem will suggest checks before it starts.</p>}
    <div className="rem-criteria-add">
      <input aria-label="Add a check" value={next} placeholder="Add a check, like “all tests pass”" onChange={event => setNext(event.target.value)} onKeyDown={event => { if (event.key === "Enter") { event.preventDefault(); add(); } }} />
      <button type="button" aria-label="Add check" title="Add check" disabled={!canAdd} onClick={add}><Plus size={14} /></button>
    </div>
  </div>;
}

// A paired desktop with room for this waiting task. Nothing goes there until it's picked.
function RunThere({ task, suggestion }) {
  const [sending, setSending] = useState(false);
  const pick = () => { setSending(true); void runRemRunThere(task).finally(() => setSending(false)); };
  return <p className="rem-status-note rem-run-there" data-testid="rem-run-there">
    <span>{suggestion.computer_name} has room:</span>{" "}
    <button type="button" className="rem-link-button" disabled={sending} onClick={pick} title={`Run this task on ${suggestion.computer_name}${suggestion.project ? ` in its ${suggestion.project} project` : ""}`}>Run there</button>
  </p>;
}

const STEPS = [["executing", "Working"], ["verifying", "Checking"], ["succeeded", "Done"]];
function stepIndex(state) { return state === "repairing" ? 1 : state === "succeeded" ? 2 : Math.max(0, STEPS.findIndex(([key]) => key === state)); }

// Live state of the task with the controls that fit that state, next to its threads.
function TaskStatus({ task, activity, now }) {
  const run = task.active_run && runState(task.active_run.state).active ? task.active_run : null;
  const last = task.last_run;
  const controls = taskActions(task, activity, { onEdit: () => {}, onDelete: () => {} }).filter(item => item.id !== "edit" && item.id !== "delete");
  if (run) {
    const current = stepIndex(run.state);
    return <section className="rem-status" aria-label="Current run" data-tone={activity.tone}>
      <div className="rem-status-line"><TaskGlyph activity={activity} type={task.type} size={16} /><strong>{activity.label}</strong>{run.started_at ? <small>started {relativeWhen(run.started_at, now, { past: true })}</small> : null}</div>
      {run.state !== "queued" && run.state !== "cancelling" ? <ol className="rem-steps" aria-label="Progress">
        {STEPS.map(([key, label], index) => <li key={key} data-state={index < current ? "done" : index === current ? "current" : "next"} aria-current={index === current ? "step" : undefined}>{index === 1 && run.state === "repairing" ? "Fixing" : label}</li>)}
      </ol> : null}
      {run.state === "repairing" ? <TaskChecks criteria={run.criteria} notes={run.review_notes} label="What the review found" /> : null}
      {runSleep(run) ? <p className="rem-status-note" data-sleep="true">{sleepBudget(runSleep(run))}. It holds no worker while it sleeps.</p> : null}
      {run.state === "queued" && run.suggestion?.pick ? <RunThere task={task} suggestion={run.suggestion} /> : null}
      <WorktreeSetupNotice setup={run.worktree_setup} />
      <StatusActions run={run} controls={controls} />
    </section>;
  }
  if (!last) {
    return <section className="rem-status" aria-label={task.dependency ? "Waiting for other tasks" : "Schedule"} data-tone={activity.tone}>
      <div className="rem-status-line"><TaskGlyph activity={activity} type={task.type} size={16} /><strong>{activity.kind === "idle" ? "Hasn’t run yet" : activity.label}</strong></div>
      {task.dependency ? <WaitsFor task={task} /> : null}
      <StatusActions controls={controls} />
    </section>;
  }
  if (last.state === "paused") {
    const by = pausedBy(last);
    return <section className="rem-status" aria-label="Paused run" data-tone="neutral">
      <div className="rem-status-line"><TaskGlyph activity={activity} type={task.type} size={16} /><strong>{by === "priority" ? PAUSED_FOR_YOU : "Paused"}</strong>{last.paused?.at ? <small>{relativeWhen(last.paused.at, now, { past: true })}</small> : null}</div>
      <p className="rem-status-note">{by === "priority"
        ? "Rem paused this self-work so your own work could run first. It picks up in the same thread as soon as a thread is free again."
        : "Its thread and any worktree are kept. Resume continues in the same thread, where the worker checks what it already did."}</p>
      <StatusActions controls={controls} />
    </section>;
  }
  const info = runState(last.state, last.needs_user);
  const tone = activity.kind === "attention" ? info.tone : activity.kind === "paused" ? "neutral" : info.tone === "attention" ? "neutral" : info.tone;
  return <section className="rem-status" aria-label="Last run" data-tone={tone}>
    <div className="rem-status-line"><OutcomeGlyph status={{ ...info, tone, state: last.state, type: task.type }} /><strong>{last.state === "succeeded" ? taskRecap(last.summary_short || info.label) : plainMarkdown(last.summary_short) || info.label}</strong>{last.finished_at ? <small>{relativeWhen(last.finished_at, now, { past: true })}</small> : null}</div>
    {criteriaSummary(last.criteria) ? <p className="rem-status-note">{criteriaSummary(last.criteria)}</p> : null}
    <TaskChecks criteria={last.criteria} notes={last.review_notes} label="Checks from the last run" />
    <WorkflowDraftCard task={task} />
    <WorktreeSetupNotice setup={last.worktree_setup} />
    {task.state === "paused" ? <p className="rem-status-note">Schedule paused</p> : task.next_occurrence_at ? <p className="rem-status-note">Next run {relativeWhen(task.next_occurrence_at, now)}</p> : null}
    <StatusActions run={last} controls={controls} />
  </section>;
}

// Everything a waiting task needs, with where it stands. A task's title opens that task;
// a time, the self-work window or "nothing else running" is plain text.
function WaitsFor({ task }) {
  const items = prerequisites(task);
  if (!items.length) return null;
  return <ul className="rem-waits-for" aria-label="Starts after">
    {items.map(item => <li key={item.key} data-tone={item.tone} data-kind={item.kind} title={item.kind === "task" ? undefined : item.reason || undefined}>
      {item.opens ? <button type="button" className="rem-after-open" onClick={() => openTaskSheet(item.task_id)}>{item.title}</button> : <strong className="rem-after-condition">{item.title}</strong>}
      <span>{item.label}</span>
    </li>)}
  </ul>;
}

function StatusActions({ run, controls }) {
  return <div className="rem-status-actions">
    {run?.thread_id ? <button type="button" className="rem-status-link" onClick={() => openRemThread(run.thread_id)}><MessageSquare size={13} aria-hidden="true" />Work thread<ChevronRight size={13} aria-hidden="true" /></button> : null}
    {run?.verification_thread_id && run.verification_thread_id !== run.thread_id ? <button type="button" className="rem-status-link" onClick={() => openRemThread(run.verification_thread_id)}><ShieldCheck size={13} aria-hidden="true" />Review<ChevronRight size={13} aria-hidden="true" /></button> : null}
    <span className="rem-spacer" />
    {controls.map(item => <button key={item.id} type="button" className="rem-status-control" data-action={item.id} disabled={item.disabled} onClick={item.onSelect}><item.icon size={13} aria-hidden="true" />{item.label}</button>)}
  </div>;
}
