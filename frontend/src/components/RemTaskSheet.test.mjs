import { after, before, test } from "node:test";
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import path from "node:path";
import { format } from "node:util";
import React from "react";
import { createServer } from "vite";

// The task sheet in a real React root, with just enough of a DOM for react-dom.
// A listed task leaves its prompt out, so the sheet reads it on its own; these tests
// watch every commit while that read lands.

const frontendRoot = path.resolve(import.meta.dirname, "../..");
const { testViteCacheDir } = createRequire(import.meta.url)("../../electron/tests/test-vite-cache.cjs");
let viteServer;
let TaskSheet;
let remStore;

before(async () => {
  viteServer = await createServer({
    configLoader: "runner",
    appType: "custom",
    cacheDir: testViteCacheDir("task-sheet"),
    customLogger: { clearScreen() {}, error() {}, hasErrorLogged: () => false, info() {}, warn() {} },
    root: frontendRoot,
    server: { hmr: false, middlewareMode: true, watch: null },
  });
  ({ default: TaskSheet } = await viteServer.ssrLoadModule("/src/components/RemTaskSheet.jsx"));
  remStore = await viteServer.ssrLoadModule("/src/lib/remHomeStore.js");
});

after(async () => {
  await viteServer?.close();
});

class FakeNode {
  constructor(ownerDocument) {
    this.childNodes = [];
    this.parentNode = null;
    this.ownerDocument = ownerDocument;
  }
  appendChild(node) { return this.insertBefore(node, null); }
  insertBefore(node, before) {
    node.parentNode?.removeChild(node);
    node.parentNode = this;
    if (before) this.childNodes.splice(this.childNodes.indexOf(before), 0, node);
    else this.childNodes.push(node);
    return node;
  }
  removeChild(node) {
    this.childNodes = this.childNodes.filter(child => child !== node);
    node.parentNode = null;
    return node;
  }
  addEventListener() {}
  removeEventListener() {}
  contains(node) {
    for (let current = node; current; current = current.parentNode) if (current === this) return true;
    return false;
  }
  get textContent() { return this.childNodes.map(node => node.textContent).join(""); }
  set textContent(value) { this.childNodes = [new FakeText(value, this.ownerDocument)]; }
}

class FakeText extends FakeNode {
  constructor(value, ownerDocument) {
    super(ownerDocument);
    this.nodeType = 3;
    this.nodeName = "#text";
    this.nodeValue = String(value);
  }
  get textContent() { return this.nodeValue; }
  set textContent(value) { this.nodeValue = String(value); }
}

class FakeElement extends FakeNode {
  constructor(tagName, ownerDocument, namespaceURI = "http://www.w3.org/1999/xhtml") {
    super(ownerDocument);
    this.nodeType = 1;
    this.tagName = tagName.toUpperCase();
    this.nodeName = this.tagName;
    this.localName = tagName;
    this.namespaceURI = namespaceURI;
    this.attributes = {};
    this.style = { setProperty(name, value) { this[name] = value; }, removeProperty(name) { delete this[name]; } };
    this.value = "";
  }
  getAttribute(name) { return this.attributes[name] ?? null; }
  setAttribute(name, value) {
    this.attributes[name] = String(value);
    if (name === "value") this.value = String(value);
  }
  removeAttribute(name) { delete this.attributes[name]; }
  focus() { this.ownerDocument.activeElement = this; }
  blur() { this.ownerDocument.activeElement = null; }
  get options() { return this.tagName === "SELECT" ? elements(this).filter(node => node.tagName === "OPTION") : undefined; }
}

class FakeDocument extends FakeNode {
  constructor() {
    super(null);
    this.nodeType = 9;
    this.nodeName = "#document";
    this.activeElement = null;
    this.documentElement = new FakeElement("html", this);
    this.body = new FakeElement("body", this);
    this.appendChild(this.documentElement);
    this.documentElement.appendChild(this.body);
  }
  createElement(tagName) { return new FakeElement(tagName, this); }
  createElementNS(namespaceURI, tagName) { return new FakeElement(tagName, this, namespaceURI); }
  createTextNode(value) { return new FakeText(value, this); }
  createComment(value) { return new FakeText(value, this); }
  getElementById(id) { return elements(this).find(node => node.getAttribute("id") === id) ?? null; }
}

function elements(root) {
  return root.childNodes.flatMap(child => (child.nodeType === 1 ? [child, ...elements(child)] : []));
}

