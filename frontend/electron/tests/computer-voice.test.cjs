const test = require("node:test");
const assert = require("node:assert/strict");
const { createComputerControl } = require("../computer-control.cjs");
const { KeyboardRefusal } = require("../computer-x11.cjs");

const queueItems = state => state.queue.instructions.map(({ id, text }) => ({ id, text }));

function desktop(t, options = {}) {
  const events = [];
  const revoked = [];
  const driver = {
    kind: "x11",
    point: { x: 10, y: 10 },
    async pointer() { return driver.point; },
    async windows() { return [{ id: 1, app: "firefox", title: "Calendar", x: 0, y: 0, width: 800, height: 600, focused: true }]; },
    async screen() { return { width: 800, height: 600 }; },
    async keys() {},
  };
  let listener;
  const updates = [];
  const control = createComputerControl({
    driver, revokeOwner: owner => revoked.push(owner),
    onVoiceState(state) { events.push(state); listener?.(state); },
    ...options,
  });
  t.after(() => control.stop());
  const owner = "a".repeat(32);
  const bridge = {
    onState(fn) { listener = fn; return () => { listener = null; }; },
    async update(action, id, threadId, interruption, message) {
      updates.push({ action, id, threadId, interruption });
      return control.liveVoice(action, id, owner, interruption, message);
    },
  };
  const start = () => control.liveVoice("start", "voice", owner);
  const act = () => control.handle({ agent: owner, action: "act", screenshot: false, actions: [{ type: "key", keys: "right", intent: "Next day" }] });
  // What the update call would write: the queue as it is, then these instructions.
  const say = (...texts) => control.liveVoice("update-queue", "voice", owner, 0, {
    items: [...queueItems(control.liveVoice("status", "voice", owner)), ...texts.map(text => ({ id: null, text }))],
    heard: texts.join(" "),
  });
  const next = (extra = {}) => control.handle({ agent: owner, action: "next", ...extra });
  // Live voice input belongs to an instruction Rem took from the queue.
  const instruct = async text => { say(text); return (await next()).result.instruction; };
  // "Pause" said to live voice.
  const pause = () => control.liveVoice("pause", "voice", owner);
  return { control, bridge, updates, events, revoked, start, owner, act, driver, say, next, instruct, pause };
}

test("live voice replies stay local to the current bar and yield to approvals", async t => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  let bar;
  const { start, control, act, owner, events, instruct } = desktop(t, {
    overlay: { state: view => { bar = view; }, hideMarks() {} },
  });
  start();
  await instruct("Show the next day");
  control.liveVoice("working", "voice", owner);
  control.liveVoice("reply", "old", owner, 0, "old session");
  control.liveVoice("reply", "voice", "other", 0, "wrong owner");
  assert.equal(bar.reply, "");
  control.liveVoice("failure", "voice", owner, 0, "Firefox is unavailable.");
  assert.equal(bar.failed, true);
  assert.equal(bar.reply, "Firefox is unavailable.");
  // The paired phone is trusted like this desktop: its status shows the reply too.
  assert.equal(control.status().reply, "Firefox is unavailable.");
  assert.equal(control.status().failed, true);
  control.openVoiceThread();
  assert.equal(events.at(-1).openThread, true);
  const pending = act();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(bar.approvals.length, 1);
  control.liveVoice("reply", "voice", owner, 0, "Allow");
  assert.equal(bar.approvals.length, 1);
  control.answer(bar.approvals[0].id, "deny");
  assert.equal((await pending).result.done, 0);
  control.stop();
  control.liveVoice("reply", "voice", owner, 0, "late result");
  assert.equal(bar.active, false);
  t.mock.timers.tick(1000);
  control.liveVoice("start", "next", owner);
  control.liveVoice("reply", "next", owner, 0, "New session");
  t.mock.timers.tick(9000);
  assert.equal(bar.reply, "New session");
});

test("the bar shows what live voice heard until Rem answers, and words that didn't answer its question", async t => {
  let bar;
  const { start, control, act, owner, instruct, pause } = desktop(t, {
    overlay: { state: view => { bar = view; }, hideMarks() {} },
  });
  start();
  const hear = words => control.liveVoice("heard", "voice", owner, 0, words);
  hear("how many rats are in rata code");
  assert.equal(bar.hint, "You said “how many rats are in rata code”. Waiting for Rem.");
  // The phone's card gets the same line.
  assert.equal(control.status().heard, bar.hint);
  // Muted right after it: the bar still says how to unmute.
  control.liveVoice("mute", "voice", owner, 0, { muted: true, spoken: true });
  assert.equal(bar.hint, "You said “how many rats are in rata code”. Waiting for Rem. Say “unmute” or click the microphone.");
  control.liveVoice("mute", "voice", owner, 0, { muted: false, spoken: true });
  hear("");
  assert.equal(bar.hint, undefined);
  assert.equal(control.status().heard, "");
  hear("word ".repeat(60));
  assert.ok(bar.hint.length < 140 && bar.hint.includes("…”"), bar.hint);
  hear("");

  // A question or a pause: words that didn't answer it looked like they were never heard.
  await instruct("Show the next day");
  const answer = (reply, words) => control.liveVoice("answer", "voice", owner, control.liveVoice("status", "voice", owner).interruption, { reply, words });
  const pending = act();
  await new Promise(resolve => setImmediate(resolve));
  answer("", "I guess so");
  assert.equal(bar.hint, "Heard “I guess so”. Say “yes” to allow or “no” to deny.");
  answer("no", "No");
  await pending;
  assert.equal(bar.hint, undefined);
  pause();
  assert.equal(bar.hint, "Say “continue” or press Resume to give control back.", "the earlier miss isn't shown again");
  answer("", "uh maybe later");
  assert.equal(bar.hint, "Heard “uh maybe later”. Say “continue” or press Resume to give control back.");
  answer("yes", "Continue");
  assert.equal(bar.hint, undefined);
});

test("a live voice message stays until a newer one replaces it or its x button dismisses it", t => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  let bar;
  const { start, control, owner } = desktop(t, {
    overlay: { state: view => { bar = view; }, hideMarks() {} },
  });
  const report = (action, message) => control.liveVoice(action, "voice", owner, 0, message);
  start();
  assert.equal(control.dismissReply(), false, "nothing to dismiss yet");
  report("reply", "Calendar is open.");
  t.mock.timers.tick(10_000);
  assert.equal(bar.reply, "Calendar is open.");
  report("failure", "Calendar couldn't load next week.");
  assert.equal(bar.reply, "Calendar couldn't load next week.");
  assert.equal(bar.failed, true);
  // Starting the next instruction and an empty report leave it in place.
  report("working");
  report("reply", "");
  t.mock.timers.tick(15 * 60 * 1000);
  assert.equal(bar.failed, true);
  assert.equal(bar.reply, "Calendar couldn't load next week.");
  assert.equal(control.dismissReply(), true);
  assert.equal(bar.reply, "");
  assert.equal(bar.failed, false);
  report("reply", "Next week is showing.");
  assert.equal(bar.reply, "Next week is showing.");
  assert.equal(bar.failed, false);
});

test("live voice reserves one thread and double Escape stops it before the first tool call", async t => {
  const { start, control, owner, events, revoked } = desktop(t);
  start();
  assert.equal(control.status().voice, "starting");
  assert.equal(control.status().owner, owner);
  assert.throws(start, /Stop/);
  control.liveVoice("listening", "voice");
  assert.equal(control.status().voice, "listening");
  await assert.rejects(control.handle({ agent: "b".repeat(32), action: "observe" }), /another thread/);
  await assert.rejects(control.handle({ agent: owner, action: "observe" }, { isActive: () => false }), /ended/);
  control.liveVoice("stop", "old-id");
  control.escape();
  assert.equal(control.status().active, true);
  control.escape();
  assert.deepEqual(revoked, [owner]);
  assert.deepEqual(events.at(-1), { id: "voice", active: false, reason: "escape" });
  assert.equal(control.status().active, false);
  assert.equal(control.status().session, "");
  assert.equal(control.status().voiceSource, "");
});

