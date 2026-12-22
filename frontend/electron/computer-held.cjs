"use strict";
// RT Computer Use's held controls: keys, mouse buttons and a steady mouse movement that Rem
// sets and Raticode keeps going between Rem's decisions, under a short lease. Rem decides
// every two seconds or so; this runs 60 times a second on the desktop:
//
// - Held state: keys and buttons stay down and the mouse keeps moving at the rate Rem set
//   until the next update changes it, without letting go in between, or until the lease
//   runs out (MAX_LEASE_SECONDS), when everything comes up.
// - Local reflexes that need no model: stop when the view stops moving while keys are held
//   (stuck) or changes all at once (changed); keep a target Rem boxed at an aim point
//   (target lock); watch a screen region, such as a bar or a corner of the window, and run
//   a short list of presses when it shrinks, grows or changes; press a key or button on a
//   rhythm.
//
// Nothing here knows about any app or game. It sees only the pixels of the window that
// gets the input and sends only the keys, buttons and relative mouse movement that
// computer-control.cjs checked before the first key went down. Everything it can press is
// in the spec (prepareHeld), so the gate checks all of it up front. computer-control.cjs
// supplies io: the guarded input, captures, and the checks for Stop, takeover and focus.

const LEASE_SECONDS = 3;
const MAX_LEASE_SECONDS = 3;
const MIN_LEASE_SECONDS = 0.1;
const RETURN_SECONDS = 1;
const MAX_HELD_KEYS = 6;
const MAX_TURN_RATE = 4000;
const MAX_LOOK_STEPS = 4000;
const TICK_MS = 16;
// Frames for the reflexes, and slower ones for the filmstrip alone.
const WATCH_FRAME_MS = 100;
const FILM_FRAME_MS = 250;
const CHECK_MS = 150;
const MAX_RULES = 4;
const MAX_RULE_STEPS = 4;
const MAX_PULSES = 2;
const FILM_WIDTH = 320;
const MAX_FILM_FRAMES = 4;
const FILM_KEEP_MS = 3000;
// Small enough that one frame's analysis takes a few milliseconds: it runs between ticks.
const ANALYSIS_WIDTH = 120;
// The target lock's template, margin included, is about this many analysis pixels long.
const TRACK_SIZE = 16;
// A target lock turns at most this fast, and one tick sends at most two ticks' movement.
const MAX_TRACK_RATE = 2000;
const MAX_TICK_GAP_MS = 34;
// Stuck: keys held, no turning, and the view hardly changed over STUCK_MS.
const STUCK_MS = 450;
const STUCK_DIFF = 1.2;
// Changed: after lining up the two frames for any turn, most of the view is different.
const CHANGED_DIFF = 40;
const CHANGED_SHARE = 0.5;
const PIXEL_CHANGED = 32;
const LOST_SCORE = 0.45;
// The target lock matches brightness and two colour-opponent channels (red against green,
// yellow against blue), so a red target doesn't look like a tan wall of the same brightness.
const TRACK_CHANNELS = ["luma", "rg", "yb"];
const TRACK_MARGIN = 0.12;
// How much a match loses per search radius away from where the target was expected: a
// patch of backdrop that happens to look alike, far off, doesn't win over the target.
const TRACK_DISTANCE_PENALTY = 0.25;
const LOST_FRAMES = 3;
const RULE_COOLDOWN_MS = 500;
const MAX_EVENTS = 40;
const STAT_SAMPLES = 600;
// The keys held controls may hold or press: letters, digits, the space bar, modifiers, Tab and
// the arrows. Never Esc (two presses stop Rem), Enter, function keys, Delete or the system key.
const HELD_KEY = /^(?:[a-z0-9]|space|shift|ctrl|alt|tab|up|down|left|right)$/;
const MODIFIERS = ["shift", "ctrl", "alt"];
const BUTTONS = Object.freeze({ left: 1, middle: 2, right: 3 });
const STOP_ON = new Set(["stuck", "changed", "lost"]);
const RULE_WHEN = new Set(["shrinks", "grows", "changes"]);
const RULE_THEN = new Set(["continue", "wake", "release"]);
const FIELDS = ["type", "hold", "buttons", "turn", "seconds", "returnAfter", "stopOn", "track", "watch", "pulse", "release", "intent"];
const KEYS_HELP = "a letter, a digit, space, shift, ctrl, alt, tab, up, down, left or right";

function fail(message) {
  throw new Error(message);
}

function finiteIn(value, min, max, message) {
  if (typeof value !== "number" || !Number.isFinite(value) || value < min || value > max) fail(message);
  return value;
}

function heldKey(name, where) {
  const key = String(name ?? "").trim().toLowerCase();
  const alias = { control: "ctrl", spacebar: "space", " ": "space" }[key] ?? key;
  if (!HELD_KEY.test(alias)) {
    fail(/^(esc|escape)$/.test(alias)
      ? "Held controls never hold or press Esc: two presses of Esc are how the user stops Rem."
      : `${where} takes single keys: ${KEYS_HELP}. "${String(name).slice(0, 20)}" isn't one.`);
  }
  return alias;
}

function heldButton(name, where) {
  if (!Object.hasOwn(BUTTONS, name)) fail(`${where} takes "left", "middle" or "right" as a button.`);
  return name;
}

// A box in full-view pixels, turned into native pixels by box().
function prepareBox(raw, box, name) {
  if (!raw || typeof raw !== "object") fail(`Give ${name} as x, y, width and height in full-view pixels.`);
  for (const field of ["x", "y", "width", "height"]) {
    if (typeof raw[field] !== "number" || !Number.isFinite(raw[field])) fail(`Give ${name} as x, y, width and height in full-view pixels.`);
  }
  if (!(raw.width >= 2 && raw.height >= 2)) fail(`${name} must be at least 2 pixels wide and high.`);
  return box(raw, name);
}

