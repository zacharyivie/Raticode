import { useEffect, useRef, useState } from "react";
import { relativeWhen } from "../lib/remHome.js";
import { loadSelfWorkReportMessage, openRemThread, showRemMessage } from "../lib/remHomeStore.js";
import { threadsLine } from "../lib/remObjectives.js";
import { ALLOWANCE_MODES, activityLine, allowanceMode, allowancePaceLine, autoApproveHint, dailyAllowanceLine, hasAllowanceModes, paceRateWarning, autoApproveWarning, autoPullHint, hasRetryBlocked, retryBlockedHint, boardOn, cancelSelfWorkWindow, cappedThreads, hasAutoApprove, modeLabel, participantFor, remProjectChoices, savedSwitchNote, saveSelfWorkStop, selfWorkAccountChange, selfWorkAccountRows, selfWorkLimitsLine, selfWorkLine, selfWorkStop, selfWorkWindows, lastStopLine, stopJudgmentLine, stopPayload, useSelfWorkSettings, windowDetail } from "../lib/remKanban.js";
import { NumberControl, SwitchControl } from "./SettingControls.jsx";
import { SettingsGroup } from "./SettingsGroup.jsx";
import SettingsSkeleton from "./SettingsSkeleton.jsx";
import { useRovingChoice } from "../lib/useRovingChoice.js";
import "./Kanban.css";