// Puts a fake window and document in place for one test and takes them away after it.
function installDom(t, fetch) {
  const names = ["window", "document", "HTMLElement", "HTMLIFrameElement", "Node", "SVGElement", "fetch", "IS_REACT_ACT_ENVIRONMENT", "navigator"];
  const previous = Object.fromEntries(names.map(name => [name, Object.getOwnPropertyDescriptor(globalThis, name)]));
  t.after(() => {
    for (const name of names) {
      if (previous[name]) Object.defineProperty(globalThis, name, previous[name]);
      else delete globalThis[name];
    }
  });
  const document = new FakeDocument();
  const storage = new Map();
  const window = {
    document,
    fetch,
    HTMLElement: FakeElement,
    HTMLIFrameElement: class HTMLIFrameElement {},
    Node: FakeNode,
    SVGElement: FakeElement,
    addEventListener() {},
    removeEventListener() {},
    dispatchEvent: () => true,
    getComputedStyle: () => ({}),
    localStorage: { getItem: key => storage.get(key) ?? null, setItem: (key, value) => storage.set(key, String(value)), removeItem: key => storage.delete(key) },
    navigator: { userAgent: "node-test" },
    requestAnimationFrame: callback => { callback(); return 1; },
    cancelAnimationFrame() {},
    setTimeout, clearTimeout, setInterval, clearInterval,
  };
  const values = { window, document, HTMLElement: FakeElement, HTMLIFrameElement: window.HTMLIFrameElement, Node: FakeNode, SVGElement: FakeElement, fetch, IS_REACT_ACT_ENVIRONMENT: true, navigator: window.navigator };
  for (const [name, value] of Object.entries(values)) Object.defineProperty(globalThis, name, { configurable: true, writable: true, value });
  return document;
}

// Every console.error line while the test runs.
function watchConsoleErrors(t) {
  const lines = [];
  const print = console.error;
  console.error = (...args) => { lines.push(format(...args)); };
  t.after(() => { console.error = print; });
  return lines;
}

// One reply the test sends when it chooses.
function deferred() {
  let resolve;
  const promise = new Promise(done => { resolve = done; });
  return { promise, resolve };
}

function reply(payload) {
  return { ok: true, status: 200, json: async () => payload };
}

test("a listed task's sheet shows the task's own title, prompt and Rem in the first render with a form", async t => {
  const listed = { id: "t1", title: "Sync research", type: "research", revision: 2, state: "enabled", schedule: { kind: "once" }, active_run: null, last_run: null, acceptance_criteria: [] };
  const rems = [{ id: "rem", name: "Rem", picture: "rem", default: true }, { id: "cody-1a2b", name: "Cody", picture: "teal" }];
  const read = deferred();
  const asked = [];
  let root = null;
  // Registered before the DOM goes in, so it unmounts while the DOM is still there.
  t.after(() => React.act(() => root?.unmount()));
  const document = installDom(t, async url => {
    asked.push(String(url));
    return read.promise;
  });
  const errors = watchConsoleErrors(t);
  const { createRoot } = await import("react-dom/client");
  remStore.resetRemHomeStore();

  // What the screen showed after each commit.
  const commits = [];
  const onRender = () => {
    const byId = id => document.getElementById(id);
    const owner = byId("rem-task-owner");
    const title = elements(document).find(node => node.getAttribute("aria-label") === "Task name");
    commits.push({
      form: Boolean(byId("rem-task-form")),
      title: title?.value,
      prompt: byId("rem-task-prompt")?.value,
      ownerOptions: owner ? owner.options.map(node => node.getAttribute("value") ?? "") : null,
    });
  };
  const container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  const sheet = React.createElement(TaskSheet, { sheet: { mode: "task", taskId: "t1" }, tasks: [listed], projectOptions: [], now: Date.now(), messages: [], rems });
  await React.act(async () => root.render(React.createElement(React.Profiler, { id: "sheet", onRender }, sheet)));

  assert.equal(asked.length, 1);
  assert.match(asked[0], /\/api\/rem\/tasks\/t1$/);
  assert.equal(commits.at(-1).form, false, "the editor waits for the task's prompt");

  await React.act(async () => {
    read.resolve(reply({ task: { ...listed, prompt: "Sync the research notes." } }));
    await read.promise;
  });

  const withForm = commits.filter(commit => commit.form);
  assert.ok(withForm.length, "the form shows once the prompt arrives");
  assert.deepEqual({ title: withForm[0].title, prompt: withForm[0].prompt }, { title: "Sync research", prompt: "Sync the research notes." });
  for (const commit of commits) {
    if (commit.ownerOptions) assert.deepEqual(commit.ownerOptions, ["rem", "cody-1a2b"], "the Rem menu lists only real Rems");
  }
  assert.ok(withForm.some(commit => commit.ownerOptions), "the Rem menu shows with two Rems");
  assert.deepEqual(errors.filter(line => line.includes('unique "key"')), []);
});

function props(node) {
  return node[Object.keys(node).find(key => key.startsWith("__reactProps$"))];
}

