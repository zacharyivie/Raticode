const test = require("node:test");
const assert = require("node:assert/strict");
const { EventEmitter } = require("node:events");
const net = require("node:net");
const { createComputerControl } = require("../computer-control.cjs");
const { createX11Driver } = require("../computer-x11.cjs");
const { EVENT, X11Client, parseDisplay, readAuthority } = require("../x11-client.cjs");

const ROOT = 0x2a1;
const WINDOW = 0x00c00007;

// A client whose socket records each request. Each reply builder answers the next
// request written, in order, with that request's sequence number.
function connectedClient(...replies) {
  const client = new X11Client();
  client.ready = true;
  client.root = ROOT;
  client.socket = {
    sent: [],
    write(bytes) {
      this.sent.push(bytes);
      const next = replies.shift();
      if (!next) return;
      const sequence = (client.sequence + 1) & 0xffff;
      setImmediate(() => client.receive(next(sequence)));
    },
  };
  return client;
}

// Little-endian fields, written by hand so the expected bytes don't reuse the
// client's own encoding.
const u16 = (value) => [value & 0xff, (value >> 8) & 0xff];
const i16 = (value) => u16(value & 0xffff);
const u32 = (value) => [value & 0xff, (value >> 8) & 0xff, (value >> 16) & 0xff, (value >>> 24) & 0xff];
const zeros = (count) => new Array(count).fill(0);
const ascii = (text) => [...Buffer.from(text, "latin1")];
const sent = (client) => client.socket.sent.map((bytes) => [...bytes]);

// A reply of 32 + extra bytes, with fields filled in by fill.
function answer(extra, fill) {
  return (sequence) => {
    const packet = Buffer.alloc(32 + extra);
    packet[0] = 1;
    packet.writeUInt16LE(sequence, 2);
    packet.writeUInt32LE(extra / 4, 4);
    fill(packet);
    return packet;
  };
}

function reply(sequence, bytes = 0) {
  const packet = Buffer.alloc(32 + bytes);
  packet[0] = 1;
  packet.writeUInt16LE(sequence, 2);
  packet.writeUInt32LE(bytes / 4, 4);
  for (let i = 32; i < packet.length; i += 4) packet.writeUInt32LE(i, i);
  return packet;
}

// Count the bytes assembled during synchronous receive only. Recording mock
// calls would keep every intermediate screenshot alive for the whole test.
function receiveInChunks(client, packet, chunkSize) {
  const concat = Buffer.concat;
  let copied = 0;
  Buffer.concat = (...args) => {
    const result = concat(...args);
    copied += result.length;
    return result;
  };
  try {
    for (let offset = 0; offset < packet.length; offset += chunkSize) {
      client.receive(packet.subarray(offset, offset + chunkSize));
    }
  } finally {
    Buffer.concat = concat;
  }
  return copied;
}

for (const kib of [32, 64]) {
  test(`a 1080p reply in ${kib} KiB chunks arrives intact within three copies`, async (t) => {
    const client = connectedClient();
    const pending = client.request(73, 2);
    const packet = reply(1, 1920 * 1080 * 4);
    const copied = receiveInChunks(client, packet, kib * 1024);
    assert.ok((await pending).equals(packet));
    t.diagnostic(`${copied} bytes copied for a ${packet.length}-byte reply`);
    assert.ok(copied <= packet.length * 3, `copied ${copied} bytes`);
  });
}

test("a split 4K image uses the assembled reply's pixels without another copy", async (t) => {
  const client = connectedClient();
  const replies = t.mock.method(client, "handleReply");
  const packet = reply(1, 3840 * 2160 * 4);
  const pending = client.image(1, 0, 0, 3840, 2160);
  const from = t.mock.method(Buffer, "from");
  const copied = receiveInChunks(client, packet, 64 * 1024);
  const { data } = await pending;
  from.mock.restore();
  const pixelCopies = from.mock.calls.filter((call) => Buffer.isBuffer(call.arguments[0]) && call.result.length >= data.length);
  const [assembled] = replies.mock.calls[0].arguments;
  assert.ok(data.equals(packet.subarray(32)));
  t.diagnostic(`${copied} bytes copied during assembly, ${pixelCopies.length} full-frame copies for delivery`);
  assert.equal(copied, packet.length);
  assert.equal(pixelCopies.length, 0);
  assert.ok(data.buffer === assembled.buffer);
  assert.equal(data.byteOffset, assembled.byteOffset + 32);
});

test("masking and fingerprints stay within each split or coalesced image reply", async (t) => {
  const client = connectedClient();
  const frames = Array.from({ length: 3 }, () => client.image(1, 0, 0, 3, 1));
  const first = reply(1, 12);
  const second = reply(2, 12);
  const third = reply(3, 12);
  second[36] = 99; // Only the hidden middle pixel changes.
  third[40] = 77; // The last pixel is visible.
  client.receive(first.subarray(0, 35));
  const chunk = Buffer.concat([first.subarray(35), second, third]);
  client.receive(chunk);
  const control = createComputerControl({
    driver: {
      screen: () => ({ width: 3, height: 1 }),
      windows: () => [{ id: 1, app: "Konsole", x: 1, y: 0, width: 1, height: 1 }],
      pointer: () => ({ x: 0, y: 0 }),
      capture: () => frames.shift(),
    },
    encode: (image) => image,
  });
  t.after(() => control.stop());
  const observe = () => control.handle({ action: "observe", imageOnChange: true });
  const { image } = await observe();
  const expected = Buffer.from(first.subarray(32));
  expected.fill(0x2a, 4, 8);
  assert.deepEqual(image.data, expected);
  assert.equal((await observe()).result.imageUnchanged, true);
  second.fill(0x2a, 36, 40);
  assert.deepEqual(chunk, Buffer.concat([first.subarray(35), second, third]));
  third.fill(0x2a, 36, 40);
  assert.deepEqual((await observe()).image.data, third.subarray(32));
  assert.deepEqual(chunk, Buffer.concat([first.subarray(35), second, third]));
  assert.deepEqual(image.data, expected);
});

