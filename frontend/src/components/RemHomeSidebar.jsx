import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Archive, CheckCheck, ChevronDown, ChevronRight, MoreHorizontal, Play, Plus, Square, Target, Undo2, X } from "lucide-react";
import { DONE_PAGE, canMoveBackToDone, dismissibleUpdates, groupTasks, taskActivity, taskMessageId, workingCounts } from "../lib/remHome.js";
import { ARCHIVED_PAGE, acknowledgeAllRemRuns, archiveRemTasks, archivedTotal, changeObjectivesOf, closeArchivedTasks, connectRemHome, deleteRemTask, dismissSideNotice, forgetArchiveUndo, getState, loadArchivedTasks, openNewTask, openTaskSheet, restoreRemTasks, scrollRemChatTo, setRemFilter, settleRemGroup, showRemMessage, tellSidePane, useRemHome } from "../lib/remHomeStore.js";
import { modeLabel, selfWorkToggle, useRemsSelfWork } from "../lib/remKanban.js";
import { everyRemObjectives, taskObjective } from "../lib/remObjectives.js";
import { hasAddedRems, remById, replyingRems } from "../lib/rems.js";
import { RemMenu, TaskGlyph, taskActions, typeLabel } from "./RemHomeParts.jsx";
import RemObjectives, { AddedRemObjectives } from "./RemObjectives.jsx";
import RemPicture from "./RemPicture.jsx";
import RemStrip, { RemBadge } from "./RemStrip.jsx";
import RemDecisions from "./RemDecisions.jsx";
import TaskSheet from "./RemTaskSheet.jsx";
import RatFaceIcon from "./RatFaceIcon.jsx";
import { useMinuteClock } from "../lib/timeText.js";
import "./RemHome.css";

// Opening a task replaces this list with its details, and the chat, where it shows, jumps
// at once to the message that started it, opening the replies it is in. Another plugin in
// the main area stays. Edit in its menu only opens the task.
// [rem] is the Rem responsible for it, shown as a name tag while there are several Rems.
// [onArchive] and [onRestore] add Archive and Move back to Done to its menu.
function TaskRow({ task, activity, rem = null, onArchive = null, onRestore = null }) {
  const [confirming, setConfirming] = useState(false);
  const edit = () => openTaskSheet(task.id);
  const open = () => {
    edit();
    const { replyExtras, messages } = getState();
    const id = taskMessageId(task, [...replyExtras, ...messages]);
    if (id) scrollRemChatTo(id);
  };
  if (confirming) {
    return <li className="rem-task-row" data-confirming="true">
      <p>Delete <strong>{task.title}</strong>?{activity.kind === "running" || activity.kind === "queued" ? " Its current run stops." : ""}</p>
      <div className="rem-task-confirm">
        <button type="button" data-danger="true" autoFocus onClick={() => { setConfirming(false); void deleteRemTask(task); }}>Delete</button>
        <button type="button" onClick={() => setConfirming(false)}>Keep</button>
      </div>
    </li>;
  }
  // The self-work objective this task's run serves, if any: one short line, full text on hover.
  const objective = taskObjective(task);
  return <li className="rem-task-row" data-kind={activity.kind} data-tone={activity.tone}>
    <button type="button" className="rem-task-open" title={`${typeLabel(task.type)} · ${task.title}${objective ? `\nFor objective: ${objective.text}` : ""}`} onClick={open}>
      <span className="rem-task-glyph"><TaskGlyph activity={activity} type={task.type} /></span>
      <span className="rem-task-text"><strong>{task.title}</strong><small>{rem ? <RemBadge rem={rem} /> : null}{activity.label}</small>
        {objective ? <small className="rem-task-objective"><Target size={10} aria-hidden="true" /><span>{objective.text}</span></small> : null}
      </span>
    </button>
    <RemMenu label={`${task.title} actions`} className="rem-task-menu" trigger={<MoreHorizontal size={15} />} items={taskActions(task, activity, { onEdit: edit, onDelete: () => setConfirming(true), onArchive, onRestore })} />
  </li>;
}

