import assert from "node:assert/strict";
import fs from "node:fs";
import { test } from "node:test";
import { allowanceMode, hasRetryBlocked, retryBlockedHint, allowancePaceLine, autoApproveHint, autoApproveWarning, changeLabel, changePreview, hasAllowanceModes, hasAutoApprove, paceRateWarning, pendingBoard, pendingSelfWork, pendingTickets, selfWorkQuery, saveQueue, selfWorkAccountChange, selfWorkAccountRows, selfWorkToggle } from "./remKanban.js";
import { assigneeChoices, assignTicket, defaultParticipant, participantFor, ticketRem, activityLine, assignmentLine, formatTokens, selfWorkLimitsLine, dailyAllowanceLine, usageSentence, usageShort, autoPullHint, avatarColor, boardOn, boardStep, cappedThreads, canDropOn, canUndoMove, moveNotice, checksLine, columnTickets, duplicateTarget, proposalTickets, entryHeadline, entryTone, filterTickets, initials, modeLabel, ownerFilters, participantOf, remProjectChoices, savedSwitchNote, scopeNote, selfWorkLine, selfWorkWindows, selfWorkStop, stopJudgmentLine, lastStopLine, stopPayload, ticketMoves, visibleEntries, windowDetail, withProject } from "./remKanban.js";

const ticket = (fields = {}) => ({ ticket_id: "t", key: "REM-1", title: "Export", scope: "rem", status: "todo", priority: "medium", proposed: false, running: false, created_at: "2026-11-01", ...fields });

test("a filter by owner keeps Rem's tickets apart from ones of another scope", () => {
  const tickets = [ticket({ ticket_id: "a" }), ticket({ ticket_id: "b", scope: "other" })];
  assert.deepEqual(filterTickets(tickets, { owner: "rem" }).map(t => t.ticket_id), ["a"]);
  assert.deepEqual(filterTickets(tickets, { owner: "all" }).map(t => t.ticket_id), ["a", "b"]);
});

test("cancelled tickets stay hidden until closed tickets are shown", () => {
  const tickets = [ticket({ status: "cancelled" })];
  assert.equal(filterTickets(tickets).length, 0);
  assert.equal(filterTickets(tickets, { closed: true }).length, 1);
});

test("the Proposed view lists open proposals newest first, whatever the filters", () => {
  const board = { tickets: [
    ticket({ ticket_id: "old", proposed: true, created_at: "2026-12-01T10:00:00Z" }),
    ticket({ ticket_id: "new", proposed: true, created_at: "2026-12-03T10:00:00Z", assignee_rem: "cody" }),
    ticket({ ticket_id: "same-b", proposed: true, created_at: "2026-12-02T10:00:00Z" }),
    ticket({ ticket_id: "same-a", proposed: true, created_at: "2026-12-02T10:00:00Z" }),
    ticket({ ticket_id: "declined", proposed: true, status: "cancelled", created_at: "2026-12-04T10:00:00Z" }),
    ticket({ ticket_id: "plain", created_at: "2026-12-05T10:00:00Z" }),
  ] };
  assert.deepEqual(proposalTickets(board).map(t => t.ticket_id), ["new", "same-a", "same-b", "old"]);
  assert.deepEqual(proposalTickets(null), []);
});

test("Might duplicate names a board ticket by id or key, or a bare key, and never a bare id", () => {
  const original = ticket({ ticket_id: "9f1c-original", key: "REM-7", title: "Dark mode" });
  const board = { tickets: [original] };
  assert.deepEqual(duplicateTarget(ticket({ duplicate_of: "9f1c-original" }), board), { key: "REM-7", ticket: original });
  assert.deepEqual(duplicateTarget(ticket({ duplicate_of: "REM-7" }), board), { key: "REM-7", ticket: original });
  assert.deepEqual(duplicateTarget(ticket({ duplicate_of: "REM-40" }), board), { key: "REM-40", ticket: null });
  assert.equal(duplicateTarget(ticket({ duplicate_of: "0b7e2f-gone" }), board), null);
  assert.equal(duplicateTarget(ticket({ duplicate_of: "" }), board), null);
  assert.equal(duplicateTarget(ticket(), board), null);
});

test("search matches the title and key", () => {
  const tickets = [ticket({ title: "Dark mode", key: "ENG-4" }), ticket({ title: "Voice", key: "REM-9" })];
  assert.equal(filterTickets(tickets, { query: "eng-4" })[0].title, "Dark mode");
  assert.equal(filterTickets(tickets, { query: "  voice " })[0].title, "Voice");
});

test("the backlog follows Rem's ranking and puts tickets it left out last", () => {
  const grouped = columnTickets([
    ticket({ ticket_id: "out", status: "backlog", backlog_score: 12, skip_reason: "Already done" }),
    ticket({ ticket_id: "mid", status: "backlog", backlog_score: 5, priority: "critical" }),
    ticket({ ticket_id: "top", status: "backlog", backlog_score: 9, priority: "low" }),
    ticket({ ticket_id: "idea", status: "backlog", proposed: true }),
  ]);
  assert.deepEqual(grouped.backlog.map(t => t.ticket_id), ["idea", "top", "mid", "out"]);
});

test("activity names the work and its project", () => {
  assert.equal(activityLine({ title: "Fix login", project: "App" }), "Fix login · App");
  assert.equal(activityLine({ title: "Research new features for App", project: "App" }), "Research new features for App");
  assert.equal(activityLine({ title: "No folder", project: "" }), "No folder");
});

test("proposals lead the backlog, then the highest priority, then the newest", () => {
  const grouped = columnTickets([
    ticket({ ticket_id: "low", status: "backlog", priority: "low" }),
    ticket({ ticket_id: "proposal", status: "backlog", proposed: true }),
    ticket({ ticket_id: "high", status: "backlog", priority: "high" }),
  ]);
  assert.deepEqual(grouped.backlog.map(t => t.ticket_id), ["proposal", "high", "low"]);
  assert.deepEqual(grouped.done, []);
});

test("cards go only where the backend accepts them", () => {
  assert.equal(canDropOn(ticket(), "backlog"), true);
  assert.equal(canDropOn(ticket(), "todo"), false);
  assert.equal(canDropOn(ticket({ proposed: true, status: "backlog" }), "todo"), false);
  assert.equal(canDropOn(ticket({ running: true }), "backlog"), false);
  assert.equal(canDropOn(ticket({ status: "in_review" }), "in_review"), false);
});

test("owner filters list everyone and Rem", () => {
  assert.deepEqual(ownerFilters(), [["all", "Everyone"], ["rem", "Rem"]]);
});

test("the status line reads what self-work is doing", () => {
  const settings = { idle_minutes: 15, max_threads: 4 };
  assert.equal(selfWorkLine({ settings, state: { mode: "waiting", starts_at: "x", detail: "" } }), "Starts after 15 quiet minutes");
  assert.equal(selfWorkLine({ settings, state: { mode: "working", detail: "2 threads working." } }), "2 threads working.");
  assert.equal(selfWorkLine(null), "");
  assert.equal(modeLabel("working"), "Working");
  assert.equal(modeLabel("nonsense"), "Waiting");
});

