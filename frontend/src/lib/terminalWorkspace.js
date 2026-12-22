import { pathKey, pathWithin } from "./workspacePaths.js";
import { matchesCommand } from "./settings.js";
import { andList } from "./listText.js";
export function projectFolderName(projectRoot) {
  const normalized = String(projectRoot ?? "").replaceAll("\\", "/").replace(/\/+$/, "");
  return normalized.split("/").filter(Boolean).at(-1) || normalized || "Unregistered";
}

export function terminalDirectoryFromOsc(data) {
  const prefix = "P;Cwd=";
  if (typeof data !== "string" || !data.startsWith(prefix)) return "";
  const currentDirectory = data.slice(prefix.length);
  const containsControlCharacter = [...currentDirectory]
    .some((character) => character.charCodeAt(0) < 32);
  return currentDirectory && !containsControlCharacter ? currentDirectory : "";
}

export function terminalProjectGroupId(projectPath) {
  return `project:${pathKey(projectPath) || "Unregistered"}`;
}

export function terminalGroupName(number) {
  return `Group ${number}`;
}

function terminalGroupId(id) {
  return id?.startsWith("project:") ? terminalProjectGroupId(id.slice(8)) : id;
}

export function terminalTabGroupId(tab) {
  const projectPath = tab?.projectPath ?? tab?.cwd ?? "";
  return terminalGroupId(tab?.groupId) || terminalProjectGroupId(projectPath);
}

export function moveTerminalTabToGroup(tabs = [], key, groupId) {
  let changed = false;
  const next = (tabs ?? []).map((tab) => {
    if (tab.key !== key || terminalTabGroupId(tab) === terminalGroupId(groupId)) return tab;
    changed = true;
    return { ...tab, groupId };
  });
  return changed ? next : tabs;
}

export function terminalTabsAfterDeletingGroup(tabs = [], groupId) {
  return (tabs ?? []).filter((tab) => terminalTabGroupId(tab) !== terminalGroupId(groupId));
}

export function upsertTerminalGroupDefinition(groups = [], definition) {
  const index = groups.findIndex((group) => terminalGroupId(group.id) === terminalGroupId(definition.id));
  if (index < 0) return [...groups, definition];
  return groups.map((group) => (terminalGroupId(group.id) === terminalGroupId(definition.id) ? { ...group, ...definition } : group));
}

export function groupTerminalTabsByProject(tabs = [], definitions = []) {
  const groups = new Map();
  const definitionsById = new Map((definitions ?? []).map((group) => [terminalGroupId(group.id), group]));
  for (const definition of definitions ?? []) {
    if (!definition.keepEmpty) continue;
    groups.set(terminalGroupId(definition.id), {
      id: terminalGroupId(definition.id),
      items: [],
      name: definition.name,
      projectPath: definition.projectPath ?? "",
    });
  }
  for (const tab of tabs ?? []) {
    const projectPath = tab.projectPath ?? tab.cwd ?? "";
    const id = terminalTabGroupId(tab);
    const definition = definitionsById.get(id);
    if (!groups.has(id)) {
      groups.set(id, {
        id,
        items: [],
        name: definition?.name || projectFolderName(projectPath),
        projectPath: definition?.projectPath ?? projectPath,
      });
    }
    groups.get(id).items.push(tab);
  }
  return [...groups.values()].sort((left, right) => (
    left.name.localeCompare(right.name) || left.projectPath.localeCompare(right.projectPath)
  ));
}

export function shouldCreateInitialTerminal(active, tabCount, alreadyCreated) {
  return active && tabCount === 0 && !alreadyCreated;
}

export function terminalClipboardShortcutAction(event) {
  if (
    event.type !== "keydown"
    || !event.ctrlKey
    || !event.shiftKey
    || event.metaKey
    || event.altKey
  ) {
    return null;
  }
  const key = event.key.toLowerCase();
  if (key === "c") return "copy";
  if (key === "v") return "paste";
  return null;
}

export async function copyTerminalSelection(
  terminal,
  clipboard = globalThis.navigator?.clipboard,
) {
  const selection = terminal.getSelection();
  if (!selection || typeof clipboard?.writeText !== "function") return false;
  await clipboard.writeText(selection);
  return true;
}