function prepareStep(raw, index) {
  const where = `Step ${index + 1} of a watch rule`;
  if (!raw || typeof raw !== "object") fail(`${where} must be a key, button or look.`);
  const allowed = { key: ["type", "keys", "seconds"], button: ["type", "button", "seconds"], look: ["type", "dx", "dy", "seconds"] }[raw.type];
  if (!allowed) fail(`${where} must be a key, button or look: held controls never type, click at a point or open menus.`);
  const extra = Object.keys(raw).find((field) => !allowed.includes(field) && field !== "intent");
  if (extra) fail(`A ${raw.type} step in a watch rule doesn't take ${extra}.`);
  const seconds = raw.seconds ?? (raw.type === "look" ? 0.2 : 0.1);
  finiteIn(seconds, 0.02, 2, `Give a watch step's seconds from 0.02 to 2.`);
  if (raw.type === "key") return { type: "key", key: heldKey(raw.keys, "A watch step"), seconds };
  if (raw.type === "button") return { type: "button", button: heldButton(raw.button, "A watch step"), seconds };
  const dx = raw.dx ?? 0;
  const dy = raw.dy ?? 0;
  for (const value of [dx, dy]) {
    if (!Number.isInteger(value) || Math.abs(value) > MAX_LOOK_STEPS) fail(`Give a look step's dx and dy as whole numbers from -${MAX_LOOK_STEPS} to ${MAX_LOOK_STEPS}.`);
  }
  return { type: "look", dx, dy, seconds };
}

function prepareRule(raw, index, box) {
  const where = `Watch rule ${index + 1}`;
  if (!raw || typeof raw !== "object") fail(`${where} needs region, when and do.`);
  const extra = Object.keys(raw).find((field) => !["region", "when", "by", "do", "then", "intent"].includes(field));
  if (extra) fail(`A watch rule doesn't take ${extra}.`);
  if (!RULE_WHEN.has(raw.when)) fail(`${where}: when is "shrinks", "grows" or "changes".`);
  const by = raw.by ?? (raw.when === "changes" ? 0.25 : 0.1);
  finiteIn(by, 0.02, 1, `${where}: by is a share of the region from 0.02 to 1.`);
  const then = raw.then ?? "wake";
  if (!RULE_THEN.has(then)) fail(`${where}: then is "continue", "wake" or "release".`);
  const steps = raw.do ?? [];
  if (!Array.isArray(steps) || steps.length > MAX_RULE_STEPS) fail(`${where}: do is a list of up to ${MAX_RULE_STEPS} key, button or look steps.`);
  if (!steps.length && then === "continue") fail(`${where} does nothing: give it steps in do, or then "wake" or "release".`);
  return {
    region: prepareBox(raw.region, box, "a watch region"),
    when: raw.when,
    by,
    steps: steps.map(prepareStep),
    then,
    intent: typeof raw.intent === "string" ? raw.intent.slice(0, 120) : "",
  };
}

function preparePulse(raw, index) {
  const where = `Pulse ${index + 1}`;
  if (!raw || typeof raw !== "object") fail(`${where} needs keys or button, and every.`);
  const extra = Object.keys(raw).find((field) => !["keys", "button", "every", "holdSeconds", "intent"].includes(field));
  if (extra) fail(`A pulse doesn't take ${extra}.`);
  if ((raw.keys === undefined) === (raw.button === undefined)) fail(`${where} presses either keys (one key) or a button.`);
  const every = finiteIn(raw.every, 0.1, 5, `${where}: every is seconds between presses, from 0.1 to 5.`);
  const hold = raw.holdSeconds ?? Math.min(0.05, every / 2);
  finiteIn(hold, 0.02, every - 0.02, `${where}: holdSeconds is from 0.02 to 0.02 less than every.`);
  return raw.keys !== undefined
    ? { key: heldKey(raw.keys, "A pulse"), every, hold }
    : { button: heldButton(raw.button, "A pulse"), every, hold };
}

// Validates a held_controls action before anything is asked or sent, and returns the
// update: only the fields Rem gave (the rest keep their current value). box(rect, name)
// turns a full-view box into native pixels inside the window, or throws.
function prepareHeld(raw, { box = (rect) => rect } = {}) {
  const extra = Object.keys(raw).find((field) => !FIELDS.includes(field));
  if (extra) fail(`held_controls doesn't take ${extra}.`);
  if (raw.release !== undefined) {
    if (raw.release !== true) fail("Give release as true, by itself, to let go of everything.");
    const other = Object.keys(raw).find((field) => !["type", "release", "intent", "returnAfter"].includes(field));
    if (other) fail("Send release by itself: it lets go of every key, button and movement.");
    return { release: true };
  }
  const update = {};
  if (raw.hold !== undefined) {
    if (!Array.isArray(raw.hold) || raw.hold.length > MAX_HELD_KEYS) fail(`Give hold as a list of up to ${MAX_HELD_KEYS} keys; [] lets go of them.`);
    update.hold = [...new Set(raw.hold.map((key) => heldKey(key, "hold")))];
  }
  if (raw.buttons !== undefined) {
    if (!Array.isArray(raw.buttons) || raw.buttons.length > 3) fail('Give buttons as a list of "left", "middle" and "right"; [] lets go of them.');
    update.buttons = [...new Set(raw.buttons.map((button) => heldButton(button, "buttons")))];
  }
  if (raw.turn !== undefined) {
    if (!raw.turn || typeof raw.turn !== "object" || Object.keys(raw.turn).some((field) => !["dx", "dy"].includes(field))) {
      fail("Give turn as dx and dy, mouse steps per second.");
    }
    const dx = raw.turn.dx ?? 0;
    const dy = raw.turn.dy ?? 0;
    for (const value of [dx, dy]) finiteIn(value, -MAX_TURN_RATE, MAX_TURN_RATE, `Give turn's dx and dy from -${MAX_TURN_RATE} to ${MAX_TURN_RATE} steps per second.`);
    update.turn = { dx, dy };
  }
  if (raw.seconds !== undefined) update.seconds = finiteIn(raw.seconds, MIN_LEASE_SECONDS, MAX_LEASE_SECONDS, `Give seconds, the lease, from ${MIN_LEASE_SECONDS} to ${MAX_LEASE_SECONDS}: send another update before it runs out to keep going.`);
  if (raw.returnAfter !== undefined) update.returnAfter = finiteIn(raw.returnAfter, 0, MAX_LEASE_SECONDS, `Give returnAfter from 0 to ${MAX_LEASE_SECONDS} seconds.`);
  if (raw.stopOn !== undefined) {
    if (!Array.isArray(raw.stopOn) || raw.stopOn.some((item) => !STOP_ON.has(item))) fail('Give stopOn as a list of "stuck", "changed" and "lost".');
    update.stopOn = [...new Set(raw.stopOn)];
  }
  if (raw.track !== undefined) {
    if (raw.track === "off") update.track = null;
    else {
      const { aimX, aimY, ...rect } = raw.track && typeof raw.track === "object" ? raw.track : {};
      const target = prepareBox(rect, box, "track");
      let aim = null;
      if (aimX !== undefined || aimY !== undefined) {
        const point = prepareBox({ x: aimX, y: aimY, width: 2, height: 2 }, box, "the aim point");
        aim = { x: point.x, y: point.y };
      }
      update.track = { box: target, aim };
    }
  }
  if (update.track && update.turn && (update.turn.dx || update.turn.dy)) {
    fail("Use turn or track, not both: a target lock turns the view itself.");
  }
  if (raw.watch !== undefined) {
    if (!Array.isArray(raw.watch) || raw.watch.length > MAX_RULES) fail(`Give watch as a list of up to ${MAX_RULES} rules; [] removes them.`);
    update.watch = raw.watch.map((rule, index) => prepareRule(rule, index, box));
  }
  if (raw.pulse !== undefined) {
    if (!Array.isArray(raw.pulse) || raw.pulse.length > MAX_PULSES) fail(`Give pulse as a list of up to ${MAX_PULSES}; [] stops them.`);
    update.pulse = raw.pulse.map(preparePulse);
  }
  return update;
}

