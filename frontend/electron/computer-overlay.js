// The bar shows what Rem is doing, with Stop always in reach; the mark window draws
// where Rem points or clicks. Text arrives from the main process and is set as text.
// Classic script: `document` and `location` are globals already, so read them by
// another name (redeclaring them is a SyntaxError and nothing would render).
const page = globalThis.document;
const kind = new URLSearchParams(globalThis.location.search).get("kind") || "bar";
const bridge = globalThis.computerOverlay;
const element = (id) => page.getElementById(id);

function button(label, className, onClick) {
  const item = page.createElement("button");
  item.type = "button";
  item.textContent = label;
  if (className) item.className = className;
  item.addEventListener("click", onClick);
  return item;
}

// Live voice's instruction queue, closed until the user opens it. The list
// mirrors the desktop's queue (computer-instructions.cjs) on every update.
let queueOpen = false;
let queueShown = "";

function queueSummary(items) {
  if (!items.length) return "Queue · empty";
  return `Queue · ${items.length} ${items.length === 1 ? "instruction" : "instructions"}`;
}

function renderQueue(items) {
  const section = element("queue");
  section.hidden = !Array.isArray(items);
  if (section.hidden) return;
  element("queue-summary").textContent = queueSummary(items);
  element("queue-toggle").setAttribute("aria-expanded", String(queueOpen));
  const list = element("queue-list");
  list.hidden = !queueOpen;
  const key = JSON.stringify(items);
  if (key === queueShown) return;
  queueShown = key;
  if (!items.length) {
    const empty = page.createElement("li");
    empty.className = "empty";
    empty.textContent = "Nothing queued. Say what to do next.";
    list.replaceChildren(empty);
    return;
  }
  list.replaceChildren(...items.map((item) => {
    const row = page.createElement("li");
    row.dataset.state = item.state === "running" ? "running" : "waiting";
    row.dir = "auto";
    if (item.state === "running") {
      const now = page.createElement("span");
      now.className = "now";
      now.textContent = "Now";
      row.append(now);
    }
    const text = page.createElement("span");
    text.textContent = item.text;
    row.append(text);
    return row;
  }));
}

// Rem's reply, from computer-overlay-markdown.js's tree. Every node is made with
// createElement and textContent. Links, pictures and video cards ask the main process
// to open or load them; it checks each address again.
let replyShown = null;

function hostOf(url) {
  try { return new URL(url).hostname.replace(/^www\./, ""); } catch { return ""; }
}

function openLink(event, url) {
  event.preventDefault();
  event.stopPropagation();
  bridge.send("link", "", url);
}

function inlineNodes(nodes) {
  return nodes.map((node) => {
    if (node.type === "text") return page.createTextNode(node.text);
    if (node.type === "br") return page.createElement("br");
    if (node.type === "code") {
      const code = page.createElement("code");
      code.textContent = node.text;
      return code;
    }
    if (node.type === "image") return imageButton(node);
    const tag = { strong: "strong", em: "em", del: "del", link: "a" }[node.type];
    if (!tag) return page.createTextNode("");
    const item = page.createElement(tag);
    if (node.type === "link") {
      item.href = node.url;
      item.title = node.url;
      item.addEventListener("click", (event) => openLink(event, node.url));
      item.addEventListener("auxclick", (event) => openLink(event, node.url));
    }
    item.append(...inlineNodes(node.children || []));
    return item;
  });
}

// An image waits for a click, which loads it through Raticode's backend, like an image
// in a chat reply without web sources: the button names the site it would contact.
function imageButton(node) {
  const item = button(`Show image${node.alt ? `: ${node.alt}` : ""} · loads from ${hostOf(node.url) || "the web"}`, "media-load", () => {
    item.disabled = true;
    item.textContent = `Loading image from ${hostOf(node.url) || "the web"}…`;
    bridge.send("image", "", node.url);
  });
  item.dataset.media = "image";
  item.dataset.url = node.url;
  item.dataset.alt = node.alt;
  item.title = node.url;
  return item;
}

