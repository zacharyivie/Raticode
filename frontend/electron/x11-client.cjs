// A small X11 protocol client, enough to place one program's window inside
// another. Raticode speaks the protocol directly so the desktop app needs no
// native module and no extra system tools.
const { EventEmitter } = require("node:events");
const fs = require("node:fs");
const net = require("node:net");
const os = require("node:os");
const path = require("node:path");

const EVENT = {
  ButtonPress: 4, MotionNotify: 6, LeaveNotify: 8, FocusIn: 9, FocusOut: 10,
  CreateNotify: 16, DestroyNotify: 17, UnmapNotify: 18, MapNotify: 19,
  ReparentNotify: 21, ConfigureNotify: 22, PropertyNotify: 28,
};
const MASK = {
  ButtonPress: 1 << 2, LeaveWindow: 1 << 5, PointerMotion: 1 << 6, StructureNotify: 1 << 17,
  SubstructureNotify: 1 << 19, FocusChange: 1 << 21, PropertyChange: 1 << 22,
};
const REPLAY_POINTER = 2;
const REVERT_TO_PARENT = 2;
const ANY_BUTTON = 0;
const ANY_MODIFIER = 0x8000;
const GRAB_SYNC = 0;
const GRAB_ASYNC = 1;
const MAX_PROPERTY_WORDS = 4096;

function pad4(length) {
  return (4 - (length % 4)) % 4;
}

// ":1", ":1.0", "unix:1", "/tmp/.X11-unix/X1". Remote displays aren't used:
// the browser has to run beside Raticode anyway.
function parseDisplay(display) {
  const match = /^(?:unix)?:(\d+)(?:\.\d+)?$/.exec(String(display || ""));
  if (match) return { number: match[1], socket: `/tmp/.X11-unix/X${match[1]}` };
  // Linux abstract sockets use the same local name with a leading NUL.
  const address = String(display || "");
  const socket = /^\/.*\/X(\d+)(?:\.\d+)?$/.exec(address.startsWith("\0") ? address.slice(1) : address);
  return socket ? { number: socket[1], socket: address.replace(/\.\d+$/, "") } : null;
}

// The cookie from an Xauthority file for this display, if it has one.
function readAuthority(number, { env = process.env, home = os.homedir(), hostname = os.hostname(), read = fs.readFileSync } = {}) {
  const file = env.XAUTHORITY || path.join(home, ".Xauthority");
  let data;
  try { data = read(file); } catch { return null; }
  let offset = 0;
  const field = () => {
    const length = data.readUInt16BE(offset);
    const value = data.subarray(offset + 2, offset + 2 + length);
    offset += 2 + length;
    return value;
  };
  let fallback = null;
  try {
    while (offset < data.length) {
      const family = data.readUInt16BE(offset);
      offset += 2;
      const address = field().toString();
      const display = field().toString();
      const name = field().toString();
      const secret = field();
      if (name !== "MIT-MAGIC-COOKIE-1" || (display && display !== number)) continue;
      if (family === 65535) fallback ||= { name, data: Buffer.from(secret) };
      if (family === 256 && address === hostname) return { name, data: Buffer.from(secret) };
      if (family === 256) fallback ||= { name, data: Buffer.from(secret) };
    }
  } catch {
    // A short or damaged file: use whatever was found before it.
  }
  return fallback;
}

// SHAPE extension request numbers and values.
const SHAPE_RECTANGLES = 1;
const SHAPE_MASK = 2;
const SHAPE_SET = 0;
const SHAPE_SUBTRACT = 3;
const SHAPE_BOUNDING = 0;

// X-Resource (XRes 1.2) QueryClientIds and its LocalClientPID mask.
const XRES_QUERY_CLIENT_IDS = 4;
const XRES_CLIENT_PID_MASK = 2;

// XInput 2: an extension's events arrive as GenericEvent with more words after the first 32
// bytes. Raw events go to the root window and name the device that made them; from
// XI 2.1 on, a client gets them even while another client, such as a game, grabs the
// pointer or keyboard.
const GENERIC_EVENT = 35;
const XI_SELECT_EVENTS = 46;
const XI_QUERY_VERSION = 47;
const XI_QUERY_DEVICE = 48;
const XI_ALL_MASTER_DEVICES = 1;
const XI_VALUATOR_CLASS = 2;
const XI_RAW = Object.freeze({ KeyPress: 13, KeyRelease: 14, ButtonPress: 15, ButtonRelease: 16, Motion: 17 });

