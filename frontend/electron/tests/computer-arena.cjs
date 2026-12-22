"use strict";
// A small first-person arena for RT Computer Use's held controls, on a private X display
// (Xvfb). It plays like a game without being one: its own process reads raw XInput 2 key,
// button and relative mouse events from every device, as a game that captured the pointer
// does, moves a player through a walled room 60 times a second, and draws the view in its
// window with ordinary X11 requests: raycast walls with striped faces, a floor and a sky,
// a red target that can drift sideways, and a health bar. Nothing in it is specific to any
// real game; the tests measure the control plane against what the arena logged.
//
// Run as a script: node computer-arena.cjs <display> <x> <y> <width> <height>. It answers
// one JSON line per command on stdin: state, reset, hit, target, box, bar, quit.
// startArena() starts it and wraps those commands.
const { spawn } = require("node:child_process");
const readline = require("node:readline");
const { X11Client } = require("../x11-client.cjs");

const FOV = (70 * Math.PI) / 180;
// Each relative mouse step turns the view 0.1° (yaw) or 0.08° (pitch is not drawn).
const TURN_PER_STEP = (0.1 * Math.PI) / 180;
const WALK = 2.2; // cells a second
const RUN = 2;
const RADIUS = 0.22;
const COLUMNS = 80;
const MAP = [
  "############",
  "#..........#",
  "#..........#",
  "#...##.....#",
  "#...##.....#",
  "#..........#",
  "#.......#..#",
  "#.......#..#",
  "#..........#",
  "#..........#",
  "#..........#",
  "############",
];
const wall = (x, y) => MAP[Math.floor(y)]?.[Math.floor(x)] !== ".";
const BAR = { x: 16, y: -16, width: 100, height: 8 };

function rgb([r, g, b]) {
  return (Math.round(r) << 16) | (Math.round(g) << 8) | Math.round(b);
}

