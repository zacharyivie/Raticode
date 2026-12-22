// One run of RT Computer Use's real bar for computer-bar-question.test.cjs: a question Rem
// directs, first while Rem checks what the user said, then left to the user with Rem's
// reason, then answered by Rem. It reads what the page drew each time and prints it as
// `COMPUTER_BAR_QUESTION {json}`. With RATICODE_TEST_BAR_SCREENSHOTS set to a folder, it
// also saves the bar as PNGs there for review.
// The test already starts this on a hidden display; run directly, it moves there.
require("./background-display.cjs").runInBackgroundDisplay();
const fs = require("node:fs");
const path = require("node:path");
const { app, BrowserWindow, ipcMain, screen } = require("electron");
const { createOverlay } = require("../computer-desktop.cjs");

app.disableHardwareAcceleration();
const timer = setTimeout(() => { console.error("The bar question test timed out"); app.exit(1); }, 40000);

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

const QUESTION = "Two Firefox windows are open. Which one should I use?";
const live = { active: true, label: "Rem", voice: "listening", hasThread: true, status: "Rem has a question.",
  queue: [{ id: "i1", text: "Open my notes in Firefox", state: "running" }] };
const asking = (note) => ({
  ...live, hint: "Say your answer, “yes” or “no”.",
  // The reply from before stays in the state; the bar hides it while the question waits.
  reply: "Opened Firefox.",
  approvals: [{ id: "a000000001", kind: "question", app: "", text: QUESTION, choices: ["Continue", "Stop"], ...(note ? { note } : {}) }],
});

app.whenReady().then(async () => {
  const overlay = createOverlay({ BrowserWindow: RecordedWindow, screen, ipcMain, onAction: () => {} });
  const folder = process.env.RATICODE_TEST_BAR_SCREENSHOTS;
  const bar = () => windows.find((window) => window.getTitle() === "RT Computer Use");
  const page = (script) => bar().webContents.executeJavaScript(script);
  async function shot(name) {
    if (!folder) return;
    await sleep(350);
    fs.writeFileSync(path.join(folder, name), (await bar().webContents.capturePage()).toPNG());
  }
  // Drawn: in the page, not hidden by itself or a parent, and styled to show. The headless
  // platform gives the window no size, so this doesn't measure boxes.
  const shown = (selector) => `(() => { const item = document.querySelector(${JSON.stringify(selector)});
    if (!item || item.closest('[hidden]')) return false;
    for (let node = item; node; node = node.parentElement) {
      const style = getComputedStyle(node);
      if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') return false;
    }
    return item.textContent.trim().length > 0; })()`;
  const read = () => page(`({
    question: [...document.querySelectorAll('.approval')].map((row) => row.querySelector('p').textContent),
    note: document.querySelector('.approval-note')?.textContent || '',
    noteShown: ${shown(".approval-note")},
    buttons: [...document.querySelectorAll('.approval button')].map((item) => item.textContent),
    replyShown: ${shown("#message")},
    reply: document.getElementById('reply').textContent,
    status: document.getElementById('status').textContent,
  })`);

  const result = {};
  overlay.state(asking("Rem is checking what you said…"));
  await until(() => bar() && page("Boolean(document.querySelector('.approval-note'))"), "the checking note");
  result.checking = await read();
  await shot("bar-question-rem-checking.png");

  overlay.state(asking("Rem needs you: Only you know which window has your notes."));
  await until(() => page("document.querySelector('.approval-note')?.textContent.startsWith('Rem needs you')"), "Rem's reason");
  result.needsYou = await read();
  await shot("bar-question-rem-needs-you.png");

  overlay.state({ ...live, status: "Rem is using your computer.", approvals: [],
    reply: "Answered from what you said: “Continue: the window with the notes tab.”" });
  await until(() => page("!document.querySelector('.approval')"), "the answered question");
  result.answered = await read();
  await shot("bar-question-answered-by-rem.png");

  // A thread Rem started for a typed instruction, with live voice off: the message area says it.
  overlay.state({ active: true, label: "Rem", status: "Rem is using your computer.", steps: 4, approvals: [],
    reply: "Answered from what you said: “Continue: the Steam window, not the one in the browser.”" });
  await until(() => page("document.getElementById('reply').textContent.includes('Steam window')"), "the typed hand-over's answer");
  result.typed = await read();
  await shot("bar-question-answered-typed-hand-over.png");

  console.log(`COMPUTER_BAR_QUESTION ${JSON.stringify(result)}`);
  clearTimeout(timer);
  overlay.close();
  app.exit(0);
}).catch((error) => {
  console.error(error.stack || String(error));
  app.exit(1);
});
