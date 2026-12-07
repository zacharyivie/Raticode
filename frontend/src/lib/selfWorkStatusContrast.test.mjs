import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { test } from "node:test";

// Self-work's Working and Paused show in two regions: Settings › Rem (the Rem settings
// pane, on the page's surface) and the Kanban side pane (in the project sidebar, which is
// navy in the light theme). The side pane also shows its error text. WCAG AA asks 4.5:1
// for this small text. These tests read the real stylesheets, resolve each color through
// the tokens its region sets or inherits, and measure it on the background the region
// paints, in both themes.

const SRC = path.resolve(import.meta.dirname, "..");
const read = file => fs.readFileSync(path.join(SRC, file), "utf8");
const KANBAN_CSS = read("components/Kanban.css");
const REM_HOME_CSS = read("components/RemHome.css");
const SETTINGS_CSS = read("components/SettingsPopover.css");
const INDEX_CSS = read("styles/index.css");
const AA_TEXT = 4.5;
const SIDEBAR = ":root:not(.dark) .studio-sidebar";

// Every innermost rule as { selector, body }, comments removed.
function rules(css) {
  const text = css.replace(/\/\*[\s\S]*?\*\//g, "");
  return [...text.matchAll(/([^{}]+)\{([^{}]*)\}/g)].map(match => ({ selector: match[1].trim().replace(/\s+/g, " "), body: match[2] }));
}

// Rules listing [selector] on its own or in a selector list.
function rulesFor(css, selector) {
  return rules(css).filter(rule => rule.selector.split(/\s*,\s*/).includes(selector));
}

function declaration(body, property) {
  const match = new RegExp(`(?:^|[;\\s])${property}:\\s*([^;]+);`).exec(body);
  return match ? match[1].trim() : "";
}

// What [property] is for [selector] in [css]: the last rule that declares it wins.
function declared(css, selector, property) {
  return rulesFor(css, selector).map(rule => declaration(rule.body, property)).filter(Boolean).at(-1) || "";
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

// A color as { rgb, alpha }: a hex literal, or rgb(var(--token)) with an optional alpha.
// Tailwind's own opacity variable falls back to 1, as it does when no utility sets it.
function resolve(value, palette) {
  if (value.startsWith("#")) return { rgb: hex(value), alpha: 1 };
  const match = /^rgb\(var\(--([\w-]+)\)(?:\s*\/\s*([^)]+\)?))?\)$/.exec(value.trim());
  assert.ok(match, `${value} is a hex color or rgb(var(--token))`);
  assert.ok(palette[match[1]], `--${match[1]} is set for this region`);
  const alpha = !match[2] || /^var\(--tw-[\w-]+,\s*1\)$/.test(match[2].trim()) ? 1 : Number(match[2]);
  assert.ok(alpha >= 0 && alpha <= 1, `${value} has an alpha between 0 and 1`);
  return { rgb: palette[match[1]], alpha };
}

