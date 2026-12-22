// A pretend Linux desktop for tests: a private dbus-daemon with a fake Global Shortcuts
// portal and a fake KDE shortcut service (kglobalaccel) on it, so linux-shortcuts.cjs talks
// real D-Bus without touching the developer's desktop. Only what Raticode uses is
// implemented, with the answers the real services give (checked against Plasma 6.8 and the
// portal spec; see linux-shortcuts.cjs). startStandInBus is a bus without dbus-daemon, for
// tests that need a bus to misbehave: refuse the sign-in, stay silent, hang up or send junk.
const { spawn, spawnSync } = require("node:child_process");
const fs = require("node:fs");
const net = require("node:net");
const os = require("node:os");
const path = require("node:path");
const { Variant, connect, decodeMessage, encodeMessage, messageLength } = require("../dbus-session.cjs");

const PORTAL = "org.freedesktop.portal.Desktop";
const PORTAL_PATH = "/org/freedesktop/portal/desktop";
const SHORTCUTS = "org.freedesktop.portal.GlobalShortcuts";

function dbusDaemonInstalled() {
  return process.platform === "linux" && spawnSync("dbus-daemon", ["--version"]).status === 0;
}

// A Unix socket's path is at most 107 bytes on Linux. dbus-daemon refuses a longer one,
// and Node quietly cuts it short, so a probe on a long path can't be trusted.
const SOCKET_PATH_MAX = 107;
const BUS_FOLDER = "raticode-fake-desktop-";
const BUS_SOCKET = "bus";

function busSocketFits(base) {
  return Buffer.byteLength(path.join(base, `${BUS_FOLDER}XXXXXX`, BUS_SOCKET)) <= SOCKET_PATH_MAX;
}

function writable(base) {
  try {
    fs.accessSync(base, fs.constants.W_OK);
    return true;
  } catch {
    return false;
  }
}

/**
 * Where a private bus's folder goes: the run's temp folder, or /tmp when that path is too
 * long for a socket (as in Raticode's project check, whose temp folder is deep in its data
 * folder and whose sandbox gives it a private /tmp). Null when neither will do.
 */
function busFolderBase() {
  return [os.tmpdir(), "/tmp"].find((base) => busSocketFits(base) && writable(base)) ?? null;
}

let socketCheck = null;

/**
 * Why this process can't listen on a Unix socket for a private bus, or null when it can.
 * Raticode's Claude sandbox for unattended turns refuses socket(AF_UNIX) with EPERM, so a
 * private bus can't start there. Checked once per run by really listening where startBus
 * would put the bus.
 */
function unixSocketRefusal() {
  socketCheck ??= new Promise((resolve) => {
    const base = busFolderBase();
    if (!base) {
      resolve(`no writable temp folder has a path short enough for a Unix socket (${SOCKET_PATH_MAX} bytes)`);
      return;
    }
    const dir = fs.mkdtempSync(path.join(base, BUS_FOLDER));
    const server = net.createServer();
    const done = (reason) => {
      fs.rmSync(dir, { recursive: true, force: true });
      resolve(reason);
    };
    server.once("error", (error) => done(`this sandbox refuses to listen on a Unix socket (${error.code || error.message})`));
    server.listen(path.join(dir, BUS_SOCKET), () => server.close(() => done(null)));
  });
  return socketCheck;
}

/**
 * Skips test `t` by name where this process can't listen on a Unix socket, and returns
 * the reason, or null when the test can go on. Tests that start their own Xvfb or
 * dbus-daemon, or a real main.js (its single-instance lock is a socket), call it before
 * starting anything, so a sandbox that refuses sockets shows them as skipped, not failed.
 */
async function skipWithoutUnixSockets(t, refusal = unixSocketRefusal) {
  const reason = await refusal();
  if (reason) t.skip(reason);
  return reason;
}

