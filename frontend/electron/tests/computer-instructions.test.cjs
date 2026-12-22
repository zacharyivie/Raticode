const test = require("node:test");
const assert = require("node:assert/strict");
const { createInstructionQueue } = require("../computer-instructions.cjs");

function queue() {
  let next = 0;
  return createInstructionQueue({ now: () => 1000, newId: () => `i${++next}` });
}

const texts = q => q.view().instructions.map(item => item.text);
const states = q => q.view().instructions.map(item => item.state);

// What the update call answered at each step of the user's example. It keeps an
// item's id when it merges into or rewords that item.
function deadmau5(q) {
  const steps = [];
  const say = (heard, answer) => {
    const steer = q.apply(answer(q.view().instructions), heard);
    steps.push(texts(q));
    return steer;
  };
  return {
    steps,
    firefox: () => say("Go to firefox", () => [{ id: null, text: "Go to firefox" }]),
    youtube: () => say("Go to YouTube", ([first]) => [{ id: first?.id ?? null, text: "Go to YouTube in Firefox" }]),
    weirdest: () => say("Play the weirdest video on my homepage", ([first]) => [
      { id: first.id, text: "Go to YouTube in Firefox and play the weirdest video on my homepage" },
    ]),
    before: () => say("Actually go to YouTube music and play deadmau5", ([first]) => [
      { id: null, text: "Go to YouTube music and play deadmau5" },
      { id: first.id, text: first.text },
    ]),
  };
}

test("the user's four-step example restructures the queue instead of appending", () => {
  const q = queue();
  assert.deepEqual(texts(q), []);
  const example = deadmau5(q);
  example.firefox();
  example.youtube();
  example.weirdest();
  example.before();
  assert.deepEqual(example.steps, [
    ["Go to firefox"],
    ["Go to YouTube in Firefox"],
    ["Go to YouTube in Firefox and play the weirdest video on my homepage"],
    ["Go to YouTube music and play deadmau5", "Go to YouTube in Firefox and play the weirdest video on my homepage"],
  ]);
  // A merged instruction keeps its place and identity in the queue.
  assert.deepEqual(q.view().instructions.map(item => item.id), ["i2", "i1"]);
});