// Dismiss all in the Needs you / Updates heading: every update at once. Runs that ask
// the user something and tasks on hold aren't counted and stay in the group. The updates
// leave at once; the request goes in the background (acknowledgeAllRemRuns).
function DismissAll({ group, now }) {
  const updates = dismissibleUpdates(group.items.map(item => item.task), now);
  if (!updates.length) return null;
  const staying = group.items.length - updates.length;
  const what = `${updates.length} task ${updates.length === 1 ? "update" : "updates"}`;
  const title = `Dismiss ${what}.${staying ? ` ${staying} that ${staying === 1 ? "needs" : "need"} your answer or ${staying === 1 ? "is" : "are"} on hold ${staying === 1 ? "stays" : "stay"}.` : ""} Nothing is stopped or deleted.`;
  return <button type="button" className="rem-side-dismiss-all" title={title} aria-label={`Dismiss all: ${what}`}
    onClick={() => void acknowledgeAllRemRuns(updates)}>
    <CheckCheck size={12} aria-hidden="true" /><span>Dismiss all</span><small>{updates.length}</small>
  </button>;
}

// Archive all in the Done heading: every task Done shows moves to Archived tasks at once.
// Nothing is deleted, and Undo in the Archived tasks heading brings them back.
function ArchiveAll({ group }) {
  const count = group.items.length;
  return <button type="button" className="rem-side-group-action" aria-label={`Archive all: ${count} ${count === 1 ? "task" : "tasks"} in Done`}
    title={`Move ${count === 1 ? "this task" : `all ${count} tasks`} in Done to Archived tasks. Nothing is deleted, and you can move ${count === 1 ? "it" : "them"} back.`}
    onClick={() => void archiveRemTasks(group.items.map(item => item.task))}>
    <Archive size={12} aria-hidden="true" /><span>Archive all</span>
  </button>;
}

// Show more under a long list: the next rows of a group that shows a page at a time.
function ShowMore({ count, onMore, busy = false }) {
  return <li><button type="button" className="rem-side-more" disabled={busy} onClick={onMore}>{busy ? "Loading…" : `Show ${count} more`}</button></li>;
}

// `reveal` is a request to show this group (showRemGroup): it opens, scrolls into view
// and takes focus. Done shows DONE_PAGE rows at a time, so opening it stays quick however
// many tasks finished this week.
function Group({ group, now, reveal, remOf = null }) {
  const [open, setOpen] = useState(group.id !== "done");
  const [shown, setShown] = useState(DONE_PAGE);
  const done = group.id === "done";
  const heading = useRef(null);
  useEffect(() => {
    if (!reveal) return;
    setOpen(true);
    heading.current?.scrollIntoView?.({ block: "start" });
    heading.current?.focus?.({ preventScroll: true });
    settleRemGroup(reveal.seq);
  }, [reveal]);
  return <section className="rem-side-group" aria-label={group.label}>
    <div className="rem-side-group-head">
      <button ref={heading} type="button" className="rem-side-group-heading" aria-expanded={open} onClick={() => setOpen(!open)}>
        {open ? <ChevronDown size={12} aria-hidden="true" /> : <ChevronRight size={12} aria-hidden="true" />}
        <span>{group.label}</span><small>{group.items.length}</small>
      </button>
      {group.id === "attention" ? <DismissAll group={group} now={now} /> : null}
      {done ? <ArchiveAll group={group} /> : null}
    </div>
    {open ? <ul>
      {(done ? group.items.slice(0, shown) : group.items).map(({ task, activity }) => <TaskRow key={task.id} task={task} activity={activity} rem={remOf ? remOf(task) : null}
        onArchive={done ? () => void archiveRemTasks([task]) : null} />)}
      {done && group.items.length > shown ? <ShowMore count={Math.min(DONE_PAGE, group.items.length - shown)} onMore={() => setShown(shown + DONE_PAGE)} /> : null}
    </ul> : null}
  </section>;
}

