import assert from "node:assert/strict";
import { createRequire } from "node:module";
import path from "node:path";
import { test } from "node:test";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { createServer } from "vite";

const { testViteCacheDir } = createRequire(import.meta.url)("../../electron/tests/test-vite-cache.cjs");

// Listening for the wake word is the normal state, so it wears the brand colour and
// never the red or amber of a problem. A paused wake word still shows as a warning.
test("the wake word chip looks normal while listening and still warns when paused", async t => {
  const vite = await createServer({
    configLoader: "runner",
    appType: "custom",
    cacheDir: testViteCacheDir("computer-wake-chip"),
    root: path.resolve(import.meta.dirname, "../.."),
    optimizeDeps: { noDiscovery: true, include: [] },
    server: { hmr: false, ws: false, middlewareMode: true, watch: null },
  });
  t.after(() => vite.close());
  const { ComputerWakeChip } = await vite.ssrLoadModule("/src/components/ComputerVoice.jsx");
  const render = state => renderToStaticMarkup(React.createElement(ComputerWakeChip, { state, onOpenSettings() {} }));
  const errorColours = /\b(?:[a-z]+:)?(?:bg|border|text)-(?:red|rose|amber|orange)-/;

  const listening = render({ wakeWord: "Computer", error: "" });
  assert.match(listening, /data-computer-wake="listening"/);
  assert.match(listening, /role="status"/);
  assert.match(listening, /Listening for “Computer”/);
  assert.doesNotMatch(listening, errorColours, "listening isn't drawn as an error");
  assert.match(listening, /border-brand\/30/);
  assert.match(listening, /bg-brand\/10/);
  assert.match(listening, /text-brand/, "the microphone keeps the brand colour so the chip is easy to spot");

  const paused = render({ wakeWord: "Computer", error: "No microphone" });
  assert.match(paused, /data-computer-wake="error"/);
  assert.match(paused, /Wake word paused: No microphone/);
  assert.match(paused, /border-amber-300 bg-amber-50/, "a paused wake word still shows as a warning");
  assert.doesNotMatch(paused, /bg-brand\/10/);
});
