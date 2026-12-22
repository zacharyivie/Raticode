import "./SettingsSkeleton.css";

// Placeholder rows the height of a section's real controls, shown while a Settings section
// reads its first answer, so the page keeps its height when the answer arrives. Screen
// readers hear `label` ("Loading computers…").
export default function SettingsSkeleton({ label, rows = 2, rowHeight = 32 }) {
  return <div className="settings-skeleton" role="status" aria-busy="true">
    <span className="sr-only">{label}</span>
    {Array.from({ length: rows }, (_, index) => <span key={index} aria-hidden="true" className="settings-skeleton-row" style={{ height: rowHeight }} />)}
  </div>;
}
