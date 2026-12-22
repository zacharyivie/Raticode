// The main process's small D-Bus client (dbus-session.cjs): the wire format on its own,
// connections against a stand-in bus socket that misbehaves on purpose, and a real
// conversation through a private dbus-daemon when one is installed.
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const {
  DBusError,
  Variant,
  connect,
  decodeMessage,
  encodeMessage,
  matchRule,
  messageLength,
  sessionBusPath,
  splitSignature,
} = require("../dbus-session.cjs");
const { fakeBusSkipReason, skipWithoutUnixSockets, startBus, startStandInBus, unixSocketRefusal } = require("./fake-desktop-bus.cjs");

test("signatures split into complete types", () => {
  assert.deepEqual(splitSignature("sa{sv}(ii)ao"), ["s", "a{sv}", "(ii)", "ao"]);
  assert.deepEqual(splitSignature("oa(sa{sv})sa{sv}"), ["o", "a(sa{sv})", "s", "a{sv}"]);
  assert.deepEqual(splitSignature(""), []);
  assert.throws(() => splitSignature("a(s"), /Bad D-Bus signature/);
  assert.throws(() => splitSignature("z"), /Bad D-Bus signature/);
});

test("a method call survives encoding and decoding with the portal's types", () => {
  const raw = encodeMessage({
    type: "call",
    serial: 7,
    destination: "org.freedesktop.portal.Desktop",
    path: "/org/freedesktop/portal/desktop",
    interface: "org.freedesktop.portal.GlobalShortcuts",
    member: "BindShortcuts",
    signature: "oa(sa{sv})sa{sv}",
    body: [
      "/org/freedesktop/portal/desktop/session/1_42/raticode",
      [["dictate-to-rem", { description: new Variant("s", "Dictate to Rem"), preferred_trigger: new Variant("s", "CTRL+ALT+space") }]],
      "",
      { handle_token: new Variant("s", "raticode1") },
    ],
  });
  assert.equal(messageLength(raw), raw.length);
  assert.equal(messageLength(raw.subarray(0, 10)), 0);
  const message = decodeMessage(raw);
  assert.equal(message.type, 1);
  assert.equal(message.serial, 7);
  assert.equal(message.member, "BindShortcuts");
  assert.equal(message.interface, "org.freedesktop.portal.GlobalShortcuts");
  assert.deepEqual(message.body, [
    "/org/freedesktop/portal/desktop/session/1_42/raticode",
    [["dictate-to-rem", { description: "Dictate to Rem", preferred_trigger: "CTRL+ALT+space" }]],
    "",
    { handle_token: "raticode1" },
  ]);
});

test("every basic type keeps its value, including 64-bit timestamps and alignment after bytes", () => {
  const raw = encodeMessage({
    type: "signal",
    serial: 1,
    path: "/a",
    interface: "x.y",
    member: "Z",
    signature: "ybnqiuxtdsogbv(yt)ai",
    body: [255, true, -2, 65535, -70000, 4000000000, -5n, 18446744073709551615n, 1.5, "héllo", "/o/p", "a{sv}", false, new Variant("ai", [1, 2]), [1, 99n], []],
  });
  const message = decodeMessage(raw);
  assert.deepEqual(message.body, [255, true, -2, 65535, -70000, 4000000000, -5n, 18446744073709551615n, 1.5, "héllo", "/o/p", "a{sv}", false, [1, 2], [1, 99n], []]);
});

test("strings with a NUL character are refused instead of being cut short", () => {
  assert.throws(() => encodeMessage({ type: "call", serial: 1, path: "/", member: "M", signature: "s", body: ["a\0b"] }), /NUL/);
});