// Exercise the sheet through the store, including the separate prompt read and the
// request that actually goes out when the form is submitted.
async function editSheet(t, { pendingSave, readDetail, otherTasks = [], newTask = false } = {}) {
  let task = { id: "t1", revision: 1, title: "Nightly docs", type: "research", prompt: "Check links.", schedule: { kind: "once" }, state: "enabled" };
  const rems = [{ id: "rem", name: "Rem", default: true }, { id: "cody", name: "Cody" }];
  const patches = [];
  const creates = [];
  let root;
  t.after(async () => {
    await React.act(() => root?.unmount());
    remStore.resetRemHomeStore();
  });
  const document = installDom(t, async (url, options) => {
    if (url === "/api/rem/tasks") {
      if (options.method === "POST") {
        creates.push(JSON.parse(options.body));
        return reply({ task: { ...creates.at(-1), id: "created" } });
      }
      const listed = { ...task };
      delete listed.prompt;
      return reply({ tasks: [listed, ...otherTasks] });
    }
    if (url !== "/api/rem/tasks/t1") return reply({});
    if (options.method === "PATCH") {
      const { request_id, apply_to, ...patch } = JSON.parse(options.body);
      assert.ok(request_id);
      assert.equal(apply_to, "current_and_future");
      patches.push(patch);
      if (pendingSave && patches.length === 1) return pendingSave.promise;
      task = { ...task, ...patch, revision: task.revision + 1 };
    }
    if (options.method !== "PATCH" && readDetail) return readDetail(task);
    return reply({ task });
  });
  function Sheet() {
    const { tasks } = remStore.useRemHome();
    const sheet = newTask ? { mode: "new" } : { mode: "task", taskId: "t1" };
    return React.createElement(TaskSheet, { sheet, tasks, projectOptions: [], now: Date.now(), messages: [], rems });
  }
  const { createRoot } = await import("react-dom/client");
  remStore.resetRemHomeStore();
  await remStore.refreshRemHome();
  const container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  await React.act(() => root.render(React.createElement(Sheet)));
  const field = key => document.getElementById(`rem-task-${key}`) ?? elements(document).find(node => node.getAttribute("aria-label") === (key === "title" ? "Task name" : key));
  const button = text => elements(document).find(node => node.tagName === "BUTTON" && node.textContent === text);
  return {
    patches, creates, button, document, field,
    value: key => props(field(key)).value,
    change: (key, value) => React.act(() => props(field(key)).onChange({ target: { value } })),
    refresh: changes => React.act(async () => {
      task = { ...task, ...changes, revision: task.revision + 1 };
      await remStore.refreshRemHome();
    }),
    submit: () => props(field("form")).onSubmit({ preventDefault() {} }),
    click: text => React.act(() => props(button(text)).onClick()),
  };
}

test("Repeat creates a 90-minute task after clearing and retyping the interval", async t => {
  const sheet = await editSheet(t, { newTask: true });
  await sheet.change("prompt", "Check builds.");
  await sheet.change("after", "t1");
  await sheet.click("Repeat");
  assert.equal(sheet.field("after"), undefined);
  await sheet.change("repeat-unit", "minutes");
  const input = sheet.field("repeat");
  input.focus();
  await sheet.change("repeat", "");
  assert.equal(sheet.value("repeat"), "");
  assert.equal(props(sheet.button("Save task")).disabled, true);
  await sheet.change("repeat", "9");
  await sheet.change("repeat", "90");
  assert.equal(sheet.document.activeElement, input);
  input.blur();
  assert.equal(sheet.value("repeat"), "90");
  await React.act(sheet.submit);
  assert.equal(sheet.creates.length, 1);
  const { schedule, after } = sheet.creates[0];
  assert.equal(after, undefined);
  assert.deepEqual(schedule, { kind: "interval", every_minutes: 90, timezone: Intl.DateTimeFormat().resolvedOptions().timeZone });
});

test("Repeat reopens 90 minutes, leaves it out of a rename and saves two hours as 120 minutes", async t => {
  const sheet = await editSheet(t);
  await sheet.refresh({ schedule: { kind: "interval", every_minutes: 90, timezone: "Europe/Lisbon" } });
  assert.equal(sheet.value("repeat"), "90");
  assert.equal(sheet.value("repeat-unit"), "minutes");
  await sheet.change("title", "Build report");
  await React.act(sheet.submit);
  assert.deepEqual(sheet.patches, [{ expected_revision: 2, title: "Build report" }]);
  await sheet.change("repeat", "");
  await sheet.refresh({ prompt: "Check recent builds." });
  assert.equal(sheet.value("repeat"), "");
  await sheet.change("repeat", "2");
  await sheet.change("repeat-unit", "hours");
  await React.act(sheet.submit);
  assert.deepEqual(sheet.patches[1], { expected_revision: 4, schedule: { kind: "interval", every_minutes: 120, timezone: "Europe/Lisbon" } });
  assert.equal(sheet.value("repeat"), "2");
  assert.equal(sheet.value("repeat-unit"), "hours");
  await sheet.change("repeat-unit", "minutes");
  await sheet.change("repeat", "120");
  assert.equal(props(sheet.button("Save changes")).disabled, true);
});

