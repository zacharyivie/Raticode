import assert from "node:assert/strict";
import path from "node:path";
import { after, before, test } from "node:test";
import { act, createElement } from "react";
import { createRoot } from "react-dom/client";
import { createServer } from "vite";
import { testViteCacheDir } from "../../electron/tests/test-vite-cache.cjs";
import { useProviderAccountList } from "../lib/useProviderAccountList.js";

let vite;
let useProviderAccounts;
let ProviderAccountsSettings;

before(async () => {
  vite = await createServer({
    root: path.resolve(import.meta.dirname, "../.."),
    configLoader: "runner",
    appType: "custom",
    cacheDir: testViteCacheDir(),
    optimizeDeps: { noDiscovery: true, include: [] },
    server: { hmr: false, ws: false, middlewareMode: true, watch: null },
  });
  ({ useProviderAccounts, default: ProviderAccountsSettings } = await vite.ssrLoadModule("/src/components/ProviderAccountsSettings.jsx"));
});
after(() => vite?.close());

const waiting = { name: "work", provider: "codex", state: "needs_sign_in", sign_in: { state: "waiting" } };
const signedIn = { ...waiting, state: "signed_in", sign_in: null };
const cancelled = { ...waiting, sign_in: null };

async function mountAccounts(t, view, { unlisted = false, initial = [waiting] } = {}) {
  t.mock.timers.enable({ apis: ["setTimeout", "setInterval", "Date"] });
  const requests = [];
  // Ignore abort in the fake backend so a superseded response can still arrive.
  t.mock.method(globalThis, "fetch", (url, { signal, body } = {}) => {
    const { promise, resolve, reject } = Promise.withResolvers();
    const reply = (...accounts) => resolve({ ok: true, json: async () => ({ accounts, providers: [{ id: "codex" }] }) });
    requests.push({ url, signal, body, reply, reject });
    if (requests.length === 1) reply(...initial);
    return promise;
  });
  const target = Object.assign(new EventTarget(), { HTMLIFrameElement: class {}, setTimeout, clearTimeout, setInterval, clearInterval });
  const globals = { window: target, IS_REACT_ACT_ENVIRONMENT: true };
  const previous = Object.fromEntries(Object.keys(globals).map(key => [key, Object.getOwnPropertyDescriptor(globalThis, key)]));
  Object.assign(globalThis, globals);
  const container = { nodeType: 1, nodeName: "DIV", tagName: "DIV", addEventListener() {}, ownerDocument: { addEventListener() {} } };
  const root = createRoot(container);
  t.after(async () => {
    await act(async () => root.unmount());
    for (const key of Object.keys(globals)) {
      if (previous[key]) Object.defineProperty(globalThis, key, previous[key]);
      else delete globalThis[key];
    }
  });
  const useAccounts = view === "Settings" ? useProviderAccounts : useProviderAccountList;
  let state;
  function Probe() {
    state = useAccounts();
    return unlisted ? createElement(ProviderAccountsSettings, { accountsState: state, providerIds: [] }) : null;
  }
  await act(async () => root.render(createElement(Probe)));
  return {
    requests, root,
    state: () => state,
    account: () => (state.overview?.accounts ?? state.accounts)[0],
    tick: () => act(async () => t.mock.timers.tick(2000)),
    changed: () => act(async () => { target.dispatchEvent(new Event("raticode:providers-changed")); }),
  };
}

