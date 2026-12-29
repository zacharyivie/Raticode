const { contextBridge, ipcRenderer, webFrame, webUtils } = require("electron");

const API_BASE_URL_ARG = "--gofer-api-base-url=";
const DEFAULT_API_BASE_URL = "http://127.0.0.1:8765";
const LOCAL_HOSTNAMES = new Set(["127.0.0.1", "localhost", "[::1]", "::1"]);

// Capture pre-upgrade history before any page script runs. This capability stays
// in the isolated world and is never part of the public desktop bridge.
const migrationArgument = process.argv.find((value) => value.startsWith("--gofer-legacy-project-migration="));
if (migrationArgument) {
  const token = migrationArgument.slice("--gofer-legacy-project-migration=".length);
  let recentProjects = null;
  let unavailable = false;
  try { recentProjects = globalThis.window.localStorage.getItem("gofer.recentProjects"); }
  catch { unavailable = true; }
  ipcRenderer.sendSync("gofer:migrate-legacy-projects", { token, recentProjects, unavailable });
}

function readApiBaseUrl() {
  const arg = process.argv.find((value) => value.startsWith(API_BASE_URL_ARG));
  const value = arg ? arg.slice(API_BASE_URL_ARG.length) : DEFAULT_API_BASE_URL;

  return isSafeLocalHttpUrl(value) ? value : DEFAULT_API_BASE_URL;
}

function isSafeLocalHttpUrl(value) {
  try {
    const url = new URL(value);
    return (
      (url.protocol === "http:" || url.protocol === "https:") &&
      LOCAL_HOSTNAMES.has(url.hostname)
    );
  } catch {
    return false;
  }
}

// The backend's last failed status, kept from before the page subscribes; any later
// step (a restart that reached ready) clears it.
let lastBackendFailure = null;
ipcRenderer.on("gofer:backend-restart", (_event, status) => {
  lastBackendFailure = status?.step === "failed" ? status : null;
});

contextBridge.exposeInMainWorld("goferApiBaseUrl", readApiBaseUrl());
// Which data the backend serves, as a short hash: saved page copies are kept per data folder.
const dataFolderKeyArg = process.argv.find((value) => value.startsWith("--gofer-data-folder-key="));
const dataFolderKey = dataFolderKeyArg ? dataFolderKeyArg.slice("--gofer-data-folder-key=".length) : "";
contextBridge.exposeInMainWorld("goferDataFolderKey", /^[0-9a-f]{16}$/.test(dataFolderKey) ? dataFolderKey : "");
const pathGrants = new Map();

function rememberPathGrant(payload) {
  if (!payload || typeof payload !== "object") return payload;
  if (typeof payload.path === "string" && typeof payload.grantId === "string") {
    pathGrants.set(payload.path, payload.grantId);
  }
  if (typeof payload.directory === "string" && typeof payload.grantId === "string") {
    pathGrants.set(payload.directory, payload.grantId);
  }
  if (Array.isArray(payload.entries)) {
    for (const entry of payload.entries) {
      rememberPathGrant(entry);
    }
  }
  if (Array.isArray(payload.worktrees)) {
    for (const worktree of payload.worktrees) {
      rememberPathGrant(worktree);
    }
  }
  return payload;
}

function stripGrantIds(value) {
  if (Array.isArray(value)) {
    return value.map((item) => stripGrantIds(item));
  }
  if (!value || typeof value !== "object") {
    return value;
  }

  const clean = {};
  const hasPathGrant = typeof value.path === "string" || typeof value.directory === "string";
  for (const [key, item] of Object.entries(value)) {
    if (hasPathGrant && key === "grantId") continue;
    clean[key] = stripGrantIds(item);
  }
  return clean;
}

function grantForPath(targetPath) {
  if (typeof targetPath !== "string") return "";
  const target = normalizeGrantPath(targetPath);
  let selectedGrantId = "";
  let selectedRootLength = -1;
  for (const [rootPath, grantId] of pathGrants.entries()) {
    const root = normalizeGrantPath(rootPath);
    if (!root) continue;
    const matchesRoot = target === root || target.startsWith(root.endsWith("/") ? root : `${root}/`);
    if (matchesRoot && root.length > selectedRootLength) {
      selectedGrantId = grantId;
      selectedRootLength = root.length;
    }
  }
  return selectedGrantId;
}

function normalizeGrantPath(targetPath) {
  let value = String(targetPath ?? "").trim();
  const windows = process.platform === "win32";
  if (windows) value = value.replace(/\\/g, "/").toLowerCase();
  const prefix = value.startsWith("//") && windows ? "//" : value.startsWith("/") ? "/" : "";
  const segments = [];
  for (const segment of value.split("/")) {
    if (!segment || segment === ".") continue;
    if (segment === "..") { if (segments.length) segments.pop(); }
    else segments.push(segment);
  }
  return prefix + segments.join("/");
}

async function invokeDesktop(channel, payload = {}) {
  const result = await ipcRenderer.invoke(channel, payload);
  rememberPathGrant(result);
  return stripGrantIds(result);
}