test("a cap from Rem's worker limit is reported only when it applies", () => {
  assert.equal(cappedThreads({ state: { thread_limit: 2 }, settings: { max_threads: 4 } }), 2);
  assert.equal(cappedThreads({ state: { thread_limit: 4 }, settings: { max_threads: 4 } }), null);
});

const rem = { participant_id: "rem", kind: "rem", name: "Rem", projects: [], unavailable: [] };
const agent = { participant_id: "agent:lead", kind: "agent", name: "Avery Lane", projects: ["/a", "/b"], unavailable: ["/b"] };

test("people match their tickets, and filtering by one person leaves only theirs", () => {
  const mine = ticket({ ticket_id: "a" });
  const other = ticket({ ticket_id: "c", scope: "other" });
  assert.equal(participantOf(mine, [rem, agent]), rem);
  assert.equal(participantOf(other, [rem, agent]), null);
  assert.deepEqual(filterTickets([mine, other], { participant: rem }).map(t => t.ticket_id), ["a"]);
  assert.deepEqual(filterTickets([mine, other], { participant: agent }).map(t => t.ticket_id), []);
});

test("an avatar has initials and the same color each time", () => {
  assert.equal(initials("Avery Lane"), "AL");
  assert.equal(initials("Rem"), "RE");
  assert.equal(initials("  "), "?");
  assert.equal(avatarColor("agent:lead"), avatarColor("agent:lead"));
});

