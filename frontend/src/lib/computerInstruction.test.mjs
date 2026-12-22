import assert from "node:assert/strict";
import test from "node:test";
import {
  COMPUTER_OFF, REM_PLUGIN_OFF, VOICE_THREAD_BUSY, followThrough, instructionUnavailable, startInstruction,
} from "./computerInstruction.js";

// ChatPane's background voice, scripted: start() fails with [problem] or returns identifiers.
function voice({ problem = "", fail = null } = {}) {
  const runs = [];
  return {
    runs,
    start(threadId, options) {
      assert.equal(threadId, null);
      if (problem) {
        options.problem(problem);
        return null;
      }
      return { id: "v1", threadId: "t1", selection: { provider: "codex", model: "gpt-6-luna" } };
    },
    run(identifiers, text) {
      if (fail) throw fail;
      runs.push([identifiers.threadId, text]);
    },
  };
}

test("Rem's instruction says why RT Computer Use couldn't start, never that it did", () => {
  // No background voice: Computer off in Rem resources, the Rem plugin off, or its thread busy.
  assert.deepEqual(startInstruction(null, "Open Steam", COMPUTER_OFF), { ok: false, detail: COMPUTER_OFF });
  assert.equal(instructionUnavailable({ computer: false, plugin: true }), COMPUTER_OFF);
  assert.equal(instructionUnavailable({ computer: true, plugin: false }), REM_PLUGIN_OFF);
  assert.equal(instructionUnavailable({ computer: true, plugin: true }), VOICE_THREAD_BUSY);
  // start(null) refused it: the provider, permission, resource or model check's reason.
  const refused = voice({ problem: "The default model is unavailable. Check Settings › Providers." });
  assert.deepEqual(startInstruction(refused, "Open Steam"), {
    ok: false, detail: "The default model is unavailable. Check Settings › Providers.",
  });
  assert.deepEqual(refused.runs, []);
  // Sending failed outright.
  assert.deepEqual(startInstruction(voice({ fail: new Error("Thread storage is full.") }), "Open Steam"), {
    ok: false, detail: "Thread storage is full.",
  });
});

test("Rem's instruction starts RT Computer Use's own thread when its checks pass", () => {
  const ready = voice();
  // The thread's ID goes back with the answer, so the desktop sends its questions to Rem.
  assert.deepEqual(startInstruction(ready, "Open Steam and launch Skyrim"), { ok: true, detail: "", threadId: "t1" });
  assert.deepEqual(ready.runs, [["t1", "Open Steam and launch Skyrim"]]);
});

// RT Computer Use's thread for Rem's instruction, scripted: each turn's result, final words
// and error, and the desktop's answer after each turn.
function thread(turns, answers) {
  const sent = [];
  const heard = [];
  return {
    sent, heard,
    send(text, { onReply, onError }) {
      sent.push(text);
      const [finished, reply, error] = turns.shift() ?? [true, "Done."];
      if (reply) onReply(reply);
      if (error) onError(error);
      return Promise.resolve(finished);
    },
    turnEnded(reply, how) {
      heard.push([reply, how]);
      return answers.shift() ?? { outcome: "done", message: "" };
    },
  };
}

test("an unfinished turn goes back to work with Rem's message for as long as the desktop says so", async () => {
  // Twelve turns: more than the old limit of eight turns or five sends.
  const turns = Array.from({ length: 11 }, (_, n) => [true, `Turn ${n + 1}: still in Act 1.`]);
  turns.push([true, "The Netherbrain is dead."]);
  const run = thread(turns, Array.from({ length: 11 }, () => ({ outcome: "continue", message: "Keep going." })));
  assert.equal(await followThrough("Beat Baldur's Gate", run), "done");
  assert.equal(run.sent.length, 12);
  assert.deepEqual(run.sent.slice(0, 2), ["Beat Baldur's Gate", "Keep going."]);
  assert.deepEqual(run.heard.at(-1), ["The Netherbrain is dead.", {}]);
});

test("a stopped or failed turn, the user's own message or Rem's wait ends the loop, and the desktop hears how", async () => {
  // The thread's Stop: never sent back.
  const stopped = thread([[undefined, "Rem stopped."]], []);
  assert.equal(await followThrough("Open Steam", stopped), "stopped");
  assert.deepEqual(stopped.heard, [["Rem stopped.", { stopped: true }]]);
  // A failed turn (out of usage): the desktop hears the error, and the backend tries later.
  const failed = thread([[false, "", "You've hit your usage limit"]], []);
  assert.equal(await followThrough("Open Steam", failed), "failed");
  assert.deepEqual(failed.heard, [["", { failed: true, error: "You've hit your usage limit" }]]);
  const thrown = thread([], []);
  thrown.send = () => Promise.reject(new Error("provider down"));
  assert.equal(await followThrough("Open Steam", thrown), "failed");
  assert.deepEqual(thrown.heard, [["", { failed: true, error: "provider down" }]]);
  // The user sent the thread a message themselves while Rem checked.
  const busy = thread([[true, "Half done."]], [{ outcome: "continue", message: "Keep going." }]);
  assert.equal(await followThrough("Open Steam", { ...busy, busy: () => true }), "paused");
  assert.deepEqual(busy.sent, ["Open Steam"]);
  assert.deepEqual(busy.heard, [["Half done.", {}], ["", { taken: true }]]);
  // Rem says its next turn starts later: the backend starts it, not this loop.
  const later = thread([[true, "Waiting."]], [{ outcome: "later", message: "" }]);
  assert.equal(await followThrough("Open Steam", later), "later");
  assert.equal(later.sent.length, 1);
  // No desktop check, or one that fails: the thread just ends.
  const silent = thread([[true, "Done."]], []);
  silent.turnEnded = () => { throw new Error("no window"); };
  assert.equal(await followThrough("Open Steam", silent), "unknown");
  assert.equal(silent.sent.length, 1);
});

test("a goal's next turn goes on in the thread it worked in when the window still has it", () => {
  const runs = [];
  const voice = {
    resume(thread, text) { runs.push(["resume", thread, text]); return thread === "kept"; },
    start() { return { threadId: "new", selection: {} }; },
    run(identifiers, text) { runs.push(["run", identifiers.threadId, text]); },
  };
  assert.deepEqual(startInstruction(voice, "Keep going", "", { thread: "kept" }), { ok: true, detail: "", threadId: "kept" });
  assert.deepEqual(startInstruction(voice, "Keep going", "", { thread: "gone" }), { ok: true, detail: "", threadId: "new" });
  assert.deepEqual(runs, [["resume", "kept", "Keep going"], ["resume", "gone", "Keep going"], ["run", "new", "Keep going"]]);
});
