import test from "node:test";
import assert from "node:assert/strict";
import { reconcileDesktopThread, mergeDeviceMessages } from "./deviceWorkspaceSync.js";

test("phone replay updates deltas in place, orders thoughts before the existing reply and preserves desktop edits", () => {
  const user = { id: "request", role: "user", body: "Edited on desktop" };
  const reply = { id: "reply-request", role: "assistant", body: "Answer" };
  const later = { id: "later", role: "user", body: "Next question" };
  const thought = { id: "thought", role: "assistant", kind: "thought", body: "Checking", deviceRequestId: "request", deviceSequence: 1, groupId: "group" };
  const imported = [ { ...user, body: "Original phone text", origin: "phone" }, thought,
    { ...reply, kind: "final", deviceRequestId: "request", deviceSequence: 2 } ];
  const first = mergeDeviceMessages([user, reply, later], imported);
  assert.deepEqual(first.map(m => m.id), ["request", "thought", "reply-request", "later"]);
  assert.equal(first[0].body, "Edited on desktop");
  assert.equal(first[0].origin, "phone");
  const updated = mergeDeviceMessages(first, [{ ...thought, body: "Checking the result" }]);
  assert.equal(updated[1].body, "Checking the result");
  assert.equal(updated.length, 4);
  assert.deepEqual(mergeDeviceMessages(updated, [{ ...thought, body: "Checking the result" }]), updated);
});

test("phone model selection preserves desktop thread identity, resources and history ownership", () => {
  const local = { id: "same-thread", provider: "codex", model: "a", projectRoot: "/project", resources: { skills: ["one"] } };
  const remote = { metadata: { ...local, model: "b" }, base_metadata: local, context_modified: true };
  assert.deepEqual(reconcileDesktopThread(local, remote), { ...local, model: "b" });
  assert.equal(reconcileDesktopThread({ ...local, model: "new-desktop-choice" }, remote).model, "new-desktop-choice");
  assert.deepEqual(reconcileDesktopThread(null, remote), remote.metadata);
});

test("phone resource toggles apply unless desktop changed resources first", () => {
  const local = { id: "same", model: "a", resources: { shell: true, browser: false } };
  const remote = { metadata: { ...local, resources: { shell: true, browser: true } }, base_metadata: local, context_modified: true };
  assert.deepEqual(reconcileDesktopThread(local, remote).resources, { shell: true, browser: true });
  const edited = { ...local, resources: { shell: false, browser: false } };
  assert.deepEqual(reconcileDesktopThread(edited, remote).resources, edited.resources);
});

test("a stale mirror cannot undo desktop configuration", () => {
  const local = { id: "same", model: "new", resources: { mcp: ["local"] } };
  assert.equal(reconcileDesktopThread(local, { metadata: { model: "old" }, context_modified: false }), local);
});

test("renderer imports model changes, phone threads and replies without duplicates", async () => {
  const { startDeviceWorkspaceSync } = await import("./deviceWorkspaceSync.js");
  const previousWindow = globalThis.window, previousFetch = globalThis.fetch;
  const base = { id: "desktop", title: "Project", provider: "codex", model: "a", projectRoot: "/project" };
  const created = { ...base, id: "phone-created", title: "From phone" };
  const data = new Map([["gofer-flow-chat-threads", JSON.stringify([{ id: "desktop" }])], ["gofer-flow-chat-thread-meta:desktop", JSON.stringify(base)]]);
  const histories = new Map([["desktop", [{ id: "old", role: "user", body: "Desktop question" }]]]);
  const repository = { all: async id => histories.get(id) || [], save: async (id, messages) => histories.set(id, messages) };
  const storage = { getItem: key => data.get(key), setItem: (key, value) => data.set(key, value) };
  const host = new EventTarget();
  Object.assign(host, { localStorage: storage, goferDesktop: { workspace: { pathGrantForApi: () => "local-project-grant" } } });
  globalThis.window = host;
  const submitted = [];
  globalThis.fetch = async (_url, options = {}) => {
    if (!options.body) return { ok: true, json: async () => ({ workspace_peers: ["paired"] }) };
    const body = JSON.parse(options.body);
    submitted.push(body);
    if (body.action === "workspace_poll") return { ok: true, json: async () => ({ threads: [
      { thread_id: "wire", revision: 2, base_metadata: base, context_modified: true, metadata: { ...base, model: "b" }, messages: [...histories.get("desktop"), { id: "reply", role: "assistant", body: "Phone reply" }] },
      { thread_id: "wire-new", revision: 1, mobile_created: true, metadata: created, messages: [] },
    ] }) };
    return { ok: true, json: async () => ({ revision: body.revision, metadata: body.metadata, messages: body.messages }) };
  };
  let stop;
  try {
    await new Promise((resolve, reject) => {
      host.addEventListener("gofer:device-sync-status", event => event.detail ? reject(new Error(event.detail)) : resolve(), { once: true });
      stop = startDeviceWorkspaceSync({ storage, repository, interval: 60000 });
    });
    assert.equal(JSON.parse(data.get("gofer-flow-chat-thread-meta:desktop")).model, "b");
    assert.equal(JSON.parse(data.get("gofer-flow-chat-thread-meta:phone-created")).title, "From phone");
    assert.deepEqual(histories.get("desktop").map(m => m.id), ["old", "reply"]);
    assert.ok(submitted.some(body => body.action === "workspace_exchange" && body.metadata.id === "phone-created"));
    assert.ok(submitted.filter(body => body.action === "workspace_exchange").every(body => body.grantId === "local-project-grant"));
  } finally {
    stop?.(); globalThis.window = previousWindow; globalThis.fetch = previousFetch;
  }
});

test("a phone poll adds its threads to the thread list in one write, leaving out one deleted meanwhile", async () => {
  const { startDeviceWorkspaceSync } = await import("./deviceWorkspaceSync.js");
  const previousWindow = globalThis.window, previousFetch = globalThis.fetch;
  const thread = (id, updatedAt) => ({ id, title: `Thread ${id}`, provider: "codex", model: "a", projectRoot: "/project", updatedAt });
  const data = new Map([["gofer-flow-chat-threads", JSON.stringify([{ id: "desktop", updatedAt: "2026-01-01" }])],
    ["gofer-flow-chat-thread-meta:desktop", JSON.stringify(thread("desktop", "2026-01-01"))]]);
  let indexWrites = 0, writesBeforeExchange = null;
  const storage = {
    getItem: key => data.get(key) ?? null,
    setItem: (key, value) => { if (key === "gofer-flow-chat-threads") indexWrites += 1; data.set(key, value); },
    removeItem: key => data.delete(key),
  };
  const repository = { all: async () => [], save: async () => {} };
  const host = new EventTarget();
  Object.assign(host, { localStorage: storage, goferDesktop: { workspace: { pathGrantForApi: () => "grant" } } });
  globalThis.window = host;
  globalThis.fetch = async (_url, options = {}) => {
    if (!options.body) return { ok: true, json: async () => ({ workspace_peers: ["paired"] }) };
    const body = JSON.parse(options.body);
    if (body.action === "workspace_poll") return { ok: true, json: async () => ({ threads: [
      ...["a", "b", "c"].map((id, n) => ({ thread_id: `wire-${id}`, revision: 1, mobile_created: true, metadata: thread(id, `2026-02-0${n + 1}`), messages: [] })),
      { thread_id: "wire-gone", revision: 1, mobile_created: true, delete_requested: true, metadata: thread("gone", "2026-03-01"), messages: [] },
    ] }) };
    if (body.action === "workspace_exchange") writesBeforeExchange ??= indexWrites;
    return { ok: true, json: async () => ({ revision: body.revision, metadata: body.metadata, messages: body.messages }) };
  };
  let stop;
  try {
    await new Promise((resolve, reject) => {
      host.addEventListener("gofer:device-sync-status", event => event.detail ? reject(new Error(event.detail)) : resolve(), { once: true });
      stop = startDeviceWorkspaceSync({ storage, repository, interval: 60000,
        deleteThread: async id => { data.delete(`gofer-flow-chat-thread-meta:${id}`); } });
    });
    assert.equal(writesBeforeExchange, 1, "the poll writes the thread list once");
    const index = JSON.parse(data.get("gofer-flow-chat-threads"));
    assert.deepEqual(index.map(entry => entry.id), ["c", "b", "a", "desktop"], "newest first, without the deleted thread");
  } finally { stop?.(); globalThis.window = previousWindow; globalThis.fetch = previousFetch; }
});

