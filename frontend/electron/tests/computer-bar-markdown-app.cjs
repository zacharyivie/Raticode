// One run of RT Computer Use's real bar for computer-bar-markdown.test.cjs: it shows a
// reply written in Markdown, with links, an image and a YouTube link, reads what the
// page built, clicks a link and the image's button, hands back the image and the
// video's preview the main process would load, and prints the result as
// `COMPUTER_BAR_MARKDOWN {json}`. With RATICODE_TEST_BAR_SCREENSHOTS set to a folder,
// it also saves the bar as PNGs there for review.
// The test already starts this on a hidden display; run directly, it moves there.
require("./background-display.cjs").runInBackgroundDisplay();
const fs = require("node:fs");
const path = require("node:path");
const { app, BrowserWindow, ipcMain, nativeImage, screen } = require("electron");
const { createOverlay } = require("../computer-desktop.cjs");

app.disableHardwareAcceleration();
const timer = setTimeout(() => { console.error("The bar Markdown test timed out"); app.exit(1); }, 40000);

const VIDEO = "https://www.youtube.com/watch?v=dQw4w9WgXcQ";
const COVER = "https://cdn.akamai.steamstatic.com/steam/apps/1145350/header.jpg";
const REPLY = [
  "## Steam is updated and open",
  "",
  "It took **2 minutes** to install the update. Here's what's on sale in your wishlist:",
  "",
  "1. **Hades II**: `$19.99` (33% off), [store page](https://store.steampowered.com/app/1145350/)",
  "2. **Celeste**: `$4.99`",
  "   - Includes the *Farewell* chapter",
  "3. ~~Hollow Knight~~ is no longer on sale",
  "",
  `![Hades II header](${COVER})`,
  "",
  "> The sale ends **Thursday**. [Don't click](javascript:alert(1)) <img src=x onerror=alert(1)>",
  "",
  "| Game | Price |",
  "| --- | --- |",
  "| Hades II | $19.99 |",
  "| Celeste | $4.99 |",
  "",
  `Trailer: ${VIDEO}`,
].join("\n");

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

// A small picture as a data: address, drawn here so the run needs no network.
function picture(width, height, paint) {
  const pixels = Buffer.alloc(width * height * 4);
  for (let y = 0; y < height; y += 1) {
    for (let x = 0; x < width; x += 1) {
      const [r, g, b] = paint(x / width, y / height);
      pixels.set([b, g, r, 255], (y * width + x) * 4);
    }
  }
  return nativeImage.createFromBitmap(pixels, { width, height }).toDataURL();
}