test("big-endian messages from other machines are read too", () => {
  // A hand-built big-endian signal: org.example.Ping("hi") on /p.
  const fields = Buffer.from([
    1, 1, 0x6f, 0, 0, 0, 0, 2, 0x2f, 0x70, 0, 0, 0, 0, 0, 0, // PATH o "/p"
    3, 1, 0x73, 0, 0, 0, 0, 4, 0x50, 0x69, 0x6e, 0x67, 0, 0, 0, 0, // MEMBER s "Ping"
    8, 1, 0x67, 0, 1, 0x73, 0, // SIGNATURE g "s"
  ]);
  const header = Buffer.alloc(16);
  header.write("B", 0, "ascii");
  header[1] = 4;
  header[3] = 1;
  const body = Buffer.from([0, 0, 0, 2, 0x68, 0x69, 0]);
  header.writeUInt32BE(body.length, 4);
  header.writeUInt32BE(3, 8);
  header.writeUInt32BE(fields.length, 12);
  const padded = Buffer.concat([header, fields, Buffer.alloc((8 - ((16 + fields.length) % 8)) % 8)]);
  const raw = Buffer.concat([padded, body]);
  assert.equal(messageLength(raw), raw.length);
  const message = decodeMessage(raw);
  assert.equal(message.path, "/p");
  assert.equal(message.member, "Ping");
  assert.deepEqual(message.body, ["hi"]);
});

test("messages larger than the cap are refused before they are buffered", () => {
  const header = Buffer.alloc(16);
  header.write("l", 0, "ascii");
  header.writeUInt32LE(64 * 1024 * 1024, 4);
  assert.throws(() => messageLength(header), /too large/);
});

test("the session bus address comes from the environment, with the runtime-dir socket as a fallback", () => {
  assert.equal(sessionBusPath({ DBUS_SESSION_BUS_ADDRESS: "unix:path=/run/user/1000/bus,guid=abc" }), "/run/user/1000/bus");
  assert.equal(sessionBusPath({ DBUS_SESSION_BUS_ADDRESS: "tcp:host=x;unix:abstract=/tmp/dbus-1" }), "\0/tmp/dbus-1");
  assert.equal(sessionBusPath({ XDG_RUNTIME_DIR: "/run/user/5" }, (file) => file === "/run/user/5/bus"), "/run/user/5/bus");
  assert.equal(sessionBusPath({}, () => true), "");
  assert.equal(sessionBusPath({ DBUS_SESSION_BUS_ADDRESS: "unix:path=/nonexistent/raticode-test-session-bus" }), "/nonexistent/raticode-test-session-bus");
});

test("match rules name only what was asked for", () => {
  assert.equal(
    matchRule({ sender: "org.freedesktop.portal.Desktop", interface: "org.freedesktop.portal.Request", member: "Response", path: "/r/1" }),
    "type='signal',sender='org.freedesktop.portal.Desktop',interface='org.freedesktop.portal.Request',member='Response',path='/r/1'",
  );
});

test("connecting with no session bus fails plainly", async () => {
  await assert.rejects(connect({ socketPath: "" }), /No D-Bus session bus/);
});

test("connecting to a bus socket that isn't there fails plainly", async (t) => {
  const refusal = await unixSocketRefusal();
  if (refusal) {
    t.skip(refusal);
    return;
  }
  await assert.rejects(connect({ socketPath: path.join(os.tmpdir(), "no-bus-here") }), /ENOENT|ECONNREFUSED/);
});

/**
 * Starts a stand-in bus for test t, or returns null where this process can't listen on a
 * Unix socket. It needs no dbus-daemon, so it never skips for want of one.
 */
async function standInBus(t, options) {
  if (await skipWithoutUnixSockets(t)) return null;
  const bus = await startStandInBus(options);
  t.after(() => bus.stop());
  return bus;
}

const QUIET = { destination: "org.example.Quiet", path: "/quiet", interface: "org.example.Quiet" };

test("a bus that refuses the sign-in is reported as refusing Raticode, and the socket is let go", async (t) => {
  const bus = await standInBus(t, { authReply: "REJECTED EXTERNAL" });
  if (!bus) return;
  await assert.rejects(connect({ socketPath: bus.socketPath, uid: 1234 }), /refused Raticode \(REJECTED EXTERNAL\)/);
  const peer = await bus.peer();
  // The uid goes as hex-encoded ASCII digits, as the EXTERNAL mechanism wants.
  assert.equal(peer.authLine, `AUTH EXTERNAL ${Buffer.from("1234", "ascii").toString("hex")}`);
  await peer.closed;
  assert.deepEqual(peer.messages, []);
});