export function handleTerminalClipboardShortcut(event, terminal) {
  const action = terminalClipboardShortcutAction(event);
  if (action === "copy") {
    void copyTerminalSelection(terminal).catch(() => {});
    return false;
  }
  if (action === "paste") {
    // Returning false skips xterm's keydown handling while preserving the browser paste event.
    return false;
  }
  return null;
}

export function terminalWordEraseInput(event) {
  if (
    event.type !== "keydown"
    || !event.ctrlKey
    || event.metaKey
    || event.altKey
    || event.shiftKey
    || event.key !== "Backspace"
  ) {
    return null;
  }
  return "\x17";
}

export function bottomPanelTabForShortcut(activeTab, hasExplicitPanelSelection) {
  return hasExplicitPanelSelection ? activeTab : "terminal";
}

export function createDisposableTerminalSession(bridge, options, callbacks = {}) {
  let disposed = false;
  let sessionId = "";

  const closeSilently = (id) => Promise.resolve()
    .then(() => bridge.close(id))
    .catch(() => {});

  const settled = Promise.resolve().then(() => (
    disposed ? null : bridge.create(options)
  )).then(async (session) => {
    if (!session) return null;
    if (disposed) {
      await closeSilently(session.id);
      return null;
    }
    sessionId = session.id;
    callbacks.onReady?.(session);
    return session;
  }).catch((error) => {
    if (!disposed) callbacks.onError?.(error);
    return null;
  });

  return {
    dispose() {
      disposed = true;
      const activeSessionId = sessionId;
      sessionId = "";
      if (activeSessionId) void closeSilently(activeSessionId);
    },
    settled,
  };
}

export function terminalWorkspaceShortcutAction(event, options = {}) {
  if (!options.active || options.renaming || event.repeat) return null;
  if (matchesCommand(event, options.settings, "terminal.new")) return "new";
  if (matchesCommand(event, options.settings, "terminal.close") && options.activeKey) return "close";
  if (matchesCommand(event, options.settings, "terminal.find") && options.activeKey) return "find";
  return null;
}

// What the find bar says about the addon's last search. The addon stops counting at its
// highlight limit, so a full count may be higher.
export function terminalFindCountText(results, term, limit = TERMINAL_FIND_HIGHLIGHT_LIMIT) {
  if (!term || !results) return "";
  const { resultCount, resultIndex } = results;
  if (!resultCount) return "No results";
  const total = resultCount >= limit ? `${limit}+` : String(resultCount);
  return resultIndex >= 0 ? `${resultIndex + 1} of ${total}` : `${total} found`;
}

export const TERMINAL_FIND_HIGHLIGHT_LIMIT = 1000;

// A single-line selection is what someone usually wants to find; more than one line isn't.
export function terminalFindInitialTerm(selection) {
  const text = String(selection ?? "");
  return text.trim() && !/[\r\n]/.test(text) ? text : "";
}

// The line a terminal prints when its shell ends.
export function terminalExitLine(exitCode) {
  return `Process exited with code ${exitCode ?? 0}. Press Enter to start a new shell.`;
}

// Where a new shell in the same tab starts: the last folder the shell reported while
// it's inside the tab's project, otherwise the project folder.
export function terminalRestartFolder(lastFolder, projectFolder) {
  return lastFolder && projectFolder && pathWithin(lastFolder, projectFolder) ? lastFolder : projectFolder;
}

// The dim rule between an ended shell's output and the next one's, or at the top of a
// terminal that came back after a restart, a reload or a Terminal location switch.
export function terminalRestartSeparator(columns, folder, { restored = false } = {}) {
  const label = `── ${restored ? "Restored · new shell" : "New shell"} in ${projectFolderName(folder)} `;
  return label + "─".repeat(Math.max(4, (Number(columns) || 80) - 1 - label.length));
}

// The terminal tabs as last arranged, so they come back after a restart, a window reload
// or a Terminal location switch. Each tab keeps a name the user gave it, its number,
// group, project and last folder; groups keep their names and order. Terminal output is
// never saved: scrollback can hold secrets a command printed.
const TERMINAL_TABS_STORAGE_KEY = "raticode.terminalTabs.v1";
const SAVED_TERMINALS_LIMIT = 50;
const SAVED_NAME_LIMIT = 200;
const SAVED_PATH_LIMIT = 4096;

function savedText(value, limit) {
  return typeof value === "string" ? value.slice(0, limit) : "";
}

function savedNumber(value) {
  return Number.isSafeInteger(value) && value > 0 ? value : 0;
}