test("only saving Repeat clears a one-time task's Start after list", async t => {
  const sheet = await editSheet(t, { otherTasks: [{ id: "audit", title: "Audit" }] });
  await sheet.refresh({ after: ["audit"], schedule: { kind: "once", timezone: "UTC", every_minutes: 60 } });
  await sheet.click("Repeat");
  assert.equal(sheet.value("repeat"), "24");
  assert.equal(sheet.value("repeat-unit"), "hours");
  await sheet.change("repeat", "");
  await sheet.click("Once");
  assert.ok(sheet.button("Audit"));
  assert.equal(props(sheet.button("Save changes")).disabled, true);
  await sheet.click("Repeat");
  assert.equal(sheet.value("repeat"), "");
  await sheet.change("repeat-unit", "minutes");
  await sheet.change("repeat", "90");
  await React.act(sheet.submit);
  assert.deepEqual(sheet.patches, [{ expected_revision: 2, schedule: { kind: "interval", every_minutes: 90, timezone: "UTC" }, after: [] }]);
});

for (const [unit, max] of [["minutes", 525600], ["hours", 8760]]) {
  test(`Repeat accepts whole ${unit} from 1 through ${max} without rewriting invalid drafts`, async t => {
    const sheet = await editSheet(t, { newTask: true });
    await sheet.change("prompt", "Check links.");
    await sheet.click("Repeat");
    await sheet.change("repeat-unit", unit);
    for (const text of ["", "0", "-1", "1.5", "1e2", String(max + 1), "99999999999999999"]) {
      await sheet.change("repeat", text);
      assert.equal(sheet.value("repeat"), text);
      assert.equal(props(sheet.button("Save task")).disabled, true);
      await React.act(sheet.submit);
    }
    assert.deepEqual(sheet.creates, []);
    for (const text of ["1", String(max)]) {
      await sheet.change("repeat", text);
      assert.equal(props(sheet.button("Save task")).disabled, false);
      await React.act(sheet.submit);
      assert.equal(sheet.creates.at(-1).schedule.every_minutes, Number(text) * (unit === "hours" ? 60 : 1));
    }
  });
}

for (const action of ["Start task", "Queue task", "Save task"]) {
  test(`${action} includes the last typed Done when check exactly once`, async t => {
    const sheet = await editSheet(t, { newTask: true });
    await sheet.change("prompt", "Review the guide.");
    if (action === "Queue task") await sheet.change("after", "t1");
    if (action === "Save task") await sheet.click("Daily");
    await sheet.change("Add a check", "  All links work.  ");
    assert.equal(props(sheet.button(action)).disabled, false);
    await React.act(sheet.submit);
    assert.equal(sheet.creates.length, 1);
    assert.deepEqual(sheet.creates[0].acceptance_criteria, [{ description: "All links work.", authored_by: "user" }]);
  });
}

test("a pending check enables Save changes and survives a failed save until retried", async t => {
  const pending = deferred();
  const sheet = await editSheet(t, { pendingSave: pending });
  const text = "  The guide builds.  ";
  await sheet.change("Add a check", text);
  assert.equal(props(sheet.button("Save changes")).disabled, false);
  pending.resolve({ ok: false, status: 500, json: async () => ({ error: "Save failed" }) });
  await React.act(sheet.submit);
  const check = { description: text.trim(), authored_by: "user" };
  const expected = { expected_revision: 1, acceptance_criteria: [check] };
  assert.deepEqual(sheet.patches, [expected]);
  assert.equal(sheet.value("Add a check"), text);
  assert.equal(props(sheet.button("Save changes")).disabled, false);
  await React.act(sheet.submit);
  assert.deepEqual(sheet.patches, [expected, expected]);
  assert.equal(sheet.value("Check 1"), check.description);
  assert.equal(sheet.value("Add a check"), "");
  assert.equal(props(sheet.button("Save changes")).disabled, true);
});

