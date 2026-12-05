// Faint text in Kanban and Posts (all render inside .oh) must stay readable:
// WCAG AA asks 4.5:1 for normal-size text, and faint text is mostly 11-11.5px.
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";

const css = fs.readFileSync(new URL("../components/TicketBoard.css", import.meta.url), "utf8");

function tokens(selector) {
  const start = css.search(new RegExp(`^${selector.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}\\s*\\{`, "m"));
  assert.ok(start >= 0, `${selector} block is missing`);
  const body = css.slice(css.indexOf("{", start) + 1, css.indexOf("}", start));
  return Object.fromEntries([...body.matchAll(/--([\w-]+):\s*(#[0-9a-fA-F]{6})\b/g)].map(([, name, value]) => [name, value]));
}

function luminance(hex) {
  const channel = value => (value <= 0.03928 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4);
  const [r, g, b] = [1, 3, 5].map(at => channel(parseInt(hex.slice(at, at + 2), 16) / 255));
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

function contrast(a, b) {
  const [dark, light] = [luminance(a), luminance(b)].sort((x, y) => x - y);
  return (light + 0.05) / (dark + 0.05);
}

for (const [theme, selector] of [["light", ".oh"], ["dark", ".dark .oh"]]) {
  test(`${theme} faint text reaches 4.5:1 on every surface it sits on`, () => {
    const palette = tokens(selector);
    for (const surface of ["panel", "raised", "canvas"]) {
      const ratio = contrast(palette.faint, palette[surface]);
      assert.ok(ratio >= 4.5, `${theme} --faint ${palette.faint} on --${surface} ${palette[surface]} is ${ratio.toFixed(2)}:1`);
    }
  });

  test(`${theme} unassigned avatar glyph reads on its faint fill`, () => {
    const palette = tokens(selector);
    assert.match(css, /\.oh-av\.unassigned\s*\{[^}]*background:\s*var\(--faint\);[^}]*color:\s*var\(--panel\);/);
    const ratio = contrast(palette.panel, palette.faint);
    assert.ok(ratio >= 4.5, `${theme} --panel on --faint is ${ratio.toFixed(2)}:1`);
  });
}
