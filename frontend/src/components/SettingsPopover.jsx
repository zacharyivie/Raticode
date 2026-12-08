/*
THESIS: Settings behave like an editor command center, not a form dumped into a modal.
OWN-WORLD: Raticode's zinc surfaces, indigo selection, compact rows, and restrained floating depth.
STORY: Choose a category, change a value, and see it take effect without leaving the workspace.
FIRST VIEWPORT: A searchable two-column dropdown with categories left and dense setting rows right.
FORM: Operate-mode app popover extending the existing studio chrome.
*/
import { useCallback, useEffect, useId, useMemo, useRef, useState } from "react";
import { apiUrl } from "../lib/api";
import {
  Bot,
  Brain,
  ChartNoAxesCombined,
  Code2,
  Command,
  Globe2,
  GripVertical,
  LayoutPanelLeft,
  MonitorCog,
  Palette,
  PcCase,
  PlugZap,
  Puzzle,
  RotateCcw,
  Search,
  Server,
  Terminal,
  Wrench,
  X,
} from "lucide-react";

import DeveloperSettings, { RemMemorySettings } from "./DeveloperSettings.jsx";
import RemResources from "./RemResources.jsx";
import { NumberControl, SettingRowContext, SwitchControl, useSettingRowName } from "./SettingControls.jsx";
import RemsSettings from "./RemsSettings.jsx";
import { openSelfWorkSettings } from "../lib/remKanban.js";
import { SettingsGroup, SettingsGroupsProvider, useSettingsGroupsState } from "./SettingsGroup.jsx";
import { REM_SETTINGS_GROUPS, closedGroupsAround, rowsByGroup } from "../lib/settingsGroups.js";
import ProviderSettings from "./ProviderSettings.jsx";
import CommitMessageSettings from "./CommitMessageSettings.jsx";
import LandingSettings from "./LandingSettings.jsx";
import ScreenshotReviewSwitch from "./ScreenshotReviewSwitch.jsx";
import VoiceTidySettings from "./VoiceTidySettings.jsx";
import DictateAnywhereSettings from "./DictateAnywhereSettings.jsx";
import WorkflowShortcutsSettings from "./WorkflowShortcutsSettings.jsx";
import ScreenContextSettings from "./ScreenContextSettings.jsx";
import SpeechEngineSettings from "./SpeechEngineSettings.jsx";
import UsageDashboard from "./UsageDashboard.jsx";
import PairedDevices from "./PairedDevices.jsx";
import ComputersSettings from "./ComputersSettings.jsx";
import { FEATURE_PREVIEWS } from "../lib/featurePreview.js";
import { useRovingChoice } from "../lib/useRovingChoice.js";
import FirefoxSettings from "./FirefoxSettings.jsx";
import ChromiumBrowserSettings, { CHROMIUM_BROWSERS } from "./ChromiumBrowserSettings.jsx";
import { WEB_BROWSER_OPTIONS } from "../lib/browserEngines.js";
import GeckoSettings from "./GeckoSettings.jsx";
import DefaultBrowserSettings from "./DefaultBrowserSettings.jsx";
import { EXTERNAL_ENGINE_OPTIONS } from "../lib/externalOpens.js";
import "./SettingsPopover.css";
import { PLUGIN_ICONS } from "./pluginIcons.js";
import { useProviderSettingsCapabilities } from "../lib/useProviderSettingsCapabilities.js";
import { PROVIDER_PROBLEM_LABELS, providerName, providerProblem, providerUsable } from "../lib/remProviderStatus.js";
import { ARCHIVE_RETENTION_OPTIONS } from "../lib/threadActivity.js";
import { audioInputConstraints, createSilenceWatch, listAudioInputDevices, silentInputMessage } from "../lib/audioDevices.js";
import { DICTATION_MODES } from "../lib/voiceShortcut.js";
import {
  ASSISTANT_PANE_CONTENT_OPTIONS,
  BOTTOM_PANEL_STARTUP_OPTIONS,
  LAYOUT_PRESETS,
  PANE_SIDE_OPTIONS,
  TERMINAL_LOCATION_OPTIONS,
  activeLayoutPreset,
  workspacePaneOrder,
} from "../lib/layoutPresets.js";
import {
  DEFAULT_APP_SETTINGS,
  KEYBINDING_COMMANDS,
  CHORD_COMMAND_IDS,
  eventToKeybinding,
  formatKeybinding,
  keybindingConflictIds,
  saveAppSettings,
  settingBinding,
} from "../lib/settings.js";
import {
  DEFAULT_PLUGIN_SETTINGS,
  PLUGIN_DRAG_TYPE,
  dropPlacement,
  enabledPlugins,
  listedPlugins,
  movePlugin,
  pluginAvailable,
  pluginEnabled,
  resolvePluginActivity,
  stepPlugin,
  withPluginEnabled,
  withPluginPreview,
} from "../lib/plugins.js";
import { menuModels } from "../lib/providerModels.js";
import { SETTINGS_SECTIONS } from "../lib/settingsSections.js";

const INITIAL_ACTIVITY_IDS = ["rem", "workflows", "files", "search", "source-control", "kanban", "posts", "second-brain"];

const SECTION_ICONS = {
  general: MonitorCog, devices: PcCase, computers: Server, appearance: Palette, editor: Code2, browser: Globe2, terminal: Terminal,
  providers: PlugZap, usage: ChartNoAxesCombined, assistant: Bot, memory: Brain, developer: Wrench,
  layout: LayoutPanelLeft, plugins: Puzzle, keybindings: Command,
};
// How many 50 ms looks a Change link's setting gets before Settings settles for its fallback.
const REVEAL_TRIES = 40;
const FOCUSABLE_TAGS = new Set(["SELECT", "INPUT", "BUTTON", "TEXTAREA"]);
const CATEGORIES = SETTINGS_SECTIONS.map((section) => ({ ...section, icon: SECTION_ICONS[section.id] }));

export default function SettingsPopover({
  initialCategory = "general",
  // Changes with each request for initialCategory, even when it names the same one.
  categoryRequest = 0,
  // A browser whose settings to show, when a tab's menu opened Settings.
  initialBrowserSection = "",
  // Selectors for a setting to scroll to and focus once Settings opens.
  initialReveal = null,
  dataDir = "",
  onChange,
  onChooseDataDirectory,
  onClose,
  onResetAll,
  open,
  settings,
}) {
  const panelRef = useRef(null);
  const searchRef = useRef(null);
  const onCloseRef = useRef(onClose);
  const [category, setCategory] = useState(initialCategory);
  // Help › Keyboard Shortcuts asks for Keybindings while Settings may already be open.
  useEffect(() => { setQuery(""); setCategory(initialCategory); }, [initialCategory, categoryRequest]);
  const [query, setQuery] = useState("");
  const providerState = useProviderSettingsCapabilities(open);
  // A setting another category's link asked for, such as a Change link in Settings >
  // Providers: { category, selectors }, tried in order until one is on the page.
  const [reveal, setReveal] = useState(() => (initialReveal?.length ? { selectors: initialReveal } : null));
  // Folded groups, such as Settings › Rem's Self-work. A link into one opens it first.
  const groups = useSettingsGroupsState();
  const openGroups = groups.open;
  const openSetting = useCallback((target) => {
    setQuery("");
    setCategory(target.category);
    setReveal({ selectors: target.selectors ?? [] });
  }, []);
  onCloseRef.current = onClose;

  useEffect(() => {
    if (!open) return undefined;
    const focusFrame = window.requestAnimationFrame(() => searchRef.current?.focus());
    // Menus opened from Settings (such as the Developer log's) render outside the
    // panel and handle their own Escape; they mark themselves to keep it open.
    const keepsOpen = (target) => Boolean(target?.closest?.("[data-settings-keep-open]"));
    function handlePointerDown(event) {
      if (!panelRef.current?.contains(event.target) && !keepsOpen(event.target)) onCloseRef.current?.();
    }
    function handleKeyDown(event) {
      if (event.key === "Escape" && !keepsOpen(event.target)) onCloseRef.current?.();
    }
    window.addEventListener("pointerdown", handlePointerDown);
    window.addEventListener("keydown", handleKeyDown, true);
    return () => {
      window.cancelAnimationFrame(focusFrame);
      window.removeEventListener("pointerdown", handlePointerDown);
      window.removeEventListener("keydown", handleKeyDown, true);
    };
  }, [open]);

  useEffect(() => {
    if (!open) return undefined;
    const revealCategory = () => {
      if (window.innerWidth <= 600) panelRef.current?.querySelector('[aria-current="page"]')?.scrollIntoView({ block: "nearest", inline: "nearest" });
    };
    const frame = window.requestAnimationFrame(revealCategory);
    window.addEventListener("resize", revealCategory);
    return () => {
      window.cancelAnimationFrame(frame);
      window.removeEventListener("resize", revealCategory);
    };
  }, [category, open]);

  useEffect(() => {
    if (!open || !reveal) return undefined;
    // Parts of a category load their settings first (Self-work does), so look for a
    // moment. The exact control wins; a broader fallback is used only at the end.
    let tries = 0;
    let timer = 0;
    const find = () => {
      const panel = panelRef.current;
      const [exact, ...fallbacks] = reveal.selectors.map((selector) => panel?.querySelector(selector) ?? null);
      const last = tries >= REVEAL_TRIES;
      const node = exact ?? (last ? fallbacks.find(Boolean) : null);
      if (!node && !last) { tries += 1; timer = window.setTimeout(find, 50); return; }
      setReveal(null);
      if (!node) return;
      const show = () => {
        node.scrollIntoView?.({ block: "center", inline: "nearest" });
        if (FOCUSABLE_TAGS.has(node.tagName)) node.focus?.({ preventScroll: true });
      };
      // A setting inside folded groups shows once they open.
      const closed = closedGroupsAround(node);
      if (!closed.length) { show(); return; }
      openGroups(closed);
      window.requestAnimationFrame(show);
    };
    timer = window.setTimeout(find, 0);
    return () => window.clearTimeout(timer);
  }, [open, reveal, openGroups]);

  const matchingCategories = useMemo(
    () => settingsCategoriesForQuery(query, providerState.capabilities),
    [query, providerState.capabilities],
  );
  if (!open) return null;

  return (
    <section
      ref={panelRef}
      aria-label="Application settings"
      className="settings-popover fixed right-3 top-[58px] z-[120] flex h-[min(650px,calc(100vh-72px))] w-[min(780px,calc(100vw-24px))] min-h-0 overflow-clip rounded-xl border border-line bg-white text-ink shadow-panel max-[600px]:flex-col"
      role="dialog"
    >
      <aside className="flex w-44 shrink-0 flex-col border-r border-line bg-slate-50 p-2 max-[600px]:w-full max-[600px]:border-r-0 max-[600px]:border-b">
        <div className="px-2 pb-2 pt-1 max-[600px]:hidden">
          <p className="text-sm font-semibold">Settings</p>
          <p className="mt-0.5 text-[10px] text-muted">Saved on this device</p>
        </div>
        <nav aria-label="Settings categories" className="min-h-0 overflow-y-auto space-y-0.5 max-[600px]:flex max-[600px]:gap-1 max-[600px]:space-y-0 max-[600px]:overflow-x-auto">
          {CATEGORIES.map((item) => {
            const Icon = item.icon;
            const active = item.id === category;
            return (
              <button
                key={item.id}
                aria-current={active ? "page" : undefined}
                className={`flex h-8 w-full items-center gap-2 rounded-md px-2 text-left text-xs transition max-[600px]:w-auto max-[600px]:shrink-0 ${
                  active ? "bg-slate-100 font-semibold text-ink" : "text-muted hover:bg-slate-100 hover:text-ink"
                }`}
                type="button"
                onClick={() => {
                  setCategory(item.id);
                  setQuery("");
                }}
              >
                <Icon aria-hidden="true" size={14} />
                {item.label}
              </button>
            );
          })}
        </nav>
        <div className="mt-auto border-t border-line pt-2 max-[600px]:hidden">
          <button
            className="flex h-8 w-full items-center gap-2 rounded-md px-2 text-left text-xs text-muted transition hover:bg-slate-100 hover:text-ink"
            type="button"
            onClick={onResetAll}
          >
            <RotateCcw aria-hidden="true" size={14} />
            Reset all settings
          </button>
        </div>
      </aside>

      <div className="flex min-h-0 min-w-0 flex-1 flex-col">
        <div className="flex h-12 shrink-0 items-center gap-2 border-b border-line px-4 transition-colors focus-within:border-brand">
          <Search aria-hidden="true" className="text-muted" size={14} />
          <input
            ref={searchRef}
            aria-label="Search settings"
            className="studio-search-input min-w-0 flex-1 bg-transparent text-xs text-ink outline-none placeholder:text-muted"
            placeholder="Search settings"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
          />
          <button
            aria-label="Close settings"
            className="grid h-7 w-7 place-items-center rounded-md text-muted transition hover:bg-slate-100 hover:text-ink"
            type="button"
            onClick={onClose}
          ><X aria-hidden="true" size={14} /></button>
        </div>

        {/* The panel clips instead of hiding overflow, so focus can never scroll it
            and leave half of Settings empty. Positioned content scrolls with this list. */}
        <div className="workflow-scrollbar relative min-h-0 flex-1 overflow-y-auto px-5 pb-8 pt-4 max-[600px]:px-3">
          <SettingsGroupsProvider value={groups} searching={Boolean(query.trim())}>
          {query ? (
            matchingCategories.length ? matchingCategories.map((categoryId) => (
              <SettingsCategory
                key={categoryId}
                browserSection={initialBrowserSection}
                category={categoryId}
                query={query}
                providerState={providerState}
                openSetting={openSetting}
                settings={settings}
                dataDir={dataDir}
                onChange={onChange}
                onChooseDataDirectory={onChooseDataDirectory}
              />
            )) : <EmptySettingsSearch query={query} />
          ) : (
            <SettingsCategory
              browserSection={initialBrowserSection}
              category={category}
              providerState={providerState}
              openSetting={openSetting}
              settings={settings}
              dataDir={dataDir}
              onChange={onChange}
              onChooseDataDirectory={onChooseDataDirectory}
            />
          )}
          </SettingsGroupsProvider>
        </div>
      </div>
    </section>
  );
}

