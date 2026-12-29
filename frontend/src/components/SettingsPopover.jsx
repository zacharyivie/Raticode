/*
THESIS: Settings behave like an editor command center, not a form dumped into a modal.
OWN-WORLD: Raticode's zinc surfaces, indigo selection, compact rows, and restrained floating depth.
STORY: Choose a category, change a value, and see it take effect without leaving the workspace.
FIRST VIEWPORT: A searchable two-column dropdown with categories left and dense setting rows right.
FORM: Operate-mode app popover extending the existing studio chrome.
*/
import { useCallback, useEffect, useId, useMemo, useRef, useState } from "react";
import { useProviderAccountReads } from "../lib/useProviderAccountList.js";
import {
  AlertTriangle,
  Bot,
  Brain,
  ChartNoAxesCombined,
  Code2,
  Command,
  Globe2,
  GripVertical,
  KeyRound,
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

import { GENERATION_TEXT, REPORT_THEME_TEXT, reportOutputDescription } from "./ReportThemeSettings.jsx";
import { LOG_TEXT } from "./AppLogViewer.jsx";
import DeveloperSettings, { ARCHIVE_TEXT, BRAIN_TEXT, DIAGNOSTIC_ACTIONS, RemMemorySettings } from "./DeveloperSettings.jsx";
import RemResources, { RESOURCE_TEXT } from "./RemResources.jsx";
import { NumberControl, SettingRowContext, SwitchControl, useSettingRowName } from "./SettingControls.jsx";
import RemsSettings, { REMS_TEXT } from "./RemsSettings.jsx";
import { openSelfWorkSettings } from "../lib/remKanban.js";
import { SettingsGroup, SettingsGroupsProvider, useSettingsGroupsState } from "./SettingsGroup.jsx";
import { REM_SETTINGS_GROUPS, closedGroupsAround, rowsByGroup } from "../lib/settingsGroups.js";
import ProviderSettings, { PROVIDER_TEXT, providerSearchSections } from "./ProviderSettings.jsx";
import CommitMessageSettings, { COMMIT_MESSAGE_TEXT } from "./CommitMessageSettings.jsx";
import LandingSettings, { LANDING_TEXT } from "./LandingSettings.jsx";
import ScreenshotReviewSwitch from "./ScreenshotReviewSwitch.jsx";
import VoiceTidySettings, { VOICE_TIDY_TEXT } from "./VoiceTidySettings.jsx";
import DictateAnywhereSettings, { DICTATE_ANYWHERE_LABEL, dictationDescription } from "./DictateAnywhereSettings.jsx";
import WorkflowShortcutsSettings, { WORKFLOW_SHORTCUTS_TEXT } from "./WorkflowShortcutsSettings.jsx";
import ScreenContextSettings, { SCREEN_CONTEXT_TEXT } from "./ScreenContextSettings.jsx";
import SpeechEngineSettings, { SPEECH_TEXT } from "./SpeechEngineSettings.jsx";
import UsageDashboard, { USAGE_SECTIONS, USAGE_TEXT } from "./UsageDashboard.jsx";
import PairedDevices, { DESKTOP_WORK_TEXT, PAIRED_DEVICES_TEXT, PAIRING_CONTROLS, PAIRING_SETUP_TEXT, PEER_TEXT, TAILSCALE_TEXT } from "./PairedDevices.jsx";
import ComputersSettings, { COMPUTERS_TEXT, workerLimitDescription } from "./ComputersSettings.jsx";
import { SECRETS_TEXT, WorkflowSecretsSection } from "./WorkflowSecretsSection.jsx";
import { needsPermissionChoice } from "../lib/providerPermissions.js";
import { useComputerPreview } from "../lib/useComputerPreview.js";
import { FEATURE_PREVIEWS } from "../lib/featurePreview.js";
import { useRovingChoice } from "../lib/useRovingChoice.js";
import FirefoxSettings from "./FirefoxSettings.jsx";
import ComputerActionLimit, { ACTION_LIMIT_TEXT } from "./ComputerActionLimit.jsx";
import { COMPUTER_QUIET_OPTIONS, COMPUTER_QUIET_TEXT } from "../lib/computerQuiet.js";
import { WAKE_WORD_TEXT, wakeWordTokens, wakeWordValue } from "../lib/wakeWord.js";
import ChromiumBrowserSettings, { CHROMIUM_BROWSERS } from "./ChromiumBrowserSettings.jsx";
import { WEB_BROWSER_OPTIONS } from "../lib/browserEngines.js";
import GeckoSettings from "./GeckoSettings.jsx";
import DefaultBrowserSettings, { DEFAULT_BROWSER_TEXT } from "./DefaultBrowserSettings.jsx";
import { EXTERNAL_ENGINE_OPTIONS } from "../lib/externalOpens.js";
import "./SettingsPopover.css";
import { useConfirm } from "./ConfirmDialog.jsx";
import { confirmTerminalMove } from "../lib/terminalWorkspace.js";
import { PLUGIN_ICONS } from "./pluginIcons.js";
import { providerPickerState, useProviderSettingsCapabilities } from "../lib/useProviderSettingsCapabilities.js";
import { PROVIDER_PROBLEM_LABELS, REM_MODEL_FIELDS, providerName, providerProblem, providerSettingsTarget, providerUsable, remProviderSwitchChanges } from "../lib/remProviderStatus.js";
import { ARCHIVE_RETENTION_OPTIONS } from "../lib/threadActivity.js";
import { audioInputConstraints, createSilenceWatch, listAudioInputDevices, silentInputMessage, watchForMicrophone } from "../lib/audioDevices.js";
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
  settingBinding,
  siteListError,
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
import { menuModels, modelForSelection, supportedEffort } from "../lib/providerModels.js";
import { CLI_PROVIDER_IDS, PROVIDER_NAMES as PROVIDER_NAME_TABLE } from "../lib/providerNames.js";
import { SETTINGS_SECTIONS } from "../lib/settingsSections.js";

const INITIAL_ACTIVITY_IDS = ["rem", "workflows", "files", "search", "source-control", "kanban", "posts", "second-brain"];

const SECTION_ICONS = {
  general: MonitorCog, devices: PcCase, computers: Server, appearance: Palette, editor: Code2, browser: Globe2, terminal: Terminal,
  providers: PlugZap, secrets: KeyRound, usage: ChartNoAxesCombined, assistant: Bot, memory: Brain, developer: Wrench,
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
  onSave,
  open,
  saveFailures = 0,
  settings,
}) {
  const panelRef = useRef(null);
  const searchRef = useRef(null);
  const resultsRef = useRef(null);
  const onCloseRef = useRef(onClose);
  const [category, setCategory] = useState(initialCategory);
  // Help › Keyboard Shortcuts asks for Keybindings while Settings may already be open.
  useEffect(() => { setQuery(""); setCategory(initialCategory); }, [initialCategory, categoryRequest]);
  const [query, setQuery] = useState("");
  const [pairingAvailable, setPairingAvailable] = useState(true);
  const providerState = useProviderSettingsCapabilities(open);
  const computerPreview = useComputerPreview(open);
  // A link asks for selectors in order, or a provider whose account picker can
  // take longer than the selector timeout to appear if the read needs a retry.
  const [reveal, setReveal] = useState(() => (initialReveal?.length ? { selectors: initialReveal } : null));
  // Folded groups, such as Settings › Rem's Self-work. A link into one opens it first.
  const groups = useSettingsGroupsState();
  const openGroups = groups.open;
  const openSetting = useCallback((target) => {
    setQuery("");
    setCategory(target.category);
    if (target.accountProvider) openGroups(["models"]);
    setReveal(target);
  }, [openGroups]);
  onCloseRef.current = onClose;

  useEffect(() => {
    if (!open) return undefined;
    const focusFrame = window.requestAnimationFrame(() => searchRef.current?.focus());
    // Menus opened from Settings (such as the Developer log's) render outside the
    // panel and handle their own Escape; they mark themselves to keep it open. A
    // confirm dialog asked from Settings closes on its own Escape too.
    const keepsOpen = (target) => Boolean(target?.closest?.('[data-settings-keep-open], [aria-modal="true"]'));
    function handlePointerDown(event) {
      if (!panelRef.current?.contains(event.target) && !keepsOpen(event.target)) onCloseRef.current?.();
    }
    function handleKeyDown(event) {
      if (event.key === "Escape" && !keepsOpen(event.target)) onCloseRef.current?.();
    }
    window.addEventListener("pointerdown", handlePointerDown);
    // Let the focused control consume Escape to cancel its edit first.
    window.addEventListener("keydown", handleKeyDown);
    return () => {
      window.cancelAnimationFrame(focusFrame);
      window.removeEventListener("pointerdown", handlePointerDown);
      window.removeEventListener("keydown", handleKeyDown);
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
    if (!open || !reveal?.selectors) return undefined;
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

  if (!open) return null;
  const searching = Boolean(query.trim());
  const results = settingsCategoriesForQuery(query, {
    category, settings, onChange, onSave, providerState, browserSection: initialBrowserSection,
    dataDir, onChooseDataDirectory, openSetting, accountProvider: reveal?.accountProvider,
    computerPreview, pairingAvailable: !searching || pairingAvailable, setPairingAvailable,
  });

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
          <p className="mt-0.5 text-[10px] text-muted">{saveFailures ? "Unsaved changes" : "Saved on this device"}</p>
        </div>
        <nav aria-label="Settings categories" className="min-h-0 overflow-y-auto space-y-0.5 max-[600px]:flex max-[600px]:gap-1 max-[600px]:space-y-0 max-[600px]:overflow-x-auto">
          {CATEGORIES.map((item) => {
            const Icon = item.icon;
            const active = !searching && item.id === category;
            return (
              <button
                key={item.id}
                aria-current={active ? "page" : undefined}
                className={`flex h-8 w-full items-center gap-2 rounded-md px-2 text-left text-xs transition max-[600px]:w-auto max-[600px]:shrink-0 ${
                  active ? "bg-slate-100 font-semibold text-ink" : "text-muted hover:bg-slate-100 hover:text-ink"
                }`}
                type="button"
                onClick={() => {
                  setReveal(null);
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
            onChange={(event) => {
              resultsRef.current.scrollTop = 0;
              setReveal(null);
              setQuery(event.target.value);
            }}
          />
          <button
            aria-label="Close settings"
            className="grid h-7 w-7 place-items-center rounded-md text-muted transition hover:bg-slate-100 hover:text-ink"
            type="button"
            onClick={onClose}
          ><X aria-hidden="true" size={14} /></button>
        </div>

        {saveFailures > 0 && (
          <div className="ui-notice ui-notice--banner flex shrink-0 items-center gap-3 px-4 py-2 text-xs" data-tone="warning" role="alert">
            <AlertTriangle aria-hidden="true" className="ui-notice-icon shrink-0" size={16} />
            <div className="min-w-0 flex-1">
              <p className="ui-notice-title">{saveFailures === 1 ? "Couldn’t save settings" : "Still unable to save settings"}</p>
              <p>Your changes apply only to this session.</p>
            </div>
            <button type="button" className="ui-button ui-button--sm" onClick={onSave}>Retry</button>
          </div>
        )}

        {/* The panel clips instead of hiding overflow, so focus can never scroll it
            and leave half of Settings empty. Positioned content scrolls with this list. */}
        <div ref={resultsRef} className="workflow-scrollbar relative min-h-0 flex-1 overflow-y-auto px-5 pb-8 pt-4 max-[600px]:px-3">
          <SettingsGroupsProvider value={groups} searching={searching}>
            {results.length ? results.map(({ id, label, rows, groups }) => (
              <SettingsCategory key={id} heading={label} rows={rows} groups={groups} searching={searching} />
            )) : <EmptySettingsSearch />}
          </SettingsGroupsProvider>
        </div>
      </div>
    </section>
  );
}

// Build the results from the same rows we render. Conditional settings only
// participate when their controls are available.
export function settingsCategoriesForQuery(query, {
  category, settings = DEFAULT_APP_SETTINGS, onChange, providerState = { capabilities: [] }, ...appControls
} = {}) {
  const normalize = text => text.toLowerCase().replaceAll("’", "'");
  const input = normalize(String(query ?? "").trim());
  // Counts in group headings depend on the devices currently paired.
  const title = input.replace(/ \(\d+\)$/, "");
  const term = [DESKTOP_WORK_TEXT.conversations.title, PEER_TEXT.revoked.title].some(label => title === normalize(label)) ? title : input;
  const matches = text => normalize(text).includes(term);
  const results = [];
  for (const { id, label } of CATEGORIES) {
    if (!term && category && id !== category) continue;
    const groups = id === "assistant" ? remSettingsGroups(settings, providerState) : [];
    const filtering = Boolean(term) && !matches(label);
    let rows = categoryRows(id, settings, onChange, providerState, appControls, filtering ? matches : null, filtering ? term : "");
    if (filtering) {
      const matchingGroups = groups.filter(group => matches(group.title)).map(group => group.id);
      rows = rows.filter(row => matchingGroups.includes(row.group) || matches(row.searchText));
    }
    if (rows.length) results.push({ id, label, groups, rows });
  }
  return results;
}

function SettingsCategory({ heading, rows, groups, searching }) {
  return (
    <section className={searching ? "mb-7" : ""}>
      <h2 className="mb-1 text-sm font-semibold">{heading}</h2>
      {groups.length ? (
        <div className="settings-groups">
          {rowsByGroup(rows, groups).map(({ group, rows: inGroup }) => (group ? (
            <SettingsGroup key={group.id} id={group.id} title={group.title} summary={group.summary} sectionId={`settings-rem-${group.id}`}>
              <div className="divide-y divide-line">{inGroup.map((row) => row.element)}</div>
            </SettingsGroup>
          ) : inGroup.map((row) => row.element)))}
        </div>
      ) : (
        <div className="divide-y divide-line">
          {rows.map((row) => row.element)}
        </div>
      )}
    </section>
  );
}

// Custom sections own their labels and help text. Search those same strings
// alongside any aliases, without mounting unrelated sections or fetching their data.
function sectionText(...parts) {
  return parts.flatMap(part => typeof part === "string" ? part : Object.values(part)).join("\n");
}

// A mention in help text shouldn't open another section when a control matches
// exactly (e.g. Reconnect in the Revoke description). Keep other matching labels.
const PAIRING_HELP = new Set(["description", "hint", "guide", "instructions", "confirmHelp", "prerequisite"]);

function pairedDevicesRow(appControls, matches, term) {
  const pairing = sectionText(PAIRED_DEVICES_TEXT, TAILSCALE_TEXT, ...Object.values(PAIRING_CONTROLS), "mobile desktop pairing trust");
  const sections = [PAIRING_SETUP_TEXT, DESKTOP_WORK_TEXT, PEER_TEXT];
  const searches = sections.map(() => ({}));
  const [setupSearch, workSearch, peerSearch] = searches;
  if (matches) {
    const groups = sections.flatMap((section, index) => Object.entries(section).map(([key, labels]) => ({
      search: searches[index], key, labels: Object.entries(labels),
    })));
    const exact = groups.some(group => group.labels.some(([field, label]) => !PAIRING_HELP.has(field) && label.toLowerCase() === term));
    for (const { search, key, labels } of groups) {
      if (!labels.some(([field, label]) => (!exact || !PAIRING_HELP.has(field)) && matches(label))) continue;
      search[key] = term;
      search.query = term;
    }
    if (matches(PAIRING_SETUP_TEXT.common.cancel)) setupSearch.cancel = term;
    const matched = searches.filter(search => search.query);
    const generalMatch = exact ? Object.values(PAIRING_CONTROLS).some(control => matches(control.title)) : matches(pairing);
    if (matched.length === 1 && !generalMatch) matched[0].only = true;
  }
  return {
    searchText: sectionText(pairing, ...sections.flatMap(section => Object.values(section))),
    element: <PairedDevices key="paired-devices" onAvailabilityChange={appControls.setPairingAvailable}
      setupSearch={setupSearch} workSearch={workSearch} peerSearch={peerSearch}
      tailscaleSearch={matches?.(sectionText(TAILSCALE_TEXT, PAIRING_CONTROLS.tailscale)) && !matches(PAIRED_DEVICES_TEXT.enable) ? term : ""} />,
  };
}

function categoryRows(category, settings, onChange, providerState, appControls, matches, term) {
  const row = (key, label, description, element, options = {}) => ({
    element: <SettingRow key={key} rowKey={key} label={label} description={description} stacked={options.stacked}>{element}</SettingRow>,
    searchText: `${label} ${description} ${ROW_ALIASES[category]?.[key] ?? ""}`,
  });
  if (category === "providers") {
    const capabilities = providerState.capabilities ?? [];
    const sections = providerSearchSections(providerNames(capabilities));
    const reveal = {};
    if (matches) {
      for (const [id, text] of Object.entries(sections)) if (matches(text)) reveal[id] = term;
      if (capabilities.some(provider => provider.discoveryStatus === "missing" && matches(provider.displayName || provider.id))) reveal.missing = term;
    }
    return [{
      searchText: providerSearchText(capabilities, sections),
      element: <ProviderSettings key="providers" reveal={reveal} providerState={providerState} remAccounts={settings.assistant.providerAccounts} onOpenSetting={appControls.openSetting} />,
    }];
  }
  if (category === "computers") return [{
    searchText: sectionText(COMPUTERS_TEXT, workerLimitDescription(), WORKER_LIMIT_SEARCH, "paired desktops running room load pressure order move up down placement strategy fill one computer then the next overflow spread evenly balanced only computers i pick manual shared rem"),
    element: <ComputersSettings key="computers" maxWorkers={settings.assistant.maxWorkers} onMaxWorkers={(value) => onChange("assistant.maxWorkers", value)} />,
  }];
  if (category === "secrets") return [{ searchText: sectionText(SECRETS_TEXT, "workflow secrets key keys API key token access token password credential keychain replace remove MCP servers local model server headless secrets folder environment variable"), element: <WorkflowSecretsSection key="secrets" placement="settings" /> }];
  if (category === "usage") {
    const alerts = matches?.(USAGE_SECTIONS.alerts);
    const allowance = matches?.(USAGE_SECTIONS.allowance);
    const showCustom = !allowance && matches?.(USAGE_SECTIONS.custom);
    const tokens = showCustom || matches?.(USAGE_SECTIONS.tokens);
    const reporting = matches?.(USAGE_SECTIONS.reporting) && !alerts && !allowance && !tokens;
    const searchView = reporting || alerts || (allowance && !tokens) ? "allowance" : tokens ? "tokens" : null;
    return [{
      searchText: sectionText(USAGE_TEXT, USAGE_SECTIONS),
      element: <UsageDashboard key="usage" search={term} searchView={searchView} showCustom={showCustom}
        reportingOnly={reporting} alertsOnly={alerts && !allowance && !tokens} />,
    }];
  }
  if (category === "developer") return [
    { searchText: sectionText(LOG_TEXT, ...DIAGNOSTIC_ACTIONS.map(([, label]) => label), "Developer diagnostics logs logging errors warnings debug info filter connection data folder app data storage version backend desktop settings and chat history electron / node platform search the log search messages"), element: <DeveloperSettings key="developer" /> },
    {
      searchText: sectionText(FEATURE_PREVIEW_TEXT, "experimental preview try turn on enable auto mode manual permissions remember KDE access always accept forget screen sharing", ACTION_LIMIT_TEXT.title, ACTION_LIMIT_TEXT.count, COMPUTER_QUIET_TEXT.title, COMPUTER_QUIET_TEXT.label, "silence quiet timeout sleep idle", WAKE_WORD_TEXT.title, WAKE_WORD_TEXT.label, WAKE_WORD_TEXT.field, "hotword always listening", ...FEATURE_PREVIEWS.flatMap(feature => [feature.label, feature.description])),
      element: <FeaturePreviewSettings key="feature-preview" settings={settings} onChange={onChange} onSave={appControls.onSave} onPairingChange={appControls.setPairingAvailable} />,
    },
  ];
  if (category === "memory") {
    // The three sections share a save state and confirmation dialog.
    const sections = {
      archive: sectionText(ARCHIVE_TEXT, "Rem memory retention Git"),
      brain: sectionText(BRAIN_TEXT, "Rem memory"),
      themes: sectionText(REPORT_THEME_TEXT, GENERATION_TEXT, reportOutputDescription(settings.memory), "HTML Markdown slides PDF import theme export theme report output format report theme gallery previous report themes next report themes screenshot"),
    };
    const visible = matches ? Object.keys(sections).filter(key => matches(sections[key])) : undefined;
    return [{
      searchText: sectionText(sections),
      element: <RemMemorySettings key="memory" revealGeneration={Boolean(matches?.(sectionText(GENERATION_TEXT)))} visible={visible} audioInputDeviceId={settings.devices.audioInputId} value={settings.memory} onChange={onChange} providerState={providerState} />,
    }];
  }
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
    row("backgroundNotices", "Notify me when Raticode is in the background", "Show a desktop notification when a thread's turn ends, Rem replies, Rem waits on your approval in a tab, a Rem task finishes or a trigger stops starting. It names the thread, tab or workflow, not what was said; click it to open that place.", (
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
      searchText: sectionText(DICTATE_ANYWHERE_LABEL, dictationDescription(settingBinding(settings, "voice.dictateAnywhere")), "global system-wide shortcut hotkey background minimized unfocused voice assistant listen Wayland portal"),
      element: <DictateAnywhereSettings key="dictate-anywhere" enabled={settings.devices.dictateAnywhere} binding={settingBinding(settings, "voice.dictateAnywhere")} onChange={onChange} />,
    },
    {
      searchText: sectionText(SCREEN_CONTEXT_TEXT, "screen capture focused ask about my screen share display privacy Wayland portal macOS screen recording"),
      element: <ScreenContextSettings key="screen-context" enabled={settings.devices.screenContext} anywhere={settings.devices.dictateAnywhere} binding={settingBinding(settings, "voice.askAboutScreen")} onChange={onChange} />,
    },
    {
      searchText: sectionText(WORKFLOW_SHORTCUTS_TEXT, "global system-wide hotkey run workflow from any app keyboard key clipboard Run sheet"),
      element: <WorkflowShortcutsSettings key="workflow-shortcuts" settings={settings} />,
    },
    row("speech", "Speech recognition", "Turns dictation into text on this computer, using the speech recognizer built into the operating system where there is one.", (
      <SpeechEngineSettings />
    ), { stacked: true }),
    ...(appControls.pairingAvailable === false ? [] : [pairedDevicesRow(appControls, matches, term)]),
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
    row("remSignInSites", "Sites where Rem uses your sign-ins", "Rem browses in its own profile and starts signed out everywhere: Raticode empties that profile when it starts and whenever Rem's browser access has ended and none of Rem's tabs is open. List sites, such as github.com, whose sign-ins Rem may use; they come back after each emptying. Rem asks before clicking submit or Send-style buttons or running scripts on them, and on the parent domain whose sign-in they share.", <TextControl validate={siteListError} value={settings.browser.remSignInSites.join(", ")} placeholder="None" onCommit={(value) => onChange("browser.remSignInSites", value)} />),
    row("remAllowedSites", "Sites Rem may open", "Leave empty to let Rem open any site. Subdomains are included.", <TextControl validate={siteListError} value={settings.browser.remAllowedSites.join(", ")} placeholder="Any site" onCommit={(value) => onChange("browser.remAllowedSites", value)} />),
    row("remBlockedSites", "Sites Rem may not open", "Always blocked, even when listed above.", <TextControl validate={siteListError} value={settings.browser.remBlockedSites.join(", ")} placeholder="None" onCommit={(value) => onChange("browser.remBlockedSites", value)} />),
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
      searchText: sectionText(PLUGIN_TEXT, "rail activity bar icons order reorder show hide enable disable", ...listedPlugins(settings.plugins).flatMap(plugin => [plugin.label, plugin.description])),
      element: <PluginSettings key="plugin-list" value={settings.plugins} onChange={onChange} />,
    },
  ];
  if (category === "keybindings") return keybindingRows(settings, onChange, appControls.computerPreview);
  return [];
}

function validAccountLists({ providers, accounts }, focusProvider) {
  const text = value => typeof value === "string" && value.trim().length > 0;
  return Array.isArray(providers) && providers.length > 0
    && providers.every(provider => text(provider?.id) && text(provider.label))
    && (!focusProvider || providers.some(provider => provider.id === focusProvider))
    && Array.isArray(accounts) && accounts.every(account => text(account?.name) && text(account.label)
      && providers.some(provider => provider.id === account.provider));
}

// Settings > Rem > Accounts. Change in Providers focuses Retry on failure, then
// the requested picker when it mounts, even after repeated attempts.
function ProviderAccountSelects({ value, onChange, focusProvider }) {
  const [{ loading, overview }, setRead] = useState({ loading: true });
  const onRead = useCallback(overview => setRead({ overview }), []);
  const onError = useCallback(() => setRead({ overview: null }), []);
  const { load } = useProviderAccountReads({ onRead, onError, setup: false });
  const target = useRef(null);
  useEffect(() => {
    if (focusProvider && !loading) target.current?.focus();
  }, [focusProvider, loading, overview]);
  function retry() {
    setRead({ loading: true });
    void load();
  }
  if (loading) return <p role="status" className="flex min-h-7 items-center text-xs text-muted">Loading accounts…</p>;
  if (!overview || !validAccountLists(overview, focusProvider)) return <div role="alert" className="flex flex-wrap items-center gap-2 text-xs text-danger">
    <span>Could not load accounts.</span>
    <button ref={target} type="button" className="ui-button ui-button--sm" onClick={retry}>Retry</button>
  </div>;
  const chosen = value && typeof value === "object" ? value : {};
  return <div className="space-y-2">
    {overview.providers.map((provider) => {
      const current = chosen[provider.id] || "";
      const options = [["", "Default sign-in"], ["auto", "Choose by usage"],
        ...overview.accounts.filter((account) => account.provider === provider.id)
          .map((account) => [account.name, `${account.label}${account.needs_sign_in ? " (needs sign-in)" : ""}`])];
      if (current && !options.some(([id]) => id === current)) options.push([current, `${current} (removed)`]);
      return <div key={provider.id} className="space-y-1.5 text-xs text-muted" data-provider-account={provider.id}>
        <span className="block" aria-hidden="true">{provider.label} account</span>
        <SelectControl label={`${provider.label} account`} selectRef={focusProvider === provider.id ? target : null}
          value={current} onChange={(next) => onChange({ ...chosen, [provider.id]: next })} options={options} />
      </div>;
    })}
  </div>;
}

function assistantRows(settings, onChange, row, providerState, appControls) {
  const { capabilities } = providerPickerState(providerState);
  const availableProviders = capabilities.filter(providerUsable);
  const providerOptions = availableProviders.map(item => {
    const name = item.displayName ?? item.id;
    return [item.id, item.refreshing ? `${name} (checking…)` : name];
  });
  // A saved app that can't run here stays chosen, labeled with why, so the select never
  // shows a different app than the one Rem really uses.
  const withSaved = (id) => (!id || providerOptions.some(([option]) => option === id) ? providerOptions : [
    ...providerOptions,
    [id, savedProviderLabel(capabilities, id)],
  ]);
  const savedProvider = settings.assistant.provider;
  const provider = savedProvider ? capabilities.find(item => item.id === savedProvider) : availableProviders[0];
  function modelRow(field, title, hint) {
    const label = field === "provider" ? "Default" : title;
    const voice = field === "computerProvider";
    const saved = settings.assistant[field];
    const inherited = field !== "provider" && !saved;
    const id = saved || savedProvider || provider?.id || "codex";
    const capability = capabilities.find(item => item.id === id);
    const problem = providerProblem(capabilities, voice ? id : saved);
    const options = withSaved(saved).filter(([key]) =>
      !voice || key === saved || !needsPermissionChoice(key, capabilities.find(item => item.id === key)));
    const needsChoice = voice && needsPermissionChoice(id, capability);
    const note = needsChoice ? <p role="status" className="text-xs leading-4 text-amber-700 dark:text-amber-300">
      {providerName(capabilities, id)} needs a permission choice in a thread. Choose another provider for background voice.
    </p> : voice && problem?.kind === "sign_in" ? <p role="status" className="text-xs leading-4 text-amber-700 dark:text-amber-300">
      Sign in to {problem.name} in Settings › Providers or choose another provider for background voice.
    </p> : <ProviderProblemNote problem={problem?.kind === "sign_in" ? null : problem} noneUsable={!availableProviders.length}
      onOpen={() => appControls.openSetting?.(providerSettingsTarget(id, problem))} />;
    return {
      group: "models",
      searchText: sectionText(title, hint, `${label} provider ${label} model ${label} reasoning effort ${label} effort`,
        "Automatic Fast mode Ultrafast speed", field === "provider" ? "" : "Same as tasks and threads", ROW_ALIASES.assistant[field] ?? ""),
      element: <RemModelRow key={field} field={field} title={title} label={label} hint={hint}
        provider={capability} options={options} assistant={settings.assistant} onChange={onChange}
        inherited={inherited} blocked={needsChoice || !providerUsable(capability) || (voice && !!problem)}
        providerDisabled={voice ? !options.length : !availableProviders.length} note={note} />,
    };
  }
  const inGroup = (group, item) => ({ ...item, group });
  return [
    { searchText: sectionText(REMS_TEXT, "name picture default Rem several Rems"), element: <RemsSettings key="rems" providerState={providerState} /> },
    { searchText: sectionText(REM_SETTINGS_POINTER.start + REM_SETTINGS_POINTER.link + REM_SETTINGS_POINTER.end, REM_SETTINGS_PANE_SEARCH), element: <RemSettingsPointer key="rem-settings-pane" /> },
    modelRow("provider", "New tasks and threads", "Automatic uses the provider’s default model."),
    modelRow("chatProvider", "Rem chat", "Lower effort can speed up replies."),
    ...(appControls.computerPreview ? [
      modelRow("computerProvider", "RT Computer Use", "Live voice from Rem or the keyboard shortcut."),
    ] : []),
    inGroup("models", row("providerAccounts", "Accounts", "Which account each provider’s threads, tasks and Rem’s replies use, such as your Claude Code or Codex account. Choose by usage picks the signed-in account with the most room left when a thread or task starts, and keeps it there. Add accounts in Settings › Providers.", (
      <ProviderAccountSelects value={settings.assistant.providerAccounts} focusProvider={appControls.accountProvider}
        onChange={(value) => onChange("assistant.providerAccounts", value)} />
    ), { stacked: true })),
    inGroup("chat", row("runningTaskUpdates", "When should Rem update you on a running task?", "Rem sends short @You messages in chat. Questions about blockers arrive right away unless you choose never.", <SelectControl value={settings.assistant.runningTaskUpdates} onChange={value => onChange("assistant.runningTaskUpdates", value)} options={[
      ["important", "When something important happens"], ["hourly", "Once per hour"], ["stuck", "Only when stuck"], ["never", "never"],
    ]} />, { stacked: true })),
    inGroup("chat", row("defaultScope", "Default scope", "Start threads in the current directory or let Rem choose from open projects.", <SelectControl value={settings.assistant.defaultScope} onChange={(value) => onChange("assistant.defaultScope", value)} options={DEFAULT_SCOPE_OPTIONS} />)),
    inGroup("chat", row("resources", "Rem resources", "Defaults copied into new threads. Each thread can change its own selection.", <RemResources value={settings.assistant.resources} memory={settings.memory} onChange={(value) => onChange("assistant.resources", value)} />, { stacked: true })),
    inGroup("chat", row("autoHideThoughts", "Auto-hide thoughts", "Collapse thoughts when Rem replies. You can reopen them at any time.", <SwitchControl checked={settings.assistant.autoHideThoughts} onChange={(value) => onChange("assistant.autoHideThoughts", value)} />)),
    inGroup("chat", row("avatar", "Show Rem avatar", "Show Rem on the welcome screen of Rem’s home.", <SwitchControl checked={settings.assistant.avatarEnabled} onChange={(value) => onChange("assistant.avatarEnabled", value)} />)),
    inGroup("chat", row("avatarAnimation", "Animate Rem", "Greet you when Rem’s home opens, then blink while seated. Respects reduced motion.", <SwitchControl checked={settings.assistant.avatarAnimated} onChange={(value) => onChange("assistant.avatarAnimated", value)} />)),
    inGroup("chat", { searchText: sectionText(VOICE_TIDY_TEXT, "dictation transcription speech voice tidy model voice tidy provider"), element: <VoiceTidySettings key="voice-tidy" capabilities={capabilities} defaultProvider={provider?.id ?? settings.assistant.provider} /> }),
    inGroup("commits", { searchText: sectionText(COMMIT_MESSAGE_TEXT, "Rem commit messages commit message provider commit message model commit message template format co-author coauthor trailer attribution"), element: <CommitMessageSettings key="commit-messages" capabilities={capabilities} /> }),
    inGroup("commits", { searchText: sectionText(LANDING_TEXT, "land branch dev main release merge fast-forward feature branch integration leave on branch"), element: <LandingSettings key="landing" /> }),
    inGroup("commits", row("screenshotReview", "Check UI changes from screenshots", "Develop and maintain work that changes what a user sees is checked from headless screenshots. Screens that look wrong send the work back, and an accepted change keeps its final screenshot as evidence.", <ScreenshotReviewSwitch />)),
    inGroup("advanced", row("commandSlots", "Queue tests and builds", "Tests, builds and browser test runs from all Rem tasks and threads wait for a free slot, so many agents can work at once without overloading this computer. On Linux, agents also get less CPU than your own apps when both are busy.", <SwitchControl checked={settings.assistant.commandSlotsEnabled} onChange={(value) => onChange("assistant.commandSlotsEnabled", value)} />)),
    ...(settings.assistant.commandSlotsEnabled ? [
      inGroup("advanced", row("testSlots", "Test runs at once", "0 picks a number from this computer's cores.", <NumberControl value={settings.assistant.testSlots} min={0} max={16} onCommit={(value) => onChange("assistant.testSlots", Math.round(value))} />)),
      inGroup("advanced", row("buildSlots", "Builds at once", "0 picks a number from this computer's cores.", <NumberControl value={settings.assistant.buildSlots} min={0} max={16} onCommit={(value) => onChange("assistant.buildSlots", Math.round(value))} />)),
      inGroup("advanced", row("browserSlots", "Browser test runs at once", "0 runs one at a time.", <NumberControl value={settings.assistant.browserSlots} min={0} max={16} onCommit={(value) => onChange("assistant.browserSlots", Math.round(value))} />)),
    ] : []),
    inGroup("advanced", { searchText: WORKER_LIMIT_POINTER.start + WORKER_LIMIT_POINTER.link + ".", element: <WorkerLimitPointer key="workerLimit" onOpen={appControls.openSetting} /> }),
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
    row("terminalLocation", "Terminal location", "Open terminals in the bottom panel, or in one editor tab you can split and drag beside your files. Switching moves your terminals there, each with a new shell.", (
      <TerminalLocationSelect value={layout.terminalLocation} onChange={change("terminalLocation")} />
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
      <ResetLayoutButton layout={layout} onChange={onChange} />
    )),
  ];
}

// Moving terminals ends their shells, so a busy terminal asks first. Cancel keeps the
// setting as it was.
function TerminalLocationSelect({ onChange, value }) {
  const [confirm, confirmDialog] = useConfirm();
  async function choose(next) {
    if (next !== value && await confirmTerminalMove(confirm, next)) onChange(next);
  }
  return (
    <>
      <SelectControl label="Terminal location" value={value} onChange={choose} options={TERMINAL_LOCATION_OPTIONS} />
      {confirmDialog}
    </>
  );
}

function ResetLayoutButton({ layout, onChange }) {
  const [confirm, confirmDialog] = useConfirm();
  async function reset() {
    const defaults = DEFAULT_APP_SETTINGS.layout;
    if (layout.terminalLocation !== defaults.terminalLocation && !await confirmTerminalMove(confirm, defaults.terminalLocation)) return;
    Object.keys(defaults).forEach((key) => onChange(`layout.${key}`, defaults[key]));
  }
  return (
    <>
      <button
        className="flex h-8 w-full items-center justify-center gap-2 rounded-md border border-line bg-white text-xs text-ink transition hover:bg-slate-50"
        type="button"
        onClick={reset}
      >
        <RotateCcw aria-hidden="true" size={13} />
        Reset layout
      </button>
      {confirmDialog}
    </>
  );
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

function keybindingRows(settings, onChange, computerPreview) {
  return KEYBINDING_COMMANDS.filter(command => computerPreview || command.id !== "voice.computer").map((command) => {
    const description = `${command.group} · ${scopeLabel(command.scope)}`;
    return {
      element: (
        <SettingRow key={command.id} label={command.label} description={description}>
          <KeybindingControl
            binding={settings.keybindings[command.id]}
            command={command}
            settings={settings}
            onChange={(binding) => onChange(`keybindings.${command.id}`, binding)}
          />
        </SettingRow>
      ),
      searchText: `${command.label} ${description} ${formatKeybinding(settings.keybindings[command.id])}`,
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

// The warning under a Rem provider select when the saved app can't run here. With no usable
// app there's nothing else to choose, so it only points to Settings › Providers.
function ProviderProblemNote({ problem, noneUsable = false, onOpen }) {
  if (!problem) return null;
  const why = problem.kind === "off" ? "is turned off" : "isn't installed on this computer";
  return (
    <p className="text-[10px] leading-4 text-amber-700" data-provider-problem={problem.kind}>
      {problem.name} {why}, so Rem can’t use it. {noneUsable ? "Set it up in" : "Choose another app or set it up in"} <button type="button" className="font-semibold text-brand underline-offset-2 hover:underline focus-visible:outline focus-visible:outline-2 focus-visible:outline-indigo-500" onClick={onOpen}>Settings › Providers</button>.
    </p>
  );
}

// The worker limit is per computer, so it lives on this computer's row in Settings > Computers.
// Each Rem's own settings live beside its chat in the Rem plugin, not here: one line that
// opens them, so a search for "self-work" or "max threads" still finds where they went.
const REM_SETTINGS_POINTER = {
  start: "Each Rem’s self-work, projects, max threads, limits, allowance use, fallback providers and models are in ",
  link: "its settings in the Rem plugin",
  end: ": the gear at the top of Rem’s chat. Objectives are in the Rem plugin’s side pane.",
};
const WORKER_LIMIT_POINTER = {
  start: "How many workers run at once is the ",
  link: "Worker limit in Settings › Computers",
};

function RemSettingsPointer() {
  return (
    <p className="py-3 text-[11px] text-muted" data-setting-row="remSettingsPane">
      {REM_SETTINGS_POINTER.start}<button type="button" className="font-medium text-brand underline-offset-2 hover:underline focus-visible:outline focus-visible:outline-2 focus-visible:outline-indigo-500" onClick={() => openSelfWorkSettings()}>{REM_SETTINGS_POINTER.link}</button>{REM_SETTINGS_POINTER.end}
    </p>
  );
}

function WorkerLimitPointer({ onOpen }) {
  const open = () => onOpen?.({ category: "computers", selectors: ['[data-setting-row="maxWorkers"] input', '[data-testid="computers-settings"]'] });
  return (
    <p className="py-3 text-[11px] text-muted" data-setting-row="workerLimit">
      {WORKER_LIMIT_POINTER.start}<button type="button" className="font-medium text-brand underline-offset-2 hover:underline focus-visible:outline focus-visible:outline-2 focus-visible:outline-indigo-500" onClick={open}>{WORKER_LIMIT_POINTER.link}</button>.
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
const BROWSER_SECTION_LABEL = "Show settings for";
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
      <SelectControl label={BROWSER_SECTION_LABEL} value={section} onChange={setSection} options={[["", "Choose a browser"], ...ENGINE_SECTIONS]} />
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

function RemModelRow({ field, title, label, hint, provider, options, assistant, onChange, inherited, blocked, providerDisabled, note }) {
  const titleId = useId();
  const [modelKey, effortKey] = REM_MODEL_FIELDS[field];
  const model = inherited ? assistant.model : assistant[modelKey];
  const effort = inherited ? assistant.effort : assistant[effortKey];
  const selected = modelForSelection(provider, model);
  const efforts = selected?.efforts ?? [];
  const chosen = supportedEffort(selected, effort);
  const base = selected?.baseModel || selected?.id;
  const speeds = base && provider.id !== "cursor"
    ? provider.models.filter(item => item.baseModel === base && item.speed) : [];
  const fallback = efforts.find(item => item.id === selected?.defaultEffort);
  const defaultLabel = fallback ? `Default (${fallback.displayName || fallback.id})` : "Default";
  const disabled = inherited || blocked;
  const changeProvider = id => {
    for (const [path, value] of remProviderSwitchChanges(field, id)) onChange(path, value);
  };
  const changeModel = value => {
    onChange(`assistant.${modelKey}`, value);
    onChange(`assistant.${effortKey}`, field === "computerProvider" ? supportedEffort(modelForSelection(provider, value), effort) : "");
  };
  return <div className="rem-model-row space-y-1.5 py-3" role="group" aria-labelledby={titleId} data-setting-row={field}>
    <div className="flex flex-wrap items-baseline gap-x-2">
      <p id={titleId} className="text-xs font-semibold text-ink">{title}</p>
      <p className="text-[11px] leading-4 text-muted">{hint}</p>
    </div>
    <div className="rem-model-fields text-[11px] text-muted">
      <label>Provider
        <SelectControl label={`${label} provider`} value={field === "provider" ? assistant[field] || provider?.id || "" : assistant[field]}
          disabled={providerDisabled} onChange={changeProvider}
          options={field === "provider" ? options : [["", "Same as tasks and threads"], ...options]} />
      </label>
      <label>Model
        <RemModelSelect label={`${label} model`} disabled={disabled} provider={provider} value={model} onChange={changeModel} />
      </label>
      <label>Effort
        <SelectControl label={`${label} reasoning effort`} disabled={disabled || !efforts.length} value={chosen}
          onChange={value => onChange(`assistant.${effortKey}`, value)}
          options={[["", !selected ? "Unavailable" : !efforts.length ? "Not supported" : defaultLabel],
            ...efforts.map(item => [item.id, item.displayName || item.id])]} />
      </label>
    </div>
    {speeds.length > 0 && <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-muted">
      <span>Speed</span>
      <div role="group" aria-label={`${label} speed`} className="inline-flex flex-wrap gap-0.5 rounded-lg border border-line bg-canvas p-0.5">
        {[[base, "Provider default"], ...speeds.map(item => [item.id, item.speed === "fast" ? "Fast" : "Ultrafast"])].map(([id, name]) =>
          <button type="button" key={id} disabled={disabled} aria-pressed={selected.id === id}
            aria-label={`${label} speed: ${name}`}
            className={`rounded-md px-2.5 py-1 font-medium disabled:opacity-70 ${selected.id === id ? "bg-brand-solid text-on-brand" : "text-ink hover:bg-white"}`}
            onClick={() => onChange(`assistant.${modelKey}`, id)}>{name}</button>)}
      </div>
      <span>{provider.id === "claude_code" ? "Fast uses paid credits." : "Higher speeds can use more credits."}</span>
    </div>}
    {note}
    {!disabled && effort && !chosen && efforts.length > 0 ? <p className="text-xs text-muted" role="status">
      The saved effort is unavailable. This model will use its default.
    </p> : null}
  </div>;
}

// Rem's model menus. The empty first choice stores "" and runs the app's own Default
// model from Settings › Providers, so the menu names what really runs.
export function RemModelSelect({ disabled, label, onChange, provider, value = "" }) {
  // Codex and Claude speed choices have their own control below this row.
  const selected = provider?.models?.find(item => item.id === value);
  const separateSpeed = provider?.id !== "cursor";
  const chosen = value === "cli-default" ? "" : (separateSpeed && selected?.baseModel) || value;
  const listed = menuModels(provider, chosen).filter(item => !separateSpeed || !item.speed);
  const missing = chosen && !listed.some((item) => item.id === chosen);
  return <SelectControl
    disabled={disabled || !listed.length}
    label={label}
    title={chosen ? listed.find(item => item.id === chosen)?.displayName || chosen : provider?.defaultModel}
    value={chosen}
    onChange={onChange}
    options={[
      ["", `Automatic${provider?.defaultModel ? ` (${provider.defaultModel})` : ""}`],
      // Before the app's models load, a saved choice shows as it is.
      ...(missing ? [[chosen, listed.length && !provider.refreshing ? `${chosen} (unavailable)` : chosen]] : []),
      ...listed.map((item) => [item.id, item.displayName ?? item.id]),
    ]}
  />;
}

function SelectControl({ disabled = false, label, onChange, options, selectRef, title, value }) {
  const name = useSettingRowName(label);
  return (
    <select
      {...name}
      ref={selectRef}
      title={title}
      className="h-8 w-full rounded-md border border-line bg-white px-2 text-xs text-ink outline-none transition focus:border-brand disabled:cursor-not-allowed disabled:opacity-50"
      disabled={disabled}
      value={value}
      onChange={(event) => onChange(event.target.value)}
    >
      {options.map(([optionValue, label]) => <option key={optionValue} value={optionValue}>{label}</option>)}
    </select>
  );
}

const MICROPHONE_TEXT = {
  device: "Microphone input device",
  start: "Test input",
  stop: "Stop test",
  testLabel: "Test microphone",
  stopLabel: "Stop microphone test",
  level: "Microphone input level",
};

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

  // The chosen microphone stays chosen while it is away (a KVM switch gave it to another
  // computer, or it was unplugged); the menu shows it again by name once it is back.
  const missing = value !== "default" && !devices.some((device) => device.id === value);
  useEffect(() => {
    if (!missing) return undefined;
    return watchForMicrophone({ deviceId: value, onBack: () => { void refreshDevices(); } });
  }, [missing, refreshDevices, value]);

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
  if (missing) {
    options.push([value, "Unavailable microphone"]);
  }

  return (
    <div className="space-y-2">
      <select
        aria-label={MICROPHONE_TEXT.device}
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
          aria-label={testing ? MICROPHONE_TEXT.stopLabel : MICROPHONE_TEXT.testLabel}
          className={`h-7 shrink-0 rounded-md border px-2 text-[10px] font-semibold transition ${
            testing
              ? "border-red-200 bg-red-50 text-red-700 hover:bg-red-100"
              : "border-line bg-white text-ink hover:bg-slate-50"
          }`}
          type="button"
          onClick={testing ? stopTest : startTest}
        >
          {testing ? MICROPHONE_TEXT.stop : MICROPHONE_TEXT.start}
        </button>
        <div
          aria-label={MICROPHONE_TEXT.level}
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


const FEATURE_PREVIEW_TEXT = {
  title: "Feature Preview",
  description: "Try features that are still in development. A feature that is off is hidden everywhere in Raticode.",
};

// Every experimental feature has a switch here, and only here. Backend
// features need the desktop app, which restarts the backend to apply them.
function FeaturePreviewSettings({ onChange, onPairingChange, onSave, settings }) {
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
    if (feature.plugin && !restarts(feature)) {
      onChange("plugins.preview", withPluginPreview(settings.plugins, feature.plugin, next));
      return;
    }
    // Pairing lives on the backend. It can reopen this window on a new port,
    // so flush local edits now. Cancelling must leave any later edits alone.
    if (restarts(feature)) onSave?.();
    setBusy(feature.id);
    try {
      const result = await bridge.set(feature.id, next);
      setBackend(result.features);
      if (result.revoked === false) setError("Raticode forgot access locally. The desktop portal couldn’t confirm removal of its saved permission.");
      if (!result.cancelled && feature.id === "device-network") onPairingChange(result.features[feature.id]);
    } catch (cause) {
      setError(cause.message);
    } finally { setBusy(""); }
  }

  return (
    <div className="py-3">
      <p className="text-xs font-semibold text-ink">{FEATURE_PREVIEW_TEXT.title}</p>
      <p className="mt-1 max-w-[54ch] text-[10px] leading-4 text-muted">
        {FEATURE_PREVIEW_TEXT.description}
      </p>
      <ul aria-label={FEATURE_PREVIEW_TEXT.title} className="mt-3 divide-y divide-line rounded-lg border border-line">
        {features.map((feature) => (
          <li key={feature.id} className="px-3 py-2">
            <div className="flex items-center gap-2.5">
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
            </div>
            {feature.id === "computer-use" && enabled(feature) ? (<>
              <div className="mt-2 flex items-center gap-2.5 border-l-2 border-line pl-3">
                <div className="min-w-0 flex-1">
                  <p className="text-xs font-semibold text-ink">Auto mode</p>
                  <p className="mt-0.5 text-[10px] leading-4 text-muted">
                    {backend["computer-auto"] !== false
                      ? "Let Rem open apps, paste, send, delete and make purchases. Suspicious requests still need your approval."
                      : "Manual mode asks before using an app, pasting your clipboard or taking sensitive actions."}
                    {" "}Changes apply next session.
                  </p>
                </div>
                <SwitchControl checked={backend["computer-auto"] !== false} disabled={Boolean(busy)}
                  label="RT Computer Use Auto mode" onChange={next => void change({ id: "computer-auto" }, next)} />
              </div>
              <ComputerActionLimit disabled={Boolean(busy)} value={backend["computer-action-limit"]}
                onChange={next => void change({ id: "computer-action-limit" }, next)} />
              <div className="mt-2 flex items-center gap-2.5 border-l-2 border-line pl-3">
                <div className="min-w-0 flex-1">
                  <p className="text-xs font-semibold text-ink">{COMPUTER_QUIET_TEXT.title}</p>
                  <p className="mt-0.5 text-[10px] leading-4 text-muted">
                    {settings.assistant.computerQuiet === "never" ? COMPUTER_QUIET_TEXT.never : COMPUTER_QUIET_TEXT.description}
                  </p>
                </div>
                <div className="w-28 flex-none">
                  <SelectControl label={COMPUTER_QUIET_TEXT.label} value={settings.assistant.computerQuiet}
                    options={COMPUTER_QUIET_OPTIONS} onChange={value => onChange("assistant.computerQuiet", value)} />
                </div>
              </div>
              <div className="mt-2 border-l-2 border-line pl-3" data-setting-row="computerWakeWord">
                <div className="flex items-center gap-2.5">
                  <div className="min-w-0 flex-1">
                    <p className="text-xs font-semibold text-ink">{WAKE_WORD_TEXT.title}</p>
                    <p className="mt-0.5 text-[10px] leading-4 text-muted">
                      {settings.assistant.computerWakeWordOn ? WAKE_WORD_TEXT.on : WAKE_WORD_TEXT.description}
                    </p>
                  </div>
                  <SwitchControl checked={settings.assistant.computerWakeWordOn} label={WAKE_WORD_TEXT.label}
                    onChange={next => onChange("assistant.computerWakeWordOn", next)} />
                </div>
                {settings.assistant.computerWakeWordOn ? <div className="mt-1.5 flex items-start gap-2 text-[10px] text-muted">
                  <span className="shrink-0 leading-8" aria-hidden="true">{WAKE_WORD_TEXT.field}</span>
                  <div className="w-40">
                    <TextControl label={WAKE_WORD_TEXT.field} value={settings.assistant.computerWakeWord}
                      validate={value => wakeWordTokens(value).length ? "" : WAKE_WORD_TEXT.empty}
                      onCommit={value => onChange("assistant.computerWakeWord", wakeWordValue(value))} />
                  </div>
                </div> : null}
              </div>
              {typeof backend["computer-kde"] === "boolean" ? (
                <div className="mt-2 flex items-center gap-2.5 border-l-2 border-line pl-3">
                  <div className="min-w-0 flex-1">
                    <p className="text-xs font-semibold text-ink">Remember KDE access</p>
                    <p className="mt-0.5 text-[10px] leading-4 text-muted">
                      {!backend["computer-kde"]
                        ? "With your approval, KDE can share all screens and allow keyboard and mouse control across turns and restarts."
                        : backend["computer-kde-saved"]
                          ? "Permission saved on this computer. KDE may still ask again."
                          : "No permission saved yet. In KDE’s prompt, check the option to allow access without asking next time if available."}
                      {backend["computer-kde"] ? " Turn off to stop Rem and forget access." : ""}
                    </p>
                  </div>
                  <SwitchControl checked={backend["computer-kde"]} disabled={Boolean(busy)}
                    label="Remember KDE access" onChange={next => void change({ id: "computer-kde" }, next)} />
                </div>
              ) : null}
            </>) : null}
          </li>
        ))}
      </ul>
      {error ? <p role="alert" className="mt-2 text-[10px] text-red-700">{error}</p> : null}
    </div>
  );
}

const PLUGIN_TEXT = {
  title: "Sidebar plugins",
  description: "Choose which plugins appear in the left sidebar and drag them into order. File explorer is always shown.",
  restore: "Restore defaults",
};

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
          <p className="text-xs font-semibold text-ink">{PLUGIN_TEXT.title}</p>
          <p className="mt-1 max-w-[54ch] text-[10px] leading-4 text-muted">
            {PLUGIN_TEXT.description}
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
        >{PLUGIN_TEXT.restore}</button>
      </div>
      <ol ref={listRef} aria-label={PLUGIN_TEXT.title} className="mt-3 divide-y divide-line rounded-lg border border-line">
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


function TextControl({ label = "", onCommit, placeholder, validate, value }) {
  const name = useSettingRowName(label);
  const errorId = useId();
  const [error, setError] = useState("");
  const [draft, setDraft] = useState(null);
  const cancelled = useRef(false);

  function commit() {
    if (cancelled.current || draft === null) return;
    const problem = validate?.(draft);
    if (problem) {
      setError(problem);
      return;
    }
    setDraft(null);
    onCommit(draft);
  }

  return (
    <>
      <input
        {...name}
        aria-describedby={[name["aria-describedby"], error && errorId].filter(Boolean).join(" ") || undefined}
        aria-invalid={error ? true : undefined}
        className={`h-8 w-full rounded-md border ${error ? "border-red-600" : "border-line"} bg-white px-2 text-xs text-ink outline-none transition placeholder:text-muted focus:border-brand`}
        placeholder={placeholder}
        spellCheck={false}
        value={draft ?? value}
        onBlur={commit}
        onChange={(event) => {
          setDraft(event.target.value);
          setError("");
        }}
        onFocus={() => { cancelled.current = false; }}
        onKeyDown={(event) => {
          if (event.key === "Enter") event.currentTarget.blur();
          if (event.key === "Escape") {
            event.preventDefault();
            event.stopPropagation();
            cancelled.current = true;
            setDraft(null);
            setError("");
            event.currentTarget.blur();
          }
        }}
      />
      {error ? <p id={errorId} role="alert" className="mt-1 text-[11px] leading-4 text-red-700">{error}</p> : null}
    </>
  );
}

function KeybindingControl({ binding, command, settings, onChange }) {
  const conflict = keybindingConflictIds(settings, command.id)
    .map((commandId) => KEYBINDING_COMMANDS.find((item) => item.id === commandId)?.label)
    .filter(Boolean).join(", ");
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

function EmptySettingsSearch() {
  return (
    <div role="status" className="grid min-h-64 place-items-center text-center">
      <div>
        <p className="text-sm font-semibold">No settings found</p>
        <p className="mt-1 text-xs text-muted">Try a different name or clear the search.</p>
      </div>
    </div>
  );
}

// Every coding app Raticode knows, so searching one by name finds Settings > Providers before
// the list loads, and xAI, Grok's maker, so searching it still does. Names the provider list
// reports are added on top.
const PROVIDER_NAMES = [...CLI_PROVIDER_IDS.map((id) => PROVIDER_NAME_TABLE[id]), "xAI"].join(" ");
const PROVIDER_TERMS = "Providers coding apps for workflows only enabled disabled executable app location override version coding harness path accounts add account sign in signed in sign-in sign out skills setup folder models allowed denied default model effort reasoning effort classification classifier Jev TypeSafe API key local model server Ollama llama.cpp LM Studio";

function providerNames(capabilities) {
  return (capabilities ?? []).map(provider => provider.displayName || provider.id).filter(Boolean);
}

export function providerSearchText(capabilities = [], sections = providerSearchSections(providerNames(capabilities))) {
  return sectionText(PROVIDER_TEXT, sections, PROVIDER_TERMS, PROVIDER_NAMES, ...providerNames(capabilities));
}

// Search words for the Worker limit row on this computer in Settings > Computers. The
// old name stays here only, so settings search still finds the row under it. Keep them
// to words that name this limit: broad ones such as "phone" belong to other sections.
const WORKER_LIMIT_SEARCH = "Rem task workers max workers workers at once";
const REM_SETTINGS_PANE_SEARCH = "Self-work self work idle quiet away minutes max threads backlog auto pull tickets approve projects objectives level of effort kanban board limits tokens rate limit allowance use pace accounts windows stop models fallback providers Rem settings gear research report";

// Aliases belong to individual controls. A category name or group title
// is the only shortcut that should show all its rows.
const ROW_ALIASES = {
  general: {
    dataDir: "data directory storage",
    initialActivity: "startup default workspace",
    archivedThreadRetention: "cleanup retention",
    backgroundNotices: "notifications unfocused desktop notice alert",
  },
  appearance: { theme: "dark light system", motion: "animation" },
  devices: {
    microphone: sectionText(MICROPHONE_TEXT, "audio input device test"),
    speech: sectionText(SPEECH_TEXT, "offline model macOS Windows Linux"),
  },
  editor: { markdown: "preview", html: "preview" },
  browser: {
    engine: "engine new tab",
    defaultBrowser: sectionText(DEFAULT_BROWSER_TEXT, "system default browser default apps open with xdg-settings mimeapps"),
    engineSettings: sectionText(BROWSER_SECTION_LABEL, "google chrome msedge sync add-ons addons preferences about:config https-only tracking dns proxy"),
    homepage: "homepage",
    search: "search engine",
    agentBrowser: "agent automation testing",
    remSignInSites: "cookies",
    remAllowedSites: "allowlist",
    remBlockedSites: "blocklist",
    remConfirm: "permission",
  },
  assistant: {
    defaultScope: "global",
    chatProvider: "speed",
    computerProvider: "screenshots background voice",
    resources: sectionText(RESOURCE_TEXT, "conversation built-in skills tools mcp servers add skill add server filter skills and MCP servers"),
    screenshotReview: "screenshot review",
    commandSlots: "slots",
  },
  layout: {
    arrangement: sectionText("preset position swap mirror", ...LAYOUT_PRESETS.flatMap(preset => [preset.label, preset.description])),
    projectPaneSide: "sidebar",
    projectPaneAtStartup: "hidden",
  },
  plugins: { pluginLock: "unlock" },
};

function scopeLabel(scope) {
  if (scope === "system") return "Works in every app when turned on in Devices";
  if (scope === "search") return "While Search has results";
  if (scope === "browser") return "Outside the code editor";
  return scope === "global" ? "Works anywhere" : `When ${scope} is focused`;
}

export { defaultSettingsSnapshot } from "../lib/settings.js";
