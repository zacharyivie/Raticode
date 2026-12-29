import { DEFAULT_COMPUTER_QUIET, computerQuietValue } from "./computerQuiet.js";
import { DEFAULT_WAKE_WORD, wakeWordValue } from "./wakeWord.js";
import { DEFAULT_REPORT_THEMES, normalizeReportThemes, reportOutputFormat } from "./reportThemes.js";
import brandCompat from "./brandCompat.js";
import { cloneJson } from "./jsonValue.js";
import { webBrowserEngine } from "./browserEngines.js";
import { DEFAULT_REM_RESOURCES, snapshotRemResources } from "./remResources.js";
import { DEFAULT_PLUGIN_SETTINGS, normalizePluginSettings } from "./plugins.js";
import { ARCHIVE_PURGE_OPTIONS, ARCHIVE_RETENTION_OPTIONS } from "./threadActivity.js";
export const REPORT_THEMES = [
  {
    "id": "auto",
    "label": "System"
  },
  {
    "id": "light",
    "label": "Light"
  },
  {
    "id": "dark",
    "label": "Dark"
  },
  {
    "id": "sepia",
    "label": "Sepia"
  },
  {
    "id": "vaporwave",
    "label": "Vaporwave"
  },
  {
    "id": "steam",
    "label": "Steam"
  },
  {
    "id": "carbon",
    "label": "Carbon"
  },
  {
    "id": "botanical",
    "label": "Botanical"
  },
  {
    "id": "blueprint",
    "label": "Blueprint"
  },
  {
    "id": "arcade",
    "label": "Arcade"
  },
  {
    "id": "sakura",
    "label": "Sakura"
  },
  {
    "id": "deep-sea",
    "label": "Deep Sea"
  },
  {
    "id": "solarpunk",
    "label": "Solarpunk"
  },
  {
    "id": "noir",
    "label": "Noir"
  },
  {
    "id": "candy-lab",
    "label": "Candy Lab"
  },
  {
    "id": "cosmic",
    "label": "Cosmic"
  }
];

export const SETTINGS_STORAGE_KEY = "raticode.settings.v1";
const RATICODE_BROWSER_HOME = "raticode://home";

