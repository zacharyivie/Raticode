// Which display system a Linux desktop session uses, and which one Raticode's own windows
// use. Every part of the app that cares (screen pictures, the dictation shortcut, RT
// Computer Use, Raticode (gecko)) asks here, so they all give the same answer.
//
// Since Electron 38, Raticode starts as a native Wayland app in a Wayland session. Only the
// --ozone-platform=x11 switch, which the Raticode (gecko) restart adds (gecko-display.cjs),
// runs its windows through XWayland. Electron no longer reads the
// ELECTRON_OZONE_PLATFORM_HINT environment variable, and Chromium 140 removed the
// --ozone-platform-hint switch, so neither is looked at.
//
// env is the process environment; ozone is the --ozone-platform switch's value
// (app.commandLine.getSwitchValue("ozone-platform")), "" when it wasn't given.
// wayland: the desktop session is Wayland.
// x11: Raticode's own windows are X11 windows (an X11 session, or XWayland by the switch).
function linuxSession({ env = process.env, ozone = "" } = {}) {
  const wayland = Boolean(env.WAYLAND_DISPLAY) || env.XDG_SESSION_TYPE === "wayland";
  const x11 = ozone === "x11" || (!wayland && ozone !== "wayland" && Boolean(env.DISPLAY));
  return { wayland, x11 };
}

module.exports = { linuxSession };