class X11Client extends EventEmitter {
  constructor(options = {}) {
    super();
    this.options = options;
    this.pending = new Map();
    this.sequence = 0;
    this.partial = null;
    this.atoms = new Map();
    this.closed = false;
    this.ready = false;
  }

  connect() {
    const display = parseDisplay(this.options.display ?? process.env.DISPLAY);
    if (!display) return Promise.reject(new Error(`Raticode can't use the display "${this.options.display ?? process.env.DISPLAY ?? ""}".`));
    return new Promise((resolve, reject) => {
      const socket = net.connect(display.socket);
      this.socket = socket;
      this.setup = { resolve, reject };
      socket.once("error", (error) => {
        this.setup?.reject(error);
        this.setup = null;
        this.emit("closed", error);
      });
      socket.on("close", () => this.closeFromServer());
      socket.on("data", (chunk) => this.receive(chunk));
      socket.once("connect", () => {
        const auth = readAuthority(display.number, this.options) || { name: "", data: Buffer.alloc(0) };
        const name = Buffer.from(auth.name);
        const header = Buffer.alloc(12);
        header.write("l", 0);
        header.writeUInt16LE(11, 2);
        header.writeUInt16LE(name.length, 6);
        header.writeUInt16LE(auth.data.length, 8);
        socket.write(Buffer.concat([header, name, Buffer.alloc(pad4(name.length)), auth.data, Buffer.alloc(pad4(auth.data.length))]));
      });
    });
  }

  closeFromServer() {
    if (this.closed) return;
    this.closed = true;
    this.partial = null;
    const error = new Error("The display connection closed.");
    for (const { reject } of this.pending.values()) reject(error);
    this.pending.clear();
    this.setup?.reject(error);
    this.setup = null;
    this.emit("closed");
  }

  // flush: send what is still queued first, such as the releases of held keys, then
  // close. Without it the socket is dropped at once and queued requests may be lost.
  close({ flush = false } = {}) {
    this.closed = true;
    this.partial = null;
    const socket = this.socket;
    if (flush && socket && !socket.destroyed) {
      socket.end();
      const timer = setTimeout(() => socket.destroy(), 1000);
      timer.unref?.();
      socket.once("close", () => clearTimeout(timer));
    } else socket?.destroy();
    this.pending.clear();
  }

  receive(chunk) {
    while (chunk.length) {
      const partial = this.partial;
      const buffered = partial?.bytes ?? 0;
      let length = partial?.length;
      // Both setup and normal packets give their length in the first eight bytes.
      if (!length && buffered + chunk.length >= 8) {
        const header = partial ? Buffer.concat([...partial.parts, chunk], 8) : chunk;
        if (this.setup) length = 8 + header.readUInt16LE(6) * 4;
        // A reply and an extension's generic event (XI2 raw input) carry more words.
        else length = [1, GENERIC_EVENT].includes(header[0] & 0x7f) ? 32 + header.readUInt32LE(4) * 4 : 32;
      }
      // Keep the socket buffers until the packet is complete. Concatenating on
      // each read would copy the beginning of a screenshot hundreds of times.
      if (!length || buffered + chunk.length < length) {
        this.partial ??= { parts: [], bytes: 0 };
        this.partial.parts.push(chunk);
        this.partial.bytes += chunk.length;
        this.partial.length = length;
        return;
      }
      const end = length - buffered;
      let packet = chunk.subarray(0, end);
      chunk = chunk.subarray(end);
      if (partial) {
        partial.parts.push(packet);
        packet = Buffer.concat(partial.parts, length);
        this.partial = null;
      }
      if (this.setup) {
        if (!this.parseSetup(packet)) return;
        continue;
      }
      const type = packet[0] & 0x7f;
      if (type === 0) this.handleError(packet);
      else if (type === 1) this.handleReply(packet);
      else this.emit("event", { type, sent: Boolean(packet[0] & 0x80), data: packet });
    }
  }