test("split setup header and body end in the same chunk as the first event", async () => {
  const client = new X11Client();
  const setup = new Promise((resolve, reject) => { client.setup = { resolve, reject }; });
  const packet = Buffer.alloc(80);
  packet[0] = 1;
  packet.writeUInt16LE(18, 6);
  packet[8 + 20] = 1; // One screen, no vendor string or pixmap formats.
  packet.writeUInt32LE(123, 40);
  packet.writeUInt16LE(1920, 60);
  packet.writeUInt16LE(1080, 62);
  const event = Buffer.alloc(32);
  event[0] = EVENT.FocusIn;
  const events = [];
  client.on("event", (e) => events.push(e));
  client.receive(packet.subarray(0, 7));
  client.receive(packet.subarray(7, 21));
  assert.equal(client.ready, false);
  client.receive(Buffer.concat([packet.subarray(21), event]));
  assert.equal(await setup, client);
  assert.equal(client.ready, true);
  assert.deepEqual([client.root, client.screenWidth, client.screenHeight], [123, 1920, 1080]);
  assert.deepEqual(events, [{ type: EVENT.FocusIn, sent: false, data: event }]);
});

test("a fragmented setup refusal rejects with the server's reason", async () => {
  const client = new X11Client();
  const setup = new Promise((resolve, reject) => { client.setup = { resolve, reject }; });
  client.receive(Buffer.from([0, 4, 11, 0, 0, 0, 1, 0]));
  client.receive(Buffer.from("busy"));
  await assert.rejects(setup, /busy/);
  assert.equal(client.ready, false);
});

test("split reply headers and coalesced packets keep event order and match sequences", async () => {
  const client = connectedClient();
  const first = client.sync();
  const second = client.sync();
  const a = reply(1);
  const b = reply(2, 64);
  const events = [];
  client.on("event", ({ type, sent }) => events.push([type, sent, ...client.pending.keys()]));
  const enter = Buffer.alloc(32);
  enter[0] = EVENT.FocusIn | 0x80;
  const leave = Buffer.alloc(32);
  leave[0] = EVENT.FocusOut;
  client.receive(Buffer.concat([enter, b.subarray(0, 3)]));
  for (const byte of b.subarray(3, 31)) client.receive(Buffer.of(byte));
  client.receive(Buffer.concat([b.subarray(31), leave, a, enter]));
  assert.deepEqual(events, [
    [EVENT.FocusIn, true, 1, 2], [EVENT.FocusOut, false, 1], [EVENT.FocusIn, true],
  ]);
  assert.deepEqual(await Promise.all([first, second]), [a, b]);
});

test("an X11 error rejects only its request and an unmatched error emits x11-error", async () => {
  const client = connectedClient();
  const failed = client.sync();
  const next = client.sync();
  const errors = [];
  client.on("x11-error", (error) => errors.push(error));
  const error = Buffer.alloc(32);
  error[1] = 3;
  error.writeUInt16LE(1, 2);
  error[10] = 43;
  const ok = reply(2);
  client.receive(error.subarray(0, 1));
  client.receive(Buffer.concat([error.subarray(1), error, ok]));
  await assert.rejects(failed, { code: 3, message: "X11 error 3" });
  assert.deepEqual(await next, ok);
  assert.deepEqual(errors, [{ code: 3, sequence: 1, major: 43 }]);
});

test("server closure mid-reply rejects all outstanding requests and emits closed once", async () => {
  const client = connectedClient();
  const pending = [client.sync(), client.sync()];
  let closed = 0;
  client.on("closed", () => { closed += 1; });
  client.receive(reply(1, 128).subarray(0, 100));
  client.closeFromServer();
  client.closeFromServer();
  await Promise.all(pending.map((request) => assert.rejects(request, /connection closed/)));
  assert.equal(closed, 1);
  assert.equal(client.pending.size, 0);
});

// Requests RT Computer Use sends, laid out as the X11 core protocol and the XTEST
// extension define them.

test("geometry sends GetGeometry and reads signed x and y with width and height", async () => {
  const client = connectedClient(answer(0, (p) => {
    p[1] = 24; // depth
    p.writeUInt32LE(ROOT, 8);
    p.writeInt16LE(-5, 12);
    p.writeInt16LE(-7, 14);
    p.writeUInt16LE(800, 16);
    p.writeUInt16LE(600, 18);
    p.writeUInt16LE(1, 20); // border width
  }));
  assert.deepEqual(await client.geometry(WINDOW), { x: -5, y: -7, width: 800, height: 600 });
  assert.deepEqual(sent(client), [[14, 0, ...u16(2), ...u32(WINDOW)]]);
});