/** Why a test can't have a private bus here, or null when it can. */
async function fakeBusSkipReason() {
  if (!dbusDaemonInstalled()) return "dbus-daemon is not installed";
  return unixSocketRefusal();
}

/**
 * Starts a private bus in a new folder under ``base``. Returns { socketPath, stop }.
 * Call fakeBusSkipReason first: it says why a bus can't start here.
 */
async function startBus({ base = busFolderBase() } = {}) {
  if (!base) throw new Error(`No writable temp folder has a path short enough for a Unix socket (${SOCKET_PATH_MAX} bytes)`);
  const dir = fs.mkdtempSync(path.join(base, BUS_FOLDER));
  const socketPath = path.join(dir, BUS_SOCKET);
  const daemon = spawn("dbus-daemon", [
    `--config-file=${path.join(__dirname, "test-session-bus.conf")}`,
    `--address=unix:path=${socketPath}`,
    "--nofork",
    "--print-address",
  ], { stdio: ["ignore", "pipe", "inherit"] });
  try {
    await new Promise((resolve, reject) => {
      daemon.stdout.once("data", resolve);
      daemon.once("error", reject);
      daemon.once("exit", (code, signal) => reject(new Error(`dbus-daemon exited with ${code ?? signal} before giving its address`)));
    });
  } catch (error) {
    // Nothing will call stop() for a bus that never started, so its folder goes now.
    daemon.kill();
    fs.rmSync(dir, { recursive: true, force: true });
    throw error;
  }
  return {
    socketPath,
    stop() {
      daemon.kill();
      fs.rmSync(dir, { recursive: true, force: true });
    },
  };
}

/**
 * Starts a stand-in for the bus: a Unix socket server, no dbus-daemon, that plays the
 * bus's side of the sign-in and reads messages with dbus-session.cjs's own framing.
 * Call skipWithoutUnixSockets first. options:
 *   authReply    the line sent back for the AUTH line (default an OK with a made-up guid)
 *   answerHello  false: leave Hello unanswered (default: answer with the name ":1.1")
 *   onMessage    (message, peer) for every message after Hello
 * Returns { socketPath, peer(), stop() }. peer() resolves to the first connection:
 * { authLine, messages, reply(message, { signature, body }), send(buffer), close(), closed },
 * where closed is a promise that settles when the socket closes.
 */
async function startStandInBus({ authReply = `OK ${"0123456789abcdef".repeat(2)}`, answerHello = true, onMessage = () => {} } = {}) {
  const base = busFolderBase();
  if (!base) throw new Error(`No writable temp folder has a path short enough for a Unix socket (${SOCKET_PATH_MAX} bytes)`);
  const dir = fs.mkdtempSync(path.join(base, BUS_FOLDER));
  const socketPath = path.join(dir, BUS_SOCKET);
  const peers = new Set();
  let firstPeer;
  const first = new Promise((resolve) => { firstPeer = resolve; });

  function standIn(socket) {
    let stage = "auth";
    let buffered = Buffer.alloc(0);
    let serial = 0;
    let closed;
    const peer = {
      authLine: "",
      messages: [],
      closed: new Promise((resolve) => { closed = resolve; }),
      send: (buffer) => socket.write(buffer),
      reply(message, { signature = "", body = [] } = {}) {
        serial += 1;
        socket.write(encodeMessage({ type: "return", serial, replySerial: message.serial, signature, body }));
      },
      close: () => socket.destroy(),
    };

    function line() {
      const end = buffered.indexOf("\r\n");
      if (end < 0) return null;
      const text = buffered.subarray(0, end).toString("ascii");
      buffered = buffered.subarray(end + 2);
      return text;
    }

    function read() {
      if (stage === "auth") {
        const auth = line();
        if (auth === null) return;
        // The client starts with one NUL byte before its first line.
        peer.authLine = auth.replace(/^\0/, "");
        socket.write(`${authReply}\r\n`);
        stage = authReply.startsWith("OK ") ? "begin" : "refused";
      }
      if (stage === "begin") {
        if (line() === null) return;
        stage = "messages";
      }
      while (stage === "messages") {
        const length = messageLength(buffered);
        if (!length || buffered.length < length) return;
        const message = decodeMessage(buffered.subarray(0, length));
        buffered = buffered.subarray(length);
        peer.messages.push(message);
        if (message.member === "Hello" && message.destination === "org.freedesktop.DBus") {
          if (answerHello) peer.reply(message, { signature: "s", body: [":1.1"] });
        } else {
          onMessage(message, peer);
        }
      }
    }

    peers.add(peer);
    socket.on("data", (chunk) => {
      buffered = Buffer.concat([buffered, chunk]);
      read();
    });
    // The client hanging up mid-write is part of what these tests do.
    socket.on("error", () => {});
    socket.on("close", () => {
      peers.delete(peer);
      closed();
    });
    firstPeer(peer);
  }

  const server = net.createServer(standIn);
  try {
    await new Promise((resolve, reject) => {
      server.once("error", reject);
      server.listen(socketPath, resolve);
    });
  } catch (error) {
    fs.rmSync(dir, { recursive: true, force: true });
    throw error;
  }
  return {
    socketPath,
    peer: () => first,
    stop() {
      for (const peer of peers) peer.close();
      server.close();
      fs.rmSync(dir, { recursive: true, force: true });
    },
  };
}

