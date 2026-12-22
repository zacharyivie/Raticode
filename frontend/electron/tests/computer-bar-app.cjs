// One run of RT Computer Use's real bar for computer-bar.test.cjs: it shows the bar with
// an app approval, a question and an approval whose text is markup, clicks each button
// in the page, and prints what onAction received for each click and what the page
// showed as `COMPUTER_BAR_RESULT {json}`. It then opens and closes live voice's
// instruction queue while the queue changes.
// computer-bar.test.cjs already starts this on a hidden display; run directly, it moves there.
require("./background-display.cjs").runInBackgroundDisplay();
const { app, BrowserWindow, ipcMain, screen } = require("electron");
const { createOverlay } = require("../computer-desktop.cjs");

app.disableHardwareAcceleration();
const timer = setTimeout(() => { console.error("The bar test timed out"); app.exit(1); }, 40000);
const MARKUP = "<img src=x onerror=alert(1)>";
const approvals = [
  { id: "a1", kind: "app", text: "Let Rem use Tk?" },
  { id: "a2", kind: "question", text: "Keep the draft?", choices: ["Keep", "Discard"] },
  { id: "a3", kind: "app", text: MARKUP },
];

// The overlay keeps its windows to itself; this records the ones it makes.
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

// The user's example: what live voice's queue holds as they speak, then as Rem works.
const FIREFOX = { id: "a", text: "Go to YouTube in Firefox and play the weirdest video on my homepage" };
const DEADMAU5 = { id: "b", text: "Go to YouTube Music and play deadmau5" };
const voiceView = (queue) => ({ active: true, label: "Rem", voice: "listening", voiceStatus: "Listening",
  status: "Rem is using your computer.", hasThread: true, queue });

async function queueSteps(page) {
  const read = () => page(`(() => {
    const toggle = document.getElementById('queue-toggle');
    const list = document.getElementById('queue-list');
    return {
      hidden: document.getElementById('queue').hidden,
      summary: toggle.textContent.trim(),
      expanded: toggle.getAttribute('aria-expanded'),
      listShown: getComputedStyle(list).display !== 'none',
      items: [...list.children].map((row) => ({ text: row.lastChild.textContent, state: row.dataset.state || '', now: Boolean(row.querySelector('.now')) })),
      elements: list.querySelectorAll('img, script').length,
      height: document.getElementById('bar').getBoundingClientRect().height,
    };
  })()`);
  const settle = async () => { await sleep(300); return read(); };
  const toggle = () => page("document.getElementById('queue-toggle').click()");
  const steps = {};
  overlay.state(voiceView([{ ...FIREFOX, state: "running" }, { id: "c", text: MARKUP, state: "waiting" }]));
  await until(async () => (await read()).summary === "Queue · 2 instructions", "the queue summary");
  steps.closed = await settle();
  await toggle();
  await until(async () => (await read()).listShown, "the queue to open");
  steps.open = await settle();
  // The update call put a new instruction first: the running one waits again.
  overlay.state(voiceView([{ ...DEADMAU5, state: "waiting" }, { ...FIREFOX, state: "waiting" }]));
  steps.restructured = await settle();
  overlay.state(voiceView([{ ...DEADMAU5, state: "running" }, { ...FIREFOX, state: "waiting" }]));
  steps.taken = await settle();
  overlay.state(voiceView([{ ...FIREFOX, state: "running" }]));
  steps.finished = await settle();
  overlay.state(voiceView([]));
  steps.empty = await settle();
  await toggle();
  overlay.state(voiceView([{ ...DEADMAU5, state: "running" }, { ...FIREFOX, state: "waiting" }]));
  steps.reclosed = await settle();
  // Outside live voice there is no queue to show.
  overlay.state({ active: true, label: "Rem", status: "Rem is using your computer." });
  steps.noVoice = await settle();
  return steps;
}