function videoCard(node) {
  const card = page.createElement("a");
  card.className = "video";
  card.href = node.url;
  card.title = node.url;
  card.dataset.media = "preview";
  card.dataset.url = node.url;
  card.addEventListener("click", (event) => openLink(event, node.url));
  const thumb = page.createElement("span");
  thumb.className = "thumb";
  const play = page.createElement("span");
  play.className = "play";
  play.setAttribute("aria-hidden", "true");
  thumb.append(play);
  const text = page.createElement("span");
  text.className = "video-text";
  const title = page.createElement("span");
  title.className = "video-title";
  title.textContent = "YouTube video";
  const site = page.createElement("span");
  site.className = "video-site";
  site.textContent = "YouTube";
  text.append(title, site);
  card.append(thumb, text);
  bridge.send("preview", "", node.url);
  return card;
}

function blockNodes(blocks) {
  return blocks.map((block) => {
    if (block.type === "paragraph") {
      const item = page.createElement("p");
      item.append(...inlineNodes(block.children));
      return item;
    }
    if (block.type === "heading") {
      const item = page.createElement("p");
      item.className = `heading h${block.level}`;
      item.setAttribute("role", "heading");
      item.setAttribute("aria-level", String(block.level));
      item.append(...inlineNodes(block.children));
      return item;
    }
    if (block.type === "list") {
      const list = page.createElement(block.ordered ? "ol" : "ul");
      if (block.ordered && block.start !== 1) list.start = block.start;
      list.append(...block.items.map((itemBlocks) => {
        const item = page.createElement("li");
        item.append(...blockNodes(itemBlocks));
        return item;
      }));
      return list;
    }
    if (block.type === "quote") {
      const item = page.createElement("blockquote");
      item.append(...blockNodes(block.children));
      return item;
    }
    if (block.type === "code") {
      const pre = page.createElement("pre");
      const code = page.createElement("code");
      code.textContent = block.text;
      pre.append(code);
      return pre;
    }
    if (block.type === "rule") return page.createElement("hr");
    if (block.type === "table") {
      const wrap = page.createElement("div");
      wrap.className = "table";
      const table = page.createElement("table");
      const row = (cells, tag) => {
        const tr = page.createElement("tr");
        tr.append(...cells.map((cell) => {
          const item = page.createElement(tag);
          item.append(...inlineNodes(cell));
          return item;
        }));
        return tr;
      };
      const head = page.createElement("thead");
      head.append(row(block.head, "th"));
      const body = page.createElement("tbody");
      body.append(...block.rows.map((cells) => row(cells, "td")));
      table.append(head, body);
      wrap.append(table);
      return wrap;
    }
    if (block.type === "video") return videoCard(block);
    return page.createTextNode("");
  });
}

function renderReply(reply, text) {
  if (replyShown === text) return;
  replyShown = text;
  reply.replaceChildren(...blockNodes(globalThis.overlayMarkdown.overlayBlocks(text)));
  reply.scrollTop = 0;
}

// An image or a video's preview that the main process loaded through the backend. Its
// image is a data: address, the only kind the page's policy shows.
function showMedia(media) {
  if (kind !== "bar" || !media || typeof media.url !== "string") return;
  for (const item of element("reply").querySelectorAll("[data-media]")) {
    if (item.dataset.url !== media.url || item.dataset.media !== media.kind) continue;
    const image = typeof media.image === "string" && media.image.startsWith("data:image/") ? media.image : "";
    if (media.kind === "image") {
      if (!image) {
        item.disabled = false;
        item.textContent = `${item.dataset.alt || "Image"} · open ${hostOf(media.url) || "image"} in a browser tab`;
        item.onclick = (event) => openLink(event, media.url);
        continue;
      }
      const picture = page.createElement("img");
      picture.src = image;
      picture.alt = item.dataset.alt;
      const link = page.createElement("a");
      link.className = "picture";
      link.href = media.url;
      link.title = media.url;
      link.addEventListener("click", (event) => openLink(event, media.url));
      link.append(picture);
      picture.addEventListener("load", () => reportLayout(), { once: true });
      item.replaceWith(link);
    } else {
      if (typeof media.title === "string" && media.title) item.querySelector(".video-title").textContent = media.title;
      if (image) {
        const picture = page.createElement("img");
        picture.src = image;
        picture.alt = "";
        item.querySelector(".thumb").prepend(picture);
      }
    }
  }
  reportLayout();
}

