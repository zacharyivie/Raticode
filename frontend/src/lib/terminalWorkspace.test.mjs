import assert from "node:assert/strict";
import { test } from "node:test";
import { groupTerminalTabsByProject, terminalTabGroupId } from "./terminalWorkspace.js";

test("terminal project groups merge equivalent Windows folders", () => {
  const groups = groupTerminalTabsByProject([
    { key: "a", projectPath: "C:\\Repo" },
    { key: "b", projectPath: "c:/repo/" },
  ]);
  assert.equal(groups.length, 1);
  assert.equal(groups[0].items.length, 2);
});

test("saved terminal project IDs still match after normalization", () => {
  assert.equal(terminalTabGroupId({ groupId: "project:C:\\Repo" }), "project:c:/repo");
  const groups = groupTerminalTabsByProject([{ key: "a", projectPath: "c:/repo/" }], [{ id: "project:C:\\Repo", keepEmpty: true, name: "My terminals" }]);
  assert.equal(groups.length, 1);
  assert.equal(groups[0].name, "My terminals");
  assert.equal(groups[0].items.length, 1);
});

test("Find in terminal is Ctrl+Shift+F off a Mac and leaves the shell its Ctrl+F", async () => {
  const { DEFAULT_APP_SETTINGS, KEYBINDING_COMMANDS, matchesCommand } = await import("./settings.js");
  const { terminalWorkspaceShortcutAction } = await import("./terminalWorkspace.js");
  const command = KEYBINDING_COMMANDS.find((item) => item.id === "terminal.find");
  assert.deepEqual([command.label, command.group, command.scope], ["Find in terminal", "Terminal", "terminal"]);
  const key = (init) => ({ type: "keydown", key: "f", code: "KeyF", ctrlKey: false, shiftKey: false, metaKey: false, altKey: false, ...init });
  const options = { active: true, activeKey: "terminal-1", settings: DEFAULT_APP_SETTINGS };
  assert.equal(terminalWorkspaceShortcutAction(key({ ctrlKey: true, shiftKey: true, key: "F" }), options), "find");
  assert.equal(terminalWorkspaceShortcutAction(key({ ctrlKey: true }), options), null, "readline keeps Ctrl+F");
  assert.equal(terminalWorkspaceShortcutAction(key({ ctrlKey: true, shiftKey: true, key: "F" }), { ...options, activeKey: null }), null);
  // A Mac's default is Command+F, picked when settings.js loads on that platform.
  assert.ok(matchesCommand(key({ metaKey: true }), { keybindings: { "terminal.find": "Mod+KeyF" } }, "terminal.find", "MacIntel"));
  const rebound = { keybindings: { ...DEFAULT_APP_SETTINGS.keybindings, "terminal.find": "Alt+KeyG" } };
  assert.equal(terminalWorkspaceShortcutAction(key({ altKey: true, key: "g", code: "KeyG" }), { ...options, settings: rebound }), "find");
  assert.equal(terminalWorkspaceShortcutAction(key({ ctrlKey: true, shiftKey: true, key: "F" }), { ...options, settings: rebound }), null);
});

test("the find bar's count reads the addon's results and its highlight limit", async () => {
  const { terminalFindCountText, terminalFindInitialTerm } = await import("./terminalWorkspace.js");
  assert.equal(terminalFindCountText(null, "npm"), "");
  assert.equal(terminalFindCountText({ resultIndex: 1, resultCount: 4 }, ""), "");
  assert.equal(terminalFindCountText({ resultIndex: -1, resultCount: 0 }, "npm"), "No results");
  assert.equal(terminalFindCountText({ resultIndex: 1, resultCount: 4 }, "npm"), "2 of 4");
  assert.equal(terminalFindCountText({ resultIndex: -1, resultCount: 4 }, "npm"), "4 found");
  assert.equal(terminalFindCountText({ resultIndex: 0, resultCount: 1000 }, "a"), "1 of 1000+");
  assert.equal(terminalFindInitialTerm("error TS2304"), "error TS2304");
  assert.equal(terminalFindInitialTerm("line one\nline two"), "");
  assert.equal(terminalFindInitialTerm("   "), "");
});

