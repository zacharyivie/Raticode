import assert from "node:assert/strict";
import test from "node:test";
import { previewMode } from "./fileKinds.js";
import { guardHtmlPreviewFrame, HTML_PREVIEW_POLICY, HTML_PREVIEW_SANDBOX, htmlPreviewDocument, htmlPreviewLink, htmlPreviewText, htmlPreviewTitle, htmlWithNearbyPictures, nearbyPicturePath, nearbyPicturesNote } from "./htmlPreview.js";

test("HTML attachments preview as pages, not as their source", () => {
  for (const name of ["report.html", "Report.HTM", "/home/me/reports/rem/summary.html"]) assert.equal(previewMode(name), "html", name);
  assert.equal(previewMode("page", "text/html"), "html");
  assert.equal(previewMode("page", "text/html; charset=utf-8"), "html");
  // Other markup and code still show as text.
  for (const name of ["app.vue", "style.css", "feed.xml", "notes.md"]) assert.equal(previewMode(name), "text", name);
});

test("the preview frame runs no scripts and the page gets the offline policy first", () => {
  // Only the origin, so the app can catch link clicks; no scripts, forms, pop-ups or navigation.
  assert.equal(HTML_PREVIEW_SANDBOX, "allow-same-origin");
  assert.doesNotMatch(HTML_PREVIEW_SANDBOX, /allow-scripts|allow-forms|allow-popups|allow-top-navigation/);
  assert.match(HTML_PREVIEW_POLICY, /default-src 'none'/);
  assert.doesNotMatch(HTML_PREVIEW_POLICY, /script-src|connect-src|https?:/);

  const page = htmlPreviewDocument("<!DOCTYPE html>\n<html><head><title>R</title><meta http-equiv=\"refresh\" content=\"0;url=https://example.com\"></head><body>Hi</body></html>");
  // The doctype stays first, so the page keeps its layout, and the policy comes right after it.
  assert.match(page, /^<!DOCTYPE html><meta http-equiv="Content-Security-Policy" content="default-src 'none';/);
  assert.doesNotMatch(page, /refresh/i, "a page can't move its frame on a timer");
  assert.doesNotMatch(htmlPreviewDocument("<p>a</p><script>alert(1)</script><SCRIPT src=x.js></SCRIPT ><p>b</p>"), /script|alert/i);
  assert.match(page, /<body>Hi<\/body>/);
  // Without a doctype the policy is simply first.
  assert.match(htmlPreviewDocument("<p>Plain</p>"), /^<meta http-equiv="Content-Security-Policy"[^>]*><meta name="referrer" content="no-referrer"><p>Plain<\/p>$/);
  assert.match(htmlPreviewDocument("<!-- saved by Rem -->\n<!doctype html><p>x"), /^<!-- saved by Rem -->\n<!doctype html><meta http-equiv="Content-Security-Policy"/);
});

test("a page's title names its preview", () => {
  assert.equal(htmlPreviewTitle("<html><head><title>\n  Memory in Rem &amp; Claude &#8212; report </title>"), "Memory in Rem & Claude — report");
  assert.equal(htmlPreviewTitle("<p>No title</p>"), "");
});

test("binary files are not drawn as pages, and long ones stop at the limit", () => {
  assert.equal(htmlPreviewText(new Uint8Array([60, 0, 62])), null);
  assert.deepEqual(htmlPreviewText(new TextEncoder().encode("<p>abcdef</p>"), 6), { html: "<p>abc", truncated: true });
});

test("links in a preview open outside it: websites in the Browser, files in the editor", () => {
  const file = "/home/me/reports/summary.html";
  assert.deepEqual(htmlPreviewLink("#findings", file), { kind: "anchor", id: "findings" });
  assert.deepEqual(htmlPreviewLink("https://raticode.dev/docs", file), { kind: "web", url: "https://raticode.dev/docs" });
  assert.deepEqual(htmlPreviewLink("details/part-2.html#top", file), { kind: "file", path: "/home/me/reports/details/part-2.html" });
  assert.deepEqual(htmlPreviewLink("../notes.md", file), { kind: "file", path: "/home/me/notes.md" });
  assert.deepEqual(htmlPreviewLink("file:///home/me/data.csv", file), { kind: "file", path: "/home/me/data.csv" });
  // Nothing that runs code or has no place to resolve from.
  for (const href of ["javascript:alert(1)", "data:text/html,<script>1</script>", "//example.com/x", "", "vbscript:x"]) assert.equal(htmlPreviewLink(href, file), null, href);
  assert.equal(htmlPreviewLink("part-2.html", ""), null);
});

// A small stand-in for a frame's document: elements with parents and attributes, and
// capture listeners the guard adds.
function fakeFrame(ids = {}) {
  const listeners = {};
  const document = {
    body: { scrollIntoView() { document.scrolled = "body"; } },
    addEventListener: (type, listener, capture) => { assert.equal(capture, true); listeners[type] = listener; },
    removeEventListener: type => { delete listeners[type]; },
    getElementById: id => ids[id] ? { scrollIntoView: () => { document.scrolled = id; } } : null,
    getElementsByName: () => [],
  };
  const element = (localName, attributes = {}, parentNode = document) => ({ localName, parentNode, getAttribute: name => attributes[name] ?? null });
  const fire = (type, target, extra = {}) => {
    const event = { type, target, button: 0, defaultPrevented: false, preventDefault() { this.defaultPrevented = true; }, stopPropagation() {}, ...extra };
    listeners[type]?.(event);
    return event;
  };
  return { frame: { contentDocument: document }, document, element, fire, listeners };
}

test("the guard stops every link click in the frame and hands it on", () => {
  const opened = [];
  const { frame, document, element, fire, listeners } = fakeFrame({ findings: true });
  const release = guardHtmlPreviewFrame(frame, { filePath: "/r/summary.html", onOpen: target => opened.push(target) });

  // A click on text inside a link counts as the link.
  const web = element("a", { href: "https://example.com/a" });
  const click = fire("click", element("span", {}, web));
  assert.equal(click.defaultPrevented, true, "the frame never follows the link itself");
  assert.deepEqual(opened, [{ kind: "web", url: "https://example.com/a" }]);

  fire("click", element("a", { href: "#findings" }));
  assert.equal(document.scrolled, "findings");
  fire("auxclick", element("a", { href: "other.html" }), { button: 1 });
  assert.deepEqual(opened.at(-1), { kind: "file", path: "/r/other.html" });
  assert.equal(fire("click", element("a", { href: "javascript:alert(1)" })).defaultPrevented, true);
  assert.equal(opened.length, 2, "a script link opens nothing");
  assert.equal(fire("submit", element("form")).defaultPrevented, true);
  // Clicks outside links are left alone.
  assert.equal(fire("click", element("p")).defaultPrevented, false);

  release();
  assert.deepEqual(Object.keys(listeners), []);
  // A frame the app can't read is left alone rather than failing.
  assert.equal(typeof guardHtmlPreviewFrame({ get contentDocument() { throw new Error("cross-origin"); } }, {}), "function");
});

test("pictures in a page's own folder become data: URIs, and nothing outside it is read", async () => {
  const png = Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]).toString("base64");
  const reads = [];
  const read = async (path, folder) => { reads.push([path, folder]); return { data: png }; };
  const html = [
    "<p>Shots</p>",
    "<img alt=\"first\" src=\"shots/a.png\">",
    "<IMG SRC='./shots/a.png?v=2#top' width=10>",
    "<img src=\"../x.png\">",
    "<img src=\"/etc/x.png\">",
    "<img src=\"shots/b.svg\">",
    "<img src=\"https://example.com/c.png\">",
    "<img src=\"data:image/png;base64,AAAA\">",
    "<img src=\"shots/../../y.png\"><img data-src=\"shots/z.png\">",
  ].join("");
  const { html: shown, left } = await htmlWithNearbyPictures(html, "/r/report.html", read);
  assert.equal(left, 0);
  // Read once, from the page's own folder, with that folder as the limit.
  assert.deepEqual(reads, [["/r/shots/a.png", "/r"]]);
  assert.ok(shown.includes(`<img alt="first" src="data:image/png;base64,${png}">`));
  assert.ok(shown.includes(`<IMG src="data:image/png;base64,${png}" width=10>`));
  for (const kept of ["<img src=\"../x.png\">", "<img src=\"/etc/x.png\">", "<img src=\"shots/b.svg\">", "<img src=\"https://example.com/c.png\">", "<img src=\"data:image/png;base64,AAAA\">", "<img src=\"shots/../../y.png\">", "<img data-src=\"shots/z.png\">"]) {
    assert.ok(shown.includes(kept), kept);
  }
  // The policy is unchanged: data: pictures are all a page may show.
  assert.match(HTML_PREVIEW_POLICY, /img-src data:;/);
});