let overlay;
app.whenReady().then(async () => {
  const actions = [];
  overlay = createOverlay({ BrowserWindow: RecordedWindow, screen, ipcMain, onAction: (message) => actions.push(message) });
  overlay.state({ active: true, label: "Rem", status: "Rem is waiting for your OK.", hasThread: true, reply: MARKUP, approvals });
  const bar = windows.find((window) => window.getTitle() === "RT Computer Use");
  if (!bar) throw new Error("The overlay made no bar window");
  const page = (script) => bar.webContents.executeJavaScript(script);
  await until(() => page("document.querySelectorAll('#approvals .approval').length === 3"), "the bar to show three approvals");

  // Clicks one button, then gives any further messages time to arrive, and returns
  // every onAction message the click caused.
  async function click(selector) {
    const before = actions.length;
    const found = await page(`(() => { const item = document.querySelector(${JSON.stringify(selector)}); if (!item) return false; item.click(); return item.textContent; })()`);
    if (!found) throw new Error(`No button matches ${selector}`);
    await until(() => actions.length > before, `an answer from ${selector}`);
    await sleep(200);
    return { button: found, messages: actions.slice(before) };
  }

  const summary = () => page(`(() => {
    const rows = [...document.querySelectorAll('#approvals .approval')];
    const resume = document.getElementById('resume');
    const pause = document.getElementById('pause');
    return {
      texts: rows.map((row) => row.querySelector('p').textContent),
      textElements: rows.map((row) => row.querySelector('p').children.length),
      buttons: rows.map((row) => [...row.querySelectorAll('button')].map((item) => item.textContent)),
      barImages: document.getElementById('bar').querySelectorAll('img').length,
      pageImages: document.querySelectorAll('img').length,
      replyHidden: document.getElementById("message").hidden,
      dismissHidden: document.getElementById("dismiss").hidden,
      threadHidden: document.getElementById("thread").hidden,
      resumeHidden: resume.hidden,
      resumeShown: getComputedStyle(resume).display !== 'none',
      pauseHidden: pause.hidden,
      pauseShown: getComputedStyle(pause).display !== 'none',
    };
  })()`);

  const result = { before: await summary(), actionsBeforeClicks: actions.slice() };
  result.allow = await click("#approvals .approval:nth-child(1) button.allow");
  result.deny = await click("#approvals .approval:nth-child(1) button:not(.allow)");
  result.discard = await click("#approvals .approval:nth-child(2) button:nth-of-type(2)");
  result.stop = await click("#stop");
  // RATICODE_TEST_BAR_SCREENSHOTS names a folder for PNGs of the working and paused bar, for review.
  const shots = process.env.RATICODE_TEST_BAR_SCREENSHOTS;
  const shoot = async (name) => {
    if (!shots) return;
    await sleep(400);
    require("node:fs").writeFileSync(require("node:path").join(shots, `${name}.png`), (await bar.webContents.capturePage()).toPNG());
  };
  // Rem works: Pause is how the user pauses it.
  overlay.state({ active: true, label: "Rem", status: "Rem: Open the map and pick a city", paused: false, approvals: [] });
  await until(() => page("!document.getElementById('pause').hidden"), "Pause to show");
  result.working = await summary();
  await shoot("bar-working-pause");
  result.pause = await click("#pause");
  overlay.state({ active: true, label: "Rem", status: "You have control. Rem is paused.", paused: true, approvals: [],
    hint: "Say “continue” or press Resume to give control back." });
  await until(() => page("!document.getElementById('resume').hidden"), "Resume to show");
  result.paused = await summary();
  await shoot("bar-paused-resume");
  if (shots) {
    // Live voice with every button: View thread, Pause, the microphone and Stop.
    overlay.state({ active: true, label: "Rem", status: "Rem: Walk to the market and find the blacksmith", paused: false,
      approvals: [], voice: "listening", voiceStatus: "Listening", canMute: true, hasThread: true,
      queue: [{ id: "i1", text: "Walk to the market and find the blacksmith", state: "running" }] });
    await shoot("bar-live-voice-pause");
  }
  result.resume = await click("#resume");
  overlay.state({ active: true, label: "Rem", voice: "listening", hasThread: true, reply: MARKUP, failed: true });
  await until(() => page("!document.getElementById('thread').hidden"), "View thread to show");
  result.voice = await summary();
  result.reply = await page("document.getElementById('reply').textContent");
  // RATICODE_TEST_BAR_SCREENSHOT names a PNG to save the bar with a message into, for review.
  if (process.env.RATICODE_TEST_BAR_SCREENSHOT) {
    overlay.state({ active: true, label: "Rem", voice: "listening", hasThread: true,
      reply: "Your LinkedIn picture is saved as profile.jpg in Downloads." });
    await sleep(400);
    require("node:fs").writeFileSync(process.env.RATICODE_TEST_BAR_SCREENSHOT, (await bar.webContents.capturePage()).toPNG());
    overlay.state({ active: true, label: "Rem", voice: "listening", hasThread: true, reply: MARKUP, failed: true });
    await sleep(100);
  }
  result.thread = await click("#thread");
  result.dismiss = await click("#dismiss");
  result.actions = actions.slice();
  result.queue = await queueSteps(page);
  result.queueActions = actions.slice(result.actions.length);
  console.log(`COMPUTER_BAR_RESULT ${JSON.stringify(result)}`);
  clearTimeout(timer);
  overlay.close();
  app.exit(0);
}).catch((error) => {
  console.error(error.stack || String(error));
  app.exit(1);
});