test("an ended shell's line says how to start a new one, and its tab says Exited with the code", async () => {
  const { terminalExitLine, terminalTabStatus } = await import("./terminalWorkspace.js");
  assert.equal(terminalExitLine(2), "Process exited with code 2. Press Enter to start a new shell.");
  assert.equal(terminalExitLine(undefined), "Process exited with code 0. Press Enter to start a new shell.");
  assert.deepEqual(terminalTabStatus({ exitCode: 130, status: "exited" }), { description: "Exited with code 130", text: "Exited (130)", tone: "exited" });
  assert.deepEqual(terminalTabStatus({ status: "failed" }), { description: "Couldn't start", text: "Failed", tone: "failed" });
  assert.equal(terminalTabStatus({ status: "running" }), null);
  assert.equal(terminalTabStatus({ status: "starting" }), null);
  assert.equal(terminalTabStatus(undefined), null);
});

test("a new shell starts in the last folder inside the project, otherwise the project folder", async () => {
  const { terminalRestartFolder, terminalRestartSeparator } = await import("./terminalWorkspace.js");
  assert.equal(terminalRestartFolder("/repo/src", "/repo"), "/repo/src");
  assert.equal(terminalRestartFolder("/repo", "/repo"), "/repo");
  assert.equal(terminalRestartFolder("/repository", "/repo"), "/repo", "A sibling that shares the prefix is outside");
  assert.equal(terminalRestartFolder("/tmp", "/repo"), "/repo");
  assert.equal(terminalRestartFolder("", "/repo"), "/repo");
  assert.equal(terminalRestartFolder("C:\\Repo\\src", "c:/repo"), "C:\\Repo\\src");
  assert.equal(terminalRestartFolder("/repo/src", undefined), undefined, "No project leaves the folder to the main process");
  const rule = terminalRestartSeparator(40, "/repo/src");
  assert.ok(rule.startsWith("── New shell in src ─"));
  assert.equal(rule.length, 39, "The rule stops short of the last column so it doesn't wrap");
  assert.ok(terminalRestartSeparator(10, "/a/very-long-folder-name").endsWith("────"));
  const restored = terminalRestartSeparator(40, "/repo/src", { restored: true });
  assert.ok(restored.startsWith("── Restored · new shell in src ─"));
  assert.equal(restored.length, 39);
});

function memoryStorage() {
  const items = new Map();
  return {
    getItem: (key) => (items.has(key) ? items.get(key) : null),
    items,
    removeItem: (key) => items.delete(key),
    setItem: (key, value) => items.set(key, String(value)),
  };
}

test("saved terminal tabs hold names, groups and folders, never output", async () => {
  const { loadTerminalLayout, savedTerminalLayout, saveTerminalLayout } = await import("./terminalWorkspace.js");
  const storage = memoryStorage();
  // Tabs as the workspace holds them, with a shell's status and session on top. Output
  // lives in xterm, never in a tab, but a field that looks like it must not be saved either.
  const tabs = [
    { customName: false, cwd: "/repo", currentDirectory: "/repo", exitCode: null, folderName: "repo", groupId: "project:/repo", key: "terminal-1-1", label: "bash 1", number: 1, output: "export TOKEN=secret", projectPath: "/repo", sessionId: "s-1", status: "running" },
    { customName: true, cwd: "/repo", currentDirectory: "/repo/src", folderName: "src", groupId: "custom-group-1-5", key: "terminal-2-1", label: "Build", number: 2, projectPath: "/repo", scrollback: ["password: hunter2"], sessionId: "s-2", status: "running" },
  ];
  const groups = [{ id: "custom-group-1-5", keepEmpty: false, name: "Servers", projectPath: "/repo" }];
  const previous = saveTerminalLayout(savedTerminalLayout(tabs, groups, "terminal-2-1"), "", storage);
  const text = storage.items.get("raticode.terminalTabs.v1");
  assert.equal(previous, text);
  assert.deepEqual(JSON.parse(text), {
    activeIndex: 1,
    groups: [{ id: "custom-group-1-5", keepEmpty: false, name: "Servers", projectPath: "/repo" }],
    tabs: [
      { folder: "/repo", groupId: "project:/repo", number: 1, projectPath: "/repo" },
      { folder: "/repo/src", groupId: "custom-group-1-5", name: "Build", number: 2, projectPath: "/repo" },
    ],
    version: 1,
  });
  assert.doesNotMatch(text, /secret|hunter2|s-1|running|bash 1/, "no output, session or shell name is saved");
  assert.deepEqual(loadTerminalLayout(storage), JSON.parse(text));

  // A status change saves nothing new; closing every tab and group clears the saved tabs.
  const statusOnly = tabs.map((tab) => ({ ...tab, exitCode: 0, sessionId: null, status: "exited" }));
  storage.items.set("raticode.terminalTabs.v1", "untouched");
  assert.equal(saveTerminalLayout(savedTerminalLayout(statusOnly, groups, "terminal-2-1"), previous, storage), previous);
  assert.equal(storage.items.get("raticode.terminalTabs.v1"), "untouched");
  assert.equal(saveTerminalLayout(savedTerminalLayout([], []), previous, storage), "");
  assert.equal(storage.items.has("raticode.terminalTabs.v1"), false);
});

