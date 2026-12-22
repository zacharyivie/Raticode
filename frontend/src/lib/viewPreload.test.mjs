import assert from "node:assert/strict";
import test from "node:test";
import fs from "node:fs";
import { APP_PRELOADED_VIEWS, lazyView, preloadViewsWhenIdle, viewsToPreload } from "./viewPreload.js";
import { SIDEBAR_PLUGINS } from "./plugins.js";

// Runs idle work only when the test says the app is idle.
function idleQueue() {
  const waiting = [];
  return {
    idle: callback => {
      waiting.push(callback);
      return () => { const at = waiting.indexOf(callback); if (at >= 0) waiting.splice(at, 1); };
    },
    get size() { return waiting.length; },
    async runOne() { await waiting.shift()?.(); },
  };
}

test("a lazy view's preload and React share one import, and a failed load is asked for again", async () => {
  let loads = 0;
  let fail = true;
  const View = lazyView(async () => {
    loads += 1;
    if (fail) throw new Error("chunk missing");
    return { default: () => null };
  });
  await assert.rejects(View.preload(), /chunk missing/);
  fail = false;
  const first = View.preload();
  assert.equal(View.preload(), first, "a second preload reuses the load in flight");
  await first;
  assert.equal(loads, 2);
  assert.equal(View.$$typeof, Symbol.for("react.lazy"));
});

test("views load while idle one at a time, in order, and skip what isn't a view", async () => {
  const queue = idleQueue();
  const order = [];
  let release;
  const view = name => ({ preload: () => { order.push(name); return name === "rem" ? new Promise(resolve => { release = resolve; }) : Promise.resolve(); } });
  preloadViewsWhenIdle([view("rem"), false, null, view("kanban"), view("settings")], { win: {}, idle: queue.idle });
  assert.deepEqual(order, [], "nothing loads before the app is idle");
  const running = queue.runOne();
  assert.deepEqual(order, ["rem"]);
  assert.equal(queue.size, 0, "the next view waits until this one has loaded");
  release();
  await running;
  await queue.runOne();
  await queue.runOne();
  assert.deepEqual(order, ["rem", "kanban", "settings"]);
  assert.equal(queue.size, 0);
});

test("a view that fails to load doesn't stop the rest, and stopping cancels what's left", async () => {
  const queue = idleQueue();
  const order = [];
  const stop = preloadViewsWhenIdle([
    { preload: async () => { order.push("broken"); throw new Error("offline"); } },
    { preload: async () => { order.push("posts"); } },
    { preload: async () => { order.push("browser"); } },
  ], { win: {}, idle: queue.idle });
  await queue.runOne();
  await queue.runOne();
  assert.deepEqual(order, ["broken", "posts"]);
  stop();
  assert.equal(queue.size, 0, "the waiting idle callback is cancelled");
  assert.deepEqual(order, ["broken", "posts"]);
});

test("App preloads every lazy view it declares, Rem's first, and skips the views of plugins that are off", () => {
  const app = fs.readFileSync(new URL("../pages/App.jsx", import.meta.url), "utf8");
  const declared = [...app.matchAll(/^const (\w+) = lazyView\(/gm)].map(match => match[1]).sort();
  const planned = APP_PRELOADED_VIEWS.map(([name]) => name);
  assert.equal(declared.length, 15);
  assert.deepEqual([...planned].sort(), declared, "each lazy view in App is in the preload list once");
  assert.match(app, /viewsToPreload\(id => pluginEnabled\(settings\.plugins, id\)\)/, "App preloads from this list");
  const byName = app.match(/^const LAZY_VIEWS = \{([^}]*)\}/m)?.[1].split(",").map(name => name.trim()).filter(Boolean).sort();
  assert.deepEqual(byName, declared, "and finds each listed view by its name");
  // Every gating plugin is a real one, so a renamed plugin can't silently stop a preload.
  const pluginIds = new Set(SIDEBAR_PLUGINS.map(plugin => plugin.id));
  for (const [name, plugin] of APP_PRELOADED_VIEWS) if (plugin) assert.ok(pluginIds.has(plugin), `${name} waits on plugin ${plugin}`);

  assert.deepEqual(viewsToPreload(() => true), planned);
  assert.equal(planned[0], "RemHomeWorkspace", "Rem, the view opened most, loads first");
  assert.deepEqual(viewsToPreload(() => false), [
    "CodeWorkspace", "SettingsPopover", "CommandPalette", "RunPreviewDialog", "WorkflowShortcutDialog", "WhatsNewDialog",
  ], "with every plugin off only the views any screen can open load");
  const withoutPosts = viewsToPreload(plugin => plugin !== "posts" && plugin !== "second-brain");
  assert.ok(!withoutPosts.includes("SocialPostsWorkspace") && !withoutPosts.includes("SecondBrainWorkspace"));
  assert.ok(withoutPosts.includes("KanbanWorkspace") && withoutPosts.includes("DagCanvas"));
});