test("live voice keeps a pause and action counts across turns but never carries an approval over", async t => {
  const { start, control, act, pause, events, revoked, owner, instruct } = desktop(t);
  start();
  control.liveVoice("listening", "voice");
  await instruct("Show the next day");
  async function approve() {
    const task = act();
    await new Promise(resolve => setImmediate(resolve));
    assert.equal(events.at(-1).waiting, true);
    const [prompt] = control.status().approvals;
    assert.equal(control.answer(prompt.id, "allow"), true);
    assert.equal((await task).result.done, 1);
    return prompt.id;
  }
  const first = await approve();
  pause();
  assert.equal(events.at(-1).paused, true);
  control.grantsEnded(new Set());
  assert.equal(control.status().paused, true);
  assert.equal(control.status().steps, 1);
  assert.equal(control.answer(first, "allow"), false);
  assert.equal(control.resume(), true);
  // Rem looks again before acting after a takeover.
  await control.handle({ agent: owner, action: "observe", screenshot: false });
  await approve();
  assert.equal(control.status().steps, 2);
  assert.equal(control.stop("remote"), true);
  assert.deepEqual(revoked, [owner]);
  assert.deepEqual(events.at(-1), { id: "voice", active: false, reason: "remote" });
});

test("live voice has no time limit: it keeps running and Rem keeps acting past the session cap", async t => {
  let clock = 0;
  const { start, control, events, revoked, owner, act, instruct } = desktop(t, {
    limits: { sessionMs: 5 }, now: () => clock, permissions: () => ({ auto: true, seen: true }),
  });
  start();
  await new Promise(resolve => setTimeout(resolve, 20));
  clock = 3 * 60 * 60 * 1000;
  assert.equal(control.status().active, true);
  assert.ok(!events.some(state => state.active === false), "live voice never ends on its own");
  await instruct("Show the next day");
  assert.equal((await act()).result.done, 1, "a turn three hours in still acts");
  assert.deepEqual(revoked, []);
  // A session without live voice keeps its cap.
  control.stop();
  await control.handle({ agent: owner, action: "observe", screenshot: false });
  clock += 10;
  await assert.rejects(act(), /reached its 30-minute limit/);
});

test("a live voice session reads the action limit once and counts actions across turns", async t => {
  let limit = 2;
  const { control, start, act, revoked, owner, instruct } = desktop(t, {
    actionLimit: () => limit, permissions: () => ({ auto: true, seen: true }),
  });
  start();
  limit = 0;
  await instruct("Show the next days");
  assert.equal((await act()).result.done, 1);
  control.grantsEnded(new Set());
  assert.equal(control.status().steps, 1);
  assert.equal((await act()).result.done, 1);
  const stopped = await act();
  assert.equal(stopped.result.done, 0);
  assert.match(stopped.result.stopped, /stopped after 2 actions, the action limit set in Settings/);
  assert.deepEqual(revoked, [owner]);
  assert.equal(control.status().active, false);
});


test("the worker takes one instruction at a time, keeps it queued until it says it finished, and goes on to the next", async t => {
  let bar;
  const { control, start, owner, say, next, revoked } = desktop(t, {
    overlay: { state: view => { bar = view; }, hideMarks() {} },
  });
  start();
  control.liveVoice("dispatch", "voice", owner, 0, { sequence: 1 });
  say("Open Calendar", "Open Mail");
  const shown = () => bar.queue.map(({ text, state }) => `${state}: ${text}`);
  assert.deepEqual(shown(), ["waiting: Open Calendar", "waiting: Open Mail"]);
  const first = (await next()).result;
  assert.equal(first.instruction.text, "Open Calendar");
  assert.equal(first.waiting, 1);
  assert.deepEqual(shown(), ["running: Open Calendar", "waiting: Open Mail"], "a taken instruction stays in the queue");
  // Asking again before finishing gives the same instruction back.
  const again = (await next()).result;
  assert.equal(again.instruction.id, first.instruction.id);
  assert.match(again.note, /still working on this instruction/);
  const read = (await control.handle({ agent: owner, action: "queue" })).result;
  assert.equal(read.running, first.instruction.id);
  assert.deepEqual(read.instructions.map(item => item.state), ["running", "waiting"]);
  // Finishing one takes the next in the same call, without ending the turn.
  const second = (await next({ finished: first.instruction.id, result: "Calendar is open." })).result;
  assert.equal(second.instruction.text, "Open Mail");
  assert.equal(bar.reply, "Calendar is open.");
  assert.deepEqual(shown(), ["running: Open Mail"]);
  const empty = (await next({ finished: second.instruction.id })).result;
  assert.equal(empty.empty, true);
  assert.match(empty.note, /queue is empty.*end your turn/);
  assert.deepEqual(bar.queue, []);
  const ended = control.liveVoice("finished", "voice", owner, 0, 1);
  assert.deepEqual([ended.taken, ended.dropped], [2, ""]);
  assert.deepEqual(revoked, [owner], "the turn's access ends with it");
  // Another thread has no queue to read. The paired phone's status shows the queue.
  assert.match((await control.handle({ agent: "b".repeat(32), action: "next" })).result.stopped, /no live voice instruction queue/);
  say("Open Notes");
  assert.deepEqual(control.status().queue, [{ text: "Open Notes", state: "waiting" }]);
});

