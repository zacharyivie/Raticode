// One run of Rem's real drawings for computer-drawing-display.test.cjs: a light app
// window with an Export dialog, the bar, and two scenes Rem might draw over it. It reads
// the screen's pixels back over X11 with no compositor on the display, asks X11 which
// window takes input under each drawing, and prints `COMPUTER_DRAWING_RESULT {json}`.
// It then draws the same scenes as a compositor shows them (see-through fills and the
// dimmed spotlight): Xvfb has no compositor, so it reads the drawing window's own pixels
// and lays them over the screen. RATICODE_TEST_DRAWING_SHOTS=<folder> saves each scene
// as a PNG there.
// computer-drawing-display.test.cjs already starts this on a hidden display; run directly, it moves there.
require("./background-display.cjs").runInBackgroundDisplay();
const fs = require("node:fs");
const path = require("node:path");
const { app, BrowserWindow, ipcMain, nativeImage, screen } = require("electron");
const { createOverlay } = require("../computer-desktop.cjs");
const { createX11Driver } = require("../computer-x11.cjs");
const { X11Client } = require("../x11-client.cjs");

app.disableHardwareAcceleration();
const timer = setTimeout(() => { console.error("The drawing display test timed out"); app.exit(1); }, 100000);
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

// A plain settings dialog, so the drawings have something real to point at.
const PAGE = `<!doctype html><meta charset="utf-8"><style>
  body { margin: 0; background: #eef1f6; font: 14px system-ui, sans-serif; color: #1f2937; }
  .top { height: 44px; background: #fff; border-bottom: 1px solid #d5dbe5; display: flex; align-items: center; gap: 22px; padding: 0 20px; }
  .dialog { position: absolute; left: 360px; top: 220px; width: 560px; height: 400px; background: #fff; border-radius: 10px; box-shadow: 0 8px 30px rgba(15, 23, 42, .18); }
  h2 { margin: 0; padding: 18px 24px; font-size: 17px; border-bottom: 1px solid #e5e7eb; }
  .row { position: absolute; left: 24px; display: flex; align-items: center; gap: 12px; }
  .row span { width: 80px; color: #4b5563; }
  input, select { width: 180px; height: 30px; border: 1px solid #c7ced9; border-radius: 6px; padding: 0 8px; font: inherit; background: #fff; }
  .export { position: absolute; right: 24px; bottom: 22px; width: 110px; height: 36px; border: 0; border-radius: 7px; background: #00c000; color: #fff; font: 600 14px system-ui; }
  .cancel { position: absolute; right: 148px; bottom: 22px; width: 90px; height: 36px; border: 1px solid #c7ced9; border-radius: 7px; background: #fff; font: inherit; }
</style>
<div class="top"><b>Pixel Studio</b><span>File</span><span>Edit</span><span>Image</span><span>Help</span></div>
<div class="dialog" id="dialog"><h2>Export image</h2>
  <div class="row" style="top:84px"><span>Width</span><input id="width" value="1920"></div>
  <div class="row" style="top:134px"><span>Height</span><input id="height" value="1080"></div>
  <div class="row" style="top:184px"><span>Format</span><select id="format"><option>PNG</option></select></div>
  <div class="row" style="top:234px"><span>Quality</span><input value="90"></div>
  <button class="cancel">Cancel</button><button class="export" id="export">Export</button>
</div>`;

// Where the page laid out its controls, in native pixels (the display's scale is 1).
const BOXES = `Object.fromEntries(["width", "height", "format", "export", "dialog"].map((id) => {
  const r = document.getElementById(id).getBoundingClientRect();
  return [id, { x: Math.round(r.x), y: Math.round(r.y), width: Math.round(r.width), height: Math.round(r.height) }];
}))`;

