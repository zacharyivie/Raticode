/* global document, window, ResizeObserver */
const { ipcRenderer, contextBridge } = require("electron");

// The local page gets only terminal I/O. Run stays in this isolated world.
contextBridge.exposeInMainWorld("connectTaskTerminal", (start, write) => {
  ipcRenderer.once("task-command:start", () => {
    start(text => ipcRenderer.send("task-command:input", text));
    ipcRenderer.on("task-command:output", (_event, data) => write(data));
  });
});

ipcRenderer.once("task-command:show", (_event, { command, file }) => {
  const code = document.querySelector("code");
  const program = document.querySelector("#program span");
  const run = document.querySelector("#run");
  const status = document.querySelector("#status");
  const cancel = document.querySelector("#cancel");
  cancel.onclick = () => window.close();
  code.textContent = command;
  program.textContent = file;
  const shows = (element, text) => {
    const rect = element.getBoundingClientRect();
    return element.checkVisibility({ opacityProperty: true, visibilityProperty: true }) &&
      element.childNodes.length === 1 && element.firstChild.nodeType === 3 &&
      element.textContent === text && element.innerText === text &&
      rect.width > 0 && rect.height > 0 && rect.top >= 0 && rect.left >= 0 &&
      rect.right <= window.innerWidth && rect.bottom <= window.innerHeight;
  };
  const visible = () => shows(code, command) && shows(program, file) &&
    code.scrollWidth <= code.clientWidth && code.scrollHeight <= code.clientHeight;
  const check = () => {
    run.disabled = !visible();
    status.textContent = run.disabled ? "The complete command must fit in this window." : "";
  };
  const observer = new ResizeObserver(check);
  observer.observe(code);
  observer.observe(document.body);
  check();
  run.addEventListener("click", event => {
    if (!event.isTrusted || event.detail !== 1 || !visible() || run.disabled) return;
    observer.disconnect();
    run.disabled = true;
    run.hidden = true;
    cancel.textContent = "Close";
    status.textContent = "Starting…";
    ipcRenderer.send("task-command:run");
  });
  ipcRenderer.on("task-command:start", () => { status.textContent = "Running"; });
  ipcRenderer.on("task-command:status", (_event, text) => { status.textContent = text; });
});
