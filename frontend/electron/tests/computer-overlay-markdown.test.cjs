// RT Computer Use's bar showed Rem's reply as one block of plain text, so a list of
// results with links ran together. computer-overlay-markdown.js turns the reply into a
// tree the bar builds with createElement and textContent; these tests check what the
// tree holds and that nothing unsafe gets through as a link or an image.
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { createOverlayMedia } = require("../computer-overlay-media.cjs");

// The bar loads the file as a classic script; run it the same way in its own context.
function loadMarkdown() {
  const context = { URL };
  context.globalThis = context;
  vm.createContext(context);
  vm.runInContext(fs.readFileSync(path.join(__dirname, "..", "computer-overlay-markdown.js"), "utf8"), context);
  // Copy across contexts so deepEqual compares plain objects and arrays.
  const { overlayBlocks, safeLink } = context.overlayMarkdown;
  return { overlayBlocks: text => JSON.parse(JSON.stringify(overlayBlocks(text))), safeLink };
}

const { overlayBlocks, safeLink } = loadMarkdown();
const text = value => ({ type: "text", text: value });

test("a reply's paragraphs, headings, lists, code, quotes and tables become blocks", () => {
  const blocks = overlayBlocks([
    "## Steam is ready",
    "",
    "It finished **updating** after *two minutes*.",
    "",
    "1. **Hades II** is `$19.99`",
    "2. Three updates:",
    "   - Celeste",
    "   - Hollow Knight",
    "",
    "> Close Steam when you're done.",
    "",
    "| Game | Price |",
    "| --- | ---: |",
    "| Hades II | $19.99 |",
    "",
    "```bash",
    "echo hi",
    "```",
    "---",
  ].join("\n"));
  assert.deepEqual(blocks.map(block => block.type), ["heading", "paragraph", "list", "quote", "table", "code", "rule"]);
  assert.deepEqual(blocks[0], { type: "heading", level: 2, children: [text("Steam is ready")] });
  assert.deepEqual(blocks[1].children, [text("It finished "), { type: "strong", children: [text("updating")] },
    text(" after "), { type: "em", children: [text("two minutes")] }, text(".")]);
  const [first, second] = blocks[2].items;
  assert.equal(blocks[2].ordered, true);
  assert.deepEqual(first[0].children.at(-1), { type: "code", text: "$19.99" });
  assert.deepEqual(second[1].items.map(item => item[0].children), [[text("Celeste")], [text("Hollow Knight")]]);
  assert.deepEqual(blocks[3].children[0].children, [text("Close Steam when you're done.")]);
  assert.deepEqual(blocks[4].head, [[text("Game")], [text("Price")]]);
  assert.deepEqual(blocks[4].rows, [[[text("Hades II")], [text("$19.99")]]]);
  assert.deepEqual(blocks[5], { type: "code", language: "bash", text: "echo hi" });
});

test("links keep only web and mail addresses, and markup stays text", () => {
  const [paragraph] = overlayBlocks("See [the store](https://store.steampowered.com/app/1), <https://example.com/a>, "
    + "www.example.org/b, [bad](javascript:alert(1)), [file](file:///etc/passwd), [local](../notes.md), "
    + "[mail](mailto:support@raticode.dev) and <img src=x onerror=alert(1)>.");
  const links = paragraph.children.filter(node => node.type === "link").map(node => node.url);
  assert.deepEqual(links, ["https://store.steampowered.com/app/1", "https://example.com/a", "https://www.example.org/b",
    "mailto:support@raticode.dev"]);
  const shown = JSON.stringify(paragraph);
  assert.ok(shown.includes("<img src=x onerror=alert(1)>"), "raw HTML is literal text");
  assert.ok(!shown.includes("javascript:") && !shown.includes("file:"), "refused addresses don't appear at all");
  for (const url of ["javascript:alert(1)", "JaVaScRiPt:alert(1)", "data:text/html,x", "file:///etc/passwd", "vbscript:x",
    "https://user:pass@example.com/", "https://exa‮mple.com", "/relative", "", "x".repeat(3000)]) {
    assert.equal(safeLink(url), "", url);
  }
  assert.equal(safeLink("//example.com/x"), "https://example.com/x");
});

