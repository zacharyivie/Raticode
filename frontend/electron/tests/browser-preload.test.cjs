const assert = require("node:assert/strict");
const Module = require("node:module");
const test = require("node:test");

// What a website tab may send to the main process through browser-preload.cjs:
// only real user input, only links that should leave the page, Backspace outside
// text fields, and a bounded description of the right-clicked element.
const PRELOAD_PATH = require.resolve("../browser-preload.cjs");

const LINK = "gofer:browser-link-clicked";
const NAVIGATION = "gofer:browser-navigation";
const ZOOM = "gofer:browser-zoom";
const CONTEXT_ELEMENT = "gofer:browser-context-element";
const CHANNELS = [LINK, NAVIGATION, ZOOM, CONTEXT_ELEMENT];

// Load the real preload with a stand-in electron module and a window of its own.
// The handlers read `window` when an event arrives, so it stays in place until the
// test ends.
function loadPreload(t, { href = "https://example.com/page", frames = {} } = {}) {
  const sent = [];
  const handlers = new Map();
  const electron = {
    contextBridge: { executeInMainWorld: () => {} },
    ipcRenderer: { send: (channel, payload) => sent.push({ channel, payload }) },
  };
  const ownWindow = {
    location: { href },
    frames,
    addEventListener(type, handler) {
      if (!handlers.has(type)) handlers.set(type, []);
      handlers.get(type).push(handler);
    },
  };
  const hadWindow = Object.hasOwn(globalThis, "window");
  const previousWindow = globalThis.window;
  globalThis.window = ownWindow;
  t.after(() => {
    if (hadWindow) globalThis.window = previousWindow;
    else delete globalThis.window;
  });
  const originalLoad = Module._load;
  t.mock.method(Module, "_load", function load(request, ...rest) {
    return request === "electron" ? electron : originalLoad.call(this, request, ...rest);
  });
  delete require.cache[PRELOAD_PATH];
  try {
    require(PRELOAD_PATH);
  } finally {
    delete require.cache[PRELOAD_PATH];
    t.mock.restoreAll();
  }
  const fire = (type, fields = {}) => {
    const event = fakeEvent(fields);
    for (const handler of handlers.get(type) || []) handler(event);
    return event;
  };
  return { sent, fire, handlers };
}

function fakeEvent({ path = [], ...fields } = {}) {
  return {
    isTrusted: true,
    defaultPrevented: false,
    button: 0,
    altKey: false,
    ctrlKey: false,
    metaKey: false,
    shiftKey: false,
    repeat: false,
    composedPath: () => path,
    preventDefault() { this.defaultPrevented = true; },
    stopPropagation() {},
    ...fields,
  };
}

// A link as the page holds it: `href` is the attribute, `resolved` is anchor.href.
function anchor(href, { resolved = href, target, download = false } = {}) {
  const attributes = { href };
  if (target !== undefined) attributes.target = target;
  if (download) attributes.download = "";
  return {
    tagName: "A",
    nodeType: 1,
    href: resolved,
    getAttribute: (name) => attributes[name] ?? null,
    hasAttribute: (name) => Object.hasOwn(attributes, name),
  };
}

function element(tagName, { id = "", classes = [], parent = null, ...rest } = {}) {
  return {
    nodeType: 1,
    tagName: tagName.toUpperCase(),
    id,
    classList: classes,
    parentElement: parent,
    getAttribute: () => null,
    closest: () => null,
    ...rest,
  };
}

function clickLink(fire, link, fields = {}) {
  return fire("click", { path: [link, element("body")], ...fields });
}

test("the preload listens for the five kinds of input a website tab can send", (t) => {
  const { handlers, fire, sent } = loadPreload(t);
  for (const type of ["click", "auxclick", "wheel", "keydown", "contextmenu"]) {
    assert.equal(handlers.get(type)?.length, 1, type);
    fire(type);
  }
  // An empty event sends only an empty description: there is no element to describe.
  assert.deepEqual(sent, [{ channel: CONTEXT_ELEMENT, payload: null }]);
});

test("a plain left click on a website link stays in the page", (t) => {
  const { fire, sent } = loadPreload(t);
  const event = clickLink(fire, anchor("https://example.org/next"));
  assert.deepEqual(sent, []);
  assert.equal(event.defaultPrevented, false);
});

