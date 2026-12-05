// The studio window's right-click menu (studio-context-menu.cjs) and the
// listener main.js puts on the studio window to pop it up.
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { parse } = require("@babel/parser");
const { studioContextMenuTemplate, spellingItems } = require("../studio-context-menu.cjs");

const ELECTRON = path.join(__dirname, "..");
const SRC = path.join(__dirname, "..", "..", "src");
const read = (file) => fs.readFileSync(file, "utf8");
const labels = (template) => template.map((item) => item.type === "separator" ? "-" : item.label);
const ALL_EDIT_FLAGS = { canUndo: true, canRedo: true, canCut: true, canCopy: true, canPaste: true, canSelectAll: true };

function recorder() {
  const calls = [];
  const record = (name) => (value) => calls.push([name, value]);
  return {
    calls,
    actions: {
      replaceMisspelling: record("replaceMisspelling"),
      addToDictionary: record("addToDictionary"),
      openLink: record("openLink"),
      copyText: record("copyText"),
    },
  };
}

test("a misspelled word lists up to five suggestions and Add to dictionary, then the field's editing items", () => {
  const { calls, actions } = recorder();
  const template = studioContextMenuTemplate({
    isEditable: true,
    misspelledWord: "recieve",
    dictionarySuggestions: ["receive", "relieve", "recede", "reprieve", "revive", "rescind"],
    editFlags: ALL_EDIT_FLAGS,
  }, actions);
  assert.deepEqual(labels(template), [
    "receive", "relieve", "recede", "reprieve", "revive", "Add to dictionary", "-",
    "Undo", "Redo", "-", "Cut", "Copy", "Paste", "Select all",
  ]);
  assert.deepEqual(calls, [], "building the menu changes nothing");
  template[0].click();
  template.find((item) => item.label === "Add to dictionary").click();
  assert.deepEqual(calls, [["replaceMisspelling", "receive"], ["addToDictionary", "recieve"]]);
});

test("a misspelled word with no suggestions says so in a disabled item", () => {
  const template = studioContextMenuTemplate({ isEditable: true, misspelledWord: "qzxv", dictionarySuggestions: [], editFlags: {} });
  assert.deepEqual(labels(template).slice(0, 2), ["No spelling suggestions", "Add to dictionary"]);
  assert.equal(template[0].enabled, false);
  assert.equal(template[0].click, undefined);
});

test("an editable field lists Undo, Redo, Cut, Copy, Paste and Select all, enabled from its edit flags", () => {
  const template = studioContextMenuTemplate({
    isEditable: true,
    selectionText: "",
    editFlags: { canUndo: false, canRedo: false, canCut: false, canCopy: false, canPaste: true, canSelectAll: true },
  });
  assert.deepEqual(labels(template), ["Undo", "Redo", "-", "Cut", "Copy", "Paste", "Select all"]);
  assert.deepEqual(template.filter((item) => item.role).map((item) => [item.role, item.enabled]), [
    ["undo", false], ["redo", false], ["cut", false], ["copy", false], ["paste", true], ["selectAll", true],
  ]);
});

test("selected read-only text, such as a Rem reply, lists only Copy", () => {
  const template = studioContextMenuTemplate({ isEditable: false, selectionText: "Rem's reply", editFlags: { canCopy: true } });
  assert.deepEqual(template, [{ role: "copy", label: "Copy" }]);
  // Whitespace alone is nothing to copy.
  assert.deepEqual(studioContextMenuTemplate({ isEditable: false, selectionText: " \n " }), []);
});

test("an http(s) link offers to open it in a new tab and copy its address", () => {
  const { calls, actions } = recorder();
  const template = studioContextMenuTemplate({ linkURL: "https://raticode.dev/docs", selectionText: "docs", editFlags: {} }, actions);
  assert.deepEqual(labels(template), ["Open link in new tab", "Copy link address", "-", "Copy"]);
  template[0].click();
  template[1].click();
  assert.deepEqual(calls, [["openLink", "https://raticode.dev/docs"], ["copyText", "https://raticode.dev/docs"]]);
  // Other schemes get no link items.
  for (const linkURL of ["javascript:alert(1)", "file:///etc/passwd", "raticode-media://x"]) {
    assert.deepEqual(studioContextMenuTemplate({ linkURL }), [], linkURL);
  }
});

test("with nothing to offer there is no menu", () => {
  assert.deepEqual(studioContextMenuTemplate({}), []);
  assert.deepEqual(studioContextMenuTemplate(undefined), []);
  assert.deepEqual(studioContextMenuTemplate({ isEditable: false, selectionText: "", linkURL: "", mediaType: "image", editFlags: ALL_EDIT_FLAGS }), []);
});

