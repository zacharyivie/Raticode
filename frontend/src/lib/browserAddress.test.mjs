import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test from "node:test";

import {
  BROWSER_ADDRESS_REFUSAL,
  browserAddressKind,
  browserSearchUrl,
} from "../../electron/browser-address.js";

// The main process loads the same ES module with require(), as Electron does.
const require = createRequire(import.meta.url);
const { normalizeBrowserUrl } = require("../../electron/browser-utils.cjs");
const SEARCH = "https://search.example/?q={query}";

test("error messages and text with a colon search instead of being refused", () => {
  for (const text of [
    "TypeError: x is undefined",
    "error: cannot find module react",
    "re: meeting notes",
    "localhost:5173 not loading",
    "javascript:alert(1) explained",
    "how does a/b testing work",
  ]) {
    assert.equal(browserAddressKind(text), "search", text);
    assert.equal(normalizeBrowserUrl(text, SEARCH), `https://search.example/?q=${encodeURIComponent(text)}`, text);
  }
  assert.equal(
    normalizeBrowserUrl("error: cannot find module react", SEARCH),
    "https://search.example/?q=error%3A%20cannot%20find%20module%20react",
  );
});

test("a single token with a scheme Raticode doesn't open is refused", () => {
  for (const address of ["javascript:alert(1)", "chrome://settings", "mailto:a@b.c", "data:text/html,hi", "vbscript:x"]) {
    assert.equal(browserAddressKind(address), "refused", address);
    assert.throws(() => normalizeBrowserUrl(address), { message: BROWSER_ADDRESS_REFUSAL }, address);
  }
});

test("addresses and paths still open as before", () => {
  for (const [input, kind, url] of [
    ["localhost:5173", "local", "http://localhost:5173/"],
    ["localhost:5173/app", "local", "http://localhost:5173/app"],
    ["example.com", "domain", "https://example.com/"],
    ["example.com?q=a b", "domain", "https://example.com/?q=a%20b"],
    ["https://example.com/a b", "web", "https://example.com/a%20b"],
    ["/tmp/a.html", "path", "file:///tmp/a.html"],
    ["/tmp/My Notes/report.html", "path", "file:///tmp/My%20Notes/report.html"],
    [String.raw`C:\My Notes\report.html`, "windows-path", "file:///C:/My%20Notes/report.html"],
    [String.raw`\\server\share\report.html`, "unc-path", "file://server/share/report.html"],
    ["file//C:/My Notes/report.html", "file", "file:///C:/My%20Notes/report.html"],
    ["file:///tmp/a.html", "file", "file:///tmp/a.html"],
    ["about:blank", "blank", "about:blank"],
    ["", "blank", "about:blank"],
    ["raticode://home", "home", "raticode://home"],
    ["asdf", "search", "https://www.google.com/search?q=asdf"],
  ]) {
    assert.equal(browserAddressKind(input), kind, input);
    assert.equal(normalizeBrowserUrl(input), url, input);
  }
  // A home address from an earlier name of the app counts only when the caller lists it.
  assert.equal(browserAddressKind("taskurotta://home"), "refused");
  assert.equal(browserAddressKind("taskurotta://home", ["taskurotta://home"]), "home");
  assert.equal(normalizeBrowserUrl("taskurotta://home"), "raticode://home");
});

test("searches use the user's search URL, or Google's when it has no {query}", () => {
  assert.equal(browserSearchUrl(" two words ", SEARCH), "https://search.example/?q=two%20words");
  assert.equal(browserSearchUrl("x", "https://search.example/"), "https://www.google.com/search?q=x");
  assert.equal(browserSearchUrl("x", undefined), "https://www.google.com/search?q=x");
});