test("a ticket says why self-work leaves it alone, only while it's waiting", () => {
  assert.match(scopeNote(ticket({ self_work_scope: "unassigned" })), /isn't assigned/);
  assert.match(scopeNote(ticket({ self_work_scope: "no_project" })), /No project/);
  assert.match(scopeNote(ticket({ self_work_scope: "unavailable" })), /available/);
  assert.equal(scopeNote(ticket({ self_work_scope: "assigned" })), "");
  assert.equal(scopeNote(ticket({ self_work_scope: "unassigned", status: "done" })), "");
  assert.equal(scopeNote(ticket({ self_work_scope: "unassigned", proposed: true })), "");
  assert.equal(scopeNote(ticket({ scope: "other", self_work_scope: "unassigned" })), "");
});

test("a person's row counts only projects that can be used", () => {
  assert.match(assignmentLine(rem), /no self-work/);
  assert.equal(assignmentLine(agent), "Can work alone in 1 project");
  assert.match(assignmentLine({ projects: ["/b"], unavailable: ["/b"] }), /aren't available/);
});

test("timeline entries take their color from the column they moved to", () => {
  assert.equal(entryTone({ kind: "status", to: "blocked" }), "bad");
  assert.equal(entryTone({ kind: "status", to: "in_review" }), "review");
  assert.equal(entryTone({ kind: "status", to: "done" }), "done");
  assert.equal(entryTone({ kind: "status", to: "in_progress" }), "run");
  assert.equal(entryTone({ kind: "comment" }), "note");
  assert.equal(entryHeadline({ kind: "status", to: "cancelled", title: "" }), "Moved to Cancelled");
  assert.equal(entryHeadline({ kind: "status", to: "blocked", title: "Blocked: task failed" }), "Blocked: task failed");
  assert.equal(entryHeadline({ kind: "comment", title: "" }), "");
});

test("a long timeline keeps its newest entries and folds the rest", () => {
  const entries = Array.from({ length: 11 }, (_, index) => ({ id: String(index) }));
  const folded = visibleEntries(entries);
  assert.deepEqual(folded.shown.map(e => e.id), ["3", "4", "5", "6", "7", "8", "9", "10"]);
  assert.equal(folded.hidden, 3);
  assert.equal(visibleEntries(entries, true).shown.length, 11);
  assert.equal(visibleEntries(entries.slice(0, 4)).hidden, 0);
});

test("checks are summed up in one line", () => {
  assert.equal(checksLine([]), "");
  assert.equal(checksLine([{ result: "pass" }]), "The check passed");
  assert.equal(checksLine([{ result: "pass" }, { result: "pass" }]), "All 2 checks passed");
  assert.equal(checksLine([{ result: "pass" }, { result: "fail" }, { result: "unknown" }]), "1 of 3 checks passed");
});

test("self-work knows whether the board is on, and older desktops count as on", () => {
  assert.equal(boardOn({ state: { board_enabled: false } }), false);
  assert.equal(boardOn({ state: { board_enabled: true } }), true);
  assert.equal(boardOn({ state: {} }), true);
  assert.equal(boardOn(null), true);
  assert.match(autoPullHint({ state: { board_enabled: false }, settings: { auto_pull_backlog: true } }), /^Needs the Kanban board/);
  assert.match(autoPullHint({ state: {}, settings: { auto_pull_backlog: true } }), /highest-impact backlog/);
  assert.match(autoPullHint({ state: {}, settings: { auto_pull_backlog: false } }), /leaves the backlog alone/);
});

test("Rem's project choices list what it can have and keep what it has", () => {
  const board = {
    participants: [{ kind: "rem", participant_id: "rem", projects: ["/w/gone", "/w/app"], assignable: ["/w/app", "/w/site"], unavailable: ["/w/gone"], revision: 2 }],
    projects: [{ root: "/w/app", name: "app" }, { root: "/w/site", name: "site" }],
  };
  assert.deepEqual(remProjectChoices(board), [
    { root: "/w/app", name: "app", checked: true, assignable: true, unavailable: false },
    { root: "/w/site", name: "site", checked: false, assignable: true, unavailable: false },
    { root: "/w/gone", name: "gone", checked: true, assignable: false, unavailable: true },
  ]);
  assert.deepEqual(remProjectChoices({ participants: [] }), []);
  assert.deepEqual(remProjectChoices(null), []);
  assert.deepEqual(withProject(["/a"], "/b", true), ["/a", "/b"]);
  assert.deepEqual(withProject(["/a", "/b"], "/a", true), ["/a", "/b"]);
  assert.deepEqual(withProject(["/a", "/b"], "/a", false), ["/b"]);
});

test("the open ticket's Move buttons follow the selection bar's rule", () => {
  const buttons = fields => ticketMoves(ticket(fields)).map(move => `${move.column}:${move.label}`);
  assert.deepEqual(buttons({ status: "todo" }), ["in_progress:Start now", "backlog:Backlog", "done:Mark done", "cancelled:Cancel ticket"]);
  assert.deepEqual(buttons({ status: "backlog" }), ["todo:To do", "in_progress:Start now", "done:Mark done", "cancelled:Cancel ticket"]);
  assert.deepEqual(buttons({ status: "done" }), ["todo:To do", "in_progress:Start now", "backlog:Backlog"]);
  assert.deepEqual(buttons({ status: "cancelled" }), ["backlog:Restore to Backlog"]);
  // The sheet shows a paused ticket's one move as Resume, in its own section.
  assert.deepEqual(buttons({ status: "blocked", paused: "priority" }), ["in_progress:Start now"]);
  assert.deepEqual(buttons({ status: "backlog", proposed: true }), []);
  assert.deepEqual(buttons({ status: "in_progress", running: true }), []);
  assert.deepEqual(buttons({ status: "todo", scope: "worker" }), ["in_progress:Start now", "backlog:Backlog"]);
});

test("a paused ticket can only go back to In progress, which resumes it", () => {
  const paused = ticket({ status: "blocked", paused: "priority" });
  assert.equal(canDropOn(paused, "in_progress"), true);
  for (const column of ["todo", "backlog", "done"]) assert.equal(canDropOn(paused, column), false);
  assert.equal(activityLine({ title: "Fix export", project: "app", paused: "priority" }), "Fix export · app · Paused for your work");
  assert.equal(activityLine({ title: "Fix export", project: "app", paused: "user" }), "Fix export · app · Paused");
  assert.equal(activityLine({ title: "Fix export", project: "app", paused: "" }), "Fix export · app");
});

test("timed self-work windows show only when the desktop sends a schedule", () => {
  const settings = { idle_minutes: 15, enabled: true };
  const active = { id: "w1", label: "Until 7:00 PM today (Asia/Irkutsk)", end_label: "7:00 PM Thu 12 Nov (Asia/Irkutsk)", after_label: "then back to off", after_end: "restore" };
  const upcoming = { id: "w2", label: "11:00 PM today to 7:00 AM Fri", end_label: "when 2 running tasks finish", after_label: "" };
  // Older desktops send no schedule and no saved switch: nothing new shows.
  assert.equal(selfWorkWindows({ settings, state: {} }), null);
  assert.equal(savedSwitchNote({ settings, state: {} }), "");
  const view = { settings: { ...settings, saved_enabled: false }, state: { mode: "waiting", starts_at: "x", detail: "" },
    schedule: { timezone: "Asia/Irkutsk", active, upcoming: [upcoming], last_period: { id: "p", ended_at: "2026-11-12T11:00:00Z", summary: "Started 3 tasks, finished 2." } } };
  assert.deepEqual(selfWorkWindows(view), { active, upcoming: [upcoming], last: view.schedule.last_period });
  assert.equal(selfWorkWindows({ schedule: { active: null, upcoming: [], last_period: { summary: "" } } }).last, null);
  assert.equal(windowDetail(active), "Ends 7:00 PM Thu 12 Nov (Asia/Irkutsk), then back to off");
  assert.equal(windowDetail(upcoming), "Ends when 2 running tasks finish");
  // Waiting for quiet minutes inside a window still says when the window ends.
  assert.equal(selfWorkLine(view), "Starts after 15 quiet minutes · ends 7:00 PM Thu 12 Nov (Asia/Irkutsk)");
  // The switch shows the window; a note says what it goes back to.
  assert.equal(savedSwitchNote(view), "On for this window; goes back to off after it.");
  assert.equal(savedSwitchNote({ ...view, schedule: { ...view.schedule, active: { ...active, after_end: "on" } } }), "On for this window; stays on after it.");
  assert.equal(savedSwitchNote({ ...view, settings: { ...settings, saved_enabled: true } }), "");
});

test("ticket usage says unknown when a provider didn't report it", () => {
  assert.equal(usageShort(undefined), "");
  assert.equal(usageShort({ calls: 0, total_tokens: null }), "");
  assert.equal(usageShort({ calls: 3, reported_calls: 3, unknown_calls: 0, total_tokens: 12_400 }), "12.4k tokens");
  assert.equal(usageShort({ calls: 3, reported_calls: 2, unknown_calls: 1, total_tokens: 950 }), "950 tokens + 1 unknown");
  assert.equal(usageShort({ calls: 2, unknown_calls: 2, total_tokens: null }), "Tokens unknown");
  assert.equal(usageSentence({ calls: 0 }), "No model calls yet.");
  assert.equal(usageSentence({ calls: 1, unknown_calls: 1, total_tokens: null }), "Unknown: the provider didn't report usage for its 1 model call.");
  assert.equal(usageSentence({ calls: 2, reported_calls: 2, total_tokens: 1500 }), "1,500 tokens over 2 model calls.");
  assert.match(usageSentence({ calls: 3, reported_calls: 2, unknown_calls: 1, total_tokens: 1500 }), /1 of them was not fully reported/);
  assert.equal(formatTokens(3_200_000), "3.2M");
  assert.equal(formatTokens(2_000), "2k");
});

test("self-work limits read as one line", () => {
  assert.match(selfWorkLimitsLine({ session_token_limit: 0, daily_token_limit: 0, rate_limit_percent: 0 }), /^No limits/);
  assert.equal(
    selfWorkLimitsLine({ session_token_limit: 500_000, daily_token_limit: 2_000_000, rate_limit_percent: 80 }),
    "Stops starting new work past 500k tokens a session or 2M tokens a day or at 80% of a rate limit. Running work finishes normally.",
  );
  assert.equal(selfWorkLimitsLine({ rate_limit_percent: 90 }), "Stops starting new work at 90% of a rate limit. Running work finishes normally.");
  assert.equal(selfWorkLimitsLine({ daily_allowance_percent: 11 }), "Stops starting new work after 11% of a weekly allowance in a day. Running work finishes normally.");
  assert.equal(dailyAllowanceLine({ cap_percent: 11, message: "Used today: about 3% of 11% of work's weekly allowance. Resets at midnight." }), "Used today: about 3% of 11% of work's weekly allowance. Resets at midnight.");
  assert.equal(dailyAllowanceLine(undefined), "");
});

test("allowance use is one choice of Off, Daily cap or Pace to reset", () => {
  // A desktop from before the choice: its daily percent decides.
  assert.equal(hasAllowanceModes({ daily_allowance_percent: 11 }), false);
  assert.equal(allowanceMode({ daily_allowance_percent: 11 }), "daily");
  assert.equal(allowanceMode({ daily_allowance_percent: 0 }), "off");
  assert.equal(hasAllowanceModes({ allowance_mode: "pace" }), true);
  assert.equal(allowanceMode({ allowance_mode: "pace", daily_allowance_percent: 0 }), "pace");
  assert.equal(
    selfWorkLimitsLine({ allowance_mode: "pace", pace_aim_percent: 95 }),
    "Holds new work while ahead of a pace line to 95% by the weekly or 5-hour reset. Running work finishes normally.",
  );
  assert.equal(allowancePaceLine({ message: "Pacing Codex's weekly allowance: 23% used, line 24%. Up to 1 task can start." }), "Pacing Codex's weekly allowance: 23% used, line 24%. Up to 1 task can start.");
  assert.equal(allowancePaceLine(null), "");
  // The rate-limit stop set below the aim would stop self-work first.
  assert.equal(paceRateWarning({ allowance_mode: "pace", pace_aim_percent: 97, rate_limit_percent: 80 }), "Rate limit use stops self-work at 80%, before the pace aim of 97%.");
  assert.equal(paceRateWarning({ allowance_mode: "pace", pace_aim_percent: 97, rate_limit_percent: 0 }), "");
  assert.equal(paceRateWarning({ allowance_mode: "daily", rate_limit_percent: 50 }), "");
});

test("auto-approval explains what it does and is hidden from older desktops", () => {
  assert.equal(hasAutoApprove({ settings: { enabled: true } }), false);
  assert.equal(hasAutoApprove({ settings: { auto_approve_proposals: false } }), true);
  assert.match(autoApproveHint({ state: { board_enabled: false }, settings: { auto_approve_proposals: true } }), /^Needs the Kanban board/);
  assert.match(autoApproveHint({ state: {}, settings: { auto_approve_proposals: false } }), /wait in Backlog for your approval/);
  const on = { state: { auto_approved_session: 13 }, limits: {}, settings: { auto_approve_proposals: true, auto_pull_backlog: false } };
  assert.match(autoApproveHint(on), /until self-work ends \(13 this session\)\. They wait in Backlog until you move them/);
  assert.match(autoApproveHint({ ...on, settings: { ...on.settings, auto_pull_backlog: true } }), /Rem ranks them and works on the best ones/);
  const warning = autoApproveWarning(on).join(" ");
  assert.match(warning, /for as long as self-work runs, without you reading them first/);
  // No per-session cap is promised anywhere.
  assert.doesNotMatch([autoApproveHint(on), warning].join(" "), /up to \d+|a session,|limit/);
  assert.match(warning, /Backlog pulling is off/);
  assert.match(warning, /Ideas already waiting for you stay yours to decide/);
});

test("a card says what its ticket still waits for", async () => {
  const { waitsLine } = await import("./remKanban.js");
  const waits = [
    { ticket_id: "a", key: "REM-1", title: "Polling triggers", status: "todo" },
    { ticket_id: "b", key: "REM-2", title: "Webhooks", status: "done" },
    { ticket_id: "c", key: "REM-3", title: "Editor", status: "cancelled" },
  ];
  assert.equal(waitsLine(ticket({ waits_for: waits })), "Waits for: Polling triggers and 1 more");
  assert.equal(waitsLine(ticket({ waits_for: waits.slice(0, 2) })), "Waits for: Polling triggers");
  assert.equal(waitsLine(ticket({ waits_for: [waits[1]] })), "");
  assert.equal(waitsLine(ticket()), "");
});

test("a card says which decisions its ticket violates", async () => {
  const { violatesLine } = await import("./remKanban.js");
  assert.equal(violatesLine(ticket({ violates_decisions: ["D-4"] })), "Violates D-4");
  assert.equal(violatesLine(ticket({ violates_decisions: ["D-4", "D-7", "D-9", "D-11", "D-12"] })), "Violates D-4, D-7, D-9 +2");
  // An older backend sends no marker.
  assert.equal(violatesLine(ticket({ violates_decisions: [] })), "");
  assert.equal(violatesLine(ticket()), "");
});

test("a card shows the Guardrail tag a retro put on its ticket", async () => {
  const { guardrailTag } = await import("./remKanban.js");
  assert.equal(guardrailTag(ticket({ tags: ["Guardrail"] })), "Guardrail");
  assert.equal(guardrailTag(ticket({ tags: ["Other"] })), "");
  // An older backend sends no tags.
  assert.equal(guardrailTag(ticket()), "");
});

test("a ticket waits only for tickets with the same owner, each once", async () => {
  const { waitChoices, waitsChange, canEditWaits } = await import("./remKanban.js");
  const me = ticket({ ticket_id: "me", key: "REM-1", waits_for: [{ ticket_id: "listed" }], revision: 4 });
  const board = { tickets: [
    me,
    ticket({ ticket_id: "listed", key: "REM-2" }),
    ticket({ ticket_id: "ten", key: "REM-10" }),
    ticket({ ticket_id: "three", key: "REM-3", status: "done" }),
    ticket({ ticket_id: "gone", key: "REM-4", status: "cancelled" }),
    ticket({ ticket_id: "other", key: "ENG-1", scope: "other" }),
  ] };
  assert.deepEqual(waitChoices(board, me).map(t => t.ticket_id), ["three", "ten"]);
  assert.deepEqual(waitsChange(me, ["ten"]), { action: "edit", ticket_id: "me", scope: "rem", expected_revision: 4, waits_for: ["ten"] });
  assert.equal(canEditWaits(me), true);
  assert.equal(canEditWaits(ticket({ running: true })), true);
  assert.equal(canEditWaits(ticket({ scope: "other" })), false);
  assert.equal(canEditWaits(ticket({ status: "done" })), false);
  assert.equal(canEditWaits(ticket({ proposed: true, status: "backlog" })), false);
});

test("a Rem ticket says which self-work objective it advances, or that self-work leaves it", async () => {
  const { objectiveLine } = await import("./remKanban.js");
  const serving = objectiveLine(ticket({ objective: { id: "o1", text: "Improve UI responsiveness" } }));
  assert.equal(serving.off, false);
  assert.equal(serving.short, "Improve UI responsiveness");
  assert.match(serving.detail, /Advances the self-work objective “Improve UI responsiveness”/);
  const left = objectiveLine(ticket({ status: "backlog", objective: null, objective_left: "It doesn't advance an open self-work objective. Unrelated work." }));
  assert.equal(left.off, true);
  assert.equal(left.short, "Not on an objective: self-work leaves it");
  assert.match(left.detail, /Unrelated work/);
  // Nothing to say without open objectives, for finished work, or on tickets of another scope.
  assert.equal(objectiveLine(ticket()), null);
  assert.equal(objectiveLine(ticket({ status: "done", objective: { id: "o1", text: "x" } })), null);
  assert.equal(objectiveLine(ticket({ scope: "other", objective_left: "x" })), null);
});

test("self-work's account rows offer Rem's setting, the default sign-in, choose by usage and each account", () => {
  assert.deepEqual(selfWorkAccountRows(null), []);
  const [row] = selfWorkAccountRows({ accounts: [{ provider: "codex", label: "Codex", choice: "gone", rem_setting: "", accounts: ["work"] }] });
  assert.equal(row.choice, "gone");
  assert.deepEqual(row.options, [["", "Rem’s setting (Default sign-in)"], ["@default", "Default sign-in"], ["auto", "Choose by usage"], ["work", "work"], ["gone", "gone (removed)"]]);
  assert.equal(selfWorkAccountRows({ accounts: [{ provider: "claude_code", rem_setting: "auto", accounts: [] }] })[0].options[0][1], "Rem’s setting (Choose by usage)");
  assert.deepEqual(selfWorkAccountChange("codex", ""), { provider_accounts: { codex: "" } });
});


test("when self-work stops: the condition, the last check and what Save sends", () => {
  // An older desktop sends no stop.
  assert.equal(selfWorkStop({ settings: {} }), null);
  const stop = {
    revision: 4, active: true, condition: "REM-205 to REM-212 are done", no_later_than: "2026-11-21T05:00:00+00:00",
    no_later_than_label: "12:00 AM tomorrow (America/New_York)", label: "Stops when …",
    judgment: { met: false, evidence: "REM-210 is still in review.", at_label: "8:40 PM today (America/New_York)" },
    judging: false, judge_failed: false,
  };
  assert.equal(selfWorkStop({ stop }), stop);
  assert.equal(stopJudgmentLine(stop), "Last check 8:40 PM today (America/New_York): not met. REM-210 is still in review.");
  assert.equal(stopJudgmentLine({ ...stop, judging: true }), "Checking the condition now…");
  assert.equal(stopJudgmentLine({ ...stop, judgment: null, judge_failed: true }), "Not checked yet: Rem checks it after each self-work task finishes. The last check failed; Rem tries again in 10 minutes.");
  assert.equal(stopJudgmentLine({ ...stop, active: false }), "");
  assert.equal(lastStopLine({ condition: "REM-3 is done", stopped_by: "done_when", judgment: { evidence: "REM-3 is done." } }), "Stopped: “REM-3 is done” was met. REM-3 is done.");
  assert.equal(lastStopLine({ condition: "", stopped_by: "no_later_than", no_later_than_label: "12:00 AM today" }), "Stopped at its latest time, 12:00 AM today.");
  assert.equal(lastStopLine({ condition: "REM-3 is done", stopped_by: "" }), "Self-work ended before “REM-3 is done” was met.");
  assert.deepEqual(stopPayload(stop, { condition: " REM-1 is done ", time: "23:30", day: "tomorrow", keepTime: true }),
    { condition: "REM-1 is done", expected_revision: 4, no_later_than: { time: "23:30", day: "tomorrow" } });
  // An empty time keeps the latest time when one is set, and clears it otherwise.
  assert.deepEqual(stopPayload(stop, { condition: "x", time: "", day: "", keepTime: true }), { condition: "x", expected_revision: 4 });
  assert.deepEqual(stopPayload({ revision: 0 }, { condition: "x", time: "", day: "", keepTime: false }), { condition: "x", expected_revision: 0, no_later_than: null });
});

test("the side pane's self-work button starts self-work now and stops it, and offers Start now while it waits", () => {
  assert.equal(selfWorkToggle(null), null);
  assert.equal(selfWorkToggle({ settings: {} }), null, "an older desktop without the switch shows no button");
  const off = { settings: { enabled: false, saved_enabled: false, idle_minutes: 15, revision: 7 }, state: { mode: "off", detail: "Self-work is off." } };
  assert.deepEqual(selfWorkToggle(off), {
    on: false, mode: "off", label: "Start self-work",
    detail: "Rem starts on its objectives now and keeps going until you stop it.",
    change: { start_now: true, expected_revision: 7 },
    startNow: null,
  });
  // Start starts now, as "start self-work now" in chat does, not the switch that waits for
  // quiet minutes; it sends no window, no stop condition and no objectives.
  assert.deepEqual(Object.keys(selfWorkToggle(off).change), ["start_now", "expected_revision"]);
  const next = { ...off, schedule: { active: null, upcoming: [{ id: "w2", label: "11:00 PM today to 7:00 AM Fri" }] } };
  assert.match(selfWorkToggle(next).detail, /Next window: 11:00 PM today to 7:00 AM Fri\.$/);

  const working = { settings: { enabled: true, saved_enabled: true, idle_minutes: 15, revision: 8 }, state: { mode: "working", detail: "Working on 2 tasks." } };
  assert.deepEqual(selfWorkToggle(working), { on: true, mode: "working", label: "Stop self-work", detail: "Working on 2 tasks.", change: { enabled: false, expected_revision: 8 }, startNow: null });
  // A stop condition shows under the button; Stop still sends only the switch.
  const stopping = { ...working, stop: { active: true, label: "Stops when “REM-12 is done”", revision: 2 } };
  assert.equal(selfWorkToggle(stopping).detail, "Working on 2 tasks. Stops when “REM-12 is done”.");
  assert.deepEqual(selfWorkToggle(stopping).change, { enabled: false, expected_revision: 8 });
  // A window turns self-work on while the saved switch is off: the button shows it on.
  const windowed = { settings: { enabled: true, saved_enabled: false, idle_minutes: 15, revision: 9 }, state: { mode: "waiting", starts_at: "x", detail: "" },
    schedule: { active: { id: "w1", label: "Until 7:00 PM today", end_label: "7:00 PM today" }, upcoming: [] } };
  assert.equal(selfWorkToggle(windowed).label, "Stop self-work");
  assert.equal(selfWorkToggle(windowed).detail, "Starts after 15 quiet minutes · ends 7:00 PM today");
  // On but waiting for quiet minutes: Start now skips the wait; once asked, it's gone.
  assert.deepEqual(selfWorkToggle(windowed).startNow, { start_now: true, expected_revision: 9 });
  const asked = { ...windowed, state: { mode: "waiting", starts_at: "", started_now_at: "2026-11-24T18:00:00Z", detail: "Starts work on its next check." } };
  assert.equal(selfWorkToggle(asked).startNow, null);
  assert.equal(selfWorkToggle(asked).detail, "Starts work on its next check.");
  assert.equal(selfWorkToggle({ ...windowed, state: { mode: "paused", detail: "Waiting for Raticode to connect." } }).mode, "paused");
});

test("a move's notice names the ticket and its column", () => {
  const rem = { key: "REM-12", scope: "rem", status: "todo", paused: "" };
  assert.equal(moveNotice(rem, "cancelled"), "REM-12 cancelled.");
  assert.equal(moveNotice(rem, "backlog"), "REM-12 moved to Backlog.");
  assert.equal(moveNotice(rem, "in_progress"), "REM-12 started.");
  assert.equal(moveNotice({ ...rem, paused: "paused" }, "in_progress"), "REM-12 resumed.");
  assert.equal(moveNotice({ ...rem, key: "STU-5", scope: "other" }, "in_progress"), "STU-5 moved to In progress.");
});

// The phone's KanbanTest.kt reads the same table, so both apps offer Undo for the same moves.
const undoCases = JSON.parse(fs.readFileSync(new URL("../../../mobile/android/protocol/probes/kanban-cases/undo-move.json", import.meta.url), "utf8")).cases;

test("Undo is offered only where a move can go back, as the phone's shared table says", () => {
  assert.ok(undoCases.length > 0);
  for (const { scope, status, paused, column, undo, why } of undoCases) {
    const ticket = { key: "REM-12", scope, status, paused };
    assert.equal(canUndoMove(ticket, column), undo, `${scope || "no scope"} ${status}${paused ? " paused" : ""} to ${column}${why ? `: ${why}` : ""}`);
  }
});

test("an edit form only moves onto a newer ticket when that doesn't save over someone else's change", async () => {
  const { draftConflicts, draftConflictNotice, rebaseDraft, ticketDraft, ticketEdit } = await import("./remKanban.js");
  const old = ticket({ revision: 3, title: "Export", description: "Old", done_when: "" });
  const start = ticketDraft(old);
  // The user retitles it; Rem changes the title and the description meanwhile.
  const draft = { ...start, title: "Mine" };
  const newer = ticketDraft(ticket({ revision: 4, title: "Theirs", description: "New", done_when: "" }));
  assert.deepEqual(draftConflicts(start, draft, newer), ["title"]);
  assert.match(draftConflictNotice(["title"]), /^The title changed somewhere else/);
  // Saving stays at the revision the user started from, which the desktop refuses.
  assert.equal(ticketEdit(old, start, draft, 3).expected_revision, 3);
  // A change to a field the user didn't touch, or to the same text, moves the form up.
  assert.deepEqual(draftConflicts(start, { ...start, priority: "high" }, newer), []);
  assert.deepEqual(draftConflicts(start, { ...start, title: "Theirs " }, newer), []);
  assert.deepEqual(rebaseDraft(start, { ...start, priority: "high" }, newer), { ...newer, priority: "high" });
});

test("each Rem is an assignee: owner filter, participant and Assignee menu", () => {
  const rem = { participant_id: "rem", kind: "rem", name: "Rem" };
  const pax = { participant_id: "pax-9f00", kind: "rem", name: "Pax", picture: "teal" };
  const mine = { ticket_id: "a", scope: "rem", status: "todo", title: "A", key: "REM-1", revision: 3 };
  const his = { ticket_id: "b", scope: "rem", status: "todo", title: "B", key: "REM-2", assignee_rem: "pax-9f00", revision: 1 };
  assert.equal(ticketRem(mine), "rem");
  assert.equal(ticketRem(his), "pax-9f00");
  assert.deepEqual(ownerFilters([rem, pax]), [["all", "Everyone"], ["rem", "Rem"], ["pax-9f00", "Pax"]]);
  assert.deepEqual(filterTickets([mine, his], { owner: "pax-9f00" }).map(t => t.ticket_id), ["b"]);
  assert.deepEqual(filterTickets([mine, his], { owner: "rem" }).map(t => t.ticket_id), ["a"]);
  assert.deepEqual(filterTickets([mine, his], { participant: pax }).map(t => t.ticket_id), ["b"]);
  assert.equal(participantOf(his, [rem, pax]), pax);
  assert.equal(participantOf(mine, [rem, pax]), rem);
  assert.equal(defaultParticipant({ participants: [pax, rem] }), rem);
  const menu = assigneeChoices(his, [rem, pax]);
  assert.deepEqual(menu, { options: [["rem", "Rem"], ["pax-9f00", "Pax"]], value: "pax-9f00", locked: false });
  assert.equal(assigneeChoices({ ...mine, running: true }, [rem, pax]).locked, true);
  assert.deepEqual(assignTicket(mine, "pax-9f00"), { action: "assign", ticket_id: "a", scope: "rem", expected_revision: 3, assignee_id: "pax-9f00" });
});

test("a self-work change still saving shows over the last answer, merged where the backend merges", () => {
  const view = {
    settings: { enabled: true, max_threads: 2, revision: 3, project_effort: { "/a": 60, "/b": 40 }, provider_accounts: { codex: "work" } },
    accounts: [{ provider: "claude_code", choice: "" }, { provider: "codex", choice: "work" }],
  };
  assert.equal(pendingSelfWork(view, []), view, "nothing pending keeps the same view");
  const shown = pendingSelfWork(view, [
    { id: 1, settings: { enabled: false, expected_revision: 3 } },
    { id: 2, settings: { project_effort: { "/a": 70 } } },
    { id: 3, settings: { provider_accounts: { claude_code: "home" } } },
    { id: 4, settings: { auto_approve_proposals: true, confirm_auto_approve: true } },
    { id: 5, project: ["/c", true] },
  ]);
  assert.equal(shown.settings.enabled, false);
  assert.equal(shown.settings.revision, 3, "the revision isn't a setting");
  assert.equal("expected_revision" in shown.settings || "confirm_auto_approve" in shown.settings, false);
  assert.equal(shown.settings.auto_approve_proposals, true);
  assert.deepEqual(shown.settings.project_effort, { "/a": 70, "/b": 40 });
  assert.deepEqual(shown.settings.provider_accounts, { codex: "work", claude_code: "home" });
  assert.deepEqual(shown.accounts.map(row => row.choice), ["home", "work"], "the account menu shows the new choice");
  assert.equal(view.settings.enabled, true, "the answer itself is left as it was");
});

test("Rem's project boxes still saving show ticked or cleared on the board's participants", () => {
  const board = { participants: [{ participant_id: "rem", kind: "rem", projects: ["/a"], revision: 4 }, { participant_id: "pax", kind: "rem", projects: ["/x"] }], projects: [] };
  assert.equal(pendingBoard(board, [{ id: 1, settings: { enabled: true } }]), board);
  const shown = pendingBoard(board, [{ id: 1, project: ["/b", true] }, { id: 2, project: ["/a", false] }]);
  assert.deepEqual(shown.participants[0].projects, ["/b"]);
  assert.deepEqual(shown.participants[1].projects, ["/x"], "other Rems keep theirs");
  assert.equal(pendingBoard(null, [{ id: 1, project: ["/b", true] }]), null);
});

test("queued saves go one at a time and each is built when its turn comes", async () => {
  const queue = saveQueue();
  let revision = 3;
  const sent = [];
  let finishFirst;
  const first = queue(() => { sent.push(revision); return new Promise(resolve => { finishFirst = resolve; }); });
  const second = queue(() => { sent.push(revision); return "second"; });
  await Promise.resolve();
  assert.deepEqual(sent, [3], "the second waits for the first");
  revision = 4;
  finishFirst("first");
  assert.equal(await first, "first");
  assert.equal(await second, "second");
  assert.deepEqual(sent, [3, 4], "the second carries the revision the first left");
  // A failed save doesn't stop the ones after it.
  const failed = queue(() => Promise.reject(new Error("refused")));
  const after = queue(() => "after");
  await assert.rejects(failed, /refused/);
  assert.equal(await after, "after");
});

test("a ticket change shows on its ticket before the desktop answers, newest change last", () => {
  assert.deepEqual(changePreview({ action: "assign", assignee_id: "cody" }), { assignee_rem: "cody", assignee_id: "cody" });
  assert.deepEqual(changePreview({ action: "move", column: "running" }), { status: "in_progress" });
  assert.deepEqual(changePreview({ action: "move", column: "done" }), { status: "done" });
  assert.deepEqual(changePreview({ action: "decline", reason: "No" }), { proposed: false, status: "cancelled" });
  assert.deepEqual(changePreview({ action: "edit", priority: "high", expected_revision: 3 }), { priority: "high" });
  assert.deepEqual(changePreview({ action: "edit", project_dir: "/work/site" }), { project_dir: "/work/site", project: "site" });
  assert.deepEqual(changePreview({ action: "edit", project_dir: null }), { project_dir: null, project: "" });
  // What a ticket waits for needs the desktop's titles and states, so it shows with the answer.
  assert.deepEqual(changePreview({ action: "edit", waits_for: ["t-2"] }), {});
  assert.deepEqual(changePreview({ action: "comment", body: "Hi" }), {});

  const board = { participants: [], tickets: [{ ticket_id: "a", status: "todo", priority: "medium" }, { ticket_id: "b", status: "todo", priority: "low" }] };
  assert.equal(pendingTickets(board, []), board, "nothing saving: the same board");
  const shown = pendingTickets(board, [
    { id: 1, ticket_id: "a", preview: { priority: "high" } },
    { id: 2, ticket_id: "a", preview: { status: "backlog", priority: "critical" } },
  ]);
  assert.deepEqual(shown.tickets[0], { ticket_id: "a", status: "backlog", priority: "critical", saving: true });
  assert.equal(shown.tickets[1], board.tickets[1], "other tickets stay as they were");
  assert.equal(board.tickets[0].priority, "medium", "the answered board isn't changed, so a refused save shows it again");
  assert.equal(pendingTickets(null, [{ id: 1, ticket_id: "a", preview: {} }]), null);
});

test("a refused ticket change is named in words", () => {
  const ticket = { key: "REM-4" };
  const people = [{ participant_id: "cody", name: "Cody" }];
  assert.equal(changeLabel(ticket, { action: "assign", assignee_id: "cody" }, people), "give REM-4 to Cody");
  assert.equal(changeLabel(ticket, { action: "move", column: "backlog" }), "move REM-4 to Backlog");
  assert.equal(changeLabel(ticket, { action: "move", column: "cancelled" }), "cancel REM-4");
  assert.equal(changeLabel(ticket, { action: "move", column: "in_progress" }), "start REM-4");
  assert.equal(changeLabel(ticket, { action: "edit", ticket_id: "t", scope: "rem", expected_revision: 2, priority: "critical" }), "set REM-4's priority to Critical");
  assert.equal(changeLabel(ticket, { action: "edit", project_dir: "/work/site" }), "move REM-4 to site");
  assert.equal(changeLabel(ticket, { action: "edit", project_dir: null }), "take REM-4 off its project");
  assert.equal(changeLabel(ticket, { action: "edit", waits_for: [] }), "change what REM-4 waits for");
  assert.equal(changeLabel(ticket, { action: "approve" }), "approve REM-4");
});

test("several refused changes are named in one message, each reason once", async () => {
  const { refusedNotice } = await import("./remKanban.js");
  assert.equal(refusedNotice([{ label: "cancel REM-4", message: "REM-4 changed meanwhile." }]), "Couldn't cancel REM-4, so it's back as it was. REM-4 changed meanwhile.");
  assert.equal(refusedNotice([{ label: "cancel REM-4", message: "Changed meanwhile." }, { label: "cancel REM-5", message: "Changed meanwhile." }, { label: "cancel REM-6", message: "It's running." }]),
    "Couldn't cancel REM-4, cancel REM-5 and cancel REM-6, so they're back as they were. Changed meanwhile. It's running.");
});

// Several tickets at once, from the board's selection bar or a drag of a selected card.
const backlogA = ticket({ ticket_id: "a", key: "REM-1", status: "backlog" });
const backlogB = ticket({ ticket_id: "b", key: "REM-2", status: "backlog" });
const backlogC = ticket({ ticket_id: "c", key: "REM-3", status: "backlog", priority: "high" });
const running = ticket({ ticket_id: "r", key: "REM-9", status: "in_progress", running: true });
const proposalA = ticket({ ticket_id: "p", key: "REM-7", status: "backlog", proposed: true });
const proposalB = ticket({ ticket_id: "q", key: "REM-8", status: "backlog", proposed: true });
const keys = items => items.map(item => item.ticket.key);

test("a bulk move changes the tickets it can and names the skipped ones with why", async () => {
  const { bulkNotice, bulkPlan } = await import("./remKanban.js");
  const toTodo = { kind: "move", column: "todo" };
  const moved = bulkPlan([backlogA, backlogB, backlogC], toTodo);
  assert.deepEqual(moved.apply.map(item => item.values), [{ action: "move", column: "todo" }, { action: "move", column: "todo" }, { action: "move", column: "todo" }]);
  assert.equal(bulkNotice(toTodo, moved.apply.map(item => item.ticket), moved.skipped), "3 tickets moved to To do.");
  // A running ticket is skipped by Cancel tickets, and the notice names it.
  const cancel = { kind: "move", column: "cancelled" };
  const cancelled = bulkPlan([running, backlogA, backlogB], cancel);
  assert.deepEqual(keys(cancelled.apply), ["REM-1", "REM-2"]);
  assert.deepEqual(cancelled.skipped.map(item => [item.ticket.key, item.reason]), [["REM-9", "running"]]);
  assert.equal(bulkNotice(cancel, cancelled.apply.map(item => item.ticket), cancelled.skipped), "2 tickets cancelled. Skipped REM-9 (running).");
  // Each move skips what its sheet wouldn't offer: a ticket already there, a proposal, a paused
  // ticket (it only resumes), Done for a ticket of another scope, and Cancel for a Done ticket.
  const done = ticket({ ticket_id: "d", key: "REM-4", status: "done" });
  const skips = (list, column) => bulkPlan(list, { kind: "move", column }).skipped.map(item => [item.ticket.key, item.reason]);
  assert.deepEqual(skips([backlogA, proposalA, ticket({ ticket_id: "z", key: "REM-5", paused: "user" })], "backlog"),
    [["REM-1", "already in Backlog"], ["REM-7", "waiting for your approval"], ["REM-5", "paused"]]);
  assert.deepEqual(skips([done], "cancelled"), [["REM-4", "Done"]]);
  assert.deepEqual(skips([ticket({ key: "STU-1", scope: "other" })], "done"), [["STU-1", "To do"]]);
  // A cancelled ticket only goes back to Backlog.
  const gone = ticket({ ticket_id: "g", key: "REM-6", status: "cancelled" });
  assert.deepEqual(keys(bulkPlan([gone], { kind: "move", column: "backlog" }).apply), ["REM-6"]);
  assert.deepEqual(keys(bulkPlan([gone], { kind: "move", column: "todo" }).skipped), ["REM-6"]);
  // One ticket reads as a single move always has; more than four skipped are counted.
  assert.equal(bulkNotice({ kind: "move", column: "backlog" }, [backlogA]), "REM-1 moved to Backlog.");
  assert.equal(bulkNotice({ kind: "move", column: "in_progress" }, [backlogA, backlogB]), "2 tickets started.");
  const many = [1, 2, 3, 4, 5, 6].map(n => ({ ticket: { key: `REM-${n}` }, reason: "running" }));
  assert.equal(bulkNotice(cancel, [backlogA], many), "REM-1 cancelled. Skipped REM-1 (running), REM-2 (running), REM-3 (running), REM-4 (running) and 2 more.");
  assert.equal(bulkNotice(cancel, [], [{ ticket: running, reason: "running" }]), "Nothing changed. Skipped REM-9 (running).");
});

test("approve, decline, priority and assignee apply only where each is allowed", async () => {
  const { bulkNotice, bulkPlan } = await import("./remKanban.js");
  const people = [{ participant_id: "rem", kind: "rem", name: "Rem" }, { participant_id: "cody", kind: "rem", name: "Cody" }];
  const approve = bulkPlan([proposalA, proposalB, backlogA], { kind: "approve" });
  assert.deepEqual(approve.apply.map(item => item.values), [{ action: "approve" }, { action: "approve" }]);
  assert.deepEqual(approve.skipped.map(item => item.reason), ["not a proposal"]);
  assert.equal(bulkNotice({ kind: "approve" }, [proposalA, proposalB]), "2 tickets approved for To do.");
  assert.equal(bulkNotice({ kind: "decline" }, [proposalA]), "REM-7 declined.");
  const high = { kind: "priority", value: "high" };
  const priority = bulkPlan([backlogA, backlogC, running], high);
  assert.deepEqual(priority.apply.map(item => item.values), [{ action: "edit", priority: "high" }]);
  assert.deepEqual(priority.skipped.map(item => [item.ticket.key, item.reason]), [["REM-3", "already High"], ["REM-9", "running"]]);
  assert.equal(bulkNotice(high, [backlogA, backlogB], priority.skipped), "2 tickets set to High priority. Skipped REM-3 (already High) and REM-9 (running).");
  const toCody = { kind: "assign", value: "cody" };
  const assign = bulkPlan([backlogA, ticket({ ticket_id: "e", key: "REM-5", assignee_rem: "cody" }), ticket({ ticket_id: "f", key: "REM-6", status: "in_review" })], toCody, people);
  assert.deepEqual(assign.apply.map(item => item.values), [{ action: "assign", assignee_id: "cody" }]);
  assert.deepEqual(assign.skipped.map(item => item.reason), ["already Cody's", "In review"]);
  assert.equal(bulkNotice(toCody, [backlogA, backlogB], [], people), "2 tickets assigned to Cody.");
});

test("the selection bar offers each move one selected ticket can make, and Approve and Decline only for proposals", async () => {
  const { bulkActions } = await import("./remKanban.js");
  const people = [{ participant_id: "rem", kind: "rem", name: "Rem" }, { participant_id: "cody", kind: "rem", name: "Cody" }];
  const mixed = bulkActions([backlogA, running], people);
  assert.deepEqual(mixed.moves.map(item => item.label), ["To do", "Mark done", "Cancel tickets"]);
  assert.equal(mixed.decide, false);
  assert.equal(mixed.priority, true);
  assert.equal(mixed.assign, true);
  assert.deepEqual(mixed.rems, [["rem", "Rem"], ["cody", "Cody"]]);
  const proposals = bulkActions([proposalA, proposalB], people);
  assert.deepEqual(proposals.moves, []);
  assert.equal(proposals.decide, true);
  // Only cancelled tickets would go to Backlog, so it reads Restore to Backlog.
  const gone = ticket({ ticket_id: "g", key: "REM-6", status: "cancelled" });
  assert.deepEqual(bulkActions([gone]).moves.map(item => item.label), ["Restore to Backlog"]);
  assert.deepEqual(bulkActions([gone, ticket({ ticket_id: "h", status: "todo" })]).moves.map(item => item.label), ["Backlog", "Mark done", "Cancel tickets"]);
  // One Rem: no Assignee. Only running tickets: nothing to do but clear.
  assert.equal(bulkActions([backlogA], people.slice(0, 1)).assign, false);
  assert.deepEqual(bulkActions([running], people), { moves: [], decide: false, rems: [["rem", "Rem"], ["cody", "Cody"]], priority: false, assign: false });
});

test("Undo's notice says where the tickets went back to, and Shift-click takes a run of a column", async () => {
  const { bulkUndoNotice, ticketRange } = await import("./remKanban.js");
  assert.equal(bulkUndoNotice([backlogA]), "REM-1 moved back to Backlog.");
  assert.equal(bulkUndoNotice([backlogA, backlogB, backlogC]), "3 tickets moved back to Backlog.");
  assert.equal(bulkUndoNotice([backlogA, ticket({ status: "todo" })]), "2 tickets moved back.");
  const column = [backlogA, backlogB, backlogC, proposalA];
  assert.deepEqual(ticketRange(column, "b", "p"), ["b", "c", "p"]);
  assert.deepEqual(ticketRange(column, "p", "a"), ["a", "b", "c", "p"]);
  assert.deepEqual(ticketRange(column, "gone", "c"), ["c"]);
});

test("an added Rem's own self-work is read and changed with its id, never as Rem's", () => {
  assert.equal(selfWorkQuery("cody-f70f"), "?only=self_work&rem_id=cody-f70f");
  assert.equal(selfWorkQuery("a b&c"), "?only=self_work&rem_id=a%20b%26c");
  // The default Rem's stay on the plain routes, as older desktops and the phone read them.
  assert.equal(selfWorkQuery("rem"), "?only=self_work");
  assert.equal(selfWorkQuery(""), "?only=self_work");
});

test("a Rem's settings pane finds that Rem's projects on the board, and its toggle names it", () => {
  const board = {
    projects: [{ root: "/w/app", name: "app" }, { root: "/w/bot", name: "bot" }],
    participants: [
      { participant_id: "rem", kind: "rem", projects: ["/w/app"], assignable: ["/w/app", "/w/bot"], unavailable: [], revision: 2 },
      { participant_id: "cody-1a2b", kind: "rem", projects: ["/w/bot"], assignable: ["/w/app", "/w/bot"], unavailable: [], revision: 5 },
    ],
  };
  assert.equal(participantFor(board, "cody-1a2b").revision, 5);
  assert.equal(participantFor(board).revision, 2);
  assert.equal(participantFor(board, "gone"), null);
  assert.deepEqual(remProjectChoices(board, "cody-1a2b").filter(choice => choice.checked).map(choice => choice.name), ["bot"]);
  assert.deepEqual(remProjectChoices(board).filter(choice => choice.checked).map(choice => choice.name), ["app"]);
  // A project box still saving shows on the Rem it was ticked for, not on Rem.
  const shown = pendingBoard(board, [{ project: ["/w/app", true] }], "cody-1a2b");
  assert.deepEqual(participantFor(shown, "cody-1a2b").projects, ["/w/bot", "/w/app"]);
  assert.deepEqual(participantFor(shown, "rem").projects, ["/w/app"]);
  const off = { settings: { enabled: false, revision: 3 }, state: { mode: "off" } };
  assert.match(selfWorkToggle(off, "Cody").detail, /^Cody starts on its objectives now/);
  assert.match(selfWorkToggle(off).detail, /^Rem starts on its objectives now/);
});

test("arrow keys, Home and End move focus between the board's tickets", () => {
  // Backlog a1..a3, an empty To do, In progress b1..b2, Done c1.
  const columns = [["a1", "a2", "a3"], [], ["b1", "b2"], [], [], ["c1"]];
  const heights = { a1: 10, a2: 110, a3: 210, b1: 40, b2: 190, c1: 20 };
  const step = (id, key, ctrl = false) => boardStep(columns, id, key, { ctrl, heightOf: item => heights[item] });
  assert.equal(step("a1", "ArrowDown"), "a2");
  assert.equal(step("a3", "ArrowDown"), "a3", "the column's last ticket stays");
  assert.equal(step("a2", "ArrowUp"), "a1");
  assert.equal(step("a1", "ArrowUp"), "a1");
  // Right skips the empty To do and lands at the nearest height.
  assert.equal(step("a1", "ArrowRight"), "b1");
  assert.equal(step("a3", "ArrowRight"), "b2");
  assert.equal(step("b2", "ArrowLeft"), "a3");
  assert.equal(step("b1", "ArrowRight"), "c1");
  assert.equal(step("c1", "ArrowRight"), "c1", "the last column's ticket stays");
  assert.equal(step("a2", "ArrowLeft"), "a2");
  assert.equal(step("a2", "Home"), "a1");
  assert.equal(step("a1", "End"), "a3");
  assert.equal(step("b2", "Home", true), "a1");
  assert.equal(step("a2", "End", true), "c1");
  assert.equal(step("a2", "ArrowDown", true), "", "Ctrl with an arrow is left to the page");
  assert.equal(step("a2", "Enter"), "");
  assert.equal(step("gone", "ArrowDown"), "");
  // Equal distances go to the upper ticket.
  assert.equal(boardStep([["x"], ["y", "z"]], "x", "ArrowRight", { heightOf: item => ({ x: 50, y: 0, z: 100 })[item] }), "y");
});

test("Retry blocked tasks shows only from a backend that has it, and says what it does", () => {
  assert.equal(hasRetryBlocked({ settings: {} }), false);
  assert.equal(hasRetryBlocked({ settings: { retry_blocked: true } }), true);
  assert.match(retryBlockedHint({ settings: { retry_blocked: true } }, "Ada"), /^Ada picks its own tasks back up when they were blocked in the last 24 hours/);
  assert.match(retryBlockedHint({ settings: { retry_blocked: false } }), /^Off: Rem leaves its blocked tasks as they are/);
});
