import { after, before, test } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import React from "react";
import { createServer } from "vite";

// A Rem's Fallback providers, and the chat's banner for a Rem whose provider broke, in a real
// React root with just enough of a DOM for react-dom. The model box keeps what is typed while
// it has focus and saves it on leaving, so clearing it never snaps back to the saved model
// (AGENTS.md: controlled inputs).

const frontendRoot = path.resolve(import.meta.dirname, "../..");
// Worktrees share node_modules with the main checkout, so keep Vite's cache apart.
const viteCacheDir = fs.mkdtempSync(path.join(os.tmpdir(), "raticode-fallbacks-vite-"));
let viteServer;
let FallbackProviders;
let ProviderFallbackBanners;

before(async () => {
  viteServer = await createServer({
    configLoader: "runner",
    appType: "custom",
    cacheDir: viteCacheDir,
    customLogger: { clearScreen() {}, error() {}, hasErrorLogged: () => false, info() {}, warn() {} },
    root: frontendRoot,
    // Only server-side loads run here, so the browser dependency scan, which can still be
    // writing to the cache folder after the server closes, is left off.
    optimizeDeps: { noDiscovery: true, include: [] },
    server: { hmr: false, middlewareMode: true, watch: null },
  });
  ({ default: FallbackProviders } = await viteServer.ssrLoadModule("/src/components/FallbackProviders.jsx"));
  ({ default: ProviderFallbackBanners } = await viteServer.ssrLoadModule("/src/components/ProviderFallbackBanners.jsx"));
});

after(async () => {
  await viteServer?.close();
  fs.rmSync(viteCacheDir, { recursive: true, force: true, maxRetries: 5, retryDelay: 100 });
});

class FakeNode {
  constructor(ownerDocument) { this.childNodes = []; this.parentNode = null; this.ownerDocument = ownerDocument; }
  appendChild(node) { return this.insertBefore(node, null); }
  insertBefore(node, before) {
    node.parentNode?.removeChild(node);
    node.parentNode = this;
    if (before) this.childNodes.splice(this.childNodes.indexOf(before), 0, node);
    else this.childNodes.push(node);
    return node;
  }
  removeChild(node) { this.childNodes = this.childNodes.filter(child => child !== node); node.parentNode = null; return node; }
  addEventListener() {}
  removeEventListener() {}
  contains(node) { for (let current = node; current; current = current.parentNode) if (current === this) return true; return false; }
  get textContent() { return this.childNodes.map(node => node.textContent).join(""); }
  set textContent(value) { this.childNodes = [new FakeText(value, this.ownerDocument)]; }
}