export const KEYBINDING_COMMANDS = [
  { id: "palette.commands", label: "Show all commands", group: "Application", scope: "global", defaultBinding: "Mod+Shift+KeyP" },
  { id: "palette.quickOpen", label: "Quick open", group: "Application", scope: "global", defaultBinding: "Mod+KeyP" },
  { id: "settings.open", label: "Open settings", group: "Application", scope: "global", defaultBinding: "Mod+Comma" },
  { id: "file.open", label: "Open file", group: "Application", scope: "global", defaultBinding: "Mod+KeyO" },
  { id: "project.open", label: "Open project folder", group: "Application", scope: "global", defaultBinding: "Mod+KeyK Mod+KeyO" },
  { id: "browser.open", label: "Open browser", group: "Application", scope: "global", defaultBinding: "Ctrl+KeyJ" },
  // Gives way to the code editor's Reopen closed tab while the code editor shows (App.jsx).
  { id: "browser.reopenClosedTab", label: "Reopen closed browser tab", group: "Application", scope: "browser", defaultBinding: "Mod+Shift+KeyT" },
  { id: "view.graph", label: "Show graph editor", group: "Application", scope: "global", defaultBinding: "Mod+Digit1" },
  { id: "view.code", label: "Show code editor", group: "Application", scope: "global", defaultBinding: "Mod+Digit2" },
  { id: "view.toggleProjectPane", label: "Toggle project pane", group: "View", scope: "global", defaultBinding: "Ctrl+KeyB" },
  { id: "view.toggleAssistantPane", label: "Toggle Rem", group: "View", scope: "global", defaultBinding: "Ctrl+KeyL" },
  // A focused terminal or code editor keeps the key (the shell's reverse search), and
  // a web tab on show reloads its page with it (App.jsx handleApplicationShortcut).
  { id: "view.reloadWindow", label: "Reload window", group: "View", scope: "global", defaultBinding: "Mod+KeyR" },
  { id: "workflow.run", label: "Run workflow", group: "Workflow", scope: "global", defaultBinding: "Mod+Enter" },
  { id: "voice.computer", label: "Start RT Computer Use", group: "Rem", scope: "global", defaultBinding: "Mod+Alt+KeyU" },
  // Ctrl+Alt+V, or Command+Option+V on a Mac. Pressing it again while listening means Done.
  { id: "voice.dictate", label: "Dictate a message", group: "Rem", scope: "global", defaultBinding: "Mod+Alt+KeyV" },
  // Works in every app once Settings > Devices > Dictate to Rem from any app is on.
  { id: "voice.dictateAnywhere", label: "Dictate to Rem from any app", group: "Rem", scope: "system", defaultBinding: "Ctrl+Alt+Space" },
  // Works in every app once Settings > Devices has both Show Rem your screen and Dictate to Rem from any app on.
  { id: "voice.askAboutScreen", label: "Ask Rem about your screen", group: "Rem", scope: "system", defaultBinding: "Ctrl+Alt+Shift+Space" },
  { id: "file.new", label: "New file", group: "Code editor", scope: "code", defaultBinding: "Mod+KeyN" },
  { id: "file.save", label: "Save active file", group: "Code editor", scope: "code", defaultBinding: "Mod+KeyS" },
  { id: "file.close", label: "Close active file", group: "Code editor", scope: "code", defaultBinding: "Mod+KeyW" },
  // While the code editor shows, wherever focus is (CodeWorkspace.jsx).
  { id: "editor.reopenClosedTab", label: "Reopen closed tab", group: "Code editor", scope: "code", defaultBinding: "Mod+Shift+KeyT" },
  { id: "editor.find", label: "Find in file", group: "Code editor", scope: "code", defaultBinding: "Mod+KeyF" },
  { id: "editor.toggleWordWrap", label: "Toggle word wrap", group: "Code editor", scope: "code", defaultBinding: "Alt+KeyZ" },
  { id: "panel.toggle", label: "Toggle bottom panel", group: "Panel", scope: "global", defaultBinding: "Mod+Backquote" },
  { id: "terminal.new", label: "New terminal", group: "Terminal", scope: "global", defaultBinding: "Ctrl+KeyT" },
  { id: "terminal.close", label: "Close terminal", group: "Terminal", scope: "terminal", defaultBinding: "Ctrl+KeyW" },
  // The shell owns plain Ctrl keys (readline's Ctrl+F moves the cursor), so Windows and
  // Linux add Shift, as the terminal's Copy and Paste do. A Mac has Command for it.
  { id: "terminal.find", label: "Find in terminal", group: "Terminal", scope: "terminal", defaultBinding: /Mac|iPhone|iPad/i.test(globalThis.navigator?.platform ?? "") ? "Mod+KeyF" : "Ctrl+Shift+KeyF" },
  // Anywhere in the window while Search has results. A focused terminal sends them to the shell (ProjectSearch.jsx).
  { id: "search.nextResult", label: "Next search result", group: "Search", scope: "search", defaultBinding: "F4" },
  { id: "search.previousResult", label: "Previous search result", group: "Search", scope: "search", defaultBinding: "Shift+F4" },
  { id: "graph.addNode", label: "Add node", group: "Graph editor", scope: "graph", defaultBinding: "Tab" },
  { id: "graph.selectAll", label: "Select all nodes", group: "Graph editor", scope: "graph", defaultBinding: "Mod+KeyA" },
  { id: "graph.deleteSelection", label: "Delete selection", group: "Graph editor", scope: "graph", defaultBinding: "Delete" },
  // Copied nodes are their workflow.rattish text, so they also paste into a chat or the code editor.
  { id: "graph.copy", label: "Copy nodes", group: "Graph editor", scope: "graph", defaultBinding: "Mod+KeyC" },
  { id: "graph.cut", label: "Cut nodes", group: "Graph editor", scope: "graph", defaultBinding: "Mod+KeyX" },
  { id: "graph.paste", label: "Paste nodes", group: "Graph editor", scope: "graph", defaultBinding: "Mod+KeyV" },
  // Only while the graph has focus; Windows also takes Ctrl+Y for Redo (matchesCommand).
  { id: "graph.undo", label: "Undo graph edit", group: "Graph editor", scope: "graph", defaultBinding: "Mod+KeyZ" },
  { id: "graph.redo", label: "Redo graph edit", group: "Graph editor", scope: "graph", defaultBinding: "Mod+Shift+KeyZ" },
  { id: "graph.zoomIn", label: "Zoom in", group: "Graph editor", scope: "graph", defaultBinding: "Equal" },
  { id: "graph.zoomOut", label: "Zoom out", group: "Graph editor", scope: "graph", defaultBinding: "Minus" },
  { id: "graph.fit", label: "Fit workflow", group: "Graph editor", scope: "graph", defaultBinding: "KeyF" },
];

const DEFAULT_KEYBINDINGS = Object.fromEntries(
  KEYBINDING_COMMANDS.map((command) => [command.id, command.defaultBinding]),
);

