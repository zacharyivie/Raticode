import test from "node:test";
import assert from "node:assert/strict";
import { windowTitle } from "./windowTitle.js";
import { commitDiffPath } from "./commitDiff.js";
import { TERMINAL_TAB_PATH } from "./workspaceLayout.js";

const project = "/home/someone/Projects/Raticode";

test("the window title names the code file, its unsaved mark and the project", () => {
  const file = { mainContent: "editor", studioView: "code", codePath: `${project}/frontend/src/pages/App.jsx`, projectRoot: project };
  assert.equal(windowTitle(file), "App.jsx — Raticode — Raticode");
  assert.equal(windowTitle({ ...file, codeDirty: true }), "● App.jsx — Raticode — Raticode");
  assert.equal(windowTitle({ ...file, projectRoot: "C:\\Users\\someone\\Raticode\\" }), "App.jsx — Raticode — Raticode");
});

test("the window title names Rem and the other plugins, with or without a project", () => {
  assert.equal(windowTitle({ mainContent: "rem" }), "Rem — Raticode");
  assert.equal(windowTitle({ mainContent: "rem", projectRoot: project }), "Rem — Raticode — Raticode");
  for (const [content, name] of [["second-brain", "Second Brain"], ["kanban", "Kanban"], ["posts", "Posts"], ["browser", "Browser"], ["workflow-runs", "Workflow runs"]]) {
    assert.equal(windowTitle({ mainContent: content, projectRoot: project }), `${name} — Raticode — Raticode`);
  }
  assert.equal(windowTitle({ mainContent: "editor", studioView: "code", projectRoot: project }), "Raticode — Raticode", "no tab in front names only the project");
  assert.equal(windowTitle(), "Raticode");
});

test("the graph view names the workflow", () => {
  assert.equal(windowTitle({ mainContent: "editor", studioView: "graph", workflowName: "Nightly  checks\n", codePath: "workflow-graph:nightly", projectRoot: project }), "Nightly checks — Raticode — Raticode");
});

test("the window title never holds a thread title, a page title, message text or a full path", () => {
  const secret = "Divorce lawyer call notes";
  const state = {
    mainContent: "rem", projectRoot: project,
    thread: { id: "t1", title: secret }, message: { body: secret }, pageTitle: secret,
  };
  const remTitle = windowTitle(state);
  assert.equal(remTitle, "Rem — Raticode — Raticode");
  assert.doesNotMatch(remTitle, /Divorce/);
  const webTitle = windowTitle({ ...state, mainContent: "editor", studioView: "code", codePath: "raticode-browser:1", browserTab: true });
  assert.equal(webTitle, "Browser — Raticode — Raticode");
  const fileTitle = windowTitle({ ...state, mainContent: "editor", studioView: "code", codePath: `${project}/private/notes.md` });
  assert.equal(fileTitle, "notes.md — Raticode — Raticode");
  assert.ok(!fileTitle.includes("/home/someone"));
  const diffTitle = windowTitle({ mainContent: "editor", studioView: "code", codePath: commitDiffPath(project, "a".repeat(40)), projectRoot: project });
  assert.equal(diffTitle, "Diff aaaaaaaa — Raticode — Raticode");
  assert.equal(windowTitle({ mainContent: "editor", studioView: "code", codePath: TERMINAL_TAB_PATH }), "Terminal — Raticode");
});