for (const view of ["Settings", "Account picker"]) {
  test(`${view} accepts a completed sign-in after a read spans three more checks`, async t => {
    const { account, requests, tick } = await mountAccounts(t, view);
    assert.deepEqual(account(), waiting);
    await tick();
    const url = view === "Settings" ? "/api/provider/accounts" : "/api/provider/accounts?setup=0";
    assert.deepEqual(requests.map(request => request.url), [url, url]);
    for (let i = 0; i < 3; i++) await tick();
    assert.equal(requests.length, 2, "only one automatic read is outstanding");
    await act(async () => requests[1].reply(signedIn));
    assert.deepEqual(account(), signedIn);
    await tick();
    assert.equal(requests.length, 2, "checking stops once signed in");
  });

  test(`${view} resumes after an immediate refresh still reports waiting`, async t => {
    const { account, requests, tick, state } = await mountAccounts(t, view);
    await tick();
    await act(async () => {
      const refresh = view === "Settings" ? state().load(true) : state().reload();
      requests[2].reply(waiting);
      await refresh;
    });
    await tick();
    assert.equal(requests.length, 4, "the old request cannot hold up the new poll");
    await act(async () => requests[3].reply(signedIn));
    await act(async () => requests[1].reply(waiting));
    assert.deepEqual(account(), signedIn);
  });

  test(`${view} retries after a failed automatic check while waiting`, async t => {
    const { account, requests, tick } = await mountAccounts(t, view);
    await tick();
    await act(async () => requests[1].reject(new Error("offline")));
    await tick();
    assert.equal(requests.length, 3);
    await act(async () => requests[2].reply(signedIn));
    assert.deepEqual(account(), signedIn);
  });

  test(`${view} cancels the pending read on unmount and never reschedules it`, async t => {
    const { requests, tick, root, changed } = await mountAccounts(t, view);
    await tick();
    await act(async () => root.unmount());
    assert.equal(requests[1].signal?.aborted, true);
    await act(async () => requests[1].reply(waiting));
    await changed();
    await tick();
    assert.equal(requests.length, 2);
  });
}

test("Check sign-ins takes priority over a slow Settings read and its late error", async t => {
  const { requests, tick, account, state } = await mountAccounts(t, "Settings");
  await tick();
  await act(async () => { void state().load(true); });
  assert.equal(requests[2].url, "/api/provider/accounts?refresh=1");
  await tick();
  assert.equal(requests.length, 3);
  await act(async () => requests[2].reply(signedIn));
  await act(async () => requests[1].reject(new Error("old failure")));
  assert.equal(state().error, "");
  assert.deepEqual(account(), signedIn);
});

test("Cancel sign-in in Settings supersedes Check sign-ins and stops automatic reads", async t => {
  const { requests, tick, account, state } = await mountAccounts(t, "Settings");
  await act(async () => { void state().load(true); });
  const body = { action: "cancel_sign_in", name: "work", provider: "codex" };
  await act(async () => { void state().act(body, "cancel:work"); });
  assert.deepEqual(JSON.parse(requests[2].body), body);
  await tick();
  assert.equal(requests.length, 3);
  await act(async () => requests[2].reply(cancelled));
  await act(async () => requests[1].reply(waiting));
  assert.deepEqual(account(), cancelled);
  await tick();
  assert.equal(requests.length, 3);
});

test("Account picker uses the Sign in result without another read or a stale waiting reply", async t => {
  const { requests, tick, account, state } = await mountAccounts(t, "Account picker");
  await tick();
  await act(async () => { void state().signIn("work"); });
  assert.deepEqual(JSON.parse(requests[2].body), { action: "sign_in", name: "work" });
  await tick();
  assert.equal(requests.length, 3);
  await act(async () => requests[2].reply(signedIn));
  await act(async () => requests[1].reply(waiting));
  assert.deepEqual(account(), signedIn);
  await tick();
  assert.equal(requests.length, 3);
});

