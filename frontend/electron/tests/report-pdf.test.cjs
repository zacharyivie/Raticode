// The report PDF renderer (report-pdf.cjs) without Electron: renderPdf locks its hidden
// window down (no scripts, no network, no new windows, no navigation, a throwaway session)
// and the local service started by startReportPdfService refuses anything but a single
// authorized POST of a whole HTML document. Electron is injected, so a fake records what
// the module gives it; the service tests send real HTTP requests to 127.0.0.1.
const test = require("node:test");
const assert = require("node:assert/strict");
const http = require("node:http");

const { renderPdf, startReportPdfService } = require("../report-pdf.cjs");

const PDF = Buffer.from("%PDF-1.7 fake");

// A fake { BrowserWindow, session }. loadURL and printToPDF can be replaced per test.
function fakeElectron({ loadURL = async () => {}, printToPDF = async () => PDF, clearStorageData = async () => {} } = {}) {
  const sessions = [];
  const windows = [];
  const session = {
    fromPartition(partition) {
      const isolated = {
        partition,
        permissionHandler: null,
        requestFilter: null,
        cleared: 0,
        setPermissionRequestHandler(handler) { this.permissionHandler = handler; },
        webRequest: { onBeforeRequest(handler) { isolated.requestFilter = handler; } },
        clearStorageData() { isolated.cleared += 1; return clearStorageData(); },
      };
      sessions.push(isolated);
      return isolated;
    },
  };
  class BrowserWindow {
    constructor(options) {
      this.options = options;
      this.destroyed = false;
      this.loaded = [];
      this.listeners = {};
      this.openHandler = null;
      this.printOptions = null;
      this.webContents = {
        setWindowOpenHandler: (handler) => { this.openHandler = handler; },
        on: (name, listener) => { this.listeners[name] = listener; },
        printToPDF: (printOptions) => { this.printOptions = printOptions; return printToPDF(printOptions); },
      };
      windows.push(this);
    }
    loadURL(url) { this.loaded.push(url); return loadURL(url); }
    destroy() { this.destroyed = true; }
  }
  return { electron: { BrowserWindow, session }, sessions, windows };
}

// The document a window loaded, decoded from its data: URL.
function loadedDocument(win) {
  assert.equal(win.loaded.length, 1);
  const prefix = "data:text/html;charset=utf-8,";
  assert.ok(win.loaded[0].startsWith(prefix), win.loaded[0]);
  return decodeURIComponent(win.loaded[0].slice(prefix.length));
}

const CSP = '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'; img-src data:; font-src data:; base-uri \'none\'; form-action \'none\'">';
const DOC = "<!doctype html><html><head><title>Q3</title></head><body><p>Hi</p></body></html>";

test("the window is hidden, sandboxed, isolated, script-free and uses its own throwaway session", async () => {
  const { electron, sessions, windows } = fakeElectron();
  const pdf = await renderPdf(DOC, electron);
  assert.equal(pdf, PDF);
  assert.equal(sessions.length, 1);
  assert.match(sessions[0].partition, /^report-pdf-[0-9a-f-]{36}$/, "a fresh in-memory partition, not persist:");
  assert.equal(windows.length, 1);
  const { show, webPreferences } = windows[0].options;
  assert.equal(show, false);
  assert.equal(webPreferences.session, sessions[0]);
  assert.equal(webPreferences.sandbox, true);
  assert.equal(webPreferences.contextIsolation, true);
  assert.equal(webPreferences.nodeIntegration, false);
  assert.equal(webPreferences.javascript, false);
  assert.equal(webPreferences.webSecurity, true);
  assert.equal(webPreferences.preload, undefined);
  assert.equal(windows[0].printOptions.printBackground, true);
  assert.equal(windows[0].destroyed, true, "the window is closed once the PDF is made");
  assert.equal(sessions[0].cleared, 1, "the session's storage is wiped afterwards");
});

test("each render gets a different session partition", async () => {
  const { electron, sessions } = fakeElectron();
  await renderPdf(DOC, electron);
  await renderPdf(DOC, electron);
  assert.notEqual(sessions[0].partition, sessions[1].partition);
});

test("every permission request is refused", async () => {
  const { electron, sessions } = fakeElectron();
  await renderPdf(DOC, electron);
  for (const permission of ["media", "geolocation", "notifications", "clipboard-read", "openExternal"]) {
    const answers = [];
    sessions[0].permissionHandler({}, permission, (granted) => answers.push(granted));
    assert.deepEqual(answers, [false], permission);
  }
});

