import assert from "node:assert/strict";
import test from "node:test";

import { fetchLastKnown, forgetLastKnown, readLastKnown } from "./lastKnown.js";
import { SETTINGS_LOADERS, SETTINGS_READ_KEYS, prefetchSettingsReads, settingsReadKey } from "./settingsReads.js";

test("each Settings read has its own key, and a scoped read keys by its scope", () => {
  assert.equal(settingsReadKey("jev"), "settings:jev");
  assert.equal(settingsReadKey("secrets", "wf-1"), "settings:secrets:wf-1");
  assert.equal(settingsReadKey("usage-credentials", "claude_code", undefined), "settings:usage-credentials:claude_code:");
  assert.deepEqual(Object.keys(SETTINGS_LOADERS).sort(), Object.keys(SETTINGS_READ_KEYS).sort());
  assert.equal(new Set(Object.values(SETTINGS_READ_KEYS)).size, Object.keys(SETTINGS_READ_KEYS).length);
});

test("opening Settings starts every read once, and a section mounting meanwhile shares it", async () => {
  let calls = 0;
  let finish;
  const loaders = { jev: () => { calls += 1; return new Promise(resolve => { finish = resolve; }); } };
  prefetchSettingsReads(loaders);
  prefetchSettingsReads(loaders);
  const shared = fetchLastKnown(settingsReadKey("jev"), loaders.jev);
  await Promise.resolve();
  await Promise.resolve();
  assert.equal(calls, 1);
  finish({ configured: true });
  assert.deepEqual(await shared, { configured: true });
  assert.deepEqual(readLastKnown(settingsReadKey("jev")), { configured: true });
  forgetLastKnown("settings:");
});

test("a failed prefetch leaves nothing behind for the section to show", async () => {
  prefetchSettingsReads({ commit: async () => { throw new Error("backend starting"); } });
  await new Promise(resolve => setTimeout(resolve, 0));
  assert.equal(readLastKnown(settingsReadKey("commit")), undefined);
});