export const DEFAULT_APP_SETTINGS = Object.freeze({
  version: 2,
  general: {
    autosave: true,
    defaultView: "graph",
    initialActivity: "workflows",
    checkForUpdates: true,
    archivedThreadRetention: "never",
    // Desktop notifications for replies, approvals and Rem tasks while Raticode isn't focused.
    backgroundNotices: true,
    // The count of things that need you on the dock or taskbar icon. The Rem rail badge stays either way.
    appIconBadge: true,
  },
  appearance: {
    theme: "system",
    reducedMotion: "system",
  },
  devices: {
    audioInputId: "default",
    // "toggle": press the mic once to start and again to stop. "hold": listen while held.
    dictationMode: "toggle",
    // Send the message as soon as dictation finishes, for hands-free use.
    dictationAutoSend: false,
    // The "Dictate to Rem from any app" shortcut works outside Raticode. Off by default.
    dictateAnywhere: false,
    // Rem can be shown a screenshot, taken only when you ask, for one message. Off by default.
    screenContext: false,
  },
  editor: {
    autosaveDelay: 1000,
    fontSize: 13,
    lineHeight: 20,
    markdownDefault: "preview",
    htmlDefault: "preview",
    minimap: true,
    tabSize: 2,
    wordWrap: false,
  },
  browser: {
    // The web browser for web tabs and Rem's tabs: Raticode's own engine, or
    // a Firefox or Chrome that Raticode runs without a window and streams into tabs.
    engine: "raticode",
    // Which of Raticode's own browsers opens links and web pages that other
    // apps hand over when Raticode is the computer's default browser.
    externalEngine: "raticode",
    homepage: RATICODE_BROWSER_HOME,
    searchUrl: "https://www.google.com/search?q={query}",
    // Where Rem's Browser tool opens pages. Keep in sync with BROWSER_TARGETS
    // in src/gofer/core/prompt_envelope.py.
    agentBrowser: "raticode",
    // Rem browses in its own profile. These sites share the user's sign-ins.
    remSignInSites: [],
    // Empty means any site; blocked sites always win.
    remAllowedSites: [],
    remBlockedSites: [],
    // When Rem must ask before submitting forms or running page scripts.
    remConfirm: "signed-in",
    remEvaluate: true,
    remDownloads: "block",
    askWhereToSave: false,
    // Background tabs give their memory back after this many minutes; 0 keeps them.
    discardAfterMinutes: 30,
  },
  terminal: {
    shell: "system",
    cursorBlink: true,
    fontSize: 12.5,
    lineHeight: 1.25,
    scrollback: 5000,
  },
  assistant: {
    defaultScope: "current-directory",
    avatarEnabled: true,
    avatarAnimated: true,
    runningTaskUpdates: "important",
    autoHideThoughts: true,
    // 0 lets the backend size these to this computer's cores and memory.
    maxWorkers: 0,
    commandSlotsEnabled: true,
    testSlots: 0,
    buildSlots: 0,
    browserSlots: 0,
    resources: { ...DEFAULT_REM_RESOURCES },
    effort: "",
    model: "",
    provider: "codex",
    // Background RT Computer Use and Rem's own chat can each follow the
    // thread defaults (empty provider) or choose their own provider, model and effort.
    computerProvider: "",
    computerModel: "",
    computerEffort: "",
    // Minutes of silence before live voice turns the microphone off, or "never".
    computerQuiet: DEFAULT_COMPUTER_QUIET,
    // RT Computer Use's wake word: off by default; the phrase that starts live voice.
    computerWakeWordOn: false,
    computerWakeWord: DEFAULT_WAKE_WORD,
    chatProvider: "",
    chatModel: "",
    chatEffort: "",
    // The account each provider's threads, tasks and replies use, by provider ID
    // (claude_code, ...): "" is the default sign-in, a name is one account, "auto"
    // lets Rem pick by usage headroom. Replaces the Claude-only claudeAccount.
    providerAccounts: {},
  },
  memory: { reportFormat: "md", reportThemes: DEFAULT_REPORT_THEMES, archiveFolder: "", archivePurgeDays: "never", secondBrainEnabled: false, secondBrainRoot: "", secondBrainFormat: "md", secondBrainTheme: "auto" },
  layout: {
    assistantPaneWidth: 380,
    bottomPanelHeight: 300,
    graphInspectorWidth: 340,
    workflowPaneWidth: 272,
    // Which window edge each side pane docks to. Panes on the same edge keep
    // the project pane outermost, next to the window border.
    projectPaneSide: "left",
    assistantPaneSide: "right",
    // "rem" shows Rem's own chat in the side pane in place of threads.
    assistantPaneContent: "threads",
    // "editor" opens terminals as a tab beside files instead of in the panel.
    terminalLocation: "panel",
    projectPaneAtStartup: true,
    assistantPaneAtStartup: true,
    bottomPanelAtStartup: "collapsed",
    // Narrower windows show one side pane at a time. 0 never does.
    compactWidth: 1000,
  },
  plugins: DEFAULT_PLUGIN_SETTINGS,
  keybindings: DEFAULT_KEYBINDINGS,
});

export function loadAppSettings(storage = globalThis.window?.localStorage) {
  let stored;
  try {
    stored = brandCompat.readBrandedStorage(storage, SETTINGS_STORAGE_KEY);
  } catch {
    return migrateLegacySettings(defaultSettingsSnapshot(), storage);
  }
  if (!stored) return migrateLegacySettings(defaultSettingsSnapshot(), storage);
  try {
    return normalizeAppSettings(JSON.parse(stored));
  } catch {
    return migrateLegacySettings(defaultSettingsSnapshot(), storage);
  }
}

