// Live voice's instruction queue for RT Computer Use, kept in the desktop's memory.
//
// Each finished phrase goes to a fast model call that rewrites the whole queue
// (renderer → backend), and the result is applied here. Rem's worker turn takes
// one instruction at a time with computer_next. A taken instruction stays in
// the queue, marked running, until the worker names it as finished. When an
// update changes, displaces or removes the running instruction, the worker is
// steered: its next Computer call returns the reason instead of acting. The
// overlay bar and the thread show the same view (view()).
const crypto = require("node:crypto");

const MAX_INSTRUCTIONS = 32;
const MAX_TEXT = 500;
// The finished instructions the update call sees, so "Go to YouTube" can be
// read as "in Firefox" after "Go to Firefox" ran.
const FINISHED_KEPT = 3;
// The utterances kept with an instruction for its permission warning check.
const REVIEW_CHARS = 2048;

function cleanText(value) {
  return typeof value === "string" ? value.replace(/\s+/g, " ").trim().slice(0, MAX_TEXT) : "";
}

function quoted(text) {
  return `“${text}”`;
}

function createInstructionQueue({ now = () => Date.now(), newId = () => crypto.randomBytes(4).toString("hex") } = {}) {
  let items = [];
  let finished = [];
  // Instructions finished since the update call read the queue: their ids may come back.
  const finishedIds = new Map();
  let steer = "";
  let taken = 0;
  // The instruction the worker took last, so it can still finish one the user
  // put something before while it worked.
  let lastTaken = null;
  // When the user or the worker last changed the queue.
  let touchedAt = now();

  function uniqueId() {
    let id;
    do id = newId(); while (items.some(item => item.id === id) || finishedIds.has(id));
    return id;
  }

  function add(text, review) {
    items.push({ id: uniqueId(), text, running: false, review: review.slice(-REVIEW_CHARS), reviewed: false, at: now() });
  }

  const running = () => items.find(item => item.running) || null;

  // What the update call, the bar and the worker may see. Never the review text.
  function view() {
    return {
      instructions: items.map(({ id, text, running: active, at }) => ({ id, text, state: active ? "running" : "waiting", at })),
      finished: finished.slice(-FINISHED_KEPT),
      touchedAt,
    };
  }

  function steerWith(message) {
    steer = message;
    return message;
  }

  // Applies the queue the update call wrote, or adds the heard words at the end
  // when the call failed (next === null). Returns the steering message for the
  // running worker, or "" when its instruction is unchanged.
  function apply(next, heard) {
    heard = cleanText(heard);
    touchedAt = now();
    const before = running();
    if (!Array.isArray(next)) {
      if (heard) add(heard, heard);
      return "";
    }
    const byId = new Map(items.map(item => [item.id, item]));
    const used = new Set();
    const result = [];
    // One over the limit is enough for the renderer to see it and stop.
    for (const entry of next.slice(0, MAX_INSTRUCTIONS + 1)) {
      const text = cleanText(entry?.text);
      if (!text) continue;
      const id = typeof entry.id === "string" ? entry.id : "";
      const old = byId.get(id);
      if (old && !used.has(id)) {
        used.add(id);
        const changed = text !== old.text;
        result.push({ ...old, text, ...(changed ? { review: `${old.review} ${heard}`.slice(-REVIEW_CHARS), reviewed: false } : {}) });
        continue;
      }
      // Finished while the call ran: unchanged, it is done; reworded, the new part is still to do.
      if (finishedIds.get(id) === text) continue;
      result.push({ id: uniqueId(), text, running: false, review: heard, reviewed: false, at: now() });
    }
    items = result;
    if (!before) return "";
    const index = items.findIndex(item => item.id === before.id);
    if (index === -1) {
      return steerWith(`The user cancelled ${quoted(before.text)}. Stop working on it now. Nothing more was sent. `
        + "Don't undo what is done unless the user asks. Call computer_next for what comes next.");
    }
    const item = items[index];
    if (index > 0) {
      // Something now comes first: the worker drops back to it, and this waits.
      item.running = false;
      return steerWith(`The user put another instruction before ${quoted(before.text)}. Stop working on it now; `
        + "it stays in the queue. Nothing more was sent. Call computer_next to take the first instruction.");
    }
    if (item.text !== before.text) {
      return steerWith(`The user changed the instruction you're working on. It is now ${quoted(item.text)}. `
        + "Stop what you were doing; nothing more was sent. Observe the screen again, then carry on with the "
        + `changed instruction and call computer_next with finished "${item.id}" when it is done.`);
    }
    return "";
  }

  // Takes the first instruction, or returns the one still running. The worker
  // must finish an instruction before it can take another.
  function take() {
    const current = running();
    if (current) {
      // The worker now has the current wording.
      current.takenText = current.text;
      return { item: current, again: true };
    }
    const item = items[0];
    if (!item) return null;
    item.running = true;
    item.takenText = item.text;
    lastTaken = item.id;
    taken++;
    touchedAt = now();
    return { item, again: false };
  }

  // The worker says it finished an instruction: the running one, or the one it
  // was working on when the user put another before it. One the user reworded
  // after it was taken stays: the worker hasn't done the new part yet.
  // Returns "finished", "changed" or "" when there is no such instruction.
  function finish(id) {
    const index = items.findIndex(item => item.id === id && (item.running || item.id === lastTaken));
    if (index === -1) return "";
    const item = items[index];
    if (item.text !== item.takenText) return "changed";
    items.splice(index, 1);
    lastTaken = null;
    touchedAt = now();
    finished.push(item.text);
    finished = finished.slice(-FINISHED_KEPT);
    finishedIds.set(item.id, item.text);
    if (finishedIds.size > MAX_INSTRUCTIONS) finishedIds.delete(finishedIds.keys().next().value);
    return "finished";
  }

  // Clear queue, a takeover or a denied approval: the waiting instructions go,
  // the running one stays with the worker.
  function clearWaiting() {
    items = items.filter(item => item.running);
  }

  // The worker turn ended. A running instruction it was steered away from but
  // never heard about waits for the next turn; one it left unfinished is dropped
  // and named, so a worker that can't do it isn't woken for it forever.
  // [keep]: the turn ended while the user had control, so the instruction waits for
  // them to give control back instead.
  function turnEnded({ keep = false } = {}) {
    const left = running();
    const count = taken;
    taken = 0;
    lastTaken = null;
    let dropped = "";
    if (left && (keep || steer || left.text !== left.takenText)) left.running = false;
    else if (left) {
      items = items.filter(item => item !== left);
      dropped = left.text;
    }
    steer = "";
    return { taken: count, dropped };
  }

  return {
    apply, take, finish, clearWaiting, turnEnded, view, running,
    // The user gave control back: the queue is in use again, not stale.
    touch() { touchedAt = now(); },
    get size() { return items.length; },
    get waiting() { return items.filter(item => !item.running).length; },
    // The steering message, once: whoever reads it is now told.
    takeSteer() {
      const message = steer;
      steer = "";
      // A steer about the running instruction carries its new wording.
      const current = running();
      if (message && current) current.takenText = current.text;
      return message;
    },
    get steering() { return Boolean(steer); },
  };
}

module.exports = { MAX_INSTRUCTIONS, createInstructionQueue };
