import { useState } from "react";
import { Check, Circle, X } from "lucide-react";
import SteadySpinner from "./SteadySpinner.jsx";
import { backendRestartView, useBackendRestart } from "../lib/backendRestart.js";

function StepIcon({ state }) {
  if (state === "done") return <Check aria-hidden="true" className="text-emerald-600 dark:text-emerald-400" size={14} />;
  if (state === "active") return <SteadySpinner aria-hidden="true" className="motion-safe:animate-spin text-muted" size={14} />;
  if (state === "failed") return <X aria-hidden="true" className="text-red-600 dark:text-red-400" size={14} />;
  return <Circle aria-hidden="true" className="text-muted" size={10} />;
}

// Shown over the app while the backend restarts behind the window. The window stays,
// so the app underneath keeps its views; the scrim only stops clicks that the stopped
// backend couldn't answer. It sits above every other layer, Settings (z-120, where
// Restart and Feature Preview are clicked) and the full-screen browser (z-200) included.
// A failure offers the Developer settings' Restart backend (Try again after a failed
// launch) and Open logs actions.
function BackendRestartView({ status, onClose, developer }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  // Restart backend first asks about unsaved files in the window, so the overlay
  // steps aside until the restart's own steps arrive or the user cancels.
  const [asking, setAsking] = useState(false);
  const view = backendRestartView(status);
  if (!view || asking) return null;
  async function act(action) {
    setBusy(true); setError(""); setAsking(action === "restart");
    try {
      // Opening a folder answers with an error message, or "" when it opened.
      const result = await developer.action(action);
      if (typeof result === "string" && result) throw new Error(result);
    } catch (cause) { setError(cause?.message || String(cause)); }
    finally { setBusy(false); setAsking(false); }
  }
  return (
    <div className="fixed inset-0 z-[210] grid place-items-center ui-scrim px-4" data-testid="backend-restart">
      <section aria-live="polite" className="ui-dialog w-full max-w-sm p-4" role={view.failed ? "alert" : "status"}>
        <h2 className="text-sm font-semibold text-ink">{view.title}</h2>
        <p className="mt-1 text-xs text-strong">{view.detail}</p>
        {view.output ? <pre aria-label="Error" className="workflow-scrollbar mt-2 max-h-40 min-w-0 overflow-auto whitespace-pre-wrap break-words rounded-md border border-line bg-slate-50 px-2.5 py-2 font-mono text-[11px] leading-4 text-slate-700 dark:bg-[#111113] dark:text-[#b9b9b9]" tabIndex={0}>{view.output}</pre> : null}
        {view.steps.length ? <ol className="mt-3 space-y-1.5 text-sm" aria-label="Restart steps">
          {view.steps.map(step => (
            <li key={step.id} className={`flex items-center gap-2 ${step.state === "waiting" ? "text-muted" : "text-ink"}`}>
              <span className="grid w-4 place-items-center"><StepIcon state={step.state} /></span>
              <span>{step.label}</span>
              <span className="sr-only">{step.state === "done" ? "(done)" : step.state === "active" ? "(in progress)" : step.state === "failed" ? "(failed)" : ""}</span>
            </li>
          ))}
        </ol> : null}
        {view.failed && error ? <p className="mt-3 text-xs text-red-700 dark:text-red-400">{error}</p> : null}
        {view.failed ? <div className="mt-4 flex flex-wrap justify-end gap-2">
          {developer?.action ? <>
            <button type="button" className="ui-button" disabled={busy} onClick={() => void act("logs")}>Open logs</button>
            <button type="button" className="ui-button ui-button--primary" disabled={busy} onClick={() => void act("restart")}>{view.retry}</button>
          </> : null}
          <button type="button" className="ui-button" onClick={onClose}>Close</button>
        </div> : null}
      </section>
    </div>
  );
}

export function BackendRestartOverlay({ desktop = globalThis.window?.goferDesktop } = {}) {
  const [status, dismiss] = useBackendRestart(desktop);
  // A new step starts with no error from an earlier button press.
  return <BackendRestartView key={status?.step || "none"} status={status} onClose={dismiss} developer={desktop?.developer} />;
}
