import assert from "node:assert/strict";
import test from "node:test";

import { loadAppSettings, normalizeAppSettings, saveAppSettings, updateSetting } from "./settings.js";
import { browserPolicyFromSettings } from "./useBrowserTabs.js";
import policy from "../../electron/browser-policy.cjs";

const saved = normalizeAppSettings({ browser: {
  remAllowedSites: ["project.example"],
  remBlockedSites: ["private.project.example"],
  remSignInSites: ["mail.project.example"],
} });

function reopen(settings) {
  const values = new Map();
  const storage = { getItem: key => values.get(key), setItem: (key, value) => values.set(key, value) };
  saveAppSettings(settings, storage);
  return policy.sanitizeBrowserPolicy(browserPolicyFromSettings(loadAppSettings(storage).browser));
}

test("an incomplete address cannot remove Rem's saved site restriction after reopening Settings", () => {
  const reopened = reopen(updateSetting(saved, "browser.remAllowedSites", "https://"));
  assert.equal(policy.remSiteAllowed("https://other.example", reopened), false);
  assert.equal(policy.remSiteAllowed("https://docs.project.example", reopened), true);
  assert.equal(policy.remSiteAllowed("https://private.project.example", reopened), false);
});

for (const key of ["remAllowedSites", "remBlockedSites", "remSignInSites"]) {
  test(`${key} keeps the entire saved list when any entry is invalid`, () => {
    for (const draft of [
      "https://", "new.example, bad..host", "https://, new.example", "user:pw@bad.test new.example",
      "ftp://files.example", "https:/", "new.example, -bad.example", "bad.example..", ", ,",
      ["new.example", "https://"], null,
      Array.from({ length: 201 }, (_, i) => `site${i}.example`).join(", "),
    ]) {
      assert.deepEqual(reopen(updateSetting(saved, `browser.${key}`, draft))[key], saved.browser[key], String(draft));
    }
  });

  test(`${key} preserves the saved policy after reopening a mixed list with a malformed scheme`, () => {
    for (const entry of [
      "ftp:/files.example", "file:/folder", "https//", "http//example.com", "custom:/path",
      "*.https://docs.example/help", "*.HTTP://docs.example", "*.https//docs.example",
    ]) {
      const reopened = reopen(updateSetting(saved, `browser.${key}`, `new.example, ${entry}`));
      assert.deepEqual(reopened[key], saved.browser[key], entry);
      assert.equal(policy.remSiteAllowed("https://private.project.example", reopened), false);
      assert.equal(policy.remSiteAllowed("https://new.example", reopened), false);
      assert.equal(policy.remNeedsConfirmation({ policy: reopened, url: "https://mail.project.example", consequential: true }), true);
    }
  });

  test(`${key} saves a complete valid edit and allows deliberate clearing`, () => {
    const edited = updateSetting(saved, `browser.${key}`, "Docs.Example, https://docs.example/path *.test.example localhost:8080 dev.example:3000/path [::1]:8000");
    assert.deepEqual(reopen(edited)[key], ["docs.example", "test.example", "localhost", "dev.example", "[::1]"]);
    assert.deepEqual(reopen(updateSetting(edited, `browser.${key}`, ""))[key], []);
  });
}

test("blocked sites still win after editing and clearing Sites Rem may open", () => {
  const allowed = updateSetting(saved, "browser.remAllowedSites", "private.project.example, other.example");
  const cleared = updateSetting(allowed, "browser.remAllowedSites", "  ");
  for (const settings of [allowed, cleared]) {
    assert.equal(policy.remSiteAllowed("https://other.example", reopen(settings)), true);
    assert.equal(policy.remSiteAllowed("https://docs.private.project.example", reopen(settings)), false);
  }
  assert.equal(policy.remSiteAllowed("https://any.example", reopen(cleared)), true);
});

test("a bracketed IPv6 site still restricts navigation after saving and reloading", () => {
  const reopened = reopen(updateSetting(saved, "browser.remAllowedSites", "http://[::1]:8080"));
  assert.equal(policy.remSiteAllowed("http://[::1]:8080", reopened), true);
  assert.equal(policy.remSiteAllowed("https://other.example", reopened), false);
});