test("Enter and + each add a check once and whitespace adds nothing", async t => {
  const sheet = await editSheet(t);
  const enter = () => React.act(() => props(sheet.field("Add a check")).onKeyDown({ key: "Enter", preventDefault() {} }));
  await sheet.change("Add a check", "   ");
  await enter();
  assert.equal(props(sheet.button("Save changes")).disabled, true);
  assert.equal(props(sheet.field("Add check")).disabled, true);
  assert.equal(sheet.button("Discard"), undefined);
  await sheet.change("Add a check", "No broken links");
  await enter();
  assert.equal(sheet.value("Add a check"), "");
  await sheet.change("Add a check", "No missing images");
  await React.act(() => props(sheet.field("Add check")).onClick());
  assert.equal(sheet.value("Add a check"), "");
  await sheet.change("Add a check", "   ");
  await React.act(sheet.submit);
  assert.deepEqual(sheet.patches[0].acceptance_criteria, [
    { description: "No broken links", authored_by: "user" },
    { description: "No missing images", authored_by: "user" },
  ]);
});

test("a 41st check blocks adding and saving until there is room for the pending check", async t => {
  const sheet = await editSheet(t);
  const checks = Array.from({ length: 40 }, (_, i) => ({ id: `check-${i}`, description: `Page ${i} loads`, authored_by: "rem_recommended" }));
  await sheet.refresh({ acceptance_criteria: checks });
  await sheet.change("title", "Site review");
  await sheet.change("Add a check", "Downloads work");
  await React.act(() => props(sheet.field("Add a check")).onKeyDown({ key: "Enter", preventDefault() {} }));
  assert.equal(props(sheet.field("Add check")).disabled, true);
  assert.equal(props(sheet.button("Save changes")).disabled, true);
  assert.match(sheet.document.textContent, /40 checks/);
  await React.act(sheet.submit);
  assert.deepEqual(sheet.patches, []);
  assert.equal(sheet.value("Add a check"), "Downloads work");
  await React.act(() => props(sheet.field("Remove check 1")).onClick());
  await React.act(sheet.submit);
  assert.deepEqual(sheet.patches[0].acceptance_criteria, [...checks.slice(1), { description: "Downloads work", authored_by: "user" }]);
});

test("a long check stays editable and saves in full at the 4,000 character limit", async t => {
  const sheet = await editSheet(t);
  const text = "x".repeat(3999) + "🌍";
  await sheet.change("Add a check", text + "!");
  assert.equal(props(sheet.field("Add check")).disabled, true);
  assert.match(sheet.document.textContent, /4,000 characters/);
  await React.act(sheet.submit);
  assert.deepEqual(sheet.patches, []);
  assert.equal(sheet.value("Add a check"), text + "!");
  await sheet.change("Add a check", text);
  await React.act(sheet.submit);
  assert.deepEqual(sheet.patches[0].acceptance_criteria, [{ description: text, authored_by: "user" }]);
});

test("a pending check follows the same refresh, conflict and discard rules as the list", async t => {
  const sheet = await editSheet(t);
  await sheet.change("Add a check", "No broken links");
  await sheet.refresh({ title: "Weekly docs" });
  assert.equal(sheet.value("Add a check"), "No broken links");
  await sheet.refresh({ acceptance_criteria: [{ id: "check", description: "Site builds", authored_by: "user" }] });
  assert.match(sheet.document.textContent, /Checks changed elsewhere/);
  assert.equal(props(sheet.button("Save changes")).disabled, true);
  await sheet.click("Use saved");
  assert.equal(sheet.value("Check 1"), "Site builds");
  assert.equal(sheet.value("Add a check"), "");
  await sheet.change("Add a check", "No missing images");
  await sheet.click("Discard");
  assert.equal(sheet.value("Add a check"), "");
  assert.equal(props(sheet.button("Save changes")).disabled, true);
});

test("a running task offers Save and update for a pending check alone", async t => {
  const sheet = await editSheet(t);
  await sheet.refresh({ active_run: { id: "run", state: "executing" } });
  await sheet.change("Add a check", "Links open");
  assert.equal(props(sheet.button("Save and update")).disabled, false);
  await React.act(sheet.submit);
  assert.deepEqual(sheet.patches, [{ expected_revision: 2, acceptance_criteria: [{ description: "Links open", authored_by: "user" }] }]);
});

test("renaming a refreshed task saves only the title and keeps the newer prompt and Rem", async t => {
  const sheet = await editSheet(t);
  await sheet.change("title", "Weekly docs");
  await sheet.refresh({ prompt: "Check downloads.", rem_id: "cody" });
  await React.act(sheet.submit);
  assert.deepEqual(sheet.patches, [{ expected_revision: 2, title: "Weekly docs" }]);
  assert.equal(sheet.value("prompt"), "Check downloads.");
  assert.equal(sheet.value("owner"), "cody");
  assert.equal(props(sheet.button("Save changes")).disabled, true);
});

