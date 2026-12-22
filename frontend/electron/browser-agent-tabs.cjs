// Rem's browser tabs and the user's tabs shared with Rem: the tabs Rem
// opens, its approval requests and activity, sharing a Raticode (chromium)
// tab, sharing the user's Raticode (gecko) tab, and Ask Rem's page reader.
// browser-sessions.cjs passes in its tabs, prompts and tab helpers, and calls
// the functions this returns.
const crypto = require("node:crypto");
const { PAGE_AGENT } = require("./agent-browser.cjs");
const { PARTITIONS } = require("./browser-policy.cjs");

// browser-sessions.cjs uses worlds 1919 and 1921 for its own page scripts.
const PAGE_CONTEXT_WORLD_ID = 1918;

function createBrowserAgentTabs({
  sessions,
  prompts,
  prompt,
  settlePrompt,
  promptsFor,
  sanitizePromptResponse,
  streamEngines,
  streamEngine,
  engineLabel,
  gecko,
  getMainWindow,
  onGeckoShared,
  baseSession,
  createView,
  createStreamContents,
  closeSession,
  registerOwnerCleanup,
  liveContents,
  emitState,
  emitCommand,
  remOwnerForThread,
}) {
  // ---------------------------------------------------------------------------
  // Rem

  // The browser Rem asked for, or the default from Settings > Browser. Rem
  // uses Raticode (gecko) only when it asks for it and the user lets it.
  function agentStreamEngine(requested) {
    const wanted = requested === "chromium" ? "raticode" : requested;
    if (wanted === "gecko") {
      if (!gecko) throw new Error("Rem can't use Raticode (gecko) in this version of Raticode.");
      if (!gecko.status().enabled) throw new Error(gecko.offMessage || "Turn on \"Let Rem use Raticode (gecko)\" in Settings > Browser.");
      return "gecko";
    }
    if (wanted === "raticode") return "";
    if (typeof wanted === "string" && wanted) {
      if (!streamEngines[wanted] || wanted === "gecko") throw new Error(`Rem can't open tabs in ${engineLabel(wanted)}. Use chromium, gecko, firefox, chrome or edge.`);
      return wanted;
    }
    return streamEngine();
  }

  function openAgentTab({ agent, label, engine: requested = "" }) {
    const mainWindow = getMainWindow();
    if (!mainWindow || mainWindow.isDestroyed() || mainWindow.webContents.isDestroyed()) {
      throw new Error("The Raticode window is closed. Open Raticode and retry.");
    }
    const owner = mainWindow.webContents;
    const streamed = agentStreamEngine(requested);
    if (streamed === "gecko") {
      const found = gecko.status();
      if (!found.executable || found.problem) throw new Error(found.problem || "Firefox was not found, so Raticode (gecko) can't start. Use browser: \"chromium\".");
    } else if (streamed && !streamEngines[streamed].status().available) {
      const name = engineLabel(streamed);
      // Rem named this browser: it can pick another. Otherwise the user's
      // default from Settings > Browser is missing, which only they can fix.
      if (requested) throw new Error(`${name} is not installed on this computer. Retry with browser: "chromium".`);
      throw new Error(`${name} is the default browser in Settings > Browser, but it is not installed. Ask the user to install ${name} or choose Raticode (chromium) as the default browser.`);
    }
    const session = baseSession({ id: crypto.randomUUID(), owner, kind: "rem", url: "about:blank", agent: { id: agent, label, shared: false } });
    sessions.set(session.id, session);
    registerOwnerCleanup(owner);
    if (streamed) createStreamContents(session, streamed);
    else {
      try {
        createView(session);
      } catch (error) {
        sessions.delete(session.id);
        throw error;
      }
    }
    owner.send("gofer:browser-agent-open", { id: session.id, label, partition: PARTITIONS.rem, engine: streamed || "raticode" });
    return session;
  }

  function agentTabs(agent) {
    return [...sessions.values()].filter((item) => item.agent?.id === agent);
  }

  function allAgentTabs() {
    return [...sessions.values()].filter((item) => item.agent);
  }

  function closeAgentTab(session) {
    if (session.agent?.shared) {
      stopSharing(session);
      return;
    }
    closeSession(session);
    if (!session.owner.isDestroyed()) session.owner.send("gofer:browser-agent-close", { id: session.id });
  }

  function recordAgentActivity(session, entry) {
    session.agentLog = [...(session.agentLog || []), entry].slice(-50);
    emitState(session);
  }

  function confirmAgent(session, details) {
    emitCommand(session, "rem-approval", { label: details.label });
    return prompt(session, "rem-confirm", {
      action: String(details.action || ""),
      label: String(details.label || "").slice(0, 200),
      url: String(details.url || "").slice(0, 2048),
      agentLabel: session.agent?.label || "Rem",
    }).then((response) => response === "approve");
  }

  function detachAgent(session) {
    const contents = liveContents(session);
    try { if (contents?.debugger.isAttached()) contents.debugger.detach(); } catch { /* Already detached. */ }
    try { contents?.setBackgroundThrottling(true); } catch { /* View closed. */ }
    for (const [requestId, item] of prompts) {
      if (item.session === session && item.kind === "rem-confirm") settlePrompt(requestId, null);
    }
    session.agent = null;
    session.agentPaused = false;
    session.agentDialog = null;
  }

  function shareWithRem(session, threadId, label = "Rem") {
    if (session.kind !== "user" || session.privateBrowsing) throw new Error("Only your regular web tabs can be shared with Rem.");
    if (typeof threadId !== "string" || !threadId.trim()) throw new Error("Choose a Rem thread to share this tab with.");
    if (session.agent) throw new Error("This tab is already shared with Rem.");
    session.agent = { id: remOwnerForThread(threadId.trim()), label: String(label || "Rem").slice(0, 60), shared: true };
    session.agentUsedAt = Date.now();
    session.agentLog = [{ action: "shared", detail: "You shared this tab", at: Date.now() }];
    emitState(session);
  }

  function stopSharing(session) {
    if (!session.agent) return;
    // A shared Gecko tab has no Raticode tab of its own: Rem lets go of it,
    // and it stays open in Gecko's window.
    if (session.geckoShared) {
      detachAgent(session);
      closeSession(session);
      return;
    }
    detachAgent(session);
    emitState(session);
  }

  // ---------------------------------------------------------------------------
  // The user's Raticode (gecko) tab, shared with Rem
  //
  // Gecko is Firefox's own window, so its tabs aren't Raticode tabs. The user
  // shares the one in front; Rem drives it like a shared Raticode (chromium)
  // tab, with the same approvals, until the user stops sharing, closes it, or
  // Gecko stops. Private windows can't be shared (see gecko-control.cjs).
  async function shareGeckoTab(owner, threadId, label = "Rem") {
    if (!gecko) throw new Error("Raticode (gecko) is not available in this version of Raticode.");
    if (typeof threadId !== "string" || !threadId.trim()) throw new Error("Choose a Rem thread to share this tab with.");
    if (!gecko.status().enabled) throw new Error("Turn on \"Let Rem use Raticode (gecko)\" in Settings > Browser > Raticode (gecko) first.");
    const found = await gecko.shareableTab();
    if ([...sessions.values()].some((item) => item.geckoShared === found.context)) throw new Error("This Gecko tab is already shared with Rem.");
    const session = baseSession({
      id: crypto.randomUUID(),
      owner,
      kind: "user",
      url: found.url,
      agent: { id: remOwnerForThread(threadId.trim()), label: String(label || "Rem").slice(0, 60), shared: true },
    });
    session.geckoShared = found.context;
    session.agentUsedAt = Date.now();
    session.agentLog = [{ action: "shared", detail: "You shared this Gecko tab", at: Date.now() }];
    sessions.set(session.id, session);
    registerOwnerCleanup(owner);
    const contents = createStreamContents(session, "gecko", { adopt: found.context });
    try {
      await contents.ready;
    } catch (error) {
      closeSession(session);
      throw error;
    }
    notifyGeckoShared();
    return { id: session.id, url: contents.getURL() || found.url, title: contents.getTitle() || found.title || "" };
  }

  function geckoSharedTabs() {
    return [...sessions.values()].filter((item) => item.geckoShared && item.agent).map((session) => {
      const contents = liveContents(session);
      return {
        id: session.id,
        url: contents?.getURL() || session.initialUrl || "",
        title: contents?.getTitle() || "",
        agent: { label: session.agent.label, shared: true, paused: session.agentPaused, dialog: session.agentDialog || null, log: (session.agentLog || []).slice(-20) },
        prompts: promptsFor(session),
      };
    });
  }

  function notifyGeckoShared() {
    try { onGeckoShared(geckoSharedTabs()); } catch { /* A window is closing. */ }
  }

  // The controls for a shared Gecko tab, from whichever window shows Gecko.
  function geckoSharedAction(options = {}) {
    const session = typeof options.id === "string" ? sessions.get(options.id) : null;
    if (!session?.geckoShared) throw new Error("That Gecko tab isn't shared with Rem anymore.");
    switch (options.command) {
      case "stop":
        stopSharing(session);
        break;
      case "pause":
        session.agentPaused = options.paused === true;
        recordAgentActivity(session, { action: session.agentPaused ? "paused" : "resumed", detail: "by you", at: Date.now() });
        break;
      case "respond": {
        const pending = prompts.get(String(options.requestId || ""));
        if (!pending || pending.session !== session) throw new Error("That request has already been answered.");
        settlePrompt(String(options.requestId), sanitizePromptResponse(pending.kind, options.response));
        break;
      }
      default:
        throw new Error(`Unknown action for a shared Gecko tab: ${options.command || "missing"}`);
    }
    return geckoSharedTabs();
  }

  // Ask Rem: the page's address, title, selection and readable text.
  async function pageContext(session, selection = "") {
    const contents = liveContents(session);
    if (!contents) throw new Error("Browser view is unavailable.");
    let text = "";
    let pageSelection = selection;
    try {
      // The same reader as Rem's page snapshots, so text the page hides
      // (transparent, covered, off the page) doesn't reach Rem this way either.
      const result = await Promise.race([
        contents.executeJavaScriptInIsolatedWorld(PAGE_CONTEXT_WORLD_ID, [{
          code: `${PAGE_AGENT};__raticodeAgent("readable", { max: 40000 })`,
        }]),
        new Promise((resolve) => setTimeout(() => resolve(null), 3000)),
      ]);
      const read = result?.value || {};
      text = `${read.hidden ? "[hidden text skipped]\n" : ""}${String(read.text || "")}`;
      pageSelection = pageSelection || String(read.selection || "");
    } catch { /* Some pages refuse scripts; the address still helps. */ }
    return { url: contents.getURL(), title: contents.getTitle(), selection: pageSelection.slice(0, 20000), text };
  }

  return {
    openAgentTab,
    agentTabs,
    allAgentTabs,
    closeAgentTab,
    recordAgentActivity,
    confirmAgent,
    detachAgent,
    shareWithRem,
    stopSharing,
    shareGeckoTab,
    geckoSharedTabs,
    notifyGeckoShared,
    geckoSharedAction,
    pageContext,
  };
}

module.exports = { createBrowserAgentTabs };