  parseSetup(reply) {
    const { resolve, reject } = this.setup;
    this.setup = null;
    if (reply[0] !== 1) {
      const reason = reply.subarray(8, 8 + reply[1]).toString() || "the display refused the connection";
      reject(new Error(reason));
      return false;
    }
    const body = reply.subarray(8);
    this.ridBase = body.readUInt32LE(4);
    this.ridMask = body.readUInt32LE(8);
    this.maxRequest = body.readUInt16LE(18);
    const vendor = body.readUInt16LE(16);
    const screens = body[20];
    const formats = body[21];
    const offset = 32 + vendor + pad4(vendor) + formats * 8;
    if (!screens) { reject(new Error("The display has no screens.")); return false; }
    this.root = body.readUInt32LE(offset);
    this.screenWidth = body.readUInt16LE(offset + 20);
    this.screenHeight = body.readUInt16LE(offset + 22);
    this.minKeycode = body[26];
    this.maxKeycode = body[27];
    this.ready = true;
    resolve(this);
    return true;
  }

  handleError(packet) {
    const sequence = packet.readUInt16LE(2);
    const pending = this.pending.get(sequence);
    const code = packet[1];
    if (pending) {
      this.pending.delete(sequence);
      pending.reject(Object.assign(new Error(`X11 error ${code}`), { code }));
      return;
    }
    // Requests with no reply fail here, usually because a window has closed.
    this.emit("x11-error", { code, sequence, major: packet[10] });
  }

  handleReply(packet) {
    const pending = this.pending.get(packet.readUInt16LE(2));
    if (!pending) return;
    this.pending.delete(packet.readUInt16LE(2));
    pending.resolve(packet);
  }

  send(opcode, detail, body = Buffer.alloc(0)) {
    if (this.closed || !this.ready) throw new Error("The display connection is closed.");
    const header = Buffer.alloc(4);
    header[0] = opcode;
    header[1] = detail;
    header.writeUInt16LE((4 + body.length + pad4(body.length)) / 4, 2);
    this.socket.write(Buffer.concat([header, body, Buffer.alloc(pad4(body.length))]));
    this.sequence = (this.sequence + 1) & 0xffff;
    return this.sequence;
  }

  request(opcode, detail, body) {
    return new Promise((resolve, reject) => {
      try {
        const sequence = this.send(opcode, detail, body);
        this.pending.set(sequence, { resolve, reject });
      } catch (error) {
        reject(error);
      }
    });
  }

  // Waits until the server has handled everything sent so far.
  sync() {
    return this.request(43, 0);
  }

  // QueryKeymap returns one bit per keycode. A short reply can't prove
  // that the keyboard is clear after a lost release acknowledgement.
  async allKeysUp() {
    const reply = await this.request(44, 0);
    return reply.length === 40 && reply.subarray(8).every((byte) => byte === 0);
  }

  static words(...values) {
    const body = Buffer.alloc(values.length * 4);
    values.forEach((value, index) => body.writeUInt32LE(value >>> 0, index * 4));
    return body;
  }

  async atom(name) {
    if (this.atoms.has(name)) return this.atoms.get(name);
    const text = Buffer.from(name);
    const body = Buffer.alloc(4 + text.length + pad4(text.length));
    body.writeUInt16LE(text.length, 0);
    text.copy(body, 4);
    const reply = await this.request(16, 0, body);
    const atom = reply.readUInt32LE(8);
    this.atoms.set(name, atom);
    return atom;
  }

  selectInput(window, mask) {
    return this.send(2, 0, X11Client.words(window, 1 << 11, mask));
  }

  mapWindow(window) { return this.send(8, 0, X11Client.words(window)); }
  unmapWindow(window) { return this.send(10, 0, X11Client.words(window)); }

  reparentWindow(window, parent, x, y) {
    const body = Buffer.alloc(12);
    body.writeUInt32LE(window, 0);
    body.writeUInt32LE(parent, 4);
    body.writeInt16LE(x, 8);
    body.writeInt16LE(y, 10);
    return this.send(7, 0, body);
  }

