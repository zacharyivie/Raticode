// Rem's drawings on the screen: arrows, highlight boxes, circles, a spotlight, numbered
// steps and callouts, from computer_point's `annotations`. This file checks what Rem
// asked for and splits it into one scene per display; computer-overlay.js paints each
// scene in a click-through window (computer-desktop.cjs) that never takes input.
//
// Coordinates arrive in full-view pixels or in a close-up's pixels (regionRef). The
// caller converts them to native screen pixels, so a drawing lands where the image Rem
// saw shows the thing, and can't reach outside the screen.

const TYPES = new Set(["arrow", "box", "circle", "spotlight", "step", "callout"]);
const COLORS = new Set(["cyan", "yellow", "pink", "green", "orange"]);
const DEFAULT_COLOR = { arrow: "pink", box: "yellow", circle: "cyan", spotlight: "cyan", step: "cyan", callout: "cyan" };
const MAX_ANNOTATIONS = 12;
const MAX_LABEL = 80;
const DEFAULT_SECONDS = 20;
const MIN_SECONDS = 2;
const MAX_SECONDS = 120;
// After the turn ends, drawings stay this long at most so the user can read them with
// Rem's reply. Stop clears them at once.
const LINGER_MS = 10_000;
// Circle radius in DIPs when Rem gives none, and the allowed range in native pixels.
const DEFAULT_RADIUS = 36;
const MIN_SIZE = 4;

const COMMON = ["type", "x", "y", "label", "color", "regionRef"];
const KEYS = {
  // With width and height, x, y, width and height are the box of what it points at.
  arrow: [...COMMON, "fromX", "fromY", "width", "height"],
  box: [...COMMON, "width", "height"],
  spotlight: [...COMMON, "width", "height"],
  circle: [...COMMON, "radius"],
  step: [...COMMON, "number"],
  callout: COMMON,
};

function fail(message) {
  throw new Error(message);
}

// What computer_point asked for: drawings, a clear, or neither (a teaching mark).
function drawingRequest(request) {
  const drawing = request.annotations !== undefined;
  const clear = request.clear !== undefined;
  if (!drawing && !clear) {
    if (request.seconds !== undefined) fail("seconds goes with annotations.");
    return null;
  }
  const others = ["x", "y", "shape", "note", "regionRef", "marks"].filter((key) => request[key] !== undefined);
  if (others.length) fail(`Pass annotations or clear without ${others.join(", ")}. Use x and y, or marks, for a teaching mark.`);
  if (clear) {
    if (request.clear !== true || drawing || request.seconds !== undefined) fail("Pass clear=true by itself to remove Rem's drawings.");
    return { clear: true };
  }
  const { annotations } = request;
  if (!Array.isArray(annotations) || !annotations.length || annotations.length > MAX_ANNOTATIONS) {
    fail(`Give annotations as a list of 1 to ${MAX_ANNOTATIONS} drawings.`);
  }
  let seconds = DEFAULT_SECONDS;
  if (request.seconds !== undefined) {
    if (!Number.isFinite(request.seconds) || request.seconds < MIN_SECONDS || request.seconds > MAX_SECONDS) {
      fail(`Keep drawings for ${MIN_SECONDS} to ${MAX_SECONDS} seconds.`);
    }
    seconds = request.seconds;
  }
  return { annotations, seconds };
}

function cleanLabel(value, text) {
  if (value === undefined) return "";
  if (typeof value !== "string") fail("A label must be text.");
  const clean = text(value).replace(/\s+/g, " ").trim();
  return [...clean].length > MAX_LABEL ? `${[...clean].slice(0, MAX_LABEL - 1).join("")}…` : clean;
}

function finite(value, name, index) {
  if (!Number.isFinite(value)) fail(`Annotation ${index + 1} needs a numeric ${name}.`);
  return value;
}

/**
 * Checks Rem's drawings and converts them to native screen pixels.
 *   point(x, y, regionRef)  → { x, y } inside the screen (throws when outside)
 *   corner(x, y, regionRef) → { x, y } for a far corner, clamped to the screen
 *   scale(regionRef)        → native pixels per given pixel
 *   text(value)             → the label with control characters removed
 */