test("attributes reads the window class from byte 12, not the gravity bytes after it", async () => {
  const client = connectedClient(
    answer(12, (p) => {
      p[1] = 1; // backing store
      p.writeUInt32LE(0x21, 8); // visual
      p.writeUInt16LE(2, 12); // class InputOnly
      p[14] = 1; // bit gravity NorthWest
      p[15] = 1; // window gravity NorthWest
      p[24] = 1; // save under
      p[26] = 2; // map state Viewable
      p[27] = 1; // override redirect
      p.writeUInt32LE(0x20, 28); // colormap
    }),
    answer(12, (p) => {
      p.writeUInt16LE(1, 12); // class InputOutput
      p[14] = 2; // bit gravity North
      p[15] = 10; // window gravity Static
      p[26] = 0; // Unmapped
    }),
  );
  assert.deepEqual(await client.attributes(WINDOW), { mapState: 2, overrideRedirect: true, class: 2 });
  assert.deepEqual(await client.attributes(ROOT), { mapState: 0, overrideRedirect: false, class: 1 });
  assert.deepEqual(sent(client), [[3, 0, ...u16(2), ...u32(WINDOW)], [3, 0, ...u16(2), ...u32(ROOT)]]);
});

test("inputFocus sends GetInputFocus and reads the focused window", async () => {
  const client = connectedClient(answer(0, (p) => {
    p[1] = 2; // revert to Parent
    p.writeUInt32LE(WINDOW, 8);
  }));
  assert.equal(await client.inputFocus(), WINDOW);
  assert.deepEqual(sent(client), [[43, 0, ...u16(1)]]);
});

test("keyboardMapping sends GetKeyboardMapping and reads keysyms per keycode", async () => {
  const keysyms = [0x61, 0x41, 0, 0x62, 0x42, 0x1008ff11];
  const client = connectedClient(answer(keysyms.length * 4, (p) => {
    p[1] = 3;
    keysyms.forEach((keysym, index) => p.writeUInt32LE(keysym, 32 + index * 4));
  }));
  assert.deepEqual(await client.keyboardMapping(8, 2), { perKeycode: 3, keysyms });
  assert.deepEqual(sent(client), [[101, 0, ...u16(2), 8, 2, 0, 0]]);
});

test("changeKeyboardMapping puts keysyms on one keycode and an empty list clears it", () => {
  const client = connectedClient();
  assert.equal(client.changeKeyboardMapping(200, [0x20ac, 0x20ac], 4), 1);
  assert.equal(client.changeKeyboardMapping(200, [], 2), 2);
  assert.deepEqual(sent(client), [
    [100, 1, ...u16(6), 200, 4, 0, 0, ...u32(0x20ac), ...u32(0x20ac), ...u32(0), ...u32(0)],
    [100, 1, ...u16(4), 200, 2, 0, 0, ...u32(0), ...u32(0)],
  ]);
  assert.equal(client.pending.size, 0); // ChangeKeyboardMapping has no reply.
});

test("fakeInput sends XTEST FakeInput for keys and pointer motion on the root window", () => {
  const XTEST = 132;
  const client = connectedClient();
  client.fakeInput(XTEST, 2, 38); // KeyPress on keycode 38
  client.fakeInput(XTEST, 3, 38); // KeyRelease
  client.fakeInput(XTEST, 6, 0, 1919, -3); // MotionNotify, absolute
  const fakeInput = (type, detail, x, y) => [
    XTEST, 2, ...u16(9), type, detail, 0, 0, ...u32(0), ...u32(ROOT), ...zeros(8), ...i16(x), ...i16(y), ...zeros(8),
  ];
  assert.deepEqual(sent(client), [fakeInput(2, 38, 0, 0), fakeInput(3, 38, 0, 0), fakeInput(6, 0, 1919, -3)]);
  assert.equal(client.pending.size, 0);
});

test("pointer sends QueryPointer on the root and reads buttons 1 to 5 above the modifiers", async () => {
  const client = connectedClient(answer(0, (p) => {
    p[1] = 1; // same screen
    p.writeUInt32LE(ROOT, 8);
    p.writeUInt32LE(WINDOW, 12); // child
    p.writeInt16LE(-2, 16);
    p.writeInt16LE(700, 18);
    p.writeInt16LE(40, 20); // window x
    p.writeInt16LE(50, 22); // window y
    p.writeUInt16LE(0x1000 | 0x0100 | 0x0080 | 0x0001, 24); // Button5, Button1, Mod5, Shift
  }));
  assert.deepEqual(await client.pointer(), { x: -2, y: 700, buttons: 0b10001 });
  assert.deepEqual(sent(client), [[38, 0, ...u16(2), ...u32(ROOT)]]);
});

test("image sends a ZPixmap GetImage with all planes and returns the pixels after the header", async () => {
  const pixels = [1, 2, 3, 4, 5, 6, 7, 8];
  const client = connectedClient(answer(pixels.length, (p) => {
    p[1] = 24; // depth
    p.writeUInt32LE(0x21, 8); // visual
    Buffer.from(pixels).copy(p, 32);
  }));
  const image = await client.image(WINDOW, -4, 6, 2, 1);
  assert.deepEqual({ ...image, data: [...image.data] }, { width: 2, height: 1, depth: 24, data: pixels });
  assert.deepEqual(sent(client), [[
    73, 2, ...u16(5), ...u32(WINDOW), ...i16(-4), ...i16(6), ...u16(2), ...u16(1), 0xff, 0xff, 0xff, 0xff,
  ]]);
});