test("images keep only web addresses and YouTube links add one card each", () => {
  const blocks = overlayBlocks("![Cover art](https://cdn.example.com/cover.jpg) ![x](data:image/png;base64,AAAA) "
    + "![y](javascript:alert(1))\n\nTrailer: https://www.youtube.com/watch?v=dQw4w9WgXcQ and "
    + "[again](https://youtu.be/dQw4w9WgXcQ), plus https://www.youtube.com/shorts/aaaaaaaaaaa and "
    + "https://music.youtube.com/watch?v=bbbbbbbbbbb.");
  const images = blocks[0].children.filter(node => node.type === "image");
  assert.deepEqual(images, [{ type: "image", url: "https://cdn.example.com/cover.jpg", alt: "Cover art" }]);
  const videos = blocks.filter(block => block.type === "video");
  assert.deepEqual(videos, [
    { type: "video", id: "dQw4w9WgXcQ", url: "https://www.youtube.com/watch?v=dQw4w9WgXcQ" },
    { type: "video", id: "aaaaaaaaaaa", url: "https://www.youtube.com/watch?v=aaaaaaaaaaa" },
  ], "one card per video, at most two");
});

test("snake_case, stray stars and deep nesting stay readable", () => {
  const [paragraph] = overlayBlocks("Use my_file_name.txt, 2 * 3 * 4 and https://example.com/a_b_c.");
  assert.equal(paragraph.children.filter(node => node.type === "em").length, 0);
  assert.equal(paragraph.children.find(node => node.type === "link").url, "https://example.com/a_b_c");
  const deep = overlayBlocks(`${"> ".repeat(40)}deep\n\n${"[".repeat(200)}x${"]".repeat(200)}`);
  assert.ok(JSON.stringify(deep).includes("deep"));
  assert.ok(overlayBlocks("a".repeat(20_000)).length >= 1);
  assert.equal(JSON.stringify(overlayBlocks("b".repeat(20_000))).match(/b/g).length, 8000, "the bar shows the first 8,000 characters");
});

test("the main process loads only web images and YouTube previews, through the backend", async () => {
  const requests = [];
  const png = Buffer.from("png").toString("base64");
  let fail = true;
  const media = createOverlayMedia({
    async request(method, address) {
      requests.push([method, address]);
      if (address.startsWith("/api/media-image")) {
        if (fail) { fail = false; throw new Error("offline"); }
        return { image: { mime: "image/png", data: png } };
      }
      return { preview: { title: "Never Gonna Give You Up", image: `data:image/jpeg;base64,${png}` } };
    },
  });
  for (const [kind, url] of [["image", "javascript:alert(1)"], ["image", "file:///etc/passwd"], ["video", "https://example.com/"],
    ["preview", "https://example.com/page"], ["image", "https://user:pw@example.com/a.png"]]) {
    assert.equal(media.load(kind, url), null, `${kind} ${url}`);
  }
  assert.deepEqual(requests, []);
  const url = "https://cdn.example.com/cover.png";
  assert.deepEqual(await media.load("image", url), { kind: "image", url, image: "" }, "a failed load shows the fallback");
  assert.deepEqual(await media.load("image", url), { kind: "image", url, image: `data:image/png;base64,${png}` }, "a later click tries again");
  await media.load("image", url);
  assert.equal(requests.length, 2, "a loaded image is kept");
  assert.equal(requests[0][1], `/api/media-image?url=${encodeURIComponent(url)}`);
  const video = "https://www.youtube.com/watch?v=dQw4w9WgXcQ";
  assert.deepEqual(await media.load("preview", video),
    { kind: "preview", url: video, title: "Never Gonna Give You Up", image: `data:image/jpeg;base64,${png}` });
  assert.equal(requests.at(-1)[1], `/api/link-preview?url=${encodeURIComponent(video)}`);
});

test("a preview's image must be a data: image the bar can show", async () => {
  const media = createOverlayMedia({
    async request() { return { preview: { title: "x".repeat(500), image: "https://tracker.example.com/pixel.gif" } }; },
  });
  const result = await media.load("preview", "https://youtu.be/dQw4w9WgXcQ");
  assert.equal(result.image, "");
  assert.equal(result.title.length, 200);
});
