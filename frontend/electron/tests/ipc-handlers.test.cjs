// registerIpcHandlers (ipc-handlers.cjs) fails closed: without a sender check, or with
// a handler missing, it throws before registering any channel.
const test = require("node:test");
const assert = require("node:assert/strict");

const { ipcHandlerDefinitions, registerIpcHandlers } = require("../ipc-handlers.cjs");

function fakeIpcMain() {
  const channels = [];
  return { channels, handle: (channel) => channels.push(channel) };
}

function allHandlers() {
  return Object.fromEntries(ipcHandlerDefinitions.map(([, handlerName]) => [handlerName, async () => handlerName]));
}

const passThrough = (handler) => handler;

test("registerIpcHandlers throws and registers nothing without a sender check", () => {
  for (const options of [undefined, {}, { secureHandler: null }, { secureHandler: "yes" }]) {
    const ipcMain = fakeIpcMain();
    assert.throws(() => registerIpcHandlers(ipcMain, allHandlers(), options), /options\.secureHandler/);
    assert.deepEqual(ipcMain.channels, []);
  }
});

test("registerIpcHandlers names a missing handler and registers nothing, even with a sender check", () => {
  const ipcMain = fakeIpcMain();
  assert.throws(
    () => registerIpcHandlers(ipcMain, { ...allHandlers(), listDirectory: undefined }, { secureHandler: passThrough }),
    /^Error: Missing IPC handler: listDirectory$/,
  );
  assert.deepEqual(ipcMain.channels, []);

  const lastName = ipcHandlerDefinitions.at(-1)[1];
  assert.throws(
    () => registerIpcHandlers(ipcMain, { ...allHandlers(), [lastName]: "not a function" }, { secureHandler: passThrough }),
    new RegExp(`Missing IPC handler: ${lastName}`),
  );
  assert.deepEqual(ipcMain.channels, []);
});

test("registerIpcHandlers reports a missing handler before a missing sender check", () => {
  const ipcMain = fakeIpcMain();
  assert.throws(
    () => registerIpcHandlers(ipcMain, { ...allHandlers(), listDirectory: undefined }),
    /Missing IPC handler: listDirectory/,
  );
  assert.deepEqual(ipcMain.channels, []);
});

test("registerIpcHandlers registers every channel through the sender check", () => {
  const ipcMain = fakeIpcMain();
  const wrapped = [];
  registerIpcHandlers(ipcMain, allHandlers(), {
    secureHandler: (handler, channel) => {
      wrapped.push(channel);
      return handler;
    },
  });
  const channels = ipcHandlerDefinitions.map(([channel]) => channel);
  assert.deepEqual(ipcMain.channels, channels);
  assert.deepEqual(wrapped, channels);
});
