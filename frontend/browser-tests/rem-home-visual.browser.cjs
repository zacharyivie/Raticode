/* global __dirname, console, setTimeout, clearTimeout, process */
// Visual and interaction audit of the Rem home (task sidebar + conversation).
// Run through run-rem-home-visual.cjs. Scenes use explicit fixtures; no backend or providers.
require("../electron/tests/background-display.cjs").runInBackgroundDisplay();
const { testViteCacheDir } = require("../electron/tests/test-vite-cache.cjs");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { app, BrowserWindow, protocol } = require("electron");
const { execFileSync } = require("node:child_process");
const { createMediaPreviews } = require("../electron/media-preview.cjs");
// The media scene serves real files through the app's own preview protocol.
protocol.registerSchemesAsPrivileged([{ scheme: "raticode-media", privileges: { standard: true, secure: true, stream: true } }]);
const root = path.resolve(__dirname, "..");
const out = process.env.CAPTURE_DIR || path.join(os.tmpdir(), "raticode-rem-home-visual");
fs.mkdirSync(out, { recursive: true });
app.setPath("userData", fs.mkdtempSync(path.join(os.tmpdir(), "rem-home-capture-")));
app.disableHardwareAcceleration(); app.commandLine.appendSwitch("no-sandbox");
let vite, win;
// Every scene at every width, theme and pane takes about five minutes with software rendering.
const timeout = setTimeout(() => { console.error("Rem home visual checks ran out of time"); app.exit(1); }, 450000);
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
const entry = `import React from "react"; import { createRoot } from "react-dom/client";
import RemHomeSidebar from "/src/components/RemHomeSidebar.jsx";
import RemHomeWorkspace from "/src/components/RemHomeWorkspace.jsx";
import * as store from "/src/lib/remHomeStore.js";
import { SAMPLE_PROJECTS, remHomeScene } from "/src/lib/remHomeSample.js";
import "/src/styles/index.css";
const scene = new URLSearchParams(location.search).get("scene");
window.__rem = store;
window.__opened = [];
window.addEventListener("gofer:rem-open-thread", event => window.__opened.push(event.detail.threadId));
// The offline scene exercises the real request path against a backend without the Rem service.
const nativeFetch = window.fetch.bind(window);
if (scene === "attachments") {
  // You sent a picture, a video, notes, a PDF and a file that has since gone; two more wait in the composer.
  const urls = JSON.parse(new URLSearchParams(location.search).get("media"));
  const [picture, video] = Object.keys(urls);
  const folder = picture.slice(0, picture.lastIndexOf("/"));
  window.goferDesktop = { textFiles: {
    openPreview: async target => { if (!urls[target]) throw new Error("ENOENT"); return { id: target, url: urls[target] }; },
    closePreview: async () => {},
    readAttachment: async () => ({ data: btoa("# Launch notes\\n\\n- Ship the phone build\\n- Check the chart\\n") }),
  }, workspace: { openPath: async () => {} } };
  const sent = [picture, video, folder + "/notes.md", folder + "/report.pdf", folder + "/gone.png"]
    .map((file, index) => ({ id: "s" + index, name: file.split("/").at(-1), size: 48213, type: "", path: file }));
  const messages = [{ id: "ask", role: "user", body: "Here's what I have so far.", attachments: sent, created_at: new Date().toISOString() }];
  window.fetch = async input => {
    const url = String(input);
    const payload = url.endsWith("/conversation") ? { conversation: { id: "rem", turn_state: "idle" }, messages } : url.endsWith("/tasks") ? { tasks: [] } : {};
    return new Response(JSON.stringify(payload), { headers: { "Content-Type": "application/json" } });
  };
  const canvas = Object.assign(document.createElement("canvas"), { width: 320, height: 200 });
  const paint = canvas.getContext("2d"); const gradient = paint.createLinearGradient(0, 0, 320, 200);
  gradient.addColorStop(0, "#4f46e5"); gradient.addColorStop(1, "#f472b6"); paint.fillStyle = gradient; paint.fillRect(0, 0, 320, 200);
  const photo = await new Promise(resolve => canvas.toBlob(resolve, "image/png"));
  const { attachToRemComposer } = await import("/src/lib/remComposer.js");
  attachToRemComposer([new File([photo], "photo.png", { type: "image/png" }), new File(["a,b\\n1,2\\n"], "data.csv", { type: "text/csv" })]);
} else if (scene === "zoom") {
  // Rem replies with one full-size screenshot, larger than the window.
  const urls = JSON.parse(new URLSearchParams(location.search).get("media"));
  const [picture] = Object.keys(urls);
  window.goferDesktop = { textFiles: { openPreview: async target => ({ id: target, url: urls[target] }), closePreview: async () => {} } };
  const messages = [{ id: "reply", role: "rem", body: "Here is the full-size screenshot.", files: [{ name: "wide.png", size: 48213, path: picture }], created_at: new Date().toISOString() }];
  window.fetch = async input => {
    const url = String(input);
    const payload = url.endsWith("/conversation") ? { conversation: { id: "rem", turn_state: "idle" }, messages } : url.endsWith("/tasks") ? { tasks: [] } : {};
    return new Response(JSON.stringify(payload), { headers: { "Content-Type": "application/json" } });
  };
} else if (scene === "media") {
  // Rem replies with a picture, a video, a file that has since gone and a text file.
  const urls = JSON.parse(new URLSearchParams(location.search).get("media"));
  const [picture, video] = Object.keys(urls);
  const folder = picture.slice(0, picture.lastIndexOf("/"));
  window.goferDesktop = { textFiles: {
    openPreview: async target => { if (!urls[target]) throw new Error("ENOENT"); return { id: target, url: urls[target] }; },
    closePreview: async () => {},
  } };
  const files = [picture, video, folder + "/gone.png", folder + "/notes.txt"].map(file => ({ name: file.split("/").at(-1), size: 48213, path: file }));
  const messages = [
    { id: "ask", role: "user", body: "Send me the chart and the demo video.", created_at: new Date().toISOString() },
    { id: "reply", role: "rem", body: "Here are the chart and the demo.", files, created_at: new Date().toISOString() },
  ];
  window.fetch = async input => {
    const url = String(input);
    const payload = url.endsWith("/conversation") ? { conversation: { id: "rem", turn_state: "idle" }, messages } : url.endsWith("/tasks") ? { tasks: [] } : {};
    return new Response(JSON.stringify(payload), { headers: { "Content-Type": "application/json" } });
  };
} else if (scene === "gallery") {
  // A finished task's update links four screenshots of different shapes, a log and two files
  // that have since gone, with more chat after it, as in the screenshot the user sent.
  const urls = JSON.parse(new URLSearchParams(location.search).get("media"));
  const pictures = Object.keys(urls).filter(file => file.endsWith(".png"));
  const folder = pictures[0].slice(0, pictures[0].lastIndexOf("/"));
  window.goferDesktop = { textFiles: {
    openPreview: async target => { if (!urls[target]) throw new Error("ENOENT"); return { id: target, url: urls[target] }; },
    closePreview: async () => {},
    readAttachment: async () => ({ data: btoa("PASS ruff\\nPASS mypy\\n") }),
  }, workspace: { openPath: async () => {} } };
  const file = (name, extra = {}) => ({ id: folder + "/" + name, name, path: folder + "/" + name, href: folder + "/" + name, size: 48213, ...extra });
  const linked = [file("proving-sandbox-base-cc743.tap", { missing: true }), file("proving-sandbox-after-87dd0.tap", { missing: true }), file("check-dev-87dd0bbc.log", { size: 895, type: "text/plain" }),
    ...pictures.map(path => file(path.split("/").at(-1), { type: "image/png" }))];
  const now = Date.now();
  const at = minutes => new Date(now - minutes * 60000).toISOString();
  const filler = index => ({ id: "f" + index, role: index % 2 ? "rem" : "user", created_at: at(90 - index), body: index % 2 ? "Noted. " + "I'll keep that in mind while the work runs. ".repeat(4) : "How is the report coming along?" });
  const messages = [...Array.from({ length: 6 }, (_, index) => filler(index)),
    { id: "update", role: "rem", created_at: at(30), body: "Finished: the report rows. Screenshots, the check log and the proving runs are below.", linked_files: linked },
    ...Array.from({ length: 6 }, (_, index) => filler(index + 6))];
  window.fetch = async input => {
    const url = String(input);
    const payload = url.endsWith("/conversation") ? { conversation: { id: "rem", turn_state: "idle" }, messages } : url.endsWith("/tasks") ? { tasks: [] } : {};
    return new Response(JSON.stringify(payload), { headers: { "Content-Type": "application/json" } });
  };
} else if (scene === "report") {
  // Rem replies with a link to a saved HTML report, which shows as a page in the chat.
  const report = \`<!doctype html><html><head><title>Memory in Rem, ChatGPT and Claude</title><style>
    body{margin:0;font:15px/1.55 Georgia,serif;color:#1f2430;background:#fbfaf7}
    header{padding:28px 32px 18px;border-bottom:1px solid #e6e1d6;background:#f3efe6}
    h1{margin:0 0 6px;font-size:26px;color:#1b3a6b} .lede{margin:0;color:#556}
    main{padding:20px 32px} h2{font-size:18px;color:#1b3a6b;margin:22px 0 8px}
    table{border-collapse:collapse;width:100%} td,th{border-bottom:1px solid #e6e1d6;padding:6px 8px;text-align:left}
  </style></head><body><header><h1>Memory in Rem, ChatGPT and Claude</h1><p class="lede">How each assistant remembers, what you can see, and what you can change.</p></header>
  <main><h2 id="findings">Findings</h2><p>Rem keeps memories per project and shows each one with where it came from. ChatGPT and Claude keep account-wide memories.</p>
  <table><tr><th>Assistant</th><th>Where memories live</th><th>Edit</th></tr><tr><td>Rem</td><td>Per project, on this computer</td><td>Yes</td></tr><tr><td>ChatGPT</td><td>Account</td><td>Yes</td></tr><tr><td>Claude</td><td>Account and projects</td><td>Yes</td></tr></table>
  <h2>Sources</h2><p><a href="https://example.com/memory">Memory FAQ</a> · <a href="details.html">Method</a></p>
  <script>document.body.dataset.ran = "yes"</script></main></body></html>\`;
  // Websites a link in the page opens; the app sends window.open to a Browser tab.
  window.__webOpened = [];
  window.open = url => { window.__webOpened.push(url); return null; };
  window.goferDesktop = { textFiles: {
    readAttachment: async () => ({ data: btoa(String.fromCharCode(...new TextEncoder().encode(report))) }),
  }, workspace: { openPath: async () => {} } };
  const file = "/home/me/second-brain/reports/rem/memory-vs-chatgpt-claude.html";
  // A finished task's two saved reports, as in the user's report of a cluttered chat.
  const saved = name => ({ path: "/home/me/second-brain/reports/rem/" + name, name, title: "Why Rem's chat prompt is 120k tokens, and how to cut it", kind: "html", size: 39 * 1024 });
  const messages = [
    { id: "finished", role: "rem", body: "The prompt study is done.", created_at: new Date(Date.now() - 60000).toISOString(),
      result: { title: "Rem chat prompt size", artifacts: [saved("rem-chat-prompt-120k.html"), saved("rem-chat-prompt-120k-corrected.html")] } },
    { id: "ask", role: "user", body: "Compare how memory works in Rem, ChatGPT and Claude.", created_at: new Date().toISOString() },
    { id: "reply", role: "rem", body: "Here's the [report on memory in Rem, ChatGPT and Claude](<" + file + ">). Rem's memories are per project; the other two keep them on your account.",
      linked_files: [{ id: file, name: file.split("/").at(-1), path: file, href: file, size: report.length, type: "text/html" }], created_at: new Date().toISOString() },
  ];
  window.fetch = async input => {
    const url = String(input);
    const payload = url.endsWith("/conversation") ? { conversation: { id: "rem", turn_state: "idle" }, messages } : url.endsWith("/tasks") ? { tasks: [] } : {};
    return new Response(JSON.stringify(payload), { headers: { "Content-Type": "application/json" } });
  };
} else if (scene === "step") {
  // RT Computer Use waits for a step only you can take; the first Continue is refused, the next goes on.
  const at = minutes => new Date(Date.now() - minutes * 60000).toISOString();
  const card = (label, step, open, note = "") => ({ label, step, open, note });
  const step = window.__step = card("What you need to do", "Sign in to Steam in the window that's open on your screen, and approve the sign-in on your phone if Steam asks.", true);
  const messages = [
    { id: "ask-0", role: "user", body: "Rename my holiday photos", created_at: at(60), read_at: at(60) },
    { id: "went-on", role: "rem", body: "RT Computer Use needs you to take a step before it can go on with “Rename my holiday photos”. Press Continue when you've done it, and it picks up where it stopped.", created_at: at(58), computer_step: card("What you need to do", "Unlock the photos drive with your password.", false, "RT Computer Use went on.") },
    { id: "ask-1", role: "user", body: "Update my game in Steam", created_at: at(6), read_at: at(6) },
    { id: "waiting", role: "rem", body: "RT Computer Use needs you to take a step before it can go on with “Update my game in Steam”. Press Continue when you've done it, and it picks up where it stopped.", created_at: at(2), computer_step: step },
  ];
  let presses = 0;
  window.fetch = async input => {
    const url = String(input);
    const answer = (payload, status = 200) => new Response(JSON.stringify(payload), { status, headers: { "Content-Type": "application/json" } });
    if (url.endsWith("/messages/waiting/continue-computer")) {
      presses += 1;
      if (presses === 1) return answer({ detail: "RT Computer Use is turned off. Turn it on in Settings, then press Continue." }, 409);
      Object.assign(step, { open: false, note: "RT Computer Use went on." });
      return answer({ ok: true });
    }
    return answer(url.endsWith("/conversation") ? { conversation: { id: "rem", turn_state: "idle" }, messages: structuredClone(messages) } : url.endsWith("/tasks") ? { tasks: [] } : {});
  };
} else if (scene === "did") {
  // RT Computer Use finished: Rem's line opens to what it did, and Rem answers a question about it.
  const at = minutes => new Date(Date.now() - minutes * 60000).toISOString();
  const messages = [
    { id: "ask", role: "user", source: "voice", body: "Make a synthwave song in Bitwig Studio.", created_at: at(40), read_at: at(40) },
    { id: "done", role: "rem", body: "RT Computer Use finished “Make a synthwave song in Bitwig Studio”.", created_at: at(22),
      details: "The song is a 33-bar arrangement in A minor at 110 BPM.\\n\\n- **Chords:** Am, F, C, G on a Polysynth\\n- **Bass:** 8th notes that follow the chords\\n- **Drums:** kick on every beat, snare on 2 and 4\\n\\nThe project isn't saved yet." },
    { id: "how", role: "user", source: "voice", body: "How did you make that song, and how do I make one like it?", created_at: at(3), read_at: at(3) },
    { id: "reply", role: "rem", body: "I wrote the chords, bass, melody and drums as MIDI files and imported them into Bitwig, so the notes stay editable.", created_at: at(2),
      details: "1. Set the tempo to 110 BPM.\\n2. Draw Am, F, C, G as one-bar chords on a Polysynth.\\n3. Add a bass line that follows the chords in 8th notes." },
  ];
  window.fetch = async input => {
    const url = String(input);
    const payload = url.endsWith("/conversation") ? { conversation: { id: "rem", turn_state: "idle" }, messages } : url.endsWith("/tasks") ? { tasks: [] } : {};
    return new Response(JSON.stringify(payload), { headers: { "Content-Type": "application/json" } });
  };
} else if (scene === "history") {
  window.__history = remHomeScene("busy");
  const work = { task_id: "task-vector-db", run_id: "run-vector-1", thread_id: "thread-vector-worker" };
  window.__history.messages = [
    { id: "audit-request", role: "user", body: "Compare vector search options.", created_at: new Date().toISOString() },
    { id: "audit-ack", role: "rem", body: "On it. I’ll save the findings.", work, created_at: new Date().toISOString() },
    { id: "other-request", role: "user", body: "What’s Theo’s newest video about?", created_at: new Date().toISOString() },
  ];
  window.__appendTaskUpdate = () => window.__history.messages.push({ id: "audit-result", role: "rem", body: "The comparison is ready. " + "These are the checked findings. ".repeat(14) + "Next, use SQLite.", work: { ...work, state: "succeeded" }, created_at: new Date().toISOString() });
  window.fetch = async input => {
    const url = String(input);
    const payload = url.endsWith("/conversation") ? { conversation: window.__history.conversation, messages: window.__history.messages }
      : url.endsWith("/tasks") ? { tasks: window.__history.tasks }
      : url.includes("/threads/") ? { metadata: { id: url.split("/").at(-1), updatedAt: new Date().toISOString() }, messages: [] } : {};
    return new Response(JSON.stringify(payload), { headers: { "Content-Type": "application/json" } });
  };
} else if (scene === "tickets") {
  // Self-work started three jobs at once; Rem names board tickets in its text, one of them since deleted.
  const at = new Date().toISOString();
  const ref = (id, key, title, role) => ({ ticket_id: id, key, title, scope: "rem", role });
  const run = (id, state, tickets) => ({ id, state, thread_id: "thread-" + id, created_at: at, finished_at: state === "succeeded" ? at : null, tickets, criteria: [] });
  const task = (id, title, type, state, tickets) => ({ id: "task-" + id, title, type, revision: 1, state: "enabled", schedule: { kind: "once" }, prompt: title, acceptance_criteria: [], created_at: at,
    active_run: state === "executing" ? run("run-task-" + id, state, tickets) : null, last_run: run("run-task-" + id, state, tickets), recent_runs: [run("run-task-" + id, state, tickets)] });
  const card = (id, title, type, kind, tickets) => ({ task_id: "task-" + id, run_id: "run-task-" + id, thread_id: "thread-run-task-" + id, title, type, state: "queued", self_work: kind, tickets });
  window.__tickets = {
    "REM-5": { ticket_id: "t5", key: "REM-5", title: "Fix the sync conflict on reconnect", status: "in_progress", scope: "rem" },
    "REM-12": { ticket_id: "t12", key: "REM-12", title: "Voice shortcuts", status: "backlog", scope: "rem", proposed: true, project: "Raticode" },
    "ENG-18": { ticket_id: "o18", key: "ENG-18", title: "Agent evaluation harness", status: "done", scope: "rem" },
  };
  const messages = [
    { id: "ask", role: "user", body: "What happened with REM-5 and ENG-18?", created_at: at },
    { id: "answer", role: "rem", created_at: at, body: "REM-5 is in progress and ENG-18 is done. REM-404 isn't a ticket, UTF-8 is an encoding, and \x60REM-5\x60 in code stays as written." },
    // A table names tickets too: there only the key shows, as a link, so the Ticket column stays narrow.
    { id: "landed", role: "rem", created_at: at, body: "### Landed\\n\\n| Ticket | Win |\\n| --- | --- |\\n| REM-5 | Reconnecting after a dropped connection now retries the sync with backoff instead of failing |\\n| ENG-18 | The agent evaluation harness runs every night |\\n| REM-404 | Not a ticket, so it stays text |" },
    { id: "queued-a", role: "rem", created_at: at, body: "Started REM-5 from my To do while you were away.", self_work: { kind: "ticket", batch: "pass-1" }, work: card("a", "Fix the sync conflict on reconnect", "develop", "ticket", [ref("t5", "REM-5", "Fix the sync conflict on reconnect", "worked")]) },
    { id: "queued-b", role: "rem", created_at: at, body: "Ranking the project backlog while you were away.", self_work: { kind: "triage", batch: "pass-1" }, work: card("b", "Rank the backlog for project", "research", "triage", []) },
    { id: "queued-c", role: "rem", created_at: at, body: "Started research while you were away.", self_work: { kind: "research", batch: "pass-1" }, work: card("c", "Research new features for project", "research", "research", []) },
    { id: "finished-c", role: "rem", kind: "task_update", created_at: at, body: "Proposed REM-12 and REM-13 from “Research new features for project”. They wait in Backlog until you approve.",
      work: { ...card("c", "Research new features for project", "research", "research", [ref("t12", "REM-12", "Voice shortcuts", "created"), ref("t13", "REM-13", "Offline mode", "created")]), state: "succeeded" } },
  ];
  const tasks = [
    task("a", "Fix the sync conflict on reconnect", "develop", "executing", [ref("t5", "REM-5", "Fix the sync conflict on reconnect", "worked")]),
    task("b", "Rank the backlog for project", "research", "executing", []),
    task("c", "Research new features for project", "research", "succeeded", [ref("t12", "REM-12", "Voice shortcuts", "created"), ref("t13", "REM-13", "Offline mode", "created")]),
  ];
  window.__kanbanOpened = [];
  window.addEventListener("gofer:kanban-open", event => window.__kanbanOpened.push(event.detail?.ticket_id || ""));
  window.fetch = async input => {
    const url = String(input);
    const payload = url.endsWith("/conversation") ? { conversation: { id: "rem", turn_state: "idle" }, messages, tickets: window.__tickets }
      : url.endsWith("/tasks") ? { tasks, tickets: window.__tickets } : {};
    return new Response(JSON.stringify(payload), { headers: { "Content-Type": "application/json" } });
  };
} else if (scene === "reply") {
  // A small backend: it stores what is posted and previews the message a reply refers to.
  const at = new Date().toISOString();
  window.__posted = [];
  window.__chat = [
    { id: "rem-old", role: "rem", body: "The **deploy** failed on step three because the cache key changed. " + "Rebuilding fixes it. ".repeat(20), created_at: at },
    { id: "queued-audit", role: "rem", body: "I'll have a worker audit the CLI and fix what it finds.", created_at: at },
    ...Array.from({ length: 12 }, (_, index) => ({ id: "fill-" + index, role: index % 2 ? "rem" : "user", body: "Filler message " + index, created_at: at })),
    { id: "u-gone", role: "user", body: "What about that one?", refers_to: "cleared", created_at: at },
    // The task's update replies to the message that started it (rem_home_store.task_start_message).
    { id: "finished-audit-0", role: "rem", kind: "task_update", body: "The CLI audit found 3 problems and fixed them.", refers_to: "queued-audit", created_at: at },
  ];
  const preview = id => {
    const found = window.__chat.find(message => message.id === id);
    return found ? { id, role: found.role, body: found.body.replace(/[*_\x60]/g, "").slice(0, 279) + "…", created_at: found.created_at } : { id, unavailable: true };
  };
  window.fetch = async (input, options = {}) => {
    const url = String(input);
    if (url.endsWith("/messages") && options.method === "POST") {
      const body = JSON.parse(options.body);
      window.__posted.push(body);
      // An edit of the request whose reply was cancelled takes its place, as Rem's backend does.
      if (body.replaces) window.__chat = window.__chat.filter(message => message.id !== body.replaces && message.id !== "reply-" + body.replaces);
      window.__chat.push({ id: body.request_id, request_id: body.request_id, role: "user", body: body.body, created_at: new Date().toISOString(), ...(body.refers_to ? { refers_to: body.refers_to } : {}) });
      return new Response(JSON.stringify({ accepted: true, request_id: body.request_id }), { headers: { "Content-Type": "application/json" } });
    }
    // Replies join the group of what they reply to, and roots list their replies, as the
    // desktop works them out (rem_chat_replies).
    const roots = {};
    for (const message of window.__chat) {
      const target = message.refers_to && window.__chat.find(item => item.id === message.refers_to);
      if (target) roots[message.id] = roots[target.id] || target.id;
    }
    const messages = window.__chat.map(message => {
      const ids = window.__chat.filter(item => roots[item.id] === message.id).map(item => item.id);
      return {
        ...message,
        ...(message.refers_to ? { referenced: preview(message.refers_to) } : {}),
        ...(roots[message.id] ? { reply_root: roots[message.id] } : {}),
        ...(ids.length ? { replies: { count: ids.length, ids, tasks: [], files: [] } } : {}),
      };
    });
    const payload = url.endsWith("/conversation") ? { conversation: { id: "rem", turn_state: "idle" }, messages } : url.endsWith("/tasks") ? { tasks: [] } : {};
    return new Response(JSON.stringify(payload), { headers: { "Content-Type": "application/json" } });
  };
} else if (scene === "cached" || scene === "cached-offline") {
  // A new window opens on the chat as it was last time (Rem's copy on this computer) while
  // the first read is still out, or with no backend to answer at all.
  const last = remHomeScene("busy");
  localStorage.setItem(store.REM_HOME_CACHE_KEY, JSON.stringify({ version: 1, conversation: last.conversation, messages: last.messages, earlier: 0, tasks: last.tasks, rems: last.rems }));
  window.fetch = async (input, options = {}) => {
    const url = String(input);
    if (!url.includes("/api/rem/")) return nativeFetch(input, options);
    if (scene === "cached") return new Promise(() => {});
    return new Response(JSON.stringify({ detail: "Not Found" }), { status: 404, headers: { "Content-Type": "application/json" } });
  };
  store.restoreRemHomeCache();
} else {
  // Self-work's switch for the side pane's Start/Stop button: working in the busy scenes, off
  // in the empty one, and on but waiting for quiet minutes in the waiting one. A PUT flips it,
  // and start_now ends the wait, as Rem's backend does.
  const selfWork = on => ({ version: on ? "on-" + window.__selfWorkWaits : "off", board: { tickets: [], participants: [], projects: [] }, self_work: {
    settings: { enabled: on, saved_enabled: on, idle_minutes: 15, max_threads: 3, auto_pull_backlog: false, revision: on ? 5 : 4 },
    limits: { max_threads_min: 1, max_threads_max: 16 },
    state: on && window.__selfWorkWaits ? { mode: "waiting", starts_at: "2026-11-24T18:15:00Z", detail: "Starts after 15 minutes without a prompt.", activity: [], board_enabled: true }
      : { mode: on ? "working" : "off", detail: on ? "Working on 2 tasks, 3 more in To do." : "Self-work is off.", activity: [], board_enabled: true },
    stop: on && !window.__selfWorkWaits ? { active: true, revision: 1, label: "Stops when “REM-205 to REM-212 are done”, or at 12:00 AM tomorrow (America/New_York) at the latest" } : null,
    report: { unseen: false, summary: "", notes: [], work_done: [], tickets_added: [], duplicates_merged: [] } } });
  window.__selfWork = scene !== "empty";
  window.__selfWorkWaits = scene === "waiting";
  window.__selfWorkSaves = [];
  window.fetch = async (input, options = {}) => {
    const url = String(input);
    if (scene !== "offline" && url.includes("/api/rem/kanban")) {
      if (url.includes("/api/rem/kanban/settings") && options.method === "PUT") {
        const change = JSON.parse(options.body);
        window.__selfWorkSaves.push(change);
        window.__selfWork = change.start_now === true || change.enabled === true;
        if (change.start_now) window.__selfWorkWaits = false;
      }
      return new Response(JSON.stringify(selfWork(window.__selfWork)), { headers: { "Content-Type": "application/json" } });
    }
    return url.includes("/api/rem/") ? new Response(JSON.stringify({ detail: "Not Found" }), { status: 404, headers: { "Content-Type": "application/json" } }) : nativeFetch(input, options);
  };
  if (scene !== "offline") await store.loadRemHomeFixture(["empty", "replying", "waiting", "rems"].includes(scene) ? scene : "busy");
}

// ?side=<px> sets the project sidebar's width, rail included (240 to 420 in the app).
const side = Number(new URLSearchParams(location.search).get("side")) || 272;
// ?pane=<px> renders Rem's chat alone in a side pane of that width, as Settings > Layout can place it.
const pane = Number(new URLSearchParams(location.search).get("pane")) || 0;
function App() {
  if (pane) return <main style={{ height: "100vh", display: "flex" }}>
    <section style={{ flex: 1, minWidth: 0 }} />
    <aside className="studio-rem-pane bg-white" data-rem-pane="true" style={{ width: pane, flexShrink: 0, display: "flex", flexDirection: "column", minHeight: 0, overflow: "hidden", borderLeft: "1px solid rgb(var(--color-line))" }}>
      <RemHomeWorkspace projectOptions={SAMPLE_PROJECTS} />
    </aside>
  </main>;
  return <main style={{ height: "100vh", display: "flex" }}>
    <aside className="studio-sidebar bg-white" style={{ width: side, flexShrink: 0, display: "flex", borderRight: "1px solid rgb(var(--color-line))" }}>
      <div style={{ width: 40, flexShrink: 0, borderRight: "1px solid rgb(var(--color-line))" }} />
      <RemHomeSidebar active open onOpen={() => {}} projectOptions={SAMPLE_PROJECTS} />
    </aside>
    <section style={{ flex: 1, minWidth: 0, display: "flex" }}><RemHomeWorkspace projectOptions={SAMPLE_PROJECTS} /></section>
  </main>;
}
createRoot(document.getElementById("root")).render(<App />);`;

