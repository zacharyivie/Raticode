// Rem's real drawings on a display without a compositor (Xvfb): each stroke, badge and
// label shows in its color, the app stays visible inside boxes and circles, every click
// reaches the app below, Stop stays on top, screenshots don't see the drawings, and a
// clear removes them. Then, as a compositor shows them: tinted highlights and a dimmed
// screen around the spotlight. computer-drawing-display-app.cjs runs them in real Electron.
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { spawnSync } = require("node:child_process");
const { backgroundLaunch } = require("./background-display.cjs");
const { skipWithoutUnixSockets } = require("./fake-desktop-bus.cjs");

const FRONTEND = path.join(__dirname, "..", "..");
const SCRIPT = path.join(__dirname, "computer-drawing-display-app.cjs");

function electronBinary() {
  try {
    const binary = require("electron");
    return typeof binary === "string" && fs.existsSync(binary) ? binary : "";
  } catch {
    return "";
  }
}

const electron = electronBinary();
const close = (actual, expected, slack = 40) => actual.every((value, index) => Math.abs(value - expected[index]) <= slack);

test("Rem's drawings show in color, pass clicks through, keep Stop clear and stay out of screenshots", {
  skip: process.platform !== "linux" ? "Window shapes apply on Linux" : electron ? false : "Electron isn't installed (run npm ci in frontend/)",
  timeout: 200000,
}, async (t) => {
  if (await skipWithoutUnixSockets(t)) return;
  const env = { ...process.env, ELECTRON_DISABLE_SANDBOX: "1" };
  delete env.ELECTRON_RUN_AS_NODE;
  const launch = backgroundLaunch(electron, ["--no-sandbox", SCRIPT], env);
  const result = spawnSync(launch.command, launch.args, { cwd: FRONTEND, encoding: "utf8", env: launch.env, timeout: 150000 });
  const output = `${result.stdout ?? ""}${result.stderr ?? ""}`;
  const shown = output.split("\n").filter((line) => !/^\[\d+:|dconf|^\s*$|^\(process/.test(line)).slice(-30).join("\n");
  assert.equal(result.status, 0, shown);
  const line = (result.stdout || "").split("\n").find((entry) => entry.startsWith("COMPUTER_DRAWING_RESULT "));
  assert.ok(line, shown);
  const found = JSON.parse(line.slice("COMPUTER_DRAWING_RESULT ".length));
  assert.equal(found.compositing, false, "Xvfb runs no compositor");
  const white = [255, 255, 255];
  const backdrop = [238, 241, 246];
  const { steps, spotlight } = found.scenes;
  for (const [name, scene] of Object.entries(found.scenes)) {
    assert.ok(close(scene.barStop, [185, 28, 28], 30), `${name}: Stop on the bar shows: ${scene.barStop}`);
    assert.ok(scene.inputUnderBar, `${name}: the bar takes its own clicks`);
    assert.deepEqual(scene.clickThrough, [true, true, true, true], `${name}: clicks reach the app`);
  }
  assert.ok(close(steps.pixels.boxEdge, [250, 204, 21]), `the box outline: ${steps.pixels.boxEdge}`);
  assert.ok(close(steps.pixels.insideBox, white, 12), `the field inside the box: ${steps.pixels.insideBox}`);
  // Given the button's box, the arrow stops outside it: no pixel of the button is painted,
  // so its label stays readable.
  assert.equal(steps.pixels.exportPainted, 0, "pixels of the Export button under the arrow");
  assert.ok(close(steps.pixels.arrowShaft, [244, 114, 182]), `the arrow: ${steps.pixels.arrowShaft}`);
  assert.ok(close(steps.pixels.stepBadge, [34, 211, 238]), `the step badge: ${steps.pixels.stepBadge}`);
  assert.ok(close(steps.pixels.betweenDrawings, backdrop, 8), `the app between drawings: ${steps.pixels.betweenDrawings}`);
  assert.ok(close(spotlight.pixels.circleEdge, [251, 146, 60]), `the circle: ${spotlight.pixels.circleEdge}`);
  assert.ok(close(spotlight.pixels.insideCircle, white, 12), `inside the circle: ${spotlight.pixels.insideCircle}`);
  assert.ok(close(spotlight.pixels.spotlightEdge, [34, 211, 238], 60), `the spotlight's outline: ${spotlight.pixels.spotlightEdge}`);
  assert.ok(close(spotlight.pixels.outsideSpotlight, backdrop, 8), `no black wash without a compositor: ${spotlight.pixels.outsideSpotlight}`);
  assert.ok(!close(found.hiddenForScreenshot, [251, 146, 60]), `screenshots don't see the drawings: ${found.hiddenForScreenshot}`);
  assert.ok(close(found.clearedPixel, white, 12), `cleared: ${found.clearedPixel}`);
  for (const pixel of found.shielded.boxEdges) assert.ok(close(pixel, white, 12), `nothing is painted on protected windows: ${pixel}`);
  assert.ok(close(found.shielded.arrowShaft, [244, 114, 182]), `the rest of the drawing stays: ${found.shielded.arrowShaft}`);
  assert.ok(close(found.shielded.after, [250, 204, 21]), `the box shows once they moved: ${found.shielded.after}`);

  // Where a compositor runs: tinted highlights, a dimmed screen around the spotlight.
  const composited = found.composited;
  assert.equal(composited.steps.transparentCorner, 0, "the drawing window is see-through where nothing is drawn");
  const box = composited.steps.insideBox;
  assert.ok(box[2] < 230 && box[0] > 235 && box[1] > 225, `the box's yellow tint over the white field: ${box}`);
  assert.equal(composited.steps.exportPainted, 0, "pixels of the Export button under the arrow");
  assert.ok(close(composited.steps.arrowShaft, [244, 114, 182]), `the arrow: ${composited.steps.arrowShaft}`);
  assert.ok(close(composited.steps.betweenDrawings, backdrop, 8), `the app between drawings: ${composited.steps.betweenDrawings}`);
  const circle = composited.spotlight.insideCircle;
  assert.ok(circle[0] > 240 && circle[2] < 235, `the circle's orange tint: ${circle}`);
  assert.ok(close(composited.spotlight.insideSpotlight, white, 12), `the spotlit dialog stays bright: ${composited.spotlight.insideSpotlight}`);
  assert.ok(composited.spotlight.outsideSpotlight.every((value) => value < 160), `the rest of the screen dims: ${composited.spotlight.outsideSpotlight}`);
});
