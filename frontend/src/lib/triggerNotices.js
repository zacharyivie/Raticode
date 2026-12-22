// Desktop notices from the computer's workflow alerts (GET /api/rem/notices?include=workflow),
// read with this window's own cursor from the moment the app started, as `Raticode rem
// notices` does. Two sources show here:
// - a trigger that stops starting: its workflow changed since it was approved, nobody has
//   approved it yet, or a daily limit was reached. The alert store leaves one alert per
//   changed version and one per limit per day.
// - Posts (source "social"): a LinkedIn post due for its Publish tap, or a post that moved
//   to Problems. The publisher leaves one alert per post, account and state.
import { apiJson } from "./api.js";
import { startPolling } from "./refresh.js";
import { showBackgroundNotice } from "./backgroundNotices.js";

// The alerts Raticode's trigger scheduler leaves. A notification node's own messages
// (source "notification", sent with channel: phone) stay on the phone.
const TRIGGER_SOURCES = new Set(["trigger_approval", "daily-limit"]);
const POST_SOURCE = "social";
const POLL_MS = 15000;

// The trigger alerts among a notices read, each as the notice it shows.
export function triggerNotices(notices) {
  return (Array.isArray(notices) ? notices : [])
    .filter(item => item?.kind === "workflow" && TRIGGER_SOURCES.has(item.source) && item.workflow_id && item.title)
    .map(item => ({
      id: String(item.id),
      title: item.title,
      // The workflow's name, unless the title already says it.
      body: item.workflow_name && !item.title.includes(item.workflow_name) ? item.workflow_name : "",
      workflowId: item.workflow_id,
      review: item.source === "trigger_approval",
    }));
}

// The Posts alerts among a notices read: a title such as "LinkedIn post due: Publish" or
// "Post missed", and the account or the reason. They never carry the post's text.
export function postNotices(notices) {
  return (Array.isArray(notices) ? notices : [])
    .filter(item => item?.kind === "workflow" && item.source === POST_SOURCE && item.title)
    .map(item => ({ id: String(item.id), title: item.title, body: typeof item.body === "string" ? item.body : "" }));
}

// Reads the alerts while the app runs and shows each trigger and Posts one as a background
// notice. Clicking a trigger's calls open({ workflowId, review }), which shows that
// workflow's Triggers; clicking a post's calls openPosts(). Returns the function that
// stops reading.
export function startTriggerNotices({ open, openPosts, load = query => apiJson(`/rem/notices?${query}`), poll = startPolling } = {}) {
  let cursor = "";
  const read = async () => {
    const query = new URLSearchParams({ include: "workflow", ...(cursor ? { cursor } : {}) }).toString();
    const found = await load(query);
    const first = !cursor;
    if (typeof found?.cursor === "string" && found.cursor) cursor = found.cursor;
    // The first read only says where now is; nothing from before the app started shows.
    if (first) return;
    for (const notice of triggerNotices(found?.notices)) {
      showBackgroundNotice({
        title: notice.title,
        body: notice.body,
        tag: `trigger-${notice.id}`,
        kind: "trigger",
        open: () => open?.({ workflowId: notice.workflowId, review: notice.review }),
      });
    }
    for (const notice of postNotices(found?.notices)) {
      showBackgroundNotice({ title: notice.title, body: notice.body, tag: `post-${notice.id}`, kind: "post", open: () => openPosts?.() });
    }
    if (found?.more) await read();
  };
  // Minimized windows read too: that is when a notice matters.
  return poll(read, { interval: POLL_MS, immediate: true, documentTarget: null, label: "trigger and post notices" });
}