test("the request filter cancels network and file URLs and lets only data: and about:blank through", async () => {
  const { electron, sessions } = fakeElectron();
  await renderPdf(DOC, electron);
  const decide = (url) => {
    const answers = [];
    sessions[0].requestFilter({ url }, (answer) => answers.push(answer));
    assert.equal(answers.length, 1, url);
    return answers[0];
  };
  for (const url of ["https://example.com/track.png", "http://127.0.0.1:8080/api", "file:///etc/passwd", "ws://127.0.0.1/", "about:srcdoc", "blob:null/1"]) {
    assert.deepEqual(decide(url), { cancel: true }, url);
  }
  for (const url of ["data:text/html;charset=utf-8,%3Chtml%3E", "data:image/png;base64,AAAA", "about:blank"]) {
    assert.deepEqual(decide(url), { cancel: false }, url);
  }
});

test("new windows are denied and navigation away is prevented", async () => {
  const { electron, windows } = fakeElectron();
  await renderPdf(DOC, electron);
  assert.deepEqual(windows[0].openHandler({ url: "https://example.com/" }), { action: "deny" });
  let prevented = 0;
  windows[0].listeners["will-navigate"]({ preventDefault: () => { prevented += 1; } }, "https://example.com/");
  assert.equal(prevented, 1);
});

test("the CSP goes right after <head>, and an existing <title> is kept", async () => {
  const { electron, windows } = fakeElectron();
  await renderPdf(DOC, electron);
  assert.equal(loadedDocument(windows[0]), `<!doctype html><html><head>${CSP}<title>Q3</title></head><body><p>Hi</p></body></html>`);
});

test("a <head> with attributes still gets the CSP right after it, and a missing <title> is added", async () => {
  const { electron, windows } = fakeElectron();
  await renderPdf('<html><HEAD lang="en"><style>p{}</style></HEAD><body>x</body></html>', electron);
  assert.equal(loadedDocument(windows[0]), `<html><HEAD lang="en">${CSP}<title>Report</title><style>p{}</style></HEAD><body>x</body></html>`);
});

test("without a <head> the CSP and title go before the content", async () => {
  const { electron, windows } = fakeElectron();
  await renderPdf("<html><body><header>Top</header></body></html>", electron);
  assert.equal(loadedDocument(windows[0]), `${CSP}<title>Report</title><html><body><header>Top</header></body></html>`, "<header> is not taken for <head>");
});

test("a failed load closes the window, wipes the session and passes the error on", async () => {
  const { electron, sessions, windows } = fakeElectron({ loadURL: async () => { throw new Error("ERR_ABORTED"); } });
  await assert.rejects(renderPdf(DOC, electron), { message: "ERR_ABORTED" });
  assert.equal(windows[0].destroyed, true);
  assert.equal(sessions[0].cleared, 1);
  assert.equal(windows[0].printOptions, null, "nothing is printed");
});

test("a failed storage wipe is logged and does not hide the rendering error", async (t) => {
  const warnings = [];
  t.mock.method(console, "warn", (message) => warnings.push(message));
  const { electron } = fakeElectron({
    printToPDF: async () => { throw new Error("print failed"); },
    clearStorageData: async () => { throw new Error("disk busy"); },
  });
  await assert.rejects(renderPdf(DOC, electron), { message: "print failed" });
  assert.deepEqual(warnings, ["Could not clear the PDF renderer's storage: disk busy"]);
});

test("a render that never finishes is rejected after 45 seconds and cleaned up", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const { electron, sessions, windows } = fakeElectron({ loadURL: () => new Promise(() => {}) });
  let settled = false;
  const rendering = renderPdf(DOC, electron);
  rendering.catch(() => {}).finally(() => { settled = true; });
  t.mock.timers.tick(44999);
  await new Promise(setImmediate);
  assert.equal(settled, false, "still waiting just before 45 s");
  t.mock.timers.tick(1);
  await assert.rejects(rendering, { message: "PDF rendering timed out." });
  assert.equal(windows[0].destroyed, true);
  assert.equal(sessions[0].cleared, 1);
});

// The service.

