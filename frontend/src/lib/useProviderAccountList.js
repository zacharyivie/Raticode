import { useCallback, useEffect, useId, useRef, useState } from "react";
import { apiJson } from "./api.js";
import { startPolling } from "./refresh.js";

function waitingForSignIn(accounts) {
  return accounts?.some(account => account?.sign_in?.state === "waiting");
}

// Each explicit request owns the polls that follow it. Even an immediate reply
// that still says "waiting" needs a fresh poll, independent of the aborted read.
export function useProviderAccountReads({ accounts, onRead, onError, setup = true }) {
  const controller = useRef(null);
  const [pollSignal, setPollSignal] = useState(null);
  const run = useCallback(async request => {
    controller.current?.abort();
    setPollSignal(null);
    controller.current = new AbortController();
    const { signal } = controller.current;
    try {
      return await request(signal);
    } finally {
      if (!signal.aborted) setPollSignal(signal);
    }
  }, []);
  const read = useCallback(async (signal, refresh = false) => {
    if (signal.aborted) return;
    try {
      const query = new URLSearchParams();
      if (!setup) query.set("setup", "0");
      if (refresh) query.set("refresh", "1");
      const payload = await apiJson(`/provider/accounts${query.size ? `?${query}` : ""}`, {
        signal, failure: "Could not read accounts",
      });
      if (!Array.isArray(payload.accounts)) throw new Error("Could not read accounts");
      if (!signal.aborted) onRead(payload);
    } catch (failure) {
      if (!signal.aborted) onError(failure);
    }
  }, [onRead, onError, setup]);

  const load = useCallback((refresh = false) => run(signal => read(signal, refresh)), [read, run]);
  useEffect(() => {
    void load();
    return () => controller.current?.abort();
  }, [load]);

  const waiting = waitingForSignIn(accounts);
  useEffect(() => {
    if (!waiting || !pollSignal || pollSignal.aborted) return undefined;
    return startPolling(() => read(pollSignal));
  }, [waiting, pollSignal, read]);
  return { load, run };
}

/**
 * Every provider account with its sign-in state and last usage reading, for the
 * thread model picker and the Studio's Profile menus, and the providers that have
 * accounts. Reloads when providers or accounts change anywhere in the app.
 */
export function useProviderAccountList() {
  const [accounts, setAccounts] = useState([]);
  const [providers, setProviders] = useState([]);
  const onRead = useCallback(payload => {
    setAccounts(Array.isArray(payload.accounts) ? payload.accounts : []);
    setProviders(Array.isArray(payload.providers) ? payload.providers : []);
  }, []);
  // Keep checking a pending sign-in through a transient read failure.
  const onError = useCallback(() => {
    setAccounts(previous => waitingForSignIn(previous) ? previous : []);
  }, []);
  const { load, run } = useProviderAccountReads({ accounts, onRead, onError, setup: false });
  // A provider change during sign-in needs a fresh read after the POST. Starting
  // it now would invalidate the POST and could read the old sign-in state.
  const pendingSignIn = useRef(null);
  const reload = useCallback(() => {
    if (!pendingSignIn.current) return load();
    pendingSignIn.current.reloadRequested = true;
  }, [load]);
  const source = useId();
  useEffect(() => {
    const changed = event => {
      if (event.detail?.accountSource !== source) void reload();
    };
    window.addEventListener("raticode:providers-changed", changed);
    return () => window.removeEventListener("raticode:providers-changed", changed);
  }, [reload, source]);
  const signIn = useCallback(name => run(async signal => {
    pendingSignIn.current ??= { reloadRequested: false };
    let accountSource;
    try {
      const payload = await apiJson("/provider/accounts", {
        method: "POST", body: { action: "sign_in", name }, failure: "Could not start the sign-in.",
      });
      // Only skip our own refresh if we applied the response. A superseded
      // sign-in can still succeed on the server and needs a fresh account list.
      if (!signal.aborted) {
        onRead(payload);
        accountSource = source;
      }
    } catch (failure) {
      if (!signal.aborted) throw failure;
      return;
    } finally {
      if (!signal.aborted) {
        const { reloadRequested } = pendingSignIn.current;
        pendingSignIn.current = null;
        if (reloadRequested) void load();
      }
    }
    window.dispatchEvent(new CustomEvent("raticode:providers-changed", { detail: { accountSource } }));
  }), [load, onRead, run, source]);
  return { accounts, providers, reload, signIn };
}