contextBridge.exposeInMainWorld("goferDesktop", {
  apiSession: () => invokeDesktop("gofer:api-session"),
  clipboard: { readText: () => invokeDesktop("gofer:clipboard-read") },
  editFocused: (action) => invokeDesktop("gofer:edit-focused", { action }),
  computerVoice: {
    update: (action, id, threadId, interruption, message) => invokeDesktop("gofer:computer-voice", { action, id, threadId, interruption, message }),
    onState: (callback) => subscribeToChannel("gofer:computer-voice-state", callback),
    // The paired phone: its audio, Talk and wake word taps, and what the window can do for it.
    onPhone: (callback) => subscribeToChannel("gofer:computer-phone", callback),
    phoneReady: (state) => invokeDesktop("gofer:computer-phone-ready", state),
    // An instruction Rem handed to RT Computer Use while no live voice session was on.
    onInstruction: (callback) => subscribeToChannel("gofer:computer-instruction", callback),
    // Whether the window started RT Computer Use's thread for that instruction, and why not.
    instructionResult: (answer) => invokeDesktop("gofer:computer-instruction-result", answer),
    // The thread started for that instruction ended a turn: whether Rem sends it back to work.
    // [how]: { stopped, failed, error, taken } — how the turn ended when it didn't finish.
    turnEnded: (threadId, reply, how = {}) => invokeDesktop("gofer:computer-turn-ended", { ...how, threadId, reply }),
  },
  // Dictate to Rem from any app: the system-wide shortcut, its status and the overlay.
  globalDictation: {
    configure: (options) => invokeDesktop("gofer:global-dictation-configure", options),
    report: (state) => invokeDesktop("gofer:global-dictation-report", state),
    suspend: (suspended) => invokeDesktop("gofer:global-dictation-suspend", { suspended }),
    // Asks a Wayland desktop again after its shortcut prompt was declined.
    retry: () => invokeDesktop("gofer:global-dictation-retry"),
    onTrigger: (callback) => {
      const listener = (_event, message) => callback(message);
      ipcRenderer.on("gofer:global-dictation", listener);
      return () => ipcRenderer.removeListener("gofer:global-dictation", listener);
    },
  },
  // The count of things that need you on the app icon (app-badge.cjs).
  appIconBadge: { update: ({ count, show }) => invokeDesktop("gofer:app-badge", { count, show }) },
  // Workflow shortcuts: system-wide keys that run a workflow. The backend keeps the list;
  // sync registers it again after a change and returns each key's status.
  workflowShortcuts: {
    sync: () => invokeDesktop("gofer:workflow-shortcuts-sync"),
    suspend: (suspended) => invokeDesktop("gofer:workflow-shortcuts-suspend", { suspended }),
    onEvent: (callback) => {
      const listener = (_event, message) => callback(message);
      ipcRenderer.on("gofer:workflow-shortcuts", listener);
      return () => ipcRenderer.removeListener("gofer:workflow-shortcuts", listener);
    },
  },
  // Show Rem your screen: one screenshot for one Rem message, only when asked.
  screenContext: {
    configure: (options) => invokeDesktop("gofer:screen-context-configure", options),
    sources: () => invokeDesktop("gofer:screen-context-sources"),
    // Straight through: the picture's bytes must not go through stripGrantIds.
    capture: (sourceId = "") => ipcRenderer.invoke("gofer:screen-context-capture", { sourceId }),
    openPrivacySettings: () => invokeDesktop("gofer:screen-context-privacy"),
  },
  onPrepareLifecycle: (callback) => {
    const listener = async (_event, request) => {
      let approved = false;
      try { approved = await callback(request); } catch { /* Keep the window open. */ }
      await invokeDesktop("gofer:prepare-lifecycle-result", { requestId: request.requestId, approved });
    };
    ipcRenderer.on("gofer:prepare-lifecycle", listener);
    void invokeDesktop("gofer:prepare-lifecycle-result", { requestId: "renderer-ready", ready: true });
    return () => {
      ipcRenderer.removeListener("gofer:prepare-lifecycle", listener);
      void invokeDesktop("gofer:prepare-lifecycle-result", { requestId: "renderer-ready", ready: false });
    };
  },
  // Each step of a backend restart that keeps this window: stopping, starting, ready or
  // failed. A failure sent before the page subscribed (a backend that didn't start at
  // launch, while the app was still mounting) is handed to the new subscriber first.
  onBackendRestart: (callback) => {
    const listener = (_event, status) => callback(status);
    ipcRenderer.on("gofer:backend-restart", listener);
    if (lastBackendFailure) callback(lastBackendFailure);
    return () => ipcRenderer.removeListener("gofer:backend-restart", listener);
  },
  developer: {
    info: () => invokeDesktop("gofer:developer-info"),
    action: (action) => invokeDesktop("gofer:developer-action", { action }),
    entries: (options = {}) => invokeDesktop("gofer:developer-log", options),
    log: (message, level) => invokeDesktop("gofer:renderer-log", { message, level }),
  },
  features: {
    get: () => invokeDesktop("gofer:feature-preview"),
    set: (id, enabled) => invokeDesktop("gofer:set-feature-preview", { id, enabled }),
  },
  rem: {
    reviewTaskCommand: (messageId, command) => invokeDesktop("gofer:review-task-command", { messageId, command }),
    settings: () => invokeDesktop("gofer:rem-settings"),
    configure: (key, value) => invokeDesktop("gofer:configure-rem", { key, value, grantId: typeof value === "string" ? grantForPath(value) : "" }),
    archive: (thread, messages, deleted = false) => invokeDesktop("gofer:archive-rem", { thread, messages, deleted }),
    forget: (threadIds) => invokeDesktop("gofer:forget-rem", { threadIds }),
    purge: (threadIds) => invokeDesktop("gofer:purge-rem", { threadIds }),
  },
  getDataDir: () => ipcRenderer.invoke("gofer:get-data-dir"),
  appearance: {
    setZoomFactor: (value) => {
      const factor = Number.isFinite(value) ? Math.min(1.5, Math.max(0.8, value)) : 1;
      webFrame.setZoomFactor(factor);
      void Promise.resolve(ipcRenderer.invoke("gofer:browser-owner-zoom", {})).catch(() => {});
      return factor;
    },
    // The resolved theme ("light" or "dark") that main paints its windows' backgrounds in.
    setTheme: (theme) => invokeDesktop("gofer:window-theme", { theme: theme === "light" ? "light" : "dark" }),
  },
  dataDirectory: {
    choose: async (options = {}) => {
      let selectedPath;
      try {
        selectedPath = await selectPath({
          currentPath:
            typeof options.currentPath === "string" ? options.currentPath : "",
          directoryOnly: true,
        });
      } catch {
        selectedPath = null;
      }
      if (!selectedPath) return null;
      return invokeDesktop("gofer:set-data-dir", {
        dataDir: selectedPath,
        grantId: grantForPath(selectedPath),
      });
    },
    get: () => ipcRenderer.invoke("gofer:get-data-dir"),
  },
  workspace: {
    replaceProject: (projectRoot, options = {}) => invokeDesktop("gofer:replace-project", { ...options, projectRoot, grantId: grantForPath(projectRoot) }),
    listProjectFiles: (projectRoot) => invokeDesktop("gofer:list-project-files", { projectRoot, grantId: grantForPath(projectRoot) }),
    searchProject: (projectRoot, options = {}) => invokeDesktop("gofer:search-project", { ...options, projectRoot, grantId: grantForPath(projectRoot) }),
    undoReplace: (projectRoot) => invokeDesktop("gofer:undo-replace", { projectRoot, grantId: grantForPath(projectRoot) }),
    listDirectory: (options = {}) =>
      listDirectory(options),
    openPath: (targetPath) =>
      openPath(targetPath),
    revealPath: (targetPath) =>
      revealPath(targetPath),
    missingThreadRoots: (paths) => invokeDesktop("gofer:missing-thread-roots", { paths }),
    missingRecentFiles: (paths) => invokeDesktop("gofer:missing-recent-files", { paths }),
    getPathInfo: (targetPath) =>
      getPathInfo(targetPath),
    gitRepoAction: (projectRoot, action, value) => invokeDesktop("gofer:git-repo-action", { projectRoot, action, value, grantId: grantForPath(projectRoot) }),
    gitFileAction: (projectRoot, relativePath, action) => invokeDesktop("gofer:git-file-action", { projectRoot, relativePath, action, grantId: grantForPath(projectRoot) }),
    gitChangeAction: (targetPath, action, line, projectRoot) => invokeDesktop("gofer:git-change-action", { targetPath: typeof targetPath === "string" ? targetPath : "", action, line, grantId: grantForPath(targetPath), ...openProject(projectRoot) }),
    gitSwitchBranch: (projectRoot, branch) => invokeDesktop("gofer:git-switch-branch", { projectRoot, branch, grantId: grantForPath(projectRoot) }),
    gitBranches: (projectRoot, force = false) => invokeDesktop("gofer:git-branches", { projectRoot, force, grantId: grantForPath(projectRoot) }),
    gitStatus: (projectRoot) =>
      gitStatus(projectRoot),
    gitFileBaseline: (targetPath, group, projectRoot) =>
      gitFileBaseline(targetPath, group, projectRoot),
    gitHistory: (projectRoot, options) => gitHistory(projectRoot, options),
    gitWorktrees: (projectRoot) => gitWorktrees(projectRoot),
    addWorktree: (options = {}) => addWorktree(options),
    removeWorktree: (options = {}) => removeWorktree(options),
    watchGit: (projectRoot, handlers = {}) => watchGit(projectRoot, handlers),
    pathGrantForApi: (targetPath) =>
      grantForPath(targetPath),
    grantUserPath: (targetPath) => invokeDesktop("gofer:grant-user-path", { targetPath }),
    trustProjectRoot: (targetPath) =>
      trustProjectRoot(targetPath),
    copyPath: (options = {}) =>
      copyPath(options),
    movePath: (options = {}) => invokeDesktop("gofer:move-path", {
      replace: options.replace === true,
      sourcePath: typeof options.sourcePath === "string" ? options.sourcePath : "",
      destinationPath: typeof options.destinationPath === "string" ? options.destinationPath : "",
      sourceGrantId: grantForPath(options.sourcePath),
      destinationGrantId: grantForPath(options.destinationPath),
    }),
    deletePath: (targetPath) =>
      deletePath(targetPath),
    renamePath: (options = {}) =>
      renamePath(options),
    resolveProjectFile: (selectedPath) =>
      resolveProjectFile(selectedPath),
    createFile: (options = {}) =>
      createFile(options),
    createFolder: (options = {}) =>
      createFolder(options),
    selectPath: (options = {}) =>
      selectPath(options),
  },
  textFiles: {
    openPreview: (targetPath) =>
      openMediaPreview(targetPath),
    closePreview: (id) => invokeDesktop("gofer:close-media-preview", { id: typeof id === "string" ? id : "" }),
    readPreview: (targetPath) =>
      readBinaryPreview(targetPath),
    // `within`: a page preview's folder; the desktop then reads only a picture inside it.
    readAttachment: (targetPath, options = {}) => invokeDesktop("gofer:read-attachment-file", {
      targetPath: typeof targetPath === "string" ? targetPath : "",
      ...(typeof options?.within === "string" ? { within: options.within } : {}),
      grantId: grantForPath(targetPath),
    }),
    read: (targetPath) =>
      readTextFile(targetPath),
    write: (options = {}) =>
      writeTextFile(options),
  },
  getDroppedFilePath: (file) => webUtils.getPathForFile(file) || "",
  grantDroppedPath: async (file) => {
    const targetPath = webUtils.getPathForFile(file) || "";
    if (!targetPath) return null;
    const payload = await invokeDesktop("gofer:grant-dropped-path", { targetPath });
    return payload?.path || targetPath;
  },
});