// Archived tasks: finished more than a week ago, or archived by the user, newest first.
// Only the count comes with the task list; the tasks load a page at a time while the
// group is open, and closing it lets them go. [rem] is the Rem picked (null: every Rem).
function ArchivedGroup({ archived, rem, now, remOf = null }) {
  const [open, setOpen] = useState(false);
  const count = archivedTotal(archived.counts, rem);
  const undo = archived.undo;
  useEffect(() => {
    if (!open) return undefined;
    void loadArchivedTasks(rem);
    return () => closeArchivedTasks();
  }, [open, rem]);
  // Undo after Archive all stays for two minutes.
  useEffect(() => {
    if (!undo) return undefined;
    const timer = setTimeout(forgetArchiveUndo, 120000);
    return () => clearTimeout(timer);
  }, [undo]);
  if (!count && !undo) return null;
  const items = open && archived.rem === rem ? archived.items : [];
  const left = Math.max(0, archived.total - items.length);
  return <section className="rem-side-group" aria-label="Archived tasks">
    <div className="rem-side-group-head">
      <button type="button" className="rem-side-group-heading" aria-expanded={open} onClick={() => setOpen(!open)}>
        {open ? <ChevronDown size={12} aria-hidden="true" /> : <ChevronRight size={12} aria-hidden="true" />}
        <span>Archived tasks</span><small>{count}</small>
      </button>
      {undo ? <button type="button" className="rem-side-group-action" title={`Move the ${undo.ids.length === 1 ? "task" : `${undo.ids.length} tasks`} you just archived back to Done`}
        aria-label={`Undo: move ${undo.ids.length} archived ${undo.ids.length === 1 ? "task" : "tasks"} back to Done`} onClick={() => void restoreRemTasks(undo.ids)}>
        <Undo2 size={12} aria-hidden="true" /><span>Undo</span>
      </button> : null}
    </div>
    {open ? <ul>
      {items.map(task => <TaskRow key={task.id} task={task} activity={taskActivity(task, now)} rem={remOf ? remOf(task) : null}
        onRestore={canMoveBackToDone(task, now) ? () => void restoreRemTasks([task.id]) : null} />)}
      {archived.error ? <li role="alert" className="rem-side-hint" data-error="true">{archived.error}</li>
        : archived.loading && !items.length ? <li role="status" className="rem-side-hint">Loading archived tasks…</li>
          : left ? <ShowMore count={Math.min(ARCHIVED_PAGE, left)} busy={archived.loading} onMore={() => void loadArchivedTasks(rem, { more: true })} /> : null}
    </ul> : null}
  </section>;
}

// Start or stop one Rem's self-work, under its name so it's always in view. Off, Start begins
// work now; on, it shows what self-work is doing and stops it, and while self-work waits for
// quiet minutes, Start now skips the wait. A failed poll keeps the last state quietly; only a
// failed click shows its error. [rem] tags it with the Rem's name while every Rem's shows,
// and then its line folds into the button's tooltip to keep the list short.
function SelfWorkToggle({ rem, view, save, tagged = false }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const toggle = selfWorkToggle(view, rem?.name);
  if (!toggle) return null;
  const Icon = toggle.on ? Square : Play;
  const send = async change => {
    setBusy(true);
    try { const saved = await save(change); setError(saved === true ? "" : saved); } finally { setBusy(false); }
  };
  const line = tagged ? null : toggle.detail;
  return <div className="rem-self-work" data-on={toggle.on || undefined} data-mode={toggle.mode} data-rem={rem?.id} data-testid="rem-self-work">
    <button type="button" className="rem-self-work-toggle" disabled={busy} onClick={() => send(toggle.change)}
      title={[toggle.on ? `Turn ${rem?.name || "Rem"}'s self-work off. Work already running finishes.` : `Start ${rem?.name || "Rem"}'s self-work now, without waiting for quiet minutes. It keeps going until you stop it, and the objectives stay as they are.`, tagged ? toggle.detail : ""].filter(Boolean).join("\n")}>
      <Icon size={12} fill="currentColor" aria-hidden="true" />
      <span>{toggle.label}</span>
      {toggle.on ? <small className="rem-self-work-mode">{modeLabel(toggle.mode)}</small> : null}
      {tagged ? <RemBadge rem={rem} /> : null}
    </button>
    {line || toggle.startNow ? <p className="rem-self-work-line" title={line || undefined}>
      {line}
      {toggle.startNow ? <> <button type="button" className="rem-self-work-now" disabled={busy} onClick={() => send(toggle.startNow)}
        title="Start self-work now instead of waiting for quiet minutes">Start now</button></> : null}
    </p> : null}
    {error ? <p role="alert" className="rem-self-work-error">{error}</p> : null}
  </div>;
}