test("saved terminal tabs come back with new keys, their names, groups and folders", async () => {
  const { hasSavedTerminalTabs, loadTerminalLayout, restoreTerminalWorkspace, forgetTerminalTabs } = await import("./terminalWorkspace.js");
  const storage = memoryStorage();
  assert.equal(loadTerminalLayout(storage), null);
  assert.equal(hasSavedTerminalTabs(storage), false);
  assert.deepEqual(restoreTerminalWorkspace(null, 7), { activeKey: null, groups: [], nextGroup: 1, nextTab: 1, tabs: [] });

  storage.setItem("raticode.terminalTabs.v1", JSON.stringify({
    activeIndex: 1,
    groups: [{ id: "custom-group-3-9", name: "Servers", projectPath: "/repo" }, { id: "", name: "No ID" }, { id: "custom-group-1-2", name: "  " }],
    tabs: [
      { folder: "/repo/src", groupId: "custom-group-3-9", name: "Build", number: 4, projectPath: "/repo" },
      { folder: "/elsewhere", number: 2, projectPath: "/repo" },
      { folder: "/repo", number: 0, projectPath: "/repo" },
      "not a tab",
    ],
    version: 1,
  }));
  assert.equal(hasSavedTerminalTabs(storage), true);
  const restored = restoreTerminalWorkspace(loadTerminalLayout(storage), 7);
  assert.deepEqual(restored.groups, [{ id: "custom-group-3-9", keepEmpty: false, name: "Servers", projectPath: "/repo" }], "groups without an ID or name are dropped");
  assert.equal(restored.nextGroup, 4, "a new group is numbered after the saved ones");
  assert.equal(restored.nextTab, 5, "a new terminal is numbered after the saved ones");
  assert.deepEqual(restored.tabs.map(({ customName, folderName, groupId, key, label, number, restoreFolder }) => ({ customName, folderName, groupId, key, label, number, restoreFolder })), [
    { customName: true, folderName: "src", groupId: "custom-group-3-9", key: "terminal-4-7-0", label: "Build", number: 4, restoreFolder: "/repo/src" },
    // A folder outside the project shows the project folder, where the new shell starts.
    { customName: false, folderName: "repo", groupId: "project:/repo", key: "terminal-2-7-1", label: "Terminal 2", number: 2, restoreFolder: "/elsewhere" },
  ]);
  assert.equal(restored.activeKey, "terminal-2-7-1");

  for (const broken of ["{", JSON.stringify({ version: 2, tabs: [{ number: 1 }] }), JSON.stringify([1, 2])]) {
    storage.setItem("raticode.terminalTabs.v1", broken);
    assert.equal(loadTerminalLayout(storage), null, `${broken} isn't a saved layout`);
  }
  forgetTerminalTabs(storage);
  assert.equal(storage.items.size, 0);
});

test("changing Terminal location asks first only while a terminal runs a program", async () => {
  const { confirmTerminalMove, rememberTerminalSession } = await import("./terminalWorkspace.js");
  const asked = [];
  const answer = (value) => async (question) => { asked.push(question); return value; };
  assert.equal(await confirmTerminalMove(answer(false), "editor", { busy: async () => [] }), true);
  assert.equal(await confirmTerminalMove(answer(false), "editor", {}), true, "a browser build has no busy query");
  assert.deepEqual(asked, []);
  rememberTerminalSession("move-s-1", { inEditor: false, name: "Dev server" });
  try {
    const bridge = { busy: async () => [{ id: "move-s-1", program: "vim" }] };
    assert.equal(await confirmTerminalMove(answer(false), "editor", bridge), false);
    assert.equal(await confirmTerminalMove(answer(true), "panel", bridge), true);
    assert.deepEqual(asked.map(({ confirmLabel, label, message }) => ({ confirmLabel, label, message })), [
      { confirmLabel: "Stop and move", label: "Change Terminal location", message: "vim is still running in Dev server. Move terminals to an editor tab and stop vim?" },
      { confirmLabel: "Stop and move", label: "Change Terminal location", message: "vim is still running in Dev server. Move terminals to the bottom panel and stop vim?" },
    ]);
  } finally {
    rememberTerminalSession("move-s-1", null);
  }
});