test("phone scope and effort changes preserve resources and respect concurrent desktop edits", () => {
  const base = { id: "thread", provider: "codex", model: "m", effort: "high", projectRoot: "/notes", projectName: "Notes", scopeMode: "project", resources: { shell: true } };
  const remote = { context_modified: true, base_metadata: base, metadata: { ...base, effort: "low", scopeMode: "global", projectRoot: "", projectName: "Global" } };
  const result = reconcileDesktopThread(base, remote);
  assert.equal(result.effort, "low");
  assert.equal(result.scopeMode, "global");
  assert.equal(result.id, base.id);
  assert.deepEqual(result.resources, base.resources);
  const edited = { ...base, projectRoot: "/code" };
  assert.deepEqual(reconcileDesktopThread(edited, remote), edited);
});

test("attachment metadata repairs an already imported phone message without undoing desktop text edits", () => {
  const local = { id: "phone-request", role: "user", body: "Edited desktop text" };
  const attachment = { id: "file-1", name: "README.md", size: 42, mime: "text/markdown" };
  const remote = { ...local, body: "Original text", origin: "phone", attachments: [attachment] };
  const merged = mergeDeviceMessages([local], [remote]);
  assert.equal(merged[0].body, local.body);
  assert.deepEqual(merged[0].attachments, [attachment]);
  assert.deepEqual(mergeDeviceMessages(merged, [remote]), merged);
});

test("phone organization and automatic names preserve concurrent desktop edits", () => {
  const base = { id: "thread", title: "New thread", pinned: false, archived: false, updatedAt: "2026-09-21T10:00:00Z", projectRoot: "/notes" };
  const remote = { base_metadata: base, metadata: { ...base, title: "Fix the mobile thread list", pinned: true, updatedAt: "2026-09-21T11:00:00Z" }, organization_modified: true, title_modified: true };
  assert.deepEqual(reconcileDesktopThread(base, remote), remote.metadata);
  const local = { ...base, title: "Named on desktop", archived: true };
  assert.deepEqual(reconcileDesktopThread(local, remote), local);
});

test("a read on the phone reaches desktop without undoing desktop placement, and a desktop read wins", () => {
  const base = { id: "thread", title: "Work", pinned: false, archived: false, unread: true, updatedAt: "2026-11-01T10:00:00Z" };
  const remote = { base_metadata: base, metadata: { ...base, unread: false, readAt: "2026-11-01T11:00:00Z" }, organization_modified: true };
  assert.deepEqual(reconcileDesktopThread(base, remote), remote.metadata, "The phone's read is applied");
  const pinned = { ...base, pinned: true };
  assert.deepEqual(reconcileDesktopThread(pinned, remote), { ...pinned, unread: false, readAt: "2026-11-01T11:00:00Z" }, "A desktop pin made meanwhile stays");
  const readHere = { ...base, unread: false, readAt: "2026-11-01T10:30:00Z" };
  assert.deepEqual(reconcileDesktopThread(readHere, { ...remote, metadata: { ...base, unread: true } }), readHere, "A stale phone state can't make it unread again");
  const archived = { base_metadata: base, metadata: { ...base, archived: true, unread: false, readAt: "2026-11-01T12:00:00Z" }, organization_modified: true };
  const result = reconcileDesktopThread(base, archived);
  assert.deepEqual([result.archived, result.unread], [true, false], "Archiving on the phone marks the thread read here");
});

test("renderer only acknowledges phone deletion after local archive and deletion succeed", async () => {
  const { startDeviceWorkspaceSync } = await import("./deviceWorkspaceSync.js");
  const previousWindow = globalThis.window, previousFetch = globalThis.fetch;
  const meta = { id: "delete-me", title: "A shared thread", provider: "codex", model: "a", projectRoot: "/project" };
  const data = new Map([["gofer-flow-chat-threads", JSON.stringify([{ id: meta.id }])], [`gofer-flow-chat-thread-meta:${meta.id}`, JSON.stringify(meta)]]);
  const storage = { getItem: key => data.get(key) ?? null, setItem: (key, value) => data.set(key, value) };
  const repository = { all: async () => [], save: async () => {} };
  const host = new EventTarget();
  Object.assign(host, { localStorage: storage, goferDesktop: { workspace: { pathGrantForApi: () => "grant" } } });
  globalThis.window = host;
  const actions = [];
  globalThis.fetch = async (_url, options = {}) => {
    if (!options.body) return { ok: true, json: async () => ({ workspace_peers: ["paired"] }) };
    const body = JSON.parse(options.body); actions.push(body.action);
    return { ok: true, json: async () => body.action === "workspace_poll" ? { threads: [{ thread_id: "wire", revision: 2, metadata: meta, messages: [], delete_requested: true }] } : {} };
  };
  let stop;
  try {
    const failed = new Promise(resolve => host.addEventListener("gofer:device-sync-status", e => resolve(e.detail), { once: true }));
    stop = startDeviceWorkspaceSync({ storage, repository, interval: 60000, deleteThread: async () => { throw new Error("Archive unavailable"); } });
    assert.equal(await failed, "Archive unavailable");
    assert.ok(!actions.includes("workspace_remove"));
    assert.ok(data.has(`gofer-flow-chat-thread-meta:${meta.id}`));
    stop();
    const deleted = new Promise(resolve => host.addEventListener("gofer:device-thread-deleted", e => resolve(e.detail), { once: true }));
    stop = startDeviceWorkspaceSync({ storage, repository, interval: 60000, deleteThread: async id => {
      assert.equal(id, meta.id); actions.push("archive-and-delete"); data.delete(`gofer-flow-chat-thread-meta:${id}`); data.set("gofer-flow-chat-threads", "[]");
    } });
    assert.deepEqual(await deleted, { id: meta.id });
    assert.ok(actions.indexOf("archive-and-delete") < actions.indexOf("workspace_remove"));
  } finally { stop?.(); globalThis.window = previousWindow; globalThis.fetch = previousFetch; }
});

test("Delete permanently on the phone asks the desktop to purge the archive copy; plain delete does not", async () => {
  const { startDeviceWorkspaceSync } = await import("./deviceWorkspaceSync.js");
  const previousWindow = globalThis.window, previousFetch = globalThis.fetch;
  const repository = { all: async () => [], save: async () => {} };
  try {
    for (const purge of [true, false]) {
      const meta = { id: `phone-${purge}`, title: "Shared", provider: "codex", model: "a", projectRoot: "/project" };
      const data = new Map([["gofer-flow-chat-threads", JSON.stringify([{ id: meta.id }])], [`gofer-flow-chat-thread-meta:${meta.id}`, JSON.stringify(meta)]]);
      const storage = { getItem: key => data.get(key) ?? null, setItem: (key, value) => data.set(key, value) };
      const host = new EventTarget();
      Object.assign(host, { localStorage: storage, goferDesktop: { workspace: { pathGrantForApi: () => "grant" } } });
      globalThis.window = host;
      globalThis.fetch = async (_url, options = {}) => {
        if (!options.body) return { ok: true, json: async () => ({ workspace_peers: ["paired"] }) };
        const body = JSON.parse(options.body);
        return { ok: true, json: async () => body.action === "workspace_poll" ? { threads: [{ thread_id: "wire", revision: 2, metadata: meta, messages: [], delete_requested: true, ...(purge ? { purge_requested: true } : {}) }] } : {} };
      };
      const calls = [];
      const deleted = new Promise(resolve => host.addEventListener("gofer:device-thread-deleted", resolve, { once: true }));
      const stop = startDeviceWorkspaceSync({ storage, repository, interval: 60000, deleteThread: async (id, options) => {
        calls.push([id, options]); data.delete(`gofer-flow-chat-thread-meta:${id}`); data.set("gofer-flow-chat-threads", "[]");
      } });
      await deleted;
      stop();
      assert.deepEqual(calls, [[meta.id, { purge }]]);
    }
  } finally { globalThis.window = previousWindow; globalThis.fetch = previousFetch; }
});

