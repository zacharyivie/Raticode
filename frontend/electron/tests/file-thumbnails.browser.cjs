// Thumbnails for paired phones on real Electron: a picture, an SVG, a video, text, an HTML
// page and a PDF page are drawn at the asked size with what the file shows. The HTML
// page's script, its remote picture and the SVG's script never run or reach the network,
// and no window is ever shown. Runs on a hidden display with its own profile.
// Pass --shots=<folder> to keep the pictures.
require("./background-display.cjs").runInBackgroundDisplay();
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const http = require("node:http");
const { app, BrowserWindow, nativeImage, protocol, session } = require("electron");
const { startThumbnailService } = require("../file-thumbnails.cjs");

protocol.registerSchemesAsPrivileged([{ scheme: "raticode-media", privileges: { standard: true, secure: true, stream: true } }]);
const profile = fs.mkdtempSync(path.join(os.tmpdir(), "raticode-thumbnails-test-"));
app.setPath("userData", profile);
app.disableHardwareAcceleration();
app.commandLine.appendSwitch("no-sandbox");
app.commandLine.appendSwitch("disable-dev-shm-usage");
app.on("window-all-closed", () => {});
const shots = process.argv.find((arg) => arg.startsWith("--shots="))?.slice(8);
const VIDEO = path.join(__dirname, "../../../mobile/android/app/src/androidTest/assets/rem-sample.mp4");
// One 400x300 page with a blue bar across its top.
const PDF = () => {
  const stream = "0 0 1 rg 0 200 400 100 re f";
  const objects = ["<</Type/Catalog/Pages 2 0 R>>", "<</Type/Pages/Kids[3 0 R]/Count 1>>",
    "<</Type/Page/Parent 2 0 R/MediaBox[0 0 400 300]/Contents 4 0 R/Resources<<>>>>", `<</Length ${stream.length}>>stream\n${stream}\nendstream`];
  let text = "%PDF-1.4\n";
  const offsets = objects.map((body, index) => { const at = text.length; text += `${index + 1} 0 obj${body}endobj\n`; return at; });
  const xref = text.length;
  return Buffer.from(`${text}xref\n0 5\n0000000000 65535 f \n${offsets.map((at) => `${String(at).padStart(10, "0")} 00000 n \n`).join("")}trailer<</Size 5/Root 1 0 R>>\nstartxref\n${xref}\n%%EOF`);
};

let outside;
const timer = setTimeout(() => finish(new Error("Thumbnail test timed out")), 60000);
function finish(error) {
  clearTimeout(timer);
  outside?.close();
  try { fs.rmSync(profile, { recursive: true, force: true }); } catch { /* test-tmp removes the run folder. */ }
  if (error) console.error(error); else console.log("File thumbnail regression passed.");
  app.exit(error ? 1 : 0);
}

