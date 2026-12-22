// Fallback providers: each Rem's ordered list, the fallback standing in for its provider
// now, and why its self-work stopped when none was left (rem_provider_fallbacks on the
// backend). The chat's poll sends `provider_fallbacks`; a Rem's settings read its row of
// the Rems listing.

import { formatRunTime } from "./durationText.js";

export const STOP_BUTTON = "Stop using fallback model";
const NONE = Object.freeze([]);

// The poll's list, cleaned, or the current one when nothing changed, so nothing re-renders.
export function sameFallbacks(next, current = NONE) {
  if (!Array.isArray(next)) return current;
  const cleaned = next.filter(item => item && typeof item.rem_id === "string" && (item.kind === "fallback" || item.kind === "stopped"));
  if (!cleaned.length) return current.length ? NONE : current;
  return JSON.stringify(cleaned) === JSON.stringify(current) ? current : cleaned;
}

// "3 h 20 min" or "12 min" until `until`, an ISO time, rounded up to whole minutes; at least a minute.
export function timeLeft(until, now = new Date()) {
  const end = Date.parse(until);
  if (Number.isNaN(end)) return "";
  const minutes = Math.max(1, Math.floor((end - now.getTime()) / 60000) + 1);
  return formatRunTime(minutes * 60);
}

// The banner's sentence for one Rem's fallback; `name` is the Rem's, shown with several Rems.
export function fallbackLine(item, now = new Date(), name = "") {
  const who = name ? `${name} is using` : "Using";
  const why = item.reason ? ` ${item.from_label || item.from_provider} failed because ${item.reason}.` : "";
  const left = timeLeft(item.until, now);
  return `${who} fallback ${item.label || item.provider}.${why}${left ? ` Back to ${item.from_label || item.from_provider} in ${left}.` : ""}`;
}

const STOPPED_LEAD = "Stopped starting new work: ";
// The stopped banner's buttons: start self-work now (Start now), and, for a Rem with no
// fallback providers, open its settings at them.
export const TRY_AGAIN_BUTTON = "Try again now";
export const SET_FALLBACKS_BUTTON = "Set fallback providers";

// When a stopped Rem's self-work starts again by itself, as stop_line on the backend says it:
// after a sign-in, or once its wait is over or the provider answers. "" past the wait.
export function stoppedRetry(item, now = new Date()) {
  const name = item.label || item.provider;
  if (item.cause === "signed_out") return `Starts again once you sign in to ${name}.`;
  const end = Date.parse(item.retry_at);
  if (Number.isNaN(end) || end <= now.getTime()) return "";
  return `Tries again in ${timeLeft(item.retry_at, now)}, or as soon as ${name} answers.`;
}

// A stopped Rem's line: the backend's sentence, which names the Rem when several are shown,
// then when it starts again.
export function stoppedLine(item, name = "", now = new Date()) {
  const text = String(item.text || "");
  const reason = text.startsWith(STOPPED_LEAD) ? text.slice(STOPPED_LEAD.length) : text;
  const lead = name ? `${name}'s self-work stopped starting new work. ${reason.charAt(0).toUpperCase()}${reason.slice(1)}` : text;
  return [lead, stoppedRetry(item, now)].filter(Boolean).join(" ");
}

// Set fallback providers asks for a Rem's settings pane with its Fallback providers group
// open. The pane may still be loading, so the request waits here (briefly) until that Rem's
// group mounts and takes it.
const REQUEST_TTL = 15000;
let fallbacksRequest = null;
const requestListeners = new Set();

export function openFallbackSettings(remId) {
  fallbacksRequest = { remId, at: Date.now() };
  for (const listener of requestListeners) listener();
  window.dispatchEvent(new CustomEvent("raticode:open-rem-settings", { detail: { remId } }));
}

// Calls `open` when a request names `remId`, now or later, once per request. Returns the
// function that stops listening.
export function onFallbacksRequest(remId, open) {
  const check = () => {
    if (!fallbacksRequest || fallbacksRequest.remId !== remId) return;
    const fresh = Date.now() - fallbacksRequest.at < REQUEST_TTL;
    fallbacksRequest = null;
    if (fresh) open();
  };
  requestListeners.add(check);
  check();
  return () => requestListeners.delete(check);
}

// The list with the entry at `index` moved by `step` (−1 up, 1 down); unchanged at an end.
export function moveEntry(list, index, step) {
  const target = index + step;
  if (index < 0 || index >= list.length || target < 0 || target >= list.length) return list;
  const next = [...list];
  [next[index], next[target]] = [next[target], next[index]];
  return next;
}
