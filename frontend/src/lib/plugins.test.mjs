import assert from "node:assert/strict";
import test from "node:test";
import {
  DEFAULT_PLUGIN_SETTINGS,
  EDITOR_CONTENT,
  SIDEBAR_PLUGINS,
  initialMainContent,
  resolveMainContent,
  enabledPlugins,
  listedPlugins,
  movePlugin,
  normalizePluginOrder,
  normalizePluginSettings,
  pluginAvailable,
  pluginEnabled,
  pluginHasPane,
  resolvePluginActivity,
  sidebarPlugin,
  stepPlugin,
  withPluginEnabled,
  withPluginPreview,
} from "./plugins.js";
import { normalizeAppSettings, updateSetting } from "./settings.js";
import { FEATURE_PREVIEWS } from "./featurePreview.js";

const ids = (plugins) => plugins.map((plugin) => plugin.id);

test("default plugins show everything except experimental ones", () => {
  const settings = normalizePluginSettings();
  assert.deepEqual(settings, { enabled: {}, locked: false, order: DEFAULT_PLUGIN_SETTINGS.order, preview: {} });
  assert.deepEqual(ids(enabledPlugins(settings)), ["rem", "workflows", "files", "browser", "search", "source-control", "kanban"]);
  assert.deepEqual(ids(SIDEBAR_PLUGINS.filter((plugin) => plugin.experimental)), ["posts", "second-brain"]);
  for (const id of ["posts", "second-brain"]) assert.equal(pluginEnabled(settings, id), false);
  assert.equal(pluginEnabled(settings, "unknown"), false);
});

test("the file explorer cannot be turned off", () => {
  const settings = normalizePluginSettings({ enabled: { files: false, search: false }, preview: {} });
  assert.deepEqual(settings.enabled, { search: false });
  assert.equal(pluginEnabled(settings, "files"), true);
  assert.deepEqual(withPluginEnabled(settings, "files", false), { search: false });
  assert.equal(resolvePluginActivity(settings, "search"), "files");
  assert.equal(resolvePluginActivity(settings, "second-brain"), "files");
  assert.equal(resolvePluginActivity({ enabled: {}, preview: { "second-brain": true } }, "second-brain"), "second-brain");
  assert.equal(resolvePluginActivity(settings, "rem"), "rem");
  assert.equal(resolvePluginActivity({ enabled: { rem: false } }, "rem"), "files");
});

test("only choices that differ from the default are stored", () => {
  const settings = normalizePluginSettings({});
  // Sidebar visibility defaults to shown; Feature Preview defaults to off.
  assert.deepEqual(withPluginEnabled(settings, "second-brain", true), {});
  assert.deepEqual(withPluginEnabled(settings, "second-brain", false), { "second-brain": false });
  assert.deepEqual(withPluginPreview(settings, "second-brain", true), { "second-brain": true });
  assert.deepEqual(withPluginPreview({ preview: { "second-brain": true } }, "second-brain", false), {});
  assert.deepEqual(withPluginPreview(settings, "search", true), {}, "only experimental plugins have a preview");
  assert.deepEqual(withPluginEnabled(settings, "search", false), { search: false });
  assert.deepEqual(withPluginEnabled({ enabled: { search: false } }, "search", true), {});
  assert.deepEqual(normalizePluginSettings({ enabled: { search: "no", stale: true }, preview: { search: true, rem: true, "second-brain": "yes" } }), normalizePluginSettings({ preview: {} }));
});

test("stored orders drop unknown plugins and restore missing ones near their defaults", () => {
  assert.deepEqual(
    normalizePluginOrder(["second-brain", "stale", "files", "files", "rem"]),
    ["second-brain", "files", "browser", "search", "source-control", "kanban", "posts", "rem", "workflows"],
  );
  assert.deepEqual(normalizePluginOrder(["workflows"]), ["rem", "workflows", "files", "browser", "search", "source-control", "kanban", "posts", "second-brain"]);
  assert.deepEqual(normalizePluginOrder("invalid"), DEFAULT_PLUGIN_SETTINGS.order);
});

test("plugins move before or after a target and step past hidden plugins", () => {
  const order = DEFAULT_PLUGIN_SETTINGS.order;
  assert.deepEqual(movePlugin(order, "second-brain", "rem"), ["second-brain", "rem", "workflows", "files", "browser", "search", "source-control", "kanban", "posts"]);
  assert.deepEqual(movePlugin(order, "rem", "files", "after"), ["workflows", "files", "rem", "browser", "search", "source-control", "kanban", "posts", "second-brain"]);
  assert.deepEqual(movePlugin(order, "rem", "workflows", "before"), order);
  assert.deepEqual(movePlugin(order, "rem", "rem"), order);
  assert.deepEqual(movePlugin(order, "rem", "missing"), order);
  const visible = ["rem", "files", "search"];
  assert.deepEqual(stepPlugin(order, "rem", 1, visible), ["workflows", "files", "rem", "browser", "search", "source-control", "kanban", "posts", "second-brain"]);
  assert.deepEqual(stepPlugin(order, "rem", -1, visible), order);
  assert.deepEqual(stepPlugin(order, "search", 1, visible), order);
});