function SettingsCategory({ browserSection = "", category, dataDir, onChange, onChooseDataDirectory, openSetting, providerState, query = "", settings }) {
  const heading = CATEGORIES.find((item) => item.id === category)?.label ?? "Settings";
  const rows = categoryRows(category, settings, onChange, providerState, {
    browserSection,
    dataDir,
    onChooseDataDirectory,
    openSetting,
  });
  const groups = category === "assistant" ? remSettingsGroups(settings, providerState) : [];
  const groupTitles = new Map(groups.map((group) => [group.id, group.title]));
  const normalizedQuery = query.trim().toLowerCase();
  // A group's title finds its rows too, so searching "Advanced" shows what's in it.
  const visibleRows = normalizedQuery
    ? rows.filter((row) => `${row.searchText} ${groupTitles.get(row.group) ?? ""}`.toLowerCase().includes(normalizedQuery))
    : rows;
  if (!visibleRows.length) return null;
  return (
    <section className={query ? "mb-7" : ""}>
      <h2 className="mb-1 text-sm font-semibold">{heading}</h2>
      {groups.length ? (
        <div className="settings-groups">
          {rowsByGroup(visibleRows, groups).map(({ group, rows: inGroup }) => (group ? (
            <SettingsGroup key={group.id} id={group.id} title={group.title} summary={group.summary} sectionId={`settings-rem-${group.id}`}>
              <div className="divide-y divide-line">{inGroup.map((row) => row.element)}</div>
            </SettingsGroup>
          ) : inGroup.map((row) => row.element)))}
        </div>
      ) : (
        <div className="divide-y divide-line">
          {visibleRows.map((row) => row.element)}
        </div>
      )}
    </section>
  );
}