class FakeText extends FakeNode {
  constructor(value, ownerDocument) { super(ownerDocument); this.nodeType = 3; this.nodeName = "#text"; this.nodeValue = String(value); }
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
  setAttribute(name, value) { this.attributes[name] = String(value); if (name === "value") this.value = String(value); }
  removeAttribute(name) { delete this.attributes[name]; }
  focus() { this.ownerDocument.activeElement = this; }
  blur() { this.ownerDocument.activeElement = null; }
  get options() { return this.tagName === "SELECT" ? elements(this).filter(node => node.tagName === "OPTION") : undefined; }
  // Only the [name] selectors the components use.
  closest(selector) {
    const name = selector.match(/^\[([\w-]+)\]$/)?.[1];
    for (let at = this; at?.getAttribute; at = at.parentNode) if (name && at.getAttribute(name) !== null) return at;
    return null;
  }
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
function installDom(t) {
  const names = ["window", "document", "HTMLElement", "HTMLIFrameElement", "Node", "SVGElement", "IS_REACT_ACT_ENVIRONMENT", "navigator"];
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
  const values = { window, document, HTMLElement: FakeElement, HTMLIFrameElement: window.HTMLIFrameElement, Node: FakeNode, SVGElement: FakeElement, IS_REACT_ACT_ENVIRONMENT: true, navigator: window.navigator };
  for (const [name, value] of Object.entries(values)) Object.defineProperty(globalThis, name, { configurable: true, writable: true, value });
  return document;
}

// The props React gave an element, so a test can call its handlers as the browser would.
function reactProps(node) {
  const key = Object.keys(node).find(name => name.startsWith("__reactProps$"));
  return node[key];
}

const VIEW = { providers: [{ id: "codex", label: "Codex" }, { id: "cursor", label: "Cursor" }], defaults: { provider: "claude_code" } };

// The thread picker's catalog as the backend's snapshot sends it, checked just now so the
// picker asks no CLI again: Codex and Cursor ready with no models listed unless given.
function capability(id, displayName, extra = {}) {
  return { id, displayName, available: true, enabled: true, models: [], discoveryStatus: "ready", discoveredAt: new Date().toISOString(), ...extra };
}
const CATALOG = [capability("codex", "Codex"), capability("cursor", "Cursor")];

// Answers the picker's /provider/capabilities with `providers`; other calls get `other(url)`.
function stubCapabilities(t, providers = CATALOG, other = () => ({})) {
  return stubFetch(t, url => (url.includes("/provider/capabilities") ? { providers } : other(url)));
}

// Lets the catalog's fetch answer and React draw what it says.
const settle = () => React.act(async () => { await new Promise(resolve => setTimeout(resolve, 0)); });

test("a fallback's model box keeps a cleared draft while typing and saves once on leaving", async t => {
  let root = null;
  // Registered before the DOM goes in, so it unmounts while the DOM is still there.
  t.after(() => React.act(() => root?.unmount()));
  const document = installDom(t);
  // Codex discovers no models here, so its model is typed.
  stubCapabilities(t);
  const { createRoot } = await import("react-dom/client");
  const saved = [];
  const rem = { id: "cody-1", name: "Cody", config: { provider: "claude_code" }, fallback_providers: [{ provider: "codex", model: "gpt-5.5" }], fallback: null };
  const render = shown => React.act(async () => root.render(React.createElement(FallbackProviders, { rem: shown, view: VIEW, save: change => saved.push(change) })));
  const container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  await render(rem);
  await settle();
  const box = () => document.getElementById("rem-fallback-cody-1-0-model");
  assert.equal(box().tagName, "INPUT");
  assert.equal(box().value, "gpt-5.5");

  // Focus, clear: the box stays empty and nothing is saved yet.
  box().focus();
  await React.act(async () => reactProps(box()).onChange({ target: { value: "" } }));
  assert.equal(box().value, "");
  // The listing refreshes meanwhile with the same saved model: the draft stays.
  await render({ ...rem });
  assert.equal(box().value, "");
  // Type a new model, then leave the box: one save with the new model.
  await React.act(async () => reactProps(box()).onChange({ target: { value: "gpt-5.4-mini " } }));
  assert.equal(box().value, "gpt-5.4-mini ");
  assert.deepEqual(saved, []);
  await React.act(async () => reactProps(box()).onBlur());
  assert.deepEqual(saved, [{ fallback_providers: [{ provider: "codex", model: "gpt-5.4-mini" }] }]);

  // Cleared and left empty: the entry runs the provider's default model.
  await render({ ...rem, fallback_providers: [{ provider: "codex", model: "gpt-5.4-mini" }] });
  await React.act(async () => reactProps(box()).onChange({ target: { value: "" } }));
  await React.act(async () => reactProps(box()).onBlur());
  assert.deepEqual(saved.at(-1), { fallback_providers: [{ provider: "codex", model: "" }] });
  // Leaving without a change saves nothing more.
  await render({ ...rem, fallback_providers: [{ provider: "codex", model: "" }] });
  await React.act(async () => reactProps(box()).onBlur());
  assert.equal(saved.length, 2);
});

test("the help text and the list's size follow the backend's swap length and limit", async t => {
  let root = null;
  t.after(() => React.act(() => root?.unmount()));
  const document = installDom(t);
  stubCapabilities(t);
  const { createRoot } = await import("react-dom/client");
  const rem = { id: "cody-1", name: "Cody", config: { provider: "claude_code" }, fallback_providers: [{ provider: "codex", model: "" }], fallback: null };
  const render = view => React.act(async () => root.render(React.createElement(FallbackProviders, { rem, view, save() {} })));
  const container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  await render({ ...VIEW, fallback_hours: 6, fallback_max: 1 });
  assert.match(container.textContent, /in this order, for 6 hours,/);
  assert.doesNotMatch(container.textContent, /Add a fallback provider/, "the list is full at the backend's limit");
  // An older backend that sends neither: 4 hours and room for 5.
  await render(VIEW);
  assert.match(container.textContent, /in this order, for 4 hours,/);
  assert.match(container.textContent, /Add a fallback provider/);
});

const buttonNamed = (root, name) => elements(root).find(node => node.tagName === "BUTTON" && node.textContent === name) ?? null;

// Stands in for Raticode's API for one test: answers each call with `answer(url, init)` and
// keeps the calls.
function stubFetch(t, answer) {
  const calls = [];
  const previous = globalThis.fetch;
  t.after(() => { globalThis.fetch = previous; });
  globalThis.fetch = async (url, init = {}) => {
    calls.push({ url: String(url), method: init.method || "GET", body: init.body ? JSON.parse(init.body) : undefined });
    return { ok: true, status: 200, json: async () => answer(String(url), init) };
  };
  return calls;
}

const NOW = new Date("2026-12-11T15:00:00Z");
const STOPPED = {
  rem_id: "cody-1", kind: "stopped", provider: "claude_code", label: "Claude Code", cause: "maintenance",
  text: "Stopped starting new work: Claude Code failed because it is down for maintenance.",
  retry_at: new Date(NOW.getTime() + 20 * 60000 - 30000).toISOString(), has_fallbacks: false,
};
const RENDER_REMS = [{ id: "rem", name: "Rem", default: true }, { id: "cody-1", name: "Cody" }];

test("a stopped Rem's banner says when it tries again, and Try again now starts its self-work now", async t => {
  let root = null;
  t.after(() => React.act(() => root?.unmount()));
  const document = installDom(t);
  const calls = stubFetch(t, url => (url.includes("/rem/kanban?") ? { self_work: { settings: { revision: "r7" } } } : {}));
  const { createRoot } = await import("react-dom/client");
  const container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  const render = item => React.act(async () => root.render(React.createElement(ProviderFallbackBanners, { items: [item], rems: RENDER_REMS, filter: null, added: true, now: NOW })));
  await render(STOPPED);

  assert.match(container.textContent, /Cody's self-work stopped starting new work\. Claude Code failed because it is down for maintenance\./);
  assert.match(container.textContent, /Tries again in 20 min, or as soon as Claude Code answers\./);
  assert.ok(buttonNamed(container, "Set fallback providers"), "a Rem with no fallbacks is offered the way to set some");
  const retry = buttonNamed(container, "Try again now");
  assert.ok(retry);

  // The same change as Start now: start_now for that Rem, at the settings' current revision.
  await React.act(async () => { reactProps(retry).onClick(); });
  const sent = calls.filter(call => call.method === "PUT");
  assert.equal(sent.length, 1);
  assert.match(sent[0].url, /\/rem\/kanban\/settings\?.*rem_id=cody-1/);
  assert.deepEqual(sent[0].body, { start_now: true, expected_revision: "r7", rem_id: "cody-1" });

  // A Rem that lists fallbacks has no Set fallback providers; a signed-out one waits for a sign-in.
  await render({ ...STOPPED, has_fallbacks: true });
  assert.equal(buttonNamed(container, "Set fallback providers"), null);
  assert.ok(buttonNamed(container, "Try again now"));
  await render({ ...STOPPED, cause: "signed_out" });
  assert.match(container.textContent, /Starts again once you sign in to Claude Code\./);
  assert.doesNotMatch(container.textContent, /Tries again in/);
});

test("Set fallback providers opens that Rem's settings with its Fallback providers group open", async t => {
  let root = null;
  let paneRoot = null;
  t.after(() => React.act(() => { root?.unmount(); paneRoot?.unmount(); }));
  const document = installDom(t);
  const opened = [];
  globalThis.window.dispatchEvent = event => { opened.push({ type: event.type, detail: event.detail }); return true; };
  stubCapabilities(t);
  const scrolled = [];
  const { createRoot } = await import("react-dom/client");
  const container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  await React.act(async () => root.render(React.createElement(ProviderFallbackBanners, { items: [STOPPED], rems: RENDER_REMS, filter: null, added: true, now: NOW })));
  await React.act(async () => { reactProps(buttonNamed(container, "Set fallback providers")).onClick(); });
  assert.deepEqual(opened, [{ type: "raticode:open-rem-settings", detail: { remId: "cody-1" } }]);

  // The pane loads its listing after it opens: the group mounts later and still opens.
  const rem = { id: "cody-1", name: "Cody", config: { provider: "claude_code" }, fallback_providers: [], fallback: { kind: "stopped", text: STOPPED.text } };
  const pane = document.createElement("div");
  document.body.appendChild(pane);
  paneRoot = createRoot(pane);
  FakeElement.prototype.scrollIntoView = function scrollIntoView(options) { scrolled.push([this.getAttribute("data-settings-group"), options]); };
  t.after(() => { delete FakeElement.prototype.scrollIntoView; });
  // The group of a Rem with no swap starts folded, so only the request opens it.
  await React.act(async () => paneRoot.render(React.createElement(FallbackProviders, { rem: { ...rem, fallback: null }, view: VIEW, save() {} })));
  const group = elements(pane).find(node => node.getAttribute("data-settings-group") === "rem-cody-1-fallbacks");
  assert.equal(group.getAttribute("data-open"), "true");
  assert.deepEqual(scrolled, [["rem-cody-1-fallbacks", { block: "nearest" }]]);

  // The request is used once: folding the group keeps it folded on the next render.
  await React.act(async () => { reactProps(elements(group).find(node => node.getAttribute("data-settings-group-toggle"))).onClick(); });
  await React.act(async () => paneRoot.render(React.createElement(FallbackProviders, { rem: { ...rem, fallback: null, name: "Cody " }, view: VIEW, save() {} })));
  assert.equal(group.getAttribute("data-open"), "false");
});

test("each provider says whether it's ready, a listed one that isn't says Rem will skip it, and Add takes a ready one", async t => {
  let root = null;
  t.after(() => React.act(() => root?.unmount()));
  const document = installDom(t);
  // Codex is listed first by label but isn't ready here; Cursor is.
  stubCapabilities(t, [capability("codex", "Codex", { available: false }), capability("cursor", "Cursor")]);
  const { createRoot } = await import("react-dom/client");
  const saved = [];
  const rem = { id: "cody-1", name: "Cody", config: { provider: "claude_code" }, fallback_providers: [], fallback: null };
  const render = shown => React.act(async () => root.render(React.createElement(FallbackProviders, { rem: shown, view: VIEW, save: change => saved.push(change) })));
  const container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  await render(rem);
  await settle();

  // Add takes Cursor, the first ready provider other than Cody's own, not Codex.
  await React.act(async () => { reactProps(buttonNamed(container, "Add a fallback provider")).onClick(); });
  assert.deepEqual(saved, [{ fallback_providers: [{ provider: "cursor", model: "" }] }]);

  // With no unused ready alternative and no discovered Cursor models, the
  // other provider is only a draft. Cancel sends nothing.
  await render({ ...rem, fallback_providers: saved[0].fallback_providers });
  await React.act(async () => { reactProps(buttonNamed(container, "Add a fallback provider")).onClick(); });
  assert.equal(saved.length, 1);
  assert.equal(reactProps(document.getElementById("rem-fallback-cody-1-1-provider")).value, "codex");
  await React.act(async () => { reactProps(buttonNamed(container, "Cancel")).onClick(); });
  assert.equal(saved.length, 1);

  // Listed, Codex says it isn't ready and Cursor doesn't; each option says Ready or Unavailable.
  await render({ ...rem, fallback_providers: [{ provider: "codex", model: "" }, { provider: "cursor", model: "" }] });
  const rows = elements(container).filter(node => node.getAttribute("data-fallback-row") !== null);
  assert.match(rows[0].textContent, /Codex isn\u2019t ready on this computer, so Cody will skip it\./);
  assert.doesNotMatch(rows[1].textContent, /isn\u2019t ready/);
  // The other options say it in words; the chosen one shows only its name, so it fits closed
  // at 300 px, and the dot beside it says whether it's ready.
  const options = row => document.getElementById(`rem-fallback-cody-1-${row}-provider`).options.map(node => node.textContent);
  assert.deepEqual(options(0), ["Codex", "Cursor · Ready"]);
  assert.deepEqual(options(1), ["Codex · Unavailable", "Cursor"]);
  const dot = row => elements(rows[row]).find(node => node.getAttribute("data-fallback-readiness") !== null);
  assert.equal(dot(0).getAttribute("data-fallback-readiness"), "unavailable");
  assert.equal(dot(0).getAttribute("aria-label"), "Unavailable");
  assert.equal(dot(1).getAttribute("data-fallback-readiness"), "ready");
  assert.equal(dot(1).getAttribute("aria-label"), "Ready");
});

test("a fallback's model is picked from the provider's discovered models and saved at once", async t => {
  let root = null;
  t.after(() => React.act(() => root?.unmount()));
  const document = installDom(t);
  const models = [{ id: "default", displayName: "Default" }, { id: "gpt-5.5", displayName: "gpt-5.5" }, { id: "gpt-5.5-mini", displayName: "gpt-5.5-mini" }];
  stubCapabilities(t, [capability("codex", "Codex", { models, defaultModel: "gpt-5.5" }), capability("cursor", "Cursor")]);
  const { createRoot } = await import("react-dom/client");
  const saved = [];
  const rem = { id: "cody-1", name: "Cody", config: { provider: "claude_code" }, fallback_providers: [{ provider: "codex", model: "" }], fallback: null };
  const render = shown => React.act(async () => root.render(React.createElement(FallbackProviders, { rem: shown, view: VIEW, save: change => saved.push(change) })));
  const container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  await render(rem);
  await settle();

  const menu = () => document.getElementById("rem-fallback-cody-1-0-model");
  assert.equal(menu().tagName, "SELECT");
  assert.deepEqual(menu().options.map(node => node.textContent), ["Default model", "gpt-5.5", "gpt-5.5-mini"]);
  await React.act(async () => reactProps(menu()).onChange({ target: { value: "gpt-5.5" } }));
  assert.deepEqual(saved, [{ fallback_providers: [{ provider: "codex", model: "gpt-5.5" }] }]);

  // A saved model the list no longer has stays shown rather than turning into another one.
  await render({ ...rem, fallback_providers: [{ provider: "codex", model: "gpt-5.4" }] });
  assert.equal(menu().options.at(-1).textContent, "gpt-5.4 (not listed here)");
  // Cursor lists no models, so its model stays a typed name.
  await render({ ...rem, fallback_providers: [{ provider: "cursor", model: "" }] });
  assert.equal(menu().tagName, "INPUT");
});

test("Add never repeats the only ready alternative and waits for a distinct model before saving", async t => {
  let root = null;
  t.after(() => React.act(() => root?.unmount()));
  const document = installDom(t);
  const models = [{ id: "cli-default" }, { id: "auto" }, { id: "composer-2" }];
  stubCapabilities(t, [capability("codex", "Codex", { available: false }), capability("cursor", "Cursor", { models })]);
  const { createRoot } = await import("react-dom/client");
  const saved = [];
  const container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  const cursor = { provider: "cursor", model: "" };
  const named = { provider: "cursor", model: "composer-2" };
  const render = (list, view = VIEW) => React.act(async () => root.render(React.createElement(FallbackProviders, {
    rem: { id: "rem", name: "Rem", fallback_providers: list }, view, save: change => saved.push(change.fallback_providers),
  })));
  const click = name => React.act(async () => reactProps(buttonNamed(container, name)).onClick());
  const model = index => document.getElementById(`rem-fallback-rem-${index}-model`);
  await render([cursor]);
  await settle();
  await click("Add a fallback provider");
  assert.deepEqual(saved, []);
  assert.deepEqual(model(1).options.map(node => node.value), ["auto", "composer-2"]);
  await React.act(async () => reactProps(model(1)).onChange({ target: { value: named.model } }));
  assert.deepEqual(saved, []);
  await click("Save fallback");
  assert.deepEqual(saved, [[cursor, named]]);

  await render([cursor, named], { ...VIEW, fallback_max: 2 });
  assert.equal(buttonNamed(container, "Add a fallback provider"), null);
  assert.deepEqual(model(0).options.map(node => node.value), ["", "auto"]);
  assert.deepEqual(model(1).options.map(node => node.value), ["auto", "composer-2"]);
  // Exhausted even below the limit, and no Add for a missing listing either.
  await render([cursor, named, { ...cursor, model: "auto" }], { providers: [VIEW.providers[1]] });
  assert.equal(buttonNamed(container, "Add a fallback provider"), null);
  await render([], { providers: [] });
  assert.equal(buttonNamed(container, "Add a fallback provider"), null);
});

test("an open model list blocks duplicate typed names and a provider switch to a used default", async t => {
  let root = null;
  t.after(() => React.act(() => root?.unmount()));
  const document = installDom(t);
  stubCapabilities(t, [capability("cursor", "Cursor")]);
  const { createRoot } = await import("react-dom/client");
  const saved = [];
  const container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  const listed = [{ provider: "cursor", model: "" }, { provider: "cursor", model: "auto" }, { provider: "codex", model: "" }];
  await React.act(async () => root.render(React.createElement(FallbackProviders, {
    rem: { id: "rem", name: "Rem", fallback_providers: listed }, view: VIEW, save: change => saved.push(change.fallback_providers),
  })));
  await settle();
  const change = (field, value) => React.act(async () => reactProps(document.getElementById(`rem-fallback-rem-2-${field}`)).onChange({ target: { value } }));
  await change("provider", "cursor");
  const save = () => reactProps(buttonNamed(container, "Save fallback"));
  assert.deepEqual(saved, []);
  assert.equal(save().disabled, true);
  await change("model", " cli-default ");
  assert.equal(save().disabled, true);
  await change("model", " auto ");
  assert.equal(save().disabled, true);
  await change("model", " composer-2 ");
  assert.equal(save().disabled, false);
  await React.act(async () => save().onClick());
  assert.deepEqual(saved, [[...listed.slice(0, 2), { provider: "cursor", model: "composer-2" }]]);
});

for (const scenario of ["unset work provider", "signed-out Codex", "sign-in hold"]) {
  test(`Add skips Codex for ${scenario} and picks ready Cursor`, async t => {
    let root;
    t.after(() => React.act(() => root?.unmount()));
    const document = installDom(t);
    stubCapabilities(t, [
      capability("codex", "Codex", { discoveryStatus: scenario === "signed-out Codex" ? "unauthenticated" : "ready" }),
      capability("cursor", "Cursor"),
    ]);
    const { createRoot } = await import("react-dom/client");
    const container = document.createElement("div");
    document.body.appendChild(container);
    root = createRoot(container);
    const saved = [];
    const rem = { id: "rem", name: "Rem", fallback_providers: [] };
    const view = { ...VIEW, defaults: scenario === "unset work provider" ? {} : VIEW.defaults,
      fallback_readiness: scenario === "sign-in hold" ? { codex: false, cursor: true } : {} };
    await React.act(async () => root.render(React.createElement(FallbackProviders, { rem, view, save: change => saved.push(change) })));
    await settle();
    await React.act(async () => reactProps(buttonNamed(container, "Add a fallback provider")).onClick());
    assert.deepEqual(saved, [{ fallback_providers: [{ provider: "cursor", model: "" }] }]);
  });
}

test("manual Add only offers a distinct named work model, including for typed names", async t => {
  let root;
  t.after(() => React.act(() => root?.unmount()));
  const document = installDom(t);
  stubCapabilities(t, [capability("codex", "Codex", { models: [{ id: "gpt-5.5" }, { id: "gpt-5.4" }] }), capability("cursor", "Cursor")]);
  const { createRoot } = await import("react-dom/client");
  const container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  const saved = [];
  const render = (provider, model) => React.act(async () => root.render(React.createElement(FallbackProviders, {
    key: provider, rem: { id: "rem", name: "Rem", config: { provider, model }, fallback_providers: [] },
    view: { ...VIEW, providers: VIEW.providers.filter(item => item.id === provider) }, save: change => saved.push(change),
  })));
  const click = label => React.act(async () => reactProps(buttonNamed(container, label)).onClick());
  const field = () => document.getElementById("rem-fallback-rem-0-model");
  await render("codex", "gpt-5.5");
  await settle();
  await click("Add a fallback provider");
  assert.deepEqual(saved, []);
  assert.deepEqual(field().options.map(item => item.value), ["gpt-5.4"]);
  await click("Save fallback");
  assert.deepEqual(saved, [{ fallback_providers: [{ provider: "codex", model: "gpt-5.4" }] }]);
  await render("cursor", "auto");
  await click("Add a fallback provider");
  for (const value of ["", " cli-default ", " auto ", "composer-2"]) {
    await React.act(async () => reactProps(field()).onChange({ target: { value } }));
    assert.equal(reactProps(buttonNamed(container, "Save fallback")).disabled, value !== "composer-2");
  }
  await click("Save fallback");
  assert.deepEqual(saved[1], { fallback_providers: [{ provider: "cursor", model: "composer-2" }] });
});

test("partial overrides and provider defaults exclude only the effective work model", async t => {
  let root;
  t.after(() => React.act(() => root?.unmount()));
  const document = installDom(t);
  stubCapabilities(t, [capability("codex", "Codex", {
    models: [{ id: "gpt-5.5" }, { id: "gpt-5.4" }], defaultModel: "gpt-5.4", defaultModelOverride: "gpt-5.4",
  })]);
  const { createRoot } = await import("react-dom/client");
  const container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  const view = { providers: VIEW.providers.slice(0, 1), defaults: { provider: "codex", model: "gpt-5.5" } };
  const click = label => React.act(async () => reactProps(buttonNamed(container, label)).onClick());
  // Older listings send only raw overrides. A current listing also resolves the provider's default.
  for (const [key, config, workModel, allowed] of [
    ["same provider", { provider: "codex", model: "" }, undefined, "gpt-5.4"],
    ["model only", { model: "gpt-5.4" }, undefined, "gpt-5.5"],
    ["provider default", { model: "cli-default" }, "gpt-5.4", "gpt-5.5"],
    ["older default", { model: "cli-default" }, undefined, "gpt-5.5"],
    ["new provider default", { model: "cli-default" }, "gpt-5.5", "gpt-5.4"],
  ]) {
    const saved = [];
    const rem = { id: "pax", name: "Pax", config, work_model: workModel, fallback_providers: [] };
    await React.act(async () => root.render(React.createElement(FallbackProviders, {
      key, rem, view, save: change => saved.push(change),
    })));
    await settle();
    await click("Add a fallback provider");
    assert.deepEqual(saved, [], key);
    const field = document.getElementById("rem-fallback-pax-0-model");
    assert.deepEqual(field.options.map(item => item.value), [allowed], key);
    await click("Save fallback");
    assert.deepEqual(saved, [{ fallback_providers: [{ provider: "codex", model: allowed }] }], key);
  }
});
