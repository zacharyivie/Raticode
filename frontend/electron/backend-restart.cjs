// Restarting the backend (a Feature Preview change, Settings › Developer › Restart)
// keeps the Raticode window, so scroll positions, open views and loaded data stay.
// The window is told each step over BACKEND_RESTART_CHANNEL and shows them; when the
// new backend is ready it asks for the API address and token again over
// gofer:api-session, the same way it does after any 401, and its views read again.
//
// The window's content security policy names the backend's address, so the new
// backend starts on the same port. If that port can't be taken again, the backend
// starts on a new one and the caller rebuilds the window, as before. A data folder
// change still rebuilds the window on purpose: everything it holds belongs to the
// old folder.
//
// A backend that stops by itself after it was ready is started again the same way,
// with reason "crash", up to CRASH_RESTART_LIMIT stops in CRASH_RESTART_WINDOW_MS.
//
// A backend that doesn't start at launch is reported to the window that is already open
// as { step: "failed", reason: "startup", message }. Nothing starts it again by itself: a
// held data-folder lock or a taken port usually fails the same way again.
const BACKEND_RESTART_CHANNEL = "gofer:backend-restart";
const CRASH_RESTART_LIMIT = 3;
const CRASH_RESTART_WINDOW_MS = 10 * 60 * 1000;
const STARTUP_MESSAGE_LINES = 6;
const STARTUP_MESSAGE_LINE_CHARS = 300;
// Backend log records below a warning, as backend-log.cjs echoes them: what started, not what failed.
const ROUTINE_LOG_LINE = /^(?:DEBUG|INFO) [\w.-]+: /;

function portOf(apiBaseUrl) {
  try {
    const url = new URL(apiBaseUrl);
    return Number(url.port) || 0;
  } catch {
    return 0;
  }
}

function sameOrigin(left, right) {
  try {
    return new URL(left).origin === new URL(right).origin;
  } catch {
    return false;
  }
}

// stop() stops the old backend and frees its data-folder lock; start(port) starts a new
// one (port 0 picks any free port) and resolves with { apiBaseUrl, apiToken }.
// notify(status) sends { step, reason } to the window: stopping, starting, then the
// caller sends ready or failed. Resolves with the backend and whether the window can stay.
async function restartBackendKeepingWindow({ reason = "restart", windowApiBaseUrl, stop, start, notify = () => {}, log = () => {} }) {
  notify({ step: "stopping", reason });
  await stop();
  notify({ step: "starting", reason });
  const port = portOf(windowApiBaseUrl);
  let backend;
  try {
    backend = await start(port);
  } catch (error) {
    if (!port) throw error;
    log(`The backend could not start again on port ${port} (${error?.message || error}); starting it on a new port and reopening the window.`);
    backend = await start(0);
  }
  return { backend, keepWindow: sameOrigin(backend.apiBaseUrl, windowApiBaseUrl) };
}

// "exit code 1" or "signal SIGKILL", as the app log says it.
function describeBackendExit({ exitCode, signal } = {}) {
  return signal ? `signal ${signal}` : `exit code ${exitCode ?? "unknown"}`;
}

// Returns backendStopped({ exitCode, signal }, context) for each unexpected stop. Fewer
// than `limit` stops in the last `windowMs` call restart(exit, context); the stop that
// reaches the limit calls fail(status, context) with the window's failed status instead.
function createCrashRestarts({ restart, fail, log = () => {}, now = Date.now, limit = CRASH_RESTART_LIMIT, windowMs = CRASH_RESTART_WINDOW_MS }) {
  const stops = [];
  const minutes = Math.round(windowMs / 60000);
  return function backendStopped({ exitCode = null, signal = null } = {}, context) {
    const at = now();
    while (stops.length && at - stops[0] >= windowMs) stops.shift();
    stops.push(at);
    const exit = { exitCode, signal };
    if (stops.length < limit) {
      log(`Restarting the backend after it stopped unexpectedly (${stops.length} of ${limit} in ${minutes} min)`);
      return restart(exit, context);
    }
    log(`The backend stopped unexpectedly ${stops.length} times in ${minutes} min, so it isn't started again`);
    return fail({
      step: "failed",
      reason: "crash",
      restarted: false,
      ...exit,
      message: `The backend stopped unexpectedly ${stops.length} times in ${minutes} minutes (last ${describeBackendExit(exit)}), so Raticode didn't start it again.`,
    }, context);
  };
}

// The part of a start error the window shows: its first lines, less routine log lines, and
// its last line when that was cut, since a Python traceback ends with the error itself. The
// error can hold the last 64 KB of the backend's stderr; the app log keeps all of it. The
// caller redacts the result: redactLog keeps only the first 32 KB, which can drop the end.
function backendErrorSummary(message) {
  const all = String(message ?? "").split(/\r?\n/).map(line => line.trimEnd()).filter(line => line.trim());
  const telling = all.filter(line => !ROUTINE_LOG_LINE.test(line));
  const lines = (telling.length ? telling : all)
    .map(line => (line.length > STARTUP_MESSAGE_LINE_CHARS ? `${line.slice(0, STARTUP_MESSAGE_LINE_CHARS - 1)}…` : line));
  const shown = lines.length > STARTUP_MESSAGE_LINES
    ? [...lines.slice(0, STARTUP_MESSAGE_LINES - 2), "…", lines.at(-1)]
    : lines;
  return shown.join("\n");
}

module.exports = {
  BACKEND_RESTART_CHANNEL,
  CRASH_RESTART_LIMIT,
  CRASH_RESTART_WINDOW_MS,
  createCrashRestarts,
  describeBackendExit,
  restartBackendKeepingWindow,
  backendErrorSummary,
};