async function runArena([display, x0, y0, w0, h0]) {
  const origin = { x: Number(x0), y: Number(y0) };
  const size = { width: Number(w0), height: Number(h0) };
  const client = new X11Client({ display });
  await client.connect();
  const words = X11Client.words;
  const id = client.ridBase + 1;
  const gc = client.ridBase + 2;
  // Each frame is drawn off screen and copied in whole, as a game presents its frames, so a
  // capture never catches one half drawn.
  const back = client.ridBase + 3;
  client.send(1, 0, words(id, client.root, origin.x | (origin.y << 16), size.width | (size.height << 16), 0, 0, 0x2, 0x000000));
  const name = Buffer.from("raticode-arena\0RaticodeArena\0", "latin1");
  const title = Buffer.from("Arena — held controls", "utf8");
  for (const [property, type, value] of [["WM_CLASS", "STRING", name], ["_NET_WM_NAME", "UTF8_STRING", title]]) {
    const header = words(id, await client.atom(property), await client.atom(type), 8, value.length);
    client.send(18, 0, Buffer.concat([header, value, Buffer.alloc((4 - (value.length % 4)) % 4)]));
  }
  client.mapWindow(id);
  client.send(55, 0, words(gc, id, 0x4, 0xffffff)); // CreateGC with a foreground
  client.send(53, 24, words(back, id, size.width | (size.height << 16))); // CreatePixmap
  await client.sync();
  client.setInputFocus(id);
  await client.sync();

  // Raw input, as a game reads it.
  const xi = await client.extension("XInputExtension");
  await client.xiQueryVersion(xi);
  const first = client.minKeycode;
  const mapping = await client.keyboardMapping(first, client.maxKeycode - first + 1);
  const keyName = (keycode) => {
    const symbol = mapping.keysyms[(keycode - first) * mapping.perKeycode];
    return { 0xffe1: "shift", 0xffe3: "ctrl", 0xffe9: "alt", 0x20: "space" }[symbol] ?? (symbol >= 0x20 && symbol < 0x7f ? String.fromCharCode(symbol) : `k${keycode}`);
  };
  const keys = new Set();
  const buttons = new Set();
  const log = [];
  const started = performance.now();
  const at = () => performance.now() - started;
  client.xiSelectRaw(xi, ["Motion", "ButtonPress", "ButtonRelease", "KeyPress", "KeyRelease"]);
  let player = { x: 2.5, y: 9.5, heading: -Math.PI / 2 };
  let health = 1;
  let target = null;
  let contactSince = null;
  let turnedAt = -Infinity;
  client.on("event", (event) => {
    const raw = X11Client.rawEvent(event, xi);
    if (!raw) return;
    if (raw.kind === "motion") {
      player.heading += raw.dx * TURN_PER_STEP;
      if (raw.dx) turnedAt = at();
    } else if (raw.kind === "key") {
      const key = keyName(raw.detail);
      if (raw.press) keys.add(key); else keys.delete(key);
      log.push({ at: at(), kind: raw.press ? "down" : "up", key });
    } else if (raw.detail >= 1 && raw.detail <= 3) {
      if (raw.press) buttons.add(raw.detail); else buttons.delete(raw.detail);
      log.push({ at: at(), kind: raw.press ? "press" : "release", button: raw.detail });
    }
  });

  // Statistics the tests read: time walking, time walking while turning, wall contact.
  const stats = { walkingMs: 0, turningWhileWalkingMs: 0, contacts: [], steps: 0 };
  function simulate(dt) {
    const forward = (keys.has("w") ? 1 : 0) - (keys.has("s") ? 1 : 0);
    const side = (keys.has("d") ? 1 : 0) - (keys.has("a") ? 1 : 0);
    const turning = at() - turnedAt < 50;
    if (forward || side) {
      stats.walkingMs += dt * 1000;
      if (turning) stats.turningWhileWalkingMs += dt * 1000;
      const speed = WALK * (keys.has("shift") ? RUN : 1) * dt;
      const length = Math.hypot(forward, side);
      const dx = (Math.cos(player.heading) * forward - Math.sin(player.heading) * side) / length * speed;
      const dy = (Math.sin(player.heading) * forward + Math.cos(player.heading) * side) / length * speed;
      const free = (x, y) => !wall(x - RADIUS, y - RADIUS) && !wall(x + RADIUS, y - RADIUS) && !wall(x - RADIUS, y + RADIUS) && !wall(x + RADIUS, y + RADIUS);
      const before = { ...player };
      if (free(player.x + dx, player.y)) player.x += dx;
      if (free(player.x, player.y + dy)) player.y += dy;
      const moved = Math.hypot(player.x - before.x, player.y - before.y);
      if (moved < speed * 0.2) {
        if (contactSince === null) {
          contactSince = at();
          stats.contacts.push({ at: contactSince });
        }
      } else contactSince = null;
    } else contactSince = null;
    if (target?.speed) {
      target.x += Math.cos(target.direction) * target.speed * dt;
      target.y += Math.sin(target.direction) * target.speed * dt;
      if (wall(target.x, target.y)) target.direction += Math.PI;
    }
  }

  // The target's bearing from the view's centre, in radians (positive: to the right).
  function bearing() {
    if (!target) return null;
    let angle = Math.atan2(target.y - player.y, target.x - player.x) - player.heading;
    while (angle > Math.PI) angle -= 2 * Math.PI;
    while (angle < -Math.PI) angle += 2 * Math.PI;
    return angle;
  }
  const focal = size.width / 2 / Math.tan(FOV / 2);
  function targetBox() {
    const angle = bearing();
    if (angle === null || Math.abs(angle) > FOV / 2) return null;
    const distance = Math.hypot(target.x - player.x, target.y - player.y) * Math.cos(angle);
    const centre = size.width / 2 + Math.tan(angle) * focal;
    const height = Math.min(size.height, (size.height * 0.6) / distance);
    const width = height * 0.5;
    return { x: centre - width / 2, y: size.height / 2 - height / 2, width, height };
  }

  let frame = 0;
  function draw() {
    frame += 1;
    const sky = size.height / 2;
    const requests = [];
    const fill = (color, x, y, w, h) => requests.push([rgb(color), x, y, w, h]);
    fill([120, 145, 175], 0, 0, size.width, sky);
    fill([78, 66, 52], 0, sky, size.width, size.height - sky);
    const columnWidth = size.width / COLUMNS;
    const depth = [];
    for (let column = 0; column < COLUMNS; column += 1) {
      const angle = player.heading + Math.atan(((column + 0.5) * columnWidth - size.width / 2) / focal);
      const dx = Math.cos(angle);
      const dy = Math.sin(angle);
      // DDA through the grid.
      let mapX = Math.floor(player.x);
      let mapY = Math.floor(player.y);
      const stepX = dx < 0 ? -1 : 1;
      const stepY = dy < 0 ? -1 : 1;
      const deltaX = Math.abs(1 / dx);
      const deltaY = Math.abs(1 / dy);
      let sideX = (dx < 0 ? player.x - mapX : mapX + 1 - player.x) * deltaX;
      let sideY = (dy < 0 ? player.y - mapY : mapY + 1 - player.y) * deltaY;
      let side = 0;
      for (let guard = 0; guard < 64; guard += 1) {
        if (sideX < sideY) { sideX += deltaX; mapX += stepX; side = 0; } else { sideY += deltaY; mapY += stepY; side = 1; }
        if (wall(mapX + 0.5, mapY + 0.5)) break;
      }
      const distance = (side === 0 ? sideX - deltaX : sideY - deltaY) * Math.cos(angle - player.heading);
      depth.push(distance);
      const hit = side === 0 ? player.y + distance / Math.cos(angle - player.heading) * dy : player.x + distance / Math.cos(angle - player.heading) * dx;
      const stripe = Math.floor((hit - Math.floor(hit)) * 6) % 2;
      const shade = Math.max(0.35, 1 - distance / 12) * (side ? 0.8 : 1);
      const base = stripe ? [190, 170, 130] : [150, 120, 95];
      const height = Math.min(size.height, size.height / Math.max(distance, 0.05));
      fill(base.map((value) => value * shade), Math.round(column * columnWidth), Math.round(sky - height / 2), Math.ceil(columnWidth), Math.round(height));
    }
    const box = targetBox();
    if (box) {
      const column = Math.max(0, Math.min(COLUMNS - 1, Math.floor((box.x + box.width / 2) / columnWidth)));
      const distance = Math.hypot(target.x - player.x, target.y - player.y);
      if (distance < depth[column]) {
        fill([215, 35, 35], Math.round(box.x), Math.round(box.y), Math.round(box.width), Math.round(box.height));
        fill([250, 230, 60], Math.round(box.x + box.width * 0.3), Math.round(box.y + box.height * 0.15), Math.round(box.width * 0.4), Math.round(box.height * 0.12));
      }
    }
    const bar = { ...BAR, y: size.height + BAR.y };
    fill([35, 35, 35], bar.x - 2, bar.y - 2, bar.width + 4, bar.height + 4);
    if (health > 0) fill([60, 200, 80], bar.x, bar.y, Math.round(bar.width * health), bar.height);
    let colour = -1;
    for (const [color, x, y, w, h] of requests) {
      if (w <= 0 || h <= 0) continue;
      if (color !== colour) {
        client.send(56, 0, words(gc, 0x4, color)); // ChangeGC foreground
        colour = color;
      }
      const body = Buffer.alloc(16);
      body.writeUInt32LE(back, 0);
      body.writeUInt32LE(gc, 4);
      body.writeInt16LE(x, 8);
      body.writeInt16LE(y, 10);
      body.writeUInt16LE(w, 12);
      body.writeUInt16LE(h, 14);
      client.send(70, 0, body); // PolyFillRectangle
    }
    client.send(62, 0, words(back, id, gc, 0, 0, size.width | (size.height << 16))); // CopyArea
  }

  // Like a game that captured the mouse, the arena keeps the pointer at its centre: it
  // reads only raw motion, so the pointer's position never turns the view.
  function warpToCentre() {
    client.send(41, 0, Buffer.concat([words(0, id, 0, 0), Buffer.from(new Int16Array([size.width / 2, size.height / 2]).buffer)]));
  }
  let last = performance.now();
  const timer = setInterval(() => {
    const time = performance.now();
    simulate(Math.min(0.05, (time - last) / 1000));
    last = time;
    draw();
    warpToCentre();
  }, 16);

  const commands = {
    state: () => ({
      player, health, keys: [...keys], buttons: [...buttons], log, stats, frame,
      bearing: bearing(), targetBox: targetBox(), now: at(), window: { ...origin, ...size, id },
      bar: { ...BAR, y: size.height + BAR.y },
    }),
    reset: ({ x = 2.5, y = 9.5, heading = -90 }) => {
      player = { x, y, heading: (heading * Math.PI) / 180 };
      health = 1;
      target = null;
      log.length = 0;
      Object.assign(stats, { walkingMs: 0, turningWhileWalkingMs: 0, contacts: [], steps: 0 });
      return {};
    },
    hit: ({ amount = 0.2 }) => {
      health = Math.max(0, health - amount);
      return { at: at() };
    },
    target: ({ x, y, speed = 0, direction = 0 }) => {
      target = { x, y, speed, direction: (direction * Math.PI) / 180 };
      return {};
    },
    quit: () => {
      clearInterval(timer);
      setTimeout(() => process.exit(0), 10);
      return {};
    },
  };
  const lines = readline.createInterface({ input: process.stdin });
  lines.on("line", (line) => {
    const { id: request, command, ...args } = JSON.parse(line);
    let reply;
    try { reply = { id: request, ok: true, value: commands[command](args) }; } catch (error) { reply = { id: request, ok: false, error: error.message }; }
    process.stdout.write(`${JSON.stringify(reply)}\n`);
  });
  process.stdout.write(`${JSON.stringify({ ready: true, window: id })}\n`);
}

