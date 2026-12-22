// Batch metadata and message updates before crossing the Electron bridge. The
// latest pending snapshot wins; deletion remains an ordered, acknowledged job.
//
// At most `maxActive` threads are sent at a time. The rest wait here, where a waiting
// thread costs only its latest job: its messages are read when it is sent. Sending
// every changed thread at once filled the desktop's archive queue and each extra
// thread was refused as busy. A busy answer is retried after a growing pause, so the
// save is never dropped.
export function createConversationArchiveScheduler({
  reportError = () => {}, schedule = queueMicrotask, maxActive = 4,
  pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms)), retryMs = 1000, maxRetryMs = 30000,
} = {}) {
  const threads = new Map();
  const waiting = [];
  let sending = 0;
  function release() {
    sending--;
    const next = waiting.shift();
    if (next) { next[1].waiting = false; flush(...next); }
  }
  function flush(threadId, state) {
    if (state.active || state.scheduled || state.waiting) return;
    if (sending >= maxActive) { state.waiting = true; waiting.push([threadId, state]); return; }
    sending++;
    state.scheduled = true;
    schedule(async () => {
      state.scheduled = false;
      const job = state.jobs.shift();
      if (!job) { threads.delete(threadId); release(); return; }
      state.active = true;
      let saved = false;
      let busy = false;
      try {
        const result = await job.run();
        busy = result?.busy === true;
        if (!busy && result?.warnings?.length) reportError(new Error(result.warnings.join("; ")));
        saved = !busy;
      } catch (error) { reportError(error); }
      if (busy) {
        // A newer snapshot of the thread replaces this one; otherwise it goes first again.
        const next = state.jobs[0];
        if (next && !next.deleted && !job.deleted) next.waiters.unshift(...job.waiters);
        else state.jobs.unshift(job);
        const delay = state.retryMs = Math.min(state.retryMs ? state.retryMs * 2 : retryMs, maxRetryMs);
        // The slot stays taken during the pause, so a busy archive gets fewer requests.
        await pause(delay);
      } else {
        state.retryMs = 0;
        for (const resolve of job.waiters) resolve(saved);
      }
      state.active = false;
      release();
      if (state.jobs.length) flush(threadId, state);
      else threads.delete(threadId);
    });
  }
  return function enqueue(threadId, run, { deleted = false } = {}) {
    let state = threads.get(threadId);
    if (!state) { state = { active: false, scheduled: false, waiting: false, retryMs: 0, jobs: [] }; threads.set(threadId, state); }
    return new Promise((resolve) => {
      const last = state.jobs.at(-1);
      if (last && !last.deleted && !deleted) {
        last.run = run;
        last.waiters.push(resolve);
      } else state.jobs.push({ run, deleted, waiters: [resolve] });
      flush(threadId, state);
    });
  };
}
