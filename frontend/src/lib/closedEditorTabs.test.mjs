import assert from "node:assert/strict";
import test from "node:test";

import {
  closedTabRecords,
  editorTakesReopenKey,
  insertReopenedPath,
  pushClosedTabs,
  rememberReopenedViewState,
  reopenCodeTab,
  skippedTabsNotice,
  takeReopenedViewState,
} from "./closedEditorTabs.js";
import { browserApplicationKeybindings } from "./browserShortcuts.js";
import { DEFAULT_APP_SETTINGS, KEYBINDING_COMMANDS, keybindingConflictIds, settingBinding, updateSetting } from "./settings.js";
import { keybindingPaletteItems } from "./commandPalette.js";

const fileKind = (path) => path.startsWith("terminal:") ? "" : "file";
const modShiftT = (platform = "Linux") => ({
  code: "KeyT", key: "T", shiftKey: true, altKey: false,
  ctrlKey: !/Mac/.test(platform), metaKey: /Mac/.test(platform), repeat: false,
});

// Reopening one record at a time, the way Mod+Shift+T does.
function reopenAll(openPaths, history) {
  let paths = openPaths;
  const stack = [...history];
  const order = [];
  while (stack.length) {
    const record = stack.pop();
    paths = insertReopenedPath(paths, record.path, record.index);
    order.push(record.path);
  }
  return { paths, order };
}

test("a closed tab comes back at its old place, and each press goes further back", () => {
  const open = ["/p/a.js", "/p/b.js", "/p/c.js"];
  let history = pushClosedTabs([], closedTabRecords(open, ["/p/b.js"], fileKind));
  history = pushClosedTabs(history, closedTabRecords(["/p/a.js", "/p/c.js"], ["/p/c.js"], fileKind));
  assert.deepEqual(history.map((record) => record.path), ["/p/b.js", "/p/c.js"]);
  const { paths, order } = reopenAll(["/p/a.js"], history);
  assert.deepEqual(order, ["/p/c.js", "/p/b.js"], "the newest closed tab comes back first");
  assert.deepEqual(paths, ["/p/a.js", "/p/b.js", "/p/c.js"]);
});

test("Close all, Close others and Close to the right push every tab, so repeated presses bring them all back in order", () => {
  const open = ["/p/a.js", "/p/b.js", "/p/c.js"];
  const closeAll = pushClosedTabs([], closedTabRecords(open, open, fileKind));
  assert.equal(closeAll.length, 3);
  assert.deepEqual(reopenAll([], closeAll).paths, open, "three presses bring back all three tabs");

  const four = ["/p/a.js", "/p/b.js", "/p/c.js", "/p/d.js"];
  const right = pushClosedTabs([], closedTabRecords(four, ["/p/c.js", "/p/d.js"], fileKind));
  assert.deepEqual(reopenAll(["/p/a.js", "/p/b.js"], right).paths, four);
  const others = pushClosedTabs([], closedTabRecords(four, ["/p/a.js", "/p/c.js", "/p/d.js"], fileKind));
  assert.deepEqual(reopenAll(["/p/b.js"], others).paths, four);
});

test("only file and workflow tabs are kept, with their cursor and scroll position or their workflow", () => {
  const open = ["/p/a.js", "terminal:editor", "workflow-graph:w1"];
  const records = closedTabRecords(open, open, (path) => path.startsWith("workflow-graph:") ? "workflow" : fileKind(path),
    (path) => path.startsWith("workflow-graph:") ? { workflowTab: { workflowId: "w1", name: "Review" } } : { viewState: { cursorState: [{ position: { lineNumber: 7 } }] } });
  assert.deepEqual(records.map((record) => [record.path, record.kind]), [["workflow-graph:w1", "workflow"], ["/p/a.js", "file"]]);
  assert.equal(records[0].workflowTab.name, "Review");
  assert.equal(records[1].viewState.cursorState[0].position.lineNumber, 7);
});

test("the history keeps the last 25 closed tabs", () => {
  const open = Array.from({ length: 30 }, (_, index) => `/p/${index}.js`);
  let history = [];
  for (const path of open) history = pushClosedTabs(history, closedTabRecords(open, [path], fileKind));
  assert.equal(history.length, 25);
  assert.equal(history[0].path, "/p/5.js");
  assert.equal(history.at(-1).path, "/p/29.js");
});

test("a reopened tab already open stays put, and a far index goes to the end", () => {
  assert.deepEqual(insertReopenedPath(["/p/a.js"], "/p/a.js", 0), ["/p/a.js"]);
  assert.deepEqual(insertReopenedPath(["/p/a.js"], "/p/b.js", 9), ["/p/a.js", "/p/b.js"]);
});

test("a skipped deleted file is named in the notice", () => {
  assert.equal(skippedTabsNotice([]), "");
  assert.equal(skippedTabsNotice(["notes.md"]), "notes.md no longer exists, so it wasn't reopened.");
  assert.equal(skippedTabsNotice(["a.js", "b.js", "c.js"]), "a.js, b.js and c.js no longer exist, so they weren't reopened.");
});

