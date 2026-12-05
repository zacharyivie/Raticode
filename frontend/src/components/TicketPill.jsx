import { useState } from "react";
import { Circle, CircleAlert, CircleCheck, CircleDashed, CircleDot, CircleSlash } from "lucide-react";
import { openKanbanTicket } from "../lib/remKanban.js";
import { ticketStatusLabel } from "../lib/ticketMentions.js";
import "./TicketPill.css";

// Each status has its own shape, so color is never the only cue.
const STATUS_ICONS = {
  backlog: CircleDashed,
  todo: Circle,
  in_progress: CircleDot,
  in_review: CircleDot,
  blocked: CircleAlert,
  done: CircleCheck,
  cancelled: CircleSlash,
};

// A board ticket named in Rem's chat, shown like a smart link: its key, a status mark and
// its current title. Clicking opens the ticket on the global board. [ticket] is the ticket
// as the board has it now; [stored] is what a task card remembered, used when the ticket
// was deleted, so history still says which ticket it was. [compact] shows only the key, as a
// link, for table cells; its label and tooltip still give the title and status. [withProject]
// adds the project the ticket is assigned to, as task cards show it.
export default function TicketPill({ ticketKey, ticket = null, stored = null, role = "", compact = false, inverse = false, withProject = false }) {
  const key = ticket?.key || stored?.key || ticketKey;
  if (!ticket) {
    if (!stored) return <>{key}</>;
    const gone = `${key}: ${stored.title || "ticket"}, no longer on the board`;
    return <span className="ticket-pill" data-gone="true" role="note" aria-label={gone} title={gone}>
      <CircleSlash className="ticket-pill-mark" size={11} aria-hidden="true" />
      <span className="ticket-pill-key">{key}</span>
      {stored.title ? <span className="ticket-pill-title">{stored.title}</span> : null}
    </span>;
  }
  const status = ticketStatusLabel(ticket.status);
  const Mark = STATUS_ICONS[ticket.status] || Circle;
  const project = withProject ? ticketProject(ticket) : "";
  const label = `Open ticket ${key}: ${ticket.title}${status ? ` (${status}${ticket.proposed ? ", waiting for your approval" : ""})` : ""}${project ? `, ${project}` : ""}${role ? `. ${role}` : ""}`;
  const open = event => { event.preventDefault(); event.stopPropagation(); openKanbanTicket(ticket); };
  if (compact) {
    return <button type="button" className="ticket-key-link" data-status={ticket.status} data-inverse={inverse ? "true" : undefined}
      aria-label={label} title={label} onClick={open}>{key}</button>;
  }
  return <button type="button" className="ticket-pill" data-status={ticket.status} aria-label={label} title={label}
    onClick={open}>
    <Mark className="ticket-pill-mark" size={11} strokeWidth={2.4} aria-hidden="true" />
    <span className="ticket-pill-key">{key}</span>
    {ticket.title ? <span className="ticket-pill-title">{ticket.title}</span> : null}
    {project ? <span className="ticket-pill-project">{project}</span> : null}
  </button>;
}

// "Raticode project", or "No project" for one of Rem's tickets without one.
function ticketProject(ticket) {
  if (ticket.project) return `${ticket.project} project`;
  return ticket.scope === "rem" ? "No project" : "";
}

const ROLE_LABELS = { created: "Created by this task", worked: "Worked on by this task", updated: "Changed by this task" };

// The tickets a task created, worked on or changed, as a row of pills. Long lists show
// the first few and a button for the rest.
export function TicketPills({ refs, index, limit = 6, label = "Tickets", withProject = false }) {
  if (!refs?.length) return null;
  return <TicketPillRow refs={refs} index={index} limit={limit} label={label} withProject={withProject} />;
}


function TicketPillRow({ refs, index, limit, label, withProject }) {
  const [all, setAll] = useState(false);
  const shown = all ? refs : refs.slice(0, limit);
  return <div className="ticket-pills" role="group" aria-label={`${label}: ${refs.length}`}>
    {shown.map(ref => <TicketPill key={ref.ticket_id || ref.key} ticketKey={ref.key} ticket={index?.[ref.key]?.ticket_id && (!ref.ticket_id || index[ref.key].ticket_id === ref.ticket_id) ? index[ref.key] : null} stored={ref} role={ROLE_LABELS[ref.role] || ""} withProject={withProject} />)}
    {refs.length > shown.length ? <button type="button" className="ticket-pills-more" onClick={() => setAll(true)} aria-label={`Show ${refs.length - shown.length} more tickets`}>+{refs.length - shown.length} more</button> : null}
  </div>;
}