// A GetProperty reply. value is an array of 32-bit items for format 32, or bytes for format 8.
function propertyReply({ format, type, value = [], bytesAfter = 0 }) {
  const data = format === 32 ? Buffer.from(value.flatMap(u32)) : Buffer.from(value);
  const extra = data.length + ((4 - (data.length % 4)) % 4);
  return answer(extra, (p) => {
    p[1] = format;
    p.writeUInt32LE(type, 8);
    p.writeUInt32LE(bytesAfter, 12);
    p.writeUInt32LE(format ? data.length / (format / 8) : 0, 16);
    data.copy(p, 32);
  });
}
const atomReply = (atom) => answer(0, (p) => p.writeUInt32LE(atom, 8));
const internAtom = (name) => {
  const pad = (4 - (name.length % 4)) % 4;
  return [16, 0, ...u16(2 + (name.length + pad) / 4), ...u16(name.length), 0, 0, ...ascii(name), ...zeros(pad)];
};
const getProperty = (window, atom, limit) => [20, 0, ...u16(6), ...u32(window), ...u32(atom), ...u32(0), ...u32(0), ...u32(limit)];
const CARDINAL = 6;
const WINDOW_ATOM = 33;

test("cardinal interns the atom once and reads one 32-bit item with GetProperty", async () => {
  const PID = 0x1d5;
  const client = connectedClient(
    atomReply(PID),
    propertyReply({ format: 32, type: CARDINAL, value: [4321] }),
    propertyReply({ format: 0, type: 0 }), // Absent on the second window.
  );
  assert.equal(await client.cardinal(WINDOW, "_NET_WM_PID"), 4321);
  assert.equal(await client.cardinal(ROOT, "_NET_WM_PID"), 0);
  assert.deepEqual(sent(client), [
    internAtom("_NET_WM_PID"), getProperty(WINDOW, PID, 1), getProperty(ROOT, PID, 1),
  ]);
});

test("property returns the raw value and text decodes an 8-bit UTF-8 property", async () => {
  const NAME = 0x14a;
  const UTF8 = 0x150;
  const title = Buffer.from("Konsole ✓");
  const client = connectedClient(atomReply(NAME), propertyReply({ format: 8, type: UTF8, value: [...title] }));
  assert.equal(await client.text(WINDOW, "_NET_WM_NAME"), "Konsole ✓");
  assert.deepEqual(sent(client), [internAtom("_NET_WM_NAME"), getProperty(WINDOW, NAME, 4096)]);
});

test("property rejects a reply whose item count runs past the packet", async () => {
  const client = connectedClient(atomReply(0x14a), answer(4, (p) => {
    p[1] = 32;
    p.writeUInt32LE(CARDINAL, 8);
    p.writeUInt32LE(2, 16); // Two items, but only one fits.
  }));
  await assert.rejects(client.property(WINDOW, "_NET_WM_PID"), /Malformed X11 property reply for _NET_WM_PID/);
});

test("atoms32 reads a window list and reads again from offset zero when it was cut short", async () => {
  const STACKING = 0x1f0;
  const long = Array.from({ length: 66 }, (_, index) => 0x00400001 + index);
  const client = connectedClient(
    atomReply(STACKING),
    propertyReply({ format: 32, type: WINDOW_ATOM, value: [0x00400001, 0x00400002, 0x00600001] }),
    propertyReply({ format: 32, type: WINDOW_ATOM, value: long.slice(0, 64), bytesAfter: 8 }),
    propertyReply({ format: 32, type: WINDOW_ATOM, value: long }),
    propertyReply({ format: 0, type: 0 }),
    propertyReply({ format: 32, type: CARDINAL, value: [1] }),
  );
  const name = "_NET_CLIENT_LIST_STACKING";
  assert.deepEqual(await client.atoms32(ROOT, name, WINDOW_ATOM), [0x00400001, 0x00400002, 0x00600001]);
  assert.deepEqual(await client.atoms32(ROOT, name, WINDOW_ATOM), long);
  assert.deepEqual(await client.atoms32(ROOT, name, WINDOW_ATOM), []);
  await assert.rejects(client.atoms32(ROOT, name, WINDOW_ATOM), /Invalid X11 property for _NET_CLIENT_LIST_STACKING/);
  assert.deepEqual(sent(client), [
    internAtom(name),
    getProperty(ROOT, STACKING, 64),
    getProperty(ROOT, STACKING, 64),
    getProperty(ROOT, STACKING, 4096),
    getProperty(ROOT, STACKING, 64),
    getProperty(ROOT, STACKING, 64),
  ]);
});

test("translate sends TranslateCoordinates and reads signed coordinates in the target", async () => {
  const client = connectedClient(answer(0, (p) => {
    p[1] = 1; // same screen
    p.writeUInt32LE(0, 8); // child
    p.writeInt16LE(-100, 12);
    p.writeInt16LE(250, 14);
  }));
  assert.deepEqual(await client.translate(WINDOW, ROOT, 3, -4), { x: -100, y: 250 });
  assert.deepEqual(sent(client), [[40, 0, ...u16(4), ...u32(WINDOW), ...u32(ROOT), ...i16(3), ...i16(-4)]]);
});

test("queryTree sends QueryTree and reads root, parent and children bottom to top", async () => {
  const children = [0x00400001, 0x00c00007, 0x00e00002];
  const client = connectedClient(answer(children.length * 4, (p) => {
    p.writeUInt32LE(ROOT, 8);
    p.writeUInt32LE(0, 12);
    p.writeUInt16LE(children.length, 16);
    children.forEach((child, index) => p.writeUInt32LE(child, 32 + index * 4));
  }));
  assert.deepEqual(await client.queryTree(ROOT), { root: ROOT, parent: 0, children });
  assert.deepEqual(sent(client), [[15, 0, ...u16(2), ...u32(ROOT)]]);
});