  configureWindow(window, { x, y, width, height, raise = false }) {
    let mask = 0;
    const values = [];
    if (x !== undefined) { mask |= 1; values.push(x); }
    if (y !== undefined) { mask |= 2; values.push(y); }
    if (width !== undefined) { mask |= 4; values.push(width); }
    if (height !== undefined) { mask |= 8; values.push(height); }
    if (raise) { mask |= 64; values.push(0); }
    const body = Buffer.alloc(8 + values.length * 4);
    body.writeUInt32LE(window, 0);
    body.writeUInt16LE(mask, 4);
    values.forEach((value, index) => body.writeInt32LE(value, 8 + index * 4));
    return this.send(12, 0, body);
  }

  // Tells a window its position after a change it can't see itself (its parent
  // moved), as a window manager does. Without it, menus open in the wrong place.
  sendConfigureNotify(window, { x, y, width, height }) {
    const event = Buffer.alloc(32);
    event[0] = EVENT.ConfigureNotify;
    event.writeUInt32LE(window, 4);
    event.writeUInt32LE(window, 8);
    event.writeInt16LE(x, 16);
    event.writeInt16LE(y, 18);
    event.writeUInt16LE(width, 20);
    event.writeUInt16LE(height, 22);
    return this.send(25, 0, Buffer.concat([X11Client.words(window, MASK.StructureNotify), event]));
  }

  setInputFocus(window) {
    return this.send(42, REVERT_TO_PARENT, X11Client.words(window, 0));
  }

  async inputFocus() {
    return (await this.request(43, 0)).readUInt32LE(8);
  }

  // GetSelectionOwner: the window that holds a selection such as CLIPBOARD, or 0 for none.
  async selectionOwner(selection) {
    return (await this.request(23, 0, X11Client.words(selection))).readUInt32LE(8);
  }

  // Lets Raticode hear a click on the window just before the window does, as a
  // window manager does for click-to-focus. allowClick must be called each time.
  grabClicks(window) {
    const body = Buffer.alloc(20);
    body.writeUInt32LE(window, 0);
    body.writeUInt16LE(MASK.ButtonPress, 4);
    body[6] = GRAB_SYNC;
    body[7] = GRAB_ASYNC;
    body[16] = ANY_BUTTON;
    body.writeUInt16LE(ANY_MODIFIER, 18);
    return this.send(28, 1, body);
  }

  allowClick() {
    return this.send(35, REPLAY_POINTER, X11Client.words(0));
  }

  async queryTree(window) {
    const reply = await this.request(15, 0, X11Client.words(window));
    const count = reply.readUInt16LE(16);
    return {
      root: reply.readUInt32LE(8),
      parent: reply.readUInt32LE(12),
      children: Array.from({ length: count }, (_, index) => reply.readUInt32LE(32 + index * 4)),
    };
  }

  async geometry(window) {
    const reply = await this.request(14, 0, X11Client.words(window));
    return { x: reply.readInt16LE(12), y: reply.readInt16LE(14), width: reply.readUInt16LE(16), height: reply.readUInt16LE(18) };
  }

  async attributes(window) {
    const reply = await this.request(3, 0, X11Client.words(window));
    // class is a CARD16 at byte 12; bytes 14 and 15 are the bit and window gravity.
    return { mapState: reply[26], overrideRedirect: Boolean(reply[27]), class: reply.readUInt16LE(12) };
  }

  async translate(window, target, x = 0, y = 0) {
    const body = Buffer.alloc(12);
    body.writeUInt32LE(window, 0);
    body.writeUInt32LE(target, 4);
    body.writeInt16LE(x, 8);
    body.writeInt16LE(y, 10);
    const reply = await this.request(40, 0, body);
    return { x: reply.readInt16LE(12), y: reply.readInt16LE(14) };
  }

  async property(window, name, limit = MAX_PROPERTY_WORDS) {
    const atom = await this.atom(name);
    const reply = await this.request(20, 0, X11Client.words(window, atom, 0, 0, limit));
    const format = reply[1];
    const type = reply.readUInt32LE(8);
    const bytesAfter = reply.readUInt32LE(12);
    const count = reply.readUInt32LE(16);
    const length = count * (format / 8);
    const absent = format === 0 && type === 0 && count === 0 && bytesAfter === 0;
    // subarray alone silently shortens a value if the item count exceeds the packet.
    if (reply.length !== 32 + length + pad4(length) || length > limit * 4
        || (!absent && (!type || ![8, 16, 32].includes(format)))) {
      throw new Error(`Malformed X11 property reply for ${name}.`);
    }
    return { format, type, bytesAfter, value: reply.subarray(32, 32 + length) };
  }