contextBridge.exposeInMainWorld("goferBrowser", {
  platform: process.platform,
  create: (options = {}) => createBrowser(options),
  adopt: (id, webContentsId, clientId = "") => browserAction(id, "adopt", {
    clientId: typeof clientId === "string" ? clientId : "",
    webContentsId: Number.isFinite(webContentsId) ? webContentsId : -1,
  }),
  back: (id) => browserAction(id, "back"),
  close: (id) => browserAction(id, "close"),
  focus: (id) => browserAction(id, "focus"),
  find: (id, text, options = {}) => browserAction(id, "find", { text, forward: options.forward !== false, newSearch: options.newSearch !== false }),
  stopFind: (id) => browserAction(id, "stop-find"),
  forward: (id) => browserAction(id, "forward"),
  goToIndex: (id, index) => browserAction(id, "go-to-index", { index: Number.isInteger(index) ? index : -1 }),
  historyEntries: (id) => browserAction(id, "history-entries"),
  home: (id) => browserAction(id, "home"),
  navigate: (id, url, options = {}) => browserAction(id, "navigate", { url, typed: options.typed === true }),
  openExternal: (id) => browserAction(id, "open-external"),
  reload: (id) => browserAction(id, "reload"),
  reloadHard: (id) => browserAction(id, "reload", { hard: true }),
  // A page that stopped answering: its stuck page process ends, then it reloads.
  recover: (id) => browserAction(id, "reload", { recover: true }),
  setPreferences: (id, preferences = {}) => browserAction(id, "set-preferences", {
    ...(preferences.applicationKeybindings
      ? { applicationKeybindings: browserKeybindings(preferences.applicationKeybindings) }
      : {}),
    openBrowserBinding: typeof preferences.openBrowserBinding === "string"
      ? preferences.openBrowserBinding.slice(0, 120)
      : "",
  }),
  stop: (id) => browserAction(id, "stop"),
  viewport: (id, width, height) => browserAction(id, "viewport", {
    height: Number.isFinite(height) ? height : 0,
    width: Number.isFinite(width) ? width : 0,
  }),
  zoom: (id, direction) => browserAction(id, "zoom", direction === 0 ? { reset: true } : { direction: direction > 0 ? 1 : -1 }),
  mute: (id, muted) => browserAction(id, "mute", { muted: muted === true }),
  // The media bar: what tabs are playing, and the page's own play, previous and next.
  mediaControl: (id, command) => browserAction(id, "media-control", { command: typeof command === "string" ? command : "" }),
  mediaSessions: () => ipcRenderer.invoke("gofer:browser-library", { action: "media-sessions" }),
  toggleDevTools: (id) => browserAction(id, "toggle-devtools"),
  print: (id) => browserAction(id, "print"),
  savePdf: (id) => browserAction(id, "save-pdf"),
  savePage: (id) => browserAction(id, "save-page"),
  bookmark: (id) => browserAction(id, "bookmark"),
  allowCertificate: (id) => browserAction(id, "allow-certificate"),
  openBlockedPopup: (id, index) => browserAction(id, "open-blocked-popup", { index: Number.isInteger(index) ? index : -1 }),
  allowPopups: (id) => browserAction(id, "allow-popups"),
  dismissBlockedPopups: (id) => browserAction(id, "dismiss-blocked-popups"),
  // "Load remote content" for the local HTML file a preview shows (false blocks it again).
  setPreviewRemote: (id, allowed) => browserAction(id, "preview-remote", { allowed: allowed !== false }),
  siteInfo: (id) => browserAction(id, "site-info"),
  sitePermission: (id, key, value) => browserAction(id, "site-permission", {
    key: typeof key === "string" ? key.slice(0, 80) : "",
    value: ["allow", "block"].includes(value) ? value : "",
  }),
  clearSiteData: (id) => browserAction(id, "clear-site-data"),
  pageContext: (id, selection = "") => browserAction(id, "page-context", { selection: typeof selection === "string" ? selection.slice(0, 20000) : "" }),
  shareWithRem: (id, threadId, label = "Rem") => browserAction(id, "share-with-rem", {
    threadId: typeof threadId === "string" ? threadId.slice(0, 200) : "",
    label: typeof label === "string" ? label.slice(0, 60) : "Rem",
  }),
  stopSharing: (id) => browserAction(id, "stop-sharing"),
  takeOver: (id) => browserAction(id, "take-over"),
  pauseRem: (id, paused) => browserAction(id, "pause-rem", { paused: paused === true }),
  respondPrompt: (id, requestId, response) => browserAction(id, "prompt-response", {
    requestId: typeof requestId === "string" ? requestId.slice(0, 100) : "",
    response: promptResponse(response),
  }),
  library: (action, options = {}) => ipcRenderer.invoke("gofer:browser-library", {
    ...(options && typeof options === "object" && !Array.isArray(options) ? options : {}),
    action: typeof action === "string" ? action : "",
  }),
  setPolicy: (policy = {}) => ipcRenderer.invoke("gofer:browser-policy", { policy: policy && typeof policy === "object" ? policy : {} }),
  // Firefox tabs: the studio reports its view, forwards input and draws frames.
  firefoxView: (id, view = {}) => browserAction(id, "firefox-view", {
    height: finiteNumber(view.height),
    scale: finiteNumber(view.scale) || 1,
    visible: view.visible === true,
    width: finiteNumber(view.width),
  }),
  firefoxInput: (id, events) => browserAction(id, "firefox-input", { events: firefoxInputEvents(events) }),
  frameAck: (id, seq) => browserAction(id, "frame-ack", { seq: Number.isInteger(seq) ? seq : -1 }),
  viewDetached: (id) => browserAction(id, "view-detached"),
  // Signs in from a normal Firefox window, for sites that refuse remote control.
  firefoxSignIn: (id) => browserAction(id, "firefox-sign-in-window"),
  engineStatus: () => ipcRenderer.invoke("gofer:browser-library", { action: "engine-status" }),
  gecko: (action, options = {}) => ipcRenderer.invoke("gofer:gecko", {
    ...(options && typeof options === "object" && !Array.isArray(options) ? options : {}),
    action: typeof action === "string" ? action : "",
  }),
  onGecko: (callback) => subscribeToChannel("gofer:gecko-state", callback),
  // The user's Gecko tabs shared with Rem, with their pending approvals.
  onGeckoShared: (callback) => subscribeToChannel("gofer:gecko-shared", callback),
  // The Browser in its own window: "status", "focus", or "close" once the studio has taken the tabs back.
  browserWindow: (action) => ipcRenderer.invoke("gofer:browser-window", { action: typeof action === "string" ? action : "" }),
  onBrowserWindow: (callback) => subscribeToChannel("gofer:browser-window", callback),
  // Raticode (chromium) tabs: where the tab's slot is, in which window, and
  // whether it shows. The page's view follows it.
  place: (id, slot = {}) => browserAction(id, "place", {
    x: finiteNumber(slot.x),
    y: finiteNumber(slot.y),
    width: finiteNumber(slot.width),
    height: finiteNumber(slot.height),
    visible: slot.visible === true,
    host: slot.host === "popout" ? "popout" : "main",
  }),
  // A picture of the page, shown while Raticode draws something over it.
  viewSnapshot: (id) => browserAction(id, "view-snapshot"),
  onFrame: (callback) => subscribeToChannel("gofer:browser-frame", callback),
  onFirefox: (callback) => subscribeToChannel("gofer:browser-firefox", callback),
  onAgentClose: (callback) => subscribeToChannel("gofer:browser-agent-close", callback),
  onAgentOpen: (callback) => subscribeToChannel("gofer:browser-agent-open", callback),
  onCommand: (callback) => subscribeToChannel("gofer:browser-command", callback),
  onDownloads: (callback) => subscribeToChannel("gofer:browser-downloads", callback),
  onMedia: (callback) => subscribeToChannel("gofer:browser-media", callback),
  onLibraryChanged: (callback) => subscribeToChannel("gofer:browser-library-changed", callback),
  onOpenFile: (callback) => subscribeToChannel("gofer:browser-open-file", callback),
  onOpenTab: (callback) => subscribeToChannel("gofer:browser-open-tab", callback),
  // Raticode as the computer's web browser: links and web pages other apps open
  // with it, and the system's default-browser setting. The user makes the change
  // in the system's own settings; on Linux after a dialog from the main process.
  defaultBrowser: (action) => ipcRenderer.invoke("gofer:default-browser", {
    action: ["take-opens", "status", "open-settings", "make-default"].includes(action) ? action : "",
  }),
  onExternalOpen: (callback) => subscribeToChannel("gofer:external-open", callback),
  onState: (callback) => subscribeToChannel("gofer:browser-state", callback),
});