export function saveAppSettings(settings, storage) {
  const normalized = normalizeAppSettings(settings);
  try {
    if (storage === undefined) storage = globalThis.window?.localStorage;
    storage.setItem(SETTINGS_STORAGE_KEY, JSON.stringify(normalized));
    return true;
  } catch {
    return false;
  }
}

export function normalizeAppSettings(value = {}) {
  const settings = mergeSettings(defaultSettingsSnapshot(), value);
  const storedVersion = Number(value?.version) || 1;
  settings.version = 2;
  settings.assistant.defaultScope = enumValue(settings.assistant.defaultScope, ["current-directory", "global"], "current-directory");
  settings.assistant.avatarEnabled = settings.assistant.avatarEnabled !== false;
  settings.assistant.avatarAnimated = settings.assistant.avatarAnimated !== false;
  settings.assistant.runningTaskUpdates = enumValue(settings.assistant.runningTaskUpdates, ["important", "hourly", "stuck", "never"], "important");
  settings.assistant.autoHideThoughts = settings.assistant.autoHideThoughts !== false;
  settings.assistant.resources = snapshotRemResources(settings.assistant.resources);
  settings.assistant.maxWorkers = Math.round(boundedNumber(settings.assistant.maxWorkers, 0, 16, 0));
  settings.assistant.commandSlotsEnabled = settings.assistant.commandSlotsEnabled !== false;
  for (const key of ["testSlots", "buildSlots", "browserSlots"]) {
    settings.assistant[key] = Math.round(boundedNumber(settings.assistant[key], 0, 16, 0));
  }
  settings.general.autosave = settings.general.autosave !== false;
  settings.general.initialActivity = enumValue(value?.general?.initialActivity, ["rem", "workflows", "files", "search", "source-control", "kanban", "posts", "second-brain"], value?.general?.defaultView === "code" ? "files" : "workflows");
  // Retain the old field for older installations reading these settings.
  settings.general.defaultView = settings.general.initialActivity === "workflows" ? "graph" : "code";
  settings.general.checkForUpdates = settings.general.checkForUpdates !== false;
  settings.general.backgroundNotices = settings.general.backgroundNotices !== false;
  settings.general.appIconBadge = settings.general.appIconBadge !== false;
  settings.general.archivedThreadRetention = enumValue(String(settings.general.archivedThreadRetention), ARCHIVE_RETENTION_OPTIONS.map(([id]) => id), "never");
  settings.appearance.theme = enumValue(settings.appearance.theme, ["system", "light", "dark"], "system");
  settings.appearance.reducedMotion = enumValue(settings.appearance.reducedMotion, ["system", "on", "off"], "system");
  settings.devices.audioInputId = safeString(settings.devices.audioInputId, "default", 512) || "default";
  settings.devices.dictationMode = enumValue(settings.devices.dictationMode, ["toggle", "hold"], "toggle");
  settings.devices.dictationAutoSend = settings.devices.dictationAutoSend === true;
  settings.devices.dictateAnywhere = settings.devices.dictateAnywhere === true;
  settings.devices.screenContext = settings.devices.screenContext === true;
  settings.editor.autosaveDelay = boundedNumber(settings.editor.autosaveDelay, 250, 10000, 1000);
  settings.editor.fontSize = boundedNumber(settings.editor.fontSize, 10, 24, 13);
  settings.editor.lineHeight = boundedNumber(settings.editor.lineHeight, 14, 40, 20);
  settings.editor.markdownDefault = enumValue(settings.editor.markdownDefault, ["preview", "edit"], "preview");
  settings.editor.htmlDefault = enumValue(settings.editor.htmlDefault, ["preview", "edit"], "preview");
  settings.editor.minimap = settings.editor.minimap !== false;
  settings.editor.tabSize = boundedNumber(settings.editor.tabSize, 1, 8, 2);
  settings.editor.wordWrap = settings.editor.wordWrap === true;
  settings.browser.homepage = safeString(
    storedVersion < 2 && settings.browser.homepage === "about:blank"
      ? RATICODE_BROWSER_HOME
      : brandCompat.canonicalHomeUrl(settings.browser.homepage),
    RATICODE_BROWSER_HOME,
    2048,
  );
  settings.browser.searchUrl = searchUrlValue(settings.browser.searchUrl);
  settings.browser.engine = webBrowserEngine(settings.browser.engine);
  settings.browser.externalEngine = enumValue(settings.browser.externalEngine, ["raticode", "gecko"], "raticode");
  settings.browser.agentBrowser = enumValue(settings.browser.agentBrowser, ["raticode", "external", "external-headless"], "raticode");
  // Recover usable sites from older settings. New edits must pass as a whole.
  for (const key of SITE_LIST_KEYS) {
    settings.browser[key] = [...new Set(siteListHosts(settings.browser[key]).filter(Boolean))].slice(0, SITE_LIST_LIMIT);
  }
  settings.browser.remConfirm = enumValue(settings.browser.remConfirm, ["signed-in", "always", "never"], "signed-in");
  settings.browser.remEvaluate = settings.browser.remEvaluate !== false;
  settings.browser.remDownloads = enumValue(settings.browser.remDownloads, ["block", "allow"], "block");
  settings.browser.askWhereToSave = settings.browser.askWhereToSave === true;
  settings.browser.discardAfterMinutes = Math.round(boundedNumber(settings.browser.discardAfterMinutes, 0, 1440, 30));
  settings.terminal.cursorBlink = settings.terminal.cursorBlink !== false;
  settings.terminal.fontSize = boundedNumber(settings.terminal.fontSize, 8, 28, 12.5);
  settings.terminal.lineHeight = boundedNumber(settings.terminal.lineHeight, 1, 2, 1.25);
  settings.terminal.shell = enumValue(settings.terminal.shell, ["system", "bash", "zsh"], "system");
  settings.terminal.scrollback = boundedNumber(settings.terminal.scrollback, 100, 100000, 5000);
  settings.memory.reportThemes = normalizeReportThemes(value?.memory?.reportThemes, value?.memory?.secondBrainTheme);
  settings.memory.reportFormat = reportOutputFormat(value?.memory);
  settings.memory.secondBrainEnabled = settings.memory.secondBrainEnabled === true;
  settings.memory.secondBrainTheme = enumValue(settings.memory.secondBrainTheme, REPORT_THEMES.map((theme) => theme.id), "auto");
  settings.memory.secondBrainFormat = enumValue(settings.memory.secondBrainFormat, ["md", "html"], "md");
  settings.memory.archiveFolder = safeString(settings.memory.archiveFolder, "", 4096);
  settings.memory.archivePurgeDays = enumValue(String(settings.memory.archivePurgeDays), ARCHIVE_PURGE_OPTIONS.map(([id]) => id), "never");
  settings.memory.secondBrainRoot = safeString(settings.memory.secondBrainRoot, "", 4096);
  settings.assistant.provider = safeString(settings.assistant.provider, "codex", 80);
  settings.assistant.model = safeString(settings.assistant.model, "", 160);
  settings.assistant.effort = safeString(settings.assistant.effort, "", 80);
  settings.assistant.computerProvider = safeString(settings.assistant.computerProvider, "", 80);
  settings.assistant.computerModel = safeString(settings.assistant.computerModel, "", 160);
  settings.assistant.computerEffort = safeString(settings.assistant.computerEffort, "", 80);
  settings.assistant.computerQuiet = computerQuietValue(settings.assistant.computerQuiet);
  settings.assistant.computerWakeWordOn = settings.assistant.computerWakeWordOn === true;
  settings.assistant.computerWakeWord = wakeWordValue(settings.assistant.computerWakeWord);
  settings.assistant.chatProvider = safeString(settings.assistant.chatProvider, "", 80);
  settings.assistant.chatModel = safeString(settings.assistant.chatModel, "", 160);
  settings.assistant.chatEffort = safeString(settings.assistant.chatEffort, "", 80);
  settings.assistant.providerAccounts = providerAccountsValue(settings.assistant.providerAccounts, settings.assistant.claudeAccount);
  delete settings.assistant.claudeAccount;
  settings.layout.workflowPaneWidth = boundedNumber(settings.layout.workflowPaneWidth, 240, 420, 272);
  settings.layout.assistantPaneWidth = boundedNumber(settings.layout.assistantPaneWidth, 300, 520, 380);
  settings.layout.bottomPanelHeight = boundedNumber(settings.layout.bottomPanelHeight, 140, 480, 300);
  settings.layout.graphInspectorWidth = boundedNumber(settings.layout.graphInspectorWidth, 280, 520, 340);
  settings.layout.projectPaneSide = enumValue(settings.layout.projectPaneSide, ["left", "right"], "left");
  settings.layout.assistantPaneSide = enumValue(settings.layout.assistantPaneSide, ["left", "right"], "right");
  settings.layout.assistantPaneContent = enumValue(settings.layout.assistantPaneContent, ["threads", "rem"], "threads");
  settings.layout.terminalLocation = enumValue(settings.layout.terminalLocation, ["panel", "editor"], "panel");
  settings.layout.projectPaneAtStartup = settings.layout.projectPaneAtStartup !== false;
  settings.layout.assistantPaneAtStartup = settings.layout.assistantPaneAtStartup !== false;
  settings.layout.bottomPanelAtStartup = enumValue(settings.layout.bottomPanelAtStartup, ["collapsed", "problems", "timeline", "runs", "terminal"], "collapsed");
  settings.layout.compactWidth = Math.round(boundedNumber(settings.layout.compactWidth, 0, 2000, 1000));
  // Read the stored value, not the merged defaults, so older plugin settings
  // without Feature Preview choices are recognized and migrated.
  settings.plugins = normalizePluginSettings(value?.plugins);
  settings.keybindings = normalizeKeybindings(settings.keybindings);
  return settings;
}

