// Run by computer_x11.cjs on its private Xvfb display. Inspect real X11 pixels
// independently of the controller's captures, including while the ring is up.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { setTimeout: sleep } = require("node:timers/promises");
const { BrowserWindow, ipcMain, nativeImage, screen } = require("electron");
const { createComputerControl } = require("../computer-control.cjs");
const { createOverlay } = require("../computer-desktop.cjs");

function save(image, name) {
  const folder = process.env.RATICODE_TEST_POINTER_SHOTS;
  if (!folder) return;
  const pixels = Buffer.from(image.data);
  for (let i = 3; i < pixels.length; i += 4) pixels[i] = 255;
  fs.writeFileSync(path.join(folder, name + ".png"), nativeImage.createFromBitmap(pixels, {
    width: image.width, height: image.height,
  }).toPNG());
}

async function until(read, what) {
  const deadline = Date.now() + 3000;
  do {
    const value = await read();
    if (value) return value;
    await sleep(5);
  } while (Date.now() < deadline);
  throw new Error(`Didn't see ${what}`);
}

function rgb(image, x, y) {
  return image.data.readUInt32LE((y * image.width + x) * 4) & 0xffffff;
}

// Check the actual X11 pixels, including the gaps in the Linux window shape.
async function checkArrow(capture, x, y, dx, dy, target) {
  const pixel = (image, u, v) => rgb(image, x + dx * u, y + dy * v);
  const pink = 0xf472b6;
  await until(async () => {
    const frame = await capture();
    // The window can move before Electron repaints the label and the tip.
    const label = pixel(frame, 62, 48);
    return pixel(frame, 11, 11) === pink && label > 0 && label < 0x404040;
  }, `the arrow tip and label at ${x}, ${y}`);
  // The separate status bar may still be painting its new text.
  if (process.env.RATICODE_TEST_POINTER_SHOTS) await sleep(200);
  const image = await capture();
  assert.equal(pixel(image, 40, 40), pink, "shaft");
  assert.equal(pixel(image, 11, 11), pink, "tip");
  assert.equal(pixel(image, 23, 14), pink, "one side of the head");
  assert.equal(pixel(image, 14, 23), pink, "other side of the head");
  assert.equal(pixel(image, 40, 25), 0xffffff, "clear beside the shaft");
  assert.equal(pixel(image, 0, 34), 0xffffff, "no ring");
  assert.equal(pixel(image, 0, 0), target, "target still visible");
  assert.equal(pixel(image, 3, 3), target, "gap before the tip");
  return image;
}

// Ask X11 which child of the root receives input at a pixel, without moving
// the pointer or clicking. TranslateCoordinates respects the input shape.
async function windowAt(client, x, y) {
  const reply = await client.request(40, 0, client.constructor.words(client.root, client.root, x | (y << 16)));
  return reply.readUInt32LE(8);
}