app.whenReady().then(async () => {
  const reached = [];
  outside = http.createServer((request, response) => { reached.push(request.url); response.end("ok"); });
  await new Promise((resolve) => { outside.listen(0, "127.0.0.1", resolve); });
  const away = `http://127.0.0.1:${outside.address().port}`;
  let shown = 0;
  app.on("browser-window-created", (_event, win) => win.on("show", () => { shown += 1; }));
  const service = await startThumbnailService({ BrowserWindow, session });

  const write = (name, data) => {
    const target = path.join(profile, name);
    fs.writeFileSync(target, data);
    const { dev, ino } = fs.lstatSync(target, { bigint: true });
    return { path: target, dev: String(dev), ino: String(ino) };
  };
  const draw = async (name, request) => {
    const answer = await fetch(service.env.GOFER_THUMBNAIL_URL, { method: "POST", headers: { Authorization: `Bearer ${service.env.GOFER_THUMBNAIL_TOKEN}` }, body: JSON.stringify({ side: 480, ...request }) });
    const data = Buffer.from(await answer.arrayBuffer());
    assert.equal(answer.status, 200, `${name}: ${data}`);
    const head = JSON.parse(answer.headers.get("x-thumbnail"));
    if (shots) fs.writeFileSync(path.join(shots, `thumbnail-${name}.${head.mime.split("/")[1]}`), data);
    return { ...head, data };
  };
  // Reads a drawn picture back in a page, as [red, green, blue] at a place from 0 to 1.
  const reader = new BrowserWindow({ show: false, webPreferences: { offscreen: true } });
  await reader.loadURL("data:text/html,<title>Reader</title>");
  const pixel = ({ mime, data }, x, y) => reader.webContents.executeJavaScript(`(async () => {
    const image = new Image(); image.src = ${JSON.stringify(`data:${mime};base64,${data.toString("base64")}`)}; await image.decode();
    const canvas = document.createElement("canvas"); canvas.width = image.width; canvas.height = image.height;
    const context = canvas.getContext("2d"); context.drawImage(image, 0, 0);
    return [...context.getImageData(Math.floor(image.width * ${x}), Math.floor(image.height * ${y}), 1, 1).data].slice(0, 3);
  })()`);
  const near = (found, wanted, what) => assert.ok(found.every((value, index) => Math.abs(value - wanted[index]) < 40), `${what}: ${found} is not near ${wanted}`);

  const red = Buffer.alloc(1200 * 900 * 4);
  for (let at = 0; at < red.length; at += 4) red.set([0, 0, 255, 255], at);
  const photo = write("photo.png", nativeImage.createFromBitmap(red, { width: 1200, height: 900 }).toPNG());
  const [picture, large, drawing, page, video, text, pdf] = await Promise.all([
    draw("photo", { kind: "image", ...photo }),
    draw("photo-large", { kind: "image", ...photo, side: 2048 }),
    draw("drawing", { kind: "image", ...write("drawing.svg", `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 100"><script>fetch("${away}/svg")</script><image href="${away}/svg.png" width="9" height="9"/><rect width="200" height="100" fill="#0a0"/></svg>`) }),
    draw("page", { kind: "html", ...write("page.html", `<!doctype html><style>body{margin:0;background:#00a}</style><body><img src="${away}/remote.png"><iframe src="${away}/frame"></iframe><script>document.body.style.background="#f00";fetch("${away}/script")</script></body>`) }),
    draw("video", { kind: "video", ...(({ dev, ino }) => ({ path: VIDEO, dev: String(dev), ino: String(ino) }))(fs.lstatSync(VIDEO, { bigint: true })) }),
    draw("text", { kind: "text", text: "# Notes\n\nfirst line\n".repeat(20) }),
    draw("pdf", { kind: "pdf", data: PDF().toString("base64"), width: 400, height: 300 }),
  ]);
  assert.deepEqual([picture.width, picture.height], [480, 360]);
  near(await pixel(picture, 0.5, 0.5), [255, 0, 0], "photo");
  assert.deepEqual([large.width, large.height], [1200, 900], "a picture is never enlarged");
  near(await pixel(drawing, 0.5, 0.9), [0, 170, 0], "SVG");
  assert.deepEqual([page.width, page.height], [360, 480]);
  near(await pixel(page, 0.9, 0.9), [0, 0, 170], "HTML with its script off");
  assert.ok(video.duration_ms > 0 && Math.max(video.width, video.height) <= 480, "video");
  assert.deepEqual([text.width, text.height], [480, 360]);
  assert.ok(Math.abs(pdf.width / pdf.height - 4 / 3) < 0.02, `PDF shape ${pdf.width}x${pdf.height}`);
  near(await pixel(pdf, 0.5, 0.15), [0, 0, 255], "PDF bar");
  near(await pixel(pdf, 0.5, 0.8), [255, 255, 255], "PDF paper");
  assert.deepEqual(reached, [], "no file reached the network");
  assert.equal(shown, 0, "no window was shown");
  service.close();
  finish();
}).catch(finish);
