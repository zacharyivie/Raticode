// Distinct blue, amber, magenta and teal lanes with a darker light-theme palette.
export const GRAPH_COLORS = Array.from({ length: 4 }, (_, index) => `var(--scm-lane-${index})`);
export const GRAPH_PATTERNS = [undefined, "7 3", "2 3", "9 3 2 3"];
export const GRAPH_LANE_SPACING = 16;
export const GRAPH_LANE_INSET = 8;

export function commitLabels(commit) {
  if (commit.labels) return commit.labels;
  return String(commit.refs || "").split(", ").filter(Boolean).map(ref => {
    const current = ref.startsWith("HEAD -> ");
    const tag = ref.startsWith("tag: ");
    const name = ref.replace(/^(HEAD -> |tag: )/, "");
    return { id: ref, name, current, type: tag ? "tag" : name.includes("/") ? "remote" : "local" };
  });
}

// Line counts come from git's numstat; a commit without them shows no counts rather than +0.
export function commitStats(commit) {
  const count = value => Number.isSafeInteger(value) && value >= 0;
  if (!count(commit.insertions) || !count(commit.deletions)) return null;
  const binaryFiles = count(commit.binaryFiles) ? commit.binaryFiles : 0;
  const { insertions, deletions } = commit;
  const parts = [`${insertions} ${insertions === 1 ? "insertion" : "insertions"}`, `${deletions} ${deletions === 1 ? "deletion" : "deletions"}`];
  if (binaryFiles) parts.push(`${binaryFiles} binary ${binaryFiles === 1 ? "file" : "files"} without line counts`);
  if ((commit.parents?.length || 0) > 1) parts.push("compared with the first parent");
  return { insertions, deletions, binaryFiles, lines: !binaryFiles || insertions > 0 || deletions > 0, label: parts.join(", ") };
}

// Project edges through hidden commits so search cannot imply a false branch split.
export function filterHistory(commits, query = "") {
  const words = query.trim().toLowerCase().split(/\s+/).filter(Boolean);
  if (!words.length) return commits;
  const byHash = new Map(commits.map(commit => [commit.hash, commit]));
  const visible = new Set(commits.filter(commit => {
    const text = [commit.hash, commit.subject, commit.message, commit.author, ...commitLabels(commit).map(ref => ref.name)].join(" ").toLowerCase();
    return words.every(word => text.includes(word));
  }).map(commit => commit.hash));
  return commits.filter(commit => visible.has(commit.hash)).map(commit => {
    const parents = new Set();
    const pending = [...(commit.parents || [])].reverse();
    const visited = new Set();
    while (pending.length) {
      const hash = pending.pop();
      if (visited.has(hash)) continue;
      visited.add(hash);
      if (visible.has(hash) || !byHash.has(hash)) parents.add(hash);
      else pending.push(...[...(byHash.get(hash).parents || [])].reverse());
    }
    return { ...commit, parents: [...parents] };
  });
}

export function layoutHistoryGraph(commits) {
  let lanes = [];
  let nextColor = 0;
  let width = 1;
  const allocate = (hash, color) => {
    let lane = lanes.findIndex(item => !item);
    if (lane < 0) lane = lanes.length;
    lanes[lane] = { hash, color: color || GRAPH_COLORS[nextColor++ % GRAPH_COLORS.length] };
    return lane;
  };
  const rows = commits.map(commit => {
    let lane = lanes.findIndex(item => item?.hash === commit.hash);
    const starts = lane < 0;
    if (starts) lane = allocate(commit.hash);
    const top = lanes.map(item => item && { ...item });
    const color = lanes[lane].color;
    lanes[lane] = null;
    const parents = [...new Set(commit.parents || [])];
    const targets = parents.map((hash, index) => {
      let target = lanes.findIndex(item => item?.hash === hash);
      if (target < 0) target = allocate(hash, index === 0 ? color : undefined);
      return { lane: target, color: index === 0 ? color : lanes[target].color };
    });
    const segments = top.flatMap((item, index) => {
      if (!item || index === lane) return [];
      const target = lanes.findIndex(next => next?.hash === item.hash);
      return target < 0 ? [] : [{ from: index, to: target, color: item.color, full: true }];
    });
    if (!starts) segments.push({ from: lane, to: lane, color, top: true });
    segments.push(...targets.map(target => ({ from: lane, to: target.lane, color: target.color })));
    width = Math.max(width, top.length, lanes.length);
    while (lanes.length && !lanes.at(-1)) lanes.pop();
    return { commit, lane, color, segments };
  });
  return { rows, width: (width - 1) * GRAPH_LANE_SPACING + GRAPH_LANE_INSET * 2 };
}

// Why a branch or tag is missing from History: a worker's turn keeps its new commits in
// an objects folder of its own and adds them to the repository when it ends.
export function unavailableRefReason(type) {
  return type === "tag" ? "Its commit is still with a worker." : "Its newest commit is still with a worker.";
}

// One line above the graph naming the branches and tags History can't show yet.
export function unavailableHistoryNote(unavailable) {
  const items = Array.isArray(unavailable) ? unavailable.filter(item => item?.name) : [];
  if (!items.length) return "";
  const tags = items.filter(item => item.type === "tag").length;
  const one = items.length === 1;
  const noun = tags === items.length ? (one ? "tag" : "tags") : tags ? "branches and tags" : one ? "branch" : "branches";
  const shown = items.slice(0, 3).map(item => item.name);
  const names = items.length > 3 ? `${shown.join(", ")} and ${items.length - 3} more` : shown.join(", ");
  const commit = tags ? "commit" : "newest commit";
  return `${items.length} ${noun} ${one ? "isn't" : "aren't"} shown yet: ${names}. ${one ? `Its ${commit} is` : `Their ${commit}s are`} still with a worker.`;
}
