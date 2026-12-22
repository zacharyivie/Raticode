import { useCallback, useEffect, useId, useRef, useState } from "react";
import { ChevronDown, ExternalLink, RefreshCw } from "lucide-react";
import { apiUrl } from "../lib/api.js";
import {
  allowanceLabel, formatUsageAmount, formatUsageNumber, formatUsageTime, keepUsageOverview, lastUsageOverview,
  remainingPercent, usageDashboardUrl, usageProviderName, usageSignIn, usageStatus,
} from "../lib/usage.js";
import { customRangeError, loadUsageRange, localDateString, saveUsageRange, USAGE_RANGES, usageRangeLabel, usageRangeQuery } from "../lib/usageHistory.js";
import { useRovingChoice } from "../lib/useRovingChoice.js";
import "./UsageDashboard.css";
import TokenUsageChart from "./TokenUsageChart.jsx";
import UsageCredentials, { CONFIGURE_USAGE_REPORTING } from "./UsageCredentials.jsx";
import UsageApiCost from "./UsageApiCost.jsx";
import UsageVerifiedWork from "./UsageVerifiedWork.jsx";
import UsageAlerts, { USAGE_ALERT_TEXT } from "./UsageAlerts.jsx";
import { useSearchDisclosure } from "./SettingControls.jsx";
import UsageAccountCards from "./UsageAccountCards.jsx";
import { StandingParts } from "./ContextSent.jsx";

export const USAGE_TEXT = {
  description: "Check your allowance and see what Raticode has used.",
  accountType: "Usage account type",
  period: "Usage period",
  custom: "Custom range",
  apply: "Show range",
  accounts: "Provider account allowances",
  show: "Show",
  refresh: "Refresh usage",
  allowances: "Remaining allowance",
  tokens: "Tokens in Raticode",
  tokensHelp: "Only provider-reported tokens are counted. Missing usage stays unknown. Account-wide usage in other apps is outside this history.",
  help: "Allowances keep each provider's own units and reset windows. A plan percentage does not tell you how many tokens remain.",
};

const USAGE_POLL_MS = 60_000;

const USAGE_VIEWS = [["allowance", USAGE_TEXT.allowances], ["tokens", USAGE_TEXT.tokens]];
const USAGE_VIEW_KEYS = USAGE_VIEWS.map(([key]) => key);

// Keep the tab choice with the text that makes the dashboard searchable.
export const USAGE_SECTIONS = {
  reporting: CONFIGURE_USAGE_REPORTING,
  alerts: [...Object.values(USAGE_ALERT_TEXT), "notifications"].join("\n"),
  allowance: [USAGE_TEXT.allowances, USAGE_TEXT.accounts, USAGE_TEXT.accountType, USAGE_TEXT.help, USAGE_TEXT.show,
    "Accounts at a glance", "quotas limits credits accounts providers"].join("\n"),
  tokens: [USAGE_TEXT.tokens, USAGE_TEXT.tokensHelp, USAGE_TEXT.period, "All projects on this device", "Provider token usage",
    "Cost at API prices", "verified work", "billing spend history", ...USAGE_RANGES.flatMap(range => [range.label, range.short])].join("\n"),
  custom: [USAGE_TEXT.custom, USAGE_TEXT.apply].join("\n"),
};

function supportsReporting(account) {
  return ["claude_code", "cursor", "openai_api", "anthropic_api"].includes(account.provider);
}

// Each tab reads its own part of the overview, so neither waits for the other. Allowances
// are the same for every period; token use is read per period.
const ALLOWANCE_QUERY = "sections=allowance";
const tokensQuery = rangeQuery => `${rangeQuery}&sections=tokens`;

// Waits up to a second, or less when the read is cancelled.
function pause(signal) {
  return new Promise(resolve => {
    const finish = () => { clearTimeout(timer); signal.removeEventListener("abort", finish); resolve(); };
    const timer = setTimeout(finish, 1000);
    signal.addEventListener("abort", finish, { once: true });
  });
}