function categoryRows(category, settings, onChange, providerState, appControls) {
  const row = (key, label, description, element, options = {}) => ({
    element: <SettingRow key={key} rowKey={key} label={label} description={description} stacked={options.stacked}>{element}</SettingRow>,
    searchText: `${label} ${description}`,
  });
  if (category === "providers") return [{ searchText: providerSearchText(providerState.capabilities), element: <ProviderSettings key="providers" providerState={providerState} remAccounts={settings.assistant.providerAccounts} onOpenSetting={appControls.openSetting} /> }];
  if (category === "computers") return [{
    searchText: `Computers ${categoryKeywords("computers")}`,
    element: <ComputersSettings key="computers" maxWorkers={settings.assistant.maxWorkers} onMaxWorkers={(value) => onChange("assistant.maxWorkers", value)} />,
  }];
  if (category === "usage") return [{ searchText: "Usage tokens allowance limits remaining quotas credits billing spend accounts providers history refresh alerts notifications", element: <UsageDashboard key="usage" /> }];
  if (category === "developer") return [
    { searchText: "Developer diagnostics application log logs logging errors warnings debug info filter connection data folder app data storage version backend restart tools", element: <DeveloperSettings key="developer" /> },
    {
      searchText: `Feature Preview experimental preview try turn on enable ${FEATURE_PREVIEWS.map((feature) => feature.label).join(" ")}`,
      element: <FeaturePreviewSettings key="feature-preview" settings={settings} onChange={onChange} />,
    },
  ];
  if (category === "memory") return [{ searchText: "Rem memory conversation archive folder purge retention delete permanently Git Second Brain knowledge notes reports HTML Markdown theme gallery generation provider model effort screenshot", element: <RemMemorySettings audioInputDeviceId={settings.devices.audioInputId} key="memory" value={settings.memory} onChange={onChange} providerState={providerState} /> }];
  if (category === "general") return [
    row("dataDir", "Data folder", "Stores global Raticode state, run artifacts, and registries.", (
      <PathControl value={appControls.dataDir} onChoose={appControls.onChooseDataDirectory} />
    )),
    row("initialActivity", "Initial sidebar", "Shown on first launch or when the last sidebar cannot be restored.", (
      <SelectControl value={resolvePluginActivity(settings.plugins, settings.general.initialActivity)} onChange={(value) => onChange("general.initialActivity", value)} options={enabledPlugins(settings.plugins).filter((plugin) => INITIAL_ACTIVITY_IDS.includes(plugin.id)).map((plugin) => [plugin.id, plugin.label])} />
    )),
    row("autosave", "Autosave files", "Save file edits after a short delay.", (
      <SwitchControl checked={settings.general.autosave} onChange={(value) => onChange("general.autosave", value)} />
    )),
    row("updates", "Check for updates", "Look for a new release on startup and every 10 minutes, and remind you once a day when you aren't on the newest version.", (
      <SwitchControl checked={settings.general.checkForUpdates} onChange={(value) => onChange("general.checkForUpdates", value)} />
    )),
    row("backgroundNotices", "Notify me when Raticode is in the background", "Show a desktop notification when a thread's turn ends, Rem replies, Rem waits on your approval in a tab or a Rem task finishes. It names the thread or tab, not what was said; click it to open that place.", (
      <SwitchControl label="Notify me when Raticode is in the background" checked={settings.general.backgroundNotices} onChange={(value) => onChange("general.backgroundNotices", value)} />
    )),
    row("appIconBadge", "Show what needs you on the app icon", "Put the number of things that need you, as Rem's side pane counts them, on Raticode's dock or taskbar icon. Rem's button in the sidebar shows it either way.", (
      <SwitchControl label="Show what needs you on the app icon" checked={settings.general.appIconBadge} onChange={(value) => onChange("general.appIconBadge", value)} />
    )),
    row("archivedThreadRetention", "Delete archived threads", "Permanently delete archived Rem threads with no activity for this long. A configured conversation archive keeps a copy.", (
      <SelectControl value={settings.general.archivedThreadRetention} onChange={(value) => onChange("general.archivedThreadRetention", value)} options={ARCHIVE_RETENTION_OPTIONS} />
    )),
  ];
  if (category === "appearance") return [
    row("theme", "Color theme", "Follow the operating system or keep a fixed theme.", (
      <SelectControl value={settings.appearance.theme} onChange={(value) => onChange("appearance.theme", value)} options={[["system", "System"], ["light", "Light"], ["dark", "Dark"]]} />
    )),
    row("motion", "Reduced motion", "Control smooth scrolling and nonessential interface movement.", (
      <SelectControl value={settings.appearance.reducedMotion} onChange={(value) => onChange("appearance.reducedMotion", value)} options={[["system", "System"], ["on", "On"], ["off", "Off"]]} />
    )),
  ];
  if (category === "devices") return [
    row("microphone", "Microphone", "Choose the input used for local transcription and check its signal level.", (
      <MicrophoneControl
        value={settings.devices.audioInputId}
        onChange={(value) => onChange("devices.audioInputId", value)}
      />
    )),
    row("dictationMode", "Dictation", "How the mic button and the dictation shortcut listen. Either way, stopping goes straight on to your words, tidied when Tidy voice messages is on.", (
      <SelectControl value={settings.devices.dictationMode} onChange={(value) => onChange("devices.dictationMode", value)} options={DICTATION_MODES} />
    )),
    row("dictationAutoSend", "Send after dictation", "For hands-free use: sends the message as soon as your words are ready. When off, they wait in the message box for you to edit and send. Words that couldn't be tidied always wait.", (
      <SwitchControl label="Send after dictation" checked={settings.devices.dictationAutoSend} onChange={(value) => onChange("devices.dictationAutoSend", value)} />
    )),
    {
      searchText: "Dictate to Rem from any app global system-wide shortcut hotkey background minimized unfocused voice assistant listen Wayland portal",
      element: <DictateAnywhereSettings key="dictate-anywhere" enabled={settings.devices.dictateAnywhere} binding={settingBinding(settings, "voice.dictateAnywhere")} onChange={onChange} />,
    },
    {
      searchText: "Show Rem your screen screenshot screen capture window focused ask about my screen share display privacy Wayland portal macOS screen recording",
      element: <ScreenContextSettings key="screen-context" enabled={settings.devices.screenContext} anywhere={settings.devices.dictateAnywhere} binding={settingBinding(settings, "voice.askAboutScreen")} onChange={onChange} />,
    },
    {
      searchText: "Workflow shortcuts global system-wide hotkey run workflow from any app keyboard key clipboard Run sheet",
      element: <WorkflowShortcutsSettings key="workflow-shortcuts" settings={settings} />,
    },
    row("speech", "Speech recognition", "Turns dictation into text on this computer, using the speech recognizer built into the operating system where there is one.", (
      <SpeechEngineSettings />
    ), { stacked: true }),
    {
      searchText: "Devices paired devices phone mobile desktop pairing QR trust revoke",
      element: <PairedDevices key="paired-devices" />,
    },
  ];
  if (category === "editor") return [
    row("fontSize", "Font size", "Text size in Rattish and regular code editors.", <NumberControl value={settings.editor.fontSize} min={10} max={24} suffix="px" onCommit={(value) => onChange("editor.fontSize", value)} />),
    row("lineHeight", "Line height", "Vertical spacing between editor lines.", <NumberControl value={settings.editor.lineHeight} min={14} max={40} suffix="px" onCommit={(value) => onChange("editor.lineHeight", value)} />),
    row("tabSize", "Tab size", "Spaces inserted for one indentation level.", <NumberControl value={settings.editor.tabSize} min={1} max={8} onCommit={(value) => onChange("editor.tabSize", value)} />),
    row("wordWrap", "Word wrap", "Wrap long lines instead of scrolling horizontally.", <SwitchControl checked={settings.editor.wordWrap} onChange={(value) => onChange("editor.wordWrap", value)} />),
    row("minimap", "Minimap", "Show the document overview at the right edge of the editor.", <SwitchControl checked={settings.editor.minimap} onChange={(value) => onChange("editor.minimap", value)} />),
    row("autosave", "Autosave delay", "Wait after the last edit before writing the file.", <NumberControl value={settings.editor.autosaveDelay} min={250} max={10000} step={250} suffix="ms" onCommit={(value) => onChange("editor.autosaveDelay", value)} />),
    row("markdown", "Markdown files", "Choose the mode used when a Markdown file opens.", <SelectControl value={settings.editor.markdownDefault} onChange={(value) => onChange("editor.markdownDefault", value)} options={[["preview", "Preview"], ["edit", "Edit"]]} />),
    row("html", "HTML files", "Choose the mode used when a local HTML file opens.", <SelectControl value={settings.editor.htmlDefault} onChange={(value) => onChange("editor.htmlDefault", value)} options={[["preview", "Browse"], ["edit", "Edit"]]} />),
  ];
  if (category === "browser") return [
    row("engine", "Default browser for new tabs", "The Browser plugin keeps tabs from every browser in one tab bar, and each tab stays in the browser it opened in. New tab opens here; the arrow beside it picks another browser for one tab. Raticode (chromium) is Raticode's own browser. Raticode (gecko) puts real Firefox, with its own tabs, settings and extensions, directly inside one tab on Linux. Firefox, Chrome and Edge run without a window in their own profile, separate from your everyday Firefox, Chrome or Edge; Raticode shows their pages in tabs and passes your clicks and typing through. Rem's tabs and pages sent from your phone use this browser, or Raticode (chromium) when it is Raticode (gecko). Local files and previews always use Raticode (chromium).", <WebBrowserControl value={settings.browser.engine} onChange={(value) => onChange("browser.engine", value)} />),
    row("defaultBrowser", "Default web browser", "Lets links and web pages you open in other apps open in Raticode. The system makes the change: Windows and macOS only allow it in their own settings, and on Linux Raticode asks you first. Raticode never changes it by itself.", <DefaultBrowserSettings />, { stacked: true }),
    row("externalEngine", "Links from other apps open in", "When Raticode is the default browser. Raticode (gecko) is one Firefox window inside one Raticode tab, so each link becomes a new Firefox tab there; where Raticode (gecko) can't run, links open in Raticode (chromium) and Raticode says so. Web-page files always open in Raticode's file preview, and Rem isn't told about them.", <SelectControl label="Links from other apps open in" value={settings.browser.externalEngine} onChange={(value) => onChange("browser.externalEngine", value)} options={EXTERNAL_ENGINE_OPTIONS} />),
    row("engineSettings", "Settings for each browser", "Profiles and importing for Raticode (gecko), whose own tabs, settings, bookmarks and extensions are inside its tab; settings, extensions, sign-in and importing for Raticode's Firefox, Chrome and Microsoft Edge. Your everyday Firefox, Chrome and Edge are not changed. Tabs can run in any of them, whatever the default.", <BrowserEngineSections defaultEngine={settings.browser.engine} requested={appControls.browserSection} />, { stacked: true }),
    row("homepage", "Home page", "Address loaded when you open a new integrated browser tab.", <TextControl value={settings.browser.homepage} placeholder={DEFAULT_APP_SETTINGS.browser.homepage} onCommit={(value) => onChange("browser.homepage", value)} />),
    row("search", "Search URL", "Use {query} where the encoded search terms belong.", <TextControl value={settings.browser.searchUrl} placeholder="https://www.google.com/search?q={query}" onCommit={(value) => onChange("browser.searchUrl", value)} />),
    row("agentBrowser", "Rem's browser", "Where Rem opens pages when its Browser tool is on. Raticode tabs open in the background, so you keep your place, and several tasks can work side by side, using the default browser chosen above. External browsers use Playwright and need Node.js.", <SelectControl value={settings.browser.agentBrowser} onChange={(value) => onChange("browser.agentBrowser", value)} options={[["raticode", "Raticode browser tabs"], ["external", "External browser window"], ["external-headless", "External browser, hidden"]]} />),
    row("remSignInSites", "Sites where Rem uses your sign-ins", "Rem browses in its own profile and is signed out everywhere. List sites, such as github.com, whose sign-ins Rem may use. Rem asks before clicking submit or Send-style buttons or running scripts on them, and on the parent domain whose sign-in they share.", <TextControl value={settings.browser.remSignInSites.join(", ")} placeholder="None" onCommit={(value) => onChange("browser.remSignInSites", value)} />),
    row("remAllowedSites", "Sites Rem may open", "Leave empty to let Rem open any site. Subdomains are included.", <TextControl value={settings.browser.remAllowedSites.join(", ")} placeholder="Any site" onCommit={(value) => onChange("browser.remAllowedSites", value)} />),
    row("remBlockedSites", "Sites Rem may not open", "Always blocked, even when listed above.", <TextControl value={settings.browser.remBlockedSites.join(", ")} placeholder="None" onCommit={(value) => onChange("browser.remBlockedSites", value)} />),
    row("remConfirm", "Approve Rem's browser actions", "Whether Rem must ask before it clicks a form's submit button or buttons such as Send or Delete, uploads files or runs page scripts. Pressing Enter or other keys never asks. Full access lets Rem act without approval prompts.", <SelectControl value={settings.browser.remConfirm} onChange={(value) => onChange("browser.remConfirm", value)} options={[["signed-in", "Ask on signed-in and shared tabs"], ["always", "Ask on every site"], ["never", "Full access, never ask"]]} />),
    row("remEvaluate", "Let Rem run page scripts", "Allows browser_evaluate. Turn off to limit Rem to reading, clicking and typing.", <SwitchControl checked={settings.browser.remEvaluate} onChange={(value) => onChange("browser.remEvaluate", value)} />),
    row("remDownloads", "Downloads started by Rem", "Blocked downloads are reported to Rem instead of saved.", <SelectControl value={settings.browser.remDownloads} onChange={(value) => onChange("browser.remDownloads", value)} options={[["block", "Block"], ["allow", "Save to Downloads"]]} />),
    row("askWhereToSave", "Ask where to save each download", "Otherwise files go to your Downloads folder. Files that can run code always wait for you to keep them.", <SwitchControl checked={settings.browser.askWhereToSave} onChange={(value) => onChange("browser.askWhereToSave", value)} />),
    row("discardAfterMinutes", "Free memory from background tabs", "Tabs you have not viewed for this long pause and reload when you return. Tabs playing audio or controlled by Rem stay open. 0 keeps every tab loaded.", <NumberControl value={settings.browser.discardAfterMinutes} min={0} max={1440} step={5} suffix="min" onCommit={(value) => onChange("browser.discardAfterMinutes", value)} />),
  ];
  if (category === "terminal") return [
    row("shell", "Shell", "Use your account's login shell, or select bash or zsh for new terminals. Windows uses PowerShell.", <SelectControl value={settings.terminal.shell} onChange={value => onChange("terminal.shell", value)} options={[["system", "System login shell"], ["bash", "bash"], ["zsh", "zsh"]]} />),
    row("fontSize", "Font size", "Text size in new and open terminal sessions.", <NumberControl value={settings.terminal.fontSize} min={8} max={28} step={0.5} suffix="px" onCommit={(value) => onChange("terminal.fontSize", value)} />),
    row("lineHeight", "Line height", "Vertical spacing in terminal sessions.", <NumberControl value={settings.terminal.lineHeight} min={1} max={2} step={0.05} onCommit={(value) => onChange("terminal.lineHeight", value)} />),
    row("cursor", "Blinking cursor", "Animate the terminal cursor while it is ready for input.", <SwitchControl checked={settings.terminal.cursorBlink} onChange={(value) => onChange("terminal.cursorBlink", value)} />),
    row("scrollback", "Scrollback lines", "Maximum number of terminal lines retained in memory.", <NumberControl value={settings.terminal.scrollback} min={100} max={100000} step={100} onCommit={(value) => onChange("terminal.scrollback", value)} />),
  ];
  if (category === "assistant") return assistantRows(settings, onChange, row, providerState, appControls);
  if (category === "layout") return layoutRows(settings, onChange, row);
  if (category === "plugins") return [
    row("pluginLock", "Lock plugin order", "Keep plugins in place so they cannot be dragged in the sidebar or here.", (
      <SwitchControl checked={settings.plugins.locked} onChange={(value) => onChange("plugins.locked", value)} />
    )),
    {
      searchText: `Plugins sidebar order drag reorder show hide enable disable ${listedPlugins(settings.plugins).map((plugin) => plugin.label).join(" ")}`,
      element: <PluginSettings key="plugin-list" value={settings.plugins} onChange={onChange} />,
    },
  ];
  if (category === "keybindings") return keybindingRows(settings, onChange);
  return [];
}