// Rem's worker and command slot limits, in the shape the backend validates.
export function commandSlotSettings(assistant = {}) {
  return { enabled: assistant.commandSlotsEnabled !== false, maxWorkers: assistant.maxWorkers || 0,
    test: assistant.testSlots || 0, build: assistant.buildSlots || 0, browser: assistant.browserSlots || 0 };
}

export function updateSetting(settings, path, value) {
  const normalizedPath = String(path);
  const separatorIndex = normalizedPath.indexOf(".");
  const section = separatorIndex < 0 ? "" : normalizedPath.slice(0, separatorIndex);
  const key = separatorIndex < 0 ? "" : normalizedPath.slice(separatorIndex + 1);
  if (!section || !key || !(section in DEFAULT_APP_SETTINGS)) return settings;
  if (section === "browser" && SITE_LIST_KEYS.includes(key) && siteListError(value)) return settings;
  return normalizeAppSettings({
    ...settings,
    [section]: { ...settings[section], [key]: value },
  });
}

export function settingBinding(settings, commandId) {
  return settings?.keybindings?.[commandId]
    ?? DEFAULT_APP_SETTINGS.keybindings[commandId]
    ?? "";
}

// Chords are supported only by the application dispatcher. Other scopes record
// one gesture and migrate previously accepted, unusable chords to their defaults.
export const CHORD_COMMAND_IDS = new Set([
  "palette.commands", "palette.quickOpen", "settings.open", "file.open", "project.open", "browser.open", "browser.reopenClosedTab", "view.graph", "view.code",
  "view.toggleProjectPane", "view.toggleAssistantPane", "view.reloadWindow", "workflow.run", "voice.dictate", "voice.computer",
]);