  async cardinal(window, name) {
    const { format, value } = await this.property(window, name, 1);
    return format === 32 && value.length >= 4 ? value.readUInt32LE(0) : 0;
  }

  async text(window, name) {
    return (await this.property(window, name)).value.toString("utf8");
  }

  async atoms32(window, name, expectedType) {
    // Read again from offset zero. The order can change between requests, so
    // appending the tail of a newer list could lose a window or count it twice.
    const initialLimit = 64;
    for (const limit of [initialLimit, MAX_PROPERTY_WORDS]) {
      const { format, type, bytesAfter, value } = await this.property(window, name, limit);
      if (format === 0 && limit === initialLimit) return []; // The property is absent.
      if (format !== 32 || (expectedType !== undefined && type !== expectedType) || bytesAfter % 4 !== 0) {
        throw new Error(`Invalid X11 property for ${name}.`);
      }
      if (bytesAfter === 0) {
        return Array.from({ length: value.length / 4 }, (_, index) => value.readUInt32LE(index * 4));
      }
    }
    throw new Error(`X11 did not return the complete ${name} list.`);
  }

  // BGRA pixels of part of a window.
  async image(window, x, y, width, height) {
    const body = Buffer.alloc(16);
    body.writeUInt32LE(window, 0);
    body.writeInt16LE(x, 4);
    body.writeInt16LE(y, 6);
    body.writeUInt16LE(width, 8);
    body.writeUInt16LE(height, 10);
    body.writeUInt32LE(0xffffffff, 12);
    const reply = await this.request(73, 2, body);
    // receive() bounds each packet and never reuses it, so masking can write
    // directly to these pixels even when a socket read held several replies.
    return { width, height, depth: reply[1], data: reply.subarray(32) };
  }

  async extension(name) {
    const text = Buffer.from(name);
    const body = Buffer.alloc(4 + text.length + pad4(text.length));
    body.writeUInt16LE(text.length, 0);
    text.copy(body, 4);
    const reply = await this.request(98, 0, body);
    return reply[8] ? reply[9] : 0;
  }

  // XRes QueryClientIds with the LocalClientPID mask: the process ID behind the client
  // that created each window, as the X server took it from the client's socket
  // credentials. Unlike _NET_WM_PID, the window can't set it. Asks once per client
  // (the bits of a window ID above ridMask) and returns window → pid for the windows
  // whose client the server has a pid for; it leaves out the rest, such as a client
  // that connected over the network.
  async clientPids(major, windows) {
    if (!Number.isInteger(this.ridMask) || this.ridMask <= 0) throw new Error("The display connection has no resource ID mask.");
    const clientOf = (window) => (window & ~this.ridMask) >>> 0;
    const clients = [...new Set(windows.map(clientOf))];
    if (!clients.length) return new Map();
    const body = Buffer.alloc(4 + clients.length * 8);
    body.writeUInt32LE(clients.length, 0);
    clients.forEach((client, index) => {
      body.writeUInt32LE(client, 4 + index * 8);
      body.writeUInt32LE(XRES_CLIENT_PID_MASK, 8 + index * 8);
    });
    const reply = await this.request(major, XRES_QUERY_CLIENT_IDS, body);
    const count = reply.readUInt32LE(8);
    const pids = new Map();
    let offset = 32;
    // Each value: the client (as an ID base), the mask it answers, the length of its
    // CARD32 list in bytes, then the list. A pid is one CARD32.
    for (let index = 0; index < count; index += 1) {
      if (offset + 12 > reply.length) throw new Error("Malformed XRes client ID reply.");
      const client = reply.readUInt32LE(offset);
      const mask = reply.readUInt32LE(offset + 4);
      const length = reply.readUInt32LE(offset + 8);
      offset += 12;
      if (length % 4 || offset + length > reply.length) throw new Error("Malformed XRes client ID reply.");
      const pid = length === 4 ? reply.readUInt32LE(offset) : 0;
      if (mask === XRES_CLIENT_PID_MASK && pid > 0 && pid <= 0x7fffffff && clients.includes(client)) pids.set(client, pid);
      offset += length;
    }
    return new Map(windows.filter((window) => pids.has(clientOf(window))).map((window) => [window, pids.get(clientOf(window))]));
  }

