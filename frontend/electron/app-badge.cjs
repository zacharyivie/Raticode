// The number of things that need you, on Raticode's app icon: the dock on macOS, a
// LauncherEntry dock on Linux and an overlay on the Windows taskbar button. The
// renderer sends the count Rem's side pane shows (remNeedsYou.js) when it changes; the
// tray (background-tray.cjs) says the same count.

const MAX_COUNT = 9999;

const needsYouText = (count) => `${count} ${count === 1 ? "thing needs" : "things need"} you`;

// A 16×16 amber dot for the Windows taskbar overlay, as raw BGRA pixels.
function dotBitmap(size = 16) {
  const pixels = Buffer.alloc(size * size * 4);
  const center = (size - 1) / 2;
  const radius = size / 2;
  for (let y = 0; y < size; y += 1) {
    for (let x = 0; x < size; x += 1) {
      const distance = Math.hypot(x - center, y - center);
      // One pixel of soft edge so the dot isn't jagged.
      const alpha = Math.max(0, Math.min(1, radius - distance));
      const offset = (y * size + x) * 4;
      pixels[offset] = 0x0b; // blue
      pixels[offset + 1] = 0x9e; // green
      pixels[offset + 2] = 0xf5; // red
      pixels[offset + 3] = Math.round(alpha * 255);
    }
  }
  return pixels;
}

function cleanCount(value) {
  const count = Number(value);
  return Number.isFinite(count) && count > 0 ? Math.min(Math.floor(count), MAX_COUNT) : 0;
}

function createAppBadge({ app, nativeImage, getWindow, platform = process.platform }) {
  let shown = 0;
  let overlayWindow = null;
  let dot = null;

  function showOnWindows(count) {
    const window = getWindow();
    if (!window || window.isDestroyed?.()) { overlayWindow = null; return; }
    overlayWindow = window;
    if (!count) { window.setOverlayIcon(null, ""); return; }
    dot ??= nativeImage.createFromBitmap(dotBitmap(), { width: 16, height: 16 });
    window.setOverlayIcon(dot, needsYouText(count));
  }

  return {
    // `show` is Settings › General's "Show what needs you on the app icon"; off keeps the icon at 0.
    update({ count, show } = {}) {
      const next = show === true ? cleanCount(count) : 0;
      if (platform === "win32") {
        // The overlay belongs to one window, so a new main window gets it again.
        const window = getWindow();
        if (next === shown && (window === overlayWindow || (!next && !overlayWindow))) return shown;
        shown = next;
        showOnWindows(next);
        return shown;
      }
      if (next === shown) return shown;
      shown = next;
      app.setBadgeCount(next);
      return shown;
    },
  };
}

module.exports = { cleanCount, createAppBadge, needsYouText };
