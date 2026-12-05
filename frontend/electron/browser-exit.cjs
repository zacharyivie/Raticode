// Why a browser Raticode started (Chrome, Edge or Firefox) stopped before
// it was ready, worded from its exit and the last thing it wrote to stderr.

// Chrome's own log prefix, e.g. "[123:456:1202/101010.123:FATAL:zygote_host_impl_linux.cc(127)] ".
const CHROMIUM_PREFIX = /^\[[^\]]*:[A-Z]+:[^\]]*\]\s*/;

// The line that says what went wrong: the last FATAL line, else the last
// ERROR line that isn't from the crash reporter, else the last line. An
// abort ends with stack frames, so the last lines alone rarely say why.
function lastProblem(stderr) {
  const lines = String(stderr || "").split(/\r?\n/).map((line) => line.trim()).filter(Boolean);
  const last = (test) => [...lines].reverse().find(test);
  const line = last((text) => /\bFATAL\b/.test(text))
    || last((text) => /\bERROR\b/.test(text) && !/crashpad/i.test(text))
    || lines.at(-1)
    || "";
  const problem = line.replace(CHROMIUM_PREFIX, "");
  return problem.length > 500 ? `${problem.slice(0, 499)}…` : problem;
}

// "exited before it was ready (SIGABRT). <problem>", naming the exit code or
// the signal that stopped the browser.
function exitBeforeReady(name, code, signal, stderr) {
  return `${name} exited before it was ready (${code ?? signal ?? "unknown"}). ${lastProblem(stderr)}`.trim();
}

// Waits until `stream` has delivered what the process wrote, or `ms` passes.
// A child's "exit" can come before the last of its stderr is read.
function streamDrained(stream, ms = 500) {
  if (!stream || stream.readableEnded || stream.destroyed) return Promise.resolve();
  return new Promise((resolve) => {
    const timer = setTimeout(done, ms);
    function done() {
      clearTimeout(timer);
      stream.off?.("end", done);
      stream.off?.("close", done);
      resolve();
    }
    stream.once("end", done);
    stream.once("close", done);
  });
}

module.exports = { exitBeforeReady, lastProblem, streamDrained };
