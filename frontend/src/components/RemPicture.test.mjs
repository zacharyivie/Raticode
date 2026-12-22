import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { createRequire } from "node:module";
import path from "node:path";
import { test } from "node:test";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { createServer } from "vite";

const { testViteCacheDir } = createRequire(import.meta.url)("../../electron/tests/test-vite-cache.cjs");
const colours = ["teal", "amber", "rose", "violet", "lime", "sky", "coral", "slate"];
const parts = { version: 1, face: "curious", ears: "folded", fur: "amber", background: "sky" };

test("Rem pictures use saved layers in badges, chat and settings and keep the working indicator and legacy sprite", async t => {
  const vite = await createServer({
    configLoader: "runner",
    appType: "custom",
    cacheDir: testViteCacheDir("rem-picture"),
    root: path.resolve(import.meta.dirname, "../.."),
    optimizeDeps: { noDiscovery: true, include: [] },
    server: { hmr: false, ws: false, middlewareMode: true, watch: null },
  });
  t.after(() => vite.close());
  const { default: Picture } = await vite.ssrLoadModule("/src/components/RemPicture.jsx");
  const { default: Strip, RemBadge } = await vite.ssrLoadModule("/src/components/RemStrip.jsx");
  const rem = { id: "pax", name: "Pax", picture: "amber", picture_parts: parts };
  const render = (component, props) => renderToStaticMarkup(React.createElement(component, props));
  assert.match(render(RemBadge, { rem }), /width:11px;height:11px.*<canvas/);
  const strip = render(Strip, { rems: [rem], working: { pax: 2 } });
  assert.match(strip, /Pax, working on 2 things/);
  assert.match(strip, /data-busy="true".*--rem-skin:#8a6d44.*<canvas.*rem-strip-count.*>2</);
  for (const size of [20, 24, 26, 30, 44]) {
    assert.match(render(Picture, { rem, size }), new RegExp(`width:${size}px;height:${size}px.*<canvas`));
  }
  for (const picture_parts of [undefined, { ...parts, version: 2 }, { ...parts, ears: "other" }, { ...parts, fur: "constructor" }]) {
    const html = render(Picture, { rem: { ...rem, picture_parts } });
    assert.match(html, /<img .*indigo-android-open-face-128.png.*hue-rotate\(160deg\)/);
    assert.doesNotMatch(html, /<canvas/);
  }
  const { RemProfile } = await vite.ssrLoadModule("/src/components/RemsSettings.jsx");
  const profile = render(RemProfile, { rem, view: { pictures: colours, rems: [rem], accounts: [], defaults: {} } });
  assert.equal(profile.match(/<canvas/g)?.length, 8);
});

test("faces and ears are symmetric, outlined in the fur's own colour and easy to tell apart", async () => {
  const { picturePixels } = await import("../lib/remPicture.js");
  const { default: art } = await import("../../../mobile/android/app/src/main/res/raw/rem_picture_layers.json", { with: { type: "json" } });
  const mirrored = rows => rows.every(row => row === [...row].reverse().join(""));
  assert.ok(mirrored(art.head), "head");
  for (const [ears, rows] of Object.entries(art.ears)) assert.ok(mirrored(rows), `${ears} ears`);

  // The head's outline takes its colour from the fur, never one dark ink for all.
  const rgb = hex => [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16));
  const distance = (a, b) => Math.hypot(...a.map((value, i) => value - b[i]));
  const outlines = colours.map(fur => {
    const { size, pixels } = picturePixels({ version: 1, face: "cheerful", ears: "round", fur, background: "sky" });
    const back = pixels.slice(20 * size * 4, 20 * size * 4 + 3);
    for (let x = 0; x < size; x++) {
      const pixel = [...pixels.slice((20 * size + x) * 4, (20 * size + x) * 4 + 3)];
      if (distance(pixel, [...back]) > 0) return pixel;
    }
  });
  assert.equal(new Set(outlines.map(String)).size, colours.length);
  const hue = ([r, g, b]) => {
    const max = Math.max(r, g, b), d = max - Math.min(r, g, b);
    const h = max === r ? (g - b) / d : max === g ? (b - r) / d + 2 : (r - g) / d + 4;
    return (h * 60 + 360) % 360;
  };
  outlines.forEach((outline, i) => {
    const turn = Math.abs(hue(outline) - hue(rgb(art.fur[colours[i]].f)));
    assert.ok(Math.min(turn, 360 - turn) < 15, `${colours[i]} outline follows its fur`);
  });

  // Ear outlines beside the head, and the marks of each face, overlap little.
  const marks = (rows, skip = new Set()) => new Set(rows.flatMap((row, y) => [...row].flatMap((symbol, x) =>
    symbol === "." || symbol === "p" || skip.has(`${x},${y}`) ? [] : [`${x},${y}`])));
  const head = marks(art.head);
  const overlap = (a, b) => [...a].filter(point => b.has(point)).length / new Set([...a, ...b]).size;
  const pairs = group => Object.keys(group).flatMap((a, i, keys) => keys.slice(i + 1).map(b => [a, b]));
  for (const [a, b] of pairs(art.ears)) {
    assert.ok(overlap(marks(art.ears[a], head), marks(art.ears[b], head)) < 0.65, `${a} and ${b} ears look alike`);
  }
  for (const [a, b] of pairs(art.face)) {
    assert.ok(overlap(marks(art.face[a]), marks(art.face[b])) < 0.45, `${a} and ${b} faces look alike`);
  }
  // Brows, eyes and mouths sit on clear fur, never against the head's outline.
  for (const [face, rows] of Object.entries(art.face)) {
    rows.forEach((row, y) => [...row].forEach((symbol, x) => {
      if (symbol === ".") return;
      for (const [dx, dy] of [[-1, -1], [0, -1], [1, -1], [-1, 0], [1, 0], [-1, 1], [0, 1], [1, 1]]) {
        assert.notEqual(art.head[y + dy]?.[x + dx], "o", `${face} face touches the outline at ${x},${y}`);
      }
    }));
  }
  // Open eyes have a highlight; the sleepy face's eyes are closed.
  assert.deepEqual(Object.keys(art.face).filter(face => art.face[face].some(row => row.includes("w"))), ["cheerful", "curious"]);
});