// Why something the user did here was undone: a dismissal or an objectives change the
// backend refused. It stays until closed or replaced.
function SideNotice({ message }) {
  if (!message) return null;
  return <div role="alert" className="rem-side-notice"><span>{message}</span>
    <button type="button" aria-label="Close" title="Close" onClick={dismissSideNotice}><X size={12} aria-hidden="true" /></button>
  </div>;
}

export default function RemHomeSidebar({ active, open, onOpen, projectOptions = [], projectRoot = "" }) {
  const store = useRemHome();
  // Re-render relative times ("in 5 min") without waiting for new server data.
  const now = useMinuteClock(30000);
  useEffect(() => (active ? connectRemHome() : undefined), [active]);
  const added = hasAddedRems(store.rems);
  // The Rem picked at the top of this pane, Rem's chat or its settings pane (one choice for
  // all three): its objectives, self-work and tasks show. None picked shows every Rem's.
  const filter = added && store.rems.some(rem => rem.id === store.remFilter) ? store.remFilter : null;
  const picked = filter ? remById(store.rems, filter) : null;
  const shownIds = picked ? picked.id : store.rems.map(rem => rem.id).join(" ");
  const ids = useMemo(() => shownIds.split(" "), [shownIds]);
  // Each shown Rem's self-work, with its projects, levels of effort and objectives.
  const selfWork = useRemsSelfWork(ids, { active });
  const tasks = useMemo(() => (filter ? store.tasks.filter(task => (task.rem_id || "rem") === filter) : store.tasks), [store.tasks, filter]);
  const groups = useMemo(() => groupTasks(tasks, now), [tasks, now]);
  // How many things each Rem is working on, counted from every Rem's tasks for the pictures.
  const working = useMemo(() => workingCounts(store.tasks, now), [store.tasks, now]);
  // With several Rems, each task and objective carries the name of the Rem responsible.
  const remOf = useCallback(task => remById(store.rems, task.rem_id || "rem", store.remsFormer), [store.rems, store.remsFormer]);
  const reveal = store.groupRequest;
  // Asked for a group that isn't there once the tasks are in, such as Needs you with
  // nothing in it: drop the request so it doesn't scroll later.
  useEffect(() => {
    if (reveal && store.status !== "loading" && !groups.some(group => group.id === reveal.id)) settleRemGroup(reveal.seq);
  }, [reveal, store.status, groups]);
  const tickets = useMemo(() => ({ ...store.archived.tickets, ...store.taskTickets, ...store.chatTickets }), [store.archived.tickets, store.taskTickets, store.chatTickets]);
  // The task sheet opens archived tasks too; one not loaded here it reads by itself.
  const sheetTasks = useMemo(() => (store.archived.items.length ? [...store.tasks, ...store.archived.items] : store.tasks), [store.tasks, store.archived.items]);
  const archivedShown = archivedTotal(store.archived.counts, filter) > 0 || Boolean(store.archived.undo);
  const panel = `rem-side min-h-0 min-w-0 flex-1 flex-col text-ink ${active ? "flex" : "hidden"}`;
  if (store.sheet) {
    return <section id="sidebar-panel-rem" role="tabpanel" aria-labelledby="sidebar-tab-rem" hidden={!active} className={`${panel} rem-side-task`}>
      <SideNotice message={store.sideNotice} />
      <TaskSheet key={store.sheet.mode === "task" ? store.sheet.taskId : "new"} sheet={store.sheet} tasks={sheetTasks} projectOptions={projectOptions} now={now} messages={store.messages} onShowMessage={showRemMessage} active={active} tickets={tickets} rems={store.rems} />
    </section>;
  }
  const who = picked ? picked.name : "Rem";
  return <section id="sidebar-panel-rem" role="tabpanel" aria-labelledby="sidebar-tab-rem" hidden={!active} className={panel}>
    {added ? <RemStrip rems={store.rems} selected={filter} shows="work" className="rem-side-strip" replying={replyingRems(store.conversation, store.rems)} working={working} onSelect={setRemFilter} /> : null}
    <div className="rem-side-heading">
      <button type="button" className="rem-side-home" aria-current={open ? "true" : undefined} onClick={() => onOpen?.()}>
        <span className="rem-side-avatar">{added && !picked ? <RatFaceIcon size={20} /> : <RemPicture rem={picked || remById(store.rems)} size={22} />}</span>
        <strong>{added && !picked ? "All Rems" : who}</strong>
      </button>
      <button type="button" className="rem-side-icon" aria-label="New task" title="New task" onClick={openNewTask}><Plus size={16} /></button>
    </div>
    <div className="rem-self-works" data-count={ids.length}>
      {ids.map(id => <SelfWorkToggle key={id} rem={added ? remById(store.rems, id) : null} tagged={added && !picked} view={selfWork.views[id]} save={change => selfWork.save(id, change)} />)}
    </div>
    <SideNotice message={store.sideNotice} />
    <div className="rem-side-scroll">
      <SideObjectives store={store} picked={picked} added={added} selfWork={selfWork} />
      {store.decisions.items.length ? <RemDecisions decisions={store.decisions} project={projectRoot} /> : null}
      {store.status === "loading" && !store.tasks.length ? <p role="status" className="rem-side-hint">Checking in with Rem…</p>
        : groups.length || archivedShown ? <>
          {groups.map(group => <Group key={group.id} group={group} now={now} reveal={reveal?.id === group.id ? reveal : null} remOf={added ? remOf : null} />)}
          <ArchivedGroup archived={store.archived} rem={filter} now={now} remOf={added ? remOf : null} />
        </>
          : <div className="rem-side-empty">
            <p>{added && !picked ? "Nothing on any Rem’s plate yet." : `Nothing on ${who}’s plate yet.`}</p>
            <p>Ask in the conversation, or add a task that runs on a schedule.</p>
            <button type="button" onClick={openNewTask}><Plus size={14} aria-hidden="true" />New task</button>
          </div>}
    </div>
  </section>;
}