// Only plain values cross the bridge; credentials go straight to the main process.
function finiteNumber(value) {
  const number = Number(value);
  return Number.isFinite(number) ? number : 0;
}

const FIREFOX_INPUT_TYPES = new Set(["move", "down", "up", "wheel", "keydown", "keyup", "text", "copy", "cut", "focus", "blur", "select-option"]);

// Only the fields each input event needs cross to the main process.
function firefoxInputEvents(events) {
  if (!Array.isArray(events)) return [];
  return events.slice(0, 200).flatMap((item) => {
    if (!item || !FIREFOX_INPUT_TYPES.has(item.t)) return [];
    const event = { t: item.t };
    for (const key of ["x", "y", "dx", "dy", "button", "index"]) if (Number.isFinite(item[key])) event[key] = item[key];
    if (typeof item.key === "string") event.key = item.key.slice(0, 32);
    if (typeof item.text === "string") event.text = item.text.slice(0, 20000);
    return [event];
  });
}

function promptResponse(value) {
  if (typeof value === "string") return value.slice(0, 40);
  if (value && typeof value === "object") {
    if (typeof value.username === "string") return { username: value.username.slice(0, 1024), password: String(value.password ?? "").slice(0, 4096) };
    if (Number.isInteger(value.index)) return { index: value.index };
  }
  return null;
}

