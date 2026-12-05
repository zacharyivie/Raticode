// Raticode's icon in the system tray, there while the window is closed: what needs you,
// a switch over every trigger on this computer, and the window. The count is the one
// Rem's side pane shows; the renderer sends it over the app icon's channel
// (remNeedsYou.js, app-badge.cjs). Whether triggers are paused comes from the endpoint
// Workflow runs' Pause all triggers switch uses.

const { cleanCount, needsYouText } = require("./app-badge.cjs");

const PAUSE_PATH = "/api/rattish/triggers/pause";
// The Workflow runs switch reads the pause every 15 seconds too. Until the backend
// answers, the tray asks every 2 seconds so the switch turns on soon after start.
const PAUSE_POLL_MS = 15000;
const NOT_READY_POLL_MS = 2000;
// Opens Rem's home on its Needs you group (App.jsx).
const NEEDS_YOU_COMMAND = { action: "rem-needs-you" };

function trayTooltip({ count, listening }) {
  if (listening) return "Raticode · listening for Rem";
  return count ? `Raticode · ${needsYouText(count)}` : "Raticode · running in background";
}

// `paused` is null while the backend can't be reached.
function trayMenuTemplate({ count, paused }, actions) {
  const pause = paused === null
    ? { label: "Pause all triggers (Raticode isn't ready)", type: "checkbox", checked: false, enabled: false }
    : { label: "Pause all triggers", type: "checkbox", checked: paused, click: actions.togglePause };
  return [
    { label: count ? needsYouText(count) : "Nothing needs you", enabled: false },
    { label: "Open what needs you", click: actions.openNeedsYou },
    { type: "separator" },
    pause,
    { type: "separator" },
    { label: "Open Raticode", click: actions.showWindow },
    { type: "separator" },
    { label: "Quit Raticode and stop background work", click: actions.quit },
  ];
}

const pausedFrom = (payload) => (typeof payload?.pause?.paused === "boolean" ? payload.pause.paused : null);

// `request(method, path, body)` calls the backend and throws when it can't be reached.
function createTray({ Tray, Menu, image, request, showWindow, getWindow, quit, log = () => {}, timers = globalThis }) {
  const tray = new Tray(image);
  const state = { count: 0, paused: null, listening: false };
  let tooltip = "";
  let menuKey = "";
  let loading = null;
  let saving = false;
  let timer = null;
  let disposed = false;

  function render({ force = false } = {}) {
    if (disposed || tray.isDestroyed?.()) return;
    const nextTooltip = trayTooltip(state);
    if (nextTooltip !== tooltip) { tooltip = nextTooltip; tray.setToolTip(tooltip); }
    // A new menu only when what it shows changes; dictation changes only the tooltip.
    const key = `${state.count}:${state.paused}`;
    if (!force && key === menuKey) return;
    menuKey = key;
    tray.setContextMenu(Menu.buildFromTemplate(trayMenuTemplate(state, actions)));
  }

  function schedule() {
    if (disposed) return;
    timers.clearTimeout(timer);
    timer = timers.setTimeout(() => void refreshPause(), state.paused === null ? NOT_READY_POLL_MS : PAUSE_POLL_MS);
    timer?.unref?.();
  }

  function refreshPause() {
    if (saving) { schedule(); return Promise.resolve(); }
    loading ??= (async () => {
      try { state.paused = pausedFrom(await request("GET", PAUSE_PATH)); } catch { state.paused = null; }
      loading = null;
      render();
      schedule();
    })();
    return loading;
  }

  async function togglePause() {
    if (saving || state.paused === null) return;
    const paused = !state.paused;
    saving = true;
    try {
      state.paused = pausedFrom(await request("POST", PAUSE_PATH, { paused })) ?? paused;
    } catch (error) {
      log(`The tray couldn't ${paused ? "pause" : "resume"} triggers: ${error?.message ?? error}`);
      try { state.paused = pausedFrom(await request("GET", PAUSE_PATH)); } catch { state.paused = null; }
    } finally {
      saving = false;
    }
    // The menu flips its own checkbox on click, so redraw it even when the state didn't change.
    render({ force: true });
    schedule();
  }

  function openNeedsYou() {
    showWindow();
    const window = getWindow();
    if (!window || window.isDestroyed?.()) return;
    const contents = window.webContents;
    const send = () => { if (!contents.isDestroyed?.()) contents.send("gofer:browser-command", NEEDS_YOU_COMMAND); };
    if (contents.isLoading?.()) contents.once("did-finish-load", send);
    else send();
  }

  const actions = { openNeedsYou, togglePause: () => void togglePause(), showWindow, quit };
  tray.on("click", showWindow);
  tray.on("double-click", showWindow);
  render();
  void refreshPause();

  return {
    setNeedsYou(count) { state.count = cleanCount(count); render(); },
    setListening(listening) { state.listening = listening === true; render(); },
    refreshPause,
    dispose() { disposed = true; timers.clearTimeout(timer); },
  };
}

module.exports = { createTray };
