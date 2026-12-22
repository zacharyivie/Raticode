// A view's shape in soft blocks while its code or its first data arrives, in place of a line
// of "Loading…" text. The view then fills in where the blocks were, so loading its code and
// loading its data read as one step. label names the view for screen readers.
const BAR_WIDTHS = ["view-skeleton-w80", "view-skeleton-w60", "view-skeleton-w70", "view-skeleton-w50", "view-skeleton-w75", "view-skeleton-w65"];
const bar = (index, extra = "") => <span key={index} className={`view-skeleton-bar ${BAR_WIDTHS[index % BAR_WIDTHS.length]} ${extra}`.trim()} />;

function Rows({ count = 6 }) {
  return <div className="view-skeleton-rows">{Array.from({ length: count }, (_, index) =>
    <div key={index} className="view-skeleton-row">{bar(index)}{bar(index + 3, "view-skeleton-bar--faint")}</div>)}
  </div>;
}

const SHAPES = {
  // A list under a header, like Posts, workflow runs and conversations.
  rows: () => <>
    <div className="view-skeleton-top">{bar(1, "view-skeleton-bar--title")}</div>
    <Rows />
  </>,
  // A side list beside a reading pane, like Second Brain, Settings and the editor.
  split: () => <div className="view-skeleton-split">
    <div className="view-skeleton-side"><Rows count={7} /></div>
    <div className="view-skeleton-main">{bar(0, "view-skeleton-bar--title")}<Rows count={5} /></div>
  </div>,
  // Messages above a message box, like Rem.
  chat: () => <>
    <div className="view-skeleton-messages">{[0, 1, 2].map(index => <div key={index} className={`view-skeleton-message ${index % 2 ? "view-skeleton-message--mine" : ""}`}>{bar(index)}{bar(index + 2, "view-skeleton-bar--faint")}</div>)}</div>
    <div className="view-skeleton-composer" />
  </>,
  // A list inside a view whose header already shows, like Posts before its first read.
  list: () => <Rows count={5} />,
  // A few lines for a small panel, like the terminal or run history.
  lines: () => <Rows count={3} />,
};

export function ViewSkeleton({ label, shape = "rows", className = "" }) {
  const Shape = SHAPES[shape] || SHAPES.rows;
  return <div role="status" aria-label={label} aria-busy="true" data-view-skeleton={shape}
    className={`view-skeleton ${shape === "lines" ? "view-skeleton--compact" : ""} ${className}`.trim()}>
    <div aria-hidden="true" className="view-skeleton-body"><Shape /></div>
  </div>;
}
