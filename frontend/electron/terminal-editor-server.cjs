// The local socket a terminal's Git editor (terminal-editor.cjs, run as GIT_EDITOR)
// talks to. The editor sends one JSON line naming its terminal, that terminal's token
// and the file git wants edited. A good request opens the file in Raticode's editor
// (gofer:terminal-open-editor) and stays open until the user finishes it, the terminal
// closes or Raticode quits; every request gets one JSON line back.
//
// A client can go away at any moment: git killed with Ctrl+C, a reset, a broken pipe.
// Each socket has an error listener, so that is logged and never reaches Electron's
// error dialog as an uncaught exception, and after the first answer nothing more the
// client sends is read.
const crypto = require("node:crypto");
const fs = require("node:fs");
const net = require("node:net");
const path = require("node:path");

const MAX_REQUEST_BYTES = 16 * 1024;
const MAX_TARGET_BYTES = 2 * 1024 * 1024;

/**
 * terminalSession(id) returns { id, editorToken, ownerId } for a running terminal.
 * ownerContents() returns the window's webContents. pathHandle(path) returns
 * { path, grantId } for a file the renderer may open. tempDir is the folder for the
 * socket file outside Windows. log(level, message) writes to the app log.
 * endpoint replaces the socket address, for tests: a path, or { host, port }.
 */
function createTerminalEditorServer({
  terminalSession,
  ownerContents,
  pathHandle,
  tempDir,
  log = () => {},
  platform = process.platform,
  endpoint: endpointOverride,
}) {
  const requests = new Map();
  let server;
  let endpoint = "";

  function start() {
    if (server) return Promise.resolve();
    const address = endpointOverride ?? (platform === "win32"
      ? `\\\\.\\pipe\\raticode-editor-${process.pid}-${crypto.randomUUID()}`
      : path.join(tempDir, `raticode-editor-${process.pid}-${crypto.randomUUID()}.sock`));
    endpoint = typeof address === "string" ? address : "";
    const listening = net.createServer(handleConnection);
    server = listening;
    return new Promise((resolve, reject) => {
      const failed = (error) => {
        // A later start() tries again.
        if (server === listening) server = undefined;
        endpoint = "";
        reject(error);
      };
      listening.once("error", failed);
      listening.listen(address, () => {
        listening.off("error", failed);
        resolve();
      });
    });
  }

  function handleConnection(socket) {
    socket.setEncoding("utf8");
    let requestText = "";
    let reading = true;
    const stopReading = () => {
      reading = false;
      socket.off("data", onData);
      // Anything more the client sends is dropped, not kept.
      socket.resume();
    };
    const refuse = (error) => {
      if (reading) stopReading();
      answer(socket, { error, ok: false });
    };
    socket.on("error", (error) => {
      log("info", `A Git editor connection ended early: ${error.code || error.message}`);
      finishSocketRequests(socket);
    });
    // A client that leaves while its file is open (git killed with Ctrl+C) has no one
    // left to answer.
    socket.on("close", () => finishSocketRequests(socket));

    async function onData(chunk) {
      requestText += chunk;
      if (requestText.length > MAX_REQUEST_BYTES) {
        refuse("Git editor request was too large.");
        return;
      }
      const newline = requestText.indexOf("\n");
      if (newline < 0) return;
      stopReading();
      try {
        const payload = JSON.parse(requestText.slice(0, newline));
        const session = terminalSession(payload.terminalId);
        if (!session || payload.token !== session.editorToken) {
          refuse("Git editor request was rejected.");
          return;
        }
        const targetPath = path.resolve(String(payload.targetPath || ""));
        const stat = await fs.promises.stat(targetPath);
        if (!stat.isFile() || stat.size > MAX_TARGET_BYTES) {
          refuse("Git editor target is not an editable text file.");
          return;
        }
        const content = await fs.promises.readFile(targetPath);
        if (content.includes(0)) {
          refuse("Git editor target is not a text file.");
          return;
        }
        // The client left while the file was read.
        if (socket.destroyed) return;
        const handle = pathHandle(targetPath);
        const request = {
          id: crypto.randomUUID(),
          ownerId: session.ownerId,
          socket,
          targetPath: handle.path,
          terminalId: session.id,
        };
        requests.set(request.id, request);
        const owner = ownerContents();
        if (!owner || owner.isDestroyed() || owner.id !== session.ownerId) {
          finish(request, { error: "Raticode's editor is unavailable.", ok: false });
          return;
        }
        owner.send("gofer:terminal-open-editor", { path: handle.path, requestId: request.id });
      } catch (error) {
        refuse(error instanceof Error ? error.message : String(error));
      }
    }
    socket.on("data", onData);
  }

  function answer(socket, response) {
    if (socket.destroyed || !socket.writable) {
      socket.destroy();
      return;
    }
    socket.end(`${JSON.stringify(response)}\n`);
  }

  function finish(request, response) {
    if (!request || !requests.delete(request.id)) return;
    answer(request.socket, response);
  }

  function finishSocketRequests(socket) {
    for (const request of [...requests.values()]) {
      if (request.socket === socket) finish(request, { error: "The Git editor connection closed.", ok: false });
    }
  }

  // Finishes the user's edit. False when there is no such request for that window.
  function complete(requestId, ownerId) {
    const request = typeof requestId === "string" ? requests.get(requestId) : null;
    if (!request || request.ownerId !== ownerId) return false;
    finish(request, { ok: true });
    return true;
  }

  function cancel(terminalId, error) {
    for (const request of [...requests.values()]) {
      if (request.terminalId === terminalId) finish(request, { error, ok: false });
    }
  }

  function close() {
    for (const request of [...requests.values()]) {
      finish(request, { error: "Raticode was closed.", ok: false });
    }
    server?.close();
    server = undefined;
    if (platform !== "win32" && endpoint && !endpoint.startsWith("\0")) {
      try { fs.unlinkSync(endpoint); } catch {
        // The operating system may already have removed the socket.
      }
    }
    endpoint = "";
  }

  return {
    start,
    complete,
    cancel,
    close,
    get endpoint() { return endpoint; },
    address: () => server?.address() ?? null,
  };
}

module.exports = { createTerminalEditorServer, MAX_REQUEST_BYTES, MAX_TARGET_BYTES };
