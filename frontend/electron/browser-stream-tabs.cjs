// Firefox and Chrome modes: tabs streamed from a browser without a window.
// Which browser a tab streams from, making its contents and wiring their
// events, the studio's view and input actions, the page dialogs and file
// choosers Raticode shows for it, and the browser stopping, signing in in a
// window of its own and starting again. browser-sessions.cjs passes in its
// tabs, the streaming browsers and its tab helpers, and calls the functions
// this returns.
const { FirefoxContents } = require("./firefox-contents.cjs");
const { ChromiumContents } = require("./chromium-contents.cjs");
const { addressWithoutQuery, hostOf } = require("./browser-policy.cjs");

// Google's "Couldn't sign you in · This browser or app may not be secure" page.
const GOOGLE_REJECTED = /^https:\/\/accounts\.google\.com\/(?:v\d+\/)?signin\/rejected/i;

function createBrowserStreamTabs({
  getPolicy,
  sessions,
  streamEngines,
  nativeImage = null,
  clipboard,
  dialog,
  getMainWindow,
  log = () => {},
  platform = process.platform,
  closeSession,
  liveContents,
  emitState,
  // From the factories browser-sessions.cjs makes after this one; it passes
  // functions that call them, which run only once a tab streams.
  configure,
  syncZoom,
  openPageLink,
  showMessage,
  closeAgentTab,
  firefoxDownloadBegan,
  firefoxDownloadEnded,
}) {
  // The chosen web browser when it is one that streams, otherwise "".
  function streamEngine() {
    const name = getPolicy().engine;
    return name !== "raticode" && streamEngines[name] ? name : "";
  }

  // The streamed browser a new tab asked for: "" for Raticode (chromium) and
  // for Raticode (gecko), whose window the studio places itself. A request
  // without a browser, from a window older than per-tab browsers, gets the
  // default from Settings > Browser.
  function tabStreamEngine(requested) {
    if (typeof requested !== "string" || !requested) return streamEngine();
    if (requested === "raticode" || requested === "gecko") return "";
    if (streamEngines[requested]) return requested;
    throw new Error(`${engineLabel(requested)} is not available in this version of Raticode.`);
  }

  // A session or tab contents that streams from Firefox or Chrome.
  function isStreamed(item) {
    const name = item?.engine;
    // Only Rem's Gecko tabs are sessions here; the user's Gecko tab never is.
    return Boolean(name && name !== "raticode" && streamEngines[name]);
  }

  function engineLabel(name) {
    if (name === "firefox") return "Firefox";
    if (!name || name === "raticode") return "Raticode (chromium)";
    if (name === "gecko") return "Raticode (gecko)";
    return streamEngines[name]?.browser?.name || String(name);
  }

  // Whether each browser that can stream tabs is installed, by engine name.
  function engineStatus() {
    const missing = { available: false, executable: "", running: false };
    const status = { firefox: missing, chrome: missing, edge: missing };
    for (const [name, engine] of Object.entries(streamEngines)) if (name !== "gecko") status[name] = engine.status();
    return status;
  }

  function createStreamContents(session, name, { adopt = "" } = {}) {
    const engine = streamEngines[name];
    const Contents = name === "firefox" || name === "gecko" ? FirefoxContents : ChromiumContents;
    const contents = new Contents({
      engine,
      ...(adopt ? { adopt } : {}),
      kind: session.kind === "rem" ? "rem" : "user",
      nativeImage,
      clipboard: { writeText: (text) => clipboard.writeText(text) },
      log,
      platform,
    });
    if (session.agent && !session.agent.shared) {
      // Rem's own tabs check page navigations against its site rules, and
      // start with copies of the sign-ins the user shares.
      contents.guardNavigation = true;
      const sites = [...getPolicy().remSignInSites];
      contents.ready = contents.ready.then(() => engine.mirrorSignIns(sites).catch((error) => {
        log("warn", `Could not share sign-ins with Rem's ${engineLabel(name)} tabs: ${error.message}`);
      }));
      contents.ready.catch(() => {});
    }
    // A shared tab already shows its page.
    if (adopt) contents.url = session.initialUrl || contents.url;
    session.engine = name;
    session.contents = contents;
    session.pendingSrc = "";
    contents.once("destroyed", () => closeSession(session));
    configure(session);
    configureStream(session);
    syncZoom(session);
    return contents;
  }

  // Firefox tabs name their events firefox-*, Chrome tabs stream-*.
  function configureStream(session) {
    const contents = session.contents;
    const prefix = contents.eventPrefix || "firefox";
    const send = (channel, payload) => {
      if (sessions.get(session.id) === session && !session.owner.isDestroyed()) session.owner.send(channel, { ...payload, id: session.id });
    };
    contents.on(`${prefix}-frame`, (frame) => send("gofer:browser-frame", frame));
    for (const kind of ["cursor", "select", "highlight", "focus"]) {
      contents.on(`${prefix}-${kind}`, (details = {}) => send("gofer:browser-firefox", { ...details, kind }));
    }
    contents.on(`${prefix}-ready`, () => emitState(session));
    contents.on(`${prefix}-open-tab`, ({ url }) => openPageLink(session, url));
    contents.on(`${prefix}-dialog`, (details) => void answerFirefoxDialog(session, contents, details));
    contents.on(`${prefix}-file-dialog`, (details) => void chooseFirefoxFiles(session, contents, details));
    contents.on(`${prefix}-download-begin`, (details) => firefoxDownloadBegan(session, details));
    contents.on(`${prefix}-download-end`, (details) => firefoxDownloadEnded(details, session));
  }

  function firefoxViewAction(session, contents, options) {
    if (!isStreamed(contents)) throw new Error("This tab does not stream.");
    switch (options.action) {
      case "firefox-view":
        clearTimeout(session.detachTimer);
        contents.setView({ width: options.width, height: options.height, scale: options.scale }, options.visible === true);
        return { ok: true };
      case "firefox-input":
        contents.handleInput(options.events);
        return { ok: true };
      case "frame-ack":
        contents.ackFrame(options.seq);
        return { ok: true };
      case "view-detached":
        contents.setView(null, false);
        // Closing Rem's tab in the studio removes its view. A remount
        // attaches again within moments; otherwise the tab is gone.
        if (session.agent && !session.agent.shared) {
          clearTimeout(session.detachTimer);
          session.detachTimer = setTimeout(() => { if (sessions.get(session.id) === session) closeAgentTab(session); }, 3000);
          session.detachTimer.unref?.();
        }
        return { ok: true };
      default:
        throw new Error(`Unknown browser action: ${options.action}`);
    }
  }

  // Firefox shows no dialogs of its own without a window, so Raticode asks.
  async function answerFirefoxDialog(session, contents, details) {
    // Rem answers dialogs in its own tabs with browser_handle_dialog.
    if (session.agent && !session.agent.shared) return;
    // A shared Gecko tab's dialog shows in Gecko's own window, where the user
    // answers it, or Rem does with browser_handle_dialog.
    if (session.geckoShared) return;
    const host = hostOf(contents.getURL()) || "This page";
    let accept = true;
    let text;
    if (details.type === "alert") {
      await showMessage({ type: "info", message: `${host} says`, detail: details.message, buttons: ["OK"] });
    } else if (details.type === "beforeunload") {
      accept = await showMessage({ type: "question", buttons: ["Leave", "Stay"], defaultId: 1, cancelId: 1, message: "Leave this site?", detail: "Changes you made may not be saved." }) === 0;
    } else {
      const prompt = details.type === "prompt";
      const detail = prompt
        ? `${details.message}\n\n${engineLabel(session.engine)} tabs cannot type an answer here. OK sends ${details.defaultValue ? `the suggested answer "${details.defaultValue}"` : "an empty answer"}.`
        : details.message;
      accept = await showMessage({ type: "question", message: `${host} says`, detail, buttons: ["OK", "Cancel"], defaultId: 0, cancelId: 1 }) === 0;
      if (prompt) text = details.defaultValue || "";
    }
    if (liveContents(session) === contents) await contents.answerDialog(accept, text).catch(() => {});
  }

  async function chooseFirefoxFiles(session, contents, details) {
    // Rem attaches files with browser_file_upload, which checks its folders.
    if (!details.element || session.agent && !session.agent.shared) return;
    const owner = getMainWindow();
    const options = { title: "Choose files to upload", properties: details.multiple ? ["openFile", "multiSelections"] : ["openFile"] };
    try {
      const result = owner && !owner.isDestroyed() ? await dialog.showOpenDialog(owner, options) : await dialog.showOpenDialog(options);
      if (result.canceled || !result.filePaths?.length || liveContents(session) !== contents) return;
      await contents.setFiles(details.element, result.filePaths);
    } catch (error) {
      log("warn", `Could not attach files in ${/^[aeiou]/i.test(engineLabel(session.engine)) ? "an" : "a"} ${engineLabel(session.engine)} tab: ${error.message}`);
    }
  }

  // Firefox or Chrome stopped. Its tabs stay open and start it again when reloaded.
  function streamStopped(name, reason = `${engineLabel(name)} stopped`) {
    for (const session of [...sessions.values()]) {
      // A shared Gecko tab ends with Gecko; the user shares it again.
      if (session.geckoShared && session.engine === name) closeSession(session);
      else if (session.engine === name) liveContents(session)?.markDead(reason);
    }
  }

  function firefoxStopped(reason = "Firefox stopped") {
    streamStopped("firefox", reason);
  }

  // Google, and some other sites, refuse to sign in while Firefox or Chrome
  // is under remote control. Both tell every page they are automated while
  // Raticode controls them, so the user signs in in a normal window on the
  // same profile instead. The tabs come back when that window closes.
  async function streamSignInWindow(name, url) {
    const engine = streamEngines[name];
    if (!engine) throw new Error(`${engineLabel(name)} is not available in this version of Raticode.`);
    if (engine.signingIn) return { alreadyOpen: true };
    streamStopped(name, `${engineLabel(name)} is open in a window for signing in. Close that window to come back here`);
    return engine.openSignInWindow(url);
  }

  function firefoxSignInWindow(url) {
    return streamSignInWindow("firefox", url);
  }

  // Where to sign in from a tab: Google's sign-in page after its refusal,
  // otherwise the page the tab shows. The address goes on the browser's
  // command line, which other accounts on this computer can read, so the
  // page's query string and fragment are left off.
  function signInAddress(contents) {
    const current = contents.getURL();
    if (!GOOGLE_REJECTED.test(current)) return /^https?:/i.test(current) ? addressWithoutQuery(current) : "https://accounts.google.com/";
    const earlier = contents.navigationHistory.getAllEntries().map((entry) => entry.url).reverse().find((url) => /^https?:/i.test(url) && hostOf(url) !== "accounts.google.com");
    return earlier && /(?:^|\.)(?:google\.[a-z.]+|youtube\.com)$/i.test(hostOf(earlier))
      ? `https://accounts.google.com/ServiceLogin?continue=${encodeURIComponent(addressWithoutQuery(earlier))}`
      : "https://accounts.google.com/";
  }

  // After Raticode restarts Firefox or Chrome, its tabs reopen their pages.
  async function reviveStreamTabs(name) {
    const engine = streamEngines[name];
    if (!engine) return;
    const waiting = [];
    for (const session of sessions.values()) {
      const contents = liveContents(session);
      if (session.engine === name && contents?.dead) waiting.push(contents.reloadPage(false).catch(() => {}));
    }
    if (!waiting.length && streamEngine() === name) await engine.ensure().catch((error) => log("warn", `${engineLabel(name)} did not start again: ${error.message}`));
    await Promise.all(waiting);
  }

  function reviveFirefoxTabs() {
    return reviveStreamTabs("firefox");
  }

  return {
    streamEngine,
    tabStreamEngine,
    isStreamed,
    engineLabel,
    engineStatus,
    createStreamContents,
    firefoxViewAction,
    streamStopped,
    firefoxStopped,
    streamSignInWindow,
    firefoxSignInWindow,
    signInAddress,
    reviveStreamTabs,
    reviveFirefoxTabs,
  };
}

module.exports = { GOOGLE_REJECTED, createBrowserStreamTabs };
