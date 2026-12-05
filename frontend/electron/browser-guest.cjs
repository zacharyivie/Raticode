// A Raticode (chromium) tab's page: its events, the shortcuts it catches,
// which addresses it may go to, the links, tabs and pop-ups it opens, its
// zoom and the history it records. browser-sessions.cjs passes in its tabs,
// prompts and tab helpers, and calls the functions this returns.
const {
  RATICODE_HOME_URL,
  browserContentZoomFactor,
  browserSessionShortcutAction,
} = require("./browser-utils.cjs");
const {
  EXTERNAL_PROTOCOLS,
  USER_ACTIVATION_MS,
  allowPageTab,
  clampZoom,
  classifyLoadError,
  hostOf,
  isCertificateErrorCode,
  nextZoomLevel,
  popupDecision,
  remSiteAllowed,
  siteKey,
} = require("./browser-policy.cjs");
const { watchMedia } = require("./browser-media.cjs");

// Where a file from another app (scripts off) notes the link the user clicked.
// Ask Rem reads the page in world 1918 (browser-agent-tabs.cjs) and
// browser-sessions.cjs samples the user agent in world 1919.
const LINK_CLICK_WORLD_ID = 1921;
// A clicked link's navigation follows its click within moments.
const LINK_CLICK_MS = 3000;
// The offline preview profile's proxy leads nowhere (browser-sessions.cjs);
// WebRTC there may use only proxied routes, which turns its UDP off.
const OFFLINE_WEBRTC_POLICY = "disable_non_proxied_udp";
// A page's saved scroll and form state, kept with a restored tab's history.
const MAX_PAGE_STATE_CHARS = 16 * 1024;
// The input that counts as the user's own, for links and pop-ups.
const USER_INPUT_TYPES = new Set(["mouseDown", "keyDown", "rawKeyDown", "touchStart", "gestureTap", "char"]);
const LINK_CLICK_RECORDER = `(() => {
  if (window.__raticodeLinkClick) return true;
  const state = window.__raticodeLinkClick = { url: "", at: 0 };
  const record = (event) => {
    if (!event.isTrusted || (event.type === "click" && event.button !== 0) || (event.type === "auxclick" && event.button !== 1)) return;
    const anchor = event.composedPath().find((node) => node && (node.tagName === "A" || node.tagName === "AREA"));
    if (!anchor || anchor.hasAttribute("download")) return;
    state.url = String(anchor.href || "");
    state.at = Date.now();
  };
  window.addEventListener("click", record, true);
  window.addEventListener("auxclick", record, true);
  return true;
})()`;
const LINK_CLICK_TAKE = `(() => {
  const state = window.__raticodeLinkClick;
  if (!state || !state.url) return null;
  const taken = { url: state.url, age: Date.now() - state.at };
  state.url = "";
  return taken;
})()`;

// The page reports the element it was right-clicked on; keep a bounded copy.
function contextElement(payload) {
  if (!payload || typeof payload !== "object") return null;
  const limits = { tag: 40, path: 500, role: 100, label: 500, alt: 500, title: 500, href: 2000, src: 2000, text: 8000, html: 8000 };
  const element = Object.fromEntries(Object.entries(limits).map(([key, limit]) => [key, typeof payload[key] === "string" ? payload[key].slice(0, limit) : ""]));
  return element.tag ? element : null;
}