// What Rem might draw: numbered steps to fill in the size and export, then a spotlight
// on the dialog with a circled format. The green box reaches under the bar.
function scenes({ width, height, format, export: button, dialog }) {
  const size = { x: width.x - 8, y: width.y - 8, width: width.width + 16, height: height.y + height.height - width.y + 16 };
  const exportCentre = { x: button.x + button.width / 2, y: button.y + button.height / 2, button };
  const formatCentre = { x: format.x + format.width / 2, y: format.y + format.height / 2 };
  return {
    points: { size, exportCentre, formatCentre, dialog },
    steps: [
      { type: "box", color: "yellow", label: "Set the size here", ...size },
      { type: "step", color: "cyan", label: "", x: size.x + size.width + 24, y: width.y + width.height / 2, number: 1 },
      { type: "step", color: "cyan", label: "", x: size.x + size.width + 24, y: height.y + height.height / 2, number: 2 },
      // As Rem would from the controls list: the button's bounds, so the arrow stops outside it.
      { type: "arrow", color: "pink", label: "Then click Export", ...button },
      { type: "box", color: "green", label: "", x: 700, y: 8, width: 520, height: 60 },
    ],
    spotlight: [
      { type: "spotlight", color: "cyan", label: "Only this dialog matters", ...dialog },
      { type: "circle", color: "orange", label: "", ...formatCentre, radius: 44 },
      { type: "callout", color: "orange", label: "PNG keeps transparency", x: formatCentre.x + 110, y: formatCentre.y },
    ],
  };
}

const windows = [];
class RecordedWindow extends BrowserWindow {
  constructor(options) {
    super(options);
    windows.push(this);
  }
}

// Pixels inside `box` that a drawing painted: the arrow's pink or its dark outline.
function painted(image, box) {
  let count = 0;
  for (let y = box.y; y < box.y + box.height; y += 1) {
    for (let x = box.x; x < box.x + box.width; x += 1) {
      const [r, g, b] = rgb(image, x, y);
      if (Math.max(r, g, b) < 70 || (r > 200 && g < 150 && b > 140)) count += 1;
    }
  }
  return count;
}

// Whether a pixel is on the bar's card, whose corners are rounded 16 px.
function onCard(card, x, y) {
  if (x < card.x || y < card.y || x >= card.x + card.width || y >= card.y + card.height) return false;
  const dx = Math.max(card.x + 16 - x, x - (card.x + card.width - 17), 0);
  const dy = Math.max(card.y + 16 - y, y - (card.y + card.height - 17), 0);
  return dx * dx + dy * dy <= 16 * 16;
}

// A drawing window's own pixels (premultiplied BGRA) over a screen capture. The bar's
// card stays as captured: the bar is the window above the drawings.
function blend(image, picture, at, above) {
  const { width, height } = picture.getSize();
  const top = picture.toBitmap();
  const data = Buffer.from(image.data);
  for (let y = 0; y < height && at.y + y < image.height; y += 1) {
    for (let x = 0; x < width && at.x + x < image.width; x += 1) {
      const from = (y * width + x) * 4;
      const to = ((at.y + y) * image.width + at.x + x) * 4;
      const sx = at.x + x;
      const sy = at.y + y;
      if (onCard(above, sx, sy)) continue;
      const keep = 1 - top[from + 3] / 255;
      for (let c = 0; c < 3; c += 1) data[to + c] = Math.min(255, Math.round(top[from + c] + data[to + c] * keep));
    }
  }
  return { width: image.width, height: image.height, data };
}

function rgb(image, x, y) {
  const index = (y * image.width + x) * 4;
  return [image.data[index + 2], image.data[index + 1], image.data[index]];
}

function save(image, name) {
  const folder = process.env.RATICODE_TEST_DRAWING_SHOTS;
  if (!folder) return;
  const pixels = Buffer.from(image.data);
  for (let index = 3; index < pixels.length; index += 4) pixels[index] = 255;
  fs.writeFileSync(path.join(folder, `${name}.png`), nativeImage.createFromBitmap(pixels, { width: image.width, height: image.height }).toPNG());
}

