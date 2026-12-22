import assert from "node:assert/strict";
import test from "node:test";

import { clearSearchHistory, loadSearchHistory, rememberSearch, sameSearch } from "./searchHistory.js";

function memoryStorage(initial = {}) {
  const values = new Map(Object.entries(initial));
  return {
    getItem: (key) => (values.has(key) ? values.get(key) : null),
    setItem: (key, value) => values.set(key, String(value)),
    removeItem: (key) => values.delete(key),
    values,
  };
}

const search = (query, patch = {}) => ({ query, matchCase: false, wholeWord: false, regex: false, include: "", exclude: "", excludeRegex: false, ...patch });

test("search history keeps the newest 20 different searches with every option", () => {
  const storage = memoryStorage();
  rememberSearch(search("one", { matchCase: true, include: "src/**" }), storage);
  rememberSearch(search("one"), storage);
  assert.equal(loadSearchHistory(storage).length, 2, "the same text with other options is another search");
  rememberSearch(search("one", { matchCase: true, include: "src/**" }), storage);
  assert.deepEqual(loadSearchHistory(storage)[0], search("one", { matchCase: true, include: "src/**" }));
  assert.equal(loadSearchHistory(storage).length, 2, "the same search moves up instead of repeating");
  for (let index = 0; index < 30; index += 1) rememberSearch(search(`q${index}`), storage);
  const entries = loadSearchHistory(storage);
  assert.equal(entries.length, 20);
  assert.equal(entries[0].query, "q29");
  assert.ok(sameSearch(entries[0], search("q29")));
  assert.ok(!sameSearch(entries[0], search("q29", { regex: true })));
  // An empty query is not a search.
  rememberSearch(search(""), storage);
  assert.equal(loadSearchHistory(storage)[0].query, "q29");
  clearSearchHistory(storage);
  assert.deepEqual(loadSearchHistory(storage), []);
});

test("search history reads damaged or edited storage without failing", () => {
  const key = "raticode.search.history.v1";
  assert.deepEqual(loadSearchHistory(memoryStorage({ [key]: "{not json" })), []);
  assert.deepEqual(loadSearchHistory(memoryStorage({ [key]: JSON.stringify({ query: "x" }) })), []);
  const entries = loadSearchHistory(memoryStorage({ [key]: JSON.stringify([null, { query: 3 }, { query: "kept", matchCase: "yes", include: 7, extra: true }]) }));
  assert.deepEqual(entries, [search("kept")]);
  const long = rememberSearch(search("x".repeat(5000)), memoryStorage());
  assert.equal(long[0].query.length, 2000);
  assert.deepEqual(loadSearchHistory(undefined), []);
});