test("phone sync bumps only new user messages and completion, not thoughts or replay", async () => {
  const { startDeviceWorkspaceSync } = await import("./deviceWorkspaceSync.js");
  const previousWindow = globalThis.window, previousFetch = globalThis.fetch;
  const oldTime = "2026-09-23T10:00:00Z";
  const base = { id: "thread", title: "Work", updatedAt: oldTime, projectRoot: "/project" };
  const data = new Map([["gofer-flow-chat-threads", JSON.stringify([base])], ["gofer-flow-chat-thread-meta:thread", JSON.stringify(base)]]);
  const storage = { getItem: key => data.get(key), setItem: (key, value) => data.set(key, value) };
  let history = [], poll = 0;
  const repository = { all: async () => history, save: async (_id, messages) => { history = messages; } };
  const host = new EventTarget();
  Object.assign(host, { localStorage: storage, goferDesktop: { workspace: { pathGrantForApi: () => "grant" } } });
  globalThis.window = host;
  const states = [
    { running: true, messages: [{ id: "thought", role: "assistant", kind: "thought", body: "Checking", deviceRequestId: "request", deviceSequence: 1 }] },
    { running: true, messages: [{ id: "thought", role: "assistant", kind: "thought", body: "Still checking", deviceRequestId: "request", deviceSequence: 1 }] },
    { running: false, messages: [{ id: "reply", role: "assistant", kind: "final", body: "Done" }] },
    { running: false, messages: [{ id: "reply", role: "assistant", kind: "final", body: "Done" }] },
    { running: true, messages: [{ id: "new-user", role: "user", body: "Continue", origin: "phone" }] },
  ];
  globalThis.fetch = async (_url, options = {}) => {
    if (!options.body) return { ok: true, json: async () => ({ workspace_peers: ["paired"] }) };
    const body = JSON.parse(options.body);
    if (body.action === "workspace_poll") {
      const state = states[poll++];
      return { ok: true, json: async () => ({ threads: [{ metadata: base, thread_id: "wire", revision: poll, ...state }] }) };
    }
    return { ok: true, json: async () => ({ metadata: body.metadata, messages: body.messages, revision: body.revision }) };
  };
  const timestamps = [];
  let stop;
  try {
    await new Promise((resolve, reject) => {
      host.addEventListener("gofer:device-sync-status", event => {
        if (event.detail) { stop?.(); reject(new Error(event.detail)); return; }
        timestamps.push(JSON.parse(data.get("gofer-flow-chat-thread-meta:thread")).updatedAt);
        if (poll === states.length) { stop?.(); resolve(); }
      });
      stop = startDeviceWorkspaceSync({ storage, repository, interval: 5 });
    });
    assert.equal(timestamps[0], oldTime);
    assert.equal(timestamps[1], oldTime);
    assert.notEqual(timestamps[2], oldTime);
    assert.equal(timestamps[3], timestamps[2]);
    assert.ok(timestamps[4] > timestamps[3]);
  } finally { stop?.(); globalThis.window = previousWindow; globalThis.fetch = previousFetch; }
});

test("a turn from the phone brings an archived desktop thread back and reports its finish", async () => {
  const { startDeviceWorkspaceSync } = await import("./deviceWorkspaceSync.js");
  const previousWindow = globalThis.window, previousFetch = globalThis.fetch;
  const base = { id: "thread", title: "Work", updatedAt: "2026-09-23T10:00:00Z", projectRoot: "", archived: true };
  const data = new Map([["gofer-flow-chat-threads", JSON.stringify([{ ...base, scopeIndexed: true }])], ["gofer-flow-chat-thread-meta:thread", JSON.stringify(base)]]);
  const storage = { getItem: key => data.get(key), setItem: (key, value) => data.set(key, value) };
  let history = [], poll = 0;
  const repository = { all: async () => history, save: async (_id, messages) => { history = messages; } };
  const host = new EventTarget();
  Object.assign(host, { localStorage: storage, goferDesktop: { workspace: { pathGrantForApi: () => "grant" } } });
  globalThis.window = host;
  const states = [
    { running: false, messages: [] },
    { running: true, messages: [{ id: "ask", role: "user", body: "Continue", origin: "phone" }] },
    { running: false, messages: [{ id: "ask", role: "user", body: "Continue", origin: "phone" }, { id: "reply", role: "assistant", kind: "final", body: "Done" }] },
  ];
  const groups = [], synced = [];
  globalThis.fetch = async (_url, options = {}) => {
    if (!options.body) return { ok: true, json: async () => ({ workspace_peers: ["paired"] }) };
    const body = JSON.parse(options.body);
    if (body.action === "workspace_poll") {
      const state = states[poll++];
      return { ok: true, json: async () => ({ threads: [{ metadata: base, thread_id: "wire", revision: poll, ...state }] }) };
    }
    groups[poll - 1] = body.metadata.mobileGroup;
    return { ok: true, json: async () => ({ metadata: body.metadata, messages: body.messages, revision: body.revision }) };
  };
  host.addEventListener("gofer:device-thread-sync", event => synced.push(event.detail));
  const archived = [];
  let stop;
  try {
    await new Promise((resolve, reject) => {
      host.addEventListener("gofer:device-sync-status", event => {
        if (event.detail) { stop?.(); reject(new Error(event.detail)); return; }
        archived.push(JSON.parse(data.get("gofer-flow-chat-thread-meta:thread")).archived);
        if (poll === states.length) { stop?.(); resolve(); }
      });
      stop = startDeviceWorkspaceSync({ storage, repository, interval: 5 });
    });
    assert.deepEqual(archived, [true, false, false], "Only new activity unarchives the thread");
    assert.deepEqual(groups, ["archived", "active", "active"], "The phone sees the thread leave its archive");
    assert.equal(synced.at(-1).completed, true, "The window marks the finish unread unless the thread is open");
  } finally { stop?.(); globalThis.window = previousWindow; globalThis.fetch = previousFetch; }
});

test("reading or archiving a thread on the phone marks it read on the desktop and tells the window", async () => {
  const { startDeviceWorkspaceSync } = await import("./deviceWorkspaceSync.js");
  const previousWindow = globalThis.window, previousFetch = globalThis.fetch;
  const base = { id: "thread", title: "Work", updatedAt: "2026-11-01T10:00:00Z", projectRoot: "", unread: true, archived: false, pinned: true };
  const data = new Map([["gofer-flow-chat-threads", JSON.stringify([{ ...base, scopeIndexed: true }])], ["gofer-flow-chat-thread-meta:thread", JSON.stringify(base)]]);
  const storage = { getItem: key => data.get(key), setItem: (key, value) => data.set(key, value) };
  const repository = { all: async () => [], save: async () => {} };
  const host = new EventTarget();
  Object.assign(host, { localStorage: storage, goferDesktop: { workspace: { pathGrantForApi: () => "grant" } } });
  globalThis.window = host;
  const read = { ...base, unread: false, readAt: "2026-11-01T11:00:00Z" };
  const archived = { ...read, archived: true, pinned: false, mobileGroup: "archived", updatedAt: "2026-11-01T12:00:00Z" };
  const states = [read, archived];
  let poll = 0;
  const sent = [], synced = [];
  globalThis.fetch = async (_url, options = {}) => {
    if (!options.body) return { ok: true, json: async () => ({ workspace_peers: ["paired"] }) };
    const body = JSON.parse(options.body);
    if (body.action === "workspace_poll") {
      const metadata = states[poll++];
      return { ok: true, json: async () => ({ threads: [{ metadata, base_metadata: poll === 1 ? base : read, organization_modified: true, thread_id: "wire", revision: poll, running: false, messages: [] }] }) };
    }
    sent.push(body.metadata);
    return { ok: true, json: async () => ({ metadata: body.metadata, messages: [], revision: body.revision }) };
  };
  host.addEventListener("gofer:device-thread-sync", event => synced.push(event.detail.metadata));
  const stored = [];
  let stop;
  try {
    await new Promise((resolve, reject) => {
      host.addEventListener("gofer:device-sync-status", event => {
        if (event.detail) { stop?.(); reject(new Error(event.detail)); return; }
        stored.push(JSON.parse(data.get("gofer-flow-chat-thread-meta:thread")));
        if (poll === states.length) { stop?.(); resolve(); }
      });
      stop = startDeviceWorkspaceSync({ storage, repository, interval: 5 });
    });
    assert.deepEqual([stored[0].unread, stored[0].readAt, stored[0].pinned], [false, read.readAt, true], "Reading on the phone keeps the desktop pin");
    assert.equal(synced[0].unread, false, "The window hears about the read so it can clear its own marker");
    assert.deepEqual([stored[1].archived, stored[1].unread], [true, false]);
    assert.equal(sent.at(-1).mobileGroup, "archived");
  } finally { stop?.(); globalThis.window = previousWindow; globalThis.fetch = previousFetch; }
});