test("a conflicting prompt stays editable through refreshes and blocks submission until resolved", async t => {
  const sheet = await editSheet(t);
  await sheet.change("prompt", "Check anchors.");
  await sheet.refresh({ prompt: "Check downloads." });
  await sheet.refresh({ title: "Release docs" });
  assert.equal(sheet.value("prompt"), "Check anchors.");
  assert.match(sheet.document.textContent, /Check downloads\./);
  assert.equal(props(sheet.button("Save changes")).disabled, true);
  await React.act(sheet.submit);
  assert.deepEqual(sheet.patches, []);
  await sheet.change("prompt", "Check anchors and downloads.");
  await sheet.click("Keep mine");
  await React.act(sheet.submit);
  assert.deepEqual(sheet.patches, [{ expected_revision: 3, prompt: "Check anchors and downloads." }]);
});

test("an untouched sheet adopts the new revision and using the saved prompt keeps other edits", async t => {
  const sheet = await editSheet(t);
  await sheet.refresh({ title: "Release docs", prompt: "Check downloads.", rem_id: "cody" });
  assert.equal(sheet.value("title"), "Release docs");
  assert.equal(sheet.value("prompt"), "Check downloads.");
  assert.equal(sheet.value("owner"), "cody");
  assert.equal(props(sheet.button("Save changes")).disabled, true);
  await sheet.change("owner", "rem");
  await sheet.change("prompt", "Check pages.");
  await sheet.refresh({ prompt: "Check links and downloads." });
  await sheet.click("Use saved");
  assert.equal(sheet.value("prompt"), "Check links and downloads.");
  await React.act(sheet.submit);
  assert.deepEqual(sheet.patches, [{ expected_revision: 3, rem_id: "rem" }]);
});

test("a poll during a rejected save still shows the conflicting saved title", async t => {
  const pending = deferred();
  const sheet = await editSheet(t, { pendingSave: pending });
  await sheet.change("title", "My title");
  let saving;
  await React.act(() => { saving = sheet.submit(); });
  assert.deepEqual(sheet.patches, [{ expected_revision: 1, title: "My title" }]);
  await sheet.refresh({ title: "Their title", prompt: "Check the release notes." });
  await React.act(async () => {
    pending.resolve({ ok: false, status: 409, json: async () => ({ error: "Revision mismatch" }) });
    await saving;
  });
  assert.equal(sheet.value("title"), "My title");
  assert.equal(sheet.value("prompt"), "Check the release notes.");
  assert.match(sheet.document.textContent, /Their title/);
  assert.equal(props(sheet.button("Save changes")).disabled, true);
  await sheet.click("Discard");
  assert.equal(sheet.value("title"), "Their title");
  assert.equal(sheet.button("Keep mine"), undefined);
});

test("matching edits and reverted fields follow the next saved revision without a conflict", async t => {
  const sheet = await editSheet(t);
  await sheet.change("title", "My title");
  await sheet.change("title", "Nightly docs");
  await sheet.change("prompt", "Check downloads.");
  await sheet.refresh({ title: "Release docs", prompt: "Check downloads." });
  assert.equal(sheet.value("title"), "Release docs");
  assert.equal(sheet.button("Keep mine"), undefined);
  assert.equal(props(sheet.button("Save changes")).disabled, true);
  await sheet.refresh({ prompt: "Check the changelog." });
  assert.equal(sheet.value("prompt"), "Check the changelog.");
  await sheet.change("title", "Weekly docs");
  await React.act(sheet.submit);
  assert.deepEqual(sheet.patches, [{ expected_revision: 3, title: "Weekly docs" }]);
});

test("a stale prompt read cannot unlock Save or turn an untouched prompt into an edit", async t => {
  let stale = true;
  const sheet = await editSheet(t, {
    readDetail: task => reply({ task: stale && task.revision === 2 ? { ...task, revision: 1, prompt: "Check links." } : task }),
  });
  await sheet.change("title", "Weekly docs");
  await sheet.refresh({ prompt: "Check downloads.", rem_id: "cody" });
  assert.equal(props(sheet.button("Save changes")).disabled, true);
  await React.act(sheet.submit);
  assert.deepEqual(sheet.patches, []);
  stale = false;
  await sheet.click("Try again");
  assert.equal(sheet.value("prompt"), "Check downloads.");
  await React.act(sheet.submit);
  assert.deepEqual(sheet.patches, [{ expected_revision: 2, title: "Weekly docs" }]);
});

test("a new repeating schedule cannot silently remove a wait added elsewhere", async t => {
  const sheet = await editSheet(t);
  await sheet.change("title", "Weekly docs");
  await sheet.click("Weekly");
  await sheet.refresh({ after: ["audit"] });
  assert.match(sheet.document.textContent, /Start after audit/);
  assert.doesNotMatch(sheet.document.textContent, /Once, right away/);
  assert.equal(props(sheet.button("Save changes")).disabled, true);
  await sheet.click("Use saved");
  await React.act(sheet.submit);
  assert.deepEqual(sheet.patches, [{ expected_revision: 2, title: "Weekly docs" }]);
});