function renderBar(state) {
  const bar = element("bar");
  bar.hidden = false;
  bar.dataset.paused = String(Boolean(state.paused));
  bar.dataset.waiting = String(Boolean(state.approvals?.length));
  // A microphone that delivers no sound isn't "on" in any way that helps: say so.
  bar.dataset.mic = state.micProblem ? "problem" : "";
  const muted = Boolean(state.voice && state.muted);
  bar.dataset.muted = String(muted);
  const mic = state.voiceSource === "phone" ? (state.micProblem ? "Phone mic" : "Phone mic on") : state.micProblem ? "Mic" : "Mic on";
  element("who").textContent = muted ? `Live voice · ${state.voiceSource === "phone" ? "Phone mic muted" : "Muted"}`
    : state.voiceStatus ? `${mic} · ${state.voiceStatus}`
      : state.voice === "starting" ? "Live voice" : state.voice ? `Live voice · ${mic}` : state.label || "Rem";
  // Live voice's microphone button: pressed while muted.
  const mute = element("mute");
  mute.hidden = !state.voice || !state.canMute;
  mute.setAttribute("aria-pressed", String(muted));
  mute.title = muted ? "Unmute (M in Raticode)" : "Mute (M in Raticode)";
  element("status").textContent = state.status || "Rem is using your computer.";
  element("hint").hidden = !state.hint;
  element("hint").textContent = state.hint || "";
  // The paired phone's screen preview is open. Stop on this bar ends it.
  element("watching").hidden = !state.watching || Boolean(state.idle);
  // Pause is how the user pauses Rem: moving the mouse doesn't. Resume gives control back.
  element("pause").hidden = Boolean(state.paused || state.idle || state.firstUse || state.approvals?.length);
  element("resume").hidden = !state.paused;
  const waiting = state.paused || state.approvals?.length;
  element("thread").hidden = !state.hasThread || Boolean(waiting);
  renderQueue(state.queue);
  const reply = element("reply");
  element("message").hidden = !state.reply || Boolean(waiting);
  reply.dataset.failed = String(Boolean(state.failed));
  renderReply(reply, state.reply || "");
  const list = element("approvals");
  list.dataset.firstUse = String(Boolean(state.firstUse));
  list.replaceChildren(...(state.approvals || []).map((approval) => {
    const row = page.createElement("div");
    const warning = approval.kind === "action" && approval.text.startsWith("Warning:");
    const question = approval.kind === "question" && !state.firstUse;
    row.className = warning ? "approval warning" : question ? "approval question" : "approval";
    const text = page.createElement("p");
    text.textContent = approval.text;
    if (approval.note) {
      // Rem's note on a question it directs: that it's checking what you said, or why
      // this one is yours. It goes with the question.
      const words = page.createElement("div");
      words.className = "approval-words";
      const note = page.createElement("p");
      note.className = "approval-note";
      note.textContent = approval.note;
      words.append(text, note);
      row.append(words);
    } else row.append(text);
    if (approval.kind === "question") {
      for (const [index, choice] of (approval.choices || []).entries()) {
        const primary = state.firstUse && index === 0;
        row.append(button(choice, primary ? "preferred" : "", () => bridge.send("answer", approval.id, choice)));
      }
    } else {
      row.append(button("Deny", "", () => bridge.send("answer", approval.id, "deny")));
      row.append(button(warning ? "Allow once" : "Allow", "allow", () => bridge.send("answer", approval.id, "allow")));
    }
    return row;
  }));
}

function renderMark(mark, state) {
  mark.dataset.kind = state.kind || "circle";
  const { cx, cy, arrow, labelLeft, labelInset, labelY, bounds, left, top } = state.placement;
  mark.style.left = left + "px";
  mark.style.top = top + "px";
  mark.style.width = bounds.width + "px";
  mark.style.height = bounds.height + "px";
  if (arrow) mark.querySelector("polygon").setAttribute("points", arrow.join(" "));
  else {
    const ring = mark.querySelector(".ring");
    ring.style.width = ring.style.height = state.placement.size + "px";
    ring.style.left = cx + "px";
    ring.style.top = cy + "px";
  }
  const label = mark.querySelector(".label");
  label.textContent = state.label || "";
  label.style.left = labelLeft ? "auto" : labelInset + "px";
  label.style.right = labelLeft ? labelInset + "px" : "auto";
  label.style.maxWidth = Math.min(252, bounds.width - labelInset) + "px";
  const height = Math.ceil(label.getBoundingClientRect().height);
  label.style.top = Math.max(0, Math.min(bounds.height - height, Math.round(labelY - height / 2))) + "px";
}

