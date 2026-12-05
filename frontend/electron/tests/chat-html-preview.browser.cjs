// HTML pages shown in the chat render as pages, end to end on real Electron, under the
// studio's own production security policy. A report with styles and an inline picture
// draws them; its script, event handler, javascript: link, form, meta refresh, nested
// frame and every remote file it names never run or reach the network; and the links
// the user clicks reach the app (website or file) while the frame stays on the page.
// Runs on a hidden display with its own profile. Pass --shot=<file.png> to keep a
// picture of the rendered preview.
require("./background-display.cjs").runInBackgroundDisplay();
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const http = require("node:http");
const { app, BrowserWindow } = require("electron");
const { studioCsp } = require("../studio-policy.cjs");
const { waitFor } = require("./test-wait.cjs");

const LIB = path.join(__dirname, "..", "..", "src", "lib");
const profile = fs.mkdtempSync(path.join(os.tmpdir(), "raticode-chat-html-preview-test-"));
app.setPath("userData", profile);
app.disableHardwareAcceleration();
app.commandLine.appendSwitch("no-sandbox");
app.commandLine.appendSwitch("disable-dev-shm-usage");
// Only the result decides the exit code, never the window closing on its own.
app.on("window-all-closed", () => {});
const timer = setTimeout(() => finish(new Error("Chat HTML preview test timed out")), 60000);

const servers = [];
function finish(error) {
  clearTimeout(timer);
  for (const server of servers) server.close();
  try { fs.rmSync(profile, { recursive: true, force: true }); } catch { /* test-tmp removes the run folder. */ }
  if (error) console.error(error);
  else console.log("Chat HTML preview regression passed.");
  app.exit(error ? 1 : 0);
}

const listen = (handler) => new Promise((resolve) => {
  const server = http.createServer(handler);
  servers.push(server);
  server.listen(0, "127.0.0.1", () => resolve(`http://127.0.0.1:${server.address().port}`));
});

// A 1x1 PNG.
const PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==";