// One Rem's self-work in its settings pane (the Rem plugin's right pane): two folding groups.
// Self-work holds its switch (in the header, so turning it on needs no unfolding), thread
// limit, backlog pulling, retrying blocked tasks, accounts, limits and when to stop; Projects holds the projects the
// Rem works in on its own, with each one's level of effort and threads. Their objectives are
// in the side pane. They live in Rem's backend, so they apply on every device and don't need
// the Kanban board. They show from the last answer at once, without the board's tickets,
// and each change shows before the backend answers (useSelfWorkSettings). [remId] and [name]
// pick the Rem: the default Rem's are the plain routes, an added Rem's carry its id.
export default function SelfWorkSettings({ remId = "rem", name = "Rem", chatEnabled = true }) {
  const { board, selfWork: view, error, save, setProject, act, refresh } = useSelfWorkSettings(remId);
  if (!view) {
    const waiting = error ? <p role="alert" className="text-xs text-red-600">{error}</p> : <SettingsSkeleton label="Loading…" rows={2} />;
    return <>
      <SettingsGroup id={`self-work-${remId}`} title="Self-work" sectionId="settings-self-work">{waiting}</SettingsGroup>
      <SettingsGroup id={`projects-${remId}`} title="Projects" sectionId="settings-rem-projects">{waiting}</SettingsGroup>
    </>;
  }
  const { settings, state, limits } = view;
  const tickets = boardOn(view);
  const capped = cappedThreads(view);
  const rem = participantFor(board, remId);
  const choices = remProjectChoices(board, remId);
  const windows = selfWorkWindows(view);
  const switchNote = savedSwitchNote(view);
  const shares = new Map((view.projects || []).map(row => [row.root, row]));
  const header = <div className="flex items-center gap-2">
    <span className="kb-mode text-xs" data-mode={state.mode}>{modeLabel(state.mode)}</span>
    <SwitchControl label="Self-work" checked={settings.enabled} onChange={value => save({ enabled: value })} />
  </div>;
  return <>
    <SettingsGroup id={`self-work-${remId}`} title="Self-work" defaultOpen summary={<span data-testid="self-work-line">{selfWorkLine(view) || `Works on its own after ${settings.idle_minutes} quiet minutes`}</span>}
      trailing={header} sectionId="settings-self-work" testId="self-work-settings">
      <div className="space-y-3">
        {error ? <p role="alert" className="text-xs text-red-600">{error}</p> : null}
        <div className="min-w-0">
          <p className="text-xs font-medium text-ink">Work on my own after {settings.idle_minutes} quiet minutes</p>
          <p className="text-[11px] text-muted">{tickets ? `${name} works through its To do tickets first, then the backlog or research, within its projects.` : `The Kanban board is off, so ${name} leaves tickets alone. It researches its projects and posts the ideas in Rem's chat.`}</p>
          <p className="text-[11px] text-muted" data-testid="self-work-priority-hint">Work you ask for goes first: self-work pauses to make room and picks up again later. You can also tell {name} &ldquo;turn on self-work&rdquo;, &ldquo;stop self-work&rdquo;{windows ? <> or &ldquo;self-work from 11 PM to 7 AM&rdquo;</> : null}.</p>
          {switchNote ? <p className="text-[11px] text-ink" data-testid="self-work-switch-note">{switchNote}</p> : null}
        </div>
        {windows ? <SelfWorkWindows windows={windows} chatEnabled={chatEnabled} onCancel={id => act(query => cancelSelfWorkWindow(id, query))} /> : null}
        {selfWorkStop(view) ? <SelfWorkStop key={remId} stop={selfWorkStop(view)} on={settings.enabled} refresh={refresh}
          send={(change, onError) => act(query => saveSelfWorkStop(change, query), onError)} /> : null}
        <div className="grid grid-cols-[1fr_5rem] items-start gap-x-3 gap-y-1">
          <div className="min-w-0">
            <p className="text-xs font-medium text-ink">Max threads</p>
            <p className="text-[11px] text-muted">{capped ? `Limited to ${capped} by the Worker limit in Settings › Computers.` : `How many tasks ${name} keeps going at once while you're away. Each computer's worker limit still caps all Rems together.`}</p>
          </div>
          <NumberControl wholeNumber label="Max threads" value={settings.max_threads} min={limits.max_threads_min} max={limits.max_threads_max}
            onCommit={value => { if (value !== settings.max_threads) save({ max_threads: value }); }} />
        </div>
        <div className="flex items-start gap-3">
          <div className="min-w-0 flex-1">
            <p className="text-xs font-medium text-ink">Pull backlog tickets when threads are free</p>
            <p className="text-[11px] text-muted" data-testid="self-work-auto-pull-hint">{autoPullHint(view)}</p>
          </div>
          <SwitchControl label="Pull backlog tickets" checked={settings.auto_pull_backlog} disabled={!tickets} onChange={value => save({ auto_pull_backlog: value })} />
        </div>
        {hasRetryBlocked(view) ? <div className="flex items-start gap-3" data-testid="self-work-retry-blocked">
          <div className="min-w-0 flex-1">
            <p className="text-xs font-medium text-ink">Retry blocked tasks</p>
            <p className="text-[11px] text-muted" data-testid="self-work-retry-blocked-hint">{retryBlockedHint(view, name)}</p>
          </div>
          <SwitchControl label="Retry blocked tasks" checked={settings.retry_blocked} onChange={value => save({ retry_blocked: value })} />
        </div> : null}
        {hasAutoApprove(view) ? <AutoApprove view={view} name={name} disabled={!tickets} save={save} /> : null}
        <SelfWorkAccounts view={view} save={save} />
        {"session_token_limit" in settings ? <SelfWorkLimits settings={settings} limits={limits} reason={state.limit_reason} today={state.daily_allowance} paced={state.allowance_pace} save={save} /> : null}
        {state.activity?.length ? <ul className="kb-activity text-xs" aria-label="Now working on">{state.activity.map(item => <li key={item.thread_id || activityLine(item)}>
          {item.thread_id ? <button type="button" onClick={() => openRemThread(item.thread_id)}>{activityLine(item)}</button> : <span>{activityLine(item)}</span>}
        </li>)}</ul> : null}
        {tickets && state.outside_projects ? <p className="text-[11px] text-muted">{state.outside_projects} {state.outside_projects === 1 ? "ticket is" : "tickets are"} outside {name}&rsquo;s projects.</p> : null}
        {tickets && state.proposals_waiting ? <p className="text-[11px] text-muted">{state.proposals_waiting} {state.proposals_waiting === 1 ? "idea waits" : "ideas wait"} for your approval on the board.</p> : null}
      </div>
    </SettingsGroup>
    <SettingsGroup id={`projects-${remId}`} title="Projects" defaultOpen summary={projectsLine(choices, name)} sectionId="settings-rem-projects" testId="rem-projects-settings">
      <div className="space-y-3">
        {rem ? <fieldset className="space-y-1" data-testid="self-work-projects">
          <legend className="text-xs font-medium text-ink">{name}&rsquo;s projects</legend>
          <p className="text-[11px] text-muted">{name} works on its own only in these. Work you ask for isn&rsquo;t limited. Each project&rsquo;s objectives and level of effort are in the side pane.</p>
          {choices.length ? choices.map(choice => <label key={choice.root} className="flex items-center gap-2 text-xs text-ink" title={choice.root}>
            <input type="checkbox" checked={choice.checked} disabled={!choice.checked && !choice.assignable}
              onChange={event => setProject(choice.root, event.target.checked)} />
            <span className="min-w-0 truncate">{choice.name}</span>
            {choice.checked && shares.get(choice.root) ? <span className="ml-auto shrink-0 text-[11px] text-muted" data-testid="self-work-project-share">{shares.get(choice.root).effort_percent}% · {threadsLine(shares.get(choice.root))}</span> : null}
            {choice.unavailable ? <span className="text-[11px] text-amber-700">Not available right now</span> : null}
          </label>) : <p className="text-[11px] text-muted">Open a project in Raticode to choose it here.</p>}
        </fieldset> : null}
      </div>
    </SettingsGroup>
  </>;
}