test("nearby picture paths stay inside the page's folder and keep to picture types", () => {
  assert.equal(nearbyPicturePath("shots/a.png"), "shots/a.png");
  assert.equal(nearbyPicturePath("a/b/../c.JPG"), "a/c.JPG");
  assert.equal(nearbyPicturePath("my%20shot.webp"), "my shot.webp");
  assert.equal(nearbyPicturePath("shots/a.png&#63;x=1"), "shots/a.png");
  assert.equal(nearbyPicturePath("shots\\a.gif"), "shots/a.gif");
  for (const value of ["../x.png", "%2E%2E/x.png", "/etc/x.png", "\\\\host\\x.png", "//host/x.png", "C:\\x.png", "file:///x.png",
    "https://example.com/x.png", "shots/b.svg", "shots/a.png.html", "shots", "", "a.png:stream", "%2Fetc%2Fx.png", "%zz.png"]) {
    assert.equal(nearbyPicturePath(value), "", value);
  }
});

test("a page's pictures stop at 60 and 40 MB, and the ones left out are counted", async () => {
  const many = Array.from({ length: 62 }, (_, index) => `<img src="p${index}.png">`).join("");
  const reads = [];
  const small = await htmlWithNearbyPictures(many, "C:\\r\\report.html", async path => { reads.push(path); return { data: "AAAA" }; });
  assert.equal(reads.length, 60);
  assert.equal(reads[0], "C:\\r\\p0.png");
  assert.equal(small.left, 2);
  assert.equal((small.html.match(/data:image\/png/g) || []).length, 60);

  // 15 MB each: two fit under 40 MB, the third and an over-size one are left out, a missing one isn't counted.
  const big = "A".repeat(20 * 1024 * 1024);
  const answers = { "/r/a.png": { data: big }, "/r/b.png": { data: big }, "/r/c.png": { data: big }, "/r/huge.png": { tooLarge: true }, "/r/gone.png": null };
  const page = await htmlWithNearbyPictures(Object.keys(answers).map(path => `<img src="${path.slice(3)}">`).join(""), "/r/report.html", async path => {
    if (path === "/r/gone.png") throw new Error("ENOENT");
    return answers[path];
  });
  assert.equal(page.left, 2);
  assert.equal((page.html.match(/data:image\/png/g) || []).length, 2);
  assert.ok(page.html.includes("<img src=\"c.png\">"));
  assert.equal(nearbyPicturesNote(page.left), "2 pictures next to this page aren't shown here. Open shows them.");
  assert.equal(nearbyPicturesNote(1), "1 picture next to this page isn't shown here. Open shows it.");
  assert.equal(nearbyPicturesNote(0), "");

  // A page with no file of its own, such as one picked in the composer, reads nothing.
  assert.deepEqual(await htmlWithNearbyPictures("<img src=\"a.png\">", "", () => assert.fail("no read")), { html: "<img src=\"a.png\">", left: 0 });
});