contextBridge.exposeInMainWorld("goferTerminal", {
  create: (options = {}) => createTerminal(options),
  write: (id, data) =>
    ipcRenderer.invoke("gofer:terminal-write", {
      data: typeof data === "string" ? data : "",
      id: typeof id === "string" ? id : "",
    }),
  resize: (id, cols, rows) =>
    ipcRenderer.invoke("gofer:terminal-resize", {
      cols: Number.isFinite(cols) ? cols : 80,
      id: typeof id === "string" ? id : "",
      rows: Number.isFinite(rows) ? rows : 24,
    }),
  close: (id) =>
    ipcRenderer.invoke("gofer:terminal-close", {
      id: typeof id === "string" ? id : "",
    }),
  // This window's terminals running a program other than their shell: [{ id, program }].
  busy: () => ipcRenderer.invoke("gofer:terminal-busy"),
  completeEditor: (requestId) =>
    ipcRenderer.invoke("gofer:terminal-editor-complete", {
      requestId: typeof requestId === "string" ? requestId : "",
    }),
  onData: (callback) => subscribeToChannel("gofer:terminal-data", callback),
  onOpenEditor: (callback) => subscribeToChannel("gofer:terminal-open-editor", callback),
  onExit: (callback) => subscribeToChannel("gofer:terminal-exit", callback),
});