// The Projects group's folded line: the Rem's projects by name.
function projectsLine(choices, name = "Rem") {
  const names = choices.filter(choice => choice.checked).map(choice => choice.name);
  if (!names.length) return `${name} works on its own in no project yet`;
  return `${name}’s projects: ${names.join(", ")}`;
}

// Approve its own backlog tickets: off by default and only ever turned on here, by the user,
// after reading what it allows. Turning it off needs no confirmation.
function AutoApprove({ view, name = "Rem", disabled, save }) {
  const on = view.settings.auto_approve_proposals;
  const [asking, setAsking] = useState(false);
  const confirm = useRef(null);
  useEffect(() => { if (asking) confirm.current?.focus(); }, [asking]);
  useEffect(() => { if (on) setAsking(false); }, [on]);
  return <div className="space-y-2" data-testid="self-work-auto-approve">
    <div className="flex items-start gap-3">
      <div className="min-w-0 flex-1">
        <p className="text-xs font-medium text-ink">Approve its own backlog tickets</p>
        <p className="text-[11px] text-muted" data-testid="self-work-auto-approve-hint">{autoApproveHint(view)}</p>
      </div>
      <SwitchControl label="Approve its own backlog tickets" checked={on || asking} disabled={disabled}
        onChange={value => { if (value) setAsking(true); else if (asking) setAsking(false); else save({ auto_approve_proposals: false }); }} />
    </div>
    {asking ? <div role="group" aria-label="Confirm auto-approval" className="space-y-2 rounded-md border border-amber-300 bg-amber-50 p-2 text-[11px] text-ink" data-testid="self-work-auto-approve-confirm">
      <p className="font-medium">Let {name} approve tickets it proposes?</p>
      <ul className="list-disc space-y-1 pl-4">{autoApproveWarning(view).map(line => <li key={line}>{line}</li>)}</ul>
      <div className="flex gap-2">
        <button ref={confirm} type="button" className="h-7 rounded-md border border-brand-solid bg-brand-solid px-2 text-[11px] font-semibold text-on-brand outline-none transition hover:opacity-90 focus-visible:ring-2 focus-visible:ring-brand/40" onClick={() => { setAsking(false); save({ auto_approve_proposals: true, confirm_auto_approve: true }); }}>Turn on</button>
        <button type="button" className="h-7 rounded-md border border-line bg-white px-2 text-[11px] font-semibold text-ink outline-none transition hover:bg-slate-50 focus-visible:ring-2 focus-visible:ring-brand/40" onClick={() => setAsking(false)}>Keep asking me</button>
      </div>
    </div> : null}
  </div>;
}