test("unclosed <img tags can't stall the preview, and the tags before them still show", async () => {
  const png = Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]).toString("base64");
  const reads = [];
  const read = async (path) => { reads.push(path); return { data: png }; };
  const good = "<img alt='a > b' src=\"shots/a.png\">";
  // An agent-written page of unclosed tags: a regex that tried each one to the end of the
  // page took seconds here, on the app's main thread, and minutes at the 5 MB limit.
  const flood = "<img a".repeat(60000);
  const started = performance.now();
  const { html: shown } = await htmlWithNearbyPictures(`${good}${flood}`, "/r/report.html", read);
  assert.ok(performance.now() - started < 1000, `took ${performance.now() - started} ms`);
  assert.deepEqual(reads, ["/r/shots/a.png"]);
  assert.ok(shown.startsWith(`<img alt='a > b' src="data:image/png;base64,${png}">`));
  assert.ok(shown.endsWith(flood));
  // An unclosed quote reads to the end like the browser reads it, so no later tag counts.
  reads.length = 0;
  await htmlWithNearbyPictures(`<img alt="x ${"<img src=shots/b.png>".repeat(3)}`, "/r/report.html", read);
  assert.deepEqual(reads, []);
  // A tag named like img but longer isn't an <img>.
  await htmlWithNearbyPictures("<imgx src=shots/c.png><img src=shots/d.png>", "/r/report.html", read);
  assert.deepEqual(reads, ["/r/shots/d.png"]);
});