// Settings > Rem > account: one picker per provider that supports accounts.
function ProviderAccountSelects({ value, onChange }) {
  const [overview, setOverview] = useState(null);
  useEffect(() => {
    let live = true;
    fetch(apiUrl("/provider/accounts")).then((response) => response.json()).then((payload) => {
      if (live) setOverview({ providers: payload.providers ?? [], accounts: payload.accounts ?? [] });
    }).catch(() => { if (live) setOverview({ providers: [], accounts: [] }); });
    return () => { live = false; };
  }, []);
  const chosen = value && typeof value === "object" ? value : {};
  if (!overview) return <SelectControl disabled value="" onChange={() => {}} options={[["", "Default sign-in"]]} />;
  return <div className="space-y-2">
    {overview.providers.map((provider) => {
      const current = chosen[provider.id] || "";
      const options = [["", "Default sign-in"], ["auto", "Choose by usage"],
        ...overview.accounts.filter((account) => account.provider === provider.id)
          .map((account) => [account.name, `${account.label}${account.needs_sign_in ? " (needs sign-in)" : ""}`])];
      if (current && !options.some(([id]) => id === current)) options.push([current, `${current} (removed)`]);
      return <div key={provider.id} className="space-y-1 text-xs text-muted" data-provider-account={provider.id}>
        <span aria-hidden="true">{provider.label} account</span>
        <SelectControl label={`${provider.label} account`} value={current} onChange={(next) => onChange({ ...chosen, [provider.id]: next })} options={options} />
      </div>;
    })}
  </div>;
}

function assistantRows(settings, onChange, row, providerState, appControls) {
  const { capabilities, loading } = providerState;
  const availableProviders = capabilities.filter(providerUsable);
  const providerOptions = availableProviders.map((item) => [item.id, item.displayName ?? item.id]);
  // A saved app that can't run here stays chosen, labeled with why, so the select never
  // shows a different app than the one Rem really uses.
  const withSaved = (id) => (!id || providerOptions.some(([option]) => option === id) ? providerOptions : [
    ...providerOptions,
    [id, savedProviderLabel(capabilities, id)],
  ]);
  const savedProvider = settings.assistant.provider;
  const providerIssue = providerProblem(capabilities, savedProvider);
  const provider = availableProviders.find((item) => item.id === savedProvider)
    ?? (savedProvider ? capabilities.find((item) => item.id === savedProvider) : availableProviders[0]);
  const models = provider?.models ?? [];
  const model = models.find((item) => item.id === settings.assistant.model)
    ?? models.find((item) => item.id === provider?.defaultModel)
    ?? models[0];
  const savedChatProvider = settings.assistant.chatProvider;
  const chatProviderIssue = providerProblem(capabilities, savedChatProvider);
  const chatProvider = availableProviders.find((item) => item.id === savedChatProvider);
  // An app that isn't installed is listed under Not installed; a turned-off one has its own row.
  const openProviders = (id, problem) => appControls.openSetting?.({ category: "providers", selectors: [
    problem?.kind === "missing" ? '[data-provider-group="missing"] button' : `[data-provider="${id}"] button`,
    '[data-provider-part="coding-apps"]',
  ] });
  const chatModels = chatProvider?.models ?? [];
  const chatModel = chatModels.find((item) => item.id === settings.assistant.chatModel)
    ?? chatModels.find((item) => item.id === chatProvider?.defaultModel)
    ?? chatModels[0];
  const inGroup = (group, item) => ({ ...item, group });
  return [
    { searchText: "Rems add a Rem name picture default Rem several Rems", element: <RemsSettings key="rems" providerState={providerState} /> },
    { searchText: REM_SETTINGS_PANE_SEARCH, element: <RemSettingsPointer key="rem-settings-pane" /> },
    inGroup("models", row("provider", "Default provider", "Used for new tasks and threads, and for Rem’s chat unless it has its own provider below.", (
      <div className="space-y-1">
        <SelectControl label="Default provider" disabled={loading || !availableProviders.length} value={savedProvider || provider?.id || ""} onChange={(value) => onChange("assistant.provider", value)} options={withSaved(savedProvider)} />
        <ProviderProblemNote problem={providerIssue?.kind === "sign_in" ? null : providerIssue} onOpen={() => openProviders(savedProvider, providerIssue)} />
      </div>
    ))),
    inGroup("models", row("model", "Default model", "Used for new tasks and threads. Automatic follows the app’s Default model in Settings › Providers. Existing task and thread selections stay unchanged.", (
      <RemModelSelect provider={provider} value={settings.assistant.model} onChange={(value) => onChange("assistant.model", value)} />
    ))),
    inGroup("models", row("effort", "Default reasoning effort", "Reasoning level for new tasks and threads.", (
      <SelectControl disabled={!model?.efforts?.length} value={settings.assistant.effort || model?.defaultEffort || ""} onChange={(value) => onChange("assistant.effort", value)} options={(model?.efforts ?? []).map((item) => [item.id, item.displayName ?? item.id])} />
    ))),
    inGroup("models", row("chatProvider", "Rem chat provider", "Who writes Rem’s replies in its chat. A faster model or lower effort here makes chat quicker, while tasks and threads keep the defaults above.", (
      <div className="space-y-1">
        <SelectControl
          label="Rem chat provider"
          disabled={loading || !availableProviders.length}
          value={savedChatProvider || ""}
          onChange={(value) => { onChange("assistant.chatProvider", value); onChange("assistant.chatModel", ""); onChange("assistant.chatEffort", ""); }}
          options={[["", "Same as tasks and threads"], ...withSaved(savedChatProvider)]}
        />
        <ProviderProblemNote problem={chatProviderIssue?.kind === "sign_in" ? null : chatProviderIssue} onOpen={() => openProviders(savedChatProvider, chatProviderIssue)} />
      </div>
    ))),
    ...(chatProvider ? [
      inGroup("models", row("chatModel", "Rem chat model", "Model for Rem’s chat replies.", (
        <RemModelSelect provider={chatProvider} value={settings.assistant.chatModel} onChange={(value) => { onChange("assistant.chatModel", value); onChange("assistant.chatEffort", ""); }} />
      ))),
      inGroup("models", row("chatEffort", "Rem chat reasoning effort", "Low or medium keeps chat replies quick.", (
        <SelectControl disabled={!chatModel?.efforts?.length} value={settings.assistant.chatEffort || chatModel?.defaultEffort || ""} onChange={(value) => onChange("assistant.chatEffort", value)} options={(chatModel?.efforts ?? []).map((item) => [item.id, item.displayName ?? item.id])} />
      ))),
    ] : []),
    inGroup("models", row("providerAccounts", "Accounts", "Which account each provider’s threads, tasks and Rem’s replies use, such as your Claude Code or Codex account. Choose by usage picks the signed-in account with the most room left when a thread or task starts, and keeps it there. Add accounts in Settings › Providers.", (
      <ProviderAccountSelects value={settings.assistant.providerAccounts} onChange={(value) => onChange("assistant.providerAccounts", value)} />
    ), { stacked: true })),
    inGroup("chat", row("defaultScope", "Default scope", "Start threads in the current directory or let Rem choose from open projects.", <SelectControl value={settings.assistant.defaultScope} onChange={(value) => onChange("assistant.defaultScope", value)} options={DEFAULT_SCOPE_OPTIONS} />)),
    inGroup("chat", row("resources", "Rem resources", "Defaults copied into new threads. Each thread can change its own selection.", <RemResources value={settings.assistant.resources} memory={settings.memory} onChange={(value) => onChange("assistant.resources", value)} />, { stacked: true })),
    inGroup("chat", row("autoHideThoughts", "Auto-hide thoughts", "Collapse thoughts when Rem replies. You can reopen them at any time.", <SwitchControl checked={settings.assistant.autoHideThoughts} onChange={(value) => onChange("assistant.autoHideThoughts", value)} />)),
    inGroup("chat", row("avatar", "Show Rem avatar", "Show Rem on the welcome screen of Rem’s home.", <SwitchControl checked={settings.assistant.avatarEnabled} onChange={(value) => onChange("assistant.avatarEnabled", value)} />)),
    inGroup("chat", row("avatarAnimation", "Animate Rem", "Greet you when Rem’s home opens, then blink while seated. Respects reduced motion.", <SwitchControl checked={settings.assistant.avatarAnimated} onChange={(value) => onChange("assistant.avatarAnimated", value)} />)),
    inGroup("chat", { searchText: "Tidy voice messages dictation transcription speech punctuation model provider", element: <VoiceTidySettings key="voice-tidy" capabilities={capabilities} defaultProvider={provider?.id ?? settings.assistant.provider} /> }),
    inGroup("commits", { searchText: "Rem commit messages provider model auto commit changes template format remove co-authored-by co-author coauthor trailer attribution", element: <CommitMessageSettings key="commit-messages" capabilities={capabilities} /> }),
    inGroup("commits", { searchText: "Landing land branch dev main release merge fast-forward automatic worktree feature branch integration leave on branch", element: <LandingSettings key="landing" /> }),
    inGroup("commits", row("screenshotReview", "Check UI changes from screenshots", "Develop and maintain work that changes what a user sees is checked from headless screenshots. Screens that look wrong send the work back, and an accepted change keeps its final screenshot as evidence.", <ScreenshotReviewSwitch />)),
    inGroup("advanced", row("commandSlots", "Queue tests and builds", "Tests, builds and browser test runs from all Rem tasks and threads wait for a free slot, so many agents can work at once without overloading this computer. On Linux, agents also get less CPU than your own apps when both are busy.", <SwitchControl checked={settings.assistant.commandSlotsEnabled} onChange={(value) => onChange("assistant.commandSlotsEnabled", value)} />)),
    ...(settings.assistant.commandSlotsEnabled ? [
      inGroup("advanced", row("testSlots", "Test runs at once", "0 picks a number from this computer's cores.", <NumberControl value={settings.assistant.testSlots} min={0} max={16} onCommit={(value) => onChange("assistant.testSlots", Math.round(value))} />)),
      inGroup("advanced", row("buildSlots", "Builds at once", "0 picks a number from this computer's cores.", <NumberControl value={settings.assistant.buildSlots} min={0} max={16} onCommit={(value) => onChange("assistant.buildSlots", Math.round(value))} />)),
      inGroup("advanced", row("browserSlots", "Browser test runs at once", "0 runs one at a time.", <NumberControl value={settings.assistant.browserSlots} min={0} max={16} onCommit={(value) => onChange("assistant.browserSlots", Math.round(value))} />)),
    ] : []),
    inGroup("advanced", { searchText: WORKER_LIMIT_SEARCH, element: <WorkerLimitPointer key="workerLimit" onOpen={appControls.openSetting} /> }),
  ];
}

