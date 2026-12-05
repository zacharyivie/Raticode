import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { test } from "node:test";

// In the light theme the sidebar is a dark navy region. A selected row there (Rem home,
// a Rem task, the open workflow) is painted --color-menu-active, which is lighter than
// the sidebar's own surfaces, so the region's muted, brand and danger tones lose
// contrast on it. The selected-row rule in index.css lifts those tones; these tests
// read the real CSS and hold every text tone on a selected row to 4.5:1.

const SRC = path.resolve(import.meta.dirname, "..");
const read = file => fs.readFileSync(path.join(SRC, file), "utf8");
const INDEX_CSS = read("styles/index.css");
const REM_HOME_CSS = read("components/RemHome.css");
const WORKFLOW_LIST_ITEM = read("components/WorkflowListItem.jsx");
const AA_TEXT = 4.5;
const SIDEBAR = ":root:not(.dark) .studio-sidebar";

// Every innermost rule as { selector, body }, comments removed.
function rules(css) {
  const text = css.replace(/\/\*[\s\S]*?\*\//g, "");
  return [...text.matchAll(/([^{}]+)\{([^{}]*)\}/g)].map(match => ({ selector: match[1].trim().replace(/\s+/g, " "), body: match[2] }));
}

function ruleFor(css, predicate, what) {
  const found = rules(css).filter(({ selector }) => predicate(selector));
  assert.equal(found.length, 1, `expected one rule for ${what}, found ${found.length}`);
  return found[0];
}

function hex(value) {
  const match = /^#([0-9a-f]{6})$/i.exec(value.trim());
  assert.ok(match, `${value} is a six-digit hex color`);
  return [0, 2, 4].map(start => parseInt(match[1].slice(start, start + 2), 16));
}

// Custom properties as RGB triplets, whether written "r g b" or "#rrggbb".
function variables(body) {
  const vars = {};
  for (const match of body.matchAll(/--([\w-]+):\s*([^;]+);/g)) {
    const value = match[2].trim();
    const triplet = /^(\d+)\s+(\d+)\s+(\d+)$/.exec(value);
    if (triplet) vars[match[1]] = triplet.slice(1).map(Number);
    else if (/^#[0-9a-f]{6}$/i.test(value)) vars[match[1]] = hex(value);
  }
  return vars;
}

function declaration(body, property) {
  const match = new RegExp(`(?:^|[;\\s])${property}:\\s*([^;]+);`).exec(body);
  return match ? match[1].trim() : "";
}

function luminance(rgb) {
  const [r, g, b] = rgb.map(channel => {
    const c = channel / 255;
    return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

function contrast(a, b) {
  const [light, dark] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (light + 0.05) / (dark + 0.05);
}

const isSelectedRowRule = selector => selector.startsWith(`${SIDEBAR} `) && selector.endsWith("[aria-current]");
const sidebar = variables(ruleFor(INDEX_CSS, selector => selector === SIDEBAR, "the light sidebar palette").body);
// Before the selected-row rule existed, a selected row used the sidebar's own tones.
const selectedRule = rules(INDEX_CSS).find(({ selector }) => isSelectedRowRule(selector));
const selected = { ...sidebar, ...(selectedRule ? variables(selectedRule.body) : {}) };
const remSide = variables(ruleFor(REM_HOME_CSS, selector => selector === ".rem-side", "the Rem sidebar tones").body);
const background = sidebar["color-menu-active"];

test("the contrast math matches the WCAG reference values", () => {
  assert.equal(contrast([255, 255, 255], [0, 0, 0]).toFixed(2), "21.00");
  assert.equal(contrast([118, 118, 118], [255, 255, 255]).toFixed(2), "4.54");
});

test("every selected sidebar row is painted --color-menu-active", () => {
  assert.ok(background, "the light sidebar sets --color-menu-active");
  for (const row of [".rem-side-home[aria-current]", ".rem-task-open[aria-current]"]) {
    const rule = ruleFor(REM_HOME_CSS, selector => selector === row, row);
    assert.equal(declaration(rule.body, "background"), "rgb(var(--color-menu-active))", `${row} background`);
  }
  // The open workflow is bg-indigo-50, which the light sidebar repaints as menu-active.
  assert.match(WORKFLOW_LIST_ITEM, /active\s*\?\s*"bg-indigo-50"/);
  assert.match(WORKFLOW_LIST_ITEM, /data-workflow-status=/);
  assert.match(WORKFLOW_LIST_ITEM, /role="button"[\s\S]{0,80}aria-current=\{active/);
  const indigo = ruleFor(INDEX_CSS, selector => selector === `${SIDEBAR} :is(.bg-indigo-50, .bg-indigo-100)`, "the sidebar bg-indigo-50 repaint");
  assert.deepEqual(hex(declaration(indigo.body, "background-color")), background);
});

test("the selected-row tones cover Rem home, Rem tasks and the open workflow", () => {
  assert.ok(selectedRule, "index.css has a light sidebar rule for selected rows");
  for (const row of [".rem-side-home", ".rem-task-open", '[data-workflow-status] > [role="button"]']) {
    assert.ok(selectedRule.selector.includes(row), `${selectedRule.selector} covers ${row}`);
  }
});

test("muted, brand and danger text on a selected light sidebar row reach 4.5:1", () => {
  const tones = {
    "--color-ink": selected["color-ink"],
    "--color-muted": selected["color-muted"],
    "--color-brand": selected["color-brand"],
    "--color-danger": selected["color-danger"],
    "--rem-danger": selected["rem-danger"] ?? remSide["rem-danger"],
    "--rem-attention": selected["rem-attention"] ?? remSide["rem-attention"],
  };
  const failing = Object.entries(tones)
    .map(([name, rgb]) => [name, contrast(rgb, background)])
    .filter(([, ratio]) => ratio < AA_TEXT)
    .map(([name, ratio]) => `${name} is ${ratio.toFixed(2)}:1`);
  assert.deepEqual(failing, [], "text on --color-menu-active in the light sidebar");
});

test("red status text on a selected light sidebar row reaches 4.5:1", () => {
  const rule = rules(INDEX_CSS).find(({ selector }) => selector.startsWith(`${SIDEBAR} `)
    && selector.includes("[aria-current] ") && selector.endsWith(":is(.text-red-600, .text-red-700)"));
  const plain = ruleFor(INDEX_CSS, selector => selector === `${SIDEBAR} :is(.text-red-600, .text-red-700)`, "the sidebar red text repaint");
  const red = hex(declaration((rule ?? plain).body, "color"));
  const ratio = contrast(red, background);
  assert.ok(ratio >= AA_TEXT, `text-red-700 on a selected row is ${ratio.toFixed(2)}:1`);
});
