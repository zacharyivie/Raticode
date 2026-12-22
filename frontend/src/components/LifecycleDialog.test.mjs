import { after, before, test } from "node:test";
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import path from "node:path";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { createServer } from "vite";

// The question Quit and Restart to update ask first. Besides unsaved files and running
// workflows, it lists the terminals still running a program, which close with the window.

const frontendRoot = path.resolve(import.meta.dirname, "../..");
const { testViteCacheDir } = createRequire(import.meta.url)("../../electron/tests/test-vite-cache.cjs");
let viteServer;
let LifecycleDialog;

before(async () => {
  viteServer = await createServer({
    configLoader: "runner",
    appType: "custom",
    cacheDir: testViteCacheDir("lifecycle-dialog"),
    customLogger: { clearScreen() {}, error() {}, hasErrorLogged: () => false, info() {}, warn() {} },
    root: frontendRoot,
    server: { hmr: false, middlewareMode: true, watch: null },
  });
  ({ LifecycleDialog } = await viteServer.ssrLoadModule("/src/components/LifecycleDialog.jsx"));
});

after(async () => {
  await viteServer?.close();
});

function render(prompt) {
  return renderToStaticMarkup(React.createElement(LifecycleDialog, {
    prompt: { paths: [], runs: [], ...prompt },
    onCancel() {}, onContinue() {}, onKeepDrafts() {}, onSaveAll() {},
  }));
}

const text = (markup) => markup.replace(/<[^>]+>/g, " ").replace(/\s+/g, " ").trim();
const buttons = (markup) => [...markup.matchAll(/<button[^>]*>(.*?)<\/button>/gs)].map((match) => text(match[1]));

// The section labelled by the heading with the given text.
function section(markup, heading) {
  const id = markup.match(new RegExp(`<h3 id="([^"]+)"[^>]*>${heading}</h3>`))?.[1];
  if (!id) return null;
  return markup.match(new RegExp(`<section aria-labelledby="${id}">(.*?)</section>`, "s"))?.[1] ?? null;
}

const DEV_SERVER = { id: "s-1", name: "Dev server", program: "node" };
const EDITOR = { id: "s-2", name: "Terminal 2", program: "vim" };

test("Quit lists each busy terminal's name and program under Running in terminals", () => {
  const markup = render({ reason: "quit Raticode", terminals: [DEV_SERVER, EDITOR] });
  const terminals = section(markup, "Running in terminals");
  assert.ok(terminals, "a Running in terminals section");
  assert.match(text(terminals), /Dev server · node/);
  assert.match(text(terminals), /Terminal 2 · vim/);
  assert.match(text(terminals), /If you quit Raticode now, these programs stop and their terminals close\./);
  assert.match(markup, /<h2[^>]*>Programs are still running in 2 terminals<\/h2>/);
  assert.deepEqual(buttons(markup), ["Cancel", "Quit anyway"]);
  assert.match(markup, /<button[^>]*data-dialog-initial-focus[^>]*>Cancel<\/button>/, "Cancel starts focused");
});

test("one busy terminal next to unsaved files and a run reads as one question", () => {
  const markup = render({
    reason: "install the update",
    paths: ["/work/app.js"],
    runs: [{ key: "w:r", workflowName: "Nightly", startedBy: "Trigger", length: "2m" }],
    terminals: [DEV_SERVER],
  });
  assert.match(markup, /<h2[^>]*>Unsaved files, running workflows and busy terminals<\/h2>/);
  assert.match(text(section(markup, "Running in terminals")), /this program stops and its terminal closes\./);
  assert.deepEqual(buttons(markup), ["Cancel", "Keep drafts and restart", "Save all and restart"]);
});

test("unsaved files with a busy terminal offer Keep drafts and Save all, then quit", () => {
  const markup = render({ reason: "quit Raticode", paths: ["/work/app.js"], terminals: [DEV_SERVER] });
  assert.match(markup, /<h2[^>]*>Unsaved files and busy terminals<\/h2>/);
  assert.deepEqual(buttons(markup), ["Cancel", "Keep drafts and quit", "Save all and quit"]);
});

test("a backend restart, which keeps the terminals, has no terminal section", () => {
  const markup = render({ reason: "restart the backend", runs: [{ key: "w:r", workflowName: "Nightly", startedBy: "Trigger", length: "2m" }] });
  assert.equal(section(markup, "Running in terminals"), null);
  assert.doesNotMatch(markup, /Running in terminals/);
  assert.match(markup, /<h2[^>]*>A workflow run is still going<\/h2>/);
});