// Every key and button an update could ever have down at once, for the gate: held keys,
// pulse keys and every watch step's key.
function heldInputs(state) {
  const keys = new Set(state.hold ?? []);
  const buttons = new Set(state.buttons ?? []);
  for (const pulse of state.pulse ?? []) {
    if (pulse.key) keys.add(pulse.key);
    else buttons.add(pulse.button);
  }
  for (const rule of state.watch ?? []) {
    for (const step of rule.steps) {
      if (step.type === "key") keys.add(step.key);
      if (step.type === "button") buttons.add(step.button);
    }
  }
  return { keys: orderKeys(keys), buttons: [...buttons] };
}

// Why keys held together would do something no game control should: switch windows
// (alt or ctrl with Tab). Desktop-wide shortcuts are the gate's (desktopShortcut). "" if fine.
function heldRefusal(keys) {
  if (keys.includes("tab") && (keys.includes("alt") || keys.includes("ctrl"))) {
    return "Held controls don't hold alt or ctrl with tab: together they switch windows or tabs.";
  }
  return "";
}

// Modifiers go down first and come up last.
function orderKeys(keys) {
  return [...keys].sort((a, b) => (MODIFIERS.includes(b) - MODIFIERS.includes(a)) || (a < b ? -1 : a > b ? 1 : 0));
}

// ---- Frames: what the reflexes see -------------------------------------------------------

// Luminance of a BGRA image (or the part of it in rect), box-averaged down to about width
// pixels wide. Returns { width, height, data: Float32Array, scale } where scale is analysis
// pixels per image pixel.
// channel picks what each pixel gives: "luma" (brightness), "rg" (red against green) or
// "yb" (yellow against blue).
function greyFrame(image, width = ANALYSIS_WIDTH, rect = null, channel = "luma") {
  const left = rect ? Math.max(0, Math.floor(rect.x)) : 0;
  const top = rect ? Math.max(0, Math.floor(rect.y)) : 0;
  const right = rect ? Math.min(image.width, Math.ceil(rect.x + rect.width)) : image.width;
  const bottom = rect ? Math.min(image.height, Math.ceil(rect.y + rect.height)) : image.height;
  const sourceWidth = Math.max(1, right - left);
  const sourceHeight = Math.max(1, bottom - top);
  const factor = Math.max(1, sourceWidth / width);
  const outWidth = Math.max(1, Math.round(sourceWidth / factor));
  const outHeight = Math.max(1, Math.round(sourceHeight / factor));
  const data = new Float32Array(outWidth * outHeight);
  // Up to 3×3 samples per output pixel keep this cheap on a full-screen frame.
  const samples = Math.min(3, Math.max(1, Math.floor(factor)));
  const stride = image.width * 4;
  for (let y = 0; y < outHeight; y += 1) {
    for (let x = 0; x < outWidth; x += 1) {
      let sum = 0;
      for (let sy = 0; sy < samples; sy += 1) {
        const py = Math.min(bottom - 1, top + Math.floor((y + (sy + 0.5) / samples) * factor));
        for (let sx = 0; sx < samples; sx += 1) {
          const px = Math.min(right - 1, left + Math.floor((x + (sx + 0.5) / samples) * factor));
          const offset = py * stride + px * 4;
          const b = image.data[offset];
          const g = image.data[offset + 1];
          const r = image.data[offset + 2];
          sum += channel === "rg" ? r - g : channel === "yb" ? (r + g) / 2 - b : 0.114 * b + 0.587 * g + 0.299 * r;
        }
      }
      data[y * outWidth + x] = sum / (samples * samples);
    }
  }
  return { width: outWidth, height: outHeight, data, scale: outWidth / sourceWidth };
}

// A small BGRA copy of image for the filmstrip, at most width wide.
function shrinkImage(image, width = FILM_WIDTH) {
  const factor = Math.max(1, image.width / width);
  const outWidth = Math.max(1, Math.round(image.width / factor));
  const outHeight = Math.max(1, Math.round(image.height / factor));
  const data = Buffer.alloc(outWidth * outHeight * 4);
  for (let y = 0; y < outHeight; y += 1) {
    const sy = Math.min(image.height - 1, Math.floor((y + 0.5) * factor));
    for (let x = 0; x < outWidth; x += 1) {
      const sx = Math.min(image.width - 1, Math.floor((x + 0.5) * factor));
      image.data.copy(data, (y * outWidth + x) * 4, (sy * image.width + sx) * 4, (sy * image.width + sx) * 4 + 4);
    }
  }
  return { width: outWidth, height: outHeight, data };
}

// Mean absolute difference (0 to 255) and the share of pixels that changed by more than
// PIXEL_CHANGED, comparing a shifted by (dx, dy) with b over their overlap.
function frameDiff(a, b, dx = 0, dy = 0) {
  let sum = 0;
  let changed = 0;
  let count = 0;
  const x0 = Math.max(0, dx);
  const x1 = Math.min(a.width, b.width + dx);
  const y0 = Math.max(0, dy);
  const y1 = Math.min(a.height, b.height + dy);
  for (let y = y0; y < y1; y += 1) {
    for (let x = x0; x < x1; x += 1) {
      const diff = Math.abs(a.data[y * a.width + x] - b.data[(y - dy) * b.width + (x - dx)]);
      sum += diff;
      if (diff > PIXEL_CHANGED) changed += 1;
      count += 1;
    }
  }
  return count ? { diff: sum / count, share: changed / count, overlap: count / (a.width * a.height) } : { diff: 255, share: 1, overlap: 0 };
}

