const { redactLog } = require("./app-log.cjs");

// Lets the main process read the studio's running JavaScript stack while it hangs.
// Electron 45 answers collectJavaScriptCallStack() with "Website owner has not opted in"
// unless the page's response carries this header (electron/electron#45356); the
// enable-features switch from Electron's example changes nothing there. The header
// only opts in to stacks: with no Reporting-Endpoints header nothing is sent anywhere.
const DOCUMENT_POLICY = "include-js-call-stacks-in-crash-reports";
const STACK_WAIT_MS = 3000;
const STACK_LINES = 12;
const GB = 1024 ** 3;

function machineState(os) {
  const memory = `${(os.freemem() / GB).toFixed(1)} GB of ${(os.totalmem() / GB).toFixed(1)} GB memory free`;
  // Windows has no load average: os.loadavg() is always zeros there.
  if (os.platform() === "win32") return `load average unknown on Windows, ${memory}`;
  const cpus = typeof os.availableParallelism === "function" ? os.availableParallelism() : os.cpus().length;
  return `load average ${os.loadavg()[0].toFixed(2)} over 1 minute on ${cpus} CPUs, ${memory}`;
}

function stackText(stack) {
  const lines = String(stack).split("\n").map((line) => line.trimEnd()).filter((line) => line.trim());
  const shown = lines.slice(0, STACK_LINES);
  if (lines.length > shown.length) shown.push(`    ... ${lines.length - shown.length} more lines`);
  return redactLog(shown.join("\n"));
}

// Logs one warning per freeze of `window`, however often Electron repeats
// "unresponsive", and how long it lasted once it is "responsive" again. The hung
// page's JavaScript stack follows the warning when Chromium hands it over within
// STACK_WAIT_MS; it never resolves when no JavaScript runs, so nothing waits on it.
function watchWindowHangs(window, webContents, log, os, {
  now = () => Date.now(), stackWaitMs = STACK_WAIT_MS, setTimer = setTimeout, clearTimer = clearTimeout,
} = {}) {
  let frozenAt = null;
  let freeze = 0;

  function collectStack(thisFreeze) {
    let request;
    try {
      const frame = webContents.isDestroyed() ? null : webContents.mainFrame;
      if (typeof frame?.collectJavaScriptCallStack !== "function") return;
      request = Promise.resolve(frame.collectJavaScriptCallStack());
    } catch (error) {
      log("info", `Could not ask the hung Raticode window for its JavaScript stack: ${error.message}`);
      return;
    }
    let timer;
    const cap = new Promise((resolve) => {
      timer = setTimer(() => resolve(null), stackWaitMs);
      timer?.unref?.();
    });
    void Promise.race([request, cap]).then((stack) => {
      clearTimer(timer);
      // A late answer from an earlier freeze says nothing about this one.
      if (thisFreeze !== freeze || typeof stack !== "string" || !stack.trim()) return;
      // Without frames it is Chromium's reason, such as "Website owner has not opted in".
      if (!/^\s*at /m.test(stack)) {
        log("info", `Chromium gave no JavaScript stack for the hung Raticode window: ${redactLog(stack.trim().split("\n")[0].slice(0, 300))}`);
        return;
      }
      log("info", `The hung Raticode window was running this JavaScript:\n${stackText(stack)}`);
    }, (error) => {
      clearTimer(timer);
      log("info", `Could not get the hung Raticode window's JavaScript stack: ${error?.message || error}`);
    });
  }

  window.on("unresponsive", () => {
    if (frozenAt !== null) return;
    frozenAt = now();
    freeze += 1;
    log("warn", `The Raticode window stopped responding: ${machineState(os)}`);
    collectStack(freeze);
  });
  window.on("responsive", () => {
    if (frozenAt === null) return;
    const seconds = Math.round((now() - frozenAt) / 1000);
    frozenAt = null;
    log("info", `The Raticode window is responding again after ${seconds} s`);
  });
}

module.exports = { DOCUMENT_POLICY, STACK_WAIT_MS, machineState, watchWindowHangs };
