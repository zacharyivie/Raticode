// Sign-in sharing and cookie clearing over WebDriver BiDi (bidi-sign-ins.cjs),
// used by Rem's windowless Firefox and by Raticode (gecko). A fake BiDi send
// keeps two cookie jars, the user's ("default" userContext) and Rem's
// container, so no real Firefox is needed.
const test = require("node:test");
const assert = require("node:assert/strict");
const { createBidiSignIns } = require("../bidi-sign-ins.cjs");

const REM = "rem-container-1";

function cookie(name, domain, extra = {}) {
  return { name, value: `${name}-value`, domain, path: "/", size: 10, httpOnly: false, secure: true, sameSite: "lax", expiry: 2_000_000_000, ...extra };
}

// A browser with one cookie jar per userContext. failSet names cookies whose
// storage.setCookie fails; failDelete does the same for storage.deleteCookies.
function fakeBrowser({ user = [], rem = [], failSet = [], failDelete = [], bareGet = false } = {}) {
  const jars = new Map([["default", user.map((c) => ({ ...c }))], [REM, rem.map((c) => ({ ...c }))]]);
  const calls = [];
  function jarOf(partition) {
    assert.equal(partition?.type, "storageKey");
    if (!jars.has(partition.userContext)) jars.set(partition.userContext, []);
    return jars.get(partition.userContext);
  }
  async function send(method, params) {
    calls.push({ method, params: structuredClone(params) });
    const jar = jarOf(params.partition);
    if (method === "storage.getCookies") {
      return bareGet ? {} : { cookies: jar.map((c) => ({ ...c })) };
    }
    if (method === "storage.setCookie") {
      if (failSet.includes(params.cookie.name)) throw new Error("cookie refused");
      const at = jar.findIndex((c) => c.name === params.cookie.name && c.domain === params.cookie.domain && c.path === params.cookie.path);
      if (at >= 0) jar.splice(at, 1);
      jar.push({ ...params.cookie });
      return {};
    }
    if (method === "storage.deleteCookies") {
      const filter = params.filter;
      if (filter && failDelete.includes(filter.name)) throw new Error("delete refused");
      const keep = filter ? jar.filter((c) => !(c.name === filter.name && c.domain === filter.domain)) : [];
      jars.set(params.partition.userContext, keep);
      return {};
    }
    throw new Error(`unexpected BiDi call ${method}`);
  }
  return { send, calls, jar: (context) => jars.get(context) || [] };
}

function signIns(browser, { remContext = REM, running = true, userCookies = "clearable", log } = {}) {
  return createBidiSignIns({
    send: browser.send,
    log,
    remUserContext: () => remContext,
    connected: () => running,
    browserName: "Firefox",
    userCookies,
  });
}

function names(jar) {
  return jar.map((c) => `${c.name}@${c.domain}`).sort();
}

test("sharing copies only the shared sites' cookies into Rem's container, with every field it needs", async () => {
  const browser = fakeBrowser({
    user: [
      cookie("sid", ".example.com", { httpOnly: true, sameSite: "strict" }),
      cookie("pref", "mail.example.com", { expiry: undefined, secure: false }),
      cookie("other", "other.org"),
      cookie("bad-expiry", "example.com", { expiry: Number.NaN }),
    ],
  });
  await signIns(browser).mirrorSignIns(["example.com"]);
  assert.deepEqual(names(browser.jar(REM)), ["bad-expiry@example.com", "pref@mail.example.com", "sid@.example.com"]);
  const sid = browser.jar(REM).find((c) => c.name === "sid");
  assert.deepEqual(sid, { name: "sid", value: "sid-value", domain: ".example.com", path: "/", httpOnly: true, secure: true, sameSite: "strict", expiry: 2_000_000_000 });
  assert.equal("expiry" in browser.jar(REM).find((c) => c.name === "pref"), false, "a session cookie stays a session cookie");
  assert.equal("expiry" in browser.jar(REM).find((c) => c.name === "bad-expiry"), false, "a non-finite expiry is left out");
  assert.equal("size" in sid, false, "only the fields setCookie takes are copied");
  for (const call of browser.calls.filter((c) => c.method === "storage.setCookie")) {
    assert.deepEqual(call.params.partition, { type: "storageKey", userContext: REM });
  }
  assert.deepEqual(browser.calls[0], { method: "storage.getCookies", params: { partition: { type: "storageKey", userContext: "default" } } });
});

