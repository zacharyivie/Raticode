// One Linux session check (linux-session.cjs) for every part of the app that asks: screen
// pictures, the dictation shortcut, RT Computer Use and Raticode (gecko). Each row runs
// all of them on the same session, so they can't disagree about Wayland or X11.
const test = require("node:test");
const assert = require("node:assert/strict");

const { linuxSession } = require("../linux-session.cjs");
const { captureSupport } = require("../screen-context.cjs");
const { shortcutSupport } = require("../global-dictation.cjs");
const { desktopDriver, driverSupport } = require("../computer-desktop.cjs");
const { supportProblem } = require("../gecko-window.cjs");

const SESSIONS = [
  {
    name: "X11 session",
    env: { DISPLAY: ":0", XDG_SESSION_TYPE: "x11" },
    session: { wayland: false, x11: true },
    capture: "list", shortcut: { kind: "native" }, driver: "x11", gecko: "",
  },
  {
    // XDG_SESSION_TYPE alone, without WAYLAND_DISPLAY, still means a Wayland desktop.
    name: "Wayland session named only by XDG_SESSION_TYPE",
    env: { DISPLAY: ":0", XDG_SESSION_TYPE: "wayland" },
    session: { wayland: true, x11: false },
    capture: "portal", shortcut: { kind: "desktop", x11: false }, driver: "xwayland", gecko: "restart",
  },
  {
    name: "Wayland session named only by WAYLAND_DISPLAY",
    env: { DISPLAY: ":0", WAYLAND_DISPLAY: "wayland-0" },
    session: { wayland: true, x11: false },
    capture: "portal", shortcut: { kind: "desktop", x11: false }, driver: "xwayland", gecko: "restart",
  },
  {
    name: "Wayland session, Raticode restarted on X11 for Raticode (gecko)",
    env: { DISPLAY: ":0", XDG_SESSION_TYPE: "wayland" }, ozone: "x11",
    session: { wayland: true, x11: true },
    capture: "xwayland", shortcut: { kind: "desktop", x11: true }, driver: "xwayland", gecko: "",
  },
  {
    // Electron 38 and later ignore the old variable; only the switch runs Raticode on X11.
    name: "Wayland session with the removed ELECTRON_OZONE_PLATFORM_HINT",
    env: { DISPLAY: ":0", XDG_SESSION_TYPE: "wayland", ELECTRON_OZONE_PLATFORM_HINT: "x11" },
    session: { wayland: true, x11: false },
    capture: "portal", shortcut: { kind: "desktop", x11: false }, driver: "xwayland", gecko: "restart",
  },
  {
    name: "Wayland session, Raticode forced to native Wayland",
    env: { DISPLAY: ":0", WAYLAND_DISPLAY: "wayland-0" }, ozone: "wayland",
    session: { wayland: true, x11: false },
    capture: "portal", shortcut: { kind: "desktop", x11: false }, driver: "unsupported", gecko: "restart",
  },
  {
    name: "Wayland session without XWayland",
    env: { WAYLAND_DISPLAY: "wayland-0", XDG_SESSION_TYPE: "wayland" },
    session: { wayland: true, x11: false },
    capture: "portal", shortcut: { kind: "desktop", x11: false }, driver: "unsupported", gecko: /XWayland/,
  },
];

for (const row of SESSIONS) {
  test(`one session check: ${row.name}`, () => {
    const platform = "linux";
    const { env, ozone = "" } = row;
    assert.deepEqual(linuxSession({ env, ozone }), row.session);
    assert.deepEqual(captureSupport({ platform, env, ozone }), { kind: row.capture });
    assert.deepEqual(shortcutSupport({ platform, env, ozone }), row.shortcut);
    assert.equal(driverSupport({ platform, env, ozone }).kind, row.driver);
    // The driver RT Computer Use starts says the same as the Settings status and app log.
    const { support, driver } = desktopDriver({ platform, env, ozone });
    assert.equal(support.kind, row.driver);
    if (row.driver === "unsupported") assert.equal(driver, null);
    else assert.equal(driver.kind, support.kind);
    driver?.close();
    if (row.gecko instanceof RegExp) assert.match(supportProblem({ platform, env, ozone }), row.gecko);
    else assert.equal(supportProblem({ platform, env, ozone }), row.gecko);
  });
}

test("the X11 driver never reads the session from process.env", () => {
  const saved = { ...process.env };
  try {
    process.env.XDG_SESSION_TYPE = "wayland";
    process.env.WAYLAND_DISPLAY = "wayland-0";
    const { driver } = desktopDriver({ platform: "linux", env: { DISPLAY: ":0", XDG_SESSION_TYPE: "x11" } });
    assert.equal(driver.kind, "x11");
    driver.close();
  } finally {
    for (const name of ["XDG_SESSION_TYPE", "WAYLAND_DISPLAY"]) {
      if (name in saved) process.env[name] = saved[name];
      else delete process.env[name];
    }
  }
});
