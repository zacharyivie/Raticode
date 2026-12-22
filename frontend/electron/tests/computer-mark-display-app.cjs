// One run of RT Computer Use's real bar and mark for computer-mark-display.test.cjs: a
// white window with a green "button", the mark circling the button with a label, and
// the bar asking for an OK above the window. It reads the screen's pixels back over X11
// and prints them as `COMPUTER_MARK_PIXELS {json}`, with no compositor on the display.
// computer-mark-display.test.cjs already starts this on a hidden display; run directly, it moves there.
require("./background-display.cjs").runInBackgroundDisplay();
const fs = require("node:fs");
const { app, BrowserWindow, ipcMain, nativeImage, screen } = require("electron");
const { createOverlay } = require("../computer-desktop.cjs");
const { createX11Driver } = require("../computer-x11.cjs");
const { checkArrow } = require("./computer-pointer.cjs");

app.disableHardwareAcceleration();
const timer = setTimeout(() => { console.error("The mark display test timed out"); app.exit(1); }, 40000);
const BUTTON = { x: 520, y: 400, size: 40 };
const page = `<body style="margin:0;background:#fff"><div style="position:absolute;left:${BUTTON.x - 20}px;top:${BUTTON.y - 20}px;width:${BUTTON.size}px;height:${BUTTON.size}px;background:#0f0"></div></body>`;

app.whenReady().then(async () => {
  const target = new BrowserWindow({ x: 0, y: 0, width: 1200, height: 700, frame: false, backgroundColor: "#ffffff", show: true });
  await target.loadURL(`data:text/html,${encodeURIComponent(page)}`);
  const overlay = createOverlay({ BrowserWindow, screen, ipcMain, onAction() {} });
  overlay.state({ active: true, label: "Rem", status: "Rem is waiting for your OK.", approvals: [{ id: "a1", kind: "app", text: "Let Rem use Tk?" }] });
  overlay.mark({ kind: "circle", x: BUTTON.x, y: BUTTON.y, label: "Submit is here", hold: true });
  await new Promise((resolve) => setTimeout(resolve, 2500));
  const driver = createX11Driver();
  const image = await driver.capture();
  overlay.mark({ kind: "arrow", x: BUTTON.x, y: BUTTON.y, label: "Submit is here", hold: true });
  await checkArrow(driver.capture, BUTTON.x, BUTTON.y, 1, 1, 0x00ff00);
  driver.close();
  const pixel = (x, y) => {
    const index = (y * image.width + x) * 4;
    return [image.data[index + 2], image.data[index + 1], image.data[index]];
  };
  const bar = { x: Math.round((1920 - 460) / 2), y: 12 };
  const pixels = {
    ringCentre: pixel(BUTTON.x, BUTTON.y),
    ringBand: pixel(BUTTON.x, BUTTON.y - 34),
    insideRing: pixel(BUTTON.x - 26, BUTTON.y),
    label: pixel(BUTTON.x + 36 + 12, BUTTON.y),
    pastLabel: pixel(BUTTON.x - 36 + 300, BUTTON.y),
    barCard: pixel(bar.x + 230, bar.y + 40),
    // The card behind the bar's words: a grid of points, because where a glyph lands
    // depends on the display's fonts, and one point can fall on a letter.
    barCardSamples: [20, 40, 60].flatMap((dy) => [60, 120, 180, 240, 300, 360, 400].map((dx) => pixel(bar.x + dx, bar.y + dy))),
    belowBarCard: pixel(bar.x + 60, bar.y + 180),
  };
  if (process.env.RATICODE_MARK_SHOT) {
    for (let index = 3; index < image.data.length; index += 4) image.data[index] = 255;
    fs.writeFileSync(process.env.RATICODE_MARK_SHOT, nativeImage.createFromBitmap(image.data, { width: image.width, height: image.height }).toPNG());
  }
  console.log(`COMPUTER_MARK_PIXELS ${JSON.stringify(pixels)}`);
  clearTimeout(timer);
  overlay.close();
  app.exit(0);
}).catch((error) => {
  console.error(error.stack || String(error));
  app.exit(1);
});
