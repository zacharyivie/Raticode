// Several Rems in one chat: names, pictures, "@" completion and the per-Rem filter.
// The backend's rules live in src/gofer/ui/rems.py; the phone mirrors these in Rems.kt.

import { plural } from "./numbers.js";
import { andList } from "./listText.js";

const DEFAULT_REM_ID = "rem";

// Each added Rem's picture is Rem's rat in another colour: a hue turn from Rem's indigo.
const PICTURE_HUES = {
  rem: 0,
  teal: -70,
  amber: 160,
  rose: 95,
  violet: 30,
  lime: -130,
  sky: -35,
  coral: 125,
  slate: 0,
};

export function pictureFilter(picture) {
  if (picture === "slate") return "grayscale(0.85)";
  const turn = PICTURE_HUES[picture] ?? 0;
  return turn ? `hue-rotate(${turn}deg)` : "";
}

// The rat's fur in Rem's picture (indigo-android-open-face-128.png), before any hue turn.
const FUR = [104, 110, 163];

// A Rem's skin colour: its picture's fur after the same filter the picture gets, worked out with
// CSS's own hue-rotate() and grayscale() matrices, as "#rrggbb". The strip's pulse uses it. The
// phone works out the same colours (Rems.skin).
export function pictureSkin(picture) {
  let matrix;
  if (picture === "slate") {
    const s = 1 - 0.85;
    matrix = [[0.2126 + 0.7874 * s, 0.7152 - 0.7152 * s, 0.0722 - 0.0722 * s], [0.2126 - 0.2126 * s, 0.7152 + 0.2848 * s, 0.0722 - 0.0722 * s], [0.2126 - 0.2126 * s, 0.7152 - 0.7152 * s, 0.0722 + 0.9278 * s]];
  } else {
    const turn = ((PICTURE_HUES[picture] ?? 0) * Math.PI) / 180;
    const c = Math.cos(turn);
    const s = Math.sin(turn);
    matrix = [
      [0.213 + c * 0.787 - s * 0.213, 0.715 - c * 0.715 - s * 0.715, 0.072 - c * 0.072 + s * 0.928],
      [0.213 - c * 0.213 + s * 0.143, 0.715 + c * 0.285 + s * 0.14, 0.072 - c * 0.072 - s * 0.283],
      [0.213 - c * 0.213 - s * 0.787, 0.715 - c * 0.715 + s * 0.715, 0.072 + c * 0.928 + s * 0.072],
    ];
  }
  const channel = row => Math.max(0, Math.min(255, Math.round(row[0] * FUR[0] + row[1] * FUR[1] + row[2] * FUR[2])));
  return `#${matrix.map(row => channel(row).toString(16).padStart(2, "0")).join("")}`;
}

// What a Rem is busy with, in words for its picture's accessible name: "working on 2 things".
export function workingWords(count) {
  return count > 0 ? `working on ${count} ${count === 1 ? "thing" : "things"}` : "";
}

export function remOf(item) {
  return item?.rem_id || DEFAULT_REM_ID;
}

// Keep colour-only pictures unchanged. A picture with parts also carries its fur
// colour in picture for clients that only know the colour.
export function remPictureFields(rem, fallback = "rem") {
  return { picture: String(rem.picture || fallback), ...(rem.picture_parts ? { picture_parts: rem.picture_parts } : {}) };
}

// The Rem with this id, a removed Rem's kept name, or the default Rem.
export function remById(rems = [], id = DEFAULT_REM_ID, former = {}) {
  const found = rems.find(rem => rem.id === id);
  if (found) return found;
  if (former?.[id]) return { id, name: former[id].name, ...remPictureFields(former[id], "slate"), removed: true };
  return rems.find(rem => rem.id === DEFAULT_REM_ID) || { id: DEFAULT_REM_ID, name: "Rem", picture: "rem", default: true };
}