async function createTerminal(options = {}) {
  const requestedCwd = typeof options.cwd === "string" ? options.cwd : "";
  const grantId = grantForPath(requestedCwd);
  return ipcRenderer.invoke("gofer:terminal-create", {
    shell: typeof options.shell === "string" ? options.shell : "system",
    cols: Number.isFinite(options.cols) ? options.cols : 80,
    cwd: requestedCwd,
    grantId,
    rows: Number.isFinite(options.rows) ? options.rows : 24,
  });
}

async function createBrowser(options = {}) {
  const targetPath = typeof options.path === "string" ? options.path : "";
  return ipcRenderer.invoke("gofer:browser-create", {
    ...(options.applicationKeybindings
      ? { applicationKeybindings: browserKeybindings(options.applicationKeybindings) }
      : {}),
    clientId: typeof options.clientId === "string" ? options.clientId : "",
    grantId: grantForPath(targetPath),
    ...(typeof options.openBrowserBinding === "string" && options.openBrowserBinding
      ? { openBrowserBinding: options.openBrowserBinding.slice(0, 120) }
      : {}),
    ...(options.history && Array.isArray(options.history.entries)
      ? { history: { index: Number(options.history.index) || 0, entries: options.history.entries.slice(-25) } }
      : {}),
    path: targetPath,
    // A file another app opened with Raticode: no scripts, never online.
    ...(targetPath && options.external === true ? { external: true } : {}),
    ...(options.private === true ? { private: true } : {}),
    // The browser this tab runs in; without it the default in Settings > Browser.
    ...(typeof options.engine === "string" && options.engine ? { engine: options.engine.slice(0, 20) } : {}),
    url: typeof options.url === "string" ? options.url : "",
  });
}

function browserKeybindings(value) {
  if (!value || typeof value !== "object" || Array.isArray(value)) return {};
  return Object.fromEntries(Object.entries(value).flatMap(([commandId, binding]) => (
    typeof commandId === "string" && commandId.length <= 120 && typeof binding === "string"
      ? [[commandId, binding.slice(0, 240)]]
      : []
  )));
}

function browserAction(id, action, extra = {}) {
  return ipcRenderer.invoke("gofer:browser-action", {
    ...extra,
    action,
    id: typeof id === "string" ? id : "",
  });
}

// Every browser tab and terminal subscribes to the same few channels, so each
// channel gets one ipcRenderer listener that hands the payload to all of its
// subscribers. The listener is added with the first subscriber and removed with
// the last one, and one subscriber that throws can't stop the rest.
const channelSubscribers = new Map();

function subscribeToChannel(channel, callback) {
  if (typeof callback !== "function") return () => {};
  let channelState = channelSubscribers.get(channel);
  if (!channelState) {
    const subscribers = new Set();
    const listener = (_event, payload) => {
      for (const subscriber of [...subscribers]) {
        // A subscriber removed by an earlier one during this event is skipped.
        if (!subscribers.has(subscriber)) continue;
        try {
          subscriber.callback(payload);
        } catch (error) {
          reportSubscriberError(channel, error);
        }
      }
    };
    channelState = { listener, subscribers };
    channelSubscribers.set(channel, channelState);
    ipcRenderer.on(channel, listener);
  }
  // A fresh entry per call keeps the old meaning when one callback subscribes
  // twice: it runs twice, and each unsubscribe removes one of them.
  const subscriber = { callback };
  channelState.subscribers.add(subscriber);
  return () => {
    const current = channelSubscribers.get(channel);
    if (!current?.subscribers.delete(subscriber) || current.subscribers.size) return;
    channelSubscribers.delete(channel);
    ipcRenderer.removeListener(channel, current.listener);
  };
}

