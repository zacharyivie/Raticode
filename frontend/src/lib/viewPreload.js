import { lazy } from "react";

// A lazy view whose code can also be loaded before it is opened. preload() and React share
// one import: a view opened while its code is loading waits for that load, and a failed load
// is asked for again the next time.
export function lazyView(load) {
  let loading = null;
  const preload = () => {
    loading ||= load().catch(failure => { loading = null; throw failure; });
    return loading;
  };
  const View = lazy(preload);
  View.preload = preload;
  return View;
}

function whenIdle(callback, win) {
  if (typeof win.requestIdleCallback === "function") {
    const id = win.requestIdleCallback(callback, { timeout: 2000 });
    return () => win.cancelIdleCallback?.(id);
  }
  const id = win.setTimeout(callback, 200);
  return () => win.clearTimeout(id);
}

// The lazy views App loads while idle, in this order (the ones opened most come first), each
// with the plugin that must be on for it to load; null loads it whatever plugins are on.
export const APP_PRELOADED_VIEWS = Object.freeze([
  ["RemHomeWorkspace", "rem"],
  ["CodeWorkspace", null],
  ["SettingsPopover", null],
  ["CommandPalette", null],
  ["KanbanWorkspace", "kanban"],
  ["RemConversations", "rem"],
  ["RemSettingsPane", "rem"],
  ["SecondBrainWorkspace", "second-brain"],
  ["SocialPostsWorkspace", "posts"],
  ["BrowserWindowHost", "browser"],
  ["WorkflowRunsView", "workflows"],
  ["DagCanvas", "workflows"],
  ["RunPreviewDialog", null],
  ["WorkflowShortcutDialog", null],
  ["WhatsNewDialog", null],
].map(Object.freeze));

// The names of the views to preload, in order, given whether each plugin is on.
export function viewsToPreload(pluginOn) {
  return APP_PRELOADED_VIEWS.filter(([, plugin]) => !plugin || pluginOn(plugin)).map(([name]) => name);
}

// Loads views' code while the app is idle, one view at a time in the order given, so
// opening one later shows it at once. One at a time keeps the renderer under its limit on
// requests in flight, which a burst of imports went over before. Returns a stop function.
export function preloadViewsWhenIdle(views, { win = globalThis.window, idle = whenIdle } = {}) {
  const queue = views.filter(view => typeof view?.preload === "function");
  let stopped = false;
  let cancel = () => {};
  const next = () => {
    if (stopped || !queue.length) return;
    cancel = idle(async () => {
      if (stopped) return;
      // A view that fails loads again when it is opened, where its error is shown.
      try { await queue.shift().preload(); } catch { /* opened later, it shows the error */ }
      next();
    }, win);
  };
  if (win) next();
  return () => { stopped = true; cancel(); };
}
