import { apiJson } from "./api.js";

// Which Rem made each commit Raticode recorded for a project (GET /api/rem/commits), by
// commit hash, each with its id, name and picture. Raticode records them itself when it
// reviews and lands a task's work; nothing is read from the commit messages. Empty when
// the backend can't say, such as an older backend or a folder outside the open projects,
// so History then shows no Rem on any commit.
export async function loadCommitRems(rootPath, fetchImpl) {
  if (!rootPath) return {};
  try {
    const data = await apiJson(`/rem/commits?project=${encodeURIComponent(rootPath)}`, { fetchImpl });
    const people = new Map((Array.isArray(data?.rems) ? data.rems : []).map(rem => [rem.id, rem]));
    const byCommit = {};
    for (const [hash, id] of Object.entries(data?.commits || {})) {
      const rem = people.get(id);
      if (rem?.name) byCommit[hash] = rem;
    }
    return byCommit;
  } catch {
    return {};
  }
}