test("phones see display settings only and their changes go through normal settings", async () => {
  const { applyPhoneSettings, phoneSettings, startDeviceWorkspaceSync } = await import("./deviceWorkspaceSync.js");
  const settings = { appearance: { theme: "light" }, assistant: { provider: "codex", resources: { mcpServers: [{ command: "/bin/tool" }] } },
    browser: { remConfirm: "signed-in" }, memory: { reportFormat: "md", secondBrainRoot: "/private" } };
  const shared = phoneSettings(settings);
  assert.equal(shared.assistant.resources, undefined);
  // Of the browser section, phones see and change only which engine runs web tabs.
  assert.deepEqual(shared.browser, { engine: undefined });
  assert.deepEqual(phoneSettings({ browser: { engine: "firefox", remConfirm: "never", remSites: ["a"] } }).browser, { engine: "firefox" });
  assert.deepEqual(shared.memory, { reportFormat: "md" });
  const changed = applyPhoneSettings(settings, [{ id: "a", values: { "appearance.theme": "dark", "browser.remConfirm": "never", "assistant.provider.x": 1 } }]);
  assert.equal(changed.appearance.theme, "dark");
  assert.equal(changed.browser.remConfirm, "signed-in");
  // Settings > Rem > <provider> account: one value per provider, from the phone too.
  const accounts = applyPhoneSettings({ assistant: { providerAccounts: { claude_code: "work" } } },
    [{ id: "c", values: { "assistant.providerAccounts.codex": "auto", "assistant.providerAccounts.Bad-Id": "x", "assistant.providerAccounts.a.b": "x" } }]);
  assert.deepEqual(accounts.assistant.providerAccounts, { claude_code: "work", codex: "auto" });
  const engine = applyPhoneSettings(settings, [{ id: "b", values: { "browser.engine": "firefox", "browser.remSites": [] } }]);
  assert.deepEqual(engine.browser, { remConfirm: "signed-in", engine: "firefox" });
  assert.equal(settings.appearance.theme, "light");

  const previousWindow = globalThis.window, previousFetch = globalThis.fetch;
  const host = new EventTarget();
  const storage = { getItem: () => null, setItem: () => {} };
  Object.assign(host, { localStorage: storage, goferDesktop: { workspace: { pathGrantForApi: () => "" } } });
  globalThis.window = host;
  const exchanges = [];
  const applied = [];
  globalThis.fetch = async (_url, options = {}) => {
    if (!options.body) return { ok: true, json: async () => ({ workspace_peers: [], desktop_control_peers: ["phone"] }) };
    const body = JSON.parse(options.body);
    exchanges.push(body);
    return { ok: true, json: async () => ({ changes: exchanges.length === 1 ? [{ id: "change", values: { "appearance.theme": "dark" } }] : [] }) };
  };
  let stop;
  try {
    for (let tick = 0; tick < 2; tick += 1) await new Promise((resolve, reject) => {
      host.addEventListener("gofer:device-sync-status", event => event.detail ? reject(new Error(event.detail)) : resolve(), { once: true });
      if (!stop) stop = startDeviceWorkspaceSync({ storage, repository: { all: async () => [] }, interval: 1,
        getContext: () => ({ settings, updateSettings: changes => applied.push(...changes) }) });
    });
    assert.deepEqual(applied.map(change => change.id), ["change"]);
    assert.deepEqual(exchanges[0].applied, []);
    assert.deepEqual(exchanges[1].applied, ["change"]);
    assert.equal(exchanges[0].settings.assistant.resources, undefined);
  } finally {
    stop?.(); globalThis.window = previousWindow; globalThis.fetch = previousFetch;
  }
});

test("phone sync leaves a Rem home task thread's running state to Rem home", async () => {
  const { startDeviceWorkspaceSync } = await import("./deviceWorkspaceSync.js");
  const previousWindow = globalThis.window, previousFetch = globalThis.fetch;
  const task = { id: "task", title: "Task", updatedAt: "2026-10-28T10:00:00Z", projectRoot: "/project", managedRunId: "run", managedRole: "execute" };
  const chat = { id: "chat", title: "Chat", updatedAt: "2026-10-28T10:00:00Z", projectRoot: "/project" };
  const data = new Map([["gofer-flow-chat-threads", JSON.stringify([task, chat])],
    ["gofer-flow-chat-thread-meta:task", JSON.stringify(task)], ["gofer-flow-chat-thread-meta:chat", JSON.stringify(chat)]]);
  const storage = { getItem: key => data.get(key), setItem: (key, value) => data.set(key, value) };
  const repository = { all: async () => [], save: async () => {} };
  const host = new EventTarget();
  Object.assign(host, { localStorage: storage, goferDesktop: { workspace: { pathGrantForApi: () => "grant" } } });
  globalThis.window = host;
  globalThis.fetch = async (_url, options = {}) => {
    if (!options.body) return { ok: true, json: async () => ({ workspace_peers: ["paired"] }) };
    const body = JSON.parse(options.body);
    if (body.action === "workspace_poll") return { ok: true, json: async () => ({ threads: [] }) };
    return { ok: true, json: async () => ({ metadata: body.metadata, messages: [], revision: 1, running: false, active_turn: null }) };
  };
  const synced = new Map();
  host.addEventListener("gofer:device-thread-sync", event => synced.set(event.detail.metadata.id, event.detail));
  let stop;
  try {
    await new Promise((resolve, reject) => {
      host.addEventListener("gofer:device-sync-status", event => {
        stop?.();
        if (event.detail) reject(new Error(event.detail)); else resolve();
      });
      stop = startDeviceWorkspaceSync({ storage, repository, interval: 5 });
    });
    assert.equal(synced.get("chat").running, false);
    assert.ok(!synced.has("task") || synced.get("task").running === undefined);
  } finally { stop?.(); globalThis.window = previousWindow; globalThis.fetch = previousFetch; }
});

