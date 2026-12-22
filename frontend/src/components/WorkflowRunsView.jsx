import { useCallback, useEffect, useRef, useState } from "react";
import { RefreshCw, X } from "lucide-react";
import { RunErrorReason, RunStatus } from "./RunSummary.jsx";
import AskRemButton from "./AskRemButton.jsx";
import { runCanAskRem } from "../lib/askRemAboutFailure.js";
import { STATUS_FILTERS, TIME_RANGES, fetchAllWorkflowRuns, formatDuration, sinceLabel, startedByLabel, usageCells } from "../lib/allWorkflowRuns.js";
import { usageLimitWaitText } from "../lib/workflowRuns.js";
import { dateTime, timeAgo } from "../lib/timeText.js";
import { switchedProvider } from "../lib/providerFallback.js";
import { startPolling } from "../lib/refresh.js";
import { START_AT_LOGIN_HINT, budgetSummary, needsYouHeading, needsYouItems, parseDailyLimit, pauseSummary, schedulerSummary, triggersApi } from "../lib/rattishTriggers.js";

const PAGE = 200;
// The most runs the backend returns in one list.
const MAX_SHOWN = 1000;
const SELECT = "rounded-md border border-line bg-surface px-2 py-1 text-xs text-ink";

// Triggers that are on but don't start, each with why and Open, which shows it in the
// workflow's settings. Empty while every trigger is paused.
function TriggersNeedingYou({ items, onOpen }) {
  if (!items.length) return null;
  return <section aria-label="Triggers that aren't starting" className="min-w-0 space-y-1 text-[11px] leading-4" data-testid="triggers-needing-you">
    <h2 className="font-semibold text-amber-700 dark:text-amber-300">{needsYouHeading(items.length)}</h2>
    <ul className="max-h-40 min-w-0 space-y-1 overflow-y-auto">
      {items.map(item => <li key={item.triggerId} className="flex min-w-0 items-start gap-2 rounded-md border border-amber-500/40 bg-amber-500/5 px-2 py-1">
        <div className="min-w-0 flex-1">
          <p className="truncate"><span className="font-medium text-ink">{item.workflowName}</span><span className="text-muted"> · {item.trigger}</span></p>
          <p className="text-muted" title={item.since ? `Since ${dateTime(item.since, { weekday: true })}` : undefined}>{item.text}</p>
        </div>
        {onOpen ? <button type="button" aria-label={`Open ${item.trigger} on ${item.workflowName}`} className="shrink-0 rounded-md border border-line px-2 py-0.5 font-medium text-ink hover:bg-slate-100 focus-visible:outline dark:hover:bg-zinc-800" onClick={() => onOpen(item)}>Open</button> : null}
      </li>)}
    </ul>
  </section>;
}

// A small on/off switch drawn over a visually hidden checkbox. `onClass` colours the
// track while it is on.
function Switch({ label, describedBy, checked, disabled, onClass, onChange }) {
  return <label className="flex shrink-0 cursor-pointer items-center gap-2 text-xs font-medium text-ink">
    <input type="checkbox" role="switch" aria-label={label} aria-describedby={describedBy} className="peer sr-only" checked={checked} disabled={disabled} onChange={event => onChange(event.target.checked)} />
    <span aria-hidden="true" className={`relative h-[18px] w-8 shrink-0 rounded-full border transition-[background-color,border-color] duration-150 peer-focus-visible:ring-2 peer-focus-visible:ring-brand/40 peer-disabled:opacity-50 ${checked ? onClass : "border-line bg-slate-100"}`}>
      <span className={`absolute left-0.5 top-0.5 h-3.5 w-3.5 rounded-full bg-white shadow-sm transition-transform duration-150 ease-out motion-reduce:transition-none ${checked ? "translate-x-3.5" : "translate-x-0"}`} />
    </span>
    {label}
  </label>;
}