function reportSubscriberError(channel, error) {
  // reportError raises the window "error" event, which the renderer log records.
  if (typeof globalThis.reportError === "function") {
    try {
      globalThis.reportError(error);
      return;
    } catch {
      // Fall through to the console.
    }
  }
  console.error(`A ${channel} subscriber failed:`, error);
}

async function trustProjectRoot(targetPath) {
  if (typeof targetPath !== "string" || !targetPath.trim()) return null;
  const previousGrantId = grantForPath(targetPath);
  try {
    const payload = await invokeDesktop("gofer:grant-path", { targetPath });
    if (payload?.missing) {
      const error = new Error(`Path does not exist: ${targetPath}`);
      error.code = "ENOENT";
      throw error;
    }
    return payload?.path || targetPath;
  } catch (error) {
    for (const [root, grantId] of pathGrants.entries()) {
      if (grantId === previousGrantId) pathGrants.delete(root);
    }
    throw error;
  }
}

function listDirectory(options = {}) {
  return (
    invokeDesktop("gofer:list-directory", {
      currentPath: typeof options.currentPath === "string" ? options.currentPath : "",
      grantId: grantForPath(options.currentPath),
      create: options.create !== false,
    })
  );
}

function openPath(targetPath) {
  return invokeDesktop("gofer:open-path", {
    grantId: grantForPath(targetPath),
    targetPath: typeof targetPath === "string" ? targetPath : "",
  });
}

function revealPath(targetPath) {
  return invokeDesktop("gofer:reveal-path", {
    grantId: grantForPath(targetPath),
    targetPath: typeof targetPath === "string" ? targetPath : "",
  });
}

function getPathInfo(targetPath) {
  return invokeDesktop("gofer:path-info", {
    grantId: grantForPath(targetPath),
    targetPath: typeof targetPath === "string" ? targetPath : "",
  });
}

function gitStatus(projectRoot) {
  return invokeDesktop("gofer:git-status", {
    grantId: grantForPath(projectRoot),
    projectRoot: typeof projectRoot === "string" ? projectRoot : "",
  });
}

function gitFileBaseline(targetPath, group, projectRoot) {
  return invokeDesktop("gofer:git-file-baseline", {
    group,
    grantId: grantForPath(targetPath),
    targetPath: typeof targetPath === "string" ? targetPath : "",
    ...openProject(projectRoot),
  });
}

// The project open in the workspace a diff belongs to, with the grant that covers it.
// Stage this change goes by it to tell the project's own repository from one nested inside.
function openProject(projectRoot) {
  return typeof projectRoot === "string" && projectRoot ? { projectRoot, projectGrantId: grantForPath(projectRoot) } : {};
}

function gitHistory(projectRoot, options = {}) {
  return invokeDesktop("gofer:git-history", { grantId: grantForPath(projectRoot), projectRoot, ref: options.ref, refs: options.refs, limit: options.limit });
}

function gitWorktrees(projectRoot) {
  return invokeDesktop("gofer:git-worktrees", { grantId: grantForPath(projectRoot), projectRoot });
}

// Returns a stop function at once. The main process watches only Git metadata,
// and sends just the changed categories, never paths or file contents.
function watchGit(projectRoot, { onChange, onReady } = {}) {
  let watchId = "";
  let stopped = false;
  const listener = (_event, payload) => {
    if (!stopped && watchId && payload?.watchId === watchId && typeof onChange === "function") {
      onChange({ kinds: Array.isArray(payload.kinds) ? payload.kinds.filter((kind) => typeof kind === "string") : [] });
    }
  };
  ipcRenderer.on("gofer:git-changed", listener);
  invokeDesktop("gofer:git-watch", { grantId: grantForPath(projectRoot), projectRoot: typeof projectRoot === "string" ? projectRoot : "" })
    .then((result) => {
      if (stopped) {
        if (result?.watchId) invokeDesktop("gofer:git-unwatch", { watchId: result.watchId }).catch(() => {});
        return;
      }
      watchId = result?.active ? String(result.watchId || "") : "";
      if (typeof onReady === "function") onReady(watchId ? result.mode : "unavailable");
    })
    .catch(() => { if (!stopped && typeof onReady === "function") onReady("unavailable"); });
  return () => {
    if (stopped) return;
    stopped = true;
    ipcRenderer.removeListener("gofer:git-changed", listener);
    if (watchId) invokeDesktop("gofer:git-unwatch", { watchId }).catch(() => {});
  };
}

function addWorktree(options = {}) {
  return invokeDesktop("gofer:git-worktree-add", {
    branch: typeof options.branch === "string" ? options.branch : "",
    createBranch: options.createBranch === true,
    startPoint: typeof options.startPoint === "string" ? options.startPoint : undefined,
    grantId: grantForPath(options.projectRoot),
    projectRoot: typeof options.projectRoot === "string" ? options.projectRoot : "",
    targetGrantId: grantForPath(options.targetPath),
    targetPath: typeof options.targetPath === "string" ? options.targetPath : "",
  });
}