app.whenReady().then(async () => {
  // Anything the page sends out lands here; nothing may.
  const reached = [];
  const outside = await listen((request, response) => { reached.push(`${request.method} ${request.url}`); response.end("ok"); });

  // The studio: the production policy as a header, and the real htmlPreview.js module.
  let studio = "";
  studio = await listen((request, response) => {
    const url = new URL(request.url, studio);
    if (url.pathname.startsWith("/lib/")) {
      const file = path.join(LIB, path.basename(url.pathname));
      response.setHeader("Content-Type", "text/javascript");
      response.end(fs.readFileSync(file));
      return;
    }
    if (url.pathname === "/harness.js") {
      response.setHeader("Content-Type", "text/javascript");
      // The same frame HtmlPreview.jsx draws, made without React.
      response.end(`import { guardHtmlPreviewFrame, HTML_PREVIEW_SANDBOX, htmlPreviewDocument } from "/lib/htmlPreview.js";
window.opened = [];
window.mount = (html, filePath) => new Promise(resolve => {
  const frame = document.createElement("iframe");
  frame.sandbox = HTML_PREVIEW_SANDBOX;
  frame.referrerPolicy = "no-referrer";
  frame.style.cssText = "display:block;border:0;background:#fff;width:800px;height:520px";
  frame.addEventListener("load", () => { guardHtmlPreviewFrame(frame, { filePath, onOpen: target => window.opened.push(target) }); resolve(true); }, { once: true });
  frame.srcdoc = htmlPreviewDocument(html);
  document.body.append(frame);
  window.frame = frame;
});
document.title = "ready";`);
      return;
    }
    response.setHeader("Content-Type", "text/html");
    response.setHeader("Content-Security-Policy", studioCsp({ apiBaseUrl: "http://127.0.0.1:9", devServerUrl: "http://localhost:5173", isProduction: true }));
    response.end("<!doctype html><title>studio</title><body style=\"margin:0;background:#202024\"><script type=\"module\" src=\"/harness.js\"></script></body>");
  });

  const report = `<!doctype html>
<html><head><title>Memory report</title>
<meta http-equiv="refresh" content="1;url=${outside}/refresh">
<link rel="stylesheet" href="${outside}/style.css">
<style>body{font:16px sans-serif;margin:24px;color:#222} h1{color:rgb(27, 68, 170)} .hidden-link{display:block;margin:8px 0;padding:8px;background:#eef}</style>
</head><body onload="parent.ranScript = 'onload'">
<h1>Findings</h1>
<p>Rem keeps memories per project. <img id="inline" alt="" src="data:image/png;base64,${PNG}"></p>
<img id="remote" alt="" src="${outside}/picture.png">
<iframe src="${outside}/frame"></iframe>
<form action="${outside}/form" method="post"><input name="q" value="x"><button id="submit">Send</button></form>
<a id="web" class="hidden-link" href="${outside}/source?from=report">Source article</a>
<a id="local" class="hidden-link" href="details/part-2.html">Part 2</a>
<a id="script" class="hidden-link" href="javascript:parent.ranScript='href'">Run</a>
<script>parent.ranScript = 'script'; fetch("${outside}/fetch");</script>
</body></html>`;

  const window = new BrowserWindow({ width: 900, height: 640, show: true, webPreferences: { contextIsolation: true, sandbox: true } });
  await window.loadURL(studio);
  const contents = window.webContents;
  await waitFor(() => contents.getTitle() === "ready", "The studio harness did not load", { timeout: 10000, interval: 50 });
  await contents.executeJavaScript(`window.mount(${JSON.stringify(report)}, "/home/me/reports/memory.html")`);

  const state = () => contents.executeJavaScript(`(() => {
    const doc = window.frame.contentDocument;
    const h1 = doc.querySelector("h1");
    return {
      url: window.frame.contentWindow.location.href,
      heading: h1?.textContent,
      color: h1 ? getComputedStyle(h1).color : "",
      inline: doc.getElementById("inline")?.naturalWidth || 0,
      remote: doc.getElementById("remote")?.naturalWidth || 0,
      ran: window.ranScript ?? null,
      opened: window.opened,
    };
  })()`);
  await waitFor(async () => (await state()).inline === 1, "The inline picture never drew", { timeout: 5000, interval: 50 });
  let shown = await state();
  // The page is drawn, styled, not shown as source.
  assert.equal(shown.url, "about:srcdoc");
  assert.equal(shown.heading, "Findings");
  assert.equal(shown.color, "rgb(27, 68, 170)", "the page's own styles apply");
  assert.equal(shown.remote, 0, "a remote picture never loads");
  assert.equal(shown.ran, null, "no script or event handler in the page runs");

  // Real mouse clicks on each link, at its place on the screen.
  const click = async (id) => {
    const point = await contents.executeJavaScript(`(() => {
      const box = window.frame.getBoundingClientRect();
      const link = window.frame.contentDocument.getElementById(${JSON.stringify(id)}).getBoundingClientRect();
      return { x: Math.round(box.left + link.left + 10), y: Math.round(box.top + link.top + link.height / 2) };
    })()`);
    contents.sendInputEvent({ type: "mouseDown", x: point.x, y: point.y, button: "left", clickCount: 1 });
    contents.sendInputEvent({ type: "mouseUp", x: point.x, y: point.y, button: "left", clickCount: 1 });
    await new Promise(resolve => setTimeout(resolve, 250));
  };
  const shot = process.argv.find(arg => arg.startsWith("--shot="))?.slice("--shot=".length);
  if (shot) {
    const image = await contents.capturePage();
    fs.writeFileSync(shot, image.toPNG());
    console.log(`Saved ${shot} (${image.getSize().width}x${image.getSize().height})`);
  }
  await click("web");
  await click("local");
  await click("script");
  await click("submit");
  await waitFor(async () => (await state()).opened.length >= 2, "Link clicks never reached the app", { timeout: 5000, interval: 50 });
  // Let the page's one-second refresh come due.
  await new Promise(resolve => setTimeout(resolve, 1500));
  shown = await state();
  assert.deepEqual(shown.opened, [
    { kind: "web", url: `${outside}/source?from=report` },
    { kind: "file", path: "/home/me/reports/details/part-2.html" },
  ], "website and file links reach the app, the script link doesn't");
  assert.equal(shown.url, "about:srcdoc", "the frame stays on the page");
  assert.equal(shown.heading, "Findings");
  assert.equal(shown.ran, null, "the javascript: link didn't run");
  assert.deepEqual(reached, [], "nothing in the page reached the network");
}).then(() => finish(), finish);
