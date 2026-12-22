require("./test-tmp.cjs");
// Rem's browser tab refusals in browser-agent-tabs.cjs: which browser Rem gets
// (agentStreamEngine, through openAgentTab) and each reason openAgentTab says
// no. The factory runs on fakes, so no window, Firefox or Chrome is needed.
// browser-sessions.test.cjs runs Rem's tabs through createBrowserSessions.

const test = require("node:test");
const assert = require("node:assert/strict");
const { createBrowserAgentTabs } = require("../browser-agent-tabs.cjs");
const { PARTITIONS } = require("../browser-policy.cjs");

function fakeEngine({ name, available = true }) {
  return { browser: { name }, status: () => ({ available }) };
}

function fakeGecko({ enabled = true, executable = "/usr/bin/firefox", problem = "", offMessage } = {}) {
  return { offMessage, status: () => ({ enabled, executable, problem }) };
}

function fakeWindow({ destroyed = false, contentsDestroyed = false } = {}) {
  const messages = [];
  return {
    messages,
    isDestroyed: () => destroyed,
    webContents: {
      isDestroyed: () => contentsDestroyed,
      send: (channel, payload) => messages.push({ channel, payload }),
    },
  };
}

// engineLabel and streamEngine as browser-stream-tabs.cjs has them.
function harness({
  engines = { firefox: { name: "Firefox" }, chrome: { name: "Chrome" }, edge: { name: "Microsoft Edge" } },
  unavailable = [],
  defaultEngine = "raticode",
  gecko = fakeGecko(),
  mainWindow = fakeWindow(),
  createView = () => {},
} = {}) {
  const streamEngines = {};
  for (const [key, { name }] of Object.entries(engines)) {
    streamEngines[key] = fakeEngine({ name, available: !unavailable.includes(key) });
  }
  const sessions = new Map();
  const views = [];
  const streamed = [];
  const cleanups = [];
  const engineLabel = (name) => {
    if (name === "firefox") return "Firefox";
    if (!name || name === "raticode") return "Raticode (chromium)";
    if (name === "gecko") return "Raticode (gecko)";
    return streamEngines[name]?.browser?.name || String(name);
  };
  const tabs = createBrowserAgentTabs({
    sessions,
    prompts: new Map(),
    streamEngines,
    streamEngine: () => (defaultEngine !== "raticode" && streamEngines[defaultEngine] ? defaultEngine : ""),
    engineLabel,
    gecko,
    getMainWindow: () => mainWindow,
    baseSession: (fields) => ({ ...fields }),
    createView: (session) => {
      views.push(session);
      createView(session);
    },
    createStreamContents: (session, engine) => streamed.push({ session, engine }),
    registerOwnerCleanup: (owner) => cleanups.push(owner),
  });
  return { tabs, sessions, views, streamed, cleanups, mainWindow };
}

function open(tabs, engine) {
  return tabs.openAgentTab({ agent: "agent-1", label: "Rem", engine });
}

function refusal(tabs, engine) {
  try {
    open(tabs, engine);
  } catch (error) {
    return error.message;
  }
  assert.fail(`opening a ${engine || "default"} tab should have been refused`);
}

test("without a gecko build, Rem can't open a Raticode (gecko) tab", () => {
  const { tabs, sessions } = harness({ gecko: null });
  assert.equal(refusal(tabs, "gecko"), "Rem can't use Raticode (gecko) in this version of Raticode.");
  assert.equal(sessions.size, 0);
});

test("with gecko switched off, Rem is told to turn it on, or gets gecko's own message", () => {
  const off = harness({ gecko: fakeGecko({ enabled: false }) });
  assert.equal(refusal(off.tabs, "gecko"), "Turn on \"Let Rem use Raticode (gecko)\" in Settings > Browser.");
  assert.equal(off.sessions.size, 0);
  const own = harness({ gecko: fakeGecko({ enabled: false, offMessage: "Gecko is off for this Rem." }) });
  assert.equal(refusal(own.tabs, "gecko"), "Gecko is off for this Rem.");
});

test("without Firefox, a Raticode (gecko) tab is refused with advice to use chromium", () => {
  const { tabs, sessions } = harness({ gecko: fakeGecko({ executable: "" }) });
  assert.equal(refusal(tabs, "gecko"), "Firefox was not found, so Raticode (gecko) can't start. Use browser: \"chromium\".");
  assert.equal(sessions.size, 0);
});