test("a running Rem task thread past the Read limit reaches the phone as active, not archived", async () => {
  const { startDeviceWorkspaceSync } = await import("./deviceWorkspaceSync.js");
  const previousWindow = globalThis.window, previousFetch = globalThis.fetch;
  // Eight threads read together, like a bulk "mark read". The task thread sorts last.
  const readAt = "2026-11-02T00:37:31Z";
  const reads = Array.from({ length: 7 }, (_, index) => ({ id: `read-${index}`, title: `Read ${index}`, updatedAt: "2026-11-02T00:30:00Z", readAt, projectRoot: "/project" }));
  const task = { id: "voice", title: "Voice assistant", updatedAt: "2026-11-01T20:50:10Z", readAt, projectRoot: "/project", managedRunId: "run", managedRole: "execute" };
  const threads = [...reads, task];
  const data = new Map([["gofer-flow-chat-threads", JSON.stringify(threads)], ...threads.map(thread => [`gofer-flow-chat-thread-meta:${thread.id}`, JSON.stringify(thread)])]);
  const storage = { getItem: key => data.get(key), setItem: (key, value) => data.set(key, value) };
  const repository = { all: async () => [], save: async () => {} };
  const host = new EventTarget();
  Object.assign(host, { localStorage: storage, goferDesktop: { workspace: { pathGrantForApi: () => "grant" } } });
  globalThis.window = host;
  const groups = [];
  globalThis.fetch = async (_url, options = {}) => {
    if (!options.body) return { ok: true, json: async () => ({ workspace_peers: ["paired"] }) };
    const body = JSON.parse(options.body);
    if (body.action === "workspace_poll") return { ok: true, json: async () => ({ threads: [] }) };
    if (body.metadata.id === "voice") groups.push(body.metadata.mobileGroup);
    return { ok: true, json: async () => ({ metadata: body.metadata, messages: [], revision: 1, running: false, active_turn: null }) };
  };
  const synced = () => new Promise((resolve, reject) => host.addEventListener("gofer:device-sync-status", event => event.detail ? reject(new Error(event.detail)) : resolve(), { once: true }));
  let stop;
  try {
    let done = synced();
    stop = startDeviceWorkspaceSync({ storage, repository, interval: 5 });
    await done;
    assert.deepEqual(groups, ["archived"], "An idle thread past the Read limit is archived");
    // Rem home reports the task thread running, as remHomeStore does on each poll.
    host.dispatchEvent(new CustomEvent("gofer:device-thread-sync", { detail: { metadata: task, messages: [], running: true } }));
    done = synced();
    await done;
    assert.deepEqual(groups, ["archived", "active"], "The phone puts it under Running instead of the archive");
    host.dispatchEvent(new CustomEvent("gofer:device-thread-sync", { detail: { metadata: task, messages: [], running: false } }));
    done = synced();
    await done;
    assert.deepEqual(groups, ["archived", "active", "archived"]);
  } finally { stop?.(); globalThis.window = previousWindow; globalThis.fetch = previousFetch; }
});

test("a running Rem task thread reaches the phone at most every 30 seconds, and its finish at once", async () => {
  const { startDeviceWorkspaceSync, RUNNING_TASK_RESEND_MS } = await import("./deviceWorkspaceSync.js");
  const previousWindow = globalThis.window, previousFetch = globalThis.fetch;
  const meta = updatedAt => ({ id: "task", title: "Worker", managedRunId: "run", projectRoot: "/project", updatedAt });
  const data = new Map([["gofer-flow-chat-threads", JSON.stringify([{ id: "task" }])], ["gofer-flow-chat-thread-meta:task", JSON.stringify(meta("t0"))]]);
  const histories = new Map([["task", [{ id: "m0", role: "assistant", body: "Started" }]]]);
  const repository = { all: async id => histories.get(id) || [], save: async (id, messages) => histories.set(id, messages) };
  const storage = { getItem: key => data.get(key), setItem: (key, value) => data.set(key, value) };
  const host = new EventTarget();
  Object.assign(host, { localStorage: storage, goferDesktop: { workspace: { pathGrantForApi: () => "grant" } } });
  globalThis.window = host;
  const exchanges = [];
  globalThis.fetch = async (_url, options = {}) => {
    if (!options.body) return { ok: true, json: async () => ({ workspace_peers: ["phone"] }) };
    const body = JSON.parse(options.body);
    if (body.action === "workspace_exchange") exchanges.push(body.metadata.updatedAt);
    if (body.action === "workspace_poll") return { ok: true, json: async () => ({ threads: [] }) };
    return { ok: true, json: async () => ({ thread_id: "wire", revision: (body.revision || 0) + 1, metadata: body.metadata, messages: body.messages }) };
  };
  let clock = 0;
  let stop;
  const tick = () => new Promise((resolve, reject) => host.addEventListener("gofer:device-sync-status", event => event.detail ? reject(new Error(event.detail)) : resolve(), { once: true }));
  // Each tick, the worker has written more and the thread's metadata moved on.
  const progress = (updatedAt, running = true) => {
    data.set("gofer-flow-chat-thread-meta:task", JSON.stringify(meta(updatedAt)));
    histories.set("task", [...histories.get("task"), { id: `m-${updatedAt}`, role: "assistant", body: updatedAt }]);
    host.dispatchEvent(new CustomEvent("gofer:device-thread-sync", { detail: { metadata: meta(updatedAt), running } }));
  };
  try {
    const first = tick();
    stop = startDeviceWorkspaceSync({ storage, repository, interval: 5, now: () => clock });
    host.dispatchEvent(new CustomEvent("gofer:device-thread-sync", { detail: { metadata: meta("t0"), running: true } }));
    await first;
    assert.deepEqual(exchanges, ["t0"], "The thread is shared once at the start");
    progress("t1");
    clock += 5_000;
    await tick();
    progress("t2");
    clock += 20_000;
    await tick();
    assert.deepEqual(exchanges, ["t0"], "Changes while it runs wait for the next refresh");
    progress("t3");
    clock += RUNNING_TASK_RESEND_MS;
    await tick();
    assert.deepEqual(exchanges, ["t0", "t3"], "After 30 seconds the latest state goes");
    progress("t4", false);
    clock += 1_000;
    await tick();
    assert.deepEqual(exchanges, ["t0", "t3", "t4"], "The finished run goes at once");
  } finally {
    stop?.(); globalThis.window = previousWindow; globalThis.fetch = previousFetch;
  }
});

test("phone sync failures reach the status and the log once, and routine 4xx answers stay quiet", async (t) => {
  const { startDeviceWorkspaceSync } = await import("./deviceWorkspaceSync.js");
  const previousWindow = globalThis.window, previousFetch = globalThis.fetch;
  const storage = { getItem: () => null, setItem: () => {} };
  const host = new EventTarget();
  Object.assign(host, { localStorage: storage, goferDesktop: { workspace: { pathGrantForApi: () => "grant" } } });
  globalThis.window = host;
  const answers = [500, 500, 500, 403, 200];
  globalThis.fetch = async () => {
    const status = answers.length > 1 ? answers.shift() : answers[0];
    return status === 200 ? { ok: true, status, json: async () => ({ workspace_peers: [] }) } : { ok: false, status, json: async () => ({}) };
  };
  const warnings = [];
  t.mock.method(console, "warn", (message) => warnings.push(String(message)));
  const statuses = [];
  let stop;
  try {
    await new Promise((resolve) => {
      host.addEventListener("gofer:device-sync-status", (event) => { statuses.push(event.detail); if (statuses.length === 5) resolve(); });
      stop = startDeviceWorkspaceSync({ storage, repository: { all: async () => [], save: async () => {} }, interval: 1 });
    });
    assert.deepEqual(statuses, [
      "Desktop device status unavailable (HTTP 500)",
      "Desktop device status unavailable (HTTP 500)",
      "Desktop device status unavailable (HTTP 500)",
      "Desktop device status unavailable (HTTP 403)",
      "",
    ], "every failed poll shows its status, and recovery clears it");
    assert.deepEqual(warnings, ["Phone thread sync: Desktop device status unavailable (HTTP 500)"]);
  } finally { stop?.(); globalThis.window = previousWindow; globalThis.fetch = previousFetch; }
});