test("extension sends QueryExtension and returns the major opcode only when present", async () => {
  const client = connectedClient(
    answer(0, (p) => { p[8] = 1; p[9] = 132; }),
    answer(0, (p) => { p[8] = 0; p[9] = 77; }),
  );
  assert.equal(await client.extension("XTEST"), 132);
  assert.equal(await client.extension("SHAPE"), 0);
  assert.deepEqual(sent(client), [
    [98, 0, ...u16(4), ...u16(5), 0, 0, ...ascii("XTEST"), 0, 0, 0],
    [98, 0, ...u16(4), ...u16(5), 0, 0, ...ascii("SHAPE"), 0, 0, 0],
  ]);
});

// An XRes QueryClientIds reply: values of { client, mask, value (CARD32 list) }.
function clientIdsReply(values) {
  const body = values.flatMap(({ client, mask, value = [] }) => [...u32(client), ...u32(mask), ...u32(value.length * 4), ...value.flatMap(u32)]);
  return answer(body.length, (p) => {
    p.writeUInt32LE(values.length, 8);
    Buffer.from(body).copy(p, 32);
  });
}

test("clientPids sends XRes QueryClientIds with the pid mask once per client and reads each pid", async () => {
  const XRES = 147;
  const RID_MASK = 0x001fffff;
  const TERMINAL = 0x00c00000;
  const BROWSER = 0x01200000;
  const REMOTE = 0x01400000;
  const client = connectedClient(clientIdsReply([
    { client: TERMINAL, mask: 2, value: [5150] },
    { client: BROWSER, mask: 2, value: [7001] },
    { client: TERMINAL, mask: 1 }, // An XID value: no pid in it.
    { client: 0x01600000, mask: 2, value: [9999] }, // A client nobody asked about.
  ]));
  client.ridMask = RID_MASK;
  // Two windows of the terminal's client, one of the browser's, one of a client the
  // server has no pid for.
  const pids = await client.clientPids(XRES, [TERMINAL | 7, BROWSER | 0x2a, TERMINAL | 0x31, REMOTE | 1]);
  assert.deepEqual([...pids], [[TERMINAL | 7, 5150], [BROWSER | 0x2a, 7001], [TERMINAL | 0x31, 5150]]);
  assert.deepEqual(sent(client), [[
    XRES, 4, ...u16(8), ...u32(3),
    ...u32(TERMINAL), ...u32(2), ...u32(BROWSER), ...u32(2), ...u32(REMOTE), ...u32(2),
  ]]);
});

test("clientPids rejects a reply whose value runs past the packet and asks nothing for no windows", async () => {
  const client = connectedClient(answer(16, (p) => {
    p.writeUInt32LE(1, 8);
    p.writeUInt32LE(0x00c00000, 32);
    p.writeUInt32LE(2, 36);
    p.writeUInt32LE(8, 40); // Eight bytes of value, but only four follow.
  }));
  client.ridMask = 0x001fffff;
  assert.deepEqual([...await client.clientPids(147, [])], []);
  await assert.rejects(client.clientPids(147, [0x00c00007]), /Malformed XRes client ID reply/);
  assert.equal(sent(client).length, 1);
});

test("parseDisplay accepts local display names and socket paths only", () => {
  assert.deepEqual(parseDisplay(":1"), { number: "1", socket: "/tmp/.X11-unix/X1" });
  assert.deepEqual(parseDisplay("unix:12.0"), { number: "12", socket: "/tmp/.X11-unix/X12" });
  assert.deepEqual(parseDisplay("/run/user/1000/X3.0"), { number: "3", socket: "/run/user/1000/X3" });
  for (const display of ["", undefined, "host:0", "localhost:10.0", "X1"]) assert.equal(parseDisplay(display), null);
});

// One Xauthority entry: a big-endian family and four length-prefixed fields.
function authorityEntry(family, address, display, name, secret) {
  const field = (value) => {
    const bytes = Buffer.from(value);
    const length = Buffer.alloc(2);
    length.writeUInt16BE(bytes.length);
    return [length, bytes];
  };
  const head = Buffer.alloc(2);
  head.writeUInt16BE(family);
  return Buffer.concat([head, ...field(address), ...field(display), ...field(name), ...field(secret)]);
}

test("readAuthority prefers this host's cookie for the display and skips other entries", () => {
  const cookie = (byte) => Buffer.alloc(16, byte);
  const entries = [
    authorityEntry(256, "box", "7", "XDM-AUTHORIZATION-1", cookie(1)),
    authorityEntry(256, "box", "8", "MIT-MAGIC-COOKIE-1", cookie(2)),
    authorityEntry(65535, "", "7", "MIT-MAGIC-COOKIE-1", cookie(3)),
    authorityEntry(256, "box", "7", "MIT-MAGIC-COOKIE-1", cookie(4)),
  ];
  const file = Buffer.concat(entries);
  const files = [];
  const read = (name) => { files.push(name); return file; };
  assert.deepEqual(
    readAuthority("7", { env: { XAUTHORITY: "/x/auth" }, hostname: "box", read }),
    { name: "MIT-MAGIC-COOKIE-1", data: cookie(4) },
  );
  // Another host: the wildcard entry. A cut-off file keeps what came before the cut.
  assert.deepEqual(readAuthority("7", { env: {}, home: "/home/a", hostname: "other", read }).data, cookie(3));
  assert.deepEqual(files, ["/x/auth", "/home/a/.Xauthority"]);
  const cut = file.subarray(0, file.length - entries[3].length + 3); // Inside the address length.
  assert.deepEqual(readAuthority("7", { env: {}, hostname: "box", read: () => cut }).data, cookie(3));
  assert.equal(readAuthority("7", { env: {}, read: () => { throw new Error("ENOENT"); } }), null);
});