async function main() {
  await app.whenReady();
  const { createServer } = await import("vite");
  // A private optimizer cache keeps the running dev app's shared one untouched.
  vite = await createServer({ configLoader: "runner", root, logLevel: "error", cacheDir: testViteCacheDir("rem-home"), server: { host: "127.0.0.1", port: 0 }, plugins: [{
    name: "rem-home-capture",
    resolveId(id) { if (id === "/rem-home-entry.jsx") return id; },
    load(id) { if (id === "/rem-home-entry.jsx") return entry; },
    configureServer(server) { server.middlewares.use(async (request, response, next) => {
      if (!request.url.startsWith("/rem-home-test")) return next();
      response.setHeader("Content-Type", "text/html");
      response.end(await server.transformIndexHtml("/rem-home-test", '<html><body><div id="root"></div><script type="module" src="/rem-home-entry.jsx"></script></body></html>'));
    }); },
  }] });
  await vite.listen();
  const media = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), "rem-home-media-")));
  const ffmpeg = (args, name) => execFileSync("ffmpeg", ["-hide_banner", "-loglevel", "error", "-y", ...args, "-threads", "1", path.join(media, name)]);
  ffmpeg(["-f", "lavfi", "-i", "testsrc2=size=640x400:rate=5:duration=1", "-frames:v", "1"], "chart.png");
  ffmpeg(["-f", "lavfi", "-i", "testsrc2=size=640x360:rate=15:duration=4", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-movflags", "+faststart"], "demo.mp4");
  const previews = createMediaPreviews();
  protocol.handle("raticode-media", request => previews.handle(request));
  // Screenshots of different shapes for the gallery scene.
  for (const [name, size] of [["pane-dark-380-report.png", "380x560"], ["light-1440-report.png", "1440x900"], ["dark-980-report-expanded.png", "980x900"]]) {
    ffmpeg(["-f", "lavfi", "-i", `testsrc2=size=${size}:rate=5:duration=1`, "-frames:v", "1"], name);
  }
  const mediaUrls = Object.fromEntries(["chart.png", "demo.mp4", "pane-dark-380-report.png", "light-1440-report.png", "dark-980-report-expanded.png"].map(name => [path.join(media, name), previews.open(path.join(media, name), 0).url]));
  ffmpeg(["-f", "lavfi", "-i", "testsrc2=size=1920x1080:rate=5:duration=1", "-frames:v", "1"], "wide.png");
  const zoomUrls = { [path.join(media, "wide.png")]: previews.open(path.join(media, "wide.png"), 0).url };
  const base = `http://127.0.0.1:${vite.httpServer.address().port}/rem-home-test`;
  win = new BrowserWindow({ width: 1440, height: 900, show: true, webPreferences: { nodeIntegration: false, contextIsolation: true } });
  const errors = [];
  win.webContents.on("console-message", details => { if (details.level === "error") { errors.push(details.message); console.error(`[page] ${details.message}`); } });
  const evaluate = code => win.webContents.executeJavaScript(code, true);
  async function click(text, selector = "button") {
    const ok = await evaluate(`(() => { const el = [...document.querySelectorAll(${JSON.stringify(selector)})].find(b => b.textContent.trim() === ${JSON.stringify(text)} || b.getAttribute('aria-label') === ${JSON.stringify(text)}); if (!el) return false; el.click(); return true; })()`);
    assert.ok(ok, `Missing control: ${text}`); await sleep(250);
  }
  async function openTask(title) {
    const ok = await evaluate(`(() => { const el = [...document.querySelectorAll('.rem-task-open')].find(b => b.querySelector('strong').textContent === ${JSON.stringify(title)}); el?.click(); return Boolean(el); })()`);
    assert.ok(ok, `Missing task: ${title}`); await sleep(250);
  }
  async function shot(name) {
    await sleep(300);
    const overflow = await evaluate("document.documentElement.scrollWidth > innerWidth || [...document.querySelectorAll('.rem-home *, .rem-side *')].filter(e => e.scrollWidth > e.clientWidth + 1 && getComputedStyle(e).overflowX === 'visible' && e.getBoundingClientRect().right > innerWidth + 1).map(e => e.className).slice(0, 3)");
    assert.ok(overflow === false || (Array.isArray(overflow) && overflow.length === 0), `Overflow in ${name}: ${JSON.stringify(overflow)}`);
    fs.writeFileSync(path.join(out, `${name}.png`), (await win.webContents.capturePage()).toPNG());
  }
  // Ticket keys in a table: only the key, as a button, inside its own cell and clear of the next column.
  const tableKeys = `[...document.querySelectorAll('[data-message-id=landed] td .ticket-key-link')].map(el => {
    const cell = el.closest('td').getBoundingClientRect(), next = el.closest('td').nextElementSibling?.getBoundingClientRect(), box = el.getBoundingClientRect();
    return [el.tagName, el.textContent, el.getAttribute('aria-label'), box.left >= cell.left - .5 && box.right <= cell.right + .5, !next || box.right <= next.left + .5];
  })`;
  const tableKeysExpected = [
    ["BUTTON", "REM-5", "Open ticket REM-5: Fix the sync conflict on reconnect (In progress)", true, true],
    ["BUTTON", "ENG-18", "Open ticket ENG-18: Agent evaluation harness (Done)", true, true],
  ];
  // The side pane's Start/Stop self-work button: its state, words and place under Rem's name.
  const selfWorkButton = `(() => {
    const box = document.querySelector('.rem-side [data-testid=rem-self-work]');
    if (!box) return null;
    const button = box.querySelector('button'), side = document.querySelector('.rem-side').getBoundingClientRect(), r = button.getBoundingClientRect();
    const heading = document.querySelector('.rem-side-heading'), scroll = document.querySelector('.rem-side-scroll');
    return { on: box.dataset.on === 'true', mode: box.dataset.mode, label: button.textContent, line: box.querySelector('.rem-self-work-line')?.textContent || '',
      inside: r.left >= side.left && r.right <= side.right + .5, height: Math.round(r.height),
      placed: Boolean(heading.compareDocumentPosition(box) & Node.DOCUMENT_POSITION_FOLLOWING) && Boolean(box.compareDocumentPosition(scroll) & Node.DOCUMENT_POSITION_FOLLOWING) };
  })()`;
  const scenes = (process.env.CAPTURE_SCENES || "busy,archive,rems,running,blocked,new,menu,empty,offline,cached,cached-offline,replying,history,reply,tickets,waiting,report,gallery,step,did").split(",");
  // The chat header's pictures: each Rem's count, its ring's colour and whether the ring moves.
  const headerPictures = `[...document.querySelectorAll('.rem-home-header .rem-strip-item')].map(item => {
    const ring = getComputedStyle(item.querySelector('.rem-strip-picture'), '::before');
    return { rem: item.dataset.rem, count: item.querySelector('.rem-strip-count')?.textContent || '', label: item.getAttribute('aria-label'),
      ring: ring.opacity === '0' ? '' : ring.borderTopColor, moving: ring.animationName !== 'none' };
  })`;
  for (const theme of (process.env.CAPTURE_THEMES || "light,dark").split(",")) {
    for (const width of (process.env.CAPTURE_WIDTHS || "1440,980").split(",").map(Number)) {
      for (const scene of scenes) {
        // Each scene starts with no saved draft: the composer keeps one across loads.
        await win.webContents.session.clearStorageData({ storages: ["localstorage"] });
        win.setSize(width, 900);
        await win.loadURL(`${base}?scene=${scene}${["media", "attachments", "gallery"].includes(scene) ? `&media=${encodeURIComponent(JSON.stringify(mediaUrls))}` : ""}`); await sleep(900);
        await evaluate(`document.documentElement.classList.toggle('dark', ${theme === "dark"})`); await sleep(200);
        const tag = `${theme}-${width}-${scene}`;
        if (scene === "history") {
          const readMessages = "[...document.querySelectorAll('[data-message-id]')].map(el => [el.dataset.messageId, el.querySelector('.rem-markdown, .rem-bubble').textContent])";
          const original = await evaluate(readMessages);
          await evaluate("window.__appendTaskUpdate(); __rem.refreshRemHome()");
          const updated = await evaluate(readMessages);
          assert.deepEqual(updated.slice(0, -1), original, "A task update replaced or moved an earlier message");
          assert.match(updated.at(-1)[1], /Next, use SQLite\./, "A saved reply was truncated");
          await evaluate("document.querySelector('.rem-work-main').click()");
          await sleep(250);
          await click("Conversation · 2 updates", ".rem-task-updates summary");
          assert.equal(await evaluate("document.querySelectorAll('.rem-update-message').length"), 2);
          assert.equal(await evaluate("document.querySelector('.rem-update-message').textContent"), original[1][1]);
          await click("Open thread", ".rem-task-updates button");
          assert.deepEqual(await evaluate("window.__opened"), ["thread-vector-worker"]);
          await shot(tag);
          // The task stays open in the sidebar while the chat scrolls to the message.
          await evaluate("document.querySelector('.rem-update-message').click()");
          await sleep(250);
          assert.equal(await evaluate("Boolean(document.querySelector('.rem-side .rem-sheet'))"), true, "The task stays open beside the chat");
          assert.equal(await evaluate("document.activeElement.dataset.messageId"), "audit-ack");
          const box = await evaluate("(() => { const b = document.activeElement.getBoundingClientRect(); return { top: b.top, bottom: b.bottom }; })()");
          assert.ok(box.top >= 0 && box.bottom <= 900, "Message navigation did not reveal the original reply");
        }
        if (scene === "busy") {
          // A run being fixed after review shows what the review found.
          await openTask("Fix the flaky scheduler test");
          assert.equal(await evaluate("document.querySelector('.rem-checks')?.getAttribute('aria-label')"), "What the review found");
          assert.match(await evaluate("document.querySelector('[data-outcome=failed] .rem-check-reason').textContent"), /Run 14 of 20 timed out/);
          await click("Back to all tasks");
          // Self-work objectives sit above the tasks as a checklist; a task names the one it serves.
          assert.equal(await evaluate("(() => { const goals = document.querySelector('.rem-side-objectives'); const group = document.querySelector('.rem-side-group:not(.rem-side-objectives)'); return Boolean(goals && group && (goals.compareDocumentPosition(group) & Node.DOCUMENT_POSITION_FOLLOWING)); })()"), true, `Objectives above the tasks in ${tag}`);
          assert.equal(await evaluate("document.querySelectorAll('.rem-objective input[type=checkbox]').length"), 3, `Objective checkboxes in ${tag}`);
          assert.equal(await evaluate("document.querySelectorAll('.rem-objective input[type=checkbox]:checked').length"), 1, `Done objectives in ${tag}`);
          assert.match(await evaluate("document.querySelector('.rem-task-objective')?.textContent || ''"), /Raise UX quality of the workflow studio/, `Task objective line in ${tag}`);
          // Running tasks spin in the sidebar; every work card links to its thread.
          assert.equal(await evaluate("document.querySelectorAll('.rem-side [data-kind=running] .rem-spin').length"), 2, `Running spinners in ${tag}`);
          assert.equal(await evaluate("[...document.querySelectorAll('.rem-work')].every(card => card.querySelector('.rem-work-links button'))"), true, `Thread link missing in ${tag}`);
          await click("Open thread");
          assert.deepEqual(await evaluate("window.__opened"), [], "Fixture threads must not dispatch open requests");
          assert.match(await evaluate("document.querySelector('.rem-home-notice')?.textContent || ''"), /Preview threads/);
          await click("Dismiss");
          // Self-work is on: the button under Rem's name stops it and says what it's doing.
          const working = await evaluate(selfWorkButton);
          assert.deepEqual({ ...working, line: undefined }, { on: true, mode: "working", label: "Stop self-workWorking", line: undefined, inside: true, height: 30, placed: true }, `Self-work button in ${tag}`);
          assert.match(working.line, /^Working on 2 tasks, 3 more in To do\. Stops when “REM-205 to REM-212 are done”/, `Self-work line in ${tag}`);
          await shot(tag);
          // Every message carries its time; back-to-back Rem replies are split by a faint rule.
          assert.equal(await evaluate("[...document.querySelectorAll('[data-message-id]')].every(el => el.querySelector('time.rem-msg-time')?.textContent.trim())"), true, `Time stamp missing in ${tag}`);
          // m-4 joins them only when the fixture's "22 hours ago" and "95 minutes ago" fall on the same day.
          const follows = await evaluate("[...document.querySelectorAll('[data-follows]')].map(el => el.previousElementSibling?.dataset.role === 'rem' && el.dataset.role === 'rem' ? el.dataset.messageId : 'wrong')");
          assert.ok(follows.includes("m-3") && follows.every(id => ["m-3", "m-4"].includes(id)), `Rem dividers in ${tag}: ${follows}`);
          assert.equal(await evaluate("getComputedStyle(document.querySelector('[data-follows] .rem-msg-body')).borderTopStyle"), "solid");
          await evaluate("document.querySelector('.rem-stream').scrollTop = 0");
          await shot(`${tag}-earlier`);
          // Stop sends only the switch, and the button turns into Start.
          await click("Stop self-workWorking", ".rem-self-work-toggle");
          await sleep(300);
          assert.deepEqual(await evaluate("window.__selfWorkSaves"), [{ enabled: false, expected_revision: 5 }]);
          assert.equal((await evaluate(selfWorkButton)).label, "Start self-work", `Stopped self-work in ${tag}`);
        }
        if (scene === "archive") {
          // Done holds this week's finished task; Archived tasks only counts the older ones
          // until it opens, then lists them newest first.
          const headings = "[...document.querySelectorAll('.rem-side-group-heading')].map(b => b.textContent)";
          const archivedRows = "[...document.querySelectorAll('.rem-side-group[aria-label=\"Archived tasks\"] .rem-task-open strong')].map(el => el.textContent)";
          assert.deepEqual((await evaluate(headings)).slice(-2), ["Done1", "Archived tasks4"], `Done and Archived tasks in ${tag}`);
          assert.deepEqual(await evaluate(archivedRows), [], "Archived tasks start closed");
          await click("Archived tasks4", ".rem-side-group-heading");
          await sleep(200);
          assert.deepEqual(await evaluate(archivedRows), ["Draft the 0.4 changelog", "Speed up the CI cache", "Read up on SQLite WAL limits", "Tidy the onboarding steps"], `Archived rows in ${tag}`);
          await evaluate("document.querySelector('.rem-side-group[aria-label=\"Archived tasks\"]').scrollIntoView({ block: 'end' })");
          await shot(tag);
          // Archive all empties Done at once and offers Undo beside Archived tasks.
          await click("Archive all: 1 task in Done");
          await sleep(200);
          assert.deepEqual((await evaluate(headings)).slice(-1), ["Archived tasks5"], `Done emptied in ${tag}`);
          assert.equal((await evaluate(archivedRows))[0], "Vector search for Second Brain", "The archived task leads Archived tasks");
          assert.equal(await evaluate("Boolean(document.querySelector('.rem-side-group-action[aria-label^=\"Undo\"]'))"), true, `Undo in ${tag}`);
          await evaluate("document.querySelector('.rem-side-group[aria-label=\"Archived tasks\"]').scrollIntoView({ block: 'end' })");
          await shot(`${tag}-archived`);
          await click("Undo: move 1 archived task back to Done");
          await sleep(200);
          assert.deepEqual((await evaluate(headings)).slice(-2), ["Done1", "Archived tasks4"], `Undo in ${tag}`);
        }
        if (scene === "rems") {
          // No rat head and no status words: every Rem's picture, each working one ringed in its own colour with its count.
          assert.equal(await evaluate("Boolean(document.querySelector('.rem-home-header [data-presence], .rem-home-header h2'))"), false, `Rat head in ${tag}`);
          assert.doesNotMatch(await evaluate("document.querySelector('.rem-home-header').textContent"), /Working on|needs you|All caught up|Here when you need me/, `Status words in ${tag}`);
          const pictures = await evaluate(headerPictures);
          assert.deepEqual(pictures.map(({ rem, count, ring, moving }) => ({ rem, count, ring, moving })), [
            { rem: "rem", count: "1", ring: "rgb(104, 110, 163)", moving: true },
            { rem: "cody-f70f", count: "1", ring: "rgb(62, 127, 122)", moving: true },
            { rem: "pax-9f00", count: "", ring: "", moving: false },
          ], `Header pictures in ${tag}`);
          assert.equal(pictures[0].label, "Rem, working on 1 thing. Show only Rem's messages");
          await shot(tag);
          // Reduced motion keeps the ring but stops it moving.
          await win.webContents.debugger.attach();
          await win.webContents.debugger.sendCommand("Emulation.setEmulatedMedia", { features: [{ name: "prefers-reduced-motion", value: "reduce" }] });
          await sleep(200);
          assert.deepEqual((await evaluate(headerPictures)).map(({ ring, moving }) => ({ ring: Boolean(ring), moving })), [
            { ring: true, moving: false }, { ring: true, moving: false }, { ring: false, moving: false },
          ], `Reduced motion in ${tag}`);
          await win.webContents.debugger.sendCommand("Emulation.setEmulatedMedia", { features: [] });
          win.webContents.debugger.detach();
          // Picking Cody still filters the chat, and the header says so.
          await evaluate("document.querySelector('.rem-home-header [data-rem=cody-f70f]').click()"); await sleep(200);
          assert.equal(await evaluate("document.querySelector('.rem-home-header [data-rem=cody-f70f]').getAttribute('aria-pressed')"), "true");
          assert.match(await evaluate("document.querySelector('.rem-home-header').textContent"), /Showing Cody/);
          await shot(`${tag}-cody`);
        }
        if (scene === "waiting") {
          // Self-work is on but waits for quiet minutes: Start now starts it without the wait.
          const waits = await evaluate(selfWorkButton);
          assert.equal(waits.label, "Stop self-workWaiting", `Waiting self-work in ${tag}`);
          assert.match(waits.line, /^Starts after 15 quiet minutes Start now$/, `Start now offered in ${tag}`);
          assert.equal(await evaluate("(() => { const b = document.querySelector('.rem-self-work-now'), side = document.querySelector('.rem-side').getBoundingClientRect(), r = b.getBoundingClientRect(); return r.width > 0 && r.right <= side.right + .5; })()"), true, `Start now fits the side pane in ${tag}`);
          await shot(`${tag}-self-work-waits`);
          await click("Start now", ".rem-self-work-now");
          await sleep(300);
          assert.deepEqual(await evaluate("window.__selfWorkSaves"), [{ start_now: true, expected_revision: 5 }]);
          assert.equal(await evaluate("document.querySelector('.rem-self-work-now')"), null, `Start now gone once asked in ${tag}`);
          // A task waiting for another sits in Coming up and says what it waits for.
          const row = title => `[...document.querySelectorAll('.rem-task-row')].find(row => row.querySelector('strong')?.textContent === ${JSON.stringify(title)})`;
          assert.equal(await evaluate(`${row("Fix the CLI gaps the audit finds")}?.dataset.kind`), "waiting");
          assert.match(await evaluate(`${row("Fix the CLI gaps the audit finds")}.textContent`), /Waiting for “Audit the CLI against the app” to finish/);
          assert.equal(await evaluate(`${row("Write release notes for the export")}?.dataset.kind`), "attention");
          // The chat's hold card has no thread yet, and the queued request says why it came now.
          const card = "[...document.querySelectorAll('.rem-work')].find(card => card.querySelector('strong')?.textContent === 'Write release notes for the export')";
          assert.match(await evaluate(`${card}.textContent`), /On hold/);
          assert.equal(await evaluate(`${card}.querySelector('.rem-work-pending')`), null);
          assert.match(await evaluate("document.querySelector('[data-message-id=after-run-plan-1] .rem-msg-source').textContent"), /Queued until “Audit the API” finished/);
          await shot(tag);
          // Dismiss all clears the blocked update in one click; the task on hold stays.
          const attentionRows = "[...document.querySelectorAll('.rem-side [data-kind=attention] strong')].map(e => e.textContent).sort()";
          assert.deepEqual(await evaluate(attentionRows), ["CSV export for Runs", "Write release notes for the export"]);
          assert.equal(await evaluate("document.querySelector('.rem-side-dismiss-all small').textContent"), "1");
          assert.match(await evaluate("document.querySelector('.rem-side-dismiss-all').title"), /1 that needs your answer or is on hold stays/);
          await click("Dismiss all: 1 task update");
          assert.deepEqual(await evaluate(attentionRows), ["Write release notes for the export"]);
          assert.equal(await evaluate("document.querySelector('.rem-side-dismiss-all')"), null, "Nothing left to dismiss");
          assert.equal(await evaluate("__rem.getState().tasks.find(t => t.id === 'task-csv-export').last_run.acknowledged"), true);
          await openTask("Write release notes for the export");
          assert.equal(await evaluate("[...document.querySelectorAll('.rem-status-actions button')].map(e => e.textContent).join('|')"), "Retry “CSV export for Runs”|Start now");
          assert.equal(await evaluate("document.querySelector('.rem-waits-for li').innerText.replace(/\\s+/g, ' ')"), "CSV export for Runs Needs you");
          assert.equal(await evaluate("[...document.querySelectorAll('.rem-result-actions button')].map(e => e.textContent).join('|')"), "Retry “CSV export for Runs”|Start now");
          assert.equal(await evaluate("[...document.querySelectorAll('.rem-after-list .rem-after-open')].map(e => e.textContent).join('|')"), "CSV export for Runs");
          await shot(`${tag}-held`);
          await click("Start now");
          assert.equal(await evaluate("__rem.getState().tasks.find(t => t.id === 'task-release-notes').active_run.state"), "queued");
          await click("Back to all tasks");
          // A new one-time task can wait for an existing one; saving queues it.
          await click("New task");
          await evaluate("(() => { const select = document.querySelector('#rem-task-after'); Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value').set.call(select, 'task-cli-audit'); select.dispatchEvent(new Event('change', { bubbles: true })); })()");
          await sleep(150);
          assert.equal(await evaluate("document.querySelector('.rem-after-list .rem-after-open').textContent"), "Audit the CLI against the app");
          await evaluate("document.querySelector('#rem-task-prompt').focus()");
          await win.webContents.insertText("Summarize the audit for the team.");
          assert.equal(await evaluate("document.querySelector('.rem-sheet-actions [type=submit]').textContent"), "Queue task");
          await shot(`${tag}-new`);
          await click("Queue task");
          assert.deepEqual(await evaluate("__rem.getState().tasks[0].after"), ["task-cli-audit"]);
        }
        if (scene === "running") {
          await openTask("Local-first sync engines");
          assert.equal(await evaluate("document.querySelector('.rem-steps [aria-current=step]')?.textContent"), "Checking");
          // A review still in progress lists no findings yet.
          assert.equal(await evaluate("document.querySelector('.rem-checks')"), null);
          // Editing a running task's goal says Rem will steer the thread; Escape keeps the draft.
          await evaluate("(() => { const t = document.querySelector('#rem-task-prompt'); t.focus(); t.setSelectionRange(t.value.length, t.value.length); })()");
          await win.webContents.insertText(" Include CRDT libraries.");
          await sleep(150);
          assert.match(await evaluate("document.querySelector('.rem-sheet-steer')?.textContent || ''"), /update the running thread/);
          assert.equal(await evaluate("document.querySelector('.rem-sheet-actions [type=submit]').textContent"), "Save and update");
          win.webContents.sendInputEvent({ type: "keyDown", keyCode: "Escape" }); win.webContents.sendInputEvent({ type: "keyUp", keyCode: "Escape" });
          await sleep(200);
          assert.equal(await evaluate("Boolean(document.querySelector('.rem-sheet'))"), true, "Escape discarded a dirty draft");
          await shot(tag);
          await click("Save and update");
          assert.match(await evaluate("__rem.getState().tasks.find(t => t.id === 'task-sync-research').prompt"), /CRDT libraries\.$/);
          assert.equal(await evaluate("document.querySelector('.rem-sheet-steer')"), null);
        }
        if (scene === "blocked") {
          await openTask("CSV export for Runs");
          assert.equal(await evaluate("[...document.querySelectorAll('.rem-status-actions button')].map(e => e.textContent).join('|')"), "Work thread|Run again|Dismiss");
          // Each failed or unresolved check is listed by name with its reason, apart from the summary.
          assert.equal(await evaluate("document.querySelector('.rem-status .rem-status-note').textContent"), "1 of 3 passed, 1 failed, 1 unresolved");
          const groups = await evaluate("[...document.querySelectorAll('.rem-checks .rem-check-group')].map(g => [g.dataset.outcome, g.querySelector('h4, summary').textContent, [...g.querySelectorAll('.rem-check-title')].map(e => e.textContent)])");
          assert.deepEqual(groups, [
            ["failed", "Failed · 1", ["Exported rows match the filtered list"]],
            ["unresolved", "Unresolved · 1", ["The export test covers an empty list"]],
            ["passed", "Passed · 1", ["The button is keyboard reachable"]],
          ]);
          assert.match(await evaluate("document.querySelector('[data-outcome=unresolved] .rem-check-reason').textContent"), /no test run was recorded/);
          // Passed checks fold away; a long reason starts folded and opens in place.
          assert.equal(await evaluate("document.querySelector('details.rem-check-group').open"), false);
          const folded = "document.querySelector('[data-outcome=failed] .rem-check-reason')";
          const height = await evaluate(`${folded}.getBoundingClientRect().height`);
          assert.equal(await evaluate(`${folded}.dataset.folded`), "true");
          await click("Show more", ".rem-check-more");
          assert.equal(await evaluate(`${folded}.dataset.folded`), undefined);
          assert.ok(await evaluate(`${folded}.getBoundingClientRect().height`) > height * 1.5, "Show more reveals the whole reason");
          await shot(`${tag}-reason`);
          await click("Show less", ".rem-check-more");
          await shot(tag);
          await click("Dismiss");
          assert.equal(await evaluate("document.querySelectorAll('.rem-side [data-kind=attention]').length"), 0, "Dismissed task still needs attention");
        }
        if (scene === "new") {
          await click("New task");
          await click("Maintain", "[role=radio]");
          await click("Weekly", "[role=radio]");
          await click("We", "[aria-pressed]");
          // Focus, clear, retype: the draft keeps exactly what was typed.
          await evaluate("(() => { const t = document.querySelector('input[type=time]'); t.focus(); })()");
          await click("Custom", "[role=radio]");
          await evaluate("document.querySelector('.rem-inline-field input').focus()");
          await win.webContents.insertText("0 9 * * 1");
          await evaluate("document.querySelector('.rem-inline-field input').select()");
          win.webContents.sendInputEvent({ type: "keyDown", keyCode: "Backspace" }); win.webContents.sendInputEvent({ type: "keyUp", keyCode: "Backspace" });
          await sleep(100);
          assert.equal(await evaluate("document.querySelector('.rem-inline-field input').value"), "");
          await win.webContents.insertText("30 8 * * 1-5");
          await evaluate("document.querySelector('.rem-inline-field input').blur()");
          assert.equal(await evaluate("document.querySelector('.rem-inline-field input').value"), "30 8 * * 1-5");
          await click("Weekly", "[role=radio]");
          assert.equal(await evaluate("document.querySelector('.rem-sheet-actions [type=submit]').disabled"), true, "Saving needs a goal");
          await evaluate("document.querySelector('#rem-task-prompt').focus()");
          await win.webContents.insertText("Keep the docs site building and fix broken links.");
          await click("Save task");
          assert.match(await evaluate("document.querySelector('.rem-field-error')?.textContent || ''"), /need a project/);
          await shot(`${tag}-invalid`);
          await evaluate("(() => { const select = document.querySelector('#rem-task-project'); Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value').set.call(select, select.options[1].value); select.dispatchEvent(new Event('change', { bubbles: true })); })()");
          await sleep(150);
          await shot(tag);
          await click("Save task");
          const created = await evaluate("__rem.getState().tasks[0]");
          assert.deepEqual([created.type, created.schedule.kind, created.schedule.weekdays.join(","), created.schedule.local_time], ["maintain", "weekly", "monday,wednesday", "09:00"]);
          assert.equal(created.title, "Keep the docs site building and fix broken links");
        }
        if (scene === "menu") {
          await evaluate("[...document.querySelectorAll('.rem-task-row')].find(row => row.querySelector('strong')?.textContent === 'Local-first sync engines').querySelector('.rem-menu-trigger').click()"); await sleep(200);
          assert.equal(await evaluate("[...document.querySelectorAll('.rem-menu [role=menuitem]')].map(e => e.textContent).join('|')"), "Edit|Pause|Stop current run|Delete…");
          await shot(tag);
          await click("Stop current run", "[role=menuitem]");
          assert.equal(await evaluate("__rem.getState().tasks.find(t => t.id === 'task-sync-research').active_run.state"), "cancelling");
          await evaluate("document.querySelector('.rem-task-row[data-kind=scheduled] .rem-menu-trigger').click()"); await sleep(200);
          await click("Delete…", "[role=menuitem]");
          await shot(`${tag}-confirm`);
          await click("Keep");
          // Clearing asks first, then leaves an empty conversation and task list.
          await evaluate("document.querySelector('.rem-home-options .rem-menu-trigger').click()"); await sleep(200);
          await click("Clear history and tasks…", "[role=menuitem]");
          assert.equal(await evaluate("Boolean(document.querySelector('.rem-clear-confirm'))"), true);
          await shot(`${tag}-clear`);
          await click("Clear history and tasks", ".rem-clear-confirm button");
          await sleep(200);
          assert.equal(await evaluate("document.querySelector('.rem-clear-confirm')"), null);
          assert.equal(await evaluate("__rem.getState().tasks.length + __rem.getState().messages.length"), 0);
          assert.equal(await evaluate("Boolean(document.querySelector('.rem-welcome'))"), true);
        }
        if (scene === "empty") {
          // Self-work is off: the button offers to start it now, without the quiet-minutes wait.
          const off = await evaluate(selfWorkButton);
          assert.deepEqual({ ...off, line: undefined }, { on: false, mode: "off", label: "Start self-work", line: undefined, inside: true, height: 30, placed: true }, `Self-work button in ${tag}`);
          assert.equal(off.line, "Rem starts on its objectives now and keeps going until you stop it.");
        }
        if (scene === "empty") { await shot(tag); assert.equal(await evaluate("Boolean(document.querySelector('.rem-welcome .rem-avatar'))"), true, "Rem's sprite greets on the welcome screen"); await click("What's running right now?"); assert.equal(await evaluate("document.querySelector('.rem-composer textarea').value"), "What's running right now?"); }
        if (scene === "offline") {
          await sleep(400);
          assert.equal(await evaluate("__rem.getState().status"), "offline");
          assert.equal(await evaluate("document.querySelector('.rem-composer button[aria-label=\"Send\"]').disabled"), true);
          await shot(tag);
        }
        if (scene === "replying") { await shot(tag); }
        if (scene === "step") {
          // What only you can do stands under Rem's line; a refused Continue says why and stays.
          const text = "document.querySelector('[data-message-id=waiting] .rem-computer-step').textContent";
          assert.match(await evaluate(text), /Sign in to Steam/);
          await shot(tag);
          await click("Continue");
          assert.match(await evaluate(text), /RT Computer Use is turned off.*$/);
          await shot(`${tag}-refused`);
          await click("Continue");
          assert.match(await evaluate(text), /RT Computer Use went on\.$/);
          assert.equal(await evaluate("[...document.querySelectorAll('.rem-computer-step button')].length"), 0);
          await shot(`${tag}-continued`);
        }
        if (scene === "did") {
          assert.equal(await evaluate("document.querySelector('[data-message-id=done] .rem-details').open"), false);
          await shot(tag);
          await evaluate("document.querySelectorAll('.rem-details').forEach(item => { item.open = true; })");
          assert.match(await evaluate("document.querySelector('[data-message-id=done] .rem-details').textContent"), /kick on every beat/);
          await shot(`${tag}-open`);
        }
        if (scene === "cached") {
          // Last time's messages show at once, marked as updating, and the box takes a message.
          assert.equal(await evaluate("__rem.getState().status"), "loading");
          assert.ok(await evaluate("document.querySelectorAll('.rem-stream [data-message-id]').length") > 3, "last time's messages show");
          assert.equal(await evaluate("Boolean(document.querySelector('.rem-welcome'))"), false);
          assert.equal(await evaluate("document.querySelector('.rem-updating')?.textContent"), "Updating…");
          // The marker sits in the header, so it never covers a message.
          assert.equal(await evaluate("(() => { const box = document.querySelector('.rem-updating').getBoundingClientRect(), header = document.querySelector('.rem-home-header').getBoundingClientRect(), stream = document.querySelector('.rem-stream').getBoundingClientRect(); return box.top >= header.top && box.bottom <= header.bottom && box.bottom <= stream.top && box.width > 40; })()"), true);
          assert.equal(await evaluate("document.querySelector('.rem-composer textarea').disabled"), false);
          await shot(tag);
          await evaluate(`(() => { const box = document.querySelector('.rem-composer textarea'); Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set.call(box, 'Is the sync fix merged?'); box.dispatchEvent(new Event('input', { bubbles: true })); })()`);
          await sleep(200);
          await click("Send");
          // The message shows as sending and waits for the first read to answer.
          assert.equal(await evaluate("__rem.getState().messages.at(-1).body"), "Is the sync fix merged?");
          assert.equal(await evaluate("__rem.getState().messages.at(-1).pending"), true);
          await shot(`${tag}-sent`);
        }
        if (scene === "cached-offline") {
          await sleep(400);
          assert.equal(await evaluate("__rem.getState().status"), "offline");
          assert.ok(await evaluate("document.querySelectorAll('.rem-stream [data-message-id]').length") > 3, "last time's messages stay");
          assert.equal(await evaluate("Boolean(document.querySelector('.rem-updating'))"), false);
          assert.equal(await evaluate("document.querySelector('.rem-home-notice[data-cached]')?.textContent"), "Rem isn't connected. This is the chat as it was last time.");
          await shot(tag);
        }
        if (scene === "reply") {
          const inMessage = (id, code) => evaluate(`(() => { const el = document.querySelector('[data-message-id=${JSON.stringify(id)}]'); return ${code}; })()`);
          // Any message can be replied to, Rem's and your own; the message box says which.
          assert.equal(await inMessage("u-gone", "Boolean(el.querySelector('button[aria-label=\"Reply to this message\"]'))"), true, "Your own messages offer Reply");
          await inMessage("rem-old", "el.querySelector('button[aria-label=\"Reply to this message\"]').click()"); await sleep(200);
          assert.equal(await evaluate("document.querySelector('.rem-composer .rem-quote-author').textContent"), "Replying to Rem");
          assert.match(await evaluate("document.querySelector('.rem-composer .rem-quote-text').textContent"), /^The deploy failed on step three/);
          assert.equal(await evaluate("document.activeElement === document.querySelector('.rem-composer textarea')"), true, "Reply puts the cursor in the message box");
          await click("Don't reply to this message");
          assert.equal(await evaluate("document.querySelector('.rem-composer .rem-quote')"), null);
          await inMessage("rem-old", "el.querySelector('button[aria-label=\"Reply to this message\"]').click()"); await sleep(200);
          await evaluate("document.querySelector('.rem-composer textarea').focus()");
          await win.webContents.insertText("Why did the cache key change?");
          await shot(`${tag}-composing`);
          await click("Send"); await sleep(600);
          assert.deepEqual(await evaluate("window.__posted.map(p => [p.body, p.refers_to])"), [["Why did the cache key change?", "rem-old"]]);
          assert.equal(await evaluate("document.querySelector('.rem-composer .rem-quote')"), null, "Sending clears the reply");
          await evaluate("__rem.refreshRemHome()"); await sleep(300);
          const sent = await evaluate("window.__posted[0].request_id");
          assert.equal(await inMessage(sent, "el.querySelector('.rem-quote-author').textContent"), "In reply to Rem");
          await shot(`${tag}-sent`);
          // The quote shows the original, far up the chat.
          await evaluate("document.querySelector('.rem-stream').scrollTop = document.querySelector('.rem-stream').scrollHeight"); await sleep(150);
          await inMessage(sent, "el.querySelector('button.rem-quote-main').click()"); await sleep(250);
          assert.equal(await evaluate("document.activeElement.dataset.messageId"), "rem-old");
          const box = await evaluate("(() => { const b = document.activeElement.getBoundingClientRect(); return { top: b.top, bottom: b.bottom }; })()");
          assert.ok(box.top >= 0 && box.top <= 900, "The quote did not reveal the original message");
          // A reply to a message that has left the chat stays on its own, without a banner:
          // banners show only on replies inside a group.
          assert.equal(await inMessage("u-gone", "Boolean(el.querySelector('.rem-quote'))"), false);
          await inMessage("u-gone", "el.querySelector('button[aria-label=\"Reply to this message\"]').click()"); await sleep(200);
          assert.equal(await evaluate("document.querySelector('.rem-composer .rem-quote-author').textContent"), "Replying to You");
          await shot(tag);
          await click("Don't reply to this message");
          // A task's update is a reply to the message that started the task, folded under it
          // until "1 reply" opens it; its quote jumps there and marks the message for a moment.
          await evaluate("document.querySelector('[data-root=queued-audit] .rem-reply-toggle').click()"); await sleep(250);
          assert.equal(await inMessage("finished-audit-0", "el.querySelector('.rem-quote-author').textContent"), "In reply to Rem");
          assert.match(await inMessage("finished-audit-0", "el.querySelector('.rem-quote-text').textContent"), /^I'll have a worker audit the CLI/);
          await evaluate("document.querySelector('.rem-stream').scrollTop = document.querySelector('.rem-stream').scrollHeight"); await sleep(150);
          await shot(`${tag}-task-update`);
          await inMessage("finished-audit-0", "el.querySelector('button.rem-quote-main').click()"); await sleep(250);
          assert.equal(await evaluate("document.activeElement.dataset.messageId"), "queued-audit");
          assert.equal(await evaluate("document.activeElement.dataset.found"), "true", "The message the quote jumped to is marked");
          const start = await evaluate("(() => { const b = document.activeElement.getBoundingClientRect(); const v = document.querySelector('.rem-stream').getBoundingClientRect(); return b.top >= v.top && b.bottom <= v.bottom; })()");
          assert.equal(start, true, "The whole start message is in view");
          await shot(`${tag}-task-reply`);
          // A longer thread ends with Hide replies again under its last reply, so it closes
          // without scrolling back up; the toggle above then has the focus and is in view.
          await evaluate(`window.__chat.push(
            { id: "u-thread", role: "user", body: "Which three problems?", refers_to: "finished-audit-0", created_at: new Date().toISOString() },
            { id: "rem-thread-1", role: "rem", body: "A wrong exit code on \`raticode sync\`, a missing --json flag on \`status\`, and help text that named a removed command. " + "Each fix has a test. ".repeat(6), refers_to: "u-thread", created_at: new Date().toISOString() },
            { id: "rem-thread-2", role: "rem", body: "All three are on dev now.", refers_to: "u-thread", created_at: new Date().toISOString() }); __rem.refreshRemHome()`); await sleep(400);
          await evaluate("document.querySelector('.rem-stream').scrollTop = document.querySelector('.rem-stream').scrollHeight"); await sleep(200);
          const end = `(() => { const group = document.querySelector('[data-root=queued-audit]'); const button = group?.querySelector('.rem-replies > .rem-reply-hide-end');
            const last = group?.querySelector('.rem-replies > [data-message-id]:last-of-type'), stream = document.querySelector('.rem-stream').getBoundingClientRect();
            if (!button) return null; const b = button.getBoundingClientRect(), l = last.getBoundingClientRect();
            return { text: button.textContent, last: last.dataset.messageId, below: b.top >= l.bottom - .5, inView: b.top >= stream.top && b.bottom <= stream.bottom }; })()`;
          assert.deepEqual(await evaluate(end), { text: "Hide replies", last: "rem-thread-2", below: true, inView: true });
          await shot(`${tag}-hide-replies-end`);
          await evaluate("document.querySelector('[data-root=queued-audit] .rem-reply-hide-end').click()"); await sleep(300);
          assert.equal(await evaluate(end), null, "Hide replies at the end closed the thread");
          const back = await evaluate("(() => { const t = document.querySelector('[data-root=queued-audit] .rem-reply-toggle'), s = document.querySelector('.rem-stream').getBoundingClientRect(), b = t.getBoundingClientRect(); return { focused: document.activeElement === t, text: t.textContent, inView: b.top >= s.top && b.bottom <= s.bottom }; })()");
          assert.deepEqual(back, { focused: true, text: "4 replies", inView: true });
          await shot(`${tag}-hide-replies-closed`);
          // After Cancel, the user's last message offers Edit; the edit takes its place when sent.
          await evaluate(`window.__chat.push({ id: "u-cancel", request_id: "u-cancel", role: "user", body: "Summarize the repo", created_at: new Date().toISOString() },
            { id: "reply-u-cancel", role: "rem", body: "Cancelled. Tap your request below to send it again.", cancelled: true, created_at: new Date().toISOString() }); __rem.refreshRemHome()`); await sleep(400);
          assert.equal(await inMessage(sent, "Boolean(el.querySelector('.rem-msg-edit'))"), false, "Only the cancelled message offers Edit");
          await inMessage("u-cancel", "el.querySelector('.rem-msg-edit').click()"); await sleep(250);
          assert.equal(await evaluate("document.querySelector('.rem-composer textarea').value"), "Summarize the repo");
          assert.match(await evaluate("document.querySelector('.rem-editing').textContent"), /^Editing your message/);
          assert.equal(await evaluate("document.activeElement === document.querySelector('.rem-composer textarea')"), true, "Edit puts the cursor in the message box");
          await evaluate("document.querySelector('.rem-composer textarea').select()");
          await win.webContents.insertText("Summarize the frontend");
          await shot(`${tag}-editing`);
          await click("Send"); await sleep(600);
          const edit = await evaluate("window.__posted.at(-1)");
          assert.equal(edit.body, "Summarize the frontend");
          assert.equal(edit.replaces, "u-cancel");
          assert.equal(await evaluate("document.querySelector('.rem-editing')"), null, "Sending ends the edit");
          await evaluate("__rem.refreshRemHome()"); await sleep(300);
          assert.equal(await evaluate("Boolean(document.querySelector('[data-message-id=u-cancel]') || document.querySelector('[data-message-id=reply-u-cancel]'))"), false, "The edit took the cancelled message's place");
          assert.equal(await inMessage(edit.request_id, "el.textContent.includes('Summarize the frontend')"), true);
          // With more than 5 replies, open replies show the newest 5 under "View 3 older replies".
          await evaluate(`window.__chat.push(...["Ship it today?", "Yes, after the phone check.", "Did the phone check pass?", "It passed on both emulators."].map((body, index) =>
            ({ id: "more-" + index, role: index % 2 ? "rem" : "user", body, refers_to: index ? "more-" + (index - 1) : "rem-thread-2", created_at: new Date().toISOString() }))); __rem.refreshRemHome()`); await sleep(400);
          await evaluate("document.querySelector('[data-root=queued-audit] .rem-reply-toggle').click()"); await sleep(300);
          const openReplies = "[...document.querySelectorAll('[data-root=queued-audit] .rem-replies > [data-message-id]')].map(el => el.dataset.messageId)";
          assert.deepEqual(await evaluate(openReplies), ["rem-thread-2", "more-0", "more-1", "more-2", "more-3"]);
          assert.equal(await evaluate("document.querySelector('[data-root=queued-audit] .rem-reply-older').textContent"), "View 3 older replies");
          await evaluate("document.querySelector('[data-message-id=queued-audit]').scrollIntoView({ block: 'start' })"); await sleep(250);
          await shot(`${tag}-newest-replies`);
          await evaluate("document.querySelector('[data-root=queued-audit] .rem-reply-older').click()"); await sleep(250);
          assert.equal((await evaluate(openReplies)).length, 8);
          // Clicking the first message's words opens the whole conversation at its newest message,
          // with Back at the top left, and the message box writes in it.
          await evaluate("(() => { const text = document.querySelector('[data-message-id=queued-audit] .rem-markdown'); text.scrollIntoView({ block: 'center' }); text.click(); })()"); await sleep(600);
          const view = await evaluate(`(() => { const v = document.querySelector('.rem-conversation-view'); if (!v) return null; const s = v.querySelector('.rem-stream'), back = v.querySelector('.rem-conversation-back').getBoundingClientRect(), box = v.getBoundingClientRect();
            return { label: v.getAttribute('aria-label'), ids: [...s.querySelectorAll('[data-message-id]')].map(el => el.dataset.messageId).length, atEnd: s.scrollHeight - s.scrollTop - s.clientHeight <= 1,
              backTopLeft: back.left - box.left < 24 && back.top - box.top < 24, focused: document.activeElement === v.querySelector('.rem-conversation-back') }; })()`);
          assert.deepEqual(view, { label: "Conversation: I'll have a worker audit the CLI and fix what it finds.", ids: 9, atEnd: true, backTopLeft: true, focused: true });
          assert.equal(await evaluate("document.querySelector('.rem-composer textarea').getAttribute('aria-label')"), "Message this conversation");
          await shot(`${tag}-conversation`);
          await evaluate("document.querySelector('.rem-composer textarea').focus()");
          await win.webContents.insertText("Also check the release notes");
          await click("Send"); await sleep(600);
          assert.deepEqual(await evaluate("[window.__posted.at(-1).body, window.__posted.at(-1).refers_to]"), ["Also check the release notes", "queued-audit"]);
          await evaluate("__rem.refreshRemHome()"); await sleep(400);
          assert.equal(await evaluate("(() => { const s = document.querySelector('.rem-conversation-view .rem-stream'); return [...s.querySelectorAll('[data-message-id]')].at(-1).textContent.includes('Also check the release notes') && s.scrollHeight - s.scrollTop - s.clientHeight <= 1; })()"), true, "The new message shows at the end, in view");
          await shot(`${tag}-conversation-sent`);
          await click("Back to all conversations"); await sleep(300);
          assert.equal(await evaluate("Boolean(document.querySelector('.rem-conversation-view'))"), false);
          assert.equal(await evaluate("document.activeElement.dataset.messageId"), "queued-audit", "Back returns to the chat, on the conversation");
        }
        if (scene === "tickets") {
          const pills = "[...document.querySelectorAll('[data-message-id=answer] .ticket-pill')].map(el => [el.tagName, el.textContent, el.getAttribute('aria-label')])";
          // Only keys of tickets on the board become pills, as buttons that say what they open.
          assert.deepEqual(await evaluate(pills), [
            ["BUTTON", "REM-5Fix the sync conflict on reconnect", "Open ticket REM-5: Fix the sync conflict on reconnect (In progress)"],
            ["BUTTON", "ENG-18Agent evaluation harness", "Open ticket ENG-18: Agent evaluation harness (Done)"],
          ]);
          const answer = await evaluate("document.querySelector('[data-message-id=answer] .rem-markdown').textContent");
          assert.match(answer, /REM-404 isn't a ticket, UTF-8 is an encoding, and REM-5 in code/);
          assert.equal(await evaluate("document.querySelector('[data-message-id=answer] code').textContent"), "REM-5");
          // One pass's three jobs are three messages, each with its own card.
          assert.equal(await evaluate("document.querySelectorAll('[data-batch=self-work]').length"), 0);
          // Cards list their tickets; one deleted since keeps its key, struck through, and doesn't open.
          assert.deepEqual(await evaluate("[...document.querySelectorAll('[data-message-id=finished-c] .rem-work-tickets .ticket-pill')].map(el => [el.tagName, el.dataset.gone || '', el.getAttribute('aria-label')])"), [
            ["BUTTON", "", "Open ticket REM-12: Voice shortcuts (Backlog, waiting for your approval), Raticode project. Created by this task"],
            ["SPAN", "true", "REM-13: Offline mode, no longer on the board"],
          ]);
          // A task card names each ticket's project; one of Rem's without a project says so.
          assert.equal(await evaluate("document.querySelector('[data-message-id=finished-c] .rem-work-tickets .ticket-pill-project').textContent"), "Raticode project");
          assert.equal(await evaluate("document.querySelector('[data-message-id=queued-a] .ticket-pill-project').textContent"), "No project");
          assert.deepEqual(await evaluate(tableKeys), tableKeysExpected, `Table ticket keys in ${tag}`);
          assert.equal(await evaluate("document.querySelectorAll('[data-message-id=landed] .ticket-pill').length"), 0, "A table shows keys, not pills");
          assert.match(await evaluate("document.querySelector('[data-message-id=landed] tbody tr:last-child td').textContent"), /^REM-404$/);
          // Only the finished research run's start card ends with Go to result; the two still running don't.
          assert.deepEqual(await evaluate("[...document.querySelectorAll('.rem-work-result button')].map(el => [el.closest('[data-message-id]').dataset.messageId, el.textContent, el.getAttribute('aria-label')])"),
            [["queued-c", "Go to result", "Go to result for Research new features for project"]]);
          assert.equal(await evaluate("document.querySelector('[data-message-id=queued-c] .rem-work > :last-child').className"), "rem-work-result");
          await shot(tag);
          // Keyboard: Enter on it jumps to the update the run finished with and marks it.
          await evaluate("document.querySelector('.rem-stream').scrollTop = 0"); await sleep(150);
          await evaluate("document.querySelector('[data-message-id=queued-c] .rem-work-result button').focus()");
          await win.webContents.sendInputEvent({ type: "keyDown", keyCode: "Enter" }); await win.webContents.sendInputEvent({ type: "char", keyCode: "\r" }); await win.webContents.sendInputEvent({ type: "keyUp", keyCode: "Enter" }); await sleep(250);
          assert.equal(await evaluate("document.activeElement.dataset.messageId"), "finished-c");
          assert.equal(await evaluate("document.activeElement.dataset.found"), "true", "The result Go to result jumped to is marked");
          assert.equal(await evaluate("(() => { const b = document.activeElement.getBoundingClientRect(); const v = document.querySelector('.rem-stream').getBoundingClientRect(); return b.top >= v.top && b.bottom <= v.bottom; })()"), true, "The result is in view");
          await shot(`${tag}-result`);
          // Keyboard: Tab reaches a pill and Enter opens the ticket on the board.
          await evaluate("document.querySelector('[data-message-id=answer] .ticket-pill').focus()");
          assert.equal(await evaluate("document.activeElement.classList.contains('ticket-pill')"), true);
          await win.webContents.sendInputEvent({ type: "keyDown", keyCode: "Enter" }); await win.webContents.sendInputEvent({ type: "char", keyCode: "\r" }); await win.webContents.sendInputEvent({ type: "keyUp", keyCode: "Enter" }); await sleep(200);
          assert.deepEqual(await evaluate("window.__kanbanOpened"), ["t5"]);
          // A key in a table opens its ticket the same way, by click or by keyboard.
          await evaluate("document.querySelector('[data-message-id=landed] .ticket-key-link').focus()");
          assert.equal(await evaluate("document.activeElement.textContent"), "REM-5");
          await win.webContents.sendInputEvent({ type: "keyDown", keyCode: "Enter" }); await win.webContents.sendInputEvent({ type: "char", keyCode: "\r" }); await win.webContents.sendInputEvent({ type: "keyUp", keyCode: "Enter" }); await sleep(200);
          await evaluate("[...document.querySelectorAll('[data-message-id=landed] .ticket-key-link')].at(-1).click()"); await sleep(200);
          assert.deepEqual(await evaluate("window.__kanbanOpened"), ["t5", "t5", "o18"]);
          // A renamed ticket shows its new title on the next poll; a deleted one turns back into text.
          await evaluate("window.__tickets['REM-5'].title = 'Fix sync after reconnect'; delete window.__tickets['ENG-18']; __rem.refreshRemHome()"); await sleep(400);
          assert.deepEqual((await evaluate(pills)).map(item => item[1]), ["REM-5Fix sync after reconnect"]);
          assert.match(await evaluate("document.querySelector('[data-message-id=answer] .rem-markdown').textContent"), /and ENG-18 is done/);
          // The task's details list its tickets too.
          await evaluate("document.querySelector('[data-message-id=finished-c] .rem-work-main').click()"); await sleep(300);
          assert.deepEqual(await evaluate("[...document.querySelectorAll('.rem-sheet-tickets .ticket-pill')].map(el => el.querySelector('.ticket-pill-key').textContent)"), ["REM-12", "REM-13"]);
          await shot(`${tag}-task`);
        }
        if (scene === "attachments") {
          await sleep(600);
          const tile = name => `[aria-label="Preview ${name}"]`;
          // Pictures show themselves in the composer and on the sent message; other files show their type.
          assert.equal(await evaluate(`document.querySelector('.rem-composer ${tile("photo.png")} img')?.naturalWidth`), 320);
          assert.equal(await evaluate(`document.querySelector('.rem-bubble-files ${tile("chart.png")} img')?.naturalWidth`), 640);
          assert.ok(await evaluate(`document.querySelector('.rem-bubble-files ${tile("demo.mp4")} video')?.readyState`) >= 1, "Video thumbnail loads");
          assert.match(await evaluate(`document.querySelector('.rem-bubble-files ${tile("report.pdf")}').textContent`), /PDF/);
          // The file that has gone is listed after the others, not as a tile.
          assert.match(await evaluate("document.querySelector('.rem-bubble-files [data-attachment-gone]').textContent"), /No longer available.*gone\.png/);
          assert.equal(await evaluate(`Boolean(document.querySelector('.rem-bubble-files ${tile("gone.png")}'))`), false);
          assert.match(await evaluate(`document.querySelector('.rem-composer ${tile("data.csv")}').textContent`), /CSV/);
          await shot(tag);
          await click("Preview notes.md"); await sleep(500);
          assert.match(await evaluate("document.querySelector('[data-media-viewer=text] pre')?.textContent || ''"), /Ship the phone build/);
          await shot(`${tag}-text`);
          await click("Close");
          await click("Preview report.pdf"); await sleep(400);
          assert.match(await evaluate("document.querySelector('[data-media-viewer=file]')?.textContent || ''"), /Open in editor/);
          await shot(`${tag}-file`);
          await click("Close");
          await click("Preview photo.png"); await sleep(400);
          assert.equal(await evaluate("document.querySelector('[data-media-viewer=image] img')?.naturalWidth"), 320);
          await click("Close");
        }
        if (scene === "report") {
          await sleep(600);
          // The linked report is one folded row with Preview and Open; nothing is drawn yet.
          const row = "document.querySelector('[data-message-id=reply] [data-html-file-row]')";
          assert.equal(await evaluate(`${row}.dataset.htmlFileRow`), "folded");
          assert.match(await evaluate(`${row}.textContent`), /memory-vs-chatgpt-claude\.html.*Preview.*Open/);
          // The task's two saved reports are one row each too: no page under them either.
          assert.equal(await evaluate("document.querySelectorAll('[data-html-file-row]').length"), 3);
          assert.deepEqual(await evaluate("[...document.querySelectorAll('[data-message-id=finished] [data-html-file-row]')].map(li => [li.dataset.htmlFileRow, li.querySelectorAll('button').length])"), [["folded", 2], ["folded", 2]]);
          assert.equal(await evaluate("document.querySelectorAll('[data-html-inline-preview], .rem-msg iframe').length"), 0, "A folded row draws no page");
          await evaluate(`${row}.scrollIntoView({ block: 'center' })`);
          await shot(tag);
          // Preview unfolds the page under the row, with its own styles and no scripts.
          await click("Preview memory-vs-chatgpt-claude.html"); await sleep(600);
          assert.equal(await evaluate(`${row}.dataset.htmlFileRow`), "open");
          assert.equal(await evaluate("document.querySelectorAll('[data-html-inline-preview]').length"), 1, "Only the opened row draws a page");
          const page = "document.querySelector('[data-message-id=reply] [data-html-inline-preview] iframe')?.contentDocument";
          assert.equal(await evaluate(`${page}?.querySelector('h1')?.textContent`), "Memory in Rem, ChatGPT and Claude");
          assert.equal(await evaluate(`getComputedStyle(${page}.querySelector('h1')).color`), "rgb(27, 58, 107)");
          assert.equal(await evaluate(`${page}.body.dataset.ran ?? null`), null, "The report's script doesn't run");
          assert.match(await evaluate(`${row}.textContent`), /Fold.*Open.*Memory in Rem, ChatGPT and Claude.*Large preview/);
          await evaluate(`${row}.scrollIntoView({ block: 'start' })`);
          // A link clicked in the page opens outside it; the page stays where it is.
          await evaluate(`${page}.querySelector('a[href^="https:"]').click()`); await sleep(150);
          assert.deepEqual(await evaluate("window.__webOpened"), ["https://example.com/memory"]);
          assert.equal(await evaluate("document.querySelector('[data-html-inline-preview] iframe').contentWindow.location.href"), "about:srcdoc");
          await shot(`${tag}-expanded`);
          await click("Large preview of memory-vs-chatgpt-claude.html"); await sleep(600);
          assert.equal(await evaluate("document.querySelector('[data-media-viewer=html] iframe')?.contentDocument?.querySelector('h1')?.textContent"), "Memory in Rem, ChatGPT and Claude");
          await shot(`${tag}-viewer`);
          await click("Close");
          // Fold removes the page again.
          await click("Fold memory-vs-chatgpt-claude.html"); await sleep(200);
          assert.equal(await evaluate("document.querySelectorAll('[data-html-inline-preview], .rem-msg iframe').length"), 0, "Fold removes the page");
        }
        if (scene === "gallery") {
          await sleep(600);
          const update = "document.querySelector('[data-message-id=update]')";
          const stream = "document.querySelector('.rem-stream')";
          await evaluate(`${update}.scrollIntoView({ block: 'center' })`); await sleep(200);
          await shot(tag);
          // The four pictures are one grid of equal tiles, the log is a row under it, and the two
          // files that have gone are grouped last instead of mixed in.
          const layout = await evaluate(`(() => {
            const message = ${update}, names = list => [...list].map(el => el.dataset.attachmentName);
            const grid = message.querySelector('[data-attachment-grid]'), rows = message.querySelector('[data-attachment-rows]'), gone = message.querySelector('[data-attachment-gone]');
            const sizes = [...grid.querySelectorAll('[data-attachment-thumb]')].map(el => { const box = el.getBoundingClientRect(); return Math.round(box.width) + 'x' + Math.round(box.height); });
            const after = (a, b) => Boolean(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING);
            return { pictures: names(grid.querySelectorAll('[data-attachment-name]')), sizes: [...new Set(sizes)].length, rows: names(rows.querySelectorAll('[data-attachment-name]')),
              gone: names(gone.querySelectorAll('[data-attachment-name]')), order: after(grid, rows) && after(rows, gone) };
          })()`);
          assert.deepEqual(layout, { pictures: ["chart.png", "pane-dark-380-report.png", "light-1440-report.png", "dark-980-report-expanded.png"], sizes: 1,
            rows: ["check-dev-87dd0bbc.log"], gone: ["proving-sandbox-base-cc743.tap", "proving-sandbox-after-87dd0.tap"], order: true }, `Attachment layout in ${tag}`);
          // Real clicks and keys, as a person would use the picture viewer.
          const realClick = async ([x, y]) => {
            for (const type of ["mouseDown", "mouseUp"]) await win.webContents.sendInputEvent({ type, x: Math.round(x), y: Math.round(y), button: "left", clickCount: 1 });
            await sleep(250);
          };
          const press = async keyCode => { for (const type of ["keyDown", "keyUp"]) await win.webContents.sendInputEvent({ type, keyCode }); await sleep(200); };
          const centerOf = selector => evaluate(`(() => { const box = document.querySelector(${JSON.stringify(selector)}).getBoundingClientRect(); return [box.left + box.width / 2, box.top + box.height / 2]; })()`);
          const viewer = "document.querySelector('[data-media-viewer=image]')";
          const position = () => evaluate(`${viewer}?.querySelector('[data-gallery-position]')?.textContent ?? null`);
          const shown = () => evaluate(`${viewer}?.querySelector('img')?.getAttribute('alt') ?? null`);
          await click("Preview chart.png"); await sleep(300);
          // The viewer covers the whole window, not just the message it was opened from.
          assert.deepEqual(await evaluate(`(() => { const box = ${viewer}.closest('[data-media-overlay]').getBoundingClientRect(); return [box.left, box.top, box.width === innerWidth, box.height === innerHeight]; })()`), [0, 0, true, true], `The viewer fills the window in ${tag}`);
          assert.equal(await position(), "1 of 4");
          await press("Right");
          assert.deepEqual([await position(), await shown()], ["2 of 4", "pane-dark-380-report.png"]);
          await press("Left"); await press("Left");
          assert.deepEqual([await position(), await shown()], ["4 of 4", "dark-980-report-expanded.png"], "Going back from the first picture wraps to the last");
          await realClick(await centerOf("[data-media-viewer=image] [aria-label='Next picture']"));
          assert.deepEqual([await position(), await shown()], ["1 of 4", "chart.png"], "Next on the last picture wraps to the first");
          // Clicking the picture itself keeps it open.
          await realClick(await centerOf("[data-media-viewer=image] img"));
          assert.equal(await position(), "1 of 4", "Clicking the picture keeps the viewer open");
          await shot(`${tag}-viewer`);
          // A click on the dark area outside the picture closes it and leaves the chat where it
          // was; a click in the message box then puts the cursor there, still without scrolling.
          const composer = await centerOf(".rem-composer textarea");
          const top = await evaluate(`${stream}.scrollTop`);
          await realClick([8, await evaluate("innerHeight") - 8]);
          assert.equal(await evaluate(`Boolean(${viewer})`), false, "A click outside the picture closes the viewer");
          assert.equal(await evaluate(`${stream}.scrollTop`), top, "Closing the viewer moved the chat");
          await realClick(composer);
          assert.equal(await evaluate("document.activeElement?.tagName"), "TEXTAREA");
          assert.equal(await evaluate(`${stream}.scrollTop`), top, "Clicking the message box scrolled the chat");
          // The chat moved on while a picture was open: closing it doesn't pull the chat back to it.
          await click("Preview light-1440-report.png"); await sleep(300);
          assert.equal(await position(), "3 of 4");
          await evaluate(`${stream}.scrollTop = 1e9`); await sleep(200);
          const end = await evaluate(`${stream}.scrollTop`);
          await press("Escape");
          assert.equal(await evaluate(`Boolean(${viewer})`), false, "Escape closes the viewer");
          assert.equal(await evaluate(`${stream}.scrollTop`), end, "Closing the viewer scrolled the chat back to the picture");
          await realClick(composer);
          assert.equal(await evaluate(`${stream}.scrollTop`), end, "Clicking the message box after closing the viewer scrolled the chat");
        }
        if (scene === "media") {
          await sleep(600);
          // The picture decodes and the video's first frame loads inline; the missing file says so.
          assert.equal(await evaluate("document.querySelector('.rem-media[data-kind=image] img')?.naturalWidth"), 640);
          assert.ok(await evaluate("document.querySelector('.rem-media[data-kind=video] video')?.readyState") >= 1, "Video poster loads");
          assert.match(await evaluate("document.querySelector('[data-message-id=reply] [data-attachment-gone]').textContent"), /No longer available.*gone\.png/);
          assert.match(await evaluate("document.querySelector('.rem-files').textContent"), /notes\.txt/);
          await shot(tag);
          await click("View chart.png larger");
          assert.equal(await evaluate("document.querySelector('[data-media-viewer=image] img')?.naturalWidth"), 640);
          await shot(`${tag}-viewer`);
          await evaluate("document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))"); await sleep(200);
          assert.equal(await evaluate("Boolean(document.querySelector('[data-media-viewer]'))"), false, "Escape closes the viewer");
          await click("Play demo.mp4"); await sleep(1500);
          assert.ok(await evaluate("document.querySelector('[data-media-viewer=video] video').currentTime") > 0.3, "The player starts playing");
          await shot(`${tag}-player`);
          await click("Close");
        }
      }
    }
  }
  // A 1920×1080 picture in a 640×480 window: zooming draws it wider than the window,
  // with real clicks, keys, wheel and drags, and Fit to window brings it back inside.
  if ((process.env.CAPTURE_ZOOM ?? "1") !== "0") {
    win.setContentSize(640, 480);
    await win.loadURL(`${base}?scene=zoom&media=${encodeURIComponent(JSON.stringify(zoomUrls))}`); await sleep(1200);
    assert.deepEqual(await evaluate("[innerWidth, innerHeight]"), [640, 480]);
    const send = async events => { for (const event of events) await win.webContents.sendInputEvent(event); await sleep(450); };
    const at = async selector => (await evaluate(`(() => { const box = document.querySelector(${JSON.stringify(selector)}).getBoundingClientRect(); return [Math.round(box.left + box.width / 2), Math.round(box.top + box.height / 2)]; })()`));
    const clickAt = ([x, y], clickCount = 1) => send(["mouseDown", "mouseUp"].map(type => ({ type, x, y, button: "left", clickCount })));
    const picture = "document.querySelector('[data-media-viewer=image] img')";
    const drawn = () => evaluate(`(() => { const img = ${picture}; const box = img.getBoundingClientRect(); const k = Math.min(box.width / img.naturalWidth, box.height / img.naturalHeight);
      return { width: Math.round(img.naturalWidth * k), left: Math.round(box.left + (box.width - img.naturalWidth * k) / 2), level: document.querySelector('[data-zoom-level]').textContent }; })()`);
    const open = () => evaluate("Boolean(document.querySelector('[data-media-viewer=image]'))");
    await click("View wide.png larger"); await sleep(600);
    assert.equal(await evaluate(`${picture}.naturalWidth`), 1920);
    const fitted = await drawn();
    assert.equal(fitted.level, "100%");
    assert.ok(fitted.width <= 640, `At fit the picture is inside the window: ${JSON.stringify(fitted)}`);
    for (const label of ["Zoom out", "Zoom in", "Fit to window"]) assert.equal(await evaluate(`document.querySelector('[data-media-viewer=image] [aria-label="${label}"]')?.tagName`), "BUTTON");
    fs.writeFileSync(path.join(out, "zoom-640-fit.png"), (await win.webContents.capturePage()).toPNG());
    // Zoom in twice with the button: wider than the window.
    const zoomIn = await at("[aria-label='Zoom in']");
    await clickAt(zoomIn); await clickAt(zoomIn);
    let zoomed = await drawn();
    assert.equal(zoomed.level, "156%");
    assert.ok(zoomed.width > 640, `Zoomed, the picture is wider than the window: ${JSON.stringify(zoomed)}`);
    fs.writeFileSync(path.join(out, "zoom-640-zoomed.png"), (await win.webContents.capturePage()).toPNG());
    // A drag moves it, and letting go on the picture doesn't close the viewer.
    const [cx, cy] = await at("[data-picture-frame]");
    assert.equal(await evaluate(`getComputedStyle(${picture}).cursor`), "grab");
    await send([{ type: "mouseDown", x: cx, y: cy, button: "left", clickCount: 1 }, { type: "mouseMove", x: cx + 40, y: cy, button: "left" }, { type: "mouseMove", x: cx + 80, y: cy, button: "left" }, { type: "mouseUp", x: cx + 80, y: cy, button: "left", clickCount: 1 }]);
    const moved = await drawn();
    assert.equal(await open(), true, "Dragging the picture keeps the viewer open");
    assert.ok(moved.left > zoomed.left + 40, `The drag moved the picture right: ${JSON.stringify([zoomed, moved])}`);
    // 0 fits it, a double-click zooms to 2.5× and back, and Ctrl+wheel zooms without zooming the page.
    await send(["keyDown", "char", "keyUp"].map(type => ({ type, keyCode: "0" })));
    assert.equal((await drawn()).level, "100%");
    await clickAt([cx, cy]); await clickAt([cx, cy], 2);
    assert.equal(await open(), true, "A double-click on the picture keeps the viewer open");
    zoomed = await drawn();
    assert.equal(zoomed.level, "250%");
    assert.ok(zoomed.width > 640);
    await send([{ type: "mouseWheel", x: cx, y: cy, deltaX: 0, deltaY: -240, modifiers: ["control"] }]);
    assert.ok(Number.parseInt((await drawn()).level, 10) < 250, "Ctrl+wheel down zooms out");
    assert.equal(win.webContents.getZoomFactor(), 1, "Ctrl+wheel zoomed the page instead of the picture");
    // Fit to window brings it back inside.
    await clickAt(await at("[aria-label='Fit to window']"));
    const back = await drawn();
    assert.equal(back.level, "100%");
    assert.ok(back.width <= 640 && back.left >= 0, `Fit to window brings the picture back inside: ${JSON.stringify(back)}`);
    fs.writeFileSync(path.join(out, "zoom-640-fit-again.png"), (await win.webContents.capturePage()).toPNG());
  }
  // An opened task fills the Rem sidebar, never the chat, at the narrowest and
  // widest sidebar, and the back arrow returns to every task.
  const sideOverflow = `(() => {
    const panel = document.querySelector('#sidebar-panel-rem').getBoundingClientRect();
    const name = e => (e.tagName.toLowerCase() + '.' + String(e.className?.baseVal ?? e.className).trim().split(/\\s+/).slice(0, 2).join('.')).slice(0, 60);
    const all = [...document.querySelectorAll('#sidebar-panel-rem *')].filter(e => !e.closest('.rem-menu'));
    const scrollers = all.filter(e => e.scrollWidth > e.clientWidth + 1 && ['auto', 'scroll'].includes(getComputedStyle(e).overflowX)).map(name);
    const outside = all.filter(e => { const box = e.getBoundingClientRect(); return box.width > 0 && box.height > 0 && (box.right > panel.right + 1 || box.left < panel.left - 1); })
      .filter((e, _, list) => !list.includes(e.parentElement)).map(name);
    return { scrollers, outside: outside.slice(0, 8) };
  })()`;
  for (const theme of (process.env.CAPTURE_THEMES || "light,dark").split(",")) {
    for (const width of (process.env.CAPTURE_SIDES || "240,420").split(",").map(Number)) {
      for (const scene of ["running", "blocked", "new"]) {
        win.setSize(1200, 900);
        await win.loadURL(`${base}?scene=${scene === "new" ? "busy" : scene}&side=${width}`); await sleep(900);
        await evaluate(`document.documentElement.classList.toggle('dark', ${theme === "dark"})`); await sleep(200);
        const tag = `side-${theme}-${width}-${scene}`;
        if (scene === "running") await openTask("Local-first sync engines");
        if (scene === "blocked") {
          await openTask("CSV export for Runs");
          // Long reasons stay readable at every sidebar width.
          await evaluate("document.querySelectorAll('.rem-check-more').forEach(b => b.click()); document.querySelectorAll('.rem-checks details').forEach(d => { d.open = true; })"); await sleep(150);
        }
        if (scene === "new") { await click("New task"); await click("Weekly", "[role=radio]"); }
        assert.equal(await evaluate("Boolean(document.querySelector('#sidebar-panel-rem .rem-sheet')) && !document.querySelector('.rem-home .rem-sheet')"), true, `${tag}: the task opens in the sidebar, not the chat`);
        assert.equal(await evaluate("document.querySelectorAll('.rem-task-row').length"), 0, `${tag}: the task replaces the list`);
        for (const top of [0, 1e9]) {
          await evaluate(`document.querySelector('.rem-sheet-scroll').scrollTop = ${top}`); await sleep(150);
          const found = await evaluate(sideOverflow);
          assert.deepEqual(found, { scrollers: [], outside: [] }, `${tag} spills sideways: ${JSON.stringify(found)}`);
          fs.writeFileSync(path.join(out, `${tag}-${top ? "end" : "top"}.png`), (await win.webContents.capturePage()).toPNG());
        }
        // The back arrow sits at the top left, like leaving a thread.
        const back = await evaluate("(() => { const header = document.querySelector('.rem-sheet-header').getBoundingClientRect(); const button = document.querySelector('[aria-label=\"Back to all tasks\"]').getBoundingClientRect(); return button.left - header.left < 16 && button.top - header.top < 16; })()");
        assert.equal(back, true, `${tag}: back arrow at the top left`);
        await click("Back to all tasks");
        assert.equal(await evaluate("document.querySelectorAll('.rem-task-row').length > 0 && !document.querySelector('.rem-sheet')"), true, `${tag}: back returns to every task`);
      }
      // Every Rem's Start/Stop self-work button in the narrow sidebar: its words, state and Rem's badge
      // stay inside the button, each on one line. "Stop self-work" used to break word by word past the
      // button's bottom edge beside "Waiting" and the Rem's badge.
      win.setSize(1200, 900);
      await win.loadURL(`${base}?scene=rems&side=${width}`); await sleep(900);
      await evaluate(`document.documentElement.classList.toggle('dark', ${theme === "dark"})`); await sleep(200);
      const toggles = await evaluate(`[...document.querySelectorAll('#sidebar-panel-rem .rem-self-work-toggle')].map(button => {
        const box = button.getBoundingClientRect();
        const parts = [...button.children].filter(part => part.getClientRects().length);
        return { label: button.textContent, parts: parts.length,
          spilled: parts.filter(part => { const r = part.getBoundingClientRect(); return r.top < box.top - .5 || r.bottom > box.bottom + .5 || r.left < box.left - .5 || r.right > box.right + .5; }).map(part => part.textContent),
          wrapped: parts.filter(part => part.getClientRects().length > 1 || part.getBoundingClientRect().height > 20).map(part => part.textContent) };
      })`);
      assert.ok(toggles.length >= 2, `side-${theme}-${width}-rems: every Rem has its self-work button: ${JSON.stringify(toggles)}`);
      for (const toggle of toggles) {
        assert.deepEqual({ spilled: toggle.spilled, wrapped: toggle.wrapped }, { spilled: [], wrapped: [] }, `side-${theme}-${width}-rems: "${toggle.label}" stays inside its button, each part on one line`);
      }
      fs.writeFileSync(path.join(out, `side-${theme}-${width}-rems-self-work.png`), (await win.webContents.capturePage()).toPNG());
    }
  }
  // Rem in a side pane never scrolls sideways: every scene at the narrowest
  // allowed pane width, the default width and the width from the user's report.
  // Code blocks and charts keep their own sideways scroll; nothing else may.
  const paneOverflow = `(() => {
    const pane = document.querySelector('[data-rem-pane]').getBoundingClientRect();
    const own = e => e.closest('pre, .rc-chart-scroll, [data-media-viewer], .rem-menu');
    const name = e => (e.tagName.toLowerCase() + '.' + String(e.className?.baseVal ?? e.className).trim().split(/\\s+/).slice(0, 2).join('.')).slice(0, 60);
    const all = [...document.querySelectorAll('[data-rem-pane] *')].filter(e => !own(e));
    const scrollers = all.filter(e => e.scrollWidth > e.clientWidth + 1 && ['auto', 'scroll'].includes(getComputedStyle(e).overflowX)).map(name);
    const outside = all.filter(e => { const box = e.getBoundingClientRect(); return box.width > 0 && box.height > 0 && (box.right > pane.right + 1 || box.left < pane.left - 1); })
      .filter((e, _, list) => !list.includes(e.parentElement)).map(name);
    // Content also stays inside its message column, so cards never spill past their edges.
    const spill = all.filter(e => { const body = e.parentElement?.closest('.rem-msg-body'); if (!body) return false; const box = e.getBoundingClientRect(); return box.width > 0 && box.right > body.getBoundingClientRect().right + 1; })
      .filter((e, _, list) => !list.includes(e.parentElement)).map(name);
    return { scrollers, outside: [...outside, ...spill].slice(0, 8) };
  })()`;
  for (const theme of (process.env.CAPTURE_THEMES || "light,dark").split(",")) {
    for (const width of (process.env.CAPTURE_PANES || "300,380,571").split(",").map(Number)) {
      for (const scene of (process.env.CAPTURE_PANE_SCENES || "busy,rems,replying,history,reply,media,attachments,empty,tickets,report,gallery,step").split(",")) {
        win.setSize(1440, 900);
        await win.loadURL(`${base}?scene=${scene}&pane=${width}${["media", "attachments", "gallery"].includes(scene) ? `&media=${encodeURIComponent(JSON.stringify(mediaUrls))}` : ""}`); await sleep(900);
        await evaluate(`document.documentElement.classList.toggle('dark', ${theme === "dark"})`); await sleep(200);
        // Expand every Details section so their contents are measured too.
        await evaluate("document.querySelectorAll('[data-rem-pane] details').forEach(d => { d.open = true; })"); await sleep(200);
        for (const top of [0, 1e9]) {
          await evaluate(`document.querySelector('.rem-stream').scrollTop = ${top}`); await sleep(150);
          const found = await evaluate(paneOverflow);
          assert.deepEqual(found, { scrollers: [], outside: [] }, `Rem side pane ${theme} ${width}px ${scene} scrolls sideways: ${JSON.stringify(found)}`);
        }
        if (scene === "gallery") { await evaluate("document.querySelector('[data-message-id=update]').scrollIntoView({ block: 'center' })"); await sleep(300); }
        if (scene === "tickets") {
          await evaluate("document.querySelector('[data-message-id=landed]').scrollIntoView()"); await sleep(150);
          assert.deepEqual(await evaluate(tableKeys), tableKeysExpected, `Table ticket keys in the ${width}px side pane`);
        }
        fs.writeFileSync(path.join(out, `pane-${theme}-${width}-${scene}.png`), (await win.webContents.capturePage()).toPNG());
        if (scene === "report") {
          // A saved report's page unfolds under its own row and fits the pane.
          await evaluate("document.querySelector('[data-message-id=finished] [data-html-preview-toggle]').click()"); await sleep(600);
          assert.equal(await evaluate("document.querySelector('[data-message-id=finished] [data-html-file-row=open] [data-html-inline-preview] iframe')?.contentDocument?.querySelector('h1')?.textContent"), "Memory in Rem, ChatGPT and Claude");
          await evaluate("document.querySelector('[data-message-id=finished] [data-html-file-row=open]').scrollIntoView({ block: 'start' })"); await sleep(150);
          assert.deepEqual(await evaluate(paneOverflow), { scrollers: [], outside: [] }, `Rem side pane ${theme} ${width}px opened report scrolls sideways`);
          fs.writeFileSync(path.join(out, `pane-${theme}-${width}-${scene}-open.png`), (await win.webContents.capturePage()).toPNG());
        }
      }
    }
  }
  assert.deepEqual(errors, []);
  console.log(`Rem home visual checks passed. Screenshots: ${out}`);
}
main().then(async () => { clearTimeout(timeout); await vite?.close(); win?.destroy(); app.exit(0); }).catch(async error => { console.error(error); clearTimeout(timeout); await vite?.close(); app.exit(1); });
