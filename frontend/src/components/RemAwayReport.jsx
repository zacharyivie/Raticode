import { useEffect, useState } from "react";
import { fetchAllWorkflowRuns, openWorkflowRuns } from "../lib/allWorkflowRuns.js";
import { boardOn, markReportSeen, reportNeedsYou, reportTarget, reportTicketIds, reportWorkKey, useKanban } from "../lib/remKanban.js";
import { needsYouHeading, needsYouItems, triggersApi } from "../lib/rattishTriggers.js";
import { openReportTarget } from "./SelfWorkReport.jsx";
import "./Kanban.css";

// The workflow runs since `since`, as one line such as "6 workflow runs: 5 passed,
// 1 failed · est. $0.42", or null when none ran or the list can't be read.
export function useAwayWorkflowRuns(since, refreshKey, load = fetchAllWorkflowRuns) {
  const [totals, setTotals] = useState(null);
  useEffect(() => {
    if (!since) { setTotals(null); return undefined; }
    let current = true;
    load({ since, limit: 1 }).then(
      payload => { if (current) setTotals(payload?.totals?.runs ? payload.totals : null); },
      () => { if (current) setTotals(null); },
    );
    return () => { current = false; };
  }, [since, refreshKey, load]);
  return totals;
}

// How many triggers are on but not starting (the trigger pause payload's needsYou), read
// once the card shows, or 0 when none are or the state can't be read.
function useAwayTriggersNeedingYou(shown, refreshKey, loadPause = triggersApi.pauseState) {
  const [count, setCount] = useState(0);
  useEffect(() => {
    if (!shown) { setCount(0); return undefined; }
    let current = true;
    loadPause().then(
      state => { if (current) setCount(needsYouItems(state).length); },
      () => { if (current) setCount(0); },
    );
    return () => { current = false; };
  }, [shown, refreshKey, loadPause]);
  return count;
}

// How many tickets that need the user the card names before "and N more".
const NEEDS_YOU_SHOWN = 5;

// What Rem did while the user was away, shown once at the top of Rem's chat.
export default function RemAwayReport({ loadRuns = fetchAllWorkflowRuns, loadTriggers = triggersApi.pauseState }) {
  const { board, selfWork, run } = useKanban(true, 8000);
  const report = selfWork?.report;
  const since = report?.unseen ? report.since : "";
  const workflows = useAwayWorkflowRuns(since, report?.updated_at, loadRuns);
  const stoppedTriggers = useAwayTriggersNeedingYou(Boolean(report?.unseen), report?.updated_at, loadTriggers);
  if (!report?.unseen) return null;
  // With the board on, Open the board shows the tickets self-work moved. With it off the
  // card's summary is the report, a full one is posted in this chat when self-work stops, and
  // a ticket that needs you opens its thread. Settings no longer keep a copy.
  const tickets = boardOn(selfWork);
  // The tickets that need the user, by name, so the card says which ones without the board.
  const ticketIds = reportTicketIds(board, selfWork);
  const needsYou = reportNeedsYou(report);
  const listed = needsYou.slice(0, NEEDS_YOU_SHOWN).map(item => ({ item, target: reportTarget(item, ticketIds) }));
  const seen = () => run(() => markReportSeen(report.updated_at));
  return <section className="rem-away" aria-label="While you were away" data-testid="rem-away-report">
    <h2>While you were away</h2>
    <p>{report.summary}</p>
    {listed.length ? <ul className="rem-away-needs" aria-label="Needs you" data-testid="rem-away-needs">
      {listed.map(({ item, target }) => <li key={reportWorkKey(item)}>
        {target ? <button type="button" title={target.ticket_id ? "Open its ticket" : "Open its thread"} onClick={() => { openReportTarget(target); seen(); }}>{item.title}</button> : <span>{item.title}</span>}
      </li>)}
      {needsYou.length > listed.length ? <li className="rem-away-more">and {needsYou.length - listed.length} more</li> : null}
    </ul> : null}
    {workflows ? <p className="rem-away-runs"><button type="button" title="Open these runs in Workflow runs" onClick={() => openWorkflowRuns({ since })}>{workflows.summary}</button></p> : null}
    {stoppedTriggers ? <p className="rem-away-runs" data-testid="rem-away-triggers"><button type="button" title="See them in Workflow runs" onClick={() => openWorkflowRuns()}>{needsYouHeading(stoppedTriggers)}</button></p> : null}
    <div className="rem-away-actions">
      {tickets ? <button type="button" onClick={() => { window.dispatchEvent(new CustomEvent("gofer:kanban-open")); seen(); }}>Open the board</button> : null}
      <button type="button" onClick={seen}>Got it</button>
    </div>
  </section>;
}
