import { COLUMNS } from "../lib/remKanban.js";
import "./TicketBoard.css";
import "./Kanban.css";

// The board's columns in soft blocks until the first board ever arrives. Later opens show the
// last board at once (useKanban keeps it), so this shows only on a first start.
export function BoardOutline() {
  return <div className="oh-view kb-view" role="status" aria-label="Loading the board" aria-busy="true" data-testid="kanban-outline">
    <div className="oh-board-wrap kb-wrap" aria-hidden="true"><div className="oh-board kb-board">
      {COLUMNS.map(([column, label], index) => <section className="col" key={column}>
        <header><span>{label}</span></header>
        <div className="col-body">{Array.from({ length: Math.max(1, 3 - (index % 3)) }, (_, card) =>
          <div key={card} className="oh-outline-card"><span className="oh-outline-bar" /><span className="oh-outline-bar short" /></div>)}</div>
      </section>)}
    </div></div>
  </div>;
}

// Kanban's frame around the outline, shown while the board's code loads, so opening Kanban
// fills in one view instead of swapping one skeleton for another.
export default function KanbanOutline() {
  return <div className="oh kb" data-testid="kanban-loading">
    <div className="oh-main">
      <header className="oh-top"><h1>Kanban</h1><span className="grow" />
        <span className="oh-outline-control" aria-hidden="true" /><span className="oh-outline-control button" aria-hidden="true" /></header>
      <BoardOutline />
    </div>
  </div>;
}
