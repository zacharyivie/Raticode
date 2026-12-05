require("./test-tmp.cjs");
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { createBrowserStore, historyKey } = require("../browser-store.cjs");

const DAY = 24 * 60 * 60 * 1000;

// Opens stores in a new temp folder. When the test ends, every store it opened writes
// its pending saves first, so a late save can't recreate the folder after it is removed.
function storeAt(t, time = { value: 10 * DAY }) {
  const directory = fs.mkdtempSync(path.join(os.tmpdir(), "browser-store-"));
  const stores = [];
  const open = (options) => {
    const store = createBrowserStore(directory, options);
    stores.push(store);
    return store;
  };
  t.after(() => {
    for (const store of stores) store.flush();
    fs.rmSync(directory, { recursive: true, force: true });
  });
  return { directory, time, open, store: open({ now: () => time.value, writeDelayMs: 5 }) };
}

test("history keeps one row per page and ranks suggestions by use", (t) => {
  const { store, time } = storeAt(t);
  store.recordVisit({ url: "https://github.com/raticode#readme", title: "Raticode" });
  store.recordVisit({ url: "https://github.com/raticode", title: "Raticode repo", typed: true });
  store.recordVisit({ url: "https://gitlab.com/", title: "GitLab" });
  store.recordVisit({ url: "file:///etc/passwd" });
  const history = store.searchHistory("");
  assert.deepEqual(history.map((item) => item.url), ["https://gitlab.com/", "https://github.com/raticode"]);
  assert.equal(history[1].visitCount, 2);
  assert.equal(history[1].typedCount, 1);
  assert.equal(history[1].title, "Raticode repo");
  assert.deepEqual(store.searchHistory("repo raticode").map((item) => item.url), ["https://github.com/raticode"]);
  assert.equal(store.suggest("git")[0].url, "https://github.com/raticode");
  assert.equal(store.inlineCompletion("gith"), "github.com/");
  assert.equal(store.inlineCompletion("github.com"), "");
  assert.equal(store.inlineCompletion("two words"), "");
  store.updateTitle("https://gitlab.com/", "GitLab home");
  assert.equal(store.searchHistory("home")[0].url, "https://gitlab.com/");
  time.value += 2 * 60 * 60 * 1000;
  store.recordVisit({ url: "https://example.com/" });
  store.clearHistory("hour");
  assert.equal(store.searchHistory("example").length, 0);
  assert.equal(store.searchHistory("").length, 2);
  store.removeHistory("https://gitlab.com/");
  assert.deepEqual(store.searchHistory("").map((item) => item.url), ["https://github.com/raticode"]);
  store.clearHistory("all");
  assert.equal(store.searchHistory("").length, 0);
});

test("bookmarks are unique web pages and appear in suggestions", (t) => {
  const { store } = storeAt(t);
  assert.throws(() => store.addBookmark({ url: "file:///tmp/x.html" }), /web pages/);
  const first = store.addBookmark({ url: "https://docs.example.com/guide#intro", title: "Guide" });
  assert.equal(store.addBookmark({ url: "https://docs.example.com/guide" }).id, first.id);
  assert.equal(store.bookmarkFor("https://docs.example.com/guide#other").id, first.id);
  assert.equal(store.suggest("guide")[0].kind, "bookmark");
  store.updateBookmark(first.id, { title: "  " });
  assert.equal(store.listBookmarks()[0].title, "https://docs.example.com/guide");
  assert.throws(() => store.updateBookmark(first.id, { url: "ftp://x" }), /http/);
  store.removeBookmark(first.id);
  assert.equal(store.listBookmarks().length, 0);
});

test("site settings drop empty values", (t) => {
  const { store } = storeAt(t);
  store.setPermission("https://meet.example.com", "camera", "allow");
  store.updateSite("https://meet.example.com", { zoom: 1.25 });
  assert.deepEqual(store.site("https://meet.example.com").permissions, { camera: "allow" });
  store.setPermission("https://meet.example.com", "camera", null);
  store.updateSite("https://meet.example.com", { zoom: null });
  assert.deepEqual(store.site("https://meet.example.com"), {});
  store.updateSite("https://a.example", { popups: "allow" });
  assert.equal(store.listSites().length, 1);
  store.clearSites();
  assert.equal(store.listSites().length, 0);
});

test("files are written privately and reload, with stale downloads interrupted", async (t) => {
  const { store, directory, open } = storeAt(t);
  store.recordVisit({ url: "https://example.com/", title: "Example" });
  store.upsertDownload({ id: "d1", state: "progressing", filename: "a.zip" });
  store.upsertDownload({ id: "d2", state: "completed", filename: "b.zip" });
  store.flush();
  if (process.platform !== "win32") assert.equal(fs.statSync(path.join(directory, "history.json")).mode & 0o777, 0o600);
  const reloaded = open();
  assert.equal(reloaded.searchHistory("example").length, 1);
  assert.deepEqual(reloaded.listDownloads().map((item) => [item.id, item.state]), [["d2", "completed"], ["d1", "interrupted"]]);
  reloaded.clearDownloads();
  assert.equal(reloaded.listDownloads().length, 0);
  // Corrupt files start empty instead of breaking the browser.
  fs.writeFileSync(path.join(directory, "bookmarks.json"), "{nope");
  assert.deepEqual(open().listBookmarks(), []);
});

test("history keys strip fragments and reject other schemes", () => {
  assert.equal(historyKey("https://a.test/x#y"), "https://a.test/x");
  assert.equal(historyKey("about:blank"), "");
  assert.equal(historyKey("not a url"), "");
});

test("damaged browser data is kept aside, reported, and not overwritten by the next save", async (t) => {
  const os = require("node:os");
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "raticode-browser-store-corrupt-"));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  fs.writeFileSync(path.join(root, "bookmarks.json"), '[{"url":"https://example.test","title":"Kept"');
  const warnings = [];
  t.mock.method(console, "warn", (message) => warnings.push(String(message)));
  const store = createBrowserStore(root, { writeDelayMs: 0 });
  store.flush?.();
  const kept = fs.readdirSync(root).filter((name) => name.startsWith("bookmarks.json.corrupt-"));
  assert.equal(kept.length, 1);
  assert.match(fs.readFileSync(path.join(root, kept[0]), "utf8"), /Kept/);
  assert.ok(warnings.some((message) => /bookmarks\.json was damaged; kept it as bookmarks\.json\.corrupt-/.test(message)));
  // A missing file is normal on first start and stays quiet.
  assert.ok(!warnings.some((message) => /history\.json/.test(message)));
});

test("local files allowed to load remote content are remembered by full path", (t) => {
  const { store, directory, open } = storeAt(t);
  const file = path.join(directory, "project", "report.html");
  assert.equal(store.previewRemoteAllowed(file), false);
  assert.equal(store.setPreviewRemote(file, true), true);
  assert.equal(store.setPreviewRemote("report.html", true), false, "a relative path is refused");
  store.flush();
  const reloaded = open();
  assert.equal(reloaded.previewRemoteAllowed(file), true);
  assert.equal(reloaded.previewRemoteAllowed(path.join(directory, "project", "other.html")), false);
  assert.equal(reloaded.setPreviewRemote(file, false), false);
  reloaded.flush();
  assert.equal(open().previewRemoteAllowed(file), false);
});