function shortcutList(entries) {
  return entries.map(([id, info]) => [id, {
    description: new Variant("s", info.description),
    trigger_description: new Variant("s", info.trigger),
  }]);
}

/**
 * A fake portal. options:
 *   version          GlobalShortcuts version (0: no GlobalShortcuts interface)
 *   requireAppId     refuse CreateSession unless Register named an app (xdg-desktop-portal 1.21+)
 *   knownApps        app ids with an installed desktop file, for Register
 *   assignKeys       false: like Hyprland, bind without giving a key
 *   holdBind         true: BindShortcuts waits for answerBind(code) (a prompt on screen)
 */
async function startFakePortal(socketPath, options = {}) {
  const service = await connect({ socketPath });
  await service.requestName(PORTAL);
  const state = {
    calls: [],
    apps: new Map(), // connection name -> app id
    stored: new Map(), // app id -> Map(id -> { description, trigger })
    sessions: new Map(), // session path -> { sender, app, bound, closed }
    pendingBind: null,
  };
  const version = options.version ?? 2;

  function respond(message, requestPath, code, results) {
    service.signal({
      destination: message.sender,
      path: requestPath,
      interface: "org.freedesktop.portal.Request",
      member: "Response",
      signature: "ua{sv}",
      body: [code, results],
    });
  }

  function requestPathFor(message, token) {
    return `${PORTAL_PATH}/request/${message.sender.slice(1).replace(/\./g, "_")}/${token}`;
  }

  service.serve((message) => {
    const { member, sender } = message;
    state.calls.push([member, message.interface, message.path]);
    if (message.interface === "org.freedesktop.host.portal.Registry" && member === "Register") {
      const [appId] = message.body;
      if (state.apps.has(sender)) return service.reply(message, { error: "org.freedesktop.portal.Error.Failed", errorMessage: "Connection already associated with an application ID" });
      if (!(options.knownApps ?? []).includes(appId)) return service.reply(message, { error: "org.freedesktop.portal.Error.Failed", errorMessage: `App info not found for '${appId}'` });
      state.apps.set(sender, appId);
      return service.reply(message);
    }
    if (message.interface === "org.freedesktop.DBus.Properties" && member === "Get") {
      if (message.body[0] !== SHORTCUTS || !version) return service.reply(message, { error: "org.freedesktop.DBus.Error.InvalidArgs", errorMessage: "No such interface" });
      return service.reply(message, { signature: "v", body: [new Variant("u", version)] });
    }
    if (message.interface === "org.freedesktop.portal.Session" && member === "Close") {
      const session = state.sessions.get(message.path);
      if (session) session.closed = true;
      return service.reply(message);
    }
    if (message.interface !== SHORTCUTS || !version) {
      return service.reply(message, { error: "org.freedesktop.DBus.Error.UnknownMethod", errorMessage: `No ${member}` });
    }
    const app = state.apps.get(sender) || "";
    if (member === "CreateSession") {
      const [opts] = message.body;
      if (options.requireAppId !== false && !app) return service.reply(message, { error: "org.freedesktop.portal.Error.NotAllowed", errorMessage: "An app id is required" });
      const handle = requestPathFor(message, opts.handle_token);
      const sessionPath = `${PORTAL_PATH}/session/${sender.slice(1).replace(/\./g, "_")}/${opts.session_handle_token}`;
      state.sessions.set(sessionPath, { sender, app, bound: false, closed: false });
      service.reply(message, { signature: "o", body: [handle] });
      return respond(message, handle, 0, { session_handle: new Variant("s", sessionPath) });
    }
    const [sessionPath] = message.body;
    const session = state.sessions.get(sessionPath);
    if (!session || session.closed || session.sender !== sender) {
      return service.reply(message, { error: "org.freedesktop.portal.Error.InvalidArgument", errorMessage: "Invalid session" });
    }
    const stored = state.stored.get(session.app) ?? new Map();
    if (member === "ListShortcuts") {
      const handle = requestPathFor(message, message.body[1].handle_token);
      service.reply(message, { signature: "o", body: [handle] });
      return respond(message, handle, 0, { shortcuts: new Variant("a(sa{sv})", shortcutList([...stored])) });
    }
    if (member === "BindShortcuts") {
      const [, wanted, , opts] = message.body;
      if (session.bound) return service.reply(message, { error: "org.freedesktop.portal.Error.Failed", errorMessage: "An application can only attempt to bind shortcuts of a session once" });
      session.bound = true;
      const handle = requestPathFor(message, opts.handle_token);
      service.reply(message, { signature: "o", body: [handle] });
      state.bindRequests = [...(state.bindRequests ?? []), wanted];
      const finish = (code) => {
        if (code === 0) {
          for (const [id, info] of wanted) {
            if (!stored.has(id)) stored.set(id, { description: info.description, trigger: options.assignKeys === false ? "" : info.preferred_trigger });
          }
          state.stored.set(session.app, stored);
          const bound = [...stored].filter(([id]) => wanted.some(([wantedId]) => wantedId === id));
          respond(message, handle, 0, { shortcuts: new Variant("a(sa{sv})", shortcutList(bound)) });
        } else {
          respond(message, handle, code, {});
        }
      };
      if (options.holdBind) state.pendingBind = finish;
      else finish(options.bindCode ?? 0);
      return undefined;
    }
    return service.reply(message, { error: "org.freedesktop.DBus.Error.UnknownMethod", errorMessage: `No ${member}` });
  });

  function liveSession() {
    return [...state.sessions.entries()].find(([, session]) => !session.closed && session.bound);
  }

  return {
    state,
    /** The person answers the prompt: 0 allow, 1 decline. */
    answerBind(code) {
      const finish = state.pendingBind;
      state.pendingBind = null;
      finish?.(code);
    },
    /** The bound shortcut is pressed. */
    press(id, sessionPath = liveSession()?.[0]) {
      service.signal({ path: PORTAL_PATH, interface: SHORTCUTS, member: "Activated", signature: "osta{sv}", body: [sessionPath, id, 1234n, {}] });
    },
    /** The key is changed in the desktop's settings. */
    rebind(id, trigger) {
      const [sessionPath, session] = liveSession();
      const stored = state.stored.get(session.app);
      stored.get(id).trigger = trigger;
      service.signal({ path: PORTAL_PATH, interface: SHORTCUTS, member: "ShortcutsChanged", signature: "oa(sa{sv})", body: [sessionPath, shortcutList([...stored])] });
    },
    close: () => service.close(),
  };
}

