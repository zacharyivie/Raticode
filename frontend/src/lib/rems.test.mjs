import { test } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import { contrastRatio } from "./colorContrast.js";
import { DEFAULT_REMS, belongsTo, completeMention, mentionAt, mentionMatches, otherReplies, pictureFilter, remById, replyingLanes, replyingRems, routedNote, sameRems, sendToChoices, showsRemNames, startsRun, mentionKey, hasAddedRems, newRemName, pendingRems, waitingRems, pictureSkin, workingWords, removeQuestion, suggestPicture, ticketsGoToLine } from "./rems.js";

const REMS = [
  { id: "rem", name: "Rem", picture: "rem", default: true },
  { id: "hamtaro-1a2b", name: "Hamtaro", picture: "amber" },
  { id: "pax-9f00", name: "Pax", picture: "teal" },
];

test("@ fragments are found only where the caret ends them", () => {
  assert.deepEqual(mentionAt("ask @Ha"), { start: 4, query: "Ha" });
  assert.deepEqual(mentionAt("@"), { start: 0, query: "" });
  assert.equal(mentionAt("me@Ha"), null);
  assert.equal(mentionAt("ask @Ha now"), null);
  assert.deepEqual(mentionAt("ask @Ha now", 7), { start: 4, query: "Ha" });
});

test("@Ha suggests Hamtaro and Enter completes the name", () => {
  const mention = mentionAt("please @Ha");
  assert.deepEqual(mentionMatches(REMS, mention.query).map(rem => rem.name), ["Hamtaro"]);
  assert.deepEqual(mentionMatches(REMS, "").map(rem => rem.name), ["Rem", "Hamtaro", "Pax"]);
  assert.deepEqual(completeMention("please @Ha", mention, "Hamtaro"), { draft: "please @Hamtaro ", caret: 16 });
  const middle = mentionAt("@Ha fix it", 3);
  assert.deepEqual(completeMention("@Ha fix it", middle, "Hamtaro"), { draft: "@Hamtaro fix it", caret: 9 });
});


test("filtering by a Rem keeps its own messages and what it was given", () => {
  const messages = [
    { id: "u1", role: "user", body: "hi" },
    { id: "u2", role: "user", body: "fix it", routed_to: ["hamtaro-1a2b"], auto_routed: true },
    { id: "r1", role: "rem", body: "hello" },
    { id: "r2", role: "rem", body: "on it", rem_id: "hamtaro-1a2b" },
  ];
  const ids = remId => messages.filter(message => belongsTo(message, remId)).map(message => message.id);
  assert.deepEqual(ids("hamtaro-1a2b"), ["u2", "r2"]);
  assert.deepEqual(ids("rem"), ["u1", "r1"]);
  assert.deepEqual(ids(null), ["u1", "u2", "r1", "r2"]);
});

test("only an automatic route shows the small note", () => {
  assert.equal(routedNote({ routed_to: ["hamtaro-1a2b"], auto_routed: true }, REMS), "Auto-routed to Hamtaro");
  assert.equal(routedNote({ routed_to: ["hamtaro-1a2b"] }, REMS), "");
  assert.equal(routedNote({ routed_to: ["rem"], auto_routed: true }, REMS), "");
});