const DEFAULT_SCOPE_OPTIONS = [["current-directory", "Current directory"], ["global", "Global"]];

// Settings › Rem's folding groups for plain rows, each with the line its folded header
// shows: the current models, or what the group holds.
function remSettingsGroups(settings, providerState) {
  const { capabilities = [] } = providerState;
  const assistant = settings.assistant;
  const appName = (id) => (id ? providerName(capabilities, id) : capabilities.find(providerUsable)?.displayName ?? "");
  const app = appName(assistant.provider);
  const models = [app, assistant.model ? modelName(capabilities, assistant.provider, assistant.model) : app && "Automatic model"].filter(Boolean);
  if (assistant.chatProvider) models.push(`Chat: ${appName(assistant.chatProvider)}`);
  const scope = DEFAULT_SCOPE_OPTIONS.find(([id]) => id === assistant.defaultScope)?.[1];
  const summaries = {
    models: models.join(" · ") || "Providers, models and accounts for tasks, threads and Rem’s chat",
    chat: [scope && `Default scope: ${scope}`, "thread tools, Rem’s look, voice tidying"].filter(Boolean).join(" · "),
    commits: "Who writes commit messages, screenshot review of UI changes, and where finished work lands",
    advanced: `Queue tests and builds: ${assistant.commandSlotsEnabled ? "On" : "Off"} · worker limit`,
  };
  return REM_SETTINGS_GROUPS.map((group) => ({ ...group, summary: summaries[group.id] }));
}

function modelName(capabilities, providerId, modelId) {
  const provider = capabilities.find((item) => item.id === providerId);
  return provider?.models?.find((item) => item.id === modelId)?.displayName ?? modelId;
}

function layoutRows(settings, onChange, row) {
  const layout = settings.layout;
  const change = (key) => (value) => onChange(`layout.${key}`, value);
  return [
    row("arrangement", "Arrangement", "Choose where the project files and Rem sit around the editor. Applies right away.", (
      <LayoutPresetPicker layout={layout} onChange={onChange} />
    ), { stacked: true }),
    row("projectPaneSide", "Project pane side", "Dock the activity bar and file explorer to the left or right edge of the window.", (
      <SelectControl label="Project pane side" value={layout.projectPaneSide} onChange={change("projectPaneSide")} options={PANE_SIDE_OPTIONS} />
    )),
    row("assistantPaneSide", "Rem pane side", "Dock Rem's chat to the left or right of the editor. On the same side as the project pane, Rem sits between it and the editor.", (
      <SelectControl label="Rem pane side" value={layout.assistantPaneSide} onChange={change("assistantPaneSide")} options={PANE_SIDE_OPTIONS} />
    )),
    row("assistantPaneContent", "Rem pane shows", "Show your threads, or Rem's own chat and tasks. With Rem here, opening the Rem plugin moves its chat into the editor area and puts your threads back in this pane.", (
      <SelectControl label="Rem pane shows" value={layout.assistantPaneContent} onChange={change("assistantPaneContent")} options={ASSISTANT_PANE_CONTENT_OPTIONS} />
    )),
    row("terminalLocation", "Terminal location", "Open terminals in the bottom panel, or in one editor tab you can split and drag beside your files. Switching closes open terminals.", (
      <SelectControl label="Terminal location" value={layout.terminalLocation} onChange={change("terminalLocation")} options={TERMINAL_LOCATION_OPTIONS} />
    )),
    row("projectPaneAtStartup", "Show project pane at startup", "When off, Raticode starts with only the activity bar. Toggle the pane from the View menu or the keyboard.", (
      <SwitchControl label="Show project pane at startup" checked={layout.projectPaneAtStartup} onChange={change("projectPaneAtStartup")} />
    )),
    row("assistantPaneAtStartup", "Show Rem at startup", "When off, Rem stays hidden until you open it, giving the editor more room.", (
      <SwitchControl label="Show Rem at startup" checked={layout.assistantPaneAtStartup} onChange={change("assistantPaneAtStartup")} />
    )),
    row("bottomPanelAtStartup", "Open at startup", "Expand the bottom panel on this view when Raticode starts. A terminal in an editor tab opens there instead.", (
      <SelectControl label="Open at startup" value={layout.bottomPanelAtStartup} onChange={change("bottomPanelAtStartup")} options={BOTTOM_PANEL_STARTUP_OPTIONS} />
    )),
    row("compactWidth", "Compact window width", "Windows narrower than this show one side pane at a time, over the main view. 0 always shows both.", (
      <NumberControl value={layout.compactWidth} min={0} max={2000} step={50} suffix="px" onCommit={change("compactWidth")} />
    )),
    row("workflowPane", "Project pane width", "Default and current width of the project pane.", <NumberControl value={layout.workflowPaneWidth} min={240} max={420} suffix="px" onCommit={change("workflowPaneWidth")} />),
    row("assistantPane", "Rem pane width", "Default and current width of Rem's chat pane.", <NumberControl value={layout.assistantPaneWidth} min={300} max={520} suffix="px" onCommit={change("assistantPaneWidth")} />),
    row("bottomPanel", "Bottom panel height", "Height used for Problems, Run Timeline, Runs, and Terminal.", <NumberControl value={layout.bottomPanelHeight} min={140} max={480} suffix="px" onCommit={change("bottomPanelHeight")} />),
    row("inspector", "Graph inspector width", "Width of the node and workflow inspector.", <NumberControl value={layout.graphInspectorWidth} min={280} max={520} suffix="px" onCommit={change("graphInspectorWidth")} />),
    row("resetLayout", "Reset layout", "Restore every layout setting on this page to its default.", (
      <button
        className="flex h-8 w-full items-center justify-center gap-2 rounded-md border border-line bg-white text-xs text-ink transition hover:bg-slate-50"
        type="button"
        onClick={() => Object.keys(DEFAULT_APP_SETTINGS.layout).forEach((key) => onChange(`layout.${key}`, DEFAULT_APP_SETTINGS.layout[key]))}
      >
        <RotateCcw aria-hidden="true" size={13} />
        Reset layout
      </button>
    )),
  ];
}

// Thumbnails draw each arrangement with the same rules the workspace uses.
function LayoutPresetPicker({ layout, onChange }) {
  const selected = activeLayoutPreset(layout);
  const choose = (preset) => {
    onChange("layout.projectPaneSide", preset.projectPaneSide);
    onChange("layout.assistantPaneSide", preset.assistantPaneSide);
  };
  const arrangement = useRovingChoice({
    keys: LAYOUT_PRESETS.map((preset) => preset.id),
    selected,
    onSelect: (id) => choose(LAYOUT_PRESETS.find((preset) => preset.id === id)),
  });
  return (
    <div role="radiogroup" aria-label="Arrangement" className="layout-presets">
      {LAYOUT_PRESETS.map((preset) => {
        const checked = preset.id === selected;
        return (
          <button
            key={preset.id}
            aria-checked={checked}
            className="layout-preset"
            role="radio"
            type="button"
            onClick={() => choose(preset)}
            {...arrangement(preset.id)}
          >
            <span aria-hidden="true" className="layout-preset-thumbnail">
              {workspacePaneOrder(preset).map((pane) => (
                <span key={pane} className={`layout-preset-pane layout-preset-pane--${pane}`} data-side={pane === "project" ? preset.projectPaneSide : undefined} />
              ))}
            </span>
            <span className="text-xs font-semibold text-ink">{preset.label}</span>
            <span className="text-[10px] leading-4 text-muted">{preset.description}</span>
          </button>
        );
      })}
    </div>
  );
}

function keybindingRows(settings, onChange) {
  return KEYBINDING_COMMANDS.map((command) => {
    const conflicts = keybindingConflictIds(settings, command.id)
      .map((commandId) => KEYBINDING_COMMANDS.find((item) => item.id === commandId)?.label)
      .filter(Boolean);
    return {
      element: (
        <SettingRow key={command.id} label={command.label} description={`${command.group} · ${scopeLabel(command.scope)}`}>
          <KeybindingControl
            binding={settings.keybindings[command.id]}
            command={command}
            conflict={conflicts.join(", ")}
            onChange={(binding) => onChange(`keybindings.${command.id}`, binding)}
          />
        </SettingRow>
      ),
      searchText: `${command.label} ${command.group} ${scopeLabel(command.scope)} ${formatKeybinding(settings.keybindings[command.id])}`,
    };
  });
}

// Stacked rows give list-like controls the full width beneath their label. The row's
// label and description name and describe a control that has no label of its own.
function SettingRow({ children, description, label, rowKey, stacked = false }) {
  const labelId = useId();
  const descriptionId = useId();
  const ids = useMemo(() => ({ labelId, descriptionId: description ? descriptionId : undefined }), [description, descriptionId, labelId]);
  const text = (
    <>
      <p id={labelId} className="text-xs font-semibold text-ink">{label}</p>
      {description ? <p id={descriptionId} className="mt-1 max-w-[54ch] text-[11px] leading-4 text-muted">{description}</p> : null}
    </>
  );
  const control = <SettingRowContext.Provider value={ids}>{children}</SettingRowContext.Provider>;
  if (stacked) return (
    <div className="py-3" data-setting-row={rowKey}>
      {text}
      <div className="mt-3 rounded-lg border border-line px-2 py-3">{control}</div>
    </div>
  );
  return (
    <div className="flex min-h-[66px] items-center gap-5 py-3" data-setting-row={rowKey}>
      <div className="min-w-0 flex-1">{text}</div>
      <div className="w-52 shrink-0">{control}</div>
    </div>
  );
}

