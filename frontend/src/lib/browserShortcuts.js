import { browserKeyBinding } from "../../electron/browser-keys.js";
import { KEYBINDING_COMMANDS } from "./settings.js";

// Electron cancels any matching key before the page sees it. Search navigation
// works across the window too, even when the Search panel is hidden, and so do the
// Browser plugin's own commands.
const BROWSER_COMMAND_IDS = new Set(KEYBINDING_COMMANDS
  .filter(({ scope }) => scope === "global" || scope === "search" || scope === "browser")
  .map(({ id }) => id));

export function browserApplicationKeybindings(keybindings) {
  return Object.fromEntries(Object.entries(keybindings ?? {}).filter(([id]) => BROWSER_COMMAND_IDS.has(id)));
}

// Shortcuts handled by the browser chrome in the studio window, from the table shared
// with the Electron side (electron/browser-keys.js). Standard browser keys that would
// collide with app bindings (Ctrl+L, Ctrl+P, ...) apply only while focus is inside this
// browser ("scoped").
export function browserChromeShortcutAction(event, platform = "", { scoped = false } = {}) {
  if (event.defaultPrevented || event.target?.closest?.("[data-terminal-workspace], .xterm")) return null;
  if (event.repeat) return "";
  const binding = browserKeyBinding(
    { key: event.key, ctrl: event.ctrlKey, meta: event.metaKey, alt: event.altKey, shift: event.shiftKey },
    platform,
  );
  if (!binding || (!scoped && !binding.outsideBrowser)) return "";
  return binding.action;
}

// Windows with a web tab on show. Its toolbar listens there for the keys it also takes
// from elsewhere in the window (outsideBrowser), such as Ctrl+R to reload the page.
const windowsShowingBrowser = new Map();

export function markBrowserShown(hostWindow) {
  windowsShowingBrowser.set(hostWindow, (windowsShowingBrowser.get(hostWindow) ?? 0) + 1);
  return () => {
    const count = (windowsShowingBrowser.get(hostWindow) ?? 1) - 1;
    if (count > 0) windowsShowingBrowser.set(hostWindow, count);
    else windowsShowingBrowser.delete(hostWindow);
  };
}

export function browserShownIn(hostWindow) {
  return windowsShowingBrowser.has(hostWindow);
}