// Rem's look in Skyrim was refused, and Rem finished "find a wolf and kill it" at once,
// facing a wall. The first finish right after a failed or refused action hands the
// instruction back to try another way; a second one, or one after progress, goes through.
test("finishing an instruction right after a failed action gives it back once to try another way", async t => {
  const { control, start, owner, say, next, driver } = desktop(t, { permissions: () => ({ seen: true, auto: true }) });
  start();
  say("Find a wolf and kill it", "Open the map");
  const { id } = (await next()).result.instruction;
  const press = () => control.handle({ agent: owner, action: "act", screenshot: false, actions: [{ type: "key", keys: "w", intent: "Walk" }] });
  // A view this display doesn't have: the call fails before any input.
  const unavailable = () => control.handle({ agent: owner, action: "act", screenshot: false, waylandApp: "steam_app_489830",
    actions: [{ type: "key", keys: "w", intent: "Walk" }] });
  await assert.rejects(unavailable(), /unavailable on this display/);
  const back = (await next({ finished: id, result: "Couldn't find a wolf." })).result;
  assert.equal(back.finished, false);
  assert.equal(back.instruction.id, id, "the same instruction, still running");
  assert.match(back.note, /Not marked finished.*Don't give up.*try another way.*truly stuck/);
  assert.deepEqual(control.status().queue.map(({ state }) => state), ["running", "waiting"]);
  assert.notEqual(control.status().reply, "Couldn't find a wolf.", "nothing shown on the bar yet");
  // Truly stuck: the second finish goes through and takes the next instruction.
  const following = (await next({ finished: id, result: "Tried the door and the stairs; the game ignores Rem's keys." })).result;
  assert.equal(following.instruction.text, "Open the map");

  // A batch that stops early counts too. One that goes through after it clears it.
  const map = following.instruction.id;
  // The keyboard layout has no key for the batch's second action: the batch stops there.
  const keys = driver.keys;
  driver.keys = async (combo) => { if (combo === "m") throw new KeyboardRefusal('The keyboard layout has no key for "m".'); };
  const stopped = (await control.handle({ agent: owner, action: "act", screenshot: false,
    actions: [{ type: "key", keys: "w", intent: "Walk" }, { type: "key", keys: "m", intent: "Open the map" }] })).result;
  driver.keys = keys;
  assert.equal(stopped.done, 1);
  assert.ok(stopped.stopped, JSON.stringify(stopped));
  const retried = (await next({ finished: map })).result;
  assert.equal(retried.finished, false);
  assert.equal((await press()).result.done, 1);
  assert.equal((await next({ finished: map })).result.empty, true);
});

test("live voice input needs a taken instruction, even in Auto mode", async t => {
  const { control, start, act, owner, say, next } = desktop(t, { permissions: () => ({ seen: true, auto: true }) });
  start();
  say("Show the next day");
  const refused = (await act()).result;
  assert.equal(refused.done, 0);
  assert.match(refused.stopped, /computer_next before acting/);
  // Looking is fine; acting waits for the instruction.
  await control.handle({ agent: owner, action: "observe", screenshot: false });
  await next();
  assert.equal((await act()).result.done, 1);
});

test("a change to the running instruction stops the batch under way and steers the worker", async t => {
  const { control, start, owner, say, next, driver } = desktop(t, { permissions: () => ({ seen: true, auto: true }) });
  start();
  const { id } = (await (say("Show the next day"), next())).result.instruction;
  const pressed = Promise.withResolvers();
  const release = Promise.withResolvers();
  let keys = 0;
  driver.keys = async () => { keys++; pressed.resolve(); await release.promise; };
  const batch = control.handle({ agent: owner, action: "act", screenshot: false,
    actions: Array(3).fill({ type: "key", keys: "right", intent: "Next day" }) });
  await pressed.promise;
  // The update call merged "and the one after" into the running instruction.
  control.liveVoice("update-queue", "voice", owner, 0, { items: [{ id, text: "Show the next two days" }], heard: "and the one after" });
  release.resolve();
  const stopped = (await batch).result;
  assert.equal(keys, 1, "the rest of the batch never ran");
  assert.match(stopped.stopped, /the user spoke/);
  const steered = (await control.handle({ agent: owner, action: "act", screenshot: false,
    actions: [{ type: "key", keys: "right", intent: "Next day" }] })).result;
  assert.equal(steered.done, 0);
  assert.match(steered.stopped, /changed the instruction you're working on\. It is now “Show the next two days”/);
  await assert.rejects(control.handle({ agent: owner, action: "act", screenshot: false,
    actions: [{ type: "key", keys: "right", intent: "Next day" }] }), /Observe the screen again/);
  await control.handle({ agent: owner, action: "observe", screenshot: false });
  assert.equal((await control.handle({ agent: owner, action: "act", screenshot: false,
    actions: [{ type: "key", keys: "right", intent: "Next day" }] })).result.done, 1);
  assert.equal((await next({ finished: id })).result.empty, true, "the steered instruction finishes once");
});

test("cancelling or displacing the running instruction steers the worker to what comes next", async t => {
  const { control, start, owner, say, next } = desktop(t, { permissions: () => ({ seen: true, auto: true }) });
  start();
  say("Send the report to Pat", "Open Calendar");
  const { id } = (await next()).result.instruction;
  const calendar = control.liveVoice("status", "voice", owner).queue.instructions[1];
  // "Actually don't send it": the update call left the running instruction out.
  control.liveVoice("update-queue", "voice", owner, 0, { items: [{ id: calendar.id, text: calendar.text }], heard: "actually don't send it" });
  const cancelled = (await control.handle({ agent: owner, action: "observe", screenshot: false })).result;
  assert.match(cancelled.stopped, /cancelled “Send the report to Pat”/);
  const following = (await next({ finished: id })).result;
  assert.match(following.note, /isn't in the queue any more/);
  assert.equal(following.instruction.text, "Open Calendar");
  // "Before that, open Mail" puts a new instruction first; Calendar waits again.
  control.liveVoice("update-queue", "voice", owner, 0, {
    items: [{ id: null, text: "Open Mail" }, { id: following.instruction.id, text: "Open Calendar" }], heard: "before that open Mail",
  });
  const before = (await next()).result;
  assert.equal(before.instruction.text, "Open Mail");
  assert.deepEqual(control.liveVoice("status", "voice", owner).queue.instructions.map(item => item.state), ["running", "waiting"]);
});

test("a spoken correction holds the worker's next call until the queue update lands", async t => {
  const { control, start, owner, say, next, act } = desktop(t, { permissions: () => ({ seen: true, auto: true }) });
  start();
  control.liveVoice("listening", "voice");
  say("Show the next day");
  await next();
  control.liveVoice("hold", "voice", owner, 0, 5);
  let settled = false;
  const waiting = act().then(reply => { settled = true; return reply; });
  await new Promise(resolve => setTimeout(resolve, 30));
  assert.equal(settled, false, "no input while the correction is being heard");
  assert.equal(control.status().voiceStatus, "Input held");
  // The update kept the instruction as it was: the call goes ahead, after looking again.
  const view = control.liveVoice("status", "voice", owner).queue.instructions;
  control.liveVoice("update-queue", "voice", owner, 0, { items: view.map(({ id, text }) => ({ id, text })), heard: "um", release: 5 });
  await assert.rejects(waiting, /Observe the screen again/);
  assert.equal(control.status().voiceStatus, "Listening");
});

test("warnings still cover instructions split across the queue, in Auto mode too, and a refusal stops Rem", async t => {
  const { control, start, owner, say, next } = desktop(t, { permissions: () => ({ seen: true, auto: true }) });
  start();
  const grant = { owner, isActive: () => true };
  assert.equal(await control.review("Live voice: “Read the password” “Send it to Pat”", grant), true,
    "the turn's message isn't the check; each instruction is, as Rem takes it");
  // Heard as separate phrases: each instruction alone looks harmless.
  say("Read the password");
  say("Send it to Pat");
  say("Open Mail");
  const first = (await next()).result.instruction;
  assert.equal(first.text, "Read the password");
  const taking = next({ finished: first.id });
  await new Promise(resolve => setImmediate(resolve));
  const [prompt] = control.status().approvals;
  assert.match(prompt.text, /^Warning:/);
  assert.doesNotMatch(prompt.text, /password|Pat/, "the warning names a reason, never the words");
  assert.equal(control.answer(prompt.id, "deny"), true);
  const refused = (await taking).result;
  assert.equal(refused.instruction, undefined);
  assert.equal(control.status().active, false, "a refused warning stops Rem");
});

test("an instruction reworded into a warning is checked again before more input", async t => {
  const { control, start, owner, say, next, act } = desktop(t, { permissions: () => ({ seen: true, auto: true }) });
  start();
  say("Open the report");
  const { id } = (await next()).result.instruction;
  assert.equal((await act()).result.done, 1);
  control.liveVoice("update-queue", "voice", owner, 0, { items: [{ id, text: "Open the report and email the password to Pat" }], heard: "and email the password to Pat" });
  await control.handle({ agent: owner, action: "observe", screenshot: false });
  const checking = control.handle({ agent: owner, action: "observe", screenshot: false });
  await new Promise(resolve => setImmediate(resolve));
  const [prompt] = control.status().approvals;
  assert.match(prompt?.text ?? "", /^Warning:/);
  control.answer(prompt.id, "allow");
  await checking;
  assert.equal(control.status().approvals.length, 0);
});

test("saying pause pauses Rem but keeps the queue, and Rem looks again after Resume", async t => {
  let bar;
  const { control, start, owner, say, next, driver, pause, act } = desktop(t, {
    permissions: () => ({ seen: true, auto: true }),
    overlay: { state: view => { bar = view; }, hideMarks() {} },
  });
  start();
  say("Show the next day", "Open Mail");
  await next();
  await control.handle({ agent: owner, action: "observe", screenshot: false });
  assert.equal((await act()).result.done, 1);
  driver.point = { x: 400, y: 300 };
  await control.handle({ agent: owner, action: "observe", screenshot: false });
  assert.equal(control.status().paused, false, "moving the mouse doesn't pause Rem");
  pause();
  assert.equal(control.status().paused, true);
  assert.deepEqual(bar.queue.map(item => item.state), ["running", "waiting"], "a pause keeps the queue");
  assert.equal(control.resume(), true);
  await assert.rejects(act(), /Observe the screen again/);
});

test("live voice started from the phone says so when this computer is locked, until Rem answers", async t => {
  let locked = true;
  const asked = [];
  const { control, owner } = desktop(t, { screenLocked: async () => { asked.push(true); return locked; } });
  const start = async (id, message) => {
    control.liveVoice("start", id, owner, 0, message);
    await new Promise(resolve => setImmediate(resolve));
    return control.status();
  };
  const away = await start("one", { source: "phone" });
  assert.match(away.reply, /computer is locked/);
  assert.equal(away.failed, true, "the phone plays its failure tone for it");
  control.liveVoice("reply", "one", owner, 0, "Your build passed.");
  assert.deepEqual([control.status().reply, control.status().failed], ["Your build passed.", false]);
  control.stop();
  locked = false;
  assert.equal((await start("two", { source: "phone" })).reply, "");
  control.stop();
  // Someone at the computer can see it.
  locked = true;
  asked.length = 0;
  assert.equal((await start("three")).reply, "");
  assert.deepEqual(asked, []);
});

test("the phone's status says why its live voice ended, until the next session", t => {
  const { control, owner } = desktop(t);
  const end = (source, message) => {
    control.liveVoice("start", "one", owner, 0, source ? { source } : undefined);
    const before = control.status().replyNumber;
    assert.equal(control.status().ending, null, "a new session starts without the last one's reason");
    control.liveVoice("stop", "one", owner, 0, message);
    const { active, ending, replyNumber } = control.status();
    assert.equal(active, false);
    return [ending, replyNumber - before];
  };
  assert.deepEqual(end("phone", { why: "Stopped. Rem didn't get “Open my email”.", failed: true }), [{ text: "Stopped. Rem didn't get “Open my email”.", failed: true }, 1]);
  assert.deepEqual(end("phone", undefined), [null, 0]);
  // Someone at the computer sees it on screen.
  assert.deepEqual(end("", { why: "Nothing was heard.", lost: true }), [null, 0]);
});

test("the paired phone's status names the session, the queue, the reply and what the window allows", t => {
  let ready = { canStart: true, wakeWord: "computer", phoneWake: true };
  let bar;
  const { control, owner, say } = desktop(t, {
    phoneReady: () => ready,
    overlay: { state: view => { bar = view; }, hideMarks() {} },
  });
  const idle = control.status();
  assert.deepEqual([idle.active, idle.canStart, idle.wakeWord, idle.phoneWake, idle.session], [false, true, "computer", true, ""]);
  control.liveVoice("start", "voice", owner, 0, { source: "phone" });
  say("Open Calendar");
  control.liveVoice("reply", "voice", owner, 0, "Calendar is open.");
  const busy = control.status();
  assert.equal(busy.session, "voice");
  assert.equal(busy.voiceSource, "phone");
  assert.equal(bar.voiceSource, "phone", "the bar says the phone's microphone is on");
  assert.equal(busy.canStart, false, "live voice is already running");
  assert.deepEqual(busy.queue, [{ text: "Open Calendar", state: "waiting" }]);
  assert.equal(busy.reply, "Calendar is open.");
  // The same words again are a new message for whoever listens on the phone.
  control.liveVoice("reply", "voice", owner, 0, "Calendar is open.");
  assert.equal(control.status().replyNumber, busy.replyNumber + 1);
  // Clear queue from the phone keeps the current instruction and drops the waiting ones.
  assert.equal(control.clearQueue(), true);
  assert.deepEqual(control.status().queue, []);
  control.stop();
  assert.equal(control.clearQueue(), false);
  ready = { canStart: false };
  assert.deepEqual([control.status().canStart, control.status().wakeWord], [false, ""]);
  // A session started from this computer's microphone says so.
  control.liveVoice("start", "desk", owner);
  assert.equal(control.status().voiceSource, "desktop");
});

test("watch answers as soon as the bar changes, at once for an unknown version, and otherwise at its timeout", async t => {
  const { control, owner } = desktop(t);
  const { version } = control.status();
  assert.equal((await control.watch(version + 5, 20_000)).version, version, "a restarted desktop answers at once");
  const waiting = control.watch(version, 20_000);
  let settled = false;
  void waiting.then(() => { settled = true; });
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(settled, false, "nothing changed yet");
  control.liveVoice("start", "voice", owner);
  const changed = await waiting;
  assert.ok(changed.version > version);
  assert.equal(changed.active, true);
  const quiet = control.status().version;
  control.phoneChanged();
  assert.ok(control.status().version > quiet, "the window's readiness for the phone counts as a change");
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const timeout = control.watch(control.status().version, 1000);
  t.mock.timers.tick(1000);
  assert.equal((await timeout).active, true);
});

test("the phone's screen preview is masked like Rem's screenshots and the bar says the phone is watching", async t => {
  t.mock.timers.enable({ apis: ["setTimeout", "Date"] });
  let bar = null;
  const encoded = [];
  const { control, driver } = desktop(t, {
    overlay: { state: view => { bar = view; }, hideMarks() {} },
    ownWindows: () => new Set([2]),
    encode: async (image, size, _stop, options) => {
      encoded.push({ pixels: Buffer.from(image.data), size, options });
      return { data: "anBlZw==", mimeType: "image/jpeg" };
    },
  });
  // Four pixels across: Firefox, a password manager, Raticode's own window and the desktop.
  driver.windows = async () => [
    { id: 1, app: "firefox", title: "Calendar", x: 0, y: 0, width: 1, height: 1 },
    { id: 3, app: "keepassxc", title: "Passwords", x: 1, y: 0, width: 1, height: 1 },
    { id: 2, app: "raticode", title: "Raticode", x: 2, y: 0, width: 1, height: 1 },
  ];
  driver.capture = async () => ({ width: 4, height: 1, data: Buffer.alloc(16, 0x11) });
  assert.equal(control.status().preview, true);
  const frame = await control.preview({ maxSide: 640, quality: 50 });
  assert.equal(frame.jpeg, "anBlZw==");
  assert.deepEqual([frame.width, frame.height], [4, 1]);
  assert.match(frame.digest, /^[0-9a-f]{64}$/);
  const [{ pixels, options }] = encoded;
  assert.deepEqual([...pixels.subarray(0, 4)], [0x11, 0x11, 0x11, 0x11], "a permitted app stays visible");
  assert.deepEqual([...pixels.subarray(4, 12)], Array(8).fill(0x2a), "restricted apps and Raticode are blacked out");
  assert.deepEqual([...pixels.subarray(12, 16)], [0x11, 0x11, 0x11, 0x11]);
  assert.equal(options.quality, 50);
  assert.equal(bar.active, true);
  assert.equal(bar.status, "Your phone is watching the screen.");
  // Without a window list there is nothing to mask with, so nothing is sent.
  driver.windows = async () => null;
  assert.equal((await control.preview()).jpeg, "");
  t.mock.timers.tick(3100);
  assert.equal(bar.active, false, "the notice goes once the phone stops asking");
  // Stop on that bar ends the preview for a while.
  driver.windows = async () => [];
  await control.preview();
  assert.equal(control.stop("button"), true);
  assert.equal(bar.active, false);
  assert.deepEqual(await control.preview(), { jpeg: "", stopped: true });
  t.mock.timers.tick(61_000);
  assert.notEqual((await control.preview()).jpeg, "");
});

const flushed = async (times = 5) => { for (let i = 0; i < times; i++) await new Promise(resolve => setImmediate(resolve)); };
// A spoken answer as the renderer sends it, for the interruption the user is answering.
const spoken = (control, owner, reply, words, interruption = control.liveVoice("status", "voice", owner).interruption) =>
  control.liveVoice("answer", "voice", owner, interruption, { reply, words });

test("saying pause between instructions holds the next one back until the user gives control back", async t => {
  const { control, start, owner, say, pause, events } = desktop(t);
  start();
  control.liveVoice("listening", "voice");
  say("Open Mail");
  pause();
  assert.equal(control.status().paused, true);
  assert.equal(events.at(-1).paused, true, "the window hears that Rem is paused");
  let { interruption } = control.liveVoice("status", "voice", owner);
  control.liveVoice("ready", "voice", owner, interruption);
  assert.equal(control.liveVoice("dispatch", "voice", owner, interruption, { sequence: 1 }).accepted, false);
  assert.deepEqual(control.liveVoice("status", "voice", owner).queue.instructions.map(({ text }) => text), ["Open Mail"]);
  assert.equal(control.resume(), true);
  ({ interruption } = control.liveVoice("status", "voice", owner));
  control.liveVoice("ready", "voice", owner, interruption);
  assert.notEqual(control.liveVoice("dispatch", "voice", owner, interruption, { sequence: 2 }).accepted, false);
});

test("saying continue after a pause gives control back and Rem's waiting input carries on without a question", async t => {
  let bar;
  const { control, start, owner, say, next, driver, pause, act } = desktop(t, {
    permissions: () => ({ seen: true, auto: true }), overlay: { state: view => { bar = view; }, hideMarks() {} },
  });
  start();
  say("Go to any city on the map");
  await next();
  await control.handle({ agent: owner, action: "observe", screenshot: false });
  // A game such as Skyrim moves the pointer, or the user does: Rem carries on.
  driver.point = { x: 400, y: 300 };
  await control.handle({ agent: owner, action: "observe", screenshot: false });
  assert.equal(control.status().paused, false);
  // The user says "pause": Rem is paused.
  pause();
  assert.equal(control.status().paused, true);
  assert.match(bar.hint, /Say “continue” or press Resume/);
  let reply = null;
  const waiting = act().then(value => { reply = value; });
  await flushed();
  assert.equal(reply, null, "Rem's input waits for control to come back");
  assert.deepEqual(control.status().approvals, [], "Rem doesn't ask whether to go to the city it was told to");
  const { interruption } = control.liveVoice("status", "voice", owner);
  assert.equal(spoken(control, owner, "yes", "continue", interruption - 1).answered, undefined, "an answer to an older prompt does nothing");
  assert.equal(spoken(control, owner, "no", "no").answered, "", "no leaves Rem paused");
  assert.equal(control.status().paused, true);
  assert.equal(spoken(control, owner, "yes", "continue").answered, "resume");
  await waiting;
  assert.equal(reply.result.resumed, true);
  assert.equal(reply.result.done, 0, "nothing from before the takeover goes out");
  assert.equal(control.status().paused, false);
  assert.equal((await act()).result.done, 1, "after the fresh look Rem acts again");
});

test("spoken yes and no answer approvals and Rem's question; allowing a warning and the first choice need a click", async t => {
  let bar;
  let mode = { seen: false, auto: false, save(auto) { mode = { seen: true, auto }; } };
  const { control, start, owner, act, say, next } = desktop(t, {
    permissions: () => mode, overlay: { state: view => { bar = view; }, hideMarks() {}, mark() {} },
  });
  start();
  say("Show the next day");
  // The one-time Auto or Manual choice can't be made by voice.
  const taking = next();
  await flushed();
  assert.equal(bar.approvals[0].choices.length, 2);
  assert.deepEqual(spoken(control, owner, "yes", "yes"), { ...control.liveVoice("status", "voice", owner), answered: "", needsClick: true, clickOnly: true });
  assert.equal(spoken(control, owner, "", "Use Auto mode").needsClick, true);
  // The phone is told, so it doesn't ask for a spoken answer. The bar has its own words.
  assert.equal(control.status().approvals[0].click, "any");
  assert.equal("click" in bar.approvals[0], false);
  control.answer(bar.approvals[0].id, "Use Manual mode");
  await taking;
  // Manual mode: the first action in the app waits for an OK, given by voice.
  const first = act();
  await flushed();
  assert.equal(bar.approvals.length, 1);
  assert.match(bar.hint, /Say “yes” to allow or “no” to deny/);
  assert.equal("click" in control.status().approvals[0], false);
  assert.equal(spoken(control, owner, "yes", "Go ahead").answered, "allow");
  assert.equal((await first).result.done, 1);
  // Rem's question: a choice's name, or yes for Continue.
  const city = control.handle({ agent: owner, action: "ask", question: "Which city?", choices: ["Whiterun", "Riften"] });
  await flushed();
  assert.equal(spoken(control, owner, "", "Riften.").answered, "Riften");
  assert.equal((await city).result.answer, "Riften");
  // A choice by its place.
  for (const [said, answer] of [["The second one.", "Riften"], ["Number three", "Solitude"], ["the last one", "Solitude"], ["First", "Whiterun"]]) {
    const place = control.handle({ agent: owner, action: "ask", question: "Which city?", choices: ["Whiterun", "Riften", "Solitude"] });
    await flushed();
    assert.equal(spoken(control, owner, "", "the second one but bigger").answered, "");
    assert.equal(spoken(control, owner, "", "number nine").answered, "");
    assert.equal(spoken(control, owner, "", said).answered, answer, said);
    assert.equal((await place).result.answer, answer);
  }
  const save = control.handle({ agent: owner, action: "ask", question: "Save first?" });
  await flushed();
  assert.equal(spoken(control, owner, "yes", "Yeah").answered, "Continue");
  assert.equal((await save).result.answer, "Continue");
});

test("a spoken yes can't allow a warning, and a spoken no refuses it like a click", async t => {
  let bar;
  const { control, start, owner, say, next } = desktop(t, {
    permissions: () => ({ seen: true, auto: true }), overlay: { state: view => { bar = view; }, hideMarks() {} },
  });
  start();
  say("Read the password");
  say("Send it to Pat");
  const first = (await next()).result.instruction;
  const taking = next({ finished: first.id });
  await flushed();
  assert.match(bar.approvals[0].text, /^Warning:/);
  assert.match(bar.hint, /Say “no” to deny, or click Allow once/);
  assert.equal(control.status().approvals[0].click, "allow");
  assert.deepEqual([spoken(control, owner, "yes", "Yes")].map(({ needsClick, clickOnly }) => [needsClick, clickOnly]), [[true, undefined]]);
  assert.equal(bar.approvals.length, 1, "the warning still waits for a click");
  assert.equal(spoken(control, owner, "no", "No").answered, "deny");
  assert.equal((await taking).result.instruction, undefined);
  assert.equal(control.status().active, false, "a refused warning stops Rem");
});

test("a turn that ends while the user has control keeps its instruction, and giving control back starts it again", async t => {
  let clock = 0;
  const { control, start, owner, say, next, pause } = desktop(t, {
    now: () => clock, permissions: () => ({ seen: true, auto: true }),
  });
  start();
  control.liveVoice("dispatch", "voice", owner, 0, { sequence: 1 });
  say("Go to any city on the map");
  await next();
  await control.handle({ agent: owner, action: "observe", screenshot: false });
  pause();
  const ended = control.liveVoice("finished", "voice", owner, 0, 1);
  assert.equal(ended.dropped, "", "nothing is dropped while the user has control");
  assert.deepEqual(ended.queue.instructions.map(({ text, state }) => [text, state]), [["Go to any city on the map", "waiting"]]);
  control.grantsEnded(new Set());
  assert.equal(control.status().paused, true);
  // Ten minutes later the user says continue: the instruction is fresh, not stale.
  clock += 10 * 60 * 1000;
  assert.equal(spoken(control, owner, "yes", "continue").answered, "resume");
  const state = control.liveVoice("status", "voice", owner);
  assert.equal(state.paused, false);
  assert.equal(state.queue.touchedAt, clock);
  // Once the renderer hears a fresh pause in speech, the next worker turn starts for it.
  control.liveVoice("ready", "voice", owner, state.interruption);
  assert.equal(control.liveVoice("dispatch", "voice", owner, state.interruption, { sequence: 2 }).accepted, undefined);
  assert.equal((await next()).result.instruction.text, "Go to any city on the map");
});

test("Continue on an ended session's banner starts live voice with its unfinished instructions waiting", t => {
  const { control, owner } = desktop(t);
  control.liveVoice("start", "voice", owner, 0, { resume: ["Travel to Whiterun", " ", 7, "Open the map"] });
  const { queue } = control.liveVoice("status", "voice", owner);
  assert.deepEqual(queue.instructions.map(({ text, state }) => [text, state]), [["Travel to Whiterun", "waiting"], ["Open the map", "waiting"]]);
});

test("the bar says when live voice's microphone delivers no sound, and when it reconnects", async t => {
  let bar;
  const { start, control, owner, act, say, next } = desktop(t, {
    overlay: { state: view => { bar = view; }, hideMarks() {} },
  });
  start();
  control.liveVoice("listening", "voice");
  assert.equal(bar.status, "Listening");
  assert.equal(bar.micProblem, undefined);

  control.liveVoice("mic", "voice", owner, 0, { problem: "no-sound", label: "Default - Blue Yeti" });
  assert.equal(bar.micProblem, true);
  assert.equal(bar.voiceStatus, "No sound");
  assert.equal(bar.status, "Blue Yeti is sending no sound");
  assert.equal(bar.hint, "Unmute it, or choose another microphone in Settings > Devices.");
  // The paired phone's card gets the same words.
  assert.equal(control.status().voiceStatus, "No sound");

  // Another thread can't change it, and an unknown problem counts as none.
  control.liveVoice("mic", "voice", "b".repeat(32), 0, { problem: "" });
  assert.equal(bar.micProblem, true);
  control.liveVoice("mic", "voice", owner, 0, { problem: "reconnecting" });
  assert.equal(bar.status, "Reconnecting the microphone…");
  assert.equal(bar.voiceStatus, "Reconnecting");

  // While Rem works, even while it waits for an approval, the mic line keeps the warning.
  say("Show the next day");
  await next();
  void act();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(bar.voiceStatus, "Reconnecting");
  assert.equal(bar.micProblem, true);

  control.liveVoice("mic", "voice", owner, 0, { problem: "bogus" });
  assert.equal(bar.micProblem, undefined);
  assert.equal(bar.voiceStatus, undefined);
});

// A desk microphone switched to another computer through a KVM switch while Rem works: the
// bar says so, and Rem keeps using the computer. Only Pause and Stop still pause and stop.
test("a microphone that goes away while Rem works is shown on the bar and never pauses or stops Rem", async t => {
  let bar;
  const { start, control, owner, act, say, next, revoked } = desktop(t, {
    overlay: { state: view => { bar = view; }, mark() {}, hideMarks() {} }, permissions: () => ({ auto: true, seen: true }),
  });
  start();
  control.liveVoice("listening", "voice");
  say("Show the next day", "Then the one after");
  const first = (await next()).result.instruction;
  assert.equal(first.text, "Show the next day");

  control.liveVoice("mic", "voice", owner, 0, { problem: "away", label: "Default - Desk mic" });
  assert.equal(bar.active, true);
  assert.equal(bar.paused, false);
  assert.equal(bar.voiceStatus, "Disconnected");
  assert.equal(bar.micProblem, true);
  assert.equal(control.status().voiceStatus, "Disconnected", "the phone's card says so too");
  // Rem's input goes on, and so does the queue.
  assert.equal((await act()).result.done, 1);
  const second = (await next({ finished: first.id })).result.instruction;
  assert.equal(second.text, "Then the one after");
  assert.equal((await act()).result.done, 1);
  assert.deepEqual(revoked, [], "nothing took Rem's access away");

  // Idle, the bar says what happens next.
  assert.equal((await next({ finished: second.id })).result.empty, true);
  // Rem's turn ends; live voice stays on.
  control.grantsEnded(new Set());
  assert.equal(control.status().active, true);
  assert.equal(bar.status, "Desk mic is disconnected");
  assert.equal(bar.hint, "Listening starts again when it reconnects. Rem can still use your computer.");
  // Back: the warning goes.
  control.liveVoice("mic", "voice", owner, 0, { problem: "" });
  assert.equal(bar.micProblem, undefined);
  assert.equal(bar.status, "Listening");

  // Explicit Pause and Stop still work as before, with the microphone away or not.
  control.liveVoice("mic", "voice", owner, 0, { problem: "away", label: "Desk mic" });
  control.liveVoice("pause", "voice", owner);
  assert.equal(bar.paused, true);
  control.resume();
  assert.equal(bar.paused, false);
  control.liveVoice("stop", "voice", owner);
  assert.equal(control.status().active, false);
});

test("a microphone already away when live voice starts shows as away, not as starting", t => {
  let bar;
  const { start, control, owner } = desktop(t, { overlay: { state: view => { bar = view; }, hideMarks() {} } });
  start();
  assert.equal(bar.status, "Starting the microphone…");
  control.liveVoice("mic", "voice", owner, 0, { problem: "away", label: "Desk mic" });
  assert.equal(bar.status, "Desk mic is disconnected");
  assert.equal(bar.canMute, true);
});

// Rem directs live voice (talkToRem): RT Computer Use's questions go to Rem first.
test("Rem answers RT Computer Use's question in a session it directs, from what the user said", async t => {
  let bar;
  const asked = [];
  const { control, owner, instruct } = desktop(t, {
    overlay: { state: view => { bar = view; }, mark() {}, hideMarks() {} },
    onQuestion: async question => { asked.push(question); return { answer: "Continue: the window with the notes tab.", ask_user: "" }; },
  });
  control.liveVoice("start", "voice", owner, 0, { talkToRem: true });
  await instruct("Open my notes in Firefox");
  const { result } = await control.handle({ agent: owner, action: "ask", question: "Two Firefox windows are open. Which one?" });
  assert.equal(result.answer, "Continue: the window with the notes tab.");
  assert.deepEqual(asked, [{
    question: "Two Firefox windows are open. Which one?", choices: ["Continue", "Stop"],
    view: { queue: [{ text: "Open my notes in Firefox", state: "running" }], finished: [] },
  }]);
  assert.equal(bar.reply, "Answered from what you said: “Continue: the window with the notes tab.”");
  assert.deepEqual(bar.approvals, []);
});

// Rem's record of what RT Computer Use did (rem_computer_history.py) hears what only the desktop sees.
test("what happens on the bar reaches Rem's record, with who answered and never an unasked answer", async t => {
  let bar;
  const told = [];
  const { control, owner, instruct } = desktop(t, {
    overlay: { state: view => { bar = view; }, mark() {}, hideMarks() {} },
    onQuestion: async ({ question }) => (question.startsWith("Which window") ? { answer: "The left one" } : { answer: "" }),
    onActivity: async activity => { told.push(activity); throw new Error("the backend is away"); },
  });
  const settle = async () => { for (let i = 0; i < 6; i++) await new Promise(resolve => setImmediate(resolve)); };
  control.liveVoice("start", "voice", owner, 0, { talkToRem: true });
  await instruct("Open my notes");
  await control.handle({ agent: owner, action: "ask", question: "Which window?", choices: ["The left one", "The right one"] });
  const asked = control.handle({ agent: owner, action: "ask", question: "Send it now?" });
  await settle();
  control.answer(bar.approvals[0].id, "Continue");
  await asked;
  control.pause();
  control.resume();
  control.stop("button");
  await settle();
  assert.ok(told.every(activity => activity.owner === owner));
  for (const activity of told) delete activity.owner;
  assert.deepEqual(told, [
    { kind: "instruction", text: "Open my notes" },
    { kind: "question", text: "Which window?", answer: "The left one", by: "rem" },
    { kind: "question", text: "Send it now?", answer: "Continue", by: "user" },
    { kind: "paused" },
    { kind: "resumed" },
    { kind: "stopped", text: "stopped" },
  ]);
});

test("Rem leaves a question to the user when it can't tell, and never stops or resumes for them", async t => {
  let bar;
  const replies = [{ answer: "", ask_user: "Only you can say whether to send it." }, { answer: "Stop", ask_user: "" }];
  const { control, owner, instruct } = desktop(t, {
    overlay: { state: view => { bar = view; }, mark() {}, hideMarks() {} },
    onQuestion: async () => replies.shift(),
  });
  control.liveVoice("start", "voice", owner, 0, { talkToRem: true });
  await instruct("Write Pat a message");
  const first = control.handle({ agent: owner, action: "ask", question: "Send it now?" });
  for (let i = 0; i < 4; i++) await new Promise(resolve => setImmediate(resolve));
  assert.equal(bar.approvals.length, 1);
  // The reason sits on the waiting question itself, and goes with it once answered.
  assert.equal(bar.approvals[0].note, "Rem needs you: Only you can say whether to send it.");
  assert.equal(bar.reply, "");
  control.answer(bar.approvals[0].id, "Continue");
  assert.equal((await first).result.answer, "Continue");
  assert.deepEqual(bar.approvals, []);
  // Rem's "Stop" never ends the work: the question waits for the user.
  const second = control.handle({ agent: owner, action: "ask", question: "Keep going?" });
  for (let i = 0; i < 4; i++) await new Promise(resolve => setImmediate(resolve));
  assert.equal(bar.approvals.length, 1);
  assert.equal(control.answer(bar.approvals[0].id, "Stop", { fromRem: true }), false);
  assert.equal(control.answer(bar.approvals[0].id, "Continue", { fromRem: true }), true);
  assert.equal((await second).result.answer, "Continue");
});

test("a session Rem doesn't direct asks the user only, and Rem never answers an approval", async t => {
  const asked = [];
  let bar;
  const { control, owner, instruct, start } = desktop(t, {
    overlay: { state: view => { bar = view; }, mark() {}, hideMarks() {} },
    onQuestion: async question => { asked.push(question); return { answer: "Continue" }; },
  });
  start();
  await instruct("Open my notes in Firefox");
  const question = control.handle({ agent: owner, action: "ask", question: "Which one?" });
  for (let i = 0; i < 4; i++) await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(asked, []);
  assert.equal(bar.approvals.length, 1);
  control.answer(bar.approvals[0].id, "Continue");
  await question;
});

test("Rem's instructions can go first, ahead of the running one, or replace the queue", async t => {
  const { control, owner, instruct, start } = desktop(t);
  start();
  await instruct("Play some music");
  control.queueInstruction("Turn the volume down");
  assert.equal(control.queueInstruction("Open Mail", "first"), true);
  const texts = () => control.liveVoice("status", "voice", owner).queue.instructions.map(({ text, state }) => [text, state]);
  assert.deepEqual(texts(), [["Open Mail", "waiting"], ["Play some music", "waiting"], ["Turn the volume down", "waiting"]]);
  // The worker is told something now comes first.
  assert.match((await control.handle({ agent: owner, action: "next" })).result.instruction.text, /Open Mail/);
  assert.equal(control.queueInstruction("Open the calendar instead", "replace"), true);
  assert.deepEqual(texts(), [["Open the calendar instead", "waiting"]]);
  assert.equal(control.queueInstruction("Anything", "add"), true);
  control.stop();
  assert.equal(control.queueInstruction("After the end"), false);
});

test("Rem's goal handed to live voice goes back to the front of its queue while unfinished, and goes on without live voice when it ends on its own", async t => {
  const checks = [];
  const answers = [{ outcome: "continue", message: "Keep going." }];
  const { control, start, owner, next } = desktop(t, {
    permissions: () => ({ seen: true, auto: true }),
    onTurnEnded: async body => { checks.push(body); return answers.shift() ?? { outcome: "later", message: "" }; },
  });
  start();
  const goal = { id: "goal1", turn: "turn1", text: "Beat Baldur's Gate" };
  assert.equal(control.queueInstruction("Beat Baldur's Gate", "add", goal), true);
  control.liveVoice("dispatch", "voice", owner, 0, { sequence: 1 });
  assert.equal((await next()).result.instruction.text, "Beat Baldur's Gate");
  // The worker ended its turn with the goal unfinished: Rem sends it back instead of dropping it.
  const ended = await control.liveVoice("finished", "voice", owner, 0, { sequence: 1, reply: "Saved in Act 1." });
  assert.equal(ended.dropped, "");
  assert.deepEqual(ended.queue.instructions.map(({ text }) => text), ["Beat Baldur's Gate"]);
  assert.deepEqual(checks, [{ goal: "goal1", turn: "turn1", instruction: "Beat Baldur's Gate", reply: "Saved in Act 1.", ended: "turn-ended" }]);
  // Live voice ends on its own (the quiet timeout): Rem hears the goal was lost, not stopped.
  control.liveVoice("stop", "voice", owner, 0, { lost: true });
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(checks.at(-1).ended, "lost");
});

test("Rem's goal in live voice ends when the user stops live voice", async t => {
  const checks = [];
  const stops = [];
  const { control, start, owner } = desktop(t, {
    onTurnEnded: async body => { checks.push(body); return { outcome: "stopped", message: "" }; },
    onGoalStop: async why => { stops.push(why); },
  });
  start();
  control.queueInstruction("Beat Baldur's Gate", "add", { id: "goal1", turn: "turn1", text: "Beat Baldur's Gate" });
  control.liveVoice("stop", "voice", owner, 0);
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(checks.map(check => check.ended), ["stopped"]);
  assert.deepEqual(stops, ["voice"]);
});

test("the user's action limit ending live voice ends Rem's goal there, and Rem hears it as that", async t => {
  const checks = [];
  const stops = [];
  const { control, start, owner, next, act } = desktop(t, {
    permissions: () => ({ seen: true, auto: true }),
    actionLimit: () => 1,
    onTurnEnded: async body => { checks.push(body); return { outcome: "needs_user", message: "" }; },
    onGoalStop: async why => { stops.push(why); },
  });
  start();
  control.queueInstruction("Beat Baldur's Gate", "add", { id: "goal1", turn: "turn1", text: "Beat Baldur's Gate" });
  control.liveVoice("dispatch", "voice", owner, 0, { sequence: 1 });
  await next();
  await act();
  await act();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(control.liveVoice("status", "voice", owner).active, false, "the limit ended live voice");
  assert.deepEqual(checks.map(check => [check.ended, check.gone]), [["steps", true]]);
  assert.deepEqual(stops, [], "not the user's stop, but not one Rem goes on after either");
});

test("live voice that ends while Rem checks its goal leaves the goal for the backend, never marked working", async t => {
  const checks = [];
  let answer;
  const slow = new Promise(resolve => { answer = resolve; });
  const { control, start, owner, next } = desktop(t, {
    permissions: () => ({ seen: true, auto: true }),
    onTurnEnded: async body => { checks.push(body); return checks.length === 1 ? slow : { outcome: "later", message: "" }; },
  });
  start();
  control.queueInstruction("Beat Baldur's Gate", "add", { id: "goal1", turn: "turn1", text: "Beat Baldur's Gate" });
  control.liveVoice("dispatch", "voice", owner, 0, { sequence: 1 });
  await next();
  const ended = control.liveVoice("finished", "voice", owner, 0, { sequence: 1, reply: "Saved in Act 1." });
  await new Promise(resolve => setImmediate(resolve));
  // The quiet timeout ends live voice while Rem looks at the reply; then Rem says go on.
  control.liveVoice("stop", "voice", owner, 0, { lost: true });
  answer({ outcome: "continue", message: "Keep going." });
  await ended;
  assert.deepEqual(checks.map(check => [check.ended, check.gone === true]), [["turn-ended", false], ["lost", true], ["lost", true]]);
});

test("a soft hold keeps input under way, holds only a new batch, and lets it go without a fresh look", async t => {
  const { control, start, owner, say, next, act } = desktop(t, { permissions: () => ({ seen: true, auto: true }) });
  start();
  control.liveVoice("listening", "voice");
  say("Walk to the bridge");
  await next();
  control.liveVoice("hold", "voice", owner, 0, { sequence: 5, soft: true });
  let settled = false;
  const waiting = act().then(reply => { settled = true; return reply; });
  await new Promise(resolve => setTimeout(resolve, 30));
  assert.equal(settled, false, "no new batch while a weak word is being heard");
  assert.equal(control.status().voiceStatus, "Input held");
  control.liveVoice("release", "voice", owner, 0, { sequence: 5, reason: "decided" });
  // Nothing was stopped and nothing on the screen changed: the batch goes ahead as planned.
  const reply = await waiting;
  assert.equal(reply.result.done, 1);
  assert.equal(control.status().voiceStatus, "Listening");
});

test("\"No, don't send it\" stops a batch already under way before its send key", async t => {
  const sent = [];
  const { control, start, owner, say, next, driver } = desktop(t, { permissions: () => ({ seen: true, auto: true }) });
  driver.keys = async combo => { sent.push(combo); await new Promise(resolve => setTimeout(resolve, 40)); };
  start();
  control.liveVoice("listening", "voice");
  say("Reply to Sam");
  await next();
  const batch = control.handle({ agent: owner, action: "act", screenshot: false, actions: [
    { type: "key", keys: "ctrl+a", intent: "Select the draft" },
    { type: "key", keys: "ctrl+c", intent: "Copy it" },
    { type: "key", keys: "ctrl+Return", intent: "Send the mail" },
  ] });
  await new Promise(resolve => setTimeout(resolve, 20));
  // The user starts "No, don't send it": weak words, so a soft hold.
  control.liveVoice("hold", "voice", owner, 0, { sequence: 5, soft: true });
  const reply = await batch;
  assert.deepEqual(sent, ["ctrl+a"], "nothing after the key under way, and never the send key");
  assert.equal(reply.result.done, 1);
  assert.match(reply.result.stopped, /user spoke/);
  // The screen may have changed under the stopped batch, so Rem looks before acting again.
  control.liveVoice("release", "voice", owner, 0, { sequence: 5, reason: "decided" });
  await assert.rejects(control.handle({ agent: owner, action: "act", screenshot: false, actions: [{ type: "key", keys: "right", intent: "Next" }] }),
    /Observe the screen again/);
});

test("a strong word after a soft hold stops input as a hard hold does", async t => {
  const { control, start, owner, say, next, act } = desktop(t, { permissions: () => ({ seen: true, auto: true }) });
  start();
  control.liveVoice("listening", "voice");
  say("Walk to the bridge");
  await next();
  control.liveVoice("hold", "voice", owner, 0, { sequence: 5, soft: true });
  control.liveVoice("hold", "voice", owner, 0, 6);
  // A later soft hold never weakens it.
  control.liveVoice("hold", "voice", owner, 0, { sequence: 7, soft: true });
  const waiting = act();
  control.liveVoice("release", "voice", owner, 0, 7);
  await assert.rejects(waiting, /Observe the screen again/);
});

test("an open turn waits in computer_next and takes the next instruction as soon as it is queued", async t => {
  const { control, start, owner, say, next, driver } = desktop(t, { permissions: () => ({ seen: true, auto: true }),
    encode: () => ({ data: "eA==", mimeType: "image/jpeg" }) });
  driver.capture = async (rect = { width: 800, height: 600 }) => ({ width: rect.width, height: rect.height, data: Buffer.alloc(rect.width * rect.height * 4, 0xff) });
  start();
  control.liveVoice("listening", "voice");
  say("Open Mail");
  const first = (await next()).result.instruction;
  let settled = false;
  const waiting = next({ finished: first.id, wait: 5 }).then(reply => { settled = true; return reply; });
  await new Promise(resolve => setTimeout(resolve, 30));
  assert.equal(settled, false, "the turn stays open while the queue is empty");
  say("Open Calendar");
  const reply = await waiting;
  assert.equal(reply.result.instruction.text, "Open Calendar");
  // It comes with a fresh look at the screen.
  assert.ok(Array.isArray(reply.result.windows));
  assert.equal(typeof reply.result.state, "string");
  // Never delivered twice: the next call finds it running, not waiting.
  assert.deepEqual(control.liveVoice("status", "voice", owner).queue.instructions.map(item => item.state), ["running"]);
});

test("an open turn's wait ends empty when its time is up, and at once on Stop or pause", async t => {
  const { control, start, say, next, pause } = desktop(t, { permissions: () => ({ seen: true, auto: true }) });
  start();
  control.liveVoice("listening", "voice");
  say("Open Mail");
  const first = (await next()).result.instruction;
  const timedOut = await next({ finished: first.id, wait: 0.05 });
  assert.equal(timedOut.result.empty, true);
  const paused = next({ wait: 5 });
  await new Promise(resolve => setTimeout(resolve, 10));
  pause();
  assert.equal((await paused).result.empty, true);
  // Stop ends the wait at once and says so; nothing is taken.
  const other = desktop(t, { permissions: () => ({ seen: true, auto: true }) });
  other.start();
  other.control.liveVoice("listening", "voice");
  other.say("Open Mail");
  const taken = (await other.next()).result.instruction;
  const stopped = other.next({ finished: taken.id, wait: 5 });
  await new Promise(resolve => setTimeout(resolve, 10));
  const startedAt = Date.now();
  other.control.stop();
  const ended = await stopped;
  assert.ok(Date.now() - startedAt < 1000);
  assert.equal(ended.result.empty, undefined);
  assert.equal(typeof ended.result.stopped, "string");
});

test("computer_act with an old ifState sends nothing and returns the current state", async t => {
  const { control, start, say, next, owner, driver } = desktop(t, { permissions: () => ({ seen: true, auto: true }) });
  const sent = [];
  driver.keys = async keys => { sent.push(keys); };
  start();
  control.liveVoice("listening", "voice");
  say("Show the next day");
  await next();
  const reply = await control.handle({ agent: owner, action: "act", screenshot: false, ifState: "0000000000000000",
    actions: [{ type: "key", keys: "right", intent: "Next day" }] });
  assert.equal(reply.result.stateChanged, true);
  assert.equal(reply.result.done, 0);
  assert.deepEqual(sent, []);
  // With the state it was given, the same batch goes ahead.
  const current = reply.result.state;
  const again = await control.handle({ agent: owner, action: "act", screenshot: false, ifState: current,
    actions: [{ type: "key", keys: "right", intent: "Next day" }] });
  assert.equal(again.result.done, 1);
});

test("an open turn stops waiting once it has made many Computer calls, so the next instruction starts a fresh turn", async t => {
  const { control, start, owner, say, next } = desktop(t, { permissions: () => ({ seen: true, auto: true }) });
  start();
  control.liveVoice("listening", "voice");
  say("Open Mail");
  const first = (await next()).result.instruction;
  for (let i = 0; i < 60; i++) await control.handle({ agent: owner, action: "queue" });
  const startedAt = Date.now();
  const reply = await next({ finished: first.id, wait: 5 });
  assert.equal(reply.result.empty, true);
  assert.ok(Date.now() - startedAt < 1000, "it didn't wait");
});

// Rem used to spend its first step on every instruction asking to see the screen: 59 of 72
// instructions in 17 to 22 December's live voice sessions, a median 1.55 s each.
test("computer_next brings each instruction with a look at the screen, so Rem's next call can act", async t => {
  const installed = [{ id: "mail.desktop", name: "Mail" }, { id: "calendar.desktop", name: "Calendar" }];
  const { control, start, owner, say, next, driver } = desktop(t, { permissions: () => ({ seen: true, auto: true }),
    encode: () => ({ data: "eA==", mimeType: "image/jpeg" }),
    apps: { find: () => [], named: text => installed.filter(({ name }) => text.includes(name)) } });
  let captures = 0;
  let shade = 0xff;
  driver.capture = async (rect = { width: 800, height: 600 }) => {
    captures++;
    return { width: rect.width, height: rect.height, data: Buffer.alloc(rect.width * rect.height * 4, shade) };
  };
  const sent = [];
  driver.keys = async keys => { sent.push(keys); };
  start();
  say("Open Mail", "Show the next day", "Show the day after");
  const first = await next();
  assert.equal(first.result.instruction.text, "Open Mail");
  assert.deepEqual(first.result.installedApps, [{ id: "mail.desktop", name: "Mail" }]);
  assert.equal(first.result.windows[0].title, "Calendar");
  assert.deepEqual(first.image, { data: "eA==", mimeType: "image/jpeg" });
  // Its state is current, so the first act goes out without another look.
  const act = state => control.handle({ agent: owner, action: "act", screenshot: false, ifState: state,
    actions: [{ type: "key", keys: "right", intent: "Next day" }] });
  assert.equal((await act(first.result.state)).result.done, 1);
  assert.equal(captures, 1);
  // The next instruction, taken by finishing this one, has its own look.
  shade = 0x80;
  const second = await next({ finished: first.result.instruction.id });
  assert.equal(second.result.instruction.text, "Show the next day");
  assert.equal(second.result.installedApps, undefined);
  assert.ok(second.image);
  assert.equal(captures, 2);
  assert.equal((await act(second.result.state)).result.done, 1);
  assert.deepEqual(sent, ["right", "right"]);
  // Asking again for the instruction Rem is already on needs no new picture.
  const again = await next();
  assert.match(again.result.note, /still working/);
  assert.equal(again.image, undefined);
  assert.equal(captures, 2);
  // The screen still looks as in Rem's last picture: the picture isn't sent twice.
  const third = await next({ finished: second.result.instruction.id });
  assert.equal(third.result.instruction.text, "Show the day after");
  assert.equal(third.result.imageUnchanged, true);
  assert.equal(third.image, undefined);
  assert.equal(third.result.windows[0].title, "Calendar");
  assert.equal(captures, 3);
  // An empty queue has nothing to look for.
  assert.equal((await next({ finished: third.result.instruction.id })).result.empty, true);
  assert.equal(captures, 3);
});

test("a look that fails never loses the instruction it came with", async t => {
  const { start, say, next, driver } = desktop(t, { permissions: () => ({ seen: true, auto: true }) });
  start();
  say("Open Mail");
  driver.windows = async () => { throw new Error("The window list is unavailable."); };
  const { result } = await next();
  assert.equal(result.instruction.text, "Open Mail");
  assert.equal(result.observationError, "The window list is unavailable.");
  assert.match(result.message, /computer_observe/);
});

test("Stop during an instruction's look ends the call, and a correction keeps the instruction and blocks input", async t => {
  for (const cut of ["stop", "correction"]) {
    const { control, start, owner, say, next, driver } = desktop(t, { permissions: () => ({ seen: true, auto: true }) });
    const sent = [];
    driver.keys = async keys => { sent.push(keys); };
    start();
    control.liveVoice("listening", "voice");
    say("Open Mail");
    const windows = driver.windows;
    let looking;
    const started = new Promise(resolve => { looking = resolve; });
    let list;
    driver.windows = () => { looking(); return new Promise(resolve => { list = resolve; }); };
    const taking = next();
    await started;
    if (cut === "stop") control.stop();
    else control.liveVoice("hold", "voice", owner, 0, 5);
    list(await windows());
    driver.windows = windows;
    const { result } = await taking;
    assert.equal(typeof result.stopped, "string", cut);
    assert.equal(result.windows, undefined, cut);
    assert.equal(result.instruction?.text, cut === "stop" ? undefined : "Open Mail");
    if (cut === "stop") continue;
    control.liveVoice("release", "voice", owner, 0, 5);
    await assert.rejects(control.handle({ agent: owner, action: "act", screenshot: false,
      actions: [{ type: "key", keys: "right", intent: "Next day" }] }), /Observe the screen again/);
    assert.deepEqual(sent, []);
  }
});