// "Codex (not installed)" for a saved app the provider list can't offer; just the name while
// capabilities are still loading.
function savedProviderLabel(capabilities, id) {
  const problem = providerProblem(capabilities, id);
  const name = providerName(capabilities, id);
  return problem ? `${name} (${PROVIDER_PROBLEM_LABELS[problem.kind]})` : name;
}

// The warning under a Rem provider select when the saved app can't run here.
function ProviderProblemNote({ problem, onOpen }) {
  if (!problem) return null;
  const why = problem.kind === "off" ? "is turned off" : "isn't installed on this computer";
  return (
    <p className="text-[10px] leading-4 text-amber-700" data-provider-problem={problem.kind}>
      {problem.name} {why}, so Rem can’t use it. Choose another app or set it up in <button type="button" className="font-semibold text-brand underline-offset-2 hover:underline focus-visible:outline focus-visible:outline-2 focus-visible:outline-indigo-500" onClick={onOpen}>Settings › Providers</button>.
    </p>
  );
}

// The worker limit is per computer, so it lives on this computer's row in Settings > Computers.
// Each Rem's own settings live beside its chat in the Rem plugin, not here: one line that
// opens them, so a search for "self-work" or "max threads" still finds where they went.
function RemSettingsPointer() {
  return (
    <p className="py-3 text-[11px] text-muted" data-setting-row="remSettingsPane">
      Each Rem&rsquo;s self-work, projects, max threads, limits, allowance use and models are in <button type="button" className="font-medium text-brand underline-offset-2 hover:underline focus-visible:outline focus-visible:outline-2 focus-visible:outline-indigo-500" onClick={() => openSelfWorkSettings()}>its settings in the Rem plugin</button>: the gear at the top of Rem&rsquo;s chat. Objectives are in the Rem plugin&rsquo;s side pane.
    </p>
  );
}

function WorkerLimitPointer({ onOpen }) {
  const open = () => onOpen?.({ category: "computers", selectors: ['[data-setting-row="maxWorkers"] input', '[data-testid="computers-settings"]'] });
  return (
    <p className="py-3 text-[11px] text-muted" data-setting-row="workerLimit">
      How many workers run at once is the <button type="button" className="font-medium text-brand underline-offset-2 hover:underline focus-visible:outline focus-visible:outline-2 focus-visible:outline-indigo-500" onClick={open}>Worker limit in Settings › Computers</button>.
    </p>
  );
}

function PathControl({ onChoose, value }) {
  const name = useSettingRowName("");
  const valueId = useId();
  return (
    <button
      aria-describedby={name["aria-describedby"]}
      aria-labelledby={name["aria-labelledby"] ? `${name["aria-labelledby"]} ${valueId}` : undefined}
      className="flex h-8 w-full items-center gap-2 rounded-md border border-line bg-white px-2 text-left text-xs text-ink transition hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50"
      disabled={!onChoose}
      title={value || "Data folder"}
      type="button"
      onClick={onChoose}
    >
      <span id={valueId} className="min-w-0 flex-1 truncate text-muted">{value || "Desktop app only"}</span>
      <span className="shrink-0 font-semibold text-brand">Choose…</span>
    </button>
  );
}

// Settings for one browser at a time: the default one, or the one a tab's menu
// asked for. Tabs run in any browser, so every browser's settings stay reachable.
const ENGINE_SECTIONS = [["gecko", "Raticode (gecko)"], ["firefox", "Firefox"], ["chrome", "Chrome"], ["edge", "Edge"]];
const isEngineSection = (value) => ENGINE_SECTIONS.some(([id]) => id === value);

function BrowserEngineSections({ defaultEngine, requested = "" }) {
  const [section, setSection] = useState(() => [requested, defaultEngine].find(isEngineSection) || "");
  const defaultRef = useRef(defaultEngine);
  useEffect(() => {
    // Choosing a new default shows its settings, as before.
    if (defaultRef.current === defaultEngine) return;
    defaultRef.current = defaultEngine;
    if (isEngineSection(defaultEngine)) setSection(defaultEngine);
  }, [defaultEngine]);
  return (
    <div className="grid gap-3" data-testid="browser-engine-sections">
      <SelectControl label="Show settings for" value={section} onChange={setSection} options={[["", "Choose a browser"], ...ENGINE_SECTIONS]} />
      {section === "gecko" ? <GeckoSettings /> : null}
      {section === "firefox" ? <FirefoxSettings /> : null}
      {Object.hasOwn(CHROMIUM_BROWSERS, section) ? <ChromiumBrowserSettings key={section} browser={CHROMIUM_BROWSERS[section]} /> : null}
    </div>
  );
}

// The default browser for new tabs, with whether Raticode found it on this
// computer. The app itself tells Linux when Raticode (gecko) needs X11 mode.
function WebBrowserControl({ onChange, value }) {
  const [engines, setEngines] = useState(null);
  useEffect(() => {
    let cancelled = false;
    void Promise.resolve(window.goferBrowser?.engineStatus?.())
      .then((status) => { if (!cancelled) setEngines(status || {}); })
      .catch(() => { if (!cancelled) setEngines({}); });
    return () => { cancelled = true; };
  }, []);
  const [gecko, setGecko] = useState(null);
  useEffect(() => {
    let cancelled = false;
    void Promise.resolve(window.goferBrowser?.gecko?.("status"))
      .then((status) => { if (!cancelled) setGecko(status || null); })
      .catch(() => { if (!cancelled) setGecko(null); });
    return () => { cancelled = true; };
  }, [value]);
  const firefox = engines ? engines.firefox || { available: false } : null;
  const chrome = engines ? engines.chrome || { available: false } : null;
  const edge = engines ? engines.edge || { available: false } : null;
  let note = "";
  let missing = false;
  if (value === "gecko") {
    if (gecko) {
      note = gecko.problem || (gecko.executable ? `Raticode (gecko) runs the Firefox at ${gecko.executable}, inside Raticode's window.` : "Firefox was not found. Install Firefox to use Raticode (gecko).");
      missing = Boolean(gecko.problem) || !gecko.executable;
    }
  } else if (value === "edge" && edge) {
    note = edge.available ? `Microsoft Edge found at ${edge.executable}.` : "Microsoft Edge was not found. Install Edge to use it here.";
    missing = !edge.available;
  } else if (value === "chrome" && chrome) {
    note = chrome.available ? `Google Chrome found at ${chrome.executable}.` : "Google Chrome was not found. Install Chrome to use it here.";
    missing = !chrome.available;
  } else if (firefox) {
    note = firefox.available
      ? `Firefox found at ${firefox.executable}.${firefox.snap ? " Snap packages keep this profile in the snap's own folder." : ""}`
      : "Firefox was not found. Install Firefox to use it here.";
    missing = value === "firefox" && !firefox.available;
  }
  return (
    <div className="grid gap-1">
      <SelectControl label="Default browser for new tabs" value={value} onChange={onChange} options={WEB_BROWSER_OPTIONS} />
      {note ? <p role="status" className={`text-[11px] ${missing ? "text-amber-700" : "text-muted"}`}>{note}</p> : null}
    </div>
  );
}

// Rem's model menus. The empty first choice stores "" and runs the app's own Default
// model from Settings › Providers, so the menu names what really runs.
export function RemModelSelect({ label, onChange, provider, value = "" }) {
  const chosen = value === "cli-default" ? "" : value;
  const listed = menuModels(provider, chosen);
  const missing = chosen && !listed.some((item) => item.id === chosen);
  return <SelectControl
    disabled={!listed.length}
    label={label}
    value={chosen}
    onChange={onChange}
    options={[
      ["", `Automatic${provider?.defaultModel ? ` (${provider.defaultModel})` : ""}`],
      // Before the app's models load, a saved choice shows as it is.
      ...(missing ? [[chosen, listed.length ? `${chosen} (unavailable)` : chosen]] : []),
      ...listed.map((item) => [item.id, item.displayName ?? item.id]),
    ]}
  />;
}

function SelectControl({ disabled = false, label, onChange, options, value }) {
  const name = useSettingRowName(label);
  return (
    <select
      {...name}
      className="h-8 w-full rounded-md border border-line bg-white px-2 text-xs text-ink outline-none transition focus:border-brand disabled:cursor-not-allowed disabled:opacity-50"
      disabled={disabled}
      value={value}
      onChange={(event) => onChange(event.target.value)}
    >
      {options.map(([optionValue, label]) => <option key={optionValue} value={optionValue}>{label}</option>)}
    </select>
  );
}

