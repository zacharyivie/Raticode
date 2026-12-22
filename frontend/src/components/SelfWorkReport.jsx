import { CircleAlert, CircleCheck, RotateCcw } from "lucide-react";
import { openRemThread } from "../lib/remHomeStore.js";
import { openKanbanTicket, reportOutcome, reportTarget } from "../lib/remKanban.js";

const OUTCOME_ICONS = { succeeded: CircleCheck, queued: RotateCcw, blocked: CircleAlert };

// What happened to a reported ticket, as an icon and words in its tone.
function ReportOutcome({ state }) {
  const outcome = reportOutcome(state);
  if (!outcome) return null;
  const Icon = OUTCOME_ICONS[outcome.glyph];
  return <span className="kb-outcome" data-tone={outcome.tone}><Icon size={12} aria-hidden="true" />{outcome.label}</span>;
}

// Opens what a report row is about: its ticket on the board, or the thread that worked it.
export function openReportTarget(target) {
  if (target?.ticket_id) openKanbanTicket({ ticket_id: target.ticket_id });
  else if (target?.thread_id) openRemThread(target.thread_id);
}

// What Rem did on its own, on the Kanban sidebar. ticketIds are the tickets a row may open.
export default function SelfWorkReport({ report, title = "Report", limit = 40, ticketIds = null }) {
  const items = [
    ...report.work_done.map(item => ({ key: `w-${item.at}-${item.title}`, at: item.at, title: item.title, detail: item.summary, tone: item.state, state: item.state, target: reportTarget(item, ticketIds) })),
    ...report.tickets_added.map(item => ({ key: `a-${item.at}-${item.title}`, at: item.at, title: item.title, detail: item.proposed ? (item.computer_name ? `Proposed on ${item.computer_name} for your approval` : "Proposed for your approval") : item.auto_approved ? "Approved by self-work" : "Added to Rem's board", tone: "added", target: reportTarget(item, ticketIds) })),
    ...report.duplicates_merged.map(item => ({ key: `d-${item.at}-${item.title}`, at: item.at, title: item.title, detail: `Merged into “${item.kept_title}”`, tone: "merged", target: reportTarget(item, ticketIds) })),
  ].sort((a, b) => String(b.at).localeCompare(String(a.at))).slice(0, limit);
  // With nothing else to report, the summary is already the latest note.
  const notes = report.notes.filter(note => note.text !== report.summary);
  return <div className="kb-card" data-testid="self-work-report">
    <h3>{title}</h3>
    <p className="kb-side-note" data-testid="kanban-report-summary">{report.summary}</p>
    {items.length ? <ul className="kb-report">{items.map(item => {
      const body = <>
        <strong>{item.title}</strong>
        {item.state || item.detail ? <span className="kb-report-line"><ReportOutcome state={item.state} />{item.detail ? <span className="kb-report-detail">{item.detail}</span> : null}</span> : null}
      </>;
      return <li key={item.key} data-tone={item.tone}>
        {item.target ? <button type="button" className="kb-report-row" title={item.target.ticket_id ? "Open its ticket" : "Open its thread"} onClick={() => openReportTarget(item.target)}>{body}</button> : <div className="kb-report-row">{body}</div>}
      </li>;
    })}</ul> : null}
    {notes.length ? <ul className="kb-notes">{notes.map(note => <li key={note.at + note.text}>{note.text}</li>)}</ul> : null}
  </div>;
}
