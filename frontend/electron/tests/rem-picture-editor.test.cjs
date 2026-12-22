// Exercise the real dialogs, keyboard focus and canvas pixels with a local Rems listing.
const { backgroundLaunch, runInBackgroundDisplay } = require("./background-display.cjs");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const fixture = `
import React from "react";
import { createRoot } from "react-dom/client";
import { flushSync } from "react-dom";
import RemsSettings, { RemProfile, useRemsListing } from "./components/RemsSettings.jsx";
import "./styles/index.css";
import "./components/SettingsPopover.css";
const pax = { id: "pax", name: "Pax", picture: "teal", picture_parts: {
  version: 1, face: "cheerful", ears: "round", fur: "teal", background: "teal"
}};
const list = window.list = { revision: 3, suggested_name: "Kit", pictures: ["teal","amber","rose","violet","lime","sky","coral","slate"],
  rems: [{ id: "rem", name: "Rem", default: true, picture: "teal" }, pax,
    { id: "former", name: "Finn", picture: "teal", removed: true }] };
window.sent = [];
window.fetch = async (url, options) => {
  if (options.body) {
    const body = JSON.parse(options.body);
    sent.push({ url, method: options.method, body });
    if (body.revision !== list.revision) return Response.json({ detail: "List changed" }, { status: 409 });
    if (options.method === "PATCH") {
      const { picture, picture_parts } = pax;
      pax.previous_picture = { picture, picture_parts };
      pax.picture = body.colour_only_picture || body.picture;
      pax.picture_parts = body.picture_parts;
    }
    list.revision++;
  }
  return Response.json(list);
};
const interval = window.setInterval;
window.setInterval = (run, ms) => ms === 10000 ? (window.refresh = run, 0) : interval(run, ms);
function Profile() {
  const { view, save } = useRemsListing();
  return view && <div data-revision={view.revision}>
    <RemProfile rem={view.rems[1]} view={view} save={change => save("pax", change)} />
  </div>;
}
const root = createRoot(document.querySelector("main"));
const capabilities = [{ id: "codex", displayName: "Codex", available: true, enabled: true,
  models: [{ id: "gpt-5.5", displayName: "GPT-5.5", defaultEffort: "medium", efforts: [{ id: "medium", displayName: "Medium" }] }] }];
window.addForm = () => flushSync(() => root.render(<RemsSettings providerState={{ capabilities }} />));
// Hidden windows can get just one frame per second. Wait for the actual
// listing or button after async writes, without relying on frame timing.
window.until = async ready => {
  for (let i = 0; i < 200 && !ready(); i++) await new Promise(resolve => setTimeout(resolve, 10));
  if (!ready()) throw new Error("Rems did not update: " + ready);
};
window.mount = () => flushSync(() => root.render(<Profile />));
window.button = label => [...document.querySelectorAll("dialog[open] button, body:not(:has(dialog[open])) button")]
  .find(node => node.textContent === label);
`;

async function buildForm(outDir) {
  const { build } = await import("vite");
  const { default: react } = await import("@vitejs/plugin-react");
  const { testViteCacheDir } = require("./test-vite-cache.cjs");
  const entry = path.resolve(__dirname, "../../src/picture-test.jsx");
  await build({
    root: path.resolve(__dirname, "../.."), configFile: false, cacheDir: testViteCacheDir(), publicDir: false, logLevel: "error",
    define: { "process.env.NODE_ENV": JSON.stringify("production") },
    plugins: [react(), { name: "picture-fixture", resolveId: id => id === entry ? id : null, load: id => id === entry ? fixture : null }],
    build: { outDir, lib: { entry, formats: ["es"], fileName: () => "form.js", cssFileName: "form" } },
  });
  fs.writeFileSync(path.join(outDir, "form.html"), `<!doctype html><meta charset="utf-8"><link rel="stylesheet" href="form.css">
    <main class="settings-popover mx-auto max-w-lg bg-surface p-6"></main><script type="module" src="form.js"></script>`);
}