test("the same example steers a worker that already took the first instruction", () => {
  const q = queue();
  const example = deadmau5(q);
  example.firefox();
  const { item } = q.take();
  assert.equal(item.text, "Go to firefox");
  assert.match(example.youtube(), /changed the instruction you're working on\. It is now “Go to YouTube in Firefox”/);
  assert.equal(q.takeSteer().length > 0, true);
  assert.equal(q.takeSteer(), "", "a steer is delivered once");
  assert.equal(q.take().again, true, "the changed instruction is still the running one");
  assert.match(example.weirdest(), /It is now “Go to YouTube in Firefox and play the weirdest video/);
  q.takeSteer();
  // "Before that" puts a new instruction first: the running one waits again.
  assert.match(example.before(), /put another instruction before/);
  assert.deepEqual(states(q), ["waiting", "waiting"]);
  q.takeSteer();
  assert.equal(q.take().item.text, "Go to YouTube music and play deadmau5");
});

test("an update can remove and reorder waiting instructions", () => {
  const q = queue();
  q.apply([{ id: null, text: "Open Mail" }, { id: null, text: "Open Calendar" }, { id: null, text: "Open Notes" }], "three");
  const [mail, calendar, notes] = q.view().instructions;
  assert.equal(q.apply([{ id: notes.id, text: notes.text }, { id: mail.id, text: mail.text }], "notes first, skip calendar"), "");
  assert.deepEqual(texts(q), ["Open Notes", "Open Mail"]);
  // Unknown or repeated ids become new instructions; empty ones are dropped.
  q.apply([{ id: "made-up", text: "Open Files" }, { id: mail.id, text: "Open Mail" }, { id: mail.id, text: "Open Mail again" }, { id: null, text: " " }], "x");
  assert.deepEqual(texts(q), ["Open Files", "Open Mail", "Open Mail again"]);
  assert.notEqual(q.view().instructions[0].id, "made-up");
  assert.ok(!q.view().instructions.some(item => item.id === calendar.id));
});

test("removing the running instruction tells the worker to stop it", () => {
  const q = queue();
  q.apply([{ id: null, text: "Send the report to Pat" }, { id: null, text: "Open Calendar" }], "both");
  const running = q.take().item;
  const [, calendar] = q.view().instructions;
  const steer = q.apply([{ id: calendar.id, text: calendar.text }], "actually stop that");
  assert.match(steer, /cancelled “Send the report to Pat”\. Stop working on it now/);
  assert.equal(q.running(), null);
  assert.equal(q.finish(running.id), "", "a cancelled instruction can't be finished");
  assert.equal(q.take().item.text, "Open Calendar");
});

test("an instruction stays in the queue until the worker finishes it", () => {
  const q = queue();
  q.apply([{ id: null, text: "Open Calendar" }, { id: null, text: "Open Mail" }], "x");
  const first = q.take();
  assert.equal(first.again, false);
  assert.deepEqual(states(q), ["running", "waiting"]);
  assert.equal(q.size, 2);
  // Taking again before finishing gives the same instruction back.
  assert.equal(q.take().item, first.item);
  assert.equal(q.take().again, true);
  assert.equal(q.finish("unknown"), "");
  assert.equal(q.finish(q.view().instructions[1].id), "", "a waiting instruction can't be finished");
  assert.equal(q.finish(first.item.id), "finished");
  assert.deepEqual(texts(q), ["Open Mail"]);
  assert.deepEqual(q.view().finished, ["Open Calendar"]);
  assert.equal(q.take().item.text, "Open Mail");
  q.finish(q.running().id);
  assert.equal(q.take(), null);
});

test("an update that lands after its instruction finished keeps only new work", () => {
  const q = queue();
  q.apply([{ id: null, text: "Go to firefox" }], "Go to firefox");
  const { item } = q.take();
  const read = q.view().instructions;
  q.finish(item.id);
  // The call read the queue before the finish: an unchanged item is done...
  q.apply([{ id: read[0].id, text: "Go to firefox" }], "uh");
  assert.deepEqual(texts(q), []);
  // ...but a reworded one still has work to do.
  q.apply([{ id: read[0].id, text: "Go to YouTube in Firefox" }], "Go to YouTube");
  assert.deepEqual(texts(q), ["Go to YouTube in Firefox"]);
  assert.notEqual(q.view().instructions[0].id, read[0].id);
});

test("a failed update adds the words at the end, and Clear keeps the running instruction", () => {
  const q = queue();
  q.apply([{ id: null, text: "Open Calendar" }], "Open Calendar");
  q.take();
  assert.equal(q.apply(null, "  then   open Mail "), "");
  assert.deepEqual(texts(q), ["Open Calendar", "then open Mail"]);
  assert.equal(q.waiting, 1);
  q.clearWaiting();
  assert.deepEqual(texts(q), ["Open Calendar"]);
  assert.deepEqual(states(q), ["running"]);
});

test("a turn's end drops an unfinished instruction but keeps one the worker was steered from", () => {
  const q = queue();
  q.apply([{ id: null, text: "Open Calendar" }, { id: null, text: "Open Mail" }], "x");
  q.take();
  assert.deepEqual(q.turnEnded(), { taken: 1, dropped: "Open Calendar" });
  assert.deepEqual(texts(q), ["Open Mail"]);
  const { item } = q.take();
  q.apply([{ id: item.id, text: "Open Mail and read the newest message" }], "and read the newest");
  assert.equal(q.steering, true);
  assert.deepEqual(q.turnEnded(), { taken: 1, dropped: "" });
  assert.equal(q.steering, false);
  assert.deepEqual(states(q), ["waiting"]);
  assert.deepEqual(q.turnEnded(), { taken: 0, dropped: "" });
});

test("the worker can finish an instruction the user put another before, but not one they reworded", () => {
  const q = queue();
  q.apply([{ id: null, text: "Go to YouTube in Firefox" }], "Go to YouTube in Firefox");
  const { item } = q.take();
  // "Before that, open Mail" displaces it while the worker is finishing it.
  q.apply([{ id: null, text: "Open Mail" }, { id: item.id, text: item.text }], "before that open Mail");
  assert.deepEqual(states(q), ["waiting", "waiting"]);
  assert.equal(q.finish(item.id), "finished", "work already done isn't done twice");
  assert.deepEqual(texts(q), ["Open Mail"]);

  const mail = q.take().item;
  q.apply([{ id: mail.id, text: "Open Mail and read the newest message" }], "and read the newest message");
  assert.equal(q.finish(mail.id), "changed", "the new part isn't done yet");
  assert.deepEqual(states(q), ["running"]);
  assert.equal(q.turnEnded().dropped, "", "an instruction reworded under the worker waits for the next turn");
  assert.deepEqual(states(q), ["waiting"]);
  const again = q.take().item;
  assert.equal(again.text, "Open Mail and read the newest message");
  assert.equal(q.finish(again.id), "finished");

  // Taking it again or reading the steer gives the worker the new wording.
  q.apply([{ id: null, text: "Open Calendar" }], "Open Calendar");
  const calendar = q.take().item;
  q.apply([{ id: calendar.id, text: "Open Calendar on next week" }], "on next week");
  assert.equal(q.take().again, true);
  assert.equal(q.finish(calendar.id), "finished");
  q.apply([{ id: null, text: "Open Notes" }], "Open Notes");
  const notes = q.take().item;
  q.apply([{ id: notes.id, text: "Open Notes and start a list" }], "and start a list");
  assert.match(q.takeSteer(), /It is now “Open Notes and start a list”/);
  assert.equal(q.finish(notes.id), "finished");
  assert.equal(q.take(), null);
});

test("the view says when the queue last changed", () => {
  let clock = 1000;
  let next = 0;
  const q = createInstructionQueue({ now: () => clock, newId: () => `i${++next}` });
  assert.equal(q.view().touchedAt, 1000);
  clock = 2000;
  q.apply([{ id: null, text: "Open Mail" }], "Open Mail");
  assert.equal(q.view().touchedAt, 2000);
  clock = 3000;
  const { item } = q.take();
  assert.equal(q.view().touchedAt, 3000);
  clock = 4000;
  q.finish(item.id);
  assert.equal(q.view().touchedAt, 4000);
});