function savedGroup(group) {
  const id = savedText(group?.id, SAVED_NAME_LIMIT);
  const name = savedText(group?.name, SAVED_NAME_LIMIT).trim();
  if (!id || !name) return null;
  return { id, keepEmpty: group.keepEmpty === true, name, projectPath: savedText(group.projectPath, SAVED_PATH_LIMIT) };
}

// One saved tab, or null without a number. Only these fields are kept.
function savedTab({ folder, groupId, name, number, projectPath } = {}) {
  const saved = {
    folder: savedText(folder, SAVED_PATH_LIMIT),
    groupId: savedText(groupId, SAVED_NAME_LIMIT),
    number: savedNumber(number),
    projectPath: savedText(projectPath, SAVED_PATH_LIMIT),
  };
  const kept = savedText(name, SAVED_NAME_LIMIT).trim();
  if (kept) saved.name = kept;
  return saved.number ? saved : null;
}

function savedLayout(tabs, groups, activeIndex) {
  return {
    activeIndex: activeIndex >= 0 && activeIndex < tabs.length ? activeIndex : 0,
    groups: groups.slice(0, SAVED_TERMINALS_LIMIT).map(savedGroup).filter(Boolean),
    tabs,
    version: 1,
  };
}

// What gets saved from the workspace's tabs, group definitions and active tab. A tab's
// name is saved only when the user gave it one; otherwise it takes the shell's name again.
export function savedTerminalLayout(tabs = [], groups = [], activeKey = null) {
  const kept = (tabs ?? []).filter((tab) => savedNumber(tab?.number)).slice(0, SAVED_TERMINALS_LIMIT);
  const saved = kept.map((tab) => savedTab({
    folder: tab.currentDirectory,
    groupId: tab.groupId,
    name: tab.customName ? tab.label : "",
    number: tab.number,
    projectPath: tab.projectPath,
  }));
  return savedLayout(saved, groups ?? [], kept.findIndex((tab) => tab.key === activeKey));
}

// Saves the layout unless it's the same as last time, and returns what it saved, to pass
// back next time. A layout with no tabs or groups clears the saved one.
export function saveTerminalLayout(layout, previous = "", storage = globalThis.window?.localStorage) {
  const empty = !layout.tabs.length && !layout.groups.length;
  const text = empty ? "" : JSON.stringify(layout);
  if (text === previous) return previous;
  try {
    if (text) storage?.setItem(TERMINAL_TABS_STORAGE_KEY, text);
    else storage?.removeItem(TERMINAL_TABS_STORAGE_KEY);
  } catch {
    // Terminals work without storage; they just don't come back.
  }
  return text;
}

export function loadTerminalLayout(storage = globalThis.window?.localStorage) {
  try {
    const parsed = JSON.parse(storage?.getItem(TERMINAL_TABS_STORAGE_KEY) || "null");
    if (parsed?.version !== 1) return null;
    const tabs = (Array.isArray(parsed.tabs) ? parsed.tabs : []).slice(0, SAVED_TERMINALS_LIMIT).map(savedTab).filter(Boolean);
    return savedLayout(tabs, Array.isArray(parsed.groups) ? parsed.groups : [], Number.isSafeInteger(parsed.activeIndex) ? parsed.activeIndex : 0);
  } catch {
    return null;
  }
}

export function hasSavedTerminalTabs(storage = globalThis.window?.localStorage) {
  return Boolean(loadTerminalLayout(storage)?.tabs.length);
}

// Closing the Terminal editor tab ends its terminals for good, so they don't come back.
export function forgetTerminalTabs(storage = globalThis.window?.localStorage) {
  try {
    storage?.removeItem(TERMINAL_TABS_STORAGE_KEY);
  } catch {
    // Nothing was saved to forget.
  }
}

