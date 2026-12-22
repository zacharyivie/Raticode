// "a", "a and b", "a, b and c": lists in Raticode's own words, with no comma before "and".
// Intl.ListFormat isn't used because its en-US output adds that comma.
export function andList(items = []) {
  if (items.length < 2) return items.length ? String(items[0]) : "";
  return `${items.slice(0, -1).join(", ")} and ${items.at(-1)}`;
}
