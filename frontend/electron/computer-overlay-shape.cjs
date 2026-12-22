// Window shapes for RT Computer Use's bar and marks. Their windows are transparent, but
// a desktop without a compositor (plain X11, Xvfb) draws the transparent part black: a
// mark would hide the very button it points at. Shaping each window to what it draws
// (the ring or arrow, the label, the bar's card) lets everything else show through.
//
// Shapes are lists of { x, y, width, height } rectangles in window DIPs, the form
// BrowserWindow.setShape takes; on Linux X11 Electron applies them with the SHAPE
// extension, which clips drawing and input alike.
const MAX_RECTS = 400;

function rect(x, y, width, height) {
  return { x, y, width, height };
}

// Rows with the same spans become one taller rectangle per span.
function mergeRows(rows) {
  const rects = [];
  let open = [];
  for (const { y, spans } of rows) {
    const next = [];
    for (const [left, right] of spans) {
      const found = open.find((item) => item.x === left && item.x + item.width === right && item.y + item.height === y);
      if (found) {
        found.height += 1;
        next.push(found);
      } else {
        const created = rect(left, y, right - left, 1);
        rects.push(created);
        next.push(created);
      }
    }
    open = next;
  }
  return rects;
}

// A ring centred at (cx, cy): everything between the inner and outer radius. Rounded
// outward at the outer edge and inward at the hole, so no drawn pixel is cut off.
function ringRects({ cx, cy, outer, inner }) {
  const rows = [];
  for (let y = Math.floor(cy - outer); y < Math.ceil(cy + outer); y += 1) {
    const dy = y + 0.5 - cy;
    if (Math.abs(dy) >= outer) continue;
    const reach = Math.sqrt(outer * outer - dy * dy);
    const left = Math.floor(cx - reach);
    const right = Math.ceil(cx + reach);
    if (inner > 0 && Math.abs(dy) < inner) {
      const hole = Math.sqrt(inner * inner - dy * dy);
      const holeLeft = Math.ceil(cx - hole);
      const holeRight = Math.floor(cx + hole);
      if (holeRight > holeLeft) {
        rows.push({ y, spans: [[left, holeLeft], [holeRight, right]] });
        continue;
      }
    }
    rows.push({ y, spans: [[left, right]] });
  }
  return mergeRows(rows);
}

// A rectangle with rounded corners, corners rounded outward.
function roundedRects({ x, y, width, height, radius = 0 }) {
  const left = Math.floor(x);
  const top = Math.floor(y);
  const right = Math.ceil(x + width);
  const bottom = Math.ceil(y + height);
  const r = Math.max(0, Math.min(radius, (right - left) / 2, (bottom - top) / 2));
  const rows = [];
  for (let row = top; row < bottom; row += 1) {
    const fromEdge = Math.min(row + 0.5 - top, bottom - (row + 0.5));
    let inset = 0;
    if (fromEdge < r) {
      const dy = r - fromEdge;
      inset = Math.floor(r - Math.sqrt(Math.max(0, r * r - dy * dy)));
    }
    rows.push({ y: row, spans: [[left + inset, right - inset]] });
  }
  return mergeRows(rows);
}

function finiteBox(value) {
  if (!value || typeof value !== "object") return null;
  const box = ["x", "y", "width", "height"].map((key) => Number(value[key]));
  if (!box.every(Number.isFinite) || box[2] <= 0 || box[3] <= 0) return null;
  return { x: box[0], y: box[1], width: box[2], height: box[3] };
}

// Keeps rectangles inside the window and drops empty ones.
function clip(rects, width, height, most = MAX_RECTS) {
  return rects.map((item) => {
    const left = Math.max(0, item.x);
    const top = Math.max(0, item.y);
    const right = Math.min(width, item.x + item.width);
    const bottom = Math.min(height, item.y + item.height);
    return rect(left, top, right - left, bottom - top);
  }).filter((item) => item.width > 0 && item.height > 0).slice(0, most);
}

// Use the same polygon as the page. A row can cross the head and shaft
// separately, so keep each pair of crossings and leave the gap open.
function arrowRects(points) {
  const rows = [];
  const ys = points.map(([, y]) => y);
  const bottom = Math.max(...ys);
  for (let y = Math.min(...ys); y < bottom; y += 1) {
    const crossings = [];
    for (const [i, [x1, y1]] of points.entries()) {
      const [x2, y2] = points[(i + 1) % points.length];
      if ((y1 > y) === (y2 > y)) continue;
      crossings.push(x1 + (y + 0.5 - y1) * (x2 - x1) / (y2 - y1));
    }
    crossings.sort((a, b) => a - b);
    const spans = [];
    for (let i = 0; i < crossings.length; i += 2) {
      spans.push([Math.floor(crossings[i]), Math.ceil(crossings[i + 1])]);
    }
    rows.push({ y, spans });
  }
  return mergeRows(rows);
}

// Only the mark itself until the page reports the label's rounded box.
function markShape({ size, ringWidth, cx = size / 2, cy = size / 2, arrow, label = null, labelRadius = 8, width = size, height = size }) {
  const outer = size / 2;
  const rects = arrow ? arrowRects(arrow) : ringRects({ cx, cy, outer, inner: Math.max(0, outer - ringWidth - 1) });
  const box = finiteBox(label);
  if (box) rects.push(...roundedRects({ ...box, radius: labelRadius }));
  return clip(rects, width, height);
}

// Keep a region of the underlying desktop visible even if a mark cannot
// turn away from it. Only split rectangles that cross the protected area.
function excludeBox(rects, box) {
  return rects.flatMap((r) => {
    const left = Math.max(r.x, box.x);
    const top = Math.max(r.y, box.y);
    const right = Math.min(r.x + r.width, box.x + box.width);
    const bottom = Math.min(r.y + r.height, box.y + box.height);
    if (left >= right || top >= bottom) return [r];
    return [
      rect(r.x, r.y, r.width, top - r.y),
      rect(r.x, bottom, r.width, r.y + r.height - bottom),
      rect(r.x, top, left - r.x, bottom - top),
      rect(right, top, r.x + r.width - right, bottom - top),
    ].filter((part) => part.width && part.height);
  });
}

// The bar: its card, as laid out, with rounded corners.
function barShape({ card, radius = 16, width, height }) {
  const box = finiteBox(card);
  return box ? clip(roundedRects({ ...box, radius }), width, height) : [];
}

// A drawing window: the rows its page found painted, as whole-DIP rectangles. Arrows
// and circles cost a rectangle per row, so drawings get a larger budget than a mark.
const MAX_DRAWING_RECTS = 2400;

function drawingShape(rects, width, height) {
  if (!Array.isArray(rects)) return [];
  const boxes = rects.slice(0, MAX_DRAWING_RECTS).map(finiteBox).filter(Boolean);
  return clip(boxes, width, height, MAX_DRAWING_RECTS);
}

module.exports = { MAX_RECTS, barShape, drawingShape, excludeBox, markShape, ringRects, roundedRects };
