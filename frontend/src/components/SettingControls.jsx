import { createContext, useContext, useEffect, useId, useRef, useState } from "react";

// Controls shared by Settings rows and the sections that load their own values.

// Search opens the matching disclosure again for each new query, while a
// manual toggle stays in effect until the query changes.
export function useSearchDisclosure(query, initiallyOpen = false) {
  const [open, setOpen] = useState(Boolean(query) || initiallyOpen);
  useEffect(() => { setOpen(Boolean(query) || initiallyOpen); }, [query, initiallyOpen]);
  return [open, setOpen];
}

// A Settings row's label and description ids. A control given no label of its own is
// named by its row's label and described by its row's description, so no row can
// leave its control unnamed.
export const SettingRowContext = createContext(null);

export function useSettingRowName(label) {
  const row = useContext(SettingRowContext);
  if (label || !row) return { "aria-label": label || undefined };
  return { "aria-labelledby": row.labelId, "aria-describedby": row.descriptionId };
}

export function SwitchControl({ checked, disabled = false, label, onChange }) {
  const name = useSettingRowName(label);
  return (
    <button
      {...name}
      aria-checked={checked}
      className="ml-auto grid h-7 w-10 place-items-center rounded-md outline-none focus-visible:ring-2 focus-visible:ring-brand/40 disabled:cursor-wait disabled:opacity-50"
      disabled={disabled}
      role="switch"
      type="button"
      onClick={() => onChange(!checked)}
    >
      <span
        aria-hidden="true"
        className={`relative h-[18px] w-8 rounded-full border transition-[background-color,border-color] duration-150 ${
          checked ? "border-brand bg-brand" : "border-line bg-slate-100"
        }`}
      >
        <span
          className={`absolute left-0.5 top-0.5 h-3.5 w-3.5 rounded-full bg-white shadow-sm transition-transform duration-150 ease-out motion-reduce:transition-none ${
            checked ? "translate-x-3.5" : "translate-x-0"
          }`}
        />
      </span>
    </button>
  );
}

// Keeps what is typed until it is committed on blur or Enter, so clearing the field
// doesn't snap back to the saved value.
export function NumberControl({ label, max, min, onCommit, step = 1, suffix = "", value, wholeNumber = false }) {
  const name = useSettingRowName(label);
  const [draft, setDraft] = useState(String(value));
  const [invalid, setInvalid] = useState(false);
  const errorId = useId();
  const focusedRef = useRef(false);
  useEffect(() => {
    if (!focusedRef.current) setDraft(String(value));
  }, [value]);
  const parsed = draft.trim() ? Number(draft) : NaN;
  function commit() {
    if (!focusedRef.current) return;
    focusedRef.current = false;
    // Check the typed digits too. Number("1e-999"), for example, becomes 0 (no limit).
    const valid = wholeNumber
      ? /^\d+$/.test(draft.trim()) && parsed >= min && parsed <= max
      : Number.isFinite(parsed);
    setInvalid(wholeNumber && !valid);
    if (!valid) {
      setDraft(String(value));
      return;
    }
    const next = wholeNumber ? parsed : Math.min(max, Math.max(min, parsed));
    setDraft(String(next));
    onCommit(next);
  }
  return <>
    <div className="relative">
      <input
        {...name}
        aria-describedby={invalid ? errorId : name["aria-describedby"]}
        className={`h-8 w-full rounded-md border border-line bg-white px-2 ${wholeNumber && !suffix ? "" : "pr-10"} text-right text-xs text-ink outline-none transition focus:border-brand`}
        inputMode={wholeNumber ? "numeric" : "decimal"}
        value={draft}
        onBlur={commit}
        onChange={(event) => { setInvalid(false); setDraft(event.target.value); }}
        onFocus={() => { focusedRef.current = true; }}
        onKeyDown={(event) => {
          if (event.key === "Enter") event.currentTarget.blur();
          if (event.key === "Escape") {
            event.preventDefault();
            event.stopPropagation();
            // blur fires before React renders the restored draft.
            focusedRef.current = false;
            setInvalid(false);
            setDraft(String(value));
            event.currentTarget.blur();
          }
          if (event.key === "ArrowUp" || event.key === "ArrowDown") {
            event.preventDefault();
            setInvalid(false);
            const base = Number.isFinite(parsed) ? parsed : value;
            setDraft(String(base + (event.key === "ArrowUp" ? step : -step)));
          }
        }}
      />
      {suffix ? <span className="pointer-events-none absolute right-2 top-1/2 -translate-y-1/2 text-[10px] text-muted">{suffix}</span> : null}
    </div>
    {invalid ? <p id={errorId} role="alert" className="col-span-full text-xs text-danger">
      Enter a whole number from {min} to {max.toLocaleString("en-US")}. Still set to {value.toLocaleString("en-US")}{suffix}.
    </p> : null}
  </>;
}