function removeWorktree(options = {}) {
  return invokeDesktop("gofer:git-worktree-remove", {
    force: options.force === true,
    grantId: grantForPath(options.projectRoot),
    projectRoot: typeof options.projectRoot === "string" ? options.projectRoot : "",
    targetGrantId: grantForPath(options.targetPath),
    targetPath: typeof options.targetPath === "string" ? options.targetPath : "",
  });
}

function copyPath(options = {}) {
  return invokeDesktop("gofer:copy-path", {
    replace: options.replace === true,
    destinationGrantId: grantForPath(options.destinationPath),
    sourcePath:
      typeof options.sourcePath === "string" ? options.sourcePath : "",
    sourceGrantId: grantForPath(options.sourcePath),
    destinationPath:
      typeof options.destinationPath === "string" ? options.destinationPath : "",
  });
}

function deletePath(targetPath) {
  return invokeDesktop("gofer:delete-path", {
    grantId: grantForPath(targetPath),
    targetPath: typeof targetPath === "string" ? targetPath : "",
  });
}

function renamePath(options = {}) {
  return invokeDesktop("gofer:rename-path", {
    grantId: grantForPath(options.sourcePath),
    sourcePath:
      typeof options.sourcePath === "string" ? options.sourcePath : "",
    name: typeof options.name === "string" ? options.name : "",
  });
}

function resolveProjectFile(selectedPath) {
  return invokeDesktop("gofer:resolve-project-file", {
    grantId: grantForPath(selectedPath),
    selectedPath: typeof selectedPath === "string" ? selectedPath : "",
  });
}

function createFile(options = {}) {
  return invokeDesktop("gofer:create-file", {
    directory: typeof options.directory === "string" ? options.directory : "",
    grantId: grantForPath(options.directory),
    name: typeof options.name === "string" ? options.name : "",
  });
}

function createFolder(options = {}) {
  return invokeDesktop("gofer:create-folder", {
    directory: typeof options.directory === "string" ? options.directory : "",
    grantId: grantForPath(options.directory),
    name: typeof options.name === "string" ? options.name : "",
  });
}

function readTextFile(targetPath) {
  return invokeDesktop("gofer:read-text-file", {
    grantId: grantForPath(targetPath),
    targetPath: typeof targetPath === "string" ? targetPath : "",
  });
}

// The main process answers missing: true for a moved or deleted file. Callers expect
// the rejection older builds gave, so they can say the file is gone. unsupported: true,
// for a picture or video the window can't decode, passes through as it is.
async function openMediaPreview(targetPath) {
  const payload = await invokeDesktop("gofer:open-media-preview", {
    targetPath: typeof targetPath === "string" ? targetPath : "",
    grantId: grantForPath(targetPath),
  });
  if (payload?.missing) {
    const error = new Error(`Path does not exist: ${targetPath}`);
    error.code = "ENOENT";
    throw error;
  }
  return payload;
}

function readBinaryPreview(targetPath) {
  return invokeDesktop("gofer:read-binary-preview", {
    grantId: grantForPath(targetPath),
    targetPath: typeof targetPath === "string" ? targetPath : "",
  });
}

function writeTextFile(options = {}) {
  return invokeDesktop("gofer:write-text-file", {
    grantId: grantForPath(options.targetPath),
    targetPath:
      typeof options.targetPath === "string" ? options.targetPath : "",
    content: typeof options.content === "string" ? options.content : "",
  });
}

function selectPath(options = {}) {
  const payload = {
    currentPath:
      typeof options.currentPath === "string" ? options.currentPath : "",
    grantId: grantForPath(options.currentPath),
  };
  if (options.directoryOnly === true) {
    payload.directoryOnly = true;
  }
  if (options.fileOnly === true) {
    payload.fileOnly = true;
  }
  if (options.save === true) payload.save = true;
  return invokeDesktop("gofer:select-path", payload).then((payload) =>
    payload && typeof payload.path === "string" ? payload.path : null
  );
}

contextBridge.exposeInMainWorld("goferUpdates", {
  check: () => ipcRenderer.invoke("gofer:check-for-updates"),
  downloadAndInstall: () => ipcRenderer.invoke("gofer:download-and-install-update"),
  installDownloaded: () => ipcRenderer.invoke("gofer:install-downloaded-update"),
  getState: () => ipcRenderer.invoke("gofer:get-update-state"),
  setAutomatic: (enabled) => ipcRenderer.invoke("gofer:set-automatic-update-checks", enabled === true),
  onState: (callback) => {
    if (typeof callback !== "function") return () => {};
    const listener = (_event, payload) => callback(payload);
    ipcRenderer.on("gofer:update-state", listener);
    return () => ipcRenderer.removeListener("gofer:update-state", listener);
  },
});

globalThis.window?.addEventListener("error", (event) => { void ipcRenderer.invoke("gofer:renderer-log", { message: event.error?.stack || event.message || "Renderer error" }).catch(() => {}); });
globalThis.window?.addEventListener("unhandledrejection", (event) => { void ipcRenderer.invoke("gofer:renderer-log", { message: event.reason?.stack || String(event.reason) }).catch(() => {}); });