for (const order of ["before", "after"]) {
  test(`Account picker defers provider changes and ignores a stale read arriving ${order} sign-in completes`, async t => {
    const { requests, account, changed, state, tick } = await mountAccounts(t, "Account picker");
    await changed();
    const stale = requests[1];
    await act(async () => { void state().signIn("work"); });
    const signIn = requests[2];
    assert.equal(JSON.parse(signIn.body).action, "sign_in");
    await changed();
    await changed();
    await tick();
    assert.equal(requests.length, 3, "no provider-change read can race the pending POST");
    if (order === "before") await act(async () => stale.reply(cancelled));
    assert.deepEqual(account(), waiting);
    await act(async () => signIn.reply(signedIn));
    assert.deepEqual(account(), signedIn, "show the POST result without waiting for another read");
    assert.equal(requests.length, 4, "one fresh read covers both provider changes");
    const reconcile = requests[3];
    assert.equal(reconcile.body, undefined);
    if (order === "after") await act(async () => stale.reply(waiting));
    assert.deepEqual(account(), signedIn);
    const updated = { ...signedIn, plan: "Pro" };
    await act(async () => reconcile.reply(updated));
    assert.deepEqual(account(), updated);
    await tick();
    assert.equal(requests.length, 4);
  });
}

for (const order of ["before", "after"]) {
  test(`Account picker refreshes when work signs in ${order} the newer home sign-in fails`, async t => {
    const home = { ...cancelled, name: "home" };
    const initial = [cancelled, home];
    const { requests, state, tick } = await mountAccounts(t, "Account picker", { initial });
    let second;
    await act(async () => { void state().signIn("work"); });
    await act(async () => { second = state().signIn("home"); });
    assert.deepEqual(requests.slice(1).map(request => JSON.parse(request.body).name), ["work", "home"]);

    // The older POST knows work signed in, but has obsolete information about home.
    const finishWork = () => act(async () => requests[1].reply(signedIn, { ...home, sign_in: { state: "waiting" } }));
    if (order === "before") await finishWork();
    assert.equal(requests.length, 3, "a refresh cannot interrupt the newer sign-in");
    await act(async () => {
      requests[2].reject(new Error("home refused"));
      await assert.rejects(second, /home refused/);
    });
    if (order === "after") await finishWork();
    assert.deepEqual(state().accounts, initial, "never apply the superseded POST payload");
    assert.equal(requests.length, 4, "read the latest accounts without another user action");
    assert.equal(requests[3].body, undefined);
    await act(async () => requests[3].reply(signedIn, home));
    assert.deepEqual(state().accounts, [signedIn, home]);
    await tick();
    assert.equal(requests.length, 4);
  });
}

test("Account picker reconciles provider changes even when sign-in fails", async t => {
  const { requests, account, changed, state } = await mountAccounts(t, "Account picker");
  let result;
  await act(async () => { result = state().signIn("work"); });
  await changed();
  await act(async () => {
    requests[1].reject(new Error("sign-in refused"));
    await assert.rejects(result, /sign-in refused/);
  });
  assert.equal(requests.length, 3);
  await act(async () => requests[2].reply(cancelled));
  assert.deepEqual(account(), cancelled);
});

test("Account picker drops a deferred refresh on unmount", async t => {
  const { requests, changed, state, root, tick } = await mountAccounts(t, "Account picker");
  await act(async () => { void state().signIn("work"); });
  await changed();
  await act(async () => root.unmount());
  await act(async () => requests[1].reply(waiting));
  await tick();
  assert.equal(requests.length, 2);
});

test("Account picker reloads a cancelled sign-in immediately and ignores an older waiting reply", async t => {
  const { requests, tick, account, changed } = await mountAccounts(t, "Account picker");
  await tick();
  await changed();
  assert.equal(requests.length, 3);
  await tick();
  assert.equal(requests.length, 3);
  await act(async () => requests[2].reply(cancelled));
  await act(async () => requests[1].reply(waiting));
  assert.deepEqual(account(), cancelled);
  await tick();
  assert.equal(requests.length, 3);
});

test("Settings shares one read with providers without their own section", async t => {
  const { requests, tick } = await mountAccounts(t, "Settings", { unlisted: true });
  assert.equal(requests.length, 1);
  await tick();
  assert.equal(requests.length, 2);
});
