import { NumberControl, SwitchControl } from "./SettingControls.jsx";

// RT Computer Use's optional action limit, under Settings > Developer > Feature
// Preview > RT Computer Use. Off (0) by default; the desktop reads it as each
// session starts. Turning it on starts from the 300 actions the old fixed cap used.
const FIRST_LIMIT = 300;
const MAX_ACTION_LIMIT = 100_000;

export const ACTION_LIMIT_TEXT = {
  title: "Action limit",
  label: "RT Computer Use action limit",
  count: "Actions per session",
  off: "Off. A session runs until you stop it. Without live voice it also ends at 30 minutes.",
  on: (count) => `Stop a session after ${count.toLocaleString("en-US")} actions.`,
};

export default function ComputerActionLimit({ disabled, onChange, value }) {
  const on = Number.isSafeInteger(value) && value > 0;
  return (
    <div className="mt-2 border-l-2 border-line pl-3">
      <div className="flex items-center gap-2.5">
        <div className="min-w-0 flex-1">
          <p className="text-xs font-semibold text-ink">{ACTION_LIMIT_TEXT.title}</p>
          <p className="mt-0.5 text-[10px] leading-4 text-muted">
            {on ? ACTION_LIMIT_TEXT.on(value) : ACTION_LIMIT_TEXT.off}{" "}Changes apply next session.
          </p>
        </div>
        <SwitchControl checked={on} disabled={disabled} label={ACTION_LIMIT_TEXT.label}
          onChange={(next) => onChange(next ? FIRST_LIMIT : false)} />
      </div>
      {on ? (
        <div className="mt-1.5 grid grid-cols-[auto_5.5rem_1fr] items-center gap-x-2 gap-y-1">
          <span aria-hidden="true" className="text-[10px] text-muted">{ACTION_LIMIT_TEXT.count}</span>
          <NumberControl wholeNumber label={ACTION_LIMIT_TEXT.count} min={1} max={MAX_ACTION_LIMIT} value={value}
            onCommit={(next) => { if (next !== value) onChange(next); }} />
        </div>
      ) : null}
    </div>
  );
}