async function exercise(win) {
  const page = win.webContents;
  const read = js => page.executeJavaScript(js);
  const act = js => read(`(async () => { ${js} })()`);
  const click = name => act(`button("${name}").focus(); button("${name}").click()`);
  const shot = async name => {
    const dir = process.env.RATICODE_TEST_PICTURE_SHOTS;
    if (!dir) return;
    fs.mkdirSync(dir, { recursive: true });
    // On a hidden display the compositor can be a frame behind the DOM.
    await read("new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve(true))))");
    const image = await page.capturePage();
    assert.ok(image.getSize().width > 1);
    fs.writeFileSync(path.join(dir, name + ".png"), image.toPNG());
  };
  await win.loadFile(path.join(process.env.RATICODE_PICTURE_FORM, "form.html"));
  await act('mount(); await until(() => document.querySelector("[data-revision]"))');
  assert.ok(await read('!!button("Edit picture")'), "Edit picture in an added Rem’s settings");
  await shot("desktop-settings");
  await click("Edit picture");
  assert.equal(await read('!!button("Previous picture")'), false);
  await click("Sleepy");
  await click("Cancel");
  assert.equal(await read("document.activeElement.textContent"), "Edit picture");
  await click("Edit picture");
  assert.deepEqual(await read('[...document.querySelectorAll("dialog [role=img] canvas")].map(c => c.clientWidth)'), [160, 26]);
  const pixels = () => read('[...document.querySelectorAll("dialog [role=img] canvas")].map(c => c.toDataURL())');
  const control = name => `document.querySelector('dialog button[aria-label="${name}"]')`;
  const press = name => act(`${control(name)}.click()`);
  const starting = '[role=radiogroup][aria-label="Starting pictures"]';
  const selected = () => read(`[...document.querySelectorAll('dialog [role=radiogroup]:not(${starting}) [aria-checked=true]')]
    .map(node => node.ariaLabel)`);
  const selectedPicture = () => read(`document.querySelector('dialog ${starting} [aria-checked=true]')?.textContent`);
  const match = () => read('document.querySelector("dialog [role=status]")?.textContent || ""');
  assert.equal(await match(), "", "Ignore Pax itself, removed Rems and the default Rem");
  await act(`
    list.rems.push({ id: "pip", name: "Pip", picture: "teal" });
    list.revision = 4;
    await refresh();
    await until(() => document.querySelector("[data-revision]").dataset.revision === "4");
  `);
  assert.equal(await match(), "Pip uses this picture too.", "Resolve a colour-only picture");
  await click("Pointed");
  assert.equal(await match(), "");
  await click("Round");
  assert.equal(await match(), "Pip uses this picture too.");
  await act('document.querySelector("dialog [aria-label=Background] [aria-label=Sky]").click()');
  assert.equal(await match(), "");
  assert.deepEqual(await read(`[...document.querySelectorAll('dialog ${starting} button')].map(b => b.textContent)`),
    ["Sunny", "Scout", "Dusk"]);
  let last = await pixels();
  for (const [name, values] of [
    ["Sunny", ["Cheerful", "Round", "Coral", "Lime"]],
    ["Scout", ["Curious", "Folded", "Amber", "Sky"]],
    ["Dusk", ["Sleepy", "Pointed", "Violet", "Rose"]],
  ]) {
    await click(name);
    assert.equal(await selectedPicture(), name);
    assert.deepEqual(await selected(), values);
    const next = await pixels();
    assert.equal(next.length, 2);
    assert.ok(next.every((data, i) => data !== last[i]), name);
    last = next;
  }
  await shot("desktop-starting-pictures");
  await click("Round");
  assert.deepEqual(await selected(), ["Sleepy", "Round", "Violet", "Rose"]);
  assert.equal(await selectedPicture(), undefined);
  await click("Cancel");
  assert.equal(await read("sent.length"), 0);
  await click("Edit picture");
  assert.deepEqual(await selected(), ["Cheerful", "Round", "Teal", "Teal"]);
  const roll = (target = 'button("Shuffle")', value = 0) => act(`
    const original = Math.random;
    Math.random = () => ${value};
    try { ${target}.click(); } finally { Math.random = original; }
  `);
  assert.ok(await read('button("Undo shuffle").disabled && button("Reset").disabled'));
  await click("Folded");
  const manual = await selected();
  for (const [index, part] of ["face", "ears", "fur", "background"].entries()) {
    await roll(control("Shuffle " + part));
    // Pip's colour-only teal already uses Round with these other three choices.
    const expected = manual.with(index, ["Sleepy", "Pointed", "Amber", "Amber"][index]);
    assert.deepEqual(await selected(), expected);
    await click("Undo shuffle");
    assert.deepEqual(await selected(), manual);
  }
  await press("Lock ears");
  await press("Lock fur");
  await roll();
  const shuffled = ["Sleepy", "Folded", "Teal", "Amber"];
  assert.deepEqual(await selected(), shuffled);
  const shuffledPixels = await pixels();
  await shot("desktop-shuffle");
  await roll(control("Shuffle background"));
  assert.deepEqual(await selected(), ["Sleepy", "Folded", "Teal", "Teal"]);
  await click("Undo shuffle");
  assert.deepEqual(await selected(), shuffled);
  assert.deepEqual(await pixels(), shuffledPixels);
  assert.ok(await read('button("Undo shuffle").disabled'));
  await press("Lock background");
  await press("Lock face");
  assert.ok(await read('button("Shuffle").disabled'));
  for (const part of ["face", "ears", "fur", "background"]) {
    assert.ok(await read(`${control("Shuffle " + part)}.disabled`));
    assert.equal(await read(`${control("Lock " + part)}.ariaPressed`), "true");
  }
  await shot("desktop-locked");
  await click("Reset");
  assert.deepEqual(await selected(), ["Cheerful", "Round", "Teal", "Teal"]);
  assert.ok(await read('button("Shuffle").disabled'));
  await press("Lock fur");
  await roll();
  assert.deepEqual(await selected(), ["Cheerful", "Round", "Amber", "Teal"]);
  await click("Cancel");
  assert.equal(await read("sent.length"), 0);
  await click("Edit picture");
  assert.equal(await read('document.querySelectorAll("dialog [aria-pressed=true]").length'), 0);
  assert.ok(await read('button("Undo shuffle").disabled'));
  let before = await pixels();
  assert.equal(before.length, 2);
  for (const [group, value] of [["Face", "Curious"], ["Ears", "Folded"], ["Fur", "Amber"], ["Background", "Sky"]]) {
    const selector = `[role=radiogroup][aria-label=${group}] [aria-checked=true]`;
    const key = group === "Fur" ? "ArrowRight" : "End";
    await act(`document.querySelector('${selector}').dispatchEvent(new KeyboardEvent("keydown", {key: "${key}", bubbles: true}))`);
    if (group === "Background") {
      for (let i = 0; i < 2; i++) await act('document.activeElement.dispatchEvent(new KeyboardEvent("keydown", {key: "ArrowLeft", bubbles: true}))');
    }
    assert.equal(await read("document.activeElement.ariaLabel"), value);
    assert.equal(await read(`document.querySelector('${selector}').ariaLabel`), value);
    const after = await pixels();
    assert.equal(after.length, 2);
    assert.ok(after.every((data, i) => data !== before[i]), group);
    before = after;
  }
  const parts = { version: 1, face: "curious", ears: "folded", fur: "amber", background: "sky" };
  assert.equal(await match(), "");
  await act(`
    list.rems = list.rems.slice(0, 2);
    list.rems[0].picture = "rem";
    list.rems.push({ id: "moss", name: "Moss", picture: "amber", picture_parts: ${JSON.stringify(parts)} });
    list.rems.push({ id: "ash", name: "Ash", picture: "slate",
      picture_parts: { ...list.rems[2].picture_parts, fur: "slate", background: "slate" } });
    list.revision = 5;
    await refresh();
    await until(() => document.querySelector("[data-revision]").dataset.revision === "5");
  `);
  assert.equal(await match(), "Moss uses this picture too.");
  assert.ok((await pixels()).every((pixel, i) => pixel === before[i]), "Draft pixels survived");
  await click("Sleepy");
  assert.equal(await match(), "");
  await click("Scout");
  await act('document.querySelector("dialog [aria-label=Fur] [aria-label=Rose]").click()');
  assert.equal(await match(), "");
  assert.equal(await read("sent.length"), 0);
  await click("Reset");
  // A high draw skips Ash's Slate on Slate while still changing all four parts.
  await roll('button("Shuffle")', 0.999);
  assert.deepEqual(await selected(), ["Curious", "Folded", "Slate", "Coral"]);
  assert.equal(await match(), "");
  await click("Sunny");
  await act('document.activeElement.dispatchEvent(new KeyboardEvent("keydown", {key: "ArrowRight", bubbles: true}))');
  assert.equal(await selectedPicture(), "Scout");
  assert.deepEqual(await pixels(), before);
  assert.equal(await match(), "Moss uses this picture too.");
  await shot("desktop-editor");
  await click("Save");
  await act('await until(() => button("Edit picture"))');
  assert.deepEqual(await read("sent"), [{ url: "/api/rem/rems/pax", method: "PATCH", body: { picture: "amber", picture_parts: parts, revision: 5 } }]);
  await click("Edit picture");
  assert.equal(await selectedPicture(), "Scout");
  assert.deepEqual(await pixels(), before);
  await click("Previous picture");
  assert.deepEqual(await selected(), ["Cheerful", "Round", "Teal", "Teal"]);
  assert.equal(await read("sent.length"), 1);
  await click("Cancel");
  await click("Edit picture");
  assert.deepEqual(await pixels(), before);
  assert.deepEqual(await selected(), ["Curious", "Folded", "Amber", "Sky"]);
  await click("Round");
  assert.equal(await match(), "");
  const draft = await pixels();
  await act('list.rems[1].picture_parts.face = "sleepy"; list.revision++; await refresh(); await until(() => button("Keep saved"))');
  assert.equal(await read('!!button("Save")'), false);
  assert.ok((await pixels())[2] === draft[1], "Chat preview keeps the draft");
  assert.match(await read('document.querySelector("dialog [role=img]").ariaLabel'), /Saved, sleepy/);
  await click("Reset");
  assert.deepEqual(await selected(), ["Curious", "Folded", "Amber", "Sky"]);
  await shot("desktop-conflict");
  await click("Keep saved");
  assert.equal(await read("sent.length"), 1);

  // A change after the last read rejects the stale revision and leaves the draft open.
  await click("Edit picture");
  await click("Round");
  await act('list.rems[1].picture_parts.face = "cheerful"; list.revision++');
  await click("Save");
  await act('await until(() => button("Save mine")?.disabled === false)');
  assert.equal(await read("sent[1].body.revision"), 7);
  await click("Save mine");
  await act('await until(() => button("Edit picture"))');
  assert.equal(await read("sent[2].body.revision"), 8);
  assert.equal(await read("sent[2].body.picture_parts.face"), "sleepy");

  await act('document.documentElement.classList.add("dark"); addForm(); await refresh()');
  await click("Add a Rem");
  const suggestedFur = await read('document.querySelector(".rems-picture-choice[aria-checked=true]").ariaLabel');
  await click("Edit picture");
  const suggestion = await selected();
  assert.equal(await read('!!button("Previous picture")'), false);
  assert.notEqual(suggestion[2], "Amber");
  assert.equal(suggestion[2].toLowerCase(), suggestedFur);
  assert.equal(await selectedPicture(), undefined);
  await click("Dusk");
  await click("Cancel");
  await click("Edit picture");
  assert.deepEqual(await selected(), suggestion);
  await roll();
  await click("Reset");
  assert.deepEqual(await selected(), suggestion);
  await click("Curious");
  await click("Folded");
  await act('document.querySelector("dialog [aria-label=Fur] [aria-label=Amber]").click()');
  await act('document.querySelector("dialog [aria-label=Background] [aria-label=Sky]").click()');
  await press("Lock face");
  await press("Lock background");
  assert.equal(await match(), "Moss uses this picture too.");
  await shot("desktop-new-picture");
  await act("list.revision++; await refresh()");
  await click("Use picture");
  await act("list.revision++; await refresh()");
  if (process.env.RATICODE_TEST_PICTURE_SHOTS) win.setContentSize(820, 1080);
  await shot("desktop-add");
  await click("Edit picture");
  assert.ok((await pixels()).every((pixel, i) => pixel === before[i]), "Draft pixels survived");
  await click("Cancel");
  assert.equal(await read("sent.length"), 3);
  await click("Add Kit");
  await act('await until(() => button("Add a Rem"))');
  assert.equal(await read("sent.length"), 4);
  assert.equal(await read("sent[3].method"), "POST");
  assert.equal(await read("sent[3].body.revision"), 11);
  assert.deepEqual(await read("sent[3].body.picture_parts"), parts);

  // Colour-only artwork stays distinct even when the custom picture uses the same fur.
  if (process.env.RATICODE_TEST_PICTURE_SHOTS) win.setContentSize(820, 790);
  await act(`
    delete list.rems[1].previous_picture;
    delete list.rems[1].picture_parts;
    list.revision = 13;
    mount(); await refresh(); await until(() => document.querySelector("[data-revision='13']"));
  `);
  await click("Edit picture");
  await click("Scout");
  await click("Save");
  await act('await until(() => button("Edit picture"))');
  assert.deepEqual(await read("sent[4].body"), { picture: "amber", picture_parts: parts, revision: 13 });
  await click("Edit picture");
  await click("Previous picture");
  const original = () => read('[...document.querySelectorAll("dialog [role=img] img")].map(img => img.parentElement.dataset.picture)');
  assert.deepEqual(await original(), ["amber", "amber"]);
  assert.equal(await read('button("Previous picture").ariaPressed'), "true");
  await shot("desktop-previous-colour");
  await click("Shuffle");
  await click("Undo shuffle");
  assert.deepEqual(await original(), ["amber", "amber"]);
  await click("Cancel");
  assert.equal(await read("sent.length"), 5);
  await click("Edit picture");
  assert.deepEqual(await pixels(), before);
  await click("Previous picture");
  await click("Save");
  await act('await until(() => button("Edit picture"))');
  assert.deepEqual(await read("sent[5].body"), { colour_only_picture: "amber", revision: 14 });
  await click("Edit picture");
  assert.deepEqual(await original(), ["amber", "amber"]);
  await click("Previous picture");
  assert.deepEqual(await pixels(), before);
  await act('document.documentElement.classList.remove("dark")');
  await shot("desktop-previous-custom");
  assert.equal(await read("sent.length"), 6);
  await click("Save");
  await act('await until(() => button("Edit picture"))');
  assert.deepEqual(await read("sent[6].body"), { picture: "amber", picture_parts: parts, revision: 15 });

  const round = { ...parts, ears: "round" };
  const pointed = { ...parts, ears: "pointed" };
  const addOther = (name, picture) => act(`
    list.rems.push({ id: "${name.toLowerCase()}", name: "${name}", picture: "amber", picture_parts: ${JSON.stringify(picture)} });
    list.revision++;
    await refresh();
    await until(() => Number(document.querySelector("[data-revision]").dataset.revision) === list.revision);
  `);
  await click("Edit picture");
  await addOther("Pip", round);
  assert.equal(await read('!!button("Copy from a Rem")'), false, "Only available in Add a Rem");
  assert.equal(await selectedPicture(), "Scout");
  await roll(control("Shuffle ears"));
  assert.deepEqual(await selected(), ["Curious", "Pointed", "Amber", "Sky"]);
  await click("Undo shuffle");
  for (const part of ["face", "fur", "background"]) await press("Lock " + part);
  await roll();
  assert.deepEqual(await selected(), ["Curious", "Pointed", "Amber", "Sky"]);
  assert.equal(await match(), "");
  await shot("desktop-shuffle-unused");
  await click("Undo shuffle");
  assert.deepEqual(await pixels(), before);
  await click("Round");
  assert.equal(await match(), "Pip uses this picture too.");
  await click("Reset");
  await addOther("Fern", pointed);
  await roll();
  assert.deepEqual(await selected(), ["Curious", "Round", "Amber", "Sky"]);
  assert.equal(await match(), "Pip uses this picture too.");
  await shot("desktop-shuffle-match");
  await click("Save");
  await act('await until(() => button("Edit picture"))');
  assert.deepEqual(await read("sent[7].body"), { picture: "amber", picture_parts: round, revision: 18 });

  win.setContentSize(640, 480);
  for (const zoom of [1, 1.5]) {
    page.setZoomFactor(zoom);
    await act(`await until(() => innerWidth === ${Math.round(640 / zoom)} && innerHeight === ${480 / zoom})`);
    await checkCompactEditor(win, { act, click, read, pixels, shot }, zoom === 1 ? "desktop-compact" : "desktop-zoom");
    await click("Keep saved");
    await act(`
      list.rems[1].picture_parts.face = "curious";
      list.revision++;
      await refresh();
      await until(() => Number(document.querySelector("[data-revision]").dataset.revision) === list.revision);
    `);
  }

  await checkCopyPicture(win, { act, read, click, shot, selected, pixels, match });
}

