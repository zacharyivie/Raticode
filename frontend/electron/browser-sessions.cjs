// Integrated browser sessions: user tabs, local previews and Rem's tabs.
// The studio renders each tab as a <webview>; this module owns the guest
// web contents, their profiles and every browser policy applied to them.
// When Firefox or Chrome is the chosen web browser, web tabs and Rem's tabs
// run in that browser without a window instead (firefox-contents.cjs,
// chromium-contents.cjs) and the studio draws the frames they stream. Local
// previews always stay on Raticode's own engine.
const crypto = require("node:crypto");
const fs = require("node:fs");
const path = require("node:path");
const { fileURLToPath, pathToFileURL } = require("node:url");
const {
  RATICODE_HOME_URL,
  browserCommandRequiresOwnerFocus,
  browserLoadUrl,
  canOpenInExternalBrowser,
  normalizeBrowserUrl,
} = require("./browser-utils.cjs");
const policyRules = require("./browser-policy.cjs");
const { NETWORK_PATH_ERROR, isNetworkPath } = require("./security.cjs");
const { isInternalPage: isChromiumInternalPage } = require("./chromium-contents.cjs");
const { addonSlugFromUrl, createFirefoxManager } = require("./firefox-manager.cjs");
const { createBrowserContextMenu } = require("./browser-context-menu.cjs");
const { createPreviewGuard } = require("./browser-preview-guard.cjs");
const { createBrowserDownloads } = require("./browser-downloads.cjs");
const { createBrowserAgentTabs } = require("./browser-agent-tabs.cjs");
const { GOOGLE_REJECTED, createBrowserStreamTabs } = require("./browser-stream-tabs.cjs");
const { MAX_PAGE_STATE_CHARS, createBrowserGuest } = require("./browser-guest.cjs");
const {
  acceptLanguageList,
  createClientHints,
  defaultMetadata,
  mergeMetadata,
  reducedUserAgent,
} = require("./browser-client-hints.cjs");

const {
  PARTITIONS,
  cookieMatchesSite,
  hostOf,
  permissionDecision,
  permissionKeys,
  permissionLabel,
  remSiteAllowed,
  sanitizeBrowserPolicy,
  securityState,
  siteKey,
  userAgentWithoutEmbedderTokens,
  externalProtocolOf,
} = policyRules;

const PROMPT_TIMEOUT_MS = 2 * 60 * 1000;
// Ask Rem reads the page in world 1918 (browser-agent-tabs.cjs) and a file
// from another app notes clicked links in world 1921 (browser-guest.cjs).
const UA_SAMPLE_WORLD_ID = 1919;
// The offline preview profile's only way out: a proxy on the discard port,
// loopback included, so routes the request guard can't see (WebRTC over TCP,
// preconnect hints, WebTransport) lead nowhere. browser-guest.cjs keeps
// WebRTC there to proxied routes.
const OFFLINE_PROXY = Object.freeze({ mode: "fixed_servers", proxyRules: "http://127.0.0.1:9", proxyBypassRules: "<-loopback>" });

// The path a file: URL names on this computer, or "" for anything else. A
// network share (file://server/share/page.html) is refused before any path or
// disk call: see isNetworkPath.
function localFilePath(value) {
  let url;
  try { url = value instanceof URL ? value : new URL(String(value ?? "")); } catch { return ""; }
  if (url.protocol !== "file:" || isNetworkPath(url)) return "";
  let file;
  try { file = fileURLToPath(url); } catch { return ""; }
  return isNetworkPath(file) ? "" : file;
}
const HIGH_ENTROPY_FIELDS = ["architecture", "bitness", "formFactors", "fullVersionList", "model", "platformVersion", "uaFullVersion", "wow64"];
// Client hint headers only apply to potentially trustworthy URLs.
const CLIENT_HINT_URLS = ["https://*/*", "wss://*/*", "http://localhost/*", "http://127.0.0.1/*", "http://*.localhost/*", "ws://localhost/*", "ws://127.0.0.1/*"];
const MAX_RESTORED_ENTRIES = 25;
// Where a view lays its page out until the studio says where it is on screen.
const DEFAULT_VIEW_BOUNDS = { x: 0, y: 0, width: 1280, height: 800 };
const VIEW_DETACH_GRACE_MS = 3000;

// Matches browser_owner() in src/gofer/ui/browser_tools.py.
function remOwnerForThread(threadId) {
  return crypto.createHash("sha256").update(String(threadId)).digest("hex").slice(0, 32);
}

const PRIVATE_CLEANUP_DELAY_MS = 3000;