// A setup reply with one pixmap format and one screen of 1920x1080 on root 0x2a1.
function setupReply() {
  const vendor = Buffer.from("Raticode");
  const body = Buffer.alloc(32 + vendor.length + 8 + 40);
  body.writeUInt32LE(0x00e00000, 4); // resource id base
  body.writeUInt32LE(0x001fffff, 8); // resource id mask
  body.writeUInt16LE(vendor.length, 16);
  body.writeUInt16LE(0xffff, 18); // maximum request length
  body[20] = 1; // screens
  body[21] = 1; // pixmap formats
  body[26] = 8; // min keycode
  body[27] = 255; // max keycode
  vendor.copy(body, 32);
  const screen = 32 + vendor.length + 8;
  body.writeUInt32LE(ROOT, screen);
  body.writeUInt16LE(1920, screen + 20);
  body.writeUInt16LE(1080, screen + 22);
  const head = Buffer.from([1, 0, 11, 0, 0, 0, 0, 0]);
  head.writeUInt16LE(body.length / 4, 6);
  return Buffer.concat([head, body]);
}

// Stands in for net.connect's socket: records what the client writes and lets the
// test play the server. connect fires on the next tick, as a real socket's would.
function fakeDisplay(t, onWrite = () => {}) {
  const display = { path: null, socket: null, written: [] };
  t.mock.method(net, "connect", (socketPath) => {
    const socket = new EventEmitter();
    socket.write = (bytes) => { display.written.push(bytes); onWrite(socket, bytes); };
    socket.destroy = () => setImmediate(() => socket.emit("close"));
    display.path = socketPath;
    display.socket = socket;
    setImmediate(() => socket.emit("connect"));
    return socket;
  });
  return display;
}

test("connect sends the setup request with the cookie and answers requests over the socket", async (t) => {
  const cookie = Buffer.alloc(16, 0xab);
  const display = fakeDisplay(t, (socket, bytes) => {
    // The setup request starts with "l" and gets its reply in two reads. The
    // request after it is GetInputFocus, sequence 1.
    const replies = bytes[0] === 0x6c
      ? [setupReply().subarray(0, 20), setupReply().subarray(20)]
      : [answer(0, (p) => p.writeUInt32LE(WINDOW, 8))(1)];
    for (const reply of replies) setImmediate(() => socket.emit("data", reply));
  });
  const client = new X11Client({
    display: ":7",
    env: {},
    hostname: "box",
    read: () => authorityEntry(256, "box", "7", "MIT-MAGIC-COOKIE-1", cookie),
  });
  assert.equal(await client.connect(), client);
  assert.equal(display.path, "/tmp/.X11-unix/X7");
  assert.deepEqual(
    [client.root, client.screenWidth, client.screenHeight, client.minKeycode, client.maxKeycode, client.ridBase, client.maxRequest],
    [ROOT, 1920, 1080, 8, 255, 0x00e00000, 0xffff],
  );
  assert.equal(await client.inputFocus(), WINDOW);
  assert.deepEqual(display.written.map((bytes) => [...bytes]), [
    [...ascii("l"), 0, ...u16(11), ...u16(0), ...u16(18), ...u16(16), 0, 0, ...ascii("MIT-MAGIC-COOKIE-1"), 0, 0, ...cookie],
    [43, 0, ...u16(1)],
  ]);
  // The display goes away while a request waits: it fails and closed fires once.
  const waiting = client.inputFocus();
  let closed = 0;
  client.on("closed", () => { closed += 1; });
  display.socket.emit("close");
  display.socket.emit("close");
  assert.equal(closed, 1);
  await assert.rejects(waiting, /display connection closed/);
  await assert.rejects(client.inputFocus(), /display connection is closed/);
});

