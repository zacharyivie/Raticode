import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { test } from "node:test";

// DESIGN.md's type scale ends at 10px metadata. Nothing the studio shows as text may be
// smaller: not a Tailwind text-[Npx] or text-[Nrem] class, a style={{ fontSize }} value,
// or a CSS font-size or font shorthand. The one exception is the report-theme
// miniature, a tiny picture of a printed report that is aria-hidden and never read.

const SRC = path.resolve(import.meta.dirname, "..");
const FLOOR_PX = 10;
const ROOT_PX = 16;
const CODE = /\.(?:jsx?|mjs)$/;
const ALLOWED = new Set([
  "components/ReportThemeSettings.css .mini-copy",
  "components/ReportThemeSettings.css .mini-footer",
]);

function sourceFiles(dir) {
  return fs.readdirSync(dir, { withFileTypes: true }).flatMap(entry => {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) return entry.name === "node_modules" ? [] : sourceFiles(full);
    if (/\.test\.[cm]?jsx?$/.test(entry.name)) return [];
    return CODE.test(entry.name) || entry.name.endsWith(".css") ? [full] : [];
  });
}

// A CSS length in pixels, or null for relative and computed sizes (em, %, calc()).
function pixels(value, unit) {
  const number = Number(value);
  if (unit === "px") return number;
  if (unit === "rem") return number * ROOT_PX;
  return null;
}

function lineOf(text, index) {
  return text.slice(0, index).split("\n").length;
}

// Text sizes in JavaScript: Tailwind arbitrary text sizes, inline fontSize values and
// CSS written into strings.
function codeSizes(text) {
  const found = [];
  const patterns = [
    /(?<![\w-])text-\[(?:length:)?(\d*\.?\d+)(px|rem)\]/g,
    /\bfontSize\s*:\s*["'`]?(\d*\.?\d+)(px|rem)?(?![\w.%])/g,
    /\bfont-size\s*:\s*(\d*\.?\d+)(px|rem)\b/g,
  ];
  for (const pattern of patterns) {
    for (const match of text.matchAll(pattern)) {
      found.push({ px: pixels(match[1], match[2] || "px"), line: lineOf(text, match.index), source: match[0] });
    }
  }
  return found;
}

// Each CSS declaration that sets a text size, with the selector of its rule.
function cssSizes(text) {
  const found = [];
  const withoutComments = text.replace(/\/\*[\s\S]*?\*\//g, comment => comment.replace(/[^\n]/g, " "));
  for (const rule of withoutComments.matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
    const selector = rule[1].trim().replace(/\s+/g, " ");
    const bodyStart = rule.index + rule[0].indexOf("{") + 1;
    for (const declaration of rule[2].matchAll(/(?:^|;)\s*(font-size|font)\s*:\s*([^;]+)/g)) {
      const value = declaration[2].trim();
      // The font shorthand's size is the length before the family (and before any /line-height).
      const size = declaration[1] === "font-size"
        ? /^(\d*\.?\d+)(px|rem)\b/.exec(value)
        : /(?:^|\s)(\d*\.?\d+)(px|rem)(?=\s|\/)/.exec(value);
      if (!size) continue;
      found.push({ px: pixels(size[1], size[2]), line: lineOf(withoutComments, bodyStart + declaration.index), selector, source: `${declaration[1]}: ${value}` });
    }
  }
  return found;
}

function tinyText() {
  const tiny = [];
  for (const file of sourceFiles(SRC)) {
    const relative = path.relative(SRC, file).split(path.sep).join("/");
    const text = fs.readFileSync(file, "utf8");
    const sizes = file.endsWith(".css") ? cssSizes(text) : codeSizes(text);
    for (const size of sizes) {
      if (size.px === null || size.px >= FLOOR_PX) continue;
      if (size.selector && ALLOWED.has(`${relative} ${size.selector}`)) continue;
      tiny.push(`${relative}:${size.line} ${size.selector ? `${size.selector} ` : ""}${size.source}`);
    }
  }
  return tiny;
}

test("no studio text is smaller than DESIGN.md's 10px floor", () => {
  assert.deepEqual(tinyText(), [], "Use 10px for tight metadata and 11px for supporting labels (DESIGN.md, Typography)");
});

test("the text-size scan finds each way of writing a size", () => {
  assert.deepEqual(codeSizes('className="px-1 text-[9px] md:text-[8px] text-[10px] text-[0.5rem] text-[length:9.5px]"').map(size => size.px), [9, 8, 10, 8, 9.5]);
  assert.deepEqual(codeSizes("style={{ fontSize: 9 }} style={{ fontSize: \"8.5px\" }} `font-size: 7px`").map(size => size.px), [9, 8.5, 7]);
  assert.deepEqual(codeSizes('style={{ fontSize: "1.2em" }} style={{ fontSize: "90%" }}'), []);
  // A size worked out at run time (a setting or zoom) has no literal to check.
  assert.deepEqual(codeSizes("style={{ fontSize: `${(15 * zoom) / 100}px` }} fontSize: settings.fontSize").map(size => size.px), []);
  // Tailwind's own scale and other text- utilities are not arbitrary sizes.
  assert.deepEqual(codeSizes('className="text-xs text-[#999] text-[rgb(1_2_3)] context-[9px]"'), []);
  const css = cssSizes(".a { color: red; font-size: 9px }\n.b, .c { font: 600 8.5px/1 sans-serif; }\n/* .d { font-size: 2px } */\n.e { font-size: .92em; font: inherit; }\n.f { font-size: 0.5rem; }");
  assert.deepEqual(css.map(size => [size.selector, size.px, size.line]), [[".a", 9, 1], [".b, .c", 8.5, 2], [".f", 8, 5]]);
});

test("only the aria-hidden report-theme miniature may use smaller text", () => {
  const css = fs.readFileSync(path.join(SRC, "components/ReportThemeSettings.css"), "utf8");
  const allowed = cssSizes(css).filter(size => size.px < FLOOR_PX).map(size => `components/ReportThemeSettings.css ${size.selector}`);
  assert.deepEqual(allowed.sort(), [...ALLOWED].sort());
  // The miniature's tiny copy sits inside a picture screen readers skip.
  const jsx = fs.readFileSync(path.join(SRC, "components/ReportThemeSettings.jsx"), "utf8");
  const miniature = /<span aria-hidden="true" className=\{`report-theme-paper[^>]*>([\s\S]*?)<\/span>;/.exec(jsx);
  assert.ok(miniature, "The report-theme miniature must stay aria-hidden");
  assert.match(miniature[1], /className="mini-copy"/);
  assert.match(miniature[1], /className="mini-footer"/);
});
