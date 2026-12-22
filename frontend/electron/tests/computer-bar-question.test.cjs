require("./test-tmp.cjs");
// RT Computer Use's real bar in real Electron draws Rem's note under a question Rem directs:
// "Rem is checking what you said…" while Rem looks, then "Rem needs you: <reason>" when the
// question is the user's. The note shows while the question waits and goes with it once
// answered. computer-bar-question-app.cjs shows the bar and prints what it drew.
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { spawnSync } = require("node:child_process");
const { backgroundLaunch } = require("./background-display.cjs");
const { skipWithoutUnixSockets } = require("./fake-desktop-bus.cjs");

const FRONTEND = path.join(__dirname, "..", "..");
const SCRIPT = path.join(__dirname, "computer-bar-question-app.cjs");

function electronBinary() {
  try {
    const binary = require("electron");
    return typeof binary === "string" && fs.existsSync(binary) ? binary : "";
  } catch {
    return "";
  }
}

const electron = electronBinary();

test("the bar draws Rem's note under the waiting question and drops it once answered", {
  skip: process.platform !== "linux" ? "The hidden display is Linux-only" : electron ? false : "Electron isn't installed (run npm ci in frontend/)",
  timeout: 90000,
}, async (t) => {
  if (await skipWithoutUnixSockets(t)) return;
  const env = { ...process.env, ELECTRON_DISABLE_SANDBOX: "1" };
  delete env.ELECTRON_RUN_AS_NODE;
  const launch = backgroundLaunch(electron, ["--no-sandbox", "--ozone-platform=headless", SCRIPT], env);
  const result = spawnSync(launch.command, launch.args, { cwd: FRONTEND, encoding: "utf8", env: launch.env, timeout: 60000 });
  const output = `${result.stdout ?? ""}${result.stderr ?? ""}`;
  const shown = output.split("\n").filter((line) => !/^\[\d+:|dconf|^\s*$|^\(process/.test(line)).slice(-30).join("\n");
  assert.equal(result.status, 0, shown);
  const line = (result.stdout || "").split("\n").find((entry) => entry.startsWith("COMPUTER_BAR_QUESTION "));
  assert.ok(line, shown);
  const { checking, needsYou, answered, typed } = JSON.parse(line.slice("COMPUTER_BAR_QUESTION ".length));

  const question = "Two Firefox windows are open. Which one should I use?";
  assert.deepEqual(checking.question, [question]);
  assert.equal(checking.note, "Rem is checking what you said…");
  assert.equal(checking.noteShown, true);
  assert.deepEqual(checking.buttons, ["Continue", "Stop"], "the user can still answer while Rem looks");
  // Rem's reason is drawn while the question waits; the older reply stays hidden.
  assert.equal(needsYou.note, "Rem needs you: Only you know which window has your notes.");
  assert.equal(needsYou.noteShown, true);
  assert.equal(needsYou.replyShown, false);
  // Once answered, the note goes with the question and the bar shows Rem's answer.
  assert.deepEqual(answered.question, []);
  assert.equal(answered.note, "");
  assert.equal(answered.replyShown, true);
  assert.equal(answered.reply, "Answered from what you said: “Continue: the window with the notes tab.”");
  // Without live voice the message area carries Rem's answer too.
  assert.equal(typed.reply, "Answered from what you said: “Continue: the Steam window, not the one in the browser.”");
  assert.equal(typed.replyShown, true);
});