test("a thread the desktop refuses is skipped, retried rarely, and doesn't stop the rest", async (t) => {
  const { startDeviceWorkspaceSync, REFUSED_THREAD_RETRY_MS } = await import("./deviceWorkspaceSync.js");
  const previousWindow = globalThis.window, previousFetch = globalThis.fetch;
  const ids = ["newest", "big", "older"];
  const data = new Map([["gofer-flow-chat-threads", JSON.stringify(ids.map(id => ({ id })))],
    ...ids.map(id => [`gofer-flow-chat-thread-meta:${id}`, JSON.stringify({ id, title: id, projectRoot: "/project", updatedAt: "t0" })])]);
  const repository = { all: async id => [{ id: `${id}-1`, role: "user", body: id }], save: async () => {} };
  const storage = { getItem: key => data.get(key), setItem: (key, value) => data.set(key, value) };
  const host = new EventTarget();
  Object.assign(host, { localStorage: storage, goferDesktop: { workspace: { pathGrantForApi: () => "grant" } } });
  globalThis.window = host;
  const full = "Device action failed. Check identity, expiry and the unlocked OS credential store.";
  let refusing = true;
  const exchanges = [];
  let settingsExchanges = 0;
  globalThis.fetch = async (_url, options = {}) => {
    if (!options.body) return { ok: true, json: async () => ({ workspace_peers: ["phone"], desktop_control_peers: ["phone"] }) };
    const body = JSON.parse(options.body);
    if (body.action === "workspace_poll") return { ok: true, json: async () => ({ threads: [] }) };
    if (body.action === "settings_exchange") { settingsExchanges += 1; return { ok: true, json: async () => ({ changes: [] }) }; }
    exchanges.push(body.metadata.id);
    if (body.metadata.id === "big" && refusing) {
      return { ok: false, status: 400, json: async () => ({ error: full, code: "invalid_desktop_thread" }) };
    }
    return { ok: true, json: async () => ({ thread_id: `wire-${body.metadata.id}`, revision: (body.revision || 0) + 1, metadata: body.metadata, messages: body.messages }) };
  };
  const warnings = [];
  t.mock.method(console, "warn", message => warnings.push(String(message)));
  let clock = 0;
  let stop;
  const tick = () => new Promise(resolve => host.addEventListener("gofer:device-sync-status", event => resolve(event.detail), { once: true }));
  try {
    const first = tick();
    stop = startDeviceWorkspaceSync({ storage, repository, interval: 5, getContext: () => ({ settings: { theme: "dark" } }), now: () => clock });
    assert.equal(await first, `${full} 1 thread isn't up to date on the phone.`);
    assert.deepEqual(exchanges, ["newest", "big", "older"], "Threads after the refused one still sync");
    assert.equal(settingsExchanges, 1, "Phone settings changes still go through");
    clock += 5_000;
    assert.equal(await tick(), `${full} 1 thread isn't up to date on the phone.`);
    assert.deepEqual(exchanges, ["newest", "big", "older"], "An unchanged refused thread isn't resent every few seconds");
    refusing = false;
    clock += REFUSED_THREAD_RETRY_MS;
    assert.equal(await tick(), "", "Once the desktop takes it, the retry succeeds and the status clears");
    assert.deepEqual(exchanges, ["newest", "big", "older", "big"]);
    assert.equal(settingsExchanges, 3);
    assert.deepEqual(warnings, [`Phone thread sync: ${full} 1 thread isn't up to date on the phone.`], "The log gets the problem once");
  } finally { stop?.(); globalThis.window = previousWindow; globalThis.fetch = previousFetch; }
});

test("a thread too long for the phone isn't sent, is named in Settings › Devices, and goes once it changes", async (t) => {
  const { startDeviceWorkspaceSync, REFUSED_THREAD_RETRY_MS, THREAD_MAX_BYTES, THREAD_MAX_MESSAGES, tooLongNote } = await import("./deviceWorkspaceSync.js");
  const previousWindow = globalThis.window, previousFetch = globalThis.fetch;
  const titles = { small: "Small talk", big: "Big log dump", many: "Many messages" };
  const meta = (id, updatedAt) => JSON.stringify({ id, title: titles[id], projectRoot: "/project", updatedAt });
  const data = new Map([["gofer-flow-chat-threads", JSON.stringify(Object.keys(titles).map(id => ({ id })))],
    ...Object.keys(titles).map(id => [`gofer-flow-chat-thread-meta:${id}`, meta(id, "t0")])]);
  // Python's json.dumps of [{"id": "big-1", "role": "user", "body": ""}] is 45 bytes, so
  // this is one byte past 8 MB as the backend counts it.
  const histories = new Map([
    ["small", [{ id: "small-1", role: "user", body: "Hello" }]],
    ["big", [{ id: "big-1", role: "user", body: "x".repeat(THREAD_MAX_BYTES - 45 + 1) }]],
    ["many", Array.from({ length: THREAD_MAX_MESSAGES + 1 }, (_, index) => ({ id: `many-${index}`, role: "user", body: "hi" }))],
  ]);
  const repository = { all: async id => histories.get(id) || [], save: async () => {} };
  const storage = { getItem: key => data.get(key), setItem: (key, value) => data.set(key, value) };
  const host = new EventTarget();
  Object.assign(host, { localStorage: storage, goferDesktop: { workspace: { pathGrantForApi: () => "grant" } } });
  globalThis.window = host;
  const exchanges = [];
  globalThis.fetch = async (_url, options = {}) => {
    if (!options.body) return { ok: true, json: async () => ({ workspace_peers: ["phone"] }) };
    const body = JSON.parse(options.body);
    if (body.action === "workspace_poll") return { ok: true, json: async () => ({ threads: [] }) };
    exchanges.push(body.metadata.id);
    return { ok: true, json: async () => ({ thread_id: `wire-${body.metadata.id}`, revision: (body.revision || 0) + 1, metadata: body.metadata, messages: [] }) };
  };
  const warnings = [];
  t.mock.method(console, "warn", message => warnings.push(String(message)));
  let note = "";
  host.addEventListener("gofer:device-thread-too-long", event => { note = event.detail; });
  let clock = 0;
  let stop;
  const tick = () => new Promise(resolve => host.addEventListener("gofer:device-sync-status", event => resolve(event.detail), { once: true }));
  try {
    const first = tick();
    stop = startDeviceWorkspaceSync({ storage, repository, interval: 5, now: () => clock });
    const status = await first;
    assert.deepEqual(exchanges.splice(0), ["small"], "Neither long thread is sent; the small one still syncs");
    assert.equal(status, "", "Threads too long for the phone aren't counted as out of date");
    assert.ok(!status.includes("Check identity"));
    assert.equal(note, "“Big log dump” and “Many messages” are too long to share with the phone (8 MB or 10,000 messages per thread). They stay on this computer; other threads keep syncing.");

    // Unchanged, they aren't tried again, even after the usual retry pause.
    clock += REFUSED_THREAD_RETRY_MS * 3;
    assert.equal(await tick(), "");
    assert.deepEqual(exchanges.splice(0), []);

    // Once a thread changes and fits again, it goes, and the note names only the other.
    histories.set("big", [{ id: "big-1", role: "user", body: "x".repeat(THREAD_MAX_BYTES - 45) }]);
    data.set("gofer-flow-chat-thread-meta:big", meta("big", "t1"));
    clock += 5_000;
    assert.equal(await tick(), "");
    assert.deepEqual(exchanges.splice(0), ["big"], "Exactly 8 MB still fits, as on the backend");
    assert.equal(note, tooLongNote(["Many messages"]));
    assert.equal(note, "“Many messages” is too long to share with the phone (8 MB or 10,000 messages per thread). It stays on this computer; other threads keep syncing.");
    assert.deepEqual(warnings, [], "A thread too long for the phone isn't logged as a problem");
  } finally { stop?.(); globalThis.window = previousWindow; globalThis.fetch = previousFetch; }
});

test("a thread's size is counted as the backend's json.dumps counts it", async () => {
  const { threadTooLong, THREAD_MAX_BYTES } = await import("./deviceWorkspaceSync.js");
  // Python writes é as é (6 bytes, not 2 in UTF-8) and puts a space after
  // every comma and colon, so this compact 4 MB is over 8 MB on the backend.
  const accented = [{ id: "m", role: "user", body: "é".repeat(THREAD_MAX_BYTES / 6) }];
  assert.ok(new TextEncoder().encode(JSON.stringify(accented)).length < THREAD_MAX_BYTES / 2);
  assert.equal(threadTooLong(accented), true);
  assert.equal(threadTooLong([{ id: "m", role: "user", body: "x".repeat(THREAD_MAX_BYTES - 41) }]), false);
  assert.equal(threadTooLong([{ id: "m", role: "user", body: "x".repeat(THREAD_MAX_BYTES - 40) }]), true);
  // json.dumps([{"id": "m", "role": "user", "body": "é\n\"😀\x7f\x01"}]) is 75 bytes.
  const mixed = [{ id: "m", role: "user", body: "é\n\"😀\x7f\x01" }];
  assert.equal(threadTooLong([{ ...mixed[0], body: mixed[0].body + "x".repeat(THREAD_MAX_BYTES - 75) }]), false);
  assert.equal(threadTooLong([{ ...mixed[0], body: mixed[0].body + "x".repeat(THREAD_MAX_BYTES - 74) }]), true);
});

