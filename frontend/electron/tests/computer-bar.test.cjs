require("./test-tmp.cjs");
// RT Computer Use's real bar in real Electron: Allow, Deny, a question's choices, Stop, Pause,
// Resume and the message's x button each send exactly one matching answer to the main process, Resume shows only
// while Rem is paused and Pause only while it works, and an approval's text stays text even when it is markup.
// computer-bar-app.cjs shows the bar, clicks each button in the page and prints the result.
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { spawnSync } = require("node:child_process");
const { backgroundLaunch } = require("./background-display.cjs");
const { skipWithoutUnixSockets } = require("./fake-desktop-bus.cjs");

const FRONTEND = path.join(__dirname, "..", "..");
const SCRIPT = path.join(__dirname, "computer-bar-app.cjs");
const MARKUP = "<img src=x onerror=alert(1)>";

function electronBinary() {
  try {
    const binary = require("electron");
    return typeof binary === "string" && fs.existsSync(binary) ? binary : "";
  } catch {
    return "";
  }
}

const electron = electronBinary();

test("the bar's buttons each send one matching answer, and approval text stays text", {
  skip: process.platform !== "linux" ? "The hidden display is Linux-only" : electron ? false : "Electron isn't installed (run npm ci in frontend/)",
  timeout: 90000,
}, async (t) => {
  if (await skipWithoutUnixSockets(t)) return;
  const env = { ...process.env, ELECTRON_DISABLE_SANDBOX: "1" };
  delete env.ELECTRON_RUN_AS_NODE;
  // The test clicks the actual DOM controls and needs no X server.
  const launch = backgroundLaunch(electron, ["--no-sandbox", "--ozone-platform=headless", SCRIPT], env);
  const result = spawnSync(launch.command, launch.args, { cwd: FRONTEND, encoding: "utf8", env: launch.env, timeout: 60000 });
  const output = `${result.stdout ?? ""}${result.stderr ?? ""}`;
  const shown = output.split("\n").filter((line) => !/^\[\d+:|dconf|^\s*$|^\(process/.test(line)).slice(-30).join("\n");
  assert.equal(result.status, 0, shown);
  const line = (result.stdout || "").split("\n").find((entry) => entry.startsWith("COMPUTER_BAR_RESULT "));
  assert.ok(line, shown);
  const bar = JSON.parse(line.slice("COMPUTER_BAR_RESULT ".length));

  assert.deepEqual(bar.actionsBeforeClicks, [], "showing the bar sends nothing");
  assert.deepEqual(bar.before.buttons, [["Deny", "Allow"], ["Keep", "Discard"], ["Deny", "Allow"]]);
  assert.deepEqual(bar.allow, { button: "Allow", messages: [{ action: "answer", id: "a1", value: "allow" }] });
  assert.deepEqual(bar.deny, { button: "Deny", messages: [{ action: "answer", id: "a1", value: "deny" }] });
  assert.deepEqual(bar.discard, { button: "Discard", messages: [{ action: "answer", id: "a2", value: "Discard" }] });
  assert.deepEqual(bar.stop, { button: "Stop", messages: [{ action: "stop", id: "", value: "" }] });

  assert.equal(bar.before.resumeHidden, true, "Resume is hidden while Rem isn't paused");
  assert.equal(bar.before.resumeShown, false, "Resume takes no space while Rem isn't paused");
  assert.equal(bar.paused.resumeHidden, false, "Resume shows once Rem is paused");
  assert.equal(bar.paused.resumeShown, true, "Resume is drawn once Rem is paused");
  assert.deepEqual(bar.resume, { button: "Resume", messages: [{ action: "resume", id: "", value: "" }] });

  // Pause is how the user pauses Rem: shown while Rem works, hidden while it waits on an
  // approval or is already paused.
  assert.equal(bar.before.pauseHidden, true, "Pause is hidden while an approval waits");
  assert.equal(bar.working.pauseHidden, false, "Pause shows while Rem works");
  assert.equal(bar.working.pauseShown, true, "Pause is drawn while Rem works");
  assert.equal(bar.working.resumeHidden, true);
  assert.deepEqual(bar.pause, { button: "Pause", messages: [{ action: "pause", id: "", value: "" }] });
  assert.equal(bar.paused.pauseHidden, true, "Pause is hidden once Rem is paused");
  assert.equal(bar.paused.pauseShown, false);

  assert.equal(bar.before.texts[2], MARKUP, "the approval shows its markup as literal text");
  assert.deepEqual(bar.before.textElements, [0, 0, 0], "no approval text becomes an element");
  assert.equal(bar.before.barImages, 0, "the bar contains no img element");
  assert.equal(bar.before.pageImages, 0, "the page contains no img element");
  assert.equal(bar.before.replyHidden, true);
  assert.equal(bar.before.threadHidden, true);
  assert.equal(bar.voice.replyHidden, false);
  assert.equal(bar.reply, MARKUP);
  assert.equal(bar.voice.pageImages, 0);
  assert.deepEqual(bar.thread, { button: "View thread", messages: [{ action: "thread", id: "", value: "" }] });
  // The message's x button asks the main process to dismiss it.
  assert.equal(bar.voice.dismissHidden, false);
  assert.deepEqual(bar.dismiss, { button: "×", messages: [{ action: "dismiss", id: "", value: "" }] });
  assert.equal(bar.actions.length, 8, `eight clicks, eight messages: ${JSON.stringify(bar.actions)}`);

  // Live voice's instruction queue: closed by default, opened by a click, and always
  // the desktop's current queue.
  const { closed, open, restructured, taken, finished, empty, reclosed, noVoice } = bar.queue;
  const firefox = "Go to YouTube in Firefox and play the weirdest video on my homepage";
  const deadmau5 = "Go to YouTube Music and play deadmau5";
  assert.equal(closed.hidden, false);
  assert.equal(closed.summary, "Queue · 2 instructions");
  assert.equal(closed.expanded, "false");
  assert.equal(closed.listShown, false, "the queue starts closed");
  assert.equal(open.expanded, "true");
  assert.equal(open.listShown, true, "a click opens the queue");
  assert.deepEqual(open.items, [{ text: firefox, state: "running", now: true }, { text: MARKUP, state: "waiting", now: false }]);
  assert.equal(open.elements, 0, "queued words stay text");
  // The page reports its card, and the window is cut and sized to it (fitBar).
  assert.ok(open.height > closed.height + 30, `the bar grows to show the list: ${closed.height} → ${open.height}`);
  assert.deepEqual(restructured.items, [{ text: deadmau5, state: "waiting", now: false }, { text: firefox, state: "waiting", now: false }]);
  assert.equal(restructured.listShown, true, "an update keeps the queue open");
  assert.deepEqual(taken.items.map((item) => item.now), [true, false]);
  assert.deepEqual(finished.items, [{ text: firefox, state: "running", now: true }]);
  assert.equal(finished.summary, "Queue · 1 instruction");
  assert.equal(empty.summary, "Queue · empty");
  assert.deepEqual(empty.items.map((item) => item.text), ["Nothing queued. Say what to do next."]);
  assert.equal(reclosed.listShown, false, "a second click closes the queue");
  assert.equal(reclosed.summary, "Queue · 2 instructions");
  assert.equal(reclosed.height, closed.height, "the bar shrinks back");
  assert.equal(noVoice.hidden, true, "without live voice there is no queue");
  assert.deepEqual(bar.queueActions, [], "opening and closing the queue sends nothing to Rem");
});
