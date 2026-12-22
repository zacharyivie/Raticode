import React from "react";
import { createRoot } from "react-dom/client";
import { Terminal } from "@xterm/xterm";
import TerminalWorkspace from "../src/components/TerminalWorkspace.jsx";
import { DEFAULT_APP_SETTINGS } from "../src/lib/settings.js";
import { TERMINAL_OPEN_FILE_EVENT } from "../src/lib/terminalLinks.js";
import "../src/styles/index.css";

// The real terminal pane, xterm and its addons, with stand-ins for the desktop's shell
// bridge and file checks. Keep each terminal so a test can read what xterm did.
window.terminals = [];
const open = Terminal.prototype.open;
Terminal.prototype.open = function openAndRecord(element) {
  window.terminals.push(this);
  return open.call(this, element);
};

let sendData = null;
let sendExit = null;
window.shellInput = [];
// What each create was asked for, the session it gave, and the errors the next creates
// throw instead (window.createErrors.push("message")).
window.createCalls = [];
window.createErrors = [];
window.closedSessions = [];
window.sessionId = "";
// The program each session runs, as the main process's busy query reports it:
// window.busyPrograms[sessionId] = "node". A session missing here sits at its prompt.
window.busyPrograms = {};
window.goferTerminal = {
  busy: async () => Object.entries(window.busyPrograms).map(([id, program]) => ({ id, program })),
  close: async (id) => { window.closedSessions.push(id); },
  create: async (options) => {
    window.createCalls.push(options);
    const error = window.createErrors.shift();
    if (error) throw new Error(`Error invoking remote method 'gofer:terminal-create': Error: ${error}`);
    window.sessionId = window.createCalls.length === 1 ? "fixture-session" : `fixture-session-${window.createCalls.length}`;
    return { cwd: options.cwd, id: window.sessionId, shell: "bash" };
  },
  onData(listener) {
    sendData = listener;
    return () => { sendData = null; };
  },
  onExit(listener) {
    sendExit = listener;
    return () => { sendExit = null; };
  },
  onOpenEditor: () => () => {},
  resize: async () => {},
  write: async (_id, data) => { window.shellInput.push(data); },
};
// Prints text in the terminal as if the shell wrote it, resolving once xterm parsed it.
window.printInTerminal = (data) => new Promise((resolve) => {
  const terminal = window.terminals.at(-1);
  const parsed = terminal.onWriteParsed(() => { parsed.dispose(); resolve(true); });
  sendData({ data, id: window.sessionId });
});
// Ends the shell as if it exited with exitCode.
window.exitShell = (exitCode) => sendExit({ exitCode, id: window.sessionId, signal: 0 });
// Settings › Terminal, as the app opens it.
window.terminalSettingsRequests = 0;
window.addEventListener("raticode:open-terminal-settings", () => { window.terminalSettingsRequests += 1; });
window.sessionReady = () => Boolean(sendData && window.terminals.length);
// Terminal links: the one file that exists, and what Ctrl+click opened.
const existingFiles = new Set(["/fixture/src/a.py"]);
window.goferDesktop = { workspace: { missingRecentFiles: async (paths) => paths.filter((item) => !existingFiles.has(item)) } };
window.openedUrls = [];
window.open = (url) => { window.openedUrls.push(url); return null; };
window.openedFiles = [];
window.addEventListener(TERMINAL_OPEN_FILE_EVENT, (event) => window.openedFiles.push(event.detail));
// Project search listens on the window for Ctrl+Shift+F; the terminal must keep it.
window.keysReachingWindow = [];
window.addEventListener("keydown", (event) => window.keysReachingWindow.push(event.key));
window.keysPressed = [];
window.addEventListener("keydown", (event) => window.keysPressed.push(event.key), true);

// window.remountTerminals() unmounts the terminal pane and mounts a new one, as a
// Terminal location switch does.
function Workspace() {
  const [mount, setMount] = React.useState(0);
  window.remountTerminals = () => setMount((value) => value + 1);
  return <TerminalWorkspace key={mount} active projectRoot="/fixture" settings={DEFAULT_APP_SETTINGS} theme="light" />;
}

createRoot(document.getElementById("root")).render(
  <div style={{ height: 420, position: "relative", width: 900 }}>
    <Workspace />
  </div>,
);
