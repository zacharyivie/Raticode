import { test } from "node:test";
import assert from "node:assert/strict";
import { REM_SETTINGS_GROUPS, closedGroupsAround, groupOpen, rowsByGroup, toggledGroup, withGroupsOpen } from "./settingsGroups.js";

test("a group uses its own default until it is toggled, then keeps the choice", () => {
  assert.equal(groupOpen({}, "rems", true), true);
  assert.equal(groupOpen({}, "advanced"), false);
  assert.equal(groupOpen(null, "advanced"), false);
  const once = toggledGroup({}, "rems", true);
  assert.deepEqual(once, { rems: false });
  assert.deepEqual(toggledGroup(once, "rems", true), { rems: true });
  assert.deepEqual(toggledGroup({}, "advanced"), { advanced: true });
  const opened = withGroupsOpen({ rems: false, chat: false }, ["rems", "models"]);
  assert.deepEqual(opened, { rems: true, chat: false, models: true });
});

// Just enough of an element for closedGroupsAround: attributes and a parent.
const element = (attributes = {}, parentElement = null) => ({ parentElement, getAttribute: name => attributes[name] ?? null });

test("a link into folded groups opens every closed one around it, outermost first, and a link to a group opens it", () => {
  const panel = element();
  const rems = element({ "data-settings-group": "rems", "data-open": "false" }, panel);
  const body = element({}, rems);
  const work = element({ "data-settings-group": "rem-pax-work", "data-open": "false" }, body);
  const open = element({ "data-settings-group": "rem-pax-models", "data-open": "true" }, body);
  const control = element({}, work);
  assert.deepEqual(closedGroupsAround(control), ["rems", "rem-pax-work"]);
  assert.deepEqual(closedGroupsAround(element({}, open)), ["rems"], "an open group needs nothing");
  assert.deepEqual(closedGroupsAround(work), ["rems", "rem-pax-work"], "the group itself opens too");
  assert.deepEqual(closedGroupsAround(element({}, panel)), []);
  assert.deepEqual(closedGroupsAround(null), []);
});

test("a category's rows gather under their groups in order, and rows without one stay on their own", () => {
  const groups = [{ id: "models", title: "Models and accounts" }, { id: "advanced", title: "Advanced" }];
  const rows = [
    { key: "rems" },
    { key: "provider", group: "models" },
    { key: "model", group: "models" },
    { key: "slots", group: "advanced" },
    { key: "stray", group: "unknown" },
  ];
  const out = rowsByGroup(rows, groups);
  assert.deepEqual(out.map(part => [part.group?.id ?? null, part.rows.map(row => row.key)]), [
    [null, ["rems"]],
    ["models", ["provider", "model"]],
    ["advanced", ["slots"]],
    [null, ["stray"]],
  ]);
});

test("Settings › Rem's plain rows sit in four labeled groups", () => {
  assert.deepEqual(REM_SETTINGS_GROUPS.map(group => group.title), ["Models and accounts", "Chat and threads", "Commits and landing", "Advanced"]);
});