function createBrowserSessions({
  app,
  Menu,
  clipboard,
  dialog,
  shell,
  session: electronSession,
  getMainWindow,
  resolvePath,
  // Checks a preview's file:// request against its folder grant; main.js passes
  // security.resolveGrantedPath. resolvePath alone may only check the file exists.
  resolvePreviewPath = resolvePath,
  store,
  log = () => {},
  openWith = null,
  quarantineDir,
  platform = process.platform,
  chromeVersion = process.versions.chrome,
  firefox = null,
  chrome = null,
  // Rem's tabs in Raticode (gecko), from gecko-control.cjs. Only Rem's tabs
  // stream from it; the user's Gecko tab is Firefox's own window.
  gecko = null,
  // Other Chromium-based browsers from chromium-engine.cjs, by engine name.
  chromium = {},
  nativeImage = null,
  privateCleanupDelayMs = PRIVATE_CLEANUP_DELAY_MS,
  // Raticode (chromium) tabs are views this module owns (Electron's WebContentsView).
  WebContentsView = null,
  preloadPath = "",
  // The window a view sits in: "main" is Raticode's, "popout" the Browser's own window.
  getHostWindow = () => null,
  // Told the user's Gecko tabs shared with Rem whenever they change, for every
  // window that can show Raticode (gecko).
  onGeckoShared = () => {},
}) {
  const sessions = new Map();
  const ownersWithCleanup = new WeakSet();
  const prompts = new Map();
  const certificateExceptions = new Set();
  const verifiedCertificates = new Map();
  const clientCertificateChoices = new Map();
  const childWindows = new Map();
  const clientHints = new Map();
  const lastMedia = new WeakMap();
  let policy = sanitizeBrowserPolicy({});
  // Browsers that run without a window and stream their tabs, by engine name.
  const streamEngines = Object.fromEntries(Object.entries({ ...chromium, firefox, chrome, gecko }).filter(([, engine]) => engine));
  // Before the Firefox settings, the menu, Rem's tabs and downloads, which
  // take its functions; it reaches theirs only once a tab streams.
  const {
    streamEngine, tabStreamEngine, isStreamed, engineLabel, engineStatus, createStreamContents, firefoxViewAction,
    streamStopped, firefoxStopped, streamSignInWindow, firefoxSignInWindow, signInAddress, reviveStreamTabs, reviveFirefoxTabs,
  } = createBrowserStreamTabs({
    getPolicy: () => policy,
    sessions, streamEngines, nativeImage, clipboard, dialog, getMainWindow, log, platform,
    closeSession, liveContents, emitState,
    configure: (session) => configure(session),
    syncZoom: (session) => syncZoom(session),
    openPageLink: (session, value, options) => openPageLink(session, value, options),
    showMessage: (options) => showMessage(options),
    closeAgentTab: (session) => closeAgentTab(session),
    firefoxDownloadBegan: (session, details) => firefoxDownloadBegan(session, details),
    firefoxDownloadEnded: (details, session) => firefoxDownloadEnded(details, session),
  });
  // Firefox settings, extensions and importing (Settings > Browser).
  const firefoxManager = firefox ? createFirefoxManager({
    engine: firefox,
    dataDir: app.getPath("userData"),
    dialog,
    getMainWindow,
    log,
    hooks: {
      stopFirefox: () => firefoxStopped("Raticode is restarting Firefox"),
      reviveFirefoxTabs,
      restartFirefox: async () => {
        firefoxStopped("Raticode is restarting Firefox");
        await firefox.stopAndWait();
        await reviveFirefoxTabs();
      },
      openTab: (url) => {
        const owner = getMainWindow();
        if (owner && !owner.isDestroyed()) owner.webContents.send("gofer:browser-open-tab", { url, background: false, engine: "firefox" });
      },
    },
  }) : null;
  let installed = false;

  const profile = (kind) => electronSession.fromPartition(PARTITIONS[kind]);
  const privateSites = new Map();
  let installedIdentity = null;
  let privateProfileInstalled = false;
  let privateCleanupTimer = null;
  const {
    showContextMenu, print, savePage, saveAsPdf, toggleBookmark, showMessage, takePendingSaveAs,
  } = createBrowserContextMenu({
    Menu, app, clipboard, dialog, shell, getMainWindow, log, store,
    getPolicy: () => policy,
    liveContents, isStreamed, engineLabel, emitCommand, emitState, emitLibraryChanged,
    openPageLink: (session, value, options) => openPageLink(session, value, options),
    reload: (session, hard, recover) => reload(session, hard, recover),
  });
  const {
    installPreviewRequestGuard, remoteBlockedCount, remoteContentAllowed, previewBelongsOnline, setPreviewRemote, previewMayRead,
  } = createPreviewGuard({
    profile, sessions, store, liveContents, emitState, moveToProfile, sessionState, localFilePath, resolvePreviewPath,
    reload: (session, hard, recover) => reload(session, hard, recover),
  });
  const {
    openAgentTab, agentTabs, allAgentTabs, closeAgentTab, recordAgentActivity, confirmAgent, detachAgent,
    shareWithRem, stopSharing, shareGeckoTab, geckoSharedTabs, notifyGeckoShared, geckoSharedAction, pageContext,
  } = createBrowserAgentTabs({
    sessions, prompts, prompt, settlePrompt, promptsFor, sanitizePromptResponse,
    streamEngines, streamEngine, engineLabel, gecko, getMainWindow, onGeckoShared,
    baseSession, createView, createStreamContents, closeSession, registerOwnerCleanup, liveContents, emitState, emitCommand,
    remOwnerForThread,
  });
  // After the menu and Rem's tabs: it takes takePendingSaveAs and
  // recordAgentActivity from them.
  const {
    handleDownload, forgetPrivateDownloads, removeStrayQuarantine, downloadAction, downloadApps, firefoxDownloadBegan, firefoxDownloadEnded,
  } = createBrowserDownloads({
    getPolicy: () => policy,
    sessions, store, log, app, shell, getMainWindow, openWith, quarantineDir,
    recordAgentActivity, sessionForContents, liveContents, takePendingSaveAs, engineLabel,
  });
  // Last: it takes the stream tabs', menu's and preview guard's functions.
  // Those factories reach configure, syncZoom, openPageLink and reload
  // through the functions passed to them above, once a tab exists.
  const {
    configure, hardenGuest, reload, toggleDevTools, openPageLink, openBlockedPopup, changePageZoom, ownerZoom, syncZoom, historyEntries,
  } = createBrowserGuest({
    getPolicy: () => policy,
    sessions, childWindows, prompts, settlePrompt, profileKind, store, dialog, getMainWindow, log, platform,
    liveContents, isStreamed, emitState, emitCommand, emitMedia, run, navigate, showContextMenu, print,
    localFilePath, previewMayRead, previewBelongsOnline, moveToProfile, siteOf, updateSiteOf, certificateExceptionFor, hostZoomFactor,
  });

  // ---------------------------------------------------------------------------
  // Profiles

  function install() {
    if (installed) return;
    installed = true;
    const identity = browserIdentity(app.userAgentFallback || profile("user").getUserAgent());
    // Pop-ups opened with window.open start without their profile's user
    // agent and use this app-wide fallback, which would otherwise announce
    // Electron and Raticode. Windows that already exist keep theirs.
    app.userAgentFallback = identity.userAgent;
    installedIdentity = identity;
    for (const kind of ["user", "rem"]) installProfile(kind, identity);
    installPreviewRequestGuard("preview");
    installPreviewRequestGuard("previewOnline");
    installOfflineProxy();
    removeStrayQuarantine();
    sampleUserAgentMetadata();
    const user = profile("user");
    try {
      user.setSpellCheckerEnabled(true);
      if (platform !== "darwin") {
        const available = user.availableSpellCheckerLanguages || [];
        const locale = app.getLocale();
        const language = [locale, locale.split("-")[0], "en-US"].find((item) => available.includes(item));
        if (language) user.setSpellCheckerLanguages([language]);
      }
    } catch (error) {
      log("warn", `Spellcheck unavailable: ${error.message}`);
    }
    try { profile("rem").setSpellCheckerEnabled(false); } catch { /* Spellcheck is optional. */ }
    // Shared sign-ins: mirror cookies for granted sites into Rem's profile.
    user.cookies.on("changed", (_event, cookie, _cause, removed) => {
      if (!policy.remSignInSites.some((site) => cookieMatchesSite(cookie.domain, site))) return;
      void mirrorCookie(cookie, removed).catch((error) => noteMirrorFailure(cookie.domain, error));
    });
  }

  // Tabs present as the Chromium they run on: Chrome's reduced user agent,
  // Accept-Language matching navigator.languages, and the Sec-CH-UA headers
  // Electron omits. Google's sign-in hosts get Electron's own user agent
  // instead; see browser-client-hints.cjs.
  function browserIdentity(original) {
    const preferred = typeof app.getPreferredSystemLanguages === "function" ? app.getPreferredSystemLanguages() : [];
    return {
      userAgent: reducedUserAgent(userAgentWithoutEmbedderTokens(original), chromeVersion),
      embedderUserAgent: userAgentWithoutEmbedderTokens(original, { keepElectron: true }),
      languages: acceptLanguageList(preferred.length ? preferred : [app.getLocale()]),
    };
  }

  function installProfile(kind, identity) {
    const ses = profile(kind);
    // A private tab has the same abilities as one of the user's own tabs.
    const access = kind === "private" ? "user" : kind;
    installIdentity(kind, ses, identity);
    ses.setPermissionRequestHandler((contents, permission, callback, details) => {
      void requestPermission(contents, permission, details || {}, access).then(callback, () => callback(false));
    });
    ses.setPermissionCheckHandler((contents, permission, _origin, details) => checkPermission(contents, permission, details || {}, access));
    ses.setDevicePermissionHandler(() => false);
    ses.on("will-download", (event, item, contents) => handleDownload(event, item, contents, access));
    ses.setCertificateVerifyProc((request, callback) => {
      if (request.errorCode === 0 && request.certificate) verifiedCertificates.set(request.hostname, certificateSummary(request.certificate));
      callback(-3);
    });
  }

  // The offline preview profile reaches nothing, even by routes its request
  // guard never sees. Previews wait for this before loading their file.
  let offlineProxyReady = null;
  function installOfflineProxy() {
    const offline = profile("preview");
    if (typeof offline?.setProxy !== "function") return;
    const failed = (error) => log("warn", `Could not close the offline preview profile's network routes: ${error?.message || error}`);
    let setting;
    try { setting = offline.setProxy(OFFLINE_PROXY); } catch (error) { failed(error); return; }
    if (typeof setting?.then !== "function") return;
    offlineProxyReady = Promise.resolve(setting).catch(failed).finally(() => { offlineProxyReady = null; });
  }

  // A preview's profile is fixed when its view is made, so changing between
  // offline and online makes a new view for the same tab and page.
  function moveToProfile(session, online, url = "") {
    if (!session.view || sessions.get(session.id) !== session) return;
    const contents = liveContents(session);
    const target = url || contents?.getURL() || session.initialUrl;
    session.online = online;
    session.mediaWatch?.stop();
    session.mediaWatch = null;
    // The old page going away must not close the tab.
    session.contents = null;
    removeView(session, contents);
    session.pendingSrc = target;
    createView(session);
    if (session.lastPlace) placeView(session, session.lastPlace);
  }

  // ---------------------------------------------------------------------------
  // Private tabs

  function installPrivateProfile() {
    if (privateProfileInstalled) return;
    privateProfileInstalled = true;
    installProfile("private", installedIdentity);
  }

  // Which profile a tab's cookies and storage live in. Private tabs are the
  // user's own tabs in every other respect.
  function profileKind(session) {
    if (session.privateBrowsing) return "private";
    return session.kind === "preview" && session.online === true ? "previewOnline" : session.kind;
  }

  // Private tabs neither read nor write the user's saved site settings.
  function siteOf(session, origin) {
    return session?.privateBrowsing ? (privateSites.get(origin) || {}) : store.site(origin);
  }

  function updateSiteOf(session, origin, patch) {
    if (!session?.privateBrowsing) return store.updateSite(origin, patch);
    privateSites.set(origin, { ...siteOf(session, origin), ...patch });
    return undefined;
  }

  function setPermissionOf(session, origin, key, value) {
    if (!session?.privateBrowsing) return store.setPermission(origin, key, value);
    const permissions = { ...(siteOf(session, origin).permissions || {}) };
    if (value) permissions[key] = value;
    else delete permissions[key];
    updateSiteOf(session, origin, { permissions });
    return undefined;
  }

  // A tab that is moved between panes closes and reopens at once, so the data
  // goes only if no private tab comes back.
  function forgetPrivateDataSoon() {
    clearTimeout(privateCleanupTimer);
    privateCleanupTimer = setTimeout(() => {
      if ([...sessions.values()].some((item) => item.privateBrowsing)) return;
      privateSites.clear();
      for (const key of [...certificateExceptions]) if (key.startsWith("private|")) certificateExceptions.delete(key);
      clientHints.get("private")?.clear();
      forgetPrivateDownloads();
      const ses = profile("private");
      void Promise.all([ses.clearStorageData(), ses.clearCache(), ses.clearAuthCache()]).catch((error) => {
        log("warn", `Could not clear private browsing data: ${error.message}`);
      });
    }, privateCleanupDelayMs);
    privateCleanupTimer.unref?.();
  }

  function installIdentity(kind, ses, identity) {
    ses.setUserAgent(identity.userAgent, identity.languages.join(","));
    const platformVersion = platform === "darwin" && typeof process.getSystemVersion === "function" ? process.getSystemVersion() : "";
    const hints = createClientHints(defaultMetadata({ chromeVersion, platform, platformVersion }), {
      embedderUserAgent: identity.embedderUserAgent,
    });
    clientHints.set(kind, hints);
    if (!ses.webRequest) return;
    ses.webRequest.onBeforeSendHeaders({ urls: CLIENT_HINT_URLS }, (details, callback) => {
      try {
        callback({ requestHeaders: hints.requestHeaders({ url: details.url, firstPartyUrl: firstPartyUrl(details), headers: details.requestHeaders }) });
      } catch (error) {
        log("warn", `Client hints failed: ${error.message}`);
        callback({});
      }
    });
    ses.webRequest.onHeadersReceived({ urls: CLIENT_HINT_URLS }, (details, callback) => {
      let restart = false;
      try {
        restart = hints.responseNeedsRestart(details);
      } catch (error) {
        log("warn", `Client hints failed: ${error.message}`);
      }
      if (!restart) {
        callback({});
        return;
      }
      // Critical-CH: replay the request once with the hints the site needs.
      // A 307 keeps the method and body, like Chromium's own restart.
      const responseHeaders = Object.fromEntries(Object.entries(details.responseHeaders || {}).filter(([key]) => key.toLowerCase() !== "location"));
      callback({ statusLine: "HTTP/1.1 307 Temporary Redirect", responseHeaders: { ...responseHeaders, Location: [details.url] } });
    });
  }

  function firstPartyUrl(details) {
    if (details.resourceType === "mainFrame") return details.url;
    try {
      return details.frame?.top?.url || details.webContents?.getURL?.() || "";
    } catch {
      return "";
    }
  }

  // navigator.userAgentData is browser-wide, so the studio window reports the
  // exact values tabs expose to scripts. Headers then match them exactly.
  function sampleUserAgentMetadata() {
    const contents = getMainWindow()?.webContents;
    if (!contents || contents.isDestroyed() || typeof contents.executeJavaScriptInIsolatedWorld !== "function") return;
    const sample = () => {
      if (contents.isDestroyed()) return;
      const code = `navigator.userAgentData ? navigator.userAgentData.getHighEntropyValues(${JSON.stringify(HIGH_ENTROPY_FIELDS)}).then((value) => JSON.parse(JSON.stringify(value))) : null`;
      void Promise.resolve(contents.executeJavaScriptInIsolatedWorld(UA_SAMPLE_WORLD_ID, [{ code }]))
        .then((sampled) => {
          if (!sampled) return;
          for (const hints of clientHints.values()) hints.setMetadata(mergeMetadata(hints.metadata(), sampled));
        })
        .catch((error) => log("warn", `Could not read browser identity: ${error.message}`));
    };
    const url = contents.getURL();
    if (contents.isLoading() || !url || url === "about:blank") contents.once("did-finish-load", sample); else sample();
  }

  function setPolicy(_event, value = {}) {
    const previous = policy.remSignInSites;
    const previousDownloads = policy.remDownloads;
    policy = sanitizeBrowserPolicy(value);
    const added = policy.remSignInSites.filter((site) => !previous.includes(site));
    const removed = previous.filter((site) => !policy.remSignInSites.includes(site));
    if (added.length || removed.length) void syncRemSignIns(added, removed).catch((error) => log("warn", `Sign-in sharing failed: ${error.message}`));
    for (const [name, engine] of Object.entries(streamEngines)) {
      if (added.length || removed.length) {
        void engine.mirrorSignIns(added, removed).catch((error) => log("warn", `Sign-in sharing with Rem's ${engineLabel(name)} tabs failed: ${error.message}`));
      }
      if (previousDownloads !== policy.remDownloads) void engine.setRemDownloads(policy.remDownloads === "allow");
    }
    return { ok: true };
  }

  async function syncRemSignIns(added = policy.remSignInSites, removed = []) {
    const user = profile("user");
    const rem = profile("rem");
    const userCookies = await user.cookies.get({});
    for (const site of added) {
      for (const cookie of userCookies.filter((item) => cookieMatchesSite(item.domain, site))) await mirrorCookie(cookie, false);
    }
    if (removed.length) {
      const remCookies = await rem.cookies.get({});
      let failed = 0;
      for (const cookie of remCookies) {
        if (!removed.some((site) => cookieMatchesSite(cookie.domain, site))) continue;
        if (policy.remSignInSites.some((site) => cookieMatchesSite(cookie.domain, site))) continue;
        await rem.cookies.remove(cookieUrl(cookie), cookie.name).catch(() => { failed += 1; });
      }
      // Revoking sharing must not silently leave Rem signed in. Cookie names and values stay out of the log.
      if (failed) log("warn", `Could not remove ${failed} of Rem's shared sign-in cookies for ${removed.join(", ")}; Rem may stay signed in there. Clear that site's data in Rem's browser.`);
    }
  }

  // Mirroring runs on every cookie change; report each site and reason once.
  const mirrorFailures = new Set();
  function noteMirrorFailure(domain, error) {
    const key = `${domain}:${error?.message || error}`;
    if (mirrorFailures.has(key)) return;
    mirrorFailures.add(key);
    log("warn", `Could not update Rem's shared sign-in for ${String(domain || "").replace(/^\./, "")}: ${error?.message || error}`);
  }

  async function mirrorCookie(cookie, removed) {
    const rem = profile("rem");
    if (removed) {
      await rem.cookies.remove(cookieUrl(cookie), cookie.name);
      return;
    }
    await rem.cookies.set({
      url: cookieUrl(cookie),
      name: cookie.name,
      value: cookie.value,
      ...(cookie.hostOnly ? {} : { domain: cookie.domain }),
      path: cookie.path,
      secure: cookie.secure,
      httpOnly: cookie.httpOnly,
      ...(cookie.session ? {} : { expirationDate: cookie.expirationDate }),
      ...(cookie.sameSite ? { sameSite: cookie.sameSite } : {}),
    });
  }

  // ---------------------------------------------------------------------------
  // Session lifecycle

  function createBrowser(event, options = {}) {
    const mainWindow = getMainWindow();
    if (!mainWindow || mainWindow.isDestroyed()) throw new Error("The browser window is unavailable.");
    const requestedPath = typeof options.path === "string" ? options.path.trim() : "";
    let url = "about:blank";
    let grantId = "";
    let kind = "user";
    // The folder of the file a preview opened with; without a grant it reads only there.
    let previewFolder = "";
    // A file another app opened with Raticode runs no scripts and stays offline,
    // as in the phone's file viewer.
    let external = false;
    if (requestedPath) {
      const targetPath = resolvePath(requestedPath, { grantId: options.grantId, mustExist: true });
      if (!fs.statSync(targetPath).isFile()) throw new Error(`Browser preview path is not a file: ${targetPath}`);
      url = pathToFileURL(targetPath).toString();
      previewFolder = path.dirname(fs.realpathSync(targetPath));
      grantId = typeof options.grantId === "string" ? options.grantId : "";
      kind = "preview";
      external = options.external === true;
    } else if (options.url) {
      url = browserLoadUrl(normalizeBrowserUrl(options.url, policy.searchUrl));
      // Local files always render in the in-memory preview profile.
      if (url.startsWith("file:")) {
        const file = localFilePath(url);
        if (!file) throw new Error(NETWORK_PATH_ERROR);
        previewFolder = path.dirname(fs.realpathSync(resolvePath(file, { mustExist: true })));
        kind = "preview";
      }
    }
    const history = sanitizeHistory(options.history);
    const id = crypto.randomUUID();
    const privateTab = kind === "user" && options.private === true;
    // Each tab names its browser; older windows that don't get the default.
    const streamed = kind === "user" && !privateTab ? tabStreamEngine(options.engine) : "";
    if (streamed) {
      // Firefox and Chrome cannot restore another browser's back-forward
      // list, so a restored tab reopens the page it was showing.
      const target = history ? history.entries[history.index].url : String(options.url || "");
      const session = baseSession({
        id,
        owner: event.sender,
        kind,
        url: "about:blank",
        initialUrl: target || "about:blank",
        clientId: typeof options.clientId === "string" ? options.clientId : "",
        applicationKeybindings: sanitizeBrowserKeybindings(options.applicationKeybindings),
        openBrowserBinding: typeof options.openBrowserBinding === "string" ? options.openBrowserBinding.slice(0, 120) : "Mod+Alt+Slash",
      });
      sessions.set(id, session);
      registerOwnerCleanup(event.sender);
      createStreamContents(session, streamed);
      if (target && target !== "about:blank") void navigate(session, target).catch((error) => { session.error = error.message; emitState(session); });
      return sessionState(session);
    }
    const session = baseSession({
      id,
      owner: event.sender,
      kind,
      url: history ? "about:blank" : url,
      initialUrl: history ? history.entries[history.index].url : url,
      grantId,
      clientId: typeof options.clientId === "string" ? options.clientId : "",
      applicationKeybindings: sanitizeBrowserKeybindings(options.applicationKeybindings),
      openBrowserBinding: typeof options.openBrowserBinding === "string" ? options.openBrowserBinding.slice(0, 120) : "Mod+Alt+Slash",
    });
    session.pendingHistory = history;
    session.external = external;
    session.previewFolder = previewFolder;
    if (kind === "preview") {
      session.online = previewBelongsOnline(session, localFilePath(url));
    }
    if (privateTab) {
      installPrivateProfile();
      session.privateBrowsing = true;
      clearTimeout(privateCleanupTimer);
    }
    sessions.set(id, session);
    registerOwnerCleanup(event.sender);
    try {
      createView(session);
    } catch (error) {
      sessions.delete(id);
      throw error;
    }
    return { ...sessionState(session), partition: PARTITIONS[profileKind(session)] };
  }

  function baseSession({ id, owner, kind, url, initialUrl = url, grantId = "", clientId = "", applicationKeybindings = {}, openBrowserBinding = "Mod+Alt+Slash", agent = null }) {
    return {
      agent,
      agentLog: [],
      agentPaused: false,
      applicationChord: null,
      applicationKeybindings,
      audible: false,
      blockedPopups: [],
      certificateError: null,
      certificateException: false,
      clientId,
      contents: null,
      crashed: null,
      error: "",
      favicon: "",
      findRequestId: null,
      findResult: null,
      grantId,
      id,
      initialUrl,
      internalHomeUrl: url.startsWith("data:text/html") ? url : "",
      kind,
      lastRecordedUrl: "",
      lastUserInputAt: 0,
      loadError: null,
      localNavigation: url.startsWith("file:"),
      muted: false,
      openBrowserBinding,
      owner,
      ownerId: owner.id,
      ownerZoomFactor: 1,
      pageTabTimes: [],
      pageZoomFactor: 1,
      pendingSrc: url,
      pendingTyped: false,
      projectChordDeadline: 0,
      unresponsive: false,
      viewSize: null,
    };
  }

  function sanitizeHistory(value) {
    if (!value || !Array.isArray(value.entries)) return null;
    const entries = value.entries.slice(-MAX_RESTORED_ENTRIES).flatMap((entry) => {
      const url = String(entry?.url ?? "");
      if (!/^https?:/i.test(url)) return [];
      const pageState = typeof entry.pageState === "string" && entry.pageState.length <= MAX_PAGE_STATE_CHARS ? entry.pageState : undefined;
      return [{ url: url.slice(0, 8192), title: String(entry.title ?? "").slice(0, 300), ...(pageState ? { pageState } : {}) }];
    });
    if (!entries.length) return null;
    const offset = Math.max(0, value.entries.length - MAX_RESTORED_ENTRIES);
    const index = Math.min(Math.max(Number(value.index) - offset || 0, 0), entries.length - 1);
    return { entries, index };
  }

  // ---------------------------------------------------------------------------
  // Views
  //
  // Each Raticode (chromium) tab is a WebContentsView this module owns. The
  // studio draws an empty slot where the page goes and says where it is, in
  // which window (Raticode's or the Browser's own), and whether it shows. The
  // view follows it there. Moving a view to another window keeps the same page
  // running, so nothing reloads and media keeps playing. Hidden views stay in a
  // window, hidden, so they keep running and can still be captured.

  function viewPreferences(session) {
    return {
      partition: PARTITIONS[profileKind(session)],
      ...(session.external ? { javascript: false } : {}),
      ...(preloadPath ? { preload: preloadPath } : {}),
      sandbox: true,
      contextIsolation: true,
      nodeIntegration: false,
      nodeIntegrationInSubFrames: false,
      webSecurity: true,
      allowRunningInsecureContent: false,
      webviewTag: false,
      // The PDF viewer.
      plugins: true,
      // Background tabs slow their timers, as webview tabs did; audio keeps playing.
      backgroundThrottling: true,
    };
  }

  function createView(session) {
    if (typeof WebContentsView !== "function") throw new Error("Browser view is unavailable.");
    const view = new WebContentsView({ webPreferences: viewPreferences(session) });
    const contents = view.webContents;
    hardenGuest(contents);
    if (!sameProfile(contents.session, profile(profileKind(session)))) {
      contents.close?.();
      throw new Error("Browser view uses the wrong profile.");
    }
    session.view = view;
    session.viewWindow = null;
    session.viewShown = false;
    if (typeof view.setBackgroundColor === "function") view.setBackgroundColor("#ffffff");
    view.setBounds({ ...DEFAULT_VIEW_BOUNDS });
    view.setVisible(false);
    hostView(session, "main");
    const first = session.pendingSrc;
    session.contents = contents;
    session.pendingSrc = "";
    contents.once("destroyed", () => { if (session.contents === contents) closeSession(session); });
    configure(session);
    session.ownerZoomFactor = session.owner.getZoomFactor();
    syncZoom(session);
    if (session.pendingHistory) {
      const history = session.pendingHistory;
      session.pendingHistory = null;
      void restoreHistory(session, contents, history);
    } else if (first && first !== "about:blank") {
      session.localNavigation = first.startsWith("file:");
      const load = () => run(session, () => contents.loadURL(first));
      const proxyPending = profileKind(session) === "preview" ? offlineProxyReady : null;
      if (proxyPending) void proxyPending.then(() => (liveContents(session) === contents ? load() : undefined));
      else void load();
    } else {
      // A view that never loaded has no page yet; a webview always showed
      // about:blank first, and Rem's controls expect a page to talk to.
      void contents.loadURL("about:blank").catch(() => {});
    }
    emitState(session);
  }

  function hostWindowFor(host) {
    const window = (host === "popout" && getHostWindow("popout")) || getMainWindow();
    return window && !window.isDestroyed() ? window : null;
  }

  function hostView(session, host) {
    const window = hostWindowFor(host);
    if (!window || !session.view) return null;
    if (session.viewWindow !== window || session.viewWindow.isDestroyed?.()) {
      // Adding a view to another window takes it out of the one it was in.
      window.contentView.addChildView(session.view);
      session.viewWindow = window;
    }
    return window;
  }

  // The zoom of the page that measured a tab's slot: the Browser's own window
  // when the slot is there, Raticode's otherwise. The two can differ.
  function hostZoomFactor(session, host) {
    const popout = host === "popout" ? getHostWindow("popout") : null;
    const contents = popout && !popout.isDestroyed() ? popout.webContents : session.owner;
    let zoom = 1;
    try {
      if (contents && !contents.isDestroyed?.()) zoom = contents.getZoomFactor?.();
    } catch {
      zoom = 1;
    }
    return Number.isFinite(zoom) && zoom > 0 ? zoom : 1;
  }

  function placeView(session, options = {}) {
    if (!session.view || !liveContents(session)) return { placed: false };
    const host = options.host === "popout" ? "popout" : "main";
    hostView(session, host);
    // The studio measures in CSS pixels of the window the slot is in; that
    // window counts them zoomed. The page is zoomed like that window too.
    const zoom = hostZoomFactor(session, host);
    if (session.ownerZoomFactor !== zoom) {
      session.ownerZoomFactor = zoom;
      syncZoom(session);
    }
    const scaled = (value, low, high) => Math.min(Math.max(Number.isFinite(value) ? Math.round(value * zoom) : 0, low), high);
    const width = scaled(Number(options.width), 0, 20000);
    const height = scaled(Number(options.height), 0, 20000);
    const shown = options.visible === true && width > 0 && height > 0;
    // A preview that changes profile gets a new view in the same place.
    session.lastPlace = { ...options };
    // A hidden view keeps its last size, so its page doesn't lay out again.
    if (shown) session.view.setBounds({ x: scaled(Number(options.x), -20000, 20000), y: scaled(Number(options.y), -20000, 20000), width, height });
    session.view.setVisible(shown);
    session.viewShown = shown;
    return { placed: true, shown };
  }

  // A picture of the page, shown in its slot while Raticode draws something over it.
  async function viewSnapshot(session) {
    const contents = liveContents(session);
    if (!session.view || !contents) return { snapshot: "" };
    try {
      const image = await contents.capturePage();
      return { snapshot: image.isEmpty() ? "" : `data:image/jpeg;base64,${image.toJPEG(85).toString("base64")}` };
    } catch {
      return { snapshot: "" };
    }
  }

  // Before the Browser's own window closes: its views go back to Raticode's, hidden.
  function returnViews(window) {
    for (const session of sessions.values()) {
      if (!session.view || session.viewWindow !== window) continue;
      session.view.setVisible(false);
      session.viewShown = false;
      session.viewWindow = null;
      hostView(session, "main");
    }
  }

  function removeView(session, contents) {
    const view = session.view;
    if (!view) return;
    session.view = null;
    try {
      if (session.viewWindow && !session.viewWindow.isDestroyed()) session.viewWindow.contentView.removeChildView(view);
    } catch { /* The window is closing. */ }
    session.viewWindow = null;
    if (contents && !contents.isDestroyed()) {
      if (typeof contents.close === "function") contents.close();
      else contents.destroy?.();
    }
  }

  // Chromium only restores history into a view that has not navigated yet.
  // When restoring fails, still open the page the tab was showing.
  async function restoreHistory(session, guest, history) {
    const target = history.entries[history.index].url;
    try {
      const restore = guest.navigationHistory?.restore;
      if (typeof restore !== "function") throw new Error("History restore is unavailable.");
      await restore.call(guest.navigationHistory, history);
      if (!guest.isDestroyed() && /^(?:about:blank)?$/.test(guest.getURL())) throw new Error("History was not restored.");
    } catch {
      if (guest.isDestroyed() || !sessions.has(session.id)) return;
      await run(session, () => guest.loadURL(target));
    }
  }

  function closeSession(session) {
    if (!session || !sessions.has(session.id)) return;
    const contents = liveContents(session);
    const restoreOwnerFocus = contents?.isFocused() === true;
    sessions.delete(session.id);
    if (session.privateBrowsing && ![...sessions.values()].some((item) => item.privateBrowsing)) forgetPrivateDataSoon();
    if (session.geckoShared) notifyGeckoShared();
    session.closed = true;
    session.contents = null;
    clearTimeout(session.detachTimer);
    clearTimeout(session.moveTimer);
    session.mediaWatch?.stop();
    session.mediaWatch = null;
    emitMedia(session.owner);
    // A Gecko tab's contents call themselves Firefox; the session knows it's Gecko.
    if (isStreamed(contents) || (contents && isStreamed(session))) contents.close();
    removeView(session, contents);
    for (const [requestId, prompt] of prompts) {
      if (prompt.session === session) settlePrompt(requestId, null);
    }
    for (const [window, owner] of childWindows) {
      if (owner === session && !window.isDestroyed()) window.close();
    }
    if (restoreOwnerFocus && !session.owner.isDestroyed()) session.owner.focus();
  }

  function registerOwnerCleanup(owner) {
    if (ownersWithCleanup.has(owner)) return;
    ownersWithCleanup.add(owner);
    const ownerId = owner.id;
    owner.once("destroyed", () => closeForOwner(ownerId));
    // A reloaded or crashed studio restores its tabs as new ones, so the tabs it had belong
    // to nobody: close them, as a reload closed the old <webview> tabs, instead of leaving
    // their pages running and drawn over the reloaded window.
    owner.on("did-start-navigation", (details) => {
      if (details?.isMainFrame && !details.isSameDocument) closeForOwner(ownerId);
    });
    owner.on("render-process-gone", () => closeForOwner(ownerId));
  }

  function closeForOwner(ownerId) {
    for (const session of [...sessions.values()]) if (session.ownerId === ownerId) closeSession(session);
  }

  function closeAll() {
    for (const session of [...sessions.values()]) closeSession(session);
    // Raticode is quitting: Firefox and Chrome go with it.
    for (const engine of Object.values(streamEngines)) engine.stop();
    store.flush();
  }

  function liveContents(session) {
    const contents = session?.contents;
    return contents && !contents.isDestroyed() ? contents : null;
  }

  function sessionForContents(contents) {
    if (!contents) return null;
    for (const session of sessions.values()) if (session.contents === contents) return session;
    return null;
  }

  function ownedSession(event, id) {
    const session = typeof id === "string" ? sessions.get(id) : null;
    if (!session || session.ownerId !== event.sender.id) throw new Error("Browser session was not found.");
    return session;
  }

  // ---------------------------------------------------------------------------
  // Permissions

  async function requestPermission(contents, permission, details, kind) {
    const session = sessionForContents(contents);
    const agent = kind === "rem" || Boolean(session?.agent && !session.agent.shared);
    if (!session) return policyRules.AUTO_ALLOWED_PERMISSIONS.has(permission) && kind === "user" && permission !== "pointerLock";
    const origin = siteKey(details.requestingUrl || contents.getURL());
    const stored = siteOf(session, origin).permissions || {};
    const decision = permissionDecision({ permission, details, stored, agent });
    if (decision !== "prompt") return decision === "allow";
    const keys = permission === "openExternal"
      ? [`openExternal:${externalProtocolOf(details)}`]
      : permissionKeys(permission, details);
    const response = await prompt(session, "permission", {
      origin,
      permissions: keys.map((key) => ({
        key,
        label: key.startsWith("openExternal:") ? `Open ${key.slice("openExternal:".length).replace(/:$/, "")} links with an app on your computer` : permissionLabel(key),
      })),
    });
    if (response === "allow" || response === "block") {
      for (const key of keys) setPermissionOf(session, origin, key, response);
    }
    return response === "allow" || response === "allow-once";
  }

  function checkPermission(contents, permission, details, kind) {
    if (policyRules.AUTO_ALLOWED_PERMISSIONS.has(permission)) return kind === "user" || permission === "clipboard-sanitized-write";
    if (kind === "rem") return false;
    const session = sessionForContents(contents);
    if (!session) return false;
    const origin = siteKey(details.requestingUrl || details.securityOrigin || contents?.getURL?.() || "");
    const stored = siteOf(session, origin).permissions || {};
    const keys = permission === "media" ? permissionKeys("media", { mediaType: details.mediaType }) : [permission];
    return keys.length > 0 && keys.every((key) => stored[key] === "allow");
  }

  // ---------------------------------------------------------------------------
  // Prompts shown inside the tab: permissions, sign-in, client certificates
  // and Rem's approval requests. Never carry secrets in state.

  function prompt(session, kind, payload) {
    if (!session || session.owner.isDestroyed()) return Promise.resolve(null);
    const requestId = crypto.randomUUID();
    return new Promise((resolve) => {
      const timer = setTimeout(() => settlePrompt(requestId, null), PROMPT_TIMEOUT_MS);
      timer.unref?.();
      prompts.set(requestId, { session, kind, payload, resolve, timer, createdAt: Date.now() });
      // The page reads the prompt from the tab state (promptsFor).
      emitState(session);
    });
  }

  function settlePrompt(requestId, response) {
    const pending = prompts.get(requestId);
    if (!pending) return false;
    prompts.delete(requestId);
    clearTimeout(pending.timer);
    pending.resolve(response);
    if (sessions.has(pending.session.id)) emitState(pending.session);
    return true;
  }

  function promptsFor(session) {
    return [...prompts.entries()]
      .filter(([, item]) => item.session === session)
      .map(([requestId, item]) => ({ requestId, kind: item.kind, ...item.payload }));
  }

  // ---------------------------------------------------------------------------
  // Certificates, HTTP authentication and client certificates (app events)

  function certificateExceptionFor(url) {
    const host = hostOf(url);
    return [...certificateExceptions].some((key) => key.startsWith(`${host}|`));
  }

  function handleCertificateError(event, contents, url, error, certificate, callback, isMainFrame = true) {
    const session = sessionForContents(contents);
    if (!session) return false;
    event.preventDefault();
    const key = `${session.privateBrowsing ? "private|" : ""}${hostOf(url)}|${certificate?.fingerprint || ""}`;
    if (session.kind === "user" && certificateExceptions.has(key)) {
      session.certificateException = true;
      callback(true);
      return true;
    }
    if (isMainFrame) {
      session.certificateErrorPending = true;
      session.certificateError = {
        url,
        host: hostOf(url),
        error: String(error || "Certificate error"),
        fingerprint: certificate?.fingerprint || "",
        ...certificateSummary(certificate),
        canProceed: session.kind === "user",
      };
    }
    callback(false);
    return true;
  }

  function allowCertificate(session) {
    const failure = session.certificateError;
    if (!failure || session.kind !== "user" || !failure.fingerprint) throw new Error("There is no certificate to accept for this page.");
    certificateExceptions.add(`${session.privateBrowsing ? "private|" : ""}${failure.host}|${failure.fingerprint}`);
    session.certificateError = null;
    session.certificateException = true;
    const contents = liveContents(session);
    if (contents) void run(session, () => contents.loadURL(failure.url));
  }

  function handleLogin(event, contents, details, authInfo, callback) {
    const session = sessionForContents(contents);
    if (!session) return false;
    event.preventDefault();
    // Rem never receives or types the user's credentials.
    if (session.kind !== "user") {
      callback();
      return true;
    }
    void prompt(session, "auth", {
      host: String(authInfo?.host || hostOf(details?.url) || ""),
      realm: String(authInfo?.realm || "").slice(0, 200),
      isProxy: authInfo?.isProxy === true,
      scheme: String(authInfo?.scheme || ""),
    }).then((response) => {
      if (response && typeof response.username === "string") callback(response.username, String(response.password ?? ""));
      else callback();
    });
    return true;
  }

  function handleSelectClientCertificate(event, contents, url, list, callback) {
    const session = sessionForContents(contents);
    if (!session) return false;
    event.preventDefault();
    const host = hostOf(url);
    if (session.kind !== "user" || !Array.isArray(list) || !list.length) {
      callback();
      return true;
    }
    const remembered = clientCertificateChoices.get(host);
    const match = remembered && list.find((item) => item.fingerprint === remembered);
    if (match) {
      callback(match);
      return true;
    }
    void prompt(session, "client-certificate", {
      host,
      certificates: list.slice(0, 20).map((item, index) => ({ index, ...certificateSummary(item) })),
    }).then((response) => {
      const chosen = Number.isInteger(response?.index) ? list[response.index] : null;
      if (chosen) clientCertificateChoices.set(host, chosen.fingerprint);
      if (chosen) callback(chosen); else callback();
    });
    return true;
  }

  // ---------------------------------------------------------------------------
  // State

  function sessionState(session, fallbackUrl = "") {
    const fallback = fallbackUrl || session.initialUrl || "about:blank";
    const contents = liveContents(session);
    const base = {
      agent: session.agent ? {
        label: session.agent.label,
        shared: Boolean(session.agent.shared),
        paused: session.agentPaused,
        dialog: session.agentDialog || null,
        log: (session.agentLog || []).slice(-20),
      } : null,
      agentLabel: session.agent?.label || "",
      audible: session.audible,
      blockedPopups: session.blockedPopups,
      certificateError: session.certificateError ? { ...session.certificateError } : null,
      clientId: session.clientId,
      crashed: session.crashed,
      engine: session.engine || "raticode",
      // Firefox's own install prompt can't appear, so the studio offers one.
      firefoxAddon: session.engine === "firefox" && contents ? addonSlugFromUrl(contents.getURL()) : "",
      // Google refused to sign in because Firefox is under remote control.
      firefoxSignInBlocked: session.engine === "firefox" && session.kind === "user" && Boolean(contents && GOOGLE_REJECTED.test(contents.getURL())),
      // The same refusal in any browser that streams its tabs.
      signInBlocked: isStreamed(session) && session.kind === "user" && Boolean(contents && GOOGLE_REJECTED.test(contents.getURL())),
      error: session.error,
      // A file another app opened: no scripts, never online.
      external: session.external === true,
      favicon: session.favicon || "",
      fullscreen: session.fullscreen === true,
      id: session.id,
      loadError: session.loadError,
      muted: session.muted,
      profile: session.kind,
      prompts: promptsFor(session),
      // A local HTML preview's web content: blocked requests on this page, and
      // whether the user let this file load it.
      remoteContent: session.kind === "preview" ? { allowed: remoteContentAllowed(session), blocked: remoteBlockedCount(session) } : null,
      unresponsive: session.unresponsive,
      zoom: session.pageZoomFactor,
    };
    if (!contents) {
      return {
        ...base,
        ...(sessions.has(session.id) ? { ready: false } : {}),
        canGoBack: false,
        canGoForward: false,
        canOpenExternal: false,
        bookmarked: false,
        error: sessions.has(session.id) ? session.error : session.error || "Browser view is unavailable.",
        loading: sessions.has(session.id) ? !session.error : false,
        security: securityState({ url: fallback }),
        title: "",
        url: session.internalHomeUrl ? RATICODE_HOME_URL : fallback,
      };
    }
    const currentUrl = contents.getURL() || fallback;
    const displayUrl = session.internalHomeUrl && currentUrl === session.internalHomeUrl ? RATICODE_HOME_URL : currentUrl;
    return {
      ...base,
      ready: true,
      bookmarked: session.kind === "user" && Boolean(store.bookmarkFor(currentUrl)),
      canGoBack: contents.navigationHistory.canGoBack(),
      canGoForward: contents.navigationHistory.canGoForward(),
      canOpenExternal: canOpenInExternalBrowser(currentUrl),
      findResult: session.findResult || null,
      loading: contents.isLoading(),
      // Rem is using a shared sign-in on this page.
      remSignIn: Boolean(session.agent && !session.agent.shared && policyRules.remSignedInHost(hostOf(currentUrl), policy.remSignInSites)),
      security: securityState({ url: displayUrl === RATICODE_HOME_URL ? "about:blank" : currentUrl, certificateException: session.certificateException, certificateError: session.certificateError }),
      title: contents.getTitle(),
      url: displayUrl,
    };
  }

  function emitState(session) {
    if (session.geckoShared && sessions.get(session.id) === session) notifyGeckoShared();
    try {
      if (sessions.get(session.id) === session && liveContents(session) && !session.owner.isDestroyed()) {
        session.owner.send("gofer:browser-state", sessionState(session));
      }
    } catch (error) {
      // Electron can destroy either contents between the checks and the send.
      session.error = error instanceof Error ? error.message : String(error);
    }
  }

  // What the owner's tabs are playing: playing first, then the newest to start.
  // clientId names the owner's tab, so the bar can skip the tab on screen.
  function mediaSnapshots(ownerId) {
    return [...sessions.values()].filter((session) => session.ownerId === ownerId).flatMap((session) => {
      const media = session.mediaWatch?.snapshot();
      return media ? [{ ...media, id: session.id, clientId: session.clientId || "" }] : [];
    }).sort((a, b) => Number(b.playing) - Number(a.playing) || b.startedAt - a.startedAt);
  }

  function emitMedia(owner) {
    if (owner.isDestroyed()) return;
    const snapshots = mediaSnapshots(owner.id);
    const key = JSON.stringify(snapshots);
    if ((lastMedia.get(owner) ?? "[]") === key) return;
    lastMedia.set(owner, key);
    owner.send("gofer:browser-media", { sessions: snapshots });
  }

  function emitCommand(session, action, details = {}) {
    if (session.owner.isDestroyed()) return;
    if (browserCommandRequiresOwnerFocus(action)) session.owner.focus();
    session.owner.send("gofer:browser-command", { action, clientId: session.clientId, ...details, id: session.id });
  }

  function emitLibraryChanged(kind) {
    const owner = getMainWindow();
    if (owner && !owner.isDestroyed()) owner.webContents.send("gofer:browser-library-changed", { kind });
  }

  async function run(session, operation) {
    try {
      await operation();
    } catch (error) {
      if (/ERR_ABORTED/.test(String(error?.message))) return;
      session.error = error instanceof Error ? error.message : String(error);
      try { emitState(session); } catch { /* No live view to notify. */ }
    }
  }

  function navigate(session, value, { typed = false } = {}) {
    const contents = liveContents(session);
    if (!contents) throw new Error("Browser view is unavailable.");
    // Firefox shows its own pages, such as about:preferences, only to remote
    // control that is also allowed to run programs; Raticode never asks for that.
    if ((session.engine === "firefox" || session.engine === "gecko") && /^\s*(?:about:(?!blank\s*$)|moz-extension:|chrome:|resource:)/i.test(String(value ?? ""))) {
      throw new Error("Firefox's own pages, such as about:preferences, can't be shown in Raticode. Change Firefox settings and extensions in Settings > Browser > Firefox.");
    }
    // Chrome's own pages, such as chrome://settings, can change how Chrome
    // runs; they open only in a normal Chrome window the user controls.
    if (isStreamed(session) && session.engine !== "firefox" && isChromiumInternalPage(value)) {
      const name = engineLabel(session.engine);
      throw new Error(`${name}'s own pages, such as ${session.engine}://settings, can't be shown in Raticode tabs. Open them from Settings > Browser > ${name}, which opens ${/^[aeiou]/i.test(name) ? "an" : "a"} ${name} window.`);
    }
    const normalizedUrl = normalizeBrowserUrl(value, policy.searchUrl);
    // Typed local paths open as previews in their own profile.
    if (normalizedUrl.startsWith("file:") && session.kind !== "preview") {
      const file = localFilePath(normalizedUrl);
      if (!file) throw new Error(NETWORK_PATH_ERROR);
      resolvePath(file, { mustExist: true });
      session.owner.send("gofer:browser-open-file", { href: normalizedUrl });
      return Promise.resolve();
    }
    // A preview's profile is offline; a website typed there opens in a Browser tab.
    if (session.kind === "preview" && /^https?:/i.test(normalizedUrl)) {
      session.owner.send("gofer:browser-open-tab", { url: normalizedUrl, background: false, engine: session.engine || "raticode" });
      return Promise.resolve();
    }
    if (session.agent && !session.agent.shared && !remSiteAllowed(normalizedUrl, policy) && !normalizedUrl.startsWith("about:")) {
      throw new Error("Rem may not open that site. Change this in Settings > Browser.");
    }
    session.error = "";
    session.loadError = null;
    session.pendingTyped = typed;
    const loadUrl = browserLoadUrl(normalizedUrl);
    session.internalHomeUrl = normalizedUrl === RATICODE_HOME_URL ? loadUrl : "";
    return run(session, () => contents.loadURL(loadUrl));
  }

  // ---------------------------------------------------------------------------
  // IPC

  function browserAction(event, options = {}) {
    // Destruction of a guest can precede the renderer's cleanup IPC.
    if (["close", "adopt", "focus", "set-preferences", "viewport", "prompt-response", "firefox-view", "firefox-input", "frame-ack", "view-detached", "media-control", "place", "view-snapshot"].includes(options.action) && !sessions.has(options.id)) {
      return { closed: true, ready: false };
    }
    const session = ownedSession(event, options.id);
    switch (options.action) {
      case "adopt":
        // Rem's tabs are created before the studio picks their tab identity.
        if (session.agent && !session.clientId && typeof options.clientId === "string") session.clientId = options.clientId.slice(0, 200);
        // The studio has drawn the tab again: a Firefox or Chrome tab streams its
        // frames there, and a Raticode (chromium) view follows its slot.
        if (isStreamed(session) || session.view) {
          clearTimeout(session.detachTimer);
          return sessionState(session);
        }
        throw new Error("Browser view is unavailable.");
      case "place":
        return placeView(session, options);
      case "view-detached":
        if (!session.view) break;
        session.view.setVisible(false);
        session.viewShown = false;
        // Closing Rem's tab in the studio removes its slot. A remount draws
        // it again within moments; otherwise the tab is gone.
        if (session.agent && !session.agent.shared) {
          clearTimeout(session.detachTimer);
          session.detachTimer = setTimeout(() => { if (sessions.get(session.id) === session) closeAgentTab(session); }, VIEW_DETACH_GRACE_MS);
          session.detachTimer.unref?.();
        }
        return { ok: true };
      case "view-snapshot":
        return viewSnapshot(session);
      case "viewport": {
        const width = Number(options.width);
        const height = Number(options.height);
        session.viewSize = Number.isFinite(width) && Number.isFinite(height)
          ? { width: Math.max(0, Math.round(width)), height: Math.max(0, Math.round(height)) }
          : null;
        onViewportChanged(session);
        return { ready: Boolean(liveContents(session)) };
      }
      case "close":
        closeSession(session);
        return { closed: true };
      case "set-preferences":
        if (options.applicationKeybindings) session.applicationKeybindings = sanitizeBrowserKeybindings(options.applicationKeybindings);
        session.openBrowserBinding = typeof options.openBrowserBinding === "string" && options.openBrowserBinding
          ? options.openBrowserBinding.slice(0, 120)
          : session.openBrowserBinding;
        return sessionState(session);
      case "prompt-response": {
        const pending = prompts.get(String(options.requestId || ""));
        if (!pending || pending.session !== session) return { settled: false };
        return { settled: settlePrompt(options.requestId, sanitizePromptResponse(pending.kind, options.response)) };
      }
      default:
        break;
    }
    const contents = liveContents(session);
    if (!contents && options.action === "focus") return sessionState(session);
    if (!contents) throw new Error("Browser view is unavailable.");
    if (["firefox-view", "firefox-input", "frame-ack", "view-detached"].includes(options.action)) return firefoxViewAction(session, contents, options);
    switch (options.action) {
      case "back":
        if (contents.navigationHistory.canGoBack()) contents.navigationHistory.goBack();
        break;
      case "forward":
        if (contents.navigationHistory.canGoForward()) contents.navigationHistory.goForward();
        break;
      case "go-to-index": {
        const index = Number(options.index);
        if (Number.isInteger(index) && index >= 0 && index < contents.navigationHistory.length()) {
          contents.navigationHistory.goToIndex(index);
        }
        break;
      }
      case "history-entries":
        return historyEntries(session);
      case "focus":
        contents.focus();
        break;
      case "navigate":
        void navigate(session, options.url, { typed: options.typed === true });
        break;
      case "home":
        void navigate(session, policy.homepage || RATICODE_HOME_URL);
        break;
      case "open-external": {
        const url = contents.getURL();
        if (canOpenInExternalBrowser(url)) void run(session, () => shell.openExternal(url));
        break;
      }
      case "find": {
        const text = typeof options.text === "string" ? options.text.slice(0, 2048) : "";
        if (!text) {
          contents.stopFindInPage("clearSelection");
          session.findResult = null;
          session.findRequestId = null;
        } else {
          session.findRequestId = contents.findInPage(text, { forward: options.forward !== false, findNext: options.newSearch !== false });
        }
        break;
      }
      case "stop-find":
        contents.stopFindInPage("clearSelection");
        session.findResult = null;
        session.findRequestId = null;
        break;
      case "reload":
        reload(session, options.hard === true, options.recover === true);
        break;
      case "stop":
        contents.stop();
        break;
      case "zoom":
        changePageZoom(session, options.reset === true ? 0 : Number(options.direction) > 0 ? 1 : -1);
        break;
      case "mute":
        session.muted = options.muted === true;
        contents.setAudioMuted(session.muted);
        break;
      case "media-control":
        return session.mediaWatch ? session.mediaWatch.control(options.command) : { handled: false };
      case "toggle-devtools":
        toggleDevTools(session);
        break;
      case "print":
        void print(session);
        break;
      case "save-pdf":
        void saveAsPdf(session);
        break;
      case "save-page":
        void savePage(session);
        break;
      case "bookmark":
        return { ...sessionState(session), bookmarked: toggleBookmark(session) };
      case "allow-certificate":
        allowCertificate(session);
        break;
      case "open-blocked-popup":
        openBlockedPopup(session, options.index);
        break;
      case "allow-popups": {
        const origin = siteKey(contents.getURL());
        if (origin) updateSiteOf(session, origin, { popups: "allow" });
        for (const popup of session.blockedPopups) {
          if (/^https?:/i.test(popup.url)) session.owner.send("gofer:browser-open-tab", { url: popup.url, background: false, engine: session.engine || "raticode", ...(session.privateBrowsing ? { private: true } : {}) });
        }
        session.blockedPopups = [];
        break;
      }
      case "preview-remote":
        return setPreviewRemote(session, options.allowed !== false);
      case "dismiss-blocked-popups":
        session.blockedPopups = [];
        break;
      case "site-info":
        return siteInfo(session);
      case "site-permission": {
        const origin = siteKey(contents.getURL());
        if (!origin || typeof options.key !== "string") throw new Error("This page has no site settings.");
        if (options.key === "popups") updateSiteOf(session, origin, { popups: options.value === "allow" ? "allow" : null });
        else setPermissionOf(session, origin, options.key.slice(0, 80), ["allow", "block"].includes(options.value) ? options.value : null);
        return siteInfo(session);
      }
      case "firefox-sign-in-window":
      case "sign-in-window":
        if (!isStreamed(session)) throw new Error("This tab doesn't run in Firefox, Chrome or Edge.");
        // Rem's tabs keep their own sign-ins, which the window doesn't share.
        if (session.kind !== "user") throw new Error(`Sign in from one of your own ${engineLabel(session.engine)} tabs; Rem's tabs keep separate sign-ins.`);
        return streamSignInWindow(session.engine, signInAddress(contents));
      case "clear-site-data":
        if (isStreamed(session)) {
          return streamEngines[session.engine].clearSiteCookies(session.kind, hostOf(contents.getURL())).then(() => siteInfo(session));
        }
        return clearSiteData(siteKey(contents.getURL()), profileKind(session)).then(() => siteInfo(session));
      case "page-context":
        return pageContext(session, typeof options.selection === "string" ? options.selection : "");
      case "share-with-rem":
        shareWithRem(session, options.threadId, options.label);
        break;
      case "stop-sharing":
        stopSharing(session);
        break;
      case "take-over":
        if (!session.agent) break;
        detachAgent(session);
        session.takenOver = true;
        break;
      case "pause-rem":
        if (!session.agent) throw new Error("Rem is not using this tab.");
        session.agentPaused = options.paused === true;
        recordAgentActivity(session, { action: session.agentPaused ? "paused" : "resumed", detail: "by you", at: Date.now() });
        break;
      default:
        throw new Error(`Unknown browser action: ${options.action || "missing"}`);
    }
    // Every listener, including the tab strip, sees the change immediately.
    emitState(session);
    return sessionState(session);
  }

  let onViewportChanged = () => {};

  function siteInfo(session) {
    const contents = liveContents(session);
    const url = contents?.getURL() || "";
    const origin = siteKey(url);
    const host = hostOf(url);
    const settings = origin ? siteOf(session, origin) : {};
    return {
      origin,
      host,
      profile: session.kind,
      privateBrowsing: session.privateBrowsing === true,
      security: securityState({ url, certificateException: session.certificateException, certificateError: session.certificateError }),
      certificate: url.startsWith("https:") ? verifiedCertificates.get(host) || null : null,
      permissions: Object.entries(settings.permissions || {}).map(([key, value]) => ({
        key,
        value,
        label: key.startsWith("openExternal:") ? `Open ${key.slice(13).replace(/:$/, "")} links` : permissionLabel(key),
      })),
      popups: settings.popups || "ask",
      zoom: session.pageZoomFactor,
      remSignIn: policyRules.remSignedInHost(host, policy.remSignInSites),
    };
  }

  async function clearSiteData(origin, kind = "user", cookieHost = "") {
    if (!origin || origin === "file://") return;
    const ses = profile(kind === "rem" || kind === "private" ? kind : "user");
    const host = cookieHost || hostOf(origin);
    await ses.clearStorageData({ origin });
    clientHints.get(kind === "rem" || kind === "private" ? kind : "user")?.clear(origin);
    const cookies = await ses.cookies.get({});
    let failed = 0;
    for (const cookie of cookies) {
      if (cookieMatchesSite(cookie.domain, host)) await ses.cookies.remove(cookieUrl(cookie), cookie.name).catch(() => { failed += 1; });
    }
    if (failed) log("warn", `Could not remove ${failed} cookies while clearing ${host}; some sign-ins may remain.`);
    if (kind === "private") privateSites.delete(origin);
    else if (kind !== "rem") store.clearSite(origin);
  }

  async function sitesWithData(kind = "user") {
    const ses = profile(kind === "rem" ? "rem" : "user");
    const cookies = await ses.cookies.get({});
    const counts = new Map();
    for (const cookie of cookies) {
      const domain = String(cookie.domain || "").replace(/^\./, "");
      counts.set(domain, (counts.get(domain) || 0) + 1);
    }
    const settings = kind === "rem" ? [] : store.listSites();
    const rows = new Map();
    for (const [domain, cookieCount] of counts) rows.set(domain, { host: domain, cookies: cookieCount, settings: false });
    for (const item of settings) {
      const host = hostOf(item.origin);
      if (!host) continue;
      rows.set(host, { ...(rows.get(host) || { host, cookies: 0 }), origin: item.origin, settings: true, permissions: item.permissions || {}, zoom: item.zoom || null, popups: item.popups || null });
    }
    return [...rows.values()].sort((a, b) => a.host.localeCompare(b.host));
  }

  async function clearBrowsingData(options = {}) {
    const kind = options.profile === "rem" ? "rem" : "user";
    const ses = profile(kind);
    const range = ["hour", "day", "week", "month", "all"].includes(options.range) ? options.range : "all";
    if (options.history && kind === "user") store.clearHistory(range);
    if (options.downloads) store.clearDownloads();
    if (options.cache) await ses.clearCache();
    if (options.cookies) {
      // Electron cannot clear cookies and site storage by age, so these are
      // always cleared for all time; the UI says so.
      for (const [name, engine] of Object.entries(streamEngines)) {
        await engine.clearSiteCookies(kind, "").catch((error) => log("warn", `Could not clear ${engineLabel(name)} cookies: ${error.message}`));
      }
      await ses.clearStorageData();
      clientHints.get(kind)?.clear();
      if (kind === "rem" && policy.remSignInSites.length) await syncRemSignIns(policy.remSignInSites, []);
    }
    if (options.siteSettings && kind === "user") store.clearSites();
    for (const session of sessions.values()) emitState(session);
    emitLibraryChanged("all");
    return { cleared: true };
  }

  async function browserLibrary(event, options = {}) {
    const text = typeof options.text === "string" ? options.text.slice(0, 500) : "";
    switch (options.action) {
      case "suggest":
        return { suggestions: store.suggest(text, 8), inline: store.inlineCompletion(text) };
      case "history":
        return { history: store.searchHistory(text, options.limit || 200) };
      case "history-remove":
        store.removeHistory(options.url);
        emitLibraryChanged("history");
        return { ok: true };
      case "history-clear":
        store.clearHistory(options.range);
        emitLibraryChanged("history");
        return { ok: true };
      case "bookmarks":
        return { bookmarks: store.listBookmarks(text) };
      case "bookmark-add": {
        const bookmark = store.addBookmark({ url: options.url, title: options.title });
        emitLibraryChanged("bookmarks");
        refreshBookmarkState();
        return { bookmark };
      }
      case "bookmark-update": {
        const bookmark = store.updateBookmark(String(options.id || ""), { title: options.title, url: options.url });
        emitLibraryChanged("bookmarks");
        refreshBookmarkState();
        return { bookmark };
      }
      case "bookmark-remove":
        store.removeBookmark(String(options.id || ""));
        emitLibraryChanged("bookmarks");
        refreshBookmarkState();
        return { ok: true };
      case "downloads":
        return { downloads: store.listDownloads() };
      case "download":
        return downloadAction(String(options.command || ""), String(options.id || ""), options);
      case "download-apps":
        return downloadApps(String(options.id || ""));
      case "sites":
        return { sites: await sitesWithData(options.profile) };
      case "site-clear": {
        const host = typeof options.host === "string" ? options.host : hostOf(options.origin);
        const origins = options.origin ? [String(options.origin)] : [`https://${host}`, `http://${host}`];
        for (const origin of origins) await clearSiteData(origin, options.profile, host);
        emitLibraryChanged("sites");
        return { sites: await sitesWithData(options.profile) };
      }
      case "clear-data":
        return clearBrowsingData(options);
      case "firefox-settings":
      case "firefox-settings-save":
      case "firefox-restart":
      case "firefox-extensions":
      case "firefox-addon-search":
      case "firefox-addon-install":
      case "firefox-addon-install-file":
      case "firefox-addon-remove":
      case "firefox-profiles":
      case "firefox-profile-choose":
      case "firefox-profile-inspect":
      case "firefox-import":
      case "firefox-reset":
      case "firefox-sync":
        if (!firefoxManager) throw new Error("Firefox is not available in this version of Raticode.");
        return firefoxManager.handle(options.action, options);
      case "firefox-sign-in-window":
        return firefoxSignInWindow(typeof options.url === "string" && options.url ? options.url : "https://accounts.google.com/");
      case "engine-status":
        return engineStatus();
      case "media-sessions":
        return { sessions: mediaSnapshots(event.sender.id) };
      default: {
        // Chromium-based browsers share "<engine>-sign-in-window" and "<engine>-restart".
        const [, name, verb] = /^([a-z]+)-(sign-in-window|restart)$/.exec(String(options.action || "")) || [];
        if (name && name !== "firefox" && name !== "gecko" && streamEngines[name]) {
          if (verb === "sign-in-window") return streamSignInWindow(name, typeof options.url === "string" && options.url ? options.url : "https://accounts.google.com/");
          streamStopped(name, `Raticode is restarting ${engineLabel(name)}`);
          await streamEngines[name].stopAndWait();
          await reviveStreamTabs(name);
          return engineStatus();
        }
        throw new Error(`Unknown browser library action: ${options.action || "missing"}`);
      }
    }
  }

  function refreshBookmarkState() {
    for (const session of sessions.values()) if (session.kind === "user") emitState(session);
  }

  function focusedSession() {
    return [...sessions.values()].find((item) => liveContents(item)?.isFocused()) || null;
  }

  return {
    agentTabs,
    allAgentTabs,
    geckoSharedAction,
    geckoSharedTabs,
    shareGeckoTab,
    browserAction,
    browserLibrary,
    closeAgentTab,
    closeAll,
    closeForOwner,
    confirmAgent,
    createBrowser,
    emitCommand,
    focusedSession,
    handleCertificateError,
    handleLogin,
    handleSelectClientCertificate,
    returnViews,
    install,
    normalizeUrl: (value) => normalizeBrowserUrl(value, policy.searchUrl),
    openAgentTab,
    ownerZoom,
    policy: () => policy,
    recordAgentActivity,
    setPolicy,
    setViewportListener: (listener) => { onViewportChanged = listener; },
    firefoxStopped,
    reviveFirefoxTabs,
    reviveStreamTabs,
    streamStopped,
  };
}

