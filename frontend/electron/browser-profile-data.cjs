// Site data in the browser's profiles: clearing it, the Sites list, and the
// sign-ins the user shares with Rem. Rem's profile is emptied whenever no
// grant is active and no Rem tab is open. browser-sessions.cjs passes in its
// tabs, the store and the policy, and calls the functions this returns.
const { cookieMatchesSite, hostOf } = require("./browser-policy.cjs");

function createBrowserProfileData({
  getPolicy,
  profile,
  sessions,
  store,
  streamEngines,
  engineLabel,
  clientHints,
  privateSites,
  emitState,
  emitLibraryChanged,
  log = () => {},
  // Rem's browser grants (agent-browser.cjs createCapabilityRegistry).
  remGrants = null,
}) {
  // Called once the profiles exist.
  function install() {
    // Shared sign-ins: mirror cookies for granted sites into Rem's profile.
    profile("user").cookies.on("changed", (_event, cookie, _cause, removed) => {
      if (!getPolicy().remSignInSites.some((site) => cookieMatchesSite(cookie.domain, site))) return;
      void mirrorCookie(cookie, removed).catch((error) => noteMirrorFailure(cookie.domain, error));
    });
    // Each task starts Rem signed out: nothing a previous task or an earlier
    // run of Raticode left in Rem's profile carries over.
    remGrants?.onEnd(() => void emptyRemProfile());
    void emptyRemProfile();
  }

  // Empties Rem's profile, in Raticode (chromium) and in the other engines'
  // Rem containers, unless a grant is active or a Rem tab is open; the shared
  // sign-ins then come back. Two tasks running at once still share it.
  let remEmptying = Promise.resolve();
  function emptyRemProfile() {
    remEmptying = remEmptying
      .then(() => (remProfileInUse() ? null : clearBrowsingData({ profile: "rem", cookies: true, cache: true })))
      .catch((error) => log("warn", `Could not empty Rem's browser profile: ${error.message}`));
    return remEmptying;
  }

  function remProfileInUse() {
    return Boolean(remGrants?.activeOwners().size) || [...sessions.values()].some((item) => item.kind === "rem");
  }

  async function syncRemSignIns(added = getPolicy().remSignInSites, removed = []) {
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
        if (getPolicy().remSignInSites.some((site) => cookieMatchesSite(cookie.domain, site))) continue;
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
        if (kind === "rem" && getPolicy().remSignInSites.length) {
          await engine.mirrorSignIns(getPolicy().remSignInSites, []).catch((error) => log("warn", `Sign-in sharing with Rem's ${engineLabel(name)} tabs failed: ${error.message}`));
        }
      }
      await ses.clearStorageData();
      clientHints.get(kind)?.clear();
      if (kind === "rem" && getPolicy().remSignInSites.length) await syncRemSignIns(getPolicy().remSignInSites, []);
    }
    if (options.siteSettings && kind === "user") store.clearSites();
    for (const session of sessions.values()) emitState(session);
    emitLibraryChanged("all");
    return { cleared: true };
  }

  return { install, emptyRemProfile, syncRemSignIns, clearSiteData, sitesWithData, clearBrowsingData };
}

function cookieUrl(cookie) {
  const host = String(cookie.domain || "").replace(/^\./, "");
  return `${cookie.secure ? "https" : "http"}://${host}${cookie.path || "/"}`;
}

module.exports = { createBrowserProfileData };