// The top-level window that takes input at a pixel. TranslateCoordinates follows input shapes.
async function windowAt(client, x, y) {
  const reply = await client.request(40, 0, X11Client.words(client.root, client.root, x | (y << 16)));
  return reply.readUInt32LE(8);
}

const id = (window) => window.getNativeWindowHandle().readUInt32LE(0);

async function until(check, what) {
  for (let tries = 0; tries < 200; tries += 1) {
    if (await check()) return;
    await sleep(25);
  }
  throw new Error(`Gave up waiting for ${what}`);
}

app.whenReady().then(async () => {
  const target = new BrowserWindow({ x: 0, y: 0, width: 1920, height: 1080, frame: false, backgroundColor: "#eef1f6", show: true });
  await target.loadURL(`data:text/html,${encodeURIComponent(PAGE)}`);
  const driver = createX11Driver();
  const client = new X11Client();
  await client.connect();
  const overlay = createOverlay({ BrowserWindow: RecordedWindow, screen, ipcMain, onAction() {}, composited: () => driver.compositing() });
  overlay.state({ active: true, label: "Rem", status: "Rem is drawing on your screen." });
  await sleep(800);
  const bar = windows[0];
  const plan = scenes(await target.webContents.executeJavaScript(BOXES));
  const { size, exportCentre, formatCentre, dialog } = plan.points;
  // A point along the arrow: it comes from the display's middle toward Export and stops
  // 6 px outside the button.
  const toward = Math.hypot(960 - exportCentre.x, 540 - exportCentre.y);
  const d = { x: (960 - exportCentre.x) / toward, y: (540 - exportCentre.y) / toward };
  const { button } = exportCentre;
  const gap = Math.min((button.width / 2 + 6) / Math.abs(d.x), (button.height / 2 + 6) / Math.abs(d.y));
  const shaft = [Math.round(exportCentre.x + (gap + 50) * d.x), Math.round(exportCentre.y + (gap + 50) * d.y)];
  const boxEdge = [size.x - 3, size.y + Math.round(size.height / 2)];
  const insideBox = [size.x + Math.round(size.width / 2), size.y + 20];
  const circleEdge = [Math.round(formatCentre.x), Math.round(formatCentre.y - 44)];
  const insideCircle = [Math.round(formatCentre.x + 10), Math.round(formatCentre.y - 9)];
  const step = plan.steps[1];
  const result = { compositing: await driver.compositing(), scenes: {} };
  for (const name of ["steps", "spotlight"]) {
    await overlay.draw(plan[name], { seconds: 30 });
    const drawn = windows.find((window) => window !== bar);
    await until(() => drawn.isVisible(), `the ${name} drawing`);
    await sleep(700);
    const image = await driver.capture();
    save(image, `drawing-${name}`);
    const barBounds = bar.getBounds();
    const stop = await bar.webContents.executeJavaScript("(({ x, y, height }) => [x + 6, y + height / 2])(document.getElementById('stop').getBoundingClientRect())");
    const stopPixel = [barBounds.x + Math.round(stop[0]), barBounds.y + Math.round(stop[1])];
    const at = ([x, y]) => rgb(image, x, y);
    result.scenes[name] = {
      barStop: at(stopPixel),
      inputUnderBar: await windowAt(client, ...stopPixel) === id(bar),
      pixels: name === "steps" ? {
        boxEdge: at(boxEdge),
        insideBox: at(insideBox),
        exportCentre: at([Math.round(exportCentre.x), Math.round(exportCentre.y)]),
        exportPainted: painted(image, button),
        arrowShaft: at(shaft),
        stepBadge: at([Math.round(step.x - 9), Math.round(step.y - 7)]),
        betweenDrawings: at([1500, 900]),
      } : {
        circleEdge: at(circleEdge),
        insideCircle: at(insideCircle),
        spotlightEdge: at([dialog.x - 3, dialog.y + 200]),
        outsideSpotlight: at([1500, 900]),
      },
      // Clicks reach the app below every drawing.
      clickThrough: await Promise.all([boxEdge, shaft, circleEdge, insideBox]
        .map(async ([x, y]) => await windowAt(client, x, y) === id(target))),
    };
  }
  // A screenshot hides the drawings; Rem sees only the app.
  await overlay.hideMarks();
  result.hiddenForScreenshot = rgb(await driver.capture(), ...circleEdge);
  overlay.restoreDrawings();
  await overlay.clearDrawings();
  await sleep(300);
  result.clearedPixel = rgb(await driver.capture(), ...insideBox);
  // Two protected windows that touch, over the highlighted fields: nothing is painted there.
  const half = Math.round(size.height / 2);
  const shielded = [{ ...size, x: size.x - 10, y: size.y - 10, width: size.width + 20, height: half + 10 },
    { ...size, x: size.x - 10, y: size.y + half, width: size.width + 20, height: size.height - half + 10 }];
  await overlay.draw(plan.steps, { seconds: 30, keepClear: shielded });
  const drawing = windows.find((window) => window !== bar);
  await until(() => drawing.isVisible(), "the drawing beside protected windows");
  await sleep(700);
  const beside = await driver.capture();
  save(beside, "drawing-beside-protected");
  result.shielded = { boxEdges: [boxEdge, [boxEdge[0], size.y + half], [boxEdge[0], size.y + 12]].map((spot) => rgb(beside, ...spot)), arrowShaft: rgb(beside, ...shaft) };
  // They moved away: the box shows again without a new drawing.
  overlay.keepClear([]);
  await sleep(500);
  result.shielded.after = rgb(await driver.capture(), ...boxEdge);
  await overlay.clearDrawings();
  overlay.close();

  // The same scenes where a compositor runs.
  const first = windows.length;
  const composited = createOverlay({ BrowserWindow: RecordedWindow, screen, ipcMain, onAction() {}, composited: async () => true });
  composited.state({ active: true, label: "Rem", status: "Rem is drawing on your screen." });
  await sleep(800);
  result.composited = {};
  for (const name of ["steps", "spotlight"]) {
    await composited.draw(plan[name], { seconds: 30 });
    let drawn;
    await until(() => (drawn = windows.slice(first).find((window) => window.webContents.getURL().endsWith("kind=draw")))?.isVisible(), `the composited ${name} drawing`);
    // Past the fade-in and the three pulses, when the drawing holds still.
    await sleep(5600);
    const picture = await drawn.webContents.capturePage();
    await composited.hideMarks();
    const barWindow = windows[first];
    const card = await barWindow.webContents.executeJavaScript("(({ x, y, width, height }) => ({ x, y, width, height }))(document.getElementById('bar').getBoundingClientRect())");
    const barAt = barWindow.getBounds();
    const above = { x: barAt.x + Math.round(card.x), y: barAt.y + Math.round(card.y), width: Math.round(card.width), height: Math.round(card.height) };
    const image = blend(await driver.capture(), picture, drawn.getBounds(), above);
    composited.restoreDrawings();
    save(image, `drawing-${name}-composited`);
    const at = ([x, y]) => rgb(image, x, y);
    result.composited[name] = name === "steps" ? {
      transparentCorner: picture.toBitmap()[3],
      insideBox: at(insideBox),
      exportCentre: at([Math.round(exportCentre.x), Math.round(exportCentre.y)]),
      exportPainted: painted(image, button),
      arrowShaft: at(shaft),
      betweenDrawings: at([1500, 900]),
    } : {
      insideCircle: at(insideCircle),
      insideSpotlight: at([dialog.x + 40, dialog.y + dialog.height - 40]),
      outsideSpotlight: at([1500, 900]),
    };
  }
  await composited.clearDrawings();
  composited.close();
  console.log(`COMPUTER_DRAWING_RESULT ${JSON.stringify(result)}`);
  driver.close();
  client.close();
  clearTimeout(timer);
  app.exit(0);
}).catch((error) => {
  console.error(error.stack || String(error));
  app.exit(1);
});
