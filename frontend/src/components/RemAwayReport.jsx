import { useEffect, useState } from "react";
import { fetchAllWorkflowRuns, openWorkflowRuns } from "../lib/allWorkflowRuns.js";
import { boardOn, markReportSeen, useKanban } from "../lib/remKanban.js";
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

// What Rem did while the user was away, shown once at the top of Rem's chat.
export default function RemAwayReport({ loadRuns = fetchAllWorkflowRuns }) {
  const { selfWork, run } = useKanban(true, 8000);
  const report = selfWork?.report;
  const since = report?.unseen ? report.since : "";
  const workflows = useAwayWorkflowRuns(since, report?.updated_at, loadRuns);
  if (!report?.unseen) return null;
  // With the board on, Open the board shows the tickets self-work moved. With it off there is
  // nothing more to open: the card's summary is the report, and a full one is posted in this
  // chat when self-work stops. Settings no longer keep a copy.
  const tickets = boardOn(selfWork);
  return <section className="rem-away" aria-label="While you were away" data-testid="rem-away-report">
    <h2>While you were away</h2>
    <p>{report.summary}</p>
    {workflows ? <p className="rem-away-runs"><button type="button" title="Open these runs in Workflow runs" onClick={() => openWorkflowRuns({ since })}>{workflows.summary}</button></p> : null}
    <div className="rem-away-actions">
      {tickets ? <button type="button" onClick={() => { window.dispatchEvent(new CustomEvent("gofer:kanban-open")); run(() => markReportSeen(report.updated_at)); }}>Open the board</button> : null}
      <button type="button" onClick={() => run(() => markReportSeen(report.updated_at))}>Got it</button>
    </div>
  </section>;
}
