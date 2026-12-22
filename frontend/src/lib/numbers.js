// Small number helpers the renderer shares.

// A count and the word for it: plural(1, "file") is "1 file", plural(2, "file") is
// "2 files", and plural(3, "thing needs", "things need") is "3 things need".
// `format` writes the count, such as n => n.toLocaleString() for "1,234 times".
export function plural(count, one, many = `${one}s`, format = String) {
  return `${format(count)} ${count === 1 ? one : many}`;
}

// `value` kept within `minimum` and `maximum`.
export function clamp(value, minimum, maximum) {
  return Math.min(maximum, Math.max(minimum, value));
}