async function startService(t, options) {
  const fake = fakeElectron(options);
  const service = await startReportPdfService(fake.electron);
  t.after(() => new Promise((resolve) => service.server.close(resolve)));
  const url = new URL(service.env.RATICODE_REPORT_PDF_URL);
  assert.equal(url.hostname, "127.0.0.1");
  assert.match(service.env.RATICODE_REPORT_PDF_TOKEN, /^[0-9a-f]{64}$/);
  const send = ({ method = "POST", path = url.pathname, token = service.env.RATICODE_REPORT_PDF_TOKEN, headers = {}, body = DOC } = {}) =>
    new Promise((resolve, reject) => {
      const request = http.request({ host: url.hostname, port: url.port, method, path, agent: false,
        headers: { ...(token === null ? {} : { authorization: `Bearer ${token}` }), ...headers } }, (response) => {
        const chunks = [];
        response.on("data", (chunk) => chunks.push(chunk));
        response.on("end", () => resolve({ status: response.statusCode, headers: response.headers, body: Buffer.concat(chunks) }));
        response.on("error", reject);
      });
      request.on("error", reject);
      request.end(body);
    });
  return { ...fake, service, send };
}

test("the service refuses an Origin header, GET, a wrong or missing token and a wrong path with 403", async (t) => {
  const { send, windows } = await startService(t);
  const refused = [
    ["a browser page (Origin header)", { headers: { origin: "http://127.0.0.1:5173" } }],
    ["an opaque Origin", { headers: { origin: "null" } }],
    ["GET", { method: "GET", body: undefined }],
    ["PUT", { method: "PUT" }],
    ["a wrong token", { token: "0".repeat(64) }],
    ["no token", { token: null }],
    ["a wrong path", { path: "/pdf/" }],
    ["a query string", { path: "/pdf?x=1" }],
  ];
  for (const [what, request] of refused) {
    const response = await send(request);
    assert.equal(response.status, 403, what);
    assert.equal(response.body.toString(), "Forbidden", what);
  }
  assert.equal(windows.length, 0, "no renderer is opened for a refused request");
});

test("a body over 2 MB gets 400 without rendering", async (t) => {
  const { send, windows } = await startService(t);
  const filler = "a".repeat(2 * 1024 * 1024);
  const response = await send({ body: `<html><body>${filler}</body></html>` });
  assert.equal(response.status, 400);
  assert.equal(response.body.toString(), "Report HTML exceeds 2 MB.");
  assert.equal(windows.length, 0);
});

test("a body without <html> gets 400 without rendering", async (t) => {
  const { send, windows } = await startService(t);
  for (const body of ["<body><p>Just a fragment</p></body>", "<htmlx>", ""]) {
    const response = await send({ body });
    assert.equal(response.status, 400, JSON.stringify(body));
    assert.equal(response.body.toString(), "Supply a complete HTML document.");
  }
  assert.equal(windows.length, 0);
});

test("a second request while a render is pending gets 503, and a later one succeeds", async (t) => {
  let started;
  const loading = new Promise((resolve) => { started = resolve; });
  let finishLoad;
  const gates = [new Promise((resolve) => { finishLoad = resolve; })];
  const { send } = await startService(t, { loadURL: () => { started(); return gates.shift() || Promise.resolve(); } });
  const first = send();
  await loading;
  const busy = await send();
  assert.equal(busy.status, 503);
  assert.equal(busy.body.toString(), "Another PDF is rendering. Retry shortly.");
  finishLoad();
  assert.equal((await first).status, 200);
  const later = await send();
  assert.equal(later.status, 200);
  assert.deepEqual(later.body, PDF);
});

test("a rendering failure gets 500 with its message and frees the service", async (t) => {
  const warnings = [];
  t.mock.method(console, "warn", (message) => warnings.push(message));
  let fail = true;
  const { send } = await startService(t, { loadURL: async () => { if (fail) throw new Error("Renderer crashed."); } });
  const failed = await send();
  assert.equal(failed.status, 500);
  assert.equal(failed.body.toString(), "Renderer crashed.");
  assert.deepEqual(warnings, ["Report PDF rendering failed: Renderer crashed."]);
  fail = false;
  assert.equal((await send()).status, 200, "the next request is not stuck behind the failed one");
});

test("a good request gets 200 with the PDF as application/pdf", async (t) => {
  const { send, windows } = await startService(t);
  const response = await send();
  assert.equal(response.status, 200);
  assert.equal(response.headers["content-type"], "application/pdf");
  assert.deepEqual(response.body, PDF);
  assert.equal(windows.length, 1);
  assert.ok(loadedDocument(windows[0]).includes("<p>Hi</p>"), "the posted HTML is what gets rendered");
});