function blend(top, alpha, bottom) {
  return top.map((channel, index) => channel * alpha + bottom[index] * (1 - alpha));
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

// Every token the rules for [selector] set, later rules over earlier ones, as the cascade does.
function tokens(selector) {
  const found = rulesFor(INDEX_CSS, selector);
  assert.ok(found.length, `index.css has a rule for ${selector}`);
  return Object.assign({}, ...found.map(rule => variables(rule.body)));
}

// The page's tokens, and the dark theme over them: a region inherits what it doesn't set.
const LIGHT = tokens(":root");
const DARK = { ...LIGHT, ...tokens(".dark") };
const LIGHT_SIDEBAR = { ...LIGHT, ...tokens(SIDEBAR) };

// Elements between the text and the region's root must not paint their own background,
// or the region's background is not the one the text sits on.
function assertNoBackground(css, selectors) {
  for (const selector of selectors) {
    for (const rule of rulesFor(css, selector)) {
      assert.equal(declaration(rule.body, "background") || declaration(rule.body, "background-color"), "", `${selector} paints no background of its own`);
    }
  }
}

const REGIONS = [
  {
    name: "Settings › Rem",
    texts: ['.kb-mode[data-mode="working"]', '.kb-mode[data-mode="paused"]'],
    background: () => declared(REM_HOME_CSS, ".rem-settings-pane", "background"),
    palettes: { light: LIGHT, dark: DARK },
    placement() {
      // SelfWorkSettings shows Working or Paused beside the Self-work switch, in the
      // folding group's trailing slot, inside the Rem settings pane.
      assert.match(read("components/SelfWorkSettings.jsx"), /<span className="kb-mode text-xs" data-mode=\{state\.mode\}>/);
      assert.match(read("components/SettingsGroup.jsx"), /settings-group-trailing/);
      const pane = read("components/RemSettingsPane.jsx");
      assert.match(pane, /<section className="rem-settings-pane settings-popover"/);
      assert.match(pane, /<SelfWorkSettings /);
      assertNoBackground(SETTINGS_CSS, [".settings-group-trailing", ".settings-group-header", ".settings-group", ".settings-group-body"]);
      assertNoBackground(REM_HOME_CSS, [".rem-settings-pane-body"]);
      // The pane sits in the Rem side pane, which sets no tokens of its own.
      for (const rule of rules(INDEX_CSS).filter(({ selector }) => selector.includes("studio-rem-pane"))) {
        assert.doesNotMatch(rule.body, /--color-/, `${rule.selector} keeps the page's tokens`);
      }
    },
  },
  {
    name: "the Kanban side pane",
    texts: ['.kb-mode[data-mode="working"]', '.kb-mode[data-mode="paused"]', ".kb-side-error"],
    // The project sidebar is bg-white, which each theme repaints as its surface.
    background: theme => declared(INDEX_CSS, theme === "light" ? ":root:not(.dark) .bg-white" : '.dark .bg-white:not([class*="dark:bg-"])', "background-color"),
    palettes: { light: LIGHT_SIDEBAR, dark: DARK },
    placement() {
      const sidebar = /className="(studio-sidebar [^"]*)"/.exec(read("components/WorkflowSidebar.jsx"));
      assert.ok(sidebar, "WorkflowSidebar renders the .studio-sidebar region");
      const classes = sidebar[1].split(/\s+/);
      assert.ok(classes.includes("bg-white") && !classes.some(name => name.startsWith("dark:bg-")), `${sidebar[1]} is painted bg-white in both themes`);
      assert.match(read("components/WorkflowSidebar.jsx"), /<CodeFileExplorer/);
      assert.match(read("components/CodeFileExplorer.jsx"), /<KanbanSidebar /);
      const side = read("components/KanbanSidebar.jsx");
      assert.match(side, /className="kb-side-error"/);
      assert.match(side, /<span className="kb-mode" data-mode=\{state\.mode\}>/);
      const section = /className="(kb-side [^"]*)"/.exec(side);
      assert.ok(section && !/\bbg-/.test(section[1]), "the side pane's panel paints no background class");
      assertNoBackground(KANBAN_CSS, [".kb-side", ".kb-card", ".kb-card h3"]);
    },
  },
];

// The ratio a text selector gets on [region] in [theme], after its opacity.
function measure(region, theme, selector, color = declared(KANBAN_CSS, selector, "color")) {
  const palette = region.palettes[theme];
  const background = resolve(region.background(theme), palette);
  assert.equal(background.alpha, 1, `${region.name} paints an opaque background`);
  const base = selector.startsWith(".kb-mode") ? declared(KANBAN_CSS, ".kb-mode", "opacity") : "";
  const opacity = Number(declared(KANBAN_CSS, selector, "opacity") || base || 1);
  assert.ok(color, `${selector} sets a color`);
  const text = resolve(color, palette);
  return contrast(blend(text.rgb, text.alpha * opacity, background.rgb), background.rgb);
}

test("the contrast math matches the WCAG reference values", () => {
  assert.equal(contrast([255, 255, 255], [0, 0, 0]).toFixed(2), "21.00");
  assert.equal(contrast([118, 118, 118], [255, 255, 255]).toFixed(2), "4.54");
});

for (const region of REGIONS) {
  test(`${region.name} shows the status text on the background measured here`, () => region.placement());

  for (const theme of ["light", "dark"]) {
    test(`${theme} ${region.texts.length === 3 ? "Working, Paused and error" : "Working and Paused"} text reach 4.5:1 in ${region.name}`, () => {
      const failing = region.texts
        .map(selector => [selector, measure(region, theme, selector)])
        .filter(([, ratio]) => ratio < AA_TEXT)
        .map(([selector, ratio]) => `${selector} is ${ratio.toFixed(2)}:1`);
      assert.deepEqual(failing, [], `${theme} text in ${region.name}`);
    });
  }
}

test("the fixed green, amber and red these replaced would fail the check", () => {
  const fixed = { '.kb-mode[data-mode="working"]': "#059669", '.kb-mode[data-mode="paused"]': "#d97706", ".kb-side-error": "#dc2626" };
  for (const [selector, color] of Object.entries(fixed)) {
    const worst = Math.min(...REGIONS.filter(region => region.texts.includes(selector))
      .flatMap(region => ["light", "dark"].map(theme => measure(region, theme, selector, color))));
    assert.ok(worst < AA_TEXT, `${selector} ${color} is ${worst.toFixed(2)}:1 at worst`);
  }
});