function normalizeAnnotations(annotations, { point, corner, scale, text = String }) {
  let steps = 0;
  let spotlights = 0;
  return annotations.map((raw, index) => {
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) fail(`Annotation ${index + 1} must be an object.`);
    const { type } = raw;
    if (!TYPES.has(type)) fail(`Annotation ${index + 1} needs a type: ${[...TYPES].join(", ")}.`);
    const extra = Object.keys(raw).filter((key) => !KEYS[type].includes(key));
    if (extra.length) fail(`A ${type} doesn't take ${extra.join(", ")}.`);
    if (raw.color !== undefined && !COLORS.has(raw.color)) fail(`Use one of these colors: ${[...COLORS].join(", ")}.`);
    const { regionRef } = raw;
    const x = finite(raw.x, "x", index);
    const y = finite(raw.y, "y", index);
    const item = { type, color: raw.color ?? DEFAULT_COLOR[type], label: cleanLabel(raw.label, text) };
    if (type === "callout" && !item.label) fail("A callout needs a label.");
    const sized = type === "box" || type === "spotlight" || (type === "arrow" && (raw.width !== undefined || raw.height !== undefined));
    if (sized && type === "arrow") {
      // The arrow stops at the box's edge, so all of the control stays readable.
      const width = finite(raw.width, "width", index);
      const height = finite(raw.height, "height", index);
      if (width <= 0 || height <= 0) fail("Give the arrow's target a positive width and height.");
      const start = point(x, y, regionRef);
      const end = corner(x + width, y + height, regionRef);
      Object.assign(item, start, { width: Math.max(1, end.x - start.x), height: Math.max(1, end.y - start.y) });
    } else if (sized) {
      const width = finite(raw.width, "width", index);
      const height = finite(raw.height, "height", index);
      if (width <= 0 || height <= 0) fail(`Give the ${type} a positive width and height.`);
      if (type === "spotlight" && ++spotlights > 1) fail("Use one spotlight at a time.");
      const start = point(x, y, regionRef);
      const end = corner(x + width, y + height, regionRef);
      if (end.x - start.x < MIN_SIZE || end.y - start.y < MIN_SIZE) fail(`The ${type} is too small to see. Make it at least a few pixels wide and tall.`);
      return { ...item, ...start, width: end.x - start.x, height: end.y - start.y };
    }
    if (!sized) Object.assign(item, point(x, y, regionRef));
    if (type === "circle" && raw.radius !== undefined) {
      const radius = finite(raw.radius, "radius", index) * scale(regionRef);
      if (radius < MIN_SIZE) fail("Give the circle a radius of a few pixels or more.");
      item.radius = Math.round(radius);
    }
    if (type === "arrow" && (raw.fromX !== undefined || raw.fromY !== undefined)) {
      const from = point(finite(raw.fromX, "fromX", index), finite(raw.fromY, "fromY", index), regionRef);
      item.fromX = from.x;
      item.fromY = from.y;
    }
    if (type === "step") {
      steps += 1;
      if (raw.number !== undefined && (!Number.isInteger(raw.number) || raw.number < 1 || raw.number > 99)) {
        fail("A step number is a whole number from 1 to 99.");
      }
      item.number = raw.number ?? steps;
    }
    return item;
  });
}

// The point that decides which display an item belongs to.
function anchor(item) {
  return item.width ? { x: item.x + item.width / 2, y: item.y + item.height / 2 } : { x: item.x, y: item.y };
}

// One scene per display, in that display's DIPs from its top left. Native pixels map to
// DIPs through pixels (computer-desktop.cjs): divided by the primary display's scale, as
// X11 reports one scale for the whole screen, or by each monitor's own scale on Windows.
// The window covers the display less its last row, so a window manager never treats it
// as a full-screen app.
function drawingScenes(screen, items, origin = null, pixels = null) {
  const shift = origin ? { x: origin.x, y: origin.y } : { x: 0, y: 0 };
  const primaryScale = () => screen.getPrimaryDisplay().scaleFactor || 1;
  const toDip = pixels ? pixels.toDip : (point) => ({ x: point.x / primaryScale(), y: point.y / primaryScale() });
  const scenes = new Map();
  for (const item of items) {
    const at = anchor({ ...item, x: item.x + shift.x, y: item.y + shift.y });
    const scale = pixels ? pixels.scaleAt(at) : primaryScale();
    const dipAt = toDip(at);
    const display = screen.getDisplayNearestPoint({ x: Math.floor(dipAt.x), y: Math.floor(dipAt.y) }) ?? screen.getPrimaryDisplay();
    const area = display.bounds;
    if (!scenes.has(display.id)) {
      scenes.set(display.id, {
        display: display.id,
        bounds: { x: area.x, y: area.y, width: area.width, height: Math.max(1, area.height - 1) },
        items: [],
      });
    }
    const local = (x, y) => {
      const point = toDip({ x: x + shift.x, y: y + shift.y });
      return { x: point.x - area.x, y: point.y - area.y };
    };
    const placed = { type: item.type, color: item.color, label: item.label, ...local(item.x, item.y) };
    if (item.width) Object.assign(placed, { width: item.width / scale, height: item.height / scale });
    if (item.type === "circle") placed.radius = item.radius ? item.radius / scale : DEFAULT_RADIUS;
    if (item.fromX !== undefined) {
      const from = local(item.fromX, item.fromY);
      Object.assign(placed, { fromX: from.x, fromY: from.y });
    }
    if (item.number !== undefined) placed.number = item.number;
    scenes.get(display.id).items.push(placed);
  }
  return [...scenes.values()];
}

// Each scene's boxes in global DIPs, for the bar to keep away from.
function sceneBoxes(scenes) {
  return scenes.flatMap(({ bounds, items }) => items.map((item) => {
    const reach = item.type === "circle" ? item.radius + 6 : item.type === "step" ? 18 : 10;
    const box = item.width ? { x: item.x - 6, y: item.y - 6, width: item.width + 12, height: item.height + 12 }
      : { x: item.x - reach, y: item.y - reach, width: 2 * reach, height: 2 * reach };
    return item.type === "spotlight" ? null : { ...box, x: box.x + bounds.x, y: box.y + bounds.y };
  }).filter(Boolean));
}

module.exports = { LINGER_MS, MAX_ANNOTATIONS, drawingRequest, drawingScenes, normalizeAnnotations, sceneBoxes };