test("a cookie that won't copy logs a warning naming the site and browser, and the rest still copy", async () => {
  const browser = fakeBrowser({ user: [cookie("broken", ".example.com"), cookie("fine", "example.com")], failSet: ["broken"] });
  const logs = [];
  await signIns(browser, { log: (level, message) => logs.push([level, message]) }).mirrorSignIns(["example.com"]);
  assert.deepEqual(names(browser.jar(REM)), ["fine@example.com"]);
  assert.deepEqual(logs, [["warn", "Could not share the sign-in for example.com with Rem's Firefox tabs: cookie refused"]]);
});

test("a failed copy with no log function stays quiet", async () => {
  const browser = fakeBrowser({ user: [cookie("broken", "example.com")], failSet: ["broken"] });
  await signIns(browser).mirrorSignIns(["example.com"]);
  assert.deepEqual(browser.jar(REM), []);
});

test("sharing then unsharing a site removes it from Rem's container and leaves the user's cookies alone", async () => {
  const userCookies = [cookie("sid", ".example.com"), cookie("pref", "mail.example.com"), cookie("other", "other.org")];
  const browser = fakeBrowser({ user: userCookies, rem: [cookie("rem-own", "news.org")] });
  const bidi = signIns(browser);
  await bidi.mirrorSignIns(["example.com", "other.org"]);
  assert.deepEqual(names(browser.jar(REM)), ["other@other.org", "pref@mail.example.com", "rem-own@news.org", "sid@.example.com"]);
  const userBefore = structuredClone(browser.jar("default"));

  await bidi.mirrorSignIns(["other.org"], ["example.com"]);
  assert.deepEqual(names(browser.jar(REM)), ["other@other.org", "rem-own@news.org"]);
  assert.equal(browser.jar(REM).some((c) => c.domain.replace(/^\./, "").endsWith("example.com")), false);
  assert.deepEqual(browser.jar("default"), userBefore);
  assert.deepEqual(browser.jar("default"), userCookies);
  for (const call of browser.calls.filter((c) => c.method === "storage.deleteCookies")) {
    assert.deepEqual(call.params.partition, { type: "storageKey", userContext: REM });
  }
});

test("unsharing the last site deletes Rem's copies without reading the user's cookies", async () => {
  const browser = fakeBrowser({ user: [cookie("sid", "example.com")], rem: [cookie("sid", "example.com")] });
  await signIns(browser).mirrorSignIns([], ["example.com"]);
  assert.deepEqual(browser.jar(REM), []);
  assert.deepEqual(browser.calls.map((c) => [c.method, c.params.partition.userContext]), [
    ["storage.getCookies", REM],
    ["storage.deleteCookies", REM],
  ]);
  assert.deepEqual(browser.calls[1].params.filter, { name: "sid", domain: "example.com" });
});

test("a site that is both removed and still shared keeps its cookies in Rem's container", async () => {
  const browser = fakeBrowser({ user: [cookie("sid", "app.example.com")], rem: [cookie("sid", "app.example.com"), cookie("old", "old.net")] });
  await signIns(browser).mirrorSignIns(["app.example.com"], ["example.com", "old.net"]);
  assert.deepEqual(names(browser.jar(REM)), ["sid@app.example.com"]);
  assert.equal(browser.calls.some((c) => c.method === "storage.deleteCookies" && c.params.filter.name === "sid"), false);
});

test("a delete that fails while unsharing doesn't stop the others", async () => {
  const browser = fakeBrowser({ rem: [cookie("stuck", "example.com"), cookie("gone", "example.com")], failDelete: ["stuck"] });
  await signIns(browser).mirrorSignIns([], ["example.com"]);
  assert.deepEqual(names(browser.jar(REM)), ["stuck@example.com"]);
});

test("a getCookies reply without cookies copies and deletes nothing", async () => {
  const browser = fakeBrowser({ bareGet: true, user: [cookie("sid", "example.com")], rem: [cookie("sid", "example.com")] });
  const bidi = signIns(browser);
  await bidi.mirrorSignIns(["example.com"], ["example.org"]);
  assert.equal(await bidi.clearSiteCookies("rem", "example.com"), 0);
  assert.deepEqual(browser.calls.map((c) => c.method), ["storage.getCookies", "storage.getCookies", "storage.getCookies"]);
});