test("resolving the title does not approve a conflicting Rem change", async t => {
  const sheet = await editSheet(t);
  await sheet.change("title", "My title");
  await sheet.change("owner", "cody");
  await sheet.refresh({ title: "Their title", rem_id: "alex" });
  await sheet.click("Keep mine");
  assert.equal(sheet.value("owner"), "cody");
  assert.equal(props(sheet.button("Save changes")).disabled, true);
  await sheet.click("Use saved");
  assert.equal(sheet.value("owner"), "alex");
  await React.act(sheet.submit);
  assert.deepEqual(sheet.patches, [{ expected_revision: 2, title: "My title" }]);
});

test("a cleared derived title stays empty through an owner refresh until typing resumes", async t => {
  const sheet = await editSheet(t);
  await sheet.refresh({ title: "Check links" });
  sheet.field("title").focus();
  await sheet.change("title", "");
  await sheet.refresh({ rem_id: "cody" });
  assert.equal(sheet.value("title"), "");
  assert.equal(sheet.value("owner"), "cody");
  assert.equal(props(sheet.button("Save changes")).disabled, true);
  await sheet.change("title", "Weekly docs");
  sheet.field("title").blur();
  await React.act(sheet.submit);
  assert.deepEqual(sheet.patches, [{ expected_revision: 3, title: "Weekly docs" }]);
});

test("a concurrent rename conflicts with a cleared derived title", async t => {
  const sheet = await editSheet(t);
  await sheet.refresh({ title: "Check links" });
  sheet.field("title").focus();
  await sheet.change("title", "");
  await sheet.refresh({ title: "Check downloads" });
  assert.equal(sheet.value("title"), "");
  assert.match(sheet.document.textContent, /Task name changed elsewhere/);
  await sheet.change("title", "Local name");
  sheet.field("title").blur();
  await React.act(sheet.submit);
  assert.deepEqual(sheet.patches, []);
  await sheet.click("Keep mine");
  await React.act(sheet.submit);
  assert.deepEqual(sheet.patches, [{ expected_revision: 3, title: "Local name" }]);
});

test("typing a second paragraph across an owner refresh keeps both newlines", async t => {
  const sheet = await editSheet(t);
  sheet.field("prompt").focus();
  await sheet.change("prompt", "Check links.\n\n");
  await sheet.refresh({ rem_id: "cody" });
  await sheet.change("prompt", sheet.value("prompt") + "Include downloads.");
  sheet.field("prompt").blur();
  await React.act(sheet.submit);
  assert.deepEqual(sheet.patches, [{ expected_revision: 2, prompt: "Check links.\n\nInclude downloads." }]);
});

test("returning to Once after a schedule conflict restores the latest saved prerequisite", async t => {
  const sheet = await editSheet(t);
  await sheet.change("title", "New title");
  await sheet.click("Weekly");
  await sheet.refresh({ after: ["audit"] });
  assert.equal(props(sheet.button("Save changes")).disabled, true);
  await sheet.refresh({ after: ["audit", "build"] });
  await sheet.click("Tu");
  await sheet.click("Daily");
  assert.equal(props(sheet.button("Save changes")).disabled, true);
  await sheet.click("Once");
  await React.act(sheet.submit);
  assert.deepEqual(sheet.patches, [{ expected_revision: 3, title: "New title" }]);
  assert.equal(elements(sheet.document).filter(node => node.getAttribute("title") === "Remove").length, 2);
});

test("an untouched repeating schedule adopts a one-time schedule and its prerequisite together", async t => {
  const sheet = await editSheet(t);
  await sheet.refresh({ schedule: { kind: "weekly" } });
  await sheet.change("title", "New title");
  await sheet.refresh({ schedule: { kind: "once" }, after: ["audit"] });
  assert.equal(props(sheet.button("Once"))["aria-checked"], true);
  assert.equal(sheet.button("Keep mine"), undefined);
  await React.act(sheet.submit);
  assert.deepEqual(sheet.patches, [{ expected_revision: 3, title: "New title" }]);
});

test("Use saved restores Once and the newer prerequisite after switching to Weekly during a Start after conflict", async t => {
  const sheet = await editSheet(t);
  await sheet.refresh({ after: ["audit"] });
  await sheet.change("title", "Review downloads");
  const remove = elements(sheet.document).find(node => node.getAttribute("title") === "Remove");
  await React.act(() => props(remove).onClick());
  await sheet.refresh({ after: ["build"] });
  assert.match(sheet.document.textContent, /Start after changed elsewhere/);
  await sheet.click("Weekly");
  assert.match(sheet.document.textContent, /Once.*Start after build/s);
  assert.equal(props(sheet.button("Save changes")).disabled, true);
  await sheet.click("Use saved");
  assert.equal(props(sheet.button("Once"))["aria-checked"], true);
  assert.ok(elements(sheet.document).some(node => node.getAttribute("aria-label") === "Stop waiting for this task"));
  await React.act(sheet.submit);
  assert.deepEqual(sheet.patches, [{ expected_revision: 3, title: "Review downloads" }]);
});

