import { useEffect, useSyncExternalStore } from "react";
import { needsYouCount } from "./remHome.js";
import { getState, subscribe } from "./remHomeStore.js";

// The count behind Rem's "2 things need you", outside Rem's side pane: the badge on
// Rem's rail button and the one on the app icon. This module loads with the rail's
// chunk, so remHome.js stays out of the app's first chunk.

let countedTasks = null;
let counted = 0;
// A number, so a poll that changes nothing the count reads re-renders nothing.
function snapshot() {
  const { status, tasks } = getState();
  // Offline, the side pane says "Not connected" instead of a count.
  if (status === "offline") return 0;
  if (tasks !== countedTasks) {
    countedTasks = tasks;
    counted = needsYouCount(tasks);
  }
  return counted;
}

export function useRemNeedsYou() {
  return useSyncExternalStore(subscribe, snapshot, snapshot);
}

// The rail shows up to 9; more reads "9+".
export const railBadgeText = count => (count > 9 ? "9+" : String(count));

// Sends the count to the app icon (main's app-badge.cjs) and the tray (background-tray.cjs)
// when it or the Settings switch changes, not on every poll. `show` is off when Settings ›
// General's "Show what needs you on the app icon" is off; main then keeps the icon at 0,
// and the tray still says the count.
export function useAppIconBadge(count, show) {
  useEffect(() => {
    void window.goferDesktop?.appIconBadge?.update?.({ count, show })?.catch?.(() => {});
  }, [count, show]);
}
