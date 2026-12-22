import { useEffect, useState } from "react";
import { ensureGoferApiToken } from "./api.js";

// A backend restart that keeps the window (electron/backend-restart.cjs) sends
// { step, reason, message } for each step; a restart after the backend stopped by
// itself (reason "crash") also sends its exitCode or signal, and a backend that didn't start
// at launch sends only { step: "failed", reason: "startup", message }. The window shows them over the app and,
// once the backend is ready, asks for its address and token again and wakes every
// view that reads on a timer, so they read from the new backend straight away.
const STEPS = Object.freeze([
  { id: "stopping", label: "Stopping the backend" },
  { id: "starting", label: "Starting the backend" },
  { id: "ready", label: "Ready" },
]);

const REASONS = Object.freeze({
  "feature-preview": () => "Feature Preview changed, so the backend restarts to read it.",
  restart: () => "Restarting the backend as you asked.",
  crash: status => `The backend stopped unexpectedly (${describeExit(status)}), so Raticode is starting it again.`,
});

// "exit code 1" or "signal SIGKILL", as the desktop app log says it.
function describeExit({ exitCode, signal } = {}) {
  if (signal) return `signal ${signal}`;
  return Number.isInteger(exitCode) ? `exit code ${exitCode}` : "no exit code";
}

// How long "Ready" stays on screen before the overlay goes.
const READY_SHOWN_MS = 700;

// Where a failed start's full error is: its first lines show in the overlay (output).
function logsLine(output) {
  return output ? "Open logs has the whole error." : "Open logs has what went wrong.";
}

// The overlay's content for a status, or null when nothing is restarting.
export function backendRestartView(status) {
  if (!status?.step) return null;
  const failed = status.step === "failed";
  // A launch that failed: the window opened before the backend was ready, so there were no
  // restart steps. Nothing tries again by itself; a held data-folder lock or a taken port
  // usually fails the same way, so the user chooses when.
  if (failed && status.reason === "startup") {
    const output = status.message || "";
    return {
      title: "The backend didn't start",
      detail: `Raticode's views can't load without it. ${logsLine(output)}`,
      output,
      failed,
      retry: "Try again",
      steps: [],
    };
  }
  // The stop that reaches the cap of automatic restarts: nothing was started, so no steps.
  if (failed && status.restarted === false) {
    return {
      title: "The backend keeps stopping",
      detail: status.message || "The backend stopped unexpectedly too often, so Raticode didn't start it again.",
      failed,
      retry: "Restart backend",
      steps: [],
    };
  }
  const reached = failed ? STEPS.findIndex(step => step.id === "starting") : STEPS.findIndex(step => step.id === status.step);
  if (reached < 0) return null;
  const output = failed ? status.message || "" : "";
  return {
    title: failed ? "The backend didn't start" : status.step === "ready" ? "The backend is ready" : "Restarting the backend",
    detail: failed
      ? logsLine(output)
      : `${(REASONS[status.reason] || REASONS.restart)(status)} Your window and open work stay as they are.`,
    output,
    failed,
    ...(failed ? { retry: "Restart backend" } : {}),
    steps: STEPS.map((step, index) => ({
      ...step,
      // The backend had already stopped by itself; there was nothing to stop.
      label: step.id === "stopping" && status.reason === "crash" ? "The backend stopped" : step.label,
      state: index < reached || status.step === "ready" ? "done"
        : index === reached ? (failed ? "failed" : "active")
          : "waiting",
    })),
  };
}

// After a restart, views that read on a timer (startPolling) read again when the window
// gets focus; this wakes them all without waiting for their next turn.
function wakeViews(target = globalThis.window) {
  target?.dispatchEvent?.(new Event("focus"));
}

// Subscribes to the desktop's restart steps; returns the current status or null.
export function useBackendRestart(desktop = globalThis.window?.goferDesktop) {
  const [status, setStatus] = useState(null);
  useEffect(() => {
    if (!desktop?.onBackendRestart) return undefined;
    let hideTimer;
    const unsubscribe = desktop.onBackendRestart(next => {
      clearTimeout(hideTimer);
      setStatus(next);
      if (next?.step !== "ready") return;
      void ensureGoferApiToken(undefined, { refresh: true }).catch(() => {}).finally(() => wakeViews());
      hideTimer = setTimeout(() => setStatus(null), READY_SHOWN_MS);
    });
    return () => {
      clearTimeout(hideTimer);
      unsubscribe?.();
    };
  }, [desktop]);
  return [status, () => setStatus(null)];
}