  // SHAPE: cuts rectangles out of a window, so what Raticode draws over the
  // Gecko tab (a menu) shows through a hole instead of the whole page hiding.
  // rects are { x, y, width, height } relative to the window.
  shapeWindow(major, window, width, height, rects) {
    const encode = (list) => {
      const body = Buffer.alloc(list.length * 8);
      list.forEach((rect, index) => {
        body.writeInt16LE(rect.x, index * 8);
        body.writeInt16LE(rect.y, index * 8 + 2);
        body.writeUInt16LE(rect.width, index * 8 + 4);
        body.writeUInt16LE(rect.height, index * 8 + 6);
      });
      return body;
    };
    const request = (operation, list) => {
      const head = Buffer.alloc(12);
      head[0] = operation;
      head[1] = SHAPE_BOUNDING;
      head[2] = 0;
      head.writeUInt32LE(window, 4);
      return this.send(major, SHAPE_RECTANGLES, Buffer.concat([head, encode(list)]));
    };
    request(SHAPE_SET, [{ x: 0, y: 0, width, height }]);
    if (rects.length) request(SHAPE_SUBTRACT, rects);
  }

  // Back to the window's own rectangle.
  unshapeWindow(major, window) {
    const body = Buffer.alloc(16);
    body[0] = SHAPE_SET;
    body[1] = SHAPE_BOUNDING;
    body.writeUInt32LE(window, 4);
    body.writeUInt32LE(0, 12);
    return this.send(major, SHAPE_MASK, body);
  }

  // Where the pointer is on the root window.
  async pointer() {
    const reply = await this.request(38, 0, X11Client.words(this.root));
    // QueryPointer's mask stores buttons 1 through 5 above the modifier bits.
    const buttons = (reply.readUInt16LE(24) >> 8) & 0x1f;
    return { x: reply.readInt16LE(16), y: reply.readInt16LE(18), buttons };
  }

  // The keysyms on each keycode, from first for count keycodes.
  async keyboardMapping(first, count) {
    const reply = await this.request(101, 0, Buffer.from([first, count, 0, 0]));
    const perKeycode = reply[1];
    const total = reply.readUInt32LE(4);
    const keysyms = Array.from({ length: total }, (_, index) => reply.readUInt32LE(32 + index * 4));
    return { perKeycode, keysyms };
  }

  // Puts keysyms on one keycode (an empty list clears it), as xdotool does to type
  // characters the keyboard layout lacks.
  changeKeyboardMapping(keycode, keysyms, perKeycode) {
    const body = Buffer.alloc(4 + perKeycode * 4);
    body[0] = keycode;
    body[1] = perKeycode;
    for (let index = 0; index < perKeycode; index += 1) body.writeUInt32LE(keysyms[index] >>> 0 || 0, 4 + index * 4);
    return this.send(100, 1, body);
  }

  // XIQueryVersion: says which XI2 version this client speaks, which the server needs
  // before any other XI2 request. Returns the version the server agreed to.
  async xiQueryVersion(major, wanted = [2, 2]) {
    const body = Buffer.alloc(4);
    body.writeUInt16LE(wanted[0], 0);
    body.writeUInt16LE(wanted[1], 2);
    const reply = await this.request(major, XI_QUERY_VERSION, body);
    return { major: reply.readUInt16LE(8), minor: reply.readUInt16LE(10) };
  }