function MicrophoneControl({ onChange, value }) {
  const [devices, setDevices] = useState([]);
  const [error, setError] = useState("");
  const [level, setLevel] = useState(0);
  const [testing, setTesting] = useState(false);
  const [noSound, setNoSound] = useState("");
  const testRef = useRef(null);

  const refreshDevices = useCallback(async () => {
    try {
      setDevices(await listAudioInputDevices());
    } catch (refreshError) {
      setError(deviceErrorMessage(refreshError));
    }
  }, []);

  const stopTest = useCallback(() => {
    const current = testRef.current;
    testRef.current = null;
    if (current) {
      window.clearInterval(current.interval);
      current.source.disconnect();
      current.stream.getTracks().forEach((track) => track.stop());
      void current.context.close();
    }
    setTesting(false);
    setLevel(0);
    setNoSound("");
  }, []);

  useEffect(() => {
    void refreshDevices();
    const mediaDevices = navigator.mediaDevices;
    const handleDeviceChange = () => { void refreshDevices(); };
    mediaDevices?.addEventListener?.("devicechange", handleDeviceChange);
    return () => {
      mediaDevices?.removeEventListener?.("devicechange", handleDeviceChange);
      const current = testRef.current;
      testRef.current = null;
      if (current) {
        window.clearInterval(current.interval);
        current.source.disconnect();
        current.stream.getTracks().forEach((track) => track.stop());
        void current.context.close();
      }
    };
  }, [refreshDevices]);

  useEffect(() => {
    if (testRef.current) stopTest();
  }, [stopTest, value]);

  async function startTest() {
    const AudioContextConstructor = window.AudioContext || window.webkitAudioContext;
    if (!navigator.mediaDevices?.getUserMedia || !AudioContextConstructor) {
      setError("Microphone testing is not available in this desktop build.");
      return;
    }
    setError("");
    let stream;
    let context;
    let source;
    try {
      stream = await navigator.mediaDevices.getUserMedia(audioInputConstraints(value));
      context = new AudioContextConstructor();
      await context.resume?.();
      source = context.createMediaStreamSource(stream);
      const analyser = context.createAnalyser();
      analyser.fftSize = 256;
      source.connect(analyser);
      const samples = new Uint8Array(analyser.fftSize);
      // Exact zeros mean a muted or switched-off microphone. The 8-bit level rounds a
      // quiet room to zero too, so that check reads the full-precision samples.
      const exact = typeof analyser.getFloatTimeDomainData === "function" ? new Float32Array(analyser.fftSize) : null;
      const watchSilence = createSilenceWatch();
      const noSoundMessage = silentInputMessage(stream.getAudioTracks?.()[0]?.label || "");
      const sampleLevel = () => {
        analyser.getByteTimeDomainData(samples);
        let energy = 0;
        for (const sample of samples) {
          const amplitude = (sample - 128) / 128;
          energy += amplitude * amplitude;
        }
        setLevel(Math.min(1, Math.sqrt(energy / samples.length) * 4));
        if (!exact) return;
        analyser.getFloatTimeDomainData(exact);
        const signal = watchSilence(exact.some((sample) => sample !== 0), 80);
        if (signal) setNoSound(signal === "silent" ? noSoundMessage : "");
      };
      const interval = window.setInterval(sampleLevel, 80);
      testRef.current = { context, interval, source, stream };
      sampleLevel();
      setTesting(true);
      await refreshDevices();
    } catch (startError) {
      source?.disconnect();
      stream?.getTracks().forEach((track) => track.stop());
      if (context) void context.close();
      setError(deviceErrorMessage(startError));
      stopTest();
    }
  }

  const options = [
    ["default", "System default"],
    ...devices.filter((device) => device.id !== "default").map((device) => [device.id, device.label]),
  ];
  if (value !== "default" && !devices.some((device) => device.id === value)) {
    options.push([value, "Unavailable microphone"]);
  }

  return (
    <div className="space-y-2">
      <select
        aria-label="Microphone input device"
        className="h-8 w-full rounded-md border border-line bg-white px-2 text-xs text-ink outline-none transition focus:border-brand"
        value={value}
        onChange={(event) => onChange(event.target.value)}
      >
        {options.map(([optionValue, label]) => (
          <option key={optionValue} value={optionValue}>{label}</option>
        ))}
      </select>
      <div className="flex items-center gap-2">
        <button
          aria-label={testing ? "Stop microphone test" : "Test microphone"}
          className={`h-7 shrink-0 rounded-md border px-2 text-[10px] font-semibold transition ${
            testing
              ? "border-red-200 bg-red-50 text-red-700 hover:bg-red-100"
              : "border-line bg-white text-ink hover:bg-slate-50"
          }`}
          type="button"
          onClick={testing ? stopTest : startTest}
        >
          {testing ? "Stop test" : "Test input"}
        </button>
        <div
          aria-label="Microphone input level"
          aria-valuemax={100}
          aria-valuemin={0}
          aria-valuenow={Math.round(level * 100)}
          className="h-1.5 min-w-0 flex-1 overflow-hidden rounded-full bg-slate-100"
          role="meter"
        >
          <span
            aria-hidden="true"
            className={`block h-full origin-left rounded-full transition-transform duration-75 ${
              level > 0.03 ? "bg-emerald-500" : "bg-slate-300"
            }`}
            style={{ transform: `scaleX(${Math.max(0.015, level)})` }}
          />
        </div>
      </div>
      {error ? <p className="text-[10px] leading-4 text-red-600" role="alert">{error}</p> : null}
      {testing ? (
        <p aria-live="polite" className={`text-[10px] leading-4 ${noSound && level <= 0.03 ? "text-amber-700 dark:text-amber-300" : "text-muted"}`}>
          {level > 0.03 ? "Input detected" : noSound || "Listening for input…"}
        </p>
      ) : null}
    </div>
  );
}

function deviceErrorMessage(error) {
  if (error?.name === "NotAllowedError" || error?.name === "SecurityError") {
    return "Microphone access was denied. Allow access in the operating system and try again.";
  }
  if (error?.name === "NotFoundError") return "No microphone is connected.";
  if (error?.name === "OverconstrainedError") {
    return "The selected microphone is unavailable. Choose another input.";
  }
  return error instanceof Error ? error.message : "The microphone could not be opened.";
}


// Every experimental feature has a switch here, and only here. Backend
// features need the desktop app, which restarts the backend to apply them.
function FeaturePreviewSettings({ onChange, settings }) {
  const bridge = globalThis.window?.goferDesktop?.features;
  const [backend, setBackend] = useState(null);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  useEffect(() => {
    if (bridge) void bridge.get().then(setBackend).catch((cause) => setError(cause.message));
  }, [bridge]);
  const features = FEATURE_PREVIEWS.filter((feature) => feature.plugin || bridge);
  const restarts = (feature) => Boolean(feature.backend && bridge);
  const enabled = (feature) => (!feature.plugin || pluginAvailable(settings.plugins, feature.plugin))
    && (!restarts(feature) || backend?.[feature.id] === true);

  async function change(feature, next) {
    setError("");
    const preview = feature.plugin ? withPluginPreview(settings.plugins, feature.plugin, next) : settings.plugins.preview;
    if (!restarts(feature)) { onChange("plugins.preview", preview); return; }
    // A restart reloads this window, so store the plugin choice first. Live
    // settings change only once the backend agrees.
    saveAppSettings({ ...settings, plugins: { ...settings.plugins, preview } });
    setBusy(feature.id);
    try {
      const result = await bridge.set(feature.id, next);
      setBackend(result.features);
      if (result.cancelled) saveAppSettings(settings);
      else onChange("plugins.preview", preview);
    } catch (cause) {
      saveAppSettings(settings);
      setError(cause.message);
    } finally { setBusy(""); }
  }

  return (
    <div className="py-3">
      <p className="text-xs font-semibold text-ink">Feature Preview</p>
      <p className="mt-1 max-w-[54ch] text-[10px] leading-4 text-muted">
        Try features that are still in development. A feature that is off is hidden everywhere in Raticode.
      </p>
      <ul aria-label="Feature Preview" className="mt-3 divide-y divide-line rounded-lg border border-line">
        {features.map((feature) => (
          <li key={feature.id} className="flex items-center gap-2.5 px-3 py-2">
            <div className="min-w-0 flex-1">
              <p className="text-xs font-semibold text-ink">{feature.label}{feature.badge ? <span className="ui-badge ml-1.5 align-middle" data-tone="warning">{feature.badge}</span> : null}</p>
              <p className="mt-0.5 text-[10px] leading-4 text-muted">
                {feature.description}{restarts(feature) ? " Changing this restarts the backend." : ""}
              </p>
            </div>
            <SwitchControl
              checked={enabled(feature)}
              disabled={Boolean(busy) || (restarts(feature) && !backend)}
              label={`Preview ${feature.label}`}
              onChange={(next) => void change(feature, next)}
            />
          </li>
        ))}
      </ul>
      {error ? <p role="alert" className="mt-2 text-[10px] text-red-700">{error}</p> : null}
    </div>
  );
}

function PluginSettings({ onChange, value }) {
  const [drag, setDrag] = useState(null);
  const listRef = useRef(null);
  const plugins = listedPlugins(value);
  const order = value.order;
  const shownIds = plugins.map((plugin) => plugin.id);
  const locked = value.locked;
  const customized = Object.keys(value.enabled).length > 0
    || order.some((id, index) => id !== DEFAULT_PLUGIN_SETTINGS.order[index]);

  function reorder(next) {
    if (next.some((id, index) => id !== order[index])) onChange("plugins.order", next);
  }

  return (
    <div className="py-3">
      <div className="flex items-start gap-5">
        <div className="min-w-0 flex-1">
          <p className="text-xs font-semibold text-ink">Sidebar plugins</p>
          <p className="mt-1 max-w-[54ch] text-[10px] leading-4 text-muted">
            Choose which plugins appear in the left sidebar and drag them into order. File explorer is always shown.
          </p>
        </div>
        <button
          className="h-7 shrink-0 rounded-md border border-line bg-white px-2 text-[10px] font-semibold text-ink transition hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-40"
          disabled={!customized}
          type="button"
          onClick={() => {
            onChange("plugins.order", DEFAULT_PLUGIN_SETTINGS.order);
            onChange("plugins.enabled", {});
          }}
        >Restore defaults</button>
      </div>
      <ol ref={listRef} aria-label="Sidebar plugins" className="mt-3 divide-y divide-line rounded-lg border border-line">
        {plugins.map((plugin) => {
          const Icon = PLUGIN_ICONS[plugin.id];
          const enabled = pluginEnabled(value, plugin.id);
          const dropTarget = drag && drag.id !== plugin.id && drag.targetId === plugin.id ? drag.placement : "";
          return (
            <li
              key={plugin.id}
              draggable={!locked}
              className={`relative flex items-center gap-2.5 px-2 py-2 ${drag?.id === plugin.id ? "opacity-40" : ""}`}
              onDragStart={(event) => {
                if (locked) { event.preventDefault(); return; }
                event.dataTransfer?.setData(PLUGIN_DRAG_TYPE, plugin.id);
                if (event.dataTransfer) event.dataTransfer.effectAllowed = "move";
                setDrag({ id: plugin.id, targetId: "", placement: "before" });
              }}
              onDragOver={(event) => {
                if (!drag) return;
                event.preventDefault();
                if (event.dataTransfer) event.dataTransfer.dropEffect = "move";
                const placement = dropPlacement(event);
                setDrag((current) => current && (current.targetId !== plugin.id || current.placement !== placement) ? { ...current, targetId: plugin.id, placement } : current);
              }}
              onDrop={(event) => {
                if (!drag) return;
                event.preventDefault();
                reorder(movePlugin(order, drag.id, plugin.id, dropPlacement(event)));
                setDrag(null);
              }}
              onDragEnd={() => setDrag(null)}
            >
              {dropTarget ? <span aria-hidden="true" className={`pointer-events-none absolute inset-x-2 h-0.5 rounded-full bg-brand ${dropTarget === "after" ? "-bottom-px" : "-top-px"}`} /> : null}
              <button
                aria-label={`Move ${plugin.label}`}
                className={`grid h-7 w-5 shrink-0 place-items-center rounded text-muted outline-none transition focus-visible:ring-2 focus-visible:ring-brand/40 disabled:opacity-30 ${locked ? "cursor-not-allowed" : "cursor-grab hover:text-ink active:cursor-grabbing"}`}
                disabled={locked}
                title={locked ? "Unlock plugin order to move plugins" : "Drag to reorder, or use the arrow keys"}
                type="button"
                onKeyDown={(event) => {
                  if (event.key !== "ArrowUp" && event.key !== "ArrowDown") return;
                  event.preventDefault();
                  reorder(stepPlugin(order, plugin.id, event.key === "ArrowUp" ? -1 : 1, shownIds));
                  window.setTimeout(() => listRef.current?.querySelector?.(`[aria-label="Move ${plugin.label}"]`)?.focus(), 0);
                }}
              ><GripVertical aria-hidden="true" size={14} /></button>
              <span className={`grid h-7 w-7 shrink-0 place-items-center rounded-md border border-line ${enabled ? "text-ink" : "text-muted"}`}>
                <Icon aria-hidden="true" size={15} strokeWidth={1.5} />
              </span>
              <div className="min-w-0 flex-1">
                <p className="text-xs font-semibold text-ink">{plugin.label}{plugin.badge ? <span className="ui-badge ml-1.5 align-middle" data-tone="warning">{plugin.badge}</span> : null}</p>
                <p className="mt-0.5 truncate text-[10px] leading-4 text-muted" title={plugin.description}>{plugin.description}</p>
              </div>
              {plugin.required ? (
                <span className="shrink-0 pr-1 text-[10px] text-muted">Always shown</span>
              ) : (
                <SwitchControl
                  checked={enabled}
                  label={`Show ${plugin.label}`}
                  onChange={(next) => onChange("plugins.enabled", withPluginEnabled(value, plugin.id, next))}
                />
              )}
            </li>
          );
        })}
      </ol>
    </div>
  );
}