// How far the view moved from previous to current, in analysis pixels: the shift that
// lines them up best (a turn moves the whole view), searched within a quarter of the width
// and an eighth of the height. Returns { dx, dy, diff, share } at the best shift.
function bestShift(previous, current, { maxX = Math.round(previous.width / 4), maxY = Math.round(previous.height / 8) } = {}) {
  let best = { dx: 0, dy: 0, ...frameDiff(current, previous, 0, 0) };
  // Coarse pass every 2 pixels, then refine around the best.
  for (let dy = -maxY; dy <= maxY; dy += 2) {
    for (let dx = -maxX; dx <= maxX; dx += 2) {
      const found = frameDiff(current, previous, dx, dy);
      if (found.overlap >= 0.5 && found.diff < best.diff) best = { dx, dy, ...found };
    }
  }
  const coarse = best;
  for (let dy = coarse.dy - 1; dy <= coarse.dy + 1; dy += 1) {
    for (let dx = coarse.dx - 1; dx <= coarse.dx + 1; dx += 1) {
      const found = frameDiff(current, previous, dx, dy);
      if (found.overlap >= 0.5 && found.diff < best.diff) best = { dx, dy, ...found };
    }
  }
  return best;
}

// Normalized cross-correlation of template against frame with its top left at (x, y).
function correlation(frame, template, x, y) {
  let sumF = 0;
  let sumFF = 0;
  let sumFT = 0;
  const n = template.width * template.height;
  for (let ty = 0; ty < template.height; ty += 1) {
    const row = (y + ty) * frame.width + x;
    for (let tx = 0; tx < template.width; tx += 1) {
      const f = frame.data[row + tx];
      const t = template.data[ty * template.width + tx];
      sumF += f;
      sumFF += f * f;
      sumFT += f * t;
    }
  }
  const meanF = sumF / n;
  const varF = sumFF - n * meanF * meanF;
  if (varF <= 1e-6 || template.variance <= 1e-6) return 0;
  return (sumFT - n * meanF * template.mean) / Math.sqrt(varF * template.variance);
}

function cutTemplate(frame, x, y, width, height) {
  const data = new Float32Array(width * height);
  let sum = 0;
  for (let ty = 0; ty < height; ty += 1) {
    for (let tx = 0; tx < width; tx += 1) {
      const value = frame.data[(y + ty) * frame.width + x + tx];
      data[ty * width + tx] = value;
      sum += value;
    }
  }
  const mean = sum / data.length;
  let variance = 0;
  for (const value of data) variance += (value - mean) * (value - mean);
  return { width, height, data, mean, variance };
}

// A target lock on one box: finds it again in each frame near where it was, plus where
// Rem's own turning should have moved it. Positions are in window pixels.
function createTracker(image, box, { reference = null } = {}) {
  // The template takes a margin of what surrounds the box: a plain-coloured target is
  // found by its edges. It is matched TRACK_SIZE analysis pixels long, so each frame's
  // search stays cheap whatever the target's size.
  const margin = Math.max(box.width, box.height) * TRACK_MARGIN;
  const longest = Math.max(box.width, box.height) + 2 * margin;
  const scale = Math.min(1, Math.max(1 / 32, TRACK_SIZE / longest));
  const width = Math.max(8, Math.round(image.width * scale));
  const frameOf = (picture) => TRACK_CHANNELS.map((channel) => greyFrame(picture, width, null, channel));
  const sources = frameOf(reference ?? image);
  const [source] = sources;
  const s = source.scale;
  const cut = (frames, x, y) => frames.map((frame) => cutTemplate(frame, x, y, tw, th));
  // Each channel counts by how much the target varies in it: a flat channel adds nothing.
  const match = (frames, templates, x, y) => {
    let sum = 0;
    let weights = 0;
    templates.forEach((template, index) => {
      const weight = Math.sqrt(template.variance / template.data.length);
      if (weight < 1) return;
      sum += weight * correlation(frames[index], template, x, y);
      weights += weight;
    });
    return weights ? sum / weights : 0;
  };
  const tw = Math.max(4, Math.min(source.width - 1, Math.round((box.width + 2 * margin) * s)));
  const th = Math.max(4, Math.min(source.height - 1, Math.round((box.height + 2 * margin) * s)));
  let tx = Math.min(source.width - tw, Math.max(0, Math.round((box.x - margin) * s)));
  let ty = Math.min(source.height - th, Math.max(0, Math.round((box.y - margin) * s)));
  let template = cut(sources, tx, ty);
  // What the target looked like when Rem chose it. Every match must still look like it, so
  // the updated template can't slide off a moving target onto the backdrop behind it.
  const original = template;
  // How far the target moved on its own each frame, in analysis pixels.
  let velocity = { x: 0, y: 0 };
  let misses = 0;
  // The first search after a picture Rem chose from goes wider: the target moved meanwhile.
  let radius = Math.max(tw, th) * (reference ? 3 : 1.5);
  const tracker = {
    lost: false,
    score: 1,
    get box() { return { x: tx / s + margin, y: ty / s + margin, width: tw / s - 2 * margin, height: th / s - 2 * margin }; },
    get center() { return { x: (tx + tw / 2) / s, y: (ty + th / 2) / s }; },
    // predicted: how far Rem's turning should have moved the target, in window pixels.
    step(picture, predicted = { x: 0, y: 0 }) {
      const frames = frameOf(picture);
      const [frame] = frames;
      const px = Math.round(tx + predicted.x * s + velocity.x);
      const py = Math.round(ty + predicted.y * s + velocity.y);
      const r = Math.max(4, Math.round(radius));
      let best = { score: -2, x: px, y: py, rank: -Infinity };
      const xs = [Math.max(0, px - r), Math.min(frame.width - tw, px + r)];
      const ys = [Math.max(0, py - r), Math.min(frame.height - th, py + r)];
      for (let y = ys[0]; y <= ys[1]; y += 1) {
        for (let x = xs[0]; x <= xs[1]; x += 1) {
          const score = match(frames, template, x, y);
          const rank = score - TRACK_DISTANCE_PENALTY * Math.hypot(x - px, y - py) / r;
          if (rank > best.rank) best = { score, x, y, rank };
        }
      }
      // Scored against both looks: the latest and the one Rem chose.
      if (best.score >= LOST_SCORE) best.score = Math.min(best.score, match(frames, original, best.x, best.y));
      tracker.score = best.score;
      if (best.score < LOST_SCORE) {
        misses += 1;
        radius = Math.min(radius * 1.5, Math.max(tw, th) * 4);
        if (misses >= LOST_FRAMES) tracker.lost = true;
        return tracker;
      }
      misses = 0;
      radius = Math.max(tw, th) * 1.5;
      const limit = Math.max(tw, th);
      const own = (value) => Math.max(-limit, Math.min(limit, value));
      velocity = {
        x: own(velocity.x * 0.5 + (best.x - px + velocity.x) * 0.5),
        y: own(velocity.y * 0.5 + (best.y - py + velocity.y) * 0.5),
      };
      tx = best.x;
      ty = best.y;
      // A confident match that still looks like the chosen target slowly updates the
      // template, for a target that turns or nears.
      if (best.score > 0.75) {
        const now = cut(frames, tx, ty);
        template = template.map((old, channel) => {
          const data = old.data.map((value, index) => value * 0.85 + now[channel].data[index] * 0.15);
          let sum = 0;
          for (const value of data) sum += value;
          const mean = sum / data.length;
          let variance = 0;
          for (const value of data) variance += (value - mean) * (value - mean);
          return { width: tw, height: th, data, mean, variance };
        });
      }
      return tracker;
    },
  };
  return tracker;
}