  // XIQueryDevice for every device: its id, use (1 master pointer, 2 master keyboard,
  // 3 slave pointer, 4 slave keyboard, 5 floating), the master it is attached to, its name,
  // and absolute: whether its first axis reports positions, not distances, as Xwayland's
  // own pointer and a drawing tablet do.
  async xiDevices(major) {
    const reply = await this.request(major, XI_QUERY_DEVICE, Buffer.from([0, 0, 0, 0]));
    const count = reply.readUInt16LE(8);
    const devices = [];
    let offset = 32;
    for (let index = 0; index < count; index += 1) {
      if (offset + 12 > reply.length) throw new Error("Malformed XInput device reply.");
      const id = reply.readUInt16LE(offset);
      const use = reply.readUInt16LE(offset + 2);
      const attachment = reply.readUInt16LE(offset + 4);
      const classes = reply.readUInt16LE(offset + 6);
      const nameLength = reply.readUInt16LE(offset + 8);
      offset += 12;
      const name = reply.subarray(offset, offset + nameLength).toString("utf8");
      offset += nameLength + pad4(nameLength);
      let absolute = false;
      for (let item = 0; item < classes; item += 1) {
        if (offset + 4 > reply.length) throw new Error("Malformed XInput device reply.");
        const words = reply.readUInt16LE(offset + 2);
        if (!words) throw new Error("Malformed XInput device reply.");
        // A valuator class: its number at 6 and its mode (1 absolute) at 40.
        if (reply.readUInt16LE(offset) === XI_VALUATOR_CLASS && words * 4 >= 44 && offset + 44 <= reply.length
          && reply.readUInt16LE(offset + 6) === 0) absolute = reply[offset + 40] === 1;
        offset += words * 4;
      }
      devices.push({ id, use, attachment, name, absolute });
    }
    return devices;
  }

  // XISelectEvents for raw input from every master device on the root, so each event
  // names the slave device behind it. types: XI_RAW names; none turns them off again.
  xiSelectRaw(major, types) {
    const mask = Buffer.alloc(4);
    for (const type of types) mask.writeUInt32LE(mask.readUInt32LE(0) | (1 << XI_RAW[type]), 0);
    const head = Buffer.alloc(12);
    head.writeUInt32LE(this.root, 0);
    head.writeUInt16LE(1, 4);
    head.writeUInt16LE(XI_ALL_MASTER_DEVICES, 8);
    head.writeUInt16LE(1, 10);
    return this.send(major, XI_SELECT_EVENTS, Buffer.concat([head, mask]));
  }

  // A raw XI2 event, or null for any other event: its kind ("motion", "button", "key",
  // with "press" or "release"), the slave device that made it, and for motion the raw
  // distance on the first two axes, unaccelerated, as a game reading raw input sees it.
  static rawEvent({ type, data }, major) {
    if (type !== GENERIC_EVENT || data[1] !== major || data.length < 32) return null;
    const evtype = data.readUInt16LE(8);
    const kind = Object.entries(XI_RAW).find(([, value]) => value === evtype)?.[0];
    if (!kind) return null;
    const event = {
      kind: kind === "Motion" ? "motion" : kind.startsWith("Key") ? "key" : "button",
      press: kind.endsWith("Press"),
      device: data.readUInt16LE(10),
      source: data.readUInt16LE(20),
      detail: data.readUInt32LE(16),
    };
    if (kind !== "Motion") return event;
    const maskWords = data.readUInt16LE(22);
    const axes = [];
    for (let bit = 0; bit < maskWords * 32; bit += 1) {
      const byte = 32 + (bit >> 3);
      if (byte < data.length && data[byte] & (1 << (bit & 7))) axes.push(bit);
    }
    // FP3232 values follow the mask: the accelerated ones, then the raw ones.
    const raw = 32 + maskWords * 4 + axes.length * 8;
    const value = (index) => {
      const at = raw + index * 8;
      return at + 8 <= data.length ? data.readInt32LE(at) + data.readUInt32LE(at + 4) / 2 ** 32 : 0;
    };
    event.dx = axes.includes(0) ? value(axes.indexOf(0)) : 0;
    event.dy = axes.includes(1) ? value(axes.indexOf(1)) : 0;
    return event;
  }

  // XTEST: real pointer and key input, for Raticode's real-display checks.
  fakeInput(major, type, detail, x = 0, y = 0) {
    const body = Buffer.alloc(32);
    body[0] = type;
    body[1] = detail;
    body.writeUInt32LE(0, 4);
    body.writeUInt32LE(this.root, 8);
    body.writeInt16LE(x, 20);
    body.writeInt16LE(y, 22);
    return this.send(major, 2, body);
  }
}

module.exports = { EVENT, MASK, X11Client, parseDisplay, readAuthority };