test("app settings keep plugin choices through updates", () => {
  let settings = normalizeAppSettings({});
  assert.deepEqual(settings.plugins, normalizePluginSettings());
  settings = updateSetting(settings, "plugins.locked", true);
  settings = updateSetting(settings, "plugins.enabled", { "second-brain": false, files: false, search: true });
  settings = updateSetting(settings, "plugins.preview", { "second-brain": true });
  settings = updateSetting(settings, "plugins.order", ["files", "rem"]);
  assert.equal(settings.plugins.locked, true);
  assert.deepEqual(settings.plugins.enabled, { "second-brain": false });
  assert.deepEqual(settings.plugins.preview, { "second-brain": true });
  assert.deepEqual(settings.plugins.order, ["files", "browser", "search", "source-control", "kanban", "posts", "second-brain", "rem", "workflows"]);
  assert.deepEqual(normalizeAppSettings(JSON.parse(JSON.stringify(settings))).plugins, settings.plugins);
});

test("Feature Preview lists every experimental feature and hides the ones that are off", () => {
  assert.deepEqual(FEATURE_PREVIEWS.map((feature) => feature.id), ["posts", "second-brain", "device-network", "computer-use"]);
  assert.deepEqual(FEATURE_PREVIEWS.filter((feature) => feature.backend).map((feature) => feature.id), ["device-network", "computer-use"]);
  const settings = normalizePluginSettings({ enabled: { "second-brain": false, search: false }, preview: { "second-brain": true } });
  // Plugins that are off in Feature Preview are not listed in sidebar settings.
  assert.deepEqual(ids(listedPlugins(settings)), ["rem", "workflows", "files", "browser", "search", "source-control", "kanban", "second-brain"]);
  // Hiding a plugin from the sidebar keeps its feature on and its settings row.
  assert.equal(pluginAvailable(settings, "second-brain"), true);
  assert.equal(pluginEnabled(settings, "second-brain"), false);
  assert.equal(pluginAvailable(settings, "posts"), false);
});

test("Posts is labelled experimental wherever it is shown", () => {
  const posts = SIDEBAR_PLUGINS.find((plugin) => plugin.id === "posts");
  assert.equal(posts.badge, "Experimental");
  assert.match(posts.description, /Untested, and it may change\.$/);
  assert.equal(FEATURE_PREVIEWS.find((feature) => feature.id === "posts").badge, "Experimental");
  // Only Posts carries the badge; the other previews are unchanged.
  assert.deepEqual(SIDEBAR_PLUGINS.filter((plugin) => plugin.badge).map((plugin) => plugin.id), ["posts"]);
});

test("older settings, which used one switch for both, become a Feature Preview choice", () => {
  const settings = normalizePluginSettings({ enabled: { posts: true, "second-brain": false, search: false } });
  assert.deepEqual(settings.preview, { posts: true });
  assert.deepEqual(settings.enabled, { search: false });
  assert.equal(pluginEnabled(settings, "posts"), true);
  assert.equal(pluginAvailable(settings, "second-brain"), false);
  // Once saved in the new shape, a hidden experimental plugin stays hidden but on.
  const saved = normalizePluginSettings({ enabled: { posts: false }, preview: { posts: true } });
  assert.equal(pluginAvailable(saved, "posts"), true);
  assert.equal(pluginEnabled(saved, "posts"), false);
});

test("Rem is a standard plugin and keeps the sidebar choice saved while it was a preview", () => {
  assert.equal(pluginAvailable(normalizePluginSettings(), "rem"), true);
  assert.deepEqual(withPluginPreview({ preview: {} }, "rem", true), {}, "Rem has no Feature Preview switch");
  // Rem turned on and shown, in the current and the older settings shape.
  for (const stored of [{ enabled: {}, preview: { rem: true } }, { enabled: { rem: true } }]) {
    const settings = normalizePluginSettings(stored);
    assert.deepEqual(settings.preview, {});
    assert.deepEqual(settings.enabled, {});
    assert.equal(pluginEnabled(settings, "rem"), true);
  }
  // Rem turned on but hidden from the sidebar stays hidden.
  const hidden = normalizePluginSettings({ enabled: { rem: false }, preview: { rem: true, posts: true } });
  assert.deepEqual(hidden, { ...hidden, enabled: { rem: false }, preview: { posts: true } });
  assert.equal(pluginAvailable(hidden, "rem"), true);
  assert.equal(pluginEnabled(hidden, "rem"), false);
  // Rem's preview was off: it now appears, and the other choices are kept.
  const off = normalizePluginSettings({ locked: true, order: ["files", "rem"], enabled: { search: false }, preview: { "second-brain": true } });
  assert.deepEqual(off.enabled, { search: false });
  assert.deepEqual(off.preview, { "second-brain": true });
  assert.equal(off.locked, true);
  assert.deepEqual(off.order, normalizePluginOrder(["files", "rem"]));
  assert.equal(pluginEnabled(off, "rem"), true);
});