test("a bus that signs Raticode in but never answers Hello times out instead of hanging", async (t) => {
  const bus = await standInBus(t, { answerHello: false });
  if (!bus) return;
  await assert.rejects(connect({ socketPath: bus.socketPath, timeoutMs: 200 }), /session bus didn't answer/);
  const peer = await bus.peer();
  await peer.closed;
  assert.deepEqual(peer.messages.map((message) => message.member), ["Hello"]);
});

test("a call the other side never answers fails with NoReply, and the connection keeps working", async (t) => {
  const bus = await standInBus(t, {
    onMessage(message, peer) {
      if (message.member === "Echo") peer.reply(message, { signature: "s", body: [message.body[0]] });
    },
  });
  if (!bus) return;
  const client = await connect({ socketPath: bus.socketPath });
  t.after(() => client.close());
  assert.equal(client.name, ":1.1");
  await assert.rejects(
    client.call({ ...QUIET, member: "Ignored", timeoutMs: 100 }),
    (error) => error instanceof DBusError
      && error.dbusName === "org.freedesktop.DBus.Error.NoReply"
      && /Ignored didn't answer/.test(error.message),
  );
  assert.deepEqual(await client.call({ ...QUIET, member: "Echo", signature: "s", body: ["still here"] }), ["still here"]);
  assert.equal(client.closed, false);
});

test("the bus hanging up fails a pending call and runs onClose handlers", async (t) => {
  const bus = await standInBus(t, {
    onMessage(message, peer) {
      if (message.member === "Slow") peer.close();
    },
  });
  if (!bus) return;
  const client = await connect({ socketPath: bus.socketPath });
  const closes = [];
  client.onClose((error) => closes.push(error));
  await assert.rejects(client.call({ ...QUIET, member: "Slow" }), /connection closed/);
  assert.deepEqual(closes, [null]);
  assert.equal(client.closed, true);
});

test("a call after close() is refused at once and never reaches the bus", async (t) => {
  const bus = await standInBus(t);
  if (!bus) return;
  const client = await connect({ socketPath: bus.socketPath });
  const closes = [];
  client.onClose((error) => closes.push(error));
  client.close();
  assert.equal(client.closed, true);
  assert.deepEqual(closes, [null]);
  await assert.rejects(client.call({ ...QUIET, member: "TooLate" }), /is closed/);
  const peer = await bus.peer();
  await peer.closed;
  assert.deepEqual(peer.messages.map((message) => message.member), ["Hello"]);
  assert.deepEqual(closes, [null]);
});

test("a garbled frame from the bus drops the connection and fails pending calls", async (t) => {
  // A whole frame whose body string claims 1000 bytes it doesn't have.
  const garbled = encodeMessage({ type: "signal", serial: 1, path: "/garbled", interface: "org.example.Garbled", member: "Noise", signature: "s", body: ["hi"] });
  garbled.writeUInt32LE(1000, garbled.length - garbled.readUInt32LE(4));
  assert.equal(messageLength(garbled), garbled.length);
  assert.throws(() => decodeMessage(garbled), /ended early/);

  const bus = await standInBus(t, {
    onMessage(message, peer) {
      if (message.member === "Wait") peer.send(garbled);
    },
  });
  if (!bus) return;
  const client = await connect({ socketPath: bus.socketPath });
  const closes = [];
  const signals = [];
  client.onClose((error) => closes.push(error));
  client.onSignal((message) => signals.push(message));
  const other = client.call({ ...QUIET, member: "Other" });
  await assert.rejects(client.call({ ...QUIET, member: "Wait" }), /ended early/);
  await assert.rejects(other, /ended early/);
  assert.equal(closes.length, 1);
  assert.match(closes[0].message, /ended early/);
  assert.equal(client.closed, true);
  assert.deepEqual(signals, []);
  // Raticode destroyed its socket, so the bus sees it go.
  await (await bus.peer()).closed;
});

/** Starts a private dbus-daemon, or returns null where a test can't have one. */
async function privateBus(t) {
  const skipReason = await fakeBusSkipReason();
  if (skipReason) {
    t.skip(skipReason);
    return null;
  }
  const bus = await startBus();
  t.after(() => bus.stop());
  return bus.socketPath;
}

test("a private bus whose dbus-daemon quits before giving its address leaves no folder behind", async (t) => {
  if (process.platform === "win32") {
    t.skip("the stand-in dbus-daemon is a shell script");
    return;
  }
  const scratch = fs.mkdtempSync(path.join(os.tmpdir(), "failed-bus-"));
  const bin = path.join(scratch, "bin");
  const base = path.join(scratch, "temp");
  fs.mkdirSync(bin);
  fs.mkdirSync(base);
  // Stands in for a dbus-daemon that can't start, as where its socket is refused.
  fs.writeFileSync(path.join(bin, "dbus-daemon"), "#!/bin/sh\nexit 3\n", { mode: 0o755 });
  const savedPath = process.env.PATH;
  t.after(() => {
    process.env.PATH = savedPath;
    fs.rmSync(scratch, { recursive: true, force: true });
  });
  process.env.PATH = `${bin}${path.delimiter}${savedPath}`;
  await assert.rejects(startBus({ base }), /dbus-daemon exited with 3/);
  assert.deepEqual(fs.readdirSync(base), []);
});

test("a real dbus-daemon carries calls, replies, errors and matched signals between two connections", async (t) => {
  const socketPath = await privateBus(t);
  if (!socketPath) return;
  const service = await connect({ socketPath });
  const client = await connect({ socketPath });
  t.after(() => { service.close(); client.close(); });
  assert.match(client.name, /^:1\.\d+$/);
  assert.deepEqual(await service.requestName("org.example.Echo"), [1]);
  assert.equal(await client.nameHasOwner("org.example.Echo"), true);
  assert.equal(await client.nameHasOwner("org.example.Nobody"), false);

  service.serve((message) => {
    if (message.member === "Echo") service.reply(message, { signature: "a{sv}t", body: [{ got: new Variant("s", message.body[0]) }, 12345678901234n] });
    else service.reply(message, { error: "org.example.Error.Nope", errorMessage: "Not here." });
  });
  const reply = await client.call({ destination: "org.example.Echo", path: "/echo", interface: "org.example.Echo", member: "Echo", signature: "s", body: ["hello"] });
  assert.deepEqual(reply, [{ got: "hello" }, 12345678901234n]);
  await assert.rejects(
    client.call({ destination: "org.example.Echo", path: "/echo", interface: "org.example.Echo", member: "Other" }),
    (error) => error.dbusName === "org.example.Error.Nope" && error.message === "Not here.",
  );

  // Only signals that match the rule arrive.
  const seen = [];
  client.onSignal((message) => seen.push([message.path, message.member, message.body]));
  await client.addMatch(matchRule({ interface: "org.example.Echo", member: "Rang", path: "/bell" }));
  service.signal({ path: "/elsewhere", interface: "org.example.Echo", member: "Rang", signature: "u", body: [1] });
  service.signal({ path: "/bell", interface: "org.example.Echo", member: "Rang", signature: "u", body: [2] });
  // A round trip after the signals means they have been delivered.
  await client.call({ destination: "org.example.Echo", path: "/echo", interface: "org.example.Echo", member: "Echo", signature: "s", body: ["sync"] });
  assert.deepEqual(seen, [["/bell", "Rang", [2]]]);

  // The other side going away is noticed.
  const closed = new Promise((resolve) => client.onClose(resolve));
  service.close();
  client.close();
  await closed;
  assert.equal(client.closed, true);
  await assert.rejects(client.call({ destination: "org.example.Echo", path: "/", member: "Echo" }), /closed/);
});
