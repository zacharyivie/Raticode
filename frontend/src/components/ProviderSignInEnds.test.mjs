import { after, before, test } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { createServer } from "vite";

// Settings > Providers warns before a Claude Code sign-in ends: a ready provider or a
// signed-in account whose sign-in ends within three days (the backend's signInEndsSoon or
// sign_in_ends_soon) shows "Sign-in ends <date>" next to a Sign in button on its row.

const frontendRoot = path.resolve(import.meta.dirname, "../..");
// Worktrees share node_modules with the main checkout, so keep Vite's cache apart.
const viteCacheDir = fs.mkdtempSync(path.join(os.tmpdir(), "raticode-sign-in-ends-vite-"));
let viteServer;
let ProviderRow;
let ProviderAccounts;

before(async () => {
  viteServer = await createServer({
    configLoader: "runner",
    appType: "custom",
    cacheDir: viteCacheDir,
    customLogger: { clearScreen() {}, error() {}, hasErrorLogged: () => false, info() {}, warn() {} },
    root: frontendRoot,
    server: { hmr: false, middlewareMode: true, watch: null },
  });
  ({ ProviderRow } = await viteServer.ssrLoadModule("/src/components/ProviderSettings.jsx"));
  ({ ProviderAccounts } = await viteServer.ssrLoadModule("/src/components/ProviderAccountsSettings.jsx"));
});

after(async () => {
  await viteServer?.close();
  fs.rmSync(viteCacheDir, { recursive: true, force: true, maxRetries: 5, retryDelay: 100 });
});

const ENDS = "2026-12-13T21:05:00Z";

function claudeCode(changes = {}) {
  return {
    id: "claude_code", displayName: "Claude Code", discoveryStatus: "ready", available: true, enabled: true,
    supportsBrowserLogin: true, version: "2.1.319", models: [], signInEndsAt: ENDS, signInEndsSoon: true, ...changes,
  };
}

/** Each button's visible text, in order. */
function buttons(markup) {
  return [...markup.matchAll(/<button[^>]*>(.*?)<\/button>/gs)].map(match => match[1].replace(/<[^>]+>/g, "").trim());
}

test("a provider whose sign-in ends soon shows the end date next to its Sign in button", () => {
  const markup = renderToStaticMarkup(React.createElement(ProviderRow, { provider: claudeCode(), accounts: null }));

  assert.match(markup, /Sign-in ends [A-Z][a-z]{2}, Dec 1[34], \d{1,2}:05\s?[AP]M/);
  assert.ok(buttons(markup).includes("Sign in"), buttons(markup).join(" | "));
  assert.match(markup, /aria-label="Sign in to Claude Code"/);
  // The label sits right before the button, both on the row's first line.
  assert.match(markup, /data-sign-in-ends="true">Sign-in ends [^<]+<\/span><button[^>]*aria-label="Sign in to Claude Code"/);
});

test("a provider whose sign-in is 20 days from its end shows neither", () => {
  const markup = renderToStaticMarkup(React.createElement(ProviderRow, {
    provider: claudeCode({ signInEndsAt: "2026-12-31T21:05:00Z", signInEndsSoon: false }), accounts: null,
  }));

  assert.doesNotMatch(markup, /Sign-in ends/);
  assert.ok(!buttons(markup).includes("Sign in"), buttons(markup).join(" | "));
});

test("an account whose sign-in ends soon shows the end date next to its Sign in button", () => {
  const account = (name, changes) => ({
    name, provider: "claude_code", state: "signed_in", needs_sign_in: false, sign_in: null, setup_changes: [],
    login_expires_at: ENDS, ...changes,
  });
  const accountsState = {
    overview: { accounts: [account("work", { sign_in_ends_soon: true }), account("home", { sign_in_ends_soon: false })], warnings: [] },
    busy: "", load() {}, act: async () => null, error: "", errorProvider: "",
  };
  const markup = renderToStaticMarkup(React.createElement(ProviderAccounts, {
    provider: { id: "claude_code", label: "Claude Code" }, accountsState, uses: null, onChangeUse() {},
  }));
  const rows = Object.fromEntries([...markup.matchAll(/<li[^>]*data-account="(\w+)"[^>]*>(.*?)<\/li>/gs)].map(match => [match[1], match[2]]));

  assert.match(rows.work, /Sign-in ends [A-Z][a-z]{2}, Dec 1[34]/);
  assert.ok(buttons(rows.work).includes("Sign in"), buttons(rows.work).join(" | "));
  assert.doesNotMatch(rows.home, /Sign-in ends/);
  assert.ok(!buttons(rows.home).includes("Sign in"), buttons(rows.home).join(" | "));
});