test("Ctrl and Meta clicks open the link in a background tab", (t) => {
  for (const modifier of ["ctrlKey", "metaKey"]) {
    const { fire, sent } = loadPreload(t);
    const event = clickLink(fire, anchor("https://example.org/next"), { [modifier]: true });
    assert.deepEqual(sent, [{ channel: LINK, payload: { url: "https://example.org/next", disposition: "background" } }]);
    assert.equal(event.defaultPrevented, true);
  }
});

test("a middle click opens a background tab and other auxiliary buttons do nothing", (t) => {
  const { fire, sent } = loadPreload(t);
  const link = anchor("https://example.org/next");
  fire("auxclick", { button: 1, path: [link] });
  fire("auxclick", { button: 2, path: [link] });
  fire("click", { button: 1, ctrlKey: true, path: [link] });
  assert.deepEqual(sent, [{ channel: LINK, payload: { url: "https://example.org/next", disposition: "background" } }]);
});

test("Shift click, Ctrl+Shift click and target=_blank open a foreground tab", (t) => {
  const cases = [
    [anchor("https://example.org/a"), { shiftKey: true }],
    [anchor("https://example.org/b"), { shiftKey: true, ctrlKey: true }],
    [anchor("https://example.org/c", { target: "_blank" }), {}],
    [anchor("https://example.org/d", { target: " _BLANK " }), {}],
    [anchor("https://example.org/e", { target: "elsewhere" }), {}],
  ];
  const { fire, sent } = loadPreload(t);
  for (const [link, fields] of cases) clickLink(fire, link, fields);
  assert.deepEqual(sent.map(({ payload }) => payload), [
    { url: "https://example.org/a", disposition: "foreground" },
    { url: "https://example.org/b", disposition: "foreground" },
    { url: "https://example.org/c", disposition: "foreground" },
    { url: "https://example.org/d", disposition: "foreground" },
    { url: "https://example.org/e", disposition: "foreground" },
  ]);
});

test("a link into a named frame on the page, or to _self/_parent/_top, stays in the page", (t) => {
  const { fire, sent } = loadPreload(t, { frames: { viewer: {} } });
  for (const target of ["viewer", "_self", "_parent", "_top", ""]) {
    clickLink(fire, anchor("https://example.org/doc", { target }));
  }
  assert.deepEqual(sent, []);
});

test("javascript: and download links send nothing even with Ctrl or a middle click", (t) => {
  const { fire, sent } = loadPreload(t);
  const script = anchor("javascript:alert(1)");
  const download = anchor("https://example.org/file.zip", { download: true });
  const data = anchor("data:text/html,hi");
  for (const link of [script, download, data]) {
    clickLink(fire, link, { ctrlKey: true });
    clickLink(fire, link, { shiftKey: true });
    fire("auxclick", { button: 1, path: [link] });
  }
  const blank = anchor("javascript:void(0)", { target: "_blank" });
  clickLink(fire, blank);
  assert.deepEqual(sent, []);
});

test("a link reached through a nested element or an image map area is found", (t) => {
  const { fire, sent } = loadPreload(t);
  const link = anchor("https://example.org/a");
  const area = { ...anchor("https://example.org/b"), tagName: "AREA" };
  fire("click", { ctrlKey: true, path: [element("span"), link, element("body")] });
  fire("click", { ctrlKey: true, path: [area] });
  fire("click", { ctrlKey: true, path: [element("span"), element("body")] });
  assert.deepEqual(sent.map(({ payload }) => payload.url), ["https://example.org/a", "https://example.org/b"]);
});

test("a page that already handled the click keeps it", (t) => {
  const { fire, sent } = loadPreload(t);
  clickLink(fire, anchor("https://example.org/a"), { ctrlKey: true, defaultPrevented: true });
  assert.deepEqual(sent, []);
});