test("a gecko problem is passed on as it is, even when Firefox is there", () => {
  const { tabs, sessions } = harness({ gecko: fakeGecko({ problem: "Firefox 115 is too old for Raticode (gecko)." }) });
  assert.equal(refusal(tabs, "gecko"), "Firefox 115 is too old for Raticode (gecko).");
  assert.equal(sessions.size, 0);
});

test("a working gecko opens a streamed gecko tab", () => {
  const { tabs, streamed, mainWindow } = harness();
  const session = open(tabs, "gecko");
  assert.deepEqual(streamed.map((item) => item.engine), ["gecko"]);
  assert.equal(streamed[0].session, session);
  assert.equal(mainWindow.messages.at(-1).payload.engine, "gecko");
});

test("an unknown browser name is refused with the names Rem can use", () => {
  const { tabs, sessions } = harness();
  assert.equal(refusal(tabs, "safari"), "Rem can't open tabs in safari. Use chromium, gecko, firefox, chrome or edge.");
  assert.equal(sessions.size, 0);
});

test("gecko listed among the streamed browsers still goes through gecko's checks", () => {
  const { tabs } = harness({ engines: { gecko: { name: "Gecko" } }, gecko: null });
  assert.equal(refusal(tabs, "gecko"), "Rem can't use Raticode (gecko) in this version of Raticode.");
});

test("'chromium' and 'raticode' both open a Raticode (chromium) tab, whatever the default", () => {
  for (const name of ["chromium", "raticode"]) {
    const { tabs, views, streamed, mainWindow, sessions } = harness({ defaultEngine: "chrome" });
    const session = open(tabs, name);
    assert.deepEqual(views, [session], name);
    assert.equal(streamed.length, 0, name);
    assert.equal(sessions.get(session.id), session, name);
    assert.deepEqual(mainWindow.messages, [{
      channel: "gofer:browser-agent-open",
      payload: { id: session.id, label: "Rem", partition: PARTITIONS.rem, engine: "raticode" },
    }], name);
  }
});

test("without a requested browser, Rem gets the default from Settings > Browser", () => {
  const { tabs, streamed, mainWindow } = harness({ defaultEngine: "firefox" });
  open(tabs, "");
  assert.deepEqual(streamed.map((item) => item.engine), ["firefox"]);
  assert.equal(mainWindow.messages.at(-1).payload.engine, "firefox");
});

test("a browser Rem asked for by name that isn't installed tells Rem to retry with chromium", () => {
  const { tabs, sessions } = harness({ unavailable: ["chrome"] });
  const message = refusal(tabs, "chrome");
  assert.doesNotMatch(message, /default browser/);
  assert.match(message, /chromium/);
  assert.equal(message, "Chrome is not installed on this computer. Retry with browser: \"chromium\".");
  assert.equal(sessions.size, 0);
});

test("a missing default browser still points the user at Settings > Browser", () => {
  const { tabs, sessions } = harness({ defaultEngine: "edge", unavailable: ["edge"] });
  assert.equal(
    refusal(tabs, ""),
    "Microsoft Edge is the default browser in Settings > Browser, but it is not installed. Ask the user to install Microsoft Edge or choose Raticode (chromium) as the default browser.",
  );
  assert.equal(sessions.size, 0);
});

test("a closed or destroyed Raticode window refuses before anything opens", () => {
  const closedWindows = [null, fakeWindow({ destroyed: true }), fakeWindow({ contentsDestroyed: true })];
  for (const mainWindow of closedWindows) {
    const { tabs, sessions, cleanups, views } = harness({ mainWindow });
    assert.equal(refusal(tabs, "chromium"), "The Raticode window is closed. Open Raticode and retry.");
    assert.equal(sessions.size, 0);
    assert.equal(cleanups.length, 0);
    assert.equal(views.length, 0);
  }
  // The window check comes first: a bad browser name behind a closed window
  // still says the window is closed.
  const { tabs } = harness({ mainWindow: null });
  assert.equal(refusal(tabs, "safari"), "The Raticode window is closed. Open Raticode and retry.");
});

test("a Raticode (chromium) view that fails to open leaves no session behind", () => {
  const { tabs, sessions, mainWindow } = harness({
    createView: () => {
      throw new Error("The view could not be made.");
    },
  });
  assert.throws(() => open(tabs, "chromium"), /^Error: The view could not be made\.$/);
  assert.equal(sessions.size, 0);
  assert.equal(tabs.allAgentTabs().length, 0);
  assert.deepEqual(mainWindow.messages, [], "the window is not told about a tab that never opened");
});
