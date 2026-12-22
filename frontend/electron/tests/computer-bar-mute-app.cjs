// One run of RT Computer Use's real bar for computer-bar-mute.test.cjs: live voice is on,
// a click on the bar's microphone button goes through the desktop's control to the window,
// which mutes and reports back, and the bar shows it muted; a second click unmutes. Then four
// fast clicks while the window is slow to answer: each asks for the opposite of the click
// before, and the button never flips back. It prints what the page showed as
// `COMPUTER_BAR_MUTE {json}`.
// The test already starts this on a hidden display; run directly, it moves there.
require("./background-display.cjs").runInBackgroundDisplay();
const { app, BrowserWindow, ipcMain, screen } = require("electron");
const { createOverlay } = require("../computer-desktop.cjs");
const { createComputerControl } = require("../computer-control.cjs");

app.disableHardwareAcceleration();
const timer = setTimeout(() => { console.error("The bar mute test timed out"); app.exit(1); }, 40000);

const windows = [];
class RecordedWindow extends BrowserWindow {
  constructor(options) {
    super(options);
    windows.push(this);
  }
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
async function until(check, what) {
  for (let tries = 0; tries < 200; tries += 1) {
    if (await check()) return;
    await sleep(25);
  }
  throw new Error(`Gave up waiting for ${what}`);
}

const OWNER = "a".repeat(32);

app.whenReady().then(async () => {
  let control = null;
  const requests = [];
  // How long the window takes to answer, as when it is busy drawing.
  let answerMs = 0;
  // The window's side: it owns the microphone, mutes or unmutes, and reports back which
  // request it answered.
  const onVoiceState = (state) => {
    if (typeof state.muteRequest !== "boolean") return;
    requests.push(state.muteRequest);
    const answer = () => control.liveVoice("mute", state.id, OWNER, 0, { muted: state.muteRequest, spoken: true, ask: state.muteAsk });
    if (answerMs) setTimeout(answer, answerMs);
    else setImmediate(answer);
  };
  const overlay = createOverlay({
    BrowserWindow: RecordedWindow, screen, ipcMain,
    onAction: ({ action }) => { if (action === "mute") control.toggleMute(); },
  });
  const driver = {
    kind: "x11",
    async pointer() { return { x: 10, y: 10 }; },
    async windows() { return []; },
    async screen() { return { width: 1280, height: 800 }; },
    async keys() {},
  };
  control = createComputerControl({ driver, overlay, onVoiceState, setWatch: () => null, clearWatch: () => {} });
  const bar = () => windows.find((window) => window.getTitle() === "RT Computer Use");
  const page = (script) => bar().webContents.executeJavaScript(script);
  const read = () => page(`(() => {
    const button = document.getElementById('mute');
    return {
      hidden: button.hidden,
      pressed: button.getAttribute('aria-pressed'),
      label: button.getAttribute('aria-label'),
      title: button.title,
      icon: [...button.querySelectorAll('svg')].filter((svg) => getComputedStyle(svg).display !== 'none').map((svg) => svg.getAttribute('class')),
      who: document.getElementById('who').textContent,
      status: document.getElementById('status').textContent,
      hint: document.getElementById('hint').hidden ? '' : document.getElementById('hint').textContent,
      dot: getComputedStyle(document.querySelector('.dot')).backgroundColor,
      width: button.getBoundingClientRect().width,
    };
  })()`);

  control.liveVoice("start", "voice", OWNER, 0, { talkToRem: true });
  await until(() => bar() && page("document.getElementById('status').textContent === 'Starting the microphone…'"), "the starting bar");
  const result = { starting: await read() };
  control.liveVoice("listening", "voice", OWNER);
  await until(() => page("!document.getElementById('mute').hidden"), "the microphone button");
  result.listening = await read();

  await page("document.getElementById('mute').click()");
  await until(() => page("document.getElementById('mute').getAttribute('aria-pressed') === 'true'"), "the muted bar");
  result.muted = await read();

  // Without the wake word, the bar says how to unmute without speaking.
  control.liveVoice("mute", "voice", OWNER, 0, { muted: true, spoken: false });
  await until(() => page("document.getElementById('hint').textContent.startsWith('Click')"), "the hint without the wake word");
  result.mutedNoWake = await read();

  await page("document.getElementById('mute').click()");
  await until(() => page("document.getElementById('mute').getAttribute('aria-pressed') === 'false'"), "the unmuted bar");
  result.unmuted = await read();
  result.requests = [...requests];

  // Rapid fire: four clicks 40 ms apart, while the window takes 150 ms to answer each. The
  // page notes every state the button shows and how long after its click it showed it.
  requests.length = 0;
  answerMs = 150;
  await page(`(() => {
    window.__seen = [];
    window.__clicks = [];
    const button = document.getElementById('mute');
    new MutationObserver(() => window.__seen.push({ pressed: button.getAttribute('aria-pressed'), at: performance.now() }))
      .observe(button, { attributes: true, attributeFilter: ['aria-pressed'] });
  })()`);
  for (let click = 0; click < 4; click += 1) {
    await page("window.__clicks.push(performance.now()); document.getElementById('mute').click()");
    await sleep(40);
  }
  await sleep(400);
  result.rapid = {
    requests: [...requests],
    // The states shown, in order; the page setting the same state again isn't a change.
    seen: await page("window.__seen.map((entry) => entry.pressed).filter((pressed, i, all) => pressed !== all[i - 1])"),
    // Each click to the bar showing its new state, in milliseconds.
    latencyMs: await page(`window.__clicks.map((at, i) => {
      const shown = window.__seen.find((entry) => entry.at >= at && entry.pressed === String(i % 2 === 0));
      return shown ? Math.round((shown.at - at) * 10) / 10 : null;
    })`),
    final: await read(),
  };
  console.log(`COMPUTER_BAR_MUTE ${JSON.stringify(result)}`);
  clearTimeout(timer);
  control.stop("quit");
  overlay.close();
  app.exit(0);
}).catch((error) => {
  console.error(error.stack || String(error));
  app.exit(1);
});