// Which account the runs self-work starts use, per provider with accounts. Chat, threads and
// tasks you create keep following Rem's setting in Settings > Rem > Accounts.
function SelfWorkAccounts({ view, save }) {
  const rows = selfWorkAccountRows(view);
  if (!rows.length) return null;
  return <fieldset className="space-y-2" data-testid="self-work-accounts">
    <legend className="text-xs font-medium text-ink">Accounts</legend>
    <p className="text-[11px] text-muted">The account self-work runs on. A task with its own account keeps it. Chat, threads and tasks you create use Rem&rsquo;s setting.</p>
    {rows.map(row => <div key={row.provider} className="flex items-center gap-3">
      <label htmlFor={`self-work-account-${row.provider}`} className="min-w-0 flex-1 text-xs text-ink">{row.label}</label>
      <select id={`self-work-account-${row.provider}`} data-provider={row.provider}
        className="h-8 w-48 shrink-0 rounded-md border border-line bg-white px-2 text-xs text-ink outline-none transition focus:border-brand"
        value={row.choice} onChange={event => { if (event.target.value !== row.choice) save(selfWorkAccountChange(row.provider, event.target.value)); }}>
        {row.options.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
      </select>
    </div>)}
  </fieldset>;
}

// When self-work stops: the user's condition ("done when") and a latest time, Rem's last
// check of the condition, and Edit and Clear. Rem judges the condition after each self-work
// task finishes; the time stops self-work whatever the condition says.
function SelfWorkStop({ stop, on, send, refresh }) {
  const [base, setBase] = useState(null);
  const [saving, setSaving] = useState(false);
  const [failure, setFailure] = useState("");
  const [condition, setCondition] = useState("");
  const [time, setTime] = useState("");
  const [day, setDay] = useState("");
  const keepTime = Boolean(base?.active && base.no_later_than);
  const changed = base && base.revision !== stop.revision;
  const open = () => { setCondition(stop.active ? stop.condition : ""); setTime(""); setDay(""); setFailure(""); setBase(stop); };
  const update = () => {
    if (condition.trim() === (base.active ? base.condition : "")) setCondition(stop.active ? stop.condition : "");
    setBase(stop);
    setFailure("");
  };
  const save = async event => {
    event.preventDefault();
    if (saving || changed) return;
    setSaving(true);
    setFailure("");
    if (await send(stopPayload(base, { condition, time, day, keepTime }), setFailure)) setBase(null);
    else void refresh();
    setSaving(false);
  };
  const last = lastStopLine(stop.last);
  if (!base && !stop.active && !on && !last) return null;
  return <div className="space-y-2" data-testid="self-work-stop">
    <p className="text-xs font-medium text-ink">When to stop</p>
    {changed ? <div role="status" className="space-y-1 border-l-2 border-brand-solid pl-2 text-xs text-ink" data-testid="self-work-stop-changes">
      <p className="font-semibold">The saved stop changed</p>
      <p className="[overflow-wrap:anywhere]">{stop.active ? stop.label : "No stop is set."}</p>
      <p className="text-[11px] text-muted">Update your draft to keep your edits and use the new values for untouched fields.</p>
      <button type="button" className="ui-button ui-button--sm" disabled={saving} onClick={update} data-testid="self-work-stop-update">Update draft</button>
    </div> : stop.active ? <div>
      <p className="text-xs text-ink [overflow-wrap:anywhere]" data-testid="self-work-stop-label">{stop.label}</p>
      {stopJudgmentLine(stop) ? <p className="text-[11px] text-muted" role="status" data-testid="self-work-stop-judgment">{stopJudgmentLine(stop)}</p> : null}
    </div> : <>
      {last ? <p className="text-[11px] text-muted" data-testid="self-work-last-stop">{last}</p> : null}
      {on ? <p className="text-[11px] text-muted">Stop self-work when something is done, or by a time at the latest. You can also tell Rem &ldquo;stop when REM-12 is done, but no later than midnight&rdquo;.</p> : null}
    </>}
    {base ? <form className="space-y-2" onSubmit={save} aria-label="When to stop self-work">
      <fieldset className="min-w-0 space-y-2" disabled={saving}>
        <label className="block text-[11px] text-muted">Stop when
          <textarea className="mt-1 w-full rounded border border-line bg-transparent p-1 text-xs text-ink" rows={2} maxLength={500} value={condition}
            placeholder="REM-205 to REM-212 are done" onChange={event => setCondition(event.target.value)} data-testid="self-work-stop-condition" />
        </label>
        <div className="flex flex-wrap items-end gap-2">
          <label className="text-[11px] text-muted">No later than
            <input type="time" className="ml-1 h-8 rounded-md border border-line bg-transparent px-1 text-xs text-ink" value={time}
              onChange={event => setTime(event.target.value)} data-testid="self-work-stop-time" />
          </label>
          <select className="rounded border border-line bg-transparent px-1 text-xs text-ink" aria-label="Which day" value={day}
            onChange={event => setDay(event.target.value)} data-testid="self-work-stop-day">
            <option value="">Next time it comes round</option>
            <option value="today">Today</option>
            <option value="tomorrow">Tomorrow</option>
          </select>
        </div>
        {keepTime && !time ? <p className="text-[11px] text-muted">This draft keeps {base.no_later_than_label}.</p> : null}
        {failure ? <p className="text-xs text-danger" role="alert" data-testid="self-work-stop-error">{failure}</p> : null}
        <div className="flex gap-2">
          <button type="submit" className="ui-button ui-button--sm ui-button--primary" disabled={changed || (!condition.trim() && !time && !keepTime)} data-testid="self-work-stop-save">{saving ? "Saving…" : "Save"}</button>
          <button type="button" className="ui-button ui-button--sm" onClick={() => setBase(null)}>Cancel</button>
        </div>
      </fieldset>
    </form> : <div className="flex gap-2">
      {stop.active || on ? <button type="button" className="kb-open text-[11px]" onClick={open} data-testid="self-work-stop-edit">{stop.active ? "Edit" : "Set when to stop"}</button> : null}
      {stop.active ? <button type="button" className="kb-open text-[11px]" title="Self-work runs until you turn it off or its window ends"
        onClick={() => send({ clear: "both", expected_revision: stop.revision })} data-testid="self-work-stop-clear">Clear</button> : null}
    </div>}
  </div>;
}

// Timed self-work: the window running now and the ones coming up, each with a button that
// ends or drops it, then what the last period did. Rem sets windows from the user's words.
function SelfWorkWindows({ windows, chatEnabled, onCancel }) {
  const { active, upcoming, last } = windows;
  if (!active && !upcoming.length && !last) return null;
  const row = (item, current) => <li key={item.id} className="flex items-start gap-2" data-window={current ? "active" : "upcoming"}>
    <div className="min-w-0 flex-1">
      <p className="text-xs text-ink">{current ? <span className="font-medium">Now: </span> : null}{item.label}</p>
      {windowDetail(item) ? <p className="text-[11px] text-muted">{windowDetail(item)}</p> : null}
    </div>
    <button type="button" className="kb-open shrink-0 text-[11px]" title={current ? "Self-work stops now and Rem posts what it did" : "Drop this window"} onClick={() => onCancel(item.id)}>{current ? "End now" : "Cancel"}</button>
  </li>;
  return <div className="space-y-2" data-testid="self-work-windows">
    {active || upcoming.length ? <ul className="space-y-2" aria-label="Self-work windows">
      {active ? row(active, true) : null}
      {upcoming.map(item => row(item, false))}
    </ul> : null}
    {last ? <LastSelfWorkPeriod key={last.message_id} last={last} chatEnabled={chatEnabled} /> : null}
  </div>;
}

function LastSelfWorkPeriod({ last, chatEnabled }) {
  const ended = relativeWhen(last.ended_at, new Date(), { past: true });
  const id = last.message_id?.trim();
  const [status, setStatus] = useState("");
  useEffect(() => {
    if (status !== "opening") return;
    let current = true;
    void loadSelfWorkReportMessage(id).then(loaded => {
      if (!current) return;
      setStatus(loaded ? "" : "unavailable");
      if (loaded) showRemMessage(id, { reveal: true });
    });
    return () => { current = false; };
  }, [status, id]);
  return <div data-testid="self-work-last-period">
    <div className="flex flex-wrap items-center justify-between gap-x-2 gap-y-1">
      <p className="text-xs font-medium text-ink">Last self-work period</p>
      {id && chatEnabled ? <button type="button" className="py-1 text-xs font-medium text-brand underline-offset-2 hover:underline"
        onClick={() => setStatus("opening")} disabled={status === "opening"}>{status === "opening" ? "Opening…" : "Open report"}</button> : null}
    </div>
    <p className="text-[11px] text-muted">{ended ? <span>Ended {ended} · </span> : null}{last.summary}</p>
    {id && !chatEnabled ? <p className="text-[11px] text-muted">Turn on the Rem plugin to open the report in chat.</p> : null}
    {status === "unavailable" ? <p role="status" className="text-xs text-ink">This report is unavailable in Rem’s chat.</p> : null}
  </div>;
}

// Limits on what self-work spends: tokens per session and per day, and how full a provider's
// rate-limit window may be. Past one, Rem starts nothing new; work already running finishes.
function SelfWorkLimits({ settings, limits, reason, today, paced, save }) {
  const tokenMax = limits.token_limit_max || 1e12;
  const row = (key, label, hint, max, suffix, min = 0) => <div className="grid grid-cols-[1fr_7rem] items-start gap-x-3 gap-y-1" key={key}>
    <div className="min-w-0">
      <p className="text-xs font-medium text-ink">{label}</p>
      <p className="text-[11px] text-muted">{hint}</p>
    </div>
    <NumberControl wholeNumber label={label} value={settings[key]} min={min} max={max} suffix={suffix}
      onCommit={value => { if (value !== settings[key]) save({ [key]: value }); }} />
  </div>;
  return <fieldset className="space-y-2" data-testid="self-work-limits">
    <legend className="text-xs font-medium text-ink">Limits</legend>
    <p className="text-[11px] text-muted" data-testid="self-work-limits-line">{selfWorkLimitsLine(settings)}</p>
    {reason ? <p role="status" className="text-[11px] text-amber-700" data-testid="self-work-limit-reason">{reason}</p> : null}
    {row("session_token_limit", "Tokens per session", "From when self-work starts until you\u2019re back. 0 means no limit.", tokenMax, "")}
    {row("daily_token_limit", "Tokens per day", "Self-work's tokens since midnight on this computer. 0 means no limit.", tokenMax, "")}
    {row("rate_limit_percent", "Rate limit use", "Stops when a stored rate-limit window of the account self-work would run on is this full. 0 means no limit.", limits.rate_limit_percent_max || 100, "%")}
    {hasAllowanceModes(settings) ? <AllowanceUse settings={settings} limits={limits} today={today} paced={paced} row={row} save={save} /> : "daily_allowance_percent" in settings ? <>
      {row("daily_allowance_percent", "Weekly allowance per day", "How much of a weekly allowance self-work may use each day, from midnight, counted for each account it runs on. 0 means no cap.", limits.daily_allowance_percent_max || 100, "%")}
      {dailyAllowanceLine(today) ? <p role="status" className={`text-[11px] ${today?.cap_percent && !today?.available ? "text-amber-700" : "text-muted"}`} data-testid="self-work-daily-allowance">{dailyAllowanceLine(today)}</p> : null}
      {settings.daily_allowance_percent ? <p className="text-[11px] text-muted">Providers report one percent for a whole account, so this counts how much it rose while self-work was running on it. Your own use of the same account at the same time counts too.</p> : null}
    </> : null}
    <p className="text-[11px] text-muted">Token limits count what providers report. Calls a provider doesn&rsquo;t report don&rsquo;t count toward them.</p>
  </fieldset>;
}

const ALLOWANCE_MODE_KEYS = ALLOWANCE_MODES.map(([value]) => value);

// Allowance use: Off, Daily cap or Pace to reset. One choice, because a daily cap under a pace
// line would hold self-work below the line every day.
function AllowanceUse({ settings, limits, today, paced, row, save }) {
  const mode = allowanceMode(settings);
  const allowanceUse = useRovingChoice({ keys: ALLOWANCE_MODE_KEYS, selected: mode, onSelect: value => save({ allowance_mode: value }) });
  const status = mode === "pace" ? allowancePaceLine(paced) : dailyAllowanceLine(today);
  const holding = mode === "pace" ? Boolean(paced?.starts === 0) : Boolean(today?.cap_percent && !today?.available);
  const warning = paceRateWarning(settings);
  return <div className="space-y-2" data-testid="self-work-allowance-use">
    <div className="flex items-start gap-3">
      <div className="min-w-0 flex-1">
        <p className="text-xs font-medium text-ink">Allowance use</p>
        <p className="text-[11px] text-muted">{mode === "pace"
          ? "Starts new work only while the account is under a line that reaches the aim shortly before its weekly reset, and under its 5-hour window's own line when it has one. Running work and your own work are never held."
          : mode === "daily" ? "Caps how much of a weekly allowance self-work may use each day."
            : "Self-work uses the allowance whenever threads are free."}</p>
      </div>
      <div role="radiogroup" aria-label="Allowance use" className="inline-flex shrink-0 overflow-hidden rounded-md border border-line">
        {ALLOWANCE_MODES.map(([value, label]) => <button key={value} type="button" role="radio" aria-checked={mode === value} data-mode={value}
          className={`h-7 px-2 text-[11px] font-medium outline-none transition focus-visible:ring-2 focus-visible:ring-brand/40 ${mode === value ? "bg-brand-solid text-on-brand" : "bg-white text-muted hover:text-ink"}`}
          onClick={() => { if (value !== mode) save({ allowance_mode: value }); }} {...allowanceUse(value)}>{label}</button>)}
      </div>
    </div>
    {mode === "daily" ? row("daily_allowance_percent", "Weekly allowance per day", "How much of a weekly allowance self-work may use each day, from midnight, counted for each account it runs on.", limits.daily_allowance_percent_max || 100, "%", 1) : null}
    {mode === "pace" ? <>
      {row("pace_aim_percent", "Aim by reset", "How much of the allowance to have used when it resets. The rest is left for you.", limits.pace_aim_percent_max || 100, "%", limits.pace_aim_percent_min || 1)}
      {row("pace_lead_hours", "Finish before reset", "Reach the aim this many hours before the reset, so work started late spends the new week.", limits.pace_lead_hours_max || 24, "h")}
    </> : null}
    {status ? <p role="status" className={`text-[11px] ${holding ? "text-amber-700" : "text-muted"}`} data-testid={mode === "pace" ? "self-work-allowance-pace" : "self-work-daily-allowance"}>{status}</p> : null}
    {warning ? <p className="text-[11px] text-amber-700" data-testid="self-work-pace-rate-warning">{warning}</p> : null}
    {mode === "daily" ? <p className="text-[11px] text-muted">Providers report one percent for a whole account, so this counts how much it rose while self-work was running on it. Your own use of the same account at the same time counts too.</p> : null}
    {mode === "pace" ? <p className="text-[11px] text-muted">Reads only the percent and reset time the provider reports, for each account self-work runs on. Your own use counts too: self-work simply waits longer.</p> : null}
  </div>;
}