/** A fake KDE shortcut service. options.taken: { [qtKey]: [friendlyName, componentFriendly] } */
async function startFakeKde(socketPath, options = {}) {
  const service = await connect({ socketPath });
  await service.requestName("org.kde.kglobalaccel");
  // "component/action" -> { keys, defaults, present, saved }
  const actions = new Map();
  const calls = [];
  const taken = options.taken ?? {};

  const keyOf = (id) => `${id[0]}/${id[1]}`;
  const sequences = (keys) => keys.map((key) => [[key, 0, 0, 0]]);
  const flat = (seqs) => (seqs || []).map((sequence) => sequence[0][0]).filter(Boolean);

  service.serve((message) => {
    const { member, body } = message;
    calls.push([member, JSON.stringify(body, (_key, value) => (typeof value === "bigint" ? Number(value) : value))]);
    switch (member) {
      case "doRegister": {
        const key = keyOf(body[0]);
        if (!actions.has(key)) actions.set(key, { keys: [], defaults: [], present: false, saved: false });
        return service.reply(message);
      }
      case "setShortcutKeys": {
        const [id, seqs, flags] = body;
        const action = actions.get(keyOf(id));
        if (!action) return service.reply(message, { signature: "a(ai)", body: [[]] });
        action.present = Boolean(flags & 2);
        if (flags & 8) {
          action.defaults = flat(seqs);
          return service.reply(message, { signature: "a(ai)", body: [seqs] });
        }
        if (!(flags & 4) && action.saved) return service.reply(message, { signature: "a(ai)", body: [sequences(action.keys)] });
        action.keys = flat(seqs);
        action.saved = true;
        return service.reply(message, { signature: "a(ai)", body: [sequences(action.keys)] });
      }
      case "globalShortcutAvailable": {
        const [[keys], component] = body;
        const key = keys[0];
        const usedByOther = Boolean(taken[key]) || [...actions.entries()].some(([name, action]) => !name.startsWith(`${component}/`) && action.keys.includes(key));
        return service.reply(message, { signature: "b", body: [!usedByOther] });
      }
      case "globalShortcutsByKey": {
        const key = body[0][0][0];
        const holder = taken[key];
        const found = holder ? [[holder[0], holder[0], "other", holder[1], "default", "Default Context", [key], [key]]] : [];
        return service.reply(message, { signature: "a(ssssssaiai)", body: [found] });
      }
      case "setInactive": {
        const action = actions.get(keyOf(body[0]));
        if (action) action.present = false;
        return service.reply(message);
      }
      case "unRegister": {
        actions.delete(keyOf(body[0]));
        return service.reply(message);
      }
      default:
        return service.reply(message, { error: "org.freedesktop.DBus.Error.UnknownMethod", errorMessage: `No ${member}` });
    }
  });

  return {
    actions,
    calls,
    /** A press, as KWin reports it. */
    press(component, action) {
      service.signal({
        path: `/component/${component.replace(/[^a-zA-Z0-9]/g, "_")}`,
        interface: "org.kde.kglobalaccel.Component",
        member: "globalShortcutPressed",
        signature: "ssx",
        body: [component, action, 99n],
      });
    },
    /** The key is changed in System Settings. */
    rebind(component, action, key) {
      const entry = actions.get(`${component}/${action}`);
      entry.keys = [key];
      service.signal({ path: "/kglobalaccel", interface: "org.kde.KGlobalAccel", member: "yourShortcutsChanged", signature: "asa(ai)", body: [[component, action, "", ""], sequences([key])] });
    },
    close: () => service.close(),
  };
}

module.exports = { fakeBusSkipReason, skipWithoutUnixSockets, startBus, startFakeKde, startFakePortal, startStandInBus, unixSocketRefusal };