// Whether Raticode or the background scheduler is running triggers. The pause has its
// own line above, so this one always says who runs them.
function SchedulerLine({ scheduler }) {
  const summary = schedulerSummary({ ...scheduler, paused: false });
  return <p className={`flex min-w-0 items-start gap-1.5 text-[11px] leading-4 ${summary.running ? "text-muted" : "text-amber-700 dark:text-amber-300"}`} data-testid="trigger-scheduler">
    <span aria-hidden="true" className={`mt-[5px] h-1.5 w-1.5 shrink-0 rounded-full ${summary.running ? "bg-emerald-500" : "bg-amber-500"}`} />
    <span className="min-w-0">{summary.text}</span>
  </p>;
}

// Start at login, the same switch each workflow's Triggers section has. A refusal, such
// as a data folder path Windows can't use, shows under it.
function StartAtLoginSwitch({ login, setLogin, api }) {
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const toggle = async (next) => {
    setSaving(true); setError("");
    try { setLogin((await api.setStartAtLogin(next)).login); } catch (saveError) { setError(saveError instanceof Error ? saveError.message : "Unable to change Start at login"); }
    finally { setSaving(false); }
  };
  return <div className="min-w-0 space-y-0.5" data-testid="trigger-start-at-login">
    <div className="flex min-w-0 items-start gap-2">
      <Switch label="Start at login" describedBy="trigger-login-hint" checked={Boolean(login?.enabled)} disabled={!login || saving} onClass="border-brand-solid bg-brand-solid" onChange={next => void toggle(next)} />
      <span id="trigger-login-hint" className="min-w-0 text-[11px] leading-4 text-muted">{START_AT_LOGIN_HINT}</span>
    </div>
    {error ? <p role="alert" className="text-[11px] leading-4 text-red-700 dark:text-red-300">{error}</p> : null}
  </div>;
}

