// The backend's DesktopPathGrantStore TTL (PATH_GRANT_TTL_SECONDS) is 15 minutes.
const BACKEND_GRANT_TTL_MS = 15 * 60 * 1000;
// An acknowledged grant is reused this long, measured from request start with a
// monotonic clock, not from acknowledgment. Renewal used to ride only on the renderer:
// Rem's context poll asks once a minute, later when the window is in the background,
// and with the cache at 14 minutes a poll landing a moment early put the renewal at the
// 15th minute, the moment the backend dropped the grant, so Rem stopped every running
// task as "outside the approved Raticode desktop roots". 10 minutes leaves 5 to spare.
const GRANT_CACHE_MS = 10 * 60 * 1000;
// The main process renews each grant on its own timer too (renewDue, every
// RENEW_CHECK_MS), so a renderer that freezes or is suspended doesn't let it lapse. It
// keeps doing so for KEEP_ALIVE_MS after the renderer last asked for the folder, as long
// as one task turn may run; after that a closed project's folder lapses as before.
const RENEW_CHECK_MS = 60 * 1000;
const KEEP_ALIVE_MS = 2 * 60 * 60 * 1000;

function createPathGrantQueue({ now = () => performance.now() } = {}) {
  const cached = new Map();
  const pending = new Map();
  const queue = [];
  const activeIds = new Set();
  // Each folder the renderer asked for: its handle, how to register it, and when.
  const asked = new Map();
  let generation = 0;
  let active = 0;

  function drain() {
    while (active < 4) {
      const index = queue.findIndex(job => !activeIds.has(job.handle.grantId));
      if (index < 0) return;
      const job = queue.splice(index, 1)[0];
      active++;
      activeIds.add(job.handle.grantId);
      const started = now();
      Promise.resolve().then(() => {
        if (job.generation !== generation) throw new Error("Backend restarted. Retry folder access.");
        return job.register();
      }).then(value => {
        if (job.generation !== generation) throw new Error("Backend restarted. Retry folder access.");
        cached.set(job.handle.grantId, { path: job.handle.path, expires: started + GRANT_CACHE_MS });
        return value;
      }).catch(error => {
        if (job.generation === generation) cached.delete(job.handle.grantId);
        throw error;
      }).finally(() => {
        if (pending.get(job.key) === job.promise) pending.delete(job.key);
        active--;
        activeIds.delete(job.handle.grantId);
        drain();
      }).then(job.resolve, job.reject);
    }
  }

  function request(handle, register) {
    const key = JSON.stringify([handle.grantId, handle.path]);
    if (pending.has(key)) return pending.get(key);
    const ack = cached.get(handle.grantId);
    if (!activeIds.has(handle.grantId) && ack?.path === handle.path && ack.expires > now()) return Promise.resolve();
    cached.delete(handle.grantId);
    let resolve, reject;
    const promise = new Promise((yes, no) => { resolve = yes; reject = no; });
    pending.set(key, promise);
    queue.push({ key, handle: { ...handle }, register, resolve, reject, promise, generation });
    drain();
    return promise;
  }

  return {
    reset() {
      generation++;
      cached.clear();
      pending.clear();
      asked.clear();
      for (const job of queue.splice(0)) job.reject(new Error("Backend restarted. Retry folder access."));
    },
    register(handle, register) {
      asked.set(handle.grantId, { handle: { ...handle }, register, at: now() });
      return request(handle, register);
    },
    // Renew every grant the renderer asked for within KEEP_ALIVE_MS whose acknowledgment
    // has expired, without counting as an ask. A failure is retried on the next check.
    renewDue() {
      const renewals = [];
      for (const [grantId, entry] of asked) {
        if (now() - entry.at > KEEP_ALIVE_MS) {
          asked.delete(grantId);
          continue;
        }
        const ack = cached.get(grantId);
        if (ack?.path === entry.handle.path && ack.expires > now()) continue;
        renewals.push(request(entry.handle, entry.register).catch(() => {}));
      }
      return Promise.all(renewals);
    },
  };
}

module.exports = { createPathGrantQueue, GRANT_CACHE_MS, BACKEND_GRANT_TTL_MS, RENEW_CHECK_MS, KEEP_ALIVE_MS };
