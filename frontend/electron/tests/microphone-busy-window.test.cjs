// Live voice lost "Stop", "Mute" and the first words of sentences: the window was busy
// drawing Rem's chat just as they were said, and the microphone's sound went missing. Here
// real Electron runs the app's microphone code against sound that rises steadily, so any
// missing piece shows as a jump, while the window is busy for 400 ms again and again.
const test = require("node:test");
const assert = require("node:assert/strict");
const { spawnSync } = require("node:child_process");
const fs = require("node:fs");
const path = require("node:path");
const { backgroundLaunch } = require("./background-display.cjs");
const { tempFolder } = require("./temp-folder.cjs");

const FRONTEND = path.join(__dirname, "..", "..");
const SCRIPT = path.join(__dirname, "microphone-busy-window-app.cjs");
const SECONDS = 4;

const PAGE = `
import { openWarmMicrophone } from "./lib/warmMicrophone.js";

// The microphone: sound that climbs from 0 to 0.9 over ${SECONDS} seconds.
class SteadyMicrophone extends AudioContext {
  createMediaStreamSource() {
    const buffer = this.createBuffer(1, this.sampleRate * ${SECONDS}, this.sampleRate);
    const sound = buffer.getChannelData(0);
    for (let index = 0; index < sound.length; index += 1) sound[index] = (0.9 * index) / sound.length;
    const source = this.createBufferSource();
    source.buffer = buffer;
    source.start();
    return source;
  }
}

window.listenWhileBusy = async () => {
  const heard = [];
  const microphone = await openWarmMicrophone({
    mediaDevices: { getUserMedia: async () => new MediaStream() },
    AudioContextConstructor: SteadyMicrophone,
  });
  microphone.subscribe(pcm => heard.push(...new Int16Array(pcm)));
  const until = performance.now() + ${SECONDS} * 1000;
  let busy = 0;
  while (performance.now() < until) {
    await new Promise(resolve => setTimeout(resolve, 300));
    const from = performance.now();
    while (performance.now() - from < 400);
    busy += 1;
  }
  await new Promise(resolve => setTimeout(resolve, 300));
  microphone.close();
  const perSample = (0.9 * 0x7fff) / (${SECONDS} * 16000);
  const missingMs = [];
  for (let index = 1; index < heard.length; index += 1) {
    const jump = heard[index] - heard[index - 1];
    // 10 ms of sound or more: rounding moves a sample by one step at most.
    if (jump > perSample * 160) missingMs.push(Math.round(jump / perSample / 16));
  }
  return { busy, missingMs, seconds: Math.max(...heard) / 0x7fff / 0.9 * ${SECONDS} };
};
`;

function electronBinary() {
  try {
    return require("electron");
  } catch {
    return "";
  }
}

const electron = electronBinary();

test("no sound from the microphone is lost while the window is busy", { skip: electron ? false : "Electron isn't installed (run npm ci in frontend/)", timeout: 120000 }, () => {
  const folder = tempFolder("raticode-microphone-");
  fs.mkdirSync(path.join(folder, "lib"));
  const lib = path.join(FRONTEND, "src", "lib");
  for (const name of fs.readdirSync(lib)) {
    if (name.endsWith(".js")) fs.copyFileSync(path.join(lib, name), path.join(folder, "lib", name));
  }
  // What the build puts beside index.html.
  for (const name of fs.readdirSync(path.join(FRONTEND, "public"))) {
    if (name.endsWith(".js")) fs.copyFileSync(path.join(FRONTEND, "public", name), path.join(folder, name));
  }
  fs.writeFileSync(path.join(folder, "package.json"), '{"type":"module"}');
  fs.writeFileSync(path.join(folder, "page.js"), PAGE);
  // The app's own content security policy decides what may load.
  const policy = fs.readFileSync(path.join(FRONTEND, "index.html"), "utf8").match(/<meta http-equiv="Content-Security-Policy"[^>]*>/)[0];
  const page = path.join(folder, "index.html");
  fs.writeFileSync(page, `<!doctype html><html><head>${policy}<script type="module" src="./page.js"></script></head></html>`);

  const env = { ...process.env, ELECTRON_DISABLE_SANDBOX: "1", RATICODE_MICROPHONE_PAGE: page };
  delete env.ELECTRON_RUN_AS_NODE;
  const launch = backgroundLaunch(electron, ["--ozone-platform=headless", SCRIPT], env);
  const result = spawnSync(launch.command, launch.args, { cwd: FRONTEND, encoding: "utf8", env: launch.env, timeout: 90000 });
  const output = `${result.stdout ?? ""}${result.stderr ?? ""}`;
  assert.equal(result.status, 0, output);
  const heard = JSON.parse(result.stdout.split("\n").find((line) => line.startsWith("MICROPHONE ")).slice("MICROPHONE ".length));
  assert.ok(heard.busy >= 4, `the window was busy ${heard.busy} times`);
  assert.deepEqual(heard.missingMs, [], "every piece of sound arrived, in order");
  assert.ok(heard.seconds > SECONDS - 0.6, `heard ${heard.seconds.toFixed(1)} s of ${SECONDS} s`);
  assert.doesNotMatch(output, /tap couldn't load/, "the audio thread read the microphone");
});