test("a reopened file's view state is handed to its editor once", () => {
  const viewState = { viewState: { scrollTop: 400 } };
  rememberReopenedViewState("/p/a.js", viewState);
  assert.equal(takeReopenedViewState("/p/a.js"), viewState);
  assert.equal(takeReopenedViewState("/p/a.js"), null);
  rememberReopenedViewState("/p/a.js", viewState);
  rememberReopenedViewState("/p/a.js", null);
  assert.equal(takeReopenedViewState("/p/a.js"), null);
});

test("Settings > Keybindings lists Reopen closed tab with Mod+Shift+T, and neither reopen command is flagged as a conflict", () => {
  const command = KEYBINDING_COMMANDS.find((item) => item.id === "editor.reopenClosedTab");
  assert.deepEqual({ label: command?.label, group: command?.group, scope: command?.scope, binding: command?.defaultBinding },
    { label: "Reopen closed tab", group: "Code editor", scope: "code", binding: "Mod+Shift+KeyT" });
  assert.equal(settingBinding(DEFAULT_APP_SETTINGS, "browser.reopenClosedTab"), "Mod+Shift+KeyT");
  for (const platform of ["Linux", "MacIntel", "Win32"]) {
    assert.deepEqual(keybindingConflictIds(DEFAULT_APP_SETTINGS, "editor.reopenClosedTab", undefined, platform), []);
    assert.deepEqual(keybindingConflictIds(DEFAULT_APP_SETTINGS, "browser.reopenClosedTab", undefined, platform), []);
  }
  // A command that works anywhere still clashes with both.
  const clash = updateSetting(DEFAULT_APP_SETTINGS, "keybindings.settings.open", "Mod+Shift+KeyT");
  assert.ok(keybindingConflictIds(clash, "editor.reopenClosedTab").includes("settings.open"));
  assert.ok(keybindingConflictIds(clash, "browser.reopenClosedTab").includes("settings.open"));
  assert.ok(keybindingPaletteItems(DEFAULT_APP_SETTINGS).some((item) => item.commandId === "editor.reopenClosedTab"));
});

test("with the Browser plugin showing, Mod+Shift+T stays with the browser; with the code editor showing, the editor takes it", () => {
  for (const platform of ["Linux", "MacIntel"]) {
    assert.equal(editorTakesReopenKey(modShiftT(platform), DEFAULT_APP_SETTINGS, false, platform), false);
    assert.equal(editorTakesReopenKey(modShiftT(platform), DEFAULT_APP_SETTINGS, true, platform), true);
  }
  // A cleared editor key leaves Mod+Shift+T to the browser even in the code editor.
  const cleared = updateSetting(DEFAULT_APP_SETTINGS, "keybindings.editor.reopenClosedTab", "");
  assert.equal(editorTakesReopenKey(modShiftT(), cleared, true, "Linux"), false);
  // Web pages still forward the browser's command, even after it's changed.
  const changed = updateSetting(DEFAULT_APP_SETTINGS, "keybindings.browser.reopenClosedTab", "Mod+Alt+KeyT");
  assert.equal(browserApplicationKeybindings(changed.keybindings)["browser.reopenClosedTab"], "Mod+Alt+KeyT");
  assert.equal(browserApplicationKeybindings(changed.keybindings)["editor.reopenClosedTab"], undefined);
});

test("App puts a reopened file or workflow tab back in front, and refuses a workflow that is gone", () => {
  const calls = [];
  const state = { paths: ["/p/a.js"], tabs: {} };
  const app = {
    workflows: [{ id: "w1", sourcePath: "/p/.raticode/w1/workflow.rattish" }],
    showEditor: () => calls.push("editor"),
    setWorkflowTabs: (update) => { state.tabs = update(state.tabs); },
    setCodeOpenPaths: (update) => { state.paths = update(state.paths); },
    setActiveCodePath: (path) => calls.push(["active", path]),
    setActiveWorkflowId: (id) => calls.push(["workflow", id]),
    setCodeEditorOpened: () => {},
    setStudioView: (view) => calls.push(["view", view]),
  };
  assert.equal(reopenCodeTab({ path: "/p/b.js", index: 0 }, app), true);
  assert.deepEqual(state.paths, ["/p/b.js", "/p/a.js"]);
  assert.deepEqual(calls, ["editor", ["active", "/p/b.js"], ["view", "code"]]);
  calls.length = 0;
  assert.equal(reopenCodeTab({ path: "workflow-graph:w1", index: 2, workflowTab: { workflowId: "w1", name: "Review" } }, app), true);
  assert.deepEqual(state.paths, ["/p/b.js", "/p/a.js", "workflow-graph:w1"]);
  assert.equal(state.tabs["workflow-graph:w1"].name, "Review");
  assert.deepEqual(calls, ["editor", ["active", "workflow-graph:w1"], ["workflow", "w1"], ["view", "graph"]]);
  calls.length = 0;
  assert.equal(reopenCodeTab({ path: "workflow-graph:gone", index: 0, workflowTab: { workflowId: "gone", name: "Old" } }, app), false);
  assert.deepEqual(calls, [], "nothing changes for a workflow that is gone");
});