// Electron reuses one Session object per partition; the storage path also
// identifies persistent profiles if a different wrapper is ever returned.
function sameProfile(actual, expected) {
  if (!actual || !expected) return false;
  if (actual === expected) return true;
  const actualPath = typeof actual.getStoragePath === "function" ? actual.getStoragePath() : undefined;
  const expectedPath = typeof expected.getStoragePath === "function" ? expected.getStoragePath() : undefined;
  return typeof actualPath === "string" && actualPath.length > 0 && actualPath === expectedPath;
}

function sanitizePromptResponse(kind, response) {
  if (kind === "permission") return ["allow", "allow-once", "block"].includes(response) ? response : null;
  if (kind === "rem-confirm") return response === "approve" ? "approve" : null;
  if (kind === "auth") {
    return response && typeof response.username === "string"
      ? { username: response.username.slice(0, 1024), password: String(response.password ?? "").slice(0, 4096) }
      : null;
  }
  if (kind === "client-certificate") return Number.isInteger(response?.index) ? { index: response.index } : null;
  return null;
}

function certificateSummary(certificate) {
  if (!certificate) return {};
  return {
    subject: String(certificate.subjectName || certificate.subject?.commonName || ""),
    issuer: String(certificate.issuerName || certificate.issuer?.commonName || ""),
    validStart: Number(certificate.validStart) || 0,
    validExpiry: Number(certificate.validExpiry) || 0,
    fingerprint: String(certificate.fingerprint || ""),
  };
}

function cookieUrl(cookie) {
  const host = String(cookie.domain || "").replace(/^\./, "");
  return `${cookie.secure ? "https" : "http"}://${host}${cookie.path || "/"}`;
}

function sanitizeBrowserKeybindings(value) {
  if (!value || typeof value !== "object" || Array.isArray(value)) return {};
  return Object.fromEntries(Object.entries(value).flatMap(([commandId, binding]) => (
    typeof commandId === "string" && commandId.length <= 120 && typeof binding === "string"
      ? [[commandId, binding.slice(0, 240)]]
      : []
  )));
}

module.exports = {
  createBrowserSessions,
  remOwnerForThread,
  sameProfile,
  sanitizePromptResponse,
};