export function normalizedBinding(binding, platform = globalThis.navigator?.platform ?? "") {
  const mac = /Mac|iPhone|iPad/i.test(platform);
  return String(binding).trim().split(/\s+/).filter(Boolean).map(segment => {
    const parts = segment.split("+").filter(Boolean);
    const key = parts.pop();
    const modifiers = [...new Set(parts.map(part => part === "Mod" ? (mac ? "Meta" : "Ctrl") : part))].sort();
    return [...modifiers, key === "Backspace" ? "Delete" : key].join("+");
  }).join(" ");
}

export function keybindingConflictIds(settings, commandId, binding = settingBinding(settings, commandId), platform = globalThis.navigator?.platform ?? "") {
  if (!binding) return [];
  const command = KEYBINDING_COMMANDS.find((item) => item.id === commandId);
  if (!command) return [];
  return KEYBINDING_COMMANDS.filter((candidate) => (
    candidate.id !== commandId
    && (() => {
      const left = normalizedBinding(binding, platform);
      const right = normalizedBinding(settingBinding(settings, candidate.id), platform);
      return right && (left === right || left.startsWith(`${right} `) || right.startsWith(`${left} `));
    })()
    // A system-wide key takes the keys before Raticode sees them, so it clashes with everything.
    && (["global", "system"].includes(candidate.scope) || ["global", "system"].includes(command.scope) || candidate.scope === command.scope)
  )).map((candidate) => candidate.id);
}

export function matchesCommand(event, settings, commandId, platform = globalThis.navigator?.platform ?? "") {
  const binding = settingBinding(settings, commandId);
  return matchesKeybinding(event, binding, platform)
    || (commandId === "editor.find" && binding === "Mod+KeyF"
      && /Mac|iPhone|iPad/i.test(platform) && matchesKeybinding(event, "Ctrl+KeyF", platform))
    || (commandId === "graph.redo" && binding === "Mod+Shift+KeyZ"
      && /^Win/i.test(platform) && matchesKeybinding(event, "Ctrl+KeyY", platform));
}

// Windows reports AltGr as Ctrl+Alt, so on layouts such as Hungarian AltGr+V types "@"
// and arrives as Ctrl+Alt+V. A key that types a symbol is typing, never a shortcut.
export function typesAltGraphCharacter(event, platform = globalThis.navigator?.platform ?? "") {
  if (/Mac|iPhone|iPad/i.test(platform)) return false;
  if (event.getModifierState?.("AltGraph")) return true;
  if (!event.ctrlKey || !event.altKey) return false;
  const key = String(event.key ?? "");
  return /^Key[A-Z]$/.test(eventCode(event)) && [...key].length === 1 && !/\p{L}/u.test(key);
}