function box(item, origin = { x: 0, y: 0 }) {
  if (!item || item.hidden) return null;
  const bounds = item.getBoundingClientRect();
  return bounds.width > 0 && bounds.height > 0
    ? { x: bounds.x - origin.x, y: bounds.y - origin.y, width: bounds.width, height: bounds.height } : null;
}

// After the page lays out, tell the main process what it drew: without a compositor the
// window's transparent part shows black, so the window is cut to these boxes.
function reportLayout(version) {
  globalThis.requestAnimationFrame(() => {
    if (kind === "mark") {
      const labels = Array.from(element("marks").children, (mark) =>
        box(mark.querySelector(".label"), mark.getBoundingClientRect()));
      bridge.layout({ version, labels });
    } else bridge.layout({ card: box(element("bar")) });
  });
}

// Rem's drawings (kind=draw): arrows, highlight boxes, circles, a spotlight, numbered
// steps and callouts, painted on one canvas the size of this display. The window takes
// no input. Every stroke sits on a dark halo and every label on a dark card, so both
// read on light and dark apps. Without a compositor ("plain") there are no see-through
// fills or animation, and the page reports the painted rows so the window can be cut
// to them.
const PALETTE = { cyan: "#22d3ee", yellow: "#facc15", pink: "#f472b6", green: "#4ade80", orange: "#fb923c" };
const HALO = "rgba(9, 9, 11, 0.82)";
const FONT = '600 13px system-ui, "Segoe UI", Roboto, sans-serif';
const STEP_FONT = '700 15px system-ui, "Segoe UI", Roboto, sans-serif';
const ENTER_MS = 320;
const PULSE_MS = 1600;
const PULSES = 3;
const LEAVE_MS = 220;
const STEP_RADIUS = 15;
const LABEL_WIDTH = 240;
let drawing = null;
let enteredAt = 0;
let leavingAt = 0;
let keepClear = [];
let frame = 0;

const reducedMotion = () => Boolean(globalThis.matchMedia?.("(prefers-reduced-motion: reduce)").matches);
const easeOut = (t) => 1 - (1 - t) ** 3;

function roundRect(context, x, y, width, height, radius) {
  const r = Math.max(0, Math.min(radius, width / 2, height / 2));
  context.beginPath();
  context.moveTo(x + r, y);
  context.arcTo(x + width, y, x + width, y + height, r);
  context.arcTo(x + width, y + height, x, y + height, r);
  context.arcTo(x, y + height, x, y, r);
  context.arcTo(x, y, x + width, y, r);
  context.closePath();
}

function wrapLines(context, text, max) {
  const lines = [];
  let line = "";
  for (const word of text.split(" ")) {
    const next = line ? `${line} ${word}` : word;
    if (!line || context.measureText(next).width <= max) line = next;
    else {
      lines.push(line);
      line = word;
    }
  }
  if (line) lines.push(line);
  if (lines.length > 3) lines.splice(2, lines.length, `${lines[2]}…`);
  // A long word can't wrap: cut it to the card.
  return lines.map((item) => {
    let cut = item;
    while (cut.length > 1 && context.measureText(cut).width > max) cut = `${cut.slice(0, -2)}…`;
    return cut;
  });
}

function measureLabel(context, text) {
  context.font = FONT;
  const lines = wrapLines(context, text, LABEL_WIDTH);
  const width = Math.ceil(Math.max(...lines.map((line) => context.measureText(line).width))) + 23;
  return { lines, width, height: lines.length * 18 + 12 };
}

const overlapping = (a, b, pad = 4) => a.x < b.x + b.width + pad && b.x < a.x + a.width + pad
  && a.y < b.y + b.height + pad && b.y < a.y + a.height + pad;

// The first spot that fits on the display and clears the bar, the other labels and
// what the drawings point at; failing that, the first that fits.
function placeLabel(spots, size, taken, width, height) {
  const boxes = spots.map(([x, y]) => ({ x: Math.round(x), y: Math.round(y), width: size.width, height: size.height }));
  const fits = (box) => box.x >= 4 && box.y >= 4 && box.x + box.width <= width - 4 && box.y + box.height <= height - 4;
  const clamp = (box) => ({ ...box, x: Math.max(4, Math.min(width - 4 - box.width, box.x)), y: Math.max(4, Math.min(height - 4 - box.height, box.y)) });
  return boxes.find((box) => fits(box) && !taken.some((other) => overlapping(box, other)))
    ?? boxes.find(fits) ?? clamp(boxes[0]);
}