// The "@" fragment the caret ends, such as "@Ha" in "ask @Ha|", or null.
export function mentionAt(draft = "", caret = draft.length) {
  const before = draft.slice(0, caret);
  const match = /(^|[\s(])@([\p{L}\p{N}_-]{0,24})$/u.exec(before);
  if (!match) return null;
  return { start: caret - match[2].length - 1, query: match[2] };
}

// Rems whose name starts with what was typed after "@"; every Rem for a bare "@".
export function mentionMatches(rems = [], query = "") {
  const typed = query.toLocaleLowerCase();
  return rems.filter(rem => rem.name.toLocaleLowerCase().startsWith(typed));
}

// The draft with the "@" fragment replaced by the full name and a space, and the caret after it.
export function completeMention(draft, mention, name) {
  const end = mention.start + 1 + mention.query.length;
  const rest = draft.slice(end);
  const spacer = rest.startsWith(" ") ? "" : " ";
  const next = `${draft.slice(0, mention.start)}@${name}${spacer}${rest}`;
  return { draft: next, caret: mention.start + name.length + 2 };
}

export function isAddedRem(rem) {
  return rem.id !== DEFAULT_REM_ID && !rem.default && !rem.removed;
}

// Choose once when Add a Rem opens. Unused colours tie at zero.
export function suggestPicture({ pictures, rems }, random = Math.random) {
  const counts = new Map(pictures.map(picture => [picture, 0]));
  for (const rem of rems) {
    if (!isAddedRem(rem) || !counts.has(rem.picture)) continue;
    counts.set(rem.picture, counts.get(rem.picture) + 1);
  }
  const least = Math.min(...counts.values());
  const choices = pictures.filter(picture => counts.get(picture) === least);
  return choices[Math.floor(random() * choices.length)];
}

// Add a Rem's name fields: the name the user typed, kept as typed, or, left blank, the
// unused rat name the form showed (the listing's suggested_name). The backend keeps that
// one if it is still free and otherwise picks another unused name.
export function newRemName(typed, suggested) {
  const name = String(typed || "").trim();
  if (name) return { name };
  return suggested ? { suggested_name: suggested } : {};
}

// Which Rems a user message went to, as the backend routed it.
export function routedTo(message) {
  return Array.isArray(message?.routed_to) ? message.routed_to : [];
}

// The line under a message of yours about who has it: "Auto-routed to Hamtaro" when Rem routed it on
// its own, saying so when Rem couldn't decide and gave work to the first Rem with the project, and
// "Sent to Pax by you" after Send to…. Nothing when you named the Rem.
export function routedNote(message, rems = [], former = {}) {
  const all = routedTo(message);
  const named = ids => ids.map(id => remById(rems, id, former).name).join(", ");
  if (message?.sent_by_you && all.length) return `Sent to ${named(all)} by you`;
  const targets = all.filter(id => id !== DEFAULT_REM_ID);
  if (!message?.auto_routed || !targets.length) return "";
  if (message.route_guess) return `Auto-routed to ${named(targets)}, the first Rem with this project; Rem couldn't decide`;
  return `Auto-routed to ${named(targets)}`;
}

// The Rems Send to… beside that line offers: every Rem the message isn't with, Rem included.
export function sendToChoices(message, rems = []) {
  if (!routedNote(message, rems)) return [];
  const targets = routedTo(message);
  return rems.filter(rem => !targets.includes(rem.id));
}

// Whether a message belongs in the chat filtered to one Rem: that Rem's own messages, and
// the user's messages it was given. The default Rem gets the user's messages nobody else got.
export function belongsTo(message, remId) {
  if (!remId) return true;
  if (message?.role === "user") {
    const targets = routedTo(message);
    if (!targets.length) return remId === DEFAULT_REM_ID;
    return targets.includes(remId);
  }
  return remOf(message) === remId;
}

// Each Rem's replies to messages it read while its first reply ran, oldest first, with the
// rem_id of the Rem writing it (the default Rem's from a backend that names none). Each runs at
// the same time as that Rem's first reply and has its own Cancel. An older backend sends none.
export function otherReplies(conversation) {
  const others = Array.isArray(conversation?.other_replies) ? conversation.other_replies : [];
  return others.filter(reply => reply && typeof reply.id === "string" && reply.turn_state === "replying")
    .map(reply => (typeof reply.rem_id === "string" && reply.rem_id ? reply : { ...reply, rem_id: DEFAULT_REM_ID }));
}

// Which Rems are replying now: the default Rem, each lane and each Rem with a reply beside its first.
export function replyingRems(conversation, rems = []) {
  const lanes = conversation?.lanes || {};
  const ids = [];
  if (conversation?.turn_state === "replying") ids.push(DEFAULT_REM_ID);
  for (const [id, lane] of Object.entries(lanes)) if (lane?.turn_state === "replying") ids.push(id);
  for (const reply of otherReplies(conversation)) if (!ids.includes(reply.rem_id)) ids.push(reply.rem_id);
  return ids.map(id => remById(rems, id));
}

export const DEFAULT_REMS = Object.freeze([Object.freeze({ id: DEFAULT_REM_ID, name: "Rem", picture: "rem", default: true })]);

// The snapshot's Rems, the default first, keeping the same array while nothing changed so the
// chat doesn't re-render on every poll. An older backend sends none: only Rem.
export function sameRems(next, current = DEFAULT_REMS) {
  if (!Array.isArray(next) || !next.length) return current?.length === 1 && current[0].id === DEFAULT_REM_ID ? current : DEFAULT_REMS;
  const cleaned = next.filter(rem => rem && typeof rem.id === "string" && rem.id)
    .map(rem => ({ id: rem.id, name: String(rem.name || "Rem"), ...remPictureFields(rem), ...(rem.id === DEFAULT_REM_ID ? { default: true } : {}) }));
  const withDefault = cleaned.some(rem => rem.id === DEFAULT_REM_ID) ? cleaned : [DEFAULT_REMS[0], ...cleaned];
  return JSON.stringify(withDefault) === JSON.stringify(current) ? current : withDefault;
}

// Whether a chat has Rems besides the default one, so names and pictures show.
export const hasAddedRems = (rems = []) => rems.some(rem => rem.id !== DEFAULT_REM_ID);

// Whether the chat names who wrote each run of messages: while there are added Rems, and
// after they're removed while their messages are still in the chat, so a removed Rem's
// messages keep its name and picture instead of looking like the default Rem's.
export function showsRemNames(rems = [], messages = []) {
  return hasAddedRems(rems) || messages.some(message => message?.role !== "user" && remOf(message) !== DEFAULT_REM_ID);
}

// The Rems the waiting line is for, from the backend's waiting_for: those the unread messages
// go to, such as Cody for "@Cody …". Empty with only the default Rem, or from an older backend.
export function waitingRems(conversation, rems = [], former = {}) {
  if (conversation?.turn_state !== "waiting" || !Array.isArray(conversation.waiting_for)) return [];
  return conversation.waiting_for.filter(id => typeof id === "string" && id).map(id => remById(rems, id, former));
}

// Whether this row starts a new run in the chat: another role, or another Rem's message.
export function startsRun(before, message) {
  if (!before) return true;
  const role = message?.role || "rem";
  if ((before.role || "rem") !== role) return true;
  return role !== "user" && remOf(before) !== remOf(message);
}

// The "@" list's keyboard: what a key does while suggestions show. Returns null when the
// list doesn't take the key (the box handles it), else { index, complete, close }.
export function mentionKey(key, index, count) {
  if (!count) return null;
  if (key === "ArrowDown") return { index: (index + 1) % count };
  if (key === "ArrowUp") return { index: (index - 1 + count) % count };
  if (key === "Enter" || key === "Tab") return { index, complete: true };
  if (key === "Escape") return { index, close: true };
  return null;
}

// Each added Rem replying now in its own lane, with its label, draft and the message it answers.
export function replyingLanes(conversation, rems = [], former = {}) {
  const lanes = conversation?.lanes && typeof conversation.lanes === "object" ? conversation.lanes : {};
  return Object.entries(lanes)
    .filter(([id, lane]) => id !== DEFAULT_REM_ID && lane?.turn_state === "replying")
    .map(([id, lane]) => ({ rem: remById(rems, id, former), lane }));
}

// Settings › Rems while changes save: each pending change laid over its Rem in the last
// listing, oldest first, so a switch, box or picture shows the new value at once. The
// self-work switches live in the Rem's self_work; the revision only goes to the backend.
const SELF_WORK_SWITCHES = new Set(["enabled", "auto_pull_backlog", "auto_approve_proposals", "retry_blocked"]);
const SENT_ONLY = new Set(["revision", "confirm_auto_approve"]);

export function pendingRems(view, pending = []) {
  if (!Array.isArray(view?.rems) || !pending.length) return view;
  return {
    ...view,
    rems: view.rems.map(rem => pending.filter(item => item.rem === rem.id).reduce((shown, { change }) => {
      const next = { ...shown, self_work: { ...(shown.self_work || {}) } };
      for (const [key, value] of Object.entries(change || {})) {
        if (SENT_ONLY.has(key)) continue;
        // "Stop using fallback model" ends the fallback at once.
        if (key === "stop_fallback") { next.fallback = null; continue; }
        if (SELF_WORK_SWITCHES.has(key)) next.self_work[key] = value;
        else next[key] = value;
      }
      // A pending work selection supersedes the model resolved for the previous configuration.
      if (next.config?.provider !== shown.config?.provider || next.config?.model !== shown.config?.model) delete next.work_model;
      if (change?.picture_parts) next.picture = change.picture_parts.fur;
      else if (change?.picture && shown.picture_parts) next.picture_parts = { ...shown.picture_parts, fur: change.picture };
      return next;
    }, rem)),
  };
}

// Settings › Rem › Rems: the one line under a Rem's name in the list, such as
// "3 projects · Self-work on · Codex · 1 running". The default Rem's provider is set under
// Models and accounts, so its line leaves it out; an added Rem without its own provider
// follows Rem's.
export function remListLine(rem, providerLabel = id => id) {
  if (!rem) return "";
  const provider = rem.default ? null : rem.config?.provider ? providerLabel(rem.config.provider) : "Same as Rem";
  return [remWorkLine(rem, false), provider, rem.running > 0 ? `${rem.running} running` : null].filter(Boolean).join(" · ");
}

// A Rem's projects and self-work in a few words, such as "1 project · Self-work on · 2 at
// once"; the folded header of an added Rem's Projects and self-work.
export function remWorkLine(rem, withThreads = true) {
  if (!rem) return "";
  const count = Array.isArray(rem.projects) ? rem.projects.length : 0;
  return [
    count === 1 ? "1 project" : `${count} projects`,
    rem.self_work?.enabled ? "Self-work on" : "Self-work off",
    withThreads && rem.max_threads ? `${rem.max_threads} at once` : null,
  ].filter(Boolean).join(" · ");
}

// What Remove asks before an added Rem goes, naming what happens to what it has: "Remove
// Hamtaro? Its 3 open tickets, 2 tasks and 5 objectives go to Rem. Its list of 2 projects and
// its self-work settings are deleted and won't come back if you add a Rem with this name again.
// Running work finishes, and old messages keep its name." A part with nothing in it is left out.
// Only the list of projects goes; the project folders stay. The phone's Rems.removeQuestion
// says the same.
export function removeQuestion(rem) {
  if (!rem) return "";
  const tickets = Number(rem.open_tickets) || 0;
  const tasks = Number(rem.tasks) || 0;
  const objectives = Number(rem.open_objectives) || 0;
  const projects = Array.isArray(rem.projects) ? rem.projects.length : 0;
  const moved = [
    tickets ? plural(tickets, "open ticket", "open tickets") : null,
    tasks ? plural(tasks, "task", "tasks") : null,
    objectives ? plural(objectives, "objective", "objectives") : null,
  ].filter(Boolean);
  const single = moved.length === 1 && tickets + tasks + objectives === 1;
  const deleted = [
    projects ? `its list of ${plural(projects, "project", "projects")}` : null,
    rem.self_work?.enabled ? "its self-work settings" : null,
  ].filter(Boolean);
  const verb = deleted.length > 1 || !projects ? "are" : "is";
  const gone = deleted.length
    ? `${remNamesLine(deleted.map(name => ({ name })))} ${verb} deleted and won't come back if you add a Rem with this name again.`
    : null;
  return [
    `Remove ${rem.name}?`,
    moved.length ? `Its ${remNamesLine(moved.map(name => ({ name })))} ${single ? "goes" : "go"} to Rem.` : null,
    gone ? gone[0].toUpperCase() + gone.slice(1) : null,
    "Running work finishes, and old messages keep its name.",
  ].filter(Boolean).join(" ");
}

// The line under an added Rem's What it's for field: the Rem the backend reads its
// instructions as handing the tickets it files to ("Tickets it files go to Rem."), from the
// listing's tickets_go_to. Blank from a backend too old to send it. The phone's
// Rems.ticketsGoToLine says the same.
export function ticketsGoToLine(rem, rems = []) {
  if (!rem || rem.tickets_go_to === undefined) return "";
  if (!rem.tickets_go_to) return "No Rem named: tickets it files stay with it, or go to a Rem that has their project.";
  const to = rems.find(item => item.id === rem.tickets_go_to);
  return `Tickets it files go to ${to?.name || rem.tickets_go_to}.`;
}

// The Rems group's header line while it's folded: who there is, such as "Rem, Pax and Cody".
export function remNamesLine(rems = []) {
  return andList(rems.map(rem => rem.name).filter(Boolean));
}
