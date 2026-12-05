import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { test } from "node:test";
import * as espree from "espree";

// The brand color has two jobs. As text (text-brand, links, tabs) it sits on the dark
// surfaces, so in the dark theme it is a lighter indigo. As a fill under white text it
// needs a darker indigo, which is --color-brand-solid (the bg-brand-solid class) with
// --color-on-brand text. White text on bg-brand would fail contrast on the lighter tone,
// and in the light sidebar, where brand is a pale lavender. These tests hold both halves.

const SRC = path.resolve(import.meta.dirname, "..");
const INDEX_CSS = path.join(SRC, "styles", "index.css");
const CODE = /\.jsx?$/;
const AA_TEXT = 4.5;

function codeFiles(dir) {
  return fs.readdirSync(dir, { withFileTypes: true }).flatMap(entry => {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) return entry.name === "node_modules" ? [] : codeFiles(full);
    return CODE.test(entry.name) ? [full] : [];
  });
}

// Every string literal and whole template literal (expressions included, so a class
// switched on inside ${...} still counts) in one file, with its line number.
function stringsIn(source) {
  const ast = espree.parse(source, { ecmaVersion: "latest", sourceType: "module", ecmaFeatures: { jsx: true }, loc: true, range: true });
  const found = [];
  const visit = node => {
    if (!node || typeof node.type !== "string") return;
    if (node.type === "Literal" && typeof node.value === "string") found.push({ text: node.value, line: node.loc.start.line });
    if (node.type === "TemplateLiteral") found.push({ text: source.slice(node.range[0], node.range[1]), line: node.loc.start.line });
    for (const [key, value] of Object.entries(node)) {
      if (key === "parent" || key === "loc" || key === "range") continue;
      if (Array.isArray(value)) value.forEach(visit);
      else if (value && typeof value === "object") visit(value);
    }
  };
  visit(ast);
  return found;
}

// Split on whitespace and JS punctuation only, so "hover:bg-brand" keeps its variant.
function classTokens(text) {
  return text.split(/[\s"'`{}()$?,;+|&=<>]+/u).filter(token => /\w/u.test(token));
}

// The class with any variant prefix (hover:, dark:, md:) taken off.
function baseClass(token) {
  return token.slice(token.lastIndexOf(":") + 1);
}

// A brand fill strong enough to carry text: bg-brand, or bg-brand/50 and above. Tints
// such as bg-brand/10 stay under ink or brand text, not white.
function isBrandFill(token) {
  const match = /^!?bg-brand(?:\/(\d+))?$/.exec(baseClass(token));
  return Boolean(match) && (match[1] === undefined || Number(match[1]) >= 50);
}

function isWhiteText(token) {
  return /^!?text-white(?:\/\d+)?$/.test(baseClass(token));
}

function whiteOnBrand(source) {
  return stringsIn(source).filter(({ text }) => {
    const tokens = classTokens(text);
    return tokens.some(isBrandFill) && tokens.some(isWhiteText);
  });
}

function themeVariables(css, selector) {
  const start = css.search(new RegExp(`^${selector.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}\\s*\\{`, "m"));
  assert.ok(start >= 0, `${selector} block is missing from index.css`);
  const body = css.slice(css.indexOf("{", start) + 1, css.indexOf("}", start));
  const vars = {};
  for (const match of body.matchAll(/--([\w-]+):\s*(\d+)\s+(\d+)\s+(\d+)\s*;/g)) vars[match[1]] = match.slice(2, 5).map(Number);
  return vars;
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

const WHITE = [255, 255, 255];

test("the finder catches white text on a brand fill with other classes between", () => {
  assert.equal(whiteOnBrand(`const a = "px-2 bg-brand font-medium text-white";`).length, 1);
  assert.equal(whiteOnBrand("const b = `rounded ${on ? \"bg-brand text-white\" : \"bg-surface\"}`;").length, 2);
  assert.equal(whiteOnBrand("const c = `${on ? \"bg-brand\" : \"bg-surface\"} px-2 text-white`;").length, 1);
  assert.equal(whiteOnBrand(`const d = <i className="hover:bg-brand hover:text-white" />;`).length, 1);
  assert.equal(whiteOnBrand(`const e = "bg-brand-solid text-on-brand";`).length, 0);
  assert.equal(whiteOnBrand(`const f = "bg-brand/10 text-white";`).length, 0);
  assert.equal(whiteOnBrand(`const g = "bg-brand text-ink"; const h = "text-white";`).length, 0);
  assert.deepEqual(classTokens("`hover:bg-brand ${a ? \"px-2\" : \"\"}`"), ["hover:bg-brand", "a", "px-2"]);
});

test("no class string puts white text on a brand fill", () => {
  const offenders = codeFiles(SRC).flatMap(file =>
    whiteOnBrand(fs.readFileSync(file, "utf8")).map(({ line }) => `${path.relative(SRC, file)}:${line}`));
  assert.deepEqual(offenders, [], "use bg-brand-solid text-on-brand for a brand fill under text");
});

for (const [theme, selector] of [["dark", ".dark"], ["light", ":root"]]) {
  test(`${theme} brand passes as text and as a fill under on-brand text`, () => {
    const css = fs.readFileSync(INDEX_CSS, "utf8");
    // The dark theme inherits what it doesn't set, such as --color-on-brand.
    const vars = { ...themeVariables(css, ":root"), ...themeVariables(css, selector) };
    for (const name of ["color-brand", "color-surface", "color-raised", "color-brand-solid", "color-on-brand"]) {
      assert.ok(vars[name], `${selector} sets --${name}`);
    }
    for (const background of ["color-surface", "color-raised"]) {
      const ratio = contrast(vars["color-brand"], vars[background]);
      assert.ok(ratio >= AA_TEXT, `${theme} --color-brand on --${background} is ${ratio.toFixed(2)}:1`);
    }
    const onBrand = contrast(vars["color-on-brand"], vars["color-brand-solid"]);
    assert.ok(onBrand >= AA_TEXT, `${theme} on-brand on --color-brand-solid is ${onBrand.toFixed(2)}:1`);
    const white = contrast(WHITE, vars["color-brand-solid"]);
    assert.ok(white >= AA_TEXT, `${theme} white on --color-brand-solid is ${white.toFixed(2)}:1`);
  });
}