// One switch over every trigger on this computer. Pausing keeps each trigger's own
// on/off setting, so turning it off again brings back exactly the ones that were on.
// Beside it: who runs triggers, Start at login and the computer-wide daily limit.
function TriggerPauseSwitch({ api = triggersApi, poll = startPolling, onOpenTrigger }) {
  const [state, setState] = useState(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const load = useCallback(async () => {
    try { setState(await api.pauseState()); } catch (loadError) { setError(loadError instanceof Error ? loadError.message : "Unable to load triggers"); }
  }, [api]);
  useEffect(() => { void load(); }, [load]);
  useEffect(() => poll(load, { interval: 15000, label: "trigger pause" }), [poll, load]);
  const paused = Boolean(state?.pause?.paused);
  const toggle = async (next) => {
    setSaving(true); setError("");
    try { setState(await api.setPaused(next)); } catch (saveError) { setError(saveError instanceof Error ? saveError.message : "Unable to change triggers"); }
    finally { setSaving(false); }
  };
  return <div className="flex min-w-0 max-w-md flex-col gap-1">
    <div className="flex min-w-0 items-start gap-2" data-testid="trigger-pause">
      <Switch label="Pause all triggers" describedBy="trigger-pause-summary" checked={paused} disabled={!state || saving} onClass="border-amber-500 bg-amber-500" onChange={next => void toggle(next)} />
      <span id="trigger-pause-summary" role={error ? "alert" : "status"} className={`min-w-0 text-[11px] leading-4 ${error ? "text-red-700 dark:text-red-300" : paused ? "text-amber-700 dark:text-amber-300" : "text-muted"}`}>{error || pauseSummary(state)}</span>
    </div>
    {state ? <SchedulerLine scheduler={state.scheduler} /> : null}
    {state && api.setStartAtLogin ? <StartAtLoginSwitch api={api} login={state.login} setLogin={login => setState(current => (current ? { ...current, login } : current))} /> : null}
    {state && api.setBudget ? <TriggerDailyLimit dailyBudget={state.dailyBudget} save={async (budget) => {
      const saved = await api.setBudget(budget);
      setState(await api.pauseState());
      return saved;
    }} /> : null}
    <TriggersNeedingYou items={needsYouItems(state)} onOpen={onOpenTrigger} />
  </div>;
}

const LIMIT_INPUT = "h-7 w-24 rounded-md border border-line bg-surface px-2 text-xs text-ink";

// The optional limit over every triggered run on this computer, next to Pause all
// triggers. Typed values stay as typed until Save.
function TriggerDailyLimit({ dailyBudget, save }) {
  const [editing, setEditing] = useState(null);
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const [warnings, setWarnings] = useState([]);
  const budget = dailyBudget?.budget ?? {};
  const reached = Boolean(dailyBudget?.today?.reached);
  const open = () => {
    setError("");
    setEditing({ cost: budget.maxCostUsd == null ? "" : String(budget.maxCostUsd), tokens: budget.maxTokens == null ? "" : String(budget.maxTokens) });
  };
  const submit = async (next) => {
    setSaving(true); setError("");
    try {
      const saved = await save(next ?? { maxCostUsd: parseDailyLimit(editing.cost, "cost"), maxTokens: parseDailyLimit(editing.tokens, "token", { whole: true }) });
      setWarnings(saved?.warnings ?? []);
      setEditing(null);
    } catch (saveError) {
      setError(saveError instanceof Error ? saveError.message : "Unable to save the daily limit");
    } finally { setSaving(false); }
  };
  if (!editing) {
    return <div className="min-w-0 space-y-1 text-[11px] leading-4" data-testid="trigger-daily-limit-all">
      <div className="flex min-w-0 items-start gap-2">
        <span className={`min-w-0 ${reached ? "text-amber-700 dark:text-amber-300" : "text-muted"}`} role="status">{budgetSummary(dailyBudget)}</span>
        <button type="button" className="shrink-0 font-medium text-brand hover:underline focus-visible:outline" onClick={open}>{dailyBudget?.today ? "Change" : "Set daily limit"}</button>
      </div>
      {warnings.map(warning => <p key={warning} className="text-amber-700 dark:text-amber-300">{warning}</p>)}
    </div>;
  }
  return <form className="flex flex-wrap items-center gap-2 text-[11px]" data-testid="trigger-daily-limit-all" onSubmit={event => { event.preventDefault(); void submit(); }}>
    <label className="flex items-center gap-1 text-muted">Daily cost (USD)
      <input aria-label="Daily cost limit for all triggers" className={LIMIT_INPUT} inputMode="decimal" placeholder="No limit" value={editing.cost} onChange={event => setEditing(current => ({ ...current, cost: event.target.value }))} />
    </label>
    <label className="flex items-center gap-1 text-muted">Tokens
      <input aria-label="Daily token limit for all triggers" className={LIMIT_INPUT} inputMode="numeric" placeholder="No limit" value={editing.tokens} onChange={event => setEditing(current => ({ ...current, tokens: event.target.value }))} />
    </label>
    <button type="button" disabled={saving} className="rounded-md bg-brand-solid px-2 py-1 font-semibold text-on-brand disabled:opacity-50" onClick={() => void submit()}>Save</button>
    {dailyBudget?.today ? <button type="button" disabled={saving} className="rounded-md px-2 py-1 text-muted hover:text-ink" onClick={() => void submit({ maxCostUsd: null, maxTokens: null })}>Remove limit</button> : null}
    <button type="button" className="rounded-md px-2 py-1 text-muted hover:text-ink" onClick={() => setEditing(null)}>Cancel</button>
    <p className="w-full text-muted">Covers every triggered run until midnight here. Runs you start yourself, from the phone or by Rem don&apos;t count.</p>
    {error ? <p role="alert" className="w-full text-red-700 dark:text-red-300">{error}</p> : null}
  </form>;
}

// Every registered workflow's runs in one list, newest first. Selecting a run opens it
// in the Studio. `request` carries filters from whoever opened the view, such as Rem's
// "While you were away" card with the moment the user left.
export default function WorkflowRunsView({ request = null, onAskRem, onOpenRun, onOpenTrigger, onClose, poll = startPolling, load = fetchAllWorkflowRuns, triggers = triggersApi }) {
  const [filters, setFilters] = useState(() => ({ status: "", workflow: "", since: "24h", ...(request || {}) }));
  const [limit, setLimit] = useState(PAGE);
  const [state, setState] = useState({ loading: true, error: "", data: null });
  const requestRef = useRef(0);

  useEffect(() => {
    if (request) { setFilters(current => ({ ...current, ...request })); setLimit(PAGE); }
  }, [request]);

  const refresh = useCallback(async ({ silent = false } = {}) => {
    const id = ++requestRef.current;
    if (!silent) setState(current => ({ ...current, loading: true, error: "" }));
    try {
      const data = await load({ ...filters, limit });
      if (id === requestRef.current) setState({ loading: false, error: "", data });
    } catch (error) {
      if (id === requestRef.current) setState(current => ({ ...current, loading: false, error: error instanceof Error ? error.message : "Unable to load workflow runs" }));
    }
  }, [filters, limit, load]);

  useEffect(() => { void refresh(); }, [refresh]);
  useEffect(() => poll(() => refresh({ silent: true }), { interval: 5000, label: "workflow runs" }), [poll, refresh]);

  const change = (name, value) => { setFilters(current => ({ ...current, [name]: value })); setLimit(PAGE); };
  const data = state.data;
  const runs = data?.runs || [];
  const total = data?.pagination?.total ?? runs.length;
  const custom = filters.since && !TIME_RANGES.some(([value]) => value === filters.since);

  return <section aria-label="Workflow runs" className="flex min-h-0 flex-1 flex-col bg-surface text-ink" data-testid="workflow-runs-view">
    <header className="flex flex-wrap items-start gap-x-4 gap-y-2 border-b border-line px-4 py-3">
      <div className="min-w-0">
        <h1 className="text-base font-semibold">Workflow runs</h1>
        <p role="status" className="text-xs text-muted" data-testid="workflow-runs-summary">{state.loading && !data ? "Loading runs…" : data?.totals?.summary || "No workflow runs"}</p>
      </div>
      <TriggerPauseSwitch api={triggers} poll={poll} onOpenTrigger={onOpenTrigger} />
      <div className="ml-auto flex flex-wrap items-center gap-2">
        <select aria-label="Filter by status" className={SELECT} value={filters.status} onChange={event => change("status", event.target.value)}>
          {STATUS_FILTERS.map(([value, label]) => <option key={value || "any"} value={value}>{label}</option>)}
        </select>
        <select aria-label="Filter by workflow" className={SELECT} value={filters.workflow} onChange={event => change("workflow", event.target.value)}>
          <option value="">All workflows</option>
          {(data?.workflows || []).map(workflow => <option key={workflow.id} value={workflow.id}>{workflow.name}{workflow.projectName ? ` · ${workflow.projectName}` : ""}</option>)}
        </select>
        <select aria-label="Time range" className={SELECT} value={filters.since} onChange={event => change("since", event.target.value)}>
          {custom ? <option value={filters.since}>{sinceLabel(filters.since) || filters.since}</option> : null}
          {TIME_RANGES.map(([value, label]) => <option key={value || "all"} value={value}>{label}</option>)}
        </select>
        <button type="button" aria-label="Refresh runs" title="Refresh" className="rounded-md p-1.5 text-muted hover:bg-slate-100 hover:text-ink focus-visible:outline dark:hover:bg-zinc-800" onClick={() => void refresh()}><RefreshCw size={14} aria-hidden="true" /></button>
        {onClose ? <button type="button" aria-label="Close workflow runs" title="Close" className="rounded-md p-1.5 text-muted hover:bg-slate-100 hover:text-ink focus-visible:outline dark:hover:bg-zinc-800" onClick={onClose}><X size={15} aria-hidden="true" /></button> : null}
      </div>
    </header>
    {state.error ? <p role="alert" className="border-b border-line px-4 py-2 text-xs text-red-700 dark:text-red-300">{state.error}</p> : null}
    <div className="min-h-0 flex-1 overflow-auto">
      {data && !runs.length ? <p className="px-4 py-8 text-sm text-muted">No runs match these filters. Runs from the Studio, triggers, your phone and Rem all appear here.</p> : null}
      {runs.length ? <table className="w-full border-collapse text-left text-xs">
        <thead className="sticky top-0 bg-surface text-[11px] uppercase tracking-wide text-muted">
          <tr className="border-b border-line">
            <th scope="col" className="px-4 py-2 font-medium">Workflow</th>
            <th scope="col" className="px-3 py-2 font-medium">Started by</th>
            <th scope="col" className="px-3 py-2 font-medium">Status</th>
            <th scope="col" className="px-3 py-2 font-medium">Started</th>
            <th scope="col" className="px-3 py-2 text-right font-medium">Duration</th>
            <th scope="col" className="px-3 py-2 text-right font-medium">Tokens</th>
            <th scope="col" className="px-4 py-2 text-right font-medium">Est. cost</th>
          </tr>
        </thead>
        <tbody>
          {runs.map(run => {
            const { tokens, cost } = usageCells(run.usage);
            const running = run.status === "running";
            return <tr key={`${run.workflowId}:${run.id}`} className="cursor-pointer border-b border-line last:border-0 hover:bg-slate-50 dark:hover:bg-zinc-800/60" onClick={() => onOpenRun?.(run)}>
              <th scope="row" className="max-w-[18rem] px-4 py-2 font-normal">
                <button type="button" className="block max-w-full truncate text-left font-medium text-ink hover:underline focus-visible:outline" title={`Open run ${run.id} in the Studio`} onClick={event => { event.stopPropagation(); onOpenRun?.(run); }}>{run.workflowName}</button>
                <span className="block truncate text-[11px] text-muted">{run.projectName}</span>
              </th>
              <td className="px-3 py-2">{startedByLabel(run.startedBy)}</td>
              <td className="max-w-[22rem] px-3 py-2">
                <RunStatus status={run.status} />
                {run.awaitingApproval ? <span className="ml-1.5 text-amber-700 dark:text-amber-300">· needs approval</span> : null}
                {run.usageLimitWait ? <span className="ml-1.5 text-amber-700 dark:text-amber-300" data-testid="run-usage-limit-wait">· {usageLimitWaitText(run)}</span> : null}
                {switchedProvider(run.fallbacks) ? <span className="ml-1.5 text-muted" data-testid="run-provider-switch" title={run.fallbacks.map(item => item.line).join("\n")}>· switched provider</span> : null}
                {onAskRem && runCanAskRem(run.status) ? <AskRemButton className="ml-2 align-middle" label={`Ask Rem about this failure in run ${run.id} of ${run.workflowName}`} onAsk={() => onAskRem(run)} /> : null}
                <RunErrorReason className="mt-0.5" status={run.status} error={run.error} expandable />
              </td>
              <td className="whitespace-nowrap px-3 py-2 text-muted" title={dateTime(run.startedAt) || undefined}>{timeAgo(run.startedAt)}</td>
              <td className="whitespace-nowrap px-3 py-2 text-right tabular-nums">{formatDuration(run.durationSeconds, running)}</td>
              <td className="whitespace-nowrap px-3 py-2 text-right tabular-nums">{tokens}</td>
              <td className="whitespace-nowrap px-4 py-2 text-right tabular-nums">{cost}</td>
            </tr>;
          })}
        </tbody>
      </table> : null}
      {total > runs.length ? <div className="flex items-center justify-between px-4 py-3 text-xs text-muted">
        <span>Showing {runs.length} of {total} runs</span>
        {limit < MAX_SHOWN
          ? <button type="button" className="rounded-md border border-line px-2.5 py-1 text-ink hover:bg-slate-100 dark:hover:bg-zinc-800" onClick={() => setLimit(current => Math.min(MAX_SHOWN, current + PAGE))}>Show more</button>
          : <span>Narrow the filters to see older runs.</span>}
      </div> : null}
    </div>
  </section>;
}
