import { useCallback, useEffect, useRef, useState } from "react";
import { apiUrl } from "./api";
import { CLI_PROVIDER_IDS, PROVIDER_NAMES } from "./providerNames.js";

const snapshots = new WeakMap();
// Matches the host's CAPABILITY_CACHE_SECONDS: younger catalogs are reused as is.
const PROVIDER_CACHE_MS = 5 * 60 * 1000;

/** True when the host already checked this provider less than 5 minutes ago. */
function providerCheckFresh(provider, now = Date.now()) {
  if (!provider?.discoveredAt || provider.discoveryStatus === "pending") return false;
  const age = now - Date.parse(provider.discoveredAt);
  return Number.isFinite(age) && age >= 0 && age < PROVIDER_CACHE_MS;
}

/** The oldest check among the listed providers, so the summary never overstates freshness. */
export function providersCheckedAt(providers) {
  const times = providers.map(provider => Date.parse(provider.discoveredAt ?? "")).filter(Number.isFinite);
  return times.length ? new Date(Math.min(...times)).toISOString() : null;
}

function cachedProviders() {
  const cached = snapshots.get(window);
  if (cached?.host === apiUrl("/")) return cached.providers;
  // Names only until the host answers: availability, preferences and model catalogs come from it.
  return CLI_PROVIDER_IDS.map((id) => ({
    id, displayName: PROVIDER_NAMES[id], models: [], discoveryStatus: "pending", settingsPending: true,
  }));
}

// Pickers wait only for this host's first snapshot. The Settings refresh button
// stays busy until the individual checks finish, even with a usable catalog.
export function providerPickerState({ capabilities = [], error, refresh }) {
  const pending = capabilities.some(item => item.settingsPending);
  return { capabilities: pending ? [] : capabilities, loading: pending && !error, error, refresh };
}

// reloadKey reads the snapshot again when it changes, such as a thread chat's project.
export function useProviderSettingsCapabilities(open, reloadKey = "") {
  const [capabilities, setCapabilities] = useState(cachedProviders);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const requestRef = useRef(0);
  const abortRef = useRef(null);

  // refresh=true relaunches every CLI's discovery. Otherwise only providers
  // without a check from the last 5 minutes are asked for, and the host reuses
  // its own cache for them unless that has expired too.
  const load = useCallback(async (refresh = false) => {
    const requestId = ++requestRef.current;
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;
    const host = apiUrl("/");
    const current = () => requestRef.current === requestId && !controller.signal.aborted && host === apiUrl("/");
    let providers = cachedProviders();
    const publish = () => {
      if (!current()) return;
      snapshots.set(window, { host, providers: providers.map(provider => ({ ...provider, refreshing: false })) });
      setCapabilities(providers);
    };
    const read = async suffix => {
      const response = await fetch(apiUrl(`/provider/capabilities${suffix}`), { signal: controller.signal });
      if (!response.ok) throw new Error("Could not refresh provider information");
      const payload = await response.json();
      if (!Array.isArray(payload.providers)) throw new Error("Invalid provider response");
      return payload.providers;
    };
    setLoading(true);
    setError("");
    try {
      // This reads preferences and stale catalogs without launching any CLIs.
      providers = await read("?snapshot=1");
      if (!current()) return;
      const now = Date.now();
      const stale = new Set(providers.filter(provider => refresh || !providerCheckFresh(provider, now)).map(provider => provider.id));
      providers = providers.map(provider => ({ ...provider, refreshing: stale.has(provider.id) }));
      publish();
      await Promise.all(providers.filter(provider => stale.has(provider.id)).map(async ({ id }) => {
        let patch;
        try {
          const result = await read(`?provider=${encodeURIComponent(id)}${refresh ? "&refresh=1" : ""}`);
          patch = result.find(provider => provider.id === id);
          if (!patch) throw new Error("Provider missing from discovery response");
        } catch (failure) {
          if (!current()) return;
          patch = { refreshError: failure.message || "Could not refresh this provider" };
        }
        if (!current()) return;
        providers = providers.map(provider => provider.id === id
          ? { ...provider, ...patch, refreshing: false } : provider);
        publish();
      }));
    } catch (failure) {
      if (current()) {
        // A failed snapshot can supersede checks we just cancelled.
        setCapabilities(cachedProviders());
        setError(failure.message || "Could not refresh providers");
      }
    } finally {
      if (current()) setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!open) return undefined;
    void load();
    const reload = event => { void load(event.detail?.refresh === true); };
    window.addEventListener("raticode:providers-changed", reload);
    return () => {
      abortRef.current?.abort();
      window.removeEventListener("raticode:providers-changed", reload);
    };
  }, [open, load, reloadKey]);

  return { capabilities, loading, error, refresh: () => load(true) };
}