test("from a file: preview, website and //host links leave the preview and a same-document anchor does not", (t) => {
  const page = "file:///home/user/site/index.html";
  const { fire, sent } = loadPreload(t, { href: `${page}#top` });
  clickLink(fire, anchor("https://example.org/docs"));
  clickLink(fire, anchor("//cdn.example.org/lib.js", { resolved: "file://cdn.example.org/lib.js" }));
  clickLink(fire, anchor(" //cdn.example.org/two ", { resolved: "file://cdn.example.org/two" }));
  clickLink(fire, anchor("#section", { resolved: `${page}#section` }));
  clickLink(fire, anchor(page, { resolved: `${page}#other` }));
  clickLink(fire, anchor("other.html", { resolved: "file:///home/user/site/other.html" }));
  assert.deepEqual(sent.map(({ payload }) => payload), [
    { url: "https://example.org/docs", disposition: "foreground" },
    { url: "https://cdn.example.org/lib.js", disposition: "foreground" },
    { url: "https://cdn.example.org/two", disposition: "foreground" },
    { url: "file:///home/user/site/other.html", disposition: "foreground" },
  ]);
});

test("on a website, a //host link keeps the address the page resolved", (t) => {
  const { fire, sent } = loadPreload(t, { href: "http://example.com/" });
  clickLink(fire, anchor("//cdn.example.org/x", { resolved: "http://cdn.example.org/x" }), { ctrlKey: true });
  assert.deepEqual(sent.map(({ payload }) => payload.url), ["http://cdn.example.org/x"]);
});

test("Backspace on the page goes back", (t) => {
  const { fire, sent } = loadPreload(t);
  const event = fire("keydown", { key: "Backspace", path: [element("body"), element("html")] });
  assert.deepEqual(sent, [{ channel: NAVIGATION, payload: { action: "back" } }]);
  assert.equal(event.defaultPrevented, true);
});

test("Backspace in a text field, a contenteditable, with a modifier or held down does not go back", (t) => {
  const { fire, sent } = loadPreload(t);
  for (const tag of ["input", "select", "textarea"]) {
    fire("keydown", { key: "Backspace", path: [element(tag), element("body")] });
  }
  fire("keydown", { key: "Backspace", path: [element("span"), element("div", { isContentEditable: true })] });
  for (const modifier of ["altKey", "ctrlKey", "metaKey", "shiftKey"]) {
    fire("keydown", { key: "Backspace", [modifier]: true, path: [element("body")] });
  }
  fire("keydown", { key: "Backspace", repeat: true, path: [element("body")] });
  fire("keydown", { key: "Backspace", defaultPrevented: true, path: [element("body")] });
  fire("keydown", { key: "Delete", path: [element("body")] });
  assert.deepEqual(sent, []);
});

test("Ctrl+wheel zooms in for wheel up and out for wheel down", (t) => {
  const { fire, sent } = loadPreload(t);
  const zoomIn = fire("wheel", { ctrlKey: true, deltaY: -100 });
  fire("wheel", { ctrlKey: true, deltaY: 3 });
  fire("wheel", { metaKey: true, deltaY: -1 });
  assert.deepEqual(sent, [
    { channel: ZOOM, payload: { direction: 1 } },
    { channel: ZOOM, payload: { direction: -1 } },
    { channel: ZOOM, payload: { direction: 1 } },
  ]);
  assert.equal(zoomIn.defaultPrevented, true);
});

test("a wheel without Ctrl, with Alt, with no vertical movement or already handled does not zoom", (t) => {
  const { fire, sent } = loadPreload(t);
  const plain = fire("wheel", { deltaY: -100 });
  fire("wheel", { ctrlKey: true, altKey: true, deltaY: -100 });
  fire("wheel", { ctrlKey: true, deltaY: 0 });
  fire("wheel", { ctrlKey: true, deltaY: -100, defaultPrevented: true });
  assert.deepEqual(sent, []);
  assert.equal(plain.defaultPrevented, false);
});

test("a right click describes the element with its tag, path and attributes", (t) => {
  const { fire, sent } = loadPreload(t);
  const attributes = { role: "button", "aria-label": "Save", alt: "", title: "Save file" };
  const main = element("main", { id: "content", classes: ["a"], parent: element("body") });
  const card = element("div", { classes: ["card", "wide", "dark", "fourth"], parent: main });
  const target = element("img", {
    parent: card,
    getAttribute: (name) => attributes[name] ?? null,
    closest: (selector) => (selector === "a[href]" ? { href: "https://example.org/a" } : null),
    currentSrc: "https://example.org/pic.webp",
    src: "https://example.org/pic.png",
    innerText: "  Save  ",
    outerHTML: "<img>",
  });
  const event = fire("contextmenu", { path: [target, card, main] });
  assert.deepEqual(sent, [{
    channel: CONTEXT_ELEMENT,
    payload: {
      tag: "img",
      path: "main#content.a > div.card.wide.dark > img",
      role: "button",
      label: "Save",
      alt: "",
      title: "Save file",
      href: "https://example.org/a",
      src: "https://example.org/pic.webp",
      text: "Save",
      html: "<img>",
    },
  }]);
  // The page's own menu is not blocked.
  assert.equal(event.defaultPrevented, false);
});

