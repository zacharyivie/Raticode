const desktopIpcHandlers = [
  ["gofer:prepare-lifecycle-result", "completeLifecycle"],
  ["gofer:clipboard-read", "readClipboard"],
  ["gofer:edit-focused", "editFocused"],
  ["gofer:computer-voice", "computerVoice"],
  ["gofer:computer-phone-ready", "computerPhoneReady"],
  ["gofer:computer-instruction-result", "computerInstructionResult"],
  ["gofer:computer-turn-ended", "computerTurnEnded"],
  ["gofer:global-dictation-configure", "configureGlobalDictation"],
  ["gofer:global-dictation-report", "reportGlobalDictation"],
  ["gofer:global-dictation-suspend", "suspendGlobalDictation"],
  ["gofer:global-dictation-retry", "retryGlobalDictation"],
  ["gofer:app-badge", "updateAppBadge"],
  ["gofer:workflow-shortcuts-sync", "syncWorkflowShortcuts"],
  ["gofer:workflow-shortcuts-suspend", "suspendWorkflowShortcuts"],
  ["gofer:screen-context-configure", "configureScreenContext"],
  ["gofer:screen-context-sources", "listScreenSources"],
  ["gofer:screen-context-capture", "captureScreen"],
  ["gofer:screen-context-privacy", "openScreenPrivacySettings"],
  ["gofer:api-session", "apiSession"],
  ["gofer:developer-info", "developerInfo"],
  ["gofer:developer-action", "developerAction"],
  ["gofer:developer-log", "developerLog"],
  ["gofer:feature-preview", "featurePreview"],
  ["gofer:set-feature-preview", "setFeaturePreview"],
  ["gofer:renderer-log", "rendererLog"],
  ["gofer:review-task-command", "reviewTaskCommand"],
  ["gofer:rem-settings", "remSettings"],
  ["gofer:configure-rem", "configureRem"],
  ["gofer:archive-rem", "archiveRem"],
  ["gofer:forget-rem", "forgetRem"],
  ["gofer:purge-rem", "purgeRem"],
  ["gofer:restart-backend", "restartBackend"],
  ["gofer:open-logs", "openLogsFolder"],
  ["gofer:get-data-dir", "getGoferDataDir"],
  ["gofer:grant-path", "grantPath"],
  ["gofer:grant-user-path", "grantUserPath"],
  ["gofer:grant-dropped-path", "grantDroppedPath"],
  ["gofer:list-directory", "listDirectory"],
  ["gofer:list-project-files", "listProjectFiles"],
  ["gofer:search-project", "searchProject"],
  ["gofer:replace-project", "replaceProject"],
  ["gofer:undo-replace", "undoReplace"],
  ["gofer:open-path", "openPath"],
  ["gofer:reveal-path", "revealPath"],
  ["gofer:path-info", "pathInfo"],
  ["gofer:missing-recent-files", "missingRecentFiles"],
  ["gofer:missing-thread-roots", "missingThreadRoots"],
  ["gofer:resolve-project-file", "resolveProjectFile"],
  ["gofer:git-repo-action", "gitRepoAction"],
  ["gofer:git-status", "gitStatus"],
  ["gofer:git-branches", "gitBranches"],
  ["gofer:git-file-action", "gitFileAction"],
  ["gofer:git-change-action", "gitChangeAction"],
  ["gofer:git-switch-branch", "gitSwitchBranch"],
  ["gofer:git-file-baseline", "gitFileBaseline"],
  ["gofer:git-history", "gitHistory"],
  ["gofer:git-worktrees", "gitWorktrees"],
  ["gofer:git-worktree-add", "gitWorktreeAdd"],
  ["gofer:git-worktree-remove", "gitWorktreeRemove"],
  ["gofer:git-watch", "gitWatch"],
  ["gofer:git-unwatch", "gitUnwatch"],
  ["gofer:copy-path", "copyPath"],
  ["gofer:move-path", "movePath"],
  ["gofer:delete-path", "deletePath"],
  ["gofer:rename-path", "renamePath"],
  ["gofer:create-file", "createFile"],
  ["gofer:create-folder", "createFolder"],
  ["gofer:read-text-file", "readTextFile"],
  ["gofer:read-binary-preview", "readBinaryPreview"],
  ["gofer:read-attachment-file", "readAttachmentFile"],
  ["gofer:open-media-preview", "openMediaPreview"],
  ["gofer:close-media-preview", "closeMediaPreview"],
  ["gofer:write-text-file", "writeTextFile"],
  ["gofer:browser-create", "createBrowser"],
  ["gofer:browser-action", "browserAction"],
  ["gofer:browser-owner-zoom", "browserOwnerZoom"],
  ["gofer:browser-library", "browserLibrary"],
  ["gofer:browser-policy", "browserPolicy"],
  ["gofer:gecko", "gecko"],
  ["gofer:browser-window", "browserWindow"],
  ["gofer:window-theme", "windowTheme"],
  ["gofer:default-browser", "defaultBrowser"],
  ["gofer:terminal-create", "createTerminal"],
  ["gofer:terminal-write", "writeTerminal"],
  ["gofer:terminal-resize", "resizeTerminal"],
  ["gofer:terminal-close", "closeTerminal"],
  ["gofer:terminal-busy", "busyTerminals"],
  ["gofer:terminal-editor-complete", "completeTerminalEditor"],
  ["gofer:set-data-dir", "setDataDir"],
  ["gofer:select-path", "selectPath"],
];

const updateIpcHandlers = [
  ["gofer:check-for-updates", "checkForUpdates"],
  ["gofer:download-and-install-update", "downloadAndInstallUpdate"],
  ["gofer:install-downloaded-update", "installDownloadedUpdate"],
  ["gofer:get-update-state", "getUpdateState"],
  ["gofer:set-automatic-update-checks", "setAutomaticUpdateChecks"],
];

const ipcHandlerDefinitions = [...desktopIpcHandlers, ...updateIpcHandlers];

// Fails closed: every handler and the sender check are checked before the first
// ipcMain.handle call, so a bad call registers no channel at all.
function registerIpcHandlers(ipcMain, handlers, options = {}) {
  for (const [, handlerName] of ipcHandlerDefinitions) {
    if (typeof handlers?.[handlerName] !== "function") {
      throw new Error(`Missing IPC handler: ${handlerName}`);
    }
  }
  const wrapHandler = options?.secureHandler;
  if (typeof wrapHandler !== "function") {
    throw new Error("registerIpcHandlers needs options.secureHandler to check IPC senders");
  }
  for (const [channel, handlerName] of ipcHandlerDefinitions) {
    ipcMain.handle(channel, wrapHandler(handlers[handlerName], channel));
  }
}

module.exports = {
  desktopIpcHandlers,
  ipcHandlerDefinitions,
  registerIpcHandlers,
  updateIpcHandlers,
};