export function matchesKeybinding(event, binding, platform = globalThis.navigator?.platform ?? "") {
  if (!binding || event.repeat || /\s/.test(String(binding).trim())) return false;
  if (typesAltGraphCharacter(event, platform)) return false;
  const parts = String(binding).split("+").filter(Boolean);
  const code = parts.at(-1);
  const modifiers = new Set(parts.slice(0, -1));
  const mac = /Mac|iPhone|iPad/i.test(platform);
  const primary = mac ? Boolean(event.metaKey) : Boolean(event.ctrlKey);
  if (modifiers.has("Mod") && !primary) return false;
  const explicitCtrl = Boolean(event.ctrlKey && !(!mac && modifiers.has("Mod")));
  const explicitMeta = Boolean(event.metaKey && !(mac && modifiers.has("Mod")));
  if (modifiers.has("Ctrl") !== explicitCtrl) return false;
  if (modifiers.has("Meta") !== explicitMeta) return false;
  if (modifiers.has("Alt") !== Boolean(event.altKey)) return false;
  const allowShiftedEqual = code === "Equal" && !modifiers.has("Shift");
  if (!allowShiftedEqual && modifiers.has("Shift") !== Boolean(event.shiftKey)) return false;
  const pressedCode = eventCode(event);
  if (code === "Delete" && pressedCode === "Backspace") return true;
  return pressedCode === code;
}

export function eventToKeybinding(event) {
  const code = eventCode(event);
  if (!code || ["ControlLeft", "ControlRight", "ShiftLeft", "ShiftRight", "AltLeft", "AltRight", "MetaLeft", "MetaRight"].includes(code)) {
    return "";
  }
  const mac = /Mac|iPhone|iPad/i.test(globalThis.navigator?.platform ?? "");
  const parts = [];
  if ((mac && event.metaKey) || (!mac && event.ctrlKey)) parts.push("Mod");
  else {
    if (event.ctrlKey) parts.push("Ctrl");
    if (event.metaKey) parts.push("Meta");
  }
  if (event.altKey) parts.push("Alt");
  if (event.shiftKey && !(code === "Equal" && event.key === "+")) parts.push("Shift");
  parts.push(code);
  return parts.join("+");
}

export function formatKeybinding(binding, platform = globalThis.navigator?.platform ?? "") {
  if (!binding) return "Unassigned";
  const mac = /Mac|iPhone|iPad/i.test(platform);
  const labels = {
    Alt: mac ? "Option" : "Alt",
    Backquote: "`",
    Backspace: "Backspace",
    Comma: ",",
    Ctrl: "Ctrl",
    Delete: "Delete",
    Enter: "Enter",
    Equal: "+",
    Meta: mac ? "Command" : "Meta",
    Minus: "-",
    Mod: mac ? "Command" : "Ctrl",
    Shift: "Shift",
    Slash: "/",
  };
  return String(binding).split(" ").filter(Boolean).map((segment) => (
    segment.split("+").map((part) => (
      labels[part] ?? part.replace(/^Key/, "").replace(/^Digit/, "")
    )).join("+")
  )).join(", ");
}

export function resolvedTheme(settings, prefersDark = false) {
  const choice = settings?.appearance?.theme ?? "system";
  return choice === "system" ? (prefersDark ? "dark" : "light") : choice;
}

export function reducedMotionEnabled(settings, systemPreference = false) {
  const choice = settings?.appearance?.reducedMotion ?? "system";
  if (choice === "on") return true;
  if (choice === "off") return false;
  return systemPreference;
}

export function defaultSettingsSnapshot() {
  return cloneJson(DEFAULT_APP_SETTINGS);
}

function mergeSettings(base, value) {
  if (!value || typeof value !== "object") return base;
  for (const section of Object.keys(base)) {
    if (section === "version") continue;
    if (!value[section] || typeof value[section] !== "object") continue;
    base[section] = { ...base[section], ...value[section] };
  }
  return base;
}

function migrateLegacySettings(settings, storage) {
  try {
    const legacyTheme = storage?.getItem("gofer-ui-theme");
    if (legacyTheme === "dark" || legacyTheme === "light") settings.appearance.theme = legacyTheme;
  } catch {
    // Ignore unavailable legacy storage.
  }
  return settings;
}

function normalizeKeybindings(value) {
  const bindings = { ...DEFAULT_KEYBINDINGS };
  if (!value || typeof value !== "object") return bindings;
  for (const command of KEYBINDING_COMMANDS) {
    if (typeof value[command.id] === "string") {
      const binding = value[command.id].trim();
      const segments = binding.split(/\s+/).filter(Boolean);
      if (segments.length <= 1 || (segments.length === 2 && CHORD_COMMAND_IDS.has(command.id))) bindings[command.id] = binding;
    }
  }
  return bindings;
}

function enumValue(value, values, fallback) {
  return values.includes(value) ? value : fallback;
}