// Objectives by project for the Rem picked, or for every Rem when none is. Rem's own list
// comes from the side pane's store, which shows changes at once and pages; an added Rem's is
// read with its id; every Rem's together is merged from their self-work views, each row tagged
// with its Rem and its changes sent to that Rem.
function SideObjectives({ store, picked, added, selfWork }) {
  const { views, save, refresh } = selfWork;
  const merged = useMemo(() => (added && !picked ? everyRemObjectives(store.rems.map(rem => ({ rem, view: views[rem.id] }))) : null), [added, picked, store.rems, views]);
  if (picked && !picked.default) return <AddedRemObjectives key={picked.id} rem={picked} tasks={store.tasks} badge={picked} onError={tellSidePane} />;
  if (merged) {
    const change = async (next, item) => {
      const rem = item?.rem;
      if (!rem) return null;
      try {
        const answer = await changeObjectivesOf(rem.id, next, views[rem.id]?.objectives?.revision ?? 0);
        void refresh();
        return answer ?? true;
      } catch (failure) {
        tellSidePane(`Couldn't change ${rem.name}'s objectives: ${failure.message}`);
        return null;
      }
    };
    return <RemObjectives everyone objectives={merged.objectives} projects={merged.projects} tasks={store.tasks} onChange={change} />;
  }
  if (store.status !== "ready" && !store.objectives.items.length) return null;
  const view = views.rem;
  return <RemObjectives objectives={store.objectives} tasks={store.tasks} projects={view?.projects} badge={added ? remById(store.rems, "rem") : null}
    onEffort={async (root, percent) => {
      const saved = await save("rem", { project_effort: { [root]: percent }, expected_revision: view?.settings?.revision });
      if (saved !== true) tellSidePane("Couldn't change the level of effort: the self-work settings changed meanwhile or the computer refused it. Check it and try again.");
    }} />;
}
