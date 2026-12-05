// Byte counts as people read them: "20 MB", "1.5 KB", "1 byte", "312 bytes".
// Steps are 1024 bytes, with one decimal that is dropped when it is ".0".
// The backend's size_text (src/gofer/utils/size_text.py) follows the same rule.
// A missing, negative or non-numeric value gives `empty`, so each caller keeps its own
// text for an unknown size.
const UNITS = [["GB", 1024 ** 3], ["MB", 1024 ** 2], ["KB", 1024]];

export function formatBytes(value, empty = "") {
  if (value === null || value === undefined || value === "") return empty;
  const size = Number(value);
  if (!Number.isFinite(size) || size < 0) return empty;
  for (const [unit, scale] of UNITS) {
    if (size >= scale) return `${(size / scale).toFixed(1).replace(/\.0$/, "")} ${unit}`;
  }
  return `${size} byte${size === 1 ? "" : "s"}`;
}