test("only a start error about the shell points to Settings › Terminal", async () => {
  const { terminalStartErrorIsAboutShell } = await import("./terminalWorkspace.js");
  assert.equal(terminalStartErrorIsAboutShell("Choose the system shell, bash, or zsh."), true);
  assert.equal(terminalStartErrorIsAboutShell("The login shell must be an absolute path."), true);
  assert.equal(terminalStartErrorIsAboutShell("posix_spawnp failed."), true);
  assert.equal(terminalStartErrorIsAboutShell("File not found: C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe"), true);
  assert.equal(terminalStartErrorIsAboutShell("Terminal directory is not a folder: /repo"), false);
  assert.equal(terminalStartErrorIsAboutShell("ENOENT: no such file or directory, stat '/repo/gone'"), false);
  assert.equal(terminalStartErrorIsAboutShell(undefined), false);
});

test("busy terminals take their names from the terminal list and keep to the ones asked about", async () => {
  const { busyTerminals, namedBusyTerminals, rememberTerminalSession } = await import("./terminalWorkspace.js");
  rememberTerminalSession("s-panel", { inEditor: false, name: "Dev server" });
  rememberTerminalSession("s-editor", { inEditor: true, name: "Terminal 3" });
  try {
    const listed = [{ id: "s-panel", program: "node" }, { id: "s-editor", program: "vim" }, { id: "s-other", program: "top" }];
    assert.deepEqual(namedBusyTerminals(listed), [
      { id: "s-panel", name: "Dev server", program: "node" },
      { id: "s-editor", name: "Terminal 3", program: "vim" },
      { id: "s-other", name: "a terminal", program: "top" },
    ]);
    assert.deepEqual(namedBusyTerminals(listed, { sessionIds: ["s-panel"] }).map((item) => item.id), ["s-panel"]);
    assert.deepEqual(namedBusyTerminals(listed, { inEditor: true }).map((item) => item.id), ["s-editor"]);
    assert.deepEqual(namedBusyTerminals(undefined), []);
    assert.deepEqual(await busyTerminals({ sessionIds: ["s-editor"] }, { busy: async () => listed }), [{ id: "s-editor", name: "Terminal 3", program: "vim" }]);
    // A browser build has no bridge, and a failed query closes as before.
    assert.deepEqual(await busyTerminals({}, undefined), []);
    assert.deepEqual(await busyTerminals({}, { busy: async () => { throw new Error("gone"); } }), []);
  } finally {
    rememberTerminalSession("s-panel", null);
    rememberTerminalSession("s-editor", null);
  }
  assert.equal(namedBusyTerminals([{ id: "s-panel", program: "node" }])[0].name, "a terminal", "a closed terminal's name is forgotten");
});

test("the busy question names the program and terminal, with Cancel and a named confirm", async () => {
  const { busyTerminalQuestion } = await import("./terminalWorkspace.js");
  const wording = { close: "Close it", confirmLabel: "Stop and close", label: "Close terminal" };
  assert.equal(busyTerminalQuestion([], wording), null);
  assert.deepEqual(busyTerminalQuestion([{ id: "a", name: "Dev server", program: "node" }], wording), {
    cancelLabel: "Cancel",
    confirmLabel: "Stop and close",
    danger: true,
    label: "Close terminal",
    message: "node is still running in Dev server. Close it and stop node?",
  });
  const many = ["node", "vim", "top", "less", "ssh", "htop"].map((program, index) => ({ id: String(index), name: `Terminal ${index + 1}`, program }));
  assert.equal(
    busyTerminalQuestion(many.slice(0, 2), { ...wording, close: "Delete Group 1 and its terminals" }).message,
    "Programs are still running in 2 terminals: node in Terminal 1 and vim in Terminal 2. Delete Group 1 and its terminals and stop them?",
  );
  assert.equal(
    busyTerminalQuestion(many, wording).message,
    "Programs are still running in 6 terminals: node in Terminal 1, vim in Terminal 2, top in Terminal 3, less in Terminal 4 and 2 more. Close it and stop them?",
  );
});
