require("./test-tmp.cjs");
// RT Computer Use's real bar in real Electron: live voice's microphone button mutes and
// unmutes through the desktop's control and the window, and the bar shows the muted state.
// computer-bar-mute-app.cjs shows the bar, clicks the button and prints the result.
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { spawnSync } = require("node:child_process");
const { backgroundLaunch } = require("./background-display.cjs");
const { skipWithoutUnixSockets } = require("./fake-desktop-bus.cjs");

const FRONTEND = path.join(__dirname, "..", "..");
const SCRIPT = path.join(__dirname, "computer-bar-mute-app.cjs");

function electronBinary() {
  try {
    const binary = require("electron");
    return typeof binary === "string" && fs.existsSync(binary) ? binary : "";
  } catch {
    return "";
  }
}

const electron = electronBinary();

test("the bar's microphone button mutes and unmutes live voice and shows it", {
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
  const line = (result.stdout || "").split("\n").find((entry) => entry.startsWith("COMPUTER_BAR_MUTE "));
  assert.ok(line, shown);
  const bar = JSON.parse(line.slice("COMPUTER_BAR_MUTE ".length));

  assert.equal(bar.starting.hidden, true, "no button until the microphone is on");
  assert.equal(bar.listening.hidden, false);
  assert.equal(bar.listening.pressed, "false");
  assert.equal(bar.listening.label, "Mute microphone");
  assert.equal(bar.listening.title, "Mute (M in Raticode)");
  assert.deepEqual(bar.listening.icon, ["on"]);
  assert.equal(bar.listening.who, "Live voice · Mic on");
  assert.ok(bar.listening.width >= 30, `the button is big enough to hit: ${bar.listening.width}`);

  assert.equal(bar.muted.pressed, "true");
  assert.deepEqual(bar.muted.icon, ["off"], "a struck-through microphone");
  assert.equal(bar.muted.title, "Unmute (M in Raticode)");
  assert.equal(bar.muted.who, "Live voice · Muted");
  assert.equal(bar.muted.status, "Muted. Rem isn't listening.");
  assert.equal(bar.muted.hint, "Say “unmute” or click the microphone.");
  assert.equal(bar.muted.dot, "rgb(113, 113, 122)", "the dot goes gray and still");
  assert.equal(bar.mutedNoWake.hint, "Click the microphone, or press M in Raticode.");

  assert.equal(bar.unmuted.pressed, "false");
  assert.equal(bar.unmuted.who, "Live voice · Mic on");
  assert.equal(bar.unmuted.status, "Listening");
  assert.deepEqual(bar.requests, [true, false], "each click asked the window once");

  // Fast clicks while the window was slow to answer: before, the second click asked to mute
  // again, so mute, unmute, mute, unmute ended muted.
  assert.deepEqual(bar.rapid.requests, [true, false, true, false], "each click asks for the opposite of the one before");
  assert.deepEqual(bar.rapid.seen, ["true", "false", "true", "false"], "the button shows each click at once and never flips back");
  assert.equal(bar.rapid.final.pressed, "false");
  assert.equal(bar.rapid.final.status, "Listening");
  for (const ms of bar.rapid.latencyMs) assert.ok(ms !== null && ms < 100, `each click shows on the bar before the window answers: ${bar.rapid.latencyMs}`);
  console.log(`bar click to shown state, ms: ${bar.rapid.latencyMs.join(", ")}`);
});