// Where an arrow starts and ends. Without fromX/fromY it comes from the display's
// middle, so it always has room. Given the box of what it points at, it aims at the
// box's centre and stops 6 px outside its edge, so the whole control, label and all,
// stays readable. Given only a point, it stops 12 px short of it.
const ARROW_GAP = 6;
const POINT_GAP = 12;
const ARROW_LENGTH = 120;

function arrowLine(item, width, height) {
  const boxed = item.width > 0 && item.height > 0;
  const tip = boxed ? { x: item.x + item.width / 2, y: item.y + item.height / 2 } : { x: item.x, y: item.y };
  // How far back from the tip the arrow ends, coming from direction (dx, dy).
  const clearance = (dx, dy) => (boxed
    ? Math.min((item.width / 2 + ARROW_GAP) / Math.max(Math.abs(dx), 1e-6), (item.height / 2 + ARROW_GAP) / Math.max(Math.abs(dy), 1e-6))
    : POINT_GAP);
  let back = item.fromX === undefined ? null : { x: item.fromX - tip.x, y: item.fromY - tip.y };
  if (!back || Math.hypot(back.x, back.y) < 1) back = { x: width / 2 - tip.x, y: height / 2 - tip.y };
  if (Math.hypot(back.x, back.y) < 1) back = { x: 1, y: 1 };
  const reach = Math.hypot(back.x, back.y);
  const d = { x: back.x / reach, y: back.y / reach };
  const gap = clearance(d.x, d.y);
  // A tail given inside the target, or too close to it, moves out along the same line.
  const length = item.fromX === undefined ? gap + ARROW_LENGTH : Math.max(reach, gap + 48);
  const tail = { x: tip.x + d.x * length, y: tip.y + d.y * length };
  return { tail, end: { x: tip.x + d.x * gap, y: tip.y + d.y * gap }, u: { x: -d.x, y: -d.y } };
}

// What each drawing covers, for labels to keep off.
function itemBox(item, width, height) {
  if (item.type === "box" || item.type === "spotlight") return { x: item.x - 6, y: item.y - 6, width: item.width + 12, height: item.height + 12 };
  if (item.type === "circle") return { x: item.x - item.radius - 4, y: item.y - item.radius - 4, width: 2 * item.radius + 8, height: 2 * item.radius + 8 };
  if (item.type === "arrow") {
    const { tail, end } = arrowLine(item, width, height);
    const line = { x: Math.min(tail.x, end.x) - 10, y: Math.min(tail.y, end.y) - 10, width: Math.abs(tail.x - end.x) + 20, height: Math.abs(tail.y - end.y) + 20 };
    if (!item.width) return line;
    // Labels keep off the control the arrow shows, too.
    const left = Math.min(line.x, item.x - 4);
    const top = Math.min(line.y, item.y - 4);
    return { x: left, y: top, width: Math.max(line.x + line.width, item.x + item.width + 4) - left, height: Math.max(line.y + line.height, item.y + item.height + 4) - top };
  }
  const r = item.type === "step" ? STEP_RADIUS + 3 : 8;
  return { x: item.x - r, y: item.y - r, width: 2 * r, height: 2 * r };
}

function labelSpots(item, size, width, height) {
  const { width: w, height: h } = size;
  const gap = 10;
  if (item.type === "box" || item.type === "spotlight") {
    return [[item.x, item.y - h - gap], [item.x, item.y + item.height + gap], [item.x + item.width - w, item.y - h - gap], [item.x + 8, item.y + 8]];
  }
  if (item.type === "arrow") {
    const { tail, u } = arrowLine(item, width, height);
    const back = Math.abs(u.x) * w / 2 + Math.abs(u.y) * h / 2 + 8;
    const cx = tail.x - u.x * back;
    const cy = tail.y - u.y * back;
    return [[cx - w / 2, cy - h / 2], [tail.x + gap, tail.y - h / 2], [tail.x - w - gap, tail.y - h / 2], [tail.x - w / 2, tail.y + gap], [tail.x - w / 2, tail.y - h - gap]];
  }
  if (item.type === "callout") {
    const d = 18;
    return [[item.x + d, item.y + d], [item.x - d - w, item.y + d], [item.x + d, item.y - d - h], [item.x - d - w, item.y - d - h]];
  }
  const r = item.type === "circle" ? item.radius : STEP_RADIUS;
  return [[item.x + r + gap, item.y - h / 2], [item.x - r - gap - w, item.y - h / 2], [item.x - w / 2, item.y + r + gap], [item.x - w / 2, item.y - r - gap - h]];
}