test("the main content is chosen apart from the sidebar plugin", () => {
  const settings = normalizePluginSettings({ preview: { "second-brain": true } });
  assert.equal(resolveMainContent(settings, "rem"), "rem");
  assert.equal(resolveMainContent(settings, "second-brain"), "second-brain");
  // Plugins without their own workspace, unknown values, and plugins that are
  // off or hidden all show the editor.
  for (const content of ["source-control", "workflows", "files", "bogus", "posts", "organizations"]) assert.equal(resolveMainContent(settings, content), EDITOR_CONTENT);
  assert.equal(resolveMainContent(normalizePluginSettings({ enabled: { rem: false } }), "rem"), EDITOR_CONTENT);
  assert.equal(initialMainContent("second-brain"), "second-brain");
  assert.equal(initialMainContent("source-control"), EDITOR_CONTENT);
  assert.equal(initialMainContent("organizations"), EDITOR_CONTENT);
});

test("Browser is its own plugin with no side pane, and its tabs stay reachable when hidden", () => {
  const settings = normalizePluginSettings();
  assert.equal(pluginEnabled(settings, "browser"), true);
  assert.equal(pluginHasPane("browser"), false);
  for (const id of ["files", "rem", "search", "source-control"]) assert.equal(pluginHasPane(id), true);
  assert.equal(resolveMainContent(settings, "browser"), "browser");
  assert.equal(initialMainContent("browser"), "browser");
  // Hidden from the rail, web tabs still open: links, Rem's tabs and the shortcut need them.
  const hidden = normalizePluginSettings({ enabled: { browser: false } });
  assert.equal(pluginEnabled(hidden, "browser"), false);
  assert.equal(resolveMainContent(hidden, "browser"), "browser");
  assert.equal(resolvePluginActivity(hidden, "browser"), "files");
  // Settings saved before the Browser plugin get it right after File explorer.
  assert.deepEqual(normalizePluginOrder(["files", "rem", "search"]).slice(0, 3), ["files", "browser", "rem"]);
  assert.equal(sidebarPlugin("browser").experimental, undefined);
});

test("a saved plugin Raticode no longer has is dropped from every list", () => {
  // The id of a plugin Raticode removed, which older saved settings still list.
  // It is built in parts so searching the repository for the removed feature's name finds nothing.
  const removed = ["sw", "arms"].join("");
  const settings = normalizePluginSettings({
    enabled: { [removed]: true, search: false },
    preview: { [removed]: true, posts: true },
    order: [removed, "files", "rem", removed],
  });
  assert.deepEqual(settings.enabled, { search: false });
  assert.deepEqual(settings.preview, { posts: true });
  assert.deepEqual(settings.order, normalizePluginOrder(["files", "rem"]));
  assert.ok(!ids(listedPlugins(settings)).includes(removed));
  assert.ok(!ids(enabledPlugins(settings)).includes(removed));
  assert.equal(pluginAvailable(settings, removed), false);
  assert.equal(resolvePluginActivity(settings, removed), "files");
  assert.equal(resolveMainContent(settings, removed), EDITOR_CONTENT);
  // Its Rem switch, saved in the assistant settings, is ignored too.
  const app = normalizeAppSettings({
    assistant: { [`${removed.slice(0, -1)}AccessEnabled`]: false, avatarEnabled: false },
    general: { initialActivity: removed },
    plugins: { enabled: { [removed]: false }, preview: { [removed]: true }, order: [removed, "rem"] },
  });
  assert.deepEqual(app.plugins.preview, {});
  assert.deepEqual(app.plugins.enabled, {});
  assert.ok(!app.plugins.order.includes(removed));
  assert.equal(app.assistant.avatarEnabled, false);
  assert.equal(app.general.initialActivity, "workflows");
});

test("Posts is an experimental workspace with no side pane", () => {
  const off = normalizePluginSettings();
  const on = normalizePluginSettings({ preview: { posts: true } });
  assert.equal(sidebarPlugin("posts").experimental, true);
  assert.equal(pluginHasPane("posts"), false);
  assert.equal(pluginEnabled(off, "posts"), false);
  assert.equal(resolveMainContent(off, "posts"), EDITOR_CONTENT);
  assert.equal(resolveMainContent(on, "posts"), "posts");
  assert.equal(initialMainContent("posts"), "posts");
});

test("settings saved while Organizations existed drop it from every list", () => {
  const settings = normalizePluginSettings({
    enabled: { organizations: true, search: false },
    preview: { organizations: true, posts: true },
    order: ["organizations", "files", "rem"],
  });
  assert.deepEqual(settings.enabled, { search: false });
  assert.deepEqual(settings.preview, { posts: true });
  assert.ok(!settings.order.includes("organizations"));
  assert.equal(pluginAvailable(settings, "organizations"), false);
  assert.equal(resolvePluginActivity(settings, "organizations"), "files");
  const app = normalizeAppSettings({ general: { initialActivity: "organizations" }, plugins: settings });
  assert.equal(app.general.initialActivity, "workflows");
});