test("the right-click path stops at six parts, and a text node is described by its element", (t) => {
  const { fire, sent } = loadPreload(t);
  let parent = null;
  for (const tag of ["html", "body", "div", "section", "article", "ul", "li"]) parent = element(tag, { parent });
  const span = element("span", { parent, textContent: "deep" });
  fire("contextmenu", { path: [{ nodeType: 3, parentElement: span }] });
  assert.equal(sent[0].payload.tag, "span");
  assert.equal(sent[0].payload.path, "div > section > article > ul > li > span");
  assert.equal(sent[0].payload.text, "deep");
});

test("the right-click text and html stop at 8,000 characters", (t) => {
  const { fire, sent } = loadPreload(t);
  const target = element("p", { innerText: `  ${"t".repeat(9000)}  `, outerHTML: `<p>${"h".repeat(9000)}</p>` });
  fire("contextmenu", { path: [target] });
  const { text, html } = sent[0].payload;
  assert.equal(text, "t".repeat(8000));
  assert.equal(html.length, 8000);
  assert.ok(html.startsWith("<p>hhh"));
});

test("a page's huge ids, classes and attributes are cut before the right-click crosses to the app", (t) => {
  const { fire, sent } = loadPreload(t);
  const huge = (letter) => letter.repeat(1_000_000);
  const attributes = { role: huge("r"), "aria-label": huge("l"), alt: huge("a"), title: huge("t") };
  let parent = null;
  for (let level = 0; level < 6; level += 1) {
    parent = element("div", { classes: [huge("c"), huge("d"), huge("e")], parent });
  }
  const target = element("img", {
    id: huge("i"),
    parent,
    getAttribute: (name) => attributes[name] ?? null,
    closest: (selector) => (selector === "a[href]" ? { href: `https://example.org/${huge("h")}` } : null),
    currentSrc: `data:image/png;base64,${huge("s")}`,
  });
  fire("contextmenu", { path: [target] });
  const payload = sent[0].payload;
  // The same limits browser-guest.cjs keeps, so what crosses is never larger than what's kept.
  const limits = { tag: 40, path: 500, role: 100, label: 500, alt: 500, title: 500, href: 2000, src: 2000, text: 8000, html: 8000 };
  for (const [key, limit] of Object.entries(limits)) {
    assert.ok(payload[key].length <= limit, `${key} is ${payload[key].length} characters`);
  }
  assert.ok(payload.path.startsWith(`img#${"i".repeat(100)}`), "the id stays readable, cut to 100 characters");
  assert.equal(payload.role, "r".repeat(100));
  assert.ok(payload.href.startsWith("https://example.org/hhh"));
  const total = Object.values(payload).reduce((sum, value) => sum + value.length, 0);
  assert.ok(total < 25_000, `${total} characters crossed`);
});

test("events a page script made up (isTrusted false) send nothing", (t) => {
  const { fire, sent } = loadPreload(t, { href: "file:///home/user/site/index.html" });
  const link = anchor("https://example.org/next", { target: "_blank" });
  const untrusted = { isTrusted: false };
  const events = [
    fire("click", { ...untrusted, path: [link] }),
    fire("click", { ...untrusted, ctrlKey: true, path: [link] }),
    fire("click", { ...untrusted, shiftKey: true, path: [link] }),
    fire("auxclick", { ...untrusted, button: 1, path: [link] }),
    fire("wheel", { ...untrusted, ctrlKey: true, deltaY: -100 }),
    fire("keydown", { ...untrusted, key: "Backspace", path: [element("body")] }),
    fire("contextmenu", { ...untrusted, path: [element("p", { innerText: "secret" })] }),
  ];
  // Nothing on any of the four channels, and the page keeps every event.
  assert.deepEqual(sent.filter(({ channel }) => CHANNELS.includes(channel)), []);
  assert.deepEqual(sent, []);
  assert.ok(events.every((event) => !event.defaultPrevented));
});
