import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { test } from "node:test";
import { rules } from "../lib/cssRules.testSupport.mjs";

// The Rem settings pane sits outside .rem-home, so a --rem-* tone the chat defines isn't
// there unless the pane defines it. Without one, the "Using fallback …" and "Stopped
// starting new work" boxes lost their background and colour in light and dark.

const HERE = import.meta.dirname;
const REM_HOME_CSS = fs.readFileSync(path.join(HERE, "RemHome.css"), "utf8");
const FALLBACK_JSX = fs.readFileSync(path.join(HERE, "FallbackProviders.jsx"), "utf8");

const remClasses = [...new Set([...FALLBACK_JSX.matchAll(/className="([^"]*)"/g)]
  .flatMap(match => match[1].split(/\s+/))
  .filter(name => name.startsWith("rem-")))];

const selectors = rule => rule.selector.split(",").map(part => part.trim());
const usesClass = (rule, name) => new RegExp(`\\.${name}(?![\\w-])`).test(rule.selector);

function paneVariables() {
  const defined = new Set();
  for (const rule of rules(REM_HOME_CSS)) {
    if (!selectors(rule).includes(".rem-settings-pane")) continue;
    for (const match of rule.body.matchAll(/(--rem-[\w-]+):/g)) defined.add(match[1]);
  }
  return defined;
}

test("the fallback boxes in a Rem's settings are styled by RemHome.css", () => {
  for (const name of ["rem-fallback-active", "rem-fallback-stopped", "rem-fallback-stop"]) {
    assert.ok(remClasses.includes(name), `FallbackProviders renders .${name}`);
    assert.ok(rules(REM_HOME_CSS).some(rule => usesClass(rule, name)), `RemHome.css styles .${name}`);
  }
});

test("every Rem tone the fallback boxes use is defined on the settings pane", () => {
  const defined = paneVariables();
  const used = new Set();
  for (const rule of rules(REM_HOME_CSS)) {
    if (!remClasses.some(name => usesClass(rule, name))) continue;
    for (const match of rule.body.matchAll(/var\((--rem-[\w-]+)\)/g)) used.add(match[1]);
  }
  assert.ok(used.has("--rem-attention") && used.has("--rem-attention-soft"), "the boxes use the attention tones");
  for (const name of used) assert.ok(defined.has(name), `.rem-settings-pane defines ${name}`);
});

test("the settings pane's tones come from the app palette, so they follow light and dark", () => {
  for (const rule of rules(REM_HOME_CSS)) {
    if (!selectors(rule).includes(".rem-settings-pane")) continue;
    for (const match of rule.body.matchAll(/--rem-(?:attention|success|danger)(?:-soft)?:\s*([^;]+);/g)) {
      assert.match(match[1].trim(), /^rgb\(var\(--color-[\w-]+\)\)$/, `${match[0]} uses an app palette token`);
    }
  }
});