// Labels are placed once per scene, in order, so later ones avoid earlier ones.
function layoutLabels(context, items, width, height) {
  const taken = [...keepClear, ...items.map((item) => itemBox(item, width, height))];
  return items.map((item) => {
    if (!item.label) return null;
    const size = measureLabel(context, item.label);
    const box = placeLabel(labelSpots(item, size, width, height), size, taken, width, height);
    taken.push(box);
    return { ...box, lines: size.lines };
  });
}

function strokeTwice(context, color, width, draw) {
  context.lineJoin = "round";
  context.lineCap = "round";
  context.strokeStyle = HALO;
  context.lineWidth = width + 5;
  draw();
  context.stroke();
  context.strokeStyle = color;
  context.lineWidth = width;
  draw();
  context.stroke();
}

function paintLabel(context, label, color, callout) {
  roundRect(context, label.x, label.y, label.width, label.height, 8);
  context.fillStyle = "rgba(24, 24, 27, 0.95)";
  context.fill();
  context.strokeStyle = callout ? color : "rgba(255, 255, 255, 0.16)";
  context.lineWidth = callout ? 1.5 : 1;
  context.stroke();
  context.fillStyle = color;
  roundRect(context, label.x + 5, label.y + 6, 3, label.height - 12, 1.5);
  context.fill();
  context.font = FONT;
  context.textBaseline = "middle";
  context.fillStyle = "#f4f4f5";
  label.lines.forEach((line, i) => context.fillText(line, label.x + 14, label.y + 6 + 9 + i * 18));
}

// One frame. grow is the entrance (0 to 1), pulse the attention ring (0 to 1, or null).
function paintItem(context, item, { grow, pulse, plain, width, height }) {
  const color = PALETTE[item.color] || PALETTE.cyan;
  const ring = (path) => {
    if (pulse === null) return;
    context.save();
    context.globalAlpha *= 0.55 * (1 - pulse);
    context.strokeStyle = color;
    context.lineWidth = 3;
    path(4 + pulse * 12);
    context.stroke();
    context.restore();
  };
  if (item.type === "box" || item.type === "spotlight") {
    const inflate = (1 - grow) * 8;
    const box = (pad) => roundRect(context, item.x - pad - inflate, item.y - pad - inflate, item.width + 2 * (pad + inflate), item.height + 2 * (pad + inflate), 8 + pad);
    if (item.type === "box" && !plain) {
      context.save();
      context.globalAlpha *= 0.2 * grow;
      context.fillStyle = color;
      box(3);
      context.fill();
      context.restore();
    }
    strokeTwice(context, color, item.type === "box" ? 4 : 3, () => box(3));
    ring((pad) => box(3 + pad));
  } else if (item.type === "circle") {
    const r = item.radius * (0.85 + 0.15 * grow);
    const circle = (pad) => { context.beginPath(); context.arc(item.x, item.y, r + pad, 0, 2 * Math.PI); };
    if (!plain) {
      context.save();
      context.globalAlpha *= 0.14 * grow;
      context.fillStyle = color;
      circle(0);
      context.fill();
      context.restore();
    }
    strokeTwice(context, color, 4, () => circle(0));
    ring((pad) => circle(pad));
  } else if (item.type === "arrow") {
    const { tail, end, u } = arrowLine(item, width, height);
    const tip = { x: tail.x + (end.x - tail.x) * grow, y: tail.y + (end.y - tail.y) * grow };
    const head = 18;
    const base = { x: tip.x - u.x * head, y: tip.y - u.y * head };
    const n = { x: -u.y * 10, y: u.x * 10 };
    const shaft = () => { context.beginPath(); context.moveTo(tail.x, tail.y); context.lineTo(base.x + u.x * 4, base.y + u.y * 4); };
    const arrowhead = () => {
      context.beginPath();
      context.moveTo(tip.x, tip.y);
      context.lineTo(base.x + n.x, base.y + n.y);
      context.lineTo(base.x - n.x, base.y - n.y);
      context.closePath();
    };
    strokeTwice(context, color, 5, shaft);
    context.lineWidth = 5;
    context.strokeStyle = HALO;
    arrowhead();
    context.stroke();
    context.fillStyle = color;
    arrowhead();
    context.fill();
  } else if (item.type === "step") {
    const r = STEP_RADIUS * (0.6 + 0.4 * grow);
    const badge = (pad) => { context.beginPath(); context.arc(item.x, item.y, r + pad, 0, 2 * Math.PI); };
    badge(3);
    context.fillStyle = HALO;
    context.fill();
    badge(0);
    context.fillStyle = color;
    context.fill();
    context.font = STEP_FONT;
    context.textAlign = "center";
    context.textBaseline = "middle";
    context.fillStyle = "#09090b";
    context.fillText(String(item.number), item.x, item.y + 1);
    context.textAlign = "start";
    ring((pad) => badge(3 + pad));
  } else if (item.type === "callout") {
    const dot = (pad) => { context.beginPath(); context.arc(item.x, item.y, 5 + pad, 0, 2 * Math.PI); };
    dot(3);
    context.fillStyle = HALO;
    context.fill();
    dot(0);
    context.fillStyle = color;
    context.fill();
    ring((pad) => dot(pad));
  }
}