function boundedNumber(value, minimum, maximum, fallback) {
  const number = Number(value);
  if (!Number.isFinite(number)) return fallback;
  return Math.min(maximum, Math.max(minimum, number));
}

const PROVIDER_ID = /^[a-z][a-z0-9_]{0,39}$/;

// One account choice per provider. An older claudeAccount value (the first,
// Claude-only setting, or a phone change made with its key) becomes claude_code's.
export function providerAccountsValue(value, legacyClaudeAccount) {
  const accounts = {};
  if (value && typeof value === "object" && !Array.isArray(value)) {
    for (const [provider, name] of Object.entries(value).slice(0, 20)) {
      if (PROVIDER_ID.test(provider) && typeof name === "string") accounts[provider] = name.slice(0, 128);
    }
  }
  if (typeof legacyClaudeAccount === "string") accounts.claude_code = legacyClaudeAccount.slice(0, 128);
  return accounts;
}

/**
 * Rem's account setting after an account is renamed or removed in Settings > Providers:
 * a setting that named it follows the new name, or goes back to the default sign-in.
 * Returns the same settings when nothing names the account.
 */
export function followRenamedAccount(settings, { provider, from, to }) {
  const accounts = settings?.assistant?.providerAccounts;
  if (!accounts || !provider || !from || accounts[provider] !== from) return settings;
  return updateSetting(settings, "assistant.providerAccounts", { ...accounts, [provider]: to || "" });
}

function safeString(value, fallback, maxLength) {
  return typeof value === "string" ? value.trim().slice(0, maxLength) : fallback;
}

const SITE_LIST_KEYS = ["remSignInSites", "remAllowedSites", "remBlockedSites"];
const SITE_LIST_LIMIT = 200;

// Keep a slot for every entry so the field can point to errors without echoing
// pasted addresses that may contain credentials.
function siteListHosts(value) {
  const items = Array.isArray(value) ? value : String(value ?? "").split(/[\s,]+/).filter(Boolean);
  return items.map((item) => {
    if (typeof item !== "string") return "";
    const input = item.trim().toLowerCase();
    // A wildcard belongs to a bare host. Consume at most one prefix so
    // "*.https://example.com" fails the host and port check below.
    const scheme = input.match(/^https?:\/\//)?.[0];
    const address = scheme ? input.slice(scheme.length) : input.replace(/^\*\./, "");
    // A missing colon (https//) or an empty port (ftp:/path) can otherwise
    // turn the scheme into a hostname when URL parses the prefixed address.
    if (!scheme && /^(?:[a-z][a-z\d+.-]*\/\/|https?\/)/.test(address)) return "";
    const [authority] = address.split(/[/?#]/, 1);
    if (!/^(?:\[[a-f\d:.]+\]|[^:@\\]+)(?::\d+)?$/.test(authority)) return "";
    try {
      const url = new URL(`https://${address}`);
      const host = url.hostname.replace(/\.$/, "");
      if (host.startsWith("[")) return host; // Keep IPv6 parseable on reload.
      return /^[a-z\d.-]+$/.test(host) && !host.startsWith(".") && !host.includes("..") ? host : "";
    } catch {
      return "";
    }
  });
}

export function siteListError(value) {
  const hosts = siteListHosts(value);
  if (!Array.isArray(value) && (typeof value !== "string" || (!hosts.length && value.trim()))) {
    return "Enter a site or leave the field blank to clear the list.";
  }
  const invalid = [];
  hosts.forEach((host, index) => {
    if (host.startsWith("[")) return;
    const badLabel = host.split(".").some(label =>
      !label || label.length > 63 || label.startsWith("-") || label.endsWith("-")
    );
    if (host.length > 253 || badLabel) invalid.push(index + 1);
  });
  if (invalid.length) {
    const entries = invalid.length === 1 ? "entry" : "entries";
    return `Check ${entries} ${invalid.join(", ")}. Use a site like example.com. The saved list still applies.`;
  }
  if (new Set(hosts).size > SITE_LIST_LIMIT) return `Use at most ${SITE_LIST_LIMIT} sites. The saved list still applies.`;
  return "";
}

function searchUrlValue(value) {
  const candidate = safeString(value, DEFAULT_APP_SETTINGS.browser.searchUrl, 2048);
  return candidate.includes("{query}") ? candidate : DEFAULT_APP_SETTINGS.browser.searchUrl;
}

function eventCode(event) {
  if (event.code) return event.code;
  const key = String(event.key ?? "");
  if (/^[a-z]$/i.test(key)) return `Key${key.toUpperCase()}`;
  if (/^\d$/.test(key)) return `Digit${key}`;
  return {
    ",": "Comma",
    "/": "Slash",
    "`": "Backquote",
    "+": "Equal",
    "=": "Equal",
    "-": "Minus",
  }[key] ?? key;
}