test("the note says when Rem couldn't decide, and who you sent the message to", () => {
  const guess = { routed_to: ["hamtaro-1a2b"], auto_routed: true, route_guess: true };
  assert.equal(routedNote(guess, REMS), "Auto-routed to Hamtaro, the first Rem with this project; Rem couldn't decide");
  assert.match(routedNote(guess, REMS), /Rem couldn't decide/);
  assert.equal(routedNote({ routed_to: ["pax-9f00"], sent_by_you: true }, REMS), "Sent to Pax by you");
  assert.equal(routedNote({ routed_to: ["rem"], sent_by_you: true }, REMS), "Sent to Rem by you");
  // Send to… lists every Rem the message isn't with, Rem included, and nothing without a note.
  assert.deepEqual(sendToChoices(guess, REMS).map(rem => rem.name), ["Rem", "Pax"]);
  assert.deepEqual(sendToChoices({ routed_to: ["pax-9f00"], sent_by_you: true }, REMS).map(rem => rem.name), ["Rem", "Hamtaro"]);
  assert.deepEqual(sendToChoices({ routed_to: ["pax-9f00"] }, REMS), []);
});

test("removed Rems keep their name and pictures get their colour", () => {
  assert.equal(remById(REMS, "gone-1", { "gone-1": { name: "Juno", picture: "rose" } }).name, "Juno");
  assert.equal(remById(REMS, "unknown").id, "rem");
  assert.equal(pictureFilter("rem"), "");
  assert.match(pictureFilter("amber"), /hue-rotate/);
  assert.equal(replyingRems({ turn_state: "idle", lanes: { "pax-9f00": { turn_state: "replying" } } }, REMS)[0].name, "Pax");
});

test("snapshots keep the default Rem first and the same array while nothing changed", () => {
  assert.equal(sameRems(undefined), DEFAULT_REMS);
  const listed = sameRems([{ id: "pax-9f00", name: "Pax", picture: "teal" }]);
  assert.deepEqual(listed.map(rem => rem.id), ["rem", "pax-9f00"]);
  assert.equal(sameRems([{ id: "rem", name: "Rem", picture: "rem" }, { id: "pax-9f00", name: "Pax", picture: "teal" }], listed), listed);
  assert.equal(hasAddedRems(DEFAULT_REMS), false);
  assert.equal(hasAddedRems(listed), true);
});

test("a run of messages starts again when another Rem writes", () => {
  assert.equal(startsRun(null, { role: "rem" }), true);
  assert.equal(startsRun({ role: "rem" }, { role: "rem" }), false);
  assert.equal(startsRun({ role: "rem" }, { role: "rem", rem_id: "pax-9f00" }), true);
  assert.equal(startsRun({ role: "user" }, { role: "user" }), false);
  assert.equal(startsRun({ role: "user" }, { role: "rem" }), true);
});

test("Rem, Rem, Rem, Pax, Rem: a header whenever the sender changes, shared while it doesn't", () => {
  const messages = [{ role: "rem" }, { role: "rem" }, { role: "rem" }, { role: "rem", rem_id: "pax-9f00" }, { role: "rem" }];
  const firsts = messages.map((message, index) => startsRun(messages[index - 1] || null, message));
  assert.deepEqual(firsts, [true, false, false, true, true]);
});

test("a removed Rem's messages keep names on, so they never look like the default Rem's", () => {
  const only = [REMS[0]];
  assert.equal(showsRemNames(only, [{ role: "user" }, { role: "rem" }]), false);
  assert.equal(showsRemNames(only, [{ role: "rem" }, { role: "rem", rem_id: "gone-1" }]), true);
  assert.equal(showsRemNames(REMS, []), true);
  assert.equal(remById(only, "gone-1", { "gone-1": { name: "Juno", picture: "rose" } }).name, "Juno");
});

test("the waiting line is for the Rems the unread messages go to", () => {
  const conversation = { turn_state: "waiting", waiting_for: ["rem", "pax-9f00"] };
  assert.deepEqual(waitingRems(conversation, REMS).map(rem => rem.name), ["Rem", "Pax"]);
  assert.deepEqual(waitingRems({ ...conversation, turn_state: "replying" }, REMS), []);
  assert.deepEqual(waitingRems({ turn_state: "waiting" }, REMS), []);
});

test("the @ list takes the arrows, Enter, Tab and Escape only while it shows", () => {
  assert.equal(mentionKey("Enter", 0, 0), null);
  assert.deepEqual(mentionKey("ArrowDown", 2, 3), { index: 0 });
  assert.deepEqual(mentionKey("ArrowUp", 0, 3), { index: 2 });
  assert.deepEqual(mentionKey("Enter", 1, 3), { index: 1, complete: true });
  assert.deepEqual(mentionKey("Tab", 1, 3), { index: 1, complete: true });
  assert.deepEqual(mentionKey("Escape", 1, 3), { index: 1, close: true });
  assert.equal(mentionKey("a", 0, 3), null);
});

test("each added Rem replying in its own lane shows with its name", () => {
  const conversation = { turn_state: "replying", lanes: { "pax-9f00": { turn_state: "replying", draft_reply: "On it" }, "hamtaro-1a2b": { turn_state: "idle" } } };
  const lanes = replyingLanes(conversation, REMS);
  assert.deepEqual(lanes.map(entry => entry.rem.name), ["Pax"]);
  assert.equal(lanes[0].lane.draft_reply, "On it");
  assert.deepEqual(replyingRems(conversation, REMS).map(rem => rem.name), ["Rem", "Pax"]);
  assert.deepEqual(replyingLanes(null, REMS), []);
});

test("Rem's replies beside its first keep it replying, only those still answering", () => {
  const conversation = { turn_state: "idle", other_replies: [{ id: "a", turn_state: "replying", pending: "m2" }, { id: "b", turn_state: "idle" }, null] };
  assert.deepEqual(otherReplies(conversation).map(reply => reply.id), ["a"]);
  assert.deepEqual(replyingRems(conversation, REMS).map(rem => rem.name), ["Rem"]);
  assert.deepEqual(otherReplies({ turn_state: "replying" }), []);
  assert.deepEqual(otherReplies(null), []);
  // A backend that names no Rem means the default Rem's; an added Rem's reply keeps its Rem.
  assert.equal(otherReplies(conversation)[0].rem_id, "rem");
  const pax = { turn_state: "idle", lanes: { "pax-9f00": { turn_state: "idle" } }, other_replies: [{ id: "c", rem_id: "pax-9f00", turn_state: "replying" }] };
  assert.deepEqual(replyingRems(pax, REMS).map(rem => rem.name), ["Pax"]);
});

test("Settings › Rems shows a change still saving on its Rem, self-work switches in self_work", () => {
  const view = { revision: 7, rems: [
    { id: "rem", name: "Rem", projects: ["/a"], self_work: { enabled: true, auto_pull_backlog: false }, max_threads: 2 },
    { id: "pax-9f00", name: "Pax", picture: "teal", projects: [], self_work: { enabled: false }, config: {}, max_threads: 2 },
  ] };
  assert.equal(pendingRems(view, []), view);
  const shown = pendingRems(view, [
    { rem: "pax-9f00", change: { enabled: true, revision: 7 } },
    { rem: "pax-9f00", change: { picture: "amber", max_threads: 4 } },
    { rem: "pax-9f00", change: { auto_approve_proposals: true, confirm_auto_approve: true } },
    { rem: "pax-9f00", change: { retry_blocked: false } },
    { rem: "rem", change: { projects: ["/a", "/b"] } },
  ]);
  const pax = shown.rems[1];
  assert.deepEqual(pax.self_work, { enabled: true, auto_approve_proposals: true, retry_blocked: false });
  assert.equal(pax.picture, "amber");
  assert.equal(pax.max_threads, 4);
  assert.equal("revision" in pax || "confirm_auto_approve" in pax, false);
  assert.deepEqual(shown.rems[0].projects, ["/a", "/b"]);
  assert.equal(shown.revision, 7);
  assert.equal(view.rems[1].self_work.enabled, false, "the listing itself is left as it was");
});

test("a fallback list and Stop using fallback model show before the save answers", () => {
  const view = { revision: 2, rems: [{ id: "rem", name: "Rem", fallback_providers: [], fallback: { kind: "fallback", provider: "codex" } }] };
  const [rem] = pendingRems(view, [
    { rem: "rem", change: { fallback_providers: [{ provider: "cursor", model: "" }] } },
    { rem: "rem", change: { stop_fallback: true } },
  ]).rems;
  assert.deepEqual(rem.fallback_providers, [{ provider: "cursor", model: "" }]);
  assert.equal(rem.fallback, null);
  assert.equal("stop_fallback" in rem, false);
});

test("Settings › Rem › Rems describes each Rem in one line, and the folded group names them", async () => {
  const { remListLine, remNamesLine, remWorkLine } = await import("./rems.js");
  const label = id => ({ codex: "Codex" })[id] || id;
  const rem = { id: "rem", name: "Rem", default: true, projects: ["/a", "/b", "/c"], self_work: { enabled: true }, config: {}, running: 1, max_threads: 3 };
  assert.equal(remListLine(rem, label), "3 projects · Self-work on · 1 running", "the default Rem's models are under Models and accounts");
  const cody = { id: "cody-1", name: "Cody", projects: ["/a"], self_work: { enabled: false }, config: { provider: "codex" }, running: 0, max_threads: 2 };
  assert.equal(remListLine(cody, label), "1 project · Self-work off · Codex");
  assert.equal(remListLine({ ...cody, config: {} }, label), "1 project · Self-work off · Same as Rem");
  assert.equal(remListLine(null), "");
  assert.equal(remWorkLine(cody), "1 project · Self-work off · 2 at once");
  assert.equal(remWorkLine({ name: "New" }), "0 projects · Self-work off");
  assert.equal(remNamesLine([]), "");
  assert.equal(remNamesLine([rem]), "Rem");
  assert.equal(remNamesLine([rem, cody]), "Rem and Cody");
  assert.equal(remNamesLine([rem, { name: "Pax" }, cody]), "Rem, Pax and Cody");
});

test("Add a Rem can suggest each tied picture, before and after all colours are used", () => {
  const pictures = ["teal", "amber", "rose"];
  const rems = [{ ...REMS[0], picture: "amber" }, { picture: "teal" }, { picture: "rose", removed: true }];
  for (const more of [[], pictures.map(picture => ({ picture }))]) {
    const view = { pictures, rems: [...rems, ...more] };
    assert.equal(suggestPicture(view, () => 0), "amber");
    assert.equal(suggestPicture(view, () => 0.99), "rose");
  }
});

test("Add a Rem keeps a typed name and otherwise sends the suggested rat name", () => {
  assert.deepEqual(newRemName("  Biscuit ", "Remy"), { name: "Biscuit" });
  assert.deepEqual(newRemName("", "Remy"), { suggested_name: "Remy" });
  assert.deepEqual(newRemName("   ", "Remy"), { suggested_name: "Remy" });
  // An older desktop sends no suggestion; the backend then picks the name itself.
  assert.deepEqual(newRemName("", ""), {});
});

// The phone's RemsTest.skinMatchesDesktop pins the same table, so a Rem pulses in the same
// colour on both.
test("each Rem's skin colour is its picture's fur after the picture's own filter", () => {
  assert.deepEqual(Object.fromEntries(["rem", "teal", "amber", "rose", "violet", "lime", "sky", "coral", "slate"].map(picture => [picture, pictureSkin(picture)])), {
    rem: "#686ea3", teal: "#3e7f7a", amber: "#8a6d44", rose: "#a46175", violet: "#8266a1", lime: "#4f7e4a", sky: "#4d7895", coral: "#9f655b", slate: "#6f7078",
  });
  assert.equal(pictureSkin(undefined), "#686ea3", "an unknown picture is Rem's own indigo");
  assert.notEqual(pictureSkin("rem"), "#10b981", "not the old green ring");
});

test("a Rem's work reads in words for its picture's accessible name", () => {
  assert.equal(workingWords(0), "");
  assert.equal(workingWords(1), "working on 1 thing");
  assert.equal(workingWords(3), "working on 3 things");
});

test("the strip's pulse uses each Rem's skin colour, stops for reduced motion, and its count stays readable", () => {
  const css = fs.readFileSync(new URL("../components/RemHome.css", import.meta.url), "utf8");
  const rule = selector => {
    const start = css.indexOf(`${selector} {`);
    assert.ok(start >= 0, `${selector} is missing`);
    return css.slice(start, css.indexOf("}", start));
  };
  assert.match(rule(".rem-strip-picture::before"), /border: 2px solid var\(--rem-skin/);
  assert.match(rule(".rem-strip-item[data-busy] .rem-strip-picture::before"), /animation: rem-strip-busy/);
  assert.match(css, /@media \(prefers-reduced-motion: reduce\) \{ \.rem-strip-item\[data-busy\] \.rem-strip-picture::before \{ animation: none; \} \}/);
  // White on a black veil over the brightest possible pixel (pure white) still meets WCAG AA.
  const count = rule(".rem-strip-count");
  assert.match(count, /color: #fff/);
  const alpha = Number(/background: rgb\(0 0 0 \/ ([.\d]+)\)/.exec(count)[1]);
  const veiled = Array(3).fill(255 * (1 - alpha));
  const ratio = contrastRatio([255, 255, 255], veiled);
  assert.ok(ratio >= 4.5, `count contrast over white is ${ratio.toFixed(2)}`);
});

test("Remove names what goes to Rem with a Rem, what is deleted, and leaves out what it doesn't have", () => {
  const rem = (fields = {}) => ({ id: "hamtaro-1a2b", name: "Hamtaro", projects: [], self_work: { enabled: false }, open_tickets: 0, tasks: 0, open_objectives: 0, ...fields });
  assert.equal(removeQuestion(rem({ open_tickets: 3, tasks: 2, open_objectives: 5, projects: ["/a", "/b"], self_work: { enabled: true } })),
    "Remove Hamtaro? Its 3 open tickets, 2 tasks and 5 objectives go to Rem. Its list of 2 projects and its self-work settings are deleted "
    + "and won't come back if you add a Rem with this name again. Running work finishes, and old messages keep its name.");
  assert.equal(removeQuestion(rem({ open_tickets: 1, projects: ["/a"] })),
    "Remove Hamtaro? Its 1 open ticket goes to Rem. Its list of 1 project is deleted and won't come back if you add a Rem with this name again. "
    + "Running work finishes, and old messages keep its name.");
  assert.equal(removeQuestion(rem({ tasks: 1, open_objectives: 1, self_work: { enabled: true } })),
    "Remove Hamtaro? Its 1 task and 1 objective go to Rem. Its self-work settings are deleted and won't come back if you add a Rem with this name again. "
    + "Running work finishes, and old messages keep its name.");
  assert.match(removeQuestion(rem({ self_work: { enabled: true } })), /Its self-work settings are deleted/);
  // Nothing of its own: only what always holds.
  assert.equal(removeQuestion(rem()), "Remove Hamtaro? Running work finishes, and old messages keep its name.");
  // An older backend without the counts names no tickets, tasks or objectives.
  assert.doesNotMatch(removeQuestion({ name: "Pax", projects: ["/a"] }), /ticket|task|objective|NaN|undefined/);
});

test("The line under What it's for names the Rem the backend says gets its tickets, by name", () => {
  assert.equal(ticketsGoToLine({ id: "pax-9f00", tickets_go_to: "rem" }, REMS), "Tickets it files go to Rem.");
  assert.equal(ticketsGoToLine({ id: "pax-9f00", tickets_go_to: "hamtaro-1a2b" }, REMS), "Tickets it files go to Hamtaro.");
  assert.equal(ticketsGoToLine({ id: "pax-9f00", tickets_go_to: null }, REMS),
    "No Rem named: tickets it files stay with it, or go to a Rem that has their project.");
  // A Rem the list doesn't have yet keeps its id rather than a blank.
  assert.equal(ticketsGoToLine({ id: "pax-9f00", tickets_go_to: "juno-1" }, REMS), "Tickets it files go to juno-1.");
  // An older backend sends nothing: no line.
  assert.equal(ticketsGoToLine({ id: "pax-9f00" }, REMS), "");
});

test("chat and pending edits keep picture parts across face-only and colour-only changes", () => {
  const parts = { version: 1, face: "cheerful", ears: "round", fur: "teal", background: "lime" };
  const pax = { ...REMS[2], picture_parts: parts };
  const listed = sameRems([pax]);
  assert.deepEqual(listed[1], pax);
  assert.equal(sameRems([pax], listed), listed);
  const sleepy = { ...parts, face: "sleepy" };
  const changed = sameRems([{ ...pax, picture_parts: sleepy }], listed);
  assert.deepEqual(changed[1].picture_parts, sleepy);
  assert.deepEqual(remById([], pax.id, { [pax.id]: pax }), { ...pax, removed: true });
  const view = pendingRems({ rems: listed }, [
    { rem: pax.id, change: { picture_parts: { ...sleepy, fur: "amber" } } },
  ]);
  assert.equal(view.rems[1].picture, "amber");
  const recoloured = pendingRems(view, [{ rem: pax.id, change: { picture: "rose" } }]);
  assert.deepEqual(recoloured.rems[1].picture_parts, { ...sleepy, fur: "rose" });
  assert.equal(view.rems[1].picture_parts.fur, "amber");
  assert.equal(listed[1].picture_parts.fur, "teal");
});

test("a pending work model change clears only the previous resolved model", () => {
  const rem = { id: "pax", config: { provider: "codex" }, work_model: "gpt-5.5" };
  const pending = config => pendingRems({ rems: [rem] }, [{ rem: "pax", change: { config } }]).rems[0];
  assert.equal(pending({ ...rem.config, model: "gpt-5.4" }).work_model, undefined);
  assert.equal(pending({ provider: "cursor" }).work_model, undefined);
  assert.equal(pending({ ...rem.config, chat_provider: "cursor" }).work_model, "gpt-5.5");
  assert.equal(rem.work_model, "gpt-5.5");
});