async function checkCrowdedPairs({ client, driver, panel, control, mark, bar, stop }) {
  const colors = [0x2359b5, 0xc65c1a];
  const long = [
    "Fill sets the color inside your own shape. Choose this swatch to change the fill without changing the outline color.",
    "Stroke sets the color along your own shape. Choose this swatch to change the outline without changing the fill color.",
  ];
  assert.deepEqual(long.map((text) => text.length), [116, 117]);
  panel.setBounds({ x: 0, y: 0, width: 640, height: 480 });
  for (const [name, shape, points, labels, samples] of [
    ["nearby-arrows", "arrow", [[40, 40], [80, 80]], ["Fill", "Stroke"], [[80, 40], [120, 120]]],
    ["nearby-circles", "circle", [[260, 200], [260, 234]], ["Fill", "Stroke"], [[260, 187], [260, 221]]],
    ["long-labels", "circle", [[510, 44], [510, 436]], long, [[510, 10], [510, 402]]],
  ]) {
    const marks = points.map(([x, y], i) => ({ x, y, shape, label: labels[i] }));
    const buttons = marks.map(({ x, y }, i) =>
      `<button style="left:${x}px;top:${y}px;background:#${colors[i].toString(16)}"></button>`);
    const page = `<style>body { background: #f0f3f8 }
      button { position:absolute; transform:translate(-50%,-50%); border:none; border-radius:50%;
        width:16px; height:16px; box-shadow:0 0 0 2px white,0 0 0 3px #bdc7db }
      </style>${buttons.join("")}`;
    await panel.loadURL("data:text/html," + encodeURIComponent(page));
    await control.handle({ action: "point", agent: "test", marks });
    await until(() => mark.webContents.executeJavaScript(`
      [...document.querySelectorAll('.label')].map(el => el.textContent).join() === ${JSON.stringify(labels.join())}
      && document.querySelector('.mark').dataset.kind === "${shape}"`), name);
    await mark.webContents.executeJavaScript("Promise.all(document.getAnimations().map(a => a.finished))");
    const labelEdges = await mark.webContents.executeJavaScript(`
      [...document.querySelectorAll('.label')].map(el => {
        const rect = el.getBoundingClientRect();
        return [rect.x + 4, rect.y + rect.height / 2];
      })`);
    const origin = mark.getBounds();
    const bx = bar.getBounds().x + Math.round(stop.x + 8);
    const by = bar.getBounds().y + Math.round(stop.y + stop.height / 2);
    const frame = await until(async () => {
      const shot = await driver.capture();
      return rgb(shot, bx, by) === 0xb91c1c && marks.every(({ x, y }, i) => rgb(shot, x, y) === colors[i])
        && samples.every(([x, y]) => rgb(shot, x, y) === (shape === "arrow" ? 0xf472b6 : 0x22d3ee))
        && labelEdges.every(([x, y]) => {
          const pixel = rgb(shot, origin.x + Math.round(x), origin.y + Math.round(y));
          return pixel > 0 && pixel < 0x404040;
        }) && shot;
    }, name + " with both target centers and Stop visible");
    assert.equal(await windowAt(client, bx, by), bar.getNativeWindowHandle().readUInt32LE());
    for (const [x, y] of samples) {
      assert.equal(await windowAt(client, x, y), panel.getNativeWindowHandle().readUInt32LE(), "click through the mark");
    }
    save(frame, name);
  }
}

async function checkPair(client, driver) {
  const overlay = createOverlay({ BrowserWindow, screen, ipcMain, onAction() {} });
  const control = createComputerControl({ driver, overlay, encode: (image) => image });
  const panel = new BrowserWindow({ x: 40, y: 120, width: 560, height: 240, frame: false, focusable: false });
  const page = `<style>
    body { margin:0; font:16px system-ui; color:#1e2835; text-align:center; border:1px solid #ced5de; border-radius:12px }
    h3 { margin:30px 0; font-size:18px }
    input { position:absolute; top:80px; width:96px; height:40px; box-sizing:border-box;
      font:16px system-ui; color:inherit; text-align:center; border:1px solid #9eaabc; border-radius:6px }
    </style><body><h3>Image size in pixels</h3>
    <input style="left:172px" value="1200"><input style="left:292px" value="800"></body>`;
  try {
    await panel.loadURL("data:text/html," + encodeURIComponent(page));
    const marks = ["Width", "Height"].map((label, i) => ({ x: 260 + i * 120, y: 232, shape: "arrow", label }));
    await control.handle({ action: "point", agent: "test", marks });
    const frame = await until(async () => {
      const shot = await driver.capture();
      return rgb(shot, 492, 44) === 0xb91c1c && marks.every(({ x, y }, i) => {
        const dx = i ? 1 : -1;
        const label = rgb(shot, x + dx * 62, y + 48);
        return rgb(shot, x + dx * 11, y + 11) === 0xf472b6 && label > 0 && label < 0x404040;
      }) && shot;
    }, "both arrows and labels in one frame");
    const mark = BrowserWindow.getAllWindows().find((win) => win.isVisible() && win.webContents.getURL().includes("kind=mark"));
    const bar = BrowserWindow.getAllWindows().find((win) => win.webContents.getURL().includes("kind=bar"));
    const labels = await mark.webContents.executeJavaScript("[...document.querySelectorAll('.label')].map(el => el.textContent)");
    assert.deepEqual(labels, ["Width", "Height"]);
    for (const [i, { x, y }] of marks.entries()) {
      assert.equal(rgb(frame, x, y), 0xffffff, "target visible through the mark");
      const labelX = x + (i ? 62 : -62);
      assert.equal(await windowAt(client, labelX, y + 48), panel.getNativeWindowHandle().readUInt32LE(), "click through the label");
    }
    const stop = await bar.webContents.executeJavaScript("document.getElementById('stop').getBoundingClientRect().toJSON()");
    const bx = bar.getBounds().x + Math.round(stop.x + 8);
    const by = bar.getBounds().y + Math.round(stop.y + stop.height / 2);
    assert.equal(rgb(frame, bx, by), 0xb91c1c);
    assert.equal(await windowAt(client, bx, by), bar.getNativeWindowHandle().readUInt32LE());
    save(frame, "width-height");
    const { image } = await control.handle({ agent: "test", action: "observe" });
    for (const [i, { x, y }] of marks.entries()) {
      const dx = i ? 1 : -1;
      assert.equal(rgb(image, x + dx * 11, y + 11), 0xffffff, "arrow cleared");
      assert.equal(rgb(image, x + dx * 62, y + 48), 0xffffff, "label cleared");
    }
    assert.equal(mark.isVisible(), false);
    await checkCrowdedPairs({ client, driver, panel, control, mark, bar, stop });
    console.log("PASS Width and Height together, both click-through, Stop clear");
  } finally {
    control.stop();
    overlay.close();
    panel.destroy();
  }
}

