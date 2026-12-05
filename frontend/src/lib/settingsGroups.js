// Folding groups in a Settings category, such as Settings › Rem's Self-work or Advanced.
// Which groups are open is a plain object of id → open; a group not in it uses its own
// default. Settings keeps it while it's open; each time it opens, groups start folded again.

export function groupOpen(state, id, fallback = false) {
  return Object.hasOwn(state || {}, id) ? Boolean(state[id]) : Boolean(fallback);
}

export function toggledGroup(state, id, fallback = false) {
  return { ...state, [id]: !groupOpen(state, id, fallback) };
}

export function withGroupsOpen(state, ids) {
  const next = { ...state };
  for (const id of ids) next[id] = true;
  return next;
}

// The ids of the closed groups a setting sits in, outermost first, so a link to that
// setting can open them before scrolling to it. A link to a group opens the group too.
export function closedGroupsAround(node) {
  const ids = [];
  for (let at = node; at; at = at.parentElement ?? at.parentNode) {
    const id = at.getAttribute?.("data-settings-group");
    if (id && at.getAttribute("data-open") === "false") ids.unshift(id);
  }
  return ids;
}

// A category's rows in order, with runs of rows that share a group gathered under it. Rows
// without a group (sections that fold themselves) stay on their own.
export function rowsByGroup(rows, groups) {
  const known = new Map(groups.map(group => [group.id, group]));
  const out = [];
  for (const row of rows) {
    const group = row.group ? known.get(row.group) : null;
    const last = out[out.length - 1];
    if (group && last?.group?.id === group.id) last.rows.push(row);
    else if (group) out.push({ group, rows: [row] });
    else out.push({ group: null, rows: [row] });
  }
  return out;
}

// Settings › Rem's groups that hold plain rows, in the order they show. Rems, Self-work and
// Projects and objectives fold themselves, since their settings load from Rem's backend.
export const REM_SETTINGS_GROUPS = [
  { id: "models", title: "Models and accounts" },
  { id: "chat", title: "Chat and threads" },
  { id: "commits", title: "Commits and landing" },
  { id: "advanced", title: "Advanced" },
];
