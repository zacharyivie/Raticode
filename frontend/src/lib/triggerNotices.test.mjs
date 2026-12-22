import test from "node:test";
import assert from "node:assert/strict";
import { setBackgroundNotices } from "./backgroundNotices.js";
import { postNotices, startTriggerNotices } from "./triggerNotices.js";

// A desktop with notifications allowed and the Raticode window in the background.
function backgroundDesktop() {
  const shown = [];
  const logged = [];
  const saved = { Notification: globalThis.Notification, document: globalThis.document, window: globalThis.window };
  globalThis.Notification = class {
    static permission = "granted";
    constructor(title, options) { this.title = title; this.options = options; shown.push(this); }
  };
  globalThis.document = { hasFocus: () => false };
  globalThis.window = { goferDesktop: { developer: { log: async message => { logged.push(message); } } } };
  setBackgroundNotices(true);
  return {
    shown,
    logged,
    restore() { Object.assign(globalThis, saved); },
  };
}

const SOCIAL = { id: "workflow-12", kind: "workflow", reason: "workflow", source: "social", title: "LinkedIn post due: Publish", body: "Zed's profile", workflow_id: "", workflow_name: "Posts", run_id: "" };

test("a Posts alert shows one background notice of kind post, and clicking it opens Posts", async () => {
  const desktop = backgroundDesktop();
  const reads = [
    { cursor: "c1.0.0.-.11", notices: [], more: false },
    { cursor: "c1.0.0.-.12", more: false, notices: [SOCIAL] },
    // The same alert read again (another window's cursor, a retried read) shows once.
    { cursor: "c1.0.0.-.12", more: false, notices: [SOCIAL] },
  ];
  let read;
  let posts = 0;
  const workflows = [];
  const stop = startTriggerNotices({
    open: request => workflows.push(request),
    openPosts: () => { posts += 1; },
    load: async () => reads.shift(),
    poll: refresh => { read = refresh; return () => {}; },
  });
  try {
    await read();
    assert.equal(desktop.shown.length, 0, "nothing from before the app started shows");
    await read();
    await read();
    assert.deepEqual(desktop.shown.map(n => [n.title, n.options.body]), [["LinkedIn post due: Publish", "Zed's profile"]]);
    await Promise.resolve();
    assert.deepEqual(desktop.logged, ["Showed a background notice: post"]);
    desktop.shown[0].onclick();
    assert.equal(posts, 1);
    assert.deepEqual(workflows, [], "a Posts alert names no workflow to open");
  } finally {
    stop();
    desktop.restore();
  }
});

test("only alerts from Posts become post notices", () => {
  const notification = { ...SOCIAL, id: "workflow-13", source: "notification", workflow_id: "build" };
  const trigger = { ...SOCIAL, id: "workflow-14", source: "trigger_approval", workflow_id: "digest" };
  assert.deepEqual(postNotices([SOCIAL, notification, trigger, { ...SOCIAL, id: "workflow-15", title: "" }, null]), [
    { id: "workflow-12", title: "LinkedIn post due: Publish", body: "Zed's profile" },
  ]);
  assert.deepEqual(postNotices(undefined), []);
});