function createBrowserGuest({
  getPolicy,
  sessions,
  childWindows,
  prompts,
  settlePrompt,
  profileKind,
  store,
  dialog,
  getMainWindow,
  log = () => {},
  platform = process.platform,
  liveContents,
  isStreamed,
  emitState,
  emitCommand,
  emitMedia,
  run,
  navigate,
  showContextMenu,
  print,
  localFilePath,
  previewMayRead,
  previewBelongsOnline,
  moveToProfile,
  siteOf,
  updateSiteOf,
  certificateExceptionFor,
  hostZoomFactor,
}) {
  // Until a view is set up it may not open anything.
  function hardenGuest(guest) {
    guest.setWindowOpenHandler(() => ({ action: "deny" }));
  }

  // ---------------------------------------------------------------------------
  // Guest wiring

  function configure(session) {
    const contents = session.contents;
    const update = () => emitState(session);
    if (profileKind(session) === "preview") {
      // WebRTC may use only proxied routes, and the offline profile's proxy leads nowhere.
      try { contents.setWebRTCIPHandlingPolicy?.(OFFLINE_WEBRTC_POLICY); } catch (error) { log("warn", `Could not limit WebRTC in a preview: ${error.message}`); }
    }
    if (session.kind === "preview" && session.external) {
      // A file from another app runs no scripts, so Raticode's preload doesn't
      // either; a script world of Raticode's own notes the links the user clicks.
      contents.on("dom-ready", () => {
        void Promise.resolve()
          .then(() => contents.executeJavaScriptInIsolatedWorld(LINK_CLICK_WORLD_ID, [{ code: LINK_CLICK_RECORDER }]))
          .catch(() => { /* Then no link in this page opens a Browser tab. */ });
      });
    }
    contents.on("input-event", (_event, input) => {
      if (USER_INPUT_TYPES.has(input?.type)) session.lastUserInputAt = Date.now();
    });
    contents.on("found-in-page", (_event, result) => {
      if (result.requestId !== session.findRequestId) return;
      session.findResult = { matches: result.matches, activeMatchOrdinal: result.activeMatchOrdinal, finalUpdate: result.finalUpdate };
      update();
    });
    contents.on("did-start-navigation", (event, _url, legacySameDocument, legacyMainFrame) => {
      const mainFrame = event?.isMainFrame ?? legacyMainFrame;
      const sameDocument = event?.isSameDocument ?? legacySameDocument;
      if (!mainFrame || sameDocument) return;
      // Prompts belong to the page that asked.
      for (const [requestId, pending] of prompts) {
        if (pending.session === session && pending.kind === "permission") settlePrompt(requestId, null);
      }
    });
    contents.on("did-start-loading", () => {
      session.error = "";
      session.loadError = null;
      session.crashed = null;
      session.findResult = null;
      session.findRequestId = null;
      update();
    });
    contents.on("did-stop-loading", update);
    contents.on("did-navigate", (_event, url) => {
      // Back and forward skip will-navigate: a file in the wrong profile moves now.
      if (session.kind === "preview" && /^file:/i.test(String(url))) setImmediate(() => moveToMatchingProfile(session, url));
      session.favicon = "";
      session.localNavigation = String(url).startsWith("file:");
      if (!session.certificateErrorPending) session.certificateError = null;
      session.certificateErrorPending = false;
      session.certificateException = certificateExceptionFor(url);
      session.blockedPopups = [];
      applySiteZoom(session, url);
      recordHistory(session, url);
      update();
    });
    contents.on("did-navigate-in-page", (_event, url, isMainFrame) => {
      if (isMainFrame) recordHistory(session, url);
      update();
    });
    contents.on("page-title-updated", (_event, title) => {
      if (session.kind === "user" && !session.privateBrowsing) store.updateTitle(contents.getURL(), title);
      update();
    });
    contents.on("page-favicon-updated", (_event, favicons) => {
      session.favicon = Array.isArray(favicons) ? String(favicons.find((item) => /^(?:https?:|data:image\/)/i.test(String(item))) || "") : "";
      update();
    });
    contents.on("did-fail-load", (_event, errorCode, errorDescription, validatedUrl, isMainFrame) => {
      if (!isMainFrame || errorCode === -3) return;
      session.error = `${errorDescription}: ${validatedUrl}`;
      session.loadError = { code: errorCode, url: validatedUrl, ...classifyLoadError(errorCode, errorDescription) };
      if (isCertificateErrorCode(errorCode) && !session.certificateError) {
        session.certificateError = { url: validatedUrl, host: hostOf(validatedUrl), error: errorDescription };
      }
      update();
    });
    contents.on("render-process-gone", (_event, details) => {
      // Raticode ended a stuck page to reload it (reload's recover): reload it
      // now that its page process is gone, without reporting a crash.
      if (session.reloadWhenGone) {
        const hard = session.reloadWhenGone === "hard";
        session.reloadWhenGone = "";
        reload(session, hard);
        return;
      }
      session.crashed = { reason: details?.reason || "crashed" };
      session.error = `Browser renderer stopped: ${session.crashed.reason}`;
      update();
    });
    contents.on("unresponsive", () => { session.unresponsive = true; update(); });
    // A page's own full screen (a video's button): the view fills its window,
    // and the window goes full screen as it did for webview tabs.
    contents.on("enter-html-full-screen", () => {
      session.fullscreen = true;
      const window = session.viewWindow;
      if (window && !window.isDestroyed() && !window.isFullScreen?.()) {
        session.fullscreenWindow = window;
        window.setFullScreen?.(true);
      }
      update();
    });
    contents.on("leave-html-full-screen", () => {
      session.fullscreen = false;
      const window = session.fullscreenWindow;
      session.fullscreenWindow = null;
      if (window && !window.isDestroyed() && window.isFullScreen?.()) window.setFullScreen?.(false);
      update();
    });
    contents.on("responsive", () => { session.unresponsive = false; update(); });
    contents.on("audio-state-changed", (event) => {
      session.audible = typeof event?.audible === "boolean" ? event.audible : contents.isCurrentlyAudible();
      update();
    });
    session.mediaWatch = watchMedia(contents, {
      audible: () => session.audible === true,
      muted: () => session.muted === true,
      onChange: () => emitMedia(session.owner),
    });
    // Pages with unsaved work ask before leaving, as in any browser.
    contents.on("will-prevent-unload", (event) => {
      if (session.agent && !session.agent.shared) { event.preventDefault(); return; }
      const owner = getMainWindow();
      const choice = dialog.showMessageBoxSync(owner && !owner.isDestroyed() ? owner : undefined, {
        type: "question",
        buttons: ["Leave", "Stay"],
        defaultId: 1,
        cancelId: 1,
        message: "Leave this site?",
        detail: "Changes you made may not be saved.",
      });
      if (choice === 0) event.preventDefault();
    });
    const guardNavigation = (event, url) => {
      if (!isAllowedNavigation(session, url)) event.preventDefault();
    };
    contents.on("will-navigate", (event, url) => {
      if (handOffPreviewNavigation(session, url)) event.preventDefault();
      else if (moveToMatchingProfile(session, url)) event.preventDefault();
      else guardNavigation(event, url);
    });
    contents.on("will-redirect", guardNavigation);
    contents.on("ipc-message", (event, channel, payload) => {
      if (event.senderFrame !== contents.mainFrame) return;
      if (channel === "gofer:browser-link-clicked") {
        openPageLink(session, payload?.url, { background: payload?.disposition === "background" });
      }
      if (channel === "gofer:browser-zoom" && (payload?.direction === 1 || payload?.direction === -1)) {
        changePageZoom(session, payload.direction);
      }
      if (channel === "gofer:browser-context-element") session.contextElement = contextElement(payload);
      if (channel === "gofer:browser-navigation" && payload?.action === "back" && contents.navigationHistory.canGoBack()) {
        contents.navigationHistory.goBack();
      }
    });
    contents.on("before-input-event", (event, input) => {
      const action = browserSessionShortcutAction(session, input, platform);
      if (!action) return;
      if (action === "stop-loading") {
        if (!contents.isLoading()) return;
        event.preventDefault();
        contents.stop();
        return;
      }
      event.preventDefault();
      runShortcut(session, action);
    });
    contents.setWindowOpenHandler((details) => openWindow(session, details));
    contents.on("did-create-window", (window) => hardenChildWindow(session, window));
    contents.on("context-menu", (_event, params) => showContextMenu(session, params));
  }

  function runShortcut(session, action) {
    const contents = liveContents(session);
    if (!contents) return;
    if (action === "chord-pending") return;
    if (action.startsWith("command:")) {
      emitCommand(session, "application-shortcut", { commandId: action.slice("command:".length) });
      return;
    }
    switch (action) {
      case "reload": reload(session, false); return;
      case "reload-hard": reload(session, true); return;
      case "back": if (contents.navigationHistory.canGoBack()) contents.navigationHistory.goBack(); return;
      case "forward": if (contents.navigationHistory.canGoForward()) contents.navigationHistory.goForward(); return;
      case "home": void navigate(session, getPolicy().homepage || RATICODE_HOME_URL); return;
      case "zoom-in": changePageZoom(session, 1); return;
      case "zoom-out": changePageZoom(session, -1); return;
      case "zoom-reset": changePageZoom(session, 0); return;
      case "toggle-devtools": toggleDevTools(session); return;
      case "print": void print(session); return;
      default: emitCommand(session, action);
    }
  }

  // recover: the tab's page stopped answering and its owner chose to start it
  // again. A stuck page can't reload itself, so its page process is ended
  // first and the page reloads once it's gone (render-process-gone), keeping
  // the back/forward list (see browserRecovery.js).
  function reload(session, hard, recover = false) {
    const contents = liveContents(session);
    if (!contents) return;
    if (recover && session.unresponsive && !isStreamed(contents) && typeof contents.forcefullyCrashRenderer === "function") {
      session.unresponsive = false;
      session.reloadWhenGone = hard ? "hard" : "soft";
      contents.forcefullyCrashRenderer();
      return;
    }
    // A failed load leaves nothing to reload; retry its address instead.
    const failed = session.loadError?.url || (!contents.getURL() || contents.getURL() === "about:blank" ? session.initialUrl : "");
    session.crashed = null;
    session.loadError = null;
    if (failed && failed !== "about:blank") {
      void run(session, () => contents.loadURL(failed));
      return;
    }
    if (hard) contents.reloadIgnoringCache(); else contents.reload();
  }

  function toggleDevTools(session) {
    const contents = liveContents(session);
    if (!contents || isStreamed(contents)) return;
    if (contents.isDevToolsOpened()) contents.closeDevTools();
    else contents.openDevTools({ mode: "detach" });
  }

  function isAllowedNavigation(session, value) {
    let url;
    try { url = new URL(value); } catch { return false; }
    if (session.agent && !session.agent.shared) {
      if (url.protocol === "about:" || url.protocol === "blob:") return true;
      return remSiteAllowed(url.toString(), getPolicy());
    }
    if (["http:", "https:", "about:", "blob:"].includes(url.protocol)) return true;
    // App links such as mailto: continue to Chromium, which asks the user first.
    if (EXTERNAL_PROTOCOLS.has(url.protocol) && session.kind === "user") return true;
    if (url.protocol !== "file:" || session.kind !== "preview") return false;
    const file = localFilePath(url);
    return Boolean(file) && previewMayRead(session, file);
  }

  // ---------------------------------------------------------------------------
  // Links, tabs and popups

  function userActivated(session) {
    return Date.now() - session.lastUserInputAt <= USER_ACTIVATION_MS;
  }

  // A preview never turns into a website in its own profile, and only a link
  // the user really clicked opens one in a Browser tab. A click anywhere else,
  // or a key press, doesn't let the page's scripts (or a meta refresh) send
  // the user to an address that carries what the page read off.
  // - A page that runs scripts: Raticode's preload hands clicked links over
  //   before any navigation starts, so every navigation to a website here is
  //   the page's own and goes nowhere.
  // - A file from another app (scripts off, so no preload): Raticode's own
  //   script world noted the link the user clicked; only that address opens.
  function handOffPreviewNavigation(session, value) {
    if (session.kind !== "preview") return false;
    if (!/^(?:https?|wss?):/i.test(String(value ?? ""))) return false;
    openIfClickedLink(session, value, {});
    return true;
  }

  function openIfClickedLink(session, value, { background = false }) {
    const blocked = () => log("warn", "Blocked a local preview from opening a website on its own.");
    const contents = liveContents(session);
    if (!session.external || !contents || typeof contents.executeJavaScriptInIsolatedWorld !== "function") {
      blocked();
      return;
    }
    void Promise.resolve()
      .then(() => contents.executeJavaScriptInIsolatedWorld(LINK_CLICK_WORLD_ID, [{ code: LINK_CLICK_TAKE }]))
      .then((clicked) => {
        if (clickedLinkMatches(clicked, value)) openPageLink(session, value, { background });
        else blocked();
      }, blocked);
  }

  function clickedLinkMatches(clicked, value) {
    if (!clicked || typeof clicked.url !== "string" || !(Number(clicked.age) >= 0 && Number(clicked.age) <= LINK_CLICK_MS)) return false;
    try { return new URL(clicked.url).href === new URL(String(value)).href; } catch { return false; }
  }

  // A preview's file opens in the profile its remote-content choice says, so
  // a page moving within its folder can't carry the online profile with it.
  function moveToMatchingProfile(session, value) {
    if (session.kind !== "preview" || session.external || !session.view) return false;
    const file = localFilePath(value);
    if (!file || !isAllowedNavigation(session, value)) return false;
    const online = previewBelongsOnline(session, file);
    if ((session.online === true) === online) return false;
    setImmediate(() => moveToProfile(session, online, String(value)));
    return true;
  }

  function openPageLink(session, value, { background = false } = {}) {
    if (session.owner.isDestroyed()) return;
    let url;
    try { url = new URL(value); } catch { return; }
    if (url.protocol === "file:") {
      // Local previews hand links to the studio, which checks the destination's
      // own path grant and reports missing files. Never grant remote pages this route.
      if (session.kind !== "preview" || !/^file:/i.test(liveContents(session)?.getURL() || "")) return;
      // A link to a network share isn't a file on this computer.
      if (!localFilePath(url)) return;
      // A file from another app stays scripts-off through its own links, including
      // one back to itself, so a click can't reopen it (or a sibling) with scripts on.
      session.owner.send("gofer:browser-open-file", { href: url.toString(), fromPage: true, ...(session.external ? { external: true } : {}) });
      return;
    }
    if (!["http:", "https:"].includes(url.protocol)) return;
    if (!allowPageTab(session)) {
      log("warn", "Blocked a burst of new tabs from one page.");
      return;
    }
    // Pages and Rem never take the user's view; only user clicks may.
    const foreground = !background && !session.agent && userActivated(session);
    session.owner.send("gofer:browser-open-tab", { url: url.toString(), background: !foreground, engine: session.engine || "raticode", ...(session.privateBrowsing ? { private: true } : {}) });
  }

  function openWindow(session, details = {}) {
    const contents = liveContents(session);
    if (!contents) return { action: "deny" };
    if (session.kind === "preview") {
      // Only a link the user clicked opens a tab from a local file, never its
      // scripts, even right after a click (see handOffPreviewNavigation).
      openIfClickedLink(session, details.url, { background: details.disposition === "background-tab" });
      return { action: "deny" };
    }
    const origin = siteKey(contents.getURL());
    const decision = popupDecision({
      url: details.url,
      disposition: details.disposition,
      features: details.features,
      postBody: details.postBody,
      agent: Boolean(session.agent && !session.agent.shared),
      lastUserInputAt: session.lastUserInputAt,
      popupsAllowed: siteOf(session, origin).popups === "allow",
    });
    if (decision.kind === "same-tab") {
      // loadURL skips will-navigate, so Rem's site rules are checked here.
      if (!isAllowedNavigation(session, details.url)) {
        log("warn", "Blocked a page from opening a site Rem may not open.");
        return { action: "deny" };
      }
      void run(session, () => contents.loadURL(details.url));
      return { action: "deny" };
    }
    if (decision.kind === "blocked") {
      session.blockedPopups = [...session.blockedPopups, { url: String(details.url || "about:blank").slice(0, 2048) }].slice(-5);
      emitState(session);
      return { action: "deny" };
    }
    if (decision.kind === "tab") {
      openPageLink(session, details.url, { background: decision.background });
      return { action: "deny" };
    }
    if (decision.kind === "window") {
      const owner = getMainWindow();
      return {
        action: "allow",
        outlivesOpener: false,
        overrideBrowserWindowOptions: {
          width: decision.width,
          height: decision.height,
          autoHideMenuBar: true,
          backgroundColor: "#ffffff",
          ...(owner && !owner.isDestroyed() ? { parent: owner } : {}),
          webPreferences: {
            contextIsolation: true,
            nodeIntegration: false,
            sandbox: true,
            webSecurity: true,
            allowRunningInsecureContent: false,
          },
        },
      };
    }
    return { action: "deny" };
  }

  // Sign-in popups keep window.opener, but nothing else: no further popups,
  // web-only navigation, and the site's origin always in the title bar.
  function hardenChildWindow(session, window) {
    childWindows.set(window, session);
    window.once("closed", () => childWindows.delete(window));
    window.setMenuBarVisibility(false);
    const contents = window.webContents;
    const title = () => {
      if (window.isDestroyed()) return;
      const host = hostOf(contents.getURL());
      window.setTitle(`${host || "Sign in"} — ${contents.getTitle() || "Raticode"}`);
    };
    contents.on("page-title-updated", (event) => { event.preventDefault(); title(); });
    contents.on("did-navigate", title);
    contents.setWindowOpenHandler(({ url }) => {
      openPageLink(session, url, { background: false });
      return { action: "deny" };
    });
    const guard = (event, url) => {
      if (!/^(?:https?:|about:blank|blob:)/i.test(String(url))) event.preventDefault();
    };
    contents.on("will-navigate", guard);
    contents.on("will-redirect", guard);
  }

  function openBlockedPopup(session, index) {
    const popup = session.blockedPopups[Number(index)];
    if (!popup) return;
    session.blockedPopups = session.blockedPopups.filter((_item, position) => position !== Number(index));
    if (/^https?:/i.test(popup.url)) session.owner.send("gofer:browser-open-tab", { url: popup.url, background: false, engine: session.engine || "raticode", ...(session.privateBrowsing ? { private: true } : {}) });
    emitState(session);
  }

  // ---------------------------------------------------------------------------
  // Zoom

  function applySiteZoom(session, url) {
    const origin = siteKey(url);
    session.pageZoomFactor = clampZoom(origin ? siteOf(session, origin).zoom || 1 : 1);
    syncZoom(session);
  }

  function changePageZoom(session, direction) {
    const contents = liveContents(session);
    if (!contents) return;
    session.pageZoomFactor = direction === 0 ? 1 : nextZoomLevel(session.pageZoomFactor, direction);
    const origin = siteKey(contents.getURL());
    if (origin && session.kind !== "rem") updateSiteOf(session, origin, { zoom: session.pageZoomFactor === 1 ? null : session.pageZoomFactor });
    syncZoom(session);
    emitState(session);
  }

  function ownerZoom(event) {
    const ownerZoomFactor = event.sender.getZoomFactor();
    for (const session of sessions.values()) {
      if (session.ownerId !== event.sender.id) continue;
      // A tab in the Browser's own window keeps that window's zoom.
      const zoom = hostZoomFactor(session, session.lastPlace?.host);
      if (session.ownerZoomFactor === zoom) continue;
      session.ownerZoomFactor = zoom;
      syncZoom(session);
    }
    return { zoomFactor: ownerZoomFactor };
  }

  function syncZoom(session) {
    const contents = liveContents(session);
    if (!contents) return;
    // Firefox and Chrome lay the page out smaller instead; the studio's own
    // zoom already reaches them through the view's pixel ratio.
    if (isStreamed(contents)) {
      contents.setPageZoom(session.pageZoomFactor);
      return;
    }
    contents.setZoomFactor(browserContentZoomFactor(session.ownerZoomFactor, session.pageZoomFactor));
  }

  // ---------------------------------------------------------------------------
  // History

  function recordHistory(session, url) {
    // A shared Gecko tab's history is Firefox's own.
    if (session.kind !== "user" || session.privateBrowsing || session.geckoShared || !/^https?:/i.test(String(url))) return;
    const key = String(url).split("#", 1)[0];
    if (key === session.lastRecordedUrl) return;
    session.lastRecordedUrl = key;
    store.recordVisit({ url, title: liveContents(session)?.getTitle() || "", typed: session.pendingTyped });
    session.pendingTyped = false;
  }

  function historyEntries(session) {
    const contents = liveContents(session);
    if (!contents) return { entries: [], index: 0 };
    const nav = contents.navigationHistory;
    const entries = typeof nav.getAllEntries === "function"
      ? nav.getAllEntries()
      : Array.from({ length: nav.length() }, (_item, index) => nav.getEntryAtIndex(index));
    return {
      index: typeof nav.getActiveIndex === "function" ? nav.getActiveIndex() : entries.length - 1,
      entries: entries.map((entry) => ({
        url: String(entry?.url ?? ""),
        title: String(entry?.title ?? ""),
        ...(typeof entry?.pageState === "string" && entry.pageState.length <= MAX_PAGE_STATE_CHARS ? { pageState: entry.pageState } : {}),
      })),
    };
  }

  return {
    changePageZoom,
    configure,
    hardenGuest,
    historyEntries,
    openBlockedPopup,
    openPageLink,
    ownerZoom,
    reload,
    syncZoom,
    toggleDevTools,
  };
}

module.exports = { MAX_PAGE_STATE_CHARS, createBrowserGuest };
