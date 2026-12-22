// CSS readers the contrast tests share. Test support only: the name keeps it out of the
// *.test.mjs runs, and nothing in the app imports it.
import assert from "node:assert/strict";

/** Every innermost rule as { selector, body }, comments removed. */
export function rules(css) {
  const text = css.replace(/\/\*[\s\S]*?\*\//g, "");
  return [...text.matchAll(/([^{}]+)\{([^{}]*)\}/g)].map(match => ({ selector: match[1].trim().replace(/\s+/g, " "), body: match[2] }));
}

/** The value [body] gives [property], or "" when it doesn't set it. */
export function declaration(body, property) {
  const match = new RegExp(`(?:^|[;\\s])${property}:\\s*([^;]+);`).exec(body);
  return match ? match[1].trim() : "";
}

/** A "#rrggbb" color as [r, g, b]. */
export function hex(value) {
  const match = /^#([0-9a-f]{6})$/i.exec(value.trim());
  assert.ok(match, `${value} is a six-digit hex color`);
  return [0, 2, 4].map(start => parseInt(match[1].slice(start, start + 2), 16));
}

/** Custom properties as RGB triplets, whether written "r g b" or "#rrggbb". */
export function variables(body) {
  const vars = {};
  for (const match of body.matchAll(/--([\w-]+):\s*([^;]+);/g)) {
    const value = match[2].trim();
    const triplet = /^(\d+)\s+(\d+)\s+(\d+)$/.exec(value);
    if (triplet) vars[match[1]] = triplet.slice(1).map(Number);
    else if (/^#[0-9a-f]{6}$/i.test(value)) vars[match[1]] = hex(value);
  }
  return vars;
}