// The leader from a callout's dot to the nearest corner of its card.
function paintLeader(context, item, label) {
  const x = item.x < label.x ? label.x + 2 : label.x + label.width - 2;
  const y = item.y < label.y ? label.y + 2 : label.y + label.height - 2;
  strokeTwice(context, PALETTE[item.color] || PALETTE.cyan, 2, () => {
    context.beginPath();
    context.moveTo(item.x, item.y);
    context.lineTo(x, y);
  });
}

function paintDrawing(time) {
  const canvas = element("drawing");
  const context = canvas.getContext("2d");
  const ratio = globalThis.devicePixelRatio || 1;
  context.setTransform(ratio, 0, 0, ratio, 0, 0);
  context.clearRect(0, 0, canvas.width, canvas.height);
  if (!drawing) return false;
  const { items, width, height, plain, labels } = drawing;
  const still = plain || reducedMotion();
  const age = time - enteredAt;
  const grow = still ? 1 : easeOut(Math.min(1, age / ENTER_MS));
  const pulse = still || age < ENTER_MS || age > ENTER_MS + PULSES * PULSE_MS ? null : ((age - ENTER_MS) % PULSE_MS) / PULSE_MS;
  const fade = leavingAt ? Math.max(0, 1 - (time - leavingAt) / LEAVE_MS) : 1;
  context.globalAlpha = fade;
  const spotlight = items.find((item) => item.type === "spotlight");
  if (spotlight && !plain) {
    // Dim the rest of the display and cut the spotlight's box back out.
    context.save();
    context.globalAlpha = fade * grow;
    context.fillStyle = "rgba(9, 9, 11, 0.5)";
    context.fillRect(0, 0, width, height);
    // An opaque cut: destination-out removes as much as the fill covers.
    context.globalCompositeOperation = "destination-out";
    context.globalAlpha = 1;
    context.fillStyle = "#000";
    roundRect(context, spotlight.x - 3, spotlight.y - 3, spotlight.width + 6, spotlight.height + 6, 11);
    context.fill();
    context.restore();
  }
  // Strokes and labels keep off the bar and protected windows; the dim above passes under it, so no bright
  // patch is left around Stop.
  context.save();
  // Areas can touch or overlap, so each is cut out on its own.
  for (const area of keepClear) {
    context.beginPath();
    context.rect(0, 0, width, height);
    context.rect(area.x - 6, area.y - 6, area.width + 12, area.height + 12);
    context.clip("evenodd");
  }
  items.forEach((item, i) => {
    if (item.type === "callout" && labels[i]) paintLeader(context, item, labels[i]);
    paintItem(context, item, { grow, pulse, plain, width, height });
  });
  context.globalAlpha = fade * (still ? 1 : Math.min(1, age / ENTER_MS));
  items.forEach((item, i) => { if (labels[i]) paintLabel(context, labels[i], PALETTE[item.color] || PALETTE.cyan, item.type === "callout"); });
  context.restore();
  context.globalAlpha = 1;
  return !still && (leavingAt ? fade > 0 : age < ENTER_MS + PULSES * PULSE_MS);
}