test("returning to Daily ignores inactive weekday choices and adopts a newer time before a title-only save", async t => {
  const sheet = await editSheet(t);
  await sheet.refresh({ schedule: { kind: "daily", local_time: "09:00" } });
  await sheet.click("Weekly");
  await sheet.click("Tu");
  await sheet.click("Daily");
  assert.equal(props(sheet.button("Save changes")).disabled, true);
  await sheet.change("title", "Review downloads");
  await sheet.refresh({ schedule: { kind: "daily", local_time: "12:00" } });
  const time = elements(sheet.document).find(node => node.getAttribute("type") === "time");
  assert.equal(props(time).value, "12:00");
  assert.equal(sheet.button("Keep mine"), undefined);
  await React.act(sheet.submit);
  assert.deepEqual(sheet.patches, [{ expected_revision: 3, title: "Review downloads" }]);
});

test("a weekly schedule compares the selected days regardless of the order they were picked", async t => {
  const sheet = await editSheet(t);
  const weekly = { kind: "weekly", weekdays: ["monday", "tuesday"], local_time: "09:00" };
  await sheet.refresh({ schedule: weekly });
  await sheet.click("Mo");
  await sheet.click("Mo");
  await sheet.change("title", "Weekly docs");
  await sheet.refresh({ schedule: { ...weekly, weekdays: ["friday"] } });
  assert.equal(props(sheet.button("Fr"))["aria-pressed"], true);
  await React.act(sheet.submit);
  assert.deepEqual(sheet.patches, [{ expected_revision: 3, title: "Weekly docs" }]);
});

test("changing an active time still conflicts and Use saved adopts the newer time", async t => {
  const sheet = await editSheet(t);
  const daily = { kind: "daily", local_time: "09:00" };
  await sheet.refresh({ schedule: daily });
  const time = () => elements(sheet.document).find(node => node.getAttribute("type") === "time");
  await React.act(() => props(time()).onChange({ target: { value: "10:00" } }));
  await sheet.refresh({ schedule: { ...daily, local_time: "12:00" } });
  assert.equal(props(time()).value, "10:00");
  assert.equal(props(sheet.button("Save changes")).disabled, true);
  await sheet.click("Use saved");
  assert.equal(props(time()).value, "12:00");
  await React.act(sheet.submit);
  assert.deepEqual(sheet.patches, []);
});

for (const choice of ["Keep mine", "Use saved"]) {
  test(`Start after keeps a local removal across repeated changes while Weekly is selected until ${choice}`, async t => {
    const otherTasks = ["Audit", "Build", "Publish", "Check"].map(title => ({ id: title.toLowerCase(), title }));
    const sheet = await editSheet(t, { otherTasks });
    const waits = () => elements(sheet.document).filter(node => node.getAttribute("class") === "rem-after-open").map(node => node.textContent);
    await sheet.refresh({ after: ["audit", "build"] });
    await sheet.change("title", "Review docs");
    const remove = elements(sheet.document).find(node => node.getAttribute("aria-label") === "Stop waiting for Audit");
    await React.act(() => props(remove).onClick());
    assert.deepEqual(waits(), ["Build"]);
    await sheet.refresh({ after: ["publish"] });
    assert.match(sheet.document.textContent, /Start after changed elsewhere/);
    await sheet.click("Weekly");
    await sheet.refresh({ after: ["check"] });
    await sheet.refresh({ after: ["publish", "check"] });
    assert.equal(props(sheet.button("Save changes")).disabled, true);
    assert.match(sheet.document.textContent, /Once.*Start after Publish\nCheck/s);
    assert.doesNotMatch(sheet.document.textContent, /2 conflicts/);
    await sheet.click("Once");
    assert.deepEqual(waits(), ["Build"]);
    assert.match(sheet.document.textContent, /Start after changed elsewhere/);
    assert.match(sheet.document.textContent, /Publish\nCheck/);
    assert.equal(props(sheet.button("Save changes")).disabled, true);
    await React.act(sheet.submit);
    assert.deepEqual(sheet.patches, []);

    await sheet.click(choice);
    assert.deepEqual(waits(), choice === "Keep mine" ? ["Build"] : ["Publish", "Check"]);
    await React.act(sheet.submit);
    const patch = { expected_revision: 5, title: "Review docs" };
    if (choice === "Keep mine") patch.after = ["build"];
    assert.deepEqual(sheet.patches, [patch]);
  });
}