test("the integrated browser's menu uses the same spelling items", () => {
  const source = read(path.join(ELECTRON, "browser-context-menu.cjs"));
  assert.match(source, /require\("\.\/studio-context-menu\.cjs"\)/);
  assert.match(source, /template\.push\(\.\.\.spellingItems\(params,/);
  assert.doesNotMatch(source, /"No spelling suggestions"|"Add to dictionary"/, "the labels live in one place");
  assert.deepEqual(spellingItems({}, {}), []);
});

// The listener main.js gives the studio window for "context-menu", run from main.js's own source.
function mainWindowHandler(name) {
  const source = read(path.join(ELECTRON, "main.js"));
  const handlers = [];
  (function visit(node) {
    if (!node || typeof node.type !== "string") return;
    const callee = node.type === "CallExpression" ? node.callee : null;
    if (callee?.type === "MemberExpression" && callee.property.name === "on"
      && source.slice(callee.object.start, callee.object.end) === "mainWindow.webContents"
      && node.arguments[0]?.value === name) handlers.push(node.arguments[1]);
    for (const [key, value] of Object.entries(node)) {
      if (key === "loc") continue;
      if (Array.isArray(value)) value.forEach(visit);
      else if (value && typeof value === "object") visit(value);
    }
  })(parse(source, { sourceType: "module" }).program);
  assert.equal(handlers.length, 1, `main.js sets one ${name} listener on the studio window`);
  return source.slice(handlers[0].start, handlers[0].end);
}

function studioWindow() {
  const calls = [];
  const contents = {
    isDestroyed: () => false,
    replaceMisspelling: (word) => calls.push(["replaceMisspelling", word]),
    session: { addWordToSpellCheckerDictionary: (word) => calls.push(["addWord", word]) },
    send: (channel, payload) => calls.push(["send", channel, payload]),
  };
  const window = { isDestroyed: () => false, webContents: contents };
  const popups = [];
  const context = {
    window,
    studioContextMenuTemplate,
    isSafeExternalUrl: (url) => /^https?:/i.test(url),
    clipboard: { writeText: async (text) => calls.push(["clipboard", text]) },
    applicationLog: { write() {} },
    Menu: { buildFromTemplate: (template) => ({ popup: (options) => popups.push({ template, options }) }) },
    Promise,
  };
  return { calls, popups, context, window };
}

test("main.js pops up studioContextMenuTemplate's menu on the studio window and wires its items to that window", async () => {
  const main = read(path.join(ELECTRON, "main.js"));
  assert.match(main, /const \{ studioContextMenuTemplate \} = require\("\.\/studio-context-menu\.cjs"\);/);
  const { calls, popups, context, window } = studioWindow();
  const handler = vm.runInNewContext(`(${mainWindowHandler("context-menu")})`, context);

  const params = { isEditable: true, misspelledWord: "teh", dictionarySuggestions: ["the"], editFlags: ALL_EDIT_FLAGS };
  handler({}, params);
  assert.equal(popups.length, 1);
  assert.equal(popups[0].options.window, window);
  assert.deepEqual(labels(popups[0].template), labels(studioContextMenuTemplate(params)));
  popups[0].template[0].click();
  popups[0].template[1].click();
  assert.deepEqual(calls, [["replaceMisspelling", "the"], ["addWord", "teh"]]);

  calls.length = 0;
  handler({}, { linkURL: "https://example.com/a", editFlags: {} });
  const [open, copy] = popups.at(-1).template;
  open.click();
  copy.click();
  await new Promise((resolve) => setImmediate(resolve));
  // The payload object comes from main.js's own context; compare its contents.
  assert.deepEqual(JSON.parse(JSON.stringify(calls)), [["send", "gofer:browser-open-tab", { url: "https://example.com/a" }], ["clipboard", "https://example.com/a"]]);

  // Nothing to offer: no menu.
  handler({}, { isEditable: false, selectionText: "", editFlags: {} });
  assert.equal(popups.length, 2);
});

// These views show their own right-click menus. Each cancels the event, so
// Electron never sends "context-menu" for them and the studio menu stays out.
test("views with their own right-click menus cancel the event", () => {
  const owners = [
    ["components/CodeFileExplorer.jsx", "showContextMenu"], // file tree
    ["components/CodeWorkspace.jsx", "openTabMenu"], // editor tabs
    ["components/TerminalWorkspace.jsx", "openContextMenu"], // terminal
    ["components/TerminalWorkspace.jsx", "openTabMenu"],
    ["components/DagCanvas.jsx", "showNodeContextMenu"], // graph
    ["lib/useSourceControl.js", "openHistoryMenu"], // source control
    ["lib/useSourceControl.js", "openBranchMenu"],
  ];
  for (const [file, name] of owners) {
    const source = read(path.join(SRC, file));
    const start = source.indexOf(`function ${name}(event`);
    assert.ok(start >= 0, `${file} has ${name}`);
    assert.match(source.slice(start, start + 300), /event\.preventDefault\(\)/, `${file} ${name} cancels the right-click`);
  }
  // Thread list rows.
  assert.match(read(path.join(SRC, "components/ThreadSections.jsx")), /onContextMenu=\{onMenu \? event => \{ event\.preventDefault\(\);/);
  // Monaco's own menu cancels the event; the studio loads it.
  assert.match(read(path.join(SRC, "lib/monaco.js")), /editor\/contrib\/contextmenu\/browser\/contextmenu/);
});