async function checkCopyPicture(win, { act, read, click, shot, selected, pixels, match }) {
  const parts = { version: 1, face: "curious", ears: "folded", fur: "amber", background: "lime" };
  const source = { id: "pax", name: "Pax", picture: "amber", picture_parts: parts, instructions: "Check releases",
    projects: ["docs"], max_threads: 7, config: { provider: "codex" }, self_work: { enabled: true } };
  await act(`
    sent.length = 0; list.revision = 4;
    const pax = ${JSON.stringify(source)};
    list.rems = [{ ...pax, id: "rem", name: "Rem", default: true }, { ...pax, id: "former", name: "Finn", removed: true },
      { id: "pip", name: "Pip", picture: "amber" }];
    addForm(); await refresh(); await until(() => document.querySelector('[data-rem-row="former"]'));
  `);
  await click("Add a Rem");
  const suggestion = await read('document.querySelector(".rems-picture-choice[aria-checked=true]").ariaLabel');
  await click("Edit picture");
  assert.equal(await read('!!button("Copy from a Rem")'), false, "No added Rem has a custom picture");
  await act(`
    list.rems.push(${JSON.stringify(source)}, { id: "moss", name: "WhiskersWithWhitePaws", picture: "slate",
      picture_parts: { ...list.rems[0].picture_parts, face: "sleepy", fur: "slate", background: "slate" } });
    list.revision++; await refresh(); await until(() => document.querySelector('[data-rem-row="pax"]'));
  `);
  assert.ok(await read('!!button("Copy from a Rem")'), "Show custom pictures in Add a Rem");
  await click("Copy from a Rem");
  assert.equal((await selected())[2].toLowerCase(), suggestion);
  assert.deepEqual(await read(`[...document.querySelectorAll('dialog [role=group] button')].map(node =>
    [node.textContent, node.querySelector('canvas')?.parentElement.dataset.picture])`), [["Pax", "amber"], ["WhiskersWithWhitePaws", "slate"]]);
  assert.ok(await read(`[...document.querySelectorAll('dialog [role=group] button')].every(node =>
    node.scrollWidth <= node.clientWidth)`), "Long names fit at 150% zoom");
  win.webContents.setZoomFactor(1);
  win.setContentSize(820, 790);
  await act('await until(() => innerWidth === 820 && innerHeight === 790)');
  await shot("desktop-copy-picture");
  await click("Pax");
  assert.deepEqual(await selected(), ["Curious", "Folded", "Amber", "Lime"]);
  assert.equal(await match(), "Pax uses this picture too.");
  await click("Cancel");
  assert.equal(await read('document.querySelector(".rems-picture-choice[aria-checked=true]").ariaLabel'), suggestion);
  await click("Edit picture");
  assert.equal((await selected())[2].toLowerCase(), suggestion);
  await click("Copy from a Rem");
  await click("Pax");
  const copied = await pixels();
  await click("Shuffle");
  assert.notDeepEqual(await pixels(), copied);
  await click("Undo shuffle");
  assert.deepEqual(await pixels(), copied);
  await click("Pointed");
  const variation = await pixels();
  assert.notDeepEqual(variation, copied);
  await shot("desktop-copy-pointed");
  await click("Use picture");
  await click("Edit picture");
  assert.deepEqual(await pixels(), variation);
  await click("Cancel");
  assert.equal(await read("sent.length"), 0);
  await click("Add Kit");
  await act('await until(() => button("Add a Rem"))');
  assert.equal(await read("sent.length"), 1);
  assert.equal(await read("sent[0].method"), "POST");
  assert.deepEqual(await read("sent[0].body"), { suggested_name: "Kit", picture: "amber",
    picture_parts: { ...parts, ears: "pointed" }, instructions: "", projects: [], max_threads: 2, config: {}, revision: 5 });
  assert.deepEqual(await read('list.rems.find(rem => rem.id === "pax")'), source);
}

