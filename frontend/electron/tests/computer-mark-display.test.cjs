require("./test-tmp.cjs");
// RT Computer Use's real bar and mark on a display without a compositor (Xvfb), where a
// transparent window's empty part draws black: the mark must not hide the button it
// circles, and the bar must not leave a black box over the app below it.
// computer-mark-display-app.cjs runs them in real Electron and reads the pixels back.
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { spawnSync } = require("node:child_process");
const { backgroundLaunch } = require("./background-display.cjs");
const { skipWithoutUnixSockets } = require("./fake-desktop-bus.cjs");

const FRONTEND = path.join(__dirname, "..", "..");
const SCRIPT = path.join(__dirname, "computer-mark-display-app.cjs");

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

test("the mark and bar show what is under their empty parts on a display without a compositor", {
  skip: process.platform !== "linux" ? "Window shapes apply on Linux" : electron ? false : "Electron isn't installed (run npm ci in frontend/)",
  timeout: 90000,
}, async (t) => {
  if (await skipWithoutUnixSockets(t)) return;
  const env = { ...process.env, ELECTRON_DISABLE_SANDBOX: "1" };
  delete env.ELECTRON_RUN_AS_NODE;
  const launch = backgroundLaunch(electron, ["--no-sandbox", SCRIPT], env);
  const result = spawnSync(launch.command, launch.args, { cwd: FRONTEND, encoding: "utf8", env: launch.env, timeout: 60000 });
  const output = `${result.stdout ?? ""}${result.stderr ?? ""}`;
  const shown = output.split("\n").filter((line) => !/^\[\d+:|dconf|^\s*$|^\(process/.test(line)).slice(-30).join("\n");
  assert.equal(result.status, 0, shown);
  const line = (result.stdout || "").split("\n").find((entry) => entry.startsWith("COMPUTER_MARK_PIXELS "));
  assert.ok(line, shown);
  const pixels = JSON.parse(line.slice("COMPUTER_MARK_PIXELS ".length));
  const green = [0, 255, 0];
  const white = [255, 255, 255];
  assert.ok(close(pixels.ringCentre, green), `the button inside the ring: ${pixels.ringCentre}`);
  assert.ok(close(pixels.insideRing, white), `inside the ring: ${pixels.insideRing}`);
  assert.ok(close(pixels.ringBand, [34, 211, 238], 60), `the ring itself: ${pixels.ringBand}`);
  assert.ok(close(pixels.label, [24, 24, 27], 40), `the label: ${pixels.label}`);
  assert.ok(close(pixels.pastLabel, white), `the mark window past its label: ${pixels.pastLabel}`);
  // Much of the card is its dark background; the rest are its words and buttons, which
  // fall on different points with different fonts. A card that isn't drawn has none.
  const card = pixels.barCardSamples.filter((sample) => close(sample, [24, 24, 27], 40));
  assert.ok(card.length >= pixels.barCardSamples.length * 0.4, `the bar's card: ${JSON.stringify(pixels.barCardSamples)}`);
  assert.ok(close(pixels.belowBarCard, white), `the window part below the bar's card: ${pixels.belowBarCard}`);
});

test("arrows point at Width and Height together, clicks pass through, Stop stays clear and corner labels fit", {
  skip: process.platform !== "linux" || !electron ? "Needs Electron on Linux" : false,
  timeout: 90000,
}, (t) => {
  const probe = spawnSync("unshare", ["-Urn", "ip", "link", "set", "lo", "up"], { encoding: "utf8" });
  if (probe.status !== 0) return t.skip(probe.error?.message || probe.stderr);
  const script = path.resolve(FRONTEND, "../benchmarks/computer_x11.cjs");
  const result = spawnSync("unshare", ["-Urn", "sh", "-ec", 'ip link set lo up; exec "$@"',
    "sh", process.execPath, script, "--check-overlay"], { encoding: "utf8", timeout: 60000 });
  assert.equal(result.status, 0, result.error?.message || result.stderr);
  assert.match(result.stdout, /PASS Width and Height together/);
  assert.match(result.stdout, /PASS click feedback/);
  assert.match(result.stdout, /PASS arrow pixels and labels at every corner/);
});