function TextControl({ onCommit, placeholder, value }) {
  const name = useSettingRowName("");
  const [draft, setDraft] = useState(value);
  const focusedRef = useRef(false);
  useEffect(() => {
    if (!focusedRef.current) setDraft(value);
  }, [value]);
  return (
    <input
      {...name}
      className="h-8 w-full rounded-md border border-line bg-white px-2 text-xs text-ink outline-none transition placeholder:text-muted focus:border-brand"
      placeholder={placeholder}
      spellCheck={false}
      value={draft}
      onBlur={() => {
        focusedRef.current = false;
        onCommit(draft);
      }}
      onChange={(event) => setDraft(event.target.value)}
      onFocus={() => { focusedRef.current = true; }}
      onKeyDown={(event) => {
        if (event.key === "Enter") event.currentTarget.blur();
        if (event.key === "Escape") {
          setDraft(value);
          event.currentTarget.blur();
        }
      }}
    />
  );
}

function KeybindingControl({ binding, command, conflict = "", onChange }) {
  const [recording, setRecording] = useState(false);
  const [pendingChord, setPendingChord] = useState("");
  const chordTimeoutRef = useRef(null);

  // While a key is being recorded, the system-wide dictation shortcut lets keys through,
  // so pressing it here records it instead of starting dictation.
  const systemWide = command.scope === "system";
  function startRecording() {
    if (systemWide) void window.goferDesktop?.globalDictation?.suspend?.(true);
    setRecording(true);
  }

  function stopRecording() {
    window.clearTimeout(chordTimeoutRef.current);
    chordTimeoutRef.current = null;
    setPendingChord("");
    if (systemWide && recording) void window.goferDesktop?.globalDictation?.suspend?.(false);
    setRecording(false);
  }

  function commit(next) {
    onChange(next);
    stopRecording();
  }

  return (
    <div>
      <div className="flex items-center justify-end gap-1">
        <button
          aria-label={`${recording ? "Recording" : "Change"} ${command.label} keybinding`}
          className={`min-w-28 rounded-md border px-2 py-1.5 text-right font-mono text-[10px] transition ${
            recording
              ? "border-brand bg-indigo-50 text-indigo-700"
              : conflict
                ? "border-red-300 bg-red-50 text-red-700"
                : "border-line bg-white text-ink hover:bg-slate-50"
          }`}
          title={conflict ? `Also assigned to ${conflict}` : undefined}
          type="button"
          onBlur={stopRecording}
          onClick={startRecording}
          onKeyDown={(event) => {
            if (!recording) return;
            event.preventDefault();
            event.stopPropagation();
            if (event.key === "Escape") {
              stopRecording();
              return;
            }
            if (
              (event.key === "Backspace" || event.key === "Delete")
              && !event.ctrlKey && !event.metaKey && !event.altKey && !pendingChord
            ) {
              commit("");
              return;
            }
            const next = eventToKeybinding(event);
            if (!next) return;
            if (!CHORD_COMMAND_IDS.has(command.id)) { commit(next); return; }
            window.clearTimeout(chordTimeoutRef.current);
            if (pendingChord) {
              commit(`${pendingChord} ${next}`);
              return;
            }
            setPendingChord(next);
            chordTimeoutRef.current = window.setTimeout(() => commit(next), 900);
          }}
        >
          {recording
            ? (pendingChord ? `${formatKeybinding(pendingChord)}, then…` : "Press keys…")
            : formatKeybinding(binding)}
        </button>
        <button
          aria-label={`Reset ${command.label} keybinding`}
          className="grid h-7 w-7 place-items-center rounded-md text-muted transition hover:bg-slate-100 hover:text-ink disabled:opacity-30"
          disabled={binding === command.defaultBinding}
          title="Reset keybinding"
          type="button"
          onClick={() => onChange(command.defaultBinding)}
        ><RotateCcw aria-hidden="true" size={12} /></button>
      </div>
      {conflict ? <p className="mt-1 text-right text-[10px] text-red-600">Conflicts with {conflict}</p> : null}
    </div>
  );
}

function EmptySettingsSearch({ query }) {
  return (
    <div className="grid min-h-64 place-items-center text-center">
      <div>
        <p className="text-sm font-semibold">No settings found</p>
        <p className="mt-1 text-xs text-muted">Nothing matches “{query}”.</p>
      </div>
    </div>
  );
}

// Every coding app Raticode knows, so searching one by name finds Settings > Providers before
// the list loads. Names the provider list reports are added on top.
const PROVIDER_NAMES = "Claude Code Codex Cursor GitHub Copilot OpenCode Antigravity xAI Grok";
const PROVIDER_TERMS = "Providers coding apps for workflows only enabled disabled executable app location override version coding harness path accounts add account sign in signed in sign-in sign out skills setup folder models allowed denied default model effort reasoning effort classification classifier Jev TypeSafe API key local model server Ollama llama.cpp LM Studio";

/** Search text for Settings > Providers: its terms plus each provider's display name. */
export function providerSearchText(capabilities = []) {
  const names = (capabilities ?? []).map((provider) => provider.displayName || provider.id).filter(Boolean);
  return [PROVIDER_TERMS, PROVIDER_NAMES, ...names].join(" ");
}

export function settingsCategoriesForQuery(query, capabilities = []) {
  const normalized = String(query ?? "").trim().toLowerCase();
  if (!normalized) return CATEGORIES.map((category) => category.id);
  return CATEGORIES.filter((category) => {
    if (category.label.toLowerCase().includes(normalized)) return true;
    if (category.id === "keybindings") {
      return KEYBINDING_COMMANDS.some((command) => `${command.label} ${command.group}`.toLowerCase().includes(normalized));
    }
    if (category.id === "providers") return providerSearchText(capabilities).toLowerCase().includes(normalized);
    return categoryKeywords(category.id).toLowerCase().includes(normalized);
  }).map((category) => category.id);
}

// Search words for the Worker limit row on this computer in Settings > Computers. The
// old name stays here only, so settings search still finds the row under it. Keep them
// to words that name this limit: broad ones such as "phone" belong to other sections.
const WORKER_LIMIT_SEARCH = "Worker limit Rem task workers max workers workers at once";
const REM_SETTINGS_PANE_SEARCH = "Self-work self work idle quiet away minutes max threads backlog auto pull tickets approve projects objectives level of effort kanban board limits tokens rate limit allowance pace accounts windows stop models Rem settings gear";

function categoryKeywords(category) {
  return {
    general: "startup default workspace update data folder data directory storage artifacts autosave files archived threads delete cleanup retention notifications notify background unfocused desktop notice alert",
    devices: "microphone mic audio input device recording transcription dictation speech recognition recognizer offline model macOS Windows Linux test signal level paired devices phone mobile desktop pairing qr trust revoke workflow shortcuts global hotkey run workflow from any app",
    computers: `computers paired desktops ${WORKER_LIMIT_SEARCH} running room load pressure order move up down where work runs placement strategy fill one computer then the next overflow spread evenly balanced only computers i pick manual shared rem`,
    appearance: "theme dark light system motion animation",
    editor: "font line tab wrap minimap autosave markdown html preview code",
    browser: "web browser default new tab raticode chromium engine system default browser default apps links from other apps open with xdg-settings mimeapps firefox gecko google chrome chromium microsoft edge msedge sync extensions add-ons addons import profile preferences about:config https-only tracking dns proxy homepage new tab search engine url web rem agent playwright chrome automation testing sign-in cookies sites allowlist blocklist downloads memory approval approve prompts full access permission scripts",
    terminal: "font line cursor blink scrollback shell",
    usage: "usage tokens allowance limits remaining quotas credits billing spend accounts providers history refresh",
    assistant: "self-work self work idle away max threads backlog auto pull research report kanban commit messages auto commit template format default scope current directory global projects rem provider model effort chat faster speed codex claude conversation skills tools mcp servers resources rems add a rem objectives level of effort landing land branch screenshot review screenshots ui changes models and accounts chat and threads commits and landing advanced queue tests and builds slots avatar animate thoughts tidy voice messages",
    memory: "rem memory conversation archive folder purge retention delete permanently git second brain knowledge notes reports html markdown",
    developer: "developer diagnostics application log logs logging errors warnings debug info filter connection data folder app data storage version backend restart tools feature preview experimental",
    layout: "width pane sidebar panel inspector arrangement preset position side left right swap mirror dock chat rem files explorer project activity bar terminal tab editor startup open hidden compact narrow reset",
    plugins: "plugins sidebar rail activity bar icons order reorder drag lock unlock show hide enable disable",
  }[category] ?? "";
}

function scopeLabel(scope) {
  if (scope === "system") return "Works in every app when turned on in Devices";
  return scope === "global" ? "Works anywhere" : `When ${scope} is focused`;
}

export { defaultSettingsSnapshot } from "../lib/settings.js";