test("a full phone makes room with older threads, and this window's copy of a thread it took out stays as it was", async (t) => {
  const { startDeviceWorkspaceSync, phoneRoomNote } = await import("./deviceWorkspaceSync.js");
  const previousWindow = globalThis.window, previousFetch = globalThis.fetch;
  const data = new Map();
  const messages = new Map();
  // A new message moves a thread's updatedAt, which is what tells the sync it changed.
  const add = (id, updatedAt) => {
    data.set(`gofer-flow-chat-thread-meta:${id}`, JSON.stringify({ id, title: id, projectRoot: "/project", updatedAt }));
    if (!messages.has(id)) messages.set(id, [{ id: `${id}-1`, role: "user", body: id }]);
  };
  const order = ids => data.set("gofer-flow-chat-threads", JSON.stringify(ids.map(id => ({ id }))));
  add("a", "t1"); add("b", "t2"); add("c", "t3");
  order(["c", "b", "a"]);
  const saved = [];
  const repository = { all: async id => messages.get(id) || [], save: async id => saved.push(id) };
  const storage = { getItem: key => data.get(key), setItem: (key, value) => data.set(key, value) };
  const host = new EventTarget();
  Object.assign(host, { localStorage: storage, goferDesktop: { workspace: { pathGrantForApi: () => "grant" } } });
  globalThis.window = host;
  const fullMessage = "The phone's 64 MB of desktop thread history is full of newer threads, so this one stays on this computer.";
  // The phone holds three threads. Like the desktop backend, it takes out the oldest
  // thread below the one sent, and refuses a thread older than all it keeps.
  const phone = new Map();
  const exchanges = [];
  const removals = [];
  let refusals = 0;
  globalThis.fetch = async (_url, options = {}) => {
    if (!options.body) return { ok: true, json: async () => ({ workspace_peers: ["phone"] }) };
    const body = JSON.parse(options.body);
    if (body.action === "workspace_poll") return { ok: true, json: async () => ({ threads: [] }) };
    if (body.action === "workspace_remove") { removals.push(body.thread_id); return { ok: true, json: async () => ({ removed: true }) }; }
    const id = body.metadata.id;
    exchanges.push(id);
    const rank = `${body.metadata.mobileGroup === "archived" ? 0 : 1}${body.metadata.updatedAt}`;
    const removed = [];
    if (!phone.has(id) && phone.size >= 3) {
      const [oldest] = [...phone].sort(([, x], [, y]) => x.localeCompare(y))[0];
      if (phone.get(oldest) >= rank) {
        refusals += 1;
        return { ok: false, status: 400, json: async () => ({ error: fullMessage, code: "workspace_history_quota" }) };
      }
      phone.delete(oldest);
      removed.push(oldest);
    }
    phone.set(id, rank);
    return { ok: true, json: async () => ({ thread_id: `wire-${id}`, revision: (body.revision || 0) + 1, metadata: body.metadata, messages: body.messages,
      ...(removed.length ? { removed_threads: removed } : {}) }) };
  };
  const warnings = [];
  t.mock.method(console, "warn", message => warnings.push(String(message)));
  let note = "";
  host.addEventListener("gofer:device-phone-room", event => { note = event.detail; });
  let clock = 0;
  const stops = [];
  const tick = () => new Promise(resolve => host.addEventListener("gofer:device-sync-status", event => resolve(event.detail), { once: true }));
  const start = () => stops.push(startDeviceWorkspaceSync({ storage, repository, interval: 5, now: () => clock }));
  try {
    let next = tick();
    start();
    assert.equal(await next, "");
    assert.deepEqual(exchanges.splice(0), ["c", "b", "a"]);
    assert.equal(note, "");

    // A new thread reaches the full phone at once; the oldest thread makes room.
    const before = { meta: data.get("gofer-flow-chat-thread-meta:a"), messages: JSON.stringify(messages.get("a")) };
    add("new", "t4");
    order(["new", "c", "b", "a"]);
    clock += 5_000;
    assert.equal(await tick(), "", "Making room isn't a problem");
    // Forgotten as sent, the older thread is offered once more later in the round and refused.
    assert.deepEqual(exchanges.splice(0), ["new", "a"]);
    assert.equal(refusals, 1);
    assert.deepEqual([...phone.keys()].sort(), ["b", "c", "new"]);
    assert.equal(note, "The phone keeps your newest threads. 1 older thread is on this computer only.");
    // This window's own copy of the thread the phone let go of stays as it was.
    assert.equal(data.get("gofer-flow-chat-thread-meta:a"), before.meta);
    assert.equal(JSON.stringify(messages.get("a")), before.messages);
    assert.deepEqual(removals, [], "Nothing asks the desktop to delete it");
    assert.deepEqual(saved, []);

    // Then it waits until it changes.
    for (let round = 0; round < 3; round += 1) { clock += 5_000; assert.equal(await tick(), ""); }
    assert.deepEqual(exchanges.splice(0), [], "An unchanged older thread isn't offered every few seconds");
    assert.equal(refusals, 1);
    assert.equal(note, phoneRoomNote(1));

    // A restart forgets what was sent; the older thread is refused once more, not every thread.
    stops.shift()();
    next = tick();
    start();
    assert.equal(await next, "");
    assert.deepEqual(exchanges.splice(0), ["new", "c", "b", "a"]);
    assert.equal(refusals, 2);

    // A newer thread still gets in right after a refusal, instead of waiting for the pause.
    add("fresh", "t5");
    order(["fresh", "new", "c", "b", "a"]);
    clock += 5_000;
    assert.equal(await tick(), "");
    assert.deepEqual(exchanges.splice(0), ["fresh", "b"], "The thread it took out is refused once, as before");
    assert.equal(refusals, 3);
    assert.equal(note, "The phone keeps your newest threads. 2 older threads are on this computer only.");

    // Once it is used again, the thread the phone let go of goes back, without being revoked.
    messages.get("a").push({ id: "a-2", role: "user", body: "back again" });
    add("a", "t6");
    clock += 5_000;
    assert.equal(await tick(), "");
    assert.deepEqual(exchanges.splice(0), ["a"]);
    assert.ok(phone.has("a"));
    assert.equal(note, phoneRoomNote(2), "The next oldest thread made room for it");
    assert.deepEqual(warnings, [], "Threads kept on this computer aren't logged as a problem");
  } finally { for (const stop of stops) stop(); globalThis.window = previousWindow; globalThis.fetch = previousFetch; }
});