test("without Rem's container or a running browser, sharing sends nothing", async () => {
  for (const options of [{ remContext: "" }, { running: false }]) {
    const browser = fakeBrowser({ user: [cookie("sid", "example.com")], rem: [cookie("sid", "example.com")] });
    await signIns(browser, options).mirrorSignIns(["example.com"], ["example.com"]);
    assert.deepEqual(browser.calls, [], JSON.stringify(options));
  }
  const browser = fakeBrowser();
  await signIns(browser).mirrorSignIns();
  assert.deepEqual(browser.calls, [], "no sites and nothing removed sends nothing");
});

test("clearing the user's cookies with userCookies 'never' returns 0 and sends nothing", async () => {
  const browser = fakeBrowser({ user: [cookie("sid", "example.com")] });
  const bidi = signIns(browser, { userCookies: "never" });
  assert.equal(await bidi.clearSiteCookies("user", "example.com"), 0);
  assert.equal(await bidi.clearSiteCookies("user", ""), 0);
  assert.deepEqual(browser.calls, []);
  assert.equal(browser.jar("default").length, 1);
});

test("clearing Rem's cookies with no host clears Rem's container and returns -1", async () => {
  const browser = fakeBrowser({ user: [cookie("sid", "example.com")], rem: [cookie("sid", "example.com"), cookie("x", "other.org")] });
  assert.equal(await signIns(browser, { userCookies: "never" }).clearSiteCookies("rem", ""), -1);
  assert.deepEqual(browser.calls, [{ method: "storage.deleteCookies", params: { partition: { type: "storageKey", userContext: REM } } }]);
  assert.deepEqual(browser.jar(REM), []);
  assert.equal(browser.jar("default").length, 1);
});

test("clearing one host returns how many cookies it removed and leaves other sites", async () => {
  const browser = fakeBrowser({
    user: [cookie("a", ".example.com"), cookie("b", "www.example.com"), cookie("c", "other.org")],
    rem: [cookie("a", "example.com")],
  });
  const bidi = signIns(browser);
  assert.equal(await bidi.clearSiteCookies("user", "example.com"), 2);
  assert.deepEqual(names(browser.jar("default")), ["c@other.org"]);
  assert.equal(browser.jar(REM).length, 1, "clearing the user's cookies leaves Rem's container alone");
  assert.equal(await bidi.clearSiteCookies("rem", "example.com"), 1);
  assert.deepEqual(browser.jar(REM), []);
  assert.equal(await bidi.clearSiteCookies("user", "nothing.test"), 0);
});

test("a delete that fails while clearing a host still counts and the others go", async () => {
  const browser = fakeBrowser({ user: [cookie("stuck", "example.com"), cookie("gone", "example.com")], failDelete: ["stuck"] });
  assert.equal(await signIns(browser).clearSiteCookies("user", "example.com"), 2);
  assert.deepEqual(names(browser.jar("default")), ["stuck@example.com"]);
});

test("clearing with no running browser or no Rem container returns 0 and sends nothing", async () => {
  const stopped = fakeBrowser({ user: [cookie("sid", "example.com")] });
  assert.equal(await signIns(stopped, { running: false }).clearSiteCookies("user", ""), 0);
  assert.deepEqual(stopped.calls, []);
  const noContainer = fakeBrowser();
  assert.equal(await signIns(noContainer, { remContext: "" }).clearSiteCookies("rem", "example.com"), 0);
  assert.deepEqual(noContainer.calls, []);
});

test("missing functions or a bad userCookies value throw TypeError", () => {
  const good = { send: async () => ({}), remUserContext: () => REM, connected: () => true, browserName: "Gecko", userCookies: "never" };
  assert.doesNotThrow(() => createBidiSignIns(good));
  assert.throws(() => createBidiSignIns(), TypeError);
  for (const key of ["send", "remUserContext", "connected"]) {
    assert.throws(() => createBidiSignIns({ ...good, [key]: undefined }), { name: "TypeError", message: /needs send, remUserContext and connected/ }, key);
    assert.throws(() => createBidiSignIns({ ...good, [key]: "not a function" }), TypeError, key);
  }
  for (const userCookies of [undefined, "", "always", "Clearable"]) {
    assert.throws(() => createBidiSignIns({ ...good, userCookies }), { name: "TypeError", message: /userCookies set to "clearable" or "never"/ }, String(userCookies));
  }
});