test("connect rejects a refused setup, an unusable display and a socket error", async (t) => {
  await assert.rejects(new X11Client({ display: "remote:0" }).connect(), /can't use the display "remote:0"/);
  let refuse = true;
  const display = fakeDisplay(t, (socket) => {
    const reason = Buffer.from("No auth\0"); // Seven bytes and a pad byte.
    if (refuse) setImmediate(() => socket.emit("data", Buffer.concat([Buffer.from([0, 7, 11, 0, 0, 0, 2, 0]), reason])));
  });
  const refused = new X11Client({ display: ":3", env: {}, read: () => Buffer.alloc(0) });
  await assert.rejects(refused.connect(), /No auth/);
  // No cookie: an empty name and secret.
  assert.deepEqual([...display.written[0]], [...ascii("l"), 0, ...u16(11), ...u16(0), ...u16(0), ...u16(0), 0, 0]);
  refuse = false;
  const failing = new X11Client({ display: ":4", env: {}, read: () => Buffer.alloc(0) });
  const connecting = failing.connect();
  const closed = new Promise((resolve) => failing.once("closed", resolve));
  display.socket.emit("error", Object.assign(new Error("connect ENOENT"), { code: "ENOENT" }));
  await assert.rejects(connecting, { code: "ENOENT" });
  assert.equal((await closed).code, "ENOENT");
});

test("close destroys the socket and stops new requests", async () => {
  const client = connectedClient();
  let destroyed = false;
  client.socket.destroy = () => { destroyed = true; };
  client.close();
  assert.equal(destroyed, true);
  await assert.rejects(client.inputFocus(), /display connection is closed/);
  assert.deepEqual(sent(client), []);
});

test("window placement requests use the core protocol layouts", () => {
  const PARENT = 0x00e00001;
  const client = connectedClient();
  client.selectInput(WINDOW, 1 << 19);
  client.mapWindow(WINDOW);
  client.unmapWindow(WINDOW);
  client.reparentWindow(WINDOW, PARENT, -8, 30);
  client.configureWindow(WINDOW, { x: -3, width: 640, raise: true });
  client.setInputFocus(WINDOW);
  assert.deepEqual(sent(client), [
    [2, 0, ...u16(4), ...u32(WINDOW), ...u32(1 << 11), ...u32(1 << 19)], // ChangeWindowAttributes event-mask
    [8, 0, ...u16(2), ...u32(WINDOW)],
    [10, 0, ...u16(2), ...u32(WINDOW)],
    [7, 0, ...u16(4), ...u32(WINDOW), ...u32(PARENT), ...i16(-8), ...i16(30)],
    [12, 0, ...u16(6), ...u32(WINDOW), ...u16(1 | 4 | 64), 0, 0, ...u32(-3), ...u32(640), ...u32(0)], // x, width, stack Above
    [42, 2, ...u16(3), ...u32(WINDOW), ...u32(0)], // revert to Parent, CurrentTime
  ]);
  assert.equal(client.pending.size, 0);
});

test("the driver's clipboardOwner interns CLIPBOARD once and sends GetSelectionOwner for it", async () => {
  const CLIPBOARD = 0x1f3;
  const client = connectedClient(
    atomReply(CLIPBOARD),
    answer(0, (p) => p.writeUInt32LE(WINDOW, 8)),
    answer(0, (p) => p.writeUInt32LE(0, 8)),
  );
  const driver = createX11Driver({ client });
  assert.equal(await driver.clipboardOwner(), WINDOW);
  assert.equal(await driver.clipboardOwner(), 0, "0 when nobody owns the clipboard");
  assert.deepEqual(sent(client), [internAtom("CLIPBOARD"), [23, 0, ...u16(2), ...u32(CLIPBOARD)], [23, 0, ...u16(2), ...u32(CLIPBOARD)]]);
});

// An XInput 2 raw event as the server sends it: a GenericEvent whose extra words hold the
// valuator mask and, for motion, the accelerated then the raw value of each axis (FP3232).
const XI = 131;
function rawEvent({ evtype, device = 2, source = 4, detail = 0, motion = null }) {
  const extra = motion ? 4 + 2 * 2 * 8 : 0;
  const packet = Buffer.alloc(32 + extra);
  packet[0] = 35;
  packet[1] = XI;
  packet.writeUInt32LE(extra / 4, 4);
  packet.writeUInt16LE(evtype, 8);
  packet.writeUInt16LE(device, 10);
  packet.writeUInt32LE(detail, 16);
  packet.writeUInt16LE(source, 20);
  if (!motion) return packet;
  packet.writeUInt16LE(1, 22);
  packet[32] = 0b11; // axes 0 and 1
  const fp3232 = (value, at) => {
    const integral = Math.floor(value);
    packet.writeInt32LE(integral, at);
    packet.writeUInt32LE(Math.round((value - integral) * 2 ** 32), at + 4);
  };
  // The accelerated values come first and differ, so a reader of the wrong ones fails.
  fp3232(motion.dx * 3, 36);
  fp3232(motion.dy * 3, 44);
  fp3232(motion.dx, 52);
  fp3232(motion.dy, 60);
  return packet;
}

test("a raw input event's extra words stay with it, so the next event and reply keep their place", async () => {
  const client = connectedClient();
  const pending = client.sync();
  const events = [];
  client.on("event", (event) => events.push(X11Client.rawEvent(event, XI) ?? event.type));
  const focus = Buffer.alloc(32);
  focus[0] = EVENT.FocusIn;
  const motion = rawEvent({ evtype: 17, motion: { dx: 30, dy: -5.5 } });
  // Split inside the extra words, then coalesced with the next event and the reply.
  client.receive(motion.subarray(0, 40));
  client.receive(Buffer.concat([motion.subarray(40), focus, reply(1)]));
  assert.deepEqual(events, [
    { kind: "motion", press: false, device: 2, source: 4, detail: 0, dx: 30, dy: -5.5 },
    EVENT.FocusIn,
  ]);
  assert.deepEqual(await pending, reply(1));
});

test("rawEvent reads presses with their source device and ignores other events and extensions", () => {
  assert.deepEqual(X11Client.rawEvent({ type: 35, data: rawEvent({ evtype: 13, device: 3, source: 9, detail: 25 }) }, XI),
    { kind: "key", press: true, device: 3, source: 9, detail: 25 });
  assert.deepEqual(X11Client.rawEvent({ type: 35, data: rawEvent({ evtype: 16, source: 6, detail: 1 }) }, XI),
    { kind: "button", press: false, device: 2, source: 6, detail: 1 });
  // Another extension's generic event, a non-raw XI2 event and a core event aren't raw input.
  assert.equal(X11Client.rawEvent({ type: 35, data: rawEvent({ evtype: 13 }) }, XI + 1), null);
  assert.equal(X11Client.rawEvent({ type: 35, data: rawEvent({ evtype: 6 }) }, XI), null);
  assert.equal(X11Client.rawEvent({ type: EVENT.FocusIn, data: Buffer.alloc(32) }, XI), null);
});

test("XI2 requests: QueryVersion asks for 2.2, QueryDevice reads names and each pointer's mode past each class, SelectEvents takes master raw input on the root", async () => {
  // A valuator class (type 2, 11 words): axis number at 6, mode at 40 (1 absolute).
  const valuator = (number, mode) => {
    const item = Buffer.alloc(44);
    item.writeUInt16LE(2, 0);
    item.writeUInt16LE(11, 2);
    item.writeUInt16LE(number, 6);
    item[40] = mode;
    return item;
  };
  // Another class: its type, its length in words (here 2), then its body.
  const other = Buffer.from([1, 0, 2, 0, 9, 9, 9, 9]);
  const devices = [
    [2, 1, 3, "Virtual core pointer", [other, other]], [4, 3, 2, "Virtual core XTEST pointer", [valuator(0, 0), valuator(1, 0)]],
    [6, 3, 2, "Logitech USB", []], [7, 3, 2, "xwayland-pointer:11", [other, valuator(0, 1), valuator(1, 1)]],
    // Only the first axis decides: a relative pointer whose scroll axis is absolute stays relative.
    [8, 3, 2, "xwayland-relative-pointer:11", [valuator(0, 0), valuator(2, 1)]],
  ];
  const body = Buffer.concat(devices.map(([id, use, attachment, name, classes]) => {
    const text = Buffer.from(name);
    const head = Buffer.alloc(12);
    head.writeUInt16LE(id, 0);
    head.writeUInt16LE(use, 2);
    head.writeUInt16LE(attachment, 4);
    head.writeUInt16LE(classes.length, 6);
    head.writeUInt16LE(text.length, 8);
    return Buffer.concat([head, text, Buffer.alloc((4 - (text.length % 4)) % 4), ...classes]);
  }));
  const client = connectedClient(
    answer(0, (packet) => { packet.writeUInt16LE(2, 8); packet.writeUInt16LE(2, 10); }),
    answer(body.length, (packet) => { packet.writeUInt16LE(devices.length, 8); body.copy(packet, 32); }),
  );
  assert.deepEqual(await client.xiQueryVersion(XI), { major: 2, minor: 2 });
  assert.deepEqual(await client.xiDevices(XI), [
    { id: 2, use: 1, attachment: 3, name: "Virtual core pointer", absolute: false },
    { id: 4, use: 3, attachment: 2, name: "Virtual core XTEST pointer", absolute: false },
    { id: 6, use: 3, attachment: 2, name: "Logitech USB", absolute: false },
    { id: 7, use: 3, attachment: 2, name: "xwayland-pointer:11", absolute: true },
    { id: 8, use: 3, attachment: 2, name: "xwayland-relative-pointer:11", absolute: false },
  ]);
  client.xiSelectRaw(XI, ["Motion", "ButtonPress", "KeyPress"]);
  client.xiSelectRaw(XI, []);
  const [version, query, select, deselect] = sent(client);
  assert.deepEqual(version, [XI, 47, ...u16(2), ...u16(2), ...u16(2)]);
  assert.deepEqual(query, [XI, 48, ...u16(2), 0, 0, 0, 0]);
  const mask = (1 << 17) | (1 << 15) | (1 << 13);
  assert.deepEqual(select, [XI, 46, ...u16(5), ...u32(ROOT), ...u16(1), 0, 0, ...u16(1), ...u16(1), ...u32(mask)]);
  assert.deepEqual(deselect, [XI, 46, ...u16(5), ...u32(ROOT), ...u16(1), 0, 0, ...u16(1), ...u16(1), ...u32(0)]);
});

test("close with flush lets queued requests go out before the socket closes", () => {
  const ended = [];
  const client = connectedClient();
  client.socket.destroyed = false;
  client.socket.end = () => ended.push("end");
  client.socket.destroy = () => ended.push("destroy");
  client.socket.once = () => {};
  client.close({ flush: true });
  assert.deepEqual(ended, ["end"]);
  assert.equal(client.closed, true);
  const dropped = connectedClient();
  dropped.socket.destroy = () => ended.push("destroy");
  dropped.close();
  assert.deepEqual(ended, ["end", "destroy"]);
});

// A session's input watch and Rem's first look both open the display at once. The second
// used to get a connection still in its handshake and fail.
test("the driver's first calls share one display connection and all wait for it", async (t) => {
  let sequence = 0;
  const display = fakeDisplay(t, (socket, bytes) => {
    const setup = bytes[0] === 0x6c && !sequence;
    if (!setup) sequence++;
    const current = sequence;
    // QueryExtension (XTEST) says present with an opcode; other replies are zeros.
    const reply = setup ? setupReply() : answer(0, (p) => { p[8] = 1; p[9] = 132; })(current);
    setImmediate(() => socket.emit("data", reply));
  });
  const driver = createX11Driver({ display: ":7" });
  const results = await Promise.allSettled([driver.pointer(), driver.pointer(), driver.pointer()]);
  assert.deepEqual(results.map(({ status, reason }) => reason?.message ?? status), ["fulfilled", "fulfilled", "fulfilled"]);
  assert.equal(net.connect.mock.callCount(), 1);
  // A later call after the display went away opens a new connection.
  sequence = 0;
  display.socket.emit("close");
  await driver.pointer();
  assert.equal(net.connect.mock.callCount(), 2);
  driver.close();
});