function animate() {
  globalThis.cancelAnimationFrame(frame);
  const step = (time) => {
    if (paintDrawing(time)) frame = globalThis.requestAnimationFrame(step);
  };
  frame = globalThis.requestAnimationFrame(step);
}

// The painted rows, merged into rectangles in DIPs, for a window without a compositor.
function paintedRects() {
  const canvas = element("drawing");
  const ratio = globalThis.devicePixelRatio || 1;
  const { data, width } = canvas.getContext("2d").getImageData(0, 0, canvas.width, canvas.height);
  for (let band = Math.max(1, Math.ceil(2 * ratio)); ; band *= 2) {
    const rects = [];
    let open = [];
    for (let top = 0; top < canvas.height; top += band) {
      const spans = [];
      let start = -1;
      for (let x = 0; x <= width; x += 1) {
        let painted = false;
        for (let y = top; x < width && y < Math.min(canvas.height, top + band) && !painted; y += 1) painted = data[(y * width + x) * 4 + 3] > 0;
        if (painted && start < 0) start = x;
        if (!painted && start >= 0) {
          spans.push([Math.floor(start / ratio), Math.ceil(x / ratio)]);
          start = -1;
        }
      }
      const y = Math.floor(top / ratio);
      const bottom = Math.ceil(Math.min(canvas.height, top + band) / ratio);
      const next = [];
      for (const [left, right] of spans) {
        const found = open.find((item) => item.x === left && item.x + item.width === right);
        if (found) found.height = bottom - found.y;
        else rects.push({ x: left, y, width: right - left, height: bottom - y });
        next.push(found ?? rects.at(-1));
      }
      open = next;
    }
    if (rects.length <= 2000 || band >= 64) return rects;
  }
}

function showDrawing(state) {
  const canvas = element("drawing");
  if ("keepClear" in state && !("drawing" in state)) {
    keepClear = Array.isArray(state.keepClear) ? state.keepClear : [];
    if (!drawing) return;
    drawing.labels = layoutLabels(canvas.getContext("2d"), drawing.items, drawing.width, drawing.height);
  } else if (state.leaving) {
    if (!drawing || leavingAt) return;
    leavingAt = globalThis.performance.now();
    if (drawing.plain || reducedMotion()) drawing = null;
  } else {
    drawing = state.drawing || null;
    leavingAt = 0;
    enteredAt = globalThis.performance.now();
    globalThis.cancelAnimationFrame(frame);
    if (!drawing) {
      paintDrawing(0);
      canvas.hidden = true;
      return;
    }
    keepClear = Array.isArray(drawing.keepClear) ? drawing.keepClear : [];
    const ratio = globalThis.devicePixelRatio || 1;
    canvas.width = Math.round(drawing.width * ratio);
    canvas.height = Math.round(drawing.height * ratio);
    canvas.style.width = `${drawing.width}px`;
    canvas.style.height = `${drawing.height}px`;
    canvas.hidden = false;
    drawing.labels = layoutLabels(canvas.getContext("2d"), drawing.items, drawing.width, drawing.height);
  }
  // Paint the first frame now, even while the window is hidden, then report it so the
  // window shows with this drawing and never a stale one.
  const running = paintDrawing(globalThis.performance.now());
  if (drawing && !state.leaving) bridge.layout({ version: drawing.version, rects: drawing.plain ? paintedRects() : [] });
  if (running) animate();
}

element("thread").addEventListener("click", () => bridge.send("thread"));
element("queue-toggle").addEventListener("click", () => {
  queueOpen = !queueOpen;
  element("queue-toggle").setAttribute("aria-expanded", String(queueOpen));
  element("queue-list").hidden = !queueOpen;
  // The window grows or shrinks to the card.
  reportLayout();
});
element("stop").addEventListener("click", () => bridge.send("stop"));
element("pause").addEventListener("click", () => bridge.send("pause"));
element("resume").addEventListener("click", () => bridge.send("resume"));
element("mute").addEventListener("click", () => bridge.send("mute"));
element("dismiss").addEventListener("click", () => bridge.send("dismiss"));
bridge.onMedia(showMedia);
bridge.onState((state) => {
  if (kind === "draw") return showDrawing(state);
  if (kind === "mark") {
    const { marks } = state;
    const container = element("marks");
    container.replaceChildren(...marks.map(() => element("mark").content.cloneNode(true)));
    marks.forEach((target, i) => renderMark(container.children[i], target));
  } else renderBar(state);
  reportLayout(state.version);
});
