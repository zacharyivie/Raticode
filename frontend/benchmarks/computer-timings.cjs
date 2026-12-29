// Only the hidden provider benchmark installs this controller factory.
const { AsyncLocalStorage } = require("node:async_hooks");
const { createComputerControl } = require("../electron/computer-control.cjs");

const ms = (value) => Math.round(value * 1000) / 1000;

function outcome(result) {
  if (result.observationError) return "observation_error";
  if (result.stopped) return "stopped";
  if (result.paused) return "paused";
  return "ok";
}

function createComputerTimings(now = () => performance.now()) {
  const current = new AsyncLocalStorage();
  const pending = new Map();
  let calls = [];

  // The call that opens a prompt and the admin request that closes it run
  // in different async contexts. Match by id even when calls overlap.
  function approvalsChanged({ approvals = [] }) {
    const at = now();
    for (const [id, wait] of pending) {
      if (!approvals.some((item) => item.id === id)) {
        wait.end = at;
        pending.delete(id);
      }
    }
    const call = current.getStore();
    if (!call) return;
    for (const { id, kind } of approvals) {
      if (pending.has(id)) continue;
      const wait = { kind, start: at };
      pending.set(id, wait);
      call.waits.push(wait);
    }
  }

  function createControl(options) {
    // Keep live getters such as markVersion on the original overlay.
    const overlay = Object.create(options.overlay);
    overlay.state = (view) => {
      approvalsChanged(view);
      options.overlay.state(view);
    };
    const control = createComputerControl({ ...options, overlay });
    const handle = control.handle;
    control.handle = (request, ...args) => {
      const action = ["observe", "act", "point", "ask", "next", "queue"].includes(request.action) ? request.action : "unknown";
      const call = { action, start: now(), waits: [], outcome: "incomplete", bytes: 0, unchanged: false };
      calls.push(call);
      return current.run(call, async () => {
        try {
          const reply = await handle(request, ...args);
          const { result, image } = reply;
          call.bytes = image ? Buffer.byteLength(image.data, "base64") : 0;
          call.unchanged = result.imageUnchanged === true;
          call.outcome = outcome(result);
          return reply;
        } catch (error) {
          call.outcome = "error";
          throw error;
        } finally {
          call.end = now();
        }
      });
    };
    return control;
  }

  function snapshot() {
    const at = now();
    let busyUntil = 0;
    return calls.map((call, index) => {
      const end = call.end ?? at;
      const duration = end - call.start;
      const gap = index ? ms(Math.max(0, call.start - busyUntil)) : null;
      busyUntil = Math.max(busyUntil, end);
      let approval = 0;
      const approvals = call.waits.map((wait) => {
        const elapsed = (wait.end ?? end) - wait.start;
        approval += elapsed;
        return { kind: wait.kind, duration_ms: ms(elapsed) };
      });
      return {
        action: call.action,
        outcome: call.outcome,
        start_ms: ms(call.start - calls[0].start),
        gap_ms: gap,
        duration_ms: ms(duration),
        approval_ms: ms(approval),
        approvals,
        desktop_ms: ms(duration - approval),
        image_bytes: call.bytes,
        image_unchanged: call.unchanged,
      };
    });
  }

  return { createControl, snapshot, reset() { calls = []; } };
}

module.exports = { createComputerTimings };