async function checkPointer(driver, assertClear, client) {
  const overlay = createOverlay({ BrowserWindow, screen, ipcMain, onAction({ action }) {
    if (action === "stop") control.stop("button");
  } });
  const capture = driver.capture;
  let captures = 0;
  driver.capture = () => { captures += 1; return capture(); };
  const control = createComputerControl({ driver, overlay, encode: (image) => image });
  const x = 200;
  const y = 240;
  const handle = (action, options) => control.handle({ agent: "test", action, ...options });
  const point = () => handle("point", { x, y, note: "Look here" });
  const click = () => handle("act", { actions: [{ type: "click", x, y }] });
  const ring = async () => {
    const image = await capture();
    const i = ((y - 34) * image.width + x) * 4;
    return image.data[i] > 150 && image.data[i + 1] > 130 && image.data[i + 2] < 110 && image;
  };
  try {
    const first = click();
    const approval = await until(() => control.status().approvals[0], "click approval");
    control.answer(approval.id, "allow");
    await until(ring, "the first click ring");
    assertClear((await first).image, x, y);

    const next = click();
    const feedback = await until(ring, "the click ring on the loaded overlay");
    const reply = await next;
    assert.equal(reply.result.done, 1);
    assertClear(reply.image, x, y);
    save(feedback, "click");
    save(reply.image, "observation");

    await point();
    await until(ring, "the teaching mark");
    await handle("observe", { screenshot: false });
    await sleep(1000);
    const teaching = await ring();
    assert.ok(teaching, "a text observation leaves the teaching mark up");
    save(teaching, "teaching");
    assertClear((await handle("observe")).image, x, y);

    // A small green target makes the gap before the arrow visible.
    const target = new BrowserWindow({ x: x - 6, y: y - 6, width: 12, height: 12, frame: false, focusable: false });
    await target.loadURL("data:text/html,<body style='background:lime'>");
    await until(async () => rgb(await capture(), x, y) === 0x00ff00, "green target");
    await handle("point", { x, y, shape: "arrow", note: "Selected color" });
    save(await checkArrow(capture, x, y, 1, 1, 0x00ff00), "arrow");
    target.destroy();
    assertClear((await handle("observe")).image, x, y);

    const bar = BrowserWindow.getAllWindows().find((window) => window.webContents.getURL().includes("kind=bar"));
    const mark = BrowserWindow.getAllWindows().find((window) => window.webContents.getURL().includes("kind=mark"));
    // The Stop button normally sits here. Capture the actual display while
    // X11 has the mouse down, after the ring has replaced the arrow.
    const top = { x: 510, y: 44 };
    await handle("point", { ...top, shape: "arrow", note: "Notes" });
    await checkArrow(capture, top.x, top.y, -1, 1, 0xffffff);
    const button = driver.button;
    driver.button = async (number, down, active) => {
      const sent = await button(number, down, active);
      assert.ok(bar.getBounds().y > top.y, "the bar stayed below the target");
      if (down) {
        const held = await until(async () => {
          const frame = await capture();
          return rgb(frame, top.x, top.y + 34) === 0x22d3ee && frame;
        }, "the click ring at the former Stop position");
        assert.equal(rgb(held, top.x, top.y), 0xffffff);
        save(held, "top-click");
      }
      return sent;
    };
    try {
      const clicked = await handle("act", { actions: [{ type: "click", ...top }] });
      assert.equal(clicked.result.done, 1, clicked.result.stopped);
    } finally {
      driver.button = button;
    }
    const checkLabel = async (image) => {
      const box = await mark.webContents.executeJavaScript("document.querySelector('.label').getBoundingClientRect().toJSON()");
      const bounds = mark.getContentBounds();
      assert.ok(box.width > 0 && box.height > 0);
      assert.ok(box.left >= 0 && box.top >= 0 && box.right <= bounds.width && box.bottom <= bounds.height, JSON.stringify({ box, bounds }));
      assert.ok(bounds.x + box.left >= 0 && bounds.y + box.top >= 0);
      assert.ok(bounds.x + box.right <= image.width && bounds.y + box.bottom <= image.height);
      const card = bar.getBounds();
      assert.ok(card.y + card.height <= bounds.y || card.y >= bounds.y + bounds.height, "Stop remains visible");
    };
    const right = teaching.width - 1;
    const bottom = teaching.height - 1;
    // The bottom right corner is a terminal, where Rem never points. For the label's
    // placement there it then stands in for an ordinary app.
    const refused = await handle("point", { x: right, y: bottom, shape: "arrow", note: "Export" });
    assert.match(refused.result.stopped, /doesn't draw or point on a terminal/);
    const list = driver.windows;
    driver.windows = async (options) => (await list(options)).map((window) => (window.app === "Konsole" ? { ...window, app: "Notes", appInstance: "notes" } : window));
    for (const [px, py, dx, dy] of [[0, 0, 1, 1], [right, 0, -1, 1], [0, bottom, 1, -1], [right, bottom, -1, -1]]) {
      await handle("point", { x: px, y: py, shape: "arrow", note: "Export the selected layers as one image" });
      const image = await checkArrow(capture, px, py, dx, dy, 0xffffff);
      await checkLabel(image);
      save(image, `arrow-${px}-${py}`);
    }
    assert.equal(bar.getBounds().y, 12, "the bar returns to the top");
    await handle("point", { x: right - 36, y: bottom - 36, note: "W".repeat(120) });
    const circle = await until(async () => {
      const frame = await capture();
      return rgb(frame, right - 36, bottom - 70) === 0x22d3ee && frame;
    }, "a circle with a wrapped label on its left");
    await checkLabel(circle);
    assert.equal(rgb(circle, right - 36, bottom - 36), 0xffffff);
    console.log("PASS arrow pixels and labels at every corner");

    await point();
    await until(ring, "the next teaching mark");
    await sleep(7000);
    assert.ok(await ring(), "the teaching mark is still visible after seven seconds");
    await sleep(1100);
    assertClear(await capture(), x, y);

    const before = captures;
    const steps = control.status().steps;
    const stopped = click();
    await until(() => control.status().steps > steps && ring(), "the ring after the click and before Stop");
    // Stop destroys this frame. Return from executeJavaScript before it does.
    await bar.webContents.executeJavaScript("setTimeout(() => document.getElementById('stop').click(), 0)");
    const interrupted = await stopped;
    assert.equal(interrupted.result.done, 1);
    assert.match(interrupted.result.stopped, /user stopped Rem/);
    assert.equal(interrupted.image, undefined);
    await sleep(250);
    assert.equal(captures, before);
    assert.equal(control.status().active, false);
    assertClear(await capture(), x, y);
    console.log("PASS click feedback, mark-free screenshots, teaching mark observation and expiry, Stop");
    await checkPair(client, driver);
  } finally {
    control.stop();
    overlay.close();
  }
}

module.exports = { checkArrow, checkPointer };
