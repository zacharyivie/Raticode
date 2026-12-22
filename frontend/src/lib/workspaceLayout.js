// Layout choices shared by Settings, the editor and the bottom panel.

// The editor tab that holds every terminal when terminals open beside files.
export const TERMINAL_TAB_PATH = "raticode-terminal:workspace";
// detail: { newTerminal?: boolean, background?: boolean, folder?: string, project?: string }
export const OPEN_TERMINAL_TAB_EVENT = "gofer:open-terminal-tab";
// Asks for a new terminal wherever Settings › Layout › Terminal location puts terminals.
// detail: { folder?: string, project?: string }. The shell starts in folder, and the tab
// joins project's group; without them, both are the terminal's project.
export const NEW_TERMINAL_EVENT = "gofer:new-terminal";

export function openNewTerminal(detail = {}) {
  window.dispatchEvent(new CustomEvent(NEW_TERMINAL_EVENT, { detail }));
}

// One new-terminal request as TerminalWorkspace takes it: the folder its shell starts in
// and the project whose group it joins, each left out for the workspace's project.
export function newTerminalRequest(detail = {}) {
  const request = {};
  for (const key of ["folder", "project"]) {
    const value = typeof detail?.[key] === "string" ? detail[key].trim() : "";
    if (value) request[key] = value;
  }
  return request;
}

export function isTerminalTabPath(path) {
  return path === TERMINAL_TAB_PATH;
}

export function terminalInEditor(settings) {
  return settings?.layout?.terminalLocation === "editor";
}

export function openTerminalTab(detail = {}) {
  window.dispatchEvent(new CustomEvent(OPEN_TERMINAL_TAB_EVENT, { detail }));
}

// The bottom panel's first state. A terminal that lives in the editor opens
// there instead, so the panel stays collapsed.
export function bottomPanelStartState(layout = {}) {
  const tab = layout.bottomPanelAtStartup;
  if (!tab || tab === "collapsed" || (tab === "terminal" && layout.terminalLocation === "editor")) {
    return { collapsed: true, tab: "timeline", explicit: false };
  }
  return { collapsed: false, tab, explicit: true };
}
