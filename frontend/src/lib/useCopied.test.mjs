import test from "node:test";
import assert from "node:assert/strict";
import { act, createElement as h } from "react";
import { createRoot } from "react-dom/client";
import { useCopied, writeClipboardText } from "./useCopied.js";

// A clock the test moves by hand, so it can see which timers are still pending.
function fakeClock() {
  let now = 0;
  let nextId = 1;
  const timers = new Map();
  return {
    setTimeout(callback, delay = 0) {
      const id = nextId++;
      timers.set(id, { at: now + delay, callback });
      return id;
    },
    clearTimeout(id) {
      timers.delete(id);
    },
    tick(ms) {
      now += ms;
      for (const [id, timer] of [...timers].sort((a, b) => a[1].at - b[1].at)) {
        if (timer.at > now) continue;
        timers.delete(id);
        timer.callback();
      }
    },
    pending: () => timers.size,
  };
}

// Swaps globals in for one test and puts the old ones back afterwards.
function withGlobals(t, values) {
  for (const [name, value] of Object.entries(values)) {
    const previous = Object.getOwnPropertyDescriptor(globalThis, name);
    Object.defineProperty(globalThis, name, { configurable: true, writable: true, value });
    t.after(() => {
      if (previous) Object.defineProperty(globalThis, name, previous);
      else delete globalThis[name];
    });
  }
}

// Renders useCopied in a real React root. react-dom needs a container and a window to
// render a component that draws nothing, but no document.
async function renderUseCopied(t, { clipboard, resetMs } = {}) {
  const clock = fakeClock();
  const noop = () => {};
  let root = null;
  // Registered before the globals, so it runs while they're still in place.
  t.after(() => act(() => root?.unmount()));
  withGlobals(t, {
    IS_REACT_ACT_ENVIRONMENT: true,
    window: { HTMLIFrameElement: class HTMLIFrameElement {} },
    navigator: { clipboard },
    setTimeout: clock.setTimeout,
    clearTimeout: clock.clearTimeout,
  });
  const container = { nodeType: 1, nodeName: "DIV", tagName: "DIV", addEventListener: noop, removeEventListener: noop, ownerDocument: { addEventListener: noop, removeEventListener: noop } };
  const view = { current: null };
  function Probe() {
    view.current = useCopied(resetMs === undefined ? undefined : { resetMs });
    return null;
  }
  root = createRoot(container);
  await act(async () => root.render(h(Probe)));
  return {
    clock,
    view,
    copy: async (...args) => {
      let result;
      await act(async () => { result = await view.current.copy(...args); });
      return result;
    },
    tick: (ms) => act(() => clock.tick(ms)),
    unmount: () => act(() => root.unmount()),
  };
}

function recordingClipboard() {
  const written = [];
  return { written, writeText: async (text) => { written.push(text); } };
}

test("copy sets copied to true and clears it after the delay, 1800 ms by default", async (t) => {
  const clipboard = recordingClipboard();
  const hook = await renderUseCopied(t, { clipboard });
  assert.equal(hook.view.current.copied, false);

  assert.equal(await hook.copy("hello"), true);
  assert.deepEqual(clipboard.written, ["hello"]);
  assert.equal(hook.view.current.copied, true);

  await hook.tick(1799);
  assert.equal(hook.view.current.copied, true);
  await hook.tick(1);
  assert.equal(hook.view.current.copied, false);
  assert.equal(hook.clock.pending(), 0);
});

test("copy sets copied to the key it's given, and a second copy restarts the delay", async (t) => {
  const hook = await renderUseCopied(t, { clipboard: recordingClipboard(), resetMs: 1400 });

  assert.equal(await hook.copy("/one", "/one"), true);
  assert.equal(hook.view.current.copied, "/one");
  await hook.tick(1000);
  assert.equal(await hook.copy("/two", "/two"), true);
  assert.equal(hook.view.current.copied, "/two");
  assert.equal(hook.clock.pending(), 1, "the first copy's timer is cancelled");

  await hook.tick(1000);
  assert.equal(hook.view.current.copied, "/two", "the first copy's reset doesn't clear the second");
  await hook.tick(400);
  assert.equal(hook.view.current.copied, false);
});

test("unmounting clears the pending reset timer", async (t) => {
  const hook = await renderUseCopied(t, { clipboard: recordingClipboard() });
  assert.equal(await hook.copy("hello"), true);
  assert.equal(hook.clock.pending(), 1);

  await hook.unmount();
  assert.equal(hook.clock.pending(), 0);
});

test("a refused write returns false and leaves copied unset", async (t) => {
  const clipboard = { writeText: async () => { throw new Error("Write permission denied."); } };
  const hook = await renderUseCopied(t, { clipboard });

  assert.equal(await hook.copy("hello", "/path"), false);
  assert.equal(hook.view.current.copied, false);
  assert.equal(hook.clock.pending(), 0);
});

test("without navigator.clipboard, the text is copied with a hidden textarea", async (t) => {
  const calls = [];
  let copyResult = true;
  const textarea = {
    value: "",
    style: {},
    setAttribute: (name) => calls.push(`setAttribute ${name}`),
    select: () => calls.push("select"),
    remove: () => calls.push("remove"),
  };
  withGlobals(t, {
    navigator: {},
    document: {
      body: { appendChild: (node) => calls.push(`append ${node.value}`) },
      createElement: (tag) => { calls.push(`create ${tag}`); return textarea; },
      execCommand: (command) => { calls.push(`exec ${command}`); return copyResult; },
    },
  });

  assert.equal(await writeClipboardText("details"), true);
  assert.deepEqual(calls, ["create textarea", "setAttribute readonly", "append details", "select", "exec copy", "remove"]);
  assert.equal(textarea.style.position, "fixed");

  copyResult = false;
  calls.length = 0;
  assert.equal(await writeClipboardText("details"), false);
  assert.equal(calls.at(-1), "remove", "the textarea is removed even when the copy fails");
});

test("a refused clipboard write falls back to the textarea, and fails without a document", async (t) => {
  const refusing = { writeText: async () => { throw new Error("Document is not focused."); } };
  withGlobals(t, { navigator: { clipboard: refusing }, document: undefined });
  assert.equal(await writeClipboardText("details"), false);
});