async function checkCompactEditor(win, { act, click, read, pixels, shot }, prefix) {
  const page = win.webContents;
  await click("Edit picture");
  // Use Chromium's keyboard handling so Tab moves focus and scrolls the dialog.
  page.debugger.attach();
  const key = async (key, shift = false) => {
    const windowsVirtualKeyCode = { Tab: 9, Home: 36, ArrowLeft: 37, ArrowRight: 39, " ": 32 }[key];
    for (const type of ["rawKeyDown", "keyUp"]) {
      await page.debugger.sendCommand("Input.dispatchKeyEvent", { type, key, windowsVirtualKeyCode, modifiers: shift ? 8 : 0 });
    }
  };
  const checkFocus = async (name, comparing = false) => {
    const state = await act(`
      const dialog = document.querySelector("dialog[open]");
      const focused = document.activeElement;
      const previews = [...dialog.querySelectorAll("[role=img]")];
      const header = dialog.querySelector("header").getBoundingClientRect();
      const footer = dialog.querySelector("footer").getBoundingClientRect();
      const between = node => {
        const rect = node.getBoundingClientRect();
        return rect.top >= header.bottom && rect.bottom <= footer.top;
      };
      const visible = node => {
        const { left, right, top, bottom, width, height } = node.getBoundingClientRect();
        const x = (left + right) / 2;
        return width > 0 && height > 0 && left >= 0 && right <= innerWidth &&
          [top + 1, bottom - 1].every(y => node.contains(document.elementFromPoint(x, y)));
      };
      return {
        focus: focused.ariaLabel || focused.textContent,
        visible: visible(focused),
        clear: [...dialog.querySelectorAll("[role=img], [role=status], .rem-picture-actions button")].every(between)
          && [...dialog.querySelectorAll("footer button, [role=alert]")].every(visible),
        previews: previews.filter(node => {
          const art = node.querySelector("canvas");
          return visible(node) && art.clientWidth === art.parentElement.clientWidth &&
            art.clientHeight === art.parentElement.clientHeight;
        }).map(node => node.textContent),
        overflow: [dialog, ...dialog.querySelectorAll("div")].some(node => node.scrollWidth > node.clientWidth),
      };
    `);
    assert.deepEqual(state, { focus: name, visible: true, clear: true, overflow: false,
      previews: comparing ? ["Saved", "Your draft", "In chat"] : ["Preview", "In chat"] });
  };
  const tabTo = async (name, comparing) => {
    await key("Tab");
    await checkFocus(name, comparing);
  };
  // Shift+Tab from the selected face, then shuffle to enable Undo and Reset.
  await checkFocus("Curious");
  for (const name of ["Lock face", "Shuffle face", "Sunny", "Previous picture", "Shuffle"]) {
    await key("Tab", true);
    await checkFocus(name);
  }
  await shot(prefix);
  await key(" ");
  for (const name of ["Undo shuffle", "Reset", "Previous picture"]) await tabTo(name);
  for (const group of ["Starting pictures", "Face", "Ears", "Fur", "Background"]) {
    if (group !== "Starting pictures") {
      await tabTo("Shuffle " + group.toLowerCase());
      await tabTo("Lock " + group.toLowerCase());
    }
    await key("Tab");
    const choices = await read(`[...document.querySelectorAll('dialog [aria-label="${group}"] [role=radio]')]
      .map(node => node.ariaLabel || node.textContent)`);
    assert.equal(choices.length, ["Fur", "Background"].includes(group) ? 8 : 3);
    for (const [i, name] of choices.entries()) {
      const previous = group === "Background" && i > 0 ? await pixels() : null;
      await key(i === 0 ? "Home" : "ArrowRight");
      await checkFocus(name);
      if (previous) assert.ok((await pixels()).every((data, j) => data !== previous[j]), name);
    }
  }
  assert.ok(await read('document.querySelector(".rem-picture-choices").scrollTop > 0'));
  await shot(prefix + "-background");
  await tabTo("Cancel");
  await tabTo("Save");
  await key("Tab", true);
  await key("Tab", true);
  const current = await pixels();
  await act('list.rems[1].picture_parts.face = "sleepy"; list.revision++; await refresh(); await until(() => button("Keep saved"))');
  await checkFocus("Slate", true);
  const comparison = await pixels();
  assert.equal(comparison[2], current[1]);
  await key("ArrowRight");
  await checkFocus("Teal", true);
  const next = await pixels();
  assert.ok(next[0] === comparison[0] && next[1] !== comparison[1] && next[2] !== comparison[2]);
  await shot(prefix + "-comparison");
  await tabTo("Keep saved", true);
  await tabTo("Save mine", true);
  // A stale save can show both alerts while the match hint wraps.
  await act(`
    list.rems.find(rem => rem.id === "ash").name = "WhiskersWithWhitePaws";
    list.revision++;
  `);
  await key("Tab", true);
  await key("Tab", true);
  await key("ArrowLeft");
  await tabTo("Keep saved", true);
  await tabTo("Save mine", true);
  await key(" ");
  await act(`
    await until(() => document.querySelectorAll("dialog [role=alert]").length === 2);
    button("Keep saved").focus();
  `);
  await checkFocus("Keep saved", true);
  await key("Tab", true);
  await checkFocus("Slate", true);
  await shot(prefix + "-stale");
  page.debugger.detach();
}

