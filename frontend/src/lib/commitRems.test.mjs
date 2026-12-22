import assert from "node:assert/strict";
import { afterEach, beforeEach, describe, test } from "node:test";
import { loadCommitRems } from "./commitRems.js";

function server(payload, { ok = true, status = 200 } = {}) {
  const asked = [];
  const fetchImpl = async (url) => {
    asked.push(url);
    return { ok, status, json: async () => payload };
  };
  return { asked, fetchImpl };
}

// The hooks sit inside describe so they only wrap these tests: npm test runs every unit
// file in one process, where top-level hooks would swap window around other files' tests.
describe("loadCommitRems", () => {
  let previousWindow;
  beforeEach(() => {
    previousWindow = globalThis.window;
    globalThis.window = { location: { href: "http://127.0.0.1:5173/" }, goferApiBaseUrl: "http://127.0.0.1:8765/api" };
  });
  afterEach(() => {
    if (previousWindow === undefined) delete globalThis.window;
    else globalThis.window = previousWindow;
  });

  test("an empty project root returns nothing without asking the backend", async () => {
    const { asked, fetchImpl } = server({ commits: { abc: "rem-1" }, rems: [{ id: "rem-1", name: "Rem" }] });
    assert.deepEqual(await loadCommitRems("", fetchImpl), {});
    assert.deepEqual(await loadCommitRems(null, fetchImpl), {});
    assert.deepEqual(await loadCommitRems(undefined, fetchImpl), {});
    assert.deepEqual(asked, []);
  });

  test("the project path is URL-encoded and each commit maps to its Rem", async () => {
    const rem = { id: "rem-1", name: "Rem", picture: "rat-1" };
    const other = { id: "rem-2", name: "Scout", picture: "" };
    const { asked, fetchImpl } = server({
      commits: { aaa111: "rem-1", bbb222: "rem-2", ccc333: "rem-1" },
      rems: [rem, other],
    });
    const byCommit = await loadCommitRems("/home/me/My Projects/a&b?c#d", fetchImpl);
    assert.deepEqual(asked, [
      "http://127.0.0.1:8765/api/rem/commits?project=%2Fhome%2Fme%2FMy%20Projects%2Fa%26b%3Fc%23d",
    ]);
    assert.deepEqual(byCommit, { aaa111: rem, bbb222: other, ccc333: rem });
  });

  test("a commit whose Rem is unknown or has no name is left out", async () => {
    const named = { id: "rem-1", name: "Rem", picture: "rat-1" };
    const { fetchImpl } = server({
      commits: { known: "rem-1", unknown: "rem-gone", nameless: "rem-3", blank: "rem-4" },
      rems: [named, { id: "rem-3", picture: "rat-3" }, { id: "rem-4", name: "", picture: "" }],
    });
    assert.deepEqual(await loadCommitRems("/repo", fetchImpl), { known: named });
  });

  test("a rems field that isn't a list names nobody", async () => {
    for (const rems of [undefined, null, { "rem-1": { id: "rem-1", name: "Rem" } }, "Rem"]) {
      const { fetchImpl } = server({ commits: { aaa: "rem-1" }, rems });
      assert.deepEqual(await loadCommitRems("/repo", fetchImpl), {}, JSON.stringify(rems));
    }
  });

  test("a missing commits field returns nothing", async () => {
    const { fetchImpl } = server({ rems: [{ id: "rem-1", name: "Rem" }] });
    assert.deepEqual(await loadCommitRems("/repo", fetchImpl), {});
  });

  test("a failing or rejected fetch returns nothing", async () => {
    const refused = server({ error: "Not an open project" }, { ok: false, status: 400 });
    assert.deepEqual(await loadCommitRems("/repo", refused.fetchImpl), {});
    assert.equal(refused.asked.length, 1);
    const offline = async () => { throw new TypeError("Failed to fetch"); };
    assert.deepEqual(await loadCommitRems("/repo", offline), {});
    const notJson = async () => ({ ok: true, status: 200, json: async () => { throw new SyntaxError("bad"); } });
    assert.deepEqual(await loadCommitRems("/repo", notJson), {});
  });
});