// Starts the arena in its own process, so its drawing never delays the control plane's
// timers, and returns { call(command, args), close() }.
function startArena(display, { x = 40, y = 40, width = 320, height = 240 } = {}) {
  const child = spawn(process.execPath, [__filename, display, x, y, width, height], { stdio: ["pipe", "pipe", "inherit"] });
  const pending = new Map();
  let next = 0;
  let readyResolve;
  const ready = new Promise((resolve, reject) => {
    readyResolve = resolve;
    child.once("exit", (code) => reject(new Error(`The arena exited (${code}) before it was ready.`)));
  });
  readline.createInterface({ input: child.stdout }).on("line", (line) => {
    const message = JSON.parse(line);
    if (message.ready) return readyResolve(message);
    const waiter = pending.get(message.id);
    pending.delete(message.id);
    if (message.ok) waiter?.resolve(message.value); else waiter?.reject(new Error(message.error));
  });
  return {
    ready,
    call(command, args = {}) {
      const id = (next += 1);
      return new Promise((resolve, reject) => {
        pending.set(id, { resolve, reject });
        child.stdin.write(`${JSON.stringify({ id, command, ...args })}\n`);
      });
    },
    close() {
      child.stdin.end();
      child.kill();
    },
  };
}

if (require.main === module) {
  runArena(process.argv.slice(2)).catch((error) => {
    process.stderr.write(`${error.stack}\n`);
    process.exit(1);
  });
}

module.exports = { FOV, TURN_PER_STEP, startArena };