async function readUsage(path, signal, post, failure) {
  const response = await fetch(apiUrl(path), {
    signal,
    ...(post ? { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" } : {}),
  });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || failure);
  return data;
}

export default function UsageDashboard({ search = "", searchView, showCustom, alertsOnly, reportingOnly } = {}) {
  const [range, setRange] = useState(() => loadUsageRange());
  const rangeQuery = usageRangeQuery(range);
  // Each tab opens on the numbers shown last time in this window; the reads below update them.
  const [allowance, setAllowance] = useState(() => lastUsageOverview(ALLOWANCE_QUERY));
  const [tokens, setTokens] = useState(() => lastUsageOverview(tokensQuery(rangeQuery)));
  const [view, setView] = useState(searchView || "allowance");
  // Changing tabs stays possible. A new search reveals its match even when
  // the previous search targeted the same tab.
  useEffect(() => { if (searchView) setView(searchView); }, [search, searchView]);
  const [group, setGroup] = useState("all");
  const [checking, setChecking] = useState(true);
  const [tokensLoading, setTokensLoading] = useState(true);
  const [allowanceError, setAllowanceError] = useState("");
  const [tokensError, setTokensError] = useState("");
  const allowanceRequest = useRef(null);
  const tokensRequest = useRef(null);
  const usageView = useRovingChoice({ keys: USAGE_VIEW_KEYS, selected: view, onSelect: setView, orientation: "horizontal" });
  const id = useId();
  // Allowances: the saved readings first, then, when asked, each provider checked again.
  const loadAllowance = useCallback(async (refresh = false, checkAccounts = false, quiet = false) => {
    allowanceRequest.current?.abort();
    const controller = new AbortController();
    allowanceRequest.current = controller;
    if (!quiet) {
      setChecking(true);
      setAllowanceError("");
    }
    try {
      const read = async force => {
        const data = await readUsage(`/usage/${force ? "refresh" : "overview"}?${ALLOWANCE_QUERY}`, controller.signal, force, "Could not load usage. Try refreshing again.");
        if (!controller.signal.aborted) {
          keepUsageOverview(ALLOWANCE_QUERY, data);
          setAllowance(data);
        }
        return data;
      };
      let data = await read(refresh);
      if (checkAccounts && !controller.signal.aborted) data = await read(true);
      for (let attempt = 0; data.refreshing && attempt < 30 && !controller.signal.aborted; attempt += 1) {
        await pause(controller.signal);
        if (!controller.signal.aborted) data = await read(true);
      }
      if (data.refreshing && !controller.signal.aborted) setAllowanceError("Provider usage is still updating. Try refreshing again shortly.");
    } catch (failure) {
      if (!controller.signal.aborted && !quiet) setAllowanceError(failure.message || "Could not load usage. Try refreshing again.");
    } finally {
      if (!controller.signal.aborted && !quiet) setChecking(false);
    }
  }, []);
  // Token use for the chosen period, read from Raticode's own records only.
  const loadTokens = useCallback(async (quiet = false) => {
    tokensRequest.current?.abort();
    const controller = new AbortController();
    tokensRequest.current = controller;
    if (!quiet) {
      setTokensLoading(true);
      setTokensError("");
    }
    try {
      const query = tokensQuery(rangeQuery);
      const data = await readUsage(`/usage/overview?${query}`, controller.signal, false, "Could not load token use. Try refreshing again.");
      if (!controller.signal.aborted) {
        keepUsageOverview(query, data);
        setTokens(data);
        setTokensError("");
      }
    } catch (failure) {
      if (!controller.signal.aborted && !quiet) setTokensError(failure.message || "Could not load token use. Try refreshing again.");
    } finally {
      // A provider change can replace a visible read with a quiet one.
      if (!controller.signal.aborted) setTokensLoading(false);
    }
  }, [rangeQuery]);
  useEffect(() => {
    void loadAllowance(false, true);
    const refresh = () => { void loadAllowance(false, true); };
    window.addEventListener("raticode:providers-changed", refresh);
    return () => {
      allowanceRequest.current?.abort();
      window.removeEventListener("raticode:providers-changed", refresh);
    };
  }, [loadAllowance]);
  useEffect(() => {
    void loadTokens();
    // The chart names and colors each account by the configured providers.
    const refresh = () => { void loadTokens(true); };
    window.addEventListener("raticode:providers-changed", refresh);
    return () => {
      tokensRequest.current?.abort();
      window.removeEventListener("raticode:providers-changed", refresh);
    };
  }, [loadTokens]);
  // The backend refreshes allowances in the background and records calls as they end;
  // keep an open page current.
  useEffect(() => {
    if (checking) return undefined;
    const timer = setInterval(() => { if (!document.hidden) void loadAllowance(false, false, true); }, USAGE_POLL_MS);
    return () => clearInterval(timer);
  }, [loadAllowance, checking]);
  useEffect(() => {
    if (tokensLoading) return undefined;
    const timer = setInterval(() => { if (!document.hidden) void loadTokens(true); }, USAGE_POLL_MS);
    return () => clearInterval(timer);
  }, [loadTokens, tokensLoading]);

  // A search can reach an account outside the current filter. Keep that filter for when search clears.
  const accounts = (allowance?.accounts || []).filter(account => reportingOnly
    ? supportsReporting(account)
    : group === "all" || (group === "api") === account.provider?.endsWith("_api"));
  const signedOut = accounts.filter(account => usageSignIn(account)).length;
  const checkAgain = useCallback(() => { void loadAllowance(true); }, [loadAllowance]);
  function refreshAll() {
    void loadAllowance(true);
    void loadTokens();
  }
  // What the open tab is reading now. One place beside the tabs, so nothing below moves.
  const status = view === "allowance"
    ? (checking && !alertsOnly ? (allowance ? "Checking allowances…" : "Loading provider usage…") : "")
    : (tokensLoading ? (tokens ? "Updating token use…" : "Loading token use…") : "");
  function chooseRange(next) {
    saveUsageRange(next);
    if (usageRangeQuery(next) === rangeQuery) return;
    setTokens(lastUsageOverview(tokensQuery(usageRangeQuery(next))));
    setRange(next);
  }
  return <div className="usage-dashboard">
    <div className="usage-title">
      <p>{USAGE_TEXT.description}</p>
      <button className="usage-refresh" type="button" disabled={checking} onClick={refreshAll}>
        <RefreshCw aria-hidden="true" size={13} />{checking ? "Checking…" : USAGE_TEXT.refresh}
      </button>
    </div>
    <div className="usage-tab-row">
      <div role="tablist" aria-label="Usage view" className="usage-tabs">
        {USAGE_VIEWS.map(([key, label]) => <button
          key={key} type="button" role="tab"
          id={`${id}-${key}-tab`} aria-selected={view === key} aria-controls={`${id}-${key}-panel`}
          onClick={() => setView(key)} {...usageView(key)}
        >{label}</button>)}
      </div>
      <p role="status" className="usage-tab-status">{status}</p>
    </div>
    {allowanceError ? <p role="alert" className="usage-error">{allowanceError}{allowance ? " Showing the last loaded results." : ""}</p> : null}
    {tokensError ? <p role="alert" className="usage-error">{tokensError}{tokens ? " Showing the last loaded results." : ""}</p> : null}
    <div role="tabpanel" id={`${id}-allowance-panel`} aria-labelledby={`${id}-allowance-tab`} hidden={view !== "allowance"}>
      {!alertsOnly && !reportingOnly && <>
        {allowance ? <UsageAccountCards accounts={allowance.accounts || []} remAccount={allowance.rem_claude_account || null} checking={checking} onCheck={checkAgain} /> : null}
        <div className="usage-filters">
          <span>{USAGE_TEXT.accounts}</span>
          <label>{USAGE_TEXT.show} <select value={group} onChange={event => setGroup(event.target.value)} aria-label={USAGE_TEXT.accountType}>
            <option value="all">All accounts</option><option value="cli">Coding apps</option><option value="api">API profiles</option>
          </select></label>
        </div>
        {signedOut ? <p className="usage-attention">{signedOut === 1 ? "1 account needs" : `${signedOut} accounts need`} you to sign in before Raticode can read its allowance. Use Sign in on its card above.</p> : null}
        <div className="usage-row-head" aria-hidden="true"><span>Provider / account</span><span>Remaining allowance</span></div>
      </>}
      {!alertsOnly && accounts.map(account => <AccountRow key={account.id} account={account} onCredentialsSaved={checkAgain}
        reportingSearch={reportingOnly ? search : ""} />)}
      {reportingOnly && !checking && allowance && !accounts.length ? <p className="usage-empty">No accounts support usage reporting.</p> : null}
      {!alertsOnly && !reportingOnly && <>
        {!checking && allowance && !accounts.length ? <p className="usage-empty">No {group === "api" ? "API profiles" : "accounts"} to show. Add a provider in Settings → Providers.</p> : null}
        <p className="usage-note">{USAGE_TEXT.help}</p>
      </>}
      {!reportingOnly && <UsageAlerts />}
    </div>
    <div role="tabpanel" id={`${id}-tokens-panel`} aria-labelledby={`${id}-tokens-tab`} hidden={view !== "tokens"}>
      <div className="usage-filters"><span>All projects on this device · {usageRangeLabel(range)}</span></div>
      <UsageRangePicker range={range} onChange={chooseRange} revealCustom={showCustom ? search : ""} />
      {tokens ? <TokenActivity activity={tokens.activity || {}} series={tokens.series} trackingStartedAt={tokens.tracking_started_at} cost={tokens.api_cost} /> : null}
      {tokens ? <UsageVerifiedWork numbers={tokens.verified_work} /> : null}
      {tokens ? <StandingParts standing={tokens.standing_parts} /> : null}
    </div>
  </div>;
}

function AccountRow({ account, onCredentialsSaved, reportingSearch }) {
  const [open, setOpen] = useSearchDisclosure(reportingSearch);
  const windows = account.windows || [];
  const primary = windows[0];
  const url = usageDashboardUrl(account.dashboard_url);
  const name = usageProviderName(account.provider);
  return <div className="usage-account-row"><details className="usage-account" data-status={account.status} open={open} onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>
      <span className="usage-identity"><strong>{name}</strong><span>{account.profile || account.label || "Provider account"}</span></span>
      <span className="usage-allowance">
        <strong>{primary ? allowanceLabel(primary) : usageStatus(account.status)}</strong>
        {primary ? <><span>{primary.label}{windows.length > 1 ? ` +${windows.length - 1} more` : ""}</span><AllowanceBar window={primary} /></> : null}
        <span className="usage-freshness">{primary ? `${usageStatus(account.status)}. ` : ""}{account.observed_at ? `Checked ${formatUsageTime(account.observed_at)}` : "No snapshot"}</span>
      </span>
      <ChevronDown size={13} aria-hidden="true" className="usage-chevron" />
    </summary>
    <div className="usage-account-details">
      {account.reason ? <p>{account.reason}</p> : null}
      {windows.map((window, index) => <section className="usage-window" key={`${window.id}:${window.model || ""}:${index}`} aria-label={window.label}>
        <div className="usage-window-title"><h4>{window.label}{window.model ? ` · ${window.model}` : ""}</h4><strong>{allowanceLabel(window)}</strong></div>
        <AllowanceBar window={window} />
        <dl><dt>Used</dt><dd>{formatUsageAmount(window.used, window.unit)}</dd>
          <dt>Limit</dt><dd>{window.unlimited ? "Unlimited" : formatUsageAmount(window.limit, window.unit)}</dd>
          <dt>Resets</dt><dd>{formatUsageTime(window.resets_at)}</dd></dl>
      </section>)}
      <dl><dt>Source</dt><dd>{account.source || "Not reported"}</dd><dt>Last checked</dt><dd>{formatUsageTime(account.observed_at)}</dd></dl>
      {url ? <a href={url} target="_blank" rel="noreferrer">Open {name} usage <ExternalLink aria-hidden="true" size={12} /></a> : null}
      {supportsReporting(account) ? <UsageCredentials
        key={`${account.provider}:${account.profile || ""}`} provider={account.provider} profile={account.profile || null} onSaved={onCredentialsSaved}
      /> : null}
    </div>
  </details></div>;
}

function AllowanceBar({ window }) {
  const percent = remainingPercent(window);
  if (percent === null || window.unlimited) return null;
  return <span className={`usage-meter${percent <= 10 ? " usage-meter-low" : ""}`} role="meter" aria-label={`${window.label} remaining`} aria-valuemin={0} aria-valuemax={100} aria-valuenow={percent} aria-valuetext={`${formatUsageNumber(percent)}% remaining`}><span style={{ width: `${percent}%` }} /></span>;
}

const USAGE_RANGE_KEYS = USAGE_RANGES.map(option => option.key);

function UsageRangePicker({ range, onChange, revealCustom }) {
  const [custom, setCustom] = useState(range.key === "custom" || Boolean(revealCustom));
  useEffect(() => { if (revealCustom) setCustom(true); }, [revealCustom]);
  const today = localDateString();
  const [start, setStart] = useState(range.start || "");
  const [end, setEnd] = useState(range.end || today);
  const [error, setError] = useState("");
  const id = useId();
  const selected = custom ? "custom" : range.key;
  const period = useRovingChoice({ keys: USAGE_RANGE_KEYS, selected, onSelect: pick });
  function pick(key) {
    if (key === "custom") {
      setCustom(true);
      setError("");
      return;
    }
    setCustom(false);
    onChange({ key, start: "", end: "" });
  }
  function apply(event) {
    event.preventDefault();
    const problem = customRangeError(start, end, today);
    setError(problem);
    if (!problem) onChange({ key: "custom", start, end });
  }
  return <div className="usage-range">
    <div className="usage-range-options" role="radiogroup" aria-label={USAGE_TEXT.period}>
      {USAGE_RANGES.map(option => <button
        key={option.key} type="button" role="radio" aria-checked={selected === option.key}
        aria-label={option.label} title={option.label} onClick={() => pick(option.key)}
        {...period(option.key)}
      >{option.short}</button>)}
    </div>
    {custom ? <form className="usage-range-custom" onSubmit={apply} noValidate aria-label={USAGE_TEXT.custom}>
      <label htmlFor={`${id}-start`}>From</label>
      <input id={`${id}-start`} type="date" value={start} min="2000-01-01" max={end || today} onChange={event => setStart(event.target.value)} aria-invalid={Boolean(error) || undefined} aria-describedby={error ? `${id}-error` : undefined} />
      <label htmlFor={`${id}-end`}>To</label>
      <input id={`${id}-end`} type="date" value={end} min={start || "2000-01-01"} onChange={event => setEnd(event.target.value)} aria-invalid={Boolean(error) || undefined} aria-describedby={error ? `${id}-error` : undefined} />
      <button type="submit" className="usage-refresh">{USAGE_TEXT.apply}</button>
      {error ? <p id={`${id}-error`} role="alert" className="usage-range-error">{error}</p> : null}
    </form> : null}
  </div>;
}

// Output includes the reasoning tokens a provider reported, shown beneath it.
function OutputTokens({ usage }) {
  const reasoning = usage.reasoning_tokens;
  return <td>{formatUsageNumber(usage.output_tokens)}{reasoning > 0 ? <small>{formatUsageNumber(reasoning)} reasoning</small> : null}</td>;
}

function TokenActivity({ activity, series, trackingStartedAt, cost }) {
  const providers = activity.providers || [];
  return <>
    {!activity.calls ? <div className="usage-empty"><h3>No usage recorded in this period</h3><p>Usage appears here as you work with Rem and workflows on this device.</p></div> : <>
      <div className="usage-total"><span>Reported tokens</span><strong>{formatUsageNumber(activity.total_tokens)}</strong><p>{formatUsageNumber(activity.reported_calls)} of {formatUsageNumber(activity.calls)} calls reported tokens. {formatUsageNumber(activity.unknown_calls)} without token data.</p></div>
      {series ? <TokenUsageChart series={series} /> : null}
      {activity.partial_calls > 0 ? <p className="usage-note">{formatUsageNumber(activity.partial_calls)} {activity.partial_calls === 1 ? "call reported only part of its" : "calls reported only part of their"} token usage.</p> : null}
      {activity.estimated_calls > 0 ? <p className="usage-note">{formatUsageNumber(activity.estimated_calls)} {activity.estimated_calls === 1 ? "call has" : "calls have"} estimated usage, {formatUsageNumber(activity.estimated_total_tokens)} estimated tokens. Estimates are excluded from reported totals.</p> : null}
      <div className="usage-table-scroll"><table className="usage-token-table"><caption>Provider token usage</caption><thead><tr><th scope="col">Provider</th><th scope="col">Input</th><th scope="col">Output</th><th scope="col">Total</th></tr></thead><tbody>
        {providers.map((provider, index) => <tr key={`${provider.provider}:${provider.profile || ""}:${index}`}>
          <th scope="row">{usageProviderName(provider.provider)}{provider.profile ? <small>{provider.profile}</small> : null}<small>{formatUsageNumber(provider.reported_calls)} / {formatUsageNumber(provider.calls)} calls reported</small></th>
          <td>{formatUsageNumber(provider.input_tokens)}</td><OutputTokens usage={provider} /><td>{formatUsageNumber(provider.total_tokens)}</td>
        </tr>)}
      </tbody><tfoot><tr><th scope="row">Reported total</th><td>{formatUsageNumber(activity.input_tokens)}</td><OutputTokens usage={activity} /><td>{formatUsageNumber(activity.total_tokens)}</td></tr></tfoot></table></div>
      <UsageApiCost cost={cost} />
    </>}
    <p className="usage-note">{USAGE_TEXT.tokensHelp}</p>
    {trackingStartedAt ? <p className="usage-note">Tracking on this device since {formatUsageTime(trackingStartedAt)}.</p> : null}
  </>;
}
