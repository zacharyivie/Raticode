// One field per declared workflow input. The Run dialog and the Tests panel's case form
// draw the same controls; coerceWorkflowParameters turns their drafts into typed values.
import { runParameterDraftValue } from "../lib/workflowRunSetup.js";

// compact draws the smaller controls of the Tests panel; note adds a line under the control,
// and placeholder shows in an empty field (and as a choice list's empty option).
export function RunParameterField({ compact = false, error, idPrefix = "run-param", name, note = "", onChange, placeholder = "", spec, value }) {
  const id = `${idPrefix}-${name}`;
  const label = spec.label || name;
  const commonClass = compact
    ? "mt-0.5 w-full rounded-md border border-line bg-white px-2 py-1 text-[12px] text-ink outline-none focus:border-brand"
    : "mt-1 w-full rounded-md border border-line bg-white px-3 py-2 text-sm outline-none focus:border-brand";
  const helpClass = compact ? "mt-0.5 block text-[11px] text-muted" : "mt-1 block text-xs text-muted";
  const inputType =
    spec.type === "number" || spec.type === "integer"
      ? "number"
      : spec.type === "date"
        ? "date"
        : spec.type === "time"
          ? "time"
          : spec.type === "datetime"
            ? "datetime-local"
            : spec.type === "secret" || spec.password
              ? "password"
              : "text";
  return (
    <label className={compact ? "block text-[12px]" : "block text-sm"} htmlFor={id}>
      <span className={compact ? "block font-medium text-ink" : "font-medium"}>
        {label}
        {spec.required ? <span className="text-rose-600"> *</span> : null}
      </span>
      {spec.description ? (
        <span className={compact ? "block text-[11px] text-muted" : "mt-0.5 block text-xs text-muted"}>{spec.description}</span>
      ) : null}
      {spec.type === "boolean" ? (
        <input
          id={id}
          className={compact ? "mt-1.5 h-4 w-4 rounded border-line" : "mt-2 h-4 w-4 rounded border-line"}
          type="checkbox"
          checked={Boolean(value)}
          onChange={(event) => onChange(event.target.checked)}
        />
      ) : spec.type === "enum" ? (
        <select
          id={id}
          className={commonClass}
          value={value ?? ""}
          onChange={(event) => onChange(event.target.value)}
        >
          <option value="">{placeholder || "Select..."}</option>
          {(spec.choices ?? []).map((choice) => (
            <option key={String(choice)} value={choice}>
              {String(choice)}
            </option>
          ))}
        </select>
      ) : spec.type === "text" || spec.type === "multiline" ? (
        <textarea
          id={id}
          className={`${commonClass} ${compact ? "min-h-16" : "min-h-24"} resize-y`}
          placeholder={placeholder || undefined}
          value={value ?? ""}
          onChange={(event) => onChange(event.target.value)}
        />
      ) : spec.type === "array" || spec.type === "object" ? (
        <textarea
          id={id}
          className={`${commonClass} ${compact ? "min-h-[52px]" : "min-h-16"} resize-y font-mono`}
          placeholder={placeholder || undefined}
          spellCheck={false}
          value={runParameterDraftValue(spec, value)}
          onChange={(event) => onChange(event.target.value)}
        />
      ) : (
        <input
          id={id}
          className={commonClass}
          type={inputType}
          placeholder={placeholder || undefined}
          value={value ?? ""}
          min={spec.min ?? spec.schema?.minimum}
          max={spec.max ?? spec.schema?.maximum}
          step={spec.type === "integer" ? 1 : spec.type === "number" ? "any" : undefined}
          pattern={spec.pattern}
          onChange={(event) => onChange(event.target.value)}
        />
      )}
      {spec.type === "array" || spec.type === "object" ? (
        <span className={helpClass}>
          {spec.type === "array" ? 'JSON list, e.g. ["a", "b"]' : 'JSON object, e.g. {"key": "value"}'}
        </span>
      ) : null}
      {spec.type === "file" || spec.type === "folder" ? (
        <span className={helpClass}>
          Enter a path accessible to the runner.
        </span>
      ) : null}
      {note ? <span className={helpClass}>{note}</span> : null}
      {error ? <span className={compact ? "mt-0.5 block text-[11px] text-rose-700" : "mt-1 block text-xs text-rose-700"}>{error}</span> : null}
    </label>
  );
}