// The workspace's first tabs, groups and active tab from a saved layout, and the numbers
// its next terminal and group take. Each tab starts a new shell in restoreFolder.
export function restoreTerminalWorkspace(layout, now = Date.now()) {
  const tabs = (layout?.tabs ?? []).map((saved, index) => ({
    customName: Boolean(saved.name),
    cwd: saved.projectPath,
    currentDirectory: saved.folder,
    folderName: projectFolderName(terminalRestartFolder(saved.folder, saved.projectPath) || saved.folder),
    groupId: saved.groupId || terminalProjectGroupId(saved.projectPath),
    key: `terminal-${saved.number}-${now}-${index}`,
    label: saved.name || `Terminal ${saved.number}`,
    number: saved.number,
    projectPath: saved.projectPath,
    restoreFolder: saved.folder || saved.projectPath,
  }));
  const groups = layout?.groups ?? [];
  const groupNumbers = groups.map((group) => Number(/^custom-group-(\d+)-/.exec(group.id)?.[1]) || 0);
  return {
    activeKey: tabs[layout?.activeIndex ?? 0]?.key ?? null,
    groups,
    nextGroup: Math.max(0, ...groupNumbers) + 1,
    nextTab: Math.max(0, ...tabs.map((tab) => tab.number)) + 1,
    tabs,
  };
}

// Whether a start error names the shell, so Settings › Terminal is where to fix it.
export function terminalStartErrorIsAboutShell(message) {
  return /\bshell\b|execvp|posix_spawn|powershell|file not found/i.test(String(message ?? ""));
}

// The marker an ended or failed terminal's tab shows, as text so it doesn't rely on colour.
export function terminalTabStatus(tab) {
  if (tab?.status === "exited") {
    const code = tab.exitCode ?? 0;
    return { description: `Exited with code ${code}`, text: `Exited (${code})`, tone: "exited" };
  }
  if (tab?.status === "failed") return { description: "Couldn't start", text: "Failed", tone: "failed" };
  return null;
}

// Each running shell's terminal name and whether it's in the Terminal editor tab, by
// session ID. Questions asked outside the terminal list, such as Quit or closing the
// Terminal tab, name terminals from here.
const runningTerminals = new Map();

export function rememberTerminalSession(sessionId, details) {
  if (!sessionId) return;
  if (details) runningTerminals.set(sessionId, details);
  else runningTerminals.delete(sessionId);
}

// The main process's busy list ([{ id, program }]) with each terminal's name, kept to
// sessionIds or to the Terminal editor tab's terminals when given.
export function namedBusyTerminals(listed, { sessionIds = null, inEditor = null } = {}) {
  return (Array.isArray(listed) ? listed : []).flatMap((item) => {
    if (typeof item?.id !== "string" || !item.program) return [];
    if (sessionIds && !sessionIds.includes(item.id)) return [];
    const known = runningTerminals.get(item.id);
    if (inEditor !== null && Boolean(known?.inEditor) !== inEditor) return [];
    return [{ id: item.id, name: known?.name || "a terminal", program: String(item.program) }];
  });
}

// Asks the desktop app which of this window's terminals are running a program. A browser
// build, or a query that fails, reports none, so closing goes ahead as before.
export async function busyTerminals(filter = {}, bridge = globalThis.window?.goferTerminal) {
  if (typeof bridge?.busy !== "function") return [];
  try {
    return namedBusyTerminals(await bridge.busy(), filter);
  } catch {
    return [];
  }
}

const QUESTION_LISTS_UP_TO = 4;

// The question before closing busy terminals, for useConfirm, or null when none is busy.
// close says what happens, such as "Close it" or "Delete Group 2 and its terminals".
export function busyTerminalQuestion(busy, { close, confirmLabel, label }) {
  if (!busy?.length) return null;
  const base = { cancelLabel: "Cancel", confirmLabel, danger: true, label };
  if (busy.length === 1) {
    const [{ name, program }] = busy;
    return { ...base, message: `${program} is still running in ${name}. ${close} and stop ${program}?` };
  }
  const named = busy.slice(0, QUESTION_LISTS_UP_TO).map(({ name, program }) => `${program} in ${name}`);
  if (busy.length > QUESTION_LISTS_UP_TO) named.push(`${busy.length - QUESTION_LISTS_UP_TO} more`);
  const list = andList(named);
  return { ...base, message: `Programs are still running in ${busy.length} terminals: ${list}. ${close} and stop them?` };
}

// Changing Settings › Layout › Terminal location ends every terminal's shell, so busy
// terminals ask first. Resolves true to go ahead.
export async function confirmTerminalMove(confirm, location, bridge = globalThis.window?.goferTerminal) {
  const place = location === "editor" ? "an editor tab" : "the bottom panel";
  const question = busyTerminalQuestion(await busyTerminals({}, bridge), {
    close: `Move terminals to ${place}`,
    confirmLabel: "Stop and move",
    label: "Change Terminal location",
  });
  return !question || confirm(question);
}