test("all nine face and ear combinations fit in the circle with independent fur and background colours", async () => {
  const { picturePixels } = await import("../lib/remPicture.js");
  const digest = createHash("sha256");
  const pictures = new Set();
  for (const face of ["cheerful", "sleepy", "curious"]) {
    for (const ears of ["round", "pointed", "folded"]) {
      const foreheads = new Map();
      const backgrounds = new Map();
      for (const fur of colours) {
        for (const background of colours) {
          const { size, pixels } = picturePixels({ version: 1, face, ears, fur, background });
          const rgb = new Uint32Array(pixels.buffer);
          const back = rgb[0];
          const forehead = rgb[13 * size + 16];
          if (background === colours[0]) foreheads.set(fur, forehead);
          else assert.equal(foreheads.get(fur), forehead);
          if (fur === colours[0]) backgrounds.set(background, back);
          else assert.equal(backgrounds.get(background), back);
          const xs = [], ys = [];
          rgb.forEach((colour, i) => {
            if (colour === back) return;
            const x = i % size, y = Math.floor(i / size);
            xs.push(x);
            ys.push(y);
            // The farthest corner of the pixel must also be inside the circle.
            const edge = value => Math.abs(value + 0.5 - size / 2) + 0.5;
            assert.ok(Math.hypot(edge(x), edge(y)) <= size / 2, `${face} ${ears} clipped at ${x},${y}`);
          });
          assert.equal(Math.min(...xs) + Math.max(...xs), size - 1);
          assert.ok(Math.abs(Math.min(...ys) + Math.max(...ys) + 1 - size) <= 3);
          pictures.add(createHash("sha256").update(pixels).digest("hex"));
          digest.update(pixels);
        }
      }
      assert.equal(new Set(foreheads.values()).size, 8);
      assert.equal(new Set(backgrounds.values()).size, 8);
    }
  }
  assert.equal(pictures.size, 576);
  // Same RGBA bytes and order as RemPictureLayersUiTest on Android.
  assert.equal(digest.digest("hex"), "1c007f9cf0bbc6a36bc883c13533bec59c4d1a5bf0b90f4d51599cda07222351");
});