test("browser tabs reach the phone and a page it sends opens once in a background tab", async () => {
  const { startDeviceWorkspaceSync } = await import("./deviceWorkspaceSync.js");
  const previousWindow = globalThis.window, previousFetch = globalThis.fetch;
  const data = new Map([["gofer-flow-chat-threads", "[]"]]);
  const storage = { getItem: key => data.get(key), setItem: (key, value) => data.set(key, value) };
  const host = new EventTarget();
  Object.assign(host, { localStorage: storage, goferDesktop: { workspace: { pathGrantForApi: () => "grant" } } });
  globalThis.window = host;
  const exchanges = [];
  const page = { id: "request-1", url: "https://example.com/a" };
  globalThis.fetch = async (_url, options = {}) => {
    if (!options.body) return { ok: true, json: async () => ({ workspace_peers: [], desktop_control_peers: ["phone"] }) };
    const body = JSON.parse(options.body);
    if (body.action === "browser_exchange") {
      exchanges.push(body);
      // The page is offered until the window acknowledges it.
      return { ok: true, json: async () => ({ opens: body.opened.includes(page.id) ? [] : [page] }) };
    }
    return { ok: true, json: async () => ({}) };
  };
  const opened = [];
  const tabs = [{ id: "browser:1", title: "Docs", url: "https://example.com/docs", owner: "you", active: true }];
  const browser = { searchUrl: "https://duckduckgo.com/?q={query}", engine: "firefox", tabs: () => tabs, open: url => opened.push(url) };
  const tick = () => new Promise(resolve => host.addEventListener("gofer:device-sync-status", () => resolve(), { once: true }));
  let stop;
  try {
    const first = tick();
    stop = startDeviceWorkspaceSync({ storage, repository: { all: async () => [], save: async () => {} }, interval: 5, getContext: () => ({ browser }) });
    await first;
    assert.deepEqual(exchanges[0].tabs, tabs);
    assert.equal(exchanges[0].search_url, "https://duckduckgo.com/?q={query}");
    assert.equal(exchanges[0].engine, "firefox");
    assert.deepEqual(opened, ["https://example.com/a"]);
    await tick();
    assert.deepEqual(exchanges[1].opened, ["request-1"], "The next exchange acknowledges the page");
    await tick();
    assert.deepEqual(opened, ["https://example.com/a"], "A page opens once");
  } finally { stop?.(); globalThis.window = previousWindow; globalThis.fetch = previousFetch; }
});

test("a phone edit cuts the desktop copy at replace_from, saves, archives and tells the window", async () => {
  const { startDeviceWorkspaceSync } = await import("./deviceWorkspaceSync.js");
  const previousWindow = globalThis.window, previousFetch = globalThis.fetch;
  const base = { id: "thread", title: "Tickets", projectRoot: "" };
  const data = new Map([["gofer-flow-chat-threads", JSON.stringify([base])], ["gofer-flow-chat-thread-meta:thread", JSON.stringify(base)]]);
  const storage = { getItem: key => data.get(key), setItem: (key, value) => data.set(key, value) };
  const kept = [{ id: "ask-1", role: "user", body: "List the open tickets" }, { id: "reply-1", role: "assistant", kind: "final", body: "Three.", sources: [{ url: "https://raticode.dev" }] }];
  let history = [...kept, { id: "ask-2", role: "user", body: "Close the oldest" }, { id: "reply-2", role: "assistant", kind: "final", body: "Closed." }];
  const saves = [];
  const repository = { all: async () => history, save: async (_id, messages, previous) => { saves.push(previous.filter(m => !messages.includes(m)).map(m => m.id)); history = messages; } };
  const host = new EventTarget();
  Object.assign(host, { localStorage: storage, goferDesktop: { workspace: { pathGrantForApi: () => "grant" } } });
  globalThis.window = host;
  const edited = { id: "edit-request", role: "user", body: "Close the newest", origin: "phone" };
  const shared = [kept[0], { id: "reply-1", role: "assistant", kind: "final", body: "Three." }, edited];
  const exchanged = [];
  globalThis.fetch = async (_url, options = {}) => {
    if (!options.body) return { ok: true, json: async () => ({ workspace_peers: ["paired"] }) };
    const body = JSON.parse(options.body);
    if (body.action === "workspace_poll") return { ok: true, json: async () => ({ threads: [
      { metadata: base, thread_id: "wire", revision: 4, replace_from: "ask-2", messages: shared, running: true } ] }) };
    exchanged.push(body.messages.map(m => m.id));
    return { ok: true, json: async () => ({ metadata: body.metadata, messages: body.messages, revision: body.revision }) };
  };
  const synced = [], archived = [];
  host.addEventListener("gofer:device-thread-sync", event => synced.push(event.detail));
  let stop;
  try {
    await new Promise((resolve, reject) => {
      host.addEventListener("gofer:device-sync-status", event => event.detail ? reject(new Error(event.detail)) : resolve(), { once: true });
      stop = startDeviceWorkspaceSync({ storage, repository, interval: 60000, archiveThread: async (id, messages) => archived.push([id, (await messages()).map(m => m.id)]) });
    });
    assert.deepEqual(history.map(m => m.id), ["ask-1", "reply-1", "edit-request"]);
    assert.deepEqual(saves[0], ["ask-2", "reply-2"], "The edited message and its reply are removed from storage");
    assert.deepEqual(history[1].sources, kept[1].sources, "Messages before the edit keep their desktop fields");
    assert.deepEqual(archived, [["thread", ["ask-1", "reply-1", "edit-request"]]]);
    assert.equal(synced[0].replaceFrom, "ask-2");
    assert.deepEqual(synced[0].messages.map(m => m.id), ["edit-request"]);
    assert.deepEqual(exchanged[0], ["ask-1", "reply-1", "edit-request"], "The next exchange sends the cut copy");
  } finally { stop?.(); globalThis.window = previousWindow; globalThis.fetch = previousFetch; }
});

test("a fork made on the phone keeps the parent's own messages with Undo off and is archived", async () => {
  const { startDeviceWorkspaceSync } = await import("./deviceWorkspaceSync.js");
  const previousWindow = globalThis.window, previousFetch = globalThis.fetch;
  const parentMeta = { id: "parent", title: "Tickets", projectRoot: "" };
  const data = new Map([["gofer-flow-chat-threads", JSON.stringify([parentMeta])], ["gofer-flow-chat-thread-meta:parent", JSON.stringify(parentMeta)]]);
  const storage = { getItem: key => data.get(key), setItem: (key, value) => data.set(key, value) };
  const reply = { id: "reply-1", role: "assistant", kind: "final", body: "Three.", sources: [{ url: "https://raticode.dev" }], changes: { undoable: true, id: "c1" } };
  const histories = new Map([["parent", [{ id: "ask-1", role: "user", body: "List" }, reply]]]);
  const repository = { all: async id => histories.get(id) || [], save: async (id, messages) => { histories.set(id, messages); } };
  const host = new EventTarget();
  Object.assign(host, { localStorage: storage, goferDesktop: { workspace: { pathGrantForApi: () => "grant" } } });
  globalThis.window = host;
  const forkMeta = { id: "fork", title: "Tickets (fork)", projectRoot: "", forkedFromThreadId: "parent", forkedFromMessageId: "reply-1" };
  globalThis.fetch = async (_url, options = {}) => {
    if (!options.body) return { ok: true, json: async () => ({ workspace_peers: ["paired"] }) };
    const body = JSON.parse(options.body);
    if (body.action === "workspace_poll") return { ok: true, json: async () => ({ threads: [
      { metadata: forkMeta, thread_id: "wire-fork", revision: 1, mobile_created: true, running: false,
        messages: [{ id: "ask-1", role: "user", body: "List" }, { id: "reply-1", role: "assistant", kind: "final", body: "Three.", running: false }] } ] }) };
    return { ok: true, json: async () => ({ metadata: body.metadata, messages: body.messages, revision: body.revision }) };
  };
  const archived = [];
  let stop;
  try {
    await new Promise((resolve, reject) => {
      host.addEventListener("gofer:device-sync-status", event => event.detail ? reject(new Error(event.detail)) : resolve(), { once: true });
      stop = startDeviceWorkspaceSync({ storage, repository, interval: 60000, archiveThread: async id => archived.push(id) });
    });
    const forked = histories.get("fork");
    assert.deepEqual(forked.map(m => m.id), ["ask-1", "reply-1"]);
    assert.deepEqual(forked[1].sources, reply.sources, "The fork keeps the desktop's source cards");
    assert.equal(forked[1].changes.undoable, false, "Changes belong to the original thread");
    assert.equal(reply.changes.undoable, true, "The parent's copy is unchanged");
    assert.equal(JSON.parse(data.get("gofer-flow-chat-thread-meta:fork")).forkedFromMessageId, "reply-1");
    assert.deepEqual(archived, ["fork"]);
  } finally { stop?.(); globalThis.window = previousWindow; globalThis.fetch = previousFetch; }
});