app.whenReady().then(async () => {
  const actions = [];
  const overlay = createOverlay({ BrowserWindow: RecordedWindow, screen, ipcMain, onAction: (message) => actions.push(message) });
  const folder = process.env.RATICODE_TEST_BAR_SCREENSHOTS;
  const bar = () => windows.find((window) => window.getTitle() === "RT Computer Use");
  const page = (script) => bar().webContents.executeJavaScript(script);
  async function shot(name) {
    if (!folder) return;
    await sleep(350);
    fs.writeFileSync(path.join(folder, name), (await bar().webContents.capturePage()).toPNG());
  }

  // Waiting for a slow app: the bar's status line counts the time.
  overlay.state({ active: true, label: "Rem", status: "Waiting for Steam to finish starting · 1:05 · 45%", steps: 3, approvals: [] });
  await until(() => bar() && page("document.getElementById('status').textContent.startsWith('Waiting for Steam')"), "the waiting status");
  await shot("bar-waiting-for-steam.png");

  overlay.state({ active: true, label: "Rem", voice: "listening", hasThread: true, status: "Rem finished.", reply: REPLY });
  await until(() => page("Boolean(document.querySelector('#reply .heading'))"), "the reply's heading");
  await until(() => actions.some((item) => item.action === "preview"), "the video preview request");
  const read = () => page(`(() => {
    const reply = document.getElementById('reply');
    return {
      headings: [...reply.querySelectorAll('.heading')].map((item) => [item.getAttribute('aria-level'), item.textContent]),
      items: [...reply.querySelectorAll('li')].map((item) => item.firstElementChild?.textContent || ''),
      strong: [...reply.querySelectorAll('strong')].map((item) => item.textContent),
      code: [...reply.querySelectorAll('code')].map((item) => item.textContent),
      links: [...reply.querySelectorAll('a')].map((item) => [item.className, item.textContent, item.getAttribute('href')]),
      rows: [...reply.querySelectorAll('tr')].map((row) => [...row.children].map((cell) => cell.textContent)),
      quote: reply.querySelector('blockquote')?.textContent || '',
      deleted: reply.querySelector('del')?.textContent || '',
      buttons: [...reply.querySelectorAll('button.media-load')].map((item) => item.textContent),
      images: [...document.querySelectorAll('img')].map((item) => item.src.slice(0, 22)),
      scripts: document.querySelectorAll('script').length,
      video: [...reply.querySelectorAll('a.video')].map((item) => item.querySelector('.video-title').textContent),
      scrollable: reply.scrollHeight > reply.clientHeight,
      replyHeight: reply.getBoundingClientRect().height,
      location: location.pathname.split('/').pop(),
    };
  })()`);
  const result = { rendered: await read(), requests: actions.slice() };

  // The video card's thumbnail and title arrive from the main process.
  const thumbnail = picture(160, 90, (x, y) => [40 + 180 * x, 20 + 60 * y, 90 + 120 * (1 - x)]);
  overlay.media({ kind: "preview", url: VIDEO, title: "Hades II - Official Launch Trailer", image: thumbnail });
  await until(() => page("Boolean(document.querySelector('a.video img'))"), "the video thumbnail");
  await shot("bar-markdown-reply.png");

  // A link click asks the main process to open the address; the page never navigates.
  let before = actions.length;
  await page("document.querySelector('#reply p a').click()");
  await until(() => actions.length > before, "the link click");
  result.link = actions.slice(before);

  // The image waits for a click, then shows what the main process loaded.
  before = actions.length;
  await page("document.querySelector('button.media-load').click()");
  await until(() => actions.length > before, "the image request");
  result.imageRequest = actions.slice(before);
  result.loading = await page("document.querySelector('button.media-load').textContent");
  overlay.media({ kind: "image", url: COVER, image: picture(460, 215, (x, y) => [30 + 200 * y, 10 + 40 * x, 40 + 100 * x]) });
  await until(() => page("Boolean(document.querySelector('a.picture img'))"), "the loaded image");
  result.after = await read();
  await page("document.querySelector('a.picture').scrollIntoView({ block: 'center' })");
  await shot("bar-markdown-image-loaded.png");
  await page("document.getElementById('reply').scrollTop = 1e6");
  await shot("bar-markdown-table-and-video.png");

  // A failed image offers its address instead; a click on the video card opens it.
  overlay.state({ active: true, label: "Rem", voice: "listening", hasThread: true, status: "Rem finished.",
    reply: `Here: ![Missing](https://example.com/missing.png) and ${VIDEO}` });
  await until(() => page("document.querySelectorAll('button.media-load').length === 1"), "the second reply");
  await page("document.querySelector('button.media-load').click()");
  overlay.media({ kind: "image", url: "https://example.com/missing.png", image: "" });
  await until(() => page("document.querySelector('button.media-load').textContent.includes('in a browser tab')"), "the fallback");
  result.fallback = await page("document.querySelector('button.media-load').textContent");
  before = actions.length;
  await page("document.querySelector('a.video').click()");
  await until(() => actions.length > before, "the video click");
  result.videoClick = actions.slice(before);
  result.location = await page("location.pathname.split('/').pop()");
  console.log(`COMPUTER_BAR_MARKDOWN ${JSON.stringify(result)}`);
  clearTimeout(timer);
  overlay.close();
  app.exit(0);
}).catch((error) => {
  console.error(error.stack || String(error));
  app.exit(1);
});