if (process.versions.electron) {
  runInBackgroundDisplay();
  const { app, BrowserWindow } = require("electron");
  app.disableHardwareAcceleration();
  app.whenReady().then(async () => {
    const win = new BrowserWindow({ show: false, width: 820, height: 790, webPreferences: { backgroundThrottling: false } });
    win.webContents.on("console-message", event => console.log(event.message));
    await exercise(win);
    app.exit(0);
  }).catch(error => { console.error(error); app.exit(1); });
} else {
  const { test } = require("node:test");
  const { spawnSync } = require("node:child_process");
  const { tempFolder } = require("./temp-folder.cjs");
  test("Edit picture copies only custom pictures in Add a Rem and keeps keyboard previews visible at 100% and 150% zoom", async t => {
    const out = tempFolder("rem-picture-", t);
    await buildForm(out);
    const env = { ...process.env, ELECTRON_DISABLE_SANDBOX: "1", RATICODE_PICTURE_FORM: out };
    delete env.ELECTRON_RUN_AS_NODE;
    const launch = backgroundLaunch(require("electron"), ["--ozone-platform=headless", "--ozone-override-screen-size=1920,1300", "--user-data-dir=" + path.join(out, "profile"), __filename], env);
    const result = spawnSync(launch.command, launch.args, { encoding: "utf8", env: launch.env, timeout: 110000 });
    assert.equal(result.status, 0, result.stdout + result.stderr);
  });
}