// Colour samples of a region of a BGRA image: at most about max of them.
function regionSamples(image, rect, max = 4096) {
  const left = Math.max(0, Math.floor(rect.x));
  const top = Math.max(0, Math.floor(rect.y));
  const right = Math.min(image.width, Math.ceil(rect.x + rect.width));
  const bottom = Math.min(image.height, Math.ceil(rect.y + rect.height));
  const step = Math.max(1, Math.sqrt(((right - left) * (bottom - top)) / max));
  const samples = [];
  for (let y = top; y < bottom; y += step) {
    for (let x = left; x < right; x += step) {
      const offset = (Math.floor(y) * image.width + Math.floor(x)) * 4;
      samples.push([image.data[offset + 2], image.data[offset + 1], image.data[offset]]);
    }
  }
  return samples;
}

// What a watch rule measures in its region. For shrinks and grows: the share of the region
// in the bar's colour, the colour of the region's most vivid half when the rule started (a
// bar is brighter or more colourful than its empty part). For changes: the share of pixels
// that differ from the region as it was.
function createMeter(image, rule) {
  const first = regionSamples(image, rule.region);
  const vivid = ([r, g, b]) => Math.max(r, g, b) - Math.min(r, g, b) + 0.5 * (0.299 * r + 0.587 * g + 0.114 * b);
  let reference = null;
  let baseline = first;
  if (rule.when !== "changes") {
    const sorted = [...first].sort((a, b) => vivid(b) - vivid(a)).slice(0, Math.max(1, Math.ceil(first.length / 2)));
    reference = [0, 1, 2].map((channel) => sorted.reduce((sum, sample) => sum + sample[channel], 0) / sorted.length);
  }
  const fill = (samples) => samples.filter((sample) => sample.every((value, channel) => Math.abs(value - reference[channel]) <= 48)).length / Math.max(1, samples.length);
  let level = reference ? fill(first) : 0;
  return {
    get level() { return level; },
    // How far the region moved toward the rule's condition since the baseline, 0 to 1.
    measure(picture) {
      const samples = regionSamples(picture, rule.region);
      if (rule.when === "changes") {
        const count = Math.min(samples.length, baseline.length);
        let changed = 0;
        for (let index = 0; index < count; index += 1) {
          const a = samples[index];
          const b = baseline[index];
          if (Math.abs(a[0] - b[0]) + Math.abs(a[1] - b[1]) + Math.abs(a[2] - b[2]) > PIXEL_CHANGED * 3) changed += 1;
        }
        return { amount: changed / Math.max(1, count), rebase: () => { baseline = samples; } };
      }
      const now = fill(samples);
      // The baseline follows the bar back up (healing, or one frame caught mid-draw), so a
      // later drop counts from where the bar is, not from a low it only seemed to reach.
      if (rule.when === "shrinks" ? now > level : now < level) level = now;
      const amount = rule.when === "shrinks" ? level - now : now - level;
      return { amount, level: now, rebase: () => { level = now; } };
    },
  };
}

function percentile(values, share) {
  if (!values.length) return null;
  const sorted = [...values].sort((a, b) => a - b);
  return sorted[Math.min(sorted.length - 1, Math.floor(share * sorted.length))];
}

const round = (value, digits = 1) => (value === null || value === undefined ? value : Math.round(value * 10 ** digits) / 10 ** digits);

// ---- The runner ----------------------------------------------------------------------

