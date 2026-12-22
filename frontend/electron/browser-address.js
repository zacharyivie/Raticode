// What text typed into the desktop browser's address field means, shared by the two
// places that read it: the Electron main process, which turns it into the URL it loads
// (browser-utils.cjs, which require()s this ES module), and the address field in the
// studio window (src/components/IntegratedBrowser.jsx), which searches text itself and
// refuses an address Raticode doesn't open without asking the main process.
//
// The browser only ever loads http(s), file, about:blank and raticode://home. The phone
// browser has its own rules.

export const RATICODE_HOME_URL = "raticode://home";
export const DEFAULT_SEARCH_URL = "https://www.google.com/search?q={query}";
export const BROWSER_ADDRESS_REFUSAL = "Enter an http:// or https:// address, or a local file path or file:// URL.";

const LOCAL_HOST = /^(?:localhost|127\.0\.0\.1|\[?::1\]?)(?::\d+)?(?:[/?#]|$)/i;
const DOMAIN = /^[\w.-]+\.[a-z]{2,}(?::\d+)?(?:[/?#]|$)/i;
const SCHEME = /^[a-z][a-z\d+.-]*:/i;

// One of:
// - "blank": nothing, or about:blank
// - "windows-path" (C:\ or C:/), "unc-path" (\\server\share) or "path" (/tmp/a.html)
// - "file": a file: URL, or file// as some apps copy it
// - "home": raticode://home, or a home address in `homeAliases`
// - "web": an http:// or https:// address
// - "local": localhost, 127.0.0.1 or ::1, with or without a port
// - "domain": a name such as example.com, with or without a port or path
// - "search": words, an error message ("error: cannot find module") or a single word
// - "refused": a single token with a scheme Raticode doesn't open (javascript:, mailto:)
export function browserAddressKind(value, homeAliases = []) {
  const input = String(value ?? "").trim();
  if (!input || input === "about:blank") return "blank";
  if (/^[a-z]:[\\/]/i.test(input)) return "windows-path";
  if (/^\\\\/.test(input)) return "unc-path";
  if (input.startsWith("/")) return "path";
  // Whitespace before the path, query or fragment starts means text, not an address,
  // including a word and a colon followed by a space ("TypeError: x is undefined").
  if (/\s/.test(input.split(/[/?#]/, 1)[0])) return "search";
  if (/^file(?::|\/\/)/i.test(input)) return "file";
  if (input === RATICODE_HOME_URL || homeAliases.includes(input)) return "home";
  if (/^https?:\/\//i.test(input)) return "web";
  if (LOCAL_HOST.test(input)) return "local";
  if (DOMAIN.test(input)) return "domain";
  if (SCHEME.test(input)) return "refused";
  return "search";
}

// The user's search URL with `query` in place of {query}, or Google's when the setting
// has no {query}.
export function browserSearchUrl(query, searchUrl = DEFAULT_SEARCH_URL) {
  const template = typeof searchUrl === "string" && searchUrl.includes("{query}") ? searchUrl : DEFAULT_SEARCH_URL;
  return template.replace("{query}", encodeURIComponent(String(query ?? "").trim()));
}
