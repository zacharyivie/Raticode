require("./test-tmp.cjs");
// RT Computer Use's real bar in real Electron shows Rem's reply as Markdown: headings,
// lists, code, quotes, tables, clickable links, an image behind a button and a YouTube
// card. Raw HTML and script addresses stay text, and clicks only ask the main process.
// computer-bar-markdown-app.cjs shows the bar, clicks in the page and prints the result.
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { spawnSync } = require("node:child_process");
const { backgroundLaunch } = require("./background-display.cjs");
const { skipWithoutUnixSockets } = require("./fake-desktop-bus.cjs");

const FRONTEND = path.join(__dirname, "..", "..");
const SCRIPT = path.join(__dirname, "computer-bar-markdown-app.cjs");
const VIDEO = "https://www.youtube.com/watch?v=dQw4w9WgXcQ";
const COVER = "https://cdn.akamai.steamstatic.com/steam/apps/1145350/header.jpg";

function electronBinary() {
  try {
    const binary = require("electron");
    return typeof binary === "string" && fs.existsSync(binary) ? binary : "";
  } catch {
    return "";
  }
}

const electron = electronBinary();

test("the bar shows Rem's reply as Markdown with safe links, images and a video card", {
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
  const line = (result.stdout || "").split("\n").find((entry) => entry.startsWith("COMPUTER_BAR_MARKDOWN "));
  assert.ok(line, shown);
  const bar = JSON.parse(line.slice("COMPUTER_BAR_MARKDOWN ".length));
  const { rendered, after } = bar;

  assert.deepEqual(rendered.headings, [["2", "Steam is updated and open"]]);
  assert.deepEqual(rendered.items.slice(0, 3), ["Hades II: $19.99 (33% off), store page", "Celeste: $4.99", "Includes the Farewell chapter"]);
  assert.ok(rendered.strong.includes("2 minutes") && rendered.strong.includes("Thursday"));
  assert.deepEqual(rendered.code, ["$19.99", "$4.99"]);
  assert.equal(rendered.deleted, "Hollow Knight");
  assert.deepEqual(rendered.rows, [["Game", "Price"], ["Hades II", "$19.99"], ["Celeste", "$4.99"]]);
  // A script address isn't a link and HTML stays literal text: no img or script element.
  assert.equal(rendered.quote, "The sale ends Thursday. Don't click <img src=x onerror=alert(1)>");
  assert.ok(!rendered.links.some(([, , href]) => /^javascript:/i.test(href)));
  assert.deepEqual(rendered.links.map(([, , href]) => href),
    ["https://store.steampowered.com/app/1145350/", VIDEO, VIDEO]);
  assert.deepEqual(rendered.images, [], "nothing loads before a click or the main process's answer");
  assert.equal(rendered.scripts, 2, "only the bar's own two scripts");
  assert.deepEqual(rendered.buttons, ["Show image: Hades II header · loads from cdn.akamai.steamstatic.com"]);
  assert.deepEqual(rendered.video, ["YouTube video"]);
  assert.deepEqual(bar.requests, [{ action: "preview", id: "", value: VIDEO }], "only the video card asks for its preview");
  assert.ok(rendered.replyHeight > 104, `the message area grew: ${rendered.replyHeight}`);
  assert.ok(rendered.replyHeight <= 240);
  assert.equal(rendered.scrollable, true, "a long reply scrolls inside the bar");

  assert.deepEqual(bar.link, [{ action: "link", id: "", value: "https://store.steampowered.com/app/1145350/" }]);
  assert.deepEqual(bar.imageRequest, [{ action: "image", id: "", value: COVER }]);
  assert.equal(bar.loading, "Loading image from cdn.akamai.steamstatic.com…");
  assert.deepEqual(after.images, ["data:image/png;base64,", "data:image/png;base64,"], "the thumbnail and the image, both data: addresses");
  assert.deepEqual(after.video, ["Hades II - Official Launch Trailer"]);
  assert.equal(bar.fallback, "Missing · open example.com in a browser tab");
  assert.deepEqual(bar.videoClick, [{ action: "link", id: "", value: VIDEO }]);
  assert.equal(bar.location, "computer-overlay.html", "clicks never navigate the bar");
});