// Runs one set of held controls until its lease runs out, Rem lets go, a reflex ends it or
// io says to stop. io: {
//   live() → whether input may still go out (Stop, takeover, the turn, voice);
//   press(key, down), button(name, down), moveBy(dx, dy) → false when refused;
//   confirmOwn() → whether Rem's input showed up as its own (takeover can tell);
//   capture() → BGRA pixels of the window (masked), or null;
//   check() → "" or why to stop now (focus moved, the pointer left the window…);
//   step(kind) → false when the user's action limit is reached;
//   reference() → the pixels Rem last saw of the window, or null;
//   window: { width, height } in native pixels, aim: the window's centre by default }.
function createHeldRunner({ io, now = () => performance.now(), onEnd = () => {} }) {
  const state = { hold: [], buttons: [], turn: { dx: 0, dy: 0 }, stopOn: [], track: null, watch: [], pulse: [] };
  const down = { keys: new Set(), buttons: new Set() };
  let leaseEnd = 0;
  let running = false;
  let endReason = "";
  // Why io.check() stopped the controls, in words for Rem.
  let message = "";
  let failure = null;
  let wakeSleep = null;
  let finished;
  const ended = new Promise((resolve) => { finished = resolve; });
  const waiters = new Set();
  const events = [];
  let reported = 0;
  let film = [];
  let greys = [];
  let lastGrey = null;
  let capturing = false;
  let checking = false;
  let lastCapture = -Infinity;
  let lastCheck = -Infinity;
  let accumulated = { x: 0, y: 0 };
  let stepsSinceFrame = { x: 0, y: 0 };
  let lastMove = null;
  // Native pixels the view moves per mouse step, signed, learned from the frames.
  const gain = { x: null, y: null };
  let tracker = null;
  let trackVelocity = { dx: 0, dy: 0 };
  const growing = { x: 0, y: 0 };
  const lastError = { x: Infinity, y: Infinity };
  let meters = [];
  let reflex = null;
  let pulseStart = 0;
  let pulseCount = [];
  let holdSince = 0;
  let confirmed = false;
  let stuckReported = false;
  const stats = { ticks: 0, late: [], captureMs: [], analysisMs: [], reactionMs: [], frames: 0, started: now() };

  function event(kind, detail = {}) {
    const item = { kind, at: now(), ...detail };
    events.push(item);
    if (events.length > MAX_EVENTS) {
      events.shift();
      reported = Math.max(0, reported - 1);
    }
    return item;
  }

  function wake(item) {
    for (const waiter of [...waiters]) waiter(item);
  }

  function finish(reason, error = null) {
    if (!running) return;
    running = false;
    endReason = reason;
    failure ??= error;
    wakeSleep?.();
  }

  // Desired inputs now: held state, the reflex step under way and the pulses' presses.
  function desired(time) {
    const keys = new Set(state.hold);
    const buttons = new Set(state.buttons);
    const current = reflex?.steps[reflex.index];
    if (current && reflex.stepStarted !== null) {
      if (current.type === "key") keys.add(current.key);
      if (current.type === "button") buttons.add(current.button);
    }
    state.pulse.forEach((pulse, index) => {
      const phase = (time - pulseStart) / 1000;
      const count = Math.floor(phase / pulse.every);
      if (phase - count * pulse.every < pulse.hold) {
        if (pulse.key) keys.add(pulse.key);
        else buttons.add(pulse.button);
        if (pulseCount[index] !== count) {
          pulseCount[index] = count;
          if (!io.step("pulse")) finish("action_limit");
        }
      }
    });
    return { keys, buttons };
  }

  async function reconcile(time) {
    const want = desired(time);
    for (const button of [...down.buttons]) {
      if (want.buttons.has(button)) continue;
      down.buttons.delete(button);
      await io.button(button, false);
    }
    for (const key of orderKeys(down.keys).reverse()) {
      if (want.keys.has(key)) continue;
      down.keys.delete(key);
      await io.press(key, false);
    }
    let sent = false;
    for (const key of orderKeys(want.keys)) {
      if (down.keys.has(key) || !running || !io.live()) continue;
      const pressed = await io.press(key, true);
      // A string is why the press was refused right before it went down (focus moved,
      // the pointer left the window): nothing went down, and the controls let go.
      if (typeof pressed === "string" && pressed) return refused(pressed);
      if (pressed === false) return finish("interrupted");
      down.keys.add(key);
      sent = true;
    }
    for (const button of want.buttons) {
      if (down.buttons.has(button) || !running || !io.live()) continue;
      const pressed = await io.button(button, true);
      if (typeof pressed === "string" && pressed) return refused(pressed);
      if (pressed === false) return finish("interrupted");
      down.buttons.add(button);
      sent = true;
    }
    return sent;
  }

  function refused(reason) {
    if (!running) return false;
    message = reason;
    const item = event("stopped", { reason });
    finish("check");
    wake(item);
    return false;
  }

  function velocity(time) {
    let dx = tracker && !tracker.lost ? trackVelocity.dx : state.turn.dx;
    let dy = tracker && !tracker.lost ? trackVelocity.dy : state.turn.dy;
    const current = reflex?.steps[reflex.index];
    if (current?.type === "look" && reflex.stepStarted !== null && time - reflex.stepStarted < current.seconds * 1000) {
      dx += current.dx / current.seconds;
      dy += current.dy / current.seconds;
    }
    return { dx, dy };
  }

  async function move(time) {
    const elapsed = lastMove === null ? TICK_MS : Math.min(MAX_TICK_GAP_MS, time - lastMove);
    lastMove = time;
    const { dx, dy } = velocity(time);
    accumulated.x += dx * elapsed / 1000;
    accumulated.y += dy * elapsed / 1000;
    const x = Math.trunc(accumulated.x);
    const y = Math.trunc(accumulated.y);
    if (!x && !y) return false;
    accumulated.x -= x;
    accumulated.y -= y;
    if (await io.moveBy(x, y) === false) {
      finish("interrupted");
      return false;
    }
    stepsSinceFrame.x += x;
    stepsSinceFrame.y += y;
    return true;
  }

  function advanceReflex(time) {
    if (!reflex) return;
    const current = reflex.steps[reflex.index];
    if (current && reflex.stepStarted === null) {
      reflex.stepStarted = time;
      if (reflex.index === 0 && reflex.firedAt !== null) {
        stats.reactionMs.push(time - reflex.firedAt);
        if (stats.reactionMs.length > STAT_SAMPLES) stats.reactionMs.shift();
      }
      return;
    }
    if (current && time - reflex.stepStarted >= current.seconds * 1000) {
      reflex.index += 1;
      reflex.stepStarted = null;
      if (reflex.index < reflex.steps.length) return advanceReflex(time);
    }
    if (reflex.index >= reflex.steps.length) {
      const { rule } = reflex;
      reflex = null;
      if (rule.then === "release") finish("watch_released");
    }
  }

  function fire(index, rule, amount, frameAt) {
    if (!io.step("watch")) return finish("action_limit");
    const item = event("watch", { rule: index + 1, when: rule.when, amount: round(amount, 2), ...(rule.intent ? { intent: rule.intent } : {}) });
    if (rule.steps.length) reflex = { rule, steps: rule.steps, index: 0, stepStarted: null, firedAt: frameAt };
    else if (rule.then === "release") finish("watch_released");
    if (rule.then !== "continue") wake(item);
  }

  function analyse(image, at, steps) {
    stats.frames += 1;
    const grey = greyFrame(image, ANALYSIS_WIDTH);
    const toWindow = 1 / grey.scale;
    if (lastGrey) {
      const shift = bestShift(lastGrey, grey);
      // Learn how far a mouse step turns the view, from frames where Rem turned enough and
      // the shift lined the frames up well. A target lock learns from its target instead:
      // a repeating pattern, such as a striped wall, can line up at the wrong shift.
      for (const [axis, moved] of [["x", shift.dx], ["y", shift.dy]]) {
        if (!state.track && Math.abs(steps[axis]) >= 12 && shift.diff < CHANGED_DIFF / 4) {
          const observed = (moved * toWindow) / steps[axis];
          if (Number.isFinite(observed) && Math.abs(observed) < 50) gain[axis] = gain[axis] === null ? observed : gain[axis] * 0.7 + observed * 0.3;
        }
      }
      if (shift.diff > CHANGED_DIFF && shift.share > CHANGED_SHARE) {
        const item = event("changed", { diff: round(shift.diff) });
        if (state.stopOn.includes("changed")) {
          finish("changed");
          wake(item);
        }
      }
    }
    lastGrey = grey;
    greys.push({ at, grey, turning: Boolean(steps.x || steps.y) });
    greys = greys.filter((item) => at - item.at <= STUCK_MS * 2);
    // Stuck: keys held for STUCK_MS with no turning, and the view hardly changed.
    if (state.hold.length && at - holdSince >= STUCK_MS && !greys.some((item) => at - item.at <= STUCK_MS && item.turning)) {
      // The newest frame at least STUCK_MS old.
      const old = greys.findLast((item) => at - item.at >= STUCK_MS);
      if (old) {
        const { diff } = frameDiff(grey, old.grey);
        if (diff < STUCK_DIFF && !stuckReported) {
          stuckReported = true;
          const item = event("stuck", { diff: round(diff, 2) });
          if (state.stopOn.includes("stuck")) {
            finish("stuck");
            wake(item);
          }
        } else if (diff >= STUCK_DIFF * 2) stuckReported = false;
      }
    }
    if (tracker && !tracker.lost) {
      // Where Rem's own turning since the last frame should have moved the target.
      const before = tracker.center;
      tracker.step(image, { x: gain.x === null ? 0 : steps.x * gain.x, y: gain.y === null ? 0 : steps.y * gain.y });
      if (!tracker.lost) {
        const after = tracker.center;
        for (const axis of ["x", "y"]) {
          if (Math.abs(steps[axis]) < 12) continue;
          // Only the size is learned here: a target moving on its own can make one frame
          // look reversed. The direction starts as a camera's (the view moves against the
          // mouse) and only the lock's own check below turns it around.
          const observed = Math.abs((after[axis] - before[axis]) / steps[axis]);
          if (!Number.isFinite(observed) || observed < 0.01 || observed > 20) continue;
          const sign = gain[axis] === null ? -1 : Math.sign(gain[axis]) || -1;
          gain[axis] = sign * (gain[axis] === null ? observed : Math.abs(gain[axis]) * 0.6 + observed * 0.4);
        }
      }
      if (tracker.lost) {
        trackVelocity = { dx: 0, dy: 0 };
        const item = event("lost", { score: round(tracker.score, 2) });
        if (state.stopOn.includes("lost")) finish("lost");
        wake(item);
      } else {
        // Turn toward the aim point: a share of the error each frame, through the learned
        // gain (window pixels per step). Until it's learned, assume one pixel per step in
        // the direction that brings the target toward the aim.
        const aim = state.track.aim ?? io.aim;
        const center = tracker.center;
        const error = { x: center.x - aim.x, y: center.y - aim.y };
        const dead = Math.max(2, io.window.width * 0.01);
        const rate = (axis, value) => {
          if (Math.abs(value) <= dead) return 0;
          const g = gain[axis] === null || Math.abs(gain[axis]) < 0.02 ? -1 : gain[axis];
          // Moving by s steps moves the target by g·s pixels; we want it to move by -error.
          const steps = (-value * 0.6) / g;
          return Math.max(-MAX_TRACK_RATE, Math.min(MAX_TRACK_RATE, steps / (WATCH_FRAME_MS / 1000)));
        };
        // A lock whose error keeps growing while it steers turns the wrong way: turn the
        // other way, at half the rate.
        for (const axis of ["x", "y"]) {
          const size = Math.abs(error[axis]);
          const steering = Math.abs(axis === "x" ? trackVelocity.dx : trackVelocity.dy) > 0;
          growing[axis] = steering && size > lastError[axis] + dead ? growing[axis] + 1 : 0;
          lastError[axis] = size;
          if (growing[axis] >= 3) {
            gain[axis] = -(gain[axis] === null ? -1 : gain[axis]) * 2;
            growing[axis] = 0;
            event("lock_reversed", { axis });
          }
        }
        trackVelocity = { dx: rate("x", error.x), dy: rate("y", error.y) };
      }
    }
    meters.forEach((meter, index) => {
      const rule = state.watch[index];
      if (!meter.armedAt) return;
      // Measured every frame, so a bar's baseline keeps following it during the cooldown.
      const { amount, rebase } = meter.meter.measure(image);
      if (at < meter.armedAt || amount < rule.by) return;
      rebase();
      meter.armedAt = at + RULE_COOLDOWN_MS;
      if (reflex) return;
      fire(index, rule, amount, at);
    });
  }

  async function captureFrame(time, need) {
    capturing = true;
    lastCapture = time;
    const steps = stepsSinceFrame;
    stepsSinceFrame = { x: 0, y: 0 };
    try {
      const started = now();
      const image = await io.capture();
      const at = now();
      stats.captureMs.push(at - started);
      if (stats.captureMs.length > STAT_SAMPLES) stats.captureMs.shift();
      if (!image || !running) return;
      if (!film.length || at - film.at(-1).at >= FILM_FRAME_MS - 10) {
        film.push({ at, image: shrinkImage(image) });
        film = film.filter((frame) => at - frame.at <= FILM_KEEP_MS);
      }
      if (tracker === undefined && state.track) {
        tracker = createTracker(image, state.track.box, { reference: io.reference?.() ?? null });
      }
      for (const meter of meters) {
        if (meter.meter) continue;
        meter.meter = createMeter(image, meter.rule);
        meter.armedAt = at;
      }
      if (need) {
        const begun = now();
        analyse(image, started, steps);
        stats.analysisMs.push(now() - begun);
        if (stats.analysisMs.length > STAT_SAMPLES) stats.analysisMs.shift();
      }
    } catch (error) {
      finish("failed", error);
    } finally {
      capturing = false;
    }
  }

  async function checkNow(time) {
    checking = true;
    lastCheck = time;
    try {
      const reason = await io.check();
      if (reason && running) {
        message = reason;
        const item = event("stopped", { reason });
        finish("check");
        wake(item);
      }
    } catch (error) {
      finish("failed", error);
    } finally {
      checking = false;
    }
  }

  function sleep(ms) {
    return new Promise((resolve) => {
      const timer = setTimeout(done, ms);
      function done() {
        clearTimeout(timer);
        wakeSleep = null;
        resolve();
      }
      wakeSleep = done;
    });
  }

  async function releaseAll() {
    let error = null;
    for (const button of [...down.buttons]) {
      down.buttons.delete(button);
      try { await io.button(button, false); } catch (caught) { error ??= caught; }
    }
    for (const key of orderKeys(down.keys).reverse()) {
      down.keys.delete(key);
      try { await io.press(key, false); } catch (caught) { error ??= caught; }
    }
    if (error) failure ??= error;
  }

  async function loop() {
    let next = now();
    try {
      while (running) {
        const time = now();
        if (!io.live()) { finish("interrupted"); break; }
        if (time >= leaseEnd) { finish("lease_ended"); break; }
        stats.ticks += 1;
        stats.late.push(Math.max(0, time - next));
        if (stats.late.length > STAT_SAMPLES) stats.late.shift();
        advanceReflex(time);
        const sent = await reconcile(time);
        if (!running) break;
        const moved = await move(now());
        if (!running) break;
        if ((sent || moved) && !confirmed) {
          confirmed = true;
          if (!await io.confirmOwn()) { finish("no_devices"); break; }
        }
        const reflexes = Boolean(state.stopOn.length || state.track || meters.length);
        const interval = reflexes ? WATCH_FRAME_MS : FILM_FRAME_MS;
        if (!capturing && time - lastCapture >= interval) void captureFrame(time, reflexes);
        if (!checking && time - lastCheck >= CHECK_MS) void checkNow(time);
        next += TICK_MS;
        const delay = next - now();
        if (delay < -TICK_MS * 3) next = now();
        await sleep(Math.max(0, delay));
      }
    } catch (error) {
      finish("failed", error);
    } finally {
      running = false;
      await releaseAll();
      const item = event("ended", { reason: endReason });
      wake(item);
      onEnd({ reason: endReason, error: failure });
      finished({ reason: endReason, error: failure });
    }
  }

  const runner = {
    get running() { return running; },
    get ended() { return ended; },
    get reason() { return endReason; },
    get message() { return message; },
    get error() { return failure; },
    get state() { return state; },
    get down() { return { keys: orderKeys(down.keys), buttons: [...down.buttons] }; },
    get gain() { return { ...gain }; },
    get tracker() { return tracker || null; },

    // Applies an update from prepareHeld: fields left out keep their value. The keys that
    // stay wanted stay down; the next tick lets go of the rest and presses the new ones.
    update(update, { first = false } = {}) {
      const time = now();
      if (update.hold !== undefined) {
        if (update.hold.some((key) => !state.hold.includes(key)) || !update.hold.length) holdSince = time;
        state.hold = update.hold;
        stuckReported = false;
      }
      if (update.buttons !== undefined) state.buttons = update.buttons;
      if (update.turn !== undefined) state.turn = update.turn;
      if (update.stopOn !== undefined) state.stopOn = update.stopOn;
      if (update.track !== undefined) {
        state.track = update.track;
        // Created from the next frame (captureFrame).
        tracker = update.track ? undefined : null;
        trackVelocity = { dx: 0, dy: 0 };
      }
      if (update.watch !== undefined) {
        state.watch = update.watch;
        meters = update.watch.map((rule) => ({ rule, meter: null, armedAt: 0 }));
      }
      if (update.pulse !== undefined) {
        state.pulse = update.pulse;
        pulseStart = time;
        pulseCount = update.pulse.map(() => -1);
      }
      if (update.turn !== undefined && (update.turn.dx || update.turn.dy)) greys = [];
      leaseEnd = time + (update.seconds ?? LEASE_SECONDS) * 1000;
      if (first) {
        running = true;
        holdSince = time;
        void loop();
      } else wakeSleep?.();
    },

    stop(reason = "released") {
      finish(reason);
      return ended;
    },

    // Waits up to ms, or until something Rem should hear about happens or it ends. cancel
    // (a promise) ends the wait early. Resolves to the event or null.
    waitFor(ms, cancel = null) {
      if (!running) return Promise.resolve(null);
      return new Promise((resolve) => {
        const done = (item) => {
          clearTimeout(timer);
          waiters.delete(done);
          resolve(item);
        };
        const timer = setTimeout(done, ms, null);
        waiters.add(done);
        cancel?.then(() => done(null));
      });
    },

    leaseLeft() {
      return running ? Math.max(0, (leaseEnd - now()) / 1000) : 0;
    },

    // What happened since the last report, and the filmstrip: up to MAX_FILM_FRAMES frames
    // from after since (a now() time), evenly spread, with their age at the time of reporting.
    report({ since = -Infinity } = {}) {
      const at = now();
      const fresh = events.slice(reported);
      reported = events.length;
      const frames = film.filter((frame) => frame.at >= since);
      const picked = frames.length <= MAX_FILM_FRAMES ? frames
        : Array.from({ length: MAX_FILM_FRAMES }, (_, index) => frames[Math.round(index * (frames.length - 1) / (MAX_FILM_FRAMES - 1))]);
      const late = percentile(stats.late, 0.9);
      const capture = percentile(stats.captureMs, 0.5);
      const reaction = percentile(stats.reactionMs, 0.5);
      return {
        summary: {
          active: running,
          ...(running ? {} : { ended: endReason }),
          leaseLeft: round(runner.leaseLeft(), 2),
          holding: orderKeys(down.keys),
          buttons: [...down.buttons],
          turn: state.turn,
          ...(state.track ? { tracking: tracker ? {
            lost: tracker.lost, score: round(tracker.score, 2),
            box: Object.fromEntries(Object.entries(tracker.box).map(([key, value]) => [key, Math.round(value)])),
          } : { starting: true } } : {}),
          ...(state.watch.length ? { watching: state.watch.length } : {}),
          ...(state.pulse.length ? { pulses: state.pulse.length } : {}),
          ...(gain.x !== null ? { pixelsPerStep: round(gain.x, 3) } : {}),
          events: fresh.map(({ kind, at: when, ...detail }) => ({ kind, secondsAgo: round((at - when) / 1000, 2), ...detail })),
          timing: {
            ticks: stats.ticks,
            tickLateP90Ms: round(late),
            frames: stats.frames,
            captureP50Ms: round(capture),
            ...(stats.analysisMs.length ? { analysisP90Ms: round(percentile(stats.analysisMs, 0.9)) } : {}),
            ...(reaction !== null ? { reflexP50Ms: round(reaction) } : {}),
          },
        },
        frames: picked.map((frame) => ({ secondsAgo: round((at - frame.at) / 1000, 2), image: frame.image })),
      };
    },

    stats() {
      return {
        ticks: stats.ticks,
        late: [...stats.late],
        captureMs: [...stats.captureMs],
        analysisMs: [...stats.analysisMs],
        reactionMs: [...stats.reactionMs],
        frames: stats.frames,
      };
    },
  };
  return runner;
}

module.exports = {
  BUTTONS,
  FILM_WIDTH,
  LEASE_SECONDS,
  MAX_FILM_FRAMES,
  MAX_LEASE_SECONDS,
  RETURN_SECONDS,
  STUCK_MS,
  TICK_MS,
  bestShift,
  createHeldRunner,
  createMeter,
  createTracker,
  frameDiff,
  greyFrame,
  heldInputs,
  heldRefusal,
  orderKeys,
  prepareHeld,
  shrinkImage,
};
